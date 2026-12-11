"""Browse retained point-in-time intelligence and download the permitted projection."""
from __future__ import annotations

from datetime import date

import streamlit as st

from .archive_intelligence import ArchiveIndex, ArchiveKind
from .intelligence_exports import export_historical


_KIND = {
    None: "All archive authorities",
    ArchiveKind.ORIGINAL: "Original archived observation",
    ArchiveKind.CORRECTION: "Later correction",
    ArchiveKind.RETROSPECTIVE: "Retrospective research",
    ArchiveKind.RECONSTRUCTED: "Reconstructed analysis",
    ArchiveKind.FIXTURE: "Synthetic fixture",
}
_ASSETS = {
    None: "All asset classes", "metal": "Metals", "equity": "Equity indices", "fx-index": "Currency index",
    "fx": "FX majors", "fx-cross": "FX crosses", "rate": "Rates",
}
_ORDER = (None, "Bullish", "Bearish", "Neutral")
_MATERIAL = ("Any", "Flagged", "Not flagged", "Unavailable")
_PAGE = 24


def _timestamp(stamp):
    return stamp.isoformat().replace("+00:00", "Z")


def _none(value):
    return "Unavailable" if value is None else value


def _labels(values):
    if values is None:
        return "Unavailable"
    return " · ".join(values) if values else "None recorded"


def _material(value):
    return "Flagged" if value is True else "Not flagged" if value is False else "Unavailable"


def _kind_caption(kind):
    return _KIND.get(kind, "Unknown authority")


def _kind_for(index, instrument=None):
    rows = index.query(instrument=instrument)
    if any(row.kind is ArchiveKind.ORIGINAL for row in rows):
        return ArchiveKind.ORIGINAL
    return ArchiveKind.FIXTURE if rows and all(row.kind is ArchiveKind.FIXTURE for row in rows) else None


def _history_limits(records):
    periods = tuple(row.published_at.date() for row in records)
    if not periods:
        return "No qualifying publication date is retained for this scope."
    return f"Retained period: {min(periods).isoformat()} through {max(periods).isoformat()} UTC."


def _timeline_table(steps):
    from .terminal_views import _direction, _number_text, _table, _text

    _table("Recorded thesis evolution",
           ("Publication (UTC)", "Direction", "Calibrated conviction", "Recorded difference", "Continuity"),
           ((_text(_timestamp(step.record.published_at)), _direction(step.record.direction),
             _number_text(step.record.conviction, suffix="/10"),
             _text(" ".join(step.changes) if step.changes else "No changed field established by the retained evidence."),
             _text(step.coverage_note))
            for step in steps))


def render_instrument_timeline(index: ArchiveIndex, symbol: str, *, disclosure=True) -> None:
    from contextlib import nullcontext

    from .terminal_views import _empty

    with (st.expander("Archived thesis timeline") if disclosure else nullcontext()):
        kind = _kind_for(index, symbol)
        steps = tuple(reversed(index.timeline(symbol, kind=kind))) if kind is not None else ()
        st.caption(_history_limits(tuple(step.record for step in steps)))
        if not steps:
            _empty("No qualified history for this instrument",
                   "No original dated score publication is available here. Missing history is not inferred.")
            return
        st.caption(f"{_kind_caption(kind)} · {len(steps):,} retained records. "
                   "Up to the 24 most recent entries are shown. Dates refer to archived publication times.")
        _timeline_table(steps[:_PAGE])


def _chart(index, matches, symbol, kind):
    from .terminal_views import HistoryPoint, _history_chart

    series_kind = kind if kind is not None else _kind_for(index, symbol)
    if series_kind not in (ArchiveKind.ORIGINAL, ArchiveKind.FIXTURE):
        return
    keys = {row.snapshot_id for row in matches}
    steps = [step for step in index.timeline(symbol, kind=series_kind) if step.record.snapshot_id in keys][-180:]
    points = []
    previous = None
    for step in steps:
        row = step.record
        if previous and step.previous_id != previous.snapshot_id:
            midpoint = previous.published_at + (row.published_at-previous.published_at)/2
            points.append(HistoryPoint(midpoint, None, None, None))
        points.append(HistoryPoint(row.published_at, row.directional_score, row.confidence, row.direction))
        previous = row
    _history_chart(points, symbol)


