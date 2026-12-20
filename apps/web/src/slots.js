import { isValidCrop } from "./contract.js";

export const PHOTO_CATEGORIES = [
  { id: "signboard", label: "门店招牌", shortLabel: "门店招牌照", keywords: ["signboard", "sign", "招牌", "门头"] },
  { id: "dish", label: "菜品商品", shortLabel: "菜品商品照", keywords: ["dish", "food", "product", "菜品", "商品", "锅底"] },
  { id: "storefront", label: "店面环境", shortLabel: "店面环境照", keywords: ["storefront", "interior", "environment", "hall", "店面", "环境"] },
  { id: "person", label: "人物出镜", shortLabel: "人物出镜照", keywords: ["person", "people", "staff", "host", "人物", "员工", "出镜"] },
  { id: "logo", label: "Logo / 二维码", shortLabel: "Logo/二维码", keywords: ["logo", "qrcode", "qr", "brand", "二维码", "商标"] },
  { id: "other", label: "其他素材", shortLabel: "其他素材", keywords: ["other", "misc", "其他"] },
];

const CATEGORY_MAP = new Map(PHOTO_CATEGORIES.map((category) => [category.id, category]));

export function getCategory(categoryId) {
  return CATEGORY_MAP.get(categoryId) || CATEGORY_MAP.get("other");
}

export function inferSlotCategory(slot) {
  const explicit = String(slot?.category || "").toLowerCase();
  if (CATEGORY_MAP.has(explicit)) {
    return explicit;
  }
  const haystack = `${slot?.slot || ""} ${slot?.label || ""} ${explicit}`.toLowerCase();
  for (const category of PHOTO_CATEGORIES) {
    if (category.id === "other") continue;
    if (category.keywords.some((keyword) => haystack.includes(keyword.toLowerCase()))) {
      return category.id;
    }
  }
  return null;
}

export function slotLabel(slot) {
  if (slot?.label) return slot.label;
  const inferred = inferSlotCategory(slot);
  if (inferred) return getCategory(inferred).label;
  return slot?.slot || "未命名槽位";
}

export function formatMs(ms) {
  const safe = Math.max(0, Number(ms) || 0);
  return `${(safe / 1000).toFixed(1)}s`;
}

function normalizeServerReason(slot, label) {
  const raw = String(slot?.missingReason || "").trim();
  if (!raw) return "";
  if (raw.startsWith("缺")) return raw;
  return `缺：${label}（${raw}）`;
}

export function photoMatchesSlot(photo, slot) {
  if (!photo || !photo.assetHash) return false;
  if (Array.isArray(slot.candidates) && slot.candidates.includes(photo.assetHash)) {
    return true;
  }
  if (slot.available === false) return false;
  const inferred = inferSlotCategory(slot);
  if (!inferred) return true;
  return photo.category === inferred;
}

export function getSlotOptions(slot, photos) {
  const byHash = new Map(photos.map((photo) => [photo.assetHash, photo]));
  const options = [];
  const seen = new Set();
  for (const hash of slot.candidates || []) {
    const local = byHash.get(hash);
    options.push({
      assetHash: hash,
      name: local ? local.name : `服务端候选 ${hash.slice(0, 8)}…`,
      category: local ? local.category : inferSlotCategory(slot) || "other",
      source: "server",
      missingLocal: !local,
    });
    seen.add(hash);
  }
  for (const photo of photos) {
    if (seen.has(photo.assetHash)) continue;
    if (photoMatchesSlot(photo, slot)) {
      options.push({
        assetHash: photo.assetHash,
        name: photo.name,
        category: photo.category,
        source: "upload",
        missingLocal: false,
      });
      seen.add(photo.assetHash);
    }
  }
  return options;
}

