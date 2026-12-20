import { createApiClient, newIdempotencyKey } from "./api.js";
import {
  DEFAULT_SHOP_CATEGORY,
  describeApiError,
  toIndustry,
  validateImageFileMeta,
} from "./contract.js";
import { mountSyntheticVideoPlaceholder, syntheticCoverDataUrl } from "./placeholder.js";
import { canonicalJson, computeParamsHash, sha256Bytes } from "./sha256.js";
import {
  PHOTO_CATEGORIES,
  buildParams,
  defaultBindingsForMatch,
  evaluateConfirmGate,
  evaluateTemplate,
  formatMs,
  getCategory,
  getSlotOptions,
  inferSlotCategory,
  slotLabel,
} from "./slots.js";
import { createStore } from "./store.js";

const $ = (id) => document.getElementById(id);
const store = createStore(window);
const api = createApiClient(() => ({
  tenant: state.settings.tenant,
  token: state.settings.token,
}));

const objectUrls = new Set();
let pendingFile = null;
let recommendSeq = 0;
let previewSeq = 0;
let previewTimer = 0;
let disposeSynthetic = null;

const state = {
  settings: store.getSettings(),
  shop: null,
  shopLoading: false,
  photos: [],
  uploads: [],
  matches: [],
  recommendLoading: false,
  recommendTrace: "",
  recommendWarnings: [],
  selectedKey: "",
  bindings: [],
  itemByKey: {},
  revisionByItem: {},
  preview: null,
  previewSnapshot: null,
  previewDirty: false,
  previewLoading: false,
  playback: null,
  playbackLoading: false,
  confirming: false,
  confirmation: null,
  videoMode: "server",
  videoStatus: "idle",
  videoError: null,
  mockBackend: false,
};

function matchKey(match) {
  return `${match.originalId}@${match.templateVersion}`;
}

function selectedMatch() {
  return state.matches.find((match) => matchKey(match) === state.selectedKey) || null;
}

function makeItemId(shopId, originalId) {
  const input = `${shopId}:${originalId}`;
  let hash = 0;
  for (let i = 0; i < input.length; i += 1) {
    hash = (Math.imul(hash, 31) + input.charCodeAt(i)) >>> 0;
  }
  return `item-${hash.toString(36)}`;
}

function announce(message) {
  $("liveRegion").textContent = message;
}

function trackObjectUrl(url) {
  if (url) objectUrls.add(url);
  return url;
}

function releaseObjectUrls() {
  for (const url of objectUrls) URL.revokeObjectURL(url);
  objectUrls.clear();
}

function readFileAsDataUrl(file) {
  return new Promise((resolve) => {
    if (file.size > 1024 * 1024) {
      resolve("");
      return;
    }
    const reader = new FileReader();
    reader.onload = () => resolve(typeof reader.result === "string" ? reader.result : "");
    reader.onerror = () => resolve("");
    reader.readAsDataURL(file);
  });
}

function readImageDimensions(file) {
  if (typeof createImageBitmap === "function") {
    return createImageBitmap(file)
      .then((bitmap) => {
        const dims = { width: bitmap.width, height: bitmap.height };
        bitmap.close();
        return dims;
      })
      .catch(() => ({ width: 0, height: 0 }));
  }
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      const dims = { width: img.naturalWidth, height: img.naturalHeight };
      URL.revokeObjectURL(url);
      resolve(dims);
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      resolve({ width: 0, height: 0 });
    };
    img.src = url;
  });
}

function showAlert(prefix, error, retryFn) {
  const box = $(`${prefix}Error`);
  if (!box) return;
  if (!error) {
    box.hidden = true;
    if (prefix === "global") box.dataset.retry = "";
    return;
  }
  const info = describeApiError(error);
  $(`${prefix}ErrorTitle`).textContent = info.title;
  $(`${prefix}ErrorMessage`).textContent = info.message;
  $(`${prefix}ErrorTrace`).textContent = [
    info.code ? `错误码：${info.code}` : "",
    info.trace ? `trace：${info.trace}` : "",
    error?.path ? `路径：${error.path}` : "",
  ].filter(Boolean).join(" · ");
  if ([401, 403].includes(error?.status)) {
    $(`${prefix}ErrorMessage`).textContent += " 可在右上角「接口与授权设置」检查租户与令牌后重试。";
  }
  const retryButton = $(`${prefix}Retry`);
  if (retryButton) {
    retryButton.hidden = typeof retryFn !== "function";
    if (typeof retryFn === "function") {
      retryButton.onclick = () => {
        box.hidden = true;
        retryFn();
      };
    }
  }
  box.hidden = false;
}

function setMockFlag(mock) {
  if (mock) state.mockBackend = true;
  renderEnvBadge();
}

function renderEnvBadge() {
  const badge = $("envBadge");
  if (state.mockBackend) {
    badge.textContent = "本地合成接口（测试数据）";
    badge.className = "pill pill-warning";
  } else {
    badge.textContent = "同源接口";
    badge.className = "pill pill-info";
  }
}

function renderStepper() {
  const hasShop = Boolean(state.shop);
  const hasPhotos = state.photos.length > 0;
  $("stepShop").className = hasShop ? "is-done" : "is-active";
  $("stepPhotos").className = hasShop ? (hasPhotos ? "is-done" : "is-active") : "";
  $("stepTemplate").className = hasPhotos ? "is-active" : "";
}

function renderShop() {
  const shop = state.shop;
  $("shopBadge").textContent = shop ? `${shop.name}（${shop.id}）` : "未建档";
  $("shopBadge").className = shop ? "pill pill-success" : "pill pill-neutral";
  $("shopForm").hidden = Boolean(shop) || state.shopLoading;
  $("shopActions").hidden = !shop;
  $("shopSummary").hidden = !shop;
  if (shop) {
    $("shopSummary").replaceChildren();
    const line = document.createElement("div");
    line.innerHTML = `<strong>${escapeHtml(shop.name)}</strong> · 品类：火锅（${escapeHtml(shop.category)}） · 门店 ID：<code>${escapeHtml(shop.id)}</code>`;
    const hint = document.createElement("div");
    hint.className = "muted small";
    hint.textContent = `tenant=${state.settings.tenant} · store=${shop.id}（/v1 接口按契约使用 tenant + store 作用域）`;
    $("shopSummary").append(line, hint);
  }
  $("shopSubmit").disabled = state.shopLoading;
  $("shopSubmit").textContent = state.shopLoading ? "处理中…" : "创建门店档案";
}

