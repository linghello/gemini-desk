"""Reviewed project actions shared by MCP tools and the local Windows panel."""
from __future__ import annotations

import difflib
import fnmatch
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import tempfile
import time
from pathlib import Path

from files import BLOCK, LIMIT, Problem, atomic, digest, parts, plain
from gemini_bridge.git_tools import _run_git_sync
import desktop_ops
import godot_ops
import review_jobs


GIT = {
    "status": ["status", "--short", "--branch"],
    "diff": ["diff", "--no-ext-diff", "--no-textconv"],
    "staged": ["diff", "--cached", "--no-ext-diff", "--no-textconv"],
    "log": ["log", "-20", "--oneline", "--decorate"],
    "branches": ["branch", "-vv", "--no-color"],
}
READ_ACTIONS = {
    "status", "diff", "staged", "log", "branches", "plan", "batch_read", "dry_run",
    "search", "file_card", "windows", "window_capture", "godot_status", "task_presets",
}
HIGH_ACTIONS = {"run", "commit", "switch", "push", "trash", "godot_launch", "task_control"}
TRASH_ID = re.compile(r"^gdtr_[0-9a-f]{12}$")


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _sha_file(path):
    before = plain(path)
    if not before or not stat.S_ISREG(before.st_mode):
        raise Problem("校验对象不是普通文件，请重新提交。")
    h = hashlib.sha256()
    with path.open("rb") as f:
        if not os.path.samestat(before, os.fstat(f.fileno())):
            raise Problem("文件已被替换，请重新提交。")
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    after = plain(path)
    if (not after or not os.path.samestat(before, after)
            or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns)):
        raise Problem("校验时文件已变化，请重新提交。")
    return h.hexdigest()


def _project_root(fs):
    if not fs.computer:
        fs.verify()
        return fs.root
    fs.verify()
    if not fs.project:
        raise Problem("请先在此电脑模式选择项目文件夹。")
    volume, rel = fs.resolve(fs.project, directory=True)
    return volume.target(rel, directory=True)


def _root_label(fs):
    if not fs.computer:
        return str(fs.root)
    if fs.project:
        return fs.project
    return str(fs.root)


def _locate(fs, name, *, directory=False, create=False, image=False, media=False):
    """Return (single-volume workspace handler, relative path, absolute path, display path)."""
    if not isinstance(name, str):
        raise Problem("路径必须是字符串。")
    if not fs.computer:
        bits = parts(name, directory=directory, image=image, media=media)
        target = fs.target(name, directory=directory, create=create, image=image, media=media)
        display = Path(*bits).as_posix() if bits else "."
        return fs, name, target, display
    full = fs.project_path(name)
    volume, rel = fs.resolve(full, directory=directory, image=image, media=media)
    target = volume.target(rel, directory=directory, create=create, image=image, media=media)
    display = volume.letter + "/" + rel
    return volume, rel, target, display


def _exists(path):
    try:
        return plain(path) is not None
    except Problem:
        raise


def _safe_dir_entries(handler, rel):
    """Walk a directory without following links and validate every entry."""
    root = handler.target(rel, directory=True)
    stack = [rel]
    seen = 0
    while stack:
        current = stack.pop()
        folder = handler.target(current, directory=True)
        with os.scandir(folder) as scan:
            entries = sorted(scan, key=lambda e: e.name)
        for entry in entries:
            seen += 1
            if seen > 1500:
                raise Problem("目录项目过多，请缩小范围。")
            child = (current.rstrip("/") + "/" + entry.name) if current not in ("", ".") else entry.name
            st = plain(Path(entry.path))
            if not st:
                continue
            is_dir = stat.S_ISDIR(st.st_mode)
            handler.target(child, directory=is_dir)
            stack.append(child) if is_dir else None


def _backup_blob(handler, rel, data, prefix="copy"):
    folder = handler.backup / prefix / (time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(4))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "original.bin").write_bytes(data)
    (folder / "path.txt").write_text(handler.backup_label(rel), encoding="utf-8")
    return folder


def _prune_empty(path, stop):
    path = Path(path)
    stop = Path(stop)
    while path != stop and path.is_dir():
        try:
            path.rmdir()
        except OSError:
            break
        path = path.parent


def _validate_change(change):
    if not isinstance(change, dict) or set(change) != {"path", "sha256", "content"}:
        raise Problem("每项需要 path、sha256 和 content 字符串。")
    if not all(isinstance(v, str) for v in change.values()):
        raise Problem("每项需要 path、sha256 和 content 字符串。")
    if change["sha256"] and not re.fullmatch(r"[0-9a-f]{64}", change["sha256"]):
        raise Problem("请提供读取时返回的完整 sha256。")


def snapshot(fs, changes):
    if not isinstance(changes, list) or not 1 <= len(changes) <= 16:
        raise Problem("每批提交 1 至 16 个文件。")
    seen, files = set(), []
    for change in changes:
        _validate_change(change)
        handler, rel, target, display = _locate(fs, change["path"])
        key = os.path.normcase(str(target))
        if key in seen:
            raise Problem("批次中存在重复路径。")
        seen.add(key)
        st = plain(target)
        is_new = st is None
        if is_new:
            if change["sha256"]:
                raise Problem("原文件不存在，请将 sha256 留空以新建 " + display)
            before = None
            old_text = ""
            content_bytes = change["content"].encode("utf-8")
            if b"\0" in content_bytes or len(content_bytes) > LIMIT:
                raise Problem("仅支持 256 KiB 以内的 UTF-8 文本。")
            diff = "".join(difflib.unified_diff([], change["content"].splitlines(True),
                                               fromfile="/dev/null", tofile="b/" + display))
        else:
            if not change["sha256"]:
                raise Problem("文件已存在，请先读取并用 sha256 更新 " + display)
            before, old_text = handler.load(rel)
            if digest(before) != change["sha256"]:
                raise Problem("文件已变化，请重新读取 " + display)
            content = change["content"]
            content_bytes = (b"\xef\xbb\xbf" if before.startswith(b"\xef\xbb\xbf") else b"") + content.encode("utf-8")
            if len(content_bytes) > LIMIT:
                raise Problem("仅支持 256 KiB 以内的 UTF-8 文本。")
            old_text = old_text.removeprefix("\ufeff")
            diff = "".join(difflib.unified_diff(old_text.splitlines(True), content.splitlines(True),
                                               fromfile="a/" + display, tofile="b/" + display))
        if not diff and not is_new:
            raise Problem("没有内容变更：" + display)
        files.append({"display": display, "handler": handler, "rel": rel, "target": target,
                      "before": before, "after": content_bytes, "new": is_new, "diff": diff,
                      "content": change["content"]})
    return files


