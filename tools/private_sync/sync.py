import base64
import datetime as dt
import hashlib
import argparse
import json
import os
import re
import subprocess
import sys

REPO = "noahfoundor-debug/shopflow-ai"
URL = "https://github.com/" + REPO + ".git"
MAIN = "refs/heads/main"
TRACK = "refs/remotes/origin/main"
ENV = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0",
           GCM_INTERACTIVE="never", GH_PROMPT_DISABLED="1", GIT_NO_LAZY_FETCH="1")


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def run(*args, optional=False):
    p = subprocess.run(args, env=ENV, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=90)
    if optional and p.returncode == 1:
        return b""
    require(not p.returncode, f"{args[0]} {next((v for v in args if v in ('push', 'ls-remote')), args[1])} failed ({p.returncode})")
    return p.stdout


def git(*args, **kw):
    return run("git", *args, **kw).decode().strip()


def network(*args):
    return git("-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential",
               "-c", "http.followRedirects=false", "-c", "push.followTags=false",
               "-c", "push.autoSetupRemote=false", *args)


def private():
    data = json.loads(run("gh", "api", "--hostname", "github.com", "repos/" + REPO))
    require(data["full_name"] == REPO and data["private"] is True
            and data["permissions"]["push"] is True and not data["archived"]
            and data["clone_url"] == URL, "repository identity/privacy/access")
    return data["id"]


def target():
    require(not git("config", "--name-only", "--get-regexp",
                    r"^(url\.|http\..*(followredirects|sslverify|extraheader)|remote\.origin\.(mirror|receivepack|proxy|push)$)",
                    optional=True), "unsafe transport configuration")
    if "origin" not in git("remote").splitlines():
        require(not git("config", "--get-regexp", "^remote[.]origin[.]", optional=True),
                "partial origin")
        return URL
    for flags in [[], ["--push"]]:
        require(git("remote", "get-url", *flags, "--all", "origin") == URL,
                "origin mismatch")
    require(git("config", "--get-all", "remote.origin.fetch") ==
            "+refs/heads/*:refs/remotes/origin/*", "unexpected fetch mapping")
    return "origin"


def remote(dest):
    lines = network("ls-remote", "--heads", dest).splitlines()
    heads = dict(line.split()[::-1] for line in lines)
    require(not heads or MAIN in heads, "missing remote main alongside other branches")
    return heads.get(MAIN)


PATTERN = re.compile(r"""(?ix)
    -----BEGIN[\w ]*PRIVATE[ ]KEY|(?:gh[pousr]_|github_pat_|sk-|AKIA|ASIA|xox[baprs]-)[\w-]{12,}
    |://[^/\s]+:[^/\s]+@|bearer\s+[\w.-]{12,}
    |(?:password|passwd|secret|token|api[_-]?key|access[_-]?key)["']?\s*[:=]\s*["']?[\w./+-]{6,}
    |(?<!\d)1[3-9]\d{9}(?!\d)|[\w.+-]+@[\w.-]+\.[a-z]{2,}
    |(?:^|\s)[A-Za-z0-9+/]{100,}|git-lfs[.]github[.]com/spec
""")
RISK = re.compile(r"(?i)(?:^|/)(?:\.env|\.ssh|\.aws|id_rsa|\.gitmodules|\.github/workflows|ops/(usage|progress)\.csv)|credential|secret|merchant|customer|私钥|商家素材")


REVIEWED = {
    "ee45a97720d9b1dedaebd4cccbb529050c33a22f",
    "defa0d4174eb5e6fd236ec5778394fb32fa72fd3",
    "998ad9ea2690000d0c04c223cd057150a7313f19",
    "180625b78e61161ab10d59f21d10a731dd5b3105",
    "9cebb1af6b47930a9cd635edf17fb36eaa9242f9",
    "b785402dbe9bbcb7d54ec1ccd8d9b8b4d8a0e1f4",
    "2f5d1deaa9cc7a8b2138539df40c2445a323ed0f",
    "2b721103689578550162a559074005cc73157f41",
}


