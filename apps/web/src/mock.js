import { canonicalJson, sha256Bytes } from "./sha256.js";

function jsonResponse(status, payload, extraHeaders = {}) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "x-shopflow-mock": "1",
      ...extraHeaders,
    },
  });
}

function errorResponse(status, code, message) {
  return jsonResponse(status, {
    trace: `tr_mock_${Math.random().toString(36).slice(2, 10)}`,
    code,
    message,
    retryable: status === 429 || status === 503,
  });
}

const sharedMockDb = {
  shops: new Map(),
  photos: new Map(),
  files: new Map(),
  idem: new Map(),
  videos: new Map(),
  videoHashes: new Map(),
  videoIdem: new Map(),
  videoFingerprints: new Map(),
  staged: new Map(),
  sourcesByTenant: new Map(),
  videoSerial: 0,
  uploadSerial: 0,
};

function mockRole(user) {
  if (user === "shop-only" || user === "shop_member" || user === "clerk") {
    return { operator: false, reviewer: false, read: false, shopMember: true };
  }
  if (user === "editor-only" || user === "operator" || user === "editor") {
    return { operator: true, reviewer: false, read: true, shopMember: false };
  }
  if (user === "reviewer-only" || user === "reviewer") {
    return { operator: false, reviewer: true, read: true, shopMember: false };
  }
  return { operator: true, reviewer: true, read: true, shopMember: true };
}

function mockSources(tenant) {
  if (!sharedMockDb.sourcesByTenant.has(tenant)) {
    const expires = Math.floor(Date.now() / 1000) + 86400;
    const rows = tenant === "empty-sources" ? [] : [
      { grantId: "grant-manual-ref", intake: "manual_import", usage: "reference", expires },
      { grantId: "grant-manual-prod", intake: "manual_import", usage: "production", expires },
      {
        grantId: "grant-fetch-prod",
        intake: "authorized_fetch",
        usage: "production",
        expires,
        sourceRef: "fixture:feed:1",
        sourceHash: "a".repeat(64),
        sourceEvidence: ["fixture:manifest"],
      },
    ];
    sharedMockDb.sourcesByTenant.set(tenant, rows);
  }
  const now = Math.floor(Date.now() / 1000);
  return sharedMockDb.sourcesByTenant.get(tenant).filter((s) => s.expires > now);
}

