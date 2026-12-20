"""Dual-industry acceptance samples. Synthetic empty scenes only."""
import hashlib
import struct
import zlib

# Slot ids reused from the hotpot shop. Bathhouse labels describe empty scenes.
SHARED_SLOTS = ("storefront", "interior")
BATH_SLOTS = ("lounge", "amenity")
HOTPOT_ONLY_SLOTS = ("pot", "dish")

SCENES = {
    "storefront": {"rgb": (64, 104, 148), "label": "门头", "kind": "empty-exterior"},
    "interior": {"rgb": (168, 156, 132), "label": "大厅", "kind": "empty-hall"},
    "lounge": {"rgb": (96, 142, 128), "label": "休息区", "kind": "empty-lounge"},
    "amenity": {"rgb": (72, 128, 156), "label": "设施空景", "kind": "empty-amenity"},
    "pot": {"rgb": (148, 72, 48), "label": "锅底", "kind": "empty-product"},
    "dish": {"rgb": (176, 132, 64), "label": "菜品", "kind": "empty-product"},
}

# Old hotpot templates stay on the published slot order and durations.
TEMPLATES = (
    {
        "version": "hotpot-classic@1",
        "category": "hotpot",
        "seconds": 15,
        "aspect": "9:16",
        "person": False,
        "slots": ("pot", "dish", "storefront"),
    },
    {
        "version": "hotpot-signature@1",
        "category": "hotpot",
        "seconds": 20,
        "aspect": "9:16",
        "person": False,
        "slots": ("storefront", "interior", "pot", "dish"),
        "optional_slots": ("person",),
    },
    {
        "version": "bathhouse-tour@1",
        "category": "bathhouse",
        "seconds": 15,
        "aspect": "9:16",
        "person": False,
        "slots": ("storefront", "interior", "lounge"),
    },
    {
        "version": "bathhouse-relax@1",
        "category": "bathhouse",
        "seconds": 20,
        "aspect": "9:16",
        "person": False,
        "slots": ("storefront", "interior", "amenity", "lounge"),
    },
)

PORTRAIT = (18, 32)
CROP = "0,0,1,1"
LICENSE = "authorized-local-test"


def template(version):
    for item in TEMPLATES:
        if item["version"] == version:
            return item
    raise KeyError(version)


def by_category(category):
    return tuple(item for item in TEMPLATES if item["category"] == category)


def empty_scene_png(slot, delta=0):
    """Portrait RGB PNG with no text, EXIF, or ancillary chunks."""
    scene = SCENES[slot]
    width, height = PORTRAIT
    red, green, blue = scene["rgb"]
    red = (red + delta) % 256
    rows = []
    for y in range(height):
        pixel = bytes((
            (red + y + len(slot)) % 256,
            (green + y + delta) % 256,
            (blue + (y % 3)) % 256,
        ))
        rows.append(b"\x00" + pixel * width)
    raw = b"".join(rows)

    def chunk(name, data):
        body = name + data
        return len(data).to_bytes(4, "big") + body + (zlib.crc32(body) & 0xFFFFFFFF).to_bytes(4, "big")

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def png_size(data):
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("png signature")
    if data[12:16] != b"IHDR":
        raise ValueError("png ihdr")
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def scene_bytes():
    files = {}
    for slot in SCENES:
        data = empty_scene_png(slot)
        files[slot] = {
            "filename": slot + ".png",
            "bytes": data,
            "sha256": hashlib.sha256(data).hexdigest(),
            "width": PORTRAIT[0],
            "height": PORTRAIT[1],
        }
    return files


def bindings(version, hashes, omit=()):
    spec = template(version)
    rows = []
    for slot in spec["slots"]:
        if slot in omit:
            continue
        rows.append({"slot": slot, "assetHash": hashes[slot], "crop": CROP})
    return rows


def validate():
    categories = {item["category"] for item in TEMPLATES}
    if categories != {"hotpot", "bathhouse"}:
        raise ValueError("categories")
    tour = template("bathhouse-tour@1")
    relax = template("bathhouse-relax@1")
    classic = template("hotpot-classic@1")
    signature = template("hotpot-signature@1")
    if tour["slots"] != ("storefront", "interior", "lounge") or tour["seconds"] != 15:
        raise ValueError("bathhouse-tour")
    if relax["slots"] != ("storefront", "interior", "amenity", "lounge") or relax["seconds"] != 20:
        raise ValueError("bathhouse-relax")
    if classic["slots"] != ("pot", "dish", "storefront") or classic["seconds"] != 15:
        raise ValueError("hotpot-classic")
    if signature["slots"] != ("storefront", "interior", "pot", "dish") or signature["seconds"] != 20:
        raise ValueError("hotpot-signature")
    for item in TEMPLATES:
        if item["aspect"] != "9:16" or item["person"] or "person" in item["slots"]:
            raise ValueError("portrait person " + item["version"])
        if item["category"] == "bathhouse" and item.get("optional_slots"):
            raise ValueError("bathhouse person slot")
        if not set(SHARED_SLOTS) <= set(item["slots"]) and item["category"] == "bathhouse":
            raise ValueError("shared slots")
    if signature.get("optional_slots") != ("person",):
        raise ValueError("legacy optional person")
    files = scene_bytes()
    digests = set()
    for slot, scene in SCENES.items():
        if not scene["kind"].startswith("empty-") or scene["kind"].find("person") >= 0:
            raise ValueError("scene kind " + slot)
        blob = files[slot]
        if png_size(blob["bytes"]) != PORTRAIT:
            raise ValueError("portrait " + slot)
        if b"tEXt" in blob["bytes"] or b"iTXt" in blob["bytes"] or b"eXIf" in blob["bytes"]:
            raise ValueError("metadata " + slot)
        if blob["sha256"] in digests or not blob["filename"].endswith(".png"):
            raise ValueError("digest " + slot)
        digests.add(blob["sha256"])
    bath_slots = set(tour["slots"]) | set(relax["slots"])
    if bath_slots & set(HOTPOT_ONLY_SLOTS):
        raise ValueError("bathhouse reused a hotpot-only slot")
    if set(BATH_SLOTS) - bath_slots:
        raise ValueError("missing lounge or amenity")
    return files