function renderPrecheck() {
  const box = $("filePrecheck");
  box.replaceChildren();
  if (!pendingFile) {
    box.textContent = "尚未选择文件。";
    $("uploadSubmit").disabled = true;
    return;
  }
  const { file, width, height, sha256, check, previewUrl } = pendingFile;
  if (previewUrl) {
    const img = document.createElement("img");
    img.src = previewUrl;
    img.alt = "待上传预览";
    box.append(img);
  }
  const meta = document.createElement("div");
  meta.textContent = `${file.name} · ${(file.size / 1024).toFixed(1)} KiB · ${width || "?"}×${height || "?"} · SHA256 ${sha256.slice(0, 12)}…`;
  box.append(meta);
  for (const message of check.errors) {
    const p = document.createElement("div");
    p.className = "form-error";
    p.style.margin = "0";
    p.textContent = `不通过：${message}`;
    box.append(p);
  }
  for (const message of check.warnings) {
    const p = document.createElement("div");
    p.style.color = "var(--warning)";
    p.textContent = `警告：${message}`;
    box.append(p);
  }
  if (check.ok) {
    const p = document.createElement("div");
    p.style.color = "var(--success)";
    p.textContent = "客户端预检通过，可发起上传。";
    box.append(p);
  }
  $("uploadSubmit").disabled = !check.ok || !$("rightsConfirm").checked || !state.shop;
}

function renderPhotos() {
  const list = $("photoList");
  list.replaceChildren();
  $("photoCount").textContent = `(${state.photos.length})`;
  if (state.photos.length === 0 && state.uploads.length === 0) {
    const empty = document.createElement("p");
    empty.className = "muted small";
    empty.textContent = "暂无素材。建议先上传「菜品商品」和「门店招牌」照片。";
    list.append(empty);
    return;
  }

  for (const upload of state.uploads) {
    const item = document.createElement("div");
    item.className = "photo-item";
    const thumb = document.createElement("div");
    thumb.className = "photo-thumb";
    const info = document.createElement("div");
    info.className = "photo-info";
    const title = document.createElement("div");
    title.className = "photo-name";
    title.textContent = upload.name;
    const pill = document.createElement("span");
    if (upload.status === "uploading") {
      pill.className = "pill pill-info";
      pill.textContent = "上传中…";
    } else if (upload.status === "invalid") {
      pill.className = "pill pill-error";
      pill.textContent = "不通过";
    } else {
      pill.className = "pill pill-error";
      pill.textContent = "服务错误";
    }
    const cat = document.createElement("span");
    cat.className = "muted";
    cat.textContent = getCategory(upload.category).label;
    info.append(title, pill, cat);
    if (upload.error) {
      const err = document.createElement("div");
      err.className = "form-error";
      err.style.margin = "0";
      err.textContent = describeApiError(upload.error).message;
      info.append(err);
    }
    if (upload.status !== "uploading") {
      const retry = document.createElement("button");
      retry.type = "button";
      retry.className = "btn btn-small";
      retry.textContent = "重试上传";
      retry.onclick = () => performUpload(upload);
      info.append(retry);
    }
    item.append(thumb, info);
    list.append(item);
  }

  for (const photo of state.photos) {
    const item = document.createElement("div");
    item.className = "photo-item";
    const img = document.createElement("img");
    img.className = "photo-thumb";
    img.alt = photo.name;
    img.src = photo.previewDataUrl || photo.objectUrl || syntheticCoverDataUrl({ originalId: "照片" });
    const info = document.createElement("div");
    info.className = "photo-info";
    const title = document.createElement("div");
    title.className = "photo-name";
    title.textContent = photo.name;
    title.title = photo.name;
    const badges = document.createElement("div");
    badges.className = "row-actions";
    const catPill = document.createElement("span");
    catPill.className = "pill pill-neutral";
    catPill.textContent = getCategory(photo.category).label;
    const val = photo.validation || { status: "passed", reasons: [], warnings: [] };
    const valPill = document.createElement("span");
    valPill.className = val.status === "failed" ? "pill pill-error" : val.status === "warning" ? "pill pill-warning" : "pill pill-success";
    valPill.textContent = val.status === "failed" ? "不通过" : val.status === "warning" ? "警告" : "通过";
    badges.append(catPill, valPill);
    const hash = document.createElement("code");
    hash.className = "muted";
    hash.textContent = `${photo.assetHash.slice(0, 12)}…`;
    hash.title = photo.assetHash;
    info.append(title, badges, hash);
    const reasons = [...(val.reasons || []), ...(val.warnings || [])];
    if (reasons.length) {
      const ul = document.createElement("ul");
      ul.className = "photo-reasons";
      for (const reason of reasons) {
        const li = document.createElement("li");
        li.textContent = reason;
        ul.append(li);
      }
      info.append(ul);
    }
    item.append(img, info);
    list.append(item);
  }
}

