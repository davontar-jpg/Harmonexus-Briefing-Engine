"""Replicate the private Forexite/FXOpen Silver timing cross-check, offline only."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
from zipfile import BadZipFile, ZipFile
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.fetch_wei_fxopen import _history_uri, verify_history

CATALOG = 'https://www.forexite.com/free_forex_quotes/forex_history_arhiv.html'
FOREXITE = 'https://www.forexite.com/free_forex_quotes/'
CET, ET, UTC = ZoneInfo('Europe/Berlin'), ZoneInfo('America/New_York'), timezone.utc
DAY, MINUTE, HOUR, WEEK = timedelta(days=1), timedelta(minutes=1), timedelta(hours=1), timedelta(weeks=1)
MAX_ARCHIVE, MAX_MEMBER = 2_000_000, 10_000_000
HEADER = b'<TICKER>,<DTYYYYMMDD>,<TIME>,<OPEN>,<HIGH>,<LOW>,<CLOSE>'
BOUNDARY_ONLY = 'all_interior_minutes_terminal_minute_unverified'


def _read(path, limit):
    with path.open('rb') as stream:
        body = stream.read(limit + 1)
    if len(body) > limit:
        raise ValueError('Captured file exceeds the configured size limit.')
    return body


def _capture(folder, filename, record):
    target = folder / filename
    if target.resolve() != target:
        raise ValueError('Captured files cannot be redirected.')
    body = _read(target, MAX_ARCHIVE)
    if sha256(body).hexdigest() != record['sha256']:
        raise ValueError('Captured file disagrees with the acquisition hash.')
    return body


def _forexite_rows(body, day):
    """Convert provider-local minute END labels to aware UTC bar starts."""
    with ZipFile(BytesIO(body)) as archive:
        entries = archive.infolist()
        if (len(entries) != 1 or entries[0].filename.lower() != day.strftime('%d%m%y.txt')
                or entries[0].file_size > MAX_MEMBER):
            raise ValueError('Unexpected Forexite archive member.')
        lines = archive.read(entries[0]).splitlines()
    if not lines or lines[0] != HEADER:
        raise ValueError('Unexpected Forexite archive header.')
    day_key = day.strftime('%Y%m%d').encode()
    next_day = (day + DAY).strftime('%Y%m%d').encode()
    for line in lines[1:]:
        if not line.startswith(b'XAGUSD,'):
            continue
        _, stamp_day, stamp_time, *quotes = line.split(b',')
        if (len(quotes) != 4 or len(stamp_time) != 6 or not stamp_time.isdigit()
                or stamp_time[4:] != b'00' or stamp_day != day_key
                and (stamp_day != next_day or stamp_time != b'000000')):
            raise ValueError('Invalid Forexite quote date or minute label.')
        civil = datetime.fromisoformat((stamp_day + b'T' + stamp_time).decode('ascii'))
        earlier = civil.replace(tzinfo=CET, fold=0)
        later = civil.replace(tzinfo=CET, fold=1)
        if earlier.utcoffset() != later.utcoffset():
            raise ValueError('Forexite quote is in an ambiguous or skipped local minute.')
        prices = tuple(Decimal(quote.decode('ascii')) for quote in quotes)
        o, h, l, c = prices
        if (not all(p.is_finite() and 0 < p < 10_000 for p in prices)
                or not l <= min(o, c) <= max(o, c) <= h):
            raise ValueError('Forexite OHLC is malformed.')
        yield earlier.astimezone(UTC) - MINUTE, prices


def _boundary(day):
    return datetime.combine(day, time(23), CET).astimezone(UTC)


def _extreme(hits, quotes, side):
    column, select = (1, max) if side == 'high' else (2, min)
    value = select(quotes[t][column] for t in hits)
    matches = sorted(t for t in hits if quotes[t][column] == value)
    return {'price': str(value), 'first_et': matches[0].astimezone(ET).isoformat(),
            'last_et': matches[-1].astimezone(ET).isoformat(), 'ties': len(matches)}


def _ranges(stamps):
    groups = []
    for stamp in sorted(stamps):
        if groups and stamp == groups[-1][1]:
            groups[-1][1] += MINUTE
        else:
            groups.append([stamp, stamp + MINUTE])
    return [{'from_et': lo.astimezone(ET).isoformat(), 'until_et': hi.astimezone(ET).isoformat(),
             'minutes': (hi - lo) // MINUTE} for lo, hi in groups]


def _forexite_capture(path):
    manifest = json.loads(_read(path, MAX_ARCHIVE))
    first, last = (date.fromisoformat(manifest[k]) for k in ('start', 'end'))
    if (manifest['source_catalog'] != CATALOG or first.weekday() != 6 or last.weekday() != 4
            or last - first != 51 * WEEK + 5 * DAY):
        raise ValueError('A Forexite manifest must describe exactly 52 provider weeks.')
    days = {first + i * DAY for i in range((last - first).days + 1) if (first + i * DAY).weekday() != 5}
    found = {date.fromisoformat(d): row for d, row in manifest['archives'].items()}
    failed = {date.fromisoformat(d): reason for d, reason in manifest['failures'].items()}
    if found.keys() | failed.keys() != days or found.keys() & failed.keys():
        raise ValueError('Forexite manifest does not account for all archive dates.')
    quotes, conflicts, original_count = {}, set(), 0
    for day, meta in sorted(found.items()):
        if meta['date'] != day.isoformat() or meta['url'] != FOREXITE + day.strftime('%Y/%m/%d%m%y.zip'):
            raise ValueError('Unexpected Forexite archive identity.')
        body = _capture(path.parent, day.strftime('%d%m%y.zip'), meta)
        rows = list(_forexite_rows(body, day))
        if len(rows) != meta['silver_rows'] or len(body) != meta['archive_bytes']:
            raise ValueError('Offline Forexite archive counts differ from acquisition.')
        original_count += len(rows)
        for stamp, ohlc in rows:
            if stamp in quotes and ohlc != quotes[stamp]:
                conflicts.add(stamp)
            quotes[stamp] = ohlc

    ledger = []
    for i in range(52):
        sunday = first + i * WEEK
        friday = sunday + 5 * DAY
        opened, closed = _boundary(sunday), _boundary(friday)
        expected = {opened + j * MINUTE for j in range((closed - opened) // MINUTE)}
        hits = (expected & quotes.keys()) - conflicts
        missing = expected - hits
        interior = missing - {closed - MINUTE}
        collision_count = len(conflicts & expected)
        absent = [d.isoformat() for d in sorted(failed) if sunday <= d <= friday]
        status = ('complete_nominal_minute_grid' if not missing and not absent else BOUNDARY_ONLY if not interior
                  and not absent and not collision_count else 'unqualified_archive_or_intraday_gap')
        expected_hours = (closed - opened) // HOUR
        observed_hours = {(stamp - opened) // HOUR for stamp in hits}
        row = {'week_end': friday.isoformat(), 'status': status, 'calendar_open_et': opened.astimezone(ET).isoformat(),
               'calendar_close_et': closed.astimezone(ET).isoformat(), 'archive_dates_missing': absent,
               'published_minute_rows': len(hits), 'nominal_minute_count': len(expected), 'interior_gaps': len(interior),
               'nominal_hours_unobserved': sorted(set(range(expected_hours)) - observed_hours),
               'conflicting_minutes': collision_count, 'nominal_minute_gaps_et': _ranges(missing)}
        if hits:
            row.update({side: _extreme(hits, quotes, side) for side in ('high', 'low')})
        ledger.append(row)
    return ledger, {'archive_count': len(found), 'source_rows': original_count, 'distinct_utc_minutes': len(quotes),
                    'conflicting_minutes': len(conflicts), 'missing_archive_dates': {d.isoformat(): v for d, v in sorted(failed.items())},
                    'status_counts': dict(Counter(row['status'] for row in ledger))}


def _fxopen_hourly(path):
    capture = json.loads(_read(path, MAX_ARCHIVE))
    if (capture.get('schema'), capture.get('provider'), capture.get('symbol'), capture.get('quote_side')) != (
            'harmonexus.wei.fxopen.capture.v1', 'FXOpen Marginal', 'XAGUSD', 'bid'):
        raise ValueError('Unexpected FXOpen cohort identity.')
    seen = set()
    weeks = defaultdict(list)
    for meta in capture['files']:
        if meta.get('resolution') != '60':
            continue
        first, until = (date.fromisoformat(meta[k]) for k in ('request_from_utc_date', 'request_until_utc_date_exclusive'))
        filename = f'fxopen-marginal-xagusd-bid-60-{first:%Y%m%d}-{until:%Y%m%d}.json'
        if meta['file'] != filename or meta['url'] != _history_uri('60', first, until):
            raise ValueError('Unexpected FXOpen archive identity.')
        body = _capture(path.parent, filename, meta)
        verified = verify_history(body, '60', first, until)
        if verified['bars'] != meta['bars'] or len(body) != meta['bytes']:
            raise ValueError('Offline FXOpen archive counts differ from acquisition.')
        payload = json.loads(body, parse_float=Decimal)
        for epoch, high, low in zip(payload['t'], payload['h'], payload['l']):
            if epoch in seen:
                raise ValueError('Duplicate FXOpen hourly bar.')
            seen.add(epoch)
            stamp = datetime.fromtimestamp(epoch, UTC)
            day = stamp.date()
            friday = day + timedelta(days=5 - (day.weekday() + 1) % 7)
            weeks[friday.isoformat()].append((stamp, high, low))
    if not weeks:
        raise ValueError('No FXOpen hourly snapshots were found.')
    return weeks


def _compare(ledger, fxweeks):
    pairs = {'high': [], 'low': []}
    for row in ledger:
        if row['status'] not in (BOUNDARY_ONLY, 'complete_nominal_minute_grid'):
            continue
        if not fxweeks.get(row['week_end']):
            raise ValueError('FXOpen does not cover the full paired horizon.')
        source = sorted(fxweeks[row['week_end']])
        for side, index, choose in (('high', 1, max), ('low', 2, min)):
            extreme = choose(bar[index] for bar in source)
            fx_hits = [bar[0] for bar in source if bar[index] == extreme]
            stamp = datetime.fromisoformat(row[side]['first_et']).astimezone(UTC)
            hour = stamp.replace(minute=0)
            pairs[side].append({'week_end': row['week_end'], 'forexite_first_et': stamp.astimezone(ET).isoformat(),
                                'fxopen_first_et': fx_hits[0].astimezone(ET).isoformat(), 'same_hour': hour in fx_hits,
                                'within_one_hour': any(abs(hour - t) <= HOUR for t in fx_hits),
                                'same_et_day': stamp.astimezone(ET).date() == fx_hits[0].astimezone(ET).date(),
                                'price_delta_abs_usd': str(abs(Decimal(row[side]['price']) - extreme))})
    summary = {side: {'n': len(rows), **{key: sum(r[key] for r in rows)
                                        for key in ('same_hour', 'within_one_hour', 'same_et_day')}}
               for side, rows in pairs.items()}
    return pairs, summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--forexite-manifest', required=True, type=Path)
    parser.add_argument('--fxopen-manifest', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        anchor = ROOT / '.secrets' / 'wei-002'
        paths = [p.resolve() for p in (args.forexite_manifest, args.fxopen_manifest, args.output)]
        if anchor.resolve() != anchor or any(p.suffix != '.json' or not p.is_relative_to(anchor) for p in paths):
            raise ValueError('Use private JSON paths under .secrets/wei-002 only.')
        forexite, fxopen, dest = paths
        if dest.exists() or not dest.parent.is_dir():
            raise ValueError('Use a new output file in an existing private directory.')
        ledger, provenance = _forexite_capture(forexite)
        pairs, agreement = _compare(ledger, _fxopen_hourly(fxopen))
        artifact = {'schema': 'harmonexus.wei.forexite.crosscheck.v1', 'timezone': 'America/New_York',
                    'qualification': 'independent timing corroboration only; no feed substitution',
                    'forexite_manifest_sha256': sha256(_read(forexite, MAX_ARCHIVE)).hexdigest(),
                    'fxopen_manifest_sha256': sha256(_read(fxopen, MAX_ARCHIVE)).hexdigest(),
                    'forexite_provenance': provenance, 'comparison': agreement,
                    'private_comparison_rows': pairs, 'private_week_ledger': ledger}
        with dest.open('x', encoding='utf-8', newline='\n') as stream:
            json.dump(artifact, stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write('\n')
        print(json.dumps({'forexite': provenance, 'comparison': agreement}, sort_keys=True))
    except (BadZipFile, InvalidOperation, OverflowError, KeyError, TypeError, OSError, ValueError):
        print('Offline cross-check stopped: invalid capture provenance, data, or private output.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
