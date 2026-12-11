"""Synthetic cadence tests for the instrument-specific temporal engine."""
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from hbe_v6.analytics_temporal import (
    SessionWindow, TemporalBar, TemporalEvent, TemporalProfile, VenueCalendar, analyze_temporal,
)

UTC = timezone.utc
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
FIRST = date(2026, 1, 1)
UNIT = "synthetic quote units"
PROFILE = TemporalProfile(HOUR, 0.55, 1.5, 2, "fixture-A", research_authorized=True)


def moment(day, h, z=UTC):
    return datetime.combine(day, time(h), z)


def windows(day, zone=UTC):
    return (
        SessionWindow(day, "Opening", moment(day, 9, zone), moment(day, 10, zone)),
        SessionWindow(day, "Closing", moment(day, 11, zone), moment(day, 12, zone)),
    )


def calendar(first=FIRST, days=1, *, closed=(), zone="UTC", week_start=0, instrument="FIX-A", unit=UNIT):
    schedule = tuple(session for n in range(days) if (day := first + n * DAY) not in closed
                     for session in windows(day, ZoneInfo(zone)))
    return VenueCalendar(instrument, "Explicit synthetic venue", zone, unit, first,
                         first + (days - 1) * DAY, schedule, frozenset(closed), week_start)


def bars_for(cal):
    return [
        TemporalBar(
            cal.instrument, cal.price_unit, PROFILE.source_id, session.opens_at, session.closes_at,
            100 if session.name == "Opening" else 103,
            105 if session.name == "Opening" else 110,
            98 if session.name == "Opening" else 92,
            104 if session.name == "Opening" else 109,
            session.closes_at,
        )
        for session in cal.sessions
    ]


def study(cal, rows, *, as_of=None, profile=PROFILE, events=()):
    return analyze_temporal(cal, rows, as_of=as_of or moment(cal.coverage_end + DAY, 12),
                            profile=profile, events=events)


def test_session_contributions_and_extremes_stay_descriptive():
    cal = calendar()
    result = study(cal, bars_for(cal))
    row, = result.daily
    assert result.status == "historical_descriptive"
    assert row.trading_dates == (FIRST,) and row.high.session == row.low.session == "Closing"
    assert row.high.bar_open == moment(FIRST, 11) and row.low.bar_close == moment(FIRST, 12)
    assert row.width == 18 and row.price_behavior == "rotational"
    assert row.range_behavior == "insufficient_prior_periods"
    assert tuple(item.added_range for item in row.session_development) == (7, 11)
    assert row.session_development[0].share_of_completed_day_range == pytest.approx(7 / 18)
    assert row.session_development[-1].share_of_completed_day_range == 1
    assert result.extreme_counts("daily", "high") == (("Closing 11:00 +0000", 1),)
    assert not result.weekly and not result.monthly


def test_calendar_has_explicit_closures_and_never_assumes_a_weekend_or_holiday():
    with pytest.raises(ValueError, match="Coverage must explicitly designate every date"):
        VenueCalendar("FIX-A", "Synthetic venue", "UTC", UNIT, FIRST, FIRST + DAY,
                      windows(FIRST), frozenset())
    with pytest.raises(ValueError, match="without duplicate sessions or closures"):
        VenueCalendar("FIX-A", "Synthetic venue", "UTC", UNIT, FIRST, FIRST,
                      windows(FIRST), frozenset({FIRST}))
    with pytest.raises(ValueError, match="overlap"):
        VenueCalendar("FIX-A", "Synthetic venue", "UTC", UNIT, FIRST, FIRST,
                      (*windows(FIRST), SessionWindow(FIRST, "Crossing", moment(FIRST, 9), moment(FIRST, 11))),
                      frozenset())
    sunday = date(2026, 1, 4)
    test_calendar = calendar(sunday)
    assert study(test_calendar, bars_for(test_calendar)).daily[0].period_start == sunday


