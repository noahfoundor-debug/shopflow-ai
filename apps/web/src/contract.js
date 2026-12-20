import { checkVideoPlayable } from "./playback.js";

export const MAX_IMAGE_BYTES = 20 * 1024 * 1024;
export const MAX_IMAGE_PIXELS = 40_000_000;
export const ACCEPTED_IMAGE_TYPES = ["image/jpeg", "image/png", "image/webp"];
export const DEFAULT_SHOP_CATEGORY = "hotpot";
export const DEFAULT_TENANT = "local";
export const DEFAULT_DEV_USER = "employee";

const CROP_PATTERN = /^(0|1|0\.[0-9]+),(0|1|0\.[0-9]+),(0|1|0\.[0-9]+),(0|1|0\.[0-9]+)$/;
const SHA256_PATTERN = /^[0-9a-f]{64}$/i;

export const ERROR_CODE_LABELS = {
  LOGIN: "未登录或缺少开发身份凭证（401）",
  DENIED: "无权访问该门店或素材（403）",
  NOT_FOUND: "门店或资源不存在（404）",
  CONFLICT: "幂等键冲突：同键请求体不一致（409）",
  INVALID: "请求参数或素材字段校验未通过（422）",
  PAYLOAD_TOO_LARGE: "文件超过服务端大小上限（413）",
  TOO_LARGE: "文件超过服务端大小上限（413）",
  UNSUPPORTED_MEDIA: "图片格式或结构解码校验未通过（415）",
  NOT_IMPLEMENTED: "服务端尚未开放该接口（501）",
  INTERNAL: "服务端内部错误（500）",
  LIMIT: "请求过于频繁，请稍后重试（429）",
  BUSY: "服务繁忙，请稍后重试（503）",
  UNAUTHENTICATED: "缺少 X-Dev-User / X-Dev-Tenant 开发身份（401）",
  FORBIDDEN: "当前身份或授权范围无权执行此操作（403）",
  INVALID_REQUEST: "请求结构、理由或摘要不符契约（400）",
  INVALID_LABELS: "行业标签身份错配、已停用、重复或未知行业（422）",
};

export class ApiError extends Error {
  constructor(message, options = {}) {
    super(message);
    this.name = "ApiError";
    this.kind = options.kind || "contract";
    this.status = options.status || 0;
    this.code = options.code || "";
    this.retryable = Boolean(options.retryable);
    this.trace = options.trace || "";
    this.path = options.path || "";
    this.details = options.details || null;
  }
}

export function isPlainObject(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return false;
  }
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

export function isNonEmptyString(value) {
  return typeof value === "string" && value.trim().length > 0;
}

export function isSha256(value) {
  return typeof value === "string" && SHA256_PATTERN.test(value);
}

export function toIndustry(category) {
  if (category === "hotpot" || !isNonEmptyString(category)) {
    return "火锅";
  }
  return category.trim() === "bathhouse" ? "洗浴中心" : category.trim();
}

export function isValidCrop(crop) {
  if (typeof crop !== "string" || !CROP_PATTERN.test(crop)) {
    return false;
  }
  const [x, y, w, h] = crop.split(",").map(Number);
  return x >= 0 && y >= 0 && w > 0 && h > 0 && x + w <= 1 && y + h <= 1;
}

export function validateImageFileMeta(meta) {
  const errors = [];
  const warnings = [];
  const { type, size, width = 0, height = 0 } = meta || {};
  if (!ACCEPTED_IMAGE_TYPES.includes(type)) {
    errors.push("仅支持 JPEG、PNG 或 WebP 图片");
  }
  if (!Number.isInteger(size) || size <= 0) {
    errors.push("文件为空或大小无法读取");
  } else if (size > MAX_IMAGE_BYTES) {
    errors.push(`文件超过 20MiB 上限（当前 ${(size / 1024 / 1024).toFixed(2)}MiB）`);
  }
  if (width > 0 && height > 0) {
    if (width * height > MAX_IMAGE_PIXELS) {
      errors.push(`图片像素超过 4000 万上限（${width}×${height}）`);
    }
    if (Math.min(width, height) < 720) {
      warnings.push(`短边仅 ${Math.min(width, height)}px，竖屏放大可能不够清晰`);
    }
    if (width > height) {
      warnings.push("当前为横图，放入竖屏槽位时可能需要裁剪");
    }
  }
  return { ok: errors.length === 0, errors, warnings };
}

