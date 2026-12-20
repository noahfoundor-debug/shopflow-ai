"""Real video validation and controlled local storage for video intake (BE07).

Video bytes are never trusted by extension or client Content-Type.  The
validator checks the ISO-BMFF signature and structure and, when local
FFmpeg/FFprobe binaries are available, fully decodes the stream with ffmpeg.
All staged objects live under one server controlled directory; no client path,
URL or redirect is ever followed.
"""
import hashlib
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile

import mp4


class VideoMediaError(ValueError):
    def __init__(self, message, code="UNSUPPORTED_MEDIA"):
        super().__init__(message)
        self.code = code


_MP4_BRANDS = {
    b"isom", b"iso2", b"iso3", b"iso4", b"iso5", b"iso6",
    b"mp41", b"mp42", b"avc1", b"dash", b"msnv", b"M4V ", b"qt  ",
    b"hvc1", b"hev1", b"av01", b"vp09",
}
_VIDEO_CODECS = {"h264", "hevc", "vp9", "av1", "mpeg4", "hvc1", "hev1"}


def _find_tool(name):
    found = shutil.which(name)
    if found:
        return found
    local = os.getenv("LOCALAPPDATA")
    if local:
        tools = Path(local) / "hermes" / "tools"
        if tools.is_dir():
            pattern = "ffmpeg*/bin/%s.exe" % name if os.name == "nt" else "ffmpeg*/bin/%s" % name
            matches = sorted(tools.glob(pattern))
            if matches:
                return str(matches[0])
    return None


def decode_tools():
    return _find_tool("ffmpeg"), _find_tool("ffprobe")


