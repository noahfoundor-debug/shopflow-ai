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
# Renderable subset only. Other historical recommendation templates remain valid.
identity = json.loads((root/"catalog.identity.json").read_bytes())
profiles = local["x-render-profiles"] = {}
for template_id, slots in (
    ("local-tour", ["storefront", "interior", "feature"]),
    ("hotpot-classic", ["pot", "dish", "storefront"]),
    ("hotpot-signature", ["storefront", "interior", "pot", "dish"]),
    ("bbq-tour", ["storefront", "interior", "dish"]),
    ("chinese_restaurant-tour", ["storefront", "interior", "dish"]),
    ("cafe_drinks-tour", ["storefront", "interior", "drink"]),
    ("ktv-tour", ["storefront", "interior", "room"]),
    ("billiards-tour", ["storefront", "interior", "amenity"]),
    ("board_games-tour", ["storefront", "interior", "amenity"]),
    ("bathhouse-tour", ["storefront", "interior", "lounge"]),
    ("bathhouse-relax", ["storefront", "interior", "amenity", "lounge"]),
):
    generic = template_id == "local-tour"
    category = "generic" if generic else template_id.split("-")[0]
    applicable = ([row["id"] for row in identity["tags"].values()] if generic else
                  [category, identity["legacy"][category]])
    profiles[template_id + "@1"] = dict(
        category=category, applicableCategories=applicable, replacement="crop",
        missingPolicy="preview_only", slots=[
            dict(slot=name, required=True, startMs=i*5000, endMs=(i+1)*5000)
            for i,name in enumerate(slots)],
        originalId="video:" + template_id,
        originalVersion=1, requiredSlots=slots, duration_ms=5000 * len(slots),
        aspect_ratio="9:16", requiresPerson=False)
# The historical recommendation also declares a non-rendered optional overlay.
profiles["hotpot-signature@1"]["slots"].append(
    dict(slot="person", required=False, startMs=15000, endMs=18000))
# Historical profile aliases only. shopEnabled describes the old rollout.
industries = local["x-industry-catalog"] = {
    "hotpot": dict(label="火锅", group="food_service", shopEnabled=True),
    "bathhouse": dict(label="洗浴中心", group="leisure", shopEnabled=True),
    "bbq": dict(label="烧烤", group="food_service", shopEnabled=True),
    "chinese_restaurant": dict(label="中餐", group="food_service", shopEnabled=True),
    "cafe_drinks": dict(label="茶饮咖啡", group="food_service", shopEnabled=True),
    "ktv": dict(label="KTV", group="leisure", shopEnabled=True),
    "billiards": dict(label="台球", group="leisure", shopEnabled=True),
    "board_games": dict(label="棋牌室", group="leisure", shopEnabled=True),
    "hotel": dict(label="酒店住宿", group="lodging", shopEnabled=False),
}
local["x-operational-catalog"] = dict(source="catalog.json", identities="catalog.identity.json",
    platform="catalog.platform.json", category="active tagId or resolved legacy key")

catalog = dict(industries=industries, templates=profiles)
(root / "industry-catalog.json").write_bytes(
    (json.dumps(catalog, ensure_ascii=False, indent=2) + "\n").encode())

# Proposed common intake record only. No route is registered.
example = dict(
    videoId="synthetic-01", tenant="t", revision=2, intake="manual_import",
    sourceRef="fixture:public-hall", sourceHash=hashlib.sha256(b"synthetic-01").hexdigest(),
    sourceIndustry=dict(group="leisure", category="bathhouse"),
    tags=dict(scenes=["interior", "lounge"], sellingPoints=["quiet", "spacious"],
              shots=["wide", "pan"], replaceableTypes=["storefront", "interior", "lounge"]),
    evidence=["synthetic fixture manifest", "public hall signage"], confidence=0.94,
    review="approved", history=[dict(revision=2, reviewer="reviewer-1", at=1800000000,
        field="tags.shots", before=["wide"], after=["wide", "pan"], reason="verified camera pan")],
    authorization=dict(grantId="fixture-grant", status="active", expires=1900000000,
                       scopes=["ingest", "generate"]),
    templates=[dict(templateVersion="bathhouse-tour@1", applicableCategories=["bathhouse"])])
