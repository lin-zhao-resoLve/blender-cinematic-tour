"""Run from repo root with python -m unittest discover -s tests. No bpy or GPU required."""

from argparse import Namespace
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import wave

import cv2 as cv
import numpy as np

SKILL = Path(__file__).resolve().parents[1] / "skills" / "blender-cinematic-tour"
sys.path.insert(0, str(SKILL / "scripts"))
import tour
import finish
import delivery


class TourTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        (self.base / "studio.blend").write_text("stub")
        (self.base / ".tour-cache").mkdir()
        self.opts = Namespace(
            shots=None,
            mode="final",
            threads=0,
            device="CPU",
            offline=True,
            ambient_only=False,
            clay=False,
            no_stabilize=False,
            refresh=False,
        )
        self.cfg = {
            "title": "<Gallery>",
            "fps": 24,
            "size": [160, 90],
            "shots": [
                {"file": "studio.blend", "start": 97, "count": 6},
                {"file": "studio.blend", "start": 193, "count": 6, "render_size": [320, 180]},
            ],
        }

    def plan(self):
        return tour.make_plan(self.base, self.cfg, self.opts)

    def test_selected_shot_keeps_time_and_uses_center(self):
        self.opts.shots = "2"
        self.opts.mode = "smoke"
        (take,) = self.plan()["takes"]
        self.assertEqual(take["offset"], 6)
        self.assertEqual(take["job"]["frames"], [194, 195, 196, 197])
        self.assertEqual(take["job"]["width"], 160)
        self.assertEqual(take["job"]["samples"], 3)

    def test_invalid_resolutions(self):
        for size in ([161, 90], [640, 270], [80, 44]):
            self.cfg["shots"][1]["render_size"] = size
            with self.assertRaises(ValueError):
                self.plan()

    def test_geometry_preview_skips_audio_and_overlay(self):
        self.cfg["audio"] = ["offline.wav"]
        self.cfg["shots"][0]["overlay"] = "not-yet-made.png"
        self.opts.mode = "smoke"
        self.opts.clay = True
        self.assertEqual(self.plan()["audio"], [])
        self.assertIsNone(self.plan()["takes"][0]["overlay"])

    def test_missing_file(self):
        self.cfg["shots"][1]["file"] = "missing.blend"
        with self.assertRaises(FileNotFoundError):
            self.plan()

    def test_boston_timing(self):
        cfg = tour.load(SKILL / "presets" / "boston.json")
        seq = [i for s in cfg["shots"] for i in range(s["start"], s["start"] + s["count"])]
        self.assertEqual(seq, list(range(1, 961)))
        self.assertEqual(cfg["shots"][1]["render_size"], [3840, 2160])

    def test_resume_and_invalidate(self):
        plan = self.plan()
        history = []

        def generate(cmd, script, flags, log, gpu):
            j = tour.load(Path(flags[1]))
            history.append(j["frames"])
            for f in j["frames"]:
                cv.imwrite(
                    str(Path(j["output"]) / f"{f:06d}.png"),
                    np.full((j["height"], j["width"], 3), 115, "uint8"),
                )

        with patch.object(tour, "invoke", generate):

            def run():
                tour.render_all(["test"], self.base, plan, self.base / ".tour-cache", [None], self.opts)

            run()
            run()
            self.assertEqual(len(history), 2)
            path = plan["takes"][0]["paths"][2]
            path.write_bytes(b"truncated")
            run()
            self.assertEqual(history[2], [99])
            (self.base / "media").mkdir()
            (self.base / "media" / "cloth.pc2").write_bytes(b"changed")
            run()
            self.assertEqual(len(history), 5)

    def test_film(self):
        with wave.open(str(self.base / "tone.wav"), "wb") as wav:
            wav.setparams((1, 2, 48000, 0, "NONE", ""))
            wav.writeframes((1000 * np.sin(np.arange(24000) * 0.12)).astype("<i2").tobytes())
        self.cfg["audio"] = ["tone.wav", "tone.wav"]
        self.opts.shots = "2,1"
        plan = self.plan()
        for k, take in enumerate(plan["takes"]):
            take["paths"] = []
            for i in take["job"]["frames"]:
                path = self.base / f"{i}.png"
                frame = np.full((take["job"]["height"], take["job"]["width"], 3), 40 + k * 160, "uint8")
                cv.imwrite(str(path), frame)
                take["paths"].append(path)
            rendered = list(finish.frames(take["paths"]))
            self.assertTrue(all(np.array_equal(im, frame) for im in rendered))
        delivery.publish(self.base, plan, self.opts)
        html = (self.base / "index.html").read_text()
        self.assertIn("&lt;Gallery&gt;", html)
        self.assertIn("KB", html)
        self.assertIn("data-media=", (self.base / "offline.html").read_text())
        self.assertNotIn(str(self.base), html)
        report = json.loads((self.base / "report.json").read_text())
        self.assertEqual([f["frames"] for f in report["files"]], [12, 6])
        for f in report["files"]:
            self.assertTrue(f["audio"])
            self.assertIn(f["file"], html)
            self.assertEqual(
                f["sha256"], hashlib.sha256((self.base / f["file"]).read_bytes()).hexdigest()
            )
        raw = subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(self.base / "tour.mp4"),
                "-f",
                "rawvideo",
                "-pix_fmt",
                "gray",
                "-",
            ]
        )
        means = np.frombuffer(raw, dtype="uint8").reshape(12, -1).mean(axis=1)
        self.assertLess(means[:6].max(), 60)
        self.assertGreater(means[6:].min(), 180)


if __name__ == "__main__":
    unittest.main()