def test_week_month_cannot_use_part_of_a_declared_venue_period():
    closed = {FIRST + n * DAY for n in range(31)
              if n == 0 or (FIRST + n * DAY).weekday() >= 5}
    cal = calendar(days=31, closed=closed)
    rows = bars_for(cal)
    result = study(cal, rows)
    assert len(result.daily) == 21
    assert [row.period_start.day for row in result.weekly] == [5, 12, 19]
    assert len(result.monthly) == 1
    assert result.monthly[0].period_end == date(2026, 1, 31)
    assert result.monthly[0].high.trading_day == date(2026, 1, 2), "ties use the earliest eligible bar"
    assert result.extreme_counts("monthly", "low") == (("Friday", 1),)
    invalid_date = date(2026, 1, 14)
    partial = study(cal, [row for i, row in enumerate(rows) if not (
        i % 2 == 1 and row.starts_at.date() == invalid_date
    )])
    assert len(partial.daily) == 20
    assert not partial.monthly and [row.period_start.day for row in partial.weekly] == [5, 19]
    assert partial.gaps[0].trading_day == invalid_date
    # The data may be complete, but the January schedule has not closed yet.
    assert not study(cal, rows, as_of=moment(date(2026, 1, 31), 23)).monthly


def test_venue_week_anchor_and_non_utc_timing_are_not_inherited_from_silver():
    sat = date(2026, 1, 3)
    cal = calendar(sat, days=7, week_start=5, zone="Asia/Kolkata")
    result = study(cal, bars_for(cal))
    week, = result.weekly
    assert week.period_start == sat and week.period_end == date(2026, 1, 9)
    assert result.extreme_counts("daily", "high") == (("Closing 11:00 +0530", 7),)
    assert week.high.bar_open == datetime(2026, 1, 3, 5, 30, tzinfo=UTC)
    assert week.trading_dates[0] == sat


def test_dst_full_local_trading_date_counts_twenty_five_hours_without_inventing_bars():
    local = ZoneInfo("America/New_York")
    day = date(2025, 11, 2)
    window = SessionWindow(day, "Continuous", moment(day, 0, local), moment(day + DAY, 0, local))
    cal = VenueCalendar("FIX-A", "Synthetic continuous venue", local.key, UNIT, day, day, (window,), frozenset())
    assert window.closes_at - window.opens_at == timedelta(hours=25)
    rows = [
        TemporalBar("FIX-A", UNIT, PROFILE.source_id, window.opens_at + HOUR*n, window.opens_at + HOUR*(n+1),
                    100, 104, 99, 102, window.opens_at + HOUR*(n+1))
        for n in range(25)
    ]
    assert study(cal, rows).daily[0].width == 5
    assert not study(cal, rows[:-1]).daily


def test_gaps_partial_bars_and_malformed_ohlc_do_not_fill_themselves():
    cal = calendar()
    first, last = rows = bars_for(cal)
    for invalid, reason in (
        ([first], "missing_duplicate_or_partial_bars"),
        ([first, first, last], "missing_duplicate_or_partial_bars"),
        ([first, replace(last, starts_at=last.starts_at - timedelta(minutes=30))], "missing_duplicate_or_partial_bars"),
        ([*rows, replace(last, starts_at=last.starts_at - timedelta(minutes=30))], "missing_duplicate_or_partial_bars"),
        ([first, replace(last, close=111)], "invalid_ohlc_or_availability"),
        ([first, replace(last, available_at=last.closes_at - timedelta(seconds=1))], "invalid_ohlc_or_availability"),
    ):
        result = study(cal, invalid)
        assert result.status == "unavailable" and not result.daily
        assert {gap.reason for gap in result.gaps} == {reason}
    half_hour_tiling_wrong = replace(PROFILE, bar_interval=timedelta(minutes=45))
    result = study(cal, rows, profile=half_hour_tiling_wrong)
    assert {gap.reason for gap in result.gaps} == {"window_not_tiled_by_sampling_interval"}
    assert not study(cal, rows, as_of=moment(FIRST, 11)).gaps