export function normalizeServerValidation(payload, fallbackPassedReason) {
  const raw = isPlainObject(payload) ? payload.validation ?? payload.check ?? null : null;
  const reasons = [];
  const warnings = [];
  let status = "passed";
  let reason = fallbackPassedReason;

  const collect = (value, target) => {
    if (typeof value === "string" && value.trim()) {
      target.push(value.trim());
    } else if (Array.isArray(value)) {
      for (const item of value) {
        if (typeof item === "string" && item.trim()) target.push(item.trim());
        else if (isPlainObject(item) && typeof item.reason === "string" && item.reason.trim()) {
          target.push(item.reason.trim());
        }
      }
    }
  };

  if (isPlainObject(raw)) {
    const rawStatus = String(raw.status ?? raw.result ?? "").toLowerCase();
    if (["failed", "fail", "rejected", "invalid", "不通过"].includes(rawStatus) || raw.passed === false) {
      status = "failed";
    } else if (["warning", "warn", "警告"].includes(rawStatus)) {
      status = "warning";
    }
    collect(raw.reasons ?? raw.reason, status === "failed" ? reasons : warnings);
    collect(raw.warnings, warnings);
    if (typeof raw.message === "string" && raw.message.trim()) {
      if (status === "failed") reasons.push(raw.message.trim());
      else warnings.push(raw.message.trim());
    }
  }
  collect(payload?.warnings, warnings);
  if (typeof payload?.warning === "string") collect(payload.warning, warnings);

  if (status === "failed" && reasons.length === 0) {
    reasons.push("服务端返回校验不通过，未提供具体原因");
  }
  if (status === "passed" && warnings.length > 0) {
    status = "warning";
  }
  if (status !== "failed" && reason) {
    reasons.unshift(reason);
  }
  return { status, reasons, warnings };
}

function normalizeHints(raw) {
  if (!Array.isArray(raw)) return [];
  return raw
    .map((item) => {
      if (typeof item === "string" && item.trim()) {
        return { kind: "info", slot: "", message: item.trim() };
      }
      if (isPlainObject(item) && typeof item.message === "string" && item.message.trim()) {
        return {
          kind: typeof item.kind === "string" ? item.kind : "info",
          slot: typeof item.slot === "string" ? item.slot : "",
          message: item.message.trim(),
        };
      }
      return null;
    })
    .filter(Boolean);
}

function resolveVideoFields(payload) {
  const media = typeof payload?.original === "string" && payload.original.startsWith("/v1/playback/media/");
  const hasVideo = payload?.has_video === true || (payload?.has_video === undefined && media);
  const videoStatus = typeof payload?.video_status === "string"
    ? payload.video_status
    : hasVideo ? "available" : "not_available";
  const rawVideo = isNonEmptyString(payload?.video)
    ? payload.video.trim()
    : isPlainObject(payload?.video) && isNonEmptyString(payload.video.url)
      ? payload.video.url.trim()
      : media ? payload.original : "";
  const photoLike = /\.(png|jpe?g|webp|gif|bmp)$/i.test(rawVideo) || /\/photos\/[^/]+\/content(?:\?|$)/.test(rawVideo);
  return {
    hasVideo: hasVideo && Boolean(rawVideo) && !photoLike,
    rawHasVideoFlag: hasVideo,
    videoStatus,
    videoUrl: hasVideo && !photoLike ? rawVideo : "",
    videoNote: typeof payload?.video_note === "string" ? payload.video_note : "",
  };
}

export function parseShop(payload) {
  if (!isPlainObject(payload) || !isNonEmptyString(payload.id) || !isNonEmptyString(payload.name)) {
    throw new ApiError("门店接口响应缺少有效的 id 或 name 字段", { kind: "contract", code: "BAD_SHOP" });
  }
  return {
    id: payload.id.trim(),
    name: payload.name.trim(),
    category: isNonEmptyString(payload.category) ? payload.category.trim() : payload.tagId || DEFAULT_SHOP_CATEGORY,
    tagId:payload.tagId,groupId:payload.groupId,catalogVersion:payload.catalogVersion,
    tenant: isNonEmptyString(payload.tenant) ? payload.tenant.trim() : DEFAULT_TENANT,
    owner: typeof payload.owner === "string" ? payload.owner : "",
    createdAt: Number.isInteger(payload.created_at) ? payload.created_at : 0,
    photoCount: Number.isInteger(payload.photo_count) && payload.photo_count >= 0 ? payload.photo_count : 0,
    hasVideo: payload.has_video === true,
    videoStatus: typeof payload.video_status === "string" ? payload.video_status : "not_available",
    trace: typeof payload.trace === "string" ? payload.trace : "",
  };
}

export function parsePhoto(payload) {
  if (!isPlainObject(payload) || !isNonEmptyString(payload.sha256)) {
    throw new ApiError("照片响应缺少 sha256 字段", { kind: "contract", code: "BAD_PHOTO" });
  }
  const sha256 = payload.sha256.trim().toLowerCase();
  const slot = isNonEmptyString(payload.slot) ? payload.slot.trim() : "general";
  const filename = isNonEmptyString(payload.filename) ? payload.filename.trim() : `${sha256.slice(0, 12)}.${payload.format || "png"}`;
  return {
    id: isNonEmptyString(payload.id) ? payload.id.trim() : `ph_${sha256.slice(0, 12)}_${slot}`,
    shopId: typeof payload.shop_id === "string" ? payload.shop_id : "",
    assetHash: sha256,
    industry: payload.industry,
    referenceOnly: payload.source==="reference" || payload.reference_only===true || payload.authorized===false,
    sha256,
    slot,
    category: slot,
    name: filename,
    filename,
    size: Number.isInteger(payload.size) ? payload.size : 0,
    width: Number.isInteger(payload.width) ? payload.width : 0,
    height: Number.isInteger(payload.height) ? payload.height : 0,
    format: typeof payload.format === "string" ? payload.format : "",
    contentType: typeof payload.content_type === "string" ? payload.content_type : "",
    url: typeof payload.url === "string" ? payload.url : "",
    metadataUrl: typeof payload.metadata_url === "string" ? payload.metadata_url : "",
    source: typeof payload.source === "string" ? payload.source : "local",
    createdAt: Number.isInteger(payload.created_at) ? payload.created_at : 0,
    hasVideo: payload.has_video === true,
    videoStatus: typeof payload.video_status === "string" ? payload.video_status : "not_available",
    previewDataUrl: "",
    objectUrl: "",
  };
}

