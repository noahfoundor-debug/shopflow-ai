import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import test from "node:test";

import { createApiClient } from "../src/api.js";
import {
  ApiError,
  describeApiError,
  isValidCrop,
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
  toIndustry,
  validateImageFileMeta,
} from "../src/contract.js";
import { canonicalJson, computeParamsHash, sha256Bytes, sha256Text } from "../src/sha256.js";
import {
  buildParams,
  defaultBindingsForMatch,
  evaluateConfirmGate,
  evaluateTemplate,
  getSlotOptions,
  inferSlotCategory,
  photoMatchesSlot,
} from "../src/slots.js";

const openapi = JSON.parse(readFileSync(new URL("../../../contracts/openapi.json", import.meta.url), "utf8"));
const exampleOf = (name, code = "200") => {
  const op = openapi.paths[`/v1/${name}`].post;
  const holder = code === "request" ? op.requestBody : op.responses[code];
  const mime = name === "upload" && code === "request" ? "multipart/form-data" : "application/json";
  return holder.content[mime].example;
};

function nodeSha256(buffer) {
  return createHash("sha256").update(buffer).digest("hex");
}

const POT_SHA = "a".repeat(64);
const DISH_SHA = "b".repeat(64);
const STORE_SHA = "c".repeat(64);

function be02Photo(overrides = {}) {
  return {
    id: "ph_1",
    shop_id: "sh_1",
    sha256: POT_SHA,
    size: 1024,
    format: "png",
    width: 1080,
    height: 1440,
    slot: "pot",
    filename: "pot.png",
    content_type: "image/png",
    url: `/api/shops/sh_1/photos/${POT_SHA}/content`,
    metadata_url: `/api/shops/sh_1/photos/${POT_SHA}`,
    source: "local",
    grant_id: null,
    expires_ms: null,
    created_at: 1700000000000,
    has_video: false,
    video_status: "not_available",
    ...overrides,
  };
}

function be02Slot(slot, label, required, available, candidates = []) {
  return {
    slot,
    label,
    startMs: 0,
    endMs: 5000,
    required,
    available,
    missingReason: available ? "" : `缺少${label}素材（slot=${slot}）`,
    candidates,
    photo_urls: [],
    description: "",
  };
}

function be02Recommendation(overrides = {}) {
  return {
    template_id: "hotpot-classic",
    template_version: "hotpot-classic@1",
    version: 1,
    name: "沸腾锅底招牌",
    rank: 1,
    score: 75,
    duration_ms: 15000,
    aspect_ratio: "9:16",
    min_photos: 3,
    reasons: ["品类匹配：火锅（hotpot）"],
    covered_slots: ["pot"],
    missing_slots: ["dish", "storefront"],
    missing_hints: [{ kind: "slot", slot: "dish", message: "缺少招牌菜品槽位素材：请上传 slot=dish" }],
    has_video: false,
    video_status: "not_available",
    slots: [
      be02Slot("pot", "锅底", true, true, [POT_SHA]),
      be02Slot("dish", "招牌菜品", true, false),
      be02Slot("storefront", "店面门头", true, false),
    ],
    ...overrides,
  };
}

test("SHA-256 与 Node crypto 一致，canonicalJson / paramsHash 键序无关", () => {
  const png = Buffer.from(exampleOf("upload", "request").file, "base64");
  assert.equal(sha256Bytes(png), "431ced6916a2a21a156e38701afe55bbd7f88969fbbfc56d7fe099d47f265460");
  assert.equal(sha256Bytes(png), nodeSha256(png));
  for (const size of [0, 1, 55, 56, 64, 65, 128, 65536]) {
    const buf = Buffer.alloc(size, 0x62);
    assert.equal(sha256Bytes(buf), nodeSha256(buf), `length=${size}`);
  }
  assert.equal(sha256Text("abc"), nodeSha256(Buffer.from("abc")));
  const a = { b: 2, a: { y: [1, { k: "v", j: true }], x: "中文" } };
  const b = { a: { x: "中文", y: [1, { j: true, k: "v" }] }, b: 2 };
  assert.equal(canonicalJson(a), canonicalJson(b));
  assert.equal(computeParamsHash(a), computeParamsHash(b));
});

