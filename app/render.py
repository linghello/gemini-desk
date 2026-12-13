"""Compile typed, bounded edit decisions into a fixed FFmpeg filter graph."""
from __future__ import annotations
import hashlib
import os
import re
import shutil
import tempfile
from pathlib import Path
from files import Problem, plain, IMAGES
from media import (MAX_DURATION, Plan, clock, extension, fingerprint, inspect,
                   location, probe, source)

def clean_text(value):
    # Never copy ASS tags, filter expressions or untrusted subtitle headers.
    value=re.sub(r"<[^>\r\n]*>","",value)
    value=value.translate(str.maketrans({"\\":"＼","{":"｛","}":"｝","<":"＜",">":"＞"}))
    return "\n".join(x.strip() for x in value.splitlines() if x.strip())

def subtitle_cues(text,length):
    def parse(stamp):
        hours,minutes,seconds,ms=map(int,re.split("[:,.]",stamp))
        if minutes>59 or seconds>59:raise Problem("SRT 的分或秒不能超过 59。")
        return hours*3600+minutes*60+seconds+ms/1000
    blocks=re.split(r"\n[ \t]*\n+",text.replace("\r\n","\n").replace("\r","\n").strip())
    if len(blocks)>3000:raise Problem("最多可加载 3000 条 SRT 字幕。")
    rx=r"(\d{1,2}:\d{2}:\d{2}[,.]\d{3})"
    cues=[]
    for index,block in enumerate(blocks,1):
        lines=block.strip().splitlines()
        if lines and lines[0].strip().isdecimal():lines=lines[1:]
        m=re.fullmatch(rx+r"\s*-->\s*"+rx,lines[0].strip()) if lines else None
        if not m or len(lines)<2:raise Problem(f"第 {index} 条字幕不是标准 SRT 格式。")
        start,end=map(parse,m.groups())
        content=clean_text("\n".join(lines[1:]))
        if end<=start or not content or len(content)>500:raise Problem(f"第 {index} 条字幕文字或时间有误。")
        if start<length:cues.append((start,min(end,length),content))
    if not cues:raise Problem("SRT 中没有处于成片时间范围内的字幕。")
    return cues

def write_subs(scratch,cues):
    def stamp(seconds):return clock(seconds).replace(".",",")
    data="\n\n".join(f"{i}\n{stamp(a)} --> {stamp(b)}\n{clean_text(text)}"
                    for i,(a,b,text) in enumerate(cues,1))
    (scratch/"titles.srt").write_text(data+"\n",encoding="utf-8")

def tempo(speed):
    if speed==1:return ""
    if speed<.5 or speed>2:
        return f",atempo={speed**.5:.9f},atempo={speed**.5:.9f}"
    return f",atempo={speed:.9f}"

def layout(plan,metadata):
    fps=plan.fps
    sequence=[]
    frames=0
    for i,shot in enumerate(plan.shots,1):
        info=metadata[shot.path]
        if not info["video"]:raise Problem(f"第 {i} 个片段没有画面。")
        still=extension(shot.path) in IMAGES
        if still:
            taken=shot.duration
        else:
            available=info["video"]["duration"]
            if available<=0:raise Problem(f"无法确定第 {i} 个片段的时长。")
            end=shot.end if shot.end is not None else (shot.start+shot.duration if shot.duration else available)
            if shot.start>=available or end>available+.05:
                raise Problem(f"第 {i} 个片段的范围超过素材长度 {available:g} 秒。")
            taken=min(available,end)-shot.start
        nframes=round(taken/shot.speed*fps)
        if nframes<2:raise Problem(f"第 {i} 个片段太短，至少需输出两帧。")
        sequence.append(dict(path=shot.path,start=shot.start,end=round(shot.start+taken,5),speed=shot.speed,
            at=round(frames/fps,6),duration=round(nframes/fps,6),frames=nframes,still=still,
            audio=bool(info["audio"] and shot.volume)))
        frames+=nframes
    length=frames/fps
    if length>MAX_DURATION:raise Problem("单次最多导出 30 分钟，请分段处理。")
    if plan.fade*2>length:raise Problem("片头片尾淡化时长合计不能超过成片时长。")
    return sequence,frames,length

