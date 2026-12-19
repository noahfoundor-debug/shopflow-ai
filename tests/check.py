import base64, csv, hashlib, json, re
from decimal import Decimal
from collections import defaultdict
from pathlib import Path
import storage

if not __debug__:
    raise RuntimeError("disable optimization")

def read(path):
    return Path(path).read_text(encoding="utf8")

def valid(s,x):
    t={int:"integer",str:"string",dict:"object",list:"array",bool:"boolean",type(None):"null"}[type(x)]
    if t not in ([s["type"]] if isinstance(s["type"],str) else s["type"]):
        return False
    if "enum" in s and x not in s["enum"]:
        return False
    if t=="object":
        return set(s["required"])<=x.keys()<=s["properties"].keys() and all(
            valid(s["properties"][k],v) for k,v in x.items())
    if t=="string":
        return len(x)>=s.get("minLength",0) and bool(re.fullmatch(s.get("pattern",".*"),x))
    if t=="integer":
        return x>=s["minimum"]
    if t=="array":
        return len(x)>=s["minItems"] and all(valid(s["items"],v) for v in x)
    return True

api=json.loads(read("contracts/openapi.json"))
task=json.loads(read("contracts/task.json"))
job=task["examples"][0]
assert valid(task,job)
assert not valid(task,dict(job,revision=0))
assert not valid(task,dict(job,bindings=[{}]))
assert not valid(task,dict(job,stage="other"))
assert not valid(task,dict(job,bindings=[dict(job["bindings"][0],crop="oops")]))
def event(j):
    return tuple(j[k] for k in ("tenant","store","stage","charge","attempt"))
def fake(j,lease):
    if not valid(task,j) or j!=lease or j["adapter"]!="fake":
        raise ValueError("invalid lease")
    return event(j)
assert fake(job,job)==event(job)
for key,value in dict(tenant="z",store="B",stage="audit",charge="storage",attempt="r2").items():
    changed=dict(job,**{key:value})
    assert event(changed)!=event(job)
    try:
        fake(changed,job)
    except ValueError:
        continue
    raise AssertionError(key)

req,res={},{}
for path,methods in api["paths"].items():
    p=methods["post"]
    name=p["operationId"]
    assert path=="/v1/"+name and p["parameters"][0]["name"]=="Idempotency-Key"
    assert set(p["responses"])==set("200 401 403 409 422 429 503".split())
    for code,obj in [("request",p["requestBody"]),*p["responses"].items()]:
        mime,c=next(iter(obj["content"].items()))
        if mime=="video/mp4":
            assert name=="download" and code=="200" and c["schema"]["format"]=="binary"
            continue
        x=c["example"]
        assert valid(c["schema"],x),(name,code)
        if code=="request":
            req[name]=x
            assert x["tenant"]==job["tenant"] and x["store"]==job["store"]
            assert not valid(c["schema"],dict(x,store=""))
        elif code=="200":
            res[name]=x
        else:
            assert x["retryable"]==(code in ("429","503"))
u=req["upload"]
raw=base64.b64decode(u["file"],validate=True)
assert len(raw)==u["size"] and raw.startswith(b"\x89PNG\r\n\x1a\n")
assert hashlib.sha256(raw).hexdigest()==u["sha256"]==res["upload"]["assetHash"]==job["bindings"][0]["assetHash"]
match=res["recommend"]["matches"][0]
assert req["preview"]["expectedRevision"]==0 and res["preview"]["revision"]==1
assert req["confirm"]["playbackEvent"]==res["playback"]["playbackEvent"]
for key in ("sourceHash","originalId","originalVersion","templateVersion"):
    assert all(x[key]==job[key] for x in [match,req["preview"],req["playback"],req["confirm"]])
assert req["confirm"]["bindings"]==job["bindings"]==req["preview"]["bindings"]
assert match["slots"][0]["slot"]==job["bindings"][0]["slot"]
assert req["batch"]["items"][0]["confirmation"]==res["confirm"]["confirmation"]
assert res["retry"]["parent"]==res["status"]["lines"][0]["attempt"]
assert req["download"]["ticket"]==res["deliver"]["ticket"]
print("13 API examples, negative schemas and scoped mock OK")

def rows(name):
    return list(csv.DictReader(read("ops/"+name+".csv").splitlines()))
progress=rows("progress")
assert len({r["task"] for r in progress if r["reply"]})==3
assert len({r["reply"] for r in progress if r["reply"]})==4
for r in progress:
    if r["reply"]:
        assert r["dispatch"] and r["dispatch"]!=r["reply"]
for name in ("usage","example"):
    seen=set()
    totals=defaultdict(Decimal)
    for r in rows(name):
        d=r["domain"]
        assert d in ("开发","业务") and r["source"] and r["unit"]
        k=event(r)
        assert all(k) and k not in seen
        seen.add(k)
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
for f in Path("docs").glob("*.md"):
    assert f.name in read("README.md")
print("3/3 replies, 4 dispatches and docs index OK")
# Offline policy examples only. No token is signed or transported here.
def claim(actor,x):
    return (actor,*(x[k] for k in ("tenant","store","item","revision","originalId",
                                    "originalVersion","sourceHash","templateVersion")))
issued=claim("owner",req["playback"])
def confirm(actor,x,current,played=True):
    if x["revision"]!=current:
        return 409
    if not played or claim(actor,x)!=issued or x["playbackEvent"]!=res["playback"]["playbackEvent"]:
        return 403
    return 200
x=req["confirm"]
assert confirm("owner",x,1)==200
assert confirm("other",x,1)==confirm("owner",x,1,False)==403
assert confirm("owner",x,2)==409
for k in ("store","item","tenant","sourceHash","templateVersion","playbackEvent"):
    assert confirm("owner",dict(x,**{k:"different"}),1)==403

def download(actor,x,revoked):
    return 200 if actor=="owner" and x==req["download"] and not revoked else 403
assert download("owner",req["download"],False)==200
assert download("owner",req["download"],True)==403
assert download("other",req["download"],False)==403
assert download("owner",dict(req["download"],store="B"),False)==403
hours=defaultdict(int)
for line in read("docs/plan.md").splitlines():
    if re.match(r"^\|[BFM]\d+\|",line):
        hours[line[1]]+=int(line.split("|")[5])
assert hours=={"F":90,"B":140,"M":152},hours
print("playback, download and plan totals OK")
