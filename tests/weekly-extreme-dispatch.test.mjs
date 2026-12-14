import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const PREFIX='HX_WEI_WATCH_';
const START='2026-12-12T05:00:00Z';
const FRIDAY='2026-12-18T14:00:00Z'; // 09:00 ET, one hour before the sample window.
const HOUR=3600000;
const MINUTE=60000;
const json=value=>JSON.parse(JSON.stringify(value));

function makeWindow(symbol='XAGUSD', side='high', more={}) {
  return {symbol,name:{XAGUSD:'Silver',GOLD:'Gold',EURUSD:'Euro / Dollar',GBPUSD:'Sterling / Dollar'}[symbol],side,
    role:'primary',week:'2026-12-18',localDate:'2026-12-18',weekday:'Friday',startClock:'10:00',endClock:'11:00',
    start:'2026-12-18T10:00:00-05:00',end:'2026-12-18T11:00:00-05:00',n:52,dayCount:13,count:3,watchClass:'historical',...more};
}

function edition(fields={}) {
  return {schema:'harmonexus.wei.watch.v1',publishedAt:START,validUntil:'2026-12-26T05:00:00Z',
    sourceSha256:'a'.repeat(64),patterns:[],windows:[makeWindow()],events:[],...fields};
}

function harness({at=FRIDAY,store=new Map(),packet=edition(),seedConfig=true}={}) {
  const c={time:Date.parse(at),packet,transport:null,context:null,lockBusy:false,propertyHook:null,active:'owner',effective:'owner'};
  const sent=[],debug=[],triggers=[],attempts={context:0,writes:0,packet:0};
  const props={getProperty:k=>store.get(k)??null,getProperties:()=>Object.fromEntries(store),
    setProperty:(k,v)=>{attempts.writes++;store.set(k,v);},
    setProperties:values=>{for(const [k,v] of Object.entries(values)) props.setProperty(k,v); if(c.propertyHook)c.propertyHook(values);},
    deleteProperty:k=>{attempts.writes++;store.delete(k);}};
  if (seedConfig && !store.has(PREFIX+'CONFIG')) store.set(PREFIX+'CONFIG',JSON.stringify({enabled:true}));
  class FakeDate extends Date { constructor(...args){super(...(args.length?args:[c.time]));} static now(){return c.time;} }
  const lock={held:false,tryLock(){if(c.lockBusy || this.held) return false; this.held=true; return true;},releaseLock(){this.held=false;}};
  function format(d,tz,p) {
    const fields=Object.fromEntries(new Intl.DateTimeFormat('en-US',{timeZone:tz,year:'numeric',month:'2-digit',day:'2-digit',
      weekday:'short',hour:'2-digit',minute:'2-digit',hourCycle:'h23',timeZoneName:'short'}).formatToParts(d).map(x=>[x.type,x.value]));
    if (p==='HH:mm') return `${fields.hour}:${fields.minute}`;
    if (p==='yyyy-MM-dd') return `${fields.year}-${fields.month}-${fields.day}`;
    if (p==='EEE') return fields.weekday;
    return `${fields.weekday}, ${fields.month}/${fields.day}/${fields.year} ${fields.hour}:${fields.minute} ${fields.timeZoneName}`;
  }
  const makeTrigger=(name,id)=>({getHandlerFunction:()=>name,getUniqueId:()=>id,getEventType:()=>'CLOCK'});
  const script={AuthMode:{FULL:'FULL'},EventType:{CLOCK:'CLOCK'},getProjectTriggers:()=>[...triggers],
    deleteTrigger:t=>triggers.splice(triggers.indexOf(t),1),newTrigger(name){ return {timeBased(){return this;},
      everyMinutes(n){assert.equal(n,5);return this;},inTimezone(zone){assert.equal(zone,'America/New_York');return this;},
      create(){const t=makeTrigger(name,'clock-wei-1');triggers.push(t);return t;}};}};
  function transport(body,target){sent.push({body,target});return c.transport?c.transport(body,target):{status:'accepted',id:23};}
  function publication(){attempts.packet++;return c.packet;}
  function context(now,ids){attempts.context++;return c.context?c.context(now,ids):{};}
  const ctx=vm.createContext({Date:FakeDate,Utilities:{formatDate:format,DigestAlgorithm:{SHA_256:'sha256'},Charset:{UTF_8:'utf8'},
    computeDigest:(a,v)=>createHash(a).update(v).digest()},console:{log:x=>debug.push(x)},
    ScriptApp:script,Session:{getActiveUser:()=>({getEmail:()=>c.active}),getEffectiveUser:()=>({getEmail:()=>c.effective})},
    LockService:{getScriptLock:()=>lock},hxSilverStagingCallerAuthorized_:v=>v==='owner',hxProps_:()=>props,
    hxWeiWatchPublication_:publication,hxWeiWatchContext_:context,hxExecutiveSendTelegram_:transport,
    hxNotificationRecipients_:()=>({telegramToken:'not-a-real-token',telegram:['mock-target']}),
    hxNotificationDeliverySuppressed_:opts=>Boolean(opts.previewOnly || opts.dryRun || opts.suppressDelivery)});
  for (const name of ['32_WeeklyExtremeWatchModel','33_WeeklyExtremeWatchDispatcher']) {
    vm.runInContext(readFileSync('src/'+name+'.gs','utf8'),ctx,{filename:name});
  }
  const deps={props,lock,clock:()=>c.time,publication,context,target:()=> 'mock-target',transport,audit:x=>debug.push(json(x))};
  return {c,ctx,props,store,sent,debug,attempts,triggers,makeTrigger,deps,
    config:config=>props.setProperty(PREFIX+'CONFIG',JSON.stringify(config)),
    advance:value=>{c.time=typeof value==='number'?c.time+value:Date.parse(value);},
    run:(mode={})=>json(ctx.hxWeiDispatchAt_(deps,mode)),
    receipts:()=>[...store].filter(([key])=>key.startsWith(PREFIX+'RECEIPT_')).map(([,value])=>JSON.parse(value))};
}