export function createMockFetch() {
  const { shops, photos, files, idem, videos, videoHashes, videoIdem, staged } = sharedMockDb;

  const intakeError = (status, code) => jsonResponse(status, { error: code });
  const parseJson = (text) => {
    try { return { value: JSON.parse(text || "{}") }; }
    catch { return { error: intakeError(400, "INVALID_REQUEST") }; }
  };
  const checkVideoLabels = (labels) => {
    if (labels.catalogVersion !== catalogIdentity.version) return intakeError(409, "CONFLICT");
    for (const pair of labels.industries) {
      const group = Object.values(catalogIdentity.groups).find((g) => g.id === pair.groupId);
      const tag = Object.values(catalogIdentity.tags).find((t) => t.id === pair.tagId);
      if (!group?.active || !tag?.active || tag.groupId !== pair.groupId) return intakeError(422, "INVALID_LABELS");
    }
    return null;
  };
  const replayOrRun = (scopeKey, body, mutate) => {
    const canonical = canonicalJson(body);
    if (scopeKey && videoIdem.has(scopeKey)) {
      const saved = videoIdem.get(scopeKey);
      if (saved.canonical !== canonical) return intakeError(409, "CONFLICT");
      return jsonResponse(200, saved.snapshot, { "Idempotent-Replay": "true" });
    }
    const result = mutate();
    if (result.error) return result.error;
    if (scopeKey) videoIdem.set(scopeKey, { canonical, snapshot: structuredClone(result.record) });
    return jsonResponse(200, result.record);
  };

  return async function mockFetch(input, init = {}) {
    const url = new URL(typeof input === "string" ? input : input.url, "http://127.0.0.1:8765");
    const path = url.pathname;
    const method = (init.method || "GET").toUpperCase();
    const headers = new Headers(init.headers || {});
    const user = headers.get("x-dev-user") || "";
    const tenant = headers.get("x-dev-tenant") || "local";
    if (!user) return errorResponse(401, "LOGIN", "missing X-Dev-User (explicit ?mock=1)");
    const key = headers.get("idempotency-key") || "";
    const role = mockRole(user);

    if (path === "/api/video-sources" && method === "GET") {
      if (!headers.get("x-dev-tenant")) return intakeError(401, "UNAUTHENTICATED");
      if (!role.read) return intakeError(403, "FORBIDDEN");
      return jsonResponse(200, { sources: mockSources(tenant) });
    }

    if (path === "/api/video-uploads" && method === "POST") {
      if (!headers.get("x-dev-tenant")) return intakeError(401, "UNAUTHENTICATED");
      if (!role.operator) return intakeError(403, "FORBIDDEN");
      if (!(init.body instanceof FormData)) return intakeError(400, "INVALID_REQUEST");
      const file = init.body.get("file");
      const grantId = String(init.body.get("grantId") || "");
      const usage = String(init.body.get("usage") || "");
      const grant = mockSources(tenant).find((s) => s.grantId === grantId);
      if (!file || typeof file.arrayBuffer !== "function" || !grant || grant.intake !== "manual_import" || grant.usage !== usage) {
        return intakeError(403, "FORBIDDEN");
      }
      const bytes = new Uint8Array(await file.arrayBuffer());
      const signature = bytes.length >= 12 ? String.fromCharCode(...bytes.subarray(4, 8)) : "";
      if (!bytes.byteLength || signature !== "ftyp") return intakeError(415, "UNSUPPORTED_MEDIA");
      const sourceHash = sha256Bytes(bytes);
      const sourceRef = `staged:upload${++sharedMockDb.uploadSerial}`;
      const sourceEvidence = [`upload:${sourceHash.slice(0, 16)}`];
      staged.set(`${tenant}:${sourceRef}`, { bytes, sourceRef, sourceHash, sourceEvidence, grantId, usage, tenant });
      return jsonResponse(201, { sourceRef, sourceHash, sourceEvidence });
    }

    if (path === "/api/videos" && method === "POST") {
      if (!headers.get("x-dev-tenant")) return intakeError(401, "UNAUTHENTICATED");
      if (!role.operator) return intakeError(403, "FORBIDDEN");
      const parsed = parseJson(String(init.body || ""));
      if (parsed.error) return parsed.error;
      let body;
      try { body = parseIntakeRequest(parsed.value); }
      catch { return intakeError(400, "INVALID_REQUEST"); }
      const grant = mockSources(tenant).find((s) => s.grantId === body.grantId);
      if (!grant || grant.intake !== body.intake || grant.usage !== body.usage) return intakeError(403, "FORBIDDEN");
      let sourceHash, sourceEvidence;
      if (body.intake === "manual_import") {
        const obj = staged.get(`${tenant}:${body.sourceRef}`);
        if (!obj || obj.grantId !== body.grantId || obj.usage !== body.usage) return intakeError(403, "FORBIDDEN");
        sourceHash = obj.sourceHash;
        sourceEvidence = obj.sourceEvidence;
      } else {
        if (body.sourceRef !== grant.sourceRef) return intakeError(403, "FORBIDDEN");
        sourceHash = grant.sourceHash;
        sourceEvidence = grant.sourceEvidence;
      }
      if ((body.sourceHash !== undefined && body.sourceHash !== sourceHash) ||
          (body.sourceEvidence !== undefined && canonicalJson(body.sourceEvidence) !== canonicalJson(sourceEvidence))) {
        return intakeError(400, "INVALID_REQUEST");
      }
      let labels = body.labels;
      if (labels) {
        const labelError = checkVideoLabels(labels);
        if (labelError) return labelError;
      } else {
        labels = {
          catalogVersion: catalogIdentity.version,
          industries: [],
          scenes: [],
          sellingPoints: [],
          shots: [],
          replaceableTypes: [],
          evidence: ["video:decoded"],
          confidence: 0,
        };
      }
      const normalized = {
        intake: body.intake,
        sourceRef: body.sourceRef,
        sourceHash,
        sourceEvidence,
        grantId: body.grantId,
        usage: body.usage,
        labels,
        ...(body.metadata ? { metadata: body.metadata } : {}),
      };
      const hashKey = `${tenant}:${sourceHash}`;
      const fingerprint = canonicalJson(normalized);
      if (videoHashes.has(hashKey)) {
        const existingKey = videoHashes.get(hashKey);
        const existing = videos.get(existingKey);
        return sharedMockDb.videoFingerprints.get(existingKey) === fingerprint
          ? jsonResponse(200, existing)
          : intakeError(409, "CONFLICT");
      }
      const { metadata, ...videoFields } = normalized;
      const record = {
        ...videoFields,
        videoId: `v_mock_${(++sharedMockDb.videoSerial).toString(36)}${Math.random().toString(36).slice(2, 6)}`,
        tenant,
        revision: 1,
        review: "pending",
        history: [],
      };
      videos.set(`${tenant}:${record.videoId}`, record);
      videoHashes.set(hashKey, `${tenant}:${record.videoId}`);
      sharedMockDb.videoFingerprints.set(`${tenant}:${record.videoId}`, fingerprint);
      return jsonResponse(201, record);
    }

    const videoMatch = path.match(/^\/api\/videos\/(?!match$)([^/]+)(?:\/(corrections|reviews))?$/);
    if (videoMatch) {
      if (!headers.get("x-dev-tenant")) return intakeError(401, "UNAUTHENTICATED");
      const sub = videoMatch[2] || "";
      if (!sub && method === "GET" && !role.read) return intakeError(403, "FORBIDDEN");
      if (sub === "corrections" && method === "POST" && !role.operator) return intakeError(403, "FORBIDDEN");
      if (sub === "reviews" && method === "POST" && !role.reviewer) return intakeError(403, "FORBIDDEN");
      const record = videos.get(`${tenant}:${decodeURIComponent(videoMatch[1])}`);
      if (!record) return intakeError(404, "NOT_FOUND");
      if (!sub && method === "GET") {
        return jsonResponse(200, record);
      }
      if (sub === "corrections" && method === "POST") {
        const parsed = parseJson(String(init.body || ""));
        if (parsed.error) return parsed.error;
        let body;
        try { body = parseCorrectionRequest(parsed.value); }
        catch { return intakeError(400, "INVALID_REQUEST"); }
        const scopeKey = key ? JSON.stringify([tenant, user, method, path, key]) : "";
        return replayOrRun(scopeKey, body, () => {
          if (body.expectedRevision !== record.revision) return { error: intakeError(409, "CONFLICT") };
          const labelError = checkVideoLabels(body.labels);
          if (labelError) return { error: labelError };
          const event = {
            revision: record.revision + 1,
            actor: user,
            at: Math.floor(Date.now() / 1000),
            reason: body.reason,
            action: "correct",
            before: record.labels,
            after: body.labels,
          };
          record.labels = body.labels;
          record.review = "pending";
          record.revision = event.revision;
          record.history = [...record.history, event];
          return { record };
        });
      }
      if (sub === "reviews" && method === "POST") {
        const parsed = parseJson(String(init.body || ""));
        if (parsed.error) return parsed.error;
        let body;
        try { body = parseReviewRequest(parsed.value); }
        catch { return intakeError(400, "INVALID_REQUEST"); }
        const scopeKey = key ? JSON.stringify([tenant, user, method, path, key]) : "";
        return replayOrRun(scopeKey, body, () => {
          if (body.expectedRevision !== record.revision || record.review !== "pending") {
            return { error: intakeError(409, "CONFLICT") };
          }
          if (body.decision === "approved" && record.labels.industries.length === 0) {
            return { error: intakeError(422, "INVALID_LABELS") };
          }
          const event = {
            revision: record.revision + 1,
            actor: user,
            at: Math.floor(Date.now() / 1000),
            reason: body.reason,
            action: body.decision,
            before: record.labels,
            after: record.labels,
          };
          record.review = body.decision;
          record.revision = event.revision;
          record.history = [...record.history, event];
          return { record };
        });
      }
    }

    if (path === "/api/videos/match" && method === "POST") {
      if (!headers.get("x-dev-tenant")) return intakeError(401, "UNAUTHENTICATED");
      const parsed = parseJson(String(init.body || ""));
      if (parsed.error) return parsed.error;
      let query;
      try { query = parseMatchQuery(parsed.value); }
      catch { return intakeError(400, "INVALID_REQUEST"); }
      const shop = shops.get(query.shopId);
      if (!shop) return intakeError(404, "NOT_FOUND");
      if (shop.tenant !== tenant || !role.shopMember) return intakeError(403, "FORBIDDEN");
      const shopPhotos = photos.get(shop.id) || [];
      const validAssets = query.assetIds.filter((id) => shopPhotos.some((p) => (p.id === id || p.sha256 === id) && p.source !== "reference"));
      if (!validAssets.length) return jsonResponse(200, { status: "no_match", matches: [], missingSlots: ["interior"] });
      const targetTag = shop.tagId || industries.get(shop.category)?.tagId;
      const activeGrants = new Set(mockSources(tenant).map((s) => s.grantId));
      const candidates = [...videos.values()].filter((v) =>
        v.tenant === tenant && v.review === "approved" && v.usage === "production" &&
        activeGrants.has(v.grantId) &&
        v.labels.industries.some((p) => p.tagId === targetTag));
      if (!candidates.length) return jsonResponse(200, { status: "no_match", matches: [], missingSlots: [] });
      candidates.sort((a, b) => a.videoId.localeCompare(b.videoId));
      return jsonResponse(200, {
        status: "matched",
        matches: candidates.map((v) => ({
          videoId: v.videoId,
          revision: v.revision,
          templateVersion: `${shop.category}-tour@1`,
          costMinor: null,
          reasons: ["objective", "exact"],
        })),
        missingSlots: [],
      });
    }

    const checkIdem = (scope, bodyText) => {
      if (!key) return null;
      const mapKey = `${tenant}:${scope}:${key}`;
      const digest = sha256Bytes(new TextEncoder().encode(bodyText));
      if (idem.has(mapKey)) {
        const saved = idem.get(mapKey);
        if (saved.digest !== digest) return errorResponse(409, "CONFLICT", "Idempotency-Key reused with different body");
        return jsonResponse(saved.status, saved.payload, { "Idempotent-Replay": "true" });
      }
      return { save: (status, payload) => idem.set(mapKey, { digest, status, payload }) };
    };

    if (path==="/api/industry-catalog" && method==="GET") return jsonResponse(200,catalogFixture);
    if (path === "/health") {
      return jsonResponse(200, { status: "ok", service: "explicit-mock", has_video: false, video_status: "not_available" });
    }
    if (path === "/api/shops" && method === "POST") {
      const text = String(init.body || "");
      const replay = checkIdem("create_shop", text);
      if (replay instanceof Response) return replay;
      const body = JSON.parse(text || "{}");
      if (!body.name?.trim() || !industries.has(body.category)) return errorResponse(422, "INVALID", "name and supported category required");
      const id = `sh_mock_${Math.random().toString(36).slice(2, 8)}`;
      const shop = { id, name: body.name.trim(), category: body.category, tagId:body.tagId, groupId:body.groupId, catalogVersion:body.catalogVersion, tenant, owner: user, created_at: Date.now(), photo_count: 0, has_video: false, video_status: "not_available" };
      shops.set(id, shop);
      photos.set(id, []);
      const payload = { ...shop, shop_token: "sht_mock_secret", token_header: "X-Shop-Token" };
      replay?.save(201, payload);
      return jsonResponse(201, payload);
    }

    const shopMatch = path.match(/^\/api\/shops\/([^/]+)(?:\/(photos(?:\/[a-f0-9]{64}\/content)?|recommend|preview))?$/);
    if (shopMatch) {
      const shop = shops.get(shopMatch[1]);
      if (!shop) return errorResponse(404, "NOT_FOUND", "shop not found");
      if (shop.tenant !== tenant || shop.owner !== user) return errorResponse(403, "DENIED", "cross-shop access denied");
      const sub = shopMatch[2] || "";
      const list = photos.get(shop.id);

      if (method==="GET" && files.has(path)) return new Response(files.get(path));
      if (!sub && method==="PATCH") {
        const {category} = JSON.parse(init.body);
        if (!industries.has(category)) return errorResponse(422,"INVALID","未知行业");
        Object.assign(shop,JSON.parse(init.body));
        return jsonResponse(200,shop);
      }
      if (!sub && method === "GET") {
        return jsonResponse(200, { ...shop, photo_count: list.length, trace: "tr_mock" });
      }
      if (sub === "photos" && method === "GET") {
        return jsonResponse(200, { trace: "tr_mock", shop_id: shop.id, count: list.length, photos: list, has_video: false, video_status: "not_available" });
      }
      if (sub === "photos" && method === "POST") {
        const form = init.body;
        const file = form.get("file");
        const slot = String(form.get("slot") || "general");
        if (!categoriesFor(shop.category).some(c=>c.id===slot)) return errorResponse(422,"INVALID","行业槽位不匹配");
        const bytes = await file.arrayBuffer();
        const sha = sha256Bytes(bytes);
        const rawKey = `${slot}:${sha}:${file.name}`;
        const replay = checkIdem(`upload:${shop.id}`, rawKey);
        if (replay instanceof Response) return replay;
        const existing = list.find((p) => p.sha256 === sha && p.slot === slot && p.industry===shop.category);
        if (existing) return jsonResponse(200, existing, { "X-Photo-Deduplicated": "true" });
        const photo = {
          id: `ph_mock_${Math.random().toString(36).slice(2, 8)}`,
          shop_id: shop.id,
          sha256: sha,
          size: bytes.byteLength,
          format: file.type.split("/")[1] || "png",
          width: 1080,
          height: 1440,
          slot,
          industry:shop.category,
          filename: file.name,
          content_type: file.type,
          url: `/api/shops/${shop.id}/photos/${sha}/content`,
          metadata_url: `/api/shops/${shop.id}/photos/${sha}`,
          source: "local",
          grant_id: null,
          expires_ms: null,
          created_at: Date.now(),
          has_video: false,
          video_status: "not_available",
        };
        files.set(photo.url,file);
        list.push(photo);
        replay?.save(201, photo);
        return jsonResponse(201, photo);
      }
      if (sub === "recommend" && method === "GET") {
        return jsonResponse(200, buildMockRecommend(shop, list.filter(p=>p.industry===shop.category),url.searchParams.has("generic")));
      }
      if (sub === "preview" && method === "GET") {
        return jsonResponse(200, {
          trace: "tr_mock",
          shop_id: shop.id,
          has_video: false,
          video_status: "not_available",
          video: null,
          video_note: "显式模拟：无视频原片（has_video=false）",
          confirmable: false,
          original_preview: { has_video: false, video_status: "not_available", video: null, original: null, photos: list.filter(p=>p.industry===shop.category) },
        });
      }
    }
    if (path.startsWith("/v1/") && method === "POST") {
      return errorResponse(501, "NOT_IMPLEMENTED", "endpoint outside BE02 scope and not implemented");
    }
    return errorResponse(404, "NOT_FOUND", "mock route not found");
  };
}

