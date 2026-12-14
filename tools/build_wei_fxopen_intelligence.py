"""Read only frozen FXOpen captures, reconcile every native week, and emit private WEI-002-R evidence."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hbe_v6.wei_fxopen import WEEK, plan_for_friday, reconcile, target_weeks
from hbe_v6.wei_silver_intelligence import _describe, _qualified, _stamp, analyze_silver, operator_view
from hbe_v6.weekly_extremes import Bar, EASTERN, Series, build_study
from tools.build_wei_silver_intelligence import _events
from tools.fetch_wei_fxopen import GROUP, PUBLIC_API, SWAGGER, SYMBOL, _history_uri, verify_history, verify_symbol


UTC = timezone.utc
PRIVATE = ROOT / '.secrets' / 'wei-002'
LIMIT = 28_000_000


def load(path, limit=LIMIT):
    if not path.is_file() or path.is_symlink() or path.stat().st_size > limit:
        raise ValueError('Expected bounded private evidence.')
    return path.read_bytes()


def read_capture(manifest):
    raw = load(manifest, 1_000_000)
    packet = json.loads(raw)
    if (packet.get('schema') != 'harmonexus.wei.fxopen.capture.v1' or packet.get('provider') != GROUP
        or packet.get('quote_side') != 'bid' or packet.get('symbol') != SYMBOL or packet.get('api_docs') != SWAGGER
        or packet.get('currency') != 'USD per troy ounce' or packet.get('time_basis') != 'bar open UTC epoch seconds'
        or not isinstance(packet.get('files'), list) or len(packet['files']) > 25):
        raise ValueError('The capture does not prove the native FXOpen Marginal XAGUSD bid identity.')
    by_resolution = {resolution: {} for resolution in ('60', '1D', '1W')}
    symbols = 0
    for entry in packet['files']:
        name = entry['file']
        if Path(name).name != name or not name.startswith('fxopen-marginal-xagusd-') or not name.endswith('.json'):
            raise ValueError('Unexpected capture artifact name.')
        body = load(manifest.parent / name, 2_000_000)
        if len(body) != entry['bytes'] or hashlib.sha256(body).hexdigest() != entry['sha256']:
            raise ValueError('An original FXOpen payload changed after capture.')
        resolution = entry.get('resolution')
        if resolution is None:
            expected_symbol_url = f'{PUBLIC_API}/symbols?symbolGroupName=FXOpen+Marginal&symbol=XAGUSD'
            if entry['url'] != expected_symbol_url or symbols:
                raise ValueError('A single genuine symbol response is required.')
            verify_symbol(body)
            symbols += 1
            continue
        begin, end = (date.fromisoformat(entry[key]) for key in ('request_from_utc_date', 'request_until_utc_date_exclusive'))
        if entry['url'] != _history_uri(resolution, begin, end):
            raise ValueError('Capture interval, native resolution or quote side does not match the official URL.')
        actual = verify_history(body, resolution, begin, end)
        if actual['bars'] != entry['bars']:
            raise ValueError('Capture history counts do not match.')
        lanes = json.loads(body)
        bucket = by_resolution[resolution]
        for stamp, o, h, l, c in zip(*(lanes[key] for key in ('t', 'o', 'h', 'l', 'c'))):
            if stamp in bucket:
                raise ValueError('Unexpected overlapping FXOpen intervals; source artifacts cannot be stitched implicitly.')
            bucket[stamp] = (o, h, l, c)
    if symbols != 1 or not all(by_resolution.values()):
        raise ValueError('Missing a native symbol, H1, D1, or W1 response.')
    return by_resolution, hashlib.sha256(raw).hexdigest()


def _chart_comparison(path, ledger):
    if path is None:
        return None
    evidence = json.loads(load(path, 50_000))
    if evidence.get('source') != 'OANDA:XAGUSD' or evidence.get('minutes') != 60 or evidence.get('mode') != 'observed_h1_native_w1_price_parity':
        raise ValueError('Expected only the authenticated OANDA chart spot checks.')
    observations = evidence['weeks']
    if not isinstance(observations, list) or len(observations) > 52:
        raise ValueError('The chart comparison exceeds the tracked cohort.')
    wanted = {row.week_end.isoformat(): row for row in ledger}
    count, used = Counter(), set()
    for ref in observations:
        if ref['week_end_et'] not in wanted or ref['week_end_et'] in used or ref['native_w1_match'] is not True:
            raise ValueError('The chart observation is unconfirmed, duplicate or outside the cohort.')
        used.add(ref['week_end_et'])
        week = wanted[ref['week_end_et']]
        for side in ('high', 'low'):
            stamp = _stamp(ref[side + '_start_et']).astimezone(EASTERN)
            value = getattr(week, side).first.start_utc
            if not week.open_at <= stamp < week.close_at or stamp.minute or stamp.second:
                raise ValueError('The displayed chart candle is outside its declared FXOpen comparison week.')
            count[f'{side}_same_hour'] += stamp == value
            count[f'{side}_same_et_day'] += stamp.date() == value.astimezone(EASTERN).date()
            count[f'{side}_within_one_hour'] += abs((stamp - value).total_seconds()) <= 3600
    return {'native_ohlc_verified_observed_weeks': len(used), **dict(count), 'source': 'OANDA:XAGUSD',
            'strict_recent_coverage_claim': False, 'restored_unsaved_chart': evidence.get('restored_unsaved_chart') is True}


def _cross_feeds(forexite, histdata, capture_hash):
    result = {}
    if forexite:
        proof = load(forexite, 1_000_000)
        source = json.loads(proof)
        if (source.get('schema') != 'harmonexus.wei.forexite.crosscheck.v1'
            or source.get('fxopen_manifest_sha256') != capture_hash):
            raise ValueError('Forexite evidence is not bound to this FXOpen capture.')
        result['forexite'] = {'state': 'independent_observed_sample_only', 'result': source['comparison'],
                             'source_input_sha256': hashlib.sha256(proof).hexdigest()}
    if histdata:
        evidence = json.loads(load(histdata))['separate_source_comparison']
        if evidence['fxopen_capture_sha256'] != capture_hash:
            raise ValueError('HistData comparison did not use this same FXOpen capture.')
        measures = ('observed_only_cross_source_weeks', 'summary')
        result['histdata'] = {'state': 'independent_observed_sample_only', **{k: evidence[k] for k in measures}}
    return result


def build(manifest, as_of, *, weeks=52, legacy=None, calendar=None, oanda=None, forexite=None, histdata=None):
    arrays, digest = read_capture(manifest)
    plans = target_weeks(as_of, weeks)
    native = []
    barset = []
    for plan in plans:
        selected, evidence = reconcile(arrays['60'], arrays['1D'], arrays['1W'], plan)
        native.append(evidence)
        barset.extend(Bar(datetime.fromtimestamp(epoch, UTC), *prices) for epoch, prices in selected.items())
    cohort = Series('XAGUSD', GROUP, 'broker spot-referenced Silver CFD bid', 'bid', 60,
                    'native_H1_D1_W1_reconciled', price_unit='USD per troy ounce')
    ledger = build_study(cohort, barset, plans, as_of)
    if len(ledger.weeks) != weeks or any(week.status != 'complete' for week in ledger.weeks):
        raise ValueError('The primary immutable ledger did not qualify the requested closed weeks.')
    study = ledger.to_dict()
    upcoming = (plan_for_friday(plans[-1].week_end + WEEK),)
    timing = analyze_silver(study, plans, upcoming, _events(calendar, as_of), include_shortened=True,
                            detailed_horizons=(13, 26, 52))
    _, _, _, qualified = _qualified(study, plans, include_shortened=True)
    regular = [row for row in qualified if row.raw['calendar_class'] == 'regular']
    shortened = [row for row in qualified if row.raw['calendar_class'] == 'shortened']
    peers = _cross_feeds(forexite, histdata, digest)
    chart = _chart_comparison(oanda, ledger.weeks)
    if chart:
        peers['oanda'] = chart
    long_term = None
    if legacy:
        arch = json.loads(load(legacy))
        if arch.get('schema') != 'harmonexus.wei.silver.v2' or arch['series']['provider'] == GROUP:
            raise ValueError('The long-term reference must stay a distinct original Silver cohort.')
        long_term = operator_view(arch)
    projections = ('primary_weekdays', 'weekdays', 'primary_timing', 'global_hour', 'secondary_hours')
    recent_windows = {horizon: {'n': item['n'], **{
        side: {key: item['sample'][side][key] for key in projections} for side in ('high', 'low')}}
        for horizon, item in timing['recent'].items() if horizon in ('13', '26', '52')}
    safe_view = operator_view(timing) | {'schema': 'harmonexus.wei.silver.operator.v2',
        'evidence_state': 'source_verified_recent_descriptive', 'source': GROUP, 'quote_side': 'bid',
        'shortened_weeks': len(shortened), 'next_operational_window': None,
        'recent_windows': recent_windows, 'long_term_separate_cohort': long_term, 'independent_sample_checks': peers}
    return {'schema': 'harmonexus.wei.silver.recovery.v3', 'as_of_utc': _stamp(as_of).astimezone(UTC).isoformat(),
            'classification': 'private independent source cohorts; descriptive only', 'capture_sha256': digest,
            'native_h1_d1_w1_parity_weeks': len(native), 'target_coverage': {'requested': weeks, 'qualified': len(native),
                'first_week_close_et': ledger.weeks[0].close_at.astimezone(EASTERN).isoformat(),
                'first_quote_window_et': ledger.weeks[0].open_at.astimezone(EASTERN).isoformat(),
                'last_week_close_et': ledger.weeks[-1].close_at.astimezone(EASTERN).isoformat(),
                'H1': sum(proof['h1_bars'] for proof in native), 'D1': sum(proof['native_d1_bars'] for proof in native),
                'W1': len(native), 'regular': len(regular), 'shortened': len(shortened),
                'tied_H1_highs': sum(w.high.occurrence_count > 1 for w in ledger.weeks),
                'tied_H1_lows': sum(w.low.occurrence_count > 1 for w in ledger.weeks)},
            'native_parity_by_week': native, 'independent_source_checks': peers,
            'sensitivity_by_schedule': {state: {side: _describe(sample, side, detail=True) for side in ('high', 'low')}
                for state, sample in (('ordinary', regular), ('shortened', shortened))},
            'recent_fxopen': timing, 'operator_view': safe_view, 'private_verified_ledger': study}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture', type=Path, required=True)
    parser.add_argument('--as-of', type=_stamp, required=True)
    parser.add_argument('--weeks', type=int, default=52)
    parser.add_argument('--legacy', type=Path)
    parser.add_argument('--calendar', type=Path)
    parser.add_argument('--oanda', type=Path)
    parser.add_argument('--forexite', type=Path)
    parser.add_argument('--histdata', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        destination = args.output.resolve()
        if PRIVATE.resolve() != PRIVATE or not destination.is_relative_to(PRIVATE) or destination.suffix != '.json':
            raise ValueError('Output must be an ignored local WEI-002 JSON file.')
        if destination.exists() or destination.is_symlink():
            raise ValueError('Evidence is append-only; choose a new file name.')
        result = build(args.capture, args.as_of, weeks=args.weeks, legacy=args.legacy, calendar=args.calendar,
                       oanda=args.oanda, forexite=args.forexite, histdata=args.histdata)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.resolve() != destination:
            raise ValueError('Private output redirected during replay.')
        with destination.open('x', encoding='utf-8', newline='\n') as stream:
            json.dump(result, stream, ensure_ascii=False, allow_nan=False, indent=2)
            stream.write('\n')
        print(json.dumps({'coverage': result['target_coverage'], 'peers': sorted(result['independent_source_checks'])}))
    except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError):
        print('FXOpen Silver replay blocked: native price parity, source manifest, clock, or calendar evidence is invalid.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
