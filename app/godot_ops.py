"""Windows Godot project controls: explicit window targets, input, capture and receipts."""
from __future__ import annotations

import base64
import contextlib
import io
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from files import Problem


KEYS = {"up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "confirm": 0x5A,
        "cancel": 0x58, "menu": 0x1B, "space": 0x20, "tab": 0x09}


def _trusted_godot():
    configured = os.environ.get("GEMINI_DESK_GODOT_BIN", "").strip()
    candidates = []
    if configured:
        candidates.append(Path(configured))
    for name in ("godot.exe", "godot4.exe", "godot", "godot4"):
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
    for base in (Path(os.environ.get("LOCALAPPDATA", "")) / "Programs",
                 Path(os.environ.get("ProgramFiles", "")) / "Godot"):
        try:
            if base.is_dir():
                candidates.extend(sorted(base.glob("*[Gg]odot*.exe"))[:12])
        except OSError:
            pass
    for path in candidates:
        try:
            if path.is_file() and path.stat().st_size > 0:
                return path.absolute()
        except OSError:
            continue
    return None


def status(project_root=None):
    exe = _trusted_godot()
    version = ""
    error = ""
    if exe:
        try:
            kwargs = {"capture_output": True, "text": True, "timeout": 6, "encoding": "utf-8", "errors": "replace"}
            if os.name == "nt":
                kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
            res = subprocess.run([str(exe), "--version"], **kwargs)
            version = (res.stdout or res.stderr).strip().splitlines()[0][:120] if (res.stdout or res.stderr).strip() else ""
        except Exception as exc:
            error = type(exc).__name__
    project_file = Path(project_root) / "project.godot" if project_root else None
    return {
        "installed": bool(exe),
        "executable": str(exe) if exe else None,
        "version": version,
        "version_error": error,
        "project_ready": bool(project_file and project_file.is_file()),
        "project_file": str(project_file) if project_file else None,
        "truth": "运行时会真实启动本机 Godot；不会把 Linux/Xvfb 能力标为 Windows 已支持。",
    }


def launch_options(project_root, payload):
    if not isinstance(payload, dict):
        raise Problem("Godot 参数应为对象。")
    allowed = {"action", "op", "project_dir", "executable", "timeout", "idempotency_key", "priority"}
    if not set(payload) <= allowed:
        raise Problem("Godot launch 参数包含未知字段。")
    exe = _trusted_godot()
    if not exe:
        raise Problem("未找到 Godot。请安装 Godot，或由本机设置 GEMINI_DESK_GODOT_BIN。")
    requested = payload.get("executable")
    if requested:
        try:
            requested_path = Path(requested).expanduser().resolve()
        except OSError:
            requested_path = None
        if requested_path != exe.resolve():
            raise Problem("只能启动本机已发现或经 GEMINI_DESK_GODOT_BIN 配置的可信 Godot。")
    project = Path(project_root)
    if not (project / "project.godot").is_file():
        raise Problem("项目根目录缺少 project.godot。")
    timeout = payload.get("timeout", 1800)
    if type(timeout) is not int or not 5 <= timeout <= 7200:
        raise Problem("Godot 任务超时须在 5 到 7200 秒之间。")
    priority = payload.get("priority", 0)
    if type(priority) is not int or not -1000 <= priority <= 1000:
        raise Problem("优先级无效。")
    key = payload.get("idempotency_key", "")
    if key and (not isinstance(key, str) or len(key) > 120 or any(ord(c) < 32 for c in key)):
        raise Problem("幂等键无效。")
    return {
        "kind": "godot",
        "argv": [str(exe), "--path", str(project)],
        "cwd": str(project),
        "timeout": timeout,
        "priority": priority,
        "idempotency_key": key,
        "executable": str(exe),
        "project_dir": str(project),
    }


