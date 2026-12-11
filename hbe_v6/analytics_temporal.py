"""Historical temporal research on explicitly scheduled, authorized instrument bars.

This module neither acquires data nor scores instruments. A schedule lists every
in-scope local date as sessions or a closure; an unknown date is not a holiday.
"""
from __future__ import annotations

from bisect import bisect_right
from calendar import monthrange
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from math import isfinite
from statistics import median
from typing import Iterable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_DAY = timedelta(days=1)
_UTC = timezone.utc


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Temporal timestamps require an explicit UTC offset.")
    return value.astimezone(_UTC)


def _text(value: str) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value) <= 120 and not any(
        ord(c) < 32 or ord(c) == 127 for c in value
    )


def _finite(value: float) -> bool:
    return type(value) in (int, float) and abs(value) < 1e18 and isfinite(value)


def _dates(first: date, last: date):
    for offset in range((last - first).days + 1):
        yield first + offset * _DAY


@dataclass(frozen=True)
class SessionWindow:
    trading_day: date
    name: str
    opens_at: datetime
    closes_at: datetime

    def __post_init__(self):
        if type(self.trading_day) is not date or not _text(self.name):
            raise ValueError("Session requires a trading date and a bounded label.")
        opened, closed = _utc(self.opens_at), _utc(self.closes_at)
        if not timedelta(0) < closed - opened <= timedelta(hours=26):
            raise ValueError("A session must fit one scheduled day, including a local clock change.")
        object.__setattr__(self, "opens_at", opened)
        object.__setattr__(self, "closes_at", closed)


@dataclass(frozen=True)
class VenueCalendar:
    instrument: str
    venue: str
    timezone: str
    price_unit: str
    coverage_start: date
    coverage_end: date
    sessions: tuple[SessionWindow, ...]
    closed_days: frozenset[date]
    week_start: int = 0

    def __post_init__(self):
        if not all(map(_text, (self.instrument, self.venue, self.timezone, self.price_unit))):
            raise ValueError("An explicit instrument, venue, timezone and price unit are required.")
        if (type(self.coverage_start) is not date or type(self.coverage_end) is not date
                or not self.coverage_start <= self.coverage_end or type(self.week_start) is not int
                or self.week_start not in range(7)):
            raise ValueError("Invalid calendar coverage or first day of week.")
        try:
            zone = ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Explicit calendar timezone could not be resolved.") from None
        sessions, closed_days = tuple(self.sessions), frozenset(self.closed_days)
        if not all(isinstance(row, SessionWindow) for row in sessions) or not all(
            type(day) is date for day in closed_days
        ):
            raise ValueError("Calendar entries must be typed session windows or closure dates.")
        sessions = tuple(sorted(sessions, key=lambda row: row.opens_at))
        names = {(row.trading_day, row.name) for row in sessions}
        trading_days = {row.trading_day for row in sessions}
        # Count first to avoid enumerating a potentially oversized declared span.
        expected = (self.coverage_end - self.coverage_start).days + 1
        declared = trading_days | closed_days
        if (len(declared) != expected or trading_days & closed_days
                or any(not self.coverage_start <= day <= self.coverage_end for day in declared)
                or len(names) != len(sessions)):
            raise ValueError("Coverage must explicitly designate every date, without duplicate sessions or closures.")
        for i, row in enumerate(sessions):
            local_open = row.opens_at.astimezone(zone).date()
            local_close = (row.closes_at - timedelta(microseconds=1)).astimezone(zone).date()
            if (not local_open <= row.trading_day <= local_close + _DAY
                    or i and sessions[i - 1].closes_at > row.opens_at
                    or i and sessions[i - 1].trading_day > row.trading_day):
                raise ValueError("Session windows overlap or do not align with their local trading dates.")
        object.__setattr__(self, "sessions", sessions)
        object.__setattr__(self, "closed_days", closed_days)


@dataclass(frozen=True)
class TemporalBar:
    instrument: str
    price_unit: str
    source_id: str
    starts_at: datetime
    closes_at: datetime
    open: float
    high: float
    low: float
    close: float
    available_at: datetime