def _run(cmd, timeout=60):
    try:
        return subprocess.run(cmd, capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise VideoMediaError("video decode tool failed: %s" % err)


def _decode_check(path, expected_duration_ms=None):
    """Run local ffprobe/ffmpeg if available.

    Returns a dict describing the decode; raises VideoMediaError when a
    present decoder rejects the bytes.  When the tools are unavailable the
    caller keeps the structural ISO-BMFF validation result.
    """
    ffmpeg, ffprobe = decode_tools()
    if not ffprobe or not ffmpeg:
        return {"decode_check": "structural_only", "video_codec": None,
                "duration_ms": expected_duration_ms, "width": None, "height": None}
    probe = _run([ffprobe, "-v", "error", "-show_entries",
                  "format=format_name,duration:stream=codec_type,codec_name,width,height,duration",
                  "-of", "json", str(path)])
    if probe.returncode != 0 or probe.stderr.strip():
        raise VideoMediaError("ffprobe could not decode the video")
    try:
        import json
        info = json.loads(probe.stdout.decode("utf-8"))
    except Exception:
        raise VideoMediaError("ffprobe returned invalid metadata")
    fmt = info.get("format") or {}
    if "mp4" not in str(fmt.get("format_name", "")).lower():
        raise VideoMediaError("container is not MP4")
    streams = info.get("streams") or []
    videos = [s for s in streams if s.get("codec_type") == "video"]
    if not videos:
        raise VideoMediaError("no decodable video stream")
    video = videos[0]
    codec = str(video.get("codec_name") or "").lower()
    if codec not in _VIDEO_CODECS:
        raise VideoMediaError("unsupported video codec: %s" % codec)
    try:
        width = int(video.get("width") or 0)
        height = int(video.get("height") or 0)
    except (TypeError, ValueError):
        width = height = 0
    if width <= 0 or height <= 0:
        raise VideoMediaError("invalid video dimensions")
    duration = None
    for raw in (video.get("duration"), fmt.get("duration")):
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if value > 0:
            duration = int(round(value * 1000))
            break
    if duration is None or duration <= 0:
        if expected_duration_ms is None or expected_duration_ms <= 0:
            raise VideoMediaError("video duration is missing")
        duration = int(expected_duration_ms)
    dec = _run([ffmpeg, "-nostdin", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"])
    if dec.returncode != 0 or dec.stderr.strip():
        raise VideoMediaError("full video decode failed")
    return {"decode_check": "ffmpeg_full", "video_codec": codec,
            "duration_ms": int(duration), "width": width, "height": height}


def _check_signature_and_structure(raw):
    if not isinstance(raw, (bytes, bytearray)) or len(raw) == 0:
        raise VideoMediaError("empty video payload")
    raw = bytes(raw)
    if len(raw) < 32:
        raise VideoMediaError("truncated video payload")
    if raw[4:8] != b"ftyp":
        raise VideoMediaError("missing ISO-BMFF ftyp signature")
    size = int.from_bytes(raw[0:4], "big")
    if size < 16 or size > len(raw):
        raise VideoMediaError("invalid ftyp box size")
    brand = raw[8:12]
    if brand not in _MP4_BRANDS:
        raise VideoMediaError("unsupported MP4 brand")
    try:
        info = mp4.parse_mp4(raw)
    except mp4.Mp4Error as err:
        raise VideoMediaError("invalid MP4 structure: %s" % err)
    return raw, dict(info, brand=brand.decode("ascii", "replace").strip())


def inspect_video_bytes(raw, max_bytes=100 * 1024 * 1024, existing_path=None):
    """Validate raw video bytes and return real metadata.

    ``existing_path`` may point at the same bytes on disk so ffmpeg does not
    need a temporary copy (used for already staged objects).
    """
    if not isinstance(raw, (bytes, bytearray)):
        raise VideoMediaError("video payload must be bytes")
    if len(raw) > max_bytes:
        raise VideoMediaError("video exceeds maximum size of %d bytes" % max_bytes)
    raw, info = _check_signature_and_structure(raw)
    tmp_dir = None
    try:
        if existing_path is not None:
            check_path = Path(existing_path)
        else:
            tmp_dir = tempfile.TemporaryDirectory(prefix="shopflow-intake-")
            check_path = Path(tmp_dir.name) / "candidate.mp4"
            check_path.write_bytes(raw)
        decoded = _decode_check(check_path, info.get("duration_ms"))
    finally:
        if tmp_dir is not None:
            tmp_dir.cleanup()
    return {
        "format": "mp4",
        "ext": ".mp4",
        "content_type": "video/mp4",
        "size": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "duration_ms": int(decoded.get("duration_ms") or info.get("duration_ms") or 0),
        "width": decoded.get("width"),
        "height": decoded.get("height"),
        "video_codec": decoded.get("video_codec"),
        "decode_check": decoded.get("decode_check"),
        "video_tracks": int(info.get("video_tracks", 1)),
        "brand": info.get("brand"),
    }


def inspect_video_file(path, max_bytes=100 * 1024 * 1024):
    path = Path(path)
    if path.is_symlink():
        raise VideoMediaError("staged video must not be a symlink")
    try:
        resolved = path.resolve(strict=True)
    except OSError:
        raise VideoMediaError("staged video does not exist")
    if not resolved.is_file():
        raise VideoMediaError("staged video is not a regular file")
    try:
        size = resolved.stat().st_size
    except OSError:
        raise VideoMediaError("staged video cannot be read")
    if size > max_bytes:
        raise VideoMediaError("video exceeds maximum size of %d bytes" % max_bytes)
    try:
        raw = resolved.read_bytes()
    except OSError:
        raise VideoMediaError("staged video cannot be read")
    return inspect_video_bytes(raw, max_bytes=max_bytes, existing_path=resolved)


def controlled_root(cfg, create=False):
    configured = getattr(cfg, "intake_media_dir", None)
    if configured:
        root = Path(configured)
    else:
        root = Path(cfg.data_dir) / "intake-media"
    root = root.expanduser().resolve()
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root


def safe_stored_path(root, relpath):
    if not isinstance(relpath, str) or not relpath.strip():
        raise VideoMediaError("invalid stored object path")
    if "\\" in relpath or relpath.startswith("/") or ":" in relpath:
        raise VideoMediaError("stored object path escapes controlled root")
    parts = [part for part in relpath.split("/") if part]
    if not parts or any(part in (".", "..") for part in parts):
        raise VideoMediaError("stored object path escapes controlled root")
    root = Path(root).resolve()
    candidate = root / Path(*parts)
    try:
        if candidate.is_symlink():
            raise VideoMediaError("stored object must not be a symlink")
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, ValueError):
        raise VideoMediaError("stored object is missing or escapes controlled root")
    if not resolved.is_file():
        raise VideoMediaError("stored object is not a regular file")
    return resolved


def read_stored_object(cfg, relpath):
    root = controlled_root(cfg, create=False)
    path = safe_stored_path(root, relpath)
    try:
        if path.stat().st_size > getattr(cfg, "max_video_bytes", 100 * 1024 * 1024):
            raise VideoMediaError("video exceeds maximum size")
        return path.read_bytes(), path
    except OSError:
        raise VideoMediaError("stored object cannot be read")


def store_uploaded_object(cfg, tenant, source_hash, raw):
    """Persist bytes under the controlled root and return relative POSIX path."""
    root = controlled_root(cfg, create=True)
    folder = root / "objects" / tenant
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (source_hash + ".mp4")
    try:
        target.resolve().relative_to(root)
    except (OSError, ValueError):
        raise VideoMediaError("invalid storage path")
    if target.exists():
        if target.is_symlink():
            raise VideoMediaError("existing staged object is a symlink")
        try:
            existing = target.read_bytes()
        except OSError:
            raise VideoMediaError("existing staged object cannot be read")
        if hashlib.sha256(existing).hexdigest() == source_hash:
            return target.relative_to(root).as_posix()
        raise VideoMediaError("existing staged object failed digest check")
    tmp = folder / (".tmp-" + secrets.token_hex(8))
    try:
        with open(tmp, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, target)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise VideoMediaError("cannot store staged object")
    return target.relative_to(root).as_posix()


def remove_uploaded_object(cfg, relpath):
    try:
        root = controlled_root(cfg, create=False)
        path = safe_stored_path(root, relpath)
        path.unlink(missing_ok=True)
    except Exception:
        pass
