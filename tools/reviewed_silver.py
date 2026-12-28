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


def acquisition_stamp(private, through):
    """Verify the sealed source increment, without projecting a legacy schedule."""
    from hbe_v6.wei_publication import validate_publication, timestamp
    from tools.refresh_wei_silver_incremental import STATE,SEED,_read_ledger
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
    return validated.isoformat()
