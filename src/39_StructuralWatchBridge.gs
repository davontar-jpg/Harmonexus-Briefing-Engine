/** WSAI shares the registered owner clock and existing guarded transport. No activation in Character 03. */
function hxWsaiInput_(props,symbol) {
  return hxWeiJson_(props.getProperty('HX_WSAI_OBSERVATION_'+symbol));
}

// Private ingestion boundary for the reviewed H1 adapter. Never called by a preview or a webhook.
function hxWsaiStage_(input,props,lock,now,book=hxWsaiPublication_()) {
  if (!hxWeiSymbol_(input?.symbol) || !hxWeiOwn_(book.instruments,input.symbol) ||
      !hxWsaiEnvironment_(book,input,now) || !hxWsaiSessions_(input,now).length ||
      (input.bar && !hxWsaiBar_(input.bar,now))) return false;
  return hxWeiLocked_(lock,()=>{
    const previous=hxWsaiInput_(props,input.symbol);
    if (previous && Date.parse(previous.as_of)>Date.parse(input.as_of)) return false;
    const safe={};
    for (const key of ['symbol','source','as_of','verified','provider','long','medium','near','macro','sessions',
        'calendarVerified','calendarSource','reviewedAt','validUntil','bar','range']) safe[key]=input[key];
    hxWeiStore_(props,{['HX_WSAI_OBSERVATION_'+input.symbol]:JSON.stringify(safe)});
    return true;
  });
}

function hxWsaiOverlap_(all,band) {
  return Object.keys(all).some(key=>{
    if (!key.startsWith(hxWeiKey_('RECEIPT_'))) return false;
    const receipt=hxWeiJson_(all[key]), prior=receipt?.band;
    return prior && prior.kind!==band.kind && prior.symbol===band.symbol &&
      prior.start<band.end && prior.end>band.start && ['accepted','ambiguous','claimed'].includes(receipt.state);
  });
}

function hxWsaiJob_(symbol,slot,text,due,until,source) {
  return {kind:'structural',dueAt:due,latestAt:until,text,
    members:[{symbol,slotId:'wsai|'+symbol+'|'+slot,id:source+'|'+symbol+'|'+slot}]};
}

function hxWsaiPatternJobs_(props,book,symbol,row,now,cfg,jobs) {
  for (const side of ['bullish','bearish','lower','upper']) {
    const key='HX_WSAI_PATTERN_'+symbol+'_'+side;
    const prior=hxWeiJson_(props.getProperty(key));
    const profile=hxWsaiPattern_(row,side);
    if (!profile || prior?.source===book.source) continue;
    const next={profile,source:book.source,through:book.through};
    if (prior && prior.through<book.through) {
      const writes={};
      writes['HX_WSAI_HISTORY_'+hxWeiDigest_(key+prior.source)]=JSON.stringify({at:now,key,previous:prior});
      hxWeiStore_(props,writes);
      if (cfg.patterns && hxWsaiChange_(prior.profile,profile)) {
        jobs.push(hxWsaiJob_(symbol,'pattern|'+side+'|'+book.source,
          hxWsaiPatternText_(row,symbol,side,prior.profile,profile,book),now,now+3600000,book.source));
      }
    }
    if (!prior || prior.through<book.through) hxWeiStore_(props,{[key]:JSON.stringify(next)});
  }
}

