/** WSAI-003-R2 · derived observations only. No trigger creation, provider requests or recipients. */
const HX_WSAI_ = Object.freeze({minute:60000, hour:3600000, zone:'America/New_York', prefix:'HX_WSAI_'});

function hxWsaiConfig_(raw) {
  const value = typeof raw==='string' ? hxWeiJson_(raw) : raw;
  const cfg={structural:false,updates:false,patterns:false,absolute:false,leadMinutes:60,symbols:['XAGUSD']};
  if (raw==null) return cfg;
  if (!hxWeiObject_(value) || Object.keys(value).some(k=>!hxWeiOwn_(cfg,k))) throw Error('Invalid structural preferences.');
  const result={...cfg,...value};
  if (['structural','updates','patterns','absolute'].some(k=>typeof result[k]!=='boolean') ||
      ![60,120].includes(result.leadMinutes) || !Array.isArray(result.symbols) ||
      result.symbols.some(s=>!hxWeiSymbol_(s) || !hxWeiOwn_(hxWsaiPublication_().instruments,s))) throw Error('Unsupported structural option.');
  result.symbols=[...new Set(['XAGUSD',...result.symbols])];
  result.absolute=false;
  return result;
}

function configureStructuralWatches(options) {
  hxWeiRequireOwner_();
  if (!hxWeiObject_(options)) throw Error('Supply structural preferences.');
  const props=hxProps_();
  return hxWeiLocked_(LockService.getScriptLock(),()=>{
    const key='HX_WSAI_CONFIG';
    const cfg=hxWsaiConfig_({...hxWsaiConfig_(props.getProperty(key)),...options});
    props.setProperty(key,JSON.stringify(cfg));
    return cfg;
  });
}

function hxWsaiMovement_(row,value) {
  if (!Number.isFinite(value)) return 'Unavailable';
  if (row.point) return Math.round((value+1e-10)/row.point).toString().replace(/\B(?=(\d{3})+(?!\d))/g,',')+' pts';
  return String(value)+' '+(row.unit==='index points'?'index pts':row.unit==='USD per troy ounce'?'USD/oz':'quote units');
}

function hxWsaiClock_(w) {
  return [w.start,w.end].map(n=>String(n%24).padStart(2,'0')+':00').join('–')+' ET';
}

function hxWsaiEnvironment_(book,input,now) {
  if (!input || input.source!==book.source || input.verified!==true || input.provider!=='FXOpen Marginal' ||
      !['bullish','bearish','balance','mixed'].includes(input.long) ||
      !hxWeiContextFresh_(input.as_of,new Date(now),70)) return null;
  const valid=v=>['bullish','bearish','balance','mixed','neutral','fragmented'].includes(v)?v:'unavailable';
  const macro=valid(input.macro), near=valid(input.near);
  const conflict=[macro,near].some(v=>['bullish','bearish'].includes(v)&&['bullish','bearish'].includes(input.long)&&v!==input.long);
  return {trend:input.long,text:'Structure: '+input.long+' · macro: '+macro+' · immediate: '+near+(conflict?' · conflict':'')};
}

function hxWsaiChoices_(row,trend) {
  if (trend==='balance') return ['lower','upper'].filter(k=>row.balance[k]).map(k=>({
    ...row.balance[k],direction:k+' rotation',gross:row.balance.magnitude,duration:null,rotation:true}));
  if (!['bullish','bearish'].includes(trend)) return [];
  const pair=row.patterns['24h'][trend];
  return [pair.primary,pair.secondary].filter(w=>w&&w.weeks>=2).map(w=>({...w,direction:trend+' continuation'}));
}

function hxWsaiWatch_(symbol,row,env,w,at,now,events) {
  const lines=[symbol,env.text,w.direction.toUpperCase(),w.day,hxWsaiClock_(w),
    w.rotation?'Historical reentry · '+w.hits+'/'+w.events+' traversals':'Historical 24H · '+w.weeks+'/'+w.exposed+' exposed weeks'+(w.n<5?' · exploratory':''),
    '','Typical historical movement:',hxWsaiMovement_(row,w.gross)+(w.rotation?' · successful rotations':''),
    'Typical continuation:',Number.isFinite(w.traversal)?w.traversal+' trading hours · successful '+w.direction+'s, all windows':
      Number.isFinite(w.duration)?w.duration+' trading hours':'No qualified continuation duration',
    'Window opens in:',Number.isFinite(at)?Math.ceil((at-now)/60000)+' minutes':'Historical preview only · not scheduled','','STRUCTURAL CONDITIONS',
    w.rotation?'Test the opening-range '+(w.direction.startsWith('lower')?'low':'high')+' and close back inside.':
    'Look for displacement and a close through the prior four-hour boundary. A breach of the origin invalidates the hypothesis.',
    '','CATALYST WATCH',...(events.length?events.slice(0,2).map(e=>e.label+' · '+e.localDate+' '+hxWeiEtPart_(e.at,'HH:mm')+' ET'):
    ['No verified relevant upcoming release.']),'','CIO ASSESSMENT',
    (env.text.includes('conflict')?'Evidence conflicts. ':'')+'Historical inspection only. Wait for fresh price evidence; this is not a forecast.'];
  if (row.status==='context_only') lines.splice(1,0,'Separate quote context only');
  return hxWeiFormatWatch_('WEEKLY STRUCTURAL ANCHOR WATCH',lines);
}

