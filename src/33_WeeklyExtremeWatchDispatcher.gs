/** Separate Telegram watch lifecycle. No execution path invokes the morning briefing. */
const HX_WEI_DISPATCH = Object.freeze({
  prefix:'HX_WEI_WATCH_', handler:'dispatchWeeklyExtremeWatch', cadence:5, maxPerTick:8,
  retryDelayMs:5 * 60000, receiptDays:35, historyDays:180, maxHistory:48,
  flags:Object.freeze(['enabled','high','low','primary','secondary'])
});

function hxWeiOwn_(value, key) { return Object.prototype.hasOwnProperty.call(value, key); }
function hxWeiKey_(suffix) { return HX_WEI_DISPATCH.prefix + suffix; }
function hxWeiActiveSchedule_() { return null; }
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

// Preserve the registered trigger name and durable receipt namespace, not the retired product.
function configureWeeklyExtremeWatch() { hxWeiRequireOwner_(); throw Error('Absolute watches retired'); }
function enableWeeklyExtremeWatch() { hxWeiRequireOwner_(); throw Error('Absolute watches retired'); }
function previewWeeklyExtremeWatch() { hxWeiRequireOwner_(); return {state:'retired',sent:false}; }
function disableWeeklyExtremeWatch() {
  hxWeiRequireOwner_();
  return hxWeiLocked_(LockService.getScriptLock(),()=>{
    const props=hxProps_(),raw=props.getProperties();
    const config={enabled:false,high:false,low:false,primary:false,secondary:false,patterns:false};
    const structural=hxWsaiConfig_(raw.HX_WSAI_CONFIG);
    hxWeiStore_(props,{[hxWeiKey_('CONFIG')]:JSON.stringify(config),
      HX_WSAI_CONFIG:JSON.stringify({...structural,absolute:false,leadMinutes:60})});
    const stale=Object.keys(raw).filter(k=>k.startsWith(hxWeiKey_('PENDING_')) ||
      ['HAS_PENDING','LOOKAHEAD','REVISION'].some(s=>k===hxWeiKey_(s)));
    for (const k of stale) props.deleteProperty(k);
    return {enabled:false,cleared:stale.length,remaining:stale.filter(k=>props.getProperty(k)!=null).length,sent:false};
  });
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
  const state='retired';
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
    const summary=hxWeiDispatchAt_({props,lock:LockService.getScriptLock(),clock:()=>Date.now(),publication:()=>null,
      context:hxWeiWatchContext_,target:hxWeiTelegramTarget_,transport:hxExecutiveSendTelegram_,
      audit:summary=>console.log('Structural watch '+JSON.stringify(summary))});
    hxWeiHeartbeat_(props,summary.state,Date.now());
    return summary;
  } catch (_) {
    const summary = {state:'execution_failed_safe',attempted:null};
    console.log('Structural watch '+JSON.stringify(summary));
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

function hxWeiRunJob_(job, revision, configRaw, deps, target) {
  const {props,lock,clock} = deps;
  // Fail closed even for previously journaled jobs or a mistakenly re-enabled preference.
  if (job.kind!=='structural' || !job.members?.length ||
      !job.members.every(m=>m.slotId.startsWith('wsai|')) ||
      /WEEKLY EXTREME|WEEKLY (HIGH|LOW) DAY/i.test(job.text))
    return {state:'retired',attempted:0};
  const current=()=>Boolean(deps.structuralCurrent && deps.structuralCurrent());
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
    const body = job.text;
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
  let outlook={attempted:0};
  if (typeof hxStructuralOutlook_==='function') {
    try { outlook=hxStructuralOutlook_(deps,'clock'); }
    catch (_) { deps.audit({state:'outlook_failed_safe'}); }
  }
  const structural=typeof hxWsaiDispatch_==='function' ? hxWsaiDispatch_(deps,mode) : null;
  return {state:structural?'structural_only':'disabled',attempted:(structural?.attempted||0)+outlook.attempted,
    structural,outlook:outlook.state||null};
}
