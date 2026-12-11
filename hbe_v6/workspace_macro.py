"""Read-only macro, intermarket, and event projections for an instrument workspace.

Inputs are already-published workbook values. These projections do not discover
providers, recompute production relationships or scores, or change the registry.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from html import escape
import json
from math import isfinite
import re
from zoneinfo import ZoneInfo

import streamlit as st

from security_redaction import redact_text

from .contracts import EvidenceStatus, InstrumentIntelligence
from .registry import load_registry


NY = ZoneInfo("America/New_York")
_DAILY = {
    "US2Y": ("DGS2", "U.S. Treasury 2Y", "%"),
    "US5Y": ("DGS5", "U.S. Treasury 5Y", "%"),
    "US10Y": ("DGS10", "U.S. Treasury 10Y", "%"),
    "US30Y": ("DGS30", "U.S. Treasury 30Y", "%"),
    "REAL10Y": ("DFII10", "U.S. real 10Y yield", "%"),
    "VIXCLS": ("VIXCLS", "VIX daily close", "index points"),
}
_YIELDS = frozenset({"US2Y", "US5Y", "US10Y", "US30Y"})
_DIRECTIONS = frozenset({"Bullish", "Bearish", "Neutral"})
_DAILY_STATES = frozenset({"published_daily", "publication_delay", "stale"})
_CALENDAR_STATES = frozenset({"covered", "verification_due", "coverage_ending", "expired"})
_US_RELEASES = frozenset({"fomc", "cpi", "payrolls", "bea"})
_FRAMEWORK = {
    "real_yields": ("Real yields", "The official U.S. real 10-year yield is context for the opportunity cost of holding metals."),
    "commercial_positioning": ("Futures positioning", "The registered CFTC futures market is a positioning proxy, not a spot or execution reading."),
    "industrial_demand": ("Industrial demand", "The demand channel is relevant; direct industrial demand is not isolated by the connected evidence."),
    "volatility": ("Risk conditions", "The published VIX close is broad U.S. equity volatility context, not this instrument’s implied volatility."),
    "treasury_yields": ("Treasury yields", "Official U.S. yield references measure one side of the rates backdrop, not bilateral policy divergence."),
}


@dataclass(frozen=True, slots=True)
class PublishedReading:
    value: float
    observed_on: date
    state: str
    series: str
    label: str
    unit: str
    source: str
    delta: float | None = None
    source_mode: str = "live"

    @property
    def state_label(self) -> str:
        state = {
            "published_daily": "Published daily reference",
            "publication_delay": "One publication day behind",
            "stale": "Stale daily reference",
        }[self.state]
        return state if self.source_mode == "live" else f"{state} · {self.source_mode} input"

    @property
    def display(self) -> str:
        return f"{self.value:.2f}{self.unit}" if self.unit == "%" else f"{self.value:.2f} {self.unit}"


@dataclass(frozen=True, slots=True)
class PositioningReference:
    market: str
    report_date: date
    report_type: str
    open_interest: int | None
    reported_category_net: int | None
    stale: bool


@dataclass(frozen=True, slots=True)
class IntermarketReading:
    instrument: str
    name: str
    direction: str | None
    status: str
    model_time: datetime | None
    relationship: str
    thesis_read: str
    historical_r: float | None = None
    historical_samples: int | None = None
    historical_lag: int | None = None
    history_as_of: date | None = None


@dataclass(frozen=True, slots=True)
class InstrumentEvent:
    label: str
    date: date
    clock_et: str
    channel: str
    relevance: str
    status: str
    at: datetime | None = None


@dataclass(frozen=True, slots=True)
class WorkspaceMacro:
    instrument: str
    source_mode: str
    market_reading: PublishedReading | None
    references: tuple[PublishedReading, ...]
    fundamentals: tuple[tuple[str, str], ...]
    positioning: PositioningReference | None
    relations: tuple[IntermarketReading, ...]
    calendar: tuple[InstrumentEvent, ...]
    calendar_state: str
    calendar_note: str
    calendar_through: date | None
    calendar_verified: date | None


def _rows(frames: Mapping | None, key: str) -> Iterable[Mapping]:
    frame = frames.get(key) if isinstance(frames, Mapping) else None
    if hasattr(frame, "to_dict"):
        frame = frame.to_dict(orient="records")
    if isinstance(frame, (list, tuple)):
        return (row for row in frame if isinstance(row, Mapping))
    return ()


def _date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    value = value.strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?)?", value):
            return date.fromisoformat(value[:10])
        if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}(?: \d{1,2}:\d{2}(?::\d{2})?(?: [AP]M)?)?", value):
            return datetime.strptime(value.split()[0], "%m/%d/%Y").date()
    except ValueError:
        pass
    return None


def _datetime(value) -> datetime | None:
    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
        if isinstance(timestamp, datetime) and timestamp.utcoffset() is not None:
            return timestamp
    except (OverflowError, TypeError, ValueError):
        pass
    return None


def _num(value, low: float, high: float) -> float | None:
    if isinstance(value, (bool, list, dict)) or value is None:
        return None
    if isinstance(value, str) and not re.fullmatch(r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)", value.strip()):
        return None
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError):
        return None
    return number if isfinite(number) and low <= number <= high else None


def _integer(value, low: int, high: int) -> int | None:
    number = _num(value, low, high)
    return int(number) if number is not None and number.is_integer() else None


def _bounded_text(value, size: int) -> str | None:
    if not isinstance(value, str) or not 0 < len(value) <= size or not value.isprintable():
        return None
    clean = value.strip()
    return clean if clean and redact_text(clean) == clean else None


def _mapping(value) -> Mapping:
    return value if isinstance(value, Mapping) else {}


def _operational(runtime: Mapping | None, now: datetime) -> tuple[Mapping, datetime | None]:
    runtime = _mapping(runtime)
    packet = _mapping(runtime.get("operational_intelligence"))
    published = _datetime(packet.get("asOf"))
    if (runtime.get("runtime_version") != "HEL-035.runtime.1.0.0" or
            runtime.get("target_instrument") != "XAGUSD" or
            packet.get("schema") != "harmonexus.operational-auction.v1" or
            published is None or published > now):
        return {}, None
    return packet, published


def _daily_state(observed: date, now: datetime) -> str:
    """Match Apps Script daily-publication grace periods, not an intraday clock."""
    local = now.astimezone(NY)
    expected = local.date() - timedelta(days=local.time() < time(18))
    while expected.weekday() >= 5:
        expected -= timedelta(days=1)
    if observed >= expected:
        return "published_daily"
    # No holiday claim: the underlying publisher uses only weekdays here.
    if (expected - observed).days > 31:
        return "stale"
    lag = sum((observed + timedelta(days=n)).weekday() < 5 for n in range(1, (expected - observed).days + 1))
    return "publication_delay" if lag == 1 else "stale"


def _daily_readings(frames, operational, now: datetime, mode: str) -> dict[str, PublishedReading]:
    today = now.astimezone(NY).date()
    by_key: dict[str, dict[date, set[float]]] = {key: {} for key in _DAILY}
    for row in _rows(frames, "FRED_Raw"):
        day = _date(row.get("Date"))
        if row.get("Source") != "FRED" or day is None or day > today:
            continue
        for key in by_key:
            number = _num(row.get(key), -100 if key != "VIXCLS" else .001, 1000)
            if number is not None:
                by_key[key].setdefault(day, set()).add(number)
    feed = _mapping(operational.get("monetary"))
    result = {}
    for key, rows in by_key.items():
        series, name, unit = _DAILY[key]
        published = _mapping(feed.get(key))
        published_day = _date(published.get("date"))
        published_val = _num(published.get("value"), -100 if key != "VIXCLS" else .001, 1000)
        if published_day and published_day <= today and published_val is not None and published.get("state") in (
            "current_verified_observation", "published_daily", "publication_delay", "stale"
        ):
            rows.setdefault(published_day, set()).add(published_val)
        if not rows:
            continue
        latest = max(rows)
        if len(rows[latest]) != 1:  # never silently backfill past a conflicting latest observation
            continue
        value = next(iter(rows[latest]))
        prior = max((day for day in rows if day < latest), default=None)
        delta = value - next(iter(rows[prior])) if prior is not None and len(rows[prior]) == 1 else None
        state = _daily_state(latest, now)
        if published_day == latest and published.get("state") == "stale":
            state = "stale"
        result[key] = PublishedReading(value, latest, state, series, name, unit, "FRED", delta, mode)
    return result


def _positioning(frames, symbol: str, now: datetime) -> PositioningReference | None:
    spec = load_registry()[symbol]
    proxies = {p.symbol.casefold(): p.provider.removeprefix("cftc_") for p in spec.provider_symbols
               if p.provider in ("cftc_legacy", "cftc_tff") and p.purpose == "positioning_proxy"}
    if not proxies:
        return None
    today = now.astimezone(NY).date()
    records: dict[date, set[tuple[str, str, int | None, int | None]]] = {}
    for row in _rows(frames, "CFTC_Raw"):
        market = _bounded_text(row.get("Market"), 130)
        mode = row.get("Report Type")
        day = _date(row.get("Report Date"))
        if (row.get("Instrument") != symbol or not market or proxies.get(market.casefold()) != mode or
                day is None or day > today):
            continue
        oi = _integer(row.get("Open Interest"), 1, 100_000_000)
        long = _integer(row.get("Commercial Long"), 1, 100_000_000)
        short = _integer(row.get("Commercial Short"), 1, 100_000_000)
        # The legacy loader fills unknown numerical positions with 0. A zero
        # side cannot be distinguished from missing in this store; withhold it.
        net = long - short if long is not None and short is not None else None
        if oi is not None or net is not None:
            canonical_name = next(p.symbol for p in spec.provider_symbols if p.symbol.casefold() == market.casefold())
            records.setdefault(day, set()).add((canonical_name, mode, oi, net))
    if not records or len(records[latest := max(records)]) != 1:
        return None
    market, mode, oi, net = next(iter(records[latest]))
    return PositioningReference(market, latest, mode, oi, net, (today - latest).days > 14)


def _dict_cell(value) -> Mapping:
    if isinstance(value, Mapping):
        return value
    if not isinstance(value, str) or len(value.encode("utf-8", errors="replace")) > 200_000:
        return {}
    try:
        return _mapping(json.loads(value))
    except (ValueError, RecursionError):
        return {}


def _latest_relationship(frames, now: datetime) -> tuple[date | None, datetime | None, Mapping]:
    today = now.astimezone(NY).date()
    candidates = []
    for row in _rows(frames, "Relationship_Cache"):
        stamp = row.get("Timestamp")
        exact = _datetime(stamp)
        day = exact.astimezone(NY).date() if exact else _date(stamp)
        # Legacy formatted dates support historical context, not same-day
        # live confirmation. Do not use future or unparseable snapshots.
        if day is None or day > today or exact is not None and exact > now:
            continue
        packet = _dict_cell(row.get("Payload JSON"))
        if isinstance(packet.get("leadLag"), Mapping) or isinstance(packet.get("macroConsensus"), Mapping):
            candidates.append((day, exact, packet))
    if not candidates:
        return None, None, {}
    latest = max(row[0] for row in candidates)
    scoped = [row for row in candidates if row[0] == latest]
    if all(row[1] is not None for row in scoped):
        maximum = max(row[1] for row in scoped)
        scoped = [row for row in scoped if row[1] == maximum]
        if any(row[2] != scoped[0][2] for row in scoped):
            return latest, None, {}
        return latest, maximum, scoped[0][2]
    # This published cache is append-only (its trim preserves row order).
    # A formatted date can collapse same-day entries; the latest appended
    # entry is usable for historical context, not current reconciliation.
    return latest, None, scoped[-1][2]


def _historical_pair(packet: Mapping, a: str, b: str) -> tuple[float, int, int] | None:
    ll = _mapping(packet.get("leadLag"))
    # Validate the production calculation's scope and qualification. Do not
    # harvest arbitrary correlation fields from the workbook.
    if (ll.get("historySource") != "Score_History; aggregate Lead_Lag statistics are not synchronized observations" or
            ll.get("lagUnit") != "synchronized observations"):
        return None
    pairs = ll.get("relationships")
    if not isinstance(pairs, (list, tuple)) or len(pairs) > 20:
        return None
    found = set()
    for entry in pairs:
        row = _mapping(entry)
        if not ((row.get("leader") == a and row.get("follower") == b) or
                (row.get("leader") == b and row.get("follower") == a)):
            continue
        r = _num(row.get("correlation"), -1, 1)
        n = _integer(row.get("sampleSize"), 30, 20_000)
        lag = _integer(row.get("lagDays"), 1, 5)
        confidence = _integer(row.get("confidenceScore"), 45, 100)
        if r is not None and abs(r) >= .35 and n is not None and lag is not None and confidence is not None:
            found.add((r, n, lag if row.get("leader") == a else -lag))
    return found.pop() if len(found) == 1 else None


def _direct_modeled_pair(packet, cache_time, item, peer) -> str | None:
    """Display a published exact pair only; never unbundle group alignments."""
    if cache_time is None or item.source_mode != "live" or peer.source_mode != item.source_mode:
        return None
    a, b = item.evidence["direction"], peer.evidence["direction"]
    tracked = ("Bullish", "Bearish")
    cache_date = cache_time.astimezone(NY).date()
    if any(fact.status is not EvidenceStatus.MODELED or fact.value not in tracked or not fact.published_at or
           fact.published_at > cache_time or fact.published_at.astimezone(NY).date() != cache_date for fact in (a, b)):
        return None
    source = _mapping(packet.get("macroConsensus"))
    if source.get("scope") != "Conditional alignment of derived directional scores; overlapping relationships are not independent live confirmations.":
        return None
    rows = source.get("relationships")
    if not isinstance(rows, (tuple, list)) or len(rows) > 20:
        return None
    target, other = item.instrument["id"], peer.instrument["id"]
    sign = {"Bullish": 1, "Bearish": -1}
    decisions = set()
    for entry in rows:
        row = _mapping(entry)
        if row.get("left") == target and row.get("right") == other:
            left, right = a, b
        elif row.get("left") == other and row.get("right") == target:
            left, right = b, a
        else:
            continue
        lv, rv = (_num(row.get(key), -1, 1) for key in ("leftValue", "rightValue"))
        decision = row.get("status")
        if (decision in ("CONFIRMED", "CONTRADICTED") and lv is not None and rv is not None and
                lv * sign[left.value] > 0 and rv * sign[right.value] > 0):
            decisions.add(decision)
    if len(decisions) != 1:
        return None
    return ("Published model alignment supports the thesis; not independent market confirmation."
            if decisions.pop() == "CONFIRMED" else
            "Published model alignment challenges the thesis; not independently observed.")


def _relations(item: InstrumentIntelligence, universe: Mapping, frames) -> tuple[IntermarketReading, ...]:
    ident = item.instrument["id"]
    day, cache_time, packet = _latest_relationship(frames, item.generated_at)
    related = load_registry()[ident].related_instruments
    result = []
    for other in related:
        peer = universe.get(other)
        if (not isinstance(peer, InstrumentIntelligence) or peer.instrument["id"] != other or
                peer.generated_at != item.generated_at or peer.source_mode != item.source_mode):
            continue
        evidence = peer.evidence["direction"]
        value = evidence.value
        status = evidence.status
        current = value if (
            status is EvidenceStatus.MODELED and isinstance(value, str) and
            value in _DIRECTIONS and evidence.published_at is not None
        ) else None
        label = "Published model direction" if current and item.source_mode == "live" else (
            f"{item.source_mode.capitalize()} model direction" if current else
            "Stale model direction" if status is EvidenceStatus.STALE else "Current model direction unavailable"
        )
        history = _historical_pair(packet, ident, other)
        if history:
            coefficient, count, lag = history
            leader = ident if lag > 0 else other
            relationship = f"Published score-history association; {leader} led by {abs(lag)} synchronized observation(s)."
        else:
            coefficient = count = lag = None
            relationship = "Registered context peer. No qualified pair-specific relationship is published."
        # The canonical macro-alignment records are cohorts, not independent
        # confirmations for their component instruments. Do not unbundle them.
        result.append(IntermarketReading(
            other, peer.instrument["name"], current, label, evidence.published_at, relationship,
            (_direct_modeled_pair(packet, cache_time, item, peer) if current else None) or
            "Not established from published pair-specific observations.", coefficient, count, lag,
            day if history else None,
        ))
    return tuple(result)


def _event_family(kind: str) -> str | None:
    if kind in ("cpi", "payrolls"):
        return kind
    if re.fullmatch(r"(?:fomc|bea)\d{2}", kind):
        return kind[:-2]
    return None


def _catalyst_scope(symbol: str) -> tuple[frozenset[str], str]:
    asset = load_registry()[symbol].asset_class
    if symbol in {"XAGUSD", "GOLD"}:
        return _US_RELEASES, "Potential real-yield and U.S. dollar repricing for monetary metals."
    if asset == "metal":
        return frozenset({"bea", "fomc"}), "Potential change to U.S. growth expectations or dollar funding conditions."
    if asset == "equity":
        return _US_RELEASES, "Potential change to growth expectations and equity discount rates."
    if symbol == "USDJPY":
        return _US_RELEASES, "U.S. leg of the relative-rate backdrop; this calendar is not a Bank of Japan schedule."
    if asset == "fx-cross":
        return frozenset({"fomc"}), "Indirect U.S. risk/rates channel; this is not a local central-bank schedule."
    if asset == "rate":
        return _US_RELEASES, ("Potential front-end policy repricing." if symbol in {"US2Y", "US5Y"} else
                              "Potential change to the expected policy, inflation and duration backdrop.")
    return _US_RELEASES, "Potential U.S. dollar or U.S. rates repricing; this is not a bilateral policy signal."


def _calendar(symbol, operational, published, now):
    unavailable = ((), "unavailable", "No qualified official calendar publication is connected.", None, None)
    calendar = _mapping(operational.get("calendar"))
    if published is None:
        return unavailable
    day = now.astimezone(NY).date()
    verified, coverage, review = (_date(calendar.get(key)) for key in ("verifiedOn", "through", "nextReview"))
    published_day = published.astimezone(NY).date()
    source_state = calendar.get("status")
    if (None in (verified, coverage, review) or verified > published_day or coverage < verified or
            review < verified or not isinstance(source_state, str) or source_state not in _CALENDAR_STATES):
        return unavailable
    through = min(coverage, published_day + timedelta(days=14))
    if source_state == "expired" or coverage < day or through < day:
        return (), "expired", "The published calendar window has ended; do not assume there are no catalysts.", through, verified
    state = "coverage_ending" if (coverage - day).days <= 45 else "verification_due" if day >= review else source_state
    note = {
        "covered": "Official U.S. release schedule, filtered for this instrument. No other central-bank schedule is inferred.",
        "coverage_ending": "Official calendar coverage is ending. Events beyond the published window are unknown.",
        "verification_due": "Official schedule recheck is due. Treat listed times as subject to reconfirmation.",
    }[state]
    kinds, relevance = _catalyst_scope(symbol)
    events = []
    raw_events = calendar.get("events")
    if not isinstance(raw_events, (list, tuple)) or len(raw_events) > 100:
        return unavailable
    seen = set()
    for raw in raw_events:
        row = _mapping(raw)
        kind = _bounded_text(row.get("kind"), 14)
        label = _bounded_text(row.get("label"), 100)
        channel = _bounded_text(row.get("channel"), 125)
        event_day = _date(row.get("day"))
        clock = _bounded_text(row.get("time"), 5)
        status = row.get("status")
        if (not kind or _event_family(kind) not in kinds or not label or not channel or not event_day or
                not day <= event_day <= through or not clock or not re.fullmatch(r"\d{2}:\d{2}", clock) or
                status not in ("scheduled", "tentative")):
            continue
        try:
            at = datetime.combine(event_day, time.fromisoformat(clock), NY)
        except ValueError:
            continue
        if at < now or (kind, at) in seen:
            continue
        seen.add((kind, at))
        events.append(InstrumentEvent(label, event_day, f"{clock} ET", channel, relevance, status, at))
    if load_registry()[symbol].asset_class == "equity" and isinstance(calendar.get("closures"), (list, tuple)):
        for raw in calendar["closures"][:10]:
            row = _mapping(raw)
            close_day, kind = _date(row.get("day")), row.get("kind")
            name = _bounded_text(row.get("label"), 110)
            if close_day and day <= close_day <= through and kind in ("closure", "early close") and name:
                at = datetime.combine(close_day, time(13), NY) if kind == "early close" and "13:00 ET" in name else None
                if at is not None and at < now:
                    continue
                if (kind, close_day) in seen:
                    continue
                seen.add((kind, close_day))
                clock = "13:00 ET" if at else "Session closed" if kind == "closure" else "Time not published"
                events.append(InstrumentEvent(name, close_day, clock, "U.S. cash-market session",
                                              "Cash equity hours only; futures or other products may differ.", "scheduled", at))
    return tuple(sorted(events, key=lambda e: (e.date, e.clock_et, e.label))[:10]), state, note, through, verified


def build_workspace_macro(
    item: InstrumentIntelligence, universe: Mapping, *, runtime: Mapping | None = None, frames: Mapping | None = None,
) -> WorkspaceMacro:
    """Build a bounded, non-mutating expansion over canonical instrument evidence."""
    symbol = item.instrument["id"]
    now = item.generated_at
    if now.utcoffset() is None:
        raise ValueError("Workspace snapshot requires a timezone-aware publication clock.")
    definition = load_registry()[symbol]
    operational, stamp = _operational(runtime, now)
    daily = _daily_readings(frames, operational, now, item.source_mode)
    reading = daily.get(symbol) if symbol in _YIELDS else None
    roles = definition.fundamental_relationships
    references = []
    if "real_yields" in roles:
        references.extend(("REAL10Y", "US10Y"))
    if "treasury_yields" in roles:
        references.extend(k for k in definition.related_instruments if k in _YIELDS)
        references.extend(("US2Y", "US10Y"))
    if "volatility" in roles:
        references.append("VIXCLS")
    if reading is not None:
        references.insert(0, symbol)
    events, state, note, through, verified = _calendar(symbol, operational, stamp, now)
    return WorkspaceMacro(symbol, item.source_mode, reading,
                          tuple(daily[key] for key in dict.fromkeys(references) if key in daily),
                          tuple(_FRAMEWORK[key] for key in roles if key in _FRAMEWORK),
                          _positioning(frames, symbol, now), _relations(item, universe, frames),
                          events, state, note, through, verified)


def _section(title: str, body: str, code: str, detail: str = "Published context") -> str:
    return (f'<section class="hx-section" aria-labelledby="{code}"><header>'
            f'<p class="hx-eyebrow">{escape(detail)}</p><h2 class="hx-section-title" id="{code}">{escape(title)}</h2>'
            f'</header>{body}</section>')


def _table(label: str, columns: tuple[str, ...], rows: list[tuple[str, ...]]) -> str:
    widths = "".join(f'<th scope="col">{escape(column)}</th>' for column in columns)
    cells = "".join("<tr>" + "".join(f'<td>{escape(cell)}</td>' for cell in row) + "</tr>" for row in rows)
    return (f'<div class="hbe-table-scroll" role="region" tabindex="0" aria-label="{escape(label)}">'
            f'<table class="hbe-table"><caption>{escape(label)}</caption><thead><tr>{widths}</tr></thead>'
            f'<tbody>{cells}</tbody></table></div>')


def _empty(text: str) -> str:
    return f'<p class="hbe-empty">{escape(text)}</p>'


def calendar_markers(context: WorkspaceMacro) -> tuple[InstrumentEvent, ...]:
    """Only scheduled, currently covered, timed releases in this instrument's scope."""
    if context.source_mode != "live" or context.calendar_state != "covered":
        return ()
    return tuple(event for event in context.calendar if event.at is not None and event.status == "scheduled")


