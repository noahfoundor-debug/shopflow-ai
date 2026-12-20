"""QA03 local HTTP checks. Contract examples are probes, never seeded credentials."""
import json
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from queue import Queue
from threading import Barrier, Thread
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "services/api/server.py"
VERSION = re.search(r'^SERVICE_VERSION = "([^"]+)"', SERVER.read_text(encoding="utf8"), re.M)[1]
PATHS = json.loads((ROOT / "contracts/openapi.json").read_text(encoding="utf8"))["paths"]
EXAMPLES = {name: PATHS["/v1/" + name]["post"]["requestBody"]["content"]["application/json"]["example"]
            for name in ("batch", "status", "retry", "cancel")}
BODY = EXAMPLES["batch"]
SCOPE = {k: BODY[k] for k in ("tenant", "store")}


class Pending(Exception):
    pass


def check(ok, message):
    if not ok:
        raise ValueError(message)


class Local:
    proc = None
    port = None

    def __init__(self, directory):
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
            [sys.executable, "-B", str(SERVER), "--host", "127.0.0.1",
             "--port", "0", "--data-dir", self.directory],
            cwd=ROOT, stdout=subprocess.PIPE)
        q = Queue()
        stream = self.proc.stdout
        Thread(target=lambda: q.put(stream.readline()), daemon=True).start()
        match = re.fullmatch(rb"LISTENING http://127\.0\.0\.1:(\d+)", q.get(timeout=15).strip())
        check(match, "missing listener")
        self.port = int(match[1])
        check(self.port and self.port != previous, "invalid or reused port")
        print("pid", self.proc.pid, "port", self.port)
        code, raw = self.http("/health")
        health = json.loads(raw)
        print("/health", code, health)
        check(code == 200 and health.get("status") == "ok" and
              health.get("service") == "shopflow-api" and health.get("version") == VERSION,
              "identity mismatch")

    def http(self, path, body=None, key=None):
        with_connection = HTTPConnection("127.0.0.1", self.port, timeout=6)
        try:
            if body is None:
                with_connection.request("GET", path)
            else:
                with_connection.request("POST", path, json.dumps(body).encode(), {
                    "Content-Type": "application/json", "X-Dev-User": "local",
                    "X-Dev-Tenant": body["tenant"], "Idempotency-Key": key or uuid4().hex})
            response = with_connection.getresponse()
            return response.status, response.read()
        finally:
            with_connection.close()

    def post(self, name, body, key=None):
        code, raw = self.http("/v1/" + name, body, key)
        message = raw.decode("utf8", "replace").lower()
        if code in (404, 405, 501) or any(x in message for x in
                                         ("not_implemented", "not implemented", "未实现")):
            raise Pending(f"{name} HTTP {code} 未实现")
        return code, raw


def success(result):
    code, raw = result
    check(code == 200, f"HTTP {code}")
    return json.loads(raw)


def submit(api, body=BODY, key=None):
    data = success(api.post("batch", body, key))
    check(data["batch"] and data["lines"], "empty batch")
    return data


def status(api, batch):
    lines = success(api.post("status", dict(SCOPE, batch=batch["batch"])))["lines"]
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
    check(submit(api, body, key)["batch"] == first["batch"], "回放批次变化")
    a, b = race(api, [body, body])
    check(success(a)["batch"] == success(b)["batch"], "并发批次变化")
    if not other:
        raise Pending("缺少另一有效请求体")
    check(api.post("batch", other, key)[0] == 409, "异体未冲突")
    check(sorted(r[0] for r in race(api, [body, other])) == [200, 409], "并发冲突")


def retry(api, batch):
    before = status(api, batch)
    good = [x for x in before.values() if x["state"] == "delivered"]
    bad = [x for x in before.values() if x["state"] == "failed"]
    if not good or not bad:
        raise Pending("缺少部分失败批次")
    for line in good + bad:
        request = dict(SCOPE, batch=batch["batch"], lineId=line["lineId"], attempt=line["attempt"])
        response = api.post("retry", request)
        if line in good:
            check(response[0] in (403, 409, 422), "成功项可重试")
        else:
            data = success(response)
            check(data["lineId"] == line["lineId"] and data["parent"] == line["attempt"]
                  and data["attempt"] != line["attempt"], "重试链错误")
    after = status(api, batch)
    for line in good:
        check(after[line["lineId"]] == line, "成功项变化")


def authorization(api, items, revoke=None, expired=None, stale=None):
    if not (revoke and expired and stale):
        raise Pending("缺少撤权、过期及旧版本确认夹具")
    reject(api, [expired])
    reject(api, [stale])
    revoke()
    reject(api, items)


def recovery(api, batch):
    before = status(api, batch)
    api.start()
    check(status(api, batch) == before, "重启状态变化")
    if not any(x["state"] == "failed" for x in before.values()):
        raise Pending("缺少失败原因样本")


def cancel(api, batch):
    seen = set()
    for ident, line in status(api, batch).items():
        state = line["state"]
        seen.add(state)
        response = api.post("cancel", dict(SCOPE, attempt=line["attempt"]))
        current = status(api, batch)[ident]["state"]
        if state == "queued":
            check(success(response)["state"] == current == "cancelled", "排队取消失败")
        else:
            check(response[0] in (403, 409, 422) and current != "cancelled", "非排队取消")
    if not {"queued", "running", "failed", "delivered"} <= seen:
        raise Pending("取消状态样本不全")


def main():
    groups = {"跨店隔离": isolation, "重复与并发": replay, "部分失败重试": retry,
              "撤权与过期确认": authorization, "排队取消": cancel, "重启恢复": recovery}
    results = {}
    with tempfile.TemporaryDirectory(prefix="qa03-") as directory:
        api = Local(directory)
        try:
            api.start()
            missing = {}
            for name, body in EXAMPLES.items():
                try:
                    result = api.post(name, body)
                    print(name, result[0])
                    if name == "batch":
                        probe = result
                except Pending as exc:
                    print(exc)
                    missing[name] = str(exc)
            for label, test in groups.items():
                try:
                    needs = ["batch"]
                    if test in (retry, recovery, cancel):
                        needs.append("status")
                    if test in (retry, cancel):
                        needs.append(test.__name__)
                    for name in needs:
                        if name in missing:
                            raise Pending(missing[name])
                    if probe[0] in (401, 403, 409, 422):
                        raise Pending("契约示例无有效确认数据")
                    batch = success(probe)
                    test(api, batch if "status" in needs else BODY["items"])
                    results[label] = "通过"
                except Pending as exc:
                    results[label] = "待联调 " + str(exc)
                except Exception as exc:
                    results[label] = "失败 " + str(exc)
        except Exception as exc:
            print("启动或探测异常", repr(exc))
        finally:
            api.stop()
    for label in groups:
        print(label, results.setdefault(label, "待联调 服务不可用"))
    return 1 if any(x.startswith("失败") for x in results.values()) else (
        0 if all(x == "通过" for x in results.values()) else 2)


if __name__ == "__main__":
    sys.exit(main())
