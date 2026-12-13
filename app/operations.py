"""Workspace image previews, text search and bounded development shell tasks."""
import base64, io, os, shlex, subprocess, sys, time, json
from pathlib import Path
from PIL import Image as Raster, ImageOps
from files import Problem, plain, parts, digest, IMAGES, MEDIA

def image(fs,name):
    p=fs.target(name,image=True)
    st=plain(p)
    if not st or st.st_size>16*1024*1024:raise Problem("图片不存在或超过 16 MiB。")
    with p.open("rb") as f:
        if not os.path.samestat(st,os.fstat(f.fileno())):raise Problem("文件已变化。")
        raw=f.read(16*1024*1024+1)
    if len(raw)>16*1024*1024:raise Problem("图片过大。")
    try:
        with Raster.open(io.BytesIO(raw),formats=["PNG","JPEG","GIF","WEBP","BMP"]) as im:
            w,h=im.size
            if w*h>24000000:raise Problem("图片超过 2400 万像素。")
            im.thumbnail((1536,1536),Raster.Resampling.LANCZOS)
            frame=ImageOps.exif_transpose(im).convert("RGBA")
            canvas=Raster.new("RGB",frame.size,"white")
            canvas.paste(frame,mask=frame.getchannel("A"))
            buf=io.BytesIO()
            canvas.save(buf,"PNG",compress_level=4)
            mime="image/png"
            if buf.tell()>580000:
                buf=io.BytesIO()
                canvas.save(buf,"JPEG",quality=88,optimize=True)
                mime="image/jpeg"
            if buf.tell()>730000:
                canvas.thumbnail((1100,1100))
                buf=io.BytesIO()
                canvas.save(buf,"JPEG",quality=80)
            return dict(path=name,width=w,height=h,preview_width=canvas.width,preview_height=canvas.height,
                mime=mime,data=base64.b64encode(buf.getvalue()).decode("ascii"),sha256=digest(raw))
    except (OSError,ValueError,Raster.DecompressionBombError):
        raise Problem("无法解码这张图片。") from None

def search(fs,path,query,case_sensitive=False):
    if not query or len(query)>256 or "\n" in query:raise Problem("搜索词须为 1 至 256 个字符的单行文本。")
    entries=fs.listing(path,True)
    total=0
    found=[]
    needle=query if case_sensitive else query.casefold()
    for p in entries["items"]:
        if p.endswith("/"):continue
        try:raw,text=fs.load(p)
        except (OSError,Problem):continue
        total+=len(raw)
        if total>6*1024*1024:return {"hits":found,"truncated":True}
        for i,line in enumerate(text.splitlines(),1):
            pos=(line if case_sensitive else line.casefold()).find(needle)
            if pos<0:continue
            found.append(dict(path=p,line=i,excerpt=line[max(0,pos-90):pos+220]))
            if len(found)>=60:return {"hits":found,"truncated":True}
    return {"hits":found,"truncated":entries["truncated"]}

POWERSHELL=Path(os.environ.get("SYSTEMROOT",r"C:\Windows"))/"System32/WindowsPowerShell/v1.0/powershell.exe"
NODE=Path(os.environ.get("ProgramFiles",r"C:\Program Files"))/"nodejs/node.exe"
COMMANDS={"ffprobe":True,"ffmpeg -version":False,"Get-Location":False,"Get-ChildItem":True,"Get-FileHash":True,"Get-Content":True,"Test-Path":True,
          "node --check":True,"python -m py_compile":True,"python --version":False,"node --version":False}
def parse(command):
    if not isinstance(command,str) or len(command)>320 or any(ord(c)<32 or ord(c)==96 or c in "$&|<>;{}()*?!" for c in command):
        raise Problem("请使用单条受支持的开发命令。")
    try:tokens=shlex.split(command.replace("\\","/"),posix=True)
    except ValueError:raise Problem("命令引号不匹配。") from None
    for cmd,haspath in COMMANDS.items():
        n=len(cmd.split())
        if " ".join(tokens[:n]).lower()!=cmd.lower():continue
        if cmd=="Get-ChildItem" and len(tokens)==1:tokens.append(".")
        if len(tokens)!=n+int(haspath):continue
        arg=tokens[n] if haspath else "."
        if arg.startswith("-"):raise Problem("不支持额外选项。")
        img=Path(arg).suffix.lower() in IMAGES
        movie=Path(arg).suffix.lower() in MEDIA
        if cmd=="ffprobe" and not movie:raise Problem("ffprobe 需要一个受支持的影音文件。")
        parts(arg,directory=cmd=="Get-ChildItem" or not haspath,image=img and cmd in ("Get-FileHash","Test-Path"),
              media=movie and cmd in ("ffprobe","Get-FileHash","Test-Path"))
        if cmd=="node --check" and not arg.lower().endswith((".js",".cjs",".mjs")):raise Problem("请选择 JavaScript 文件。")
        if cmd=="python -m py_compile" and not arg.lower().endswith(".py"):raise Problem("请选择 Python 文件。")
        return cmd,arg
    raise Problem("支持 "+", ".join(COMMANDS)+"。路径用相对路径，不支持管道、重定向或任意脚本。")

