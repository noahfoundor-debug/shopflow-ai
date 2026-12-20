"""Offline profile fixtures exercise the shared workflow, without starting an API."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services/api"))
import workflow

api = json.loads((ROOT / "contracts/openapi.local.json").read_bytes())
profiles = api["x-render-profiles"]


class IndustryContract(unittest.TestCase):
    def test_categories(self):
        shop = api["paths"]["/api/shops"]["post"]["requestBody"]
        fields = shop["content"]["application/json"]["schema"]["properties"]
        self.assertEqual(fields["category"]["enum"], ["hotpot", "bathhouse"])

    def test_profiles(self):
        for name, seconds, order in (
            ("hotpot-classic", 15, "pot dish storefront"),
            ("hotpot-signature", 20, "storefront interior pot dish"),
            ("bathhouse-tour", 15, "storefront interior lounge"),
            ("bathhouse-relax", 20, "storefront interior amenity lounge"),
        ):
            with self.subTest(name=name):
                version = name + "@1"
                profile = profiles[version]
                self.assertEqual(profile["category"], name.split("-")[0])
                self.assertEqual(profile["requiredSlots"], order.split())
                self.assertEqual(profile["duration_ms"], seconds * 1000)
                self.assertEqual(profile["aspect_ratio"], "9:16")
                self.assertFalse(profile["requiresPerson"])
                self.assertEqual(profile["originalId"], "video:" + name)
                self.assertEqual(profile["originalVersion"], 1)
                for category in ("hotpot", "bathhouse"):
                    catalog = [dict(template_id=k.split("@")[0], version=1,
                                    slots=[dict(slot=s, required=True) for s in p["requiredSlots"]])
                               for k, p in profiles.items() if p["category"] == category]
                    if category != profile["category"]:
                        with self.assertRaises(ValueError):
                            workflow.parse_template_version(version, catalog)
                        continue
                    template = workflow.parse_template_version(version, catalog)
                    raw = [dict(slot=s, assetHash=str(i)*64, crop="0,0,1,1")
                           for i, s in enumerate(order.split())]
                    hashes = {b["assetHash"] for b in raw}
                    for video, rows, missing, allowed in (
                        (True, raw, [], True), (False, raw, [], False),
                        (True, raw[:-1], [order.split()[-1]], False),
                    ):
                        bindings = workflow.normalize_bindings(rows, template, hashes)
                        snap = workflow.make_snapshot(
                            "t", "A", "i", 1, template, profile["originalId"] if video else "photo",
                            1, "a"*64, version, bindings, "p", video, name if video else "",
                            seconds * 1000 if video else 0)
                        self.assertEqual(snap["missingSlots"], missing)
                        self.assertIs(snap["confirmable"], allowed)


if __name__ == "__main__":
    unittest.main()
