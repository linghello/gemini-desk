"""Opt-in Windows fixed volumes. No remote API may add a drive or change permissions."""
from __future__ import annotations
import ctypes
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from files import Workspace, Problem, digest, parts, plain
import operations

LABEL = "此电脑"
# Not a substitute for review. The approval dialog shows the actual path for every request.
PRIVATE = frozenset(x.casefold() for x in (
    "Windows", "Windows.old", "WinNT", "WindowsApps", "Windows Kits", "Windows Defender",
    "ProgramData", "Program Files", "Program Files (x86)", "Program Files (Arm)", "Common Files",
    "Boot", "EFI", "Recovery", "System Volume Information", "Config.Msi", "WpSystem",
    "PerfLogs", "MSOCache", "Documents and Settings", "AppData", "Application Data",
    "Local Settings", "Start Menu", "Startup", "启动", "启动文件夹", "WindowsPowerShell",
    "PowerShell", "PowerShell_ISE", "SendTo", "Recent", "MicrosoftEdgeBackups",
    "User Data", "Browser Data", "Firefox", "Chrome", "Chromium", "Thorium", "BraveSoftware",
    "Edge", "Opera Software", "Mozilla", "WebView2", "EBWebView", "Profile Data",
    "Credentials", "Credential Store", "Cookies", "Login Data", "Web Data", "Local State",
    "Passwords", "Secrets", "Private Keys", "Keychains", "Personal Vault", "个人保管库",
    "GeminiDesk", "GeminiBridge", "Gemini-Bridge", "GeminiDesk-Recovery.zip",
    "启动 Gemini Desk.cmd", "ngrok", "ngrok.yml", "ngrok.yaml", "ngrok.dpapi",
    "autorun.inf", "boot.ini", "win.ini", "system.ini", "ntuser.ini", "ntuser.dat",
    "id_rsa", "id_ed25519", "id_dsa", "id_ecdsa", "_netrc", "ssh", "gpg", "gnupg",
    "Kubernetes", "DockerDesktop", "service_account", "auth", "login data for account",
    "Bitwarden", "1Password", "KeePass", "KeePassXC", "wallets", "wallet.dat", "KWallet",
))
CREDENTIAL = re.compile(
    r"(?:^|[\W_])(?:credentials?|secrets?|tokens?|passwords?|passwd|passphrase|cookies?|"
    r"access[_ -]?keys?|api[_ -]?keys?|private[_ -]?keys?|client[_ -]?secret|"
    r"service[_ -]?account|session[_ -]?(?:keys?|tokens?)|auth(?:entication)?|oauth2?|"
    r"keyring|mnemonic|recovery[_ -]?codes?|seed[_ -]?phrase|id_(?:rsa|dsa|ecdsa|ed25519))"
    r"(?=$|[\W_])|密码|令牌|密钥|助记词|验证码|私钥|凭据",re.I)
SYSTEM_PATHS = tuple(Path(os.environ[k]).absolute() for k in (
    'SystemRoot','ProgramFiles','ProgramFiles(x86)','ProgramData','APPDATA','LOCALAPPDATA',
    'CODEX_HOME','ALLUSERSPROFILE') if os.environ.get(k))
HOME = Path.home().absolute()
HERE = Path(__file__).absolute().parent

def volume_info(drive, *, visible_only=False):
    """Return the Windows volume GUID and root identity, or reject the device."""
    if os.name!='nt' or not re.fullmatch('[A-Z]:',drive):
        raise Problem("只能选择 Windows 本机固定盘。")
    path=Path(drive+"\\")
    k=ctypes.windll.kernel32
    volume=ctypes.create_unicode_buffer(260)
    device=ctypes.create_unicode_buffer(4096)
    if (k.GetDriveTypeW(str(path))!=3 or
        not k.QueryDosDeviceW(drive,device,len(device)) or
        not device.value.casefold().startswith("\\device\\") or
        not k.GetVolumeNameForVolumeMountPointW(str(path),volume,len(volume))):
        raise Problem("固定盘不可用，请重新确认工作区。")
    stat=plain(path)
    if not stat or not path.is_dir() or path.resolve()!=path or not stat.st_ino:
        raise Problem("固定盘已变化，请在电脑上重新选择。")
    if visible_only and getattr(stat, "st_file_attributes", 0) & 0x2:  # FILE_ATTRIBUTE_HIDDEN
        raise Problem("磁盘空间查询不访问隐藏盘。")
    return path,(stat.st_dev,stat.st_ino,volume.value.casefold())

