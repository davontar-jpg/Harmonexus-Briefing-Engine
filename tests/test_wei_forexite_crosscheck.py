from datetime import date, datetime, timezone
from decimal import Decimal
from io import BytesIO
from zipfile import ZipFile

import pytest

from tools.check_wei_forexite_crosscheck import BOUNDARY_ONLY, ET, HEADER, _boundary, _capture, _compare, _forexite_rows


def archive(day, *rows):
    output = BytesIO()
    with ZipFile(output, 'w') as zipped:
        zipped.writestr(day.strftime('%d%m%y.txt'), b'\n'.join((HEADER, *rows)))
    return output.getvalue()


@pytest.mark.parametrize(('day', 'local', 'utc', 'hour_et'), [
    (date(2026, 12, 6), b'20261206', '2026-12-06T22:00:00+00:00', 17),
    (date(2026, 6, 7), b'20260607', '2026-06-07T21:00:00+00:00', 17),
    (date(2026, 3, 8), b'20260308', '2026-03-08T22:00:00+00:00', 18),
])
def test_forexite_end_stamps_dst_and_sunday_open(day, local, utc, hour_et):
    source = archive(day, b'XAGUSD,' + local + b',230100,10,12,9,11')
    ((stamp, prices),) = tuple(_forexite_rows(source, day))
    assert stamp == _boundary(day)
    assert stamp.isoformat() == utc and stamp.astimezone(ET).hour == hour_et
    assert prices == (Decimal(10), Decimal(12), Decimal(9), Decimal(11))


def test_next_midnight_end_label_is_allowed_without_accepting_unexpected_day():
    sunday = date(2026, 12, 6)
    source = archive(sunday, b'XAGUSD,20261207,000000,10,12,9,11')
    ((stamp, _),) = tuple(_forexite_rows(source, sunday))
    assert stamp.isoformat() == '2026-12-06T22:59:00+00:00'
    with pytest.raises(ValueError, match='quote date'):
        list(_forexite_rows(archive(sunday, b'XAGUSD,20261207,000100,10,12,9,11'), sunday))


def test_archive_manifest_hash_mismatch_fails_closed(tmp_path):
    (tmp_path / 'seen.zip').write_bytes(b'tampered')
    with pytest.raises(ValueError, match='acquisition hash'):
        _capture(tmp_path, 'seen.zip', {'sha256': 'fake'})


def test_independent_pairs_do_not_fill_gaps_or_confuse_hour_with_day():
    end = '2026-12-11'
    week = {'week_end': end, 'status': BOUNDARY_ONLY, 'high': {'first_et':'2026-12-06T19:08:00-05:00','price':'46.86'},
            'low': {'first_et':'2026-12-10T23:01:00-05:00','price':'42.76'}}
    other = {end:[(datetime(2026, 12, 7, 0, tzinfo=timezone.utc), Decimal('46.88'), Decimal(46)),
                  (datetime(2026, 12, 11, 5, tzinfo=timezone.utc), Decimal(43), Decimal('42.77'))]}
    pairs, counts = _compare([week, dict(week, status='unqualified_archive_or_intraday_gap')], other)
    assert counts['high'] == {'n':1, 'same_hour':1, 'within_one_hour':1, 'same_et_day':1}
    assert counts['low'] == {'n':1, 'same_hour':0, 'within_one_hour':1, 'same_et_day':0}
    assert pairs['high'][0]['price_delta_abs_usd'] == '0.02'
