from test_review import Review
import socket
import subprocess
import sys
import time
import unittest


class Web(Review):
    def test_preview(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            port = s.getsockname()[1]
        self.fs.save("index.html","<h1>Desk</h1><script>console.error('fixture-error')</script>")
        def git(*args):
            subprocess.run(["git",*args],cwd=self.fs.root,check=True,capture_output=True)
        git("init")
        git("add",".")
        git("-c","user.name=Test","-c","user.email=test@example.invalid","commit","-m","base")
        (self.fs.root/"b.js").write_text("user change")
        def approved(action,payload):
            req = self.gate.add("test","project_action",(action,payload))
            self.gate.decide(req.id,True)
            self.assertTrue(req.done.wait(30))
            self.assertEqual(req.status,"completed",str(req.result)[:200])
            return req.result
        self.assertIn("b.js",approved("status",{})["stdout"])
        file = approved("batch_read",{"paths":["index.html"]})["files"][0]
        approved("plan",{"steps":["preview","fix console error","verify"]})
        argv = [sys.executable,"-m","http.server",str(port),"--bind","127.0.0.1"]
        job = self.gate.add("test","project_action",("run",{"argv":argv,"timeout":45}))
        self.gate.decide(job.id,True)
        try:
            for _ in range(50):
                with socket.socket() as probe:
                    if probe.connect_ex(("127.0.0.1",port))==0:
                        break
                if job.done.is_set():
                    self.fail(str(job.result))
                time.sleep(.1)
            shot = self.gate.add("test","project_action",("preview",{"port":port}))
            self.gate.decide(shot.id,True)
            self.assertTrue(shot.done.wait(30))
            self.assertEqual(shot.status,"completed",str(shot.result)[:150])
            self.assertTrue(shot.result["data"].startswith("iVBOR"))
            self.assertIn("error fixture-error",shot.result["messages"])
            self.assertIn("GET /",job.stage)
            approved("patch",{"changes":[{"path":"index.html","sha256":file["sha256"],
                                          "content":"<h1>Delivered</h1>"}]})
            final = approved("preview",{"port":port})
            self.assertNotEqual(final["data"],shot.result["data"])
            self.assertNotIn("error fixture-error",final["messages"])
            self.assertIn("+<h1>Delivered",approved("diff",{})["stdout"])
            self.assertEqual(self.fs.read("b.js")["text"],"user change")
        finally:
            self.gate.finish(job,"denied")
        time.sleep(1)
        with socket.socket() as probe:
            self.assertNotEqual(probe.connect_ex(("127.0.0.1",port)),0)


if __name__=="__main__":
    unittest.main()
