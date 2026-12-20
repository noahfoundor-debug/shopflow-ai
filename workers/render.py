"""Local B7 renderer. Caller supplies a trusted test grant and confirmed bindings."""
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import time

from PIL import Image, ImageDraw, ImageFont, ImageOps

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))
from db import INDUSTRIES, RENDER_CONFIG, RENDER_SLOTS, matches_category

TEMPLATES = {v: tuple(names) for v, names in RENDER_SLOTS.items()}


class RenderError(Exception):
    def __init__(self, record):
        self.record = record
        super().__init__(record["error"])


def digest(job):
    return hashlib.sha256(json.dumps(job, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def sha(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def check_grant(grant):
    require(grant["scope"] == "authorized-local-test" and grant["revoked"] is False
            and math.isfinite(grant["expires"]) and grant["expires"] > time.time(),
            "invalid test grant")


def frame(binding, title, caption, font):
    require(binding["confirmed"] is True, "unconfirmed slot")
    x, y, w, h = map(float, binding["crop"].split(","))
    require(0 <= x < x+w <= 1 and 0 <= y < y+h <= 1, "invalid crop")
    data = Path(binding["path"]).read_bytes()
    require(hashlib.sha256(data).hexdigest() == binding["assetHash"], "photo hash")
    from io import BytesIO
    with Image.open(BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as source:
        photo = ImageOps.exif_transpose(source).convert("RGB")
    a, b = photo.size
    photo = photo.crop((x*a, y*b, (x+w)*a, (y+h)*b))
    require(min(photo.size) > 0, "empty crop")
    result = ImageOps.fit(photo, (360, 640))
    draw = ImageDraw.Draw(result)
    for top, line in [(32, title), (540, caption)]:
        require(isinstance(line, str) and line.strip() and line.isprintable()
                and font.getlength(line) <= 340, "missing or oversized text")
        draw.rectangle((0, top, 359, top+55), fill="black")
        draw.text((180, top+28), line, font=font, fill="white", anchor="mm")
    return result


def render(job: dict, expected_sha256: str, output, *, timeout=90,
           font_path="C:/Windows/Fonts/msyh.ttc") -> dict:
    """Existing parent directory. Returns record with path or raises RenderError(record).

    JSON job: template, title, slots keyed by required name (confirmed, path,
    assetHash, normalized x,y,width,height crop string, caption), audio
    (path, sha256, scope=authorized-local-test, revoked, expires Unix seconds).
    Digest pins the whole job. Only a verified MP4 replaces an existing target.
    """
    start = time.monotonic()
    record = dict(renderer="b7/1", ffmpeg=None, ok=False, sha256=None,
                  input_sha256=None, template=job.get("template"), error=None)

    def remaining():
        left = timeout - (time.monotonic() - start)
        if left <= 0:
            raise TimeoutError("render timeout")
        return left

    def run(*args):
        p = subprocess.run(args, capture_output=True, timeout=remaining())
        if p.returncode or p.stderr:
            raise RuntimeError(p.stderr.decode(errors="replace")[-500:] or "process failed")
        return p.stdout

    try:
        record["input_sha256"] = digest(job)
        record["ffmpeg"] = run("ffmpeg", "-version").decode().splitlines()[0]
        require(record["input_sha256"] == expected_sha256, "job hash")
        job = json.loads(json.dumps(job))
        require(digest(job) == expected_sha256, "changed job")
        require(job["template"] in TEMPLATES, "unsupported template")
        spec = RENDER_CONFIG[job["template"]]
        category = spec["category"]
        if "category" not in job and INDUSTRIES.get(category, {}).get("legacy_jobs"):
            actual = category
        else:
            actual = job.get("category")
        require(isinstance(actual, str) and matches_category(spec, actual),
                "template category mismatch")
        names = TEMPLATES[job["template"]]
        duration = record["seconds"] = len(names)*5
        require(set(job["slots"]) == set(names), "slot mismatch")
        grant = job["audio"]
        check_grant(grant)
        target = Path(output).absolute()
        require(target.suffix.lower() == ".mp4", "expected mp4")
        with tempfile.TemporaryDirectory(dir=target.parent, prefix="attempt-") as folder:
            root = Path(folder)
            track = root / "test.wav"
            track.write_bytes(Path(grant["path"]).read_bytes())
            require(sha(track) == grant["sha256"], "audio hash")
            font = ImageFont.truetype(str(font_path), 24)
            for index, name in enumerate(names):
                slot = job["slots"][name]
                frame(slot, job["title"], slot["caption"], font).save(root / f"{index}.png")
            movie = root / "candidate.mp4"
            run("ffmpeg", "-v", "error", "-xerror", "-framerate", "1/5", "-i",
                root / "%d.png", "-i", track, "-map", "0:v", "-map", "1:a",
                "-vf", "fps=24,format=yuv420p", "-c:v", "libx264", "-c:a", "aac",
                "-t", str(duration), "-movflags", "+faststart", movie)
            info = json.loads(run("ffprobe", "-v", "error", "-show_entries",
                                  "format=format_name:stream=codec_name,width,height,duration",
                                  "-of", "json", movie))
            video, audio = info["streams"]
            require("mp4" in info["format"]["format_name"] and
                    (video["codec_name"], video["width"], video["height"],
                     audio["codec_name"]) == ("h264", 360, 640, "aac") and
                    all(abs(float(s["duration"])-duration) < .05 for s in (video, audio)),
                    "invalid streams or duration")
            run("ffmpeg", "-v", "error", "-xerror", "-i", movie, "-f", "null", "-")
            checksum = sha(movie)
            check_grant(grant)
            remaining()
            os.replace(movie, target)
            record.update(ok=True, path=str(target), sha256=checksum, probe=info)
    except Exception as exc:
        record["error"] = f"{type(exc).__name__}: {exc}"
        raise RenderError(record) from exc
    finally:
        record["elapsed_ms"] = round((time.monotonic()-start)*1000, 2)
    return record
