"""Private, read-only H1 adapter. Only derived states leave this process."""
from datetime import datetime, timezone
from pathlib import Path
from hashlib import sha256
from urllib.parse import urlencode
import base64
import gzip
import json
import math
import sys

PRIVATE=Path(__file__).resolve().parents[2]/'wei-001'
H=3600


def epoch(text):
    return int(datetime.fromisoformat(text).timestamp())


def trend(rows):
    span=max(r[1] for r in rows)-min(r[2] for r in rows)
    ratio=(rows[-1][3]-rows[0][0])/(span or 1)
    return 'bullish' if ratio>=.5 else 'bearish' if ratio<=-.5 else 'balance' if abs(ratio)<=.25 else 'mixed'


def observe(packet, end, fetch):
    slots=packet['historical']+packet['sessions']
    expected=[]
    complete=[]
    for s in slots:
        start,stop=epoch(s['open']),epoch(s['close'])
        if start>=end:
            break
        if (s['closed'] is not False or not (s.get('historical') or s.get('holidayReviewed'))
                or start%H or not start<stop<=start+24*H):
            raise ValueError('session')
        expected.extend(range(start,min(stop,end),H))
        if stop<=end:
            complete.append((start,stop))
    if len(complete)<20 or expected[-1]+H!=end or expected!=sorted(set(expected)):
        raise ValueError('not a closed hour')
    rows={}
    mid=epoch(slots[10]['open'])
    for a,b in [(expected[0],mid),(mid,end)]:
        q=fetch(a,b)
        if q['s']!='ok' or not 0<len(q['t'])<=510 or any(len(q[k])!=len(q['t']) for k in 'ohlcv'):
            raise ValueError('shape')
        previous=a-1
        for t,o,h,l,c,v in zip(*(q[k] for k in 'tohlcv')):
            if (type(t)!=int or not previous<t<=b or t%H or
                    not all(type(x) in (float,int) and math.isfinite(x) for x in (o,h,l,c,v)) or
                    not 0<l<=min(o,c)<=max(o,c)<=h<1e9 or v<0):
                raise ValueError('series')
            previous=t
            if t<b:
                rows[t]=(o,h,l,c)
    if list(rows)!=expected:
        raise ValueError('gap')
    return dict(long=trend([rows[t] for t in expected if complete[-20][0]<=t<complete[-1][1]]),
                medium=trend([rows[t] for t in expected if complete[-5][0]<=t<complete[-1][1]]),
                near=trend([rows[t] for t in expected[-23:]]),hours=len(rows))


def read(a,b):
    from tools.fetch_wei_fxopen import PUBLIC_API,GROUP,SYMBOL,_get,_check_json
    uri=PUBLIC_API+'/history?'+urlencode(dict(**{'from':a,'to':b},symbolGroupName=GROUP,
        symbol=SYMBOL,resolution='60',quoteType='Bid',volumeType='Tick'))
    return _check_json(_get(uri))


def run(replay):
    sys.path.insert(0,str(PRIVATE))
    ready=json.loads((PRIVATE/'.secrets/wsai-004/ready.json').read_bytes())
    raw=gzip.decompress(base64.b64decode(ready['blob'],validate=True))
    if sha256(raw).hexdigest()!=ready['revision']:
        raise ValueError('identity')
    packet=json.loads(raw)
    now=int(datetime.now(timezone.utc).timestamp())
    end=now//H*H
    if replay:
        end=math.ceil(epoch(packet['snapshot']['as_of'])/H)*H
    elif not 60<=now-end<=900 or not any(epoch(s['open'])<end<=epoch(s['close']) for s in packet['sessions']):
        return dict(state='outside_session')
    result=observe(packet,end,read)
    if replay:
        return dict(state='historical',matches=all(result[k]==packet['snapshot'][k] for k in ('long','medium','near')),**result)
    return dict(state='closed',source=ready['revision'],end=end*1000,**result)


if __name__=='__main__':
    if sys.argv[1:] not in (['--replay'],['--closed']):
        raise SystemExit(2)
    try:
        print(json.dumps(run(sys.argv[1]=='--replay')))
    except Exception as exc:
        print(json.dumps(dict(state='held',reason=type(exc).__name__)))
        raise SystemExit(1)
