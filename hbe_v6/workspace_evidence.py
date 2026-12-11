"""Narrow projection of published executive and explicitly qualified Structure evidence."""
from collections import Counter
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from security_redaction import redact_text

from .contracts import Evidence, EvidenceStatus, InstrumentIntelligence, Provenance

_AGE_LIMIT = timedelta(hours=24)  # Same eligible Structure window as the executive publisher.
_STRUCTURE_FIELDS = {
    "participation": "Participation Quality",
    "positioning": "Positioning Alignment",
    "confirmation": "Continuation Condition",
    "invalidation": "Invalidation Condition",
    "observed_behavior": "Observed Acceptance/Rejection",
    "structural_change": "Structure Change",
    "liquidity_hypothesis": "Inferred Auction Destination",
}
_PHASES = frozenset({"balance", "expansion", "distribution", "accumulation", "continuation", "exhaustion", "transition"})
_CONDITIONS = frozenset({"intact", "challenged", "broken", "unresolved"})
_MISSING = frozenset({"unknown", "unavailable", "none", "n/a", "null", "not available", "—", "-"})


def _mapping(value):
    return value if isinstance(value, Mapping) else {}


def _text(value, cap=240):
    if not isinstance(value, str):
        return None
    sanitized = " ".join(redact_text(value).split())
    if not sanitized or sanitized.casefold() in _MISSING:
        return None
    return sanitized[:cap]


def _timestamp(raw):
    if isinstance(raw, str):
        try:
            raw = datetime.fromisoformat(raw)
        except ValueError:
            return None
    return raw.astimezone(timezone.utc) if isinstance(raw, datetime) and raw.utcoffset() is not None else None


def _published_assessment(item, runtime):
    if item.instrument["id"] != "XAGUSD" or not item.runtime_id or item.source_mode != "live":
        return None
    if (runtime.get("runtime_id") != item.runtime_id or runtime.get("target_instrument") != "XAGUSD"
            or runtime.get("runtime_version") != "HEL-035.runtime.1.0.0"):
        return None
    section = _mapping(_mapping(runtime.get("sections")).get("executive_market_assessment"))
    if (section.get("target_instrument") != "XAGUSD" or section.get("section_id") != "executive_market_assessment"
            or section.get("production_effect") != "none" or section.get("evidence_state") != "production_authoritative"):
        return None
    fetched = _timestamp(runtime.get("generated_at"))
    published = _timestamp(section.get("as_of"))
    if not fetched or not published or not published <= fetched <= item.generated_at:
        return None
    origin = (Provenance("HEL-035 published executive assessment", "HEL_035_Runtime", "executive_market_assessment"),)
    if (section.get("freshness_status") in ("stale", "delayed")
            or item.generated_at - published > _AGE_LIMIT):
        return Evidence(EvidenceStatus.STALE, published_at=published, provenance=origin,
                        reason="The published executive assessment is stale or delayed; its prose is withheld.")
    if section.get("source_status") not in ("available", "partial") or section.get("freshness_status") != "current":
        return None
    details = _mapping(section.get("dashboard_summary"))
    values = {key: value for key, raw, cap in (
        ("assessment", details.get("paragraph") or section.get("operator_summary"), 650),
        ("market_state", details.get("current_market_state") or section.get("current_state"), 120),
        ("primary_risk", details.get("primary_risk") or section.get("primary_risk"), 240),
        ("required_confirmation", details.get("required_confirmation") or section.get("required_confirmation"), 240),
    ) if (value := _text(raw, cap))}
    if not values:
        return None
    return Evidence(EvidenceStatus.MODELED, values, published_at=published, provenance=origin,
                    reason=("Published synthesis; some source inputs were unavailable."
                            if section.get("source_status") == "partial" else "Published synthesis; not a market observation."))


def _structure(item, rows):
    symbol = item.instrument["id"]
    if item.source_mode != "live":
        return None
    candidates = []
    has_unqualified = False
    for row in rows:
        row = _mapping(row)
        if (row.get("Instrument") or row.get("Asset")) != symbol:
            continue
        stamp = _timestamp(row.get("As Of") or row.get("Last Updated") or row.get("Timestamp"))
        source = _text(row.get("Source"), 120)
        quality = _text(row.get("Quality"), 40)
        if not stamp:
            has_unqualified = True
            continue
        if stamp <= item.generated_at:
            candidates.append((stamp, source, quality, row))
    if not candidates:
        return Evidence(EvidenceStatus.UNAVAILABLE,
                        reason=("The Structure record lacks a verified source, quality, or timezone-aware timestamp."
                                if has_unqualified else "No source-attributed Structure record is published for this instrument."))
    stamp, source, quality, row = max(candidates, key=lambda entry: entry[0])
    if Counter(entry[0] for entry in candidates)[stamp] != 1:
        return Evidence(EvidenceStatus.UNAVAILABLE, reason="Multiple Structure records share the latest observation time.")
    if not source or not quality or quality.casefold() not in ("valid", "validated", "verified"):
        return Evidence(EvidenceStatus.UNAVAILABLE,
                        reason="The latest Structure record lacks a verified source or quality designation.")
    origin = (Provenance("Source-attributed Structure", "Structure", symbol),)
    if item.generated_at - stamp > _AGE_LIMIT:
        return Evidence(EvidenceStatus.STALE, observed_at=stamp, provenance=origin,
                        reason="The source-attributed Structure record is outside its 24-hour eligibility window.")
    values = {key: value for key, column in _STRUCTURE_FIELDS.items() if (value := _text(row.get(column)))}
    phase = _text(row.get("Auction Phase"))
    condition = _text(row.get("Structural Condition"))
    if phase and phase.casefold() in _PHASES:
        values["phase"] = phase
    if condition and condition.casefold() in _CONDITIONS:
        values["structural_condition"] = condition
    if not values:
        return Evidence(EvidenceStatus.UNAVAILABLE, reason="The qualified Structure record has no supported thesis fields.")
    return Evidence(EvidenceStatus.MODELED, {**values, "verified_order_book": False}, observed_at=stamp,
                    provenance=origin, reason="Source-attributed structure context; not a verified order book.")


def enrich_workspace(item: InstrumentIntelligence, *, runtime=None, structure_rows=()) -> InstrumentIntelligence:
    """Add eligible published context only; never alter market observations or scores."""
    fields = dict(item.evidence)
    assessment = _published_assessment(item, _mapping(runtime))
    if assessment is not None:
        fields["executive_assessment"] = assessment
    thesis = _structure(item, structure_rows)
    if thesis is not None:
        fields["thesis_evolution"] = thesis
    return replace(item, evidence=fields)
