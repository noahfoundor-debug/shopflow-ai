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


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("sha")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        sync(args.sha, args.apply)
    except Exception as error:
        sys.exit(str(error) if isinstance(error, RuntimeError) else type(error).__name__)