def apply_batch(fs, changes):
    files = snapshot(fs, changes)
    attempted = []
    results = []
    try:
        for item in files:
            path = item["display"]
            handler, rel = item["handler"], item["rel"]
            attempted.append(item)
            if item["new"]:
                result = handler.save(rel, item["content"], "")
            else:
                expected = digest(item["before"])
                result = handler.save(rel, item["content"], expected)
            if item["handler"].computer:
                result = dict(result, path=item["display"])
            results.append(result)
    except Exception as error:
        failed = []
        for item in reversed(attempted):
            handler, rel, target = item["handler"], item["rel"], item["target"]
            try:
                current = plain(target)
                if item["new"]:
                    if current and stat.S_ISREG(current.st_mode) and target.read_bytes() == item["after"]:
                        target.unlink()
                        _prune_empty(target.parent, handler.root)
                else:
                    if current and stat.S_ISREG(current.st_mode) and target.read_bytes() == item["after"]:
                        atomic(target, item["before"], True)
                if item["new"]:
                    if plain(target):
                        failed.append(item["display"])
                elif handler.load(rel)[0] != item["before"]:
                    failed.append(item["display"])
            except Exception:
                failed.append(item["display"])
        raise Problem("批次失败 " + type(error).__name__ + "，未能恢复 " +
                      json.dumps(failed, ensure_ascii=False)) from error
    return {"files": results, "diff": [item["diff"] for item in files]}


def _git_repo(fs):
    repo = _project_root(fs)
    git_dir = repo / ".git"
    st = plain(git_dir)
    if not st or not stat.S_ISDIR(st.st_mode) or git_dir.resolve() != git_dir:
        raise Problem("请选择普通 Git 仓库根目录。")
    return repo


def _git_rel(fs, repo, name):
    if not isinstance(name, str) or not name or len(name) > 200:
        raise Problem("暂存路径无效。")
    if fs.computer and re.match(r"^[A-Za-z]:", name):
        handler, rel, target, display = _locate(fs, name)
        if not target.resolve(strict=False).is_relative_to(repo):
            raise Problem("只能暂存当前项目内的文件。")
        return target.resolve(strict=False).relative_to(repo).as_posix()
    handler, rel, target, display = _locate(fs, name)
    if not target.resolve(strict=False).is_relative_to(repo):
        raise Problem("只能暂存当前项目内的文件。")
    return target.resolve(strict=False).relative_to(repo).as_posix()


def git_command(fs, action, payload):
    repo = _git_repo(fs)
    if action in GIT:
        if payload:
            raise Problem("Git 只读操作不接收参数。")
        return repo, GIT[action]
    if action == "stage":
        if set(payload) != {"paths"}:
            raise Problem("stage 仅接收 paths 数组。")
        paths = payload["paths"]
        if not isinstance(paths, list) or not 1 <= len(paths) <= 32:
            raise Problem("请提供 1 至 32 个暂存路径。")
        clean = []
        for item in paths:
            rel = _git_rel(fs, repo, item)
            if not (repo / rel).is_file():
                raise Problem("只能暂存指定的普通文件。")
            clean.append(rel)
        return repo, ["--literal-pathspecs", "add", "--", *clean]
    if action == "commit":
        if set(payload) != {"message"}:
            raise Problem("commit 仅接收 message。")
        message = payload.get("message")
        if not isinstance(message, str) or not message.strip() or len(message) > 500 or "\0" in message:
            raise Problem("提交说明需要 1 至 500 个字符。")
        return repo, ["commit", "-m", message]
    if action == "switch":
        if not set(payload) <= {"branch", "create"} or "branch" not in payload:
            raise Problem("switch 需要 branch，可选 create。")
        branch = payload.get("branch")
        create = payload.get("create", False)
        if not isinstance(create, bool) or not isinstance(branch, str) or not re.fullmatch(
                r"[a-zA-Z0-9_][a-zA-Z0-9_./-]{0,120}", branch) or ".." in branch or branch.endswith("/"):
            raise Problem("请检查分支名。")
        return repo, (["switch", "--no-guess", "-c", branch] if create else ["switch", "--no-guess", branch])
    if action == "push":
        if set(payload) != {"branch"}:
            raise Problem("push 仅接收 branch。")
        branch = payload.get("branch")
        if not isinstance(branch, str) or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_./-]{0,120}", branch):
            raise Problem("请检查分支名。")
        return repo, ["push", "origin", "refs/heads/" + branch + ":refs/heads/" + branch]
    raise Problem("请检查 Git 参数。")


def git_run(fs, cmd, *, output_limit=32000):
    git = shutil.which("git.exe") or shutil.which("git")
    if not git:
        raise Problem("未找到 Git。")
    repo = _git_repo(fs)
    return _run_git_sync(git, repo, ["-c", "core.fsmonitor=false", *cmd], 60, output_limit)


def _git_checked(fs, cmd, *, missing_ok=False, limit=32000):
    # A failed or truncated read is not a valid approval snapshot. Avoid refreshing
    # the user's index (and its stat cache) just to display the approval card.
    data = git_run(fs, ["--no-optional-locks", *cmd], output_limit=limit)
    text = data.get("stdout") or ""
    if missing_ok and data.get("exit_code") == 1 and not data.get("timed_out") and not text:
        return ""
    if data.get("timed_out") or data.get("exit_code") != 0 or len(text) > limit:
        raise Problem("无法完整核对 Git 状态，请检查仓库后重新提交。")
    return text


