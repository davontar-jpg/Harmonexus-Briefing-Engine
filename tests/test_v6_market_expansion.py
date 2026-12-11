from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import json
import sqlite3

import pytest
from streamlit.testing.v1 import AppTest

from hbe_v6 import acquisition_refresh as job, terminal_source, acquisition_publication as public
from hbe_v6.acquisition_catalog import REFERENCE_CATALOG
from hbe_v6.acquisition_eia import parse_eia_crude
from hbe_v6.registry import load_registry
from hbe_v6.terminal_navigation import find_instruments, parse_route, terminal_registry

_NOW = datetime(2026, 12, 11, 19, tzinfo=timezone.utc)
_BEGIN = date(2025, 1, 1)
_ENTRY = Path(__file__).resolve().parents[1] / "v6_terminal.py"


def _weekdays(end, count=200):
    return tuple((day, Decimal("1.0") + Decimal(i)/1000) for i in range(count)
                 if (day := end - timedelta(days=count-i-1)).weekday() < 5)


def _packet_from_sample(symbol="USDCAD", result="verified", day=_NOW.date()):
    spec = REFERENCE_CATALOG[symbol]
    packet = public.summarize_reference(spec, _weekdays(day), checked_at=_NOW, result=result)
    return {"schema": public.PUBLICATION_SCHEMA, "published_at": _NOW.isoformat(),
            "instruments": {symbol: packet}}


def _eia_row(year, values):
    return f"<tr><td class='B4'>&nbsp;{year}</td>" + "".join(f"<td class='B3'>{value}</td>" for value in values) + "</tr>"


def _eia_page(*rows):
    return "<title>U.S. Crude Oil First Purchase Price (Dollars per Barrel)</title><table>" + "".join(rows) + "</table>"


def test_eia_monthly_keeps_end_of_period_date_without_filling_missing_data():
    row = _eia_row(2024, ["71.58", "W", "73.14", "NA", "75.80", "", "", "", "", "", "", ""])
    assert parse_eia_crude(_eia_page(row)) == (
        (date(2024, 1, 31), Decimal("71.58")), (date(2024, 3, 31), Decimal("73.14")),
        (date(2024, 5, 31), Decimal("75.80")),
    )
    bad = _eia_row(2024, ["72.25"] + [""]*11)
    with pytest.raises(ValueError, match="Conflicting"):
        parse_eia_crude(_eia_page(row, bad))
    with pytest.raises(ValueError, match="series|survey"):
        parse_eia_crude(_eia_page(row).replace("U.S. Crude Oil First Purchase", "WTI Spot"))


def test_archive_idempotently_preserves_original_value_when_same_series_is_corrected():
    db = sqlite3.connect(":memory:")
    job.initialize(db)
    start, end = _BEGIN, _BEGIN + timedelta(days=5)
    first, second = "2025-01-06T20:00:00+00:00", "2025-01-07T20:00:00+00:00"
    record = ((start, Decimal("1.26")),)
    job._record(db, "USDCAD", record, first, start, end)
    job._record(db, "USDCAD", record, second, start, end)
    assert db.execute("SELECT count(*) FROM reading").fetchone() == (1,)
    assert db.execute("SELECT count(*) FROM revision").fetchone() == (0,)
    job._record(db, "USDCAD", ((start, Decimal("1.27")),), second, start, end)
    assert db.execute("SELECT value, changed_utc FROM revision").fetchone() == ("1.26", first)
    assert db.execute("SELECT value, changed_utc FROM reading").fetchone() == ("1.27", second)
    db.execute("UPDATE source_lineage SET series='Incompatible' WHERE symbol='USDCAD'")
    with pytest.raises(ValueError, match="lineage"):
        job._record(db, "USDCAD", record, second, start, end)


