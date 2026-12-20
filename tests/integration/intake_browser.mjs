// Bootstrap only. Never emit raw CDP paths, page content, headers or request bodies.
import assert from 'node:assert/strict';
import {statSync, writeFileSync} from 'node:fs';
import {join} from 'node:path';

const scenarios = [
  'authorized-fetch', 'manual-file', 'omit-labels', 'text-only', 'visual-only',
  'no-evidence', 'correct-review-history', 'revocation', 'shop-match'
];

export async function run({js, tmp, events, output, intake}) {
  assert(await js('location.hostname==="127.0.0.1" && !!document.body'));
  assert(events.some(([path,status]) => path==='/web/index.html' && status===200));
  assert(statSync(join(tmp,'neutral.mp4')).size > 0);
  // No page bindings yet. Never promote network prerequisites to UI results.
  const network=await intake.report();
  const report = {
    bootstrap:'loaded', syntheticVideo:true, ...network,
    cases:Object.fromEntries(scenarios.map(name=>[name,'pending']))
  };
  writeFileSync(join(output,'intake.json'), JSON.stringify(report,null,2)+'\n');
  console.log('PENDING intake UI, registered fixtures and role workflow. Bootstrap only.');
  return 2;
}
