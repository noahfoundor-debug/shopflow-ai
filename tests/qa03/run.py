"""QA03 local HTTP checks. Requires explicit BE03 fixtures."""
import json
import re
import subprocess
import sys

from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from queue import Queue
from threading import Barrier, Thread
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
SCOPE = {}
class Pending(Exception):
    pass


def check(ok, message):
    if not ok:
        raise ValueError(message)


class Local:
    proc = None
    port = None

    def __init__(self, directory, archive, identity):
        self.root = Path(archive)
        self.server = self.root / "services/api/server.py"
        self.version = re.search(r'^SERVICE_VERSION = "([^"]+)"', self.server.read_text(encoding="utf8"), re.M)[1]
        self.identity = identity
        self.directory = directory

    def stop(self):
        if self.proc:
            p = self.proc
            if p.poll() is None:
                p.terminate()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
            p.stdout.close()
            print("pid", p.pid, "exited", p.returncode)
            self.proc = None

    def start(self):
        self.stop()
        previous = self.port
        self.proc = subprocess.Popen(
            [sys.executable, "-B", str(self.server), "--host", "127.0.0.1",
             "--port", "0", "--data-dir", self.directory, "--preview-dir", self.preview],
            cwd=self.root, stdout=subprocess.PIPE)
        q = Queue()
        stream = self.proc.stdout
        Thread(target=lambda: q.put(stream.readline()), daemon=True).start()
        match = re.fullmatch(rb"LISTENING http://127\.0\.0\.1:(\d+)", q.get(timeout=15).strip())
        check(match, "missing listener")
        self.port = int(match[1])
        check(self.port and self.port != 8765 and self.port != previous, "invalid or reused port")
        print("pid", self.proc.pid, "port", self.port)
        code, raw = self.http("/health")
        health = json.loads(raw)
        print("/health", code, health)
        check(code == 200 and health.get("status") == "ok" and
              health.get("service") == "shopflow-api" and health.get("version") == self.version,
              "identity mismatch")

    def http(self, path, body=None, key=None, identity=None):
        with_connection = HTTPConnection("127.0.0.1", self.port, timeout=6)
        try:
            if body is None:
                with_connection.request("GET", path)
            else:
                with_connection.request("POST", path, json.dumps(body).encode(), {
                    "Content-Type": "application/json", **(self.identity if identity is None else identity), "Idempotency-Key": key or uuid4().hex})
            response = with_connection.getresponse()
            return response.status, response.read()
        finally:
            with_connection.close()

    def post(self, name, body, key=None, identity=None):
        code, raw = self.http("/v1/" + name, body, key, identity)
        evidence = json.loads(raw) if raw.startswith(b"{") else {}
        print(name, code, key, body.get("batch", ""), body.get("attempt", ""), evidence.get("code", ""), evidence.get("batch", ""), evidence.get("state", ""), evidence.get("attempt", ""), [(x["lineId"], x["attempt"], x["state"], x.get("reason")) for x in evidence.get("lines", [])])
        message = raw.decode("utf8", "replace").lower()
        if code in (404, 405, 501) or any(x in message for x in
                                         ("not_implemented", "not implemented", "未实现")):
            raise Pending(f"{name} HTTP {code} 未实现")
        return code, raw


def success(result):
    code, raw = result
    check(code == 200, f"HTTP {code}")
    return json.loads(raw)


def submit(api, body, key=None):
    data = success(api.post("batch", body, key))
    check(data["batch"] and data["lines"], "empty batch")
    lines = data["lines"]
    check([(x["item"], x["revision"]) for x in lines] ==
          [(x["item"], x["revision"]) for x in body["items"]], "input order")
    for field in ("attempt", "lineId"):
        check(len({x[field] for x in lines}) == len(lines) and all(x[field] for x in lines), field)
    for line in lines:
        reason(line)
    return data


def status(api, batch, key=None):
    lines = success(api.post("status", dict(SCOPE, batch=batch["batch"]), key))["lines"]
    for row in lines:
        reason(row)
    result = {line["lineId"]: line for line in lines}
    check(len(result) == len(lines) == len(batch["lines"]), "line count")
    for original in batch["lines"]:
        line = result[original["lineId"]]
        check(line["item"] == original["item"] and line["revision"] == original["revision"]
              and line["attempt"] and line["reason"] and line["state"], "line identity/status")
    return result


