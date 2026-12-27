"""Only FXOpen XAGUSD bid. Provider notices are evidence, not general exchange calendars."""
from datetime import date, datetime, timedelta
from pathlib import Path
import json


def reviewed(calendar):
    from hbe_v6.wei_fxopen import EXCEPTION_HOURS, ExceptionHours
    rules = {}
    for row in calendar:
        notice = row['notice']
        if not notice.startswith('en/news/') or not all(c.isalnum() or c in '-/' for c in notice):
            raise ValueError('Not an FXOpen notice')
        for iso, close in row['firstAbsentHourET'].items():
            d = date.fromisoformat(iso)
            if (d.weekday()>=5 or d in rules or date.fromisoformat(row['issued'])>d
                    or (close is not None and (type(close)!=int or not 0<close<=17))):
                raise ValueError('Invalid reviewed session')
            rule = ExceptionHours(close,notice,'XAGUSD reviewed H1 boundary')
            if d in EXCEPTION_HOURS and EXCEPTION_HOURS[d]!=rule:
                raise ValueError('Conflicting FXOpen session')
            rules[d] = rule
    EXCEPTION_HOURS.update(rules)
    return rules


def load_calendar():
    return reviewed(json.loads(Path(__file__).with_name('silver_sessions.json').read_bytes()))


def acquire(now):
    from tools.refresh_wei_silver_incremental import refresh,last_closed_friday,SETTLEMENT_MARGIN
    load_calendar()
    # The underlying runner still rejects every flagged day without an explicit rule
    # and requires exact native H1 / D1 / W1 reconciliation.
    return refresh(now,fetch_new=True,session_reviewed_through=last_closed_friday(now-SETTLEMENT_MARGIN))


def absolute_packet(private, through, sessions):
    """Project only the reconciled silver increment. The separate long archive stays in V6."""
    from hbe_v6.wei_publication import validate_publication, primary_timing, timestamp, _reviewed_row_ok
    from hbe_v6.weekly_extremes import EASTERN
    from tools.refresh_wei_silver_incremental import STATE,SEED,_read_ledger
    from hashlib import sha256
    from datetime import timezone, time
    path=private/STATE/'candidates'/f'weekly-extreme-intelligence-{through}.json'
    if path.resolve()!=path:
        raise ValueError('Invalid candidate path')
    raw=path.read_bytes()
    packet=validate_publication(json.loads(raw))
    row=packet['instruments']['XAGUSD']
    sample=row['periods']['52']
    _,_,_,head,validated=_read_ledger(private,SEED)
    if (row['packet_sha256']!=head or validated!=timestamp(packet['as_of_utc'])
            or sample['last_week']!=str(through) or sample['n']!=52 or sample['elapsed']!=52
            or row['context_only'] or not sample['source'].startswith('FXOpen Marginal · ')):
        raise ValueError('Weekly series mismatch')
    first=datetime.combine(through, time(17), EASTERN)
    until=datetime.combine(through+timedelta(days=7),time(17),EASTERN)
    iso=lambda t:t.astimezone(timezone.utc).isoformat(timespec='seconds').replace('+00:00','Z')
    windows,patterns=[],[]
    for side,stats in sample['extremes'].items():
        primary=primary_timing(stats)
        cells=[dict(weekday=r['day'],startClock=r['start'],endClock=r['end'],count=r['count']) for r in primary]
        patterns.append(dict(symbol='XAGUSD',name='Silver',side=side,qualification='descriptive',
            windowKey='|'.join(sorted(f"{r['day']}:{r['start']}:{r['end']}" for r in primary)),
            basis=f"{sample['source']} · {sample['market']} · rolling-52 · {sample['minutes']}min",
            firstWeek=sample['first_week'],lastWeek=str(through),n=52,dayCount=max(stats['days']),
            day=' / '.join(dict.fromkeys(r['day'] for r in primary)),windows=cells))
        keys={(r['day'],r['start'],r['end']) for r in primary}
        for r in [*primary,*(j for j in stats['joint'] if (j['day'],j['start'],j['end']) not in keys)]:
            if r['count']<2:
                continue
            from hbe_v6.wei_publication import WEEKDAYS,minutes
            day=through+timedelta(days=(WEEKDAYS.index(r['day'])-4)%7 or 7)
            midnight=datetime.combine(day,time.min,EASTERN)
            a,b=[midnight+timedelta(minutes=minutes(r[k])) for k in ('start','end')]
            if a.utcoffset()!=b.utcoffset() or not any(timestamp(s['open'])<=a<b<=timestamp(s['close']) for s in sessions):
                continue
            item=dict(symbol='XAGUSD',name='Silver',side=side,role='primary' if r in primary else 'secondary',
                start=iso(a),end=iso(b),weekday=r['day'],localDate=str(day),week=str(through+timedelta(days=7)),
                startClock=r['start'],endClock=r['end'],watchClass='historical',source=sample['source'],
                dayCount=stats['days'][day.weekday()],count=r['count'],n=52)
            if not _reviewed_row_ok(packet,first,until,item):
                raise ValueError('Unverified absolute timing')
            windows.append(item)
    schedule=dict(schema='harmonexus.wei.watch.v1',publishedAt=iso(validated),validUntil=iso(until),
        sourceSha256=sha256(raw).hexdigest(),patterns=patterns,events=[],
        windows=sorted((x for x in windows if timestamp(x['start'])>validated),key=lambda r:r['start']))
    return dict(schedule=schedule,periods={k:row['periods'][k] for k in ('13','26','52')},
                evidence=row['evidence'],regular_high_days=row['regular_high_days'],packet_sha256=head)
