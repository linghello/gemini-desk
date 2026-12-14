import base64
import http.server
import io
import json
import os
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "vendor")]

from files import Workspace
from host import Gate
import desktop_ops
import godot_ops


HTML = b"""<!doctype html><title>Desk Web Fixture</title>
<input id="name"><button id="go" onclick="document.getElementById('out').textContent=document.getElementById('name').value+' done'">Run</button>
<div id="out">waiting</div><a id="external" href="https://example.invalid/out">external</a>
<script>
console.error('fixture-error');
fetch('/missing').then(r=>console.log('missing',r.status));
fetch('https://example.invalid/leak').catch(()=>console.log('external blocked'));
</script>"""


class Quiet(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/missing"):
            self.send_response(404); self.end_headers(); self.wfile.write(b"missing"); return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(HTML)))
        self.end_headers(); self.wfile.write(HTML)
    def log_message(self, *args):
        pass


class Desktop(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.fs = Workspace(self.base / "project", self.base / "history")
        self.gate = Gate(self.fs, self.base / "state")
        self.addCleanup(self.gate.tasks.shutdown)
        self.gate.policies["one"] = "ask"

    def run_ok(self, action, payload):
        req = self.gate.add("one", "project_action", (action, payload))
        self.gate.decide(req.id, True)
        self.assertTrue(req.done.wait(25), req.stage)
        self.assertEqual(req.status, "completed", req.result)
        return req.result

    def test_web_preview_steps_and_network_isolation(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Quiet)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            payload = {"port": server.server_address[1], "steps": [
                {"action": "fill", "selector": "#name", "value": "Gemini"},
                {"action": "click", "selector": "#go"},
                {"action": "expect_text", "text": "Gemini done"},
                {"action": "click", "selector": "#external"},
                {"action": "wait", "milliseconds": 250},
            ]}
            req = self.gate.add("one", "project_action", ("preview", payload))
            self.assertEqual(req.status, "pending")
            self.gate.decide(req.id, True)
            self.assertTrue(req.done.wait(25), req.stage)
            self.assertEqual(req.status, "completed", req.result)
            result = req.result
            self.assertEqual(result["title"], "Desk Web Fixture")
            self.assertEqual(result["steps"], 5)
            self.assertIn("error fixture-error", result["console_errors"])
            self.assertTrue(any(x["status"] == 404 and "/missing" in x["url"] for x in result["http_errors"]))
            self.assertTrue(any("example.invalid/leak" in x for x in result["blocked_external"]), result["blocked_external"])
            self.assertTrue(result["final_url"].startswith("http://127.0.0.1:"))
            raw = base64.b64decode(result["data"])
            self.assertTrue(raw.startswith(b"\x89PNG") or raw.startswith(b"\xff\xd8"))
        finally:
            server.shutdown(); server.server_close(); thread.join(3)

    @unittest.skipUnless(os.name == "nt", "Windows desktop only")
    def test_window_list_capture_and_controls(self):
        title = "Gemini Desk Window Test " + str(os.getpid())
        counter = self.base / "key-count.txt"
        # Keep the target in its own message-pumping process, like a real application window.
        gui = (
            "import tkinter as tk,pathlib,sys\n"
            "root=tk.Tk(); root.title(sys.argv[1]); root.geometry('420x220+140+140')\n"
            "state=tk.StringVar(value='count=0'); tk.Label(root,textvariable=state,font=('Segoe UI',18)).pack(expand=True)\n"
            "root.update(); root.focus_force(); root.update()\n"
            "def key(e):\n"
            "    p=pathlib.Path(sys.argv[2]); c=int(p.read_text()) if p.exists() else 0; c+=1\n"
            "    p.write_text(str(c)); state.set('count='+str(c)); root.update_idletasks()\n"
            "root.bind('<KeyPress>',key)\n"
            "root.mainloop()\n"
        )
        proc = subprocess.Popen([sys.executable, "-c", gui, title, str(counter)])
        try:
            deadline = time.time() + 8
            found = False
            while time.time() < deadline and not found:
                try:
                    found = any(x["title"] == title for x in desktop_ops.list_windows(title)["windows"])
                except Exception:
                    pass
                if not found:
                    time.sleep(.1)
            self.assertTrue(found)
            time.sleep(.25)
            req = self.gate.add("one", "project_action", ("windows", {"query": "Gemini Desk Window Test"}))
            self.gate.decide(req.id, True)
            self.assertTrue(req.done.wait(10))
            self.assertEqual(req.status, "completed", req.result)
            matches = [x for x in req.result["windows"] if x["title"] == title]
            self.assertTrue(matches, req.result)
            shot = self.gate.add("one", "project_action", ("window_capture", {"title": title}))
            self.gate.decide(shot.id, True)
            self.assertTrue(shot.done.wait(15), shot.stage)
            self.assertEqual(shot.status, "completed", shot.result)
            self.assertEqual(shot.result["mime"], "image/png")
            self.assertTrue(base64.b64decode(shot.result["data"]).startswith(b"\x89PNG\r\n\x1a\n"))
            sent = godot_ops.send_input(title, [{"action": "confirm"}, {"action": "right"}])
            self.assertEqual(sent["keys_sent"], 2)
            deadline = time.time() + 3
            while time.time() < deadline and not counter.exists():
                time.sleep(.05)
            self.assertEqual(counter.read_text(), "2")
            clip = godot_ops.record(title, 2, 6, [{"action": "space"}])
            self.assertEqual(clip["mime"], "image/webp")
            raw = base64.b64decode(clip["data"])
            self.assertEqual(raw[:4], b"RIFF")
            self.assertEqual(raw[8:12], b"WEBP")
            self.assertGreaterEqual(clip["frames"], 2)
            self.assertGreater(clip["bytes"], 100)
        finally:
            proc.terminate()
            try:
                proc.wait(3)
            except Exception:
                proc.kill(); proc.wait(2)

    def test_godot_status_and_launcher_integration(self):
        status = godot_ops.status(self.fs.root)
        self.assertIn("installed", status)
        self.assertFalse(status["project_ready"])
        # Integration uses a local launcher fixture; a real Godot executable is not installed here.
        project = self.fs.root / "godot-fixture"
        project.mkdir()
        (project / "project.godot").write_text("config_version=5\n", encoding="utf-8")
        launcher = self.base / "godot-fixture.cmd"
        launcher.write_text("@echo off\r\necho fake-godot %*\r\nexit /b 0\r\n", encoding="utf-8")
        with patch.object(godot_ops, "_trusted_godot", lambda: launcher):
            check = godot_ops.status(project)
            self.assertTrue(check["installed"])
            self.assertTrue(check["project_ready"])
            req = self.gate.add("one", "project_action", ("godot_launch", {
                "project_dir": "godot-fixture", "timeout": 15, "idempotency_key": "godot-launcher-fixture"}))
            self.gate.decide(req.id, True)
            self.assertTrue(req.done.wait(20), req.stage)
            self.assertEqual(req.status, "completed", req.result)
            self.assertIn("fake-godot", req.result["log_tail"])
        self.assertEqual(godot_ops.launch_options.__name__, "launch_options")


if __name__ == "__main__":
    unittest.main()
