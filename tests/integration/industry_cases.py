"""INT11 synthetic scenes and exact selections. No service for self-test."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / "tests/qa06"))
import catalog
import samples


def prepare(tmp):
    index = catalog.parse(catalog.load_blobs(root))
    cases = []
    hashes = set()
    for i, spec in enumerate(catalog.EXAMPLES):
        tag = spec["tag"]
        selection = catalog.save_selection(index, tag)
        assert catalog.read_selection(index, selection) == (tag, spec["group"])
        assert index.tags[tag]["active"] and index.groups[spec["group"]]["active"]
        if tag == "奶茶店":
            assert selection["tagId"] != index.legacy["cafe_drinks"] == index.tags["茶饮"]["id"]
        files = {}
        for slot in [*samples.SCENES, "feature"]:
            name = f"scene-{i}-{slot}"
            raw = samples.empty_scene_png("amenity", i * 31 + 1) if slot == "feature" else samples.empty_scene_png(slot, i * 31)
            assert samples.png_size(raw) == samples.PORTRAIT
            digest = sha256(raw).hexdigest()
            assert digest not in hashes
            hashes.add(digest)
            (tmp / (name + ".png")).write_bytes(raw)
            files[slot] = dict(name=name, sha256=digest)
        cases.append(dict(**spec, selection=selection, files=files, name=f"合成门店{i+1}"))
        print(spec["case"], spec["group"], tag, selection["tagId"])
    assert len({c["selection"]["tagId"] for c in cases}) == 5
    payload = dict(cases=cases, identity=index.identity, catalog=index.catalog)
    (tmp / "cases.json").write_text(json.dumps(payload), encoding="utf8")
    print("Offline groups/tags", len(index.groups), len(index.tags), "PNG", len(hashes))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    with tempfile.TemporaryDirectory() as folder:
        prepare(Path(folder))
        subprocess.run(["node", str(Path(__file__).with_name("industry.mjs")), folder], check=True)
