"""Project the approved V6 timing artifact onto reviewed provider sessions for Apps Script."""
from __future__ import annotations

import argparse
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo


EASTERN = ZoneInfo('America/New_York')
UTC = timezone.utc
DAY = timedelta(days=1)
WEEK = 7 * DAY
SOURCE = Path(__file__).resolve().parents[1] / 'src' / '34_WeeklyExtremeWatchPublication.gs'
OFFICIAL = {'bls.gov', 'www.bls.gov', 'bea.gov', 'www.bea.gov', 'federalreserve.gov', 'www.federalreserve.gov'}


def utc_iso(stamp):
    return stamp.astimezone(UTC).isoformat(timespec='seconds').replace('+00:00', 'Z')


def eastern_clock(day, minute):
    """Never invent a DST-gap hour or pick an ambiguous fold for a notification."""
    local = datetime.combine(day, time.min) + timedelta(minutes=minute)
    first, second = (local.replace(tzinfo=EASTERN, fold=n) for n in (0, 1))
    restored = first.astimezone(UTC).astimezone(EASTERN).replace(tzinfo=None)
    return first if first.utcoffset() == second.utcoffset() and restored == local else None


def week_identity(day):
    """A Sunday quote belongs to the trading week that ends the following Friday."""
    return day + ((4 - day.weekday()) % 7) * DAY


def _nth(year, month, weekday, ordinal):
    first = date(year, month, 1)
    return first + ((weekday - first.weekday()) % 7 + (ordinal - 1) * 7) * DAY


def _observed(day):
    return day - DAY if day.weekday() == 5 else day + DAY if day.weekday() == 6 else day


