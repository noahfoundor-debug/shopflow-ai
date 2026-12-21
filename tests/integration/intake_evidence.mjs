// Pure network prerequisites. These facts alone never certify UI acceptance.
import {isDeepStrictEqual as equal} from 'node:util';
import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';

const routes = [
  ['sources','GET',/^\/api\/video-sources$/], ['upload','POST',/^\/api\/video-uploads$/],
  ['match','POST',/^\/api\/videos\/match$/], ['intake','POST',/^\/api\/videos$/],
  ['correct','POST',/^\/api\/videos\/([^/]+)\/corrections$/],
  ['review','POST',/^\/api\/videos\/([^/]+)\/reviews$/],
  ['read','GET',/^\/api\/videos\/([^/]+)$/]
];
const digest = data => createHash('sha256').update(data).digest('hex');
const only = (obj, keys) => obj && Object.keys(obj).every(k=>keys.includes(k));
const nonempty = s => typeof s==='string' && !!s.trim();
const video = r => nonempty(r.videoId) && Number.isInteger(r.revision) &&
  Array.isArray(r.history) && r.history.length===r.revision-1 &&
  Array.isArray(r.labels?.industries) && r.labels.evidence?.length>0;

export function prerequisites(rows) {
  const facts = new Set(), records = new Map(), writes = new Map(), staged = new Map();
  const registry = new Map();
  for(const {route,status,body:b,result:r,target,scope,key,file,multipart} of rows){
    if(!r || typeof r!=='object') continue;
    if(route==='sources' && status===200 && Array.isArray(r.sources)) {
      if(registry.get(scope)?.some(s=>s.grantId==='manual') &&
         !r.sources.some(s=>s.grantId==='manual') && facts.has('read-denied'))
        facts.add('manual-source-removed');
      registry.set(scope,r.sources);
    }
    const sources=registry.get(scope) || [];
    const handle=JSON.stringify([scope,r.sourceRef]);
    if(route==='upload' && status===201 && multipart && file && file===r.sourceHash &&
       nonempty(r.sourceRef) && r.sourceEvidence?.length) staged.set(handle,file);
    // A legacy caller can create a real record while bypassing automatic labelling.
    // Track its revision chain separately from the automatic-intake prerequisites.
    if(route==='intake' && status===201 && video(r) && r.revision===1 && r.review==='pending'
       && b?.labels && equal(b.labels,r.labels) && b.intake==='authorized_fetch'
       && ['sourceHash','sourceRef','grantId','usage'].every(k=>nonempty(b[k]) && b[k]===r[k])){
      facts.add('provided-labels');
      records.set(r.videoId,r);
    }
    if(route==='intake' && status===201 && video(r) && r.revision===1 && r.review==='pending' &&
       only(b,['intake','usage','sourceRef','grantId','metadata','sourceHash','sourceEvidence']) &&
       (!('metadata' in b) || only(b.metadata,['title','description','subtitles']) &&
          Object.values(b.metadata).every(nonempty)) &&
       ['intake','usage','sourceRef','grantId'].every(k=>nonempty(b[k]) && r[k]===b[k]) &&
       /^[a-f0-9]{64}$/.test(r.sourceHash) && (!('sourceHash' in b) || b.sourceHash===r.sourceHash)){
      const grant=sources.find(s=>s && ['grantId','intake','usage'].every(k=>s[k]===b[k]) &&
        (b.intake==='manual_import' || s.sourceRef===b.sourceRef && s.sourceHash===r.sourceHash));
      if(!grant) continue;
      if(b.intake==='manual_import' && staged.get(handle)===r.sourceHash) facts.add('manual-file');
      else if(b.intake==='authorized_fetch') facts.add('authorized-fetch');
      else continue;
      if(!b.metadata && !r.labels.industries.length && r.labels.confidence===0) facts.add('unknown');
      records.set(r.videoId,r);
    }
    if(route==='read' && status===403 && r.error==='FORBIDDEN' && records.has(target))
      facts.add('read-denied');
    if(route==='match' && status===200 && nonempty(b?.shopId) && nonempty(b.channel) &&
       nonempty(b.objective) && Array.isArray(b.assetIds) && only(b,['shopId','channel','objective','assetIds']) &&
       r.status==='no_match' && equal(r.matches,[]) && Array.isArray(r.missingSlots)) facts.add('no-match');
    const id=JSON.stringify([scope,target,route,key]);
    if(status===200 && writes.has(id)){
      if(equal(writes.get(id),[b,r])) facts.add(route+'-replay');
      else facts.add('invalid-replay');
      continue;
    }
    if(!records.has(target) || status!==200 || !video(r) || r.videoId!==target) continue;
    const prev=records.get(target);
    if(route==='read' && equal(prev,r) && r.review==='approved' &&
       r.history.at(-1)?.action==='approved' && r.history.at(-2)?.action==='correct')
      facts.add('history-readback');
    if(!['correct','review'].includes(route) || !nonempty(b?.reason) || !key || !scope) continue;
    const event=r.history.at(-1);
    if(b.expectedRevision!==prev.revision || r.revision!==prev.revision+1 ||
       !equal(r.history.slice(0,-1),prev.history) || event?.revision!==r.revision ||
       !nonempty(event.actor) || !Number.isInteger(event.at) || event.reason!==b.reason ||
       !equal(event.before,prev.labels) || !equal(event.after,r.labels) ||
       r.tenant!==prev.tenant || r.sourceHash!==prev.sourceHash) continue;
    if(route==='correct' ? event.action!=='correct' || r.review!=='pending' || !equal(b.labels,r.labels)
      : prev.review!=='pending' || !prev.labels.industries.length || b.decision!=='approved' ||
        r.review!=='approved' || event.action!=='approved' || !equal(prev.labels,r.labels)) continue;
    records.set(target,r);
    writes.set(id,[b,r]);
    facts.add(route+'-revision');
  }
  if(facts.has('manual-file') && facts.has('authorized-fetch')) facts.add('omit-labels');
  const [hit,empty]=rows.filter(x=>x.route==='match');
  if(hit?.status===200 && hit.result?.status==='matched' && hit.result.matches?.length===1 &&
     hit.result.matches[0].templateVersion==='local-tour@1' && hit.result.matches[0].revision===3 &&
     records.get(hit.result.matches[0].videoId)?.review==='approved' &&
     records.get(hit.result.matches[0].videoId)?.usage==='production' &&
     new Set(hit.body?.assetIds).size===3 &&
     hit.scope && hit.scope===empty?.scope && equal(hit.body,empty.body) &&
     empty.status===200 && empty.result.status==='no_match' && equal(empty.result.matches,[]))
    facts.add('same-scope-hit-then-empty');
  const [first,retry]=rows.filter(x=>x.route==='review');
  if(first?.dropped && first.key && retry?.key && first.target===retry.target &&
     first.scope===retry.scope && equal(first.body,retry.body) && first.status===200 &&
     retry.status===409 && retry.result.error==='CONFLICT' && first.key!==retry.key)
    facts.add('retry-new-key-conflict');
  if(first?.dropped && first.status===200 && first.key && retry?.status===200 &&
     first.key===retry.key && first.scope===retry.scope && first.target===retry.target &&
     equal(first.body,retry.body) && equal(first.result,retry.result) && retry.result.revision===3)
    facts.add('dropped-recovered-r3');
  return [...facts].sort();
}

