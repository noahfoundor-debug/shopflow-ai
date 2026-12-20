import {
  ApiError,
  isPlainObject,
  parseConfirmResponse,
  parseLocalPreviewResponse,
  parseLocalRecommendResponse,
  parsePhoto,
  parsePhotoListResponse,
  parsePlaybackResponse,
  parsePreviewResponse,
  parseRecommendResponse,
  parseShop,
  parseUploadResponse,
} from "./contract.js";
import { createMockFetch } from "./mock.js";

const STATUS_CODE_FALLBACK = {
  400: "INVALID",
  401: "LOGIN",
  403: "DENIED",
  404: "NOT_FOUND",
  405: "METHOD_NOT_ALLOWED",
  409: "CONFLICT",
  413: "PAYLOAD_TOO_LARGE",
  415: "UNSUPPORTED_MEDIA",
  422: "INVALID",
  429: "LIMIT",
  500: "INTERNAL",
  501: "NOT_IMPLEMENTED",
  503: "BUSY",
};

export function newIdempotencyKey(prefix) {
  const random =
    globalThis.crypto && typeof globalThis.crypto.randomUUID === "function"
      ? globalThis.crypto.randomUUID()
      : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  return `${prefix}-${random}`;
}

async function readPayload(response) {
  if (response.status === 204) return null;
  const contentType = response.headers.get("content-type") || "";
  const text = await response.text();
  if (!text) return null;
  if (contentType.includes("application/json") || text.trim().startsWith("{") || text.trim().startsWith("[")) {
    try {
      return JSON.parse(text);
    } catch {
      throw new ApiError(`接口返回了无法解析的 JSON（HTTP ${response.status}）`, {
        kind: response.ok ? "contract" : "http",
        status: response.status,
        path: response.url,
      });
    }
  }
  return text;
}