export function parsePhotoListResponse(payload) {
  if (!isPlainObject(payload) || !Array.isArray(payload.photos)) {
    throw new ApiError("照片列表响应缺少 photos 数组", { kind: "contract", code: "BAD_PHOTO_LIST" });
  }
  return {
    trace: typeof payload.trace === "string" ? payload.trace : "",
    shopId: typeof payload.shop_id === "string" ? payload.shop_id : "",
    count: Number.isInteger(payload.count) ? payload.count : payload.photos.length,
    photos: payload.photos.map(parsePhoto),
    ...resolveVideoFields(payload),
  };
}

function normalizeSlot(raw, index, warnings) {
  if (!isPlainObject(raw) || !isNonEmptyString(raw.slot)) {
    throw new ApiError(`模板第 ${index + 1} 个槽位缺少 slot 名称`, { kind: "contract", code: "BAD_SLOT" });
  }
  const startMs = Number.isInteger(raw.startMs) && raw.startMs >= 0 ? raw.startMs : 0;
  const endMs = Number.isInteger(raw.endMs) && raw.endMs >= 1 ? raw.endMs : startMs + 1000;
  if (raw.startMs === undefined || raw.endMs === undefined) {
    warnings.push(`槽位 ${raw.slot} 缺少 startMs/endMs，已按 ${startMs}–${endMs}ms 展示`);
  } else if (endMs <= startMs) {
    warnings.push(`槽位 ${raw.slot} 时间区间无效（${startMs}–${endMs}ms）`);
  }
  return {
    slot: raw.slot.trim(),
    label: isNonEmptyString(raw.label) ? raw.label.trim() : isNonEmptyString(raw.name) ? raw.name.trim() : "",
    category: isNonEmptyString(raw.category) ? raw.category.trim() : isNonEmptyString(raw.type) ? raw.type.trim() : "",
    aspectRatio: isNonEmptyString(raw.aspectRatio) ? raw.aspectRatio.trim() : "",
    description: typeof raw.description === "string" ? raw.description : "",
    startMs,
    endMs: Math.max(endMs, startMs + 1),
    required: raw.required !== false,
    available: raw.available === true,
    missingReason: typeof raw.missingReason === "string" ? raw.missingReason.trim() : "",
    candidates: Array.isArray(raw.candidates) ? raw.candidates.filter(isNonEmptyString) : [],
    photoUrls: Array.isArray(raw.photo_urls) ? raw.photo_urls.filter(isNonEmptyString) : [],
  };
}