def _sanitize_remote(value):
    value = (value or "").strip()
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", value):
        try:
            from urllib.parse import urlsplit, urlunsplit
            p = urlsplit(value)
            host = p.hostname or ""
            if p.port:
                host += ":" + str(p.port)
            return urlunsplit((p.scheme, host, p.path, "", ""))
        except ValueError:
            return "[远程地址]"
    return value


def _git_fingerprint(fs, repo, remote=""):
    # Porcelain v2 --branch includes the HEAD object ID / unborn marker and branch.
    status = _git_checked(fs, ["status", "--porcelain=v2", "--branch", "-z"], limit=4 * 1024 * 1024)
    if not status.startswith("# branch.oid "):
        raise Problem("无法核对 Git HEAD 状态，请重新提交。")
    state = [digest(status.encode("utf-8")), remote]
    for name in ("index", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD"):
        path = repo / ".git" / name
        state.append(_sha_file(path) if plain(path) else "")
    return digest(json.dumps(state).encode("utf-8"))[:24]


def _git_detail(fs, action, cmd):
    repo = _git_repo(fs)
    detail = "git " + json.dumps(cmd, ensure_ascii=False)
    remote = ""
    if action == "commit":
        summary = _git_checked(fs, ["diff", "--cached", "--no-ext-diff", "--no-textconv", "--stat"]).strip()
        detail += "\n提交范围：整个暂存区。\n" + (summary or "当前暂存区为空。")
        detail += "\n仓库钩子可能运行本机程序。"
    elif action == "stage":
        detail += "\n只暂存列出的文件，其他未暂存改动保持不变。"
    elif action == "switch":
        current = _git_checked(fs, ["branch", "--show-current"]).strip()
        detail += f"\n当前分支：{current or '(分离 HEAD 或尚无提交)'}\n切换或创建分支可能改写工作树；仓库钩子可能运行本机程序。"
    elif action == "push":
        remote = _git_checked(fs, ["remote", "get-url", "--push", "--all", "origin"])
        if not remote.strip():
            raise Problem("未配置 origin 推送地址。")
        detail += "\n目标远程：" + "\n".join(_sanitize_remote(url) for url in remote.splitlines())
        detail += "\n将此分支发送到 origin，含本地提交历史。"
    detail += "\n仓库状态指纹：" + _git_fingerprint(fs, repo, remote)
    if action == "stage":
        # A second edit can leave exactly the same Git status (e.g. " M" or "??").
        for rel in cmd[3:]:
            detail += f"\n{rel} · SHA-256：{_sha_file(repo / rel)}"
    elif action in ("switch", "push"):
        ref = "refs/heads/" + cmd[-1] if action == "switch" else cmd[-1].split(":")[0]
        create = action == "switch" and "-c" in cmd
        oid = _git_checked(fs, ["rev-parse", "--verify", "--quiet", ref], missing_ok=create).strip()
        if create and oid:
            raise Problem("目标分支已存在，请重新选择。")
        detail += f"\n分支版本：{ref} · {oid or '(尚未创建)'}"
    detail += "\n只读查询。" if action in GIT else "\n仅批准本次 Git 写入。"
    return detail


def _external_path(raw, *, must_exist):
    if (not isinstance(raw, str) or not raw.strip() or len(raw) > 2000
            or any(ord(c) < 32 for c in raw) or not re.match(r"^[A-Za-z]:[\\/]", raw)):
        raise Problem("附件路径必须是本机盘符开头的绝对路径。")
    path = Path(raw).expanduser()
    if path.drive.lower() in ("", "\\"):
        raise Problem("不接受网络共享或设备路径。")
    unresolved = path
    try:
        resolved = path.resolve(strict=must_exist)
    except OSError as exc:
        raise Problem("附件路径不可用。") from exc
    if unresolved != resolved and unresolved.exists():
        # Reject junctions and symlinked parents, even if the final path exists.
        if unresolved.resolve(strict=False) != unresolved:
            raise Problem("附件路径不能经过链接或重解析点。")
    from computer import CREDENTIAL, PRIVATE
    for part in resolved.parts[1:]:
        folded = part.casefold()
        if (folded in PRIVATE or folded.startswith(".") or part.endswith(".")
                or any(ch in '<>:"|?*' for ch in part)
                or CREDENTIAL.search(part) or part.endswith((".pem", ".key", ".pfx", ".kdbx"))):
            raise Problem("附件路径不能包含系统、应用、隐藏或凭据位置。")
    blocked_roots = []
    for key in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData", "APPDATA", "LOCALAPPDATA"):
        if os.environ.get(key):
            blocked_roots.append(Path(os.environ[key]).absolute())
    here = Path(__file__).absolute().parent
    if any(resolved == root or root.is_relative_to(resolved) or resolved.is_relative_to(root)
           for root in blocked_roots):
        raise Problem("附件路径位于受保护的系统或应用目录。")
    if resolved.is_relative_to(here.parent):
        raise Problem("受控附件不能在 Gemini Desk 应用目录内传输。")
    st = plain(resolved) if must_exist else plain(resolved.parent)
    if must_exist:
        if not st or not stat.S_ISREG(st.st_mode) or st.st_size > 1024 * 1024 * 1024:
            raise Problem("附件来源需要单个普通文件且不超过 1 GiB。")
    else:
        if not st or not stat.S_ISDIR(st.st_mode) or not resolved.parent.is_dir():
            raise Problem("附件导出的目标文件夹必须已存在。")
    return resolved


def _copy_stream(source, target, expected=""):
    mode_stat = plain(source)
    if not mode_stat or not stat.S_ISREG(mode_stat.st_mode):
        raise Problem("来源不是普通文件。")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".gd-transfer-", dir=target.parent)
    tmp = Path(tmp_name)
    h = hashlib.sha256()
    total = 0
    try:
        with source.open("rb") as src, os.fdopen(fd, "wb") as dst:
            while chunk := src.read(1024 * 1024):
                total += len(chunk)
                if total > 1024 * 1024 * 1024:
                    raise Problem("附件超过 1 GiB 限制。")
                h.update(chunk)
                dst.write(chunk)
            dst.flush()
            os.fsync(dst.fileno())
        sha = h.hexdigest()
        if expected and sha != expected:
            raise Problem("导入文件校验值与请求不一致。")
        if plain(target) is not None:
            raise Problem("目标文件已存在，受控传输不会覆盖。")
        os.rename(tmp, target)
        return {"bytes": total, "sha256": sha}
    finally:
        tmp.unlink(missing_ok=True)


