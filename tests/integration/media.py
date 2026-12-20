"""Create and fully decode a five-second synthetic template original."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys


TEMPLATES = {"hotpot-classic": 15, "hotpot-signature": 20, "hotpot-promo": 12, "hotpot-person": 18}


def generate(target, duration=5, size="360x640"):
    tools = Path(os.getenv("LOCALAPPDATA", ".")) / "hermes/tools"
    exe = shutil.which("ffmpeg") or next(tools.glob("ffmpeg*/bin/ffmpeg.exe"), None)
    if not exe:
        raise SystemExit("Missing FFmpeg with libx264")
    command = [exe, "-nostdin", "-v", "error", "-xerror"]
    print(exe, subprocess.check_output([exe, "-version"]).splitlines()[0].decode())
    subprocess.run(command + [
        "-n", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=24:duration={duration}",
        "-c:v", "libx264", "-threads", "1", "-crf", "29", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", "-f", "mp4", target], check=True)
    decoded = subprocess.check_output(command + ["-i", target, "-f", "framemd5", "-"])
    frames = [line.split(b",")[-1] for line in decoded.splitlines() if not line.startswith(b"#")]
    if len(frames) != duration*24 or len(set(frames)) < 2:
        raise ValueError("Unexpected frame count or static video")
    print(target, len(frames), "frames", hashlib.sha256(target.read_bytes()).hexdigest())


def templates(directory):
    for name, duration in TEMPLATES.items():
        generate(directory/(name+".mp4"), duration, "640x360" if name == "hotpot-promo" else "360x640")


if __name__ == "__main__":
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as tmp:
        target = Path(tmp)/"original.mp4"
        generate(target)
        if "--browser" in sys.argv:
            from playback import verify
            verify(target)
        if "--templates" in sys.argv:
            templates(Path(tmp))
