/** Owner data boundary. No source update, scheduler edit, arbitrary remote function or Telegram call. */
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import {fileURLToPath} from 'node:url';
import {createHash} from 'node:crypto';
import {execFileSync} from 'node:child_process';
import {gunzipSync} from 'node:zlib';
const dir=path.dirname(fileURLToPath(import.meta.url));
const config=path.resolve(dir,'../.secrets/wsai-004/binding.json');
export const hash=raw=>createHash('sha256').update(raw).digest('hex');

export async function client(){
  const profile=JSON.parse(await fs.readFile(path.join(os.homedir(),'.clasprc.json'),'utf8'));
  const auth=profile.tokens?.default||profile;
  const result=await fetch('https://oauth2.googleapis.com/token',{method:'POST',signal:AbortSignal.timeout(20000),
    body:new URLSearchParams({client_id:auth.client_id,client_secret:auth.client_secret,refresh_token:auth.refresh_token,
      grant_type:'refresh_token'})});
  const token=await result.json();
  if(!result.ok||!token.access_token) throw Error('oauth');
  return async(route,method='GET',body)=>{
    const r=await fetch('https://script.googleapis.com/v1/'+route,{method,signal:AbortSignal.timeout(100000),
      headers:{authorization:'Bearer '+token.access_token,'content-type':'application/json'},
      body:body?JSON.stringify(body):undefined});
    if(!r.ok) throw Error('http_'+r.status);
    return r.json();
  };
}

export async function recordBinding(request,id,workbook){
  const inventory=await request('projects/'+id+'/deployments?pageSize=50');
  const found=inventory.deployments.filter(d=>d.entryPoints?.some(e=>e.entryPointType==='EXECUTION_API'));
  if(inventory.nextPageToken||found.length!==1||found[0].deploymentConfig.versionNumber!=null) throw Error('deployment');
  const binding=JSON.stringify({exec:found[0].deploymentId,workbook});
  try {await fs.writeFile(config,binding,{flag:'wx',mode:0o600});}
  catch(e){if(e.code!=='EEXIST'||await fs.readFile(config,'utf8')!==binding) throw Error('binding');}
}

async function run(mode){
  const names={retire:'disableWeeklyExtremeWatch',preview:'ownerStructuralOutlook',outlook:'ownerStructuralOutlook',promote:'promoteStructuralEdition',inspect:'inspectStructuralRelease',start:'startStructuralContinuity',probe:'probeStructuralProvider',hour:'stageStructuralContext'};
  if(!Object.hasOwn(names,mode)) throw Error('mode');
  const {exec,workbook}=JSON.parse(await fs.readFile(config,'utf8'));
  if(![exec,workbook].every(s=>/^[\w-]{20,200}$/.test(s))) throw Error('binding');
  let parameters=[];
  if(mode==='outlook'){
    if(!/^[a-f0-9]{64}$/.test(process.argv[3])||process.argv[4]!=='--confirm')throw Error('mode');
    parameters=[process.argv[3]];
  }
  if(mode==='hour'){
    const program=path.resolve(dir,'../../cio-web/tools/observed_silver.py');
    if(hash((await fs.readFile(program,'utf8')).replace(/\r\n/g,'\n'))!=='682e4a80bdb37a68f1ce1b81bc366e1a082503841ad3715c63a759c46aa90649') throw Error('packet');
    const env={SystemRoot:process.env.SystemRoot,TEMP:process.env.TEMP,TMP:process.env.TMP,
      PYTHONPATH:path.resolve(dir,'../../../Harmonexus-Briefing-Engine/.deps')};
    const v=JSON.parse(execFileSync(process.argv[3],['-B',program,'--closed'],{env,windowsHide:true,
      timeout:90000,encoding:'utf8',stdio:['ignore','pipe','pipe']}));
    if(v.state==='outside_session')return console.log(JSON.stringify({state:v.state,sent:false}));
    if(v.state!=='closed'||!v.source||!v.end||!v.hours)throw Error('packet');
    const {state,source,end,hours,long,medium,near}=v;
    parameters=[{state,source,end,hours,long,medium,near}];
  }
  if(mode==='promote'){
    const file=path.resolve(dir,'../../wei-001/.secrets/wsai-004/ready.json');
    const {revision,blob}=JSON.parse(await fs.readFile(file,'utf8'));
    if(blob.length>46000||hash(gunzipSync(Buffer.from(blob,'base64'),{maxOutputLength:400000}))!==revision) throw Error('packet');
    parameters=[workbook,revision,blob];
  }
  const request=await client();
  const response=await request('scripts/'+exec+':run','POST',{function:names[mode],parameters,devMode:true});
  const result=response.response?.result;
  if(response.error||response.done!==true||(result?.sent!==false && !(mode==='outlook' && result?.sent===true && result.state==='accepted' && Number.isInteger(result.messageId)))) {
    const detail=response.error?.details?.[0];
    const stack=detail?.scriptStackTraceElements?.filter(x=>/^\w+$/.test(x.function)).map(x=>[x.function,x.lineNumber]);
    console.error(JSON.stringify({status:'execution_failed',stack}));
    throw Error('execution');
  }
  if(mode==='promote' && (result.revision!==parameters[1]||result.verified!==true)) throw Error('parity');
  console.log(JSON.stringify(result));
}
if(process.argv[1]&&path.resolve(process.argv[1])===fileURLToPath(import.meta.url))
  run(process.argv[2]).catch(e=>{console.error('WSAI data-only operation failed: '+(/^(oauth|execution|http_\d+|packet|binding|mode|parity)$/.test(e.message)?e.message:'unverified'));process.exitCode=1;});