draft = schema(example)
fields = draft["properties"]
fields["confidence"] = dict(type="number", minimum=0, maximum=1)
fields["sourceHash"]["pattern"] = "^[a-f0-9]{64}$"
fields["intake"]["enum"] = ["authorized_fetch", "manual_import"]
fields["review"]["enum"] = ["pending", "approved", "rejected"]
fields["authorization"]["properties"]["status"]["enum"] = ["missing", "active", "revoked", "expired"]
fields["authorization"]["required"] = ["status"]
for key in ("history", "templates"):
    fields[key]["minItems"] = 0
for tag in fields["tags"]["properties"].values():
    tag["minItems"] = 0
local["x-video-intake-draft"] = dict(schema=draft, example=example)

# Offline proposals, independent of the frozen API paths.
merchant = schema(dict(name="shop", groupId="g", tagId="t", catalogVersion=1,
    offer=dict(kind="service", title="tour", sellingPoints=["guided"], priceLimits=["weekday"]),
    assets=[dict(assetHash="h", mediaType="image", grantId="grant")]))
merchant["required"] = ["name", "groupId", "tagId", "catalogVersion"]
merchant["properties"]["offer"]["properties"]["kind"]["enum"] = [
    "product", "service", "package", "ticket", "event"]
template = schema(dict(templateVersion="demo@1", mode="specific", applicableTagIds=["t"],
    channels=["local"], objectives=["visit"], costMinor=1, grantId="grant",
    slots=[dict(slot="venue", required=True, mediaType="image", replacement="crop",
                startMs=0, endMs=5000, missing="block")]))
tp = template["properties"]
tp["mode"]["enum"] = ["specific", "cross", "generic"]
tp["applicableTagIds"]["minItems"] = 0
tp["costMinor"]["minimum"] = 0
sp = tp["slots"]["items"]["properties"]
sp["replacement"]["enum"] = ["crop", "fit", "overlay"]
sp["missing"]["enum"] = ["block", "omit", "keep_authorized_original"]
local["x-production-draft"] = dict(merchant=merchant, template=template)
fields["authorization"]["properties"]["channels"] = dict(type="array", minItems=1, items=schema("local"))
fields["usage"] = dict(type="string", enum=["reference", "production"])
draft["required"].append("usage")
example.update(usage="production")
example["authorization"]["channels"] = ["local"]

shop = dict(name="测试门店", category="hotpot")
def shop_content(value):
    body = content(value)
    body["application/json"]["schema"]["properties"]["category"].update(
        description="Resolve active tagId or legacy key against catalog.identity.json. No default.",
        **{"x-catalog-ref": "catalog.identity.json#/tags"})
    props = body["application/json"]["schema"]["properties"]
    props.update(groupId=schema("group"), tagId=schema("tag"), catalogVersion=schema(1))
    props["profile"] = dict(type="object", additionalProperties=False, required=[],
        properties={k:dict(type="string",maxLength=500)
                    for k in ("offer","sellingPoints","priceLimits","goal","channel")})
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
schemes = local["components"]["securitySchemes"]
for label in ("User", "Tenant"):
    schemes[label] = {"type":"apiKey", "in":"header", "name":"X-Dev-"+label}
dev = [{"User":[], "Tenant":[]}]
lp = local["paths"]
# Same-origin, development identity only. No platform mapping or static file route.
def lookup(item):
    return dict(type="object", additionalProperties=item)

def identity_entry(**extra):
    entry = schema(dict(id="id", aliases=["alias"], active=True, **extra))
    entry["properties"]["aliases"]["minItems"] = 0
    return entry

directory = schema(dict(catalogVersion=1, catalog=[dict(group="group", tags=["tag"],
    hook="hook", guide="guide", style="style")], identity=dict(version=1, sourceSha256="hash",
    groups={}, tags={}, legacy={})))
directory["properties"]["identity"]["properties"].update(
    groups=lookup(identity_entry()), tags=lookup(identity_entry(groupId="g")),
    legacy=lookup(schema("tagId")), sourceSha256=dict(type="string", pattern="^[0-9a-f]{64}$"))
