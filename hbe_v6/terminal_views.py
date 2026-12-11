"""Read-only V6 review surfaces. No source fetching, scoring, persistence or delivery."""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timezone
from html import escape
from math import isfinite
from typing import NamedTuple

import streamlit as st

from .contracts import InstrumentIntelligence
from .projections import Consumer, project

Snapshot = Mapping[str, InstrumentIntelligence]
_DIRECTIONS = {"Bullish": "bullish", "Bearish": "bearish", "Neutral": "neutral"}
_ASSET_CLASSES = {
    "metal": "Metals", "equity": "Equity indices", "fx-index": "Currency index",
    "fx": "FX majors", "fx-cross": "FX crosses", "rate": "Rates",
}
_STATES = {
    "observed": ("Observed", "observed"),
    "validated_operational": ("Validated scope", "observed"),
    "modeled": ("Modeled", "neutral"),
    "historical_descriptive": ("Historical context", "neutral"),
    "stale": ("Stale", "stale"),
    "unsupported": ("Unsupported", "unavailable"),
    "unavailable": ("Unavailable", "unavailable"),
}
_CURRENT = frozenset({"modeled", "observed", "validated_operational"})


def _text(value) -> str:
    return escape(str(value), quote=True)


def _number(value, minimum: float, maximum: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        result = float(value)
    except (ValueError, OverflowError):
        return None
    return result if isfinite(result) and minimum <= result <= maximum else None


def _stamp(value) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    try:
        return value.astimezone(timezone.utc) if value.utcoffset() is not None else None
    except (ValueError, OverflowError):
        return None


def _date(value, *, full: bool = False) -> str:
    now = _stamp(value)
    if not now:
        return "Unavailable"
    return now.strftime("%d %b %Y · %H:%M UTC" if full else "%d %b · %H:%M UTC")


def _number_text(value: float | None, *, signed: bool = False, suffix: str = "") -> str:
    if value is None:
        return '<span class="hbe-unavailable">Unavailable</span>'
    display = f"{value:+.1f}" if signed and value else f"{value:.1f}"
    return f'<span class="hbe-numeric">{display}{_text(suffix)}</span>'


def _percent(value) -> str:
    valid = _number(value, 0, 100)
    if valid is None:
        return '<span class="hbe-unavailable">Unavailable</span>'
    return f'<span class="hbe-numeric">{valid:g}%</span>'


def _state(status: str) -> str:
    label, selector = _STATES.get(status, _STATES["unavailable"])
    return f'<span class="hbe-state hbe-state--{selector}">{label}</span>'


def _direction(direction, *, status: str = "modeled") -> str:
    tone = _DIRECTIONS.get(direction) if isinstance(direction, str) else None
    if tone and status in _CURRENT:
        return f'<span class="hbe-state hbe-state--{tone}">{_text(direction)}</span>'
    return _state(status if status not in _CURRENT else "unavailable")


def _mapping(value) -> Mapping:
    return value if isinstance(value, Mapping) else {}


def _value(evidence: Mapping) -> object:
    return evidence.get("value") if evidence.get("status") in _CURRENT else None


def _intro(kicker: str, title: str, note: str) -> None:
    st.html(
        '<header class="hbe-briefing-heading">'
        f'<p class="hbe-eyebrow">{_text(kicker)}</p>'
        f'<h1>{_text(title)}</h1><p class="hbe-context">{_text(note)}</p>'
        '</header>'
    )


def _empty(label: str, detail: str) -> None:
    st.html(f'<section class="hbe-empty"><strong>{_text(label)}</strong><p>{_text(detail)}</p></section>')


def _table(name: str, headers: Sequence[str], rows: Iterable[Sequence[str]]) -> None:
    """The caller supplies already escaped cell fragments; only fixed templates add markup."""
    head = "".join(f'<th scope="col">{_text(h)}</th>' for h in headers)
    body = "".join(
        f'<tr><th scope="row">{cells[0]}</th>'
        + "".join(f"<td>{cell}</td>" for cell in cells[1:])
        + "</tr>" for cells in rows
    )
    safe_name = _text(name)
    st.html(
        f'<section class="hbe-table-scroll" role="region" tabindex="0" aria-label="{safe_name}">'
        f'<table class="hbe-table"><caption>{safe_name}</caption>'
        f'<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></section>'
    )


class ReviewRow(NamedTuple):
    name: str
    direction: object
    bias: float | None
    confidence: object
    regime: object
    status: str
    time: object


def _review(item: InstrumentIntelligence, consumer: Consumer) -> ReviewRow:
    evidence = project(item, consumer)["evidence"]
    score = evidence["directional_score"]
    return ReviewRow(
        str(item.instrument["display_symbol"]), _value(evidence["direction"]),
        _number(_mapping(_value(score)).get("signed_calibrated"), -10, 10),
        _value(evidence["confidence"]), _value(evidence["regime"]), score["status"], score["published_at"],
    )


def _instrument_value(item: InstrumentIntelligence) -> str:
    identity = item.instrument
    return f'<strong>{_text(identity["display_symbol"])}</strong> · {_text(identity["name"])}'


def render_command_center(snapshot: Snapshot) -> None:
    _intro("MARKET COVERAGE", "Global Command Center",
           "Read across the tracked universe. Score publication and verified price observation are separate.")
    if not snapshot:
        _empty("No universe snapshot", "Return when a registry-backed snapshot is available.")
        return

    rows = {key: _review(item, Consumer.GLOBAL_COMMAND_CENTER) for key, item in snapshot.items()}
    current = sum(row.bias is not None for row in rows.values())
    stale = sum(row.status == "stale" for row in rows.values())
    observed = sum(item.evidence["price_observation"].status.value == "observed" for item in snapshot.values())
    st.html(
        '<div class="hbe-readings" aria-label="Universe evidence summary">'
        + "".join(
            f'<div class="hbe-reading"><span>{label}</span><strong class="hbe-numeric">{count}</strong></div>'
            for label, count in (("Tracked instruments", len(rows)), ("Current score readings", current),
                                 ("Stale scores", stale), ("Verified current prices", observed))
        ) + "</div>"
    )
    _table("Universe readings", ("Instrument", "Asset class", "Direction", "Calibrated bias", "Confidence",
                                "Evidence", "Score published"),
           ((_instrument_value(snapshot[key]), _text(_ASSET_CLASSES.get(snapshot[key].instrument["asset_class"], "Other")),
             _direction(row.direction, status=row.status), _number_text(row.bias, signed=True, suffix="/10"),
             _percent(row.confidence), _state(row.status), _text(_date(row.time))) for key, row in rows.items()))
    st.caption("Registry order, not a ranking. Confidence is the published model confidence, not a trade instruction.")


def _radar_flags(item: InstrumentIntelligence) -> tuple[str, ...]:
    evidence = project(item, Consumer.OPPORTUNITY_RADAR)["evidence"]
    out = []
    if _mapping(_value(evidence["material_changes"])).get("material") is True:
        out.append("Material change")
    if _value(evidence["material_contradictions"]):
        out.append("Contradiction")
    if evidence["operational_validation"]["status"] == "validated_operational":
        out.append("Validated scope")
    return tuple(out)


def render_opportunity_radar(snapshot: Snapshot) -> None:
    _intro("EVIDENCE REVIEW", "Opportunity Radar",
           "Surfaces published changes, contradictions and validated context. It does not rank or generate trade signals.")
    selected = [(item, flags) for item in snapshot.values() if (flags := _radar_flags(item))]
    if not selected:
        _empty("No qualified observations in the current snapshot",
               "Missing or stale records do not indicate the absence of changes. Check the directory or the source-health summary.")
        return
    _table("Conditions warranting review", ("Instrument", "Review conditions", "Direction", "Confidence",
                                           "Composite strength change"),
           ((_instrument_value(item), _text(" · ".join(flags)),
             _direction((row := _review(item, Consumer.OPPORTUNITY_RADAR)).direction, status=row.status),
             _percent(row.confidence),
             _number_text(_number(_mapping(item.evidence["material_changes"].value)
                                  .get("calibrated_strength_delta"), -9, 9)
                          if "Material change" in flags else None, signed=True))
            for item, flags in selected))
    st.caption("A contradiction is a reason to inspect the evidence, not an instruction to take risk.")


def _remember(widget_key: str, preference_key: str) -> None:
    st.session_state[preference_key] = st.session_state[widget_key]


def render_comparative_intelligence(snapshot: Snapshot, *, active_id: str | None = None) -> None:
    _intro("SIDE-BY-SIDE REVIEW", "Comparative Intelligence",
           "Compare qualified readings without mixing publication clocks, units, or source status.")
    options = list(snapshot)
    if not options:
        _empty("No instruments to compare", "This surface requires a registry-backed snapshot.")
        return
    widget, saved = "v6_comparison_control", "v6_comparison_preference"
    seed = list(dict.fromkeys(key for key in ("XAGUSD", active_id, "GOLD") if key in snapshot))[:2]
    valid = [key for key in st.session_state.get(saved, seed or options[:2]) if key in snapshot][:4]
    selected = st.multiselect("Instruments to compare", options, default=valid, max_selections=4,
                              key=widget, on_change=_remember, args=(widget, saved))
    if not selected:
        _empty("Choose instruments to compare", "Select up to four symbols above.")
        return
    _table("Comparable published readings", ("Instrument", "Direction", "Regime", "Calibrated bias", "Confidence",
                                            "Score published", "Evidence"),
           ((_instrument_value(snapshot[key]),
             _direction((row := _review(snapshot[key], Consumer.GLOBAL_COMMAND_CENTER)).direction, status=row.status),
             _text(row.regime or "Unavailable"), _number_text(row.bias, signed=True, suffix="/10"),
             _percent(row.confidence), _text(_date(row.time)), _state(row.status)) for key in selected))
    st.caption("No composite comparison is calculated here. Each number keeps its published instrument scope.")


class HistoryPoint(NamedTuple):
    published_at: datetime
    directional: float | None
    confidence: float | None
    direction: str | None


def archived_readings(history, instrument: str, *, as_of: datetime) -> tuple[HistoryPoint, ...]:
    """Use only bounded, explicit publication records; quarantine conflicting duplicate times."""
    if history is None:
        return ()
    if hasattr(history, "to_dict") and hasattr(history, "columns"):
        columns = ["As Of", "Instrument", "Directional Score", "Confidence", "Direction"]
        history = history[[name for name in columns if name in history.columns]].to_dict(orient="records")
    if not isinstance(history, Iterable) or isinstance(history, (str, bytes, Mapping)):
        return ()
    points: dict[datetime, HistoryPoint] = {}
    conflicts: set[datetime] = set()
    for row in history:
        if not isinstance(row, Mapping) or row.get("Instrument") != instrument:
            continue
        published = _stamp(row.get("As Of"))
        if published is None or published > as_of:
            continue
        direction = row.get("Direction")
        candidate = HistoryPoint(
            published,
            _number(row.get("Directional Score"), -10, 10),
            _number(row.get("Confidence"), 0, 100),
            direction if isinstance(direction, str) and direction in _DIRECTIONS else None,
        )
        if all(value is None for value in candidate[1:]):
            continue
        if published in points and points[published] != candidate:
            conflicts.add(published)
        points[published] = candidate
    return tuple(points[stamp] for stamp in sorted(points.keys() - conflicts)[-180:])


def _history_chart(points: Sequence[HistoryPoint], instrument: str) -> None:
    if sum(point.directional is not None for point in points) < 2:
        return
    import plotly.graph_objects as go

    from .terminal_visual import plotly_terminal_layout

    fig = go.Figure(go.Scatter(
        x=[point.published_at for point in points], y=[point.directional for point in points],
        mode="lines+markers", connectgaps=False,
        hovertemplate="%{x|%d %b %Y · %H:%M UTC}<br>Published directional score: %{y:+.1f}<extra></extra>",
    ))
    fig.update_layout(**plotly_terminal_layout())
    fig.update_layout(height=270, showlegend=False, uirevision=f"v6-archive-{instrument}",
                      xaxis_title="Publication time · UTC", yaxis_title="Published directional score")
    fig.update_yaxes(range=[-10, 10])
    st.plotly_chart(fig, width="stretch", theme=None, key=f"v6_archive_chart_{instrument}",
                    config={"displaylogo": False, "scrollZoom": False, "responsive": True})


def render_intelligence_archive(snapshot: Snapshot, *, history=None, active_id: str | None = None) -> None:
    _intro("HISTORICAL RECORD", "Intelligence Archive",
           "Stored score publications, not a price chart or proof of market observations.")
    options = list(snapshot)
    if not options:
        _empty("No instruments in the snapshot", "An instrument must be available before history can be inspected.")
        return
    widget, saved = "v6_archive_control", "v6_archive_preference"
    preferred = st.session_state.get(saved) or active_id or "XAGUSD"
    selected = st.selectbox("Archived instrument", options,
                            index=options.index(preferred) if preferred in snapshot else 0, key=widget,
                            on_change=_remember, args=(widget, saved))
    if selected is None:
        return
    points = archived_readings(history, selected, as_of=snapshot[selected].generated_at)
    if not points:
        _empty("No qualified history for this instrument",
               "The source didn't supply usable score publications with unambiguous timestamps. No history was inferred.")
        return
    st.caption("Linked workbook Score_History · Stored directional score is distinct from the current calibrated display bias.")
    _history_chart(points, selected)
    _table("Most recent archived publications", ("Published UTC", "Direction", "Directional score", "Confidence"),
           ((_text(_date(point.published_at, full=True)), _direction(point.direction),
             _number_text(point.directional, signed=True, suffix="/10"), _percent(point.confidence))
            for point in reversed(points[-32:])))


def render_research_observatory(snapshot: Snapshot) -> None:
    _intro("PROVENANCE & COVERAGE", "Research & Data Observatory",
           "Configured sources, historical research, and present availability are different kinds of evidence.")
    if not snapshot:
        _empty("No registry-backed coverage", "This surface requires the canonical instrument registry.")
        return
    _table("Research and feed coverage", ("Instrument", "Registered source routes", "Historical series",
                                         "Price observation", "Trend qualification"),
           ((_instrument_value(item), _text(" · ".join(dict.fromkeys(
               str(route["provider"]).replace("_", " ") for route in item.instrument.get("provider_symbols", ())
               if route.get("access") != "historical_only")) or "None registered"),
             f'<span class="hbe-numeric">{len(item.instrument.get("research_coverage", ()))}</span>',
             _state(item.evidence["price_observation"].status.value),
             _state(item.evidence["trend_preservation"].status.value)) for item in snapshot.values()))
    st.caption("A registered source is not proof of a current observation, provider access, or operational eligibility.")


def render_destination(destination: str, snapshot: Snapshot, *, history=None, active_id: str | None = None,
                       runtime=None, frames=None) -> None:
    """Dispatch a named shell destination; Instrument Intelligence has its own renderer."""
    if destination == "Global Command Center":
        render_command_center(snapshot)
    elif destination == "Opportunity Radar":
        render_opportunity_radar(snapshot)
    elif destination == "Comparative Intelligence":
        render_comparative_intelligence(snapshot, active_id=active_id)
    elif destination == "Intelligence Archive":
        render_intelligence_archive(snapshot, history=history, active_id=active_id)
    elif destination == "Research & Data Observatory":
        render_research_observatory(snapshot)
        from .analytics_review import render_universe_capabilities
        render_universe_capabilities(snapshot, runtime=runtime, frames=frames, active_id=active_id)
    else:
        raise ValueError("Unknown terminal review destination.")
