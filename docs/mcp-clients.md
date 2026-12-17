# ChatGPT、Claude 与其他 MCP 客户端
Gemini Desk 的 HTTPS `/mcp` 支持标准的 Streamable HTTP、OAuth 授权码、PKCE S256 和动态客户端注册（DCR）。支持这些能力、允许添加自定义 MCP 的远程客户端可以尝试接入；本版本不把 STDIO-only、只支持 CIMD 或专有接口的客户端说成已支持。云端调用需要工作台和现有 HTTPS 入口在线。原有 Gemini 回调始终保留。

1. 在 Windows 工作台 **连接管理 → 其他 MCP 客户端 → 回调设置**，选择客户端。
   - ChatGPT：将其自定义 MCP 配置界面显示的完整生产回调地址复制到 ChatGPT 一栏。不要猜回调 ID，也不要填 MCP 服务器地址或 API 密钥。参考 [OpenAI OAuth 文档](https://developers.openai.com/plugins/build/auth#redirect-url)。
   - Claude：勾选 Claude，使用 [Claude 文档所列的官方回调](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp)。在 Claude 连接器中选 OAuth → 自动注册（DCR），不是「Claude 的发布身份（CIMD）」。
   - 其他：从受信任的客户端文档复制确切 HTTPS 回调，每行一条。需要标准 DCR + S256；不允许通配符、URL 查询、片段或内网回调。地址只用于精确比较，工作台不会抓取或连接到这些回调站点。
2. 保存后正常退出并重开工作台（直接关窗只会收起到托盘）。在客户端添加工作台复制的完整 HTTPS `/mcp` 地址；身份验证保持 OAuth。不要选无身份验证或在 URL 中放密钥。
3. 从自己的客户端发起授权。在工作台输入网页上的一次性请求码，确认后返回授权页继续。不要把配对码或令牌分享给他人。
4. 每个授权连接独立。首次用专门的测试文件夹和「手动批准」或「只读」确认能列文件；写入和命令仍受工作台审批。工具可能仍显示 Gemini Desk 品牌名，这不表示用了 Gemini 的模型或额度。
5. 移除回调并重启只阻止新的配对，不会自动注销已关联账号。要撤销旧连接，在工作台「连接管理」对该连接执行「断开连接」。
