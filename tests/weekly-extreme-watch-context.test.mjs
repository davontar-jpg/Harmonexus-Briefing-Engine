import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const file=new URL('../src/35_WeeklyExtremeWatchContext.gs',import.meta.url);
const now=new Date('2026-12-18T14:00:00Z'), except=()=>{throw Error('unavailable');};
const value=context=>JSON.parse(JSON.stringify(context));

function load({calendar, rows=[], auction, unavailable=false}={}) {
  const calls={scores:0,runtime:0,calendar:0};
  const env=vm.createContext({Date,hxExecutiveEt_:(_,pattern)=>pattern==='HH:mm'?'09:00':'2026-12-18',
    hxOperationalCalendar_:()=>{calls.calendar++;return calendar;},
    hxOperationalDayShift_:(day,n)=>new Date(Date.parse(day+'T12:00:00Z')+n*86400000).toISOString().slice(0,10),
    hxAuctionOffsetTime_:(day,time)=>Date.parse(day+'T'+time+':00-05:00'),
    hxLatestScoreRows_:()=>{calls.scores++;if (unavailable) return except();return rows;},
    safeJsonCell_:item=>JSON.parse(item),
    hxSilverLoadPublishedRuntime_:()=>{calls.runtime++;return {operational_intelligence:{auction}};},
    hxAuctionUsableNow_:(input,clock)=>input && input.state==='current_verified_observation' && input.environment==='live' &&
      clock-Date.parse(input.observedAt)<=20*60000?input:null});
  vm.runInContext(readFileSync(file,'utf8'),env);
  return {read:(symbols)=>value(env.hxWeiWatchContext_(now,symbols)),calls};
}

const event={status:'scheduled',label:'Nonfarm payrolls',kind:'payrolls',id:'nfp',channel:'USD and rates',
  day:'2026-12-18',time:'10:30',source:'https://www.bls.gov/schedule/news_release/empsit.htm'};
const calendar={events:[event],verifiedOn:'2026-12-12',nextReview:'2026-12-30',through:'2026-12-31'};
const score={Instrument:'XAGUSD',Regime:'Bullish','As Of':'2026-12-18T13:58:00Z','Score Change':2.1,
  'Material Change':true,Contradictions:'[{"factor":"Open interest"}]'};
const auction={state:'current_verified_observation',environment:'live',instrument:'XAGUSD',provider:'OANDA',
  observedAt:'2026-12-18T13:50:00Z', price:54, weeklyState:'observed_through_close', daily:{sessionDay:'2026-12-18'},
  weekly:{low:{value:49},high:{value:56}},acceptance:'above'};

test('only due registered symbols read fresh scores and provider-aligned Silver range; no inputs can set adaptive',()=>{
  const {read,calls}=load({calendar,auction,rows:[{...score,Instrument:'EURUSD','As Of':'2026-12-18T14:02:00Z'},score]});
  const data=read(['XAGUSD','EURUSD']);
  assert.deepEqual(calls,{scores:1,runtime:1,calendar:1});
  assert.equal(data.events[0].at,'2026-12-18T15:30:00.000Z');
  assert.equal(data.events[0].week,'2026-12-18');
  assert.equal(data.events[0].importance,3);
  assert.equal(data.liveContext.EURUSD,undefined);
  const silver=data.liveContext.XAGUSD;
  assert.equal(silver.scoreObservedAt,'2026-12-18T13:58:00.000Z');
  assert.equal(silver.range.source,'OANDA XAG/USD midpoint');
  assert.equal(silver.range.week,'2026-12-18');
  assert.match(silver.materialChange,/2\.1 points/);
  assert.match(silver.contradiction,/^Open interest/);
  assert.match(silver.confirmation,/verified prior session high/);
  assert.equal(silver.adaptive,undefined);
});

test('retired tentative or unverified calendar and stale, UTC or no-market observations do not leak into the reminder',()=>{
  for (const context of [
    {calendar:{...calendar,nextReview:'2026-12-18'},auction:{...auction,observedAt:'2026-12-18T13:00:00Z'}},
    {calendar:{...calendar,events:[{...event,status:'tentative'},{...event,source:'https://not-official.example/news'}]},
      auction:{...auction,provider:'biquote',windowBasis:'UTC calendar windows'}},
    {calendar:{...calendar,events:[{...event,time:'07:00'}]},auction:{...auction,environment:'practice'}},
  ]) {
    assert.deepEqual(load({...context,rows:[{...score,'As Of':'2026-12-18T12:00:00Z'}]}).read(['XAGUSD']),{events:[],liveContext:{}});
  }
  assert.deepEqual(load({unavailable:true}).read(['XAGUSD']),{events:[],liveContext:{}});
});

test('context reads are skipped for an empty set, and no Silver runtime read for FX-only watches',()=>{
  const {read,calls}=load({calendar,auction,rows:[score]});
  assert.deepEqual(read([]),{events:[],liveContext:{}});
  assert.deepEqual(calls,{scores:0,runtime:0,calendar:0});
  read(['EURUSD']);
  assert.deepEqual(calls,{scores:1,runtime:0,calendar:1});
});
