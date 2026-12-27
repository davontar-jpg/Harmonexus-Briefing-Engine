"""Strict validation of the read-only weekly silver projection. No network."""
import base64
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import math
import zlib

DAYS=('Monday','Tuesday','Wednesday','Thursday','Friday','Sunday')
SIDES={'bullish','bearish'}


def require(ok):
    if not ok:
        raise ValueError('Invalid derived structural publication')


def check_window(w):
    require(w['day'] in DAYS and type(w['start']) is int and w['start'] in range(0,24,4)
            and w['end']==w['start']+4)
    require(all(type(w[k]) is int and w[k]>=0 for k in ('weeks','n','exposed','ended','positive','retainedN')))
    require(0<w['weeks']<=w['exposed'] and w['weeks']<=w['n'] and w['positive']<=w['n'])
    for key in ('duration','gross','post','retained','retracement'):
        v=w[key]
        require(v is None or (type(v) in (int,float) and math.isfinite(v) and abs(v)<1e8))


def decode(release,book):
    data=release['Payload']
    require(isinstance(data,str) and len(data)<=46000)
    decoder=zlib.decompressobj(31)
    raw=decoder.decompress(base64.b64decode(data,validate=True),400000)
    require(decoder.eof and not decoder.unused_data and sha256(raw).hexdigest()==release['Revision'])
    value=json.loads(raw)
    require(value['schema']=='wsai.week.v1' and value['base']==book['source'])
    day=date.fromisoformat(value['through'])
    require(day.weekday()==4 and day<=datetime.now(timezone.utc).date() and day.isoformat()>book['through'])
    row=book['instruments']['XAGUSD']
    require(value['weeks']==row['weeks']+(day-date.fromisoformat(book['through'])).days//7)
    observed=value['snapshot']['as_of']
    early={'2026-12-25':'2026-12-24T13:45:00-05:00','2027-01-01':'2026-12-31T17:00:00-05:00'}
    if value['through'] in early:
        require('en/news/trading-hours-for-christmas-and-new-year/' in value.get('notices',[]))
        require(observed==early[value['through']] and value['historical'][-1]['close']==observed)
    else:
        require(datetime.fromisoformat(observed).date()==day)
    require(set(value['patterns'])==set(row['patterns'])==set(value['grid']))
    for horizon,sides in value['patterns'].items():
        require(set(sides)==SIDES)
        for side,pair in sides.items():
            for w in (pair['primary'],pair['secondary']):
                check_window(w)
                cell=value['grid'][horizon][side][w['day']+' %02d'%w['start']]
                require(w['gross']==cell['gross'] and w['post']==cell['post'] and w['weeks']==cell['weeks'])
            require(pair['primary']['weeks']>=row['patterns'][horizon][side]['primary']['weeks'])
            for d,h in pair['ties']:
                require(d in DAYS and type(h) is int and h in range(0,24,4))
            for cell in value['grid'][horizon][side].values():
                check_window(cell)
    for edge in ('lower','upper'):
        w=value['balance'][edge]
        require(w['day'] in DAYS and w['start'] in range(0,24,4) and w['end']==w['start']+4)
    for key in ('magnitude','balanced'):
        require(type(value['balance'][key]) in (float,int) and value['balance'][key]>0)
    for n in ('13','26','52'):
        for d in SIDES:
            require(type(value['recent'][n][d]) is int)
    return value
