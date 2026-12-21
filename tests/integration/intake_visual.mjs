// Separate negative control. Never include raw requests or identifiers in the report.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';

export async function run({js,wait,tmp,intake,python}) {
  const title = process.argv[7] === 'title';
  async function login(actor) {
    await js(`settingDevUser.value='${actor}';settingTenant.value='demo';settingsForm.requestSubmit();settingsPanel.open=false;tabIntake.click()`);
    await wait('!intakeView.hidden && intakeMockBanner.hidden');
  }
  await wait('document.querySelector("#tabIntake") && shopCategory.options.length>700');
  await login('editor');
  const help = await js(`(() => {
    const el = document.getElementById(intakeAutoMode.getAttribute('aria-describedby'));
    return el?.checkVisibility({visibilityProperty:true,opacityProperty:true}) ? el.innerText : '';
  })()`);
  for (const phrase of ['标题、简介和字幕文本', '视频解码只校验可读性', '暂不识别画面、画面中的文字或声音',
                        '补充真实描述', '人工纠正', '所有候选都需复核', '未知行业须先纠正才能批准']) {
    assert(help.includes(phrase));
  }
  console.log('Automatic recommendation scope visible');
  await js('intakeRefreshSources.click()');
  await wait('Array.from(intakeSourceSelect.options).some(o=>o.value==="grant-fetch") && !intakeRefreshSources.disabled');
  await js('intakeSourceSelect.value="grant-fetch";intakeSourceSelect.dispatchEvent(new Event("change"))');
  await wait('!intakeSubmit.disabled && !intakeVideoFile.files.length && intakeAutoMode.checked');
  await js('intakeSubmit.click()');
  await wait('intakeSubmitStatus.innerText.includes("201") && intakeDetailLabels.checkVisibility() && intakeDetailBadges.innerText.includes("pending")');

  const digest = createHash('sha256').update(readFileSync(join(tmp,'001.mp4'))).digest('hex');
  let id;
  const {facts} = await intake.report(rows => {
    const creates = rows.filter(x=>x.route==='intake');
    assert.equal(creates.length,1);
    const {body,result:v,status} = creates[0];
    assert(status===201 && v.sourceHash===digest && v.review==='pending' && v.revision===1);
    assert(!('labels' in body) && !('metadata' in body) && !('shopId' in body) && !('filename' in body));
    const l = v.labels;
    assert(l.evidence.includes('video:decoded') && l.evidence.includes('frame:0ms'));
    assert.equal(l.industries.length,title ? 1 : 0);
    assert.equal(l.confidence,title ? 0.84 : 0);
    if(title) assert(l.evidence.some(x=>x.startsWith('title:') && x.includes('tag=电影院 ')));
    id = v.videoId;
  });
  assert(facts.includes('authorized-fetch') && !facts.includes('provided-labels'));
  const screen = await js('intakeDetailLabels.innerText');
  assert(screen.includes('frame:0ms') && screen.includes('video:decoded'));
  if(title) {
    assert(await js('intakeDetailLabels.firstElementChild.innerText.includes("电影院")'));
    assert(screen.includes('置信度 0.84'));
    console.log('Title control: 201, decoded, cinema first, confidence 0.84, pending');
    return 0;
  }
  assert(facts.includes('unknown') && screen.includes('未知行业') && screen.includes('置信度 0.00'));
  await login('reviewer');
  await js(`intakeLoadId.value=${JSON.stringify(id)};intakeLoadButton.click()`);
  await wait('intakeSubmitStatus.innerText.includes("r1") && intakeDetailBadges.innerText.includes("未知行业") && intakeReviewSubmit.checkVisibility() && intakeReviewSubmit.disabled');
  await login('clerk');
  await js('shopName.value="Synthetic";shopCategory.selectedIndex=1;shopCategory.dispatchEvent(new Event("change"));shopSubmit.click()');
  await wait('!shopSummary.hidden && !recommendRefresh.disabled');
  execFileSync(python,['-B',fileURLToPath(new URL('./intake_seed.py',import.meta.url)),tmp,'visual-shop'],{stdio:'pipe'});
  await js('tabIntake.click()');
  await wait('!intakeMatchButton.disabled && intakeMatchStatus.innerText.includes("已加载")');
  await js('intakeMatchButton.click()');
  await wait('intakeMatchResult.querySelector(".alert")?.checkVisibility() && !intakeMatchResult.querySelector(".match-hit")');
  const final = await intake.report(rows => {
    assert(rows.some(x=>x.route==='read' && x.status===200 && x.result.videoId===id && x.result.review==='pending'));
    const matches = rows.filter(x=>x.route==='match');
    assert.equal(matches.length,1);
    assert.equal(matches[0].result.missingSlots.length,0);
  });
  assert(final.facts.includes('no-match'));
  console.log('Picture only: 201, decoded, unknown, confidence 0, pending, approval disabled, match 200 empty');
  return 0;
}
