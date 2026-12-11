"""Visible, read-only capability coverage using the existing workspace evidence."""
from html import escape

import streamlit as st

from .analytics_capabilities import (
    CapabilityState, QualifiedCoverage, assess_capabilities, capability_matrix, capability_notes, rollout_order,
)
from .analytics_relationships import Authority, relationship_definitions
from .workspace_auction import validate_series
from .workspace_macro import build_workspace_macro
from .workspace_silver import silver_analog_validation, silver_research_coverage
from .workspace_temporal import temporal_cohorts

_LABEL = {
    CapabilityState.OBSERVED: "Observed",
    CapabilityState.HISTORICAL: "Historical",
    CapabilityState.CONTEXT: "Modeled context",
    CapabilityState.VALIDATED_SCOPE: "Validated scope",
    CapabilityState.STALE: "Stale",
    CapabilityState.UNSUPPORTED: "Not supported",
    CapabilityState.UNAVAILABLE: "Unavailable",
    CapabilityState.PREVIEW: "Synthetic",
}


def review_coverage(item, macro=None, *, series=()):
    """Collect only qualified metadata, not raw research records or price history."""
    pairs = tuple(macro.relations) if macro else ()
    position = macro.positioning if macro and item.source_mode == "live" else None
    market = macro.market_reading if macro and item.source_mode == "live" else None
    candles = tuple(s.resolution for s in series if s.mode == "archive" and validate_series(item, s))
    return QualifiedCoverage(
        temporal_cohorts=temporal_cohorts(item), silver_research=silver_research_coverage(item),
        archive_resolutions=candles,
        modeled_peers=sum(r.direction is not None for r in pairs)
            if item.source_mode == "live" else 0,
        historical_pairs=sum(r.historical_r is not None and r.history_as_of is not None for r in pairs),
        yield_reference=f"{market.source} {market.series} · {market.observed_on.isoformat()}"
            if market and market.state == "published_daily" else None,
        positioning_report=f"CFTC · {position.report_date.isoformat()}" if position else None,
        positioning_stale=bool(position and position.stale),
    )


def _table(label, columns, rows):
    def cell(value):
        return escape(str(value), quote=True)

    body = "".join("<tr>" + "".join(
        f'<th scope="row">{cell(value)}</th>' if index == 0 else f'<td>{cell(value)}</td>'
        for index, value in enumerate(row)
    ) + "</tr>" for row in rows)
    headings = "".join(f'<th scope="col">{cell(name)}</th>' for name in columns)
    profile = " hbe-analytics-profile" if label == "Analytical capability evidence" else ""
    st.html(f'<div class="hbe-table-scroll" role="region" aria-label="{cell(label)}" tabindex="0">'
            f'<table class="hbe-table{profile}"><caption>{cell(label)}</caption>'
            f'<thead><tr>{headings}</tr></thead><tbody>{body}</tbody></table></div>')


def _show(rows):
    _table("Analytical capability evidence", ("Capability", "Qualification", "Evidence", "Limitation"),
           ((row.label, _LABEL[row.state], row.evidence, row.limitation) for row in rows.values()))


def render_relationship_catalog(item):
    ident = item.instrument["id"]
    disclosure = st.expander("Relationship definitions and evidence authority", key=f"v6_relation_catalog_{ident}",
                             expanded=False, on_change="rerun")
    if disclosure.open:
        authority = {
            Authority.ECONOMIC_CONTEXT: "Economic context",
            Authority.EMPIRICAL_RESEARCH: "Empirical research candidate",
            Authority.SHADOW_RESEARCH: "Shadow only",
            Authority.VALIDATED_PRODUCTION_FACTOR: "Validated production factor",
        }
        with disclosure:
            _table("Instrument-specific relationship catalog", ("Relationship", "Authority", "Scope", "Definition"),
                   ((row.kind.value.replace("_", " ").title(), authority[row.authority],
                     row.peer or (" · ".join(row.source_refs) if row.source_refs else "Source not asserted"),
                     row.interpretation) for row in relationship_definitions()[ident]))
            st.caption("A definition or peer identity is not a measured correlation, causal claim, or production factor.")


def render_instrument_capabilities(item, macro, *, series=()):
    disclosure = st.expander("Analytical capability profile", key=f"v6_capabilities_{item.instrument['id']}",
                             expanded=False, on_change="rerun")
    if disclosure.open:
        with disclosure:
            rows = assess_capabilities(item, review_coverage(item, macro, series=series))
            for note in capability_notes(rows.values()):
                st.caption(note)
            _show(rows)
            if validation := silver_analog_validation(item):
                st.caption("Retained Silver analog trials. None was promoted. Values are median absolute errors, not forecasts.")
                _table("Unpromoted analog comparisons", ("Cohort", "Paired holdout", "Analog error", "Baseline error"),
                       ((name, count, f"{error:.4f}", f"{baseline:.4f}")
                        for name, count, error, baseline in validation))


def render_universe_capabilities(universe, *, runtime=None, frames=None, active_id=None):
    disclosure = st.expander("Universal analytical capability matrix", key="v6_universal_capabilities",
                             expanded=False, on_change="rerun")
    if not disclosure.open:
        return
    with disclosure:
        if set(universe) != set(rollout_order()):
            st.info("A complete canonical instrument universe is required.")
            return
        coverage = {key: review_coverage(item, build_workspace_macro(item, universe, runtime=runtime, frames=frames))
                    for key, item in universe.items()}
        matrix = capability_matrix(universe, coverage)
        counted = (CapabilityState.OBSERVED, CapabilityState.HISTORICAL,
                   CapabilityState.CONTEXT, CapabilityState.VALIDATED_SCOPE)
        _table("Instrument qualification counts · not rankings",
               ("Instrument", "Observed", "Historical", "Modeled context", "Validated scope", "Other"),
               ((key, *(sum(row.state == state for row in rows.values()) for state in counted),
                 sum(row.state not in counted for row in rows.values())) for key, rows in matrix.items()))
        keys = tuple(matrix)
        selected = st.selectbox("Inspect instrument capabilities", keys, index=keys.index(active_id) if active_id in matrix else 0,
                                key="v6_capabilities_instrument")
        _show(matrix[selected])
        st.caption("Coverage counts are not confidence, signals, or a ranking. Unknown data remains unknown.")
