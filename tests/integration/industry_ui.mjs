import {setTimeout as sleep} from 'node:timers/promises';
import {execFileSync} from 'node:child_process';
import {readFileSync} from 'node:fs';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import assert from 'node:assert/strict';

export async function probe({js,wait,file,events,python,tmp,send,url,batchRequests},cases,identity,copy){
  await send('Browser.grantPermissions',{origin:new URL(url).origin,permissions:['clipboardReadWrite','clipboardSanitizedWrite']});
  await send('Browser.setDownloadBehavior',{behavior:'allow',downloadPath:tmp});
  await send('Emulation.setFocusEmulationEnabled',{enabled:true});
  const usable=new Set(), delivered=new Set();
  const corrected=new Set();
  const profiles=JSON.parse(readFileSync(new URL('../../contracts/openapi.local.json',import.meta.url)))['x-render-profiles'];
  for(const c of [...cases.slice(2),...cases.slice(0,2)]){
    let stage='create';
    try{
      if(await js('!shopSummary.hidden')) await js('resetShopButton.click()');
      await wait('shopCategory.options.length>700');
      await js(`industrySearch.value=${JSON.stringify(c.tag)};industrySearch.dispatchEvent(new Event('input'))`);
      const key=await js('shopCategory.value');
      assert.equal(identity.legacy[key]||key,c.selection.tagId);
      await js(`shopName.value=${JSON.stringify(c.name)};shopSubmit.click()`);
      await wait('!shopSummary.hidden || !shopError.hidden');
      console.log(c.case,await js('[shopError.innerText,shopSummary.hidden,slotHint.innerText,Array.from(photoCategory.options,o=>o.value)]'));
      assert(await js('!shopSummary.hidden'));
      stage='template declarations';
      await wait('!shopError.hidden || (!recommendRefresh.disabled && !!templateGrid.querySelector("[data-template-key]"))');
      assert(await js('shopError.hidden'),await js('shopError.innerText'));
      stage='guide';
      copy(c,await js('[slotHint,sellingHint,rightsText,reviewHint].map(e=>e.innerText).join(" ")'));
      await sleep(500);
      console.log(c.case,await js('[recommendStatus.innerText,Array.from(templateGrid.children,e=>e.dataset.templateKey),genericDemo.hidden]'));
      copy(c,await js('templateGrid.innerText'));
      stage='upload';
      const applicable=Object.values(profiles).filter(p=>p.applicableCategories.includes(c.selection.tagId));
      const specific=applicable.filter(p=>p.category!=='generic');
      const chosen=specific.length?specific:applicable;
      assert(chosen.length);
      const options=await js('Array.from(photoCategory.options,o=>o.value)');
      for(const slot of new Set(chosen.flatMap(p=>p.requiredSlots))){
        assert(options.includes(slot),'missing upload slot '+slot);
        const f=c.files[slot];
        assert(f,'fixture missing '+slot);
        await js(`photoCategory.value=${JSON.stringify(slot)};if(!rightsConfirm.checked)rightsConfirm.click()`);
        await file('#photoFile',f.name);
        await wait('!uploadSubmit.disabled');
        await js('uploadSubmit.click()');
        await wait(`photoList.innerText.includes('${f.name}.png')`);
        await sleep(450);
      }
      console.log(c.case,await js('[photoList.children.length,recommendStatus.innerText,templateGrid.innerText.slice(0,180)]'));
      stage='grant';
      execFileSync(python,['-B',fileURLToPath(new URL('./industry_grant.py',import.meta.url)),tmp,String(cases.indexOf(c))],{stdio:'inherit'});
      const versions=JSON.parse(readFileSync(join(tmp,'versions.json')));
      console.log(c.case,versions);
      assert.equal(Object.keys(versions).length,chosen.length);
      if(!specific.length) assert.deepEqual(versions['local-tour@1'],['storefront','interior','feature']);
      {
        await js('recommendRefresh.click()');
        await sleep(1000);
        for(const [version,slots] of Object.entries(versions)){
          stage='preview '+version;
          await js(`document.querySelector('[data-template-key="${version}"] button[data-action=select]').click()`);
          await wait('originalVideo.readyState>=1');
          for(const slot of slots){
            await js(`{const input=document.querySelector('[data-crop-slot="${slot}"]');input.value='0.1,0.1,0.8,0.8';input.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}))}`);
            await sleep(850);
          }
          await wait('originalVideo.readyState>=1');
          await js('originalVideo.muted=true;originalVideo.currentTime=0;originalVideo.play()');
          await sleep(5000*slots.length);
          await wait('originalVideo.ended && !confirmButton.disabled');
          await js('confirmButton.click()');
          await wait('!confirmResult.hidden && confirmButton.disabled');
          usable.add(version); console.log('CONFIRMED',version);
        }
        stage='batch';
        await wait('!submitBatch.disabled');
        await js('submitBatch.click()');
        await wait('lines.children.length==='+chosen.length);
        const req=batchRequests.filter(r=>r.request.url.endsWith('/v1/batch')).at(-1);
        const batch=JSON.parse((await send('Network.getResponseBody',{requestId:req.requestId})).body);
        stage='render';
        for(const line of batch.lines){
          execFileSync(python,['-B',fileURLToPath(new URL('../../workers/batch_worker.py',import.meta.url)),
            '--data-dir',join(tmp,'db'),'--preview-dir',join(tmp,'preview'),'--synthetic','--once'],{timeout:100000});
        }
        stage='review';
        await (await import('./full.mjs')).reviewBatch({js,wait,tmp,send,url,events},batch);
        stage='decode';
        execFileSync(python,['-B',fileURLToPath(new URL('./industry_decode.py',import.meta.url)),
          tmp,...batch.lines.map(l=>l.attempt)],{stdio:'inherit'});
        delivered.add(c.case); console.log('DELIVERED',c.case);
      }
      stage='correct';
      await js('correctCategory.click()');
      const next=cases[(cases.indexOf(c)+1)%cases.length];
      await wait('shopSummary.hidden');
      await js(`industrySearch.value=${JSON.stringify(next.tag)};industrySearch.dispatchEvent(new Event('input'))`);
      await js('shopSubmit.click()');
      await wait('!shopSummary.hidden');
      execFileSync(python,['-B',fileURLToPath(new URL('./industry_edit.py',import.meta.url)),
        tmp,String(cases.indexOf(c)),String(cases.indexOf(next))],{stdio:'inherit'});
      corrected.add(c.case);
    }catch(e){ console.log(c.case,stage,e.message); }
  }
  console.log({usable:[...usable],delivered:[...delivered],passed:delivered.size,corrected:corrected.size});
  return corrected.size===cases.length?0:1;
}