export function collector(origin,send){
  const pending=new Map(), rows=[], tasks=[];
  let selected, failed=false, verified=false;
  async function selectFile(selector,path){
    const {root}=await send('DOM.getDocument');
    const {nodeId}=await send('DOM.querySelector',{nodeId:root.nodeId,selector});
    const bytes=readFileSync(path);
    if(!nodeId || !bytes.length) throw Error('missing file control or fixture');
    verified=false;
    selected=digest(bytes);
    const expected=selected;
    await send('DOM.setFileInputFiles',{nodeId,files:[path]});
    const {object}=await send('DOM.resolveNode',{nodeId});
    const {result}=await send('Runtime.callFunctionOn',{objectId:object.objectId,awaitPromise:true,
      functionDeclaration:`async function(){
        if(this.type!=='file'||this.files.length!==1) return '';
        const h=await crypto.subtle.digest('SHA-256',await this.files[0].arrayBuffer());
        return Array.from(new Uint8Array(h),n=>n.toString(16).padStart(2,'0')).join('');
      }`,returnByValue:true});
    if(result.value!==expected) throw Error('browser file mismatch');
    verified=true;
  }
  let armed=false;
  async function dropReview(){
    armed=true;
    await send('Fetch.enable',{patterns:[{urlPattern:origin+'/api/videos/*/reviews',requestStage:'Response'}]});
  }
  function observe(method,p){
    if(method==='Fetch.requestPaused'){
      const row=pending.get(p.networkId);
      if(!armed || row?.route!=='review' || p.responseStatusCode!==200){
        void send('Fetch.continueRequest',{requestId:p.requestId});
        return;
      }
      armed=false;
      tasks.push((async()=>{
        try {
          if(p.responseHeaders.some(h=>h.name.toLowerCase()==='x-shopflow-mock')) throw Error();
          const {body,base64Encoded}=await send('Fetch.getResponseBody',{requestId:p.requestId});
          row.result=JSON.parse(base64Encoded?Buffer.from(body,'base64').toString():body);
          row.status=200;
          row.dropped=true;
          rows.push(row);
          pending.delete(p.networkId);
        } catch { failed=true; }
        finally { await send('Fetch.failRequest',{requestId:p.requestId,errorReason:'ConnectionReset'}); }
      })());
      return;
    }
    const id=p.requestId;
    if(method==='Network.requestWillBeSent'){
      const q=p.request;
      if(p.redirectResponse) pending.delete(id);
      if(!q.url.startsWith(origin+'/') || !p.documentURL.startsWith(origin+'/') ||
         p.redirectResponse || !['Fetch','XHR'].includes(p.type)) return;
      const path=new URL(q.url).pathname;
      const hit=routes.find(([,verb,re])=>verb===q.method && re.test(path));
      if(!hit) return;
      const h=new Headers(q.headers), route=hit[0];
      let body;
      if(q.method==='POST' && route!=='upload'){
        try { body=JSON.parse(q.postData); } catch { failed=true; return; }
      }
      const actor=h.get('x-dev-user'), tenant=h.get('x-dev-tenant');
      if(!actor || !tenant){ failed=true; return; }
      const row={route,body,target:hit[2].exec(path)[1],scope:digest(JSON.stringify([actor,tenant])),
        key:h.get('idempotency-key'),url:q.url};
      if(route==='upload'){
        row.file=selected;
        selected=undefined;
        row.multipart=q.hasPostData && /^multipart\/form-data;.*boundary=/i.test(h.get('content-type'));
      }
      pending.set(id,row);
      return;
    }
    const row=pending.get(id);
    if(!row) return;
    if(method==='Network.responseReceived'){
      const r=p.response;
      if(r.url!==row.url || r.fromServiceWorker || r.fromDiskCache || r.fromPrefetchCache ||
         new Headers(r.headers).has('x-shopflow-mock') || r.remoteIPAddress!=='127.0.0.1' ||
         r.mimeType!=='application/json'){ failed=true; pending.delete(id); return; }
      row.status=r.status;
    }
    if(method==='Network.loadingFailed' || method==='Network.requestServedFromCache'){
      failed=true; pending.delete(id);
    }
    if(method==='Network.loadingFinished'){
      pending.delete(id);
      if(!row.status){ failed=true; return; }
      rows.push(row);
      tasks.push(send('Network.getResponseBody',{requestId:id}).then(({body,base64Encoded})=>{
        row.result=JSON.parse(base64Encoded?Buffer.from(body,'base64').toString():body);
      }).catch(()=>{ failed=true; }));
    }
  }
  async function report(verify){
    await Promise.all(tasks);
    if(failed || pending.size || (!verified && rows.some(r=>r.file))) throw Error('incomplete or untrusted intake exchange');
    const facts=prerequisites(rows);
    if(facts.includes('invalid-replay')) throw Error('inconsistent replay');
    if(verify) verify(rows);
    return {observed:rows.map(({route,status,dropped})=>dropped ? {route,status,dropped:true} : {route,status}),facts};
  }
  // Future UI bindings must sample the actual visible control after its exchange.
  // Return only a boolean. No page strings leave Chrome.
  async function visibleResult(selector, expected){
    if(!nonempty(selector) || !nonempty(expected)) return false;
    const {result}=await send('Runtime.evaluate',{returnByValue:true,expression:`(()=>{
      if(location.origin!==${JSON.stringify(origin)}) return false;
      const nodes=document.querySelectorAll(${JSON.stringify(selector)});
      if(nodes.length!==1) return false;
      const el=nodes[0];
      return el.checkVisibility({opacityProperty:true,visibilityProperty:true}) &&
        el.innerText?.trim()===${JSON.stringify(expected)};
    })()`});
    return result?.value===true;
  }
  return {observe,selectFile,report,visibleResult,dropReview};
}
