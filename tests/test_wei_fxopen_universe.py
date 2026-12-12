from collections import defaultdict
from datetime import date, timedelta
from io import BytesIO
import json
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

import pytest

from hbe_v6.weekly_extremes import EASTERN
from tools.build_wei_fxopen_universe import _reconcile_one, capture_arrays, fx_week_plan
from tools.check_wei_forexite_crosscheck import HEADER, MINUTE, UTC, _boundary
from tools.check_wei_forexite_universe import _archive_quotes, _week_pair
from tools.fetch_wei_fxopen_universe import REFERENCE_ONLY, SYMBOLS, history_uri, verify_symbol


HOUR = timedelta(hours=1)


def _hours(plan):
    return [int((part.start + HOUR * step).timestamp())
            for part in plan.intervals for step in range((part.end - part.start) // HOUR)]


def _prices(keys, *, extra=None):
    hourly = {key: (5000.0, 5100.0, 4900.0, 5000.0) for key in keys}
    hourly.update(extra or {})
    daily_raw = defaultdict(list)
    for key, bar in sorted(hourly.items()):
        daily_raw[key - key % 86400].append(bar)

    def fold(values):
        return values[0][0], max(b[1] for b in values), min(b[2] for b in values), values[-1][3]

    daily = {key: fold(bars) for key, bars in daily_raw.items()}
    first = min(daily)
    return {'60': hourly, '1D': daily, '1W': {first: fold(list(daily.values()))}}


def test_fxopen_exact_instrument_aliases_and_bid_identity():
    assert set(SYMBOLS) - REFERENCE_ONLY == {'EURUSD', 'GBPUSD', 'GBPJPY', 'EURJPY', 'USDJPY', 'USDDKK', 'GOLD'}
    assert REFERENCE_ONLY == {'EURGBP', 'EURCHF', 'EURAUD', 'USDCAD'}
    payload = {'symbol': 'XAUUSD', 'ticker': 'XAUUSD', 'timezone': 'Etc/UTC',
               'supported_resolutions': ['60', '1D', '1W']}
    body = json.dumps(payload).encode()
    assert verify_symbol(body, SYMBOLS['GOLD'])['symbol'] == 'XAUUSD'
    with pytest.raises(ValueError, match='identity'):
        verify_symbol(body, 'EURUSD')
    query = parse_qs(urlsplit(history_uri(SYMBOLS['GOLD'], '60', date(2026, 1, 1), date(2026, 1, 8))).query)
    assert query['symbol'] == ['XAUUSD'] and query['quoteType'] == ['Bid']


def test_fxopen_calendar_changes_with_dst_and_keeps_documented_fx_holidays():
    earlier = fx_week_plan('EURUSD', date(2026, 3, 6))
    later = fx_week_plan('EURUSD', date(2026, 3, 13))
    for plan in (earlier, later):
        assert len(_hours(plan)) == 120 and plan.intervals[0].start.astimezone(EASTERN).hour == 17
    assert [plan.intervals[0].start.hour for plan in (earlier, later)] == [22, 21]
    assert len(_hours(fx_week_plan('GOLD', date(2026, 3, 13)))) == 115
    for day in (date(2025, 12, 26), date(2026, 1, 2), date(2024, 12, 27), date(2025, 1, 3)):
        plan = fx_week_plan('GBPJPY', day)
        assert 'holiday-period' in plan.calendar_source
        assert plan.status == 'shortened' and len(_hours(plan)) == 96


def test_native_d1_w1_agree_independently_and_ordinary_missing_bar_stops_week():
    plan = fx_week_plan('GBPUSD', date(2026, 7, 17))
    source = _prices(_hours(plan))
    raw, evidence = _reconcile_one(plan, source, 'GBPUSD')
    assert len(raw) == evidence['h1_bars'] == 120
    assert evidence['native_d1_bars'] == 6 and evidence['exact_h1_d1_w1_ohlc_match']
    earlier = next(iter(source['1D']))
    original_daily = source['1D'][earlier]
    source['1D'][earlier] = (5000.0, 5101.0, 4900.0, 5000.0)
    with pytest.raises(ValueError, match='OHLC disagree'):
        _reconcile_one(plan, source, 'GBPUSD')
    source['1D'][earlier] = original_daily
    source['60'].pop(next(iter(source['60'])))
    with pytest.raises(ValueError, match='1 absent'):
        _reconcile_one(plan, source, 'GBPUSD')


def test_gold_off_session_rows_require_native_parity_and_never_mask_tie():
    plan = fx_week_plan('GOLD', date(2026, 2, 20))
    last_regular_hour = max(h for h in _hours(plan) if h < _hours(plan)[21])
    off_session = int((plan.scheduled_close - timedelta(days=4, hours=2)).timestamp())
    assert last_regular_hour < off_session and off_session not in _hours(plan)
    source = _prices(_hours(plan), extra={off_session: (5000.0, 5050.0, 4950.0, 5000.0)})
    admitted, parity = _reconcile_one(plan, source, 'GOLD')
    assert off_session not in admitted
    assert parity['native_quote_h1_bars'] == len(admitted) + 1
    assert parity['excluded_non_extremal_after_hours_bars'] == 1
    source = _prices(_hours(plan), extra={off_session: (5000.0, 5100.0, 4950.0, 5000.0)})
    with pytest.raises(ValueError, match='extreme or tie'):
        _reconcile_one(plan, source, 'GOLD')


def test_older_gold_only_holiday_hours_do_not_change_fx_market_calendar():
    plan = fx_week_plan('GOLD', date(2025, 11, 28))
    assert len(_hours(plan)) == 109 and plan.status == 'shortened'
    assert '2025-thanksgiving' in plan.calendar_source
    fx = fx_week_plan('EURUSD', plan.week_end)
    assert len(_hours(fx)) == 120 and fx.status == 'regular'


def test_capture_reader_rejects_mismatched_manifest_without_path_disclosure(tmp_path_factory):
    manifest = tmp_path_factory.mktemp('w3') / 'manifest.json'
    manifest.write_text(json.dumps({'instrument': 'XAUUSD', 'provider_symbol': 'EURUSD'}), encoding='utf-8')
    with pytest.raises(ValueError, match='identity') as caught:
        capture_arrays(manifest, 'GOLD')
    assert str(manifest) not in str(caught.value)


def test_forexite_reads_independent_family_in_one_archive_with_eastern_time():
    buffer = BytesIO()
    day = date(2026, 12, 3)
    with ZipFile(buffer, 'w') as archive:
        archive.writestr('031226.txt', HEADER + b'\nEURUSD,20261203,190100,1.1,1.2,1.1,1.2\n'
                         b'XAUUSD,20261203,190100,5900,6000,5900,6000\n'
                         b'XAGUSD,20261203,190100,65,66,64,65\n')
    rows = list(_archive_quotes(buffer.getvalue(), day, {b'EURUSD': 'EURUSD', b'XAUUSD': 'GOLD'}))
    assert [row[0] for row in rows] == ['EURUSD', 'GOLD']
    assert all(row[1].astimezone(EASTERN).strftime('%H:%M') == '13:00' for row in rows)


def test_forexite_pair_tolerates_only_explicitly_counted_terminal_minute():
    sunday, friday = date(2026, 12, 6), date(2026, 12, 11)
    opened, closed = _boundary(sunday), _boundary(friday)
    slots = [opened + MINUTE * i for i in range((closed - opened) // MINUTE)]
    hourly = {int(opened.astimezone(UTC).timestamp()): (5, 6, 4, 5)}
    data = {slot: (5, 6, 4, 5) for slot in slots[:-1]}
    result = _week_pair(hourly, data, set(), sunday, friday)
    assert result['forexite_boundary_only_weeks'] == 1
    assert result['high_same_hour'] == result['low_same_hour'] == 1
    assert _week_pair(hourly, data, {slots[4]}, sunday, friday) is None
    data.pop(slots[4])
    assert _week_pair(hourly, data, set(), sunday, friday) is None