import { industries, categoriesFor, genericDemo, catalogFixture, catalogIdentity } from "./slots.js";
import { parseCorrectionRequest, parseIntakeRequest, parseMatchQuery, parseReviewRequest } from "./contract.js";

function buildMockRecommend(shop, list, generic) {
  const config = industries.get(shop.category);
  const interval = 5000;
  const templates = generic && genericDemo.applicable.includes(shop.category) ? [genericDemo] : config.batch;
  const defs = templates.map(t=>({...t,
    slots:t.slots.map(id=>[id,config.categories.find(c=>c.id===id).label,true])
  }));
  const recommendations = defs.map((def, index) => {
    const slots = def.slots.map(([slot, label, required], i) => {
      const matched = list.filter((p) => p.slot === slot);
      return {
        slot,
        label,
        startMs: i * interval,
        endMs: (i + 1) * interval,
        required,
        available: matched.length > 0,
        missingReason: matched.length ? "" : `缺少${label}素材（slot=${slot}）`,
        candidates: matched.map((p) => p.sha256),
        photo_urls: matched.map((p) => p.url),
        description: "",
      };
    });
    const missing = slots.filter((s) => s.required && !s.available);
    return {
      template_id: def.id,
      template_version: `${def.id}@1`,
      version: 1,
      name: def.name,
      rank: index + 1,
      score: Math.round((100 * slots.filter((s) => s.available).length) / slots.length),
      duration_ms: slots.at(-1).endMs,
      aspect_ratio: "9:16",
      min_photos: slots.length,
      reasons: [config.name+" · 合成空景 · 模拟/测试占位"],
      covered_slots: slots.filter((s) => s.available).map((s) => s.slot),
      missing_slots: missing.map((s) => s.slot),
      missing_hints: missing.map((s) => ({ kind: "slot", slot: s.slot, message: `缺少${s.label}槽位素材：请上传 slot=${s.slot}` })),
      has_video: false,
      video_status: "not_available",
      slots,
    };
  });
  return {
    trace: "tr_mock",
    shop_id: shop.id,
    category: shop.category,
    has_video: false,
    video_status: "not_available",
    video_note: "显式模拟模式（?mock=1）：无视频处理能力",
    photo_count: list.length,
    photos: list,
    missing_hints: list.length ? recommendations[0]?.missing_hints || [] : [{ kind: "no_photos", message: "缺少原片：本店尚未上传任何照片" }],
    original_preview: { has_video: false, video_status: "not_available", video: null, original: list[0]?.url || null, photos: list },
    recommendations,
  };
}

