/** WSAI-004: one dedicated derived range, no provider credentials and no changes to existing sheets. */
const HX_WS_TAB_='WSAI_Publication';
const HX_WS_HEAD_=['Revision','Payload','Context','PriorRevision','PriorPayload'];
const HX_WS_BIND_='6f90b393f06fd6cb0612b3cb9bf6f4b2d968b725523c7024130ee421f1e29101';

function hxWsaiSheet_(id,create) {
  if (!id || hxWeiDigest_(ScriptApp.getScriptId()+'|'+id)!==HX_WS_BIND_) throw Error('Structural binding mismatch');
  const ss=SpreadsheetApp.openById(id);
  let tab=ss.getSheetByName(HX_WS_TAB_);
  if (!tab && create) {
    tab=ss.insertSheet(HX_WS_TAB_);
    tab.getRange(1,1,1,5).setValues([HX_WS_HEAD_]);
    tab.hideSheet();
  }
  if (!tab || tab.getLastRow()>2 || tab.getLastColumn()!==5 ||
      JSON.stringify(tab.getRange(1,1,1,5).getValues()[0])!==JSON.stringify(HX_WS_HEAD_)) throw Error('Unexpected structural range');
  return tab;
}

function hxWsaiDecode_(revision,payload) {
  if (!/^[a-f0-9]{64}$/.test(revision) || typeof payload!=='string' || payload.length>46000 ||
      !/^[A-Za-z0-9+\/]+={0,2}$/.test(payload)) throw Error('Invalid structural packet');
  const bytes=Utilities.base64Decode(payload);
  const raw=Utilities.ungzip(Utilities.newBlob(bytes,'application/x-gzip','weekly.gz')).getDataAsString();
  if (raw.length>400000 || hxWeiDigest_(raw)!==revision) throw Error('Structural digest mismatch');
  const v=JSON.parse(raw);
  hxWsaiCheckWeek_(v,hxWsaiPublication_());
  return v;
}

