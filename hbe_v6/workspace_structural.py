"""Structural origins are descriptive. Never infer them from the dashboard score."""
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
from hashlib import sha256
from html import escape
import json
import zlib
from pathlib import Path
from zoneinfo import ZoneInfo

import plotly.graph_objects as go
import streamlit as st

from .terminal_visual import TOKENS, plotly_terminal_layout
from .wsai_manifest import SOURCE, PUBLICATION

ET = ZoneInfo('America/New_York')
HORIZONS = {'24h':'24H','3':'3D','5':'5D','10':'10D','20':'20D'}
SIDES = ('bullish','bearish')
DAYS = ('Sunday','Monday','Tuesday','Wednesday','Thursday','Friday')
GROUPS = {'aligned':'Continuation','consolidation':'Consolidation','local_reversal':'Local turn',
          'release_window':'Release-hour association','event_expansion':'Event-hour expansion'}
METRICS = {'n':'Observed anchors','gross':'Favorable movement','post':'After confirmation',
           'duration':'Completed run · h','retained':'Retained · %'}


@lru_cache(maxsize=1)
def publication():
    try:
        raw = (Path(__file__).resolve().parents[1]/'data/research/wsai-v6.json').read_bytes()
        if sha256(raw).hexdigest()==PUBLICATION:
            data=json.loads(raw)
            if data['book']['source']==SOURCE and data['book']['predictive'] is False:
                return data
    except (OSError, ValueError, KeyError):
        pass
    return None


def current(runtime):
    """Read the single versioned, derived row in the same quota-batched snapshot."""
    base=publication()
    release=runtime.get('wsai_release') if isinstance(runtime,dict) else None
    if not release or not base:
        return base
    try:
        from .structural_release import decode
        delta=decode(release,base['book'])
        sym='XAGUSD'
        book=base['book']
        r=book['instruments'][sym]
        latest={**r,**{k:delta[k] for k in ('snapshot','balance','patterns','weeks','recent','through')},
                'revision':release['Revision'],'calendarHold':not delta['sessions'],
                'approvedSessions':delta['sessions'],'reviewRequired':delta['reviewRequired']}
        latest.pop('inspection',None)
        maps={**base['maps'][sym],'By horizon':delta['grid']}
        return {**base,'edition':delta,'book':{**book,'instruments':{**book['instruments'],sym:latest}},
                'maps':{**base['maps'],sym:maps}}
    except (TypeError,ValueError,KeyError,AttributeError,IndexError,OverflowError,zlib.error):
        return {**base,'held':True}


def movement(row,value):
    if value is None:
        return '—'
    if 'point' in row:
        n=(Decimal(str(value))/Decimal(str(row['point']))).quantize(Decimal(1),rounding=ROUND_HALF_UP)
        return f'{n:,} pts'
    unit={'index points':'index pts','USD per troy ounce':'USD/oz'}.get(row['unit'],'quote units')
    return f'{value:,.6f}'.rstrip('0').rstrip('.')+' '+unit


def clock(w):
    return f"{w['start']:02d}:00–{w['end']%24:02d}:00 ET"


def window(w):
    return w['day']+' · '+clock(w) if w else 'Not observed'


def context(symbol,row,now,runtime=None):
    live=(runtime or {}).get('structural_context',{}) if isinstance(runtime,dict) else {}
    sample=live.get(symbol) if isinstance(live,dict) else None
    if symbol=='XAGUSD' and isinstance(runtime,dict) and row.get('revision'):
        try:
            sample=json.loads(runtime['wsai_release']['Context'])
        except (ValueError,KeyError,TypeError):
            sample=None
    if (isinstance(sample,dict) and sample.get('verified') is True and sample.get('source')==row.get('revision',SOURCE)
            and sample.get('symbol')==symbol and sample.get('provider')=='FXOpen Marginal'):
        try:
            age=now.astimezone(ZoneInfo('UTC'))-datetime.fromisoformat(sample['as_of'])
            if timedelta(0)<=age<=timedelta(minutes=70) and sample['long'] in ('balance',*SIDES,'mixed'):
                return sample,True
        except (KeyError,TypeError,ValueError):
            pass
    last=row.get('snapshot')
    return (last,False) if last and datetime.fromisoformat(last['as_of'])<=now else ({},False)