def summarize_macro(context: WorkspaceMacro) -> tuple[str, ...]:
    """Executive facts only: no assumed policy path, pair confirmation, or position recommendation."""
    lines = []
    for row in context.references:
        if row != context.market_reading and row.state == "published_daily":
            lines.append(f"{row.label}: {row.display} · {row.source} {row.observed_on.isoformat()}.")
        if len(lines) == 2:
            break
    p = context.positioning
    if p and not p.stale and p.open_interest is not None:
        lines.append(f"CFTC registered futures proxy: {p.open_interest:,} contracts open interest as of {p.report_date.isoformat()}.")
    if not lines and (peer := next((p for p in context.relations if p.direction), None)):
        lines.append(f"{peer.instrument} publishes a {peer.direction.lower()} model; this is context, not price confirmation.")
    if context.source_mode != "live":
        lines = [f"{context.source_mode.capitalize()} input — {line}" for line in lines]
    return tuple(lines)


def macro_html(context: WorkspaceMacro) -> str:
    detail = "".join(f"<li><strong>{escape(title)}.</strong> {escape(note)}</li>"
                     for title, note in context.fundamentals)
    out = [f"<ul>{detail}</ul>" if detail else _empty(
        "No instrument-specific fundamental series is registered for this workspace. Proxy assumptions are withheld."
    )]
    if context.references:
        out.append(_table("Published macro references", ("Reference", "Reading", "Observation date", "Source status"), [
            (item.label, item.display, item.observed_on.isoformat(), f"{item.source} · {item.series} · {item.state_label}")
            for item in context.references
        ]))
    else:
        out.append(_empty("No qualified daily macro observations are published for the instrument’s registered channels."))
    p = context.positioning
    if p is not None:
        observation = f"{p.report_date.isoformat()} · CFTC {p.report_type.upper()} {'· Stale report' if p.stale else '· Published report'}"
        rows = []
        if p.open_interest is not None:
            rows.append(("Open interest (futures contracts)", f"{p.open_interest:,}"))
        if p.reported_category_net is not None:
            label = "Commercial net" if p.report_type == "legacy" else "Mapped participant net"
            rows.append((f"{label} (futures contracts)", f"{p.reported_category_net:+,}"))
        out.append(f'<p class="hbe-context">{escape(p.market)} · {escape(observation)}</p>')
        if context.instrument == "USDJPY":
            out.append('<p class="hbe-context">The JPY futures proxy quote convention is opposite the USDJPY pair.</p>')
        out.append(_table("Registered CFTC futures proxy", ("Observation", "Contracts"), rows))
    elif any(title == "Futures positioning" for title, _ in context.fundamentals):
        out.append(_empty("The registered futures proxy has no unambiguous published CFTC record."))
    if context.instrument == "DXY":
        out.insert(0, '<p class="hbe-context">The DXY directional model is not a spot quotation.</p>')
    return _section("Macro & fundamentals", "".join(out), "hx-workspace-macro")


