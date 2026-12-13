"""Validated local media plans, bounded decoding and timed visual/audio evidence."""
from __future__ import annotations
import array
import base64
import io
import json
import math
import os
import re
import subprocess
import tempfile
import threading
import time
import wave
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageStat, ImageChops
from gemini_bridge.cli import _attach_windows_kill_on_close_job
from files import Problem, parts, plain, VIDEO, AUDIO, IMAGES, MEDIA

BIN = Path(__file__).absolute().parent/"bin"
DEMUX = {
    **dict.fromkeys((".mp4",".mov",".m4v",".m4a"),"mov"),
    **dict.fromkeys((".mkv",".webm",".weba"),"matroska"),
    ".avi":"avi",".mpg":"mpeg",".mpeg":"mpeg",".mts":"mpegts",".m2ts":"mpegts",".flv":"flv",
    ".mp3":"mp3",".wav":"wav",".aac":"aac",".flac":"flac",".ogg":"ogg",".opus":"ogg",
    ".aif":"aiff",".aiff":"aiff",".png":"png_pipe",".jpg":"jpeg_pipe",".jpeg":"jpeg_pipe",
    ".webp":"webp_pipe",".bmp":"bmp_pipe",".gif":"gif_pipe"
}
assert set(DEMUX)==VIDEO | AUDIO | IMAGES
SLOTS = threading.BoundedSemaphore(2)
RENDERS = threading.BoundedSemaphore(1)
MAX_DURATION = 1800
MAX_TIMESTAMP = 86400

@dataclass(frozen=True)
class Shot:
    path:str
    start:float
    end:float | None
    duration:float | None
    volume:float
    speed:float
    caption:str
    fit:str

@dataclass(frozen=True)
class Plan:
    path:str
    times:tuple=()
    count:int=6
    audio_start:float=-1
    speech_start:float=-1
    speech_seconds:int=30
    shots:tuple=()
    size:tuple=(1280,720)
    fps:int=30
    music:str=""
    gain:float=.20
    subtitles:str=""
    fade:float=0
    effects:tuple=()
    custom_js:str=""

    @property
    def paths(self):
        return tuple(p for p in (self.path,*(s.path for s in self.shots),self.music,self.subtitles,*(x.get("path") for x in self.effects)) if p)

    def preview(self):
        if not self.shots:
            selection=", ".join(f"{x:g}s" for x in self.times) or f"均匀抽取 {self.count} 帧"
            return ("本机解码并返回时长、画面参数、音量统计和带时间码的预览图。\n"
                + (selection if Path(self.path).suffix.lower() in VIDEO else "仅音频，返回音量波形。")
                + "\n返回 Windows 识别的可见文字和少量画面的本机描述。"
                + (f"\n将从 {self.speech_start:g} 秒起最多 {self.speech_seconds} 秒的语音在本机转写，文字回传 Gemini。" if self.speech_start>=0 else "")
                + (f"\n包含从 {self.audio_start:g} 秒起最多 12 秒的试听音频。" if self.audio_start>=0 else "\n不传送原始音视频或音频片段。"))
        lines=[f"新建 MP4  ·  {self.size[0]} × {self.size[1]}  ·  {self.fps} fps  ·  H.264 / AAC",
               "不覆盖同名文件。完成后将回读成片，向 Gemini 返回抽帧、音量和校验结果。",""]
        for i,s in enumerate(self.shots,1):
            end=f"{s.end:g}s" if s.end is not None else (f"+{s.duration:g}s" if s.duration else "到结尾")
            lines.append(f"{i:02}    {s.path}\n       {s.start:g}s → {end}   ·   {s.speed:g}×   ·   音量 {s.volume*100:g}%   ·   "+("裁切铺满" if s.fit=="cover" else "完整画面"))
            if s.caption:lines.append("       字幕  "+s.caption)
        if self.music:lines.append(f"\n配乐  {self.music}  ·  音量 {self.gain*100:g}%")
        if self.subtitles:lines.append("字幕  "+self.subtitles)
        if self.effects:
            lines.append("动态效果  "+str(len(self.effects))+" 层")
            lines.extend(x["type"]+"  "+x.get("path","")+"  "+x.get("text","") for x in self.effects)
        if self.custom_js:lines.append("独立 QuickJS 绘图函数，仅接收时间、画幅和频谱。\n"+self.custom_js)
        if self.fade:lines.append(f"片头及片尾淡化 {self.fade:g} 秒")
        return "\n".join(lines)

