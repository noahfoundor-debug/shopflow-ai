"""Offline proposed selection rules. No API, media or network access."""
from copy import deepcopy
import json
from pathlib import Path
import unittest


from contract_schema import validate

api = json.loads((Path(__file__).resolve().parents[2] / "contracts/openapi.local.json").read_bytes())
catalog = api["x-industry-catalog"]
profiles = api["x-render-profiles"]
draft = api["x-video-intake-draft"]
identity = json.loads((Path(__file__).resolve().parents[2] / "contracts/catalog.identity.json").read_bytes())
active = {row["id"] for row in identity["tags"].values() if row["active"]}
shop = dict(tenant="t", category="bathhouse")


def candidates(record, store, now=1800000001):
    validate(record, draft["schema"])
    src = record["sourceIndustry"]
    category = store["category"]
    grant = record["authorization"]
    if (record["tenant"] != store["tenant"] or record["review"] != "approved"
            or catalog.get(src["category"], {}).get("group") != src["group"]
            or identity["legacy"].get(category, category) not in active
            or record["usage"] != "production" or "local" not in grant.get("channels", [])
            or grant["status"] != "active" or not grant.get("grantId")
            or grant.get("expires", 0) <= now
            or not {"ingest", "generate"}.issubset(grant.get("scopes", []))):
        return []
    result = []
    for link in record["templates"]:
        version = link["templateVersion"]
        profile = profiles.get(version)
        if (profile and category in profile["applicableCategories"]
                and category in link["applicableCategories"]
                and set(profile["requiredSlots"]) <= set(record["tags"]["replaceableTypes"])):
            result.append(version)
    return result


class Intake(unittest.TestCase):
    def setUp(self):
        self.video = deepcopy(draft["example"])

    def test_config_only(self):
        self.assertEqual(catalog["hotel"]["group"], "lodging")
        self.assertFalse(any(p["category"] == "hotel" for p in profiles.values()))
        self.video["sourceIndustry"] = dict(group="lodging", category="hotel")
        self.video["templates"][0]["applicableCategories"] = ["hotel"]
        self.assertEqual(candidates(self.video, dict(shop, category="hotel")), [])
        self.assertEqual(candidates(self.video, shop), [])

    def test_shared_intake(self):
        for mode in ("authorized_fetch", "manual_import"):
            self.video["intake"] = mode
            self.assertEqual(candidates(self.video, shop), ["bathhouse-tour@1"])
        self.assertEqual(candidates(self.video, dict(shop, category="hotpot")), [])
        self.assertEqual(candidates(self.video, dict(shop, tenant="other")), [])
        self.video["templates"][0]["applicableCategories"].append("hotpot")
        self.assertEqual(candidates(self.video, dict(shop, category="hotpot")), [])
        self.video["tags"]["replaceableTypes"].remove("lounge")
        self.assertEqual(candidates(self.video, shop), [])

    def test_all_store_types(self):
        for version, profile in profiles.items():
            category = profile["category"]
            if category == "generic":  # This draft requires a source industry.
                continue
            self.video["sourceIndustry"] = dict(category=category, group=catalog[category]["group"])
            self.video["tags"]["replaceableTypes"] = profile["requiredSlots"]
            self.video["templates"] = [dict(templateVersion=version, applicableCategories=[category])]
            self.assertEqual(candidates(self.video, dict(shop, category=category)), [version])
            for other in set(catalog) - {category} | {"unknown"}:
                self.video["templates"][0]["applicableCategories"] = [other]
                self.assertEqual(candidates(self.video, dict(shop, category=other)), [])

    def test_review_and_grants(self):
        for review in ("pending", "rejected"):
            self.assertEqual(candidates(dict(self.video, review=review), shop), [])
        for change in (dict(status="revoked"), dict(expires=1800000001), dict(scopes=["ingest"])):
            grant = dict(self.video["authorization"], **change)
            self.assertEqual(candidates(dict(self.video, authorization=grant), shop), [])
        self.video["authorization"] = dict(status="missing")
        self.assertEqual(candidates(self.video, shop), [])

    def test_classification(self):
        with self.assertRaises(AssertionError):
            candidates(dict(self.video, confidence=1.1), shop)
        self.video["sourceIndustry"]["group"] = "lodging"
        self.assertEqual(candidates(self.video, shop), [])


if __name__ == "__main__":
    unittest.main()
