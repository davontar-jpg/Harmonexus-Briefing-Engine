import {test} from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync,readdirSync} from 'node:fs';
import {createHash} from 'node:crypto';

const hour=3600000, when=Date.parse('2026-12-22T00:00:00Z');
const iso=t=>new Date(t).toISOString();
function fixture(){
  const store={}, sent=[];
  const props={getProperty:k=>store[k]??null,getProperties:()=>({...store}),deleteProperty:k=>delete store[k],
    setProperty:(k,v)=>store[k]=v,setProperties:o=>Object.assign(store,o)};
  const lock={tryLock:()=>true,releaseLock(){}};
  const c=vm.createContext({Date,PropertiesService:{getScriptProperties:()=>props},console:{log(){}},
    Utilities:{DigestAlgorithm:{SHA_256:'sha256'},Charset:{UTF_8:'utf8'},
      computeDigest:(a,v)=>createHash(a).update(v).digest(),base64EncodeWebSafe:b=>b.toString('base64url'),
      formatDate(date,tz,f){
        const parts=Object.fromEntries(new Intl.DateTimeFormat('en-US',{timeZone:tz,year:'numeric',month:'2-digit',
          day:'2-digit',weekday:'short',hour:'2-digit',minute:'2-digit',hourCycle:'h23',timeZoneName:'longOffset'})
          .formatToParts(date).map(x=>[x.type,x.value]));
        const time=parts.hour+':'+parts.minute, day=[parts.year,parts.month,parts.day].join('-');
        return ({'yyyy-MM-dd':day,'HH:mm':time,'EEE':parts.weekday,Z:parts.timeZoneName.slice(3).replace(':','')})[f]||day+' '+time;
      }}});
  for (const file of readdirSync('src').sort().filter(f=>/^(00|01|03|04|05|10|11|24|25|26|27|28|29|30|31|32|33|35|36|37|38|39|42)_/.test(f)))
    vm.runInContext(readFileSync('src/'+file,'utf8'),c,{filename:file});
  c.hxNotificationDeliverySuppressed_=m=>!!m.dryRun;
  c.hxWeiRequireOwner_=()=>{};
  const book=c.hxWsaiPublication_(),source=book.source;
  const deps={props,lock,clock:()=>when,publication:()=>({windows:[]}),target:()=>1,audit(){},
    transport:text=>{sent.push(text);return {status:'accepted',id:1};}};
  const input={source,symbol:'XAGUSD',provider:'FXOpen Marginal',long:'balance',as_of:iso(when),verified:true,
    calendarVerified:true,calendarSource:'https://fxopen.com/fixture',reviewedAt:iso(when-hour),validUntil:iso(when+48*hour),
    sessions:[{date:'2026-12-21',open:iso(when-hour),close:iso(when+12*hour),closed:false,holidayReviewed:true}]};
  store.HX_WSAI_CONFIG=JSON.stringify({structural:true,absolute:false});
  store.HX_WSAI_RELEASE=JSON.stringify({enabled:true,source,from:iso(when-hour),until:iso(when+24*hour)});
  const stage=()=>c.hxWsaiStage_(input,props,lock,when);
  return {book,c,deps,store,input,sent,stage};
}

test('dated replay includes approved traversal and verified calendar, never schedules',()=>{
  const {c,sent,book}=fixture(),p=c.previewWeeklyStructuralWatch();
  assert.equal(Object.keys(book.instruments).length,15);
  assert.equal(p.sent,false); assert.equal(p.scheduled,false);
  for (const line of ['WEEKLY STRUCTURAL ANCHOR WATCH','Archived balance','Monday','20:00–00:00 ET',
      '2,170 pts','17 trading hours','60 minutes','Personal Income and Outlays','2026-12-23 08:30 ET','Quod acquisitum est, custodi.'])
    assert.ok(p.text.includes(line),line);
  assert.equal(sent.length,0);
  assert.match(c.previewWeeklyStructuralWatch('bearish').text,/4,120 pts/);
  assert.match(c.previewWeeklyStructuralWatch('bullish').text,/2,795 pts/);
});

test('independent structural delivery with missing absolute publication, respecting ambiguous prior receipt',()=>{
  const {c,deps,stage,sent}=fixture();
  assert.ok(stage());
  deps.publication=()=>null;
  deps.props.setProperty('HX_WEI_WATCH_RECEIPT_fixture',JSON.stringify({state:'ambiguous',
    band:{kind:'absolute',symbol:'XAGUSD',start:when+hour,end:when+2*hour}}));
  assert.equal(c.hxWeiDispatchAt_(deps).attempted,0);
  deps.props.deleteProperty('HX_WEI_WATCH_RECEIPT_fixture');
  assert.equal(c.hxWeiDispatchAt_(deps).attempted,1);
  assert.equal(sent.length,1);
});

