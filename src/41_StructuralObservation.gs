/** Closed H1 only. No trading endpoint. All timestamps in milliseconds except provider inputs. */
function hxWsaiHourSlice_(from,to) {
  const url='https://api-hub.fxopen.com/api/history?from='+Math.floor(from/1000)+'&to='+Math.floor(to/1000)+
    '&symbolGroupName=FXOpen%20Marginal&symbol=XAGUSD&resolution=60&quoteType=Bid&volumeType=Tick';
  const response=UrlFetchApp.fetch(url,{muteHttpExceptions:true,followRedirects:false});
  if (response.getResponseCode()!==200) throw Error('Provider HTTP '+response.getResponseCode());
  const q=JSON.parse(response.getContentText());
  if (q.s!=='ok'||!Array.isArray(q.t)||!q.t.length||q.t.length>510||
      !['o','h','l','c','v'].every(k=>Array.isArray(q[k])&&q[k].length===q.t.length)) throw Error('Incomplete series');
  return q.t.map((sec,i)=>{
    const t=sec*1000, o=q.o[i],h=q.h[i],l=q.l[i],c=q.c[i];
    if (!Number.isInteger(sec)||t<from||t>to||t%3600000||(i&&q.t[i-1]>=sec)||
        ![o,h,l,c,q.v[i]].every(Number.isFinite)||q.v[i]<0||!(l>0&&l<=Math.min(o,c)&&h>=Math.max(o,c)))
      throw Error('Unqualified H1 candle');
    return {t,end:t+3600000,o,h,l,c};
  }).filter(b=>b.end<=to);
}

function hxWsaiReason_(e) {
  return /^(Provider HTTP [0-9]{3}|Incomplete series|Unqualified H1 candle|Session not reviewed|Missing or unaligned interval|Incomplete structural context|Observation held)$/.test(e?.message)?e.message:'fetch_or_processing_failed';
}

// Owner diagnostic. Replay only settled history; never create a live observation or a receipt.
function probeStructuralProvider() {
  hxWeiRequireOwner_();
  const book=hxWsaiBook_(),slots=book.historical;
  const result={sent:false,through:book.through,parts:[]};
  try {
    const split=Date.parse(slots[10].open),end=Math.ceil(Date.parse(slots[19].close)/3600000)*3600000;
    if (end>Date.now()) throw Error('Session not reviewed');
    const history=hxWsaiHourSlice_(Date.parse(slots[0].open),split);
    result.parts.push(history.length);
    const tail=hxWsaiHourSlice_(split,end);
    result.parts.push(tail.length);
    const closed=hxWsaiClosed_(history.concat(tail),slots,end);
    result.matches=['long','medium','near'].every(k=>closed[k]===book.instruments.XAGUSD.snapshot[k]);
    result.trend=closed.long;
  } catch (e) {result.hold=hxWsaiReason_(e);}
  return result;
}

function hxWsaiAggregate_(bars) {
  return {o:bars[0].o,c:bars[bars.length-1].c,l:Math.min(...bars.map(b=>b.l)),h:Math.max(...bars.map(b=>b.h))};
}

function hxWsaiTrend_(bars) {
  const b=hxWsaiAggregate_(bars),ratio=(b.c-b.o)/(b.h-b.l||1);
  return ratio>=.5?'bullish':ratio<=-.5?'bearish':Math.abs(ratio)<=.25?'balance':'mixed';
}

