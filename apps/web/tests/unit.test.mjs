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
import {
  checkVideoPlayable,
  evaluatePlayedCoverage,
  isPlaybackExpired,
  mergePlayedRanges,
  serializePlayedRangesHeader,
  timeRangesToMs,
  videoIdentity,
} from "../src/playback.js";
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

  const videoMatch = {
    ...fullRec,
    hasVideo: true,
    videoUrl: "/media/ad1.mp4",
    originalId: "ad1",
    originalVersion: 1,
    sourceHash: "src-hash",
    declaredDurationMs: 15000,
  };
  const preview = { source: "v1", item: "i", revision: 2, sessionId: "s", confirmable: true, missingSlots: [], hasVideo: true };
  const playback = { playbackEvent: "evt", revision: 2, expiresMs: Date.now() + 60000 };
  const base = { shopReady: true, template: videoMatch, bindings, photos, preview, playback };
  assert.equal(evaluateConfirmGate(base).allowed, true);
  assert.equal(evaluateConfirmGate({ ...base, previewDirty: true }).allowed, false);
  assert.equal(evaluateConfirmGate({ ...base, playback: { ...playback, revision: 1 } }).allowed, false);
  assert.equal(evaluateConfirmGate({ ...base, preview: { ...preview, confirmable: false } }).allowed, false);
});

test("X-Played-Ranges 纯逻辑：TimeRanges 合并、首尾+中间覆盖、帧误差容忍与跳播大空洞拦截", () => {
  assert.deepEqual(
    mergePlayedRanges([[5000, 8000], [0, 3000], [2500, 5000], [-10, 0], [100, 100], ["bad", 9]]),
    [[0, 8000]],
  );

  const fakeTimeRanges = {
    length: 3,
    start: (i) => [0, 0.8, 1.25][i],
    end: (i) => [1.0, 1.25, 5.0][i],
  };
  const fromMedia = timeRangesToMs(fakeTimeRanges, 5000);
  assert.deepEqual(fromMedia, [[0, 5000]]);
  assert.equal(serializePlayedRangesHeader(fromMedia), "[[0,5000]]");
  assert.equal(evaluatePlayedCoverage(timeRangesToMs({ length: 2, start: (i) => [0, 1.1][i], end: (i) => [1.0, 5.0][i] }, 5000), 5000).covered, true);

  const full = evaluatePlayedCoverage([[0, 15000]], 15000);
  assert.equal(full.covered, true);
  assert.equal(full.ratio, 1);

  assert.equal(evaluatePlayedCoverage([[300, 15000]], 15000).covered, false, "片头空洞拦截");
  assert.equal(evaluatePlayedCoverage([[0, 14700]], 15000).covered, false, "片尾空洞拦截");
  assert.equal(evaluatePlayedCoverage([], 15000).covered, false);
  assert.equal(evaluatePlayedCoverage([[0, 15000]], 0).covered, false, "无 duration_ms 拦截");

  const frameGaps = evaluatePlayedCoverage([[0, 5000], [5120, 10000], [10200, 15000]], 15000);
  assert.equal(frameGaps.covered, false, "累计缺口超过容差");
  assert.deepEqual(frameGaps.mergedRanges, [[0, 5000], [5120, 10000], [10200, 15000]]);

  assert.equal(evaluatePlayedCoverage([[0, 15600]], 15000).covered, false);
  assert.equal(evaluatePlayedCoverage([[0, 1000],[1200,5000]],5000).covered,false);
  const seekHole = evaluatePlayedCoverage([[0, 4000], [9000, 15000]], 15000);
  assert.equal(seekHole.covered, false, "拖拽跳过的大段空洞必须拦截");
  assert.deepEqual(seekHole.gaps, [[4000, 9000]]);
  assert.ok(seekHole.reason.includes("跳播空洞"));
});

