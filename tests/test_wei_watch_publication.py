"""Canonical provenance, reviewed source horizon, and Eastern session projection."""
from datetime import date, timedelta, timezone
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('wei_watch_generator', ROOT / 'tools' / 'generate-wei-watch-source.py')
GEN = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(GEN)
CANONICAL = Path(os.environ.get('HBE_WEI_CANONICAL_ROOT', ROOT.parent / 'wei-001')).resolve()
REVIEW_END = date(2026, 12, 18)


def test_dst_rules_reject_missing_or_ambiguous_times_and_keep_sunday_offset():
    assert GEN.eastern_clock(date(2026, 3, 8), 150) is None
    assert GEN.eastern_clock(date(2026, 11, 1), 90) is None
    assert GEN.eastern_clock(date(2026, 3, 8), 18*60).utcoffset() == timedelta(hours=-4)
    assert GEN.eastern_clock(date(2026, 11, 1), 18*60).utcoffset() == timedelta(hours=-5)
    assert GEN.week_identity(date(2026, 12, 13)) == REVIEW_END


def test_closed_and_unverified_holiday_sessions_fail_closed_but_dated_shortened_can_qualify():
    holiday = date(2026, 12, 25)
    local = lambda hour: GEN.eastern_clock(holiday,hour*60)
    interval = SimpleNamespace(start=local(0).astimezone(timezone.utc), end=local(13).astimezone(timezone.utc),
                               trading_date=holiday)
    plan = SimpleNamespace(status='regular',calendar_source='ordinary hours only',intervals=(interval,))
    assert GEN.holiday_risk(holiday)
    assert not GEN.open_provider_window(plan,local(10),local(11))
    plan.status, plan.calendar_source = 'shortened', 'Verified broker hours, 2026-12-25'
    assert GEN.open_provider_window(plan,local(10),local(11))
    assert not GEN.open_provider_window(plan,local(12),local(14))
    plan.intervals = ()
    assert not GEN.open_provider_window(plan,local(10),local(11))


@pytest.mark.skipif(not (CANONICAL / 'data/research/weekly-extreme-intelligence.json').is_file(), reason='Canonical V6 checkout not supplied')
def test_real_source_parity_eligible_symbols_and_verified_horizon():
    packet=GEN.project(CANONICAL,REVIEW_END)
    assert packet['validUntil']=='2026-12-19T05:00:00Z'
    assert GEN.SOURCE.read_text(encoding='ascii')==GEN.generated_source(packet)
    assert {x['symbol'] for x in packet['windows']}=={'XAGUSD','GOLD','EURUSD','GBPUSD','EURJPY','USDJPY','GBPJPY','USDDKK'}
    silver=[(x['side'],x['start'],x['count'],x['dayCount'],x['n']) for x in packet['windows']
            if x['symbol']=='XAGUSD' and x['role']=='primary']
    assert silver==[('high','2026-12-18T15:00:00Z',3,13,52),('high','2026-12-18T21:00:00Z',3,13,52),
                    ('low','2026-12-18T21:00:00Z',3,13,52)]
    assert [(x['side'],x['start'],x['count']) for x in packet['windows'] if x['symbol']=='XAGUSD' and x['role']=='secondary']==[
        ('high','2026-12-13T23:00:00Z',4),('low','2026-12-13T23:00:00Z',6)]
    assert packet['events'][0]['at']=='2026-12-15T13:30:00Z'
    assert all(x['start']<packet['validUntil'] for x in packet['windows'])
    with pytest.raises(ValueError,match='fourteen days'):
        GEN.project(CANONICAL,date(2027,1,1))
