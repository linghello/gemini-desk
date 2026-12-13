"""Advanced render pipeline. The original renderer retains compatibility with live sessions."""
from dataclasses import replace
from render import (hashlib,os,shutil,tempfile,Path,Problem,plain,Plan,extension,fingerprint,location,
    inspect,probe,source,layout,subtitle_cues,write_subs,command,watch,checkpoints)
from media import Shot

def grouped(job,tmp,plan,paths,metadata,sequence,length,cues):
    names=[]
    for index in range(0,len(sequence),10):
        job.stage(f"分组合成  {index//10+1} / {(len(sequence)+9)//10}")
        part=sequence[index:index+10]
        short=replace(plan,shots=plan.shots[index:index+10],music="",subtitles="",fade=0)
        argv=command(short,paths,metadata,part,sum(x["frames"] for x in part)/plan.fps,[])
        name="group"+str(index)+".mp4"
        argv[-1]=name
        job.run(argv,cwd=tmp,timeout=1500)
        names.append("file "+name)
    (tmp/"groups.txt").write_text("\n".join(names)+"\n",encoding="ascii")
    job.run(["-n","-protocol_whitelist","file","-f","concat","-safe","1","-i","groups.txt","-c","copy","whole.mp4"],cwd=tmp,timeout=300)
    p=tmp/"whole.mp4"
    single=replace(plan,shots=(Shot("base",0,length,None,1,1,"","contain"),))
    seg=[dict(end=length,frames=round(length*plan.fps),still=False,audio=True)]
    return command(single,{**paths,"base":p},{**metadata,"base":probe(job,p)},seg,length,cues)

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
    argv=command(plan,paths,metadata,sequence,length,cues) if len(sequence)<=12 else []
    if sum(len(v)+3 for v in argv)>30600:raise Problem("此剪辑单过长，请拆成两段。")
    unchanged()
    job.check()
    location(fs,plan.path,create=True)
    if shutil.disk_usage(target.parent).free<max(64*1024**2,6800000*length+16000000):
        raise Problem("输出盘可用空间不足，请先释放空间。")
    parent=plain(target.parent)
    with tempfile.TemporaryDirectory(prefix=".gd-render-",dir=target.parent,ignore_cleanup_errors=True) as tmp:
        scratch=Path(tmp)
        if not plain(scratch) or scratch.resolve()!=scratch:raise Problem("临时目录不可用。")
        if cues:write_subs(scratch,cues)
        if not argv:argv=grouped(job,scratch,plan,paths,metadata,sequence,length,cues)
        job.stage("剪辑与编码  0%")
        job.run(argv,cwd=scratch,timeout=3000,tick=lambda:watch(job,scratch,length),
                err="编码未完成，请检查素材能否正常解码、字幕格式和剩余空间。")
        movie=scratch/"checked.mp4"
        if plan.effects or plan.custom_js:
            import drawing
            movie.rename(scratch/"mix.mp4")
            drawing.composite(job,plan,paths,scratch,frames)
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
        result.update(effects=[x["type"] for x in plan.effects],custom_render=bool(plan.custom_js),verified=True,full_decode=True,sha256=checksum.hexdigest(),timeline=sequence,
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

