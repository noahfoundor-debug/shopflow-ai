import csv, json, sqlite3
from decimal import Decimal
from pathlib import Path
from collections import defaultdict

if not __debug__:
    raise RuntimeError("run without -O")
def read(name):
    return Path(name).read_text(encoding="utf8")

db = sqlite3.connect(":memory:")
db.executescript(read("contracts/schema.sql"))
q = db.execute
def reject(sql):
    try:
        q(sql)
    except sqlite3.IntegrityError:
        return
    raise AssertionError(sql)

for s in "AB":
    for h in ("src", s):
        q("insert into rights values('t',?,?,'proof',999,0)",(s,h))
    q("insert into revision values('t',?,'i',1,'src','v','{}')",(s,))
    q("insert into binding values('t',?,'i',1,'photo',?)",(s,s))
    q("insert into confirmation values('t',?,'i',1,'user','play')",(s,))
    q("insert into attempt values('t',?,'a','b','i',1,null,'failed',0,0,'x')",(s,))
reject("insert into binding values('t','A','i',1,'other','B')")
reject("update attempt set state='delivered',auto_ok=1")
q("insert into revision values('t','A','i',2,'src','v','{}')")
reject("insert into attempt values('t','A','r','b','i',1,'a','queued',0,0,'y')")
q("insert into attempt values('t','B','r','b','i',1,'a','queued',0,0,'y')")
q("insert into request values('t','A','u','batch','k','d','ok')")
reject("insert into request values('t','A','u','batch','k','other','ok')")
assert not q("pragma foreign_key_check").fetchall()
print("SQL OK")

api=json.loads(read("contracts/openapi.json"))
task=json.loads(read("contracts/task.json"))
def validate(schema):
    if schema.get("type")=="object":
        assert set(schema["required"])==set(schema["properties"])
        for sub in schema["properties"].values():
            validate(sub)
    elif schema.get("type")=="array":
        validate(schema["items"])
    else:
        assert "type" in schema or "enum" in schema
validate(task)
assert api["openapi"]=="3.1.0" and len(api["paths"])==10
for path, methods in api["paths"].items():
    p=methods["post"]
    assert path=="/v1/"+p["operationId"]
    assert p["parameters"][0]["name"]=="Idempotency-Key"
    for obj in [p["requestBody"], *p["responses"].values()]:
        validate(obj["content"]["application/json"]["schema"])
    req=p["requestBody"]["content"]["application/json"]["schema"]["properties"]
    assert {"tenant","store"}<=req.keys()
    if path.endswith("confirm"):
        for key in task["properties"].keys()-{"adapter","deadlineMs","stage","attempt","parent","trace"}:
            assert req[key]==task["properties"][key]
for f in Path("docs").glob("*.md"):
    assert str(f.name) in read("README.md")
assert "90人时" in read("docs/plan.md") and "409" in read("docs/product.md")
print("contract structure and docs smoke OK")
def rows(name):
    return list(csv.DictReader(read("ops/"+name+".csv").splitlines()))
progress=rows("progress")
assert {r["task"] for r in progress}=={"FE01","BE01","QA01"}
assert len(progress)==3 and all(r["reply"] and r["receipt"] for r in progress)
print("replies 3/3")
for name in ("usage","example"):
    seen=set()
    totals=defaultdict(Decimal)
    for r in rows(name):
        d=r["domain"]
        assert d in ("开发","业务") and r["source"] and r["unit"]
        assert r["event"] and r["event"] not in seen
        seen.add(r["event"])
        for col,kind,unit in [("qty","measurement",r["unit"]),("cny","billing","CNY")]:
            level=r[kind]
            assert level in ("实测","估算","未知")
            if level=="未知":
                assert not r[col]
                totals[d,unit,"未知行数"]+=1
            else:
                value=Decimal(r[col])
                assert value.is_finite() and value>=0
                totals[d,unit,level]+=value
    for k,v in totals.items():
        print(name,*k,v)
# Local synthetic adapter, no media or external calls.
def fake(job):
    if set(job)!=set(task["required"]) or job["adapter"]!="fake":
        raise ValueError("invalid envelope")
    if job["stage"] not in task["properties"]["stage"]["enum"]:
        raise ValueError("unsupported stage")
    return dict(trace=job["trace"],attempt=job["attempt"],state="checking",
                outputHash="synthetic-only",event=job["attempt"]+"-fake")

job=dict(tenant="t",store="B",item="i",revision=1,sourceHash="src",
         templateVersion="v",bindings=[dict(slot="photo",assetHash="B",crop="0,0,1,1")],
         paramsHash="p",attempt="r",parent="a",trace="y",stage="render",
         deadlineMs=999,adapter="fake")
assert fake(job)==fake(job)
assert fake(job)["event"]!=fake(dict(job,attempt="r2"))["event"]
try:
    fake(dict(job,adapter="remote"))
except ValueError:
    print("offline mock OK")
else:
    raise AssertionError()
