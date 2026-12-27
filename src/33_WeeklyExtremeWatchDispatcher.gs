/** Separate Telegram watch lifecycle. No execution path invokes the morning briefing. */
const HX_WEI_DISPATCH = Object.freeze({
  prefix:'HX_WEI_WATCH_', handler:'dispatchWeeklyExtremeWatch', cadence:5, maxPerTick:8,
  retryDelayMs:5 * 60000, receiptDays:35, historyDays:180, maxHistory:48,
  flags:Object.freeze(['enabled','high','low','primary','secondary'])
});

function hxWeiOwn_(value, key) { return Object.prototype.hasOwnProperty.call(value, key); }
function hxWeiKey_(suffix) { return HX_WEI_DISPATCH.prefix + suffix; }
function hxWeiActiveSchedule_() {
  if (typeof hxWsaiBook_==='function' && hxProps_().getProperty('HX_WSAI_RELEASE')) {
    const current=hxWsaiBook_().absolute;
    if (current) return current.schedule;
  }
  return hxWeiWatchPublication_();
}
function hxWeiObject_(value) { return value !== null && typeof value === 'object' && !Array.isArray(value); }
function hxWeiJson_(raw) { if (!raw) return null; try { return JSON.parse(raw); } catch (_) { return null; } }
function hxWeiMs_(value) { return value==null || value==='' ? NaN : typeof value==='number' ? value : new Date(value).getTime(); }
function hxWeiDigest_(value) {
  return Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, String(value), Utilities.Charset.UTF_8)
    .map(byte => ((byte + 256) % 256).toString(16).padStart(2,'0')).join('');
}

function hxWeiConfig_(raw) {
  const value = raw === null || raw === undefined ? {} : (typeof raw === 'string' ? hxWeiJson_(raw) : raw);
  const cfg = {enabled:false, high:true, low:true, primary:true, secondary:false, patterns:true, leadMinutes:60, instruments:{}};
  if (!hxWeiObject_(value) || Object.keys(value).some(key => !hxWeiOwn_(cfg,key))) throw Error('Invalid watch configuration.');
  for (const key of HX_WEI_DISPATCH.flags.concat(['patterns'])) {
    if (!hxWeiOwn_(value,key)) continue;
    if (typeof value[key] !== 'boolean') throw Error('Watch switches must be true or false.');
    cfg[key] = value[key];
  }
  if (hxWeiOwn_(value,'leadMinutes')) {
    if (![60,120].includes(value.leadMinutes)) throw Error('Choose one lead time: 60 or 120 minutes.');
    cfg.leadMinutes = value.leadMinutes;
  }
  if (hxWeiOwn_(value,'instruments')) {
    if (!hxWeiObject_(value.instruments) || Object.keys(value.instruments).length > 25) throw Error('Invalid instrument preferences.');
    for (const symbol of Object.keys(value.instruments).sort()) {
      const item = value.instruments[symbol];
      if (!/^[A-Z][A-Z0-9]{1,15}$/.test(symbol) || (typeof INSTRUMENTS !== 'undefined' && !hxWeiOwn_(INSTRUMENTS,symbol)) ||
          !hxWeiObject_(item) || Object.keys(item).some(key => !HX_WEI_DISPATCH.flags.includes(key) || typeof item[key] !== 'boolean')) {
        throw Error('Invalid instrument watch preferences.');
      }
      cfg.instruments[symbol] = Object.fromEntries(HX_WEI_DISPATCH.flags.filter(key => hxWeiOwn_(item,key)).map(key => [key,item[key]]));
    }
  }
  return cfg;
}

function hxWeiOwner_(effective) {
  try {
    const caller = (effective ? Session.getEffectiveUser() : Session.getActiveUser()).getEmail();
    return Boolean(caller && hxSilverStagingCallerAuthorized_(caller));
  } catch (_) { return false; }
}

function hxWeiRequireOwner_() {
  if (!hxWeiOwner_(false)) throw Error('An authenticated Harmonexus owner must manage this watch.');
}

function hxWeiLocked_(lock, action) {
  if (!lock.tryLock(1200)) return null;
  try { return action(); } finally { lock.releaseLock(); }
}