def fixed_volumes():
    found={}
    for raw in os.listdrives():
        letter=Path(raw).drive.upper()
        try: found[letter]=list(volume_info(letter)[1])
        except (OSError,Problem):continue
    if not found:raise Problem("没有可用的本地固定盘。")
    return dict(sorted(found.items()))

_DRIVE_LETTER = re.compile(r"[A-Za-z]:(?:[/\\])?")
_VOLUME_GUID = re.compile(r"\\\\\?\\volume\{[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\}\\", re.I)


@dataclass(frozen=True)
class DiskSpaceScope:
    volumes: tuple[tuple[str, tuple[int, int, str]], ...]
    project_identity: tuple[int, int] | None

    @property
    def drives(self):
        return tuple(drive for drive, _ in self.volumes)

    @property
    def grant_key(self):
        # An exact set of approved volume identities, not just their letters.
        # Keep the volume GUIDs and filesystem identities out of the grant UI.
        return "disk-set:" + digest(json.dumps([self.volumes, self.project_identity]).encode("ascii"))


def _hidden_drives_mask():
    """Honor Explorer's hidden/blocked-letter policies without exposing registry data."""
    if os.name != "nt":
        raise Problem("磁盘空间查询仅支持 Windows。")
    import winreg

    mask = 0
    path = r"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer"
    try:
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                key = winreg.OpenKey(hive, path)
            except FileNotFoundError:
                continue
            with key:
                for name in ("NoDrives", "NoViewOnDrive"):
                    try:
                        value, kind = winreg.QueryValueEx(key, name)
                    except FileNotFoundError:
                        continue
                    if kind != winreg.REG_DWORD or not isinstance(value, int):
                        raise Problem("无法核对 Windows 盘符可见性设置。")
                    mask |= value
    except OSError:
        raise Problem("无法核对 Windows 盘符可见性设置。") from None
    return mask


def _volume_disk_usage(guid):
    """Query the verified volume, never a remappable letter or a user-supplied path."""
    if os.name != "nt" or not _VOLUME_GUID.fullmatch(guid):
        raise Problem("不是已确认的 Windows 固定盘。")
    read = ctypes.windll.kernel32.GetDiskFreeSpaceExW
    ptr = ctypes.POINTER(ctypes.c_uint64)
    read.argtypes = (ctypes.c_wchar_p, ptr, ptr, ptr)
    read.restype = ctypes.c_int
    total, free = ctypes.c_uint64(), ctypes.c_uint64()
    # Keep total and free in the same (caller-visible) quota scope.
    if not read(guid, ctypes.byref(free), ctypes.byref(total), None) or free.value > total.value:
        raise Problem("无法读取固定盘的空间，请检查 Windows 磁盘状态。")
    return total.value, free.value


def protect(root,bits):
    # Check names before creating any directories or asking Windows to open the target.
    folded=tuple(x.casefold() for x in bits)
    for name in folded:
        if (name in PRIVATE or name.startswith(("$","windows.old.")) or CREDENTIAL.search(name)
                or name.endswith((".pem",".key",".pfx",".p12",".kdbx",".jks",".ppk",".dpapi"))):
            raise Problem("此电脑模式不开放系统、应用、浏览器或凭据路径。")
    if "codex" in folded:
        if any(a=="codex" and b in ("home","worktrees") for a,b in zip(folded,folded[1:])):
            raise Problem("该路径属于受保护的应用数据。")
        if "work" in folded and root.joinpath(*bits).is_relative_to(HOME/"Documents"/"Codex"):
            raise Problem("此处是应用的临时工作目录。")
    p=root.joinpath(*bits)
    if any(p==x or p.is_relative_to(x) for x in (*SYSTEM_PATHS,HERE)):
        raise Problem("请勿访问系统或应用目录。")
    if folded and folded[0] in ("users","用户") and len(bits)>1:
        if p!=HOME and not p.is_relative_to(HOME):
            raise Problem("仅允许当前 Windows 用户的普通文件。")
    if HOME.parent!=HOME and p.is_relative_to(HOME.parent) and p!=HOME.parent and not p.is_relative_to(HOME):
        raise Problem("不开放其他用户的目录。")