test('disabled, uninstalled, forged, and dry-run executions cannot send or journal',()=>{
  const h=harness({seedConfig:false});
  assert.equal(h.run().state,'disabled');
  assert.equal(h.attempts.packet,0);
  assert.equal(h.run({dryRun:true}).state,'dry_run');
  assert.equal(h.ctx.dispatchWeeklyExtremeWatch().state,'not_registered_clock');
  assert.equal(h.ctx.dispatchWeeklyExtremeWatch({triggerUid:'forged',authMode:'FULL'}).state,'not_registered_clock');
  assert.equal(h.attempts.writes,0);
  assert.equal(h.sent.length,0);
});

test('normal execution reserves before sending, then survives reentrant dispatcher and process restart',()=>{
  const h=harness();
  let concurrent;
  h.c.transport=()=>{
    assert.equal(h.receipts()[0].state,'claimed');
    concurrent=h.run();
    return {status:'accepted',id:89};
  };
  assert.deepEqual(h.run(),{state:'evaluated',attempted:1,outcomes:['accepted']});
  assert.equal(concurrent.attempted,0);
  assert.equal(h.receipts()[0].providerMessageId,89);
  assert.equal(h.sent[0].target,'mock-target');
  assert.match(h.sent[0].body,/WEEKLY EXTREME WATCH\n\nXAGUSD \/ Silver\nWEEKLY HIGH DAY\nFriday/);
  assert.match(h.sent[0].body,/Weekday 13\/52 \(25.0%\) · Day \+ window 3\/52 \(5.8%\)/);
  assert.match(h.sent[0].body,/No fresh verified market context available/);
  assert.match(h.sent[0].body,/Quod acquisitum est, custodi\.$/);
  const restarted=harness({store:h.store});
  assert.equal(restarted.run().attempted,0);
  assert.equal(restarted.sent.length,0);
  assert.equal(restarted.attempts.context,0);
  assert.doesNotMatch(JSON.stringify(h.debug),/mock-target|not-a-real-token/);
});

