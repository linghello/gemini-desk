# Windows 工作台增量验收

基线为本地 main 的 `1e79717`。原仓库没有 AGENTS.md；本轮保留原有未提交增量并在其上继续实现。实际启动入口是 `scripts/Setup.ps1`、`app/desk.pyw`、`app/panel.py` 和 `app/host.py` 的 `make_app`。没有修改或启动用户正在使用的生产连接；审计后的源码、测试和文档已提交并推送到公开仓库 main，未创建新的 GitHub Release。

## 参考代码与许可

|简称|仓库和 commit|核对位置|许可|
|---|---|---|---|
|B|Sword-New-New/Gemini-Bridge `89716d2c2114373b5e9eeee9ecb314e416890df1f9d3530b6da9a46f0de306e1`|backend/gemini_bridge/git_tools.py、project_tasks.py、windows_jobs.py、window_screenshot.py、path_reveal.py、plugins/web、plugins/godot、extension/src/bridge_overlay.js|MIT|
|T|Finch0714/Gemini-Bridge-Tailscale `4f3519e7e6dca4fb3520b858f2668977743ae840`|native/host.py 的 Tailscale status、Funnel 冲突检查与切换|根目录未找到 LICENSE；只参考行为，没有复制其代码|
|A|jij793053-prog/antigravity-mobile-workbench `11c90de3cacd42d86cdb81fdf8e8a4b242877d0e`|agy_mobile_server.py 的会话发现、历史 transcript、ACP 入口和用量字段|MIT|
|W|mcl19909949541/antigravity-gemini-web-bridge `2d1d8ffa35ae1519710286e5d8176c767a191570`|server.mjs 的会话 / 历史 API、bridge-dom.js 的网页会话发送模型|MIT|

项目原有 vendor 许可和版权文件保留；新增代码不包含上述项目的登录 Cookie、私有令牌或真实会话内容。

## 已交付能力与覆盖表

