"""Compare FXOpen index-CFD timing against independently archived Forexite quotes."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from io import BytesIO
import json
from pathlib import Path
import sys
from zipfile import BadZipFile, ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.build_wei_nonfx_cohorts import SCHEMA, _local_private, plan, read
from tools.check_wei_forexite_crosscheck import (
    CATALOG, CET, ET, FOREXITE, HEADER, MAX_ARCHIVE, MAX_MEMBER, _capture, _read,
)

UTC = timezone.utc
DAY = timedelta(days=1)
SYMBOLS = {b'DJIUSD': 'US30', b'SPXUSD': 'SPX500', b'NDQUSD': 'NAS100'}


def minute_rows(body, day):
    with ZipFile(BytesIO(body)) as archive:
        entries = archive.infolist()
        if (len(entries) != 1 or entries[0].filename.lower() != day.strftime('%d%m%y.txt')
                or entries[0].file_size > MAX_MEMBER):
            raise ValueError('Unexpected Forexite daily index archive member.')
        lines = archive.read(entries[0]).splitlines()
    if not lines or lines[0] != HEADER:
        raise ValueError('Unexpected Forexite daily index archive header.')
    date_key, next_key = [d.strftime('%Y%m%d').encode() for d in (day, day + DAY)]
    for row in lines[1:]:
        code = row.split(b',', 1)[0]
        if code not in SYMBOLS:
            continue
        _, stated_date, clock, *raw = row.split(b',')
        if (len(raw) != 4 or len(clock) != 6 or not clock.isdigit() or clock[4:] != b'00'
                or not (stated_date == date_key or stated_date == next_key and clock == b'000000')):
            raise ValueError('Unusable Forexite index minute label.')
        local = datetime.fromisoformat((stated_date + b'T' + clock).decode('ascii'))
        primary, secondary = (local.replace(tzinfo=CET, fold=fold) for fold in (0, 1))
        if primary.utcoffset() != secondary.utcoffset():
            raise ValueError('Ambiguous Forexite archive minute.')
        opened, high, low, closed = (Decimal(raw_value.decode('ascii')) for raw_value in raw)
        if not (all(value.is_finite() and 0 < value < 10_000_000 for value in (opened, high, low, closed))
                and low <= min(opened, closed) <= max(opened, closed) <= high):
            raise ValueError('Invalid Forexite index quote.')
        yield SYMBOLS[code], int(primary.timestamp()) - 60, (high, low)


def forexite(path):
    path = (ROOT / path).resolve()
    if not path.is_relative_to(ROOT / '.secrets' / 'wei-002'):
        raise ValueError('Use the private source-specific WEI-002 captured archive.')
    manifest = json.loads(_read(path, MAX_ARCHIVE))
    first, last = (date.fromisoformat(manifest[key]) for key in ('start', 'end'))
    expected = {(first + n * DAY).isoformat() for n in range((last - first).days + 1)
                if (first + n * DAY).weekday() != 5}
    found, failed = manifest['archives'], manifest['failures']
    if (manifest['source_catalog'] != CATALOG or first.weekday() != 6 or last.weekday() != 4
            or last - first != 362 * DAY or found.keys() | failed.keys() != expected
            or found.keys() & failed.keys()):
        raise ValueError('Source manifest does not account for all intended index quote dates.')
    hours = defaultdict(lambda: defaultdict(dict))
    disagreement = defaultdict(set)
    raw_counts = Counter()
    for iso, meta in sorted(found.items()):
        day = date.fromisoformat(iso)
        name = day.strftime('%d%m%y.zip')
        if meta['date'] != iso or meta['url'] != FOREXITE + day.strftime('%Y/%m/') + name:
            raise ValueError('Unexpected Forexite archive origin.')
        for symbol, instant, quote in minute_rows(_capture(path.parent, name, meta), day):
            bucket = hours[symbol][instant - instant % 3600]
            if instant in bucket and bucket[instant] != quote:
                disagreement[symbol].add(instant)
            bucket[instant] = quote
            raw_counts[symbol] += 1
    for symbol, conflicted in disagreement.items():
        for instant in conflicted:
            del hours[symbol][instant - instant % 3600][instant]
    return hours, raw_counts, len(found)


def overlap(index_payload, captures, raw_forexite):
    if index_payload.get('schema') != SCHEMA:
        raise ValueError('Unexpected index supplement schema.')
    result = {}
    for capture in captures:
        packet, native, digest = read(capture)
        symbol = packet['instrument']
        reference = index_payload['cohorts'][symbol]
        if reference['provenance']['source_capture_sha256'] != digest:
            raise ValueError('Index overlap must use the same captured native source.')
        stats = {'paired': 0, 'hours_minimum_minutes': 55, 'high': {'same_hour': 0, 'same_day': 0},
                 'low': {'same_hour': 0, 'same_day': 0}}
        for iso, evidence in sorted(reference['provenance']['weekly_parity_audit'].items()):
            if not evidence['qualified']:
                continue
            friday = date.fromisoformat(iso)
            schedule = plan(friday)
            grid = [int((part.start + timedelta(hours=step)).timestamp()) for part in schedule.intervals
                    for step in range((part.end - part.start) // timedelta(hours=1))]
            alternate = raw_forexite[symbol]
            if not all(len(alternate.get(bucket, ())) >= 55 for bucket in grid):
                continue
            stats['paired'] += 1
            for side, choose, idx in [('high', max, 0), ('low', min, 1)]:
                column = idx + 1
                first = choose(native['60'][bucket][column] for bucket in grid)
                second = choose(values[idx] for bucket in grid for values in alternate[bucket].values())
                fxopen = {bucket for bucket in grid if native['60'][bucket][column] == first}
                forexite_set = {bucket for bucket in grid if any(row[idx] == second for row in alternate[bucket].values())}
                stats[side]['same_hour'] += bool(fxopen & forexite_set)
                source_days = {datetime.fromtimestamp(b, UTC).astimezone(ET).date() for b in fxopen}
                alternate_days = {datetime.fromtimestamp(b, UTC).astimezone(ET).date() for b in forexite_set}
                stats[side]['same_day'] += bool(source_days & alternate_days)
        result[symbol] = stats
    return result


def main(argv=None):
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('--capture', type=Path, action='append', required=True)
    args.add_argument('--forexite-manifest', type=Path, required=True)
    args.add_argument('--supplement', type=Path, required=True)
    args.add_argument('--out', type=Path, required=True)
    cfg = args.parse_args(argv)
    try:
        hours, counts, archives = forexite(cfg.forexite_manifest)
        supplement = json.loads(_read(_local_private(cfg.supplement), 4 * MAX_ARCHIVE))
        compare = {'proof': 'independent dealer quote context, not a cash-index audit',
                   'alternate_source': CATALOG, 'source_archives': archives, 'source_rows': counts,
                   'results': overlap(supplement, cfg.capture, hours)}
        out = _local_private(cfg.out)
        with out.open('x', encoding='utf-8', newline='\n') as stream:
            json.dump(compare, stream, indent=2, sort_keys=True)
            stream.write('\n')
        print(json.dumps(compare, sort_keys=True))
    except (OSError, KeyError, TypeError, ValueError, BadZipFile, InvalidOperation):
        print('Index cross-check stopped before writing unverified private evidence.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
