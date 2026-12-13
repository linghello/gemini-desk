"""ZIP material import. No extraction of source code, scripts, links or nested archives."""
from pathlib import Path
from dataclasses import dataclass
import os,stat,zipfile,tempfile,shutil,struct
import media
from files import MEDIA,IMAGES,Problem,parts,plain

ALLOWED=MEDIA|IMAGES|{".srt",".vtt",".lrc"}
CAP=2*1024**3
@dataclass(frozen=True)
class Import:
    path:str
    target:str
    @property
    def paths(self):return self.path,self.target
    def preview(self):
        return ("仅导入 ZIP 内的图片、音视频和字幕到新目录，不覆盖旧文件。\n目标  "+self.target+
            "\n忽略其他文件，不运行脚本。最多 512 个条目，解压后合计 2 GiB。")

def folder(fs,name,create=False):
    v,rel=fs,name
    if fs.computer:v,rel=fs.resolve(name,directory=True)
    return v.target(rel,directory=True,create=create)

def prepare(fs,name,dest):
    src=media.valid_name(fs,name,{".zip"})
    if not isinstance(dest,str) or not dest or dest in (".","/"):raise Problem("请指定全新的素材目录。")
    dest=dest.replace("\\","/").rstrip("/")
    if fs.computer:
        dest=fs.project_path(dest)
        fs.resolve(dest,directory=True,verify=False)
    else:parts(dest,directory=True)
    if not dest or dest==".":raise Problem("请选择一个新目录。")
    return Import(src,dest)

def entries(fs,plan,z):
    out=[];names=set();total=0
    if len(z.infolist())>512:raise Problem("ZIP 不能超过 512 项。")
    for it in z.infolist():
        name=it.orig_filename.replace("\\","/")
        if not it.flag_bits&0x800 and not name.isascii():
            try:name=name.encode("cp437").decode("gb18030")
            except UnicodeError:pass
        if it.is_dir():name=name.rstrip("/")
        if (it.flag_bits&1 or stat.S_IFMT(it.external_attr>>16) not in (0,stat.S_IFDIR,stat.S_IFREG)
            or it.external_attr&0x400 or it.compress_type not in (0,8)
            or not name or name.startswith("/") or any(t in ("",".","..") for t in name.split("/"))):
            raise Problem("ZIP 含有加密、链接、特殊文件或不安全的路径。")
        if name.startswith("__MACOSX/") or name.endswith(".DS_Store"):continue
        parts(name,directory=True)
        ext=media.extension(name)
        if it.is_dir() or ext not in ALLOWED:continue
        final=plan.target+"/"+name
        media.valid_name(fs,final,ALLOWED)
        if name.casefold() in names:raise Problem("ZIP 包含重名素材。")
        names.add(name.casefold())
        total+=it.file_size
        limit=16*1024**2 if ext in IMAGES else (256*1024 if ext not in MEDIA else CAP)
        if total>CAP or it.file_size>limit or it.file_size>max(8*1024**2,it.compress_size*300):
            raise Problem("ZIP 解压大小、文件大小或压缩比超过上限。")
        out.append((name,it))
    if not out:raise Problem("压缩包里没有支持的图片、视频、音频或字幕。")
    return out,total

def unpack(fs,plan,job,preview=False):
    source=media.location(fs,plan.path)
    stamp=media.fingerprint(source)
    if stamp[2]>CAP:raise Problem("ZIP 最大 2 GiB。")
    target=folder(fs,plan.target)
    if plain(target) and not preview:raise Problem("目标目录已存在，请换用新名称。")
    try:
        with source.open("rb") as f:
            f.seek(max(0,stamp[2]-65557))
            tail=f.read()
            idx=tail.rfind(b"PK\x05\x06")
            if idx<0 or idx+22>len(tail):raise Problem("ZIP 目录无效。")
            _,disk,base,n,cnt,size,off,comment=struct.unpack_from("<4s4H2LH",tail,idx)
            if disk or base or n!=cnt or cnt>512 or size>2**22 or idx+22+comment!=len(tail):
                raise Problem("不支持分卷、超大目录或异常 ZIP。")
            with zipfile.ZipFile(f) as z:
                items,total=entries(fs,plan,z)
                data=dict(path=plan.target,items=[plan.target+"/"+n for n,_ in items],
                    count=len(items),bytes=total,skipped=len(z.infolist())-len(items))
                if preview:return data
                parent=folder(fs,Path(plan.target).parent.as_posix(),True)
                before=plain(parent)
                if shutil.disk_usage(parent).free<total+32*1024**2:raise Problem("磁盘空间不足。")
                with tempfile.TemporaryDirectory(dir=parent,prefix=".gd-import-") as temp:
                    staging=Path(temp)/"content"
                    staging.mkdir()
                    for i,(name,it) in enumerate(items,1):
                        job.stage(f"导入素材  {i} / {len(items)}")
                        dst=staging/name
                        dst.parent.mkdir(exist_ok=True,parents=True)
                        if dst.resolve()!=dst or not dst.is_relative_to(staging):raise Problem("素材路径异常。")
                        with z.open(it) as src,dst.open("xb") as output:
                            while block:=src.read(1024*1024):
                                job.check()
                                output.write(block)
                        if dst.stat().st_size!=it.file_size:raise Problem("解压大小校验失败。")
                    def publish():
                        job.check()
                        if (media.fingerprint(media.location(fs,plan.path))!=stamp or folder(fs,plan.target)!=target
                            or not os.path.samestat(before,plain(parent)) or plain(target)):raise Problem("素材或目标位置发生变化。")
                        os.rename(staging,target)
                    job.commit(publish)
                return dict(data,verified=True)
    except (zipfile.BadZipFile,NotImplementedError,RuntimeError,UnicodeError,EOFError):
        raise Problem("ZIP 已损坏或不支持此压缩方式。") from None