def _detail(record):
    from .terminal_views import _number_text, _percent, _table, _text

    st.subheader("Historical snapshot")
    rows = [
        ("Snapshot identity", _text(record.snapshot_id)),
        ("Instrument", _text(record.instrument)),
        ("Publication (UTC)", _text(_timestamp(record.published_at))),
        ("Known at (UTC)", _text(_timestamp(record.known_at))),
        ("Source", _text(record.source)),
        ("Archive authority", _text(_kind_caption(record.kind))),
        ("Direction", _text(_none(record.direction))),
        ("Regime", _text(_none(record.regime))),
        ("Absolute calibrated conviction", _number_text(record.conviction, suffix="/10")),
        ("Signed calibrated conviction", _number_text(record.signed_conviction, signed=True, suffix="/10")),
        ("Stored model directional reading", _number_text(record.directional_score, signed=True)),
        ("Confidence", _percent(record.confidence)),
        ("Material change flag", _text(_material(record.material_change))),
        ("Reported change in calibrated strength", _number_text(record.published_conviction_change, signed=True, suffix=" points")),
        ("Published evidence status", _text(_none(record.evidence_status))),
        ("Primary drivers", _text(_labels(record.drivers))),
        ("Driver changes published with this record", _text(_labels(record.published_driver_changes))),
        ("Contradictions", _text(_labels(record.contradictions))),
        ("Confirmation", _text(_none(record.confirmation))),
        ("Invalidation", _text(_none(record.invalidation))),
    ]
    if record.supersedes:
        rows.insert(6, ("Supersedes", _text(record.supersedes)))
    _table("Retained snapshot evidence", ("Field", "As published"), ((_text(title), value) for title, value in rows))
    if record.events:
        _table("Explicitly linked catalysts", ("Event", "State", "Event time (UTC)", "Known at (UTC)"),
               ((_text(event.label), _text(event.status), _text(_timestamp(event.event_at)), _text(_timestamp(event.known_at)))
                for event in record.events))
    else:
        st.caption("No contemporaneous catalyst was preserved with this snapshot. This does not mean no catalyst occurred.")
    try:
        report = export_historical(record)
    except (TypeError, ValueError):
        st.caption("No qualified export is available for this record.")
    else:
        st.download_button("Download historical snapshot · Markdown", data=report.text, file_name=report.filename,
                           mime=report.mime, key="v6_archive_download", on_click="ignore")


