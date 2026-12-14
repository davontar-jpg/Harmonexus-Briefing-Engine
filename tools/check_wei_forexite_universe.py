"""Offline independent FXOpen/Forexite timing cross-check; never mix their price series."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
from zipfile import BadZipFile, ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.build_wei_fxopen_universe import _reconcile_one, capture_arrays, fx_week_plan
from tools.check_wei_forexite_crosscheck import (CATALOG, CET, DAY, ET, FOREXITE, HEADER, HOUR, MAX_ARCHIVE,
                                               MAX_MEMBER, MINUTE, UTC, WEEK, _boundary, _capture, _read)
from tools.fetch_wei_fxopen_universe import PRIVATE, SYMBOLS


def _archive_quotes(body, day, symbols):
    """Read all requested instruments once; preserve provider-local minute END labels."""
    with ZipFile(BytesIO(body)) as archive:
        entries = archive.infolist()
        if len(entries) != 1 or entries[0].filename.lower() != day.strftime('%d%m%y.txt') or entries[0].file_size > MAX_MEMBER:
            raise ValueError('Unexpected Forexite member.')
        lines = archive.read(entries[0]).splitlines()
    if not lines or lines[0] != HEADER:
        raise ValueError('Unexpected Forexite header.')
    before = day.strftime('%Y%m%d').encode()
    after = (day + DAY).strftime('%Y%m%d').encode()
    clocks = {}
    for line in lines[1:]:
        ticker, _, values = line.partition(b',')
        if ticker not in symbols:
            continue
        stamp_day, stamp_time, *prices = values.split(b',')
        label = stamp_day, stamp_time
        if label not in clocks:
            if (len(stamp_time) != 6 or not stamp_time.isdigit() or stamp_time[4:] != b'00'
                    or stamp_day != before and (stamp_day != after or stamp_time != b'000000')):
                raise ValueError('Invalid Forexite minute label.')
            civil = datetime.fromisoformat((stamp_day + b'T' + stamp_time).decode('ascii'))
            first, second = (civil.replace(tzinfo=CET, fold=fold) for fold in (0, 1))
            if first.utcoffset() != second.utcoffset():
                raise ValueError('Forexite minute label was ambiguous.')
            clocks[label] = first.astimezone(UTC) - MINUTE
        o, h, low, c = (Decimal(raw.decode('ascii')) for raw in prices)
        if not all(x.is_finite() and 0 < x < 10_000 for x in (o, h, low, c)) or not low <= min(o, c) <= max(o, c) <= h:
            raise ValueError('Invalid Forexite quote.')
        yield symbols[ticker], clocks[label], (o, h, low, c)


def _week_pair(fxopen, quotes, collisions, sunday, friday):
    opened, closed = _boundary(sunday), _boundary(friday)
    expected = {opened + MINUTE * k for k in range((closed - opened) // MINUTE)}
    missing = expected - quotes.keys()
    if missing - {closed - MINUTE} or collisions & expected:
        return None
    output = {"forexite_boundary_only_weeks": int(bool(missing)), "compared_weeks": 1}
    for side, ix, cmp in (('high', 1, max), ('low', 2, min)):
        forexite_price = cmp(quotes[key][ix] for key in expected if key in quotes)
        fxopen_price = cmp(ohlc[ix] for ohlc in fxopen.values())
        archive_first = min(key for key in expected if key in quotes and quotes[key][ix] == forexite_price)
        fxopen_first = datetime.fromtimestamp(min(key for key in fxopen if fxopen[key][ix] == fxopen_price), UTC)
        archive_hour = archive_first.replace(minute=0)
        output[f'{side}_same_day'] = int(archive_first.astimezone(ET).date() == fxopen_first.astimezone(ET).date())
        output[f'{side}_same_hour'] = int(archive_hour == fxopen_first)
        output[f'{side}_within_hour'] = int(abs(archive_hour - fxopen_first) <= HOUR)
    return output


def compare(manifest_path, instruments):
    raw = _read(manifest_path, MAX_ARCHIVE)
    manifest = json.loads(raw)
    first, last = (date.fromisoformat(manifest[k]) for k in ('start', 'end'))
    if (manifest['source_catalog'] != CATALOG or first.weekday() != 6 or last.weekday() != 4
            or last - first != 51 * WEEK + 5 * DAY):
        raise ValueError('Expected a pinned 52-week Forexite provenance manifest.')
    days = {first + n * DAY for n in range((last - first).days + 1) if (first + n * DAY).weekday() != 5}
    archives = {date.fromisoformat(k): v for k, v in manifest['archives'].items()}
    unavailable = {date.fromisoformat(k) for k in manifest['failures']}
    if archives.keys() | unavailable != days or archives.keys() & unavailable:
        raise ValueError('Forexite source days do not reconcile.')
    fxopen, results = {}, {}
    for instrument in instruments:
        provider = SYMBOLS[instrument].lower()
        folder = ROOT / PRIVATE / provider
        recent = list(folder.glob(f'fxopen-{provider}-bid-capture-{first:%Y%m%d}-*.json'))
        if len(recent) != 1:
            raise ValueError('Exactly one contemporary pinned native capture is required.')
        fxopen[instrument], _, _ = capture_arrays(recent[0], instrument)
        results[instrument] = Counter()
    symbols = {SYMBOLS[key].encode(): key for key in instruments}
    for i in range(52):
        sunday = first + i * WEEK
        friday = sunday + 5 * DAY
        week_days = [sunday + n * DAY for n in range(6)]
        if unavailable.intersection(week_days):
            continue
        quotes = {symbol: {} for symbol in instruments}
        conflicts = {symbol: set() for symbol in instruments}
        for day in week_days:
            meta = archives[day]
            if meta['date'] != day.isoformat() or meta['url'] != FOREXITE + day.strftime('%Y/%m/%d%m%y.zip'):
                raise ValueError('Unexpected Forexite download provenance.')
            body = _capture(manifest_path.parent, day.strftime('%d%m%y.zip'), meta)
            if len(body) != meta['archive_bytes']:
                raise ValueError('Forexite archive size changed.')
            for symbol, stamp, prices in _archive_quotes(body, day, symbols):
                if stamp in quotes[symbol] and prices != quotes[symbol][stamp]:
                    conflicts[symbol].add(stamp)
                quotes[symbol][stamp] = prices
        for symbol in instruments:
            try:
                verified, _ = _reconcile_one(fx_week_plan(symbol, friday), fxopen[symbol], symbol)
            except ValueError:
                continue
            if pair := _week_pair(verified, quotes[symbol], conflicts[symbol], sunday, friday):
                results[symbol].update(pair)
    return {'schema': 'harmonexus.wei.forexite.universe.crosscheck.v1', 'timezone': 'America/New_York',
            'from_week_end': (first + 5 * DAY).isoformat(), 'through_week_end': last.isoformat(),
            'comparison': {symbol: dict(values) for symbol, values in results.items()},
            'forexite_manifest_sha256': sha256(raw).hexdigest(), 'forexite_source': CATALOG,
            'qualification': 'Independent quote timing only; missing terminal minute explicitly counted; no source substitution, calibration or predictive qualification.'}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--forexite-manifest', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--instrument', choices=tuple(SYMBOLS), action='append')
    args = parser.parse_args(argv)
    try:
        private = ROOT / '.secrets'
        source, output = args.forexite_manifest.resolve(), args.output.resolve()
        if (private.resolve() != private or not source.is_relative_to(private / 'wei-002')
                or not output.is_relative_to(private / 'wei-003') or source.suffix != '.json' or output.suffix != '.json'):
            raise ValueError('Use private evidence and report paths.')
        if output.exists():
            raise ValueError('Previous independent evidence cannot be overwritten.')
        packet = compare(source, args.instrument or tuple(SYMBOLS))
        with output.open('x', encoding='utf-8', newline='\n') as stream:
            stream.write(json.dumps(packet, indent=2, allow_nan=False) + '\n')
        print(json.dumps(packet['comparison']))
    except (ValueError, OSError, KeyError, TypeError, OverflowError, InvalidOperation, BadZipFile):
        print('Offline comparison stopped: private capture provenance or source data not valid.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