function renderRecommendations() {
  const status = $("recommendStatus");
  const grid = $("templateGrid");
  const canRecommend = Boolean(state.shop) && state.photos.length > 0;
  $("recommendRefresh").disabled = !canRecommend || state.recommendLoading;
  $("recommendRefresh").textContent = state.recommendLoading ? "推荐中…" : "重新推荐";
  grid.replaceChildren();

  if (!state.shop) {
    status.hidden = false;
    status.textContent = "请先完成门店建档。";
    return;
  }
  if (!canRecommend) {
    status.hidden = false;
    status.textContent = "请至少上传 1 张照片以触发模板推荐（无需上传视频）。";
    return;
  }
  if (state.recommendLoading) {
    status.hidden = false;
    status.textContent = "正在根据已上传照片请求模板推荐…";
    return;
  }
  if (state.matches.length === 0) {
    status.hidden = false;
    status.textContent = "暂无匹配模板。可补充菜品或招牌照片后点击「重新推荐」。";
    return;
  }

  status.hidden = state.recommendWarnings.length === 0;
  if (state.recommendWarnings.length > 0) {
    status.textContent = `契约兼容提示：${state.recommendWarnings.join("；")}`;
  }

  for (const match of state.matches) {
    const key = matchKey(match);
    const evaluation = evaluateTemplate(match, state.selectedKey === key ? state.bindings : defaultBindingsForMatch(match, state.photos), state.photos);
    const card = document.createElement("article");
    card.className = `template-card${state.selectedKey === key ? " is-selected" : ""}`;
    card.dataset.templateKey = key;

    const cover = document.createElement("img");
    cover.className = "template-cover";
    cover.alt = `${match.originalId} 封面（测试占位）`;
    cover.src = match.cover || syntheticCoverDataUrl(match);

    const body = document.createElement("div");
    body.className = "template-body";
    const title = document.createElement("div");
    title.className = "template-title";
    title.textContent = match.title || `原片 ${match.originalId}`;
    const sub = document.createElement("div");
    sub.className = "muted small";
    sub.textContent = `模板 ${match.templateVersion} · 原片 v${match.originalVersion} · ${match.reason}`;
    body.append(title, sub);

    const badges = document.createElement("div");
    badges.className = "row-actions";
    const confirmPill = document.createElement("span");
    if (!match.original) {
      confirmPill.className = "pill pill-warning";
      confirmPill.textContent = "暂无视频（模板未提供原片）";
    } else if (evaluation.slotsReady) {
      confirmPill.className = "pill pill-success";
      confirmPill.textContent = "必选项已齐 · 可进入确认";
    } else {
      confirmPill.className = "pill pill-error";
      confirmPill.textContent = `缺 ${evaluation.requiredMissing.length} 项必选`;
    }
    badges.append(confirmPill);
    body.append(badges);

    const chips = document.createElement("div");
    chips.className = "slot-chips";
    for (const slotEval of evaluation.evaluations) {
      const slot = match.slots.find((item) => item.slot === slotEval.slot);
      const chip = document.createElement("span");
      chip.className = slotEval.ok ? "slot-chip" : slot.required ? "slot-chip is-missing" : "slot-chip is-optional";
      chip.textContent = `${slot.required ? "" : "可选·"}${slotEval.ok ? "✓ " : ""}${slotEval.label} ${formatMs(slot.startMs)}–${formatMs(slot.endMs)}`;
      chips.append(chip);
    }
    body.append(chips);

    if (evaluation.requiredMissing.length > 0) {
      const ul = document.createElement("ul");
      ul.className = "reason-list";
      for (const missing of evaluation.requiredMissing) {
        const li = document.createElement("li");
        li.textContent = missing.reason;
        ul.append(li);
      }
      body.append(ul);
    }
    if (evaluation.optionalMissing.length > 0) {
      const ul = document.createElement("ul");
      ul.className = "reason-list is-optional";
      for (const missing of evaluation.optionalMissing) {
        const li = document.createElement("li");
        li.textContent = `可选项${missing.reason}`;
        ul.append(li);
      }
      body.append(ul);
    }

    const selectButton = document.createElement("button");
    selectButton.type = "button";
    selectButton.className = state.selectedKey === key ? "btn btn-small" : "btn btn-small btn-primary";
    selectButton.textContent = state.selectedKey === key ? "已选择（查看下方预览）" : "选择模板";
    selectButton.onclick = () => selectTemplate(key, { scroll: true });
    body.append(selectButton);
    card.append(cover, body);
    grid.append(card);
  }
}

function currentVideoSrc() {
  const match = selectedMatch();
  if (!match) return "";
  return state.preview?.original || match.original || "";
}

function stopSynthetic() {
  if (disposeSynthetic) {
    disposeSynthetic();
    disposeSynthetic = null;
  }
}

function renderVideo() {
  const video = $("originalVideo");
  const box = $("videoState");
  const match = selectedMatch();
  if (!match) return;
  const src = currentVideoSrc();

  if (state.videoMode === "synthetic") {
    video.hidden = true;
    video.pause();
    if (!disposeSynthetic) {
      box.hidden = false;
      disposeSynthetic = mountSyntheticVideoPlaceholder(box);
    }
    $("syntheticVideoButton").textContent = "返回模板原片";
    return;
  }

  stopSynthetic();
  $("syntheticVideoButton").textContent = "查看本地测试占位画面";
  if (!src) {
    video.hidden = true;
    video.removeAttribute("src");
    box.hidden = false;
    box.className = "video-placeholder is-empty";
    box.innerHTML = '<div class="placeholder-badge">暂无视频（模板未提供原片）</div><p>该模板未返回 original 视频地址，仍可查看时间轴与槽位缺项，但无法获取播放凭证进行确认。</p>';
    return;
  }

  box.hidden = true;
  video.hidden = false;
  if (state.videoStatus === "error") {
    video.hidden = true;
    box.hidden = false;
    box.className = "video-placeholder is-error";
    box.replaceChildren();
    const badge = document.createElement("div");
    badge.className = "placeholder-badge";
    badge.textContent = "服务错误";
    const text = document.createElement("p");
    text.textContent = state.videoError?.message || "原片加载失败，请重试。";
    const retry = document.createElement("button");
    retry.type = "button";
    retry.className = "btn btn-small";
    retry.textContent = "重试加载原片";
    retry.onclick = () => setupVideo(true);
    box.append(badge, text, retry);
  }
}

function renderPlaybackStatus() {
  const el = $("playbackStatus");
  const video = $("originalVideo");
  if (state.videoMode === "synthetic") {
    el.textContent = "当前为本地合成测试占位画面，不会向服务端申领真实播放凭证。";
    return;
  }
  if (state.playbackLoading) {
    el.textContent = "完整播放结束，正在向服务端申请播放凭证…";
    return;
  }
  if (state.playback?.playbackEvent) {
    const expiry = state.playback.expiresMs ? `，有效期至 ${new Date(state.playback.expiresMs).toLocaleTimeString()}` : "";
    el.textContent = `已获取当前版本（r${state.playback.revision}）完整播放凭证${expiry}。`;
    return;
  }
  if (state.videoStatus === "empty") {
    el.textContent = "暂无视频原片，无法完成播放核验与确认。";
    return;
  }
  if (state.previewDirty || state.previewLoading) {
    el.textContent = "槽位或快照变更后，需重新完整播放当前版本原片。";
    return;
  }
  if (video.duration && Number.isFinite(video.duration)) {
    const pct = Math.min(100, Math.round((video.currentTime / video.duration) * 100));
    el.textContent = `原片时长 ${video.duration.toFixed(1)}s · 本次播放进度 ${pct}%（完整播完后自动申领凭证）`;
    return;
  }
  el.textContent = "完整播放原片后，将自动向服务端申请播放凭证。";
}

