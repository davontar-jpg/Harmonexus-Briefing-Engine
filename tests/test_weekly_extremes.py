from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from hbe_v6.analytics_temporal import TemporalEvent
from hbe_v6.wei_calendar import Interval, WeekPlan, dukascopy_silver_weeks
from hbe_v6.weekly_extremes import Bar, Series, build_study


UTC = timezone.utc
M5 = Series('XAGUSD', 'fixture', 'spot', 'bid', 5, 'synthetic')
H1 = replace(M5, minutes=60)


def dt(day, hh, mm=0):
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=UTC)


def plan(i, *, status='regular', windows=((0, 14, 0), (1, 15, 0), (2, 15, 0)), duration=5):
    monday = date(2024, 3, 4) + timedelta(weeks=i)
    intervals = tuple(Interval(dt(monday + timedelta(days=wd), h, m),
                               dt(monday + timedelta(days=wd), h, m) + timedelta(minutes=duration),
                               monday + timedelta(days=wd)) for wd, h, m in windows)
    return WeekPlan(monday + timedelta(days=4), intervals, status, 'synthetic provider schedule')


def make_bars(week, hi=0, lo=2):
    return [Bar(session.start, 20, 25 if i == hi else 22, 10 if i == lo else 18, 21)
            for i, session in enumerate(week.intervals)]


def test_dominant_marginal_day_and_hour_are_not_combined():
    # Monday with disparate hours is the weekday winner. Tuesday and Wednesday at 10 are
    # the hourly winners collectively. Never invent the unobserved Monday 10 bucket.
    weeks = [plan(i, windows=((0, (13, 16, 17)[i % 3], 0), (1, 14, 0), (2, 14, 0))) for i in range(7)]
    # Force a constant ET offset for fixture windows across the spring DST date.
    weeks = [replace(w, intervals=tuple(replace(s, start=s.start + timedelta(hours=(i == 0)),
                                               end=s.end + timedelta(hours=(i == 0))) for s in w.intervals))
             for i, w in enumerate(weeks)]
    bars = [bar for i, w in enumerate(weeks) for bar in make_bars(w, hi=0 if i < 3 else 1 if i < 5 else 2)]
    distribution = build_study(M5, reversed(bars), weeks, weeks[-1].intervals[-1].end).windows['all']['regular']['first']['high']
    assert distribution['weekday'][0]['bucket'] == 'Monday'
    assert distribution['hour'][0]['bucket'] == '10:00'
    assert distribution['joint_weekday_hour'][0]['count'] == 2
    assert ('Monday', '10:00') not in [item['bucket'] for item in distribution['joint_weekday_hour']]
    assert sum(cell['count'] for cell in distribution['joint_weekday_m15']) == 7


def test_ties_count_once_and_move_actual_joint_bins():
    week = plan(0, windows=((0, 14, 5), (1, 15, 20), (2, 15, 40)))
    bars = make_bars(week)
    bars[2] = replace(bars[2], high=25)
    bars[0] = replace(bars[0], low=10)
    study = build_study(M5, bars + [bars[0]], [week], week.intervals[-1].end)
    row = study.weeks[0]
    assert row.status == 'complete'
    assert (row.weekly_open, row.weekly_close, row.weekly_range, row.outcome) == (20, 21, 15, 'higher_close')
    assert row.identical_duplicates == 1
    assert row.high.occurrence_count == row.low.occurrence_count == 2
    assert row.high.first.start_utc == bars[0].start and row.high.last.start_utc == bars[2].start
    detail = study.windows['all']['regular']
    assert detail['n'] == detail['tied_high_weeks'] == detail['tied_low_weeks'] == 1
    assert detail['first']['high']['joint_weekday_m15'][0]['bucket'] == ('Monday', '09:00')
    assert detail['last']['high']['joint_weekday_m15'][0]['bucket'] == ('Wednesday', '10:30')
    assert detail['reporting_status'] == 'monitoring_only'
    assert study.to_dict()['weeks'][0]['high']['first']['start_utc'] == '2024-03-04T14:05:00+00:00'


