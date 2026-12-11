"""Read-only assembly over values already obtained by the existing application."""
from collections.abc import Iterable, Mapping
from datetime import datetime
from types import MappingProxyType
import json

from .contracts import FACETS, SOURCE_MODES, Evidence, EvidenceStatus, InstrumentIntelligence, format_timestamp
from .legacy import project_legacy_evidence
from .registry import load_registry

MAX_CHUNKS = 32
MAX_RUNTIME_BYTES = 1_440_000


class RuntimeContractError(ValueError):
    """Malformed, incomplete, or unrecognized canonical transport."""


def _int(value):
    if isinstance(value,bool) or not isinstance(value,(int,float,str)):
        raise RuntimeContractError("Invalid HEL-035 chunk coordinates.")
    try:
        if isinstance(value,str) and not value.isdecimal():
            raise ValueError
        number = int(value)
        if not isinstance(value,str) and value != number:
            raise ValueError
        return number
    except (ValueError, OverflowError):
        raise RuntimeContractError("Invalid HEL-035 chunk coordinates.") from None


def _unique_pairs(items):
    result = {}
    for key,value in items:
        if key in result:
            raise RuntimeContractError("Duplicate property in HEL-035 transport.")
        result[key] = value
    return result


def _invalid_number(_):
    raise RuntimeContractError("HEL-035 transport contains a non-JSON number.")


def decode_hel035(runtime_rows: Iterable[Mapping]) -> dict | None:
    """Decode the current snapshot only. Never choose one of several conflicting IDs."""
    parts = {}
    reference = None
    length = None
    total_bytes = 0
    for row in runtime_rows:
        if not isinstance(row, Mapping):
            raise RuntimeContractError("Invalid HEL-035 row.")
        if not row.get("Runtime ID") and not row.get("Payload Chunk"):
            continue  # blank worksheet rows
        index, count = _int(row.get("Chunk Index")), _int(row.get("Chunk Count"))
        key, chunk = row.get("Runtime ID"), row.get("Payload Chunk")
        if not isinstance(key,str) or not key.startswith("HEL-035:") or len(key)>100 or not isinstance(chunk,str) or not chunk:
            raise RuntimeContractError("Invalid HEL-035 identifiers or chunk text.")
        if reference is None:
            reference,length = key,count
        if key!=reference or count!=length or not 1<=index<=count<=MAX_CHUNKS or index in parts:
            raise RuntimeContractError("Mixed, duplicate, or oversized HEL-035 transport.")
        try:
            total_bytes += len(chunk.encode("utf-8"))
        except UnicodeEncodeError:
            raise RuntimeContractError("Invalid Unicode in HEL-035 transport.") from None
        if total_bytes>MAX_RUNTIME_BYTES:
            raise RuntimeContractError("HEL-035 payload exceeds its declared bound.")
        parts[index] = chunk
    if not parts:
        return None
    if len(parts)!=length:
        raise RuntimeContractError("Incomplete HEL-035 transport.")
    try:
        packet = json.loads("".join(parts[i] for i in range(1,length+1)),
                            object_pairs_hook=_unique_pairs, parse_constant=_invalid_number)
    except (json.JSONDecodeError, RecursionError):
        raise RuntimeContractError("Invalid HEL-035 JSON.") from None
    if (not isinstance(packet,dict) or packet.get("runtime_id")!=reference or
        packet.get("runtime_version")!="HEL-035.runtime.1.0.0" or packet.get("target_instrument")!="XAGUSD"):
        raise RuntimeContractError("Unrecognized HEL-035 packet identity/version/scope.")
    operational = packet.get("operational_intelligence")
    if operational is not None and (not isinstance(operational,dict) or operational.get("schema")!="harmonexus.operational-auction.v1"):
        raise RuntimeContractError("Unrecognized HEL-035 operational version.")
    return packet


def build_snapshot(
    score_rows: Iterable[Mapping], *, now: datetime, source_mode: str,
    runtime_rows: Iterable[Mapping] = (), trend: Mapping | None = None,
) -> Mapping[str, InstrumentIntelligence]:
    """Canonical seam for all future consumers; does not refresh or persist anything."""
    if now is None or source_mode not in SOURCE_MODES:
        raise ValueError("Specify an explicit source mode and snapshot time.")
    format_timestamp(now)
    registry = load_registry()
    scores = {}
    ambiguous = set()
    for row in score_rows:
        if not isinstance(row, Mapping):
            continue
        key = row.get("Instrument")
        if not isinstance(key,str) or key not in registry:
            continue
        if key in scores:
            ambiguous.add(key)
        scores[key] = row
    error = False
    try:
        runtime = decode_hel035(runtime_rows)
    except RuntimeContractError:
        runtime,error = None,True
    result = {}
    for symbol,entry in registry.items():
        targeted = runtime if runtime and runtime["target_instrument"]==symbol else None
        evidence = project_legacy_evidence(
            symbol,score=scores.get(symbol) if symbol not in ambiguous else None,runtime=targeted,
            now=now,source_mode=source_mode,trend=trend if symbol=="XAGUSD" else None,
        )
        if "trend_preservation_research" not in entry.supported_modules:
            evidence["trend_preservation"] = Evidence(
                EvidenceStatus.UNSUPPORTED, reason="No trend-preservation module is registered for this instrument."
            )
        reason = "ambiguous_score_rows" if symbol in ambiguous else "not_available_in_current_sources"
        for field in FACETS:
            evidence.setdefault(field,Evidence(EvidenceStatus.UNAVAILABLE,reason=reason))
        if error and symbol=="XAGUSD":
            for field in ("price_observation","range_intelligence","extreme_intelligence","auction_intelligence",
                          "session_intelligence","session_convention","operational_validation"):
                if evidence[field].status in (EvidenceStatus.UNAVAILABLE,EvidenceStatus.UNSUPPORTED):
                    evidence[field] = Evidence(EvidenceStatus.UNAVAILABLE,reason="invalid_runtime_transport")
        result[symbol] = InstrumentIntelligence(
            entry.to_dict(),evidence,now,source_mode,targeted["runtime_id"] if targeted else None,
        )
    return MappingProxyType(result)


def build_workbook_snapshot(
    frames: Mapping, *, now: datetime, source_mode: str, trend: Mapping | None = None,
) -> Mapping[str, InstrumentIntelligence]:
    """Accept frames already read by V5; no cache, workbook or dashboard import."""
    def records(name):
        frame = frames.get(name)
        return () if frame is None else frame.to_dict(orient="records")

    return build_snapshot(records("Instrument_Scores"), now=now, source_mode=source_mode,
                          runtime_rows=records("HEL_035_Runtime"), trend=trend)
