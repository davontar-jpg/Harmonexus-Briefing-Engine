"""Snapshot FXOpen's documented, anonymous Silver history API for offline research.

The downloader does not place orders, access an account, schedule anything, or
certify that the latest candle is closed. See the host's published Swagger:
https://api-hub.fxopen.com/swagger/index.html
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import json
from math import isfinite
from pathlib import Path
import sys
import time as clock
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


ROOT = Path(__file__).resolve().parents[1]
PRIVATE = Path('.secrets/wei-002/fxopen')
PUBLIC_API = 'https://api-hub.fxopen.com/api'
SWAGGER = 'https://api-hub.fxopen.com/swagger/index.html'
SYMBOL = 'XAGUSD'
GROUP = 'FXOpen Marginal'
RESOLUTIONS = ('60', '1D', '1W')
FIELDS = ('t', 'o', 'h', 'l', 'c', 'v')
UTC = timezone.utc
MAX_BYTES = 2_000_000
H1_REQUEST_DAYS = 21  # A single year-sized H1 request is rejected by the API.
MAX_LOOKBACK_DAYS = 400
MIN_REQUEST_INTERVAL_SECONDS = 1.0


class SnapshotError(ValueError):
    """Report a bounded error without printing archive contents or local paths."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, new_url):
        return None  # Do not send a research request to another host.


def _check_json(payload: bytes) -> dict:
    if not isinstance(payload, bytes) or len(payload) > MAX_BYTES:
        raise SnapshotError('Unexpected snapshot response size.')
    try:
        value = json.loads(payload)
    except (ValueError, UnicodeError) as error:
        raise SnapshotError('Snapshot is not valid JSON.') from error
    if not isinstance(value, dict):
        raise SnapshotError('Snapshot must be a JSON object.')
    return value


def _epoch(day: date) -> int:
    return int(datetime.combine(day, time.min, UTC).timestamp())


def _stamp(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, UTC).isoformat()


def _history_uri(resolution: str, first: date, until: date) -> str:
    if resolution not in RESOLUTIONS or not first < until:
        raise SnapshotError('Invalid half-open provider request.')
    return f'{PUBLIC_API}/history?' + urlencode({
        'from': _epoch(first), 'to': _epoch(until), 'symbolGroupName': GROUP,
        'symbol': SYMBOL, 'resolution': resolution, 'quoteType': 'Bid', 'volumeType': 'Tick',
    })


def _windows(first: date, until: date):
    # Native coarse candles must be fetched, not generated from the H1 snippets.
    yield '1W', first, until
    yield '1D', first, until
    cursor = first
    while cursor < until:
        end = min(cursor + timedelta(days=H1_REQUEST_DAYS), until)
        yield '60', cursor, end
        cursor = end


def _finite_number(value) -> bool:
    return type(value) in (int, float) and isfinite(value)


def verify_history(payload: bytes, resolution: str, first: date, until: date) -> dict:
    result = _check_json(payload)
    if result.get('s') != 'ok' or any(not isinstance(result.get(name), list) for name in FIELDS):
        raise SnapshotError(f'FXOpen {resolution} did not return a successful OHLCV history payload.')
    times = result['t']
    step = 3600 if resolution == '60' else 86400
    if not times or {len(result[name]) for name in FIELDS} != {len(times)}:
        raise SnapshotError(f'FXOpen {resolution} arrays have different lengths or no data.')
    previous = None
    for row in zip(*(result[name] for name in FIELDS)):
        stamp, opened, high, low, closed, ticks = row
        if (type(stamp) is not int or not _epoch(first) <= stamp < _epoch(until)
            or (previous is not None and stamp <= previous) or stamp % step
            or (resolution == '1W' and datetime.fromtimestamp(stamp, UTC).weekday() != 6)):
            raise SnapshotError(f'FXOpen {resolution} contains a duplicate, unaligned, or unexpected UTC timestamp.')
        if (not all(_finite_number(value) for value in (opened, high, low, closed, ticks))
            or not 0 < low <= min(opened, closed) <= max(opened, closed) <= high < 1e9 or ticks < 0):
            raise SnapshotError(f'FXOpen {resolution} contains invalid OHLC or tick volume.')
        previous = stamp
    return {'bars': len(times), 'first_bar_open_utc': _stamp(times[0]), 'last_bar_open_utc': _stamp(times[-1])}


def verify_symbol(payload: bytes) -> dict:
    result = _check_json(payload)
    values = result.get('supported_resolutions')
    if (result.get('symbol') != SYMBOL or result.get('ticker') != SYMBOL or result.get('timezone') != 'Etc/UTC'
        or not isinstance(values, list) or not set(RESOLUTIONS).issubset(values)):
        raise SnapshotError('FXOpen did not confirm the precise XAGUSD symbol, UTC timestamps and native resolutions.')
    return {'symbol': result['symbol'], 'timezone': result['timezone'], 'resolutions': list(RESOLUTIONS)}