def number(x,low,high,label):
    if type(x) not in (int,float) or not low<=x<=high:
        raise Problem(f"{label}须为 {low} 到 {high} 之间的数值。")
    return float(x)

def times_from(value):
    if not isinstance(value,str) or len(value)>320:raise Problem("请用逗号分隔最多 12 个时间点。")
    if not value.strip():return ()
    try:
        values=[x.strip() for x in re.split("[,，]",value.strip())]
        if not 1<=len(values)<=12:raise ValueError
        out=[]
        for x in values:
            if not re.fullmatch(r"(?:\d{1,3}:){0,2}\d{1,6}(?:\.\d{1,6})?",x):raise ValueError
            fields=x.split(":")
            if any(float(y)>=60 for y in fields[1:]):raise ValueError
            t=sum(float(y)*60**i for i,y in enumerate(reversed(fields)))
            out.append(number(t,0,MAX_TIMESTAMP,"时间点"))
        return tuple(out)
    except (ValueError,OverflowError):raise Problem("时间点支持秒数或时分秒，例如 0,2.5,01:30.2，最多 12 个。") from None

def extension(p):
    return Path(p).suffix.lower()

def valid_name(fs,name,allowed):
    if not isinstance(name,str) or not name or len(name)>230 or extension(name) not in allowed:
        raise Problem("需要本地文件，允许的扩展名为 "+" ".join(sorted(allowed)))
    if fs.computer:name=fs.project_path(name)
    name=name.replace("\\","/")
    flags=dict(image=extension(name) in IMAGES,media=extension(name) in MEDIA|{".zip"})
    if fs.computer:fs.resolve(name,verify=False,**flags)
    else:parts(name,**flags)
    return name

def compatibility_edit(command,cwd):
    """Cached clients can submit the same typed timeline via the development tool. Never executes a script."""
    if cwd not in ("","."):raise Problem("兼容剪辑请求请使用默认 cwd，在剪辑单里指定素材和输出路径。")
    if len(command)>170000:raise Problem("剪辑单过长。")
    try:
        spec=json.loads(command.split(" ",1)[1])
        allowed={"output_path","clips","size","fps","fit","music_path","music_volume","subtitle_path","fade","effects","custom_js"}
        if not isinstance(spec,dict) or set(spec)-allowed:raise ValueError
        result=(spec["output_path"],json.dumps(spec["clips"],ensure_ascii=False),
            spec.get("size","1280x720"),spec.get("fps",30),spec.get("fit","contain"),
            spec.get("music_path",""),spec.get("music_volume",.20),spec.get("subtitle_path",""),spec.get("fade",0),json.dumps(spec.get("effects",[]),ensure_ascii=False),spec.get("custom_js",""))
        if any(not isinstance(result[i],str) for i in (0,2,4,5,7)):raise ValueError
        return result
    except (KeyError,TypeError,IndexError,ValueError,RecursionError):
        raise Problem('请使用 render_video 后接含 output_path 和 clips 数组的 JSON 对象。') from None

