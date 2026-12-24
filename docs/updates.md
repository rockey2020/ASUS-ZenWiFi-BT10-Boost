# 更新与存储

[返回首页](../README.md) · [构建说明](build.md) · [sing-box 客户端](sing-box/README.md)

## 华硕固件

**系统管理 → 固件升级** 保留版本信息和本地手动上传。以下功能在管理页和后台均已禁用。保留旧设置升级、完成初始化或重新同意华硕隐私政策也不会重新开启。

| 原厂功能 | 固件行为 |
|---|---|
| 自动固件升级 | 停止定时检查、在线下载、计划安装和原厂强制在线固件更新 |
| 安全升级 | 阻止华硕 AHS、ASD 的在线更新下载，保留本地服务 |
| 检查更新 | 关闭在线检查、测试版和在线回退入口，阻止相应 App 与 AiMesh 更新命令 |

**请定期查看[华硕安全公告](https://www.asus.com/content/asus-product-security-advisory/)**，手动评估兼容版本。上述渠道不再下发重要修复。本地上传仍需通过认证和原有镜像校验。各 AiMesh 节点遵循自己正在运行的固件策略。

紧急恢复、独立的 AiProtection DPI 特征库、VPN、网络地图、AdGuard Home 和 sing-box 更新机制保留。AdGuard Home 的[五个默认订阅](network.md#adguard-home-默认值)和自定义订阅均在校时后下载到内存，默认每 24 小时更新。

## 保留配置升级

- **升级前** 检查是否已有 HTTPS、SSH、OpenVPN TCP、AiCloud、AiDisk 或 IPTV 的 UDP 代理（udpxy）占用 TCP `17300`。主路由需为 AdGuard Home 留出这个端口。R38 的主路由会检查 AiCloud 和 AiDisk 的两个 WebDAV 端口。即使只选择 HTTP 或 HTTPS，也需确认两个端口均未占用 TCP 17300。请在升级前自行调整已保存的冲突设置。
- **升级后** 核对 Instant Guard 每位访客的局域网访问权限。R37 迁移时保留已有有效选择，缺少权限字段的旧记录默认补为禁止。若补齐后超过 4,095 字节，整张列表保留原样，请逐项核对。此前已被覆盖的选择无法自动找回。固件版本变化时，原厂逻辑还会启用 FTP TLS 和 WebDAV 登录锁定，并将锁定参数重设为 `webdav_lock_times=3`、`webdav_lock_interval=2`。请核对客户端连接和锁定设置。
- **确认版本** 上传由当前运行的固件处理。R37 起，本地手工升级须在镜像写入和下次启动槽位选择都成功后才报告成功。从旧版升级到 R38 仍使用旧版处理程序。重启后请在管理页确认版本，若仍显示旧版，请先检查日志和可用空间。设备拒绝写入或选槽时，软件无法保证下次启动的版本。

## 固件空间

[R38 正式版](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/r38) 的 NAND 镜像为 `BT10_3.0.0.6_102_39437-sb11411r38_Boost_nand_squashfs.pkgtb`，大小为 **60,676,708 字节（57.87 MiB）**。镜像保留 AdGuard Home、五个默认广告过滤订阅的配置和 sing-box 分流规则。过滤列表正文和 sing-box 主程序联网下载。

请核对文件名和 R38 的 SHA-256 摘要 `834fcebfa60eef43e106c3d708e2f691691520885d22456f6e07ce908e3c69df`。

升级前可用 `cat /proc/mtd` 和 `ubinfo -a` 只读核查设备。将 [R38 只读空间估算脚本](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/r38/check-r38-space.sh) 复制到路由器的 `/tmp` 目录，在路由器上运行以下命令。

```sh
sh /tmp/check-r38-space.sh
```

脚本读取 UBI 空闲块和现有卷大小，为新启动卷和根卷各多留 1 MiB 后估算余量。它假设可复用目标卷，分别列出保留不同槽位时的合计余量，不判断当前启动槽位。余量为负时，其绝对值为预计缺少的块数。坏块、卷预留、写入顺序和签名校验仍可能影响升级。**即使余量为正，也不能保证设备接受镜像或成功启动。请勿删除系统卷或绕过升级校验。**

### R34 历史估算

R34 的 NAND SquashFS 镜像大小为 **60,438,988 字节（57.64 MiB）**。下表仅适用于写入 R34，升级 R38 请使用上方的 R38 脚本。

256 MiB NAND 还要容纳引导、系统数据、JFFS、UBI 开销和旧固件。下表按默认卷、2 MiB 引导区、尾部 8 块、坏块预留、每个启动卷和根卷各多留 1 MiB，在三种块与页大小组合下估算。

| 保留的旧固件 | 写入 R34 后预计余量 |
| --- | --- |
| 原厂 39437 | 36.42–38.87 MiB |
| R14 | 10.66–12.84 MiB |
| R15 | 20.18–22.52 MiB |
| R16 至 R21 | 34.95–37.42 MiB |
| R22 或 R33 | 39.38–41.90 MiB |

如需回退，可用 [R34 只读空间估算脚本](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/r34/check-r34-space.sh) 核查，并提前了解 [R34 管理端口的访问范围](network.md#adguard-home-管理入口)。

## sing-box 主程序

| 操作 | 行为 |
| --- | --- |
| 首次安装 | R38 主路由没有可用缓存时，在联网并完成校时后自动下载 [v1.14.11](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-core/sing-box-1.14.11-linux-armv7.xz)，即使代理关闭也会下载。安装保留原开关。R34 初装版本为 v1.14.10。 |
| 后续升级 | 主路由校时后每 24 小时检查一次，即使代理关闭或管理页未打开也会检查。失败后 1 小时重试。打开 **VPN → Sing Box**，有新版时顶部会显示目标版本号。点 **升级**，核对当前和目标版本，点 **确认升级** 才会安装。点击版本号可查看进度、缓存状态或手动复查。下载器核对[清单](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-core/latest.json)、压缩包与程序的 SHA-256、架构、版本、功能和现有配置。试运行会重启正在使用的客户端和服务端，健康检查失败会尝试回退。 |
| 离线启动 | 从 `/jffs/bt10-singbox/` 解压已校验的缓存到内存。保留配置升级固件时，通过校验的 v1.14.10 缓存（R16 的 tar.gz 或后续的 XZ）仍可离线启动，联网后可手动升级。若提示仅内存运行，请释放空间再点 **重试缓存**。 |
| 下载失败 | 自动定期重试，也可点 **重新下载**。检查时钟和 CDN 可用性。若代理已启用但程序缺失，保持 DNS 保护，通过预设 IPv4 访问 CDN，仍验证 TLS 和摘要。预设地址失效也可能导致失败。主动停用代理可恢复直连 DoH。 |

**缓存空间。** 用 `df -k /jffs` 查看可用空间。首次缓存约 13.86 MiB 的 XZ 包需约 21.86 MiB 可用空间（含 8 MiB 余量）。新归档与两套更新后的地区、补强规则合计约 22.75 MiB，默认 JFFS 卷为 50 MiB。首次安装或升级要求至少 144 MiB 可用内存，离线恢复要求 112 MiB。等页面显示“已保存离线缓存”再重启，否则可能恢复旧版或需要重新下载。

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

路由器下载主程序和规则只访问 `cdn.jsdelivr.net`，校验 HTTPS 域名、证书、文件大小和摘要，拒绝重定向。首次安装的程序摘要固定在固件内。后续清单和文件来自同一 CDN，仍需信任发布分支和 CDN。同步和缓存刷新可能延迟。[规则发布脚本](../tools/publish-bt10-rules.py)分组同步，保留上期 DB-IP 和最近八个历史补强版本。

[IP Geolocation by DB-IP](https://db-ip.com/) · [主程序发布说明](../asuswrt/release/src/router/singbox/SOURCES.md)
