# 使用教程

## 设置项目和审批

1. 在工作台选中当前 Google 连接并设置项目文件夹。需要跨盘时，切到「此电脑」，再选择一个默认项目。
2. 在「待审批」点「默认全部运行」，核对项目路径。此设置按连接生效，项目外的素材和输出路径仍会触发审批。
3. 在 Gemini 聊天选择已关联的应用，发出具体任务。跨项目时使用完整路径，例如 `E:/素材/音乐.wav`。

![跨项目剪辑请求显示素材路径和仅允许一次按钮](images/approval.png)

各模式允许的操作和媒体数据回传范围见[权限与隐私](permissions.md)。

在「此电脑」模式下，只查可用空间时，直接说「@Gemini Desk 用 `disk_space` 查 C 盘空间，不要运行 PowerShell」。核对审批卡上的盘符。若要以后在本会话和项目查询同一组已确认的固定盘，可选「允许该组盘符」。

## 从素材到成片

1. 把原片、配乐与字幕存入项目。ZIP 素材包可让 Gemini 调用 `import_assets` 导入一个新目录。
2. 让 Gemini 调用 `inspect_media`，先核对原片时间码、抽帧和音轨。需要辨认对白时，指定一段转写。
3. 用 `render_video` 导出一个新 MP4。给出片段范围、顺序、配乐和字幕，需特效时写明生效时间。
4. 查看输出校验和抽帧。在工作台「文件浏览」里按时间点播放并检查画面、字幕与声音。

可以直接在 Gemini 里发送这段任务：

> 用 Gemini Desk 检查项目里的「原片.mp4」。先确认时长和画面，核对 0 至 8 秒能否作为开场。另存为「成片.mp4」，在第 1 至 3 秒显示标题「开场」，导出后回读画面和音轨。依据你实际收到的画面或本机识别结果说明检查情况。

如果连接还显示旧工具，可以用 `read_image` 读取视频抽帧，路径后缀 `#t=2.5` 指定秒数，`#speech=0` 请求转写开头。让 Gemini 调用 `list_files`，查看旧版 `run_shell` 中的固定剪辑与导入模板。收到 `pending` 或 `running` 后，用原任务编号调用 `request_status`。

## 把 Gemini 当作项目 Agent

新的工作流在 [Windows Agent 工作台](agent-workbench.md) 中完整说明。最短用法是在每个聊天开头让 Gemini 建立一个独立 session：

> 调用 session_action，action 填 open，payload 填 `{"title":"当前聊天"}`。记住返回的 session_id，之后每次调用都带上它。

然后在工作台「会话项目」里给这个会话绑定项目，或让 Gemini 提交 `session_action bind` 并由你在电脑端批准。这样两个聊天可以各自处理不同项目，暂停、关闭或修改一个会话不会改变另一个。

常用 `project_action` 示例：

- 读状态与计划：`status`、`diff`、`batch_read {"paths":["src/main.py"]}`、`plan {"steps":[...]}`。
- 修改前预览：`dry_run`，确认逐文件 diff 和 SHA 后再提交 `patch`。
- Git：`stage {"paths":["a.py"]}`、`commit {"message":"..."}`、`switch {"branch":"feature/x","create":true}`、`push {"branch":"feature/x"}`。提交范围是整个暂存区，审批卡会显示暂存统计；完整 Git 操作不经过整段 PowerShell。
- 后台任务：`run {"argv":["python","-m","pytest"],"timeout":120,"idempotency_key":"pytest-1"}`，或先用 `task_presets` 查看工作区预设。任务运行后用 `task_status(task_id)` 查询，断线重连或重复提交不会重复启动。
- 工作台控制：任务页可以暂停/恢复进程树、取消、暂停排队、插队或写补充指令；方案不确定时可让 Gemini 用 `choice` 发出选择卡。
- 可视化验收：让 Gemini 启动本机 Web 任务后调用 `preview {"port":3000,"steps":[...]}`；它只连接 127.0.0.1 并阻止外站请求。Windows 窗口用 `windows` + `window_capture {"title":"..."}`，不要用桌面全屏截图替代。

## 权限决定怎么选

- **仅允许一次**：只执行当前请求，适合修改、运行或一次性读取。
- **允许同类低风险**：只在审批卡标为低风险时出现，只放行同一连接、同一项目内的同类只读请求；可在「会话项目」随时撤销。
- **默认全部运行**：连接级项目策略，仍不覆盖完整 PowerShell、任意后台命令、删除、Git 写入等高风险操作。
- **暂停会话**：该 session 不再接收新请求，已有待审批请求被拒绝，运行中的该会话任务被取消。

每个连接和项目独立保存设置。关闭窗口或切换项目会取消相关待审批请求；断开连接会停止该连接的任务和会话。

## 文件整理、回收与附件

在工作台「此电脑」模式选择默认项目后，相对路径指向该项目，完整 `D:/素材/...` 路径会逐次审批。`move` 可跨盘或跨项目移动，默认遇到同名目标就拒绝；只有明确 `overwrite:true` 才覆盖普通文件并先备份。`trash` 移入受保护回收站，`list_trash` 查看，`recover` 恢复原处或指定安全位置。

`import_file` / `export_file` 用于把已获批准的普通附件复制入项目或导出到存在的目标目录，不会覆盖同名文件。它们不替代 ZIP 素材包导入；媒体素材仍可用 `import_assets` 解包到新目录。工作台「文件浏览」里的「定位」只会在资源管理器选中当前文件，不会运行它。

## 视频链路

原有 `inspect_media`、`render_video`、`import_assets` 和 `read_image` 保持兼容。建议先用 `inspect_media` 看时间码与音轨，再导出新 MP4 并用 `inspect_media` 复核成片；标准导出、字幕、配乐、抽帧、图片和 ZIP 导入在本轮 Windows 回归通过。若 checkout 没有安装可选视觉/转写/特效包，先按[离线模型说明](../docs-models.md)配置再用 OCR、语音转写或 QuickJS 自定义特效。