def reject(api, items, forbidden=()):
    code, raw = api.post("batch", dict(SCOPE, items=items))
    check(code in (403, 409, 422), f"未拒绝 HTTP {code}")
    for token in forbidden:
        check(token not in raw, "跨店泄漏")


def isolation(api, items, foreign=None, unconfirmed=None, markers=()):
    submit(api, dict(SCOPE, items=items))
    reject(api, items + items)
    if not foreign or not unconfirmed or not markers:
        raise Pending("缺少跨店、未确认样本及资源字节")
    reject(api, items + [foreign], (foreign["item"].encode(), *markers))
    reject(api, items + [unconfirmed])


def race(api, bodies):
    gate = Barrier(2)
    key = uuid4().hex

    def send(body):
        gate.wait(timeout=5)
        return api.post("batch", body, key)

    with ThreadPoolExecutor(2) as pool:
        return list(pool.map(send, bodies))


def replay(api, items, other=None):
    body = dict(SCOPE, items=items)
    key = uuid4().hex
    first = submit(api, body, key)
    same(first, submit(api, body, key))
    a, b = race(api, [body, body])
    same(success(a), success(b))
    if not other:
        raise Pending("缺少另一有效请求体")
    error(api.post("batch", other, key), 409, "CONFLICT")
    winner, loser = sorted(race(api, [body, other]), key=lambda r: r[0])
    check(success(winner)["batch"], "并发批次缺失")
    error(loser, 409, "CONFLICT")


def retry(api, batch, protected="delivered"):
    read_key = uuid4().hex
    before = status(api, batch, read_key)
    good = [x for x in before.values() if x["state"] == protected]
    bad = [x for x in before.values() if x["state"] == "failed"]
    if not good or not any(x["reason"] == "TIMEOUT" for x in bad):
        raise Pending("缺少部分失败批次")
    for line in good + bad:
        request = dict(SCOPE, batch=batch["batch"], lineId=line["lineId"], attempt=line["attempt"])
        if line in good or line["reason"] not in RETRYABLE:
            denied_mutation(api.post("retry", request))
            check(status(api, batch, read_key)[line["lineId"]] == line, "invalid retry mutated state")
            continue
        key = uuid4().hex
        data = success(api.post("retry", request, key))
        check(data["lineId"] == line["lineId"] and data["parent"] == line["attempt"]
              and data["attempt"] != line["attempt"] and data["state"] == "queued", "retry lineage")
        same(data, success(api.post("retry", request, key)))
        error(api.post("retry", request), 409, "CONFLICT")
        current = status(api, batch, read_key)[line["lineId"]]
        check(current["attempt"] == data["attempt"] and current["state"] == "queued", "stale status")
    after = status(api, batch, read_key)
    for line in good:
        check(after[line["lineId"]] == line, "成功项变化")


def authorization(api, items, revoke=None, expired=None, stale=None):
    if not (revoke and expired and stale):
        raise Pending("缺少撤权、过期及旧版本确认夹具")
    error(api.post("batch", dict(SCOPE, items=[expired])), 403, "REVOKED")
    error(api.post("batch", dict(SCOPE, items=[stale])), 409, "STALE_CONFIRMATION")
    revoke()
    error(api.post("batch", dict(SCOPE, items=items)), 403, "REVOKED")


def recovery(api, batch):
    before = status(api, batch)
    api.start()
    check(status(api, batch) == before, "重启状态变化")
    if not any(x["state"] == "failed" for x in before.values()):
        raise Pending("缺少失败原因样本")


def cancel(api, batch):
    seen = set()
    read_key = uuid4().hex
    for ident, line in status(api, batch, read_key).items():
        state = line["state"]
        seen.add(state)
        body = dict(SCOPE, attempt=line["attempt"])
        key = uuid4().hex
        response = api.post("cancel", body, key)
        current = status(api, batch, read_key)[ident]["state"]
        if state == "queued":
            same(success(response), success(api.post("cancel", body, key)))
            check(success(response)["state"] == current == "cancelled", "排队取消失败")
        else:
            check(response[0] in (403, 409, 422) and current != "cancelled", "非排队取消")
    if not {"queued", "running", "failed", "delivered"} <= seen:
        raise Pending("取消状态样本不全")



RETRYABLE = {"TIMEOUT", "WORKER_LOST", "RENDER_ERROR"}


