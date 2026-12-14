"""Local web preview, Windows window capture, and bounded desktop helpers."""
from __future__ import annotations

import base64
import io
import os
import re
import threading
from pathlib import Path

from files import Problem
import cdp_preview


HERE = Path(__file__).absolute().parent
VENDOR = HERE.parent / "vendor"
_WINDOW_LOCK = threading.Lock()
MAX_STEPS = 12
SAFE_KEYS = {"Enter", "Escape", "Tab", "Space", "Backspace", "Delete", "ArrowUp",
             "ArrowDown", "ArrowLeft", "ArrowRight", "Home", "End", "PageUp", "PageDown"}


def _text(value, label, low, high, allow_empty=False):
    if not isinstance(value, str) or (not allow_empty and not value.strip()) or len(value) > high:
        raise Problem(f"{label}需要 {low} 至 {high} 个字符。")
    if any(ord(c) < 32 and c not in "\n\r\t" for c in value) or "\x00" in value:
        raise Problem(f"{label}包含控制字符。")
    return value


def normalize_web_steps(steps):
    if steps is None:
        return []
    if not isinstance(steps, list) or len(steps) > MAX_STEPS:
        raise Problem(f"Web 交互最多 {MAX_STEPS} 步。")
    clean = []
    for index, raw in enumerate(steps, 1):
        if not isinstance(raw, dict):
            raise Problem(f"第 {index} 步格式无效。")
        kind = raw.get("action")
        if kind in ("click", "fill", "press"):
            selector = _text(raw.get("selector"), f"第 {index} 步 selector", 1, 300)
            item = {"action": kind, "selector": selector}
            if kind == "fill":
                item["value"] = _text(raw.get("value"), f"第 {index} 步 value", 0, 2000, allow_empty=True)
            if kind == "press":
                key = raw.get("key")
                if key not in SAFE_KEYS:
                    raise Problem("press 仅支持方向键、Enter、Escape、Tab、Space、Backspace、Delete、Home、End、PageUp、PageDown。")
                item["key"] = key
        elif kind == "wait":
            ms = raw.get("milliseconds", 200)
            if type(ms) is not int or not 0 <= ms <= 1000:
                raise Problem("wait 毫秒数须在 0 到 1000 之间。")
            item = {"action": kind, "milliseconds": ms}
        elif kind == "expect_text":
            item = {"action": kind, "text": _text(raw.get("text"), "expect_text", 1, 300)}
            if raw.get("selector"):
                item["selector"] = _text(raw["selector"], "expect_text selector", 1, 300)
        else:
            raise Problem("Web 步骤仅支持 click、fill、press、wait、expect_text。")
        clean.append(item)
    return clean


def validate_preview(port, options=None):
    if type(port) is not int or not 1024 <= port <= 65535:
        raise Problem("请提供本机端口 1024 至 65535。")
    options = options if isinstance(options, dict) else {}
    if not set(options) <= {"port", "path", "steps", "full_page", "width", "height"}:
        raise Problem("Web 预览参数包含未知字段。")
    steps = normalize_web_steps(options.get("steps"))
    path = options.get("path", "/")
    if not isinstance(path, str) or len(path) > 500 or not path.startswith("/") or path.startswith("//"):
        raise Problem("预览 path 必须是以 / 开头的站内路径。")
    if any(ord(c) <= 32 or c in "\\\x7f" for c in path):
        raise Problem("预览 path 包含非法字符。")
    width, height = options.get("width", 1280), options.get("height", 720)
    if (type(width) is not int or type(height) is not int or not 320 <= width <= 1920
            or not 240 <= height <= 1200):
        raise Problem("预览视口尺寸无效。")
    full_page = options.get("full_page") is True
    return {"steps": steps, "path": path, "width": width, "height": height, "full_page": full_page}


def preview(port, options=None, authorized=None):
    options = options if isinstance(options, dict) else {}
    clean = validate_preview(port, options)
    rendered = cdp_preview.render(port, clean, authorized)
    png = rendered.pop("png")
    data, mime = png, "image/png"
    if len(data) > 730000:
        try:
            from PIL import Image
            with Image.open(io.BytesIO(png)) as image, io.BytesIO() as out:
                image.convert("RGB").save(out, "JPEG", quality=84, optimize=True)
                data, mime = out.getvalue(), "image/jpeg"
        except Exception:
            pass
    return {
        "mime": mime,
        "data": base64.b64encode(data).decode("ascii"),
        "messages": rendered["console_errors"],
        "console_messages": rendered["messages"],
        "console_errors": rendered["console_errors"],
        "page_errors": rendered["page_errors"],
        "failed_requests": rendered["failed_requests"],
        "http_errors": rendered["http_errors"],
        "blocked_external": rendered["blocked_external"],
        "http_status": rendered.get("status"),
        "final_url": rendered["final_url"],
        "title": rendered["title"],
        "viewport": {"width": clean["width"], "height": clean["height"]},
        "steps": len(clean["steps"]),
    }


def list_windows(query="", limit=40):
    from gemini_bridge.window_screenshot import enumerate_windows
    if query is not None and (not isinstance(query, str) or len(query) > 256
                              or any(ord(c) < 32 for c in query)):
        raise Problem("窗口搜索词无效。")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise Problem("窗口数量须在 1 到 100 之间。")
    return enumerate_windows(query=query or None, limit=limit)


def capture_window(title):
    title = _text(title, "窗口标题", 1, 512)
    from gemini_bridge.window_screenshot import capture_window as vendor_capture, find_window
    with _WINDOW_LOCK:
        identity = find_window(title)
        old = os.environ.get("PYTHONPATH")
        parts = [p for p in (str(VENDOR), old or "") if p]
        os.environ["PYTHONPATH"] = os.pathsep.join(parts)
        try:
            png = vendor_capture(title, identity)
        finally:
            if old is None:
                os.environ.pop("PYTHONPATH", None)
            else:
                os.environ["PYTHONPATH"] = old
    return {"mime": "image/png", "data": base64.b64encode(png).decode("ascii"),
            "title": title, "bytes": len(png)}


def reveal(path, kind=None):
    from gemini_bridge.path_reveal import reveal_windows
    target = Path(path)
    if kind not in ("file", "directory"):
        kind = "directory" if target.is_dir() else "file"
    reveal_windows(target, kind)
    return {"path": str(target), "kind": kind, "revealed": True}
