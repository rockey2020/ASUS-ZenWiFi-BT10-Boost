# 远程回家与分享

[返回首页](../../README.md) · [客户端与分流](README.md) · [DNS 与 VPN](../network.md)

> [!CAUTION]
> **链接、二维码、PNG 和导出的配置都含访问凭据。** 回家入口通过认证后，可访问路由器能到达的家庭网络、NAS、路由器 LAN 管理地址及公网。服务端不另设设备、网段或带宽限制。不要将分享内容上传到在线转换网站。若泄露，请立即停用入口或重置凭据。

## 创建回家入口

在主路由打开 **VPN → Sing Box → 服务端 → 创建服务端**。无需创建客户端节点，可保存 8 个入口。新入口默认停用，监听范围默认为主局域网。每个入口共用一套凭据，若需单独撤销授权，请为不同设备分别创建入口。

| 协议 | 入站端口 | 需要填写的参数 |
|---|---|---|
| VLESS + Reality | TCP | 可通过 443 端口访问、支持 TLS 1.3 的可信公网握手域名，需与分享地址不同。自动生成 UUID、密钥对和短 ID |
| VLESS + WS + TLS | TCP | 以 `/` 开头的 WebSocket 路径。自动生成 UUID 和独立自签证书 |
| Hysteria 2 | UDP | 自动生成随机口令和独立自签证书 |

1. **先在内网测试。** 填写名称，选择协议和 1024–65535 的可用端口，避开管理、代理和其他服务端口。主局域网地址由 BT10 自动识别。启用后用另一台设备导入分享配置测试。
2. **需要外网访问时**，选择 **公网 · 主 WAN IPv4**，填写公网 IPv4 或对应的 DDNS 域名。启用并确认后才开放公网。仅监听主 WAN，掉线后等待恢复。切换范围会更换凭据，请重新分享并用蜂窝网络验证。
3. **上级路由执行 NAT 时**，按协议将相同的 TCP 或 UDP 端口转发到 BT10。运营商级 NAT 下可能无法直接入站。程序不会申请公网地址或自动开启 UPnP。

回连转发 TCP/UDP，不分配家庭 DHCP 地址或转发广播。管理页和 NAS 的登录验证仍然有效。回连流量遵循路由器自身的路由和 VPN 策略，不经过客户端地区分流。目标域名和隧道内的 TCP/UDP 53 查询交给 AdGuard Home，853 端口和回环服务不转发。客户端自带的加密 DNS 可能绕过这些规则。

## 链接与二维码

客户端只导入 VLESS 和 Hysteria 2。原有其他协议仍可导出。常用参数写入标准链接，额外请求头、多路复用或 QUIC 高级选项等通过 `bt10` 扩展保留。含扩展的链接应使用 BT10 导入，第三方客户端可能忽略这些字段。二维码和链接都含完整凭据，请勿公开。

点 **分享 → 显示链接和二维码**，选择接收端支持的格式。复制的链接、屏幕上的二维码和下载的 PNG 同步变化。窗口 60 秒后自动关闭，已复制或下载的内容仍然有效。分享不含服务端私钥或路由器管理密码。

| BT10 上创建的服务端 | 通用链接和二维码包含的客户端参数 |
|---|---|
| VLESS + Reality | 地址、端口、名称、UUID、TCP、加密方式、流控、SNI、浏览器指纹、Reality 公钥及短 ID |
| VLESS + WS + TLS | 地址、端口、名称、UUID、加密方式、TLS、SNI、Host、WS 路径、ALPN、证书指纹（`pcs` 和 `pinSHA256`）与公钥固定值（`bt10spki`） |
| Hysteria 2 | 地址、端口、名称、口令、TLS、SNI、ALPN、`insecure=0`、证书指纹（`pinSHA256` 和 `pcs`）及公钥固定值（`bt10spki`） |

- 页面会回读链接并在本机解码二维码。节点已变更、凭据缺失或双跳不完整时拒绝分享。若超过单张二维码容量（上限 2,953 字节），请复制原始链接。
- **识别图片** 支持不超过 8 MiB 的 PNG、JPEG、WebP，最长边 8192 像素、总像素不超过 1600 万。浏览器在本机生成和识别二维码，见[组件来源](../../asuswrt/release/src/router/singbox/qr/SOURCES.md)。
- 双跳默认用 `bt10://chain` 携带两套凭据，在另一台 BT10 的 **导入出口节点** 还原。也可选 **仅出口** 或 **仅中转**。**批量导入** 的两行链接会生成两个独立节点，需要手动设置中转。BT10 单节点输入框拒绝多行。

### 小火箭导入

在 **节点管理 → 导入** 粘贴小火箭（Shadowrocket）导出的 VLESS 链接，或选择二维码图片。支持将 UUID、域名或 IP、端口一起编码为 Base64 的链接。节点名称从 `remarks` 读取。导入后核对这些选项，再测试连接。

