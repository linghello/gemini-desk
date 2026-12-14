"""Select the public MCP origin from local settings."""
import re
import json
from pathlib import Path
from urllib.parse import urlsplit
from vault import STATE
from gemini_bridge.settings import write_json

CONFIG = STATE / "endpoint.json"
DEFAULT_PORT = 8765
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")

def validate(mode, domain="", port=DEFAULT_PORT):
    if mode == "auto":
        return {"mode": "auto", "origin": "", "port": 0}
    if mode not in ("ngrok", "proxy", "tailscale"):
        raise ValueError("未知连接方式。")
    if mode == "tailscale":
        local_port = int(port)
        if not 1024 <= local_port <= 65535:
            raise ValueError("本机端口须在 1024 到 65535 之间。")
        value = (domain or "").strip()
        if not value:
            return {"mode": "tailscale", "origin": "", "port": local_port}
        address = urlsplit(value if "://" in value else "https://" + value)
        host = address.netloc.lower()
        labels = host.split(".")
        if (address.scheme != "https" or address.path not in ("", "/") or address.query or address.fragment
                or len(host) > 253 or len(labels) < 3 or not host.endswith(".ts.net")
                or not all(LABEL.fullmatch(label) for label in labels)):
            raise ValueError("Tailscale 域名必须是设备的 MagicDNS 名称，例如 desk.tailnet.ts.net。")
        return {"mode": "tailscale", "origin": "https://" + host, "port": local_port}
    value = domain.strip()
    address = urlsplit(value if "://" in value else "https://" + value)
    host = address.netloc.lower()
    labels = host.split(".")
    if (address.scheme != "https" or address.path not in ("", "/") or
        address.query or address.fragment or len(host) > 253 or len(labels) < 2 or
        not all(LABEL.fullmatch(label) for label in labels) or labels[-1].isdigit()):
        raise ValueError("请输入 HTTPS 域名，不带端口或路径。国际化域名请填写 Punycode。")
    if mode == "proxy":
        port = int(port)
        if not 1024 <= port <= 65535:
            raise ValueError("本机端口须在 1024 到 65535 之间。")
    return {"mode": mode, "origin": "https://" + host, "port": port if mode == "proxy" else 0}

def load():
    try:
        data = json.loads(CONFIG.read_text(encoding="utf8"))
    except FileNotFoundError:
        return validate("auto")
    return validate(data["mode"], data.get("origin", ""), data.get("port", DEFAULT_PORT))

def save(mode, domain, port):
    data = validate(mode, domain, port)
    STATE.mkdir(parents=True, exist_ok=True)
    write_json(CONFIG, data)