def _search_files(fs, payload):
    if not isinstance(payload, dict) or not set(payload) <= {
            "query", "path", "glob", "case_sensitive", "regex", "include_ignored", "limit"}:
        raise Problem("search 参数无效。")
    query = payload.get("query")
    if not isinstance(query, str) or not 1 <= len(query) <= 256 or "\n" in query or "\r" in query:
        raise Problem("搜索词需要 1 至 256 个字符的单行文本。")
    subpath = payload.get("path", ".")
    glob = payload.get("glob", "*")
    case_sensitive = payload.get("case_sensitive", False)
    regex = payload.get("regex", False)
    include_ignored = payload.get("include_ignored", False)
    limit = payload.get("limit", 60)
    if (not isinstance(subpath, str) or not isinstance(glob, str) or len(glob) > 200
            or type(case_sensitive) is not bool or type(regex) is not bool
            or type(include_ignored) is not bool or type(limit) is not int or not 1 <= limit <= 120):
        raise Problem("search 参数类型或范围无效。")
    handler, rel_root, root_path, _ = _locate(fs, subpath, directory=True)
    if not root_path.is_dir():
        raise Problem("搜索范围不是目录。")
    flags = 0 if case_sensitive else re.IGNORECASE
    if regex:
        if len(query) > 200 or any(x in query for x in ("(?=", "(?<=", "(?!", "(?<!")):
            raise Problem("正则表达式过长或包含不支持的断言。")
        try:
            pattern = re.compile(query, flags)
        except re.error as exc:
            raise Problem("正则表达式无效：" + str(exc)[:120]) from exc
    else:
        needle = query if case_sensitive else query.casefold()
        pattern = None

    try:
        from pathspec import GitIgnoreSpec
    except ImportError:
        GitIgnoreSpec = None

    base_root = handler.root
    rel_posix = Path(rel_root).as_posix() if rel_root not in ("", ".") else "."
    start_dir = root_path
    initial_rules = []

    def load_ignore(folder, current):
        path = folder / ".gitignore"
        try:
            st = plain(path)
            if not st or not stat.S_ISREG(st.st_mode) or st.st_size > 256 * 1024:
                return current
            lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
            if GitIgnoreSpec is not None:
                spec = GitIgnoreSpec.from_lines(lines)
            else:
                spec = None
            return [*current, (folder, spec, [
                (line.strip(), line.strip().startswith("!")) for line in lines
                if line.strip() and not line.lstrip().startswith("#")])]
        except (OSError, ValueError, Problem):
            return current

    if not include_ignored and handler is fs:
        chain, cursor = [], start_dir
        while cursor != base_root and cursor.is_relative_to(base_root):
            chain.append(cursor)
            cursor = cursor.parent
        for folder in reversed(chain):
            initial_rules = load_ignore(folder, initial_rules)

    def ignored(path, is_dir, rules):
        if include_ignored:
            return False
        rel = path.relative_to(base_root).as_posix() + ("/" if is_dir else "")
        for origin, spec, simple in reversed(rules):
            rel_from = path.relative_to(origin).as_posix() + ("/" if is_dir else "")
            if spec is not None:
                verdict = spec.check_file(rel_from).include
                if verdict is not None:
                    return verdict
            else:
                for raw, negated in simple:
                    target = raw.lstrip("!").lstrip("/")
                    if fnmatch.fnmatch(rel_from, target) or fnmatch.fnmatch(path.name, target.rstrip("/")):
                        return not negated
        return False

    found, visited = [], 0
    stack = [(start_dir, initial_rules)]
    while stack and len(found) < limit and visited < 5000:
        folder, rules = stack.pop()
        rules = load_ignore(folder, rules) if not include_ignored else rules
        try:
            with os.scandir(folder) as scan:
                entries = sorted(scan, key=lambda e: e.name, reverse=True)
        except OSError:
            continue
        for entry in entries:
            path = Path(entry.path)
            try:
                st = plain(path)
                if not st:
                    continue
                is_dir = stat.S_ISDIR(st.st_mode)
                if entry.name.casefold() == ".git" or entry.name.casefold() in BLOCK or entry.name.startswith("."):
                    continue
                if ignored(path, is_dir, rules):
                    continue
                if is_dir:
                    stack.append((path, list(rules)))
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                visited += 1
                if visited > 5000:
                    break
                rel = path.relative_to(base_root).as_posix()
                if glob not in ("*", "**") and not (fnmatch.fnmatch(rel, glob) or fnmatch.fnmatch(path.name, glob)):
                    continue
                if st.st_size > 512 * 1024:
                    continue
                raw = path.read_bytes()
                if b"\0" in raw[:8192]:
                    continue
                try:
                    text = raw.decode("utf-8-sig")
                except UnicodeError:
                    continue
                display = (handler.letter + "/" + rel) if getattr(handler, "letter", None) else rel
                for line_no, line in enumerate(text.splitlines(), 1):
                    if pattern is not None:
                        match = pattern.search(line)
                        if not match:
                            continue
                        left = max(0, match.start() - 70)
                        hit = match.start()
                    else:
                        hay = line if case_sensitive else line.casefold()
                        hit = hay.find(needle)
                        if hit < 0:
                            continue
                        left = max(0, hit - 70)
                    found.append({"path": display, "line": line_no, "excerpt": line[left:left + 220]})
                    if len(found) >= limit:
                        break
                if len(found) >= limit:
                    break
            except (OSError, Problem):
                continue
    return {"query": query, "hits": found, "truncated": len(found) >= limit or visited >= 5000,
            "includes_ignored": include_ignored}


