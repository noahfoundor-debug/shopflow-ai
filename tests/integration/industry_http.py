"""Focused HTTP contract checks against a disposable loopback service."""
import json
import os
from pathlib import Path
import sys
import tempfile

from contract_schema import validate

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root/"services/api/tests"))
import test_api as api

doc = json.loads((root/"contracts/openapi.local.json").read_bytes())
profiles = doc["x-render-profiles"]
identity = json.loads((root/"contracts/catalog.identity.json").read_bytes())
headers = {"X-Dev-User":"employee", "X-Dev-Tenant":"local"}


def call(client, route, data=None, store=None, expected=200):
    method = "get" if data is None else "post"
    endpoint = doc["paths"][route][method]
    path = route.replace("{id}", store or "")
    if data is None:
        response = client.request("GET",path,headers=headers)
    else:
        if expected < 400:
            validate(data,endpoint["requestBody"]["content"]["application/json"]["schema"])
        response = api.post_json(client,path,data,headers)
    assert response.status == expected, (route,response.status,expected)
    if expected < 400:
        result = response.json()
        validate(result,endpoint["responses"][str(expected)]["content"]["application/json"]["schema"])
        return result


def check(client):
    listed = client.request("GET", "/api/templates")
    assert listed.status == 200
    declared = set()
    for row in listed.json()["templates"]:
        version = f'{row["template_id"]}@{row["version"]}'
        assert version == row["template_version"]
        declared.add(version)
    preview_only = declared - profiles.keys()
    assert preview_only == {"hotpot-person@1", "hotpot-promo@1"}
    assert declared >= profiles.keys()
    print("Declared",len(declared),"preview only",sorted(preview_only),"render profiles",len(profiles))
    shops = "/api/shops"
    detail = shops+"/{id}"
    milk = identity["tags"]["奶茶店"]["id"]
    profile = dict(offer="synthetic", sellingPoints="test", priceLimits="", goal="visit", channel="vertical")
    shop = call(client,shops,dict(name="INT11",category="cafe_drinks",profile=profile),expected=201)
    assert shop["tagId"] == identity["legacy"]["cafe_drinks"] != milk
    store = shop["id"]
    assert call(client,detail,store=store)["profile"] == profile
    call(client,detail,{},store,422)
    call(client,detail,dict(category="unknown"),store,422)
    call(client,detail,dict(profile=dict(offer="x"*501)),store,422)
    call(client,detail,dict(profile=dict(authorized=True)),store,422)
    call(client,detail,dict(tagId=milk),store,422)
    seen = set()
    for category in [milk,*dict.fromkeys(p["category"] for p in profiles.values() if p["category"]!="generic")]:
        result = call(client,detail,dict(category=category),store)
        assert "profile" not in result and result["category"] == category
        assert result["tagId"] == identity["legacy"].get(category,category)
        rows = call(client,detail+"/templates",store=store)["templates"]
        expected = {v for v,p in profiles.items() if result["tagId"] in p["applicableCategories"]}
        for t in rows:
            v = t["template_version"]
            if v not in profiles:
                continue
            p = profiles[v]
            assert t["material_requirements"]["required_slots"] == p["requiredSlots"]
            assert [{k:s[k] for k in ("slot","required","startMs","endMs")} for s in t["slots"]] == p["slots"]
            for k in ("duration_ms","applicableCategories","replacement","missingPolicy"):
                assert t[k] == p[k], (v,k)
            seen.add(v)
        call(client,detail+'/recommend',dict(photos=[]),store,422)
        for body in (None,{}):
            rec = call(client,detail+"/recommend",body,store)
            assert {r["template_version"] for r in rec["recommendations"]} & profiles.keys() == expected
    assert seen == profiles.keys() and len(seen)==11
    assert call(client,detail,dict(profile=dict(channel="unsupported")),store)["profile"] == dict(channel="unsupported")
    assert not call(client,detail+"/recommend",store=store)["recommendations"]
    call(client,detail,dict(profile={}),store)
    assert call(client,detail+"/recommend",store=store)["recommendations"]
    print("PASS shop create/read/update, profile negatives, templates and recommendations",len(seen))


if __name__ == "__main__":
    for key in list(os.environ):
        if key.startswith("SHOPFLOW_"):
            del os.environ[key]
    os.environ["SHOPFLOW_CONTRACTS"] = str(root/"contracts")
    with tempfile.TemporaryDirectory() as folder:
        server = api.ServerProcess(folder)
        try:
            check(api.HttpClient(server.port))
        finally:
            server.stop()
