from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from hbe_v6.wei_calendar import Interval, WeekPlan
from hbe_v6.wei_recovery import NativePeriod, QuoteIdentity, audit_reference_gaps, audit_release_clock, certify_week_extremes
from tools.build_wei_recovery_gap import _parse_status


UTC = timezone.utc
ID = QuoteIdentity('Direct vendor', 'Vendor:XAGUSD', 'bid')
FIRST = datetime(2026, 10, 1, 14, tzinfo=UTC)
SECOND = FIRST + timedelta(days=1)
HALF = timedelta(minutes=30)
END = SECOND + 2 * HALF
PLAN = WeekPlan(SECOND.date(), (
    Interval(FIRST, FIRST + 2 * HALF, FIRST.date()),
    Interval(SECOND, END, SECOND.date()),
), 'shortened', 'Verified published provider holiday timetable')
WEEK = NativePeriod(ID, 'weekly', FIRST, END, (27, 30, 25, 27), 'native weekly candle', True)
DAY1 = NativePeriod(ID, 'daily', FIRST, FIRST + 2 * HALF, (27, 28, 26, 27), 'native Thursday candle', True)
DAY2 = NativePeriod(ID, 'daily', SECOND, END, (27, 30, 25, 27), 'native Friday candle', True)
FULL = {FIRST: (27, 28, 26, 27), FIRST + HALF: (27, 28, 26, 27),
        SECOND: (27, 30, 26, 27), SECOND + HALF: (27, 29, 25, 27)}


def cert(observed=FULL, **kwargs):
    options = dict(identity=ID, plan=PLAN, schedule_identity=ID, observed=observed, as_of=END,
                   weekly=WEEK, resolution_minutes=30)
    return certify_week_extremes(**(options | kwargs))


def test_exact_52_week_grid_includes_christmas_risk_and_uses_real_market_close():
    before = datetime.fromisoformat('2026-12-11T16:59:59-05:00')
    after = datetime.fromisoformat('2026-12-11T17:00:00-05:00')
    audit = audit_reference_gaps(identity=ID, quotes={}, conflicts=(), source_months={}, as_of=after)
    assert audit['week_count'] == len(audit['weeks']) == 52 and not audit['qualified_weeks']
    assert audit['first_week_open_et'] == '2025-12-14T18:00:00-05:00'
    assert audit['last_week_close_et'] == '2026-12-11T17:00:00-05:00'
    assert audit['gap_reason_counts']['source_month_not_available'] == 52 * 5 * 23 * 60
    assert audit['weeks'][1]['holiday_risk_only_not_source_closure']
    assert audit['weeks'][1]['reference_sessions'] == 5
    audit_before = audit_reference_gaps(identity=ID, quotes={}, conflicts=(), source_months={}, as_of=before, weeks=1)
    assert audit_before['last_week_ends_et'] == '2026-12-04'


def test_gap_causes_do_not_conflate_quarantine_with_absence_or_invent_closures():
    after = datetime.fromisoformat('2026-12-11T17:00:00-05:00')
    start = int(datetime.fromisoformat('2026-12-06T18:00:00-05:00').timestamp())
    maintenance = int(datetime.fromisoformat('2026-12-07T17:00:00-05:00').timestamp())
    report = audit_reference_gaps(identity=ID, quotes={start: (1, 2, 1, 1), start + 180: (1, 2, 1, 1),
                                                     start - 60: (1, 3, 1, 1), maintenance: (1, 2, 1, 1)},
                                  conflicts=(start + 60,), source_months={'202612': {}}, as_of=after, weeks=1)
    week, = report['weeks']
    assert week['observed_maintenance_bars_outside_reference_intervals'] == 1
    assert week['nearby_outside_reference_boundary_bars'] == 1
    assert week['outside_window_price_sensitivity'] == {
        'high': 'more_extreme_observed_outside_reference_window',
        'low': 'observed_extreme_price_repeated_outside_reference_window'}
    monday = week['session_audit'][0]
    assert monday['conflicts'] == 1 and monday['observed_quote_minutes'] == 2
    assert [span['cause'] for span in monday['missing_spans'][:2]] == [
        'conflicting_or_invalid_quote_quarantined', 'no_quote_in_archive_within_observed_month_span']
    assert week['status'] == 'reference_coverage_incomplete' and report['qualified_weeks'] == 0


def test_provider_confirmed_shortened_schedule_is_not_rejected():
    result = cert(weekly=None)
    assert result['eligible'] and result['status'] == 'verified_full_intraday_grid'
    assert result['calendar_status'] == 'shortened' and result['expected_bars'] == 4