function normalizeRecommendation(raw, index, warnings, topVideo) {
  if (!isPlainObject(raw)) {
    throw new ApiError(`第 ${index + 1} 个模板不是有效对象`, { kind: "contract", code: "BAD_MATCH" });
  }
  const templateId = isNonEmptyString(raw.template_id)
    ? raw.template_id.trim()
    : isNonEmptyString(raw.originalId) ? raw.originalId.trim() : "";
  const templateVersion = isNonEmptyString(raw.template_version)
    ? raw.template_version.trim()
    : isNonEmptyString(raw.templateVersion)
      ? raw.templateVersion.trim()
      : `${templateId}@${Number.isInteger(raw.version) ? raw.version : 1}`;
  if (!templateId || !templateVersion) {
    throw new ApiError(`第 ${index + 1} 个模板缺少 template_id/originalId`, { kind: "contract", code: "BAD_MATCH" });
  }
  if (!Array.isArray(raw.slots)) {
    throw new ApiError(`模板 ${templateId} 缺少 slots 数组`, { kind: "contract", code: "BAD_SLOTS" });
  }
  const ownVideo = resolveVideoFields(raw);
  const hasVideo = raw.has_video === undefined ? topVideo.hasVideo : ownVideo.hasVideo;
  const videoUrl = hasVideo ? ownVideo.videoUrl || topVideo.videoUrl : "";
  const videoStatus = raw.has_video === undefined ? topVideo.videoStatus : ownVideo.videoStatus;
  const reasons = Array.isArray(raw.reasons)
    ? raw.reasons.filter(isNonEmptyString)
    : isNonEmptyString(raw.reason) ? [raw.reason.trim()] : [];
  const missingSlots = Array.isArray(raw.missing_slots)
    ? raw.missing_slots.filter(isNonEmptyString)
    : raw.slots.filter((s) => s && s.required && s.available === false).map((s) => s.slot);
  const slots = raw.slots.map((slot, slotIndex) => normalizeSlot(slot, slotIndex, warnings));
  const declaredDurationMs = Number.isInteger(raw.duration_ms) ? raw.duration_ms : 0;
  const candidate = {
    originalId: isNonEmptyString(raw.originalId) ? raw.originalId.trim() : templateId,
    originalVersion: Number.isInteger(raw.originalVersion) && raw.originalVersion >= 1 ? raw.originalVersion : 1,
    sourceHash: typeof raw.sourceHash === "string" ? raw.sourceHash : "",
    templateId,
    authorized:raw.authorized,
    referenceOnly:raw.reference_only===true,
    templateVersion,
    declaredDurationMs,
    durationMs: declaredDurationMs > 0 ? declaredDurationMs : Math.max(0, ...slots.map((s) => s.endMs)),
    hasVideo: Boolean(hasVideo && videoUrl),
    videoUrl,
  };
  const playable = checkVideoPlayable(candidate);
  return {
    key: templateVersion,
    ...candidate,
    hasVideo: playable.ok,
    videoInvalidReason: playable.ok ? "" : playable.reason,
    version: Number.isInteger(raw.version) ? raw.version : 1,
    title: isNonEmptyString(raw.name) ? raw.name.trim() : isNonEmptyString(raw.template_name) ? raw.template_name.trim() : isNonEmptyString(raw.title) ? raw.title.trim() : templateId,
    description: typeof raw.description === "string" ? raw.description : "",
    reason: reasons.join("；") || "同行业模板匹配",
    reasons,
    rank: Number.isInteger(raw.rank) ? raw.rank : index + 1,
    score: typeof raw.score === "number" ? raw.score : null,
    coverage: typeof raw.coverage === "number" ? raw.coverage : null,
    aspectRatio: typeof raw.aspect_ratio === "string" ? raw.aspect_ratio : "",
    minPhotos: Number.isInteger(raw.min_photos) ? raw.min_photos : 1,
    coveredSlots: Array.isArray(raw.covered_slots) ? raw.covered_slots.filter(isNonEmptyString) : slots.filter((s) => s.available).map((s) => s.slot),
    missingSlots,
    missingHints: normalizeHints(raw.missing_hints),
    videoStatus: playable.ok ? videoStatus : videoStatus || "invalid",
    cover: isNonEmptyString(raw.cover) ? raw.cover.trim() : isNonEmptyString(raw.poster) ? raw.poster.trim() : "",
    slots,
  };
}

export function parseLocalRecommendResponse(payload) {
  if (!isPlainObject(payload) || !Array.isArray(payload.recommendations)) {
    throw new ApiError("本地推荐接口响应缺少 recommendations 数组", { kind: "contract", code: "BAD_RECOMMEND" });
  }
  const warnings = [];
  const topVideo = resolveVideoFields(payload);
  const previewRaw = isPlainObject(payload.original_preview) ? payload.original_preview : {};
  const previewVideo = resolveVideoFields(previewRaw);
  const recommendations = payload.recommendations.map((rec, index) => normalizeRecommendation(rec, index, warnings, topVideo));
  return {
    source: "local",
    trace: typeof payload.trace === "string" ? payload.trace : "",
    shopId: typeof payload.shop_id === "string" ? payload.shop_id : "",
    category: typeof payload.category === "string" ? payload.category : DEFAULT_SHOP_CATEGORY,
    categoryLabel: typeof payload.category_label === "string" ? payload.category_label : toIndustry(payload.category),
    photoCount: Number.isInteger(payload.photo_count) ? payload.photo_count : 0,
    photos: Array.isArray(payload.photos) ? payload.photos.map(parsePhoto) : [],
    missingHints: normalizeHints(payload.missing_hints),
    hasVideo: topVideo.hasVideo,
    videoStatus: topVideo.videoStatus,
    videoNote: topVideo.videoNote || previewVideo.videoNote,
    originalPreview: {
      hasVideo: previewVideo.hasVideo,
      videoStatus: previewVideo.videoStatus,
      videoUrl: previewVideo.videoUrl,
      videoNote: previewVideo.videoNote,
      original: typeof previewRaw.original === "string" ? previewRaw.original : "",
      photos: Array.isArray(previewRaw.photos) ? previewRaw.photos.map(parsePhoto) : [],
    },
    matches: recommendations,
    warnings,
  };
}

export function parseRecommendResponse(payload) {
  if (!isPlainObject(payload) || !Array.isArray(payload.matches)) {
    throw new ApiError("推荐接口响应缺少 matches 数组", { kind: "contract", code: "BAD_RECOMMEND" });
  }
  const warnings = [];
  const topVideo = resolveVideoFields(payload);
  const previewRaw = isPlainObject(payload.original_preview) ? payload.original_preview : {};
  const previewVideo = resolveVideoFields(previewRaw);
  const matches = payload.matches.map((raw, index) => {
    const normalized = normalizeRecommendation(raw, index, warnings, topVideo);
    if (!normalized.hasVideo) {
      normalized.videoUrl = "";
    }
    return normalized;
  });
  return {
    source: "v1",
    category: payload.category || payload.industry,
    trace: typeof payload.trace === "string" ? payload.trace : "",
    hasVideo: topVideo.hasVideo,
    videoStatus: topVideo.videoStatus,
    videoNote: topVideo.videoNote || previewVideo.videoNote,
    missingHints: normalizeHints(payload.missing_hints),
    originalPreview: {
      hasVideo: previewVideo.hasVideo,
      videoStatus: previewVideo.videoStatus,
      videoUrl: previewVideo.videoUrl,
      videoNote: previewVideo.videoNote,
      original: typeof previewRaw.original === "string" ? previewRaw.original : "",
      photos: Array.isArray(previewRaw.photos) ? previewRaw.photos.map(parsePhoto) : [],
    },
    matches,
    warnings,
  };
}

