/** Render the real dispatcher preview with external services absent. */
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import {parseArgs} from 'node:util';

const {values}=parseArgs({options:{'as-of':{type:'string'},symbol:{type:'string',default:'XAGUSD'},
  'lead-minutes':{type:'string',default:'60'},secondary:{type:'boolean',default:false}}});
const clock=values['as-of']===undefined ? new Date() : new Date(values['as-of']);
if (!Number.isFinite(clock.getTime()) || (values['as-of'] && !/(?:Z|[+-]\d\d:\d\d)$/.test(values['as-of'])) ||
    !['60','120'].includes(values['lead-minutes']) || !/^[A-Z][A-Z0-9]{1,15}$/.test(values.symbol)) {
  throw Error('Use an offset-aware --as-of, a symbol and --lead-minutes 60 or 120.');
}

function et(date, zone, pattern) {
  const options={timeZone:zone,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'};
  const fields=Object.fromEntries(new Intl.DateTimeFormat('en-US',options).formatToParts(date).map(row=>[row.type,row.value]));
  if (pattern==='yyyy-MM-dd') return `${fields.year}-${fields.month}-${fields.day}`;
  if (pattern==='HH:mm') return `${fields.hour}:${fields.minute}`;
  const parts=Object.fromEntries(new Intl.DateTimeFormat('en-US',{...options,month:'short',day:'numeric',weekday:'short',
    timeZoneName:'short'}).formatToParts(date).map(row=>[row.type,row.value]));
  if (pattern==='EEE, MMM d, yyyy HH:mm z')
    return `${parts.weekday}, ${parts.month} ${parts.day}, ${parts.year} ${fields.hour}:${fields.minute} ${parts.timeZoneName}`;
  throw Error('Unexpected reviewed clock format.');
}

const context=vm.createContext({Utilities:{formatDate:et}});
for (const name of ['32_WeeklyExtremeWatchModel.gs','33_WeeklyExtremeWatchDispatcher.gs','34_WeeklyExtremeWatchPublication.gs']) {
  vm.runInContext(readFileSync(new URL(`../src/${name}`,import.meta.url),'utf8'),context,{filename:name});
}
const data=context.hxWeiPreviewFrom_(context.hxWeiWatchPublication_(),
  context.hxWeiConfig_({leadMinutes:Number(values['lead-minutes']),secondary:values.secondary}),clock.getTime(),values.symbol);
if (!data.dueAt || !data.text || data.sent!==false) {
  console.log(`No upcoming verified ${values.symbol} watch for this cutoff and policy; nothing sent.`);
} else {
  console.log(`Nominal target: ${data.dueAtEastern} (${data.dueAt})`);
  console.log(`Latest eligible dispatch boundary (exclusive): ${data.deliverUntil}\nNo-send preview\n`);
  console.log(data.text);
}
