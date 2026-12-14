"""Interactive, single-use Windows PowerShell requests. No sandbox."""
import base64
import os
import subprocess
import threading
import unicodedata
from pathlib import Path
from files import Problem

HINT = ("此电脑模式下 run_shell 的 command 可用 ps: 后接完整 Windows PowerShell，"
        "每条需本机单独批准，cwd 可用项目或 C:/。整理或清理先只读列出计划，再另行申请修改。"
        "用 Get-Command -CommandType Application 查询工具，按用户要求把名称、绝对路径、版本记入项目 TOOLS.md，复用前核对。")


def directory(fs, name):
    volume, rel = fs.resolve(name, directory=True)
    path = volume.target(rel, directory=True)
    if not path.is_dir():
        raise Problem("工作目录不存在。")
    return path


def prepare(fs, cwd, script):
    if not fs.computer:
        raise Problem("完整 PowerShell 仅在此电脑模式下逐条审批。")
    if (not script.strip() or len(script.encode("utf-16-le")) > 16000 or
            any(c not in "\n\t" and unicodedata.category(c) in ("Cc","Cf","Zl","Zp") for c in script+cwd)):
        raise Problem("命令不能为空、超过 8000 个 UTF-16 单位或包含不可见控制符。")
    name = fs.project_path(cwd)
    if name in ("", "."):
        raise Problem("请指定已开放的工作目录，例如 C:/。")
    directory(fs, name)
    return name, script


def execute(gate, request):
    try:
        cwd, script = request.args
        path = directory(request.workspace, cwd)
        exe = Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
        prefix = "[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)\n$ProgressPreference='SilentlyContinue'\n$ErrorActionPreference='Stop'\n"
        code = base64.b64encode((prefix+script).encode("utf-16-le")).decode("ascii")
        with gate.mutex:
            if not gate.allowed(request) or request.auto:
                gate.finish(request,"denied")
                return
            proc = subprocess.Popen([str(exe), "-NoLogo", "-NoProfile", "-NonInteractive",
                "-OutputFormat", "Text", "-EncodedCommand", code], cwd=path,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW)
        output = bytearray()
        def drain():
            with proc.stdout as stream:
                while block := stream.read1(8192):
                    output.extend(block[:max(0,32769-len(output))])
        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        try:
            proc.wait(timeout=120)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            gate.finish(request,"failed",{"error":"PowerShell 超过 120 秒，子进程可能仍在运行。请核查后再试。"})
            return
        reader.join(1)
        gate.finish(request,"completed",dict(exit_code=proc.returncode,
            stdout=output[:32768].decode("utf8","replace"),stderr="",
            truncated=len(output)>32768 or reader.is_alive()))
    except Exception as exc:
        gate.finish(request,"failed",{"error":"PowerShell 执行异常，请先核实实际更改。","type":type(exc).__name__})