def _destination(root: Path, output: Path) -> Path:
    root = root.resolve()
    anchor = root / PRIVATE
    if anchor.resolve() != anchor:
        raise SnapshotError('The private snapshot directory cannot be a redirect.')
    target = (root / output).resolve()
    if not target.is_relative_to(anchor):
        raise SnapshotError('Snapshots must remain under the ignored private FXOpen directory.')
    return target


def _get(uri: str) -> bytes:
    request = Request(uri, headers={'Accept': 'application/json', 'User-Agent': 'Harmonexus-WEI-Research/1.0'})
    try:
        with build_opener(_NoRedirect()).open(request, timeout=30) as response:
            body = response.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise SnapshotError('FXOpen response exceeds the approved snapshot size.')
            return body
    except HTTPError as error:
        # No retries, identity changes, endpoint switches, or bypass for access/range limits.
        raise SnapshotError(f'Official FXOpen request stopped at HTTP {error.code}.') from error
    except (OSError, URLError) as error:
        raise SnapshotError('Official FXOpen service was unreachable.') from error


def _sample(dest: Path, name: str, uri: str, validate, get, pause) -> dict:
    path = dest / name
    if path.resolve() != path or path.is_symlink():
        raise SnapshotError('Raw snapshot redirects are not allowed.')
    if path.exists():
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            raise SnapshotError('Original snapshot is not a bounded regular file.')
        data = path.read_bytes()
        details = validate(data)
    else:
        data = get(uri)
        details = validate(data)
        with path.open('xb') as stream:
            stream.write(data)
        pause(MIN_REQUEST_INTERVAL_SECONDS)
    return {'file': name, 'url': uri, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest(), **details}


def snapshot(
    first: date, until: date, output: Path = PRIVATE, *, root: Path = ROOT, get=_get, pause=clock.sleep,
) -> dict:
    if not 7 <= (until - first).days <= MAX_LOOKBACK_DAYS:
        raise SnapshotError('Use a UTC date window between 7 and 400 elapsed calendar days.')
    dest = _destination(root, output)
    dest.mkdir(parents=True, exist_ok=True)
    symbol_uri = f'{PUBLIC_API}/symbols?' + urlencode({'symbolGroupName': GROUP, 'symbol': SYMBOL})
    files = [_sample(dest, 'fxopen-marginal-xagusd-symbol.json', symbol_uri, verify_symbol, get, pause)]
    for resolution, left, right in _windows(first, until):
        name = f'fxopen-marginal-xagusd-bid-{resolution}-{left:%Y%m%d}-{right:%Y%m%d}.json'
        record = _sample(dest, name, _history_uri(resolution, left, right),
                         lambda payload: verify_history(payload, resolution, left, right), get, pause)
        files.append({'resolution': resolution, 'request_from_utc_date': left.isoformat(),
                      'request_until_utc_date_exclusive': right.isoformat(), **record})
    ident = f'fxopen-marginal-xagusd-bid-capture-{first:%Y%m%d}-{until:%Y%m%d}.json'
    manifest = dest / ident
    if manifest.resolve() != manifest or manifest.is_symlink():
        raise SnapshotError('Manifest redirects are not allowed.')
    result = {'schema': 'harmonexus.wei.fxopen.capture.v1', 'scope': 'private research; no redistribution implied',
              'provider': GROUP, 'market': 'broker bid quote referencing spot Silver', 'symbol': SYMBOL,
              'quote_side': 'bid', 'currency': 'USD per troy ounce', 'time_basis': 'bar open UTC epoch seconds',
              'resolution_hours': ['60', '1D', '1W'], 'api_docs': SWAGGER,
              'forming_bar_note': 'A returned raw candle is not certification that its price interval has settled.',
              'request_from_utc_date': first.isoformat(), 'request_until_utc_date_exclusive': until.isoformat(),
              'files': files}
    if manifest.exists():
        if manifest.stat().st_size > MAX_BYTES or _check_json(manifest.read_bytes()) != result:
            raise SnapshotError('Previously recorded capture manifest differs; retain both and inspect before retrying.')
    else:
        with manifest.open('x', encoding='utf-8', newline='\n') as stream:
            json.dump(result, stream, indent=2, sort_keys=True)
            stream.write('\n')
    return {'manifest': ident, 'native_W1': files[1]['bars'], 'native_D1': files[2]['bars'],
            'hourly_H1': sum(file['bars'] for file in files[3:]), 'raw_snapshot_count': len(files)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--from', required=True, dest='first', type=date.fromisoformat, help='Inclusive UTC date.')
    parser.add_argument('--until', required=True, type=date.fromisoformat, help='Exclusive UTC date.')
    parser.add_argument('--output', type=Path, default=PRIVATE, help='Private ignored snapshot directory.')
    args = parser.parse_args(argv)
    try:
        print(json.dumps(snapshot(args.first, args.until, args.output), sort_keys=True))
    except SnapshotError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (OverflowError, OSError, TypeError, ValueError):
        print('FXOpen capture blocked: a date, snapshot, or private output could not be validated.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