def normalize_steps(steps, max_steps=32):
    if not isinstance(steps, list) or not 1 <= len(steps) <= max_steps:
        raise Problem(f"请提供 1 至 {max_steps} 个按键步骤。")
    out = []
    keys = 0
    millis = 0
    allowed = set(KEYS) | {"wait"}
    for raw in steps:
        if not isinstance(raw, dict) or raw.get("action") not in allowed:
            raise Problem("按键步骤仅支持方向键、confirm、cancel、menu、space、tab、wait。")
        repeat = raw.get("repeat", 1)
        hold = raw.get("hold_ms", 85)
        after = raw.get("after_ms", 200)
        if type(repeat) is not int or not 1 <= repeat <= 20:
            raise Problem("repeat 须在 1 到 20 之间。")
        if type(hold) is not int or not 35 <= hold <= 2000:
            raise Problem("hold_ms 须在 35 到 2000 之间。")
        if type(after) is not int or not 0 <= after <= 5000:
            raise Problem("after_ms 须在 0 到 5000 之间。")
        if raw["action"] != "wait":
            keys += repeat
        millis += repeat * (after + (0 if raw["action"] == "wait" else hold))
        out.append({"action": raw["action"], "repeat": repeat, "hold_ms": hold, "after_ms": after})
    if keys > 40 or millis > 25000:
        raise Problem("单次输入最多 40 次按键和 25 秒；请拆分成多次调用。")
    return out, keys, millis


def _window(title):
    from gemini_bridge.window_screenshot import find_window
    title = (title or "").strip()
    if not title or len(title) > 512 or any(ord(c) < 32 for c in title):
        raise Problem("请提供目标窗口的精确标题。")
    identity = find_window(title)
    return title, identity


def _activate(title, identity):
    import win32con
    import win32gui
    import win32api
    import win32process
    hwnd = int(identity[0])
    try:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        pass
    time.sleep(0.12)
    if win32gui.GetForegroundWindow() != hwnd:
        fg = win32gui.GetForegroundWindow()
        fg_tid = win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
        target_tid = win32process.GetWindowThreadProcessId(hwnd)[0]
        current_tid = win32api.GetCurrentThreadId()
        attached = []
        try:
            for tid in (fg_tid, target_tid):
                if tid and tid != current_tid:
                    try:
                        win32process.AttachThreadInput(current_tid, tid, True)
                        attached.append(tid)
                    except Exception:
                        continue
            win32gui.BringWindowToTop(hwnd)
            try:
                win32gui.SetForegroundWindow(hwnd)
            except Exception:
                pass
            try:
                win32gui.SetFocus(hwnd)
            except Exception:
                pass
            time.sleep(0.12)
        finally:
            for tid in attached:
                try:
                    win32process.AttachThreadInput(current_tid, tid, False)
                except Exception:
                    pass
    if not win32gui.IsWindow(hwnd) or win32gui.GetWindowText(hwnd) != title:
        raise Problem("目标窗口在输入前已关闭或标题改变。")
    return hwnd, win32gui.GetForegroundWindow() == hwnd


def send_input(title, steps):
    clean, keys, millis = normalize_steps(steps)
    title, identity = _window(title)
    hwnd, foreground = _activate(title, identity)
    import win32con
    import win32gui
    sent = 0
    for step in clean:
        for _ in range(step["repeat"]):
            if not win32gui.IsWindow(hwnd) or win32gui.GetWindowText(hwnd) != title:
                raise Problem("目标窗口已关闭或标题改变，已停止后续输入。")
            if step["action"] != "wait":
                vk = KEYS[step["action"]]
                # Deliver only to the approved HWND. This avoids broadcasting a global
                # keyboard event to whichever window happens to own the foreground.
                win32gui.PostMessage(hwnd, win32con.WM_KEYDOWN, vk, 1)
                char = {"confirm": "z", "cancel": "x", "space": " ", "tab": "\t", "menu": "\x1b"}.get(step["action"])
                if char:
                    win32gui.PostMessage(hwnd, win32con.WM_CHAR, ord(char), 1)
                time.sleep(step["hold_ms"] / 1000)
                win32gui.PostMessage(hwnd, win32con.WM_KEYUP, vk, 0xC0000001)
                sent += 1
            time.sleep(step["after_ms"] / 1000)
    if not win32gui.IsWindow(hwnd):
        raise Problem("输入结束后目标窗口已关闭。")
    return {"window_title": title, "steps": len(clean), "keys_sent": keys,
            "elapsed_input_ms": millis, "target_hwnd": hwnd, "window_foreground": foreground,
            "delivery": "posted_to_explicit_window"}


