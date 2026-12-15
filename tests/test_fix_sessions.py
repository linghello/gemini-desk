"""Regression contracts for the local session gate and desktop settings."""
import asyncio
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "vendor")]

from files import Problem, Workspace
from host import Gate
from panel import Panel
from session_store import SessionStore


class SessionIsolation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.fs = Workspace(self.base / "project", self.base / "backup")
        self.other = Workspace(self.base / "second", self.base / "other-backup")
        self.gate = Gate(self.fs, self.base / "state")
        self.addCleanup(self.gate.tasks.shutdown)
        self.a, self.b = [self.gate.open_session("one", name)["id"] for name in ("A", "B")]
        backups = patch("panel.backup_for", lambda p: self.base / ("backup-" + Path(p).name))
        backups.start()
        self.addCleanup(backups.stop)

    def listing(self, sid):
        return self.gate.add("one", "listing", (".", False), session_id=sid)

    def grant(self, sid):
        req = self.listing(sid)
        self.assertFalse(req.auto)
        self.gate.grant_similar("one", req.id)
        self.gate.decide(req.id, True)
        self.assertEqual(req.status, "completed")

    def poll(self, req, sid):
        return asyncio.run(self.gate.reply("one", req.id, wait=0, session_id=sid))

    def session_op(self, action, **payload):
        req = self.gate.add("one", "session_action", (action, dict(payload, session_id=self.a)))
        self.assertFalse(req.auto)
        # Keep a lock regression bounded instead of hanging the test runner.
        thread = threading.Thread(target=self.gate.decide, args=(req.id, True), daemon=True)
        thread.start()
        thread.join(3)
        self.assertFalse(thread.is_alive(), action)
        answer = self.poll(req, self.a)
        self.assertEqual(answer["status"], "completed", answer)
        self.assertEqual(self.poll(req, self.b), {"status": "unknown"})
        return answer["result"]

    def test_grants_stay_in_their_session_and_ask_takes_precedence(self):
        self.grant(self.a)
        self.assertTrue(self.listing(self.a).auto)
        self.assertFalse(self.listing(self.b).auto)
        self.assertFalse(self.listing("").auto)
        self.gate.policies["one"] = "project"
        self.gate.set_session_policy("one", self.a, "ask")
        manual = self.listing(self.a)
        self.assertFalse(manual.auto)
        self.assertIsNone(manual.grant_info)
        with self.assertRaises(Problem):
            self.gate.grant_similar("one", manual.id)
        self.assertEqual(SessionStore(self.gate.state_dir).grants_for("one"), [])

    def test_rebind_clears_only_the_moving_session_and_does_not_borrow_auto_run(self):
        self.grant(self.a)
        self.grant(self.b)
        self.gate.policies["one"] = "project"
        self.gate.bind_session("one", self.a, str(self.other.root))
        self.assertFalse(self.listing(self.a).auto)
        continuing = self.listing(self.b)
        self.assertTrue(continuing.auto)
        self.gate.decide(continuing.id, True, True)
        self.assertEqual([g["session"] for g in self.gate.sessions.grants_for("one")], [self.b])
        self.gate.policies["one"] = "ask"
        self.gate.bind_session("one", self.a, str(self.fs.root))
        self.assertFalse(self.listing(self.a).auto)
        self.assertTrue(self.listing(self.b).auto)

    def test_approved_session_transitions_return_receipts_and_invalidate_old_scopes(self):
        old = self.listing(self.a)
        self.gate.decide(old.id, True)
        self.assertEqual(self.poll(old, self.a)["status"], "completed")
        bound = self.session_op("bind", path=str(self.other.root))
        self.assertEqual(bound["project"], str(self.other.root))
        self.assertEqual(self.poll(old, self.a), {"status": "revoked"})
        self.assertEqual(self.session_op("policy", mode="ask")["session"]["mode"], "ask")
        pending = self.listing(self.a)
        self.assertTrue(self.session_op("pause")["session"]["paused"])
        self.assertEqual(pending.status, "denied")
        self.assertEqual(self.session_op("resume")["session"]["mode"], "ask")
        self.assertTrue(self.session_op("close")["closed"])
        with self.assertRaises(Problem):
            self.listing(self.a)
        self.gate.configure("one", self.fs, "ask")
        self.assertEqual(self.listing(self.b).status, "pending")

    def test_panel_toggle_is_local_per_connection_and_durable(self):
        panel = Panel(SimpleNamespace(gate=self.gate, ready=False, error=""), self.base / "recent.json")
        panel._links = {"one": "A", "two": "B"}
        self.gate.bind_session("one", self.b, str(self.other.root))
        old = self.listing("")
        unbound = self.listing(self.a)
        named = self.listing(self.b)
        self.assertTrue(panel.call("session_required", {"key": "one", "value": True})["ok"])
        self.assertTrue(panel._snapshot()["links"][0]["requireSession"])
        self.assertEqual(old.status, "denied")
        self.assertEqual(unbound.status, "denied")
        self.assertEqual(named.status, "pending")
        with self.assertRaisesRegex(Problem, "session_id"):
            self.listing("")
        with self.assertRaisesRegex(Problem, "绑定"):
            self.listing(self.a)
        self.session_op("bind", path=str(self.fs.root))
        self.assertEqual(self.listing(self.a).status, "pending")
        self.assertEqual(self.gate.add("two", "listing", (".", False)).status, "pending")
        self.assertTrue(SessionStore(self.gate.state_dir).requires_id("one"))
        with patch.object(self.gate.sessions, "_save", side_effect=OSError):
            self.assertFalse(panel.call("session_required", {"key": "one", "value": False})["ok"])
        self.assertTrue(self.gate.sessions.requires_id("one"))
        self.assertTrue(panel.call("session_required", {"key": "one", "value": False})["ok"])
        self.assertEqual(self.listing("").status, "pending")

    def test_task_control_and_poll_require_the_current_project(self):
        self.gate.tasks.set_queue_paused(True)
        task = self.gate.tasks.enqueue("one", self.a, "run", self.fs.root, {"argv": [sys.executable, "--version"]})
        payload = {"task_id": task["id"], "op": "instruct", "text": "review"}
        req = self.gate.add("one", "project_action", ("task_control", payload), session_id=self.a)
        self.gate.decide(req.id, True)
        self.assertEqual(req.status, "completed", req.result)
        self.assertEqual(req.result["instructions"][-1]["text"], "review")
        self.gate.bind_session("one", self.a, str(self.other.root))
        self.assertEqual(self.gate.tasks.status(task["id"], owner="one")["state"], "cancelled")
        with self.assertRaises(Problem):
            self.gate.task_status("one", self.a, task["id"])
        with self.assertRaises(Problem):
            self.gate.add("one", "project_action", ("task_control", payload), session_id=self.a)
        self.assertEqual(self.poll(req, self.a), {"status": "revoked"})

    def test_restarted_session_checks_directory_identity(self):
        self.gate.bind_session("one", self.a, str(self.other.root))
        self.other.root.rename(self.base / "moved")
        self.other.root.mkdir()
        self.gate.tasks.shutdown()
        restored = Gate(self.fs, self.base / "state")
        self.addCleanup(restored.tasks.shutdown)
        with self.assertRaises(Problem):
            restored.workspace("one", self.a)
        restored.bind_session("one", self.a, str(self.other.root))
        self.assertEqual(restored.workspace("one", self.a).root, self.other.root)

    def test_window_capture_and_plan_are_always_one_time(self):
        for action, payload in (("windows", {}), ("window_capture", {"title": "Demo"}),
                                ("plan", {"steps": ["A"]})):
            req = self.gate.add("one", "project_action", (action, payload), session_id=self.a)
            self.assertFalse(req.auto)
            self.assertIsNone(req.grant_info)
            with self.assertRaises(Problem):
                self.gate.grant_similar("one", req.id)


if __name__ == "__main__":
    unittest.main()