function hxWsaiCheckWeek_(v,book) {
  const seed=book.instruments.XAGUSD, delta=(Date.parse(v.through)-Date.parse(book.through))/604800000;
  const holiday=v.notices?.includes('en/news/trading-hours-for-christmas-and-new-year/');
  const settlement=holiday && ({'2026-12-25':'2026-12-24T13:45:00-05:00','2027-01-01':'2026-12-31T17:00:00-05:00'})[v.through];
  const closedFriday=holiday && v.through==='2026-12-25' && v.closures?.join()==='2027-01-01';
  if (v.schema!=='wsai.week.v1'||v.base!==book.source||!Number.isInteger(delta)||delta<1||
      v.weeks!==seed.weeks+delta||!(v.candidates>=6910 && v.episodes>=699)||
      !hxWeiDate_(v.through)||(settlement?v.snapshot.as_of!==settlement:v.snapshot.as_of.slice(0,10)!==v.through) ||
      !['balance','mixed','bullish','bearish'].includes(v.snapshot.long)||
      !Array.isArray(v.sessions)||!Array.isArray(v.reviewRequired)||
      v.reviewRequired.some(day=>!hxWeiDate_(day)||Date.parse(day)<=Date.parse(v.through)||
          Date.parse(day)>Date.parse(v.through)+604800000)||
      !/^https:\/\/support\.fxopen\.com\//.test(v.calendarSource)) throw Error('Unverified structural edition');
  if (v.sessions.length && (v.sessions.length>5 || (!v.reviewRequired.length && v.sessions.length!==(closedFriday?4:5)) ||
      v.historical?.length!==20 || v.historical.some((s,i)=>
        !hxWeiDate_(s.date)||!s.historical||s.closed!==false||!(Date.parse(s.close)>Date.parse(s.open))||
        (i>0 && Date.parse(s.open)<=Date.parse(v.historical[i-1].close))||
        (i===19 && Date.parse(s.close)!==Date.parse(v.snapshot.as_of))) || v.sessions.some((s,i)=>{
    const day=new Date(Date.parse(v.through)+(i+3)*86400000).toISOString().slice(0,10);
    const prior=new Date(Date.parse(day)-86400000).toISOString().slice(0,10);
    return s.date!==day || v.reviewRequired.some(d=>d<=day) || s.closed!==false || s.holidayReviewed!==true ||
      Date.parse(s.open)!==hxAuctionOffsetTime_(prior,'18:00','America/New_York') ||
      Date.parse(s.close)!==hxAuctionOffsetTime_(day,'17:00','America/New_York');
  }))) throw Error('Unreviewed session inventory');
  for (const h of ['24h','3','5','10','20']) for (const side of ['bullish','bearish']) {
    const p=v.patterns[h][side];
    for (const w of [p.primary,p.secondary]) {
      if (!['Sunday','Monday','Tuesday','Wednesday','Thursday','Friday'].includes(w.day)||
          ![0,4,8,12,16,20].includes(w.start)||w.end!==w.start+4||!(w.weeks>0&&w.weeks<=w.exposed&&w.exposed<=v.weeks)||
          !(w.positive>=0&&w.positive<=w.n&&w.n>=w.weeks)||!Number.isFinite(w.gross)||!Number.isFinite(w.post)||
          w.gross<=0||w.post<0||w.gross!==v.grid[h][side][w.day+' '+String(w.start).padStart(2,'0')].gross)
        throw Error('Invalid structural cell');
    }
    if (p.primary.weeks<seed.patterns['24h'][side].primary.weeks && h==='24h') throw Error('Evidence diminished');
  }
  if (![v.balance.lower,v.balance.upper].every(w=>w.hits>0&&w.events>=w.hits&&w.end===w.start+4))
    throw Error('Missing rotation evidence');
  if (v.absolute || v.through>='2026-12-25') hxWsaiAbsoluteGate_(v);
}

function hxWsaiAbsoluteGate_(v) {
  const packet=v.absolute.schedule, sample=v.absolute.periods['52'];
  const from=Date.parse(packet.publishedAt), until=Date.parse(packet.validUntil);
  const friday=new Date(Date.parse(v.through)+604800000).toISOString().slice(0,10);
  const verified=(side,w)=>sample.extremes[side].primary.concat(sample.extremes[side].joint).some(j=>j.day===w.weekday && j.start===w.startClock &&
    j.end===w.endClock && j.count===w.count);
  if (sample.n!==52 || sample.elapsed!==52 || sample.last_week!==v.through ||
      packet.schema!=='harmonexus.wei.watch.v1' || !/^[a-f0-9]{64}$/.test(packet.sourceSha256) ||
      !(from>=Date.parse(v.snapshot.as_of) && from<until) || until!==hxAuctionOffsetTime_(friday,'17:00','America/New_York') ||
      packet.events.length || packet.patterns.map(p=>p.side).sort().join()!=='high,low' ||
      packet.patterns.some(p=>p.symbol!=='XAGUSD'||p.name!=='Silver'||p.lastWeek!==v.through||p.n!==52||
        !p.windows.length||p.windows.some(w=>!verified(p.side,w))) ||
      packet.windows.length>50 || packet.windows.some(w=>w.symbol!=='XAGUSD'||w.name!=='Silver'||w.week!==friday||
        w.n!==52||!hxWeiWindowValid_(w,from,until)||!verified(w.side,w)||
        !v.sessions.some(s=>Date.parse(s.open)<=Date.parse(w.start)&&Date.parse(w.end)<=Date.parse(s.close))))
    throw Error('Unverified absolute publication');
}

function hxWsaiBook_() {
  const book=hxWsaiPublication_();
  const props=hxProps_(), release=hxWeiJson_(props.getProperty('HX_WSAI_RELEASE'));
  if (!release?.workbook) return book;
  const [revision,body]=hxWsaiSheet_(release.workbook,false).getRange(2,1,1,2).getValues()[0];
  if (release.source!==revision) throw Error('Structural edition not committed');
  const v=hxWsaiDecode_(revision,body);
  Object.assign(book.instruments.XAGUSD,{patterns:v.patterns,balance:v.balance,snapshot:v.snapshot,weeks:v.weeks});
  return {...book,through:v.through,source:revision,sessions:v.sessions,historical:v.historical,calendarSource:v.calendarSource,
    absolute:v.absolute,reviewRequired:v.reviewRequired};
}

/** Owner only, data promotion only. No arbitrary sheet, source edit, schedule change, or delivery. */
function promoteStructuralEdition(id,revision,body) {
  hxWeiRequireOwner_();
  const v=hxWsaiDecode_(revision,body),now=Date.now();
  const close=hxAuctionOffsetTime_(v.through,'17:00','America/New_York');
  if (!(close+21600000<=now && now<close+8*86400000)) throw Error('Unsettled or obsolete structural edition');
  return hxWeiLocked_(LockService.getScriptLock(),()=>{
    const props=hxProps_(), key='HX_WSAI_RELEASE';
    const old=hxWeiJson_(props.getProperty(key));
    if (old && old.source!==revision && old.through>=v.through) throw Error('Structural release rollback refused');
    const tab=hxWsaiSheet_(id,true),range=tab.getRange(2,1,1,5),before=range.getValues()[0];
    if (before[0]!==revision) {
      if (before[0] && before[0]!==old?.source) throw Error('Unknown active structural edition');
      if (before[0]) hxWsaiDecode_(before[0],before[1]);
      range.setValues([[revision,body,JSON.stringify({source:revision,publishedAt:new Date(now).toISOString()}),before[0],before[1]]]);
      SpreadsheetApp.flush();
    }
    const after=range.getValues()[0];
    if (after[0]!==revision||after[1]!==body) throw Error('Structural write not verified');
    const lease={workbook:id,source:revision,previous:after[3]||null,through:v.through,from:new Date(close+21600000).toISOString(),
      until:new Date(close+8*86400000).toISOString(),enabled:true};
    hxWeiStore_(props,{[key]:JSON.stringify(lease)});
    return {through:v.through,revision,verified:hxWsaiBook_().source===revision,reviewRequired:v.reviewRequired,sent:false};
  });
}

function inspectStructuralRelease() {
  hxWeiRequireOwner_();
  const props=hxProps_(), book=hxWsaiBook_(), cfg=hxWsaiConfig_(props.getProperty('HX_WSAI_CONFIG'));
  const lease=hxWeiJson_(props.getProperty('HX_WSAI_RELEASE'));
  const input=hxWsaiInput_(props,'XAGUSD');
  const now=Date.now();
  const watches=hxWsaiWindows_(book,'XAGUSD',input,now);
  const t=inspectWeeklyExtremeWatch();
  const previous=hxWeiJson_(props.getProperty(hxWeiReceiptKey_({slotId:'wsai|XAGUSD|watch|'+Date.parse('2026-12-22T01:00:00Z')})));
  const preview=book.absolute && hxWeiPreviewFrom_(book.absolute.schedule,t.config,now,'XAGUSD');
  const receipts=Object.entries(props.getProperties()).filter(([k])=>k.startsWith(hxWeiKey_('RECEIPT_')))
    .map(([,r])=>hxWeiJson_(r)).filter(Boolean).sort((a,b)=>b.at-a.at).slice(0,12)
    .map(r=>({kind:r.band?.kind||(r.id?.startsWith('wei|pattern|')?'absolute_pattern':
      r.id?.includes('|pattern|')?'structural_pattern':'other'),start:r.band?.start||null,at:r.at,state:r.state,accepted:!!r.providerMessageId}));
  return {source:book.source,through:book.through,until:lease?.until||null,policy:cfg,
    receipts,dec21:previous?.state||null,absoluteState:t.state,nextAbsolute:preview?.dueAt||null,
    sessionCount:book.sessions?.length||0,registered:t.registered,count:t.managedTriggerCount,
    telegramConfigured:t.telegramConfigured,scan:t.lastScan,monitor:hxWeiJson_(props.getProperty('HX_WSAI_HEALTH')),
    regime:hxWsaiEnvironment_(book,input,now)?.trend||null,next:watches[0]?.start||null,sent:false};
}

// Publish health only from a registered clock; never include identities, settings or transport logs.
function hxWsaiPulse_(props,state,at) {
  const lease=hxWeiJson_(props.getProperty('HX_WSAI_RELEASE'));
  if (!lease?.workbook) return;
  hxWeiLocked_(LockService.getScriptLock(),()=>{
    const tab=hxWsaiSheet_(lease.workbook,false);
    if (tab.getRange(2,1).getValue()!==lease.source) return;
    const cell=tab.getRange(2,3),prior=hxWeiJson_(cell.getValue())||{};
    const h=hxWeiJson_(props.getProperty('HX_WSAI_HEALTH'));
    const policy=hxWsaiConfig_(props.getProperty('HX_WSAI_CONFIG'));
    const pulse={at:new Date(at).toISOString(),state,observation:h?.source===lease.source?h.state:'awaiting_session',
      continuation:policy.updates===true,expires:lease.until};
    cell.setValue(JSON.stringify({...prior,source:lease.source,pulse}));
  });
}

function startStructuralContinuity() {
  hxWeiRequireOwner_();
  const t=inspectStructuralRelease();
  if (!t.registered || t.count!==1 || !t.telegramConfigured || !t.until || Date.parse(t.until)<=Date.now())
    throw Error('No eligible owner clock or publication');
  if (!hxProps_().getProperty('HX_WSAI_CONFIG'))
    configureStructuralWatches({structural:true,patterns:true,updates:false,absolute:true,leadMinutes:60});
  return inspectStructuralRelease();
}
