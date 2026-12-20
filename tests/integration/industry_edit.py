"""Verify the actual post-edit rows, without changing application state."""
import json
from pathlib import Path
import sqlite3
import sys

tmp = Path(sys.argv[1])
cases = json.loads((tmp/"cases.json").read_bytes())["cases"]
before, after = [cases[int(n)] for n in sys.argv[2:]]
versions = json.loads((tmp/"versions.json").read_bytes())
with sqlite3.connect((tmp/"db/shopflow.sqlite3").as_uri()+"?mode=ro",uri=True) as conn:
    [(store,tag)] = conn.execute("""SELECT id,tagId FROM shops JOIN shop_industry ON shop_id=id
        WHERE name=? AND tenant='local' AND owner='employee'""",(before["name"],))
    assert tag == after["selection"]["tagId"]
    assets = dict(conn.execute("SELECT slot,sha256 FROM photos WHERE shop_id=?", (store,)))
    assert assets == {k:before["files"][k]["sha256"] for slots in versions.values() for k in slots}
    rows = conn.execute("SELECT template_version,invalidated_at,invalidated_reason FROM confirmations WHERE shop_id=?", (store,)).fetchall()
    assert {v for v,_,_ in rows} == versions.keys()
    assert all(at and reason=="profile" for _,at,reason in rows)
    assert not conn.execute("SELECT 1 FROM revisions WHERE shop_id=? AND confirmable=1",(store,)).fetchone()
print("PASS correction",len(assets),"photos retained",len(rows),"confirmations invalidated")