def intermarket_html(context: WorkspaceMacro) -> str:
    if not context.relations:
        body = _empty("No instrument-specific intermarket peer set is registered. No pair relationship is inferred.")
    else:
        def row(r):
            timing = (r.model_time.astimezone(timezone.utc).strftime("%d %b %Y, %H:%M UTC")
                      if r.model_time else "No publication timestamp")
            history = (f"r {r.historical_r:+.2f} · n {r.historical_samples} · {r.history_as_of.isoformat()}"
                       if r.historical_r is not None and r.history_as_of else "Not published")
            return (f"{r.instrument} · {r.name}", r.direction or "Unavailable", f"{r.status} · {timing}",
                    r.relationship, r.thesis_read, history)
        body = _table("Instrument-specific peer readings",
                      ("Peer", "Direction", "Freshness / publication", "Relationship", "Thesis read", "Historical strength"),
                      [row(item) for item in context.relations])
    return _section("Intermarket evidence", body + '<p class="hbe-context">Peer scores are modeled context. Historical '
                    'score associations do not establish causation or observed current-price confirmation.</p>',
                    "hx-workspace-intermarket")


def calendar_html(context: WorkspaceMacro, *, compact: bool = False) -> str:
    body = f'<p class="hbe-context">{escape(context.calendar_note)}</p>'
    if context.calendar:
        events = context.calendar[:3] if compact else context.calendar
        if compact:
            body += "<ul>" + "".join(
                f'<li><strong>{escape(e.label)}</strong> · {escape(e.date.strftime("%d %b"))} · {escape(e.clock_et)}'
                f'{" · Tentative" if e.status == "tentative" else ""} — {escape(e.channel)}. {escape(e.relevance)}</li>'
                for e in events
            ) + "</ul>"
        else:
            body += _table("Relevant official U.S. catalysts", ("Event", "Date & time (ET)", "Transmission", "Potential relevance"), [
                (e.label + (" (tentative)" if e.status == "tentative" else ""),
                 f"{e.date.isoformat()} · {e.clock_et}", e.channel, e.relevance) for e in events
            ])
    elif context.calendar_state not in ("unavailable", "expired"):
        body += _empty("No matching future catalysts in this published window. Events outside this scope are unknown.")
    if context.calendar_verified and context.calendar_through:
        body += (f'<p class="hbe-context">Schedule checked {context.calendar_verified.isoformat()} · '
                 f'published window through {context.calendar_through.isoformat()}.</p>')
    return _section("Upcoming catalysts" if compact else "Instrument calendar", body,
                    "hx-workspace-catalysts" if compact else "hx-workspace-calendar", "Official event coverage")


def render_macro(context: WorkspaceMacro) -> None:
    st.html(macro_html(context))


def render_intermarket(context: WorkspaceMacro) -> None:
    st.html(intermarket_html(context))


def render_calendar(context: WorkspaceMacro, *, compact: bool = False) -> None:
    st.html(calendar_html(context, compact=compact))