def test_verified_daily_candle_can_rule_out_ties_in_missing_other_day():
    partial = {k: v for k, v in FULL.items() if k != FIRST + HALF}
    result = cert(partial, daily=(DAY1, DAY2))
    assert result['eligible'] and result['status'] == 'verified_native_week_with_daily_bounds'
    assert result['high']['first_verified_utc'] == SECOND.isoformat()
    assert result['low']['last_verified_utc'] == (SECOND + HALF).isoformat()
    assert not cert(partial, weekly=None)['eligible']


def test_weekly_equal_price_with_unobserved_potential_tie_does_not_pass():
    partial = {k: v for k, v in FULL.items() if k != FIRST + HALF}
    result = cert(partial, daily=(DAY2,))
    assert not result['eligible']
    assert result['high']['first_verified_utc'] is None
    assert result['high']['last_verified_utc'] == SECOND.isoformat()
    assert result['high']['possible_unobserved_equal_candles'] == 1


def test_an_hour_can_be_bounded_without_faking_first_minute_or_distributing_an_ambiguous_week():
    all_tied = dict(FULL)
    all_tied[SECOND + HALF] = (27, 30, 25, 27)
    result = cert(all_tied, daily=(DAY1, DAY2), conflicts=(SECOND,))
    assert not result['eligible']
    assert result['high']['first_verified_utc'] is None
    assert result['high']['first_hour_bucket_utc'] == SECOND.isoformat()


@pytest.mark.parametrize('wrong', [QuoteIdentity('Different provider', 'Vendor:XAGUSD', 'bid'),
                                   QuoteIdentity('Direct vendor', 'Vendor:XAGUSD', 'mid')])
def test_native_bounds_cannot_be_borrowed_from_different_feed_or_quote_side(wrong):
    result = cert(weekly=replace(WEEK, identity=wrong))
    assert result['status'] == 'native_week_identity_or_boundary_mismatch' and not result['eligible']
    assert cert(schedule_identity=wrong)['status'] == 'unverified_same_feed_week_schedule'


def test_refuses_mismatched_prices_and_calendar_bounds():
    assert cert(weekly=replace(WEEK, ohlc=(27, 29, 25, 27)))['status'] == 'intraday_contradicts_native_week'
    assert cert(weekly=replace(WEEK, start=FIRST - HALF))['status'] == 'native_week_identity_or_boundary_mismatch'
    assert cert(as_of=END - timedelta(seconds=1))['status'] == 'week_not_closed'


def test_vendor_status_report_bounds_a_real_tick_gap_without_proving_a_market_closure():
    native = _parse_status(['HistData.com', 'Gap of 117s found between 20261206180159 and 20261206180400.'])
    start = int(datetime.fromisoformat('2026-12-06T18:00:00-05:00').timestamp())
    audit = audit_reference_gaps(identity=ID, quotes={start + 60: (1, 2, 1, 1), start + 4 * 60: (1, 2, 1, 1)},
                                 conflicts=(), source_months={'202612': {}}, vendor_tick_gap_bounds=native,
                                 as_of=datetime.fromisoformat('2026-12-11T17:00:00-05:00'), weeks=1)
    assert audit['vendor_reported_tick_gap_minutes'] == 2 and audit['qualified_weeks'] == 0
    session = audit['weeks'][0]['session_audit'][0]
    documented = [s for s in session['missing_spans'] if s['vendor_report_has_no_observed_ticks_for_entire_minute']]
    assert len(documented) == 1 and documented[0]['minute_count'] == 2


def test_clock_probe_labels_one_hour_late_and_leaves_unobserved_release_blank():
    release = datetime.fromisoformat('2026-06-10T08:30:00-04:00')
    event_minute = int(release.timestamp())
    quotes = {event_minute + i * 60: (100, 101, 99, 100) for i in range(-120, 120)}
    quotes[event_minute + 3600] = (100, 110, 99, 100)
    prior = release - timedelta(days=2)
    evidence = audit_release_clock(quotes=quotes, release_markers=[('CPI', release), ('Other', prior)],
                                   as_of=release + timedelta(hours=2))
    assert evidence['groups'] == {'europe_daylight_period': {'one_hour_later': 1, 'unobservable': 1}}
    assert evidence['events'][0]['activity_ratio_one_hour_later'] == 5.5
    assert evidence['events'][1]['activity_ratio_at_release'] is None
