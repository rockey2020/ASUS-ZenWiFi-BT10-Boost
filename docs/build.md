# 构建与组件来源

[返回首页](../README.md) · [镜像空间与缓存](updates.md#固件空间) · [回归测试](testing.md)

> [!IMPORTANT]
> R38 以核对过 SHA-256 的 [R37 正式镜像](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/r37)为基线增量打包。重新编译 `rc`、`httpd` 和 `libshared.so`。其中 `httpd` 与 R37 逐字节相同。更新九个网页资源和两份构建标记。沿用 R37 的内核、ATF、U-Boot、设备树、无线驱动和其他未改动组件。启动包使用 SDK 演示密钥签名，未获华硕官方签名。[R38 正式包与验证记录](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/r38)
>
> 验收范围为代码检查、软件仿真和镜像回读。尚未验证从干净检出到可启动固件的完整流程，也未在 BT10 实机上验证升级校验、刷写、启动、无线回程、硬件加速和紧急恢复。无线组网成功的实机反馈来自 R31。
>
> R34 构建时调整了主机工具、链接依赖、网页处理和文件权限，还从同版本华硕升级包补入了 `/usr/sbin/dhd`、`/bin/FcStats.sh` 和 `/usr/sbin/public.pem`。R38 沿用这三个补件，源码树中未新增这些文件。

## 构建准备

**目标**为 `96766GW.BT10`，用户空间为 32 位 ARM softfp。建议在独立的 Linux x86_64 环境用普通用户构建。验证环境为 Debian 13。

- **依赖**见[华硕说明](../asuswrt/README.TXT)。准备 GNU Make、GCC/G++、Bash、Git、Python 3、curl、Autoconf、Automake、Libtool、Flex、Bison、gawk、bc、CMake、gettext、rsync、cpio、设备树编译器、U-Boot 工具及 ncurses、zlib、LZO、liblzma（Debian 的 liblzma-dev）、UUID、libelf 等开发包。ipset 生成配置时还需要 Libtool 的 ltdl.m4，Debian 可安装 libltdl-dev。
- **工具链**位于 `asuswrt/release/src-rt-5.04behnd.4916/toolchains/brcm/`。官方包中三个 GCC 10.3 压缩包只有 Git LFS 指针。测试使用 [Asuswrt-Merlin/am-toolchains](https://github.com/Asuswrt-Merlin/am-toolchains) 同版本工具链，未确认与原始二进制逐字节一致。
- **AdGuard Home** 使用 Go 1.27.5、Node.js 24、npm 和 GNU patch。首次编译需要能下载 Go 模块和 npm 锁定的依赖。[构建脚本](../asuswrt/release/src/router/adguardhome/build-bt10.sh) 校验仓库内的 `AdGuardHome-1.0.3.tar.gz`，应用 `bt10/native.patch`、`bt10/settings.go` 和 `bt10/subscriptions.go`，编译原生面板和 ARMv7 程序。
- **广告过滤列表**仅打包默认订阅配置。构建时无需下载任何列表。路由器校时后由 AdGuard Home 在线获取，详情见[网络说明](network.md#adguard-home-默认值)。

## 构建命令

在本仓库根目录用 Bash 执行以下命令。工具链和构建目录需放在仓库以外，使用不含空格的路径。

```bash
git clone --filter=blob:none --sparse https://github.com/Asuswrt-Merlin/am-toolchains.git "$HOME/am-toolchains"
git -C "$HOME/am-toolchains" sparse-checkout set \
  brcm-arm-hnd/crosstools-{arm_softfp,arm,aarch64}-gcc-10.3-linux-4.19-glibc-2.32-binutils-2.36.1
git -C "$HOME/am-toolchains" checkout --detach 534d20bd56e90838e4aeeacfcd9cb80199545ac1
tools/prepare-bt10.sh "$HOME/bt10-build" "$HOME/am-toolchains/brcm-arm-hnd"
"$HOME/bt10-build/bt10-make" bt10
```

[准备脚本](../tools/prepare-bt10.sh) 复制本地 Git 的当前提交，恢复 Git 未保存的空目录，并在副本里替换固定工具链路径。未提交的修改不会被复制。主机 GCC 14 及以上版本会使用兼容旧源码的主机编译参数。构建入口为 `asuswrt/release/src-rt-5.04behnd.4916` 下的 `make SHELL=/bin/bash bt10`。华硕的构建过程会改写文件和 Git 标签，建议保留独立副本。

## 打包与验证范围

本次增量构建在独立的 SDK 副本中运行。仓库没有原厂计数所用的 Git 标签 `asuswrt_3.0.0.6.102`。构建 R38 时在副本的 `shared/version.h` 中明确设置版本后缀 `39437-sb11411r38` 和代码提交短哈希，重新编译共享库，并通过 ARM 加载器检查管理页读取的版本。未修改或补造原厂标签。

构建阶段由 [dnsmasq-install](../asuswrt/release/src/router/Makefile) 调用 [install.sh](../asuswrt/release/src/router/adguardhome/install.sh)，编译并安装 BT10 版 AdGuard Home 和订阅配置。可通过 `BT10_AGH_BINARY` 指定上述脚本预编译的 ARMv7 程序。原版归档保留用于核验来源，不能替代受管版本。

[sing-box 安装脚本](../asuswrt/release/src/router/singbox/install.sh) 在构建机验证上游归档和许可证，安装规则与许可文件，并清理旧构建残留的可执行文件。固件内置下载器 `bt10-core`，运行时将校验通过的 sing-box 安装到 `/var/run/bt10-singbox/core/sing-box`。

已分阶段验证 `kernelbuild`、`mk-rc` 和 `dnsmasq-install` 等目标。内核提供双栈 REDIRECT、owner 和 IPsec policy 匹配。iptables 1.4.12.2 额外安装 `libip6t_REDIRECT.so`。QEMU ARM 动态加载器可解析 `rc` 所需的共享库，安装后的 ARMv7 AdGuard Home 已在 QEMU 下运行。

BT10 的 curl 配置步骤会等待 OpenSSL 放入临时安装目录。直接构建 `mk-rc` 和 `mk-httpd` 时也会先生成 zlib 头文件、构建 curl 并准备启用的链接库。旧版网页工具处理两个 Captive Portal 模板和 `calendar/jquery-ui.js` 的超长行时可能退出。BT10 在生成压缩脚本时跳过这三个不含词典标记的文件，保留原有的安装和裁剪步骤。

镜像使用以下无损压缩方案。

- BT10 的 NAND 启动包改用 U-Boot 已支持的 LZMA 压缩内核。保留 BT10 和 96766 回退设备树、U-Boot 设备树、ATF 和 U-Boot，省去 20 份其他板型的 Linux 设备树。
- [主机构建工具](../asuswrt/release/src-rt-5.04behnd.4916/hostTools/bt10-squashfs/)对 1 MiB 的 SquashFS 数据块试用多组 XZ 参数和 ARM BCJ 过滤，逐块保留最短结果。BT10 的内核增加相应的解码支持。该步骤会增加主机打包耗时。
- [内置地区规则](../asuswrt/release/src/router/singbox/geo/SOURCES.md)保留 SRS v2 和 zlib 格式，使用存储块交给外层 XZ 压缩。安装脚本核对原文件哈希和每个文件的解码内容。JFFS 上的定时更新仍使用原有格式。

## 内核与队列

BT10 的[机型构建配置](../asuswrt/release/src-rt/Makefile)将 **BBR** 和 **FQ** 编入内核。内核启动时将 TCP 默认拥塞控制设为 `bbr`，默认排队规则设为 `fq`。CUBIC 仍然可用。R36 保留 R34 内建的 HTB、FQ-CoDel、ingress、matchall、mirred 和 IFB，新增内建的 CAKE，供 [WAN 低延迟队列](latency.md)使用。其他机型沿用各自的配置。

BBR 作用于由路由器本机控制发送的 TCP 连接，例如 sing-box 建立的 TCP 出站连接。普通 NAT 转发的 TCP 拥塞控制由两端设备决定，UDP 和 QUIC 也不会因此改用内核 TCP BBR。华硕 QoS 可以为接口单独配置队列，多队列接口、虚拟接口和硬件加速路径也可能使用其他队列。

本版保留华硕 39437 的 **Linux 4.19.294**。Broadcom 的预编译 Wi-Fi 模块依赖厂商数据结构和内核符号，Tuxera 文件系统模块绑定该版本。上游 4.19 系列已停止维护。升级需要兼容新版内核的板级支持和驱动，并在 BT10 上验证启动、无线、交换及硬件转发。

可在构建主机执行以下命令检查生成的配置。

```sh
sh tools/check-bt10-bbr.sh "$HOME/bt10-build/asuswrt/release/src-rt-5.04behnd.4916/kernel/linux-4.19/.config"
```

在运行本固件的 BT10 上，无参数运行[只读检查脚本](../tools/check-bt10-bbr.sh)可核对内核配置、运行时默认值和接口队列。也可用下列命令查看，前两项预期依次为 `bbr` 和 `fq`。

```sh
cat /proc/sys/net/ipv4/tcp_congestion_control
cat /proc/sys/net/core/default_qdisc
tc qdisc show
```

## 版本与来源

| 组件 | 集成版本 | 来源 |
| --- | --- | --- |
| ASUSWRT | 3.0.0.6.102_39437 | [华硕支持页](https://www.asus.com/supportonly/zenwifi%20bt10/helpdesk_download/) · [GPL 压缩包](https://dlcdnets.asus.com/pub/ASUS/wireless/ZenWiFi%20BT10/GPL_BT10_300610239437.zip) |
| AdGuard Home | v1.0.3 | [官方发行版](https://github.com/AdguardTeam/AdGuardHome/releases/tag/v1.0.3) · [上游归档、BT10 修改与配置](../asuswrt/release/src/router/adguardhome/) |
| sing-box | 首次通过 jsDelivr 安装 v1.14.11，可单独升级稳定版 | [官方发行版](https://github.com/SagerNet/sing-box/releases/tag/v1.14.11) · [二进制、源码与校验说明](../asuswrt/release/src/router/singbox/SOURCES.md) |
| 地区分流 | DB-IP Country Lite，内置 2026-12，按月更新，250 个国家和地区 | [IP Geolocation by DB-IP](https://db-ip.com/) · [离线规则、CC BY 4.0 授权及复现方法](../asuswrt/release/src/router/singbox/geo/SOURCES.md) |
| 分流补强 | DustinWin 代理域名、中国大陆域名及 IP，Loyalsoldier 中国大陆 IP | [快照来源、许可证与复现方法](../asuswrt/release/src/router/singbox/feeds/SOURCES.md) |
| DNS 过滤规则 | 五个默认订阅，规则文件仅存于内存 | [订阅配置](../asuswrt/release/src/router/adguardhome/AdGuardHome.yaml) · [来源记录](../asuswrt/release/src/router/adguardhome/SOURCES.txt) |

原始华硕 ZIP 的 SHA-256 为 `549c01e23d3f7dc9e290bc9ab229e67214c5cd2f1bfdbc1f8c44a911b24b24c9`。可用 `git log --oneline` 找到独立的原始导入提交 `98ae5f2d8` 和 AdGuard Home 集成提交 `952cf82c2`。

## 许可证

补强规则的授权与原始归属见 [DustinWin 的 GPL v3 和 Loyalsoldier 的 CC BY-SA 4.0 说明](../asuswrt/release/src/router/singbox/feeds/NOTICE.txt)。

根目录 [LICENSE](../LICENSE) 保留仓库原有授权。华硕和其他第三方代码遵循各自许可证，见 [ASUSWRT 授权说明](../asuswrt/License)、各源码目录、[sing-box 授权说明](../asuswrt/release/src/router/singbox/LICENSE) 及 [AdGuard Home 和过滤规则许可证](../asuswrt/release/src/router/adguardhome/licenses/)。

StevenBlack 的部分上游数据有署名及非商业使用要求，详见[来源及许可说明](../asuswrt/release/src/router/adguardhome/licenses/StevenBlack-sources.txt)。
