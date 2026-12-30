# ASUS ZenWiFi BT10 Boost

仅适用于 **ASUS ZenWiFi BT10**。本项目基于 [ASUSWRT 3.0.0.6.102_39437](asuswrt/)，采用 Linux `4.19.294` 零 kABI 161 补丁内核（`#1 bt10-2026.22-p161`）与 Tier 0 网络加速模块（默认 `bbr3`，预置 `roccet` 与 `sch_cake`，全局 `default_qdisc=fq`），默认锁定纯净双链 `6G + 5G` Wi-Fi 7 MLO 回程与 4 核加权 CFS 调度，集成 AdGuard Home `v1.0.3` 与 **100% 零绕过低抖动 Sing Box 架构**。

**[下载 asus-2026.23 固件（.pkgtb，57.86 MiB）](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.23/BT10_3.0.0.6_102_39437-sb11410-asus-2026.23_nand_squashfs.pkgtb)** · [下载 SHA-256 校验文件](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.23/BT10_3.0.0.6_102_39437-sb11410-asus-2026.23_nand_squashfs.pkgtb.sha256) · [发布说明](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/asus-2026.23) · [软件与实机验收报告](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.23/BT10-asus-2026.23-validation.md)

管理页完整版本为 `3.0.0.6.102_39437-sb11410-asus-2026.23`（内核 `4.19.294` / `#1 bt10-2026.22-p161`），升级包大小 `60,674,864` 字节，SHA-256 为 `0e8e058c37935b33c2d657cf3948f7346fcc8f0a6e85b04641add946376c7a9f`。[固件更新](docs/updates.md#华硕固件)需手动下载并上传，原厂在线检查、自动升级和安全升级已禁用。

## 刷机前必读

> [!WARNING]
> **先断开 WAN 网线，隔离访客和其他不可信设备。** 默认防火墙允许从 WAN 和访客网访问 AdGuard Home 的 HTTP 管理端口 `17300`，实际可达性还取决于上游网络和隔离策略。初始用户名和密码均为 `admin`，HTTP 会明文传输凭据。请在可信局域网内先[修改账号和密码](docs/network.md#adguard-home-管理入口)，限制外部访问后再联网。

- **无线微码范围。** 本版仅打包 `6726b0` 无线固件，未包含原厂 39437 镜像另带的 `6717a0`。当前固件已在配备 `6726b0` 的双节点实体 BT10（CAP + RE）上完成刷写、配对、吞吐、低抖动与双端诊断验证；若设备属于未验证批次且无法现场有线恢复，请先确认恢复条件。
- **先准备恢复方案。** 备份现有配置，保存[原厂 39437 固件](https://www.asus.com/supportonly/zenwifi%20bt10/helpdesk_bios/)，核对[固件空间](docs/updates.md#固件空间)。
- **保留配置升级核对。** 从 `asus-2026.1` 至 `asus-2026.10` 保留配置升级时，`reboot_schedule_enable` 不会自动改写为关闭，请升级后在 **系统管理 → 系统设置** 按需核对定时重启开关。无线参数、MLO 回程拓扑、低时延网络参数与 AdGuard Home DNS 配置会在启动时自动收敛。

## 核心架构与特性

- **100% 零绕过 Sing Box 低抖动架构。** 支持 UDP 的代理出站自动以同服务器、同凭据克隆剥离 `multiplex` 的 `<tag>-udp`（链式代理同步克隆 `<via>-udp`）并在首跳打 `routing_mark=65536`（`0x00010000`），将非 `443` 实时 UDP 独立转发而 TCP 与 UDP `443`（QUIC）留在 `<tag>`，**100% 代理流量仍经同一节点转发，零 `direct` 绕过、零 `invert:true`**。配合 `tproxy` `"udp_timeout": "3m"`、100 ms 精准嗅探（仅 TCP `http`/`tls` 与 UDP `443` `quic`）、`BT10_SB_TP` `CONNMARK`（`0x00040000`）快路径、`BT10_SB_QOS`（WAN `sch_fq` `0:7` 优先队列）与 `BT10_SB_OUT`（无线下行 `DSCP CS4` → WMM `AC_VI`），客户端 `sing-box` 以 `SCHED_OTHER nice -10`、CPU 亲和 `0xB`（CPU0/1/3）、`GOMAXPROCS=3`、`GOGC=200`、`GOMEMLIMIT=192MiB`、`RLIMIT_NOFILE=16384` 运行，实机稳态 UDP `P95 - P50` 降低 **`-85.8%`**。见[Sing Box 客户端](docs/sing-box/README.md#接入范围)。
- **零 kABI 内核加固与 Tier 0 网络加速。** 在保持 `4.19.294` `vermagic` 与原厂 136 个内核模块逐字节兼容的前提下，合入 161 条零 kABI 偏移补丁（150 条 LTS `4.19.295..325`、7 条 2025–2026 高危网络 CVE、2 条 `sch_fq` 修复与 CE 扩展、2 条拥塞控制接线，共覆盖 86 个 CVE），并通过 4 道 KABI/DWARF/FITS 验签门禁；构建阶段通过 `KERNEL_EPOCH` 解耦使 6 节点 `boot.itb` 负载与全部 139 个 `.ko` 相对 `asus-2026.22` 保持 100% 逐字节 `0-diff`。开机默认启用 `tcp_bbr3.ko`（异常自动回退 `bbr`），预置 `tcp_roccet.ko` 与 `sch_cake.ko`（不自动挂载），全局 `default_qdisc=fq` 并配置 7 项低时延 TCP/Socket sysctl。系统库沿用 OpenSSL [CVE-2026-45447](https://openssl-library.org/news/secadv/20260609.txt) 等五项安全回补（见[依赖核验](docs/testing.md#固件中的-openssl-修复)）。
- **纯净双链 `6G + 5G` Wi-Fi 7 MLO 回程与双向自适应整形。** 默认锁定 `6 GHz（320 MHz PSC）+ 5 GHz（160 MHz）` 双链 MLO 回程（`wl_mlo_config="0 1 -1 -1"`），`2.4 GHz（20 MHz）` 专供客户端与 IoT，节点端内存态屏蔽影子非 MLO `wds2.0.1`（保留 `bt10_mlo_2g_bh=1` 三链逃生开关）。默认启用主路由 Smart Haul 与双端 `bt10-bhd` Mode B 双向自适应整形（均降级为 `nice +5`，空闲智能退避且稳态 `bh_accel_heal()` 节流 `>= 30s`）；AiMesh 页面提供“查看回程详情”独立弹窗。见[无线回程](docs/backhaul.md)。
- **全频段低延迟无线优化与节点自动同步。** 三频默认 `DTIM=1`、开启帧突发并锁定 `acs_boot_only=1`（消除运行期离线扫描抖动）；`6/5 GHz` 默认开启仅 DL-OFDMA、MU-MIMO（经 `br0:47963` TLS 1.3 PSK 自动同步至子节点）、TxBF 与 WMM APSD，关闭 TWT；`2.4 GHz` 默认关闭 OFDMA、MU-MIMO 与 APSD 以保障 IoT 兼容。见[接入侧变化](docs/backhaul.md#接入侧变化)。
- **4 核无冲突亲和与加权 CFS 调度。** CPU0 专责以太网与系统控制（0 个 Wi-Fi 中断），`6G`/`5G`/`2.4G` 无线中断分别隔离至 CPU1/2/3；白名单关键线程与核心守护进程统一收敛为加权 `SCHED_OTHER` CFS（`nice -15` 至 `-5`，含客户端 `sing-box` `nice -10`；后台轮询守护 `bt10-bhd` / `smarthaul` `nice +5`），配合 `rps_cpus=0`、`sched_rt_runtime_us=950000` 与 `netdev_max_backlog=4096`，消除高负载 RT 限流。
- **AdGuard Home `v1.0.3` × Sing Box × Adaptive QoS 四态共存。** 直连模式动态前置实时 WAN ISP DNS 与三组 DoH 在 `parallel` 模式竞速并开启乐观缓存，`AdGuardHome` 以 `GOMAXPROCS=2`、`GOMEMLIMIT=192MiB` 运行；地区分流模式通过 `.srs -> ipset` 实现直连流量内核旁路与 `wan_direct`（`routing_mark=0x20000`）直连解析，代理域名经主节点 DoH 且强制禁用 ECS；TPROXY 正交标记位 `0x00040000`、`proxy-udp` `0x00010000`、`wan_direct` `0x00020000` 与 Adaptive QoS（bit 0..2）/ Bandwidth Limiter（`0x07E0`）正交共存。内置 DB-IP `2026-12`（250 地区）与补强规则**修订 9（指纹 `822bcc51424c`）**。
- **一键双端无线诊断。** 在主路由 [网络工具 → 无线诊断](docs/backhaul.md#一键采集并导出诊断) 选中在线节点即可执行 120 秒接入与回程同步短测及双端三轮只读采样（`br0:47963` TLS 1.3 PSK），单份 TXT 合并内核 Tier 0、中断/调度/接口、队列与逐链无线指标，无需 SSH。**报告保留原始设备地址，请勿公开上传。**

## 安装与升级

1. 将本页的 `.pkgtb` 和 `.sha256` 下载到同一目录，执行校验，仅结果为 `OK` 时继续：

   ```sh
   sha256sum -c BT10_3.0.0.6_102_39437-sb11410-asus-2026.23_nand_squashfs.pkgtb.sha256
   ```

2. **AiMesh 双节点严格按“先子节点 RE、后主路由 CAP”顺序升级：**
   - 先登录主路由，在 **AiMesh → 节点固件升级** 为所有子节点（RE）上传 `.pkgtb`，等待节点重启并确认已上线为 `asus-2026.23`。
   - 再通过有线连接在主路由 **系统管理 → 固件升级** 上传 `.pkgtb` 升级主路由（CAP）。

   > [!IMPORTANT]
   > 在华硕固件升级页或 AiMesh 节点上传页选择 `.pkgtb` 后，文件对话框确认一次即会**立即自动提交并开始上传**，切勿重复选择或点击。校验文件和 GitHub 源码压缩包均不能用于刷机。

3. 首次初始化或恢复出厂后，主路由默认地址为 `192.168.123.1`。保留配置升级时先尝试原地址。登录后强制刷新管理页，核对完整版本号、管理凭据、定时重启开关与[网络设置](docs/network.md#出厂设置)。

## 首次使用

**DNS 与广告过滤**　主路由由 AdGuard Home `v1.0.3` 独立提供 DNS，默认由华硕 dnsmasq 分配 DHCP 地址。管理入口在 **外部网络 (WAN) → 互联网连接 → DNS → AdGuard Home**，家长管理中已移除原厂 AdGuard 标签。AP 和 AiMesh 子节点不启动 AdGuard Home。直连模式下会自动接入实时 WAN ISP DNS 与 DoH 竞速，首次启动和整机重启后，[五组默认过滤列表](docs/network.md#adguard-home-默认值)需等联网校时并下载完成后生效。

**代理与远程回家**　在主路由打开 **VPN → Sing Box**。新配置默认关闭代理，联网校时后自动安装主程序，后续升级需手动确认。内置 DB-IP `2026-12` 地区库与补强规则**修订 9（`822bcc51424c · 固件内置`）**。启用代理前请核对[接入范围](docs/sing-box/README.md#接入范围)，默认模式会同时启用透明代理和无需认证的手动代理端口。

## 按任务查阅

| 要做的事 | 操作指南 |
| --- | --- |
| 更改登录地址、配置 DHCP、防火墙或排查 DNS | [局域网与 DNS](docs/network.md) · [AiMesh 无线组网](docs/network.md#aimesh-无线组网) |
| 查看 MLO 双链回程、无线参数、4 核调度或导出诊断 | [BT10 无线回程](docs/backhaul.md) · [一键采集并导出诊断](docs/backhaul.md#一键采集并导出诊断) |
| 导入节点、配置地区分流或了解零绕过低抖动代理 | [Sing Box 客户端](docs/sing-box/README.md) · [地区规则](docs/sing-box/README.md#地区规则) |
| 从外网访问家中设备、分享连接 | [远程回家与分享](docs/sing-box/sharing.md) |
| 核对双节点升级规范、固件空间与规则同步 | [更新与存储](docs/updates.md) · [正式版编号](docs/updates.md#固件版本号) |
| 使用 Docker 快速构建、了解 161 补丁内核或运行测试 | [构建与组件来源](docs/build.md) · [回归测试](docs/testing.md) |

[项目许可证](LICENSE) · [第三方许可](docs/build.md#许可证) · [IP Geolocation by DB-IP](https://db-ip.com/)
