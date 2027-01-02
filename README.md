# ASUS ZenWiFi BT10 Boost

仅适用于 **ASUS ZenWiFi BT10**。本项目基于 [ASUSWRT 3.0.0.6.102_39437](asuswrt/)，采用 Linux `4.19.294` 零 kABI 161 补丁内核（`#1 bt10-2026.22-p161`）与 Tier 0 网络加速模块（默认 `bbr3`，预置 `roccet` 与 `sch_cake`，全局 `default_qdisc=fq`），默认锁定纯净双链 `6G + 5G` Wi-Fi 7 MLO 回程与 4 核硬隔离加权 CFS 调度，集成 ARMv7 NEON 加速的 AdGuard Home `v1.0.3` 与 **100% 零绕过低抖动 Sing Box 架构**。

**[下载 asus-2027.1 固件（.pkgtb，57.82 MiB）](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2027.1/BT10_3.0.0.6_102_39437-sb11413-asus-2027.1_nand_squashfs.pkgtb)** · [下载 SHA-256 校验文件](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2027.1/BT10_3.0.0.6_102_39437-sb11413-asus-2027.1_nand_squashfs.pkgtb.sha256) · [发布说明](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/asus-2027.1) · [软件与实机验收报告](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2027.1/BT10-asus-2027.1-validation.md)

