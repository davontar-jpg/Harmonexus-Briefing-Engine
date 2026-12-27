"""Data-only companion for the private WEI ledger. No Git/Google client or execution credentials."""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import base64
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

RELEASE=Path(__file__).resolve().parents[1]
PRIVATE=RELEASE.parent/'wei-001'
STATE=PRIVATE/'.secrets/wsai-004'
DAY=timedelta(days=1)


def digest(data):
    return sha256(data).hexdigest()


def encode(data):
    return json.dumps(data,sort_keys=True,separators=(',',':'),allow_nan=False).encode()


def guard(package,old):
    if (package['base']!=old['source'] or package['through']<=old['through']
        or package['weeks']!=old['instruments']['XAGUSD']['weeks']+
            (date.fromisoformat(package['through'])-date.fromisoformat(old['through'])).days//7
        or package['candidates']<6910 or package['episodes']<699):
        raise ValueError('Coverage or source regression')
    for h,patterns in old['instruments']['XAGUSD']['patterns'].items():
        for d,pair in patterns.items():
            fresh=package['patterns'][h][d]['primary']
            if (fresh['weeks']<pair['primary']['weeks'] or not fresh['weeks']<=fresh['exposed']<=package['weeks']
                or not 0<=fresh['positive']<=fresh['n'] or not fresh['gross']>0
                or fresh['post'] is None or fresh['retracement'] is None or not fresh['duration']):
                raise ValueError('Unsupported primary evidence')
    for k in ('lower','upper'):
        if not package['balance'][k]['hits']:
            raise ValueError('Insufficient traversal evidence')


