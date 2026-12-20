import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const WEB_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const REPO_ROOT = path.resolve(WEB_ROOT, "..", "..");
const SHOTS_DIR = path.join(WEB_ROOT, "tests", "screenshots");

function findChrome() {
  const candidates = [
    process.env.CHROME_PATH,
    "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
    "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe",
  ].filter(Boolean);
  const found = candidates.find((p) => fs.existsSync(p));
  if (!found) throw new Error("Local Chrome not found");
  return found;
}

async function waitFor(predicate, timeoutMs = 15000, label = "condition") {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const value = await predicate();
    if (value) return value;
    await new Promise((r) => setTimeout(r, 100));
  }
  throw new Error(`Timed out waiting for ${label}`);
}

function startRealBackend(dataDir) {
  const proc = spawn("python", ["-B", path.join(REPO_ROOT, "services", "api", "server.py"),
    "--host", "127.0.0.1", "--port", "0", "--data-dir", dataDir], {
    cwd: REPO_ROOT,
    env: Object.fromEntries(Object.entries(process.env).filter(([k]) => !k.startsWith("SHOPFLOW_"))),
    stdio: ["ignore", "pipe", "pipe"],
  });
  let buffer = "";
  const ready = new Promise((resolve, reject) => {
    proc.stdout.on("data", (chunk) => {
      buffer += chunk.toString();
      const match = buffer.match(/LISTENING http:\/\/127\.0\.0\.1:(\d+)/);
      if (match) resolve(`http://127.0.0.1:${match[1]}`);
    });
    proc.on("exit", (code) => reject(new Error(`Backend exited early (${code}): ${buffer}`)));
  });
  return { proc, ready };
}

async function launchChrome(profileDir) {
  const proc = spawn(findChrome(), [
    "--headless=new",
    "--disable-gpu",
    "--no-first-run",
    "--no-default-browser-check",
    `--user-data-dir=${profileDir}`,
    "--remote-debugging-port=0",
    "--window-size=1440,1100",
    "about:blank",
  ], { stdio: ["ignore", "ignore", "pipe"] });
  const portFile = path.join(profileDir, "DevToolsActivePort");
  await waitFor(() => fs.existsSync(portFile) && fs.readFileSync(portFile, "utf8").trim().split(/\r?\n/).length >= 2,
    15000, "Chrome DevToolsActivePort");
  const port = fs.readFileSync(portFile, "utf8").trim().split(/\r?\n/)[0];
  const targets = await waitFor(async () => {
    try {
      const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
      return list.find((t) => t.type === "page") ? list : null;
    } catch { return null; }
  }, 10000, "Chrome page target");
  const page = targets.find((t) => t.type === "page");
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener("open", resolve, { once: true });
    ws.addEventListener("error", reject, { once: true });
  });
  let seq = 0;
  const pending = new Map();
  const responses = [];
  const requests = new Map();
  const exceptions = [];
  ws.addEventListener("message", (event) => {
    const msg = JSON.parse(event.data);
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(`${msg.error.message}`));
      else resolve(msg.result);
    } else if (msg.method === "Network.requestWillBeSent") {
      requests.set(msg.params.requestId, { method: msg.params.request.method, url: msg.params.request.url });
    } else if (msg.method === "Network.responseReceived") {
      responses.push({ url: msg.params.response.url, status: msg.params.response.status, requestId: msg.params.requestId });
    } else if (msg.method === "Runtime.exceptionThrown") {
      exceptions.push(msg.params.exceptionDetails.text + " " + (msg.params.exceptionDetails.exception?.description || ""));
    }
  });
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
  await send("Page.enable");
  await send("Runtime.enable");
  await send("Network.enable");
  await send("DOM.enable");
  return { proc, ws, send, responses, requests, exceptions };
}

async function evaluate(cdp, expression) {
  const res = await cdp.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
  if (res.exceptionDetails) {
    throw new Error(`Page evaluation failed: ${res.exceptionDetails.text} ${res.exceptionDetails.exception?.description || ""}`);
  }
  return res.result.value;
}

