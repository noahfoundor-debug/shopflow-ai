"""Offline normative examples, no service or network."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root.parent / "tests/integration"))
from contract_schema import validate


def read(name):
    return json.loads((root / name).read_bytes())


api = read("openapi.intake.json")
fixtures = read("intake.examples.json")
catalog = read("catalog.identity.json")
models = api["components"]["schemas"]
groups = {g["id"] for g in catalog["groups"].values() if g["active"]}
tags = {t["id"]: t["groupId"] for t in catalog["tags"].values() if t["active"]}


def resolve(node):
    if isinstance(node, dict):
        if "$ref" in node:
            return resolve(models[node["$ref"].split("/")[-1]])
        return {k: resolve(v) for k, v in node.items()}
    return node


def valid(labels):
    validate(labels, models["Labels"])
    pairs = labels["industries"]
    return (labels["catalogVersion"] == catalog["version"]
            and len({p["tagId"] for p in pairs}) == len(pairs)
            and all(p["groupId"] in groups and tags.get(p["tagId"]) == p["groupId"]
                    for p in pairs))


def change(video, body, actor, at):
    if body["expectedRevision"] != video["revision"]:
        return 409
    labels = body.get("labels", video["labels"])
    decision = body.get("decision", "pending")
    if decision != "pending" and video["review"] != "pending":
        return 409
    if not valid(labels) or (decision == "approved" and not labels["industries"]):
        return 422
    event = dict(actor=actor, at=at, revision=video["revision"]+1, reason=body["reason"],
                 before=video["labels"], after=labels, action=body.get("decision", "correct"))
    return dict(video, revision=event["revision"], labels=labels, review=decision,
                history=video["history"]+[event])


def rank(rows, target, now):
    def eligible(r):
        if not (r["tenant"] == "demo" and r["shop"] == "A" and r["channel"] == "local"
                and r["review"] == "approved" and r["usage"] == "production"
                and r["active"] and now < r["expires"] and r["generate"]
                and r["assets"] and r["linked"] and target in r["approvedTargets"]):
            return False
        allowed = r["targets"]
        return ((r["mode"] == "specific" and target in r["sources"] and target in allowed)
                or (r["mode"] == "cross" and target in allowed)
                or (r["mode"] == "generic" and (not allowed or target in allowed)))

    return sorted(filter(eligible, rows), key=lambda r: (
        r["objective"] != "visit", target not in r["sources"], r["cost"] is None,
        r["cost"], r["templateVersion"], r["videoId"]))


class Contract(unittest.TestCase):
    def test_regenerate(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name in ("build.py", "catalog.identity.json"):
                (folder/name).write_bytes((root/name).read_bytes())
            for _ in range(2):
                subprocess.run([sys.executable, str(folder/"build.py")], check=True)
                for name in ("openapi.intake.json", "intake.examples.json"):
                    self.assertEqual((folder/name).read_text("utf8"), (root/name).read_text("utf8"))

    def test_examples(self):
        for name, model in dict(manual="Intake", fetch="Intake", correct="Correction",
                                review="Review", pending="Video", corrected="Video",
                                match="Query", matched="Result", empty="Result").items():
            validate(fixtures[name], resolve(models[model]))
        for patch in [dict(tenant="other"), dict(sourceEvidence=[]), dict(sourceHash="bad"),
                      dict(intake="scrape"), dict(usage="all"), dict(grantId="")]:
            with self.assertRaises(AssertionError):
                validate(dict(fixtures["manual"], **patch), resolve(models["Intake"]))

    def test_unlabelled_sources(self):
        for key, name in [("sources", "Sources"), ("uploaded", "Staged"), ("unknown", "Video"),
                          ("autoManual", "Intake"), ("autoFetch", "Intake")]:
            validate(fixtures[key], resolve(models[name]))
        request = fixtures["autoFetch"]
        self.assertNotIn("labels", request)
        self.assertNotIn("sourceHash", request)
        for patch in [dict(sourceRef="https://example.invalid/a"), dict(sourceRef="../clip"),
                      dict(sourceRef="C:/clip"), dict(shopId="A"), dict(authorized=True),
                      dict(metadata={}), dict(metadata=dict(industry="cinema"))]:
            with self.assertRaises(AssertionError):
                validate(dict(request, **patch), resolve(models["Intake"]))
        upload = api["paths"]["/api/video-uploads"]["post"]
        self.assertIn("multipart/form-data", upload["requestBody"]["content"])
        self.assertEqual(models["Upload"]["properties"]["file"]["format"], "binary")
        with self.assertRaises(AssertionError):
            validate(dict(grantId="grant1", usage="reference", sourceHash="a"*64), models["Upload"])

    def test_controlled_bytes(self):
        from hashlib import sha256
        original = b"offline byte comparison only"
        registered = dict(fixtures["sources"]["sources"][1], sourceHash=sha256(original).hexdigest())

        def check(body, data, active=True):
            if not active or any(body[k] != registered[k] for k in ("grantId", "intake", "sourceRef", "usage")):
                return 403
            digest = sha256(data).hexdigest()
            if digest != registered["sourceHash"]:
                return 403
            return 201 if body.get("sourceHash", digest) == digest else 400

        body = fixtures["autoFetch"]
        self.assertEqual(check(body, original), 201)
        self.assertEqual(check(body, original, False), 403)
        self.assertEqual(check(dict(body, sourceRef="other"), original), 403)
        self.assertEqual(check(dict(body, sourceHash="a"*64), original), 400)
        self.assertEqual(check(dict(body, sourceHash=registered["sourceHash"]), b"changed"), 403)

    def test_catalog(self):
        self.assertEqual((len(groups), len(tags)), (45, 782))
        labels = fixtures["fetch"]["labels"]
        self.assertTrue(valid(labels))
        for tag, group in tags.items():
            self.assertTrue(valid(dict(labels, industries=[dict(tagId=tag, groupId=group)])))
        pair = labels["industries"][0]
        for items in [[pair, pair], [dict(pair, groupId="wrong")], [dict(pair, tagId="old")]]:
            self.assertFalse(valid(dict(labels, industries=items)))
        with self.assertRaises(AssertionError):
            valid(dict(labels, confidence=1.01))

    def test_ingest(self):
        seen = {}

        def ingest(tenant, body, scopes, active=True):
            required = {"ingest", "research"} if body["usage"] == "reference" else {
                "ingest", "adapt", "generate"}
            if not active or not required <= scopes:
                return 403
            key = tenant, body["sourceHash"]
            if key in seen:
                return 200 if seen[key] == body else 409
            seen[key] = body
            return 201

        manual, fetch = fixtures["manual"], fixtures["fetch"]
        research = {"ingest", "research"}
        production = {"ingest", "adapt", "generate"}
        self.assertEqual(ingest("a", manual, research), 201)
        self.assertEqual(ingest("a", manual, research), 200)
        self.assertEqual(ingest("a", manual, research, False), 403)
        self.assertEqual(ingest("a", fetch, research), 403)
        self.assertEqual(ingest("a", fetch, production), 409)
        self.assertEqual(ingest("b", fetch, production), 201)

    def test_idempotency(self):
        cache = {}

        def submit(v, body, key, route="corrections", actor="editor", allowed=True):
            if not allowed:
                return 403
            scope = v["tenant"], actor, route, v["videoId"], key
            if key and scope in cache:
                prior, result = cache[scope]
                return result if prior == body else 409
            result = change(v, body, actor, 1800000000)
            if key and isinstance(result, dict):
                cache[scope] = body, result
            return result

        v = fixtures["pending"]
        for route, example in [("corrections", "correct"), ("reviews", "review")]:
            op = api["paths"]["/api/videos/{videoId}/"+route]["post"]
            header, = [p for p in op["parameters"] if p["in"] == "header"]
            self.assertEqual((header["name"], header["required"]), ("Idempotency-Key", False))
            body = fixtures[example]
            v = submit(v, body, "same", route)
            self.assertEqual(submit(v, dict(reversed(list(body.items()))), "same", route), v)
            self.assertEqual(submit(v, body, "same", route, allowed=False), 403)
            self.assertEqual(submit(v, dict(body, reason="different"), "same", route), 409)
            for key in ("new", None):
                self.assertEqual(submit(v, body, key, route), 409)
            self.assertEqual(submit(v, body, "same", route, actor="other"), 409)
            for patch in [dict(tenant="other"), dict(videoId="other")]:
                self.assertEqual(submit(dict(v, **patch), body, "same", route), 409)
        self.assertEqual(len(v["history"]), 2)

    def test_history(self):
        v = change(fixtures["pending"], fixtures["correct"], "editor1", 1800000000)
        self.assertEqual(v, fixtures["corrected"])
        self.assertEqual(change(v, fixtures["correct"], "editor2", 1800000001), 409)
        unknown = dict(v, labels=dict(v["labels"], industries=[], confidence=0.1))
        self.assertEqual(change(unknown, fixtures["review"], "r", 1), 422)
        approved = change(v, fixtures["review"], "r", 1800000001)
        self.assertEqual(approved["review"], "approved")
        revised = change(approved, dict(fixtures["correct"], expectedRevision=3), "e", 1800000002)
        self.assertEqual((revised["review"], len(revised["history"])), ("pending", 3))

    def test_filter_before_sort(self):
        a, b = [p["tagId"] for p in fixtures["fetch"]["labels"]["industries"]]
        row = dict(tenant="demo", shop="A", channel="local", review="approved",
                   usage="production", active=True, expires=10, generate=True, assets=True,
                   linked=True, approvedTargets=[a], targets=[a], sources=[a], mode="specific",
                   objective="visit", cost=10, templateVersion="a", videoId="v")
        for key, value in dict(tenant="x", shop="B", channel="x", review="pending",
                               usage="reference", active=False, expires=9, generate=False,
                               assets=False, linked=False, approvedTargets=[], sources=[b]).items():
            self.assertEqual(rank([dict(row, **{key:value})], a, 9), [], key)
        cross = dict(row, sources=[b], mode="cross", cost=1)
        self.assertEqual(rank([dict(cross, targets=[])], a, 9), [])
        self.assertEqual(rank([dict(cross, targets=[], mode="generic")], a, 9)[0]["cost"], 1)
        ordered = [row, dict(row, templateVersion="b"), dict(row, cost=11),
                   dict(row, cost=None), cross, dict(row, objective="other", cost=0)]
        self.assertEqual(rank(reversed(ordered), a, 9), ordered)
        self.assertEqual(rank(ordered, a, 10), [])


if __name__ == "__main__":
    unittest.main()
