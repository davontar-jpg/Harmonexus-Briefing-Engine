"""Provider-specific, UTC session plans for weekly extreme research.

Calendar plans express scheduled time, not observed candle completeness. Regular
hours may seed the Dukascopy-derived silver cohort; holidays and other exceptions
must come from dated evidence for the same provider, never from a candle gap.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
UTC = timezone.utc
CalendarStatus = Literal["regular", "shortened", "unverified"]
DUKASCOPY_SILVER_REGULAR = (
    "Dukascopy XAG/USD recurring session (18:00–17:00 America/New_York); "
    "not a dated holiday archive: "
    "https://www.dukascopy.com/swiss/english/forex/forex-trading-accounts/link/?mob=1"
)
_OPM_URL = "https://www.opm.gov/policy-data-oversight/pay-leave/federal-holidays/"
_DUKASCOPY_EU_NEWS = "https://www.dukascopy.com/europe/english/about/ournews/"
_DUKASCOPY_SWISS_NEWS = "https://www.dukascopy.com/swiss/english/about/ournews/"

# Explicit event dates from provider notices, not a comprehensive historical
# calendar. These flags exclude a week until exact XAG/USD intervals are reviewed.
_DATED_PROVIDER_RISKS = (
    (("2015-04-03", "2015-04-05"), "Easter",
     "https://www.dukascopy.com/swiss/arabic/about/ournews/easter-holiday-news/"),
    (("2015-12-24", "2016-01-01"), "Christmas/New Year bullion",
     _DUKASCOPY_SWISS_NEWS + "market-closures-on-christmas-and-new-year-dbl200430/"),
    (("2016-03-25", "2016-03-28"), "Easter",
     "https://www.dukascopy.com/swiss/cz/about/ournews/dst-and-easter-weekend/"),
    (("2017-04-14", "2017-04-17"), "Easter", _DUKASCOPY_EU_NEWS + "easter-weekend-market-closures-dbl200763"),
    (("2018-03-30", "2018-04-02"), "Easter",
     "https://www.dukascopy.com/swiss/sk/about/ournews/easter-weekend-market-closures-dbl200983/"),
    (("2019-04-19", "2019-04-21"), "Easter", _DUKASCOPY_EU_NEWS + "easter-weekend-market-closures-dbl201441/"),
    (("2020-04-10", "2020-04-12"), "Easter", _DUKASCOPY_EU_NEWS + "easter-weekend-market-closures-dbl201790/"),
    (("2021-04-02", "2021-04-04"), "Easter", _DUKASCOPY_SWISS_NEWS + "easter-weekend-market-closures-2021"),
    # The Friday date is misstated in the notice; both Apr 14 and 15 refer to the same week.
    (("2022-04-14", "2022-04-18"), "Easter",
     "https://www.dukascopy.com/europe/deutsch/about/ournews/easter-weekend-market-closures-2022/"),
    (("2023-04-07", "2023-04-10"), "Easter", _DUKASCOPY_EU_NEWS + "easter-weekend-market-closures-2023/"),
    (("2024-03-29", "2024-04-01"), "Easter", _DUKASCOPY_EU_NEWS + "easter-weekend-market-closures-2024/"),
    (("2024-12-25", "2025-01-01"), "Christmas/New Year bullion",
     _DUKASCOPY_EU_NEWS + "market-closures-during-x-mas-and-new-year-dbl203022"),
    (("2025-01-09",), "Carter National Day of Mourning", _DUKASCOPY_SWISS_NEWS + "us-market-closure-on-9th-of-january-2025"),
    (("2025-04-18", "2025-04-21"), "Easter",
     "https://www.dukascopy.com/swiss/english/full-news/easter-weekend-market-closures-2025/"),
    (("2025-11-27", "2025-11-28"), "Thanksgiving trading breaks", _DUKASCOPY_EU_NEWS + "thanksgiving-day-in-the-us-dbl203236/"),
    (("2025-12-25", "2026-01-01"), "Christmas/New Year bullion",
     _DUKASCOPY_EU_NEWS + "market-closures-during-x-mas-and-new-year-dbl203256/"),
    (("2026-04-03", "2026-04-06"), "Easter", _DUKASCOPY_EU_NEWS + "easter-weekend-market-closures-2026/"),
)


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise ValueError("Calendar timestamps must be timezone-aware UTC")
    return value.astimezone(UTC)


def _date(value: date) -> None:
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError("Calendar labels must be dates, not timestamps")


@dataclass(frozen=True)
class Interval:
    """A scheduled half-open UTC interval and its provider trading-date label."""

    start: datetime
    end: datetime
    trading_date: date

    def __post_init__(self) -> None:
        start, end = _utc(self.start), _utc(self.end)
        if end <= start:
            raise ValueError("A scheduled interval must have positive duration")
        _date(self.trading_date)
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "end", end)


@dataclass(frozen=True)
class WeekPlan:
    """One provider week, including the source of calendar evidence.

    A nonempty plan closes at its last scheduled interval unless an explicit
    horizon is supplied. Empty/unknown and fully closed weeks need a nominal or
    confirmed horizon so they can be distinguished from a still-open week.
    """

    week_end: date
    intervals: tuple[Interval, ...]
    status: CalendarStatus
    calendar_source: str
    scheduled_close: datetime | None = None

    def __post_init__(self) -> None:
        _date(self.week_end)
        if self.status not in ("regular", "shortened", "unverified"):
            raise ValueError("Unknown calendar status")
        if not isinstance(self.calendar_source, str) or not self.calendar_source.strip():
            raise ValueError("Calendar evidence provenance is required")
        intervals = tuple(self.intervals)
        if not intervals and (self.status == "regular" or self.scheduled_close is None):
            raise ValueError("Empty week plans require a non-regular status and a close horizon")
        if self.status == "unverified" and intervals:
            raise ValueError("An unverified week may not supply authoritative intervals")
        if not all(isinstance(interval, Interval) for interval in intervals):
            raise ValueError("Week plan requires interval records")
        # Nominal week end is an identity, not necessarily a day with market observations.
        if any(not 0 <= (self.week_end - interval.trading_date).days < 7 for interval in intervals):
            raise ValueError("Trading-date label is outside its calendar week")
        if any(left.end > right.start or left.trading_date > right.trading_date
               for left, right in zip(intervals, intervals[1:])):
            raise ValueError("Scheduled intervals must be ordered and nonoverlapping")
        object.__setattr__(self, "intervals", intervals)
        if self.scheduled_close is not None:
            close = _utc(self.scheduled_close)
            if intervals and close < intervals[-1].end:
                raise ValueError("Scheduled close precedes required coverage")
            object.__setattr__(self, "scheduled_close", close)


def _silver_session(trading_date: date) -> Interval:
    previous_day = trading_date - timedelta(days=1)
    start = datetime.combine(previous_day, time(18), NY).astimezone(UTC)
    end = datetime.combine(trading_date, time(17), NY).astimezone(UTC)
    return Interval(start, end, trading_date)


def _range(first: date, last: date) -> None:
    _date(first)
    _date(last)
    if first > last:
        raise ValueError("Calendar date range is reversed")


def _friday(day: date) -> date:
    return day + timedelta(days=(4 - day.weekday()) % 7)


def dukascopy_silver_weeks(first: date, last: date, *,
                          exceptions: Iterable[WeekPlan] = ()) -> tuple[WeekPlan, ...]:
    """Return consecutive week plans whose nominal Friday is in [first, last].

    Pass only dated same-provider exceptions: a shortened plan with documented
    intervals, or an unverified plan with a provenance note and explicit horizon
    when special hours are known to apply but exact intervals are unconfirmed.
    Do not prepare exceptions by following holes in observed OHLC. No holidays
    from generic stock, futures, or federal calendars are inferred here.
    """
    _range(first, last)
    overrides = {}
    for plan in exceptions:
        if not isinstance(plan, WeekPlan) or plan.status == "regular":
            raise ValueError("Calendar exception must be shortened or unverified")
        if plan.week_end in overrides:
            raise ValueError("Duplicate calendar exception for week")
        if plan.calendar_source == DUKASCOPY_SILVER_REGULAR:
            raise ValueError("Calendar exceptions require dated evidence, not the regular schedule")
        if plan.week_end.weekday() != 4 or any(interval.trading_date.weekday() >= 5 for interval in plan.intervals):
            raise ValueError("Dukascopy silver uses Friday identity and Monday–Friday trading dates")
        overrides[plan.week_end] = plan
    plans = []
    friday = _friday(first)
    while friday <= last:
        if friday in overrides:
            plans.append(overrides[friday])
        else:
            dates = (friday - timedelta(days=offset) for offset in range(4, -1, -1))
            plans.append(WeekPlan(friday, tuple(_silver_session(d) for d in dates),
                                  "regular", DUKASCOPY_SILVER_REGULAR))
        if (last - friday).days < 7:
            break
        friday += timedelta(days=7)
    return tuple(plans)


def _observed(day: date) -> date:
    adjustment = {5: -1, 6: 1}.get(day.weekday(), 0)
    return day + timedelta(days=adjustment)


def _nth_weekday(year: int, month: int, weekday: int, occurrence: int) -> date:
    start = date(year, month, 1)
    return start + timedelta(days=(weekday - start.weekday()) % 7 + 7 * (occurrence - 1))


def _federal_dates(year: int) -> Iterator[tuple[date, str]]:
    fixed = [(1, 1, "New Year's Day"), (7, 4, "Independence Day"),
             (11, 11, "Veterans Day"), (12, 25, "Christmas Day")]
    if year >= 2021:
        fixed.append((6, 19, "Juneteenth"))
    for month, day, name in fixed:
        yield _observed(date(year, month, day)), name
    for month, weekday, nth, name in (
        (1, 0, 3, "Martin Luther King Jr. Day"), (2, 0, 3, "Washington's Birthday"),
        (9, 0, 1, "Labor Day"), (10, 0, 2, "Columbus Day"), (11, 3, 4, "Thanksgiving"),
    ):
        yield _nth_weekday(year, month, weekday, nth), name
    may_end = date(year, 5, 31)
    yield may_end - timedelta(days=may_end.weekday()), "Memorial Day"


def dukascopy_silver_holiday_risks(first: date, last: date) -> tuple[WeekPlan, ...]:
    """Conservatively flag Friday-labelled weeks with unresolved calendar risk.

    For the archive from 2015 onward, combine U.S. nationwide observed federal
    holiday dates with reviewed Dukascopy notices. The broker says XAG/USD's
    recurring schedule can change on U.S. national holidays; OPM establishes
    observed dates, not whether or when the broker closed. These empty plans are
    not shortened schedules. Uncatalogued gaps are still independently rejected.
    """
    _range(first, last)
    risks = defaultdict(list)
    # Include next Jan 1: a Saturday holiday can be observed the previous Dec 31.
    for year in range(max(first.year, 2015), min(last.year + 1, date.max.year) + 1):
        for day, name in _federal_dates(year):
            friday = _friday(day)
            if first <= friday <= last:
                risks[friday].append(f"{day} OPM observed {name}: {_OPM_URL}")
    for dates, label, source in _DATED_PROVIDER_RISKS:
        for day in map(date.fromisoformat, dates):
            friday = _friday(day)
            if first <= friday <= last:
                risks[friday].append(f"{day} Dukascopy {label} notice: {source}")
    return tuple(WeekPlan(friday, (), "unverified", "Unconfirmed XAG/USD special hours; "
                          + "; ".join(sorted(notes)), _silver_session(friday).end)
                 for friday, notes in sorted(risks.items()))