@pytest.mark.parametrize('defect,status', [
    ('missing', 'incomplete_coverage'), ('nan', 'quarantined'), ('bad_open', 'quarantined'),
    ('conflict', 'quarantined'), ('quarantined_conflict', 'quarantined'),
    ('off_grid', 'quarantined'), ('before_open', 'quarantined'), ('after_close', 'quarantined'),
])
def test_a_complete_week_must_survive_all_data_quality_gates(defect, status):
    week = plan(0)
    bars = make_bars(week)
    asof = week.intervals[-1].end + timedelta(hours=2)
    conflicts = []
    if defect == 'missing':
        bars.pop(1)
    elif defect == 'nan':
        bars[0] = replace(bars[0], low=float('nan'))
    elif defect == 'bad_open':
        bars[0] = replace(bars[0], opened=30)
    elif defect == 'conflict':
        bars.append(replace(bars[0], high=24))
    elif defect == 'quarantined_conflict':
        conflicts.append(bars[0].start)
    elif defect == 'off_grid':
        bars.append(replace(bars[1], start=bars[1].start + timedelta(minutes=15)))
    elif defect == 'before_open':
        bars.append(replace(bars[0], start=bars[0].start - timedelta(minutes=5)))
    else:
        bars.append(replace(bars[-1], start=bars[-1].start + timedelta(minutes=5)))
    study = build_study(M5, bars, [week], asof, conflicts=conflicts)
    assert study.weeks[0].status == status
    assert study.weeks[0].high is study.weeks[0].low is None
    assert study.windows['all']['regular']['n'] == 0


def test_h1_never_reports_m15_and_preserves_half_hour_open():
    week = plan(0, windows=((0, 14, 30), (1, 14, 30)), duration=60)
    study = build_study(H1, make_bars(week, lo=1), [week], week.intervals[-1].end)
    detail = study.windows['all']['regular']['first']['high']
    assert detail['joint_weekday_m15'] is None
    assert detail['joint_weekday_hour'][0]['bucket'] == ('Monday', '09:30')
    assert study.weeks[0].high.first.end_utc - study.weeks[0].high.first.start_utc == timedelta(hours=1)


def test_lookbacks_are_elapsed_calendar_weeks_with_separate_shortened_and_unknown():
    regular, short, unknown, current = (plan(i) for i in range(4))
    short = replace(short, status='shortened')
    unknown = replace(unknown, status='unverified', scheduled_close=unknown.intervals[-1].end, intervals=())
    later = [plan(i) for i in range(4, 8)]
    final = later[-1]
    bars = make_bars(regular) + make_bars(short) + make_bars(current) + make_bars(final)
    study = build_study(M5, bars, [regular, short, unknown, current, *later], final.intervals[-1].end - timedelta(minutes=1))
    assert study.weeks[-1].status == 'incomplete_current_week'
    assert study.weeks[-1].high is None
    assert study.windows['4']['regular']['n'] == 1  # no older backfill
    assert study.windows['4']['shortened']['n'] == 0
    assert study.windows['8']['missing_calendar_weeks'] == 1
    assert study.windows['8']['shortened']['n'] == 1
    assert study.windows['8']['eligibility_counts']['unverified_calendar'] == 1
    assert study.windows['all']['regular']['n'] == 2


def test_session_label_sunday_vs_monday_and_point_in_time_calendar():
    week = dukascopy_silver_weeks(date(2024, 3, 11), date(2024, 3, 15))[0]
    bars = [Bar(session.start + timedelta(minutes=5 * k), 20, 25 if i == k == 0 else 23, 19, 21)
            for i, session in enumerate(week.intervals) for k in range(276)]
    close = week.intervals[-1].end
    prior_event = TemporalEvent('XAGUSD', 'as-published event', bars[100].start, bars[0].start)
    late_event = replace(prior_event, label='known only after the event', known_at=bars[101].start)
    unbound = replace(prior_event, instrument='US30')
    unverified = build_study(M5, bars, [week], close).weeks[0]
    row = build_study(M5, bars, [week], close, [prior_event, late_event, unbound]).weeks[0]
    assert row.high.first.eastern_weekday == 'Sunday' and row.high.first.trading_weekday == 'Monday'
    assert row.high.first.candle_open_et.isoformat() == '2024-03-10T18:00:00-04:00'
    assert row.events == (prior_event,) and unverified.events is None


def test_invalid_calendar_or_market_data_does_not_produce_a_sample():
    week = plan(0)
    bars = make_bars(week)
    asof = week.intervals[-1].end
    with pytest.raises(ValueError, match='offset'):
        build_study(M5, [replace(bars[0], start=bars[0].start.replace(tzinfo=None))], [week], asof)
    with pytest.raises(ValueError, match='source candle resolution'):
        build_study(H1, bars, [week], asof)
    with pytest.raises(ValueError, match='unbroken'):
        build_study(M5, bars, [week, plan(2)], asof)
    with pytest.raises(ValueError, match='as-of horizon'):
        build_study(M5, bars, [week], asof + timedelta(weeks=2))
