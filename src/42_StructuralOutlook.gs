/** One Sunday edition per New York date, independent of live confirmation and the morning log. */
function hxOutlookText_(book,now,observation) {
  const row=book.instruments.XAGUSD, date=hxWeiEtPart_(now,'yyyy-MM-dd');
  const point=n=>hxWsaiMovement_(row,n), window=w=>w.day+' '+hxWsaiClock_(w);
  const recent=Date.parse(date)-Date.parse(book.through)<=7*86400000;
  if (!hxWeiDate_(book.through)||book.through>date||book.predictive!==false) throw Error('Invalid research edition');
  const fresh=recent && observation?.symbol==='XAGUSD' && hxWsaiEnvironment_(book,observation,now);
  const lines=['XAGUSD · SILVER   |   '+date,
    'Historical research through '+book.through+(recent?'':' · renewal overdue'),
    fresh?fresh.text:'Last settled structure: '+row.snapshot.long+' (20 sessions) · '+row.snapshot.medium+' (5 sessions). No live confirmation.'];
  for (const side of ['bullish','bearish']) {
    const p=row.patterns['24h'][side],w=p.primary;
    lines.push('',side.toUpperCase()+' ORIGIN · 24 TRADING HOURS',window(w),
      ...(p.secondary?[(p.ties?.length>1?'Co-leader: ':'Secondary: ')+window(p.secondary)]:[]),
      'Typical move '+point(w.gross)+' · after confirmation '+point(w.post),
      'Run '+(Number.isFinite(w.duration)?w.duration+' trading hours':'unavailable')+' · pullback '+point(w.retracement),
      w.weeks+'/'+w.exposed+' exposed weeks · '+(w.n<5?'exploratory':'descriptive'));
  }
  const b=row.balance;
  lines.push('','CONSOLIDATION','Lower rotation: '+window(b.lower),'Upper rotation: '+window(b.upper),
    'Completed traversal '+point(b.magnitude)+' · balanced starts '+point(b.balanced),
    '','LONGER CONTINUATION','Typical / after confirmation · bullish then bearish');
  for (const d of ['3','5','10','20']) {
    const pair=row.patterns[d];
    if (!pair?.bullish?.primary || !pair?.bearish?.primary) {
      lines.push(d+' sessions: unavailable');
      continue;
    }
    lines.push(d+' sessions: '+['bullish','bearish'].map(side=>{
      const p=pair[side].primary;
      return point(p.gross)+' / '+point(p.post);
    }).join('  |  '));
  }
  lines.push('',HX_TREND_PRESERVATION.title,HX_TREND_PRESERVATION.text,'','CATALYST WATCH');
  let events=[];
  try {events=hxWeiContextCalendar_(new Date(now),['XAGUSD'])
    .filter(e=>Date.parse(e.at)>now && Date.parse(e.at)<=now+7*86400000)
    .sort((a,b)=>Date.parse(a.at)-Date.parse(b.at)).slice(0,3);} catch (_) { /* historical edition remains available */ }
  lines.push(...(events.length?events.map(e=>e.label+' · '+e.localDate+' '+hxWeiEtPart_(Date.parse(e.at),'HH:mm')+' ET'):
    ['No verified release available for the next seven days.']));
  lines.push('','NEXT STRUCTURAL WATCH');
  const next=fresh && hxWsaiWindows_(book,'XAGUSD',observation,now)[0];
  if (next) lines.push(next.localDate+' · '+next.w.direction+' · '+window(next.w),
    'Reminder target '+hxWeiEtPart_(next.start-3600000,'HH:mm')+' ET · subject to recheck.');
  else {
    // Conditional illustration only. Do not stage an observation or authorize a reminder.
    const w=!fresh && recent && hxOutlookReference_(book,now);
    lines.push(w?'If '+row.snapshot.long+' is confirmed: '+w.direction+' · '+window(w):
      'No eligible window established. Await reviewed sessions and fresh structure.');
  }
  lines.push('Reminders require fresh evidence 60 minutes before the window.',
    'Historical excursions are not forecasts or attainable returns.');
  return hxWeiFormatWatch_('WEEKLY STRUCTURAL OUTLOOK',lines);
}

function hxOutlookReference_(book,now) {
  const row=book.instruments.XAGUSD,choices=hxWsaiChoices_(row,row.snapshot.long),candidates=[];
  for (const s of book.sessions||[]) for (const w of choices) {
    const day=w.start>=18?hxWeiEtPart_(Date.parse(s.open),'yyyy-MM-dd'):s.date;
    if (s.holidayReviewed!==true || s.closed!==false || hxWeiWeekday_(day)!==w.day) continue;
    const at=hxAuctionOffsetTime_(day,hxWsaiClock_(w).slice(0,5),'America/New_York');
    if (now<at && Date.parse(s.open)<=at && at+14400000<=Date.parse(s.close) &&
        hxWeiEtPart_(at+14400000,'HH:mm')===hxWsaiClock_(w).slice(6,11)) candidates.push({at,w});
  }
  return candidates.sort((a,b)=>a.at-b.at)[0]?.w;
}

function hxStructuralOutlook_(deps,mode,expected) {
  const {clock,props}=deps, now=clock(),day=hxWeiEtPart_(now,'yyyy-MM-dd');
  const idle={attempted:0,state:'outside_window',sent:false};
  if (hxWeiWeekday_(day)!=='Sunday') return idle;
  const due=hxAuctionOffsetTime_(day,'12:00','America/New_York');
  if (now<due || (mode==='clock' && now>=due+3600000)) return idle;
  const slot='outlook|'+day,member={slotId:'wsai|XAGUSD|'+slot};
  const read=()=>hxWeiJson_(props.getProperty(hxWeiReceiptKey_(member)));
  const prior=read();
  const receipt=r=>({state:r.state,at:r.at,messageId:r.providerMessageId||null,attempted:0,sent:false});
  if (prior && prior.state!=='retry') return receipt(prior);
  const release=props.getProperty('HX_WSAI_RELEASE'),lease=hxWeiJson_(release);
  if (!lease?.enabled || hxNotificationDeliverySuppressed_({})) return {...idle,state:'held'};
  const book=hxWsaiBook_();
  if (book.source!==lease.source) return {...idle,state:'source_mismatch'};
  const text=hxOutlookText_(book,now,hxWsaiInput_(props,'XAGUSD'));
  const digest=hxWeiDigest_(text);
  if (mode==='preview') return {...idle,state:'preview',day,text,digest};
  if (mode!=='clock' && (mode!=='attended'||day!=='2026-12-27'||expected!==digest)) throw Error('Outlook approval mismatch');
  const target=deps.target();
  if (!target) return {...idle,state:'recipient_unavailable'};
  const until=mode==='clock'?due+3600000:Math.min(now+600000,due+43200000);
  const job=hxWsaiJob_('XAGUSD',slot,text,due,until,book.source);
  const structuralCurrent=()=>props.getProperty('HX_WSAI_RELEASE')===release && !hxNotificationDeliverySuppressed_({});
  const result=hxWeiRunJob_(job,book.source,null,{...deps,structuralCurrent},target);
  const r=read();
  return {...(r?receipt(r):idle),state:r?.state||result.state,digest,attempted:result.attempted,
    sent:result.attempted===1 && r?.state==='accepted'};
}

function ownerStructuralOutlook(digest) {
  hxWeiRequireOwner_();
  return hxStructuralOutlook_({props:hxProps_(),clock:()=>Date.now(),lock:LockService.getScriptLock(),
    target:hxWeiTelegramTarget_,transport:hxExecutiveSendTelegram_},digest?'attended':'preview',digest);
}
