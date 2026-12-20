"""Offline checks for synthetic images and the three rejected payloads."""

import sys
from pathlib import Path

import fixtures


def problems():
    found = []
    source = Path(fixtures.__file__).read_text(encoding="utf-8")
    if "8765" in source or "127.0.0.1" in source:
        found.append("fixtures refer to the dev server")

    jpeg = fixtures.legal_jpeg()
    png = fixtures.legal_png()
    illegal = fixtures.illegal_payloads()

    if jpeg.decision != "accept" or jpeg.rejected:
        found.append("legal jpeg is not marked accept")
    if not jpeg.body.startswith(bytes.fromhex("FFD8")) or not jpeg.body.endswith(bytes.fromhex("FFD9")):
        found.append("legal jpeg must start with FF D8 and end with FF D9")
    if jpeg.body != fixtures.minimal_jpeg():
        found.append("jpeg payload is not stable")

    if png.decision != "accept" or png.rejected:
        found.append("legal png is not marked accept")
    if not png.body.startswith(bytes.fromhex("89504E47")):
        found.append("legal png must start with 89 50 4E 47")
    if png.body != fixtures.minimal_png():
        found.append("png payload is not stable")

    kinds = [item.kind for item in illegal]
    if kinds != ["empty", "text", "bad_extension"]:
        found.append("illegal payloads must be empty, text, then bad_extension")
    if not illegal or not all(item.rejected and item.decision == "reject" for item in illegal):
        found.append("all three illegal payloads must be marked reject")
    if illegal and illegal[0].body != b"":
        found.append("empty payload must be empty")
    text = illegal[1].body if len(illegal) > 1 else b""
    if text.startswith(bytes.fromhex("FFD8")) or text.startswith(bytes.fromhex("89504E47")) or not text:
        found.append("text payload must be non-empty plain text")
    bad = illegal[2] if len(illegal) > 2 else None
    if bad is None or not bad.filename.endswith(".gif") or not bad.body.startswith(bytes.fromhex("FFD8")):
        found.append("bad_extension payload must be a jpeg body with a non-jpeg filename")
    return found


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    found = problems()
    jpeg = fixtures.legal_jpeg().body
    png = fixtures.legal_png().body
    print(f"[fixture] jpeg bytes={len(jpeg)} head={jpeg[:2].hex()} tail={jpeg[-2:].hex()}")
    print(f"[fixture] png bytes={len(png)} head={png[:4].hex()}")
    for item in fixtures.illegal_payloads():
        print(f"[fixture] {item.kind} decision={item.decision} filename={item.filename} bytes={len(item.body)}")
    if found:
        print("FIXTURES 失败")
        for item in found:
            print(f"- {item}")
        return 1
    print("FIXTURES 通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
