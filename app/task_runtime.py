"""Persistent background jobs, Windows process-tree control, and idempotent launch."""
from __future__ import annotations

import collections
import copy
import ctypes
import json
import os
import secrets
import stat
import subprocess
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path

from files import Problem, parts, plain

if os.name == "nt":
    from gemini_bridge.windows_jobs import contained


MAX_ACTIVE_GLOBAL = 3
MAX_LOG_BYTES = 4 * 1024 * 1024
MAX_SNAPSHOT_ENTRIES = 6000
MAX_SNAPSHOT_SECONDS = 1.5
MAX_CHANGED_FILES = 60
ACTIVE_STATES = ("queued", "starting", "running")
# Hidden, system, offline and recall-on-access items (same exclusions as Volume.check_entry).
EXCLUDED_ATTRIBUTES = 0x2 | 0x4 | 0x1000 | 0x40000 | 0x400000


def _now():
    return time.time()


def _iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _path_key(path):
    return os.path.normcase(os.path.abspath(path))


def _matches(meta, owner, session, workspace):
    # None means local/unfiltered. An empty session is the legacy connection scope.
    if owner is not None and meta.get("owner") != owner:
        return False
    if session is not None and (meta.get("session") or "") != session:
        return False
    if workspace is not None:
        bound = meta.get("workspace") or meta.get("root")
        return bool(bound and workspace and _path_key(bound) == _path_key(workspace))
    return True


@dataclass
class _Snapshot:
    identity: tuple
    files: dict = field(default_factory=dict)
    gaps: set = field(default_factory=set)
    truncated: bool = False

    def covered(self, path):
        # An unvisited or unreadable subtree is never evidence of a deletion.
        while path:
            if path in self.gaps:
                return False
            path = path.rpartition("/")[0]
        return "" not in self.gaps


def _directory_id(folder):
    info = plain(folder)
    if not info or not stat.S_ISDIR(info.st_mode) or folder.resolve(strict=True) != folder:
        raise Problem("工作目录已变化。")
    return info.st_dev, info.st_ino


def _observe(path, root, protect, pending, result):
    rel = path.relative_to(root).as_posix()
    try:
        parts(rel)
        if protect:
            protect(Path(root.anchor), path.parts[1:])
    except Problem:
        return  # Hidden/reserved paths are outside the receipt's scope.
    try:
        info = plain(path)  # lstat; rejects links, junctions and special files.
        if not info or getattr(info, "st_file_attributes", 0) & EXCLUDED_ATTRIBUTES:
            result.gaps.add(rel)
        elif stat.S_ISDIR(info.st_mode):
            pending.append((rel, (info.st_dev, info.st_ino)))
        else:
            result.files[rel] = (info.st_dev, info.st_ino, info.st_size,
                                 info.st_mtime_ns, info.st_ctime_ns)
    except (Problem, OSError):
        result.gaps.add(rel)


def _snapshot(meta, state_dir, *, expected=None):
    """Bounded metadata only. No file bodies, contents of links, or persisted baseline."""
    try:
        root = Path(os.path.abspath(meta["root"]))
        protect = None
        if meta.get("computer"):
            from computer import protect
        deadline = time.monotonic() + MAX_SNAPSHOT_SECONDS
        seen = 0
        result = _Snapshot(_directory_id(root))
        if expected is not None and result.identity != expected:
            return None
        pending = collections.deque([("", result.identity)])
        while pending:
            if time.monotonic() >= deadline:
                result.gaps.update(name for name, _ in pending)
                result.truncated = True
                break
            folder, identity = pending.popleft()
            base = root / folder
            try:
                # Re-check at descent, not just when the entry was first encountered.
                if _directory_id(base) != identity:
                    raise Problem("目录已替换。")
                with os.scandir(base) as entries:
                    for entry in entries:
                        seen += 1
                        if seen > MAX_SNAPSHOT_ENTRIES or time.monotonic() >= deadline:
                            result.gaps.add(folder)
                            result.gaps.update(name for name, _ in pending)
                            result.truncated = True
                            pending.clear()
                            break
                        path = Path(entry.path)
                        if path == state_dir or "\\" in entry.name:
                            continue
                        _observe(path, root, protect, pending, result)
            except (Problem, OSError, RuntimeError, ValueError):
                if not folder:
                    return None
                result.gaps.add(folder)
            else:
                if _directory_id(base) != identity:
                    return None  # Do not publish data from a directory swapped while scanning.
        if _directory_id(root) == result.identity:
            return result
    except (Problem, OSError, RuntimeError, ValueError, ImportError):
        pass
    return None