def inspection(row,state,now,h='24h'):
    if row.get('calendarHold'):
        return 'Withheld · provider holiday hours unverified'
    trend=state.get('long')
    if trend not in (*SIDES,'balance') or not state.get('as_of'):
        return 'Await verified structure'
    age=now.astimezone(ZoneInfo('UTC'))-datetime.fromisoformat(state['as_of'])
    archive=state==row.get('snapshot')
    if archive and row.get('inspection'):
        start=datetime.fromisoformat(row['inspection']['start']).astimezone(ET)
        if now>=start:
            return 'Refresh regime before inspection'
        end=datetime.fromisoformat(row['inspection']['end']).astimezone(ET)
        return start.strftime('%a %b %d · %H:%M')+'–'+end.strftime('%H:%M ET')+' · archived scenario only'
    if not timedelta(0)<=age<=timedelta(minutes=70):
        return 'Refresh regime before inspection'
    cells=([row['balance'].get(k) for k in ('lower','upper')] if trend=='balance' else
           [row['patterns'][h][trend][k] for k in ('primary','secondary')])
    for offset in range(8):
        day=(now+timedelta(days=offset)).date()
        for w in sorted((w for w in cells if w),key=lambda x:x['start']):
            if day.strftime('%A')!=w['day']:
                continue
            start=datetime.combine(day,datetime.min.time(),ET)+timedelta(hours=w['start'])
            if 'approvedSessions' in row and not any(
                s.get('holidayReviewed') is True and s.get('closed') is False
                and datetime.fromisoformat(s['open'])<=start
                and start+timedelta(hours=4)<=datetime.fromisoformat(s['close'])
                for s in row['approvedSessions']):
                continue
            if start>now:
                return start.strftime('%a %b %d')+' · '+clock(w)+' · conditional'
    return 'No reviewed window'


def catalyst(row,now,events):
    candidates=[(e.at,e.label) for e in events if e.at and e.at>now]
    if row.get('revision'):
        from .wei_publication import catalyst_context
        candidates.extend((at,label) for label,at,_ in catalyst_context('XAGUSD',now))
    for e in ([] if candidates else row.get('events',[])):
        at=datetime.fromisoformat(e['time'])
        if now<at and e['verified_on']<=now.date().isoformat():
            candidates.append((at,' + '.join(e['events'])))
    if not candidates:
        return 'No verified upcoming release available'
    at,label=min(candidates)
    return at.astimezone(ET).strftime('%b %d · %H:%M ET · ')+label


def column(row,h,d,trend):
    p=row['patterns'][h][d]
    w=p['primary']
    if not w:
        return '<article>Insufficient eligible observations</article>'
    retained='—' if w['retained'] is None else f"{w['retained']:.1%}"
    hours='—' if w['duration'] is None else f"{w['duration']:g} h"
    pairs=[('Typical move',movement(row,w['gross'])),('After confirmation',movement(row,w['post'])),
           ('Completed run',hours),('Pullback',movement(row,w['retracement'])),
           ('Retained',retained),('Intact & ahead',f"{w['positive']}/{w['n']}")]
    metrics=''.join(f'<div><dt>{k}</dt><dd>{v}</dd></div>' for k,v in pairs)
    qualifier='Exploratory' if w['n']<5 else 'Descriptive'
    if row['status']=='context_only':
        qualifier+=' · quote context only'
    other='Co-leader' if p['ties'] else 'Secondary'
    extra=' · '.join(f'{a} {b:02d}:00' for a,b in p['ties'][2:])
    return f"""<article class="{d}"><b>{d} structural origin{' · applicable' if trend==d else ''}</b>
    <h3>{w['day']} <span>{clock(w)}</span></h3>
    <p>{other} · {window(p['secondary'])}{' · '+extra if extra else ''}</p>
    <dl>{metrics}</dl><small>{w['weeks']} of {w['exposed']} trend-exposed weeks · {qualifier}<br>
    {w['ended']} completed runs · {w['retainedN']} retention observations</small></article>"""


