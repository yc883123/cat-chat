# Cat Chat 复用 DSH Remote 公网服务可行性调研

日期：2026-12-05  
结论级别：协议层可行，产品接入需开发，公共服务的第三方使用权与免费额度未确认。

## 结论摘要

Cat Chat 可以实现自己的远程 Host/Client，尝试使用 DSH Remote 的 `https://dsh.r2049.cn` 做账号设备登记、主机发现、连接协调和加密中继。dsh-Go 的 `dsh_remote` 已证明第三方客户端可以按该协议实现：它默认连这个服务，支持设备登录、列举 Host、配对、P2P/TURN/Relay 和 Noise 加密。

但它不是一个可直接给任意应用使用的公网 VPN/HTTP 隧道。协议注册的是 DSH Remote 设备，业务通道还要求 Host 实现 Remote 握手、Noise、能力协商与 RPC；公共服务只转发信令和密文。Cat Chat 需要编写兼容协议的 Host 端和 Client 端，再把 Cat Chat 的会话、任务、文件 API 接到业务 RPC。

公共站点的登录发现接口在本次检查时返回 HTTP 200，列出知乎、GitHub、Google、QQ 登录方式；这证明服务端点当前在线且有登录发现功能，不能证明账号可注册、Cat Chat 被允许接入、服务免费或有可用额度。仓库提供的开源 Server 是单账号自托管版本，文档明确表示它不是完整公共站点的替代实现。免费、配额、服务稳定性和第三方产品接入许可都要向服务运营方确认。

**手机端不要求先做 APK。**可以先做手机浏览器使用的远程 Web 客户端，Cat Chat 现有页面能复用多少，要看远程连接层如何接管 API 请求与文件传输；也可以把它做成可安装 PWA。APK 是后续需要原生推送、系统分享、后台常驻等能力时的产品选择，不是接入 DSH Remote 的协议前提。DSH Remote 的 Android/iOS 客户端不能直接操作 Cat Chat，因为客户端的业务 API 面向 Harness。详见下文“手机端交付：浏览器还是 APK”。

**建议**：如果目标是尽快做远程访问，先做一个仅供 Cat Chat 使用的最小 Remote Host/Client，先复用 DSH Remote 协调与 Relay，功能稳定后再接 WebRTC P2P/TURN。公共服务许可不明时，把 Server URL 做成可配置，同时保留自建 Remote Server 方案。不要把这个方案描述为“直接借用免费服务器”。

## 手机端交付：浏览器还是 APK

远程功能需要手机端 Remote Client，但这个 Client **不一定要作为 APK**：

- **手机浏览器 / PWA（适合先做）**：提供 Cat Chat Remote 网页，手机浏览器打开；需要安装感时可加 PWA 图标。Cat Chat 的 Web UI 和 Remote Client 都可由网页承载，WebRTC 可在现代浏览器运行。仍需做移动端布局、登录/配对、可靠的后台/切网恢复和安全存储适配。PWA 在浏览器关闭或系统回收后不能保证像原生前台服务一样维持连接。
- **Android APK（可选后续）**：适合需要系统分享、原生文件选择、通知/推送、长时间后台连接或更深度 Android 集成时。要额外维护 Flutter/原生界面、打包、签名和发布；当前 Cat Chat 桌面程序不能自动变成 APK。
- **复用 dsh-Go APK（不直接可行）**：它的 Remote Client 业务适配 `DshClient` 与 Harness RPC。即便底层传输协议兼容，也必须给 Cat Chat 新写业务 Client/页面，或扩展 dsh-Go App；单纯填写 Cat Chat 地址不会出现 Cat Chat 会话。

因此 MVP 可先做“桌面 Cat Chat Host + 手机网页 Client”，确认远程会话、任务和文件链路，再决定是否值得做 APK。若要求手机熄屏后仍长时间可靠保持连接、接收主动通知，再把原生 Android 客户端列入产品范围。

## 证据与发现

### dsh-Go 如何接入 DSH Remote

[dsh_remote README](D:/dsh-Go-source-review-20261205/packages/dsh_remote/README.md) 和代码显示：