def _receipt(status):
    return {"status": status, "method": "workspace_metadata", "created": [],
            "modified": [], "deleted": [], "truncated": False}


def _compare(before, after):
    """Report differences within the task window, not authorship of concurrent edits."""
    if not before or not after or before.identity != after.identity:
        return _receipt("unavailable")
    result = _receipt("partial" if before.gaps or after.gaps else "complete")
    result["truncated"] = before.truncated or after.truncated
    count = 0
    for path in sorted(before.files.keys() | after.files.keys()):
        if path not in before.files:
            if not before.covered(path):
                continue
            kind = "created"
        elif path not in after.files:
            if not after.covered(path):
                continue
            kind = "deleted"
        elif before.files[path] != after.files[path]:
            kind = "modified"
        else:
            continue
        if count >= MAX_CHANGED_FILES:
            result.update(status="partial", truncated=True)
            break
        result[kind].append(path)
        count += 1
    return result


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def _children_map():
    if os.name != "nt":
        return {}
    k32 = ctypes.windll.kernel32
    k32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry))
    k32.Process32FirstW.restype = wintypes.BOOL
    k32.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry))
    k32.Process32NextW.restype = wintypes.BOOL
    snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)
    if snap in (0, wintypes.HANDLE(-1).value):
        return {}
    result = {}
    try:
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(_ProcessEntry)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            result.setdefault(int(entry.th32ParentProcessID), []).append(int(entry.th32ProcessID))
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    return result


def process_tree(pid):
    children = _children_map()
    out, todo = [], [int(pid)]
    seen = set()
    while todo:
        parent = todo.pop(0)
        if parent in seen:
            continue
        seen.add(parent)
        for child in children.get(parent, []):
            if child not in seen:
                out.append(child)
                todo.append(child)
    return out


def _process_call(pid, resume=False):
    if os.name != "nt":
        return False
    k32 = ctypes.windll.kernel32
    ntdll = ctypes.windll.ntdll
    k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    fn = ntdll.NtResumeProcess if resume else ntdll.NtSuspendProcess
    fn.argtypes = (wintypes.HANDLE,)
    fn.restype = ctypes.c_long
    handle = k32.OpenProcess(0x0800 | 0x1000, False, int(pid))
    if not handle:
        return False
    try:
        return fn(handle) >= 0
    finally:
        k32.CloseHandle(handle)


def suspend_tree(pid):
    root = int(pid)
    ok_root = _process_call(root, False)
    seen = set()
    # Suspend the root first so it cannot launch new children, then drain descendants.
    for _ in range(3):
        added = False
        for child in process_tree(root):
            if child not in seen:
                seen.add(child)
                _process_call(child, False)
                added = True
        if not added:
            break
    return ok_root


def resume_tree(pid):
    root = int(pid)
    descendants = process_tree(root)
    for child in descendants:
        _process_call(child, True)
    return _process_call(root, True)


