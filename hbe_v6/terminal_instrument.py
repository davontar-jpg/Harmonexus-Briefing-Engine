"""Editorial, read-only instrument briefing over the V6 intelligence contract."""
from __future__ import annotations

from collections.abc import Mapping
from html import escape
from math import isfinite
from typing import Any

import streamlit as st
from security_redaction import redact_text

from .contracts import Evidence, EvidenceStatus, InstrumentIntelligence, format_timestamp


_STATE_LABEL = {
    EvidenceStatus.OBSERVED: "Observed",
    EvidenceStatus.HISTORICAL_DESCRIPTIVE: "Historical",
    EvidenceStatus.MODELED: "Modeled",
    EvidenceStatus.VALIDATED_OPERATIONAL: "Validated scope",
    EvidenceStatus.STALE: "Stale",
    EvidenceStatus.UNSUPPORTED: "Not supported",
    EvidenceStatus.UNAVAILABLE: "Unavailable",
}
_STATE_TONE = {
    EvidenceStatus.OBSERVED: "observed",
    EvidenceStatus.VALIDATED_OPERATIONAL: "observed",
    EvidenceStatus.STALE: "stale",
    EvidenceStatus.UNSUPPORTED: "unavailable",
    EvidenceStatus.UNAVAILABLE: "unavailable",
}
_ASSET_LABELS = {
    "metal": "Precious & industrial metals",
    "equity": "Equity indices",
    "fx": "Major currencies",
    "fx-cross": "Currency crosses",
    "fx-index": "Currency index",
    "rate": "Treasury yields",
}
_REASON_LABEL = {
    "not_available_in_current_sources": "Not available from this snapshot’s sources.",
    "ambiguous_score_rows": "More than one score row matched this instrument.",
    "invalid_runtime_transport": "The closed-bar runtime could not be validated.",
}
_COVERAGE_LABELS = {
    "fundamental_relationships": "Fundamental relationships",
    "intermarket_relationships": "Intermarket confirmation",
    "positioning": "Positioning",
    "session_convention": "Session convention",
    "session_intelligence": "Session structure",
    "trend_preservation": "Trend preservation",
    "historical_analogs": "Historical analogs",
    "seasonality": "Seasonality",
    "relevant_calendar_events": "Relevant calendar events",
    "thesis_evolution": "Thesis evolution",
    "research_qualification": "Research qualification",
    "operational_validation": "Operational validation",
}


def _e(value: Any) -> str:
    return escape(redact_text(value), quote=True)


def _map(value: Any) -> Mapping:
    return value if isinstance(value, Mapping) else {}


def _valid_number(value: Any) -> bool:
    return isinstance(value, (float, int)) and not isinstance(value, bool) and abs(value) < 1e18 and isfinite(value)


def _price(value: float) -> str:
    whole, dot, decimals = f"{value:,.8f}".partition(".")
    return f"{whole}{dot}{decimals.rstrip('0').ljust(2, '0')}"


def _state(evidence: Evidence) -> str:
    tone = _STATE_TONE.get(evidence.status, "neutral")
    return (f'<span class="hx-state hbe-state hbe-state--{tone}" data-state="{evidence.status.value}">'
            f'{_STATE_LABEL[evidence.status]}</span>')


def _reason(evidence: Evidence) -> str:
    return _REASON_LABEL.get(evidence.reason, evidence.reason) or "Not available from this snapshot’s sources."


def _time(stamp) -> str:
    utc = format_timestamp(stamp)
    if not utc:
        return "Timestamp unavailable"
    return f'<time datetime="{_e(utc)}">{_e(utc[:16].replace("T", " "))} UTC</time>'


def _metric(label: str, value: str, evidence: Evidence, note: str = "", tone: str = "neutral") -> str:
    foot = f'<p class="hx-reading-note">{note}</p>' if note else ""
    return (f'<div class="hx-metric hbe-reading"><dt>{_e(label)}</dt>'
            f'<dd><span class="hx-tone hbe-numeric hbe-state--{tone}" data-tone="{tone}">{_e(value)}</span>'
            f'{foot}{_state(evidence)}</dd></div>')


