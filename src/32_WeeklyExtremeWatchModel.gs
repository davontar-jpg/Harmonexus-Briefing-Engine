/** Pure planning and rendering. The dispatcher owns all state, authorization, and I/O. */
const HX_WEI_WATCH_POLICY_ = Object.freeze({graceMs:15*60000, maxMarketAgeMs:30*60000,
  maxPublicationMs:16*86400000, patternGraceMs:36*3600000, textLimit:3800});

function hxWeiRecord_(value) { return Boolean(value && typeof value==='object' && !Array.isArray(value)); }

function hxWeiStamp_(value) {
  if (typeof value==='number') return Number.isFinite(value) ? value : NaN;
  if (value instanceof Date) return value.getTime();
  if (typeof value!=='string' || !/^\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d(?:\.\d{1,3})?)?(?:Z|[+-]\d\d:\d\d)$/.test(value)) return NaN;
  return Date.parse(value);
}

function hxWeiText_(value, limit) {
  return typeof value==='string' ? value.replace(/[\u0000-\u001F\u007F-\u009F\u202A-\u202E\u2066-\u2069]/g,' ')
    .replace(/\s+/g,' ').trim().slice(0,limit).trim() : '';
}

function hxWeiDate_(value) {
  if (typeof value!=='string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const day=new Date(value+'T12:00:00Z');
  return Number.isFinite(day.getTime()) && day.toISOString().slice(0,10)===value;
}

function hxWeiWeekday_(value) {
  return ['Sunday','Monday','Tuesday','Wednesday','Thursday','Friday','Saturday'][new Date(value+'T12:00:00Z').getUTCDay()];
}

function hxWeiWeek_(value) {
  if (!hxWeiDate_(value)) return '';
  const day=new Date(value+'T12:00:00Z');
  return new Date(day.getTime()+((5-day.getUTCDay()+7)%7)*86400000).toISOString().slice(0,10);
}

function hxWeiEtPart_(millis, pattern) {
  if (typeof Utilities!=='undefined' && typeof Utilities.formatDate==='function')
    return Utilities.formatDate(new Date(millis),'America/New_York',pattern);
  return '';
}

function hxWeiClock_(value, end) {
  return typeof value==='string' && (/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(value) || (end && value==='24:00'));
}

function hxWeiSymbol_(value) { return typeof value==='string' && /^[A-Z][A-Z0-9]{1,15}$/.test(value); }
function hxWeiSide_(side) { return side==='high' || side==='low'; }
function hxWeiCount_(value, lo, hi) { return Number.isInteger(value) && value>=lo && value<=hi; }

function hxWeiWindowKey_(row) { return [row.weekday,row.startClock,row.endClock].join('@'); }

function hxWeiWatchId_(row, lead, kind) {
  return ['wei','watch',row.symbol,row.week,row.side,hxWeiWindowKey_(row),kind,lead].join('|');
}

function hxWeiSlotId_(row) {
  return ['wei','slot',row.symbol,row.week,row.side,hxWeiWindowKey_(row)].join('|');
}

function hxWeiWindowValid_(row, published, expires) {
  if (!hxWeiRecord_(row) || !hxWeiSymbol_(row.symbol) || !hxWeiText_(row.name,72) || !hxWeiSide_(row.side) ||
      (row.role!=='primary' && row.role!=='secondary') || row.watchClass!=='historical' || row.venueStatus==='closed' ||
      row.closed===true || !hxWeiDate_(row.localDate) || hxWeiWeekday_(row.localDate)!==row.weekday || row.weekday==='Saturday' ||
      hxWeiWeek_(row.localDate)!==row.week || !hxWeiClock_(row.startClock,false) || !hxWeiClock_(row.endClock,true) ||
      !hxWeiCount_(row.n,13,900) || !hxWeiCount_(row.dayCount,2,row.n) || !hxWeiCount_(row.count,2,row.dayCount)) return false;
  const start=hxWeiStamp_(row.start), end=hxWeiStamp_(row.end);
  return start>=published && start<expires && end>start && end-start<=4*3600000 &&
    hxWeiEtPart_(start,'yyyy-MM-dd')===row.localDate && hxWeiEtPart_(start,'HH:mm')===row.startClock &&
    hxWeiEtPart_(end,'HH:mm')===(row.endClock==='24:00' ? '00:00' : row.endClock);
}

function hxWeiEnabled_(config, symbol, side, role) {
  const overrides=hxWeiRecord_(config.instruments) && Object.prototype.hasOwnProperty.call(config.instruments,symbol)
    ? config.instruments[symbol] : null;
  if (config[side]===false || (role==='primary' && config.primary===false) ||
      (overrides && (overrides.enabled===false || overrides[side]===false || (role && overrides[role]===false)))) return false;
  return role!=='secondary' || config.secondary===true || (overrides && overrides.secondary===true);
}

function hxWeiFrequency_(count, n) { return count+'/'+n+' ('+(count*100/n).toFixed(1)+'%)'; }

function hxWeiOfficialUrl_(value) {
  return typeof value==='string' && /^https:\/\/(?:www\.)?(?:bls\.gov|bea\.gov|federalreserve\.gov|bankofengland\.co\.uk|ecb\.europa\.eu)(?:\/[\w.%\/-]*)?$/i.test(value);
}

function hxWeiEventRows_(row, now, packetEvents, currentEvents) {
  const merged=new Map(), start=hxWeiStamp_(row.start), end=hxWeiStamp_(row.end);
  const currentRows=Array.isArray(currentEvents)?currentEvents.slice(0,250):[];
  const currentIds=new Set(currentRows.filter(e=>hxWeiRecord_(e) && hxWeiOfficialUrl_(e.officialUrl) &&
    Number.isFinite(hxWeiStamp_(e.verifiedAt)) && hxWeiStamp_(e.verifiedAt)<=now && hxWeiStamp_(e.validUntil)>now &&
    ['scheduled','tentative','cancelled','canceled','postponed'].includes(e.status) && hxWeiText_(e.id,100)).map(e=>e.id));
  const evaluation=[...currentRows.map(e=>[e,true]),
    ...(Array.isArray(packetEvents)?packetEvents.slice(0,250).map(e=>[e,false]):[])];
  evaluation.forEach(([event, current])=>{
    if (!hxWeiRecord_(event) || !hxWeiOfficialUrl_(event.officialUrl) || !hxWeiDate_(event.localDate) ||
        event.localDate<row.localDate || event.week!==row.week || hxWeiWeek_(event.localDate)!==event.week ||
        !Array.isArray(event.symbols) || !event.symbols.includes(row.symbol) || (!current && currentIds.has(event.id))) return;
    const verified=hxWeiStamp_(event.verifiedAt), valid=hxWeiStamp_(event.validUntil), at=hxWeiStamp_(event.at);
    if (!(at>now) || hxWeiEtPart_(at,'yyyy-MM-dd')!==event.localDate ||
        (event.verifiedAt!=null && !(verified<=now)) || (event.validUntil!=null && !(valid>now)) ||
        (event.status && event.status!=='scheduled') || (current && (event.status!=='scheduled' || !Number.isFinite(verified) || verified>now || !(valid>now)))) return;
    const importance=hxWeiCount_(event.importance,1,3)?event.importance+1:{high:2,major:3,critical:4}[event.importance];
    const label=hxWeiText_(event.label,90), relevance=hxWeiText_(event.relevance,120);
    if (!importance || !label || !relevance) return;
    const sameDay=event.localDate===row.localDate;
    const timing=at>=start && at<end ? 'During this window' : sameDay ? at>=end ? 'Later that day' : 'Before this window' : 'Later this trading week';
    const score=importance*5+(timing==='During this window'?4:sameDay?2:0);
    const key=[at,label.toLowerCase()].join('|');
    if (!merged.has(key)) merged.set(key,{key,label,at,score,timing,relevance,localDate:event.localDate});
  });
  return [...merged.values()].sort((a,b)=>b.score-a.score || a.at-b.at || a.label.localeCompare(b.label)).slice(0,2);
}

function hxWeiFreshContext_(row, raw, now) {
  if (!hxWeiRecord_(raw) || raw.verified!==true || !hxWeiText_(raw.source,50)) return null;
  const observed=hxWeiStamp_(raw.observedAt);
  if (!(observed<=now && now-observed<=HX_WEI_WATCH_POLICY_.maxMarketAgeMs)) return null;
  const out=[], known=['bullish','bearish','neutral','fragmented','risk on','risk off','balanced','transition'];
  const scoreObserved=raw.scoreObservedAt==null?observed:hxWeiStamp_(raw.scoreObservedAt);
  const freshScore=scoreObserved<=now && now-scoreObserved<=HX_WEI_WATCH_POLICY_.maxMarketAgeMs;
  const regime=hxWeiText_(raw.regime,22).toLowerCase().replace(/-/g,' ');
  if (freshScore && known.includes(regime)) out.push('Regime: '+regime.charAt(0).toUpperCase()+regime.slice(1)+'.');
  const range=raw.range;
  if (hxWeiRecord_(range) && range.week===row.week && Number.isFinite(range.low) && Number.isFinite(range.high) && range.high>range.low) {
    const precision=hxWeiCount_(range.precision,0,8)?range.precision:4;
    let line='Developing weekly range: '+range.low.toFixed(precision)+'–'+range.high.toFixed(precision);
    if (Number.isFinite(range.price) && range.price>=range.low && range.price<=range.high)
      line+=' · '+((range.price-range.low)/(range.high-range.low)*100).toFixed(0)+'% up from the low';
    const source=hxWeiText_(range.source,40);
    if (source) line+=' · '+source;
    out.push(line+'.');
  }
  [['materialChange','Material change'],['contradiction','Contradiction'],['confirmation','Confirm with']].forEach(([field,label])=>{
    if (field!=='confirmation' && !freshScore) return;
    const text=hxWeiText_(raw[field],110);
    if (text) out.push(label+': '+text);
  });
  const gate=raw.adaptive;
  const condition=hxWeiRecord_(gate) && gate.validated===true && gate.qualified===true ? hxWeiText_(gate.condition,120) : '';
  return {lines:out.slice(0,4),condition};
}

function hxWeiFormatWatch_(title, body) {
  const lines=['HARMONEXUS','',"Chief Investment Officer Robinson's",'',title,'',...body,'','Quod acquisitum est, custodi.'];
  const text=lines.join('\n');
  if (text.length>HX_WEI_WATCH_POLICY_.textLimit) throw new Error('WEI watch exceeds its checked text budget.');
  return text;
}

function hxWeiRenderAvailable_(job, members) {
  if (!Array.isArray(members) || !members.length) return '';
  const pattern=job.kind==='pattern';
  const body=members.flatMap((member,i)=>[...(i?['']:[]),...member.lines]);
  if (pattern) return hxWeiFormatWatch_('WEEKLY EXTREME PATTERN CHANGE',body);
  const events=new Map();
  members.forEach(m=>m.events.forEach(event=>{
    if (!events.has(event.key)) events.set(event.key,{...event,symbols:new Set()});
    events.get(event.key).symbols.add(m.symbol);
  }));
  const ranked=[...events.values()].sort((a,b)=>b.score-a.score || a.at-b.at).slice(0,2);
  body.push('','CATALYST WATCH');
  if (!ranked.length) body.push('No verified relevant release in the remaining trading week.');
  const countSymbols=new Set(members.map(member=>member.symbol)).size;
  ranked.forEach(event=>body.push(event.label,event.localDate+' · '+hxWeiEtPart_(event.at,'HH:mm')+' ET',
    event.timing+(event.symbols.size<countSymbols?' for '+[...event.symbols].join(', '):'')+' · '+event.relevance));
  body.push('','CIO ASSESSMENT');
  const adaptive=members.filter(member=>member.context && member.context.condition);
  if (adaptive.length) adaptive.forEach(member=>body.push((members.length>1?member.symbol+' · ':'')+member.context.condition));
  body.push(ranked.some(event=>event.timing==='Later this trading week')
    ? 'Later-week releases could challenge the developing extreme. The historical window is not a forecast.'
    : 'Historical timing is a reference, not a forecast or a final weekly extreme.');
  const contextual=members.filter(member=>member.context && member.context.lines.length);
  contextual.slice(0,members.length===1?1:2).forEach(member=>{
    member.context.lines.slice(0,members.length===1?4:1).forEach(line=>body.push((members.length>1?member.symbol+' · ':'')+line));
  });
  if (!contextual.length && !adaptive.length) body.push('No fresh verified market context available.');
  return hxWeiFormatWatch_('WEEKLY EXTREME WATCH',body);
}

function hxWeiWatchMember_(row, config, now, packetEvents, events, live, due, latest) {
  const context=hxWeiFreshContext_(row,live,now);
  const kind=context && context.condition ? 'adaptive' : 'historical';
  const label=kind==='adaptive' ? 'Qualified Adaptive Extreme Watch' : 'Historical Extreme Watch';
  const lines=[row.symbol+' / '+hxWeiText_(row.name,72), 'WEEKLY '+row.side.toUpperCase()+' DAY',row.weekday,
    label+(row.role==='secondary'?' · Secondary window':''),'', 'Historical timing:',row.startClock+'–'+row.endClock+' ET',
    'Historical occurrence:','Weekday '+hxWeiFrequency_(row.dayCount,row.n)+' · Day + window '+hxWeiFrequency_(row.count,row.n),
    'Window opens in:',Math.ceil((hxWeiStamp_(row.start)-now)/60000)+' minutes'];
  return {id:hxWeiWatchId_(row,config.leadMinutes===120?120:60,kind),slotId:hxWeiSlotId_(row),
    symbol:row.symbol,kind:'watch',watchClass:kind,side:row.side,windowStart:row.start,lines,
    due,latest,context,events:hxWeiEventRows_(row,now,packetEvents,events)};
}

function hxWeiPattern_(row, effective) {
  if (!hxWeiRecord_(row) || !hxWeiSymbol_(row.symbol) || !hxWeiSide_(row.side) || !hxWeiText_(row.name,72) ||
      row.qualification!=='descriptive' || !hxWeiText_(row.basis,120) || !hxWeiDate_(row.firstWeek) || !hxWeiDate_(row.lastWeek) ||
      row.firstWeek>row.lastWeek || row.lastWeek>=effective || !hxWeiCount_(row.n,26,900) || !hxWeiCount_(row.dayCount,4,row.n) ||
      !Array.isArray(row.windows) || !row.windows.length || row.windows.length>12) return null;
  const weekdays=['Sunday','Monday','Tuesday','Wednesday','Thursday','Friday'];
  const windows=row.windows.filter(w=>hxWeiRecord_(w) && weekdays.includes(w.weekday) && hxWeiClock_(w.startClock,false) &&
    hxWeiClock_(w.endClock,true) && w.startClock<w.endClock && hxWeiCount_(w.count,1,row.dayCount));
  if (windows.length!==row.windows.length || !windows.some(w=>w.count>=3 && w.count/row.n>=.05)) return null;
  const signature=[...new Set(windows.map(hxWeiWindowKey_))].sort().join(',');
  return {symbol:row.symbol,name:hxWeiText_(row.name,72),side:row.side,basis:hxWeiText_(row.basis,120),firstWeek:row.firstWeek,
    lastWeek:row.lastWeek,n:row.n,dayCount:row.dayCount,windows,signature,qualification:row.qualification};
}

function hxWeiPatternMeaningful_(previous, next) {
  if (!previous || previous.basis!==next.basis || previous.lastWeek>=next.lastWeek || previous.signature===next.signature) return false;
  const old=new Set(previous.windows.map(hxWeiWindowKey_)), freshKeys=new Set(next.windows.map(hxWeiWindowKey_));
  // A changed concentration must displace the previous leading set. Minor percentage changes and overlapping tie sets do not qualify.
  const displaced=[...old].every(key=>!freshKeys.has(key));
  return displaced && previous.dayCount/previous.n>=.17 && next.dayCount/next.n>=.17;
}

function hxWeiPatternMember_(previous, profile, day, due, latest) {
  const describe=record=>record.windows.slice(0,3).map(w=>w.weekday+' '+w.startClock+'–'+w.endClock+' ET').join(' / ')+
    (record.windows.length>3?' + '+(record.windows.length-3)+' tied':'');
  const key=['wei','pattern',profile.symbol,profile.lastWeek,profile.side,profile.signature].join('|');
  return {id:key,slotId:key,symbol:profile.symbol,side:profile.side,kind:'pattern',due,latest,
    lines:[profile.symbol+' / '+profile.name,'WEEKLY '+profile.side.toUpperCase(),'Previous: '+describe(previous),
      'New: '+describe(profile),'Effective: '+day+' ET',
      'A different leading historical window replaced the prior pattern on a comparable quote series. Not a forecast.']};
}

function hxWeiGroup_(members) {
  const groups=new Map();
  members.sort((a,b)=>(a.symbol!=='XAGUSD')-(b.symbol!=='XAGUSD') || a.due-b.due || a.symbol.localeCompare(b.symbol) || a.side.localeCompare(b.side));
  members.forEach(member=>{
    const key=[member.symbol==='XAGUSD'?'silver':'universe',member.kind,member.due].join('|');
    if (!groups.has(key)) groups.set(key,[]);
    groups.get(key).push(member);
  });
  return [...groups.values()].flatMap(group=>{
    const jobs=[];
    for (let i=0;i<group.length;i+=4) {
      const members=group.slice(i,i+4), kind=members[0].kind;
      const job={kind,members,ids:members.map(row=>row.id),slotIds:members.map(row=>row.slotId),
        dueAt:new Date(members[0].due).toISOString(),latestAt:new Date(Math.min(...members.map(row=>row.latest))).toISOString()};
      job.text=hxWeiRenderAvailable_(job,members);
      jobs.push(job);
    }
    return jobs;
  });
}

function hxWeiPlan_(packet, config, clock, events, liveContext, previousPatterns) {
  const patterns=Object.assign({},hxWeiRecord_(previousPatterns)?previousPatterns:{});
  if (!hxWeiRecord_(packet) || packet.schema!=='harmonexus.wei.watch.v1' || !/^[a-f0-9]{64}$/.test(packet.sourceSha256) ||
      !hxWeiRecord_(config) || config.enabled!==true ||
      !Array.isArray(packet.windows) || packet.windows.length>500 || !Array.isArray(packet.patterns) || packet.patterns.length>80) return {jobs:[],patterns};
  const now=hxWeiStamp_(clock), published=hxWeiStamp_(packet.publishedAt), expires=hxWeiStamp_(packet.validUntil);
  if (!(published<=now && expires>now && expires-published<=HX_WEI_WATCH_POLICY_.maxPublicationMs)) return {jobs:[],patterns};
  const lead=(config.leadMinutes===120?120:60)*60000, members=new Map();
  packet.windows.forEach(row=>{
    if (!hxWeiRecord_(row)) return;
    const start=hxWeiStamp_(row.start), due=start-lead, latest=Math.min(start,due+HX_WEI_WATCH_POLICY_.graceMs,expires);
    // Skip the clock formatting, event merge and context work for publication rows not due on this tick.
    if (!(due<=now && now<latest)) return;
    if (!hxWeiWindowValid_(row,published,expires) || !hxWeiEnabled_(config,row.symbol,row.side,row.role)) return;
    const raw=hxWeiRecord_(liveContext) && Object.prototype.hasOwnProperty.call(liveContext,row.symbol)?liveContext[row.symbol]:null;
    const member=hxWeiWatchMember_(row,config,now,packet.events,events,raw,due,latest);
    if (!members.has(member.slotId)) members.set(member.slotId,member);
  });
  const effective=hxWeiEtPart_(published,'yyyy-MM-dd');
  packet.patterns.forEach(row=>{
    const profile=hxWeiPattern_(row,effective);
    if (!profile) return;
    const key=profile.symbol+'|'+profile.side;
    const previous=patterns[key] ? hxWeiPattern_(patterns[key],effective) : null;
    if (previous && previous.lastWeek>=profile.lastWeek) return;
    const latest=Math.min(expires,published+HX_WEI_WATCH_POLICY_.patternGraceMs);
    if (config.patterns!==false && hxWeiEnabled_(config,profile.symbol,profile.side,'primary') && now<latest &&
        hxWeiPatternMeaningful_(previous,profile)) {
      const member=hxWeiPatternMember_(previous,profile,effective,published,latest);
      members.set(member.slotId,member);
    }
    patterns[key]=profile;
  });
  return {jobs:hxWeiGroup_([...members.values()]),patterns};
}