async function navigate(cdp, url) {
  let lastError;
  for (let attempt = 0; attempt < 4; attempt += 1) {
    await cdp.send("Page.navigate", { url });
    try {
      await waitFor(() => evaluate(cdp, `location.href.startsWith(${JSON.stringify(url)}) && document.readyState === 'complete' && !!document.querySelector('#tabIntake')`), 5000, `load ${url}`);
      await waitFor(() => evaluate(cdp, "document.querySelector('#industryGroup')?.options.length >= 45"), 10000, "catalog loaded");
      return;
    } catch (error) {
      lastError = error;
      await new Promise((r) => setTimeout(r, 500));
    }
  }
  const state = await evaluate(cdp, "({ href: location.href, title: document.title, text: document.body?.textContent?.slice(0, 200) })").catch((e) => String(e));
  throw new Error(`Failed to load ${url} after retries: ${lastError?.message} state=${JSON.stringify(state)}`);
}

async function setFiles(cdp, selector, files) {
  const { root } = await cdp.send("DOM.getDocument");
  const { nodeId } = await cdp.send("DOM.querySelector", { nodeId: root.nodeId, selector });
  assert.ok(nodeId, `file input ${selector} exists`);
  await cdp.send("DOM.setFileInputFiles", { nodeId, files });
  await evaluate(cdp, `document.querySelector(${JSON.stringify(selector)}).dispatchEvent(new Event("change", { bubbles: true }))`);
}

async function shot(cdp, name, selector = "") {
  if (selector) {
    await evaluate(cdp, `document.querySelector(${JSON.stringify(selector)})?.scrollIntoView({ block: "start", behavior: "instant" })`);
    await new Promise((r) => setTimeout(r, 120));
  }
  fs.mkdirSync(SHOTS_DIR, { recursive: true });
  const { data } = await cdp.send("Page.captureScreenshot", { format: "png" });
  fs.writeFileSync(path.join(SHOTS_DIR, name), Buffer.from(data, "base64"));
}

async function switchIdentity(cdp, devUser) {
  await evaluate(cdp, `
    document.querySelector('#settingsPanel').open = true;
    document.querySelector('#settingDevUser').value = ${JSON.stringify(devUser)};
    document.querySelector('#settingsForm').requestSubmit();
  `);
  await waitFor(() => evaluate(cdp, `document.querySelector('#settingDevUser').value === ${JSON.stringify(devUser)}`), 5000, `switch user ${devUser}`);
}

async function pullSources(cdp) {
  await evaluate(cdp, "document.querySelector('#intakeRefreshSources').click()");
  await waitFor(() => evaluate(cdp, "!document.querySelector('#intakeRefreshSources').disabled"), 8000, "sources loaded");
}

