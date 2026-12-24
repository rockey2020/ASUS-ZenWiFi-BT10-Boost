# 更新与存储

[返回首页](../README.md) · [构建说明](build.md) · [sing-box 客户端](sing-box/README.md)

## 固件版本号

正式版使用 `asus-年份.序号`，每年从 1 开始，只有发布新的正式版时才递增。测试构建和重复打包不占用序号。例如，2026 年第二个正式版为 `asus-2026.2`，2027 年首个正式版为 `asus-2027.1`。

原 `r2026.1` 更名为 `asus-2026.1`，仍计为 2026 年第一个正式版。华硕基础版本保持 `3.0.0.6.102_39437`。下载后请使用同一发布页的校验文件，旧版校验值不适用于新镜像。

## 华硕固件

**系统管理 → 固件升级** 保留版本信息和本地手动上传。以下功能在管理页和后台均已禁用。保留旧设置升级、完成初始化或重新同意华硕隐私政策也不会重新开启。

| 原厂功能 | 固件行为 |
|---|---|
| 自动固件升级 | 停止定时检查、在线下载、计划安装和原厂强制在线固件更新 |
| 安全升级 | 阻止华硕 AHS、ASD 的在线更新下载，保留本地服务 |
| 检查更新 | 关闭在线检查、测试版和在线回退入口，阻止相应 App 与 AiMesh 更新命令 |

