// Node 24, fresh headless Chrome owned by start.py. No interception or mock responses.
import {readFileSync, writeFileSync, existsSync} from 'node:fs';
import {join} from 'node:path';
import {setTimeout as sleep} from 'node:timers/promises';
import assert from 'node:assert/strict';

const [url, tmp, output, mode] = process.argv.slice(2);
const python = process.argv[6];
const batchRequests = [];
const origin = new URL(url).origin;
const playedHeaders=[];
const active = join(tmp,'profile','DevToolsActivePort');
for(let i=0; i<100 && !existsSync(active); i++) await sleep(100);
const port = Number(readFileSync(active,'utf8').split('\n')[0]);
assert(port!==8765);
const tabs = await (await fetch('http://127.0.0.1:'+port+'/json/list')).json();
const ws = new WebSocket(tabs.find(t=>t.type==='page').webSocketDebuggerUrl);
await new Promise(resolve=>ws.onopen=resolve);
let seq=0;
const pending=new Map(), events=[];
const intake=mode==='intake' ? (await import('./intake_evidence.mjs')).collector(origin,send) : null;
ws.onmessage=({data})=>{
  const {id,result,error,method,params}=JSON.parse(data);
  if(intake && (method?.startsWith('Network.') || method==='Fetch.requestPaused')) intake.observe(method,params);
  if(method==='Network.requestWillBeSent' && process.argv[6]==='full' &&
     params.documentURL.includes('attempt=') && params.type==='Fetch'){
    const headers=new Headers(params.request.headers);
    assert(!headers.has('x-shop-token') && !headers.has('authorization'));
    assert.equal(headers.get('x-dev-user'),'inspector');
  }
  if(method==='Page.javascriptDialogOpening' && process.argv[6]==='full'){
    assert(params.message.includes('撤销已上传素材'));
    void send('Page.handleJavaScriptDialog',{accept:true});
  }
  if(python && method==='Network.requestWillBeSent' && params.request.url.startsWith(origin+'/v1/') &&
      (/\/(batch|retry|cancel)$/.test(params.request.url) || (mode==='portrait' && params.request.url.endsWith('/v1/confirm')))){
    batchRequests.push({request:params.request, requestId:params.requestId});
  }
  if(method==='Network.requestWillBeSent' && params.request.url===origin+'/v1/playback'){
    playedHeaders.push(Object.entries(params.request.headers).find(([k])=>k.toLowerCase()==='x-played-ranges')?.[1]);
  }
  if(id) {
    const {resolve,reject}=pending.get(id);
    pending.delete(id);
    error ? reject(Error(error.message)) : resolve(result);
  }
  if(method==='Network.responseReceived' && params.response.url.startsWith(origin+'/')){
    assert(!Object.keys(params.response.headers).some(k=>k.toLowerCase()==='x-shopflow-mock'));
    const {status,url:address}=params.response;
    const path=new URL(address).pathname;
    if(mode==='intake' || !path.startsWith('/web/') || /\.(js|css)$/.test(path)) {
      events.push([path,status,params.response.mimeType]);
      const safe=path.replace(/\/(shops|attempts|confirmations|photos|preview)\/[^/]+/g,'/$1/…');
      if(mode!=='intake') console.log(path.includes('/media/')?'media':safe,status,params.response.mimeType);
    }
  }
};
function send(method,params={}){
  return new Promise((resolve,reject)=>{
    pending.set(++seq,{resolve,reject});
    ws.send(JSON.stringify({id:seq,method,params}));
  });
}
async function js(expression){
  const r=await send('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});
  if(r.exceptionDetails) throw Error(r.exceptionDetails.exception.description);
  return r.result.value;
}
async function wait(expr){
  for(let i=0;i<60;i++){
    if(await js(expr)) return;
    await sleep(120);
  }
  throw Error('Timeout '+expr);
}
async function shot(name,selector){
  await js(`document.querySelector('${selector}').scrollIntoView({block:'center',behavior:'instant'})`);
  await sleep(550);
  assert(await js('!settingsPanel.open'));
  await js("document.querySelector('#shopBadge').style.visibility='hidden'");
  const {data}=await send('Page.captureScreenshot');
  await js("document.querySelector('#shopBadge').style.removeProperty('visibility')");
  writeFileSync(join(output,name+'.png'),Buffer.from(data,'base64'));
}
async function file(selector,name){
  const {root}=await send('DOM.getDocument');
  const {nodeId}=await send('DOM.querySelector',{nodeId:root.nodeId,selector});
  await send('DOM.setFileInputFiles',{nodeId,files:[join(tmp,name+'.png')]});
}
await send('Network.enable');
await send('Emulation.setDeviceMetricsOverride',{width:1440,height:1050,deviceScaleFactor:1,mobile:false});
await send('Page.navigate',{url});
if(mode==='intake'){
  try {
    await wait('document.readyState==="complete" && location.href==='+JSON.stringify(url));
    const driver=['bare','title'].includes(process.argv[7]) ? './intake_visual.mjs' : './intake_browser.mjs';
    process.exitCode=await (await import(driver)).run({js,wait,tmp,send,events,output,intake,python});
  } finally {
    ws.close();
  }
  process.exit(process.exitCode);
}
if(mode==='industry'){
  try {
    await wait('document.readyState==="complete" && location.href==='+JSON.stringify(url));
    process.exitCode=await (await import('./industry.mjs')).run({js,wait,file,tmp,send,url,events,python,batchRequests});
  } finally {
    ws.close();
  }
  process.exit(process.exitCode);
}
await wait('document.readyState==="complete" && document.querySelector("#photoCategory")!==null');
assert(await js('fetch("/health").then(r=>r.json()).then(h=>h.service==="shopflow-api" && h.status==="ok")'));
const expected=['styles.css',...['app','api','contract','mock','playback','placeholder','sha256','slots','store'].map(n=>'src/'+n+'.js')];
const failed=expected.filter(name=>!events.some(([p,s,m])=>p==='/web/'+name && s===200 &&
  (name.endsWith('.css')?m==='text/css':/^(text|application)\/javascript$/.test(m))));
if(failed.length){
  console.error('FAIL missing or invalid static dependencies',failed,'PENDING browser workflow');
  await shot('00-static-blocked','#shopSection');
  await send('Browser.close');
  process.exit(2);
}
await wait('photoCategory.options.length>0');
assert(await js('settingDevUser.value==="employee" && settingTenant.value==="local" && !settingToken.value'));
if(mode==='portrait'){
  const full=process.argv[6]==='full';
  const ctx={send,js,wait,shot,events,tmp,file,url,playedHeaders};
  if(full) await (await import('./full.mjs')).upload(ctx);
  const {portrait}=await import('./portrait.mjs');
  const batch=await portrait({shopId:process.argv[6],send,js,wait,shot,events,batchRequests});
  writeFileSync(join(tmp,'submitted.json'),JSON.stringify(batch));
  if(full && process.argv[7]==='demo'){
    for(let n=0;n<600 && !existsSync(join(tmp,'rendered'));n++) await sleep(200);
    assert(existsSync(join(tmp,'rendered')));
    await send('Page.reload',{ignoreCache:true});
    await sleep(2200);
    await wait('lines.children.length===2 && !refreshBatch.disabled');
    assert.equal(await js('batchId.value'),batch.batch);
    assert(await js('!shopSummary.hidden && photoList.innerText.includes("interior.png")'));
    for(let i=0;i<2;i++){
      await js(`lines.children[${i}].querySelector("button:last-child").click()`);
      await wait('document.querySelector("section.panel.f5 strong")?.textContent.includes("人工审核 待审核")');
    }
    console.log('PASS demo restored both pending reviews');
  } else if(full) await (await import('./full.mjs')).finish(ctx,batch);
  await send('Browser.close');
  ws.close();
  process.exit(0);
}
await js('shopName.value="合成验收火锅店";shopSubmit.click()');
await wait('!shopSubmit.disabled');
await wait('!shopSummary.hidden && shopSummary.innerText.includes("合成验收")');
assert(events.some(([p,s])=>p==='/api/shops' && s===201));
const id=await js('shopSummary.querySelector("code").textContent');
await send('Page.reload',{ignoreCache:true});
await sleep(700);
await wait('document.querySelector("#shopSummary code")?.textContent==='+JSON.stringify(id));
assert(events.some(([p,s])=>p==='/api/shops/'+id && s===200));
await shot('01-reload','#shopSection');
for(const [name,category] of [['sign','signature'],['dish','dish'],['store','storefront']]){
  await js(`photoCategory.value='${category}'; if(!rightsConfirm.checked) rightsConfirm.click()`);
  await file('#photoFile',name);
  await wait('!uploadSubmit.disabled');
  await js('uploadSubmit.click()');
  await wait(`photoList.innerText.includes('${name}.png')`);
  await sleep(500);
}
await wait('templateGrid.querySelectorAll("[data-template-key]").length===4');
await shot('02-photos','#photoList');
await shot('03-recommend','#templateGrid');
assert(await js('templateGrid.innerText.includes("缺")'));
const classic='[data-template-key="hotpot-classic@1"]';
const promo='[data-template-key="hotpot-promo@1"]';
async function choose(selector){
  await js(`document.querySelector('${selector} button[data-action=select]').click()`);
  await wait(`document.querySelector('${selector}').classList.contains("is-selected")`);
}
await choose(classic);
await wait('document.querySelector("input[data-slot=dish]")!==null');
await shot('04-studio','#studioSection');
assert(await js('confirmButton.disabled && document.querySelector("#slot-card-pot.is-missing")!==null'));
await js('if(!rightsConfirm.checked)rightsConfirm.click()');
await file('input[data-slot=pot]','pot');
await wait('photoList.innerText.includes("pot.png") && !document.querySelector("#slot-card-pot.is-missing") && missingSummary.innerText.includes("满足")');
if(mode==='photo') assert(await js('confirmButton.disabled && /暂无视频|未提供|无视频/.test(missingSummary.innerText)'));
await js('if(!rightsConfirm.checked)rightsConfirm.click()');
await file('input[data-slot=dish]','extra');
await wait('photoList.innerText.includes("extra.png")');
await sleep(850);
const select='document.querySelector("select[data-slot=dish]")';
await shot('04b-add','#studioSection');
if(!await js(select+'.innerText.includes("dish.png")')){
  console.log('Missing replacement candidate, stale binding:',await js(select+'.innerText.includes("已失效")'));
  await send('Browser.close');
  process.exit(2);
}
assert(await js(select+'.selectedOptions[0].text.includes("extra.png")'));
await js(`{const s=${select};s.value=[...s.options].find(o=>o.text.includes('dish.png')).value;s.dispatchEvent(new Event('change',{bubbles:true}))}`);
await sleep(650);
await shot('05-replace','#studioSection');
assert(await js(select+'.selectedOptions[0].text.includes("dish.png")'));
assert(await js('confirmButton.disabled'));
const base='/api/shops/'+id;
assert.equal(events.filter(([p,s])=>p===base+'/photos' && s===201).length,5);
const before=events.length;
await send('Page.reload',{ignoreCache:true});
await sleep(800);
await wait('document.querySelectorAll("#photoList .photo-item").length===5 && templateGrid.querySelectorAll("[data-template-key]").length===4');
for(const path of [base,base+'/photos',base+'/recommend']){
  assert(events.slice(before).some(([p,s])=>p===path && s===200),path);
}
await choose(classic);
await wait(select+'.selectedOptions[0].text.includes("dish.png")');
if(mode==='video'){
  await wait('!originalVideo.hidden && originalVideo.readyState>=1 && originalVideo.duration===15');
  await js('originalVideo.muted=true;originalVideo.play()');
  await wait('originalVideo.currentTime>0.5');
  await js('originalVideo.currentTime=14');
  await wait('originalVideo.ended');
  await sleep(500);
  assert.equal(playedHeaders.length,0,'seek to end requested playback');
  assert(await js('confirmButton.disabled'));
  await shot('06-seek-blocked','#studioSection');
  await js('originalVideo.currentTime=0;originalVideo.play()');
  await sleep(14500);
  await wait('originalVideo.ended && !confirmButton.disabled');
  const ranges=await js('Array.from({length:originalVideo.played.length},(_,i)=>[Math.round(originalVideo.played.start(i)*1000),Math.round(originalVideo.played.end(i)*1000)])');
  assert.equal(playedHeaders.length,1);
  assert.deepEqual(JSON.parse(playedHeaders[0]),ranges);
  assert(ranges.length===1 && ranges[0][0]<=100 && ranges[0][1]>=14900);
  await js('confirmButton.click()');
  await sleep(700);
  assert(events.some(([p,s])=>p==='/v1/confirm' && s===200));
  await shot('07-confirmed','#confirmResult');
}else{
  assert(await js('confirmButton.disabled && missingSummary.innerText.includes("暂无视频")'));
  assert(!events.some(([p])=>['/v1/playback','/v1/confirm'].includes(p)));
}
console.log('PASS workbench',mode,'uploads, repair, replace, reload and confirmation gate');
await choose(promo);
await wait('document.querySelector("#slot-card-menu")!==null');
assert(await js(`document.querySelector('${classic}.is-selected')!==null && document.querySelector('${promo}.is-selected')!==null`),
       'FAIL second template replaced the first, simultaneous selection not demonstrated');
await shot('08-two-items','#templateGrid');
async function replayAndConfirm(duration, count){
  await wait(`originalVideo.readyState>=1 && originalVideo.duration===${duration} && confirmButton.disabled`);
  await js('originalVideo.muted=true;originalVideo.currentTime=0;originalVideo.play()');
  await sleep(duration*1000-500);
  await wait('originalVideo.ended && !confirmButton.disabled');
  assert.equal(playedHeaders.length,count);
  await js('confirmButton.click()');
  await wait('!confirmResult.hidden && confirmButton.disabled');
  assert.equal(events.filter(([p,s])=>p==='/v1/confirm' && s===200).length,count);
}
if(mode==='video'){
  await js('if(!rightsConfirm.checked)rightsConfirm.click()');
  await file('input[data-slot=menu]','menu');
  await wait('photoList.innerText.includes("menu.png") && missingSummary.innerText.includes("满足")');
  await sleep(800);
  await replayAndConfirm(12,2);
}
await choose(classic);
await wait('studioSubtitle.innerText.includes("hotpot-classic")');
assert(await js(select+'.selectedOptions[0].text.includes("dish.png")'));
if(mode==='video'){
  assert(await js('!confirmResult.hidden'));
  const revision = await js('previewMeta.innerText');
  await js(`{const s=${select};s.value=[...s.options].find(o=>o.text.includes('extra.png')).value;s.dispatchEvent(new Event('change',{bubbles:true}))}`);
  await wait('confirmResult.hidden && confirmButton.disabled && previewMeta.innerText!=='+JSON.stringify(revision));
  await sleep(600);
  await replayAndConfirm(15,3);
  await choose(promo);
  await wait('studioSubtitle.innerText.includes("hotpot-promo") && !confirmResult.hidden');
  assert(await js(select+'.selectedOptions[0].text.includes("dish.png")'));
  await shot('09-independent-confirmations','#templateGrid');
  await send('Page.reload',{ignoreCache:true});
  await sleep(700);
  await wait('document.querySelectorAll(".template-card.is-selected").length===2 && !confirmResult.hidden && studioSubtitle.innerText.includes("hotpot-promo")');
  await sleep(500);
}
if(python){
  const {exercise} = await import('./batch_browser.mjs');
  await exercise({python,tmp,id,origin,js,wait,send,shot,batchRequests,events});
}
await js(`document.querySelector('${promo} button[data-action=remove]').click()`);
await wait('studioSubtitle.innerText.includes("hotpot-classic") && document.querySelectorAll(".template-card.is-selected").length===1');
if(mode==='video') assert(await js('!confirmResult.hidden && '+select+'.selectedOptions[0].text.includes("extra.png")'));
console.log('PASS independent templates, switching and removal',mode);
ws.close();
