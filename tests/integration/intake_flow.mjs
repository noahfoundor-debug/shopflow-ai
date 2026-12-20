import {execFileSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {join} from 'node:path';

export async function drive({js,wait,tmp,intake,python}) {
  const checks=[];
  const seed=action=>execFileSync(python,['-B',fileURLToPath(new URL('./intake_seed.py',import.meta.url)),tmp,action],{stdio:'pipe'});
  async function stage(name,fn){
    try { await fn(); checks.push(name); }
    catch { checks.push(name+'-blocked'); }
    console.log(checks.at(-1));
  }
  async function login(actor){
    await js(`settingDevUser.value='${actor}';settingTenant.value='demo';settingsForm.requestSubmit();settingsPanel.open=false;tabIntake.click()`);
    await wait('!intakeView.hidden && intakeMockBanner.hidden');
  }
  await wait('document.querySelector("#tabIntake") && shopCategory.options.length>700');
  await login('editor');
  await js("intakeSourceType.value='authorized_fetch';intakeSourceType.dispatchEvent(new Event('change'))");
  if(await js('intakeSubmit.disabled')) checks.push('fetch-needs-file');
  await js("intakeSourceType.value='manual_import';intakeSourceType.dispatchEvent(new Event('change'))");
  await stage('manual-selected',async()=>{
    await intake.selectFile('#intakeVideoFile',join(tmp,'neutral.mp4'));
    await wait('!intakeSubmit.disabled');
    await js(`intakeSourceRef.value='fixture:manual';intakeGrantId.value='manual';intakeSourceEvidence.value='fixture:manifest';intakeLabelEvidence.value='frame:0';intakeSubmit.click()`);
    await wait('!intakeSubmit.disabled && intakeSubmitStatus.innerText.length>0');
  });
  let id;
  await stage('fetch-local-copy',async()=>{
    await js("intakeSourceType.value='authorized_fetch';intakeSourceType.dispatchEvent(new Event('change'))");
    await intake.selectFile('#intakeVideoFile',join(tmp,'fetch.mp4'));
    await wait('!intakeSubmit.disabled');
    await js(`intakeSourceRef.value='fixture:feed:1';intakeGrantId.value='grant-fetch';intakeSourceEvidence.value='fixture:manifest';intakeLabelEvidence.value='';intakeSubmit.click()`);
    await wait('!intakeSubmit.disabled && intakeSubmitStatus.innerText.length>0');
    if(await js('!intakeVideoList.querySelector(".video-card")')) checks.push('empty-evidence-rejected');
    await js(`intakeSourceRef.value='fixture:feed:1';intakeGrantId.value='grant-fetch';intakeSourceEvidence.value='fixture:manifest';intakeLabelEvidence.value='frame:0';intakeSubmit.click()`);
    await wait('intakeVideoList.querySelector(".video-card") && intakeSubmitStatus.innerText.includes("201")');
    id=await js('intakeSubmitStatus.innerText.split("：").at(-1).split(" · ")[0]');
  });
  async function load(){
    await js(`intakeLoadId.value=${JSON.stringify(id)};intakeLoadButton.click()`);
  }
  if(id){
    await stage('correct-r2',async()=>{
      await js(`intakeCorrectionSearch.value='电影院';intakeCorrectionSearch.dispatchEvent(new Event('input'));intakeCorrectionResults.querySelector('input[data-tag-id]').click();intakeCorrectionReason.value='fixture check';intakeCorrectionForm.requestSubmit()`);
      await wait('intakeCurrentRevision.innerText.includes("r2") && intakeHistoryList.children.length===1');
    });
    await login('reviewer');
    await stage('review-r3',async()=>{
      await load();
      await wait('intakeSubmitStatus.innerText.includes("r2")');
      await js(`intakeReviewVerify.checked=true;intakeReviewVerify.dispatchEvent(new Event('change'));intakeReviewReason.value='verified';intakeReviewForm.requestSubmit()`);
      await wait('intakeCurrentRevision.innerText.includes("r3") && intakeHistoryList.children.length===2');
      await load();
      await wait('intakeSubmitStatus.innerText.includes("r3") && intakeHistoryList.children.length===2');
    });
    await stage('revoked-read',async()=>{
      seed('revoke');
      await load();
      await wait('intakeSubmitStatus.innerText.includes("403")');
      if(await js('intakeVideoList.querySelector(".video-card")?.checkVisibility()')) checks.push('stale-card');
    });
  }
  await stage('empty-shop',async()=>{
    await login('clerk');
    await js(`shopName.value='Synthetic';shopCategory.selectedIndex=1;shopCategory.dispatchEvent(new Event('change'));shopSubmit.click()`);
    await wait('!shopSummary.hidden && !recommendRefresh.disabled');
    seed('shop');
    await js('tabIntake.click()');
    await wait('!intakeMatchButton.disabled && intakeMatchStatus.innerText.includes("已加载")');
    await js('intakeMatchButton.click()');
    await wait('intakeMatchResult.querySelector(".alert")?.checkVisibility() && !intakeMatchResult.querySelector(".match-hit")');
  });
  return checks;
}
