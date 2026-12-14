"""Source-specific FXOpen XAGUSD H1 week and native-resolution validation."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from .wei_calendar import Interval, WeekPlan
from .weekly_extremes import EASTERN


UTC = timezone.utc
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
WEEK = timedelta(days=7)
CONTRACT = 'https://support.fxopen.com/portal/en/kb/articles/contract-specifications'
_NEWS = 'https://fxopen.com/'
_WINTER = 'en/news/trading-hours-schedule-for-the-christmas-and-new-year-holiday-period-2025-2026/'


@dataclass(frozen=True)
class ExceptionHours:
    first_absent_et: int | None  # None is an entirely closed trading session.
    notice: str
    description: str


# Provider-dated holiday bulletin + observed quote-API boundary. Keep the last
# quote-bearing bucket where a published retail cutoff falls inside/before it.
# This is not a US equity calendar or a claim of exact account tradability.
EXCEPTION_HOURS = {
    date(2025, 12, 24): ExceptionHours(14, _WINTER, 'Christmas Eve'),
    date(2025, 12, 25): ExceptionHours(None, _WINTER, 'Christmas closure'),
    date(2026, 1, 1): ExceptionHours(None, _WINTER, 'New Year closure'),
    date(2026, 1, 19): ExceptionHours(15, 'en/news/trading-hours-schedule-for-us-martin-luther-king-jr-day-2026/', 'MLK Day'),
    date(2026, 2, 16): ExceptionHours(15, 'en-cy/news/trading-hours-schedule-for-the-us-presidents-day-2026/', 'Presidents Day'),
    date(2026, 4, 3): ExceptionHours(None, 'en-cy/news/easter-2026-changes-to-trading-hours/', 'Good Friday closure'),
    date(2026, 5, 25): ExceptionHours(16, 'en-ae/news/trading-hours-schedule-for-late-spring-bank-holiday/', 'Late May holiday; last quote in 15 ET hour'),
    date(2026, 7, 3): ExceptionHours(14, 'en/news/trading-hours-schedule-for-the-us-independence-day-holiday/', 'Independence Day; one quoted minute in 13 ET hour'),
    date(2026, 9, 7): ExceptionHours(15, 'en/news/trading-hours-schedule-for-us-labor-day/', 'Labor Day'),
    date(2026, 11, 26): ExceptionHours(15, 'en-cy/news/trading-hours-schedule-for-us-thanksgiving/', 'Thanksgiving; final quoted hour contains the early close'),
    date(2026, 11, 27): ExceptionHours(15, 'en-cy/news/trading-hours-schedule-for-us-thanksgiving/', 'Post-Thanksgiving; final quoted hour contains the early close'),
}


def _local(day, hour):
    return datetime.combine(day, time(hour), EASTERN).astimezone(UTC)


def last_closed_friday(as_of):
    if not isinstance(as_of, datetime) or as_of.utcoffset() is None:
        raise ValueError('The evaluation cutoff requires an explicit offset.')
    local = as_of.astimezone(EASTERN)
    friday = local.date() - timedelta(days=(local.weekday() - 4) % 7)
    return friday if as_of >= _local(friday, 17) else friday - WEEK


def plan_for_friday(friday):
    if friday.weekday() != 4:
        raise ValueError('The FXOpen weekly display identity must be a Friday.')
    parts, notes = [], []
    for index in range(4, -1, -1):
        day = friday - index * DAY
        rule = EXCEPTION_HOURS.get(day)
        if rule is not None:
            notes.append(f'{day}: {rule.description} ({_NEWS}{rule.notice})')
            if rule.first_absent_et is None:
                continue
        parts.append(Interval(_local(day - DAY, 18), _local(day, rule.first_absent_et if rule else 17), day))
    source = f'FXOpen XAGUSD bid H1: contract rollover + native UTC quote boundaries; {CONTRACT}'
    if notes:
        source += '; ' + '; '.join(notes)
    return WeekPlan(friday, tuple(parts), 'shortened' if notes else 'regular', source,
                    scheduled_close=_local(friday, 17))


def target_weeks(as_of, count=52):
    if type(count) is not int or not 1 <= count <= 52:
        raise ValueError('Use between 1 and 52 completed FXOpen weeks.')
    friday = last_closed_friday(as_of)
    return tuple(plan_for_friday(friday - n * WEEK) for n in range(count - 1, -1, -1))


def _epoch(stamp):
    return int(stamp.timestamp())


def _fold(bars):
    return bars[0][0], max(b[1] for b in bars), min(b[2] for b in bars), bars[-1][3]


def reconcile(hourly, daily, weekly, plan):
    """Resolve one actual trading week against independent native D1 and W1 API responses.

    Inputs are maps of UTC epoch -> OHLC. Any unknown hour, native disagreement,
    or extra quote outside the audited grid blocks the week. A price tie on the
    known grid is retained, not upgraded to a tick timestamp.
    """
    native_week_key = _epoch(datetime.combine(plan.week_end - 5 * DAY, time.min, UTC))
    last = native_week_key + 7 * 24 * 3600
    selected = {k: hourly[k] for k in sorted(hourly) if native_week_key <= k < last}
    expected = {_epoch(part.start + HOUR * step) for part in plan.intervals
                for step in range((part.end - part.start) // HOUR)}
    got = set(selected)
    if got != expected or not got:
        raise ValueError(f'{plan.week_end}: unknown FXOpen quote-grid divergence ({len(expected - got)} absent, {len(got - expected)} extra); review official hours.')
    daily_from_h1 = defaultdict(list)
    for key, prices in selected.items():
        daily_from_h1[key - key % 86400].append(prices)
    provider_days = {key: value for key, value in daily.items() if native_week_key <= key < last}
    if ({key: _fold(prices) for key, prices in daily_from_h1.items()} != provider_days
        or _fold(list(selected.values())) != weekly.get(native_week_key)
        or _fold([provider_days[key] for key in sorted(provider_days)]) != weekly.get(native_week_key)):
        raise ValueError(f'{plan.week_end}: FXOpen H1, native D1 and native W1 OHLC disagree.')
    return selected, {'week_end_et': plan.week_end.isoformat(), 'native_w1_anchor_utc': datetime.fromtimestamp(native_week_key, UTC).isoformat(),
                       'h1_bars': len(selected), 'native_d1_bars': len(provider_days), 'native_w1_bars': 1,
                       'schedule_class': plan.status, 'exact_h1_d1_w1_ohlc_match': True}
