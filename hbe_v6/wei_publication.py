"""One read-only weekly-extreme publication for V6 and both briefing previews."""
from __future__ import annotations

from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from pathlib import Path
import hashlib
import json
import re
from urllib.parse import urlsplit

from .weekly_extremes import EASTERN


PUBLICATION = Path(__file__).resolve().parents[1] / 'data' / 'research' / 'weekly-extreme-intelligence.json'
REVIEWED_SCHEDULE = PUBLICATION.with_name('weekly-extreme-watch-schedule.json')
SCHEMA = 'harmonexus.wei.publication.v1'
WEEKDAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
PERIODS = {'52': 'Latest 52 completed weeks', '26': 'Latest 26 completed weeks', '13': 'Latest 13 completed weeks',
           'all': 'Long-term historical cohort'}
SIDES = ('high', 'low')
WINDOW_MAX_AGE_DAYS = 14  # A dated descriptive sample may remain readable after watches are withheld.
_CLOCK = re.compile(r'(?:[01]\d|2[0-3]):[0-5]\d|24:00')
_ID = re.compile(r'[A-Z][A-Z0-9]{1,15}')
_OFFICIAL = {'www.bls.gov', 'www.bea.gov', 'www.federalreserve.gov', 'bls.gov', 'bea.gov', 'federalreserve.gov'}


def timestamp(value):
    try:
        parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
        return parsed if isinstance(parsed, datetime) and parsed.utcoffset() is not None else None
    except (ValueError, OverflowError):
        return None


def minutes(value):
    if not isinstance(value, str) or not _CLOCK.fullmatch(value):
        raise ValueError('Invalid Eastern clock label.')
    hour, minute = map(int, value.split(':'))
    return hour * 60 + minute


def label_clock(value):
    return f'{value // 60:02d}:{value % 60:02d}'


def _integer(value, low=0, high=900):
    return type(value) is int and low <= value <= high


def _window_valid(row, n, day_counts):
    if not isinstance(row, Mapping):
        return False
    try:
        day = WEEKDAYS.index(row['day'])
        start, end = minutes(row['start']), minutes(row['end'])
        return (0 <= start < end <= 1440 and _integer(row['count'], 1, day_counts[day]) and row['count'] <= n)
    except (TypeError, ValueError, KeyError):
        return False


def _period_valid(period):
    if not isinstance(period, Mapping):
        return False
    n = period.get('n')
    cadence = period.get('minutes')
    if (not _integer(n, 1) or not _integer(period.get('elapsed'), n) or cadence not in (1, 5, 15, 30, 60)
        or not all(isinstance(period.get(key), str) and period[key].strip() for key in ('source', 'market'))):
        return False
    try:
        first, last = date.fromisoformat(period['first_week']), date.fromisoformat(period['last_week'])
        if first > last:
            return False
        for side in SIDES:
            stats = period['extremes'][side]
            days = stats['days']
            if len(days) != 7 or not all(_integer(x, 0, n) for x in days) or sum(days) != n:
                return False
            for name in ('primary', 'joint', 'secondary'):
                rows = stats.get(name, [])
                if not isinstance(rows, list) or len(rows) > 168 or not all(_window_valid(row, n, days) for row in rows):
                    return False
            maps = stats.get('maps')
            if not isinstance(maps, Mapping) or '60' not in maps or set(maps) - {'60', '30', '15'}:
                return False
            for key, cells in maps.items():
                resolution = int(key)
                occupied = set()
                totals = [0] * 7
                if not isinstance(cells, list) or len(cells) > 7 * 1440 // resolution or resolution < cadence:
                    return False
                for d, m, count, exposed in cells:
                    if (not _integer(d, 0, 6) or not _integer(m, 0, 1439) or m % resolution or (d, m) in occupied
                        or not _integer(count, 0, n) or (exposed is not None and not _integer(exposed, 1, n))
                        or (exposed is not None and count > exposed) or (exposed is None and count == 0)):
                        return False
                    occupied.add((d, m))
                    totals[d] += count
                if totals != days:
                    return False
            hourly = {(d, m): count for d, m, count, _ in maps['60'] if count}
            top_days = {day for day, count in enumerate(days) if count == max(days)}
            top_hours = {day: max(c for (d, _), c in hourly.items() if d == day) for day in top_days}
            winners = {(d, m) for (d, m), c in hourly.items() if d in top_days and c == top_hours[d]}
            joint_winners = {key for key, count in hourly.items() if count == max(hourly.values())}
            for kind, expected in (('primary', winners), ('joint', joint_winners)):
                seen = set()
                for row in stats[kind]:
                    key = WEEKDAYS.index(row['day']), minutes(row['start'])
                    if key in seen or minutes(row['end']) - key[1] != 60 or hourly.get(key) != row['count']:
                        return False
                    seen.add(key)
                if seen != expected:
                    return False
    except (ValueError, TypeError, KeyError, IndexError):
        return False
    return True


