"""Offline example and regeneration checks. No server or media required."""
import json
import re
from pathlib import Path
from shutil import copyfile
import subprocess
import sys
from tempfile import TemporaryDirectory

from contract_schema import validate


def reject(value, spec):
    try:
        validate(value, spec)
    except AssertionError:
        return
    raise AssertionError(value)


root = Path(__file__).resolve().parents[2] / "contracts"
with TemporaryDirectory() as tmp:
    script = copyfile(root / "build.py", Path(tmp) / "build.py")
    copyfile(root / "catalog.identity.json", Path(tmp) / "catalog.identity.json")
    subprocess.run([sys.executable, str(script)], check=True)
    for name in ("openapi.json", "openapi.local.json", "task.json", "industry-catalog.json"):
        assert (Path(tmp) / name).read_text(encoding="utf8") == (root / name).read_text(encoding="utf8"), name

base = json.loads((root / "openapi.json").read_bytes())["paths"]
paths = json.loads((root / "openapi.local.json").read_bytes())["paths"]
examples = {}
for name in ("batch", "status", "cancel", "retry"):
    path = "/v1/" + name
    op = paths[path]["post"]
    assert {"User": [], "Tenant": []} in op["security"]
    assert {"ShopToken": []} in op["security"] and {"session": []} in op["security"]
    assert op["parameters"][0]["name"] == "Idempotency-Key"
    assert op["parameters"][0]["required"]
    req = op["requestBody"]["content"]["application/json"]
    original = base[path]["post"]["requestBody"]["content"]["application/json"]["schema"]
    assert req["schema"]["required"] == original["required"]
    validate(req["example"], req["schema"])
    reject(dict(req["example"], extra=True), req["schema"])
    for code, response in op["responses"].items():
        media = response["content"]["application/json"]
        samples = [media["example"]] if "example" in media else [
            e["value"] for e in media["examples"].values()]
        for value in samples:
            validate(value, media["schema"])
            if code != "200":
                reject(dict(value, code="UNKNOWN"), media["schema"])
                reject(dict(value, retryable=not value["retryable"]), media["schema"])
        if name != "status" and code in ("403", "409"):
            assert {v["code"] for v in samples} == {
                "403":{"DENIED","REVOKED"}, "409":{"CONFLICT","STALE_CONFIRMATION"}}[code]
    ok = op["responses"]["200"]["content"]["application/json"]
    examples[name] = req["example"], ok["example"]
    if name == "batch":
        reject(dict(req["example"], items=[]), req["schema"])
        reject(dict(req["example"], items=[{"item":"i","revision":1}]), req["schema"])
        assert all(x["reason"] == "NONE" for x in ok["example"]["lines"])
    if name == "status":
        line = ok["schema"]["properties"]["lines"]["items"]
        sample = ok["example"]["lines"][0]
        reject(dict(sample, state="ready"), line)
        reject(dict(sample, reason=""), line)
        assert set(line["properties"]["state"]["enum"]) == set(
            "queued running checking failed cancelled blocked delivered".split())

request, batch = examples["batch"]
query, status = examples["status"]
assert query["batch"] == batch["batch"]
assert len({i["item"] for i in request["items"]}) == len(request["items"]) >= 2
assert len({i["lineId"] for i in batch["lines"]}) == len(request["items"])
assert len({i["attempt"] for i in batch["lines"]}) == len(request["items"])
assert len(status["lines"]) == len(batch["lines"])
for sent, created, current in zip(request["items"], batch["lines"], status["lines"]):
    for key in ("item", "revision"):
        assert sent[key] == created[key]
    for key in ("item", "revision", "lineId", "attempt"):
        assert created[key] == current[key]
failed, queued = status["lines"][:2]
retry, child = examples["retry"]
assert failed["state"] == "failed" and queued["state"] == "queued"
assert failed["reason"] == "TIMEOUT" and queued["reason"] == "NONE"
assert retry["attempt"] == failed["attempt"] == child["parent"] != child["attempt"]
assert retry["lineId"] == failed["lineId"] == child["lineId"]
assert examples["cancel"][0]["attempt"] == queued["attempt"]
doc = (root.parent / "docs/phase2/batch.md").read_text(encoding="utf8")
assert [json.loads(block) for block in re.findall(r"```json\n(.*?)\n```", doc, re.S)] == [
    body for pair in examples.values() for body in pair]
print("PASS regeneration, four POST contracts, negative schemas and fixture lineage")