function renderStudio() {
  const section = $("studioSection");
  const match = selectedMatch();
  section.hidden = !match;
  if (!match) return;

  const item = state.itemByKey[state.selectedKey] || "";
  $("studioSubtitle").textContent = `${match.title || match.originalId} · 模板 ${match.templateVersion} · 原片 v${match.originalVersion}`;
  const meta = $("previewMeta");
  meta.replaceChildren();
  const tags = [
    `item: ${item}`,
    state.preview ? `revision: r${state.preview.revision}` : "revision: 待创建",
    state.preview ? `confirmable: ${state.preview.confirmable}` : "",
    state.preview?.missingSlots?.length ? `服务端缺项: ${state.preview.missingSlots.join("、")}` : "",
    state.preview?.trace ? `trace: ${state.preview.trace}` : "",
    match.sourceHash ? `sourceHash: ${match.sourceHash.slice(0, 12)}` : "sourceHash: 未提供",
  ].filter(Boolean);
  for (const text of tags) {
    const pill = document.createElement("span");
    pill.className = "pill pill-neutral";
    pill.textContent = text;
    meta.append(pill);
  }

  const duration = Math.max(1000, ...match.slots.map((slot) => slot.endMs));
  const evaluation = evaluateTemplate(match, state.bindings, state.photos);
  const timeline = $("timelineBar");
  timeline.replaceChildren();
  for (const slot of match.slots) {
    const slotEval = evaluation.evaluations.find((entry) => entry.slot === slot.slot);
    const seg = document.createElement("button");
    seg.type = "button";
    seg.className = `timeline-segment${slotEval.ok ? "" : slot.required ? " is-missing" : " is-optional"}`;
    seg.style.left = `${(slot.startMs / duration) * 100}%`;
    seg.style.width = `${Math.max(4, ((slot.endMs - slot.startMs) / duration) * 100)}%`;
    seg.textContent = `${slotLabel(slot)} ${formatMs(slot.startMs)}–${formatMs(slot.endMs)}`;
    seg.title = `${slot.slot}: ${slotEval.ok ? "已满足" : slotEval.reason}`;
    seg.onclick = () => $(`slot-card-${CSS.escape(slot.slot)}`)?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    timeline.append(seg);
  }
  const labels = $("timelineLabels");
  labels.innerHTML = `<span>0.0s</span><span>总时长 ${formatMs(duration)}（左闭右开区间，单位 ms）</span>`;

  const slotList = $("slotList");
  slotList.replaceChildren();
  for (const slot of match.slots) {
    const slotEval = evaluation.evaluations.find((entry) => entry.slot === slot.slot);
    const options = getSlotOptions(slot, state.photos);
    const boundHash = state.bindings.find((binding) => binding.slot === slot.slot)?.assetHash || "";
    const card = document.createElement("div");
    card.className = `slot-card${slotEval.ok ? "" : " is-missing"}`;
    card.id = `slot-card-${slot.slot}`;

    const head = document.createElement("div");
    head.className = "slot-head";
    const name = document.createElement("strong");
    name.textContent = `${slotLabel(slot)}（${slot.slot}）`;
    const badges = document.createElement("div");
    badges.className = "row-actions";
    const reqPill = document.createElement("span");
    reqPill.className = slot.required ? "pill pill-error" : "pill pill-neutral";
    reqPill.textContent = slot.required ? "必选" : "可选";
    const statePill = document.createElement("span");
    statePill.className = slotEval.ok ? "pill pill-success" : slot.required ? "pill pill-error" : "pill pill-warning";
    statePill.textContent = slotEval.ok ? "已满足" : "缺项";
    badges.append(reqPill, statePill);
    head.append(name, badges);

    const time = document.createElement("div");
    time.className = "muted small";
    time.textContent = `${formatMs(slot.startMs)} – ${formatMs(slot.endMs)} (${slot.startMs}–${slot.endMs}ms)${slot.aspectRatio ? ` · 比例 ${slot.aspectRatio}` : ""}`;

    const controls = document.createElement("div");
    controls.className = "slot-controls";
    const selectLabel = document.createElement("label");
    selectLabel.textContent = boundHash ? "槽位照片（可换选）" : "选择已上传照片";
    const select = document.createElement("select");
    select.dataset.slot = slot.slot;
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = options.length ? "— 请选择照片 —" : "暂无可选照片，请点击右侧增选";
    select.append(placeholder);
    for (const option of options) {
      const opt = document.createElement("option");
      opt.value = option.assetHash;
      opt.textContent = `${option.name} · ${getCategory(option.category).label}${option.source === "server" ? "（服务端候选）" : ""}`;
      opt.selected = option.assetHash === boundHash;
      select.append(opt);
    }
    if (boundHash && !options.some((option) => option.assetHash === boundHash)) {
      const stale = document.createElement("option");
      stale.value = boundHash;
      stale.textContent = `已失效素材 ${boundHash.slice(0, 8)}…`;
      stale.selected = true;
      select.append(stale);
    }
    selectLabel.append(select);

    const addLabel = document.createElement("label");
    addLabel.className = "btn btn-small";
    addLabel.style.textAlign = "center";
    addLabel.textContent = "增选照片";
    const addInput = document.createElement("input");
    addInput.type = "file";
    addInput.accept = "image/jpeg,image/png";
    addInput.hidden = true;
    addInput.dataset.slot = slot.slot;
    addInput.dataset.category = inferSlotCategory(slot) || "other";
    addLabel.append(addInput);
    controls.append(selectLabel, addLabel);

    card.append(head, time, controls);
    if (!slotEval.ok) {
      const reason = document.createElement("p");
      reason.className = "slot-reason";
      reason.textContent = slotEval.reason;
      card.append(reason);
    }

    const currentBinding = state.bindings.find((binding) => binding.slot === slot.slot);
    if (currentBinding) {
      const cropRow = document.createElement("div");
      cropRow.className = "crop-row";
      cropRow.textContent = "归一化裁剪 x,y,w,h：";
      const cropInput = document.createElement("input");
      cropInput.value = currentBinding.crop || "0,0,1,1";
      cropInput.dataset.cropSlot = slot.slot;
      cropInput.setAttribute("aria-label", `${slotLabel(slot)} 裁剪参数`);
      cropRow.append(cropInput);
      card.append(cropRow);
    }
    slotList.append(card);
  }

  const gate = evaluateConfirmGate({
    shopReady: Boolean(state.shop),
    template: match,
    bindings: state.bindings,
    photos: state.photos,
    preview: state.preview,
    previewDirty: state.previewDirty || state.previewLoading,
    playback: state.playback,
    busy: state.confirming || state.playbackLoading,
  });

  const summary = $("missingSummary");
  if (evaluation.requiredMissing.length > 0) {
    summary.className = "missing-summary is-missing";
    summary.textContent = evaluation.missingText;
  } else if (!match.original) {
    summary.className = "missing-summary is-missing";
    summary.textContent = "暂无视频（模板未提供原片），无法完成确认";
  } else {
    summary.className = "missing-summary is-ready";
    summary.textContent = `必选槽位已全部满足（${evaluation.requiredSatisfied}/${evaluation.requiredTotal}）`;
  }

  const reasons = $("gateReasons");
  reasons.replaceChildren();
  for (const reason of gate.reasons) {
    const li = document.createElement("li");
    li.textContent = reason;
    reasons.append(li);
  }

  const confirmButton = $("confirmButton");
  confirmButton.disabled = !gate.allowed;
  confirmButton.textContent = state.confirming
    ? "确认中…"
    : state.confirmation?.templateKey === state.selectedKey && state.confirmation?.revision === state.preview?.revision
      ? "已确认当前版本"
      : "确认模板";

  const result = $("confirmResult");
  if (state.confirmation?.templateKey === state.selectedKey) {
    result.hidden = false;
    result.textContent = `模板已确认（尚未生成视频，不会扣费）。confirmation=${state.confirmation.confirmation} · revision=r${state.confirmation.revision} · trace=${state.confirmation.trace || "无"}`;
  } else {
    result.hidden = true;
  }

  renderVideo();
  renderPlaybackStatus();
}