function hxWsaiClosed_(bars,slots,end) {
  const H=3600000, closed=bars.filter(b=>b.end<=end);
  const sessions=[], all=[];
  let i=0;
  for (const s of slots) {
    const start=Date.parse(s.open),stop=Date.parse(s.close);
    if (start>=end) break;
    const part=[];
    if (s.closed!==false || (s.holidayReviewed!==true && !(s.historical===true && stop<=end)) ||
        !Number.isFinite(start) || !(stop>start&&stop-start<=24*H))
      throw Error('Session not reviewed');
    for (let t=start;t<Math.min(stop,end);t+=H) {
      // A sealed early close may land inside the final native H1 bucket. Never extend a live session.
      if (closed[i]?.t!==t || (closed[i].end>stop && s.historical!==true)) throw Error('Missing or unaligned interval');
      part.push({...closed[i++],session:s.date,open:start});
    }
    all.push(...part);
    if (stop<=end) sessions.push(hxWsaiAggregate_(part));
  }
  if (i!==closed.length||sessions.length<20||all[all.length-1]?.end!==end) throw Error('Incomplete structural context');
  const last=all[all.length-1], previous=all[all.length-2];
  const result={long:hxWsaiTrend_(sessions.slice(-20)),medium:hxWsaiTrend_(sessions.slice(-5)),
    near:hxWsaiTrend_(all.slice(-23)),bar:{...last,previousEnd:previous.end,complete:true,verified:true,
      closureVerified:previous.end===last.t || last.t===last.open}};
  const weekStart=slots.findIndex(s=>hxWeiWeek_(s.date)===hxWeiWeek_(last.session));
  if (weekStart>=0 && slots[weekStart].date!==last.session) {
    const opening=all.filter(b=>b.session===slots[weekStart].date);
    const four=hxWsaiAggregate_(all.slice(-5,-1));
    const ranges=all.slice(-25,-1).map((b,index,a)=>index?
      Math.max(b.h,a[index-1].c)-Math.min(b.l,a[index-1].c):0).slice(1).sort((a,b)=>a-b);
    const range=hxWsaiAggregate_(opening);
    result.range={low:range.l,high:range.h,priorHigh:four.h,priorLow:four.l,verified:true,asOf:last.t,scale:ranges[11]};
  }
  return result;
}

function hxWsaiContextValid_(v,book,now) {
  const H=3600000;
  if (!v || v.state!=='closed' || v.source!==book.source || !Number.isInteger(v.end) ||
      v.end%H || now-v.end<60000 || now-v.end>20*60000 ||
      !book.sessions.some(s=>s.holidayReviewed===true && s.closed===false &&
        Date.parse(s.open)<=v.end-H && v.end<=Date.parse(s.close)) ||
      !['long','medium','near'].every(k=>['balance','mixed','bullish','bearish'].includes(v[k]))) return false;
  const n=book.historical.concat(book.sessions).reduce((sum,s)=>
    sum+Math.max(0,Math.ceil((Math.min(v.end,Date.parse(s.close))-Date.parse(s.open))/H)),0);
  return book.historical.length===20 && v.hours===n;
}

// Owner-only, price-free workstation projection. Cannot stage an episode, send or enable notifications.
function stageStructuralContext(v) {
  hxWeiRequireOwner_();
  const props=hxProps_(),lock=LockService.getScriptLock(),now=Date.now(),book=hxWsaiBook_();
  const release=props.getProperty('HX_WSAI_RELEASE'),lease=hxWeiJson_(release);
  if (!lease?.enabled || lease.source!==book.source || !hxWsaiContextValid_(v,book,now))
    throw Error('Observation held');
  return hxWeiLocked_(lock,()=>{
    if (props.getProperty('HX_WSAI_RELEASE')!==release) throw Error('Observation held');
    const prior=hxWsaiInput_(props,'XAGUSD');
    if (prior && Date.parse(prior.as_of)>=v.end) return {sent:false,state:'already_observed'};
    const tab=hxWsaiSheet_(lease.workbook,false);
    if (tab.getRange(2,1).getValue()!==book.source) throw Error('Observation held');
    const cell=tab.getRange(2,3),{publishedAt,pulse}=hxWeiJson_(cell.getValue())||{};
    const summary={source:book.source,provider:'FXOpen Marginal',symbol:'XAGUSD',verified:true,
      as_of:new Date(v.end).toISOString(),long:v.long,medium:v.medium,near:v.near};
    const input={...summary,sessions:book.sessions,calendarVerified:true,calendarSource:book.calendarSource,
      reviewedAt:lease.from,validUntil:lease.until};
    if (!hxWsaiEnvironment_(book,input,now)||!hxWsaiSessions_(input,now).length) throw Error('Observation held');
    const health={state:'verified_context',at:new Date(now).toISOString(),end:v.end,source:book.source};
    hxWeiStore_(props,{HX_WSAI_OBSERVATION_XAGUSD:JSON.stringify(input),HX_WSAI_HEALTH:JSON.stringify(health)});
    cell.setValue(JSON.stringify({...summary,publishedAt,pulse}));
    return {sent:false,state:'verified_context',end:v.end};
  });
}