test('only complete fresh observations can issue an update; no repeated notice',()=>{
  const {c,deps,store,input,stage,sent}=fixture();
  store.HX_WSAI_CONFIG=JSON.stringify({updates:true,absolute:false});
  input.bar={t:when-hour,previousEnd:when-hour,end:when,o:102,h:104,l:99,c:101,
    verified:true,complete:false,session:'2026-12-21'};
  input.range={low:100,high:110,priorHigh:104,priorLow:102,scale:1,asOf:when-hour,verified:true};
  assert.equal(stage(),false);
  input.bar.complete=true;
  assert.ok(stage());
  deps.clock=()=>when+21*60000;
  assert.equal(c.hxWeiDispatchAt_(deps).attempted,0);
  deps.clock=()=>when;
  assert.equal(c.hxWeiDispatchAt_(deps).attempted,1);
  assert.equal(c.hxWeiDispatchAt_(deps).attempted,0);
  assert.match(sent[0],/STRUCTURAL CONTINUATION UPDATE/);
  assert.match(sent[0],/developing candidate/);
  assert.doesNotMatch(sent[0],/Observable confirmation/);
});

test('historical revisions notify once and archive the baseline, independent of a live regime',()=>{
  const {c,deps,store,sent,book}=fixture();
  store.HX_WSAI_CONFIG=JSON.stringify({patterns:true,absolute:false});
  const profile=c.hxWsaiPattern_(book.instruments.XAGUSD,'bullish');
  store.HX_WSAI_PATTERN_XAGUSD_bullish=JSON.stringify({source:'previous',through:'2025-01-01',
    profile:{...profile,day:'Thursday',value:profile.value*2}});
  assert.equal(c.hxWeiDispatchAt_(deps).attempted,1);
  assert.equal(c.hxWeiDispatchAt_(deps).attempted,0);
  assert.match(sent[0],/Previous: Thursday/);
  assert.match(sent[0],/New: Tuesday/);
  assert.equal(Object.keys(store).filter(k=>k.startsWith('HX_WSAI_HISTORY_')).length,1);
});

test('shared claim, fresh session, no dual lead or absolute overlap after restart',()=>{
  const {c,store,deps,stage,sent}=fixture();
  assert.equal(stage(),true);
  assert.equal(c.hxWeiDispatchAt_(deps,{dryRun:true}).attempted,0);
  assert.equal(c.hxWeiDispatchAt_(deps).attempted,1);
  assert.match(sent[0],/LOWER ROTATION/);
  assert.equal(c.hxWeiDispatchAt_(deps).attempted,0);
  assert.equal(c.hxWsaiOverlap_(store,{kind:'absolute',symbol:'XAGUSD',start:when+hour,end:when+2*hour}),true);
  assert.equal(c.hxWsaiOverlap_(store,{kind:'absolute',symbol:'GOLD',start:when+hour,end:when+2*hour}),false);
  assert.equal(sent.length,1);
});

test('ambiguous attempt is terminal; authorized 120 lead is exclusive',()=>{
  const {c,store,deps,input,stage}=fixture();
  let attempts=0;
  deps.transport=()=>{attempts++;throw Error('unobservable');};
  deps.clock=()=>when-hour;
  input.as_of=iso(when-hour);
  store.HX_WSAI_CONFIG=JSON.stringify({leadMinutes:120,absolute:false,structural:true});
  assert.ok(stage());
  assert.equal(c.hxWeiDispatchAt_(deps).structural.outcomes[0],'ambiguous');
  deps.clock=()=>when;
  store.HX_WSAI_CONFIG=JSON.stringify({leadMinutes:60,absolute:false,structural:true});
  assert.equal(c.hxWeiDispatchAt_(deps).attempted,0);
  assert.equal(attempts,1);
});

