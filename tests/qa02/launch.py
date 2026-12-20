"""Start an isolated BE02 from a local commit. Never touches port 8765."""

import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CANDIDATES = (
    ("931842c", "BE02 931842c"),
    ("139ded6", "集成分支提取 139ded6"),
)
LISTEN_RE = re.compile(r"LISTENING http://(\S+):(\d+)")
VERSION_RE = re.compile(r'^SERVICE_VERSION\s*=\s*"([^"]+)"', re.M)


class LaunchError(Exception):
    def __init__(self, commit, step, detail):
        super().__init__(f"{commit} stuck at {step}: {detail}")
        self.commit = commit
        self.step = step
        self.detail = detail


class Launched:
    def __init__(self, label, commit, source_version, proc, base_url, port, data_dir, extract_dir):
        self.label = label
        self.commit = commit
        self.source_version = source_version
        self.proc = proc
        self.pid = proc.pid
        self.base_url = base_url
        self.port = port
        self.data_dir = data_dir
        self.extract_dir = extract_dir


def listener_pids(port):
    try:
        out = subprocess.run(
            ["netstat", "-ano"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return []
    found = []
    needle = ":%s" % port
    for line in out.stdout.splitlines():
        if "LISTENING" not in line or needle not in line:
            continue
        parts = line.split()
        if parts:
            found.append(parts[-1])
    return found


def _git(args):
    return subprocess.run(
        ["git", *args],
        cwd=ROOT,
        capture_output=True,
        check=False,
    )


def _full_hash(commit):
    proc = _git(["rev-parse", "--verify", commit + "^{commit}"])
    if proc.returncode != 0:
        raise LaunchError(commit, "rev-parse", proc.stderr.decode("utf-8", "replace").strip() or "commit not local")
    return proc.stdout.decode("utf-8", "replace").strip()


def _extract(commit, dest):
    proc = _git(["archive", "--format=tar", commit, "services/api"])
    if proc.returncode != 0:
        raise LaunchError(commit, "git-archive", proc.stderr.decode("utf-8", "replace").strip() or "archive failed")
    if not proc.stdout:
        raise LaunchError(commit, "git-archive", "empty archive")
    try:
        tarfile.open(fileobj=io.BytesIO(proc.stdout), mode="r:").extractall(dest)
    except tarfile.TarError as exc:
        raise LaunchError(commit, "extract", str(exc))
    server = dest / "services" / "api" / "server.py"
    if not server.is_file():
        raise LaunchError(commit, "services/api", "server.py is not in this commit")
    return server.parent


def _source_version(api_dir):
    text = (api_dir / "server.py").read_text(encoding="utf-8")
    match = VERSION_RE.search(text)
    return match.group(1) if match else ""


def _pump(pipe, bucket):
    try:
        for raw in iter(pipe.readline, b""):
            bucket.append(raw.decode("utf-8", "replace"))
    except Exception:
        return


def _start_one(commit, label, forbidden_pids):
    full = _full_hash(commit)
    extract_dir = Path(tempfile.mkdtemp(prefix="qa02-src-"))
    data_dir = Path(tempfile.mkdtemp(prefix="qa02-data-"))
    proc = None
    try:
        api_dir = _extract(full, extract_dir)
        version = _source_version(api_dir)
        flags = 0
        if os.name == "nt":
            flags = subprocess.CREATE_NEW_PROCESS_GROUP
        proc = subprocess.Popen(
            [sys.executable, "-B", "server.py", "--port", "0", "--data-dir", str(data_dir)],
            cwd=str(api_dir),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=flags,
        )
        stdout, stderr = [], []
        threading.Thread(target=_pump, args=(proc.stdout, stdout), daemon=True).start()
        threading.Thread(target=_pump, args=(proc.stderr, stderr), daemon=True).start()
        deadline = time.time() + 20
        base_url = ""
        port = 0
        while time.time() < deadline:
            if proc.poll() is not None:
                detail = "".join(stderr)[-800:] or "".join(stdout)[-800:] or "process exited"
                raise LaunchError(full, "listen", detail.strip())
            text = "".join(stdout)
            match = LISTEN_RE.search(text)
            if match:
                host, port_text = match.group(1), match.group(2)
                port = int(port_text)
                base_url = "http://%s:%d" % (host, port)
                break
            time.sleep(0.05)
        if not base_url:
            raise LaunchError(full, "listen", "timed out waiting for LISTENING")
        if port == 8765 or str(proc.pid) in forbidden_pids:
            raise LaunchError(full, "port", "refusing frontend mock port 8765")
        return Launched(label, full, version, proc, base_url, port, data_dir, extract_dir)
    except Exception:
        if proc is not None and proc.poll() is None:
            _kill(proc.pid)
        shutil.rmtree(data_dir, ignore_errors=True)
        shutil.rmtree(extract_dir, ignore_errors=True)
        raise


def start():
    forbidden = listener_pids(8765)
    errors = []
    for commit, label in CANDIDATES:
        try:
            launched = _start_one(commit, label, forbidden)
            return launched, errors
        except LaunchError as exc:
            errors.append(exc)
        except OSError as exc:
            errors.append(LaunchError(commit, "spawn", str(exc)))
    return None, errors


def _kill(pid):
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            check=False,
        )
        return
    try:
        os.kill(pid, 15)
    except OSError:
        return


def stop(launched):
    if launched is None:
        return True
    if launched.proc.poll() is None:
        _kill(launched.pid)
        try:
            launched.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            _kill(launched.pid)
            try:
                launched.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
    for pipe in (launched.proc.stdout, launched.proc.stderr):
        if pipe is None:
            continue
        try:
            pipe.close()
        except Exception:
            pass
    for _ in range(15):
        shutil.rmtree(launched.data_dir, ignore_errors=True)
        shutil.rmtree(launched.extract_dir, ignore_errors=True)
        if not launched.data_dir.exists() and not launched.extract_dir.exists():
            break
        time.sleep(0.2)
    return not launched.data_dir.exists()
