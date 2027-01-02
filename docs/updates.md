# 更新与存储

[返回首页](../README.md) · [局域网与 DNS](network.md) · [Sing Box 客户端](sing-box/README.md) · [构建说明](build.md)

| 要更新的内容 | 何时检查 | 如何安装 |
| --- | --- | --- |
| [BT10 固件](#华硕固件) | 自行查看 [GitHub Releases](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases) | 核对校验值后手动上传 |
| [AdGuard Home 过滤列表](network.md#adguard-home-默认值) | 主路由联网、校时后下载已启用的订阅，默认每 24 小时更新 | 自动加载到内存并在后台异步编译，整机重启后重新下载 |
| [Sing Box 主程序](#sing-box-主程序) | 主路由完成校时后检查，即使代理关闭也会执行 | 首次自动安装，已有版本升级需确认；支持 WebUI 离线上传 `.xz` |
| [地区与补强规则](#地区与补强规则) | 地区分流运行且已校时时自动检查，也可手动检查 | 通过校验后按组切换 |

## 华硕固件

**系统管理 → 固件升级** 保留版本信息和本地上传。请按[安装与升级](../README.md#安装与升级)操作。本地上传仍需登录并通过镜像校验。AiMesh 中的每台设备按自身固件的策略处理更新。

### AiMesh 双节点升级规范

升级 AiMesh 组网设备时，必须严格遵循以下顺序：

1. **先升级全部子节点（RE）。** 在主路由 **AiMesh → 节点固件升级** 中选择目标子节点上传 `.pkgtb`。
   > [!IMPORTANT]
   > 节点上传页与主路由固件升级页均绑定选文件后立即提交（`onchange='submitForm();'`）。文件对话框选定 `.pkgtb` 一次即会**立即开始上传并刷机**，请勿重复选择或重复点击。
2. **确认子节点上线新版本。** 等待子节点重启并重新加入 AiMesh，在管理页核对子节点版本已变为 `3.0.0.6.102_39437-sb11413-asus-2027.1`。
3. **再升级主路由（CAP）。** 通过有线连接在主路由 **系统管理 → 固件升级** 上传 `.pkgtb`（同样选定一次即自动上传）。主路由重启完成后强制刷新管理页，核对两端版本与回程状态。

### 保留配置升级的自动收敛与核对项

保留配置升级到 `asus-2027.1` 时，系统会自动执行以下收敛，同时保留用户的固定信道、自定义 QoS 开关、已有 Sing Box 节点与规则及已保存的 Smart Haul / 回程整形开关（缺失时默认开启）：

- **100% 零绕过 Sing Box 多出站隔离与 4 核硬隔离**：升级后启用或重载代理时自动为主出站硬化 `multiplex`（未配置上限时补齐 `max_connections=4, min_streams=4`）、为支持 UDP 的代理节点生成 `<tag>-udp`（当主节点开启 `multiplex` 时配置独立封顶 `multiplex` 池，继承协议默认 `h2mux`、`max_connections=4, min_streams=1`，未开启则保持无 `multiplex`；外层 `<via>-udp` 剥离 `multiplex`，仅原生 UDP 首跳注入 `routing_mark=65536`）、当主节点或中转开启 `multiplex` 时自动生成剥离 `multiplex` 的专属 `proxy-dns`（中转自身开启时同步生成 `relay-dns`）供 4 路本地 DoH 转发使用，并设 `tproxy` `udp_timeout="60s"` 与 `udp_nat_max=1024`。防火墙自动切换为零 `CONNMARK` 的 `BT10_SB_TP`、`mangle POSTROUTING -o br0` 的 `BT10_SB_OUT`（排除 `bt10_sb_direct4/6` 源地址）并自动清理旧版 `OUTPUT` 残留跳转，无需重新导入节点。客户端 `sing-box` 切换为 `0xA`（`CPU 1, 3`）、`GOMAXPROCS=2`、`nice +2`、`RLIMIT_NOFILE=4096`、`GOGC=100`、`GOMEMLIMIT=256MiB`，回家服务端固定 `0x8`（`CPU 3`）、`GOMAXPROCS=1`、`nice +2`、`GOMEMLIMIT=128MiB`。
- **低时延内核参数与守护进程调度**：CAP 与 RE 启动时由 `bt10_tier0_tune_lowjitter()` 自动写入 8 项低时延 TCP/Socket sysctl（`4 MiB` 缓冲上限，不覆写 `rmem_default`、`tcp_autocorking` 或 `tcp_fastopen`）；`bt10-bhd` 与 `smarthaul` 恢复标准 `nice 0`；`AdGuardHome` 绑定至正交核心 `0x5`（`CPU 0, 2`）、`GOMAXPROCS=2`、`nice +2`、`GOMEMLIMIT=192MiB`、`RLIMIT_NOFILE=4096`。
- **AdGuard Home 分阶段配置迁移与动态代理域名拦截**：通过 `bt10_dns_ver=202620 -> 202625` 一次性将未手动修改的旧出厂默认值升级至 `16 MiB` 缓存、`0..86400s` TTL、`4s` 上游超时与 `24h` 查询日志，代理模式自动切换 `load_balance` 并启用后台异步 `EnableFilters(true)` 规则编译；地区分流配置自定义代理域名时自动启用 `bt10_sb_pxdom4/6` 同步拦截。
- **MLO 回程拓扑与新版详情弹窗**：默认自动将旧三链收敛为 `6G + 5G` 纯净双链（`wl_mlo_config="0 1 -1 -1"`，除非已主动设置 `bt10_mlo_2g_bh=1`），并在 RE 内存态屏蔽 2.4 GHz 影子 `wds2.0.1`；AiMesh 详情弹窗自动升级为商业级三层无滚动条界面（已移除重复 120 秒短测栏）。
- **全频段无线配置**：通过 `bt10_wireless_profile="2026.20"` 一次性收敛三频 `DTIM=1`、帧突发、6/5 GHz DL-OFDMA + MU-MIMO（自动同步至 RE）+ TxBF + APSD、2.4 GHz 兼容参数及全频段 `acs_boot_only=1`；收敛完成后不再覆写后续手动调整。
- **内核 Tier 0**：开机由 `bt10_init_tier0_net()` 自动加载 `tcp_bbr3.ko`、`tcp_roccet.ko`、`sch_cake.ko` 并将默认拥塞控制切至 `bbr3`（异常自动回退 `bbr`）。
- **需手动核对项**：从 `asus-2026.1` 至 `asus-2026.10` 保留配置升级时，`reboot_schedule_enable` 不会自动改回关闭，请在 **系统管理 → 系统设置** 确认定时重启状态。

本版保留 `asus-2026.3` 的 [OpenSSL 安全修复](testing.md#固件中的-openssl-修复) 并沿用 `asus-2026.22` 合入的 161 条 Linux `4.19.294` 零 kABI 安全补丁。单独更新 Sing Box 主程序或规则库不会替换内核与系统库。

本版禁用原厂在线检查、测试版与在线回退入口，停止定时下载、计划安装和强制在线升级，拦截对应的 App 和 AiMesh 更新命令。AHS、ASD 的在线安全更新下载也已禁用。请定期查看[华硕安全公告](https://www.asus.com/content/asus-product-security-advisory/)并评估是否需要手动升级。上述限制不影响独立的 AiProtection DPI 特征库更新。

## 固件空间

`asus-2027.1` 的 NAND SquashFS 升级包为 **60,633,904 字节（57.82 MiB / 57.825 MiB）**，低于 64 MiB（`67,108,864` 字节，`CMS_IMAGE_MAX_ALLOC_LEN`）硬上限并保留 **6,474,960 字节（6.18 MiB）** 安全裕量（构建门禁强制要求余量 `>= 5.5 MiB` 且低于 `58.5 MiB` / `61,341,696` 字节安全警戒线，当前余量 `707,792` 字节）。设备能否写入还取决于分区布局、当前卷、预留空间和 NAND 坏块。已启用终端访问时，可用以下只读命令核对：

| 命令 | 查看内容 |
| --- | --- |
| `cat /proc/mtd` | 闪存分区和擦除块大小 |
| `ubinfo -a` | UBI 设备、已有卷、可用与预留块 |
| `df -k /jffs` | 用户数据分区剩余空间，用于主程序缓存和规则库 |

**不能用 JFFS 余量判断能否刷机。** 如升级校验失败，请停止操作，切勿删除系统卷或绕过校验。

## Sing Box 主程序

固件内置管理页、安装器和规则，主程序需单独下载或通过 WebUI 离线上传。版本号中的 `sb11413` 标识当前 NEON 锚定基线（`v1.14.13-bt10.1`），实际运行版本与构建号请在 **VPN → Sing Box** 查看。

### ARMv7 NEON 精简核心与密码学锚点

为消除 ARMv7 软实现 GHASH 带来的 CPU 瓶颈，[singbox/core/fetch.h](../asuswrt/release/src/router/singbox/core/fetch.h) 与 [singbox/core/state.h](../asuswrt/release/src/router/singbox/core/state.h) 密码学锚定了基于 Go `1.27.5` + 对齐无关 `vld1.8` `vmull.p8` ARMv7 NEON `ghash_arm.s` 补丁（[tools/patches/go_armv7_neon_ghash.patch](../tools/patches/go_armv7_neon_ghash.patch)）与 5-tag 精简编译（`with_quic,with_utls,http2legacy,badlinkname,tfogo_checklinkname0`）构建的 **`sing-box v1.14.13-bt10.1`**，同时保留旧版离线缓存恢复锚点以确保跨版本升级与回滚兼容：

| 常量组 / 通道 | 版本与构建号 | 归档大小 | 归档 SHA-256 | 解压后 ELF SHA-256 | 用途 |
| --- | --- | ---: | --- | --- | --- |
| `CORE_BASE_*`（NEON 锚点） | `1.14.13`（`CORE_BASE_BUILD=1`） | `8,551,920 B`（`.xz`） | `14b4b9b4a8a78660f5a2ba0f093e6aafee24e84daa9ad4806f826d329b7947ff` | `d1e9ae9fa2b69a71e9db1ad224b26583b2bce71120c47d38d6293bc086f648fa`（ELF `38,404,220 B`，较官方 `v1.14.13` ARMv7 ELF `66,453,630 B` 缩减 `-42.2%`） | NEON 在线通道最低基线与 WebUI 离线上传免联网锚定激活 |
| `CORE_LEGACY_*`（`<= 2026.24` 兼容） | `1.14.10`（`build=0`） | `14,543,980 B`（`.xz`） | `6987de7ebdf2335cd495ab0cab81695978e94297f3719a112f7beecf40562d6d` | `661a57d858cfd91d46ab56d03ff9454e1d42fea0706697fd217fbbc80c0d6165` | 保留配置升级离线恢复旧版 `.xz` 缓存（永不将 NEON `build >= 1` 降级回 `build=0`） |
| `CORE_R16_*`（R16 兼容） | `1.14.10`（`build=0`） | `23,966,696 B`（`.tar.gz`） | `5f33cc0f630952d4440ab578e52155c58db344dfaaae1375c91af99ae8f40f4f` | `661a57d858cfd91d46ab56d03ff9454e1d42fea0706697fd217fbbc80c0d6165` | 兼容早期 R16 固件遗留 `/jffs/bt10-singbox/core.tar.gz` 离线恢复 |

### 在线更新、WebUI 离线上传与回滚兼容

1. **双通道在线安装与升级。** 没有有效本地记录时，安装器（`bt10-core`）联网优先读取 [NEON 稳定版清单（`latest-neon.json`，7 字段含 `build`）](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-core/latest-neon.json) 并下载 `sing-box-<version>-bt10.<build>-linux-armv7.xz`；仅在 `latest-neon.json` 返回干净 HTTP `404` 时回退读取 [传统清单（`latest.json`，6 字段）](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-core/latest.json)，且绝不将运行中的 NEON 版本（`build >= 1`）降级回传统 `build=0`。正常运行并完成校时后，主路由约每 24 小时检查一次；点版本号可查看缓存状态或 **检查版本**，有新版时须手动 **确认升级**，安装器校验清单、ELF 头、标签与现行配置后试运行，失败时自动回退。
2. **WebUI 免 SSH 离线 `.xz` 上传（`POST /singbox.cgi?action=core_upload`）。** 在 **VPN → Sing Box** 主程序面板可直接上传本地 `sing-box-1.14.13-bt10.1-linux-armv7.xz`（上限 `20 MiB`，需管理员登录会话与防 CSRF 请求头）。安装器以 fail-closed 零信任策略校验上传文件：仅当 `(size, sha256)` 逐字节匹配固件内置锚点 `CORE_BASE_*` 或经 HTTPS CA 验证的 `CORE_LATEST` 清单且不低于当前运行 `(version, build)` 时才允许解压试运行并持久化，任何 1-bit 篡改、任意第三方二进制或降级上传均返回校验拒绝（`C_VERIFY`）。
3. **跨版本回滚兼容的旁路元数据（`172 B` `core.asset` + `core.build`）。** `/jffs/bt10-singbox/core.asset` 严格维持原有 `172 B` ARM32 `struct core_asset_v1` 布局，NEON 构建号写入旁路文件 `/jffs/bt10-singbox/core.build`（格式 `<64位sha256> <build>\n`），既满足 NEON `(version, build)` 精确版本比较，又确保刷回旧版固件时不会因结构体长度变化而破坏既有元数据。
4. **重启恢复。** 重启时优先从 `/jffs/bt10-singbox/core.xz` 离线校验并解压恢复，无需联网或校时。若缓存缺失或损坏但版本记录有效，校时后会联网重新下载同一版本。

| 页面提示或现象 | 处理方法 |
| --- | --- |
| 首次下载失败 | 检查系统时间和 jsDelivr 连通性，点 **重新下载**，或直接在主程序面板离线上传 `sing-box-1.14.13-bt10.1-linux-armv7.xz`。已启用代理但主程序缺失时，DNS 上游会暂停，安装器会尝试通过预设 IPv4 地址连接 CDN 并校验 TLS。必要时可主动停用代理，让 [DoH 恢复直连](network.md#代理与-dns)。 |
| 检查版本或升级失败 | 在主程序面板点 **检查版本**。确认当前版本和可用版本后，如仍有新版提示，再点 **升级**。 |
| 仅内存运行 | 检查 JFFS 余量，腾出空间后点 **重试缓存**。等页面显示「已保存离线缓存」再重启，否则可能恢复旧版本或需要联网下载。 |
| 可用内存不足 | 查看 `/proc/meminfo` 的 `MemAvailable`。下载/上传安装或升级前至少需要 144 MiB，从缓存恢复需要 112 MiB，已安装程序单独重试缓存需要 48 MiB。 |

首次写入离线缓存时，JFFS 可用空间至少要达到清单中 `size` 的字节数再加 **8 MiB**。更新已有缓存时，安装器可在满足条件时回收旧缓存空间。请勿手动替换程序或校验记录。

## 地区与补强规则

固件内置 **250 份 DB-IP 地区规则**和 **4 份补强规则**，安装好主程序后即可使用。地区分流运行、路由器校时且日期有效时，两组规则分别按 24 小时间隔检查。全局代理或停用客户端时不自动检查。重启会清空临时检查记录，保留已安装的规则。

**保留配置升级到 `asus-2027.1` 后**，路由器会比较 JFFS 记录与[内置补强规则](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/blob/asus-2027.1/asuswrt/release/src/router/singbox/feeds/feeds.json)的修订号以及[内置 DB-IP 快照](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/blob/asus-2027.1/asuswrt/release/src/router/singbox/geo/snapshot.json)的月份。本版内置补强规则修订 **11**（`FEEDS_BUILTIN=11`）与 **DB-IP `2027-01`**（`GEO_BUILTIN=202701`）：

| JFFS 上保留的补强规则记录 | 升级后使用的规则 |
| --- | --- |
| 修订号为 11 或更低（含旧版修订 9 / 10） | 自动接管为固件内置修订 11 规则，无需手动清空 JFFS |
| 修订号高于 11，校验通过 | 沿用较新记录指向的规则 |
| 记录缺失或校验失败 | 使用固件内置规则 |

规则库页面在 **DustinWin · Loyalsoldier** 旁显示内容指纹和来源。本版内置规则显示为 **`5c976569118b · 固件内置`**，DB-IP 地区库显示为 **`2027-01 · 固件内置`**。更新时如果只提高修订号，四份文件的内容相同，指纹也会保持不变。

安装主程序后，即使停用客户端或使用全局代理，也可在 **VPN → Sing Box → 流量策略 → 规则库** 点 **检查更新**，查看两组检查结果。操作不会保存策略草稿或切换主节点。某组失败时继续使用该组原有规则。正在运行的地区分流切换规则后会重启客户端，现有连接可能中断。

| 规则 | 何时下载与切换 |
| --- | --- |
| [DB-IP 地区库](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-rules/dbip.json) | 按 UTC 月份判断。当月已安装时只做本地检查。更新时只接受当月数据，校验压缩包和 CSV 后转换为地区规则，分批执行 `sing-box check`。 |
| [DustinWin 与 Loyalsoldier 补强规则](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-rules/feeds.json) | 按清单修订号和摘要比较，只下载有变化的文件。四份 SRS 作为一组校验并切换。修订号升高但内容相同时只更新版本记录。 |

两组规则都保存在 `/jffs/bt10-singbox/` 下，地区库在 `geo-a` 和 `geo-b` 间轮换，补强规则在 `feeds-a` 和 `feeds-b` 间轮换。每组写入备用目录前都要求至少 8 MiB 可用空间。已安装的规则未通过完整性检查时可回退到内置规则。

## 仓库同步

GitHub Actions 按下表计划检查上游。任务可能排队或失败，CDN 刷新也可能延迟。两组规则分别校验，一组失败时另一组仍可发布。有写权限的维护者可在原仓库的 Actions 页面选择工作流，在 `main` 分支用 **Run workflow** 手动运行。

| 计划时间（北京时间） | 发布分支 | 运行记录 |
| --- | --- | --- |
| 每天 11:27 | [bt10-core](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/tree/bt10-core)（同步发布 `latest.json` 与 NEON `latest-neon.json` 双通道，以及配套 `go-1.27.5-armv7-neon-ghash.patch` 与上游源码归档 `sing-box-1.14.13.tar.gz`） | [主程序同步](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/actions/workflows/bt10-core.yml) |
| 每天 16:41 | [main 内置规则](../asuswrt/release/src/router/singbox/) 和 [bt10-rules](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/tree/bt10-rules) | [规则同步](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/actions/workflows/bt10-rules.yml) |

补强规则同步使用 GitHub Actions 自动签发的令牌查询上游 API，路由器无需配置令牌。定时和手动运行都会同步 `main` 与 `bt10-rules`，并从 jsDelivr 核对文件大小、SHA-256 与清单。

**已发布的固件包保持原样。** 新同步的内置规则会进入此后从 `main` 构建的固件；已刷机的路由器可按上方的[规则库更新步骤](#地区与补强规则)在线升级。

主程序和分流规则从 `cdn.jsdelivr.net` 下载，校验 HTTPS 证书、文件大小和摘要，拒绝重定向。本版 NEON 主程序锚定基线为 `v1.14.13-bt10.1`，`bt10-core` 分支同步发布配套 `go-1.27.5-armv7-neon-ghash.patch`（对应仓内 [tools/patches/go_armv7_neon_ghash.patch](../tools/patches/go_armv7_neon_ghash.patch)）与上游源码归档 `sing-box-1.14.13.tar.gz` 以满足完整可复现与 GPLv3+ 合规（传统离线恢复兼容基线 `v1.14.10`；另见 [singbox/SOURCES.md](../asuswrt/release/src/router/singbox/SOURCES.md)，该文件为历史 `<= asus-2026.24` 传统 `v1.14.10` / `latest.json` 归档说明，现行 `v1.14.13-bt10.1` 双通道契约以本节为准）。

## 固件版本号

正式版标签为 `asus-年份.序号`。`asus` 固定，按 UTC 年份从 1 开始，只在发布正式版时递增。草稿、预发布版、测试构建和重复打包不占用序号。管理页显示华硕基础版本、构建后缀和正式版标签，例如 `3.0.0.6.102_39437-sb11413-asus-2027.1`。维护者可按[构建说明](build.md#正式版编号)查询下一个序号。

[IP Geolocation by DB-IP](https://db-ip.com/)