function renderAll() {
  renderEnvBadge();
  renderStepper();
  renderShop();
  renderPrecheck();
  renderPhotos();
  renderRecommendations();
  renderStudio();
}

function persistDraft() {
  if (!state.shop) return;
  const previous = store.getDraft(state.shop.id);
  store.saveDraft(state.shop.id, {
    selectedKey: state.selectedKey,
    bindings: state.bindings,
    bindingsByKey: {
      ...(previous.bindingsByKey || {}),
      ...(state.selectedKey ? { [state.selectedKey]: state.bindings } : {}),
    },
    previewByKey: {
      ...(previous.previewByKey || {}),
      ...(state.selectedKey && state.preview && state.previewSnapshot
        ? { [state.selectedKey]: { preview: state.preview, snapshot: state.previewSnapshot } }
        : {}),
    },
    confirmationByKey: {
      ...(previous.confirmationByKey || {}),
      ...(state.selectedKey && state.confirmation ? { [state.selectedKey]: state.confirmation } : {}),
    },
    itemByKey: state.itemByKey,
    revisionByItem: state.revisionByItem,
  });
}

function resetWorkspace() {
  stopSynthetic();
  state.photos = [];
  state.uploads = [];
  state.matches = [];
  state.selectedKey = "";
  state.bindings = [];
  state.itemByKey = {};
  state.revisionByItem = {};
  state.preview = null;
  state.previewSnapshot = null;
  state.previewDirty = false;
  state.playback = null;
  state.confirmation = null;
  state.videoStatus = "idle";
  state.videoError = null;
  state.videoMode = "server";
  pendingFile = null;
  $("photoFile").value = "";
  $("originalVideo").pause();
  $("originalVideo").removeAttribute("src");
}

async function loadShop(id, { restoring = false } = {}) {
  state.shopLoading = true;
  showAlert("global", null);
  $("shopError").hidden = true;
  renderShop();
  try {
    const { data, mock } = await api.getShop(id);
    setMockFlag(mock);
    showAlert("global", null);
    state.shop = data;
    store.setShopId(data.id);
    resetWorkspace();
    state.photos = store.getPhotos(data.id).map((photo) => ({ ...photo, objectUrl: "" }));
    const draft = store.getDraft(data.id);
    state.itemByKey = draft.itemByKey || {};
    state.revisionByItem = draft.revisionByItem || {};
    state.selectedKey = draft.selectedKey || "";
    state.bindings = Array.isArray(draft.bindingsByKey?.[state.selectedKey])
      ? draft.bindingsByKey[state.selectedKey]
      : Array.isArray(draft.bindings)
        ? draft.bindings
        : [];
    if (!restoring) announce(`门店 ${data.name} 建档成功`);
    renderAll();
    if (state.photos.length > 0) {
      await loadRecommendations();
    } else if (state.selectedKey) {
      restoreSelectedTemplate(state.selectedKey);
    }
  } catch (error) {
    const info = describeApiError(error);
    if (error?.status === 404) {
      store.setShopId("");
      state.shop = null;
      $("shopError").textContent = "未找到已保存的门店（404），请重新建档。";
      $("shopError").hidden = false;
    } else {
      showAlert("global", error, () => loadShop(id, { restoring }));
      if (!state.shop) {
        $("shopError").textContent = `门店回读失败：${info.message}`;
        $("shopError").hidden = false;
      }
    }
    renderAll();
  } finally {
    state.shopLoading = false;
    renderShop();
  }
}

async function handleCreateShop(event) {
  event.preventDefault();
  const name = $("shopName").value.trim();
  if (!name) {
    $("shopError").textContent = "请填写店名。";
    $("shopError").hidden = false;
    return;
  }
  $("shopError").hidden = true;
  state.shopLoading = true;
  renderShop();
  try {
    const { data, mock } = await api.createShop({ name, category: DEFAULT_SHOP_CATEGORY });
    setMockFlag(mock);
    state.shop = data;
    store.setShopId(data.id);
    resetWorkspace();
    renderAll();
    announce(`门店 ${data.name} 创建成功`);
    $("photoFile").focus();
  } catch (error) {
    const info = describeApiError(error);
    $("shopError").textContent = `${info.title}：${info.message}`;
    $("shopError").hidden = false;
    showAlert("global", error, () => $("shopForm").requestSubmit());
  } finally {
    state.shopLoading = false;
    renderShop();
  }
}

