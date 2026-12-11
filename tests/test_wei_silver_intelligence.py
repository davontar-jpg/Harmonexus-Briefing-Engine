from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from zipfile import ZipFile

import pytest

from hbe_v6.wei_calendar import dukascopy_silver_weeks
from hbe_v6.wei_silver_intelligence import _right_tail, analyze_silver, operator_view
from hbe_v6.weekly_extremes import Bar, EASTERN, Series, build_study
from tools.build_wei_silver_intelligence import _events, histdata_challenger


def make_study(minutes=60):
    plans = dukascopy_silver_weeks(date(2024, 4, 5), date(2024, 5, 31))
    high_at = [('Friday', 13), ('Friday', 14), ('Friday', 14), ('Friday', 9),
               ('Sunday', 18), ('Sunday', 18), ('Sunday', 18), ('Tuesday', 10)]
    bars = []
    for plan, (day, hour) in zip(plans, high_at):
        for session in plan.intervals:
            for i in range(23 * 60 // minutes):
                start = session.start + timedelta(minutes=i * minutes)
                t = start.astimezone(EASTERN)
                selected = (t.strftime('%A'), t.hour, t.minute) == (day, hour, 0)
                is_low = (t.strftime('%A'), t.hour, t.minute) == ('Monday', 8, 0)
                bars.append(Bar(start, 100, 112 if selected else 103, 90 if is_low else 96, 101))
    series = Series('XAGUSD', 'synthetic quote', 'spot', 'bid', minutes, 'fixture')
    study = build_study(series, bars, plans, plans[-1].scheduled_close or plans[-1].intervals[-1].end)
    return study.to_dict(), plans


def test_three_different_questions_use_distinct_denominators():
    raw, plans = make_study()
    packet = analyze_silver(raw, plans)
    high = packet['long_term']['high']
    assert high['primary_weekdays'] == ['Friday']
    assert high['weekdays']['Friday'] == {'count': 4, 'denominator': 8, 'rate': .5}
    top, = high['primary_timing']['Friday']
    assert (top['start_et'], top['end_et']) == ('14:00', '15:00')
    assert top['conditional']['rate'] == .5 and top['joint']['rate'] == .25
    overall, = high['global_hour']
    assert overall['weekday'] == 'Sunday' and overall['joint']['rate'] == .375
    pair = high['best_disjoint_pairs']['60']
    assert pair['joint']['count'] == sum(w['joint']['count'] for w in pair['windows'])
    assert top['uniform_open_time_joint_baseline'] == pytest.approx(1 / 115)
    assert packet['sunday_reopen_audit']['high']['reopen_mapped_to_monday_trading_date'] == 3
    assert packet['recent']['52']['n'] == 8
    assert packet['next_operational_window'] is None
    safe = operator_view(packet)
    assert 'private_week_ledger' not in json.dumps(safe) and 'recent_challenger' not in safe
    assert safe['next_operational_window'] is None and safe['evidence_state'] == 'historical_descriptive_only'


def test_h1_never_refines_and_m30_only_supports_its_native_resolution():
    raw, plans = make_study(60)
    packet = analyze_silver(raw, plans)
    assert set(packet['long_term']['high']['native_joint_distributions']) == {'60'}
    raw, plans = make_study(30)
    packet = analyze_silver(raw, plans)
    assert set(packet['long_term']['high']['native_joint_distributions']) == {'30', '60'}
    assert all(r['high']['first']['eastern_m15'] is None for r in raw['weeks'] if r['status'] == 'complete')


def test_refuses_corrupt_close_and_extreme_dates():
    raw, plans = make_study()
    invalid = deepcopy(raw)
    invalid['weeks'][0]['missing_bars'] = 1
    with pytest.raises(ValueError, match='clean full-week'):
        analyze_silver(invalid, plans)
    invalid = deepcopy(raw)
    first = invalid['weeks'][0]['high']['first']
    first['start_utc'] = (_parse(first['start_utc']) - timedelta(days=7)).isoformat()
    with pytest.raises(ValueError, match='scheduled native candle'):
        analyze_silver(invalid, plans)


def _parse(s):
    return datetime.fromisoformat(s)


def test_archival_watch_window_is_not_an_operational_watch():
    raw, plans = make_study()
    future = dukascopy_silver_weeks(date(2024, 6, 7), date(2024, 6, 7))
    packet = analyze_silver(raw, plans, future)
    assert packet['next_operational_window'] is None
    upcoming = packet['next_historical_reference_windows']
    assert {(row['side'], row['start_et']) for row in upcoming} == {
        ('high', '2024-06-02T18:00:00-04:00'), ('high', '2024-06-07T14:00:00-04:00'),
        ('low', '2024-06-03T08:00:00-04:00')}
    assert upcoming[0]['roles'] == ['independent_joint_hour']
    assert {row['status'] for row in upcoming} == {'historical_reference_only'}


def test_exact_opportunity_tail_and_no_threshold_when_heldout_is_small():
    assert _right_tail(2, [.5, .5]) == .25
    assert _right_tail(1, [.5, .5]) == .75
    assert _right_tail(0, [.1, .2]) == pytest.approx(1.)
    raw, plans = make_study()
    timeline = analyze_silver(raw, plans)['chronological_validation']
    assert timeline['status'] == 'insufficient_chronological_sample'
    assert not timeline['tests']


def test_verified_calendar_source_only(tmp_path):
    f = tmp_path / 'calendar.json'
    good = {'label': 'PPI', 'source_url': 'https://www.bls.gov/schedule/2026/12_sched_list.htm',
            'scheduled_at': '2026-12-15T08:30:00-05:00', 'verified_at': '2026-12-11T19:00:00Z'}
    now = datetime(2026, 12, 11, 22, 46, tzinfo=timezone.utc)
    f.write_text(json.dumps([good]), encoding='utf-8')
    assert _events(f, now) == [good]
    f.write_text(json.dumps([dict(good, source_url='https://www.bls.gov@unverified.invalid')]), encoding='utf-8')
    with pytest.raises(ValueError, match='official release'):
        _events(f, now)


def test_histdata_quotes_remain_partial_and_conflicts_are_not_zero_filled(tmp_path):
    zipfile = tmp_path / 'source.zip'
    with ZipFile(zipfile, 'w') as archive:
        archive.writestr('DAT_ASCII_XAGUSD_M1_202601.csv',
                         '20260104 190000;25;26;24;25;0\n'
                         '20260104 190000;25;28;24;25;0\n'
                         '20260104 190100;25;26;24;25;0\n')
    digest = hashlib.sha256(zipfile.read_bytes()).hexdigest()
    zipfile.rename(tmp_path / f'histdata-xagusd-m1-202601-{digest[:12]}.zip')
    recent = histdata_challenger([tmp_path], datetime(2026, 1, 10, tzinfo=timezone.utc))
    assert recent['source_bars'] == recent['conflicts'] == 1
    assert recent['qualified_final_week_n'] == 0 and recent['horizons']['52']['1']['candidate_n'] == 0
    row, = recent['private_week_ledger']
    assert row['minutes'] == row['quarantined_minutes'] == 1
    assert row['hours_present'] == 1 and row['least_minutes_in_any_hour'] == 0
