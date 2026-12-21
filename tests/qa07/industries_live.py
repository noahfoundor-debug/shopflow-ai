"""Run the five-industry HTTP acceptance already committed in 27f053d.

The assertions stay in that commit's services/api/tests/be07_acceptance.py.
This file does not restate the revoke citations and does not invent fields.
"""
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMMIT = "27f053de288e9b668f5b9e3e4a120804182f96d5"
PARENT = "a4f5d93a44d2dbe3e37cea04a3ea1b3691ba2d87"


def git_out(args):
    result = subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True)
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def main():
    if git_out(["rev-parse", "--verify", COMMIT + "^{commit}"]) != COMMIT:
        print("未测 提交不在本地，未 fetch")
        return 2
    parent = git_out(["rev-parse", COMMIT + "^"])
    if parent != PARENT:
        print("失败 27f053d 的父提交不是 a4f5d93", parent)
        return 1
    work = Path(tempfile.mkdtemp(prefix="qa07-industries-"))
    archive = work / "source.zip"
    try:
        packed = subprocess.run(
            ["git", "archive", "--format=zip", "-o", str(archive), COMMIT],
            cwd=ROOT, capture_output=True, text=True,
        )
        if packed.returncode != 0:
            print("失败 无法归档", COMMIT)
            return 1
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(work)
        script = work / "services" / "api" / "tests" / "be07_acceptance.py"
        if not script.is_file():
            print("未测 提交里没有 services/api/tests/be07_acceptance.py")
            return 2
        print("契约", COMMIT)
        print("父提交", parent)
        proc = subprocess.Popen(
            [sys.executable, "-B", str(script)],
            cwd=str(work),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        saw_ok = False
        try:
            for line in proc.stdout:
                print(line, end="")
                if line.startswith("ACCEPTANCE_OK"):
                    saw_ok = True
        finally:
            code = proc.wait()
        if code != 0 or not saw_ok:
            print("未测 五行业真实 HTTP 验收没有 ACCEPTANCE_OK", code)
            return 2 if code == 0 else code
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