async function runReal(cdp, base, mp4Path) {
  const marker = `real-${Date.now()}`;
  await navigate(cdp, `${base}/web/index.html`);
  const env = await evaluate(cdp, "document.querySelector('#envBadge').textContent");
  assert.equal(env, "真实同源服务");
  await evaluate(cdp, "document.querySelector('#tabIntake').click()");
  assert.equal(await evaluate(cdp, "document.querySelector('#productionView').hidden"), true);
  assert.equal(await evaluate(cdp, "document.querySelector('#intakeView').hidden"), false);
  assert.equal(await evaluate(cdp, "document.querySelector('#intakeMockBanner').hidden"), true);
  assert.equal(await evaluate(cdp, "new URLSearchParams(location.search).get('view')"), "intake");

  await waitFor(() => evaluate(cdp, "!document.querySelector('#intakeBackendNotice').hidden"), 8000, "real video-sources 404 notice");
  const notice = await evaluate(cdp, "document.querySelector('#intakeBackendNoticeText').textContent");
  assert.match(notice, /\/api\/video-sources 返回 HTTP 404/);
  assert.match(notice, /不会伪造来源、上传、入库/);
  assert.ok(cdp.responses.some((r) => r.url.endsWith("/api/video-sources") && r.status === 404));
  assert.equal(await evaluate(cdp, "document.querySelector('#intakeSubmit').disabled"), true, "无已授权来源禁止提交入库");
  assert.equal(await evaluate(cdp, "document.querySelector('#intakeUploadButton').disabled"), true, "未选手工许可禁止上传");

  await setFiles(cdp, "#intakeVideoFile", [mp4Path]);
  await waitFor(() => evaluate(cdp, "document.querySelector('#intakeFilePrecheck').textContent.includes('SHA-256')"), 8000, "local sha256");
  const precheck = await evaluate(cdp, "document.querySelector('#intakeFilePrecheck').textContent");
  assert.match(precheck, /本地文件预检通过/);
  assert.equal(await evaluate(cdp, "document.querySelector('#intakeVideoFile').files[0].name"), path.basename(mp4Path));
  assert.equal(await evaluate(cdp, "document.querySelector('#intakeAutoMode').checked"), true, "默认免预填行业");
  await shot(cdp, "fe07-real-intake-unregistered.png");

  await evaluate(cdp, `
    document.querySelector('#intakeLoadId').value = 'v1';
    document.querySelector('#intakeLoadForm').requestSubmit();
  `);
  await waitFor(() => evaluate(cdp, "document.querySelector('#intakeSubmitStatus').textContent.includes('404')"), 8000, "real getVideo 404");
  assert.match(await evaluate(cdp, "document.querySelector('#intakeBackendNoticeText').textContent"), /\/api\/videos\/v1 返回 HTTP 404/);

  await evaluate(cdp, "document.querySelector('#tabProduction').click()");
  await evaluate(cdp, `
    document.querySelector('#shopName').value = ${JSON.stringify("真实联调火锅店")};
    document.querySelector('#industrySearch').value = 'hot_pot';
    document.querySelector('#industrySearch').dispatchEvent(new Event('input', { bubbles: true }));
    document.querySelector('#shopForm').requestSubmit();
  `);
  await waitFor(() => evaluate(cdp, "document.querySelector('#shopSummary').textContent.includes('真实联调火锅店')"), 10000, "real shop created");
  await evaluate(cdp, "document.querySelector('#tabIntake').click()");
  const shopContext = await evaluate(cdp, "document.querySelector('#intakeShopContext').textContent");
  assert.match(shopContext, /真实联调火锅店（入库不预填该店行业）/);
  await evaluate(cdp, "document.querySelector('#intakeMatchButton').click()");
  await waitFor(() => evaluate(cdp, "document.querySelector('#intakeMatchStatus').textContent.includes('404')"), 8000, "real match 404");
  await waitFor(() => cdp.responses.some((r) => r.url.endsWith("/api/videos/match") && r.status === 404), 3000, "match 404 response event");
  assert.deepEqual(cdp.exceptions, [], "no uncaught page exceptions in real mode");
  console.log(`PASS [真实后端实测] ${marker}: 静态白名单/45组目录、页签切换、GET /api/video-sources(404) 如实提示并禁用上传入库、本地MP4 SHA-256预检、GET /api/videos/v1(404)、真实建档、POST /api/videos/match(404)、无伪造成功、无页面异常`);
}

