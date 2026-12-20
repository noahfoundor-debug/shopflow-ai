"""Always execute independent real-service suites, even after failures."""
from pathlib import Path
import subprocess
import sys

failed = []
for name, script, flags in [
    ("HTTP photo", "smoke.py", ["--workflow","photo"]),
    ("HTTP native video", "smoke.py", ["--workflow","video"]),
    ("workbench photo", "start.py", ["--accept"]),
    ("workbench video", "start.py", ["--accept","--video"]),
    ("Chrome synthetic delivery", "result_flow.py", ["--full"]),
]:
    print("RUN",name,flush=True)
    try:
        subprocess.run([sys.executable,"-B",str(Path(__file__).with_name(script)),*flags],
                       check=True)
    except subprocess.CalledProcessError:
        failed.append(name)
        print("FAIL or pending",name,flush=True)
if failed:
    raise SystemExit("Acceptance incomplete: "+", ".join(failed))
print("PASS all acceptance suites")