def _readings(snapshot: InstrumentIntelligence) -> str:
    fields = snapshot.evidence
    price, direction, conviction, confidence = (fields[name] for name in (
        "price_observation", "direction", "directional_score", "confidence"
    ))
    market = _map(price.value)
    amount = market.get("price")
    verified = snapshot.source_mode == "live" and price.status is EvidenceStatus.OBSERVED
    if verified and _valid_number(amount):
        market_label = "Verified observation"
    elif _valid_number(amount):
        market_label = {"fixture": "Preview observation", "demo": "Demo observation",
                        "archive": "Archived observation"}.get(snapshot.source_mode, "Market observation")
    else:
        market_label = "Market observation"
    if _valid_number(amount):
        unit, basis = market.get("unit"), market.get("basis")
        qualifiers = " · ".join(_e(text) for text in (unit, basis) if isinstance(text, str) and text)
        price_note = f'{qualifiers}<br>{_time(price.observed_at)}' if qualifiers else _time(price.observed_at)
    else:
        price_note = _e(_reason(price))
    calibrated = _map(conviction.value).get("signed_calibrated")
    bias = direction.value if direction.value in ("Bullish", "Bearish", "Neutral") else None
    bias_tone = bias.lower() if bias and direction.status is not EvidenceStatus.STALE else "neutral"
    return ('<dl class="hx-metric-strip hbe-readings" aria-label="Market observations and modeled readings">'
            + _metric(market_label, _price(amount) if _valid_number(amount) else "—", price, price_note)
            + _metric("Direction", bias or "—", direction, tone=bias_tone)
            + _metric("Directional conviction", f"{calibrated:+.1f} / 10" if _valid_number(calibrated) else "—",
                      conviction, "Signed calibrated score" if _valid_number(calibrated) else "")
            + _metric("Confidence", f"{confidence.value:.0f}%" if _valid_number(confidence.value) else "—", confidence)
            + '</dl>')


def _identity(snapshot: InstrumentIntelligence) -> str:
    identity, fields = snapshot.instrument, snapshot.evidence
    age, regime = fields["regime_age"], fields["regime"]
    source = fields["data_freshness"]
    asset = _ASSET_LABELS.get(identity["asset_class"], identity["asset_class"])
    name, symbol = _e(identity["name"]), _e(identity["display_symbol"])
    flagship = " <span class=\"hx-flagship\">Flagship</span>" if identity.get("priority") == "flagship" else ""
    regime_value = (
        f'{_e(regime.value)}' if regime.value is not None else "Unavailable"
    )
    if _valid_number(age.value):
        days = "trading day" if age.value == 1 else "trading days"
        regime_value += f' · {_e(age.value)} {days}'
    if regime.status is EvidenceStatus.STALE:
        regime_value += " · Stale"
    source_display = _time(source.published_at) if source.published_at else _e(_reason(source))
    return (
        f'<header class="hx-hero"><div class="hx-eyebrow">Instrument intelligence <span aria-hidden="true">/</span> {_e(asset)}</div>'
        f'<h1 class="hx-title" id="hx-instrument-title">{name}</h1>'
        f'<p class="hx-description"><span class="hx-symbol hbe-numeric">{symbol}</span>{flagship}</p>'
        + _readings(snapshot)
        + '<dl class="hx-instrument-meta"><div><dt>Regime</dt>'
        f'<dd>{regime_value}</dd></div><div><dt>Score published</dt><dd>{source_display}'
        f' {_state(source)}</dd></div></dl></header>'
    )


def _format_key(key: str) -> str:
    return key.replace("_", " ").capitalize()


def _value_summary(value: Any, depth: int = 0) -> str:
    """Bounded, escaped presentation for varied evidence shapes; no fabricated data."""
    if depth > 3 or value is None or value == "" or value == () or value == {}:
        return "—"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (str, int, float)):
        return _e(value)
    if isinstance(value, Mapping):
        entries = ((key, item) for key, item in value.items() if item is not None)
        return "<dl class=\"hx-evidence-fields\">" + "".join(
            f'<div><dt>{_e(_format_key(key))}</dt><dd>{_value_summary(item, depth+1)}</dd></div>'
            for key, item in entries
        ) + "</dl>"
    if isinstance(value, (tuple, list)):
        return "<ul>" + "".join(f"<li>{_value_summary(item, depth+1)}</li>" for item in value) + "</ul>"
    return "—"


