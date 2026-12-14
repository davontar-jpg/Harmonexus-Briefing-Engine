"""Append verified closed Silver weeks and render a price-free publication candidate.

No production writes, scheduled sends or rolling full-history downloads. Private
research stays under the ignored checkout .secrets directory. The official
FXOpen quote endpoint is only contacted for newly settled, reviewed weeks.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hbe_v6.wei_calendar import _federal_dates, _nth_weekday
from hbe_v6.wei_fxopen import EXCEPTION_HOURS, WEEK, last_closed_friday, plan_for_friday, reconcile
from hbe_v6.wei_publication import PUBLICATION, validate_publication
from hbe_v6.wei_silver_intelligence import _describe, _qualified, _stamp, analyze_silver
from hbe_v6.weekly_extremes import Bar, Series, build_study
from tools.build_wei_fxopen_intelligence import read_capture
from tools.build_wei_publication import _chrono, _latest_periods
from tools.build_wei_silver_intelligence import _events
from tools.fetch_wei_fxopen import GROUP, PRIVATE as RAW_ROOT, snapshot


UTC = timezone.utc
HOURLY = Series('XAGUSD', GROUP, 'broker spot-referenced Silver CFD bid', 'bid', 60,
                'native_H1_D1_W1_reconciled', price_unit='USD per troy ounce')
SEED = Path('.secrets/wei-002/wei-002-r-silver-v3-2026-12-11.json')
STATE = Path('.secrets/wei-005/silver')
CHUNK = 'harmonexus.wei.silver.increment.v1'
MAX_CATCHUP_WEEKS = 4
SETTLEMENT_MARGIN = timedelta(hours=6)
_FIXED_RISK = {(1, 1), (12, 24), (12, 25), (12, 26), (12, 31)}
DAY = timedelta(days=1)


def _easter(year):
    # Gregorian Easter computus; used only to identify a review-required date.
    a, b, c = year % 19, year//100, year % 100
    d, e = divmod(b, 4)
    f = (b+8)//25
    g = (b-f+1)//3
    h = (19*a+b-d-g+15) % 30
    i, k = divmod(c, 4)
    l = (32+2*e+2*i-h-k) % 7
    m = (a+11*h+22*l)//451
    month, zero_based_day = divmod(h+l-7*m+114, 31)
    return date(year, month, zero_based_day+1)


def _session_risks(friday):
    # Holiday calendars are uncertainty flags, never trading-hours evidence.
    days = {friday-offset*DAY for offset in range(5)}
    risky = {day for day in days if (day.month, day.day) in _FIXED_RISK}
    for year in {day.year for day in days} | {friday.year+1}:
        easter = _easter(year)
        last_spring, last_summer = date(year, 5, 31), date(year, 8, 31)
        risky |= ({risk for risk, _ in _federal_dates(year)} | {
            easter - 2*DAY, easter + DAY, _nth_weekday(year, 5, 0, 1),
            last_spring-last_spring.weekday()*DAY, last_summer-last_summer.weekday()*DAY,
            _nth_weekday(year, 11, 3, 4)+DAY,
            # Observed Boxing Day (and a possible extra Monday/Tuesday closure).
            date(year, 12, 28) if date(year, 12, 26).weekday() >= 5 else date(year, 12, 26),
        }) & days
    return risky


def _local_path(root, path, prefix):
    root = root.resolve()
    candidate = Path(os.path.abspath(root / path))
    anchor = root / prefix
    if not candidate.is_relative_to(anchor) or candidate.resolve() != candidate or anchor.resolve() != anchor:
        raise ValueError('Redirect or out-of-scope evidence path.')
    return candidate


def _load(path, limit):
    if not path.is_file() or path.is_symlink() or path.stat().st_size > limit:
        raise ValueError('Expected a bounded evidence file.')
    raw = path.read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def _immutable(path, item):
    raw = (json.dumps(item, ensure_ascii=False, separators=(',', ':'), allow_nan=False) + '\n').encode('utf-8')
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.resolve() != path:
        raise ValueError('Evidence write path redirected.')
    # Publish a completely flushed same-volume tempfile with no replacement.
    # On Windows rename fails if the destination is occupied; POSIX needs link.
    with NamedTemporaryFile(dir=path.parent, prefix='pending-', suffix='.tmp', delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        try:
            if os.name == 'nt':
                os.rename(temporary, path)
            else:
                os.link(temporary, path)
        except FileExistsError:
            if path.is_symlink() or path.stat().st_size != len(raw) or path.read_bytes() != raw:
                raise ValueError('A different immutable candidate already exists; no overwrite.') from None
    finally:
        temporary.unlink(missing_ok=True)
    return hashlib.sha256(raw).hexdigest()


def _proof_matches(row, native):
    last = date.fromisoformat(row['week_end'])
    close = _stamp(row['close_at'])
    study = {'schema_version': 1, 'series': vars(HOURLY), 'as_of_utc': close.isoformat(), 'weeks': [row]}
    _, _, elapsed, qualified = _qualified(study, (plan_for_friday(last),), include_shortened=True)
    if (elapsed != [last] or len(qualified) != 1 or native['week_end_et'] != str(last)
        or native['schedule_class'] != row['calendar_class'] or native['native_w1_bars'] != 1
        or native['native_d1_bars'] < 1 or native['h1_bars'] != row['expected_bars']
        or native['exact_h1_d1_w1_ohlc_match'] is not True):
        raise ValueError('Weekly evidence does not reconcile with its declared date and session.')


def _read_ledger(root, seed_path):
    seed, digest = _load(_local_path(root, seed_path, Path('.secrets')), 28_000_000)
    prior_hash = digest
    rows = seed['private_verified_ledger']['weeks']
    native = seed['native_parity_by_week']
    if (seed['schema'] != 'harmonexus.wei.silver.recovery.v3' or seed['native_h1_d1_w1_parity_weeks'] != 52
        or seed['private_verified_ledger']['series'] != vars(HOURLY) or len(rows) != 52 or len(native) != 52):
        raise ValueError('An original, approved WEI-002-R Silver seed is required.')
    combined = []
    previous_day, previous_clock = None, _stamp(seed['as_of_utc'])
    for row, proof in zip(rows, native, strict=True):
        _proof_matches(row, proof)
        day = date.fromisoformat(row['week_end'])
        if (previous_day and day != previous_day+WEEK) or _stamp(row['close_at']) > previous_clock:
            raise ValueError('The seed is not a contiguous closed-week ledger.')
        combined.append((row, proof))
        previous_day = day
    chain = {digest: previous_day}
    anchor = _local_path(root, STATE / 'ledger', STATE)
    for path in sorted(anchor.glob('silver-week-*.json')):
        chunk, next_hash = _load(_local_path(root, path, STATE), 100_000)
        day = previous_day + WEEK
        clock = _stamp(chunk['validated_at'])
        if (chunk['schema'] != CHUNK or chunk['previous_sha256'] != prior_hash
            or path.name != f'silver-week-{day}.json' or chunk['week']['week_end'] != str(day)
            or not re.fullmatch(r'[0-9a-f]{64}', chunk['capture_sha256'])
            or clock < previous_clock or clock < _stamp(chunk['week']['close_at']) + SETTLEMENT_MARGIN):
            raise ValueError('A prior private weekly revision failed provenance or chronological validation.')
        _proof_matches(chunk['week'], chunk['native'])
        combined.append((chunk['week'], chunk['native']))
        previous_day, prior_hash, previous_clock = day, next_hash, clock
        chain[next_hash] = day
    return combined, chain, digest, prior_hash, previous_clock


def _new_week(root, day, clock, previous_sha256, *, capture=snapshot, read=read_capture):
    plan = plan_for_friday(day)
    cutoff = plan.scheduled_close
    if clock < cutoff + SETTLEMENT_MARGIN:
        raise ValueError('A forming or recently closed week cannot be collected as final evidence.')
    first, until = day - timedelta(days=5), day + timedelta(days=2)
    folder = RAW_ROOT / 'incremental-wei-005' / str(day)
    metadata = capture(first, until, folder, root=root)
    name = f'fxopen-marginal-xagusd-bid-capture-{first:%Y%m%d}-{until:%Y%m%d}.json'
    if metadata['manifest'] != name:
        raise ValueError('Unexpected provider manifest identity.')
    arrays, digest = read(_local_path(root, folder / name, RAW_ROOT))
    selected, native = reconcile(arrays['60'], arrays['1D'], arrays['1W'], plan)
    bars = [Bar(datetime.fromtimestamp(epoch, UTC), *ohlc) for epoch, ohlc in selected.items()]
    row, = build_study(HOURLY, bars, (plan,), cutoff).to_dict()['weeks']
    _proof_matches(row, native)
    return {'schema': CHUNK, 'validated_at': clock.isoformat(), 'capture_sha256': digest,
            'previous_sha256': previous_sha256, 'week': row, 'native': native}


def _candidate(publication, records, chain_hash, seed_hash, seed_end, cutoff, events):
    rows = [row for row, _ in records[-52:]]
    native = [proof for _, proof in records[-52:]]
    plans = tuple(plan_for_friday(date.fromisoformat(row['week_end'])) for row in rows)
    study = {'schema_version': 1, 'series': vars(HOURLY), 'as_of_utc': cutoff.isoformat(), 'weeks': rows}
    _, _, elapsed, qualified = _qualified(study, plans, include_shortened=True)
    if len(qualified) != 52 or len(elapsed) != 52:
        raise ValueError('Publication requires the most recent 52 consecutive verified closed weeks.')
    timing = analyze_silver(study, plans, (), events, include_shortened=True, detailed_horizons=(13, 26, 52))
    candidate = deepcopy(publication)
    silver = candidate['instruments']['XAGUSD']
    previous_end = date.fromisoformat(silver['periods']['52']['last_week'])
    if elapsed[-1] <= previous_end or cutoff < _stamp(publication['as_of_utc']):
        raise ValueError('Do not replace an equal or newer public ledger.')
    silver['periods'].update(_latest_periods(timing, qualified, elapsed))
    silver['packet_sha256'] = chain_hash
    regular = [week for week in qualified if week.raw['calendar_class'] == 'regular']
    silver['regular_high_days'] = _describe(regular, 'high')['primary_weekdays']
    proof = silver['evidence']
    proof.update({'verified_weeks': 52, 'native_w1': 52, 'native_h1': sum(x['h1_bars'] for x in native),
                  'native_d1': sum(x['native_d1_bars'] for x in native), 'ordinary': len(regular),
                  'shortened': 52-len(regular), 'chronology': _chrono(timing['chronological_validation']),
                  'independent_source_checks_last_seed_week': str(seed_end), 'independent_source_checks_seed_sha256': seed_hash})
    candidate['as_of_utc'] = cutoff.isoformat()
    candidate['catalysts'] = timing['upcoming_events']
    return validate_publication(candidate)


def refresh(as_of, *, root=ROOT, seed=SEED, fetch_new=False, session_reviewed_through=None,
            ordinary_only=False, calendar=None, collect=_new_week):
    clock = _stamp(as_of).astimezone(UTC)
    root = root.resolve()
    public, _ = _load(_local_path(root, Path('data/research') / PUBLICATION.name, Path('data/research')), 10_000_000)
    validate_publication(public)
    records, chain, seed_hash, current_hash, validated = _read_ledger(root, seed)
    silver = public['instruments']['XAGUSD']
    published = date.fromisoformat(silver['periods']['52']['last_week'])
    if chain.get(silver['packet_sha256']) != published or clock < validated:
        raise ValueError('Current V6 publication is not anchored to this immutable provider chain.')
    last = date.fromisoformat(records[-1][0]['week_end'])
    closed, settled = last_closed_friday(clock), last_closed_friday(clock-SETTLEMENT_MARGIN)
    added = 0
    if fetch_new and last < settled:
        if ((not ordinary_only and (not isinstance(session_reviewed_through, date) or settled > session_reviewed_through))
            or (settled-last)//WEEK > MAX_CATCHUP_WEEKS):
            raise ValueError('Missing provider-session review or too many weeks for a bounded catch-up.')
        while last < settled:
            following = last+WEEK
            risk = _session_risks(following)
            if risk and (ordinary_only or any(day not in EXCEPTION_HOURS for day in risk)):
                raise ValueError('Potential holiday coverage requires a separately verified provider calendar release.')
            chunk = collect(root, following, clock, current_hash)
            target = _local_path(root, STATE / 'ledger' / f'silver-week-{following}.json', STATE)
            current_hash = _immutable(target, chunk)
            records.append((chunk['week'], chunk['native']))
            validated, last = clock, following
            added += 1
    candidate = None
    if fetch_new and last > published:
        if last != closed:
            raise ValueError('A still-unverified new close blocks an apparently current public release.')
        if calendar:
            source = _local_path(root, calendar, Path('.secrets'))
            events = _events(source, validated)
        else:
            events = [event for event in public.get('catalysts', ())
                      if _stamp(event['verified_at']) <= validated < _stamp(event['scheduled_at']) <= validated+14*timedelta(days=1)]
        data = _candidate(public, records, current_hash, seed_hash, chain[seed_hash], validated, events)
        candidate = _local_path(root, STATE / 'candidates' / f'weekly-extreme-intelligence-{last}.json', STATE)
        _immutable(candidate, data)
    return {'latest_closed': str(closed), 'latest_settled': str(settled), 'private_verified_through': str(last),
            'public_through': str(published), 'new_weeks': added, 'missing_weeks': max(0, (closed-last)//WEEK),
            'candidate': candidate.relative_to(root).as_posix() if candidate else None}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--as-of', type=_stamp, help='Explicit timezone-aware cutoff; defaults to now.')
    parser.add_argument('--seed', type=Path, default=SEED)
    parser.add_argument('--fetch-new', action='store_true', help='Without this flag, status verifies the ledger without downloading or writing.')
    review = parser.add_mutually_exclusive_group()
    review.add_argument('--session-reviewed-through', type=date.fromisoformat, help='Confirm independently reviewed FXOpen schedule dates.')
    review.add_argument('--ordinary-only', action='store_true', help='Routine acquisition; withhold any flagged holiday week, including known exceptions.')
    parser.add_argument('--calendar', type=Path, help='Ignored, separately reviewed official event list under .secrets.')
    args = parser.parse_args(argv)
    now = datetime.now(UTC)
    try:
        as_of = args.as_of or now
        if args.fetch_new and as_of > now:
            raise ValueError('A future clock cannot authorize a provider fetch.')
        info = refresh(as_of, seed=args.seed, fetch_new=args.fetch_new,
                       session_reviewed_through=args.session_reviewed_through,
                       ordinary_only=args.ordinary_only, calendar=args.calendar)
        print(json.dumps(info, sort_keys=True))
        return 0
    except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError) as exc:
        print('No release candidate generated. Check native coverage, provider calendar and immutable chain ('+type(exc).__name__+').', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
