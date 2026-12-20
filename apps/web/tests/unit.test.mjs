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

test("SHA-256 与 Node crypto 在多种长度下一致，且命中契约 PNG 摘要", () => {
  const png = Buffer.from(exampleOf("upload", "request").file, "base64");
  assert.equal(sha256Bytes(png), "431ced6916a2a21a156e38701afe55bbd7f88969fbbfc56d7fe099d47f265460");
  assert.equal(sha256Bytes(png), nodeSha256(png));
  assert.equal(sha256Text(""), nodeSha256(Buffer.alloc(0)));
  assert.equal(sha256Text("abc"), nodeSha256(Buffer.from("abc")));
  for (const size of [55, 56, 57, 63, 64, 65, 119, 128, 129, 65536, 1048576]) {
    const buf = Buffer.alloc(size, 0x61);
    assert.equal(sha256Bytes(buf), nodeSha256(buf), `length=${size}`);
  }
});

test("canonicalJson 与 computeParamsHash 不受对象键顺序影响", () => {
  const a = { b: 2, a: { y: [1, { k: "v", j: true }], x: "中文" } };
  const b = { a: { x: "中文", y: [1, { j: true, k: "v" }] }, b: 2 };
  assert.equal(canonicalJson(a), canonicalJson(b));
  assert.equal(computeParamsHash(a), computeParamsHash(b));
  assert.notEqual(computeParamsHash(a), computeParamsHash({ ...b, b: 3 }));
});

test("契约解析：门店、上传、推荐、预览、播放、确认官方示例均可解析", () => {
  const shop = parseShop({ id: "shop-1", name: "江城老火锅", category: "hotpot" });
  assert.deepEqual(shop, { id: "shop-1", name: "江城老火锅", category: "hotpot" });
  assert.throws(() => parseShop({ name: "缺 id" }), /id 或 name/);
  assert.equal(toIndustry("hotpot"), "火锅");

  const upload = parseUploadResponse(exampleOf("upload"));
  assert.equal(upload.assetHash, "431ced6916a2a21a156e38701afe55bbd7f88969fbbfc56d7fe099d47f265460");
  assert.equal(upload.validation.status, "passed");

  const warnUpload = parseUploadResponse({
    trace: "tr",
    assetHash: "a",
    validation: { status: "warning", warnings: ["短边偏低"] },
  });
  assert.equal(warnUpload.validation.status, "warning");
  assert.deepEqual(warnUpload.validation.warnings, ["短边偏低"]);

  const recommend = parseRecommendResponse(exampleOf("recommend"));
  assert.equal(recommend.matches.length, 1);
  assert.equal(recommend.matches[0].slots[0].slot, "dish");
  assert.deepEqual(parseRecommendResponse({ trace: "tr", matches: [] }).matches, []);

  const noVideo = parseRecommendResponse({
    trace: "tr",
    matches: [{ ...exampleOf("recommend").matches[0], original: "" }],
  });
  assert.equal(noVideo.matches[0].original, "");
  assert.ok(noVideo.warnings.some((w) => w.includes("original 为空")));

  const preview = parsePreviewResponse(exampleOf("preview"));
  assert.equal(preview.revision, 1);
  assert.equal(preview.confirmable, true);
  assert.throws(() => parsePreviewResponse({ ...exampleOf("preview"), revision: 0 }), ApiError);

  assert.equal(parsePlaybackResponse(exampleOf("playback")).playbackEvent, "evt");
  assert.equal(parseConfirmResponse(exampleOf("confirm")).confirmation, "c");
});

test("裁剪参数同时校验正则与归一化边界", () => {
  assert.equal(isValidCrop("0,0,1,1"), true);
  assert.equal(isValidCrop("0.1,0.2,0.5,0.5"), true);
  assert.equal(isValidCrop("0.6,0.6,0.5,0.5"), false);
  assert.equal(isValidCrop("0,0,0,1"), false);
  assert.equal(isValidCrop("1,0,1,1"), false);
  assert.equal(isValidCrop("oops"), false);
});

