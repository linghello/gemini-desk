"""Small, Windows-specific file capability. No shell, deletion, or project switching."""
from __future__ import annotations
import ast
import hashlib
import json
import os
import secrets
import stat
import tempfile
import time
import unicodedata
from pathlib import Path, PureWindowsPath

LIMIT = 256 * 1024
IMAGES={".png",".jpg",".jpeg",".webp",".bmp",".gif"}
VIDEO = {".mp4",".mov",".m4v",".webm",".mkv",".avi",".mpg",".mpeg",".mts",".m2ts",".flv"}
AUDIO = {".mp3",".wav",".aac",".m4a",".flac",".ogg",".opus",".weba",".aif",".aiff"}
MEDIA = VIDEO | AUDIO
TEXT = set(("srt vtt lrc ass mdx ndjson glsl wgsl frag vert hlsl shader gradle zig "
            "txt md markdown rst log csv tsv json jsonl yaml yml toml xml html htm "
            "css scss less svg js mjs cjs ts tsx jsx vue svelte py pyi go java kt kts "
            "c cpp h hpp cs rs sql lua gd tscn tres gdshader gdshaderinc gdextension uid import rb swift dart r tex ini "
            "cfg conf properties sh ps1 bat cmd php ipynb proto graphql").split())
NAMES = {"readme", "license", "makefile", "dockerfile", "cmakelists.txt", "project.godot"}
BLOCK = {"node_modules", "__pycache__", "venv", "id_rsa", "id_ed25519", "desktop.ini",
         "credentials.json", "secrets.json", "auth.json", "token.json", "ntuser.dat",
         "service-account.json","private_key.json","passwords.txt","tokens.json","auth.sqlite3"}
class Problem(Exception):
    pass

def parts(name, directory=False, image=False, media=False):
    if directory and name in (".", ""):
        return ()
    if not isinstance(name, str) or len(name) > 200:
        raise Problem("需要 1 至 200 个字符的相对路径。")
    bits = name.replace("\\", "/").split("/")
    if len(bits) > 12:
        raise Problem("目录层级过深。")
    for s in bits:
        if (not s or s.startswith(".") or s.endswith(".") or s != s.strip()
                or any(c in '<>:"|?*~' or unicodedata.category(c) in {"Cc", "Cf", "Cs"} for c in s)
                or s.casefold() in BLOCK or s.lower().startswith(("client_secret_", "service_account_")) or PureWindowsPath(s).is_reserved()
                or s.split(".")[0].rstrip().upper() in {"CONIN$", "CONOUT$"}):
            raise Problem("仅允许工作区内的普通相对路径，不能使用隐藏目录或设备名。")
    if image and Path(bits[-1]).suffix.lower() not in IMAGES:
        raise Problem("请选择 PNG、JPEG、WebP、BMP 或 GIF 图片。")
    if media and Path(bits[-1]).suffix.lower() not in MEDIA|{".zip"}:
        raise Problem("不支持此影音格式。请使用本地视频或音频文件。")
    if not directory and not image and not media and bits[-1].casefold() not in NAMES and Path(bits[-1]).suffix[1:].lower() not in TEXT:
        raise Problem("当前工具不支持该文件格式。请保留原扩展名，勿通过改名绕过限制。")
    return tuple(bits)

def plain(p):
    try:
        st = p.lstat()
    except FileNotFoundError:
        return None
    if (stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400
            or (not stat.S_ISDIR(st.st_mode) and (not stat.S_ISREG(st.st_mode) or st.st_nlink > 1))):
        raise Problem("禁止链接、重解析点、硬链接和特殊文件。")
    return st

def digest(data):
    return hashlib.sha256(data).hexdigest()

