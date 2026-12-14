"""Private, provider-separated weekly research. Neither scores nor sends anything."""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from math import isfinite
from typing import Iterable
from zoneinfo import ZoneInfo

from silver_intraday import market_window

from .analytics_temporal import TemporalEvent
from .wei_calendar import WeekPlan


EASTERN = ZoneInfo('America/New_York')
LOOKBACKS = (4, 8, 13, 26, 52, 104, 156, 260)
MIN_DESCRIPTIVE_WEEKS = 26  # Reporting rule, not a statistical significance threshold.
_DAY_NAMES = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')


@dataclass(frozen=True)
class Series:
    instrument: str
    provider: str
    market: str
    price_side: str
    minutes: int
    evidence_grade: str
    price_unit: str = ''
    allow_nonpositive: bool = False

    def __post_init__(self):
        if type(self.minutes) is not int or self.minutes not in (1, 5, 15, 30, 60):
            raise ValueError('Use source-native M1, M5, M15, M30, or H1 bars.')
        if not all(isinstance(s, str) and s.strip() and len(s) <= 160 and s.isprintable()
                   for s in (self.instrument, self.provider, self.market, self.price_side, self.evidence_grade)):
            raise ValueError('Missing or invalid series provenance.')


@dataclass(frozen=True)
class Bar:
    start: datetime
    opened: float
    high: float
    low: float
    closed: float


@dataclass(frozen=True)
class Occurrence:
    start_utc: datetime
    end_utc: datetime
    candle_open_et: datetime
    eastern_weekday: str
    trading_date: date
    trading_weekday: str
    eastern_hour: str
    eastern_m15: str | None
    reference_session: str


@dataclass(frozen=True)
class Extreme:
    price: float
    first: Occurrence
    last: Occurrence
    occurrence_count: int


@dataclass(frozen=True)
class WeekRecord:
    week_end: date
    status: str
    calendar_class: str
    calendar_source: str
    open_at: datetime | None
    close_at: datetime
    expected_bars: int
    observed_rows: int
    observed_expected_bars: int
    missing_bars: int
    invalid_bars: int
    off_grid_bars: int
    conflicting_starts: int
    identical_duplicates: int
    weekly_open: float | None = None
    weekly_close: float | None = None
    high: Extreme | None = None
    low: Extreme | None = None
    weekly_range: float | None = None
    outcome: str | None = None
    events: tuple[TemporalEvent, ...] | None = None


@dataclass(frozen=True)
class Study:
    series: Series
    as_of_utc: datetime
    weeks: tuple[WeekRecord, ...]
    windows: dict
    outside_week_envelopes: int
    observed_bars: int

    def to_dict(self) -> dict:
        def encode(value):
            if isinstance(value, (date, datetime)):
                return value.isoformat()
            if isinstance(value, dict):
                return {key: encode(item) for key, item in value.items()}
            if isinstance(value, (list, tuple)):
                return [encode(item) for item in value]
            return value

        return encode(asdict(self)) | {
            'schema_version': 1,
            'time_basis': 'Candle-open timestamp in UTC; operator labels in America/New_York (not tick time)',
            'primary_occurrence': 'first native candle; last native candle reported as independent sensitivity',
            'market_session_basis': 'existing Silver regional session classifier; not venue hours',
            'publication_status': 'private descriptive research only',
        }


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError('Weekly extreme timestamps require an explicit UTC offset.')
    return value.astimezone(timezone.utc)


def _valid_ohlc(bar: Bar, allow_nonpositive: bool) -> bool:
    prices = (bar.opened, bar.high, bar.low, bar.closed)
    return (all(type(v) in (int, float) and abs(v) < 1e18 and isfinite(v) for v in prices)
            and (allow_nonpositive or bar.low > 0)
            and bar.low <= min(bar.opened, bar.closed) <= max(bar.opened, bar.closed) <= bar.high)


def _occurrence(start, trading_date, series):
    local = start.astimezone(EASTERN)
    if series.minutes == 60:
        # An H1 bar can start at :30 (e.g. US cash open). Never relabel it as an on-hour candle.
        hour = local.strftime('%H:%M')
        quarter = None
    else:
        hour = f'{local.hour:02d}:00'
        quarter = f'{local.hour:02d}:{local.minute // 15 * 15:02d}' if series.minutes <= 15 else None
    return Occurrence(start, start + timedelta(minutes=series.minutes), local,
                      _DAY_NAMES[local.weekday()], trading_date, _DAY_NAMES[trading_date.weekday()],
                      hour, quarter, market_window(start) if series.instrument == 'XAGUSD' else 'UNKNOWN')


