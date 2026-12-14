"""Optional Windows Tailscale Funnel entry using only the official CLI."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit


def find_cli():
    configured = os.environ.get("GEMINI_DESK_TAILSCALE_BIN", "").strip()
    candidates = [Path(configured)] if configured else []
    for key in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        if os.environ.get(key):
            candidates.append(Path(os.environ[key]) / "Tailscale" / "tailscale.exe")
    found = shutil.which("tailscale") or shutil.which("tailscale.exe")
    if found:
        candidates.append(Path(found))
    for path in candidates:
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    return None


def _run(exe, args, timeout=15):
    kwargs = {"capture_output": True, "timeout": timeout, "stdin": subprocess.DEVNULL,
              "encoding": "utf-8", "errors": "replace"}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return subprocess.run([str(exe), *args], **kwargs)


def _json(exe, args):
    res = _run(exe, [*args, "--json"])
    if res.returncode:
        raise ValueError("Tailscale CLI 返回错误。请确认 Tailscale 正在运行并已登录。")
    text = (res.stdout or "").strip()
    if not text:
        return {}
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) else {}
    except ValueError as exc:
        raise ValueError("Tailscale 返回了无法识别的状态。") from exc


def identity(exe):
    data = _json(exe, ["status"])
    peer = data.get("Self") or {}
    dns = peer.get("DNSName") if isinstance(peer, dict) else ""
    host = dns.rstrip(".").lower() if isinstance(dns, str) else ""
    if data.get("BackendState") != "Running" or not host.endswith(".ts.net"):
        raise ValueError("Tailscale 未在线，或尚未启用 MagicDNS / .ts.net 域名。")
    return host


def _state(config, host, proxy):
    authority = host + ":443"
    foreground = config.get("Foreground")
    if isinstance(foreground, dict):
        for session in foreground.values():
            if not isinstance(session, dict):
                continue
            if "443" in (session.get("TCP") or {}) or authority in (session.get("Web") or {}):
                return "conflict"
    tcp443 = (config.get("TCP") or {}).get("443")
    web = config.get("Web") or {}
    handlers = (web.get(authority) or {}).get("Handlers") or {}
    root = handlers.get("/")
    allow = (config.get("AllowFunnel") or {}).get(authority) is True
    if tcp443 is None and root is None and not allow:
        return "off"
    if tcp443 == {"HTTPS": True} and root == {"Proxy": proxy} and allow:
        return "on"
    return "conflict"


def funnel_state(exe, host, port):
    proxy = f"http://127.0.0.1:{port}"
    serve = _json(exe, ["serve", "status"])
    funnel = _json(exe, ["funnel", "status"])
    a, b = _state(serve, host, proxy), _state(funnel, host, proxy)
    if a == "off" and b == "off":
        return "off"
    if a == "on" and b == "on":
        return "on"
    return "conflict"


class FunnelGuard:
    def __init__(self, exe, host, port, stop):
        self.exe, self.host, self.port, self.stop = exe, host, port, stop
        self.failed = False
        self.closing = False
        self.thread = threading.Thread(target=self._watch, daemon=True)
        self.thread.start()

    def _watch(self):
        while not self.stop.wait(5):
            if self.closing:
                return
            try:
                if funnel_state(self.exe, self.host, self.port) != "on":
                    self.failed = True
                    return
            except Exception:
                self.failed = True
                return

    def poll(self):
        return 1 if self.failed else None

    def terminate(self):
        self.closing = True
        try:
            if funnel_state(self.exe, self.host, self.port) in ("on", "off"):
                _run(self.exe, ["funnel", "--bg", "--https=443", "off"], timeout=15)
        except Exception:
            pass

    def kill(self):
        self.terminate()

    def wait(self, timeout=None):
        self.thread.join(timeout)


def start(port, stop, expected_origin=""):
    exe = find_cli()
    if not exe:
        raise ValueError("未找到 Tailscale CLI。请安装官方客户端，或在 GEMINI_DESK_TAILSCALE_BIN 配置路径。")
    host = identity(exe)
    origin = "https://" + host
    if expected_origin:
        wanted = urlsplit(expected_origin).netloc.lower()
        if wanted != host:
            raise ValueError("配置的 Tailscale 域名与当前设备 MagicDNS 名称不一致。")
    state = funnel_state(exe, host, port)
    if state == "conflict":
        raise ValueError("443 端口已有其他 Tailscale Serve/Funnel 配置。请先在 Tailscale 中核对，不会自动覆盖。")
    if state == "off":
        proxy = f"http://127.0.0.1:{port}"
        try:
            _run(exe, ["funnel", "--bg", "--https=443", proxy], timeout=20)
        except subprocess.TimeoutExpired:
            pass
        if funnel_state(exe, host, port) != "on":
            raise ValueError("Tailscale 尚未应用 Funnel。请在 PowerShell 运行 tailscale funnel --bg --https=443 " + proxy + " 并完成授权，然后重试。")
    return origin, FunnelGuard(exe, host, port, stop)


def diagnostics(expected_origin="", port=8765):
    exe = find_cli()
    if not exe:
        return {"provider": "tailscale", "installed": False, "ready": False, "message": "未找到 Tailscale CLI。"}
    result = {"provider": "tailscale", "installed": True, "cli": str(exe), "ready": False,
              "host": "", "origin": expected_origin, "funnel": "unknown", "message": ""}
    try:
        host = identity(exe)
        result["host"] = host
        result["origin"] = "https://" + host
        state = funnel_state(exe, host, port)
        result["funnel"] = state
        if state == "on":
            result["ready"] = True
            result["message"] = "Tailscale Funnel 已指向本机端口。"
        elif state == "off":
            result["message"] = "Tailscale 已登录；Funnel 尚未开启。"
        else:
            result["message"] = "443 端口存在其他 Serve/Funnel 配置，未覆盖。"
    except Exception as exc:
        result["message"] = str(exc)[:240]
    return result
