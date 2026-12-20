"""HTTP acceptance against commit a9d3f2f only. Never dials port 8765.

No dependency install, model download, paid API, GPU, or external platform.
A legacy 404 uses code, not the intake error field, and stays pending.
Untested measures stay 未实测. Example grants are never sent.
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

import contract_io

ROOT = contract_io.ROOT
COMMIT = contract_io.CONTRACT
LOW_CONFIDENCE = 0.79
EXAMPLE_GRANTS = ("grant1", "grant2")
FORGED_GRANT = "forged-grant"
FORGED_HASH = "b" * 64
CASES = (
    "未认证",
    "来源列表",
    "手工上传路径",
    "授权获取路径",
    "无效媒体",
    "伪造摘要",
    "伪造授权",
    "同源异体",
    "未知先纠正",
    "混合或低置信待审",
    "纠错幂等",
    "复核幂等",
    "撤权优先",
    "匹配不授予生产权限",
    "参考禁直产",
    "缺绑定禁直产",
    "隔店跨租户",
    "文本证据",
    "视频内容",
)
PERMISSION_KEYS = {"generate", "payment", "productionGrant", "canGenerate", "canPay"}


class Refusal(Exception):
    pass


class Pending(Exception):
    pass


def refuse_port(port):
    if int(port) == 8765:
        raise Refusal("拒绝连接 127.0.0.1:8765")


def digest(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def intake_error(payload):
    return isinstance(payload, dict) and isinstance(payload.get("error"), str) and payload.get("error").strip()


def business_code(payload):
    if not isinstance(payload, dict):
        return None
    for key in ("error", "code"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def placeholder(status, payload):
    """405, 501, NOT_IMPLEMENTED, and a 404 without an intake error stay pending.

    The current server reports a missing route as 404 with code, not error.
    """
    if status in (405, 501):
        return True
    if business_code(payload) == "NOT_IMPLEMENTED":
        return True
    if status == 404 and not intake_error(payload):
        return True
    return False


def error_is(payload, code):
    return isinstance(payload, dict) and set(payload) == {"error"} and payload.get("error") == code


def observed(status, payload):
    if not isinstance(payload, dict):
        return "%s 无业务体" % status
    if intake_error(payload):
        return "%s error=%s" % (status, payload.get("error"))
    code = payload.get("code")
    if isinstance(code, str) and code.strip():
        return "%s code=%s" % (status, code)
    return "%s 无业务码" % status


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
    return {
        "intake": "manual_import",
        "sourceRef": ref,
        "sourceHash": digest(token),
        "sourceEvidence": list(examples["manual"]["sourceEvidence"]),
        "grantId": "local-probe",
        "usage": usage,
        "labels": labels,
    }


def minimal_body(ref="fixture:qa07:probe", grant_id="local-probe", usage="reference", intake="manual_import"):
    return {
        "intake": intake,
        "sourceRef": ref,
        "grantId": grant_id,
        "usage": usage,
    }


def review_body(examples, revision):
    sample = examples["review"]
    return {
        "expectedRevision": revision,
        "decision": sample["decision"],
        "reason": sample["reason"],
    }


def prepared_bodies(examples, identity):
    """Schema-valid probes. Grants are local-probe, never the published examples."""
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
        "fixture:qa07:reference", "qa07-synthetic-authorized-empty-reference",
        usage="reference")
    forged = dict(minimal_body("fixture:qa07:forged", FORGED_GRANT), sourceHash=FORGED_HASH)
    return {
        "Intake": {
            "unknown": unknown,
            "low": low,
            "mixed": mixed,
            "duplicate": duplicate,
            "conflict": conflict,
            "reference": reference,
            "forged": forged,
            "plain": minimal_body(),
        },
        "Correction": {"concurrent": correct},
        "Review": {"approve": review_body(examples, 1)},
        "Query": {"match": query},
    }


def encode_multipart(grant_id, usage, filename, content):
    boundary = "qa07boundary7k"
    chunks = []
    for name, value in (("grantId", grant_id), ("usage", usage)):
        chunks.append(
            ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (boundary, name, value)).encode("utf-8")
        )
    head = (
        "--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"%s\"\r\n"
        "Content-Type: application/octet-stream\r\n\r\n" % (boundary, filename)
    ).encode("utf-8")
    chunks.append(head + content + b"\r\n")
    chunks.append(("--%s--\r\n" % boundary).encode("utf-8"))
    body = b"".join(chunks)
    return body, {"Content-Type": "multipart/form-data; boundary=%s" % boundary}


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

    def post_form(self, path, body, headers):
        status, raw = self.call("POST", path, body, headers)
        return status, decode(raw), raw

    def get(self, path, headers):
        status, raw = self.call("GET", path, headers=headers)
        return status, decode(raw), raw


def dev_headers(tenant="qa07"):
    return {"X-Dev-User": "qa07", "X-Dev-Tenant": tenant}


class Service:
    def __init__(self, commit):
        if commit != COMMIT:
            raise Refusal("后端提交不能换成别的提交")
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


def usable_grants(sources):
    found = []
    for item in sources:
        if not isinstance(item, dict):
            continue
        grant_id = item.get("grantId")
        if isinstance(grant_id, str) and grant_id not in EXAMPLE_GRANTS:
            found.append(item)
    return found


def ffmpeg_absent():
    return shutil.which("ffmpeg") is None


def created_video(status, payload):
    if status not in (200, 201) or not isinstance(payload, dict):
        return None
    if not payload.get("videoId"):
        return None
    return payload


def permission_leak(payload):
    if not isinstance(payload, dict):
        return False
    if PERMISSION_KEYS & set(payload):
        return True
    for item in payload.get("matches") or []:
        if isinstance(item, dict) and PERMISSION_KEYS & set(item):
            return True
    return False


def survey(client, api, examples, identity, outcome):
    headers = dev_headers()
    plain = minimal_body()
    notes = {}

    status, payload, _ = client.post_json("/api/videos", plain, None)
    notes["未认证"] = observed(status, payload)
    if placeholder(status, payload):
        outcome.pend("未认证", "未提供路由 " + notes["未认证"])
    elif status == 401 and error_is(payload, "UNAUTHENTICATED"):
        outcome.ok("未认证")
    else:
        outcome.fail("未认证", notes["未认证"])

    status, payload, _ = client.get("/api/video-sources", headers)
    notes["来源列表"] = observed(status, payload)
    sources = None
    if placeholder(status, payload) or status == 404:
        outcome.pend("来源列表", "未提供路由 " + notes["来源列表"])
    elif status == 200 and isinstance(payload, dict):
        try:
            contract_io.validate(payload, contract_io.resolved_model(api, "Sources"))
        except AssertionError:
            outcome.fail("来源列表", "200 响应不符合 Sources")
        else:
            outcome.ok("来源列表")
            sources = payload["sources"]
    else:
        outcome.fail("来源列表", notes["来源列表"])

    form, form_headers = encode_multipart("local-probe", "reference", "qa07-invalid.bin", b"qa07-not-a-video")
    form_headers.update(headers)
    status, payload, _ = client.post_form("/api/video-uploads", form, form_headers)
    notes["上传"] = observed(status, payload)

    forged = dict(minimal_body("fixture:qa07:forged-hash"), sourceHash=FORGED_HASH)
    status, payload, _ = client.post_json("/api/videos", forged, headers)
    notes["伪造摘要"] = observed(status, payload)

    forged_grant = minimal_body("fixture:qa07:forged-grant", FORGED_GRANT)
    status, payload, _ = client.post_json("/api/videos", forged_grant, headers)
    notes["伪造授权"] = observed(status, payload)
    forged_auth_status, forged_auth_body = status, payload

    other = dict(minimal_body("fixture:qa07:other-body"), sourceHash=FORGED_HASH)
    status, payload, _ = client.post_json("/api/videos", other, headers)
    notes["同源异体"] = observed(status, payload)

    unknown = dict(plain, sourceRef="fixture:qa07:unknown-auto", metadata={"title": "合成室内空镜"})
    status, payload, _ = client.post_json("/api/videos", unknown, headers)
    notes["未知"] = observed(status, payload)
    unknown_video = created_video(status, payload)

    correction = dict(deepcopy(examples["correct"]), expectedRevision=1)
    corr_headers = dict(headers, **{"Idempotency-Key": "qa07-correct-same"})
    status, payload, _ = client.post_json("/api/videos/qa07-missing/corrections", correction, corr_headers)
    notes["纠错"] = observed(status, payload)

    review = review_body(examples, 1)
    review_headers = dict(headers, **{"Idempotency-Key": "qa07-review-same"})
    status, payload, _ = client.post_json("/api/videos/qa07-missing/reviews", review, review_headers)
    notes["复核"] = observed(status, payload)

    status, payload, _ = client.post_json("/api/videos/match", deepcopy(examples["match"]), headers)
    notes["匹配"] = observed(status, payload)
    match_status, match_body = status, payload

    status, payload, _ = client.get("/api/videos/qa07-missing", dev_headers("qa07-other"))
    notes["隔店"] = observed(status, payload)

    legacy = all(("code=" in item) or item.endswith("无业务体") or item.endswith("无业务码") for item in (
        notes["来源列表"], notes["上传"], notes["未知"], notes["匹配"],
    ))
    mounted = sources is not None or not legacy
    if not mounted:
        finish_unmounted(outcome, notes, forged_auth_status, forged_auth_body, match_status, match_body)
        return
    finish_mounted(
        outcome, notes, sources, identity, unknown_video,
        forged_auth_status, forged_auth_body, match_status, match_body,
    )


def finish_unmounted(outcome, notes, forged_status, forged_body, match_status, match_body):
    if permission_leak(match_body):
        outcome.fail("匹配不授予生产权限", "响应带了生成或付款字段")
    else:
        outcome.pend("匹配不授予生产权限", "未提供路由 " + notes["匹配"])
    pairs = (
        ("手工上传路径", "未提供路由 " + notes["上传"] + "，且本机没有可解码合成视频"),
        ("授权获取路径", "未提供路由 " + notes["未知"]),
        ("无效媒体", "未提供路由 " + notes["上传"]),
        ("伪造摘要", "未提供路由 " + notes["伪造摘要"]),
        ("同源异体", "未提供路由 " + notes["同源异体"] + "，没有两份已接受正文"),
        ("未知先纠正", "未提供路由 " + notes["未知"]),
        ("混合或低置信待审", "未提供路由 " + notes["未知"] + "，没有分类结果"),
        ("纠错幂等", "未提供路由 " + notes["纠错"] + "，契约未声明 Idempotency-Key，同键回放未观测"),
        ("复核幂等", "未提供路由 " + notes["复核"] + "，契约未声明 Idempotency-Key，同键回放未观测"),
        ("参考禁直产", "未提供路由 " + notes["匹配"] + "，没有参考样本"),
        ("缺绑定禁直产", "未提供路由 " + notes["匹配"] + "，没有缺绑定样本"),
        ("隔店跨租户", "未提供路由 " + notes["隔店"]),
        ("文本证据", "未提供路由，文本线索没有分类结果"),
    )
    for name, reason in pairs:
        outcome.pend(name, reason)
    if placeholder(forged_status, forged_body):
        outcome.pend("伪造授权", "未提供路由 " + notes["伪造授权"])
    elif forged_status == 403 and error_is(forged_body, "FORBIDDEN"):
        outcome.ok("伪造授权")
    else:
        outcome.pend("伪造授权", "未按 403 观察到 " + notes["伪造授权"])
    outcome.pend("撤权优先", "契约没有撤权操作，未调用虚构路径")
    if ffmpeg_absent():
        outcome.pend("视频内容", "本机没有 ffmpeg，未生成可解码合成视频")
    else:
        outcome.pend("视频内容", "未提交可解码合成画面")
    outcome.measure("文本证据", 文本证据="未实测", 视频内容="未实测")
    outcome.measure("视频内容", 文本证据="未实测", 视频内容="未实测")


def finish_mounted(outcome, notes, sources, identity, unknown_video, forged_status, forged_body, match_status, match_body):
    grants = [] if sources is None else usable_grants(sources)
    example_only = bool(sources) and not grants
    if sources is None:
        reason = "来源列表不可用 " + notes["来源列表"]
    elif not sources:
        reason = "无登记许可"
    elif example_only:
        reason = "仅有示例凭证，不得用于实际授权"
    else:
        reason = None
    if permission_leak(match_body):
        outcome.fail("匹配不授予生产权限", "响应带了生成或付款字段")
    elif placeholder(match_status, match_body) or match_status != 200:
        outcome.pend("匹配不授予生产权限", "匹配未返回结果 " + notes["匹配"])
    else:
        outcome.pend("匹配不授予生产权限", "响应没有生成或付款字段，但没有参考、撤权或缺绑定样本")
    outcome.pend("参考禁直产", "没有已入库的参考视频，不能把匹配结果记成通过")
    outcome.pend("缺绑定禁直产", "没有缺绑定样本")
    outcome.pend("撤权优先", "契约没有撤权操作，未调用虚构路径")
    if ffmpeg_absent():
        outcome.pend("视频内容", "本机没有 ffmpeg，未生成可解码合成视频")
    else:
        outcome.pend("视频内容", "未提交可解码合成画面")
    outcome.measure("视频内容", 视频内容="未实测")
    if reason:
        for name in (
            "手工上传路径", "授权获取路径", "无效媒体", "伪造摘要", "同源异体",
            "未知先纠正", "混合或低置信待审", "纠错幂等", "复核幂等", "隔店跨租户", "文本证据",
        ):
            outcome.pend(name, reason)
        judge_forged(outcome, forged_status, forged_body, notes)
        return
    # A non-example grant is present. Still do not treat filename or shop tags as answers.
    manual = next((item for item in grants if item.get("intake") == "manual_import"), None)
    fetched = next((item for item in grants if item.get("intake") == "authorized_fetch" and item.get("sourceRef")), None)
    if manual is None:
        outcome.pend("手工上传路径", "已授权来源里没有 manual_import")
        outcome.pend("无效媒体", "没有手工许可，未把其它状态记成 415")
    else:
        outcome.pend("手工上传路径", "本机没有 ffmpeg，未生成可解码合成视频，未把无效字节记成真实路径通过")
        if notes["上传"].startswith("415"):
            outcome.ok("无效媒体")
        elif notes["上传"].startswith("403"):
            outcome.pend("无效媒体", "授权不覆盖原件，未把 415 记成通过")
        else:
            outcome.pend("无效媒体", "未观察到 415 " + notes["上传"])
    if fetched is None:
        outcome.pend("授权获取路径", "已授权来源里没有带 sourceRef 的 authorized_fetch")
    else:
        outcome.pend("授权获取路径", "获取项属于登记库，本验收不把示例或未解码对象记成通过")
    if unknown_video is None:
        outcome.pend("未知先纠正", "自动入库没有返回视频 " + notes["未知"])
        outcome.pend("混合或低置信待审", "没有分类结果 " + notes["未知"])
        outcome.pend("文本证据", "文本线索没有分类结果")
        outcome.measure("文本证据", 文本证据="未实测")
    else:
        judge_unknown(outcome, unknown_video, identity)
    outcome.pend("伪造摘要", "没有已核对的原件摘要，未把 " + notes["伪造摘要"] + " 记成通过")
    outcome.pend("同源异体", "没有两份已接受正文，未观察到 409")
    outcome.pend("纠错幂等", "契约未声明 Idempotency-Key，同键同体回放未观测")
    outcome.pend("复核幂等", "契约未声明 Idempotency-Key，同键同体回放未观测")
    outcome.pend("隔店跨租户", "没有可跨租户读取的视频")
    judge_forged(outcome, forged_status, forged_body, notes)


def judge_forged(outcome, status, payload, notes):
    if status == 403 and error_is(payload, "FORBIDDEN"):
        outcome.ok("伪造授权")
    elif placeholder(status, payload):
        outcome.pend("伪造授权", "未提供路由 " + notes["伪造授权"])
    else:
        outcome.pend("伪造授权", "未按 403 观察到 " + notes["伪造授权"])


def judge_unknown(outcome, video, identity):
    industries = ((video.get("labels") or {}).get("industries")) or []
    hotpot = identity["tags"]["火锅"]["id"]
    if any(isinstance(item, dict) and item.get("tagId") == hotpot for item in industries):
        outcome.fail("未知先纠正", "未知行业落到火锅")
        outcome.measure("未知先纠正", 误判="火锅", 待审=str(video.get("review")))
        return
    if industries:
        outcome.pend("未知先纠正", "省略 labels 后服务端写入了行业，且没有可解码画面核对")
    elif video.get("review") != "pending":
        outcome.fail("未知先纠正", "未知记录不是待审")
    else:
        outcome.pend("未知先纠正", "记录保持未知，但契约没有纠正前的可判定身份，批准步骤未在无角色字段下完成")
    confidence = (video.get("labels") or {}).get("confidence")
    if len(industries) > 1 or (isinstance(confidence, (int, float)) and confidence < 0.8):
        if video.get("review") == "pending":
            outcome.ok("混合或低置信待审")
            outcome.measure("混合或低置信待审", 待审="pending")
        else:
            outcome.fail("混合或低置信待审", "低置信或混合未保持待审")
    else:
        outcome.pend("混合或低置信待审", "响应不是混合或低置信")
    evidence = (video.get("labels") or {}).get("evidence") or []
    text_hit = any(isinstance(item, str) and ("title" in item or "description" in item or "subtitles" in item) for item in evidence)
    if text_hit:
        outcome.measure("文本证据", 文本证据="evidence 引用文本字段")
        outcome.pend("文本证据", "证据引用了文本字段，本机没有可解码画面，不能确认只靠文本")
    else:
        outcome.measure("文本证据", 文本证据="未实测")
        outcome.pend("文本证据", "分类证据没有分开标出文本字段")
    outcome.measure("未知先纠正", 待审=str(video.get("review")), 纠正前="未实测", 纠正后="未实测")


def run_live(api, examples, identity, outcome):
    service = Service(COMMIT)
    try:
        client = service.start()
    except Pending as exc:
        for name in CASES:
            outcome.pend(name, str(exc))
        return
    except Refusal as exc:
        outcome.fail("实机", str(exc))
        return
    try:
        survey(client, api, examples, identity, outcome)
    except Refusal as exc:
        outcome.fail("实机", str(exc))
    except Exception as exc:
        outcome.fail("实机", str(exc))
    finally:
        service.stop()
    for name in CASES:
        if name not in outcome.touched:
            outcome.pend(name, "实机未跑")