def shell(fs,cwd,command):
    key,arg=parse(command)
    directory=fs.target(cwd,directory=True)
    if not directory.is_dir():raise Problem("工作目录不存在。")
    name=(Path(cwd)/arg).as_posix() if arg!="." else cwd
    env={k:v for k,v in os.environ.items() if k.upper() in {"SYSTEMROOT","WINDIR","TEMP","TMP","PROGRAMFILES","PROGRAMFILES(X86)","SYSTEMDRIVE"}}
    env.update({"PATH":str(POWERSHELL.parent)+";"+str(POWERSHELL.parents[1]),"PYTHONUTF8":"1","PYTHONIOENCODING":"utf-8"})
    if key in ("ffprobe","ffmpeg -version"):
        import media
        start=time.monotonic()
        job=media.Job()
        if key=="ffprobe":
            data=media.probe(job,fs.target(name,media=True))
            result=json.dumps(data,ensure_ascii=False)
        else:result=job.run(["-version"],timeout=10).decode("utf-8","replace").splitlines()[0]
        return dict(command=key,exit_code=0,stdout=result,stderr="",truncated=False,elapsed_ms=int((time.monotonic()-start)*1000))
    stdin=b""
    if key.startswith(("node ","python ")):
        if key.startswith("node "):
            if not NODE.is_file():raise Problem("找不到 Node.js。")
            argv=[str(NODE),"--version"] if key.endswith("--version") else [str(NODE),"--check","--input-type="+("commonjs" if name.lower().endswith(".cjs") else "module"),"-"]
        else:
            argv=[str(Path(sys.executable).with_name("python.exe")),"-I","-B","-X","utf8"]
            argv+=["--version"] if key.endswith("--version") else ["-c","import sys; compile(sys.stdin.buffer.read(),'<workspace>', 'exec',dont_inherit=True)"]
        if arg!=".":stdin=fs.load(name)[0]
    else:
        if key=="Get-ChildItem":
            stdin=json.dumps(fs.listing(name)["items"],ensure_ascii=False).encode("utf8")
            body="ConvertFrom-Json -InputObject ([Console]::In.ReadToEnd()) | ForEach-Object { [Console]::WriteLine([string]$_) }"
        elif key=="Get-Location":body="(Get-Location).Path"
        else:
            target=fs.target(name,image=Path(name).suffix.lower() in IMAGES,media=Path(name).suffix.lower() in MEDIA)
            if key=="Get-Content":
                stdin=fs.load(name)[0]
                body="[Console]::Write([Console]::In.ReadToEnd())"
            elif key=="Get-FileHash":
                if not plain(target) or target.stat().st_size>16*1024*1024:raise Problem("文件不存在或过大。")
                env["GD_PATH"]=str(target)
                body="(Get-FileHash -LiteralPath $env:GD_PATH -Algorithm SHA256).Hash"
            else:
                env["GD_PATH"]=str(target)
                body="Test-Path -LiteralPath $env:GD_PATH -PathType Leaf"
        prefix="$ErrorActionPreference='Stop';[Console]::InputEncoding=[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
        argv=[str(POWERSHELL),"-NoLogo","-NoProfile","-NonInteractive","-Command",prefix+body]
    start=time.monotonic()
    try:
        res=subprocess.run(argv,input=stdin,cwd=directory,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
            timeout=20,shell=False,creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:raise Problem("命令运行超过 20 秒，已停止。") from None
    def brief(b):
        return b[:16000].decode("utf-8","replace").replace(str(fs.root),".").replace(str(Path.home()),"~").strip()
    return dict(command=key,exit_code=res.returncode,stdout=brief(res.stdout),stderr=brief(res.stderr),
                truncated=max(len(res.stdout),len(res.stderr))>16000,elapsed_ms=int((time.monotonic()-start)*1000))

