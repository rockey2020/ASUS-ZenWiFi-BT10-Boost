# ASUS ZenWiFi BT10 Boost

本项目基于 [华硕 ZenWiFi BT10 官方 GPL 源码](asuswrt/)，在 BT10 作为主路由时使用 **AdGuard Home 处理 DNS 和广告过滤**。华硕原有的 dnsmasq 继续分配 IP 地址。AP 模式和 AiMesh 子节点不启动这套 DNS 服务。

主路由可在 **VPN → sing-box** 中配置透明代理和手动 HTTP/SOCKS5 代理，也可同时开启。服务默认关闭。首次启用后默认使用全局代理，可在流量策略中关闭个别设备的代理，按域名、IP 网段或地区选择出口。也可独立创建 VLESS + Reality、VLESS + WS + TLS 或 Hysteria 2 服务端，从外网连接回家。公网入口默认关闭。

**仅供 BT10 测试。** 在独立构建副本中完成过 NAND SquashFS 镜像打包。未在真机上验证原厂升级校验、分区容量、启动、硬件加速或恢复能力。自编包可能被原厂管理界面拒绝。安装前请备份配置、确认实际可用空间并准备原厂恢复方案，若设备拒绝校验请停止安装。

## R19 的华硕固件升级限制

在运行 R19 的 BT10 上，**系统管理 → 固件升级** 保留版本信息和本地手动上传。下列三项在管理页和后台均已禁用。升级时保留旧设置、完成初始设置或重新同意华硕隐私政策，也不会恢复这些功能。

| 原厂功能 | R19 行为 |
|---|---|
| 自动固件升级 | 停止定时检查、在线下载、计划安装和原厂强制在线固件更新 |
| 安全升级 | 阻止华硕 AHS、ASD 的在线更新下载，保留本地服务 |
| 检查更新 | 关闭在线检查、测试版和在线回退入口，阻止相应 App 与 AiMesh 更新命令 |

本地上传仍须通过原有认证和镜像校验。原厂紧急恢复、独立的 AiProtection DPI 特征库、VPN、网络地图、AdGuard Home 及 sing-box 主程序和分流规则的更新机制保留。此策略仅在运行对应固件的设备上生效，未安装 R19 的节点可能仍会自行检查更新。

**安全影响**　新固件和安全修复不会再通过上述渠道自动下发。请定期查看华硕安全公告，对照设备型号、版本和修复说明决定是否手动安装兼容的镜像。安装其他固件后，升级策略由该固件决定。

在仓库根目录运行 `python3 -B tools/test-bt10-update-policy.py` 可离线检查旧设置、强制标志、更新命令和各下载类别。需要 Linux、Python 3 和 C 编译器，无需路由器。

## BT10 的 TCP 和队列默认值

从 R14 起，BT10 的[机型构建配置](asuswrt/release/src-rt/Makefile)将 **BBR** 和 **FQ** 编入内核。内核启动时将 TCP 默认拥塞控制设为 `bbr`，默认排队规则设为 `fq`。CUBIC 和 FQ-CoDel 仍然可用。其他机型沿用各自的配置。

BBR 作用于由路由器本机控制发送的 TCP 连接，例如 sing-box 建立的 TCP 出站连接。普通 NAT 转发的 TCP 拥塞控制由两端设备决定，UDP 和 QUIC 也不会因此改用内核 TCP BBR。华硕 QoS 可以为接口单独配置队列，多队列接口、虚拟接口和硬件加速路径也可能使用其他队列。

本版保留华硕 39437 的 **Linux 4.19.294**。Broadcom 的预编译 Wi-Fi 模块依赖厂商数据结构和内核符号，Tuxera 文件系统模块绑定该版本。上游 4.19 系列已停止维护。升级需要兼容新版内核的板级支持和驱动，并在 BT10 上验证启动、无线、交换及硬件转发。

可在构建主机执行以下命令检查生成的配置。

```sh
sh tools/check-bt10-bbr.sh "$HOME/bt10-build/asuswrt/release/src-rt-5.04behnd.4916/kernel/linux-4.19/.config"
```

在已运行 R14 至 R19 的 BT10 上，无参数运行[只读检查脚本](tools/check-bt10-bbr.sh)可核对内核配置、运行时默认值和接口队列。也可用下列命令查看，前两项预期依次为 `bbr` 和 `fq`。

```sh
cat /proc/sys/net/ipv4/tcp_congestion_control
cat /proc/sys/net/core/default_qdisc
tc qdisc show
```

## 主路由的默认地址

原厂 39437 默认使用 `192.168.50.1`。BT10 Boost 从 R12 起首次初始化或恢复出厂设置时默认使用 **`192.168.123.1`**，子网掩码为 `255.255.255.0`。华硕 DHCP 默认分配 `192.168.123.2` 至 `192.168.123.254`。保留设置升级时继续使用已保存的地址。若与上级网络冲突，华硕的冲突检测可能另选网段。

只想更改现有设备的地址时，无需刷机或恢复出厂设置。先确认新网段与上级路由、VPN 和其他本地网络没有冲突。在 **内部网络 (LAN) → 内网地址设置** 中修改 IP 地址并应用，确认同步调整 DHCP 地址池。重新连接网络后，用新地址进入管理页。请同步检查固定 IP、DHCP 手动分配、端口转发和 VPN Fusion 规则。sing-box 自动跟随主路由地址，手动代理客户端需更新连接地址。

## 版本与来源

