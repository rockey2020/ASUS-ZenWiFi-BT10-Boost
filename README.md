# ASUS ZenWiFi BT10 Boost

本项目基于 [华硕 ZenWiFi BT10 官方 GPL 源码](asuswrt/)，在 BT10 作为主路由时使用 **AdGuard Home 处理 DNS 和广告过滤**。华硕原有的 dnsmasq 继续分配 IP 地址。AP 模式和 AiMesh 子节点不启动这套 DNS 服务。

这是源码集成版本。已交叉编译 U-Boot、Linux 4.19 内核及模块，成功链接 ARM 版路由控制程序 `rc`。已验证 AdGuard Home 的安装和隔离网络中的 DNS 行为。完整固件打包、分区容量、签名、启动及 BT10 真机联网仍需验证。

## 版本与来源

| 组件 | 集成版本 | 来源 |
| --- | --- | --- |
| ASUSWRT | 3.0.0.6.102_39437 | [华硕支持页](https://www.asus.com/supportonly/zenwifi%20bt10/helpdesk_download/) · [GPL 压缩包](https://dlcdnets.asus.com/pub/ASUS/wireless/ZenWiFi%20BT10/GPL_BT10_300610239437.zip) |
| AdGuard Home | v1.0.3，2026-12-22 核对的最新稳定版 | [官方发行版](https://github.com/AdguardTeam/AdGuardHome/releases/tag/v1.0.3) · [本仓库内的程序、对应源码和配置](asuswrt/release/src/router/adguardhome/) |
| AdGuard DNS filter | 1.0.90.88 | [来源记录](asuswrt/release/src/router/adguardhome/SOURCES.txt) · [校验值](asuswrt/release/src/router/adguardhome/SHA256SUMS) |

原始华硕 ZIP 的 SHA-256 为 `549c01e23d3f7dc9e290bc9ab229e67214c5cd2f1bfdbc1f8c44a911b24b24c9`。可用 `git log --oneline` 找到独立的原始导入提交 `98ae5f2d8` 和 AdGuard Home 集成提交 `952cf82c2`。

## DNS 与地址分配

| 功能 | BT10 主路由上的行为 |
| --- | --- |
| DHCP 与 IPv6 地址通告 | 沿用华硕的地址池、网关、租期、静态绑定和通告机制。IPv4 下发本子网路由器的地址。IPv6 的 RA RDNSS 和 DHCPv6 选项 23 均使用各接口的链路本地地址，适用于全局前缀、ULA 和两者共存的网络。AdGuard Home 的 DHCP 关闭。 |
| 路由器自身的解析 | 系统解析器指向 `127.0.0.1`。本机程序显式指定其他 DNS 时，IPv4 和 IPv6 的 TCP/UDP 53 请求重定向到回环地址。AdGuard Home 沿用 root 用户运行，使用专属主组 `45353` 访问上游。请勿将这个组分配给其他程序。 |
| 主网与访客网 | 主网和启用的 SDN 共用 AdGuard Home。dnsmasq 设置 `port=0`，停止提供 DNS。华硕管理界面的相关 DNS 设置已隐藏或禁用。 |
| VPN 服务端 | 处理 WireGuard、OpenVPN、PPTP 和 IPsec 服务端的 DNS。Instant Guard 可单独启用。保留原有 VPN 地址分配机制。WireGuard 分流配置会补充到 DNS 地址的必要主机路由。升级后请重新导出并导入客户端配置，已连接的客户端需重新连接。 |
| 手动指定 DNS | 主网、访客网以及受管 VPN 入口的 TCP/UDP 53 查询转交本机。防火墙限制直接转发至外部 53 和 853 端口，阻断标准端口的 DoT/DoQ。普通 WAN 入口不能访问 DNS 服务。 |
| 故障处理 | 服务退出或监听地址变化时，看门狗请求重启。服务不可用时解析中断，防火墙阻止普通程序直连外部 53 和 853 端口。DHCP 仍由 dnsmasq 负责。 |

**双 WAN 回切**使用绑定候选接口的 IPv4 ICMP 探测。启用 Ping 时优先使用配置的探测目标，目标为空或只启用 DNS 检测时使用 `1.1.1.1`。此地址仅接收连通性探测。探测期间用独立策略路由表 `10530`，共享 DNS 缓存命中不会触发回切。如果运营商或目标屏蔽 ICMP，自动回切可能推迟。可将 Ping 目标设为该线路能稳定访问的 IPv4 地址。

默认上游为 [AdGuard 公共 DNS 的默认过滤服务](https://adguard-dns.io/en/public-dns.html)，使用明文 DNS，地址为 `94.140.14.14`、`94.140.15.15`、`2a10:50c0::ad1:ff` 和 `2a10:50c0::ad2:ff`。上游会收到转发的查询。若所在网络无法访问这些地址，请在构建前修改 [AdGuardHome.yaml](asuswrt/release/src/router/adguardhome/AdGuardHome.yaml) 中的 `upstream_dns` 和 `bootstrap_dns`。保留模板里的 `bind_hosts: [127.0.0.1]`，启动时会加入实际 LAN 地址。

- 固件内置过滤规则，首次启动无须联网下载。AdGuard Home 每 24 小时检查更新。运行数据在 `/var/run/adguardhome`，重启后从内置规则重新开始。程序版本固定，升级需更新软件包和校验值后重新构建。
- 关闭查询日志、统计、家长控制与安全搜索。管理接口仅监听 `127.0.0.1:17300`，没有可用的默认登录密码，不向局域网开放独立面板。
- 已有设备需续租或重连才能取得新 DNS。dnsmasq 停止解析后，动态 DHCP 租约中的主机名不会自动成为 DNS 记录。手动绑定的 IP 仍然有效。
- HTTPS 上的 DoH、客户端自行建立的外部加密隧道、分流时未经过 BT10 的请求、同一二层网络中直接访问其他设备的流量不在端口重定向范围内。启用严格私人 DNS 的客户端可能因 853 被阻断而无法解析。

## 构建准备

BT10 的构建目标是 `96766GW.BT10`，用户空间使用 32 位 ARM softfp。构建阶段由 [dnsmasq-install](asuswrt/release/src/router/Makefile) 调用 [install.sh](asuswrt/release/src/router/adguardhome/install.sh)，校验并安装官方 Linux ARMv7 程序和规则。无需在线下载 AdGuard Home，也无需在路由器上安装 Go。

官方包里 `asuswrt/release/src-rt-5.04behnd.4916/toolchains/brcm/` 下的三个 GCC 10.3 压缩包只有 Git LFS 指针。此处使用 [Asuswrt-Merlin/am-toolchains](https://github.com/Asuswrt-Merlin/am-toolchains) 的同版本工具链进行验证，尚未确认其与华硕原始二进制逐字节一致。

建议在单独的 Linux x86_64 环境用普通用户执行。验证环境为 Debian 13。参考 [华硕依赖说明](asuswrt/README.TXT) 准备 GNU Make、GCC/G++、Bash、Git、Python 3、Autoconf、Automake、Libtool、Flex、Bison、gawk、bc、CMake、gettext、rsync、cpio、设备树编译器、U-Boot 工具及 ncurses、zlib、LZO、UUID、libelf 等开发包。

在本仓库根目录用 Bash 执行以下命令。工具链和构建目录需放在仓库以外，使用不含空格的路径。

```bash
git clone --filter=blob:none --sparse https://github.com/Asuswrt-Merlin/am-toolchains.git "$HOME/am-toolchains"
git -C "$HOME/am-toolchains" sparse-checkout set \
  brcm-arm-hnd/crosstools-{arm_softfp,arm,aarch64}-gcc-10.3-linux-4.19-glibc-2.32-binutils-2.36.1
git -C "$HOME/am-toolchains" checkout --detach 534d20bd56e90838e4aeeacfcd9cb80199545ac1
tools/prepare-bt10.sh "$HOME/bt10-build" "$HOME/am-toolchains/brcm-arm-hnd"
"$HOME/bt10-build/bt10-make" bt10
```

[准备脚本](tools/prepare-bt10.sh) 复制本地 Git 的当前提交，恢复 Git 未保存的空目录，并在副本里替换固定工具链路径。未提交的修改不会被复制。主机 GCC 14 及以上版本会使用兼容旧源码的主机编译参数。构建入口为 `asuswrt/release/src-rt-5.04behnd.4916` 下的 `make SHELL=/bin/bash bt10`。华硕的构建过程会改写文件和 Git 标签，建议保留独立副本。

### 已验证的构建范围

在设置 BT10 配置并准备依赖后，分别验证了 `kernelbuild`、`mk-rc` 和 `dnsmasq-install` 等目标。内核包含双栈 REDIRECT、owner 和 IPsec policy 匹配支持。BT10 使用 iptables 1.4.12.2，构建会额外安装 `libip6t_REDIRECT.so`。QEMU 的 ARM 动态加载器可从构建目录解析 `rc` 需要的共享库。安装后的 ARMv7 版 AdGuard Home 也已在 QEMU 下运行测试。以上是分阶段验证，尚未完成从干净检出到整机镜像的全流程构建。

## 运行回归测试

在 Linux x86_64 上从仓库根目录运行。测试使用主机版 AdGuard Home 和本地模拟上游。网络测试需要 `iproute2`、`ping`、`sysctl`、`iptables-nft`、`ip6tables-nft`、C 编译器及允许 `unshare -Urn` 的 Linux 环境，规则只写入临时网络命名空间。

```bash
set -e
cd asuswrt/release/src/router
testdir=$(mktemp -d)
sh adguardhome/install.sh "$testdir/rootfs"
python3 adguardhome/tests/dhcp/test.py
python3 adguardhome/tests/vpn.py
python3 adguardhome/tests/failback.py
curl -fL https://github.com/AdguardTeam/AdGuardHome/releases/download/v1.0.3/AdGuardHome_linux_amd64.tar.gz -o "$testdir/agh.tgz"
echo "a0c599480f511178abec1fe1c05a7a7656a9772611618f1968243bd62ccabd2e  $testdir/agh.tgz" | sha256sum -c -
tar -xzf "$testdir/agh.tgz" -C "$testdir"
python3 adguardhome/tests/smoke.py "$testdir/AdGuardHome/AdGuardHome"
python3 adguardhome/tests/network.py "$testdir/AdGuardHome/AdGuardHome"
```

- [DHCP 回归测试](asuswrt/release/src/router/adguardhome/tests/dhcp/test.py) 提取实际的华硕配置生成函数并模拟 NVRAM。可额外传入主机版 dnsmasq 路径，用 `--test` 检查生成的配置。
- [解析和过滤测试](asuswrt/release/src/router/adguardhome/tests/smoke.py) 检查配置、正常域名、广告域名、DNS 协议、DHCP 端口和管理接口访问限制。
- [网络测试](asuswrt/release/src/router/adguardhome/tests/network.py) 用实际监听地址和防火墙生成函数测试主网、访客网、WAN 桥和模拟 VPN 接口，核查服务中断、移除 NAT 后的 53、853 和对照端口。主机单组命名空间把测试进程组映射为 0，仅用于客户端路径验证。
- [VPN 配置测试](asuswrt/release/src/router/adguardhome/tests/vpn.py) 核对 PPTP、IPsec、WireGuard 的地址和 DNS 配置，以及 OpenVPN 自定义推送中的旧版 DNS、DNS6 和新版 `dns server` 选项。[双 WAN 测试](asuswrt/release/src/router/adguardhome/tests/failback.py) 用两条隔离链路验证回切逻辑和路由清理。
- 可运行 `python3 adguardhome/tests/dhcp/ipv6.py /path/to/dnsmasq` 验证真实 RA 和 DHCPv6 报文。程序需支持 DHCPv6 和 RA，使用 ARM 二进制时可传入调用 QEMU 的可执行包装脚本。

### ARM 目标验证

从上述 `router` 目录运行以下命令。`IPTABLES_DIR` 指向交叉编译的 `iptables-1.4.x` 目录或包含 `usr/sbin/xtables-multi` 和 `usr/lib/xtables` 的安装目录。`ARM_SYSROOT` 为 ARM softfp 工具链的 sysroot。

```bash
bash adguardhome/tests/xtables.sh "$IPTABLES_DIR" "$(command -v qemu-arm)" "$ARM_SYSROOT"
```

该脚本检查目标程序解析 IPv4/IPv6、TCP/UDP、REDIRECT、owner 和 IPsec policy 参数的行为。规则实际生效还依赖内核。交叉验收在隔离的 ARMv7 Linux 6.12 虚拟机中使用 BT10 的 `rc` 启动器、iptables 安装包和 AdGuard Home，分别用 IPv4、IPv6 模拟上游验证主网、访客网及本机解析，并检查服务暂停、退出及 NAT 清空后的行为。BT10 的 Linux 4.19 内核验证范围为编译、符号和规则接口兼容性。另在隔离环境验证了 WireGuard 和 OpenVPN 隧道、PPTP 模拟接口和 IPsec ESP 数据包。未验证 PPTP 实际拨号、IKE 协商、Instant Guard 官方客户端、完整镜像或真机启动。

## 许可证

根目录 [LICENSE](LICENSE) 保留仓库原有授权。华硕和其他第三方代码遵循各自许可证，见 [ASUSWRT 授权说明](asuswrt/License)、各源码目录及 [AdGuard Home 和过滤规则许可证](asuswrt/release/src/router/adguardhome/licenses/)。
