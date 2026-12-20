"""Generate paired OpenAPI examples and render job from one fixture."""
import json
from pathlib import Path

root = Path(__file__).parent
scope = dict(tenant="t", store="A")
source = dict(originalId="ad1", originalVersion=1, sourceHash="src", templateVersion="food@1")
snapshot = dict(**source, bindings=[dict(slot="dish", assetHash="photo", crop="0,0,1,1")], paramsHash="p")
item = dict(item="i", revision=1)
line = dict(**item, confirmation="c")
row = dict(**item, lineId="l", attempt="a", state="queued")
slot = dict(slot="dish", startMs=0, endMs=5000, required=True, available=True,
            missingReason="", candidates=["photo"])
paths = {}
api = dict(openapi="3.1.0", info=dict(title="ShopFlow", version="0.2.0"),
           security=[dict(session=[])], components=dict(securitySchemes=dict(
               session=dict(type="http", scheme="bearer"))), paths=paths)

def schema(x, key=""):
    if isinstance(x, dict):
        return dict(type="object", required=list(x), additionalProperties=False,
                    properties={k:schema(v,k) for k,v in x.items()})
    if isinstance(x,list):
        return dict(type="array", minItems=0 if key=='candidates' else 1, items=schema(x[0]))
    if isinstance(x,bool):
        return dict(type="boolean")
    if isinstance(x,int):
        return dict(type="integer",minimum=0 if key in ("startMs","expectedRevision") else 1)
    if key=="state":
        return dict(type="string",enum="queued running checking failed cancelled blocked delivered".split())
    if key=="crop":
        return dict(type="string",pattern=r"^(0|1|0\.[0-9]+)(,(0|1|0\.[0-9]+)){3}$")
    return dict(type="string",minLength=0 if key=="missingReason" else 1)

def content(x):
    return {"application/json":dict(schema=schema(x),example=x)}

def op(name,req,res):
    responses={"200":dict(description="OK",content=content(dict(trace="tr",**res)))}
    for code,reason in [(401,"LOGIN"),(403,"DENIED"),(409,"CONFLICT"),(422,"INVALID"),
                        (429,"LIMIT"),(503,"BUSY")]:
        responses[str(code)]=dict(description=reason,content=content(
            dict(trace="tr",code=reason,retryable=code in (429,503))))
    params=[{"in":"header","name":"Idempotency-Key","required":True,
             "schema":schema("key"),"example":name+"-1"}]
    paths["/v1/"+name]=dict(post=dict(operationId=name,parameters=params,responses=responses,
        requestBody=dict(required=True,content=content(dict(**scope,**req)))))

op("upload",dict(grant="g",expiresMs=2000000000000,sha256="photo",size=68),dict(assetHash="photo"))
upload=paths["/v1/upload"]["post"]
payload=upload["requestBody"]["content"].pop("application/json")
payload["schema"]["properties"]["file"]=dict(type="string",format="binary")
payload["schema"]["required"].append("file")
import base64,hashlib
png="iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
raw=base64.b64decode(png)
payload["example"].update(file=png,size=len(raw))
upload["requestBody"]["content"]["multipart/form-data"]=payload
op("recommend",dict(photos=["photo"],industry="火锅"),dict(matches=[
    dict(**source,reason="菜品匹配",original="/media/ad1",slots=[slot])]))
op("preview",dict(item="i",expectedRevision=0,**snapshot),dict(**item,preview="/preview/i",sessionId="play1",original="/media/ad1"))
preview=paths["/v1/preview"]["post"]
preview["description"]="空绑定或缺必选仅可预览授权原片及缺项占位，补齐须新增版本并重新播放。"
preview["requestBody"]["content"]["application/json"]["schema"]["properties"]["bindings"]["minItems"]=0
result=preview["responses"]["200"]["content"]["application/json"]
result["schema"]["properties"].update(missingSlots=dict(type="array",minItems=0,items=schema("slot")),confirmable=schema(True))
result["schema"]["required"].extend(["missingSlots","confirmable"])
result["example"].update(missingSlots=[],confirmable=True)
op("playback",dict(**item,**source,sessionId="play1"),dict(playbackEvent="evt",expiresMs=2000000000000))
op("confirm",dict(**item,**snapshot,playbackEvent="evt"),dict(confirmation="c"))
op("batch",dict(items=[line]),dict(batch="b",lines=[row]))
op("status",dict(batch="b"),dict(lines=[dict(row,state="failed",reason="TIMEOUT")]))
op("retry",dict(batch="b",lineId="l",attempt="a"),dict(row,attempt="r",parent="a"))
op("cancel",dict(attempt="a"),dict(state="cancelled"))
op("review",dict(attempt="r",outputHash="mp4",passed=True,reason="OK"),dict(state="checking"))
op("deliver",dict(attempt="r"),dict(ticket="dl",outputHash="mp4",expiresMs=2000000000000))
op("download",dict(ticket="dl"),{})
paths["/v1/download"]["post"]["responses"]["200"]["content"]={"video/mp4":{"schema":{"type":"string","format":"binary"}}}
op("revoke",dict(assetHash="photo"),dict(revoked=True))

job=dict(**scope,**item,**snapshot,attempt="r",parent="a",trace="tr",stage="render",
         deadlineMs=2000000000000,adapter="fake",charge="compute")
task=schema(job)
task["$schema"]="https://json-schema.org/draft/2020-12/schema"
task["properties"]["stage"]["enum"]=["render","audit"]
task["properties"]["parent"]={"type":["string","null"],"minLength":1}
task["examples"]=[job]
for name,data in [("task",task),("openapi",api)]:
    text=json.dumps(data,ensure_ascii=False,indent=2).replace('"photo"','"'+hashlib.sha256(raw).hexdigest()+'"')
    (root/(name+".json")).write_bytes((text+"\n").encode())

# Phase one tests iterate POST-only paths. Extend the serialized baseline separately.
local = json.loads((root/"openapi.json").read_bytes())
shop = dict(name="测试门店", category="hotpot")
def shop_content(value):
    body = content(value)
    body["application/json"]["schema"]["properties"]["category"]["enum"] = ["hotpot"]
    return body

responses = dict(local["paths"]["/v1/upload"]["post"]["responses"])
responses["200"] = dict(description="OK", content=shop_content(dict(id="A", **shop)))
local["paths"]["/api/shops"] = dict(post=dict(
    operationId="createShop", parameters=upload["parameters"], responses=responses,
    requestBody=dict(required=True, content=shop_content(shop))))
local["paths"]["/api/shops/{id}"] = dict(get=dict(
    operationId="readShop", parameters=[{"in":"path","name":"id","required":True,
                                        "schema":schema("A")}],
    responses={**responses, "404":dict(description="Not found")}))
(root/"openapi.local.json").write_bytes((json.dumps(local, ensure_ascii=False, indent=2)+"\n").encode())