def test_crossing_bar_does_not_leave_later_overlapped_sessions_eligible():
    cal = calendar(days=2)
    rows = bars_for(cal)
    spanning = replace(rows[0], starts_at=moment(FIRST, 8),
                       closes_at=moment(FIRST + DAY, 12), available_at=moment(FIRST + DAY, 12))
    result = study(cal, [*rows, spanning])
    assert len(result.gaps) == 4 and not result.daily


def test_causal_baselines_and_future_revisions_are_not_used_before_available():
    cal = calendar(days=4)
    rows = bars_for(cal)
    first_close, last = rows[1], rows[-1]
    delayed = replace(first_close, available_at=moment(FIRST + DAY, 10))
    expanded = replace(last, high=130, low=72)
    observations = [rows[0], delayed, *rows[2:-1], expanded]
    before = study(cal, observations, as_of=moment(FIRST, 12))
    assert not before.daily and before.gaps[0].session == "Closing"
    after = study(cal, observations)
    assert after.daily[1].prior_periods == 0 and after.daily[2].previous_median_width == 18
    assert after.daily[-1].range_behavior == "expanded"
    future_revision = replace(last, high=190, available_at=moment(FIRST + 20 * DAY, 12))
    assert study(cal, [*rows, future_revision]).daily[-1].high.price == 110


def test_event_conditioning_is_preopen_session_specific_and_release_order_unobservable():
    cal = calendar()
    events = [
        TemporalEvent("FIX-A", "During bar", moment(FIRST, 11) + timedelta(minutes=30), moment(FIRST, 8)),
        TemporalEvent("FIX-A", "At bar open", moment(FIRST, 11), moment(FIRST, 8)),
        TemporalEvent("FIX-A", "Late notice", moment(FIRST, 11), moment(FIRST, 10)),
        TemporalEvent("FIX-A", "In venue break", moment(FIRST, 10), moment(FIRST, 8)),
        TemporalEvent("FIX-A", "Repeated ambiguous", moment(FIRST, 9), moment(FIRST, 8)),
        TemporalEvent("FIX-A", "Repeated ambiguous", moment(FIRST, 11), moment(FIRST, 8)),
        TemporalEvent("FIX-A", "Future release", moment(FIRST + 2 * DAY, 11), moment(FIRST, 8)),
    ]
    result = study(cal, bars_for(cal), events=events)
    assert [row.label for row in result.event_timing] == ["At bar open", "During bar"]
    assert result.event_timing_counts("At bar open", "high") == (("after_event", 1),)
    assert result.event_timing_counts("During bar", "low") == (("release_bar_order_unknown", 1),)
    assert not result.event_timing_counts("Late notice", "high")
    with pytest.raises(ValueError, match="exact instrument"):
        study(cal, bars_for(cal), events=[replace(events[0], instrument="FIX-B")])


def test_units_source_and_authorization_are_explicit_without_reclassifying_rates_as_prices():
    cal = calendar(unit="synthetic yield percent")
    first, last = rows = [
        replace(row, open=-0.1, high=0.0, low=-0.2, close=0.0) for row in bars_for(cal)
    ]
    assert not study(cal, rows).daily
    allowed = study(cal, rows, profile=replace(PROFILE, allow_nonpositive_quotes=True))
    assert allowed.price_unit == "synthetic yield percent" and allowed.daily[0].low.price == -0.2
    for forged in (replace(last, price_unit=UNIT), replace(last, source_id="fixture-B"), replace(last, instrument="FIX-B")):
        with pytest.raises(ValueError, match="may not mix instruments, units or sources"):
            study(cal, [first, forged])

    def must_not_read():
        raise AssertionError("Unauthorized study attempted to read bars.")
        yield

    result = study(cal, must_not_read(), profile=replace(PROFILE, research_authorized=False))
    assert result.status == "unavailable" and "authorization" in result.reason
