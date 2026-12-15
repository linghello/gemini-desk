"""Run through the approval and MCP entry points with synthetic Windows volumes."""
import ctypes
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "vendor")]

import computer
from computer import Computer
from files import Problem, Workspace
from gemini_bridge.owner_auth import OwnerAuth
from host import Gate, make_app
from panel import Panel
from starlette.testclient import TestClient


def guid(number):
    return "\\\\?\\volume{" + f"{number:08x}-0000-0000-0000-000000000000" + "}\\"

class DiskSpace(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.volumes = {}
        for number, drive in enumerate(("C:", "D:", "E:"), 1):
            root = self.base / ("drive-" + drive[0])
            root.mkdir()
            st = root.stat()
            self.volumes[drive] = (root, (st.st_dev, st.st_ino, guid(number)))
        (self.volumes["C:"][0] / "sample").mkdir()
        (self.volumes["D:"][0] / "second").mkdir()
        self.volume = self.start_patch(computer, "volume_info", side_effect=self.get_volume)
        self.hidden = self.start_patch(computer, "_hidden_drives_mask", return_value=0)
        self.read_space = self.start_patch(computer, "_volume_disk_usage", return_value=(2**42, 2**39))
        self.fs = self.computer("C:/sample")
        self.gate = Gate(self.fs, self.base / "state")
        self.addCleanup(self.gate.tasks.shutdown)

    def start_patch(self, obj, name, **kwargs):
        mock = patch.object(obj, name, **kwargs)
        self.addCleanup(mock.stop)
        return mock.start()

    def get_volume(self, letter):
        if letter not in self.volumes:
            raise Problem("未找到固定盘")
        return self.volumes[letter]

    def computer(self, project=None):
        drives = {letter: identity for letter, (_, identity) in self.volumes.items()}
        return Computer(drives, self.base / "history", project)

    def request(self, drives, *, owner="one", session="", gate=None):
        return (gate or self.gate).add(owner, "disk_space", (drives,), session_id=session)

    def approve(self, req, similar=False):
        panel = Panel(SimpleNamespace(gate=self.gate, ready=False), self.base / "recent.json")
        details = panel.call("details", {"key": req.owner, "id": req.id})
        self.assertTrue(details["ok"], details)
        self.assertFalse(details["data"]["eligible"], "not part of the default project automation")
        self.assertIn(req.args[0], details["data"]["text"])
        if similar:
            self.assertTrue(details["data"]["can_similar"])
        value = panel.call("decision", {"key": req.owner, "id": req.id,
                                        "allow": True, "allow_similar": similar})
        self.assertTrue(value["ok"], value)
        self.assertEqual(req.status, "completed", req.result)
        return req.result

    def test_manual_first_even_in_project_auto_mode_and_minimal_receipt(self):
        self.gate.configure("one", self.fs, "project")
        req = self.request(["D:", "c:/"])
        self.assertFalse(req.auto)
        self.read_space.assert_not_called()
        result = self.approve(req)
        self.assertEqual(result, {"drives": [
            {"drive": letter, "total_bytes": 2**42, "used_bytes": 2**42 - 2**39, "free_bytes": 2**39}
            for letter in ("C:", "D:")]})
        self.assertEqual([call.args[0] for call in self.read_space.call_args_list], [guid(1), guid(2)])
        self.assertFalse(self.request(["C:", "D:"]).auto)  # one-time consent only

    def test_exact_drive_set_grant_is_not_a_shell_or_other_session_grant(self):
        old = self.request(["C:", "D:"])
        self.approve(old, similar=True)
        same = self.request(["d:\\", "c:/"])
        self.assertTrue(same.auto)
        self.gate.decide(same.id, True, automatic=True)
        self.assertEqual(same.result, old.result)
        self.assertFalse(self.request(["C:"]).auto)
        self.assertFalse(self.request(["C:", "D:", "E:"]).auto)
        self.assertFalse(self.request(["C:", "D:"], owner="other").auto)
        sid = self.gate.open_session("one")["id"]
        self.assertFalse(self.request(["C:", "D:"], session=sid).auto)
        shell = self.gate.add("one", "shell", ("C:/", "ps:Get-PSDrive -PSProvider FileSystem"))
        self.assertEqual(shell.op, "powershell")
        self.assertFalse(shell.auto)
        self.assertIsNone(shell.grant_info)

    def test_scope_and_revocation_are_rechecked_before_query(self):
        self.approve(self.request(["C:"]), similar=True)
        grant = self.gate.sessions.grants_for("one")[0]
        self.assertIn("仅 C:", grant["label"])
        req = self.request(["C:"])
        self.gate.revoke_grant("one", grant["id"])
        self.read_space.reset_mock()
        self.assertFalse(self.gate.decide(req.id, True, automatic=True))
        self.assertEqual(req.status, "pending")
        self.read_space.assert_not_called()
        self.gate.detach("one")
        self.assertEqual(req.status, "denied")
        with self.assertRaises(Problem):
            self.request(["C:"])

    def test_late_disk_remap_cannot_change_the_selected_volume(self):
        req = self.request(["C:"])
        root, identity = self.volumes["C:"]
        self.volumes["C:"] = (root, (*identity[:2], guid(5)))
        self.gate.decide(req.id, True)
        self.assertEqual(req.status, "failed")
        self.assertNotIn("drives", req.result)
        self.read_space.assert_not_called()

    def test_disk_remapped_during_query_discards_result(self):
        req = self.request(["C:"])
        root, identity = self.volumes["C:"]
        def read_usage(path):
            self.assertEqual(path, guid(1))
            self.volumes["C:"] = (root, (*identity[:2], guid(5)))
            return 100, 40
        self.read_space.side_effect = read_usage
        self.gate.decide(req.id, True)
        self.assertEqual(req.status, "failed")
        self.assertNotIn("drives", req.result)

    def test_grant_does_not_follow_the_same_letter_to_a_replaced_volume(self):
        self.approve(self.request(["C:"]), similar=True)
        root, identity = self.volumes["C:"]
        self.volumes["C:"] = (root, (*identity[:2], guid(5)))
        # Load the old persistent grant alongside newly selected volume identities.
        new_gate = Gate(self.computer("C:/sample"), self.base / "state")
        self.addCleanup(new_gate.tasks.shutdown)
        self.assertEqual(len(new_gate.sessions.grants_for("one")), 1)
        self.assertFalse(self.request(["C:"], gate=new_gate).auto)

    def test_legacy_no_project_grant_does_not_follow_selected_project(self):
        self.gate.configure("one", self.computer())
        self.approve(self.request(["C:"]), similar=True)
        self.assertTrue(self.request(["C:"]).auto)
        self.gate.configure("one", self.fs)
        self.assertFalse(self.request(["C:"]).auto)

    def test_strict_session_and_ask_mode_cannot_reuse_disk_grant(self):
        sid = self.gate.open_session("one")["id"]
        self.gate.require_session("one", True)
        with self.assertRaisesRegex(Problem, "session_id"):
            self.request(["C:"])
        with self.assertRaisesRegex(Problem, "绑定"):
            self.request(["C:"], session=sid)
        self.gate.bind_session("one", sid, "C:/sample")
        self.approve(self.request(["C:"], session=sid), similar=True)
        self.assertTrue(self.request(["C:"], session=sid).auto)
        self.gate.set_session_policy("one", sid, "ask")
        ask = self.request(["C:"], session=sid)
        self.assertFalse(ask.auto)
        self.assertIsNone(ask.grant_info)
        self.gate.set_session_policy("one", sid, "pause")
        self.assertEqual(ask.status, "denied")
        with self.assertRaisesRegex(Problem, "暂停"):
            self.request(["C:"], session=sid)

    def test_rejects_nonletters_hidden_and_unapproved_drives_without_capacity_query(self):
        for drives in ([], ["*"], ["C:/sample"], ["X:"], ["\\\\server\\share"]):
            with self.subTest(drives=drives), self.assertRaises(Problem):
                self.request(drives)
        self.hidden.return_value = 1 << (ord("D") - ord("A"))
        with self.assertRaises(Problem):
            self.request(["C:", "D:"])
        folder = Workspace(self.base / "folder", self.base / "folder-history")
        self.gate.configure("one", folder)
        with self.assertRaisesRegex(Problem, "此电脑"):
            self.request(["C:"])
        self.read_space.assert_not_called()

    def test_mcp_calls_present_the_disk_approval_and_return_structured_result(self):
        origin = "https://local.example"
        auth = OwnerAuth(self.base / "auth.sqlite3", origin, "test")
        app = make_app(origin, 41122, auth, self.gate)
        with auth.tx() as db:
            token = auth.issue(db, "test").access_token
        headers = {"Authorization": "Bearer " + token, "Accept": "application/json, text/event-stream"}
        with TestClient(app, base_url=origin) as client:
            def rpc(method, params=None):
                response = client.post("/mcp", headers=headers,
                                       json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
                self.assertEqual(response.status_code, 200, response.text)
                return response.json()["result"]
            listed = rpc("tools/list")
            tool = next(item for item in listed["tools"] if item["name"] == "disk_space")
            self.assertTrue(tool["annotations"]["readOnlyHint"])
            self.assertIn("drives", tool["inputSchema"]["required"])
            approved = threading.Event()
            def local_approval():
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    with self.gate.mutex:
                        req = next((r for r in self.gate.requests.values() if r.op == "disk_space"), None)
                    if req:
                        if not req.auto and self.gate.decide(req.id, True):
                            approved.set()
                        return
                    time.sleep(.01)
            thread = threading.Thread(target=local_approval, daemon=True)
            thread.start()
            result = rpc("tools/call", {"name": "disk_space", "arguments": {"drives": ["C:"]}})
            thread.join(5)
            self.assertTrue(approved.is_set())
            data = json.loads(result["content"][0]["text"])
            self.assertEqual(data["status"], "completed")
            self.assertEqual(data["result"]["drives"][0]["drive"], "C:")
            self.assertEqual(data["result"]["drives"][0]["free_bytes"], 2**39)


class NativeDiskSpace(unittest.TestCase):
    def test_root_hidden_attribute_does_not_hide_a_fixed_drive_letter(self):
        root = Mock()
        root.is_dir.return_value = True
        root.resolve.return_value = root
        kernel = Mock()
        kernel.GetDriveTypeW.return_value = 3  # DRIVE_FIXED
        def query_device(drive, buffer, _):
            self.assertEqual(drive, "C:")
            buffer.value = r"\Device\HarddiskVolume1"
            return len(buffer.value)
        def query_guid(path, buffer, _):
            buffer.value = guid(1)
            return 1
        kernel.QueryDosDeviceW.side_effect = query_device
        kernel.GetVolumeNameForVolumeMountPointW.side_effect = query_guid
        metadata = SimpleNamespace(st_dev=1, st_ino=2, st_file_attributes=2)  # HIDDEN on C:\\
        with (patch.object(computer.os, "name", "nt"),
              patch.object(ctypes, "windll", SimpleNamespace(kernel32=kernel), create=True),
              patch.object(computer, "Path", return_value=root),
              patch.object(computer, "plain", return_value=metadata)):
            self.assertEqual(computer.volume_info("C:"), (root, (1, 2, guid(1))))

    def test_windows_api_uses_caller_totals_and_preserves_64_bits(self):
        def fake_query(volume, free, total, unscoped_free):
            self.assertEqual(volume, guid(1))
            self.assertIsNone(unscoped_free)
            free._obj.value, total._obj.value = 2**39, 2**42
            return 1
        api = Mock(side_effect=fake_query)
        windll = SimpleNamespace(kernel32=SimpleNamespace(GetDiskFreeSpaceExW=api))
        with patch.object(computer.os, "name", "nt"), patch.object(ctypes, "windll", windll, create=True):
            space = computer._volume_disk_usage(guid(1))
        self.assertEqual(space, (2**42, 2**39))
        self.assertEqual(api.call_count, 1)


if __name__ == "__main__":
    unittest.main()
