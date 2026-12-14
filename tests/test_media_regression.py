import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "vendor")]

from files import Workspace
from host import Gate
import media
from PIL import Image


def find_media_bin():
    candidates = []
    if os.environ.get("GEMINI_DESK_MEDIA_BIN"):
        candidates.append(Path(os.environ["GEMINI_DESK_MEDIA_BIN"]))
    candidates += [ROOT / "app/bin", ROOT.parent / "GeminiDesk/bin"]
    winget = Path.home() / "AppData/Local/Microsoft/WinGet/Packages"
    try:
        for found in winget.glob("**/ffmpeg.exe"):
            candidates.append(found.parent)
    except OSError:
        pass
    for folder in candidates:
        if (folder / "ffmpeg.exe").is_file() and (folder / "ffprobe.exe").is_file():
            return folder
    return None


class MediaRegression(unittest.TestCase):
    def setUp(self):
        media_bin = find_media_bin()
        if not media_bin:
            self.skipTest("bundled ffmpeg.exe and ffprobe.exe are not available")
        patcher = unittest.mock.patch.object(media, "BIN", media_bin)
        patcher.start(); self.addCleanup(patcher.stop)
        self.ffmpeg = str(media_bin / "ffmpeg.exe")
        temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.fs = Workspace(self.base / "project", self.base / "history")
        self.gate = Gate(self.fs, self.base / "state")
        self.addCleanup(self.gate.tasks.shutdown)
        self.gate.policies["one"] = "ask"

    def ff(self, *args):
        kwargs = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "timeout": 60}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        subprocess.run([self.ffmpeg, "-y", "-hide_banner", "-loglevel", "error", *args], check=True, **kwargs)

    def make_media(self):
        self.ff("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24", "-f", "lavfi", "-i",
                "sine=frequency=440:sample_rate=44100", "-t", "1.8", "-c:v", "libx264",
                "-pix_fmt", "yuv420p", "-c:a", "aac", str(self.fs.root / "clip.mp4"))
        self.ff("-f", "lavfi", "-i", "sine=frequency=660:sample_rate=44100", "-t", "2",
                "-c:a", "pcm_s16le", str(self.fs.root / "music.wav"))
        Image.new("RGB", (320, 180), (35, 110, 210)).save(self.fs.root / "still.png")
        (self.fs.root / "subs.srt").write_text(
            "1\n00:00:00,100 --> 00:00:00,700\n第一幕\n\n2\n00:00:00,900 --> 00:00:01,500\n第二幕\n", encoding="utf-8")

    def approve_wait(self, op, args, timeout=70):
        req = self.gate.add("one", op, args)
        self.assertFalse(req.auto)
        self.assertTrue(self.gate.decide(req.id, True))
        self.assertTrue(req.done.wait(timeout), f"{op} did not finish: {req.stage}")
        return req

    def test_render_inspect_image_and_assets_still_work(self):
        self.make_media()
        original = self.approve_wait("inspect", ("clip.mp4", "0.2,1.0", 2, -1))
        self.assertEqual(original.status, "completed", original.result)
        self.assertEqual(len(original.result["frames"]), 2)
        self.assertTrue(original.result["audio"])
        clips = [
            {"path": "clip.mp4", "start": 0, "end": 1.5},
            {"path": "still.png", "duration": 0.5},
        ]
        args = ("成片/拼接.mp4", json.dumps(clips), "360x202", 24, "contain", "music.wav",
                0.15, "subs.srt", 0.05, "[]", "")
        rendered = self.approve_wait("render", args)
        self.assertEqual(rendered.status, "completed", rendered.result)
        result = rendered.result
        target = self.fs.root / "成片/拼接.mp4"
        self.assertTrue(target.is_file())
        self.assertTrue(result["full_decode"] and result["verified"])
        self.assertAlmostEqual(result["duration"], 2.0, delta=0.12)
        self.assertEqual(result["video"]["width"], 360)
        self.assertEqual(result["video"]["height"], 202)
        self.assertEqual(result["captions"], 2)
        self.assertEqual(result["sha256"], hashlib.sha256(target.read_bytes()).hexdigest())
        # Existing destination must not be overwritten.
        before = target.read_bytes()
        again = self.approve_wait("render", args)
        self.assertEqual(again.status, "failed")
        self.assertEqual(target.read_bytes(), before)
        viewed = self.approve_wait("inspect", ("成片/拼接.mp4", "0.3,1.5", 2, -1))
        self.assertEqual(viewed.status, "completed", viewed.result)
        self.assertEqual(len(viewed.result["frames"]), 2)
        self.assertGreater(viewed.result["duration"], 1.8)
        image_req = self.approve_wait("image", ("still.png",))
        self.assertEqual(image_req.status, "completed", image_req.result)
        self.assertEqual(image_req.result["mime"], "image/png")
        # ZIP import keeps only supported media and never runs bundled scripts.
        with zipfile.ZipFile(self.fs.root / "素材包.zip", "w") as archive:
            archive.write(self.fs.root / "still.png", "inside.png")
            archive.writestr("evil.py", "raise SystemExit(1)\n")
        unpacked = self.approve_wait("unpack", ("素材包.zip", "导入素材"))
        self.assertEqual(unpacked.status, "completed", unpacked.result)
        self.assertTrue((self.fs.root / "导入素材/inside.png").is_file())
        self.assertFalse((self.fs.root / "导入素材/evil.py").exists())


if __name__ == "__main__":
    unittest.main()