def validate_publication(packet):
    if not isinstance(packet, Mapping) or packet.get('schema') != SCHEMA or timestamp(packet.get('as_of_utc')) is None:
        raise ValueError('Unknown weekly-extreme publication version or timestamp.')
    records = packet.get('instruments')
    if not isinstance(records, Mapping) or len(records) > 40:
        raise ValueError('Invalid weekly-extreme instrument collection.')
    cutoff = timestamp(packet['as_of_utc']).astimezone(EASTERN).date()
    for key, row in records.items():
        if (not isinstance(key, str) or not _ID.fullmatch(key) or not isinstance(row, Mapping)
            or not isinstance(row.get('periods'), Mapping) or not row['periods']
            or set(row['periods']) - set(PERIODS) or row.get('default') not in row['periods']
            or not all(_period_valid(period) and date.fromisoformat(period['last_week']) <= cutoff
                       for period in row['periods'].values())):
            raise ValueError('An instrument has unverified weekly counts, timing or provenance.')
    return packet


@lru_cache(maxsize=1)
def load_publication():
    try:
        if PUBLICATION.stat().st_size > 10_000_000:
            raise ValueError('Publication exceeds its read-only size ceiling.')
        return validate_publication(json.loads(PUBLICATION.read_text(encoding='utf-8')))
    except (OSError, ValueError, TypeError):
        # Never substitute demo values for bad or absent research.
        return {'schema': SCHEMA, 'as_of_utc': None, 'instruments': {}, 'catalysts': []}


_renewed=ContextVar('renewed_silver',default=None)


def bind_week(runtime):
    """Pin this render only. Never change the cached archive or other sessions."""
    _renewed.set(None)
    if not isinstance(runtime,dict) or not runtime.get('wsai_release'):
        return None
    from .workspace_structural import current
    delta=(current(runtime) or {}).get('edition')
    if not delta or not delta.get('absolute'):
        return None
    try:
        v=delta['absolute']
        plan=v['schedule']
        first,end=(timestamp(plan[k]) for k in ('publishedAt','validUntil'))
        if (plan['schema']!='harmonexus.wei.watch.v1' or not first or not end or
                not first<end<=first+timedelta(days=16) or
                not re.fullmatch('[a-f0-9]{64}',plan['sourceSha256']) or
                set(v['periods'])!={'13','26','52'} or
                any(p['last_week']!=delta['through'] or p['n']!=int(n) or p['elapsed']!=int(n)
                    for n,p in v['periods'].items())):
            return None
        catalog=load_publication()
        old=catalog['instruments']['XAGUSD']
        row={**old,'periods':{**old['periods'],**v['periods']},'default':'52',
             **{key:v[key] for key in ('packet_sha256','regular_high_days','evidence')}}
        packet=validate_publication({**catalog,'as_of_utc':plan['publishedAt'],'instruments':{'XAGUSD':row}})
        for w in plan['windows']:
            if not _reviewed_row_ok(packet,first,end,w) or not any(
                    s['holidayReviewed'] is True and s['closed'] is False and
                    timestamp(s['open'])<=timestamp(w['start'])<timestamp(w['end'])<=timestamp(s['close'])
                    for s in delta['sessions']):
                return None
        _renewed.set((packet,plan))
        return delta
    except (AttributeError,KeyError,IndexError,ValueError,TypeError,OverflowError):
        return None


def weekly_extreme(symbol, *, as_of=None, publication=None):
    packet = load_publication() if publication is None else publication
    if symbol=='XAGUSD' and publication is None and _renewed.get():
        packet=_renewed.get()[0]
    if as_of is not None:
        observed, now = timestamp(packet.get('as_of_utc')), timestamp(as_of)
        if observed is None or now is None or observed > now:
            return None
    return packet.get('instruments', {}).get(symbol)


def selected_period(record):
    return record['periods'][record['default']]


def primary_days(stats):
    top = max(stats['days'], default=0)
    return tuple(day for day, count in zip(WEEKDAYS, stats['days']) if count and count == top)


def primary_timing(stats):
    wanted = primary_days(stats)
    return tuple(row for row in stats['primary'] if row['day'] in wanted)


def window_text(rows, *, include_day=False):
    return ' / '.join((f"{row['day']} " if include_day else '') + f"{row['start']}–{row['end']}" for row in rows) or 'No supported hour'


