import {test} from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';

function formatET(date, pattern) {
  const parts = Object.fromEntries(new Intl.DateTimeFormat('en-CA', {timeZone:'America/New_York',
    year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'})
    .formatToParts(date).map(x=>[x.type,x.value]));
  return pattern==='HH:mm' ? `${parts.hour}:${parts.minute}` : `${parts.year}-${parts.month}-${parts.day}`;
}
const c=vm.createContext({Date,Utilities:{formatDate:(date, zone, pattern)=>{
  assert.equal(zone,'America/New_York');
  return formatET(date,pattern);
}}});
vm.runInContext(readFileSync('src/32_WeeklyExtremeWatchModel.gs','utf8'),c);
const candidate=(overrides={})=>({symbol:'XAGUSD',name:'Silver',week:'2026-12-18',side:'high',role:'primary',
  start:'2026-12-18T15:00:00Z',end:'2026-12-18T16:00:00Z',localDate:'2026-12-18',weekday:'Friday',
  startClock:'10:00',endClock:'11:00',dayCount:13,count:3,n:52,watchClass:'historical',...overrides});
const bundle=(windows,extra={})=>({schema:'harmonexus.wei.watch.v1',publishedAt:'2026-12-12T05:00:00Z',
  validUntil:'2026-12-26T05:00:00Z',sourceSha256:'a'.repeat(64),windows,events:[],patterns:[],...extra});
const plan=(packet,clock,settings={},events=[],context={},prior={})=>c.hxWeiPlan_(packet,{enabled:true,...settings},clock,events,context,prior);
const friday='2026-12-18T14:00:00Z';
const normalize=value=>JSON.parse(JSON.stringify(value));
const closure=candidate({week:'2026-12-25',start:'2026-12-25T15:00:00Z',end:'2026-12-25T16:00:00Z',
  localDate:'2026-12-25',venueStatus:'closed'});

test('actual Silver high message is exact; low label and identity are distinct',()=>{
  const row=candidate(), high=plan(bundle([row]),friday).jobs[0];
  assert.equal(high.text,[
    'HARMONEXUS','',"Chief Investment Officer Robinson's",'','WEEKLY EXTREME WATCH','',
    'XAGUSD / Silver','WEEKLY HIGH DAY','Friday','Historical Extreme Watch','','Historical timing:',
    '10:00–11:00 ET','Historical occurrence:','Weekday 13/52 (25.0%) · Day + window 3/52 (5.8%)',
    'Window opens in:','60 minutes','','CATALYST WATCH','No verified relevant release in the remaining trading week.','',
    'CIO ASSESSMENT','Historical timing is a reference, not a forecast or a final weekly extreme.',
    'No fresh verified market context available.','','Quod acquisitum est, custodi.'
  ].join('\n'));
  assert.deepEqual(normalize(high.ids),['wei|watch|XAGUSD|2026-12-18|high|Friday@10:00@11:00|historical|60']);
  assert.equal(high.latestAt,'2026-12-18T14:15:00.000Z');
  const low=plan(bundle([candidate({side:'low',start:'2026-12-18T21:00:00Z',end:'2026-12-18T22:00:00Z',
    startClock:'16:00',endClock:'17:00'})]),'2026-12-18T20:00:00Z').jobs[0];
  assert.match(low.text,/WEEKLY LOW DAY\nFriday\nHistorical Extreme Watch/);
  assert.match(low.text,/16:00–17:00 ET/);
  assert.notEqual(high.ids[0],low.ids[0]);
});

test('60 or 120 is exclusive, a bounded late tick reports actual remaining time, and expired windows do not send',()=>{
  const packet=bundle([candidate()]);
  assert.equal(plan(packet,'2026-12-18T13:00:00Z').jobs.length,0);
  const two=plan(packet,'2026-12-18T13:00:00Z',{leadMinutes:120}).jobs[0];
  assert.match(two.text,/Window opens in:\n120 minutes/);
  assert.match(two.ids[0],/historical\|120$/);
  assert.equal(two.slotIds[0],plan(packet,friday).jobs[0].slotIds[0]);
  assert.equal(plan(packet,friday,{leadMinutes:120}).jobs.length,0);
  assert.match(plan(packet,'2026-12-18T14:13:10Z').jobs[0].text,/47 minutes/);
  for(const stamp of ['2026-12-18T14:15:00Z','2026-12-18T15:00:00Z','2026-12-18T16:01:00Z'])
    assert.equal(plan(packet,stamp).jobs.length,0);
  assert.equal(plan(packet,friday,{enabled:false}).jobs.length,0);
  assert.equal(plan({...packet,sourceSha256:'bad'},friday).jobs.length,0);
  assert.equal(plan({...packet,validUntil:friday},friday).jobs.length,0);
});

test('overnight London windows are eligible; Sunday reopening respects optional secondary and DST',()=>{
  const london=candidate({symbol:'EURUSD',name:'Euro / U.S. Dollar',week:'2026-12-18',side:'low',
    localDate:'2026-12-16',weekday:'Wednesday',startClock:'03:00',endClock:'04:00',
    start:'2026-12-16T08:00:00Z',end:'2026-12-16T09:00:00Z'});
  assert.match(plan(bundle([london]),'2026-12-16T07:00:00Z').jobs[0].text,/03:00–04:00 ET/);
  const reopen=candidate({role:'secondary',localDate:'2026-12-13',weekday:'Sunday',
    start:'2026-12-13T23:00:00Z',end:'2026-12-14T00:00:00Z',startClock:'18:00',endClock:'19:00',dayCount:11,count:4});
  assert.equal(plan(bundle([reopen]),'2026-12-13T22:00:00Z').jobs.length,0);
  assert.match(plan(bundle([reopen]),'2026-12-13T22:00:00Z',{secondary:true}).jobs[0].text,/Sunday\nHistorical Extreme Watch · Secondary window/);
  const priorStandard={...reopen,week:'2026-03-06',localDate:'2026-03-01',start:'2026-03-01T23:00:00Z',end:'2026-03-02T00:00:00Z'};
  const afterDaylight={...reopen,week:'2026-03-13',localDate:'2026-03-08',start:'2026-03-08T22:00:00Z',end:'2026-03-08T23:00:00Z'};
  const dst=bundle([priorStandard,afterDaylight],{publishedAt:'2026-03-01T05:00:00Z',validUntil:'2026-03-14T04:00:00Z'});
  const before=plan(dst,'2026-03-01T22:00:00Z',{secondary:true}).jobs[0], after=plan(dst,'2026-03-08T21:00:00Z',{secondary:true}).jobs[0];
  assert.match(before.text,/18:00–19:00 ET/);
  assert.match(after.text,/18:00–19:00 ET/);
  assert.notEqual(before.ids[0],after.ids[0]);
  assert.equal(plan(bundle([closure]),'2026-12-25T14:00:00Z').jobs.length,0);
});

test('only future official, scoped events in the trading week are shown; stale data does not render',()=>{
  const tuesday=candidate({localDate:'2026-12-15',weekday:'Tuesday',startClock:'09:00',endClock:'10:00',
    start:'2026-12-15T14:00:00Z',end:'2026-12-15T15:00:00Z'});
  const event=(id,label,localDate,at,officialUrl,overrides={})=>({id,label,localDate,at,officialUrl,week:'2026-12-18',
    importance:'critical',symbols:['XAGUSD'],relevance:'U.S. policy, real yields and liquidity.',...overrides});
  const nfp=event('nfp','Nonfarm payrolls','2026-12-18','2026-12-18T13:30:00Z','https://www.bls.gov/schedule/news_release/empsit.htm');
  const fomc=event('fomc','FOMC policy decision','2026-12-16','2026-12-16T19:00:00Z',
    'https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm',{importance:2});
  const inWindow=event('cpi','Consumer price index','2026-12-15','2026-12-15T14:30:00Z','https://www.bls.gov/schedule',
    {importance:'high'});
  const untrusted=event('false','False event','2026-12-15','2026-12-15T14:10:00Z','https://www.bls.gov.example.com/calendar');
  const observed={status:'scheduled',verifiedAt:'2026-12-12T16:00:00Z',validUntil:'2026-12-26T05:00:00Z'};
  const now='2026-12-15T13:00:00Z';
  const p=bundle([tuesday],{events:[nfp,fomc,inWindow,untrusted]});
  const markets={XAGUSD:{verified:true,observedAt:'2026-12-15T12:00:00Z',source:'Published closed bars',
    regime:'bullish', range:{low:35,high:44,price:43,week:'2026-12-18'}}};
  const brief=plan(p,now,{},[{...nfp,...observed},{...fomc,...observed}],markets).jobs[0].text;
  assert.match(brief,/Nonfarm payrolls\n2026-12-18 · 08:30 ET\nLater this trading week/);
  assert.match(brief,/FOMC policy decision\n2026-12-16 · 14:00 ET\nLater this trading week/);
  assert.match(brief,/Later-week releases could challenge/);
  assert.doesNotMatch(brief,/False event|Bullish|Developing weekly range/);
  const alternate=plan(bundle([tuesday],{events:[inWindow]}),now).jobs[0].text;
  assert.match(alternate,/During this window/);
  const superseded=plan(p,now,{},[{...fomc,...observed,status:'tentative'}]).jobs[0].text;
  assert.doesNotMatch(superseded,/FOMC policy decision/);
  assert.doesNotMatch(plan({...p,events:[]},now,{},[{...nfp,...observed,validUntil:now}]).jobs[0].text,/Nonfarm payrolls/);
  assert.doesNotMatch(plan(bundle([candidate()],{events:[nfp]}),friday).jobs[0].text,/Nonfarm payrolls/);
  assert.doesNotMatch(plan(bundle([tuesday],{events:[{...nfp,verifiedAt:'2026-12-15T13:01:00Z'}]}),now).jobs[0].text,/Nonfarm payrolls/);
});

test('fresh verified context does not become adaptive without a specific validated qualification',()=>{
  const stock={verified:true,observedAt:'2026-12-18T13:45:00Z',source:'Published 5-minute quote bars',
    regime:'bullish',range:{low:40,high:46,price:43,week:'2026-12-18',precision:2},
    materialChange:'Auction expanded.',contradiction:'Participation remains mixed.',confirmation:'Watch acceptance above the prior range.'};
  const historical=plan(bundle([candidate()]),friday,{},[],{XAGUSD:stock}).jobs[0];
  assert.match(historical.text,/Historical Extreme Watch/);
  assert.match(historical.text,/Developing weekly range: 40\.00–46\.00 · 50% up from the low/);
  assert.match(historical.text,/Regime: Bullish/);
  assert.match(historical.text,/Contradiction: Participation remains mixed/);
  const staleScore=plan(bundle([candidate()]),friday,{},[],{XAGUSD:{...stock,scoreObservedAt:'2026-12-17T17:00:00Z'}}).jobs[0];
  assert.doesNotMatch(staleScore.text,/Regime|Material change|Contradiction/);
  assert.match(staleScore.text,/Confirm with/);
  const ready=plan(bundle([candidate()]),friday,{},[],{XAGUSD:{...stock,adaptive:{validated:true,qualified:true,
    condition:'A prequalified acceptance condition is observable.'}}}).jobs[0];
  assert.match(ready.text,/Qualified Adaptive Extreme Watch/);
  assert.match(ready.text,/prequalified acceptance condition is observable/);
  assert.notEqual(historical.ids[0],ready.ids[0]);
  assert.equal(historical.slotIds[0],ready.slotIds[0]);
});

test('simultaneous watches preserve Silver, consolidate others, and allow filtering a claimed receipt',()=>{
  const rows=[candidate({symbol:'EURUSD',name:'Euro / U.S. Dollar'}),candidate({symbol:'GBPUSD',name:'Sterling / U.S. Dollar'}),
    candidate({symbol:'GOLD',name:'Gold'}),candidate(),candidate({side:'low'}),candidate()];
  const jobs=plan(bundle(rows),friday,{instruments:{GOLD:{enabled:false}}}).jobs;
  assert.equal(jobs.length,2);
  assert.deepEqual(normalize(jobs.map(job=>job.members.map(row=>row.symbol))),[['XAGUSD','XAGUSD'],['EURUSD','GBPUSD']]);
  assert.equal(new Set(jobs.flatMap(job=>job.slotIds)).size,4);
  assert.match(jobs[0].text,/WEEKLY HIGH DAY[\s\S]+WEEKLY LOW DAY/);
  assert.doesNotMatch(jobs[1].text,/GOLD|XAGUSD/);
  const remainder=c.hxWeiRenderAvailable_(jobs[1],jobs[1].members.slice(1));
  assert.match(remainder,/GBPUSD/);
  assert.doesNotMatch(remainder,/EURUSD/);
  assert.ok(jobs.every(job=>job.text.length<=3800));
  assert.doesNotMatch(plan(bundle(rows),friday,{low:false}).jobs[0].text,/WEEKLY LOW DAY/);
  assert.equal(plan(bundle([candidate()]),friday,{instruments:{XAGUSD:{high:false}}}).jobs.length,0);
});

function profile(lastWeek,weekday,clock='10:00',count=3,source='FXOpen silver bid') {
  return {symbol:'XAGUSD',name:'Silver',side:'high',basis:source,firstWeek:'2025-12-19',lastWeek,
    n:52,dayCount:13,day:weekday,windows:[{weekday,startClock:clock,endClock:clock==='10:00'?'11:00':'13:00',count}],
    qualification:'descriptive'};
}

test('pattern transition archives the old winner without firing initial seeds, small changes or provider splices',()=>{
  const first=profile('2026-12-11','Friday');
  let result=plan(bundle([],{patterns:[first]}),'2026-12-12T09:00:00Z');
  assert.equal(result.jobs.length,0);
  assert.equal(result.patterns['XAGUSD|high'].lastWeek,'2026-12-11');
  const prior=result.patterns, clock='2026-12-19T06:00:00Z';
  const next=pattern=>bundle([],{publishedAt:'2026-12-19T05:00:00Z',validUntil:'2027-01-02T05:00:00Z',patterns:[pattern]});
  result=plan(next(profile('2026-12-18','Thursday','12:00')),clock,{},[],{},prior);
  assert.match(result.jobs[0].text,/WEEKLY EXTREME PATTERN CHANGE[\s\S]+Previous: Friday 10:00–11:00 ET[\s\S]+New: Thursday 12:00–13:00 ET[\s\S]+Effective: 2026-12-19 ET/);
  assert.equal(prior['XAGUSD|high'].lastWeek,'2026-12-11');
  assert.equal(result.patterns['XAGUSD|high'].lastWeek,'2026-12-18');
  for(const unqualified of [profile('2026-12-18','Friday','10:00',4),profile('2026-12-18','Thursday','12:00',2),
    profile('2026-12-18','Thursday','12:00',4,'Another source')])
    assert.equal(plan(next(unqualified),clock,{},[],{},prior).jobs.length,0);
  assert.equal(plan(next(profile('2026-12-18','Thursday','12:00')),clock,{patterns:false},[],{},prior).jobs.length,0);
  assert.equal(plan(next(profile('2026-12-18','Thursday','12:00')),'2026-12-22T05:00:00Z',{},[],{},prior).jobs.length,0);
});
