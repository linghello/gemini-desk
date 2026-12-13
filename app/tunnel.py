"""One ngrok agent, no public management API or request inspector."""
from pathlib import Path
import hashlib, json, os, queue, re, subprocess, threading, time
from vault import TOKEN, STATE, load_token
from gemini_bridge.cli import _attach_windows_kill_on_close_job, stop_tunnel_process

BIN=Path(__file__).absolute().parent/"bin"/"ngrok.exe"
SHA="648ff3d00155422ec0f2c0bc86450288aff7d0ad2c55621517bb8119abb06899"
VALID=re.compile(r"https://[a-z0-9-]{1,100}\.(?:ngrok-free\.(?:app|dev)|ngrok\.(?:app|dev|io))")
def start(port,stop,origin=""):
    if not TOKEN.exists():
        raise ValueError("请先在「连接管理」中设置 ngrok 令牌。")
    if not BIN.exists() or hashlib.file_digest(__import__("io").BytesIO(BIN.read_bytes()),"sha256").hexdigest()!=SHA:
        raise ValueError("ngrok 文件缺失或校验失败，请从恢复包重新安装。")
    config=STATE/"ngrok-public.yml"
    config.write_text('version: "3"\nagent:\n  web_addr: false\n  update_check: false\n',encoding="utf8")
    env={k:v for k,v in os.environ.items() if k.upper() in {"WINDIR","SYSTEMROOT","PROGRAMDATA","PROGRAMFILES","APPDATA","LOCALAPPDATA","USERPROFILE","HOMEDRIVE","HOMEPATH","TEMP","TMP","PATH"}}
    try: env["NGROK_AUTHTOKEN"]=load_token()
    except Exception: raise ValueError("当前 Windows 用户无法解密令牌。请重新设置。") from None
    custom = ['--url='+origin] if origin else []
    proc=subprocess.Popen([str(BIN),"http",f"http://127.0.0.1:{port}","--inspect=false","--config",str(config),"--log=stdout","--log-format=json",*custom],
        env=env,cwd=BIN.parent,stdin=subprocess.DEVNULL,stderr=subprocess.STDOUT,stdout=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW)
    env.clear()
    if not _attach_windows_kill_on_close_job(proc):
        stop_tunnel_process(proc)
        raise ValueError("没有成功绑定隧道进程，已取消启动。")
    result=queue.Queue()
    def monitor():
        error=""
        try:
            for raw in proc.stdout:
                line=raw.decode("utf8","replace")
                code=re.search(r"\bERR_NGROK_\d+\b",line)
                if code: error=code.group()
                try: entry=json.loads(line)
                except ValueError: continue
                if not isinstance(entry,dict):continue
                url=str(entry.get("url","")).removesuffix("/")
                if (url == origin if origin else VALID.fullmatch(url)):
                    result.put((url,None))
        finally:
            result.put((None,error or "连接终止"))
    threading.Thread(target=monitor,daemon=True).start()
    deadline=time.monotonic()+50
    try:
        while not stop.is_set():
            if time.monotonic()>deadline: raise ValueError("连接 ngrok 超时，请检查网络。")
            try: url,error=result.get(timeout=.3)
            except queue.Empty: continue
            if url: return url,proc
            helptext={"ERR_NGROK_108":"同账号已有客户端在线。","ERR_NGROK_320":"请登录 ngrok 完成邮箱验证。",
            "ERR_NGROK_105":"令牌格式无效。","ERR_NGROK_107":"令牌无效或已失效。","ERR_NGROK_4018":"请在 ngrok 验证账号并配置令牌。",
            "ERR_NGROK_334":"域名已有服务在线。","ERR_NGROK_9040":"请检查 ngrok 账号的网络限制。"}
            raise ValueError("ngrok "+error+" "+helptext.get(error,"请检查网络、账号和令牌。"))
        raise InterruptedError()
    except BaseException:
        stop_tunnel_process(proc)
        raise

