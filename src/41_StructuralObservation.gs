/** Closed H1 only. No trading endpoint. All timestamps in milliseconds except provider inputs. */
function hxWsaiHourSlice_(from,to) {
  const url='https://api-hub.fxopen.com/api/history?from='+Math.floor(from/1000)+'&to='+Math.floor(to/1000)+
    '&symbolGroupName=FXOpen%20Marginal&symbol=XAGUSD&resolution=60&quoteType=Bid&volumeType=Tick';
  const response=UrlFetchApp.fetch(url,{muteHttpExceptions:true,followRedirects:false});
  if (response.getResponseCode()!==200) throw Error('Hourly provider unavailable');
  const q=JSON.parse(response.getContentText());
  if (q.s!=='ok'||!Array.isArray(q.t)||!q.t.length||q.t.length>510||
      !['o','h','l','c','v'].every(k=>Array.isArray(q[k])&&q[k].length===q.t.length)) throw Error('Incomplete series');
  return q.t.map((sec,i)=>{
    const t=sec*1000, o=q.o[i],h=q.h[i],l=q.l[i],c=q.c[i];
    if (!Number.isInteger(sec)||t<from||t>=to||t%3600000||(i&&q.t[i-1]>=sec)||
        ![o,h,l,c,q.v[i]].every(Number.isFinite)||q.v[i]<0||!(l>0&&l<=Math.min(o,c)&&h>=Math.max(o,c)))
      throw Error('Unqualified H1 candle');
    return {t,end:t+3600000,o,h,l,c};
  });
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
      if (closed[i]?.t!==t || closed[i].end>stop) throw Error('Missing or unaligned interval');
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

function hxWsaiRefresh_(deps,book,lease,now) {
  const {props,lock}=deps, H=3600000, end=Math.floor(now/H)*H;
  const key='HX_WSAI_HEALTH',old=hxWeiJson_(props.getProperty(key));
  const report=state=>props.setProperty(key,JSON.stringify({state,at:new Date(now).toISOString(),end,source:book.source}));
  if (!book.sessions?.length) {
    if (!old || old.source!==book.source || old.state!=='calendar_hold') report('calendar_hold');
    return;
  }
  if (now-end>20*60000 || !book.sessions.some(s=>Date.parse(s.open)<end&&end<=Date.parse(s.close))) return;
  if (!hxWeiLocked_(lock,()=>{
    const status=hxWeiJson_(props.getProperty(key));
    if (status?.source===book.source && status.end===end) return false;
    report('checking');
    return true;
  })) return;
  try {
    // Preceding full standard sessions only. Any unexpected closure or partial session fails closed.
    const slots=book.sessions.slice();
    let day=Date.parse(book.through+'T12:00:00Z');
    while (slots.length<book.sessions.length+20) {
      const d=new Date(day), date=d.toISOString().slice(0,10);
      if (d.getUTCDay()>0&&d.getUTCDay()<6) {
        const prior=new Date(day-86400000).toISOString().slice(0,10);
        const start=hxAuctionOffsetTime_(prior,'18:00','America/New_York');
        const finish=hxAuctionOffsetTime_(date,'17:00','America/New_York');
        slots.unshift({date,open:new Date(start).toISOString(),close:new Date(finish).toISOString(),
          historical:true,closed:false});
      }
      day-=86400000;
    }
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
      if (tab.getRange(2,1).getValue()===book.source) tab.getRange(2,3).setValue(JSON.stringify(summary));
    });
    report('verified_h1');
  } catch (_) {report('hourly_unverified');}
}