export function parseUploadResponse(payload) {
  if (!isPlainObject(payload) || !isNonEmptyString(payload.assetHash)) {
    throw new ApiError("上传接口 200 响应缺少 assetHash 字段", { kind: "contract", code: "BAD_UPLOAD" });
  }
  return {
    trace: typeof payload.trace === "string" ? payload.trace : "",
    assetHash: payload.assetHash.trim(),
    validation: normalizeServerValidation(payload, "服务端已接收并登记素材摘要"),
  };
}

export function parseLocalPreviewResponse(payload) {
  if (!isPlainObject(payload)) {
    throw new ApiError("本地预览响应不是有效对象", { kind: "contract", code: "BAD_PREVIEW" });
  }
  const video = resolveVideoFields(payload);
  const previewRaw = isPlainObject(payload.original_preview) ? payload.original_preview : {};
  return {
    source: "local",
    trace: typeof payload.trace === "string" ? payload.trace : "",
    shopId: typeof payload.shop_id === "string" ? payload.shop_id : "",
    hasVideo: video.hasVideo,
    videoStatus: video.videoStatus,
    videoUrl: video.videoUrl,
    videoNote: video.videoNote,
    confirmable: payload.confirmable === true && video.hasVideo,
    note: typeof payload.note === "string" ? payload.note : "",
    originalPreview: {
      hasVideo: video.hasVideo,
      photos: Array.isArray(previewRaw.photos) ? previewRaw.photos.map(parsePhoto) : [],
    },
    revision: 0,
    sessionId: "",
    missingSlots: [],
  };
}

export function parsePreviewResponse(payload) {
  if (
    !isPlainObject(payload) ||
    !isNonEmptyString(payload.item) ||
    !Number.isInteger(payload.revision) ||
    payload.revision < 1 ||
    !isNonEmptyString(payload.sessionId) ||
    typeof payload.confirmable !== "boolean" ||
    !Array.isArray(payload.missingSlots)
  ) {
    throw new ApiError("预览接口响应缺少 item/revision/sessionId/confirmable/missingSlots", {
      kind: "contract",
      code: "BAD_PREVIEW",
    });
  }
  const video = resolveVideoFields(payload);
  return {
    source: "v1",
    trace: typeof payload.trace === "string" ? payload.trace : "",
    item: payload.item.trim(),
    revision: payload.revision,
    preview: typeof payload.preview === "string" ? payload.preview : "",
    sessionId: payload.sessionId.trim(),
    hasVideo: video.hasVideo,
    videoStatus: video.videoStatus,
    videoUrl: video.videoUrl,
    videoNote: video.videoNote,
    original: typeof payload.original === "string" ? payload.original : "",
    missingSlots: payload.missingSlots.filter(isNonEmptyString),
    confirmable: payload.confirmable && video.hasVideo,
  };
}

export function parsePlaybackResponse(payload) {
  if (!isPlainObject(payload) || !isNonEmptyString(payload.playbackEvent)) {
    throw new ApiError("播放凭证接口响应缺少 playbackEvent", { kind: "contract", code: "BAD_PLAYBACK" });
  }
  return {
    trace: typeof payload.trace === "string" ? payload.trace : "",
    playbackEvent: payload.playbackEvent.trim(),
    expiresMs: Number.isInteger(payload.expiresMs) ? payload.expiresMs : 0,
  };
}

export function parseConfirmResponse(payload) {
  if (!isPlainObject(payload) || !isNonEmptyString(payload.confirmation)) {
    throw new ApiError("确认接口响应缺少 confirmation", { kind: "contract", code: "BAD_CONFIRM" });
  }
  return {
    trace: typeof payload.trace === "string" ? payload.trace : "",
    confirmation: payload.confirmation.trim(),
  };
}

export const LOW_CONFIDENCE_THRESHOLD = 0.8;
export const INTAKE_TYPES = ["manual_import", "authorized_fetch"];
export const VIDEO_USAGES = ["reference", "production"];
export const REVIEW_STATES = ["pending", "approved", "rejected"];
export const REVIEW_DECISIONS = ["approved", "rejected"];
export const EVENT_ACTIONS = ["correct", "approved", "rejected"];
export const ACCEPTED_VIDEO_TYPES = ["video/mp4", "video/webm", "video/quicktime", "video/x-m4v"];