@dataclass(frozen=True)
class TemporalProfile:
    bar_interval: timedelta
    directional_fraction: float
    expansion_fraction: float
    min_comparison_periods: int
    source_id: str
    research_authorized: bool = False
    allow_nonpositive_quotes: bool = False

    def __post_init__(self):
        if (not isinstance(self.bar_interval, timedelta) or not timedelta(0) < self.bar_interval <= _DAY
                or not _finite(self.directional_fraction) or not 0 < self.directional_fraction <= 1
                or not _finite(self.expansion_fraction) or self.expansion_fraction <= 1
                or type(self.min_comparison_periods) is not int or self.min_comparison_periods < 2
                or not _text(self.source_id) or type(self.research_authorized) is not bool
                or type(self.allow_nonpositive_quotes) is not bool):
            raise ValueError("Temporal research requires an explicit valid instrument profile.")


@dataclass(frozen=True)
class TemporalEvent:
    instrument: str
    label: str
    scheduled_at: datetime
    known_at: datetime


@dataclass(frozen=True)
class Extreme:
    price: float
    bar_open: datetime
    bar_close: datetime
    trading_day: date
    session: str
    local_open: datetime


@dataclass(frozen=True)
class SessionDevelopment:
    name: str
    opens_at: datetime
    closes_at: datetime
    standalone_range: float
    cumulative_day_range: float
    added_range: float
    # Descriptive denominator uses the completed day; never an intraday estimate.
    share_of_completed_day_range: float | None


@dataclass(frozen=True)
class TemporalPeriod:
    kind: str
    period_start: date
    period_end: date
    trading_dates: tuple[date, ...]
    opens_at: datetime
    closes_at: datetime
    open: float
    close: float
    high: Extreme
    low: Extreme
    width: float
    price_behavior: str
    range_behavior: str
    previous_median_width: float | None = None
    prior_periods: int = 0
    session_development: tuple[SessionDevelopment, ...] = ()
    known_at: datetime | None = None


@dataclass(frozen=True)
class EventTiming:
    label: str
    trading_day: date
    scheduled_at: datetime
    known_at: datetime
    high_timing: str
    low_timing: str


@dataclass(frozen=True)
class CoverageIssue:
    trading_day: date
    session: str
    reason: str


@dataclass(frozen=True)
class TemporalStudy:
    instrument: str
    venue: str
    timezone: str
    price_unit: str
    source_id: str
    as_of: datetime
    daily: tuple[TemporalPeriod, ...] = ()
    weekly: tuple[TemporalPeriod, ...] = ()
    monthly: tuple[TemporalPeriod, ...] = ()
    event_timing: tuple[EventTiming, ...] = ()
    gaps: tuple[CoverageIssue, ...] = ()
    status: str = "historical_descriptive"
    reason: str | None = None

    def extreme_counts(self, period: str, side: str) -> tuple[tuple[str, int], ...]:
        """Frequency counts of local bar time (daily) or venue weekday (week/month)."""
        if period not in ("daily", "weekly", "monthly") or side not in ("high", "low"):
            raise ValueError("Select a daily, weekly or monthly high or low.")
        points = (getattr(row, side) for row in getattr(self, period))
        key = ((p.session + " " + p.local_open.strftime("%H:%M %z")) if period == "daily"
               else p.trading_day.strftime("%A") for p in points)
        return tuple(sorted(Counter(key).items()))

    def event_timing_counts(self, label: str, side: str) -> tuple[tuple[str, int], ...]:
        """Count release-relative outcomes without claiming forward probabilities."""
        if side not in ("high", "low"):
            raise ValueError("Select a daily high or low.")
        counts = Counter(getattr(row, side + "_timing") for row in self.event_timing if row.label == label)
        return tuple(sorted(counts.items()))


def _behavior(high: float, low: float, opened: float, closed: float, threshold: float) -> str:
    if high == low:
        return "flat"
    move = (closed - opened) / (high - low)
    return "directional_up" if move >= threshold else "directional_down" if move <= -threshold else "rotational"