test('same Eastern bands in winter and summer, conflict visible; no direction forced on mixed structure',()=>{
  const {c,input,book}=fixture();
  for (const [long,date,hourET,offset] of [
    ['bullish','2026-12-22','08','-05:00'],['bearish','2026-12-23','00','-05:00'],
    ['bullish','2027-06-22','08','-04:00'],['bearish','2027-06-23','00','-04:00']]) {
    const start=Date.parse(date+'T'+hourET+':00:00'+offset), now=start-hour;
    const sample={...input,long,macro:long==='bullish'?'bearish':'bullish',as_of:iso(now),
      reviewedAt:iso(now-hour),validUntil:iso(now+8*hour),
      sessions:[{date,open:iso(now-hour),close:iso(now+8*hour),holidayReviewed:true,closed:false}]};
    const windows=c.hxWsaiWindows_(book,'XAGUSD',sample,now);
    assert.equal(windows.length,1);
    assert.equal(windows[0].start,start);
    assert.match(windows[0].env.text,/conflict/);
    assert.equal(windows[0].w.direction,long+' continuation');
    assert.equal(c.hxWsaiWindows_(book,'XAGUSD',{...sample,long:'mixed'},now).length,0);
  }
});

test('Monday evening rotation uses Tuesday trading session, not Tuesday wall time',()=>{
  const {c,input,book}=fixture();
  const session={date:'2026-12-22',open:iso(when-hour),close:iso(when+22*hour),holidayReviewed:true,closed:false};
  const watches=c.hxWsaiWindows_(book,'XAGUSD',{...input,sessions:[session]},when);
  assert.equal(watches[0].localDate,'2026-12-21');
  assert.equal(watches[0].start,when+hour);
  assert.equal(watches[1].localDate,'2026-12-22');
});

test('rate limit retry is single-use and never replays an accepted structural notice',()=>{
  const {c,deps,stage}=fixture();
  let calls=0;
  assert.ok(stage());
  deps.transport=()=>++calls===1?{status:'rejected',reason:'HTTP 429'}:{status:'accepted',id:42};
  assert.equal(c.hxWeiDispatchAt_(deps).structural.outcomes[0],'retry');
  assert.equal(c.hxWeiDispatchAt_(deps).attempted,0);
  deps.clock=()=>when+300000;
  assert.equal(c.hxWeiDispatchAt_(deps).structural.outcomes[0],'accepted');
  deps.clock=()=>when+600000;
  assert.equal(c.hxWeiDispatchAt_(deps).attempted,0);
  assert.equal(calls,2);
});

test('stale, changed revision, unreviewed holiday, expired lead and missing activation withheld',()=>{
  const {c,store,deps,input,sent}=fixture();
  for (const patch of [{as_of:iso(when-2*hour)},{long:'mixed'},{source:'old'},{calendarVerified:false},
     {sessions:[{...input.sessions[0],holidayReviewed:false}]},{sessions:[{...input.sessions[0],close:iso(when+hour)}]},{}]){
    store.HX_WSAI_OBSERVATION_XAGUSD=JSON.stringify({...input,...patch});
    deps.clock=()=>Object.keys(patch).length?when:when+hour;
    assert.equal(c.hxWeiDispatchAt_(deps).attempted,0);
  }
  deps.clock=()=>when;
  delete store.HX_WSAI_RELEASE;
  assert.equal(c.hxWsaiDispatch_(deps),null);
  assert.equal(sent.length,0);
  assert.throws(()=>c.hxWsaiConfig_({leadMinutes:90}));
  assert.throws(()=>c.hxWsaiConfig_({symbols:['DXY']}));
});

test('stages, gap withholding, corrective child and origin continuity through verified weekend closure',()=>{
  const {c,input}=fixture();
  const t=Date.parse('2026-12-18T20:00Z');
  let prior;
  function step(time,o,h,l,close,range,closureVerified=false){
    const bar={t:time,end:time+hour,o,h,l,c:close,previousEnd:prior?.end||time,closureVerified,
      session:time<=t+hour?'2026-12-18':'2026-12-21',verified:true,complete:true};
    const next=c.hxWsaiObserve_(prior,{...input,bar,range},bar.end);
    if (next) prior=next.state;
    return next?.changes.map(x=>x.stage).join(' ');
  }
  const levels={low:100,high:110,priorHigh:104,priorLow:102,scale:1,asOf:t,verified:true};
  assert.match(step(t,102,104,99,101,levels),/rejection/);
  assert.match(step(t+hour,102,106,101,105),/Displacement.*break.*confirmation/);
  const sun=t+51*hour;
  assert.equal(step(sun,105,109,104,108),undefined);
  assert.match(step(sun,105,109,104,108,null,true),/Continuation observed/);
  assert.equal(prior.active[0].sessions,2);
  assert.equal(prior.active[0].best,4);
  assert.match(step(sun+hour,108,111,106,107,{...levels,asOf:sun+hour}),/candidate/);
  assert.match(step(sun+2*hour,107,108,100,101),/correction/);
  assert.equal(prior.active[1].parent,prior.active[0].id);
  assert.match(step(sun+3*hour,101,102,98,99),/Origin invalidated/);
  assert.equal(prior.active.length,1);
});

