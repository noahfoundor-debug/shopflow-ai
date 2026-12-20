"""INT06 offline examples and negative cases. No queue or HTTP claims."""
import json
from pathlib import Path
from contract_schema import validate

root = Path(__file__).resolve().parents[2]/"contracts"
base, local = [json.loads((root/name).read_bytes())["paths"]
               for name in ("openapi.json", "openapi.local.json")]


def check(value, spec):
    validate(value, spec)
    for condition in spec.get("allOf", []):
        if all(value[k] == v["const"] for k,v in condition["if"]["properties"].items()):
            for key, rule in condition["then"]["properties"].items():
                if "const" in rule:
                    assert value[key] == rule["const"]
                else:
                    validate(value[key], rule)


def invalid(value, spec):
    try:
        check(value, spec)
    except AssertionError:
        return
    raise AssertionError(value)


for name in ("review", "deliver", "download", "revoke", "result"):
    path = "/api/shops/{store}/attempts/{attempt}/result" if name=="result" else "/v1/"+name
    op = local[path]["get" if name=="result" else "post"]
    assert op["security"] == local["/v1/batch"]["post"]["security"]
    if name != "result":
        old = base[path]["post"]
        assert op["parameters"] == old["parameters"]
        req = op["requestBody"]["content"]["application/json"]
        assert req["schema"]["required"] == old["requestBody"]["content"]["application/json"]["schema"]["required"]
        check(req["example"], req["schema"])
        invalid(dict(req["example"], autoReview="passed"), req["schema"])
        if name=="review":
            invalid(dict(req["example"], outputHash="mp4"), req["schema"])
            check(dict(req["example"], passed=False, reason="BLUR"), req["schema"])
    for status, response in op["responses"].items():
        if status!="200":
            assert response == local["/v1/batch"]["post"]["responses"][status]
        for mime, media in response["content"].items():
            if mime=="video/mp4":
                assert media["schema"]["format"]=="binary"
                continue
            for sample in media.get("examples", {"default":media}).values():
                check(sample.get("value", sample.get("example")), media["schema"])
    if name=="download":
        assert set(op["responses"]["200"]["content"]) == {"video/mp4","application/json"}

media = op["responses"]["200"]["content"]["application/json"]
sample, spec = media["example"], media["schema"]
assert len(spec["required"]) == 8
check(dict(sample, outputHash=None, previewUrl=None, autoReview="pending"), spec)
ready = dict(sample, humanReview="passed", deliveryId="d1", canDownload=True, previewUrl=None)
check(ready, spec)
for key, value in (("humanReview","pending"), ("autoReview","rejected"), ("outputHash",None),
                   ("deliveryId",None), ("previewUrl","//other/path"), ("issues",[""]),
                   ("autoReview","unknown"), ("previewUrl","/\\other")):
    invalid(dict(ready, **{key:value}), spec)
print("PASS INT06 four POSTs, result metadata, review gates and negative samples")