async function runMock(cdp, base, mp4Path, refMp4Path) {
  cdp.responses.length = 0;
  await navigate(cdp, `${base}/web/index.html?mock=1&view=intake`);
  assert.equal(await evaluate(cdp, "document.querySelector('#envBadge').textContent"), "模拟/测试占位（?mock=1）");
  assert.equal(await evaluate(cdp, "document.querySelector('#intakeMockBanner').hidden"), false, "显著模拟标识");
  await pullSources(cdp);
  assert.equal(await evaluate(cdp, "document.querySelector('#intakeSourceSelect').options.length"), 4, "3 个有效授权来源");

  await switchIdentity(cdp, "shop_member");
  await pullSources(cdp);
  await waitFor(() => evaluate(cdp, "document.querySelector('#intakeSourcesStatus').textContent.includes('403')"), 8000, "member sources 403");
  assert.match(await evaluate(cdp, "document.querySelector('#intakeRoleNotice').textContent"), /门店成员仅可在已授权门店内执行按店匹配/);

  await switchIdentity(cdp, "operator");
  await pullSources(cdp);
  await evaluate(cdp, `
    document.querySelector('#intakeSourceSelect').value = 'grant-manual-prod';
    document.querySelector('#intakeSourceSelect').dispatchEvent(new Event('change'));
  `);
  await setFiles(cdp, "#intakeVideoFile", [mp4Path]);
  await waitFor(() => evaluate(cdp, "!document.querySelector('#intakeUploadButton').disabled"), 8000, "operator upload ready");
  await evaluate(cdp, "document.querySelector('#intakeUploadButton').click()");
  await waitFor(() => evaluate(cdp, "!document.querySelector('#intakeStagedBox').hidden"), 8000, "staged 201");
  assert.match(await evaluate(cdp, "document.querySelector('#intakeUploadStatus').textContent"), /显式模拟暂存成功（HTTP 201）：staged:upload/);
  assert.equal(cdp.responses.some((r) => r.url.includes("/api/video-uploads")), false, "显式模拟不发出真实上传网络请求");
  assert.match(await evaluate(cdp, "document.querySelector('#intakeStagedBox').textContent"), /sourceRef=staged:upload/);

  await evaluate(cdp, `
    document.querySelector('#intakeMetaTitle').value = 'Cinema tour';
    document.querySelector('#intakeImportForm').requestSubmit();
  `);
  await waitFor(() => evaluate(cdp, "document.querySelectorAll('#intakeVideoList .video-card').length === 1"), 8000, "auto intake card");
  const prodVideoId = await evaluate(cdp, "document.querySelector('#intakeVideoList .video-card strong').textContent.split(' ')[0]");
  const firstCard = await evaluate(cdp, "document.querySelector('#intakeVideoList .video-card').textContent");
  assert.match(firstCard, /待复核 pending/);
  assert.match(firstCard, /未知行业/);
  assert.match(firstCard, /低置信/);
  assert.equal(await evaluate(cdp, "document.querySelector('#intakeReviewSubmit').disabled"), true, "未知行业禁止批准");

  await evaluate(cdp, `
    document.querySelector('#intakeCorrectionSearch').value = 'hot_pot';
    document.querySelector('#intakeCorrectionSearch').dispatchEvent(new Event('input'));
    document.querySelector('#intakeCorrectionResults input[data-tag-id]').click();
    document.querySelector('#intakeCorrectionSearch').value = '洗浴中心';
    document.querySelector('#intakeCorrectionSearch').dispatchEvent(new Event('input'));
    document.querySelectorAll('#intakeCorrectionResults input[data-tag-id]')[0].click();
    document.querySelector('#intakeCorrConfidence').value = '0.65';
    document.querySelector('#intakeCorrectionReason').value = 'verified signage and lobby';
    document.querySelector('#intakeCorrectionForm').requestSubmit();
  `);
  await waitFor(() => evaluate(cdp, "document.querySelector('#intakeCurrentRevision').textContent.includes('r2')"), 8000, "correction r2");
  const history = await evaluate(cdp, "document.querySelector('#intakeHistoryList').textContent");
  assert.match(history, /标签纠正/);
  assert.match(history, /新增行业：火锅烤肉 · 火锅、洗浴汤泉 · 洗浴中心/);
  assert.equal(await evaluate(cdp, "document.querySelector('#intakeReviewVerifyRow').hidden"), false, "低置信须显示人工核证勾选框");
  await evaluate(cdp, `
    document.querySelector('#intakeReviewVerify').checked = true;
    document.querySelector('#intakeReviewReason').value = 'operator attempt';
    document.querySelector('#intakeReviewReason').dispatchEvent(new Event('input'));
    document.querySelector('#intakeReviewVerify').dispatchEvent(new Event('change'));
  `);
  await waitFor(() => evaluate(cdp, "!document.querySelector('#intakeReviewSubmit').disabled"), 5000, "review form valid");
  await evaluate(cdp, "document.querySelector('#intakeReviewForm').requestSubmit()");
  await waitFor(() => evaluate(cdp, "document.querySelector('#intakeReviewStatus').textContent.includes('403')"), 8000, "operator review 403");
  await shot(cdp, "fe07-mock-review-history.png", "#intakeDetailPanel");

  await switchIdentity(cdp, "reviewer");
  await evaluate(cdp, `
    document.querySelector('#intakeLoadId').value = ${JSON.stringify(prodVideoId)};
    document.querySelector('#intakeLoadForm').requestSubmit();
  `);
  await waitFor(() => evaluate(cdp, "document.querySelector('#intakeDetailBadges').textContent.includes('pending')"), 8000, "reviewer loaded pending video");
  await evaluate(cdp, `
    document.querySelector('#intakeReviewVerify').checked = true;
    document.querySelector('#intakeReviewReason').value = 'checked frames and mixed industries';
    document.querySelector('#intakeReviewReason').dispatchEvent(new Event('input'));
    document.querySelector('#intakeReviewVerify').dispatchEvent(new Event('change'));
  `);
  await waitFor(() => evaluate(cdp, "!document.querySelector('#intakeReviewSubmit').disabled"), 5000, "reviewer approve enabled");
  await evaluate(cdp, "document.querySelector('#intakeReviewForm').requestSubmit()");
  await waitFor(() => evaluate(cdp, "document.querySelector('#intakeCurrentRevision').textContent.includes('r3')"), 8000, "approved r3");
  assert.match(await evaluate(cdp, "document.querySelector('#intakeDetailBadges').textContent"), /复核状态：approved/);

  await switchIdentity(cdp, "operator");
  await pullSources(cdp);
  await evaluate(cdp, `
    document.querySelector('#intakeSourceSelect').value = 'grant-manual-ref';
    document.querySelector('#intakeSourceSelect').dispatchEvent(new Event('change'));
  `);
  assert.equal(await evaluate(cdp, "document.querySelector('#intakeReferenceWarning').hidden"), false, "参考用途显著警示");
  await setFiles(cdp, "#intakeVideoFile", [refMp4Path]);
  await waitFor(() => evaluate(cdp, "!document.querySelector('#intakeUploadButton').disabled"), 8000, "ref upload ready");
  await evaluate(cdp, "document.querySelector('#intakeUploadButton').click()");
  await waitFor(() => evaluate(cdp, "!document.querySelector('#intakeSubmit').disabled"), 8000, "ref staged");
  await evaluate(cdp, "document.querySelector('#intakeImportForm').requestSubmit()");
  await waitFor(() => evaluate(cdp, "document.querySelectorAll('#intakeVideoList .video-card').length === 2"), 8000, "reference video added");
  const refVideoId = await evaluate(cdp, "document.querySelector('#intakeVideoList .video-card strong').textContent.split(' ')[0]");
  await evaluate(cdp, `
    document.querySelector('#intakeCorrectionSearch').value = '洗浴中心';
    document.querySelector('#intakeCorrectionSearch').dispatchEvent(new Event('input'));
    document.querySelector('#intakeCorrectionResults input[data-tag-id]').click();
    document.querySelector('#intakeCorrConfidence').value = '0.95';
    document.querySelector('#intakeCorrectionReason').value = 'reference bathhouse clip';
    document.querySelector('#intakeCorrectionForm').requestSubmit();
  `);
  await waitFor(() => evaluate(cdp, "document.querySelector('#intakeCurrentRevision').textContent.includes('r2')"), 8000, "ref corrected");

  await switchIdentity(cdp, "reviewer");
  await evaluate(cdp, `
    document.querySelector('#intakeLoadId').value = ${JSON.stringify(refVideoId)};
    document.querySelector('#intakeLoadForm').requestSubmit();
  `);
  await waitFor(() => evaluate(cdp, "document.querySelector('#intakeDetailBadges').textContent.includes('pending')"), 8000, "reviewer loaded ref video");
  await evaluate(cdp, `
    document.querySelector('#intakeReviewReason').value = 'reference only approved';
    document.querySelector('#intakeReviewForm').requestSubmit();
  `);
  await waitFor(() => evaluate(cdp, "document.querySelector('#intakeCurrentRevision').textContent.includes('r3')"), 8000, "ref approved");
  assert.match(await evaluate(cdp, "document.querySelector('#intakeGateBox').textContent"), /参考用途（reference）素材禁止进入生成或入批/);

  await switchIdentity(cdp, "employee");
  await evaluate(cdp, "document.querySelector('#tabProduction').click()");
  await evaluate(cdp, `
    document.querySelector('#shopName').value = '模拟滨江火锅店';
    document.querySelector('#industrySearch').value = 'hot_pot';
    document.querySelector('#industrySearch').dispatchEvent(new Event('input'));
    document.querySelector('#shopForm').requestSubmit();
  `);
  await waitFor(() => evaluate(cdp, "document.querySelector('#shopSummary').textContent.includes('模拟滨江火锅店')"), 8000, "mock shop A");
  await setFiles(cdp, "#photoFile", [path.join(WEB_ROOT, "tests", "fixtures", "pot.png")]);
  await evaluate(cdp, "document.querySelector('#rightsConfirm').click()");
  await waitFor(() => evaluate(cdp, "!document.querySelector('#uploadSubmit').disabled"), 5000, "photo ready");
  await evaluate(cdp, "document.querySelector('#uploadForm').requestSubmit()");
  await waitFor(() => evaluate(cdp, "document.querySelector('#photoCount').textContent === '(1)'"), 8000, "photo uploaded");

  await evaluate(cdp, "document.querySelector('#tabIntake').click()");
  await evaluate(cdp, "document.querySelector('#intakeMatchButton').click()");
  await waitFor(() => evaluate(cdp, "document.querySelectorAll('#intakeMatchResult .match-hit').length === 1"), 8000, "shop A match excludes reference");
  const shopAHit = await evaluate(cdp, "document.querySelector('#intakeMatchResult').textContent");
  assert.ok(shopAHit.includes(prodVideoId), "仅命中已批准生产视频，参考用途视频被排除");
  assert.match(shopAHit, /仅作适配参考，不授予生成权或付款权限/);
  await shot(cdp, "fe07-mock-matched.png", "#intakeMatchSection");

  await evaluate(cdp, "document.querySelector('#tabProduction').click()");
  await evaluate(cdp, "document.querySelector('#resetShopButton').click()");
  await evaluate(cdp, `
    document.querySelector('#shopName').value = '模拟奶茶B店';
    document.querySelector('#industrySearch').value = '奶茶店';
    document.querySelector('#industrySearch').dispatchEvent(new Event('input'));
    document.querySelector('#shopForm').requestSubmit();
  `);
  await waitFor(() => evaluate(cdp, "document.querySelector('#shopSummary').textContent.includes('模拟奶茶B店')"), 8000, "mock shop B");
  await evaluate(cdp, "document.querySelector('#tabIntake').click()");
  assert.match(await evaluate(cdp, "document.querySelector('#intakeShopContext').textContent"), /模拟奶茶B店/);
  assert.equal(await evaluate(cdp, "document.querySelector('#intakeMatchResult').textContent"), "", "切店后旧匹配结果清空");
  await evaluate(cdp, "document.querySelector('#tabProduction').click()");
  await setFiles(cdp, "#photoFile", [path.join(WEB_ROOT, "tests", "fixtures", "dish.png")]);
  await evaluate(cdp, "document.querySelector('#rightsConfirm').click()");
  await waitFor(() => evaluate(cdp, "!document.querySelector('#uploadSubmit').disabled"), 5000, "shop B photo ready");
  await evaluate(cdp, "document.querySelector('#uploadForm').requestSubmit()");
  await waitFor(() => evaluate(cdp, "document.querySelector('#photoCount').textContent === '(1)'"), 8000, "shop B photo uploaded");
  await evaluate(cdp, "document.querySelector('#tabIntake').click()");
  await waitFor(() => evaluate(cdp, "document.querySelectorAll('#intakeMatchAssets input[type=checkbox]:checked').length > 0"), 8000, "shop B assets loaded");
  await evaluate(cdp, "document.querySelector('#intakeMatchButton').click()");
  await waitFor(() => evaluate(cdp, "document.querySelector('#intakeMatchResult .alert-warning') !== null"), 8000, "no_match box on shop B");
  const noMatch = await evaluate(cdp, "document.querySelector('#intakeMatchResult').textContent");
  assert.match(noMatch, /无匹配（no_match）/);
  assert.match(noMatch, /参考用途（reference）素材禁止进入生成或入批/);
  assert.match(noMatch, /行业与当前门店不符/);
  assert.deepEqual(cdp.exceptions, [], "no uncaught page exceptions in mock mode");
  await shot(cdp, "fe07-mock-no-match-store-isolation.png", "#intakeMatchSection");
  console.log("PASS [模拟实测] ?mock=1 三角色(shop_member 403 / operator 上传入库纠错禁审批 / reviewer 审批 / employee 建档匹配)、模拟 POST /api/video-uploads 暂存、省略 labels 自动标注、低置信标黄、多选纠正、按店 matched 与参考用途/跨行业 no_match、跨店隔离");
}

