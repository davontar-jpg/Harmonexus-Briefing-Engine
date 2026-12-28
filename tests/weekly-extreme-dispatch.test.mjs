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

test('legacy jobs cannot send even if prior configuration, publication and pending jobs survive',()=>{
  const h=harness();
  assert.equal(h.run().attempted,0);
  for (const kind of ['pattern','watch','structural']) {
    const result=h.ctx.hxWeiRunJob_({kind,members:[{slotId:'wsai|XAGUSD|old'}],
      text:'WEEKLY EXTREME WATCH'},'v1',null,{...h.deps,structuralCurrent:()=>true},'mock-target');
    assert.equal(result.state,'retired');
  }
  assert.equal(h.attempts.packet,0);
  assert.equal(h.sent.length,0);
  assert.deepEqual(h.receipts(),[]);
});

test('permanent retirement invalidates pending work without deleting shared triggers or receipts',()=>{
  const h=harness(), original=h.triggers.slice();
  h.ctx.hxWsaiConfig_=()=>({structural:true,patterns:true,absolute:true});
  h.props.setProperty(PREFIX+'PENDING_1','old');
  h.props.setProperty(PREFIX+'LOOKAHEAD','old');
  h.props.setProperty(PREFIX+'RECEIPT_old','{}');
  assert.throws(()=>h.ctx.enableWeeklyExtremeWatch(),/retired/);
  const result=h.ctx.disableWeeklyExtremeWatch();
  assert.equal(result.remaining,0);
  assert.equal(h.props.getProperty(PREFIX+'PENDING_1'),null);
  assert.equal(h.props.getProperty(PREFIX+'LOOKAHEAD'),null);
  assert.equal(h.props.getProperty(PREFIX+'RECEIPT_old'),'{}');
  assert.deepEqual(h.triggers,original);
  assert.equal(JSON.parse(h.props.getProperty('HX_WSAI_CONFIG')).absolute,false);
  assert.equal(h.run().attempted,0);
});