function assertExactKeys(value, required, label, optional = []) {
  if (!isPlainObject(value)) {
    throw new ApiError(`${label} 必须是对象`, { kind: "contract", code: "BAD_INTAKE_CONTRACT" });
  }
  for (const key of required) {
    if (!(key in value)) {
      throw new ApiError(`${label} 缺少必填字段 ${key}`, { kind: "contract", code: "BAD_INTAKE_CONTRACT" });
    }
  }
  const allowed = new Set([...required, ...optional]);
  for (const key of Object.keys(value)) {
    if (!allowed.has(key)) {
      throw new ApiError(`${label} 含契约未定义字段 ${key}`, { kind: "contract", code: "BAD_INTAKE_CONTRACT" });
    }
  }
  return value;
}

function parseNonEmpty(value, label) {
  if (!isNonEmptyString(value)) {
    throw new ApiError(`${label} 必须为非空字符串`, { kind: "contract", code: "BAD_INTAKE_CONTRACT" });
  }
  return value.trim();
}

function parseStringList(value, label, { minItems = 0, unique = true } = {}) {
  if (!Array.isArray(value) || value.length < minItems) {
    throw new ApiError(`${label} 须为至少 ${minItems} 项的字符串数组`, { kind: "contract", code: "BAD_INTAKE_CONTRACT" });
  }
  const items = value.map((item, index) => parseNonEmpty(item, `${label}[${index}]`));
  if (unique && new Set(items).size !== items.length) {
    throw new ApiError(`${label} 存在重复项`, { kind: "contract", code: "BAD_INTAKE_CONTRACT" });
  }
  return items;
}

function parseEnum(value, allowed, label) {
  if (!allowed.includes(value)) {
    throw new ApiError(`${label} 必须是 ${allowed.join(" / ")}`, { kind: "contract", code: "BAD_INTAKE_CONTRACT" });
  }
  return value;
}

function parseRevision(value, label, min) {
  if (!Number.isInteger(value) || value < min) {
    throw new ApiError(`${label} 必须是 ≥${min} 的整数`, { kind: "contract", code: "BAD_INTAKE_CONTRACT" });
  }
  return value;
}

export function parseIndustryPair(raw) {
  assertExactKeys(raw, ["groupId", "tagId"], "industries 项");
  return {
    groupId: parseNonEmpty(raw.groupId, "groupId"),
    tagId: parseNonEmpty(raw.tagId, "tagId"),
  };
}

export function parseLabels(raw) {
  assertExactKeys(raw, [
    "catalogVersion", "industries", "scenes", "sellingPoints",
    "shots", "replaceableTypes", "evidence", "confidence",
  ], "labels");
  const catalogVersion = parseRevision(raw.catalogVersion, "catalogVersion", 1);
  if (!Array.isArray(raw.industries)) {
    throw new ApiError("labels.industries 必须是数组", { kind: "contract", code: "BAD_INTAKE_CONTRACT" });
  }
  const industries = raw.industries.map(parseIndustryPair);
  const pairKeys = industries.map((pair) => `${pair.groupId}:${pair.tagId}`);
  if (new Set(pairKeys).size !== pairKeys.length || new Set(industries.map((p) => p.tagId)).size !== industries.length) {
    throw new ApiError("labels.industries 存在重复行业标签", { kind: "contract", code: "BAD_INTAKE_CONTRACT" });
  }
  if (typeof raw.confidence !== "number" || !Number.isFinite(raw.confidence) || raw.confidence < 0 || raw.confidence > 1) {
    throw new ApiError("labels.confidence 必须是 0 到 1 之间的数值", { kind: "contract", code: "BAD_INTAKE_CONTRACT" });
  }
  return {
    catalogVersion,
    industries,
    scenes: parseStringList(raw.scenes, "labels.scenes"),
    sellingPoints: parseStringList(raw.sellingPoints, "labels.sellingPoints"),
    shots: parseStringList(raw.shots, "labels.shots"),
    replaceableTypes: parseStringList(raw.replaceableTypes, "labels.replaceableTypes"),
    evidence: parseStringList(raw.evidence, "labels.evidence", { minItems: 1, unique: false }),
    confidence: raw.confidence,
  };
}

export const SOURCE_REF_PATTERN = /^[A-Za-z0-9_-]+(:[A-Za-z0-9_-]+)*$/;
const VIDEO_RECORD_KEYS = ["intake", "sourceRef", "sourceHash", "sourceEvidence", "grantId", "usage", "labels"];
const INTAKE_OPTIONAL_KEYS = ["sourceHash", "sourceEvidence", "labels", "metadata"];

function parseSourceRef(value, label = "sourceRef") {
  const ref = parseNonEmpty(value, label);
  if (!SOURCE_REF_PATTERN.test(ref)) {
    throw new ApiError(`${label} 必须是受控暂存句柄或连接器对象键（不接受网址或路径）`, { kind: "contract", code: "BAD_INTAKE_CONTRACT" });
  }
  return ref;
}

function parseSourceHash(value, label = "sourceHash") {
  const hash = parseNonEmpty(value, label);
  if (!/^[a-f0-9]{64}$/.test(hash)) {
    throw new ApiError(`${label} 必须是 64 位小写 SHA-256 十六进制`, { kind: "contract", code: "BAD_INTAKE_CONTRACT" });
  }
  return hash;
}