def atomic(target, data, replace):
    with tempfile.NamedTemporaryFile(prefix=".gd-", dir=target.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        if replace:
            os.replace(tmp, target)
        else:
            os.rename(tmp, target)  # Windows: fail if another file arrived first.
    finally:
        tmp.unlink(missing_ok=True)

class Workspace:
    computer = False

    def check_entry(self, path, st):
        pass

    def backup_label(self, name):
        return name

    def verify(self):
        self.target(".", directory=True)

    def __init__(self, root, backup, create=True):
        self.root = Path(root).absolute()
        self.backup = Path(backup).absolute()
        for d in (self.root, self.backup):
            if d == self.backup or create:
                d.mkdir(parents=True, exist_ok=True)
            plain(d)
            if not d.is_dir() or d.resolve() != d:
                raise Problem("工作目录或备份目录不能经过重解析点。")
        if self.backup.is_relative_to(self.root) or self.root.is_relative_to(self.backup):
            raise Problem("备份必须与工作区分离。")
        s = self.root.stat()
        self.identity = s.st_dev, s.st_ino

    def target(self, name, directory=False, create=False, image=False, media=False):
        bits = parts(name, directory, image, media)
        p = self.root
        root_stat = plain(p)
        if not root_stat or (root_stat.st_dev, root_stat.st_ino) != self.identity or p.resolve() != p:
            raise Problem("工作区被移走或替换，请检查后重开。")
        for i, bit in enumerate(bits):
            p = p / bit
            st = plain(p)
            self.check_entry(p, st)
            is_dir = directory or i < len(bits)-1
            if not st and create and is_dir:
                p.mkdir()
                st = plain(p)
            if st and stat.S_ISDIR(st.st_mode) != is_dir:
                raise Problem("文件和目录类型不匹配。")
            if p.resolve() != p or not p.resolve().is_relative_to(self.root):
                raise Problem("路径超出工作区。")
        return p

    def load(self, name):
        p = self.target(name)
        st = plain(p)
        if not st or st.st_size > LIMIT:
            raise Problem("文件不存在或超过 256 KiB。")
        with p.open("rb") as f:
            if not os.path.samestat(st, os.fstat(f.fileno())):
                raise Problem("文件在读取时发生了变化。")
            data = f.read(LIMIT + 1)
        if len(data) > LIMIT or b"\x00" in data:
            raise Problem("文件过大或包含二进制数据。")
        try:
            return data, data.decode("utf-8-sig")
        except UnicodeError:
            raise Problem("请先在本机将文件转换为 UTF-8。") from None

    def listing(self, name=".", recursive=False):
        out, todo = [], [self.target(name, directory=True)]
        visits = 0
        while todo:
            base = todo.pop(0)
            try:
                self.target(base.relative_to(self.root).as_posix(), directory=True)
                scan = os.scandir(base)
            except (Problem,OSError):
                if base == self.root or base == self.root/name:raise
                continue
            with scan:
                for entry in scan:
                    p = Path(entry.path)
                    visits += 1
                    if visits > 1500 or len(out) >= 350:
                        return {"items": sorted(out), "truncated": True}
                    rel = p.relative_to(self.root).as_posix()
                    try:
                        meta = plain(p)
                        if not meta:
                            continue
                        folder = stat.S_ISDIR(meta.st_mode)
                        self.target(rel, directory=folder, image=not folder and p.suffix.lower() in IMAGES,
                                    media=not folder and p.suffix.lower() in MEDIA|{".zip"})
                        if folder and recursive:
                            todo.append(p)
                        out.append(rel + ("/" if folder else ""))
                    except (Problem, OSError):
                        continue
        return {"items": sorted(out), "truncated": False}

    def read(self, name, start=1, count=300):
        if not 1 <= start <= 1_000_000 or not 1 <= count <= 1000:
            raise Problem("起始行从 1 开始，单次可读 1 到 1000 行。")
        raw, s = self.load(name)
        lines = s.splitlines(keepends=True)
        text = "".join(lines[start-1:start-1+count])
        if len(text) > 48000:
            raise Problem("所选内容超过 48000 字符，请减少行数。")
        return dict(path=name, sha256=digest(raw), total_lines=len(lines), first_line=start, text=text)

    def save(self, name, content, expected=""):
        data = content.encode("utf-8")
        if b"\0" in data or len(data) > LIMIT:
            raise Problem("仅支持 256 KiB 以内的 UTF-8 文本。")
        p = self.target(name)
        exists = plain(p) is not None
        if exists and not expected:
            raise Problem("同名文件已存在。先读取，再用返回的 sha256 更新。")
        if expected and not exists:
            raise Problem("原文件已不存在。")
        if exists:
            before, _ = self.load(name)
            if digest(before) != expected:
                raise Problem("文件已变化，请重新读取再提交。")
            if not plain(self.backup) or self.backup.resolve() != self.backup:
                raise Problem("备份目录不可用。")
            key = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(4)
            folder = self.backup / key
            folder.mkdir()
            (folder / "original.bin").write_bytes(before)
            (folder / "path.txt").write_text(self.backup_label(name), encoding="utf-8")
        p = self.target(name, create=True)
        if exists and self.load(name)[0] != before:
            raise Problem("原文件已变化，取消写入。")
        atomic(p, data, exists)
        if self.load(name)[0] != data:
            raise Problem("保存后的校验未通过，请在本机核对。")
        return {"path": name, "bytes": len(data), "sha256": digest(data), "verified": True}

    def edit(self, name, old, new, expected):
        raw, text = self.load(name)
        if not expected or digest(raw) != expected:
            raise Problem("版本不符，请重新读取文件。")
        if not old or text.count(old) != 1:
            raise Problem("原文必须恰好出现一次，请调整匹配范围。")
        prefix = "\ufeff" if raw.startswith(b"\xef\xbb\xbf") else ""
        return self.save(name, prefix+text.replace(old, new, 1), expected)

    def check(self, name):
        raw, text = self.load(name)
        ext = Path(name).suffix.lower()
        try:
            if ext in (".py", ".pyi"):
                ast.parse(text, filename="<workspace>")
            elif ext == ".json":
                json.loads(text, parse_constant=lambda x: (_ for _ in ()).throw(ValueError("JSON 数字非法")))
            else:
                raise Problem("仅支持 Python 与 JSON 的静态语法检查，不执行代码。")
        except (SyntaxError, json.JSONDecodeError, ValueError, RecursionError) as e:
            return dict(valid=False, line=getattr(e,"lineno",0), reason=str(e)[:200])
        return dict(valid=True, sha256=digest(raw), executed=False)