def _extreme(prices, weekly_price, expected, series):
    ties = [start for start, price in prices if price == weekly_price]
    first, last = min(ties), max(ties)
    return Extreme(weekly_price, _occurrence(first, expected[first], series),
                   _occurrence(last, expected[last], series), len(ties))


def _expected(plan, series):
    step = timedelta(minutes=series.minutes)
    expected = {}
    for interval in plan.intervals:
        start, end = _utc(interval.start), _utc(interval.end)
        if end <= start or (end - start) % step or (expected and start <= next(reversed(expected))):
            raise ValueError('Session windows must not overlap and must fit the source candle resolution.')
        if start.second or start.microsecond or (series.minutes < 60 and start.minute % series.minutes):
            raise ValueError('Session boundaries cannot be accurately aggregated at source resolution.')
        for offset in range((end - start) // step):
            expected[start + offset * step] = interval.trading_date
    return expected


def _week_record(plan, ends_at, as_of, bars, conflicts, series, events):
    expected = _expected(plan, series) if plan.status != 'unverified' else {}
    found = {}
    duplicates = invalid = off_grid = 0
    for start, bar in (() if plan.status == 'unverified' else bars):
        if start not in expected:
            off_grid += 1
        elif not _valid_ohlc(bar, series.allow_nonpositive):
            invalid += 1
        elif start in found:
            if found[start] == bar:
                duplicates += 1
            else:
                conflicts.add(start)
        else:
            found[start] = bar
    missing = len(expected) - len(found)
    opened = next(iter(expected), None)
    if ends_at > as_of:
        status = 'incomplete_current_week'
    elif plan.status == 'unverified':
        status = 'unverified_calendar'
    elif not expected:
        status = 'closed_week'
    elif conflicts or invalid or off_grid:
        status = 'quarantined'
    elif not found:
        status = 'no_observations'
    elif missing:
        status = 'incomplete_coverage'
    else:
        status = 'complete'
    result = (plan.week_end, status, plan.status, plan.calendar_source, opened, ends_at,
              len(expected), len(bars), len(found), missing, invalid, off_grid, len(conflicts), duplicates)
    if status != 'complete':
        return WeekRecord(*result)
    hi = max(bar.high for bar in found.values())
    lo = min(bar.low for bar in found.values())
    opened_price, closed_price = found[opened].opened, found[next(reversed(expected))].closed
    outcome = 'higher_close' if closed_price > opened_price else 'lower_close' if closed_price < opened_price else 'unchanged'
    relevant = None if events is None else tuple(
        event for event in events if event.instrument == series.instrument
        and opened <= _utc(event.scheduled_at) < ends_at and _utc(event.known_at) <= _utc(event.scheduled_at)
    )
    return WeekRecord(*result, opened_price, closed_price,
                      _extreme(((t, b.high) for t, b in found.items()), hi, expected, series),
                      _extreme(((t, b.low) for t, b in found.items()), lo, expected, series),
                      hi - lo, outcome, relevant)


def _distribution(occurrences, key, n):
    counts = Counter(key(row) for row in occurrences)
    cells = sorted(counts, key=lambda cell: (-counts[cell], cell))
    return [{'bucket': cell, 'count': counts[cell], 'share': counts[cell] / n} for cell in cells]


def _side(rows, series, side, which):
    occurrences = [getattr(getattr(row, side), which) for row in rows]
    n = len(rows)
    has_m15 = series.minutes <= 15
    return {
        'weekday': _distribution(occurrences, lambda r: r.eastern_weekday, n),
        'hour': _distribution(occurrences, lambda r: r.eastern_hour, n),
        'joint_weekday_hour': _distribution(occurrences, lambda r: (r.eastern_weekday, r.eastern_hour), n),
        'joint_weekday_m15': _distribution(occurrences, lambda r: (r.eastern_weekday, r.eastern_m15), n) if has_m15 else None,
    }


def _cohort(rows, series, calendar_class):
    valid = [row for row in rows if row.status == 'complete' and row.calendar_class == calendar_class]
    n = len(valid)
    return {
        'n': n,
        'planned_cohort_weeks': sum(row.calendar_class == calendar_class for row in rows),
        'reporting_status': 'insufficient_coverage' if not n else
        'monitoring_only' if n < MIN_DESCRIPTIVE_WEEKS else 'descriptive_only',
        'sample_first_week_ending': valid[0].week_end if valid else None,
        'sample_last_week_ending': valid[-1].week_end if valid else None,
        'tied_high_weeks': sum(row.high.occurrence_count > 1 for row in valid),
        'tied_low_weeks': sum(row.low.occurrence_count > 1 for row in valid),
        'first': {side: _side(valid, series, side, 'first') for side in ('high', 'low')},
        'last': {side: _side(valid, series, side, 'last') for side in ('high', 'low')},
    }


def _lookback(completed, series, limit=None):
    rows = completed if limit is None else completed[-limit:]
    return {
        'requested_elapsed_weeks': limit,
        'elapsed_weeks_in_plan': len(rows),
        'missing_calendar_weeks': 0 if limit is None else limit - len(rows),
        'first_week_ending': rows[0].week_end if rows else None,
        'last_week_ending': rows[-1].week_end if rows else None,
        'eligibility_counts': dict(sorted(Counter(row.status for row in rows).items())),
        'regular': _cohort(rows, series, 'regular'),
        'shortened': _cohort(rows, series, 'shortened'),
    }


def build_study(
    series: Series, bars: Iterable[Bar], weeks: Iterable[WeekPlan], as_of: datetime,
    events: Iterable[TemporalEvent] | None = None, conflicts: Iterable[datetime] = (),
) -> Study:
    """Evaluate closed, contiguous planned weeks; never backfill old eligible samples into a recent window."""
    as_of = _utc(as_of)
    plans = tuple(sorted(weeks, key=lambda plan: plan.week_end))
    if not plans or any(b.week_end - a.week_end != timedelta(days=7) for a, b in zip(plans, plans[1:])):
        raise ValueError('Supply a nonempty unbroken sequence of weekly calendar plans.')
    ends = tuple(_utc(p.scheduled_close or p.intervals[-1].end) for p in plans)
    if as_of > ends[-1] + timedelta(days=7):
        raise ValueError('The weekly calendar must extend to the as-of horizon.')
    starts = tuple(_utc(p.intervals[0].start) if p.intervals else end - timedelta(days=6)
                   for p, end in zip(plans, ends))
    if any(start >= end for start, end in zip(starts, ends)) or any(
        close > following for close, following in zip(ends, starts[1:])
    ):
        raise ValueError('Weekly calendar envelopes must not overlap.')
    bars_by_week = [[] for _ in plans]
    conflicts_by_week = [set() for _ in plans]
    step = timedelta(minutes=series.minutes)
    outside = observed = 0
    one_tick = timedelta(microseconds=1)

    def group(start):
        # A misaligned bar that overlaps a planned boundary still invalidates the week.
        idx = bisect_right(starts, start + step - one_tick) - 1
        return idx if idx >= 0 and start < ends[idx] else None

    def nearby(start):
        # Inspect unexpected prices between weeks. Assign them to the nearest weekly edge so a
        # series with a widened close/reopen cannot silently pass a narrower calendar.
        i = bisect_right(starts, start)
        distances = [(abs(start - ends[i - 1]), i - 1)] if i else []
        if i < len(starts):
            distances.append((abs(starts[i] - start), i))
        distance = min(delta for delta, _ in distances)
        return tuple(idx for delta, idx in distances if delta == distance <= timedelta(days=3))

    for bar in bars:
        start = _utc(bar.start)
        if start + step > as_of:
            continue
        observed += 1
        idx = group(start)
        if idx is None:
            outside += 1
        # Same UTC instant + same prices is an identical duplicate even if input offset differs.
        normalized = bar if bar.start.tzinfo is timezone.utc else Bar(start, bar.opened, bar.high, bar.low, bar.closed)
        for holder in nearby(start) if idx is None else (idx,):
            bars_by_week[holder].append((start, normalized))
    for value in conflicts:
        start = _utc(value)
        idx = group(start)
        if start + step <= as_of:
            for holder in nearby(start) if idx is None else (idx,):
                conflicts_by_week[holder].add(start)

    event_rows = None if events is None else tuple(sorted(events, key=lambda e: (_utc(e.scheduled_at), e.label)))
    records = tuple(_week_record(plan, ends[i], as_of, bars_by_week[i], conflicts_by_week[i], series, event_rows)
                    for i, plan in enumerate(plans) if starts[i] <= as_of)
    elapsed = tuple(row for row in records if row.close_at <= as_of)
    windows = {str(limit): _lookback(elapsed, series, limit) for limit in LOOKBACKS}
    windows['all'] = _lookback(elapsed, series)
    return Study(series, as_of, records, windows, outside, observed)
