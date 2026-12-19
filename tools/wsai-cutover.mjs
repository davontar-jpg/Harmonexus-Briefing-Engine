/** One-time release tooling only. This tool must never be scheduled. */
import fs from 'node:fs/promises';
import {execFileSync} from 'node:child_process';
import {sourceFiles,differences,gitSource} from './release-weekly-extreme-watch.mjs';
import {client,hash,recordBinding} from './wsai-owner.mjs';
const base='3fd186183b1fe269fe864cde7f6a8b220d2fb117';
const dir='.secrets/wsai-004', backup=dir+'/pre-sync.json';
const equal=(x,y)=>Object.values(differences(x,y)).every(a=>!a.length);
async function run(){
  const [mode,sha,confirm]=process.argv.slice(2);
  if(!['inspect','sync','verify','rollback'].includes(mode)||(['sync','rollback'].includes(mode)&&confirm!=='--confirm')) throw Error('mode');
  const id=process.env.HARMONEXUS_SCRIPT_ID,workbook=process.env.HARMONEXUS_WORKBOOK_ID;
  if(hash(id+'|'+workbook)!=='6f90b393f06fd6cb0612b3cb9bf6f4b2d968b725523c7024130ee421f1e29101')throw Error('binding');
  const old=gitSource(base),candidate=gitSource(sha),diff=differences(old,candidate);
  if(diff.removed.length||diff.changed.join()!=='26_ExecutiveBriefing,33_WeeklyExtremeWatchDispatcher'||
    diff.added.join()!=='36_StructuralPublication,37_StructuralIntelligence,38_StructuralContinuity,39_StructuralWatchBridge,40_StructuralRenewal,41_StructuralObservation')throw Error('scope');
  const request=await client(),root='projects/'+id;
  if((await request(root)).parentId!==workbook)throw Error('binding');
  const get=async()=>sourceFiles((await request(root+'/content')).files);
  const before=await get();
  if(!equal(mode==='verify'||mode==='rollback'?candidate:old,before))throw Error('drift');
  if(mode==='inspect'||mode==='verify')return {mode,sha,parity:true,files:before.length};
  execFileSync('git',['check-ignore','--no-index',backup]);
  await fs.mkdir(dir,{recursive:true});
  if((await fs.realpath(dir)).toLowerCase()!==(await fs.realpath('.')) .toLowerCase()+ (process.platform==='win32'?'\\.secrets\\wsai-004':'/.secrets/wsai-004'))throw Error('backup');
  const digest=x=>hash(JSON.stringify([...x].sort((a,b)=>a.name.localeCompare(b.name))));
  if(mode==='sync'){
    try {await fs.writeFile(backup,JSON.stringify({files:before,digest:digest(before)}),{flag:'wx',mode:0o600});}
    catch(e){if(e.code!=='EEXIST')throw e;}
    await recordBinding(request,id,workbook);
  }
  const record=JSON.parse(await fs.readFile(backup,'utf8'));
  if(record.digest!==digest(record.files)||!equal(old,record.files)||(mode==='sync'&&record.digest!==digest(before)))throw Error('backup');
  const out=mode==='rollback'?record.files:candidate.map(f=>diff.changed.includes(f.name)||diff.added.includes(f.name)?f:before.find(b=>b.name===f.name));
  if(digest(await get())!==digest(before))throw Error('drift');
  await request(root+'/content','PUT',{files:out});
  const final=await get();
  if(!equal(out,final))throw Error('post_write_drift');
  return {mode,sha,files:final.length,parity:true,backup:record.digest,sent:false};
}
run().then(x=>console.log(JSON.stringify(x))).catch(e=>{console.error('Cutover stopped: '+(/^(mode|binding|scope|drift|backup|post_write_drift|http_\d+|oauth|deployment)$/.test(e.message)?e.message:'unverified'));process.exitCode=1;});
