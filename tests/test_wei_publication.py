"""Acceptance tests for the canonical WEI artifact and its passive presentation."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from hbe_v6 import wei_publication as wei
from hbe_v6.terminal_navigation import terminal_registry
from hbe_v6.workspace_weekly_extremes import directory_rows, executive_markup, make_timing_chart, watch_catalyst


AFTER_CLOSE = '2026-12-12T06:00:00-05:00'


@pytest.fixture
def publication():
    return deepcopy(wei.load_publication())


def test_silver_recent_and_long_observations_publish_as_distinct_cohorts(publication):
    silver = wei.weekly_extreme('XAGUSD', as_of=AFTER_CLOSE, publication=publication)
    recent = wei.selected_period(silver)
    assert silver['default'] == '52'
    assert (recent['n'], recent['elapsed'], recent['first_week'], recent['last_week']) == (
        52, 52, '2025-12-19', '2026-12-11')
    assert (silver['periods']['13']['n'], silver['periods']['26']['n'], silver['periods']['all']['n']) == (13, 26, 280)
    assert silver['periods']['all']['elapsed'] == 561  # The cohort excludes ineligible weeks across the actual span.
    assert recent['source'] != silver['periods']['all']['source']
    assert recent['extremes']['high']['days'] == [4, 8, 12, 4, 13, 0, 11]
    assert recent['extremes']['low']['days'] == [6, 7, 10, 8, 13, 0, 8]
    assert [(row['day'], row['start'], row['count']) for row in wei.primary_timing(recent['extremes']['high'])] == [
        ('Friday', '10:00', 3), ('Friday', '16:00', 3)]
    assert [(row['day'], row['start'], row['count']) for row in wei.primary_timing(recent['extremes']['low'])] == [
        ('Friday', '16:00', 3)]
    assert wei.primary_days(silver['periods']['all']['extremes']['high']) == ('Friday',)
    assert set(recent['extremes']['high']['maps']) == {'60'}
    assert set(silver['periods']['all']['extremes']['high']['maps']) == {'60', '30', '15'}
    assert silver['evidence']['chronology']['predictive'] == 'Not qualified'


def test_heatmap_distinguishes_unavailable_from_observed_zero_and_exact_joint_rates(publication):
    period = publication['instruments']['XAGUSD']['periods']['52']
    high = make_timing_chart(period, 'high', '60').data[0]
    low = make_timing_chart(period, 'low', '60').data[0]
    assert high.z[0][0] == 0  # Monday 00:00 was exposed, with no highs.
    assert high.z[5][0] is None  # Saturday was never an open quote window.
    assert high.z[6][18] == pytest.approx(4 / 52)
    assert low.z[6][18] == pytest.approx(6 / 52)
    assert '6/52' in low.text[6][18]
    markup = executive_markup('XAGUSD', publication['instruments']['XAGUSD'], period)
    assert '13/52 (25.0%)' in markup and '3/52 (5.8%)' in markup
    assert '10:00–11:00 / 16:00–17:00 ET' in markup


@pytest.mark.parametrize('fault', ['weekday_sum', 'duplicate_cell', 'open_count', 'fake_quarter_hour', 'headline_map_mismatch', 'future_week'])
def test_publication_fails_closed_when_counts_or_resolution_are_impossible(publication, fault):
    period = publication['instruments']['XAGUSD']['periods']['52']
    high = period['extremes']['high']
    if fault == 'weekday_sum':
        high['days'][4] += 1
    elif fault == 'duplicate_cell':
        high['maps']['60'].append(high['maps']['60'][0])
    elif fault == 'open_count':
        high['maps']['60'][0][3] = 53
    elif fault == 'fake_quarter_hour':
        high['maps']['15'] = high['maps']['60']
    elif fault == 'headline_map_mismatch':
        high['primary'][0]['count'] += 1
    else:
        period['last_week'] = '2026-12-18'
    with pytest.raises(ValueError, match='unverified weekly counts'):
        wei.validate_publication(publication)


def test_missing_file_is_unavailable_not_demo(monkeypatch, tmp_path):
    wei.load_publication.cache_clear()
    monkeypatch.setattr(wei, 'PUBLICATION', tmp_path / 'missing.json')
    try:
        assert wei.load_publication()['as_of_utc'] is None
        assert wei.weekly_extreme('XAGUSD', as_of=AFTER_CLOSE) is None
        assert wei.briefing_lines(as_of=AFTER_CLOSE) == ()
    finally:
        wei.load_publication.cache_clear()


def test_watches_respect_snapshot_time_eastern_status_staleness_and_context(publication):
    for before_cutoff in ('2026-12-11T23:59:59-05:00', '2026-12-12T05:00:00'):
        assert wei.weekly_extreme('XAGUSD', as_of=before_cutoff, publication=publication) is None
        assert wei.watches('XAGUSD', before_cutoff, publication=publication) == ()
    first, second, *_ = wei.watches('XAGUSD', AFTER_CLOSE, publication=publication)
    assert first.start.isoformat() == second.start.isoformat() == '2026-12-13T18:00:00-05:00'
    assert (first.side, first.count, second.side, second.count, second.denominator) == ('high', 4, 'low', 6, 52)
    assert first.status == 'Upcoming' and first.delivery == 'Notification disabled'
    during = wei.watches('XAGUSD', '2026-12-13T23:30:00+00:00', publication=publication, include_passed=True)
    assert any(row.start == first.start and row.status == 'Currently developing' for row in during)
    assert any(row.status == 'Window passed' for row in during)
    assert wei.watches('XAGUSD', '2026-12-26T08:30:00-05:00', publication=publication) == ()
    silver = publication['instruments']['XAGUSD']
    silver['context_only'] = True
    assert wei.weekly_extreme('XAGUSD', as_of=AFTER_CLOSE, publication=publication) is silver
    assert wei.watches('XAGUSD', AFTER_CLOSE, publication=publication) == ()


def test_catalogue_uses_only_future_verified_official_fallback_and_deduplicates_sources(publication):
    events = wei.catalyst_context('XAGUSD', AFTER_CLOSE, publication=publication)
    assert events[0][0] == 'U.S. Producer Price Index (November 2026)'
    assert events[0][1].isoformat() == '2026-12-15T08:30:00-05:00'
    assert 'bls.gov' in events[0][2]
    assert wei.catalyst_context('DE10Y', AFTER_CLOSE, publication=publication) == ()
    first = publication['catalysts'][0]
    publication['catalysts'] += [
        dict(first, label='Invalid date', scheduled_at='2026-12-13T08:30:00'),
        dict(first, label='Unverified private feed', scheduled_at='2026-12-13T09:00:00-05:00',
             source_url='https://untrusted.example/private'),
        dict(first, label='Look-ahead release', scheduled_at='2026-12-13T10:00:00-05:00',
             verified_at='2026-12-13T00:00:00-05:00'),
    ]
    runtime = SimpleNamespace(label='Official PPI runtime release', at=first['scheduled_at'], status='scheduled')
    now = wei.catalyst_context('XAGUSD', AFTER_CLOSE, (runtime,), publication=publication)
    assert now[0][0] == runtime.label
    assert len(now) == len(events)
    assert all(event[0] not in ('Invalid date', 'Unverified private feed', 'Look-ahead release') for event in now)


def test_directory_keeps_silver_pinned_and_preserves_the_scored_and_reference_universe():
    registry = terminal_registry()
    assert len(registry) == 25
    for order in ('Upcoming watch', 'Weekday', 'Instrument', 'Asset class', 'Weekly high', 'Weekly low'):
        result = directory_rows(registry, AFTER_CLOSE, order)
        assert result[0]['symbol'] == 'XAGUSD'
        assert {row['symbol'] for row in result} == set(registry)
        withheld = next(row for row in result if row['symbol'] == 'US2Y')
        assert withheld['summary']['high'][0] == 'Unavailable' and withheld['watch'] is None
    by_name = directory_rows(registry, AFTER_CLOSE, 'Instrument')
    assert [row['symbol'] for row in by_name[1:]] == sorted(set(registry) - {'XAGUSD'})
    possible_context = [row for row in by_name if row['record'] and row['record'].get('context_only')]
    assert possible_context and all(row['watch'] is None for row in possible_context)


def test_briefing_uses_canonical_headlines_and_passive_historical_watch():
    assert wei.briefing_lines(as_of=AFTER_CLOSE) == (
        'High: Friday | 10:00–11:00 / 16:00–17:00 ET',
        'Low: Friday | 16:00–17:00 ET',
        'Next watch: Fri Dec 18 10:00–11:00 ET (historical)',
        'Catalyst: Tue Dec 15 08:30 ET | U.S. Producer Price Index (November 2026)',
    )


def test_reviewed_dated_watches_share_source_with_dispatcher_and_do_not_roll_unreviewed_weeks():
    schedule = wei.load_reviewed_schedule()
    assert len(schedule['windows']) == 45
    now = '2026-12-14T10:00:00-05:00'
    silver = wei.reviewed_watches('XAGUSD', now)
    assert [(row.side, row.start.hour, row.delivery) for row in silver] == [
        ('high', 10, 'Fri 09:00 ET (default)'), ('high', 16, 'Fri 15:00 ET (default)'),
        ('low', 16, 'Fri 15:00 ET (default)'),
    ]
    secondary = wei.reviewed_watches('XAGUSD', AFTER_CLOSE, include_secondary=True)
    assert secondary[0].start.isoformat() == '2026-12-13T18:00:00-05:00'
    assert secondary[0].role == 'Optional secondary'
    assert wei.reviewed_watches('XAGUSD', '2026-12-19T00:00:00-05:00') == ()
    assert wei.reviewed_watches('SPX500', now) == ()


def test_schedule_rejects_timestamp_and_headline_mismatch(publication):
    schedule = wei.load_reviewed_schedule()
    a, b = [wei.timestamp(schedule[key]) for key in ('publishedAt', 'validUntil')]
    row = next(row for row in schedule['windows'] if row['symbol'] == 'XAGUSD')
    assert wei._reviewed_row_ok(publication, a, b, row)
    assert not wei._reviewed_row_ok(publication, a, b, dict(row, count=row['count'] + 1))
    assert not wei._reviewed_row_ok(publication, a, b, dict(row, week='2026-12-25'))


def test_watch_catalysts_match_the_notification_horizon_without_lookahead():
    now = wei.timestamp(AFTER_CLOSE)
    primary = wei.reviewed_watches('XAGUSD', now)[0]
    optional = wei.reviewed_watches('XAGUSD', now, include_secondary=True)[0]
    assert watch_catalyst(primary, now) is None  # Tuesday PPI has passed by the Friday target.
    assert watch_catalyst(optional, now)[0] == 'U.S. Producer Price Index (November 2026)'