function hxWeiTelegramTarget_() {
  const configured = hxNotificationRecipients_();
  const chats = [...new Set(configured.telegram)];
  return configured.telegramToken && chats.length === 1 ? chats[0] : null;
}

function hxWeiOperatorTriggers_() {
  return ScriptApp.getProjectTriggers().filter(t => t.getHandlerFunction() === HX_WEI_DISPATCH.handler);
}

/** Owner-only. Settings do not enable delivery. Omitted fields retain their prior values. */
function configureWeeklyExtremeWatch(preferences) {
  hxWeiRequireOwner_();
  if (!hxWeiObject_(preferences) || hxWeiOwn_(preferences,'enabled')) throw Error('Provide preferences only; use the explicit enable or disable function.');
  const props = hxProps_();
  const result = hxWeiLocked_(LockService.getScriptLock(),() => {
    const current = hxWeiConfig_(props.getProperty(hxWeiKey_('CONFIG')));
    const next = hxWeiConfig_({...current,...preferences});
    props.setProperty(hxWeiKey_('CONFIG'),JSON.stringify(next));
    return next;
  });
  if (!result) throw Error('The watch is busy; no preferences changed.');
  return result;
}

/** Owner-only production activation. Creates/reuses only its own 5-minute clock. Never sends here. */
function enableWeeklyExtremeWatch() {
  hxWeiRequireOwner_();
  const props = hxProps_();
  const result = hxWeiLocked_(LockService.getScriptLock(),() => {
    const config = hxWeiConfig_(props.getProperty(hxWeiKey_('CONFIG')));
    if (!hxWeiTelegramTarget_()) throw Error('Exactly one existing authorized Telegram destination must be configured.');
    const now = new Date(), packet = hxWeiActiveSchedule_();
    const symbols=[...new Set(Array.isArray(packet?.windows)?packet.windows.map(row=>row.symbol):[])];
    if (!symbols.some(symbol=>hxWeiPreviewFrom_(packet,config,now,symbol).dueAt))
      throw Error('No upcoming qualified watch for this publication and policy.');
    const triggers = hxWeiOperatorTriggers_(), registered = props.getProperty(hxWeiKey_('TRIGGER'));
    if (triggers.length > 1 || (triggers.length === 1 && (String(triggers[0].getUniqueId()) !== registered ||
        triggers[0].getEventType() !== ScriptApp.EventType.CLOCK))) throw Error('Unrecognized or duplicate watch trigger; activation stopped.');
    const created = triggers.length ? null : ScriptApp.newTrigger(HX_WEI_DISPATCH.handler).timeBased()
      .everyMinutes(HX_WEI_DISPATCH.cadence).inTimezone('America/New_York').create();
    try {
      if (created) props.setProperty(hxWeiKey_('TRIGGER'),String(created.getUniqueId()));
      props.setProperty(hxWeiKey_('CONFIG'),JSON.stringify({...config,enabled:true}));
    } catch (_) {
      if (created) ScriptApp.deleteTrigger(created);
      throw Error('Activation state could not be stored safely.');
    }
    return {enabled:true, handler:HX_WEI_DISPATCH.handler, cadenceMinutes:HX_WEI_DISPATCH.cadence, timezone:'America/New_York', sent:false};
  });
  if (!result) throw Error('The watch is busy; no activation performed.');
  return result;
}

/** Owner-only. Turns off future claims and removes only the registered watch trigger. */
function disableWeeklyExtremeWatch() {
  hxWeiRequireOwner_();
  const props = hxProps_();
  const result = hxWeiLocked_(LockService.getScriptLock(),() => {
    let cfg;
    try { cfg = hxWeiConfig_(props.getProperty(hxWeiKey_('CONFIG'))); }
    catch (_) { cfg = hxWeiConfig_(null); }
    props.setProperty(hxWeiKey_('CONFIG'),JSON.stringify({...cfg,enabled:false}));
    const uid = props.getProperty(hxWeiKey_('TRIGGER'));
    let removed = 0;
    for (const trigger of hxWeiOperatorTriggers_()) {
      if (uid && String(trigger.getUniqueId()) === uid && trigger.getEventType() === ScriptApp.EventType.CLOCK) { ScriptApp.deleteTrigger(trigger); removed++; }
    }
    props.deleteProperty(hxWeiKey_('TRIGGER'));
    return {enabled:false, removed, sent:false};
  });
  if (!result) throw Error('The watch is busy; no settings changed.');
  return result;
}