def search(fs, payload):
    return _search_files(fs, payload)


def _trash_meta_paths(handler):
    return handler.backup / "trash"


def _list_trash(fs):
    handlers = [v for v in fs.mounts.values()] if fs.computer else [fs]
    rows = []
    for handler in handlers:
        folder = _trash_meta_paths(handler)
        if not folder.is_dir():
            continue
        for meta_path in folder.glob("gdtr_*.json"):
            try:
                item = json.loads(meta_path.read_text(encoding="utf-8"))
                item["trash_id"] = meta_path.stem
                rows.append(item)
            except (OSError, ValueError):
                continue
    return sorted(rows, key=lambda x: x.get("created", ""), reverse=True)[:60]


def _trash_execute(fs, action, payload):
    if action == "trash":
        if set(payload) != {"path"}:
            raise Problem("trash 仅接收 path。")
        handler, rel, target, display = _locate(fs, payload["path"])
        st = plain(target)
        if not st:
            raise Problem("要回收的文件或目录不存在。")
        if target == handler.root:
            raise Problem("不能回收工作区根目录。")
        kind = "directory" if stat.S_ISDIR(st.st_mode) else "file"
        if kind == "file" and st.st_size > 512 * 1024 * 1024:
            raise Problem("单个文件回收上限为 512 MiB。")
        folder = _trash_meta_paths(handler)
        folder.mkdir(parents=True, exist_ok=True)
        tid = "gdtr_" + secrets.token_hex(6)
        blob = folder / (tid + ("-dir" if kind == "directory" else ".bin"))
        try:
            shutil.move(str(target), str(blob))
        except OSError as exc:
            raise Problem("移入回收站失败，原文件保持不变。") from exc
        meta = {"trash_id": tid, "path": display, "rel": rel, "kind": kind,
                "created": _now(), "backup_file": blob.name, "volume": getattr(handler, "letter", "")}
        (folder / (tid + ".json")).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"trashed": True, "trash_id": tid, "path": display, "kind": kind,
                "recovery": "用 recover 与 trash_id 恢复到原位置或指定的安全目标。"}
    if action == "list_trash":
        if payload:
            raise Problem("list_trash 不接收参数。")
        return {"items": _list_trash(fs)}
    if action == "recover":
        if not set(payload) <= {"trash_id", "destination"} or "trash_id" not in payload:
            raise Problem("recover 需要 trash_id，可选 destination。")
        tid = payload["trash_id"]
        if not isinstance(tid, str) or not TRASH_ID.fullmatch(tid):
            raise Problem("回收编号无效。")
        handlers = [v for v in fs.mounts.values()] if fs.computer else [fs]
        chosen = None
        for handler in handlers:
            meta_path = _trash_meta_paths(handler) / (tid + ".json")
            if meta_path.is_file():
                chosen = (handler, meta_path, json.loads(meta_path.read_text(encoding="utf-8")))
                break
        if not chosen:
            raise Problem("找不到这条回收记录。")
        handler, meta_path, meta = chosen
        folder = _trash_meta_paths(handler)
        blob = folder / meta["backup_file"]
        if not blob.exists():
            raise Problem("回收站中的数据文件缺失。")
        original_rel = meta["rel"]
        if "destination" in payload:
            _, dest_rel, dest_target, display = _locate(fs, payload["destination"])
            if dest_target == handler.root:
                raise Problem("不能恢复到工作区根目录。")
        else:
            dest_rel = original_rel
            dest_target = handler.target(dest_rel, create=True)
            display = meta["path"]
        if plain(dest_target) is not None:
            raise Problem("恢复目标已存在，不会覆盖：" + display)
        try:
            dest_target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(blob), str(dest_target))
        except OSError as exc:
            raise Problem("恢复失败，回收站中仍保留原数据。") from exc
        meta_path.unlink(missing_ok=True)
        return {"restored": True, "trash_id": tid, "path": display, "kind": meta["kind"]}
    raise Problem("未知回收操作。")


