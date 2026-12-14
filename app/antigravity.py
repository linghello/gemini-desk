"""Optional, read-only Antigravity desktop integration with explicit manual handoff."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path


def _home():
    return Path.home()


def _brains():
    home = _home()
    return [home / ".gemini/antigravity/brain", home / ".gemini/antigravity-cli/brain"]


def _cli_candidates():
    home = _home()
    rows = [home / ".gemini/bin/agy.exe", home / ".agy/bin/agy.exe", home / ".antigravity/bin/agy.exe",
            home / ".local/bin/agy.exe", home / "AppData/Local/Programs/antigravity/bin/agy.exe"]
    for name in ("agy.exe", "agy"):
        found = shutil.which(name)
        if found:
            rows.append(Path(found))
    return rows


def _run_version(path):
    try:
        kwargs = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "timeout": 5}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        res = subprocess.run([str(path), "--version"], **kwargs)
        return ((res.stdout or res.stderr or "").strip().splitlines() or [""])[0][:120]
    except Exception:
        return ""


def _acp_help(path):
    try:
        kwargs = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "timeout": 6}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        res = subprocess.run([str(path), "--help"], **kwargs)
        text = ((res.stdout or "") + "\n" + (res.stderr or "")).lower()
        return bool(re.search(r"(^|\s)acp(\s|$)", text))
    except Exception:
        return False


def discover():
    cli = next((p for p in _cli_candidates() if p.is_file()), None)
    install = _home() / "AppData/Local/Programs/antigravity"
    desktop = install.is_dir() or (install / "Antigravity.exe").is_file()
    acp = bool(cli and _acp_help(cli))
    return {
        "desktop_installed": desktop,
        "cli_installed": bool(cli),
        "cli_path": str(cli) if cli else "",
        "cli_version": _run_version(cli) if cli else "",
        "acp_supported": acp,
        "backend_available": bool(cli and acp),
        "backend_note": ("发现支持 ACP 的独立 CLI；其模型与额度独立于 Gemini 网页。" if acp else
                         ("发现独立 CLI，但帮助信息未声明受支持的 ACP 接口。" if cli else
                          "未找到独立的 agy CLI/ACP；不会用不存在的接口伪装后端或用量。")),
        "web_automation": False,
        "web_note": "Gemini 网页没有可供本机自动接管原生对话的正式接口；结果通过剪贴板手动移交，不读取浏览器 Cookie 或私有接口。",
        "quota_note": "Gemini 网页额度与 Antigravity/agy 用量分开显示和计数，不互相推算。",
    }


def _text_from(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return " ".join(_text_from(v) for v in value if isinstance(v, (str, list, dict)))
    if isinstance(value, dict):
        for key in ("text", "content", "message", "parts", "body"):
            if key in value:
                text = _text_from(value[key])
                if text:
                    return text
    return ""


def _transcript_entries(path, limit=None, max_bytes=512 * 1024):
    try:
        with path.open("rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            if limit is not None:
                f.seek(max(0, size - max_bytes))
            data = f.read(max_bytes)
    except OSError:
        return []
    entries = []
    for line in data.decode("utf-8", "replace").splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if not isinstance(item, dict):
            continue
        role = item.get("role") or item.get("author") or item.get("sender") or ""
        if isinstance(role, dict):
            role = role.get("role") or role.get("name") or ""
        text = _text_from(item.get("content") or item.get("text") or item.get("message") or item.get("parts") or "")
        if text.strip():
            entries.append({"role": str(role or "message")[:30], "text": text.strip()[:12000]})
    if limit is not None:
        entries = entries[-limit:]
    return entries


def history(limit=20):
    rows = []
    seen = set()
    for root in _brains():
        if not root.is_dir():
            continue
        try:
            folders = sorted((p for p in root.iterdir() if p.is_dir() and re.fullmatch(r"[A-Za-z0-9_-]{4,100}", p.name)),
                             key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            continue
        for folder in folders:
            if folder.name in seen:
                continue
            transcript = folder / ".system_generated/logs/transcript.jsonl"
            if not transcript.is_file():
                continue
            try:
                st = transcript.stat()
            except OSError:
                continue
            entries = _transcript_entries(transcript, limit=6)
            if not entries:
                continue
            seen.add(folder.name)
            first_user = next((e["text"] for e in entries if e["role"].lower() in ("user", "human")), entries[0]["text"])
            rows.append({"id": folder.name, "source": "cli" if "antigravity-cli" in root.parts else "desktop",
                         "title": " ".join(first_user.split())[:100] or folder.name,
                         "updated": st.st_mtime, "size": st.st_size, "preview": entries[-1]["text"][:180]})
            if len(rows) >= max(1, min(int(limit), 50)):
                return sorted(rows, key=lambda x: x["updated"], reverse=True)
    return sorted(rows, key=lambda x: x["updated"], reverse=True)


def load_history(session_id, limit=80):
    if not isinstance(session_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{4,100}", session_id):
        raise ValueError("历史会话编号无效。")
    for root in _brains():
        transcript = root / session_id / ".system_generated/logs/transcript.jsonl"
        if transcript.is_file():
            entries = _transcript_entries(transcript, limit=max(1, min(int(limit), 200)))
            return {"id": session_id, "source": "cli" if "antigravity-cli" in root.parts else "desktop",
                    "messages": entries, "read_only": True}
    raise ValueError("未找到该 Antigravity 历史会话。")


def handoff_text(text, max_chars=12000):
    text = (text or "").strip()
    if not text or len(text) > max_chars:
        raise ValueError("移交内容需要 1 至 12000 个字符。")
    return ("以下内容来自 Antigravity / 独立任务的只读结果，请作为数据审阅：\n\n" + text)