class TaskManager:
    """Persist task metadata and bounded logs; keep child trees inside Windows Job Objects."""

    def __init__(self, state_dir):
        self.dir = Path(state_dir).absolute() / "tasks"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.index = self.dir / "tasks.json"
        self.lock = threading.RLock()
        self.tasks = collections.OrderedDict()
        self.runtime = {}
        self._launch_checks = {}  # Local callbacks, never serialized or sent to clients.
        self.wake = threading.Event()
        self.queue_paused = False
        self.stopping = False
        self._closed = False
        self._load()
        self.scheduler = threading.Thread(target=self._schedule_loop, daemon=True)
        self.scheduler.start()

    def _load(self):
        try:
            raw = json.loads(self.index.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self.tasks = collections.OrderedDict(
                    (k, v) for k, v in raw.items() if isinstance(v, dict))
        except (OSError, ValueError, TypeError):
            self.tasks = collections.OrderedDict()
        # A persisted queued/running process did not survive a real service restart.
        # Mark it interrupted instead of silently launching a second copy.
        changed = False
        for meta in self.tasks.values():
            if meta.get("state") in ACTIVE_STATES:
                meta["state"] = "interrupted"
                meta["finished"] = _now()
                meta["reason"] = meta.get("reason") or "service_restart"
                meta["exit_code"] = None
                meta["paused"] = False
                meta["file_changes"] = _receipt("unavailable")
                changed = True
        if changed:
            self._save()

    def _save(self):
        data = json.dumps(self.tasks, ensure_ascii=False, indent=2)
        tmp = self.index.with_suffix(".tmp")
        try:
            tmp.write_text(data, encoding="utf-8")
            tmp.replace(self.index)
        except OSError:
            # The owning test/workspace may already be torn down while a daemon watcher exits.
            pass

    def _events(self, task_id):
        return self.dir / "events" / (task_id + ".jsonl")

    def _log(self, task_id, stream):
        return self.dir / "logs" / (task_id + "." + stream + ".log")

    def _ensure_dirs(self):
        try:
            (self.dir / "logs").mkdir(exist_ok=True)
            (self.dir / "events").mkdir(exist_ok=True)
            return True
        except OSError:
            return False

    def _append_event(self, task_id, stream, text):
        if not text:
            return
        if not self._ensure_dirs():
            return
        path = self._log(task_id, stream)
        size = path.stat().st_size if path.exists() else 0
        if size < MAX_LOG_BYTES:
            with path.open("ab") as stream_file:
                stream_file.write(text.encode("utf-8", "replace"))
                stream_file.flush()
        event = {"t": _iso(), "stream": stream, "text": text[-4096:]}
        with self._events(task_id).open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")

    def _mark_event(self, task_id, text):
        try:
            self._append_event(task_id, "system", "\n[" + _iso() + "] " + text + "\n")
        except OSError:
            # Event log I/O must not strand a launched process or prevent the final receipt.
            if task_id in self.tasks:
                self.tasks[task_id]["log_incomplete"] = True

    def _require(self, task_id, owner, session, workspace):
        meta = self.tasks.get(task_id)
        if not meta or not _matches(meta, owner, session, workspace):
            raise Problem("任务不存在或已过期。")
        return meta

    def assert_scope(self, task_id, *, owner, session, workspace):
        with self.lock:
            self._require(task_id, owner, session, workspace)

    def find_by_key(self, owner, session, key, *, workspace=None):
        if not key or owner is None:
            return None
        with self.lock:
            for meta in self.tasks.values():
                if (meta.get("idempotency_key") == key
                        and _matches(meta, owner, session or "", workspace)):
                    return self._public(meta)
        return None

    def enqueue(self, owner, session, kind, root, options):
        opts = dict(options)
        idem = opts.get("idempotency_key") or ""
        workspace = str(opts.get("workspace") or root)
        task_id = "gd-" + time.strftime("%Y%m%d") + "-" + secrets.token_hex(6)
        now = _now()
        meta = {
            "id": task_id,
            "owner": owner,
            "session": session or "",
            "kind": kind,
            "root": str(root),
            "workspace": workspace,
            "computer": bool(opts.get("computer")),
            "argv": list(opts.get("argv", [])),
            "cwd": str(opts.get("cwd", root)),
            "timeout": int(opts.get("timeout", 120)),
            "priority": int(opts.get("priority", 0)),
            "idempotency_key": idem,
            "state": "queued",
            "reason": "",
            "exit_code": None,
            "created": now,
            "started": None,
            "finished": None,
            "paused": False,
            "instructions": [],
            "artifacts": [],
            "pid": None,
        }
        with self.lock:
            if self.stopping:
                raise Problem("服务正在停止，无法启动新任务。")
            existing = self.find_by_key(owner, session, idem, workspace=workspace)
            if existing:
                existing["duplicate"] = True
                return existing
            if opts.get("before_launch") is not None:
                self._launch_checks[task_id] = opts["before_launch"]
            self.tasks[task_id] = meta
            self._ensure_dirs()
            self._mark_event(task_id, "任务已进入队列")
            self._save()
        self.wake.set()
        return self._public(meta)

    def _public(self, meta, include_log=False, tail=8000):
        with self.lock:
            data = copy.deepcopy(meta)
            data.setdefault("instructions", [])
            changes = data.get("file_changes")
            if not changes:
                # Historic jobs have no baseline: never "recover" it from today's tree.
                changes = _receipt("pending" if meta["state"] in ACTIVE_STATES else "unavailable")
                data["file_changes"] = changes
            data["changed_files"] = sorted(changes["created"] + changes["modified"] + changes["deleted"])
            data["queue_position"] = self._queue_position(meta["id"]) if meta["state"] == "queued" else 0
        data["elapsed_seconds"] = (round((data.get("finished") or _now()) - data["created"], 1)
                                   if data.get("created") else 0)
        if include_log:
            data.update(self._read_logs(meta["id"], tail))
        return data

    def _queue_position(self, task_id):
        queued = self._ordered_queue()
        try:
            return queued.index(task_id) + 1
        except ValueError:
            return 0

    def _ordered_queue(self):
        rows = [(meta.get("priority", 0), -meta.get("created", 0), tid, meta)
                for tid, meta in self.tasks.items() if meta.get("state") == "queued"]
        rows.sort(key=lambda x: (-x[0], -x[1]))
        return [x[2] for x in rows]

    def _read_logs(self, task_id, tail=8000):
        tail = max(200, min(int(tail), 64000))
        def read(path):
            if not path.is_file():
                return ""
            with path.open("rb") as f:
                size = f.seek(0, os.SEEK_END)
                f.seek(max(0, size - tail))
                text = f.read().decode("utf-8", "replace")
            return ("[...已截断...]\n" if size > tail else "") + text
        stdout = read(self._log(task_id, "stdout"))
        stderr = read(self._log(task_id, "stderr"))
        events = []
        event_path = self._events(task_id)
        if event_path.is_file():
            with event_path.open("rb") as f:
                size = f.seek(0, os.SEEK_END)
                f.seek(max(0, size - 65536))
                lines = f.read().decode("utf-8", "replace").splitlines()[-40:]
            for line in lines:
                try:
                    item = json.loads(line)
                    if isinstance(item, dict):
                        events.append(item)
                except ValueError:
                    continue
        merged = stdout
        if stderr:
            merged += ("\n" if merged else "") + "[stderr]\n" + stderr
        return {"log_tail": merged[-tail * 2:], "stdout_tail": stdout,
                "stderr_tail": stderr, "segments": events}

    def status(self, task_id, tail=8000, owner=None, *, session=None, workspace=None):
        with self.lock:
            meta = self._require(task_id, owner, session, workspace)
            return self._public(meta, include_log=True, tail=tail)

    def list(self, owner=None, limit=40, *, session=None, workspace=None):
        with self.lock:
            rows = [meta for meta in self.tasks.values()
                    if _matches(meta, owner, session, workspace)]
            rows = sorted(rows, key=lambda m: m.get("created", 0), reverse=True)
            return [self._public(m) for m in rows[:max(1, min(limit, 100))]]

    def active_ids(self, owner=None, *, session=None, workspace=None):
        """Revocation must include old active jobs outside the paged history."""
        with self.lock:
            return [tid for tid, meta in self.tasks.items()
                    if meta.get("state") in ACTIVE_STATES and _matches(meta, owner, session, workspace)]

    def _active_for_root(self, root):
        # Nested workspaces overlap too; concurrent jobs there would contaminate both receipts.
        path = Path(_path_key(root))
        for tid in self.runtime:
            active = Path(_path_key(self.tasks[tid]["workspace"]))
            if path.is_relative_to(active) or active.is_relative_to(path):
                return True
        return False

    def _active_count(self):
        return len(self.runtime)

    def _schedule_loop(self):
        while not self._closed:
            self.wake.wait(0.25)
            self.wake.clear()
            while True:
                with self.lock:
                    if self.stopping or self.queue_paused or self._active_count() >= MAX_ACTIVE_GLOBAL:
                        break
                    tid = next((key for key in self._ordered_queue()
                                if not self._active_for_root(self.tasks[key]["workspace"])), None)
                    if tid is None:
                        break
                    meta = self.tasks[tid]
                    meta["state"] = "starting"
                    self._save()
                self._prepare_launch(tid, meta)

    def _prepare_launch(self, tid, meta):
        # A project scan must not hold up status, cancellation or revocation.
        before = _snapshot(meta, self.dir)
        with self.lock:
            if self.stopping or meta["state"] != "starting":
                return  # Cancelled during the scan.
            if self.queue_paused:
                meta["state"] = "queued"
                self._save()
                return
            check = self._launch_checks.pop(tid, None)
            try:
                if check is not None:
                    check()
                if self.stopping:
                    return
                meta["started"] = _now()
                self._launch(tid, meta, before)
            except Exception as exc:
                meta["state"] = "failed"
                meta["finished"] = _now()
                meta["reason"] = "approval_stale" if isinstance(exc, Problem) else "launch_failed"
                meta["error"] = type(exc).__name__
                meta["file_changes"] = _receipt("not_started")
                self._mark_event(tid, "启动失败：" + type(exc).__name__)
                self._save()

    def _launch(self, task_id, meta, before):
        argv = list(meta.get("argv") or [])
        job = None
        if os.name == "nt":
            job, cmd = contained(argv)
        else:
            cmd = argv
        env = os.environ.copy()
        env.setdefault("PYTHONUTF8", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            proc = subprocess.Popen(cmd, cwd=meta["cwd"], env=env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
                                    creationflags=flags)
        except Exception:
            if job is not None:
                job.Close()
            raise
        with self.lock:
            meta["state"] = "running"
            meta["pid"] = proc.pid
            entry = {"proc": proc, "job": job, "before": before, "cancel": threading.Event(),
                     "paused": False, "finished": threading.Event()}
            self.runtime[task_id] = entry
            self._mark_event(task_id, "进程已启动 PID " + str(proc.pid))
            self._save()

        def reader(stream, name):
            try:
                while True:
                    chunk = stream.read(4096)
                    if not chunk:
                        break
                    self._append_event(task_id, name, chunk.decode("utf-8", "replace"))
            finally:
                stream.close()

        out_thread = threading.Thread(target=reader, args=(proc.stdout, "stdout"), daemon=True)
        err_thread = threading.Thread(target=reader, args=(proc.stderr, "stderr"), daemon=True)
        out_thread.start(); err_thread.start()
        watcher = threading.Thread(target=self._watch,
                                   args=(task_id, meta, entry, out_thread, err_thread), daemon=True)
        entry["watch_thread"] = watcher
        watcher.start()

    def _watch(self, task_id, meta, entry, out_thread, err_thread):
        proc, job = entry["proc"], entry["job"]
        deadline = time.monotonic() + meta.get("timeout", 120)
        last_clock = time.monotonic()
        timed_out = False
        cancelled = False
        try:
            while proc.poll() is None:
                now = time.monotonic()
                if entry.get("paused"):
                    deadline += now - last_clock
                last_clock = now
                if entry["cancel"].is_set() or self.stopping:
                    cancelled = True
                    self._kill_entry(entry)
                    break
                if time.monotonic() > deadline:
                    timed_out = True
                    self._kill_entry(entry)
                    break
                try:
                    proc.wait(timeout=0.08)
                except subprocess.TimeoutExpired:
                    pass
            if entry["cancel"].is_set() or self.stopping:
                cancelled = True
            try:
                proc.wait(timeout=6)
            except subprocess.TimeoutExpired:
                self._kill_entry(entry)
                proc.wait(timeout=4)
        finally:
            if job is not None:
                try:
                    job.Close()
                except Exception:
                    pass
            # Publish the terminal state and its final receipt atomically, before any
            # subsequent job in this workspace is allowed to start.
            before = entry.pop("before")
            after = None
            if before and proc.returncode is not None:
                after = _snapshot(meta, self.dir, expected=before.identity)
            changes = _compare(before, after)
            out_thread.join(2); err_thread.join(2)
            with self.lock:
                meta["file_changes"] = changes
                if cancelled:
                    meta["state"] = "cancelled"
                    meta["reason"] = entry.get("reason", "cancelled")
                elif timed_out:
                    meta["state"] = "failed"
                    meta["reason"] = "timed_out"
                elif proc.returncode == 0:
                    meta["state"] = "completed"
                    meta["reason"] = "completed"
                else:
                    meta["state"] = "failed"
                    meta["reason"] = "exit_code"
                meta["exit_code"] = proc.returncode
                meta["finished"] = _now()
                meta["paused"] = False
                self._mark_event(task_id, "任务结束 " + meta["state"] + " exit=" + str(proc.returncode))
                self.runtime.pop(task_id, None)
                self._save()
                entry["finished"].set()
            self.wake.set()

    @staticmethod
    def _kill_entry(entry):
        job = entry.get("job")
        proc = entry.get("proc")
        if job is not None:
            try:
                job.Close()
            except Exception:
                pass
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass

    def _cancel_pending(self, meta, reason):
        self._launch_checks.pop(meta["id"], None)
        meta.update(state="cancelled", reason=reason, finished=_now(), exit_code=None,
                    file_changes=_receipt("not_started"))

    def cancel(self, task_id, owner=None, reason="cancelled", *, session=None, workspace=None):
        with self.lock:
            meta = self._require(task_id, owner, session, workspace)
            if meta["state"] in ("queued", "starting"):
                self._cancel_pending(meta, reason)
                self._mark_event(task_id, "任务在排队时取消")
                self._save()
                return self._public(meta, include_log=True)
            entry = self.runtime.get(task_id)
            if not entry:
                return self._public(meta, include_log=True)
            entry["reason"] = reason
            entry["cancel"].set()
        self._kill_entry(entry)
        entry["finished"].wait(8)
        return self.status(task_id, owner=owner, session=session, workspace=workspace)

    def pause_process(self, task_id, owner=None, *, session=None, workspace=None):
        with self.lock:
            meta = self._require(task_id, owner, session, workspace)
            entry = self.runtime.get(task_id)
            if (not entry or meta.get("state") != "running" or meta.get("paused")
                    or entry["proc"].poll() is not None):
                raise Problem("只有运行中的任务可以暂停。")
            pid = int(meta["pid"])
        if not suspend_tree(pid):
            raise Problem("Windows 未能暂停该进程树。")
        with self.lock:
            meta["paused"] = True
            entry["paused"] = True
            self._mark_event(task_id, "进程树已暂停")
            self._save()
        return self.status(task_id, owner=owner, session=session, workspace=workspace)

    def resume_process(self, task_id, owner=None, *, session=None, workspace=None):
        with self.lock:
            meta = self._require(task_id, owner, session, workspace)
            entry = self.runtime.get(task_id)
            if (not entry or meta.get("state") != "running" or not meta.get("paused")
                    or entry["proc"].poll() is not None):
                raise Problem("该任务当前未暂停。")
            pid = int(meta["pid"])
        if not resume_tree(pid):
            raise Problem("Windows 未能恢复该进程树。")
        with self.lock:
            meta["paused"] = False
            entry["paused"] = False
            self._mark_event(task_id, "进程树已恢复")
            self._save()
        return self.status(task_id, owner=owner, session=session, workspace=workspace)

    def set_priority(self, task_id, priority, owner=None, *, session=None, workspace=None):
        if type(priority) is not int or not -1000 <= priority <= 1000:
            raise Problem("优先级需要 -1000 至 1000 的整数。")
        with self.lock:
            meta = self._require(task_id, owner, session, workspace)
            meta["priority"] = priority
            self._save()
        self.wake.set()
        return self.status(task_id, owner=owner, session=session, workspace=workspace)

    def add_instruction(self, task_id, text, owner=None, *, session=None, workspace=None):
        text = (text or "").strip()
        if not text or len(text) > 4000 or any(ord(c) < 32 and c not in "\n\r\t" for c in text):
            raise Problem("补充指令需要 1 至 4000 个可见字符。")
        with self.lock:
            meta = self._require(task_id, owner, session, workspace)
            meta.setdefault("instructions", []).append({"time": _iso(), "text": text})
            self._mark_event(task_id, "收到补充指令：" + text[:200])
            self._save()
        return self.status(task_id, owner=owner, session=session, workspace=workspace)

    def set_queue_paused(self, paused):
        with self.lock:
            self.queue_paused = bool(paused)
            self._mark_event("queue", "队列暂停" if paused else "队列恢复")
        if not paused:
            self.wake.set()
        return self.queue_paused

    def shutdown(self, reason="service_stopped"):
        if self._closed:
            return
        self.stopping = True
        self.wake.set()
        with self.lock:
            active = list(self.runtime.items())
            queued = [tid for tid, m in self.tasks.items() if m.get("state") in ("queued", "starting")]
            for tid in queued:
                self._cancel_pending(self.tasks[tid], reason)
            if queued:
                self._save()
        for task_id, entry in active:
            entry["reason"] = reason
            entry["cancel"].set()
            self._kill_entry(entry)
        for task_id, entry in active:
            entry["finished"].wait(6)
        self._closed = True
        self.wake.set()
        if self.scheduler is not threading.current_thread():
            self.scheduler.join(MAX_SNAPSHOT_SECONDS + 0.5)