|领域|基线 → 本轮|参考与验收|
|---|---|---|
|结构化 Git 只读|未暴露 → 已可用|B git_tools。`status/diff/staged/log/branches` 经 Gate 审批运行，临时仓库验过脏工作树、暂存区内容和分支列表|
|Git 写入与索引保护|未暴露 → 已可用|B git_tools。`stage/commit/switch/push` 逐次审批；commit 前记录 HEAD、索引和状态指纹，审批期间 index 被改动会失败；用本地 HTTP smart Git 服务完成真实 push 并核对远端 ref|
|批读、按行、搜索、补丁|缺失 → 已可用|批读 1–16 文件及行范围；`dry_run` / `patch` 输出逐文件 unified diff；SHA-256 不一致或新建失败会阻止写入|
|SHA、备份与回滚|部分可用 → 已可用|已有文件写入前备份 original.bin；保存后回读校验；批量中第二项失败时恢复第一项并清理本批新建文件；unrestorable 路径在错误中列出|
|目录与文件整理|缺失 → 已可用|B overlay。`mkdir/copy/move/rename`，默认拒绝覆盖，显式 overwrite 保留备份；此电脑模式跨盘/跨项目移动会在审批卡标注并真实复制移动|
|回收与恢复|缺失 → 已可用|受保护工作区回收站 `trash/list_trash/recover`，支持恢复原路径或指定目标，不覆盖目标；比直接 unlink 可审计|
|忽略规则|缺失 → 已可用|B project_tree。`project_action search` 递归读取嵌套 `.gitignore`，`include_ignored` 可显式包括；`operations.search` 旧接口保留|
|受控附件|缺失 → 已可用|B file_cards/path_reveal 思路。`import_file/export_file` 只接受显式审批的普通文件，流式 SHA-256 校验、不覆盖，拒绝系统/应用/隐藏/凭据/重解析点路径|
|文件卡与定位|缺失 → 部分可用|MCP `file_card` 只返回定位元数据不执行；工作台文件浏览「定位」调用 Explorer 选中具体文件。自动测试验证 file_card；未自动断言 Explorer 窗口动作|
|后台任务与进程树|未暴露 → 已可用|B windows_jobs。持久 task_id、stdout/stderr/分段事件日志、状态、退出码、超时、取消；同一项目串行、不同项目最多并发 3 个；暂停/恢复 Windows 进程树；超时和显式取消都验证子进程终止|
|断线重连与重启恢复|未暴露 → 已可用|幂等键在同一连接/会话内只复用旧回执；服务重连保持任务；新 TaskManager 读取旧 running 记录会标记 interrupted，绝不自动重跑；MCP 重复提交不生成第二个任务|
|工作区预设任务|未暴露 → 已可用|`desk.tasks.json` 显式预设、package.json scripts、pytest 自动检测；测试用预设真实启动并返回日志|
|计划、方案卡、队列控制|部分可用 → 已可用|`plan`、`choice` 方案选择卡、任务优先级/插队、补充指令、排队暂停、暂停/恢复任务、取消；工作台任务页展示状态、日志、改动文件|
|多会话独立项目|部分可用 → 已可用（需显式 session_id）|每个 session 可单独绑定文件夹或此电脑项目、选继承/只读/逐次询问/暂停；两个 session 绑定不同项目并分别写入验证隔离；关闭或暂停一个不影响另一个|
|细粒度授权|部分可用 → 已可用|审批卡显示连接、项目、路径、命令、差异和风险；低风险只读可“允许同类”并绑定连接+项目，可撤销；写入/命令/删除/Git 写入/Godot 启动仅本次或拒绝；待审批可撤销|
|本机 Web 预览|缺失 → 已可用|无 Playwright 依赖的 Edge/Chromium CDP 驱动。启动已批准应用后返回截图、控制台/页面/HTTP/请求错误；真实执行 fill/click/expect_text/wait；外站请求、外站导航和 WebSocket 被拦截并报告|
|Windows 窗口与输入|缺失 → 已可用|B window_screenshot。列出可见窗口，按唯一精确标题截图；独立 Tk 窗口实测 PNG 截图、按键序列和 2 秒窗口动画 WebP；输入只向已有明确目标 HWND 投递窗口消息，不向其他窗口广播|
|主题与暗色工作台|已可用 → 已修复|保留跟随系统/浅色/深色；修复暗色首页 .hero .btn 固定浅底导致的浅底浅字/反色问题，真实 Chromium 暗色截图与按钮对比度自动断言通过|
|Godot 插件|缺失 → 部分可用|B plugins/godot 仅参考接口，Windows 输入/录屏为本机实现。启动器入口用本地 .cmd 夹具经 Job Object 实际启动；窗口输入、截图、动画录制用独立 Tk 窗口实测；机器未安装真实 Godot，真实引擎运行未实测|
|视频与媒体链路|已可用，已回归|保留原链路；临时合成 MP4/WAV/PNG/SRT 经 Gate 完成 inspect、render（字幕、配乐、淡入淡出、竖屏尺寸）、完整解码、抽帧复核、图片读取和 ZIP 安全导入。OCR/Whisper/QuickJS/Skia 生成包不在 checkout，未重跑可选模型|
|Antigravity 联动|缺失 → 部分可用|B/A/W 思路。工作台独立联动页可读取只读 transcript 历史和手动移交到剪贴板；不读 Cookie、不调用私有接口；当前机器没有独立 agy CLI，发现与无后端提示用合成历史测试，ACP 自动后端未宣称已交付|
|固定连接|部分可用 → 部分可用|保留 ngrok 默认/自定义、自有 HTTPS / Caddy / Cloudflare 反代；新增可选 Tailscale Funnel，启动/停止/状态/冲突保护/同地址重启复用经假 CLI 生命周期测试；真实 Google OAuth、Tailscale 账号与 Cloudflare 公网链路未重测|
|安装与自检|部分可用 → 已可用（隔离安装流程）|Setup.ps1 在临时源码副本中从 Python 3.12 创建全新 .venv，真实安装 requirements.txt（-SkipOptionalPackages 跳过可选视觉/渲染包），写 vendor .pth，检查 WebView2、FFmpeg libx264/AAC/scale reset_sar，输出报告；全部必需项通过。未在全新 Windows 操作系统镜像上实际装包|
|移动端|不适用|按要求不做 Android/iOS/APK/移动网页/扫码/同步|