def command(plan,paths,metadata,sequence,length,cues):
    width,height=plan.size
    fps=plan.fps
    args=["-n","-progress","progress.txt","-stats_period","1"]
    graph=[]
    join=[]
    fmt="aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
    for i,(shot,seg) in enumerate(zip(plan.shots,sequence)):
        info=metadata[shot.path]
        take=seg["end"]-shot.start
        args+=["-t",f"{take:.6f}",*source(paths[shot.path],shot.start)]
        canvas=(f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2:reset_sar=1,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black")
        if shot.fit=="cover":
            w,h=info["video"]["width"],info["video"]["height"]
            if max(width/w,height/h)*max(w,h)>8192:raise Problem("裁切比例过大，请使用 contain。")
            canvas=(f"scale={width}:{height}:force_original_aspect_ratio=increase:force_divisible_by=2:reset_sar=1,"
                    f"crop={width}:{height}")
        count=seg["frames"]
        # Normalize rate, aspect, frame count, pixel format and time base before concat.
        v=f"[{i}:{info['video']['index']}]"
        if seg["still"]:
            v+=f"trim=end_frame=1,setpts=PTS-STARTPTS,{canvas},setsar=1,format=yuv420p,loop=loop={count}:size=1:start=0,"
            v+=f"settb=1/{fps},setpts=N,"
        else:
            v+=(f"trim=duration={take:.6f},setpts=(PTS-STARTPTS)/{shot.speed:.8f},"
                f"fps={fps}:round=near,{canvas},setsar=1,format=yuv420p,tpad=stop_mode=clone:stop={count},")
        graph.append(v+f"trim=end_frame={count},settb=AVTB,setpts=N/({fps}*TB)[v{i}]")
        if seg["audio"]:
            a=(f"[{i}:{info['audio']['index']}]atrim=duration={take:.6f},asetpts=PTS-STARTPTS,"
               f"{fmt}{tempo(shot.speed)},volume={shot.volume:.6f},apad")
        else:a="anullsrc=r=48000:cl=stereo"
        graph.append(a+f",atrim=end_sample={round(count*48000/fps)},asetpts=N/SR/TB[a{i}]")
        join.append(f"[v{i}][a{i}]")
    num=len(plan.shots)
    graph.append("".join(join)+f"concat=n={num}:v=1:a=1[cut][main]")
    vf=[f"fps={fps}"]
    if cues:
        # Fixed path inside the private render directory. User text is never interpolated here.
        vf.append("subtitles=filename=titles.srt:force_style='FontName=Microsoft YaHei,FontSize=18,"
                  "Bold=1,Outline=1.3,Shadow=0,MarginV=18,Alignment=2'")
    audio="[main]"
    if plan.music:
        track=metadata[plan.music]["audio"]
        if not track:raise Problem("配乐文件中没有可用的音轨。")
        args+=["-t",f"{length:.6f}",*source(paths[plan.music],loop=True)]
        graph.append(f"[{num}:{track['index']}]{fmt},asetpts=N/SR/TB,atrim=duration={length:.6f},volume={plan.gain:.6f}[bg]")
        graph.append("[main][bg]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[mix]")
        audio="[mix]"
    af=["alimiter=limit=0.96:level=false:latency=true"]
    if plan.fade:
        for mode,start in (("in",0),("out",length-plan.fade)):
            effect=f"fade=t={mode}:st={start:.6f}:d={plan.fade:.6f}"
            vf.append(effect)
            af.append("a"+effect)
    graph.append("[cut]"+",".join(vf)+"[video]")
    graph.append(audio+",".join(af)+"[audio]")
    return [*args,"-filter_complex",";".join(graph),"-map","[video]","-map","[audio]","-map_metadata","-1",
        "-map_chapters","-1","-t",f"{length:.6f}","-c:v","libx264","-preset","veryfast","-crf","18",
        "-pix_fmt","yuv420p","-threads","4","-maxrate","16M","-bufsize","32M","-c:a","aac","-b:a","192k",
        "-ar","48000","-ac","2","-movflags","+faststart","-f","mp4","checked.mp4"]

def watch(job,scratch,length):
    try:
        with (scratch/"progress.txt").open("rb") as f:
            f.seek(max(0,os.fstat(f.fileno()).st_size-2000))
            times=re.findall(rb"out_time_us=(\d+)",f.read(2000))
        if times:
            pct=min(99,int(int(times[-1])/(length*10000)))
            job.stage(f"剪辑与编码  {pct}%")
    except OSError:pass

def checkpoints(sequence,length,fps):
    middle=[s["at"]+s["duration"]/2 for s in sequence]
    if len(middle)>8:middle=[middle[round(i*(len(middle)-1)/7)] for i in range(8)]
    grid=[0,max(0,length-2/fps),*middle]
    if len(sequence)<4:grid+=[length*f for f in (.2,.4,.6,.8)]
    return tuple(sorted({min(int(t*fps),max(0,round(length*fps)-2))/fps for t in grid}))

def export(fs,plan,job):
    job.stage("核对输入和输出")
    target=location(fs,plan.path)
    if plain(target):raise Problem("拒绝覆盖已有文件，请为成片指定新的 MP4 文件名。")
    paths={name:location(fs,name) for name in dict.fromkeys(plan.paths[1:])}
    originals={k:fingerprint(p) for k,p in paths.items()}
    def unchanged():
        for name,original in originals.items():
            if fingerprint(location(fs,name))!=original:raise Problem("编辑过程中有素材被改动，已取消导出。")
        if location(fs,plan.path)!=target or plain(target):raise Problem("输出路径已变化或同名文件已存在。")
    metadata={}
    for name,path in paths.items():
        if name==plan.subtitles:continue
        job.stage(f"读取素材  {len(metadata)+1} / {len(paths)-bool(plan.subtitles)}")
        metadata[name]=probe(job,path)
    sequence,frames,length=layout(plan,metadata)
    cues=[(seg["at"],seg["at"]+seg["duration"],s.caption)
        for s,seg in zip(plan.shots,sequence) if s.caption]
    if plan.subtitles:cues=subtitle_cues(fs.load(plan.subtitles)[1],length)
    argv=command(plan,paths,metadata,sequence,length,cues)
    if sum(len(v)+3 for v in argv)>30600:raise Problem("此剪辑单过长，请拆成两段。")
    unchanged()
    job.check()
    location(fs,plan.path,create=True)
    if shutil.disk_usage(target.parent).free<max(64*1024**2,2200000*length+16000000):
        raise Problem("输出盘可用空间不足，请先释放空间。")
    parent=plain(target.parent)
    with tempfile.TemporaryDirectory(prefix=".gd-render-",dir=target.parent,ignore_cleanup_errors=True) as tmp:
        scratch=Path(tmp)
        if not plain(scratch) or scratch.resolve()!=scratch:raise Problem("临时目录不可用。")
        if cues:write_subs(scratch,cues)
        job.stage("剪辑与编码  0%")
        job.run(argv,cwd=scratch,timeout=3000,tick=lambda:watch(job,scratch,length),
                err="编码未完成，请检查素材能否正常解码、字幕格式和剩余空间。")
        movie=scratch/"checked.mp4"
        job.stage("完整解码校验")
        info=probe(job,movie)
        v=info["video"]
        if (not v or not info["audio"] or (v["width"],v["height"])!=plan.size
            or abs(v["fps"]-plan.fps)>.01 or abs(info["duration"]-length)>max(.08,2/plan.fps)
            or abs(v["duration"]-length)>1.1/plan.fps):
            raise Problem("成片的音视频轨道、尺寸、帧率或时长不符，未保存。")
        job.run(["-xerror",*source(movie),"-map","0:v:0","-map","0:a:0","-f","null","-"],
                timeout=900,err="成片无法通过完整解码校验，未保存。")
        pts=checkpoints(sequence,length,plan.fps)
        result=inspect(job,movie,Plan(plan.path,times=pts),info)
        checksum=hashlib.sha256()
        with movie.open("rb") as fh:
            while buf:=fh.read(1024*1024):
                job.check()
                checksum.update(buf)
        warnings=[]
        if result["audio"].get("sample_is_quiet"):warnings.append("音频抽样接近静音，请确认是否符合预期。")
        dark=[f["seconds"] for f in result["frames"] if f["near_black_pct"]>98]
        if dark:warnings.append(f"以下抽帧接近全黑，请核对是否为淡入或淡出效果 {dark}")
        result.update(verified=True,full_decode=True,sha256=checksum.hexdigest(),timeline=sequence,
            expected_frames=frames,captions=len(cues),music=plan.music or None,warnings=warnings,
            verification="实际 MP4 已完整解码。抽帧来自成片，技术检查不能代替画面、字幕和声音复核。")
        def publish():
            job.stage("核对文件并保存")
            unchanged()
            if not os.path.samestat(parent,plain(target.parent)):raise Problem("输出文件夹发生变化。")
            job.check()
            os.rename(movie,target)  # Windows never replaces another user's existing output.
        job.commit(publish)
        return result