export function createApiClient(getSettings, fetchImpl) {
  const mockFetch = createMockFetch();

  function resolveFetch() {
    if (typeof fetchImpl === "function") return fetchImpl;
    if (getSettings().mock) return mockFetch;
    return globalThis.fetch.bind(globalThis);
  }

  function buildHeaders(options = {}) {
    const settings = getSettings();
    const headers = new Headers(options.headers || {});
    if (!options.skipAccept) headers.set("Accept", "application/json");
    if (settings.devUser) headers.set("X-Dev-User", settings.devUser);
    if (settings.tenant) headers.set("X-Dev-Tenant", settings.tenant);
    if (settings.token) headers.set("X-Shop-Token", settings.token);
    if (options.idempotencyKey) headers.set("Idempotency-Key", options.idempotencyKey);
    return headers;
  }

  async function request(path, options = {}) {
    const settings = getSettings();
    const headers = buildHeaders(options);
    let body = options.body;
    if (path.startsWith("/v1/") && isPlainObject(body) && body.tenant !== undefined && settings.tenant && body.tenant !== settings.tenant) {
      throw new ApiError("请求体 tenant 必须与 X-Dev-Tenant 一致", {
        kind: "contract",
        code: "TENANT_MISMATCH",
        path,
      });
    }
    if (isPlainObject(body) || Array.isArray(body)) {
      headers.set("Content-Type", "application/json; charset=utf-8");
      body = JSON.stringify(body);
    }

    let response;
    try {
      response = await resolveFetch()(path, {
        method: options.method || "GET",
        headers,
        body,
        signal: options.signal,
        credentials: "same-origin",
      });
    } catch (error) {
      if (error?.name === "AbortError") throw error;
      throw new ApiError(`请求 ${path} 网络失败`, { kind: "network", path, details: error });
    }

    const payload = await readPayload(response);
    const mock = response.headers.get("x-shopflow-mock") === "1";
    if (!response.ok) {
      const bodyObj = isPlainObject(payload) ? payload : {};
      const code =
        (typeof bodyObj.code === "string" && bodyObj.code) ||
        STATUS_CODE_FALLBACK[response.status] ||
        `HTTP_${response.status}`;
      const retryable =
        typeof bodyObj.retryable === "boolean"
          ? bodyObj.retryable
          : [408, 425, 429, 500, 502, 503, 504].includes(response.status);
      const trace = typeof bodyObj.trace === "string" ? bodyObj.trace : response.headers.get("x-trace-id") || "";
      const detailText = typeof payload === "string" && payload.trim() ? `：${payload.trim().slice(0, 160)}` : "";
      throw new ApiError(`HTTP ${response.status} ${code}${detailText}`, {
        kind: "http",
        status: response.status,
        code,
        retryable,
        trace,
        path,
        details: isPlainObject(payload) ? payload : { message: detailText },
      });
    }

    if (!options.parse) {
      return { data: payload, mock, status: response.status, headers: response.headers };
    }
    try {
      return { data: options.parse(payload), mock, status: response.status, headers: response.headers };
    } catch (error) {
      if (error instanceof ApiError) {
        error.status = response.status;
        error.trace = isPlainObject(payload) && typeof payload.trace === "string" ? payload.trace : "";
        error.path = path;
      }
      throw error;
    }
  }

  return {
    batchRequest: request,
    getHealth({ signal } = {}) {
      return request("/health", { signal });
    },
    createShop({ name, category = "hotpot", signal }) {
      return request("/api/shops", {
        method: "POST",
        body: { name, category },
        idempotencyKey: newIdempotencyKey("shop"),
        parse: parseShop,
        signal,
      });
    },
    getShop(id, { signal } = {}) {
      return request(`/api/shops/${encodeURIComponent(id)}`, { parse: parseShop, signal });
    },
    uploadShopPhoto({ shopId, slot, sha256, size, file, idempotencyKey, signal }) {
      const form = new FormData();
      form.set("file", file, file.name || "photo.png");
      form.set("slot", slot);
      if (sha256) form.set("sha256", sha256);
      if (size) form.set("size", String(size));
      return request(`/api/shops/${encodeURIComponent(shopId)}/photos`, {
        method: "POST",
        body: form,
        idempotencyKey,
        parse: parsePhoto,
        signal,
      });
    },
    listShopPhotos(shopId, { signal } = {}) {
      return request(`/api/shops/${encodeURIComponent(shopId)}/photos`, {
        parse: parsePhotoListResponse,
        signal,
      });
    },
    getShopRecommendations(shopId, { photos, idempotencyKey, signal } = {}) {
      if (Array.isArray(photos)) {
        return request(`/api/shops/${encodeURIComponent(shopId)}/recommend`, {
          method: "POST",
          body: { photos },
          idempotencyKey,
          parse: parseLocalRecommendResponse,
          signal,
        });
      }
      return request(`/api/shops/${encodeURIComponent(shopId)}/recommend`, {
        parse: parseLocalRecommendResponse,
        signal,
      });
    },
    getShopPreview(shopId, { signal } = {}) {
      return request(`/api/shops/${encodeURIComponent(shopId)}/preview`, {
        parse: parseLocalPreviewResponse,
        signal,
      });
    },
    async fetchMediaBlob(url, { signal } = {}) {
      let response;
      try {
        response = await resolveFetch()(url, {
          method: "GET",
          headers: buildHeaders({ skipAccept: true }),
          signal,
          credentials: "same-origin",
        });
      } catch (error) {
        if (error?.name === "AbortError") throw error;
        throw new ApiError(`读取素材 ${url} 网络失败`, { kind: "network", path: url });
      }
      if (!response.ok) {
        throw new ApiError(`读取素材失败（HTTP ${response.status}）`, {
          kind: "http",
          status: response.status,
          code: STATUS_CODE_FALLBACK[response.status] || `HTTP_${response.status}`,
          path: url,
        });
      }
      return response.blob();
    },
    uploadPhoto({ tenant, store, grant, expiresMs, sha256, size, file, idempotencyKey, signal }) {
      const form = new FormData();
      form.set("tenant", tenant);
      form.set("store", store);
      form.set("grant", grant);
      form.set("expiresMs", String(expiresMs));
      form.set("sha256", sha256);
      form.set("size", String(size));
      form.set("file", file, file.name || "photo.jpg");
      return request("/v1/upload", {
        method: "POST",
        body: form,
        idempotencyKey,
        parse: parseUploadResponse,
        signal,
      });
    },
    recommend({ tenant, store, photos, industry, idempotencyKey, signal }) {
      return request("/v1/recommend", {
        method: "POST",
        body: { tenant, store, photos, industry },
        idempotencyKey,
        parse: parseRecommendResponse,
        signal,
      });
    },
    preview(payload, { signal } = {}) {
      return request("/v1/preview", {
        method: "POST",
        body: payload,
        idempotencyKey: newIdempotencyKey("preview"),
        parse: parsePreviewResponse,
        signal,
      });
    },
    playback(payload, { playedRanges, signal } = {}) {
      const headers = {};
      if (playedRanges) {
        headers["X-Played-Ranges"] = JSON.stringify(playedRanges);
      }
      return request("/v1/playback", {
        method: "POST",
        body: payload,
        headers,
        idempotencyKey: newIdempotencyKey("playback"),
        parse: parsePlaybackResponse,
        signal,
      });
    },
    confirm(payload, { signal } = {}) {
      return request("/v1/confirm", {
        method: "POST",
        body: payload,
        idempotencyKey: newIdempotencyKey("confirm"),
        parse: parseConfirmResponse,
        signal,
      });
    },
  };
}