def reason(row):
    state, code = row["state"], row["reason"]
    check(state in {"queued", "running", "checking", "delivered", "cancelled",
                     "blocked", "failed"}, "unknown state")
    check(isinstance(code, str) and re.fullmatch("[A-Z][A-Z0-9_]*", code), "reason")
    if state == "cancelled":
        check(code == "CANCELLED", "cancel reason")
    elif state in {"failed", "blocked"}:
        check(code not in {"NONE", "CANCELLED"}, "missing failure reason")
    else:
        check(code == "NONE", "unexpected reason")


def error(response, expected, code):
    http, raw = response
    check(http == expected, f"{expected} {code} expected, got {http}")
    data = json.loads(raw)
    check(data["code"] == code and data["retryable"] is False, code)


def denied_mutation(response):
    check(response[0] in (403, 409, 422), "invalid mutation accepted")


def same(first, second):
    def result(data):
        return {k: v for k, v in data.items() if k != "trace"}
    check(result(first) == result(second), "write replay changed result")


def keyed(api, operation, body, changed, outsider):
    """Run once per operation with two valid bodies and an unrelated principal."""
    key = uuid4().hex
    original = success(api.post(operation, body, key))
    for request in (body, changed):
        error(api.post(operation, request, key, {}), 401, "LOGIN")
        error(api.post(operation, request, key, outsider), 403, "DENIED")
    error(api.post(operation, changed, key), 409, "CONFLICT")
    if operation != "status":
        same(original, success(api.post(operation, body, key)))
    return key, original


def independent(cases):
    """Different scopes/operations must each execute their own valid request."""
    key = uuid4().hex
    for api, operation, body, verify in cases:
        verify(success(api.post(operation, body, key)))


def transient(api, operation, body, inject_once, verify):
    key = uuid4().hex
    expected = inject_once()
    first = api.post(operation, body, key)
    check(first[0] == expected and expected >= 400, "fault not observed")
    saved = success(api.post(operation, body, key))
    verify(saved)
    same(saved, success(api.post(operation, body, key)))


def failed_replay(api, body, finish):
    key = uuid4().hex
    original = submit(api, body, key)
    finish()
    check(any(x["state"] == "failed" for x in status(api, original).values()), "no failure")
    same(original, submit(api, body, key))


def revoked_progress(api, operation, body, batch, invalidate, stale, download, markers):
    key = uuid4().hex
    original = success(api.post(operation, body, key))
    if operation == "batch":
        batch = original
    invalidate()
    expected = (409, "STALE_CONFIRMATION") if stale else (403, "REVOKED")
    for token in (key, uuid4().hex):
        error(api.post(operation, body, token), *expected)
    response = api.post("status", dict(SCOPE, batch=batch["batch"]))
    data = success(response)
    check(set(data) == {"trace", "lines"} and data["lines"], "progress shape")
    for line in data["lines"]:
        reason(line)
        check(set(line) == {"lineId", "attempt", "state", "reason", "item", "revision"},
              "unexpected progress fields")
    http, raw = download()
    check(http in (401, 403, 409), "download not blocked")
    check(markers and all(m not in response[1] and m not in raw for m in markers),
          "sensitive progress or download")


def ordinary_store(api, body):
    error(api.post("batch", body), 403, "REVOKED")


GROUPS = ("跨店隔离", "重复与并发", "部分失败重试", "撤权与过期确认", "重启恢复", "排队取消")


def main(fixtures=None):
    failed = pending = False
    for label in GROUPS:
        try:
            if fixtures is None or label not in fixtures:
                raise Pending("等待已提交的 BE03 夹具和路由")
            with fixtures[label]() as (scope, scenario):
                SCOPE.clear()
                SCOPE.update(scope)
                scenario()
            print(label, "通过")
        except Pending as exc:
            print(label, "待联调", exc)
            pending = True
        except Exception as exc:
            print(label, "失败", repr(exc))
            failed = True
    return 1 if failed else 2 if pending else 0



BACKEND = "9a3d6d7bec865753b81658ca018e4877838c70f0"
CONTRACT = "27fa150c70109b9acb29947b55c5a4c555d2685b"


