import {
  ApiError,
  isPlainObject,
  parseConfirmResponse,
  parsePlaybackResponse,
  parsePreviewResponse,
  parseRecommendResponse,
  parseShop,
  parseUploadResponse,
} from "./contract.js";

const STATUS_CODE_FALLBACK = {
  401: "LOGIN",
  403: "DENIED",
  409: "CONFLICT",
  422: "INVALID",
  429: "LIMIT",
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

export function createApiClient(getSettings, fetchImpl = globalThis.fetch.bind(globalThis)) {
  async function request(path, options = {}) {
    const settings = getSettings();
    const headers = new Headers(options.headers || {});
    headers.set("Accept", "application/json");
    if (settings.token) {
      headers.set("Authorization", `Bearer ${settings.token}`);
    }
    if (options.idempotencyKey) {
      headers.set("Idempotency-Key", options.idempotencyKey);
    }

    let body = options.body;
    if (isPlainObject(body) || Array.isArray(body)) {
      headers.set("Content-Type", "application/json; charset=utf-8");
      body = JSON.stringify(body);
    }

    let response;
    try {
      response = await fetchImpl(path, {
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
        details: payload,
      });
    }

    if (!options.parse) {
      return { data: payload, mock, status: response.status };
    }
    try {
      return { data: options.parse(payload), mock, status: response.status };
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
    playback(payload, { signal } = {}) {
      return request("/v1/playback", {
        method: "POST",
        body: payload,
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
    async probeVideo(url, { signal } = {}) {
      try {
        const settings = getSettings();
        const headers = new Headers({ Range: "bytes=0-1023" });
        if (settings.token) headers.set("Authorization", `Bearer ${settings.token}`);
        const response = await fetchImpl(url, { method: "GET", headers, signal, credentials: "same-origin" });
        return {
          ok: response.ok,
          status: response.status,
          mock: response.headers.get("x-shopflow-mock") === "1",
        };
      } catch (error) {
        if (error?.name === "AbortError") throw error;
        return { ok: false, status: 0, mock: false };
      }
    },
  };
}
