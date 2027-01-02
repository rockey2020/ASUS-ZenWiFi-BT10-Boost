# 局域网与 DNS

[返回首页](../README.md) · [无线诊断](#无线诊断) · [代理接入与分流](sing-box/README.md) · [更新与存储](updates.md)

> [!WARNING]
> **首次使用前请断开 WAN 网线并隔离访客网络。** 主路由防火墙默认允许公网和访客网访问 AdGuard Home 的 HTTP 管理端口 `17300`。初始账号和密码均为 `admin`。请先在可信局域网内[更改登录凭据并限制访问](#adguard-home-管理入口)。

## 出厂设置

下表列出 BT10 主路由首次初始化或恢复出厂时的配置。保留配置升级时，请以管理页中已有的设置为准。向导、工作模式和当地无线法规都可能改变实际运行值。

| 项目 | 默认配置 |
| --- | --- |
| 系统管理 | 关闭 WAN 中断导页。实体 WPS 键控制 LED。定时重启默认关闭（`reboot_schedule_enable=0`，与华硕原厂一致）；从 `asus-2026.1` 至 `asus-2026.10` 保留配置升级不会自动改写已保存的定时重启开关，请按需在系统管理中确认。手动开启后要求已校时且开机超过 5 分钟 |
| 防火墙与日志 | 开启防火墙、DoS 防护、WAN Ping 响应及 IPv4 传入规则。运行时收敛 `console_loglevel <= 4`，对 12 条 `xt_LOG` 规则统一加限速（`5/sec`、`burst 10`、`log-level 6`），不篡改用户的 `fw_log_x` 设置 |
| 内核与队列 | Linux `4.19.294`（`#1 bt10-2026.22-p161`），开机默认启用 `bbr3`（异常回退 `bbr`），预置 `roccet` 与 `sch_cake`（不自动挂载），全局 `default_qdisc=fq`、`rps_cpus=0`、`netdev_max_backlog=4096`、原生 `txqlen=1000`，并自动应用 8 项低时延 TCP/Socket sysctl（见下方[低时延参数与 fwmark 位域](#低时延参数与-fwmark-位域)） |
| IPv6 和 WAN | IPv6 透传，开启 UPnP。BT10 快速设置向导选择 PPPoE 时不会强制改为 DHCPv6 |
| 网络监控 | 检测间隔 3 秒，失败阈值 2 次。DNS 查询 `dns.msftncsi.com`，Ping `8.8.8.8` |
| NAT 穿透 | 开启 PPTP、L2TP、IPsec、RTSP、H.323、SIP 穿透和 PPPoE 中继。FTP ALG 端口为 `2021` |
| 内部网络 | 开启静态路由列表和 DHCP 手动指定。初始路由和地址绑定列表为空 |
| 带宽管理 | 默认选用 Adaptive QoS（尚未同意使用条款）。与 Bandwidth Limiter（`0x07E0`）、Sing Box 原生 UDP 代理首跳（`0x00010000`）/ `wan_direct`（`0x00020000`）/ per-packet TPROXY（`0x00040000`，零 `ct->mark`）及回程自适应整形正交共存 |
| 无线回程 | 默认锁定纯净双链 `6G（320 MHz PSC）+ 5G（160 MHz）` MLO 回程（`wl_mlo_config="0 1 -1 -1"`），`2.4 GHz` 专供客户端/IoT，RE 内存态防影子 `wds2.0.1`；默认开启主路由 Smart Haul 与双端 `bt10-bhd` Mode B（均以标准 `nice 0` 运行）。见[默认配置与升级](backhaul.md#默认配置与升级) |
| 无线网络 | 启用 WPS。2.4 GHz 默认信道 11、20 MHz（首次组网有[例外](#aimesh-无线组网)）；5 GHz 与 6 GHz 自动选信道，带宽上限分别为 160 MHz 与 320 MHz（6 GHz 开启 PSC）。三频 `acsd2` 均锁定 `acs_boot_only=1`、`acs_ignore_txfail=1`、`acs_bgdfs_enab=0`。升级保留旧固定信道 |
| 无线接入 | 三频默认 `DTIM=1`、`frameburst=on`；6/5 GHz 默认 `ofdma=1`（仅 DL-OFDMA）、`mumimo=1`（经 TLS 1.3 自动同步至 RE）、`txbf=1`、`twt=0`、`wme_apsd=on`；2.4 GHz 默认 `ofdma=0`、`mumimo=0`、`wme_apsd=off`、`plcphdr=0`、`rateset=ofdm`。见[接入侧变化](backhaul.md#接入侧变化) |

> [!WARNING]
> IPv4 传入规则的初始列表为空，默认策略为 `ACCEPT`。到达该规则的 WAN 到 LAN 转发流量会被放行。若上级网络能直接路由到内网，请先在上级防火墙限制入站访问。UPnP 允许局域网程序申请端口映射，WAN Ping 响应会让外部网络更容易发现路由器。

### 低时延参数与 fwmark 位域

CAP 与 RE 双端在 `start_lan()` 中由 `bt10_tier0_tune_lowjitter()`（[rc/lan.c](../asuswrt/release/src/router/rc/lan.c)）写入 8 项低时延 TCP 与 Socket 缓冲参数，以 `4 MiB` 缓冲上限保护 Broadcom `67,108`-SKB BPM 池（**不覆写** `rmem_default`、`tcp_autocorking` 或 `tcp_fastopen`）：

| Sysctl 参数 | 运行值 | 作用 |
| --- | --- | --- |
| `net.ipv4.tcp_notsent_lowat` | `131072` | 限制 TCP 未发送队列滞留上限为 128 KiB，避免队头阻塞 |
| `net.ipv4.tcp_slow_start_after_idle` | `0` | 禁止连接短暂空闲后退回慢启动，稳定交互与长连接响应 |
| `net.ipv4.tcp_thin_linear_timeouts` | `1` | 对稀疏小流启用线性重传超时，加快丢包恢复 |
| `net.core.rmem_max` | `4194304` | 将 Socket 最大接收缓冲封顶于 4 MiB，兼顾高吞吐与 Broadcom BPM 池安全 |
| `net.core.wmem_max` | `4194304` | 将 Socket 最大发送缓冲封顶于 4 MiB |
| `net.ipv4.tcp_rmem` | `4096 131072 4194304` | 同步 TCP 接收窗口自动调优上限至 4 MiB |
| `net.ipv4.tcp_wmem` | `4096 65536 4194304` | 同步 TCP 发送窗口自动调优上限至 4 MiB |
| `net.ipv4.tcp_mtu_probing` | `1` | 检测到黑洞时自动开启路径 MTU 探测，避免代理隧道分片黑洞 |

主路由各子系统共享 32 位内核 `skb->mark`（`fwmark`）空间时严格采用正交位域划分；Sing Box **彻底不读写 `ct->mark`（零 `CONNMARK`）**，与 Trend Micro `tdts_udb.ko` 独占的 `ct->mark[31:3]` 及 `skb->mark[2:0]` 100% 正交零冲突：

| 位域 / 掩码 | 所属子系统与用途 |
| --- | --- |
| Bits `2:0`（`0x00000007`） | Adaptive QoS / 华硕 QoS 分类标记（含 `tdts_udb.ko`） |
| Bits `10:5`（`0x000007E0`） | Bandwidth Limiter（`BT10_QOS_LIM*` 私链） |
| Bit `16`（`0x00010000` / `65536`） | Sing Box `<tag>-udp` / `<via>-udp` 原生 UDP 首跳出站标记（`BT10_SB_QOS` `CLASSIFY 0:7` 送入 WAN `sch_fq` 内部优先队列；绝不对 TCP 承载首跳注入） |
| Bit `17`（`0x00020000`） | `wan_direct` 地区分流直连 DNS 解析出站标记（豁免本机 53 端口重定向） |
| Bit `18`（`0x00040000`） | Sing Box per-packet `TPROXY --tproxy-mark` 策略路由标记（仅写 `skb->mark`，路由表 `17890`，零 `CONNMARK`） |
| Bits `31:20`（`0xFFF00000`） | Multi-WAN 策略路由 |

## AiMesh 无线组网

**硬件微码范围**　本版仅打包 `6726b0` 无线固件，未包含同版本华硕原厂包中的 `6717a0`。在配备 `6726b0` 的双节点实体 BT10（CAP + RE）上已完成组网、双链 MLO 回程与重连验证；若节点属于未验证批次且无法现场有线恢复，请先确认恢复条件。

1. 在主路由完成设置向导。已配置好的主路由无需恢复出厂。
2. 将待加入的 BT10 放到主路由附近。若节点已有配置，先备份，再仅将该节点恢复出厂。等节点启动完成，保留在未初始化状态，跳过上网向导。
3. 在主路由打开 **AiMesh → 添加 AiMesh 节点**，搜索并选择该节点，无需按实体 WPS 键。
4. 确认节点在线后移至目标位置。在 **AiMesh → 选择节点 → 网络 → 无线回程监控** 查看摘要卡片，点击 **查看回程详情** 新版商业级三层无滚动条弹窗核对[双链 MLO 健康总览（`6G + 5G`，`assoc=0x03`）、逐链指标与底层 4-Tab 工程参数](backhaul.md#在管理页定位问题)，需要 120 秒同步短测时点右上角 **无线诊断导出** 跳转至无线诊断页。

未初始化且使用出厂无线设置的 BT10 会临时自动选择 2.4 GHz 信道，供组网服务扫描。完成无线路由器模式向导后，若仍使用默认 20 MHz 带宽且未指定信道，主路由恢复信道 11。首次设置中明确提交的「自动」或指定信道会保留。切换到独立 AP 模式时不会强制改回信道 11。

## 无线诊断

`asus-2027.1` 在 BT10 主路由的 **网络工具 → 无线诊断** 提供一键双端只读报告（标签位于 **Smart Connect 规则** 之后），也可从 AiMesh 的 **查看回程详情** 弹窗右上角直接带入当前节点（弹窗内已移除重复短测栏）。无需登录节点或手填地址。

- **双端条件**　主路由与目标 BT10 节点均升级到 `asus-2027.1`（或同协议版本），处于同一私有 IPv4 子网且 AiMesh 配对有效。节点在主网桥 `br0` 监听 TCP `47963`，通过 TLS 1.3 外部预共享密钥认证主路由后回传报告。
- **一键采集与容错**　用手机或电脑登录主路由，确认目标后点 **一键采集并导出诊断**。默认先做 120 秒接入与回程同步短测，再由两端各采三轮（约 2 分 10 秒）；取消勾选可快速采集。页面具备幂等启动重试与后台切回 `finalCheck` 机制，避免手机锁屏或切页误丢结果。报告保留原始 MAC、AID 等标识，请勿公开分享。
- **覆盖维度**　除双端无线身份、逐链 PHY/重试、120 秒短测（含 `ps_transition` 与 `ps_max_us`）与 `BHD`/`RE_BHD` 队列外，完整纳入 `KERNEL_TIER0`、`PKTFWD`、`RADIO_RT`、`ACS_RT`、`IRQ_CPUS`、`WLPID_RT`、`RT_THREAD`、`IFACE_RT`、`SOFTNET_DELTA`、`CLIENTS_DELTA` 与 `RE_STANDBY`。详见[双端报告字段与判读](backhaul.md#一键采集并导出诊断)。

## 登录地址与 DHCP

| 项目 | 主路由默认值 |
| --- | --- |
| 管理地址 | `192.168.123.1`，子网掩码 `255.255.255.0` |
| 华硕 DHCP 地址池 | `192.168.123.2` 至 `192.168.123.254` |
| DNS | 路由器本机的 AdGuard Home `v1.0.3`（Go `1.27.5` NEON GHASH；亲和 `0x5` 即 `CPU 0, 2`、`GOMAXPROCS=2`、`nice +2`、`GOMEMLIMIT=192MiB`、`RLIMIT_NOFILE=4096`）。华硕 dnsmasq 以 `port=0` 运行，继续分配地址 |

保留配置升级时请先尝试原管理地址。若无法访问，查看终端通过 DHCP 获得的默认网关。

要改地址，请在 **内部网络 (LAN) → 内网地址设置** 中输入与上级网络和 VPN 不冲突的地址，同步调整 DHCP 地址池。应用后重新连接，使用新地址登录，并核对固定 IP、DHCP 绑定、端口转发、VPN 和手动代理客户端中的路由器地址。

## AdGuard Home 管理入口

主路由的入口在 **外部网络 (WAN) → 互联网连接 → DNS**。AP 和 AiMesh 子节点不启动 AdGuard Home。家长管理页没有原厂 AdGuard 标签。

1. 断开 WAN 并隔离访客网络，在可信局域网内登录华硕管理页，优先使用 HTTPS。点 **修改账号和密码**，填写新账号和两次新密码，点 **保存**。该操作不会更改华硕管理员账号或 WAN 配置。凭据变更后 AdGuard Home 重启，旧会话失效，DNS 可能短暂停顿。
2. 等几秒，点 **AdGuard Home**。新窗口使用当前管理主机名和端口 `17300`，默认地址为 `http://192.168.123.1:17300/`。用新凭据登录，确认可查看过滤列表。
3. 联网前，在上级防火墙禁止不可信来源访问路由器的 TCP `17300`，覆盖 IPv4 和 IPv6。单独限制访客网络到该端口的访问。无法限制时，请保持相应网络断开。

> [!WARNING]
> 路由器自身对 TCP `17300` 的放行规则（`rc/firewall.c`）不限制来源接口，监听地址为 `0.0.0.0:17300`。外网能否实际到达还取决于上级 NAT、防火墙和运营商。即使华硕管理页使用 HTTPS，AdGuard Home 面板仍通过明文 HTTP 发送登录凭据和会话信息。改密不会关闭端口或加密连接。

账号限 1 至 32 个英文字母、数字、点、下划线或短横线。密码限 1 至 72 个 UTF-8 字节，不能全为空白或包含控制字符。

- **账号**　用户名和 bcrypt 密码哈希存放在 `/jffs/bt10-adguard/credentials`。若管理页提示无法读取凭据，先检查 JFFS，再点 **重设账号和密码**。
- **偏好与分阶段升级迁移**　同目录下的 `settings.yaml` 保存面板设置；从旧版升级时按 `bt10_dns_ver` 分阶段一次性迁移（`202620` 迁移直连 `upstream_mode: parallel`、`cache_optimistic: true` 与直连 ECS 默认值；`202625` 将精确旧出厂值 `cache_size: 4 MiB`、`upstream_timeout: 10s`、`cache_ttl_min/max: 0/0` 与 `querylog.interval: 7d` 升级至 `16 MiB`、`4s`、`0..86400s` 与 `24h`，严格保留用户手动修改项），且不会把运行期动态注入的瞬态 WAN ISP DNS 或代理模式 `load_balance` 固化覆盖直连配置。代理模式下 `bt10ClampProxyCacheTTL()` 将 `cache_ttl_max` 约束在 `[1, 86400]` 秒内（严格低于 `bt10_sb_pxdom4/6` 90,000 秒超时）。主文件损坏时自动隔离为 `settings.yaml.bad` 并回退 `settings.yaml.bak` 或默认设置。

## AdGuard Home 默认值

主路由统一处理主网和已启用访客网的 DNS。固件管理监听地址和端口，AdGuard Home 的 DHCP 服务关闭，不能为单独客户端指定上游。请在停用 Sing Box 客户端后修改直连上游。

- **过滤与异步秒级启动**　默认启用 anti-AD、HaGeZi PRO、AdGuard DNS Filter、OISD Small 和 Steven Black 五个订阅（总计约 70 万条过滤规则）。安全浏览、家长控制和安全搜索默认关闭。`asus-2027.1` 通过 `EnableFilters(true)` 将过滤规则编译迁至后台异步执行：冷/热重启在 `< 0.65s` 内优先绑定 `127.0.0.1:53` 对外应答，配合 `rc/bt10_adguard.c` 的真实 `:53` 套接字归属检测、`12s`（常规）/ `15s`（启用 `pxdom` ipset 时）单调时钟启动门限与 `watchdog` 3-tick 宽限，根除高规则数下热重启超时断网循环。
- **加载与更新**　固件只内置订阅信息，整机重启后 DNS 先行就绪，联网校时后下载已启用的列表。默认更新间隔 24 小时，仅重启服务会复用 `/var/run/adguardhome/data/filters/` 缓存；部分失败时保留已有规则并按最长 5 分钟间隔重试。
- **隐私与内存**　查询日志保留窗口为 `24h`（统计窗口为 `7d`），位于内存盘 `/var/run/adguardhome`，整机重启清空。
- **低延迟解析默认值**　[默认配置](../asuswrt/release/src/router/adguardhome/AdGuardHome.yaml)开启 `cache_size: 16777216`（`16 MiB`）、`cache_ttl_min: 0`、`cache_ttl_max: 86400`、`cache_optimistic: true`、`upstream_timeout: 4s`、直连 `upstream_mode: parallel`（多上游并行竞速，取最快有效应答）与直连 `edns_client_subnet`，不限制客户端查询速率，发送 DNSSEC 请求标志，未配置明文后备解析器。

在直连模式下，`rc/wan.c`（`bt10_sync_wan_dns_file()`）与 `rc/bt10_adguard.c` 会通过 `wan_dns.h` 严格校验当前 WAN 获取到的实时 ISP DNS（过滤回环/链路本地/非法地址），将其动态置于 `upstream_dns` 头部，与下表三组 DoH 在 `parallel` 模式下竞速解析：

| DoH 服务 | 上游地址 | 引导 DNS（IPv4） | 引导 DNS（IPv6） |
| --- | --- | --- | --- |
| Cloudflare | `https://dns.cloudflare.com/dns-query` | `1.1.1.1` | `2606:4700:4700::1111` |
| Google | `https://dns.google/dns-query` | `8.8.8.8` | `2001:4860:4860::8888` |
| OpenDNS | `https://doh.opendns.com/dns-query` | `208.67.222.222` | `2620:119:35::35` |

## 代理与 DNS

终端查询先经过 AdGuard Home 本机广告过滤；只有需要访问上游时，Sing Box 客户端的运行状态与分流模式才决定解析路径：

| 客户端状态与模式 | 上游解析路径与 ECS 策略 |
| --- | --- |
| 关闭，或仅启用回家服务端 | 使用直连配置：实时 WAN ISP DNS（动态前置）与上表三组 DoH 在 `parallel` 模式下竞速解析，默认开启乐观缓存与 ECS |
| 启用代理 · **全局代理** | AdGuard Home 以 `upstream_mode: load_balance` 经 `127.0.0.1:17891..17893` 访问上表三组 DoH（第 4 路 `127.0.0.1:17894` `family.adguard-dns.com` 仅用于可选家长控制/安全浏览）；当主节点或中转开启 `multiplex` 时，4 路本地 DoH 转发（`doh-0..3`）自动经剥离 `multiplex` 的专属 `proxy-dns` 出站（中转自身开启时同步生成 `relay-dns`），免受下载队头阻塞；强制禁用 ECS（`enabled: false`、`use_custom: false`），杜绝本机公网 IP 泄露 |
| 启用代理 · **地区分流** | 明确直连的自定义域名及设为直连的中国大陆域名（`dw-cn`）在 sing-box 内部通过 `wan_direct`（UDP:53，携带 `routing_mark=0x20000` 豁免防火墙本地 53 重定向）直连 WAN ISP DNS 解析，返回最优国内 CDN IP 并直接命中内核 `bt10_sb_direct4/6` ipset 硬件快转；配置自定义代理域名时，AdGuard Home（以轻量单集合 `IPSET_CMD_HEADER` 初始化零 `ENOBUFS`）在返回 DNS 响应前同步提取 `A`/`AAAA`、`HTTPS`/`SVCB` `ipv4hint`/`ipv6hint` 及非拦截 `dnsrewrite` IP 写入 `bt10_sb_pxdom4/6`（`hashsize 4096`、`maxelem 65536`、`timeout 90000`、`forceadd`），确保自定义代理域名 100% 走 `TPROXY` 零绕过且其余直连流量维持硬件快转；其余与代理域名经主节点 DoH 解析（当主节点或中转开启 `multiplex` 时自动走剥离 `multiplex` 的专属 `proxy-dns`，中转自身开启时同步生成 `relay-dns`；当主节点开启 `multiplex` 时同步为 `<tag>-udp` 配置独立封顶 `multiplex` 池，继承协议默认 `h2mux`、`max_connections=4, min_streams=1`）且强制禁用 ECS |
| 主节点、转发器或规则故障 | 上游查询可能失败或超时，不自动降级为明文直连；客户端未就绪时 AdGuard Home 暂停；若启用 `pxdom`（`bt10_sb_pxdom4/6`，含 `forceadd`）期间**首次**检测到 AdGuard Home 异常，即立即清零 `ipset_flags` 并 fail-closed 回退全量 `TPROXY`（零绕过窗口），随后在 AdGuard Home 恢复监听后按 `60s` / `300s` 最多自愈重试 2 次，连续第 3 次失败后通过 `/var/run/bt10-singbox/pxdom_degraded` 锁定熔断直至配置变更或停用代理；主动停用代理后恢复直连配置 |

**首次连接与恢复**　节点或中转使用域名时，启用瞬间通过当前直连路径解析并缓存结果，重启或恢复时优先复用。`bt10_adguard` 启动等待采用 `CLOCK_MONOTONIC` 与 `EINTR` 安全封装（12s/15s 门限 + 3-tick 宽限），`bt10_singbox` 启动等待对 `waitpid` 做 `EINTR` 封装并在稳态 `sb_ready()` 缓存采用 `CLOCK_MONOTONIC`，二者均通过 `rc_service` 状态检查与系统看门狗握手，切换或恢复期间 DHCP 持续可用。首跳节点不能使用端口 `53` 或 `853`。

## 网络覆盖范围

- **主网和访客网**　DHCP 下发各自网关的 IPv4 地址作为 DNS。启用 IPv6 通告时，RA 的 RDNSS 和 DHCPv6 选项 23 使用各接口的链路本地地址。动态租约中的主机名不会自动成为 DNS 记录。
- **华硕 VPN 服务端**　WireGuard、OpenVPN、PPTP 和 IPsec 有相应的 DNS 配置。更改网络或升级后，建议重新导出并导入客户端配置。透明代理适用范围见[代理接入](sing-box/README.md#接入范围)。
- **路由器本机与防火墙**　默认使用 `127.0.0.1`。主网、访客网及受管 VPN 的 TCP/UDP 53 查询重定向至本机，阻止直接转发到外部 53 和 853 端口；仅携带 `0x00020000` 标记的 `wan_direct` 直连解析与专属组 `45353`（AdGuard Home）放行出站。普通 WAN 入口不放行 DNS 查询。应用自带 DoH 或独立隧道可能绕过过滤。

## 排查问题

| 现象 | 处理方法 |
| --- | --- |
| 终端仍用旧 DNS 或无法解析 | 续租 DHCP 或重新连接，核对 DNS 地址，再查看 AdGuard Home 查询日志。严格私人 DNS 可能因 853 端口被阻断而失败 |
| 重启后广告突然增多 | 检查路由器时间、联网状态和订阅下载进度。整机重启会清空列表缓存，重新下载并在后台编译完成后过滤恢复 |
| 域名节点地址失效 | 在 **VPN → Sing Box** 点 **重启** 刷新节点地址。若原地址不可用，填写可用 IP，或停用代理待直连 DNS 恢复后再启用 |
| 提示无法读取节点配置，DNS 已暂停 | 点 **停用代理** 临时恢复直连，重启前检查 JFFS 与节点配置 |
| 首次联网时 DoH 证书校验失败 | 检查时间和 UDP 123。首次校时优先使用华硕 NTP 中的 IPv4 地址，留空或仅填域名时先用 `162.159.200.1` 与 `162.159.200.123` |
| 双 WAN 回切延迟 | 启用线路检测时，回切使用绑定候选接口的 IPv4 ICMP 探测（未填 Ping 目标时探测 `1.1.1.1`）；若线路屏蔽该地址，请配置该线路可达的 IPv4 目标 |