lp["/api/industry-catalog"] = dict(get=dict(operationId="readIndustryCatalog", security=dev,
    responses={"200":dict(description="Operational catalog and internal identities",
                          content={"application/json":dict(schema=directory)}),
               "401":dict(description="Missing identity"), "403":dict(description="Forbidden")}))
video = dict(has_video=False, video_status="not_available")
record = dict(shop, id="A", tenant="t", owner="tester", created_at=1, photo_count=0, **video)
for path, method, status, extra in [
    ("/api/shops", "post", "201", dict(shop_token="example", token_header="X-Shop-Token", auth_note="dev")),
    ("/api/shops/{id}", "get", "200", dict(trace="tr"))]:
    endpoint = lp[path][method]
    endpoint["security"] = dev
    body = shop_content(dict(record, **extra))
    body["application/json"]["schema"]["properties"]["photo_count"]["minimum"] = 0
    endpoint["responses"] = {status:dict(description="Success", content=body)}
    for code in ("400","401","403","404","409","422"):
        endpoint["responses"][code] = dict(description="Local API error")
create = lp["/api/shops"]["post"]
create["requestBody"]["content"]["application/json"]["schema"]["properties"]["name"]["maxLength"] = 120
shops = lp["/api/shops/{id}"]
edit = shop_content(dict(category="hotpot"))
edit_schema = edit["application/json"]["schema"]
edit_schema.update(required=[],minProperties=1)
for field in ("groupId","tagId","catalogVersion"):
    del edit_schema["properties"][field]
shops["post"] = dict(operationId="updateShop", parameters=shops["get"]["parameters"],
    security=dev+[{"session":[]}], requestBody=dict(required=True,content=edit),
    responses=shops["get"]["responses"],
    description="Replace profile or change category. Changed category clears omitted profile. "
                "Keep uploads and invalidate prior confirmations and previews.")
shops["get"]["security"] = dev+[{"session":[]}]
for response in (create["responses"]["201"], shops["get"]["responses"]["200"]):
    item_schema = response["content"]["application/json"]
    for key in ("groupId","tagId","catalogVersion"):
        item_schema["schema"]["properties"][key]["readOnly"] = True
    item_schema["example"].update(tagId=identity["legacy"]["hotpot"],
        groupId=next(t["groupId"] for t in identity["tags"].values() if t["id"] == identity["legacy"]["hotpot"]),catalogVersion=identity["version"])

def projected(**fields):
    return dict(type="object", additionalProperties=True, required=list(fields),properties=fields)

def collection(item):
    return dict(type="array",items=item)

declaration = projected(template_version=schema("v"), category=schema("c"), duration_ms=schema(1),
    slots=collection(projected(slot=schema("s"),required=schema(True))),
    material_requirements=projected(required_slots=collection(schema("s"))))
for route, field, extra in [
    ("templates","templates",dict(applicableCategories=collection(schema("c")),
        replacement=schema("crop"),missingPolicy=schema("preview_only"))),
    ("recommend","recommendations",dict(covered_slots=collection(schema("s")),
        missing_slots=collection(schema("s")),has_video=schema(False),rank=schema(1)))]:
    entry = projected(**declaration["properties"],**extra)
    if route == "recommend":
        entry["properties"]["duration_ms"] = dict(type="integer",minimum=0)
    payload = projected(shop_id=schema("A"),category=schema("c"),**{field:collection(entry)})
    endpoint = dict(operationId="shop"+route.title(),parameters=shops["get"]["parameters"],
        security=shops["get"]["security"],responses={
            "200":dict(description="Shop-scoped "+field,content={"application/json":dict(schema=payload)}),
            "403":dict(description="Access denied")})
    resource = lp["/api/shops/{id}/"+route] = dict(get=endpoint)
    if route == "recommend":
        query = dict(type="object",required=[],additionalProperties=False,
                     properties={k:dict(type="array",minItems=1,items=dict(type="string",pattern="^[a-fA-F0-9]{64}$")) for k in ("photos","photo_hashes")})
        resource["post"] = dict(endpoint,operationId="recommendShopPhotos",
            requestBody=dict(content={"application/json":dict(schema=query)}))