## 自动化测试

测试入口：

```powershell
& .\.venv\Scripts\python.exe -B -m unittest discover -s tests -p "test_*.py" -v
```

测试文件与覆盖：

- `test_review.py`：待审批期间文件变化、重复 SHA、批量失败回滚、脏 Git 工作树。
- `test_preview.py`：已有未提交改动的 Web 项目，读状态/批读/计划、启动本机服务、检查日志和截图、修复错误后重新截图、最终 diff 且保留原改动。
- `test_workbench_core.py`：文件全生命周期、忽略规则、附件、Git 真实提交/切换/推送、session 隔离、低风险授权撤销、任务幂等/恢复/超时/取消/暂停恢复/队列并发/优先级/指令、预设、方案卡。
- `test_desktop.py`：真实本机 HTTP 页面交互与外站隔离、Windows 窗口枚举/截图/按键/动画、Godot 启动器夹具。
- `test_media_regression.py`：合成视频剪辑导出、复核抽帧、图片、ZIP 安全导入。
- `test_mcp_workbench.py`：真实 Streamable HTTP MCP TestClient 验证工具列表、session_id 路由、审批、幂等 task、task_status/list、连接撤销拒绝。
- `test_connections.py`：Endpoint 配置、Tailscale Funnel 假 CLI 生命周期与冲突拒绝、Antigravity 合成历史、安装后自检。
- `test_computer_ops.py`：模拟 Windows 固定盘下相对路径、跨盘移动审批、回收恢复和受保护路径拒绝。
- `test_ui.py`：实际 `panel.page_html()` 在 Edge/Chromium 中渲染首页、会话、任务、Antigravity、诊断页，断言无控制台/页面错误。
- 临时副本安装：`scripts/Setup.ps1 -Python <Python 3.12> -SkipOptionalPackages` 在隔离目录创建 .venv、下载并安装 requirements、运行 selfcheck，必需检查全部通过。

最终完整回归使用上面的 discover 命令执行，结果为 **Ran 33 tests in 49.127s — OK**（包含 test_preview 导入 test_review 产生的重复继承用例；所有实际断言均通过）。同轮还完成：临时源码副本的隔离 .venv 创建与 requirements 安装、Setup.ps1 自检、UI 页面在 Chromium 中无控制台错误的实际渲染检查、暗色首页工作区按钮对比度检查。详细限制见 [Agent 工作台](agent-workbench.md)。

## 未实测与后续边界

- 真实 Gemini 网页 / 桌面 App 的工具调用和配对没有在本轮重新进行；MCP 端到端使用官方客户端库的真实 HTTP 请求验证，Google 端仍需用户在已关联的会话里以 `@Gemini Desk` 触发。
- MCP 标准没有把 Gemini 原生聊天 ID 暴露给本机，所以多会话隔离依赖模型为每个聊天调用 `session_action(open)` 并传回 `session_id`；未传时保持旧默认工作区兼容行为。
- 本机没有真实 Godot 可执行文件；Godot 启动器、窗口输入与录屏分别在本地夹具和独立 Windows 窗口验证，不能替代真实游戏引擎项目的兼容性测试。
- 没有独立 agy CLI/ACP 可用；Antigravity 页面明确显示后端不可用，只提供历史只读与手动移交，不冒充原生主聊天同步。
- 没有修改用户当前正在运行的 Gemini Desk 安装、快捷方式、固定连接、OAuth 记录或 ngrok 令牌；公开仓库只包含审计后的源码、测试和文档。