def holiday_risk(day):
    """Review-required days, never a claim that the book is closed or open."""
    year = day.year
    fixed = {date(year, 1, 1), date(year, 6, 19), date(year, 7, 4), date(year, 12, 24),
             date(year, 12, 25), date(year, 12, 26), date(year, 12, 31), date(year+1, 1, 1)}
    # Western Easter (Gregorian computus); provider exceptions can include Good Friday and Easter Monday.
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    pivot = h + l - 7 * m + 114
    easter = date(year, pivot // 31, pivot % 31 + 1)
    return day in (fixed | {_observed(value) for value in fixed} | {
        easter - 2 * DAY, easter + DAY, _nth(year, 1, 0, 3), _nth(year, 2, 0, 3),
        _nth(year, 5, 0, 1), date(year, 5, 31) - date(year, 5, 31).weekday() * DAY,
        date(year, 8, 31) - date(year, 8, 31).weekday() * DAY,
        _nth(year, 9, 0, 1), _nth(year, 11, 3, 4), _nth(year, 11, 3, 4) + DAY,
    })


def open_provider_window(plan, start, end):
    if not start or not end or end.astimezone(UTC) <= start.astimezone(UTC):
        return False
    start, end = start.astimezone(UTC), end.astimezone(UTC)
    return any(interval.start <= start < end <= interval.end and
               (not holiday_risk(interval.trading_date) or plan.status == 'shortened' and
                interval.trading_date.isoformat() in plan.calendar_source)
               for interval in plan.intervals)


def _shape(day, raw, minutes):
    start = eastern_clock(day, minutes(raw['start']))
    end = eastern_clock(day, minutes(raw['end']))
    return start, end


def _project_events(packet, cutoff, expiry, registry, eligible, timestamp):
    rows = []
    for raw in packet.get('catalysts', ()):
        url = raw.get('source_url', '')
        parsed = urlsplit(url)
        at, verified = timestamp(raw.get('scheduled_at')), timestamp(raw.get('verified_at'))
        label = raw.get('label', '')
        if (not (at and verified and verified <= cutoff < at < expiry) or parsed.scheme != 'https'
            or parsed.netloc not in OFFICIAL or parsed.query or parsed.fragment or not label.isprintable()
            or not 0 < len(label) < 140 or raw.get('status', 'scheduled') != 'scheduled'):
            continue
        local = at.astimezone(EASTERN)
        tag = re.sub(r'[^a-z0-9]+', '-', label.lower()).strip('-')[:55]
        # These are verified U.S. inflation/activity releases. All eight current native
        # eligible pairs or metals include a USD or rates transmission channel.
        impact = 3 if any(value in label.lower() for value in ('fomc', 'payroll', 'consumer price', 'pce')) else 2
        symbols = sorted(set(eligible) & set(packet.get('catalyst_instruments', ())) & set(registry))
        rows.append({'id': f'{tag}|{local.date()}', 'label': label, 'at': utc_iso(at),
                     'localDate': str(local.date()), 'week': str(week_identity(local.date())), 'importance': impact,
                     'symbols': symbols, 'relevance': 'Can reprice USD and rate expectations, challenging a developing weekly extreme.',
                     'officialUrl': url, 'verifiedAt': utc_iso(verified), 'status': 'scheduled'})
    return sorted(rows, key=lambda row: (row['at'], row['id']))


def _pattern(symbol, name, period, side, report_days, primary):
    windows = [{'weekday': row['day'], 'startClock': row['start'], 'endClock': row['end'], 'count': row['count']}
               for row in primary]
    keys = [f"{row['weekday']}:{row['startClock']}:{row['endClock']}" for row in windows]
    return {'symbol': symbol, 'name': name, 'side': side, 'windowKey': '|'.join(sorted(keys)),
            'basis': f"{period['source']} · {period['market']} · rolling-52 · {period['minutes']}min",
            'firstWeek': period['first_week'], 'lastWeek': period['last_week'], 'n': period['n'],
            'dayCount': max(report_days), 'day': ' / '.join(dict.fromkeys(row['weekday'] for row in windows)),
            'windows': windows, 'qualification': 'descriptive'}


def project(canonical_root, reviewed_through):
    sys.path.insert(0, str(canonical_root))
    from hbe_v6.registry import load_registry
    from hbe_v6.wei_fxopen import plan_for_friday
    from hbe_v6.wei_publication import (
        PUBLICATION, SIDES, WEEKDAYS, WINDOW_MAX_AGE_DAYS, minutes, primary_timing, timestamp, validate_publication,
    )
    from tools.build_wei_fxopen_universe import SYMBOLS, fx_week_plan

    asset = PUBLICATION.resolve()
    if not asset.is_relative_to(canonical_root.resolve()) or asset.stat().st_size > 10_000_000:
        raise ValueError('Invalid canonical source checkout.')
    raw = asset.read_bytes()
    packet = validate_publication(json.loads(raw))
    cutoff = timestamp(packet['as_of_utc'])
    local_start = cutoff.astimezone(EASTERN).date()
    if not local_start < reviewed_through <= local_start + 14 * DAY:
        raise ValueError('Specify a verified provider calendar horizon within fourteen days of publication.')
    registry = load_registry()
    window_rows, patterns = [], []
    symbols = []
    for symbol, record in sorted(packet['instruments'].items(), key=lambda p: (p[0] != 'XAGUSD', p[0])):
        if symbol not in registry or record.get('context_only') or symbol not in (set(SYMBOLS) | {'XAGUSD'}):
            continue
        period = record['periods'].get('52')
        if not period or period['n'] != 52 or period['elapsed'] != 52 or not period['source'].startswith('FXOpen Marginal · '):
            continue
        expires_day = date.fromisoformat(period['last_week']) + (WINDOW_MAX_AGE_DAYS+1) * DAY
        series_expiry = eastern_clock(expires_day, 0)
        if not series_expiry or series_expiry <= cutoff:
            continue
        name = registry[symbol].name
        symbols.append(symbol)
        relevant = {side: period['extremes'][side] for side in SIDES}
        for side, stats in relevant.items():
            primary = primary_timing(stats)
            patterns.append(_pattern(symbol, name, period, side, stats['days'], primary))
            keys = {(row['day'], row['start'], row['end']) for row in primary}
            additions = [row for row in stats['joint'] if (row['day'], row['start'], row['end']) not in keys]
            for role, source_rows in (('primary', primary), ('secondary', additions)):
                for row in source_rows:
                    if row['count'] < 2:
                        continue
                    for elapsed in range((reviewed_through - local_start).days + 1):
                        day = local_start + elapsed * DAY
                        if WEEKDAYS[day.weekday()] != row['day']:
                            continue
                        start, end = _shape(day, row, minutes)
                        if not start or not end or start.astimezone(UTC) <= cutoff or end > series_expiry:
                            continue
                        week = week_identity(day)
                        plan = plan_for_friday(week) if symbol == 'XAGUSD' else fx_week_plan(symbol, week)
                        if not open_provider_window(plan, start, end):
                            continue
                        window_rows.append({'symbol': symbol, 'name': name, 'week': str(week), 'side': side,
                            'role': role, 'start': utc_iso(start), 'end': utc_iso(end), 'localDate': str(day),
                            'weekday': row['day'], 'startClock': row['start'], 'endClock': row['end'],
                            'dayCount': stats['days'][day.weekday()], 'count': row['count'], 'n': period['n'],
                            'watchClass': 'historical', 'source': period['source']})
    # Date horizon is intentionally bounded; no replay or silent recurring assumptions.
    expiry = min(eastern_clock(reviewed_through + DAY, 0), cutoff + 15 * DAY)
    if not window_rows or not any(row['symbol'] == 'XAGUSD' and row['role'] == 'primary' for row in window_rows):
        raise ValueError('No verified Silver primary windows occur within the reviewed provider horizon.')
    return {'schema': 'harmonexus.wei.watch.v1', 'publishedAt': utc_iso(cutoff), 'validUntil': utc_iso(expiry),
            'sourceSha256': hashlib.sha256(raw).hexdigest(),
            'windows': sorted(window_rows, key=lambda row: (row['start'], row['symbol'] != 'XAGUSD', row['symbol'], row['side'])),
            'events': _project_events(packet, cutoff, expiry, registry, symbols, timestamp), 'patterns': patterns}


def generated_source(packet):
    return ('// Generated by tools/generate-wei-watch-source.py; price-free, review-bounded evidence.\n'
            'function hxWeiWatchPublication_() {\n  return ' +
            json.dumps(packet, ensure_ascii=True, separators=(',', ':'), allow_nan=False) + ';\n}\n')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--canonical-root', required=True, type=Path)
    parser.add_argument('--session-reviewed-through', required=True, type=date.fromisoformat)
    output = parser.add_mutually_exclusive_group(required=True)
    output.add_argument('--write', action='store_true')
    output.add_argument('--check', action='store_true')
    output.add_argument('--summary', action='store_true')
    output.add_argument('--dashboard-json', action='store_true', help='Write only the derived dashboard schedule.')
    args = parser.parse_args(argv)
    try:
        packet = project(args.canonical_root.resolve(), args.session_reviewed_through)
        generated = generated_source(packet)
        dashboard = args.canonical_root.resolve() / 'data' / 'research' / 'weekly-extreme-watch-schedule.json'
        schedule = json.dumps(packet, ensure_ascii=True, separators=(',', ':'), allow_nan=False) + '\n'
        if args.dashboard_json:
            dashboard.write_text(schedule, encoding='ascii', newline='\n')
        if args.write:
            SOURCE.write_text(generated, encoding='ascii', newline='\n')
        if args.check and SOURCE.read_text(encoding='ascii') != generated:
            raise ValueError('Generated source differs from the approved publication.')
        if args.check and dashboard.exists() and dashboard.read_text(encoding='ascii') != schedule:
            raise ValueError('Dashboard schedule differs from the Apps Script projection.')
        print(f"Canonical watch publication: {len(packet['windows'])} dated windows, {len(packet['patterns'])} profiles; expires {packet['validUntil']}.")
        return 0
    except (OSError, TypeError, ValueError, KeyError, ImportError) as exc:
        print(f'Could not project reviewed weekly extreme evidence ({type(exc).__name__}).', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
