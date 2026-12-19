/** Fresh H1 observation reducer. A historical reminder never creates an episode. */
function hxWsaiBar_(bar,now) {
  return bar && bar.verified===true && bar.complete===true &&
    [bar.o,bar.h,bar.l,bar.c,bar.t,bar.end,bar.previousEnd].every(Number.isFinite) &&
    bar.l>0 && bar.l<=Math.min(bar.o,bar.c) && Math.max(bar.o,bar.c)<=bar.h &&
    bar.end-bar.t===3600000 && bar.previousEnd<=bar.t && bar.end<=now && now-bar.end<=1200000 &&
    hxWeiDate_(bar.session) && (bar.previousEnd===bar.t || bar.closureVerified===true);
}

function hxWsaiObserve_(state,input,now) {
  const b=input.bar;
  if (!b || !hxWsaiBar_(b,now) || !input.provider || input.verified!==true ||
      (state && (state.provider!==input.provider || state.source!==input.source ||
        state.symbol!==input.symbol || state.end!==b.previousEnd))) return null;
  const v=JSON.parse(JSON.stringify(state || {provider:input.provider,source:input.source,symbol:input.symbol,
    active:[],pending:[],lastSession:null}));
  const changes=[];
  const say=(x,text)=>changes.push({id:x.id+'|'+text,side:x.side,stage:text,at:b.end});
  const ahead=(x,p)=>x.sign*(p-x.anchor);
  const invalid=x=>ahead(x,x.sign>0?b.l:b.h)<0;
  for (const x of v.active) {
    if (invalid(x)) {
      say(x,'Origin invalidated');
      x.closed=true;
      continue;
    }
    if (x.session!==b.session) { x.sessions++; x.session=b.session; }
    const top=x.sign*((x.sign>0?b.h:b.l)-x.confirmedPrice);
    const bottom=x.sign*((x.sign>0?b.l:b.h)-x.confirmedPrice);
    x.pullback=Math.max(x.pullback,x.best-bottom,top-x.sign*(b.c-x.confirmedPrice));
    x.best=Math.max(x.best,top);
    if (!x.sustained && b.end>x.confirmedAt && x.bars<12 &&
        x.sign*(x.lastClose-x.boundary)>0 && x.sign*(b.c-x.boundary)>0 &&
        x.sign*(b.c-x.confirmedPrice)>0 && ahead(x,b.c)>=3*x.scale) {
      x.sustained=true;
      say(x,'Continuation observed');
    }
    x.lastClose=b.c;
    x.bars++;
  }
  v.active=v.active.filter(x=>!x.closed);
  if (v.active.length && !v.active.some(a=>!a.parent)) {
    const successor=v.active[0];
    successor.previousParent=successor.parent;
    successor.parent=null;
    successor.role='parent';
    for (const other of v.active.slice(1)) other.parent=successor.id;
  }
  for (const x of v.pending) {
    if (invalid(x)) {say(x,'Candidate invalidated'); x.closed=true; continue;}
    x.age++;
    const broken=x.sign*(b.c-x.boundary)>0, displaced=ahead(x,b.c)>=2*x.scale;
    if (displaced && !x.displaced) {say(x,'Displacement observed'); x.displaced=true;}
    if (broken && !x.broken) {say(x,'Structure break observed'); x.broken=true;}
    if (broken && displaced) {
      const parent=v.active.find(a=>!a.parent);
      const correction=parent && parent.side!==x.side;
      const role=!parent?'parent':correction?'correction':'child';
      const event={...x,role,parent:parent?.id || null,confirmedAt:b.end,confirmedPrice:b.c,
        sessions:1,session:b.session,lastClose:b.c,bars:0,best:0,pullback:0,sustained:false};
      if (correction && parent.best-parent.sign*(b.c-parent.confirmedPrice)>=
          Math.max(2*parent.scale,0.5*(parent.best+ahead(parent,parent.confirmedPrice)))) {
        event.potentialReversal=true;
        say(x,'Possible parent transition · not a broad reversal');
      }
      // One parent and the latest active continuation/correction. Never reset at Friday.
      v.active=v.active.filter(a=>a.role!==role);
      v.active.push(event);
      x.closed=true;
      say(x,'Observable confirmation · '+role);
    }
  }
  v.pending=v.pending.filter(x=>!x.closed && x.age<12);
  // Require a complete, independently checked opening range and prior four-hour boundary.
  const r=input.range;
  if (r && r.verified===true && r.asOf<=b.t && b.t-r.asOf<=3600000 &&
      [r.low,r.high,r.scale,r.priorHigh,r.priorLow].every(Number.isFinite) &&
      r.scale>0 && r.low<r.high && r.priorLow<r.priorHigh && r.low<b.c && b.c<r.high) {
    const lower=b.l<=r.low, upper=b.h>=r.high;
    if (lower!==upper) {
      const side=lower?'bullish':'bearish';
      if (!v.pending.some(x=>x.side===side)) {
        const x={id:input.symbol+'|'+b.t+'|'+side,side,sign:lower?1:-1,age:0,
          origin:b.t,anchor:lower?b.l:b.h,scale:r.scale,boundary:lower?r.priorHigh:r.priorLow};
        v.pending.push(x);
        say(x,'Opening-range rejection · developing candidate');
      }
    }
  }
  v.end=b.end;
  v.lastSession=b.session;
  return {state:v,changes};
}

function hxWsaiPattern_(row,side) {
  if (side==='lower' || side==='upper') {
    const w=row.balance[side];
    return w && {day:w.day,start:w.start,n:w.events,value:row.balance.magnitude,rate:w.hits/w.events};
  }
  const w=row.patterns['24h'][side].primary;
  return w && {day:w.day,start:w.start,n:w.n,value:w.gross,rate:w.positive/w.n};
}

function hxWsaiChange_(a,b) {
  if (!a || !b || a.n<5 || b.n<5 || ![a.rate,b.rate,a.value,b.value].every(Number.isFinite)) return false;
  const shift=a.day!==b.day || a.start!==b.start;
  const size=a.value>0 && Math.abs(b.value-a.value)/a.value>=.25;
  const persistence=Math.abs(b.rate-a.rate)>=.15;
  // Descriptive screening only: a shift must have independent magnitude or persistence support.
  return (shift && (size || persistence)) || (size && persistence);
}

function hxWsaiPatternText_(row,symbol,side,a,b,book) {
  const describe=x=>x.day+' '+hxWsaiClock_({...x,end:x.start+4})+' · '+hxWsaiMovement_(row,x.value)+
      ' · '+Math.round(x.rate*100)+'% '+(['lower','upper'].includes(side)?'traversals':'intact and ahead')+' (n='+x.n+')';
  return hxWeiFormatWatch_('STRUCTURAL PATTERN CHANGE',[symbol+' · '+side,'Previous: '+describe(a),
    'New: '+describe(b),'Reviewed through '+book.through,'Historical timing and follow-through changed. Not a directional forecast.']);
}