test('cannot reach the provider unless all grouped claims have been durably read back',()=>{
  const h=harness({packet:edition({windows:[makeWindow('EURUSD'),makeWindow('GOLD')]})});
  h.c.propertyHook=values=>{
    const claims=Object.keys(values).filter(k=>k.includes('RECEIPT_'));
    if (claims.length) h.store.delete(claims[0]);
  };
  assert.throws(()=>h.run(),/could not be verified/);
  assert.equal(h.sent.length,0);
  assert.equal(h.receipts().length,1);
});

test('transport exceptions, ambiguous responses, and abandoned claims are never replayed',()=>{
  for (const transport of [()=>{throw Error('synthetic provider timeout');},()=>({status:'ambiguous'}),()=>({status:'accepted'})]) {
    const h=harness();
    h.c.transport=transport;
    assert.deepEqual(h.run().outcomes,['ambiguous']);
    h.advance(5*MINUTE);
    assert.equal(h.run().attempted,0);
    assert.equal(h.sent.length,1);
  }
  const h=harness();
  h.c.transport=()=>{h.c.lockBusy=true;return {status:'accepted',id:12};};
  assert.deepEqual(h.run().outcomes,['audit_required']);
  assert.equal(h.receipts()[0].state,'claimed');
  assert.equal(harness({store:h.store}).run().attempted,0);
});

test('one explicit rate-limit retry is bounded; other proven rejections are terminal',()=>{
  const h=harness();
  h.c.transport=()=>({status:'rejected',reason:'Telegram explicitly rejected the request (HTTP 429).'});
  assert.deepEqual(h.run().outcomes,['retry']);
  h.advance(4*MINUTE); assert.equal(h.run().attempted,0);
  h.advance(MINUTE); assert.deepEqual(h.run().outcomes,['rejected']);
  h.advance(5*MINUTE); assert.equal(h.run().attempted,0);
  assert.equal(h.sent.length,2);
  const denied=harness();
  denied.c.transport=()=>({status:'rejected',reason:'Telegram explicitly rejected the request (HTTP 403).'});
  assert.deepEqual(denied.run().outcomes,['rejected']);
  denied.advance(5*MINUTE); assert.equal(denied.run().attempted,0);
  assert.equal(denied.sent.length,1);
});

test('passage of time or an owner policy update between claim and send blocks delivery',()=>{
  for (const change of [h=>h.advance(20*MINUTE),h=>h.config({enabled:true,high:false})]) {
    const h=harness();
    h.c.propertyHook=values=>{if(Object.values(values).some(v=>v.includes('"claimed"')))change(h);};
    assert.equal(h.run().attempted,0);
    assert.equal(h.sent.length,0);
  }
});

test('exact lead policy identities still share one durable semantic window receipt',()=>{
  const h=harness({at:'2026-12-18T13:00:00Z'});
  h.config({enabled:true,leadMinutes:120});
  assert.equal(h.run().attempted,1);
  assert.match(h.receipts()[0].id,/\|historical\|120$/);
  assert.match(h.sent[0].body,/120 minutes/);
  h.config({enabled:true,leadMinutes:60});
  h.advance(HOUR);
  assert.equal(h.run().attempted,0);
  assert.equal(h.sent.length,1);
  assert.equal(h.receipts().length,1);
});

test('Silver remains standalone and first, overlapping other instruments consolidate, disabled rows never send',()=>{
  const packet=edition({windows:[makeWindow('GOLD'),makeWindow('GBPUSD'),makeWindow(),makeWindow('EURUSD')]});
  const h=harness({packet});
  h.config({enabled:true,instruments:{EURUSD:{enabled:false}}});
  assert.deepEqual(h.run().outcomes,['accepted','accepted']);
  assert.match(h.sent[0].body,/XAGUSD/);
  assert.doesNotMatch(h.sent[0].body,/GOLD|GBPUSD|EURUSD/);
  assert.match(h.sent[1].body,/GOLD/);
  assert.match(h.sent[1].body,/GBPUSD/);
  assert.doesNotMatch(h.sent[1].body,/XAGUSD|EURUSD/);
  assert.equal(h.receipts().length,3);
});