def inspect(data, path=""):
    if path and (RISK.search(path) or PATTERN.search(path) or
                 not re.search(r"(?:\.(?:py|md|json|sql|txt|ts|tsx|js|css|html|yaml|yml)|^\.gitignore)$", path)):
        return "restricted path"
    try:
        content = data.decode()
    except UnicodeError:
        return "binary"
    if b"\0" in data or len(data) > 2000000:
        return "binary/large"
    if PATTERN.search(content):
        return "sensitive pattern"


def audit(revision):
    seen = set()
    risks = set()
    commits = git("rev-list", revision).splitlines()
    for sha in commits:
        if inspect(run("git", "show", "-s", "--format=%B", sha)):
            risks.add((sha[:9], "message"))
        for row in run("git", "ls-tree", "-rz", sha).split(b"\0")[:-1]:
            meta, name = row.split(b"\t", 1)
            mode, _, oid = meta.decode().split()
            if (oid, name) in seen:
                continue
            seen.add((oid, name))
            path = name.decode()
            issue = "link/submodule"
            if mode in ("100644", "100755"):
                issue = inspect(run("git", "cat-file", "blob", oid), "" if oid in REVIEWED and path in ("ops/example.csv", "ops/progress.csv", "ops/usage.csv") else path)
            if issue:
                risks.add((path if path in ("ops/usage.csv", "ops/progress.csv")
                           else "blob-" + oid[:9], issue))
    print(len(commits), "commits,", len(seen), "path/blob pairs")
    for item in sorted(risks):
        print(*item)
    require(not risks, "history requires review")


def accepted(sha):
    require(re.fullmatch("[0-9a-f]{40}", sha) and git("rev-parse", MAIN) == sha,
            "accepted SHA differs from main")


def sync(sha, apply):
    accepted(sha)
    require(git("rev-parse", "--is-shallow-repository") == "false", "shallow")
    dest = target()
    identity = private()
    old = remote(dest)
    if old:
        git("merge-base", "--is-ancestor", old, sha)
    for key, expected in [("remote", "origin"), ("merge", MAIN)]:
        require(git("config", "--get-all", "branch.main." + key, optional=True)
                in ("", expected), "tracking conflict")
    audit(old + ".." + sha if old else sha)
    print("private", old, "->", sha)
    if not apply:
        return
    require(dest == target() and identity == private() and remote(dest) == old,
            "target changed")
    accepted(sha)
    if dest == URL:
        git("remote", "add", "origin", URL)
    require(target() == "origin", "origin changed")
    network("push", "--no-follow-tags", "--recurse-submodules=no",
            "origin", sha + ":" + MAIN)
    require(remote("origin") == sha and private() == identity, "verification failed")
    accepted(sha)
    require(git("rev-parse", TRACK) == sha, "tracking SHA mismatch")
    git("branch", "--set-upstream-to=origin/main", "main")
    require(git("rev-parse", "--symbolic-full-name", "main@{u}") == TRACK, "tracking")
    print("verified private origin/main", sha)


REPO_ID = 1503835721


def api(path, body=None, method="GET"):
    args = ["gh", "api", "--hostname", "github.com", "--method", method,
            "repos/" + REPO + "/git/" + path]
    if body is None:
        return json.loads(run(*args))
    result = subprocess.run(args + ["--input", "-"], input=json.dumps(body).encode(),
                            capture_output=True, env=ENV, timeout=90)
    require(result.returncode == 0, f"REST {method} {path} failed, verify remote main")
    return json.loads(result.stdout)


def guard(sha):
    accepted(sha)
    require(target() == "origin" and private() == REPO_ID, "repository changed")
    ref = api("ref/heads/main")
    require(ref["ref"] == MAIN and ref["object"]["type"] == "commit",
            "missing main commit")
    oid = ref["object"]["sha"]
    require(re.fullmatch("[0-9a-f]{40}", oid), "invalid remote SHA")
    return oid


