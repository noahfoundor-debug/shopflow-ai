"""Create and fully decode a five-second synthetic template original."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys


def generate(target):
    tools = Path(os.getenv("LOCALAPPDATA", ".")) / "hermes/tools"
    exe = shutil.which("ffmpeg") or next(tools.glob("ffmpeg*/bin/ffmpeg.exe"), None)
    if not exe:
        raise SystemExit("Missing FFmpeg with libx264")
    command = [exe, "-nostdin", "-v", "error", "-xerror"]
    subprocess.run(command + [
        "-n", "-f", "lavfi", "-i", "testsrc2=size=360x640:rate=24:duration=5",
        "-c:v", "libx264", "-threads", "1", "-crf", "29", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", "-f", "mp4", target], check=True)
    decoded = subprocess.check_output(command + ["-i", target, "-f", "framemd5", "-"])
    frames = [line.split(b",")[-1] for line in decoded.splitlines() if not line.startswith(b"#")]
    if len(frames) != 120 or len(set(frames)) < 2:
        raise ValueError("Expected 120 moving frames")
    print(target, "120 frames", hashlib.sha256(target.read_bytes()).hexdigest())


if __name__ == "__main__":
    generate(Path(sys.argv[1]))