for path in ("/v1/upload", "/v1/recommend"):
    endpoint = lp[path]["post"]
    endpoint["security"] = dev + [{"session":[]}]
    codes = {"400":"INVALID","404":"NOT_FOUND"}
    if path == "/v1/upload":
        codes.update({"413":"TOO_LARGE","415":"UNSUPPORTED_MEDIA"})
    for code, reason in codes.items():
        endpoint["responses"][code] = dict(description=reason, content=content(
            dict(trace="tr",code=reason,retryable=False)))
    for code, response in endpoint["responses"].items():
        if code != "200":
            error = response["content"]["application/json"]
            error["schema"]["properties"]["code"]["enum"] = [error["example"]["code"]]

# Keep the phase-one example valid. Only the named local extensions are optional.
rec = lp["/v1/recommend"]["post"]["responses"]["200"]["content"]["application/json"]["schema"]["properties"]
match = rec["matches"]["items"]["properties"]
hint = schema(dict(kind="slot", message="missing", slot="dish"))
hint["required"].remove("slot")
hint["properties"]["kind"]["enum"] = ["slot","photo_count","slot_tags","no_photos","template"]
hints = dict(type="array", items=hint)
flags = dict(has_video=dict(type="boolean", enum=[False]),
             video_status=dict(type="string", enum=["not_available"]))
photo = schema(dict(photo_id="p", sha256="h", slot="dish", format="png", width=1, height=1,
                    size=1, content_type="image/png", url="/", source="local", created_at=1))
photo["properties"]["sha256"]["pattern"] = "^[a-f0-9]{64}$"
upload_fields = schema(dict(slot="dish", sha256="h", size=1))
upload_fields["properties"]["file"] = dict(type="string", format="binary")
upload_fields["required"] = ["file"]
uploaded = schema(dict(id="p", shop_id="A", sha256="h", size=1, format="png", width=1,
                       height=1, slot="dish", filename="dish.png", content_type="image/png",
                       url="/", metadata_url="/", source="local", created_at=1, **video))
uploaded["properties"].update(flags, grant_id=dict(type="null"), expires_ms=dict(type="null"))
uploaded["required"] = list(uploaded["properties"])
uploaded["properties"]["sha256"] = photo["properties"]["sha256"]
success = dict(description="Photo", content={"application/json":dict(schema=uploaded)})
lp["/api/shops/{id}/photos"] = dict(post=dict(operationId="uploadShopPhoto", security=dev,
    parameters=lp["/api/shops/{id}"]["get"]["parameters"],
    requestBody=dict(required=True, content={"multipart/form-data":dict(schema=upload_fields)}),
    responses={"200":success, "201":success, "413":dict(description="PAYLOAD_TOO_LARGE"),
               "415":dict(description="UNSUPPORTED_MEDIA")}))
preview = schema(dict(shop_id="A", category="hotpot", video_note="note", **video))
preview["properties"].update(flags, video=dict(type="null"), original=dict(type=["string","null"]),
                             photos=dict(type="array", items=photo), count=dict(type="integer", minimum=0))
preview["required"] = list(preview["properties"])
flags = dict(has_video=dict(type="boolean"), video_status=dict(type="string",enum=["available","not_available"]))
rec.update(flags, video_note=schema("note"), photo_count=dict(type="integer", minimum=0),
           original_preview=preview, missing_hints=hints)
strings = dict(type="array", items=schema("slot"))
match.update(flags, template_id=schema("id"), template_name=schema("name"), rank=schema(1),
             score=dict(type="number", minimum=0, maximum=100), reasons=strings, covered_slots=strings,
             missing_slots=strings, missing_hints=hints, duration_ms=schema(1),
             aspect_ratio=dict(type="string", enum=["9:16","16:9"]))
rec["matches"]["items"]["allOf"] = [{
    "if":{"required":["has_video"],"properties":{"has_video":{"const":True}}},
    "then":{"required":["duration_ms","video_status"],"properties":{
        "sourceHash":{"pattern":"^[a-f0-9]{64}$"},"original":{"pattern":"^/v1/playback/media/"},
        "video_status":{"const":"available"}}},
    "else":{"properties":{"video_status":{"const":"not_available"}}}
}]
for op_name in ("preview","playback","confirm"):
    lp["/v1/"+op_name]["post"]["security"] = dev + [{"session":[]}]