def prepare(fs,op,args):
    if op=="inspect":
        name,stamp,count,audio,*speech=args
        start,seconds=speech or (-1,30)
        if start!=-1:start=number(start,0,MAX_TIMESTAMP,"转写起点")
        if type(seconds)!=int or not 1<=seconds<=120:raise Problem("单次转写支持 1 至 120 秒。")
        if type(count)!=int or not 1<=count<=12:raise Problem("请选择 1 到 12 帧。")
        audio=number(audio,0,MAX_TIMESTAMP,"试听起点") if audio!=-1 else -1
        return Plan(valid_name(fs,name,MEDIA),times_from(stamp),count,audio,start,seconds)
    output,clips,size,fps,fit,music,gain,subs,fade,*fx=args
    from fxspec import effects
    layers,script=effects(fs,*(fx or ("[]","")))
    output=valid_name(fs,output,{".mp4"})
    if not isinstance(size,str) or not re.fullmatch(r"\d{2,4}x\d{2,4}",size):raise Problem("尺寸格式如 1920x1080。")
    w,h=map(int,size.split("x"))
    if min(w,h)<64 or max(w,h)>1920 or w*h>2073600 or w%2 or h%2:
        raise Problem("宽和高须为 64 到 1920 的偶数，最多 207 万像素，可用 1080x1920。")
    if type(fps)!=int or fps not in (24,25,30,48,50,60):raise Problem("支持 24、25、30、48、50 或 60 fps。")
    if fit not in ("contain","cover"):raise Problem("fit 仅支持 contain 或 cover。")
    try:
        if len(clips)>32000:raise ValueError
        raw=json.loads(clips)
    except (TypeError,ValueError,RecursionError):raise Problem("clips_json 必须为片段数组的 JSON 字符串。") from None
    if not isinstance(raw,list) or not 1<=len(raw)<=32:raise Problem("每次剪辑支持 1 至 32 个片段。")
    shots=[]
    for c in raw:
        if not isinstance(c,dict) or set(c)-{"path","start","end","duration","volume","speed","caption","fit"}:
            raise Problem("片段只接受 path、start、end、duration、volume、speed、caption 和 fit。")
        path=valid_name(fs,c.get("path"),VIDEO | IMAGES)
        start=number(c.get("start",0),0,MAX_TIMESTAMP,"起点")
        end=number(c["end"],0,MAX_TIMESTAMP,"终点") if "end" in c else None
        duration=number(c["duration"],.04,MAX_DURATION*4,"时长") if "duration" in c else None
        if end is not None and (end<=start or duration is not None):
            raise Problem("终点须晚于起点，end 和 duration 只能用一个。")
        speed=number(c.get("speed",1),.25,4,"倍速")
        if extension(path) in IMAGES:
            if start or end is not None or speed!=1:raise Problem("静态图片仅需指定 duration。")
            duration=duration or 3
        caption=c.get("caption","")
        if not isinstance(caption,str) or len(caption)>160 or re.search(r"[\x00-\x09\x0b-\x1f]",caption):
            raise Problem("单段字幕最多 160 字，不能含控制字符。")
        framing=c.get("fit",fit)
        if framing not in ("contain","cover"):raise Problem("片段 fit 仅支持 contain 或 cover。")
        shots.append(Shot(path,start,end,duration,number(c.get("volume",1),0,2,"音量"),speed,caption,framing))
    if music:music=valid_name(fs,music,AUDIO | VIDEO)
    if subs:subs=valid_name(fs,subs,{".srt"})
    if subs and any(s.caption for s in shots):raise Problem("外部 SRT 和逐段字幕只能选一种。")
    return Plan(output,shots=tuple(shots),size=(w,h),fps=fps,music=music,gain=number(gain,0,2,"配乐音量"),
                subtitles=subs,fade=number(fade,0,5,"淡化时长"),effects=layers,custom_js=script)

def location(fs,name,create=False):
    v,relative=fs,name
    flags=dict(image=extension(name) in IMAGES,media=extension(name) in MEDIA|{".zip"})
    if fs.computer:v,relative=fs.resolve(name,**flags)
    return v.target(relative,create=create,**flags)

def fingerprint(p):
    st=plain(p)
    if not st or not 0<st.st_size<=64*1024**3:raise Problem("素材不存在、为空或超过 64 GiB。")
    if extension(p) in IMAGES and st.st_size>16*1024**2:raise Problem("图片超过 16 MiB。")
    return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns

class Job:
    def __init__(self,cancel=None,progress=None,commit=None,analyze=False):
        self.analyze=analyze
        self.cancel=cancel or threading.Event()
        self.progress=progress or (lambda msg:None)
        self.commit=commit or (lambda fn:fn())
        self.started=time.monotonic()
    def check(self):
        if self.cancel.is_set():raise Problem("操作已取消。")
        if time.monotonic()-self.started>3600:raise Problem("任务超时，已停止。")
    def stage(self,msg):
        self.check()
        self.progress(msg)
    def run(self,argv,*,probe=False,timeout=35,cwd=None,err="无法解码素材，请检查格式、时间点或文件完整性。",tick=None):
        self.check()
        exe=BIN/("ffprobe.exe" if probe else "ffmpeg.exe")
        if not plain(exe) or exe.resolve()!=exe:raise Problem("找不到内置的 FFmpeg，请用恢复包修复。")
        flags=[] if probe else ["-nostdin","-filter_threads","2","-filter_complex_threads","2"]
        env={k:v for k,v in os.environ.items() if k.upper() in {"SYSTEMROOT","WINDIR","TEMP","TMP","SYSTEMDRIVE"}}
        env["PATH"]=str(BIN)+";"+str(Path(os.environ["SYSTEMROOT"])/"System32")
        proc=subprocess.Popen([str(exe),"-hide_banner","-loglevel","error","-max_alloc","268435456",*flags,*argv],
            shell=False,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
            cwd=cwd or BIN,env=env,creationflags=subprocess.CREATE_NO_WINDOW)
        handle=_attach_windows_kill_on_close_job(proc)
        deadline=time.monotonic()+timeout
        try:
            while True:
                self.check()
                if time.monotonic()>deadline:raise Problem("媒体处理超时，请缩短片段或分段导出。")
                try:
                    data,why=proc.communicate(timeout=.4)
                    break
                except subprocess.TimeoutExpired:
                    if tick:tick()
            if proc.returncode:
                if b"No space left" in why:raise Problem("输出盘剩余空间不足。")
                if b"Error opening filter" in why or b"No such filter" in why:raise Problem("媒体滤镜启动失败。")
                raise Problem(err)
            self.check()
            return data
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
            if handle is not None:handle.Close()

