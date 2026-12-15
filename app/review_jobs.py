"""Reviewed project processes, local web preview, and persistent task control."""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

from files import Problem, digest, parts, plain
import desktop_ops
import godot_ops


def _valid_argv(argv):
    return (isinstance(argv, list) and 1 <= len(argv) <= 64
            and all(isinstance(arg, str) and arg and len(arg) <= 4000
                    and not any(ord(c) < 32 for c in arg) for arg in argv))


def _package_scripts(package):
    st = plain(package)
    if not st or not package.is_file() or st.st_size > 1024 * 1024:
        return {}
    try:
        raw = json.loads(package.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    scripts = raw.get("scripts") if isinstance(raw, dict) else None
    return scripts if isinstance(scripts, dict) else {}


def list_presets(root):
    base = Path(root)
    presets = {}
    source = []
    config = base / "desk.tasks.json"
    if config.is_file():
        st = plain(config)
        if not st or st.st_size > 65536:
            raise Problem("desk.tasks.json 无效或超过 64 KiB。")
        try:
            raw = json.loads(config.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise Problem("desk.tasks.json 不是有效 JSON。") from exc
        if not isinstance(raw, dict):
            raise Problem("desk.tasks.json 需要对象。")
        body = raw.get("tasks") if isinstance(raw.get("tasks"), dict) else (
            raw.get("presets") if isinstance(raw.get("presets"), dict) else raw)
        if not isinstance(body, dict) or len(body) > 30:
            raise Problem("工作区预设最多 30 个。")
        for name, spec in body.items():
            if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,39}", name)
                    or not isinstance(spec, dict) or not set(spec) <= {"argv", "timeout", "cwd"}):
                raise Problem("预设任务格式无效：" + str(name)[:40])
            argv, timeout, cwd = spec.get("argv"), spec.get("timeout", 300), spec.get("cwd", ".")
            if not _valid_argv(argv) or type(timeout) is not int or not 1 <= timeout <= 7200 or not isinstance(cwd, str):
                raise Problem("预设任务参数无效：" + name)
            parts(cwd, directory=True)
            presets[name] = {"argv": list(argv), "timeout": timeout, "cwd": cwd, "source": "desk.tasks.json"}
        source.append("desk.tasks.json")
    scripts = _package_scripts(base / "package.json")
    npm = "npm.cmd" if os.name == "nt" else "npm"
    for name in ("test", "build", "lint", "dev", "start"):
        if isinstance(scripts.get(name), str) and name not in presets:
            presets[name] = {"argv": [npm, "run", name],
                             "timeout": 600 if name in ("dev", "start") else 300,
                             "cwd": ".", "source": "package.json scripts"}
    if "pytest" not in presets and any((base / marker).exists() for marker in ("pyproject.toml", "pytest.ini", "tests")):
        presets["pytest"] = {"argv": [sys.executable, "-m", "pytest", "-q"], "timeout": 300,
                             "cwd": ".", "source": "Python project detection"}
    return {"root": str(base), "presets": presets, "sources": source or ["自动检测"], "config": "desk.tasks.json"}


