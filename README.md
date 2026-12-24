# ASUS ZenWiFi BT10 Boost

**[下载最新正式版 R38（.pkgtb · 57.87 MiB）](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/r38/BT10_3.0.0.6_102_39437-sb11411r38_Boost_nand_squashfs.pkgtb)** · [发布说明](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/r38) · [SHA-256](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/r38/BT10_3.0.0.6_102_39437-sb11411r38_Boost_nand_squashfs.pkgtb.sha256) · [发布前验收报告](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/r38/BT10-R38-validation.md)

适用于 **ASUS ZenWiFi BT10**，基于 [ASUSWRT 3.0.0.6.102_39437](asuswrt/)。主路由使用 AdGuard Home 过滤 DNS 请求，由华硕 DHCP 分配地址。内核默认启用 BBR 和 FQ。Sing Box 提供代理上网和远程回家功能，默认关闭。

**R38 修复了多设备家长时间表互相干扰，以及 AiMesh 节点离开后其他节点冷却失效的问题。** 还修复了 AiCloud、AiDisk 和 OpenVPN 启停时的端口冲突、隐藏设置被覆盖，以及手机向导接受无效 IPTV VLAN 的问题。[查看逐项测试范围](docs/testing.md#r38-配置和管理页逐项复测)

**[低延迟设置](docs/latency.md)** 在主路由的 **Adaptive QoS → QoS** 中，可分别设置上传和下载，选择 HTB + FQ-CoDel 或 CAKE。AiMesh 多链路回程支持仅观察或辅助模式。两项均默认保留原厂策略。启用 WAN 低延迟队列前，请先关闭原厂 QoS 和 Router Boost。

sing-box 首次安装版本为 **1.14.11**。保留 [AdGuard Home 管理入口](docs/network.md#adguard-home-管理入口)和[自定义国内与国际 DNS 服务商](docs/network.md#自定义-dns-服务商)，移除主路由「家长管理」中的原厂 AdGuard 标签页。

## 安装与升级

> [!WARNING]
> **请先备份，在可信的主局域网内操作。** R38 的防火墙只允许本机和主 LAN 网桥访问 AdGuard Home 的 TCP `17300` 管理端口。共用该网桥的设备仍可访问，HTTP 会明文传输凭据。首次使用请立即[修改默认账号和密码](docs/network.md#adguard-home-管理入口)（均为 `admin`）。从 R34 升级前请断开 WAN 并隔离访客网络，旧版默认对外开放该端口。

1. 备份配置，阅读[保留配置升级注意事项](docs/updates.md#保留配置升级)，核对[固件空间](docs/updates.md#固件空间)，准备[华硕恢复工具](https://www.asus.com/supportonly/zenwifi%20bt10/helpdesk_download/)。
2. 下载固件并核对 SHA-256。在 **系统管理 → 固件升级** 中仅上传 `.pkgtb` 文件。若校验失败，请停止安装。重启后确认版本后缀为 `39437-sb11411r38`，并复查 Instant Guard 访客权限。
3. 首次初始化或恢复出厂后，使用 `192.168.123.1` 登录主路由。新配置默认每天 **05:00** 重启，其他选项见[出厂设置](docs/network.md#出厂设置)。保留配置升级时沿用原地址和已有设置。

若已自定义 DNS 服务商，回退至 R33 前请在相应分组点击 **恢复默认**，确认两组均为默认后再点 **保存策略**。R33 无法读取含自定义服务商的策略。

R38 是使用 SDK 演示密钥签名的第三方固件，已通过软件仿真和镜像校验，尚未在实体 BT10 上验证刷写、[双机无线组网](docs/network.md#aimesh-无线组网)、硬件加速、重启回连或紧急恢复。仿真延迟结果不能代表实机性能。

## 首次使用

- **广告过滤**　主路由默认启用[五个在线订阅](docs/network.md#adguard-home-默认值)。整机重启后，路由器联网并校时才会下载规则到内存。加载前对应列表暂不生效。AP 和 AiMesh 子节点不启动 AdGuard Home。
- **代理上网**　在 **VPN → Sing Box → 节点管理** 添加或导入 VLESS、Hysteria 2 节点，测试并保存。确认 **接入设置** 后点 **启用代理**。新配置默认选中 **同时启用**，手动代理的 HTTP 和 SOCKS5 共用端口 `7890`，透明代理按策略接管主网设备的公网 TCP 和 UDP 流量。
- **地区分流**　默认使用全局代理。要让不同地区走不同节点，在 **流量策略 → 地区分流** 中为每个地区选择直连、跟随主节点或固定节点，再点 **保存策略**。切换主节点不会改变固定出口。[查看配置示例](docs/sing-box/README.md#地区规则)
- **[自动调度](docs/sing-box/README.md#自动调度)**　默认启用智能解析、自动备用和直连加速，无需重新导入节点。需要固定地区时可指定备用或选择不切换。主动停用代理会解除保护。

## 更新方式

| 项目 | 更新方式 |
| --- | --- |
| 固件 | 通过 [GitHub Releases](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/latest) 下载并手动上传。原厂在线检查、自动升级、强制升级和安全升级已禁用，请定期查看[华硕安全公告](https://www.asus.com/content/asus-product-security-advisory/)。 |
| Sing Box 主程序 | 首次联网校时后自动安装，即使代理关闭也会下载。此后每天检查版本，发现新版后点 **升级**，核对目标版本后点 **确认升级**。 |
| 地区与补强规则 | 内置 DB-IP、DustinWin 和 Loyalsoldier 规则。地区分流运行且已校时时，每 24 小时检查一次。 |
| 广告过滤列表 | 默认每 24 小时更新，下载失败会自动重试。 |

## 详细文档

- [局域网与 DNS](docs/network.md) · 出厂设置、DHCP、AdGuard Home、VPN 和解析故障
- [Sing Box 客户端](docs/sing-box/README.md) · [桌面预览](docs/sing-box/desktop.png)、[手机预览](docs/sing-box/mobile.png)、中转和分流
- [远程回家与分享](docs/sing-box/sharing.md) · 服务端、公网权限、二维码和第三方客户端
- [更新与存储](docs/updates.md) · 固件限制、离线缓存和规则同步
- [构建与组件来源](docs/build.md) · [回归测试](docs/testing.md)

[项目许可证](LICENSE) · [第三方许可](docs/build.md#许可证) · [IP Geolocation by DB-IP](https://db-ip.com/)