| 组件 | 集成版本 | 来源 |
| --- | --- | --- |
| ASUSWRT | 3.0.0.6.102_39437 | [华硕支持页](https://www.asus.com/supportonly/zenwifi%20bt10/helpdesk_download/) · [GPL 压缩包](https://dlcdnets.asus.com/pub/ASUS/wireless/ZenWiFi%20BT10/GPL_BT10_300610239437.zip) |
| AdGuard Home | v1.0.3，2026-12-22 核对的最新稳定版 | [官方发行版](https://github.com/AdguardTeam/AdGuardHome/releases/tag/v1.0.3) · [本仓库内的程序、对应源码和配置](asuswrt/release/src/router/adguardhome/) |
| sing-box | 首次通过 jsDelivr 安装 v1.14.10，可单独升级稳定版 | [官方发行版](https://github.com/SagerNet/sing-box/releases/tag/v1.14.10) · [二进制、源码与校验说明](asuswrt/release/src/router/singbox/SOURCES.md) |
| 地区分流 | DB-IP Country Lite，内置 2026-12，按月更新，250 个国家和地区 | [IP Geolocation by DB-IP](https://db-ip.com/) · [离线规则、CC BY 4.0 授权及复现方法](asuswrt/release/src/router/singbox/geo/SOURCES.md) |
| 分流补强 | DustinWin 代理域名、中国大陆域名及 IP，Loyalsoldier 中国大陆 IP | [快照来源、许可证与复现方法](asuswrt/release/src/router/singbox/feeds/SOURCES.md) |
| DNS 过滤规则 | 五份 2026-12-22 核对的快照 | [来源记录](asuswrt/release/src/router/adguardhome/SOURCES.txt) · [校验值](asuswrt/release/src/router/adguardhome/SHA256SUMS) |

原始华硕 ZIP 的 SHA-256 为 `549c01e23d3f7dc9e290bc9ab229e67214c5cd2f1bfdbc1f8c44a911b24b24c9`。可用 `git log --oneline` 找到独立的原始导入提交 `98ae5f2d8` 和 AdGuard Home 集成提交 `952cf82c2`。

## DNS 与地址分配

| 功能 | BT10 主路由上的行为 |
| --- | --- |
| DHCP 与 IPv6 地址通告 | 沿用华硕的地址池、网关、租期、静态绑定和通告机制。IPv4 下发本子网路由器的地址。IPv6 的 RA RDNSS 和 DHCPv6 选项 23 均使用各接口的链路本地地址，适用于全局前缀、ULA 和两者共存的网络。AdGuard Home 的 DHCP 关闭。 |
| 路由器自身的解析 | 系统解析器指向 `127.0.0.1`。本机程序显式指定其他 DNS 时，IPv4 和 IPv6 的 TCP/UDP 53 请求重定向到回环地址。AdGuard Home 沿用 root 用户运行，使用专属主组 `45353` 访问上游。请勿将这个组分配给其他程序。 |
| 主网与访客网 | 主网和启用的 SDN 共用 AdGuard Home。dnsmasq 设置 `port=0`，停止提供 DNS。华硕管理界面的相关 DNS 设置已隐藏或禁用。 |
| VPN 服务端 | 处理 WireGuard、OpenVPN、PPTP 和 IPsec 服务端的 DNS。Instant Guard 可单独启用。保留原有 VPN 地址分配机制。WireGuard 分流配置会补充到 DNS 地址的必要主机路由。升级后请重新导出并导入客户端配置，已连接的客户端需重新连接。 |
| 手动指定 DNS | 主网、访客网以及受管 VPN 入口的 TCP/UDP 53 查询转交本机。防火墙限制直接转发至外部 53 和 853 端口，阻断标准端口的 DoT/DoQ。普通 WAN 入口不能访问 DNS 服务。 |
| 故障处理 | 服务退出或监听地址变化时，看门狗请求重启。服务不可用时解析中断，防火墙阻止普通程序直连外部 53 和 853 端口。DHCP 仍由 dnsmasq 负责。 |

**双 WAN 回切**使用绑定候选接口的 IPv4 ICMP 探测。启用 Ping 时优先使用配置的探测目标，目标为空或只启用 DNS 检测时使用 `1.1.1.1`。这项检测只发送 ICMP，代理客户端关闭时 AdGuard Home 也独立使用该地址引导 DoH。探测期间用独立策略路由表 `10530`，共享 DNS 缓存命中不会触发回切。如果运营商或目标屏蔽 ICMP，自动回切可能推迟。可将 Ping 目标设为该线路能稳定访问的 IPv4 地址。

### sing-box 客户端与 DNS 联动

| 客户端状态 | AdGuard Home 的上游路径 |
| --- | --- |
| 未启用或主动停用 | 恢复下表三家直连 DoH 和六个 Bootstrap 地址。仅启动回家服务端不改变上游。 |
| 启用手动、透明或两种代理 | 所有送到本机 AdGuard Home 的查询先按原规则过滤。需要上游时走当前节点，有中转时先经过中转。即便网站流量设为直连或固定其他节点，DNS 仍走当前节点。 |
| 节点、转发器或本机规则故障 | 需要上游的查询失败或超时，不自动改用直连。命中缓存或本地规则的请求可能仍有应答。客户端进程未就绪时暂停 AdGuard Home。 |

**升级和首次启用。** 仅当旧版已启用的域名节点或中转缺少已保存的 IP 时，才需要先停用代理，等直连 DNS 恢复后再启用。首次建链前，路由器通过本机 AdGuard Home 获取节点和中转的 IP，此时采用原来的 DNS 路径。若刚从停用状态启用，这一步使用直连 DoH。要避免首次建链查询，请为两跳都填写 IP，并按节点要求保留 TLS 服务器名称和 WS Host。首跳不能用路由器管控的 53、853 端口。

**防止循环。** 路由器将当前节点及中转地址保存在私有配置中，启动和故障恢复直接使用已保存地址。切换节点时通过原有 DNS 路径获取新地址。点“重启代理”可尝试刷新，解析失败时保留原有有效地址。若地址全部失效，改填可用 IP 或主动停用后重新启用。旧版已启用的域名节点缺少地址记录时会暂停解析，直到完成上面的迁移。

**上游保护。** 代理模式使用带静态回环地址的 DoH Stamp，保留三家提供商的域名、证书校验和标准 HTTPS 端口。仅 AdGuard Home 专属组发往 `127.0.0.11–13:443` 的连接转至本机 `127.0.0.1:17891–17893`。sing-box 优先把它们送给当前出口，由远端连接 DoH 服务商。无需向公网发 Bootstrap 查询，也无需本机递归解析 DoH 域名。切换过程中 AdGuard Home 会重启，DNS 可能短暂停顿，华硕 DHCP 继续分配地址。

**故障与范围。** 运行中配置丢失或损坏时暂停解析。此时主动停用可临时恢复直连，原文件保留，请在重启前检查 JFFS。此保护针对 AdGuard Home 的上游。客户端自带的 DoH、独立 VPN 或其他加密隧道可能绕过本机 DNS，普通网站连接仍按原有策略转发。

### AdGuard Home 默认配置

[配置模板](asuswrt/release/src/router/adguardhome/AdGuardHome.yaml) 使用 DNS over HTTPS（DoH），关闭每客户端查询速率限制，启用 DNSSEC 请求。DNSSEC 验证依赖上游。没有配置明文后备解析器。仅在 sing-box 客户端停用时，Bootstrap DNS 使用普通 DNS 解析 DoH 服务器的主机名。

| 提供商 | DoH 上游 | Bootstrap IPv4 | Bootstrap IPv6 |
| --- | --- | --- | --- |
| Cloudflare | `https://dns.cloudflare.com/dns-query` | `1.1.1.1` | `2606:4700:4700::1111` |
| Google | `https://dns.google/dns-query` | `8.8.8.8` | `2001:4860:4860::8888` |
| OpenDNS | `https://doh.opendns.com/dns-query` | `208.67.222.222` | `2620:119:35::35` |

**首次校时**时，固件时钟可能早于 DoH 证书生效时间。BT10 主路由优先使用华硕 NTP 设置中的有效 IPv4 地址。若只配置了主机名或留空，首次同步使用 Cloudflare NTP 的 `162.159.200.1` 和 `162.159.200.123`。校时后恢复华硕常规流程。原有的禁用校时开关仍然生效。若 UDP 123 不可达，建议指定网络内可达的 NTP 服务器。固件保留 TLS 证书校验。

**查询日志与统计**均已启用，界面对应的周期均为 7 天。日志会记录客户端与查询域名。AdGuard Home 按 7 天轮转日志文件，上一轮的文件可能继续保留到下次轮转。统计窗口为 168 小时。两者位于内存盘 `/var/run/adguardhome`，服务正常重启可以保留，路由器重启后清空。高查询量会占用更多内存。

**广告过滤**默认启用 anti-AD、HaGeZi PRO、AdGuard DNS Filter、OISD Small 和 StevenBlack 基础版。固件包含五份初始规则，AdGuard Home 每 24 小时检查更新。服务重启时只补齐缺失的文件。整机重启后从固件内置规则重新开始。

- 管理接口仅监听 `127.0.0.1:17300`，没有可用的默认登录密码，不向局域网开放独立面板。家长控制与安全搜索仍关闭。
- 已有设备需续租或重连才能取得新 DNS。dnsmasq 停止解析后，动态 DHCP 租约中的主机名不会自动成为 DNS 记录。手动绑定的 IP 仍然有效。
- HTTPS 上的 DoH、客户端自行建立的外部加密隧道、分流时未经过 BT10 的请求、同一二层网络中直接访问其他设备的流量不在端口重定向范围内。启用严格私人 DNS 的客户端可能因 853 被阻断而无法解析。

## sing-box 代理

在主路由上打开 **VPN → sing-box**。**节点管理** 用于切换、测试和分享节点，**流量策略** 决定哪些设备和目的地址走代理，**接入设置** 决定设备如何使用代理，**服务端** 用于从外网连接回家。

### 主程序安装与独立升级（R17 起）

- **首次安装**。主路由联网并完成校时后，即使代理开关关闭，也会自动从 [jsDelivr](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-core/sing-box-1.14.10-linux-armv7.xz) 下载 sing-box 1.14.10。安装后沿用原来的代理与服务端开关。主程序安装、检查版本和升级均只请求 `cdn.jsdelivr.net`，禁止跳转。路由器无需直连 GitHub 即可完成这三项操作。
- **单独升级**。打开页面顶部的 **主程序 → 检查更新**。发现较新的正式版后点 **升级** 并确认。下载器会再次核对[发布清单](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-core/latest.json)，检查压缩包与原版程序的 SHA-256、架构、版本、功能和现有运行配置。试运行时重启正在使用的客户端和服务端，连接可能短暂中断。健康检查失败会尝试回退。保留节点、分流和服务端设置。
- **离线重启**。系统在 `/jffs/bt10-singbox/` 保存一份经校验的 XZ 和版本记录。重启时从缓存解压到内存。R16 留下的完整 1.14.10 缓存可离线继续使用。若提示仅内存运行，请释放空间后点 **重试缓存**。未能缓存或更换缓存时断电，重启可能恢复旧版本或需要重新下载。
- **网络故障**。首次下载失败会定期重试，也可点 **重新下载**。已有启用的代理配置但主程序缺失时，路由器保持 DNS 保护，通过预设 IPv4 地址访问 jsDelivr，继续验证 TLS 证书、域名及摘要。预设地址变化、校时失败或 CDN 不可达仍可能导致下载失败。主动停用代理会恢复直连 DoH。
- **版本同步**。[发布任务](.github/workflows/bt10-core.yml)每天检查上游稳定版，通过 GitHub Actions 校验、无损压缩并同步至 [bt10-core 分支](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/tree/bt10-core)。发布任务和 CDN 缓存会带来延迟。路由器不会自动安装新版本。首版摘要固定在固件内，后续升级依赖发布分支和 CDN 的可信性。详见[发布说明](asuswrt/release/src/router/singbox/SOURCES.md)。

从 R18 起，DB-IP、DustinWin 和 Loyalsoldier 的自动与手动更新也只访问 jsDelivr。固件内仍有 250 份地区规则和 4 份补强规则，安装好 sing-box 后即可离线使用。AdGuard Home 与五份广告过滤列表继续内置，更新渠道保持原样。

<details>
<summary>查看节点列表、分流和接入设置</summary>

以下界面使用示例地址和模拟运行状态。新安装时代理默认关闭，列表为空。

<img src="docs/sing-box/desktop.png" alt="桌面端显示当前节点、接入方式、分流策略和 AdGuard Home 上游路径" width="65%"> <img src="docs/sing-box/mobile.png" alt="手机端将切换、测试、编辑、分享和删除放在节点信息下方" width="32%">

[统一分流策略](docs/sing-box/routing.png) · [设备开关和自定义规则](docs/sing-box/policies.png) · [自动识别局域网地址](docs/sing-box/access.png)

</details>

### 用 sing-box 从外网连接回家

在主路由的 **VPN → sing-box → 服务端** 点 **创建服务端**。可保存 8 个入口，无需先建出口节点。新入口默认停用，监听范围默认为主局域网。建议先在家用另一台设备测试。

**每个入口共用一套凭据。** 通过认证的设备可访问路由器能够到达的家庭网络、NAS、路由器的 LAN 管理地址和公网。服务端不按设备、网段或带宽限制这些访问，管理页和 NAS 自身的登录验证仍然有效。回连通过代理转发 TCP/UDP，不分配家庭 DHCP 地址，也不转发局域网广播。若需分别撤销授权，请为不同设备创建独立入口。

| 协议 | 入站端口 | 需要填写的参数 |
|---|---|---|
| VLESS + Reality | TCP | 可通过 443 端口访问、支持 TLS 1.3 的可信公网握手域名，需与分享地址不同。自动生成 UUID、密钥对和短 ID |
| VLESS + WS + TLS | TCP | 以 `/` 开头的 WebSocket 路径。自动生成 UUID 和独立自签证书 |
| Hysteria 2 | UDP | 自动生成随机口令和独立自签证书 |

1. 填写名称、端口并选择协议。端口范围为 1024–65535，请避开管理端口、代理入口及其他服务。选择 **主局域网** 时，BT10 自动识别并跟随局域网 IPv4 地址，无需填写。外网连接选择 **公网 · 主 WAN IPv4**，分享地址填公网 IPv4 或指向该地址的 DDNS 域名。勾选 **保存后启用此入口** 并确认才开放公网。公网入口只绑定主 WAN，掉线后等待恢复。切换到公网后请用手机蜂窝网络验证。
2. 若上级路由器执行 NAT，需将对应的 TCP 或 UDP 端口按相同端口号转发到 BT10。运营商级 NAT 下可能无法直接入站。程序不申请公网地址，也不自动开启 UPnP。
3. 在列表中点 **分享**，确认权限后导入链接、二维码或单个 sing-box 出站 JSON。自签证书的公钥校验值随 JSON 导出。第三方客户端对链接中的校验参数支持不一，优先使用支持 `certificate_public_key_sha256` 的客户端及 JSON。请核对指纹并保持证书验证开启。
4. **分享内容等同于访问凭据。** 泄露时立即停用入口或重置凭据，并重新分发。更换协议、切换内网与公网监听范围或更改公网分享地址都会生成新凭据。启停或修改运行中的入口会重启服务端并中断其他回连。客户端节点和分流设置独立保存，不受影响。点 **全部停用** 可关闭所有服务端入口。

**内网改址。** 设备会自动重新绑定监听地址。LAN 地址变动时保留原 UUID、密码与密钥。WS 和 Hysteria 2 会更新证书，证书指纹随之改变，公钥固定值保持不变。已打开的旧分享窗口会关闭，请重新分享并在设备上导入新配置。公网入口继续使用已保存的公网地址。

回连流量由路由器直接发出，遵循路由器自身的路由和 VPN 策略，不经过 sing-box 客户端的地区分流。目标域名和隧道内 TCP/UDP 53 查询交给本机 AdGuard Home，853 端口与回环服务不转发。客户端本地 DNS、应用自带的 DoH 或其他加密隧道无法由这些规则强制接管。

持久配置 `/jffs/bt10-singbox/servers.json` 和临时运行配置 `/var/run/bt10-singbox/server/config.json` 含明文密钥，文件权限 0600，目录权限 0700。普通列表不返回凭据。自动生成的证书有效期为 2025-01-01 至 2045-01-01 UTC，用于兼容开机尚未校时的设备，使用独立密钥，不复用华硕管理证书。

### 配置客户端

1. 通过可信的 HTTPS 连接登录主路由，打开 **VPN → sing-box**。默认显示 **节点管理**。列表上方可查看接入方式、流量策略和 AdGuard Home 上游路径，点前两项可直接进入对应设置。AP 和 AiMesh 子节点不启用此服务。
2. 点 **新增节点** 手动填写出口，或点列表上方的 **导入**。可以粘贴链接或单个 sing-box 出站 JSON，也可以扫描二维码或选择图片。导入后先核对新节点草稿，再保存。编辑已有节点时，**导入节点** 会填入当前表单。支持 SOCKS5、HTTP、Shadowsocks、Trojan、VLESS、VMess 和 Hysteria2。TLS、WebSocket 等选项以表单为准，不接收订阅、整份配置或自定义路由。
3. 需要两跳时点 **添加中转** 并填写或导入一个前置节点。路径为 **BT10 → 中转节点 → 出口节点 → 目标**。移除中转即可恢复单跳。两个节点应使用不同端点。UDP 要求两跳均支持，HTTP 中转无法承载 Hysteria2。增加或更换中转时，已隐藏的出口凭据需要重新输入。
4. 在编辑页点 **检查配置** 验证本地配置，再点 **测试连接**。路由器临时启动仅监听回环的测试进程，经当前表单中的单跳或双跳访问 [Google 的 HTTPS 204 测试端点](https://www.gstatic.com/generate_204)，由本机 AdGuard Home 解析。仅证书、主机名和 HTTP 204 均通过时显示耗时。计时包含 HTTPS 请求及响应，不含临时进程启动。总超时约 8 秒。测试不保存表单、不切换当前代理，也不检查 UDP 性能。若该地址被过滤或设备时间错误，测试可能失败。
5. 点 **保存节点** 回到列表。若直接使用默认的手动代理，可在首个节点的编辑页勾选 **保存后启用代理服务**，再点 **保存并应用**。需要透明代理或同时开启两种入口时，先保存节点，再进入 **接入设置** 选择入口、核对端口并点 **保存接入设置**。入口与端口由全部节点共用。
6. 若代理仍处于停用状态，点页面上方的 **启用代理**。运行中可停用或重启。重启路由器时保留开关、节点和策略。旧版单节点配置会作为首个节点读入，保留原中转、开关和接入方式，首次保存时写入新格式。

**编辑和查找。** 列表可按名称、协议、地址或中转节点搜索。修改节点、流量策略或接入设置后，切换页面会保留草稿。点提示栏里的 **返回修改**，保存或撤销修改后即可编辑其他客户端设置。服务端配置独立保存。草稿仅保留在当前页面，刷新或离开页面前请保存。

### 节点列表和流量策略

- **节点列表**最多保存 32 个出口，每个可带一个独立中转。首个节点自动成为当前节点。之后新增、编辑备用节点不会切换出口，按 **切换** 才会更改当前节点。接入方式、监听端口和服务开关由全部节点共用。**测试** 经指定节点和其中转发起，不受地区策略影响。
- **全局代理**是初始策略。未命中自定义规则的公网流量走当前节点。**地区分流**对手动和透明两种入口都生效。点 **添加地区**，按目标 IP 所属国家或地区配置 **直连**、**代理 · 当前节点** 或指定已保存的节点。最多保存 64 条不同地区的规则。其他地区及未知地址默认使用当前节点，也可改为直连或固定节点。点 **保存策略** 生效。
- 例如，将中国大陆设为直连、新加坡设为固定节点、其他地区保留当前节点。之后切换当前节点，新加坡仍使用原指定节点。切回全局代理会保留分流规则。删除被引用的节点前，先在策略中移除相关引用并保存，包括其他地区的默认出口。删除当前节点前需先切换到另一个节点，最后一个节点需先停用服务。
- 地区规则在 AdGuard Home 解析和内网地址检查后执行。选择直连不会改变 AdGuard Home 的上游路径、广告过滤或华硕 DHCP。

### 设备代理与自定义分流

在 **VPN → sing-box → 流量策略** 展开 **设备代理** 或 **自定义分流**，改完一起点 **保存策略**。两项设置在全局代理和地区分流下都有效。修改策略会重启正在运行的客户端，可能短暂中断已有连接。

- **设备代理**默认对主局域网内所有设备开放，包括新接入设备。按名称、IP 或 MAC 搜索设备，关闭开关就能让该设备走华硕原有转发路径。若设备已离线，可在搜索框输入完整 MAC，点 **关闭此 MAC 的代理**。最多保存 64 个关闭项。要恢复代理，打开对应开关即可。
- 关闭的设备不能再连接 BT10 的手动 HTTP/SOCKS5 端口。请在设备上同时取消手动代理设置，否则请求可能超时。只开手动模式时，其他设备仍要主动配置代理。设备开关不影响华硕 DHCP、AdGuard Home、原厂 VPN 设置或独立的回家服务端。
- 设备以主网桥实际收到的源 MAC 为准。DHCP 续租、手机临时 IPv6 地址和路由器改网段不会改变选择。设备随机更换 MAC 后按新设备处理。下级路由或中继若隐藏终端 MAC，多台终端可能共用一个开关。
- **自定义分流**最多保存 64 条。每行填写一个域名、单个 IPv4 或 IPv6 地址、或 CIDR 网段，并选择 **直连** 或 **代理 · 当前节点**。域名自动包括子域名。可直接输入中文域名，网页会转换成 ASCII。网段要使用网络地址，例如 `1.1.1.0/24` 和 `2606:4700::/32`。不接受 `/0` 或重复目标。
- **按列表从上到下匹配，第一条命中即生效。** 用上下箭头调整顺序。例如先让 `video.example.org` 走代理，再让 `example.org` 直连，其他子域就会直连。未命中时才按全局或地区策略处理。切换节点会同步改变自定义规则的代理出口。
- 手动代理使用客户端传入的目标域名。只有设置了自定义域名且开启透明代理时，才在透明入口尝试读取 HTTP Host、TLS SNI 和 QUIC 握手中的可见域名。识别结果用于匹配，连接目标仍是原 IP。遇到 ECH、无法识别或超时会按能看到的信息继续匹配 IP 和后续规则。共享 IP 的站点可能命中同一网段。
- 自定义规则不能覆盖 DNS 保护或内网限制。代理服务启用时，AdGuard Home 的三个 DoH 上游仍固定经当前节点，关闭个别设备代理也不会让 DNS 上游直连。旧配置默认没有例外，选择地区预设只替换地区设置。

### 所有规则库共用地区策略

进入 **VPN → sing-box → 流量策略 → 地区分流**。只需设置地区出口和 **其他地区及未知地址**，所有规则库自动跟随。可用 **大陆直连，其余代理** 或 **大陆代理，其余直连** 快速设置。确认预设会替换已有的地区列表，点 **保存策略** 后生效。

| 来源 | 匹配内容 | 采用的出口 |
| --- | --- | --- |
| DB-IP Country Lite | 目标 IPv4、IPv6 所属地区 | 对应地区 |
| DustinWin | 中国大陆域名和 IP | 中国大陆 |
| Loyalsoldier | 中国大陆 IP | 中国大陆 |
| DustinWin | 代理域名 | 其他地区及未知地址 |

- 未设置中国大陆时，大陆数据沿用默认出口。DustinWin 的域名库只匹配手动代理传入的域名。透明连接的地区规则仍按 IP 匹配，新增自定义域名不会改变无关连接的地区归属。
- 同一请求可能同时匹配多条地区规则，例如一个域名解析到不同地区。**代理优先于直连**。同为代理或同为直连时，先按用户添加的地区顺序匹配，再匹配大陆数据，最后匹配代理域名。未命中则按默认出口处理。IP 归属可能与物理位置不同。如需所有主网设备的可代理公网流量经当前节点，选择全局代理并清空自定义直连规则和设备关闭项。
- **从旧版升级**时保留地区、固定节点、默认出口和全局开关。旧版单独配置的补强出口立即停止生效，下次正常保存时清理。仅靠补强规则指定过出口的用户应核对地区与默认出口，尤其是以前使用固定节点的情况。切回全局模式会暂停加载所有分流库，保留地区设置。

### 规则库更新

在 **VPN → sing-box → 流量策略 → 规则库** 查看当前版本、上次检查时间和结果。点一次 **检查更新** 就会检查 DB-IP、DustinWin 和 Loyalsoldier。各组单独显示结果，任一组失败时保留该组原有可用数据。检查更新不会保存草稿或切换节点。

- **路由器只访问 jsDelivr**。[DB-IP 月度清单](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-rules/dbip.json)和[补强规则清单](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-rules/feeds.json)分开发布。文件路径由 SHA-256 确定。路由器验证 HTTPS 证书、域名、文件大小和摘要，拒绝重定向。CDN 不可用时继续使用现有规则，无需直连 GitHub 或 DB-IP 官网。
- **补强规则**。DustinWin 与 Loyalsoldier 的四份规则一起检查，页面显示组合版本。只下载本地摘要不匹配的文件。若新版本与已有内容一致，只更新版本记录，重复检查同一版本不写入闪存。内容变化时先验证 SRS 格式并运行 `sing-box check`，四份全部通过后才切换。持久目录为 `/jffs/bt10-singbox/feeds-a` 与 `feeds-b`，写入新规则前要求至少 8 MiB 可用空间。
- 使用地区分流、代理正常运行并完成系统校时后，路由器自动检查。首次满足条件时检查一次，此后每隔 24 小时检查。DB-IP Country Lite 按月发布，路由器按 UTC 判断月份。当月库已安装时只在本地核对，无需重复下载或写入 JFFS。全局代理或停用服务时不自动下载。
- **DB-IP**。进入新月份后，更新器仅接受当月清单并下载对应的压缩包，另按上游公布的 SHA-1 核验解压后的 CSV。若当月数据尚未同步、连接失败或校验未通过，保留原库，下次自动检查时重试。
- **发布与缓存**。[GitHub Actions](.github/workflows/bt10-rules.yml) 计划每天北京时间 16:41 运行[发布脚本](tools/publish-bt10-rules.py)，核验 DB-IP 数据与覆盖范围、DustinWin 发布摘要和 Loyalsoldier 的 Git 文件标识。每组独立处理，成功的数据同步至 [bt10-rules 分支](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/tree/bt10-rules)。分支保留上一期 DB-IP 和最近八个历史补强版本，供尚未刷新清单的 CDN 节点使用。同步和缓存刷新可能延迟。清单和对象来自同一 CDN，摘要用于检查文件完整性，发布分支与 CDN 仍须可信。
- 更新器在内存盘解压转换并分批运行 `sing-box check`。两套地区文件轮流保存在 `/jffs/bt10-singbox/geo-a` 与 `geo-b`，每套约 4 MiB，写入备用目录前要求至少 8 MiB 可用空间。全部文件校验通过后，原子切换版本记录。切勿手动编辑这些文件。校验发现当前库损坏会回退至固件内置库。
- **生效时可能短暂断开代理连接**。使用地区分流时，系统检测到新版本后重新启动 sing-box。全局代理无需重启。更新不改变节点、策略、AdGuard Home 或华硕 DHCP 的设置。重启路由器保留已更新的库，上次检查时间与临时状态会清空。

### 分享和识别二维码

**复制的链接、屏幕上的二维码和下载的 PNG 包含同一份连接信息。** 分享前，页面会试着从链接还原节点，并用本地扫码器核对生成的二维码。节点已变更、凭据缺失或双跳信息不完整时，不会输出半条链路。单张二维码容量上限为 2,953 字节，超长时请复制原始链接，程序不会截短密码或删除参数。

| BT10 上创建的服务端 | 通用链接和二维码包含的客户端参数 |
|---|---|
| VLESS + Reality | 地址、端口、名称、UUID、TCP、加密方式、流控、SNI、浏览器指纹、Reality 公钥及短 ID |
| VLESS + WS + TLS | 地址、端口、名称、UUID、加密方式、TLS、SNI、Host、WS 路径、ALPN、证书指纹（`pcs` 和 `pinSHA256`）与公钥固定值（`bt10spki`） |
| Hysteria 2 | 地址、端口、名称、口令、TLS、SNI、ALPN、`insecure=0`、证书指纹（`pinSHA256` 和 `pcs`）及公钥固定值（`bt10spki`） |

- 选择 **分享 → 显示链接和二维码**。领取者能使用该节点的权限。60 秒后窗口自动关闭，已复制或下载的内容仍需保密。路由器不会把服务端私钥或管理密码写入分享内容。
- 入口使用自签证书时，证书指纹与公钥固定值是不同的校验值。BT10 通过链接或扫码导入后会保存两者，再次分享仍保留。纯 sing-box 出站 JSON 只携带公钥固定值，无法从它推算整张证书的指纹。已由旧版本保存且缺少证书指纹的节点，请从服务端重新分享并导入一次。

#### 第三方客户端

选择 **VPN → sing-box → 分享 → 显示链接和二维码**，再按接收端选择 **链接格式**。切换格式会同时更新文本、复制内容和二维码。

| 接收端 | 推荐操作 | 验证范围 |
|---|---|---|
| BT10、支持通用 URI 的客户端 | 首选 **通用链接 · 完整参数**。BT10 回导时能保留指纹及公钥校验值。 | BT10 页面、配置接口和 sing-box 联通测试 |
| Mihomo v1.19.35 | 使用通用链接或 **v2rayN / Mihomo** 格式。使用文件代理提供器时，每个节点一行。 | 用内核读取原始 URI，Reality、WS + TLS 和 Hysteria 2 两种格式共六组连接均通过，错误 UUID 或证书指纹被拒绝 |
| Hysteria 2 官方客户端 v2.14.1 | 对自签入口同时下载 **Hysteria 2 配置** 和 **公开证书**。保留证书文件名，放在同一目录，在该目录运行 `hysteria client -c bt10-hysteria2.json`。本机 SOCKS5 监听 127.0.0.1:1080。 | 已验证下载文件和 `hy2://` 短前缀配合证书连接。单独的 URI 无法让官方客户端信任自签证书 |
| v2rayN、v2rayNG | VLESS 或 Hysteria 2 可选对应的 v2rayN 格式。SOCKS5 可选 `socks://`，凭据使用 Base64URL。 | 根据[桌面版](https://github.com/2dust/v2rayN/blob/c7d410653685b9a656335ac69690d40bf219d141/v2rayN/ServiceLib/Handler/Fmt/Hysteria2Fmt.cs#L165-L185)和[安卓版](https://github.com/2dust/v2rayNG/blob/master/V2rayNG/app/src/main/java/com/v2ray/ang/fmt/SocksFmt.kt)解析代码适配，未做客户端实机测试 |
| NekoBox for Android | BT10 创建的 VLESS + WS + TLS 可选 **内嵌公开证书**，通过 `cert` 携带 PEM。 | 核对了[解析代码](https://github.com/MatsuriDayo/NekoBoxForAndroid/blob/main/app/src/main/java/io/nekohasekai/sagernet/fmt/v2ray/V2RayFmt.kt#L163-L185)，未做客户端实机测试 |
| Hiddify | 在支持的双跳节点中选择 **Hiddify · 双跳文本**，整行粘贴 `出口链接 -> 中转链接`。导入后核对两跳均已识别，实际顺序为 BT10 → 中转 → 出口。 | 核对了[解析顺序](https://github.com/hiddify/ray2sing/blob/40ebfb01df1186cca3ed270aeabdea28137e7654/ray2sing/convert.go#L198-L250)并测试 BT10 回导，未做 Hiddify 实机测试。含固定公钥等无法确认可保留的选项时不提供此格式 |

**双跳分享**默认把两套凭据放在一个 `bt10://chain` 链接中。可在另一台 BT10 的 **导入出口节点** 恢复两跳。也可分别选择 **仅出口** 或 **仅中转** 独立扫码，或用 **批量导入** 复制两行。批量导入只创建两个独立节点，需要在接收端手动设置中转。BT10 单节点输入框会拒绝多行，以免把下一行的凭据写进节点名。

核对**证书校验值**时，请区分两种指纹。BT10 专用的 `bt10spki` 表示证书公钥的 SHA-256，`pcs` 和 `pinSHA256` 表示整张证书的 SHA-256。第三方格式保留接收端支持的校验字段。BT10 收到只有证书指纹的单节点链接时，可选取与指纹匹配的公开证书（单个 PEM，最大 2 KiB）。路由器在本地从证书计算公钥校验值，不存储导入的 PEM，也不联网获取证书。证书不匹配或含私钥时拒绝导入。请保持证书验证开启，核对第三方客户端实际保留的校验设置。不要将自签证书安装为系统根证书，也不要将带有凭据的链接交给在线转换网站。

- **相机扫码** 需要浏览器信任的 HTTPS 管理页和相机权限。也可选 **识别图片**，支持 8 MiB 以内的 PNG、JPEG、WebP，最长边 8192 像素且总像素不超过 1600 万。二维码在浏览器本机生成和解码，不使用外部识别服务。见 [二维码组件来源与校验](asuswrt/release/src/router/singbox/qr/SOURCES.md)。

### 流量范围

| 模式 | 实际范围 |
| --- | --- |
| 手动代理 | BT10 自动获取并更新主路由 LAN IPv4 地址。在客户端使用页面显示的地址和端口，默认端口为 `7890`，同一端口提供 HTTP 和 SOCKS5。允许代理的主局域网设备无需额外认证，请仅在可信网络使用。 |
| 透明代理 | 主局域网 `br0` 允许代理的设备经路由器访问公网的 IPv4、IPv6 TCP 和 UDP 流量由 TPROXY 接管。UDP 需要节点支持，普通 HTTP 出站不支持 UDP。 |
| 同时启用 | 两种入口共用相同的节点列表和流量策略。手动连接到 LAN 地址的请求不会再次被透明规则接管。 |

- 透明代理不接管路由器本身发起的连接、独立网桥的访客网络和 VLAN、组播、内网、DHCP、IPsec 的 UDP 500/4500、53 和 853 端口。同一主网桥内的 SSID 无法单独排除。使用节点时，其外层连接仍按路由器的出口策略转发。原厂 VPN 的按客户端分流不能保证继续作用于代理发出的连接。切换后应新建连接测试。固件在 WAN 或 QoS 重配后恢复代理规则，并在透明模式下每 30 秒检查策略路由和钩子。规则缺失至恢复之间，流量可能按原有路径直连。
- 代理按需将目标域名交给本机 AdGuard Home 解析，建链地址使用上面说明的本机记录，不开放第二个 DNS 端口。手动代理拒绝转发内网地址及 53、853 端口。直接用 IP 的请求没有可供过滤的域名，客户端自带 DoH 或加密隧道仍有可能绕过域名过滤。
- 配置保存在 `/jffs/bt10-singbox/profile.json`，运行配置位于 `/var/run/bt10-singbox/config.json`。目录权限为 0700，文件权限为 0600。密码和 UUID 在界面回读时隐藏，在路由器上以明文保存，备份时请妥善保管。更换服务器、账号、TLS 或传输参数后需重新输入凭据。
- 若页面显示启动失败，请检查端口冲突、节点配置、JFFS 空间与系统日志。停用按钮可撤销代理规则并恢复直连 DoH，华硕 DHCP 无需重启。

## 构建准备

BT10 的构建目标是 `96766GW.BT10`，用户空间使用 32 位 ARM softfp。构建阶段由 [dnsmasq-install](asuswrt/release/src/router/Makefile) 调用 [install.sh](asuswrt/release/src/router/adguardhome/install.sh)，校验并安装官方 Linux ARMv7 程序和规则。[sing-box 安装脚本](asuswrt/release/src/router/singbox/install.sh) 在构建机验证上游归档和许可证，安装规则与许可文件，并清理旧构建残留的可执行文件。固件内置下载器 `bt10-core`，运行时将校验通过的 sing-box 安装到 `/var/run/bt10-singbox/core/sing-box`。

仓库包含四份过滤列表。StevenBlack 的部分上游数据有署名和非商业使用要求，见 [来源及许可说明](asuswrt/release/src/router/adguardhome/licenses/StevenBlack-sources.txt)。构建机用 curl 获取 [固定版本的第五份列表](https://raw.githubusercontent.com/AdguardTeam/HostlistsRegistry/7554c9e76bc773124d2b2a7eb258805ce9fe8f77/assets/filter_33.txt)，并核验 [SHA-256](asuswrt/release/src/router/adguardhome/StevenBlack.sha256)。离线构建可提前下载同一文件，运行构建命令前执行 `export BT10_STEVENBLACK_FILE=/absolute/path/to/filter_33.txt`。安装包校验失败时构建会中止。

官方包里 `asuswrt/release/src-rt-5.04behnd.4916/toolchains/brcm/` 下的三个 GCC 10.3 压缩包只有 Git LFS 指针。此处使用 [Asuswrt-Merlin/am-toolchains](https://github.com/Asuswrt-Merlin/am-toolchains) 的同版本工具链进行验证，尚未确认其与华硕原始二进制逐字节一致。

建议在单独的 Linux x86_64 环境用普通用户执行。验证环境为 Debian 13。参考 [华硕依赖说明](asuswrt/README.TXT) 准备 GNU Make、GCC/G++、Bash、Git、Python 3、Autoconf、Automake、Libtool、Flex、Bison、gawk、bc、CMake、gettext、rsync、cpio、设备树编译器、U-Boot 工具及 ncurses、zlib、LZO、liblzma（Debian 的 liblzma-dev）、UUID、libelf 等开发包。

在本仓库根目录用 Bash 执行以下命令。工具链和构建目录需放在仓库以外，使用不含空格的路径。

```bash
git clone --filter=blob:none --sparse https://github.com/Asuswrt-Merlin/am-toolchains.git "$HOME/am-toolchains"
git -C "$HOME/am-toolchains" sparse-checkout set \
  brcm-arm-hnd/crosstools-{arm_softfp,arm,aarch64}-gcc-10.3-linux-4.19-glibc-2.32-binutils-2.36.1
git -C "$HOME/am-toolchains" checkout --detach 534d20bd56e90838e4aeeacfcd9cb80199545ac1
tools/prepare-bt10.sh "$HOME/bt10-build" "$HOME/am-toolchains/brcm-arm-hnd"
"$HOME/bt10-build/bt10-make" bt10
```

[准备脚本](tools/prepare-bt10.sh) 复制本地 Git 的当前提交，恢复 Git 未保存的空目录，并在副本里替换固定工具链路径。未提交的修改不会被复制。主机 GCC 14 及以上版本会使用兼容旧源码的主机编译参数。构建入口为 `asuswrt/release/src-rt-5.04behnd.4916` 下的 `make SHELL=/bin/bash bt10`。华硕的构建过程会改写文件和 Git 标签，建议保留独立副本。

### 已验证的构建范围

在设置 BT10 配置并准备依赖后，分别验证了 `kernelbuild`、`mk-rc` 和 `dnsmasq-install` 等目标。内核包含双栈 REDIRECT、owner 和 IPsec policy 匹配支持。BT10 使用 iptables 1.4.12.2，构建会额外安装 `libip6t_REDIRECT.so`。QEMU 的 ARM 动态加载器可从构建目录解析 `rc` 需要的共享库。安装后的 ARMv7 版 AdGuard Home 也已在 QEMU 下运行测试。镜像在已有分阶段构建的环境中增量打包，尚未验证从干净检出到可启动固件的一键构建。测试构建还调整了主机工具和链接依赖，修复了网页处理及文件权限，并从华硕同版本的升级包补入了 `/usr/sbin/dhd`、`/bin/FcStats.sh` 和 `/usr/sbin/public.pem`。这三个文件未随本项目新增分发到源码树中。

### R19 固件体积与升级空间

BT10 的 NAND SquashFS 测试包为 **65,075,660 字节（62.06 MiB）**。R18 为 62.08 MiB。R19 限制原厂在线升级，保留 R18 的主程序安装与规则更新方式。地区库、补强规则、广告过滤列表和 AdGuard Home 仍内置。分区大小不变。

按默认 50 MiB JFFS 卷计算，R19 初次缓存约 13.87 MiB 的 XZ 包前需有约 21.87 MiB 可用空间，含写入前检查的 8 MiB 余量。新归档与两套已更新的地区及补强规则合计约 22.76 MiB，文件系统和其他数据还会占用空间。用 `df -k /jffs` 核对，升级后等界面显示“已保存离线缓存”再重启。首次联网安装或升级前检查可用内存至少 144 MiB，离线恢复前检查至少 112 MiB。

沿用 R15 的无损压缩方案。

- BT10 的 NAND 启动包改用 U-Boot 已支持的 LZMA 压缩内核。保留 BT10 和 96766 回退设备树、U-Boot 设备树、ATF 和 U-Boot，省去 20 份其他板型的 Linux 设备树。
- [主机构建工具](asuswrt/release/src-rt-5.04behnd.4916/hostTools/bt10-squashfs/)对 1 MiB 的 SquashFS 数据块试用多组 XZ 参数和 ARM BCJ 过滤，逐块保留最短结果。BT10 的内核增加相应的解码支持。该步骤会增加主机打包耗时。
- [内置地区规则](asuswrt/release/src/router/singbox/geo/SOURCES.md)保留 SRS v2 和 zlib 格式，使用存储块交给外层 XZ 压缩。安装脚本核对原文件哈希和每个文件的解码内容。JFFS 上的定时更新仍使用原有格式。

256 MiB NAND 还需容纳引导、系统数据、JFFS、UBI 管理开销和旧固件。按默认卷、2 MiB 引导区、尾部 8 块、坏块预留、每个启动卷和根卷各额外 1 MiB 估算，三种块与页大小组合下，保留 39437 原厂固件并写入 R19 预计余 31.99–34.39 MiB，保留 R14 预计余 6.05–8.36 MiB，保留 R15 预计余 15.74–18.04 MiB，保留 R16 预计余 30.52–32.94 MiB，保留 R17 预计余 30.52–32.94 MiB，保留 R18 预计余 30.52–32.94 MiB。估算不保证设备接受镜像或可以启动。实际还要看分区、坏块、卷预留和写入顺序。可用 `cat /proc/mtd` 和 `ubinfo -a` 只读核查。切勿删除系统卷或绕过升级校验。

## 运行回归测试

在 Linux x86_64 上从仓库根目录运行。测试使用主机版 AdGuard Home 和本地模拟上游。网络测试需要 OpenSSL、`iproute2`、`ping`、`sysctl`、`iptables-nft`、`ip6tables-nft`、C 编译器及允许 `unshare -Urn` 的 Linux 环境，规则只写入临时网络命名空间。

```bash
set -e
cd asuswrt/release/src/router
testdir=$(mktemp -d)
sh adguardhome/install.sh "$testdir/rootfs"
export BT10_AGH_SHARE="$testdir/rootfs/usr/share/adguardhome"
python3 adguardhome/tests/startup.py
python3 adguardhome/tests/dns_switch.py
python3 adguardhome/tests/dhcp/test.py
python3 adguardhome/tests/vpn.py
python3 adguardhome/tests/failback.py
curl -fL https://github.com/AdguardTeam/AdGuardHome/releases/download/v1.0.3/AdGuardHome_linux_amd64.tar.gz -o "$testdir/agh.tgz"
echo "a0c599480f511178abec1fe1c05a7a7656a9772611618f1968243bd62ccabd2e  $testdir/agh.tgz" | sha256sum -c -
tar -xzf "$testdir/agh.tgz" -C "$testdir"
export ADGUARD_HOME="$testdir/AdGuardHome/AdGuardHome"
python3 adguardhome/tests/doh.py "$ADGUARD_HOME"
python3 adguardhome/tests/smoke.py "$testdir/AdGuardHome/AdGuardHome"
python3 adguardhome/tests/network.py "$testdir/AdGuardHome/AdGuardHome"
```

- [启动测试](asuswrt/release/src/router/adguardhome/tests/startup.py) 验证首次规则复制、更新保留和首次校时地址选择。[DoH 测试](asuswrt/release/src/router/adguardhome/tests/doh.py) 在隔离网络中用测试证书模拟 3 个上游和 6 个引导地址，检查 DNSSEC 请求标志、速率设置、日志和统计周期，以及实际写入。
- [DHCP 回归测试](asuswrt/release/src/router/adguardhome/tests/dhcp/test.py) 提取实际的华硕配置生成函数并模拟 NVRAM，检查主路由的出厂默认值、普通启动、恢复出厂和 HTTPS 证书地址参数。可额外传入主机版 dnsmasq 路径，用 `--test` 检查生成的配置。
- [解析和过滤测试](asuswrt/release/src/router/adguardhome/tests/smoke.py) 检查配置、正常域名、广告域名、DNS 协议、DHCP 端口和管理接口访问限制。
- [网络测试](asuswrt/release/src/router/adguardhome/tests/network.py) 用实际监听地址和防火墙生成函数测试主网、访客网、WAN 桥和模拟 VPN 接口，核查服务中断、移除 NAT 后的 53、853 和对照端口。主机单组命名空间把测试进程组映射为 0，仅用于客户端路径验证。
- [VPN 配置测试](asuswrt/release/src/router/adguardhome/tests/vpn.py) 核对 PPTP、IPsec、WireGuard 的地址和 DNS 配置，以及 OpenVPN 自定义推送中的旧版 DNS、DNS6 和新版 `dns server` 选项。[双 WAN 测试](asuswrt/release/src/router/adguardhome/tests/failback.py) 用两条隔离链路验证回切逻辑和路由清理。
- 可运行 `python3 adguardhome/tests/dhcp/ipv6.py /path/to/dnsmasq` 验证真实 RA 和 DHCPv6 报文。程序需支持 DHCPv6 和 RA，使用 ARM 二进制时可传入调用 QEMU 的可执行包装脚本。

### ARM 目标验证

从上述 `router` 目录运行以下命令。`IPTABLES_DIR` 指向交叉编译的 `iptables-1.4.x` 目录或包含 `usr/sbin/xtables-multi` 和 `usr/lib/xtables` 的安装目录。`ARM_SYSROOT` 为 ARM softfp 工具链的 sysroot。

```bash
bash adguardhome/tests/xtables.sh "$IPTABLES_DIR" "$(command -v qemu-arm)" "$ARM_SYSROOT"
```

该脚本检查目标程序解析 IPv4/IPv6、TCP/UDP、REDIRECT、owner 和 IPsec policy 参数的行为。规则实际生效还依赖内核。交叉验收在隔离的 ARMv7 Linux 6.12 虚拟机中使用 BT10 的 `rc` 启动器、iptables 安装包和 AdGuard Home，分别用 IPv4、IPv6 模拟上游验证主网、访客网及本机解析，并检查服务暂停、退出及 NAT 清空后的行为。BT10 的 Linux 4.19 内核验证范围为编译、符号和规则接口兼容性。另在隔离环境验证了 WireGuard 和 OpenVPN 隧道、PPTP 模拟接口和 IPsec ESP 数据包。未验证 PPTP 实际拨号、IKE 协商、Instant Guard 官方客户端或真机启动。

### sing-box 回归

在 `asuswrt/release/src/router` 下运行。将 `SING_BOX` 指向上游 v1.14.10 的主机版可执行文件。主机需要 C 编译器、pkg-config、json-c 和 OpenSSL 开发包、openssl 命令、curl 和上述隔离网络工具，网页测试还需要 Python Playwright 和 Chromium。安装 Segno、zxing-cpp 和 Pillow 可运行二维码独立交叉验证。分享回连测试需要 zxing-cpp 和 Pillow，使用 Chromium 导出 PNG，从二维码独立重建客户端并在隔离网络连接服务端。可通过 `JSON_C_FLAGS` 指定用主机编译的 SDK json-c 头文件路径和静态库。透明代理测试使用 iptables-legacy，需要内核支持 IPv4 和 IPv6 TPROXY、策略路由及 MAC 匹配。

```bash
# ADGUARD_HOME 指向上面解压的主机版 AdGuard Home，联动测试需要 iptables-legacy-restore
python3 adguardhome/tests/dns_proxy.py "$SING_BOX" "$ADGUARD_HOME"
# 主程序下载测试需要 libcurl、json-c、OpenSSL 和 zlib 开发包
python3 singbox/tests/core_fetch.py
python3 singbox/tests/core_unpack.py
python3 singbox/tests/core_lifecycle.py
python3 singbox/tests/core_activation.py
python3 singbox/tests/config.py "$SING_BOX"
python3 singbox/tests/server.py "$SING_BOX"
python3 singbox/tests/server_keys.py "$SING_BOX"
python3 singbox/tests/server_network.py "$SING_BOX"
python3 singbox/tests/proxy.py "$SING_BOX"
SB_TEST_TPROXY=1 python3 singbox/tests/regions_network.py "$SING_BOX"
python3 singbox/tests/rc_network.py "$SING_BOX"
python3 singbox/tests/ui.py "$SING_BOX"
python3 singbox/tests/qr.py
python3 singbox/tests/share_network.py "$SING_BOX"
python3 singbox/tests/probe.py "$SING_BOX"
```

使用下列可选测试验证第三方客户端互通。将 `MIHOMO` 和 `HYSTERIA` 指向[主机版 Mihomo](https://github.com/MetaCubeX/mihomo/releases/tag/v1.19.35) 和 [Hysteria 2 官方 CLI](https://github.com/apernet/hysteria/releases/tag/app%2Fv2.14.1)。测试在隔离的 Linux 网络命名空间中创建临时凭据和服务端，无需配置真实节点。

```bash
python3 -B singbox/tests/mihomo_network.py "$SING_BOX" "$MIHOMO"
python3 -B singbox/tests/hysteria_client.py "$SING_BOX" "$HYSTERIA"
```

### IP 库和补强规则更新回归

使用主机版 sing-box、libcurl、zlib、OpenSSL、json-c 的开发文件和 Python 3。将 `DBIP_CSV` 指向 [复现说明](asuswrt/release/src/router/singbox/geo/SOURCES.md) 中固定的 2026-12 CSV.gz 文件。测试在临时目录中回放归档和模拟月份，无需等待下月，也不会改动真实设备的时间。

```bash
python3 -B singbox/feeds/verify.py "$SING_BOX"
python3 -B singbox/tests/feeds.py
python3 -B singbox/tests/geo_fetch.py
python3 -B singbox/tests/geo_convert.py "$SING_BOX" "$DBIP_CSV"
python3 -B singbox/tests/geo_update.py "$SING_BOX" "$DBIP_CSV"
```

在仓库根目录运行 `python3 -B tools/test-bt10-rules-publisher.py` 可离线测试发布脚本。也可用 `python3 tools/publish-bt10-rules.py "$DIST" dbip` 和 `python3 tools/publish-bt10-rules.py "$DIST" feeds` 分别更新本地的 `bt10-rules` 检出目录。脚本不会自行提交或推送。不要从空目录重新生成已有分支，否则会丢失补强规则的版本记录。

## 许可证

补强规则的授权与原始归属见 [DustinWin 的 GPL v3 和 Loyalsoldier 的 CC BY-SA 4.0 说明](asuswrt/release/src/router/singbox/feeds/NOTICE.txt)。

根目录 [LICENSE](LICENSE) 保留仓库原有授权。华硕和其他第三方代码遵循各自许可证，见 [ASUSWRT 授权说明](asuswrt/License)、各源码目录、[sing-box 授权说明](asuswrt/release/src/router/singbox/LICENSE) 及 [AdGuard Home 和过滤规则许可证](asuswrt/release/src/router/adguardhome/licenses/)。