export function parseMetadata(raw) {
  assertExactKeys(raw, [], "metadata", ["title", "description", "subtitles"]);
  const entries = Object.entries(raw);
  if (!entries.length) {
    throw new ApiError("metadata 至少包含 title、description、subtitles 中一项", { kind: "contract", code: "BAD_INTAKE_CONTRACT" });
  }
  const result = {};
  for (const [key, value] of entries) result[key] = parseNonEmpty(value, `metadata.${key}`);
  return result;
}

export function parseStagedVideo(raw) {
  assertExactKeys(raw, ["sourceRef", "sourceHash", "sourceEvidence"], "Staged");
  return {
    sourceRef: parseSourceRef(raw.sourceRef),
    sourceHash: parseSourceHash(raw.sourceHash),
    sourceEvidence: parseStringList(raw.sourceEvidence, "sourceEvidence", { minItems: 1, unique: false }),
  };
}

export function parseVideoSource(raw) {
  assertExactKeys(raw, ["grantId", "intake", "usage", "expires"], "Source", ["sourceRef", "sourceHash", "sourceEvidence"]);
  const intake = parseEnum(raw.intake, INTAKE_TYPES, "Source.intake");
  const result = {
    grantId: parseNonEmpty(raw.grantId, "Source.grantId"),
    intake,
    usage: parseEnum(raw.usage, VIDEO_USAGES, "Source.usage"),
    expires: parseRevision(raw.expires, "Source.expires", 1),
  };
  if (intake === "authorized_fetch" && raw.sourceRef === undefined) {
    throw new ApiError("authorized_fetch 来源必须返回 sourceRef", { kind: "contract", code: "BAD_INTAKE_CONTRACT" });
  }
  if (raw.sourceRef !== undefined) result.sourceRef = parseSourceRef(raw.sourceRef, "Source.sourceRef");
  if (raw.sourceHash !== undefined) result.sourceHash = parseSourceHash(raw.sourceHash, "Source.sourceHash");
  if (raw.sourceEvidence !== undefined) result.sourceEvidence = parseStringList(raw.sourceEvidence, "Source.sourceEvidence", { minItems: 1, unique: false });
  return result;
}

export function parseVideoSources(raw) {
  assertExactKeys(raw, ["sources"], "Sources");
  if (!Array.isArray(raw.sources)) {
    throw new ApiError("Sources.sources 必须是数组", { kind: "contract", code: "BAD_INTAKE_CONTRACT" });
  }
  return { sources: raw.sources.map(parseVideoSource) };
}

export function parseIntakeRequest(raw) {
  assertExactKeys(raw, ["intake", "sourceRef", "grantId", "usage"], "Intake", INTAKE_OPTIONAL_KEYS);
  const result = {
    intake: parseEnum(raw.intake, INTAKE_TYPES, "intake"),
    sourceRef: parseSourceRef(raw.sourceRef),
    grantId: parseNonEmpty(raw.grantId, "grantId"),
    usage: parseEnum(raw.usage, VIDEO_USAGES, "usage"),
  };
  if (raw.sourceHash !== undefined) result.sourceHash = parseSourceHash(raw.sourceHash);
  if (raw.sourceEvidence !== undefined) result.sourceEvidence = parseStringList(raw.sourceEvidence, "sourceEvidence", { minItems: 1, unique: false });
  if (raw.labels !== undefined) result.labels = parseLabels(raw.labels);
  if (raw.metadata !== undefined) result.metadata = parseMetadata(raw.metadata);
  return result;
}

export function parseCorrectionRequest(raw) {
  assertExactKeys(raw, ["expectedRevision", "reason", "labels"], "Correction");
  return {
    expectedRevision: parseRevision(raw.expectedRevision, "expectedRevision", 0),
    reason: parseNonEmpty(raw.reason, "reason"),
    labels: parseLabels(raw.labels),
  };
}

export function parseReviewRequest(raw) {
  assertExactKeys(raw, ["expectedRevision", "decision", "reason"], "Review");
  return {
    expectedRevision: parseRevision(raw.expectedRevision, "expectedRevision", 0),
    decision: parseEnum(raw.decision, REVIEW_DECISIONS, "decision"),
    reason: parseNonEmpty(raw.reason, "reason"),
  };
}

export function parseVideoEvent(raw) {
  assertExactKeys(raw, ["revision", "actor", "at", "reason", "action", "before", "after"], "history 事件");
  return {
    revision: parseRevision(raw.revision, "history.revision", 1),
    actor: parseNonEmpty(raw.actor, "history.actor"),
    at: parseRevision(raw.at, "history.at", 1),
    reason: parseNonEmpty(raw.reason, "history.reason"),
    action: parseEnum(raw.action, EVENT_ACTIONS, "history.action"),
    before: parseLabels(raw.before),
    after: parseLabels(raw.after),
  };
}