def _prepare_file_payload(fs, action, payload):
    if action == "mkdir":
        if set(payload) != {"path"}:
            raise Problem("mkdir 仅接收 path。")
        handler, rel, target, display = _locate(fs, payload["path"], directory=True)
        if target == handler.root:
            raise Problem("不能创建根目录。")
        if plain(target) is not None:
            raise Problem("目录已存在：" + display)
        return "创建目录\n" + display, {"handler": handler, "rel": rel, "display": display}
    if action in ("copy", "move", "rename"):
        allowed = {"source", "destination"} | ({"overwrite"} if action != "rename" else set())
        if not set(payload) <= allowed or "source" not in payload or "destination" not in payload:
            raise Problem(f"{action} 需要 source 和 destination。")
        overwrite = payload.get("overwrite", False)
        if type(overwrite) is not bool:
            raise Problem("overwrite 必须是布尔值。")
        sh, srel, starget, sdisplay = _locate(fs, payload["source"])
        dh, drel, dtarget, ddisplay = _locate(fs, payload["destination"])
        sst = plain(starget)
        if not sst:
            raise Problem("来源不存在：" + sdisplay)
        if starget == sh.root or dtarget == dh.root:
            raise Problem("操作不能针对工作区根目录。")
        if sst and stat.S_ISDIR(sst.st_mode):
            if overwrite:
                raise Problem("目录复制或移动不支持覆盖。")
            if dtarget == starget or dtarget.is_relative_to(starget):
                raise Problem("目标目录不能位于来源目录内。")
            _safe_dir_entries(sh, srel)
        if action == "rename" and Path(srel).parent != Path(drel).parent:
            raise Problem("rename 只能改同一目录内名称；跨目录请用 move。")
        dst = plain(dtarget)
        if dst is not None and not overwrite:
            raise Problem("目标已存在；如需覆盖文件请在核对差异后显式传 overwrite=true。")
        if stat.S_ISDIR(sst.st_mode) and dst is not None:
            raise Problem("目标已存在，且目录不支持覆盖。")
        verb = {"copy": "复制", "move": "移动", "rename": "重命名"}[action]
        detail = f"{verb}\n来源：{sdisplay}\n目标：{ddisplay}\n"
        if dst is not None:
            if starget == dtarget:
                raise Problem("来源和目标不能是同一个文件。")
            if dst.st_size > 512 * 1024 * 1024:
                raise Problem("覆盖目标过大。")
            detail += "将覆盖已有目标文件；覆盖前会保留受保护备份。\n"
            detail += f"来源 SHA-256：{_sha_file(starget)}\n目标 SHA-256：{_sha_file(dtarget)}\n"
        if fs.computer and sh is not dh:
            detail += "跨磁盘或跨项目移动：只在已授权的此电脑固定盘内执行。\n"
        return detail, {"source": (sh, srel, starget, sdisplay), "dest": (dh, drel, dtarget, ddisplay),
                        "overwrite": overwrite, "kind": "directory" if stat.S_ISDIR(sst.st_mode) else "file"}
    if action in ("trash", "list_trash", "recover"):
        if action == "trash":
            if set(payload) != {"path"}:
                raise Problem("trash 仅接收 path。")
            handler, rel, target, display = _locate(fs, payload["path"])
            if plain(target) is None:
                raise Problem("要回收的文件或目录不存在。")
            if target == handler.root:
                raise Problem("不能回收工作区根目录。")
            return "移入 Gemini Desk 回收站（可恢复）\n" + display, None
        if action == "list_trash":
            if payload:
                raise Problem("list_trash 不接收参数。")
            return "查看 Gemini Desk 回收站记录", None
        if not set(payload) <= {"trash_id", "destination"} or "trash_id" not in payload:
            raise Problem("recover 需要 trash_id，可选 destination。")
        if not isinstance(payload["trash_id"], str) or not TRASH_ID.fullmatch(payload["trash_id"]):
            raise Problem("回收编号无效。")
        detail = "从 Gemini Desk 回收站恢复 " + payload["trash_id"]
        if "destination" in payload:
            _, _, _, display = _locate(fs, payload["destination"])
            detail += " 到 " + display
        return detail, None
    if action == "import_file":
        if not set(payload) <= {"source_path", "destination", "sha256"} or not {
                "source_path", "destination"} <= set(payload):
            raise Problem("import_file 需要 source_path 和 destination。")
        source = _external_path(payload["source_path"], must_exist=True)
        handler, rel, target, display = _locate(fs, payload["destination"])
        if target == handler.root or plain(target) is not None:
            raise Problem("导入目标必须是尚不存在的文件路径。")
        expected = payload.get("sha256", "")
        if expected and (not isinstance(expected, str) or not re.fullmatch("[0-9a-f]{64}", expected)):
            raise Problem("导入 sha256 无效。")
        return f"导入受控附件\n来源：{source}\n目标：{display}\n不会覆盖已有目标。", {
            "source": source, "handler": handler, "rel": rel, "target": target, "display": display, "sha256": expected}
    if action == "export_file":
        if set(payload) != {"path", "destination_path"}:
            raise Problem("export_file 需要 path 和 destination_path。")
        handler, rel, target, display = _locate(fs, payload["path"])
        st = plain(target)
        if not st or not stat.S_ISREG(st.st_mode):
            raise Problem("导出源必须是工作区内普通文件。")
        destination = _external_path(payload["destination_path"], must_exist=False)
        if plain(destination) is not None:
            raise Problem("导出目标已存在，受控导出不会覆盖。")
        return f"导出受控附件\n来源：{display}\n目标：{destination}\n不会覆盖已有目标。", {
            "source": target, "destination": destination, "display": display}
    raise Problem("未知文件操作。")


def _execute_file(fs, action, payload):
    if action == "mkdir":
        handler, rel, target, display = _locate(fs, payload["path"], directory=True, create=True)
        return {"path": display, "created": True, "type": "directory"}
    if action in ("copy", "move", "rename"):
        overwrite = payload.get("overwrite", False) if action != "rename" else False
        sh, srel, starget, sdisplay = _locate(fs, payload["source"])
        dh, drel, dtarget, ddisplay = _locate(fs, payload["destination"])
        sst = plain(starget)
        if not sst:
            raise Problem("来源不存在：" + sdisplay)
        is_dir = stat.S_ISDIR(sst.st_mode)
        if action == "copy":
            if plain(dtarget) is not None:
                if not overwrite or is_dir or not stat.S_ISREG(plain(dtarget).st_mode):
                    raise Problem("目标已存在且不可覆盖。")
                dest_stat = plain(dtarget)
                if dest_stat.st_size > 512 * 1024 * 1024:
                    raise Problem("覆盖目标过大。")
                _backup_blob(dh, drel, dtarget.read_bytes(), "overwrite")
            dtarget.parent.mkdir(parents=True, exist_ok=True)
            if is_dir:
                shutil.copytree(starget, dtarget, copy_function=shutil.copy2, symlinks=False)
            else:
                if sst.st_size > 1024 * 1024 * 1024:
                    raise Problem("复制文件超过 1 GiB。")
                data = starget.read_bytes()
                atomic(dtarget, data, plain(dtarget) is not None)
            return {"source": sdisplay, "destination": ddisplay, "copied": True, "overwritten": overwrite}
        if action == "rename" and Path(srel).parent != Path(drel).parent:
            raise Problem("rename 只能改同一目录内名称。")
        if plain(dtarget) is not None:
            if not overwrite or is_dir:
                raise Problem("目标已存在，取消移动。")
            dst_stat = plain(dtarget)
            if not dst_stat or not stat.S_ISREG(dst_stat.st_mode):
                raise Problem("目标不是普通文件，取消覆盖。")
            if dst_stat.st_size > 512 * 1024 * 1024:
                raise Problem("覆盖目标过大。")
            backup = _backup_blob(dh, drel, dtarget.read_bytes(), "overwrite")
            try:
                dtarget.parent.mkdir(parents=True, exist_ok=True)
                if sh is dh:
                    os.replace(starget, dtarget)
                else:
                    shutil.move(str(starget), str(dtarget))
            except Exception as exc:
                if plain(dtarget) is None and (backup / "original.bin").is_file():
                    atomic(dtarget, (backup / "original.bin").read_bytes(), False)
                raise Problem("移动失败，已尝试保留原目标。") from exc
            return {"source": sdisplay, "destination": ddisplay, "moved": True, "overwritten": True}
        dtarget.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(str(starget), str(dtarget))
        except OSError as exc:
            raise Problem("移动失败：" + type(exc).__name__) from exc
        return {"source": sdisplay, "destination": ddisplay, "moved": True, "overwritten": False}
    if action in ("trash", "list_trash", "recover"):
        return _trash_execute(fs, action, payload)
    if action == "import_file":
        source = _external_path(payload["source_path"], must_exist=True)
        handler, rel, target, display = _locate(fs, payload["destination"])
        if plain(target) is not None:
            raise Problem("导入目标已存在。")
        info = _copy_stream(source, target, payload.get("sha256", ""))
        return {"source": str(source), "path": display, "bytes": info["bytes"],
                "sha256": info["sha256"], "verified": True, "controlled": True}
    if action == "export_file":
        handler, rel, target, display = _locate(fs, payload["path"])
        destination = _external_path(payload["destination_path"], must_exist=False)
        info = _copy_stream(target, destination)
        return {"path": display, "destination": str(destination), "bytes": info["bytes"],
                "sha256": info["sha256"], "verified": True, "controlled": True}
    raise Problem("未知文件操作。")


