// Offline predicate regression only. Never writes browser evidence.
import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {collector, prerequisites as facts} from './intake_evidence.mjs';

const f=JSON.parse(readFileSync(new URL('../../contracts/intake.examples.json',import.meta.url)));
const sources={route:'sources',status:200,result:f.sources};
const upload={route:'upload',status:201,file:f.uploaded.sourceHash,multipart:true,result:f.uploaded};
const manual={route:'intake',status:201,body:f.autoManual,result:f.pending};
const fetchRow={route:'intake',status:201,body:f.autoFetch,
  result:{...f.unknown,...f.autoFetch,videoId:'v2'}};
const start=[sources,upload,manual];
const write={scope:'actor1',target:'v1',key:'k',status:200};
const correct={...write,route:'correct',body:f.correct,result:f.corrected};
const approved={...f.corrected,revision:3,review:'approved',history:[...f.corrected.history,
  {revision:3,actor:'r',at:1800000001,action:'approved',reason:f.review.reason,
   before:f.corrected.labels,after:f.corrected.labels}]};
const review={...write,scope:'actor2',route:'review',body:f.review,result:approved};
const read={route:'read',target:'v1',status:200,result:approved};

test('offline actual-file prerequisites and omitted classification',()=>{
  assert.deepEqual(facts([...start,fetchRow]),['authorized-fetch','manual-file','omit-labels','unknown']);
  for(const patch of [{file:'wrong'},{multipart:false},{status:200}])
    assert.deepEqual(facts([sources,{...upload,...patch},manual]),[]);
  for(const patch of [{labels:{}},{industry:'x'},{metadata:{tagId:'x'}},{shopId:'x'}])
    assert.deepEqual(facts([sources,upload,{...manual,body:{...manual.body,...patch}}]),[]);
  assert.deepEqual(facts([{status:200,pass:true,result:{status:'PASS'}}]),[]);
  assert.deepEqual(facts([upload,manual]),[]);
  assert.deepEqual(facts([sources,upload,{...manual,scope:'other'}]),[]);
});

test('offline revision chain, replay and latest read',()=>{
  const rows=[...start,correct,correct,review,review,read];
  assert.deepEqual(facts(rows),['correct-replay','correct-revision','history-readback',
                               'manual-file','review-replay','review-revision']);
  for(const patch of [{scope:'other'},{key:'other'},{target:'other'}])
    assert(!facts([...start,correct,{...correct,...patch}]).includes('correct-replay'));
  const duplicate={...approved,revision:4,history:[...approved.history,approved.history.at(-1)]};
  assert(facts([...start,correct,review,{...review,result:duplicate}]).includes('invalid-replay'));
  assert(!facts([...start,correct,review,{...read,result:duplicate}]).includes('history-readback'));
  assert(!facts([...start,review,read]).includes('review-revision'));
});

test('offline denial and no-match require correlated bodies',()=>{
  const denied={...read,status:403,result:{error:'FORBIDDEN'}};
  const empty={route:'match',status:200,body:f.match,result:f.empty};
  assert.deepEqual(facts([...start,denied,empty]),['manual-file','no-match','read-denied']);
  assert.deepEqual(facts([denied,{...empty,result:{...f.empty,matches:[{}]}}]),[]);
  assert(!facts([...start,{...denied,status:200}]).includes('read-denied'));
  assert(!facts([{...empty,body:{...f.match,industry:'x'}}]).includes('no-match'));
});

test('offline cached, mocked or non-local replies cannot enter the evidence stream',async()=>{
  const origin='http://127.0.0.1:1234', url=origin+'/api/video-sources';
  for(const patch of [{fromDiskCache:true},{fromServiceWorker:true},{remoteIPAddress:'other'},
                      {headers:{'X-ShopFlow-Mock':'true'}},{url:url+'/other'}]){
    const probe=collector(origin,()=>assert.fail('must not read untrusted body'));
    probe.observe('Network.requestWillBeSent',{requestId:'1',documentURL:origin+'/',type:'Fetch',
      request:{url,method:'GET',headers:{'X-Dev-User':'u','X-Dev-Tenant':'t'}}});
    probe.observe('Network.responseReceived',{requestId:'1',response:{
      url,status:200,remoteIPAddress:'127.0.0.1',mimeType:'application/json',...patch}});
    await assert.rejects(probe.report(),/untrusted/);
  }
});

test('offline retry requires dropped response, same request body and changed key',()=>{
  const lost={...review,dropped:true};
  const retry={...review,key:'new',status:409,result:{error:'CONFLICT'}};
  const detected=(a,b)=>facts([...start,correct,a,b,read]).includes('retry-new-key-conflict');
  assert(detected(lost,retry));
  assert(!detected(review,retry));
  for(const patch of [{key:lost.key},{scope:'other'},{body:{...review.body,reason:'changed'}}])
    assert(!detected(lost,{...retry,...patch}));
});

test('offline match comparison rejects changed shop, assets or actor',()=>{
  const prod=structuredClone([...start,correct,review,read]);
  prod[2].body.usage='production';
  prod[0].result.sources[0].usage='production';
  for(const row of prod.slice(2)) row.result.usage='production';
  const hit={route:'match',scope:'member',status:200,body:{...f.match,assetIds:['a','b','c']},
    result:{status:'matched',matches:[{videoId:'v1',revision:3,templateVersion:'local-tour@1'}]}};
  const empty={...hit,result:f.empty};
  const detected=row=>facts([...prod,hit,row]).includes('same-scope-hit-then-empty');
  assert(detected(empty));
  assert(!detected({...empty,scope:'other'}));
  for(const patch of [{shopId:'other'},{assetIds:[]},{channel:'other'}])
    assert(!detected({...empty,body:{...empty.body,...patch}}));
});
