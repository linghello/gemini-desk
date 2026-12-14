# 安装与部署

## Windows 工作台

1. 安装 Windows x64 版 Python 3.12 与 [Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)。
2. 从 [v4.4.1 Release](https://github.com/linghello/gemini-desk/releases/tag/v4.4.1) 下载并解压源码 ZIP，打开该目录内的 PowerShell。
3. 执行以下命令安装项目依赖。脚本会创建隔离的 `.venv`、写入 vendor 路径、安装依赖，然后自检 WebView2、Python 包、FFmpeg 的 libx264/AAC 编码器与 `scale reset_sar`，并把报告写到当前用户的 `GeminiDesk\Studio\install-report.json`。

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Setup.ps1
   ```

   已有依赖环境可加 `-SkipDependencies` 只做隔离环境和自检；脚本不会修改全局 PATH 或已有安装，也不依赖已有系统 Python 的路径配置。

4. 建立 `app/bin`，放入以下 Windows x64 可执行文件。安装器会优先使用这里的文件。
   - `ngrok.exe`。使用工作台校验通过的 [ngrok 3.39.14 官方 ZIP](https://bin.ngrok.com/a/keohpVssiDo/ngrok-v3-3.39.14-windows-amd64.zip)。解压后的 SHA-256 为 `648ff3d00155422ec0f2c0bc86450288aff7d0ad2c55621517bb8119abb06899`。
   - `ffmpeg.exe` 和 `ffprobe.exe`。从 [FFmpeg 下载页](https://ffmpeg.org/download.html#build-windows) 选择 Windows 完整构建，确认含 libx264 和 libass。
   - 使用 Tailscale Funnel 时可选安装官方 `tailscale` CLI；安装后可在工作台「连接管理」查看诊断。
5. 启动工作台。

   ```powershell
   & .\.venv\Scripts\pythonw.exe -I -B .\app\desk.pyw
   ```

需要画面描述时，按[离线模型说明](../docs-models.md)下载权重。Windows OCR 使用系统已安装的识别语言。转写需安装 Python 3.14 的 Whisper 运行环境并预先下载 Base 权重，默认读取当前用户的 `.cache/whisper/base.pt`。

## 关联 Gemini

如果已有自己的域名，可通过 [自定义域名设置](domains.md) 使用 ngrok 自定义域名、Tailscale Funnel 或独立 HTTPS 入口。

1. 在工作台打开「连接管理 → 连接设置」，选择 ngrok 默认地址、ngrok 自定义域名、自有 HTTPS 入口或 Tailscale Funnel。ngrok 默认模式粘贴当前 ngrok 账号的 Authtoken；Tailscale 模式先登录官方 CLI 并启用 MagicDNS。
2. 点击「复制地址」，在需要关联的 Google 账号中打开 [Gemini 关联应用](https://gemini.google.com/customize/connectors)，进入「自定义」添加 MCP 地址。
3. 在浏览器完成授权，把网页给出的 **One-time request code** 填入工作台并确认。回到授权页点 **Continue to application**，保存关联。
4. 回到 Gemini 聊天选择该关联应用，从列出项目文件开始测试。不同 Google 账号可分别配对和设置权限。

工作台与文件均留在 Windows 主机，ngrok 提供 HTTPS 入口。关窗会收起到托盘，「退出服务」会停止接收请求。电脑需要联网且服务在线。当前发布包支持 Windows x64。

## 排查

- **地址未上线**。核对 ngrok 文件版本和校验值，确认账号已验证、令牌有效。
- **Gemini 提示地址无效**。复制工作台完整的 HTTPS 地址，包含末尾的 `/mcp`。确认账号界面有自定义 MCP 入口。
- **工具列表仍旧**。先让 Gemini 调用 `list_files` 查看当前服务提供的用法。旧版工具有兼容调用，见[使用教程](usage.md)。
- **重新打开要求配对**。检查是否仍在同一 Windows 用户、同一 ngrok 地址与同一 Google 账号下使用。Google 授权失效时需重新关联。
- **连接诊断**。工作台「连接管理」会显示当前提供方式、是否在线、已授权连接数、公开地址是否含有凭据，以及 ngrok/Tailscale 的具体提示。更换域名或填写配置后，退出服务再打开工作台生效。

## 固定地址与重启

首次启动后，从「连接管理 → 复制地址」获取完整 HTTPS MCP 链接，并确认它使用当前 ngrok 账号的固定域名。可以在服务重启后重新复制，核对域名和 `/mcp` 路径是否一致。地址保持一致且 Google 授权仍有效时，原关联可继续使用。换 ngrok 账号或域名时，在 Gemini 里更新关联并重新配对。

固定域名负责找到本机服务。每个 Google 连接仍有自己的配对记录和文件权限。请参阅[权限与隐私](permissions.md)。
