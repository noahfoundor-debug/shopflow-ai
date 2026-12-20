// Node 24, fresh headless Chrome owned by start.py. No interception or mock responses.
import {readFileSync, writeFileSync, existsSync} from 'node:fs';
import {join} from 'node:path';
import {setTimeout as sleep} from 'node:timers/promises';
import assert from 'node:assert/strict';

const [url, tmp, output] = process.argv.slice(2);
const active = join(tmp,'profile','DevToolsActivePort');
for(let i=0; i<100 && !existsSync(active); i++) await sleep(100);
const port = Number(readFileSync(active,'utf8').split('\n')[0]);
const tabs = await (await fetch('http://127.0.0.1:'+port+'/json/list')).json();
const ws = new WebSocket(tabs.find(t=>t.type==='page').webSocketDebuggerUrl);
await new Promise(resolve=>ws.onopen=resolve);
let seq=0;
const pending=new Map(), events=[];
ws.onmessage=({data})=>{
  const {id,result,error,method,params}=JSON.parse(data);
  if(id) {
    const {resolve,reject}=pending.get(id);
    pending.delete(id);
    error ? reject(Error(error.message)) : resolve(result);
  }
  if(method==='Network.responseReceived' && params.response.url.startsWith(new URL(url).origin+'/')){
    const {status,url:address}=params.response;
    const path=new URL(address).pathname;
    if(!path.startsWith('/web/') || /\.(js|css)$/.test(path)) {
      events.push([path,status,params.response.mimeType]);
      console.log(path.includes('/media/')?'media':path,status,params.response.mimeType);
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
  const {data}=await send('Page.captureScreenshot');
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
await wait('document.readyState==="complete" && document.querySelector("#photoCategory")!==null');
assert(await js('fetch("/health").then(r=>r.json()).then(h=>h.service==="shopflow-api" && h.status==="ok" && h.has_video===false)'));
const expected=['styles.css',...['app','api','contract','placeholder','sha256','slots','store'].map(n=>'src/'+n+'.js')];
const failed=expected.filter(name=>!events.some(([p,s,m])=>p==='/web/'+name && s===200 &&
  (name.endsWith('.css')?m==='text/css':/^(text|application)\/javascript$/.test(m))));
if(failed.length){
  console.error('FAIL missing or invalid static dependencies',failed,'PENDING browser workflow');
  await shot('00-static-blocked','#shopSection');
  await send('Browser.close');
  process.exit(2);
}
await wait('photoCategory.options.length>0');
await js('shopName.value="合成验收火锅店";shopSubmit.click()');
await wait('!shopSubmit.disabled');
if(events.some(([p,s])=>p==='/api/shops' && s===401)){
  await js('settingsPanel.open=true;settingTenant.value="local";settingToken.value="dev:tester";settingsForm.requestSubmit();settingsPanel.open=false;shopSubmit.click()');
}
await wait('!shopSummary.hidden && shopSummary.innerText.includes("合成验收")');
const id=await js('shopSummary.querySelector("code").textContent');
await send('Page.reload',{ignoreCache:true});
await sleep(700);
await wait('document.querySelector("#shopSummary code")?.textContent==='+JSON.stringify(id));
assert(events.some(([p,s])=>p==='/api/shops/'+id && s===200));
await shot('01-reload','#shopSection');
for(const [name,category] of [['sign','signboard'],['dish','dish'],['store','storefront']]){
  await js(`photoCategory.value='${category}'; if(!rightsConfirm.checked) rightsConfirm.click()`);
  await file('#photoFile',name);
  await wait('!uploadSubmit.disabled');
  await js('uploadSubmit.click()');
  await wait(`photoList.innerText.includes('${name}.png')`);
  await sleep(500);
}
await wait('templateGrid.querySelectorAll("button").length===4');
await shot('02-photos','#photoList');
await shot('03-recommend','#templateGrid');
assert(await js('templateGrid.innerText.includes("缺")'));
await js('templateGrid.querySelector("button").click()');
await wait('document.querySelector("input[data-slot=dish]")!==null');
await shot('04-studio','#studioSection');
assert(await js('confirmButton.disabled && /暂无视频|未提供|无视频/.test(videoState.innerText)'));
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
assert(events.filter(([p,s])=>(p==='/api/shops/'+id+'/photos'||p==='/v1/upload') && [200,201].includes(s)).length===4);
assert(events.some(([p,s])=>p==='/v1/recommend' && s===200));
console.log('PASS browser photo workflow only');
ws.close();