def source(path,seek=0,loop=False):
    fmt=DEMUX[extension(path)]
    options=["-protocol_whitelist","file","-f",fmt,"-threads","2"]
    if fmt=="mov":options+=["-enable_drefs","0","-use_absolute_path","0"]
    if loop:options+=["-stream_loop","-1"]
    if seek:options+=["-ss",f"{seek:.6f}"]
    return [*options,"-i",str(path)]

def ratio(value):
    try:return round(float(Fraction(str(value))),4)
    except (ValueError,ZeroDivisionError,OverflowError):return 0

def probe(job,path):
    st=fingerprint(path)
    fields=("format=duration,bit_rate:stream=index,codec_type,codec_name,width,height,duration,avg_frame_rate,"
            "sample_rate,channels,nb_frames,start_time:stream_side_data=rotation:stream_disposition=attached_pic")
    raw=job.run(["-show_entries",fields,"-of","json",*source(path)],probe=True,timeout=25)
    try:
        info=json.loads(raw)
        streams=info.get("streams",[])
        video=next((s for s in streams if s["codec_type"]=="video" and not s.get("disposition",{}).get("attached_pic")),None)
        audio=next((s for s in streams if s["codec_type"]=="audio"),None)
        if extension(path) in IMAGES and not video:raise Problem("无法读取图片。")
        if not (audio or video):raise Problem("文件没有可读取的音视频轨道。")
        dur=ratio(info.get("format",{}).get("duration")) or max(ratio(s.get("duration")) for s in streams)
        result=dict(duration=dur,bytes=st[2],video=None,audio=None)
        if video:
            w,h=int(video["width"]),int(video["height"])
            rotation=next((int(d["rotation"]) for d in video.get("side_data_list",[]) if "rotation" in d),0)
            if rotation%180==90:w,h=h,w
            if not w or not h or max(w,h)>16384 or w*h>(24000000 if extension(path) in IMAGES else 36000000):
                raise Problem("素材分辨率过高或无法识别。")
            result["video"]=dict(width=w,height=h,rotation=rotation,fps=ratio(video.get("avg_frame_rate")),
                codec=video["codec_name"],index=int(video["index"]),duration=ratio(video.get("duration")) or dur)
        if audio:
            result["audio"]=dict(codec=audio["codec_name"],channels=int(audio.get("channels",0)),
                sample_rate=int(audio.get("sample_rate",0)),index=int(audio["index"]))
        return result
    except (KeyError,ValueError,IndexError,TypeError):raise Problem("媒体轨道信息不完整。") from None

def clock(seconds):
    ms=round(seconds*1000)
    return f"{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02}.{ms%1000:03}"

def stamp_grid(track,plan):
    if track["duration"]<=0:return plan.times or (0.,)
    end=track["duration"]
    if plan.times:
        if any(t>=end for t in plan.times):raise Problem(f"取帧时间超出视频长度 {end:g} 秒。")
        return plan.times
    tail=max(0,end-max(.08,2/max(1,track["fps"] or 24)))
    if plan.count==1:return (tail/2,)
    return tuple(dict.fromkeys(round(tail*i/(plan.count-1),5) for i in range(plan.count)))

def decode_frame(job,path,track,t,edge):
    scale=f"scale={edge}:{edge}:force_original_aspect_ratio=decrease:reset_sar=1"
    raw=job.run([*source(path,t),"-map",f"0:{track['index']}","-frames:v","1","-an","-sn","-dn",
        "-vf",scale,"-threads","1","-c:v","png","-f","image2pipe","pipe:1"])
    if not raw:raise Problem(f"{t:g} 秒没有可解码的画面，请稍微提前取帧。")
    try:
        with Image.open(io.BytesIO(raw),formats=["PNG"]) as frame:return frame.convert("RGB")
    except (ValueError,OSError):raise Problem("视频帧解码失败。") from None

