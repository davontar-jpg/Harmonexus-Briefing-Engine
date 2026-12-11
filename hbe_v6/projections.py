"""Read-only selection for future consumers of the same intelligence object."""
from enum import Enum

from .contracts import FACETS, InstrumentIntelligence

PROJECTION_SCHEMA = "harmonexus.instrument-intelligence-projection.v1"


class Consumer(str, Enum):
    INSTRUMENT_WORKSPACE = "instrument_workspace"
    GLOBAL_COMMAND_CENTER = "global_command_center"
    OPPORTUNITY_RADAR = "opportunity_radar"
    TELEGRAM = "telegram"
    EMAIL = "email"
    HISTORICAL_ARCHIVE = "historical_archive"


_SUMMARY = (
    "direction", "directional_score", "confidence", "regime", "regime_age", "primary_drivers",
    "material_contradictions", "material_changes", "data_freshness",
)
_FACETS = {
    Consumer.INSTRUMENT_WORKSPACE:FACETS,
    Consumer.GLOBAL_COMMAND_CENTER:_SUMMARY+("executive_assessment","intermarket_relationships","relevant_calendar_events"),
    Consumer.OPPORTUNITY_RADAR:_SUMMARY+("positioning","auction_intelligence","operational_validation","research_qualification"),
    Consumer.TELEGRAM:_SUMMARY+("executive_assessment","price_observation","trend_preservation","relevant_calendar_events"),
    Consumer.EMAIL:FACETS,
    Consumer.HISTORICAL_ARCHIVE:FACETS,
}


def project(instrument: InstrumentIntelligence, consumer: Consumer) -> dict:
    """Select evidence; never alter values, rank instruments, or deliver content."""
    if not isinstance(consumer,Consumer):
        raise ValueError("Select a registered V6 consumer.")
    packet = instrument.to_dict()
    packet["canonical_schema"] = packet["schema"]
    packet["schema"] = PROJECTION_SCHEMA
    packet["consumer"] = consumer.value
    if consumer not in (Consumer.INSTRUMENT_WORKSPACE,Consumer.HISTORICAL_ARCHIVE):
        identity = packet["instrument"]
        packet["instrument"] = {key:identity[key] for key in ("id","display_symbol","name","asset_class")}
    packet["evidence"] = {key:packet["evidence"][key] for key in _FACETS[consumer]}
    return packet