def actor(line):
    match = re.fullmatch(r"(.+) <([^<>]+)> ([0-9]+) ([+-][0-9]{4})", line)
    require(match, "unsupported commit identity")
    name, email, stamp, offset = match.groups()
    zone = dt.datetime.strptime(offset, "%z").tzinfo
    date = dt.datetime.fromtimestamp(int(stamp), zone)
    require(date.strftime("%z") == offset, "unsupported offset")
    return dict(name=name, email=email, date=date.isoformat())


def commit_data(raw):
    header, message = raw.decode().split("\n\n", 1)
    lines = header.split("\n")
    require(lines[0].startswith("tree ") and lines[-2].startswith("author ")
            and lines[-1].startswith("committer ")
            and all(re.fullmatch("parent [a-f0-9]{40}", x) for x in lines[1:-2]),
            "unsupported signed or extended commit")
    return dict(tree=lines[0][5:], parents=[x[7:] for x in lines[1:-2]],
                author=actor(lines[-2][7:]), committer=actor(lines[-1][10:]),
                message=message)


def plan(revision):
    pending = set(git("rev-list", "--objects", "--no-object-names", revision).splitlines())
    objects = {}

    def add(kind, oid):
        if oid not in pending:
            return
        pending.remove(oid)
        raw = run("git", "cat-file", kind, oid)
        prefix = f"{kind} {len(raw)}\0".encode()
        require(hashlib.sha1(prefix + raw).hexdigest() == oid, "local object mismatch")
        if kind == "commit":
            body = commit_data(raw)
            add("tree", body["tree"])
        elif kind == "tree":
            entries = []
            while raw:
                entry, raw = raw.split(b"\0", 1)
                mode, path = entry.decode().split(" ", 1)
                child, raw = raw[:20].hex(), raw[20:]
                require(mode in ("40000", "100644", "100755"), "unsupported mode")
                child_type = "tree" if mode == "40000" else "blob"
                add(child_type, child)
                entries.append(dict(path=path, mode=mode.zfill(6), type=child_type, sha=child))
            body = dict(tree=entries)
        else:
            body = dict(content=base64.b64encode(raw).decode(), encoding="base64")
        objects[oid] = (kind + "s", body)

    for oid in git("rev-list", "--topo-order", "--reverse", revision).splitlines():
        add("commit", oid)
    require(not pending, "incomplete object plan")
    return objects


def rest_sync(sha, apply):
    require(git("rev-parse", "--is-shallow-repository") == "false", "shallow")
    old = guard(sha)
    require(git("rev-parse", "--symbolic-full-name", "main@{u}") == TRACK,
            "unexpected upstream")
    tracked = git("rev-parse", TRACK)
    git("merge-base", "--is-ancestor", tracked, old)
    git("merge-base", "--is-ancestor", old, sha)
    revision = old + ".." + sha
    audit(revision)
    objects = plan(revision)
    print("REST", old, "->", sha, len(objects), "objects")
    if not apply:
        return
    if old != sha:
        require(guard(sha) == old, "target changed before upload")
        for oid, (path, body) in objects.items():
            require(api(path, body, "POST")["sha"] == oid, "REST object mismatch " + oid)
        require(guard(sha) == old, "target changed before update")
        result = api("refs/heads/main", dict(sha=sha, force=False), "PATCH")
        require(result["ref"] == MAIN and result["object"]["sha"] == sha, "update mismatch")
    require(guard(sha) == sha, "remote verification failed")
    if tracked != sha:
        git("update-ref", "--no-deref", TRACK, sha, tracked)
    accepted(sha)
    require(git("rev-parse", "main@{u}") == sha, "tracking verification failed")
    print("verified private origin/main", sha)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("sha")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--rest", action="store_true")
    args = parser.parse_args()
    try:
        (rest_sync if args.rest else sync)(args.sha, args.apply)
    except Exception as error:
        sys.exit(str(error) if isinstance(error, RuntimeError) else type(error).__name__)

