import assert from 'node:assert/strict';
import {existsSync,readFileSync} from 'node:fs';
import {join} from 'node:path';
import {execFileSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';

const read = path => JSON.parse(readFileSync(path,'utf8'));
function copy(c,text){
  assert.equal(typeof text,'string');
  assert(text.trim());
  if(c.tag!=='火锅') assert.doesNotMatch(text,/火锅|锅底|涮肉|毛肚|肥牛|麻辣锅|hot[ -]?pot/i);
}
function candidates(c,rows){
  assert(rows.length);
  for(const r of rows){
    copy(c,r.text);
    assert(r.templateVersion && r.approved===true && r.authorized===true && r.renderable===true);
    assert(r.applicableTagIds.includes(c.selection.tagId) ||
      (r.mode==='generic' && !r.applicableTagIds.length));
    assert(r.slots.length && r.durationMs>0);
  }
  return rows.find(r=>r.mode==='generic') ?? rows[0];
}
function switched(before,after,next){
  assert(before.length && after.confirmation===null && after.oldConfirmationRejected===true);
  assert.equal(after.tagId,next.selection.tagId);
  for(const hash of before) assert(after.assetHashes.includes(hash));
}
function manifest(m,attempt){
  assert(attempt && m.attempt===attempt && m.deliveryId);
  assert.match(m.outputHash,/^[a-f0-9]{64}$/);
}
export async function run(ctx){
  const {cases,identity,catalog}=read(join(ctx.tmp,'cases.json'));
  const versions=new Set(), passed=new Set();
  let stage='catalog', current='all', coverage='pending', measured=false;
  try {
    const res=await ctx.js(`fetch('/api/industry-catalog',{headers:{'X-Dev-User':'employee','X-Dev-Tenant':'local'}})
      .then(async r=>({status:r.status,data:r.ok?await r.json():null}))`);
    if(res.status===404 || res.status===405) return 2;
    assert.equal(res.status,200);
    assert.deepEqual(res.data,{catalog,identity,catalogVersion:identity.version});
    coverage=[Object.keys(identity.groups).length,Object.keys(identity.tags).length];
    stage='UI and local renderer adapter';
    const adapter=new URL('./industry_ui.mjs',import.meta.url);
    if(!existsSync(adapter)) return 2;
    const ui=await (await import(adapter)).open(ctx);
    for(const [i,c] of cases.entries()){
      current=c.case;
      stage='create';
      const shop=await ui.create(c.name,c.group,c.tag);
      assert.deepEqual(shop.selection,c.selection);
      assert.equal(shop.name,c.name);
      copy(c,shop.text);
      stage='authorization and recommendation';
      const rows=await ui.recommend();
      const choice=candidates(c,rows);
      for(const r of rows) versions.add(r.templateVersion);
      measured=true;
      stage='upload';
      const hashes=[];
      for(const slot of choice.slots){
        if(!slot.required) continue;
        const f=c.files[slot.id];
        assert(f,'unsupported fixture '+slot.id);
        const uploaded=await ui.upload(slot.id,f.name);
        assert.equal(uploaded.sha256,f.sha256);
        hashes.push(f.sha256);
      }
      stage='preview and confirmation';
      const preview=await ui.preview(choice.templateVersion);
      copy(c,preview.text);
      assert(preview.played && preview.confirmation && preview.templateVersion===choice.templateVersion);
      stage='render and review';
      const result=await ui.renderAndReview(preview.confirmation);
      assert.equal(result.review,'approved');
      copy(c,result.text);
      stage='download and decode';
      const files=await ui.download(result.attempt);
      const m=read(files.manifest);
      manifest(m,result.attempt);
      execFileSync(ctx.python,['-B','-c',
        'import sys,pathlib; from result_flow import movie; p=pathlib.Path(sys.argv[1]); movie(p,p.read_bytes(),sys.argv[2],float(sys.argv[3]))',
        files.movie,m.outputHash,String(choice.durationMs/1000)],
        {cwd:fileURLToPath(new URL('.',import.meta.url)),stdio:'inherit'});
      stage='switch';
      const next=cases[(i+1)%cases.length];
      switched(hashes,await ui.switchIndustry(next.group,next.tag,preview.confirmation),next);
      passed.add(c.selection.tagId);
      console.log('PASS',current,choice.templateVersion);
    }
    stage='complete';
    return 0;
  } finally {
    console.log(JSON.stringify({coverage,usableTemplates:measured?versions.size:null,
      passed:passed.size,current,stage,samples:cases.map(c=>c.case)}));
  }
}
if(import.meta.main){
  const {cases}=read(join(process.argv[2],'cases.json'));
  for(const c of cases){
    const row={text:c.tag,templateVersion:'sample@1',approved:true,authorized:true,
      renderable:true,applicableTagIds:[],mode:'generic',slots:[{id:'interior'}],durationMs:15000};
    assert.equal(candidates(c,[row]),row);
    for(const bad of [{authorized:false},{approved:false},{renderable:false},
      {mode:'specific'},{applicableTagIds:['unknown']}]){
      assert.throws(()=>candidates(c,[row,{...row,...bad}]));
    }
    if(c.tag!=='火锅') assert.throws(()=>copy(c,'欢迎来涮肉'));
    const state={tagId:c.selection.tagId,confirmation:null,oldConfirmationRejected:true,assetHashes:['a']};
    switched(['a'],state,c);
    assert.throws(()=>switched(['b'],state,c));
    assert.throws(()=>switched(['a'],{...state,confirmation:'old'},c));
  }
  const m={attempt:'a',deliveryId:'d',outputHash:'a'.repeat(64)};
  manifest(m,'a');
  assert.throws(()=>manifest(m,'b'));
  assert.throws(()=>manifest({...m,outputHash:'bad'},'a'));
  console.log('PASS offline assertions only; live templates unknown, live industries 0');
}