function hxWeiPreviewFrom_(packet, cfg, now, symbol) {
  if (!packet || !Array.isArray(packet.windows) || !(hxWeiMs_(packet.publishedAt) <= now && now < hxWeiMs_(packet.validUntil))) return {symbol,dueAt:null,sent:false};
  const policy = {...cfg,enabled:true};
  const dates = [...new Set(packet.windows.filter(row => row.symbol === symbol)
    .map(row => hxWeiMs_(row.start) - cfg.leadMinutes * 60000).filter(due => isFinite(due) && due >= now))].sort((a,b)=>a-b);
  for (const at of dates) {
    const plan = hxWeiPlan_(packet,policy,new Date(at),[],{},{});
    const job = plan.jobs.find(j=>j.kind==='watch' && hxWeiMs_(j.dueAt)===at && j.members.some(item=>item.symbol===symbol));
    if (job) return {symbol,dueAt:job.dueAt,deliverUntil:job.latestAt,dueAtEastern:Utilities.formatDate(new Date(at),'America/New_York','EEE, MMM d, yyyy HH:mm z'),
      leadMinutes:cfg.leadMinutes,mode:'no-send historical preview',enabled:cfg.enabled,
      text:hxWeiRenderAvailable_(job,job.members.filter(item=>item.symbol===symbol)),sent:false};
  }
  return {symbol,dueAt:null,sent:false};
}

/** Owner-only. Purely reads configured policy/publication; no workbook reads or delivery. */
function previewWeeklyExtremeWatch(symbol) {
  hxWeiRequireOwner_();
  const id = symbol === undefined ? 'XAGUSD' : String(symbol);
  if (!/^[A-Z][A-Z0-9]{1,15}$/.test(id)) throw Error('Use an instrument symbol.');
  const output = hxWeiPreviewFrom_(hxWeiActiveSchedule_(),hxWeiConfig_(hxProps_().getProperty(hxWeiKey_('CONFIG'))),Date.now(),id);
  console.log(JSON.stringify(output));
  return output;
}

/** Read-only owner status. IDs, provider response body, settings secrets and destinations are not exposed. */
function inspectWeeklyExtremeWatch() {
  hxWeiRequireOwner_();
  const props = hxProps_(), config = hxWeiConfig_(props.getProperty(hxWeiKey_('CONFIG'))), uid = props.getProperty(hxWeiKey_('TRIGGER'));
  const triggers = hxWeiOperatorTriggers_();
  const raw = props.getProperties(), counts = {}, history = [];
  let latestReceipt=null;
  for (const key of Object.keys(raw)) {
    if (key.startsWith(hxWeiKey_('RECEIPT_'))) {
      const state = hxWeiJson_(raw[key]);
      if (state) {
        counts[state.state] = (counts[state.state] || 0) + 1;
        if (!latestReceipt || state.at>latestReceipt.at) latestReceipt={at:state.at,state:state.state};
      }
    } else if (key.startsWith(hxWeiKey_('HISTORY_'))) {
      const event = hxWeiJson_(raw[key]);
      if (event) history.push(event);
    }
  }
  const registered=triggers.length===1 && String(triggers[0].getUniqueId())===uid && triggers[0].getEventType()===ScriptApp.EventType.CLOCK;
  const packet=hxWeiActiveSchedule_(), now=Date.now();
  const within=packet && hxWeiMs_(packet.publishedAt)<=now && now<hxWeiMs_(packet.validUntil);
  const state=!config.enabled?'disabled':!registered?'uninstalled_or_conflicting_trigger':!within?'publication_missing_or_expired':'enabled';
  return {state,config, cadenceMinutes:HX_WEI_DISPATCH.cadence, timezone:'America/New_York', telegramConfigured:Boolean(hxWeiTelegramTarget_()),
    managedTriggerCount:triggers.length, registered, lastScan:hxWeiJson_(raw[hxWeiKey_('HEARTBEAT')]),
    publication:hxWeiJson_(raw[hxWeiKey_('LOOKAHEAD')]),latestReceipt,outcomes:counts,patternHistory:history.sort((a,b)=>b.at-a.at),sent:false};
}