export function eligible(rows, store) {
  const items = new Map(), errors = [];
  for (const row of rows) {
    const {item, revision, confirmation} = row;
    const reason = row.store !== store ? "跨店禁止提交" :
      !confirmation ? "尚未确认" :
      !row.valid || !item || !Number.isInteger(revision) || revision < 1 ? "确认已失效，请重新确认" :
      items.has(item) ? "重复条目" : "";
    if (reason) errors.push(row.key + " · " + reason);
    else items.set(item, {item, revision, confirmation});
  }
  return {items:[...items.values()].sort((a,b)=>a.item.localeCompare(b.item)), errors};
}

export function controls(line, stale = false) {
  const {state, reason = "", videoUrl} = line;
  const video = state === "delivered" && !stale && reason === "NONE" && typeof videoUrl === "string" &&
    /^\/(?!\/)[^\\\s?#]+\.mp4$/i.test(videoUrl) ? videoUrl : "";
  const label = ({queued:"排队中", running:"生成中", checking:"生成中", cancelled:"已取消",
    failed:"失败", blocked:"已拦截", delivered:video ? "成功" : "成片不可用"})[state] || "状态未知";
  const hint = /REVOK|GRANT|DENIED|AUTH|RIGHT/.test(reason) ? "请重新授权并确认" :
    stale || /STALE|VERSION|REVISION|CONFIRM|OLD/.test(reason) ? "请重新确认当前版本" :
    /PHOTO|ASSET|MATERIAL|INPUT/.test(reason) ? "请更换素材并重新确认" :
    state !== "failed" ? "仅失败项可重试" :
    ["TIMEOUT","WORKER_LOST","RENDER_ERROR"].includes(reason) && line.retryable !== false ? "" : "请核查失败原因";
  return {label, video, cancel:state === "queued", retry:!hint, hint};
}

export function batchClient(request) {
  let pending = false;
  return async (op, scope, fields) => {
    if (pending) return;
    pending = true;
    try {
      const body = {...scope,...fields};
      const bytes = new TextEncoder().encode(JSON.stringify(body));
      const digest = await crypto.subtle.digest("SHA-256", bytes);
      const key = op + "-" + (
        Array.from(new Uint8Array(digest), b=>b.toString(16).padStart(2,"0")).join(""));
      const {data} = await request("/v1/"+op,{method:"POST",body,idempotencyKey:key});
      if ((op === "batch" && !data?.batch) || (["batch","status"].includes(op) &&
        (!Array.isArray(data?.lines) || !data.lines.length || data.lines.some(l=>!l.lineId || !l.attempt || !l.item || !l.state || (op === "status" && !l.reason?.trim()))))) {
        throw Error("批次响应不完整，请刷新");
      }
      return data;
    } catch (e) {
      if (e.status === 401) throw Object.assign(Error("请重新登录后恢复批次"),{status:401});
      if (e.code === "REVOKED") throw Object.assign(Error("授权已撤销或过期，请重新授权"),{code:e.code});
      if (e.code === "STALE_CONFIRMATION") throw Object.assign(Error("旧确认已失效，请重新确认"),{code:e.code});
      if (e.status === 409) throw Error("409 请求冲突：幂等键与内容不匹配或版本已变化，请刷新并重新确认");
      if (e.status === 403) throw Object.assign(Error("无权限，请重新授权"),{code:"DENIED"});
      throw e;
    } finally { pending = false; }
  };
}
