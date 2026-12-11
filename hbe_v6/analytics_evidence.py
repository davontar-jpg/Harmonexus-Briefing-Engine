"""Attach qualified research to the shared packet without taking market authority."""
from dataclasses import replace
from statistics import median

from .analytics_analogs import HistoricalAnalog
from .analytics_temporal import TemporalStudy
from .contracts import Evidence, EvidenceStatus, InstrumentIntelligence, Provenance


def attach_research_evidence(
    item: InstrumentIntelligence, *, temporal: TemporalStudy | None = None,
    analog: HistoricalAnalog | None = None, authorized_historical: bool = False,
) -> InstrumentIntelligence:
    """Append optional descriptive research. No current, score, or replay claim is rewritten.

    The caller must attest rights and historical provenance for the supplied
    study. Synthetic previews cannot be attached to a canonical packet by this
    bridge. New analogs must have been available at the snapshot time.
    """
    if authorized_historical is not True or item.source_mode in ("fixture", "demo"):
        return item
    symbol, stamp = item.instrument["id"], item.generated_at
    evidence = dict(item.evidence)

    def add(name, value, artifact, at, reason):
        if evidence[name].status in (EvidenceStatus.UNAVAILABLE, EvidenceStatus.UNSUPPORTED):
            # An unsupported *live* runtime may still have separately authorized
            # historical research; the new state cannot grant live coverage.
            evidence[name] = Evidence(EvidenceStatus.HISTORICAL_DESCRIPTIVE, value, published_at=at,
                                      provenance=(Provenance("Authorized historical research", artifact, symbol),),
                                      reason=reason)

    if (isinstance(temporal, TemporalStudy) and temporal.instrument == symbol
            and temporal.status == "historical_descriptive"
            and item.instrument.get("price_unit") in (None, temporal.price_unit)
            and temporal.as_of.utcoffset() is not None and temporal.as_of <= stamp and temporal.daily):
        widths = {"daily": temporal.daily, "weekly": temporal.weekly, "monthly": temporal.monthly}
        add("range_intelligence", {
            "unit": temporal.price_unit, "calendar_basis": "Supplied venue sessions",
            "completed_periods": {name: {"n": len(periods), "median_width": median(p.width for p in periods)}
                                  for name, periods in widths.items() if periods},
        }, "Instrument temporal study", temporal.as_of,
            "Completed periods only; not today's remaining range or an intraday forecast.")
        add("extreme_intelligence", {
            "daily_periods": len(temporal.daily),
            "weekly_periods": len(temporal.weekly), "monthly_periods": len(temporal.monthly),
            "local_timezone": temporal.timezone, "event_observations": len(temporal.event_timing),
        }, "Instrument temporal study", temporal.as_of,
            "Descriptive extreme timing coverage; no event forecast or inferred intrabar ordering.")
    if (isinstance(analog, HistoricalAnalog) and analog.instrument == symbol
            and analog.qualification == "historical_descriptive"
            and analog.cohort_through <= analog.available_at <= stamp):
        add("historical_analogs", {
            "horizon": analog.horizon, "unit": analog.unit, "sample_size": analog.sample_size,
            "historical_median": analog.historical_median, "historical_low": analog.historical_low,
            "historical_high": analog.historical_high, "unconditional_fit_median": analog.baseline_median,
        }, "Frozen analog study", analog.available_at,
            "Comparable historical outcomes only; these are not live forecasts or execution references.")
    if all(value is item.evidence[key] for key, value in evidence.items()):
        return item
    return replace(item, evidence=evidence)