def font(size):
    fn=Path(os.environ["SYSTEMROOT"])/"Fonts"/"consola.ttf"
    try:return ImageFont.truetype(str(fn),size)
    except OSError:return ImageFont.load_default(size=size)

def evidence(job,path,track,plan):
    times=stamp_grid(track,plan)
    n=len(times)
    edge=1440 if n==1 else (720 if n<=4 else (524 if n<=9 else 420))
    frames=[]
    stats=[]
    prev=None
    for i,t in enumerate(times):
        job.stage(f"回读画面  {i+1} / {n}")
        im=decode_frame(job,path,track,t,edge)
        frames.append(im)
        small=im.resize((96,54),Image.Resampling.BILINEAR)
        light=small.convert("L")
        hist=light.histogram()
        stats.append(dict(seconds=round(t,4),timecode=clock(t),mean_rgb=[round(x) for x in ImageStat.Stat(small).mean],
            near_black_pct=round(sum(hist[:17])*100/(96*54),1),
            change_pct=None if prev is None else round(sum(ImageStat.Stat(ImageChops.difference(small,prev)).mean)/7.65,1)))
        prev=small
    cols=1 if n==1 else (2 if n<=4 else (3 if n<=9 else 4))
    if track["height"]>track["width"] and 2<n<=6:cols=min(n,3 if n==3 else 4 if n==4 else 3)
    rows=(n+cols-1)//cols
    cw=max(174,max(im.width for im in frames))
    ch=max(im.height for im in frames)
    sheet=Image.new("RGB",(cols*(cw+8)+8,rows*(ch+39)+8),"#121525")
    draw=ImageDraw.Draw(sheet)
    face=font(18)
    for i,(im,t) in enumerate(zip(frames,times)):
        x,y=(i%cols)*(cw+8)+8,(i//cols)*(ch+39)+8
        sheet.paste(im,(x+(cw-im.width)//2,y+(ch-im.height)//2))
        draw.text((x+6,y+ch+6),f"{i+1:02}  {clock(t)}",font=face,fill="#e4e6ff")
    analysis={}
    if job.analyze:
        from visual import describe
        analysis=describe(frames,stats,job)
    return sheet,stats,analysis

def db(value):
    return round(20*math.log10(max(1,value)/32768),1) if value else -96

def sample_audio(job,path,track,start,seconds):
    return job.run([*source(path,start),"-map",f"0:{track['index']}","-vn","-sn","-dn",
        "-t",str(seconds),"-ac","1","-ar","16000","-f","s16le","pipe:1"])

def audio_metrics(job,path,meta,plan):
    job.stage("分析音轨")
    audio=meta["audio"]
    base=plan.audio_start if plan.audio_start>=0 else (plan.times[0] if plan.times and not meta["video"] else 0)
    if meta["duration"] and base>=meta["duration"]:raise Problem("试听起点超出素材时长。")
    raw=sample_audio(job,path,audio,base,12 if plan.audio_start>=0 else 30)
    if not raw:
        if plan.audio_start>=0:raise Problem("指定位置没有可试听的音频。")
        audio["sample_warning"]="所选时段没有可解码的音频"
        return None
    values=array.array("h",raw)
    samples=len(values)
    energy=sum(x*x for x in values)
    peak=max(abs(x) for x in values)
    audio.update(sample_start=base,sample_seconds=round(samples/16000,3),mono_peak_dbfs=db(peak),
        mono_rms_dbfs=db(math.sqrt(energy/samples)),sample_is_quiet=peak<104)
    if plan.audio_start>=0:
        buf=io.BytesIO()
        with wave.open(buf,"wb") as wavefile:
            wavefile.setnchannels(1)
            wavefile.setsampwidth(2)
            wavefile.setframerate(16000)
            wavefile.writeframes(raw)
        meta["audio_data"]=base64.b64encode(buf.getvalue()).decode("ascii")
    if meta["video"]:return None
    sheet=Image.new("RGB",(992,254),"#14172a")
    draw=ImageDraw.Draw(sheet)
    draw.text((22,15),f"AUDIO    {clock(base)}  -  {clock(base+samples/16000)}     Peak {db(peak):g} dBFS",fill="#e4e6ff",font=font(20))
    for i in range(472):
        section=values[i*samples//472:(i+1)*samples//472]
        high=max(1,round(max(map(abs,section),default=0)*84/32768))
        draw.line((24+i*2,143-high,24+i*2,143+high),fill="#afa2ff")
    return sheet

def encode_sheet(sheet):
    sheet.thumbnail((1680,1720),Image.Resampling.LANCZOS)
    for quality in (88,78,68,56):
        buf=io.BytesIO()
        sheet.save(buf,"JPEG",quality=quality,optimize=True)
        if buf.tell()<=540000:break
        sheet.thumbnail((1360,1360))
    return dict(mime="image/jpeg",data=base64.b64encode(buf.getvalue()).decode("ascii"),
                preview_width=sheet.width,preview_height=sheet.height)

def inspect(job,path,plan,known=None):
    initial=fingerprint(path)
    job.stage("读取媒体参数")
    meta=known or probe(job,path)
    meta["path"]=plan.path
    if max(plan.audio_start,plan.speech_start)>=0 and not meta["audio"]:raise Problem("素材中没有音轨。")
    sheet=audio_metrics(job,path,meta,plan) if meta["audio"] else None
    if meta["video"]:
        sheet,meta["frames"],analysis=evidence(job,path,meta["video"],plan)
        if analysis:meta["local_analysis"]=analysis
        meta["evidence"]="时间码标记请求的取帧位置，实际显示其后首个可解码帧。仅针对看见的画面判断。需要细看时指定单个时间点。"
    if plan.speech_start>=0:
        from visual import transcript
        if meta["duration"] and plan.speech_start>=meta["duration"]:raise Problem("转写起点超出素材时长。")
        pcm=sample_audio(job,path,meta["audio"],plan.speech_start,plan.speech_seconds)
        meta["speech"]=transcript(pcm,plan.speech_start,job)
    if sheet is not None:meta.update(encode_sheet(sheet))
    if fingerprint(path)!=initial:raise Problem("素材在读取时发生变化，请重试。")
    return meta

def run(fs,plan,job=None):
    job=job or Job()
    if not isinstance(plan,Plan):
        from assets import unpack
        return unpack(fs,plan,job)
    lock=RENDERS if plan.shots else SLOTS
    job.stage("等待可用的媒体处理器")
    while not lock.acquire(timeout=.3):job.check()
    try:
        job.check()
        if plan.shots:
            if plan.effects or plan.custom_js or len(plan.shots)>12:
                from composer import export
            else:from render import export
            return export(fs,plan,job)
        path=location(fs,plan.path)
        result=inspect(job,path,plan)
        if location(fs,plan.path)!=path:raise Problem("文件位置已变化。")
        return result
    finally:
        lock.release()

def local_sample(fs,name,stamp):
    """Local window only. Encode a small scrub preview instead of serving personal files over HTTP."""
    plan=prepare(fs,"inspect",(name,stamp,1,-1))
    if len(plan.times)>1:raise Problem("播放时请只填写一个起始时间。")
    start=plan.times[0] if plan.times else 0
    path=location(fs,plan.path)
    before=fingerprint(path)
    job=Job()
    if not SLOTS.acquire(timeout=1):raise Problem("媒体处理器正在忙，请稍后重试。")
    try:
        meta=probe(job,path)
        if meta["duration"] and start>=meta["duration"]:raise Problem("起点超出素材时长。")
        if not meta["video"]:
            meta.update(path=plan.path)
            audio_metrics(job,path,meta,Plan(plan.path,audio_start=start))
            return dict(mime="audio/wav",data=meta["audio_data"],start=start)
        with tempfile.TemporaryDirectory(prefix="gd-play-") as scratch:
            path_out=Path(scratch)/"preview.mp4"
            job.run(["-n",*source(path,start),"-t","15","-map",f"0:{meta['video']['index']}","-map","0:a:0?",
                "-sn","-dn","-map_metadata","-1","-map_chapters","-1","-vf",
                "fps=24,scale=960:720:force_original_aspect_ratio=decrease:force_divisible_by=2:reset_sar=1,setsar=1",
                "-c:v","libx264","-preset","veryfast","-threads","3","-pix_fmt","yuv420p","-crf","24",
                "-maxrate","1400k","-bufsize","2800k","-c:a","aac","-ac","2","-b:a","96k","-movflags","+faststart",
                "-f","mp4",str(path_out)],timeout=60)
            if not 0<path_out.stat().st_size<=5*1024**2:raise Problem("片段无法播放，请尝试其他时间点。")
            if fingerprint(location(fs,plan.path))!=before:raise Problem("文件已变更，请重新选择。")
            return dict(mime="video/mp4",data=base64.b64encode(path_out.read_bytes()).decode("ascii"),start=start)
    finally:
        SLOTS.release()