lp["/v1/playback"]["post"]["parameters"].append({
    "in":"header","name":"X-Played-Ranges","required":True,
    "description":"JSON milliseconds from HTMLMediaElement.played after ended. Total gap <= min(250,max(150,round(duration_ms*0.02))).",
    "content":{"application/json":{"schema":dict(type="array",minItems=1,items=dict(
        type="array",minItems=2,maxItems=2,items=dict(type="number",minimum=0)))}}})
lp["/v1/playback/media/{token}"] = {
    method:dict(operationId=method+"OriginalMedia",security=[],parameters=[
        {"in":"path","name":"token","required":True,"schema":schema("token")},
        {"in":"header","name":"Range","schema":dict(type="string",pattern=r"^bytes=([0-9]+-[0-9]*|-[0-9]+)$")}],
        responses={str(k):dict(description=v) for k,v in [(200,"MP4"),(206,"Partial MP4"),(403,"Denied"),(416,"Unsatisfiable")]})
    for method in ("get","head")}
# Local batch fixtures share the baseline request shapes.
schemes["ShopToken"] = {"type":"apiKey", "in":"header", "name":"X-Shop-Token"}
batch_ops = {
    "batch": "Submit distinct confirmed items from one store at current revisions. Preserve input order.",
    "status": "Always read latest attempts even for the same key and body after refresh or restart. "
              "Do not cache responses. Store access permits redacted progress after revocation, never download.",
    "cancel": "Cancel only a current queued attempt. Read status again after mutation.",
    "retry": "Only current failed TIMEOUT, WORKER_LOST or RENDER_ERROR may spawn one queued child. "
             "Keep lineId and set parent to the old attempt. Replay the same child for the same key. "
             "A second derivation with another key conflicts (409). Refresh status after mutation.",
}
for name, description in batch_ops.items():
    endpoint = lp["/v1/"+name]["post"]
    endpoint["security"] = dev + [{"ShopToken":[]}, {"session":[]}]
    endpoint["description"] = (description + " Authenticate before key lookup using development headers "
        "or shop token (X-Shop-Token or Bearer). Scope keys by tenant, store, principal and operation. "
        "Changed body conflicts (409). Recheck access, grants and versions before replaying committed "
        "writes, including after restart. Async failure never recreates a batch. Uncommitted validation "
        "failures, rollbacks and transient 5xx are uncached. Repeat original key and body after transport "
        "failure. Only explicit fixtures simulate grants. B7 review and B8 download remain separate.")
    for code, reason in (("400","INVALID"), ("404","NOT_FOUND")):
        endpoint["responses"][code] = dict(description=reason, content=content(
            dict(trace="tr", code=reason, retryable=False)))
    for code, response in endpoint["responses"].items():
        if code != "200":
            error = response["content"]["application/json"]
            codes = [error["example"]["code"]]
            if name != "status" and code in ("403", "409"):
                codes.append({"403":"REVOKED", "409":"STALE_CONFIRMATION"}[code])
                response["description"] += (" or REVOKED (revoked or expired grant)" if code == "403"
                    else " or STALE_CONFIRMATION (old revision, changed snapshot or template)")
                error["examples"] = {c:dict(value=dict(error["example"], code=c)) for c in codes}
                del error["example"]
            error["schema"]["properties"]["code"]["enum"] = codes
            error["schema"]["properties"]["retryable"]["enum"] = [code in ("429","503")]

def batch_example(name, request=False):
    post = lp["/v1/"+name]["post"]
    body = post["requestBody"] if request else post["responses"]["200"]
    return body["content"]["application/json"]["example"]

batch_example("batch", True)["items"].append(dict(item="j", revision=2, confirmation="d"))
second = dict(item="j", revision=2, lineId="l2", attempt="a2", state="queued")
batch_example("batch")["lines"].append(second)
batch_example("status")["lines"].append(dict(second, reason="NONE"))
for name in ("batch", "status"):
    media = lp["/v1/"+name]["post"]["responses"]["200"]["content"]["application/json"]
    fields = media["schema"]["properties"]["lines"]["items"]
    if name == "batch":
        fields["required"].append("reason")
        for entry in media["example"]["lines"]:
            entry["reason"] = "NONE"
    fields["properties"]["reason"] = dict(type="string", minLength=1,
        description="Nonempty machine code. NONE for normal progress, CANCELLED for cancellation. "
                    "Only failed TIMEOUT, WORKER_LOST and RENDER_ERROR permit retry.")