def test_failed_provider_preserves_cache_and_next_acquisition_uses_incremental_overlap(monkeypatch):
    db = sqlite3.connect(":memory:")
    job.initialize(db)
    calls = []
    bo_ok = True

    def fetch(provider, start, end, _read):
        calls.append((provider, start, end))
        if provider != "BOC" or not bo_ok:
            raise OSError("simulated outage")
        return {"USDCAD": _weekdays(end)}

    monkeypatch.setattr(job, "_origin", fetch)
    assert job.refresh(db, now=_NOW)["BOC"] == "verified"
    assert len(calls) == 4
    before = job.snapshot(db, now=_NOW)["instruments"]["USDCAD"]
    assert before["observations"] >= 120
    immediate = job.refresh(db, now=_NOW + timedelta(minutes=5))
    assert immediate == {"ECB": "backoff", "BOC": "cached", "BUNDESBANK": "backoff", "EIA": "backoff"}
    assert len(calls) == 4
    bo_ok = False
    tomorrow = _NOW + timedelta(days=1)
    assert job.refresh(db, now=tomorrow)["BOC"] == "refresh_failed"
    assert ("BOC", _NOW.date()-timedelta(days=21), tomorrow.date()) in calls
    failed = job.snapshot(db, now=tomorrow)["instruments"]["USDCAD"]
    assert failed == {**before, "result": "refresh_failed"}
    bo_ok = True
    assert job.refresh(db, now=tomorrow, retry_source="BOC") == {"BOC": "verified"}
    assert job.refresh(db, now=tomorrow, retry_source="BOC") == {"BOC": "not_failed"}


@pytest.mark.parametrize("mutate", [
    lambda p: p["instruments"]["USDCAD"].update({"daily_archive": [1]}),
    lambda p: p["instruments"]["USDCAD"].update({"series": "CADUSD"}),
    lambda p: p["instruments"]["USDCAD"].update({"observations": 12}),
    lambda p: p["instruments"].update({"DXY": p["instruments"]["USDCAD"]}),
    lambda p: p["instruments"]["USDCAD"].update({"changes": ["Infinity", "1", "2"]}),
])
def test_publication_fails_closed_for_raw_metadata_wrong_products_and_unqualified_counts(mutate):
    packet = deepcopy(_packet_from_sample())
    mutate(packet)
    with pytest.raises(ValueError):
        public.decode_publication(packet, now=_NOW)


def test_freshness_comes_from_the_observation_not_a_successful_recent_request():
    fresh = public.decode_publication(_packet_from_sample(), now=_NOW)["USDCAD"]
    assert fresh.status(_NOW) == "Partially operational"
    assert fresh.status(_NOW + timedelta(days=2)) == "Partially operational"  # Friday to Sunday
    assert fresh.status(_NOW + timedelta(days=9)) == "Research only · dated history"
    old = public.decode_publication(_packet_from_sample(day=_NOW.date()-timedelta(days=30)),
                                    now=_NOW)["USDCAD"]
    assert old.status(_NOW) == "Research only · dated history"


def test_packaged_admission_is_disjoint_from_scoring_and_all_six_routes_are_searchable():
    raw = json.loads(public.PUBLICATION_PATH.read_text(encoding="utf-8"))
    as_of = datetime.fromisoformat(raw["published_at"])
    references = public.decode_publication(raw, now=as_of)
    assert set(references) == set(REFERENCE_CATALOG)
    assert len(load_registry()) == 19 and not (set(references) & set(load_registry()))
    assert len(terminal_registry()) == len(load_registry()) + len(references)
    for symbol in references:
        assert find_instruments(symbol)[0] == symbol
        assert parse_route({"instrument": symbol}) == ("instrument", symbol, False)


@pytest.mark.parametrize("symbol", tuple(REFERENCE_CATALOG))
def test_six_reference_workspaces_render_chart_without_core_scores(monkeypatch, symbol):
    monkeypatch.setattr(terminal_source, "requested_fixture", lambda: "base")
    app = AppTest.from_file(str(_ENTRY))
    app.query_params.update(view="instrument", instrument=symbol)
    app = app.run()
    assert not app.exception and app.get("plotly_chart")
    assert app.session_state["hbe_active_instrument"] == symbol
    assert any("No calibrated direction" in row.value for row in app.info)


def test_acquisition_ledger_has_six_links_and_radar_remains_split(monkeypatch):
    monkeypatch.setattr(terminal_source, "requested_fixture", lambda: "base")
    app = AppTest.from_file(str(_ENTRY))
    app.query_params.update(view="observatory", instrument="XAGUSD")
    app = app.run()
    html = "\n".join(node.proto.body for node in app.get("html"))
    assert "Acquisition ledger" in html and html.count(" reference workspace") == 6
    app.radio(key="hbe_active_view").set_value("radar").run()
    html = "\n".join(node.proto.body for node in app.get("html"))
    assert "Published reference instruments · not ranked" in html and "Opportunity review readings" in html