// Explicit test fixture only. No production shop receives a grant here.
export function batchFixture(access) {
  const history = new Map(), batches = new Map();
  let serial = 0;
  return async (path, {body, idempotencyKey}) => {
    const {user,tenant,store,granted,stale} = access;
    const fail = (status,code)=>{ throw Object.assign(Error(code),{status,code}); };
    if (!user) fail(401,"LOGIN");
    if (user !== access.owner || tenant !== body.tenant || store !== body.store) fail(403,"DENIED");
    const read = path === "/v1/status";
    if (!read && !granted) fail(403,"REVOKED");
    if (!read && stale) fail(409,"STALE_CONFIRMATION");
    const key = JSON.stringify([user,tenant,store,path,idempotencyKey]);
    const saved = history.get(key);
    const text = JSON.stringify(body);
    if (saved && saved.text !== text) fail(409,"CONFLICT");
    if (saved && !read) return structuredClone(saved.result);
    const data = {trace:"fixture"};
    if (path === "/v1/batch") {
      data.batch = "b"+ ++serial;
      data.lines = body.items.map(({item,revision})=>({item,revision,lineId:"l"+ ++serial,attempt:"a"+ ++serial,state:"queued"}));
      batches.set(data.batch,data.lines.map(l=>({...l,state:"failed",reason:"TIMEOUT"})));
    } else if (read) {
      const lines = batches.get(body.batch);
      if (!lines) fail(403,"DENIED");
      data.lines = lines.map(l=>({...l,reason:!granted ? "REVOKED" : stale ? "STALE_CONFIRMATION" : l.reason}));
    } else {
      const line = [...batches.values()].flat().find(l=>l.attempt === body.attempt);
      if (!line) fail(409,"CONFLICT");
      if (path === "/v1/cancel") {
        if (line.state !== "queued") fail(409,"CONFLICT");
        data.state = line.state = "cancelled";
        line.reason = "CANCELLED";
      } else {
        if (!batches.get(body.batch)?.includes(line) || line.lineId !== body.lineId ||
          line.state !== "failed" || !["TIMEOUT","WORKER_LOST","RENDER_ERROR"].includes(line.reason)) fail(409,"CONFLICT");
        data.parent = line.attempt;
        Object.assign(line,{attempt:"a"+ ++serial,state:"queued",reason:"NONE"});
        const {reason,...child} = line;
        Object.assign(data,child);
      }
    }
    const result = {data};
    history.set(key,{text,result:read ? null : structuredClone(result)});
    return result;
  };
}