test("安全：parseShop 剥离 shop_token，不进入状态或序列化结果", () => {
  const shop = parseShop({
    id: "sh_1",
    name: "测试火锅",
    category: "hotpot",
    tenant: "local",
    owner: "employee",
    created_at: 1,
    photo_count: 0,
    has_video: false,
    video_status: "not_available",
    shop_token: "sht_SUPER_SECRET_TOKEN",
    token_header: "X-Shop-Token",
    auth_note: "sht_SUPER_SECRET_TOKEN",
  });
  assert.equal(shop.id, "sh_1");
  assert.equal(shop.tenant, "local");
  assert.ok(!("shop_token" in shop));
  assert.ok(!("token_header" in shop));
  assert.ok(!("auth_note" in shop));
  assert.ok(!JSON.stringify(shop).includes("sht_SUPER_SECRET_TOKEN"));
});

test("BE02 照片列表、本地推荐、预览解析：original 为照片地址时绝不视为视频", () => {
  const single = parsePhoto(be02Photo());
  assert.equal(single.slot, "pot");
  assert.equal(single.assetHash, POT_SHA);
  assert.equal(single.name, "pot.png");

  const list = parsePhotoListResponse({ trace: "tr", shop_id: "sh_1", count: 1, photos: [be02Photo()], has_video: false });
  assert.equal(list.count, 1);
  assert.equal(list.hasVideo, false);

  const rec = parseLocalRecommendResponse({
    trace: "tr",
    shop_id: "sh_1",
    category: "hotpot",
    has_video: false,
    video_status: "not_available",
    video_note: "本服务未接入视频处理能力",
    photo_count: 1,
    photos: [be02Photo()],
    missing_hints: [{ kind: "slot", slot: "dish", message: "缺少招牌菜品槽位素材" }],
    original_preview: {
      has_video: false,
      video_status: "not_available",
      video: null,
      original: `/api/shops/sh_1/photos/${POT_SHA}/content`,
      photos: [be02Photo()],
    },
    recommendations: [be02Recommendation()],
  });
  assert.equal(rec.matches.length, 1);
  assert.equal(rec.matches[0].title, "沸腾锅底招牌");
  assert.equal(rec.matches[0].hasVideo, false);
  assert.equal(rec.matches[0].videoUrl, "");
  assert.equal(rec.originalPreview.hasVideo, false);
  assert.equal(rec.originalPreview.photos.length, 1);
  assert.equal(rec.missingHints[0].slot, "dish");

  const preview = parseLocalPreviewResponse({
    trace: "tr",
    shop_id: "sh_1",
    has_video: false,
    video_status: "not_available",
    video: null,
    confirmable: false,
    original_preview: { has_video: false, photos: [be02Photo()] },
  });
  assert.equal(preview.hasVideo, false);
  assert.equal(preview.confirmable, false);

  const v1PhotoOriginal = parseRecommendResponse({
    trace: "tr",
    has_video: false,
    video_status: "not_available",
    matches: [{
      ...exampleOf("recommend").matches[0],
      original: `/api/shops/sh_1/photos/${POT_SHA}/content`,
      has_video: false,
      video_status: "not_available",
      template_id: "hotpot-classic",
      template_name: "沸腾锅底招牌",
    }],
  });
  assert.equal(v1PhotoOriginal.matches[0].hasVideo, false);
  assert.equal(v1PhotoOriginal.matches[0].videoUrl, "");
});

test("一期契约示例解析、WebP 预检与裁剪边界", () => {
  assert.equal(toIndustry("hotpot"), "火锅");
  assert.equal(parseUploadResponse(exampleOf("upload")).assetHash.length, 64);
  assert.equal(parseRecommendResponse(exampleOf("recommend")).matches[0].slots[0].slot, "dish");
  assert.equal(parsePreviewResponse(exampleOf("preview")).revision, 1);
  assert.equal(parsePlaybackResponse(exampleOf("playback")).playbackEvent, "evt");
  assert.equal(parseConfirmResponse(exampleOf("confirm")).confirmation, "c");
  assert.equal(isValidCrop("0.1,0.2,0.5,0.5"), true);
  assert.equal(isValidCrop("0.6,0.6,0.5,0.5"), false);
  assert.equal(isValidCrop("0,0,0,1"), false);
  assert.equal(validateImageFileMeta({ type: "image/webp", size: 1024, width: 1080, height: 1920 }).ok, true);
  assert.equal(validateImageFileMeta({ type: "image/gif", size: 1024 }).ok, false);
  assert.equal(validateImageFileMeta({ type: "image/png", size: 20 * 1024 * 1024 + 1 }).ok, false);
  assert.equal(validateImageFileMeta({ type: "image/png", size: 1024, width: 8000, height: 6000 }).ok, false);
});

