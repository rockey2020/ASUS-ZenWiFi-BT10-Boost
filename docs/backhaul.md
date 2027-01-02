# BT10 无线回程

[返回首页](../README.md) · [AiMesh 无线组网](network.md#aimesh-无线组网) · [导出无线诊断](#一键采集并导出诊断) · [现场实验手册](../tools/backhaul/README.md) · [软件回归](testing.md)

## 默认配置与升级

`asus-2027.1` 默认锁定 **纯净双链 `6 GHz（320 MHz PSC）+ 5 GHz（160 MHz）` Wi-Fi 7 MLO 回程**，并默认开启两个独立回程开关：主路由的 `smarthaul_enable=1` 控制 MLO 业务调度，每台设备上的 `bt10_bh_qos=1` 控制本机无线回程发送队列的双向自适应整形。旧键 `smart_haul_enable` 不决定调度状态。

- **双链 MLO 与防影子 `wds2.0.1`。** [MLO 机型配置](../asuswrt/release/src/router/shared/wlif_utils_ax.c)默认将 BT10 设为 `wl_mlo_config="0 1 -1 -1"`（`wl0` 6 GHz + `wl1` 5 GHz 专跑 MLO 回程，`mlo_bh_band=18`、`mld0_numlinks=2`），`wl2` 2.4 GHz（20 MHz）专供客户端与 IoT，不参与 MLO 回程。保留配置升级时，`bt10_converge_mlo_config()` 自动将旧三链 `"0 1 2 -1"` 收敛为双链并清理 `wl2_mld_unit` 与 `mlo_aap2`。
- **RE 内存态回程策略收敛。** 在子节点（`re_mode=1`）上，`bt10_converge_bh_sta_policy()` 在启动和无线重配的 10 处调用点（`rc/` 9 处 + `shared/wlif_utils_ax.c` 1 处）以纯内存态运行（不调用 `nvram_commit()`）：将 `wl2` 的 `sta_priority` `used` 位置 `0`、从 `dpsr_wpasupp_ifnames` 剔除 `wl2` 并设 `wl2_ap_scan=0`，根除闭源回程服务在 2.4 GHz 上拉起影子非 MLO `wds2.0.1` 的现象，也随之消除由影子接口触发的 `dhd_pktfwd` 无效单元日志（冻结驱动源码 `dhd_pktfwd.c` 保持零改动）。
- **三链逃生开关。** 若特殊墙体环境确需恢复 `6G + 5G + 2.4G` 三链回程，可在两端执行 `nvram set bt10_mlo_2g_bh=1 && nvram commit` 后重启；设回 `0` 或删除该键即恢复纯净双链。

**请升级每一跳的两端，并先升子节点（RE）再升主路由（CAP）。** 节点负责向上级发送的上行，主路由或中继节点负责向直连子节点发送的下行。只升级一端时，另一端沿用旧固件行为。

| 升级到 `asus-2027.1` 的方式 | MLO 回程与无线配置 | 主路由调度 / 各设备自动整形 |
| --- | --- | --- |
| 新装或恢复出厂 | 默认 `6G + 5G` 纯净双链与全频段低延迟无线参数 | 均开启 |
| 从 `asus-2026.5` 至 `asus-2026.25` 保留配置 | 自动收敛为 `6G + 5G` 双链（除非设 `bt10_mlo_2g_bh=1`）；首次执行 `bt10_wireless_profile="2026.20"` 一次性无线收敛 | 保留已有开关（缺失时补为开启） |
| 从 `asus-2026.4` 或更早版本保留配置 | 同上；若升级后 Smart Haul 仍为只读，在 **AiMesh → 选择节点 → 网络 → 无线回程监控** 选 **全局启用调度** | 缺失时补为开启，已有自定义开关保留 |

保留配置升级不重写原有固定信道、带宽和全局 QoS。收集诊断无需开启调度或整形开关，关闭后相关运行数据会标记缺失或停用。

### 接入侧变化

`asus-2027.1` 对三频接入参数采用统一的通用全兼容低延迟基线（由 `bt10_converge_wireless_profile()` 在 `start_lan()` 首次 `wlconf` 前一次性收敛，写入版本标记 `bt10_wireless_profile="2026.20"`，之后不再覆写用户手动修改）：

| 频段 | 默认参数 | 说明 |
| --- | --- | --- |
| `6 GHz`（`wl0`）与 `5 GHz`（`wl1`） | `dtim=1`、`frameburst=on`、`ofdma=1`（仅 DL-OFDMA）、`mumimo=1`、`txbf=1`、`twt=0`、`wme_apsd=on` | 禁用 UL-OFDMA MU-EDCA 避免低吞吐竞态；关闭 TWT 避免节能唤醒毛刺；支持 U-APSD 客户端主动取帧 |
| `2.4 GHz`（`wl2`） | `dtim=1`、`frameburst=on`、`ofdma=0`、`mumimo=0`、`wme_apsd=off`、`bw=20 MHz`、`chanspec=11`、`plcphdr=0`、`rateset=ofdm` | 专供客户端与 IoT，关闭 OFDMA/MU-MIMO/APSD 降低低功耗老旧终端丢包与断连风险 |

- **CAP → RE MU-MIMO 自动同步。** 华硕原厂 AiMesh 配置同步可能漏掉节点端 MU-MIMO 开关。主路由在 `rc/services.c` 与 `rc/watchdog.c` 自动调用 `bt10-diag --sync-mumimo`，复用节点 `br0:47963` 的 TLS 1.3 External-PSK 通道发送 `MU1:` 指令，按 `unit:nband` 将 `6/5 GHz` 与 `2.4 GHz` 的 MU-MIMO 目标状态幂等同步至在线节点（一致时返回 `OK:0` 不重启无线，变化时提交并重启对应无线返回 `OK:1`）。
- **5/6 GHz 主前传虚拟 AP。** [启动逻辑](../asuswrt/release/src/router/rc/lan.c)在启动 LAN 和无线重启时检查 `wlconf` 结果：主频段 WMM 与 APSD 开启、目标为启用的前传 AP、该 BSS 无独立 APSD 值且驱动未禁用 WMM 时，若驱动显示 APSD 关闭则自动开启并读回。跳过回程及预连接专用接口，不新增持久覆盖。

测试接入时请记录客户端所连 BSSID。在相同位置和供电状态下，分别测到本地 AP、上级和有线主机的 RTT，区分空闲与双向负载，比较 P95、P99、丢包和最大值。直连主路由的客户端访问本机 LAN 地址通常不经过无线回程。

## 信道和中断

### 仅开机一次的 ACS 保护

首次初始化或恢复出厂后，6 GHz 和 5 GHz 自动选信道，带宽上限分别为 320 MHz（开启 PSC）与 160 MHz；2.4 GHz 默认 20 MHz、信道 11（未初始化组网阶段按原厂策略临时自动扫描）。保留配置升级不覆盖已保存的固定信道。

为彻底消除运行期周期性离线扫描与背景 DFS 造成的百毫秒级尖峰，[bt10_acsd_guard()](../asuswrt/release/src/router/rc/services.c) 在 `no_need_acsd()` 之前执行（对 CAP 与 RE 同步生效），运行期强制将三频 `acsd2` 的 6 项开关收敛为：

- `acs_boot_only=1`（仅开机初始选信道，运行期停止定时扫频）
- `acs_ignore_txfail=1`、`acs_cs_scan_timer=0`、`acs_ci_scan_timeout=0`
- `acs_bgdfs_enab=0`、`acs_bgdfs_ahead=0`

此外，出厂默认配置（[shared/defaults.c](../asuswrt/release/src/router/shared/defaults.c)）为 `6/5 GHz` 设定 `wl0_acs_ci_scan_timer=20` 与 `wl1_acs_ci_scan_timer=20`（不经 `bt10_acsd_guard()` 运行期覆写）。

### 4 核硬隔离亲和与加权 CFS 调度

BT10 采用 4 核 BCM6766。`wlinc.sh`、`rc/lan.c`、`rc/bt10_singbox.c`、`rc/bt10_server.h` 与 `rc/bt10_adguard.c` 建立固定无冲突硬隔离核分布与加权 CFS 调度策略，避免以太网、单频射频中断与高负载代理/DNS 进程互相抢占或触发内核 `sched_rt` 限流：

| CPU 核心 | 绑定职责与用户态隔离 |
| --- | --- |
| `CPU0` | 以太网（ENET）、`xbow_*_stq`、系统控制与 `AdGuardHome`（掩码 `0x5`），**0 个 Wi-Fi IRQ**，客户端/服务端 `sing-box` 严格禁入 |
| `CPU1` | `wl0`（6 GHz）、`crossbow_socket[0]` 与客户端 `sing-box`（掩码 `0xA`） |
| `CPU2` | `wl1`（5 GHz）、`crossbow_socket[1]`、`xbow_wlan_1_fwq` 与 `AdGuardHome`（掩码 `0x5`；不溢出至 CPU1；客户端/服务端 `sing-box` 严格避开此核） |
| `CPU3` | `wl2`（2.4 GHz）、`crossbow_socket[2..4]`、客户端 `sing-box`（掩码 `0xA`）与回家服务端 `sing-box`（掩码 `0x8`） |

- **6 档 `SCHED_OTHER` 加权 CFS。** 冻结源码 `rc/init.c` 在启动阶段仍会执行 `rtpolicy auto ALL`；`rc/services.c`（`start_services()` 顶部）、`rc/lan.c` 的 5 个钩子与 `start_bt10_singbox()` 随后立即调用 `bt10_tune_rt_threads()`（结合 `wlinc.sh` 的 `bt10_set_cfs_nice`），将白名单关键线程与用户态代理进程收敛为加权 CFS（严禁触碰 `migration/*`、`irq/*`、`button`、`bcmsw_recycle`、`AdGuardHome`、`dhd*_dpc`、`bt10-bhd` 与 `smarthaul`），消除高吞吐下的 `RT throttling` 与控制面饥饿：
  - `nice -15`：`ksoftirqd/*`、`skb_free_task`
  - `nice -14`：`bcmsw_rx`
  - `nice -12`：`wl*-kthrd`、`xbow_wlan_*_fwq`、`xbow_gdx_fwq`、`bcm_tcp_task`、`sw_gso_*`
  - `nice -10`：`wl*-scheduler`、`xbow_wlan_*_stq`、`xbow_gdx_stq`、`bpm_monitor`、`dhd_rxf`、`dhd*_rxf`
  - `nice -5`：`wl*-avs`、`mcpd`
  - `nice +2`：`sing-box`（客户端 `sb_launch()` 与服务端 `srv_launch()` 启动自设 `nice +2`，`bt10_tune_rt_threads()` 同步收敛 `comm == "sing-box"` 为 `nice +2`，严格低于内核、无线与标准 `nice 0` 控制面守护进程）；`AdGuardHome` 在 `bt10_adguard_exec()` 启动时自设 `nice +2`（`0x5` / `GOMAXPROCS=2` / `GOMEMLIMIT=192MiB` / `RLIMIT_NOFILE=4096`）
  - 标准 `nice 0`：`bt10-bhd`、`smarthaul` 及系统常规控制面进程（不再降级为 `nice +5`）
- **网络栈队列、软中断预算与低时延 sysctl。** 全接口强制 `rps_cpus=0` 避免跨核 IPI 抖动；保持 `sched_rt_period_us=1000000`、`sched_rt_runtime_us=950000`；`netdev_budget=600`、`netdev_budget_usecs=4000`、`netdev_max_backlog=4096`；保持内核/驱动原生 `txqlen=1000` 与 `default_qdisc=fq`。CAP 与 RE 双端在 `start_lan()` 中由 `bt10_tier0_tune_lowjitter()` 写入 8 项低时延参数（`tcp_notsent_lowat=131072`、`tcp_slow_start_after_idle=0`、`tcp_thin_linear_timeouts=1`、`tcp_mtu_probing=1`、`rmem_max=wmem_max=4194304`、`tcp_rmem="4096 131072 4194304"`、`tcp_wmem="4096 65536 4194304"`；不覆写 `rmem_default`、`tcp_autocorking` 或 `tcp_fastopen`）。

## 业务覆盖和故障恢复

主路由的 [Smart Haul](../asuswrt/release/src/router/rc/smarthaul.c) 使用单线程事件循环处理 AiMesh 节点事件和周期采样（标准 `nice 0`），空闲状态（连续 3 轮双向吞吐低于 `2,000 kbit/s`）下自动进入 **24 秒** `wl_ioctl` 智能退避以降低射频驱动锁竞争。不开启主动调度时，加入节点不会触发新限制。调度仅作用于已验证的 MLO 无线回程。

- 调度器与整形器共用[同一套 MLO 身份检查](../asuswrt/release/src/router/rc/bt10_mlo.h)，严格区分本地记录位置、无线单元、BSS 与 Link ID，依据物理接口与本机 MLD 交叉核实，普通客户端不会按信号强度或关联列表顺序被误选为节点。
- 首次 SCB 读回正确对端时直接使用；其余情况在同组接口上复查 MLD 并核实站点地址。若返回本机、外部地址或活动位图互相冲突，即使另一次查询成功，也拒绝控制。
- 辅助物理 AP 缺少 MSI 时，按 `WLC_GET_ASSOCLIST` → `authe_sta_list` 顺序补核，任一名单满 16 项、资料不完整或同组候选不唯一时停止补核。主接口须报告整组已关联且活动，每条链路须有同组唯一站点、有效关联、授权与一致的 AID。
- 每次最多将一条链路从 `0xff` 限到 `0xf0`（TID 0–3 走其余完整链路，TID 4–7 走全部链路），发送前核对上下行掩码并集覆盖全部八个 TID，转移限制前先申请全开放恢复。
- **节点闭源程序不提供应用确认。** “请求”只代表主路由已提交命令；可通过[双端无线诊断](#一键采集并导出诊断)核对两端活动链路与 TID 读回。关闭调度、样本失效、读回冲突或可用链路持续恶化时，控制器申请恢复全部 TID。

## 在管理页定位问题

在主路由打开 **AiMesh → 选择节点 → 网络 → 无线回程监控**，页面由 [aimesh_topology.html](../asuswrt/release/src/router/www/aimesh/aimesh_topology.html)（由 `AiMesh.asp` 动态载入）渲染紧凑摘要卡片，并提供新版商业级三层无滚动条 **查看回程详情（Backhaul Details）** 独立弹窗（桌面折叠态实测 `980 × 598`，零内部滚动条，支持 `ESC` 关闭且不破坏页面滚动条）：

- **第一层（顶栏与 MLO 健康总览）**：展示节点名、状态标签、右上角 **无线诊断导出** 快捷入口（跳转至 `/Main_WirelessDiag_Content.asp?noWrapper#node=<MAC>` 预选当前节点）、Smart Haul 开关与 4 项核心 KPI，彻底消除旧版“无法证实/业务样本不足”等误导性假故障文案。
- **第二层（双/三频并排进度条卡片）**：并排展示 `6G` / `5G` / `2.4G` 逐链信号强度、信道与带宽、PHY 协商速率（MCS/NSS/GI）、空口占用及采样窗口单播增量。
- **第三层（底部可折叠 4-Tab 底层协议与工程诊断参数抽屉）**：默认折叠以保持清爽视野，展开后分为 **MLO 身份与位图**、**逐链协议与计数**、**下行队列详情**、**指标口径说明** 四个页签，100% 保留完整排障字段并在 4 秒轮询期间保持展开与页签状态。
- **去重 120 秒短测入口**：`asus-2027.1` 已移除弹窗底部与 **无线诊断** 页重复的 120 秒短测栏（弹窗期间 `0` 次 `/bt10_probe.cgi` 请求）；需要执行 120 秒接入与回程同步短测时，请点击弹窗右上角或侧边栏 **无线诊断导出** 进入 **网络工具 → 无线诊断** 统一运行。

**区分关联与活动链路**　在工程抽屉的“MLO 身份与位图”中，“主接口 MSI 关联报告”是驱动原始报告，“本机链路 / 核实关联 / 核实活动”依次表示本机 Link ID、已与该节点建立关联的链路及当前活动链路。在默认纯净双链下，正常应显示 `6G + 5G` 对应 `assoc=0x03` / `active=0x03`（`0x07` 仅在手动开启三链逃生开关时出现）。`no_scb` 表示未取得组级统计，仍可显示独立核实的逐链站表；缺测显示 `—`，不按零处理。

**当前 RTT 与 120 秒同步短测**　后台约每 2 秒探测一次，显示当前值与近 30 秒线性插值 P95（至少 5 个有效样本）。在 **网络工具 → 无线诊断** 执行 120 秒短测时，主路由向同私有 IPv4 子网内的所选节点发 120 次 1 Hz ICMP（[bt10-probe](../asuswrt/release/src/router/rc/bt10_probe.c) 使用异步 ping 并以 `fork()+pipe2` 子进程隔离 STA ioctl，避免驱动 D-state 阻塞发包节拍）；若在直连主路由的无线终端发起，会同步向该终端发包并记录省电状态切换次数（`ps_transition`）、有效取样最长耗时（`ps_max_us`，有效显示值域 `[1, 30000000]` μs）以及仅终端、仅节点、双方均超 50 ms 的统计。短测记录超过 15 分钟标为过期。

| 现象 | 怎样核对 |
| --- | --- |
| 核实关联与活动均为 `0x03`（`6G + 5G`） | 纯净双链正常态。检查 `RE_STANDBY` 是否呈干净的 `excluded_non_mlo`、两链单播增量与队列覆盖 |
| 核实关联 `0x03`，已核实站点仅 `1/2` | 查看工程抽屉“辅助站点查询”及 `RE_MSI`，区分名单读取失败、无同组站点或资料不全 |
| 仅节点探测，无合格出口 | 此时只有 RTT 观测，下行整形未介入。检查站点、WDS 与桥转发表状态；若显示“可用，未挂载”，说明当前空闲或未达到拥塞门槛 |
| 终端 P95 显著高于节点 P95 | 对照“仅终端”超 50 ms 次数、`ps_transition` 与 `ps_on`/`ps_off` 分组 P95；直连主路由终端访问本机网关不走回程，切勿将两条路径分位数相减 |
| 看到弱信号、高重试或耗尽 | 对照逐链 RSSI、TXOP、同频占用与两端发送增量，先改善摆位再比较较窄带宽 |
| 高吞吐时偶发抖动 | 导出双端报告，对照 `KERNEL_TIER0`、`IRQ_CPUS`、`WLPID_RT`、`RT_THREAD_SUMMARY` 与 `SOFTNET_DELTA` 确认零 RT 限流、零跨核 Wi-Fi IRQ 与零 softnet 丢包 |

### 一键采集并导出诊断

在 BT10 主路由管理页打开 **网络工具 → 无线诊断**（标签位于 **Smart Connect 规则** 之后），电脑与手机浏览器均可直接操作，无需 SSH。

1. **核对目标。** 页面自动列出在线 AiMesh 节点并默认选中第一个，也可从 AiMesh 弹窗点击 **无线诊断导出** 带入当前节点。一次采集一个节点。
2. **启动采集。** 默认勾选 **先做新的 120 秒接入与回程短测**（全程约 2 分 10 秒），取消勾选可快速采集三轮。前端请求携带 32 位十六进制幂等键（`&req=`），遇到短暂超时或连接重置会自动重发并由后端无锁接管同一任务，不重复启动；手机或桌面标签切回前台时自动触发 `finalCheck`（监听 `visibilitychange`/`focus`/`pageshow`）恢复进度与下载。
3. **保存报告。** 主路由与通过 TLS 1.3 PSK 认证的节点各自只读采集三轮（轮间间隔 3 秒），合并为单份 UTF-8 `.txt` 文件（上限 256 KiB）。若未自动保存，点击 **重新下载报告**；切换节点或离开页面前先完成保存。

> [!WARNING]
> **原始报告未经脱敏。** 文件包含主路由、节点、无线接口和已核实直连终端的原始 MAC、BSSID、MLD、AID、固件及部分网络配置。数据仅在路由器局域网与本机浏览器之间传输，不上传云端。分享前请另存副本并彻底移除设备标识。

#### 双端采集条件

主路由（CAP）和目标节点（RE）均需运行 `asus-2027.1`（或支持双端诊断的同协议版本），位于同一私有 IPv4 局域网且 AiMesh 配对有效。节点仅绑定主网桥 `br0` 监听 TCP `47963`，拒绝非主路由源 IP，使用 `TLS 1.3`（`TLS_AES_128_GCM_SHA256`、`bt10-report-v1`、`SSL_OP_NO_TICKET`、HMAC-SHA256 每节点派生外部 PSK）认证。无需端口转发或手工配置密钥。

先看报告中的 `PEER` 行，再看 `source=RE`：

| `PEER` 状态或 `reason` | 判读与处理 |
| --- | --- |
| `state=done`、`reason=ok` | 节点完整回传。若文件名仍含 `-partial`，检查主路由侧各轮 `incomplete`、`SMART`、`BHD` 或 `RADIO` |
| `state=partial`、`reason=incomplete` | 节点已回传部分数据，查看 `RE_END`、`RE_PATH`、`RE_STANDBY` 与 `RE_BHD` |
| `state=unavailable`、`authenticated_report=0` | 未取得节点报告，仅可使用主路由侧数据，勿据此推断节点上行无负载 |
| `no_verified_target` / `not_on_lan` / `node_address_changed` | 核对节点在线且主网 IPv4 唯一稳定，刷新节点后重试 |
| `mesh_key_unavailable` / `peer_authentication_failed` | 检查双端固件版本、AiMesh 配对状态与主路由识别，切勿尝试绕过认证 |
| `node_unreachable_or_older_firmware` / `node_timeout_or_disconnect` / `node_reply_invalid` | 检查节点版本与局域网连通性后重试 |

#### 报告字段与方向

`source=CAP` 为主路由视角，`source=RE` 为节点视角，TX/RX 均相对采集设备。缺测标记 `-`、`-1` 或 `4294967295` 不按零解读。

| 字段组 | 观测内容与判读要点 |
| --- | --- |
| `SYSTEM`、`KERNEL_TIER0` | `SYSTEM` 报告 `kernel=4.19.294`、`arch`、`printk_console`、`default_qdisc=fq` 以及运行时间、内存与负载；`KERNEL_TIER0` 仅报告 `kpatch`（`bt10-2026.22-p161`）、`tcp_cc`（默认 `bbr3`）、`tcp_avail_cc`（含 `bbr3`/`roccet`/`bbr`/`cubic`）与 `tier0_mods`（3 个 Tier 0 模块加载状态） |
| `ACCEL`、`PKTFWD` | 硬件加速模块状态；`PKTFWD` 采用 PAN 安全推断（仅基于 `access(F_OK)`、NVRAM 与 `.accel` 状态文件，严禁 `read(/proc/pktfwd_*/enable)` 触发 Broadcom 驱动崩溃） |
| `RADIO_RT`、`ACS_RT`、`CONFIG`、`AP`、`CCA` | 三频无线运行参数（OFDMA/MU-MIMO/TxBF/TWT/APSD/DTIM/帧突发）、`acsd2` 实时保护项（`acs_boot_only` 等）、信道、噪声与空口占用（`txop_pct`/`obss_pct`） |
| `NETDEV_BUDGET`、`IRQ_CPUS`、`IRQ` | `netdev_budget`/`usecs`/`max_backlog` 与每核中断分布，核验 CPU0 零 Wi-Fi IRQ 与三频 IRQ 分核 |
| `SCHED_RT`、`WLPID_RT`、`RT_THREAD`、`RT_THREAD_SUMMARY` | `sched_rt_period_us`/`runtime_us`、16 个核心 BCM6766 无线/转发线程及全部关键线程的策略/nice/CPU 核，核验加权 CFS（含 `sing-box` `+2`、`AdGuardHome` `+2`、`bt10-bhd`/`smarthaul` `0`）与零 RT 限流 |
| `IFACE_RT`、`NETDEV`、`CPU`/`CPU_DELTA`、`SOFTNET`/`SOFTNET_DELTA` | 接口 `txqlen`、`rps_cpus`、root/leaf qdisc、接口字节/错误计数、各核 CPU 忙碌率、softnet 丢包与 `squeeze` 增量 |
| `PAIRED_TEST`、`access`、`ACCESS` | 主路由保存的 120 秒节点与直连无线终端同步短测（含 `ps_transition`、`ps_max_us`、`ps_on`/`ps_off` 分组 `over50` 与 P95）；`ACCESS` 为导出时核实的直连终端 |
| `CLIENTS`、`CLIENTS_DELTA` | 各频段已关联客户端列表与轮间流量、重试及速率增量 |
| `CFG`、`SMART`、`FDB`、`BRIDGE`、`INFO`、`MLI`、`STA`、`TABLE`、`MSI`、`SCB`、`TID`、`DELTA` | 主路由节点表、Smart Haul 快照、桥转发表、MLO 身份证据、逐链 PHY/MCS/NSS/RSSI、上下行 TID 读回及相邻轮次单播增量 |
| `RE_PORT`、`PARENT`、`RE_STANDBY`、`RE_MSI`、`RE_LINK`、`RE_PATH`、`RE_END` | 节点上联接口、父 AP 身份、非 MLO 2.4G `RE_STANDBY` 状态（正常双链为干净 `excluded_non_mlo`）、逐链核验与完整性摘要 |
| `BHD`、`RE_BHD` | 主路由下行（`down`）与节点上行（`up`）自适应整形状态、`age_ms`、`selected_units`、`coverage_pct` 与队列积压 |

## 调度门槛

主路由 Smart Haul 开关对该主路由管理的所有合格节点生效。做对照时可在 **无线回程监控** 切换 **全局切换为只读**，确认两端映射恢复后再重新开启。

- 常规采样间隔 3 秒（空闲退避至 24 秒）。重试指标为主路由发送重试次数增量除以成功、耗尽与重试增量之和；帧数不足 32 帧时合并同一关联下互不重叠的有效差分（最多累计 30 秒）。耗尽率达到 20% 可单独作为严重劣化证据。
- 候选保留链路须满足有效窗口至少 32 帧成功与 32 帧活动、耗尽率 `< 5%`、RSSI `>= -75 dBm`、TXOP `>= 60%`、重试指标 `< 25%`；同一提案连续满足 3 次才执行调整（冷却 5 轮），双链/三链分别最多维持 10/20 轮限制后重测。
- 调度器同时核对新鲜 RTT 与吞吐比例：双链任一方向平均速率超过保留链同向 PHY 的 70% 时跳过收窄；限制后保留链连续两轮超过 80% 或 RTT 明显恶化时请求全开放恢复。

## 双向自适应整形

[启动脚本](../tools/bt10-backhaul-qos.sh)在服务、局域网或无线重启时启动 [bt10-bhd](../asuswrt/release/src/router/rc/bt10_bhd.c)（标准 `nice 0`，不降级为 `+5`）。正常周期约 2 秒；在空闲状态（连续 3 轮双向吞吐低于 `512 kbit/s`）下自动进入 **18 秒** `wl_ioctl` 智能退避，并监听内核 `RTMGRP_LINK` 事件实现链路变动零延迟唤醒。

### Mode B 按需介入与 PAN-safe 机制

- **空闲零介入、拥塞私链旁路与稳态 `>= 30s` 节流。** `bt10-bhd` 采用 Mode B：无持续回程拥塞时完全不挂载队列，也不触碰硬件加速；仅当检测到持续本地排队/空口拥塞且验证队列收益后，才对对应无线出口挂载 `b720:` / `b720:1` / `b721:`（HTB + FQ-CoDel）并通过私有链 `BT10_BH_SKIP` 执行按需加速旁路。加速旁路激活后，`bh_accel_heal()` 按 `>= 30 秒`（`BH_ACCEL_HEAL_INTERVAL_US = 30s`）节流自愈检查，避免在持续转发期间每 2 秒派生 `ebtables -L` 子进程造成微小抖动。
- **PAN-safe `pktfwd` 控制。** Broadcom 闭源驱动对 `/proc/pktfwd_*/enable` 的 `read()` 存在内存访问缺陷（PAN 崩溃）。`bt10-bhd` 与 `bt10-diag` 严禁读取该 proc 节点，仅通过 `access(W_OK)` 与 NVRAM 推断基线状态，并在受控条件下以 2 字节写入（`"0\n"`/`"1\n"`）切换状态；构建阶段通过静态符号门禁强制验证。

### 哪些无线出口会工作

| 场景 | 控制条件和边界 |
| --- | --- |
| 节点上行 | `amas_ifname`、STA 列表、实际关联、桥转发和单一局域网网关吻合；RTT 测至网关 |
| 父节点下行 | 通过 AiMesh 在线节点、层级和桥转发表定位直连子节点，优先专属 WDS 端口；不对整个 `br0` 设限 |
| 双链或三链 MLO | 核对 Link ID、无线单元、对端地址、MLD、关联和活动位图；仅处理活动且可证的聚合/独立出口 |
| 证据不足 | 有线回程、共享无线端口、过期/冲突记录或缺少驱动数据时跳过；对端或接口变更时撤销并重新采样 |

### 如何与 Adaptive QoS、Bandwidth Limiter 及 Sing Box 共存

主路由可同时启用 Adaptive QoS、Bandwidth Limiter、Sing Box 透明代理与回程自适应整形（四态正交共存）：

- [队列模块](../asuswrt/release/src/router/rc/bt10_bh_queue.c)通过 `NETLINK_ROUTE` 检查目标出口，仅操作自己登记的 `b720:` / `b720:1` / `b721:`，绝不覆盖外部已有队列或修改 WAN DPI 规则。
- [Bandwidth Limiter](../asuswrt/release/src/router/rc/qos.c) 仅占用掩码 `0x07E0`（bit 10..5）与 4 条私链 `BT10_QOS_LIM` / `BT10_QOS_LIM_POST` / `BT10_QOS_EBT_PRE` / `BT10_QOS_EBT_POST`，永不清空全局 `ebtables -t nat`；Sing Box 仅操作 `skb->mark`（零 `ct->mark` / 零 `CONNMARK`，与 Trend Micro `tdts_udb.ko` 独占的 `ct->mark[31:3]` 及 `skb->mark[2:0]` 完全正交），正交占用 bit 16（`0x00010000` 原生 UDP 首跳代理出站）、bit 17（`0x00020000` `wan_direct`）与 bit 18（`0x00040000` per-packet TPROXY 策略路由，路由表 `17890`），与 Adaptive QoS（bit 2..0）及 Multi-WAN（bit 31..20）互不干扰。

### 无线发送压力与调速恢复

[空口采样](../asuswrt/release/src/router/rc/bt10_airtime.h)使用 `bs_data` v2 只读查询已核实对端（窗口总交付 `>= 65,536` B、单链 `>= 32` 帧、空口占比 `>= 65%` 且重试 `>= 10%` 或耗尽 `>= 2%`）。[控制算法](../asuswrt/release/src/router/rc/bt10_bh_control.c)基于滑动分位数与 EWMA 动态估算可用带宽：按保守速率的 92% 试探（范围 `1,000–10,000,000 kbit/s`），连续两次确认 RTT 改善 `>= 20%` 且下降 `>= 3 ms` 并核对队列字节覆盖 `80%–125%` 后进入持续调速；需求回落或延迟收益消失时自动放开限速，不写 NVRAM，12 秒阻塞保护配合系统看门狗自恢复。

### 判断整形是否生效

| 观测项 | 含义 |
| --- | --- |
| `node`、`ports=0` | 无可接管出口（可能仍有节点 RTT），检查 `reason` 中的 MLO、桥转发表、WDS 或共享接口原因 |
| `state=probing` / `state=regulating` | 试探收益 / 持续调速；需结合 `rate_kbit > 0`、`q_bytes` 与 `tx_bytes` 同窗增长且覆盖 `80%–125%` 判断 |
| `direct` | HTB 直接旁路包增量，出现旁路时即使总覆盖正常也会撤销 |
| `qos`、`coexist` | `qos`：0 关闭、1 Adaptive QoS、2 其他模式；`coexist`：0 冲突、1 可用未挂载、2 挂载且覆盖通过、3 待核验、4 覆盖异常撤回 |
| `cov30`、`cov_n`、`coverage_pct` | 近 30 秒及当前窗口队列字节与接口发送字节之比（`-1` 为不可测） |
| `backlog`、`drops`、`local_busy`、`air_us`、`air_busy` | 队列积压、丢弃、本地队列压力及驱动空口介质访问延迟增量 |

## 查看与停用

在主路由和节点各自的授权终端执行只读检查（Smart Haul 以主路由为准）：

```sh
nvram get wl_mlo_config
nvram get smarthaul_enable
nvram get bt10_bh_qos
bt10-backhaul-qos status
```

查到实际出口名 `IFACE` 后可核对队列：

```sh
tc -s qdisc show dev "${IFACE:?}"
tc -s class show dev "$IFACE"
```

在需要停用的设备上执行 `bt10-backhaul-qos stop` 可暂停至下次启动，执行 `nohup bt10-backhaul-qos auto --resume >/dev/null 2>&1 &` 在后台恢复（该命令默认前台执行 `exec bt10-bhd run`）；如需跨重启关闭：

```sh
bt10-backhaul-qos stop
nvram set bt10_bh_qos=0
nvram commit
```

## 上行排队试验

如需指定固定速率对照，先用[现场实验手册](../tools/backhaul/README.md)取得多轮数据和 `rate_advice.py` 建议值。手动试验要求节点 `qos_enable=0` 且先执行 `bt10-backhaul-qos stop` 停用自动模式。手动 `monitor` 和 `trial` 仅适用于节点唯一已关联且转发的 `wl0`、`wl1` 或 `wl2`（默认队列为 `fq` 或 `noqueue`），不适用于父节点、WDS 或多关联聚合口。

```sh
bt10-backhaul-qos monitor "${IFACE:?}" 5
bt10-backhaul-qos trial "${IFACE:?}" "${RATE_KBIT:?}" 60 --apply
```

试验限速范围 `1,000–10,000,000 kbit/s`、时长 `15–120` 秒，要求窗口发送 `>= 65,536` 字节且队列覆盖 `80%–125%`；出现绕过、断流或时延恶化会自动撤销。中止时执行 `bt10-backhaul-qos stop` 并核对 `tc -s qdisc show dev "$IFACE"`。

## 如何验收

按有线基线、仅跨无线回程、无线终端接入、互联网四步定位变化。每种配置交替做至少三轮同方向、同负载对照，记录有效吞吐、P95、P99、UDP 抖动、丢包、每千帧重试、耗尽、软中断丢包和重连次数，并结合双端无线诊断报告核对 `KERNEL_TIER0`、`IRQ_CPUS`、`WLPID_RT` 与 `SOFTNET_DELTA`。
