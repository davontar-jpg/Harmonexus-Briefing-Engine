from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from zipfile import ZipFile

import pytest

from hbe_v6.weekly_extremes import EASTERN
from tools import build_wei_nonfx_cohorts as index
from tools.check_wei_index_cfd_overlap import HEADER, minute_rows


AS_OF = datetime(2026, 12, 12, 5, tzinfo=timezone.utc)


def fixture_week(ending, *, gap=False, wrong_weekly=False):
    parts = index.plan(ending).intervals
    hours = {int((part.start + timedelta(hours=step)).timestamp()): (10, 10, 10, 10)
             for part in parts for step in range((part.end - part.start) // timedelta(hours=1))}
    days = {stamp - stamp % 86400: (10, 10, 10, 10) for stamp in hours}
    anchor = min(hours) - min(hours) % 86400
    if gap:
        hours.pop(min(hours))
    return {'60': hours, '1D': days, '1W': {anchor: (10, 12, 10, 10) if wrong_weekly else (10, 10, 10, 10)}}


def summarize(native):
    return index.summarize({'instrument': 'US30', 'provider_symbol': '#WS30m',
                            'benchmark': 'Dow Jones 30 Index (DJI)'}, native, 'd' * 64, AS_OF, 1)


def test_schedule_is_a_distinct_index_provider_calendar_and_supports_dst():
    thanksgiving = index.plan(date(2026, 11, 27))
    assert thanksgiving.status == 'shortened'
    assert thanksgiving.intervals[-2].end.astimezone(EASTERN).hour == 13
    assert thanksgiving.intervals[-1].end.astimezone(EASTERN).hour == 14
    assert index.plan(date(2026, 4, 3)).intervals[-1].end.astimezone(EASTERN).hour == 10
    assert index.plan(date(2026, 12, 11)).intervals[0].start.hour == 23
    assert index.plan(date(2026, 9, 4)).intervals[0].start.hour == 22


def test_exact_native_parity_and_cfd_boundary_are_required():
    value = summarize(fixture_week(date(2026, 12, 11)))
    assert value['context_only'] is True
    assert value['source']['market'] == 'Broker index CFD — not cash index'
    assert value['coverage']['qualified'] == 1
    assert value['coverage']['h1'] == 115
    assert value['coverage']['w1'] == 1
    assert value['horizons']['52']['n'] == 1
    assert value['horizons']['52']['sample']['low']['primary_weekdays'] == ['Sunday']


@pytest.mark.parametrize('kind', ['gap', 'wrong_weekly'])
def test_unknown_gaps_and_native_ohlc_conflicts_never_publish_dates(kind):
    value = summarize(fixture_week(date(2026, 12, 11), **{kind: True}))
    assert value['coverage']['qualified'] == 0
    assert value['coverage']['unresolved'] == 1
    assert value['horizons']['52']['n'] == 0
    assert value['horizons']['52']['elapsed_in_ledger'] == 1
    assert value['horizons']['52']['sample']['low']['primary_weekdays'] == []


def test_comparator_preserves_exact_quote_identity_and_converts_the_minute_end():
    target = BytesIO()
    day = date(2026, 12, 11)
    with ZipFile(target, 'w') as archive:
        archive.writestr('111226.txt', HEADER + b'\n'
                         b'NDQUSD,20261211,220000,19,20,18,19\n'
                         b'USXUSD,20261211,220000,99,100,98,99\n')
    [(inst, epoch, (high, low))] = list(minute_rows(target.getvalue(), day))
    assert inst == 'NAS100'
    assert (high, low) == (20, 18)
    assert datetime.fromtimestamp(epoch, EASTERN).strftime('%H:%M') == '15:59'
