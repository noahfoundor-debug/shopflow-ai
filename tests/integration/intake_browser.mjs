// Bootstrap only. Never emit raw CDP paths, page content, headers or request bodies.
import assert from 'node:assert/strict';
import {statSync, writeFileSync} from 'node:fs';
import {join} from 'node:path';

const scenarios = [
  'authorized-fetch', 'manual-file', 'omit-labels', 'text-only', 'visual-only',
  'no-evidence', 'correct-review-history', 'revocation', 'shop-match'
];

export async function run({js, wait, tmp, events, output, intake, python}) {
  assert(await js('location.hostname==="127.0.0.1" && !!document.body'));
  assert(events.some(([path,status]) => path==='/web/index.html' && status===200));
  assert(statSync(join(tmp,'neutral.mp4')).size > 0);
  const checks=await (await import('./intake_flow.mjs')).drive({js,wait,tmp,intake,python});
  const network=await intake.report();
  const cases=Object.fromEntries(scenarios.map(name=>[name,'untested']));
  const has=f=>network.facts.includes(f);
  const checked=name=>checks.includes(name);
  if(checked('fetch-no-file') && has('authorized-fetch')) cases['authorized-fetch']='pass';
  if(checked('manual-selected') && has('manual-file')) cases['manual-file']='pass';
  if(has('omit-labels') && !has('provided-labels')) cases['omit-labels']='pass';
  if(checked('mixed-pending') && has('authorized-fetch')) cases['text-only']='pass-mixed-lexical';
  if(checked('unknown-blocked') && has('unknown')) cases['no-evidence']='pass';
  if(checked('correct-r2') && checked('review-r3') &&
     ['correct-revision','review-revision','review-replay','dropped-recovered-r3','history-readback'].every(has))
    cases['correct-review-history']='pass';
  if(checked('match-revoke') && has('same-scope-hit-then-empty')){
    cases['shop-match']='pass';
    if(checked('detail-cleared') && checked('source-removed') && has('manual-source-removed'))
      cases.revocation='pass';
  }
  const report = {
    bootstrap:'loaded', syntheticVideo:true, ...network,checks,
    cases
  };
  writeFileSync(join(output,'intake.json'), JSON.stringify(report,null,2)+'\n');
  console.log('INCOMPLETE intake acceptance. See redacted intake.json.');
  return 2;
}