def share(count, n):
    return 'Unavailable' if not n else f'{count}/{n} ({100 * count / n:.1f}%)'


def catalyst_context(symbol, as_of, catalysts=(), *, publication=None):
    """Use confirmed V6 calendar rows first, then independent dated official releases."""
    now = timestamp(as_of)
    if now is None:
        return ()
    known = load_publication() if publication is None else publication
    scoped = known.get('catalyst_instruments', [])
    fallback = known.get('catalysts', ()) if symbol in scoped else ()
    if symbol=='XAGUSD' and publication is None and _renewed.get():
        fallback=(*fallback, dict(label='FOMC meeting minutes',scheduled_at='2026-12-30T14:00:00-05:00',
                  verified_at='2026-12-27T16:37:00Z',source_url='https://www.federalreserve.gov/newsevents/2026-december.htm'))
    output = {}
    for candidates, packaged in ((catalysts, False), (fallback, True)):
        for item in candidates:
            if isinstance(item, Mapping):
                label, at = item.get('label'), timestamp(item.get('scheduled_at'))
                status, source = item.get('status', 'scheduled'), item.get('source_url', '')
                verified = timestamp(item.get('verified_at'))
            else:
                label, at = getattr(item, 'label', None), timestamp(getattr(item, 'at', None))
                status, source, verified = getattr(item, 'status', None), '', None
            if (not isinstance(label, str) or not label.strip() or len(label) > 125 or not label.isprintable()
                or not at or not now < at <= now + timedelta(days=15) or status != 'scheduled'):
                continue
            parsed = urlsplit(source) if isinstance(source, str) else None
            official = bool(parsed and parsed.scheme == 'https' and parsed.netloc in _OFFICIAL and not parsed.query and not parsed.fragment)
            if packaged and (not official or not verified or verified > now):
                continue
            lower = label.casefold()
            family = ('ppi' if 'producer price' in lower or re.search(r'\bppi\b', lower) else
                      'pce' if 'personal income' in lower or 'pce' in lower else 'gdp' if 'gdp' in lower else lower)
            output.setdefault((at, family), (label, at.astimezone(EASTERN), source if official else ''))
    return tuple(sorted(output.values(), key=lambda value: (value[1], value[0])))


@dataclass(frozen=True)
class WatchWindow:
    symbol: str
    side: str
    start: datetime
    end: datetime
    count: int
    denominator: int
    status: str
    role: str
    delivery: str = 'Notification disabled'


@lru_cache(maxsize=1)
def load_reviewed_schedule():
    """Exact source-parity gate for the same dated schedule compiled into Apps Script."""
    try:
        if REVIEWED_SCHEDULE.stat().st_size > 500_000 or PUBLICATION.stat().st_size > 10_000_000:
            return {}
        shared = json.loads(REVIEWED_SCHEDULE.read_text(encoding='utf-8'))
        a, b = (timestamp(shared.get(key)) for key in ('publishedAt', 'validUntil'))
        raw = load_publication()
        if (shared.get('schema') != 'harmonexus.wei.watch.v1' or not a or not b or not a < b <= a+timedelta(days=16)
            or a != timestamp(raw.get('as_of_utc')) or not isinstance(shared.get('windows'), list)
            or len(shared['windows']) > 500 or
            shared.get('sourceSha256') != hashlib.sha256(PUBLICATION.read_bytes()).hexdigest()):
            return {}
        for item in shared['windows']:
            if not _reviewed_row_ok(raw, a, b, item):
                return {}
        return shared
    except (AttributeError, IndexError, KeyError, OSError, TypeError, ValueError):
        return {}


def _reviewed_row_ok(packet, first, end, item):
    record = packet['instruments'].get(item['symbol'])
    if not record or record.get('context_only') or item['watchClass'] != 'historical' or item['side'] not in SIDES:
        return False
    period = selected_period(record)
    stats = period['extremes'][item['side']]
    if item['role'] == 'primary':
        windows = primary_timing(stats)
    elif item['role'] == 'secondary':
        windows = stats['joint']
    else:
        return False
    a, b = timestamp(item['start']), timestamp(item['end'])
    if not a or not b or not first <= a < b <= end:
        return False
    local = a.astimezone(EASTERN)
    week_end = local.date() + timedelta(days=(4-local.weekday())%7)
    stop = b.astimezone(EASTERN)
    clock_end = '24:00' if stop.date() > local.date() else stop.strftime('%H:%M')
    return (local.date().isoformat() == item['localDate'] and week_end.isoformat() == item['week']
            and WEEKDAYS[local.weekday()] == item['weekday'] and local.strftime('%H:%M') == item['startClock']
            and clock_end == item['endClock'] and 2 <= item['count'] <= item['dayCount'] <= item['n']
            and item['n'] == period['n'] and item['source'] == period['source'] and item['dayCount'] == stats['days'][local.weekday()]
            and any((r['day'], r['start'], r['end'], r['count']) ==
                    (item['weekday'], item['startClock'], item['endClock'], item['count']) for r in windows))


