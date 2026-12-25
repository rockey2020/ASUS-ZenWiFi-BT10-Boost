# ASUS ZenWiFi BT10 Boost

仅适用于 **ASUS ZenWiFi BT10**。本项目基于 [ASUSWRT 3.0.0.6.102_39437](asuswrt/)，集成 AdGuard Home 和 Sing Box，内核默认使用 BBR 和 FQ。

**[下载 asus-2026.10 固件（.pkgtb，57.73 MiB）](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.10/BT10_3.0.0.6_102_39437-sb11410-asus-2026.10_nand_squashfs.pkgtb)** · [下载 SHA-256 校验文件](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.10/BT10_3.0.0.6_102_39437-sb11410-asus-2026.10_nand_squashfs.pkgtb.sha256) · [发布说明](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/asus-2026.10) · [软件验收报告](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.10/BT10-asus-2026.10-validation.md)

管理页完整版本为 `3.0.0.6.102_39437-sb11410-asus-2026.10`。[固件更新](docs/updates.md#华硕固件)需手动下载并上传，原厂在线检查、自动升级和安全升级已禁用。

## 刷机前必读

> [!WARNING]
> **先断开 WAN 网线，隔离访客和其他不可信设备。** 默认防火墙允许从 WAN 和访客网访问 AdGuard Home 的 HTTP 管理端口 `17300`，实际可达性还取决于上游网络和隔离策略。初始用户名和密码均为 `admin`，HTTP 会明文传输凭据。请在可信局域网内先[修改账号和密码](docs/network.md#adguard-home-管理入口)，限制外部访问后再联网。

- **无线兼容性尚未实机验证。** 本版只打包了 `6726b0` 无线固件，未包含原厂 39437 镜像另带的 `6717a0`。依赖无线回程且无法现场恢复的设备请暂缓升级。
- **先准备恢复方案。** 备份配置，保存[原厂固件](https://www.asus.com/supportonly/zenwifi%20bt10/helpdesk_bios/)，核对[固件空间](docs/updates.md#固件空间)。软件测试无法确认实机刷写、组网、硬件加速或紧急恢复结果。

## 无线回程与升级

**默认启用 Smart Haul 与双向自适应整形。** 请分别升级主路由和节点。节点调节发往上级的无线流量，主路由或中继节点调节发往直连子节点的流量。主路由可以继续使用 Adaptive QoS。回程控制器只接管能确认归属、没有其他出口策略的无线队列，支持经驱动确认的双链和三链 MLO。共享 AP、加速旁路或链路身份不明时可能不会整形。

**本版变化**　主路由和节点分别升级后，打开 [网络工具 → 无线诊断](docs/backhaul.md#一键采集并导出诊断)，选中节点，点 **一键采集并导出诊断**。默认先做 120 秒短测，再由两端各采三轮，将主路由下行、节点上行队列和无线逐链数据合并到一个 TXT 文件。无需 SSH。文件名含 `-partial` 时，请查看 `PEER` 和各轮缺测原因。**报告保留原始设备地址，请勿公开上传。**

**保留配置升级**　缺失的调度和整形开关补为开启，已有开关、固定信道和全局 QoS 继续保留。5/6 GHz 默认启用 APSD，DTIM 为 1。与旧默认完全相同的组合会[一次性迁移](docs/backhaul.md#接入侧变化)，即使当初是手动设置。从 `asus-2026.4` 升级时，若 Smart Haul 仍为只读，可在 **AiMesh → 选择节点 → 网络 → 无线回程监控** 中选择 **全局启用调度**。两项功能可分别关闭。见[生效条件和检查方法](docs/backhaul.md#默认配置与升级)。主路由和节点均可从 `asus-2026.9` 保留配置升级。尚无本版 BT10 实机吞吐、重传或时延对照数据。

**从 `asus-2026.2` 或更早版本升级**　本版沿用 `asus-2026.3` 的系统库，已修复 OpenSSL 在验证 PKCS#7 签名时的高危内存安全问题 [CVE-2026-45447](https://openssl-library.org/news/secadv/20260609.txt)，并回补同批四项 ASN.1 和 CMS 修复。版本标识仍为 `1.1.1t`。请通过管理页核对完整固件版本，或按[依赖核验](docs/testing.md#固件中的-openssl-修复)检查库文件。

本次更新需要刷写固件。单独更新 Sing Box 主程序、地区库或补强规则无法替换系统库。内置补强规则仍为修订 3，DB-IP 地区库仍为 2026 年 12 月版。从 `asus-2026.1` 升级的用户可查看[保留配置时的规则选择](docs/updates.md#地区与补强规则)。

## 安装与升级

1. 将本页的 `.pkgtb` 和 `.sha256` 下载到同一目录。在该目录下用 Linux 执行以下命令，只有结果为 `OK` 才继续。

   ```sh
   sha256sum -c BT10_3.0.0.6_102_39437-sb11410-asus-2026.10_nand_squashfs.pkgtb.sha256
   ```

2. 通过有线连接登录华硕后台，在 **系统管理 → 固件升级** 中上传 `.pkgtb`。校验文件和 GitHub 源码压缩包均不能用于刷机。
3. 首次初始化或恢复出厂后，主路由默认地址为 `192.168.123.1`。保留配置升级时先尝试原地址。登录后核对完整版本号、管理凭据和[网络设置](docs/network.md#出厂设置)。新配置默认每天按路由器当地时间 **05:00** 重启。

## 首次使用

**DNS 与广告过滤**　主路由由 AdGuard Home 独立提供 DNS，默认由华硕 dnsmasq 分配 DHCP 地址。管理入口在 **外部网络 (WAN) → 互联网连接 → DNS → AdGuard Home**。家长管理中已移除原厂 AdGuard 标签。AP 和 AiMesh 子节点不启动 AdGuard Home。首次启动和整机重启后，[默认过滤列表](docs/network.md#adguard-home-默认值)要等联网、校时并下载成功才生效。

**代理与远程回家**　在主路由打开 **VPN → Sing Box**。新配置默认关闭代理，联网校时后仍会自动安装主程序。后续升级需要手动确认。启用代理前请核对[接入范围](docs/sing-box/README.md#接入范围)，默认模式会同时启用透明代理和无需认证的手动代理端口。

## 按任务查阅

| 要做的事 | 操作指南 |
| --- | --- |
| 更改登录地址、配置 DHCP 或排查 DNS | [局域网与 DNS](docs/network.md) · [AiMesh 无线组网](docs/network.md#aimesh-无线组网) |
| 导入节点、设置中转或按地区选择出口 | [Sing Box 客户端](docs/sing-box/README.md) · [地区规则](docs/sing-box/README.md#地区规则) |
| 从外网访问家中设备、分享连接 | [远程回家与分享](docs/sing-box/sharing.md) |
| 查看更新条件、检查缓存和存储空间 | [更新与存储](docs/updates.md) · [正式版编号](docs/updates.md#固件版本号) |
| 构建、复核镜像或运行测试 | [构建与组件来源](docs/build.md) · [回归测试](docs/testing.md) |

[项目许可证](LICENSE) · [第三方许可](docs/build.md#许可证) · [IP Geolocation by DB-IP](https://db-ip.com/)
