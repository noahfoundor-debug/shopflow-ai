// Bootstrap only. Never emit raw CDP paths, page content, headers or request bodies.
import assert from 'node:assert/strict';
import {statSync, writeFileSync} from 'node:fs';
import {join} from 'node:path';

const scenarios = [
  'authorized-fetch', 'manual-file', 'omit-labels', 'text-only', 'visual-only',
  'no-evidence', 'correct-review-history', 'revocation', 'shop-match'
];

function summarize(events) {
  const routes = [
    ['sources', /^\/api\/video-sources$/], ['upload', /^\/api\/video-uploads$/],
    ['intake', /^\/api\/videos$/], ['match', /^\/api\/videos\/match$/],
    ['read', /^\/api\/videos\/[^/]+$/], ['correct', /^\/api\/videos\/[^/]+\/corrections$/],
    ['review', /^\/api\/videos\/[^/]+\/reviews$/]
  ];
  return events.flatMap(([path, status]) => {
    const found = routes.find(([, pattern]) => pattern.test(path));
    return found && Number.isInteger(status) ? [{route:found[0], status}] : [];
  });
}

export async function run({js, tmp, events, output}) {
  assert.deepEqual(summarize([['/api/videos/private-id/reviews',403],['/private',200]]),
                   [{route:'review',status:403}]);
  assert(await js('location.hostname==="127.0.0.1" && !!document.body'));
  assert(events.some(([path,status]) => path==='/web/index.html' && status===200));
  assert(statSync(join(tmp,'neutral.mp4')).size > 0);
  const report = {
    bootstrap:'loaded', syntheticVideo:true, observed:summarize(events),
    cases:Object.fromEntries(scenarios.map(name=>[name,'pending']))
  };
  writeFileSync(join(output,'intake.json'), JSON.stringify(report,null,2)+'\n');
  console.log('PENDING intake UI, registered fixtures and role workflow. Bootstrap only.');
  return 2;
}
