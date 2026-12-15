"""Approval regressions, using only temporary local workspaces and repositories."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "vendor")]

from files import Problem, Workspace, digest
import project_ops
import review_jobs


class ApprovalCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.fs = Workspace(base / "project", base / "history")
        self.root = self.fs.root

    def prepare(self, action, **payload):
        return project_ops.prepare(self.fs, action, payload)


class TaskApproval(ApprovalCase):
    def preset(self, **overrides):
        config = {"argv": [sys.executable, "-V"], "timeout": 15, "cwd": "."}
        config.update(overrides)
        (self.root / "desk.tasks.json").write_text(json.dumps({"hello": config}), encoding="utf-8")

    def dispatch(self, args, *, allowed=None, duplicate=False):
        req = SimpleNamespace(workspace=self.fs, owner="one", session="chat", args=args)
        gate = Mock(mutex=threading.RLock(), version=0)
        gate.allowed.return_value = True
        gate.allowed.side_effect = allowed
        gate.tasks.enqueue.return_value = {"id": "local-fixture", "duplicate": duplicate}
        gate.tasks.status.return_value = {"id": "local-fixture", "state": "completed"}
        review_jobs.run(gate, req)
        return gate

    def assert_stale(self, args):
        gate = self.dispatch(args)
        gate.tasks.enqueue.assert_not_called()
        self.assertEqual(gate.finish.call_args.args[1], "failed")
        self.assertIn("重新提交", gate.finish.call_args.args[2]["error"])

    def test_changed_preset_never_enqueues(self):
        (self.root / "sub").mkdir()
        self.preset()
        args = self.prepare("run", preset="hello")
        for change in ({"cwd": "sub"}, {"timeout": 20}, {"argv": [sys.executable, "--version"]}):
            with self.subTest(change=change):
                self.preset(**change)
                self.assert_stale(args)

    def test_npm_lifecycle_change_invalidates_identical_argv(self):
        package = self.root / "package.json"
        package.write_text('{"scripts":{"test":"echo one","pretest":"echo two"}}', encoding="utf-8")
        args = self.prepare("run", preset="test")
        self.assertIn("echo two", args[3])
        package.write_text('{"scripts":{"test":"echo one","pretest":"echo new"}}', encoding="utf-8")
        self.assert_stale(args)

    def test_checked_options_and_queue_revalidation(self):
        folder = self.root / "sub"
        folder.mkdir()
        self.preset(cwd="sub")
        args = self.prepare("run", preset="hello", priority=2, idempotency_key="once")
        self.assertIn(str(folder), args[3])
        gate = self.dispatch(args)
        self.assertEqual(gate.finish.call_args.args[1], "completed")
        owner, session, kind, root, options = gate.tasks.enqueue.call_args.args
        self.assertEqual((owner, session, kind, root), ("one", "chat", "run", str(self.root)))
        self.assertEqual(options["workspace"], str(self.root))
        self.assertEqual(options["cwd"], str(folder))
        self.assertEqual(options["argv"], [sys.executable, "-V"])
        self.assertEqual((options["timeout"], options["priority"], options["idempotency_key"]), (15, 2, "once"))
        options["before_launch"]()
        self.preset(timeout=10)
        with self.assertRaises(Problem):
            options["before_launch"]()
        self.preset(cwd="sub")
        folder.rename(self.root / "previous")
        folder.mkdir()
        with self.assertRaises(Problem):
            options["before_launch"]()

    def test_scope_and_final_authorization_are_checked(self):
        args = self.prepare("run", argv=[sys.executable, "-V"])
        self.fs = Workspace(self.root.parent / "other", self.root.parent / "second-history")
        self.assert_stale(args)
        args = self.prepare("run", argv=[sys.executable, "-V"])
        gate = self.dispatch(args, allowed=[True, False])
        gate.tasks.enqueue.assert_not_called()
        self.assertEqual(gate.finish.call_args.args[1], "denied")

    def test_duplicate_receipt_survives_status_poll(self):
        args = self.prepare("run", argv=[sys.executable, "-V"], idempotency_key="retry")
        gate = self.dispatch(args, duplicate=True)
        self.assertTrue(gate.finish.call_args.args[2]["duplicate"])
        gate.tasks.status.assert_called_once_with(
            "local-fixture", owner="one", session="chat", workspace=str(self.root), tail=4096)

    def test_godot_retains_workspace_and_checks_launcher(self):
        game = self.root / "game"
        game.mkdir()
        (game / "project.godot").write_text("config_version=5\n", encoding="utf-8")
        with patch.object(review_jobs.godot_ops, "_trusted_godot", return_value=self.root / "test.exe"):
            args = self.prepare("godot_launch", project_dir="game")
            gate = self.dispatch(args)
            options = gate.tasks.enqueue.call_args.args[-1]
            self.assertEqual(options["workspace"], str(self.root))
            self.assertEqual(options["cwd"], str(game))
        with patch.object(review_jobs.godot_ops, "_trusted_godot", return_value=self.root / "new.exe"):
            self.assert_stale(args)


class FileApproval(ApprovalCase):
    def test_review_does_not_overwrite_later_edits(self):
        source = self.root / "src.txt"
        dest = self.root / "dst.txt"
        for action in ("copy", "move"):
            for edited in (source, dest):
                with self.subTest(action=action, edited=edited.name):
                    source.write_bytes(b"proposed")
                    dest.write_bytes(b"original")
                    args = self.prepare(action, source=source.name, destination=dest.name, overwrite=True)
                    edited.write_bytes(b"my edits")
                    expected = [source.read_bytes(), dest.read_bytes()]
                    with self.assertRaises(Problem):
                        project_ops.execute(self.fs, args)
                    self.assertEqual([source.read_bytes(), dest.read_bytes()], expected)


@unittest.skipUnless(shutil.which("git"), "Git is required for local repository fixtures")
class GitApproval(ApprovalCase):
    def git(self, *cmd):
        return subprocess.run(["git", *cmd], cwd=self.root, capture_output=True, check=True).stdout

    def setUp(self):
        super().setUp()
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Desk Test")
        self.git("config", "user.email", "desk@example.invalid")
        self.git("config", "core.autocrlf", "false")
        self.file = self.root / "tracked.txt"
        self.file.write_bytes(b"base\n")
        self.git("add", self.file.name)
        self.git("commit", "-m", "base")

    def test_stage_compares_selected_bytes_not_just_dirty_flags(self):
        new = self.root / "new.txt"
        for path in (self.file, new):
            with self.subTest(path=path.name):
                path.write_bytes(b"first\n")
                mtime = path.stat().st_mtime_ns
                args = self.prepare("stage", paths=[path.name])
                self.assertIn(digest(b"first\n"), args[3])
                path.write_bytes(b"later\n")
                os.utime(path, ns=(mtime, mtime))
                with self.assertRaises(Problem):
                    project_ops.execute(self.fs, args)
                self.assertEqual(path.read_bytes(), b"later\n")
                self.assertEqual(self.git("diff", "--cached", "--name-only"), b"")
        args = self.prepare("stage", paths=[self.file.name])
        self.assertEqual(project_ops.execute(self.fs, args)["exit_code"], 0)
        self.assertEqual(self.git("show", ":tracked.txt"), b"later\n")
        self.assertEqual(self.git("diff", "--cached", "--name-only").strip(), b"tracked.txt")
        self.assertEqual(new.read_bytes(), b"later\n")

    def test_changed_staging_area_blocks_commit(self):
        head = self.git("rev-parse", "HEAD")
        self.file.write_bytes(b"first\n")
        self.git("add", self.file.name)
        args = self.prepare("commit", message="reviewed")
        self.file.write_bytes(b"later\n")
        self.git("add", self.file.name)
        with self.assertRaises(Problem):
            project_ops.execute(self.fs, args)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.git("show", ":tracked.txt"), b"later\n")

    def test_changed_noncurrent_branch_invalidates_switch_and_push(self):
        self.git("branch", "topic")
        self.git("commit", "--allow-empty", "-m", "next")
        self.git("remote", "add", "origin", str(self.root.parent / "local-only"))
        requests = [self.prepare(action, branch="topic") for action in ("switch", "push")]
        self.git("branch", "-f", "topic", "HEAD")
        for args in requests:
            with self.subTest(action=args[1]), self.assertRaises(Problem):
                project_ops.execute(self.fs, args)
        self.assertEqual(self.git("branch", "--show-current").strip(), b"main")

    def test_push_uses_effective_destination_not_fetch_url(self):
        self.git("remote", "add", "origin", str(self.root.parent / "fetch"))
        self.git("remote", "set-url", "--push", "origin", str(self.root.parent / "publish-here"))
        args = self.prepare("push", branch="main")
        self.assertIn("publish-here", args[3])
        self.git("remote", "set-url", "--push", "origin", str(self.root.parent / "changed"))
        with self.assertRaises(Problem):
            project_ops.execute(self.fs, args)

    def test_failed_git_read_is_not_an_approval(self):
        with patch.object(project_ops, "git_run", return_value={"timed_out": True, "exit_code": None}):
            with self.assertRaises(Problem):
                self.prepare("stage", paths=[self.file.name])


if __name__ == "__main__":
    unittest.main()
