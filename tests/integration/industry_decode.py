"""Bind each downloaded file to the committed attempt, independent of batch order."""
import json
from pathlib import Path
import sqlite3
import sys
from result_flow import movie

tmp = Path(sys.argv[1])
versions = json.loads((tmp/"versions.json").read_bytes())
seen = set()
with sqlite3.connect((tmp/"db/shopflow.sqlite3").as_uri()+"?mode=ro",uri=True) as conn:
    for attempt in sys.argv[2:]:
        job, digest = conn.execute("""SELECT job,outputHash FROM attempts
            JOIN render_inputs USING(lineId) JOIN render_results USING(attempt)
            WHERE attempt=?""", (attempt,)).fetchone()
        version = json.loads(job)["template"]
        assert version not in seen
        seen.add(version)
        m = json.loads((tmp/(attempt+".json")).read_bytes())
        assert m["deliveryId"] and m["attempt"] == attempt and m["outputHash"] == digest
        movie(tmp/"decoded.mp4", (tmp/(attempt+".mp4")).read_bytes(), digest, len(versions[version])*5)
assert seen == versions.keys()