batch_example("cancel", True)["attempt"] = "a2"
for name, state in (("cancel","cancelled"), ("retry","queued")):
    result = lp["/v1/"+name]["post"]["responses"]["200"]["content"]["application/json"]
    result["schema"]["properties"]["state"]["enum"] = [state]
# INT06 extends only the local copy. The opaque ticket is never a delivery ID.
from copy import deepcopy

sha_spec = dict(type="string", pattern="^[0-9a-f]{64}$")
sample_hash = "ab"*32
security = dev + [{"ShopToken":[]}, {"session":[]}]
guard = ("Authenticate before lookup. Recheck store, grant, current snapshot/version and file "
         "digest on every artifact access including replay. No default commercial grant. ")
key_rule = ("Keys scoped by tenant/store/principal/operation. Same body replays committed writes, "
            "different body conflicts. Do not cache rollbacks, validation failures or transient 5xx. ")
descriptions = {
    "review": "Human decision only. Require an authorized reviewer distinct from the submitter. "
              "Bind to current attempt and actual output SHA256 after server-only automatic pass.",
    "deliver": "Both reviews must pass on this attempt and output. Return an expiring ticket.",
    "download": "Recheck ticket and permissions every time. Accept video/mp4 (default) or application/json "
                "for its manifest. Never replay cached bytes after revocation.",
    "revoke": "Invalidate access to all derivatives of assetHash, including old preview links and tickets. "
              "An authorized repeat of the revocation itself is safe.",
}
errors = {k:deepcopy(v) for k,v in lp["/v1/batch"]["post"]["responses"].items() if k!="200"}
for name, description in descriptions.items():
    endpoint = lp["/v1/"+name]["post"]
    endpoint.update(security=security, description=guard+key_rule+description)
    endpoint["responses"].update(deepcopy(errors))
    request = endpoint["requestBody"]["content"]["application/json"]
    if name == "revoke":
        request["schema"]["properties"]["assetHash"] = sha_spec
    if name in ("review","deliver"):
        media = request if name=="review" else endpoint["responses"]["200"]["content"]["application/json"]
        media["schema"]["properties"]["outputHash"] = sha_spec
        media["example"]["outputHash"] = sample_hash

manifest = dict(deliveryId="d1", attempt="r", outputHash=sample_hash)
download = lp["/v1/download"]["post"]["responses"]["200"]["content"]
download.update(content(manifest))
download["application/json"]["schema"]["properties"]["outputHash"] = sha_spec
result = dict(attempt="r", outputHash=sample_hash, autoReview="passed", humanReview="pending",
              previewUrl="/api/shops/A/attempts/r/preview/short", deliveryId=None,
              canDownload=False, issues=[])
result_schema = schema(dict(result, issues=["REVOKED"]))
fields = result_schema["properties"]
for field in ("autoReview","humanReview"):
    fields[field]["enum"] = ["pending","passed","rejected"]
fields["issues"]["minItems"] = 0
fields["outputHash"] = dict(sha_spec, type=["string","null"])
fields["deliveryId"]["type"] = ["string","null"]
fields["previewUrl"] = dict(type=["string","null"],pattern=r"^/(?!/)[^\\\s]+$")
result_schema["allOf"] = [{
    "if":{"properties":{"canDownload":{"const":True}}},
    "then":{"properties":{"autoReview":{"const":"passed"}, "humanReview":{"const":"passed"},
                          "outputHash":{"type":"string"}, "deliveryId":{"type":"string"}}}
}]
result_responses = deepcopy(errors)
result_responses["200"] = dict(description="Current result", content={"application/json":dict(
    schema=result_schema, example=result)})
lp["/api/shops/{store}/attempts/{attempt}/result"] = dict(get=dict(
    operationId="attemptResult", security=security, responses=result_responses,
    parameters=[{"in":"path","name":key,"required":True,"schema":schema(key)}
                for key in ("store","attempt")],
    description=guard+"Read fresh metadata. Tenant comes from identity. Only authorized reviewers "
    "receive a short-lived same-origin authenticated previewUrl. Return null for unavailable hash, "
    "URL or ID. Redact revoked results and disable download. Issues are machine codes."))