test('late clock, holiday closure and stale publication never contact the provider',()=>{
  for (const at of ['2026-12-18T14:15:00Z','2026-12-18T15:00:00Z','2026-12-26T05:00:00Z']) {
    const h=harness({at});
    assert.equal(h.run().attempted,0);
    assert.equal(h.attempts.context,0);
  }
  const closed=harness({packet:edition({windows:[makeWindow('XAGUSD','high',{venueStatus:'closed'})]})});
  assert.equal(closed.run().attempted,0);
  assert.equal(closed.sent.length,0);
});

test('material publication changes archive the accepted baseline and emit exactly one event',()=>{
  const profile=(lastWeek,weekday,dayCount)=>({symbol:'XAGUSD',name:'Silver',side:'high',qualification:'descriptive',
    basis:'Same provider spot Bid H1',firstWeek:'2025-12-12',lastWeek,n:52,dayCount,
    windows:[{weekday,startClock:'10:00',endClock:'11:00',count:5}]});
  const h=harness({at:'2026-12-12T05:00:00Z',packet:edition({patterns:[profile('2026-12-04','Thursday',13)]})});
  assert.equal(h.run().attempted,0);
  const more=edition({patterns:[profile('2026-12-11','Friday',14)],sourceSha256:'b'.repeat(64)});
  h.c.packet=more;
  assert.deepEqual(h.run().outcomes,['accepted']);
  assert.match(h.sent[0].body,/WEEKLY EXTREME PATTERN CHANGE/);
  assert.match(h.sent[0].body,/Previous: Thursday 10:00–11:00 ET/);
  assert.match(h.sent[0].body,/New: Friday 10:00–11:00 ET/);
  assert.equal(h.run().attempted,0);
  const history=json(h.ctx.getWeeklyExtremeWatchPatternArchive());
  assert.equal(history[0].previous.windows[0].weekday,'Thursday');
  h.ctx.disableWeeklyExtremeWatch();
  assert.equal(json(h.ctx.getWeeklyExtremeWatchPatternArchive()).length,1);
});

test('owner activation installs precisely one dedicated clock, explicit preview never sends, and disable preserves daily trigger',()=>{
  const h=harness({at:START,seedConfig:false});
  h.triggers.push(h.makeTrigger('sendDailyBriefing','morning'));
  assert.equal(h.ctx.inspectWeeklyExtremeWatch().state,'disabled');
  assert.equal(h.ctx.previewWeeklyExtremeWatch().dueAt,'2026-12-18T14:00:00.000Z');
  assert.match(h.ctx.previewWeeklyExtremeWatch().text,/Window opens in:\n60 minutes/);
  assert.equal(h.attempts.writes,0);
  assert.equal(h.sent.length,0);
  h.c.active='';
  assert.throws(()=>h.ctx.enableWeeklyExtremeWatch(),/authenticated Harmonexus owner/);
  h.c.active='owner';
  assert.equal(h.ctx.enableWeeklyExtremeWatch().sent,false);
  assert.equal(h.ctx.enableWeeklyExtremeWatch().sent,false);
  assert.equal(h.triggers.length,2);
  assert.equal(h.ctx.inspectWeeklyExtremeWatch().registered,true);
  h.advance(FRIDAY);
  assert.equal(h.ctx.dispatchWeeklyExtremeWatch({triggerUid:'clock-wei-1',authMode:'LIMITED'}).attempted,0);
  h.c.effective='somebody-else';
  assert.equal(h.ctx.dispatchWeeklyExtremeWatch({triggerUid:'clock-wei-1',authMode:'FULL'}).attempted,0);
  h.c.effective='owner';
  assert.equal(h.ctx.dispatchWeeklyExtremeWatch({triggerUid:'clock-wei-1',authMode:'FULL'}).attempted,1);
  assert.equal(h.ctx.inspectWeeklyExtremeWatch().latestReceipt.state,'accepted');
  assert.equal(h.ctx.disableWeeklyExtremeWatch().removed,1);
  assert.equal(h.triggers[0].getHandlerFunction(),'sendDailyBriefing');
  assert.equal(h.ctx.dispatchWeeklyExtremeWatch({triggerUid:'clock-wei-1',authMode:'FULL'}).attempted,0);
});
