# 更新与存储

[返回首页](../README.md) · [局域网与 DNS](network.md) · [Sing Box 客户端](sing-box/README.md) · [构建说明](build.md)

| 要更新的内容 | 何时检查 | 如何安装 |
| --- | --- | --- |
| [BT10 固件](#华硕固件) | 自行查看 [GitHub Releases](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases) | 核对校验值后手动上传 |
| [AdGuard Home 过滤列表](network.md#adguard-home-默认值) | 主路由联网、校时后下载已启用的订阅，默认每 24 小时更新 | 自动加载到内存，整机重启后重新下载 |
| [Sing Box 主程序](#sing-box-主程序) | 主路由完成校时后检查，即使代理关闭也会执行 | 首次自动安装，已有版本升级需确认 |
| [地区与补强规则](#地区与补强规则) | 地区分流运行且已校时时自动检查，也可手动检查 | 通过校验后按组切换 |

## 华硕固件

**系统管理 → 固件升级** 保留版本信息和本地上传。请按[安装与升级](../README.md#安装与升级)操作。本地上传仍需登录并通过镜像校验。AiMesh 中的每台设备按自身固件的策略处理更新。

`asus-2026.8` 更新[无线回程](backhaul.md)，保留 `asus-2026.3` 的 OpenSSL 安全修复。保留配置升级时，原有的 5/6 GHz 信道不会自动重写。主路由和节点都升级后，检查[双向整形状态](backhaul.md#查看与停用)。从 `asus-2026.7` 升级无需恢复出厂。升级后请在直连终端上核对 AP 端 APSD 的驱动读值，再对照主路由和节点两侧的实际队列覆盖。保留已保存的 Smart Haul 和整形开关，缺失时默认开启。可在 AiMesh 按节点查看下行出口证据，在节点上核对上行。5/6 GHz 旧默认接入组合会迁移为 APSD 开、DTIM 1，符合条件的自动信道参数也会迁移。迁移前请记录自定义参数，详见[接入侧变化](backhaul.md#接入侧变化)。若仍运行 `asus-2026.2` 或更早的固件，请下载新版完整升级包。升级并重启后，在管理页核对版本号末尾为 `asus-2026.8`。Sing Box 和 AdGuard Home 的独立更新不会替换这份库。

本版禁用原厂在线检查、测试版与在线回退入口，停止定时下载、计划安装和强制在线升级，拦截对应的 App 和 AiMesh 更新命令。AHS、ASD 的在线安全更新下载也已禁用。请定期查看[华硕安全公告](https://www.asus.com/content/asus-product-security-advisory/)并评估是否需要手动升级。上述限制不影响独立的 AiProtection DPI 特征库更新。

## 固件空间

`asus-2026.8` 的 NAND SquashFS 升级包为 **60,492,728 字节（57.69 MiB）**。设备能否写入还取决于分区布局、当前卷、预留空间和 NAND 坏块。已启用终端访问时，可用以下只读命令核对。

| 命令 | 查看内容 |
| --- | --- |
| `cat /proc/mtd` | 闪存分区和擦除块大小 |
| `ubinfo -a` | UBI 设备、已有卷、可用与预留块 |
| `df -k /jffs` | 用户数据分区剩余空间，用于主程序缓存和规则库 |

**不能用 JFFS 余量判断能否刷机。** 如升级校验失败，请停止操作，切勿删除系统卷或绕过校验。

## Sing Box 主程序

固件内置管理页、安装器和规则，主程序需单独下载。`sb11410` 标识构建基线，实际运行版本请在 **VPN → Sing Box** 查看。

1. **首次安装。** 没有有效的本地版本记录时，安装器联网读取 [ARMv7 稳定版清单](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-core/latest.json)。清单或程序包校验失败时会重试，安装不会打开代理。
2. **检查与升级。** 正常运行并完成校时后，主路由约每 24 小时检查一次。点击版本号可查看缓存状态或点 **检查版本**。有新版时点 **升级**，核对目标版本后点 **确认升级**。安装器重新核对清单，检查程序和现有配置，再试运行新版。正在使用的客户端和服务端会重启，健康检查失败时会尝试回退。
3. **重启恢复。** 优先从 `/jffs/bt10-singbox/` 校验并解压缓存，无需联网。若缓存缺失或损坏，仍有有效版本记录时会联网重新下载同一版本。

| 页面提示或现象 | 处理方法 |
| --- | --- |
| 首次下载失败 | 检查系统时间和 jsDelivr 连通性，点 **重新下载**。已启用代理但主程序缺失时，DNS 上游会暂停，安装器会尝试通过预设 IPv4 地址连接 CDN 并校验 TLS。必要时可主动停用代理，让 [DoH 恢复直连](network.md#代理与-dns)。 |
| 检查版本或升级失败 | 在主程序面板点 **检查版本**。确认当前版本和可用版本后，如仍有新版提示，再点 **升级**。 |
| 仅内存运行 | 检查 JFFS 余量，腾出空间后点 **重试缓存**。等页面显示「已保存离线缓存」再重启，否则可能恢复旧版本或需要联网下载。 |
| 可用内存不足 | 查看 `/proc/meminfo` 的 `MemAvailable`。下载并安装或升级前至少需要 144 MiB，从缓存恢复需要 112 MiB，已安装程序单独重试缓存需要 48 MiB。 |

首次写入离线缓存时，JFFS 可用空间至少要达到清单中 `size` 的字节数再加 **8 MiB**。更新已有缓存时，安装器可在满足条件时回收旧缓存空间。请勿手动替换程序或校验记录。

## 地区与补强规则

固件内置 **250 份 DB-IP 地区规则**和 **4 份补强规则**，安装好主程序后即可使用。地区分流运行、路由器校时且日期有效时，两组规则分别按 24 小时间隔检查。全局代理或停用客户端时不自动检查。重启会清空临时检查记录，保留已安装的规则。

**保留配置升级到 `asus-2026.8` 后**，路由器会比较 JFFS 记录与[内置补强规则](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/blob/asus-2026.8/asuswrt/release/src/router/singbox/feeds/feeds.json)的修订号。内置版本为修订 3。DB-IP 地区库按月份独立判断，本版内置 2026 年 12 月的数据。

| JFFS 上保留的补强规则记录 | 升级后使用的规则 |
| --- | --- |
| 修订号为 3 或更低 | 使用固件内置规则，无需手动清空 JFFS |
| 修订号高于 3，校验通过 | 沿用较新记录指向的规则 |
| 记录缺失或校验失败 | 使用固件内置规则 |

规则库页面在 **DustinWin · Loyalsoldier** 旁显示内容指纹和来源。本版内置规则显示为 `70029a5da8a5 · 固件内置`。更新时如果只提高修订号，四份文件的内容相同，指纹也会保持不变。

安装主程序后，即使停用客户端或使用全局代理，也可在 **VPN → Sing Box → 流量策略 → 规则库** 点 **检查更新**，查看两组检查结果。操作不会保存策略草稿或切换主节点。某组失败时继续使用该组原有规则。正在运行的地区分流切换规则后会重启客户端，现有连接可能中断。

| 规则 | 何时下载与切换 |
| --- | --- |
| [DB-IP 地区库](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-rules/dbip.json) | 按 UTC 月份判断。当月已安装时只做本地检查。更新时只接受当月数据，校验压缩包和 CSV 后转换为地区规则，分批执行 `sing-box check`。 |
| [DustinWin 与 Loyalsoldier 补强规则](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-rules/feeds.json) | 按清单修订号和摘要比较，只下载有变化的文件。四份 SRS 作为一组校验并切换。修订号升高但内容相同时只更新版本记录。 |

两组规则都保存在 `/jffs/bt10-singbox/` 下，地区库在 `geo-a` 和 `geo-b` 间轮换，补强规则在 `feeds-a` 和 `feeds-b` 间轮换。每组写入备用目录前都要求至少 8 MiB 可用空间。已安装的规则未通过完整性检查时可回退到内置规则。

## 仓库同步

GitHub Actions 按下表计划检查上游。任务可能排队或失败，CDN 刷新也可能延迟。两组规则分别校验，一组失败时另一组仍可发布。点击运行记录可查看每次检查结果。有写权限的维护者可在原仓库的 Actions 页面选择工作流，在 `main` 分支用 **Run workflow** 手动运行。

| 计划时间（北京时间） | 发布分支 | 运行记录 |
| --- | --- | --- |
| 每天 11:27 | [bt10-core](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/tree/bt10-core) | [主程序同步](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/actions/workflows/bt10-core.yml) |
| 每天 16:41 | [main 内置规则](../asuswrt/release/src/router/singbox/) 和 [bt10-rules](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/tree/bt10-rules) | [规则同步](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/actions/workflows/bt10-rules.yml) |

补强规则同步使用 GitHub Actions 自动签发的令牌查询 DustinWin 和 Loyalsoldier 的 GitHub API，避免共用匿名请求额度。遇到限流时，脚本会按 GitHub 的提示在时限内重试。路由器无需配置令牌。

定时和手动运行都会检查 `main` 与 `bt10-rules`。即使上游内容未变，也会补齐落后的内置规则。每组规则通过校验后，工作流把两个分支的改动一次性推送。若远端分支已变化，推送会中止，避免覆盖其他提交。没有改动时不创建提交。

- [内置地区库](../asuswrt/release/src/router/singbox/geo/snapshot.json)记录 DB-IP 月份和源文件摘要。换月时从同一份 CSV 生成 250 份 SRS，逐一核对 IPv4、IPv6 地址范围。
- [内置补强清单](../asuswrt/release/src/router/singbox/feeds/feeds.json)与发布分支共用修订号。四份 SRS 直接取自发布数据，并由配套源文件重新编译比对。

工作流从 jsDelivr 核对每组已通过检查的文件大小、SHA-256 和清单。清单滞后时请求刷新缓存，再从路由器使用的原地址验证。若 CDN 验证失败，任务会报错，GitHub 上的提交保留。再次运行会重新校验。

**已发布的固件包保持原样。** 新同步的内置规则会进入此后从 `main` 构建的固件。已刷机的路由器可按上面的[规则库更新步骤](#地区与补强规则)获取在线版本。

主程序和分流规则从 `cdn.jsdelivr.net` 下载，校验 HTTPS 证书、文件大小和摘要，拒绝重定向。主程序最低版本为 v1.14.10，固件内置该版本的 XZ 包大小、包和程序的 SHA-256。更高版本的校验值来自同一发布渠道的清单，需信任发布分支和 CDN。详情见[主程序来源与校验](../asuswrt/release/src/router/singbox/SOURCES.md)。

## 固件版本号

正式版标签为 `asus-年份.序号`。`asus` 固定，按 UTC 年份从 1 开始，只在发布正式版时递增。草稿、预发布版、测试构建和重复打包不占用序号。管理页显示华硕基础版本、构建后缀和正式版标签，例如 `3.0.0.6.102_39437-sb11410-asus-2026.8`。维护者可按[构建说明](build.md#正式版编号)查询下一个序号。

[IP Geolocation by DB-IP](https://db-ip.com/)