def split_path(name,*,directory=False,image=False,media=False):
    if directory and name in (".",""):
        return None,"."
    if isinstance(name,str):
        # Drive-relative paths such as D:foo are never allowed.
        normalized=name.replace("\\","/")
        if directory and re.fullmatch("[a-zA-Z]:/?",normalized):return normalized[:2].upper(),"."
        if re.match("^[a-zA-Z]:/",normalized):
            rel=normalized[3:]
            if directory and rel.endswith("/"):rel=rel[:-1]
            if not rel or rel==".":raise Problem("请使用盘符或盘符下的普通路径。")
            parts(rel,directory=directory,image=image,media=media)
            return normalized[:2].upper(),rel
    raise Problem("此电脑模式下，先用 list_files('.') 查看盘符，再使用 D:/项目/文件.txt 这样的路径。")

class Volume(Workspace):
    """A single verified local drive. Its backup lives inside the protected app state."""
    def __init__(self, letter, expected, base):
        self.letter=letter
        self.root,actual=volume_info(letter)
        if actual!=tuple(expected):raise Problem("磁盘与确认时不一致，请重新选择。")
        self.volume=actual
        self.identity=actual[:2]
        self.backup=base/letter[0]
        self.backup.mkdir(parents=True,exist_ok=True)
        if not plain(self.backup) or self.backup.resolve()!=self.backup or not self.backup.is_dir():
            raise Problem("备份目录不可用。")
        if self.backup.is_relative_to(self.root):
            # No reachable workspace path may contain a backup, even on the Windows volume.
            try:protect(self.root,self.backup.relative_to(self.root).parts)
            except Problem:pass
            else:raise Problem("备份必须放在受保护的独立位置。")

    def verify(self):
        if volume_info(self.letter)!=(self.root,self.volume):
            raise Problem("磁盘已更换，请在电脑上重新选择。")

    def validate(self,rel,directory=False,image=False,media=False):
        protect(self.root,parts(rel,directory=directory,image=image,media=media))

    def target(self,name,directory=False,create=False,image=False,media=False):
        self.validate(name,directory,image,media)
        return super().target(name,directory,create,image,media)

    def check_entry(self,path,st):
        # Drive roots themselves can legitimately carry these attributes.
        if st and getattr(st,"st_file_attributes",0)&(0x2|0x4|0x1000|0x40000|0x400000):
            raise Problem("此电脑模式不开放隐藏、系统或未下载的文件。")

    def backup_label(self,name):
        return self.letter+"/"+name

