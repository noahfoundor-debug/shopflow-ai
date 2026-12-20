import copy
import io
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont, ImageChops, ImageStat
from workers.render import render, digest, sha, RenderError


def ff(*args):
    return subprocess.check_output(["ffmpeg", "-v", "error", "-xerror", *args])


class Movies(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        dest = self.root / "out"
        dest.mkdir()
        self.out = dest / "movie.mp4"
        wav = self.root / "tone.wav"
        ff("-f", "lavfi", "-i", "sine=frequency=440:duration=20", wav)
        self.job = dict(template="hotpot-classic@1", title="山城火锅", slots={},
                        audio=dict(path=str(wav), sha256=sha(wav), revoked=False,
                                   scope="authorized-local-test", expires=time.time()+600))
        for i, (name, caption) in enumerate(zip(
                ["pot", "dish", "storefront", "interior"],
                ["麻辣锅底", "招牌鲜菜", "欢迎光临", "围炉小聚"])):
            path = self.root / (name+".png")
            photo = Image.new("RGB", (720, 640), "magenta")
            draw = ImageDraw.Draw(photo)
            draw.rectangle((180, 0, 539, 639), ["red", "green", "blue", "orange"][i])
            draw.ellipse((210, 120+i*40, 490, 400+i*40), fill="white")
            photo.save(path)
            self.job["slots"][name] = dict(path=str(path), assetHash=sha(path),
                                           confirmed=True, crop="0.25,0,0.5,1", caption=caption)
        self.interior = self.job["slots"].pop("interior")

    def test_movies(self):
        font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 24)
        hashes = set()
        for template, order in [
            ("hotpot-classic@1", ["pot", "dish", "storefront"]),
            ("hotpot-signature@1", ["storefront", "interior", "pot", "dish"])
        ]:
            job = self.job
            job["template"] = template
            if len(order) == 4:
                job["slots"]["interior"] = self.interior
            old = self.out.read_bytes() if self.out.exists() else None
            replace = os.replace

            def publish(src, dst):
                self.assertEqual(self.out.read_bytes() if self.out.exists() else None, old)
                self.assertEqual(src.parent.parent, dst.parent)
                replace(src, dst)

            with patch("workers.render.os.replace", side_effect=publish) as move:
                r = render(job, digest(job), self.out)
                move.assert_called_once()
            print(self.out.stat().st_size, r)
            self.assertTrue(r["ok"] and r["ffmpeg"] and r["elapsed_ms"] > 0)
            self.assertEqual(r["input_sha256"], digest(job))
            self.assertEqual(r["sha256"], sha(self.out))
            hashes.add(r["sha256"])
            for stream in r["probe"]["streams"]:
                self.assertAlmostEqual(float(stream["duration"]), len(order)*5, delta=.05)
            for i, name in enumerate(order):
                slot = job["slots"][name]
                self.assertNotEqual(slot["assetHash"], r["sha256"])
                raw = ff("-ss", str(i*5+2), "-i", self.out, "-frames:v", "1",
                         "-f", "image2pipe", "-c:v", "png", "-")
                actual = Image.open(io.BytesIO(raw)).convert("RGB")
                with Image.open(slot["path"]) as source:
                    expected = source.crop((180, 0, 540, 640))
                self.assertEqual(actual.size, expected.size)
                boxes = [(0, 90, 360, 535)]
                for y, line in [(32, "山城火锅"), (540, slot["caption"])]:
                    draw = ImageDraw.Draw(expected)
                    draw.rectangle((0, y, 359, y+55), "black")
                    draw.text((180, y+28), line, font=font, anchor="mm", fill="white")
                    boxes.append((130, y+12, 230, y+44))
                diff = ImageChops.difference(actual, expected)
                errors = [round(max(ImageStat.Stat(diff.crop(box)).mean), 2) for box in boxes]
                print(name, errors)
                self.assertLess(max(errors), 8)
            self.assertEqual(list(self.out.parent.iterdir()), [self.out])
        self.assertEqual(len(hashes), 2)

    def test_failures(self):
        attempts = set()
        real = subprocess.run

        def interrupt(*args, **kw):
            cmd = args[0]
            if "-framerate" in cmd:
                movie = cmd[-1]
                self.assertNotIn(movie.parent, attempts)
                attempts.add(movie.parent)
                movie.write_bytes(b"partial")
                if case == "timeout":
                    raise subprocess.TimeoutExpired(cmd, 1)
                return subprocess.CompletedProcess(cmd, 1, b"", b"failed")
            return real(*args, **kw)

        for case in ["slot", "photo", "crop", "title", "caption", "track", "scope",
                     "expired", "revoked", "photo_hash", "audio_hash", "digest",
                     "timeout", "encoder"]:
            job = copy.deepcopy(self.job)
            pot = job["slots"]["pot"]
            audio = job["audio"]
            if case == "slot": del job["slots"]["pot"]
            if case == "photo": pot["path"] += ".missing"
            if case == "crop": pot["crop"] = "0,0,2,1"
            if case == "title": job["title"] = ""
            if case == "caption": pot["caption"] = ""
            if case == "track": audio["path"] += ".missing"
            if case == "scope": audio["scope"] = ""
            if case == "expired": audio["expires"] = 1
            if case == "revoked": audio["revoked"] = True
            if case == "photo_hash": pot["assetHash"] = ""
            if case == "audio_hash": audio["sha256"] = ""
            for existing in (False, True):
                with self.subTest(case=case, existing=existing):
                    self.out.unlink(missing_ok=True)
                    if existing:
                        self.out.write_bytes(b"old")
                    with patch("subprocess.run", side_effect=interrupt), self.assertRaises(RenderError) as ctx:
                        render(job, "" if case == "digest" else digest(job), self.out)
                    r = ctx.exception.record
                    self.assertTrue(r["error"] and r["ffmpeg"] and r["elapsed_ms"])
                    self.assertFalse(r["ok"] or r["sha256"])
                    self.assertEqual(list(self.out.parent.iterdir()), [self.out] if existing else [])
                    if existing:
                        self.assertEqual(self.out.read_bytes(), b"old")
        self.assertEqual(len(attempts), 4)
