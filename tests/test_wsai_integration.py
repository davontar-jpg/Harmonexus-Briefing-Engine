"""No network, production workbook, scheduled processes or notifications."""
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from hbe_v6 import terminal_source
from hbe_v6 import workspace_structural as ui

DATA = ui.publication()
ROWS = DATA['book']['instruments']
AG = ROWS['XAGUSD']
NOW = datetime(2026,12,18,19,tzinfo=ui.ET)
ENTRY = Path(__file__).resolve().parents[1] / 'v6_terminal.py'


def test_evening_rotation_requires_the_following_approved_session():
    now=datetime(2026,12,21,19,tzinfo=ui.ET)
    state=dict(long='balance',as_of=now.isoformat())
    session=dict(open='2026-12-21T18:00:00-05:00',close='2026-12-22T17:00:00-05:00',
                 closed=False,holidayReviewed=True)
    row={**AG,'approvedSessions':[session]}
    assert 'Mon Dec 21' in ui.inspection(row,state,now)
    session['holidayReviewed']=False
    assert ui.inspection(row,state,now)=='No reviewed window'


def test_projection_matches_private_source_where_available():
    if not (ENTRY.parent/'wsai/acceptance2.py').exists():
        pytest.skip('Private research package lives only on the research workstation')
    from wsai.acceptance2 import PATH, SHA, read
    if not PATH.exists():
        pytest.skip('No private artifact in this checkout')
    assert ui.SOURCE == SHA
    doc=read(PATH,SHA)
    assert doc['schema']==DATA['book']['version']
    assert set(ROWS)==set(doc['instruments'])
    for symbol,row in ROWS.items():
        raw=doc['instruments'][symbol]
        assert row['status']==raw['status']
        if row['status']=='unavailable':
            assert 'patterns' not in row
            continue
        for h in ui.HORIZONS:
            for side in ui.SIDES:
                for level in ('primary','secondary'):
                    v=row['patterns'][h][side][level]
                    x=raw[side]['horizons'][h][level]
                    if not x:
                        assert v is None
                        continue
                    assert (v['day'],v['start'],v['weeks'],v['exposed'])==(
                        x['day'],x['start_et'],x['eligible_weeks'],x['regime_weeks'])
                    for name in ['gross','post','retracement','retained']:
                        assert x['typical'][name]==v[name]
                    if symbol!='XAGUSD' or h!='24h':
                        assert v['duration']==x['first_run']['median_completed_hours']


def test_silver_scope_and_evidence():
    html=ui.summary(AG,'24h',AG['snapshot'],False,NOW,[])
    for text in ('2,795 pts','1,082 pts','10 h','888 pts','11 of 31','4,120 pts','2,271 pts',
                 '18 h','1,705 pts','4 of 13','Exploratory','1,646 pts','2,170 pts','archived scenario only'):
        assert text in html
    assert '4,034 pts' in ui.summary(AG,'5',{},False,NOW,[])
    assert ui.window(AG['balance']['lower'])=='Monday · 20:00–00:00 ET'
    assert DATA['delays']==dict(rejection=60,displacement=180,structure_break=240,confirmation=247.5)
    assert len(DATA['charts'])==5
    for x in DATA['charts'].values():
        assert len(ui.exhibit(x).data)==2
        assert any(label=='Origin · retrospective' for _,label in x['marks'])
        assert all(0<=i<len(x['movement']) for i,_ in x['marks'])
    cells=DATA['maps']['XAGUSD']['By horizon']['24h']['bullish']
    matrix=ui.heatmap(cells,'gross',AG).data[0].z
    assert matrix[2][2]==AG['patterns']['24h']['bullish']['primary']['gross']
    assert matrix[0][0] is None
    assert DATA['maps']['XAGUSD']['FXOpen · full']['event_expansion']


def test_only_fresh_same_series_supplies_live_selection():
    sample=dict(provider='FXOpen Marginal',source=ui.SOURCE,symbol='XAGUSD',verified=True,
                long='bearish',as_of=NOW.isoformat(),macro='bullish')
    runtime={'structural_context':{'XAGUSD':sample}}
    state,live=ui.context('XAGUSD',AG,NOW,runtime)
    html=ui.summary(AG,'24h',state,live,NOW,[])
    assert live and html.index('bearish structural origin · applicable')<html.index('bullish structural origin')
    assert not ui.context('XAGUSD',AG,NOW+timedelta(minutes=71),runtime)[1]
    for k,v in [('symbol','EURJPY'),('source','old'),('as_of','invalid'),('verified',False),('provider','other')]:
        runtime['structural_context']['XAGUSD']={**sample,k:v}
        assert not ui.context('XAGUSD',AG,NOW,runtime)[1]
    assert 'Refresh' in ui.inspection(AG,AG['snapshot'],NOW+timedelta(days=4))