class Computer:
    computer=True
    root=LABEL
    def __init__(self,drives,backup,project=None):
        if not isinstance(drives,dict) or not drives or len(drives)>26:raise Problem("请选择可用的固定盘。")
        self.backup=Path(backup).absolute()
        self.mounts={}
        for letter,expected in sorted(drives.items()):
            self.mounts[letter]=Volume(letter,expected,self.backup)
        self.drives={letter:list(v.volume) for letter,v in self.mounts.items()}
        self.project=None
        self.project_identity=None
        if project:
            v,rel=self.resolve(project,directory=True)
            if rel==".":raise Problem("请选择一个项目文件夹，不能自动授权整个盘符。")
            folder=v.target(rel,directory=True)
            st=plain(folder)
            if not st or not folder.is_dir() or not st.st_ino:
                raise Problem("项目工作区不存在。")
            self.project=v.letter+"/"+rel
            self.project_identity=(st.st_dev,st.st_ino)

    def in_project(self,paths):
        """Paths already passed split_path/protect. Recheck the directory's identity, even for aliases."""
        if not self.project or not paths:return False
        base=PureWindowsPath(self.project)
        for name in paths:
            path=PureWindowsPath(name)
            if not path.is_relative_to(base):return False
            prefix=PureWindowsPath(*path.parts[:len(base.parts)]).as_posix()
            v,rel=self.resolve(prefix,directory=True)
            st=plain(v.target(rel,directory=True))
            if not st or (st.st_dev,st.st_ino)!=self.project_identity:
                raise Problem("项目文件夹已被替换，请重新选择项目。")
        return True

    def project_path(self,name):
        if not self.project or re.match(r"^[A-Za-z]:",name):
            return name
        if name in ("","."):
            return self.project
        return self.project.rstrip("/")+"/"+name

    def verify(self):
        for v in self.mounts.values():v.verify()
        if self.project:self.in_project((self.project,))

    def disk_space_scope(self, requested):
        if (not isinstance(requested, (list, tuple)) or not 1 <= len(requested) <= 26
                or not all(isinstance(d, str) and _DRIVE_LETTER.fullmatch(d) for d in requested)):
            raise Problem("请明确提供要查询的盘符，如 ['C:', 'D:']。不接受整机、路径或通配符。")
        drives = sorted({drive[:2].upper() for drive in requested})
        if not all(drive in self.mounts for drive in drives):
            raise Problem("只能查询此连接已确认的可见本机固定盘。")
        if self.project:
            self.in_project((self.project,))
        hidden = _hidden_drives_mask()
        volumes = []
        for drive in drives:
            if hidden & (1 << (ord(drive[0]) - ord("A"))):
                raise Problem("只能查询此连接已确认的可见本机固定盘。")
            mount = self.mounts[drive]
            try:
                root, identity = volume_info(drive, visible_only=True)
            except (OSError, Problem):
                raise Problem("指定固定盘不可用，请在电脑上核对所选磁盘。") from None
            if (root, identity) != (mount.root, mount.volume) or not _VOLUME_GUID.fullmatch(identity[-1]):
                raise Problem("固定盘与确认时不一致，请在电脑上重新确认。")
            volumes.append((drive, identity))
        return DiskSpaceScope(tuple(volumes), self.project_identity)

    def disk_space(self, scope):
        if self.disk_space_scope(scope.drives) != scope:
            raise Problem("盘符或项目身份已变化，请重新提交并审批。")
        rows = []
        for drive, (_, _, guid) in scope.volumes:
            total, free = _volume_disk_usage(guid)
            rows.append({"drive": drive, "total_bytes": total,
                         "used_bytes": total - free, "free_bytes": free})
        if self.disk_space_scope(scope.drives) != scope:
            raise Problem("查询期间盘符或项目身份已变化。未返回任何容量数据。")
        return {"drives": rows}

    def resolve(self,name,directory=False,image=False,verify=True,media=False):
        drive,rel=split_path(name,directory=directory,image=image,media=media)
        v=self.mounts.get(drive)
        if not v:raise Problem("请指定已确认的盘符和路径，例如 D:/项目。")
        v.validate(rel,directory=directory,image=image,media=media)
        if verify:v.verify()
        return v,rel

    def validate(self,op,args):
        if op=="listing" and args[0] in ("","."):return
        if op=="search" and args[0] in ("","."):
            raise Problem("搜索时请指定一个磁盘或目录，例如 search_text(query='demo', path='D:/项目')。")
        v,rel=self.resolve(args[0],directory=op in ("listing","shell","search"),image=op=="image",verify=False)
        if op=="shell":
            cmd,extra=operations.parse(args[1])
            if extra!=".":
                target=(Path(rel)/extra).as_posix()
                v.validate(target,directory=cmd=="Get-ChildItem",image=Path(extra).suffix.lower() in operations.IMAGES,
                           media=Path(extra).suffix.lower() in operations.MEDIA)

    def listing(self,name=".",recursive=False):
        if name in ("","."):
            return {"items":[d+"/" for d in self.mounts],"truncated":False,
                "scope":"此电脑 · 跨项目手动批准","project":self.project,
                "next":"跨盘请使用带盘符的路径。设置项目工作区后，相对路径指向该项目。"}
        v,rel=self.resolve(name,directory=True)
        data=v.listing(rel,recursive)
        data["items"]=[v.letter+"/"+n for n in data["items"]]
        data.update(scope="此电脑",project=self.project,drives=[d+"/" for d in self.mounts],
            next="项目内使用相对路径。访问其他目录可传 D:/素材 等完整路径，需另行批准。")
        return data

    def load(self,name):
        v,rel=self.resolve(name)
        return v.load(rel)

    def execute(self,op,args):
        self.validate(op,args)
        if op=="listing":return self.listing(*args)
        v,rel=self.resolve(args[0],directory=op in ("shell","search"),image=op=="image")
        if op in ("image","search","shell"):
            data=getattr(operations,op)(v,rel,*args[1:])
        else:
            data=getattr(v,op)(rel,*args[1:])
        prefix=v.letter+"/"
        if "path" in data:data["path"]=prefix+rel
        if op=="search":
            for hit in data["hits"]:hit["path"]=prefix+hit["path"]
        if op=="shell":
            data["cwd"]=prefix+("" if rel=="." else rel)
            if data.get("command")=="Get-Location" and not data.get("exit_code"):
                data["stdout"]=data["cwd"]
        return data
