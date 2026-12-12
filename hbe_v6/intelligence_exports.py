"""Bounded, read-only Markdown intelligence, never a workbook or provider dump."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timezone
from hashlib import sha256
from itertools import islice
from math import isfinite
import re
from typing import TYPE_CHECKING
from unicodedata import category, normalize

from security_redaction import redact_text

from .acquisition_catalog import PROVIDERS, REFERENCE_CATALOG
from .acquisition_publication import MarketReference
from .contracts import InstrumentIntelligence
from .discovery_command import decode_command_publication, weekly_briefing_preview, yield_curve
from .discovery_compare import comparison_pairs, comparison_reading, treasury_change_pairs
from .registry import load_registry
from .workspace_macro import _calendar, _daily_readings, _operational, build_workspace_macro

if TYPE_CHECKING:
    from .archive_intelligence import ArchiveRecord


_UNKNOWN = "Unavailable"
_FOOTER = ("---", "Harmonexus Market Intelligence · Decision support only. No trade execution.",
           "Permissioned derived fields only. Raw feed history, private notes, and delivery records are excluded.")
_SOURCE_LABEL = {
    "live": "Canonical published model",
    "demo": "Demo — not production",
    "fixture": "Synthetic fixture — not production",
    "archive": "Historical evidence — not current market conditions",
}
_ARCHIVE_KIND = {
    "original": "Original archived observation",
    "correction": "Later correction",
    "retrospective": "Retrospective research — not point-in-time evidence",
    "reconstructed": "Reconstructed analysis — not an original observation",
    "fixture": "Synthetic fixture — not an original observation",
}
_MARKDOWN_TEXT = re.compile(r"([<>&!\[\]*_~`#|\\])")
_RESTRICTED_TEXT = re.compile(
    r"(?i)(?:\b(?:https?|file|s3|gs|ftp)://|\bwww\.|\b[A-Z]:[/\\]"
    r"|(?:^|[\s(])(?:[/\\]{1,2}[\w.~-]+[/\\]|[.]{1,2}[/\\])"
    r"|[\w.-]+[/\\][\w.-]+\.(?:csv|xlsx?|parquet|sqlite3?|db|jsonl?|txt|zip|log|env|pem|key)\b"
    r"|\.secrets\b|\b(?:private[_ -]?key|webhook[_ -]?secret|bearer|credential|recipient|chat[_ -]?id)\b"
    r"|-----BEGIN|\b(?:ghp_|github_pat_|sk-(?:proj-|live-)?)[A-Za-z0-9_\-]{8,})"
)
_SAFE_ARCHIVE_ID = re.compile(r"(?:hx[a-z0-9-]*[:_-])?[a-z0-9:_\-.]{8,96}", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class IntelligenceExport:
    filename: str
    text: str
    mime: str = "text/markdown; charset=utf-8"


def _plain(value, *, limit=320):
    """Withhold sensitive semantic text instead of exporting partial secrets or paths."""
    if not isinstance(value, str) or len(value) > limit:
        return _UNKNOWN
    normalized = normalize("NFKC", value)
    # Strip invisible controls before checking for disguised paths and keys.
    sanitized = "".join(" " if char.isspace() else char for char in normalized if category(char) not in ("Cf", "Cs"))
    if (not sanitized.strip() or any(category(char) == "Cc" for char in sanitized)
            or _RESTRICTED_TEXT.search(sanitized) or redact_text(sanitized) != sanitized
            or "[REDACTED" in sanitized.upper()):
        return _UNKNOWN
    cleaned = " ".join(sanitized.split())
    return _MARKDOWN_TEXT.sub(r"\\\1", cleaned)


def _time(value):
    if isinstance(value, datetime) and value.utcoffset() is not None:
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return _UNKNOWN


def _day(value):
    return value.isoformat() if type(value) is date else _UNKNOWN


def _number(value, low, high, *, precision=1, signed=False, suffix=""):
    if type(value) not in (float, int) or not low <= value <= high or not isfinite(value):
        return _UNKNOWN
    return f"{value:{'+' if signed else ''}.{precision}f}{suffix}"


def _qualified_factor_list(values):
    if not isinstance(values, (list, tuple)):
        return _UNKNOWN
    return " · ".join(dict.fromkeys(value for candidate in values[:8]
                                    if (value := _plain(candidate, limit=80)) != _UNKNOWN)) or _UNKNOWN


def _rows(*pairs):
    return [f"- **{label}:** {value}" for label, value in pairs]


def _report(scope, headline, body, *, stamp=None):
    issued = stamp.astimezone(timezone.utc).strftime("%Y%m%d") if _time(stamp) != _UNKNOWN else "undated"
    text = "\n".join(("# Harmonexus Market Intelligence", "", f"## {headline}", "", *body, "", *_FOOTER, ""))
    return IntelligenceExport(f"harmonexus-{scope}-{issued}.md", text)


def _instrument_id(item):
    if not isinstance(item, InstrumentIntelligence):
        raise ValueError("Use a canonical instrument intelligence snapshot.")
    key = item.instrument["id"]
    if key not in load_registry():
        raise ValueError("Use a registered scored instrument.")
    return key


def _comparison_fields(reading):
    # Intentionally omit raw/near-raw range and reference volatility levels.
    return (
        ("Direction", _plain(reading.direction)), ("Calibrated bias", _plain(reading.conviction)),
        ("Confidence", _plain(reading.confidence)), ("Regime / age", _plain(reading.regime_age)),
        ("Score publication", _plain(reading.score_published)), ("Evidence scope", _plain(reading.evidence)),
        ("Material change", _plain(reading.material_change)), ("Primary drivers", _plain(reading.drivers)),
        ("Contradictions", _plain(reading.contradictions)), ("Upcoming catalysts", _plain(reading.catalysts)),
    )


def _weekly_timing(lines):
    clean = tuple(text for line in lines if (text := _plain(line, limit=180)) != _UNKNOWN)
    return (["", "### Weekly Extreme Intelligence", "", *[f"- {line}" for line in clean],
             "", "XAGUSD historical timing reference. Not a forecast or a final weekly extreme."] if clean else [])


def export_instrument(item: InstrumentIntelligence, *, macro=None) -> IntelligenceExport:
    key = _instrument_id(item)
    ref = load_registry()[key]
    reading = comparison_reading(item, macro=macro)
    return _report(key.lower(), f"Instrument Briefing · {key} · {_plain(ref.name)}",
                   [*_rows(("Snapshot as of (UTC)", _time(item.generated_at)),
                           ("Source", _SOURCE_LABEL[item.source_mode]),
                           ("Exact score publication (UTC)", _time(item.evidence["directional_score"].published_at))),
                    "", "### Qualified model evidence", "", *_rows(*_comparison_fields(reading)),
                    *_weekly_timing(weekly_briefing_preview(item, events=macro.calendar if macro else ()))],
                   stamp=item.generated_at)


def export_reference(row: MarketReference) -> IntelligenceExport:
    if not isinstance(row, MarketReference) or REFERENCE_CATALOG.get(row.instrument.id) != row.instrument:
        raise ValueError("Use an admitted reference instrument publication.")
    spec = row.instrument
    months = spec.frequency == "monthly"
    obs = row.last_on.strftime("%Y-%m") if months else _day(row.last_on)
    periods = ("1 month", "3 months", "12 months") if months else ("1 observation", "5 observations", "21 observations")
    unit = "bp" if spec.unit == "% yield" else _plain(spec.unit)
    body = _rows(("Publisher", _plain(PROVIDERS[spec.provider].attribution)),
                 ("Product and basis", _plain(spec.basis)), ("Latest dated observation period", obs),
                 ("Retrieved (UTC)", _time(row.checked_at)),
                 ("Last acquisition state", _plain(row.result.replace("_", " "))),
                 ("History coverage", f"{_day(row.first_on)} to {_day(row.last_on)} · {row.observations:,} observations"),
                 ("Authority", "Independent reference; no calibrated direction or executable quote"))
    body += ["", "### Published same-series changes", ""]
    for period, delta in zip(periods, row.changes):
        value = format(delta.normalize(), "f") if delta is not None else _UNKNOWN
        if delta is not None:
            value = f"{'+' if delta > 0 else ''}{_plain(value)} {unit}"
        body += _rows((period, value))
    return _report(spec.id.lower() + "-reference", f"Instrument Briefing · {spec.id} · {_plain(spec.name)}",
                   body, stamp=row.checked_at)


def _records(snapshot):
    reg = load_registry()
    return tuple(snapshot[k] for k in reg if isinstance(snapshot.get(k), InstrumentIntelligence)
                 and snapshot[k].instrument["id"] == k)


def export_global(snapshot: Mapping, *, runtime=None, frames=None) -> IntelligenceExport:
    records = _records(snapshot)
    selected = {item.instrument["id"]: item for item in records}
    anchor = selected.get("XAGUSD") or next(iter(records), None)
    context = decode_command_publication(selected, runtime) if anchor else None
    body = _rows(("Snapshot as of (UTC)", _time(anchor.generated_at) if anchor else _UNKNOWN),
                 ("Source", _SOURCE_LABEL[anchor.source_mode] if anchor else _UNKNOWN),
                 ("Scope", "Executive Briefing V2 shared-model fields and canonical readings; not a delivered message."))
    body += ["", "### Shared publication", ""]
    if context:
        body += _rows(("Shared publication (UTC)", _time(context.published_at)),
                      ("Aligned score publication (UTC)", _time(context.score_stamp)), ("Regime", _plain(context.regime)),
                      ("Participation", _plain(context.participation)), ("Cross-asset agreement", _plain(context.agreement)),
                      ("Primary market driver", _plain(context.driver)), ("Capital rotation context", _plain(context.rotation)),
                      ("CIO assessment", _plain(context.cio, limit=650)),
                      ("Published priority order", " → ".join(context.priorities)))
        for title, entries in (("Consensus", context.consensus), ("Contradictions", context.contradictions)):
            known = tuple(text for entry in entries if (text := _plain(entry)) != _UNKNOWN)
            body += ["", f"### {title}", "", *([f"- {entry}" for entry in known] or [_UNKNOWN])]
    else:
        body += ["No aligned shared Executive Briefing V2 publication is available. No historical narrative was substituted."]
    body += ["", "### Dated macro context", ""]
    if anchor and anchor.source_mode == "live":
        operational, published_at = _operational(runtime, anchor.generated_at)
        observed = _daily_readings(frames, operational, anchor.generated_at, anchor.source_mode)
        # The spread is derived from paired dated Treasury observations; no raw reference levels.
        curve = yield_curve(observed)
        body += _rows(("Matched U.S. 2s10s", f"{curve[0]:+d} bp · {_day(curve[1])} · {_plain(curve[2])}" if curve else _UNKNOWN))
        events, state, _, _, _ = _calendar("US10Y", operational, published_at, anchor.generated_at)
        body += _rows(("Official U.S. calendar coverage", _plain(state.replace("_", " "))))
        for event in events[:8]:
            title = _plain(event.label)
            if title != _UNKNOWN:
                body += [f"- {title} · {_day(event.date)} · {_plain(event.clock_et)} · {_plain(event.status)}"]
    else:
        body += [_UNKNOWN]
    body += _weekly_timing(weekly_briefing_preview(selected.get("XAGUSD"), runtime=runtime))
    body += ["", "### Canonical scored universe", "",
             "| Instrument | Direction | Calibrated bias | Confidence | Score publication (UTC) | Evidence |",
             "| --- | --- | --- | --- | --- | --- |"]
    for item in records:
        reading = comparison_reading(item)
        fields = (item.instrument["id"], reading.direction, reading.conviction, reading.confidence,
                  _time(item.evidence["directional_score"].published_at), reading.evidence)
        body += ["| " + " | ".join(_plain(value) for value in fields) + " |"]
    return _report("global", "Global Market Briefing", body, stamp=anchor.generated_at if anchor else None)


def export_historical(record: ArchiveRecord) -> IntelligenceExport:
    from .archive_intelligence import ArchiveRecord

    if not isinstance(record, ArchiveRecord) or record.instrument not in load_registry():
        raise ValueError("Use a qualified archive record.")
    identity = record.snapshot_id if _SAFE_ARCHIVE_ID.fullmatch(record.snapshot_id) else _UNKNOWN
    category = _ARCHIVE_KIND.get(record.kind.value, _UNKNOWN)
    knowledge = _time(record.known_at)
    body = _rows(("Snapshot identity", _plain(identity)), ("Instrument", record.instrument),
                 ("Asset class", _plain(record.asset_class)), ("Evidence category", category),
                 ("Original publication (UTC)", _time(record.published_at)),
                 ("Known at (UTC)", knowledge), ("Verified source", _plain(record.source)),
                 ("Direction", _plain(record.direction)), ("Regime", _plain(record.regime)),
                 ("Signed calibrated conviction", _number(record.signed_conviction, -10, 10, signed=True, suffix="/10")),
                 ("Absolute calibrated conviction", _number(record.conviction, 1, 10, suffix="/10")),
                 ("Stored model directional reading", _number(record.directional_score, -10, 10, signed=True)),
                 ("Confidence", _number(record.confidence, 0, 100, suffix="%")),
                 ("Published evidence status", _plain(record.evidence_status)),
                 ("Material change", "Yes" if record.material_change is True else
                  "No" if record.material_change is False else _UNKNOWN),
                 ("Published calibrated-strength change", _number(record.published_conviction_change, -9, 9,
                                                                  signed=True, suffix=" points")),
                 ("Primary drivers", _qualified_factor_list(record.drivers)),
                 ("Contradictions", _qualified_factor_list(record.contradictions)),
                 ("Confirmation", _plain(record.confirmation)), ("Invalidation", _plain(record.invalidation)))
    if record.supersedes and _SAFE_ARCHIVE_ID.fullmatch(record.supersedes):
        body += _rows(("Supersedes record", _plain(record.supersedes)))
    body += ["", "### Explicitly linked catalyst events", ""]
    rows = [f"- {_plain(event.label)} · {_plain(event.status)} · event {_time(event.event_at)} · known {_time(event.known_at)}"
            for event in record.events[:8] if _plain(event.label) != _UNKNOWN]
    body += rows or [_UNKNOWN]
    body += ["", "Missing history is not backfilled. A later correction or reconstruction is never represented as originally known."]
    reference = sha256(record.snapshot_id.encode("utf-8")).hexdigest()[:10] if identity != _UNKNOWN else "unidentified"
    return _report(f"snapshot-{record.instrument.lower()}-{reference}", "Historical Intelligence Snapshot",
                   body, stamp=record.published_at)


def export_comparison(items: Iterable[InstrumentIntelligence], *, macros=None, pair_studies=(),
                      frames=None, runtime=None) -> IntelligenceExport:
    selected = tuple(islice(items, 4))
    ids = tuple(_instrument_id(item) for item in selected)
    if len(ids) != len(set(ids)):
        raise ValueError("Compare distinct canonical instruments.")
    quotes = dict(zip(ids, selected))
    if macros is None:
        macros = {sym: build_workspace_macro(item, quotes, runtime=runtime, frames=frames) for sym, item in quotes.items()}
    body = ["Each row retains its own published clock and scope. A score is not an expected return."]
    if not selected:
        body += ["No qualified instrument selection."]
    for sym, item in quotes.items():
        reading = comparison_reading(item, macro=macros.get(sym))
        body += ["", f"### {sym}", "", *_rows(("Snapshot as of (UTC)", _time(item.generated_at)),
                                              ("Source", _SOURCE_LABEL[item.source_mode]),
                                              ("Exact score publication (UTC)", _time(item.evidence["directional_score"].published_at)),
                                              *_comparison_fields(reading))]
    pairs = comparison_pairs(selected, macros=macros, pair_studies=pair_studies)
    body += ["", "### Cross-asset relationships", ""]
    if not pairs:
        body += ["No matched instrument pairs."]
    for row in pairs:
        body += [f"#### {row.left} / {row.right}", "", *_rows(
            ("Model alignment", _plain(row.alignment)), ("Material divergence", _plain(row.divergence)),
            ("Lagged score-history correlation", _number(row.published_score_r, -1, 1, precision=2, signed=True)),
            ("Score observations", str(row.published_score_n) if type(row.published_score_n) is int else _UNKNOWN),
            ("Score-history cache date", _day(row.published_on)), ("Published score lead", _plain(row.published_lead)),
            ("Market-return holdout correlation", _number(row.research_corr, -1, 1, precision=2, signed=True)),
            ("Holdout observations", str(row.research_n) if type(row.research_n) is int else _UNKNOWN),
            ("Research known at (UTC)", _time(row.research_known_at)), ("Comparable holdout change", _plain(row.research_relative)),
            ("Research lead", _plain(row.research_lead))), ""]
    treasury = treasury_change_pairs(selected, frames)
    if treasury:
        body += ["### Descriptive matched Treasury changes", "",
                 "Dated FRED references; no interpolation or point-in-time vintage reconstruction.", ""]
    for row in treasury:
        correlation = _number(row.association.correlation, -1, 1, precision=2, signed=True)
        spread = _number(row.latest_relative_bp, -100_000, 100_000, signed=True, suffix=" bp")
        body += [f"- **{row.left} / {row.right}:** {correlation} (n={row.association.n}) · "
                 f"latest matched spread change {spread} · {_day(row.latest_date)} · {_plain(row.freshness.replace('_', ' '))}"]
    return _report("comparison", "Comparative Intelligence Report", body,
                   stamp=max((item.generated_at for item in selected), default=None))


def render_export_button(report: IntelligenceExport, *, key: str, label="Download intelligence report"):
    """Streamlit's existing download widget; no writes, reranking, or delivery."""
    import streamlit as st

    return st.download_button(label, data=report.text, file_name=report.filename, mime=report.mime,
                              key=key, on_click="ignore")
