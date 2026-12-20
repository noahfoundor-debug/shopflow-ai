"""In-memory QA02 image payloads. Nothing is written outside the process."""

import hashlib
import struct
import zlib
from dataclasses import dataclass

# 1x1 baseline JPEG with SOI, JFIF, DQT, SOF, DHT, SOS and EOI.
# QA treats a legal JPEG as bytes that start with FF D8 and end with FF D9.
_JPEG_HEX = (
    "ffd8ffe000104a46494600010100000100010000ffdb00430008060607060508070707090908"
    "0a0c140d0c0b0b0c1912130f141d1a1f1e1d1a1c1c20242e2720222c231c1c2837292c303134"
    "34341f27393d38323c2e333432ffc0000b080001000101011100ffc4001f0000010501010101"
    "010100000000000000000102030405060708090a0bffc400b510000201030302040305050404"
    "0000017d01020300041105122131410613516107227114328191a1082342b1c11552d1f02433"
    "627282090a161718191a25262728292a3435363738393a434445464748494a53545556575859"
    "5a636465666768696a737475767778797a838485868788898a92939495969798999aa2a3a4a5"
    "a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6"
    "e7e8e9eaf1f2f3f4f5f6f7f8f9faffda00080001000100003f00fbffd9"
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
    return bytes.fromhex(_JPEG_HEX)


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