def _bind_baselines(values: list[TemporalPeriod], profile: TemporalProfile) -> tuple[TemporalPeriod, ...]:
    output = []
    for value in values:
        # A period's data may itself have arrived late. Such a predecessor
        # cannot condition a baseline at the next period's decision timestamp.
        prior = [item.width for item in output if item.known_at is not None and item.known_at <= value.opens_at]
        base = median(prior) if len(prior) >= profile.min_comparison_periods else None
        state = "insufficient_prior_periods"
        if base is not None:
            if base == 0:
                state = "zero_baseline_unresolved"
            else:
                state = ("expanded" if value.width >= base * profile.expansion_fraction else
                         "compressed" if value.width <= base / profile.expansion_fraction else "typical")
        output.append(replace(value, range_behavior=state, previous_median_width=base, prior_periods=len(prior)))
    return tuple(output)


def _period_bounds(day: date, kind: str, week_start: int) -> tuple[date, date]:
    if kind == "weekly":
        origin = day - timedelta(days=(day.weekday() - week_start) % 7)
        return origin, origin + 6 * _DAY
    return day.replace(day=1), day.replace(day=monthrange(day.year, day.month)[1])


def _periods(daily, trading_days, calendar, as_of, zone, profile, kind):
    grouped = defaultdict(list)
    for row in daily:
        grouped[_period_bounds(row.period_start, kind, calendar.week_start)].append(row)
    output = []
    for (start, end), rows in sorted(grouped.items()):
        if (start < calendar.coverage_start or end > calendar.coverage_end
                or as_of.astimezone(zone).date() <= end):
            continue
        dates = tuple(row.period_start for row in rows)
        if dates != tuple(day for day in _dates(start, end) if day in trading_days):
            continue
        high = max((row.high for row in rows), key=lambda point: point.price)
        low = min((row.low for row in rows), key=lambda point: point.price)
        first, last = rows[0], rows[-1]
        output.append(TemporalPeriod(kind, start, end, dates, first.opens_at, last.closes_at, first.open, last.close,
                                     high, low, high.price - low.price,
                                     _behavior(high.price, low.price, first.open, last.close,
                                               profile.directional_fraction), "unmeasured",
                                     known_at=max(row.known_at for row in rows)))
    return _bind_baselines(output, profile)


def _event_cohorts(items, by_day, daily, now, instrument):
    if not items:
        return ()
    outcomes = []
    for event in items:
        if not isinstance(event, TemporalEvent) or event.instrument != instrument or not _text(event.label):
            raise ValueError("Temporal events must have an exact instrument and explicit label.")
        scheduled, known = _utc(event.scheduled_at), _utc(event.known_at)
        if scheduled > now or known > scheduled:
            continue
        for record in daily:
            if known > record.opens_at or not any(
                session.opens_at <= scheduled < session.closes_at for session in by_day[record.period_start]
            ):
                continue

            def timing(point):
                if point.bar_close <= scheduled:
                    return "before_event"
                if point.bar_open >= scheduled:
                    return "after_event"
                return "release_bar_order_unknown"

            outcomes.append(EventTiming(event.label, record.period_start, scheduled, known,
                                        timing(record.high), timing(record.low)))
            break
    unique = tuple(dict.fromkeys(outcomes))
    counts = Counter((item.label, item.trading_day) for item in unique)
    return tuple(sorted((item for item in unique if counts[item.label, item.trading_day] == 1),
                        key=lambda item: (item.scheduled_at, item.label)))


