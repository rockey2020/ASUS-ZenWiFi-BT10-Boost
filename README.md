# ASUS ZenWiFi BT10 Boost

**[下载正式版 asus-2026.1（.pkgtb · 57.61 MiB）](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.1/BT10_3.0.0.6_102_39437-sb11410-asus-2026.1_nand_squashfs.pkgtb)** · [发布说明](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/asus-2026.1) · [SHA-256](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.1/BT10_3.0.0.6_102_39437-sb11410-asus-2026.1_nand_squashfs.pkgtb.sha256) · [软件验收报告](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.1/BT10-asus-2026.1-validation.md)

适用于 **ASUS ZenWiFi BT10**，基于 [ASUSWRT 3.0.0.6.102_39437](asuswrt/)。主路由仅使用集成的 AdGuard Home 提供 DNS 服务，默认由华硕 DHCP 分配地址。内核默认启用 BBR 和 FQ。Sing Box 提供代理上网和远程回家功能，默认关闭。

**本次更新**　移除了华硕后台「家长管理」中的原厂 AdGuard 选项卡。要管理 DNS 过滤，请在主路由打开 [外部网络 (WAN) → 互联网连接 → DNS → AdGuard Home](docs/network.md#adguard-home-管理入口)。已有的 AdGuard Home 设置和入口不受此次菜单调整影响。

固件完整版本为 **`3.0.0.6.102_39437-sb11410-asus-2026.1`**。本次更名沿用 2026 年第 1 版的序号。后续版本按[年度编号规则](docs/updates.md#固件版本号)发布。

## 安装与升级

> [!WARNING]
> **刷机前请断开 WAN 网线并隔离访客网络。** AdGuard Home 的 HTTP 管理端口 `17300` 默认对公网和访客网开放，初始账号和密码均为 `admin`。请在可信局域网内先[修改账号和密码](docs/network.md#adguard-home-管理入口)，限制外部访问后再联网。HTTP 会明文传输凭据。

1. 备份配置，核对[固件空间](docs/updates.md#固件空间)，准备[华硕恢复工具](https://www.asus.com/supportonly/zenwifi%20bt10/helpdesk_download/)。
2. 从同一正式版的附件下载 BT10 固件和对应的 `.sha256` 文件。将两者放在同一目录，在 Linux 下运行 `sha256sum -c BT10_*.pkgtb.sha256`，若结果不是 `OK`，请停止安装。
3. 在 **系统管理 → 固件升级** 中仅上传 `.pkgtb` 文件。请勿上传 GitHub 自动生成的源码压缩包。
4. 首次初始化或恢复出厂后，使用 `192.168.123.1` 登录主路由。新配置默认每天 **05:00** 重启，其他选项见[出厂设置](docs/network.md#出厂设置)。保留配置升级时沿用原地址和已有设置。

R31 已有两台 BT10 无线组网成功的实机反馈。asus-2026.1 沿用相同的[首次组网流程](docs/network.md#aimesh-无线组网)，本版按项目源码仅打包 `6726b0` 无线固件，原厂包另带的 `6717a0` 未包含在内。尚未确认所有硬件批次的兼容性。依赖无线回程且无法现场恢复的设备请暂缓升级。本版尚未在实机上验证刷写、组网、重启回连或紧急恢复。

## 首次使用

- **广告过滤**　主路由默认启用[五个在线订阅](docs/network.md#adguard-home-默认值)。整机重启后，路由器联网并校时才会下载规则到内存。加载前对应列表暂不生效。AP 和 AiMesh 子节点不启动 AdGuard Home。
- **代理上网**　在 **VPN → Sing Box → 节点管理** 添加或导入 VLESS、Hysteria 2 节点，测试并保存。确认 **接入设置** 后点 **启用代理**。新配置默认选中 **同时启用**，手动代理的 HTTP 和 SOCKS5 共用端口 `7890`，透明代理按策略接管主网设备的公网 TCP 和 UDP 流量。
- **地区分流**　默认使用全局代理。要让不同地区走不同节点，在 **流量策略 → 地区分流** 中为每个地区选择直连、跟随主节点或固定节点，再点 **保存策略**。切换主节点不会改变固定出口。[查看配置示例](docs/sing-box/README.md#地区规则)
- **DNS 路径**　启用代理后，AdGuard Home 的上游 DoH 始终走主节点，包括设备直连或地区使用固定出口的情况。主节点故障时暂停上游查询，主动停用代理后恢复直连。

## 更新方式

| 项目 | 更新方式 |
| --- | --- |
| 固件 | 通过 [GitHub Releases](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases) 下载并手动上传。原厂在线检查、自动升级、强制升级和安全升级已禁用，请定期查看[华硕安全公告](https://www.asus.com/content/asus-product-security-advisory/)。 |
| Sing Box 主程序 | 首次联网校时后自动安装[项目清单中的最新稳定版](docs/updates.md#sing-box-主程序)，即使代理关闭也会下载。此后每天检查版本，发现新版后点 **升级**，核对目标版本后点 **确认升级**。 |
| 地区与补强规则 | 内置 DB-IP、DustinWin 和 Loyalsoldier 规则。地区分流运行且已校时时，每 24 小时检查一次。 |
| 广告过滤列表 | 默认每 24 小时更新，下载失败会自动重试。 |

## 详细文档

- [局域网与 DNS](docs/network.md) · 出厂设置、DHCP、AdGuard Home、VPN 和解析故障
- [Sing Box 客户端](docs/sing-box/README.md) · [桌面预览](docs/sing-box/desktop.png)、[手机预览](docs/sing-box/mobile.png)、中转和分流
- [远程回家与分享](docs/sing-box/sharing.md) · 服务端、公网权限、二维码和第三方客户端
- [更新与存储](docs/updates.md) · 固件限制、离线缓存和规则同步
- [构建与组件来源](docs/build.md) · [回归测试](docs/testing.md)

[项目许可证](LICENSE) · [第三方许可](docs/build.md#许可证) · [IP Geolocation by DB-IP](https://db-ip.com/)