function hxWsaiRefresh_(deps,book,lease,now) {
  const {props,lock}=deps, H=3600000, end=Math.floor(now/H)*H;
  const key='HX_WSAI_HEALTH',old=hxWeiJson_(props.getProperty(key));
  const retry=old && old.source===book.source && old.end===end;
  const report=(state,reason)=>props.setProperty(key,JSON.stringify({state,reason,attempt:retry?2:1,at:new Date(now).toISOString(),end,source:book.source}));
  if (!book.sessions?.length) {
    if (!old || old.source!==book.source || old.state!=='calendar_hold') report('calendar_hold');
    return;
  }
  if (now-end>20*60000 || !book.sessions.some(s=>Date.parse(s.open)<end&&end<=Date.parse(s.close))) return;
  // The provider refused the cloud client. Respect that decision; wait for the independent
  // owner adapter. A missing hour must never masquerade as a continuation confirmation.
  if (!deps.allowProviderReplay) {
    if (!retry) hxWeiLocked_(lock,()=>{
      const health=hxWeiJson_(props.getProperty(key));
      if (!health || health.end!==end || health.source!==book.source)
        report('hourly_unverified','awaiting_workstation');
    });
    return;
  }
  if (!hxWeiLocked_(lock,()=>{
    const status=hxWeiJson_(props.getProperty(key));
    if (status && status.source===book.source && status.end===end && !(status.state==='hourly_unverified' &&
        status.attempt===1 && now-Date.parse(status.at)>=240000 && old?.at===status.at)) return false;
    report('checking');
    return true;
  })) return;
  try {
    const slots=book.historical.concat(book.sessions);
    const start=Date.parse(slots[0].open), split=Date.parse(slots[10].open);
    const cache=CacheService.getScriptCache(),cacheKey='structural-'+book.source;
    const past=cache.get(cacheKey);
    const historical=past?JSON.parse(past):hxWsaiHourSlice_(start,split);
    if (!past) cache.put(cacheKey,JSON.stringify(historical),21600);
    const current=hxWsaiHourSlice_(split,end);
    const observation=hxWsaiClosed_(historical.concat(current),slots,end);
    const summary={symbol:'XAGUSD',provider:'FXOpen Marginal',verified:true,source:book.source,as_of:new Date(end).toISOString(),
      long:observation.long,medium:observation.medium,near:observation.near};
    const input={...summary,...observation,sessions:book.sessions,calendarVerified:true,calendarSource:book.calendarSource,
      reviewedAt:lease.from,validUntil:lease.until};
    if (!hxWsaiStage_(input,props,lock,now,book)) throw Error('Observation held');
    hxWeiLocked_(lock,()=>{
      const tab=hxWsaiSheet_(lease.workbook,false);
      if (tab.getRange(2,1).getValue()===book.source) {
        const cell=tab.getRange(2,3),{publishedAt,pulse}=hxWeiJson_(cell.getValue())||{};
        cell.setValue(JSON.stringify({...summary,publishedAt,pulse}));
      }
    });
    report('verified_h1');
  } catch (e) {report('hourly_unverified',hxWsaiReason_(e));}
}