@pytest.mark.parametrize('symbol',list(ROWS))
def test_terminal_route(monkeypatch,symbol):
    monkeypatch.setattr(terminal_source,'requested_fixture',lambda:'base')
    app=AppTest.from_file(str(ENTRY),default_timeout=20)
    app.query_params.update(view='instrument',instrument=symbol)
    app.run()
    assert not app.exception
    html=' '.join(e.proto.body for e in app.get('html'))
    assert 'Weekly Structural Anchor Intelligence' in html
    row=ROWS[symbol]
    if row['status']=='unavailable':
        assert any('Insufficient structural evidence' in e.value for e in app.caption)
        assert '<div class="anchors-grid">' not in html
    else:
        assert '<div class="anchors-grid">' in html
        assert 'wsai_h_'+symbol in app.session_state
        for h in ui.HORIZONS:
            out=ui.summary(row,h,{},False,NOW,[])
            for side in ui.SIDES:
                w=row['patterns'][h][side]['primary']
                if w:
                    assert ui.movement(row,w['gross']) in out


def test_directory(monkeypatch):
    monkeypatch.setattr(terminal_source,'requested_fixture',lambda:'base')
    app=AppTest.from_file(str(ENTRY),default_timeout=20)
    app.query_params.update(view='structural')
    app.run()
    assert not app.exception
    html=next(e.proto.body for e in app.get('html') if 'Structural origins' in e.proto.body)
    assert html.count('href=')==len(ROWS)==25
    assert html.count('Insufficient structural evidence')==10
    assert html.count('Quote context')==7
    assert 'XAGUSD' in html.split('</a>')[0]
    for sym in ROWS:
        assert 'instrument='+sym+'"' in html


def test_invalid_weekly_revision_never_replaces_sealed_data():
    x=ui.current({'wsai_release':{'Revision':'0'*64,'Payload':'invalid'}})
    assert x['held'] and x['book']==DATA['book']
    assert 'revision' not in DATA['book']['instruments']['XAGUSD']


def test_weekly_binding_is_isolated_and_fails_closed(monkeypatch):
    from hbe_v6 import wei_publication as wei
    original=wei.weekly_extreme('XAGUSD')
    assert wei.bind_week({'wsai_release':{'Revision':'0'*64,'Payload':'bad'}}) is None
    assert wei.weekly_extreme('XAGUSD') is original
    monkeypatch.setattr(ui,'current',lambda runtime:{'edition':{'absolute':{'schedule':{}}}})
    assert wei.bind_week({'wsai_release':{'Revision':'bad'}}) is None
    assert wei.weekly_extreme('XAGUSD') is original
    assert wei.bind_week(None) is None


def test_reviewed_holiday_calendar(monkeypatch):
    from tools.reviewed_silver import reviewed
    from hbe_v6 import wei_fxopen as fx
    import json
    from pathlib import Path
    from datetime import date
    monkeypatch.setattr(fx,'EXCEPTION_HOURS',dict(fx.EXCEPTION_HOURS))
    inputs=json.loads(Path('tools/silver_sessions.json').read_bytes())
    rules=reviewed(inputs)
    assert rules[date(2026,12,24)].first_absent_et==14
    assert rules[date(2027,1,1)].first_absent_et is None
    with pytest.raises(ValueError):
        reviewed(inputs+inputs)


def test_owner_observations_are_derived_and_fail_closed():
    from tools.observed_silver import observe
    from datetime import datetime,timezone
    at=lambda i:datetime.fromtimestamp(i*3600,timezone.utc).isoformat()
    slots=[dict(open=at(i*24),close=at(i*24+23),closed=False,historical=i<20,holidayReviewed=i==20)
           for i in range(21)]
    book=dict(historical=slots[:20],sessions=slots[20:])
    def read(a,b):
        t=[x for x in range(a,b,3600) if x//3600%24!=23]
        return dict(t=t,s='ok',**{key:[v]*len(t) for key,v in zip('ohlcv',[2,3,1,3,10])})
    assert observe(book,481*3600,read)==dict(hours=461,long='bullish',medium='bullish',near='bullish')
    with pytest.raises(ValueError):
        observe(book,481*3600,lambda a,b:read(a+3600,b))


def test_weekly_release_integrity_and_tamper_gate():
    from tools.renew_structural import guard
    from copy import deepcopy
    from datetime import date
    release=dict(base=ui.SOURCE,through=str(date.fromisoformat(DATA['book']['through'])+timedelta(days=7)),
        weeks=AG['weeks']+1,candidates=6910,episodes=699,patterns=deepcopy(AG['patterns']),balance=AG['balance'])
    guard(release,DATA['book'])
    release['patterns']['3']['bearish']['primary']['weeks']=0
    with pytest.raises(ValueError):
        guard(release,DATA['book'])
