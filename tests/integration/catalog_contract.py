"""Synthetic catalog round trips and draft selection. No running service required."""
import hashlib
import json
from pathlib import Path
import sqlite3
import unittest

from contract_schema import validate

root = Path(__file__).resolve().parents[2] / "contracts"
raw = (root / "catalog.json").read_bytes()
ids = json.loads((root / "catalog.identity.json").read_bytes())
api = json.loads((root / "openapi.local.json").read_bytes())
draft = api["x-production-draft"]
tags = ids["tags"]
groups = ids["groups"]
intake = api["x-video-intake-draft"]
active_groups = {g["id"] for g in groups.values() if g["active"]}
active = {t["id"]: t["groupId"] for t in tags.values()
          if t["active"] and t["groupId"] in active_groups}


def search(text):
    return {row["id"] for name, row in tags.items() if row["id"] in active
            and any(text.casefold() in s.casefold() for s in [name, *row["aliases"]])}


def rank(shop, video, templates, grants, channel="local", goal="visit", now=1800000001):
    validate(shop, draft["merchant"])
    validate(video, intake["schema"])
    tag = shop["tagId"]
    grant = video["authorization"]
    if (active.get(tag) != shop["groupId"] or shop["catalogVersion"] != ids["version"]
            or video["usage"] != "production" or video["review"] != "approved"
            or grant["status"] != "active" or grant.get("grantId") not in grants
            or grant.get("expires", 0) <= now or channel not in grant.get("channels", [])
            or not {"generate", "ingest"} <= set(grant.get("scopes", []))):
        return []
    source = video["sourceIndustry"]["category"]
    source = ids["legacy"].get(source, source)
    if source not in active:
        return []
    linked = {item["templateVersion"]: item["applicableCategories"] for item in video["templates"]}
    matches = []
    for t in templates:
        validate(t, draft["template"])
        mode, allowed = t["mode"], t["applicableTagIds"]
        if t["templateVersion"] not in linked or tag not in linked[t["templateVersion"]]:
            continue
        if (channel not in t["channels"] or t["grantId"] not in grants
                or (mode != "generic" and not allowed) or (allowed and tag not in allowed)
                or (mode == "specific" and source != tag)):
            continue
        for slot in t["slots"]:
            if (slot["endMs"] <= slot["startMs"]
                    or (slot["required"] and slot["missing"] != "block")):
                break
            if not any(a["mediaType"] == slot["mediaType"] and a["grantId"] in grants
                       for a in shop.get("assets", [])) and slot["missing"] == "block":
                break
        else:
            matches.append((goal not in t["objectives"], tag not in allowed,
                            t["costMinor"], t["templateVersion"]))
    return [item[-1] for item in sorted(matches)]


class Catalog(unittest.TestCase):
    def test_directory(self):
        endpoint = api["paths"]["/api/industry-catalog"]
        self.assertEqual(list(endpoint), ["get"])
        get = endpoint["get"]
        self.assertEqual(get["security"], [{"User": [], "Tenant": []}])
        spec = get["responses"]["200"]["content"]["application/json"]["schema"]
        self.assertFalse(spec["additionalProperties"])
        self.assertEqual(set(spec["required"]), {"catalogVersion", "catalog", "identity"})
        fields = spec["properties"]
        validate(ids["version"], fields["catalogVersion"])
        validate(json.loads(raw), fields["catalog"])
        internal = fields["identity"]
        self.assertEqual(set(internal["required"]), set(ids))
        for key, value in ids.items():
            rule = internal["properties"][key]
            if isinstance(value, dict):
                for entry in value.values():
                    validate(entry, rule["additionalProperties"])
            else:
                validate(value, rule)

    def test_roundtrip(self):
        self.assertEqual(hashlib.sha256(raw).hexdigest(), ids["sourceSha256"])
        rows = json.loads(raw)
        self.assertEqual((len(rows), len(groups), len(active_groups)), (45, 45, 45))
        self.assertEqual((len(tags), len(active)), (782, 782))
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE shops(tag TEXT PRIMARY KEY, body TEXT)")
        seen = set()
        for row in rows:
            self.assertTrue(all(row[k] for k in ("group", "tags", "hook", "guide", "style")))
            group = groups[row["group"]]["id"]
            seen.add(group)
            for name in row["tags"]:
                tag = tags[name]["id"]
                self.assertIn(tag, search(name))
                self.assertEqual(active[tag], group)
                shop = dict(name=name, groupId=group, tagId=tag, catalogVersion=ids["version"])
                validate(shop, draft["merchant"])
                db.execute("INSERT INTO shops VALUES (?,?)", (tag, json.dumps(shop)))
        db.commit()
        saved = db.execute("SELECT tag, body FROM shops").fetchall()
        db.close()
        self.assertEqual((len(seen), len(saved)), (45, 782))
        for key, body in saved:
            shop = json.loads(body)
            self.assertEqual(tags[shop["name"]]["id"], key)
            self.assertEqual(shop["groupId"], active[key])
            self.assertEqual(shop["tagId"], key)
            self.assertEqual(shop["catalogVersion"], ids["version"])
        self.assertEqual(search("hot_pot"), {ids["legacy"]["hotpot"]})
        self.assertFalse(search("unknown-merchant"))
        self.assertTrue(set(ids["legacy"].values()) <= active.keys())

    def test_selection(self):
        video = intake["example"]
        tag = tags["博物馆"]["id"]
        shop = dict(name="demo", groupId=active[tag], tagId=tag, catalogVersion=ids["version"],
                    assets=[dict(assetHash="h", mediaType="image", grantId="asset")])
        grants = {"asset", "template", video["authorization"]["grantId"]}
        slot = dict(slot="venue", required=True, mediaType="image", replacement="fit",
                    startMs=0, endMs=3000, missing="block")
        t = dict(templateVersion="tour@1", mode="cross", applicableTagIds=[tag],
                 channels=["local"], objectives=["visit"], costMinor=10,
                 grantId="template", slots=[slot])
        options = [dict(t, templateVersion="generic@1", mode="generic", applicableTagIds=[], costMinor=0),
                   dict(t, templateVersion="event@1", objectives=["event"], costMinor=0),
                   dict(t, templateVersion="budget@1", costMinor=1), t]
        self.assertFalse(rank(shop, video, options, grants))
        video = dict(video, templates=[dict(templateVersion=t["templateVersion"],
                                             applicableCategories=[tag]) for t in options])
        self.assertEqual(rank(shop, video, options, grants),
                         ["budget@1", "tour@1", "generic@1", "event@1"])
        for bad in [[], [dict(t, mode="specific")], [dict(t, applicableTagIds=[])],
                    [dict(t, channels=["other"])], [dict(t, slots=[dict(slot, missing="omit")])]]:
            self.assertFalse(rank(shop, video, bad, grants))
        for key in grants:
            self.assertFalse(rank(shop, video, options, grants - {key}))
        for v in [dict(video, usage="reference"), dict(video, review="pending")]:
            self.assertFalse(rank(shop, v, options, grants))
        empty = {k: v for k, v in shop.items() if k != "assets"}
        self.assertFalse(rank(empty, video, options, grants))
        self.assertFalse(rank(shop, video, options, grants, channel="other"))
        self.assertFalse(rank(dict(shop, tagId="unknown"), video, options, grants))


if __name__ == "__main__":
    unittest.main()
