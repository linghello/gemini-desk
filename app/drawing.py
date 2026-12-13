"""Rasterize bounded layers on frames read from a validated local edit."""
import sys,os,json,time,math,threading,subprocess,contextlib
from pathlib import Path
from files import Problem
from media import source
from fxspec import layer
from gemini_bridge.cli import _attach_windows_kill_on_close_job
from PIL import Image,ImageOps
ROOT=Path(__file__).absolute().parent
sys.path[:0]=[str(ROOT/"renderer/packages"),str(ROOT/"vision/packages")]
import numpy as np
import skia as sk
from functools import lru_cache

def paint(color,a=1,stroke=0):
    p=sk.Paint(Color=int('ff'+color[1:],16),AntiAlias=True)
    p.setAlphaf(max(0,min(1,a)))
    if stroke:
        p.setStyle(sk.Paint.kStroke_Style)
        p.setStrokeWidth(stroke)
        p.setStrokeJoin(sk.Paint.kRound_Join)
    return p

def polygon(coords):
    p=sk.Path()
    p.moveTo(*coords[0])
    for pt in coords[1:]:p.lineTo(*pt)
    p.close()
    return p

@lru_cache(3)
def face(style):
    root=Path(os.environ["SYSTEMROOT"])/"Fonts"
    for name in ({"brush":"STXINGKA.TTF","kai":"simkai.ttf","bold":"msyhbd.ttc"}[style],"simkai.ttf","msyh.ttc"):
        if (root/name).is_file():return sk.Typeface.MakeFromFile(str(root/name))
    return sk.Typeface.MakeDefault()

@contextlib.contextmanager
def worker(argv,job,wd,pipein=False,pipeout=False):
    proc=subprocess.Popen(argv,cwd=wd,shell=False,stdin=subprocess.PIPE if pipein else subprocess.DEVNULL,
        stdout=subprocess.PIPE if pipeout else subprocess.DEVNULL,stderr=subprocess.DEVNULL,
        env={k:v for k,v in os.environ.items() if k.upper() in {"SYSTEMROOT","WINDIR","TEMP","TMP","SYSTEMDRIVE","PROGRAMFILES"}},
        creationflags=subprocess.CREATE_NO_WINDOW|subprocess.BELOW_NORMAL_PRIORITY_CLASS)
    handle=_attach_windows_kill_on_close_job(proc)
    done=threading.Event()
    def watch():
        while not done.wait(.5):
            if job.cancel.is_set() or time.monotonic()-job.started>3600 or time.monotonic()-proc.active_at>45:
                if proc.poll() is None:proc.kill()
                break
    proc.active_at=time.monotonic()
    threading.Thread(target=watch,daemon=True).start()
    try:yield proc
    finally:
        done.set()
        if proc.poll() is None:proc.kill()
        proc.wait()
        if handle is not None:handle.Close()
        for h in (proc.stdin,proc.stdout):
            if h:
                try:h.close()
                except OSError:pass

