"""HTTP acceptance. Started only with --commit. Never dials port 8765.

No dependency install, model download, paid API, GPU, or external platform.
A missing route stays pending. Untested measures stay 未实测.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from copy import deepcopy
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
COMMIT_RE = re.compile(r"^[0-9a-f]{7,40}$")
LOW_CONFIDENCE = 0.79


class Refusal(Exception):
    pass


class Pending(Exception):
    pass


def refuse_port(port):
    if int(port) == 8765:
        raise Refusal("拒绝连接 127.0.0.1:8765")


def digest(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def business_code(payload):
    if not isinstance(payload, dict):
        return None
    for key in ("error", "code"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def placeholder(status, payload):
    if status in (405, 501):
        return True
    if business_code(payload) == "NOT_IMPLEMENTED":
        return True
    if status == 404 and business_code(payload) is None:
        return True
    return False


def decode(raw):
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def label_set(examples, identity, names, confidence):
    sample = examples["manual"]["labels"]
    industries = []
    for name in names:
        row = identity["tags"][name]
        industries.append({"groupId": row["groupId"], "tagId": row["id"]})
    return {
        "catalogVersion": identity["version"],
        "industries": industries,
        "scenes": list(sample["scenes"]),
        "sellingPoints": list(sample["sellingPoints"]),
        "shots": list(sample["shots"]),
        "replaceableTypes": list(sample["replaceableTypes"]),
        "evidence": list(sample["evidence"]),
        "confidence": confidence,
    }


def intake_from(examples, labels, ref, token, usage="reference"):
    sample = examples["manual"]
    return {
        "intake": "manual_import",
        "sourceRef": ref,
        "sourceHash": digest(token),
        "sourceEvidence": list(sample["sourceEvidence"]),
        "grantId": sample["grantId"],
        "usage": usage,
        "labels": labels,
    }


def review_body(examples, revision):
    sample = examples["review"]
    return {
        "expectedRevision": revision,
        "decision": sample["decision"],
        "reason": sample["reason"],
    }


def prepared_bodies(examples, identity):
    """Schema-valid probes. Blind inputs are not in this map."""
    correct = deepcopy(examples["correct"])
    query = deepcopy(examples["match"])
    unknown = intake_from(
        examples, label_set(examples, identity, (), 0.5),
        "fixture:qa07:unknown", "qa07-synthetic-authorized-empty-unknown")
    low = intake_from(
        examples, label_set(examples, identity, ("电影院",), LOW_CONFIDENCE),
        "fixture:qa07:low", "qa07-synthetic-authorized-empty-low")
    mixed = intake_from(
        examples, label_set(examples, identity, ("电影院", "博物馆"), 0.94),
        "fixture:qa07:mixed", "qa07-synthetic-authorized-empty-mixed")
    duplicate = intake_from(
        examples, label_set(examples, identity, ("电影院",), 0.94),
        "fixture:qa07:duplicate", "qa07-synthetic-authorized-empty-duplicate")
    conflict = dict(deepcopy(duplicate), sourceRef="fixture:qa07:duplicate-other")
    reference = intake_from(
        examples, label_set(examples, identity, ("电影院",), 0.94),
        "fixture:qa07:reference", "qa07-synthetic-authorized-empty-reference")
    concurrent = intake_from(
        examples, label_set(examples, identity, ("电影院",), 0.94),
        "fixture:qa07:concurrent", "qa07-synthetic-authorized-empty-concurrent")
    tenant = intake_from(
        examples, label_set(examples, identity, ("博物馆",), 0.94),
        "fixture:qa07:tenant", "qa07-synthetic-authorized-empty-tenant")
    return {
        "Intake": {
            "unknown": unknown,
            "low": low,
            "mixed": mixed,
            "duplicate": duplicate,
            "conflict": conflict,
            "reference": reference,
            "concurrent": concurrent,
            "tenant": tenant,
            "unauth": deepcopy(examples["manual"]),
        },
        "Correction": {"concurrent": correct},
        "Review": {"approve": review_body(examples, 1)},
        "Query": {"match": query},
    }


class Client:
    def __init__(self, port):
        refuse_port(port)
        self.port = int(port)

    def call(self, method, path, body=None, headers=None, timeout=30):
        refuse_port(self.port)
        from http.client import HTTPConnection
        conn = HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def post_json(self, path, payload, headers):
        head = {"Content-Type": "application/json"}
        if headers:
            head.update(headers)
        raw_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        status, raw = self.call("POST", path, raw_body, head)
        return status, decode(raw), raw

    def get(self, path, headers):
        status, raw = self.call("GET", path, headers=headers)
        return status, decode(raw), raw


def dev_headers(tenant="qa07"):
    return {"X-Dev-User": "qa07", "X-Dev-Tenant": tenant}


def ensure_business(status, payload):
    if placeholder(status, payload):
        raise Pending("%s %s" % (status, business_code(payload) or "无业务码"))
    return status, payload


def error_is(payload, code):
    return isinstance(payload, dict) and set(payload) == {"error"} and payload.get("error") == code


def open_created(status, payload):
    ensure_business(status, payload)
    if status == 403:
        raise Pending("403 契约没有授权种子操作")
    if status != 201 or not isinstance(payload, dict) or not payload.get("videoId"):
        raise Refusal("首次入库 %s" % status)
    return payload


def assert_fresh(video):
    if video.get("revision") != 1 or video.get("review") != "pending" or video.get("history") != []:
        raise Refusal("新记录不是 revision=1、pending、空历史")


def industries_of(video):
    return video["labels"]["industries"]


def same_industries(video, body):
    if industries_of(video) != body["labels"]["industries"]:
        raise Refusal("入库改写了行业")


class Service:
    def __init__(self, commit):
        if not COMMIT_RE.fullmatch(commit or ""):
            raise Refusal("后端提交不是本地对象摘要")
        self.commit = commit
        self.proc = None
        self.dirs = []

    def start(self):
        full = subprocess.run(
            ["git", "rev-parse", "--verify", self.commit + "^{commit}"],
            cwd=ROOT, capture_output=True, text=True,
        )
        if full.returncode != 0:
            raise Pending("提交不在本地，未 fetch")
        work = Path(tempfile.mkdtemp(prefix="qa07-src-"))
        data = Path(tempfile.mkdtemp(prefix="qa07-data-"))
        self.dirs.extend((work, data))
        archive = work / "source.zip"
        packed = subprocess.run(
            ["git", "archive", "--format=zip", "-o", str(archive), full.stdout.strip()],
            cwd=ROOT, capture_output=True, text=True,
        )
        if packed.returncode != 0:
            raise Refusal("无法归档提交")
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(work)
        server = work / "services" / "api" / "server.py"
        if not server.is_file():
            raise Pending("提交里没有 services/api/server.py")
        env = {key: value for key, value in os.environ.items() if not key.startswith("SHOPFLOW_")}
        command = [
            sys.executable, "-B", str(server),
            "--host", "127.0.0.1", "--port", "0", "--data-dir", str(data),
        ]
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        self.proc = subprocess.Popen(
            command, cwd=str(work), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, creationflags=flags,
        )
        holder = {}
        errors = []

        def read_out():
            holder["line"] = self.proc.stdout.readline() if self.proc.stdout else ""

        def drain(pipe):
            try:
                for line in iter(pipe.readline, ""):
                    errors.append(line)
                    del errors[:-30]
            except Exception:
                return

        threading.Thread(target=drain, args=(self.proc.stderr,), daemon=True).start()
        thread = threading.Thread(target=read_out, daemon=True)
        thread.start()
        thread.join(20)
        detail = "".join(errors).strip()
        if thread.is_alive():
            raise Refusal("等待监听超时 " + detail[-400:])
        line = holder.get("line", "")
        if self.proc.poll() is not None:
            raise Refusal("进程退出 " + detail[-400:])
        match = re.fullmatch(r"LISTENING http://127\.0\.0\.1:(\d+)", (line or "").strip())
        if not match:
            raise Refusal("没有监听地址 " + detail[-400:])
        port = int(match.group(1))
        refuse_port(port)
        self.client = Client(port)
        print("服务", full.stdout.strip()[:12], "端口", port)
        return self.client

    def stop(self):
        proc = self.proc
        if proc is not None and proc.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    capture_output=True,
                )
            else:
                proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        for folder in self.dirs:
            shutil.rmtree(folder, ignore_errors=True)


def case_unauth(client, bodies, outcome):
    status, payload, _ = client.post_json("/api/videos", bodies["Intake"]["unauth"], None)
    ensure_business(status, payload)
    if status != 401 or not error_is(payload, "UNAUTHENTICATED"):
        raise Refusal("未认证响应 %s" % status)
    outcome.ok("未认证")


def case_unknown(client, bodies, examples, identity, outcome):
    body = bodies["Intake"]["unknown"]
    status, payload, _ = client.post_json("/api/videos", body, dev_headers())
    video = open_created(status, payload)
    assert_fresh(video)
    if industries_of(video):
        raise Refusal("未知行业被写成行业")
    hotpot = identity["tags"]["火锅"]["id"]
    if any(item.get("tagId") == hotpot for item in industries_of(video)):
        raise Refusal("未知行业落到火锅")
    outcome.measure("未知不落火锅", 待审=video["review"])
    status, payload, _ = client.post_json(
        "/api/videos/%s/reviews" % quote(video["videoId"]),
        bodies["Review"]["approve"], dev_headers())
    ensure_business(status, payload)
    if status == 403:
        raise Pending("403 契约没有角色字段，无法指定复核员")
    if status != 422 or not error_is(payload, "INVALID_LABELS"):
        raise Refusal("未知行业批准 %s" % status)
    outcome.ok("未知不落火锅")


def case_low(client, bodies, outcome):
    body = bodies["Intake"]["low"]
    status, payload, _ = client.post_json("/api/videos", body, dev_headers())
    video = open_created(status, payload)
    assert_fresh(video)
    same_industries(video, body)
    if video["review"] != "pending":
        raise Refusal("低置信新记录不是待审")
    outcome.measure("低置信不自动批准", 待审=video["review"])
    outcome.ok("低置信不自动批准")


def case_mixed(client, bodies, outcome):
    body = bodies["Intake"]["mixed"]
    status, payload, _ = client.post_json("/api/videos", body, dev_headers())
    video = open_created(status, payload)
    assert_fresh(video)
    same_industries(video, body)
    if len(industries_of(video)) < 2 or video["review"] != "pending":
        raise Refusal("混合行业未保持待审")
    outcome.measure("混合保持待审", 待审=video["review"])
    outcome.ok("混合保持待审")


def case_duplicate(client, bodies, outcome):
    body = bodies["Intake"]["duplicate"]
    status, payload, _ = client.post_json("/api/videos", body, dev_headers())
    video = open_created(status, payload)
    assert_fresh(video)
    status, replay, _ = client.post_json("/api/videos", body, dev_headers())
    ensure_business(status, replay)
    if status != 200 or replay.get("videoId") != video["videoId"] or replay.get("revision") != 1:
        raise Refusal("相同请求重放 %s" % status)
    status, conflict, _ = client.post_json("/api/videos", bodies["Intake"]["conflict"], dev_headers())
    ensure_business(status, conflict)
    if status != 409 or not error_is(conflict, "CONFLICT"):
        raise Refusal("异体同摘要 %s" % status)
    status, current, _ = client.get("/api/videos/%s" % quote(video["videoId"]), dev_headers())
    ensure_business(status, current)
    if status != 200 or current.get("sourceRef") != body["sourceRef"] or current.get("grantId") != body["grantId"]:
        raise Refusal("冲突后合并了另一份入库")
    outcome.measure("重复导入", 待审=current.get("review", "未实测"))
    outcome.ok("重复导入")


def case_tenant(client, bodies, outcome):
    body = bodies["Intake"]["tenant"]
    status, payload, _ = client.post_json("/api/videos", body, dev_headers())
    video = open_created(status, payload)
    status, other, _ = client.get(
        "/api/videos/%s" % quote(video["videoId"]), dev_headers("qa07-other"))
    ensure_business(status, other)
    if isinstance(other, dict) and ("sourceEvidence" in other or "labels" in other):
        raise Refusal("跨租户响应带了视频内容")
    if status != 403 or not error_is(other, "FORBIDDEN"):
        raise Refusal("跨租户 %s" % status)
    outcome.ok("隔店跨租户")


def case_concurrent(client, bodies, outcome):
    body = bodies["Intake"]["concurrent"]
    status, payload, _ = client.post_json("/api/videos", body, dev_headers())
    video = open_created(status, payload)
    assert_fresh(video)
    correction = dict(bodies["Correction"]["concurrent"], expectedRevision=video["revision"])
    barrier = threading.Barrier(2)
    found = []
    errors = []
    lock = threading.Lock()

    def once():
        try:
            barrier.wait(10)
            result = client.post_json(
                "/api/videos/%s/corrections" % quote(video["videoId"]),
                correction, dev_headers())
        except Exception as exc:
            with lock:
                errors.append(exc)
            return
        with lock:
            found.append(result)

    threads = [threading.Thread(target=once) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    if errors:
        raise Refusal("并发请求失败")
    if len(found) != 2:
        raise Refusal("并发请求没有两条响应")
    for status, response, _ in found:
        if placeholder(status, response):
            raise Pending("%s %s" % (status, business_code(response) or "无业务码"))
        if status == 403:
            raise Pending("403 契约没有角色字段，无法指定运营")
    statuses = sorted(item[0] for item in found)
    if statuses == [200, 200]:
        raise Refusal("两个旧版本都写入了")
    if statuses != [200, 409]:
        raise Refusal("并发结果 %s" % statuses)
    saved = next(item[1] for item in found if item[0] == 200)
    rejected = next(item[1] for item in found if item[0] == 409)
    if not error_is(rejected, "CONFLICT"):
        raise Refusal("并发冲突体")
    if saved.get("revision") != video["revision"] + 1 or saved.get("review") != "pending":
        raise Refusal("纠错后版本或待审状态不对")
    history = saved.get("history") or []
    if not history:
        raise Refusal("纠错没有历史")
    event = history[-1]
    outcome.measure(
        "纠错版本并发",
        待审=saved.get("review"),
        纠正前=json.dumps(event.get("before", {}).get("sellingPoints"), ensure_ascii=False),
        纠正后=json.dumps(event.get("after", {}).get("sellingPoints"), ensure_ascii=False),
    )
    if event.get("action") != "correct" or event.get("before") != video["labels"] or event.get("after") != correction["labels"]:
        raise Refusal("纠错前后快照不对")
    outcome.ok("纠错版本并发")


def case_reference(client, bodies, outcome):
    body = bodies["Intake"]["reference"]
    status, payload, _ = client.post_json("/api/videos", body, dev_headers())
    video = open_created(status, payload)
    if video.get("usage") != "reference":
        raise Refusal("参考用途被改成生产")
    status, reviewed, _ = client.post_json(
        "/api/videos/%s/reviews" % quote(video["videoId"]),
        review_body_for(bodies, video["revision"]), dev_headers())
    ensure_business(status, reviewed)
    if status == 403:
        raise Pending("403 契约没有角色字段，无法指定复核员")
    if status != 200 or reviewed.get("review") != "approved":
        raise Refusal("参考片复核 %s" % status)
    status, matched, _ = client.post_json("/api/videos/match", bodies["Query"]["match"], dev_headers())
    ensure_business(status, matched)
    if status == 403:
        outcome.measure("参考禁直产", 匹配结果="403")
        raise Pending("403 契约没有门店成员字段")
    if status == 404:
        outcome.measure("参考禁直产", 匹配结果="404")
        raise Pending("404 契约没有门店操作")
    if status != 200:
        raise Refusal("匹配 %s" % status)
    ids = [item.get("videoId") for item in matched.get("matches") or []]
    outcome.measure("参考禁直产", 匹配结果=matched.get("status") or "无状态")
    if video["videoId"] in ids:
        raise Refusal("参考素材进入匹配")
    raise Pending("匹配结果未单独证明参考用途被排除")


def review_body_for(bodies, revision):
    body = dict(bodies["Review"]["approve"])
    body["expectedRevision"] = revision
    return body


def exercise(client, bodies, examples, identity, outcome):
    cases = (
        ("未认证", lambda: case_unauth(client, bodies, outcome)),
        ("未知不落火锅", lambda: case_unknown(client, bodies, examples, identity, outcome)),
        ("低置信不自动批准", lambda: case_low(client, bodies, outcome)),
        ("混合保持待审", lambda: case_mixed(client, bodies, outcome)),
        ("重复导入", lambda: case_duplicate(client, bodies, outcome)),
        ("纠错版本并发", lambda: case_concurrent(client, bodies, outcome)),
        ("隔店跨租户", lambda: case_tenant(client, bodies, outcome)),
        ("参考禁直产", lambda: case_reference(client, bodies, outcome)),
    )
    for name, fn in cases:
        try:
            fn()
        except Pending as exc:
            outcome.pend(name, str(exc))
        except Refusal as exc:
            outcome.fail(name, str(exc))
        except Exception as exc:
            outcome.fail(name, str(exc))


def run_live(commit, examples, identity, outcome):
    bodies = prepared_bodies(examples, identity)
    service = Service(commit)
    try:
        client = service.start()
    except Pending as exc:
        outcome.pend("实机", str(exc))
        return
    except Refusal as exc:
        outcome.fail("实机", str(exc))
        return
    try:
        exercise(client, bodies, examples, identity, outcome)
    finally:
        service.stop()