async function handleFileSelect() {
  const file = $("photoFile").files?.[0];
  if (!file) {
    pendingFile = null;
    renderPrecheck();
    return;
  }
  const previewUrl = trackObjectUrl(URL.createObjectURL(file));
  const [dims, buffer] = await Promise.all([readImageDimensions(file), file.arrayBuffer()]);
  const sha256 = sha256Bytes(buffer);
  const check = validateImageFileMeta({ type: file.type, size: file.size, width: dims.width, height: dims.height });
  pendingFile = { file, ...dims, sha256, check, previewUrl };
  renderPrecheck();
}

async function uploadNewPhoto({ file, category, width = 0, height = 0, sha256, idempotencyKey, slotToBind = "" }) {
  if (!state.shop) return null;
  const digest = sha256 || sha256Bytes(await file.arrayBuffer());
  const entry = {
    id: newIdempotencyKey("pending"),
    file,
    category,
    name: file.name,
    size: file.size,
    width,
    height,
    sha256: digest,
    idempotencyKey: idempotencyKey || newIdempotencyKey("upload"),
    status: "uploading",
    error: null,
    slotToBind,
  };
  state.uploads.push(entry);
  renderPhotos();
  return performUpload(entry);
}

async function performUpload(entry) {
  if (!state.shop) return null;
  entry.status = "uploading";
  entry.error = null;
  $("uploadError").hidden = true;
  renderPhotos();
  const expiresMs = Date.now() + state.settings.rightsDays * 86_400_000;
  try {
    const { data, mock } = await api.uploadPhoto({
      tenant: state.settings.tenant,
      store: state.shop.id,
      grant: state.settings.grant,
      expiresMs,
      sha256: entry.sha256,
      size: entry.size,
      file: entry.file,
      idempotencyKey: entry.idempotencyKey,
    });
    setMockFlag(mock);
    const previewDataUrl = await readFileAsDataUrl(entry.file);
    const photo = {
      assetHash: data.assetHash,
      category: entry.category,
      name: entry.name,
      size: entry.size,
      width: entry.width,
      height: entry.height,
      trace: data.trace,
      validation: data.validation,
      previewDataUrl,
      objectUrl: trackObjectUrl(URL.createObjectURL(entry.file)),
    };
    const existingIndex = state.photos.findIndex((item) => item.assetHash === photo.assetHash);
    if (existingIndex >= 0) {
      state.photos[existingIndex] = { ...state.photos[existingIndex], ...photo };
    } else {
      state.photos.push(photo);
    }
    state.uploads = state.uploads.filter((item) => item.id !== entry.id);
    store.savePhotos(state.shop.id, state.photos);
    announce(`照片 ${entry.name} 上传成功`);
    renderAll();
    await loadRecommendations();
    if (entry.slotToBind) {
      bindSlot(entry.slotToBind, photo.assetHash);
    }
    return photo;
  } catch (error) {
    entry.status = error?.status === 422 ? "invalid" : "error";
    entry.error = error;
    renderPhotos();
    if (entry.status === "invalid") {
      $("uploadError").textContent = `不通过：${describeApiError(error).message}`;
    } else {
      $("uploadError").textContent = `上传失败：${describeApiError(error).message}`;
    }
    $("uploadError").hidden = false;
    return null;
  }
}

async function handleUploadSubmit(event) {
  event.preventDefault();
  if (!pendingFile || !state.shop) return;
  if (!$("rightsConfirm").checked) {
    $("uploadError").textContent = "请先确认素材商用授权及人物出镜同意。";
    $("uploadError").hidden = false;
    return;
  }
  if (!pendingFile.check.ok) return;
  const current = pendingFile;
  const photo = await uploadNewPhoto({
    file: current.file,
    category: $("photoCategory").value,
    width: current.width,
    height: current.height,
    sha256: current.sha256,
  });
  if (photo) {
    pendingFile = null;
    $("photoFile").value = "";
    renderPrecheck();
  }
}

async function loadRecommendations() {
  if (!state.shop || state.photos.length === 0) return;
  const seq = ++recommendSeq;
  state.recommendLoading = true;
  renderRecommendations();
  try {
    const { data, mock } = await api.recommend({
      tenant: state.settings.tenant,
      store: state.shop.id,
      photos: state.photos.map((photo) => photo.assetHash),
      industry: toIndustry(state.shop.category),
      idempotencyKey: newIdempotencyKey("recommend"),
    });
    if (seq !== recommendSeq) return;
    setMockFlag(mock);
    showAlert("global", null);
    state.matches = data.matches;
    state.recommendTrace = data.trace;
    state.recommendWarnings = data.warnings;
    if (!selectedMatch() && state.selectedKey) {
      state.selectedKey = "";
      state.preview = null;
      state.previewSnapshot = null;
      state.confirmation = null;
    }
    const match = selectedMatch();
    if (match) {
      restoreSelectedTemplate(state.selectedKey, { fillMissing: true });
    } else {
      renderAll();
    }
  } catch (error) {
    if (seq !== recommendSeq) return;
    showAlert("global", error, loadRecommendations);
  } finally {
    if (seq === recommendSeq) {
      state.recommendLoading = false;
      renderRecommendations();
    }
  }
}

function selectTemplate(key, { scroll = false } = {}) {
  const match = state.matches.find((item) => matchKey(item) === key);
  if (!match || !state.shop) return;
  if (key === state.selectedKey && state.preview && !state.previewDirty) {
    if (scroll) $("studioSection").scrollIntoView({ behavior: "smooth", block: "start" });
    return;
  }
  state.selectedKey = key;
  restoreSelectedTemplate(key);
  if (scroll) {
    $("studioSection").scrollIntoView({ behavior: "smooth", block: "start" });
  }
}