def summary(row,h,state,live,now,events):
    trend=state.get('long') if live else None
    order=sorted(SIDES,key=lambda d:d!=trend)
    env='Structural trend unavailable · no directional selection'
    if state:
        date=datetime.fromisoformat(state['as_of']).astimezone(ET).strftime('%b %d, %Y · %H:%M ET')
        env=('Verified' if live else 'Last assessment, not live')+' · '+date+' · '+str(state['long']).title()
        env+=' / 20 sessions · '+str(state.get('medium','unknown')).title()+' / 5 sessions'
        if state.get('near'):
            env+=' · Immediate: '+str(state['near'])
        if state.get('macro'):
            env+=' · Macro: '+str(state['macro'])
        if live and trend in SIDES and any(state.get(k) in SIDES and state[k]!=trend for k in ('macro','near')):
            env+=' · Directional conflict'
    rot=row['balance']
    text=' · '.join(k.title()+' '+window(rot[k]) for k in ('lower','upper') if k in rot)
    rotation=f"""<div class="anchors-range"><b>Range rotation</b> {text}
    <br>Successful traversal · {movement(row,rot['magnitude'])}""" + (
        ' &nbsp; / &nbsp; Balanced opening · '+movement(row,rot['balanced']) if rot.get('balanced') else '')+'</div>'
    cio=('Require a boundary test and a close back inside the opening range.' if state.get('long')=='balance' else
         'Look for displacement and a confirmed break before treating a move as continuation.' if live else
         'The trend is unverified. Compare historical origins without assuming a direction.')
    if not live and state:
        cio='Recheck structure before relying on the last assessment. '+cio
    return (f'<section class="anchors"><p>{escape(env)}</p>'+
            (rotation if trend=='balance' else '')+
            '<div class="anchors-grid">'+''.join(column(row,h,d,trend) for d in order)+'</div>'+
            (rotation if trend!='balance' else '')+
            f'<p><b>Next inspection</b> {escape(inspection(row,state,now,h))} · session review required</p>'
            f'<p><b>Catalyst</b> {escape(catalyst(row,now,events))}</p>'
            f'<p><b>CIO</b> {cio} Historical only, not a forecast.</p></section>')


def heatmap(cells,metric,row):
    z,labels=[],[]
    for day in DAYS:
        values,hover=[],[]
        for hour in range(0,24,4):
            x=cells.get(f'{day} {hour:02d}')
            v=x.get(metric) if x else None
            if v is not None and metric=='retained':
                v=round(100*v,2)
            values.append(v)
            text=movement(row,v) if metric in ('gross','post') else str(v)
            if x:
                denom=x.get({'duration':'ended','retained':'retainedN'}.get(metric,'eligible'),x['n'])
                text+=f" · n={denom}"
            hover.append(text)
        z.append(values)
        labels.append(hover)
    fig=go.Figure(go.Heatmap(z=z,y=[d[:3] for d in DAYS],x=[f'{h:02d}' for h in range(0,24,4)],
            customdata=labels,hovertemplate='%{y} · %{x}:00 ET<br>%{customdata}<extra></extra>',hoverongaps=False,
            colorscale=[[0,TOKENS['raised']],[.5,TOKENS['strong-rule']],[1,TOKENS['identity']]],
            xgap=2,ygap=2,showscale=False))
    fig.update_layout(**plotly_terminal_layout(),height=295)
    fig.update_xaxes(type='category',title='Four-hour origin · ET')
    fig.update_yaxes(autorange='reversed')
    return fig


def exhibit(x):
    marks=defaultdict(list)
    for i,text in x['marks']:
        marks[i].append(text)
    clock_et=[s[:16].replace('T',' ') for s in x['clock']]
    y=x['movement']
    fig=go.Figure(go.Scatter(y=y,customdata=clock_et,mode='lines',line_color=TOKENS[x['direction']],
        hovertemplate='%{customdata} ET · %{y} scales<extra></extra>'))
    fig.add_hrect(y0=x['initial'][0],y1=x['initial'][1],fillcolor=TOKENS['identity'],opacity=.12,line_width=0)
    fig.add_trace(go.Scatter(x=list(marks),y=[y[i] for i in marks],mode='markers',
         marker=dict(size=10,color=TOKENS['identity']),text=[clock_et[i]+' ET<br>'+' · '.join(marks[i]) for i in marks],
         hovertemplate='%{text}<extra></extra>'))
    fig.update_layout(**plotly_terminal_layout(),height=330,showlegend=False)
    fig.update_xaxes(title='Observed hourly bars')
    fig.update_yaxes(title='Lagged range units')
    return fig