test("图片预检：格式、20MiB、4000 万像素与清晰度/横图警告", () => {
  assert.equal(validateImageFileMeta({ type: "image/jpeg", size: 1024, width: 1080, height: 1920 }).ok, true);
  assert.equal(validateImageFileMeta({ type: "image/gif", size: 1024 }).ok, false);
  assert.equal(validateImageFileMeta({ type: "image/png", size: 20 * 1024 * 1024 + 1 }).ok, false);
  assert.equal(validateImageFileMeta({ type: "image/png", size: 1024, width: 8000, height: 6000 }).ok, false);
  const warn = validateImageFileMeta({ type: "image/png", size: 1024, width: 640, height: 360 });
  assert.equal(warn.ok, true);
  assert.equal(warn.warnings.length, 2);
});

const hotpotMatch = {
  originalId: "ad1",
  originalVersion: 1,
  sourceHash: "src",
  templateVersion: "food@1",
  reason: "菜品匹配",
  original: "/media/ad1",
  slots: [
    { slot: "dish", startMs: 0, endMs: 5000, required: true, available: true, missingReason: "", candidates: [] },
    { slot: "signboard", startMs: 5000, endMs: 8000, required: true, available: true, missingReason: "缺：门店招牌照", candidates: [] },
    { slot: "logo", startMs: 8000, endMs: 10000, required: false, available: true, missingReason: "可选 Logo", candidates: [] },
  ],
};

const dishPhoto = { assetHash: "h-dish", category: "dish", name: "dish.png" };
const signPhoto = { assetHash: "h-sign", category: "signboard", name: "signboard.png" };

test("槽位分类推断、候选匹配与缺项原因（区分必选与可选）", () => {
  assert.equal(inferSlotCategory(hotpotMatch.slots[0]), "dish");
  assert.equal(inferSlotCategory(hotpotMatch.slots[1]), "signboard");
  assert.equal(inferSlotCategory({ slot: "qr_code" }), "logo");
  assert.equal(photoMatchesSlot(dishPhoto, hotpotMatch.slots[0]), true);
  assert.equal(photoMatchesSlot(dishPhoto, hotpotMatch.slots[1]), false);

  const onlyDish = evaluateTemplate(hotpotMatch, defaultBindingsForMatch(hotpotMatch, [dishPhoto]), [dishPhoto]);
  assert.equal(onlyDish.slotsReady, false);
  assert.deepEqual(onlyDish.requiredMissing.map((m) => m.label), ["门店招牌"]);
  assert.equal(onlyDish.optionalMissing.length, 1);
  assert.ok(onlyDish.missingText.includes("缺：门店招牌"));
  assert.equal(getSlotOptions(hotpotMatch.slots[1], [dishPhoto]).length, 0);
  assert.equal(getSlotOptions(hotpotMatch.slots[1], [dishPhoto, signPhoto]).length, 1);

  const fullBindings = [
    { slot: "dish", assetHash: "h-dish", crop: "0,0,1,1" },
    { slot: "signboard", assetHash: "h-sign", crop: "0,0,1,1" },
  ];
  const full = evaluateTemplate(hotpotMatch, fullBindings, [dishPhoto, signPhoto]);
  assert.equal(full.slotsReady, true);
  assert.equal(full.optionalMissing.length, 1);

  const badCrop = evaluateTemplate(
    hotpotMatch,
    fullBindings.map((b) => (b.slot === "signboard" ? { ...b, crop: "0.8,0.8,1,1" } : b)),
    [dishPhoto, signPhoto],
  );
  assert.equal(badCrop.slotsReady, false);

  const wrongCategory = evaluateTemplate(
    hotpotMatch,
    [
      { slot: "dish", assetHash: "h-dish", crop: "0,0,1,1" },
      { slot: "signboard", assetHash: "h-dish", crop: "0,0,1,1" },
    ],
    [dishPhoto],
  );
  assert.equal(wrongCategory.slotsReady, false);
});