function getWeeklyExtremeWatchPatternArchive() {
  hxWeiRequireOwner_();
  const all=hxProps_().getProperties();
  return Object.keys(all).filter(key=>key.startsWith(hxWeiKey_('HISTORY_'))).map(key=>hxWeiJson_(all[key]))
    .filter(Boolean).sort((a,b)=>b.at-a.at);
}

/** Bound to one installable clock event. A direct/manual call cannot invoke delivery. */
function dispatchWeeklyExtremeWatch(event) {
  const props = hxProps_();
  if (!event || !event.triggerUid || event.authMode !== ScriptApp.AuthMode.FULL || !hxWeiOwner_(true) ||
      String(event.triggerUid) !== props.getProperty(hxWeiKey_('TRIGGER'))) return {state:'not_registered_clock', attempted:0};
  try {
    const summary=hxWeiDispatchAt_({props,lock:LockService.getScriptLock(),clock:()=>Date.now(),publication:hxWeiActiveSchedule_,
      context:hxWeiWatchContext_,target:hxWeiTelegramTarget_,transport:hxExecutiveSendTelegram_,
      audit:summary=>console.log('Weekly Extreme Watch '+JSON.stringify(summary))});
    hxWeiHeartbeat_(props,summary.state,Date.now());
    return summary;
  } catch (_) {
    const summary = {state:'execution_failed_safe',attempted:null};
    console.log('Weekly Extreme Watch '+JSON.stringify(summary));
    try { hxWeiHeartbeat_(props,summary.state,Date.now()); } catch (_) { /* Monitoring must not retry delivery. */ }
    return summary;
  }
}

function hxWeiHeartbeat_(props, state, at) {
  const last=hxWeiJson_(props.getProperty(hxWeiKey_('HEARTBEAT')));
  if (!last || at-last.at>=3600000 || state!==last.state) {
    props.setProperty(hxWeiKey_('HEARTBEAT'),JSON.stringify({state,at}));
    try { if(typeof hxWsaiPulse_==='function') hxWsaiPulse_(props,state,at); }
    catch (_) { console.log('Research heartbeat unavailable'); }
  }
}

function hxWeiReceiptKey_(member) { return hxWeiKey_('RECEIPT_'+hxWeiDigest_(member.slotId)); }
function hxWeiCanClaim_(raw, member, when, loadContext) {
  if (!raw) return true;
  const item = hxWeiJson_(raw);
  return Boolean(item && item.state==='retry' && (loadContext || item.id===member.id) && item.attempt===1 && when>=item.notBefore);
}

function hxWeiStore_(props, values) {
  for (const value of Object.values(values)) {
    if (encodeURIComponent(value).replace(/%[A-F0-9]{2}/g,'x').length>7400) throw Error('Watch state exceeds the per-entry retention bound.');
  }
  props.setProperties(values);
  // Verify durable state before any outbound request follows an interrupted/multi-entry write.
  if (Object.keys(values).some(key=>props.getProperty(key)!==values[key])) throw Error('Watch state could not be verified.');
}

function hxWeiPending_(raw, now, sourceSha256) {
  return Object.keys(raw).filter(k=>k.startsWith(hxWeiKey_('PENDING_'))).flatMap(key=>{
    const job = hxWeiJson_(raw[key]);
    return job && job.kind==='pattern' && job.sourceSha256===sourceSha256 && now<hxWeiMs_(job.latestAt) ? [{...job,pendingKey:key}] : [];
  });
}

