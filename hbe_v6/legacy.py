"""Bounded, read-only projection from existing V5 evidence into the V6 contract.

Callers must supply a single Instrument_Scores row and an already-decoded,
version-checked operational runtime. This module has no data acquisition,
rendering, notification, or workbook write dependencies.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
from math import isclose, isfinite
from typing import Any

from directional_display import signed_bias

from .contracts import SOURCE_MODES, Evidence, EvidenceStatus, Provenance

_DIRECTIONS = ("Bullish", "Bearish", "Neutral")
_REGIMES = (*_DIRECTIONS, "Fragmented")
_FACTORS = frozenset(
    "DXY REAL10Y US2Y US5Y US10Y US30Y POSITIONING COMMERCIAL OI RISK TREND FED INFLATION".split()
)
_AUCTION_FIELDS = ("price_observation", "session_convention", "range_intelligence", "extreme_intelligence",
                   "session_intelligence", "auction_intelligence", "operational_validation")
_AUCTION_STATES = {
    "not_configured": "No current authorized candle provider is configured.",
    "authorization_missing": "Provider authorization is incomplete.",
    "authorization_failed": "Provider authorization was rejected.",
    "instrument_not_entitled": "Provider entitlement for this instrument is missing.",
    "practice_observation": "Practice candles do not qualify as live observations.",
    "session_calendar_unverified": "Provider session calendar is unverified.",
    "scheduled_closure": "Outside the configured provider session.",
    "provider_unavailable": "Candle provider unavailable.",
    "incomplete_session": "Expected closed bars are missing.",
    "rate_limited": "Candle provider rate limited the request.",
    "archive_unverified": "Provider candle archive could not be validated.",
    "missing": "No validated closed-bar observation.",
}
_MAX_AUCTION_AGE = timedelta(minutes=20)
_MAX_SCORE_AGE = timedelta(hours=48)


def _mapping(value: Any) -> Mapping:
    return value if isinstance(value, Mapping) else {}


def _timestamp(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if isinstance(value, datetime) and value.utcoffset() is not None:
        return value.astimezone(timezone.utc)
    return None


def _day(value: Any) -> str | None:
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return None


def _number(value: Any, minimum: float, maximum: float | None = None) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (float, int, str)):
        return None
    try:
        value = float(value)
    except (ValueError, OverflowError):
        return None
    if not isfinite(value) or value < minimum or (maximum is not None and value > maximum):
        return None
    return value


def _one_of(value: Any, choices: tuple[str, ...]) -> str | None:
    return value if isinstance(value, str) and value in choices else None


def _json_cell(value: Any) -> Any:
    if isinstance(value, str) and len(value) <= 32_768:
        try:
            return json.loads(value)
        except (ValueError, RecursionError):
            return None
    return value if isinstance(value, (list, Mapping)) else None


def _make(provenance: Provenance, status: EvidenceStatus, value: Any = None, *,
          stamp: datetime | None = None, published: datetime | None = None,
          reason: str | None = None) -> Evidence:
    return Evidence(status=status, value=value, observed_at=stamp,
                    published_at=published, provenance=(provenance,), reason=reason)


def _drivers(value: Any, *, change: bool = False) -> list[dict[str, Any]]:
    rows = _json_cell(value)
    if not isinstance(rows, list) or len(rows) > 3:
        return []
    fields = {"delta": (-2, 2), "priorContribution": (-1, 1), "currentContribution": (-1, 1)} if change else {
        "signal": (-1, 1), "weight": (-1, 1), "contribution": (-1, 1), "confidence": (0, 100)
    }
    result = []
    for raw in rows:
        row = _mapping(raw)
        factor = row.get("factor")
        if not isinstance(factor, str) or factor not in _FACTORS:
            continue
        result.append({"factor": factor, **{
            field: n for field, bounds in fields.items() if (n := _number(row.get(field), *bounds)) is not None
        }})
    return result


def _project_score(row: Mapping, instrument: str, now: datetime, mode: str) -> dict[str, Evidence]:
    if row.get("Instrument") != instrument:
        return {}
    published = _timestamp(row.get("As Of"))
    if published is not None and published > now:
        return {}
    source = Provenance(source=f"V5 {mode} score input", artifact="Instrument_Scores")
    if mode == "live" and published is None:
        return {"data_freshness": _make(source, EvidenceStatus.UNAVAILABLE,
                                        reason="Score publication has no valid, timezone-aware timestamp.")}

    status = EvidenceStatus.HISTORICAL_DESCRIPTIVE if mode == "archive" else EvidenceStatus.MODELED
    if mode == "live" and published is not None and now - published > _MAX_SCORE_AGE:
        status = EvidenceStatus.STALE
    direction = _one_of(row.get("Direction"), _DIRECTIONS)
    confidence = _number(row.get("Confidence"), 0, 100)
    drivers = _drivers(row.get("Strongest Drivers"))
    evidence_status = _one_of(row.get("Evidence Status"), ("STRONG", "WEAK", "PROVISIONAL", "INSUFFICIENT EVIDENCE"))
    out = {}
    if published is not None:
        out["data_freshness"] = _make(source, status, {
            "score_published_at": published.isoformat(), "source_mode": mode,
        }, published=published, reason="Score publication time is not an input observation timestamp.")
    # V5 emits a neutral default when there are no observations. That fallback
    # is not a measured zero or evidence that the instrument is neutral.
    if evidence_status == "INSUFFICIENT EVIDENCE" and confidence == 0 and not drivers:
        return out

    def put(field: str, value: Any) -> None:
        if value is not None:
            reason = "Score publication is older than the V5 dashboard freshness window." if status is EvidenceStatus.STALE else None
            out[field] = _make(source, status, value, published=published, reason=reason)

    put("direction", direction)
    normalized = _number(row.get("Directional Score"), -10, 10)
    strength = _number(row.get("Strength"), 1, 10)
    signed = signed_bias(direction, strength) if direction and strength is not None else None
    if signed is not None or normalized is not None:
        put("directional_score", {key: value for key, value in (
            ("signed_calibrated", signed), ("normalized_directional", normalized), ("calibrated_strength", strength)
        ) if value is not None})
    put("confidence", confidence)
    put("regime", _one_of(row.get("Regime"), _REGIMES))
    age = _number(row.get("Regime Age (Trading Days)"), 1)
    put("regime_age", int(age) if age is not None and age.is_integer() else None)
    put("primary_drivers", drivers or None)
    put("material_contradictions", _drivers(row.get("Contradictions")) or None)
    flag = row.get("Material Change")
    if isinstance(flag, str):
        flag = {"TRUE": True, "FALSE": False}.get(flag)
    change = _number(row.get("Score Change"), -9, 9)
    if type(flag) is bool and change is not None:
        material = {"material": flag, "calibrated_strength_delta": change}
        changes = _drivers(row.get("Primary Drivers"), change=True) if flag else []
        if changes:
            material["primary_driver_changes"] = changes
        put("material_changes", material)

    seasonal = _mapping(_json_cell(row.get("Seasonal Watch")))
    kind = _one_of(seasonal.get("kind"), ("timing", "volatility", "reversal", "alignment", "seasonal"))
    watch = _one_of(seasonal.get("status"), ("WATCH", "DEVELOPING"))
    if status is not EvidenceStatus.STALE and seasonal.get("instrument") == instrument and kind and watch:
        value: dict[str, Any] = {"kind": kind, "watch": watch}
        sample = _number(seasonal.get("sampleSize"), 1)
        if sample is not None and sample.is_integer():
            value["sample_size"] = int(sample)
        if type(seasonal.get("limitedSample")) is bool:
            value["limited_sample"] = seasonal["limitedSample"]
        out["seasonality"] = _make(source, EvidenceStatus.HISTORICAL_DESCRIPTIVE, value,
                                   published=published,
                                   reason="Published historical watch qualification; not a current observation.")
    return out


def _range(value: Any, close: datetime) -> dict[str, Any] | None:
    row = _mapping(value)
    amount = _number(row.get("range"), 0)
    if amount is None:
        return None
    edges = {}
    for name in ("high", "low"):
        bar = _mapping(row.get(name))
        price, stamp = _number(bar.get("value"), 0), _timestamp(bar.get("barAt"))
        if price is None or price == 0 or stamp is None or stamp >= close:
            return None
        edges[name] = {"value": price, "bar_open_at": stamp.isoformat()}
    width = edges["high"]["value"] - edges["low"]["value"]
    if width < 0 or not isclose(amount, width, rel_tol=0, abs_tol=1e-6):
        return None
    return {"width": amount, **edges}


def _project_auction(runtime: Mapping, instrument: str, now: datetime, mode: str) -> dict[str, Evidence]:
    base = Provenance(source=f"V5 {mode} auction input", artifact="HEL_035_Runtime",
                      reference="operational_intelligence.auction")

    def absent(status: EvidenceStatus, reason: str, stamp=None, published=None) -> dict[str, Evidence]:
        return {field: _make(base, status, stamp=stamp, published=published, reason=reason)
                for field in _AUCTION_FIELDS}

    if instrument != "XAGUSD":
        return absent(EvidenceStatus.UNSUPPORTED, "The V5 closed-bar runtime is scoped to XAGUSD.")
    op = _mapping(runtime.get("operational_intelligence", runtime))
    published = _timestamp(op.get("asOf"))
    if op.get("schema") != "harmonexus.operational-auction.v1" or published is None or published > now:
        return absent(EvidenceStatus.UNAVAILABLE, "No valid operational auction publication.")
    row = _mapping(op.get("auction"))
    provider = _one_of(row.get("provider"), ("biquote", "OANDA"))
    # Unavailable provider responses need not have an instrument identity, but
    # no provider observation can qualify without an explicit exact match.
    if row.get("instrument") not in (None, instrument):
        return absent(EvidenceStatus.UNAVAILABLE, "Auction input belongs to a different instrument.")
    state = row.get("state")
    observed = _timestamp(row.get("observedAt"))
    if state == "stale" and provider and observed and observed <= published:
        # V5 may withhold identity and levels in a failed XAGUSD-only pull.
        return absent(EvidenceStatus.STALE, "Provider marked the XAGUSD candle observation stale.", observed, published)
    if state != "current_verified_observation":
        reason = _AUCTION_STATES.get(state, _AUCTION_STATES["missing"]) if isinstance(state, str) else _AUCTION_STATES["missing"]
        return absent(EvidenceStatus.UNAVAILABLE, reason, published=published)
    if (row.get("instrument") != instrument or not provider or row.get("environment") != "live"
            or row.get("granularity") != "5 minutes" or observed is None or observed > published):
        return absent(EvidenceStatus.UNAVAILABLE, "Close time, provider, or instrument could not be validated.")
    if mode == "live" and now - observed > _MAX_AUCTION_AGE:
        return absent(EvidenceStatus.STALE, "Closed-bar observations exceeded the freshness window.", observed, published)

    value = _number(row.get("price"), 0)
    daily, weekly = _range(row.get("daily"), observed), _range(row.get("weekly"), observed)
    if (value is None or value == 0 or daily is None or not daily["low"]["value"] <= value <= daily["high"]["value"]
            or (row.get("weekly") is not None and weekly is None)):
        return absent(EvidenceStatus.UNAVAILABLE, "Closed-bar values or their range timestamps are invalid.")
    source = Provenance(source=f"{provider} / V5 {mode} auction input", artifact=base.artifact, reference=base.reference)
    status = {"live": EvidenceStatus.OBSERVED, "archive": EvidenceStatus.HISTORICAL_DESCRIPTIVE}.get(
        mode, EvidenceStatus.MODELED
    )
    utc_calendar = provider == "biquote" and row.get("windowBasis") == "UTC calendar windows"
    basis = "UTC calendar windows" if utc_calendar else "provider-defined windows"
    observed_basis = "indicative OTC midpoint" if provider == "biquote" else "spot-referenced midpoint"
    out = {
        "price_observation": _make(source, status, {
            "price": value, "unit": "USD/troy oz", "basis": observed_basis,
            "bar_interval_minutes": 5, "source_mode": mode,
        }, stamp=observed, published=published),
        "range_intelligence": _make(source, status, {
            "basis": basis, "daily": daily["width"],
            **({"weekly": weekly["width"]} if weekly else {}), "unit": "USD/troy oz",
        }, stamp=observed, published=published),
        "extreme_intelligence": _make(source, status, {
            "basis": basis, "daily": {"high": daily["high"], "low": daily["low"]},
            **({"weekly": {"high": weekly["high"], "low": weekly["low"]}} if weekly else {}),
            "unit": "USD/troy oz",
        }, stamp=observed, published=published),
    }
    if utc_calendar:
        out["session_convention"] = _make(source, status, {
            "basis": basis, "timezone": "UTC", "broker_session_verified": False,
        }, stamp=observed, published=published)

    sessions = []
    all_sessions = row.get("sessions")
    if isinstance(all_sessions, list) and len(all_sessions) <= 3:
        for raw in all_sessions:
            session = _mapping(raw)
            name = _one_of(session.get("name"), ("Asia", "London", "New York"))
            phase = _one_of(session.get("status"), ("upcoming", "developing", "completed"))
            opens, ends = _timestamp(session.get("opensAt")), _timestamp(session.get("endsAt"))
            if name and phase and opens and ends and opens < ends:
                detail: dict[str, Any] = {"name": name, "state": phase, "opens_at": opens.isoformat(),
                                          "ends_at": ends.isoformat()}
                observed_range = _range(session.get("range"), observed)
                if observed_range is not None:
                    detail["range_usd_per_oz"] = observed_range["width"]
                sessions.append(detail)
    if sessions:
        out["session_intelligence"] = _make(source, status, {
            "basis": "market-center time windows; not order-book observations", "windows": sessions,
        }, stamp=observed, published=published)

    boundary = _mapping(row.get("boundary"))
    day = _day(boundary.get("day"))
    high, low = _number(boundary.get("high"), 0), _number(boundary.get("low"), 0)
    if day and day <= observed.date().isoformat() and high is not None and low is not None and high >= low > 0:
        acceptance = _one_of(row.get("acceptance"), ("above", "below", "not_confirmed"))
        out["auction_intelligence"] = _make(source, EvidenceStatus.MODELED if mode != "archive" else status, {
            "prior_boundary": {"day": day, "high": high, "low": low, "unit": "USD/troy oz"},
            "basis": basis, "acceptance": acceptance, "verified_order_book": False,
        }, stamp=observed, published=published)

    if mode == "live":
        out["operational_validation"] = _make(source, EvidenceStatus.VALIDATED_OPERATIONAL, {
            "scope": "current closed-bar observation only", "verified_order_book": False,
            "execution_eligibility_established": False,
        }, stamp=observed, published=published)
    return out


def _project_trend(trend: Mapping, instrument: str, now: datetime, mode: str) -> dict[str, Evidence]:
    if instrument != "XAGUSD" or (trend.get("version"), trend.get("instrument"), trend.get("status")) != (
        "xagusd-trend-preservation.1", instrument, "historical_only"
    ) or trend.get("operationalValidated") is not False or trend.get("brokerPointVerified") is not False:
        return {}
    long = _mapping(trend.get("long"))
    start, end = _timestamp(long.get("first")), _timestamp(long.get("last"))
    if start is None or end is None or not start < end <= now:
        return {}
    source = Provenance(source=f"V5 {mode} research input", artifact="xagusd-trend-preservation.json")
    status = EvidenceStatus.HISTORICAL_DESCRIPTIVE
    qualification = {"coverage_start": start.isoformat(), "coverage_end": end.isoformat(),
                     "operational_validated": False, "broker_point_verified": False}
    horizons = _mapping(long.get("horizons"))
    references = []
    for name in ("daily", "weekly", "rolling_weekly", "multi_day", "monthly"):
        directions = _mapping(_mapping(horizons.get(name)).get("directions"))
        for side in _DIRECTIONS[:2]:
            observation = _mapping(_mapping(directions.get(side)).get("retrospective"))
            sample = _number(_mapping(observation.get("recovered")).get("n"), 1)
            width = _number(observation.get("reference"), 0)
            if width is not None and width > 0 and sample is not None and sample.is_integer():
                references.append({"horizon": name, "direction": side, "reference_usd_per_oz": width,
                                   "recovered_sample": int(sample)})
    result = {"research_qualification": _make(source, status, qualification,
                                              reason="Historical study; never evidence of a current market state.")}
    if references:
        result["trend_preservation"] = _make(source, status, {"references": references},
                                             reason="Historical descriptive distances; not validated stops.")
    return result


def project_legacy_evidence(
    instrument_id: str, *, score: Mapping | None, runtime: Mapping | None,
    now: datetime, source_mode: str, trend: Mapping | None = None,
) -> dict[str, Evidence]:
    """Project a bounded subset. Other fields require separately qualified evidence."""
    instant = _timestamp(now)
    if not isinstance(now, datetime) or instant is None:
        raise ValueError("Legacy projection requires a timezone-aware clock.")
    if source_mode not in SOURCE_MODES:
        raise ValueError("Unrecognized legacy source mode.")
    return {
        **_project_score(_mapping(score), instrument_id, instant, source_mode),
        **_project_auction(_mapping(runtime), instrument_id, instant, source_mode),
        **_project_trend(_mapping(trend), instrument_id, instant, source_mode),
    }
