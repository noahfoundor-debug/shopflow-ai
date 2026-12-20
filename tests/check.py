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
original = {
    ("FE01", "msg_ee7150ebdfff", "msg_62a0a78c0662"),
    ("FE01", "msg_cb389ad02bc9", "msg_3639dac43aae"),
    ("BE01", "msg_2744a551067f", "msg_1293e953820b"),
    ("QA01", "msg_024ba9291833", "msg_ee45349f1fc9"),
}

def valid_phase_one(records):
    tasks = {task for task, _, _ in original}
    entries = [(r["task"], r["dispatch"], r["reply"]) for r in records if r["task"] in tasks]
    return len(entries) == len(original) and set(entries) == original

assert valid_phase_one(progress)
assert valid_phase_one(progress + [dict(task="NEW", dispatch="d", reply="r")])
for index, row in enumerate(progress):
    if row["task"] in {task for task, _, _ in original}:
        remaining = progress[:index] + progress[index+1:]
        assert not valid_phase_one(remaining)
        assert not valid_phase_one(progress + [row])
        assert not valid_phase_one(remaining + [dict(row, reply="wrong")])
        assert not valid_phase_one(remaining + [dict(row, dispatch="wrong")])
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
print("Phase one: 3 tasks, 4 original dispatch/reply pairs and docs index OK")
# Offline policy examples only. No token is signed or transported here.
from copy import deepcopy

def request_schema(name):
    return api["paths"]["/v1/"+name]["post"]["requestBody"]["content"]["application/json"]["schema"]

assert valid(request_schema("preview"),dict(req["preview"],bindings=[]))
assert not valid(request_schema("confirm"),dict(req["confirm"],bindings=[]))
assert not valid(task,dict(job,bindings=[]))
assert res["preview"]["confirmable"] and not res["preview"]["missingSlots"]

# Immutable server records. Derive the expected snapshot from preview and catalog.
server=deepcopy(req["preview"])
server.pop("expectedRevision")
server["revision"]=res["preview"]["revision"]
required={slot["slot"] for slot in match["slots"] if slot["required"]}
tokens={}
replays={}
def complete(snapshot):
    return bool(snapshot["bindings"]) and required<={b["slot"] for b in snapshot["bindings"]}

def issue(actor,event,played,now):
    if not played or not complete(server):
        return False
    assert event not in tokens
    tokens[event]=(actor,deepcopy(server),now+300000)
    return True

def confirm(actor,x,key,now=1):
    if not valid(request_schema("confirm"),x) or not complete(server):
        return 422
    submitted=deepcopy(x)
    event=submitted.pop("playbackEvent")
    if actor!="owner" or any(submitted[k]!=server[k] for k in ("tenant","store","item")):
        return 403
    if submitted!=server:
        return 409
    cache=(actor,x["tenant"],x["store"],"confirm",key)
    if cache in replays:
        return 200 if replays[cache]==x else 409
    if event not in tokens:
        return 403
    user,saved,expires=tokens[event]
    if actor!=user or saved!=server or now>=expires:
        return 403
    del tokens[event]
    replays[cache]=deepcopy(x)
    return 200

x=req["confirm"]
evt=x["playbackEvent"]
assert not issue("owner",evt,False,0)
assert issue("owner",evt,True,0)
assert confirm("other",x,"a")==403
for k in ("store","item","tenant","playbackEvent"):
    assert confirm("owner",dict(x,**{k:"different"}),"a")==403
for k in ("originalId","sourceHash","templateVersion","paramsHash","originalVersion","revision"):
    value=2 if isinstance(x[k],int) else "changed"
    assert confirm("owner",dict(x,**{k:value}),"a")==409
for k,value in [("crop","0,0,0.5,1"),("assetHash","different"),("slot","other")]:
    changed=dict(x,bindings=[dict(x["bindings"][0],**{k:value})])
    assert confirm("owner",changed,"a")==409
assert confirm("owner",x,"a")==200 and evt not in tokens
assert confirm("owner",deepcopy(x),"a")==200
assert confirm("owner",x,"another")==403
assert confirm("owner",dict(x,playbackEvent="other"),"a")==409
assert issue("owner","expired",True,0)
assert confirm("owner",dict(x,playbackEvent="expired"),"b",300000)==403
required.add("logo")
for bindings in ([],x["bindings"]):
    server=dict(server,revision=server["revision"]+1,bindings=bindings)
    assert not issue("owner","missing",True,0)
    assert confirm("owner",dict(server,playbackEvent="missing"),"c")==422
server=dict(server,revision=4,bindings=x["bindings"]+[dict(x["bindings"][0],slot="logo")])
assert confirm("owner",dict(server,playbackEvent=evt),"d")==403
assert issue("owner","fresh",True,0)
assert confirm("owner",dict(server,playbackEvent="fresh"),"d")==200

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