function hxWeiSweep_(props, all, now) {
  const day = new Date(now).toISOString().slice(0,10);
  if (all[hxWeiKey_('LAST_SWEEP')]===day) return;
  const archives = [];
  for (const key of Object.keys(all)) {
    if (key.startsWith(hxWeiKey_('RECEIPT_'))) {
      const row = hxWeiJson_(all[key]);
      if (row && row.until < now - HX_WEI_DISPATCH.receiptDays * 86400000) props.deleteProperty(key);
    } else if (key.startsWith(hxWeiKey_('PENDING_'))) {
      const row = hxWeiJson_(all[key]);
      if (row && hxWeiMs_(row.latestAt)<=now) props.deleteProperty(key);
    } else if (key.startsWith(hxWeiKey_('HISTORY_'))) {
      const row = hxWeiJson_(all[key]);
      if (row && row.at<now-HX_WEI_DISPATCH.historyDays*86400000) props.deleteProperty(key);
      else if (row) archives.push([key,row.at]);
    }
  }
  archives.sort((a,b)=>b[1]-a[1]).slice(HX_WEI_DISPATCH.maxHistory).forEach(row=>props.deleteProperty(row[0]));
  props.setProperty(hxWeiKey_('LAST_SWEEP'),day);
}

/** Atomically journal new comparable baselines and their pending notices before committing the revision. */
function hxWeiApplyRevision_(props, raw, packet, cfg, now, revision) {
  const prefix = hxWeiKey_('BASE_');
  const previous = Object.fromEntries(Object.keys(raw).filter(key=>key.startsWith(prefix)).flatMap(key=>{
    const decoded = hxWeiJson_(raw[key]); return decoded ? [[key.slice(prefix.length),decoded]] : [];
  }));
  const plan = hxWeiPlan_(packet,cfg,new Date(now),[],{},previous), writes = {};
  for (const [key,profile] of Object.entries(plan.patterns)) {
    if (!/^[A-Z][A-Z0-9]{1,15}\|(high|low)$/.test(key)) throw Error('Invalid published profile identity.');
    const old = previous[key], encoded = JSON.stringify(profile);
    if (old && JSON.stringify(old)===encoded) continue;
    if (old && (old.signature!==profile.signature || old.basis!==profile.basis)) {
      const archiveKey = hxWeiKey_('HISTORY_'+hxWeiDigest_(key+'|'+JSON.stringify(old)));
      if (!raw[archiveKey]) writes[archiveKey]=JSON.stringify({at:now, key, previous:old});
    }
    writes[prefix+key]=encoded;
  }
  const upcoming = packet.windows.filter(row => hxWeiWindowValid_(row,hxWeiMs_(packet.publishedAt),hxWeiMs_(packet.validUntil)) &&
    hxWeiEnabled_(cfg,row.symbol,row.side,row.role) && (hxWeiMs_(row.start)-cfg.leadMinutes*60000)>now)
    .sort((a,b)=>hxWeiMs_(a.start)-hxWeiMs_(b.start)).map(row=>[row.symbol,row.side,row.role,row.start]);
  writes[hxWeiKey_('LOOKAHEAD')] = JSON.stringify({asOf:packet.publishedAt,validUntil:packet.validUntil,leadMinutes:cfg.leadMinutes,
    windows:upcoming.slice(0,120),totalPublished:upcoming.length});
  const pending = {};
  for (const job of plan.jobs.filter(entry=>entry.kind==='pattern')) {
    pending[hxWeiKey_('PENDING_'+hxWeiDigest_(job.slotIds.join('|')))]=JSON.stringify({...job,sourceSha256:packet.sourceSha256});
  }
  // A process dying while writing baselines must not silently lose a material pattern change.
  if (Object.keys(pending).length) {
    hxWeiStore_(props,pending);
    props.setProperty(hxWeiKey_('HAS_PENDING'),'yes');
  }
  hxWeiStore_(props,writes);
  props.setProperty(hxWeiKey_('REVISION'),revision);
}

