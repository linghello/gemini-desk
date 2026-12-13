import sys,os,webbrowser
from pathlib import Path
HERE=Path(__file__).absolute().parent
sys.path.insert(0,str(HERE))
if sys.stderr is None: sys.stderr=open(os.devnull,'w')
if sys.stdout is None: sys.stdout=open(os.devnull,'w')
import webview
from vault import save_token,TOKEN
def setup(action,secret=""):
    if action=="dashboard":
        webbrowser.open("https://dashboard.ngrok.com/get-started/your-authtoken")
    if action=="save":
        try: return save_token(secret)
        except Exception: return False
    if action=="done":
        w.destroy()
    return True
html="""<!DOCTYPE html><html lang="zh-CN"><meta charset="UTF-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline';style-src 'unsafe-inline';base-uri 'none';form-action 'none'"><style>
*{box-sizing:border-box}body{margin:0;background:#f8f9fd;color:#222540;font:14px/1.75 'Segoe UI','Microsoft YaHei UI';padding:24px 31px}
h1{font-size:23px;letter-spacing:-.4px;margin:5px 0}header{color:#6553cc;font-weight:650}p{margin:4px 0 13px;color:#62667d}
input,button{font:inherit;border-radius:9px;padding:8px 15px;background:white;color:#4e40b3;border:1px solid #dfdff2}input{width:100%;padding:11px 15px;color:#16172a;outline-color:#9584ff}button{cursor:pointer;font-weight:600}#ok{background:#6554d8;color:white;border-color:#6554d8}
#buttons{display:flex;justify-content:space-between;gap:12px}small{display:block;color:#727790;margin:10px 0 18px}#error{color:#b63449;font-size:13px}
</style><header>✦　Gemini Desk</header><h1>设置固定连接</h1>
<div id="main"><p>登录 ngrok，复制 Your Authtoken 页面里的令牌。只粘贴令牌本身，不含安装命令。</p>
<input id="token" type="password" autocomplete="off" placeholder="粘贴 ngrok Authtoken" maxlength="280" spellcheck="false">
<div id="error"></div><small>由当前 Windows 用户加密保存。令牌只交给本机 ngrok 客户端，不会发送到 Gemini 对话。</small>
<div id="buttons"><button onclick="pywebview.api.setup('dashboard')">打开 ngrok 令牌页 ↗</button><button id="ok" onclick="storeToken()">加密保存</button></div></div>
<script>async function storeToken(){let f=document.getElementById("token");let t=f.value;f.value="";let ok=await pywebview.api.setup('save',t);t='';if(ok){document.getElementById('main').innerHTML='<p>令牌已加密保存在本机。你可以关闭此窗口，继续使用同一个 ngrok 账号。</p><button id="ok" onclick="window.pywebview.api.setup(\\'done\\')">完成</button>'}else document.getElementById('error').textContent='未保存，请核对是否只复制了令牌。'}document.getElementById("token").onkeydown=e=>{if(e.key==="Enter")storeToken()};document.addEventListener('drop',e=>e.preventDefault());document.addEventListener('dragover',e=>e.preventDefault());</script></html>"""
webview.settings['ALLOW_FILE_URLS']=False
w=webview.create_window("Gemini Desk  ·  固定连接",html=html,width=535,height=421,min_size=(500,400),resizable=True,text_select=True)
w.expose(setup)
def start():
    v=w.native.browser.webview
    v.AllowExternalDrop=False
    def nav(sender,args):
        if not str(args.Uri).startswith("data:text/html;charset=utf-8;base64,"):args.Cancel=True
    v.NavigationStarting+=nav
w.events.before_show+=start
webview.start(gui="edgechromium",private_mode=True,icon=str(HERE/"desk.ico"))