(root/"openapi.local.json").write_bytes((json.dumps(local, ensure_ascii=False, indent=2)+"\n").encode())




def generate_intake(root, identity, schema, schemes, dev):
    def industry(name):
        row = identity["tags"][name]
        return dict(groupId=row["groupId"], tagId=row["id"])

    labels = dict(catalogVersion=identity["version"], industries=[industry("电影院")],
                  scenes=["lobby"], sellingPoints=["quiet"], shots=["wide"],
                  replaceableTypes=["interior"], evidence=["frame:1200"], confidence=0.94)
    source = dict(intake="manual_import", sourceRef="fixture:clip", sourceHash="a"*64,
                  sourceEvidence=["fixture:manifest"], grantId="grant1", usage="reference")
    corrected = dict(labels, sellingPoints=["quiet", "spacious"])
    edit = dict(expectedRevision=1, reason="verified signage", labels=corrected)
    event = dict(revision=2, actor="editor1", at=1800000000, reason=edit["reason"],
                 action="correct", before=labels, after=corrected)
    record = dict(**source, videoId="v1", tenant="demo", revision=1, labels=labels,
                  review="pending", history=[event])
    query = dict(shopId="A", channel="local", objective="visit", assetIds=["asset1"])
    hit = dict(videoId="v1", revision=3, templateVersion="tour@1", costMinor=100,
               reasons=["objective", "exact"])
    result = dict(status="matched", matches=[hit], missingSlots=["interior"])
    examples = dict(manual=dict(**source, labels=labels),
                    fetch=dict(source, grantId="grant2", intake="authorized_fetch", sourceRef="fixture:feed:1",
                               usage="production", labels=dict(labels, industries=[
                                   industry("电影院"), industry("博物馆")])),
                    correct=edit, review=dict(expectedRevision=2, decision="approved",
                                              reason="checked frames"),
                    pending=dict(record, history=[]),
                    corrected=dict(record, revision=2, labels=corrected), match=query,
                    matched=dict(result, missingSlots=[]),
                    empty=dict(status="no_match", matches=[], missingSlots=["interior"]))
    metadata = dict(title="Cinema tour", description="Lobby", subtitles="Welcome")
    staged = {k: source[k] for k in ("sourceRef", "sourceHash", "sourceEvidence")}
    option = dict(grantId="grant1", intake="manual_import", usage="reference",
                  expires=1900000000, **staged)
    registered = dict(option, intake="authorized_fetch", sourceRef="fixture:feed:1",
                      grantId="grant2", usage="production")
    examples.update(sources=dict(sources=[{k:v for k,v in option.items() if k not in staged},
                                          registered]), uploaded=staged,
                    autoManual=dict(source, metadata=metadata),
                    autoFetch={k:registered[k] for k in ("intake","grantId","sourceRef","usage")},
                    unknown=dict(record, history=[], labels=dict(labels, industries=[], scenes=[],
                        sellingPoints=[], shots=[], replaceableTypes=[], confidence=0.0,
                        evidence=["video:decoded"])))
    models = {}
    def model(name, example, **refs):
        obj = models[name] = schema(example)
        fields = obj["properties"]
        for key, target in refs.items():
            ref = {"$ref": "#/components/schemas/" + target}
            if isinstance(example[key], list):
                fields[key].update(items=ref, minItems=0)
            else:
                fields[key] = ref
        for key, choices in enums.items():
            if key in fields:
                fields[key]["enum"] = choices.split()
        if "sourceHash" in fields:
            fields["sourceHash"]["pattern"] = "^[a-f0-9]{64}$"
        if "reason" in fields:
            fields["reason"]["pattern"] = r"\S"
        return fields

    enums = dict(intake="manual_import authorized_fetch", usage="reference production",
                 review="pending approved rejected", decision="approved rejected",
                 action="correct approved rejected", status="matched no_match")
    fields = model("Labels", labels)
    fields["confidence"] = dict(type="number", minimum=0, maximum=1)
    for key in ("industries", "scenes", "sellingPoints", "shots", "replaceableTypes"):
        fields[key].update(minItems=0, uniqueItems=True)
    model("Metadata", metadata)
    models["Metadata"]["required"] = []
    models["Metadata"]["minProperties"] = 1
    model("Upload", dict(file="bytes", grantId="grant1", usage="reference"))["file"] = dict(
        type="string", format="binary")
    model("Staged", staged)
    model("Source", option)
    models["Source"]["required"] = ["grantId", "intake", "usage", "expires"]
    model("Sources", examples["sources"], sources="Source")
    model("Intake", dict(examples["manual"], metadata=metadata), labels="Labels", metadata="Metadata")
    models["Intake"]["required"] = ["intake", "sourceRef", "grantId", "usage"]
    for name in ("Source", "Staged", "Intake"):
        models[name]["properties"]["sourceRef"]["pattern"] = r"^[A-Za-z0-9_-]+(:[A-Za-z0-9_-]+)*$"
    model("Correction", edit, labels="Labels")
    model("Review", examples["review"])
    model("Event", event, before="Labels", after="Labels")
    model("Video", record, labels="Labels", history="Event")
    model("Query", query)["assetIds"].update(minItems=0, uniqueItems=True)
    model("Hit", hit)["costMinor"] = dict(type=["integer", "null"], minimum=0)
    model("Result", result, matches="Hit")["missingSlots"]["minItems"] = 0
    paths = {}
    def media(name):
        return {"application/json": dict(schema={"$ref": "#/components/schemas/"+name})}

    for path, method, op, request, response in [
        ("/api/video-sources", "get", "listVideoSources", None, "Sources"),
        ("/api/video-uploads", "post", "uploadVideo", "Upload", "Staged"),
        ("", "post", "intakeVideo", "Intake", "Video"),
        ("/{videoId}", "get", "getVideo", None, "Video"),
        ("/{videoId}/corrections", "post", "correctVideo", "Correction", "Video"),
        ("/{videoId}/reviews", "post", "reviewVideo", "Review", "Video"),
        ("/match", "post", "matchVideos", "Query", "Result"),
    ]:
        responses = {"200": dict(description="Success or identical replay", content=media(response))}
        if not path:
            responses["201"] = dict(description="Created", content=media(response))
        for code, error in [(400,"INVALID_REQUEST"), (401,"UNAUTHENTICATED"),
                            (403,"FORBIDDEN"), (404,"NOT_FOUND"), (409,"CONFLICT"),
                            (415,"UNSUPPORTED_MEDIA"), (422,"INVALID_LABELS")]:
            body = schema(dict(error=error))
            body["properties"]["error"]["enum"] = [error]
            responses[str(code)] = dict(description=error, content={"application/json":dict(schema=body)})
        operation = dict(operationId=op, responses=responses)
        if request:
            operation["requestBody"] = dict(required=True, content=media(request))
        if "{videoId}" in path:
            operation["parameters"] = [{"in":"path", "name":"videoId", "required":True,
                                        "schema":schema("id")}]
        if request in ("Correction", "Review"):
            operation["parameters"].append({
                "in": "header", "name": "Idempotency-Key", "required": False,
                "schema": dict(type="string", pattern=r"\S"),
                "description": "Authorize first. Replay successful identical JSON per tenant, actor, route and video. Changed body or stale new request returns 409."
            })
        if request == "Upload":
            operation["requestBody"]["content"] = {"multipart/form-data": media(request)["application/json"]}
            responses["201"] = responses.pop("200")
            responses["201"]["description"] = "Staged"
        paths[path if path.startswith("/api/") else "/api/videos"+path] = {method:operation}
    spec = dict(openapi="3.1.0", info=dict(title="Local video intake", version="1.0.0"),
                security=dev, components=dict(schemas=models, securitySchemes={
                    key:schemes[key] for key in dev[0]}), paths=paths)
    for filename, data in [("openapi.intake.json", spec), ("intake.examples.json", examples)]:
        (root/filename).write_bytes((json.dumps(data, indent=2, ensure_ascii=False)+"\n").encode())


generate_intake(root, identity, schema, schemes, dev)