test("视频有效性与边界：缺 originalId/sourceHash/duration_ms 禁确认，版本切换与凭证过期失效", () => {
  const valid = {
    originalId: "ad1",
    originalVersion: 1,
    sourceHash: "src-1",
    templateId: "hotpot-classic",
    templateVersion: "hotpot-classic@1",
    declaredDurationMs: 15000,
    durationMs: 15000,
    hasVideo: true,
    videoUrl: "/media/ad1.mp4",
  };
  assert.equal(checkVideoPlayable(valid).ok, true);
  assert.equal(checkVideoPlayable({ ...valid, hasVideo: false }).ok, false);
  assert.equal(checkVideoPlayable({ ...valid, sourceHash: "" }).ok, false);
  assert.equal(checkVideoPlayable({ ...valid, originalId: "" }).ok, false);
  assert.equal(checkVideoPlayable({ ...valid, declaredDurationMs: 0 }).ok, false);

  const parsedInvalid = parseLocalRecommendResponse({
    trace: "tr",
    has_video: true,
    recommendations: [be02Recommendation({
      has_video: true,
      video: "/media/ad1.mp4",
      originalId: "ad1",
      sourceHash: "",
      duration_ms: 15000,
    })],
  });
  assert.equal(parsedInvalid.matches[0].hasVideo, false);
  assert.ok(parsedInvalid.matches[0].videoInvalidReason.includes("sourceHash"));

  const parsedPhotoAsVideo = parseLocalRecommendResponse({
    trace: "tr",
    has_video: true,
    recommendations: [be02Recommendation({
      has_video: true,
      video: `/api/shops/sh_1/photos/${POT_SHA}/content`,
      originalId: "ad1",
      sourceHash: "src-1",
      duration_ms: 15000,
    })],
  });
  assert.equal(parsedPhotoAsVideo.matches[0].hasVideo, false, "照片 content URL 不得作为视频");

  const id1 = videoIdentity(valid);
  assert.notEqual(id1, videoIdentity({ ...valid, originalVersion: 2 }));
  assert.notEqual(id1, videoIdentity({ ...valid, templateVersion: "hotpot-classic@2" }));
  assert.notEqual(id1, videoIdentity({ ...valid, sourceHash: "src-2" }));

  assert.equal(isPlaybackExpired({ expiresMs: Date.now() - 1 }), true);
  const bindings = defaultBindingsForMatch(be02Recommendation({
    missing_slots: [],
    slots: [
      be02Slot("pot", "锅底", true, true, [POT_SHA]),
      be02Slot("dish", "招牌菜品", true, true, [DISH_SHA]),
      be02Slot("storefront", "店面门头", true, true, [STORE_SHA]),
    ],
  }), [parsePhoto(be02Photo()), parsePhoto(be02Photo({ sha256: DISH_SHA, slot: "dish" })), parsePhoto(be02Photo({ sha256: STORE_SHA, slot: "storefront" }))]);
  const gate = evaluateConfirmGate({
    shopReady: true,
    template: valid,
    bindings,
    photos: [],
    preview: { source: "v1", revision: 1, confirmable: true, missingSlots: [], hasVideo: true },
    playback: { playbackEvent: "evt", revision: 1, expiresMs: Date.now() - 1000 },
  });
  assert.equal(gate.allowed, false);
  assert.ok(gate.reasons.some((r) => r.includes("播放凭证已过期")));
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

  await assert.rejects(
    client.recommend({ tenant: "other", store: "sh_1", photos: [POT_SHA], industry: "火锅", idempotencyKey: "bad-tenant" }),
    (err) => err.code === "TENANT_MISMATCH",
  );

  const pbClient = createApiClient(() => ({ devUser: "employee", tenant: "local", mock: false }), async (url, init) => {
    calls.push({ url, init });
    return new Response(JSON.stringify({ trace: "tr", playbackEvent: "evt-1", expiresMs: 2000000000000 }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  });
  await pbClient.playback(
    {
      tenant: "local",
      store: "sh_1",
      item: "i",
      revision: 1,
      originalId: "ad1",
      originalVersion: 1,
      sourceHash: "src",
      templateVersion: "hotpot-classic@1",
      sessionId: "play1",
    },
    { playedRanges: [[0, 5000], [5200, 15000]] },
  );
  const pbCall = calls.at(-1);
  assert.equal(pbCall.url, "/v1/playback");
  assert.equal(pbCall.init.headers.get("X-Played-Ranges"), "[[0,5000],[5200,15000]]");
  assert.deepEqual(JSON.parse(pbCall.init.body), {
    tenant: "local",
    store: "sh_1",
    item: "i",
    revision: 1,
    originalId: "ad1",
    originalVersion: 1,
    sourceHash: "src",
    templateVersion: "hotpot-classic@1",
    sessionId: "play1",
  });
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

import {eligible, controls, batchClient} from "../src/api.js";
test("同店逐条有效确认并去重",()=>{
  const row = {item:"i",revision:1,store:"s",confirmation:"c",valid:true};
  const result = eligible([row,row,{...row,store:"x"},{...row,valid:false},{...row,confirmation:null}],"s");
  assert.deepEqual(result.items,[{item:"i",revision:1,confirmation:"c"}]);
  assert.equal(result.errors.length,4);
});
test("状态、取消、重试与交付门槛",()=>{
  for (const state of ["queued","running","checking","delivered","cancelled","blocked","failed"]) {
    const c = controls({state,reason:"TIMEOUT"});
    assert.equal(c.cancel,state==="queued");
    assert.equal(c.retry,state==="failed");
    assert.equal(c.video,"");
    assert.notEqual(c.label,"成功");
  }
  for (const reason of ["STALE","REVOKED","PHOTO","UNKNOWN"])
    assert.equal(controls({state:"failed",reason}).retry,false);
  assert.equal(controls({state:"failed",reason:"TIMEOUT"},true).retry,false);
  assert.equal(controls({state:"delivered",reason:"NONE",videoUrl:"/media/a.mp4"}).label,"成功");
  assert.equal(controls({state:"delivered",reason:"NONE",videoUrl:"//bad/a.mp4"}).video,"");
});
test("阻止连点、稳定重放和 409",async()=>{
  const keys=[];
  const call=batchClient(async(path,opts)=>{
    keys.push(opts.idempotencyKey);
    if(keys.length===3) throw {status:409};
    return {data:{batch:"b",lines:[{lineId:"l",attempt:"a",item:"i",state:"queued"}]}};
  });
  const submit=()=>call("batch",{tenant:"t",store:"s"},{items:[{item:"i"}]});
  const first=submit();
  assert.equal(await submit(),undefined);
  assert.deepEqual(await first,await submit());
  assert.equal(keys[0],keys[1]);
  await assert.rejects(submit(),/409/);
});

import {batchFixture} from "../src/mock.js";
test("INT04 白名单、撤权和旧版拦截",()=>{
  for (const reason of ["TIMEOUT","WORKER_LOST","RENDER_ERROR"])
    assert.equal(controls({state:"failed",reason}).retry,true);
  for (const reason of ["BUSY","SYSTEM","NONE","CANCELLED","REVOKED","STALE_CONFIRMATION"]) {
    assert.equal(controls({state:"failed",reason}).retry,false);
    if (reason !== "NONE") assert.equal(controls({state:"delivered",reason,videoUrl:"/a.mp4"}).video,"");
  }
});
test("显式夹具：先鉴权、写重放、实时状态、唯一子尝试和排队取消",async()=>{
  const scope={tenant:"t",store:"s"};
  const access={...scope,user:"u",owner:"u",granted:false};
  const request=batchFixture(access);
  const call=batchClient(request);
  const submit=()=>call("batch",scope,{items:[{item:"i",revision:1,confirmation:"c"}]});
  await assert.rejects(submit(),/授权/);
  access.granted=true;
  const original=await submit();
  access.user="";
  await assert.rejects(submit(),/登录/);
  access.user="x";
  await assert.rejects(submit(),/权限/);
  access.user="u";
  access.stale=true;
  await assert.rejects(submit(),/重新确认/);
  access.stale=false;
  assert.deepEqual(await submit(),original);
  const {batch}=original;
  const status=async()=>(await call("status",scope,{batch})).lines[0];
  const {attempt,lineId,reason}=await status();
  assert.equal(reason,"TIMEOUT");
  await assert.rejects(call("cancel",scope,{attempt}),/409/);
  const fields={batch,lineId,attempt};
  const child=await call("retry",scope,fields);
  assert.equal(child.parent,attempt);
  assert.deepEqual(await call("retry",scope,fields),child);
  await assert.rejects(request("/v1/retry",{body:{...scope,...fields},idempotencyKey:"other"}),{status:409});
  assert.equal((await status()).attempt,child.attempt);
  await call("cancel",scope,{attempt:child.attempt});
  assert.equal((await status()).reason,"CANCELLED");
  access.granted=false;
  assert.equal((await status()).reason,"REVOKED");
  await assert.rejects(submit(),/授权/);
  const read=batch=>request("/v1/status",{body:{...scope,batch},idempotencyKey:"fixed"});
  await read(batch);
  await assert.rejects(read("different"),{status:409});
});

import {parseResult,decision,deliveryGate} from "../src/api.js";
import {reviewFixture} from "../src/mock.js";

test("F5 空结果与同源预览",()=>{
  const empty = {attempt:"a",outputHash:null,autoReview:"pending",humanReview:"pending",
    issues:[],deliveryId:null,previewUrl:null,canDownload:false};
  assert.equal(parseResult(empty,"a"),empty);
  assert.throws(()=>parseResult(empty,"b"));
  for (const previewUrl of ["//evil","https://evil","/\\evil"])
    assert.throws(()=>parseResult({...empty,previewUrl},"a"));
  assert.equal(deliveryGate(empty).download,false);
});

test("F5 鉴权、双审、刷新、四次写入重放与撤销",async ()=>{
  const db = new Map(), scope = {tenant:"t",store:"s"};
  const fixture = role=>reviewFixture({getItem:k=>db.get(k),setItem:(k,v)=>db.set(k,v)},scope,"a",role);
  const read = async role=>(await fixture(role)("/result")).data;
  const send = (role,op,fields,key=op)=>fixture(role)("/v1/"+op,
    {body:{...scope,...fields},idempotencyKey:key});
  const r = await read("reviewer");
  assert.equal((await read("staff")).previewUrl,null);
  assert.throws(()=>decision(r,false,"  "));
  const vote = decision(r,true,"");
  await assert.rejects(send("","review",vote),{code:"LOGIN"});
  await assert.rejects(send("staff","review",{...vote,autoReview:"passed"}),{code:"DENIED"});
  await assert.rejects(send("reviewer","review",{...vote,autoReview:"passed"}),{status:422});
  for (const field of ["attempt","outputHash"])
    await assert.rejects(send("reviewer","review",{...vote,[field]:"wrong"}),{code:"STALE_CONFIRMATION"});
  await assert.rejects(send("delivery","deliver",{attempt:"a"}),{code:"CONFLICT"});
  async function replay(op,fields) {
    const role = op==="review" ? "reviewer" : "delivery";
    const call = body=>send(role,op,body);
    const result = await call(fields);
    assert.deepEqual(await call(fields),result);
    await assert.rejects(call({...fields,extra:1}),{code:"CONFLICT"});
    return result.data;
  }
  await replay("review",vote);
  assert.equal((await read("reviewer")).humanReview,"passed");
  const {ticket} = await replay("deliver",{attempt:"a"});
  const ready = await read("delivery");
  assert.equal(deliveryGate(ready).download,true);
  assert.equal(deliveryGate({...ready,autoReview:"rejected"}).download,false);
  await replay("download",{ticket});
  await replay("revoke",{assetHash:"a".repeat(64)});
  await assert.rejects(send("delivery","download",{ticket}),{code:"REVOKED"});
  assert.equal(deliveryGate(await read("delivery")).download,false);
});

import {batchExclusion,verifyArtifact} from "../src/api.js";

test("F5 仅无人物双模板按指定画幅与时长入批",()=>{
  const classic = {templateVersion:"hotpot-classic@1",durationMs:15000,aspectRatio:"9:16"};
  const signature = {...classic,templateVersion:"hotpot-signature@1",durationMs:20000};
  assert.equal(batchExclusion(classic),"");
  assert.equal(batchExclusion(signature),"");
  assert.ok(batchExclusion(signature,[{slot:"person"}]));
  for (const change of [{aspectRatio:"16:9"},{durationMs:20000},{templateVersion:"hotpot-person@1"},
      {templateVersion:"hotpot-promo@1"},{templateVersion:"hotpot-classic@2"}])
    assert.ok(batchExclusion({...classic,...change}));
});

test("F5 两种取件分别核对 MIME、清单身份与文件摘要",async ()=>{
  const video = new Blob(["sample"],{type:"video/mp4"});
  const m = {attempt:"a",deliveryId:"d",outputHash:createHash("sha256").update("sample").digest("hex")};
  const json = new Blob([JSON.stringify(m)],{type:"application/json"});
  assert.equal(await verifyArtifact(video,"mp4",m),video);
  assert.equal(await verifyArtifact(json,"json",m),json);
  await assert.rejects(verifyArtifact(video,"json",m));
  await assert.rejects(verifyArtifact(json,"mp4",m));
  await assert.rejects(verifyArtifact(video,"mp4",{...m,outputHash:"0".repeat(64)}));
  await assert.rejects(verifyArtifact(json,"json",{...m,attempt:"other"}));
  const r = {...m,autoReview:"passed",humanReview:"passed",canDownload:true,previewUrl:null,issues:[]};
  for (const change of [{extra:1},{issues:[{}]},{deliveryId:null},{humanReview:"pending"}])
    assert.throws(()=>parseResult({...r,...change},"a"));
});

import { matchesConfirmation, matchesSnapshot, recoverRevision } from "../src/slots.js";

const classic = {originalId:"hotpot-classic",originalVersion:1,sourceHash:"a".repeat(64),
  templateVersion:"hotpot-classic@1",key:"classic",hasVideo:true,durationMs:15000,
  aspectRatio:"9:16",videoUrl:"/original",slots:[{slot:"pot",available:true,required:true,
    candidates:["b".repeat(64)]}]};
const vector = ["pot","dish","storefront"].map((slot,i)=>({slot,assetHash:"bcd"[i].repeat(64),
  crop:i ? "0,0,1,1" : "0.100000,0.200000,0.500000,0.400000"}));

test("公开三槽向量不变，缺省和空白裁剪统一为全幅",()=>{
  assert.equal(computeParamsHash(buildParams(classic,vector)),
    "5eb0f830965d5940c5c72a95dc5ebc13e6f517c727e3f2e37273915547a307b9");
  for (const crop of [undefined,null,"","  "," 0,0,1,1 "]) {
    const params = buildParams(classic,[{...vector[0],crop}]);
    assert.equal(params.bindings[0].crop,"0,0,1,1");
    assert.equal(computeParamsHash({...params,bindings:[{...vector[0],crop}]}),
      sha256Text(canonicalJson(params)));
  }
});

// Run the page handlers with isolated storage and controlled network promises.
// No test exports or diagnostic switches are shipped in the browser module.
let instance = 0;
async function studio() {
  const url = new URL("../src/app.js",import.meta.url);
  const page = readFileSync(url,"utf8").split("\ninit();")[0]
    .replaceAll('from "./','from "' + new URL(".",url).href);
  const harness = `
    const storage = ()=>{const m=new Map();return {getItem:k=>m.get(k),setItem:(k,v)=>m.set(k,v)}};
    const window = {location:{search:""},addEventListener(){},localStorage:storage(),sessionStorage:storage()};
    const nodes = {};
    const element = ()=>({after(){},replaceChildren(){},append(){},dataset:{},ended:true});
    const document = {getElementById:id=>nodes[id]??=element(),createElement:element};
    const localStorage=window.localStorage,sessionStorage=window.sessionStorage;
  ` + page + `
    renderStudio=renderAll=renderRecommendations=setupVideo=announce=()=>{};
    syncPlayedRanges=()=>{};
    showAlert=(_,err)=>{if(err) throw err};
    export {state,api,store,shopKey,loadPreview,updateCrop,bindSlot,requestPlayback,
      handleConfirm,restoreSelectedTemplate,invalidateStudio,updateCenter,nodes};
  `;
  const ui = await import("data:text/javascript;base64,"+Buffer.from(harness).toString("base64")+"#"+ ++instance);
  Object.assign(ui.state,{shop:{tenant:"t",id:"A"},selectedKey:"classic",itemByKey:{classic:"i"},
    recommendation:{matches:[{...classic}]},bindings:[{...vector[0]}]});
  ui.api.preview=async body=>previewReply(body.expectedRevision+1);
  ui.api.playback=async()=>({data:{playbackEvent:"event"}});
  ui.api.confirm=async()=>({data:{confirmation:"new"}});
  return ui;
}
function previewReply(revision) {
  return {data:{item:"i",revision,source:"v1",hasVideo:true,sessionId:"s"+revision,confirmable:true,
    videoUrl:"/original",missingSlots:[]}};
}
async function play(ui) {
  ui.state.playedRanges=[[0,15000]];
  await ui.requestPlayback();
  assert.equal(ui.state.playback?.playbackEvent,"event");
}

test("防抖期间改裁剪立即丢弃旧预览，乱序回包不能覆盖新版",async()=>{
  const ui=await studio();
  const old=Promise.withResolvers();
  ui.api.preview=()=>old.promise;
  const first=ui.loadPreview();
  ui.updateCrop("pot","  ");
  old.resolve(previewReply(1));
  await first;
  assert.equal(ui.state.previewDirty,true);
  assert.equal(ui.state.preview,null);
  const second=Promise.withResolvers();
  ui.api.preview=()=>second.promise;
  const pending=ui.loadPreview();
  let sent;
  ui.api.preview=async body=>{sent=body;return previewReply(3)};
  await ui.loadPreview();
  second.resolve(previewReply(2));
  await pending;
  assert.equal(ui.state.preview.revision,3);
  assert.equal(sent.bindings[0].crop,"0,0,1,1");
  assert.equal(sent.paramsHash,computeParamsHash(buildParams(classic,sent.bindings)));
});

test("换图和身份切换丢弃迟到播放、确认及旧草稿",async()=>{
  const ui=await studio();
  await ui.loadPreview();
  const old=Promise.withResolvers();
  ui.api.playback=()=>old.promise;
  ui.state.playedRanges=[[0,15000]];
  const pending=ui.requestPlayback();
  ui.bindSlot("pot","e".repeat(64));
  old.resolve({data:{playbackEvent:"old"}});
  await pending;
  assert.equal(ui.state.playback,null);
  assert.equal(ui.store.getDraft(ui.shopKey()).previewByKey.classic,null);
  ui.invalidateStudio();
  const other=await studio();
  await other.loadPreview();
  await play(other);
  const late=Promise.withResolvers();
  other.api.confirm=()=>late.promise;
  const before=other.shopKey(), confirming=other.handleConfirm();
  other.state.settings.token="another";
  late.resolve({data:{confirmation:"old"}});
  await confirming;
  assert.equal(other.state.confirmation,null);
  assert.notEqual(before,other.shopKey());
  assert.deepEqual(other.store.getDraft(other.shopKey()),{});
  assert.equal(other.store.getDraft(before).confirmationByKey.classic,null);
});

test("丢失预览后按最新版本恢复、播放确认、刷新复用，改图不可入批",async()=>{
  const ui=await studio();
  const revisions=[];
  ui.api.preview=async body=>{
    revisions.push(body.expectedRevision);
    if (!body.expectedRevision) throw Object.assign(Error("conflict"),{status:409});
    return previewReply(5);
  };
  ui.api.batchRequest=async()=>({data:{item:"i",current_revision:4,revision:2,valid:false}});
  await ui.loadPreview();
  assert.deepEqual(revisions,[0,4]);
  await play(ui);
  await ui.handleConfirm();
  assert.equal(ui.state.confirmation?.confirmation,"new");
  ui.restoreSelectedTemplate("classic",{forcePreview:true});
  assert.equal(ui.state.confirmation?.revision,5);
  ui.updateCenter();
  assert.equal(ui.nodes.submitBatch.disabled,false);
  const saved=ui.store.getDraft(ui.shopKey()).previewByKey.classic;
  for (const change of [{sourceHash:"changed"},{originalVersion:2},{templateVersion:"other"}])
    assert.equal(matchesSnapshot(saved,{...classic,...change},ui.state.bindings,"i",5),false);
  ui.bindSlot("pot","f".repeat(64));
  ui.updateCenter();
  assert.equal(ui.nodes.submitBatch.disabled,true);
  ui.invalidateStudio();
});

test("未确认条目 404 换新条目，核验版本及确认串，拒绝以 ID 代替",async()=>{
  assert.deepEqual(await recoverRevision(async()=>{throw {status:404}},"i",()=>"fresh"),
    {item:"fresh",revision:0});
  const entry={item:"i",revision:5,confirmation:"new"};
  assert.ok(matchesConfirmation({...entry,valid:true},entry));
  for (const change of [{revision:6},{current_revision:6},{confirmation:"old"},
    {confirmation:undefined,confirmation_id:"new"}])
    assert.equal(matchesConfirmation({...entry,valid:true,...change},entry),false);
});

test("入批回读期间修改裁剪，迟到有效确认也不能发送批次",async()=>{
  const ui=await studio();
  await ui.loadPreview();
  await play(ui);
  await ui.handleConfirm();
  const late=Promise.withResolvers(), paths=[];
  const row={store:"A",item:"i",revision:1,confirmation:"new",key:"classic",valid:true};
  const render=ui.mountCenter(async path=>{paths.push(path);return late.promise},
    ()=>({scope:{tenant:"t",store:"A"},rows:[row],user:"demo",mock:false}));
  render();
  const submitting=ui.nodes.submitBatch.onclick();
  ui.updateCrop("pot","0,0,1,1");
  late.resolve({data:{...row,valid:true}});
  await submitting;
  assert.deepEqual(paths,["/api/shops/A/confirmations/i"]);
  assert.equal(ui.state.confirmation,null);
  ui.invalidateStudio();
});

test("确认返回冲突后回读新版本，旧确认失效，重播后可重新确认",async()=>{
  const ui=await studio();
  await ui.loadPreview();
  await play(ui);
  ui.api.confirm=async()=>{throw Object.assign(Error("stale"),{status:409,code:"STALE_CONFIRMATION"})};
  ui.api.batchRequest=async()=>({data:{item:"i",current_revision:8}});
  await ui.handleConfirm();
  assert.equal(ui.state.preview.revision,9);
  assert.equal(ui.state.confirmation,null);
  assert.equal(ui.state.playback,null);
  await play(ui);
  ui.api.confirm=async()=>({data:{confirmation:"replacement"}});
  await ui.handleConfirm();
  assert.equal(ui.state.confirmation.confirmation,"replacement");
  assert.equal(ui.state.confirmation.revision,9);
});

import {inspectionClient, inspectionLink, signedAction} from "../src/api.js";
import {createStore} from "../src/store.js";

test("独立审片只使用审核员身份和同一成片地址，不发店主令牌或 status",async()=>{
  const link=inspectionLink("https://example.org/web/index.html?token=secret#owner","s","a");
  assert.equal(link,"https://example.org/web/index.html?store=s&attempt=a");
  const paths=[];
  const client=inspectionClient({tenant:"t",devUser:"inspector",store:"s",attempt:"a",token:"secret"},
    async(path,options)=>{
      paths.push(path);
      assert.equal(options.headers.get("X-Dev-User"),"inspector");
      assert.equal(options.headers.has("X-Shop-Token"),false);
      assert.equal(options.credentials,"omit");
      assert.equal(options.redirect,"error");
      return Response.json({});
    });
  const base="/api/shops/s/attempts/a";
  await client.batchRequest(base+"/result",{headers:{"X-Shop-Token":"secret"}});
  await client.fetchMediaBlob(base+"/preview/token");
  await client.batchRequest("/v1/review",{method:"POST",body:{store:"s",attempt:"a"}});
  for(const path of ["/v1/status","/v1/deliver","/v1/download",base+"2/result"])
    assert.throws(()=>client.batchRequest(path));
  for(const path of ["//other/x","https://other/x",base+"/preview/../x"])
    assert.throws(()=>client.fetchMediaBlob(path));
  assert.equal(paths.length,3);
});

test("切换身份保留批次索引，恢复店铺不覆盖身份，令牌按主体分隔",()=>{
  function storage(){
    const map=new Map();
    return {getItem:k=>map.get(k),setItem:(k,v)=>map.set(k,v),removeItem:k=>map.delete(k)};
  }
  const localStorage=storage(),store=createStore({localStorage,sessionStorage:storage()});
  store.saveSettings({tenant:"t",devUser:"owner",token:"private"});
  store.setShopSession({shopId:"s",tenant:"t",owner:"owner"});
  localStorage.setItem("batch-owner","b");
  store.saveSettings({devUser:"inspector"});
  assert.equal(store.getShopSession().owner,"owner");
  assert.deepEqual(store.getSettings(),{tenant:"t",devUser:"inspector",token:""});
  store.saveSettings({devUser:"owner"});
  assert.equal(store.getSettings().token,"private");
  assert.equal(localStorage.getItem("batch-owner"),"b");
});

const ready={attempt:"a",outputHash:"hash",deliveryId:"d",issues:[],canDownload:true,
  autoReview:"passed",humanReview:"passed"};
test("未完成签票重试复用键，过期续签和下一次下载换键",async()=>{
  const keys=[];
  const post=async(op,body,accept,key)=>{
    if(op==="download") return body.ticket;
    keys.push(key);
    if(keys.length===1) throw {kind:"network"};
    return {ticket:"valid",outputHash:"hash",expiresMs:Date.now()+(keys.length===2?-1:5000)};
  };
  for(let i=0;i<2;i++) assert.equal(await signedAction(async()=>ready,post,ready,"video/mp4"),"valid");
  assert.equal(keys.length,4);
  assert.equal(keys[0],keys[1]);
  assert.equal(new Set(keys).size,3);
});

test("撤销禁止重签，持续过期最多续签一次",async()=>{
  for(const code of ["revoked","REVOKED"]){
    let calls=0;
    await assert.rejects(signedAction(async()=>({...ready,issues:[code]}),()=>calls++,ready),/撤销/);
    assert.equal(calls,0);
    await assert.rejects(signedAction(async()=>ready,async()=>{calls++;throw {code,status:503}},ready));
    assert.equal(calls,1);
  }
  let issued=0;
  await assert.rejects(signedAction(async()=>ready,async op=>{
    if(op==="download") throw {code:"EXPIRED"};
    issued++;
    return {ticket:"t",outputHash:"hash",expiresMs:Date.now()+5000};
  },ready,"video/mp4"),/过期/);
  assert.equal(issued,2);
});

test("真实双确认回读只含记录 ID，入批保留两份本地秘密凭证",async()=>{
  const ui=await studio(),sent=[];
  const rows=["a","b"].map(item=>({key:item,item,revision:2,store:"A",valid:true,
    confirmation:"cf_"+item,templateVersion:item+"@1",paramsHash:"hash"}));
  const status=r=>({valid:true,status:"valid",shop_id:"A",item:r.item,revision:2,current_revision:2,
    template_version:r.templateVersion,current_template_version:r.templateVersion,
    snapshot_changed:false,needs_reconfirm:false,confirmation_id:"cfid_"+r.item,invalidated_at:null});
  const render=ui.mountCenter(async(path,options)=>{
    if(path.startsWith("/api/")) return {data:status(rows.find(r=>path.endsWith("/"+r.item)))};
    if(path==="/v1/batch") sent.push(options.body.items);
    return {data:{batch:"b",lines:rows.map(r=>({...r,lineId:r.item,attempt:r.item,state:"failed",reason:"FAIL"}))}};
  },()=>({scope:{tenant:"t",store:"A"},rows,user:"owner",mock:false}));
  render();
  await ui.nodes.submitBatch.onclick();
  assert.deepEqual(sent,[rows.map(({item,confirmation,revision})=>({item,confirmation,revision}))]);
  const row=rows[0],entry=sent[0][0];
  for(const change of [{shop_id:"B"},{revision:3},{current_revision:3},{valid:false},
    {snapshot_changed:true},{paramsHash:"other"},{current_template_version:"other"}])
    assert.equal(matchesConfirmation({...status(row),...change},entry,row),false);
  for(const confirmation of [null,"cfid_a"])
    assert.equal(matchesConfirmation(status(row),{...entry,confirmation},{...row,confirmation}),false);
  assert.equal(eligible([{...row,confirmation:null}],"A").items.length,0);
});

test("回读期间切换操作者，迟到的真实记录不得创建批次",async()=>{
  const ui=await studio(),late=Promise.withResolvers(),paths=[];
  const row={store:"A",item:"a",key:"a",revision:2,confirmation:"cf_a",valid:true,templateVersion:"a@1"};
  let user="owner";
  const render=ui.mountCenter(async path=>{paths.push(path);return late.promise},
    ()=>({scope:{tenant:"t",store:"A"},rows:[row],user,mock:false}));
  render();
  const pending=ui.nodes.submitBatch.onclick();
  user="inspector";
  late.resolve({data:{shop_id:"A",item:"a",valid:true,status:"valid",revision:2,current_revision:2,
    template_version:"a@1",current_template_version:"a@1",snapshot_changed:false,confirmation_id:"cfid_a"}});
  await pending;
  assert.deepEqual(paths,["/api/shops/A/confirmations/a"]);
});

import { categoriesFor, industryError } from "../src/slots.js";

test("industry selection and legacy defaults",()=>{
  assert.equal(toIndustry(), "火锅");
  assert.equal(toIndustry("bathhouse"), "洗浴中心");
  assert.match(readFileSync(new URL("../index.html",import.meta.url),"utf8"), /id="industryGroup"/);
  assert.deepEqual(categoriesFor("bathhouse").map(c=>c.id), ["storefront","interior","lounge","amenity"]);
  assert.ok(!categoriesFor().some(c=>c.id==="lounge"));
});
for (const [id,seconds,names] of [
  ["tour",15,["storefront","interior","lounge"]],
  ["relax",20,["storefront","interior","amenity","lounge"]]
]) test("bathhouse "+id+" batch and industry boundaries",()=>{
  const match={templateVersion:"bathhouse-"+id+"@1",durationMs:seconds*1000,aspectRatio:"9:16",
    slots:names.map(slot=>({slot,required:true}))};
  const bindings=names.map(slot=>({slot,assetHash:slot}));
  assert.equal(batchExclusion(match,bindings,"bathhouse"),"");
  assert.ok(batchExclusion(match,bindings.slice(1),"bathhouse"));
  assert.ok(batchExclusion({...match,durationMs:100},bindings,"bathhouse"));
  assert.ok(industryError(match,"hotpot"));
  assert.ok(industryError({...match,templateVersion:"hotpot-classic@1"},"bathhouse"));
  assert.ok(industryError({...match,templateVersion:match.templateVersion+"2"},"bathhouse"));
  assert.ok(industryError({...match,slots:[...match.slots,{slot:"person"}]},"bathhouse"));
});

import {industries, shopIndustry, acceptsSlot, noTemplates} from "../src/slots.js";

test("shop category drives recommendation industry and rejects conflicting aliases",()=>{
  const old = parseShop({id:"old",name:"legacy"});
  for (const alias of ["huoguo","火锅","hotpot"]) {
    assert.equal(shopIndustry(old,alias),"hotpot");
    assert.throws(()=>shopIndustry({category:"bathhouse"},alias),/不一致/);
  }
  assert.equal(shopIndustry({category:"bathhouse"}),"bathhouse");
  assert.ok(acceptsSlot("hotpot","signboard"));
  assert.ok(acceptsSlot("hotpot","logo"));
  assert.ok(!acceptsSlot("bathhouse","logo"));
  const match={templateVersion:"hotpot-classic@1",aspectRatio:"9:16",durationMs:15000,
    slots:[{slot:"signboard",required:true,candidates:[]}]};
  assert.ok(batchExclusion(match,[],"bathhouse"));
  assert.ok(evaluateConfirmGate({template:match,category:"bathhouse"}).reasons.some(r=>r.includes("洗浴中心")));
  const app=readFileSync(new URL("../src/app.js",import.meta.url),"utf8");
  assert.match(app,/industry:shopIndustry\(state.shop\)/);
});

test("generic title and unsupported category have no fallback templates",()=>{
  assert.match(readFileSync(new URL("../index.html",import.meta.url),"utf8"),/<h1>万象引流·本地生活短视频工作台<\/h1>/);
  assert.equal(industries.get("bathhouse").batch.length,2);
  assert.deepEqual(categoriesFor("future"),[]);
  assert.equal(batchExclusion({},[],"future"),noTemplates);
  assert.ok(evaluateConfirmGate({category:"future",template:{slots:[]}}).reasons.includes(noTemplates));
});

test("mock shop creation, missing photos and industry-specific recommendation",async()=>{
  const api=createApiClient(()=>({mock:true,devUser:"employee",tenant:"local"}));
  for (const category of ["bathhouse","hotpot"]) {
    const {data:shop}=await api.createShop({name:"测试",category});
    assert.equal((await api.getShop(shop.id)).data.category,category);
    const {data:rec}=await api.getShopRecommendations(shop.id);
    assert.ok(rec.matches.every(m=>m.templateVersion.startsWith(category+"-")));
    assert.equal((await api.getShopPreview(shop.id)).data.confirmable,false);
    assert.ok(rec.matches.every(m=>m.missingSlots.length));
  }
});

import {catalogFixture, configureCatalog, resolveShop, shopTypes, industryFields} from "../src/slots.js";

test("45 groups and 782 stable tags: authenticated catalog, search, create and reload",async()=>{
  const api=createApiClient(()=>({mock:true,devUser:"employee",tenant:"local"}));
  const {data}=await api.getCatalog();
  configureCatalog(data);
  assert.equal(data.catalog.length,45);
  assert.equal(industries.size,782);
  assert.equal(shopTypes("","hot_pot")[0][0],"hotpot");
  for (const [category,c] of industries) {
    assert.ok(shopTypes(c.group,c.tag).some(([key])=>key===category));
    const {data:created}=await api.createShop({name:c.tag,category,identity:true});
    const {data:read}=await api.getShop(created.id);
    assert.equal(read.category,category);
    assert.equal(read.tagId,data.identity.tags[c.tag].id);
    assert.equal(read.groupId,data.identity.groups[c.group].id);
    assert.equal(read.catalogVersion,1);
    if (!c.categories.some(s=>s.id==="pot")) assert.doesNotMatch(c.hint+c.selling,/锅底/);
  }
});

test("identity legacy, renamed alias, inactive tag and inconsistent group",()=>{
  assert.equal(resolveShop({category:"bathhouse"}).tagId,catalogFixture.identity.legacy.bathhouse);
  const fixture=structuredClone(catalogFixture);
  fixture.identity.tags["影院"].aliases.push("影院别名");
  fixture.identity.tags["酒店"].active=false;
  try {
    configureCatalog(fixture);
    assert.equal(shopTypes("","影院别名")[0][1].tag,"影院");
    assert.ok(!shopTypes("","酒店").some(([id])=>id==="hotel"));
    assert.throws(()=>industryFields("hotel"));
    fixture.identity.tags["影院"].groupId="bad";
    assert.throws(()=>configureCatalog(fixture));
  } finally { configureCatalog(catalogFixture); }
});

test("template gap allows upload, explicit demo and correction without deleting library",async()=>{
  const api=createApiClient(()=>({mock:true,devUser:"employee",tenant:"local"}));
  const category=catalogFixture.identity.tags["博物馆"].id;
  const {data:shop}=await api.createShop({name:"样例馆",category,identity:true});
  assert.equal((await api.getShopRecommendations(shop.id)).data.matches.length,0);
  await api.uploadShopPhoto({shopId:shop.id,slot:"general",file:new File(["fixture"],"demo.png",{type:"image/png"})});
  const {data}=await api.getShopRecommendations(shop.id,{generic:true});
  assert.equal(data.matches[0].slots[0].available,true);
  assert.ok(industryError({...data.matches[0],authorized:false},category));
  assert.ok(industryError({...data.matches[0],referenceOnly:true},category));
  await api.correctMockShop(shop.id,"bathhouse");
  assert.equal((await api.listShopPhotos(shop.id)).data.photos.length,1);
  assert.equal((await api.getShopRecommendations(shop.id)).data.photos.length,0);
});

test("same group does not confer template rights, slots and five second timing are required",async()=>{
  const api=createApiClient(()=>({mock:true,devUser:"employee",tenant:"local"}));
  for (const category of ["bbq","chinese_restaurant","cafe_drinks","ktv","billiards","board_games"]) {
    const {data:shop}=await api.createShop({name:category,category,identity:true});
    const {data:{matches:[m]}}=await api.getShopRecommendations(shop.id);
    assert.equal(m.durationMs,15000);
    assert.equal(industryError(m,category),"");
    assert.ok(industryError(m,category==="bbq" ? "chinese_restaurant" : "bbq"));
    assert.ok(industryError({...m,durationMs:20000},category));
    m.slots[0].endMs=100;
    assert.ok(industryError(m,category));
  }
});

test("catalog sends both development headers and milk tea keeps its own identity",async()=>{
  const client=createApiClient(()=>({tenant:"local",devUser:"staff"}),async(path,init)=>{
    assert.equal(path,"/api/industry-catalog");
    assert.equal(init.headers.get("X-Dev-User"),"staff");
    assert.equal(init.headers.get("X-Dev-Tenant"),"local");
    return Response.json(catalogFixture);
  });
  const {data}=await client.getCatalog();
  assert.throws(()=>configureCatalog({...data,platform:{}}));
  assert.throws(()=>configureCatalog({...data,catalogVersion:2}));
  assert.equal(data.identity.tags["奶茶店"].id,"t_199eec74851643639037f9e60a27f917");
  assert.notEqual(data.identity.tags["奶茶店"].id,data.identity.legacy.cafe_drinks);
  assert.throws(()=>resolveShop({category:"cafe_drinks",tagId:data.identity.tags["奶茶店"].id}));
});

import {declaredCategories,templateHint} from "../src/slots.js";

test("catalog failure stays real and offers a retry",async()=>{
  const api=createApiClient(()=>({mock:false}),async()=>Response.json({code:"NOT_AVAILABLE"},{status:503}));
  await assert.rejects(api.getCatalog(),e=>e.status===503);
  const page=readFileSync(new URL("../src/app.js",import.meta.url),"utf8");
  assert.doesNotMatch(page,/catalogFixture|当前使用本地目录快照/);
  assert.match(page,/行业目录服务不可用.*init\);/);
});

test("POST correction uses only stable category, checks GET and preserves shop library",async()=>{
  const milk=catalogFixture.identity.tags["奶茶店"].id;
  const cinema=catalogFixture.identity.tags["电影院"].id;
  let category=milk;
  const calls=[];
  const api=createApiClient(()=>({mock:false}),async(path,init)=>{
    calls.push([path,init.method]);
    if (init.method==="POST") {
      assert.deepEqual(JSON.parse(init.body),{category:cinema});
      category=cinema;
    }
    if (path.endsWith("/photos")) return Response.json({shop_id:"s",photos:[],has_video:false});
    return Response.json({id:"s",name:"样例",...industryFields(category)});
  });
  assert.equal((await api.getShop("s")).data.tagId,milk);
  assert.equal((await api.correctShop("s",cinema)).data.tagId,cinema);
  assert.deepEqual(calls,[["/api/shops/s","GET"],["/api/shops/s","POST"],["/api/shops/s","GET"]]);
});

test("declared generic version, duration, aspect and required slots work for old and new shops",()=>{
  const milk=catalogFixture.identity.tags["奶茶店"].id;
  const slots=[{slot:"feature",label:"特色",required:true,startMs:0,endMs:8700}];
  const declaration={template_version:"any@7",duration_ms:8700,aspect_ratio:"4:5",slots,
    applicableCategories:[milk,catalogFixture.identity.legacy.hotpot]};
  const match={declaration,templateVersion:"any@7",durationMs:8700,aspectRatio:"4:5",slots};
  for (const category of ["hotpot",milk]) {
    assert.equal(declaredCategories([declaration],category)[0].id,"feature");
    assert.match(batchExclusion(match,[],category),/特色/);
    assert.equal(batchExclusion(match,[{slot:"feature",assetHash:"asset"}],category),"");
  }
  assert.ok(industryError(match,"bathhouse"));
  assert.ok(industryError({...match,authorized:false},milk));
  assert.ok(industryError({...match,durationMs:15000},milk));
  assert.equal(templateHint("",0),"请先选择行业");
  assert.equal(templateHint(milk,0),"暂无适配模板，可先添加已授权素材");
  assert.equal(templateHint(milk,1),"请按模板逐项补齐必选照片");
});

test("profile invalidation blocks an otherwise matching confirmation",()=>{
  const entry={item:"same",revision:1,confirmation:"secret"};
  assert.equal(matchesConfirmation({...entry,valid:true},entry),true);
  assert.equal(matchesConfirmation({...entry,valid:true,invalidated_at:123,invalidated_reason:"profile"},entry),false);
  assert.equal(matchesConfirmation({...entry,valid:true,needs_reconfirm:true},entry),false);
});

import {readShopWorkspace} from "../src/api.js";

test("workspace unwraps templates, photos and recommendations after restore and correction",async()=>{
  let category=catalogFixture.identity.tags["奶茶店"].id;
  const cinema=catalogFixture.identity.tags["电影院"].id;
  const api=createApiClient(()=>({mock:false}),async(path,init)=>{
    if (init.method==="POST") category=JSON.parse(init.body).category;
    const shop_id="s";
    if (path.endsWith("/templates")) return Response.json({shop_id,templates:[
      {template_version:"local-tour@1",applicableCategories:[category],slots:[{slot:"feature"}]}
    ]});
    if (path.endsWith("/photos")) return Response.json({shop_id,photos:[]});
    if (path.endsWith("/recommend")) return Response.json({shop_id,category,recommendations:[]});
    return Response.json({id:shop_id,name:"样例",...industryFields(category)});
  });
  for (const read of [()=>api.getShop("s"),()=>api.correctShop("s",cinema)]) {
    const {data:shop}=await read();
    const {templates,list,rec}=await readShopWorkspace(api,shop.id);
    assert.equal(declaredCategories(templates,shop.category)[0].id,"feature");
    assert.deepEqual(list.photos,[]);
    assert.equal(rec.category,shop.category);
    assert.deepEqual(rec.matches,[]);
  }
  assert.equal(category,cinema);
});

test("explicit mock uses the same data envelope with an empty declaration array",async()=>{
  const api=createApiClient(()=>({mock:true,tenant:"local",devUser:"staff"}));
  const {data:shop}=await api.createShop({name:"测试",category:"bathhouse"});
  assert.deepEqual((await api.getTemplates(shop.id)).data,[]);
  const result=await readShopWorkspace(api,shop.id);
  assert.deepEqual(result.templates,[]);
  assert.equal(result.rec.matches.length,2);
});

test("invalid real template payloads fail explicitly without a mock fallback",async()=>{
  for (const bad of [null,{}, {shop_id:"s",templates:{}},{shop_id:"s",templates:[{}]}]) {
    const api=createApiClient(()=>({mock:false}),async()=>Response.json(bad));
    await assert.rejects(api.getTemplates("s"),/模板列表响应异常/);
  }
  const page=readFileSync(new URL("../src/app.js",import.meta.url),"utf8");
  assert.match(page,/await readShopWorkspace\(api,state.shop.id/);
  assert.match(page,/showAlert\("global",error,refreshShopData\)/);
  assert.doesNotMatch(page,/templatesResult\.value/);
});

import {
  createAsyncGuard,
  createIdempotentAction,
  describeVideoLabels,
  diffVideoLabels,
  evaluateReviewGate,
  evaluateVideoProductionGate,
  explainNoMatch,
  searchCatalogTags,
} from "../src/api.js";
import {
  LOW_CONFIDENCE_THRESHOLD,
  SOURCE_REF_PATTERN,
  parseCorrectionRequest,
  parseIntakeRequest,
  parseLabels,
  parseMatchQuery,
  parseMatchResult,
  parseMetadata,
  parseReviewRequest,
  parseStagedVideo,
  parseVideo,
  parseVideoSources,
  validateVideoFileMeta,
} from "../src/contract.js";
import { catalogIdentity } from "../src/slots.js";

const intakeExamples = JSON.parse(readFileSync(new URL("../../../contracts/intake.examples.json", import.meta.url), "utf8"));
const a4Examples = {
  sources: {
    sources: [
      { grantId: "grant1", intake: "manual_import", usage: "reference", expires: 1900000000 },
      {
        grantId: "grant2", intake: "authorized_fetch", usage: "production", expires: 1900000000,
        sourceRef: "fixture:feed:1", sourceHash: "a".repeat(64), sourceEvidence: ["fixture:manifest"],
      },
    ],
  },
  uploaded: { sourceRef: "fixture:clip", sourceHash: "a".repeat(64), sourceEvidence: ["fixture:manifest"] },
  autoManual: {
    intake: "manual_import", sourceRef: "fixture:clip", sourceHash: "a".repeat(64),
    sourceEvidence: ["fixture:manifest"], grantId: "grant1", usage: "reference",
    metadata: { title: "Cinema tour", description: "Lobby", subtitles: "Welcome" },
  },
  autoFetch: { intake: "authorized_fetch", grantId: "grant2", sourceRef: "fixture:feed:1", usage: "production" },
  unknown: {
    intake: "manual_import", sourceRef: "fixture:clip", sourceHash: "a".repeat(64),
    sourceEvidence: ["fixture:manifest"], grantId: "grant1", usage: "reference",
    videoId: "v1", tenant: "demo", revision: 1,
    labels: {
      catalogVersion: 1, industries: [], scenes: [], sellingPoints: [],
      shots: [], replaceableTypes: [], evidence: ["video:decoded"], confidence: 0,
    },
    review: "pending", history: [],
  },
};
const fakeMp4 = (seed = 1, name = "clip.mp4") => {
  const bytes = new Uint8Array(64);
  bytes.set([0, 0, 0, 24, 0x66, 0x74, 0x79, 0x70], 0);
  bytes.fill(seed, 12);
  return new File([bytes], name, { type: "video/mp4" });
};
const stageMockVideo = async (api, { grantId = "grant-manual-prod", usage = "production", seed = 1 } = {}) => {
  const { data, status } = await api.uploadVideo({ file: fakeMp4(seed), grantId, usage });
  assert.equal(status, 201);
  return data;
};
const hotpotPair = () => ({
  groupId: catalogIdentity.groups["火锅烤肉"].id,
  tagId: catalogIdentity.tags["火锅"].id,
});
const bathPair = () => ({
  groupId: catalogIdentity.groups["洗浴汤泉"].id,
  tagId: catalogIdentity.tags["洗浴中心"].id,
});
const videoFixture = (overrides = {}) => ({
  ...structuredClone(intakeExamples.pending),
  ...overrides,
});

test("FE07 契约公开样例全部通过严格解析，拒绝额外字段、非法摘要与越界置信度", () => {
  assert.equal(parseIntakeRequest(intakeExamples.manual).usage, "reference");
  assert.equal(parseIntakeRequest(intakeExamples.fetch).usage, "production");
  assert.equal(parseCorrectionRequest(intakeExamples.correct).expectedRevision, 1);
  assert.equal(parseReviewRequest(intakeExamples.review).decision, "approved");
  assert.equal(parseVideo(intakeExamples.pending).review, "pending");
  assert.equal(parseVideo(intakeExamples.corrected).history.length, 1);
  assert.equal(parseMatchQuery(intakeExamples.match).shopId, "A");
  assert.equal(parseMatchResult(intakeExamples.matched).status, "matched");
  assert.equal(parseMatchResult(intakeExamples.empty).status, "no_match");

  assert.throws(() => parseIntakeRequest({ ...intakeExamples.manual, shopId: "A" }), /未定义字段/);
  assert.throws(() => parseIntakeRequest({ ...intakeExamples.manual, sourceHash: "A".repeat(64) }), /SHA-256/);
  assert.throws(() => parseIntakeRequest({ ...intakeExamples.manual, sourceEvidence: [] }), /至少 1 项/);
  assert.throws(() => parseLabels({ ...intakeExamples.manual.labels, evidence: [] }), /至少 1 项/);
  assert.throws(() => parseLabels({ ...intakeExamples.manual.labels, confidence: 1.01 }), /0 到 1/);
  assert.throws(() => parseLabels({ ...intakeExamples.manual.labels, industries: [hotpotPair(), hotpotPair()] }), /重复/);
  assert.throws(() => parseCorrectionRequest({ ...intakeExamples.correct, reason: "   " }), /非空/);
  assert.throws(() => parseMatchResult({ status: "no_match", matches: intakeExamples.matched.matches, missingSlots: [] }), /不得包含候选/);
  assert.throws(() => parseMatchResult({ status: "matched", matches: [], missingSlots: [] }), /至少一条/);
});

test("FE07 本地视频文件预检：仅接受视频格式且非空", () => {
  assert.equal(validateVideoFileMeta({ type: "video/mp4", name: "clip.mp4", size: 1024 }).ok, true);
  assert.equal(validateVideoFileMeta({ type: "", name: "clip.MOV", size: 1024 }).ok, true);
  assert.equal(validateVideoFileMeta({ type: "image/png", name: "a.png", size: 1024 }).ok, false);
  assert.equal(validateVideoFileMeta({ type: "video/mp4", name: "empty.mp4", size: 0 }).ok, false);
});

test("FE07 免预填行业导入：不注入门店行业，请求严格符合 Intake 契约", async () => {
  const calls = [];
  const client = createApiClient(() => ({ devUser: "operator1", tenant: "tenant-x", mock: false }), async (path, init) => {
    calls.push({ path, init });
    const body = JSON.parse(init.body);
    return Response.json({
      ...body,
      videoId: "v_real_1",
      tenant: "tenant-x",
      revision: 1,
      review: "pending",
      history: [],
    }, { status: 201 });
  });
  const payload = {
    intake: "manual_import",
    sourceRef: "fixture:clip",
    sourceHash: "b".repeat(64),
    sourceEvidence: ["fixture:manifest"],
    grantId: "grant1",
    usage: "reference",
    labels: {
      catalogVersion: 1,
      industries: [],
      scenes: [],
      sellingPoints: [],
      shots: [],
      replaceableTypes: [],
      evidence: ["frame:0"],
      confidence: 0,
    },
  };
  const { data, status } = await client.intakeVideo(payload, { idempotencyKey: "intake-no-industry" });
  assert.equal(status, 201);
  assert.deepEqual(data.labels.industries, []);
  assert.equal(data.labels.confidence, 0);
  assert.equal(calls[0].path, "/api/videos");
  assert.equal(calls[0].init.headers.get("X-Dev-User"), "operator1");
  assert.equal(calls[0].init.headers.get("X-Dev-Tenant"), "tenant-x");
  assert.equal(calls[0].init.headers.get("Idempotency-Key"), "intake-no-industry");
  assert.deepEqual(JSON.parse(calls[0].init.body), payload);
});

test("FE07 真实后端未注册 /api/videos 时返回 404/501 错误，绝不回退模拟成功", async () => {
  let calls = 0;
  const client = createApiClient(() => ({ devUser: "employee", tenant: "local", mock: false }), async () => {
    calls += 1;
    return Response.json({ error: "NOT_FOUND" }, { status: 404 });
  });
  await assert.rejects(client.intakeVideo(intakeExamples.manual), (err) => err.status === 404 && err.code === "NOT_FOUND");
  await assert.rejects(client.getVideo("v1"), (err) => err.status === 404);
  await assert.rejects(client.correctVideo("v1", intakeExamples.correct), (err) => err.status === 404);
  await assert.rejects(client.reviewVideo("v1", intakeExamples.review), (err) => err.status === 404);
  await assert.rejects(client.matchVideos(intakeExamples.match), (err) => err.status === 404);
  assert.equal(calls, 5);
});

test("FE07 参考/生产分离与禁用门禁：未授权、待审、驳回、撤权、到期、跨店行业均禁用", () => {
  const shop = { id: "A", tenant: "demo", category: "hotpot", tagId: hotpotPair().tagId };
  const approvedProd = videoFixture({
    usage: "production",
    review: "approved",
    labels: { ...intakeExamples.pending.labels, industries: [hotpotPair()] },
  });
  assert.equal(evaluateVideoProductionGate(approvedProd, { shop }).allowed, true);
  assert.equal(evaluateVideoProductionGate({ ...approvedProd, usage: "reference" }, { shop }).allowed, false);
  assert.equal(evaluateVideoProductionGate({ ...approvedProd, review: "pending" }, { shop }).allowed, false);
  assert.equal(evaluateVideoProductionGate({ ...approvedProd, review: "rejected" }, { shop }).allowed, false);
  assert.equal(evaluateVideoProductionGate(approvedProd, { shop, revoked: true }).allowed, false);
  assert.equal(evaluateVideoProductionGate(approvedProd, { shop, expired: true }).allowed, false);
  assert.equal(evaluateVideoProductionGate(approvedProd, { shop: { ...shop, tenant: "other" } }).allowed, false);
  assert.equal(evaluateVideoProductionGate(approvedProd, { shop: { ...shop, category: "bathhouse", tagId: bathPair().tagId } }).allowed, false);
  assert.equal(evaluateVideoProductionGate(approvedProd, { shop, catalogVersion: 2 }).allowed, false);
  assert.equal(evaluateVideoProductionGate(videoFixture({
    usage: "production",
    review: "approved",
    labels: { ...approvedProd.labels, industries: [] },
  }), { shop }).allowed, false);
});

test("FE07 证据与置信度展示逻辑：<0.80、未知行业、混合行业与待复核均标黄", () => {
  const base = intakeExamples.pending.labels;
  assert.equal(LOW_CONFIDENCE_THRESHOLD, 0.8);
  assert.equal(describeVideoLabels({ ...base, confidence: 0.79 }, "approved").warning, true);
  assert.equal(describeVideoLabels({ ...base, confidence: 0.79 }, "approved").level, "low");
  assert.equal(describeVideoLabels({ ...base, industries: [], confidence: 0 }, "pending").level, "unknown");
  assert.equal(describeVideoLabels({ ...base, industries: [hotpotPair(), bathPair()] }, "approved").level, "mixed");
  const normal = describeVideoLabels({ ...base, industries: [hotpotPair()], confidence: 0.94 }, "approved");
  assert.equal(normal.warning, false);
  assert.equal(normal.level, "normal");
  assert.equal(describeVideoLabels({ ...base, industries: [hotpotPair()], confidence: 0.94 }, "pending").warning, true);
});

test("FE07 全目录 45 组 782 标签搜索：别名、拼音、组名、tagId、legacy、停用与错配拦截", async () => {
  assert.equal(Object.keys(catalogIdentity.groups).length, 45);
  assert.equal(Object.keys(catalogIdentity.tags).length, 782);
  assert.ok(searchCatalogTags({ query: "hot_pot" }).some((t) => t.tag === "火锅" && t.active));
  assert.ok(searchCatalogTags({ query: "huoguo" }).some((t) => t.tag === "火锅"));
  assert.ok(searchCatalogTags({ query: "hotpot" }).some((t) => t.legacyKeys.includes("hotpot")));
  assert.ok(searchCatalogTags({ query: "洗浴汤泉" }).every((t) => t.group === "洗浴汤泉"));
  assert.equal(searchCatalogTags({ query: hotpotPair().tagId })[0].tag, "火锅");

  const fixture = structuredClone(catalogFixture);
  fixture.identity.tags["火锅"].active = false;
  try {
    configureCatalog(fixture);
    const inactive = searchCatalogTags({ query: "hot_pot" });
    assert.equal(inactive.length, 1);
    assert.equal(inactive[0].active, false, "停用标签须标记 active=false 供界面禁选");
    const api = createApiClient(() => ({ mock: true, devUser: "employee", tenant: "catalog-check" }));
    const staged = await stageMockVideo(api, { grantId: "grant-manual-ref", usage: "reference", seed: 31 });
    const bad = {
      intake: "manual_import", sourceRef: staged.sourceRef, grantId: "grant-manual-ref", usage: "reference",
      labels: structuredClone(intakeExamples.manual.labels),
    };
    bad.labels.industries = [{ groupId: bathPair().groupId, tagId: hotpotPair().tagId }];
    await assert.rejects(api.intakeVideo(bad), (err) => err.status === 422 && err.code === "INVALID_LABELS");
    bad.labels.industries = [hotpotPair()];
    await assert.rejects(api.intakeVideo(bad), (err) => err.status === 422 && err.code === "INVALID_LABELS");
  } finally {
    configureCatalog(catalogFixture);
  }
});

test("FE07 多选纠正、版本历史差异、旧修订 409 与复核权限/状态门禁", async () => {
  const api = createApiClient(() => ({ mock: true, devUser: "editor1", tenant: "demo" }));
  const staged = await stageMockVideo(api, { grantId: "grant-manual-ref", usage: "reference", seed: 32 });
  let video = (await api.intakeVideo({
    intake: "manual_import", sourceRef: staged.sourceRef, grantId: "grant-manual-ref", usage: "reference",
  })).data;
  assert.deepEqual(video.labels.industries, []);
  assert.deepEqual(evaluateReviewGate(video, { decision: "approved", reason: "ok", verified: true }).allowed, false);

  const correction = structuredClone(intakeExamples.correct);
  correction.labels.industries = [hotpotPair(), bathPair()];
  video = (await api.correctVideo(video.videoId, correction)).data;
  assert.equal(video.revision, 2);
  assert.equal(video.review, "pending");
  assert.equal(video.history.length, 1);
  assert.equal(video.history[0].actor, "editor1");
  assert.ok(Number.isInteger(video.history[0].at));
  const diff = diffVideoLabels(video.history[0].before, video.history[0].after);
  assert.equal(diff.addedIndustries.length, 2);
  assert.ok(diff.changes.some((c) => c.includes("spacious")));

  await assert.rejects(api.correctVideo(video.videoId, correction), (err) => err.status === 409);
  const mixedGate = evaluateReviewGate(video, { decision: "approved", reason: "checked", verified: false });
  assert.equal(mixedGate.needsVerification, true);
  assert.equal(mixedGate.allowed, false);
  assert.equal(evaluateReviewGate(video, { decision: "approved", reason: "checked", verified: true }).allowed, true);
  assert.equal(evaluateReviewGate(video, { decision: "approved", reason: " ", verified: true }).allowed, false);

  const reviewerApi = createApiClient(() => ({ mock: true, devUser: "reviewer1", tenant: "demo" }));
  video = (await reviewerApi.reviewVideo(video.videoId, { expectedRevision: 2, decision: "approved", reason: "checked frames" })).data;
  assert.equal(video.review, "approved");
  assert.equal(video.revision, 3);
  assert.deepEqual(video.history[1].before, video.history[1].after);
  await assert.rejects(reviewerApi.reviewVideo(video.videoId, { expectedRevision: 3, decision: "approved", reason: "again" }), (err) => err.status === 409);

  const editorOnly = createApiClient(() => ({ mock: true, devUser: "editor-only", tenant: "demo" }));
  await assert.rejects(editorOnly.reviewVideo(video.videoId, { expectedRevision: 3, decision: "approved", reason: "x" }), (err) => err.status === 403 && err.code === "FORBIDDEN");
});

test("FE07 按店匹配：已批准生产视频命中，缺素材与参考/待审视频给出无匹配说明", async () => {
  const api = createApiClient(() => ({ mock: true, devUser: "employee", tenant: "demo" }));
  const shop = (await api.createShop({ name: "滨江火锅", category: "hotpot", identity: true })).data;
  const photo = (await api.uploadShopPhoto({ shopId: shop.id, slot: "pot", file: new File(["img"], "pot.png", { type: "image/png" }) })).data;

  const refStaged = await stageMockVideo(api, { grantId: "grant-manual-ref", usage: "reference", seed: 33 });
  const refLabels = { ...intakeExamples.manual.labels, industries: [hotpotPair()] };
  let refVideo = (await api.intakeVideo({
    intake: "manual_import", sourceRef: refStaged.sourceRef, grantId: "grant-manual-ref", usage: "reference", labels: refLabels,
  })).data;
  refVideo = (await api.reviewVideo(refVideo.videoId, { expectedRevision: 1, decision: "approved", reason: "ok" })).data;
  const refMatch = (await api.matchVideos({ shopId: shop.id, channel: "local", objective: "visit", assetIds: [photo.id] })).data;
  assert.equal(refMatch.status, "no_match");
  assert.ok(explainNoMatch({ result: refMatch, video: refVideo, shop }).some((r) => r.includes("参考用途")));

  const prodStaged = await stageMockVideo(api, { grantId: "grant-manual-prod", usage: "production", seed: 34 });
  const prodIntake = { intake: "manual_import", sourceRef: prodStaged.sourceRef, usage: "production", grantId: "grant-manual-prod", labels: { ...intakeExamples.fetch.labels, industries: [hotpotPair()] } };
  let prodVideo = (await api.intakeVideo(prodIntake)).data;
  const pendingMatch = (await api.matchVideos({ shopId: shop.id, channel: "local", objective: "visit", assetIds: [photo.id] })).data;
  assert.equal(pendingMatch.status, "no_match");
  assert.ok(explainNoMatch({ result: pendingMatch, video: prodVideo, shop }).some((r) => r.includes("待复核")));

  prodVideo = (await api.reviewVideo(prodVideo.videoId, { expectedRevision: 1, decision: "approved", reason: "ok" })).data;
  const missing = (await api.matchVideos({ shopId: shop.id, channel: "local", objective: "visit", assetIds: [] })).data;
  assert.deepEqual(missing, { status: "no_match", matches: [], missingSlots: ["interior"] });
  assert.ok(explainNoMatch({ result: missing, video: prodVideo, shop }).some((r) => r.includes("缺少必选槽位：interior")));

  const matched = (await api.matchVideos({ shopId: shop.id, channel: "local", objective: "visit", assetIds: [photo.id] })).data;
  assert.equal(matched.status, "matched");
  assert.equal(matched.matches[0].videoId, prodVideo.videoId);
  assert.equal(matched.matches[0].costMinor, null);
});

test("FE07 跨店、身份切换与请求序号隔离：迟到响应不得错店回写", async () => {
  let scope = ["local", "employee", "shop-A"];
  const guard = createAsyncGuard(() => scope);
  const first = guard.next();
  assert.equal(guard.current(first), true);
  const second = guard.next();
  assert.equal(guard.current(first), false, "新请求序号使旧请求失效");
  scope = ["local", "employee", "shop-B"];
  assert.equal(guard.current(second), false, "跨店切换使旧请求失效");
  scope = ["local", "reviewer", "shop-B"];
  const third = guard.next();
  assert.equal(guard.current(third), true);
  guard.invalidate();
  assert.equal(guard.current(third), false);
});

function makeIntakeDom() {
  const nodes = new Map();
  const makeEl = (tag = "div") => {
    const el = {
      tagName: tag.toUpperCase(),
      children: [],
      dataset: {},
      style: {},
      className: "",
      textContent: "",
      value: "",
      checked: false,
      disabled: false,
      hidden: false,
      files: [],
      classList: { toggle() {}, add() {}, remove() {} },
      setAttribute() {},
      append(...items) { el.children.push(...items); },
      after() {},
      before() {},
      replaceChildren(...items) { el.children = [...items]; },
      scrollIntoView() {},
      querySelectorAll() { return []; },
    };
    return el;
  };
  const usageRadios = [{ value: "reference", checked: true }, { value: "production", checked: false }];
  const getNode = (id) => {
    if (!nodes.has(id)) nodes.set(id, makeEl());
    return nodes.get(id);
  };
  const document = {
    getElementById: getNode,
    createElement: makeEl,
    createTextNode: (text) => ({ nodeType: 3, textContent: String(text) }),
    querySelector(sel) {
      if (sel === 'input[name="intakeUsage"]:checked') return usageRadios.find((r) => r.checked);
      return null;
    },
    querySelectorAll(sel) {
      if (sel === 'input[name="intakeUsage"]') return usageRadios;
      return [];
    },
  };
  return { nodes: { get: getNode }, document, usageRadios };
}

async function intakePage(search = "?mock=1") {
  const url = new URL("../src/app.js", import.meta.url);
  const page = readFileSync(url, "utf8").split("\ninit();")[0]
    .replaceAll('from "./', 'from "' + new URL(".", url).href);
  const dom = makeIntakeDom();
  const harness = `
    const storage = ()=>{const m=new Map();return {getItem:k=>m.get(k),setItem:(k,v)=>m.set(k,v)}};
    const Option = class Option { constructor(text,value){ this.text=text; this.value=value; } };
    const window = {location:{search:${JSON.stringify(search)},href:"http://127.0.0.1:19001/web/index.html"+${JSON.stringify(search)}},history:{replaceState(){}},addEventListener(){},localStorage:storage(),sessionStorage:storage()};
    const document = ${"__DOM__"};
    const localStorage=window.localStorage,sessionStorage=window.sessionStorage;
  `.replace("__DOM__", "globalThis.__intakeDom.document") + page + `
    announce=()=>{};
    const nodes=globalThis.__intakeDom.nodes,usageRadios=globalThis.__intakeDom.usageRadios;
    export {state,api,shopKey,nodes,usageRadios};
  `;
  globalThis.__intakeDom = dom;
  try {
    const ui = await import("data:text/javascript;base64," + Buffer.from(harness).toString("base64") + "#intake" + (++instance));
    const wb = ui.mountIntakeWorkbench();
    return { ...ui, wb };
  } finally {
    delete globalThis.__intakeDom;
  }
}

test("FE07 页面级迟到隔离：入库、纠正、复核与匹配在切店/换视频后丢弃迟到回包", async () => {
  const ui = await intakePage();
  const { wb, state, api, nodes } = ui;
  state.settings = { devUser: "employee", tenant: "demo", token: "" };
  state.shop = { id: "A", name: "A店", tenant: "demo", category: "hotpot", tagId: hotpotPair().tagId };

  const intake = { ...structuredClone(a4Examples.autoFetch), labels: { ...intakeExamples.fetch.labels, industries: [hotpotPair()] } };
  wb.state.sources = [{ ...intake, expires: Math.floor(Date.now() / 1000) + 3600 }];
  wb.state.selectedGrantId = intake.grantId;
  wb.state.staged = { sourceRef: intake.sourceRef, sourceHash: intake.sourceHash, sourceEvidence: intake.sourceEvidence };

  const lateUpload = Promise.withResolvers();
  api.uploadVideo = () => lateUpload.promise;
  wb.state.sources = [{ grantId: "grant-manual-prod", intake: "manual_import", usage: "production", expires: Math.floor(Date.now() / 1000) + 3600 }];
  wb.state.selectedGrantId = "grant-manual-prod";
  wb.state.staged = null;
  wb.state.localFile = { file: fakeMp4(35), sha256: "f".repeat(64), check: { ok: true, errors: [] } };
  const uploading = nodes.get("intakeUploadButton").onclick();
  wb.invalidate();
  lateUpload.resolve({ data: a4Examples.uploaded, status: 201, mock: true });
  await uploading;
  assert.equal(wb.state.staged, null, "切店后迟到的上传暂存响应不得写入");

  wb.state.sources = [{ ...intake, expires: Math.floor(Date.now() / 1000) + 3600 }];
  wb.state.selectedGrantId = intake.grantId;
  wb.state.staged = { sourceRef: intake.sourceRef, sourceHash: intake.sourceHash, sourceEvidence: intake.sourceEvidence };
  nodes.get("intakeAutoMode").checked = false;
  const lateIntake = Promise.withResolvers();
  api.intakeVideo = () => lateIntake.promise;
  const submitting = nodes.get("intakeImportForm").onsubmit({ preventDefault() {} });
  state.shop = { id: "B", name: "B店", tenant: "demo", category: "bathhouse", tagId: bathPair().tagId };
  wb.invalidate();
  lateIntake.resolve({ data: videoFixture({ videoId: "v_late", usage: "production" }), status: 201, mock: true });
  await submitting;
  assert.equal(wb.state.videos.length, 0, "切店后迟到的入库响应不得写入新门店队列");

  const seedApi = createApiClient(() => ({ mock: true, devUser: "employee", tenant: "demo" }));
  const seedStaged = await stageMockVideo(seedApi, { seed: 36 });
  let video = (await seedApi.intakeVideo({ ...intake, sourceRef: seedStaged.sourceRef, sourceHash: seedStaged.sourceHash, sourceEvidence: seedStaged.sourceEvidence, grantId: "grant-manual-prod", intake: "manual_import" })).data;
  wb.state.videos = [video];
  wb.state.selectedId = video.videoId;
  const lateCorrect = Promise.withResolvers();
  api.correctVideo = () => lateCorrect.promise;
  nodes.get("intakeCorrectionReason").value = "verified";
  const correcting = nodes.get("intakeCorrectionForm").onsubmit({ preventDefault() {} });
  wb.state.selectedId = "v_other";
  lateCorrect.resolve({ data: { ...video, revision: 2 } });
  await correcting;
  assert.equal(wb.state.videos[0].revision, 1, "切换视频后迟到的纠正响应不得覆盖当前详情");

  wb.state.selectedId = video.videoId;
  const lateReview = Promise.withResolvers();
  api.reviewVideo = () => lateReview.promise;
  nodes.get("intakeReviewReason").value = "checked";
  const reviewing = nodes.get("intakeReviewForm").onsubmit({ preventDefault() {} });
  state.settings = { devUser: "intruder", tenant: "demo", token: "" };
  lateReview.resolve({ data: { ...video, review: "approved", revision: 2 } });
  await reviewing;
  assert.equal(wb.state.videos[0].review, "pending", "身份切换后迟到的复核响应必须丢弃");

  state.settings = { devUser: "employee", tenant: "demo", token: "" };
  const lateMatch = Promise.withResolvers();
  api.matchVideos = () => lateMatch.promise;
  nodes.get("intakeMatchChannel").value = "local";
  nodes.get("intakeMatchObjective").value = "visit";
  const matching = nodes.get("intakeMatchButton").onclick();
  wb.state.selectedId = "v_changed";
  lateMatch.resolve({ data: { status: "matched", matches: [{ videoId: "v_late", revision: 1, templateVersion: "t@1", costMinor: null, reasons: ["exact"] }], missingSlots: [] }, mock: true });
  await matching;
  assert.equal(wb.state.matchResult, null, "切换视频后迟到的匹配结果不得回写");
});

test("FE07 静态白名单约束：浏览器入口及所有 src 导入均在 webstatic.py 放行清单内", () => {
  const py = readFileSync(new URL("../../../services/api/webstatic.py", import.meta.url), "utf8");
  const allowed = new Set([...py.matchAll(/"((?:src\/)?[a-z0-9.]+\.(?:js|css|html))"/g)].map((m) => m[1]));
  const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
  for (const m of html.matchAll(/(?:src|href)="\.\/([^"?]+)"/g)) {
    assert.ok(allowed.has(m[1]), `index.html 引用 ${m[1]} 必须在静态白名单中`);
  }
  for (const file of ["app.js", "api.js", "contract.js", "mock.js", "slots.js", "store.js", "playback.js", "placeholder.js", "sha256.js"]) {
    const src = readFileSync(new URL(`../src/${file}`, import.meta.url), "utf8");
    for (const m of src.matchAll(/from\s+["']\.\/([^"']+)["']/g)) {
      assert.ok(allowed.has(`src/${m[1]}`), `src/${file} 导入 ${m[1]} 必须在静态白名单中`);
    }
  }
});

test("FE07 a4f5d93 公开样例 sources/uploaded/autoManual/autoFetch/unknown 与 sourceRef/metadata 边界", () => {
  const sources = parseVideoSources(a4Examples.sources);
  assert.equal(sources.sources.length, 2);
  assert.equal(sources.sources[1].intake, "authorized_fetch");
  assert.equal(parseStagedVideo(a4Examples.uploaded).sourceRef, "fixture:clip");
  assert.equal(parseIntakeRequest(a4Examples.autoManual).metadata.title, "Cinema tour");
  assert.equal(parseIntakeRequest(a4Examples.autoFetch).labels, undefined, "自动分类时省略 labels");
  assert.equal(parseVideo(a4Examples.unknown).labels.evidence[0], "video:decoded");
  assert.equal(describeVideoLabels(a4Examples.unknown.labels, "pending").warning, true);

  assert.throws(() => parseIntakeRequest({ ...a4Examples.autoFetch, sourceRef: "https://evil/x.mp4" }), /不接受网址或路径/);
  assert.throws(() => parseIntakeRequest({ ...a4Examples.autoFetch, sourceRef: "../secret.mp4" }), /不接受网址或路径/);
  assert.throws(() => parseIntakeRequest({ ...a4Examples.autoFetch, metadata: {} }), /至少包含/);
  assert.throws(() => parseMetadata({ title: "  " }), /非空/);
  assert.throws(() => parseVideoSources({ sources: [{ grantId: "g", intake: "authorized_fetch", usage: "production", expires: 1 }] }), /sourceRef/);
  assert.equal(SOURCE_REF_PATTERN.test("staged:upload1"), true);
});

test("FE07 GET /api/video-sources 与 POST /api/video-uploads 请求形状、multipart 字段及真实 404 不回退", async () => {
  const calls = [];
  const real = createApiClient(() => ({ mock: false, devUser: "operator", tenant: "demo" }), async (path, init) => {
    calls.push({ path, init });
    if (path === "/api/video-sources") return Response.json(a4Examples.sources);
    if (path === "/api/video-uploads") return Response.json(a4Examples.uploaded, { status: 201 });
    return Response.json({ error: "NOT_FOUND" }, { status: 404 });
  });
  const list = await real.listVideoSources();
  assert.equal(list.data.sources.length, 2);
  assert.equal(calls[0].init.headers.get("X-Dev-User"), "operator");
  assert.equal(calls[0].init.headers.get("X-Dev-Tenant"), "demo");

  const file = fakeMp4(7);
  const uploaded = await real.uploadVideo({ file, grantId: "grant1", usage: "reference" });
  assert.equal(uploaded.status, 201);
  assert.equal(uploaded.data.sourceHash, "a".repeat(64));
  const uploadCall = calls[1];
  assert.equal(uploadCall.path, "/api/video-uploads");
  assert.equal(uploadCall.init.method, "POST");
  assert.ok(uploadCall.init.body instanceof FormData);
  assert.deepEqual([...uploadCall.init.body.keys()].sort(), ["file", "grantId", "usage"]);
  assert.equal(uploadCall.init.body.get("grantId"), "grant1");
  assert.equal(uploadCall.init.body.get("usage"), "reference");
  assert.equal(uploadCall.init.headers.get("Content-Type"), null, "multipart boundary 由浏览器自动生成");

  const missing = createApiClient(() => ({ mock: false, devUser: "operator", tenant: "demo" }), async () => Response.json({ error: "NOT_FOUND" }, { status: 404 }));
  await assert.rejects(missing.listVideoSources(), (err) => err.status === 404);
  await assert.rejects(missing.uploadVideo({ file, grantId: "grant1", usage: "reference" }), (err) => err.status === 404);
});

test("FE07 免预填省略 labels 自动标注、可选 metadata 子集与禁止传入门店行业", async () => {
  const api = createApiClient(() => ({ mock: true, devUser: "operator", tenant: "auto-demo" }));
  const staged = await stageMockVideo(api, { grantId: "grant-manual-prod", usage: "production", seed: 41 });
  const { data: video, status } = await api.intakeVideo({
    intake: "manual_import",
    sourceRef: staged.sourceRef,
    grantId: "grant-manual-prod",
    usage: "production",
    metadata: { title: "门店实拍", subtitles: "欢迎光临" },
  });
  assert.equal(status, 201);
  assert.deepEqual(video.labels, a4Examples.unknown.labels);
  assert.equal(evaluateVideoProductionGate(video, { shop: { tenant: "auto-demo", category: "hotpot", tagId: hotpotPair().tagId } }).allowed, false);
  assert.throws(() => api.intakeVideo({
    intake: "manual_import", sourceRef: staged.sourceRef, grantId: "grant-manual-prod", usage: "production", metadata: {},
  }), /metadata/);
});

test("FE07 纠错与复核幂等键：网络失败重试复用原键同体且历史只增一次，改内容/身份/目标换键，同键异体 409", async () => {
  let user = "operator";
  const api = createApiClient(() => ({ mock: true, devUser: user, tenant: "idem-demo" }));
  const staged = await stageMockVideo(api, { grantId: "grant-manual-ref", usage: "reference", seed: 42 });
  const video = (await api.intakeVideo({
    intake: "manual_import", sourceRef: staged.sourceRef, grantId: "grant-manual-ref", usage: "reference",
    labels: { ...intakeExamples.manual.labels, industries: [hotpotPair()] },
  })).data;

  let networkDown = true;
  const keys = [];
  const flakyFetch = async (path, init) => {
    keys.push(init.headers.get("Idempotency-Key"));
    if (networkDown) {
      networkDown = false;
      throw new TypeError("connection reset");
    }
    return createMockFetchShared(path, init);
  };
  const { createMockFetch } = await import("../src/mock.js");
  const createMockFetchShared = createMockFetch();
  const retryClient = createApiClient(() => ({ mock: false, devUser: user, tenant: "idem-demo" }), flakyFetch);
  const idem = createIdempotentAction("correct", () => [user, video.videoId]);
  const body = { expectedRevision: 1, reason: "verified signage", labels: { ...intakeExamples.manual.labels, industries: [hotpotPair()] } };
  const first = idem.prepare(body);
  await assert.rejects(retryClient.correctVideo(video.videoId, first.body, { idempotencyKey: first.key }), (err) => err.kind === "network");
  const retry = idem.prepare(structuredClone(body));
  assert.equal(retry.key, first.key, "同一动作网络重试必须复用原 Idempotency-Key");
  const corrected = (await retryClient.correctVideo(video.videoId, retry.body, { idempotencyKey: retry.key })).data;
  assert.equal(corrected.revision, 2);
  assert.equal(corrected.history.length, 1);

  const changed = idem.prepare({ ...body, reason: "updated reason" });
  assert.notEqual(changed.key, first.key, "修改内容必须生成新键");
  await assert.rejects(api.correctVideo(video.videoId, { ...body, reason: "changed body" }, { idempotencyKey: first.key }), (err) => err.status === 409);
  const replayed = await api.correctVideo(video.videoId, body, { idempotencyKey: first.key });
  assert.equal(replayed.data.revision, 2);
  assert.equal(replayed.data.history.length, 1, "同键同体重放不得重复追加历史");
  assert.equal(replayed.headers.get("Idempotent-Replay"), "true");
  await assert.rejects(api.correctVideo(video.videoId, { ...body, expectedRevision: 1 }, { idempotencyKey: changed.key }), (err) => err.status === 409);

  user = "reviewer";
  assert.notEqual(idem.prepare(body).key, first.key, "切换身份必须生成新键");
  user = "operator";
  const otherTarget = createIdempotentAction("correct", () => [user, "v_other"]);
  assert.notEqual(otherTarget.prepare(body).key, first.key, "切换目标必须生成新键");
  await assert.rejects(api.correctVideo(video.videoId, body, { idempotencyKey: "   " }), /非空白/);
});

test("FE07 三角色权限门禁：shop_member 禁止来源/上传/入库/纠错/审批/读取，operator 禁审批，reviewer 禁纠错", async () => {
  const operator = createApiClient(() => ({ mock: true, devUser: "operator", tenant: "roles-demo" }));
  const reviewer = createApiClient(() => ({ mock: true, devUser: "reviewer", tenant: "roles-demo" }));
  const member = createApiClient(() => ({ mock: true, devUser: "shop_member", tenant: "roles-demo" }));
  const file = fakeMp4(43);

  await assert.rejects(member.listVideoSources(), (err) => err.status === 403 && err.code === "FORBIDDEN");
  await assert.rejects(member.uploadVideo({ file, grantId: "grant-manual-prod", usage: "production" }), (err) => err.status === 403);
  await assert.rejects(member.intakeVideo(a4Examples.autoFetch), (err) => err.status === 403);
  await assert.rejects(member.getVideo("v1"), (err) => err.status === 403);

  const staged = await stageMockVideo(operator, { seed: 44 });
  const video = (await operator.intakeVideo({
    intake: "manual_import", sourceRef: staged.sourceRef, grantId: "grant-manual-prod", usage: "production",
    labels: { ...intakeExamples.manual.labels, industries: [hotpotPair()] },
  })).data;
  const correction = { expectedRevision: 1, reason: "ok", labels: video.labels };
  const review = { expectedRevision: 1, decision: "approved", reason: "ok" };

  await assert.rejects(member.correctVideo(video.videoId, correction), (err) => err.status === 403);
  await assert.rejects(member.reviewVideo(video.videoId, review), (err) => err.status === 403);
  await assert.rejects(operator.reviewVideo(video.videoId, review), (err) => err.status === 403, "运营无审批权");
  await assert.rejects(reviewer.correctVideo(video.videoId, correction), (err) => err.status === 403, "复核员无纠错权");
  await assert.rejects(reviewer.uploadVideo({ file, grantId: "grant-manual-prod", usage: "production" }), (err) => err.status === 403);

  assert.equal((await reviewer.getVideo(video.videoId)).data.videoId, video.videoId);
  assert.equal((await reviewer.reviewVideo(video.videoId, review)).data.review, "approved");
  const empty = await createApiClient(() => ({ mock: true, devUser: "operator", tenant: "empty-sources" })).listVideoSources();
  assert.deepEqual(empty.data, { sources: [] });
});

function seedPageVideo(wb, video) {
  wb.state.videos = [video];
  wb.state.selectedId = video.videoId;
  wb.state.matchResult = { status: "matched", matches: [{ videoId: video.videoId, revision: video.revision, templateVersion: "hotpot-classic@1", costMinor: 1500, reasons: ["exact"] }], missingSlots: [] };
  wb.state.matchVideoId = video.videoId;
}

function assertScreenCleared(wb, nodes, videoId, { revoked = true } = {}) {
  assert.equal(wb.state.videos.length, 0, "旧视频卡片已移除");
  assert.equal(wb.state.selectedId, "", "选中 ID 已清空");
  assert.equal(wb.state.matchResult, null, "旧匹配结果已清空");
  assert.equal(wb.state.matchVideoId, "");
  assert.equal(wb.state.revokedIds.has(videoId), revoked, revoked ? "记录撤权墓碑防止迟到回写" : "切角色/切店后墓碑重置并由服务端重查");
  assert.equal(nodes.get("intakeDetailPanel").hidden, true, "详情面板隐藏");
  assert.equal(nodes.get("intakeDetailLabels").children.length, 0, "标签详情 DOM 清空");
  assert.equal(nodes.get("intakeHistoryList").children.length, 0, "版本历史 DOM 清空");
  assert.equal(nodes.get("intakeMatchResult").children.length, 0, "匹配结果 DOM 清空");
}

test("FE07 INT19 回读 403 撤权立即清空旧卡片、详情、历史与匹配结果", async () => {
  const { wb, api, nodes } = await intakePage();
  const video = videoFixture({ videoId: "v_revoke_read", labels: { ...intakeExamples.pending.labels, industries: [hotpotPair()] } });
  seedPageVideo(wb, video);
  wb.render();
  assert.equal(nodes.get("intakeDetailPanel").hidden, false);
  api.getVideo = async () => { throw Object.assign(new Error("forbidden"), { status: 403, code: "FORBIDDEN", path: `/api/videos/${video.videoId}` }); };
  nodes.get("intakeLoadId").value = video.videoId;
  await nodes.get("intakeLoadForm").onsubmit({ preventDefault() {} });
  assertScreenCleared(wb, nodes, video.videoId);
  assert.match(wb.state.status.intake, /403 FORBIDDEN/);
  assert.match(wb.state.status.intake, /禁止生产\/复用\/入批/);
});

test("FE07 INT19 纠错 403 与复核 403 均触发撤权清屏", async () => {
  for (const mode of ["correct", "review"]) {
    const { wb, api, nodes } = await intakePage();
    const video = videoFixture({
      videoId: `v_revoke_${mode}`,
      labels: { ...intakeExamples.pending.labels, industries: [hotpotPair()], confidence: 0.95 },
    });
    seedPageVideo(wb, video);
    nodes.get("intakeCorrectionReason").value = "verify";
    nodes.get("intakeReviewReason").value = "checked";
    const err = Object.assign(new Error("forbidden"), { status: 403, code: "FORBIDDEN" });
    api.getVideo = async () => { throw err; };
    if (mode === "correct") {
      api.correctVideo = async () => { throw err; };
      await nodes.get("intakeCorrectionForm").onsubmit({ preventDefault() {} });
    } else {
      api.reviewVideo = async () => { throw err; };
      await nodes.get("intakeReviewForm").onsubmit({ preventDefault() {} });
    }
    assertScreenCleared(wb, nodes, video.videoId);
  }
});

test("FE07 INT19 403 清屏后丢弃迟到的纠正、复核与匹配响应，匹配命中过滤已撤权视频", async () => {
  const { wb, api, nodes } = await intakePage();
  const video = videoFixture({ videoId: "v_late_revoked", labels: { ...intakeExamples.pending.labels, industries: [hotpotPair()] } });
  seedPageVideo(wb, video);
  const lateCorrect = Promise.withResolvers();
  const lateReview = Promise.withResolvers();
  const lateMatch = Promise.withResolvers();
  api.correctVideo = () => lateCorrect.promise;
  api.reviewVideo = () => lateReview.promise;
  api.matchVideos = () => lateMatch.promise;
  nodes.get("intakeCorrectionReason").value = "inflight";
  nodes.get("intakeReviewReason").value = "inflight";
  nodes.get("intakeMatchChannel").value = "local";
  nodes.get("intakeMatchObjective").value = "visit";
  const c = nodes.get("intakeCorrectionForm").onsubmit({ preventDefault() {} });
  wb.state.selectedId = video.videoId;
  const r = nodes.get("intakeReviewForm").onsubmit({ preventDefault() {} });
  const m = nodes.get("intakeMatchButton").onclick();

  api.getVideo = async () => { throw Object.assign(new Error("revoked"), { status: 403, code: "FORBIDDEN" }); };
  nodes.get("intakeLoadId").value = video.videoId;
  await nodes.get("intakeLoadForm").onsubmit({ preventDefault() {} });
  lateCorrect.resolve({ data: { ...video, revision: 2 } });
  lateReview.resolve({ data: { ...video, review: "approved", revision: 2 } });
  lateMatch.resolve({ data: { status: "matched", matches: [{ videoId: video.videoId, revision: 2, templateVersion: "hotpot-classic@1", costMinor: 1, reasons: ["exact"] }], missingSlots: [] } });
  await Promise.all([c, r, m]);
  assertScreenCleared(wb, nodes, video.videoId);

  wb.state.matchResult = { status: "matched", matches: [{ videoId: video.videoId, revision: 1, templateVersion: "t@1", costMinor: 10, reasons: ["exact"] }], missingSlots: [] };
  wb.render();
  assert.equal(nodes.get("intakeMatchResult").children.length, 1);
  assert.match(nodes.get("intakeMatchResult").children[0].textContent, /均已被撤权或无权访问/);
});

test("FE07 INT19 切换角色与切换门店清空不兼容详情、历史与匹配，无残留", async () => {
  const { wb, nodes } = await intakePage();
  const video = videoFixture({ videoId: "v_switch", labels: { ...intakeExamples.pending.labels, industries: [hotpotPair()] } });
  seedPageVideo(wb, video);
  wb.state.sources = [{ grantId: "grant-manual-prod", intake: "manual_import", usage: "production", expires: 1900000000 }];
  wb.state.staged = a4Examples.uploaded;
  wb.render();
  wb.invalidate();
  assertScreenCleared(wb, nodes, video.videoId, { revoked: false });
  assert.equal(wb.state.sources.length, 0);
  assert.equal(wb.state.staged, null);
});

test("FE07 BE07 角色对齐：editor 匹配 403 仅清匹配不删视频，clerk 来源 403 但可匹配，未知行业显示待纠正", async () => {
  const editor = createApiClient(() => ({ mock: true, devUser: "editor", tenant: "be07-roles" }));
  const clerk = createApiClient(() => ({ mock: true, devUser: "clerk", tenant: "be07-roles" }));
  const shop = (await editor.createShop({ name: "火锅店", category: "hotpot", identity: true })).data;
  const staged = await stageMockVideo(editor, { seed: 51 });
  const video = (await editor.intakeVideo({ intake: "manual_import", sourceRef: staged.sourceRef, grantId: "grant-manual-prod", usage: "production" })).data;
  assert.equal(describeVideoLabels(video.labels, video.review).level, "unknown");
  await assert.rejects(clerk.listVideoSources(), (err) => err.status === 403);
  await assert.rejects(editor.matchVideos({ shopId: shop.id, channel: "local", objective: "visit", assetIds: [] }), (err) => err.status === 403);
  const result = (await clerk.matchVideos({ shopId: shop.id, channel: "local", objective: "visit", assetIds: [] })).data;
  assert.equal(result.status, "no_match");

  const { wb, state, api, nodes } = await intakePage();
  state.shop = { id: shop.id, name: shop.name, tenant: "be07-roles", category: "hotpot", tagId: hotpotPair().tagId };
  seedPageVideo(wb, video);
  api.matchVideos = async () => { throw Object.assign(new Error("forbidden"), { status: 403, code: "FORBIDDEN" }); };
  nodes.get("intakeMatchChannel").value = "local";
  nodes.get("intakeMatchObjective").value = "visit";
  await nodes.get("intakeMatchButton").onclick();
  assert.equal(wb.state.videos.length, 1, "非门店成员匹配 403 不删除运营视频");
  assert.equal(wb.state.matchResult, null);
  assert.equal(wb.state.matchForbidden, true);
  assert.equal(nodes.get("intakeMatchButton").disabled, true);
});

test("FE07 仅角色无审批权但视频仍可读时保留详情并禁用审批，不误清可读数据", async () => {
  const { wb, api, nodes } = await intakePage();
  const video = videoFixture({
    videoId: "v_role_only",
    labels: { ...intakeExamples.pending.labels, industries: [hotpotPair()], confidence: 0.95 },
  });
  seedPageVideo(wb, video);
  nodes.get("intakeReviewReason").value = "operator attempt";
  api.reviewVideo = async () => { throw Object.assign(new Error("forbidden"), { status: 403, code: "FORBIDDEN" }); };
  api.getVideo = async () => ({ data: video, status: 200, mock: true, headers: new Headers() });
  await nodes.get("intakeReviewForm").onsubmit({ preventDefault() {} });
  assert.equal(wb.state.videos.length, 1, "仍可读视频保留");
  assert.equal(wb.state.selectedId, video.videoId);
  assert.equal(wb.state.forbidden.has("review"), true);
  assert.match(wb.state.status.review, /无复核员权限/);
  wb.render();
  assert.equal(nodes.get("intakeReviewSubmit").disabled, true);
});

test("FE07 d7a143f 复核 r3 已写入但 200 响应丢失：页面同键原体重试恢复 r3 且仅一条审批，改内容换键 409 如实提示", async () => {
  const { wb, state, api, nodes } = await intakePage();
  state.settings = { devUser: "reviewer", tenant: "dropped-review", token: "" };
  const editor = createApiClient(() => ({ mock: true, devUser: "editor", tenant: "dropped-review" }));
  const staged = await stageMockVideo(editor, { grantId: "grant-manual-prod", usage: "production", seed: 61 });
  let video = (await editor.intakeVideo({
    intake: "manual_import", sourceRef: staged.sourceRef, grantId: "grant-manual-prod", usage: "production",
    labels: { ...intakeExamples.manual.labels, industries: [hotpotPair()], confidence: 0.95 },
  })).data;
  video = (await editor.correctVideo(video.videoId, {
    expectedRevision: 1, reason: "verify", labels: { ...video.labels, sellingPoints: ["quiet", "spacious"] },
  })).data;
  assert.equal(video.revision, 2);
  seedPageVideo(wb, video);
  nodes.get("intakeReviewDecision").value = "approved";
  nodes.get("intakeReviewReason").value = "checked frames";

  const { createMockFetch } = await import("../src/mock.js");
  const backendFetch = createMockFetch();
  const seenKeys = [];
  let dropNextResponse = true;
  const realReviewVideo = api.reviewVideo.bind(api);
  api.reviewVideo = async (videoId, body, options = {}) => {
    seenKeys.push(options.idempotencyKey);
    const response = await backendFetch(`/api/videos/${videoId}/reviews`, {
      method: "POST",
      headers: { "X-Dev-User": "reviewer", "X-Dev-Tenant": "dropped-review", "Content-Type": "application/json", "Idempotency-Key": options.idempotencyKey },
      body: JSON.stringify(body),
    });
    if (dropNextResponse) {
      dropNextResponse = false;
      assert.equal(response.status, 200, "服务端已提交 r3");
      throw new ApiError("响应在返回页面前丢失", { kind: "network", path: `/api/videos/${videoId}/reviews` });
    }
    return realReviewVideo(videoId, body, options);
  };

  await nodes.get("intakeReviewForm").onsubmit({ preventDefault() {} });
  assert.equal(wb.state.videos[0].revision, 2, "丢包后页面仍持旧修订 r2");
  assert.match(wb.state.status.review, /复用原幂等键恢复结果/);

  await nodes.get("intakeReviewForm").onsubmit({ preventDefault() {} });
  assert.equal(seenKeys.length, 2);
  assert.equal(seenKeys[0], seenKeys[1], "同一身份/视频/修订/内容重试必须复用原 Idempotency-Key");
  assert.equal(wb.state.videos[0].revision, 3, "重试恢复展示 r3");
  assert.equal(wb.state.videos[0].review, "approved");
  assert.equal(wb.state.videos[0].history.filter((e) => e.action === "approved").length, 1, "审批历史仅一条");
  assert.match(wb.state.status.review, /同键同体重放成功：返回原 r3 快照，历史未重复追加/);

  const serverVideo = (await editor.getVideo(video.videoId)).data;
  assert.equal(serverVideo.history.length, 2, "服务端历史为 1 次纠正 + 1 次审批");

  nodes.get("intakeReviewReason").value = "changed mind";
  await nodes.get("intakeReviewForm").onsubmit({ preventDefault() {} });
  assert.equal(seenKeys.length, 2, "审批门禁拦截非 pending 重复审批，不发送伪造成功");
  const freshAction = createIdempotentAction("review", () => ["reviewer", video.videoId]);
  const staleNewKey = freshAction.prepare({ expectedRevision: 2, decision: "approved", reason: "changed mind" });
  assert.notEqual(staleNewKey.key, seenKeys[0], "修改内容后必须换新键");
  await assert.rejects(api.reviewVideo(video.videoId, staleNewKey.body, { idempotencyKey: staleNewKey.key }), (err) => err.status === 409);
});

test("FE07 d7a143f 页面级复核丢包后修改理由触发新键，服务端 409 如实展示不伪装成功", async () => {
  const { wb, state, api, nodes } = await intakePage();
  state.settings = { devUser: "reviewer", tenant: "dropped-edit", token: "" };
  const editor = createApiClient(() => ({ mock: true, devUser: "editor", tenant: "dropped-edit" }));
  const staged = await stageMockVideo(editor, { grantId: "grant-manual-prod", usage: "production", seed: 62 });
  const video = (await editor.intakeVideo({
    intake: "manual_import", sourceRef: staged.sourceRef, grantId: "grant-manual-prod", usage: "production",
    labels: { ...intakeExamples.manual.labels, industries: [hotpotPair()], confidence: 0.95 },
  })).data;
  seedPageVideo(wb, video);
  nodes.get("intakeReviewDecision").value = "approved";
  nodes.get("intakeReviewReason").value = "first reason";

  const { createMockFetch } = await import("../src/mock.js");
  const backendFetch = createMockFetch();
  let drop = true;
  api.reviewVideo = async (videoId, body, options = {}) => {
    const response = await backendFetch(`/api/videos/${videoId}/reviews`, {
      method: "POST",
      headers: { "X-Dev-User": "reviewer", "X-Dev-Tenant": "dropped-edit", "Content-Type": "application/json", "Idempotency-Key": options.idempotencyKey },
      body: JSON.stringify(body),
    });
    if (drop) {
      drop = false;
      throw new ApiError("dropped", { kind: "network" });
    }
    const payload = await response.json();
    if (!response.ok) throw Object.assign(new ApiError(`HTTP ${response.status}`, { kind: "http" }), { status: response.status, code: payload.error });
    return { data: payload, status: response.status, headers: response.headers, mock: true };
  };

  await nodes.get("intakeReviewForm").onsubmit({ preventDefault() {} });
  assert.equal(wb.state.videos[0].revision, 1);
  nodes.get("intakeReviewReason").value = "edited after drop";
  await nodes.get("intakeReviewForm").onsubmit({ preventDefault() {} });
  assert.equal(wb.state.videos[0].revision, 1, "409 不得伪装为 r2 成功");
  assert.match(wb.state.status.review, /409 CONFLICT/);
  assert.equal((await editor.getVideo(video.videoId)).data.history.length, 1, "服务端仍仅一条审批历史");
});

test("FE07 d7a143f 纠错 r2 已写入但响应丢失：同键原体重试恢复 r2 且仅一条纠正历史", async () => {
  const { wb, state, api, nodes } = await intakePage();
  state.settings = { devUser: "editor", tenant: "dropped-correct", token: "" };
  const editor = createApiClient(() => ({ mock: true, devUser: "editor", tenant: "dropped-correct" }));
  const staged = await stageMockVideo(editor, { grantId: "grant-manual-prod", usage: "production", seed: 63 });
  const video = (await editor.intakeVideo({
    intake: "manual_import", sourceRef: staged.sourceRef, grantId: "grant-manual-prod", usage: "production",
  })).data;
  seedPageVideo(wb, video);
  wb.state.correctionPairs = [hotpotPair()];
  for (const id of ["intakeCorrScenes", "intakeCorrSellingPoints", "intakeCorrShots", "intakeCorrReplaceableTypes"]) nodes.get(id).value = "";
  nodes.get("intakeCorrEvidence").value = "frame:0";
  nodes.get("intakeCorrConfidence").value = "0.92";
  nodes.get("intakeCorrectionReason").value = "verified signage";

  const { createMockFetch } = await import("../src/mock.js");
  const backendFetch = createMockFetch();
  const keys = [];
  let drop = true;
  api.correctVideo = async (videoId, body, options = {}) => {
    keys.push(options.idempotencyKey);
    const response = await backendFetch(`/api/videos/${videoId}/corrections`, {
      method: "POST",
      headers: { "X-Dev-User": "editor", "X-Dev-Tenant": "dropped-correct", "Content-Type": "application/json", "Idempotency-Key": options.idempotencyKey },
      body: JSON.stringify(body),
    });
    if (drop) {
      drop = false;
      throw new ApiError("dropped", { kind: "network" });
    }
    return { data: await response.json(), status: response.status, headers: response.headers, mock: true };
  };

  await nodes.get("intakeCorrectionForm").onsubmit({ preventDefault() {} });
  assert.equal(wb.state.videos[0].revision, 1);
  await nodes.get("intakeCorrectionForm").onsubmit({ preventDefault() {} });
  assert.equal(keys[0], keys[1]);
  assert.equal(wb.state.videos[0].revision, 2);
  assert.equal(wb.state.videos[0].history.length, 1);
  assert.match(wb.state.status.correct, /同键同体重放成功：返回原 r2 快照，历史未重复追加/);
});
