import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';

export async function exercise({python,tmp,id,origin,js,wait,send,shot,batchRequests,events}){
  const samples=[];
  function fixture(action){
    const p=spawnSync(python,['-B',fileURLToPath(new URL('./batch_driver.py',import.meta.url)),tmp,action,id],
      {input:JSON.stringify(samples),encoding:'utf8'});
    assert.equal(p.status,0,p.stderr);
  }
  const scope={tenant:'local',store:id};
  async function post(op,body,key,status=200,code,user='employee'){
    const res=await fetch(origin+'/v1/'+op,{method:'POST',headers:{'Content-Type':'application/json',
      'X-Dev-User':user,'X-Dev-Tenant':'local','Idempotency-Key':key},body:JSON.stringify(body)});
    assert(!res.headers.has('X-ShopFlow-Mock'));
    if([404,501].includes(res.status) && op==='batch'){
      console.error('PENDING batch endpoint'); process.exit(2);
    }
    const data=await res.json();
    assert.equal(res.status,status,op+' '+data.code);
    if(code) assert.equal(data.code,code);
    samples.push([op,status,data]);
    return data;
  }
  async function replay(op){
    const matches=batchRequests.filter(r=>r.request.url.endsWith('/'+op));
    assert.equal(matches.length,1,op+' request count');
    const [{request,requestId}]=matches;
    const key=Object.entries(request.headers).find(([k])=>k.toLowerCase()==='idempotency-key')[1];
    const body=JSON.parse(request.postData);
    const first=JSON.parse((await send('Network.getResponseBody',{requestId})).body);
    samples.push([op,200,first]);
    assert.deepEqual(await post(op,body,key),first);
    if(op==='batch') assert.deepEqual(first.lines.map(l=>l.reason),['NONE','NONE']);
    console.log('PASS single browser write and HTTP replay',op,first.lines?.map(l=>l.reason) ?? first.state);
    return {first,key,body};
  }
  if(!await js('!!document.querySelector("#submitBatch")')){
    console.error('PENDING batch UI'); process.exit(2);
  }
  await post('batch',{...scope,items:[]},'probe',422,'INVALID');
  fixture('active');
  if(await js('candidates.innerText.includes("不可入批")')){
    assert(await js('candidates.innerText.includes("可提交 1 条")'));
    await js('submitBatch.click();submitBatch.click()');
    await wait('!refreshBatch.disabled && batchMessage.textContent.length>0');
    const writes=batchRequests.filter(r=>r.request.url.endsWith('/v1/batch'));
    assert.equal(writes.length,1);
    const req=JSON.parse(writes[0].request.postData);
    assert.equal(req.items.length,1);
    assert.equal(await js('lines.children.length'),0);
    assert(events.some(([p,s])=>p==='/v1/batch' && s===422));
    console.log('PASS promo excluded; classic without a synthetic profile rejected. No queue success claimed.');
    return;
  }
  await wait('!submitBatch.disabled');
  await js('submitBatch.click();submitBatch.click()');
  await wait('lines.children.length===2 && !refreshBatch.disabled');
  const {first,key,body}=await replay('batch');
  assert.equal(new Set(body.items.map(i=>i.item)).size,2);
  assert.equal(new Set(first.lines.map(l=>l.lineId)).size,2);
  assert.equal(new Set(first.lines.map(l=>l.attempt)).size,2);
  assert.deepEqual(first.lines.map(l=>[l.item,l.revision]),body.items.map(i=>[i.item,i.revision]));
  await post('batch',{...body,items:[body.items[0],body.items[0]]},'duplicate',422,'INVALID');
  await post('batch',{...body,items:[{...body.items[0],revision:body.items[0].revision+1}]},
    'wrong-version',409,'STALE_CONFIRMATION');
  await post('batch',{...body,items:[...body.items].reverse()},key,409,'CONFLICT');
  const query={...scope,batch:first.batch};
  const read=async()=> (await post('status',query,'read')).lines;
  await post('status',query,'read',403,'DENIED','outsider');
  const initial=await read();
  assert(initial.every(l=>l.state==='queued' && l.reason==='NONE'));
  assert.deepEqual(initial.map(l=>l.attempt),first.lines.map(l=>l.attempt));
  await post('status',{...query,batch:'other'},'read',409,'CONFLICT');
  await send('Page.reload',{ignoreCache:true});
  await wait('batchId.value==='+JSON.stringify(first.batch)+' && lines.children.length===2 && !refreshBatch.disabled');
  await shot('10-restored','#lines');
  await js('lines.children[1].querySelector("button").click()');
  await wait('lines.innerText.includes("CANCELLED") && !refreshBatch.disabled');
  await replay('cancel');
  fixture('timeout');
  await js('refreshBatch.click()');
  await wait('lines.innerText.includes("TIMEOUT") && !refreshBatch.disabled');
  const failed=await read();
  assert.deepEqual(failed.map(l=>[l.state,l.reason]),[['failed','TIMEOUT'],['cancelled','CANCELLED']]);
  await post('cancel',{...scope,attempt:failed[0].attempt},'late',409,'CONFLICT');
  assert(await js('!lines.querySelector("a") && lines.children[1].querySelectorAll("button:enabled").length===0'));
  await shot('11-timeout','#lines');
  await js('lines.children[0].querySelectorAll("button")[1].click()');
  await wait('!refreshBatch.disabled && !lines.innerText.includes("TIMEOUT") && lines.children.length===2');
  const retry=await replay('retry');
  assert.equal(retry.first.parent,failed[0].attempt);
  assert.notEqual(retry.first.attempt,retry.first.parent);
  await post('retry',retry.body,'second-child',409,'CONFLICT');
  const current=await read();
  assert.equal(current[0].lineId,failed[0].lineId);
  assert.equal(current[0].attempt,retry.first.attempt);
  assert.equal(current[0].state,'queued');
  assert.equal(current[0].reason,'NONE');
  assert.deepEqual(current[1],failed[1]);
  assert.deepEqual(await post('batch',body,key),first);
  fixture('revoked');
  await post('batch',body,key,403,'REVOKED');
  assert.equal((await read()).length,2);
  assert(await js('!lines.querySelector("a")'));
  assert(!events.some(([p])=>p==='/v1/download'));
  console.log('PASS restore, latest status, cancellation, timeout, retry, rejection and no download');
  fixture('validate');
}
