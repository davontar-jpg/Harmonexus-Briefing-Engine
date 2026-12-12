"""Capture independent FXOpen Marginal H1/D1/W1 cohorts, with bounded requests and pinned evidence."""
from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path
import sys
import time
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.fetch_wei_fxopen import (GROUP, MAX_LOOKBACK_DAYS, MIN_REQUEST_INTERVAL_SECONDS, PUBLIC_API, RESOLUTIONS,
                                   SWAGGER, SnapshotError, _check_json, _epoch, _get, _sample, _windows, verify_history)

PRIVATE = Path('.secrets/wei-003/fxopen')
SYMBOLS = {'EURUSD': 'EURUSD', 'GBPUSD': 'GBPUSD', 'GBPJPY': 'GBPJPY', 'EURJPY': 'EURJPY',
           'USDJPY': 'USDJPY', 'USDDKK': 'USDDKK', 'GOLD': 'XAUUSD',
           'EURGBP': 'EURGBP', 'EURCHF': 'EURCHF', 'EURAUD': 'EURAUD', 'USDCAD': 'USDCAD'}
REFERENCE_ONLY = frozenset(('EURGBP', 'EURCHF', 'EURAUD', 'USDCAD'))


def history_uri(symbol: str, resolution: str, first: date, until: date) -> str:
    if symbol not in SYMBOLS.values() or resolution not in RESOLUTIONS or not first < until:
        raise SnapshotError('Invalid source symbol, resolution, or window.')
    return f'{PUBLIC_API}/history?' + urlencode({'from': _epoch(first), 'to': _epoch(until), 'symbolGroupName': GROUP,
                                                   'symbol': symbol, 'resolution': resolution, 'quoteType': 'Bid',
                                                   'volumeType': 'Tick'})


def symbol_uri(symbol: str) -> str:
    if symbol not in SYMBOLS.values():
        raise SnapshotError('Unsupported source symbol.')
    return f'{PUBLIC_API}/symbols?' + urlencode({'symbolGroupName': GROUP, 'symbol': symbol})


def verify_symbol(body: bytes, symbol: str) -> dict:
    result = _check_json(body)
    supported = result.get('supported_resolutions')
    if (result.get('symbol') != symbol or result.get('ticker') != symbol or result.get('timezone') != 'Etc/UTC'
            or not isinstance(supported, list) or not set(RESOLUTIONS).issubset(supported)):
        raise SnapshotError(f'FXOpen did not confirm {symbol} identity, UTC, and native resolutions.')
    description = result.get('description', '')
    return {'symbol': symbol, 'timezone': 'Etc/UTC', 'resolutions': list(RESOLUTIONS),
            'description': description if isinstance(description, str) else ''}


def snapshot(instrument, first, until, *, root=ROOT, get=_get, pause=time.sleep):
    if instrument not in SYMBOLS or not 7 <= (until - first).days <= MAX_LOOKBACK_DAYS:
        raise SnapshotError('Unsupported instrument or interval.')
    symbol = SYMBOLS[instrument]
    private = root.resolve() / PRIVATE
    if private.resolve() != private:
        raise SnapshotError('The private evidence directory cannot redirect.')
    dest = private / symbol.lower()
    if dest.resolve() != dest:
        raise SnapshotError('The symbol evidence directory cannot redirect.')
    dest.mkdir(parents=True, exist_ok=True)
    name = f'fxopen-{symbol.lower()}-symbol.json'
    records = [_sample(dest, name, symbol_uri(symbol), lambda payload: verify_symbol(payload, symbol), get, pause)]
    for resolution, left, right in _windows(first, until):
        name = f'fxopen-{symbol.lower()}-bid-{resolution}-{left:%Y%m%d}-{right:%Y%m%d}.json'
        record = _sample(dest, name, history_uri(symbol, resolution, left, right),
                         lambda body: verify_history(body, resolution, left, right), get, pause)
        records.append({'resolution': resolution, 'request_from_utc_date': left.isoformat(),
                        'request_until_utc_date_exclusive': right.isoformat(), **record})
    manifest = dest / f'fxopen-{symbol.lower()}-bid-capture-{first:%Y%m%d}-{until:%Y%m%d}.json'
    if manifest.resolve() != manifest:
        raise SnapshotError('Manifest redirects are not allowed.')
    packet = {'schema': 'harmonexus.wei.fxopen.universe.capture.v1', 'instrument': instrument,
              'provider': GROUP, 'provider_symbol': symbol, 'quote_side': 'bid',
              'market': 'spot-referenced metal CFD' if instrument == 'GOLD' else 'spot FX',
              'time_basis': 'bar open UTC epoch seconds', 'api_docs': SWAGGER,
              'request_from_utc_date': first.isoformat(), 'request_until_utc_date_exclusive': until.isoformat(),
              'files': records}
    if manifest.exists():
        if _check_json(manifest.read_bytes()) != packet:
            raise SnapshotError('The append-only manifest differs from existing evidence.')
    else:
        with manifest.open('x', encoding='utf-8', newline='\n') as stream:
            json.dump(packet, stream, indent=2, sort_keys=True)
            stream.write('\n')
    return {'instrument': instrument, 'provider_symbol': symbol, 'manifest': manifest.name,
            'bars': {res: sum(row['bars'] for row in records[1:] if row['resolution'] == res)
                     for res in RESOLUTIONS}}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--from', required=True, dest='first', type=date.fromisoformat)
    parser.add_argument('--until', required=True, type=date.fromisoformat)
    parser.add_argument('--instrument', choices=tuple(SYMBOLS), action='append')
    args = parser.parse_args(argv)
    status = 0
    for instrument in args.instrument or SYMBOLS:
        try:
            print(json.dumps(snapshot(instrument, args.first, args.until)), flush=True)
        except SnapshotError as error:
            print(f'{instrument}: {error}', file=sys.stderr, flush=True)
            status = 1
            # Respect explicit provider access/rate failures across the entire batch.
            if any(part in str(error) for part in ('HTTP ', 'unreachable')):
                break
        except (OSError, ValueError, TypeError, KeyError):
            print(f'{instrument}: capture could not be validated.', file=sys.stderr, flush=True)
            status = 1
    return status


if __name__ == '__main__':
    raise SystemExit(main())