def research(data,sym,row,h):
    maps=data['maps'][sym]
    key='wsai_'+sym
    st.caption('Eastern candle starts, not tick timestamps. Horizon cutoff '+row.get('through',data['book']['through'])+
               ' · '+str(row['weeks'])+' eligible weeks. Blank cells lack qualified evidence; numerical zero is observed.')
    if sym=='XAGUSD':
        if row.get('recent'):
            st.caption('Renewed directional episodes · bullish / bearish: '+' · '.join(
                f"{n} weeks: {row['recent'][n]['bullish']} / {row['recent'][n]['bearish']}" for n in ('13','26','52'))+
                '. Other map periods and exhibits remain archived through '+data['book']['through']+'.')
        counts=data['counts']
        st.caption('The initial Tuesday advantage did not persist in chronological validation. '
                   f"{counts['unresolved']:,} of {sum(counts.values()):,} legs unresolved.")
        st.caption('Silver: $0.001/oz per reporting point, broker unverified. Retracement is not a trail or stop. '
                   '24H silver cards use all completed first runs; horizon maps censor at the selected endpoint.')
    st.caption('Retained = median net / post-confirmation excursion on intact positive-excursion paths. '
               'Intact & ahead includes failures in the denominator. Duration ends on the first loss of progress or breach, not the peak.')
    left,right=st.columns(2)
    period=left.selectbox('Map period',list(maps),index=list(maps).index('By horizon'),key=key+'p')
    options=maps[period]
    if period=='By horizon':
        group=h
    else:
        group=right.selectbox('Structural regime',list(options),format_func=GROUPS.get,key=key+'g'+period)
        if group=='event_expansion':
            st.caption('Distinct displaced release hours · median absolute body in lagged range units. Association, not causation.')
        else:
            st.caption('24-hour movement · completed run over available follow-up. Local turns are not broad reversals. Event association is not causation.')
    for absent in set(SIDES)-set(options[group]):
        st.caption(f'No qualified {absent} observations in this slice.')
    side=left.selectbox('Expansion direction',list(options[group]),key=key+'s'+period+group)
    measures={'n':'Displaced hours','scales':'Body · scales'} if group=='event_expansion' else METRICS
    metric=right.selectbox('Map measure',list(measures),format_func=measures.get,key=key+'m'+str(group=='event_expansion'))
    cells=options[group][side]
    if cells:
        st.plotly_chart(heatmap(cells,metric,row),theme=None,width='stretch',key=key+'map')
    else:
        st.caption('No qualified observations in this slice.')
    if sym=='XAGUSD':
        title=st.selectbox('Structural history',list(data['charts']),key=key+'chart')
        x=data['charts'][title]
        st.caption('Retrospective origin · '+x['anchor'][:16].replace('T',' ')+
                   ' ET. Shading: preceding four-hour range. Markers: observable bar closes, not advance knowledge.')
        st.plotly_chart(exhibit(x),theme=None,width='stretch',key=key+'path')
        st.caption(' · '.join(f"{x['clock'][i][5:16].replace('T',' ')} {label}" for i,label in x['marks'] if label!='Child continuation'))
        st.caption('Historical median minutes, not countdowns: '+' · '.join(
            f"{name.replace('_',' ')} {data['delays'][name]:g}" for name in ('rejection','displacement','structure_break','confirmation')))


def render_structural(sym,events=(),runtime=None,now=None):
    now=now or datetime.now(ET)
    data=current(runtime)
    row=data['book']['instruments'].get(sym) if data else None
    st.html('<div class="anchors-head"><h2>Weekly Structural Anchor Intelligence</h2></div>')
    if data and data.get('held'):
        st.caption('Renewal withheld · showing sealed historical evidence only.')
    if not row or row['status']=='unavailable':
        st.caption('Insufficient structural evidence · no qualified intraday cohort.' if row else 'Structural publication unavailable.')
        return
    h=st.segmented_control('Holding horizon',list(HORIZONS),format_func=HORIZONS.get,default='24h',
                           key='wsai_h_'+sym,label_visibility='collapsed') or '24h'
    st.caption('ET · D = trading sessions. Movement is historical excursion, not realized return.')
    if sym=='XAGUSD':
        st.caption('Research through '+row.get('through',data['book']['through'])+' · Original Tuesday vs Wednesday comparison: Tuesday led at 24H; Wednesday persisted more often at 3, 5, 10 and 20 sessions. Neither showed a reliable predictive edge.')
        if row.get('revision'):
            st.caption('Weekly edition '+row['revision'][:12]+' · Next inspection requires fresh evidence and reviewed sessions.')
            if row.get('reviewRequired'):
                st.caption('Provider hours pending · '+', '.join(row['reviewRequired'])+' · No windows across unverified closures.')
    state,live=context(sym,row,now,runtime)
    st.html(summary(row,h,state,live,now,events))
    with st.expander('Supporting Research & Validation',key='wsai_research_'+sym,on_change='rerun') as details:
        if details.open:
            research(data,sym,row,h)