def composite(job,plan,paths,tmp,num):
    w,h=plan.size
    fps=plan.fps
    duration=num/fps
    refs=list(dict.fromkeys(v["path"] for v in plan.effects if v.get("path")))
    @lru_cache(4)
    def art(name):
        with Image.open(paths[name],formats=["PNG","JPEG","BMP","WEBP","GIF"]) as im:
            if im.width*im.height>24000000:raise Problem("图层图片分辨率过高。")
            im.thumbnail((2160,2160))
            frame=ImageOps.exif_transpose(im).convert("RGBA")
            return sk.Image.fromarray(np.asarray(frame),colorType=sk.ColorType.kRGBA_8888_ColorType,
                alphaType=sk.AlphaType.kUnpremul_AlphaType,copy=True)
    movie=tmp/"mix.mp4"
    checked=tmp/"checked.mp4"
    exe=str(ROOT/'bin/ffmpeg.exe')
    base=[exe,"-nostdin","-hide_banner","-v","error","-filter_threads","2"]
    job.stage("提取成片音频频谱")
    samples=np.frombuffer(job.run([*source(movie),"-vn","-ar","16000","-ac","1","-f","s16le","pipe:1"],timeout=100),dtype="<i2")
    samples=np.pad(samples,(512,2048))
    win=np.hanning(1024)
    bins=np.unique(np.rint(np.geomspace(2,470,54)).astype(int))
    prev=np.zeros(len(bins))
    info=sk.ImageInfo.Make(w,h,sk.ColorType.kBGRA_8888_ColorType,sk.AlphaType.kPremul_AlphaType)
    buf=bytearray(w*h*4)
    surface=sk.Surface.MakeRasterDirect(info,buf,w*4)
    c=surface.getCanvas()
    def draw(o):
        typ=o["type"]
        start=o.get("start",0)
        end=o.get("end",duration)
        if not start<=t<end:return
        u=(t-start)/(end-start)
        entrance=1-(1-min(1,u*5))**3
        amount=min(1,(1-u)*8)*entrance if o.get("motion")!="still" else 1
        opacity=o.get("opacity",1)*amount
        x=o.get("x",.5)*w
        y=o.get("y",.5)*h
        width=o.get("w",.8)*w
        height=o.get("h",.17)*h
        angle=o.get("angle",14 if typ=="split" else -7 if typ=="cutin" else 0)
        main=o.get("color","#ffffff")
        accent=o.get("accent","#e52039")
        pen=paint(main,opacity,o.get("stroke",0)*h)
        c.save()
        if typ=="particles":
            for k in range(int(o.get("count",65))):
                px=((k*.618033+math.sin(t*.68+k)*.023+t*.037)%1)*w
                py=((k*.73591-t*(.055+.003*(k%20)))%1)*h
                c.drawCircle(px,py,h*(.0009+(k%5)*.00075)*(1+beat),paint(main,opacity*(.55+.42*math.sin(t*3+k))))
        elif typ=="spectrum":
            dw=width/len(bars)
            for i,v in enumerate(bars):
                top=max(1,v*height)
                c.drawRoundRect(sk.Rect.MakeXYWH(x-width/2+i*dw,y-top/2,dw*.68,top),dw*.28,dw*.28,paint(accent if v>.72 else main,opacity))
        elif typ=="flash":
            c.drawColor(sk.ColorSetARGB(int(208*opacity*math.sin(math.pi*u)),*(bytes.fromhex((main if u>.55 else accent)[1:]))))
        elif typ in ("ellipse","rect"):
            c.rotate(angle,x,y)
            box=sk.Rect.MakeXYWH(x-width/2,y-height/2,width,height)
            if typ=="rect":c.drawRect(box,pen)
            else:c.drawOval(box,pen)
        elif typ in ("line","polygon"):
            pts=o.get("points",[0,0,1,1])
            q=[(a*w,b*h) for a,b in zip(pts[::2],pts[1::2])]
            if typ=="line":
                for m,n in zip(q,q[1:]):c.drawLine(*m,*n,paint(main,opacity,o.get('stroke',.005)*h))
            else:c.drawPath(polygon(q),pen)
        else:
            if typ=="split":
                offset=math.tan(math.radians(max(-65,min(65,angle))))*h/2
                edge=0 if o.get("side")=="left" else w
                origin=x+(edge-x)*(1-amount)
                top,bottom=origin+offset,origin-offset
                c.save()
                c.clipPath(polygon([(edge,0),(top,0),(bottom,h),(edge,h)]),True)
                x=(origin+edge)/2
                y=h/2
                width=abs(origin-edge)+2*abs(offset)
                height=h
            elif typ=="cutin":
                c.rotate(angle,x,y)
                height=o.get("h",.37)*h
                x=w*.5-w*(1-entrance)*.9
                c.drawRect(sk.Rect.MakeXYWH(-w,y-height/2-h*.012,w*3,height+h*.024),paint(accent,opacity))
                c.clipRect(sk.Rect.MakeXYWH(-w,y-height/2,w*3,height))
                c.drawColor(sk.ColorSetARGB(round(243*opacity),19,19,29))
                for i in range(38):
                    yy=y+height*((i*.71)%1-.5)
                    xx=((i*.618+t*1.12)%1)*w
                    c.drawLine(xx,yy,xx+w*(.03+.05*(i%4)),yy,paint(main,.36*opacity,1+i%3))
            else:c.rotate(angle,x,y)
            if "path" in o or "source" in o:
                image=art(o["path"] if "path" in o else refs[o["source"]])
                if typ=="cutin":x=w*.73
                if typ=="image" and "h" not in o:height=width*image.height()/image.width()
                factor=max(width/image.width(),height/image.height())
                if o.get("motion")=="zoom":factor*=1+u*.18
                if o.get("motion")=="pan":x+=w*(u-.5)*.15
                iw,ih=image.width()*factor,image.height()*factor
                c.save()
                c.clipRect(sk.Rect.MakeXYWH(x-width/2,y-height/2,width,height))
                c.drawImageRect(image,sk.Rect.MakeXYWH(x-iw/2,y-ih/2,iw,ih),sk.SamplingOptions(sk.FilterMode.kLinear),paint("#ffffff",opacity))
                c.restore()
            if typ=="split":
                c.restore()
                c.drawLine(top,0,bottom,h,paint(main,opacity,h*.007))
            if o.get("text"):
                if typ=="cutin":x=w*.29
                text=o["text"]
                size=h*o.get("size",.15)
                font=sk.Font(face(o.get("font","brush")),size)
                measured=font.measureText(text)
                if measured>width:font.setSize(size*width/measured)
                tw=font.measureText(text)
                if o.get("motion")!="still":
                    x-=(1-entrance)*w*.1
                    c.clipRect(sk.Rect.MakeXYWH(x-tw/2-15,0,(tw+30)*min(1,u*4.5),h))
                left=x-tw/2
                line=y+font.getSize()*.33
                c.drawString(text,left+h*.005,line+h*.009,font,paint("#14121d",opacity,.01*h))
                c.drawString(text,left+h*.004,line+h*.005,font,paint(accent,opacity))
                c.drawString(text,left,line,font,paint(main,opacity))
        c.restore()
    try:
        with contextlib.ExitStack() as stack:
            dec=stack.enter_context(worker([*base,*source(movie),"-an","-pix_fmt","bgra","-f","rawvideo","pipe:1"],job,tmp,pipeout=True))
            enc=stack.enter_context(worker([*base,"-n","-f","rawvideo","-pix_fmt","bgra","-s",f"{w}x{h}","-framerate",str(fps),
                "-i","pipe:0",*source(movie),"-map","0:v","-map","1:a:0","-c:v","libx264","-threads","4","-preset","veryfast",
                "-crf","17","-pix_fmt","yuv420p","-c:a","copy","-movflags","+faststart",str(checked)],job,tmp,pipein=True))
            js=None
            if plan.custom_js:
                js=stack.enter_context(worker([str(Path(sys.executable).with_name("python.exe")),"-I","-B","-X","utf8",str(ROOT/"draw_worker.py")],job,ROOT,True,True))
                js.stdin.write(json.dumps(plan.custom_js).encode()+b"\n")
                js.stdin.flush()
            for i in range(num):
                job.check()
                for proc in (dec,enc,js):
                    if proc:proc.active_at=time.monotonic()
                if i%max(1,fps//2)==0:job.stage(f"合成动态效果  {i*100//num}%")
                if dec.stdout.readinto(buf)!=len(buf):raise Problem("画面帧数不匹配，未保存成片。")
                t=i/fps
                pos=round(t*16000)
                pcm=samples[pos:pos+1024]
                if len(pcm)<1024:pcm=np.pad(pcm,(0,1024-len(pcm)))
                fft=np.abs(np.fft.rfft(pcm*win))[:512]/8388608
                prev=np.maximum(prev*.87,np.clip((20*np.log10(1e-6+np.maximum.reduceat(fft,bins))+70)/64,0,1))
                bars=prev.round(3).tolist()
                beat=max(bars[:10])
                surface.notifyContentWillChange(sk.Surface.kDiscard_ContentChangeMode)
                for o in plan.effects:draw(o)
                if js:
                    js.stdin.write(json.dumps(dict(t=t,p=i/max(1,num-1),w=w,h=h,fps=fps,frame=i,beat=beat,spectrum=bars)).encode()+b"\n")
                    js.stdin.flush()
                    row=js.stdout.readline(48002)
                    if not row.endswith(b"\n"):raise Problem("自定义绘图失败或超时，请检查纯 JS 函数和输出大小。")
                    extra=json.loads(row)
                    if not isinstance(extra,list) or len(extra)>96:raise Problem("每帧须返回最多 96 个图层的数组。")
                    for o in extra:draw(layer(o,refs=len(refs)))
                surface.flushAndSubmit()
                enc.stdin.write(buf)
            enc.stdin.close()
            if enc.wait(timeout=40)!=0:raise Problem("视频合成异常。")
    except (ValueError,RuntimeError,OSError,subprocess.TimeoutExpired):
        raise Problem("动态渲染未完成，请核对脚本、图层参数和素材。") from None
