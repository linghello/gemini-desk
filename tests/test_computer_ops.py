import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
import sys
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "vendor")]

import computer
from computer import Computer
from files import Problem
from host import Gate


class ComputerOps(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.drives = {}
        self.mounts = {}
        for letter in "CDE":
            root = self.base / ("drive-" + letter)
            root.mkdir()
            st = root.stat()
            actual = (st.st_dev, st.st_ino, "mock-" + letter)
            self.mounts[letter + ":"] = (root, actual)
            self.drives[letter + ":"] = list(actual)
        self.backup = self.base / "protected-backup"
        self.patcher = patch.object(computer, "volume_info", lambda letter: self.mounts[letter])
        self.patcher.start(); self.addCleanup(self.patcher.stop)
        self.c, self.d, self.e = [self.mounts[x + ":"][0] for x in "CDE"]
        (self.d / "projectA" / "src").mkdir(parents=True)
        (self.e / "projectB").mkdir(parents=True)
        (self.d / "projectA" / "src" / "a.txt").write_text("alpha\nbeta\n", encoding="utf-8")
        self.fs = Computer(self.drives, self.backup, "D:/projectA")
        self.gate = Gate(self.fs, self.base / "state")
        self.addCleanup(self.gate.tasks.shutdown)
        self.gate.policies["one"] = "ask"

    def approve(self, action, payload):
        req = self.gate.add("one", "project_action", (action, payload))
        self.gate.decide(req.id, True)
        self.assertTrue(req.done.wait(15), (action, req.stage))
        self.assertEqual(req.status, "completed", (action, req.result))
        return req

    def test_relative_paths_cross_project_move_and_trash_recovery(self):
        read = self.approve("batch_read", {"paths": ["src/a.txt"]})
        self.assertEqual(read.result["files"][0]["path"], "D:/projectA/src/a.txt")
        sha = read.result["files"][0]["sha256"]
        patched = self.approve("patch", {"changes": [
            {"path": "src/a.txt", "sha256": sha, "content": "alpha\nBETA\n"}]})
        self.assertEqual((self.d / "projectA/src/a.txt").read_text(encoding="utf-8"), "alpha\nBETA\n")
        found = self.approve("search", {"query": "BETA"})
        self.assertEqual(found.result["hits"][0]["path"], "D:/projectA/src/a.txt")
        moved_req = self.gate.add("one", "project_action", ("move", {
            "source": "src/a.txt", "destination": "E:/projectB/out/a.txt"}))
        self.assertIn("跨磁盘或跨项目移动", moved_req.preview())
        self.gate.decide(moved_req.id, True)
        self.assertTrue(moved_req.done.wait(10))
        self.assertEqual(moved_req.status, "completed", moved_req.result)
        self.assertFalse((self.d / "projectA/src/a.txt").exists())
        self.assertEqual((self.e / "projectB/out/a.txt").read_text(encoding="utf-8"), "alpha\nBETA\n")
        trashed = self.approve("trash", {"path": "E:/projectB/out/a.txt"})
        self.assertFalse((self.e / "projectB/out/a.txt").exists())
        self.approve("recover", {"trash_id": trashed.result["trash_id"], "destination": "D:/projectA/restored/a.txt"})
        self.assertEqual((self.d / "projectA/restored/a.txt").read_text(encoding="utf-8"), "alpha\nBETA\n")
        with self.assertRaises(Problem):
            self.gate.add("one", "project_action", ("patch", {"changes": [
                {"path": "C:/Windows/blocked.txt", "sha256": "", "content": "no"}]}))


if __name__ == "__main__":
    unittest.main()
