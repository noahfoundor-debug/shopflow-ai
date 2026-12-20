"""Use BE03 fixture only inside start.py's disposable browser database."""
import sys
import json
from pathlib import Path
from contract_schema import validate

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root/"services/api/tests"))
from batch_fixture import BatchFixture

tmp = Path(sys.argv[1])
assert (tmp/"profile/DevToolsActivePort").is_file()
fixture = BatchFixture()
fixture.tmpdir = tmp/"db"
fixture.preview_dir = tmp/"preview"
assert fixture.cfg.db_path.is_file()
action = sys.argv[2]
if action == "timeout":
    assert fixture.timeout_once()
elif action in ("active", "revoked"):
    fixture.authorize(dict(id=sys.argv[3], tenant="local"), action)
else:
    paths = json.loads((root/"contracts/openapi.local.json").read_bytes())["paths"]
    failed = []
    for op, status, body in json.load(sys.stdin):
        spec = paths["/v1/"+op]["post"]["responses"][str(status)]["content"]["application/json"]["schema"]
        try:
            validate(body, spec)
        except AssertionError:
            failed.append((op, status, [line.get("reason", "<missing>") for line in body.get("lines", [])]))
    if failed:
        sys.exit("Contract mismatches (operation, status, reasons): "+str(failed))
