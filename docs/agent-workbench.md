# Windows Agent 工作台

这套增量在原有 Gemini Desk 的 MCP、审批窗口、视频链路和固定域名能力上补齐电脑端 Agent 流程。真实 Gemini 网页或桌面 App 的自动配对没有在本轮重新操作；本机使用真实的 MCP 服务、Windows 进程、Edge/Chromium 和临时项目验收。

## 每个聊天使用独立 session_id

先让 Gemini 调用：

```json
{"action":"open","payload":{"title":"项目 A"}}
```

返回 `session_id` 后，在发起操作、`request_status`、`task_status` 和 `task_list` 中都传同一个 ID。不同会话或工作区不会共用任务回执。旧客户端不传 ID 时只能访问连接默认工作区及旧式调用产生的回执。可在本机「会话项目」打开「要求会话 ID」，阻止遗漏 ID 的调用回退到默认工作区；新会话需要明确绑定项目后才能发起文件或任务操作。

在工作台「会话项目」里，可以为每个 session 绑定独立项目、选择继承 / 只读 / 逐次询问 / 暂停、重命名或关闭。某个聊天绑定新项目不会改变其他聊天。Google 的原生聊天编号不会通过官方 MCP 传给本机，因此无法自动推断“当前是哪个网页聊天”，需要模型显式保存并复用 `session_id`。

## project_action 工具

### Git 与文件

- 只读 Git：`status`、`diff`、`staged`、`log`、`branches`。
- 写入 Git：`stage {"paths":["a.txt"]}`、`commit {"message":"..."}`、`switch {"branch":"feature/x","create":true}`、`push {"branch":"feature/x"}`。审批内容带仓库状态指纹；审批期间索引或工作树变化会阻止执行。推送前核对远程地址，凭据不会出现在预览或公开链接里。
- 读取与写入：`batch_read` 支持按行范围读取；`dry_run`、`patch` 支持多文件完整新文本、逐文件 unified diff、SHA-256 核对、新建文件、失败回滚。备份位于受保护的 `backup/original.bin`。
- 搜索：`search {"query":"...","path":".","glob":"*.py","include_ignored":false}` 默认遵循项目 `.gitignore`，可按文件聚合或使用限制长度的正则。
- 文件管理：`mkdir`、`copy`、`move`、`rename`、`trash`、`list_trash`、`recover`。目标存在时默认拒绝；显式 `overwrite:true` 只覆盖普通文件并保留备份。此电脑模式支持跨盘 / 跨项目移动，审批卡会标注跨项目或跨磁盘。回收站可恢复到原路径或指定安全目标。
- 附件：`import_file` / `export_file` 只接受显式审批的普通文件，不覆盖目标，拒绝系统、应用、隐藏、凭据和重解析点路径。
- 文件卡：`file_card {"path":"..."}` 只返回路径、类型、大小和校验信息，不执行文件；工作台文件浏览的「定位」调用资源管理器选中文件。

### 计划、方案与后台任务

- `plan {"steps":["..."]}` 返回用户批准后的计划。
- `choice {"question":"...","options":["A","B"]}` 在审批页显示方案选择卡，返回用户选中的编号和文本。
- `run {"argv":["python","-m","pytest"],"timeout":120,"idempotency_key":"test-1"}` 进入持久队列，返回持久 `task_id`。同一连接、会话和幂等键重试只返回旧回执，不重复启动。
- `task_presets {}` 列出工作区预设。`desk.tasks.json` 可显式声明：

  ```json
  {"tasks":{"unit":{"argv":["python","-m","pytest","-q"],"timeout":300}}}
  ```

  也会识别 `package.json` 的 `test/build/lint/dev/start` 和 Python 测试项目。`run` 可用 `{"preset":"unit"}` 调用；预设只替换 argv，仍按本机审批运行。
- `task_control {"task_id":"...","op":"cancel|pause|resume|priority|instruct", ...}` 控制任务。暂停 / 恢复使用 Windows 进程树暂停；取消、超时和服务退出关闭 Job Object，清理子进程。日志分段保存在 `tasks` 状态目录，返回退出码、stderr、指令和改动文件。
- 同一项目任务串行，最多同时运行 3 个不同项目；工作台也支持暂停排队、插队和提高优先级。服务在断线重连期间保留任务；真实进程重启后旧运行任务会明确标记为 `interrupted`，不会自动重跑。 已结束任务的文件变化基于任务前后有界快照保存，查询时不再重扫项目。回执可能标记为部分或不可用；这是任务窗口内观察到的文件变化，不保证能区分同时进行的手动编辑。补充指令会出现在回执里，等模型下次查看，不会直接改变已经运行的命令。