async function main() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "shopflow-fe07-browser-"));
  let backend;
  let cdp;
  try {
    const mp4Path = path.join(tmp, "synthetic-clip.mp4");
    const refMp4Path = path.join(tmp, "synthetic-ref-clip.mp4");
    execFileSync("python", ["-B", "-c",
      `import sys; from pathlib import Path; sys.path.insert(0, r"${path.join(REPO_ROOT, "tests", "integration")}"); import media; media.generate(Path(r"${mp4Path}"), duration=1, size="360x640"); media.generate(Path(r"${refMp4Path}"), duration=2, size="360x640")`],
      { cwd: REPO_ROOT, stdio: "pipe" });
    backend = startRealBackend(path.join(tmp, "data"));
    const base = await backend.ready;
    cdp = await launchChrome(path.join(tmp, "chrome-profile"));
    await runReal(cdp, base, mp4Path);
    await runMock(cdp, base, mp4Path, refMp4Path);
    console.log("ALL FE07 BROWSER CHECKS PASSED (real backend + explicit ?mock=1)");
  } finally {
    try { cdp?.ws.close(); } catch {}
    if (cdp?.proc && !cdp.proc.killed) cdp.proc.kill();
    if (backend?.proc && !backend.proc.killed) backend.proc.kill();
    await new Promise((r) => setTimeout(r, 400));
    fs.rmSync(tmp, { recursive: true, force: true });
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