- `RemoteAccount` 默认 Server 是 `https://dsh.r2049.cn`，也支持用户配置自建 Server。
- 登录后注册 Client 设备，发现在线 Host；首次连接校验/固定 Host 身份密钥。
- 控制连接使用 `/ws/v1/connect`，由 Server 完成身份鉴权、连接协调和信令转发。
- 通信业务使用 Noise IK（X25519、ChaCha20-Poly1305）端到端加密。Relay 只转发加密数据；P2P/TURN 的业务数据走 WebRTC DataChannel。
- WebRTC 依赖由应用注入。`peerConnector` 缺省时仍可走 Relay；支持时尝试 LAN/P2P、TURN，再回落到 Relay。
- TURN 地址与短期凭据通过已认证的 `/api/v1/turn/credentials` 获取，不是客户端硬编码的免费 TURN 列表。

参见 `packages/dsh_remote/lib/src/server/server_api.dart`、`remote_account.dart`、`carrier/tunnel_carrier.dart`、`transport/webrtc_transport.dart`。该包是 Dart 实现，并非 Cat Chat 可直接调用的 Python 库。

### DSH Remote 公共服务和开源 Server 的边界

检查的公共登录发现接口：`GET https://dsh.r2049.cn/api/v1/auth/oauth/providers`，返回 HTTP 200，能力声明包括设备配对，Provider 列出 zhihu/github/google/qq。未带设备凭据请求 `/api/v1/turn/credentials` 返回 HTTP 401 `AUTH_REQUIRED`。

开源服务端源码 `apps/server/src/server.ts` 和 `apps/server/src/gateway.ts` 表明它会：

- 验证账号/设备 token、角色和设备关系，维护 presence；
- 协调 Host 与 Client、转发 WebRTC 信令；
- 按已建立的授权连接签发 TURN 配置；
- 在 Relay 模式转发有大小/速率/背压限制的密文。

它不会执行 Harness、Agent 或 Cat Chat 业务。`apps/server/README.md` 明确规定自建部署要配置账号、密码及公开 HTTPS URL；STUN/TURN URL 默认为空，默认走 Relay-only。要启用真实 TURN，需另外部署 coturn 并设置 URL 与凭据。官方开源 Server 代码因此不是作者替所有用户无条件提供的 TURN 服务。

`docs/server.md` 说明仓库中的 Server 是单账号自托管实现；完整公共站点由独立服务维护，部分能力不在这个仓库里。公开接口当前在线并不说明第三方接入或免费政策。我们没有找到可以作为“免费、无配额、允许任意第三方应用”的书面承诺。

### 能否绕开 Harness 直接用作 Cat Chat 通道

有两个层次：

1. **传输层能互通**：Server 的 Control、设备授权、信令、Noise 与 Relay 协议本身不理解具体会话业务。理论上，Cat Chat 自己实现兼容的 Host 与 Client，就可以把 Cat Chat 请求封装进自己的加密 RPC，在两端处理。
2. **现成业务协议不能直接复用**：dsh-Go `RemoteTunnelCarrier` 的固定 allowlist 面向 Harness，例如 `session/list`、`session/prompt`、`workspaceFiles/readBytes` 和 `harness.remote.*`。Host 端插件也绑定 DeepSeek Harness/Typert 的 Peer、Session 与能力协商。Cat Chat 既没有这些 Harness endpoint，也不能只改 Client URL 就得到 Cat Chat 业务功能。

dsh-Go 远程 README 中另有 Loopback Web 预览能力，但它只转发管理员明确允许的 `127.0.0.1:port` HTTP/WS 服务，不是通用 TCP 隧道；协议限制请求体 1 MiB，Host 对 HTTP 响应累计限制 64 MiB。把 Cat Chat 本地网页塞进该预览可以作为实验性页面预览，不足以替代带设备身份、会话授权、长任务、上传/下载和断线恢复的完整 Cat Chat Remote。

### 文件、图片、视频

dsh-Go 当前源码已经支持超出“仅图片”的传输，不应再按早期 README 概括：