function hxWeiRunJob_(job, revision, configRaw, deps, target) {
  const {props,lock,clock} = deps;
  const current=()=>job.kind==='structural' ? Boolean(deps.structuralCurrent && deps.structuralCurrent()) :
    props.getProperty(hxWeiKey_('REVISION'))===revision && props.getProperty(hxWeiKey_('CONFIG'))===configRaw;
  const claim = hxWeiLocked_(lock,()=>{
    const at=clock(), due=hxWeiMs_(job.dueAt), until=hxWeiMs_(job.latestAt);
    if (!(due<=at && at<until) || !current()) return {state:'expired_or_reconfigured',members:[]};
    const reserved={}, members=[];
    for (const member of job.members) {
      const key=hxWeiReceiptKey_(member), raw=props.getProperty(key);
      if (!hxWeiCanClaim_(raw,member,at)) continue;
      if (member.band && hxWsaiOverlap_(props.getProperties(),member.band)) continue;
      reserved[key]=JSON.stringify({state:'claimed',id:member.id,at,until,attempt:raw?2:1,
        ...(member.band?{band:member.band}:{})});
      members.push({member,key});
    }
    if (!members.length) {
      // Pending entries only survive while there is a valid, explicitly rejected rate-limit retry.
      if (job.pendingKey && !job.members.some(member=>{
        const prior=hxWeiJson_(props.getProperty(hxWeiReceiptKey_(member)));
        return prior && prior.state==='retry' && prior.id===member.id && prior.notBefore<until;
      })) props.deleteProperty(job.pendingKey);
      return {state:'already_guarded',members};
    }
    const body = job.kind==='structural' ? job.text : hxWeiRenderAvailable_(job,members.map(item=>item.member));
    if (typeof body!=='string' || !body.trim() || body.length>3800) return {state:'render_invalid',members:[]};
    hxWeiStore_(props,reserved);
    return {state:'claimed',members,reserved,until,body};
  });
  if (!claim || !claim.members.length) return {state:claim?claim.state:'lock_busy',attempted:0};
  let result = {status:'expired_or_reconfigured'}, attempted = 0;
  if (clock()<claim.until && current() && deps.target()===target) {
    attempted=1;
    try { result=deps.transport(claim.body,target) || {status:'ambiguous'}; }
    catch (_) { result={status:'ambiguous'}; }
  }
  const finish = hxWeiLocked_(lock,()=>{
    const states={}, at=clock();
    for (const {key} of claim.members) {
      const original=hxWeiJson_(claim.reserved[key]);
      if (props.getProperty(key)!==claim.reserved[key]) throw Error('Watch receipt changed during delivery.');
      const accepted=result.status==='accepted' && Number.isInteger(result.id);
      const rejected=result.status==='rejected';
      const notBefore=at+HX_WEI_DISPATCH.retryDelayMs;
      const retry=rejected && /\bHTTP 429\b/.test(String(result.reason || '')) && original.attempt===1 && notBefore<claim.until;
      const state=accepted?'accepted':retry?'retry':rejected?'rejected':attempted?'ambiguous':'expired';
      states[key]=JSON.stringify({...original,state,at,...(retry?{notBefore}:{}),...(accepted?{providerMessageId:result.id}:{})});
    }
    hxWeiStore_(props,states);
    const code = hxWeiJson_(Object.values(states)[0]).state;
    if (job.pendingKey && code!=='retry') props.deleteProperty(job.pendingKey);
    return code;
  });
  // A claim left behind by any interruption is terminal for replay (operator audit only).
  return {state:finish || 'audit_required',attempted};
}

/** Injectable internals for simulated clocks; only a registered clock calls this in production. */
function hxWeiDispatchAt_(deps, mode) {
  if (hxNotificationDeliverySuppressed_(mode || {})) return {state:'dry_run',attempted:0};
  let structural=null;
  if (typeof hxWsaiDispatch_==='function') {
    try { structural=hxWsaiDispatch_(deps,mode); }
    catch (_) {
      deps.audit({state:'structural_failed_safe',attempted:null});
      const raw=deps.props.getProperty('HX_WSAI_CONFIG');
      if (raw && hxWeiJson_(raw)?.absolute===false) return {state:'structural_failed_safe',attempted:0};
      if (raw) structural={absolute:true,attempted:0,reserved:[],state:'structural_failed_safe'};
    }
  }
  if (structural && (!structural.absolute || structural.state==='lock_busy')) return {state:'structural_only',attempted:structural.attempted,structural};
  const result=hxWeiAbsoluteDispatch_(deps,structural);
  return structural ? {...result,attempted:result.attempted+structural.attempted,structural} : result;
}

