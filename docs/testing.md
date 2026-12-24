# 回归测试

[返回首页](../README.md) · [构建与组件来源](build.md) · [更新与存储](updates.md)

## BT10 出厂设置

从仓库根目录运行以下命令。将 `ROOTFS` 设为解包后的固件根目录。脚本用 Python 3 标准库读取 ARM 共享库中的 `router_defaults`，可检查已去除调试符号的固件。

```bash
python3 -B tools/test-bt10-defaults.py --lib "${ROOTFS:?}/usr/lib/libshared.so"
```

[默认表检查](../tools/test-bt10-defaults.py)覆盖系统、防火墙、网络监控、NAT、QoS、无线和 WPS。实机还需分别检查恢复出厂后的[默认值](network.md#出厂设置)和保留设置升级后的自定义值。重点验证 PPPoE 向导、地区设置和 AiMesh 配对后的变化。

向上面的命令追加 `--r34 /path/to/r34/usr/lib/libshared.so` 可逐项比较 R34 的 1,591 条记录。除 R36 新增的四个默认值为 0 的配置项，还会检查旧记录的顺序、重复项、值和字段元数据。

## R38 配置和管理页逐项复测

以解包后的 R37 为对照。将 `R37` 和 `ROOTFS` 指向两份可信的解包目录，`CC` 指向 BT10 SDK 的 ARM 编译器。需安装 QEMU 用户态的 `qemu-arm`、Python Playwright、Chromium 和 Node.js。以下命令从仓库根目录运行，不连接路由器。

```bash
CC=/path/to/arm-linux-gcc python3 -B tools/test-bt10-config-matrix.py "${R37:?}" "${ROOTFS:?}" --out settings.csv
python3 -B tools/test-bt10-page-matrix.py "$ROOTFS/www" --baseline "$R37/www" --out pages
python3 -B tools/test-bt10-oem-forms.py "$ROOTFS/www"
node tools/test-bt10-menu.cjs "$R37/www" "$ROOTFS/www"
node tools/test-bt10-forms.cjs "$ROOTFS/www"
CC=cc python3 -B asuswrt/release/src/router/singbox/tests/pc_schedule.py
```

| 入口 | 验收范围 | 局限 |
|---|---|---|
| [配置表](../tools/test-bt10-config-matrix.py) | 逐行对照四张表的顺序、默认值、字段属性和八组环境下的 ARM 查询结果。扩展无线单元和第一访客网络。对默认表和状态表中除 `rc_service` 外的字段执行长度边界检查 | 模拟 NVRAM 和加密分派。长度通过不保证取值符合业务要求。CSV 只导出键名、长度和计数 |
| [页面结构](../tools/test-bt10-page-matrix.py) | 清点 ASP、HTM、HTML 文件，比较原生表单、字段归属、默认值和静态选项。逐项改变控件、检查 FormData、恢复原状态 | 禁用页面脚本和网络。没有原生控件的文件只清点。空选择框使用临时选项 |
| [原厂页面逻辑](../tools/test-bt10-oem-forms.py) | 运行真实表单和脚本片段，测试向导、IPv6、端口冲突、设备图、VPN、WebDAV、AiCloud、关闭和重开。对照主路由、AP、节点和其他机型分支 | 模拟路由器状态、接口和导航。实际服务联动另作测试 |
| [家长时间表](../asuswrt/release/src/router/singbox/tests/pc_schedule.py) | 使用原厂日程解析器和规则生成器检查设备次序、跨周、停用时段和空列表 | 规则生成层不发送数据包。真实内核规则和代理链路需运行下文网络回归 |

R38 的多链路测试枚举 6 个节点的 720 种离开顺序，检查槽位、计时器、决策顺序和各自的冷却状态。另测多链路设备地址变更、重复离开、三频节点在两次采样间加入以及单节点恢复失败后的重试。

## 低延迟队列与回程

在仓库根目录运行。需要 Linux、C 编译器、Python 3、json-c 开发包、Python Playwright 和 Chromium。若使用 SDK 的 json-c，请将 `JSON_C_FLAGS` 指向实际头文件目录和静态库。前两项以主机接口替代 NVRAM 和驱动，执行实际的管理页、状态处理器和 SmartHaul 代码。管理页测试默认读取源码，指定 `BT10_WWW="$ROOTFS/www"` 可改测打包后的页面和脚本。

```bash
python3 -B tools/test-bt10-latency-ui.py
python3 -B asuswrt/release/src/router/rc/tests/bt10_mlo_latency.py
out=$(mktemp -d)
cc -O2 -Wall -Wextra -Werror tools/test-bt10-sqm-policy.c -o "$out/policy"
cc -O2 -Wall -Wextra -Werror tools/test-bt10-sqm.c -o "$out/queues"
"$out/policy"
```

以下两项在隔离 Linux 虚拟机内以 root 运行，测试程序会再创建独立的网络与挂载命名空间。需要 `/usr/sbin/ip`、`/usr/sbin/tc`，以及 veth、IFB、HTB、FQ-CoDel、CAKE、ingress、matchall 和 mirred。网络和挂载命名空间均可用时也可分别加 `unshare -Ur` 以普通用户执行。

```bash
"$out/queues"
"$out/policy" --netns
```

队列回归发送 IPv4 和 IPv6 报文，检查跨接口重定向、入口队列被接管、非默认过滤链、IFB 改名与编号复用、状态文件异常、速率更新和部分失败撤销。测试在 HTB 与 CAKE 安装和拆除的 28 个位置强制终止工作进程，再用独立进程的状态验证恢复。策略测试模拟连续过载和绕过，再启动实际控制进程，检查原厂 QoS 变化和退出。另按[低延迟说明](latency.md)在 BT10 验证实际流量覆盖和满载延迟，记录丢包和吞吐。软件仿真无法替代硬件卸载、无线驱动和双机配对验收。

R37 新增外部限速和分类器变更、IFB 入口与目标替换、CPU 保护后的看门狗接管、Gear Accelerator 冲突和连贯采样测试。无线夹具模拟统计缺失、固定锚点、空链路通知和停止计时器失败后的再次加入。

### ARM 4.19 兼容性回归

BT10 的 Linux 4.19 按句柄删除 matchall 规则会返回 `EOPNOTSUPP`，仅跑新版内核会漏掉这个故障。用 [ARM 4.19 测试脚本](../tools/test-bt10-arm419.sh) 复测。脚本将解包固件中的 `ip`、`tc` 和运行库放进没有外部网卡的临时 ARMv7 虚拟机。它使用通用 Debian 内核，无法验证博通驱动和真实无线链路。

准备 QEMU system ARM、GNU cpio、dpkg-deb、BT10 工具链、静态 ARMv7 BusyBox 和 [Debian 4.19.304-1 armmp 内核包](https://archive.debian.org/debian-security/pool/updates/main/l/linux/linux-image-4.19.0-26-armmp_4.19.304-1_armhf.deb)。脚本会核对内核包的 SHA-256。将 `ARMCC` 指向 SDK 的 `arm-linux-gcc`，使用完整路径。将 `ARM_BUSYBOX` 和 `ARM_KERNEL_DEB` 指向对应文件。

```bash
ARMCC="${ARMCC:?}" bash tools/test-bt10-arm419.sh "${ROOTFS:?}" "${ARM_BUSYBOX:?}" "${ARM_KERNEL_DEB:?}"
```

## AiMesh 无线组网

以下测试用本地 C 编译器编译固件的信道设置代码，模拟首次启动、完成向导、重启、保留配置升级、切换到节点模式和写入失败后的重试。

```bash
python3 -B tools/test-bt10-onboarding.py
```

双机测试按[无线组网步骤](network.md#aimesh-无线组网)操作。分别记录能否发现、能否加入、节点重启后能否重新上线。另行验证主路由完成向导后默认使用 2.4 GHz 信道 11、20 MHz，保留配置升级后沿用已选信道。

## 管理页、IPTV 和传统访客网络表单

在仓库根目录使用 Node.js 运行校验测试，分别检查源码和固件内的页面。覆盖 AiCloud、AiDisk、IPTV 组播代理与 AdGuard Home 的端口冲突、账号解锁时草稿隔离、旧版 OpenVPN 访问模式回读以及 TCP 与 UDP 的区别。测试覆盖三个 IPTV VLAN ID 字段以及访客网络上下行限速的粘贴、边界和停用场景。

```bash
node tools/test-bt10-forms.cjs
node tools/test-bt10-forms.cjs "${ROOTFS:?}/www"
node tools/test-bt10-menu.cjs "${R36_ROOTFS:?}/www" "${ROOTFS:?}/www"
```

菜单差分使用两份已解包的网页资源。R36 对照应包含 25 份语言词典。比较八种角色与网络配置的菜单、隐藏项及本地页面是否存在。该检查不能替代真实页面提交测试。

## Instant Guard 访客升级

在仓库根目录运行以下测试。合成的访客列表覆盖旧格式、已有访问权限、混合版本、未知字段和接近 NVRAM 上限的记录。每个样本连续执行两次初始化逻辑，第二次不得重复写入。

```bash
python3 tools/test-bt10-ig.py
CC="${ARMCC:?}" IG_RUNNER="qemu-arm -L ${ROOTFS:?}" python3 tools/test-bt10-ig.py
```

## 定时重启

在仓库根目录运行以下测试。它用本地 C 编译器编译实际调度回调，以计数器替代重启信号，模拟每周和每月计划。遇到升级、重启或两者同时进行时，调度器应跳过当前请求并保留下一次检查。标记清除后，只有命中计划时间才可发出重启请求。

```bash
python3 -B tools/test-bt10-reboot-schedule.py
```

## 固件更新限制与发布脚本

在仓库根目录运行。以下测试使用离线数据，依赖 Linux、Python 3 和 C 编译器，无需连接路由器。第一项检查保留旧设置升级时的行为、强制升级标志、更新命令和下载类别。第二项编译管理后台的 BT10 双镜像上传分支，模拟写入与启动槽位选择的成功和失败，检查完成标记、返回状态和原厂选槽规则。后两项检查主程序与规则发布。

```bash
python3 -B tools/test-bt10-update-policy.py
python3 -B tools/test-bt10-upgrade-result.py
python3 -B tools/test-bt10-core-publisher.py
python3 -B tools/test-bt10-rules-publisher.py
```

## AdGuard Home 与网络

在 Linux x86_64 上从仓库根目录运行。按[构建准备](build.md#构建准备)安装依赖。测试使用相同源码编译的 BT10 版 AdGuard Home 和本地模拟上游。账号测试另需 libjson-c-dev、libssl-dev 和支持 bcrypt 的 libcrypt。浏览器测试使用 Python Playwright 和 Chromium。网络测试需要 OpenSSL、`iproute2`、`ping`、`sysctl`、`iptables-nft`、`ip6tables-nft`、C 编译器及允许 `unshare -Urn` 的 Linux 环境，规则只写入临时网络命名空间。

```bash
set -e
cd asuswrt/release/src/router
testdir=$(mktemp -d)
unset BT10_AGH_BINARY
export BT10_AGH_HOST_OUT="$testdir/AdGuardHome"
sh adguardhome/install.sh "$testdir/rootfs"
export ADGUARD_HOME="$BT10_AGH_HOST_OUT"
python3 adguardhome/tests/credentials.py
python3 adguardhome/tests/wan_ui.py
python3 adguardhome/tests/managed.py "$ADGUARD_HOME"
python3 adguardhome/tests/recovery.py "$ADGUARD_HOME"
python3 adguardhome/tests/subscriptions.py "$ADGUARD_HOME"
export BT10_AGH_SHARE="$testdir/rootfs/usr/share/adguardhome"
python3 adguardhome/tests/startup.py
python3 adguardhome/tests/dns_switch.py
python3 adguardhome/tests/dhcp/test.py
python3 adguardhome/tests/vpn.py
python3 adguardhome/tests/failback.py
python3 adguardhome/tests/doh.py "$ADGUARD_HOME"
python3 adguardhome/tests/smoke.py "$ADGUARD_HOME"
python3 adguardhome/tests/network.py "$ADGUARD_HOME"
```

- [启动测试](../asuswrt/release/src/router/adguardhome/tests/startup.py) 验证首次校时地址选择。[订阅测试](../asuswrt/release/src/router/adguardhome/tests/subscriptions.py) 使用隔离网络和本地订阅源，验证未校时启动、部分失败重试、重启和用户设置。[DoH 测试](../asuswrt/release/src/router/adguardhome/tests/doh.py) 在隔离网络中用测试证书模拟 3 个上游和 6 个引导地址，检查 DNSSEC 请求标志、速率设置、日志和统计周期，以及实际写入。
- [DHCP 回归测试](../asuswrt/release/src/router/adguardhome/tests/dhcp/test.py) 提取实际的华硕配置生成函数并模拟 NVRAM，检查主路由的出厂默认值、普通启动、恢复出厂和 HTTPS 证书地址参数。可额外传入主机版 dnsmasq 路径，用 `--test` 检查生成的配置。
- [解析和过滤测试](../asuswrt/release/src/router/adguardhome/tests/smoke.py) 检查配置、正常域名、广告域名、DNS 协议、DHCP 端口和管理接口访问限制。
- [网络测试](../asuswrt/release/src/router/adguardhome/tests/network.py) 用实际监听地址和防火墙生成函数测试主网、访客网、WAN 桥和模拟 VPN 接口，核查服务中断、移除 NAT 后的 53、853 和对照端口。还会从各独立接口访问本机和主 LAN 地址，检查双栈 TCP 17300 的管理边界。主机单组命名空间把测试进程组映射为 0，仅用于客户端路径验证。
- [VPN 配置测试](../asuswrt/release/src/router/adguardhome/tests/vpn.py) 核对 PPTP、IPsec、WireGuard 的地址和 DNS 配置，以及 OpenVPN 自定义推送中的旧版 DNS、DNS6 和新版 `dns server` 选项。[双 WAN 测试](../asuswrt/release/src/router/adguardhome/tests/failback.py) 用两条隔离链路验证回切逻辑和路由清理。
- 可运行 `python3 adguardhome/tests/dhcp/ipv6.py /path/to/dnsmasq` 验证真实 RA 和 DHCPv6 报文。程序需支持 DHCPv6 和 RA，使用 ARM 二进制时可传入调用 QEMU 的可执行包装脚本。

## ARM 目标验证

从上述 `router` 目录运行以下命令。`IPTABLES_DIR` 指向交叉编译的 `iptables-1.4.x` 目录或包含 `usr/sbin/xtables-multi` 和 `usr/lib/xtables` 的安装目录。`ARM_SYSROOT` 为 ARM softfp 工具链的 sysroot。

```bash
bash adguardhome/tests/xtables.sh "$IPTABLES_DIR" "$(command -v qemu-arm)" "$ARM_SYSROOT"
```

该脚本检查目标程序解析 IPv4/IPv6、TCP/UDP、REDIRECT、owner 和 IPsec policy 参数的行为。规则实际生效还依赖内核。此前在隔离的 ARMv7 Linux 6.12 虚拟机中使用 BT10 的 `rc` 启动器、iptables 安装包和 AdGuard Home，分别用 IPv4、IPv6 模拟上游验证主网、访客网及本机解析，并检查服务暂停、退出及 NAT 清空后的行为。另在隔离环境验证了 WireGuard 和 OpenVPN 隧道、PPTP 模拟接口和 IPsec ESP 数据包。未验证 PPTP 实际拨号、IKE 协商、Instant Guard 官方客户端或真机启动。

在 ARMv7 Debian Linux 4.19.304 虚拟机中，使用 iptables 1.4.12.2 测试 AdGuard Home 管理端口的 IPv4 和 IPv6 访问范围。先确认各接口都能连通两个测试端口。加载规则后，主网桥和本机能连接 TCP `17300`，独立访客桥、模拟 WAN 和路由型 VPN 接口受阻，对照端口 `17301` 仍可连接。此项测试使用模拟监听器。BT10 厂商内核 Linux 4.19.294 的验证范围为编译、符号和规则接口兼容性。

## sing-box 客户端与服务端

自定义 DoH 的回归分三部分。`config.py` 检查两组数据的校验、旧页面写入兼容和恢复默认。`ui.py` 在浏览器中检查排序、保存、重载及窄屏错误提示。`smart_dns.py` 在隔离网络里使用本地 HTTPS 上游，检查证书域名、路径、过滤、同出口重试和全部失败时的行为。

`ui.py` 用 Chromium 连到本机编译的配置处理器，覆盖首次接入模式、新版提示与升级确认、节点切换与测速行高、二维码图片导入、筛选与批量操作。测速回包和路由器状态使用模拟数据。`config.py` 和 `server.py` 另测批量请求的版本冲突、非法 ID、整批失败回滚及公网确认。

在 `asuswrt/release/src/router` 下运行。将 `SING_BOX` 指向上游 v1.14.11 的主机版可执行文件。主机需要 C 编译器、pkg-config、json-c 和 OpenSSL 开发包、openssl 命令、curl 和上述隔离网络工具，网页测试还需要 Python Playwright 和 Chromium。安装 Segno、zxing-cpp 和 Pillow 可运行二维码独立交叉验证。分享回连测试需要 zxing-cpp 和 Pillow，使用 Chromium 导出 PNG，从二维码独立重建客户端并在隔离网络连接服务端。可通过 `JSON_C_FLAGS` 指定用主机编译的 SDK json-c 头文件路径和静态库。透明代理测试使用 iptables-legacy，需要内核支持 IPv4 和 IPv6 TPROXY、策略路由及 MAC 匹配。

```bash
# ADGUARD_HOME 指向上面编译的主机版 AdGuard Home，联动测试需要 iptables-legacy-restore
python3 adguardhome/tests/dns_proxy.py "$SING_BOX" "$ADGUARD_HOME"
python3 adguardhome/tests/smart_dns.py "$SING_BOX" "$ADGUARD_HOME"
# 主程序下载测试需要 libcurl、json-c、OpenSSL 和 zlib 开发包
python3 singbox/tests/core_fetch.py
python3 singbox/tests/core_unpack.py
python3 singbox/tests/core_lifecycle.py
python3 singbox/tests/core_activation.py
python3 singbox/tests/config.py "$SING_BOX"
python3 singbox/tests/health.py "$SING_BOX"
python3 singbox/tests/health_udp.py "$SING_BOX"
python3 singbox/tests/fast.py
python3 singbox/tests/outbound.py "$SING_BOX"
node singbox/tests/links.js
python3 singbox/tests/outbound_ui.py "$SING_BOX"
# 可在命令末尾追加 ARMv7 主程序路径，通过 qemu-arm 验证相同的连接
python3 singbox/tests/transport_network.py "$SING_BOX"
python3 singbox/tests/server.py "$SING_BOX"
python3 singbox/tests/server_keys.py "$SING_BOX"
python3 singbox/tests/server_network.py "$SING_BOX"
python3 singbox/tests/proxy.py "$SING_BOX"
SB_TEST_TPROXY=1 python3 singbox/tests/regions_network.py "$SING_BOX"
python3 singbox/tests/listeners.py
python3 singbox/tests/rc_network.py "$SING_BOX"
# 在隔离来宾内加载 xt_time 和 xt_TCPMSS，保留同一源码树下的 rc 目录
SB_TEST_PARENTAL=1 python3 singbox/tests/rc_network.py "$SING_BOX"
# 在另行安装了 ipset、xt_set、hash:net 与 /usr/share/sing-box/{geo,feeds} 的隔离环境再运行
SB_TEST_IPSET=1 python3 singbox/tests/rc_network.py "$SING_BOX"
python3 singbox/tests/ui.py "$SING_BOX"
python3 singbox/tests/notify.py "$SING_BOX"
python3 singbox/tests/qr.py
python3 singbox/tests/share_network.py "$SING_BOX"
python3 singbox/tests/probe.py "$SING_BOX"
```

使用下列可选测试验证第三方客户端互通。将 `MIHOMO` 和 `HYSTERIA` 指向[主机版 Mihomo](https://github.com/MetaCubeX/mihomo/releases/tag/v1.19.35) 和 [Hysteria 2 官方 CLI](https://github.com/apernet/hysteria/releases/tag/app%2Fv2.14.1)。测试在隔离的 Linux 网络命名空间中创建临时凭据和服务端，无需配置真实节点。

```bash
python3 -B singbox/tests/mihomo_network.py "$SING_BOX" "$MIHOMO"
python3 -B singbox/tests/hysteria_client.py "$SING_BOX" "$HYSTERIA"
```

## 地区库与补强规则

仍在 `asuswrt/release/src/router` 下运行。使用主机版 sing-box、libcurl、zlib、OpenSSL、json-c 的开发文件和 Python 3。将 `DBIP_CSV` 指向 [复现说明](../asuswrt/release/src/router/singbox/geo/SOURCES.md) 中固定的 2026-12 CSV.gz 文件。测试在临时目录中回放归档和模拟月份，无需等待下月，也不会改动真实设备的时间。

```bash
python3 -B singbox/feeds/verify.py "$SING_BOX"
python3 -B singbox/tests/feeds.py
python3 -B singbox/tests/geo_fetch.py
python3 -B singbox/tests/geo_convert.py "$SING_BOX" "$DBIP_CSV"
python3 -B singbox/tests/geo_update.py "$SING_BOX" "$DBIP_CSV"
```

### 本地复现规则发布

回到仓库根目录，将 `DIST` 指向已有的 `bt10-rules` 分支检出目录。运行[发布脚本](../tools/publish-bt10-rules.py)会更新该目录的文件，不会提交或推送。请勿从空目录重新生成已有分支，否则会丢失补强规则版本记录。

```bash
python3 tools/publish-bt10-rules.py "$DIST" dbip
python3 tools/publish-bt10-rules.py "$DIST" feeds
```

[IP Geolocation by DB-IP](https://db-ip.com/)