def _normalize_batch_read(fs, payload):
    if not isinstance(payload, dict) or set(payload) != {"paths"}:
        raise Problem("batch_read 仅接收 paths。")
    paths = payload["paths"]
    if not isinstance(paths, list) or not 1 <= len(paths) <= 16:
        raise Problem("请提供 1 至 16 个文件。")
    clean = []
    for item in paths:
        if isinstance(item, str):
            clean.append((item, 1, 1000))
        elif isinstance(item, dict) and set(item) <= {"path", "start_line", "line_count"} and "path" in item:
            path = item["path"]
            start = item.get("start_line", 1)
            count = item.get("line_count", 1000)
            if not isinstance(path, str) or type(start) is not int or type(count) is not int:
                raise Problem("batch_read 行参数无效。")
            clean.append((path, start, count))
        else:
            raise Problem("batch_read 每项需要路径或带行范围的对象。")
    for path, start, count in clean:
        handler, rel, target, display = _locate(fs, path)
        handler.read(rel, start, count)
    return clean


def _batch_read(fs, payload):
    clean = _normalize_batch_read(fs, payload)
    rows = []
    for path, start, count in clean:
        handler, rel, target, display = _locate(fs, path)
        item = handler.read(rel, start, count)
        item["path"] = display
        rows.append(item)
    return {"files": rows}


def _validate_payload(action, payload):
    if not isinstance(payload, dict):
        raise Problem("参数应为对象。")
    raw = json.dumps(payload, ensure_ascii=False)
    if len(raw.encode("utf-8")) > 262144:
        raise Problem("批次过大，请减少内容或拆分。")
    return payload, raw


