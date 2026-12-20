"""ShopFlow FE02 本地静态服务器与可选合成契约接口（仅 Python 标准库）。

用法：
  python -B apps/web/tests/serve.py                 # 仅静态资源（127.0.0.1:8765）
  python -B apps/web/tests/serve.py --mock-api      # 静态资源 + 本地合成 /api/shops 与 /v1/*
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import mimetypes
import re
import struct
import sys
import threading
import time
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

WEB_ROOT = Path(__file__).resolve().parents[1]

SAMPLE_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
    validate=True,
)


class BitWriter:
    def __init__(self) -> None:
        self.bits: list[int] = []

    def bit(self, value: int) -> None:
        self.bits.append(1 if value else 0)

    def bits_u(self, value: int, count: int) -> None:
        for shift in range(count - 1, -1, -1):
            self.bit((value >> shift) & 1)

    def ue(self, value: int) -> None:
        code = value + 1
        width = code.bit_length()
        self.bits.extend([0] * (width - 1))
        self.bits_u(code, width)

    def se(self, value: int) -> None:
        self.ue(-2 * value if value <= 0 else 2 * value - 1)

    def align_zero(self) -> None:
        while len(self.bits) % 8:
            self.bit(0)

    def rbsp_trailing(self) -> None:
        self.bit(1)
        self.align_zero()

    def to_bytes(self) -> bytes:
        assert len(self.bits) % 8 == 0
        out = bytearray()
        for i in range(0, len(self.bits), 8):
            byte = 0
            for bit in self.bits[i : i + 8]:
                byte = (byte << 1) | bit
            out.append(byte)
        return bytes(out)


def escape_rbsp(data: bytes) -> bytes:
    out = bytearray()
    zeros = 0
    for byte in data:
        if zeros >= 2 and byte <= 0x03:
            out.append(0x03)
            zeros = 0
        out.append(byte)
        zeros = zeros + 1 if byte == 0 else 0
    return bytes(out)


def box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def full_box(kind: bytes, version: int, flags: int, payload: bytes) -> bytes:
    return box(kind, bytes([version]) + (flags & 0xFFFFFF).to_bytes(3, "big") + payload)


def build_synthetic_mp4(width_mbs: int = 20, height_mbs: int = 12, fps: int = 25, seconds: int = 1) -> bytes:
    """生成纯本地合成的 H.264 Baseline (I_PCM) MP4，用于离线浏览器 <video> 自测。"""
    sps_w = BitWriter()
    sps_w.bits_u(66, 8)
    sps_w.bits_u(0xC0, 8)
    sps_w.bits_u(30, 8)
    sps_w.ue(0)
    sps_w.ue(0)
    sps_w.ue(2)
    sps_w.ue(1)
    sps_w.bit(0)
    sps_w.ue(width_mbs - 1)
    sps_w.ue(height_mbs - 1)
    sps_w.bit(1)
    sps_w.bit(1)
    sps_w.bit(0)
    sps_w.bit(0)
    sps_w.rbsp_trailing()
    sps = b"\x67" + escape_rbsp(sps_w.to_bytes())

    pps_w = BitWriter()
    pps_w.ue(0)
    pps_w.ue(0)
    pps_w.bit(0)
    pps_w.bit(0)
    pps_w.ue(0)
    pps_w.ue(0)
    pps_w.ue(0)
    pps_w.bit(0)
    pps_w.bits_u(0, 2)
    pps_w.se(0)
    pps_w.se(0)
    pps_w.se(0)
    pps_w.bit(0)
    pps_w.bit(0)
    pps_w.bit(0)
    pps_w.rbsp_trailing()
    pps = b"\x68" + escape_rbsp(pps_w.to_bytes())

    width, height = width_mbs * 16, height_mbs * 16
    frames = fps * seconds
    samples = []

    for frame_index in range(frames):
        w = BitWriter()
        w.ue(0)
        w.ue(7)
        w.ue(0)
        w.bits_u(frame_index % 16, 4)
        w.ue(frame_index)
        w.se(0)
        for mb_index in range(width_mbs * height_mbs):
            shade = 0xA0 + ((mb_index // width_mbs) % 4) * 0x10
            w.ue(25)
            w.align_zero()
            y_block = bytes([shade]) * 256
            cb_block = bytes([0x70]) * 64
            cr_block = bytes([0xB0]) * 64
            w.bits.extend([(byte >> shift) & 1 for byte in y_block for shift in range(7, -1, -1)])
            w.bits.extend([(byte >> shift) & 1 for byte in cb_block for shift in range(7, -1, -1)])
            w.bits.extend([(byte >> shift) & 1 for byte in cr_block for shift in range(7, -1, -1)])
        w.rbsp_trailing()
        idr = b"\x65" + escape_rbsp(w.to_bytes())
        samples.append(struct.pack(">I", len(idr)) + idr)

    ftyp = box(b"ftyp", b"isom" + struct.pack(">I", 0x200) + b"isomiso2mp41avc1")
    mdat = box(b"mdat", b"".join(samples))
    chunk_offset = len(ftyp) + 8

    avcc = box(
        b"avcC",
        bytes([1, 66, 0xC0, 30, 0xFF, 0xE1])
        + struct.pack(">H", len(sps))
        + sps
        + bytes([1])
        + struct.pack(">H", len(pps))
        + pps,
    )
    compressor = b"Synthetic I_PCM"
    avc1 = box(
        b"avc1",
        b"\x00" * 6
        + struct.pack(">H", 1)
        + b"\x00" * 16
        + struct.pack(">HH", width, height)
        + struct.pack(">II", 0x00480000, 0x00480000)
        + b"\x00" * 4
        + struct.pack(">H", 1)
        + bytes([len(compressor)])
        + compressor.ljust(31, b"\x00")
        + struct.pack(">Hh", 0x0018, -1)
        + avcc,
    )
    stsd = full_box(b"stsd", 0, 0, struct.pack(">I", 1) + avc1)
    stts = full_box(b"stts", 0, 0, struct.pack(">III", 1, frames, 1000))
    stsc = full_box(b"stsc", 0, 0, struct.pack(">IIII", 1, 1, frames, 1))
    stsz = full_box(b"stsz", 0, 0, struct.pack(">II", 0, frames) + b"".join(struct.pack(">I", len(s)) for s in samples))
    stco = full_box(b"stco", 0, 0, struct.pack(">II", 1, chunk_offset))
    stbl = box(b"stbl", stsd + stts + stsc + stsz + stco)
    dinf = box(b"dinf", full_box(b"dref", 0, 0, struct.pack(">I", 1) + full_box(b"url ", 0, 1, b"")))
    vmhd = full_box(b"vmhd", 0, 1, struct.pack(">HHHH", 0, 0, 0, 0))
    minf = box(b"minf", vmhd + dinf + stbl)
    mdhd = full_box(b"mdhd", 0, 0, struct.pack(">IIIIHH", 0, 0, 25000, frames * 1000, 0x55C4, 0))
    hdlr = full_box(b"hdlr", 0, 0, struct.pack(">I4s", 0, b"vide") + b"\x00" * 12 + b"SyntheticVideo\x00")
    mdia = box(b"mdia", mdhd + hdlr + minf)

    matrix = struct.pack(">9I", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000)
    tkhd = full_box(
        b"tkhd",
        0,
        7,
        struct.pack(">IIIII", 0, 0, 1, 0, seconds * 1000)
        + b"\x00" * 8
        + struct.pack(">hhhh", 0, 0, 0, 0)
        + matrix
        + struct.pack(">II", width << 16, height << 16),
    )
    trak = box(b"trak", tkhd + mdia)
    mvhd = full_box(
        b"mvhd",
        0,
        0,
        struct.pack(">IIII", 1000, seconds * 1000, 0x00010000, 0x0100)
        + b"\x00" * 10
        + matrix
        + b"\x00" * 24
        + struct.pack(">I", 2),
    )
    moov = box(b"moov", mvhd + trak)
    return ftyp + mdat + moov


def trace_id() -> str:
    return f"tr-{uuid.uuid4().hex[:12]}"


class SyntheticBackend:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.shops: dict[str, dict] = {}
        self.assets: dict[tuple[str, str, str], dict] = {}
        self.idempotency: dict[tuple[str, str, str, str], tuple[str, int, dict]] = {}
        self.revisions: dict[tuple[str, str, str], dict] = {}
        self.playbacks: dict[str, dict] = {}
        self.mp4 = build_synthetic_mp4()

    def error(self, status: int, code: str, retryable: bool = False) -> tuple[int, dict]:
        return status, {"trace": trace_id(), "code": code, "retryable": retryable}

    def check_idempotency(self, tenant: str, store: str, op: str, key: str, body: dict):
        if not key:
            return self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "INVALID")
        digest = hashlib.sha256(
            json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest()
        cache_key = (tenant, store, op, key)
        if cache_key in self.idempotency:
            saved_digest, status, payload = self.idempotency[cache_key]
            if saved_digest != digest:
                return self.error(HTTPStatus.CONFLICT, "CONFLICT")
            return status, payload
        return None

    def save_idempotency(self, tenant: str, store: str, op: str, key: str, body: dict, status: int, payload: dict):
        digest = hashlib.sha256(
            json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest()
        self.idempotency[(tenant, store, op, key)] = (digest, status, payload)

    def catalog(self, photos: list[tuple[str, str]]) -> list[dict]:
        def slot(name: str, category: str, start: int, end: int, required: bool, reason: str = "") -> dict:
            candidates = [digest for digest, cat in photos if cat == category]
            missing = "" if candidates else (reason or f"缺：{name}")
            return {
                "slot": name,
                "startMs": start,
                "endMs": end,
                "required": required,
                "available": True,
                "missingReason": missing,
                "candidates": candidates,
            }

        return [
            {
                "originalId": "ad-hotpot-01",
                "originalVersion": 1,
                "sourceHash": hashlib.sha256(b"synthetic-original-01").hexdigest(),
                "templateVersion": "hotpot-feast@1",
                "reason": "菜品与招牌槽位匹配火锅行业",
                "original": "/media/ad-hotpot-01",
                "slots": [
                    slot("dish", "dish", 0, 400, True, "缺：菜品商品照"),
                    slot("signboard", "signboard", 400, 700, True, "缺：门店招牌照"),
                    slot("logo", "logo", 700, 1000, False, "可选：未上传 Logo/二维码"),
                ],
            },
            {
                "originalId": "ad-hotpot-02",
                "originalVersion": 2,
                "sourceHash": hashlib.sha256(b"synthetic-original-02").hexdigest(),
                "templateVersion": "hotpot-staff@2",
                "reason": "人物出镜模板（未提供原片视频）",
                "original": "",
                "slots": [
                    slot("person", "person", 0, 500, True, "缺：人物出镜照（需已取得出镜同意）"),
                    slot("dish", "dish", 500, 1000, True, "缺：菜品商品照"),
                ],
            },
        ]

    def handle(self, method: str, path: str, headers, raw_body: bytes):
        parsed = urlparse(path)
        route = parsed.path
        query = parse_qs(parsed.query)
        auth = headers.get("Authorization", "")
        if auth == "Bearer expired":
            return (*self.error(HTTPStatus.UNAUTHORIZED, "LOGIN"), False)

        def json_body():
            try:
                data = json.loads(raw_body.decode("utf-8") or "{}")
                return data if isinstance(data, dict) else None
            except (UnicodeDecodeError, json.JSONDecodeError):
                return None

        with self.lock:
            if method == "POST" and route == "/api/shops":
                body = json_body()
                if not body or not isinstance(body.get("name"), str) or not body["name"].strip():
                    return (*self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "INVALID"), False)
                if body.get("category") != "hotpot" or set(body) - {"name", "category"}:
                    return (*self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "INVALID"), False)
                shop = {"id": f"shop-{uuid.uuid4().hex[:8]}", "name": body["name"].strip(), "category": "hotpot"}
                self.shops[shop["id"]] = shop
                return HTTPStatus.OK, shop, False

            shop_match = re.fullmatch(r"/api/shops/([^/]+)", route)
            if method == "GET" and shop_match:
                shop = self.shops.get(shop_match.group(1))
                if not shop:
                    return (*self.error(HTTPStatus.NOT_FOUND, "NOT_FOUND"), False)
                return HTTPStatus.OK, shop, False

            media_match = re.fullmatch(r"/media/([^/]+)", route)
            if method == "GET" and media_match:
                if query.get("fail") == "503":
                    return (*self.error(HTTPStatus.SERVICE_UNAVAILABLE, "BUSY", True), True)
                if media_match.group(1) == "ad-hotpot-01":
                    return HTTPStatus.OK, self.mp4, True
                return (*self.error(HTTPStatus.NOT_FOUND, "NOT_FOUND"), False)

            if method != "POST" or not route.startswith("/v1/"):
                return (*self.error(HTTPStatus.NOT_FOUND, "NOT_FOUND"), False)

            key = headers.get("Idempotency-Key", "")
            op = route[4:]

            if op == "upload":
                content_type = headers.get("Content-Type", "")
                if "multipart/form-data" not in content_type:
                    return (*self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "INVALID"), False)
                boundary_match = re.search(r"boundary=([^;]+)", content_type)
                if not boundary_match:
                    return (*self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "INVALID"), False)
                boundary = boundary_match.group(1).strip().strip('"').encode()
                fields: dict[str, str] = {}
                file_bytes = b""
                file_name = ""
                for chunk in raw_body.split(b"--" + boundary):
                    chunk = chunk.strip(b"\r\n")
                    if not chunk or chunk == b"--" or b"\r\n\r\n" not in chunk:
                        continue
                    raw_headers, payload = chunk.split(b"\r\n\r\n", 1)
                    disposition = raw_headers.decode("utf-8", "replace")
                    name_match = re.search(r'name="([^"]+)"', disposition)
                    if not name_match:
                        continue
                    name = name_match.group(1)
                    file_match = re.search(r'filename="([^"]*)"', disposition)
                    if file_match is not None or name == "file":
                        file_bytes = payload
                        file_name = file_match.group(1) if file_match else "upload.bin"
                    else:
                        fields[name] = payload.decode("utf-8")
                required = {"tenant", "store", "grant", "expiresMs", "sha256", "size"}
                if set(fields) != required or not file_bytes:
                    return (*self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "INVALID"), False)
                tenant, store = fields["tenant"], fields["store"]
                if not tenant or not store or not fields["grant"]:
                    return (*self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "INVALID"), False)
                if store not in self.shops:
                    return (*self.error(HTTPStatus.FORBIDDEN, "DENIED"), False)
                if file_name.endswith(".txt") or fields["grant"] == "reject-grant":
                    return (*self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "INVALID"), False)
                try:
                    size = int(fields["size"])
                    expires = int(fields["expiresMs"])
                except ValueError:
                    return (*self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "INVALID"), False)
                if size <= 0 or size != len(file_bytes) or size > 20 * 1024 * 1024 or expires <= int(time.time() * 1000):
                    return (*self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "INVALID"), False)
                if not (file_bytes.startswith(b"\x89PNG\r\n\x1a\n") or file_bytes.startswith(b"\xff\xd8\xff")):
                    return (*self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "INVALID"), False)
                digest = hashlib.sha256(file_bytes).hexdigest()
                if digest != fields["sha256"]:
                    return (*self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "INVALID"), False)
                idem_body = {**fields, "file": digest, "fileName": file_name}
                idem = self.check_idempotency(tenant, store, op, key, idem_body)
                if idem:
                    return (*idem, False)
                lowered = file_name.lower()
                category = "other"
                for cat, words in [
                    ("signboard", ("signboard", "sign", "招牌")),
                    ("dish", ("dish", "food", "菜品", "pot")),
                    ("person", ("person", "staff", "人物")),
                    ("logo", ("logo", "qr", "二维码")),
                    ("storefront", ("storefront", "hall", "店面")),
                ]:
                    if any(word in lowered for word in words):
                        category = cat
                        break
                self.assets[(tenant, store, digest)] = {
                    "size": size,
                    "grant": fields["grant"],
                    "expiresMs": expires,
                    "category": category,
                }
                payload = {"trace": trace_id(), "assetHash": digest}
                if fields["grant"] == "warn-grant":
                    payload["validation"] = {
                        "status": "warning",
                        "warnings": ["合成测试警告：未关联门店招牌授权书编号"],
                    }
                self.save_idempotency(tenant, store, op, key, idem_body, 200, payload)
                return HTTPStatus.OK, payload, False

            body = json_body()
            if body is None or not isinstance(body.get("tenant"), str) or not isinstance(body.get("store"), str):
                return (*self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "INVALID"), False)
            tenant, store = body["tenant"], body["store"]
            if store not in self.shops:
                return (*self.error(HTTPStatus.FORBIDDEN, "DENIED"), False)
            idem = self.check_idempotency(tenant, store, op, key, body)
            if idem:
                return (*idem, False)

            if op == "recommend":
                photos = body.get("photos")
                if (
                    set(body) != {"tenant", "store", "photos", "industry"}
                    or not isinstance(photos, list)
                    or not photos
                    or not all(isinstance(h, str) and (tenant, store, h) in self.assets for h in photos)
                    or body.get("industry") != "火锅"
                ):
                    return (*self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "INVALID"), False)
                matches = self.catalog([(h, self.assets[(tenant, store, h)]["category"]) for h in photos])
                if query.get("empty") == "1":
                    matches = []
                payload = {"trace": trace_id(), "matches": matches}
                self.save_idempotency(tenant, store, op, key, body, 200, payload)
                return HTTPStatus.OK, payload, False

            if op in ("preview", "playback", "confirm"):
                store_assets = [
                    (digest, meta["category"])
                    for (t, s, digest), meta in self.assets.items()
                    if t == tenant and s == store
                ]
                template = next(
                    (m for m in self.catalog(store_assets) if m["originalId"] == body.get("originalId")),
                    None,
                )
                if not template or body.get("templateVersion") != template["templateVersion"]:
                    return (*self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "INVALID"), False)
                if body.get("sourceHash") != template["sourceHash"] or body.get("originalVersion") != template["originalVersion"]:
                    return (*self.error(HTTPStatus.CONFLICT, "CONFLICT"), False)
                item = body.get("item")
                if not isinstance(item, str) or not item:
                    return (*self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "INVALID"), False)
                rev_key = (tenant, store, item)
                current = self.revisions.get(rev_key)

                if op == "preview":
                    expected = body.get("expectedRevision")
                    bindings = body.get("bindings")
                    if (
                        not isinstance(expected, int)
                        or expected < 0
                        or not isinstance(bindings, list)
                        or not isinstance(body.get("paramsHash"), str)
                        or not body["paramsHash"]
                    ):
                        return (*self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "INVALID"), False)
                    actual = current["revision"] if current else 0
                    if expected != actual:
                        return (*self.error(HTTPStatus.CONFLICT, "CONFLICT"), False)
                    if len({b.get("slot") for b in bindings if isinstance(b, dict)}) != len(bindings):
                        return (*self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "INVALID"), False)
                    missing = []
                    for slot in template["slots"]:
                        bound = next((b for b in bindings if b.get("slot") == slot["slot"]), None)
                        if bound and bound.get("assetHash") not in slot["candidates"]:
                            return (*self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "INVALID"), False)
                        if slot["required"] and (
                            not bound
                            or (tenant, store, bound.get("assetHash")) not in self.assets
                            or not re.fullmatch(r"(0|1|0\.[0-9]+)(,(0|1|0\.[0-9]+)){3}", str(bound.get("crop", "")))
                        ):
                            missing.append(slot["slot"])
                    revision = actual + 1
                    snapshot = {
                        "item": item,
                        "revision": revision,
                        "originalId": template["originalId"],
                        "originalVersion": template["originalVersion"],
                        "sourceHash": template["sourceHash"],
                        "templateVersion": template["templateVersion"],
                        "bindings": bindings,
                        "paramsHash": body["paramsHash"],
                        "sessionId": f"play-{uuid.uuid4().hex[:10]}",
                        "missingSlots": missing,
                        "confirmable": not missing,
                    }
                    self.revisions[rev_key] = snapshot
                    payload = {
                        "trace": trace_id(),
                        "item": item,
                        "revision": revision,
                        "preview": f"/preview/{item}",
                        "sessionId": snapshot["sessionId"],
                        "original": template["original"],
                        "missingSlots": missing,
                        "confirmable": not missing,
                    }
                    self.save_idempotency(tenant, store, op, key, body, 200, payload)
                    return HTTPStatus.OK, payload, False

                if not current or current["revision"] != body.get("revision"):
                    return (*self.error(HTTPStatus.CONFLICT, "CONFLICT"), False)

                if op == "playback":
                    if body.get("sessionId") != current["sessionId"]:
                        return (*self.error(HTTPStatus.FORBIDDEN, "DENIED"), False)
                    event = f"evt-{uuid.uuid4().hex[:10]}"
                    self.playbacks[event] = {
                        "revision": current["revision"],
                        "sessionId": current["sessionId"],
                        "expiresMs": int(time.time() * 1000) + 300_000,
                        "used": False,
                    }
                    payload = {"trace": trace_id(), "playbackEvent": event, "expiresMs": self.playbacks[event]["expiresMs"]}
                    self.save_idempotency(tenant, store, op, key, body, 200, payload)
                    return HTTPStatus.OK, payload, False

                if not current["confirmable"]:
                    return (*self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "INVALID"), False)
                for field in ("originalId", "originalVersion", "sourceHash", "templateVersion", "bindings", "paramsHash"):
                    if body.get(field) != current[field]:
                        return (*self.error(HTTPStatus.CONFLICT, "CONFLICT"), False)
                event = body.get("playbackEvent")
                token = self.playbacks.get(event)
                if not token or token["used"] or token["revision"] != current["revision"] or token["expiresMs"] <= int(time.time() * 1000):
                    return (*self.error(HTTPStatus.FORBIDDEN, "DENIED"), False)
                token["used"] = True
                payload = {"trace": trace_id(), "confirmation": f"cfm-{uuid.uuid4().hex[:10]}"}
                self.save_idempotency(tenant, store, op, key, body, 200, payload)
                return HTTPStatus.OK, payload, False

            return (*self.error(HTTPStatus.NOT_FOUND, "NOT_FOUND"), False)


def make_handler(backend: SyntheticBackend | None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "ShopFlowFE02/1.0"

        def log_message(self, fmt: str, *args) -> None:
            print(f"[{self.log_date_time_string()}] {fmt % args}")

        def _send(self, status: int, body: bytes, content_type: str, mock: bool = False, head_only: bool = False):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if mock:
                self.send_header("X-ShopFlow-Mock", "1")
            self.end_headers()
            if not head_only:
                self.wfile.write(body)

        def _send_json(self, status: int, payload: dict, mock: bool = False):
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send(status, data, "application/json; charset=utf-8", mock=mock)

        def _handle_api(self, head_only: bool = False):
            length = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(length) if length > 0 and not head_only else b""
            status, payload, _ = backend.handle(self.command, self.path, self.headers, raw)
            if isinstance(payload, bytes):
                self._send(status, payload, "video/mp4", mock=True, head_only=head_only)
            else:
                self._send_json(status, payload, mock=True)

        def _serve_static(self, head_only: bool = False):
            route = urlparse(self.path).path
            if route == "/":
                route = "/index.html"
            candidate = (WEB_ROOT / route.lstrip("/")).resolve()
            if WEB_ROOT not in candidate.parents and candidate != WEB_ROOT:
                self._send_json(HTTPStatus.FORBIDDEN, {"trace": trace_id(), "code": "DENIED", "retryable": False})
                return
            if not candidate.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"trace": trace_id(), "code": "NOT_FOUND", "retryable": False})
                return
            mime = mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
            if mime.startswith("text/") or mime in ("application/javascript", "application/json"):
                mime += "; charset=utf-8"
            self._send(HTTPStatus.OK, candidate.read_bytes(), mime, head_only=head_only)

        def do_GET(self):
            if backend and (self.path.startswith("/api/") or self.path.startswith("/v1/") or self.path.startswith("/media/")):
                self._handle_api()
            else:
                self._serve_static()

        def do_HEAD(self):
            if backend and (self.path.startswith("/api/") or self.path.startswith("/v1/") or self.path.startswith("/media/")):
                self._handle_api(head_only=True)
            else:
                self._serve_static(head_only=True)

        def do_POST(self):
            if backend:
                self._handle_api()
            else:
                self._send_json(
                    HTTPStatus.NOT_IMPLEMENTED,
                    {"trace": trace_id(), "code": "STATIC_ONLY", "retryable": False},
                )

    return Handler


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--mock-api", action="store_true", help="启用内存合成 /api/shops 与 /v1/* 契约接口")
    args = parser.parse_args()
    backend = SyntheticBackend() if args.mock_api else None
    server = ThreadingHTTPServer((args.host, args.port), make_handler(backend))
    mode = "静态资源 + 本地合成契约接口" if backend else "仅静态资源（未启用合成接口）"
    print(f"Serving {WEB_ROOT} at http://{args.host}:{args.port} ({mode})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