export function parseVideo(raw) {
  assertExactKeys(raw, [
    ...VIDEO_RECORD_KEYS, "videoId", "tenant", "revision", "review", "history",
  ], "Video");
  if (!Array.isArray(raw.history)) {
    throw new ApiError("Video.history 必须是数组", { kind: "contract", code: "BAD_INTAKE_CONTRACT" });
  }
  return {
    intake: parseEnum(raw.intake, INTAKE_TYPES, "intake"),
    sourceRef: parseNonEmpty(raw.sourceRef, "sourceRef"),
    sourceHash: parseSourceHash(raw.sourceHash),
    sourceEvidence: parseStringList(raw.sourceEvidence, "sourceEvidence", { minItems: 1, unique: false }),
    grantId: parseNonEmpty(raw.grantId, "grantId"),
    usage: parseEnum(raw.usage, VIDEO_USAGES, "usage"),
    labels: parseLabels(raw.labels),
    videoId: parseNonEmpty(raw.videoId, "videoId"),
    tenant: parseNonEmpty(raw.tenant, "tenant"),
    revision: parseRevision(raw.revision, "revision", 1),
    review: parseEnum(raw.review, REVIEW_STATES, "review"),
    history: raw.history.map(parseVideoEvent),
  };
}

export function parseMatchQuery(raw) {
  assertExactKeys(raw, ["shopId", "channel", "objective", "assetIds"], "Query");
  return {
    shopId: parseNonEmpty(raw.shopId, "shopId"),
    channel: parseNonEmpty(raw.channel, "channel"),
    objective: parseNonEmpty(raw.objective, "objective"),
    assetIds: parseStringList(raw.assetIds, "assetIds"),
  };
}

export function parseMatchHit(raw) {
  assertExactKeys(raw, ["videoId", "revision", "templateVersion", "costMinor", "reasons"], "Hit");
  if (raw.costMinor !== null && (!Number.isInteger(raw.costMinor) || raw.costMinor < 0)) {
    throw new ApiError("Hit.costMinor 必须为非负整数或 null", { kind: "contract", code: "BAD_INTAKE_CONTRACT" });
  }
  return {
    videoId: parseNonEmpty(raw.videoId, "Hit.videoId"),
    revision: parseRevision(raw.revision, "Hit.revision", 1),
    templateVersion: parseNonEmpty(raw.templateVersion, "Hit.templateVersion"),
    costMinor: raw.costMinor,
    reasons: parseStringList(raw.reasons, "Hit.reasons", { minItems: 1 }),
  };
}

export function parseMatchResult(raw) {
  assertExactKeys(raw, ["status", "matches", "missingSlots"], "Result");
  if (!Array.isArray(raw.matches)) {
    throw new ApiError("Result.matches 必须是数组", { kind: "contract", code: "BAD_INTAKE_CONTRACT" });
  }
  const status = parseEnum(raw.status, ["matched", "no_match"], "Result.status");
  const matches = raw.matches.map(parseMatchHit);
  if (status === "matched" && matches.length === 0) {
    throw new ApiError("matched 结果必须包含至少一条候选", { kind: "contract", code: "BAD_INTAKE_CONTRACT" });
  }
  if (status === "no_match" && matches.length > 0) {
    throw new ApiError("no_match 结果不得包含候选", { kind: "contract", code: "BAD_INTAKE_CONTRACT" });
  }
  return {
    status,
    matches,
    missingSlots: parseStringList(raw.missingSlots, "Result.missingSlots"),
  };
}

export function validateVideoFileMeta(meta) {
  const errors = [];
  const { type = "", name = "", size } = meta || {};
  const extensionOk = /\.(mp4|m4v|webm|mov)$/i.test(name);
  if (!ACCEPTED_VIDEO_TYPES.includes(type) && !(type === "" && extensionOk)) {
    errors.push("请选择 MP4、WebM 或 MOV 视频文件");
  }
  if (!Number.isInteger(size) || size <= 0) {
    errors.push("视频文件为空或大小无法读取");
  }
  return { ok: errors.length === 0, errors };
}

export function describeApiError(error) {
  if (error instanceof ApiError) {
    if (error.kind === "network") {
      return {
        title: "服务连接失败",
        message: "无法连接同源真实服务，请确认本地 API 已启动后重试。",
        retryable: true,
        trace: "",
        code: "NETWORK",
      };
    }
    if (error.kind === "contract") {
      return {
        title: "接口契约不符",
        message: error.message,
        retryable: false,
        trace: error.trace,
        code: error.code || "CONTRACT",
      };
    }
    const label = ERROR_CODE_LABELS[error.code] || `服务返回错误（HTTP ${error.status}）`;
    const serverMessage = error.details && typeof error.details.message === "string" && error.details.message.trim()
      ? `：${error.details.message.trim()}`
      : "";
    return {
      title: error.status === 501 ? "服务未开放" : "服务错误",
      message: `${label}${serverMessage}`,
      retryable: error.retryable || [408, 425, 429, 500, 502, 503, 504].includes(error.status),
      trace: error.trace,
      code: error.code || String(error.status),
    };
  }
  return {
    title: "服务错误",
    message: error?.message || "未知错误",
    retryable: true,
    trace: "",
    code: "UNKNOWN",
  };
}
