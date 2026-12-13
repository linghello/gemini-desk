"""Gemini Desk, Windows/WebView2. Only this embedded UI can make local decisions."""
import ctypes
import sys
import os
import json
import threading
import traceback
from pathlib import Path
HERE=Path(__file__).absolute().parent
sys.path.insert(0,str(HERE))
if sys.stdout is None: sys.stdout=open(os.devnull,"w")
if sys.stderr is None: sys.stderr=open(os.devnull,"w")

def main():
    from panel import Panel, STATE, TITLE, page_html
    from host import Service
    import webview
    import win32gui,win32process,win32con
    hwnd=win32gui.FindWindow(None,TITLE)
    if hwnd:
        win32gui.ShowWindow(hwnd,win32con.SW_RESTORE)
        try: win32gui.SetForegroundWindow(hwnd)
        except Exception: win32gui.FlashWindow(hwnd,True)
        return
    service=Service()
    panel=Panel(service)
    webview.settings['ALLOW_FILE_URLS']=False
    webview.settings['OPEN_DEVTOOLS_IN_DEBUG']=False
    webview.settings['SHOW_DEFAULT_MENUS']=False
    webview.settings['ALLOW_DOWNLOADS']=False
    try: ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Local.GeminiDesk.Studio")
    except Exception: pass
    w=webview.create_window(TITLE,html=page_html(),width=1110,height=784,
        min_size=(800,575),background_color="#f8f9fd",text_select=True,zoomable=False)
    panel._window=w
    w.expose(panel.call)
    tray=[]
    def closing():
        if panel._closing:
            for t in tray:
                t.Visible=False
                t.Dispose()
            service.stop()
            return True
        # Native close handlers run on the UI thread. Never wait for JS here.
        if tray:
            w.native.Hide()
        else:
            threading.Timer(.1,w.minimize).start()
        return False
    w.events.closing+=closing
    w.events.closed+=service.stop
    def restrict():
        try:
            from System.Windows.Forms import NotifyIcon,ContextMenuStrip,FormWindowState
            from System.Drawing import Icon
            def show(sender,event):
                w.native.Show()
                w.native.WindowState=FormWindowState.Normal
                w.native.Activate()
            def leave(sender,event):
                panel._closing=True
                threading.Timer(.1,w.destroy).start()
            t=NotifyIcon()
            t.Icon=Icon(str(HERE/"desk.ico"))
            t.Text="Gemini Desk · 双击打开工作台"
            menu=ContextMenuStrip()
            menu.Items.Add("打开工作台").Click+=show
            menu.Items.Add("退出服务").Click+=leave
            t.ContextMenuStrip=menu
            t.DoubleClick+=show
            t.Visible=True
            tray.append(t)
        except Exception:
            (STATE/"tray-error.log").write_text(traceback.format_exc(),encoding="utf8")
        try:
            v=w.native.browser.webview
            v.AllowExternalDrop=False
            first=True
            def navigate(sender, args):
                nonlocal first
                if first and str(args.Uri).startswith("data:text/html;charset=utf-8;base64,"):
                    first=False
                    return
                args.Cancel=True
            v.NavigationStarting+=navigate
        except Exception:
            pass
    w.events.before_show+=restrict
    worker=threading.Thread(target=service.run,daemon=True)
    worker.start()
    try:
        icon=HERE/"desk.ico"
        webview.start(gui="edgechromium",debug=False,private_mode=True,icon=str(icon) if icon.exists() else None)
    finally:
        service.stop()
        worker.join(8)
if __name__=="__main__":
    try:
        main()
    except Exception:
        p=Path.home()/"AppData/Local/GeminiDesk/Studio"
        p.mkdir(exist_ok=True,parents=True)
        (p/"startup-error.txt").write_text(traceback.format_exc(),encoding="utf8")
        ctypes.windll.user32.MessageBoxW(None,"启动失败。请检查 "+str(p/"startup-error.txt"),"Gemini Desk",16)
