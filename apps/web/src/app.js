import {
  readShopWorkspace,
  createApiClient,
  createAsyncGuard,
  createIdempotentAction,
  describeVideoLabels,
  diffVideoLabels,
  evaluateReviewGate,
  evaluateVideoProductionGate,
  explainNoMatch,
  newIdempotencyKey,
  searchCatalogTags,
} from "./api.js";
import {
  describeApiError,
  validateImageFileMeta,
  validateVideoFileMeta,
} from "./contract.js";
import {
  checkVideoPlayable,
  evaluatePlayedCoverage,
  isPlaybackExpired,
  serializePlayedRangesHeader,
  timeRangesToMs,
  videoIdentity,
} from "./playback.js";
import { mountSyntheticVideoPlaceholder, syntheticCoverDataUrl } from "./placeholder.js";
import { captureContext, matchesSnapshot, matchesConfirmation, recoverRevision } from "./slots.js";
import { normalizeCrop, sha256Text, canonicalJson, computeParamsHash, sha256Bytes } from "./sha256.js";
import {
  declaredCategories, templateHint, configureCatalog, catalog, catalogIdentity, genericDemo, industries, shopTypes, noTemplates, categoriesFor, acceptsSlot, shopIndustry, industryError,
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
const query = new URLSearchParams(window.location.search);
const inspecting = query.has("review") || query.has("attempt");
const isMockMode = new URLSearchParams(window.location.search).get("mock") === "1";
const api = createApiClient(() => ({
  devUser: state.settings.devUser,
  tenant: state.settings.tenant,
  token: state.settings.token,
  mock: isMockMode,
}));

const objectUrls = new Set();
const thumbnailPromises = new Map();
let pendingFile = null;
let recommendSeq = 0;
let previewSeq = 0;
let shopSeq = 0;
let previewTimer = 0;
let disposeSynthetic = null;
let intakeWorkbench = null;

const state = {
  settings: inspecting ? {} : store.getSettings(),
  shop: null,
  correcting:null,
  catalogReady:false,
  declarations:[],
  generic:false,
  library:[],
  shopLoading: false,
  photos: [],
  photosVideoNote: "",
  uploads: [],
  recommendation: null,
  recommendLoading: false,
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
  playedRanges: [],
  playedTrackKey: "",
};

function currentMatch() {
  return state.recommendation?.matches.find((match) => match.key === state.selectedKey) || null;
}

function shopKey(shop = state.shop) {
  return shop ? JSON.stringify([isMockMode,shop.tenant,shop.id,shop.category,sha256Text(canonicalJson(state.settings))]) : "";
}

function invalidateStudio() {
  ++previewSeq;
  clearTimeout(previewTimer);
  state.previewLoading = state.playbackLoading = state.confirming = false;
  state.previewDirty = true;
  state.preview = state.previewSnapshot = state.confirmation = null;
  resetPlayedTracking();
}

function studioContext() {
  const match = currentMatch();
  const item = state.itemByKey[state.selectedKey];
  const params = match && buildParams(match,state.bindings);
  return {seq:previewSeq,shop:shopKey(),item,key:state.selectedKey,
    revision:state.revisionByItem[item] || 0, identity:videoIdentity(match),
    params,hash:params && computeParamsHash(params),snapshot:state.previewSnapshot,
    session:state.preview?.sessionId,previewRevision:state.preview?.revision};
}

function confirmationPath(store,item) {
  return "/api/shops/"+encodeURIComponent(store)+"/confirmations/"+encodeURIComponent(item);
}

async function refreshRevision(key, item, retry=true) {
  if (state.itemByKey[key] !== item) return;
  const active = key === state.selectedKey;
  if (active) invalidateStudio();
  const draft = store.getDraft(shopKey());
  for (const map of ["previewByKey","confirmationByKey"]) if (draft[map]) delete draft[map][key];
  store.saveDraft(shopKey(),draft);
  renderAll();
  const current = captureContext(()=>[studioContext(),state.itemByKey[key],state.revisionByItem[item]]);
  try {
    const latest = await recoverRevision(()=>api.batchRequest(confirmationPath(state.shop.id,item)),
      item,()=>newIdempotencyKey("item"));
    if (!current()) return;
    state.itemByKey[key] = latest.item;
    state.revisionByItem[latest.item] = latest.revision;
    persistDraft();
    if (active && retry) await loadPreview(false);
    else renderAll();
  } catch (error) {
    if (current()) showAlert("studio",error,()=>current() && refreshRevision(key,item));
  }
}

function makeItemId(shopId, templateId) {
  const input = `${shopId}:${templateId}`;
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
  thumbnailPromises.clear();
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
    $(`${prefix}ErrorMessage`).textContent += " 可在右上角「接口与授权设置」核对 X-Dev-User / X-Dev-Tenant 后重试。";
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

function renderEnvBadge() {
  const badge = $("envBadge");
  if (isMockMode) {
    badge.textContent = "模拟/测试占位（?mock=1）";
    badge.className = "pill pill-warning";
  } else {
    badge.textContent = "真实同源服务";
    badge.className = "pill pill-success";
  }
}

function renderStepper() {
  const hasShop = Boolean(state.shop);
  const hasPhotos = state.photos.length > 0;
  $("stepShop").className = hasShop ? "is-done" : "is-active";
  $("stepPhotos").className = hasShop ? (hasPhotos ? "is-done" : "is-active") : "";
  $("stepTemplate").className = hasShop ? "is-active" : "";
}

function populateTypes(group,query="") {
  $("industryGroup").value = group;
  const options = shopTypes(group,query);
  $("shopCategory").replaceChildren(new Option(options.length ? "请选择行业标签" : "未找到，请修改搜索词",""),
    ...options.map(([id,c])=>new Option(c.group+" · "+c.name,id)));
  if (query) {
    const exact = options.find(([id,c])=>[id,c.tag,c.tagId].includes(query.trim()));
    if (exact || options.length===1) $("shopCategory").value = (exact || options[0])[0];
  }
}

function renderIndustry(category) {
  const config = industries.get(category);
  const name = config?.name || "门店";
  if (config && state.shop && config.group!==$("industryGroup").value) populateTypes(config.group);
  $("shopCategory").value = category;
  document.title = "万象引流·本地生活短视频工作台 · "+name;
  document.querySelector(".brand-mark").textContent = config?.mark || "店";
  document.querySelector(".brand p").textContent = name+"建档 · 照片校验 · 模板推荐 · 原片确认";
  $("shopHeading").textContent = "1. "+name+"建档";
  $("shopName").placeholder = config ? "例如："+config.example : "请输入门店名称";
  const declared = declaredCategories(state.declarations,category);
  $("slotHint").textContent = declared.length
    ? config.guide+"。可上传："+declared.map(c=>c.label).join("、")
    : config?.hint || (category ? noTemplates : "先选择行业，查看素材建议");
  $("sellingHint").textContent = config?.selling || (category ? noTemplates : "按所选行业匹配模板");
  $("rightsText").textContent = config?.rights || templateHint(category,0);
  $("reviewHint").textContent = config?.review || templateHint(category,0);
  $("photoFile").disabled = $("rightsConfirm").disabled = !config?.active;
  $("studioHeading").textContent = "4. "+name+"原片预览、槽位换选与确认";
  const select = $("photoCategory");
  const options = declared.length ? declared : categoriesFor(category);
  const key = JSON.stringify([category,options]);
  if (select.dataset.industry!==key) {
    select.dataset.industry = key;
    select.replaceChildren(...options.map(c=>new Option(c.label+"（"+c.id+"）",c.id)));
  }
}

function renderShop() {
  renderIndustry(state.shop?.category || $("shopCategory").value);
  const shop = state.shop;
  $("shopBadge").textContent = shop ? `${shop.name}（${shop.id}）` : "未建档";
  $("shopBadge").className = shop ? "pill pill-success" : "pill pill-neutral";
  $("shopName").readOnly = !!state.correcting;
  $("shopForm").hidden = Boolean(shop) || state.shopLoading;
  $("shopActions").hidden = !shop;
  $("shopSummary").hidden = !shop;
  if (shop) {
    const summary = $("shopSummary");
    summary.replaceChildren();
    const line = document.createElement("div");
    const strong = document.createElement("strong");
    strong.textContent = shop.name;
    line.append(
      strong,
      document.createTextNode(` · 品类：${industries.get(shop.category)?.name || shop.category}（${shop.category}） · 门店 ID：`),
    );
    const code = document.createElement("code");
    code.textContent = shop.id;
    line.append(code);
    const meta = document.createElement("div");
    meta.className = "muted small";
    meta.textContent = `tenant=${shop.tenant} · owner=${shop.owner || state.settings.devUser} · 服务端照片数=${shop.photoCount} · has_video=${shop.hasVideo}`;
    summary.append(line, meta);
  }
  $("shopSubmit").disabled = state.shopLoading || !industries.get($("shopCategory").value)?.active;
  $("shopSubmit").textContent = state.shopLoading ? "处理中…" : state.correcting ? "保存行业纠正" : "创建门店档案";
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

function applyThumbnail(img, photo) {
  if (photo.previewDataUrl) {
    img.src = photo.previewDataUrl;
    return;
  }
  if (photo.objectUrl) {
    img.src = photo.objectUrl;
    return;
  }
  img.alt = `${photo.name}（加载中…）`;
  const key = `${photo.id}:${photo.url}`;
  if (!thumbnailPromises.has(key)) {
    thumbnailPromises.set(
      key,
      api.fetchMediaBlob(photo.url)
        .then((blob) => {
          const url = trackObjectUrl(URL.createObjectURL(blob));
          photo.objectUrl = url;
          return url;
        })
        .catch(() => {
          thumbnailPromises.delete(key);
          return "";
        }),
    );
  }
  thumbnailPromises.get(key).then((url) => {
    if (url && img.isConnected) {
      img.src = url;
      img.alt = photo.name;
    } else if (!url && img.isConnected) {
      img.alt = `${photo.name}（无权限读取或加载失败）`;
    }
  });
}

function renderPhotos() {
  const list = $("photoList");
  list.replaceChildren();
  const excluded = state.library.length-state.photos.length;
  $("libraryNote").textContent = excluded ? "素材库保留 "+excluded+" 张其他行业、参考或不适配照片，未用于本次匹配。" : "";
  $("photoCount").textContent = `(${state.photos.length})`;
  if (state.photos.length === 0 && state.uploads.length === 0) {
    const empty = document.createElement("p");
    empty.className = "muted small";
    empty.textContent = state.shop ? (state.declarations.length ? templateHint(state.shop.category,state.declarations.length) : industries.get(state.shop.category)?.empty || noTemplates) : "建档后可添加已授权素材";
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
    cat.textContent = `slot=${upload.slot}（${getCategory(upload.slot).label}）`;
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
    applyThumbnail(img, photo);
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
    catPill.textContent = `slot=${photo.slot}`;
    const valPill = document.createElement("span");
    valPill.className = "pill pill-success";
    valPill.textContent = "服务端已入库";
    badges.append(catPill, valPill);
    const meta = document.createElement("div");
    meta.className = "muted";
    meta.textContent = `${photo.width}×${photo.height} · ${(photo.size / 1024).toFixed(1)} KiB`;
    const hash = document.createElement("code");
    hash.className = "muted";
    hash.textContent = `${photo.sha256.slice(0, 12)}…`;
    hash.title = photo.sha256;
    info.append(title, badges, meta, hash);
    item.append(img, info);
    list.append(item);
  }
}

function renderRecommendations() {
  const status = $("recommendStatus");
  const hints = $("recommendHints");
  const grid = $("templateGrid");
  const matches = state.recommendation?.matches || [];
  $("recommendRefresh").disabled = !industries.has(state.shop?.category) || state.recommendLoading;
  $("recommendRefresh").textContent = state.recommendLoading ? "推荐中…" : "重新推荐";
  $("genericDemo").hidden = !isMockMode || !genericDemo.applicable.includes(state.shop?.category) || !!matches.length;
  grid.replaceChildren();
  hints.replaceChildren();

  if (!state.shop) {
    status.hidden = false;
    status.textContent = $("shopCategory").value ? "请先完成门店建档。" : templateHint("",0);
    return;
  }
  if (state.recommendLoading) {
    status.hidden = false;
    status.textContent = "正在从服务端获取模板推荐与槽位缺项…";
    return;
  }
  if (state.recommendation?.videoNote) {
    status.hidden = false;
    status.textContent = state.recommendation.videoNote.replaceAll("缺少原片","请补充照片");
  } else {
    status.hidden = true;
  }
  for (const hint of state.recommendation?.missingHints || []) {
    // The empty grid already explains this case without suggesting unavailable templates.
    if (!matches.length && hint.kind==="template") continue;
    if (hint.kind==="no_photos" || hint.kind==="photo_count") continue;
    const li = document.createElement("li");
    li.textContent = hint.message;
    hints.append(li);
  }
  for (const warning of state.recommendWarnings) {
    const li = document.createElement("li");
    li.textContent = `契约提示：${warning}`;
    hints.append(li);
  }
  if (matches.length === 0) {
    const empty = document.createElement("p");
    empty.className = "muted small";
    empty.textContent = isMockMode ? noTemplates+"。可先上传本店已授权素材。" : templateHint(state.shop.category,0);
    grid.append(empty);
    return;
  }

  for (const match of matches) {
    const key = match.key;
    const isActive = state.selectedKey === key;
    const isSelected = Boolean(state.itemByKey[key]);
    const evalBindings = isActive ? state.bindings : store.getDraft(shopKey()).bindingsByKey?.[key] || defaultBindingsForMatch(match, state.photos);
    const evaluation = evaluateTemplate(match, evalBindings, state.photos);
    const card = document.createElement("article");
    card.className = `template-card${isSelected ? " is-selected" : ""}`;
    card.dataset.templateKey = key;

    const cover = document.createElement("img");
    cover.className = "template-cover";
    cover.alt = `${match.title} 封面（测试占位）`;
    cover.src = match.cover || syntheticCoverDataUrl({ ...match, originalId: match.title });

    const body = document.createElement("div");
    body.className = "template-body";
    const title = document.createElement("div");
    title.className = "template-title";
    title.textContent = `#${match.rank} ${match.title}` + (match.declaration?.category==="generic" ? " · 通用模板" : "");
    const sub = document.createElement("div");
    sub.className = "muted small";
    sub.textContent = [
      match.templateVersion,
      match.aspectRatio,
      `建议≥${match.minPhotos}张`,
      match.score !== null ? `匹配分 ${match.score}` : "",
    ].filter(Boolean).join(" · ");
    body.append(title, sub);
    if (match.description) {
      const desc = document.createElement("div");
      desc.className = "muted small";
      desc.textContent = match.description;
      body.append(desc);
    }

    const badges = document.createElement("div");
    badges.className = "row-actions";
    const videoPill = document.createElement("span");
    videoPill.className = match.hasVideo ? "pill pill-success" : "pill pill-warning";
    videoPill.textContent = match.hasVideo ? "有视频原片" : "暂无视频（has_video=false）";
    const slotPill = document.createElement("span");
    if (evaluation.requiredMissing.length > 0) {
      slotPill.className = "pill pill-error";
      slotPill.textContent = `缺 ${evaluation.requiredMissing.length} 项必选`;
    } else if (evaluation.photoCountShort) {
      slotPill.className = "pill pill-warning";
      slotPill.textContent = "必选槽位已齐 · 照片数不足";
    } else {
      slotPill.className = "pill pill-success";
      slotPill.textContent = "必选槽位已齐";
    }
    badges.append(videoPill, slotPill);
    body.append(badges);

    const chips = document.createElement("div");
    chips.className = "slot-chips";
    for (const slotEval of evaluation.evaluations) {
      const slot = match.slots.find((item) => item.slot === slotEval.slot);
      const chip = document.createElement("span");
      chip.className = slotEval.ok ? "slot-chip" : slot.required ? "slot-chip is-missing" : "slot-chip is-optional";
      chip.textContent = `${slot.required ? "" : "可选·"}${slotEval.ok ? "✓ " : ""}${slotEval.label}（${slot.slot}）`;
      chips.append(chip);
    }
    body.append(chips);
    const exclusion = batchExclusion(match,evalBindings,state.shop.category);
    if (exclusion) {
      const note = document.createElement("p");
      note.textContent = exclusion;
      body.append(note);
    }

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
    const extraHints = match.missingHints.filter((hint) => !["slot","no_photos","photo_count"].includes(hint.kind));
    if (evaluation.optionalMissing.length > 0 || extraHints.length > 0) {
      const ul = document.createElement("ul");
      ul.className = "reason-list is-optional";
      for (const missing of evaluation.optionalMissing) {
        const li = document.createElement("li");
        li.textContent = `可选项：${missing.reason}`;
        ul.append(li);
      }
      for (const hint of extraHints) {
        const li = document.createElement("li");
        li.textContent = hint.message;
        ul.append(li);
      }
      body.append(ul);
    }

    const selectButton = document.createElement("button");
    selectButton.type = "button";
    selectButton.className = isSelected ? "btn btn-small" : "btn btn-small btn-primary";
    selectButton.textContent = isActive ? "正在编辑" : isSelected ? "切换到此模板" : "添加模板";
    if (!isSelected && !isActive && match.declaration?.category==="generic") selectButton.textContent = "选择通用模板";
    selectButton.dataset.action = "select";
    selectButton.onclick = () => selectTemplate(key, { scroll: true });
    body.append(selectButton);
    if (isSelected) {
      const remove = document.createElement("button");
      remove.className = "btn btn-small btn-ghost";
      remove.type = "button";
      remove.dataset.action = "remove";
      remove.textContent = "移除";
      remove.onclick = () => removeTemplate(key);
      body.append(remove);
      if (store.getDraft(shopKey()).confirmationByKey?.[key]) {
        const badge = document.createElement("span");
        badge.className = "pill pill-success";
        badge.textContent = "已确认";
        body.append(badge);
      }
    }
    card.append(cover, body);
    grid.append(card);
  }
}

function currentVideoSrc() {
  const match = currentMatch();
  if (!checkVideoPlayable(match).ok) return "";
  return state.preview?.videoUrl || match.videoUrl || "";
}

function currentTrackKey() {
  const match = currentMatch();
  if (!match) return "";
  const revision = state.preview?.source === "v1" ? state.preview.revision : "draft";
  return `${videoIdentity(match)}:r${revision}`;
}

function resetPlayedTracking() {
  state.playedRanges = [];
  state.playedTrackKey = "";
  state.playback = null;
}

function effectiveDurationMs(match) {
  const video = $("originalVideo");
  if (Number.isInteger(match?.declaredDurationMs) && match.declaredDurationMs > 0) {
    return match.declaredDurationMs;
  }
  if (Number.isFinite(video.duration) && video.duration > 0) {
    return Math.round(video.duration * 1000);
  }
  return match?.durationMs || 0;
}

function syncPlayedRanges() {
  const match = currentMatch();
  const video = $("originalVideo");
  if (!match?.hasVideo || state.videoMode !== "server" || video.hidden || video.error) return;
  const key = currentTrackKey();
  if (state.playedTrackKey !== key) {
    resetPlayedTracking();
    state.playedTrackKey = key;
  }
  const durationMs = effectiveDurationMs(match);
  state.playedRanges = timeRangesToMs(video.played, durationMs);
  renderPlayedRanges();
  renderPlaybackStatus();
}

function renderPlayedRanges() {
  const match = currentMatch();
  const bar = $("playedRangesBar");
  const layer = document.querySelector(".timeline-played-layer");
  if (layer) layer.remove();
  if (!match?.hasVideo || state.videoMode !== "server") {
    bar.hidden = true;
    return;
  }
  const durationMs = effectiveDurationMs(match);
  const coverage = evaluatePlayedCoverage(state.playedRanges, durationMs);
  bar.hidden = false;
  bar.className = coverage.covered ? "played-ranges-bar" : "played-ranges-bar is-incomplete";
  const pct = Math.round(coverage.ratio * 100);
  bar.textContent = `已播区间 X-Played-Ranges: ${serializePlayedRangesHeader(coverage.mergedRanges)} · 覆盖 ${pct}%${coverage.covered ? "（首尾与中间段已覆盖）" : `（${coverage.reason}）`} · 仅为本地流程完整性校验，不证明真人观看`;

  const timeline = $("timelineBar");
  if (timeline && durationMs > 0 && coverage.mergedRanges.length > 0) {
    const overlay = document.createElement("div");
    overlay.className = "timeline-played-layer";
    for (const [start, end] of coverage.mergedRanges) {
      const seg = document.createElement("div");
      seg.className = "timeline-played-segment";
      seg.style.left = `${(Math.min(start, durationMs) / durationMs) * 100}%`;
      seg.style.width = `${(Math.max(0, Math.min(end, durationMs) - Math.min(start, durationMs)) / durationMs) * 100}%`;
      overlay.append(seg);
    }
    timeline.append(overlay);
  }
}

function stopSynthetic() {
  if (disposeSynthetic) {
    disposeSynthetic();
    disposeSynthetic = null;
  }
}

function renderOriginalPhotos() {
  const wrap = $("originalPhotosWrap");
  const box = $("originalPhotos");
  const previewPhotos =
    state.preview?.originalPreview?.photos ||
    state.recommendation?.originalPreview?.photos ||
    [];
  box.replaceChildren();
  if (!state.shop || currentMatch()?.hasVideo || previewPhotos.length === 0) {
    wrap.hidden = true;
    return;
  }
  wrap.hidden = false;
  for (const photo of previewPhotos) {
    const local = state.photos.find((p) => p.sha256 === photo.sha256 && p.slot===photo.slot);
    if (!local) continue;
    const item = document.createElement("div");
    item.className = "original-photo";
    const img = document.createElement("img");
    img.alt = local.name;
    applyThumbnail(img, local);
    const label = document.createElement("span");
    label.textContent = `${local.name}（${local.slot}）`;
    item.append(img, label);
    box.append(item);
  }
}

function renderVideo() {
  const video = $("originalVideo");
  const box = $("videoState");
  const match = currentMatch();
  if (!match) return;

  if (state.videoMode === "synthetic") {
    video.hidden = true;
    video.pause();
    if (!disposeSynthetic) {
      box.hidden = false;
      disposeSynthetic = mountSyntheticVideoPlaceholder(box);
    }
    $("syntheticVideoButton").textContent = "返回模板原片";
    renderOriginalPhotos();
    return;
  }

  stopSynthetic();
  $("syntheticVideoButton").textContent = "查看本地测试占位画面";
  const src = currentVideoSrc();
  if (!match.hasVideo || !src) {
    video.hidden = true;
    video.pause();
    video.removeAttribute("src");
    box.hidden = false;
    box.className = "video-placeholder is-empty";
    box.replaceChildren();
    const badge = document.createElement("div");
    badge.className = "placeholder-badge";
    badge.textContent = "暂无视频（has_video=false）";
    const text = document.createElement("p");
    text.textContent =
      state.preview?.videoNote ||
      state.preview?.note ||
      state.recommendation?.videoNote ||
      "服务端未提供视频原片（has_video=false，video_status=not_available），original 仅为本店真实照片，禁止作为视频播放或确认。";
    box.append(badge, text);
    renderOriginalPhotos();
    return;
  }

  renderOriginalPhotos();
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
  const match = currentMatch();
  if (state.videoMode === "synthetic") {
    el.textContent = "当前为本地合成测试占位画面，不会向服务端申领真实播放凭证（仅为本地流程完整性校验，不证明真人观看）。";
    return;
  }
  if (match && !match.hasVideo) {
    el.textContent = match.videoInvalidReason || "暂无视频原片（has_video=false），无法完成播放核验与模板确认。";
    return;
  }
  if (state.videoError) {
    el.textContent = "视频加载失败，confirmable=false，禁止申请播放凭证与确认。";
    return;
  }
  if (state.confirmation) {
    el.textContent = "当前版本已确认。更换素材后请重新完整播放。";
    return;
  }
  if (state.playbackLoading) {
    el.textContent = "完整播放结束且区间覆盖达标，正在携带 X-Played-Ranges 向服务端申请播放凭证…";
    return;
  }
  if (isPlaybackExpired(state.playback)) {
    el.textContent = "播放凭证已过期，请重新完整播放原片以重新采集已播区间并申领凭证。";
    return;
  }
  if (state.playback?.playbackEvent) {
    const expiry = state.playback.expiresMs ? `，有效期至 ${new Date(state.playback.expiresMs).toLocaleTimeString()}` : "";
    el.textContent = `已获取当前版本（r${state.playback.revision}）完整播放凭证${expiry}（仅为本地流程完整性校验，不证明真人观看）。`;
    return;
  }
  if (state.videoStatus === "empty") {
    el.textContent = "暂无视频原片，无法完成播放核验与确认。";
    return;
  }
  if (state.previewDirty || state.previewLoading) {
    el.textContent = "槽位或快照变更后，需重新采集已播区间并完整播放当前版本原片。";
    return;
  }
  if (video.duration && Number.isFinite(video.duration)) {
    const pct = Math.min(100, Math.round((video.currentTime / video.duration) * 100));
    el.textContent = `原片时长 ${video.duration.toFixed(1)}s · 当前进度 ${pct}%（须播至 ended 且首尾与中间段无大空洞才申领凭证；不证明真人观看）`;
    return;
  }
  el.textContent = "完整播放原片（覆盖片头、片尾与中间段）后，将自动携带 X-Played-Ranges 申请播放凭证。";
}

function renderStudio() {
  const section = $("studioSection");
  const match = currentMatch();
  section.hidden = !match;
  if (!match) {
    $("confirmButton").disabled = $("demoBatch").disabled = true;
    return;
  }

  const item = state.itemByKey[state.selectedKey] || "";
  $("studioSubtitle").textContent = `${match.title} · 模板 ${match.templateVersion} · 画幅 ${match.aspectRatio || "未标注"}`;
  const meta = $("previewMeta");
  meta.replaceChildren();
  const tags = [
    `item: ${item}`,
    state.preview?.source === "v1" ? `revision: r${state.preview.revision}` : "revision: 本地绑定草稿（无视频快照）",
    state.preview ? `confirmable: ${state.preview.confirmable}` : "",
    `has_video: ${match.hasVideo}`,
    state.preview?.trace ? `trace: ${state.preview.trace}` : "",
  ].filter(Boolean);
  for (const text of tags) {
    const pill = document.createElement("span");
    pill.className = "pill pill-neutral";
    pill.textContent = text;
    meta.append(pill);
  }

  const duration = Math.max(1000, match.durationMs || 0, ...match.slots.map((slot) => slot.endMs));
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
  $("timelineLabels").innerHTML = `<span>0.0s</span><span>总时长 ${formatMs(duration)}（左闭右开区间，单位 ms）</span>`;
  renderPlayedRanges();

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
    time.textContent = `${formatMs(slot.startMs)} – ${formatMs(slot.endMs)} (${slot.startMs}–${slot.endMs}ms)${slot.description ? ` · ${slot.description}` : ""}`;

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
      opt.textContent = `${option.name} · slot=${option.category}${option.source === "server" ? "（服务端候选）" : ""}`;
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
    addInput.accept = "image/jpeg,image/png,image/webp";
    addInput.hidden = true;
    addInput.dataset.slot = slot.slot;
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
    if (slot.slot==="person" && match.templateVersion==="hotpot-signature@1" && !boundHash)
      card.textContent = "人物槽已禁用，仅支持无人物竖版";
    slotList.append(card);
  }

  const gate = evaluateConfirmGate({
    category:state.shop?.category,
    shopReady: Boolean(state.shop),
    template: match,
    bindings: state.previewSnapshot?.bindings || state.bindings,
    photos: state.photos,
    preview: state.preview,
    previewDirty: state.previewDirty || state.previewLoading || Boolean(state.videoError),
    playback: state.playback,
    busy: state.confirming || state.playbackLoading,
  });

  const summary = $("missingSummary");
  if (evaluation.requiredMissing.length > 0) {
    summary.className = "missing-summary is-missing";
    summary.textContent = evaluation.missingText;
  } else if (!match.hasVideo) {
    summary.className = "missing-summary is-missing";
    summary.textContent = evaluation.photoCountShort
      ? `必选槽位已满足，但${match.videoInvalidReason || "暂无视频原片（has_video=false）"}；${evaluation.photoCountShort}`
      : `必选槽位已满足，但${match.videoInvalidReason || "暂无视频原片（has_video=false）"}，禁止确认`;
  } else if (state.videoError) {
    summary.className = "missing-summary is-missing";
    summary.textContent = "视频原片加载失败，confirmable=false，禁止确认";
  } else {
    summary.className = "missing-summary is-ready";
    summary.textContent = `必选槽位已全部满足（${evaluation.requiredSatisfied}/${evaluation.requiredTotal}）`;
  }

  const reasons = $("gateReasons");
  reasons.replaceChildren();
  const allReasons = state.videoError ? ["视频原片加载失败，confirmable=false，禁止确认", ...gate.reasons] : gate.reasons;
  for (const reason of allReasons) {
    const li = document.createElement("li");
    li.textContent = reason;
    reasons.append(li);
  }
  $("replayVideoButton").hidden = !match.hasVideo || state.videoMode !== "server";

  const demo = $("demoBatch");
  demo.hidden = !isMockMode;
  demo.disabled = !evaluation.slotsReady || !!evaluation.photoCountShort ||
    !state.preview || state.previewDirty || !!batchExclusion(match,state.bindings,state.shop.category);
  demo.onclick = async ()=>{
    if (demo.hidden || demo.disabled) return;
    const valid = captureContext(studioContext);
    const scope = {tenant:state.shop.tenant,store:state.shop.id};
    const user = shopKey();
    const submit = batchFixture({...scope,user,owner:user,granted:true});
    const item = newIdempotencyKey("demo");
    const snapshot = buildParams(match,state.bindings);
    const {data} = await submit("/v1/batch", {
      body:{...scope,items:[{item,revision:1,templateVersion:match.templateVersion,paramsHash:computeParamsHash(snapshot)}]},
      idempotencyKey:item
    });
    if (!valid()) return;
    const attempt = item+"-"+data.lines[0].attempt;
    openResult({scope,user:shopKey(),mock:true,valid,category:state.shop.category},
      {attempt,revision:1},{original:"/original",assets:state.bindings.map(b=>b.assetHash),valid:true,revision:1});
  };
  const confirmButton = $("confirmButton");
  confirmButton.disabled = !gate.allowed || Boolean(state.confirmation);
  confirmButton.textContent = state.confirming
    ? "确认中…"
    : state.confirmation?.templateKey === state.selectedKey && state.confirmation?.revision === state.preview?.revision
      ? "已确认当前版本"
      : "确认模板";

  const result = $("confirmResult");
  if (state.confirmation?.templateKey === state.selectedKey) {
    result.hidden = false;
    result.textContent = `模板已确认（尚未生成视频，不会扣费）。revision=r${state.confirmation.revision} · trace=${state.confirmation.trace || "无"}`;
  } else {
    result.hidden = true;
  }

  renderVideo();
  renderPlaybackStatus();
}

import { eligible, controls, batchClient } from "./api.js";
const updateCenter = mountCenter(api.batchRequest, () => {
  if (!state.shop) return null;
  const draft = store.getDraft(shopKey());
  const rows = Object.entries(state.itemByKey).map(([key,item]) => {
    const match = state.recommendation?.matches.find(m=>m.key === key);
    const c = draft.confirmationByKey?.[key];
    const saved = draft.previewByKey?.[key];
    return {store:state.shop.id,...c,key,item,templateVersion:match?.templateVersion,identity:videoIdentity(match),
      bindings:draft.bindingsByKey?.[key],revisionAtRead:state.revisionByItem[item],exclusion:batchExclusion(match,draft.bindingsByKey?.[key],state.shop.category),original:saved?.preview?.videoUrl,assets:saved?.snapshot?.bindings?.map(b=>b.assetHash),valid:Boolean(match?.hasVideo && c && c.templateKey === key &&
      matchesSnapshot(saved,match,draft.bindingsByKey?.[key],item,c.revision) &&
      c.item === item && c.paramsHash === saved.snapshot.paramsHash &&
      state.revisionByItem[item] === c.revision && draft.videoIdentityByKey?.[key] === videoIdentity(match) &&
      canonicalJson(saved.snapshot?.bindings) === canonicalJson(draft.bindingsByKey[key]) &&
      (key !== state.selectedKey || (!state.previewDirty && state.confirmation?.confirmation === c.confirmation)))};
  });
  return {scope:{tenant:state.shop.tenant,store:state.shop.id},rows,user:shopKey(),mock:isMockMode};
});

function renderAll() {
  updateCenter();
  renderEnvBadge();
  renderStepper();
  renderShop();
  renderPrecheck();
  renderPhotos();
  renderRecommendations();
  renderStudio();
  intakeWorkbench?.render();
}

function persistDraft() {
  const key = shopKey();
  if (!key) return;
  const previous = store.getDraft(key);
  const match = currentMatch();
  const item = state.itemByKey[state.selectedKey];
  const valid = !state.previewDirty && matchesSnapshot({preview:state.preview,snapshot:state.previewSnapshot},
    match,state.bindings,item,state.revisionByItem[item]);
  store.saveDraft(key, {
    selectedKey: state.selectedKey,
    bindings: state.bindings,
    bindingsByKey: {
      ...(previous.bindingsByKey || {}),
      ...(state.selectedKey ? { [state.selectedKey]: state.bindings } : {}),
    },
    previewByKey: {
      ...(previous.previewByKey || {}),
      ...(state.selectedKey ? { [state.selectedKey]: valid ? {preview:state.preview,snapshot:state.previewSnapshot} : null } : {}),
    },
    confirmationByKey: {
      ...(previous.confirmationByKey || {}),
      ...(state.selectedKey ? { [state.selectedKey]: valid && state.confirmation?.paramsHash === state.previewSnapshot.paramsHash ? state.confirmation : null } : {}),
    },
    videoIdentityByKey: {
      ...(previous.videoIdentityByKey || {}),
      ...(state.selectedKey ? { [state.selectedKey]: videoIdentity(currentMatch()) } : {}),
    },
    itemByKey: state.itemByKey,
    revisionByItem: state.revisionByItem,
  });
}

function resetWorkspace() {
  closeResult();
  $("rightsConfirm").checked = false;
  $("uploadError").hidden = true;
  $("originalPhotos").replaceChildren();
  ++shopSeq;
  ++recommendSeq;
  invalidateStudio();
  intakeWorkbench?.invalidate();
  state.shopLoading = state.recommendLoading = false;
  stopSynthetic();
  releaseObjectUrls();
  state.photos = [];
  state.library = [];
  state.declarations = [];
  state.generic = false;
  state.uploads = [];
  state.recommendation = null;
  state.recommendWarnings = [];
  state.selectedKey = "";
  state.bindings = [];
  state.itemByKey = {};
  state.revisionByItem = {};
  state.preview = null;
  state.previewSnapshot = null;
  state.previewDirty = false;
  resetPlayedTracking();
  state.confirmation = null;
  state.videoStatus = "idle";
  state.videoError = null;
  state.videoMode = "server";
  pendingFile = null;
  $("photoFile").value = "";
  $("originalVideo").pause();
  $("originalVideo").removeAttribute("src");
}

async function refreshShopData({ refreshPreview = false } = {}) {
  if (!state.shop) return;
  if (!industries.get(state.shop.category)?.active) {
    state.recommendation = null;
    state.selectedKey = "";
    invalidateStudio();
    renderAll();
    return;
  }
  const seq = ++recommendSeq;
  state.recommendLoading = true;
  renderRecommendations();
  try {
    let {list,rec,templates} = await readShopWorkspace(api,state.shop.id,state.generic);
    if (seq !== recommendSeq) return;
    state.declarations = templates;
    const category = state.shop.category;
    if ((list.shopId && list.shopId!==state.shop.id) || list.photos.some(p=>
        p.shopId && p.shopId!==state.shop.id)) {
      resetWorkspace();
      renderAll();
      showAlert("global",Error("素材门店或槽位与当前行业不匹配，请核对本店照片"));
      return;
    }
    state.library = list.photos;
    state.photos = list.photos.filter(p=>!p.referenceOnly && (!p.industry || p.industry===category) && validUploadSlot(category,p.slot));
    state.photosVideoNote = list.videoNote;
    state.shop = { ...state.shop, photoCount: state.photos.length };
    showAlert("global", null);
    if (state.photos.length && !isMockMode) {
      const live = await api.recommend({tenant:state.shop.tenant, store:state.shop.id,
        photos:state.photos.map(p=>p.sha256), industry:shopIndustry(state.shop), idempotencyKey:newIdempotencyKey("rec")});
      if (seq !== recommendSeq) return;
      rec = live.data;
    }
    shopIndustry(state.shop,rec.category);
    if (rec.shopId && rec.shopId!==state.shop.id) throw Error("推荐门店不匹配");
    for (const match of rec.matches) {
      if (!isMockMode) {
        match.declaration = state.declarations.find(t=>t.template_version===match.templateVersion);
        if (!match.declaration) throw Error("推荐模板未列入本店声明");
        for (const slot of match.slots) {
          slot.declared = true;
          slot.label ||= match.declaration.slots.find(s=>s.slot===slot.slot)?.label;
        }
      }
      const error = industryError(match,category);
      if (error) throw Error(error);
    }
    state.recommendation = rec;
    const draft = store.getDraft(shopKey());
    for (const [key,item] of Object.entries(state.itemByKey)) {
      const match = state.recommendation.matches.find(m=>m.key===key);
      if (!matchesSnapshot(draft.previewByKey?.[key],match,draft.bindingsByKey?.[key],
          item,state.revisionByItem[item])) {
        if (draft.previewByKey) delete draft.previewByKey[key];
        if (draft.confirmationByKey) delete draft.confirmationByKey[key];
      }
    }
    store.saveDraft(shopKey(),draft);
    state.recommendWarnings = rec.warnings;
    const match = currentMatch();
    if (!match && state.selectedKey) {
      invalidateStudio();
      state.selectedKey = "";
      state.preview = null;
      state.previewSnapshot = null;
      state.confirmation = null;
    }
    if (currentMatch()) {
      restoreSelectedTemplate(state.selectedKey, { fillMissing: true, forcePreview: refreshPreview });
    }
  } catch (error) {
    if (seq !== recommendSeq) return;
    invalidateStudio();
    state.recommendation = null;
    state.declarations = [];
    state.recommendWarnings = [];
    showAlert("global",error,refreshShopData);
  }
  state.recommendLoading = false;
  renderAll();
}

async function loadShop(id, { restoring = false } = {}) {
  resetWorkspace();
  state.shop = null;
  const requestShop = shopSeq;
  state.shopLoading = true;
  renderAll();
  showAlert("global", null);
  $("shopError").hidden = true;
  renderShop();
  try {
    const { data } = await api.getShop(id);
    if (requestShop !== shopSeq) return;
    store.setShopSession({ shopId: data.id, tenant: data.tenant, owner: data.owner || state.settings.devUser });
    state.shop = data;
    const draft = store.getDraft(shopKey(data));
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
    await refreshShopData({ refreshPreview: restoring });
  } catch (error) {
    if (requestShop !== shopSeq) return;
    if (error?.status === 404) {
      if (store.getShopSession()?.owner === state.settings.devUser) store.setShopSession(null);
      state.shop = null;
      $("shopError").textContent = "未找到已保存的门店（404），请重新建档。";
      $("shopError").hidden = false;
    } else {
      showAlert("global", error, () => loadShop(id, { restoring }));
      if (!state.shop) {
        $("shopError").textContent = `门店回读失败：${describeApiError(error).message}`;
        $("shopError").hidden = false;
      }
    }
    renderAll();
  } finally {
    if (requestShop !== shopSeq) return;
    state.shopLoading = false;
    renderShop();
  }
}

async function handleCreateShop(event) {
  event.preventDefault();
  const name = $("shopName").value.trim();
  if (!industries.has($("shopCategory").value)) return;
  if (!name) {
    $("shopError").textContent = "请填写店名。";
    $("shopError").hidden = false;
    return;
  }
  $("shopError").hidden = true;
  resetWorkspace();
  state.shop = null;
  const requestShop = shopSeq;
  state.shopLoading = true;
  renderAll();
  renderShop();
  try {
    const category = $("shopCategory").value;
    const { data, status } = state.correcting
      ? await api.correctShop(state.correcting.id,category)
      : await api.createShop({ name, category, identity:state.catalogReady });
    if (requestShop !== shopSeq) return;
    shopIndustry(data,category);
    state.correcting = null;
    store.setShopSession({ shopId: data.id, tenant: data.tenant, owner: data.owner || state.settings.devUser });
    state.shop = data;
    renderAll();
    announce(`门店 ${data.name} 创建成功（HTTP ${status}）`);
    await refreshShopData();
    $("photoFile").focus();
  } catch (error) {
    if (requestShop !== shopSeq) return;
    const info = describeApiError(error);
    $("shopError").textContent = `${info.title}：${info.message}`;
    $("shopError").hidden = false;
    showAlert("global", error, () => $("shopForm").requestSubmit());
  } finally {
    if (requestShop !== shopSeq) return;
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
  const owner = shopSeq;
  const previewUrl = trackObjectUrl(URL.createObjectURL(file));
  const [dims, buffer] = await Promise.all([readImageDimensions(file), file.arrayBuffer()]);
  if (owner !== shopSeq || $("photoFile").files?.[0] !== file) return;
  const sha256 = sha256Bytes(buffer);
  const check = validateImageFileMeta({ type: file.type, size: file.size, width: dims.width, height: dims.height });
  pendingFile = { file, ...dims, sha256, check, previewUrl };
  renderPrecheck();
}

function validUploadSlot(category,slot) {
  const options = declaredCategories(state.declarations,category);
  return options.length ? options.some(c=>c.id===slot || c.id===getCategory(slot).id && c.id!=="general") : acceptsSlot(category,slot);
}

async function uploadNewPhoto({ file, slot, width = 0, height = 0, sha256, idempotencyKey, slotToBind = "" }) {
  if (!state.shop) return null;
  if (!validUploadSlot(state.shop.category,slot)) {
    showAlert("global",Error("素材槽位与门店行业不匹配"));
    return null;
  }
  const owner = shopSeq, seq = previewSeq;
  const digest = sha256 || sha256Bytes(await file.arrayBuffer());
  if (owner !== shopSeq || (slotToBind && seq !== previewSeq)) return null;
  const entry = {
    id: newIdempotencyKey("pending"),
    file,
    slot,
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
  const owner = shopSeq, seq = previewSeq, key = state.selectedKey;
  entry.status = "uploading";
  entry.error = null;
  $("uploadError").hidden = true;
  renderPhotos();
  try {
    const { data, status } = await api.uploadShopPhoto({
      shopId: state.shop.id,
      slot: entry.slot,
      sha256: entry.sha256,
      size: entry.size,
      file: entry.file,
      idempotencyKey: entry.idempotencyKey,
    });
    const previewDataUrl = await readFileAsDataUrl(entry.file);
    if (owner !== shopSeq) return null;
    data.previewDataUrl = previewDataUrl;
    data.objectUrl = trackObjectUrl(URL.createObjectURL(entry.file));
    state.uploads = state.uploads.filter((item) => item.id !== entry.id);
    announce(`照片 ${entry.name} 已上传到槽位 ${data.slot}（HTTP ${status}）`);
    const bind = entry.slotToBind && seq === previewSeq;
    await refreshShopData();
    if (owner !== shopSeq) return null;
    if (bind && key === state.selectedKey && !state.bindings.some(b=>b.slot===entry.slotToBind && b.assetHash===data.sha256)) {
      bindSlot(entry.slotToBind, data.sha256);
    }
    return data;
  } catch (error) {
    if (owner !== shopSeq) return null;
    entry.status = [413, 415, 422].includes(error?.status) ? "invalid" : "error";
    entry.error = error;
    renderPhotos();
    $("uploadError").textContent = `${entry.status === "invalid" ? "不通过" : "上传失败"}：${describeApiError(error).message}`;
    $("uploadError").hidden = false;
    return null;
  }
}

async function handleUploadSubmit(event) {
  event.preventDefault();
  if (!pendingFile || !state.shop) return;
  if (!$("rightsConfirm").checked) {
    $("uploadError").textContent = "请先勾选本店素材授权。";
    $("uploadError").hidden = false;
    return;
  }
  if (!pendingFile.check.ok) return;
  const current = pendingFile;
  const photo = await uploadNewPhoto({
    file: current.file,
    slot: $("photoCategory").value,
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

function removeTemplate(key) {
  if (state.confirming || state.previewLoading || state.playbackLoading) return;
  const draft = store.getDraft(shopKey());
  delete state.itemByKey[key];
  for (const map of ["bindingsByKey","previewByKey","confirmationByKey","videoIdentityByKey"]) {
    if (draft[map]) delete draft[map][key];
  }
  draft.itemByKey = state.itemByKey;
  if (key === state.selectedKey) {
    clearTimeout(previewTimer);
    ++previewSeq;
    state.selectedKey = draft.selectedKey = "";
    state.bindings = draft.bindings = [];
    state.preview = state.previewSnapshot = state.confirmation = null;
    resetPlayedTracking();
    setupVideo(true);
  }
  store.saveDraft(shopKey(),draft);
  if (!state.selectedKey && Object.keys(state.itemByKey).length) {
    selectTemplate(Object.keys(state.itemByKey)[0]);
  } else renderAll();
}

function selectTemplate(key, { scroll = false } = {}) {
  clearTimeout(previewTimer);
  const match = state.recommendation?.matches.find((item) => item.key === key);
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

function restoreSelectedTemplate(key, { fillMissing = false, forcePreview = false } = {}) {
  const match = state.recommendation?.matches.find((item) => item.key === key);
  if (!match || !state.shop) return;
  const draft = store.getDraft(shopKey());
  invalidateStudio();
  const savedBindings = Array.isArray(draft.bindingsByKey?.[key])
    ? draft.bindingsByKey[key].filter((binding) => match.slots.some((slot) => slot.slot === binding.slot))
    : defaultBindingsForMatch(match, state.photos);

  if (fillMissing) {
    for (const slot of match.slots) {
      if (slot.slot==="person" && match.templateVersion==="hotpot-signature@1") continue;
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

  state.bindings = buildParams(match,savedBindings).bindings;
  if (!state.itemByKey[key]) {
    state.itemByKey[key] = newIdempotencyKey("item");
  }
  const savedPreview = draft.previewByKey?.[key];
  const savedConfirmation = draft.confirmationByKey?.[key] || null;
  const identityChanged = draft.videoIdentityByKey?.[key] !== videoIdentity(match);
  const bindingsUnchanged =
    !identityChanged &&
    matchesSnapshot(savedPreview,match,state.bindings,state.itemByKey[key],state.revisionByItem[state.itemByKey[key]]) &&
    canonicalJson(savedPreview.snapshot.bindings) === canonicalJson(state.bindings) &&
    savedPreview.preview?.hasVideo === match.hasVideo &&
    (!match.hasVideo || Boolean(savedPreview.preview?.videoUrl));

  resetPlayedTracking();
  if (bindingsUnchanged && (!forcePreview || savedConfirmation)) {
    state.preview = savedPreview.preview;
    state.previewSnapshot = savedPreview.snapshot;
    state.previewDirty = false;
    state.confirmation = savedConfirmation?.revision === state.preview.revision && savedConfirmation.paramsHash === state.previewSnapshot.paramsHash && savedConfirmation.item === state.preview.item ? savedConfirmation : null;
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
    resetPlayedTracking();
    video.pause();
    video.removeAttribute("src");
    video.removeAttribute("data-src");
    return;
  }
  if (forceReload || video.dataset.src !== src) {
    resetPlayedTracking();
    state.playedTrackKey = currentTrackKey();
    video.dataset.src = src;
    state.videoStatus = "loading";
    video.src = src;
    video.load();
  } else if (video.readyState >= 1) {
    state.videoStatus = "ready";
  }
}

function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(() => loadPreview(), 250);
}

async function loadPreview(retry=true) {
  const match = currentMatch();
  if (!match || !state.shop) return;
  invalidateStudio();
  const seq = previewSeq;
  state.itemByKey[state.selectedKey] ||= makeItemId(state.shop.id,match.templateId);
  const item = state.itemByKey[state.selectedKey];
  const current = captureContext(studioContext);
  const params = buildParams(match,state.bindings);
  const bindingsSnapshot = params.bindings;
  persistDraft();
  state.previewLoading = true;
  state.previewDirty = true;
  resetPlayedTracking();
  showAlert("studio", null);
  renderStudio();
  try {
    if (!match.hasVideo) {
      const { data } = await api.getShopPreview(state.shop.id);
      if (!current()) return;
      state.preview = data;
      state.previewSnapshot = {
        bindings: bindingsSnapshot,
        paramsHash: "",
        matchKey: state.selectedKey,
      };
      state.previewDirty = false;
      state.playback = null;
      persistDraft();
      renderAll();
      return;
    }

    const paramsHash = computeParamsHash(params);

    const { data } = await api.preview({
      tenant: state.shop.tenant,
      store: state.shop.id,
      item,
      expectedRevision: state.revisionByItem[item] || 0,
      ...params,
      bindings: bindingsSnapshot,
      paramsHash,
    });
    if (!current()) return;
    if (data.item !== item) throw Error("预览条目不匹配");
    state.preview = data;
    state.previewSnapshot = { identity:videoIdentity(match), bindings: bindingsSnapshot, paramsHash, matchKey: state.selectedKey };
    state.revisionByItem[item] = data.revision;
    state.previewDirty = false;
    resetPlayedTracking();
    state.playedTrackKey = currentTrackKey();
    persistDraft();
    if (data.videoUrl && $("originalVideo").dataset.src !== data.videoUrl) {
      setupVideo(true);
    }
    renderAll();
  } catch (error) {
    if (!current()) return;
    if (retry && error.status === 409) return refreshRevision(state.selectedKey,item);
    showAlert("studio", error, ()=>current() && loadPreview());
  } finally {
    if (seq === previewSeq) {
      state.previewLoading = false;
      renderStudio();
    }
  }
}

async function handleVideoError() {
  if (state.videoMode !== "server" || !currentMatch()?.hasVideo) return;
  resetPlayedTracking();
  state.videoStatus = "error";
  state.videoError = {
    message: "视频原片加载或解码失败（可能是鉴权过期、地址失效或格式不支持），confirmable=false，禁止确认。",
  };
  renderStudio();
}

async function requestPlayback() {
  const match = currentMatch();
  const video = $("originalVideo");
  if (state.confirmation || state.playbackLoading || !checkVideoPlayable(match).ok || state.videoError || video.error || !state.preview || state.preview.source !== "v1" || state.previewDirty || state.videoMode !== "server") return;
  syncPlayedRanges();
  const durationMs = effectiveDurationMs(match);
  const coverage = evaluatePlayedCoverage(state.playedRanges, durationMs);
  if (!video.ended || !coverage.covered) {
    showAlert(
      "studio",
      new Error(`暂不能申请播放凭证：${!video.ended ? "未真实播放至 ended" : coverage.reason}。该机制仅为本地流程完整性校验，不证明真人观看。`),
    );
    renderStudio();
    return;
  }
  ++previewSeq;
  const current = captureContext(studioContext);
  state.playbackLoading = true;
  showAlert("studio", null);
  renderStudio();
  try {
    const { data } = await api.playback(
      {
        tenant: state.shop.tenant,
        store: state.shop.id,
        item: state.preview.item,
        revision: state.preview.revision,
        originalId: match.originalId,
        originalVersion: match.originalVersion,
        sourceHash: match.sourceHash,
        templateVersion: match.templateVersion,
        sessionId: state.preview.sessionId,
      },
      { playedRanges: coverage.mergedRanges },
    );
    if (!current() || state.videoError) return;
    state.playback = {
      ...data,
      revision: state.preview.revision,
      videoIdentity: videoIdentity(match),
      playedRanges: coverage.mergedRanges,
    };
    announce("已获取完整播放凭证，可确认模板");
  } catch (error) {
    if (!current()) return;
    if (error.status === 409) return refreshRevision(state.selectedKey,state.preview.item);
    showAlert("studio", error, requestPlayback);
  } finally {
    if (current()) {
      state.playbackLoading = false;
      renderStudio();
    }
  }
}

function bindSlot(slotName, assetHash) {
  const index = state.bindings.findIndex((binding) => binding.slot === slotName);
  const next = { slot: slotName, assetHash, crop: normalizeCrop(state.bindings[index]?.crop) };
  if (index >= 0) state.bindings[index] = next;
  else state.bindings.push(next);
  invalidateStudio();
  persistDraft();
  renderAll();
  schedulePreview();
}

function updateCrop(slotName, crop) {
  crop = normalizeCrop(crop);
  const binding = state.bindings.find((item) => item.slot === slotName);
  if (!binding || binding.crop === crop) return;
  binding.crop = crop;
  invalidateStudio();
  persistDraft();
  renderAll();
  schedulePreview();
}

async function handleSlotAddPhoto(input) {
  const file = input.files?.[0];
  const slotName = input.dataset.slot;
  input.value = "";
  if (!file || !slotName) return;
  if (!$("rightsConfirm").checked) {
    showAlert("studio", new Error("请先在第 2 步勾选「素材授权」确认，再向槽位增选照片。"));
    $("uploadSection").scrollIntoView({ behavior: "smooth" });
    return;
  }
  const current = captureContext(studioContext);
  const dims = await readImageDimensions(file);
  if (!current()) return;
  const check = validateImageFileMeta({ type: file.type, size: file.size, width: dims.width, height: dims.height });
  if (!check.ok) {
    showAlert("studio", new Error(`不通过：${check.errors.join("；")}`));
    return;
  }
  await uploadNewPhoto({ file, slot: slotName, width: dims.width, height: dims.height, slotToBind: slotName });
}

async function handleConfirm() {
  const match = currentMatch();
  const gate = evaluateConfirmGate({
    category:state.shop?.category,
    shopReady: Boolean(state.shop),
    template: match,
    bindings: state.previewSnapshot?.bindings || state.bindings,
    photos: state.photos,
    preview: state.preview,
    previewDirty: state.previewDirty || state.previewLoading || Boolean(state.videoError),
    playback: state.playback,
    busy: state.confirming || state.playbackLoading,
  });
  if (
    !gate.allowed ||
    !checkVideoPlayable(match).ok ||
    state.videoError ||
    !state.preview ||
    state.preview.source !== "v1" ||
    !state.previewSnapshot ||
    !matchesSnapshot({preview:state.preview,snapshot:state.previewSnapshot},match,state.bindings,
      state.itemByKey[state.selectedKey],state.revisionByItem[state.preview.item]) ||
    !state.playback ||
    isPlaybackExpired(state.playback) ||
    state.playback.videoIdentity !== videoIdentity(match)
  ) {
    renderStudio();
    return;
  }
  ++previewSeq;
  const current = captureContext(studioContext);
  const event = state.playback.playbackEvent;
  state.confirming = true;
  showAlert("studio", null);
  renderStudio();
  try {
    const { data } = await api.confirm({
      tenant: state.shop.tenant,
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
    if (!current() || state.playback?.playbackEvent !== event) return;
    state.confirmation = {
      item:state.preview.item, paramsHash:state.previewSnapshot.paramsHash,
      store: state.shop.id,
      confirmation: data.confirmation,
      trace: data.trace,
      revision: state.preview.revision,
      templateKey: state.selectedKey,
    };
    persistDraft();
    updateCenter();
    state.playback = null;
    renderRecommendations();
    announce("模板已确认。本阶段不启动视频生成。");
  } catch (error) {
    if (!current()) return;
    if (error?.status === 409) {
      return refreshRevision(state.selectedKey,state.preview.item);
    } else if (error?.status === 403 && state.playback) {
      state.playback = null;
      showAlert("studio", error, requestPlayback);
    } else {
      showAlert("studio", error, handleConfirm);
    }
  } finally {
    if (current()) {
      state.confirming = false;
      renderStudio();
    }
  }
}

function bindEvents() {
  $("shopForm").addEventListener("submit", handleCreateShop);
  $("reloadShopButton").addEventListener("click", () => state.shop && loadShop(state.shop.id, { restoring: true }));
  $("correctCategory").onclick = ()=>{
    state.correcting = state.shop;
    $("shopName").value = state.shop.name;
    store.saveDraft(shopKey(),{});
    state.shop = null;
    resetWorkspace();
    renderAll();
    $("industrySearch").focus();
  };
  $("genericDemo").onclick = ()=>{
    state.generic = true;
    refreshShopData();
  };
  $("resetShopButton").addEventListener("click", () => {
    store.setShopSession(null);
    state.shop = null;
    resetWorkspace();
    showAlert("global", null);
    $("shopName").value = "";
    $("industrySearch").value = "";
    populateTypes("");
    renderAll();
    $("shopName").focus();
  });

  $("settingsForm").addEventListener("submit", (event) => {
    event.preventDefault();
    closeResult();
    const changed = state.settings.devUser !== $("settingDevUser").value.trim() ||
      state.settings.tenant !== $("settingTenant").value.trim();
    const useSaved = changed && $("settingToken").value.trim() === state.settings.token;
    state.settings = {
      devUser: $("settingDevUser").value.trim() || "employee",
      tenant: $("settingTenant").value.trim() || "local",
      token: $("settingToken").value.trim(),
    };
    store.saveSettings({...state.settings,token:useSaved ? undefined : state.settings.token});
    if (useSaved) $("settingToken").value = state.settings.token = store.getSettings().token;
    $("settingsSaved").textContent = "已保存";
    $("settingsPanel").open = false;
    setTimeout(() => { $("settingsSaved").textContent = ""; }, 2000);
    if (state.shop) loadShop(state.shop.id, { restoring: true });
    else {
      resetWorkspace();
      renderAll();
    }
  });

  $("industryGroup").replaceChildren(new Option("全部行业组",""),...catalog.filter(c=>shopTypes(c.group).length).map(c=>new Option(c.group,c.group)));
  populateTypes("");
  $("industrySearch").oninput = ()=>{
    populateTypes("",$("industrySearch").value);
    $("shopCategory").onchange();
  };
  $("industryGroup").onchange = ()=>{
    $("industrySearch").value = "";
    populateTypes($("industryGroup").value);
    $("shopCategory").onchange();
  };
  $("shopCategory").onchange = ()=>{
    state.shop = null;
    resetWorkspace();
    renderAll();
  };
  $("photoFile").addEventListener("change", handleFileSelect);
  $("rightsConfirm").addEventListener("change", renderPrecheck);
  $("uploadForm").addEventListener("submit", handleUploadSubmit);
  $("recommendRefresh").addEventListener("click", refreshShopData);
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
  video.addEventListener("error", handleVideoError);
  video.addEventListener("timeupdate", syncPlayedRanges);
  video.addEventListener("pause", syncPlayedRanges);
  video.addEventListener("seeked", syncPlayedRanges);
  video.addEventListener("ended", requestPlayback);
  $("replayVideoButton").addEventListener("click", () => {
    const video = $("originalVideo");
    resetPlayedTracking();
    state.playedTrackKey = currentTrackKey();
    video.currentTime = 0;
    video.play().catch(() => {});
    renderStudio();
  });
  $("syntheticVideoButton").addEventListener("click", () => {
    state.videoMode = state.videoMode === "synthetic" ? "server" : "synthetic";
    if (state.videoMode === "server") setupVideo(true);
    renderStudio();
  });
  $("confirmButton").addEventListener("click", handleConfirm);
}

async function init() {
  if (inspecting) {
    document.querySelector("main").hidden = true;
    document.querySelector("header").remove();
    $("inspection").hidden = false;
    $("inspection").append(panel);
    const form = $("inspectionForm");
    if (query.has("attempt")) $("locationInput").value = location.href;
    const snapshot = ()=>JSON.stringify(["locationInput","reviewTenant","reviewUser"].map(id=>$(id).value));
    form.oninput = form.onreset = ()=>{ closeResult(); $("reviewNotice").textContent = ""; };
    form.onsubmit = event=>{
      event.preventDefault();
      closeResult();
      $("reviewNotice").textContent = "";
      try {
        const link = new URL($("locationInput").value);
        if (link.origin !== location.origin) throw Error("请使用本站审片链接");
        const scope = {tenant:$("reviewTenant").value.trim(),store:link.searchParams.get("store")};
        const attempt = link.searchParams.get("attempt");
        const user = $("reviewUser").value.trim();
        const original = snapshot();
        const client = inspectionClient({...scope,attempt,devUser:user});
        openResult({scope,user,client,valid:()=>snapshot()===original},{attempt});
      } catch(e) { $("reviewNotice").textContent = e.message; }
    };
    return;
  }
  const settings = state.settings;
  $("settingDevUser").value = settings.devUser;
  $("settingTenant").value = settings.tenant;
  $("settingToken").value = settings.token;
  $("shopSubmit").disabled = true;
  $("photoFile").disabled = true;
  $("shopCategory").replaceChildren();
  try {
    const {data} = await api.getCatalog();
    configureCatalog(data);
    state.catalogReady = true;
    showAlert("global",null);
  } catch (error) {
    $("shopSubmit").disabled = true;
    $("shopCategory").replaceChildren();
    $("industryGroup").replaceChildren();
    showAlert("global",Error("行业目录服务不可用，请重试。"+error.message),init);
    return;
  }
  bindEvents();
  intakeWorkbench = mountIntakeWorkbench();
  renderAll();
  const saved = store.getShopSession();
  if (saved?.shopId) {
    if (state.settings.tenant !== saved.tenant) return;
    await loadShop(saved.shopId, { restoring: true });
  }
}

window.addEventListener("beforeunload", () => {
  releaseObjectUrls();
  stopSynthetic();
});

export function mountCenter(request, context) {
  const $ = id=>document.getElementById(id);
  const send = batchClient(request);
  let owner, batch, lines = [], busy = false, timer;
  const selection = ctx=>eligible(ctx.rows,ctx.scope.store);
  function render() {
    const ctx = context();
    $("center").hidden = !ctx;
    const key = ctx && JSON.stringify(["batch",ctx.mock,ctx.user,ctx.scope]);
    if (owner !== key) {
      clearTimeout(timer);
      closeResult();
      owner = key;
      lines = [];
      batch = "";
      $("batchMessage").textContent = "";
      try { batch = key && localStorage.getItem(key) || ""; } catch {}
      $("batchId").value = batch;
      if (batch) queueMicrotask(()=>run("status"));
    }
    if (!ctx) { $("submitBatch").disabled = true; return; }
    const {items,errors} = selection(ctx);
    $("candidates").textContent = [ctx.mock ? "显式模拟" : "本店", "可提交 "+items.length+" 条",
      ...items.map(i=>i.item+" r"+i.revision), ...errors, !ctx.rows.length ? "请先逐条播放并确认模板" : ""].filter(Boolean).join(" · ");
    $("submitBatch").disabled = busy || !items.length;
    $("refreshBatch").disabled = $("batchId").disabled = busy;
    if (activeResult && batch && lines.length && !lines.some(l=>l.attempt===activeResult.attempt))
      closeResult();
    const counts = new Map();
    $("lines").replaceChildren();
    for (const line of lines) {
      const row = ctx.rows.find(r=>r.item === line.item);
      const c = controls(line, row && (!row.valid || row.revision !== line.revision));
      counts.set(c.label,(counts.get(c.label)||0)+1);
      const article = document.createElement("article");
      const info = document.createElement("span");
      info.textContent = [line.lineId,line.item,"r"+line.revision,c.label,line.reason === "NONE" ? "" : line.reason,c.hint].filter(Boolean).join(" · ");
      article.append(info);
      for (const [op,title,allowed] of [["cancel","取消",c.cancel],["retry","重试",c.retry]]) {
        const button = document.createElement("button");
        button.className = "btn";
        button.textContent = title;
        button.title = allowed ? title : op === "cancel" ? "仅排队中可取消" : c.hint;
        button.disabled = busy || !allowed;
        button.onclick = ()=>run(op,line);
        article.append(button);
      }
      const open = document.createElement("button");
      open.className = "btn";
      open.textContent = "复核与交付";
      open.disabled = !line.attempt;
      open.onclick = ()=>openResult(ctx,line,row);
      article.append(open);
      if (!activeResult && sessionStorage.getItem("F5:"+owner) === line.attempt)
        openResult(ctx,line,row);
      $("lines").append(article);
    }
    $("counts").textContent = batch ? ["批次 "+batch,"共 "+lines.length+" 条", ...Array.from(counts,([k,v])=>k+" "+v),"仅排队中可取消"].join(" · ") : "";
  }

  async function run(op,line) {
    const ctx = context();
    if (busy || !ctx) return;
    const key = owner;
    const id = op === "restore" ? $("batchId").value.trim() : batch;
    if (op === "restore") {
      if (id !== batch) closeResult();
      op = "status";
    }
    const {items} = selection(ctx);
    const writing = op === "batch" || op === "retry";
    const current = captureContext(()=>[owner,shopSeq,context()?.user,context()?.scope,writing ? studioContext() : null,
      writing ? context()?.rows : null]);
    let checking;
    if (op === "batch" ? !items.length : !id) {
      $("batchMessage").textContent = op === "batch" ? "请先逐条确认" : "请输入批次 ID";
      return;
    }
    busy = true;
    clearTimeout(timer);
    $("batchMessage").textContent = "";
    render();
    try {
      if (!ctx.mock && writing) {
        const entries = line ? items.filter(e=>e.item===line.item && e.revision===line.revision) : items;
        if (!entries.length) throw Error("请重新确认当前条目");
        for (const entry of entries) {
          checking = entry;
          const {data} = await request(confirmationPath(ctx.scope.store,entry.item));
          if (!current()) return;
          const row = ctx.rows.find(r=>r.item===entry.item);
          if (!matchesConfirmation(data,entry,row))
            throw Object.assign(Error("确认已失效，请重新播放并确认"), {code:"STALE_CONFIRMATION"});
        }
        checking = null;
      }
      const fields = op === "batch" ? {items} : op === "status" ? {batch:id} :
        op === "cancel" ? {attempt:line.attempt} : {batch:id,lineId:line.lineId,attempt:line.attempt};
      const data = await send(op,ctx.scope,fields,current);
      if (!current()) return;
      if (line) {
        lines = lines.map(l=>l === line ? {...l,state:"unknown",reason:"待刷新"} : l);
        const status = await send("status",ctx.scope,{batch:id});
        if (current()) lines = status.lines;
      } else {
        batch = op === "batch" ? data.batch : id;
        lines = data.lines;
        if (op === "batch" || $("batchId").value === id) $("batchId").value = batch;
        try { localStorage.setItem(key,batch); } catch {}
        if (op === "batch") {
          const latest = await send("status",ctx.scope,{batch});
          if (current()) lines = latest.lines;
        }
      }
    } catch (e) {
      if (!current()) return;
      if (writing && (e.code==="STALE_CONFIRMATION" || e.status===409 || (checking && e.status===404))) {
        const stale = checking ? [checking] : items;
        const rows = stale.map(entry=>ctx.rows.find(row=>row.item===entry.item)).filter(Boolean);
        // Invalidate every affected row before starting any recovery reads.
        const draft = store.getDraft(shopKey());
        for (const row of rows) {
          if (draft.confirmationByKey) delete draft.confirmationByKey[row.key];
          if (draft.previewByKey) delete draft.previewByKey[row.key];
        }
        store.saveDraft(shopKey(),draft);
        const active = rows.find(row=>row.key===state.selectedKey);
        $("batchMessage").textContent = "确认已失效，请逐条重新预览、播放并确认";
        if (active) await refreshRevision(active.key,active.item);
        return;
      }
      if (key === owner && (e.status === 401 || e.code === "DENIED")) {
        closeResult();
        lines = [];
      }
      if (key === owner && ["REVOKED","STALE_CONFIRMATION"].includes(e.code))
        lines = lines.map(l=>e.code === "REVOKED" || !line || l === line ? {...l,reason:e.code} : l);
      if (key === owner) $("batchMessage").textContent = e.message+"，请手动刷新核实";
    } finally {
      busy = false;
      render();
      if (key !== owner && batch) queueMicrotask(()=>run("status"));
      else if (lines.some(l=>["queued","running","checking"].includes(l.state)))
        timer = setTimeout(()=>run("status"),5000);
    }
  }
  $("submitBatch").onclick = ()=>run("batch");
  $("refreshBatch").onclick = ()=>run("restore");
  return render;
}

import { signedAction, inspectionLink, inspectionClient, batchExclusion, verifyArtifact, parseResult, localMedia, decision, deliveryGate } from "./api.js";
import { batchFixture, reviewFixture, sample } from "./mock.js";

let activeResult;
const panel = document.createElement("section");
panel.className = "panel f5";
panel.hidden = true;
$("center").after(panel);

window.addEventListener("pagehide",closeResult);
function clearMedia() {
  panel.querySelectorAll("video").forEach(v=>{
    v.pause();
    v.removeAttribute("src");
    v.load();
    v.remove();
  });
  activeResult?.urls.splice(0).forEach(url=>URL.revokeObjectURL(url));
}

function closeResult() {
  if (activeResult) clearMedia();
  activeResult = null;
  panel.replaceChildren();
  panel.hidden = true;
}

const explanations = {
  LOGIN:"请重新登录", DENIED:"当前身份没有该门店或操作权限", REVOKED:"授权已撤销或过期",
  STALE_CONFIRMATION:"版本、快照或模板已变化，请重新确认", CONFLICT:"请求冲突，请刷新核实",
  NOT_IMPLEMENTED:"服务尚未实现此接口", NOT_FOUND:"未找到成片或服务尚未开放结果查询"
};

async function openResult(ctx,line,row,role="reviewer") {
  if (ctx.valid && !ctx.valid()) return;
  closeResult();
  const {scope,mock,user} = ctx;
  const {attempt} = line;
  const view = activeResult = {urls:[],attempt};
  const client = ctx.client || api;
  const current = ()=>activeResult === view && (!ctx.valid || ctx.valid());
  const request = mock ? reviewFixture(sessionStorage,scope,attempt,role) : client.batchRequest;
  const owner = JSON.stringify(["batch",mock,user,scope]);
  if (!ctx.client) sessionStorage.setItem("F5:"+owner,attempt);
  panel.hidden = false;
  panel.innerHTML = '<h2>成片复核与交付</h2><p role="status">正在核实门店与成片…</p>';
  if (mock) panel.querySelector("h2").textContent = "模拟/测试占位 · "+(ctx.category ? industries.get(ctx.category)?.name+"已模拟入批 · " : "")+"独立审片与下载";
  const message = panel.querySelector("p");
  const add = (tag,text,parent=panel)=>{
    const el = document.createElement(tag);
    el.textContent = text;
    parent.append(el);
    return el;
  };
  const reload = ()=>openResult(ctx,line,row,role);
  const button = (title,action,enabled=true)=>{
    const b = add("button",title);
    b.className = "btn";
    b.disabled = !enabled;
    b.onclick = async ()=>{
      if (!current()) return;
      const buttons = [...panel.querySelectorAll("button:enabled")];
      buttons.forEach(x=>x.disabled=true);
      try { await action(); }
      catch(e) {
        if (!current()) return;
        message.textContent = explanations[e.code] || e.message;
        if (e.status) {
          clearMedia();
          buttons.splice(1);
        }
      } finally { buttons.forEach(x=>x.disabled=false); }
    };
  };
  button("重新查询",reload);
  if (mock) {
    const select = add("select","");
    select.setAttribute("aria-label","模拟身份");
    for (const [id,name] of Object.entries({reviewer:"审核员",delivery:"交付员",staff:"员工"}))
      select.add(new Option("测试 · "+name,id,false,id===role));
    select.onchange = ()=>openResult(ctx,line,row,select.value);
  }
  panel.scrollIntoView({block:"start"});
  try {
    const path = "/api/shops/"+encodeURIComponent(scope.store)+"/attempts/"+encodeURIComponent(attempt)+"/result";
    const read = async ()=>{
      if (!current()) throw Error("已切换记录");
      const response = await request(path);
      if (!current()) throw Error("已切换记录");
      return parseResult(response.data,attempt);
    };
    const r = await read();
    if (!current()) return;
    const gate = deliveryGate(r);
    const blocked = r.issues.map(code=>code.toUpperCase()).find(code=>["REVOKED","STALE_CONFIRMATION","DENIED"].includes(code));
    const stale = row && (!row.valid || row.revision !== line.revision);
    const allowed = !ctx.client && !blocked && !stale && (!mock || role==="delivery");
    const labels = {passed:"通过",pending:"待审核",rejected:"驳回"};
    message.textContent = blocked ? explanations[blocked] : stale ? explanations.STALE_CONFIRMATION :
      !r.outputHash ? "暂无可用成片" : !gate.download ?
      (r.autoReview !== "passed" || r.humanReview !== "passed" ? "未通过双审，禁止下载" :
      !allowed ? "请由交付员办理交付或下载" : !r.deliveryId ? "待正式交付，暂不可下载" :
      "不可下载，请核实交付权限与授权有效期") : "双审通过，可正式下载";
    add("p",attempt+" · SHA256 "+(r.outputHash || "暂无摘要"));
    add("strong","自动检查（只读）"+labels[r.autoReview]+"　人工审核 "+labels[r.humanReview]);
    for (const issue of r.issues) add("p",explanations[issue] ||
      ({DEMO_CHECKS_PASSED:"测试样片 · 解码、黑帧检查通过",HUMAN_REJECTED:"人工驳回"})[issue] || issue);
    if (!mock && !ctx.client) button("复制审片链接",async ()=>{
      await navigator.clipboard.writeText(inspectionLink(location.href,scope.store,attempt));
      if (current()) message.textContent = "审片链接已复制";
    });
    const comparison = add("div","");
    comparison.className = "comparison";
    async function preview(title,path) {
      const box = add("div","",comparison);
      add("h4",title,box);
      const status = add("span","加载中…",box);
      try {
        if (!localMedia(path)) throw Error();
        const blob = mock ? sample(path) : await client.fetchMediaBlob(path);
        if (!current() || !blob.size) throw Error();
        const video = add("video","",box);
        video.controls = true;
        video.controlsList?.add("nodownload");
        video.onerror = ()=>status.textContent="视频不可播放";
        video.src = URL.createObjectURL(blob);
        view.urls.push(video.src);
        status.textContent = "";
      } catch { status.textContent = "不可用，请核实审片权限或刷新短时地址"; }
    }
    await Promise.all([preview("模板原片",!blocked && !stale && r.previewUrl && row?.original),
      preview("成片 · 仅复核预览",!blocked && !stale && r.outputHash && r.previewUrl)]);
    if (!current()) return;
    const keys = new Map();
    async function post(op,fields,accept="video/mp4",purpose="") {
      if (!current()) throw Error("已切换记录");
      const body = {...scope,...fields};
      const id = op+purpose+accept+JSON.stringify(body);
      if (!keys.has(id)) keys.set(id,newIdempotencyKey(op));
      const binary = op==="download";
      const {data} = await request("/v1/"+op,{method:"POST",body,binary,skipAccept:binary,
        headers:binary ? {Accept:accept} : {},idempotencyKey:keys.get(id)});
      if (!current()) throw Error("已切换记录");
      return data;
    }
    if (!blocked && !stale && gate.review && (mock || ctx.client && view.urls.length)) {
      const choice = add("select","");
      choice.setAttribute("aria-label","人工结论");
      choice.add(new Option("请选择人工结论",""));
      choice.add(new Option("通过","yes"));
      choice.add(new Option("驳回","no"));
      const reason = add("input","");
      reason.placeholder = "驳回原因（驳回必填）";
      button("提交审核",async ()=>{
        await post("review",decision(r,choice.value ? choice.value==="yes" : null,reason.value));
        if (current()) await reload();
      });
    } else if (!r.previewUrl) add("p","未获审片地址，当前身份无法预览或审核");
    if (ctx.client) {
      if (r.humanReview === "passed") message.textContent = "审核通过，请由店主办理交付";
      return;
    }
    add("h3","正式交付 · "+(r.deliveryId || "尚未交付"));
    button("正式交付",async ()=>{ await signedAction(read,post,r); if (current()) await reload(); },allowed && gate.deliver);
    for (const ext of ["mp4","json"]) button(ext==="mp4" ? "下载 MP4" : "下载 JSON 清单",async ()=>{
      const blob = await signedAction(read,post,r,ext==="json" ? "application/json" : "video/mp4");
      const file = await verifyArtifact(blob,ext,r);
      if (!current()) return;
      const a = document.createElement("a");
      a.href = URL.createObjectURL(file);
      a.download = attempt+"."+ext;
      a.click();
      setTimeout(()=>URL.revokeObjectURL(a.href),30000);
    },allowed && gate.download);
    if (r.deliveryId && !blocked) {
      const assets = [...new Set(row?.assets || [])].filter(h=>/^[a-f0-9]{64}$/.test(h));
      const target = add("select","");
      target.setAttribute("aria-label","撤销授权的输入素材摘要");
      for (const hash of assets) target.add(new Option(hash,hash));
      if (!assets.length) add("p","缺少已确认的素材摘要，无法撤销授权");
      button("撤销素材授权",async ()=>{
        const assetHash = target.value;
        if (!confirm("撤销已上传素材 "+assetHash+" 的授权？引用该素材的已确认条目将失效，排队和生成中的任务将被拦截，已交付链接将失效。确定继续？")) return;
        if (!(await post("revoke",{assetHash})).revoked) throw Error("未确认撤销");
        if (current()) await reload();
      },allowed && assets.length>0 && r.canDownload);
    }
    panel.scrollIntoView({block:"start"});
  } catch(e) { if (current()) message.textContent = explanations[e.code] || e.message; }
}

function splitTokens(value) {
  return [...new Set(String(value || "").split(/[,，、\n]+/).map((s) => s.trim()).filter(Boolean))];
}

function splitLines(value) {
  return String(value || "").split(/[\n,，]+/).map((s) => s.trim()).filter(Boolean);
}

export function mountIntakeWorkbench() {
  const intakeState = {
    videos: [],
    selectedId: "",
    sources: [],
    selectedGrantId: "",
    staged: null,
    sourcesLoaded: false,
    forbidden: new Set(),
    revokedIds: new Set(),
    matchForbidden: false,
    initialPairs: [],
    correctionPairs: [],
    assets: [],
    assetsShopId: "",
    selectedAssetIds: new Set(),
    matchResult: null,
    matchVideoId: "",
    authBlocked: new Set(),
    backendGap: "",
    localFile: null,
    previewUrl: "",
    busy: { sources: false, upload: false, intake: false, load: false, correct: false, review: false, match: false, assets: false },
    status: { sources: "", upload: "", intake: "", correct: "", review: "", match: "" },
  };
  const identityScope = () => [
    isMockMode,
    state.settings.tenant,
    state.settings.devUser,
    state.settings.token,
    shopSeq,
    state.shop?.id || "",
  ];
  const writeGuard = createAsyncGuard(identityScope);
  const sourcesGuard = createAsyncGuard(identityScope);
  const uploadGuard = createAsyncGuard(() => [
    ...identityScope(),
    intakeState.selectedGrantId,
    intakeState.localFile?.sha256 || "",
  ]);
  const assetsGuard = createAsyncGuard(identityScope);
  const detailGuard = createAsyncGuard(() => [...identityScope(), intakeState.selectedId]);
  const correctionIdem = createIdempotentAction("correct", () => [...identityScope(), intakeState.selectedId]);
  const reviewIdem = createIdempotentAction("review", () => [...identityScope(), intakeState.selectedId]);
  const matchGuard = createAsyncGuard(() => [
    ...identityScope(),
    intakeState.selectedId,
    $("intakeMatchChannel").value.trim(),
    $("intakeMatchObjective").value.trim(),
    [...intakeState.selectedAssetIds].sort(),
  ]);

  const selectedVideo = () => intakeState.videos.find((v) => v.videoId === intakeState.selectedId) || null;
  const selectedSource = () => intakeState.sources.find((s) => s.grantId === intakeState.selectedGrantId) || null;
  const setStatus = (key, text) => {
    intakeState.status[key] = text || "";
    const el = $({
      sources: "intakeSourcesStatus",
      upload: "intakeUploadStatus",
      intake: "intakeSubmitStatus",
      correct: "intakeCorrectionStatus",
      review: "intakeReviewStatus",
      match: "intakeMatchStatus",
    }[key]);
    if (el) el.textContent = intakeState.status[key];
  };

  function purgeRevokedVideo(videoId, message) {
    if (!videoId) return;
    intakeState.revokedIds.add(videoId);
    intakeState.authBlocked.add(videoId);
    intakeState.videos = intakeState.videos.filter((v) => v.videoId !== videoId);
    if (intakeState.selectedId === videoId) {
      intakeState.selectedId = "";
      syncCorrectionForm(null);
    }
    intakeState.matchResult = null;
    intakeState.matchVideoId = "";
    detailGuard.invalidate();
    matchGuard.invalidate();
    correctionIdem.reset();
    reviewIdem.reset();
    setStatus("correct", "");
    setStatus("review", "");
    setStatus("match", "相关视频授权已撤销或无权访问，旧匹配结果与复用入口已清空");
    setStatus("intake", message || `视频 ${videoId} 授权已撤销或无权访问（403 FORBIDDEN），已清空旧卡片、详情、版本历史与匹配结果，禁止生产/复用/入批`);
    render();
  }

  function noteApiError(key, error) {
    const info = describeApiError(error);
    setStatus(key, `${info.title}：${info.message}`);
    if (error?.status === 403) {
      if (key === "sources") intakeState.forbidden.add("sources");
      if (key === "upload") intakeState.forbidden.add("upload");
      if (key === "intake") intakeState.forbidden.add("intake");
      if (key === "correct") intakeState.forbidden.add("correct");
      if (key === "review") intakeState.forbidden.add("review");
      if (key === "match") {
        intakeState.matchForbidden = true;
        intakeState.matchResult = null;
        intakeState.matchVideoId = "";
        matchGuard.invalidate();
        setStatus("match", "当前身份无该门店匹配权限（需已授权门店成员身份，403 FORBIDDEN），旧匹配结果已清空");
      }
    }
    if (!isMockMode && (error?.status === 404 || error?.status === 501) &&
        (String(error?.path || "").startsWith("/api/videos") || String(error?.path || "").startsWith("/api/video-"))) {
      intakeState.backendGap = `${error.path} 返回 HTTP ${error.status}（${info.code}）：当前真实后端尚未注册视频入库服务（契约 a4f5d93），仅 GET /api/industry-catalog 可用。前端不会伪造来源、上传、入库、标注、复核或匹配成功。`;
      renderBackendNotice();
    }
  }

  function renderBackendNotice() {
    const box = $("intakeBackendNotice");
    box.hidden = !intakeState.backendGap;
    if (intakeState.backendGap) $("intakeBackendNoticeText").textContent = intakeState.backendGap;
  }

  function setView(view, { updateUrl = true } = {}) {
    const intake = view === "intake";
    $("productionView").hidden = intake;
    $("intakeView").hidden = !intake;
    $("tabProduction").classList.toggle("is-active", !intake);
    $("tabIntake").classList.toggle("is-active", intake);
    $("tabProduction").setAttribute("aria-selected", String(!intake));
    $("tabIntake").setAttribute("aria-selected", String(intake));
    if (updateUrl) {
      const url = new URL(window.location.href);
      if (intake) url.searchParams.set("view", "intake");
      else url.searchParams.delete("view");
      window.history.replaceState(null, "", url.pathname + url.search + url.hash);
    }
    if (intake) {
      render();
      if (!intakeState.sourcesLoaded && !intakeState.busy.sources && !intakeState.forbidden.has("sources")) refreshSources();
      if (state.shop && !intakeState.assets.length && !intakeState.busy.assets) refreshAssets();
    }
  }

  function applySelectedSource() {
    const source = selectedSource();
    uploadGuard.invalidate();
    if (source?.intake === "authorized_fetch") {
      intakeState.staged = {
        sourceRef: source.sourceRef,
        sourceHash: source.sourceHash,
        sourceEvidence: source.sourceEvidence,
      };
    } else {
      intakeState.staged = null;
    }
    setStatus("upload", "");
  }

  async function refreshSources() {
    const token = sourcesGuard.next();
    intakeState.busy.sources = true;
    setStatus("sources", "正在拉取 GET /api/video-sources…");
    render();
    try {
      const { data, mock } = await api.listVideoSources();
      if (!sourcesGuard.current(token)) return;
      intakeState.sources = data.sources;
      intakeState.sourcesLoaded = true;
      intakeState.forbidden.delete("sources");
      if (!data.sources.some((s) => s.grantId === intakeState.selectedGrantId)) {
        intakeState.selectedGrantId = data.sources[0]?.grantId || "";
      }
      applySelectedSource();
      setStatus("sources", data.sources.length
        ? `${mock ? "显式模拟" : "真实服务"}返回 ${data.sources.length} 项有效授权来源`
        : "当前身份暂无有效已登记授权来源，请联系授权管理员线下登记");
    } catch (error) {
      if (!sourcesGuard.current(token)) return;
      intakeState.sources = [];
      intakeState.staged = null;
      intakeState.sourcesLoaded = true;
      noteApiError("sources", error);
    } finally {
      if (sourcesGuard.current(token)) {
        intakeState.busy.sources = false;
        render();
      }
    }
  }

  function upsertVideo(video) {
    const index = intakeState.videos.findIndex((v) => v.videoId === video.videoId);
    if (index >= 0) intakeState.videos[index] = video;
    else intakeState.videos.unshift(video);
    intakeState.selectedId = video.videoId;
    syncCorrectionForm(video);
  }

  function syncCorrectionForm(video) {
    correctionIdem.reset();
    reviewIdem.reset();
    intakeState.correctionPairs = (video?.labels?.industries || []).map((p) => ({ ...p }));
    $("intakeCorrScenes").value = (video?.labels?.scenes || []).join(", ");
    $("intakeCorrSellingPoints").value = (video?.labels?.sellingPoints || []).join(", ");
    $("intakeCorrShots").value = (video?.labels?.shots || []).join(", ");
    $("intakeCorrReplaceableTypes").value = (video?.labels?.replaceableTypes || []).join(", ");
    $("intakeCorrEvidence").value = (video?.labels?.evidence || []).join("\n");
    $("intakeCorrConfidence").value = String(video?.labels?.confidence ?? 0);
    $("intakeCorrectionReason").value = "";
    $("intakeReviewReason").value = "";
    $("intakeReviewVerify").checked = false;
    renderTagPicker("correction");
  }

  function renderTagPicker(kind) {
    const isInitial = kind === "initial";
    const pairs = isInitial ? intakeState.initialPairs : intakeState.correctionPairs;
    const searchEl = $(isInitial ? "intakeInitialSearch" : "intakeCorrectionSearch");
    const groupEl = isInitial ? null : $("intakeCorrectionGroup");
    const resultsEl = $(isInitial ? "intakeInitialResults" : "intakeCorrectionResults");
    const selectedEl = $(isInitial ? "intakeInitialSelected" : "intakeCorrectionSelected");
    const query = searchEl.value.trim();
    const groupId = groupEl?.value || "";
    const matches = searchCatalogTags({ query, groupId, limit: query || groupId ? 120 : 45 });
    resultsEl.replaceChildren();
    if (!matches.length) {
      const empty = document.createElement("p");
      empty.className = "muted small";
      empty.textContent = "未找到匹配标签，请调整搜索词或行业组。";
      resultsEl.append(empty);
    }
    for (const item of matches) {
      const checked = pairs.some((p) => p.tagId === item.tagId);
      const label = document.createElement("label");
      label.className = `tag-option${item.active ? "" : " is-inactive"}`;
      const input = document.createElement("input");
      input.type = "checkbox";
      input.checked = checked;
      input.disabled = !item.active;
      input.dataset.tagId = item.tagId;
      input.dataset.groupId = item.groupId;
      const text = document.createElement("span");
      text.textContent = `${item.group} · ${item.tag}`;
      const meta = document.createElement("span");
      meta.className = "muted";
      meta.textContent = item.active ? (item.legacyKeys.length ? `旧:${item.legacyKeys.join("/")}` : "") : "已停用";
      label.append(input, text, meta);
      resultsEl.append(label);
    }
    selectedEl.replaceChildren();
    if (!pairs.length) {
      const hint = document.createElement("span");
      hint.className = "muted small";
      hint.textContent = isInitial ? "未选择行业（保持空数组，不预填门店行业）" : "未选择行业（industries=[]，未知行业不得批准）";
      selectedEl.append(hint);
    }
    for (const pair of pairs) {
      const found = searchCatalogTags({ query: pair.tagId, limit: 5 }).find((x) => x.tagId === pair.tagId);
      const chip = document.createElement("span");
      chip.className = "slot-chip chip-removable";
      chip.textContent = found ? `${found.group} · ${found.tag}` : pair.tagId;
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = "×";
      remove.setAttribute("aria-label", `移除 ${pair.tagId}`);
      remove.onclick = () => {
        const target = isInitial ? intakeState.initialPairs : intakeState.correctionPairs;
        const idx = target.findIndex((p) => p.tagId === pair.tagId);
        if (idx >= 0) target.splice(idx, 1);
        renderTagPicker(kind);
      };
      chip.append(remove);
      selectedEl.append(chip);
    }
  }

  function renderPrecheck() {
    const box = $("intakeFilePrecheck");
    box.replaceChildren();
    const video = $("intakeLocalPreview");
    if (!intakeState.localFile) {
      box.textContent = "尚未选择本地视频。选择后在浏览器本地计算 SHA-256，不会自动上传文件字节。";
      video.hidden = true;
      video.removeAttribute("src");
      return;
    }
    const { file, sha256, check } = intakeState.localFile;
    const meta = document.createElement("div");
    meta.textContent = `${file.name} · ${(file.size / 1024 / 1024).toFixed(2)} MiB · ${file.type || "未知类型"} · SHA-256 ${sha256.slice(0, 16)}…`;
    box.append(meta);
    for (const err of check.errors) {
      const p = document.createElement("div");
      p.className = "form-error";
      p.textContent = `不通过：${err}`;
      box.append(p);
    }
    if (check.ok) {
      const ok = document.createElement("div");
      ok.style.color = "var(--success)";
      ok.textContent = "本地文件预检通过；请点击「上传并暂存视频」获取受控 sourceRef 后再提交入库。";
      box.append(ok);
    }
  }

  function renderSources() {
    const source = selectedSource();
    const select = $("intakeSourceSelect");
    select.replaceChildren(
      new Option(intakeState.sources.length ? "请选择已授权来源" : "暂无可用授权来源", ""),
      ...intakeState.sources.map((s) => new Option(
        `${s.grantId} · ${s.intake === "manual_import" ? "手工上传" : "授权拉取"} · ${s.usage === "reference" ? "参考用途" : "可用于生产"} · ${new Date(s.expires * 1000).toLocaleDateString()} 到期`,
        s.grantId,
      )),
    );
    select.value = intakeState.selectedGrantId;
    select.disabled = intakeState.busy.sources || !intakeState.sources.length;

    const detail = $("intakeSourceDetail");
    detail.hidden = !source;
    detail.replaceChildren();
    if (source) {
      const lines = [
        `grantId=${source.grantId} · intake=${source.intake} · usage=${source.usage}`,
        `授权到期：${new Date(source.expires * 1000).toLocaleString()}（Unix ${source.expires}）`,
        ...(source.sourceRef ? [`登记对象键 sourceRef=${source.sourceRef}`, `登记摘要 sourceHash=${source.sourceHash}`, `登记凭证=${(source.sourceEvidence || []).join("；")}`] : []),
      ];
      for (const text of lines) {
        const div = document.createElement("div");
        div.textContent = text;
        detail.append(div);
      }
    }

    const isManual = source?.intake === "manual_import";
    $("intakeManualUploadBox").hidden = !isManual;
    $("intakeFetchBox").hidden = !source || isManual;
    $("intakeUploadButton").disabled = !isManual || !intakeState.localFile?.check.ok || intakeState.busy.upload || intakeState.forbidden.has("upload");
    $("intakeUploadButton").textContent = intakeState.busy.upload ? "上传暂存中…" : "上传并暂存视频";

    const stagedBox = $("intakeStagedBox");
    stagedBox.hidden = !intakeState.staged;
    stagedBox.replaceChildren();
    if (intakeState.staged) {
      for (const text of [
        `已就绪受控句柄 sourceRef=${intakeState.staged.sourceRef}`,
        `sourceHash=${intakeState.staged.sourceHash}`,
        ...(intakeState.staged.sourceEvidence ? [`sourceEvidence=${intakeState.staged.sourceEvidence.join("；")}`] : []),
      ]) {
        const div = document.createElement("div");
        div.textContent = text;
        stagedBox.append(div);
      }
    }

    const notice = $("intakeRoleNotice");
    notice.replaceChildren();
    if (intakeState.forbidden.has("sources") || intakeState.forbidden.has("intake")) {
      notice.textContent = "当前身份无运营来源/入库权限（403 FORBIDDEN）：复核员可在下方按 videoId 回读并审批，门店成员可直接使用下方按店匹配。";
    } else if (intakeState.forbidden.has("correct")) {
      notice.textContent = "当前身份无运营纠错权限（403 FORBIDDEN）：复核员可回读待审视频并执行复核通过/驳回。";
    } else if (intakeState.forbidden.has("review")) {
      notice.textContent = "当前身份可执行运营入库与标签纠错，但无复核员审批权限（403 FORBIDDEN）；复核通过/驳回需切换复核员身份。";
    } else {
      notice.textContent = `当前身份 ${state.settings.devUser || "employee"}（租户 ${state.settings.tenant}）：运营可拉取来源、上传入库与纠错，复核员可审批，门店成员可按授权门店匹配；权限以服务端实时核验为准。`;
    }
    $("intakeReferenceWarning").hidden = source?.usage !== "reference";
  }

  function renderList() {
    const list = $("intakeVideoList");
    list.replaceChildren();
    if (!intakeState.videos.length) {
      const empty = document.createElement("p");
      empty.className = "muted small";
      empty.textContent = isMockMode
        ? "显式模拟队列暂无视频。可在上方提交本地视频入库，或使用 intake.examples.json 的 fixture:clip 体验复核流程。"
        : "真实队列暂无本会话入库记录。可提交入库或按 videoId 回读；若后端未注册 /api/videos，将如实显示接口未开放。";
      list.append(empty);
      return;
    }
    for (const video of intakeState.videos) {
      const labelInfo = describeVideoLabels(video.labels, video.review);
      const card = document.createElement("article");
      card.className = `video-card${video.videoId === intakeState.selectedId ? " is-selected" : ""}${labelInfo.warning ? " is-warning" : ""}`;
      const head = document.createElement("div");
      head.className = "video-card-head";
      const title = document.createElement("strong");
      title.textContent = `${video.videoId} · r${video.revision} · ${video.sourceRef}`;
      const badges = document.createElement("div");
      badges.className = "row-actions";
      const items = [
        video.usage === "reference" ? ["pill-warning", "参考用途 · 禁止生成/入批"] : ["pill-info", "可用于生产（须复核通过）"],
        video.review === "approved" ? ["pill-success", "复核通过"] : video.review === "rejected" ? ["pill-error", "复核已驳回"] : ["pill-warning", "待复核 pending"],
        !video.labels.industries.length
          ? ["pill-warning", `待纠正 · 未知行业 · ${labelInfo.confidenceText}`]
          : labelInfo.warning
            ? ["pill-warning", `${labelInfo.industryText} · ${labelInfo.confidenceText}`]
            : ["pill-success", labelInfo.confidenceText],
      ];
      if (intakeState.authBlocked.has(video.videoId)) items.push(["pill-error", "授权已撤销/无权"]);
      for (const [cls, text] of items) {
        const pill = document.createElement("span");
        pill.className = `pill ${cls}`;
        pill.textContent = text;
        badges.append(pill);
      }
      head.append(title, badges);
      const actions = document.createElement("div");
      actions.className = "row-actions";
      const open = document.createElement("button");
      open.type = "button";
      open.className = "btn btn-small";
      open.textContent = video.videoId === intakeState.selectedId ? "正在复核此视频" : "查看标签、纠正与历史";
      open.onclick = () => {
        intakeState.selectedId = video.videoId;
        intakeState.matchResult = null;
        detailGuard.invalidate();
        matchGuard.invalidate();
        syncCorrectionForm(video);
        render();
      };
      actions.append(open);
      card.append(head, actions);
      list.append(card);
    }
  }

  function renderDetail() {
    const panel = $("intakeDetailPanel");
    const video = selectedVideo();
    panel.hidden = !video;
    if (!video) {
      $("intakeDetailTitle").textContent = "视频详情";
      for (const id of ["intakeDetailBadges", "intakeDetailMeta", "intakeGateBox", "intakeDetailLabels", "intakeReviewHints", "intakeHistoryList"]) {
        $(id).replaceChildren();
      }
      $("intakeCurrentRevision").textContent = "";
      return;
    }
    $("intakeDetailTitle").textContent = `视频 ${video.videoId}（当前版本 r${video.revision}）`;
    const badges = $("intakeDetailBadges");
    badges.replaceChildren();
    const labelInfo = describeVideoLabels(video.labels, video.review);
    for (const [cls, text] of [
      ["pill-neutral", `tenant=${video.tenant}`],
      ["pill-neutral", `grantId=${video.grantId}`],
      [video.usage === "reference" ? "pill-warning" : "pill-info", video.usage === "reference" ? "参考用途 · 禁止生成/入批" : "production · 可用于生产"],
      [video.review === "approved" ? "pill-success" : video.review === "rejected" ? "pill-error" : "pill-warning", `复核状态：${video.review}`],
      [labelInfo.warning ? "pill-warning" : "pill-success", `${labelInfo.industryText} · ${labelInfo.confidenceText}`],
    ]) {
      const pill = document.createElement("span");
      pill.className = `pill ${cls}`;
      pill.textContent = text;
      badges.append(pill);
    }
    const meta = $("intakeDetailMeta");
    meta.replaceChildren();
    for (const line of [
      `intake=${video.intake} · sourceRef=${video.sourceRef}`,
      `sourceHash=${video.sourceHash}`,
      `sourceEvidence=${video.sourceEvidence.join("；")}`,
    ]) {
      const div = document.createElement("div");
      div.className = "small";
      div.textContent = line;
      meta.append(div);
    }

    const gate = evaluateVideoProductionGate(video, {
      shop: state.shop,
      catalogVersion: catalogIdentity.version,
      revoked: intakeState.authBlocked.has(video.videoId),
    });
    const gateBox = $("intakeGateBox");
    gateBox.replaceChildren();
    gateBox.className = `alert compact-alert ${gate.allowed ? "alert-success" : "alert-warning"}`;
    const gateTitle = document.createElement("strong");
    gateTitle.textContent = gate.allowed ? "生产门禁：可用于生产（仍须服务端按店匹配与模板核验）" : "生产门禁：已禁用生产 / 生成 / 入批";
    const gateList = document.createElement("ul");
    gateList.className = "gate-reasons";
    for (const reason of gate.reasons.length ? gate.reasons : ["已通过复核且用途为 production；每次匹配/生成仍由服务端重查实时授权"]) {
      const li = document.createElement("li");
      li.textContent = reason;
      gateList.append(li);
    }
    const gateWrap = document.createElement("div");
    gateWrap.append(gateTitle, gateList);
    gateBox.append(gateWrap);

    const summary = $("intakeDetailLabels");
    summary.replaceChildren();
    const industryNames = video.labels.industries.map((pair) => {
      const found = [...industries.values()].find((c) => c.tagId === pair.tagId);
      return found ? `${found.group} · ${found.tag}（${pair.tagId}）` : `${pair.groupId}/${pair.tagId}`;
    });
    for (const [label, value, warn] of [
      ["行业大类/细分 industries", industryNames.length ? industryNames.join("；") : "未知行业（空数组，禁止直接批准）", !industryNames.length || industryNames.length > 1],
      ["场景 scenes", video.labels.scenes.join("、") || "未标注", false],
      ["卖点 sellingPoints", video.labels.sellingPoints.join("、") || "未标注", false],
      ["镜头 shots", video.labels.shots.join("、") || "未标注", false],
      ["可替换类型 replaceableTypes", video.labels.replaceableTypes.join("、") || "未标注", false],
      ["标注依据 evidence", video.labels.evidence.join("；"), false],
      ["整组置信度 confidence", labelInfo.confidenceText, labelInfo.low],
    ]) {
      const row = document.createElement("div");
      if (warn) row.className = "is-low";
      const strong = document.createElement("strong");
      strong.textContent = `${label}：`;
      row.append(strong, document.createTextNode(value));
      summary.append(row);
    }

    renderReviewForm();
    renderHistory(video);
  }

  function renderReviewForm() {
    const video = selectedVideo();
    if (!video) return;
    const decision = $("intakeReviewDecision").value;
    const reason = $("intakeReviewReason").value;
    const verified = $("intakeReviewVerify").checked;
    const gate = evaluateReviewGate(video, { decision, reason, verified });
    $("intakeReviewVerifyRow").hidden = !(decision === "approved" && gate.needsVerification);
    const hints = $("intakeReviewHints");
    hints.replaceChildren();
    const activeHints = gate.reasons.length ? gate.reasons : [
      decision === "approved" ? "复核通过后将记录服务端 actor、Unix 时间与前后标签快照，可用于生产匹配" : "驳回后须重新提交标签纠正才能再次进入待复核",
    ];
    for (const text of activeHints) {
      const li = document.createElement("li");
      li.textContent = text;
      hints.append(li);
    }
    $("intakeReviewSubmit").disabled = !gate.allowed || intakeState.busy.review || intakeState.forbidden.has("review");
    $("intakeReviewSubmit").textContent = intakeState.busy.review ? "提交中…" : decision === "approved" ? "复核通过" : "复核驳回";
    $("intakeCorrectionSubmit").disabled = intakeState.busy.correct || intakeState.forbidden.has("correct");
    $("intakeCorrectionSubmit").textContent = intakeState.busy.correct ? "提交中…" : "提交标签纠正";
    $("intakeMatchSelected").disabled = !state.shop || intakeState.busy.match || intakeState.matchForbidden;
    $("intakeVideoMatchHint").textContent = intakeState.matchForbidden
      ? "当前身份无按店匹配权限（403 FORBIDDEN）：请切换已授权门店成员身份（如 clerk）。"
      : state.shop
        ? `当前门店：${state.shop.name}（${state.shop.id}）· 行业 ${industries.get(state.shop.category)?.tag || state.shop.category}（按店匹配需门店成员身份）`
        : "尚未选择门店：请先在「门店短视频制作」建档，视频入库与复核无需门店。";
  }

  function renderHistory(video) {
    $("intakeCurrentRevision").textContent = `当前版本 r${video.revision} · catalogVersion=${video.labels.catalogVersion}`;
    const box = $("intakeHistoryList");
    box.replaceChildren();
    if (!video.history.length) {
      const empty = document.createElement("p");
      empty.className = "muted small";
      empty.textContent = "暂无历史事件（新入库记录 revision=1、history=[]）。";
      box.append(empty);
      return;
    }
    const actionNames = { correct: "标签纠正", approved: "复核通过", rejected: "复核驳回" };
    for (const event of [...video.history].reverse()) {
      const item = document.createElement("article");
      item.className = "history-event";
      const head = document.createElement("div");
      head.className = "row-actions";
      for (const text of [`r${event.revision}`, actionNames[event.action] || event.action, `操作人 ${event.actor}`, new Date(event.at * 1000).toLocaleString()]) {
        const pill = document.createElement("span");
        pill.className = "pill pill-neutral";
        pill.textContent = text;
        head.append(pill);
      }
      const reason = document.createElement("p");
      reason.textContent = `理由：${event.reason}`;
      reason.style.margin = "6px 0 0";
      const diff = diffVideoLabels(event.before, event.after);
      const ul = document.createElement("ul");
      for (const change of diff.changes) {
        const li = document.createElement("li");
        li.textContent = change;
        ul.append(li);
      }
      item.append(head, reason, ul);
      box.append(item);
    }
  }

  function renderMatch() {
    const shop = state.shop;
    $("intakeMatchShop").value = shop ? `${shop.name}（${shop.id} · ${industries.get(shop.category)?.tag || shop.category}）` : "";
    $("intakeMatchButton").disabled = !shop || intakeState.busy.match || intakeState.busy.assets || intakeState.matchForbidden;
    $("intakeMatchButton").textContent = intakeState.busy.match
      ? "匹配中…"
      : intakeState.matchForbidden ? "无门店成员匹配权限（403）" : "按当前门店匹配";
    $("intakeRefreshAssets").disabled = !shop || intakeState.busy.assets;
    const assetsBox = $("intakeMatchAssets");
    assetsBox.replaceChildren();
    if (!shop) {
      assetsBox.textContent = "请先在「门店短视频制作」创建或选择门店。";
    } else if (!intakeState.assets.length) {
      assetsBox.textContent = "本店暂无可用已授权素材，可先上传照片或点击「刷新本店素材」。";
    } else {
      for (const asset of intakeState.assets) {
        const label = document.createElement("label");
        label.className = "slot-chip chip-removable";
        const input = document.createElement("input");
        input.type = "checkbox";
        input.checked = intakeState.selectedAssetIds.has(asset.id);
        input.onchange = () => {
          if (input.checked) intakeState.selectedAssetIds.add(asset.id);
          else intakeState.selectedAssetIds.delete(asset.id);
          matchGuard.invalidate();
          intakeState.matchResult = null;
          renderMatchResult();
        };
        label.append(input, document.createTextNode(`${asset.slot} · ${asset.name}`));
        assetsBox.append(label);
      }
    }
    renderMatchResult();
  }

  function renderMatchResult() {
    const box = $("intakeMatchResult");
    box.replaceChildren();
    const result = intakeState.matchResult;
    if (!result) return;
    if (result.status === "matched") {
      const visibleHits = result.matches.filter((hit) => !intakeState.revokedIds.has(hit.videoId));
      if (!visibleHits.length) {
        const blocked = document.createElement("div");
        blocked.className = "alert alert-warning compact-alert";
        blocked.textContent = "命中候选均已被撤权或无权访问（403），旧候选与复用入口已清空，禁止生产使用。";
        box.append(blocked);
        return;
      }
      for (const hit of visibleHits) {
        const card = document.createElement("article");
        card.className = "match-hit";
        card.dataset.videoId = hit.videoId;
        const cost = hit.costMinor === null ? "费用待人工核对（costMinor=null）" : `费用 ${hit.costMinor} 分`;
        card.textContent = `命中视频 ${hit.videoId} · r${hit.revision} · 模板 ${hit.templateVersion} · ${cost} · 命中依据：${hit.reasons.join("、")}。仅作适配参考，不授予生成权或付款权限。`;
        box.append(card);
      }
      return;
    }
    const warning = document.createElement("div");
    warning.className = "alert alert-warning compact-alert";
    const wrap = document.createElement("div");
    const title = document.createElement("strong");
    title.textContent = "无匹配（no_match）· 具体原因";
    const ul = document.createElement("ul");
    ul.className = "gate-reasons";
    const video = intakeState.videos.find((v) => v.videoId === intakeState.matchVideoId) || selectedVideo();
    for (const reason of explainNoMatch({ result, video, shop: state.shop, revoked: video ? intakeState.authBlocked.has(video.videoId) : false })) {
      const li = document.createElement("li");
      li.textContent = reason;
      ul.append(li);
    }
    wrap.append(title, ul);
    warning.append(wrap);
    box.append(warning);
  }

  function render() {
    $("intakeMockBanner").hidden = !isMockMode;
    renderBackendNotice();
    const shop = state.shop;
    $("intakeShopContext").textContent = shop
      ? `当前门店：${shop.name}（入库不预填该店行业）`
      : "未选择门店（可独立入库，匹配前需建档）";
    $("intakeShopContext").className = `pill ${shop ? "pill-success" : "pill-neutral"}`;
    $("intakeRefreshSources").disabled = intakeState.busy.sources;
    $("intakeRefreshSources").textContent = intakeState.busy.sources ? "拉取中…" : "拉取已授权来源";
    $("intakeInitialIndustryBox").hidden = $("intakeAutoMode").checked;
    $("intakeSubmit").disabled = intakeState.busy.intake || !selectedSource() || !intakeState.staged || intakeState.forbidden.has("intake");
    $("intakeSubmit").textContent = intakeState.busy.intake
      ? "入库提交中…"
      : $("intakeAutoMode").checked ? "提交入库并自动标注" : "提交入库（含待核建议标签）";
    renderSources();
    renderList();
    renderDetail();
    renderMatch();
    if (!$("intakeView").hidden && shop && intakeState.assetsShopId !== shop.id && !intakeState.busy.assets) {
      refreshAssets();
    }
  }

  async function handleFileSelect() {
    const file = $("intakeVideoFile").files?.[0] || null;
    if (intakeState.previewUrl) {
      URL.revokeObjectURL(intakeState.previewUrl);
      intakeState.previewUrl = "";
    }
    intakeState.staged = null;
    uploadGuard.invalidate();
    if (!file) {
      intakeState.localFile = null;
      renderPrecheck();
      render();
      return;
    }
    const token = uploadGuard.next();
    const check = validateVideoFileMeta({ type: file.type, name: file.name, size: file.size });
    const buffer = await file.arrayBuffer();
    if (!uploadGuard.current(token) || $("intakeVideoFile").files?.[0] !== file) return;
    const sha256 = sha256Bytes(buffer);
    intakeState.localFile = { file, sha256, check };
    intakeState.previewUrl = URL.createObjectURL(file);
    $("intakeLocalPreview").src = intakeState.previewUrl;
    $("intakeLocalPreview").hidden = !check.ok;
    renderPrecheck();
    render();
  }

  async function handleUploadVideo() {
    const source = selectedSource();
    const local = intakeState.localFile;
    if (!source || source.intake !== "manual_import" || !local?.check.ok) {
      setStatus("upload", "请先选择手工上传授权来源与有效 MP4 文件");
      return;
    }
    const token = uploadGuard.next();
    intakeState.busy.upload = true;
    intakeState.staged = null;
    setStatus("upload", "正在上传二进制至 POST /api/video-uploads…");
    render();
    try {
      const { data, status, mock } = await api.uploadVideo({
        file: local.file,
        grantId: source.grantId,
        usage: source.usage,
      });
      if (!uploadGuard.current(token)) return;
      intakeState.staged = data;
      setStatus("upload", `${mock ? "显式模拟" : "真实服务"}暂存成功（HTTP ${status}）：${data.sourceRef}`);
    } catch (error) {
      if (!uploadGuard.current(token)) return;
      intakeState.staged = null;
      noteApiError("upload", error);
    } finally {
      if (uploadGuard.current(token)) {
        intakeState.busy.upload = false;
        render();
      }
    }
  }

  async function handleIntakeSubmit(event) {
    event.preventDefault();
    const source = selectedSource();
    const staged = intakeState.staged;
    if (!source || !staged) {
      setStatus("intake", "请先拉取并选择已授权来源，手工上传项须先完成「上传并暂存视频」");
      return;
    }
    const autoMode = $("intakeAutoMode").checked;
    const metadata = {};
    for (const [id, key] of [["intakeMetaTitle", "title"], ["intakeMetaDescription", "description"], ["intakeMetaSubtitles", "subtitles"]]) {
      const value = $(id).value.trim();
      if (value) metadata[key] = value;
    }
    const payload = {
      intake: source.intake,
      sourceRef: staged.sourceRef,
      ...(staged.sourceHash ? { sourceHash: staged.sourceHash } : {}),
      ...(staged.sourceEvidence ? { sourceEvidence: staged.sourceEvidence } : {}),
      grantId: source.grantId,
      usage: source.usage,
      ...(Object.keys(metadata).length ? { metadata } : {}),
      ...(autoMode ? {} : {
        labels: {
          catalogVersion: catalogIdentity.version || 1,
          industries: intakeState.initialPairs.map((p) => ({ ...p })),
          scenes: splitTokens($("intakeScenes").value),
          sellingPoints: splitTokens($("intakeSellingPoints").value),
          shots: splitTokens($("intakeShots").value),
          replaceableTypes: splitTokens($("intakeReplaceableTypes").value),
          evidence: splitLines($("intakeLabelEvidence").value),
          confidence: Number($("intakeConfidence").value),
        },
      }),
    };
    const token = writeGuard.next();
    intakeState.busy.intake = true;
    setStatus("intake", `正在提交同源 POST /api/videos（${autoMode ? "省略 labels，由服务端自动标注" : "含待核建议标签"}）…`);
    render();
    try {
      const { data, status, mock } = await api.intakeVideo(payload);
      if (!writeGuard.current(token)) return;
      upsertVideo(data);
      setStatus("intake", `${mock ? "显式模拟" : "真实服务"}已入库（HTTP ${status}）：${data.videoId} · r${data.revision} · 待复核${autoMode ? "，已触发自动标注，未知行业请先纠正" : ""}`);
      $("intakeVideoList").scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (error) {
      if (!writeGuard.current(token)) return;
      noteApiError("intake", error);
    } finally {
      if (writeGuard.current(token)) {
        intakeState.busy.intake = false;
        render();
      }
    }
  }

  async function handleLoadVideo(event) {
    event.preventDefault();
    const id = $("intakeLoadId").value.trim();
    if (!id) return;
    const token = writeGuard.next();
    intakeState.busy.load = true;
    setStatus("intake", `正在回读 ${id}…`);
    render();
    try {
      const { data } = await api.getVideo(id);
      if (!writeGuard.current(token)) return;
      upsertVideo(data);
      setStatus("intake", `已回读 ${data.videoId}（r${data.revision} · ${data.review}）`);
    } catch (error) {
      if (!writeGuard.current(token)) return;
      if (error?.status === 403) {
        purgeRevokedVideo(id);
        return;
      }
      noteApiError("intake", error);
    } finally {
      if (writeGuard.current(token)) {
        intakeState.busy.load = false;
        render();
      }
    }
  }

  async function handleCorrectionSubmit(event) {
    event.preventDefault();
    const video = selectedVideo();
    if (!video) return;
    const reason = $("intakeCorrectionReason").value.trim();
    if (!reason) {
      setStatus("correct", "请填写纠正原因");
      return;
    }
    const payload = {
      expectedRevision: video.revision,
      reason,
      labels: {
        catalogVersion: catalogIdentity.version || video.labels.catalogVersion,
        industries: intakeState.correctionPairs.map((p) => ({ ...p })),
        scenes: splitTokens($("intakeCorrScenes").value),
        sellingPoints: splitTokens($("intakeCorrSellingPoints").value),
        shots: splitTokens($("intakeCorrShots").value),
        replaceableTypes: splitTokens($("intakeCorrReplaceableTypes").value),
        evidence: splitLines($("intakeCorrEvidence").value),
        confidence: Number($("intakeCorrConfidence").value),
      },
    };
    const { key, body } = correctionIdem.prepare(payload);
    const token = detailGuard.next();
    intakeState.busy.correct = true;
    setStatus("correct", `正在基于 r${video.revision} 提交全量纠正（键 ${key}，同体网络重试复用原键）…`);
    renderReviewForm();
    try {
      const { data, headers } = await api.correctVideo(video.videoId, body, { idempotencyKey: key });
      if (!detailGuard.current(token)) return;
      upsertVideo(data);
      const replayed = headers?.get?.("Idempotent-Replay") === "true";
      setStatus("correct", replayed
        ? `同键同体重放成功：返回原 r${data.revision} 快照，历史未重复追加`
        : `已生成 r${data.revision}，状态重置为 pending，原确认与推荐已失效`);
    } catch (error) {
      if (!detailGuard.current(token)) return;
      if (error?.status === 403) {
        intakeState.forbidden.add("correct");
        setStatus("correct", "纠错返回 403 FORBIDDEN，正在核实视频读取权限…");
        try {
          const { data } = await api.getVideo(video.videoId);
          if (!detailGuard.current(token)) return;
          upsertVideo(data);
          setStatus("correct", "当前身份无运营纠错权限（403 FORBIDDEN），请切换运营身份");
          render();
        } catch (readError) {
          if (!detailGuard.current(token)) return;
          if (readError?.status === 403) purgeRevokedVideo(video.videoId);
          else setStatus("correct", "当前身份无运营纠错权限（403 FORBIDDEN）");
        }
        return;
      }
      else if (error?.status === 409) setStatus("correct", "修订版本或目录已过期，或同键请求体不一致（409 CONFLICT），请重新回读最新视频后再纠正");
      else if (error?.kind === "network") setStatus("correct", "网络中断或响应丢失，服务端可能已写入；保持内容不变直接点击「提交标签纠正」重试将复用原幂等键，不会重复追加历史");
      else noteApiError("correct", error);
    } finally {
      if (detailGuard.current(token)) {
        intakeState.busy.correct = false;
        render();
      }
    }
  }

  async function handleReviewSubmit(event) {
    event.preventDefault();
    const video = selectedVideo();
    if (!video) return;
    const decision = $("intakeReviewDecision").value;
    const reason = $("intakeReviewReason").value.trim();
    const verified = $("intakeReviewVerify").checked;
    const gate = evaluateReviewGate(video, { decision, reason, verified });
    if (!gate.allowed) {
      setStatus("review", gate.reasons.join("；"));
      renderReviewForm();
      return;
    }
    const payload = { expectedRevision: video.revision, decision, reason };
    const { key, body } = reviewIdem.prepare(payload);
    const token = detailGuard.next();
    intakeState.busy.review = true;
    setStatus("review", `正在提交复核结论（键 ${key}，同体网络重试复用原键）…`);
    renderReviewForm();
    try {
      const { data, headers } = await api.reviewVideo(video.videoId, body, { idempotencyKey: key });
      if (!detailGuard.current(token)) return;
      upsertVideo(data);
      const replayed = headers?.get?.("Idempotent-Replay") === "true";
      setStatus("review", replayed
        ? `同键同体重放成功：返回原 r${data.revision} 快照，历史未重复追加`
        : `复核${decision === "approved" ? "通过" : "驳回"}已记录（r${data.revision}，操作人 ${data.history.at(-1)?.actor}）`);
    } catch (error) {
      if (!detailGuard.current(token)) return;
      if (error?.status === 403) {
        intakeState.forbidden.add("review");
        setStatus("review", "审批返回 403 FORBIDDEN，正在核实视频读取权限…");
        try {
          const { data } = await api.getVideo(video.videoId);
          if (!detailGuard.current(token)) return;
          upsertVideo(data);
          setStatus("review", "当前 X-Dev-User 无复核员权限（403 FORBIDDEN），请切换复核员身份");
          render();
        } catch (readError) {
          if (!detailGuard.current(token)) return;
          if (readError?.status === 403) purgeRevokedVideo(video.videoId);
          else setStatus("review", "当前 X-Dev-User 无复核员权限（403 FORBIDDEN）");
        }
        return;
      } else if (error?.status === 409) setStatus("review", "状态或修订已变化，或同键请求体不一致（409 CONFLICT），请重新回读核实");
      else if (error?.kind === "network") setStatus("review", "网络中断或响应丢失，服务端可能已写入 r3；保持结论与理由不变直接点击「复核通过」重试将复用原幂等键恢复结果，不会重复追加历史");
      else noteApiError("review", error);
    } finally {
      if (detailGuard.current(token)) {
        intakeState.busy.review = false;
        render();
      }
    }
  }

  async function refreshAssets() {
    const shop = state.shop;
    if (!shop) {
      intakeState.assets = [];
      intakeState.assetsShopId = "";
      intakeState.selectedAssetIds.clear();
      renderMatch();
      return;
    }
    const token = assetsGuard.next();
    intakeState.busy.assets = true;
    renderMatch();
    try {
      const { data } = await api.listShopPhotos(shop.id);
      if (!assetsGuard.current(token)) return;
      intakeState.assets = (data.photos || []).filter((p) => !p.referenceOnly);
      intakeState.assetsShopId = shop.id;
      intakeState.selectedAssetIds = new Set(intakeState.assets.map((p) => p.id));
      matchGuard.invalidate();
      intakeState.matchResult = null;
      setStatus("match", `已加载本店 ${intakeState.assets.length} 项可用素材`);
    } catch (error) {
      if (!assetsGuard.current(token)) return;
      setStatus("match", `素材加载失败：${describeApiError(error).message}`);
    } finally {
      if (assetsGuard.current(token)) {
        intakeState.busy.assets = false;
        renderMatch();
      }
    }
  }

  async function runMatch() {
    const shop = state.shop;
    if (!shop) {
      setStatus("match", "请先在「门店短视频制作」建档或选择门店");
      return;
    }
    const payload = {
      shopId: shop.id,
      channel: $("intakeMatchChannel").value.trim(),
      objective: $("intakeMatchObjective").value.trim(),
      assetIds: [...intakeState.selectedAssetIds],
    };
    const token = matchGuard.next();
    intakeState.busy.match = true;
    intakeState.matchVideoId = intakeState.selectedId;
    setStatus("match", `正在按门店 ${shop.id} 请求 POST /api/videos/match…`);
    renderMatch();
    try {
      const { data, mock } = await api.matchVideos(payload);
      if (!matchGuard.current(token)) return;
      intakeState.matchForbidden = false;
      intakeState.matchResult = data;
      setStatus("match", `${mock ? "显式模拟" : "真实服务"}返回 ${data.status}（命中 ${data.matches.length} 条，缺项 ${data.missingSlots.length} 项）`);
    } catch (error) {
      if (!matchGuard.current(token)) return;
      intakeState.matchResult = null;
      intakeState.matchVideoId = "";
      noteApiError("match", error);
    } finally {
      if (matchGuard.current(token)) {
        intakeState.busy.match = false;
        render();
      }
    }
  }

  function bind() {
    $("tabProduction").onclick = () => setView("production");
    $("tabIntake").onclick = () => setView("intake");
    $("openIntakeEntry").onclick = () => {
      setView("intake");
      $("intakeImportHeading").scrollIntoView({ behavior: "smooth", block: "start" });
    };
    $("intakeRefreshSources").onclick = refreshSources;
    $("intakeSourceSelect").onchange = () => {
      intakeState.selectedGrantId = $("intakeSourceSelect").value;
      applySelectedSource();
      render();
    };
    $("intakeVideoFile").onchange = handleFileSelect;
    $("intakeUploadButton").onclick = handleUploadVideo;
    $("intakeImportForm").onsubmit = handleIntakeSubmit;
    $("intakeLoadForm").onsubmit = handleLoadVideo;
    $("intakeCorrectionForm").onsubmit = handleCorrectionSubmit;
    $("intakeReviewForm").onsubmit = handleReviewSubmit;
    $("intakeMatchButton").onclick = runMatch;
    $("intakeMatchSelected").onclick = () => {
      $("intakeMatchSection").scrollIntoView({ behavior: "smooth", block: "start" });
      runMatch();
    };
    $("intakeRefreshAssets").onclick = refreshAssets;
    $("intakeAutoMode").onchange = () => {
      if (!$("intakeAutoMode").checked) renderTagPicker("initial");
      render();
    };
    $("intakeInitialSearch").oninput = () => renderTagPicker("initial");
    $("intakeCorrectionSearch").oninput = () => renderTagPicker("correction");
    $("intakeCorrectionGroup").onchange = () => renderTagPicker("correction");
    for (const id of ["intakeReviewDecision", "intakeReviewReason", "intakeReviewVerify"]) {
      $(id).oninput = renderReviewForm;
      $(id).onchange = renderReviewForm;
    }
    for (const id of ["intakeMatchChannel", "intakeMatchObjective"]) {
      $(id).oninput = () => {
        matchGuard.invalidate();
        intakeState.matchResult = null;
        renderMatchResult();
      };
    }
    $("intakeCorrectionResults").onchange = (event) => {
      const input = event.target.closest("input[data-tag-id]");
      if (!input) return;
      const idx = intakeState.correctionPairs.findIndex((p) => p.tagId === input.dataset.tagId);
      if (input.checked && idx < 0) intakeState.correctionPairs.push({ groupId: input.dataset.groupId, tagId: input.dataset.tagId });
      if (!input.checked && idx >= 0) intakeState.correctionPairs.splice(idx, 1);
      renderTagPicker("correction");
    };
    $("intakeInitialResults").onchange = (event) => {
      const input = event.target.closest("input[data-tag-id]");
      if (!input) return;
      const idx = intakeState.initialPairs.findIndex((p) => p.tagId === input.dataset.tagId);
      if (input.checked && idx < 0) intakeState.initialPairs.push({ groupId: input.dataset.groupId, tagId: input.dataset.tagId });
      if (!input.checked && idx >= 0) intakeState.initialPairs.splice(idx, 1);
      renderTagPicker("initial");
    };
    window.addEventListener("beforeunload", () => {
      if (intakeState.previewUrl) URL.revokeObjectURL(intakeState.previewUrl);
    });
  }

  function initCatalogControls() {
    $("intakeCorrectionGroup").replaceChildren(
      new Option("全部行业组", ""),
      ...catalog.map((c) => new Option(c.group, c.group)),
    );
    renderTagPicker("initial");
    renderTagPicker("correction");
  }

  bind();
  initCatalogControls();
  setView(query.get("view") === "intake" ? "intake" : "production", { updateUrl: false });

  return {
    render,
    setView,
    state: intakeState,
    invalidate() {
      writeGuard.invalidate();
      sourcesGuard.invalidate();
      uploadGuard.invalidate();
      assetsGuard.invalidate();
      detailGuard.invalidate();
      matchGuard.invalidate();
      correctionIdem.reset();
      reviewIdem.reset();
      for (const key of Object.keys(intakeState.busy)) intakeState.busy[key] = false;
      intakeState.sources = [];
      intakeState.selectedGrantId = "";
      intakeState.staged = null;
      intakeState.sourcesLoaded = false;
      intakeState.forbidden.clear();
      intakeState.revokedIds.clear();
      intakeState.matchForbidden = false;
      intakeState.authBlocked.clear();
      intakeState.videos = [];
      intakeState.selectedId = "";
      syncCorrectionForm(null);
      intakeState.assets = [];
      intakeState.assetsShopId = "";
      intakeState.selectedAssetIds.clear();
      intakeState.matchResult = null;
      intakeState.matchVideoId = "";
      for (const key of Object.keys(intakeState.status)) setStatus(key, "");
      render();
    },
    refreshSources,
    refreshAssets,
  };
}

init();
if (isMockMode && $("inspection").hidden) {
  const demo = document.createElement("button");
  demo.className = "btn";
  demo.textContent = "测试批次 · 复核样片";
  panel.before(demo);
  const scope = {tenant:"demo",store:"fixture"};
  demo.onclick = ()=>openResult({scope,mock:true,user:"demo"},{attempt:"sample-1",revision:1},
    {original:"/original",assets:["a".repeat(64)],valid:true,revision:1});
  if (sessionStorage.getItem("F5:"+JSON.stringify(["batch",true,"demo",scope]))) demo.click();
}
