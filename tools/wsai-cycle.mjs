/** Second action of the existing owner research task. Data only. Never retry a delivery. */
import {execFileSync} from 'node:child_process';
import {writeFileSync,renameSync,readFileSync} from 'node:fs';
import {resolve,dirname} from 'node:path';
import {fileURLToPath} from 'node:url';
import {createHash} from 'node:crypto';
const here=dirname(fileURLToPath(import.meta.url));
const research=resolve(here,'../../wei-001'), program=resolve(here,'../../wsai-004/tools/renew_structural.py');
const status=resolve(research,'.secrets/wsai-004/health.json');
const mode=process.argv[2];
let stage='validation';
function record(state,details={}) {
  writeFileSync(status+'.tmp',JSON.stringify({at:new Date().toISOString(),stage,state,...details}),{mode:0o600});
  renameSync(status+'.tmp',status);
  console.log(JSON.stringify({stage,state,...details}));
}
try {
  if(!['check','publish'].includes(mode)||!process.argv[3]) throw Error();
  const approved='234e323e405bad76af0e35d46b92311e9e5ef59685d5c9058fb647074347396a';
  if(createHash('sha256').update(readFileSync(program,'utf8').replace(/\r\n/g,'\n')).digest('hex')!==approved) throw Error();
  stage='research';
  const opts={cwd:research,encoding:'utf8',windowsHide:true,timeout:180000,stdio:['ignore','pipe','pipe']};
  const env={SystemRoot:process.env.SystemRoot,TEMP:process.env.TEMP,TMP:process.env.TMP,
    PYTHONPATH:resolve(research,'../../Harmonexus-Briefing-Engine/.deps')};
  const run=JSON.parse(execFileSync(process.argv[3],['-B',program],{...opts,env}));
  if(mode==='check') console.log(JSON.stringify({stage,through:run.through,revision:run.revision,review:run.reviewRequired}));
  else {
    stage='promotion';
    const out=JSON.parse(execFileSync(process.execPath,[resolve(here,'wsai-owner.mjs'),'promote'],opts));
    if(out.revision!==run.revision || !out.verified || out.sent!==false) throw Error();
    stage='heartbeat';
    const s=JSON.parse(execFileSync(process.execPath,[resolve(here,'wsai-owner.mjs'),'inspect'],opts));
    if(!s.registered || s.count!==1 || s.source!==run.revision || !s.policy.structural) throw Error();
    record(run.reviewRequired.length?'published_calendar_hold':'published',
      {through:run.through,revision:run.revision,review:run.reviewRequired,expires:s.until});
  }
} catch (_) {
  if(mode==='publish') record('held');
  else console.error('Research preflight held: '+stage);
  process.exitCode=1;
}
