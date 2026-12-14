# 配置自己的域名

在「连接管理 → 连接设置」选择连接方式。旧配置继续使用已关联的 ngrok 默认地址。保存后，退出服务并重新打开工作台。

| 方式 | 谁提供公网 HTTPS | 需要准备什么 |
| --- | --- | --- |
| ngrok 默认地址 | ngrok | ngrok 账号和令牌 |
| ngrok 自定义域名 | ngrok | 在 ngrok 账号中添加域名，按其控制台完成 DNS 验证和绑定，填写该域名与同账号的令牌 |
| 自有 HTTPS 反向代理 | 自己运维的代理或隧道 | 可从互联网访问的域名、有效 TLS 证书，以及通向工作台本机端口的代理 |
| Tailscale Funnel（可选） | Tailscale | 已登录官方 Tailscale CLI 的 Windows 电脑、启用 MagicDNS、设备的 `.ts.net` 域名和允许 Funnel 的 tailnet 策略 |

## 通过自己的反向代理部署

1. 在工作台选「自有 HTTPS 反向代理」，填完整 HTTPS 域名和一个未占用的本机端口，例如 `8765`。
2. 让代理把**整个域名**转发到工作台的 `127.0.0.1:8765`。保留公开域名的 Host、请求路径和 Authorization 请求头。授权流程还使用 OAuth 发现和授权端点。
3. 示例使用同一台电脑上的 Caddy。把示例域名换成自己控制的域名，并配置 DNS 指向可提供公网 HTTPS 的入口。

   ```caddyfile
   desk.example.org {
       reverse_proxy 127.0.0.1:8765
   }
   ```

4. 从外网验证 HTTPS 后，在 Gemini 中添加 `https://desk.example.org/mcp` 并配对。切换域名会改变 OAuth 发行者，需要用新地址重新关联。使用同一域名且授权有效时，重启可沿用原关联。

代理模式下，工作台只监听本机回环地址。「在线」表示本地服务启动，公网 TLS 和可达性由代理负责。若使用出站隧道，将该隧道的本机源站指向上述端口。工作台无需获得 ngrok 令牌。

参考 [ngrok 自定义域名](https://ngrok.com/docs/universal-gateway/custom-domains) 和 [Caddy 反向代理](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)。

## Cloudflare Tunnel

1. 先将域名加入自己的 Cloudflare 账号，并在安装工作台的 Windows 电脑上运行该账号的 `cloudflared` 连接器。
2. 在 Cloudflare Tunnel 的 **Published application routes** 添加公开子域名，例如 `desk.example.org`，服务类型选 HTTP，源站设为 `127.0.0.1:8765`。默认保留公开 Host。若曾设置 **HTTP Host Header** 覆盖值，请清除覆盖或设置为该公开域名。
3. 在工作台选择「自有 HTTPS 入口」，填相同域名和端口，保存后重开。Cloudflare 对外提供 HTTPS，通过出站隧道把请求转给本机，通常不用向公网开放路由器端口。
4. 验证 `https://desk.example.org/healthz`，再到 Gemini 绑定 `https://desk.example.org/mcp`。如果 Cloudflare Access 登录页或浏览器验证挡住 Google 的工具请求，需要为这个专用入口使用 Google 能通过的配置。保留 Gemini Desk 的 OAuth、Host 校验和本机审批。

独立入口也可用其他能保持公开 Host、请求路径和认证头的 HTTPS 反代。工作台不会替你绑定 DNS、签发证书或启动第三方代理。

[Cloudflare Tunnel 路由文档](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/routing-to-tunnel/)

## Tailscale Funnel

1. 在这台 Windows 电脑安装官方 Tailscale 客户端并登录，确认 MagicDNS 已启用、设备在线，并且 tailnet 策略允许 Funnel。
2. 在工作台「连接管理 → 连接设置」选择 **Tailscale Funnel**。域名可留空自动读取设备 `.ts.net` 名称，或填写完全相同的 MagicDNS 名称；本机端口默认 8765。
3. 保存后退出服务再打开。工作台调用官方 CLI 检查当前设备身份，然后只配置 443 端口的根路径，将 Funnel 指向 `http://127.0.0.1:<本机端口>`。若已有其他 Serve/Funnel 根路径或 443 配置，会拒绝覆盖并显示原因。
4. 在另一网络用浏览器验证 `https://<设备>.<tailnet>.ts.net/healthz`，然后让 Gemini 关联 `https://<设备>.<tailnet>.ts.net/mcp`。
5. 保持域名和本机端口不变。重启时如果 Funnel 已指向同一端口，工作台复用现有路由和原 OAuth 关联；退出服务会尝试关闭本工作台设置的 Funnel 路由，避免留下无人管理的入口。

工作台不会把 Tailscale 登录令牌或 ngrok Authtoken 写进公开 URL，也不会绕过 Tailscale 的账号授权。Tailscale 侧可能需要完成一次管理员 / 浏览器授权，本机未安装真实 Tailscale 时以连接诊断中的提示为准。
