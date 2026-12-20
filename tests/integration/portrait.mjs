import assert from 'node:assert/strict';
import {setTimeout as sleep} from 'node:timers/promises';

export async function portrait({shopId,send,js,wait,shot,events,batchRequests}){
  const session=JSON.stringify({shopId,tenant:'local',owner:'employee'});
  if(shopId!=="full") await js(`localStorage.setItem('shopflow.fe02.shopSession',${JSON.stringify(session)})`);
  await send('Page.reload',{ignoreCache:true});
  await sleep(800);
  await wait('document.querySelectorAll("#templateGrid [data-template-key]").length===4');
  for(const unsupported of ['promo','person']){
    assert(await js(`document.querySelector('[data-template-key="hotpot-${unsupported}@1"]').innerText.includes("不可入批")`));
  }
  for(const [name,duration,slots] of [['classic',15,['pot','dish','storefront']],
                                     ['signature',20,['storefront','interior','pot','dish']]]){
    const selector=`[data-template-key="hotpot-${name}@1"] button[data-action=select]`;
    await js(`document.querySelector('${selector}').click()`);
    await wait(`originalVideo.readyState>=1 && originalVideo.duration===${duration}`);
    for(const slot of slots){
      await js(`{const input=document.querySelector('[data-crop-slot="${slot}"]');
        input.value='0.1,0.1,0.8,0.8';input.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}))}`);
      await sleep(850);
    }
    await wait(`originalVideo.readyState>=1 && originalVideo.duration===${duration}`);
    await js('originalVideo.muted=true;originalVideo.currentTime=0;originalVideo.play()');
    await sleep(duration*1000);
    await wait('originalVideo.ended && !confirmButton.disabled');
    await js('confirmButton.click()');
    await wait('!confirmResult.hidden && confirmButton.disabled');
    const confirmation=JSON.parse(batchRequests.filter(r=>r.request.url.endsWith('/v1/confirm')).at(-1).request.postData);
    assert.deepEqual(confirmation.bindings.map(b=>b.slot).sort(),[...slots].sort());
    assert(confirmation.bindings.every(b=>b.crop==='0.1,0.1,0.8,0.8'));
    console.log('Verified confirmed crop and slots',name,slots);
    await shot(name,'#templateGrid');
  }
  assert.equal(events.filter(([p,s])=>p==='/v1/confirm' && s===200).length,2);
  await wait('!submitBatch.disabled && candidates.innerText.includes("可提交 2 条")');
  const start=events.length;
  await js('submitBatch.click();submitBatch.click()');
  await wait('!refreshBatch.disabled && (batchMessage.textContent || lines.children.length===2)');
  await js('for(const el of [confirmResult,candidates,counts,lines,batchId]) el.style.visibility="hidden"');
  await shot('submission','#center');
  const requests=batchRequests.filter(r=>r.request.url.endsWith('/v1/batch'));
  assert.equal(requests.length,1);
  assert.equal(events.slice(start).filter(([p,s])=>p.includes('/confirmations/') && s===200).length,2);
  assert.equal(JSON.parse(requests[0].request.postData).items.length,2);
  const status=events.find(([p])=>p==='/v1/batch')[1];
  if(status!==200){
    const response=await send('Network.getResponseBody',{requestId:requests[0].requestId});
    assert.equal(status,409);
    assert.equal(JSON.parse(response.body).code,'STALE_CONFIRMATION');
    console.error('BLOCKED workbench batch',status,JSON.parse(response.body).code);
    assert.equal(await js('lines.children.length'),0);
    process.exit(2);
  }
  assert.equal(await js('lines.children.length'),2);
  const result=await send('Network.getResponseBody',{requestId:requests[0].requestId});
  console.log('PASS workbench submitted both portraits');
  return JSON.parse(result.body);
}