function restoreSelectedTemplate(key, { fillMissing = false } = {}) {
  const match = state.matches.find((item) => matchKey(item) === key);
  if (!match || !state.shop) return;
  const draft = store.getDraft(state.shop.id);
  const savedBindings = Array.isArray(draft.bindingsByKey?.[key])
    ? draft.bindingsByKey[key].filter((binding) => match.slots.some((slot) => slot.slot === binding.slot))
    : defaultBindingsForMatch(match, state.photos);

  if (fillMissing) {
    for (const slot of match.slots) {
      const current = savedBindings.find((binding) => binding.slot === slot.slot);
      const options = getSlotOptions(slot, state.photos);
      const stillValid = current && options.some((option) => option.assetHash === current.assetHash);
      if (!stillValid && options.length > 0) {
        const next = { slot: slot.slot, assetHash: options[0].assetHash, crop: current?.crop || "0,0,1,1" };
        if (current) savedBindings[savedBindings.indexOf(current)] = next;
        else savedBindings.push(next);
      }
    }
  }

  state.bindings = savedBindings;
  if (!state.itemByKey[key]) {
    state.itemByKey[key] = makeItemId(state.shop.id, match.originalId);
  }
  const savedPreview = draft.previewByKey?.[key];
  const savedConfirmation = draft.confirmationByKey?.[key] || null;
  const bindingsUnchanged =
    savedPreview &&
    savedPreview.snapshot?.matchKey === key &&
    canonicalJson(savedPreview.snapshot.bindings) === canonicalJson(state.bindings);

  state.playback = null;
  if (bindingsUnchanged) {
    state.preview = savedPreview.preview;
    state.previewSnapshot = savedPreview.snapshot;
    state.previewDirty = false;
    state.confirmation = savedConfirmation?.revision === state.preview.revision ? savedConfirmation : null;
    setupVideo(false);
    persistDraft();
    renderAll();
    return;
  }

  state.confirmation = null;
  state.preview = null;
  state.previewSnapshot = null;
  state.previewDirty = true;
  setupVideo(false);
  persistDraft();
  renderAll();
  loadPreview();
}

function setupVideo(forceReload = false) {
  stopSynthetic();
  state.videoMode = "server";
  state.videoError = null;
  const video = $("originalVideo");
  const src = currentVideoSrc();
  if (!src) {
    state.videoStatus = "empty";
    video.pause();
    video.removeAttribute("src");
    return;
  }
  if (forceReload || video.dataset.src !== src) {
    video.dataset.src = src;
    state.videoStatus = "loading";
    video.src = src;
    video.load();
  } else if (video.readyState >= 1) {
    state.videoStatus = "ready";
  }
}

async function handleVideoError() {
  if (state.videoMode !== "server") return;
  const src = currentVideoSrc();
  if (!src) {
    state.videoStatus = "empty";
    renderStudio();
    return;
  }
  const probe = await api.probeVideo(src);
  setMockFlag(probe.mock);
  if (!currentVideoSrc() || state.videoMode !== "server") return;
  if ([404, 410, 204].includes(probe.status)) {
    state.videoStatus = "empty";
    state.videoError = null;
  } else {
    state.videoStatus = "error";
    state.videoError = {
      status: probe.status,
      message:
        probe.status === 401 || probe.status === 403
          ? `原片访问被拒绝（HTTP ${probe.status}），请检查登录态或门店授权后重试。`
          : `原片加载失败（${probe.status ? `HTTP ${probe.status}` : "网络或解码错误"}），请重试。`,
    };
  }
  renderStudio();
}

async function requestPlayback() {
  const match = selectedMatch();
  if (!match || !state.preview || state.previewDirty || state.videoMode !== "server") return;
  state.playbackLoading = true;
  showAlert("studio", null);
  renderStudio();
  try {
    const { data, mock } = await api.playback({
      tenant: state.settings.tenant,
      store: state.shop.id,
      item: state.preview.item,
      revision: state.preview.revision,
      originalId: match.originalId,
      originalVersion: match.originalVersion,
      sourceHash: match.sourceHash,
      templateVersion: match.templateVersion,
      sessionId: state.preview.sessionId,
    });
    setMockFlag(mock);
    state.playback = { ...data, revision: state.preview.revision };
    announce("已获取完整播放凭证，可确认模板");
  } catch (error) {
    showAlert("studio", error, requestPlayback);
  } finally {
    state.playbackLoading = false;
    renderStudio();
  }
}

function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(() => loadPreview(), 250);
}

async function loadPreview() {
  const match = selectedMatch();
  if (!match || !state.shop) return;
  const seq = ++previewSeq;
  const item = state.itemByKey[state.selectedKey] || makeItemId(state.shop.id, match.originalId);
  state.itemByKey[state.selectedKey] = item;
  const bindingsSnapshot = state.bindings.map((binding) => ({ ...binding }));
  const params = buildParams(match, bindingsSnapshot);
  const paramsHash = computeParamsHash(params);
  state.previewLoading = true;
  state.previewDirty = true;
  state.playback = null;
  showAlert("studio", null);
  renderStudio();
  try {
    const { data, mock } = await api.preview({
      tenant: state.settings.tenant,
      store: state.shop.id,
      item,
      expectedRevision: state.revisionByItem[item] || 0,
      ...params,
      bindings: bindingsSnapshot,
      paramsHash,
    });
    if (seq !== previewSeq) return;
    setMockFlag(mock);
    state.preview = data;
    state.previewSnapshot = { bindings: bindingsSnapshot, paramsHash, matchKey: state.selectedKey };
    state.revisionByItem[item] = data.revision;
    state.previewDirty = false;
    state.playback = null;
    persistDraft();
    if (data.original && $("originalVideo").dataset.src !== data.original) {
      setupVideo(true);
    }
    renderAll();
  } catch (error) {
    if (seq !== previewSeq) return;
    showAlert("studio", error, loadPreview);
  } finally {
    if (seq === previewSeq) {
      state.previewLoading = false;
      renderStudio();
    }
  }
}

function bindSlot(slotName, assetHash) {
  const index = state.bindings.findIndex((binding) => binding.slot === slotName);
  const next = { slot: slotName, assetHash, crop: state.bindings[index]?.crop || "0,0,1,1" };
  if (index >= 0) state.bindings[index] = next;
  else state.bindings.push(next);
  state.confirmation = null;
  state.playback = null;
  state.previewDirty = true;
  persistDraft();
  renderAll();
  schedulePreview();
}

function updateCrop(slotName, crop) {
  const binding = state.bindings.find((item) => item.slot === slotName);
  if (!binding || binding.crop === crop) return;
  binding.crop = crop;
  state.confirmation = null;
  state.playback = null;
  state.previewDirty = true;
  persistDraft();
  renderAll();
  schedulePreview();
}

