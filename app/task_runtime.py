"""Persistent background jobs, Windows process-tree control, and idempotent launch."""
from __future__ import annotations

import collections
import ctypes
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

from files import Problem
from gemini_bridge.windows_jobs import contained


MAX_ACTIVE_GLOBAL = 3
MAX_LOG_BYTES = 4 * 1024 * 1024


def _now():
    return time.time()


def _iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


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
        self.dir = Path(state_dir) / "tasks"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.index = self.dir / "tasks.json"
        self.lock = threading.RLock()
        self.tasks = collections.OrderedDict()
        self.runtime = {}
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
            if meta.get("state") in ("queued", "starting", "running"):
                meta["state"] = "interrupted"
                meta["finished"] = _now()
                meta["reason"] = meta.get("reason") or "service_restart"
                meta["exit_code"] = None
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
        self._append_event(task_id, "system", "\n[" + _iso() + "] " + text + "\n")

    def find_by_key(self, owner, session, key):
        if not key:
            return None
        with self.lock:
            for meta in self.tasks.values():
                if (meta.get("owner") == owner and meta.get("session") == (session or "")
                        and meta.get("idempotency_key") == key):
                    return self._public(meta)
        return None

    def enqueue(self, owner, session, kind, root, options):
        opts = dict(options)
        idem = opts.get("idempotency_key") or ""
        if idem:
            existing = self.find_by_key(owner, session, idem)
            if existing:
                existing["duplicate"] = True
                return existing
        task_id = "gd-" + time.strftime("%Y%m%d") + "-" + secrets.token_hex(6)
        now = _now()
        meta = {
            "id": task_id,
            "owner": owner,
            "session": session or "",
            "kind": kind,
            "root": str(root),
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
            if idem:
                for other in self.tasks.values():
                    if (other.get("owner") == owner and other.get("session") == (session or "")
                            and other.get("idempotency_key") == idem):
                        answer = self._public(other)
                        answer["duplicate"] = True
                        return answer
            self.tasks[task_id] = meta
            self._ensure_dirs()
            self._mark_event(task_id, "任务已进入队列")
            self._save()
        self.wake.set()
        return self._public(meta)

    def _public(self, meta, include_log=False, tail=8000):
        with self.lock:
            data = dict(meta)
            data["instructions"] = list(meta.get("instructions", []))
            data["queue_position"] = self._queue_position(meta["id"])
        data["elapsed_seconds"] = (round((meta.get("finished") or _now()) - meta["created"], 1)
                                   if meta.get("created") else 0)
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

    def status(self, task_id, tail=8000, owner=None):
        with self.lock:
            meta = self.tasks.get(task_id)
            if not meta or (owner is not None and meta.get("owner") != owner):
                raise Problem("任务不存在或已过期。")
            data = self._public(meta, include_log=True, tail=tail)
        data["changed_files"] = self._changed_files(data)
        return data

    def list(self, owner=None, limit=40):
        with self.lock:
            rows = [meta for meta in self.tasks.values()
                    if owner is None or meta.get("owner") == owner]
            rows = sorted(rows, key=lambda m: m.get("created", 0), reverse=True)
            return [self._public(m) for m in rows[:max(1, min(limit, 100))]]

    def _changed_files(self, data, limit=60):
        root = Path(data.get("root", ""))
        started = data.get("started") or data.get("created") or 0
        out = []
        if not root.is_dir():
            return out
        try:
            for base, dirs, files in os.walk(root):
                dirs[:] = [d for d in dirs if d.casefold() not in (".git", "node_modules", "__pycache__", ".venv")]
                for name in files:
                    path = Path(base) / name
                    try:
                        st = path.stat()
                        if st.st_mtime >= started and path.resolve().is_relative_to(root.resolve()):
                            out.append(path.relative_to(root).as_posix())
                            if len(out) >= limit:
                                return sorted(out)
                    except OSError:
                        continue
        except OSError:
            pass
        return sorted(out)

    def _active_for_root(self, root):
        key = os.path.normcase(os.path.abspath(root))
        return any(os.path.normcase(os.path.abspath(meta.get("root", ""))) == key
                   for meta in self.tasks.values() if meta.get("state") == "running")

    def _active_count(self):
        return sum(1 for meta in self.tasks.values() if meta.get("state") == "running")

    def _schedule_loop(self):
        while not self._closed:
            self.wake.wait(0.25)
            self.wake.clear()
            while not self.stopping and not self.queue_paused and self._active_count() < MAX_ACTIVE_GLOBAL:
                with self.lock:
                    launched = False
                    for tid in self._ordered_queue():
                        meta = self.tasks[tid]
                        if self._active_for_root(meta["root"]):
                            continue
                        meta["state"] = "starting"
                        meta["started"] = _now()
                        self._save()
                        try:
                            self._launch(tid, meta)
                        except Exception as exc:
                            meta["state"] = "failed"
                            meta["finished"] = _now()
                            meta["reason"] = "launch_failed"
                            meta["error"] = type(exc).__name__
                            self._mark_event(tid, "启动失败：" + type(exc).__name__)
                            self._save()
                        launched = True
                        break
                if not launched:
                    break

    def _launch(self, task_id, meta):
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
        proc = subprocess.Popen(cmd, cwd=meta["cwd"], env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
                                creationflags=flags)
        with self.lock:
            meta["state"] = "running"
            meta["pid"] = proc.pid
            entry = {"proc": proc, "job": job, "cancel": threading.Event(),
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
                time.sleep(0.08)
            if entry["cancel"].is_set() or self.stopping:
                cancelled = True
            try:
                proc.wait(timeout=6)
            except subprocess.TimeoutExpired:
                self._kill_entry(entry)
                proc.wait(timeout=4)
            out_thread.join(2); err_thread.join(2)
        finally:
            if job is not None:
                try:
                    job.Close()
                except Exception:
                    pass
            with self.lock:
                if cancelled:
                    meta["state"] = "cancelled"
                    meta["reason"] = "cancelled"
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

    def cancel(self, task_id, owner=None, reason="cancelled"):
        with self.lock:
            meta = self.tasks.get(task_id)
            if not meta or (owner is not None and meta.get("owner") != owner):
                raise Problem("任务不存在或已过期。")
            if meta["state"] == "queued":
                meta["state"] = "cancelled"
                meta["reason"] = reason
                meta["finished"] = _now()
                meta["exit_code"] = None
                self._mark_event(task_id, "任务在排队时取消")
                self._save()
                return self.status(task_id, owner=owner)
            entry = self.runtime.get(task_id)
            if not entry:
                return self.status(task_id, owner=owner)
            entry["reason"] = reason
            entry["cancel"].set()
        self._kill_entry(entry)
        entry["finished"].wait(8)
        return self.status(task_id, owner=owner)

    def pause_process(self, task_id, owner=None):
        with self.lock:
            meta = self.tasks.get(task_id)
            if not meta or (owner is not None and meta.get("owner") != owner):
                raise Problem("任务不存在或已过期。")
            entry = self.runtime.get(task_id)
            if not entry or meta.get("state") != "running" or meta.get("paused"):
                raise Problem("只有运行中的任务可以暂停。")
            pid = int(meta["pid"])
        if not suspend_tree(pid):
            raise Problem("Windows 未能暂停该进程树。")
        with self.lock:
            meta["paused"] = True
            entry["paused"] = True
            self._mark_event(task_id, "进程树已暂停")
            self._save()
        return self.status(task_id, owner=owner)

    def resume_process(self, task_id, owner=None):
        with self.lock:
            meta = self.tasks.get(task_id)
            if not meta or (owner is not None and meta.get("owner") != owner):
                raise Problem("任务不存在或已过期。")
            entry = self.runtime.get(task_id)
            if not entry or meta.get("state") != "running" or not meta.get("paused"):
                raise Problem("该任务当前未暂停。")
            pid = int(meta["pid"])
        if not resume_tree(pid):
            raise Problem("Windows 未能恢复该进程树。")
        with self.lock:
            meta["paused"] = False
            entry["paused"] = False
            self._mark_event(task_id, "进程树已恢复")
            self._save()
        return self.status(task_id, owner=owner)

    def set_priority(self, task_id, priority, owner=None):
        if type(priority) is not int or not -1000 <= priority <= 1000:
            raise Problem("优先级需要 -1000 至 1000 的整数。")
        with self.lock:
            meta = self.tasks.get(task_id)
            if not meta or (owner is not None and meta.get("owner") != owner):
                raise Problem("任务不存在或已过期。")
            meta["priority"] = priority
            self._save()
        self.wake.set()
        return self.status(task_id, owner=owner)

    def add_instruction(self, task_id, text, owner=None):
        text = (text or "").strip()
        if not text or len(text) > 4000 or any(ord(c) < 32 and c not in "\n\r\t" for c in text):
            raise Problem("补充指令需要 1 至 4000 个可见字符。")
        with self.lock:
            meta = self.tasks.get(task_id)
            if not meta or (owner is not None and meta.get("owner") != owner):
                raise Problem("任务不存在或已过期。")
            meta.setdefault("instructions", []).append({"time": _iso(), "text": text})
            self._mark_event(task_id, "收到补充指令：" + text[:200])
            self._save()
        return self.status(task_id, owner=owner)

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
            queued = [tid for tid, m in self.tasks.items() if m.get("state") == "queued"]
            for tid in queued:
                self.tasks[tid]["state"] = "cancelled"
                self.tasks[tid]["reason"] = reason
                self.tasks[tid]["finished"] = _now()
            if queued:
                self._save()
        for task_id, entry in active:
            entry["cancel"].set()
            self._kill_entry(entry)
        for task_id, entry in active:
            entry["finished"].wait(6)
        self._closed = True
        self.stopping = True
