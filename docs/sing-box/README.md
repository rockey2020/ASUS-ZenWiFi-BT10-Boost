# Sing Box 客户端

[返回首页](../../README.md) · [远程回家与分享](sharing.md) · [程序和规则更新](../updates.md) · [DNS 联动](../network.md#代理与-dns)

在 BT10 主路由打开 **VPN → Sing Box**。首次联网并校时后，路由器会[自动安装主程序](../updates.md#sing-box-主程序)（也支持在 WebUI 直接离线上传经锚定校验的 `.xz` 主程序包，无需 SSH）。新配置默认停用代理，节点列表为空。AP 和 AiMesh 子节点不运行此服务。只需从外网访问家中设备时，可直接[创建回家入口](sharing.md#创建回家入口)。

<details>
<summary>查看节点列表、分流和接入设置</summary>

截图中的节点、版本号、运行状态和测速结果均为示例。

<img src="desktop.png" alt="桌面端显示主节点、接入方式、分流策略和 AdGuard Home 上游路径" width="65%"> <img src="mobile.png" alt="手机端将切换主节点、测试、编辑、分享和删除放在节点信息下方" width="32%">

[升级确认](upgrade.png) · [选择已有中转](relay.png) · [地区分流](routing.png) · [设备开关和自定义规则](policies.png) · [接入设置](access.png)

</details>

## 添加第一个节点

1. **导入或新建。** 通过可信的 HTTPS 管理页进入 **节点管理**，点 **导入** 可粘贴分享链接、单个 sing-box 出站 JSON 或[识别二维码图片](sharing.md#链接与二维码)。手动填写请点 **新增节点**。出口和中转均只接受 VLESS 或 Hysteria 2，不支持订阅和完整配置文件。
2. **核对连接。** 如需两跳，先[添加中转](#使用已有节点中转)。点 **检查配置**，再点 **测试连接**。测试使用草稿，不保存设置，也不切换当前代理。
3. **保存并选择接入方式。** 点 **保存节点**，进入 **接入设置**。代理开启后，默认的 **同时启用** 会让主局域网设备自动接入，并开放无需认证的手动代理端口。只需应用手动接入时，选 **手动代理**，点 **保存接入设置**。
4. **启用并验证。** 点 **启用代理**，确认状态为 **运行中**，再从目标设备验证访问。若确定使用默认方式，创建首个节点时也可勾选 **保存后启用代理服务**，点 **保存并应用**。

首个节点自动成为主节点。启用代理时，主节点必须支持 TCP，供 AdGuard Home 查询上游 DoH。仅支持 UDP 的节点可作为备用。点 **设为主节点** 会切换跟随主节点的流量和上游 DoH，[固定地区出口](#地区规则)保持不变。

## 接入范围

所有节点共用[接入设置](access.png)。保留配置升级时沿用原模式。接入后，再按[流量策略](#分流顺序)选择出口。

| 模式 | 哪些连接经过代理 |
| --- | --- |
| 同时启用 | 同时提供下列两种入口。发到手动代理端口的连接不会被透明代理重复接管。 |
| 手动代理 | 在应用中填入页面显示的主局域网 IPv4 地址和端口。HTTP 和 SOCKS5 共用端口，默认 `7890`。可选 1024–65535，避开管理端口、服务端入口、`17300` 和 `17890`。路由器改址后请更新应用配置。允许代理的主网设备无需认证，请仅在可信网络使用。 |
| 透明代理 | 主网桥 `br0` 上允许代理的设备访问公网时，TPROXY 自动接管符合条件的 IPv4、IPv6 TCP 和 UDP 流量。UDP 需要出口支持。 |

- **100% 零绕过多出站隔离（`<tag>` / `<tag>-udp` / `proxy-dns`）。** [singbox/config.c](../../asuswrt/release/src/router/singbox/config.c) 为主出站 `<tag>`（及中转 `<via>`）执行多路复用硬化：当 `multiplex.enabled=true` 且未设 `max_connections` / `max_streams` 时，自动补齐 `max_connections=4, min_streams=4` 防止连接膨胀。支持 UDP 的出站自动克隆同服务器、同凭据的 `<tag>-udp`（当主节点开启 `multiplex` 时配置独立封顶 `multiplex` 池，继承协议默认 `h2mux`、`max_connections=4, min_streams=1`，未开启则保持无 `multiplex`；外层 `<via>-udp` 剥离 `multiplex`；仅当首跳为原生 UDP 承载——如 Hysteria 2/TUIC/WireGuard、无插件无 mux 的 UDP Shadowsocks 或 QUIC 传输——时注入 `"routing_mark": 65536` / `0x00010000`，绝不对 TCP 首跳注入以免引发分段乱序），将代理目标的非 `443` 端口 UDP 定向至 `<tag>-udp`，TCP 与 UDP `443`（QUIC）留在 `<tag>`。此外，当主节点或中转开启 `multiplex` 时，自动克隆独立无 `multiplex` 的 `proxy-dns`（中转开启 `multiplex` 时同步生成 `relay-dns`），专供本地 4 路 DoH 转发（`doh-0..3`，`127.0.0.1:17891..17894`），消除满载下载对 DNS 的队头阻塞。**100% 代理流量仍经同一代理节点转发，零 `direct` 绕过、零 `"invert": true`。**
- **TPROXY 会话上限与精准嗅探。** `tproxy` 入站固定 `"udp_timeout": "60s"` 与 `"udp_nat_max": 1024`，既避免长对话 UDP 映射过早老化又防止突发扫描耗尽套接字；当存在自定义域名分流规则时，透明嗅探收敛为 TCP（`http`/`tls`，`timeout: "100ms"`）与 UDP `443`（`quic`，`timeout: "100ms"`），非 443 实时 UDP 零嗅探滞留。
- **零 `CONNMARK` 透明拦截与双侧优先权恢复。** [rc/bt10_singbox.c](../../asuswrt/release/src/router/rc/bt10_singbox.c) 在 `BT10_SB_TP` 中**彻底移除 `CONNMARK`（`ct->mark`）**，仅使用 per-packet `TPROXY --on-port 17890 --tproxy-mark 0x00040000/0x00040000`（只写 `skb->mark` bit 18，与 Trend Micro `tdts_udb.ko` 独占的 `ct->mark[31:3]` 及 `skb->mark[2:0]` 100% 正交零冲突；绝不对 UDP 使用 `-m socket --transparent`），IPv4 合并 `--dst-type LOCAL,BROADCAST,MULTICAST -j RETURN`。规则顺序严格为：本地/保留/控制端口 `RETURN` → `sb_devices` MAC `RETURN` → 静态 `bt10_sb_proxy4/6` `TPROXY` → 动态 `bt10_sb_pxdom4/6` `TPROXY` → 直连 `bt10_sb_direct4/6` `RETURN` → 默认 `TPROXY`。同时在 `mangle POSTROUTING` 挂载 `BT10_SB_QOS`（跳过 `lo`/`br0`，对原生 UDP 首跳 `mark 0x00010000`、包长 `0:600`、`hashlimit 400/sec`、`burst 64` 执行 `CLASSIFY --set-class 0:7` 送入 WAN `sch_fq` 内部优先队列），并将 `BT10_SB_OUT` 迁至 **`mangle POSTROUTING -o br0`**（零 `OUTPUT` 重路由；剔除非 UDP、局域网/私有/链路本地/组播源网段、`bt10_sb_direct4/6` 直连源地址及源端口 `53,443,5353,1900`，仅对代理回包小包 UDP `0:512`、`hashlimit 250/sec`、`burst 64` 标记 `DSCP CS4` / `0x20` 恢复无线下行 WMM `AC_VI` 队列，根治直连 UDP 硬件流缓存 `CS4` 黏滞）。
- **内核直连旁路与 `bt10_sb_pxdom4/6` 动态代理域名拦截。** 在地区分流模式下启用透明代理时，固件会将纯 IP 规则的 `.srs`（v1/v2/v3）流式解析并原子加载到内核 ipset（`bt10_sb_direct4/6`、`bt10_sb_proxy4/6`），命中直连集的流量在 `BT10_SB_TP` 直接 `RETURN` 走 Crossbow 硬件线速快转。当配置了自定义代理域名时，固件同步建立 `bt10_sb_pxdom4/6`（`hashsize 4096 maxelem 65536 timeout 90000 forceadd`）并由 AdGuard Home 在返回 DNS 响应前同步填充解析结果（含 `A`/`AAAA`、`HTTPS`/`SVCB` 提示及非拦截 `dnsrewrite`），使自定义代理域名 100% 命中 `TPROXY` 而其余国内/直连流量继续保持硬件快转（异常时 fail-closed 熔断回退全量 `TPROXY`）。
- **4 核硬隔离与正交共存。** 代理相关 `skb->mark` 位域（bit 16 `0x00010000` 原生 UDP 首跳、bit 17 `0x00020000` `wan_direct`、bit 18 `0x00040000` per-packet TPROXY、路由表 `17890`，零 `ct->mark`）与 Adaptive QoS（bit 2..0）、Bandwidth Limiter（`0x07E0`）、Multi-WAN（bit 31..20）及无线回程自适应整形完全正交共存。客户端 `sing-box` 进程以 CPU 亲和 `0xA`（仅 `CPU 1, 3`，与 CPU0 系统控制核及 CPU2 5 GHz 射频核硬隔离）、`GOMAXPROCS=2`、`SCHED_OTHER nice +2`、`RLIMIT_NOFILE=4096`、`GOGC=100`、`GOMEMLIMIT=256MiB` 运行；固件锚定 ARMv7 NEON 精简核心 **`v1.14.13-bt10.1`**（`.xz` `8,551,920 B`，SHA-256 `14b4b9b4a8a78660f5a2ba0f093e6aafee24e84daa9ad4806f826d329b7947ff`），详情见[Sing Box 主程序](../updates.md#sing-box-主程序)。
- **透明代理排除范围。** 不接管路由器自身、独立网桥上的访客网和 VLAN、广播/组播、内网、DHCP、IPsec 的 UDP 500/4500 或 53、853 端口。同一主网桥的 SSID 无法单独排除。手动代理拒绝访问私有地址、指定的保留网段和端口 53、853。

**与原厂 VPN 共用时**，路由器连接节点时遵循自身的出口策略。WAN 或 QoS 重配后会自动恢复代理规则（含 `BT10_SB_QOS`/`BT10_SB_OUT`）。稳态运行期 `sb_ready()` 基于 `CLOCK_MONOTONIC` 与 `revision` 缓存就绪检查 `60s`（仍每次校验进程存活），`check_bt10_singbox()` 在健康态每 `120s` 核对一次策略路由与防火墙规则（异常时保持每 `30s` 快速重试恢复），并由 `CLOCK_MONOTONIC` / `EINTR` 安全封装与系统看门狗协同维护。

## 分流顺序

进入 **流量策略**。下列顺序决定请求如何转发。设置完成后点 **保存策略**，运行中的客户端会重启，连接可能短暂中断。[查看设备和规则示例](policies.png)

1. **设备代理。** 所有主网设备默认开启，包括新设备。按名称、IP 或 MAC 搜索后可批量关闭。关闭后设备走华硕原有转发路径，手动代理端口也会拒绝连接，请一并取消应用中的代理设置。离线设备可输入完整 MAC，再点 **关闭此 MAC 的代理**。最多关闭 64 台，批量操作超限时整批取消。
2. **自定义规则。** 从上到下匹配，首条命中即生效。可为域名、IPv4、IPv6 或 CIDR 网段选择 **直连** 或 **跟随主节点**，最多 64 条，可批量更改出口或移除。可在空白行一次粘贴多个目标，每行一个，共用该行的出口。网段必须使用网络地址，如 `1.1.1.0/24` 或 `2606:4700::/32`，不接受 `/0` 或重复目标。
3. **未命中时。** 默认的 **全局代理** 将其余可代理流量送往主节点。选 **地区分流** 时，按目标地区选择出口。

域名规则支持中文并匹配所有下级子域。例如，先将 `video.example.org` 设为跟随主节点，再将 `example.org` 设为直连。这样视频子域及其下级域名走代理，其他子域直连。用上下箭头调整顺序。

- 设备开关按主网桥看到的源 MAC 识别。随机 MAC 会被视为新设备，下级路由或中继隐藏源 MAC 时多台设备可能共用一个开关。
- 手动代理可匹配客户端传入的域名。地区分流配置自定义代理域名后，AdGuard Home 会同步将解析结果写入 `bt10_sb_pxdom4/6` 优先送入透明代理，其余直连流量继续走 `bt10_sb_direct4/6` 硬件快转；同时透明入口对 TCP（HTTP Host、TLS SNI）和 UDP `443`（QUIC 握手）执行最长 `100ms` 的可见域名识别（不对非 443 实时 UDP 嗅探），只用于匹配，仍连接原 IP。遇到 ECH 或识别超时，继续按可见信息和后续规则处理。
- **[DNS 路径](../network.md#代理与-dns)**：**全局代理**下，全部上游 DoH 固定经主节点（多路复用开启时走独立无 `multiplex` 的 `proxy-dns`）解析且强制关闭 ECS；**地区分流**下，明确设为直连的自定义域名及设为直连的中国大陆域名（`dw-cn`）在 sing-box 内部通过 `wan_direct`（`routing_mark=0x20000`）直连 WAN ISP DNS 解析，以获取本地最优 CDN IP 并命中 `bt10_sb_direct4/6` 内核直连旁路，其余与代理域名继续经主节点 DoH 且强制关闭 ECS。

## 地区规则

先保存所有出口，再进入 **流量策略 → 地区分流**。点 **添加地区**，左侧选目标地区，右侧选 **直连**、**跟随主节点** 或带编号的固定节点。最多可设 64 个地区。批量修改时勾选多行，选好出口后点 **应用出口**，最后点 **保存策略**。

下表与[固定出口截图](regional-nodes.png)使用同一组示例，主节点为新加坡。页首的[节点列表](desktop.png)展示另一组配置。

| 访问的目标地区 | 右侧选择 |
| --- | --- |
| 中国大陆 · CN | 固定 · #1 上海 |
| 中国香港 · HK | 固定 · #2 香港 |
| 美国 · US | 固定 · #3 洛杉矶 |
| 其他地区及未知地址 | 跟随主节点 · 新加坡 |

切换主节点后，只有最后一行随之改变。即使将上海设为主节点，上海仍是中国大陆的固定出口。要让大陆流量直接出网，请将该行改为 **直连**。固定节点离线时，匹配它的连接会失败，不会自动切换出口或直连。

**大陆直连，其余代理** 和 **大陆代理，其余直连** 两个快速设置会替换地区列表，保留设备开关和自定义规则。切回全局代理会保留地区设置，暂停加载地区库。

| 来源 | 匹配内容 | 采用的出口 |
| --- | --- | --- |
| DB-IP Country Lite | 目标 IPv4、IPv6 所属地区 | 对应地区 |
| DustinWin | 中国大陆域名和 IP | 中国大陆 |
| Loyalsoldier | 中国大陆 IP | 中国大陆 |
| DustinWin | 代理域名 | 其他地区及未知地址 |

- 未设置中国大陆时沿用 **其他地区及未知地址** 的出口。DustinWin 域名库匹配手动代理域名及地区分流下的 `wan_direct` 直连 DNS 分流规则；透明代理数据包转发按内核 `bt10_sb_{proxy,pxdom,direct}{4,6}` ipset 与目标 IP 判断。IP 归属可能与物理位置不同。
- 同时命中多个地区时，代理优先于直连。同类出口先按用户设置的地区顺序，再匹配大陆数据，最后匹配代理域名。这里的优先级不改变自定义规则的顺序。
- 补强规则使用表中对应的出口。保留配置升级后，请核对 **中国大陆** 和 **其他地区及未知地址** 的设置。

## 节点管理

- **搜索和批量操作。** 最多保存 32 个出口，每个可带一个中转。可按名称、协议、地址、中转或固定出口对应的地区搜索。筛选会取消隐藏项的勾选，**全选** 只选中当前列表。**批量测试** 逐个执行，点停止会先完成当前测试。点失败提示可查看原因。
- **单个或批量删除。** 先解除地区规则和 **其他地区及未知地址** 对该节点的引用，再点 **保存策略**。切回全局代理仍会保留引用。若保留其他节点，删除主节点前请先另选主节点。清空列表前须停用代理。删除操作直接提交。
- **编辑节点。** 草稿可跨页签保留，刷新或离开前请保存。已有的其他协议节点可切换、测试、分享和删除，若需修改请新建 VLESS 或 Hysteria 2 节点。

## 使用已有节点中转

在编辑页点 **添加中转**，从 **中转来源** 选择已有节点，或单独填写、导入。连接顺序为 **路由器 → 中转 → 出口 → 目标**。

- 自己和已带中转的节点不能再选作中转。同一服务器的两跳端口不能重叠，跳跃端口也会逐段检查。不同域名可能指向同一台服务器，请核对实际地址。
- 选择已有中转时需重新输入出口凭据。保存后，路由器保留一份独立的中转配置。以后修改或删除来源节点不会改变这条链路。要同步新密码，请重新选择来源并保存。
- Hysteria 2 和 VLESS QUIC 需要中转支持 UDP，其余 VLESS 传输需要中转支持 TCP。支持 UDP 的双跳链路会自动克隆 `<tag>-udp`（独立封顶 `multiplex` 池（继承协议默认 `h2mux`）或无 `multiplex`）与剥离 `multiplex` 的 `<via>-udp`，并仅在首跳 `<via>-udp` 为原生 UDP 承载时写入 `routing_mark=65536`；中转开启 `multiplex` 时，DoH 专用通道同步克隆无 `multiplex` 的 `relay-dns`。

## 节点参数

可直接粘贴[小火箭导出的 VLESS 链接](sharing.md#小火箭导入)。直连出口或两跳中的中转是路由器连接的第一跳，不能用 53 或 853 端口。VLESS 通过 TCP 传输时可启用 TCP Fast Open，QUIC 不使用此项。

| 协议 | 传输 | 可配置项 |
| --- | --- | --- |
| VLESS | TCP | TLS 或 REALITY、uTLS 指纹、SNI、Vision 流控 |
| VLESS | WebSocket | 路径、Host、额外请求头、提前数据上限和请求头名称 |
| VLESS | HTTP / HTTP/2 | 多个主机名、路径、请求方法、额外请求头和超时 |
| VLESS | gRPC | 服务名、空闲和探测超时。无活动流时探测仅完整 gRPC 内核生效 |
| VLESS | HTTPUpgrade | Host、路径和额外请求头 |
| VLESS | QUIC | TLS 1.3，默认协商 `h3` |
| Hysteria 2 | QUIC | 端口跳跃、固定或随机间隔、带宽、Salamander 或 Gecko 混淆、BBR 和 QUIC 窗口 |

- **ALPN** 默认由内核选择。启用 TLS 后可选择预设，或按优先顺序输入逗号分隔的协议标识。最多 32 项，每项 1–255 个可见 ASCII 字符，不得重复。WebSocket 和 HTTPUpgrade 通常用 `http/1.1`，gRPC 用 `h2`，QUIC 用 `h3`。
- **TLS 高级设置** 可固定证书公钥、设置版本范围、握手超时、密码套件及曲线。**网络与性能** 可限制转发的流量类型。VLESS 还提供 UDP 封装和多路复用；即使为 VLESS 开启多路复用，非 `443` 实时 UDP 也会自动经独立封顶池 `<tag>-udp` 转发，本地 DoH 则经无 `multiplex` 的 `proxy-dns` 转发。Vision 只用于启用 TLS 的 TCP 传输且不能同时开启多路复用。
- **Hysteria 2 端口跳跃** 接受 `8443, 20000-30000` 这样的列表，填写后按列表连接，单端口可留空。最多 32 段，不得重叠或占用 53、853、17891–17894。最短间隔 1 秒。带宽留空使用内核默认值，单向最高 10000 Mbps。

## 故障与凭据

| 现象 | 处理方法 |
| --- | --- |
| 测试失败 | 先检查校时和 AdGuard Home 过滤日志。测试经所选节点和中转访问 [HTTPS 204 端点](https://www.gstatic.com/generate_204)，由本机 AdGuard Home 解析，约 8 秒超时。证书、主机名与响应码都通过才显示耗时。此测试不衡量 UDP 性能。 |
| 已保存但通知失败 | 点 **重试应用**。无需重新保存。 |
| 启动失败或域名无法解析 | 检查端口、节点、JFFS 空间和系统日志。代理故障时上游 DoH 暂停，点 **停用代理** 可撤销代理规则并恢复直连 DoH，华硕 DHCP 保持运行。另见 [DNS 排查](../network.md#排查问题)。 |

节点和开关保存在 `/jffs/bt10-singbox/profile.json`，运行配置位于 `/var/run/bt10-singbox/config.json`。目录权限 0700，文件权限 0600。密码和 UUID 在列表中隐藏，文件中以明文保存，请保护好备份。更改服务器、账号、TLS 或传输参数后需重新输入凭据。

[IP Geolocation by DB-IP](https://db-ip.com/) · [地区库说明](../../asuswrt/release/src/router/singbox/geo/SOURCES.md)
