"""Read the intake contract shipped at this commit. Does not modify it."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
CONTRACTS = ROOT / "contracts"
sys.path.insert(0, str(ROOT / "tests" / "integration"))
from contract_schema import validate  # noqa: E402

INTAKE_PATHS = (
    "/api/videos",
    "/api/videos/{videoId}",
    "/api/videos/{videoId}/corrections",
    "/api/videos/{videoId}/reviews",
    "/api/videos/match",
)
INTAKE_OPERATIONS = (
    "intakeVideo",
    "getVideo",
    "correctVideo",
    "reviewVideo",
    "matchVideos",
)


def read_json(name):
    return json.loads((CONTRACTS / name).read_bytes())


def load():
    return (
        read_json("openapi.intake.json"),
        read_json("intake.examples.json"),
        read_json("catalog.identity.json"),
    )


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


def field_names(api, schema):
    return set(api["components"]["schemas"][schema]["properties"])
