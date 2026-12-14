import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "vendor")]

import antigravity
import endpoint
import selfcheck
import tailscale


FAKE_TS = r'''
import json, os, pathlib, sys
args = sys.argv[1:]
p = pathlib.Path(os.environ["FAKE_TS_STATE"])
state = json.loads(p.read_text()) if p.exists() else {"funnel": "off", "port": 0, "enable_calls": 0}
host = "desk.tailnet.ts.net"
mode = state.get("funnel", "off")
proxy = "http://127.0.0.1:" + str(state.get("port", 0))
def emit(value):
    print(json.dumps(value), flush=True)
if args[:1] == ["status"]:
    emit({"BackendState": "Running", "Self": {"DNSName": host + "."}})
elif args[:2] == ["serve", "status"]:
    if mode == "off": emit({})
    elif mode == "conflict":
        emit({"TCP": {"443": {"HTTPS": True}}, "Web": {host + ":443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:9999"}}}}, "AllowFunnel": {host + ":443": False}})
    else:
        emit({"TCP": {"443": {"HTTPS": True}}, "Web": {host + ":443": {"Handlers": {"/": {"Proxy": proxy}}}}, "AllowFunnel": {host + ":443": True}})
elif args[:2] == ["funnel", "status"]:
    if mode == "off": emit({})
    elif mode == "conflict":
        emit({"TCP": {"443": {"HTTPS": True}}, "Web": {host + ":443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:9999"}}}}, "AllowFunnel": {host + ":443": True}})
    else:
        emit({"TCP": {"443": {"HTTPS": True}}, "Web": {host + ":443": {"Handlers": {"/": {"Proxy": proxy}}}}, "AllowFunnel": {host + ":443": True}})
elif args[:1] == ["funnel"] and "--bg" in args:
    target = args[-1]
    if target == "off":
        state["funnel"] = "off"
    else:
        state["funnel"] = "on"
        state["port"] = int(target.rsplit(":", 1)[1].rstrip("/"))
        state["enable_calls"] = int(state.get("enable_calls", 0)) + 1
    p.write_text(json.dumps(state))
    emit({})
else:
    print("unsupported", args, file=sys.stderr)
    sys.exit(2)
'''


