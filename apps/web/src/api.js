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
    if (settings.inspection) headers.delete("X-Shop-Token");
    if (settings.token && !settings.inspection) headers.set("X-Shop-Token", settings.token);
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
        credentials: getSettings().inspection ? "omit" : "same-origin", redirect:"error", cache:"no-store",
      });
    } catch (error) {
      if (error?.name === "AbortError") throw error;
      throw new ApiError(`请求 ${path} 网络失败`, { kind: "network", path, details: error });
    }

    const payload = response.ok && options.binary ? await response.blob() : await readPayload(response);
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
    getCatalog() {
      return request("/api/industry-catalog",{parse:data=>data});
    },
    createShop({ name, category = "hotpot", signal, identity=false }) {
      return request("/api/shops", {
        method: "POST",
        body: identity && !getSettings().mock ? {name,category:industryFields(category).tagId} : { name, ...(identity ? industryFields(category) : {category}) },
        idempotencyKey: newIdempotencyKey("shop"),
        parse: raw=>resolveShop(parseShop(raw)),
        signal,
      });
    },
    async correctShop(id,category) {
      const expected = industryFields(category);
      if (getSettings().mock) return this.correctMockShop(id,category);
      const path = "/api/shops/"+encodeURIComponent(id);
      await request(path,{method:"POST",body:{category:expected.tagId}});
      const result = await this.getShop(id);
      const shop = result.data;
      if (shop.id!==id || shop.tagId!==expected.tagId || shop.groupId!==expected.groupId ||
          shop.catalogVersion!==expected.catalogVersion) throw Error("改档回读不一致，请重新加载门店");
      return result;
    },
    async getTemplates(id) {
      // Mock recommendations carry their own slot definitions.
      if (getSettings().mock) return {data:[], mock:true, status:200};

      return request("/api/shops/"+encodeURIComponent(id)+"/templates",{parse:data=>{
        if (!Array.isArray(data?.templates) || data.templates.some(t=>
          !t?.template_version || !Array.isArray(t.slots) || !t.slots.length ||
          t.slots.some(s=>!s?.slot) || !Array.isArray(t.applicableCategories)))
          throw Error("模板列表响应异常，请检查模板版本、适用行业与槽位数组");
        if (data.shop_id!==id) throw Error("模板列表与门店不匹配");
        return data.templates;
      }});
    },
    correctMockShop(id,category) {
      if (!getSettings().mock) throw Error("当前后端暂未开放行业纠正接口");
      return request("/api/shops/"+encodeURIComponent(id),{method:"PATCH",body:industryFields(category),parse:raw=>resolveShop(parseShop(raw))});
    },
    getShop(id, { signal } = {}) {
      return request(`/api/shops/${encodeURIComponent(id)}`, { parse: raw=>resolveShop(parseShop(raw)), signal });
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
    getShopRecommendations(shopId, { photos, idempotencyKey, signal, generic=false } = {}) {
      if (Array.isArray(photos)) {
        return request(`/api/shops/${encodeURIComponent(shopId)}/recommend`, {
          method: "POST",
          body: { photos },
          idempotencyKey,
          parse: parseLocalRecommendResponse,
          signal,
        });
      }
      const demo = getSettings().mock && generic;
      return request(`/api/shops/${encodeURIComponent(shopId)}/recommend`+(demo ? "?generic=1" : ""), {
        parse: payload=>{
          const rec = parseLocalRecommendResponse(payload);
          if (demo) for (const match of rec.matches) match.demoAuthorized = true;
          return rec;
        },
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
          credentials: getSettings().inspection ? "omit" : "same-origin", redirect:"error", cache:"no-store",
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
      row.exclusion || (!confirmation ? "缺少确认凭证，请重新确认" :
      !row.valid || !item || !Number.isInteger(revision) || revision < 1 ? "确认已失效，请重新确认" :
      items.has(item) ? "重复条目" : "");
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
  return async (op, scope, fields, current = ()=>true) => {
    if (pending) return;
    pending = true;
    try {
      const body = {...scope,...fields};
      const bytes = new TextEncoder().encode(JSON.stringify(body));
      const digest = await crypto.subtle.digest("SHA-256", bytes);
      const key = op + "-" + (
        Array.from(new Uint8Array(digest), b=>b.toString(16).padStart(2,"0")).join(""));
      if (!current()) return;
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
      if (e.status === 409) throw Object.assign(Error("409 请求冲突：幂等键与内容不匹配或版本已变化，请刷新并重新确认"),{status:409});
      if (e.status === 403) throw Object.assign(Error("无权限，请重新授权"),{code:"DENIED"});
      throw e;
    } finally { pending = false; }
  };
}

export function localMedia(path) {
  return typeof path === "string" && /^\/(?!\/)[^\\\s\x00-\x1f]+$/.test(path);
}

export function parseResult(r, attempt) {
  const states = ["pending","passed","rejected"];
  if (!attempt || r?.attempt !== attempt || !states.includes(r.autoReview) ||
      !states.includes(r.humanReview) || typeof r.canDownload !== "boolean" ||
      Object.keys(r).length !== 8 || !Array.isArray(r.issues) ||
      !r.issues.every(x=>typeof x==="string" && x.length) ||
      (r.canDownload && !deliveryGate(r).download) || !(r.outputHash === null ||
        typeof r.outputHash === "string" && /^[a-f0-9]{64}$/.test(r.outputHash)) ||
      !(r.previewUrl === null || localMedia(r.previewUrl)) ||
      !(r.deliveryId === null || typeof r.deliveryId === "string" && r.deliveryId.trim()))
    throw Error("复核结果格式错误或生成记录不匹配");
  return r;
}

export function deliveryGate(r) {
  const dual = !!r.outputHash && r.autoReview === "passed" && r.humanReview === "passed";
  return {review:!!(r.outputHash && r.previewUrl && r.autoReview === "passed" && !r.deliveryId),
    deliver:dual && !r.deliveryId, download:dual && !!r.deliveryId && r.canDownload};
}

export function decision(r, passed, reason) {
  if (!deliveryGate(r).review || typeof passed !== "boolean" || (!passed && !reason.trim()))
    throw Error("请选择审核结论，驳回时必须填写原因");
  return {attempt:r.attempt,outputHash:r.outputHash,passed,reason:reason.trim() || "OK"};
}

import {industryError, industries, industryFields, resolveShop} from "./slots.js";

export function batchExclusion(match,bindings=[],category="hotpot") {
  const mismatch = industryError(match,category);
  if (mismatch) return mismatch;
  if (match?.declaration) {
    const required = match.slots.filter(s=>s.required && !bindings.some(b=>b.slot===s.slot && b.assetHash));
    if (required.length) return "缺少必选素材："+required.map(s=>s.label || s.slot).join("、");
    return bindings.some(b=>!match.slots.some(s=>s.slot===b.slot)) ? "绑定不在模板声明中" : "";
  }
  if (!industries.get(category).legacy) {
    const missing = match.slots.filter(s=>!bindings.some(b=>b.slot===s.slot && b.assetHash));
    if (missing.length) return "缺少必选素材："+missing.map(s=>s.label || s.slot).join("、");
    return bindings.length===match.slots.length ? "" : "存在多余或跨行业槽位";
  }
  const duration = new Map(industries.get(category).batch.map(t=>[t.id+"@1",t.ms]));
  if (!duration.has(match?.templateVersion) || match.aspectRatio !== "9:16" ||
      match.durationMs !== duration.get(match.templateVersion) ||
      bindings.some(b=>b.slot==="person") || match.slots?.some(s=>s.slot==="person" && s.required))
    return "不可入批，仅支持无人物竖版 classic@1（15 秒）或 signature@1（20 秒），可预览原片";
  return "";
}

export async function verifyArtifact(blob,ext,result) {
  const type = blob.type.split(";")[0];
  if (ext==="json" && type==="application/json") {
    const m = JSON.parse(await blob.text());
    if (Object.keys(m).length===3 && m.deliveryId===result.deliveryId &&
        m.attempt===result.attempt && m.outputHash===result.outputHash) return blob;
  }
  if (ext==="mp4" && type==="video/mp4" && blob.size &&
      sha256Bytes(new Uint8Array(await blob.arrayBuffer()))===result.outputHash) return blob;
  throw Error("文件类型、清单或摘要不符，已阻止下载");
}
import { sha256Bytes } from "./sha256.js";

export function inspectionLink(page,store,attempt) {
  const url = new URL(page);
  url.hash = "";
  url.search = new URLSearchParams({store,attempt});
  return url.href;
}

export function inspectionClient({tenant,devUser,store,attempt},fetchImpl) {
  const valid = id=>typeof id==="string" && /^[a-zA-Z0-9_-]+$/.test(id);
  if (!valid(store) || !valid(attempt) || !tenant.trim() || !devUser.trim())
    throw Error("请核对审片链接、租户和审核员身份");
  const api = createApiClient(()=>({tenant,devUser,inspection:true}),fetchImpl);
  const base = "/api/shops/"+store+"/attempts/"+attempt;
  return {
    batchRequest(path,options={}) {
      if (!(path===base+"/result" && !options.method ||
          path==="/v1/review" && options.method==="POST" && options.body?.store===store &&
          options.body.attempt===attempt)) throw Error("审片入口仅支持查看和审核指定成片");
      return api.batchRequest(path,options);
    },
    fetchMediaBlob(path,options) {
      if (!localMedia(path) || !path.startsWith(base+"/preview/") ||
          !valid(path.slice((base+"/preview/").length))) throw Error("审片预览地址无效");
      return api.fetchMediaBlob(path,options);
    }
  };
}

// One retry for a lost response, one renewal for an expired ticket.
// A new user action always starts with a new signing key.
export async function signedAction(read,post,result,accept) {
  for (let round=0;round<2;round++) {
    const latest = await read();
    if (latest.issues.some(code=>code.toUpperCase()==="REVOKED"))
      throw Object.assign(Error("授权已撤销"),{code:"REVOKED",status:403});
    // The first successful deliver can create the delivery before its ticket expires.
    const justDelivered = round && !result.deliveryId && !accept && latest.deliveryId;
    if (latest.attempt!==result.attempt || latest.outputHash!==result.outputHash ||
        (!justDelivered && latest.deliveryId!==result.deliveryId) ||
        !(latest.deliveryId ? deliveryGate(latest).download : deliveryGate(latest).deliver))
      throw Error("成片或权限已变化，请重新查询");
    const key = newIdempotencyKey("deliver");
    const issue = ()=>post("deliver",{attempt:result.attempt},"application/json",key);
    let d;
    try { d = await issue(); }
    catch (e) {
      if (e.code?.toUpperCase()==="REVOKED" || !(e.kind==="network" || e.status>=500)) throw e;
      d = await issue();
    }
    if (!d.ticket || d.outputHash!==result.outputHash || !Number.isFinite(d.expiresMs))
      throw Error("交付凭据或摘要无效");
    if (d.expiresMs<=Date.now()) continue;
    if (!accept) return d;
    try { return await post("download",{ticket:d.ticket},accept); }
    catch (e) {
      if (e.code?.toUpperCase()==="REVOKED" || !(e.code==="EXPIRED" ||
          (e.code==="DENIED" && d.expiresMs<=Date.now()))) throw e;
    }
  }
  throw Error("交付凭据过期，请重新查询");
}

// Unwrap each API result once, before publishing any part of the shop state.
export async function readShopWorkspace(client,id,generic=false) {
  const [{data:list},{data:rec},{data:templates}] = await Promise.all([
    client.listShopPhotos(id), client.getShopRecommendations(id,{generic}), client.getTemplates(id)
  ]);
  if (!Array.isArray(list?.photos)) throw Error("照片列表响应异常，请重新加载");
  if (!Array.isArray(rec?.matches)) throw Error("推荐列表响应异常，请重新加载");
  if (!Array.isArray(templates)) throw Error("模板列表响应异常，请重新加载");
  return {list,rec,templates};
}