def validate_run(payload, root=None):
    if not isinstance(payload, dict) or not set(payload) <= {
            "argv", "preset", "timeout", "priority", "idempotency_key", "cwd"}:
        raise Problem("run 参数包含未知字段。")
    preset_name = payload.get("preset", "")
    if not isinstance(preset_name, str):
        raise Problem("preset 需要任务名称。")
    preset = None
    if preset_name:
        if "argv" in payload or not isinstance(root, (str, Path)):
            raise Problem("preset 不能与 argv 同用，并需要当前工作区。")
        catalog = list_presets(root)["presets"]
        preset = catalog.get(preset_name)
        if not preset:
            raise Problem("未找到预设任务：" + preset_name[:40])
        argv = list(preset["argv"])
        timeout = payload.get("timeout", preset["timeout"])
        default_cwd = preset.get("cwd", ".")
    else:
        argv = payload.get("argv")
        timeout = payload.get("timeout", 120)
        default_cwd = "."
    priority = payload.get("priority", 0)
    if not _valid_argv(argv):
        raise Problem("需要非空的 argv 参数数组。")
    if type(timeout) is not int or not 1 <= timeout <= 7200:
        raise Problem("任务超时须在 1 到 7200 秒之间。")
    if type(priority) is not int or not -1000 <= priority <= 1000:
        raise Problem("任务优先级须在 -1000 到 1000 之间。")
    key = payload.get("idempotency_key", "")
    if not isinstance(key, str) or (key and not re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", key)):
        raise Problem("idempotency_key 仅支持 1 至 120 个字母、数字和 . _ : -。")
    cwd = payload.get("cwd", default_cwd)
    if not isinstance(cwd, str) or len(cwd) > 200:
        raise Problem("cwd 无效。")
    parts(cwd, directory=True)
    return (argv, timeout, priority, key, cwd, preset_name, preset["source"] if preset else "")


def _npm_detail(root, folder, name):
    # The words "npm run test" alone do not identify the scripts the user is approving.
    while folder != root and not (folder / "package.json").exists():
        folder = folder.parent
    package = folder / "package.json"
    scripts = _package_scripts(package)
    if not isinstance(scripts.get(name), str):
        raise Problem("任务工作目录没有可用的 npm 脚本，请重新选择预设。")
    hooks = {key: scripts[key] for key in ("pre" + name, name, "post" + name) if key in scripts}
    return f"\n{package}：\n" + json.dumps(hooks, ensure_ascii=False, indent=2)


def _launch_dir(fs, root, name):
    if not isinstance(name, str):
        raise Problem("任务工作目录无效。")
    if fs.computer:
        volume, rel = fs.resolve(fs.project_path(name), directory=True)
        folder = volume.target(rel, directory=True)
    else:
        folder = fs.target(name, directory=True)
    if not folder.is_dir() or not folder.is_relative_to(root):
        raise Problem("任务工作目录不存在或超出了当前项目。")
    return folder


def prepare_launch(fs, action, payload):
    """Resolve the approval text and queue arguments together, from a single evaluation."""
    fs.verify()
    scope = fs.project if fs.computer else str(fs.root)
    if not scope:
        raise Problem("请先在此电脑模式选择项目文件夹。")
    if fs.computer:
        volume, rel = fs.resolve(scope, directory=True)
        root = volume.target(rel, directory=True)
    else:
        root = fs.root
    if action == "run":
        argv, timeout, priority, key, cwd, name, source = validate_run(payload, root)
        folder = _launch_dir(fs, root, cwd)
        options = {"argv": argv, "timeout": timeout, "priority": priority,
                   "idempotency_key": key, "cwd": str(folder)}
        kind, task_root = "run", str(root)
        detail = (f"以当前用户权限在后台运行，可操作项目外文件。限时 {timeout} 秒。输出将发送给 Gemini。"
                  f"\n工作目录：{folder}\n" + json.dumps(argv, ensure_ascii=False))
        if name:
            detail += f"\n工作区预设：{name}（{source}）"
            if source == "package.json scripts":
                detail += _npm_detail(root, folder, name)
    elif action == "godot_launch":
        folder = _launch_dir(fs, root, payload.get("project_dir", "."))
        options = godot_ops.launch_options(folder, payload)
        kind, task_root = "godot", options["project_dir"]
        detail = ("启动可信 Godot 项目\n可执行文件：" + options["executable"] + "\n项目：" + task_root
                  + f"\n超时：{options['timeout']} 秒\n" + json.dumps(options["argv"], ensure_ascii=False))
    else:
        raise Problem("此操作不需要后台任务。")
    options.update(workspace=scope, computer=bool(fs.computer))
    if options["idempotency_key"]:
        detail += f"\n幂等键：{options['idempotency_key']}（断线重试不会重复启动）"
    if options["priority"]:
        detail += f"\n优先级：{options['priority']}"
    # A directory can be replaced at the same path while a request is pending or queued.
    st = plain(folder)
    if not st:
        raise Problem("任务工作目录不存在。")
    stamp = json.dumps([kind, task_root, options, st.st_dev, st.st_ino], sort_keys=True)
    detail += "\n任务指纹：" + digest(stamp.encode("utf-8"))[:24]
    return detail, kind, task_root, options


def validate_control(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("task_id"), str) or not re.fullmatch(
            r"gd-[0-9]{8}-[0-9a-f]{12}", payload.get("task_id", "")):
        raise Problem("task_control 需要有效的 task_id。")
    op = payload.get("op")
    if op == "cancel":
        if not set(payload) <= {"task_id", "op"}:
            raise Problem("cancel 参数无效。")
    elif op in ("pause", "resume"):
        if not set(payload) <= {"task_id", "op"}:
            raise Problem(op + " 参数无效。")
    elif op == "priority":
        if set(payload) != {"task_id", "op", "priority"} or type(payload.get("priority")) is not int:
            raise Problem("priority 需要整数 priority。")
    elif op == "instruct":
        text = payload.get("text")
        if set(payload) != {"task_id", "op", "text"} or not isinstance(text, str) or not 1 <= len(text.strip()) <= 4000:
            raise Problem("instruct 需要 1 至 4000 字符的 text。")
    else:
        raise Problem("task_control 仅支持 cancel、pause、resume、priority、instruct。")
    return op


def review(action, payload):
    if not isinstance(payload, dict):
        raise Problem("参数应为对象。")
    if action == "preview":
        if not set(payload) <= {"port", "path", "steps", "full_page", "width", "height"} or "port" not in payload:
            raise Problem("preview 需要 port，可选 path、steps、full_page、width、height。")
        clean = desktop_ops.validate_preview(payload.get("port"), payload)
        text = f"打开 http://127.0.0.1:{payload['port']}{clean['path']} 并回传截图、控制台与错误。"
        if clean["steps"]:
            text += f"\n将执行 {len(clean['steps'])} 步有限的本机页面交互：\n" + json.dumps(clean["steps"], ensure_ascii=False, indent=2)
        text += "\n默认阻止访问任何外部站点和 WebSocket。"
        return text
    if action == "task_control":
        op = validate_control(payload)
        labels = {"cancel": "取消任务及 Windows 子进程树", "pause": "暂停运行中的任务进程树",
                  "resume": "恢复已暂停的任务", "priority": "调整排队优先级", "instruct": "给任务补充指令"}
        return labels[op] + "\n任务：" + payload["task_id"] + "\n" + json.dumps(payload, ensure_ascii=False, indent=2)
    raise Problem("未知后台任务操作。")


def control(gate, req):
    payload = json.loads(req.args[2])
    task_id, op = payload["task_id"], payload["op"]
    scope = {"owner": req.owner, "session": req.session, "workspace": req.args[0]}
    if op == "cancel":
        return gate.tasks.cancel(task_id, **scope)
    if op == "pause":
        return gate.tasks.pause_process(task_id, **scope)
    if op == "resume":
        return gate.tasks.resume_process(task_id, **scope)
    if op == "priority":
        return gate.tasks.set_priority(task_id, payload["priority"], **scope)
    if op == "instruct":
        return gate.tasks.add_instruction(task_id, payload["text"], **scope)
    raise Problem("未知任务控制。")


def _task_result(status, action, extra=None):
    value = {
        "task_id": status["id"], "kind": status.get("kind", action), "state": status.get("state"),
        "exit_code": status.get("exit_code"), "reason": status.get("reason", ""),
        "elapsed_seconds": status.get("elapsed_seconds"), "log_tail": status.get("log_tail", ""),
        "stderr_tail": status.get("stderr_tail", ""), "segments": status.get("segments", [])[-8:],
        "changed_files": status.get("changed_files", []),
        "file_changes": status.get("file_changes", {"status": "unavailable"}),
        "instructions": status.get("instructions", []),
        "duplicate": bool(status.get("duplicate")),
    }
    if extra:
        value.update(extra)
    return value


def _watch_task(gate, req, task_id, *, duplicate=False):
    root, action, _, _ = req.args
    scope = {"owner": req.owner, "session": req.session, "workspace": root}
    terminal = {"completed", "failed", "cancelled", "interrupted"}
    try:
        while True:
            try:
                status = gate.tasks.status(task_id, tail=4096, **scope)
            except Problem as exc:
                gate.finish(req, "failed", {"error": str(exc)})
                return
            log = status.get("log_tail") or ""
            state = status.get("state", "running")
            with gate.mutex:
                req.stage = (log[-3500:] if log else state)
                req.task_id = task_id
                gate.version += 1
            if not gate.allowed(req):
                gate.tasks.cancel(task_id, reason="approval_revoked", **scope)
                gate.finish(req, "denied")
                return
            if state in terminal:
                value = _task_result(status, action, {"task_id": task_id, "duplicate": duplicate})
                if state == "completed":
                    gate.finish(req, "completed", value)
                else:
                    reason = {"timed_out": "任务超时，Windows 子进程树已停止。",
                              "cancelled": "任务已取消，Windows 子进程树已停止。",
                              "approval_stale": "任务配置或工作目录在排队期间已变化，请重新提交并审批。",
                              "service_restart": "服务曾重启，原任务标记为中断，不会自动重复启动。"}.get(
                                  status.get("reason"), "后台任务未成功完成。")
                    gate.finish(req, "failed", dict(value, error=reason))
                return
            time.sleep(0.18)
    except Exception as exc:
        gate.finish(req, "failed", {"error": "后台任务监视失败：" + type(exc).__name__})


def run(gate, req):
    root, action, raw, approved = req.args
    opts = json.loads(raw)
    try:
        req.workspace.verify()
        if not gate.allowed(req):
            gate.finish(req, "denied")
            return
        if action == "preview":
            result = desktop_ops.preview(opts["port"], opts, authorized=lambda: gate.allowed(req))
            if not gate.allowed(req):
                gate.finish(req, "denied")
            else:
                gate.finish(req, "completed", result)
            return

        workspace = req.workspace

        def checked_launch():
            # Called again under the task manager lock. Do not acquire the gate lock here.
            try:
                detail, kind, task_root, options = prepare_launch(workspace, action, opts)
            except OSError as exc:
                raise Problem("无法复核任务配置或工作目录，请重新提交并审批。") from exc
            if options["workspace"] != root or detail != approved:
                raise Problem("任务配置或工作目录已变化，请重新提交并审批。")
            return kind, task_root, options

        kind, task_root, task_opts = checked_launch()
        task_opts["before_launch"] = checked_launch
        with gate.mutex:
            if not gate.allowed(req):
                gate.finish(req, "denied")
                return
            task = gate.tasks.enqueue(req.owner, req.session, kind, task_root, task_opts)
            task_id = task.get("id") or task.get("task_id")
            req.task_id = task_id
            req.stage = ("已复用幂等任务 " if task.get("duplicate") else "任务排队 ") + task_id
            gate.version += 1
            gate.log_event(req)
        _watch_task(gate, req, task_id, duplicate=bool(task.get("duplicate")))
    except Problem as exc:
        gate.finish(req, "failed", {"error": str(exc)})
    except Exception as exc:
        gate.finish(req, "failed", {"error": "后台任务失败 " + type(exc).__name__})