### Web、Windows 与 Godot

- `preview {"port":3000,"steps":[{"action":"fill","selector":"#name","value":"demo"},{"action":"click","selector":"#go"},{"action":"expect_text","text":"完成"}]}`：仅允许 `127.0.0.1`，返回最终截图、控制台、页面异常、HTTP 错误、失败请求和被拦截的外站 URL。默认阻止外站请求、外部导航和 WebSocket；交互最多 12 步，按键使用白名单。
- `windows {"query":"..."}` 列出可见 Windows 顶层窗口；`window_capture {"title":"精确标题"}` 只截取指定单窗口，不截全屏。
- `godot_status` / `godot_launch` 启动可信项目，`godot_input` 向明确窗口发送受控按键，`godot_record` 采集 2–5 秒窗口动画 WebP 和帧时间。按键只投递到已批准的精确 HWND，不向其他窗口广播。当前机器未安装真实 Godot，已用本机独立窗口验证 Windows 截图、输入与短录屏，并用本地启动器夹具验证任务入口；真实 Godot 引擎的实机运行应另行实测。

## 授权模型

| 请求类型 | 可用的本机决定 |
| --- | --- |
| 低风险只读：目录、文本、搜索、图片、项目 Git 只读、方案预览等 | 拒绝、仅本次、允许同类低风险（绑定当前连接和项目，可在「会话项目」撤销） |
| 写入 / 预览交互 / 文件管理 / Godot 输入 | 拒绝、仅本次 |
| 完整 PowerShell、删除/回收、Git 提交/切换/推送、后台命令、Godot 启动 | 只允许逐次明确确认，不接受“允许同类” |

审批卡显示实际连接、会话、项目、路径、完整命令或文本差异、风险级别和过期倒计时。待审批可以撤销，连接断开、工作区切换、会话暂停或服务暂停都会撤销未完成请求并停止相关任务。工作台不会自动点击 Google 的连接确认卡。

## 连接与安装

- ngrok、自定义域名和自有 HTTPS / Caddy / Cloudflare 反向代理保留。
- 「连接设置」新增可选的 Tailscale Funnel。必须由本机官方 `tailscale` CLI 登录并启用 MagicDNS；工作台只写 443 端口根路径，若已有其他 Serve/Funnel 配置会拒绝覆盖。域名和 OAuth 记录保留，重启时若 Funnel 已指向同一端口会复用。
- `scripts/Setup.ps1` 创建隔离 `.venv`、检查 WebView2、FFmpeg 的 `libx264`、AAC 和 `scale reset_sar`，运行 `app/selfcheck.py` 并写入安装报告。它不修改全局 PATH。
- 本机 Antigravity 联动页只读本机 CLI/桌面 transcript 历史，提供剪贴板手动移交并单独说明网页额度与 agy 额度。当前机器未发现独立 `agy` CLI，未实现或宣称其 ACP 自动后端；没有读取浏览器 Cookie 或调用私有接口。

## 本轮验收限制

- 真实的 Google 网页 / App 配对、Google 端确认卡、ngrok 账号和真实 Tailscale / Cloudflare 公网链路未重新实测；这些路径只保留原有实现或用本机夹具验证。
- 当前 checkout 没有生成的视觉模型、Whisper 和 QuickJS/Skia 包，因此 OCR、可选转写和自定义动态特效没有重新跑实际模型；标准视频导入、剪辑、导出、重新抽帧、ZIP 导入和图片读取已回归通过。
- 在临时源码副本中从 Python 3.12 实际创建了全新隔离 `.venv`、安装了 requirements 并运行安装脚本自检，WebView2、Python 包和 FFmpeg 检查通过；为了缩短测试时间跳过了可选视觉/渲染包，未在全新 Windows 操作系统镜像上实际装包。
- 未连接真实 Godot 二进制；Windows 单窗口截图、按键和动画录制使用独立 Tk 测试窗口实测。

见 [工作台回归验收](workbench-regression.md)，用两个真实网页聊天验证工作区和任务隔离。
