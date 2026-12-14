"""Capture and audit FXOpen bid index CFD cohorts; never relabel them as cash."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys
import time as clock
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.fetch_wei_fxopen import (FIELDS, GROUP, MAX_BYTES, PUBLIC_API, RESOLUTIONS,
                                    SWAGGER, _check_json, _epoch, _get, _sample,
                                    _windows, SnapshotError, verify_history)
from hbe_v6.wei_calendar import Interval, WeekPlan
from hbe_v6.wei_fxopen import CONTRACT, last_closed_friday, reconcile
from hbe_v6.wei_silver_intelligence import DAYS, Week, _clock, _describe, _validation
from hbe_v6.weekly_extremes import Bar, EASTERN, Series, build_study

IDS = {
    'US30': ('#WS30m', 'Wall Street 30', 'Dow Jones 30 Index (DJI)'),
    'SPX500': ('#SPXm', 'US SPX 500', 'S&P 500 Index - Standard & Poors 500 (SPX)'),
    'NAS100': ('#NDXm', 'US Tech 100', 'NASDAQ 100 Index (NDX)'),
}
PRIVATE = ROOT / '.secrets' / 'wei-003'
CAPTURE_SCHEMA = 'harmonexus.wei.fxopen.index.capture.v1'
SCHEMA = 'harmonexus.wei.fxopen.universe.v1'
DAY = timedelta(days=1)
WEEK = 7 * DAY
UTC = timezone.utc
NEWS = 'https://fxopen.com/'
WINTER = 'en/news/trading-hours-schedule-for-the-christmas-and-new-year-holiday-period-2025-2026/'
THANKSGIVING = 'en/news/trading-hours-schedule-for-us-thanksgiving/'

# FXOpen's published INDICES contract calendar; hours are the first excluded
# H1 bucket in Eastern time, not assertions on exact intrahour trade time.
HOLIDAYS = {
    date(2025, 12, 24): (14, WINTER),
    date(2025, 12, 25): (None, WINTER),
    date(2026, 1, 1): (None, WINTER),
    date(2026, 1, 19): (13, 'en/news/trading-hours-schedule-for-us-martin-luther-king-jr-day-2026/'),
    date(2026, 2, 16): (13, 'en-cy/news/trading-hours-schedule-for-the-us-presidents-day-2026/'),
    date(2026, 4, 3): (10, 'en/news/easter-2026-changes-to-trading-hours/'),
    date(2026, 5, 25): (13, 'en-ae/news/trading-hours-schedule-for-late-spring-bank-holiday/'),
    date(2026, 6, 19): (13, 'en-cy/news/trading-hours-schedule-for-the-us-juneteenth-holiday-and-tuen-ng-festival/'),
    date(2026, 7, 3): (13, 'en/news/trading-hours-schedule-for-the-us-independence-day-holiday/'),
    date(2026, 9, 7): (13, 'en-ae/news/trading-hours-schedule-for-us-labor-day/'),
    date(2026, 11, 26): (13, THANKSGIVING),
    date(2026, 11, 27): (14, THANKSGIVING),
}


def _local_private(path: Path) -> Path:
    dest = (ROOT / path).resolve()
    if PRIVATE.resolve() != PRIVATE or not dest.is_relative_to(PRIVATE):
        raise SnapshotError('Only ignored local .secrets/wei-003 paths are allowed.')
    return dest


def _symbol_uri(symbol):
    return f'{PUBLIC_API}/symbols?' + urlencode({'symbolGroupName': GROUP, 'symbol': symbol})


def _history_uri(symbol, resolution, first, until):
    return f'{PUBLIC_API}/history?' + urlencode({
        'from': _epoch(first), 'to': _epoch(until), 'symbolGroupName': GROUP,
        'symbol': symbol, 'resolution': resolution, 'quoteType': 'Bid', 'volumeType': 'Tick',
    })


def _symbol_details(payload, instrument):
    obj = _check_json(payload)
    symbol, title, _ = IDS[instrument]
    if (obj.get('symbol') != symbol or obj.get('ticker') != symbol or obj.get('description') != title
            or obj.get('timezone') != 'Etc/UTC'
            or not isinstance(obj.get('supported_resolutions'), list)
            or not set(RESOLUTIONS).issubset(obj['supported_resolutions'])):
        raise SnapshotError('FXOpen did not confirm exact index CFD quote identity, UTC and native resolutions.')
    return {'symbol': symbol, 'name': title, 'timezone': obj['timezone'],
            'resolutions': list(RESOLUTIONS)}


def capture(instrument, first, until, directory, *, get=_get, pause=clock.sleep):
    if instrument not in IDS or not 7 <= (until - first).days <= 400:
        raise SnapshotError('Use a supported index CFD and a bounded half-open UTC date interval.')
    directory = _local_private(directory)
    directory.mkdir(parents=True, exist_ok=True)
    symbol, _, benchmark = IDS[instrument]
    prefix = instrument.lower()
    symbol_reply = _sample(directory, f'{prefix}-symbol.json', _symbol_uri(symbol),
                           lambda body: _symbol_details(body, instrument), get, pause)
    files = []
    for res, left, right in _windows(first, until):
        name = f'{prefix}-{res}-{left:%Y%m%d}-{right:%Y%m%d}.json'
        params = _history_uri(symbol, res, left, right)
        meta = _sample(directory, name, params, lambda b: verify_history(b, res, left, right), get, pause)
        files.append({'resolution': res, 'from': left.isoformat(), 'until': right.isoformat(), **meta})
    payload = {'schema': CAPTURE_SCHEMA, 'instrument': instrument, 'benchmark': benchmark,
               'provider': GROUP, 'provider_symbol': symbol, 'quote_side': 'bid', 'market': 'Index CFD',
               'api_docs': SWAGGER, 'from': first.isoformat(), 'until': until.isoformat(),
               'symbol_record': symbol_reply, 'files': files}
    path = directory / f'{prefix}-capture-{first:%Y%m%d}-{until:%Y%m%d}.json'
    if path.resolve() != path:
        raise SnapshotError('Capture manifest cannot be a redirect.')
    if path.exists():
        if _check_json(path.read_bytes()) != payload:
            raise SnapshotError('Existing capture manifest disagrees; retain for review.')
    else:
        with path.open('x', encoding='utf-8', newline='\n') as stream:
            json.dump(payload, stream, indent=2, sort_keys=True)
            stream.write('\n')
    return {'instrument': instrument, 'capture': path.name,
            'bars': {res: sum(x['bars'] for x in files if x['resolution'] == res) for res in RESOLUTIONS}}


def _read_local(path, size=MAX_BYTES):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > size:
        raise SnapshotError('Expected bounded, private local evidence.')
    return path.read_bytes()


def _read_artifact(folder, rec):
    filename = rec['file']
    if Path(filename).name != filename or not filename.endswith('.json'):
        raise SnapshotError('Unexpected recorded capture name.')
    body = _read_local(folder / filename)
    if len(body) != rec['bytes'] or sha256(body).hexdigest() != rec['sha256']:
        raise SnapshotError('A captured source payload disagrees with its recorded digest.')
    return body


def read(path):
    path = _local_private(path)
    raw = _read_local(path, 100_000)
    packet = _check_json(raw)
    instrument = packet.get('instrument')
    if instrument not in IDS:
        raise SnapshotError('Unknown exact-market identifier.')
    symbol, _, benchmark = IDS[instrument]
    if (packet.get('schema') != CAPTURE_SCHEMA or packet.get('provider') != GROUP
            or packet.get('provider_symbol') != symbol or packet.get('benchmark') != benchmark
            or packet.get('market') != 'Index CFD' or packet.get('quote_side') != 'bid'
            or packet.get('api_docs') != SWAGGER):
        raise SnapshotError('Capture is not bound to the documented index CFD quote source.')
    meta = packet['symbol_record']
    if meta['url'] != _symbol_uri(symbol):
        raise SnapshotError('Symbol metadata query does not confirm the exact quoted contract.')
    _symbol_details(_read_artifact(path.parent, meta), instrument)
    left, right = (date.fromisoformat(packet[k]) for k in ('from', 'until'))
    expected = list(_windows(left, right))
    if len(packet['files']) != len(expected):
        raise SnapshotError('Capture does not contain every recorded native range.')
    merged = {res: {} for res in RESOLUTIONS}
    for rec, (res, start, stop) in zip(packet['files'], expected):
        if ((rec['resolution'], rec['from'], rec['until']) != (res, start.isoformat(), stop.isoformat())
                or rec['url'] != _history_uri(symbol, res, start, stop)):
            raise SnapshotError('Capture interval or time basis does not match its recorded request.')
        body = _read_artifact(path.parent, rec)
        info = verify_history(body, res, start, stop)
        if info['bars'] != rec['bars']:
            raise SnapshotError('Capture response count differs from manifest.')
        quote = _check_json(body)
        for stamp, o, h, l, c, _ in zip(*(quote[field] for field in FIELDS)):
            if stamp in merged[res]:
                raise SnapshotError('Overlapping provider quotes are not stitched implicitly.')
            merged[res][stamp] = (o, h, l, c)
    return packet, merged, sha256(raw).hexdigest()


def _local(day, hour):
    return datetime.combine(day, time(hour), EASTERN).astimezone(UTC)


def plan(friday):
    if friday.weekday() != 4:
        raise ValueError('Expected Friday close identity for the native index CFD cohort.')
    intervals, notices = [], []
    for offset in range(4, -1, -1):
        day = friday - offset * DAY
        stop = 17
        if day in HOLIDAYS:
            stop, notice = HOLIDAYS[day]
            notices.append(f'{day}: {NEWS}{notice}')
        if stop is not None:
            intervals.append(Interval(_local(day - DAY, 18), _local(day, stop), day))
    return WeekPlan(friday, tuple(intervals), 'shortened' if notices else 'regular',
                    '; '.join((f'FXOpen Index CFD quote grid: {CONTRACT}', *notices)),
                    scheduled_close=_local(friday, 17))


def _period(cohort, identities):
    exposure = Counter((day, minute) for week in cohort for day, slots in enumerate(week.opportunities)
                       for minute in slots)
    return {
        'n': len(cohort), 'elapsed_in_ledger': len(identities),
        'first_week_end': cohort[0].identity.isoformat() if cohort else None,
        'last_week_end': cohort[-1].identity.isoformat() if cohort else None,
        'sample': {side: _describe(cohort, side, detail=True) for side in ('high', 'low')},
        'exposure_cells': {'60': [{'weekday': DAYS[day], 'start_et': _clock(minute), 'open_weeks': count}
                                  for (day, minute), count in sorted(exposure.items())]},
    }


def summarize(packet, native, digest, as_of, n=52):
    if type(n) is not int or not 1 <= n <= 130:
        raise ValueError('Expected a bounded completed-week history.')
    instrument = packet['instrument']
    as_of = as_of.astimezone(UTC) if as_of.utcoffset() is not None else as_of
    friday = last_closed_friday(as_of)
    requested = tuple(friday - offset * WEEK for offset in range(n - 1, -1, -1))
    compiled, audit, bars = {}, {}, []
    for ending in requested:
        week = plan(ending)
        try:
            matched, parity = reconcile(native['60'], native['1D'], native['1W'], week)
        except ValueError as error:
            audit[ending.isoformat()] = {'qualified': False, 'reason': str(error)}
            compiled[ending] = WeekPlan(ending, (), 'unverified', week.calendar_source,
                                        scheduled_close=week.scheduled_close)
            continue
        compiled[ending] = week
        audit[ending.isoformat()] = {'qualified': True, **parity}
        bars.extend(Bar(datetime.fromtimestamp(stamp, UTC), *quote) for stamp, quote in matched.items())
    selected = []
    if bars:
        series = Series(instrument, GROUP, 'Broker index CFD — not the cash benchmark', 'bid', 60,
                        'complete native grid and reconciled H1/D1/W1', 'index points')
        study = build_study(series, bars, tuple(compiled.values()), as_of=as_of).to_dict()
        for row in study['weeks']:
            ending = date.fromisoformat(row['week_end'])
            if compiled[ending].status == 'unverified':
                continue
            if row['status'] != 'complete' or row['observed_rows'] != row['expected_bars']:
                raise SnapshotError('Validated CFD week diverged within the shared extreme engine.')
            selected.append(Week(ending, row, compiled[ending], 60))
    horizons = {}
    for label in ('13', '26', '52', 'all'):
        identities = set(requested[-int(label):] if label != 'all' else requested)
        cohort = [week for week in selected if week.identity in identities]
        horizons[label] = _period(cohort, identities)
    closed = [week.identity.isoformat() for week in selected]
    return {
        'source': {'provider': GROUP, 'provider_symbol': packet['provider_symbol'], 'quote_side': 'bid',
                   'market': 'Broker index CFD — not cash index', 'minutes': 60, 'api_docs': SWAGGER,
                   'benchmark_reference': packet['benchmark']},
        'instrument': instrument, 'context_only': True,
        'coverage': {'requested': len(requested), 'qualified': len(selected), 'h1': len(native['60']),
                     'd1': len(native['1D']), 'w1': len(native['1W']),
                     'first_week_end': min(closed, default=None), 'last_week_end': max(closed, default=None),
                     'ordinary': sum(week.plan.status == 'regular' for week in selected),
                     'shortened': sum(week.plan.status == 'shortened' for week in selected),
                     'unresolved': len(requested) - len(selected)},
        'horizons': horizons,
        'chronological_validation': _validation(selected),
        'provenance': {'source_capture_sha256': digest, 'weekly_parity_audit': audit,
                       'method': 'Native H1 Bid, not cash; retained only with full reviewed grid and exact native D1/W1 OHLC parity.'},
    }


def build(captures, as_of, dest):
    dest = _local_private(dest)
    components = {}
    for manifest in captures:
        packet, native, digest = read(manifest)
        inst = packet['instrument']
        if inst in components:
            raise SnapshotError('Duplicate index CFD analyst source.')
        components[inst] = summarize(packet, native, digest, as_of)
    artifact = {'schema': SCHEMA, 'as_of_utc': as_of.astimezone(UTC).isoformat(),
                'timezone': 'America/New_York', 'cohorts': components}
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        if json.loads(dest.read_text(encoding='utf-8')) != artifact:
            raise SnapshotError('Existing aggregate differs; use a new ignored destination.')
    else:
        with dest.open('x', encoding='utf-8', newline='\n') as stream:
            json.dump(artifact, stream, ensure_ascii=True, indent=2, sort_keys=True, allow_nan=False)
            stream.write('\n')
    return {inst: item['coverage'] for inst, item in components.items()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='action', required=True)
    net = modes.add_parser('capture')
    net.add_argument('--instrument', choices=tuple(IDS), action='append', required=True)
    net.add_argument('--from', dest='first', type=date.fromisoformat, required=True)
    net.add_argument('--until', type=date.fromisoformat, required=True)
    net.add_argument('--directory', type=Path, required=True)
    offline = modes.add_parser('build')
    offline.add_argument('--capture', type=Path, action='append', required=True)
    offline.add_argument('--as-of', type=datetime.fromisoformat, required=True)
    offline.add_argument('--out', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.action == 'capture':
            for inst in args.instrument:
                print(json.dumps(capture(inst, args.first, args.until, args.directory), sort_keys=True))
        else:
            print(json.dumps(build(args.capture, args.as_of, args.out), sort_keys=True))
    except SnapshotError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (OSError, KeyError, TypeError, ValueError):
        print('Index CFD operation stopped before publishing unverified local evidence.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