export function evaluateSlot(slot, bindings, photos) {
  const label = slotLabel(slot);
  const categoryId = inferSlotCategory(slot);
  const categoryText = categoryId ? getCategory(categoryId).label : "匹配素材";
  const binding = (bindings || []).find((item) => item.slot === slot.slot);
  const serverReason = normalizeServerReason(slot, label);

  if (slot.available === false) {
    return {
      slot: slot.slot,
      label,
      required: slot.required,
      bound: Boolean(binding?.assetHash),
      ok: false,
      reason: serverReason || `缺：${label}（服务端标记素材不可用或授权失效）`,
    };
  }

  if (!binding || !binding.assetHash) {
    const hint = categoryId ? `需${categoryText}` : "未选择素材";
    return {
      slot: slot.slot,
      label,
      required: slot.required,
      bound: false,
      ok: false,
      reason: serverReason || `缺：${label}（${hint}）`,
    };
  }

  if (!isValidCrop(binding.crop || "0,0,1,1")) {
    return {
      slot: slot.slot,
      label,
      required: slot.required,
      bound: true,
      ok: false,
      reason: `缺：${label}（裁剪参数越界或格式不正确）`,
    };
  }

  const localPhoto = (photos || []).find((photo) => photo.assetHash === binding.assetHash);
  const isServerCandidate = Array.isArray(slot.candidates) && slot.candidates.includes(binding.assetHash);
  if (!localPhoto && !isServerCandidate) {
    return {
      slot: slot.slot,
      label,
      required: slot.required,
      bound: true,
      ok: false,
      reason: `缺：${label}（所选素材不在本店已上传列表中，请重新选择）`,
    };
  }

  if (localPhoto && !photoMatchesSlot(localPhoto, slot)) {
    return {
      slot: slot.slot,
      label,
      required: slot.required,
      bound: true,
      ok: false,
      reason: `缺：${label}（当前照片分类为「${getCategory(localPhoto.category).label}」，需要「${categoryText}」）`,
    };
  }

  return {
    slot: slot.slot,
    label,
    required: slot.required,
    bound: true,
    ok: true,
    reason: "",
  };
}

export function evaluateTemplate(match, bindings, photos) {
  const slots = Array.isArray(match?.slots) ? match.slots : [];
  const evaluations = slots.map((slot) => evaluateSlot(slot, bindings, photos));
  const requiredMissing = evaluations.filter((item) => item.required && !item.ok);
  const optionalMissing = evaluations.filter((item) => !item.required && !item.ok);
  const requiredTotal = evaluations.filter((item) => item.required).length;
  return {
    evaluations,
    requiredMissing,
    optionalMissing,
    requiredTotal,
    requiredSatisfied: requiredTotal - requiredMissing.length,
    slotsReady: requiredMissing.length === 0,
    missingText: requiredMissing.length ? `缺：${requiredMissing.map((item) => item.label).join("、")}` : "",
  };
}

export function defaultBindingsForMatch(match, photos) {
  const bindings = [];
  for (const slot of match?.slots || []) {
    if (!slot.available) continue;
    const options = getSlotOptions(slot, photos);
    if (options.length > 0) {
      bindings.push({ slot: slot.slot, assetHash: options[0].assetHash, crop: "0,0,1,1" });
    }
  }
  return bindings;
}

export function buildParams(template, bindings) {
  return {
    originalId: template.originalId,
    originalVersion: template.originalVersion,
    sourceHash: template.sourceHash,
    templateVersion: template.templateVersion,
    bindings: bindings.map((binding) => ({
      slot: binding.slot,
      assetHash: binding.assetHash,
      crop: binding.crop || "0,0,1,1",
    })),
  };
}

export function evaluateConfirmGate(input) {
  const {
    shopReady = false,
    template = null,
    bindings = [],
    photos = [],
    preview = null,
    previewDirty = false,
    playback = null,
    busy = false,
  } = input || {};

  const reasons = [];
  if (!shopReady) reasons.push("请先完成门店建档");
  if (!template) reasons.push("请先选择推荐模板");
  if (busy) reasons.push("请求处理中，请稍候");

  const slotEval = template ? evaluateTemplate(template, bindings, photos) : null;
  if (slotEval && !slotEval.slotsReady) {
    reasons.push(slotEval.missingText);
  }
  if (previewDirty) {
    reasons.push("槽位素材已变更，需重新生成预览快照");
  }
  if (template && !preview) {
    reasons.push("尚未创建服务端预览快照");
  }
  if (preview) {
    if (!preview.confirmable) {
      reasons.push(
        preview.missingSlots.length
          ? `服务端拦截：缺 ${preview.missingSlots.join("、")}`
          : "服务端标记当前快照不可确认（confirmable=false）",
      );
    }
    if (preview.missingSlots.length > 0) {
      reasons.push(`服务端缺项：${preview.missingSlots.join("、")}`);
    }
  }
  const now = Date.now();
  const playbackValid =
    playback &&
    playback.playbackEvent &&
    (!playback.revision || !preview || playback.revision === preview.revision) &&
    (!playback.expiresMs || playback.expiresMs > now);
  if (!playbackValid) {
    reasons.push("需完整播放当前版本原片以获取有效播放凭证");
  }

  const uniqueReasons = [...new Set(reasons.filter(Boolean))];
  return {
    allowed: uniqueReasons.length === 0,
    reasons: uniqueReasons,
    slotEval,
  };
}
