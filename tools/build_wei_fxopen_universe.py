"""Reconcile private FXOpen captures and publish a price-free weekly timing evidence packet."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hbe_v6.wei_calendar import Interval, WeekPlan
from hbe_v6.wei_fxopen import CONTRACT, last_closed_friday, plan_for_friday, reconcile
from hbe_v6.wei_silver_intelligence import DAYS, Week, _clock, _describe, _next_windows, _pool, _stamp, _validation
from hbe_v6.weekly_extremes import Bar, EASTERN, Series, build_study
from tools.fetch_wei_fxopen import GROUP, RESOLUTIONS, SWAGGER, verify_history
from tools.fetch_wei_fxopen_universe import PRIVATE, REFERENCE_ONLY, SYMBOLS, history_uri, symbol_uri, verify_symbol


UTC = timezone.utc
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
WEEK = timedelta(days=7)
SCHEMA = 'harmonexus.wei.fxopen.universe.v1'
WINDOWS = (13, 26, 52)
NOTICE = 'https://fxopen.com/en/news/trading-hours-schedule-for-the-christmas-and-new-year-holiday-period-2025-2026/'
OLDER_NOTICE = 'https://fxopen.com/en-ae/news/trading-hours-schedule-for-the-2024-2025-winter-holiday-period/'
FX_HOURS = 'https://fxopen.com/blog/en/how-to-trade-different-trading-sessions/amp/'
UTC_DOC = 'https://fxopen.com/en/news/setting-fxopen-servers-to-winter-time-2026/'

# Explicit first absent H1 bucket (Eastern civil time) from dated XAUUSD
# bulletins. A partially quoted closing hour is retained; None is a full day.
_XAU_OLDER_HOLIDAYS = {
    date(2024, 12, 24): (14, OLDER_NOTICE),
    date(2024, 12, 25): (None, OLDER_NOTICE),
    date(2025, 1, 1): (None, OLDER_NOTICE),
    date(2025, 1, 20): (15, 'https://fxopen.com/en-gb/news/trading-hours-schedule-for-january-2025/'),
    date(2025, 2, 17): (15, 'https://fxopen.com/en-ae/news/trading-hours-schedule-for-the-us-presidents-day-2025/'),
    date(2025, 4, 18): (None, 'https://fxopen.com/en-ae/news/easter-2025-changes-to-trading-hours/'),
    date(2025, 5, 26): (15, 'https://fxopen.com/en/news/trading-hours-schedule-for-spring-bank-holiday-uk-and-memorial-day-us/'),
    date(2025, 6, 19): (15, 'https://fxopen.com/en-cy/news/trading-hours-schedule-for-the-us-juneteenth-holiday/'),
    date(2025, 7, 4): (13, 'https://fxopen.com/en/news/trading-hours-schedule-for-the-independence-day-holiday-us/'),
    date(2025, 9, 1): (15, 'https://fxopen.com/en-cy/news/trading-hours-schedule-for-the-us-labour-day-2025/'),
    date(2025, 11, 27): (14, 'https://fxopen.com/en/news/trading-hours-schedule-for-2025-thanksgiving-holiday/'),
    date(2025, 11, 28): (14, 'https://fxopen.com/en/news/trading-hours-schedule-for-2025-thanksgiving-holiday/'),
}

# These XAUUSD quote buckets are outside the dated provider schedule. They are
# included in native D1/W1 aggregation, not in timing observations, and can be
# excluded only after native parity and proof that none was a high/low or tie.
_XAU_OFF_SESSION = {
    date(2025, 5, 30): ((date(2025, 5, 26), 15, date(2025, 5, 26)),),
    date(2025, 7, 4): ((date(2025, 7, 4), 13, date(2025, 7, 4)),),
    date(2026, 2, 20): ((date(2026, 2, 16), 15, date(2026, 2, 16)),),
    date(2026, 4, 3): ((date(2026, 4, 2), 18, date(2026, 4, 3)),
                       (date(2026, 4, 2), 22, date(2026, 4, 3))),
    date(2026, 5, 29): ((date(2026, 5, 25), 14, date(2026, 5, 25)),),
}
_FX_PREOPEN = date(2025, 6, 13)


def _known_fx_closures(day):
    if day in (date(2025, 12, 25), date(2026, 1, 1)):
        return NOTICE
    if day in (date(2024, 12, 25), date(2025, 1, 1)):
        return OLDER_NOTICE
    return None


def _local(day, hour):
    return datetime.combine(day, time(hour), EASTERN).astimezone(UTC)


def fx_week_plan(instrument, friday):
    if instrument not in SYMBOLS or friday.weekday() != 4:
        raise ValueError('Expected a supported FXOpen instrument and Eastern Friday identity.')
    if instrument == 'GOLD':
        # Broker holiday bulletins cover both metals. XAUUSD must still prove
        # its own quote grid and native OHLC; Silver data is never read.
        rules = plan_for_friday(friday)
        source = rules.calendar_source.replace('XAGUSD', 'XAUUSD')
        intervals, status = rules.intervals, rules.status
        if historical := [i for i in intervals if i.trading_date in _XAU_OLDER_HOLIDAYS]:
            status = 'shortened'
            source += '; ' + '; '.join(f'{i.trading_date}: dated XAUUSD schedule ({_XAU_OLDER_HOLIDAYS[i.trading_date][1]})'
                                       for i in historical)
            adjusted = []
            for i in intervals:
                if i.trading_date not in _XAU_OLDER_HOLIDAYS:
                    adjusted.append(i)
                elif (cutoff := _XAU_OLDER_HOLIDAYS[i.trading_date][0]) is not None:
                    adjusted.append(Interval(i.start, _local(i.trading_date, cutoff), i.trading_date))
            intervals = tuple(adjusted)
        if friday in _XAU_OFF_SESSION:
            source += '; reviewed XAUUSD off-session native quotes excluded from timing only after native OHLC and no-extreme proof'
        if friday == date(2026, 5, 29):
            # The bullion notice closes at 20:30 UTC+3 / 13:30 ET; retain the
            # quoted 13 ET bucket, not after-hours quotes from 14 ET onwards.
            intervals = tuple(Interval(i.start, _local(i.trading_date, 14), i.trading_date)
                              if i.trading_date == date(2026, 5, 25) else i for i in intervals)
        return replace(rules, intervals=intervals, status=status, calendar_source=source)
    parts, closures = [], []
    for distance in range(4, -1, -1):
        day = friday - distance * DAY
        if bulletin := _known_fx_closures(day):
            closures.append(f'{day.isoformat()}: FX trading closed ({bulletin})')
        else:
            parts.append(Interval(_local(day - DAY, 17), _local(day, 17), day))
    detail = f'FXOpen Spot FX 24-hour grid, Sunday 17:00 ET reopen, Friday 17:00 ET close; {FX_HOURS}; {CONTRACT}'
    if closures:
        detail += '; ' + '; '.join(closures)
    if friday == _FX_PREOPEN and instrument in ('GBPJPY', 'USDDKK'):
        detail += '; reviewed Sunday 16 ET pre-open bid excluded from timing only after native OHLC and no-extreme proof'
    return WeekPlan(friday, tuple(parts), 'shortened' if closures else 'regular', detail, _local(friday, 17))


def capture_arrays(capture, instrument):
    """Recheck each exact source request, payload length, and hash before reading prices."""
    if not capture.is_file() or capture.is_symlink() or capture.stat().st_size > 1_000_000:
        raise ValueError('Invalid capture manifest.')
    raw = capture.read_bytes()
    manifest = json.loads(raw)
    symbol = SYMBOLS[instrument]
    if (manifest.get('schema') != 'harmonexus.wei.fxopen.universe.capture.v1'
            or manifest.get('instrument') != instrument or manifest.get('provider_symbol') != symbol
            or manifest.get('provider') != GROUP or manifest.get('quote_side') != 'bid'
            or manifest.get('api_docs') != SWAGGER or not isinstance(manifest.get('files'), list)
            or len(manifest['files']) > 25):
        raise ValueError('FXOpen immutable capture identity did not match the requested instrument.')
    results = {resolution: {} for resolution in RESOLUTIONS}
    metadata = None
    used = set()
    for record in manifest['files']:
        name = record['file']
        if name in used or name != Path(name).name or not name.startswith(f'fxopen-{symbol.lower()}-'):
            raise ValueError('Unexpected or duplicated capture file name.')
        used.add(name)
        source = capture.parent / name
        if not source.is_file() or source.is_symlink() or source.stat().st_size > 2_000_000:
            raise ValueError('Capture document is missing or too large.')
        content = source.read_bytes()
        if len(content) != record['bytes'] or hashlib.sha256(content).hexdigest() != record['sha256']:
            raise ValueError('Capture payload no longer matches its pinned evidence.')
        resolution = record.get('resolution')
        if resolution is None:
            if metadata is not None or record['url'] != symbol_uri(symbol):
                raise ValueError('A single native symbol identity is required.')
            metadata = verify_symbol(content, symbol)
        else:
            first, until = (date.fromisoformat(record[key]) for key in
                            ('request_from_utc_date', 'request_until_utc_date_exclusive'))
            if record['url'] != history_uri(symbol, resolution, first, until):
                raise ValueError('Symbol, resolution, or price side differs from the official request.')
            check = verify_history(content, resolution, first, until)
            if check['bars'] != record['bars']:
                raise ValueError('Stored row count did not reconcile.')
            bars = json.loads(content)
            for stamp, o, h, low, c in zip(*(bars[axis] for axis in ('t', 'o', 'h', 'l', 'c')), strict=True):
                if stamp in results[resolution]:
                    raise ValueError('Native source captures overlap.')
                results[resolution][stamp] = (o, h, low, c)
    if metadata is None or not all(results.values()):
        raise ValueError('Expected all three independently fetched FXOpen resolutions.')
    return results, metadata, hashlib.sha256(raw).hexdigest()


def _reconcile_one(plan, arrays, instrument):
    off_session = _XAU_OFF_SESSION.get(plan.week_end, ()) if instrument == 'GOLD' else ()
    if plan.week_end == _FX_PREOPEN and instrument in ('GBPJPY', 'USDDKK'):
        off_session = ((date(2025, 6, 8), 16, date(2025, 6, 9)),)
    observed_extras = [Interval(_local(day, hour), _local(day, hour) + HOUR, trading_date)
                       for day, hour, trading_date in off_session
                       if int(_local(day, hour).timestamp()) in arrays['60']]
    native_plan = replace(plan, intervals=tuple(sorted((*plan.intervals, *observed_extras), key=lambda i: i.start)))
    selected, parity = reconcile(arrays['60'], arrays['1D'], arrays['1W'], native_plan)
    if observed_extras:
        high = max(quote[1] for quote in selected.values())
        low = min(quote[2] for quote in selected.values())
        for interval in observed_extras:
            extra = selected.pop(int(interval.start.timestamp()))
            if extra[1] >= high or extra[2] <= low:
                raise ValueError(f'{plan.week_end}: off-session {SYMBOLS[instrument]} observation was an extreme or tie; timing withheld.')
        parity.update(native_quote_h1_bars=parity['h1_bars'], h1_bars=len(selected),
                      excluded_non_extremal_after_hours_bars=len(observed_extras))
    return selected, parity


def _verified(calendar, arrays, instrument):
    """Admit only exact H1-grid plus independently fetched D1 and W1 parity."""
    observed, evidence, accepted = [], [], []
    for plan in calendar:
        try:
            selected, parity = _reconcile_one(plan, arrays, instrument)
        except ValueError as error:
            accepted.append(WeekPlan(plan.week_end, (), 'unverified', plan.calendar_source, plan.scheduled_close))
            evidence.append({'week_end_et': plan.week_end.isoformat(), 'verification': 'withheld', 'reason': str(error)})
            continue
        observed.extend(Bar(datetime.fromtimestamp(epoch, UTC), *quote) for epoch, quote in selected.items())
        accepted.append(plan)
        evidence.append({**parity, 'verification': 'verified'})
    return observed, evidence, accepted


def _observed_slots(weeks):
    """Carry actual opportunities so a chart can distinguish zero hits vs no source session."""
    available = Counter()
    for week in weeks:
        for i, times in enumerate(week.opportunities):
            for minute in times:
                available[(i, minute)] += 1
    return {'60': [{'weekday': DAYS[day], 'start_et': _clock(minute), 'open_weeks': count}
                   for (day, minute), count in sorted(available.items())]}


def _period(weeks, elapsed):
    return {'n': len(weeks), 'elapsed_in_ledger': len(elapsed),
            'first_week_end': weeks[0].identity.isoformat() if weeks else None,
            'last_week_end': weeks[-1].identity.isoformat() if weeks else None,
            'coverage': {'ordinary': sum(w.plan.status == 'regular' for w in weeks),
                         'shortened': sum(w.plan.status == 'shortened' for w in weeks),
                         'withheld': len(elapsed) - len(weeks)},
            'sample': {side: _describe(weeks, side, detail=True) for side in ('high', 'low')},
            'exposure_cells': _observed_slots(weeks)}


def build(instrument, captures, as_of, *, count=52):
    """Produce one market cohort; date labels and close rules are never shared across providers."""
    if not 13 <= count <= 156:
        raise ValueError('Use 13–156 elapsed weekly periods.')
    data = {resolution: {} for resolution in RESOLUTIONS}
    hashes, metadata = [], None
    for manifest in captures:
        incoming, symbol, digest = capture_arrays(manifest, instrument)
        if metadata is not None and symbol != metadata:
            raise ValueError('Native symbol metadata changed within the requested cohort.')
        metadata = symbol
        for lane in data:
            if data[lane].keys() & incoming[lane].keys():
                raise ValueError('Pinned native intervals overlap across captures.')
            data[lane].update(incoming[lane])
        hashes.append(digest)
    if not hashes:
        raise ValueError('No capture is available.')
    close = last_closed_friday(as_of)
    elapsed = [close - n * WEEK for n in range(count - 1, -1, -1)]
    plans = [fx_week_plan(instrument, end) for end in elapsed]
    bars, checks, calendar = _verified(plans, data, instrument)
    market = 'spot-referenced Gold metal CFD' if instrument == 'GOLD' else 'spot FX'
    series = Series(instrument, GROUP, market, 'bid', 60, 'native_H1_D1_W1_reconciled',
                    price_unit='USD per troy ounce' if instrument == 'GOLD' else 'counter-currency per base currency')
    study = build_study(series, bars, calendar, as_of).to_dict()
    good = [(plan, outcome) for plan, outcome in zip(calendar, study['weeks'], strict=True)
            if plan.status in ('regular', 'shortened') and outcome['status'] == 'complete']
    if len(good) != sum(check['verification'] == 'verified' for check in checks):
        raise ValueError('Canonical ledger coverage disagrees with the native reconciliation.')
    qualified = [Week(plan.week_end, raw, plan, series.minutes) for plan, raw in good]
    qualified_counts = {period: sum(w.identity in elapsed[-period:] for w in qualified) for period in WINDOWS}
    horizons = {str(n): _period([w for w in qualified if w.identity in elapsed[-n:]], elapsed[-n:]) for n in WINDOWS}
    horizons['all'] = _period(qualified, elapsed)
    coverage = horizons['all']
    eligible = [check for check in checks if check['verification'] == 'verified']
    established = horizons['52']['sample']
    next_plan = fx_week_plan(instrument, close + WEEK)
    upcoming = _next_windows(established, (next_plan,), as_of) if qualified_counts[52] >= 13 else []
    return {'instrument': instrument,
            'reference_only': instrument in REFERENCE_ONLY,
            'source': {'provider': GROUP, 'provider_symbol': metadata['symbol'], 'description': metadata['description'],
                       'quote_side': 'bid', 'market': market, 'minutes': 60, 'api_docs': SWAGGER,
                       'contract_specification': CONTRACT, 'clock_reference': UTC_DOC, 'archive_sha256': hashes},
            'coverage': {'requested': count, 'qualified': len(qualified), 'first_week_end': coverage['first_week_end'],
                         'last_week_end': coverage['last_week_end'], 'h1': sum(row['h1_bars'] for row in eligible),
                         'd1': sum(row['native_d1_bars'] for row in eligible), 'w1': len(eligible), **coverage['coverage']},
            'horizons': horizons, 'historical_reference_windows': upcoming,
            'qualification': {'descriptive': 'available' if len(qualified) >= 13 else 'insufficient',
                              'prediction': 'not_qualified', 'operational_notification': 'disabled'},
            'long_term_status': 'available_same_provider' if count > 52 and len(qualified) > 52
            else 'unavailable_beyond_the_acquired_recent_cohort',
            'chronological_validation': _validation(qualified), 'weekly_coverage': checks,
            'tie_statistics': {side: sum(w.raw[side]['occurrence_count'] > 1 for w in qualified)
                               for side in ('high', 'low')}}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--as-of', type=_stamp, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--count', type=int, default=52)
    parser.add_argument('--instrument', choices=tuple(SYMBOLS), action='append')
    args = parser.parse_args(argv)
    try:
        destination, anchor = args.output.resolve(), ROOT / '.secrets' / 'wei-003'
        if anchor.resolve() != anchor or not destination.is_relative_to(anchor) or destination.suffix != '.json':
            raise ValueError('Use an ignored local WEI-003 JSON output.')
        if destination.exists():
            raise ValueError('Prior evidence cannot be overwritten.')
        cohorts, unavailable = {}, {}
        for instrument in args.instrument or SYMBOLS:
            raw = ROOT / PRIVATE / SYMBOLS[instrument].lower()
            manifests = sorted(raw.glob(f'fxopen-{SYMBOLS[instrument].lower()}-bid-capture-*.json'))
            if not manifests:
                unavailable[instrument] = 'No independently captured FXOpen H1/D1/W1 source.'
                continue
            cohorts[instrument] = build(instrument, manifests, args.as_of, count=args.count)
        packet = {'schema': SCHEMA, 'as_of_utc': args.as_of.astimezone(UTC).isoformat(), 'timezone': 'America/New_York',
                  'cohorts': cohorts, 'unavailable': unavailable}
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.resolve() != destination:
            raise ValueError('Private destination redirected during replay.')
        encoded = json.dumps(packet, ensure_ascii=False, allow_nan=False, indent=2)
        with destination.open('x', encoding='utf-8', newline='\n') as stream:
            stream.write(encoded + '\n')
        print(json.dumps({symbol: value['coverage'] for symbol, value in cohorts.items()}))
    except (ValueError, OSError, TypeError, IndexError, KeyError, OverflowError):
        print('FXOpen universe replay stopped: reviewed quote grid, source identity, or private output is invalid.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
