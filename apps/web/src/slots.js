import { normalizeCrop, canonicalJson, computeParamsHash } from "./sha256.js";
import { videoIdentity } from "./playback.js";
import { isValidCrop } from "./contract.js";
import { checkVideoPlayable, isPlaybackExpired } from "./playback.js";

export const PHOTO_CATEGORIES = [
  { id: "pot", label: "锅底", shortLabel: "锅底照", keywords: ["pot", "锅底", "底料"] },
  { id: "dish", label: "菜品", shortLabel: "菜品照", keywords: ["dish", "food", "product", "菜品", "商品"] },
  { id: "storefront", label: "店面门头", shortLabel: "店面门头照", keywords: ["storefront", "signboard", "sign", "门头", "招牌", "店面"] },
  { id: "interior", label: "店内环境", shortLabel: "店内环境照", keywords: ["interior", "environment", "hall", "店内", "环境"] },
  { id: "menu", label: "菜单/价格", shortLabel: "菜单/价格照", keywords: ["menu", "price", "菜单", "价格", "价目"] },
  { id: "person", label: "人物出镜", shortLabel: "人物出镜照", keywords: ["person", "people", "staff", "host", "人物", "出镜"] },
  { id: "signature", label: "招牌标识", shortLabel: "招牌标识照", keywords: ["signature", "logo", "qrcode", "qr", "brand", "标识", "二维码"] },
  { id: "general", label: "通用素材", shortLabel: "通用素材", keywords: ["general", "other", "misc", "通用", "其他"] },
];

const CATEGORY_MAP = new Map(PHOTO_CATEGORIES.map((category) => [category.id, category]));
const LEGACY_SLOT_ALIASES = {
  signboard: "storefront",
  logo: "signature",
  qrcode: "signature",
  other: "general",
};

export function getCategory(categoryId) {
  const normalized = LEGACY_SLOT_ALIASES[categoryId] || categoryId;
  return CATEGORY_MAP.get(normalized) || CATEGORY_MAP.get("general");
}

export function inferSlotCategory(slot) {
  const explicit = String(slot?.category || "").toLowerCase();
  if (CATEGORY_MAP.has(explicit)) return explicit;
  if (LEGACY_SLOT_ALIASES[explicit]) return LEGACY_SLOT_ALIASES[explicit];
  const rawSlot = String(slot?.slot || "").toLowerCase();
  if (CATEGORY_MAP.has(rawSlot)) return rawSlot;
  if (LEGACY_SLOT_ALIASES[rawSlot]) return LEGACY_SLOT_ALIASES[rawSlot];
  const haystack = `${rawSlot} ${slot?.label || ""}`.toLowerCase();
  for (const category of PHOTO_CATEGORIES) {
    if (category.id === "general") continue;
    if (category.keywords.some((keyword) => haystack.includes(keyword.toLowerCase()))) {
      return category.id;
    }
  }
  return "general";
}

