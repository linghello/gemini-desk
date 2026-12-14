import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "vendor")]

from files import Workspace
from host import Gate, make_app
from gemini_bridge.owner_auth import OwnerAuth
from starlette.testclient import TestClient


class MCPWorkbench(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.fs = Workspace(self.base / "project", self.base / "history")
        self.gate = Gate(self.fs, self.base / "state")
        self.addCleanup(self.gate.tasks.shutdown)
        origin = "https://local.example"
        self.auth = OwnerAuth(self.base / "auth.sqlite3", origin, "test")
        self.app = make_app(origin, 41122, self.auth, self.gate)
        with self.auth.tx() as db:
            self.token = self.auth.issue(db, "test").access_token
        self.client = TestClient(self.app, base_url=origin)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.headers = {"Authorization": "Bearer " + self.token, "Accept": "application/json, text/event-stream"}
        self.seq = 0

    def rpc(self, method, params=None):
        self.seq += 1
        response = self.client.post("/mcp", headers=self.headers,
                                    json={"jsonrpc": "2.0", "id": self.seq, "method": method, "params": params or {}})
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertNotIn("error", payload, payload)
        return payload["result"]

    def tool(self, name, **arguments):
        result = self.rpc("tools/call", {"name": name, "arguments": arguments})
        first = result["content"][0]
        data = json.loads(first["text"]) if first["type"] == "text" else first
        return data, result

    def approve(self, count=1, wait=True):
        seen = set()
        approved = []
        def worker():
            deadline = time.time() + 20
            while len(approved) < count and time.time() < deadline:
                with self.gate.mutex:
                    reqs = [r for r in self.gate.requests.values() if r.id not in seen and r.status == "pending"]
                    for req in reqs:
                        seen.add(req.id)
                        self.gate.decide(req.id, True)
                        approved.append(req)
                time.sleep(.02)
        thread = threading.Thread(target=worker)
        thread.start()
        return thread, approved

    def test_tools_sessions_project_actions_and_idempotent_tasks(self):
        listed = self.rpc("tools/list")
        names = {x["name"] for x in listed["tools"]}
        self.assertTrue({"session_action", "project_action", "task_status", "task_list", "request_status",
                         "inspect_media", "render_video", "import_assets"} <= names)
        opened, _ = self.tool("session_action", action="open", payload={"title": "MCP 聊天 A"})
        self.assertEqual(opened["status"], "completed")
        sid = opened["session_id"]
        # Patch with session_id must route to the session workspace and require approval.
        th, approved = self.approve(1)
        patched, _ = self.tool("project_action", action="patch",
                               payload={"changes": [{"path": "a.txt", "sha256": "", "content": "hello"}]},
                               session_id=sid)
        th.join(3)
        self.assertEqual(patched["status"], "completed", patched)
        self.assertTrue((self.fs.root / "a.txt").is_file())
        # Idempotent task submission: the second MCP call returns the same receipt without another approval.
        script = ("import pathlib,time; p=pathlib.Path('run-count.txt'); "
                  "p.write_text(str(int(p.read_text())+1) if p.exists() else '1'); print('mcp-task-ok', flush=True)")
        task_payload = {"argv": [sys.executable, "-c", script], "timeout": 15, "idempotency_key": "mcp-key"}
        th, approved = self.approve(1)
        first, _ = self.tool("project_action", action="run", payload=task_payload, session_id=sid)
        th.join(3)
        self.assertEqual(first["status"], "completed", first)
        task_id = first["result"]["task_id"]
        second, _ = self.tool("project_action", action="run", payload=task_payload, session_id=sid)
        self.assertEqual(second["status"], "completed", second)
        self.assertTrue(second.get("duplicate"))
        self.assertEqual(second["request_id"], task_id)
        self.assertEqual((self.fs.root / "run-count.txt").read_text(), "1")
        status, _ = self.tool("task_status", task_id=task_id)
        self.assertEqual(status["status"], "completed", status)
        self.assertIn("mcp-task-ok", status["task"]["log_tail"])
        tasks, _ = self.tool("task_list", limit=10)
        self.assertTrue(any(t["id"] == task_id for t in tasks["tasks"]))
        # Other chat session remains independent.
        other, _ = self.tool("session_action", action="open", payload={"title": "MCP 聊天 B"})
        self.assertNotEqual(other["session_id"], sid)
        # A revoked connection cannot submit new MCP calls or read prior tasks.
        owner = next(iter(self.gate.requests.values())).owner
        self.gate.detach(owner)
        rejected, _ = self.tool("list_files", path=".")
        self.assertEqual(rejected["status"], "rejected", rejected)
        denied_task, _ = self.tool("task_status", task_id=task_id)
        self.assertEqual(denied_task["status"], "unknown", denied_task)


if __name__ == "__main__":
    unittest.main()
