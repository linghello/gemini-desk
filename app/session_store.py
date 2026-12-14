"""Persistent per-chat sessions and scoped low-risk approvals."""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

from files import Problem


SESSION_MODES = ("inherit", "read", "ask", "pause")


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


class SessionStore:
    """Store session bindings and narrow grants; never stores credentials or file text."""

    def __init__(self, state_dir):
        self.dir = Path(state_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "sessions.json"
        self.lock = threading.RLock()
        self.sessions = {}
        self.grants = {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                if isinstance(raw.get("sessions"), dict):
                    self.sessions = raw["sessions"]
                if isinstance(raw.get("grants"), dict):
                    self.grants = raw["grants"]
        except (OSError, ValueError, TypeError):
            pass

    def _save(self):
        data = json.dumps({"sessions": self.sessions, "grants": self.grants},
                          ensure_ascii=False, indent=2)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(data, encoding="utf-8")
        tmp.replace(self.path)

    def _owned(self, owner, session_id):
        item = self.sessions.get(session_id)
        if not item or item.get("owner") != owner:
            raise Problem("会话不存在、已失效或不属于当前连接。")
        return item

    def open(self, owner, title=""):
        if not owner:
            raise Problem("未授权。")
        title = (title or "").strip()
        if len(title) > 80 or any(ord(c) < 32 for c in title):
            raise Problem("会话标题需要 0 至 80 个可见字符。")
        with self.lock:
            sid = "ses_" + secrets.token_hex(8)
            stamp = _now()
            self.sessions[sid] = {
                "id": sid,
                "owner": owner,
                "title": title or "会话 " + sid[-4:].upper(),
                "mode": "inherit",
                "scope_root": None,
                "scope_kind": None,
                "resume_mode": None,
                "created": stamp,
                "updated": stamp,
            }
            self._save()
            return dict(self.sessions[sid], connection=owner)

    def get(self, owner, session_id):
        if not session_id:
            return None
        with self.lock:
            return dict(self._owned(owner, session_id))

    def list(self, owner):
        with self.lock:
            return [dict(v) for v in self.sessions.values() if v.get("owner") == owner]

    def update(self, owner, session_id, **changes):
        allowed = {"title", "mode", "scope_root", "scope_kind", "resume_mode"}
        if not set(changes) <= allowed:
            raise Problem("会话字段无效。")
        with self.lock:
            item = self._owned(owner, session_id)
            if "title" in changes:
                value = changes["title"]
                if not isinstance(value, str) or not value.strip() or len(value.strip()) > 80:
                    raise Problem("会话标题需要 1 至 80 个可见字符。")
                changes["title"] = value.strip()
            if "mode" in changes and changes["mode"] not in SESSION_MODES:
                raise Problem("会话权限只能是继承、只读、逐次询问或暂停。")
            item.update(changes)
            item["updated"] = _now()
            self._save()
            return dict(item)

    def remove(self, owner, session_id):
        with self.lock:
            self._owned(owner, session_id)
            item = self.sessions.pop(session_id)
            self._remove_grants(owner=owner, session=session_id)
            self._save()
            return item

    def remove_owner(self, owner):
        with self.lock:
            changed = False
            for sid, item in list(self.sessions.items()):
                if item.get("owner") == owner:
                    self.sessions.pop(sid, None)
                    changed = True
            for gid, item in list(self.grants.items()):
                if item.get("owner") == owner:
                    self.grants.pop(gid, None)
                    changed = True
            if changed:
                self._save()

    def _remove_grants(self, *, owner, session=None, project=None):
        for gid, item in list(self.grants.items()):
            if item.get("owner") != owner:
                continue
            if session is not None and item.get("session") != session:
                continue
            if project is not None and item.get("project") != project:
                continue
            self.grants.pop(gid, None)

    def add_grant(self, owner, session, project, op, action, family, path_prefix="", label="", exact=False):
        """Create a project-bound grant for a low-risk operation family."""
        with self.lock:
            gid = "grt_" + secrets.token_hex(8)
            item = {
                "id": gid,
                "owner": owner,
                "session": session or "",
                "project": project,
                "op": op,
                "action": action or "",
                "family": family,
                "path_prefix": path_prefix,
                "exact": bool(exact),
                "label": label,
                "created": _now(),
            }
            self.grants[gid] = item
            self._save()
            return dict(item)

    def match_grant(self, owner, project, op, action, paths):
        """Return a matching narrow grant, or None. Callers must still prove low risk."""
        with self.lock:
            for item in self.grants.values():
                if item.get("owner") != owner or item.get("project") != project:
                    continue
                if item.get("op") != op or item.get("action", "") != (action or ""):
                    continue
                prefix = item.get("path_prefix") or ""
                if prefix and paths:
                    try:
                        if item.get("exact"):
                            norm = lambda x: os.path.normcase(os.path.abspath(str(x)))
                            if not all(norm(p) == prefix for p in paths):
                                continue
                        else:
                            base = prefix if prefix.endswith(os.sep) else prefix + os.sep
                            if not all(os.path.normcase(os.path.abspath(str(p))).startswith(base) for p in paths):
                                continue
                    except (TypeError, ValueError):
                        continue
                elif prefix:
                    continue
                return dict(item)
        return None

    def revoke_grant(self, owner, grant_id):
        with self.lock:
            item = self.grants.get(grant_id)
            if not item or item.get("owner") != owner:
                raise Problem("授权规则不存在或不属于当前连接。")
            self.grants.pop(grant_id)
            self._save()
            return item

    def grants_for(self, owner=None):
        with self.lock:
            return [dict(v) for v in self.grants.values()
                    if owner is None or v.get("owner") == owner]

    def clear_grants(self, owner, project=None):
        with self.lock:
            self._remove_grants(owner=owner, project=project)
            self._save()