def _evidence_body(evidence: Evidence) -> str:
    if evidence.value is None:
        return f'<p class="hx-empty hbe-empty">{_e(_reason(evidence))}</p>'
    paragraph = _value_summary(evidence.value)
    reason = f'<p class="hx-reading-note">{_e(_reason(evidence))}</p>' if evidence.reason else ""
    return f'<div class="hx-evidence-content">{paragraph}</div>{reason}'


def _section(title: str, inner: str, *, code: str, label: str = "", state: str = "") -> str:
    return (f'<section class="hx-section" aria-labelledby="hx-{code}">'
            f'<header><p class="hx-eyebrow">{_e(label)}</p>'
            f'<h2 class="hx-section-title" id="hx-{code}">{_e(title)}</h2>{state}</header>{inner}</section>')


def _changes(evidence: Evidence) -> str:
    if evidence.value is None:
        return _evidence_body(evidence)
    reading = _map(evidence.value)
    delta = reading.get("calibrated_strength_delta")
    material = reading.get("material")
    if type(material) is not bool or not _valid_number(delta):
        return _evidence_body(evidence)
    label = "Material change" if material else "Below material-change threshold"
    drivers = reading.get("primary_driver_changes")
    note = f'<p class="hx-reading-note">{_e(_reason(evidence))}</p>' if evidence.reason else ""
    return (f'<p class="hx-change"><strong class="hbe-numeric">{delta:+.1f} points</strong>'
            f' <span>calibrated strength · {label}</span></p>'
            + (_factor_table(drivers, "Primary changes by factor", change=True) if drivers else "") + note)


def _factor_table(entries: Any, label: str, *, change: bool = False) -> str:
    rows = entries if isinstance(entries, (tuple, list)) else ()
    rows = tuple(row for row in rows if isinstance(row, Mapping) and isinstance(row.get("factor"), str))
    if not rows:
        return ""
    key = "delta" if change else "contribution"
    heading = "Change" if change else "Contribution"
    body = "".join(
        f'<tr><th scope="row">{_e(row["factor"])}</th><td class="hbe-numeric">'
        + (f'{row[key]:+.2f}' if _valid_number(row.get(key)) else "—") + "</td></tr>"
        for row in rows
    )
    return (f'<div class="hx-table-scroll hbe-table-scroll" role="region" aria-label="{_e(label)}" tabindex="0">'
            f'<table class="hx-data-table"><caption>{_e(label)}</caption><thead><tr>'
            f'<th scope="col">Factor</th><th scope="col">{heading}</th></tr></thead><tbody>{body}</tbody></table></div>')


def _factor_panel(evidence: Evidence, label: str) -> str:
    table = _factor_table(evidence.value, label)
    if table:
        reason = f'<p class="hx-reading-note">{_e(_reason(evidence))}</p>' if evidence.reason else ""
        return table + reason
    return _evidence_body(evidence)