test('reviewed pattern changes need more than a regime switch or small drift',()=>{
  const {c,book}=fixture(),a=c.hxWsaiPattern_(book.instruments.XAGUSD,'bullish');
  assert.ok(!c.hxWsaiChange_(a,{...a,value:a.value*1.02}));
  assert.ok(!c.hxWsaiChange_(a,{...a,day:'Friday'}));
  assert.ok(c.hxWsaiChange_(a,{...a,day:'Friday',value:a.value*1.35}));
  assert.ok(!c.hxWsaiChange_(a,{...a,n:4,day:'Friday',value:a.value*1.35}));
});

test('real executive builder keeps both editions, email, size budget and unverified regime',()=>{
  const {c}=fixture(), now=new Date(when);
  const model=c.hxExecutiveBriefingSnapshot_({now,rows:[{Instrument:'XAGUSD',Direction:'Neutral',Strength:3,
    Confidence:80,Family:'metal','Directional Score':0}],runtime:null,fred:[],structure:[]});
  const out=c.hxExecutiveRender_(model);
  assert.equal(out.telegramEditions.length,2);
  assert.ok(out.telegramEditions.every(s=>s.length<=3900));
  for(const text of [out.telegramEditions[1],out.emailMessage]){
    assert.match(text,/WEEKLY STRUCTURAL ANCHOR INTELLIGENCE/);
    assert.match(text,/current structure unverified/);
    assert.match(text,/2,795 pts/);
    assert.match(text,/4,120 pts · exploratory/);
  }
});

test('closed Sunday outlook: exact preview, one durable receipt, no live or absolute claim',()=>{
  const {c,book,deps,sent}=fixture();
  const patterns=book.instruments.XAGUSD.patterns;
  for (const d of [3,5,10,20]) patterns[d]=Object.fromEntries(['bullish','bearish'].map(k=>
    [k,{primary:{gross:d,post:d/2}}]));
  c.hxWsaiBook_=()=>book;
  const noon=Date.parse('2026-12-27T17:00:00Z');
  deps.clock=()=>noon-1;
  assert.equal(c.hxStructuralOutlook_(deps,'clock').attempted,0);
  deps.clock=()=>noon;
  assert.equal(c.hxWeiDispatchAt_(deps,{dryRun:true}).attempted,0);
  const preview=c.hxStructuralOutlook_(deps,'preview');
  assert.equal(sent.length,0);
  for(const part of ['WEEKLY STRUCTURAL OUTLOOK','Tuesday 08:00','Wednesday 00:00','CONSOLIDATION','20 sessions: 20,000 pts / 10,000 pts',
    'TREND-PRESERVATION','CATALYST WATCH','NEXT STRUCTURAL WATCH','No live confirmation']) assert.ok(preview.text.includes(part),part);
  assert.doesNotMatch(preview.text,/WEEKLY EXTREME/);
  assert.match(preview.text,/2026-12-30 14:00 ET/);
  assert.throws(()=>c.hxStructuralOutlook_(deps,'attended','bad'),/mismatch/);
  assert.equal(c.hxWeiDispatchAt_(deps).attempted,1);
  assert.equal(c.hxStructuralOutlook_(deps,'attended',preview.digest).messageId,1);
  assert.equal(c.hxWeiDispatchAt_(deps).attempted,0);
  assert.deepEqual(sent,[preview.text]);
});

test('Sunday noon follows daylight time; no blind replay or expired sends',()=>{
  const {c,book,deps}=fixture();
  c.hxWsaiBook_=()=>book;
  const noon=Date.parse('2027-04-04T16:00:00Z');
  deps.clock=()=>noon;
  deps.transport=()=>{throw Error('timeout');};
  assert.equal(c.hxStructuralOutlook_(deps,'clock').state,'ambiguous');
  assert.equal(c.hxStructuralOutlook_(deps,'clock').attempted,0);
  deps.clock=()=>noon+hour;
  assert.equal(c.hxStructuralOutlook_(deps,'clock').state,'outside_window');
});