function hxWsaiDispatch_(deps,mode) {
  if (hxNotificationDeliverySuppressed_(mode || {})) return null;
  const {props,clock,lock}=deps;
  const raw=props.getProperty('HX_WSAI_CONFIG');
  if (!raw) return null;
  // A later reviewed publication must explicitly match this revision and expire automatically.
  const release=props.getProperty('HX_WSAI_RELEASE'), lease=hxWeiJson_(release);
  const now=clock();
  if (!lease || !lease.enabled || Date.parse(lease.until)<=now) return null;
  const book=typeof hxWsaiBook_==='function'?hxWsaiBook_():hxWsaiPublication_();
  if (!lease || lease.source!==book.source || lease.enabled!==true || book.predictive!==false ||
      now<Date.parse(book.through+'T22:00:00Z') ||
      !(Date.parse(lease.from)<=now && now<Date.parse(lease.until) &&
        Date.parse(lease.until)-Date.parse(lease.from)<=8*86400000)) return null;
  const cfg=hxWsaiConfig_(raw);
  if (lease.workbook && (cfg.structural || cfg.updates)) hxWsaiRefresh_(deps,book,lease,now);
  const current=()=>props.getProperty('HX_WSAI_CONFIG')===raw && props.getProperty('HX_WSAI_RELEASE')===release &&
    clock()<Date.parse(lease.until);
  const jobs=[], reserved=[];
  const ready=hxWeiLocked_(lock,()=>{
    if (!current()) return false;
    const all=props.getProperties();
    hxWeiSweep_(props,all,now);
    // Separate bounded retention: structural history never evicts absolute-watch archives.
    Object.keys(all).filter(k=>k.startsWith('HX_WSAI_HISTORY_')).map(k=>[k,hxWeiJson_(all[k])?.at || 0])
      .sort((a,b)=>b[1]-a[1]).forEach(([key,at],index)=>{
        if (index>=120 || at<now-180*86400000) props.deleteProperty(key);
      });
    for (const [key,value] of Object.entries(all)) {
      if (!key.startsWith('HX_WSAI_PENDING_')) continue;
      const job=hxWeiJson_(value);
      if (!job || job.revision!==release || job.config!==raw || now>=job.latestAt) props.deleteProperty(key);
      else jobs.push(job);
    }
    for (const symbol of cfg.symbols) {
      const row=book.instruments[symbol];
      if (lease.workbook && symbol!=='XAGUSD') continue; // no renewed non-silver provider cohort
      hxWsaiPatternJobs_(props,book,symbol,row,now,cfg,jobs);
      const input=hxWsaiInput_(props,symbol);
      if (!input || input.source!==book.source || input.symbol!==symbol) continue;
      if (cfg.structural) for (const win of hxWsaiWindows_(book,symbol,input,now)) {
        const due=win.start-cfg.leadMinutes*60000, until=Math.min(win.start,due+15*60000);
        const slot='watch|'+win.start;
        const id=hxWsaiJob_(symbol,slot,'',due,until,book.source);
        const old=props.getProperty(hxWeiReceiptKey_(id.members[0]));
        if (old || now<until) reserved.push({symbol,start:win.start,end:win.end});
        if (now<due || now>=until || !hxWeiCanClaim_(old,id.members[0],now)) continue;
        id.members[0].band={kind:'structural',symbol,start:win.start,end:win.end};
        // A longer absolute lead may already have claimed the window before WSAI activation.
        const packet=deps.publication();
        if (Array.isArray(packet?.windows) && packet.windows.some(w=>w.symbol===symbol &&
            Date.parse(w.start)<win.end && Date.parse(w.end)>win.start &&
            props.getProperty(hxWeiReceiptKey_({slotId:hxWeiSlotId_(w)})))) continue;
        let calendar=[];
        try {calendar=hxWeiContextCalendar_(new Date(now),[symbol]);} catch (_) { /* unavailable */ }
        const events=hxWeiEventRows_({symbol,week:win.week,localDate:win.localDate,
          start:new Date(win.start).toISOString(),end:new Date(win.end).toISOString()},now,[],calendar);
        id.text=hxWsaiWatch_(symbol,row,win.env,win.w,win.start,now,events);
        id.input=JSON.stringify(input);
        id.untilObservation=Math.min(Date.parse(input.validUntil),Date.parse(input.as_of)+70*60000);
        jobs.push(id);
      }
      if (cfg.updates && hxWeiContextFresh_(input.as_of,new Date(now),70) &&
          Date.parse(input.as_of)>=input.bar?.end && hxWsaiSessions_(input,now).some(s=>
            Date.parse(s.open)<=input.bar.t && input.bar.end<=Date.parse(s.close))) {
        const key='HX_WSAI_EPISODE_'+symbol;
        const prior=hxWeiJson_(props.getProperty(key));
        if (prior && prior.source===lease.previous && prior.end===input.bar.previousEnd) prior.source=book.source;
        const delta=hxWsaiObserve_(prior,input,now);
        if (!delta) continue;
        hxWeiStore_(props,{[key]:JSON.stringify(delta.state)});
        if (delta.changes.length) {
          const text=hxWeiFormatWatch_('STRUCTURAL CONTINUATION UPDATE',[symbol,
            hxWeiEtPart_(delta.state.end,'yyyy-MM-dd HH:mm')+' ET · verified close',
            ...delta.changes.map(x=>x.side+' · '+x.stage),
            'Observed structure only. No predictive timing signal.']);
          jobs.push({...hxWsaiJob_(symbol,'update|'+delta.state.end,text,now,delta.state.end+1200000,book.source),
                     input:JSON.stringify(input),untilObservation:Date.parse(input.validUntil)});
        }
      }
    }
    // Journal one-shot changes across restarts, rate limits and the dispatcher's per-tick cap.
    for (const job of jobs) {
      if (job.members[0].band || job.pendingKey) continue;
      job.pendingKey='HX_WSAI_PENDING_'+hxWeiDigest_(job.members[0].id);
      job.config=raw;
      job.revision=release;
      if (job.input) {
        job.inputDigest=hxWeiDigest_(job.input);
        delete job.input;
      }
      hxWeiStore_(props,{[job.pendingKey]:JSON.stringify(job)});
    }
    return true;
  });
  if (!ready) return {absolute:cfg.absolute,reserved,attempted:0,state:'lock_busy'};
  const target=jobs.length?deps.target():null;
  const results=[];
  jobs.sort((a,b)=>Number(!a.members[0].band)-Number(!b.members[0].band) ||
    Number(a.members[0].symbol!=='XAGUSD')-Number(b.members[0].symbol!=='XAGUSD') || a.latestAt-b.latestAt);
  if (target) for (const job of jobs.slice(0,HX_WEI_DISPATCH.maxPerTick)) {
    const valid=()=>{
      if (!current() || (job.untilObservation && clock()>=job.untilObservation)) return false;
      const currentInput=JSON.stringify(hxWsaiInput_(props,job.members[0].symbol));
      return (!job.input || job.input===currentInput) && (!job.inputDigest || hxWeiDigest_(currentInput)===job.inputDigest);
    };
    results.push(hxWeiRunJob_(job,book.source,raw,{...deps,structuralCurrent:valid},target));
  }
  const summary={absolute:cfg.absolute,reserved,attempted:results.reduce((n,x)=>n+x.attempted,0),outcomes:results.map(x=>x.state)};
  if (results.length) deps.audit({state:'structural',attempted:summary.attempted,outcomes:summary.outcomes});
  return summary;
}

function hxWsaiKeepAbsolute_(job,state,packet) {
  if (!state || job.kind!=='watch') return job;
  const members=job.members.flatMap(m=>{
    const start=Date.parse(m.windowStart);
    const row=packet.windows.find(w=>w.symbol===m.symbol && Date.parse(w.start)===start && w.side===m.side);
    const end=Date.parse(row?.end);
    if (!Number.isFinite(end) || state.reserved.some(x=>x.symbol===m.symbol && start<x.end && end>x.start)) return [];
    return [{...m,band:{kind:'absolute',symbol:m.symbol,start,end}}];
  });
  return members.length?{...job,members}:null;
}
