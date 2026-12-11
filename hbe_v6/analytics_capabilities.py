"""Evidence-gated capability inventory. No capability flag changes production scores."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from enum import Enum
from types import MappingProxyType

from .analytics_analogs import HistoricalAnalog
from .contracts import EvidenceStatus, InstrumentIntelligence
from .registry import load_registry

CAPABILITIES = (
    ("live_price", "Live price intelligence"), ("historical_ohlc", "Historical OHLC"),
    ("intraday", "Intraday analysis"), ("daily", "Daily analysis"), ("weekly", "Weekly analysis"),
    ("monthly", "Monthly analysis"), ("trend_preservation", "Trend preservation"),
    ("range_completion", "Range completion"), ("extreme_timing", "Extreme timing"),
    ("session_behavior", "Session behavior"), ("auction", "Auction analysis"), ("positioning", "Positioning"),
    ("intermarket", "Intermarket relationships"), ("event_conditioning", "Event conditioning"),
    ("historical_analogs", "Historical analogs"), ("seasonality", "Seasonality"),
    ("operational_validation", "Operational validation"),
)


class CapabilityState(str, Enum):
    OBSERVED = "observed"
    HISTORICAL = "historical_descriptive"
    CONTEXT = "modeled_context"
    VALIDATED_SCOPE = "validated_scope"
    STALE = "stale"
    UNSUPPORTED = "unsupported"
    UNAVAILABLE = "unavailable"
    PREVIEW = "synthetic_preview"


@dataclass(frozen=True)
class Capability:
    key: str
    label: str
    state: CapabilityState
    evidence: str
    limitation: str

    def to_dict(self):
        return {**asdict(self), "state": self.state.value}


@dataclass(frozen=True)
class QualifiedCoverage:
    """Bounded outputs of source-specific readers, not entitlement declarations."""
    temporal_cohorts: tuple[Mapping, ...] = ()
    silver_research: frozenset[str] = frozenset()
    archive_resolutions: tuple[str, ...] = ()
    modeled_peers: int = 0
    historical_pairs: int = 0
    yield_reference: str | None = None
    positioning_report: str | None = None
    positioning_stale: bool = False
    analog: HistoricalAnalog | None = None


def rollout_order() -> tuple[str, ...]:
    """Data readiness is evaluated separately from this implementation preference."""
    items = load_registry()

    def priority(symbol):
        if symbol == "XAGUSD":
            return 0
        if symbol in ("GOLD", "PLATINUM"):
            return 1
        if symbol in ("EURUSD", "GBPUSD", "USDJPY", "EURJPY", "GBPJPY"):
            return 2
        if items[symbol].asset_class == "equity":
            return 3
        if symbol == "COPPER":
            return 4
        return 5

    return tuple(sorted(items, key=priority))


def assess_capabilities(
    item: InstrumentIntelligence, coverage: QualifiedCoverage | None = None,
) -> Mapping[str, Capability]:
    sources = coverage or QualifiedCoverage()
    fields = item.evidence
    symbol, mode = item.instrument["id"], item.source_mode
    labels = dict(CAPABILITIES)
    unavailable = CapabilityState.UNAVAILABLE
    historical = CapabilityState.HISTORICAL
    results = {}

    def put(key, state, source, limit):
        results[key] = Capability(key, labels[key], state, source, limit)

    def missing(key, reason, source="No qualifying input"):
        put(key, unavailable, source, reason)

    def historical_if(key, eligible, source, scope, otherwise):
        if eligible:
            put(key, historical, source, scope)
        else:
            missing(key, otherwise)

    def observed(facet):
        return mode == "live" and fields[facet].status is EvidenceStatus.OBSERVED and fields[facet].value is not None

    def scope_fields(facet):
        value = fields[facet].value
        return value if isinstance(value, Mapping) else {}

    price = fields["price_observation"]
    if observed("price_observation"):
        put("live_price", CapabilityState.OBSERVED, "Published closed-bar observation",
            "Indicative provider value; not a verified resting order or executable broker quote.")
    elif price.status is EvidenceStatus.STALE:
        put("live_price", CapabilityState.STALE, "Last published observation", "Fresh price is withheld.")
    elif mode in ("demo", "fixture") and price.value is not None:
        put("live_price", CapabilityState.PREVIEW, "Synthetic input", "Not a live market observation.")
    elif item.instrument["asset_class"] == "rate":
        put("live_price", CapabilityState.UNSUPPORTED, "Treasury reference instrument",
            "A published yield is not a live spot price or executable quote.")
    else:
        missing("live_price", "No qualified market observation for this instrument. A score is not a price.")

    archive = tuple(res for res in sources.archive_resolutions if res in ("M5", "M15", "H1", "H4", "D", "W", "M"))
    historical_if("historical_ohlc", bool(archive), "Explicitly authorized archive",
                  f"{', '.join(dict.fromkeys(archive))} available; history only.",
                  "An authorized raw series is not attached. Published aggregates are not OHLC."
                  if symbol != "XAGUSD" else "The private reader is opt-in; no authorized raw series is attached.")

    cohorts = sources.temporal_cohorts
    # Silver studies may not be passed through to other types, even by the caller.
    silver = sources.silver_research if symbol == "XAGUSD" else frozenset()
    names = {name for cohort in cohorts for name, _ in cohort.get("conditions", ())}
    weekly = any(cohort.get("frequencies") for cohort in cohorts)
    seasonality = bool({"Strongest month in study", "Weakest month in study"} & names)
    intraday = "Hour with largest historical average range" in names
    weekday = "Strongest weekday in study" in names
    sessions = "Recorded session tendency" in names
    archive_label = "Pinned, separate historical research cohorts"
    ranges = scope_fields("range_intelligence") if observed("range_intelligence") else {}
    descriptive_ranges = (scope_fields("range_intelligence").get("completed_periods", {})
                          if fields["range_intelligence"].status is EvidenceStatus.HISTORICAL_DESCRIPTIVE else {})
    descriptive_ranges = descriptive_ranges if isinstance(descriptive_ranges, Mapping) else {}
    descriptive_extremes = (scope_fields("extreme_intelligence")
                            if fields["extreme_intelligence"].status is EvidenceStatus.HISTORICAL_DESCRIPTIVE else {})

    if observed("price_observation") and scope_fields("price_observation").get("bar_interval_minutes") is not None:
        put("intraday", CapabilityState.OBSERVED, "Qualified closed-bar observation", "One published view, not a full intraday series.")
    else:
        historical_if("intraday", intraday or "extreme_timing" in silver, archive_label,
                      "Descriptive only, within the original provider calendar.", "No qualified intraday study is attached.")
    if ranges.get("daily") is not None:
        put("daily", CapabilityState.OBSERVED, "Published developing range", "Coverage follows the provider window.")
    elif sources.yield_reference:
        put("daily", CapabilityState.OBSERVED, sources.yield_reference,
            "Dated reference yield; no daily OHLC, range or executable quote is inferred.")
    else:
        historical_if("daily", weekday or "daily" in silver or "daily" in descriptive_ranges,
                      archive_label if "daily" not in descriptive_ranges else "Authorized venue temporal study",
                      "Descriptive context, not live daily OHLC.",
                      "No qualified daily analytical result or reference observation.")
    if ranges.get("weekly") is not None:
        put("weekly", CapabilityState.OBSERVED, "Published developing range", "Requires complete covered provider sessions.")
    else:
        historical_if("weekly", weekly or "weekly" in silver or "weekly" in descriptive_ranges,
                      archive_label if "weekly" not in descriptive_ranges else "Authorized venue temporal study",
                      "Historical weekly timing or range only.", "No qualified weekly result is supported.")
    historical_if("monthly", seasonality or "monthly" in descriptive_ranges,
                  archive_label if "monthly" not in descriptive_ranges else "Authorized venue temporal study",
                  "Completed historical venue periods; no current forecast or operational trail."
                  if "monthly" in descriptive_ranges else
                  "Seasonal context only; no monthly OHLC, extreme forecast, or operational trail.",
                  "No qualified monthly result is supported.")
    historical_if("trend_preservation", "trend_preservation" in silver, "Approved Silver historical trail",
                  "Daily/weekly are historical; broker conversion is assumed, monthly and live-volatility adjustments are pending.",
                  "No qualified instrument-specific trend study; no Silver borrowing.")
    missing("range_completion", "No approved remaining-range forecast. A developing range or archive median is not an estimate of what remains.")
    historical_if("extreme_timing", weekly or "extreme_timing" in silver or bool(descriptive_extremes),
                  "Authorized venue temporal study" if descriptive_extremes else archive_label,
                  "Observed frequencies with cohort-specific windows, not forward probabilities.",
                  "No qualified historical extreme timing for this instrument.")
    if observed("session_intelligence"):
        put("session_behavior", CapabilityState.OBSERVED, "Published market-center windows",
            "Market-center observations are not proof of broker sessions or holiday coverage.")
    else:
        historical_if("session_behavior", sessions or "session_behavior" in silver, archive_label,
                      "Original cohort's sessions only.", "No qualified intraday session evidence.")
    auction = fields["auction_intelligence"]
    if observed("price_observation") and auction.status is EvidenceStatus.MODELED and auction.value:
        put("auction", CapabilityState.CONTEXT, "Published closed-bar boundary interpretation",
            "Conditional context; does not establish order-book liquidity.")
    elif price.status is EvidenceStatus.STALE:
        put("auction", CapabilityState.STALE, "Expired closed-bar observation", "Current auction claims are withheld.")
    else:
        missing("auction", "No fresh aligned closed-bar boundary interpretation.")

    if sources.positioning_report:
        state = CapabilityState.STALE if sources.positioning_stale else CapabilityState.OBSERVED
        put("positioning", state, sources.positioning_report,
            "Registered futures proxy, not spot positioning or a directional recommendation.")
    else:
        missing("positioning", "No dated, qualified report for a registered futures proxy.")
    if sources.historical_pairs:
        put("intermarket", historical, "Published pair-specific history", "Association only; not current confirmation or causation.")
    elif sources.modeled_peers:
        put("intermarket", CapabilityState.CONTEXT, "Dated related instrument models",
            "Peer model agreement is not return correlation or causal evidence.")
    else:
        missing("intermarket", "Relationships are defined, but comparable dated pair evidence is not attached.")
    historical_if("event_conditioning", "event_conditioning" in silver or bool(descriptive_extremes.get("event_observations")),
                  "Authorized event-conditioned temporal study" if descriptive_extremes.get("event_observations")
                  else "Pinned Silver archive event distributions",
                  "Historical release cohorts only; not a calibrated event forecast.",
                  "A calendar schedule does not establish a tested event-response cohort.")
    if (sources.analog is not None and sources.analog.instrument == symbol
            and sources.analog.qualification == "historical_descriptive"
            and sources.analog.cohort_through <= sources.analog.available_at <= item.generated_at):
        put("historical_analogs", historical, "Frozen analog study that met held-out baseline criteria",
            "Historic neighbors only. No live forecast or execution promotion.")
    elif fields["historical_analogs"].status is EvidenceStatus.HISTORICAL_DESCRIPTIVE:
        put("historical_analogs", historical, "Published descriptive analog evidence",
            "Historical comparisons only; no forecast or execution promotion.")
    else:
        if "analog_rejected" in silver:
            missing("historical_analogs", "Archived evaluations did not qualify. No analog forecast is shown.",
                    "Retained Silver validation")
        else:
            missing("historical_analogs", "No out-of-sample qualified analog study is attached.")
    historical_if("seasonality", seasonality, archive_label, "Observed market-calendar tendencies, not live direction.",
                  "No qualified seasonal cohort attached.")
    validation = fields["operational_validation"]
    if (mode == "live" and validation.status is EvidenceStatus.VALIDATED_OPERATIONAL
            and scope_fields("operational_validation").get("scope") == "current closed-bar observation only"):
        put("operational_validation", CapabilityState.VALIDATED_SCOPE, "Closed-bar observation validation",
            "Market-data boundary only. No broker point, trading stop or execution eligibility was established.")
    else:
        missing("operational_validation", "No operational reference has passed broker/unit, session, and independent evaluation gates.")
    return MappingProxyType({key: results[key] for key, _ in CAPABILITIES})


def capability_matrix(universe: Mapping, coverage: Mapping[str, QualifiedCoverage] | None = None) -> Mapping:
    """Return the complete ordered matrix; missing registry members are never fabricated."""
    if set(universe) != set(load_registry()) or any(
        item.instrument["id"] != key for key, item in universe.items()
    ):
        raise ValueError("Capability coverage requires the complete canonical instrument universe.")
    available = coverage or {}
    return MappingProxyType({key: assess_capabilities(universe[key], available.get(key)) for key in rollout_order()})


def capability_notes(rows: Iterable[Capability]) -> tuple[str, ...]:
    """Concise scope notes; the inventory never issues an independent market direction."""
    selected = {"live_price", "trend_preservation", "operational_validation"}
    return tuple(f"{row.label}: {row.limitation}" for row in rows
                 if row.key in selected and row.state in (CapabilityState.OBSERVED, CapabilityState.HISTORICAL,
                                                          CapabilityState.STALE, CapabilityState.VALIDATED_SCOPE))