def _capture_png(title, identity):
    from gemini_bridge.window_screenshot import _capture
    # The vendored helper emits two diagnostic lines intended for its CLI mode.
    with contextlib.redirect_stderr(io.StringIO()):
        return _capture(title, identity)


def record(title, seconds, fps, steps=None, max_width=720):
    if type(seconds) not in (int, float) or not 2 <= float(seconds) <= 5:
        raise Problem("短录屏时长须在 2 到 5 秒之间。")
    if type(fps) is not int or not 4 <= fps <= 15:
        raise Problem("短录屏帧率须在 4 到 15 之间。")
    clean, keys, _ = normalize_steps(steps) if steps else ([], 0, 0)
    title, identity = _window(title)
    hwnd, _ = _activate(title, identity)
    from PIL import Image, ImageDraw
    frames, stamps = [], []
    error = []
    input_result = {}

    def input_worker():
        try:
            if clean:
                input_result.update(send_input(title, clean))
        except Exception as exc:
            error.append(str(exc))

    worker = threading.Thread(target=input_worker, daemon=True)
    started = time.monotonic()
    worker.start()
    interval = 1.0 / fps
    deadline = started + float(seconds)
    next_at = started
    try:
        while time.monotonic() <= deadline and len(frames) < 80:
            now = time.monotonic()
            if now < next_at:
                time.sleep(min(next_at - now, 0.05))
                continue
            png = _capture_png(title, identity)
            with Image.open(io.BytesIO(png)) as raw:
                image = raw.convert("RGB")
                if max(image.size) > max_width:
                    image.thumbnail((max_width, max_width), Image.Resampling.LANCZOS)
                frames.append(image.copy())
                stamps.append(round((time.monotonic() - started) * 1000))
            next_at = max(next_at + interval, time.monotonic() + 0.02)
    finally:
        worker.join(timeout=max(0.2, deadline - time.monotonic() + 1))
    if error:
        raise Problem("录屏期间输入失败：" + error[0])
    if len(frames) < 2:
        raise Problem("没有采集到足够的窗口画面。")
    if frames[0].size != frames[-1].size:
        frames = [f for f in frames if f.size == frames[0].size]
    duration = max(35, int(round(sum(b - a for a, b in zip(stamps, stamps[1:])) / max(1, len(stamps) - 1))))
    out = io.BytesIO()
    frames[0].save(out, format="WEBP", save_all=True, append_images=frames[1:],
                   duration=duration, loop=0, quality=68, method=4)
    webp = out.getvalue()
    if len(webp) > 900000:
        smaller = []
        for frame in frames:
            copy = frame.copy()
            copy.thumbnail((480, 360), Image.Resampling.LANCZOS)
            smaller.append(copy)
        out = io.BytesIO()
        smaller[0].save(out, format="WEBP", save_all=True, append_images=smaller[1:],
                        duration=duration, loop=0, quality=58, method=4)
        webp = out.getvalue()
    # Contact sheet is useful when a client only decodes still images.
    picks = frames[:min(6, len(frames))]
    cell_w, cell_h = picks[0].size
    sheet = Image.new("RGB", (cell_w * 2, cell_h * ((len(picks) + 1) // 2)), "#121525")
    for index, frame in enumerate(picks):
        tile = frame.resize((cell_w, cell_h))
        draw = ImageDraw.Draw(tile)
        draw.rectangle((0, 0, 84, 18), fill="#121525")
        draw.text((4, 3), f"{stamps[index]} ms", fill="white")
        sheet.paste(tile, ((index % 2) * cell_w, (index // 2) * cell_h))
    sheet_out = io.BytesIO()
    sheet.save(sheet_out, format="JPEG", quality=82)
    return {"mime": "image/webp", "data": base64.b64encode(webp).decode("ascii"),
            "sheet_mime": "image/jpeg", "sheet_data": base64.b64encode(sheet_out.getvalue()).decode("ascii"),
            "frames": len(frames), "timestamps_ms": stamps, "duration_ms": stamps[-1],
            "requested_fps": fps, "window_title": title, "input": input_result or None,
            "bytes": len(webp), "note": "Windows 单窗口采集；不是桌面全屏录屏。"}
