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
  async function choose(grant){
    await js('intakeRefreshSources.click()');
    await wait(`Array.from(intakeSourceSelect.options).some(o=>o.value==='${grant}') && !intakeRefreshSources.disabled`);
    await js(`intakeSourceSelect.value='${grant}';intakeSourceSelect.dispatchEvent(new Event('change'))`);
  }
  let id;
  await stage('fetch-no-file',async()=>{
    await choose('grant-fetch');
    await wait('!intakeSubmit.disabled && !intakeVideoFile.files.length && intakeAutoMode.checked');
    await js('intakeSubmit.click()');
    await wait('intakeVideoList.querySelector(".video-card") && intakeSubmitStatus.innerText.includes("201")');
    id=await js('intakeVideoList.querySelector(".video-card strong").textContent.split(" ")[0]');
    if(await js('intakeDetailBadges.innerText.includes("pending") && !intakeReviewVerifyRow.hidden && intakeDetailLabels.innerText.includes("电影院") && intakeDetailLabels.innerText.includes("博物馆")')) checks.push('mixed-pending');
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
      await intake.dropReview();
      await js(`intakeReviewVerify.checked=true;intakeReviewVerify.dispatchEvent(new Event('change'));intakeReviewReason.value='verified';intakeReviewReason.dispatchEvent(new Event('input'));intakeReviewForm.requestSubmit()`);
      await wait('!intakeReviewSubmit.disabled && intakeReviewStatus.innerText.length>0');
      await js('intakeReviewSubmit.click()');
      await wait('intakeReviewStatus.innerText.includes("409") || intakeCurrentRevision.innerText.includes("r3")');
      if(await js('intakeReviewStatus.innerText.includes("409")')) checks.push('retry-conflict');
      await load();
      await wait('intakeSubmitStatus.innerText.includes("r3") && intakeHistoryList.children.length===2');
    });
  }
  await stage('match-revoke',async()=>{
    await login('clerk');
    await js(`shopName.value='Synthetic';shopCategory.selectedIndex=1;shopCategory.dispatchEvent(new Event('change'));shopSubmit.click()`);
    await wait('!shopSummary.hidden && !recommendRefresh.disabled');
    seed('shop');
    await js('tabIntake.click()');
    await wait('!intakeMatchButton.disabled && intakeMatchStatus.innerText.includes("已加载")');
    await js('intakeMatchButton.click()');
    await wait('intakeMatchResult.querySelector(".match-hit")?.checkVisibility() && intakeMatchResult.innerText.includes("local-tour@1")');
    checks.push('visible-match');
    seed('revoke');
    await js('intakeMatchButton.click()');
    await wait('intakeMatchResult.querySelector(".alert")?.checkVisibility() && !intakeMatchResult.querySelector(".match-hit")');
  });
  await stage('manual-selected',async()=>{
    await login('editor');
    await choose('manual');
    await intake.selectFile('#intakeVideoFile',join(tmp,'neutral.mp4'));
    await wait('!intakeUploadButton.disabled');
    await js('intakeUploadButton.click()');
    await wait('!intakeStagedBox.hidden && !intakeSubmit.disabled');
    await js('intakeSubmit.click()');
    await wait('intakeSubmitStatus.innerText.includes("201") && intakeDetailBadges.innerText.includes("未知行业") && intakeReviewSubmit.disabled');
    const manual=await js('intakeVideoList.querySelector(".video-card strong").textContent.split(" ")[0]');
    if(!manual || manual===id) throw Error();
    checks.push('unknown-blocked');
    seed('revoke-manual');
    await js(`intakeLoadId.value=${JSON.stringify(manual)};intakeLoadButton.click()`);
    await wait('intakeSubmitStatus.innerText.includes("403")');
    checks.push(await js('intakeDetailPanel.hidden && !intakeVideoList.querySelector(".video-card")')?'detail-cleared':'detail-retained');
    await js('intakeRefreshSources.click()');
    await wait('!intakeRefreshSources.disabled && !Array.from(intakeSourceSelect.options).some(o=>o.value==="manual")');
    checks.push('source-removed');
  });
  return checks;
}
