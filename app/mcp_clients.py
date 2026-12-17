"""Local, opt-in exact OAuth redirect policy for additional remote MCP clients."""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

CONFIG_NAME = "mcp-clients.json"
CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback"
_CHATGPT = re.compile(
    r"https://chatgpt\.com/(?:connector_platform_oauth_redirect|connector/oauth/[A-Za-z0-9_-]{1,128})\Z",
    re.ASCII,
)
_HOSTNAME = re.compile(
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?\Z",
    re.ASCII,
)
_PATH = re.compile(r"(?:/[A-Za-z0-9._~-]+)+/?\Z", re.ASCII)


def _generic_callback(uri: str) -> bool:
    # Only locally entered exact HTTPS URLs. We never resolve, fetch, or probe them.
    if not isinstance(uri, str) or len(uri) > 500 or not uri.startswith("https://"):
        return False
    try:
        u = urlsplit(uri)
        host = u.hostname or ""
    except ValueError:
        return False
    return (u.scheme == "https" and len(host) <= 253 and u.netloc == host
            and bool(_HOSTNAME.fullmatch(host))
            and not host.endswith((".local", ".localhost", ".internal", ".home", ".test", ".invalid"))
            and bool(_PATH.fullmatch(u.path)) and not set(u.path.split("/")) & {".", ".."}
            and uri == "https://" + host + u.path)


def validate_config(value: object) -> dict:
    if type(value) is not dict or set(value) != {"claude", "chatgpt", "custom"}:
        raise ValueError("连接配置格式不正确。")
    claude, chatgpt, custom = value["claude"], value["chatgpt"], value["custom"]
    if type(claude) is not bool:
        raise ValueError("Claude 开关格式不正确。")
    if not isinstance(chatgpt, str) or (chatgpt and not _CHATGPT.fullmatch(chatgpt)):
        raise ValueError("请粘贴 ChatGPT 显示的完整生产回调地址；留空则不启用。")
    if type(custom) is not list or len(custom) > 8:
        raise ValueError("其他客户端最多设置 8 个精确回调。")
    checked = []
    for uri in custom:
        if not _generic_callback(uri):
            raise ValueError("其他回调须是完整的公开 HTTPS 地址；不能使用通配符、端口、查询参数或本地地址。")
        if urlsplit(uri).hostname in {"chatgpt.com", "claude.ai"}:
            raise ValueError("ChatGPT 和 Claude 的回调请使用它们各自的设置项。")
        if uri not in checked:
            checked.append(uri)
    return {"claude": claude, "chatgpt": chatgpt, "custom": checked}


def read_config(path: Path) -> dict:
    try:
        with path.open("rb") as f:
            data = f.read(8193)
        if len(data) <= 8192:
            return validate_config(json.loads(data.decode("utf-8-sig")))
    except (OSError, ValueError, UnicodeError, RecursionError):
        pass
    # Invalid settings disable only newly added callbacks. Google remains available.
    return {"claude": False, "chatgpt": "", "custom": []}


def callbacks(config: dict) -> frozenset[str]:
    cfg = validate_config(config)
    routes = list(cfg["custom"])
    if cfg["claude"]:
        routes.append(CLAUDE_CALLBACK)
    if cfg["chatgpt"]:
        routes.append(cfg["chatgpt"])
    return frozenset(routes)


def origins(routes: frozenset[str]) -> list[str]:
    return sorted({"https://" + urlsplit(uri).netloc for uri in routes})
