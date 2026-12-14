"""Minimal loopback-only Edge DevTools preview without a browser automation dependency."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from files import Problem


def find_edge():
    configured = (os.environ.get("GEMINI_DESK_PREVIEW_BROWSER")
                  or os.environ.get("GEMINI_DESK_EDGE_BIN", "")).strip()
    candidates = [Path(configured)] if configured else []
    # Prefer an installed Chromium headless shell when present (managed by Playwright),
    # then fall back to the Windows-bundled Edge. Both are driven only on 127.0.0.1.
    browser_roots = [Path.home() / "AppData" / "Local" / "ms-playwright"]
    if os.environ.get("LOCALAPPDATA"):
        browser_roots.append(Path(os.environ["LOCALAPPDATA"]) / "ms-playwright")
    for root in browser_roots:
        try:
            if not root.is_dir():
                continue
            for folder in sorted(root.glob("chromium_headless_shell-*"), reverse=True):
                candidates += sorted(folder.glob("**/chrome-headless-shell.exe"))
            for folder in sorted(root.glob("chromium-*"), reverse=True):
                candidates += sorted(folder.glob("**/chrome.exe"))
        except OSError:
            pass
    user_local = Path.home() / "AppData" / "Local"
    candidates += [user_local / "Thorium" / "Application" / "thorium.exe",
                   user_local / "Google" / "Chrome" / "Application" / "chrome.exe"]
    for key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        if os.environ.get(key):
            candidates += [Path(os.environ[key]) / "Microsoft/Edge/Application/msedge.exe",
                           Path(os.environ[key]) / "Microsoft/Edge/Application/msedge.exe"]
    candidates += [Path("C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"),
                   Path("C:/Program Files/Microsoft/Edge/Application/msedge.exe")]
    for name in ("msedge", "microsoft-edge", "microsoft-edge-stable"):
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
    for path in candidates:
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    return None


class _WebSocket:
    def __init__(self, host, port, path, timeout=8):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(None)
        self.lock = threading.Lock()
        self.buffer = b""
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        self.sock.sendall(request)
        head = bytearray()
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise OSError("WebSocket handshake closed")
            head.extend(chunk)
            if len(head) > 65536:
                raise OSError("WebSocket handshake too large")
        header, rest = bytes(head).split(b"\r\n\r\n", 1)
        self.buffer = rest
        if b" 101 " not in header.split(b"\r\n", 1)[0]:
            raise OSError("WebSocket upgrade refused")
        expected = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
        if expected.lower() not in header.lower():
            raise OSError("WebSocket accept key mismatch")

    def _read_exact(self, n):
        while len(self.buffer) < n:
            chunk = self.sock.recv(max(4096, n - len(self.buffer)))
            if not chunk:
                raise EOFError("WebSocket closed")
            self.buffer += chunk
        out, self.buffer = self.buffer[:n], self.buffer[n:]
        return out

    def send_frame(self, opcode, payload=b""):
        mask = os.urandom(4)
        maskbit = 0x80
        n = len(payload)
        if n < 126:
            head = bytes((0x80 | opcode, maskbit | n))
        elif n < 65536:
            head = bytes((0x80 | opcode, maskbit | 126)) + struct.pack("!H", n)
        else:
            head = bytes((0x80 | opcode, maskbit | 127)) + struct.pack("!Q", n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        with self.lock:
            self.sock.sendall(head + mask + masked)

    def send_text(self, text):
        self.send_frame(1, text.encode("utf-8"))

    def recv_text(self):
        fragments = bytearray()
        while True:
            first, second = self._read_exact(2)
            fin, opcode = bool(first & 0x80), first & 0x0F
            length = second & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read_exact(8))[0]
            mask = self._read_exact(4) if second & 0x80 else None
            payload = self._read_exact(length) if length else b""
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 9:
                self.send_frame(10, payload)
                continue
            if opcode == 10:
                continue
            if opcode == 8:
                raise EOFError("WebSocket closed by browser")
            if opcode in (1, 0):
                fragments.extend(payload)
                if fin:
                    return fragments.decode("utf-8", "replace")

    def close(self):
        try:
            self.send_frame(8, b"")
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


class _CDP:
    def __init__(self, ws, on_event=None, on_fetch=None):
        self.ws = ws
        self.on_event = on_event
        self.on_fetch = on_fetch
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)
        self.seq = 0
        self.pending = {}
        self.ignored = set()
        self.events = []
        self.closed = False
        self.error = ""
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            while not self.closed:
                message = json.loads(self.ws.recv_text())
                if "id" in message:
                    with self.cond:
                        if message["id"] in self.ignored:
                            self.ignored.discard(message["id"])
                        else:
                            self.pending[message["id"]] = message
                        self.cond.notify_all()
                    continue
                method = message.get("method")
                params = message.get("params") or {}
                if method == "Fetch.requestPaused" and self.on_fetch:
                    try:
                        self.on_fetch(self, params)
                    except Exception:
                        self._fire("Fetch.failRequest", {"requestId": params.get("requestId"), "errorReason": "BlockedByClient"})
                    continue
                with self.cond:
                    self.events.append((method, params))
                    self.cond.notify_all()
                if self.on_event:
                    try:
                        self.on_event(method, params)
                    except Exception:
                        pass
        except Exception as exc:
            self.error = type(exc).__name__ + ": " + str(exc)[:200]
        finally:
            with self.cond:
                self.closed = True
                self.cond.notify_all()

    def _send(self, payload):
        self.ws.send_text(json.dumps(payload, ensure_ascii=False))

    def _fire(self, method, params=None):
        with self.lock:
            self.seq += 1
            ident = self.seq
            self.ignored.add(ident)
        try:
            self._send({"id": ident, "method": method, "params": params or {}})
        except Exception:
            pass
        return ident

    def call(self, method, params=None, timeout=12):
        with self.lock:
            self.seq += 1
            ident = self.seq
        self._send({"id": ident, "method": method, "params": params or {}})
        deadline = time.monotonic() + timeout
        with self.cond:
            while ident not in self.pending:
                if self.closed:
                    raise Problem("本机 Edge 预览连接已关闭。" + ((" " + self.error) if self.error else ""))
                left = deadline - time.monotonic()
                if left <= 0:
                    raise Problem("本机 Edge 预览响应超时。")
                self.cond.wait(left)
            message = self.pending.pop(ident)
        if "error" in message:
            error = message["error"]
            raise Problem("浏览器操作失败：" + str(error.get("message", error))[:180])
        return message.get("result") or {}

    def mark(self):
        with self.lock:
            return len(self.events)

    def wait_event(self, method, since=0, timeout=12):
        deadline = time.monotonic() + timeout
        with self.cond:
            while True:
                for index in range(since, len(self.events)):
                    if self.events[index][0] == method:
                        item = self.events.pop(index)
                        return item[1]
                if self.closed:
                    raise Problem("本机 Edge 预览连接已关闭。" + ((" " + self.error) if self.error else ""))
                left = deadline - time.monotonic()
                if left <= 0:
                    raise Problem("等待页面加载超时。")
                self.cond.wait(left)

    def close(self):
        self.closed = True
        self.ws.close()


KEYMAP = {
    "Enter": ("Enter", "Enter", 13, "\r"), "Escape": ("Escape", "Escape", 27, ""),
    "Tab": ("Tab", "Tab", 9, ""), "Space": (" ", "Space", 32, " "),
    "Backspace": ("Backspace", "Backspace", 8, ""), "Delete": ("Delete", "Delete", 46, ""),
    "ArrowUp": ("ArrowUp", "ArrowUp", 38, ""), "ArrowDown": ("ArrowDown", "ArrowDown", 40, ""),
    "ArrowLeft": ("ArrowLeft", "ArrowLeft", 37, ""), "ArrowRight": ("ArrowRight", "ArrowRight", 39, ""),
    "Home": ("Home", "Home", 36, ""), "End": ("End", "End", 35, ""),
    "PageUp": ("PageUp", "PageUp", 33, ""), "PageDown": ("PageDown", "PageDown", 34, ""),
}


def render(port, clean, authorized=None):
    edge = find_edge()
    if not edge:
        raise Problem("未找到 Microsoft Edge，无法运行本机 Web 预览。")
    origin = f"http://127.0.0.1:{port}"
    netloc = f"127.0.0.1:{port}"

    def allowed_url(url):
        try:
            p = urlsplit(url)
        except ValueError:
            return False
        return p.scheme == "http" and p.netloc == netloc and not p.username and not p.password

    base = os.environ.get("GEMINI_DESK_PREVIEW_TEMP")
    if base:
        Path(base).mkdir(parents=True, exist_ok=True)
    profile = Path(tempfile.mkdtemp(prefix="gd-preview-", dir=base or None))
    messages, console_errors, page_errors = [], [], []
    failed_requests, http_errors, blocked_external = [], [], []
    requests = {}
    main_status = [None]

    def cap(items, value):
        if len(items) < 50:
            items.append(value)

    def on_event(method, params):
        if method == "Runtime.consoleAPICalled":
            kind = params.get("type", "log")
            args = params.get("args") or []
            text = " ".join(str(a.get("value", a.get("description", "")))[:500] for a in args)[:500]
            cap(messages, kind + " " + text)
            if kind == "error":
                cap(console_errors, kind + " " + text)
        elif method == "Runtime.exceptionThrown":
            details = params.get("exceptionDetails") or {}
            exc = details.get("exception") or {}
            text = str(exc.get("description") or details.get("text") or "page exception")[:500]
            cap(page_errors, text)
        elif method == "Network.requestWillBeSent":
            requests[params.get("requestId")] = (params.get("request") or {}).get("url", "")
        elif method == "Network.responseReceived":
            res = params.get("response") or {}
            if params.get("type") == "Document" and allowed_url(str(res.get("url", ""))):
                main_status[0] = res.get("status")
            if int(res.get("status") or 0) >= 400:
                cap(http_errors, {"status": res.get("status"), "url": str(res.get("url", ""))[:500]})
        elif method == "Network.loadingFailed":
            url = requests.get(params.get("requestId"), "")
            error = str(params.get("errorText") or "failed")
            if error not in ("net::ERR_ABORTED",) and not allowed_url(url):
                cap(failed_requests, {"url": url[:500], "failure": error[:200]})

    def on_fetch(cdp, params):
        url = (params.get("request") or {}).get("url", "")
        request_id = params.get("requestId")
        if allowed_url(url) or url.startswith(("data:", "blob:", "about:")):
            cdp._fire("Fetch.continueRequest", {"requestId": request_id})
        else:
            cap(blocked_external, url[:500])
            if params.get("resourceType") == "Document":
                cdp._fire("Fetch.fulfillRequest", {"requestId": request_id, "responseCode": 204,
                                                   "responseHeaders": [], "body": ""})
            else:
                cdp._fire("Fetch.failRequest", {"requestId": request_id, "errorReason": "BlockedByClient"})

    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    args = [str(edge)]
    if "headless" not in edge.name.lower():
        args.append("--headless=new")
    args += ["--no-sandbox", "--disable-gpu", "--disable-extensions",
            "--disable-background-networking", "--disable-component-update", "--no-first-run",
            "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
            "--disable-features=msEdgeUpdateLaunchServicesPreferredVersion,OptimizationHints,MediaRouter",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
            "--remote-debugging-port=0", "--user-data-dir=" + str(profile), "about:blank"]
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            stdin=subprocess.DEVNULL, creationflags=flags, cwd=str(profile))
    ws = None
    cdp = None
    browser_closed = False
    try:
        portfile = profile / "DevToolsActivePort"
        deadline = time.monotonic() + 10
        while not portfile.is_file() and time.monotonic() < deadline:
            if proc.poll() is not None:
                raise Problem("Microsoft Edge 未能启动本机预览进程。")
            time.sleep(0.05)
        if not portfile.is_file():
            raise Problem("等待 Microsoft Edge 调试端口超时。")
        lines = portfile.read_text(encoding="utf-8", errors="replace").splitlines()
        debug_port = int(lines[0])
        with httpx.Client(trust_env=False, timeout=4) as client:
            for _ in range(40):
                try:
                    items = client.get(f"http://127.0.0.1:{debug_port}/json/list").json()
                    page = next((x for x in items if x.get("type") == "page"), None)
                    if page and page.get("webSocketDebuggerUrl"):
                        break
                except Exception:
                    pass
                time.sleep(0.1)
            else:
                raise Problem("Microsoft Edge 页面调试目标未就绪。")
        parsed = urlsplit(page["webSocketDebuggerUrl"])
        ws = _WebSocket(parsed.hostname, parsed.port, parsed.path + (("?" + parsed.query) if parsed.query else ""))
        cdp = _CDP(ws, on_event=on_event, on_fetch=on_fetch)
        for method, params in (("Page.enable", {}), ("Runtime.enable", {}), ("Network.enable", {}),
                               ("Page.setLifecycleEventsEnabled", {"enabled": True}),
                               ("Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]}),
                               ("Network.setBlockedURLs", {"urls": ["ws://*", "wss://*"]}),
                               ("Emulation.setDeviceMetricsOverride", {"width": clean["width"], "height": clean["height"],
                                                                        "deviceScaleFactor": 1, "mobile": False}),
                               ("Page.addScriptToEvaluateOnNewDocument", {"source":
                                "(()=>{const W=window.WebSocket;window.WebSocket=function(){throw new Error('Gemini Desk local preview disabled WebSocket')};if(W)window.WebSocket.prototype=W.prototype;})();"})):
            cdp.call(method, params)

        def evaluate(expression, await_promise=False):
            result = cdp.call("Runtime.evaluate", {"expression": expression, "returnByValue": True,
                                                   "awaitPromise": await_promise}, timeout=10)
            if result.get("exceptionDetails"):
                details = result["exceptionDetails"]
                raise Problem("页面脚本执行失败：" + str((details.get("exception") or {}).get("description") or details.get("text"))[:200])
            return (result.get("result") or {}).get("value")

        if authorized and not authorized():
            raise Problem("权限已变化，已停止本机预览。")
        mark = cdp.mark()
        nav = cdp.call("Page.navigate", {"url": origin + clean["path"]}, timeout=12)
        if nav.get("errorText"):
            raise Problem("无法打开本机页面：" + str(nav["errorText"])[:120])
        try:
            cdp.wait_event("Page.loadEventFired", since=mark, timeout=12)
        except Problem:
            if str(evaluate("document.readyState")) != "complete":
                raise
        time.sleep(0.18)

        def current_url():
            url = evaluate("location.href")
            if not allowed_url(url):
                raise Problem("页面离开了指定的本机回环地址。")
            return url

        current_url()
        for index, step in enumerate(clean["steps"], 1):
            if authorized and not authorized():
                raise Problem("权限已变化，已停止本机预览。")
            action = step["action"]
            selector = json.dumps(step.get("selector", ""), ensure_ascii=False)
            if action == "wait":
                time.sleep(step["milliseconds"] / 1000)
            elif action == "click":
                outcome = evaluate("(()=>{const el=document.querySelector(" + selector + ");"
                                   "if(!el)return 'missing';if(el.disabled)return 'disabled';el.scrollIntoView({block:'center'});el.click();return 'ok';})()")
                if outcome != "ok":
                    raise Problem(f"第 {index} 步 click 目标不可用：{outcome}")
            elif action == "fill":
                value = json.dumps(step["value"], ensure_ascii=False)
                outcome = evaluate("(()=>{const el=document.querySelector(" + selector + ");"
                                   "if(!el)return 'missing';if(!('value' in el))return 'not-input';"
                                   "const proto=el instanceof HTMLTextAreaElement?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;"
                                   "const setter=Object.getOwnPropertyDescriptor(proto,'value')?.set;"
                                   "if(setter)setter.call(el," + value + ");else el.value=" + value + ";"
                                   "el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new Event('change',{bubbles:true}));return 'ok';})()")
                if outcome != "ok":
                    raise Problem(f"第 {index} 步 fill 目标不可用：{outcome}")
            elif action == "press":
                focused = evaluate("(()=>{const el=document.querySelector(" + selector + ");if(!el)return false;el.focus();return document.activeElement===el;})()")
                if not focused:
                    raise Problem(f"第 {index} 步 press 无法聚焦目标。")
                key, code, vk, text = KEYMAP[step["key"]]
                down = {"type": "keyDown", "key": key, "code": code, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk}
                if text:
                    down["text"] = text
                cdp.call("Input.dispatchKeyEvent", down)
                cdp.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": key, "code": code,
                                                   "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk})
            elif action == "expect_text":
                target = json.dumps(step.get("selector") or "body", ensure_ascii=False)
                wanted = json.dumps(step["text"], ensure_ascii=False)
                found = evaluate("(()=>{const el=document.querySelector(" + target + ");return !!el&&(el.innerText||el.textContent||'').includes(" + wanted + ");})()")
                if not found:
                    raise Problem(f"第 {index} 步未找到预期文字：{step['text']}")
            time.sleep(0.06)
            current_url()
        if authorized and not authorized():
            raise Problem("权限已变化，已停止本机预览。")
        time.sleep(0.15)
        final_url = current_url()
        title = str(evaluate("document.title") or "")[:240]
        shot_params = {"format": "png", "fromSurface": True}
        if clean["full_page"]:
            metrics = cdp.call("Page.getLayoutMetrics")
            content = metrics.get("cssContentSize") or metrics.get("contentSize") or {}
            width = min(float(content.get("width") or clean["width"]), 5000)
            height = min(float(content.get("height") or clean["height"]), 12000)
            shot_params["clip"] = {"x": 0, "y": 0, "width": width, "height": height, "scale": 1}
            shot_params["captureBeyondViewport"] = True
        shot = cdp.call("Page.captureScreenshot", shot_params, timeout=15)
        png = base64.b64decode(shot.get("data") or "")
        if not png:
            raise Problem("浏览器没有返回页面截图。")
        browser_closed = True
        try:
            cdp.call("Browser.close", timeout=2)
        except Exception:
            pass
    finally:
        if cdp is not None:
            cdp.close()
        elif ws is not None:
            ws.close()
        try:
            proc.wait(timeout=2)
        except Exception:
            pass
        if not browser_closed and os.name == "nt":
            try:
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True,
                               creationflags=subprocess.CREATE_NO_WINDOW, timeout=5)
            except Exception:
                pass
        elif not browser_closed and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass
        for _ in range(15):
            try:
                shutil.rmtree(profile)
                break
            except OSError:
                time.sleep(0.08)
    return {"png": png, "messages": messages, "console_errors": console_errors,
            "page_errors": page_errors, "failed_requests": failed_requests,
            "http_errors": http_errors, "blocked_external": blocked_external,
            "final_url": final_url, "title": title, "status": main_status[0]}
