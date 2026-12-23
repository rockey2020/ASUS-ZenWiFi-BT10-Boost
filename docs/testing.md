# 回归测试

[返回首页](../README.md) · [构建与组件来源](build.md) · [更新与存储](updates.md)

## BT10 出厂设置

从仓库根目录运行以下命令。将 `ROOTFS` 设为解包后的固件根目录。脚本用 Python 3 标准库读取 ARM 共享库中的 `router_defaults`，可检查已去除调试符号的固件。

```bash
python3 -B tools/test-bt10-defaults.py --lib "${ROOTFS:?}/usr/lib/libshared.so"
```

[默认表检查](../tools/test-bt10-defaults.py)覆盖系统、防火墙、网络监控、NAT、QoS、无线和 WPS。实机还需分别检查恢复出厂后的[默认值](network.md#出厂设置)和保留设置升级后的自定义值。重点验证 PPPoE 向导、地区设置和 AiMesh 配对后的变化。

## 智能低延迟

控制器回放检查空闲基线、突发、上下行判断、速率边界、过载退出和恢复。界面测试同时接受从固件解出的 `www/QoS_EZQoS.asp` 路径作为可选参数。无线回放用模拟的驱动报告和 Unix 套接字运行实际 SmartHaul 逻辑，需要 json-c 开发包。

```bash
cc -std=gnu99 -Wall -Wextra -Werror tools/test-bt10-latency.c -o /tmp/test-bt10-latency
/tmp/test-bt10-latency
node tools/test-bt10-latency-ui.cjs
python3 -B asuswrt/release/src/router/rc/tests/bt10_mlo_latency.py
```

在支持网络和挂载命名空间、veth、IFB、HTB、FQ-CoDel、ingress、matchall、mirred 的隔离 Linux 虚拟机内，以 root 运行以下测试。需提供 `/usr/sbin/ip`、`tc`、`iptables`、`ip6tables` 及其 DSCP、comment、CLASSIFY 支持。测试创建独立网络和临时目录。第一项发送双栈测试帧，覆盖安装失败、外部队列、接口改名和同名重建。第二项模拟 NVRAM、流量计数、时钟与 ICMP 回包，运行真实控制器和队列命令。

```bash
cc -O2 -Wall -Wextra -Werror tools/test-bt10-sqm.c -o /tmp/test-bt10-sqm
/tmp/test-bt10-sqm
cc -O2 -Wall -Wextra -Werror -DBT10_TEST_XTABLES tools/test-bt10-latency-path.c -o /tmp/test-bt10-path
/tmp/test-bt10-path
```

**实机对照**　固定相同出口、终端位置和负载，分别在关闭和开启时测量。先在有线主网上空闲至少 30 秒，再分别持续上传、下载、双向传输各 60 秒。对比空闲和满载的 P50、P95、P99 往返延迟、丢包、吞吐及各核负载。每种条件至少重复三次。

1. 对照 `BT10 latency` 日志、`tc -s qdisc show` 和 WAN 字节增量。由控制器管理的 HTB 与 FQ-CoDel 句柄为 `b710:` 和 `b711:`，下行接口为 `bt10ifb0`。核实已有 Adaptive QoS 的归属，另测硬件转发和 PPPoE。IPv6 使用独立物理接口时，需单独核对其路径。
2. 测试断线重连、手动带宽、旁路、关闭开关后的撤回，以及透明代理 TCP/UDP、IPv6、主节点故障阻断和广告过滤。分开记录 DNS 冷查询与已建立连接的小包延迟。
3. 对比主路由 Wi-Fi、子节点有线和子节点 Wi-Fi，再换用有线回程。记录 MLO 回程、两端实际 TID 映射和无线重试，验证首次组网、短时干扰、持续拥塞与恢复。虚拟机无法验证 Broadcom 硬件加速或射频效果。

## AiMesh 无线组网

以下测试用本地 C 编译器编译固件的信道设置代码，模拟首次启动、完成向导、重启、保留配置升级、切换到节点模式和写入失败后的重试。

```bash
python3 -B tools/test-bt10-onboarding.py
```

双机测试按[无线组网步骤](network.md#aimesh-无线组网)操作。分别记录能否发现、能否加入、节点重启后能否重新上线。另行验证主路由完成向导后默认使用 2.4 GHz 信道 11、20 MHz，保留配置升级后沿用已选信道。

## IPTV 和传统访客网络表单

在仓库根目录使用 Node.js 运行校验测试，分别检查源码和固件内的页面。测试覆盖三个 IPTV VLAN ID 字段以及访客网络上下行限速的粘贴、边界和停用场景。

```bash
node tools/test-bt10-forms.cjs
node tools/test-bt10-forms.cjs "${ROOTFS:?}/www"
```

## 定时重启

在仓库根目录运行以下测试。它用本地 C 编译器编译实际调度回调，以计数器替代重启信号，模拟每周和每月计划。遇到升级、重启或两者同时进行时，调度器应跳过当前请求并保留下一次检查。标记清除后，只有命中计划时间才可发出重启请求。

```bash
python3 -B tools/test-bt10-reboot-schedule.py
```

## 固件更新限制与发布脚本

在仓库根目录运行。以下测试使用离线数据，依赖 Linux、Python 3 和 C 编译器，无需连接路由器。第一项检查保留旧设置升级时的行为、强制升级标志、更新命令和下载类别，后两项检查主程序与规则发布。

```bash
python3 -B tools/test-bt10-update-policy.py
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
- [网络测试](../asuswrt/release/src/router/adguardhome/tests/network.py) 用实际监听地址和防火墙生成函数测试主网、访客网、WAN 桥和模拟 VPN 接口，核查服务中断、移除 NAT 后的 53、853 和对照端口。主机单组命名空间把测试进程组映射为 0，仅用于客户端路径验证。
- [VPN 配置测试](../asuswrt/release/src/router/adguardhome/tests/vpn.py) 核对 PPTP、IPsec、WireGuard 的地址和 DNS 配置，以及 OpenVPN 自定义推送中的旧版 DNS、DNS6 和新版 `dns server` 选项。[双 WAN 测试](../asuswrt/release/src/router/adguardhome/tests/failback.py) 用两条隔离链路验证回切逻辑和路由清理。
- 可运行 `python3 adguardhome/tests/dhcp/ipv6.py /path/to/dnsmasq` 验证真实 RA 和 DHCPv6 报文。程序需支持 DHCPv6 和 RA，使用 ARM 二进制时可传入调用 QEMU 的可执行包装脚本。

## ARM 目标验证

从上述 `router` 目录运行以下命令。`IPTABLES_DIR` 指向交叉编译的 `iptables-1.4.x` 目录或包含 `usr/sbin/xtables-multi` 和 `usr/lib/xtables` 的安装目录。`ARM_SYSROOT` 为 ARM softfp 工具链的 sysroot。

```bash
bash adguardhome/tests/xtables.sh "$IPTABLES_DIR" "$(command -v qemu-arm)" "$ARM_SYSROOT"
```

该脚本检查目标程序解析 IPv4/IPv6、TCP/UDP、REDIRECT、owner 和 IPsec policy 参数的行为。规则实际生效还依赖内核。交叉验收在隔离的 ARMv7 Linux 6.12 虚拟机中使用 BT10 的 `rc` 启动器、iptables 安装包和 AdGuard Home，分别用 IPv4、IPv6 模拟上游验证主网、访客网及本机解析，并检查服务暂停、退出及 NAT 清空后的行为。BT10 的 Linux 4.19 内核验证范围为编译、符号和规则接口兼容性。另在隔离环境验证了 WireGuard 和 OpenVPN 隧道、PPTP 模拟接口和 IPsec ESP 数据包。未验证 PPTP 实际拨号、IKE 协商、Instant Guard 官方客户端或真机启动。

## sing-box 客户端与服务端

自定义 DoH 的回归分三部分。`config.py` 检查两组数据的校验、旧页面写入兼容和恢复默认。`ui.py` 在浏览器中检查排序、保存、重载及窄屏错误提示。`smart_dns.py` 在隔离网络里使用本地 HTTPS 上游，检查证书域名、路径、过滤、同出口重试和全部失败时的行为。

`ui.py` 用 Chromium 连到本机编译的配置处理器，覆盖首次接入模式、新版提示与升级确认、节点切换与测速行高、二维码图片导入、筛选与批量操作。测速回包和路由器状态使用模拟数据。`config.py` 和 `server.py` 另测批量请求的版本冲突、非法 ID、整批失败回滚及公网确认。

在 `asuswrt/release/src/router` 下运行。将 `SING_BOX` 指向上游 v1.14.10 的主机版可执行文件。主机需要 C 编译器、pkg-config、json-c 和 OpenSSL 开发包、openssl 命令、curl 和上述隔离网络工具，网页测试还需要 Python Playwright 和 Chromium。安装 Segno、zxing-cpp 和 Pillow 可运行二维码独立交叉验证。分享回连测试需要 zxing-cpp 和 Pillow，使用 Chromium 导出 PNG，从二维码独立重建客户端并在隔离网络连接服务端。可通过 `JSON_C_FLAGS` 指定用主机编译的 SDK json-c 头文件路径和静态库。透明代理测试使用 iptables-legacy，需要内核支持 IPv4 和 IPv6 TPROXY、策略路由及 MAC 匹配。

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
python3 singbox/tests/rc_network.py "$SING_BOX"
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