async function handleSlotAddPhoto(input) {
  const file = input.files?.[0];
  const slotName = input.dataset.slot;
  const category = input.dataset.category || "other";
  input.value = "";
  if (!file || !slotName) return;
  if (!$("rightsConfirm").checked) {
    showAlert("studio", new Error("请先在第 2 步勾选「商用授权及人物出镜同意」确认，再向槽位增选照片。"));
    $("uploadSection").scrollIntoView({ behavior: "smooth" });
    return;
  }
  const dims = await readImageDimensions(file);
  const check = validateImageFileMeta({ type: file.type, size: file.size, width: dims.width, height: dims.height });
  if (!check.ok) {
    showAlert("studio", new Error(`不通过：${check.errors.join("；")}`));
    return;
  }
  await uploadNewPhoto({ file, category, width: dims.width, height: dims.height, slotToBind: slotName });
}

async function handleConfirm() {
  const match = selectedMatch();
  const gate = evaluateConfirmGate({
    shopReady: Boolean(state.shop),
    template: match,
    bindings: state.previewSnapshot?.bindings || state.bindings,
    photos: state.photos,
    preview: state.preview,
    previewDirty: state.previewDirty || state.previewLoading,
    playback: state.playback,
    busy: state.confirming || state.playbackLoading,
  });
  if (!gate.allowed || !match || !state.preview || !state.previewSnapshot || !state.playback) {
    renderStudio();
    return;
  }
  state.confirming = true;
  showAlert("studio", null);
  renderStudio();
  try {
    const { data, mock } = await api.confirm({
      tenant: state.settings.tenant,
      store: state.shop.id,
      item: state.preview.item,
      revision: state.preview.revision,
      originalId: match.originalId,
      originalVersion: match.originalVersion,
      sourceHash: match.sourceHash,
      templateVersion: match.templateVersion,
      bindings: state.previewSnapshot.bindings,
      paramsHash: state.previewSnapshot.paramsHash,
      playbackEvent: state.playback.playbackEvent,
    });
    setMockFlag(mock);
    state.confirmation = {
      confirmation: data.confirmation,
      trace: data.trace,
      revision: state.preview.revision,
      templateKey: state.selectedKey,
    };
    persistDraft();
    announce("模板已确认。本阶段不启动视频生成。");
  } catch (error) {
    if (error?.status === 409) {
      state.playback = null;
      state.previewDirty = true;
      showAlert("studio", error, async () => {
        await loadPreview();
        announce("预览快照已刷新，请重新完整播放原片后再确认。");
      });
    } else if (error?.status === 403 && state.playback) {
      state.playback = null;
      showAlert("studio", error, requestPlayback);
    } else {
      showAlert("studio", error, handleConfirm);
    }
  } finally {
    state.confirming = false;
    renderStudio();
  }
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[char]);
}

function bindEvents() {
  $("shopForm").addEventListener("submit", handleCreateShop);
  $("reloadShopButton").addEventListener("click", () => state.shop && loadShop(state.shop.id, { restoring: true }));
  $("resetShopButton").addEventListener("click", () => {
    store.setShopId("");
    state.shop = null;
    resetWorkspace();
    showAlert("global", null);
    $("shopName").value = "";
    renderAll();
    $("shopName").focus();
  });

  $("settingsForm").addEventListener("submit", (event) => {
    event.preventDefault();
    state.settings = {
      tenant: $("settingTenant").value.trim() || "local-dev",
      token: $("settingToken").value.trim(),
      grant: $("settingGrant").value.trim() || "synthetic-grant",
      rightsDays: Math.max(1, Math.min(3650, Number($("settingRightsDays").value) || 365)),
    };
    store.saveSettings(state.settings);
    $("settingsSaved").textContent = "已保存";
    setTimeout(() => { $("settingsSaved").textContent = ""; }, 2000);
    renderShop();
    if (state.shop && state.photos.length > 0) loadRecommendations();
  });

  $("photoCategory").innerHTML = PHOTO_CATEGORIES.map(
    (category) => `<option value="${category.id}">${category.label}</option>`,
  ).join("");
  $("photoFile").addEventListener("change", handleFileSelect);
  $("rightsConfirm").addEventListener("change", renderPrecheck);
  $("uploadForm").addEventListener("submit", handleUploadSubmit);
  $("recommendRefresh").addEventListener("click", loadRecommendations);
  $("changeTemplateButton").addEventListener("click", () => $("recommendSection").scrollIntoView({ behavior: "smooth" }));

  $("slotList").addEventListener("change", (event) => {
    const select = event.target.closest("select[data-slot]");
    if (select) {
      if (select.value) bindSlot(select.dataset.slot, select.value);
      return;
    }
    const fileInput = event.target.closest("input[type=file][data-slot]");
    if (fileInput) handleSlotAddPhoto(fileInput);
  });
  $("slotList").addEventListener("focusout", (event) => {
    const cropInput = event.target.closest("input[data-crop-slot]");
    if (cropInput) updateCrop(cropInput.dataset.cropSlot, cropInput.value.trim());
  });
  $("slotList").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && event.target.matches("input[data-crop-slot]")) {
      event.preventDefault();
      updateCrop(event.target.dataset.cropSlot, event.target.value.trim());
    }
  });

  const video = $("originalVideo");
  video.addEventListener("loadedmetadata", () => {
    state.videoStatus = "ready";
    renderPlaybackStatus();
  });
  video.addEventListener("timeupdate", renderPlaybackStatus);
  video.addEventListener("error", handleVideoError);
  video.addEventListener("ended", requestPlayback);
  $("syntheticVideoButton").addEventListener("click", () => {
    state.videoMode = state.videoMode === "synthetic" ? "server" : "synthetic";
    if (state.videoMode === "server") setupVideo(true);
    renderStudio();
  });
  $("confirmButton").addEventListener("click", handleConfirm);
}

async function init() {
  const settings = state.settings;
  $("settingTenant").value = settings.tenant;
  $("settingToken").value = settings.token;
  $("settingGrant").value = settings.grant;
  $("settingRightsDays").value = String(settings.rightsDays);
  bindEvents();
  renderAll();
  const savedShopId = store.getShopId();
  if (savedShopId) {
    await loadShop(savedShopId, { restoring: true });
  }
}

window.addEventListener("beforeunload", () => {
  releaseObjectUrls();
  stopSynthetic();
});

init();