def prepare(fs, action, payload):
    payload, raw = _validate_payload(action, payload)
    root = _root_label(fs)
    detail = None
    if action in ("patch", "dry_run"):
        if not isinstance(payload, dict) or set(payload) != {"changes"}:
            raise Problem(action + " 仅接收 changes。")
        files = snapshot(fs, payload.get("changes"))
        detail = "\n".join(item["diff"] for item in files)
        if not detail:
            detail = "没有文本变更"
        detail = ("将写入 " if action == "patch" else "预览（不写入） ") + str(len(files)) + " 个文件\n" + detail
    elif action == "batch_read":
        _normalize_batch_read(fs, payload)
        detail = json.dumps(payload, ensure_ascii=False, indent=2)
    elif action == "plan":
        if set(payload) != {"steps"}:
            raise Problem("plan 仅接收 steps。")
        steps = payload.get("steps")
        if (not isinstance(steps, list) or not 1 <= len(steps) <= 24
                or not all(isinstance(s, str) and 1 <= len(s.strip()) <= 500 for s in steps)):
            raise Problem("计划需要 1 至 24 条清晰步骤。")
        detail = "批准执行计划：\n" + "\n".join(f"{i}. {s.strip()}" for i, s in enumerate(steps, 1))
    elif action == "search":
        _search_files(fs, payload)
        detail = "项目文本搜索（遵循 .gitignore，默认不扫描忽略项）\n" + json.dumps(payload, ensure_ascii=False, indent=2)
    elif action == "file_card":
        if set(payload) != {"path"}:
            raise Problem("file_card 仅接收 path。")
        handler, rel, target, display = _locate(fs, payload["path"])
        st = plain(target)
        if not st:
            raise Problem("文件不存在：" + display)
        detail = "生成只定位的文件卡；不会执行文件。\n" + display
    elif action == "windows":
        if not set(payload) <= {"query", "limit"}:
            raise Problem("windows 仅支持 query 和 limit。")
        detail = "列出当前可见、未最小化的 Windows 顶层窗口。\n查询：" + str(payload.get("query", ""))
    elif action == "window_capture":
        if set(payload) != {"title"}:
            raise Problem("window_capture 仅接收 title。")
        title = payload.get("title")
        if not isinstance(title, str) or not title.strip() or len(title) > 512 or any(ord(c) < 32 for c in title):
            raise Problem("请提供精确窗口标题。")
        detail = "截取明确指定的 Windows 单窗口，不截取全屏。\n" + title
    elif action == "godot_status":
        if not set(payload) <= {"project_dir"}:
            raise Problem("godot_status 仅支持 project_dir。")
        detail = "检查本机 Godot 与项目状态。"
    elif action in ("run", "godot_launch"):
        detail, _, _, _ = review_jobs.prepare_launch(fs, action, payload)
    elif action == "godot_input":
        if not set(payload) == {"window_title", "steps"}:
            raise Problem("godot_input 需要 window_title 和 steps。")
        if not isinstance(payload["window_title"], str) or not payload["window_title"].strip():
            raise Problem("请提供目标窗口的精确标题。")
        godot_ops.normalize_steps(payload["steps"])
        detail = "向明确指定的窗口发送受控按键（不发送到其他窗口）。\n" + payload["window_title"] + "\n" + json.dumps(payload["steps"], ensure_ascii=False)
    elif action == "godot_record":
        if not set(payload) <= {"window_title", "seconds", "fps", "steps"} or not {
                "window_title", "seconds"} <= set(payload):
            raise Problem("godot_record 需要 window_title、seconds，可选 fps、steps。")
        godot_ops.normalize_steps(payload.get("steps") or [{"action": "wait"}]) if payload.get("steps") else None
        detail = "采集明确指定窗口的短录屏。\n" + payload["window_title"] + f" · {payload.get('seconds')} 秒 · {payload.get('fps', 10)} fps"
    elif action == "task_presets":
        if payload:
            raise Problem("task_presets 不接收参数。")
        presets = review_jobs.list_presets(_project_root(fs))
        detail = "工作区预设任务\n" + "\n".join(
            f"{name}: {json.dumps(spec['argv'], ensure_ascii=False)}" for name, spec in presets["presets"].items()
        ) if presets["presets"] else "当前工作区没有预设任务。"
    elif action == "choice":
        if set(payload) != {"question", "options"}:
            raise Problem("choice 需要 question 和 options。")
        question = payload.get("question")
        options = payload.get("options")
        if not isinstance(question, str) or not 1 <= len(question.strip()) <= 500:
            raise Problem("方案问题需要 1 至 500 个字符。")
        if (not isinstance(options, list) or not 2 <= len(options) <= 8
                or not all(isinstance(x, str) and 1 <= len(x.strip()) <= 240 for x in options)):
            raise Problem("方案需要 2 至 8 个清晰选项。")
        detail = question.strip() + "\n\n" + "\n".join(f"{i}. {x.strip()}" for i, x in enumerate(options, 1))
    elif action in ("preview", "task_control"):
        detail = review_jobs.review(action, payload)
    elif action in GIT or action in ("stage", "commit", "switch", "push"):
        repo, command = git_command(fs, action, payload)
        detail = _git_detail(fs, action, command)
    elif action in ("mkdir", "copy", "move", "rename", "trash", "list_trash", "recover",
                    "import_file", "export_file"):
        detail, _ = _prepare_file_payload(fs, action, payload)
    else:
        raise Problem("未知项目操作。")
    return root, action, raw, detail


def execute(fs, args):
    root, action, raw, preview = args
    payload = json.loads(raw)
    if prepare(fs, action, payload) != args:
        raise Problem("审批内容或仓库状态发生变化，请重新提交。")
    if action == "batch_read":
        return _batch_read(fs, payload)
    if action == "patch":
        return apply_batch(fs, payload["changes"])
    if action == "dry_run":
        return {"diff": preview, "writes": False}
    if action == "plan":
        return {"approved_plan": payload["steps"]}
    if action == "choice":
        raise Problem("请使用本机方案选择卡提交选择。")
    if action == "search":
        return _search_files(fs, payload)
    if action == "file_card":
        handler, rel, target, display = _locate(fs, payload["path"])
        st = plain(target)
        if not st:
            raise Problem("文件不存在：" + display)
        kind = "directory" if stat.S_ISDIR(st.st_mode) else "file"
        return {"card": {"type": "file_card", "path": display, "absolute_path": str(target),
                         "kind": kind, "size": None if kind == "directory" else st.st_size,
                         "sha256": _sha_file(target) if kind == "file" and st.st_size <= 64 * 1024 * 1024 else "",
                         "locate_only": True}, "note": "文件卡只用于定位或手动预览，不会自动执行任何文件。"}
    if action == "windows":
        return desktop_ops.list_windows(payload.get("query", ""), payload.get("limit", 40))
    if action == "window_capture":
        return desktop_ops.capture_window(payload["title"])
    if action == "godot_status":
        project = _project_root(fs)
        if payload.get("project_dir"):
            handler, rel, target, _ = _locate(fs, payload["project_dir"], directory=True)
            project = target
        return godot_ops.status(project)
    if action == "task_presets":
        return review_jobs.list_presets(_project_root(fs))
    if action == "godot_input":
        return godot_ops.send_input(payload["window_title"], payload["steps"])
    if action == "godot_record":
        return godot_ops.record(payload["window_title"], payload["seconds"], payload.get("fps", 10), payload.get("steps"))
    if action in GIT or action in ("stage", "commit", "switch", "push"):
        _, command = git_command(fs, action, payload)
        return git_run(fs, command)
    if action in ("mkdir", "copy", "move", "rename", "trash", "list_trash", "recover",
                  "import_file", "export_file"):
        return _execute_file(fs, action, payload)
    raise Problem("未知项目操作。")


def risk(fs, action, payload):
    if action in READ_ACTIONS or action in ("list_trash", "windows", "window_capture", "godot_status"):
        return "low"
    if action in HIGH_ACTIONS:
        return "high"
    if action in ("move", "copy", "rename") and isinstance(payload, dict) and payload.get("overwrite"):
        return "high"
    if action in ("preview", "godot_input", "godot_record", "import_file", "export_file",
                  "patch", "mkdir", "copy", "move", "rename", "stage", "choice"):
        return "medium"
    return "high"


def grant_info(fs, action, payload):
    if action not in READ_ACTIONS:
        return None
    return {"family": "project:" + action, "path_prefix": "",
            "label": "同一项目内的“" + action + "”只读请求"}