- `app/lib/state/attachments.dart` 的聊天附件单项文件上限为 200 MiB、每条消息附件合计 400 MiB；图片可内嵌到 prompt，非图片作为文件上传。
- `app/lib/state/chat_state.dart` 在 `fileUploads/upload` 不可用时调用 `uploadWorkspaceFile()`，再把主机工作区路径附加到 prompt。
- `packages/dsh_client/lib/src/workspace_upload.dart`、`packages/dsh_remote/lib/src/carrier/tunnel_carrier.dart` 实现 `workspace.upload.open/chunk/commit/abort` 分块上传；不会生成 Harness 的附件 receipt，而是返回工作区路径。
- `packages/plugin/src/workspace-upload.ts` 按 Host 当前工作区验证权限、分块写临时文件、安全发布，并拒绝越权或被替换的工作区路径。
- `packages/protocol/src/index.ts` 的 Host 限额为：LAN/P2P 最大 1 GiB；TURN/Relay 默认 20 MiB；服务端/Host 协商 `workspace.upload.relay.100m.v1` 能力时，TURN/Relay 可提高到 100 MiB。客户端协议上限 1 GiB 不代表 Host 一定接受 1 GiB。
- 图片默认可内嵌，单图 20 MiB；模型不收图片时可以转成普通工作区文件。视频是非图片文件，能按普通文件上传至 Host 工作区；能否由模型直接理解视频，取决于 Cat Chat 的模型和视频工具能力。dsh-Go 也有视频附件之外的工作区读文件和媒体元信息能力，不能因此认为所有模型都会自动吃视频。

Cat Chat 本身已经有多媒体基础：`naiba/storage/media.py` 的单文件上传上限 80 MiB；`naiba/http.py` 提供 `/api/uploads` 与 `/api/file`，文件 Range 读取支持视频/音频 seek；代码也含视频探测和抽帧工具。但 Remote 端仍需把手机上传送入主机的安全路径，并支持 Host 文件引用、下载和视频范围读取。若经 TURN/Relay，按 Remote 协议应设计分块与 Host 限额，Cat Chat 当前 80 MiB 上传限制也要与链路额度取交集。

### 安全与授权注意事项

- 公共 Server 会参与账号认证、设备注册、设备目录/公钥分发、presence 和连接信令；Noise 加密保护业务内容，但首次信任仍依赖服务器提供的设备身份信息。`docs/end-to-end-encryption.md` 明确记录这个信任边界。
- Cat Chat 已有 HTTP Bearer 访问口令：`naiba/http.py` 的 `_authorized()` 对非本机请求要求 token。Remote Host 转发到 Cat Chat 本地接口时，必须以 Host 侧受控凭据注入认证，不能把访问口令塞进 URL、日志或发给公共 Server；用户和设备权限需要由 Cat Chat Remote 层另外判定。
- 只做端口转发会把 Cat Chat 的本地 API 暴露给被授权设备。应限制目标服务、方法/路由、文件路径、上传尺寸和并发，并保留逐设备撤销能力。
- DSH Remote upstream 协议及 dsh-Go port 的对应文件声明 MIT，复用这些具体 MIT 文件需保留版权与许可证文本。dsh-Go 仓库整体是 AGPL-3.0，不能把整个仓库的许可说成 MIT；应只复用确认带 MIT 许可的 `dsh_remote` 上游协议实现，并逐文件核许可证和第三方依赖。Cat Chat 集成还需评估它与现有发行方式的兼容性。

## Cat Chat 实现方案与工作量