export function slotLabel(slot) {
  if (slot?.label) return slot.label;
  return getCategory(inferSlotCategory(slot)).label;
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
  if (inferred === "general") return true;
  const photoSlot = photo.slot || photo.category;
  return (LEGACY_SLOT_ALIASES[photoSlot] || photoSlot) === inferred;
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
      category: local ? local.slot || local.category : inferSlotCategory(slot),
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
        category: photo.slot || photo.category,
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
  const categoryText = getCategory(categoryId).label;
  const binding = (bindings || []).find((item) => item.slot === slot.slot);
  const serverReason = normalizeServerReason(slot, label);
  const serverCandidates = Array.isArray(slot.candidates) ? slot.candidates : [];

  if (slot.available === false) {
    return {
      slot: slot.slot,
      label,
      required: slot.required,
      bound: Boolean(binding?.assetHash),
      ok: false,
      reason: serverReason || `缺：${label}（缺少 ${slot.slot} 槽位素材）`,
    };
  }

  if (!binding || !binding.assetHash) {
    if (slot.available === true && serverCandidates.length > 0) {
      return {
        slot: slot.slot,
        label,
        required: slot.required,
        bound: false,
        ok: true,
        reason: "",
      };
    }
    return {
      slot: slot.slot,
      label,
      required: slot.required,
      bound: false,
      ok: false,
      reason: serverReason || `缺：${label}（需${categoryText}）`,
    };
  }

  if (!isValidCrop(normalizeCrop(binding.crop))) {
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
  const isServerCandidate = serverCandidates.includes(binding.assetHash);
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
      reason: `缺：${label}（当前照片槽位为「${getCategory(localPhoto.slot || localPhoto.category).label}」，需要「${categoryText}」）`,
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
  const photoCountShort =
    Number.isInteger(match?.minPhotos) && match.minPhotos > (photos?.length || 0)
      ? `照片不足：当前 ${photos?.length || 0} 张，模板建议至少 ${match.minPhotos} 张`
      : "";
  return {
    evaluations,
    requiredMissing,
    optionalMissing,
    requiredTotal,
    requiredSatisfied: requiredTotal - requiredMissing.length,
    slotsReady: requiredMissing.length === 0,
    photoCountShort,
    missingText: requiredMissing.length ? `缺：${requiredMissing.map((item) => item.label).join("、")}` : "",
  };
}

export function defaultBindingsForMatch(match, photos) {
  const bindings = [];
  for (const slot of match?.slots || []) {
    if (!slot.available || (match.templateVersion==="hotpot-signature@1" && slot.slot==="person")) continue;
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
      crop: normalizeCrop(binding.crop),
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
  if (slotEval?.photoCountShort) {
    reasons.push(slotEval.photoCountShort);
  }

  const playable = checkVideoPlayable(template);
  const hasVideo = playable.ok && preview?.hasVideo !== false;
  if (template && !playable.ok) {
    reasons.push(playable.reason);
  } else if (template && preview?.hasVideo === false) {
    reasons.push("服务端预览返回 has_video=false，禁止确认");
  }
  if (preview?.confirmable === false) {
    reasons.push(
      preview.missingSlots?.length
        ? `服务端拦截：缺 ${preview.missingSlots.join("、")}`
        : "服务端预览标记 confirmable=false，禁止确认",
    );
  }

  if (hasVideo) {
    if (previewDirty) reasons.push("槽位素材已变更，需重新生成预览快照");
    if (template && !preview) reasons.push("尚未创建服务端预览快照");
    if (preview?.missingSlots?.length > 0) {
      reasons.push(`服务端缺项：${preview.missingSlots.join("、")}`);
    }
    const playbackValid =
      playback &&
      playback.playbackEvent &&
      (!playback.revision || !preview || playback.revision === preview.revision) &&
      !isPlaybackExpired(playback);
    if (isPlaybackExpired(playback)) {
      reasons.push("播放凭证已过期，请重新完整播放原片");
    } else if (!playbackValid) {
      reasons.push("需完整播放当前版本原片（覆盖片头、片尾与中间段）以获取有效播放凭证");
    }
  }

  const uniqueReasons = [...new Set(reasons.filter(Boolean))];
  return {
    allowed: uniqueReasons.length === 0,
    reasons: uniqueReasons,
    slotEval,
  };
}

export function captureContext(read) {
  const original = canonicalJson(read());
  return ()=>original === canonicalJson(read());
}

export function matchesSnapshot(saved, match, bindings, item, revision) {
  if (!match || !saved?.snapshot || !saved.preview || !Array.isArray(bindings)) return false;
  const {snapshot,preview} = saved;
  const params = buildParams(match,bindings);
  return snapshot.matchKey === match.key && snapshot.identity === videoIdentity(match) &&
    snapshot.paramsHash === computeParamsHash(params) &&
    canonicalJson(snapshot.bindings) === canonicalJson(params.bindings) &&
    preview.item === item && preview.revision === revision && revision > 0;
}

export function matchesConfirmation(status, entry, row) {
  if (!entry.confirmation || status?.valid !== true || status.item !== entry.item ||
      status.revision !== entry.revision || status.snapshot_changed ||
      status.needs_reconfirm || status.invalidated_at != null ||
      (status.current_revision ?? entry.revision) !== entry.revision) return false;
  // GET exposes a record ID only. The original POST secret stays in the session.
  if (!row) return status.confirmation === entry.confirmation;
  return row.valid && row.confirmation === entry.confirmation &&
    row.revision === entry.revision && row.item === entry.item &&
    status.shop_id === row.store && status.status === "valid" &&
    status.current_revision === entry.revision && status.snapshot_changed === false &&
    status.template_version === row.templateVersion &&
    status.current_template_version === row.templateVersion &&
    (!status.paramsHash || status.paramsHash === row.paramsHash) &&
    /^cfid_[a-f0-9]+$/.test(status.confirmation_id) &&
    (!row.confirmationId || row.confirmationId === status.confirmation_id) &&
    entry.confirmation.startsWith("cf_");
}

// A lost preview can advance the server before any confirmation exists.
export async function recoverRevision(read, item, freshItem) {
  try {
    const {data} = await read();
    const revision = data.current_revision ?? data.currentRevision;
    if (data.item !== item || !Number.isSafeInteger(revision) || revision < 0)
      throw Error("无法核实最新版本，请重新查询");
    return {item,revision};
  } catch (error) {
    if (error.status !== 404) throw error;
    return {item:freshItem(),revision:0};
  }
}
