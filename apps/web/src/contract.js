export const MAX_IMAGE_BYTES = 20 * 1024 * 1024;
export const MAX_IMAGE_PIXELS = 40_000_000;
export const ACCEPTED_IMAGE_TYPES = ["image/jpeg", "image/png"];
export const DEFAULT_SHOP_CATEGORY = "hotpot";
export const DEFAULT_RIGHTS_DAYS = 365;

const CROP_PATTERN = /^(0|1|0\.[0-9]+),(0|1|0\.[0-9]+),(0|1|0\.[0-9]+),(0|1|0\.[0-9]+)$/;

export const ERROR_CODE_LABELS = {
  LOGIN: "未登录或登录态已过期（401）",
  DENIED: "无权访问该门店、原片或素材（403）",
  CONFLICT: "版本或幂等冲突，请刷新后重试（409）",
  INVALID: "请求参数或素材校验未通过（422）",
  LIMIT: "请求过于频繁，请稍后重试（429）",
  BUSY: "服务繁忙，请稍后重试（503）",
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

export function toIndustry(category) {
  if (category === "hotpot" || !isNonEmptyString(category)) {
    return "火锅";
  }
  return category.trim();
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
    errors.push("仅支持 JPEG 或 PNG 图片");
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

export function parseShop(payload) {
  if (!isPlainObject(payload) || !isNonEmptyString(payload.id) || !isNonEmptyString(payload.name)) {
    throw new ApiError("门店接口响应缺少有效的 id 或 name 字段", { kind: "contract", code: "BAD_SHOP" });
  }
  return {
    id: payload.id.trim(),
    name: payload.name.trim(),
    category: isNonEmptyString(payload.category) ? payload.category.trim() : DEFAULT_SHOP_CATEGORY,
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
  if (typeof raw.required !== "boolean" || typeof raw.available !== "boolean") {
    warnings.push(`槽位 ${raw.slot} 缺少 required/available 布尔标记，已按保守值处理`);
  }
  return {
    slot: raw.slot.trim(),
    label: isNonEmptyString(raw.label) ? raw.label.trim() : isNonEmptyString(raw.name) ? raw.name.trim() : "",
    category: isNonEmptyString(raw.category) ? raw.category.trim() : isNonEmptyString(raw.type) ? raw.type.trim() : "",
    aspectRatio: isNonEmptyString(raw.aspectRatio) ? raw.aspectRatio.trim() : "",
    startMs,
    endMs: Math.max(endMs, startMs + 1),
    required: raw.required !== false,
    available: raw.available !== false,
    missingReason: typeof raw.missingReason === "string" ? raw.missingReason.trim() : "",
    candidates: Array.isArray(raw.candidates) ? raw.candidates.filter(isNonEmptyString) : [],
  };
}

export function parseRecommendResponse(payload) {
  if (!isPlainObject(payload) || !Array.isArray(payload.matches)) {
    throw new ApiError("推荐接口响应缺少 matches 数组", { kind: "contract", code: "BAD_RECOMMEND" });
  }
  const warnings = [];
  const matches = payload.matches.map((raw, index) => {
    if (!isPlainObject(raw) || !isNonEmptyString(raw.originalId) || !isNonEmptyString(raw.templateVersion)) {
      throw new ApiError(`第 ${index + 1} 个模板缺少 originalId 或 templateVersion`, {
        kind: "contract",
        code: "BAD_MATCH",
      });
    }
    if (!Array.isArray(raw.slots)) {
      throw new ApiError(`模板 ${raw.originalId} 缺少 slots 数组`, { kind: "contract", code: "BAD_SLOTS" });
    }
    if (!isNonEmptyString(raw.original)) {
      warnings.push(`模板 ${raw.originalId} 未提供有效原片地址（original 为空）`);
    }
    if (!isNonEmptyString(raw.sourceHash)) {
      warnings.push(`模板 ${raw.originalId} 缺少 sourceHash`);
    }
    return {
      originalId: raw.originalId.trim(),
      originalVersion: Number.isInteger(raw.originalVersion) && raw.originalVersion >= 1 ? raw.originalVersion : 1,
      sourceHash: typeof raw.sourceHash === "string" ? raw.sourceHash : "",
      templateVersion: raw.templateVersion.trim(),
      title: isNonEmptyString(raw.title) ? raw.title.trim() : isNonEmptyString(raw.name) ? raw.name.trim() : "",
      reason: typeof raw.reason === "string" && raw.reason.trim() ? raw.reason.trim() : "同行业模板匹配",
      original: typeof raw.original === "string" ? raw.original.trim() : "",
      cover: isNonEmptyString(raw.cover) ? raw.cover.trim() : isNonEmptyString(raw.poster) ? raw.poster.trim() : "",
      slots: raw.slots.map((slot, slotIndex) => normalizeSlot(slot, slotIndex, warnings)),
    };
  });
  return {
    trace: typeof payload.trace === "string" ? payload.trace : "",
    matches,
    warnings,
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
  return {
    trace: typeof payload.trace === "string" ? payload.trace : "",
    item: payload.item.trim(),
    revision: payload.revision,
    preview: typeof payload.preview === "string" ? payload.preview : "",
    sessionId: payload.sessionId.trim(),
    original: typeof payload.original === "string" ? payload.original : "",
    missingSlots: payload.missingSlots.filter(isNonEmptyString),
    confirmable: payload.confirmable,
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

export function describeApiError(error) {
  if (error instanceof ApiError) {
    if (error.kind === "network") {
      return {
        title: "服务连接失败",
        message: "无法连接同源接口，请确认 127.0.0.1:8765 服务已启动后重试。",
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
    return {
      title: "服务错误",
      message: error.code ? `${label} · 错误码 ${error.code}` : label,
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
