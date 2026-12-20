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
  if(checks.includes('manual-selected') && !network.observed.some(e=>e.route==='upload'))
    cases['manual-file']='blocked-no-upload';
  if(checks.includes('fetch-local-copy') && has('provided-labels'))
    cases['authorized-fetch']='partial-local-copy-required';
  if(has('provided-labels')){
    cases['omit-labels']='failed-labels-sent';
    cases['text-only']='blocked-auto-skipped';
  }
  if(checks.includes('empty-evidence-rejected')) cases['no-evidence']='blocked-empty-evidence';
  if(checks.includes('review-r3') && checks.includes('correct-r2') &&
     ['correct-revision','review-revision','history-readback'].every(has))
    cases['correct-review-history']='partial-no-replay';
  if(checks.includes('revoked-read') && has('read-denied') && checks.includes('stale-card'))
    cases.revocation='partial-denied-card-visible';
  if(checks.includes('empty-shop') && has('no-match')) cases['shop-match']='partial-empty-only';
  if(checks.includes('match-revoke') && has('same-scope-hit-then-empty')){
    cases['shop-match']='matched-visible';
    cases.revocation='same-query-cleared';
  }
  if(checks.includes('review-r3') && checks.includes('retry-conflict') &&
     has('retry-new-key-conflict') && has('history-readback'))
    cases['correct-review-history']='retry-conflict-single-write';
  const report = {
    bootstrap:'loaded', syntheticVideo:true, ...network,checks,
    cases
  };
  writeFileSync(join(output,'intake.json'), JSON.stringify(report,null,2)+'\n');
  console.log('INCOMPLETE intake acceptance. See redacted intake.json.');
  return 2;
}