def render_indexed_archive(snapshot, *, index: ArchiveIndex, active_id=None) -> None:
    from .terminal_views import _direction, _empty, _intro, _number_text, _percent, _remember, _table, _text

    _intro("HISTORICAL RECORD", "Intelligence Archive",
           "Review retained score publications as they were recorded. Later analysis and corrections are distinct.")
    if not snapshot:
        _empty("No instruments in the snapshot", "A registry-backed instrument must be available before history can be inspected.")
        return

    options = [None, *snapshot]
    key, saved = "v6_archive_control", "v6_archive_preference"
    preferred = st.session_state[saved] if saved in st.session_state else active_id or "XAGUSD"
    column, authority = st.columns(2)
    with column:
        symbol = st.selectbox("Archived instrument", options,
                              index=options.index(preferred) if preferred in options else 0,
                              format_func=lambda item: item or "All instruments", key=key,
                              on_change=_remember, args=(key, saved))
    with authority:
        kind_options = [None, ArchiveKind.ORIGINAL, ArchiveKind.CORRECTION, ArchiveKind.RETROSPECTIVE, ArchiveKind.RECONSTRUCTED]
        if index.query(kind=ArchiveKind.FIXTURE):
            kind_options.append(ArchiveKind.FIXTURE)
        base = _kind_for(index)
        selected_kind = st.selectbox("Archive authority", kind_options, index=kind_options.index(base),
                                     format_func=_kind_caption, key="v6_archive_kind")
    current_scope = index.query(instrument=symbol, kind=selected_kind)
    st.caption(_history_limits(current_scope) + " Unavailable dates and missing evidence are not backfilled.")
    if index.conflicts or index.rejected or index.truncated:
        st.caption(f"Archive quality: {index.conflicts} conflicting identity group(s) withheld; "
                   f"{index.rejected} out-of-scope or invalid source row(s) excluded."
                   + (" The source read reached its bounded archive limit." if index.truncated else ""))

    today = max(item.generated_at.date() for item in snapshot.values())
    first = min((row.published_at.date() for row in index.records), default=today)
    floor, ceiling = min(first, date(1990, 1, 1)), max(today, max((row.published_at.date() for row in index.records), default=today))
    with st.expander("Filter archive by date, evidence and snapshot"):
        left, right, asset = st.columns(3)
        with left:
            start = st.date_input("From publication date (UTC)", value=None, min_value=floor, max_value=ceiling,
                                  key="v6_archive_from")
        with right:
            end = st.date_input("Through publication date (UTC)", value=None, min_value=floor, max_value=ceiling,
                                key="v6_archive_to")
        with asset:
            asset_class = st.selectbox("Asset class", list(_ASSETS), format_func=_ASSETS.get, key="v6_archive_class")
        direction_col, regime_col, conviction_col = st.columns(3)
        with direction_col:
            direction = st.selectbox("Direction", _ORDER, format_func=lambda item: item or "Any direction",
                                     key="v6_archive_direction")
        with regime_col:
            regime = st.selectbox("Regime", (*_ORDER, "Fragmented"), format_func=lambda item: item or "Any regime",
                                  key="v6_archive_regime")
        with conviction_col:
            minimum = st.number_input("Minimum calibrated conviction", min_value=1.0, max_value=10.0,
                                      value=None, step=0.1, key="v6_archive_conviction")
        left, middle, right = st.columns(3)
        with left:
            material = st.selectbox("Material change", _MATERIAL, key="v6_archive_material")
        with middle:
            event = st.text_input("Linked catalyst", max_chars=100, key="v6_archive_event")
        with right:
            identity = st.text_input("Snapshot identity or prefix", max_chars=96, key="v6_archive_identity")
    if start and end and start > end:
        _empty("Invalid publication range", "The starting publication date is later than the ending date.")
        return
    matches = index.query(instrument=symbol, asset_class=asset_class, start=start, end=end, direction=direction,
                          regime=regime, minimum_conviction=minimum,
                          material_change={"Flagged": True, "Not flagged": False}.get(material),
                          event=event, snapshot_id=identity, kind=selected_kind)
    if material == "Unavailable":
        matches = tuple(row for row in matches if row.material_change is None)
    if not matches:
        label = "No qualified history for this instrument" if symbol else "No matching archive publications"
        _empty(label, "No retained row satisfies the selected dates and evidence filters. This is not evidence of quiet market activity.")
        return

    st.caption(f"{len(matches):,} qualifying archive publication{'s' if len(matches) != 1 else ''}. "
               "The stored model score and calibrated conviction are distinct; neither is a price series.")
    if symbol:
        _chart(index, matches, symbol, selected_kind)
    total_pages = (len(matches) + _PAGE - 1) // _PAGE
    page = (st.selectbox("Result page", range(total_pages), format_func=lambda item: f"{item+1} / {total_pages}",
                         key="v6_archive_page") if total_pages > 1 else 0)
    shown = matches[page*_PAGE:(page+1)*_PAGE]
    _table("Matching historical publications",
           ("Publication (UTC)", "Instrument", "Authority", "Direction", "Regime", "Calibrated conviction", "Confidence",
            "Material change", "Snapshot identity"),
           ((_text(_timestamp(row.published_at)), _text(row.instrument), _text(_kind_caption(row.kind)),
             _direction(row.direction), _text(_none(row.regime)), _number_text(row.conviction, suffix="/10"),
             _percent(row.confidence), _text(_material(row.material_change)), _text(row.snapshot_id)) for row in shown))
    if symbol:
        kind = selected_kind if selected_kind is not None else _kind_for(index, symbol)
        if kind is not None:
            ids = {row.snapshot_id for row in shown}
            steps = tuple(step for step in reversed(index.timeline(symbol, kind=kind)) if step.record.snapshot_id in ids)
            if steps:
                with st.expander("Recorded thesis evolution"):
                    st.caption("Comparisons use the retained predecessor, not the previous matching search result.")
                    _timeline_table(steps)
    choices = {row.snapshot_id: row for row in shown}
    chosen = st.selectbox("Inspect snapshot", list(choices), key="v6_archive_snapshot",
                          format_func=lambda ref: f"{choices[ref].instrument} · {_timestamp(choices[ref].published_at)} · "
                                                  f"{_kind_caption(choices[ref].kind)}")
    if chosen is not None:
        _detail(choices[chosen])