def build():
    # The already accepted runner, sealed ledgers and captures never leave the research workstation.
    sys.path.insert(0,str(PRIVATE))
    from reviewed_silver import load_calendar,absolute_packet
    rules=load_calendar()
    from wsai.acceptance2 import PATH,SHA,read
    from wsai.continuation import FX, med, sealed, restore, rotations, DIRECTION
    from wsai.reconstruct import analyze,save
    from wsai.paths import extensions,stamp
    from wsai.extension2 import combine,duration
    from wsai.reconcile2 import side_pack,rotation
    from wsai.evidence2 import balance_detail
    from wsai.trend_context import direction,session_table
    from wsai.structure import regime
    from tools.project_wsai import window
    from tools.refresh_wei_silver_incremental import _session_risks,plan_for_friday,last_closed_friday
    from hbe_v6.wei_fxopen import CONTRACT
    now=datetime.now(timezone.utc)
    settled=last_closed_friday(now-timedelta(hours=6))
    old=json.loads((RELEASE/'data/research/wsai-v6.json').read_bytes())['book']
    if old['source']!=SHA or read(PATH,SHA)['schema']!=old['version']:
        raise ValueError('Unapproved foundation')
    root,ledger,_=sealed()
    refs=ledger['sources'][FX]
    runs=[restore(root,ref) for ref in refs]
    through=date.fromisoformat(old['through'])
    previous=SHA
    STATE.mkdir(exist_ok=True)
    if STATE.resolve()!=STATE:
        raise ValueError('Research directory redirected')
    for bars in extensions(through):
        through+=7*DAY
        if through>settled or bars[0]['week']!=str(through):
            raise ValueError('Unsettled or nonadjacent week')
        path=STATE/f'{through}.json.gz'
        receipt=STATE/f'{through}.sha256'
        if receipt.exists():
            record=read(path,receipt.read_text().strip())
            if record['parent']!=previous or record['input']!=digest(encode(bars)):
                raise ValueError('Increment identity mismatch')
        else:
            record=dict(parent=previous,input=digest(encode(bars)),
                run=analyze(FX,runs[-1]['bars']+bars,runs[-1]))
            key=save(path,record)
            with receipt.open('x') as stream:
                stream.write(key)
        previous=receipt.read_text().strip()
        runs[-1]=record['run']
    if through!=settled or previous==SHA:
        raise ValueError('No complete extension for this settlement')
    data=combine(runs)
    bars=runs[-1]['bars']
    sessions=list(session_table(bars).values())
    state=dict(long=direction(sessions[-20:]),medium=direction(sessions[-5:]),
               near=regime(bars[-23:]),as_of=stamp(bars[-1]['end']).isoformat())
    legs={r['id']:(run['bars'],r) for run in runs for r in run['candidates'] if r['sustained'] and not r.get('merged_into')}
    profiles={}
    grids={}
    recent={}
    for side in DIRECTION:
        ranked=side_pack(data,side)
        episodes=[e for e in data['episodes'] if e['direction']==side]
        lengths={}
        for item in episodes:
            tape,c=legs[item['id']]
            lengths[c['id']]=duration(tape,c,len(tape)-1)
        for h,sample in ranked['horizons'].items():
            pair={k:window(sample[k]) for k in ('primary','secondary')}
            pair['ties']=sample['tied_leaders']
            # Keep incumbent only within an exact tie; disclose the other leader.
            incumbent=old['instruments']['XAGUSD']['patterns'][h][side]['primary']
            if (len(pair['ties'])==2 and (incumbent['day'],incumbent['start'])==pair['ties'][1]):
                pair['primary'],pair['secondary']=pair['secondary'],pair['primary']
            cells=[sample['primary'],sample['secondary'],*sample['other_cells']]
            grids.setdefault(h,{})[side]={c['day']+' %02d'%c['start_et']:window(c) for c in cells if c}
            if h=='24h':
                for w in (pair['primary'],pair['secondary']):
                    ends=[lengths[x['id']]['hours'] for x in episodes if x['day']==w['day'] and x['band']==w['start']
                          and lengths[x['id']] and lengths[x['id']]['ended']]
                    w.update(duration=med(ends),ended=len(ends),durationScope='full')
            profiles.setdefault(h,{})[side]=pair
        for n in (13,26,52):
            sample=[r for r in episodes if r['week'] in data['weeks'][-n:]]
            recent.setdefault(str(n),{})[side]=len(sample)
    rot=rotation(data)
    details=[]
    for run in runs:
        grouped=defaultdict(list)
        for a in rotations(run):
            grouped[a['week']].append(a)
        details.extend(balance_detail(run,grouped))
    balanced=med(x['magnitude'] for x in details if x['balanced'] and x['hit'])
    rotation_data=dict(magnitude=rot['median_completed'],balanced=balanced)
    for edge in ('lower','upper'):
        win=rot[edge]['cells'][0]
        rotation_data[edge]=dict(win,end=win['start']+4,traversal=med(
            r['duration'] for r in details if r['edge']==edge and r['hit']))
    upcoming=through+7*DAY
    risks=_session_risks(upcoming)-rules.keys()
    # Never infer a broker holiday from an exchange or from missing candles.
    # Only the ordinary prefix is eligible. No inference across a possible closure.
    intervals=[dict(date=str(s.trading_date),open=s.start.isoformat(),close=s.end.isoformat(),
        closed=False,holidayReviewed=True) for s in plan_for_friday(upcoming).intervals
        if not risks or s.trading_date<min(risks)]
    # Reuse the sealed quote grid, including confirmed short sessions. No prices leave the ledger.
    prior=[]
    for b in bars[-20*23:]:
        if not prior or prior[-1]['date']!=b['session']:
            prior.append(dict(date=b['session'],open=stamp(b['t']).isoformat(),historical=True,closed=False))
        prior[-1]['close']=stamp(b['end']).isoformat()
    prior=prior[-20:]
    if len(prior)!=20 or prior[-1]['date']!=str(plan_for_friday(through).intervals[-1].trading_date):
        raise ValueError('Incomplete structural context calendar')
    closures=[str(day) for day,r in rules.items() if r.first_absent_et is None and through<day<=upcoming]
    for session in prior:
        if session['date']=='2026-12-24':
            session['close']='2026-12-24T13:45:00-05:00'
    state['as_of']=prior[-1]['close']
    package=dict(schema='wsai.week.v1',base=SHA,through=str(through),chain=previous,
        absolute=absolute_packet(PRIVATE,through,intervals),closures=closures,
        notices=sorted(set(r.notice for d,r in rules.items() if through-30*DAY<=d<=upcoming)),
        candidates=data['counts']['candidates'],episodes=len(legs),weeks=len(data['weeks']),snapshot=state,
        patterns=profiles,grid=grids,recent=recent,balance=rotation_data,calendarSource=CONTRACT,
        sessions=intervals,historical=prior,reviewRequired=sorted(map(str,risks)))
    guard(package,old)
    raw=encode(package)
    record=base64.b64encode(gzip.compress(raw,mtime=0)).decode()
    if len(record)>46000:
        raise ValueError('Publication too large')
    output=dict(revision=digest(raw),blob=record)
    save(STATE/f'{through}-{output["revision"]}-derived.json',output)
    target=STATE/'ready.json'
    temp=target.with_suffix('.tmp')
    if temp.is_symlink() or target.is_symlink():
        raise ValueError('Publication redirected')
    temp.write_bytes(encode(output))
    os.replace(temp,target)
    return {k:package[k] for k in ('through','snapshot','weeks','candidates','episodes','recent','reviewRequired')}|dict(
        revision=digest(raw),bytes=len(record),balance=rotation_data)


if __name__=='__main__':
    if sys.argv[1:]==['--acquire']:
        sys.path.insert(0,str(PRIVATE))
        from reviewed_silver import acquire
        print(json.dumps(acquire(datetime.now(timezone.utc))))
    else:
        print(json.dumps(build()))
