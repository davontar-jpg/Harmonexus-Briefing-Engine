/** One checked acquisition → validation → publication action. Never retry a delivery. */
import {execFileSync} from 'node:child_process';
import {writeFileSync,renameSync,readFileSync} from 'node:fs';
import {resolve,dirname} from 'node:path';
import {fileURLToPath} from 'node:url';
import {createHash} from 'node:crypto';
const here=dirname(fileURLToPath(import.meta.url));
const research=resolve(here,'../../wei-001'), program=resolve(here,'../../cio-web/tools/renew_structural.py');
const status=resolve(research,'.secrets/wsai-004/health.json');
const mode=process.argv[2];
let stage='validation';
function record(state,details={}) {
  const at=new Date().toISOString(), entry={at,stage,state,...details};
  const history=resolve(dirname(status),'cycle-'+at.slice(0,10)+'.jsonl');
  writeFileSync(history,JSON.stringify(entry)+'\n',{mode:0o600,flag:'a'});
  writeFileSync(status+'.tmp',JSON.stringify(entry),{mode:0o600});
  renameSync(status+'.tmp',status);
  console.log(JSON.stringify({stage,state,...details}));
}
try {
  if(!['check','publish','renew'].includes(mode)||!process.argv[3]) throw Error();
  const approved={'renew_structural.py':'f1a0cc2a7ad808154f6eeceae31dda945e3874f8f9b26bcf4713a070cbecb7ca',
    'reviewed_silver.py':'e9a0097278103e9aec77a6fe2512bdd4ca7fe9883f8cfc2e38b3a7d7bfe54535',
    'silver_sessions.json':'a87977184a845aaec042120c4c9aaf7e5376a6cf6a283c573f9c89ec06e7453f'};
  for(const [file,sha] of Object.entries(approved))
    if(createHash('sha256').update(readFileSync(resolve(dirname(program),file),'utf8').replace(/\r\n/g,'\n')).digest('hex')!==sha) throw Error();
  const opts={cwd:research,encoding:'utf8',windowsHide:true,timeout:180000,stdio:['ignore','pipe','pipe']};
  const env={SystemRoot:process.env.SystemRoot,TEMP:process.env.TEMP,TMP:process.env.TMP,
    PYTHONPATH:resolve(research,'../../Harmonexus-Briefing-Engine/.deps')};
  if(mode==='renew'){
    stage='acquisition';
    record('started');
    execFileSync(process.argv[3],['-B',program,'--acquire'],{...opts,env,timeout:600000});
  }
  stage='research';
  const run=JSON.parse(execFileSync(process.argv[3],['-B',program],{...opts,env}));
  if(mode==='check') console.log(JSON.stringify({stage,through:run.through,revision:run.revision,review:run.reviewRequired}));
  else {
    stage='promotion';
    const out=JSON.parse(execFileSync(process.execPath,[resolve(here,'wsai-owner.mjs'),'promote'],opts));
    if(out.revision!==run.revision || !out.verified || out.sent!==false) throw Error();
    stage='heartbeat';
    const s=JSON.parse(execFileSync(process.execPath,[resolve(here,'wsai-owner.mjs'),'inspect'],opts));
    if(!s.registered || s.count!==1 || s.source!==run.revision || !s.policy.structural || s.policy.absolute!==false || s.legacyEnabled!==false || s.pending!==0) throw Error();
    record(run.reviewRequired.length?'published_calendar_hold':'published',
      {through:run.through,revision:run.revision,review:run.reviewRequired,expires:s.until});
  }
} catch (_) {
  if(mode==='publish'||mode==='renew') record('held');
  else console.error('Research preflight held: '+stage);
  process.exitCode=1;
}