function hxWsaiSessions_(input,now) {
  if (!input || input.calendarVerified!==true ||
      input.provider!== 'FXOpen Marginal' || !Array.isArray(input.sessions) ||
      !/^https:\/\/(?:(?:www|support)\.)?fxopen\.com\//i.test(input.calendarSource||'') ||
      !(Date.parse(input.reviewedAt)<=now && Date.parse(input.validUntil)>now &&
        Date.parse(input.validUntil)-Date.parse(input.reviewedAt)<=8*86400000)) return [];
  return input.sessions.filter(s=>s && s.closed===false && s.holidayReviewed===true && hxWeiDate_(s.date) &&
    hxWeiContextIso_(s.open) && hxWeiContextIso_(s.close) && Date.parse(s.close)>Date.parse(s.open) &&
    Date.parse(s.close)-Date.parse(s.open)<=86400000);
}

/** Reviewed provider intervals must contain the entire ET band. No inferred holiday hours. */
function hxWsaiWindows_(book,symbol,input,now) {
  const row=book.instruments[symbol], env=hxWsaiEnvironment_(book,input,now);
  if (!env || !row || input.symbol!==symbol) return [];
  const result=[];
  for (const s of hxWsaiSessions_(input,now)) {
    for (const w of hxWsaiChoices_(row,env.trend)) {
      // Session labels use the close date. The evening band belongs to the opening ET date.
      const date=w.start>=18?hxWeiEtPart_(Date.parse(s.open),'yyyy-MM-dd'):s.date;
      if (hxWeiWeekday_(date)!==w.day) continue;
      const start=hxAuctionOffsetTime_(date,String(w.start).padStart(2,'0')+':00',HX_WSAI_.zone);
      const end=start+4*HX_WSAI_.hour;
      if (!(now<start && Date.parse(s.open)<=start && Date.parse(s.close)>=end &&
            Date.parse(s.close)-Date.parse(s.open)<=86400000 && end<=Date.parse(input.validUntil)) ||
          hxWeiEtPart_(start,'HH:mm')!==hxWsaiClock_(w).slice(0,5) ||
          hxWeiEtPart_(end,'HH:mm')!==hxWsaiClock_(w).slice(6,11)) continue;
      result.push({w,env,start,end,localDate:date,week:hxWeiWeek_(s.date)});
    }
  }
  return result.sort((a,b)=>a.start-b.start);
}

function hxWsaiBrief_(now,raw) {
  const book=typeof hxWsaiBook_==='function'?hxWsaiBook_():hxWsaiPublication_(),row=book.instruments.XAGUSD;
  if (!row || now<Date.parse(book.through+'T22:00:00Z')) return [];
  const env=raw?.symbol==='XAGUSD'?hxWsaiEnvironment_(book,raw,now):null;
  const windows=hxWsaiWindows_(book,'XAGUSD',raw,Number(now));
  const next=windows[0];
  const rotation=row.balance;
  const refs=['bullish','bearish'].map(d=>hxWsaiChoices_(row,d)[0]).filter(Boolean);
  return ['XAGUSD · '+(env?env.text:'current structure unverified')+' · historical only',
    ...refs.map(w=>w.direction+' · '+w.day+' '+hxWsaiClock_(w)+' · '+hxWsaiMovement_(row,w.gross)+
      (w.rotation?' successful rotation':(w.n<5?' · exploratory':' · 24H'))),
    'Rotation · lower '+rotation.lower.day+' '+hxWsaiClock_(rotation.lower)+' · upper '+rotation.upper.day+' '+hxWsaiClock_(rotation.upper),
    'Next inspection: '+(next?next.localDate+' '+hxWsaiClock_(next.w):'await verified structure and session hours.')];
}

/** No-send replay of a dated reference. A replay never qualifies a real dispatch. */
function previewWeeklyStructuralWatch(direction) {
  hxWeiRequireOwner_();
  const result=hxWsaiReplay_(direction);
  if (result.text) console.log(result.text);
  return result;
}

function hxWsaiReplay_(direction) {
  const book=hxWsaiPublication_(), row=book.instruments.XAGUSD, at=Date.parse(row.inspection.start);
  if (direction==='bullish' || direction==='bearish') {
    const primary=hxWsaiChoices_(row,direction)[0];
    return {sent:false,scheduled:false,state:'historical reference',text:hxWsaiWatch_('XAGUSD',row,
      {text:'Historical '+direction+' cohort · not a live assessment'},primary,null,null,[])};
  }
  const when=at-HX_WSAI_.hour;
  const w=hxWsaiChoices_(row,row.snapshot.long).find(x=>x.day===hxWeiWeekday_(row.inspection.start.slice(0,10)) &&
    hxWsaiClock_(x).startsWith(row.inspection.start.slice(11,16)));
  if (!w) return {sent:false,state:'no_reference'};
  const events=row.events.filter(e=>Date.parse(e.time)>at).map(e=>({label:e.events.join(' + '),
    at:Date.parse(e.time),localDate:e.time.slice(0,10)}));
  const text=hxWsaiWatch_('XAGUSD',row,{text:'Archived '+row.snapshot.long+' · not a live assessment'},w,at,when,events);
  return {sent:false,scheduled:false,state:'dated replay only',text};
}
