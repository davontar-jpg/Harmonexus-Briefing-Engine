"""Build WEI-002 Silver packets from private archives. No acquisition, forecast, or delivery."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from math import isfinite
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import BadZipFile
from zlib import error as compression_error


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hbe_v6.wei_calendar import dukascopy_silver_holiday_risks, dukascopy_silver_weeks
from hbe_v6.wei_silver_intelligence import DAYS, _clock, _rate, _stamp, analyze_silver, operator_view
from hbe_v6.weekly_extremes import EASTERN
from silver_candle_store import EV, HISTDATA, HISTDATA_EST, MAX_BYTES, parse


_INPUT_NAME = re.compile(r'histdata-xagusd-m1-(\d{6})-([0-9a-f]{12})\.zip')
_DAY = timedelta(days=1)
_UTC = timezone.utc


def _histdata(directories):
    sources, quotes, conflicts = {}, {}, set()
    for directory in directories:
        if not directory.is_dir():
            raise ValueError('A requested HistData archive directory is unavailable.')
        for candidate in sorted(directory.glob('histdata-xagusd-m1-*.zip')):
            matched = _INPUT_NAME.fullmatch(candidate.name)
            if matched is None:  # Unpinned copies cannot replace archived provenance.
                continue
            month, prefix = matched.groups()
            if candidate.stat().st_size > MAX_BYTES:
                raise ValueError('HistData archive exceeds the offline size limit.')
            payload = candidate.read_bytes()
            digest = hashlib.sha256(payload).hexdigest()
            if not digest.startswith(prefix):
                raise ValueError('HistData archive fingerprint differs from its pinned filename.')
            if month in sources:
                if sources[month]['sha256'] != digest:
                    raise ValueError('Competing revisions for the same HistData month require separate review.')
                continue
            count = 0
            for epoch, opened, high, low, closed in parse(payload, HISTDATA):
                if datetime.fromtimestamp(epoch, HISTDATA_EST).strftime('%Y%m') != month or epoch % 60:
                    raise ValueError('A HistData source row does not match the declared month or cadence.')
                prices = (opened, high, low, closed)
                if (not all(isfinite(price) and 0 < price < 1e18 for price in prices)
                    or not low <= min(opened, closed) <= max(opened, closed) <= high):
                    conflicts.add(epoch)
                    continue
                if epoch in quotes and quotes[epoch] != prices:
                    conflicts.add(epoch)
                quotes[epoch] = prices
                count += 1
            sources[month] = {'source_month_fixed_est': month, 'sha256': digest, 'source_rows': count}
    if not quotes:
        raise ValueError('No pinned HistData archives were found.')
    return {epoch: prices for epoch, prices in quotes.items() if epoch not in conflicts}, conflicts, sources


def _friday(day):
    return day + timedelta(days=(4 - day.weekday()) % 7)


def _summary(rows, side):
    occurrences = Counter((row[side]['week_day_et'], row[side]['hour_et']) for row in rows)
    days = Counter(row[side]['week_day_et'] for row in rows)
    output = {'n': len(rows), 'weekdays': {d: _rate(days[d], len(rows)) for d in DAYS},
              'primary_weekdays': [], 'primary_hour_within_weekday': {}, 'independent_joint_hour': []}
    if not rows:
        return output
    output['primary_weekdays'] = [day for day in DAYS if days[day] == max(days.values())]
    describe = lambda day, hour, count: {'weekday': day, 'hour_et': hour, 'joint': _rate(count, len(rows)),
                                         'conditional': _rate(count, days[day])}
    output['independent_joint_hour'] = [describe(day, hour, k) for (day, hour), k in sorted(occurrences.items())
                                       if k == max(occurrences.values())]
    for day in output['primary_weekdays']:
        h = [(hour, count) for (d, hour), count in sorted(occurrences.items()) if d == day]
        output['primary_hour_within_weekday'][day] = [describe(day, hour, k) for hour, k in h if k == max(c for _, c in h)]
    return output


def histdata_challenger(directories, as_of):
    """Describe incomplete recent evidence without promoting an observed extreme to a final weekly one."""
    data, conflicts, sources = _histdata(directories)
    cutoff = int(as_of.timestamp()) - 60
    data = {epoch: values for epoch, values in data.items() if epoch <= cutoff}
    if not data:
        raise ValueError('No closed HistData minute was available by the requested cutoff.')
    first = datetime.fromtimestamp(min(data), _UTC)
    last = datetime.fromtimestamp(max(data), _UTC) + timedelta(minutes=1)
    end_date = _friday(as_of.astimezone(EASTERN).date())
    # This is a disclosed analytical reference grid, not a claim about the HistData venue.
    plans = dukascopy_silver_weeks(first.astimezone(EASTERN).date(), end_date)
    rows = []
    for plan in plans:
        if plan.intervals[-1].end > as_of:
            continue
        hour_cover, starts, bad = [], [], 0
        for part in plan.intervals:
            start = int(part.start.timestamp())
            for hour in range(int((part.end - part.start).total_seconds()) // 3600):
                interval = range(start + hour * 3600, start + (hour + 1) * 3600, 60)
                seen = [epoch for epoch in interval if epoch in data]
                starts.extend(seen)
                hour_cover.append(len(seen))
                bad += sum(epoch in conflicts for epoch in interval)
        # Preserve conflicting-minute diagnostics even when not otherwise disqualifying the observed sample.
        row = {'week_end': plan.week_end.isoformat(), 'expected_hours': len(hour_cover), 'minutes': len(starts),
               'hours_present': sum(c > 0 for c in hour_cover), 'least_minutes_in_any_hour': min(hour_cover),
               'quarantined_minutes': bad,
               'coverage_label': 'incomplete_reference_grid' if min(hour_cover) < 60 else 'reference_grid_only'}
        if starts:
            for side, index, select in (('high', 1, max), ('low', 2, min)):
                price = select(data[epoch][index] for epoch in starts)
                ties = [epoch for epoch in starts if data[epoch][index] == price]
                opened = datetime.fromtimestamp(ties[0], _UTC).astimezone(EASTERN)
                row[side] = {'observed_price': price, 'first_utc': datetime.fromtimestamp(ties[0], _UTC).isoformat(),
                             'last_utc': datetime.fromtimestamp(ties[-1], _UTC).isoformat(), 'ties': len(ties),
                             'week_day_et': DAYS[opened.weekday()], 'hour_et': _clock(opened.hour * 60)}
        rows.append(row)
    horizons = {}
    for weeks in (13, 26, 52, 104, 156, 260):
        # The source may cover less than the target calendar lookback. Report actual denominators.
        scope = rows[-weeks:]
        horizons[str(weeks)] = {'elapsed_within_input_plan': len(scope)}
        for threshold in (1, 45, 60):
            candidate = [r for r in scope if r['least_minutes_in_any_hour'] >= threshold]
            clean = [r for r in candidate if not r['quarantined_minutes']]
            horizons[str(weeks)][str(threshold)] = {
                'candidate_n': len(candidate), 'weeks_containing_conflicted_minutes': sum(r['quarantined_minutes'] > 0 for r in candidate),
                'high': _summary(candidate, 'high'), 'low': _summary(candidate, 'low'),
                'conflict_free_partial_sample': {'n': len(clean), 'high': _summary(clean, 'high'), 'low': _summary(clean, 'low')}}
    return {'status': 'observed_partial_only_not_full_week_extrema', 'provider': HISTDATA,
            'normalized_timestamp_basis': 'HistData fixed UTC−05:00 converted to UTC, then NY ET for display',
            'source_specification': 'https://www.histdata.com/f-a-q/data-files-detailed-specification/',
            'reference_grid': '18:00–17:00 ET daily with published Dukascopy reference hours; not a HistData calendar assertion',
            'months': list(sources.values()), 'first_quote_utc': first.isoformat(), 'last_quote_close_utc': last.isoformat(),
            'source_bars': len(data), 'conflicts': len(conflicts), 'qualified_final_week_n': 0,
            'minimum_quoted_minutes_thresholds': [1, 45, 60], 'horizons': horizons, 'private_week_ledger': rows}


def _events(path, as_of):
    if path is None:
        return []
    if path.stat().st_size > 250_000:
        raise ValueError('Calendar observation file is oversized.')
    candidates = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(candidates, list):
        raise ValueError('Calendar observations must be a dated object list.')
    allowed = {'bls.gov', 'www.bls.gov', 'bea.gov', 'www.bea.gov', 'federalreserve.gov', 'www.federalreserve.gov'}
    rows = []
    for event in candidates:
        source = urlsplit(event['source_url'])
        scheduled, checked = [_stamp(event[key]) for key in ('scheduled_at', 'verified_at')]
        if (source.scheme != 'https' or source.netloc not in allowed or source.query or source.fragment
            or checked > as_of or not checked < scheduled <= as_of + 14 * _DAY):
            raise ValueError('A calendar observation is not a current official release reference.')
        if not isinstance(event['label'], str) or not event['label'].strip() or len(event['label']) > 120:
            raise ValueError('A calendar observation has no bounded official release label.')
        rows.append({key: event[key] for key in ('label', 'scheduled_at', 'source_url', 'verified_at')})
    return rows


def build(ledger, histdata_directories, calendar, report_as_of=None):
    if ledger.stat().st_size > 25_000_000:
        raise ValueError('Private ledger size is not supported.')
    source = json.loads(ledger.read_text(encoding='utf-8'))
    study = source['study']
    if source['mode'] != 'private-retrospective-replay' or study['series']['provider'] != EV:
        raise ValueError('This adapter requires the original Dukascopy-derived Silver replay.')
    now = _stamp(study['as_of_utc'])
    report_as_of = now if report_as_of is None else _stamp(report_as_of)
    if report_as_of < now or report_as_of.astimezone(EASTERN).date() != now.astimezone(EASTERN).date():
        raise ValueError('Use a freshly replayed ledger for a different reporting date.')
    first, last = (date.fromisoformat(study['weeks'][i]['week_end']) for i in (0, -1))
    horizon = last + 21 * _DAY
    calendar_plans = dukascopy_silver_weeks(first, horizon, exceptions=dukascopy_silver_holiday_risks(first, horizon))
    packet = analyze_silver(study, calendar_plans, calendar_plans, _events(calendar, report_as_of))
    packet['published_as_of_utc'] = report_as_of.astimezone(_UTC).isoformat()
    packet['research_input_sha256'] = hashlib.sha256(ledger.read_bytes()).hexdigest()
    packet['source_validation'] = source['validation']
    packet['recent_challenger'] = histdata_challenger(histdata_directories, now) if histdata_directories else None
    packet['independent_chart_acceptance'] = 'not_confirmed'
    packet['release_readiness'] = 'research_only_recent_final_extrema_unverified'
    packet['operator_view'] = operator_view(packet)
    return packet


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ledger', type=Path, required=True)
    parser.add_argument('--histdata', type=Path, action='append', default=[])
    parser.add_argument('--calendar', type=Path)
    parser.add_argument('--report-as-of', help='Offset-aware same-day time of the verified calendar overlay.')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        anchor = ROOT / '.secrets' / 'wei-002'
        destination = args.output.resolve()
        if anchor.resolve() != anchor or not destination.is_relative_to(anchor) or destination.suffix.lower() != '.json':
            raise ValueError('Output must be a local JSON file beneath ignored .secrets/wei-002.')
        if destination.exists() or destination.is_symlink():
            raise ValueError('Choose a new report path; prior evidence is not overwritten.')
        packet = build(args.ledger, args.histdata, args.calendar, args.report_as_of)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.resolve() != destination:
            raise ValueError('Output path changed during replay.')
        with destination.open('x', encoding='utf-8', newline='\n') as stream:
            json.dump(packet, stream, ensure_ascii=False, allow_nan=False, indent=2)
            stream.write('\n')
        recent = packet['recent_challenger'] or {}
        print(json.dumps({'qualified_historical_weeks': packet['coverage']['n'],
                          'qualified_recent_52_weeks': packet['coverage']['current_52_week_n'],
                          'challenger_source_bars': recent.get('source_bars'),
                          'independent_chart_acceptance': packet['independent_chart_acceptance']}))
    except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError, EOFError, BadZipFile, compression_error):
        print('WEI-002 replay stopped: archive, official calendar evidence, or private output is invalid.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