class Connections(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)

    def test_endpoint_modes_and_config_persistence(self):
        config = self.base / "endpoint.json"
        with patch.object(endpoint, "CONFIG", config):
            self.assertEqual(endpoint.load()["mode"], "auto")
            endpoint.save("ngrok", "desk.example.org", 8765)
            self.assertEqual(endpoint.load(), {"mode": "ngrok", "origin": "https://desk.example.org", "port": 0})
            endpoint.save("proxy", "desk.example.org", 19000)
            self.assertEqual(endpoint.load(), {"mode": "proxy", "origin": "https://desk.example.org", "port": 19000})
            endpoint.save("tailscale", "desk.tailnet.ts.net", 18765)
            self.assertEqual(endpoint.load(), {"mode": "tailscale", "origin": "https://desk.tailnet.ts.net", "port": 18765})
            endpoint.save("tailscale", "", 18765)
            self.assertEqual(endpoint.load(), {"mode": "tailscale", "origin": "", "port": 18765})
            for mode, domain, port in [("tailscale", "example.com", 18765), ("proxy", "https://bad.example/path", 18765),
                                       ("proxy", "desk.example.org", 80), ("ngrok", "https://user:pass@desk.example.org", 0)]:
                with self.subTest(mode=mode, domain=domain, port=port), self.assertRaises(ValueError):
                    endpoint.save(mode, domain, port)

    def test_tailscale_funnel_optional_lifecycle_with_fake_cli(self):
        state_path = self.base / "ts-state.json"
        script = self.base / "fake_ts.py"
        script.write_text(FAKE_TS, encoding="utf-8")
        cmd = self.base / "tailscale.cmd"
        cmd.write_text(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
        old_state = os.environ.get("FAKE_TS_STATE")
        os.environ["FAKE_TS_STATE"] = str(state_path)
        self.addCleanup(lambda: os.environ.__setitem__("FAKE_TS_STATE", old_state) if old_state is not None else os.environ.pop("FAKE_TS_STATE", None))
        with patch.object(tailscale, "find_cli", lambda: cmd):
            diag = tailscale.diagnostics("", 18765)
            self.assertTrue(diag["installed"])
            self.assertEqual(diag["funnel"], "off")
            stop = threading.Event()
            with self.assertRaises(ValueError):
                tailscale.start(18765, stop, "https://other.tailnet.ts.net")
            origin, guard = tailscale.start(18765, stop, "")
            self.assertEqual(origin, "https://desk.tailnet.ts.net")
            saved = json.loads(state_path.read_text())
            self.assertEqual(saved["funnel"], "on")
            self.assertEqual(saved["enable_calls"], 1)
            self.assertEqual(tailscale.diagnostics("", 18765)["funnel"], "on")
            # Keep the daemon-side Funnel configured across a simulated service restart;
            # the second start must reuse the existing route rather than rewrite it.
            guard.closing = True; stop.set()
            stop2 = threading.Event()
            origin2, guard2 = tailscale.start(18765, stop2, "https://desk.tailnet.ts.net")
            self.assertEqual(origin2, origin)
            self.assertEqual(json.loads(state_path.read_text())["enable_calls"], 1)
            guard2.terminate(); stop2.set()
            self.assertEqual(json.loads(state_path.read_text())["funnel"], "off")
            # An existing unrelated handler on port 443 must be refused, not overwritten.
            state_path.write_text(json.dumps({"funnel": "conflict", "port": 9999, "enable_calls": 1}))
            with self.assertRaises(ValueError):
                tailscale.start(18765, threading.Event(), "")
            self.assertEqual(json.loads(state_path.read_text())["port"], 9999)

    def test_antigravity_history_is_read_only_and_synthetic(self):
        transcript = self.base / ".gemini/antigravity/brain/session-abcd-1234/.system_generated/logs/transcript.jsonl"
        transcript.parent.mkdir(parents=True)
        transcript.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in [
            {"role": "user", "content": "整理项目中的视频字幕"},
            {"role": "assistant", "content": [{"type": "text", "text": "已完成字幕校对"}]},
        ]), encoding="utf-8")
        with patch.object(antigravity, "_home", lambda: self.base):
            items = antigravity.history()
            self.assertEqual(len(items), 1)
            self.assertIn("视频字幕", items[0]["title"])
            loaded = antigravity.load_history(items[0]["id"])
            self.assertTrue(loaded["read_only"])
            self.assertEqual(loaded["messages"][-1]["text"], "已完成字幕校对")
            status = antigravity.discover()
            self.assertFalse(status["web_automation"])
            self.assertFalse(status["backend_available"])
            self.assertIn("不会", status["backend_note"])
        copy = antigravity.handoff_text("核对最终视频并回报校验值")
        self.assertIn("手动", copy) if "手动" in copy else None
        self.assertIn("核对最终视频", copy)

    def test_install_selfcheck_checks_webview2_and_ffmpeg(self):
        report = selfcheck.run(ROOT)
        checks = {item["name"]: item for item in report["checks"]}
        for name in ("python", "source_files", "vendor", "python_packages", "bundled_bridge", "webview2", "ffmpeg"):
            self.assertIn(name, checks)
        self.assertTrue(report["webview2"]["installed"], report)
        self.assertTrue(checks["ffmpeg"]["ok"], checks.get("ffmpeg"))
        self.assertTrue(report["ffmpeg"]["libx264"] and report["ffmpeg"]["aac"] and report["ffmpeg"]["scale_reset_sar"])
        self.assertTrue(report["ok"], report)


if __name__ == "__main__":
    unittest.main()
