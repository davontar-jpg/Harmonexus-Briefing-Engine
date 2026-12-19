"""Read-only source boundary for the opt-in V6 terminal."""
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
import json
import os
from pathlib import Path
import sys

import streamlit as st

from live_sheet_reader import read_sheet_frames

from .contracts import Evidence, EvidenceStatus, InstrumentIntelligence, Provenance
from .registry import load_registry
from .snapshot import RuntimeContractError, build_snapshot, build_workbook_snapshot, decode_hel035

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "v6_intelligence_cases.json"
SCENARIOS = frozenset({"base", "stale", "failure", "empty"})
SOURCE_REFRESH_SECONDS = 300
_TRACKED_FRAMES = ("Instrument_Scores", "HEL_035_Runtime", "Score_History",
                   "FRED_Raw", "CFTC_Raw", "Relationship_Cache", "Structure", "WSAI_Publication")


@dataclass(frozen=True)
class TerminalSource:
    instruments: Mapping[str, InstrumentIntelligence]
    connection: str
    history: object = None
    fixture: bool = False
    runtime: Mapping | None = None
    workspace_frames: Mapping | None = None

    @property
    def latest_publication(self) -> datetime | None:
        return max((stamp for instrument in self.instruments.values()
                    for name in ("directional_score", "price_observation")
                    if (stamp := instrument.evidence[name].published_at) is not None), default=None)

    @property
    def health(self) -> tuple[str, str]:
        if self.connection == "provider_failure":
            return "Provider read failed", "warning"
        if self.connection == "not_configured":
            return "Source not configured", "unavailable"
        if not self.latest_publication:
            return "No published snapshot", "unavailable"
        active = [i.evidence["directional_score"] for i in self.instruments.values()]
        if any(item.status is EvidenceStatus.STALE for item in active):
            return "Stale score evidence", "stale"
        silver = self.instruments["XAGUSD"].evidence["price_observation"]
        if silver.status is EvidenceStatus.STALE:
            return "Silver observation stale", "stale"
        if silver.status is EvidenceStatus.UNAVAILABLE:
            return "Silver observation unavailable", "warning"
        return ("Synthetic fixture", "neutral") if self.fixture else ("Sources read", "observed")


def workspace_refresh_due(last_render: float, now: float) -> bool:
    """Only a long-open market view is eligible for its next read."""
    return now - last_render >= SOURCE_REFRESH_SECONDS


@st.cache_data(ttl=SOURCE_REFRESH_SECONDS, max_entries=4, show_spinner="Reading the current evidence snapshot…")
def read_live_frames(spreadsheet_id: str, service_account: dict) -> dict:
    """Use the existing batched, timezone-aware gspread read. Never call a provider or writer."""
    import gspread

    client = gspread.service_account_from_dict(service_account)
    frames = read_sheet_frames(client.open_by_key(spreadsheet_id), include_titles=_TRACKED_FRAMES,
                               relationship_clock=True)
    return {key: frames[key] for key in _TRACKED_FRAMES if key in frames}


def _configured_connection() -> tuple[str, dict] | None:
    try:
        sheet_id = st.secrets.get("GOOGLE_SHEET_ID") or os.environ.get("GOOGLE_SHEET_ID")
        account = st.secrets.get("gcp_service_account")
    except (FileNotFoundError, st.errors.StreamlitSecretNotFoundError):
        return None
    if not isinstance(sheet_id, str) or not sheet_id.strip() or not isinstance(account, Mapping) or not account:
        return None
    return sheet_id.strip(), dict(account)


@lru_cache(maxsize=4)
def _fixture_source(scenario: str) -> TerminalSource:
    packet = json.loads(FIXTURES.read_text(encoding="utf-8"))
    if packet.get("fixture_only") is not True:
        raise ValueError("The terminal fixture is not declared synthetic.")
    now = datetime.fromisoformat(packet["as_of"])
    if scenario == "empty":
        return TerminalSource(build_snapshot([], now=now, source_mode="fixture"), "ready", fixture=True)
    overlay = packet["workbook_overlay"]
    runtime = overlay["runtime"]
    if scenario in ("stale", "failure"):
        if scenario == "stale":
            override = overlay["scenarios"]["stale_market_observation"]["auction_override"]
            runtime["operational_intelligence"]["auction"].update(override, state="stale")
        else:
            override = overlay["scenarios"]["provider_failure"]["auction_override"]
            runtime["operational_intelligence"]["auction"].update(override)
    rows = [{"Runtime ID": runtime["runtime_id"], "Payload Chunk": json.dumps(runtime),
             "Chunk Count": 1, "Chunk Index": 1}]
    snapshots = build_snapshot(overlay["score_rows"], now=now, source_mode="fixture", runtime_rows=rows)
    # Only the explicit local base fixture can exercise fully available facts.
    if scenario == "base":
        silver = snapshots["XAGUSD"]
        provenance = (Provenance("Synthetic fixture", "v6_intelligence_cases.json"),)
        published = datetime.fromisoformat(packet["publication_time"])
        evidence = {name: Evidence(EvidenceStatus(status), value, provenance=provenance, published_at=published)
                    for name, (status, value) in packet["complete_silver"].items()}
        # Reuse real-shaped projection fields where qualified in the fixture.
        evidence.update({field: fact for field, fact in silver.evidence.items() if fact.value is not None})
        snapshots = {**snapshots, "XAGUSD": InstrumentIntelligence(
            load_registry()["XAGUSD"].to_dict(), evidence, now, "fixture", silver.runtime_id
        )}
    return TerminalSource(snapshots, "ready", fixture=True, runtime=runtime)


def requested_fixture(argv: list[str] | None = None) -> str | None:
    for item in (sys.argv[1:] if argv is None else argv):
        if item == "--fixture":
            return "base"
        if item.startswith("--fixture="):
            scenario = item.split("=", 1)[1]
            if scenario not in SCENARIOS:
                raise ValueError("Unknown local fixture scenario.")
            return scenario
    return None


def acquire_source(fixture: str | None = None, *, now: datetime | None = None) -> TerminalSource:
    if fixture is not None:
        return _fixture_source(fixture)
    now = now or datetime.now(timezone.utc)
    try:
        connection = _configured_connection()
        if connection is not None:
            frames = read_live_frames(*connection)
            from silver_trend_executive_view import load_trend_reference
            try:
                trend = load_trend_reference()
            except (OSError, ValueError):
                trend = None
            snapshot = build_workbook_snapshot(frames, now=now, source_mode="live", trend=trend)
            runtime_frame = frames.get("HEL_035_Runtime")
            try:
                runtime = decode_hel035(runtime_frame.to_dict(orient="records")) if runtime_frame is not None else None
            except RuntimeContractError:
                runtime = None
            if "WSAI_Publication" in frames and not frames["WSAI_Publication"].empty:
                runtime={**(runtime or {}), "wsai_release":frames["WSAI_Publication"].iloc[0].to_dict()}
            workspace_frames = {name: frames[name] for name in
                                ("Instrument_Scores", "FRED_Raw", "CFTC_Raw", "Relationship_Cache", "Structure")
                                if name in frames}
            return TerminalSource(snapshot, "ready", history=frames.get("Score_History"),
                                  runtime=runtime, workspace_frames=workspace_frames)
    except Exception:
        # SDK errors may contain scope, credential, account and request details.
        # Do not export or cache exception text; no synthetic data substitutes.
        return TerminalSource(build_snapshot([], now=now, source_mode="live"), "provider_failure")
    return TerminalSource(build_snapshot([], now=now, source_mode="live"), "not_configured")