def exercise(n, f, api, shop, body, worker):
    import shutil
    items = body["items"]
    outsider = {"Authorization": "Bearer dev:bob"}
    if n == 0:
        _, response = f._preview(shop, f.hashes, "draft", "draft")
        other, other_body, other_auth = f.prepare("B")
        foreign = f.confirm("foreign-" + uuid4().hex)
        error(api.post("batch", body, identity=other_auth), 403, "DENIED")
        # A distinct local item has a preview, but no confirmation.

        check(response.status == 200, "draft")
        isolation(api, items, foreign, dict(items[0], item="draft"),
                  [other["id"].encode(), foreign["confirmation"].encode()])
        return
    if n == 1:
        other = dict(body, items=items[:1])
        replay(api, items, other)
        keyed(api, "batch", body, other, outsider)
        return
    if n == 3:
        ordinary_store(api, body)
        f.authorize(shop)
    batch = submit(api, body, "first")
    query = dict(SCOPE, batch=batch["batch"])
    status(api, batch, "poll")
    if n == 3:
        for state in ("expired", "revoked"):
            print(state)
            f.authorize(shop, state)
            for key in ("first", None):
                error(api.post("batch", body, key), 403, "REVOKED")
            rows = status(api, batch, "poll")
            for row in rows.values():
                check(set(row) == {"item", "revision", "lineId", "state", "reason", "attempt"}, "redaction")
            http, raw = api.post("download", query)
            check(http == 403 and set(json.loads(raw)) == {"code", "trace", "retryable"}, "download")
        f.authorize(shop)
        f.stale(shop, "a")
        error(api.post("batch", body, "first"), 409, "STALE_CONFIRMATION")
        (f.cfg.preview_dir / "hotpot-classic.mp4").write_bytes(b"changed")
        error(api.post("batch", dict(body, items=items[1:])), 409, "STALE_CONFIRMATION")
        return
    check(f.timeout_once(), "timeout fixture")
    latest = status(api, batch, "poll")
    check(next(iter(latest.values()))["reason"] == "TIMEOUT", "stale poll")
    same(batch, submit(api, body, "first"))
    error(api.post("status", dict(query, batch="changed"), "poll"), 409, "CONFLICT")
    if n == 4:
        recovery(api, batch)
        same(batch, submit(api, body, "first"))
        return

    def render(snapshot, attempt, target):
        shutil.copyfile(f.cfg.preview_dir / "hotpot-classic.mp4", target)

    check(worker.run_once(f.cfg, render), "render")
    if n == 2:
        retry(api, batch, "checking")
        raise Pending("checking protected, delivered unavailable")
    check(worker.claim(f.cfg), "claim")
    cancel(api, batch)


def live(root):
    from contextlib import contextmanager
    sys.path.insert(0, str(root / "services/api/tests"))
    import batch_fixture as bf

    @contextmanager
    def group(n):
        with TemporaryDirectory(dir=root) as directory:
            print("GROUP", n + 1)
            f = bf.BatchFixture()
            f.tmpdir = directory
            f.preview_dir = str(Path(directory) / "preview")
            Path(f.preview_dir).mkdir()
            f.fixtures = bf.api.realmedia.generate_template_fixtures(
                f.preview_dir, {"hotpot-classic": 0.5})
            api = Local(directory, root, {})
            api.preview = f.preview_dir
            try:
                api.start()
                f.client = bf.api.HttpClient(api.port)
                f.shop, f.hashes = f._shop("A")
                api.identity = f.auth = {"X-Shop-Token": f.shop["shop_token"]}
                if n != 3:
                    f.authorize(f.shop)
                scope = dict(tenant=f.shop["tenant"], store=f.shop["id"])
                names = "abcd" if n == 5 else "ab"
                body = dict(scope, items=[f.confirm(x) for x in names])
                shop = f.shop
                yield scope, lambda: exercise(n, f, api, shop, body, bf.worker)
            finally:
                api.stop()

    return main({label: lambda n=n: group(n) for n, label in enumerate(GROUPS)})


if __name__ == "__main__":
    from tempfile import TemporaryDirectory
    from zipfile import ZipFile
    sys.dont_write_bytecode = True
    with TemporaryDirectory() as temp:
        root = Path(temp)
        for sha in (BACKEND, CONTRACT):
            check(subprocess.check_output(["git", "cat-file", "-t", sha], cwd=ROOT).strip()
                  == b"commit", sha)
        archive = root / "source.zip"
        subprocess.run(["git", "archive", "--format=zip", "-o", archive, BACKEND], cwd=ROOT, check=True)
        with ZipFile(archive) as source:
            source.extractall(root)
        sys.exit(live(root))
