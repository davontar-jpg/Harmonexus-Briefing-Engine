import {test} from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync,readdirSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {gzipSync,gunzipSync} from 'node:zlib';

function engine(){
  const c=vm.createContext({Date,Utilities:{base64Decode:x=>Buffer.from(x,'base64'),newBlob:b=>b,
    ungzip:b=>({getDataAsString:()=>gunzipSync(b).toString()}),DigestAlgorithm:{SHA_256:'sha256'},
    Charset:{UTF_8:'utf8'},computeDigest:(a,x)=>Array.from(createHash(a).update(x).digest())}});
  for(const file of readdirSync('src').filter(f=>/^(3[2-9]|4[01])_/.test(f)))
    vm.runInContext(readFileSync('src/'+file,'utf8'),c);
  return c;
}

test('a renewed weekly schedule supersedes the frozen archive without a second clock',()=>{
  const c=engine(), packet={validUntil:'2027-01-01T22:00:00Z'};
  c.hxProps_=()=>({getProperty:()=>true});
  c.hxWsaiBook_=()=>({absolute:{schedule:packet}});
  assert.equal(c.hxWeiActiveSchedule_(),packet);
  c.hxWsaiBook_=()=>{throw Error('digest mismatch');};
  assert.throws(()=>c.hxWeiActiveSchedule_(),/digest/);
});

test('workstation context requires exact edition, reviewed H1 close, native count and freshness',()=>{
  const c=engine(), H=3600000;
  const slots=Array.from({length:21},(_,i)=>({open:new Date(i*24*H).toISOString(),
    close:new Date((i*24+23)*H).toISOString(),closed:false,holidayReviewed:true}));
  const book={source:'edition',historical:slots.slice(0,20),sessions:slots.slice(20)};
  const v={state:'closed',end:481*H,hours:461,source:'edition',long:'balance',medium:'mixed',near:'bullish'};
  const gate=(patch={},ms=120000)=>c.hxWsaiContextValid_({...v,...patch},book,v.end+ms);
  assert.equal(gate(),true);
  for(const patch of [{source:'old'},{hours:460},{near:'unknown'},{state:'historical'}])
    assert.equal(gate(patch),false);
  assert.equal(gate({},-1),false);
  assert.equal(gate({},21*60000),false);
  book.sessions[0].closed=true;
  assert.equal(gate(),false);
});

test('inclusive provider endpoint cannot contaminate a closed H1 slice',()=>{
  const c=engine();
  const data={s:'ok',t:[0,3600],o:[4,2],h:[5,6],l:[3,1],c:[5,2],v:[1,2]};
  c.UrlFetchApp={fetch:()=>({getResponseCode:()=>200,getContentText:()=>JSON.stringify(data)})};
  assert.equal(c.hxWsaiHourSlice_(0,3600000).length,1);
  data.t[1]=7200;
  assert.throws(()=>c.hxWsaiHourSlice_(0,3600000));
});

test('hourly windows require complete closed bars; weekly boundary and unfinished candles',()=>{
  const c=engine(), H=3600000, bars=[], slots=[];
  let at=Date.parse('2026-11-23T00:00:00Z');
  for(let i=0;i<21;i++){
    const open=at;
    for(let j=0;j<23;j++,at+=H) bars.push({t:at,end:at+H,o:10,c:10,h:11,l:9});
    slots.push({date:new Date(open).toISOString().slice(0,10),open:new Date(open).toISOString(),
      close:new Date(at).toISOString(),holidayReviewed:true,closed:false});
    at+=H;
  }
  const end=bars.at(-1).end;
  const v=c.hxWsaiClosed_([...bars,{t:end,end:end+H,c:100}],slots,end);
  assert.equal(v.long,'balance');
  assert.equal(v.bar.end,end);
  slots[2].close=new Date(Date.parse(slots[2].close)-15*60000).toISOString();
  assert.throws(()=>c.hxWsaiClosed_(bars,slots,end));
  slots[2].historical=true;
  assert.equal(c.hxWsaiClosed_(bars,slots,end).long,'balance');
  assert.throws(()=>c.hxWsaiClosed_(bars.slice(1),slots,end));
  slots.at(-1).holidayReviewed=false;
  assert.throws(()=>c.hxWsaiClosed_(bars,slots,end));
});

test('calendar hold never attempts fetching or delivery',()=>{
  const c=engine(), log={};
  c.hxWsaiRefresh_({props:{getProperty:k=>log[k],setProperty:(k,v)=>log[k]=v}},{sessions:[]},{},Date.now());
  assert.equal(JSON.parse(log.HX_WSAI_HEALTH).state,'calendar_hold');
});

test('edition promotion rejects digest drift, coverage loss, source drift and false session review',()=>{
  const c=engine(), book=c.hxWsaiPublication_(), silver=book.instruments.XAGUSD;
  const patterns={},grid={};
  for(const h of ['24h','3','5','10','20']){
    patterns[h]=silver.patterns['24h'];
    grid[h]={bullish:{},bearish:{}};
    for(const side of Object.keys(grid[h])) for(const level of ['primary','secondary']){
      const w=patterns[h][side][level];
      grid[h][side][w.day+' '+String(w.start).padStart(2,'0')]=w;
    }
  }
  const v={schema:'wsai.week.v1',through:'2026-12-18',weeks:103,candidates:6981,episodes:705,
    base:book.source,calendarSource:'https://support.fxopen.com/fixture',snapshot:silver.snapshot,
    sessions:[],reviewRequired:['2026-12-25'],balance:silver.balance,patterns,grid};
  const raw=JSON.stringify(v),payload=gzipSync(raw).toString('base64');
  assert.equal(c.hxWsaiDecode_(c.hxWeiDigest_(raw),payload).through,v.through);
  assert.throws(()=>c.hxWsaiDecode_('d'.repeat(64),payload));
  for(const patch of [{through:'2026-12-04'},{base:'wrong'},{weeks:104},{sessions:[{}]},{episodes:698}])
    assert.throws(()=>c.hxWsaiCheckWeek_({...v,...patch},book));
});
