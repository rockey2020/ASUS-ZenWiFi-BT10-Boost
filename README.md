# ASUS ZenWiFi BT10 Boost

基于 [ASUSWRT 3.0.0.6.102_39437](asuswrt/) 的 BT10 定制固件。主路由用 **AdGuard Home** 处理 DNS 和广告过滤，由华硕 DHCP 分配地址。内核默认启用 **BBR + FQ**。可选用 **sing-box** 代理上网或从外网连回家，sing-box 代理和回家服务端的公网入口默认关闭。

**[下载最新测试固件 R29（.pkgtb · 57.62 MiB）](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/r29/BT10_3.0.0.6_102_39437-sb11410r29_Boost_nand_squashfs.pkgtb)** · [发布说明](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/r29) · [SHA-256](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/r29/BT10_3.0.0.6_102_39437-sb11410r29_Boost_nand_squashfs.pkgtb.sha256) · [验收报告](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/r29/BT10-R29-validation.md)

> [!WARNING]
> **刷机前请断开 WAN 网线。** R29 的 AdGuard Home 管理端口 `17300` 默认对公网和访客网开放，初始账号和密码均为 `admin`。请先隔离访客网络，从可信局域网登录华硕 HTTPS 后台，在 **外部网络 (WAN) → 互联网连接 → DNS** [修改账号和密码](docs/network.md#adguard-home-管理入口)，确认新密码可用后再联网。面板使用明文 HTTP，请勿在不可信网络直接登录。
>
> **仅供 BT10 测试。** 尚未在实机验证原厂验签、刷写、启动和恢复。此前反馈的 WAN 网线识别问题仍待实测。安装前请备份配置、[核对空间](docs/updates.md#固件空间)并准备[原厂恢复方案](https://www.asus.com/supportonly/zenwifi%20bt10/helpdesk_download/)。若设备拒绝校验，请停止安装。

## R29 变化

- **定时重启** 遇到升级或其他重启操作时会跳过本次请求，并继续检查后续计划。
- **Sing Box** 支持为不同地区固定出口节点。切换主节点时，固定出口保持不变。节点列表可查看各节点承担的角色。
- **出厂设置** 新配置默认每天 05:00 重启。三频无线、网络监测及防火墙的具体选项见[默认值清单](docs/network.md#出厂设置)。保留设置升级时沿用已有值。

## 首次使用

1. 首次初始化或恢复出厂后，用 `192.168.123.1` 登录主路由。保留设置升级时沿用原地址。
2. 让终端重新连接网络。AdGuard Home 默认启用五个广告过滤订阅。AP 和 AiMesh 子节点不启动这套服务。
3. 如需代理，在 **VPN → Sing Box → 节点管理** 添加或导入节点（VLESS、Hysteria 2），测试并保存。确认 **接入设置** 后，点 **启用代理**。
   - 新配置默认选中 **同时启用**，可同时使用手动和透明代理。升级保留已保存的模式。
   - **手动代理** 需在终端填写主路由地址，HTTP 和 SOCKS5 共用端口 `7890`。**透明代理** 自动接管主网设备的公网 TCP/UDP 流量。
4. 默认采用全局策略。在 **流量策略** 中可关闭指定设备的代理，或按域名、IP 网段和地区选择出口。[地区分流](docs/sing-box/README.md#地区规则)可同时使用多个节点。切换主节点时，各地区指定的固定出口保持不变。

代理启用后，即使设备设为直连，AdGuard Home 的上游 DoH 仍走主节点（旧版称“当前节点”）。主节点故障时上游查询暂停，主动停用代理后恢复直连。

## 更新方式

| 项目 | 更新方式 |
| --- | --- |
| 华硕固件 | 禁用自动及强制升级、安全升级和在线检查。**系统管理 → 固件升级** 保留本地上传和验签。请定期查看[华硕安全公告](https://www.asus.com/content/asus-product-security-advisory/)。 |
| sing-box 主程序 | 首次联网校时后通过 jsDelivr 自动安装，即使代理关闭也会下载。每天自动检查版本，发现新版后点 **升级**，核对版本号后再确认。R22 需手动检查。 |
| 地区与补强规则 | 内置 DB-IP、DustinWin 和 Loyalsoldier 规则。地区分流运行且已校时时，每 24 小时自动检查。 |
| 广告过滤列表 | 整机重启并校时后，已启用的订阅自动下载到内存。加载前对应列表暂不生效。默认每 24 小时更新，下载失败会重试。 |

## 详细文档

- [出厂设置](docs/network.md#出厂设置) · [局域网与 DNS](docs/network.md) · DHCP、DoH、VPN 和解析故障
- [sing-box 客户端](docs/sing-box/README.md) · [桌面预览](docs/sing-box/desktop.png)、[手机预览](docs/sing-box/mobile.png)、中转和分流
- [远程回家与分享](docs/sing-box/sharing.md) · 服务端、公网权限、二维码和第三方客户端
- [更新与存储](docs/updates.md) · 固件限制、离线缓存和规则同步
- [构建与组件来源](docs/build.md) · [回归测试](docs/testing.md)

[项目许可证](LICENSE) · [第三方许可](docs/build.md#许可证) · [IP Geolocation by DB-IP](https://db-ip.com/)