test("确认拦截：缺必选、快照未刷新、服务端不可确认、缺播放凭证均禁止确认", () => {
  const bindings = [
    { slot: "dish", assetHash: "h-dish", crop: "0,0,1,1" },
    { slot: "signboard", assetHash: "h-sign", crop: "0,0,1,1" },
  ];
  const photos = [dishPhoto, signPhoto];
  const preview = { item: "i", revision: 2, sessionId: "s", confirmable: true, missingSlots: [] };
  const playback = { playbackEvent: "evt", revision: 2, expiresMs: Date.now() + 60000 };

  const base = { shopReady: true, template: hotpotMatch, bindings, photos, preview, playback };
  assert.equal(evaluateConfirmGate(base).allowed, true);
  assert.equal(evaluateConfirmGate({ ...base, shopReady: false }).allowed, false);
  assert.equal(evaluateConfirmGate({ ...base, bindings: [bindings[0]] }).allowed, false);
  assert.equal(evaluateConfirmGate({ ...base, previewDirty: true }).allowed, false);
  assert.equal(
    evaluateConfirmGate({ ...base, preview: { ...preview, confirmable: false, missingSlots: ["signboard"] } }).allowed,
    false,
  );
  assert.equal(evaluateConfirmGate({ ...base, playback: null }).allowed, false);
  assert.equal(evaluateConfirmGate({ ...base, playback: { ...playback, revision: 1 } }).allowed, false);
  assert.equal(evaluateConfirmGate({ ...base, playback: { ...playback, expiresMs: Date.now() - 1 } }).allowed, false);
});

test("API 客户端：请求路径、字段、幂等头、Bearer 与错误映射严格对齐契约", async () => {
  const calls = [];
  const stubFetch = async (url, init) => {
    calls.push({ url, init });
    if (url === "/api/shops") {
      return new Response(JSON.stringify({ id: "s1", name: "测试火锅", category: "hotpot" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    }
    if (url === "/v1/upload") {
      return new Response(JSON.stringify({ trace: "tr", assetHash: "abc" }), {
        status: 200,
        headers: { "content-type": "application/json", "x-shopflow-mock": "1" },
      });
    }
    if (url === "/v1/recommend") {
      return new Response(JSON.stringify({ trace: "tr", code: "INVALID", retryable: false }), {
        status: 422,
        headers: { "content-type": "application/json" },
      });
    }
    if (url === "/v1/preview") {
      return new Response(JSON.stringify({ trace: "tr", code: "BUSY", retryable: true }), {
        status: 503,
        headers: { "content-type": "application/json" },
      });
    }
    return new Response("not json", { status: 200, headers: { "content-type": "application/json" } });
  };

  const client = createApiClient(() => ({ tenant: "t", token: "tok-1" }), stubFetch);
  const shop = await client.createShop({ name: "测试火锅" });
  assert.equal(shop.data.id, "s1");
  assert.deepEqual(JSON.parse(calls[0].init.body), { name: "测试火锅", category: "hotpot" });
  assert.ok(calls[0].init.headers.get("Idempotency-Key"));

  const png = Buffer.from(exampleOf("upload", "request").file, "base64");
  const file = new File([png], "dish.png", { type: "image/png" });
  const uploaded = await client.uploadPhoto({
    tenant: "t",
    store: "s1",
    grant: "g",
    expiresMs: 2000000000000,
    sha256: nodeSha256(png),
    size: png.length,
    file,
    idempotencyKey: "upload-fixed-1",
  });
  assert.equal(uploaded.mock, true);
  const form = calls[1].init.body;
  assert.ok(form instanceof FormData);
  assert.deepEqual([...form.keys()].sort(), ["expiresMs", "file", "grant", "sha256", "size", "store", "tenant"]);
  assert.equal(calls[1].init.headers.get("Idempotency-Key"), "upload-fixed-1");
  assert.equal(calls[1].init.headers.get("Authorization"), "Bearer tok-1");
  assert.equal(calls[1].init.headers.get("Content-Type"), null);

  await assert.rejects(
    client.recommend({ tenant: "t", store: "s1", photos: ["abc"], industry: "火锅", idempotencyKey: "r1" }),
    (err) => err instanceof ApiError && err.status === 422 && err.code === "INVALID" && err.retryable === false,
  );
  assert.deepEqual(JSON.parse(calls[2].init.body), { tenant: "t", store: "s1", photos: ["abc"], industry: "火锅" });

  await assert.rejects(
    client.preview({ tenant: "t", store: "s1" }),
    (err) => err instanceof ApiError && err.status === 503 && err.retryable === true,
  );

  await assert.rejects(client.getShop("s1"), (err) => err instanceof ApiError && err.kind === "contract");

  const networkClient = createApiClient(() => ({}), async () => {
    throw new TypeError("fetch failed");
  });
  await assert.rejects(networkClient.getShop("s1"), (err) => {
    const info = describeApiError(err);
    return err.kind === "network" && info.retryable === true;
  });
});
