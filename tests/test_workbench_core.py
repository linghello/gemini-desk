import ctypes
import http.server
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "vendor")]

from files import Workspace
from host import Gate


class _GitHTTP(http.server.ThreadingHTTPServer):
    daemon_threads = True


def start_git_http(root):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def log_message(self, *args):
            pass
        def do_GET(self):
            self._handle()
        def do_POST(self):
            self._handle()
        def _handle(self):
            size = int(self.headers.get("Content-Length", "0") or 0)
            if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
                parts = []
                while True:
                    line = self.rfile.readline().strip()
                    if not line:
                        continue
                    n = int(line.split(b";", 1)[0], 16)
                    if n == 0:
                        self.rfile.readline()
                        break
                    parts.append(self.rfile.read(n))
                    self.rfile.read(2)
                body = b"".join(parts)
            else:
                body = self.rfile.read(size) if size else b""
            parsed = urllib.parse.urlsplit(self.path)
            env = os.environ.copy()
            env.update({
                "GIT_PROJECT_ROOT": str(root), "GIT_HTTP_EXPORT_ALL": "1", "REMOTE_USER": "tester",
                "REQUEST_METHOD": self.command, "PATH_INFO": parsed.path, "QUERY_STRING": parsed.query,
                "CONTENT_TYPE": self.headers.get("Content-Type", ""), "CONTENT_LENGTH": str(len(body)),
            })
            proc = subprocess.run(["git", "http-backend"], input=body, env=env, capture_output=True, timeout=20)
            raw = proc.stdout
            if b"\r\n\r\n" in raw:
                head, payload = raw.split(b"\r\n\r\n", 1)
            elif b"\n\n" in raw:
                head, payload = raw.split(b"\n\n", 1)
            else:
                head, payload = b"", raw
            status = 200
            headers = []
            for line in head.replace(b"\r\n", b"\n").split(b"\n"):
                if b":" not in line:
                    continue
                key, value = line.split(b":", 1)
                if key.lower() == b"status":
                    status = int(value.strip().split()[0])
                elif key.lower() not in (b"connection", b"transfer-encoding", b"content-length"):
                    headers.append((key.decode("latin1"), value.strip().decode("latin1")))
            self.send_response(status)
            for key, value in headers:
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)
    server = _GitHTTP(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


class Core(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.fs = Workspace(self.base / "project", self.base / "history")
        self.gate = Gate(self.fs, self.base / "state")
        self.addCleanup(self.gate.tasks.shutdown)
        self.gate.policies["one"] = "ask"

    def approve(self, action, payload, owner="one", session_id=""):
        req = self.gate.add(owner, "project_action", (action, payload), session_id=session_id)
        self.assertEqual(req.status, "pending", req.preview())
        self.assertTrue(self.gate.decide(req.id, True))
        self.assertTrue(req.done.wait(20), (action, req.status, req.stage))
        return req

    def run_ok(self, action, payload, owner="one", session_id=""):
        req = self.approve(action, payload, owner=owner, session_id=session_id)
        self.assertEqual(req.status, "completed", (action, req.result))
        return req.result

    def test_file_lifecycle_and_batch_rollback(self):
        self.fs.save("src/a.txt", "one\ntwo\nthree\n")
        read = self.run_ok("batch_read", {"paths": [{"path": "src/a.txt", "start_line": 2, "line_count": 2}]})
        self.assertEqual(read["files"][0]["text"], "two\nthree\n")
        initial = self.fs.read("src/a.txt")["sha256"]
        made = self.run_ok("patch", {"changes": [
            {"path": "src/a.txt", "sha256": initial, "content": "one\nTWO\nthree\n"},
            {"path": "new/empty.txt", "sha256": "", "content": ""},
        ]})
        self.assertEqual(len(made["files"]), 2)
        self.assertEqual(self.fs.read("src/a.txt")["text"], "one\nTWO\nthree\n")
        self.assertEqual(self.fs.read("new/empty.txt")["text"], "")
        # A creation in a failing batch is removed again.
        original = self.fs.save
        calls = []
        def fail_second(path, *args):
            calls.append(path)
            if path.startswith("z-"):
                raise OSError("fixture")
            return original(path, *args)
        req = self.gate.add("one", "project_action", ("patch", {"changes": [
            {"path": "created-in-batch.txt", "sha256": "", "content": "temp"},
            {"path": "z-fail.txt", "sha256": "", "content": "fail"},
        ]}))
        from unittest.mock import patch
        with patch.object(self.fs, "save", fail_second):
            self.gate.decide(req.id, True)
        self.assertEqual(req.status, "failed")
        self.assertFalse((self.fs.root / "created-in-batch.txt").exists())
        self.run_ok("mkdir", {"path": "dirs/sub"})
        self.run_ok("copy", {"source": "src/a.txt", "destination": "dirs/sub/copy.txt"})
        self.run_ok("rename", {"source": "dirs/sub/copy.txt", "destination": "dirs/sub/renamed.txt"})
        with self.assertRaises(Exception):
            self.gate.add("one", "project_action", ("move", {"source": "dirs/sub/renamed.txt", "destination": "src/a.txt"}))
        self.run_ok("copy", {"source": "src/a.txt", "destination": "dirs/sub/move-source.txt"})
        moved = self.run_ok("move", {"source": "dirs/sub/move-source.txt", "destination": "src/a.txt", "overwrite": True})
        self.assertTrue(moved["overwritten"])
        self.assertEqual(self.fs.read("src/a.txt")["text"], "one\nTWO\nthree\n")
        self.run_ok("copy", {"source": "src/a.txt", "destination": "dirs/sub/moved.txt"})
        trashed = self.run_ok("trash", {"path": "dirs/sub/moved.txt"})
        self.assertFalse((self.fs.root / "dirs/sub/moved.txt").exists())
        listed = self.run_ok("list_trash", {})
        self.assertEqual(listed["items"][0]["trash_id"], trashed["trash_id"])
        self.run_ok("recover", {"trash_id": trashed["trash_id"]})
        self.assertTrue((self.fs.root / "dirs/sub/moved.txt").is_file())
        card = self.run_ok("file_card", {"path": "dirs/sub/moved.txt"})
        self.assertTrue(card["card"]["locate_only"])

    def test_search_respects_gitignore_and_controlled_attachments(self):
        (self.fs.root / "keep.txt").write_text("needle keep", encoding="utf-8")
        (self.fs.root / "skip.log").write_text("needle skip", encoding="utf-8")
        (self.fs.root / ".gitignore").write_text("*.log\nbuild/\n", encoding="utf-8")
        (self.fs.root / "build").mkdir()
        (self.fs.root / "build" / "x.txt").write_text("needle build", encoding="utf-8")
        found = self.run_ok("search", {"query": "needle"})
        self.assertEqual([x["path"] for x in found["hits"]], ["keep.txt"])
        all_hits = self.run_ok("search", {"query": "needle", "include_ignored": True})
        self.assertEqual(len(all_hits["hits"]), 3)
        extbase = ROOT.parent / "work"
        extbase.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=extbase) as td:
            source = Path(td) / "source.bin"
            source.write_bytes(b"attachment-data")
            imported = self.run_ok("import_file", {"source_path": str(source), "destination": "attach/file.bin"})
            self.assertTrue(imported["verified"])
            self.assertEqual((self.fs.root / "attach/file.bin").read_bytes(), b"attachment-data")
            destination = Path(td) / "exported.bin"
            exported = self.run_ok("export_file", {"path": "attach/file.bin", "destination_path": str(destination)})
            self.assertTrue(exported["verified"])
            self.assertEqual(destination.read_bytes(), b"attachment-data")
            with self.assertRaises(Exception):
                self.gate.add("one", "project_action", ("export_file", {"path": "attach/file.bin", "destination_path": str(destination)}))

    def test_git_read_write_push_and_index_lock(self):
        def git(*args):
            return subprocess.run(["git", *args], cwd=self.fs.root, check=True, capture_output=True, text=True)
        git("init")
        git("config", "user.name", "Desk Test")
        git("config", "user.email", "desk@example.invalid")
        self.fs.save("a.txt", "base\n")
        self.fs.save("b.txt", "other\n")
        git("add", "a.txt", "b.txt")
        git("commit", "-m", "base")
        self.fs.save("a.txt", "changed\n", self.fs.read("a.txt")["sha256"])
        self.assertIn("a.txt", self.run_ok("status", {})["stdout"])
        self.run_ok("stage", {"paths": ["a.txt"]})
        staged = self.run_ok("staged", {})["stdout"]
        self.assertIn("+changed", staged)
        self.assertNotIn("b.txt", staged)
        # Changing the index during approval must invalidate the commit.
        req = self.gate.add("one", "project_action", ("commit", {"message": "blocked"}))
        self.fs.save("b.txt", "changed-b\n", self.fs.read("b.txt")["sha256"])
        git("add", "b.txt")
        self.gate.decide(req.id, True)
        self.assertEqual(req.status, "failed")
        git("reset", "HEAD", "b.txt")
        committed = self.run_ok("commit", {"message": "a change"})
        self.assertEqual(committed["exit_code"], 0, committed)
        self.assertIn("a change", self.run_ok("log", {})["stdout"])
        switched = self.run_ok("switch", {"branch": "feature/test", "create": True})
        self.assertEqual(switched["exit_code"], 0, switched)
        self.assertIn("feature/test", self.run_ok("branches", {})["stdout"])
        bare = self.base / "remote.git"
        subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
        subprocess.run(["git", "--git-dir", str(bare), "config", "http.receivepack", "true"], check=True)
        server, thread = start_git_http(self.base)
        try:
            git("remote", "add", "origin", f"http://127.0.0.1:{server.server_address[1]}/remote.git")
            pushed = self.run_ok("push", {"branch": "feature/test"})
            self.assertEqual(pushed["exit_code"], 0, pushed)
        finally:
            server.shutdown(); server.server_close(); thread.join(3)
        ref = subprocess.run(["git", "--git-dir", str(bare), "rev-parse", "refs/heads/feature/test"],
                             check=True, capture_output=True, text=True).stdout.strip()
        self.assertEqual(ref, git("rev-parse", "HEAD").stdout.strip())

    def test_sessions_are_isolated_and_revocable(self):
        from unittest.mock import patch
        import panel
        other = Workspace(self.base / "other", self.base / "other-history")
        with patch.object(panel, "backup_for", lambda p: self.base / ("backup-" + Path(p).name)):
            self.gate.configure("one", self.fs, "ask")
            s1 = self.gate.open_session("one", "项目 A")
            s2 = self.gate.open_session("one", "项目 B")
            self.gate.bind_session("one", s1["id"], str(self.fs.root))
            self.gate.bind_session("one", s2["id"], str(other.root))
        self.run_ok("patch", {"changes": [{"path": "only-a.txt", "sha256": "", "content": "A"}]}, session_id=s1["id"])
        self.run_ok("patch", {"changes": [{"path": "only-b.txt", "sha256": "", "content": "B"}]}, session_id=s2["id"])
        self.assertTrue((self.fs.root / "only-a.txt").is_file())
        self.assertFalse((self.fs.root / "only-b.txt").exists())
        self.assertTrue((other.root / "only-b.txt").is_file())
        self.assertFalse((other.root / "only-a.txt").exists())
        self.gate.set_session_policy("one", s1["id"], "pause")
        with self.assertRaises(Exception):
            self.gate.add("one", "listing", (".", False), session_id=s1["id"])
        self.gate.add("one", "listing", (".", False), session_id=s2["id"])
        self.gate.set_session_policy("one", s1["id"], "inherit")
        self.gate.add("one", "listing", (".", False), session_id=s1["id"])
        self.gate.close_session("one", s2["id"])
        with self.assertRaises(Exception):
            self.gate.add("one", "listing", (".", False), session_id=s2["id"])
        pending = self.gate.add("one", "read", ("only-a.txt", 1, 10), session_id=s1["id"])
        self.gate.cancel_request("one", pending.id)
        self.assertEqual(pending.status, "denied")
        self.assertTrue(pending.done.is_set())
        self.gate.detach("one")
        with self.assertRaises(Exception):
            self.gate.add("one", "listing", (".", False))

    def test_narrow_similar_grant_and_revoke(self):
        self.fs.save("a.txt", "hello")
        self.fs.save("b.txt", "world")
        req = self.gate.add("one", "read", ("a.txt", 1, 10))
        self.assertEqual(req.risk, "low")
        grant = self.gate.grant_similar("one", req.id)
        self.gate.decide(req.id, True)
        self.assertEqual(req.status, "completed")
        second = self.gate.add("one", "read", ("b.txt", 1, 10))
        self.assertTrue(second.auto)
        self.gate.decide(second.id, True, True)
        self.assertEqual(second.status, "completed")
        high = self.gate.add("one", "save", ("new.txt", "x", ""))
        self.assertFalse(high.auto)
        self.gate.decide(high.id, False)
        self.gate.revoke_grant("one", grant["id"])
        third = self.gate.add("one", "read", ("a.txt", 1, 10))
        self.assertFalse(third.auto)
        self.gate.decide(third.id, False)

    def test_background_task_idempotency_and_persistent_recovery(self):
        script = (
            "import pathlib,time,sys; p=pathlib.Path('count.txt'); "
            "p.write_text(str(int(p.read_text())+1) if p.exists() else '1'); "
            "print('running', flush=True); time.sleep(0.4); print('done', flush=True)"
        )
        def start(key):
            req = self.gate.add("one", "project_action", ("run", {
                "argv": [sys.executable, "-c", script], "timeout": 10, "idempotency_key": key}))
            self.gate.decide(req.id, True)
            self.assertTrue(req.done.wait(15))
            return req
        first = start("same-request")
        self.assertEqual(first.status, "completed", first.result)
        task_id = first.result["task_id"]
        self.assertIn("done", first.result["log_tail"])
        self.assertEqual((self.fs.root / "count.txt").read_text(), "1")
        self.assertEqual(self.gate.tasks.find_by_key("one", "", "same-request")["id"], task_id)
        second = start("same-request")
        self.assertEqual(second.status, "completed")
        self.assertEqual(second.result["task_id"], task_id)
        self.assertEqual((self.fs.root / "count.txt").read_text(), "1")
        # A fresh manager must expose the old receipt but never silently re-run it.
        before = json.loads((self.gate.tasks.index).read_text(encoding="utf-8"))
        before[task_id]["state"] = "running"
        before[task_id].pop("finished", None)
        (self.gate.tasks.index).write_text(json.dumps(before, ensure_ascii=False), encoding="utf-8")
        from task_runtime import TaskManager
        restarted = TaskManager(self.base / "state")
        try:
            recovered = restarted.status(task_id, owner="one")
            self.assertEqual(recovered["state"], "interrupted")
            same = restarted.find_by_key("one", "", "same-request")
            self.assertEqual(same["state"], "interrupted")
        finally:
            restarted.shutdown()

    def test_task_cancel_kills_child_tree_and_timeout(self):
        if os.name != "nt":
            self.skipTest("Windows process tree test")
        child_code = "import pathlib,time,sys; pathlib.Path(sys.argv[1]).write_text(str(__import__('os').getpid())); time.sleep(60)"
        parent_code = (
            "import subprocess,sys,pathlib,time,os; "
            "c=subprocess.Popen([sys.executable,'-c',sys.argv[2],sys.argv[1]]); "
            "time.sleep(60)"
        )
        pid_file = self.fs.root / "child.pid"
        req = self.gate.add("one", "project_action", ("run", {
            "argv": [sys.executable, "-c", parent_code, str(pid_file), child_code], "timeout": 1}))
        self.gate.decide(req.id, True)
        self.assertTrue(req.done.wait(10))
        self.assertEqual(req.status, "failed")
        self.assertIn("超时", req.result["error"])
        self.assertTrue(pid_file.is_file(), req.result)
        pid = int(pid_file.read_text())
        time.sleep(0.4)
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        process = k32.OpenProcess(0x1000, False, pid)
        if process:
            wait = k32.WaitForSingleObject(process, 1500)
            k32.CloseHandle(process)
            self.assertEqual(wait, 0, "child process survived timeout job close")
        else:
            self.assertIsNone(process)
        pid_file2 = self.fs.root / "child-cancel.pid"
        cancel_req = self.gate.add("one", "project_action", ("run", {
            "argv": [sys.executable, "-c", parent_code, str(pid_file2), child_code], "timeout": 30}))
        self.gate.decide(cancel_req.id, True)
        deadline = time.time() + 8
        while time.time() < deadline and not pid_file2.is_file():
            time.sleep(.05)
        self.assertTrue(pid_file2.is_file(), cancel_req.stage)
        task_id = cancel_req.task_id
        self.gate.finish(cancel_req, "denied")
        self.assertEqual(cancel_req.status, "denied")
        self.assertEqual(self.gate.tasks.status(task_id, owner="one")["state"], "cancelled")
        pid2 = int(pid_file2.read_text())
        time.sleep(.25)
        handle2 = k32.OpenProcess(0x1000, False, pid2)
        if handle2:
            wait2 = k32.WaitForSingleObject(handle2, 1500)
            k32.CloseHandle(handle2)
            self.assertEqual(wait2, 0, "child process survived explicit cancellation")

    def test_task_pause_resume_and_cancel_receipt(self):
        if os.name != "nt":
            self.skipTest("Windows process suspension test")
        tick = self.fs.root / "ticks.txt"
        code = (
            "import pathlib,time,sys; p=pathlib.Path('ticks.txt'); "
            "f=p.open('a'); "
            "[ (f.write(str(i)+'\\n'),f.flush(),time.sleep(.08)) for i in range(80) ]"
        )
        req = self.gate.add("one", "project_action", ("run", {
            "argv": [sys.executable, "-c", code], "timeout": 20, "idempotency_key": "pause-test"}))
        self.gate.decide(req.id, True)
        deadline = time.time() + 8
        while time.time() < deadline and (not tick.exists() or len(tick.read_text().splitlines()) < 2):
            time.sleep(.05)
        task_id = req.task_id
        self.assertTrue(task_id)
        paused = self.gate.tasks.pause_process(task_id, owner="one")
        self.assertTrue(paused["paused"])
        time.sleep(.2)
        frozen = tick.read_text()
        time.sleep(.55)
        self.assertEqual(tick.read_text(), frozen, "child still wrote after pause")
        resumed = self.gate.tasks.resume_process(task_id, owner="one")
        self.assertFalse(resumed["paused"])
        time.sleep(.45)
        self.assertGreater(len(tick.read_text().splitlines()), len(frozen.splitlines()))
        status = self.gate.tasks.cancel(task_id, owner="one")
        self.assertEqual(status["state"], "cancelled")
        self.assertTrue(req.done.wait(5))
        self.assertEqual(req.status, "failed")
        self.assertIn("取消", req.result["error"])

    def test_task_queue_limits_pause_priority_and_instructions(self):
        roots = []
        for index in range(4):
            root = self.base / ("queue-project-" + str(index))
            root.mkdir(exist_ok=True)
            roots.append(root)
        code = "import time,sys; print('started', flush=True); time.sleep(float(sys.argv[1])); print('finished', flush=True)"
        def enqueue(root, seconds, key, priority=0):
            return self.gate.tasks.enqueue("one", "", "run", root, {
                "argv": [sys.executable, "-c", code, str(seconds)], "timeout": 15,
                "priority": priority, "idempotency_key": key, "cwd": str(root)})
        tasks = [enqueue(roots[i], .55, "parallel-" + str(i)) for i in range(4)]
        time.sleep(.15)
        active = [self.gate.tasks.status(t["id"])["state"] for t in tasks]
        self.assertLessEqual(active.count("running"), 3)
        self.assertGreaterEqual(active.count("queued"), 1, active)
        deadline = time.time() + 8
        while time.time() < deadline and any(self.gate.tasks.status(t["id"])["state"] not in ("completed", "failed", "cancelled") for t in tasks):
            time.sleep(.08)
        self.assertTrue(all(self.gate.tasks.status(t["id"])["state"] == "completed" for t in tasks))
        # Same project serializes while different projects can run concurrently.
        first = enqueue(roots[0], .45, "same-root-1")
        second = enqueue(roots[0], .2, "same-root-2")
        deadline = time.time() + 8
        while time.time() < deadline:
            a, b = self.gate.tasks.status(first["id"]), self.gate.tasks.status(second["id"])
            if b["state"] == "completed":
                break
            time.sleep(.08)
        a, b = self.gate.tasks.status(first["id"]), self.gate.tasks.status(second["id"])
        self.assertGreaterEqual(b["started"], a["finished"] - .05)
        # Paused queue holds new work; priority decides which queued task starts first.
        self.gate.tasks.set_queue_paused(True)
        low = enqueue(roots[1], .15, "priority-low", 0)
        time.sleep(.05)
        high = enqueue(roots[2], .15, "priority-high", 50)
        time.sleep(.25)
        self.assertEqual(self.gate.tasks.status(low["id"])["state"], "queued")
        self.assertEqual(self.gate.tasks.status(high["id"])["state"], "queued")
        self.gate.tasks.set_queue_paused(False)
        deadline = time.time() + 6
        while time.time() < deadline:
            l, h = self.gate.tasks.status(low["id"]), self.gate.tasks.status(high["id"])
            if l["state"] == "completed" and h["state"] == "completed":
                break
            time.sleep(.05)
        l, h = self.gate.tasks.status(low["id"]), self.gate.tasks.status(high["id"])
        self.assertLess(h["started"], l["started"])
        noted = self.gate.tasks.add_instruction(first["id"], "保留生成文件并报告校验值", owner="one")
        self.assertIn("报告校验值", noted["instructions"][-1]["text"])

    def test_workspace_task_presets(self):
        (self.fs.root / "desk.tasks.json").write_text(json.dumps({
            "tasks": {"hello": {"argv": [sys.executable, "-c", "print('preset-ok', flush=True)"],
                                "timeout": 15}}
        }), encoding="utf-8")
        listed = self.run_ok("task_presets", {})
        self.assertIn("hello", listed["presets"])
        self.assertEqual(listed["presets"]["hello"]["source"], "desk.tasks.json")
        req = self.gate.add("one", "project_action", ("run", {"preset": "hello", "idempotency_key": "preset-1"}))
        self.assertIn("工作区预设：hello", req.preview())
        self.gate.decide(req.id, True)
        self.assertTrue(req.done.wait(15), req.stage)
        self.assertEqual(req.status, "completed", req.result)
        self.assertIn("preset-ok", req.result["log_tail"])
        with self.assertRaises(Exception):
            self.gate.add("one", "project_action", ("run", {"preset": "missing"}))

    def test_interactive_choice_card(self):
        req = self.gate.add("one", "project_action", ("choice", {
            "question": "选择交付方案", "options": ["只导出预览", "导出完整视频"]}))
        self.assertEqual(req.status, "pending")
        self.assertEqual(req.choices, ["只导出预览", "导出完整视频"])
        self.assertFalse(self.gate.decide(req.id, True))
        self.assertEqual(req.status, "pending")
        chosen = self.gate.choose("one", req.id, 1)
        self.assertEqual(chosen["chosen"], "导出完整视频")
        self.assertEqual(req.status, "completed")
        self.assertEqual(req.result["chosen_index"], 1)
        with self.assertRaises(Exception):
            self.gate.choose("one", req.id, 0)


if __name__ == "__main__":
    unittest.main()