test("服务端缺项为准：上传候选后缺项消失，可选槽位不阻塞，has_video=false 禁止确认", () => {
  assert.equal(inferSlotCategory({ slot: "pot" }), "pot");
  assert.equal(inferSlotCategory({ slot: "menu" }), "menu");
  assert.equal(inferSlotCategory({ slot: "signboard" }), "storefront");

  const potPhoto = parsePhoto(be02Photo());
  const dishPhoto = parsePhoto(be02Photo({ id: "ph_2", sha256: DISH_SHA, slot: "dish", filename: "dish.png" }));
  const storePhoto = parsePhoto(be02Photo({ id: "ph_3", sha256: STORE_SHA, slot: "storefront", filename: "store.png" }));
  const rec = be02Recommendation();

  const missingEval = evaluateTemplate(rec, defaultBindingsForMatch(rec, [potPhoto]), [potPhoto]);
  assert.equal(missingEval.slotsReady, false);
  assert.deepEqual(missingEval.requiredMissing.map((m) => m.slot), ["dish", "storefront"]);
  assert.ok(missingEval.requiredMissing[0].reason.includes("缺少招牌菜品素材"));

  const fullRec = be02Recommendation({
    score: 100,
    missing_slots: [],
    slots: [
      be02Slot("pot", "锅底", true, true, [POT_SHA]),
      be02Slot("dish", "招牌菜品", true, true, [DISH_SHA]),
      be02Slot("storefront", "店面门头", true, true, [STORE_SHA]),
      be02Slot("person", "人物出镜", false, false),
    ],
  });
  const photos = [potPhoto, dishPhoto, storePhoto];
  const bindings = defaultBindingsForMatch(fullRec, photos);
  const fullEval = evaluateTemplate(fullRec, bindings, photos);
  assert.equal(fullEval.slotsReady, true);
  assert.equal(fullEval.optionalMissing.length, 1);
  assert.equal(photoMatchesSlot(dishPhoto, fullRec.slots[1]), true);
  assert.equal(photoMatchesSlot(dishPhoto, fullRec.slots[2]), false);
  assert.equal(getSlotOptions(fullRec.slots[2], photos).length, 1);

  const noVideoGate = evaluateConfirmGate({
    shopReady: true,
    template: fullRec,
    bindings,
    photos,
    preview: parseLocalPreviewResponse({ has_video: false, confirmable: false }),
  });
  assert.equal(noVideoGate.allowed, false);
  assert.ok(noVideoGate.reasons.some((r) => r.includes("暂无视频（has_video=false）")));
  assert.ok(!noVideoGate.reasons.some((r) => r.includes("完整播放")));

  const videoMatch = { ...fullRec, hasVideo: true, videoUrl: "/media/ad1.mp4" };
  const preview = { source: "v1", item: "i", revision: 2, sessionId: "s", confirmable: true, missingSlots: [], hasVideo: true };
  const playback = { playbackEvent: "evt", revision: 2, expiresMs: Date.now() + 60000 };
  const base = { shopReady: true, template: videoMatch, bindings, photos, preview, playback };
  assert.equal(evaluateConfirmGate(base).allowed, true);
  assert.equal(evaluateConfirmGate({ ...base, previewDirty: true }).allowed, false);
  assert.equal(evaluateConfirmGate({ ...base, playback: { ...playback, revision: 1 } }).allowed, false);
  assert.equal(evaluateConfirmGate({ ...base, preview: { ...preview, confirmable: false } }).allowed, false);
});

