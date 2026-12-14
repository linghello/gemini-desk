"""Post-install self-check for the isolated Windows Python environment."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


WEBVIEW_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"


def _check(name, ok, detail, required=True):
    return {"name": name, "ok": bool(ok), "required": bool(required), "detail": detail}


def webview2():
    versions = []
    if os.name == "nt":
        try:
            import winreg
            views = [winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY]
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                for view in views:
                    for path in (rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW_GUID}",
                                 rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{WEBVIEW_GUID}"):
                        try:
                            with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view) as key:
                                value, _ = winreg.QueryValueEx(key, "pv")
                                if isinstance(value, str) and value and value != "0.0.0.0":
                                    versions.append(value)
                        except OSError:
                            pass
        except ImportError:
            pass
        for base in (Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft/EdgeWebView/Application",
                     Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft/EdgeWebView/Application"):
            try:
                versions += [p.name for p in base.glob("*") if (p / "msedgewebview2.exe").is_file()]
            except OSError:
                pass
    versions = sorted(set(versions), reverse=True)
    return {"installed": bool(versions), "version": versions[0] if versions else "", "candidates": versions}


def find_ffmpeg():
    found = shutil.which("ffmpeg.exe") or shutil.which("ffmpeg")
    candidates = [Path(found)] if found else []
    for base in (Path.home() / "AppData/Local/Microsoft/WinGet/Links",
                 Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/WinGet/Links"):
        candidates.append(base / "ffmpeg.exe")
    for path in candidates:
        try:
            if path.is_file() and path.stat().st_size > 0:
                return path
        except OSError:
            continue
    winget = Path.home() / "AppData/Local/Microsoft/WinGet/Packages"
    try:
        for path in winget.glob("**/ffmpeg.exe"):
            if path.is_file() and path.stat().st_size > 0:
                return path
    except OSError:
        pass
    return None


def ffmpeg_info(path):
    kwargs = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "timeout": 20}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    ver = subprocess.run([str(path), "-version"], **kwargs)
    version = (ver.stdout or ver.stderr).splitlines()[0][:160] if (ver.stdout or ver.stderr).strip() else ""
    enc = subprocess.run([str(path), "-hide_banner", "-encoders"], **kwargs)
    enc_text = (enc.stdout or "") + (enc.stderr or "")
    has_x264 = bool(re.search(r"\blibx264\b", enc_text))
    has_aac = bool(re.search(r"\baac\b", enc_text))
    scale = subprocess.run([str(path), "-hide_banner", "-h", "filter=scale"], **kwargs)
    scale_text = (scale.stdout or "") + (scale.stderr or "")
    has_reset = "reset_sar" in scale_text
    return {"path": str(path), "version": version, "libx264": has_x264, "aac": has_aac,
            "scale_reset_sar": has_reset, "exit_codes": [ver.returncode, enc.returncode, scale.returncode]}


def run(root=None, ffmpeg_path=None):
    root = Path(root).resolve() if root else Path(__file__).resolve().parent.parent
    app = root / "app"
    vendor = root / "vendor"
    if str(vendor) not in sys.path:
        sys.path.insert(0, str(vendor))
    checks = []
    version = sys.version_info
    checks.append(_check("python", (3, 11) <= (version.major, version.minor) <= (3, 14),
                         f"{sys.executable} · {version.major}.{version.minor}.{version.micro}"))
    checks.append(_check("isolated_venv", "venv" in str(Path(sys.prefix)).casefold() or Path(sys.prefix) != Path(sys.base_prefix),
                         f"prefix={sys.prefix}; base={sys.base_prefix}", required=False))
    checks.append(_check("source_files", (app / "host.py").is_file() and (app / "ui.js").is_file()
                         and (app / "view.html").is_file(), str(app)))
    checks.append(_check("vendor", (vendor / "gemini_bridge/windows_jobs.py").is_file(), str(vendor)))
    modules = ["mcp", "uvicorn", "starlette", "PIL", "pathspec", "httpx", "h11", "win32job", "win32gui", "webview"]
    missing_modules = [name for name in modules if importlib.util.find_spec(name) is None]
    checks.append(_check("python_packages", not missing_modules,
                         "all required packages available" if not missing_modules else "missing: " + ", ".join(missing_modules)))
    bridge_missing = []
    for name in ("windows_jobs", "window_screenshot", "git_tools", "path_reveal"):
        if importlib.util.find_spec("gemini_bridge." + name) is None:
            bridge_missing.append(name)
    checks.append(_check("bundled_bridge", not bridge_missing,
                         "ok" if not bridge_missing else "missing: " + ", ".join(bridge_missing)))
    wv = webview2()
    checks.append(_check("webview2", wv["installed"],
                         "version " + wv["version"] if wv["installed"] else "未检测到 Microsoft Edge WebView2 Runtime"))
    facts = None
    if ffmpeg_path:
        ff = Path(ffmpeg_path)
    else:
        embedded = (app / "bin/ffmpeg.exe", root.parent / "GeminiDesk/bin/ffmpeg.exe")
        ff = next((p for p in embedded if p.is_file() and p.stat().st_size > 0), None) or find_ffmpeg()
    if ff and ff.is_file():
        try:
            facts = ffmpeg_info(ff)
            checks.append(_check("ffmpeg", facts["libx264"] and facts["aac"] and facts["scale_reset_sar"],
                                 json.dumps(facts, ensure_ascii=False)))
        except Exception as exc:
            checks.append(_check("ffmpeg", False, "FFmpeg 检测失败：" + type(exc).__name__))
    else:
        checks.append(_check("ffmpeg", False, "未找到 ffmpeg.exe；视频导出需要 libx264、AAC 与 scale reset_sar。"))
    # Optional Godot and Tailscale do not block a desktop install.
    godot = (os.environ.get("GEMINI_DESK_GODOT_BIN") or shutil.which("godot") or shutil.which("godot4"))
    checks.append(_check("godot_optional", bool(godot), str(godot) if godot else "未安装；Godot 插件按需启用", required=False))
    tail = os.environ.get("GEMINI_DESK_TAILSCALE_BIN") or shutil.which("tailscale")
    checks.append(_check("tailscale_optional", bool(tail), str(tail) if tail else "可选 Tailscale Funnel 未配置", required=False))
    cloud = shutil.which("cloudflared")
    checks.append(_check("cloudflared_optional", bool(cloud), str(cloud) if cloud else "自备 Cloudflare Tunnel / Caddy 反代时可用", required=False))
    ok = all(c["ok"] for c in checks if c["required"])
    return {"ok": ok, "root": str(root), "python": sys.executable, "checks": checks,
            "webview2": wv, "ffmpeg": facts}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Gemini Desk post-install self-check")
    parser.add_argument("--root", default=None)
    parser.add_argument("--ffmpeg", default=None)
    parser.add_argument("--report", default=None)
    args = parser.parse_args(argv)
    report = run(args.root, args.ffmpeg)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.report:
        path = Path(args.report)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    print(text)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