// Two synthetic test cards, generated offline for the explicit demo only.
export const sample = name => new Blob([Uint8Array.from(atob(name === "/original" ?
  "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" : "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"), c=>c.charCodeAt(0))],{type:"video/mp4"});

export function reviewFixture(storage, scope, attempt, role) {
  const key = JSON.stringify(["F5-demo",scope,attempt]);
  return async (path, options={}) => {
    const fail = (status,code)=>{ throw Object.assign(Error(code),{status,code}); };
    const s = JSON.parse(storage.getItem(key) || "null") ||
      {humanReview:"pending",deliveryId:null,history:{}};
    const {body,idempotencyKey} = options;
    const op = path.split("/").pop();
    const video = sample("/output");
    const outputHash = sha256Bytes(new Uint8Array(await video.arrayBuffer()));
    if (!role) fail(401,"LOGIN");
    const reviewer = role === "reviewer";
    if (op === "result") return {data:{attempt,outputHash,autoReview:"passed",
      humanReview:s.humanReview,deliveryId:s.deliveryId,
      previewUrl:reviewer && !s.revoked ? "/output" : null,
      canDownload:role === "delivery" && !!s.deliveryId && !s.revoked,
      issues:[s.revoked ? "REVOKED" : "DEMO_CHECKS_PASSED",s.reason ? "HUMAN_REJECTED" : ""].filter(Boolean)}};
    if (body.tenant !== scope.tenant || body.store !== scope.store ||
        role !== (op === "review" ? "reviewer" : "delivery")) fail(403,"DENIED");
    if (s.revoked && op !== "revoke") fail(403,"REVOKED");
    if (!idempotencyKey || "autoReview" in body) fail(422,"INVALID");
    const id = JSON.stringify([role,op,idempotencyKey]);
    const old = s.history[id];
    if (old && old.body !== JSON.stringify(body)) fail(409,"CONFLICT");
    if (old && op !== "download") return {data:old.data};
    let data;
    if (op === "review") {
      if (body.attempt !== attempt || body.outputHash !== outputHash || s.deliveryId)
        fail(409,"STALE_CONFIRMATION");
      if (typeof body.passed !== "boolean" || !body.reason?.trim()) fail(422,"INVALID");
      s.humanReview = body.passed ? "passed" : "rejected";
      s.reason = body.passed ? "" : body.reason;
      data = {state:"checking"};
    } else if (op === "deliver") {
      if (body.attempt !== attempt || s.humanReview !== "passed") fail(409,"CONFLICT");
      s.deliveryId = "demo-"+attempt;
      data = {ticket:s.deliveryId,outputHash,expiresMs:Date.now()+60000};
      s.expiry = data.expiresMs;
    } else if (op === "download") {
      if (!s.deliveryId || body.ticket !== s.deliveryId || Date.now() >= s.expiry) fail(403,"DENIED");
      data = options.headers?.Accept==="application/json" ?
        new Blob([JSON.stringify({deliveryId:s.deliveryId,attempt,outputHash})],{type:"application/json"}) : video;
    } else if (op === "revoke" && body.assetHash === "a".repeat(64) && s.deliveryId) {
      s.revoked = true;
      data = {revoked:true};
    } else fail(403,"DENIED");
    s.history[id] = {body:JSON.stringify(body),data:op === "download" ? null : data};
    storage.setItem(key,JSON.stringify(s));
    return {data};
  };
}