def reviewed_watches(symbol, now, *, include_secondary=False, include_passed=False):
    now = timestamp(now)
    plan = _renewed.get()[1] if symbol=='XAGUSD' and _renewed.get() else load_reviewed_schedule()
    if not now or not plan or not timestamp(plan['publishedAt']) <= now < timestamp(plan['validUntil']):
        return ()
    upcoming = []
    for item in plan['windows']:
        if item['symbol'] != symbol or (item['role'] == 'secondary' and not include_secondary):
            continue
        start, end = (timestamp(item[key]).astimezone(EASTERN) for key in ('start', 'end'))
        if now >= end and not include_passed:
            continue
        state = 'Window passed' if end <= now else 'Currently developing' if start <= now else 'Upcoming'
        role = 'Primary' if item['role'] == 'primary' else 'Optional secondary'
        due = (start.astimezone(timezone.utc)-timedelta(minutes=60)).astimezone(EASTERN)
        delivery = f'{due:%a %H:%M} ET (default)' if item['role'] == 'primary' else f'{due:%a %H:%M} ET if enabled'
        upcoming.append(WatchWindow(symbol, item['side'], start, end, item['count'], item['n'], state, role, delivery))
    return tuple(sorted(upcoming, key=lambda row: (row.start, row.side)))


def _shape(now, row):
    local = now.astimezone(EASTERN)
    day = local.date() + timedelta(days=(WEEKDAYS.index(row['day']) - local.weekday()) % 7)
    return datetime.combine(day, time.min, EASTERN) + timedelta(minutes=minutes(row['start']))


def watches(symbol, now, *, publication=None, include_passed=False):
    now = timestamp(now)
    if now is None or not (record := weekly_extreme(symbol, as_of=now, publication=publication)):
        return ()
    period = selected_period(record)
    age = (now.astimezone(EASTERN).date() - date.fromisoformat(period['last_week'])).days
    if (age < 0 or age > WINDOW_MAX_AGE_DAYS or record.get('context_only') or period['n'] < 13
        or period['n'] != period['elapsed'] or record['default'] == 'all'):
        return ()
    output = {}
    for side in SIDES:
        stats = period['extremes'][side]
        picks = [(row, 'Primary weekday') for row in primary_timing(stats)] + [(row, 'Strongest joint hour') for row in stats['joint']]
        for row, role in picks:
            if row['count'] < 2:
                continue  # A sole observation in an hour is not an upcoming concentration.
            start = _shape(now, row)
            span = timedelta(minutes=minutes(row['end']) - minutes(row['start']))
            if start - timedelta(days=7) <= now < start - timedelta(days=7) + span:
                start -= timedelta(days=7)
            if start + span <= now:
                start += timedelta(days=7)
            dates = (start - timedelta(days=7), start) if include_passed else (start,)
            for begin in dates:
                finish = begin + span
                state = 'Window passed' if finish <= now else 'Currently developing' if begin <= now else 'Upcoming'
                output.setdefault((side, begin, finish), WatchWindow(symbol, side, begin, finish, row['count'], period['n'], state, role))
    return tuple(sorted(output.values(), key=lambda row: (row.start, row.side)))


def briefing_lines(symbol='XAGUSD', *, as_of, catalysts=()):
    """Passive context only; does not create, requeue, or mark a notification."""
    record = weekly_extreme(symbol, as_of=as_of)
    if not record:
        return ()
    period = selected_period(record)
    lines = []
    for side in SIDES:
        stats = period['extremes'][side]
        picks = primary_timing(stats)
        days = primary_days(stats)
        if not picks:
            continue
        times = window_text(picks, include_day=len(days) > 1)
        lines.append(f"{side.title()}: {' / '.join(days)} | {times} ET")
    if next_row := next(iter(reviewed_watches(symbol, as_of)), None):
        lines.append(f"Next watch: {next_row.start:%a %b %d %H:%M}–{next_row.end:%H:%M} ET (historical)")
    if lines and (events := catalyst_context(symbol, as_of, catalysts)):
        title, at, _ = events[0]
        lines.append(f'Catalyst: {at:%a %b %d %H:%M} ET | {title}')
    return tuple(lines)
