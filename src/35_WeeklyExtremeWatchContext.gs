/** Optional read-only context for due WEI jobs. Never refresh providers, write sheets, or calculate scores. */
function hxWeiContextIso_(value) {
  if (!(value instanceof Date) && (typeof value!=='string' || !/(?:Z|[+-]\d{2}:\d{2})$/.test(value))) return null;
  const stamp=new Date(value);
  return Number.isFinite(stamp.getTime()) ? stamp.toISOString() : null;
}

function hxWeiContextFresh_(value, now, maxMinutes) {
  const stamp=hxWeiContextIso_(value);
  const age=stamp ? now.getTime()-Date.parse(stamp) : NaN;
  return age>=0 && age<=maxMinutes*60000 ? stamp : null;
}

function hxWeiContextCalendar_(now, symbols) {
  if (typeof hxOperationalCalendar_!=='function') return [];
  const day=hxExecutiveEt_(now,'yyyy-MM-dd'), time=hxExecutiveEt_(now,'HH:mm');
  const calendar=hxOperationalCalendar_(day,time);
  if (!calendar || !Array.isArray(calendar.events) || !calendar.verifiedOn || !calendar.through ||
      !calendar.nextReview || calendar.verifiedOn>day || calendar.nextReview<=day || calendar.through<day) return [];
  const due=hxOperationalDayShift_(calendar.through,1);
  const validUntil=new Date(hxAuctionOffsetTime_([due,calendar.nextReview].sort()[0],'00:00','America/New_York')).toISOString();
  const verifiedAt=new Date(hxAuctionOffsetTime_(calendar.verifiedOn,'00:00','America/New_York')).toISOString();
  return calendar.events.flatMap(event=>{
    if (event.status!=='scheduled' || event.day>calendar.through ||
        !/^https:\/\/(?:www\.)?(?:bls\.gov|bea\.gov|federalreserve\.gov)\/[\w./%-]+$/i.test(String(event.source)) ||
        !/^\d{4}-\d{2}-\d{2}$/.test(String(event.day)) || !/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(String(event.time))) return [];
    const index=new Date(event.day+'T12:00:00Z').getUTCDay();
    if (index<1 || index>5) return []; // Official economic releases here are dated weekday releases.
    const starts=hxAuctionOffsetTime_(event.day,event.time,'America/New_York');
    if (!Number.isFinite(starts) || starts<=now.getTime()) return [];
    const tier=/^(?:fomc|payrolls|cpi)/i.test(String(event.kind))?3:2;
    return [{id:event.id,label:event.label,at:new Date(starts).toISOString(),localDate:event.day,
      week:hxOperationalDayShift_(event.day,5-index),importance:tier,symbols,officialUrl:event.source,
      status:'scheduled',verifiedAt,validUntil,
      relevance:'Can shift '+String(event.channel || 'USD and rate expectations')+' and challenge a developing weekly extreme.'}];
  });
}

function hxWeiContextScores_(now, symbols) {
  if (typeof hxLatestScoreRows_!=='function') return {};
  const rows=hxLatestScoreRows_(), latest={};
  (Array.isArray(rows)?rows:[]).forEach(row=>{
    if (!row || !symbols.includes(String(row.Instrument))) return;
    const symbol=String(row.Instrument), stamp=hxWeiContextFresh_(row['As Of'],now,30);
    if (!stamp || (latest[symbol] && latest[symbol].observedAt>=stamp)) return;
    const source='Harmonexus Instrument Scores';
    const data={verified:true,observedAt:stamp,scoreObservedAt:stamp,source};
    const regime=String(row.Regime || '').toLowerCase();
    if (['bullish','bearish','neutral','fragmented','balanced','transition'].includes(regime) &&
        !/insufficient|unavailable/i.test(String(row.Reliability || ''))) data.regime=row.Regime;
    const raw=row['Score Change'];
    const delta=(typeof raw==='number' || (typeof raw==='string' && raw.trim()!==''))?Number(raw):NaN;
    if (String(row['Material Change']).toLowerCase()==='true' && Number.isFinite(delta) && delta!==0 && Math.abs(delta)<=20)
      data.materialChange='Composite conviction '+(delta>0?'rose ':'fell ')+Math.abs(delta).toFixed(1)+' points.';
    const items=typeof safeJsonCell_==='function' ? safeJsonCell_(row.Contradictions,[]) : [];
    if (Array.isArray(items)) {
      const factor=items.find(value=>value && typeof value.factor==='string' &&
        /^[\p{L}\p{N}][\p{L}\p{N} /()._-]{0,55}$/u.test(value.factor));
      if (factor) data.contradiction=factor.factor+' diverges from the published directional reading.';
    }
    if (data.regime || data.materialChange || data.contradiction) latest[symbol]=data;
  });
  return latest;
}

function hxWeiContextSilver_(now) {
  if (typeof hxSilverLoadPublishedRuntime_!=='function' || typeof hxAuctionUsableNow_!=='function') return null;
  const runtime=hxSilverLoadPublishedRuntime_();
  const auction=hxAuctionUsableNow_(runtime && runtime.operational_intelligence && runtime.operational_intelligence.auction,now);
  // UTC calendar aggregates are a different weekly basis. Do not call them the live ET-session range.
  if (!auction || auction.instrument!=='XAGUSD' || auction.provider!=='OANDA' || auction.windowBasis) return null;
  const stamp=hxWeiContextFresh_(auction.observedAt,now,20);
  if (!stamp) return null;
  const session=auction.daily && auction.daily.sessionDay;
  if (!/^\d{4}-\d{2}-\d{2}$/.test(String(session))) return null;
  const index=new Date(session+'T12:00:00Z').getUTCDay();
  if (index<1 || index>5) return null;
  const week=hxOperationalDayShift_(session,5-index), range=auction.weekly;
  const data={verified:true,observedAt:stamp,source:'OANDA XAG/USD spot midpoint'};
  if (range && auction.weeklyState==='observed_through_close' && Number.isFinite(range.low && range.low.value) &&
      Number.isFinite(range.high && range.high.value) && range.high.value>range.low.value) {
    data.range={low:range.low.value,high:range.high.value,price:Number.isFinite(auction.price)?auction.price:null,
      week,precision:3,source:'OANDA XAG/USD midpoint'};
  }
  if (auction.acceptance==='above') data.confirmation='Completed bars continue to hold above the verified prior session high.';
  else if (auction.acceptance==='below') data.confirmation='Completed bars continue to hold below the verified prior session low.';
  return data.range || data.confirmation ? data : null;
}

function hxWeiWatchContext_(now, symbols) {
  let events=[], liveContext={};
  if (!symbols.length) return {events,liveContext};
  // A missing optional source cannot suppress a qualified historical reminder.
  try { events=hxWeiContextCalendar_(now,symbols); } catch (_) { /* Use validated packaged releases only. */ }
  try { liveContext=hxWeiContextScores_(now,symbols); } catch (_) { /* No market claim. */ }
  if (symbols.includes('XAGUSD')) {
    try {
      const silver=hxWeiContextSilver_(now);
      if (silver) liveContext.XAGUSD={...liveContext.XAGUSD,...silver};
    } catch (_) { /* No current auction claim. */ }
  }
  return {events,liveContext};
}