def analyze_temporal(
    calendar: VenueCalendar, bars: Iterable[TemporalBar], *, as_of: datetime,
    profile: TemporalProfile, events: Iterable[TemporalEvent] = (),
) -> TemporalStudy:
    """Measure only complete venue periods; return evidence, not a forecast."""
    now = _utc(as_of)
    zone = ZoneInfo(calendar.timezone)
    args = (calendar.instrument, calendar.venue, calendar.timezone, calendar.price_unit, profile.source_id, now)
    if not profile.research_authorized:
        return TemporalStudy(*args, status="unavailable", reason="Historical research authorization is not established.")
    windows = calendar.sessions
    starts = tuple(row.opens_at for row in windows)
    by_day = defaultdict(list)
    observed = defaultdict(list)
    for window in windows:
        by_day[window.trading_day].append(window)
    for bar in bars:
        if (not isinstance(bar, TemporalBar) or bar.instrument != calendar.instrument
                or bar.price_unit != calendar.price_unit or bar.source_id != profile.source_id):
            raise ValueError("Temporal bars may not mix instruments, units or sources.")
        opened, closed, available = _utc(bar.starts_at), _utc(bar.closes_at), _utc(bar.available_at)
        if available > now:
            continue
        candidate = max(0, bisect_right(starts, opened) - 1)
        # Include any crossing bar in validation rather than silently using
        # an aligned neighbor to mask a partial observed interval.
        while candidate < len(windows):
            window = windows[candidate]
            if window.opens_at > opened and window.opens_at >= closed:
                break
            if window.opens_at <= opened < window.closes_at or opened < window.opens_at < closed:
                observed[window].append((opened, closed, available, bar))
            candidate += 1
    daily, gaps = [], []
    interval = profile.bar_interval
    for day, sessions in sorted(by_day.items()):
        if sessions[-1].closes_at > now:
            continue  # An in-progress day is not a failed historical observation.
        pieces, broken = [], False
        for window in sessions:
            rows = sorted(observed[window], key=lambda row: row[0])
            if (window.closes_at - window.opens_at) % interval:
                gaps.append(CoverageIssue(day, window.name, "window_not_tiled_by_sampling_interval"))
                broken = True
                continue
            required = (window.closes_at - window.opens_at) // interval
            if required != len(rows) or any(
                opened != window.opens_at + n * interval or closed != opened + interval
                for n, (opened, closed, _, _) in enumerate(rows)
            ):
                gaps.append(CoverageIssue(day, window.name, "missing_duplicate_or_partial_bars"))
                broken = True
                continue
            if any(
                closed > available or not all(map(_finite, (bar.low, bar.open, bar.close, bar.high)))
                or not bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high
                or not profile.allow_nonpositive_quotes and bar.low <= 0
                for _, closed, available, bar in rows
            ):
                gaps.append(CoverageIssue(day, window.name, "invalid_ohlc_or_availability"))
                broken = True
                continue
            hi = max(rows, key=lambda row: row[3].high)
            lo = min(rows, key=lambda row: row[3].low)
            high = Extreme(hi[3].high, hi[0], hi[1], day, window.name, hi[0].astimezone(zone))
            low = Extreme(lo[3].low, lo[0], lo[1], day, window.name, lo[0].astimezone(zone))
            pieces.append((window, rows[0][3].open, rows[-1][3].close, high, low, max(row[2] for row in rows)))
        if broken:
            continue
        high = max((row[3] for row in pieces), key=lambda point: point.price)
        low = min((row[4] for row in pieces), key=lambda point: point.price)
        opened, closed = pieces[0][1], pieces[-1][2]
        width = high.price - low.price
        developments, running_hi, running_lo, carried = [], float("-inf"), float("inf"), 0.0
        for window, _, _, highest, lowest, _ in pieces:
            running_hi, running_lo = max(running_hi, highest.price), min(running_lo, lowest.price)
            cumulative = running_hi - running_lo
            developments.append(SessionDevelopment(window.name, window.opens_at, window.closes_at,
                                highest.price - lowest.price, cumulative, cumulative - carried,
                                cumulative / width if width else None))
            carried = cumulative
        daily.append(TemporalPeriod("daily", day, day, (day,), sessions[0].opens_at, sessions[-1].closes_at,
                                    opened, closed, high, low, width,
                                    _behavior(high.price, low.price, opened, closed, profile.directional_fraction),
                                    "unmeasured", session_development=tuple(developments),
                                    known_at=max(row[5] for row in pieces)))
    if not daily:
        return TemporalStudy(*args, gaps=tuple(gaps), status="unavailable", reason="No complete eligible venue days.")
    return TemporalStudy(*args, daily=_bind_baselines(daily, profile),
                         weekly=_periods(daily, by_day, calendar, now, zone, profile, "weekly"),
                         monthly=_periods(daily, by_day, calendar, now, zone, profile, "monthly"),
                         event_timing=_event_cohorts(events, by_day, daily, now, calendar.instrument),
                         gaps=tuple(gaps))
