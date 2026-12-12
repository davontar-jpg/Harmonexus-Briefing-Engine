"""Emit the price-free V6 publication or a no-send Executive V2 preview projection."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hbe_v6.registry import load_registry
from hbe_v6.terminal_navigation import terminal_registry
from hbe_v6.wei_calendar import dukascopy_silver_holiday_risks, dukascopy_silver_weeks
from hbe_v6.wei_fxopen import plan_for_friday
from hbe_v6.wei_publication import (
    PERIODS, PUBLICATION, SCHEMA, SIDES, WEEKDAYS, briefing_lines, label_clock, minutes, timestamp,
    validate_publication,
)
from hbe_v6.wei_silver_intelligence import _qualified


PRIVATE = ROOT / '.secrets'
UTC = timezone.utc


def _read(path, *, private=True):
    raw_path = path if path.is_absolute() else (ROOT / path)
    path = raw_path.resolve()
    if (private and not path.is_relative_to(PRIVATE)) or raw_path.is_symlink() or not path.is_file() or path.stat().st_size > 30_000_000:
        raise ValueError('Use a bounded, non-redirected approved evidence packet.')
    raw = path.read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def _opportunities(weeks, width):
    result = Counter()
    for week in weeks:
        for day, starts in enumerate(week.opportunities):
            for start in range(0, 1440, width):
                if all(slot in starts for slot in range(start, start + width, week.minutes)):
                    result[day, start] += 1
    return result


def _provided_exposure(exposure, width):
    return {(WEEKDAYS.index(row['weekday']), minutes(row['start_et'])): row['open_weeks']
            for row in exposure.get(str(width), ())}


def _window(row):
    return {'day': row['weekday'], 'start': row['start_et'], 'end': row['end_et'], 'count': row['joint']['count']}


def _side(sample, openings):
    days = [sample['weekdays'][day]['count'] for day in WEEKDAYS]
    primary = [_window(w) for day in sample['primary_weekdays'] for w in sample['primary_timing'][day]]
    secondary = []
    pool = sample.get('windows_by_day', {})
    # Take the 4 h contextual windows separately from the strongest standalone cell.
    for day in sample['primary_weekdays']:
        secondary.extend(_window(w) for w in pool.get(day, {}).get('240', ())[:2])
    standalone = [_window(w) for w in sample['global_hour']]
    for row in sample.get('secondary_hours', ()):
        window = _window(row)
        if window not in standalone and window not in secondary:
            secondary.append(window)
    maps = {}
    for label, cells in sample['native_joint_distributions'].items():
        width = int(label)
        found = {(WEEKDAYS.index(c['weekday']), minutes(c['start_et'])): c['joint']['count'] for c in cells}
        exposure = openings(width)
        maps[label] = [[day, clock, found.get((day, clock), 0), exposure.get((day, clock))]
                       for day, clock in sorted(set(found) | set(exposure))]
    return {'days': days, 'primary': primary, 'joint': standalone, 'secondary': secondary[:8], 'maps': maps}


def _publication_period(sample, *, n, elapsed, source, market, cadence, first, last, openings):
    exposure = {}

    def once(width):
        if width not in exposure:
            exposure[width] = openings(width)
        return exposure[width]

    return {'n': n, 'elapsed': elapsed, 'minutes': cadence, 'first_week': first, 'last_week': last,
            'source': source, 'market': market, 'extremes': {side: _side(sample[side], once) for side in SIDES}}


def _latest_periods(timing, rows, elapsed):
    periods = {}
    for key in ('52', '26', '13'):
        span = elapsed[-int(key):]
        eligible = [week for week in rows if week.identity in span]
        horizon = timing['recent'][key]
        if len(eligible) != horizon['n'] or not eligible:
            raise ValueError('The Silver count does not match the recovered dated week ledger.')
        periods[key] = _publication_period(horizon['sample'], n=len(eligible), elapsed=len(span),
            source='FXOpen Marginal · XAGUSD bid', market='Spot-referenced silver quote', cadence=60,
            first=span[0].isoformat(), last=span[-1].isoformat(), openings=lambda width: _opportunities(eligible, width))
    return periods


def _chrono(screen):
    return {'method': screen.get('status', 'not_published'), 'training_weeks': screen.get('train_n', 0),
            'holdout_weeks': screen.get('holdout_n', 0),
            'tests_passing_screen': sum(test.get('passes_screen') is True for test in screen.get('tests', [])),
            'predictive': 'Not qualified'}


def _silver(recovery, digest, legacy_packet, legacy_ledger):
    if (recovery.get('schema') != 'harmonexus.wei.silver.recovery.v3'
        or recovery.get('native_h1_d1_w1_parity_weeks') != 52 or recovery['target_coverage']['qualified'] != 52
        or legacy_packet.get('schema') != 'harmonexus.wei.silver.v2' or legacy_packet['coverage']['n'] != 280
        or legacy_ledger.get('mode') != 'private-retrospective-replay'):
        raise ValueError('Silver publication requires verified 52-week and 280-week source packets.')
    study = recovery['private_verified_ledger']
    plans = tuple(plan_for_friday(date.fromisoformat(row['week_end'])) for row in study['weeks'])
    _, _, elapsed, week_rows = _qualified(study, plans, include_shortened=True)
    timing = recovery['recent_fxopen']
    periods = _latest_periods(timing, week_rows, elapsed)
    legacy_study = legacy_ledger['study']
    first, last = (date.fromisoformat(legacy_study['weeks'][i]['week_end']) for i in (0, -1))
    old_plans = dukascopy_silver_weeks(first, last, exceptions=dukascopy_silver_holiday_risks(first, last))
    _, _, old_candidate_weeks, old = _qualified(legacy_study, old_plans)
    if len(old) != 280 or old[-1].identity.isoformat() != legacy_packet['coverage']['last_week_end']:
        raise ValueError('Preserved Silver research cohort and its price-free findings do not agree.')
    old_elapsed = sum(old[0].identity <= day <= old[-1].identity for day in old_candidate_weeks)
    periods['all'] = _publication_period(legacy_packet['long_term'], n=len(old), elapsed=old_elapsed,
        source='EV Trading Labs · Dukascopy-derived XAGUSD bid', market='Spot silver bid archive', cadence=5,
        first=old[0].identity.isoformat(), last=old[-1].identity.isoformat(), openings=lambda width: _opportunities(old, width))
    proof = recovery['independent_source_checks']
    recent = recovery['target_coverage']
    return {'default': '52', 'context_only': False, 'periods': periods, 'packet_sha256': digest,
            'qualification': 'Observed history. No predictive qualification or delivery.',
            'regular_high_days': recovery['sensitivity_by_schedule']['ordinary']['high']['primary_weekdays'],
            'evidence': {'verified_weeks': recent['qualified'], 'native_h1': recent['H1'], 'native_d1': recent['D1'],
                         'native_w1': recent['W1'], 'ordinary': recent['regular'], 'shortened': recent['shortened'],
                         'chart_weeks': proof['oanda']['native_ohlc_verified_observed_weeks'],
                         'chart_high_match': proof['oanda']['high_same_hour'], 'chart_low_match': proof['oanda']['low_same_hour'],
                         'forexite_weeks': proof['forexite']['result']['high']['n'],
                         'forexite_high_match': proof['forexite']['result']['high']['same_hour'],
                         'forexite_low_match': proof['forexite']['result']['low']['same_hour'],
                         'histdata_weeks': proof['histdata']['observed_only_cross_source_weeks'],
                         'histdata_high_match': proof['histdata']['summary']['high']['exact_hour'],
                         'histdata_low_match': proof['histdata']['summary']['low']['exact_hour'],
                         'chronology': _chrono(timing['chronological_validation']),
                         'long_term_chronology': _chrono(legacy_packet['chronological_validation'])}}


def _supplement(item, digest, *, reference=False):
    source, coverage = item['source'], item['coverage']
    if (source['provider'] != 'FXOpen Marginal' or source['quote_side'] != 'bid'
        or not 0 < coverage['qualified'] <= coverage['w1']):
        raise ValueError('A supplement was not reconciled with independent native weekly quote observations.')
    periods = {}
    for key, horizon in item['horizons'].items():
        if key not in PERIODS or not horizon['n'] or (key == 'all' and horizon['n'] <= 52):
            continue
        first, last = horizon.get('first_week_end'), horizon.get('last_week_end')
        periods[key] = _publication_period(horizon['sample'], n=horizon['n'], elapsed=horizon['elapsed_in_ledger'],
            source=f"{source['provider']} · {source['provider_symbol']} bid", market=source['market'], cadence=source['minutes'],
            first=first or coverage['first_week_end'], last=last or coverage['last_week_end'],
            openings=lambda width: _provided_exposure(horizon.get('exposure_cells', {}), width))
    if not periods:
        return None
    default = next(key for key in ('52', '26', '13', 'all') if key in periods)
    periods = {key: periods[key] for key in ('52', '26', '13', 'all') if key in periods}
    proof = {key: coverage.get(label, 0) for key, label in [('verified_weeks', 'qualified'), ('native_h1', 'h1'),
             ('native_d1', 'd1'), ('native_w1', 'w1'), ('ordinary', 'ordinary'), ('shortened', 'shortened')]}
    proof['chronology'] = _chrono(item['chronological_validation'])
    context = reference or item.get('context_only') is True
    return {'default': default, 'context_only': context, 'packet_sha256': digest,
            'qualification': 'Observed broker quotes; separate from cash or benchmark prices.' if context
            else 'Observed history. No predictive qualification or delivery.', 'periods': periods, 'evidence': proof}


def _attach_corroboration(records, paths):
    for path in paths:
        packet, _ = _read(path)
        if 'comparison' in packet:
            evidence = ((symbol, row['compared_weeks'], row['high_same_hour'], row['low_same_hour'])
                        for symbol, row in packet['comparison'].items())
        elif 'results' in packet:
            evidence = ((symbol, row['paired'], row['high']['same_hour'], row['low']['same_hour'])
                        for symbol, row in packet['results'].items())
        else:
            raise ValueError('Unknown independent corroboration packet.')
        for symbol, n, high, low in evidence:
            if symbol == 'XAGUSD' or symbol not in records or not 0 <= min(high, low) <= max(high, low) <= n <= 104:
                raise ValueError('Invalid independent corroboration aggregate.')
            records[symbol]['evidence'].update(forexite_weeks=n, forexite_high_match=high, forexite_low_match=low)


def build(recovery_path, legacy_packet_path, legacy_ledger_path, supplements=(), corroboration=()):
    recovery, digest = _read(recovery_path)
    legacy, _ = _read(legacy_packet_path)
    ledger, _ = _read(legacy_ledger_path)
    records = {'XAGUSD': _silver(recovery, digest, legacy, ledger)}
    registry = load_registry()
    universe = terminal_registry()
    cutoffs = [timestamp(recovery['as_of_utc'])]
    for path in supplements:
        packet, hash_value = _read(path)
        if packet.get('schema') != 'harmonexus.wei.fxopen.universe.v1' or not (stamp := timestamp(packet.get('as_of_utc'))):
            raise ValueError('Unknown universe evidence schema.')
        cutoffs.append(stamp)
        for symbol, item in packet['cohorts'].items():
            if symbol not in universe or symbol in records or item.get('instrument') != symbol:
                raise ValueError('Supplement symbol does not match the canonical universe, or duplicates existing evidence.')
            if normalized := _supplement(item, hash_value, reference=symbol not in registry):
                records[symbol] = normalized
    _attach_corroboration(records, corroboration)
    packet = {'schema': SCHEMA, 'as_of_utc': max(cutoffs).astimezone(UTC).isoformat(), 'instruments': records,
              'catalyst_instruments': list(registry),
              'catalysts': recovery['recent_fxopen']['upcoming_events']}
    return validate_publication(packet)


def _write_publication(packet):
    # Generation is deliberate; no application runtime writes this project artifact.
    with PUBLICATION.open('w', encoding='utf-8', newline='\n') as stream:
        # Keep one line per instrument so changes are reviewable without dumping price ledgers.
        for key in ('schema', 'as_of_utc', 'catalyst_instruments', 'catalysts'):
            if key == 'schema':
                stream.write('{\n')
            stream.write(f'  {json.dumps(key)}: {json.dumps(packet[key], ensure_ascii=False)},\n')
        stream.write('  "instruments": {\n')
        rows = [f'    {json.dumps(symbol)}: {json.dumps(row, ensure_ascii=False, separators=(",", ":"), allow_nan=False)}'
                for symbol, row in packet['instruments'].items()]
        stream.write(',\n'.join(rows) + '\n  }\n}\n')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--silver', type=Path)
    parser.add_argument('--legacy-packet', type=Path)
    parser.add_argument('--legacy-ledger', type=Path)
    parser.add_argument('--supplement', type=Path, action='append', default=[])
    parser.add_argument('--corroboration', type=Path, action='append', default=[])
    parser.add_argument('--briefing-preview', type=Path)
    parser.add_argument('--as-of', type=timestamp)
    args = parser.parse_args(argv)
    try:
        if args.briefing_preview:
            if args.as_of is None:
                raise ValueError('A timezone-aware preview cutoff is mandatory.')
            lines = briefing_lines(as_of=args.as_of)
            if not lines:
                raise ValueError('No qualified Silver preview at the requested cutoff.')
            dest = args.briefing_preview.resolve()
            if dest.exists() or dest.suffix != '.json' or not dest.is_relative_to(PRIVATE):
                raise ValueError('Write the projection to a new ignored .secrets JSON file.')
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open('x', encoding='utf-8', newline='\n') as stream:
                json.dump({'schema': 'harmonexus.wei.briefing-preview.v1', 'symbol': 'XAGUSD',
                           'as_of_utc': args.as_of.astimezone(timezone.utc).isoformat(), 'lines': lines}, stream)
                stream.write('\n')
        else:
            if not all((args.silver, args.legacy_ledger, args.legacy_packet)):
                raise ValueError('Supply all original reviewed Silver evidence packets.')
            packet = build(args.silver, args.legacy_packet, args.legacy_ledger, args.supplement, args.corroboration)
            _write_publication(packet)
            print(f"Generated price-free qualified timing for {len(packet['instruments'])} instruments.")
    except (ValueError, OSError, TypeError, KeyError, IndexError) as exc:
        print(str(exc) if isinstance(exc, ValueError) else 'Weekly timing publication could not be verified.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
