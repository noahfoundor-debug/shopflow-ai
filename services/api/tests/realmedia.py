"""Temporary fixture helpers for BE02 tests (no media checked into the repo).

Real MP4 fixtures are generated at test time by the integration tool
`tests/integration/media.py` from commit 139ded6 (extracted via git show to a
temporary directory and called read-only). If git/commit or FFmpeg is not
available, a minimal ISO-BMFF fallback with real mvhd metadata is written so
duration parsing still runs; the returned dict reports which path was used.
"""
import contextlib
import hashlib
import importlib.util
import io
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
INTEGRATION_COMMIT = "139ded6"
FRONTEND_COMMIT = "36a4222"
FRONTEND_FILES = [
    "index.html",
    "styles.css",
    "src/app.js",
    "src/api.js",
    "src/contract.js",
    "src/placeholder.js",
    "src/sha256.js",
    "src/slots.js",
    "src/store.js",
]


def _git_show(spec):
    return subprocess.check_output(
        ["git", "show", spec], cwd=str(REPO_ROOT), stderr=subprocess.DEVNULL
    )


def _box(box_type, payload):
    return (8 + len(payload)).to_bytes(4, "big") + box_type + payload


def make_fallback_mp4(duration_ms=500, seed=0):
    """Minimal ISO-BMFF (ftyp/moov/mvhd/trak/mdia/mdhd+hdlr/mdat) with real metadata."""
    duration_ms = max(1, int(duration_ms))
    timescale = 1000
    ftyp = _box(b"ftyp", b"isom" + (0x200).to_bytes(4, "big") + b"isomiso2mp41")
    mvhd_payload = (
        b"\x00\x00\x00\x00"          # version/flags
        + (0).to_bytes(4, "big")     # creation
        + (0).to_bytes(4, "big")     # modification
        + timescale.to_bytes(4, "big")
        + duration_ms.to_bytes(4, "big")
        + b"\x00" * 80               # rate/volume/reserved/matrix/next_track etc.
    )
    mvhd = _box(b"mvhd", mvhd_payload)
    mdhd_payload = (
        b"\x00\x00\x00\x00"
        + (0).to_bytes(4, "big")
        + (0).to_bytes(4, "big")
        + timescale.to_bytes(4, "big")
        + duration_ms.to_bytes(4, "big")
        + b"\x00\x00\x00\x00"
    )
    mdhd = _box(b"mdhd", mdhd_payload)
    hdlr = _box(b"hdlr", b"\x00\x00\x00\x00" + b"\x00" * 4 + b"vide" + b"\x00" * 12)
    mdia = _box(b"mdia", mdhd + hdlr)
    tkhd = _box(b"tkhd", b"\x00\x00\x00\x00" + b"\x00" * 76)
    trak = _box(b"trak", tkhd + mdia)
    moov = _box(b"moov", mvhd + trak)
    body_len = max(64, 512)
    mdat_payload = bytes(((i * 31 + seed * 17) % 256) for i in range(body_len))
    mdat = _box(b"mdat", mdat_payload)
    return ftyp + moov + mdat


def generate_real_mp4(target, duration=0.5, size="160x90"):
    """Generate a real decodable MP4 using 139ded6 integration media.py."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    tools_dir = target.parent / "_media_tool_139ded6"
    tools_dir.mkdir(parents=True, exist_ok=True)
    tool_path = tools_dir / "integration_media_139ded6.py"
    module = None
    try:
        source = _git_show("139ded6:tests/integration/media.py").decode("utf-8")
        tool_path.write_text(source, encoding="utf-8")
        spec = importlib.util.spec_from_file_location(
            "integration_media_139ded6", str(tool_path))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    except Exception:
        module = None
    if module is not None and hasattr(module, "generate"):
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                module.generate(target, duration=duration, size=size)
            data = target.read_bytes()
            return {
                "fixture": "tests/integration/media.py@139ded6",
                "duration_ms": int(round(float(duration) * 1000)),
                "sha256": hashlib.sha256(data).hexdigest(),
                "size": len(data),
            }
        except (SystemExit, Exception):
            pass
    data = make_fallback_mp4(duration_ms=int(round(float(duration) * 1000)),
                             seed=sum(ord(ch) for ch in target.name))
    target.write_bytes(data)
    return {
        "fixture": "fallback-synthetic-iso-bmff",
        "duration_ms": int(round(float(duration) * 1000)),
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
    }


def generate_template_fixtures(preview_dir, durations=None):
    """Create template mp4 files; durations are real seconds (default short test values)."""
    if durations is None:
        durations = {
            "hotpot-classic": 0.5,
            "hotpot-signature": 1,
            "hotpot-promo": 1.5,
            "hotpot-person": 2,
        }
    results = {}
    for template_id, duration in durations.items():
        size = "320x180" if template_id == "hotpot-promo" else "160x90"
        results[template_id] = generate_real_mp4(
            Path(preview_dir) / (template_id + ".mp4"), duration=duration, size=size)
    return results


def materialize_frontend_36a4222(dest_dir):
    """Write the exact 36a4222 workbench files plus excluded decoys into dest_dir."""
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    for rel in FRONTEND_FILES:
        data = _git_show("36a4222:apps/web/" + rel)
        path = dest / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    decoys = [
        "README.md", "package.json", "tests/http_test.py", "tests/unit.test.mjs",
        "tests/fixtures/dish.png", "src/extra.js", "scripts/run.js",
        "node_modules/pkg/index.js", ".env", ".git/config", "assets/logo.svg",
    ]
    for rel in decoys:
        path = dest / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("decoy\n", encoding="utf-8")
    return dest
