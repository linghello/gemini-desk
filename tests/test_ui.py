import base64
import http.server
import json
import sys
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "vendor")]

import panel
import desktop_ops


STATE = {
    "v": [1, 1], "online": True, "error": "", "detail": "Tailscale Funnel 已连接", "configured": True,
    "links": [{"id": "owner1", "name": "主账号", "path": "C:/proj", "missing": False, "mode": "ask",
               "computer": False, "drives": [], "project": None}],
    "default": "C:/proj", "origin": "https://desk.tailnet.ts.net/mcp", "recent": ["C:/proj"],
    "paused": False, "queuePaused": False,
    "requests": [{"id": "req123456", "owner": "owner1", "name": "主账号", "path": "a.txt",
                  "base": "C:/proj", "op": "project_action", "action": "项目审查", "time": "12:00:00",
                  "status": "pending", "auto": False, "computer": False, "stage": "", "ttl": 120,
                  "risk": "low", "session": "ses_1", "can_similar": True, "task_id": ""}],
    "sessions": [{"id": "ses_1", "owner": "owner1", "title": "聊天 A", "mode": "inherit",
                   "project": "C:/proj", "available": True, "created": "2026-12-14T10:00:00"}],
    "grants": [{"id": "grt_1", "owner": "owner1", "label": "同一项目内的读取请求", "op": "read",
                "action": "", "project": "C:/proj"}],
    "tasks": [{"id": "gd-20261214-abcdef123456", "owner": "owner1", "name": "主账号", "kind": "run",
               "root": "C:/proj", "session": "ses_1", "state": "running", "elapsed_seconds": 2,
               "paused": False, "priority": 0, "queue_position": 0, "instructions": []}],
    "diagnostics": {"provider": "tailscale", "origin": "https://desk.tailnet.ts.net", "local_port": 18765,
                    "ready": True, "error": "", "detail": "Tailscale Funnel 已连接", "connections": 1,
                    "reconnect": "连接中断时自动退避重试。",
                    "tailscale": {"installed": True, "host": "desk.tailnet.ts.net", "message": "Funnel 已开启"}},
    "recognition": {"vision": False, "ocr": False, "speech": False}, "audiovisual": [],
    "formats": {"video": [".mp4"], "audio": [".wav"]},
}


def mocked_html(theme="light", contrast_probe=False):
    html = panel.page_html()
    mock = ("<script>"
            "const MOCK_STATE=" + json.dumps(STATE, ensure_ascii=False) + ";"
            "const MOCK_THEME=" + json.dumps(theme) + ";"
            "window.pywebview={api:{call:async(op,params)=>{let data={};"
            "if(op==='state')data=MOCK_STATE;"
            "else if(op==='system_theme')data=MOCK_THEME;"
            "else if(op==='theme')data=MOCK_THEME;"
            "else if(op==='browse')data={items:['a.txt','sub/'],truncated:false};"
            "else if(op==='antigravity_status')data={desktop_installed:true,cli_installed:false,backend_note:'未找到独立的 agy CLI/ACP；不会用不存在的接口伪装后端或用量。',quota_note:'Gemini 网页额度与 Antigravity/agy 用量分开显示和计数。',web_note:'Gemini 网页没有可供本机自动接管原生对话的正式接口；结果通过剪贴板手动移交，不读取浏览器 Cookie 或私有接口。',cli_path:''};"
            "else if(op==='antigravity_history')data={items:[]};"
            "return {ok:true,data};}}};"
            "</script>")
    html = html.replace("<script>", mock + "<script>", 1)
    html = html.replace("</body>", "<script>window.addEventListener('load',()=>setTimeout(()=>window.dispatchEvent(new Event('pywebviewready')),20));</script></body>")
    if contrast_probe:
        html = html.replace("</body>", """<script>
window.addEventListener('load',()=>setTimeout(()=>{
  const lum=c=>{const v=c.map(x=>{x/=255;return x<=.03928?x/12.92:Math.pow((x+.055)/1.055,2.4)});return .2126*v[0]+.7152*v[1]+.0722*v[2]};
  const rows=[...document.querySelectorAll('.hero .btn')].map(b=>{const s=getComputedStyle(b);const bg=(s.backgroundColor.match(/[\\d.]+/g)||[]).slice(0,3).map(Number);const fg=(s.color.match(/[\\d.]+/g)||[]).slice(0,3).map(Number);const a=lum(bg),c=lum(fg);return {text:b.textContent.trim(),bg:s.backgroundColor,fg:s.color,ratio:(Math.max(a,c)+.05)/(Math.min(a,c)+.05)}});
  const ok=rows.length>=2&&rows.every(r=>r.ratio>=4.5);
  const out=document.createElement('div');out.id='contrast-probe';out.textContent=ok?'BUTTON_CONTRAST_OK':'BUTTON_CONTRAST_FAIL '+JSON.stringify(rows);document.body.appendChild(out);
},450));
</script></body>""")
    return html.encode("utf-8")


class WorkbenchUI(unittest.TestCase):
    def test_actual_page_renders_pages_and_diagnostics_without_js_errors(self):
        body = mocked_html()
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
            def log_message(self, *args):
                pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = desktop_ops.preview(server.server_address[1], {"width": 1280, "height": 900, "steps": [
                {"action": "expect_text", "text": "主账号"},
                {"action": "click", "selector": "[data-act='go-sessions']"},
                {"action": "expect_text", "text": "聊天 A"},
                {"action": "expect_text", "text": "同类低风险授权"},
                {"action": "click", "selector": "[data-act='go-tasks']"},
                {"action": "expect_text", "text": "后台任务"},
                {"action": "expect_text", "text": "gd-20261214-abcdef123456"},
                {"action": "click", "selector": "[data-act='go-antigravity']"},
                {"action": "wait", "milliseconds": 500},
                {"action": "expect_text", "text": "手动移交"},
                {"action": "click", "selector": "[data-act='go-users']"},
                {"action": "expect_text", "text": "连接诊断"},
            ]})
            self.assertEqual(result["console_errors"], [])
            self.assertEqual(result["page_errors"], [])
            self.assertEqual(result["blocked_external"], [])
            self.assertEqual(result["background_unsafe"], []) if "background_unsafe" in result else None
            raw = base64.b64decode(result["data"])
            self.assertTrue(raw.startswith(b"\x89PNG"))
        finally:
            server.shutdown(); server.server_close(); thread.join(3)

    def test_dark_home_workspace_buttons_keep_readable_contrast(self):
        body = mocked_html(theme="dark", contrast_probe=True)
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
            def log_message(self, *args):
                pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = desktop_ops.preview(server.server_address[1], {"width": 1280, "height": 900, "steps": [
                {"action": "wait", "milliseconds": 700},
                {"action": "expect_text", "text": "BUTTON_CONTRAST_OK"},
            ]})
            self.assertEqual(result["console_errors"], [])
            self.assertEqual(result["page_errors"], [])
        finally:
            server.shutdown(); server.server_close(); thread.join(3)


if __name__ == "__main__":
    unittest.main()
