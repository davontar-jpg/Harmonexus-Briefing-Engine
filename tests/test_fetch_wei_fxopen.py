from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from tools.fetch_wei_fxopen import (
    PRIVATE,
    SnapshotError,
    _history_uri,
    _windows,
    snapshot,
    verify_history,
)


FIRST = date(2025, 12, 1)
UNTIL = date(2025, 12, 31)
UTC = timezone.utc


def _body(stamp, low=1.0):
    return json.dumps({'s': 'ok', 't': [stamp], 'o': [2.0], 'h': [3.0],
                       'l': [low], 'c': [2.5], 'v': [10]}).encode()


def _public_fixture(requests):
    def retrieve(uri):
        requests.append(uri)
        url = urlsplit(uri)
        assert url.hostname == 'api-hub.fxopen.com'
        query = parse_qs(url.query)
        assert query['symbolGroupName'] == ['FXOpen Marginal']
        assert query['symbol'] == ['XAGUSD']
        if url.path == '/api/symbols':
            return b'{"symbol":"XAGUSD","ticker":"XAGUSD","timezone":"Etc/UTC","supported_resolutions":["60","1D","1W"]}'
        assert url.path == '/api/history'
        assert query['quoteType'] == ['Bid']
        assert query['volumeType'] == ['Tick']
        assert 'login' not in query
        epoch = int(query['from'][0])
        if query['resolution'] == ['1W']:
            weekdays = datetime.fromtimestamp(epoch, UTC).weekday()
            epoch += (6 - weekdays) * 86400
        assert epoch < int(query['to'][0])
        return _body(epoch)

    return retrieve


def test_public_request_uses_explicit_utc_dates_and_bounded_h1_windows():
    windows = list(_windows(FIRST, UNTIL))
    assert windows[:2] == [('1W', FIRST, UNTIL), ('1D', FIRST, UNTIL)]
    assert windows[2:] == [('60', FIRST, FIRST + timedelta(days=21)),
                           ('60', FIRST + timedelta(days=21), UNTIL)]
    query = parse_qs(urlsplit(_history_uri('60', FIRST, UNTIL)).query)
    assert datetime.fromtimestamp(int(query['from'][0]), UTC).isoformat() == '2025-12-01T00:00:00+00:00'
    assert datetime.fromtimestamp(int(query['to'][0]), UTC).isoformat() == '2025-12-31T00:00:00+00:00'


def test_capture(tmp_path):
    requests, pauses = [], []
    report = snapshot(FIRST, UNTIL, root=tmp_path, get=_public_fixture(requests), pause=pauses.append)
    assert report == {'manifest': 'fxopen-marginal-xagusd-bid-capture-20251201-20251231.json',
                      'native_W1': 1, 'native_D1': 1, 'hourly_H1': 2, 'raw_snapshot_count': 5}
    assert len(requests) == 5 and pauses == [1.] * 5
    path = tmp_path / PRIVATE / report['manifest']
    manifest = json.loads(path.read_text())
    assert manifest['scope'].startswith('private research')
    for record in manifest['files']:
        assert hashlib.sha256((path.parent / record['file']).read_bytes()).hexdigest() == record['sha256']
        assert urlsplit(record['url']).hostname == 'api-hub.fxopen.com'
    requests.clear()
    pauses.clear()
    assert snapshot(FIRST, UNTIL, root=tmp_path, get=_public_fixture(requests), pause=pauses.append) == report
    assert requests == pauses == []


def test_no_write_outside_private_scope_or_when_response_is_invalid(tmp_path):
    requests = []
    with pytest.raises(SnapshotError, match='ignored private'):
        snapshot(FIRST, UNTIL, Path('data/live'), root=tmp_path, get=_public_fixture(requests), pause=lambda _: None)
    assert not requests
    with pytest.raises(SnapshotError, match='precise XAGUSD'):
        snapshot(FIRST, UNTIL, root=tmp_path, get=lambda _: b'{"symbol":"SI1!"}', pause=lambda _: None)
    assert not list((tmp_path / PRIVATE).glob('*.json'))


@pytest.mark.parametrize('mutation', ('outside', 'off_grid', 'duplicate', 'invalid_ohlc', 'missing_volume'))
def test_reject_impossible_or_ambiguous_rows(mutation):
    epoch = int(datetime(2025, 12, 1, tzinfo=UTC).timestamp())
    data = json.loads(_body(epoch))
    if mutation == 'outside':
        data['t'] = [epoch - 3600]
    elif mutation == 'off_grid':
        data['t'] = [epoch + 60]
    elif mutation == 'duplicate':
        data = {key: value * 2 if isinstance(value, list) else value for key, value in data.items()}
    elif mutation == 'invalid_ohlc':
        data['l'] = [10]
    else:
        data.pop('v')
    with pytest.raises(SnapshotError):
        verify_history(json.dumps(data).encode(), '60', FIRST, UNTIL)


def test_weekly_bars_are_utc_sunday_open_labels_not_intraday_extremes():
    monday = int(datetime(2025, 12, 1, tzinfo=UTC).timestamp())
    sunday = monday + 6 * 86400
    with pytest.raises(SnapshotError, match='unexpected UTC timestamp'):
        verify_history(_body(monday), '1W', FIRST, UNTIL)
    assert verify_history(_body(sunday), '1W', FIRST, UNTIL)['first_bar_open_utc'] == '2025-12-07T00:00:00+00:00'
