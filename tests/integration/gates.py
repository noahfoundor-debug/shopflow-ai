"""Real HTTP workflow assertions. Continue independent probes after a failed gate."""
from hashlib import sha256
from http.client import HTTPConnection
from io import BytesIO
from PIL import Image, ImageDraw
from playback import verify


def pot_png():
    image = Image.new("RGB", (1080, 1440), "#f0dcc1")
    draw = ImageDraw.Draw(image)
    draw.ellipse((60,240,1020,1200), "#a32811", "#333333", 42)
    draw.arc((190,300,880,1140), 90, 270, "gold", 35)
    buf = BytesIO()
    image.save(buf, "PNG")
    return buf.getvalue()


def workflow(store, assets, video, port, request, multipart, classic):
    failures = []

    def check(name, fn):
        try:
            fn()
            print("PASS", name)
        except Exception as error:
            failures.append(name)
            print("FAIL", name, type(error).__name__)

    assert classic["missing_slots"] == ["pot"]
    raw = pot_png()
    meta = request(f"/api/shops/{store}/photos", *multipart({"slot":"pot"},raw,"pot"), status=201)
    assert meta["slot"] == "pot" and meta["sha256"] == sha256(raw).hexdigest()
    assets["pot"] = meta["sha256"]
    req = dict(tenant="t", store=store, photos=list(assets.values()), industry="火锅")
    result = request("/v1/recommend", req)
    match = next(m for m in result["matches"] if m["template_id"] == "hotpot-classic")
    assert not match["missing_slots"] and not match["missing_hints"]
    assert all(s["available"] and assets[s["slot"]] in s["candidates"]
               for s in match["slots"] if s["required"])
    print("PASS pot supplied and missing slots cleared")
    bindings = [dict(slot=k, assetHash=assets[k], crop="0,0,1,1") for k in ("pot","dish","storefront")]
    snapshot = dict(bindings=bindings, paramsHash="fixture")
    source = sha256(video.read_bytes()).hexdigest() if video else match["sourceHash"]

    def preview(item, revision=0):
        scope = dict(tenant="t",store=store,item=item,originalId=match["originalId"],
                     originalVersion=match["originalVersion"],sourceHash=source,
                     templateVersion=match["templateVersion"])
        pv = request("/v1/preview", dict(scope, **snapshot, expectedRevision=revision))
        assert pv["revision"] == revision+1 and pv["item"] == item
        return dict(scope, revision=pv["revision"]), pv

    def playback(scope, pv, ranges, status=200):
        return request("/v1/playback", dict(scope,sessionId=pv["sessionId"]), played=ranges,status=status)

    def photo():
        scope, pv = preview("photo")
        check("photo playback denied", lambda: playback(scope,pv,[[0,15000]],"reject"))
        assert pv["confirmable"] is False

    def recommended():
        assert match["has_video"] and match["sourceHash"] == source
        assert match["original"].startswith("/") and "/photos/" not in match["original"]
        assert match["duration_ms"] == 15000

    def partial(item):
        scope, pv = preview(item)
        path = pv["original"]
        assert path.startswith("/v1/playback/media/")
        content = video.read_bytes()

        def part(method, start):
            conn = HTTPConnection("127.0.0.1",port,timeout=5)
            try:
                conn.request(method,path,headers={"Range":f"bytes={start}-{start+99}"})
                res = conn.getresponse()
                body = res.read()
                print(method, start, res.status, len(body))
                assert res.status == 206
                assert res.getheader("Content-Range") == f"bytes {start}-{start+99}/{len(content)}"
                assert body == (b"" if method=="HEAD" else content[start:start+100])
            finally:
                conn.close()

        part("HEAD",0)
        part("GET",0)
        if item == "partial":
            playback(scope,pv,[[0,15000]],"reject")
            return
        part("GET",100)
        part("GET",5000)
        part("HEAD",0)

    def complete():
        scope, pv = preview("complete")
        assert pv["confirmable"] and pv["original"].startswith("/v1/playback/media/")
        ranges = verify(video, f"http://127.0.0.1:{port}"+pv["original"])
        assert len(ranges)==1 and ranges[0][0]<=100 and abs(ranges[0][1]-15000)<=100
        check("middle gap denied after real transfer",lambda: playback(scope,pv,[[0,2000],[12000,15000]],"reject"))
        event = playback(scope,pv,ranges)["playbackEvent"]
        old = dict(scope, **snapshot, playbackEvent=event)
        snapshot["paramsHash"] = "revised"
        scope, pv = preview("complete",scope["revision"])
        check("old event rejected after revision", lambda: request("/v1/confirm",old,status="reject"))
        ranges = verify(video, f"http://127.0.0.1:{port}"+pv["original"])
        assert len(ranges)==1 and ranges[0][0]<=100 and abs(ranges[0][1]-15000)<=100
        event = playback(scope,pv,ranges)["playbackEvent"]
        body = dict(scope, **snapshot, playbackEvent=event)
        assert request("/v1/confirm",body)["confirmation"]
        request("/v1/confirm",body,status="reject")

    if video:
        check("video recommendation",recommended)
        check("100 bytes cannot issue playbackEvent",lambda: partial("partial"))
        check("multi-range resume",lambda: partial("resume"))
        check("native ended, revision and single confirmation",complete)
    else:
        check("photo not confirmable",photo)
    if failures:
        raise SystemExit("FAIL or blocked: "+", ".join(failures))