def render_cycle(runtime, edition):
    """Show bounded evidence only. Never render raw provider/owner records."""
    from .wei_publication import timestamp
    now=datetime.now(ET)
    start=(now+timedelta(days=(5-now.weekday())%7)).replace(hour=9,minute=0,second=0,microsecond=0)
    if start<=now:
        start+=timedelta(days=7)
    st.subheader('Silver · research operations')
    st.caption('Next cycle '+start.strftime('%b %d · %H:%M ET')+
               ' · signed-in workstation required. Missed runs resume at availability or sign-in.')
    if not edition:
        st.caption('Current weekly edition unavailable · no renewal or notification status inferred.')
        return
    release=runtime['wsai_release']
    try:
        info=json.loads(release.get('Context',''))
        if not isinstance(info,dict) or info.get('source')!=release['Revision']:
            info={}
    except (TypeError,ValueError):
        info={}
    pulse=info.get('pulse')
    pulse=pulse if isinstance(pulse,dict) else {}
    def stamp(value):
        t=timestamp(value)
        return t.astimezone(ET).strftime('%b %d %H:%M ET') if t and t<=now else 'unverified'
    # Accept the publication timestamp of pre-retirement editions, never their watch plan.
    acquired=edition.get('acquiredAt') or edition.get('absolute',{}).get('schedule',{}).get('publishedAt')
    start=timestamp(acquired)
    end=datetime.fromisoformat(edition['through']).replace(tzinfo=ET,hour=17)+timedelta(days=7)
    current_week=start and start<=now<end
    heartbeat=timestamp(pulse.get('at'))
    recent=heartbeat and timedelta(0)<=now-heartbeat<=timedelta(minutes=80)
    status=('Stale · renewal overdue or awaiting settlement' if not current_week else
            'Partial · provider hours pending' if edition['reviewRequired'] else 'Reviewed')
    st.caption(f"{status} · FXOpen through {edition['through']} · edition {release['Revision'][:12]}")
    st.caption('Settled observation '+stamp(edition['snapshot']['as_of'])+' · acquired and validated '+
               stamp(acquired)+' · calculation verified by publication '+stamp(info.get('publishedAt')))
    state={'idle':'scanning','no_current_publication':'expired','execution_failed_safe':'failed',
           'disabled':'disabled','dry_run':'suppressed','structural_only':'structural only'}.get(pulse.get('state'),'scan recorded')
    watch='unverified' if not recent else state
    h1={'awaiting_session':'awaiting closed session data','hourly_unverified':'acquisition held',
        'verified_context':'workstation context only',
        'verified_h1':'closed candle checked','calendar_hold':'calendar hold','checking':'in progress'}.get(pulse.get('observation'),'unverified')
    continuation=('enabled' if pulse.get('continuation') else 'off') if recent else 'unverified'
    st.caption('Dispatcher · '+watch+' · last heartbeat '+stamp(pulse.get('at'))+
               ' · hourly check '+h1+' · continuation notifications '+continuation)
    row=current(runtime)['book']['instruments']['XAGUSD']
    sample,live=context('XAGUSD',row,now,runtime)
    next_watch=inspection(row,sample,now) if live and current_week else 'Await fresh hourly verification'
    st.caption('Structural · '+next_watch+' · Weekly Structural Outlook · Sunday 12:00 ET'+
               ' · Local failures are unobservable until the workstation reports; a scan is not a delivery.')


def directory(registry,runtime=None):
    from .workspace_weekly_extremes import _table, _link
    data=current(runtime)
    if not data:
        st.caption('Structural publication unavailable.')
        return
    now=datetime.now(ET)
    st.html('<div class="anchors-head"><h2>Structural Timing Directory</h2></div>')
    d=st.radio('Historical direction',SIDES,horizontal=True,key='wsai_directory_side')
    st.caption('24 trading hours · native movements, not comparable returns. Select an instrument for all five horizons.')
    rows=[]
    for sym in sorted(registry,key=lambda s:(s!='XAGUSD',s)):
        r=data['book']['instruments'][sym]
        if r['status']=='unavailable':
            rows.append([_link(sym),'—','—','—','—','—','Insufficient structural evidence'])
            continue
        w=r['patterns']['24h'][d]['primary']
        state,live=context(sym,r,now,runtime)
        env=('Verified ' if live else 'Last · ')+str(state['long']) if state else 'Unknown'
        qual='Quote context' if r['status']=='context_only' else 'Historical'
        rows.append([_link(sym),escape(env),window(w),movement(r,w['gross']),
                     f"{w['duration']:g} h" if w['duration'] is not None else '—',inspection(r,state,now),
                     qual+(' · exploratory' if w['n']<5 else '')])
    _table('Structural origins',('Instrument','Environment','Origin ET','Movement','Run','Next inspection','Evidence'),rows)
