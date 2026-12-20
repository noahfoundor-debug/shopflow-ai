import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {join} from 'node:path';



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
  const res=await ctx.js(`fetch('/api/industry-catalog',{headers:{'X-Dev-User':'employee','X-Dev-Tenant':'local'}})
    .then(async r=>({status:r.status,data:r.ok?await r.json():null}))`);
  assert.equal(res.status,200);
  assert.deepEqual(res.data,{catalog,identity,catalogVersion:identity.version});
  console.log('Live groups/tags',Object.keys(identity.groups).length,Object.keys(identity.tags).length);
  return (await import('./industry_ui.mjs')).probe(ctx,cases,identity,copy);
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
