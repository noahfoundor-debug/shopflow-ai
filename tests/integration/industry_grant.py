"""Register only the synthetic uploads from this isolated browser run."""
import json
from pathlib import Path
import sqlite3
import sys

from result_flow import BatchFixture
from batch_fixture import db

tmp = Path(sys.argv[1])
case = json.loads((tmp/"cases.json").read_bytes())["cases"][int(sys.argv[2])]
f = BatchFixture()
f.tmpdir, f.preview_dir = tmp/"db", tmp/"preview"
with sqlite3.connect(f.cfg.db_path.as_uri()+"?mode=ro", uri=True) as conn:
    conn.row_factory = sqlite3.Row
    [row] = conn.execute("SELECT id,name,category,tenant FROM shops WHERE name=? AND tenant='local' AND owner='employee'", (case["name"],))
    f.shop = dict(row)
    assert db.industry_fields(conn,row["id"]) == case["selection"]
    f.hashes = dict(conn.execute("SELECT slot,sha256 FROM photos WHERE shop_id=?", (row["id"],)))
    assert all(case["files"][k]["sha256"] == v for k,v in f.hashes.items())
f.fixtures = {}
versions = [v for v,t in db.RENDER_CONFIG.items() if row["category"] in t["applicable_categories"]
            and set(db.RENDER_SLOTS[v]) <= f.hashes.keys()]
for v in versions:
    if f.fixtures:
        with sqlite3.connect(f.cfg.db_path) as conn:
            conn.execute("DELETE FROM reviewers WHERE shop_id=? AND actor='inspector'", (row["id"],))
            conn.execute("DELETE FROM approved_scenes WHERE shop_id=?", (row["id"],))
    f.profile(v)
if versions:
    f.authorize(f.shop)
(tmp/"versions.json").write_text(json.dumps({v:db.RENDER_SLOTS[v] for v in versions}))
