"""Task receipts are evidence from a bounded execution window, not a live file search."""
import concurrent.futures
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "vendor")]

import task_runtime as runtime
from files import Problem


class TaskReceipts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "project"
        self.root.mkdir()
        self.manager = self.new_manager()

    def new_manager(self):
        manager = runtime.TaskManager(self.base / "state")
        self.addCleanup(manager.shutdown)
        return manager

    def run_script(self, script, **options):
        return self.manager.enqueue("owner", "", "run", self.root, {
            "argv": [sys.executable, "-c", "from pathlib import Path; " + script],
            **options})["id"]

    def wait_for(self, tid, predicate=None):
        deadline = time.monotonic() + 10
        if predicate is None:
            predicate = lambda r: r["state"] not in runtime.ACTIVE_STATES
        while time.monotonic() < deadline:
            result = self.manager.status(tid)
            if predicate(result):
                return result
            time.sleep(0.02)
        self.fail("Task did not reach expected state: " + str(result))

    def test_polls_retries_and_reload_share_one_frozen_receipt(self):
        (self.root / "edited.txt").write_text("old")
        (self.root / "gone.txt").write_text("old")
        untouched = self.root / "untouched.txt"
        untouched.write_text("not the task")
        future = time.time() + 3600
        os.utime(untouched, (future, future))
        self.manager.set_queue_paused(True)
        with patch.object(runtime, "_snapshot", wraps=runtime._snapshot) as scan:
            task = self.run_script(
                "Path('edited.txt').write_text('different'); Path('gone.txt').unlink(); "
                "Path('out').mkdir(); Path('out/new.txt').write_text('created'); "
                "Path('node_modules').mkdir(); Path('node_modules/ignored').touch(); "
                "Path('.git').mkdir(); Path('.git/ignored').touch(); Path('token.json').touch()",
                idempotency_key="once")
            (self.root / "when-queued.txt").touch()
            self.assertEqual(self.manager.status(task)["file_changes"]["status"], "pending")
            self.assertEqual(scan.call_count, 0)
            self.manager.set_queue_paused(False)
            result = self.wait_for(task)
            self.assertEqual(result["state"], "completed", result)
            expected = ["edited.txt", "gone.txt", "out/new.txt"]
            self.assertEqual(result["changed_files"], expected)
            report = result["file_changes"]
            self.assertEqual(report["status"], "complete")
            self.assertEqual(report["created"], ["out/new.txt"])
            self.assertEqual(report["modified"], ["edited.txt"])
            self.assertEqual(report["deleted"], ["gone.txt"])
            self.assertFalse(report["truncated"])
            # Neither later edits nor changing the returned copy mutates the receipt.
            (self.root / "manual-later.txt").touch()
            (self.root / "gone.txt").touch()
            (self.root / "out/new.txt").unlink()
            report["created"].clear()
            for _ in range(5):
                self.assertEqual(self.manager.status(task)["changed_files"], expected)
            self.assertEqual(self.manager.list()[0]["changed_files"], expected)
            self.assertEqual(self.run_script("raise SystemExit(7)", idempotency_key="once"), task)
            self.manager.shutdown()
            self.assertNotIn("untouched.txt", self.manager.index.read_text(encoding="utf-8"))
            self.manager = self.new_manager()
            self.assertEqual(self.manager.status(task)["changed_files"], expected)
            self.assertEqual(scan.call_count, 2)

    def test_nonzero_exit_timeout_and_cancel_preserve_observed_changes(self):
        failed = self.wait_for(self.run_script("Path('failed.txt').touch(); raise SystemExit(7)"))
        self.assertEqual((failed["state"], failed["exit_code"]), ("failed", 7))
        self.assertEqual(failed["changed_files"], ["failed.txt"])
        timeout = self.wait_for(self.run_script(
            "import time; Path('timed.txt').touch(); time.sleep(30)", timeout=2))
        self.assertEqual(timeout["reason"], "timed_out")
        self.assertEqual(timeout["changed_files"], ["timed.txt"])
        with patch.object(runtime, "_snapshot", wraps=runtime._snapshot) as scan:
            tid = self.run_script("import time; Path('cancelled.txt').touch(); time.sleep(30)")
            running = self.wait_for(tid, lambda r: (self.root / "cancelled.txt").exists())
            self.assertEqual(running["file_changes"]["status"], "pending")
            self.assertEqual(scan.call_count, 1)
            cancelled = self.manager.cancel(tid, reason="session_paused")
            self.assertEqual(cancelled["state"], "cancelled")
            self.assertEqual(cancelled["reason"], "session_paused")
            (self.root / "later.txt").touch()
            self.assertEqual(self.manager.status(tid)["changed_files"], ["cancelled.txt"])
            self.assertEqual(scan.call_count, 2)

    def test_legacy_and_interrupted_have_no_invented_changes(self):
        self.manager.shutdown()
        rows = {}
        for state in ("completed", "queued", "starting", "running"):
            rows[state] = {"id": state, "state": state, "root": str(self.root), "owner": "owner",
                           "session": "", "created": 1, "paused": state == "running"}
        self.manager.index.write_text(json.dumps(rows), encoding="utf-8")
        (self.root / "manual.txt").touch()
        with patch.object(runtime, "_snapshot", side_effect=AssertionError("unwanted snapshot")):
            self.manager = self.new_manager()
            for state in rows:
                data = self.manager.status(state, owner="owner", session="", workspace=self.root)
                self.assertEqual(data["state"], "completed" if state == "completed" else "interrupted")
                self.assertEqual(data["file_changes"]["status"], "unavailable")
                self.assertEqual(data["changed_files"], [])
                self.assertFalse(data["paused"])
            self.assertFalse(self.manager.active_ids())

    def test_after_scan_cutoff_does_not_invent_deletions(self):
        for name in ("one", "two", "three"):
            (self.root / name).touch()
        meta = {"root": str(self.root)}
        before = runtime._snapshot(meta, self.manager.dir)
        with patch.object(runtime, "MAX_SNAPSHOT_ENTRIES", 1):
            after = runtime._snapshot(meta, self.manager.dir)
        self.assertEqual(len(after.files), 1)
        for left, right in ((before, after), (after, before)):
            report = runtime._compare(left, right)
            self.assertEqual(report["status"], "partial")
            self.assertTrue(report["truncated"])
            self.assertFalse(report["created"] or report["modified"] or report["deleted"])
        with patch.object(runtime, "MAX_CHANGED_FILES", 2):
            result = self.wait_for(self.run_script("[Path(n).touch() for n in ('c','a','b')]"))
            self.assertEqual(result["changed_files"], ["a", "b"])
            self.assertTrue(result["file_changes"]["truncated"])
            self.assertEqual(result["file_changes"]["status"], "partial")

    def test_replaced_root_or_inaccessible_folder_is_not_a_deletion(self):
        nested = self.root / "nested"
        nested.mkdir()
        (nested / "old.txt").touch()
        meta = {"root": str(self.root)}
        before = runtime._snapshot(meta, self.manager.dir)
        scan = os.scandir

        def restricted(path):
            if Path(path) == nested:
                raise PermissionError
            return scan(path)

        with patch.object(os, "scandir", side_effect=restricted):
            after = runtime._snapshot(meta, self.manager.dir)
        receipt = runtime._compare(before, after)
        self.assertEqual(receipt["status"], "partial")
        self.assertEqual(receipt["deleted"], [])
        self.root.rename(self.base / "original")
        self.root.mkdir()
        (self.root / "unrelated.txt").touch()
        with patch.object(os, "scandir", side_effect=AssertionError("replaced project was scanned")):
            self.assertIsNone(runtime._snapshot(meta, self.manager.dir, expected=before.identity))
        replaced = runtime._snapshot(meta, self.manager.dir)
        self.assertEqual(runtime._compare(before, replaced)["status"], "unavailable")

    def test_reparse_point_and_hardlink_are_excluded_from_receipts(self):
        nested = self.root / "junction"
        nested.mkdir()
        (nested / "outside.txt").touch()
        private = self.base / "private"
        private.touch()
        (self.root / "alias").hardlink_to(private)
        original = Path.lstat

        def stat_with_reparse_bit(path):
            value = original(path)
            if path == nested:
                return SimpleNamespace(st_mode=value.st_mode, st_file_attributes=0x400)
            return value

        with patch.object(Path, "lstat", stat_with_reparse_bit):
            snapshot = runtime._snapshot({"root": str(self.root)}, self.manager.dir)
        self.assertEqual(snapshot.files, {})
        self.assertEqual(snapshot.gaps, {"junction", "alias"})

    def test_links_are_not_followed_even_when_swapped_before_descent(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "private.txt").touch()
        try:
            (self.root / "link").symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("Directory symlinks require permission on this system")
        nested = self.root / "nested"
        nested.mkdir()
        original = runtime._directory_id
        scan = os.scandir

        def swap(path):
            if path == nested and not nested.is_symlink():
                nested.rmdir()
                nested.symlink_to(outside, target_is_directory=True)
            return original(path)

        def guarded(path):
            self.assertTrue(Path(path).resolve().is_relative_to(self.root))
            return scan(path)

        with patch.object(runtime, "_directory_id", side_effect=swap), patch.object(os, "scandir", guarded):
            snapshot = runtime._snapshot({"root": str(self.root)}, self.manager.dir)
            self.assertEqual(snapshot.files, {})
            self.assertEqual(snapshot.gaps, {"nested", "link"})
            self.assertIsNone(runtime._snapshot({"root": str(nested)}, self.manager.dir))

    def test_cancel_during_baseline_prevents_launch_and_releases_callback(self):
        started, release = threading.Event(), threading.Event()
        snapshot = runtime._snapshot

        def blocked(meta, state):
            started.set()
            release.wait(5)
            return snapshot(meta, state)

        with patch.object(runtime, "_snapshot", side_effect=blocked):
            try:
                task = self.run_script("Path('unwanted').touch()", before_launch=lambda: None)
                self.assertTrue(started.wait(5))
                self.assertEqual(self.manager.status(task)["state"], "starting")
                cancelled = self.manager.cancel(task)
                self.assertEqual(cancelled["state"], "cancelled")
                self.assertEqual(cancelled["file_changes"]["status"], "not_started")
                self.assertNotIn(task, self.manager._launch_checks)
            finally:
                release.set()
        self.assertEqual(self.wait_for(self.run_script("pass"))["state"], "completed")
        self.assertFalse((self.root / "unwanted").exists())

    def test_stale_approval_is_rejected_after_dequeue_before_process_start(self):
        checks = []

        def stale():
            checks.append(True)
            raise Problem("stale")

        self.manager.set_queue_paused(True)
        tid = self.run_script("Path('unwanted').touch()", before_launch=stale)
        self.assertEqual(checks, [])
        self.assertNotIn("before_launch", self.manager.index.read_text(encoding="utf-8"))
        self.manager.set_queue_paused(False)
        failed = self.wait_for(tid)
        self.assertEqual(checks, [True])
        self.assertEqual((failed["state"], failed["reason"]), ("failed", "approval_stale"))
        self.assertEqual(failed["file_changes"]["status"], "not_started")
        self.assertFalse((self.root / "unwanted").exists())

    def test_launch_failure_does_not_break_scheduler_or_attribute_later_edits(self):
        with patch.object(runtime.subprocess, "Popen", side_effect=FileNotFoundError):
            failed = self.wait_for(self.run_script("pass"))
        self.assertEqual(failed["reason"], "launch_failed")
        self.assertEqual(failed["file_changes"]["status"], "not_started")
        with patch.object(self.manager, "_append_event", side_effect=PermissionError):
            receipt = self.wait_for(self.run_script("pass"))
        self.assertEqual(receipt["state"], "completed")
        self.assertTrue(receipt["log_incomplete"])
        (self.root / "manual-later.txt").touch()
        self.assertEqual(self.manager.status(receipt["id"])["changed_files"], [])

    def test_nested_workspaces_cannot_contaminate_each_others_receipts(self):
        sub = self.root / "sub"
        sub.mkdir()
        parent = self.run_script("import time; Path('a').touch(); time.sleep(0.35)")
        self.wait_for(parent, lambda r: r["state"] == "running")
        nested = self.manager.enqueue("owner", "two", "run", sub, {
            "argv": [sys.executable, "-c", "from pathlib import Path; Path('b').touch()"]})
        first = self.wait_for(parent)
        second = self.wait_for(nested["id"])
        self.assertGreaterEqual(second["started"], first["finished"])
        self.assertEqual(first["changed_files"], ["a"])
        self.assertEqual(second["changed_files"], ["b"])

    def test_session_and_workspace_scope_including_concurrent_idempotent_enqueue(self):
        self.manager.set_queue_paused(True)
        sub = self.root / "game"
        sub.mkdir()
        other = self.base / "second"
        other.mkdir()

        def submit(owner="me", session="s", root=sub, workspace=self.root):
            return self.manager.enqueue(owner, session, "godot", root, {
                "argv": [sys.executable, "-V"], "idempotency_key": "same", "workspace": workspace})

        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            tasks = list(pool.map(lambda _: submit(), range(10)))
        self.assertEqual(sum(not t.get("duplicate") for t in tasks), 1)
        tid = tasks[0]["id"]
        self.assertEqual({t["id"] for t in tasks}, {tid})
        self.assertEqual(submit(workspace=sub / "..")["id"], tid)
        second = submit(root=other, workspace=other)["id"]
        legacy = submit(session="")["id"]
        foreign = submit(owner="other")["id"]
        self.assertEqual(len({tid, second, legacy, foreign}), 4)
        scope = dict(owner="me", session="s", workspace=self.root)
        self.manager.assert_scope(tid, **scope)
        self.assertEqual(self.manager.active_ids(**scope), [tid])
        self.assertEqual(self.manager.list(**scope)[0]["id"], tid)
        self.assertEqual(self.manager.find_by_key("me", "s", "same", workspace=other)["id"], second)
        self.assertEqual(self.manager.active_ids("me", session=""), [legacy])
        for wrong in (dict(scope, owner="other"), dict(scope, session=""), dict(scope, workspace=other)):
            for action, args in (
                    ("assert_scope", ()), ("status", ()), ("cancel", ()), ("pause_process", ()),
                    ("resume_process", ()), ("set_priority", (1,)), ("add_instruction", ("note",))):
                with self.subTest(action=action, scope=wrong), self.assertRaisesRegex(Problem, "任务不存在"):
                    getattr(self.manager, action)(tid, *args, **wrong)
        self.assertEqual(self.manager.status(tid, **scope)["state"], "queued")

    def test_active_ids_do_not_drop_older_jobs_at_history_limit(self):
        self.manager.set_queue_paused(True)
        first = self.run_script("pass")
        for _ in range(100):
            self.run_script("pass")
        self.assertEqual(len(self.manager.list("owner", 100)), 100)
        ids = self.manager.active_ids("owner", session="")
        self.assertEqual(len(ids), 101)
        self.assertIn(first, ids)


if __name__ == "__main__":
    unittest.main()
