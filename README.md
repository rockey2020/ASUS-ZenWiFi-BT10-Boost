# ASUS ZenWiFi BT10 Boost

基于 [ASUSWRT 3.0.0.6.102_39437](asuswrt/) 的 BT10 定制固件。主路由用 **AdGuard Home** 处理 DNS 和广告过滤，由华硕 DHCP 分配地址。内核默认启用 **BBR + FQ**。可选用 **sing-box** 代理上网或从外网连回家，sing-box 代理和回家服务端的公网入口默认关闭。

**[下载最新测试固件 R19（.pkgtb · 62.06 MiB）](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/r19/BT10_3.0.0.6_102_39437-sb11410r19_Boost_nand_squashfs.pkgtb)** · [发布说明](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/r19) · [SHA-256](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/r19/BT10_3.0.0.6_102_39437-sb11410r19_Boost_nand_squashfs.pkgtb.sha256) · [验收报告](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/r19/BT10-R19-validation.md)

> [!WARNING]
> **R19 仅供 BT10 测试。** 尚未在实机验证原厂验签、刷写、启动和恢复。安装前请备份配置、[核对空间](docs/updates.md#固件空间)并准备[原厂恢复方案](https://www.asus.com/supportonly/zenwifi%20bt10/helpdesk_download/)。若设备拒绝校验，请停止安装。

**R20 本地测试版**在 **外部网络 (WAN) → 互联网连接 → DNS** 新增 [AdGuard Home 管理入口](docs/network.md#adguard-home-管理入口)。公网可访问 HTTP 端口 `17300`，默认账号和密码均为 `admin`。请先断开 WAN，在华硕后台改密后再联网。上方 R19 无此入口。

## 首次使用

1. 首次初始化或恢复出厂后，用 `192.168.123.1` 登录主路由。保留设置升级时沿用原地址。
2. 让终端重新连接网络，即可使用 AdGuard Home 默认启用的五份过滤列表。AP 和 AiMesh 子节点不启动这套服务。
3. 如需代理，在 **VPN → sing-box → 节点管理** 导入或新增节点，测试并保存。在 **接入设置** 选好模式后，点 **启用代理**。
   - **手动代理（默认）** 需在终端填写主路由地址，HTTP 和 SOCKS5 共用端口 `7890`。
   - **透明代理** 自动接管主网设备的公网 TCP/UDP 流量，也可与手动代理同时开启。
4. 默认采用全局策略。在 **流量策略** 中可关闭指定设备的代理，或按域名、IP 网段和地区选择出口。

代理启用后，即使设备设为直连，AdGuard Home 的上游 DoH 仍走当前节点。节点故障时上游查询暂停，主动停用代理后恢复直连。

## 更新方式

| 项目 | R19 的行为 |
| --- | --- |
| 华硕固件 | 禁用自动及强制升级、安全升级和在线检查。**系统管理 → 固件升级** 保留本地上传和验签。请定期查看[华硕安全公告](https://www.asus.com/content/asus-product-security-advisory/)。 |
| sing-box 主程序 | 首次联网校时后通过 jsDelivr 自动安装，即使代理关闭也会下载。后续升级需在 **主程序 → 检查更新** 中确认。 |
| 地区与补强规则 | 内置 DB-IP、DustinWin 和 Loyalsoldier 规则。地区分流运行且已校时时，每 24 小时自动检查。 |
| 广告过滤列表 | AdGuard Home 每 24 小时自动检查。 |

## 详细文档

- [局域网与 DNS](docs/network.md) · DHCP、DoH、VPN 和解析故障
- [sing-box 客户端](docs/sing-box/README.md) · [桌面预览](docs/sing-box/desktop.png)、[手机预览](docs/sing-box/mobile.png)、中转和分流
- [远程回家与分享](docs/sing-box/sharing.md) · 服务端、公网权限、二维码和第三方客户端
- [更新与存储](docs/updates.md) · 固件限制、离线缓存和规则同步
- [构建与组件来源](docs/build.md) · [回归测试](docs/testing.md)

[项目许可证](LICENSE) · [第三方许可](docs/build.md#许可证) · [IP Geolocation by DB-IP](https://db-ip.com/)
