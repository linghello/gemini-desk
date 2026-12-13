# Gemini Desk

Windows 上的 Gemini MCP 工作台。按连接设置项目目录与审批方式，支持项目内自动读写、受支持的命令、视频分析和 MP4 导出。全盘模式仍可指定默认项目，跨项目操作逐次审批。

## 从源码启动

需要 Windows x64、Python 3.12 和 Edge WebView2。运行 `powershell -ExecutionPolicy Bypass -File scripts/Setup.ps1` 安装项目依赖。将官方 Windows 版 ngrok、FFmpeg 和 FFprobe 的可执行文件放在 `app/bin/`，FFmpeg 应支持 libx264、AAC 和 libass。启动 `.venv\Scripts\pythonw.exe -I -B app\desk.pyw`，从工作台设置 ngrok 并关联 Gemini。请只通过本机界面设置令牌。

- 文件浏览支持按秒取帧、播放片段和检查成片。Gemini 客户端可能仅接收工具回执的文字部分，可参考时间码、本机 OCR 和可选的画面描述。
- 视频支持裁切、拼接、字幕、配乐、斜切分屏、动态字效、粒子和频谱。自定义绘图函数在独立 QuickJS 进程中执行，通过 JSON 返回图层。
- ZIP 导入支持已经落盘的图片、音视频和字幕。Gemini 聊天中的附件需要先下载到已授权目录。
- Florence‑2 权重为可选组件，详见 [模型说明](docs-models.md)。本机 Whisper 转写需要另行安装，当前版本识别 Windows 用户目录下的 Python 3.14 和 Whisper Base 缓存。

本仓库与 Google 无隶属关系。连接和审批组件使用 [Sword-New-New/Gemini-Bridge](https://github.com/Sword-New-New/Gemini-Bridge)，上游许可证随源码保留。
