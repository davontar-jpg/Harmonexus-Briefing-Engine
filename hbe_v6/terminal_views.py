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


def _instrument_value(item: InstrumentIntelligence) -> str:
    identity = item.instrument
    return f'<strong>{_text(identity["display_symbol"])}</strong> · {_text(identity["name"])}'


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


def _remember(widget_key: str, preference_key: str) -> None:
    st.session_state[preference_key] = st.session_state[widget_key]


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
    from .archive_views import render_indexed_archive

    render_indexed_archive(snapshot, index=terminal_archive_index(snapshot, history), active_id=active_id)


@st.cache_data(ttl=300, max_entries=6, show_spinner=False)
def _qualified_archive(history, as_of, fixture):
    from .archive_intelligence import ArchiveKind, build_archive

    kind = ArchiveKind.FIXTURE if fixture else ArchiveKind.ORIGINAL
    return build_archive(history, as_of=as_of, kind=kind)


def terminal_archive_index(snapshot, history):
    from .archive_intelligence import ArchiveIndex

    item = next(iter(snapshot.values()), None)
    if item is None or history is None:
        return ArchiveIndex(())
    published = max((evidence.published_at for reading in snapshot.values()
                     if (evidence := reading.evidence["directional_score"]).published_at is not None),
                    default=item.generated_at.replace(second=0, microsecond=0))
    # Retain one cached archive per score run. Never join a history record newer
    # than the score publication we are rendering; fixture clocks are fixed.
    clock = item.generated_at if item.source_mode == "fixture" else min(published, item.generated_at)
    return _qualified_archive(history, clock, item.source_mode == "fixture")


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
                       runtime=None, frames=None, priorities=(), on_open=None, pair_studies=(),
                       archive_index=None) -> None:
    """Dispatch a named shell destination; Instrument Intelligence has its own renderer."""
    if destination == "Global Command Center":
        from .discovery_command import render_global_command
        from .intelligence_exports import export_global, render_export_button
        render_global_command(snapshot, runtime=runtime, frames=frames, priorities=priorities, open_instrument=on_open)
        if snapshot:
            render_export_button(export_global(snapshot, runtime=runtime, frames=frames),
                                 key="v6_export_global", label="Download global briefing")
    elif destination == "Opportunity Radar":
        from .discovery_radar import render_opportunity_radar as render_discovery_radar
        render_discovery_radar(snapshot, history=history, runtime=runtime, frames=frames,
                               priorities=priorities, on_open=on_open)
    elif destination == "Comparative Intelligence":
        from .discovery_compare import render_comparative_intelligence as render_discovery_compare
        render_discovery_compare(snapshot, active_id=active_id, on_open=on_open, pair_studies=pair_studies,
                                 frames=frames, runtime=runtime)
    elif destination == "Intelligence Archive":
        if archive_index is None:
            render_intelligence_archive(snapshot, history=history, active_id=active_id)
        else:
            from .archive_views import render_indexed_archive
            render_indexed_archive(snapshot, index=archive_index, active_id=active_id)
        st.caption("Retrospective studies are available in the observatory. Current briefing snapshots, protected "
                   "delivery records and live catalysts are not retroactively joined to historical readings.")
        st.link_button("Browse published research", "?view=observatory&instrument=XAGUSD")
    elif destination == "Research & Data Observatory":
        render_research_observatory(snapshot)
        from .analytics_review import render_universe_capabilities
        render_universe_capabilities(snapshot, runtime=runtime, frames=frames, active_id=active_id)
    else:
        raise ValueError("Unknown terminal review destination.")
