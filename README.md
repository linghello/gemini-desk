# Gemini Desk

**把 Gemini 当作 Windows 上的本地任务 Agent，让每次对话直接推进项目。**

在 Gemini 聊天里交代任务，由 Gemini 规划步骤并通过 MCP 调用工具，Gemini Desk 在你的电脑上按权限执行。Gemini 可以直接查找和修改工作区文件、运行受支持的命令，也可以从查看素材一路做到剪辑、导出和复核成片。

**让额度花在任务上。** 分析、规划和决策留在 Gemini 对话里，文件处理、视频编码和本机识别交给电脑。Gemini 可以读取执行回执继续做下一步，减少重复描述项目、来回上传文件和手工复制命令所占用的对话。Gemini 的模型请求与工具调用仍适用 Google 的额度规则。

例如，在 Gemini 里说「检查项目里的原片，剪出前 8 秒、加标题并导出，然后回看检查字幕和声音」。工作台会读取本机素材、执行获准的剪辑并回传结果。

[当前公开版 v4.5.0](https://github.com/linghello/gemini-desk/releases/tag/v4.5.0) · [Windows Agent 工作台](docs/agent-workbench.md) · [自定义域名](docs/domains.md) · [安装与部署](docs/deploy.md) · [使用教程](docs/usage.md) · [权限与隐私](docs/permissions.md) · [可选识别模型](docs-models.md)

## 固定 HTTPS 地址，一次关联后可继续使用

工作台支持 ngrok 默认地址、ngrok 自定义域名、可选 Tailscale Funnel，也支持 Cloudflare Tunnel、Caddy 等自有 HTTPS 入口。在同一台电脑上重新启动时，如果仍使用原来的 HTTPS 域名，且 Google 授权有效，Gemini 可以沿用现有连接。工作区、审批方式和各连接的设置由本机保存。新账号可以使用同一个网址单独配对。

地址示例为 `https://desk-example.invalid/mcp`。实际地址以工作台的「连接管理」为准。地址固定能省去频繁重新配对，电脑在线且服务运行时才可访问。

## 工作台

![全盘模式下的工作台同时显示当前项目和审批方式](docs/images/workspace.png)

在「此电脑」模式下仍可选择默认项目。启用「默认全部运行」后，当前连接的项目内请求可以自动执行。跨项目请求会显示实际路径，由你单独批准。

| 功能 | 支持内容 |
| --- | --- |
| [完整 PowerShell](docs/powershell.md) | 此电脑模式下逐条确认，可分析磁盘、整理跨盘文件和调用项目外工具。批准后可访问账户能访问的文件，不受项目保护 |
| [结构化 Git 与补丁](docs/agent-workbench.md) | status / diff / log / branches、分层审批 stage / commit / switch / push；多文件差异、dry_run、SHA、整批审批和失败回滚 |
| [文件工作台](docs/agent-workbench.md) | 批读、按行读取、遵循 .gitignore 的搜索、目录创建、复制、移动、重命名、可恢复回收站、受控附件、文件卡定位 |
| [多会话与任务](docs/agent-workbench.md) | 每个聊天独立 session_id / 项目 / 权限；持久后台队列、日志、退出码、超时、取消、Windows 进程树暂停恢复、幂等重试与工作区预设 |
| [可视化验收](docs/agent-workbench.md) | 本机 Web 交互截图和控制台/网络错误、Windows 单窗口截图、受控按键、短录屏与 Windows Godot 启动入口 |
| [Antigravity 联动](docs/agent-workbench.md) | 只读本地历史恢复与剪贴板手动移交；没有可用 ACP CLI 时明确显示缺口，不宣称自动接管原生对话 |
| 素材导入 | 从本机 ZIP 提取图片、音视频与字幕，跳过脚本 |
| 素材分析 | 带时间码的抽帧、播放片段、音量检查、系统 OCR，可选离线画面描述和转写 |
| 剪辑与特效 | 裁切、拼接、配乐、字幕、斜切分屏、动画字效、粒子和频谱 |
| 自定义渲染 | 独立 QuickJS 绘图函数接收时间和频谱，返回图层指令 |
| 导出复核 | 输出 MP4，回读画面与音轨，返回校验结果 |

## 预览与渲染

![文件浏览中显示视频时间码和本机识别](docs/images/analysis.png)

在「文件浏览」中指定秒数取帧或播放片段。图中使用演示账号和合成素材。

![带动态标题、斜切分屏、粒子和频谱的测试成片分镜](docs/images/render.jpg)

测试成片的时间码分镜。Gemini 客户端有时只保留 MCP 的文字结果，可据本机 OCR、画面描述和音轨数据复核。聊天里的附件需要先存到本机项目目录。

## 鸣谢

项目与 Google 无隶属关系。连接、审批和部分 Windows 能力源自 [Gemini-Bridge](https://github.com/Sword-New-New/Gemini-Bridge)，上游许可随源码保留。Tailscale 与 Antigravity 参考项目的 commit 和许可记录在 [Windows 验收表](docs/windows-review.md)。
