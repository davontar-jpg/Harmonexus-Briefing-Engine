"""Versioned instrument intelligence. No acquisition, scoring, or presentation."""
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from math import isfinite
from types import MappingProxyType
import re

SCHEMA = "harmonexus.instrument-intelligence.v1"
FACETS = (
    "price_observation", "session_convention", "direction", "directional_score",
    "confidence", "regime", "regime_age", "primary_drivers", "material_contradictions",
    "material_changes", "executive_assessment", "fundamental_relationships",
    "intermarket_relationships", "positioning", "range_intelligence", "extreme_intelligence",
    "session_intelligence", "auction_intelligence", "trend_preservation", "historical_analogs",
    "seasonality", "relevant_calendar_events", "thesis_evolution", "data_freshness",
    "research_qualification", "operational_validation",
)
SOURCE_MODES = ("live", "demo", "archive", "fixture")


class EvidenceStatus(str, Enum):
    OBSERVED = "observed"
    HISTORICAL_DESCRIPTIVE = "historical_descriptive"
    MODELED = "modeled"
    VALIDATED_OPERATIONAL = "validated_operational"
    STALE = "stale"
    UNSUPPORTED = "unsupported"
    UNAVAILABLE = "unavailable"


_ABSENT = (EvidenceStatus.UNSUPPORTED, EvidenceStatus.UNAVAILABLE)
_PRIVATE_KEY = re.compile(
    r"(?:^|_)(?:token|secret|authorization|credential|password|private_key|api_key|recipient|webhook_url)(?:_|$)",
    flags=re.IGNORECASE,
)


def format_timestamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Evidence timestamps must have an explicit UTC offset.")
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _freeze(value, depth=0):
    """Accept immutable JSON data, not live SDK objects or unsafe payload keys."""
    if depth > 10:
        raise ValueError("Evidence value is too deeply nested.")
    if value is None or isinstance(value, (str, bool, int)):
        if isinstance(value, str) and len(value) > 16000:
            raise ValueError("Evidence text exceeds the contract limit.")
        return value
    if isinstance(value, float) and isfinite(value):
        return value
    if isinstance(value, (list, tuple)) and len(value) <= 300:
        return tuple(_freeze(x, depth+1) for x in value)
    if isinstance(value, Mapping) and len(value) <= 150:
        if any(not isinstance(key, str) or _PRIVATE_KEY.search(key) for key in value):
            raise ValueError("Evidence contains an invalid or private key.")
        return MappingProxyType({key:_freeze(item, depth+1) for key,item in value.items()})
    raise ValueError("Evidence value is not bounded, finite JSON.")


def _thaw(value):
    if isinstance(value, Mapping):
        return {key:_thaw(item) for key,item in value.items()}
    if isinstance(value, tuple):
        return [_thaw(item) for item in value]
    return value


def _text(value, *, limit=300):
    return isinstance(value,str) and bool(value.strip()) and len(value)<=limit and bool(
        not re.search(r"[\x00-\x1f\x7f]",value)
    )


@dataclass(frozen=True, slots=True)
class Provenance:
    source: str
    artifact: str
    reference: str | None = None

    def __post_init__(self):
        if not _text(self.source) or not _text(self.artifact) or self.reference is not None and not _text(self.reference):
            raise ValueError("Use nonempty bounded provenance text.")

    def to_dict(self):
        return {"source":self.source,"artifact":self.artifact,"reference":self.reference}


@dataclass(frozen=True, slots=True)
class Evidence:
    status: EvidenceStatus
    value: object = None
    observed_at: datetime | None = None
    provenance: tuple[Provenance, ...] = ()
    reason: str | None = None
    published_at: datetime | None = None

    def __post_init__(self):
        if not isinstance(self.status,EvidenceStatus):
            raise ValueError("Evidence must have a recognized authority state.")
        format_timestamp(self.observed_at)
        format_timestamp(self.published_at)
        if self.observed_at is not None and self.published_at is not None and self.observed_at > self.published_at:
            raise ValueError("An observation cannot postdate its publication.")
        provenance = tuple(self.provenance)
        if len(provenance)>16 or any(not isinstance(item,Provenance) for item in provenance):
            raise ValueError("Evidence requires bounded typed provenance.")
        object.__setattr__(self,"provenance",provenance)
        if self.reason is not None and not _text(self.reason,limit=480):
            raise ValueError("Evidence reason must be bounded plain text.")
        if self.status in _ABSENT:
            if self.value is not None or not self.reason:
                raise ValueError("Unsupported or unavailable evidence requires a reason and a null value.")
        elif self.status is EvidenceStatus.STALE:
            if not self.reason or self.value is not None and (
                not provenance or self.observed_at is None and self.published_at is None
            ):
                raise ValueError("Retained stale evidence needs a reason, provenance and a known time.")
        else:
            if self.value is None or not provenance:
                raise ValueError("Populated evidence requires a value and provenance.")
            if self.status is EvidenceStatus.OBSERVED and self.observed_at is None:
                raise ValueError("An observed value requires an observation timestamp.")
            if self.status is EvidenceStatus.VALIDATED_OPERATIONAL and self.observed_at is None and self.published_at is None:
                raise ValueError("Operational validation requires an observation or publication timestamp.")
        object.__setattr__(self,"value",_freeze(self.value))

    def to_dict(self):
        return {"status":self.status.value,"value":_thaw(self.value),
                "observed_at":format_timestamp(self.observed_at),"published_at":format_timestamp(self.published_at),
                "provenance":[item.to_dict() for item in self.provenance],"reason":self.reason}


@dataclass(frozen=True, slots=True)
class InstrumentIntelligence:
    instrument: Mapping
    evidence: Mapping[str, Evidence]
    generated_at: datetime
    source_mode: str
    runtime_id: str | None = None

    def __post_init__(self):
        identity = _freeze(self.instrument)
        if not isinstance(identity,Mapping) or any(not _text(identity.get(key)) for key in ("id","display_symbol","name","asset_class")):
            raise ValueError("Instrument identity, symbol, name and class are required.")
        if self.source_mode not in SOURCE_MODES or self.generated_at is None:
            raise ValueError("Specify an explicit source mode and snapshot time.")
        format_timestamp(self.generated_at)
        if self.runtime_id is not None and not _text(self.runtime_id):
            raise ValueError("Invalid canonical runtime reference.")
        fields = dict(self.evidence)
        if set(fields)!=set(FACETS) or any(not isinstance(e,Evidence) for e in fields.values()):
            raise ValueError("The snapshot must carry every named facet, even when unknown.")
        for value in fields.values():
            if self.source_mode != "live" and value.status in (EvidenceStatus.OBSERVED, EvidenceStatus.VALIDATED_OPERATIONAL):
                raise ValueError("Non-live snapshots cannot carry current or operational evidence.")
            if any(t is not None and t>self.generated_at for t in (value.observed_at,value.published_at)):
                raise ValueError("Evidence cannot postdate its snapshot.")
        object.__setattr__(self,"instrument",identity)
        object.__setattr__(self,"evidence",MappingProxyType({key:fields[key] for key in FACETS}))

    def to_dict(self):
        return {"schema":SCHEMA,"instrument":_thaw(self.instrument),"generated_at":format_timestamp(self.generated_at),
                "source_mode":self.source_mode,"runtime_id":self.runtime_id,
                "evidence":{name:ev.to_dict() for name,ev in self.evidence.items()}}
