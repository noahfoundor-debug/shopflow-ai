import assert from 'node:assert/strict';
import {existsSync,writeFileSync,readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {join} from 'node:path';
import {setTimeout as sleep} from 'node:timers/promises';

async function arrived(tmp,name){
  for(let i=0;i<600;i++){
    if(existsSync(join(tmp,name))) return;
    await sleep(200);
  }
  throw Error('Missing '+name);
}

export async function upload({js,wait,file,tmp,send,url,events}){
  await send('Page.enable');
  await send('Emulation.setFocusEmulationEnabled',{enabled:true});
  await send('Browser.grantPermissions',{origin:new URL(url).origin,permissions:['clipboardReadWrite','clipboardSanitizedWrite']});
  await send('Browser.setDownloadBehavior',{behavior:'allow',downloadPath:tmp});
  await js('shopName.value="合成验收火锅店";shopSubmit.click()');
  await wait('!shopSummary.hidden && shopSummary.innerText.includes("合成验收")');
  assert(events.some(([p,s])=>p==='/api/shops' && s===201));
  for(const slot of ['pot','dish','storefront','interior']){
    await js(`photoCategory.value='${slot}';if(!rightsConfirm.checked) rightsConfirm.click()`);
    await file('#photoFile','photos/'+slot);
    await wait('!uploadSubmit.disabled');
    await js('uploadSubmit.click()');
    await wait(`photoList.innerText.includes('${slot}.png')`);
    await sleep(500);
  }
  writeFileSync(join(tmp,'uploaded'),'');
  await arrived(tmp,'authorized');
}

export async function finish({js,wait,tmp,send,url,events,playedHeaders},batch){
  assert.equal(playedHeaders.length,2);
  assert.equal(batch.lines.length,2);
  assert(batch.lines.every(l=>l.state==='queued'));
  await arrived(tmp,'rendered');
  const {panel,click,btn,open}=await reviewBatch({js,wait,tmp,send,url,events},batch);
  const pot=createHash('sha256').update(readFileSync(join(tmp,'photos','pot.png'))).digest('hex');
  assert(await js(`(${panel}.querySelector("select").value="${pot}",${panel}.querySelector("select").value!=="")`));
  await click('撤销素材授权');
  await wait(panel+'.innerText.includes("授权已撤销")');
  assert(events.some(([p,s])=>p==='/v1/revoke' && s===200));
  for(let i=0;i<2;i++){
    await open(i);
    await wait(panel+'.innerText.includes("授权已撤销")');
    for(const label of ['下载 MP4','下载 JSON 清单']){
      await wait(btn(label)+'?.disabled===true');
    }
  }
  console.log('PASS revoke');
}

export async function reviewBatch({js,wait,tmp,send,url,events},batch){
  const panel='document.querySelector("section.panel.f5")';
  const btn=name=>`[...${panel}.querySelectorAll("button")].find(b=>b.textContent==="${name}")`;
  async function click(name){
    await wait(btn(name)+'?.disabled===false');
    await send('Runtime.evaluate',{expression:btn(name)+'.click()',userGesture:true});
    await sleep(350);
    console.log(name,await js(panel+'.querySelector("p")?.textContent'));
  }
  async function restore(){
    await send('Page.navigate',{url});
    await sleep(900);
    await wait('lines.children.length==='+batch.lines.length+' && !refreshBatch.disabled');
    await js('refreshBatch.click()');
    await wait('!refreshBatch.disabled && lines.children.length==='+batch.lines.length);
  }
  async function open(i){
    await js(`lines.children[${i}].querySelector("button:last-child").click()`);
    await wait(`${panel}.innerText.includes("${batch.lines[i].attempt}")`);
  }
  await send('Page.reload',{ignoreCache:true});
  await sleep(2400);
  await wait('lines.children.length==='+batch.lines.length+' && !refreshBatch.disabled');
  const links=[];
  for(let i=0;i<batch.lines.length;i++){
    await open(i);
    await click('复制审片链接');
    await wait(panel+'.innerText.includes("链接已复制")');
    const link=new URL(await js('navigator.clipboard.readText()'));
    assert.equal(link.origin,new URL(url).origin);
    assert.deepEqual([...link.searchParams.keys()].sort(),['attempt','store']);
    assert.equal(link.searchParams.get('attempt'),batch.lines[i].attempt);
    links.push(link.href);
  }
  const start=events.length;
  for(const link of links){
    await send('Page.navigate',{url:link});
    await sleep(800);
    await wait('!inspection.hidden && !!locationInput.value');
    await js('reviewUser.value="inspector";inspectionForm.requestSubmit()');
    await wait('document.querySelector("#inspection video")?.readyState>=1');
    await js('document.querySelector("#inspection video").muted=true;document.querySelector("#inspection video").play()');
    await sleep(20000);
    await wait('document.querySelector("#inspection video").ended');
    await js('document.querySelector("#inspection select").value="yes"');
    await click('提交审核');
    await wait(panel+'.innerText.includes("审核通过，请由店主")');
    assert(!await js('!!'+btn('正式交付')));
    console.log('PASS inspector playback and approval');
  }
  assert(!events.slice(start).some(([p])=>p==='/v1/status'));
  await restore();
  for(const [i,line] of batch.lines.entries()){
    await open(i);
    await click('正式交付');
    await wait(panel+'.innerText.includes("双审通过")');
    for(const [label,ext] of [['下载 MP4','mp4'],['下载 JSON 清单','json']]){
      await click(label);
      await arrived(tmp,line.attempt+'.'+ext);
    }
    console.log('PASS owner downloads',i);
  }
  return {panel,click,btn,open};
}
