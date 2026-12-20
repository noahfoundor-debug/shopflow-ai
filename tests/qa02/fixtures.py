"""In-memory QA02 image payloads. Nothing is written outside the process."""

import base64
import hashlib
import struct
import zlib
from dataclasses import dataclass

# 1x1 JFIF image. QA treats a legal JPEG as bytes that start with FF D8 and end with FF D9.
_JPEG_B64 = (
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wCEAAEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEB"
    "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEB"
    "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQH/wAALCAABAAEBAREA"
    "/8QAFAABAAAAAAAAAAAAAAAAAAAAA//EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8A"
    "f//Z"
)


@dataclass(frozen=True)
class Payload:
    kind: str
    filename: str
    media_type: str
    body: bytes
    decision: str

    @property
    def rejected(self):
        return self.decision == "reject"


def sha256_hex(body):
    return hashlib.sha256(body).hexdigest()


def minimal_jpeg():
    return base64.b64decode(_JPEG_B64)


def minimal_png():
    def chunk(tag, data):
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    signature = bytes.fromhex("89504E470D0A1A0A")
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    scanline = b"\x00\xff\x00\x00"
    return signature + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(scanline)) + chunk(b"IEND", b"")


def legal_jpeg():
    return Payload("jpeg", "shop.jpg", "image/jpeg", minimal_jpeg(), "accept")


def legal_png():
    return Payload("png", "shop.png", "image/png", minimal_png(), "accept")


def illegal_payloads():
    jpeg = minimal_jpeg()
    return [
        Payload("empty", "empty.jpg", "image/jpeg", b"", "reject"),
        Payload("text", "note.jpg", "image/jpeg", b"this is plain text, not a picture\n", "reject"),
        Payload("bad_extension", "shop.gif", "image/gif", jpeg, "reject"),
    ]
