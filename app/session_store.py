"""Persistent per-chat sessions and scoped low-risk approvals."""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
from contextlib import contextmanager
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
        self.required = set()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                if isinstance(raw.get("sessions"), dict):
                    self.sessions = raw["sessions"]
                if isinstance(raw.get("grants"), dict):
                    self.grants = raw["grants"]
                if isinstance(raw.get("required"), list):
                    self.required = {x for x in raw["required"] if isinstance(x, str) and x}
        except (OSError, ValueError, TypeError):
            pass

    def _save(self):
        data = json.dumps({"sessions": self.sessions, "grants": self.grants, "required": sorted(self.required)},
                          ensure_ascii=False, indent=2)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(data, encoding="utf-8")
        tmp.replace(self.path)

    @contextmanager
    def _edit(self):
        # Records are replaced, not changed in place. An unsuccessful save must
        # not leave a new permission active in memory or a stale one on disk.
        with self.lock:
            before = self.sessions.copy(), self.grants.copy(), self.required.copy()
            try:
                yield
                self._save()
            except Exception:
                self.sessions, self.grants, self.required = before
                raise

    def requires_id(self, owner):
        with self.lock:
            return owner in self.required

    def _can_grant(self, owner, session):
        if not session:
            return owner not in self.required
        current = self.sessions.get(session)
        return bool(current and current.get("owner") == owner
                    and current.get("mode") in ("inherit", "read")
                    and (owner not in self.required or current.get("scope_root")))

    def require_id(self, owner, enabled):
        if not owner or type(enabled) is not bool:
            raise Problem("连接或会话设置无效。")
        with self._edit():
            if enabled:
                self.required.add(owner)
                for gid, item in list(self.grants.items()):
                    if item.get("owner") == owner and not self._can_grant(owner, item.get("session")):
                        del self.grants[gid]
            else:
                self.required.discard(owner)

    def _owned(self, owner, session_id):
        if not isinstance(session_id, str) or not session_id:
            raise Problem("会话编号无效。")
        item = self.sessions.get(session_id)
        if not item or item.get("owner") != owner:
            raise Problem("会话不存在、已失效或不属于当前连接。")
        return item

    def open(self, owner, title=""):
        if not owner:
            raise Problem("未授权。")
        if not isinstance(title, str):
            raise Problem("会话标题需要文本。")
        title = (title or "").strip()
        if len(title) > 80 or any(ord(c) < 32 for c in title):
            raise Problem("会话标题需要 0 至 80 个可见字符。")
        with self._edit():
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
        allowed = {"title", "mode", "scope_root", "scope_kind", "scope_identity", "resume_mode"}
        if not set(changes) <= allowed:
            raise Problem("会话字段无效。")
        with self._edit():
            item = self._owned(owner, session_id).copy()
            if "title" in changes:
                value = changes["title"]
                if (not isinstance(value, str) or not value.strip() or len(value.strip()) > 80
                        or any(ord(c) < 32 for c in value.strip())):
                    raise Problem("会话标题需要 1 至 80 个可见字符。")
                changes["title"] = value.strip()
            if "mode" in changes and changes["mode"] not in SESSION_MODES:
                raise Problem("会话权限只能是继承、只读、逐次询问或暂停。")
            if "scope_root" in changes or changes.get("mode") in ("ask", "pause"):
                self._remove_grants(owner=owner, session=session_id)
            item.update(changes)
            item["updated"] = _now()
            self.sessions[session_id] = item
            return dict(item)

    def remove(self, owner, session_id):
        with self._edit():
            self._owned(owner, session_id)
            item = self.sessions.pop(session_id)
            self._remove_grants(owner=owner, session=session_id)
            return item

    def remove_owner(self, owner):
        with self._edit():
            self.required.discard(owner)
            for sid, item in list(self.sessions.items()):
                if item.get("owner") == owner:
                    self.sessions.pop(sid, None)
            self._remove_grants(owner=owner)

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
        with self._edit():
            if not self._can_grant(owner, session):
                raise Problem("该会话不允许同类授权。")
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
            return dict(item)

    def match_grant(self, owner, project, op, action, paths, *, session=""):
        """Return a matching narrow grant, or None. Callers must still prove low risk."""
        with self.lock:
            if not self._can_grant(owner, session):
                return None
            for item in self.grants.values():
                if (item.get("owner") != owner or item.get("project") != project
                        or item.get("session", "") != session):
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
        with self._edit():
            item = self.grants.get(grant_id)
            if not item or item.get("owner") != owner:
                raise Problem("授权规则不存在或不属于当前连接。")
            self.grants.pop(grant_id)
            return item

    def grants_for(self, owner=None):
        with self.lock:
            return [dict(v) for v in self.grants.values()
                    if owner is None or v.get("owner") == owner]

    def clear_grants(self, owner, project=None):
        with self._edit():
            self._remove_grants(owner=owner, project=project)