管理页完整版本为 `3.0.0.6.102_39437-sb11413-asus-2027.1`（内核 `4.19.294` / `#1 bt10-2026.22-p161`），升级包大小 `60,633,904` 字节（`57.825 MiB`），SHA-256 为 `c52931323ff475250d602d3b42d425f8a388a28aa43bdda729ecd5848be4da62`。[固件更新](docs/updates.md#华硕固件)需手动下载并上传，原厂在线检查、自动升级和安全升级已禁用。

## 刷机前必读

> [!WARNING]
> **先断开 WAN 网线，隔离访客和其他不可信设备。** 默认防火墙允许从 WAN 和访客网访问 AdGuard Home 的 HTTP 管理端口 `17300`，实际可达性还取决于上游网络和隔离策略。初始用户名和密码均为 `admin`，HTTP 会明文传输凭据。请在可信局域网内先[修改账号和密码](docs/network.md#adguard-home-管理入口)，限制外部访问后再联网。

- **无线微码范围。** 本版仅打包 `6726b0` 无线固件，未包含原厂 39437 镜像另带的 `6717a0`。当前固件已在配备 `6726b0` 的双节点实体 BT10（CAP + RE）上完成刷写、配对、吞吐、低抖动与双端诊断验证；若设备属于未验证批次且无法现场有线恢复，请先确认恢复条件。
- **先准备恢复方案。** 备份现有配置，保存[原厂 39437 固件](https://www.asus.com/supportonly/zenwifi%20bt10/helpdesk_bios/)，核对[固件空间](docs/updates.md#固件空间)。
- **保留配置升级核对。** 从 `asus-2026.1` 至 `asus-2026.10` 保留配置升级时，`reboot_schedule_enable` 不会自动改写为关闭，请升级后在 **系统管理 → 系统设置** 按需核对定时重启开关。无线参数、MLO 回程拓扑、低时延网络参数与 AdGuard Home DNS 配置会在启动时自动收敛。

## 核心架构与特性

- **100% 零绕过 Sing Box 多出站隔离与 ARMv7 NEON 精简核心。** 主出站 `<tag>` 自动硬化 `multiplex`（未配置上限时补齐 `max_connections=4, min_streams=4`）；支持 UDP 的出站自动克隆 `<tag>-udp`（当主节点开启 `multiplex` 时配置独立封顶 `multiplex` 池，继承协议默认 `h2mux`、`max_connections=4, min_streams=1`，未开启则保持无 `multiplex`；外层 `<via>-udp` 剥离 `multiplex`，仅原生 UDP 首跳注入 `routing_mark=65536` 进 `CLASSIFY 0:7`）；当主节点或中转开启 `multiplex` 时，自动生成剥离 `multiplex` 的专属 `proxy-dns`（中转自身开启时同步生成 `relay-dns`）专供 4 路本地 DoH 转发（`doh-0..3`），将满载并发下载下未缓存 DoH 中位时延从 `2,965.6 ms` 压至 `92.8–99.0 ms`（`0` 超时）。`tproxy` 固定 `"udp_timeout": "60s"` 与 `udp_nat_max=1024`；`BT10_SB_TP` 彻底移除 `CONNMARK`（`ct->mark`），仅使用 per-packet `TPROXY --tproxy-mark 0x00040000/0x00040000`（与 Trend Micro `tdts_udb.ko` 100% 正交），`BT10_SB_OUT` 迁至 `mangle POSTROUTING -o br0` 且剔除 `bt10_sb_direct4/6` 源地址以避免直连 UDP 硬件流缓存 `CS4` 黏滞。核心安装器锚定 **`sing-box v1.14.13-bt10.1`**（Go `1.27.5` + 对齐无关 `vld1.8` `vmull.p8` ARMv7 NEON `ghash_arm.s` + 5-tag 精简编译，`.xz` `8,551,920 B`、ELF `38,404,220 B`，较官方 `v1.14.13` ARMv7 ELF `66,453,630 B` 缩减 `-42.2%`，实机复合满载零绕过代理吞吐 `+29.9%` 达 `118.33 Mbps`），同时支持 `latest-neon.json` 在线通道、WebUI 免 SSH 离线 `.xz` 上传及 `172 B` `core.asset` + `core.build` 跨版本回滚兼容。见[Sing Box 客户端](docs/sing-box/README.md#接入范围)。
- **4 核硬隔离与加权 CFS 调度。** CPU0 专责以太网与系统控制（0 个 Wi-Fi 中断），`6G`/`5G`/`2.4G` 无线中断分别隔离至 CPU1/2/3。客户端 `sing-box` 锁定亲和 `0xA`（仅 `CPU 1, 3`）、`GOMAXPROCS=2`、`SCHED_OTHER nice +2`、`RLIMIT_NOFILE=4096`、`GOGC=100`、`GOMEMLIMIT=256MiB`；回家服务端 `sing-box` 锁定 `0x8`（`CPU 3`）、`GOMAXPROCS=1`、`nice +2`、`GOMEMLIMIT=128MiB`；`AdGuardHome` 锁定正交核心 `0x5`（`CPU 0, 2`）、`GOMAXPROCS=2`、`nice +2`、`GOMEMLIMIT=192MiB`；`bt10-bhd` 与 `smarthaul` 恢复标准 `nice 0`。白名单内核/无线线程收敛为加权 CFS（`nice -15` 至 `-5`），配合 `rps_cpus=0`、`sched_rt_runtime_us=950000` 与 `netdev_max_backlog=4096`，在满载压测下保持控制核 CPU0 均值仅 `26.1%`、零 `RT throttling`。
- **零 kABI 内核加固与 Tier 0 网络加速。** 在保持 `4.19.294` `vermagic` 与原厂 136 个内核模块逐字节兼容的前提下，合入 161 条零 kABI 偏移补丁（150 条 LTS `4.19.295..325`、7 条 2025–2026 高危网络 CVE、2 条 `sch_fq` 修复与 CE 扩展、2 条拥塞控制接线，共覆盖 86 个 CVE），并通过 4 道 KABI/DWARF/FITS 验签门禁；构建阶段通过 `KERNEL_EPOCH=1798649393` 解耦使 6 节点 `boot.itb` 负载与全部 139 个 `.ko` 相对 `asus-2026.22..25` 保持 100% 逐字节 `0-diff`。开机默认启用 `tcp_bbr3.ko`（异常自动回退 `bbr`），预置 `tcp_roccet.ko` 与 `sch_cake.ko`（不自动挂载），全局 `default_qdisc=fq` 并配置 8 项低时延 TCP/Socket sysctl（`4 MiB` 缓冲上限保护 Broadcom `67,108`-SKB BPM 池，不覆写 `rmem_default`、`tcp_autocorking` 或 `tcp_fastopen`）。系统库沿用 OpenSSL [CVE-2026-45447](https://openssl-library.org/news/secadv/20260609.txt) 等五项安全回补（见[依赖核验](docs/testing.md#固件中的-openssl-修复)）。
- **AdGuard Home `v1.0.3` 异步规则加载与自定义代理域名硬件快转共存。** 固件内建 Go `1.27.5` NEON GHASH 版 AdGuard Home，默认 `16 MiB` 乐观缓存（`cache_ttl_min=0`、`cache_ttl_max=86400`）、`4s` 上游超时与 `24h` 查询日志；直连模式动态前置实时 WAN ISP DNS 与三组 DoH 在 `parallel` 模式竞速，代理模式对 3 路常规 DoH 上游启用 `load_balance`（当主节点或中转开启 `multiplex` 时，全部 4 路本地 DoH 转发自动经剥离 `multiplex` 的专属 `proxy-dns` 出站，中转自身开启时同步生成 `relay-dns`）且强制禁 ECS。采用 `EnableFilters(true)` 异步后台规则编译，冷/热重启在 `< 0.65s` 内优先绑定 `127.0.0.1:53`（~70 万条规则后台编译，实机连续 22 次热重启 `0` 次失败）。地区分流含自定义代理域名时，通过单集合 `IPSET_CMD_HEADER` 初始化与返回 DNS 响应前同步写入 `bt10_sb_pxdom4/6`（覆盖 `A`/`AAAA`、`HTTPS`/`SVCB` 提示及非拦截 `dnsrewrite`），实现自定义代理域名 100% 零绕过走 `TPROXY` 的同时，其余直连流量继续命中内核 `bt10_sb_direct4/6` 走 Crossbow 硬件线速快转。内置最新 **DB-IP `2027-01`**（250 地区）与分流补强**修订 11（指纹 `5c976569118b · 固件内置`）**。
- **纯净双链 `6G + 5G` Wi-Fi 7 MLO 回程、新版详情弹窗与全频段无线优化。** 默认锁定 `6 GHz（320 MHz PSC）+ 5 GHz（160 MHz）` 双链 MLO 回程（`wl_mlo_config="0 1 -1 -1"`），`2.4 GHz（20 MHz）` 专供客户端与 IoT，节点端内存态屏蔽影子非 MLO `wds2.0.1`（保留 `bt10_mlo_2g_bh=1` 三链逃生开关）。三频默认 `DTIM=1`、帧突发与 `acs_boot_only=1`；`6/5 GHz` 默认开启仅 DL-OFDMA、MU-MIMO（经 `br0:47963` TLS 1.3 PSK 自动同步至子节点）、TxBF 与 WMM APSD，关闭 TWT；`2.4 GHz` 默认关闭 OFDMA、MU-MIMO 与 APSD。AiMesh 页面提供商业级三层无滚动条「无线回程详情」弹窗（顶栏 + MLO 健康总览与 4 KPI + 并排频段卡片 + 底部可折叠 4-Tab 工程诊断抽屉，已移除重复 120 秒短测栏，保留一键跳转无线诊断）。见[无线回程](docs/backhaul.md)。
- **一键双端无线诊断。** 在主路由 [网络工具 → 无线诊断](docs/backhaul.md#一键采集并导出诊断) 选中在线节点即可执行 120 秒接入与回程同步短测及双端三轮只读采样（`br0:47963` TLS 1.3 PSK），单份 TXT 合并内核 Tier 0、中断/调度/接口、队列与逐链无线指标，无需 SSH。**报告保留原始设备地址，请勿公开上传。**

## 安装与升级

1. 将本页的 `.pkgtb` 和 `.sha256` 下载到同一目录，执行校验，仅结果为 `OK` 时继续：

   ```sh
   sha256sum -c BT10_3.0.0.6_102_39437-sb11413-asus-2027.1_nand_squashfs.pkgtb.sha256
   ```

2. **AiMesh 双节点严格按“先子节点 RE、后主路由 CAP”顺序升级：**
   - 先登录主路由，在 **AiMesh → 节点固件升级** 为所有子节点（RE）上传 `.pkgtb`，等待节点重启并确认已上线为 `asus-2027.1`。
   - 再通过有线连接在主路由 **系统管理 → 固件升级** 上传 `.pkgtb` 升级主路由（CAP）。

   > [!IMPORTANT]
   > 在华硕固件升级页或 AiMesh 节点上传页选择 `.pkgtb` 后，文件对话框确认一次即会**立即自动提交并开始上传**，切勿重复选择或点击。校验文件和 GitHub 源码压缩包均不能用于刷机。

3. 首次初始化或恢复出厂后，主路由默认地址为 `192.168.123.1`。保留配置升级时先尝试原地址。登录后强制刷新管理页，核对完整版本号、管理凭据、定时重启开关与[网络设置](docs/network.md#出厂设置)。

## 首次使用

**DNS 与广告过滤**　主路由由 AdGuard Home `v1.0.3` 独立提供 DNS，默认由华硕 dnsmasq 分配 DHCP 地址。管理入口在 **外部网络 (WAN) → 互联网连接 → DNS → AdGuard Home**，家长管理中已移除原厂 AdGuard 标签。AP 和 AiMesh 子节点不启动 AdGuard Home。直连模式下会自动接入实时 WAN ISP DNS 与 DoH 竞速，首次启动和整机重启后，[五组默认过滤列表](docs/network.md#adguard-home-默认值)需等联网校时并下载完成后在后台异步编译生效。

**代理与远程回家**　在主路由打开 **VPN → Sing Box**。新配置默认关闭代理，联网校时后自动安装主程序（支持 `latest-neon.json` 通道与 WebUI 免 SSH 离线上传 `sing-box-1.14.13-bt10.1-linux-armv7.xz`），后续升级需手动确认。内置 **DB-IP `2027-01`** 地区库与补强规则**修订 11（`5c976569118b · 固件内置`）**。启用代理前请核对[接入范围](docs/sing-box/README.md#接入范围)，默认模式会同时启用透明代理和无需认证的手动代理端口。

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