| 方案 | 做法 | 评估 |
|---|---|---|
| 仅预览 | Cat Chat 在主机本地运行，DSH Remote Loopback 预览其 Web 页面 | 可做概念验证；端口白名单、Host 插件、公共账号授权和预览限制多，不能覆盖完整桌面/任务/文件交互。 |
| Remote Relay MVP（推荐） | 在 Cat Chat 增加 Remote Host 侧车/服务和手机/客户端 Remote 接入层；先实现账号设备登记、Host 在线、配对/固定身份、Noise 与 Relay；RPC 只暴露 Cat Chat 所需会话、任务和文件操作 | 不依赖 Harness 业务 API；实现量中到大。先使用 Relay 验证可用性，再加入 P2P/TURN。需运营方确认公共服务许可与限额。 |
| 完整自适配 | 在 Cat Chat 直接实现 DSH Remote Host 与 Client，并加入 WebRTC LAN/P2P/TURN/Relay 自动选路、恢复、配对和设备管理 | 用户体验最好，工作量大，需兼容协议版本和移动端网络差异；公共 TURN 的跨公网实测仍要单独做。 |
| 自建协调/Relay | 采用 DSH Remote 开源 Server，自行部署公网 HTTPS；可独立配置 coturn | 不依赖公共服务政策，需承担域名、VPS、coturn 带宽、监控和维护。开源 Server 默认 Relay-only，TURN 需要额外设施。 |

推荐技术切分：

1. Cat Chat 主机端实现一个独立 Remote Host 组件，向 DSH Server 注册设备并主动建立 WSS；只在本机调用 Cat Chat API。
2. 手机/第二设备实现 Remote Client，完成配对、密钥固定、Host 列表与 Noise 加密 RPC。
3. 定义 Cat Chat 专属 RPC，例如会话列表/历史、发消息、任务状态/取消、附件上传、产物下载。不要冒充 `harness.remote.*` 或直接依赖 Harness endpoint 名称。
4. 先只上 Relay，通过现有公共服务做授权测试和小流量验证；失败时再接自建 Server。测过 Host/Client 断线重连、权限撤销、上传中断、过期 token、Host 离线和大文件断点策略后，再启用 P2P/TURN。
5. 文件传输走有长度/校验和/分块 ACK 的协议；Relay/Turn 路径按服务端限额控制，视频预览使用 Range/分块读取，避免整段视频一次性装进内存。

## 尚待确认

- `dsh.r2049.cn` 是否允许 Cat Chat 这类第三方应用创建 Host/Client 设备并长期调用；是否必须使用特定 DeepSeek/Harness 账号或会员。
- 公共服务的免费额度、P2P/TURN/Relay 流量计费、速率/文件大小上限、SLA 与账号封禁规则。
- 公共服务的设备配对对非 Harness Host 是否开放；现有服务版本对当前公开协议的兼容窗口。
- 隐私政策当前明确覆盖的浏览器插件用途，不等于涵盖 Cat Chat 的独立产品接入；需确认服务方数据处理条款。
- 真实 WAN 下 TURN 与 Relay 路径。本次本地仓库验证记录写明 Android 模拟器做过本地 Server 的 P2P 与 Relay 实连，但没有真实 TURN、WAN/NAT 或物理设备验证。用户提供的实际手机截图证明该设备当时在 5G 下选到 P2P；它不证明 TURN/Relay、免费服务或 Cat Chat 互操作。

## 主要源码依据

- dsh-Go：`packages/dsh_remote/README.md`、`packages/dsh_remote/VERIFICATION.md`、`packages/dsh_remote/lib/src/server/server_api.dart`、`packages/dsh_remote/lib/src/carrier/tunnel_carrier.dart`、`packages/dsh_remote/lib/src/transport/webrtc_transport.dart`、`packages/dsh_client/lib/src/workspace_upload.dart`、`app/lib/state/attachments.dart`、`app/lib/state/chat_state.dart`。
- ds-harness-remote：`apps/server/README.md`、`apps/server/src/server.ts`、`apps/server/src/gateway.ts`、`apps/server/src/ice.ts`、`docs/server.md`、`docs/end-to-end-encryption.md`、`packages/plugin/src/workspace-upload.ts`、`packages/protocol/src/index.ts`、`packages/plugin/src/loopback-host.ts`。
- Cat Chat：`naiba/http.py`（API 鉴权、上传、文件 Range）、`naiba/storage/media.py`（80 MiB 媒体上传）、`naiba/tools/providers/video.py` 与 `naiba/video.py`（视频分析/抽帧）。

调研源码快照：dsh-Go `3d0b3192faf7cb9c1ac4e29ea48008d4442d49e4`；ds-harness-remote `f4d19b5543cca12fde36f00e9264bdbb0d044327`。