function hxWeiAbsoluteDispatch_(deps,structural) {
  const {props,lock,clock} = deps, now=clock();
  const configRaw=props.getProperty(hxWeiKey_('CONFIG')), cfg=hxWeiConfig_(configRaw);
  if (!cfg.enabled) return {state:'disabled',attempted:0};
  const packet=deps.publication();
  if (!packet || packet.schema!=='harmonexus.wei.watch.v1' || !Array.isArray(packet.windows) || !Array.isArray(packet.patterns) ||
      packet.windows.length>500 || packet.patterns.length>80 || !/^[a-f0-9]{64}$/.test(packet.sourceSha256 || '') ||
      !(hxWeiMs_(packet.publishedAt)<=now && now<hxWeiMs_(packet.validUntil) && hxWeiMs_(packet.validUntil)-hxWeiMs_(packet.publishedAt)<=16*86400000))
    return {state:'no_current_publication',attempted:0};
  const revision=hxWeiDigest_(packet.sourceSha256+'|'+packet.publishedAt+'|'+packet.validUntil+'|'+JSON.stringify(cfg));
  // Cheap epoch prefilter keeps idle ticks away from Calendar, workbook, provider, and date-format service calls.
  const maybeDue=packet.windows.some(row=>{
    const start=hxWeiMs_(row?.start), due=start-cfg.leadMinutes*60000;
    return due<=now && now<Math.min(start,due+HX_WEI_WATCH_POLICY_.graceMs);
  });
  const current=maybeDue?hxWeiPlan_(packet,cfg,new Date(now),[],{},{}).jobs.filter(job=>job.kind==='watch'):[];
  const needsRevision=props.getProperty(hxWeiKey_('REVISION'))!==revision;
  if (!current.length && !needsRevision && !props.getProperty(hxWeiKey_('HAS_PENDING'))) return {state:'idle',attempted:0};
  const prepare=hxWeiLocked_(lock,()=>{
    if (props.getProperty(hxWeiKey_('CONFIG'))!==configRaw) return [];
    let all=props.getProperties();
    if (all[hxWeiKey_('REVISION')]!==revision) {
      hxWeiApplyRevision_(props,all,packet,cfg,now,revision);
      all=props.getProperties();
    }
    hxWeiSweep_(props,all,now);
    const eligible = item=>hxWeiEnabled_(cfg,item.symbol,item.side,'primary');
    const pending = hxWeiPending_(all,now,packet.sourceSha256).flatMap(job=>{
      const members=cfg.patterns?job.members.filter(eligible):[];
      if (!members.length) { props.deleteProperty(job.pendingKey); return []; }
      return [{...job,members}];
    });
    if (!pending.length && all[hxWeiKey_('HAS_PENDING')]) props.deleteProperty(hxWeiKey_('HAS_PENDING'));
    return pending;
  });
  if (!prepare) return {state:'lock_busy',attempted:0};
  if (!current.length && !prepare.length) return {state:'publication_ready',attempted:0};
  const target=deps.target();
  if (!target) return {state:'telegram_unavailable',attempted:0};
  const candidates=current.filter(job=>job.members.some(member=>hxWeiCanClaim_(props.getProperty(hxWeiReceiptKey_(member)),member,now,true)));
  let watchJobs=[];
  if (candidates.length) {
    let context;
    try { context=deps.context(new Date(now),[...new Set(candidates.flatMap(job=>job.members.map(member=>member.symbol)))]); }
    catch (_) { context=null; }
    watchJobs=hxWeiPlan_(packet,cfg,new Date(now),context?.events || [],context?.liveContext || {},{}).jobs.filter(job=>job.kind==='watch');
  }
  const sort = (a,b) => Number(!a.members.some(item=>item.symbol==='XAGUSD'))-Number(!b.members.some(item=>item.symbol==='XAGUSD')) ||
    Number(a.kind!=='watch')-Number(b.kind!=='watch') || hxWeiMs_(a.dueAt)-hxWeiMs_(b.dueAt);
  if (structural) watchJobs=watchJobs.map(job=>hxWsaiKeepAbsolute_(job,structural,packet)).filter(Boolean);
  const selected=watchJobs.concat(prepare).sort(sort).slice(0,HX_WEI_DISPATCH.maxPerTick-(structural?.attempted || 0));
  const outcomes=selected.map(job=>hxWeiRunJob_(job,revision,configRaw,deps,target));
  const summary={state:'evaluated',attempted:outcomes.reduce((n,row)=>n+row.attempted,0),outcomes:outcomes.map(row=>row.state)};
  if (selected.length) deps.audit(summary);
  return summary;
}