test("API 客户端：默认真实同源携带 X-Dev-User/X-Dev-Tenant，分类上传字段与错误映射正确", async () => {
  const calls = [];
  const stubFetch = async (url, init) => {
    calls.push({ url, init });
    if (url === "/api/shops" && init.method === "POST") {
      return new Response(JSON.stringify({ id: "sh_1", name: "测试火锅", category: "hotpot", tenant: "local", owner: "employee", has_video: false, shop_token: "sht_secret" }), { status: 201, headers: { "content-type": "application/json" } });
    }
    if (url === "/api/shops/sh_1/photos" && init.method === "POST") {
      return new Response(JSON.stringify(be02Photo()), { status: 201, headers: { "content-type": "application/json" } });
    }
    if (url === "/api/shops/sh_1/photos" && init.method === "GET") {
      return new Response(JSON.stringify({ trace: "tr", shop_id: "sh_1", count: 1, photos: [be02Photo()], has_video: false }), { status: 200, headers: { "content-type": "application/json" } });
    }
    if (url === "/api/shops/sh_1/recommend") {
      return new Response(JSON.stringify({ trace: "tr", shop_id: "sh_1", has_video: false, recommendations: [be02Recommendation()], missing_hints: [] }), { status: 200, headers: { "content-type": "application/json" } });
    }
    if (url === "/api/shops/sh_1/photos/ph_1/content" || url.includes("/content")) {
      return new Response(new Uint8Array([1, 2, 3]), { status: 200, headers: { "content-type": "image/png" } });
    }
    if (url === "/v1/preview") {
      return new Response(JSON.stringify({ trace: "tr", code: "NOT_IMPLEMENTED", retryable: false }), { status: 501, headers: { "content-type": "application/json" } });
    }
    if (url === "/api/shops/sh_1/bad") {
      return new Response(JSON.stringify({ trace: "tr", code: "UNSUPPORTED_MEDIA", message: "PNG chunk CRC mismatch", retryable: false }), { status: 415, headers: { "content-type": "application/json" } });
    }
    return new Response(JSON.stringify({ trace: "tr", code: "NOT_FOUND", message: "shop not found", retryable: false }), { status: 404, headers: { "content-type": "application/json" } });
  };

  const client = createApiClient(() => ({ devUser: "employee", tenant: "local", token: "", mock: false }), stubFetch);
  const created = await client.createShop({ name: "测试火锅" });
  assert.equal(created.status, 201);
  assert.ok(!("shop_token" in created.data));
  assert.equal(calls[0].init.headers.get("X-Dev-User"), "employee");
  assert.equal(calls[0].init.headers.get("X-Dev-Tenant"), "local");

  const png = Buffer.from(exampleOf("upload", "request").file, "base64");
  const file = new File([png], "pot.png", { type: "image/png" });
  await client.uploadShopPhoto({
    shopId: "sh_1",
    slot: "pot",
    sha256: nodeSha256(png),
    size: png.length,
    file,
    idempotencyKey: "up-pot-1",
  });
  const uploadCall = calls.find((c) => c.url === "/api/shops/sh_1/photos" && c.init.method === "POST");
  assert.ok(uploadCall.init.body instanceof FormData);
  assert.deepEqual([...uploadCall.init.body.keys()].sort(), ["file", "sha256", "size", "slot"]);
  assert.equal(uploadCall.init.body.get("slot"), "pot");
  assert.equal(uploadCall.init.headers.get("Idempotency-Key"), "up-pot-1");
  assert.equal(uploadCall.init.headers.get("Content-Type"), null);

  const listing = await client.listShopPhotos("sh_1");
  assert.equal(listing.data.photos.length, 1);
  const rec = await client.getShopRecommendations("sh_1");
  assert.equal(rec.data.matches[0].templateId, "hotpot-classic");
  const blob = await client.fetchMediaBlob(listing.data.photos[0].url);
  assert.equal(blob.size, 3);

  await assert.rejects(client.preview({ tenant: "local", store: "sh_1" }), (err) => {
    const info = describeApiError(err);
    return err.status === 501 && info.title === "服务未开放";
  });
  await assert.rejects(client.getShop("sh_1"), (err) => describeApiError(err).message.includes("shop not found"));
});

test("显式模拟模式仅在 mock=true 时启用，默认不触发模拟", async () => {
  let networkCalled = false;
  const mockClient = createApiClient(() => ({ devUser: "employee", tenant: "local", mock: true }), undefined);
  const shop = await mockClient.createShop({ name: "模拟火锅" });
  assert.equal(shop.data.tenant, "local");
  const png = new Uint8Array([137, 80, 78, 71]);
  await mockClient.uploadShopPhoto({
    shopId: shop.data.id,
    slot: "pot",
    file: new File([png], "pot.png", { type: "image/png" }),
    idempotencyKey: "mock-up-1",
  });
  const rec = await mockClient.getShopRecommendations(shop.data.id);
  assert.equal(rec.data.matches.length, 2);
  assert.equal(rec.data.matches[0].missingSlots.includes("pot"), false);

  const realClient = createApiClient(() => ({ devUser: "employee", tenant: "local", mock: false }), async () => {
    networkCalled = true;
    throw new TypeError("offline");
  });
  await assert.rejects(realClient.getHealth(), (err) => err instanceof ApiError && err.kind === "network");
  assert.equal(networkCalled, true);
});
