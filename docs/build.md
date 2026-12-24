# 构建与组件来源

[返回首页](../README.md) · [镜像空间与缓存](updates.md#固件空间) · [回归测试](testing.md)

> [!IMPORTANT]
> asus-2026.1 的镜像检查结果见[软件验收报告](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.1/BT10-asus-2026.1-validation.md)。本次沿用上一版的分阶段构建目录，重新编译版本相关组件、更新管理页面并重新打包。构建时补齐主机依赖，使用 QEMU 运行网页工具，调整链接路径和文件权限，并从同版本原厂包补入下列三个文件。尚未验证单条命令从干净环境完成全量构建。
>
> asus-2026.1 的实机刷写、组网、硬件加速和紧急恢复仍待验证。无线组网成功的实机反馈来自 R31。R32 使用已有的分阶段构建环境增量打包，并做过软件仿真，尚未验证从干净检出到可启动固件的完整流程。
>
> 构建 R32 时调整了主机工具、链接依赖、网页处理和文件权限，还从同版本华硕升级包补入了 `/usr/sbin/dhd`、`/bin/FcStats.sh` 和 `/usr/sbin/public.pem`。这三个补件未随本项目新增分发到源码树中。可从[华硕 39437 原厂 ZIP](https://dlcdnets.asus.com/pub/ASUS/wireless/ZenWiFi%20BT10/FW_ZenWiFi_BT10_300610239437.zip?model=ZenWiFi%20BT10) 提取，归档 SHA-256 为 `c180fe149007b0d9909e4002f5a27df81ad02616678949813ebd6d2617db5f02`。

## 构建准备

**目标**为 `96766GW.BT10`，用户空间为 32 位 ARM softfp。建议在独立的 Linux x86_64 环境用普通用户构建。验证环境为 Debian 13。

- **依赖**见[华硕说明](../asuswrt/README.TXT)。准备 GNU Make、GCC/G++、Bash、Git、Python 3、curl、Autoconf、Automake、Libtool、Flex、Bison、gawk、bc、CMake、gettext、rsync、cpio、xxd、设备树编译器、U-Boot 工具及 ncurses、zlib、LZO、liblzma（Debian 的 liblzma-dev）、UUID、libelf 等开发包。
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

完整固件版本为 `3.0.0.6.102_39437-sb11410-asus-2026.1`。打包后请核对镜像内的版本信息和文件名。正式版文件名为 `BT10_3.0.0.6_102_39437-sb11410-asus-2026.1_nand_squashfs.pkgtb`，对应的校验文件在原文件名后追加 `.sha256`。

华硕网页处理工具使用 32 位 x86 可执行文件，需要 i386 的 glibc、libgcc 和 libstdc++。主机无法直接执行时，可使用 QEMU i386 和对应的 32 位动态加载器。分阶段构建时，应先构建 zlib 和 curl，再构建 rc。BT10 的两个更新程序依赖这些库及 zlib 生成的 `zconf.h`。

## 正式版编号

仓库根目录的 [VERSION](../VERSION) 固定当前正式版标签。准备脚本从检出的提交读取该文件，设置 `RCNO=` 和 `EXTENDNO=39437-sb11410-<标签>`。重建已有版本无需查询网络或更改序号。

发布新版本时，用已登录的 GitHub CLI 查询本仓库的 Releases。以下命令分别预览下一版、将该编号写入 `VERSION`，以及检查传给 Make 的扩展版本。

```bash
python3 tools/bt10-version.py next
python3 tools/bt10-version.py prepare
python3 tools/bt10-version.py extendno
```

[编号脚本](../tools/bt10-version.py) 以 UTC 年份为准，只统计已经公开发布且标签符合 `asus-YYYY.N` 的正式版。新年从 1 开始，同年取已发布的最大序号加 1。草稿和预发布不计入，正式发布前重复执行 `prepare` 会得到同一编号。查询失败或编号将倒退时，脚本停止并保留原文件。

请先提交 `VERSION` 和源码，再运行构建准备脚本。发布前再次核对 `next` 与 `current` 一致。发布时使用 `VERSION` 中的标签，附上同一镜像的校验文件和验收报告。

## 打包与验证范围

构建阶段由 [dnsmasq-install](../asuswrt/release/src/router/Makefile) 调用 [install.sh](../asuswrt/release/src/router/adguardhome/install.sh)，编译并安装 BT10 版 AdGuard Home 和订阅配置。可通过 `BT10_AGH_BINARY` 指定上述脚本预编译的 ARMv7 程序。原版归档保留用于核验来源，不能替代受管版本。

[sing-box 安装脚本](../asuswrt/release/src/router/singbox/install.sh) 在构建机验证上游归档和许可证，安装规则与许可文件，并清理旧构建残留的可执行文件。固件内置下载器 `bt10-core`，运行时将校验通过的 sing-box 安装到 `/var/run/bt10-singbox/core/sing-box`。

此前已分阶段验证 `kernelbuild`、`mk-rc` 和 `dnsmasq-install` 等目标。内核提供双栈 REDIRECT、owner 和 IPsec policy 匹配。iptables 1.4.12.2 额外安装 `libip6t_REDIRECT.so`。QEMU ARM 动态加载器可解析 `rc` 所需的共享库，安装后的 ARMv7 AdGuard Home 已在 QEMU 下运行。

镜像使用以下无损压缩方案。

- BT10 的 NAND 启动包改用 U-Boot 已支持的 LZMA 压缩内核。保留 BT10 和 96766 回退设备树、U-Boot 设备树、ATF 和 U-Boot，省去 20 份其他板型的 Linux 设备树。
- [主机构建工具](../asuswrt/release/src-rt-5.04behnd.4916/hostTools/bt10-squashfs/)对 1 MiB 的 SquashFS 数据块试用多组 XZ 参数和 ARM BCJ 过滤，逐块保留最短结果。BT10 的内核增加相应的解码支持。该步骤会增加主机打包耗时。
- [内置地区规则](../asuswrt/release/src/router/singbox/geo/SOURCES.md)保留 SRS v2 和 zlib 格式，使用存储块交给外层 XZ 压缩。安装脚本核对原文件哈希和每个文件的解码内容。JFFS 上的定时更新仍使用原有格式。

## 内核与队列

BT10 的[机型构建配置](../asuswrt/release/src-rt/Makefile)将 **BBR** 和 **FQ** 编入内核。内核启动时将 TCP 默认拥塞控制设为 `bbr`，默认排队规则设为 `fq`。CUBIC 和 FQ-CoDel 仍然可用。其他机型沿用各自的配置。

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
| sing-box | 首次安装时读取 [bt10-core 清单](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-core/latest.json)中的最新 Linux ARMv7 稳定版，后续升级需确认 | [官方稳定版](https://github.com/SagerNet/sing-box/releases/latest) · [二进制、源码与校验说明](../asuswrt/release/src/router/singbox/SOURCES.md) |
| 地区分流 | DB-IP Country Lite，内置 2026-12，按月更新，250 个国家和地区 | [IP Geolocation by DB-IP](https://db-ip.com/) · [离线规则、CC BY 4.0 授权及复现方法](../asuswrt/release/src/router/singbox/geo/SOURCES.md) |
| 分流补强 | DustinWin 代理域名、中国大陆域名及 IP，Loyalsoldier 中国大陆 IP | [快照来源、许可证与复现方法](../asuswrt/release/src/router/singbox/feeds/SOURCES.md) |
| DNS 过滤规则 | 五个默认订阅，规则文件仅存于内存 | [订阅配置](../asuswrt/release/src/router/adguardhome/AdGuardHome.yaml) · [来源记录](../asuswrt/release/src/router/adguardhome/SOURCES.txt) |

原始华硕 ZIP 的 SHA-256 为 `549c01e23d3f7dc9e290bc9ab229e67214c5cd2f1bfdbc1f8c44a911b24b24c9`。可用 `git log --oneline` 找到独立的原始导入提交 `98ae5f2d8` 和 AdGuard Home 集成提交 `952cf82c2`。

## 许可证

补强规则的授权与原始归属见 [DustinWin 的 GPL v3 和 Loyalsoldier 的 CC BY-SA 4.0 说明](../asuswrt/release/src/router/singbox/feeds/NOTICE.txt)。

根目录 [LICENSE](../LICENSE) 保留仓库原有授权。华硕和其他第三方代码遵循各自许可证，见 [ASUSWRT 授权说明](../asuswrt/License)、各源码目录、[sing-box 授权说明](../asuswrt/release/src/router/singbox/LICENSE) 及 [AdGuard Home 和过滤规则许可证](../asuswrt/release/src/router/adguardhome/licenses/)。

StevenBlack 的部分上游数据有署名及非商业使用要求，详见[来源及许可说明](../asuswrt/release/src/router/adguardhome/licenses/StevenBlack-sources.txt)。