| 链接参数 | 导入结果 |
| --- | --- |
| `obfs=httpupgrade`、`path`、`tls=1` | 保留 HTTPUpgrade 路径并开启 TLS。同时出现 `h2=1` 且没有显式 ALPN 时，以 HTTP/1.1 完成升级握手。 |
| `fingerprint=Chrome140` | 选用内核内置的 Chrome 指纹，具体版本可能不同。 |
| `tfo=1`、`udp=1` | 启用 TCP Fast Open，允许 TCP 和 UDP。 |
| `mux=1` | 启用 h2mux。若服务端不支持，请关闭多路复用再测试。 |

## 第三方客户端

| 接收端 | 推荐操作 | 验证范围 |
|---|---|---|
| BT10、支持通用 URI 的客户端 | 首选 **通用链接 · 完整参数**。BT10 回导时能保留指纹及公钥校验值。 | BT10 页面、配置接口和 sing-box 联通测试 |
| Mihomo v1.19.35 | 使用通用链接或 **v2rayN / Mihomo** 格式。使用文件代理提供器时，每个节点一行。 | 用内核读取原始 URI，Reality、WS + TLS 和 Hysteria 2 两种格式共六组连接均通过，错误 UUID 或证书指纹被拒绝 |
| Hysteria 2 官方客户端 v2.14.1 | 对自签入口同时下载 **Hysteria 2 配置** 和 **公开证书**。保留证书文件名，放在同一目录，在该目录运行 `hysteria client -c bt10-hysteria2.json`。本机 SOCKS5 监听 127.0.0.1:1080。 | 已验证下载文件和 `hy2://` 短前缀配合证书连接。单独的 URI 无法让官方客户端信任自签证书 |
| v2rayN、v2rayNG | VLESS 或 Hysteria 2 可选对应的 v2rayN 格式。历史 SOCKS5 节点可选 `socks://`，凭据使用 Base64URL。 | 根据[桌面版](https://github.com/2dust/v2rayN/blob/c7d410653685b9a656335ac69690d40bf219d141/v2rayN/ServiceLib/Handler/Fmt/Hysteria2Fmt.cs#L165-L185)和[安卓版](https://github.com/2dust/v2rayNG/blob/master/V2rayNG/app/src/main/java/com/v2ray/ang/fmt/SocksFmt.kt)解析代码适配，未做客户端实机测试 |
| NekoBox for Android | BT10 创建的 VLESS + WS + TLS 可选 **内嵌公开证书**，通过 `cert` 携带 PEM。 | 核对了[解析代码](https://github.com/MatsuriDayo/NekoBoxForAndroid/blob/main/app/src/main/java/io/nekohasekai/sagernet/fmt/v2ray/V2RayFmt.kt#L163-L185)，未做客户端实机测试 |
| Hiddify | 在支持的双跳节点中选择 **Hiddify · 双跳文本**，整行粘贴 `出口链接 -> 中转链接`。导入后核对两跳均已识别，实际顺序为 BT10 → 中转 → 出口。 | 核对了[解析顺序](https://github.com/hiddify/ray2sing/blob/40ebfb01df1186cca3ed270aeabdea28137e7654/ray2sing/convert.go#L198-L250)并测试 BT10 回导，未做 Hiddify 实机测试。含固定公钥等无法确认可保留的选项时不提供此格式 |

### 自签证书

- `bt10spki` 表示公钥的 SHA-256，`pcs` 和 `pinSHA256` 表示整张证书的 SHA-256。BT10 导入完整链接会保留两者。纯 sing-box 出站 JSON 只含 `certificate_public_key_sha256`，无法推算证书指纹。旧节点缺少指纹时请重新分享、导入。
- 若链接只有证书指纹，BT10 可在本地读取匹配的公开证书（单个 PEM，最多 2 KiB）计算公钥校验值。不会保存 PEM 或联网获取证书，不接受私钥或不匹配的证书。
- 请核对第三方客户端实际保留的校验字段，保持验证开启。不要把自签证书安装为系统根证书。

## 修改与停用

更换协议、监听范围或公网分享地址会生成新凭据。LAN 改址后自动重新绑定，保留原 UUID、密码和密钥。WS 和 Hysteria 2 的证书指纹会随之改变，公钥固定值不变。请重新分享并导入，公网入口继续使用原地址。

启停或修改运行中的入口会重启服务端并中断其他回连，不影响客户端节点和分流设置。点 **全部停用** 可关闭所有入口。

持久配置 `/jffs/bt10-singbox/servers.json` 和运行配置 `/var/run/bt10-singbox/server/config.json` 含明文密钥，文件权限 0600，目录权限 0700。列表不返回凭据。自动证书有效期为 2025-01-01 至 2045-01-01 UTC，兼容尚未校时的设备，使用独立密钥，不复用管理证书。
