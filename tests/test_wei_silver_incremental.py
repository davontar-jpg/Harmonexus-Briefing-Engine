"""No production services: deterministic native quote parity and immutable rollover tests."""
from collections import defaultdict
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import hashlib
import json

import pytest

from hbe_v6.wei_fxopen import plan_for_friday
from hbe_v6.wei_publication import PUBLICATION
from tools import refresh_wei_silver_incremental as incremental


UTC = timezone.utc
APPROVED_CLOSE = date(2026, 12, 11)
NEXT_CLOSE = date(2026, 12, 18)
SAME_WEEK = datetime(2026, 12, 14, 18, tzinfo=UTC)
NEXT_MORNING = datetime(2026, 12, 19, 12, tzinfo=UTC)


def _bytes(data):
    return json.dumps(data, ensure_ascii=False).encode('utf-8')


def _fold(bars):
    return bars[0][0], max(x[1] for x in bars), min(x[2] for x in bars), bars[-1][3]


def _arrays(friday):
    plan = plan_for_friday(friday)
    hour = timedelta(hours=1)
    timestamps = [int((part.start+index*hour).timestamp()) for part in plan.intervals
                  for index in range((part.end-part.start)//hour)]
    hourly = {stamp: (42, 44+index/1000, 40-index/1000, 43) for index, stamp in enumerate(timestamps)}
    daily = defaultdict(list)
    for stamp, values in hourly.items():
        daily[stamp-stamp%86400].append(values)
    anchor = int(datetime.combine(friday-timedelta(days=5), datetime.min.time(), UTC).timestamp())
    return {'60': hourly, '1D': {t: _fold(rows) for t, rows in daily.items()}, '1W': {anchor: _fold(list(hourly.values()))}}


def _mock_collect(root, day, clock, previous, *, calls=None, broken=False):
    def fake_capture(first, until, output, root):
        if calls is not None:
            calls.append((first, until, output))
        return {'manifest': f'fxopen-marginal-xagusd-bid-capture-{first:%Y%m%d}-{until:%Y%m%d}.json'}

    def fake_read(_):
        arrays = _arrays(day)
        if broken:
            arrays['60'].pop(next(iter(arrays['60'])))
        return arrays, hashlib.sha256(str(day).encode()).hexdigest()

    return incremental._new_week(root, day, clock, previous, capture=fake_capture, read=fake_read)


@pytest.fixture
def research(tmp_path):
    public = json.loads(PUBLICATION.read_bytes())
    clock = datetime(2026, 12, 12, 5, tzinfo=UTC)
    origin = [_mock_collect(tmp_path, APPROVED_CLOSE-timedelta(weeks=offset), clock, '0'*64)
              for offset in reversed(range(52))]
    seed = {'schema': 'harmonexus.wei.silver.recovery.v3', 'as_of_utc': clock.isoformat(),
            'native_h1_d1_w1_parity_weeks': 52,
            'private_verified_ledger': {'series': vars(incremental.HOURLY), 'weeks': [x['week'] for x in origin]},
            'native_parity_by_week': [x['native'] for x in origin]}
    source = tmp_path / incremental.SEED
    source.parent.mkdir(parents=True)
    source.write_bytes(_bytes(seed))
    public['instruments']['XAGUSD']['packet_sha256'] = hashlib.sha256(source.read_bytes()).hexdigest()
    public_path = tmp_path / 'data/research' / PUBLICATION.name
    public_path.parent.mkdir(parents=True)
    public_path.write_bytes(_bytes(public))
    return tmp_path, public, public_path


def test_current_period_is_read_only_and_no_newly_closed_week_is_invented(research):
    root, _, public_path = research
    before = public_path.read_bytes()
    never = lambda *_: pytest.fail('An unchanged cutoff must not contact the provider.')
    result = incremental.refresh(SAME_WEEK, root=root, fetch_new=True, collect=never)
    assert result == {'latest_closed': '2026-12-11', 'latest_settled': '2026-12-11', 'public_through': '2026-12-11',
                      'private_verified_through': '2026-12-11', 'missing_weeks': 0, 'new_weeks': 0, 'candidate': None}
    assert public_path.read_bytes() == before and not (root / incremental.STATE).exists()


def test_one_native_week_rotates_three_periods_preserving_original_historical_and_other_coverage(research):
    root, public, public_path = research
    before = public_path.read_bytes()
    calls = []
    def collect(*args):
        return _mock_collect(*args, calls=calls)
    result = incremental.refresh(NEXT_MORNING, root=root, fetch_new=True, ordinary_only=True, collect=collect)
    assert result['new_weeks'] == 1 and result['missing_weeks'] == 0
    left, right, _ = calls.pop()
    assert (left,right) == (date(2026,12,13),date(2026,12,20))
    saved = root / result['candidate']
    raw = saved.read_bytes()
    document = json.loads(raw)
    silver = document['instruments'].pop('XAGUSD')
    original = deepcopy(public['instruments'])
    earlier = original.pop('XAGUSD')
    assert document['instruments'] == original and silver['periods']['all'] == earlier['periods']['all']
    assert [(key, silver['periods'][key]['n'],silver['periods'][key]['last_week']) for key in ('13','26','52')] == [
        ('13',13,'2026-12-18'),('26',26,'2026-12-18'),('52',52,'2026-12-18')]
    assert silver['evidence']['independent_source_checks_last_seed_week'] == '2026-12-11'
    assert public_path.read_bytes() == before and b'weekly_open' not in raw and b'weekly_range' not in raw
    rerun = incremental.refresh(NEXT_MORNING+timedelta(hours=1), root=root, fetch_new=True, collect=collect)
    assert rerun['new_weeks'] == 0 and rerun['candidate'] == result['candidate'] and not calls and saved.read_bytes() == raw


def test_review_and_native_parity_fail_closed_before_writing_any_week(research):
    root, _, _ = research
    never = lambda *_: pytest.fail('Missing reviewed schedule must block before provider contact.')
    with pytest.raises(ValueError, match='review'):
        incremental.refresh(NEXT_MORNING,root=root,fetch_new=True,collect=never)
    with pytest.raises(ValueError, match='divergence'):
        incremental.refresh(NEXT_MORNING,root=root,fetch_new=True,session_reviewed_through=NEXT_CLOSE,
                            collect=lambda *args:_mock_collect(*args,broken=True))
    assert not (root / incremental.STATE).exists()


def test_unreviewed_winter_exception_is_held_and_existing_private_revision_is_not_replaced(research):
    root, _, _ = research
    incremental.refresh(NEXT_MORNING,root=root,fetch_new=True,session_reviewed_through=NEXT_CLOSE,collect=_mock_collect)
    previous = root / incremental.STATE / 'ledger' / f'silver-week-{NEXT_CLOSE}.json'
    before = previous.read_bytes()
    never = lambda *_: pytest.fail('Unverified winter hours must not be accepted as regular.')
    with pytest.raises(ValueError,match='holiday coverage'):
        incremental.refresh(NEXT_MORNING+timedelta(days=7),root=root,fetch_new=True,
                            ordinary_only=True,collect=never)
    assert previous.read_bytes() == before


def test_ordinary_automation_flags_observed_and_regional_holidays():
    assert not incremental._session_risks(date(2026,12,18))
    assert date(2027,1,1) in incremental._session_risks(date(2027,1,1))
    assert date(2027,3,26) in incremental._session_risks(date(2027,3,26))
    assert date(2027,3,29) in incremental._session_risks(date(2027,4,2))
    assert date(2027,6,18) in incremental._session_risks(date(2027,6,18))
    assert date(2027,11,26) in incremental._session_risks(date(2027,11,26))


def test_corrupt_chain_is_not_replayed_or_promoted(research):
    root, _, _ = research
    incremental.refresh(NEXT_MORNING,root=root,fetch_new=True,session_reviewed_through=NEXT_CLOSE,collect=_mock_collect)
    revision = root / incremental.STATE / 'ledger' / f'silver-week-{NEXT_CLOSE}.json'
    document = json.loads(revision.read_bytes())
    document['previous_sha256'] = 'f'*64
    revision.write_bytes(_bytes(document))
    with pytest.raises(ValueError,match='chronological validation'):
        incremental.refresh(NEXT_MORNING,root=root)
