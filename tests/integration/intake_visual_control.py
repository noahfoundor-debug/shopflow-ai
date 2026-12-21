"""Real HTTP control for visual abstention. A negative result is not recognition."""
from contextlib import closing
import json
from pathlib import Path
import subprocess
import sys
import unittest

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/api/tests"))
import test_intake as harness


class VisualControl(harness.IntakeHttpBase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Intended scene fixed before inference: a cinema with screen and tiered seats.
        image = Image.new("RGB", (320, 240), "#141325")
        draw = ImageDraw.Draw(image)
        draw.rectangle((42, 12, 278, 120), "#e6f5ff")
        for i in range(4):
            w = 24 + i * 5
            for x in range(0, 320, w):
                if abs(x + w // 2 - 160) > 22:
                    y = 132 + i * 26
                    draw.rounded_rectangle((x, y, x+w-3, y+31), 7, "#991534", "#df5266")
        ffmpeg, probe = harness.intake_media.decode_tools()
        path = Path(cls.temp.name) / "001.mp4"
        subprocess.run([ffmpeg, "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                        "-s", "320x240", "-r", "12", "-i", "-", "-an", "-map_metadata", "-1",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
                       input=image.tobytes()*24, check=True, timeout=30)
        info = json.loads(subprocess.check_output([probe, "-v", "error", "-show_streams",
                          "-show_format", "-of", "json", str(path)], timeout=30))
        stream, = info["streams"]
        assert stream["codec_type"] == "video"
        for obj in (stream, info["format"]):
            assert not set(obj.get("tags", {})) - {"major_brand", "minor_version", "compatible_brands",
                "encoder", "language", "handler_name", "vendor_id"}
        cls.clip = path.read_bytes()

    def submit(self, metadata=None):
        with closing(harness.db.connect(self.cfg.db_path)) as conn:
            response, _ = self.intake_fetch(conn, raw=self.clip, metadata=metadata)
        video = response.json()
        self.assertEqual((video["review"], video["revision"], video["history"]), ("pending", 1, []))
        return video

    def test_picture_only_abstains(self):
        video = self.submit()
        labels = video["labels"]
        self.assertEqual((labels["industries"], labels["confidence"]), ([], 0))
        self.assertTrue(any(e.startswith("frame:") or e == "video:decoded" for e in labels["evidence"]))
        denied = self.post("/api/videos/%s/reviews" % video["videoId"],
                           {"expectedRevision": 1, "decision": "approved", "reason": "checked"},
                           user="reviewer", status=422)
        self.assertEqual(denied.json(), {"error": "INVALID_LABELS"})
        self.assertEqual(self.get("/api/videos/" + video["videoId"], status=200).json(), video)

    def test_same_bytes_with_title(self):
        name = "\u7535\u5f71\u9662"
        video = self.submit({"title": name})
        self.assertIn(harness.db.TAGS[name]["id"], [i["tagId"] for i in video["labels"]["industries"]])


if __name__ == "__main__":
    unittest.main()
