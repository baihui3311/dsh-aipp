# M10 Agent IIS + ARR 反向代理配置指引

形态：IIS 站点托管前端静态文件（web/dist），URL Rewrite 把 `/api/*` 反代到本机后端
`http://localhost:8100`（NSSM 服务 m10agent-api）。对话接口是 **SSE 长流式响应**，
ARR 必须按本文口径关闭响应缓冲并放大超时，否则对话会「卡住不出字」或被中途切断。

---

## 1. 前置组件安装

| 组件 | 获取方式 |
|---|---|
| IIS（万维网服务） | 服务器管理器 → 添加角色 → Web 服务器(IIS)；Win10/11：控制面板 → 启用或关闭 Windows 功能 → Internet Information Services |
| URL Rewrite Module 2.1 | https://www.iis.net/downloads/microsoft/url-rewrite （rewrite_amd64.msi） |
| Application Request Routing 3.0 (ARR) | https://www.iis.net/downloads/microsoft/application-request-routing （arr_x64.msi） |

安装包 `setup/` 目录（如随介质提供）内已附 `rewrite_amd64.msi` 与 `arr_x64.msi`，可离线安装。
安装顺序：先 URL Rewrite，再 ARR；装完执行 `iisreset`。

## 2. 建站点

1. IIS 管理器 → 站点 → 添加网站：
   - 站点名称：`M10Agent`
   - 物理路径：`<安装目录>\web\dist`（如 `D:\M10Agent\web\dist`）
   - 绑定：80 端口（或按客户规划；域名按需）
2. 应用程序池：`.NET CLR 版本` 选 **无托管代码**（纯静态 + 反代，不需要 ASP.NET）。
3. 把本目录的 `web.config` 拷贝到站点根（与 `index.html` 同级）。

## 3. 服务器级 ARR 代理配置（必做，SSE 关键）

以**管理员**执行（一次性，全服务器生效）：

```bat
%windir%\system32\inetsrv\appcmd.exe set config -section:system.webServer/proxy ^
  /enabled:"True" /preserveHostHeader:"True" /reverseRewriteHostInResponseHeaders:"False" ^
  /responseBufferLimit:"0" /bufferChunkedResponses:"False" /timeout:"00:05:00" /commit:apphost
```

逐条含义：

| 参数 | 值 | 原因 |
|---|---|---|
| enabled | True | 启用 ARR 代理（Rewrite 到绝对 URL 才成为反向代理） |
| preserveHostHeader | True | 保留客户端原始 Host 头转发后端 |
| reverseRewriteHostInResponseHeaders | False | 后端不产出自引用重定向，关闭改写避免意外 |
| responseBufferLimit | 0 | **禁响应缓冲**：SSE 帧即时下泄；默认值会攒 256KB 才 flush，对话首字延迟数十秒 |
| bufferChunkedResponses | False | **禁 chunked 响应缓冲**：SSE 是 chunked 传输，ARR 默认对其整段缓冲（实测 ttfb=total，流式变一次性出现） |
| timeout | 300s | 代理空闲超时 ≥ 300s：长流式对话不被切断（客户端 heartbeat 15s，双保险） |

确认 ARR 磁盘缓存未开启（默认关闭即符合要求）：
IIS 管理器 → 服务器节点 → Application Request Routing Cache → 确认未启用「Enable disk cache」。

## 4. 验证

1. 静态：`http://<服务器>/` 打开登录页，刷新任意前端路由不 404（SPA 兜底规则生效）。
2. 反代：`http://<服务器>/health` 返回 JSON 且 200（流量经 ARR 到 8100）。
3. SSE：登录后发起对话，回答**逐字流出**而非整段一次性出现；
   若整段出现 = responseBufferLimit 未生效，复查第 3 节并 `iisreset`。

## 5. 端口变更

后端端口非 8100 时，改站点根 web.config 第一条规则里的
`http://localhost:8100/api/{R:1}` 为实际端口即可（改完自动生效，无需 iisreset）。

## 6. 常见故障

| 现象 | 处置 |
|---|---|
| 访问站点 500.19 | 站点 web.config 含服务器级锁定节（如 `<proxy>`）→ 用本目录原版 web.config |
| /api 返回 502.3 | 后端服务未启动：`nssm status m10agent-api`；或端口与 web.config 不一致 |
| 对话整段延迟出现 | responseBufferLimit / bufferChunkedResponses 未关 → 重跑第 3 节 appcmd 并 iisreset |
| 对话中途断流 | 代理 timeout 太小 / 中间设备（防火墙、云 LB）空闲超时 < 300s → 逐段排查 |
| 静态资源 404 | 物理路径未指向 web\dist，或 MIME 缺失（IIS 默认含 .js/.css/.svg/.woff2） |

## 7. HTTPS（2.1.61 起：部署只留 HTTPS）

实例 192.168.10.3 已按此口径执行（2026-10-20）：

1. 自签名证书（管理员 PowerShell）：

   ```powershell
   $c = New-SelfSignedCertificate -DnsName '<机器名>','<内网IP>','localhost' `
     -CertStoreLocation 'Cert:\LocalMachine\My' -NotAfter (Get-Date).AddYears(5) `
     -FriendlyName 'M10Agent Self-Signed HTTPS' -KeyExportPolicy Exportable `
     -KeySpec KeyExchange -KeyLength 2048 -HashAlgorithm SHA256
   Export-Certificate -Cert $c -FilePath '<安装目录>\docs\m10agent-https-root.cer' -Type CERT
   ```

2. 绑定与防火墙（WebAdministration 模块）：

   ```powershell
   New-WebBinding -Name M10Agent -Protocol https -Port 443 -SslFlags 0
   (Get-WebBinding -Name M10Agent | ? { $_.protocol -eq 'https' }).AddSslCertificate($c.Thumbprint, 'My')
   Get-WebBinding -Name M10Agent | ? { $_.protocol -eq 'http' } | Remove-WebBinding   # 只留 HTTPS
   New-NetFirewallRule -DisplayName 'M10Agent HTTPS' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 443
   ```

3. ARR 反代零改动：web.config 代理规则条件 `{CACHE_URL} ^https?` 原生覆盖 https；WebSocket 转发在 443 下同样生效（桥接 wss）。

4. 客户端信任口径：
   - 浏览器：首访点一次「继续前往」，或双击安装 `m10agent-https-root.cer` 到「受信任的根证书颁发机构」后无警告。
   - 桌面客户端 2.1.61+：内置自签名容忍（仅对已配置服务器主机名生效），地址直接填 `https://<内网IP>` 即可。
   - 后端 8100 直连口保持 http（仅本机 IIS ARR 使用，不对内网开放）。
