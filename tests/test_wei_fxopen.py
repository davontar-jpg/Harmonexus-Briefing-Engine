from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from hbe_v6.wei_fxopen import HOUR, last_closed_friday, plan_for_friday, reconcile, target_weeks
from tools.build_wei_fxopen_intelligence import _cross_feeds, build, read_capture
from tools.fetch_wei_fxopen import PRIVATE, snapshot
from tools.refresh_wei_fxopen import capture_dates


UTC = timezone.utc
NOW = datetime(2026, 12, 11, 22, 46, tzinfo=UTC)


def fixture(week):
    plans = plan_for_friday(week)
    hourly = {int((part.start + HOUR * i).timestamp()): (42, 44, 41, 42) for part in plans.intervals
              for i in range((part.end - part.start) // HOUR)}
    first, last = list(hourly)[0], list(hourly)[-1]
    hourly[first] = (40, 43, 39, 41)
    hourly[last] = (42, 48, 41, 45)
    daily_lanes = {}
    for key, ohlc in hourly.items():
        daily_lanes.setdefault(key - key % 86400, []).append(ohlc)
    daily = {k: (v[0][0], max(x[1] for x in v), min(x[2] for x in v), v[-1][3]) for k, v in daily_lanes.items()}
    anchor = int(datetime(week.year, week.month, week.day, tzinfo=UTC).timestamp()) - 5 * 86400
    return plans, hourly, daily, {anchor: (40, 48, 39, 45)}


def test_friday_close_et_dst_and_exact_52():
    plans = target_weeks(NOW)
    assert len(plans) == 52
    assert plans[0].week_end == date(2025, 12, 19)
    assert plans[0].intervals[0].start == datetime(2025, 12, 14, 23, tzinfo=UTC)
    assert plans[-1].scheduled_close == datetime(2026, 12, 11, 22, tzinfo=UTC)
    assert last_closed_friday(datetime(2026, 12, 11, 21, 59, tzinfo=UTC)) == date(2026, 12, 4)
    assert last_closed_friday(datetime(2026, 7, 10, 21, tzinfo=UTC)) == date(2026, 7, 10)
    assert capture_dates(NOW) == (date(2025, 12, 14), date(2026, 12, 12))


def test_exact_native_price_parity_does_not_excuse_an_unknown_missing_hour():
    plan, hourly, daily, weekly = fixture(date(2026, 12, 11))
    found, evidence = reconcile(hourly, daily, weekly, plan)
    assert found == hourly and evidence['h1_bars'] == 115 and evidence['native_d1_bars'] == 6
    hourly.pop(list(hourly)[15])  # day's OHLC still equals H1, but unseen tied prices would be possible
    with pytest.raises(ValueError, match='unknown FXOpen quote-grid'):
        reconcile(hourly, daily, weekly, plan)


def test_daily_or_weekly_price_disagreement_prevents_promotion():
    plan, hourly, daily, weekly = fixture(date(2026, 12, 11))
    revised = deepcopy(daily)
    revised[next(iter(daily))] = (40, 100, 39, 41)
    with pytest.raises(ValueError, match='OHLC disagree'):
        reconcile(hourly, revised, weekly, plan)
    revised = deepcopy(weekly)
    revised[next(iter(weekly))] = (40, 48, 38, 45)
    with pytest.raises(ValueError, match='OHLC disagree'):
        reconcile(hourly, daily, revised, plan)


@pytest.mark.parametrize('week,n', [(date(2025, 12, 26), 89), (date(2026, 4, 3), 92),
                                    (date(2026, 7, 3), 112), (date(2026, 11, 27), 111)])
def test_documented_short_week_is_eligible_without_padding(week, n):
    plan, hourly, daily, weekly = fixture(week)
    _, record = reconcile(hourly, daily, weekly, plan)
    assert record['schedule_class'] == 'shortened' and record['h1_bars'] == n


def test_proven_capture_replays_and_changed_bytes_are_refused(tmp_path_factory):
    # Avoid Windows MAX_PATH when pytest's sandbox temp directory includes the long test name.
    tmp_path = tmp_path_factory.mktemp('wei')
    _, hourly, daily, weekly = fixture(date(2026, 12, 11))
    by_res = {'60': hourly, '1D': daily, '1W': weekly}

    def fetch(url):
        u = urlsplit(url)
        if u.path.endswith('/symbols'):
            content = {'symbol': 'XAGUSD', 'ticker': 'XAGUSD', 'timezone': 'Etc/UTC',
                       'supported_resolutions': ['60', '1D', '1W']}
        else:
            res = parse_qs(u.query)['resolution'][0]
            lanes = [(key, *price, 7) for key, price in by_res[res].items()]
            content = {'s': 'ok', **{k: list(v) for k, v in zip(('t', 'o', 'h', 'l', 'c', 'v'), zip(*lanes))}}
        return json.dumps(content).encode('utf-8')

    evidence = snapshot(date(2026, 12, 6), date(2026, 12, 13), PRIVATE, root=tmp_path,
                        get=fetch, pause=lambda seconds: None)
    manifest = tmp_path / PRIVATE / evidence['manifest']
    packet = build(manifest, NOW, weeks=1)
    assert packet['target_coverage']['qualified'] == 1 and packet['target_coverage']['H1'] == 115
    assert packet['recent_fxopen']['long_term']['high']['primary_weekdays'] == ['Friday']
    assert packet['recent_fxopen']['long_term']['low']['primary_weekdays'] == ['Sunday']
    assert not packet['operator_view']['next_operational_window']
    assert 'private_verified_ledger' not in packet['operator_view']
    assert packet['operator_view']['recent_windows']['13']['high']['primary_weekdays'] == ['Friday']
    assert set(packet['operator_view']['recent_windows']) == {'13', '26', '52'}
    f = next((tmp_path / PRIVATE).glob('*bid-60-*.json'))
    f.write_bytes(f.read_bytes() + b' ')
    with pytest.raises(ValueError, match='changed after capture'):
        read_capture(manifest)


def test_peer_sample_proof_is_bound_to_exact_capture(tmp_path_factory):
    proof = tmp_path_factory.mktemp('wei-peer') / 'sample.json'
    proof.write_text(json.dumps({'schema': 'harmonexus.wei.forexite.crosscheck.v1',
                                 'fxopen_manifest_sha256': 'x', 'comparison': {'high': {'n': 23}}}), encoding='utf-8')
    with pytest.raises(ValueError, match='not bound'):
        _cross_feeds(proof, None, 'y')
    result = _cross_feeds(proof, None, 'x')['forexite']
    assert result['state'] == 'independent_observed_sample_only' and result['result']['high']['n'] == 23