def _range_chart(snapshot: InstrumentIntelligence) -> str:
    fields = snapshot.evidence
    extremes, price = fields["extreme_intelligence"], fields["price_observation"]
    daily = _map(_map(extremes.value).get("daily"))
    low = _map(daily.get("low")).get("value")
    high = _map(daily.get("high")).get("value")
    marker = _map(price.value).get("price")
    current = extremes.status is price.status is EvidenceStatus.OBSERVED and snapshot.source_mode == "live"
    preview = extremes.status is price.status is EvidenceStatus.MODELED and snapshot.source_mode in ("demo", "fixture")
    if (not (current or preview)
            or price.observed_at != extremes.observed_at
            or not all(_valid_number(n) for n in (low, high, marker))
            or not low <= marker <= high or low == high):
        return ('<p class="hx-empty hbe-empty">No aligned daily range and midpoint to chart.</p>'
                + (_evidence_body(extremes) if extremes.value is not None else ""))
    x_end, x_start = 980, 20
    x = x_start + (x_end - x_start) * (marker - low) / (high - low)
    low_text, high_text, marker_text = map(_price, (low, high, marker))
    basis = _map(extremes.value).get("basis")
    unit = _map(price.value).get("unit")
    context = "Observed daily range" if current else "Preview daily range"
    readable = f"{context}; low {low_text}, midpoint {marker_text}, high {high_text} {unit or ''}."
    return (
        '<figure class="hx-range" aria-labelledby="hx-range-caption">'
        f'<figcaption id="hx-range-caption">{_e(context)}'
        + (f' <span>· {_e(basis)}</span>' if isinstance(basis, str) and basis else "")
        + f'</figcaption><svg width="100%" height="42" viewBox="0 0 1000 42" preserveAspectRatio="none" '
        f'role="img" aria-label="{_e(readable)}">'
        f'<path class="hx-range-track" d="M {x_start} 21 H {x_end}" vector-effect="non-scaling-stroke" />'
        f'<path class="hx-range-marker" d="M {x:.3f} 5 V 37" vector-effect="non-scaling-stroke" />'
        '</svg><div class="hx-range-labels" aria-hidden="true">'
        f'<span>Low <b class="hbe-numeric">{low_text}</b></span>'
        f'<span>Midpoint <b class="hbe-numeric">{marker_text}</b></span>'
        f'<span>High <b class="hbe-numeric">{high_text}</b></span></div></figure>'
    )


def _analytical_references(snapshot: InstrumentIntelligence) -> str:
    fields = snapshot.evidence
    auction = fields["auction_intelligence"]
    range_ev = fields["range_intelligence"]
    return (_range_chart(snapshot) + '<div class="hx-references">'
            + (f'<div><h3>Range context {_state(range_ev)}</h3>{_evidence_body(range_ev)}</div>'
               if range_ev.value is not None else "")
            + f'<div><h3>Auction context {_state(auction)}</h3>{_evidence_body(auction)}</div>'
            + '</div>')


def _coverage(snapshot: InstrumentIntelligence) -> str:
    fields = snapshot.evidence
    groups = "".join(
        f'<section class="hx-evidence-entry"><h3>{_e(label)} {_state(fields[key])}</h3>'
        f'{_evidence_body(fields[key])}</section>' for key, label in _COVERAGE_LABELS.items()
    )
    source_provenance = list(dict.fromkeys(
        (item.source, item.artifact) for evidence in fields.values() for item in evidence.provenance
    ))
    lineage = "".join(f'<li>{_e(source)} · {_e(artifact)}</li>' for source, artifact in source_provenance)
    source_detail = (f'<ul class="hx-provenance">{lineage}</ul>' if lineage
                     else '<p class="hx-empty hbe-empty">No source provenance in this snapshot.</p>')
    return ('<details class="hx-support"><summary>Supporting research, coverage &amp; lineage</summary>'
            f'<div class="hx-evidence-list">{groups}</div><h3>Source lineage</h3>{source_detail}</details>')


def instrument_markup(snapshot: InstrumentIntelligence) -> str:
    """Render one complete briefing without loading, scoring, or mutating data."""
    fields = snapshot.evidence
    assessment = fields["executive_assessment"]
    material = fields["material_changes"]
    drivers = fields["primary_drivers"]
    contradictions = fields["material_contradictions"]
    return (
        '<article class="hx-instrument" aria-labelledby="hx-instrument-title">'
        + _identity(snapshot)
        + _section("Executive assessment", _evidence_body(assessment), code="assessment",
                   label="01 / Investment view", state=_state(assessment))
        + _section("Material changes", _changes(material), code="changes",
                   label="02 / Since prior reading", state=_state(material))
        + _section(
            "Analytical references",
            '<div class="hx-thesis-grid">'
            f'<div><h3>Principal drivers {_state(drivers)}</h3>{_factor_panel(drivers, "Principal drivers")}</div>'
            f'<div><h3>Contradictions {_state(contradictions)}</h3>'
            f'{_factor_panel(contradictions, "Contradictions")}</div></div>'
            + _analytical_references(snapshot),
            code="references", label="03 / Evidence & boundaries",
        )
        + _coverage(snapshot)
        + '</article>'
    )


def render_instrument(snapshot: InstrumentIntelligence) -> None:
    st.html(instrument_markup(snapshot))
