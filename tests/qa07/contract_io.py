"""Read the intake contract from a fixed commit. Does not modify it."""
import json
import subprocess
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "integration"))
from contract_schema import validate  # noqa: E402

# Direct child of 08c1dac. The worktree is not fast-forwarded onto it.
CONTRACT = "a9d3f2fe49dbb9957623948f46d05e09f863bd75"
TEXT_PATHS = (
    "contracts/openapi.intake.json",
    "contracts/intake.examples.json",
    "docs/phase3/intake.md",
)
INTAKE_PATHS = (
    "/api/video-sources",
    "/api/video-uploads",
    "/api/videos",
    "/api/videos/{videoId}",
    "/api/videos/{videoId}/corrections",
    "/api/videos/{videoId}/reviews",
    "/api/videos/match",
)
INTAKE_OPERATIONS = (
    "listVideoSources",
    "uploadVideo",
    "intakeVideo",
    "getVideo",
    "correctVideo",
    "reviewVideo",
    "matchVideos",
)


class ContractError(Exception):
    pass


def show(path):
    result = subprocess.run(
        ["git", "show", "%s:%s" % (CONTRACT, path)],
        cwd=ROOT, capture_output=True,
    )
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise ContractError("读不到 %s 上的 %s %s" % (CONTRACT[:12], path, detail))
    return result.stdout


def load():
    api = json.loads(show("contracts/openapi.intake.json"))
    examples = json.loads(show("contracts/intake.examples.json"))
    identity = json.loads(show("contracts/catalog.identity.json"))
    return api, examples, identity


def text_blobs():
    return {path: show(path).decode("utf-8") for path in TEXT_PATHS}


def resolve(node, models):
    if isinstance(node, dict):
        if "$ref" in node:
            return resolve(models[node["$ref"].split("/")[-1]], models)
        return {key: resolve(value, models) for key, value in node.items()}
    if isinstance(node, list):
        return [resolve(item, models) for item in node]
    return node


def resolved_model(api, name):
    return resolve(api["components"]["schemas"][name], api["components"]["schemas"])


def operation_ids(api):
    found = []
    for path, item in api["paths"].items():
        for method, operation in item.items():
            if isinstance(operation, dict) and "operationId" in operation:
                found.append((path, method, operation["operationId"]))
    return found


def operation_text(api, operation_id):
    for item in api["paths"].values():
        for operation in item.values():
            if isinstance(operation, dict) and operation.get("operationId") == operation_id:
                return json.dumps(operation, ensure_ascii=False)
    return None


def field_names(api, schema):
    return set(api["components"]["schemas"][schema]["properties"])
