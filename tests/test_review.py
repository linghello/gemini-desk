import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/"app"),str(ROOT/"vendor")]
from host import Gate
from files import Workspace


class Review(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.fs = Workspace(base/"project",base/"history")
        self.gate = Gate(self.fs)
        self.gate.policies["test"] = "project"
        self.changes = []
        for name in ["a.html","b.js"]:
            sha = self.fs.save(name,"original")["sha256"]
            self.changes.append(dict(path=name,sha256=sha,content="updated"))

    def request(self,action):
        data = {"changes":self.changes} if action in ("patch","dry_run") else {}
        req = self.gate.add("test","project_action",(action,data))
        self.assertFalse(req.auto)
        return req

    def test_stale(self):
        req = self.request("patch")
        self.assertIn("a.html",req.preview())
        (self.fs.root/"b.js").write_text("mine")
        self.gate.decide(req.id,True)
        self.assertEqual(req.status,"failed")
        self.assertEqual(self.fs.read("a.html")["text"],"original")
        self.assertEqual(self.fs.read("b.js")["text"],"mine")

    def test_rollback(self):
        save = self.fs.save
        def fail_second(path,*args):
            if path=="b.js":
                raise OSError()
            return save(path,*args)
        req = self.request("patch")
        with patch.object(self.fs,"save",fail_second):
            self.gate.decide(req.id,True)
        self.assertEqual(req.status,"failed")
        self.assertIn("[]",req.result["error"])
        self.assertEqual(self.fs.read("a.html")["text"],"original")

    def test_dirty(self):
        def git(*args):
            subprocess.run(["git",*args],cwd=self.fs.root,check=True,capture_output=True)
        git("init")
        git("add",".")
        git("-c","user.name=Test","-c","user.email=test@example.invalid","commit","-m","fixture")
        (self.fs.root/"b.js").write_text("mine")
        self.changes.pop()
        for action in ["status","dry_run","patch","diff"]:
            req = self.request(action)
            self.gate.decide(req.id,True)
            self.assertEqual(req.status,"completed",req.result)
            if action=="dry_run":
                self.assertEqual(self.fs.read("a.html")["text"],"original")
            if action=="status":
                self.assertIn("b.js",req.result["stdout"])
        self.assertIn("+updated",req.result["stdout"])
        stage = self.gate.add("test","project_action",("stage",{"paths":["a.html"]}))
        self.assertFalse(stage.auto)
        self.gate.decide(stage.id,True)
        self.assertEqual(stage.result["exit_code"],0)
        staged = self.request("staged")
        self.gate.decide(staged.id,True)
        self.assertIn("+updated",staged.result["stdout"])
        self.assertNotIn("b.js",staged.result["stdout"])
        self.assertEqual(self.fs.read("b.js")["text"],"mine")


if __name__=="__main__":
    unittest.main()