**请定期查看[华硕安全公告](https://www.asus.com/content/asus-product-security-advisory/)**，手动评估兼容版本。上述渠道不再下发重要修复。本地上传仍需通过认证和原有镜像校验。各 AiMesh 节点遵循自己正在运行的固件策略。

紧急恢复、独立的 AiProtection DPI 特征库、VPN、网络地图、AdGuard Home 和 sing-box 更新机制保留。AdGuard Home 的[五个默认订阅](network.md#adguard-home-默认值)和自定义订阅均在校时后下载到内存，默认每 24 小时更新。

## 固件空间

asus-2026.1 的 NAND SquashFS 升级包为 **60,410,808 字节（57.61 MiB）**。刷机前请核对设备实际分区和余量。镜像保留 AdGuard Home、五个默认广告过滤订阅的配置和 sing-box 分流规则。过滤列表正文和 sing-box 主程序联网下载。

256 MiB NAND 还要容纳引导、系统数据、JFFS、UBI 开销和旧固件。下表仅供参考，按 R32 镜像（60,422,604 字节，57.62 MiB）、默认卷、2 MiB 引导区、尾部 8 块、坏块预留、每个启动卷和根卷各多留 1 MiB，在三种块与页大小组合下估算。

| 保留的旧固件 | 写入 R32 后预计余量 |
| --- | --- |
| 原厂 39437 | 36.42–38.87 MiB |
| R14 | 10.66–12.84 MiB |
| R15 | 20.18–22.52 MiB |
| R16 至 R21 | 34.95–37.42 MiB |
| R22、R29、R30 或 R31 | 39.38–41.90 MiB |

实际余量受分区、坏块、卷预留和写入顺序影响。可用 `cat /proc/mtd` 和 `ubinfo -a` 只读核查。**估算不能保证设备接受镜像或成功启动。请勿删除系统卷或绕过升级校验。**

## sing-box 主程序

| 操作 | 行为 |
| --- | --- |
| 首次安装 | 主路由联网并完成校时后读取并校验 [bt10-core/latest.json](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-core/latest.json)，自动安装清单中的最新 Linux ARMv7 稳定版。代理关闭时也会安装，开关状态保持不变。若清单不可用或校验失败，主路由会稍后重试，不会改装旧版。 |
| 后续升级 | 主路由校时后每 24 小时检查一次，即使代理关闭或管理页未打开也会检查。失败后 1 小时重试。打开 **VPN → Sing Box**，有新版时顶部会显示目标版本号。点 **升级**，核对当前和目标版本，点 **确认升级** 才会安装。点击版本号可查看进度、缓存状态或手动复查。下载器核对[清单](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-core/latest.json)、压缩包与程序的 SHA-256、架构、版本、功能和现有配置。试运行会重启正在使用的客户端和服务端，健康检查失败会尝试回退。 |
| 离线启动 | 优先校验并解压 `/jffs/bt10-singbox/` 中的缓存到内存。若缓存包缺失或损坏，但本地版本和校验记录仍有效，联网后会重新下载原版本。若提示仅内存运行，请释放空间再点 **重试缓存**。 |
| 下载失败 | 自动定期重试，也可点 **重新下载**。检查时钟和 CDN 可用性。若代理已启用但程序缺失，主路由保持 DNS 保护，通过预设 IPv4 访问 CDN 获取所需的清单和程序包，仍验证 TLS 和摘要。预设地址失效也可能导致失败。主动停用代理可恢复直连 DoH。 |

**缓存空间。** 用 `df -k /jffs` 查看可用空间。首次缓存需在清单的 `size`（XZ 包字节数）之外预留 8 MiB。例如，13.87 MiB 的包需约 21.87 MiB 可用空间，与两套更新后的地区、补强规则合计占用约 22.76 MiB。默认 JFFS 卷为 50 MiB。首次安装或升级要求至少 144 MiB 可用内存，离线恢复要求 112 MiB。等页面显示“已保存离线缓存”再重启，否则可能恢复旧版或需要重新下载。

## 地区与补强规则

**VPN → Sing Box → 流量策略 → 规则库 → 检查更新** 一次检查全部来源。DB-IP 和补强规则分组显示结果，单组失败保留该组旧数据，检查不保存草稿或切换节点。

地区分流运行且已校时时，首次满足条件立即检查，此后每 24 小时检查。全局代理或停用服务时不自动下载。内置 250 份地区规则和 4 份补强规则，主程序安装后即可离线使用。

- **[DB-IP 月度清单](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-rules/dbip.json)** 按 UTC 月份判断。当月已安装只在本地核对。更新时只接受当月清单，另按上游 SHA-1 核验解压的 CSV。在内存盘转换后分批执行 `sing-box check`。`/jffs/bt10-singbox/geo-a` 和 `geo-b` 两套轮换，每套约 4 MiB。
- **[DustinWin 与 Loyalsoldier 清单](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-rules/feeds.json)** 只下载摘要不同的文件。四份 SRS 通过格式验证和 `sing-box check` 后整组切换，保存在 `/jffs/bt10-singbox/feeds-a` 和 `feeds-b`。内容相同只更新版本记录，重复检查同一版本不写闪存。

两组写入备用目录前各要求至少 8 MiB 可用空间。请勿手工编辑库文件。当前地区库损坏时回退到内置库。地区分流下切换规则会重启 sing-box，连接可能暂时中断。重启路由器保留已更新的库，清空上次检查时间和临时状态。

## 仓库同步

GitHub Actions 每天检查上游，按北京时间计划执行。**仓库发布新版不会触发路由器自动升级主程序。**

| 时间 | 发布任务 | 分支 |
| --- | --- | --- |
| 11:27 | [校验并压缩 sing-box 稳定版](../.github/workflows/bt10-core.yml) | [bt10-core](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/tree/bt10-core) |
| 16:41 | [核验 DB-IP 覆盖范围、DustinWin 摘要和 Loyalsoldier 文件标识](../.github/workflows/bt10-rules.yml) | [bt10-rules](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/tree/bt10-rules) |

路由器下载主程序和规则只访问 `cdn.jsdelivr.net`，校验 HTTPS 域名、证书、文件大小和摘要，拒绝重定向。固件拒绝低于 v1.14.10 的主程序，并内置该版本的压缩包和程序摘要。更高版本的两项摘要均来自清单，首次安装和后续升级都需信任发布分支和 CDN。同步和缓存刷新可能延迟。[规则发布脚本](../tools/publish-bt10-rules.py)分组同步，保留上期 DB-IP 和最近八个历史补强版本。

[IP Geolocation by DB-IP](https://db-ip.com/) · [主程序发布说明](../asuswrt/release/src/router/singbox/SOURCES.md)
