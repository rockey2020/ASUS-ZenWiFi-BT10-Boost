# 回归测试

[返回首页](../README.md) · [构建与组件来源](build.md) · [更新与存储](updates.md)

## 当前源码与发布包

复核 `asus-2026.4` 请使用同名标签中的[测试脚本与说明](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/blob/asus-2026.4/docs/testing.md)。下方正式版摘要、哈希和 66 项出厂值仅适用于该发布包。当前 `main` 已将调度改为默认启用，增加节点自动整形开关，共检查 67 项出厂值。运行当前源码的[无线回程专项测试](#无线回程专项测试)时，请把 `ROOTFS` 指向同次构建解包的根目录。

## 本版已验证的内容

本次[增量构建](build.md)的验证范围见 [asus-2026.4 软件验收报告](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.4/BT10-asus-2026.4-validation.md)。

- **最终镜像**　用 U-Boot 工具独立解包，验证两层 FIT 的 8 项 SHA-256，检查根文件系统的 4,051 个条目和 3 个原厂补件。内核配置确认 BBR 和 FQ 为默认值。
- **对比上版**　对照 `asus-2026.3` 的 3,021 个普通文件，5 个内容变化，新增 2 个。受影响路径及摘要见[构建记录](build.md)。继续用 QEMU ARM 复核 OpenSSL 签名、CMS 和 ASN.1。
- **无线回程**　测试双链和三链 TID 覆盖、异序、重连、计数回退、无成功发送、耗尽、只读、IPC 失败和退出恢复。覆盖短测请求校验、百分位数、丢包、管理页面、模拟 IRQ 和限时整形的准入及撤销。网络接口、驱动、队列和采样输入由测试提供。没有实机射频性能结论。
- **版本与管理页**　QEMU ARM 直接从 `libshared.so` 读取机型、版本和空的候选版编号。检查 66 项出厂值、73 个表单用例、菜单缓存、家长管理和 AiMesh 版本格式。在 Chromium 中以模拟接口验证 WAN 页的 AdGuard Home 管理功能。用 Chromium、主机版 sing-box 1.14.10 和暂存网页测试 Sing Box 的规则检查、节点管理、升级和恢复界面。路由器状态由测试程序模拟。最终镜像的网页与测试副本一致。
- **服务程序**　QEMU ARM 查询 AdGuard Home 版本为 v1.0.3，检查 `rc`、`httpd`、`bt10-probe`、`bt10-core`、`bt10-geo-update` 和 `dnsmasq` 的动态库和符号解析。IPv4、IPv6 的 TCP 和 UDP 规则语法通过，`owner` 修订 1 的内核支持仍需实机确认。
- **规则数据**　从归档源文件重新编译 4 份补强规则，与最终镜像逐字节比对。逐一核对 250 份 DB-IP 地区规则和 2026 年 12 月 CSV 的 IPv4、IPv6 覆盖范围。
- **源码与组件**　回归覆盖年度编号、首次组网、重启计划、升级策略、发布流程、规则同步和切换，以及 sing-box 主程序安装、缓存和回滚。

**补强规则选择**　`asus-2026.2` 用主机编译器直接调用[源码中的 `feeds_active()`](../asuswrt/release/src/router/singbox/geo/store.h)，在临时目录模拟 6 种 JFFS 记录。无记录、修订 2、修订 3、高修订号但摘要错误时均选中内置修订 3。有效的修订 4 记录可指向本地更新目录，也可在规则内容未变时继续引用内置文件。本版将相同选择逻辑交叉编译后用 QEMU ARM 测试 A、B 两个目录的旧版、同版、有效新版和损坏新版，共 8 个场景。修订 4 为模拟数据。

**实机待测**　BT10 刷写、冷启动、无线组网和回程、硬件加速、紧急恢复。升级前请阅读[刷机前必读](../README.md#刷机前必读)。

### asus-2026.1 历史验收与补测

下表记录[asus-2026.1 发布时的检查](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.1/BT10-asus-2026.1-validation.md)和后续补测，仅适用于 `asus-2026.1`。其中的四份补强规则对应修订 2。

| 范围 | 证据与边界 |
| --- | --- |
| 发布包 | 外层 FIT 的 bootfs、rootfs 和内层 FIT 的 6 项 SHA-256 均匹配。提取根文件系统后，核对了运行时版本和 3 个原厂补件。 |
| 配置与页面 | 63 项出厂值和 73 个表单用例通过。Chromium 使用模拟接口验证 WAN 管理和家长管理。家长管理覆盖中英文、两个页面和原厂 AdGuard 标志开关，共 8 个场景，包含升级前的菜单缓存。 |
| ARM 程序 | QEMU 查询 AdGuard Home 得到 v1.0.3。ARM 动态加载器可解析 `rc`、`httpd`、`bt10-core`、`bt10-geo-update` 和 `dnsmasq` 的依赖。 |
| 源码与构建配置 | 覆盖版本编号、首次组网信道、重启调度、升级限制、发布器和 sing-box 主程序生命周期。内核构建配置通过 BBR 和 FQ 检查。 |
| 网络补测 | 在 QEMU 中运行镜像的 ARM 版 AdGuard Home 和 dnsmasq，核对默认凭据、过滤订阅、模拟网络访问控制及主网和访客网的 IPv6 DNS 通告。 |
| 代理补测 | 解包网页在主机版 sing-box 1.14.10、1.14.11 下通过界面回归。在隔离网络中用 1.14.11 验证了[分享与回连](sing-box/sharing.md#第三方客户端)，包含 Mihomo 和 Hysteria 2 官方客户端。 |
| 规则补测 | 对照 DB-IP 源数据复核镜像中 250 份地区规则的 IPv4、IPv6 地址范围。从归档数据重新编译 4 份补强规则，与镜像逐字节一致。 |
| 实机待测 | 刷写、冷启动、无线组网和回程、硬件加速、紧急恢复。模拟结果不能确认这些行为。 |

## 固件中的 OpenSSL 修复

本版沿用 `asus-2026.3` 修复后的 `libcrypto.so.1.1`，与该版重编的 ARM 库逐字节一致。下面的[解包检查](#校验并解包固件)同时核对安全库和记录固件版本的 `libshared.so`。

在 [asus-2026.2 正式包](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/asus-2026.2)中，`/usr/lib/libcrypto.so.1.1` 的 SHA-256 为 `60f4e4d33fdf624f7df8c4cd67f57df906562b0b01d8afd1429f3288e8075d34`。按发布版编译参数从标签重建，结果逐字节相同。该库缺少 [CVE-2026-45447](https://openssl-library.org/news/secadv/20260609.txt) 的修复。检查 770 个 ELF 文件后，仅发现 `/usr/sbin/openssl` 直接动态导入 `PKCS7_verify`。这项检查无法排除间接调用，也不能确认网络服务可触发该问题。

[`asus-2026.3` 的源码回补](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/commit/c59e50e2c257b0709b87b5a57dae60b4a719ae26b82bc01630ac59f339ed2524)采用 [Debian LTS DLA-4630-1](https://security-tracker.debian.org/tracker/DLA-4630-1) 的生产补丁，包含上述高危项及 CVE-2026-7383、CVE-2026-9076、CVE-2026-34180、CVE-2026-42766。CVE-2026-34180 仅影响 64 位 Unix 类系统，在 BT10 的 32 位用户空间属于预防性回补。保留 ASUS 的 1.1.1t 版本标识，仅凭版本字符串无法判断是否包含这些补丁。修复后的 ARM 库通过附带正文和分离正文的签名验证，70 个直接依赖该库的可执行文件均通过动态加载检查。尚未实机刷写。

curl HTTP 测试、jq 文档及 WireGuard 外部 Rust 测试使用独立的开发依赖。未在正式包中发现对应 Python 包或 Rust 测试程序。核对 curl 依赖时，需同时检查 `curl/tests` 与 `curl/tests/http` 的 GitHub 扫描记录。父目录扫描也会列入子目录的 `requirements.txt`，单独更新子目录后，旧快照可能仍出现在依赖图中。

## 校验并解包固件

请检出 `asus-2026.4` 标签，从仓库根目录用 Bash 执行。准备 Linux、Python 3、Node.js、GNU Coreutils、U-Boot 工具和 SquashFS 工具。将[正式版固件及同名校验文件](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/asus-2026.4)放入 `$HOME/Downloads`。下列文件名和 FIT 序号适用于本版。

```bash
set -eo pipefail
repo="$PWD"
downloads="$HOME/Downloads"
name=BT10_3.0.0.6_102_39437-sb11410-asus-2026.4_nand_squashfs.pkgtb
(cd "$downloads" && sha256sum -c "$name.sha256")
image="$downloads/$name"
test "$(stat -Lc %s "$image")" = 60447672
echo "4ec48249d827f051f8a37673c41803734d50017cf10a018ea48941662198c531  $image" | sha256sum -c -
qa=$(mktemp -d)
LC_ALL=C dumpimage -l "$image" | tee "$qa/outer.txt"
grep -Fq "Default Configuration: 'conf_6766_a0+_nand_squashfs'" "$qa/outer.txt"
dumpimage -T flat_dt -p 0 -o "$qa/boot.itb" "$image"
dumpimage -T flat_dt -p 1 -o "$qa/rootfs.img" "$image"
LC_ALL=C dumpimage -l "$qa/boot.itb" | tee "$qa/inner.txt"
for i in 0 1 2 3 4 5; do
  dumpimage -T flat_dt -p "$i" -o "$qa/part-$i" "$qa/boot.itb"
done
awk '$1 == "Hash" && $2 == "value:" {print $3}' "$qa/outer.txt" "$qa/inner.txt" > "$qa/expected"
sha256sum "$qa/boot.itb" "$qa/rootfs.img" "$qa"/part-{0..5} | cut -d ' ' -f 1 > "$qa/actual"
cmp "$qa/expected" "$qa/actual"
export ROOTFS="$qa/root"
unsquashfs -d "$ROOTFS" "$qa/rootfs.img"
echo "e71b2f0d0d0f191d780bf0543acb631ed8591fb2493589d953eb2c17ac242900  $ROOTFS/usr/lib/libcrypto.so.1.1" | sha256sum -c -
echo "aca83635a251e1b63335ea3564df8cce48350dd6f65aed0974b1afa6967be2e8  $ROOTFS/usr/lib/libshared.so" | sha256sum -c -
```

上述命令先检查整包和外层默认配置，再将提取文件的 SHA-256 与两层 FIT 中的 8 个 `Hash value` 逐一比对。内层顺序为 ATF、U-Boot、U-Boot 设备树、LZMA 内核、96766 和 BT10 设备树。任何一项不符都应停止安装。

继续核对本版的补强规则和随附许可。以下检查使用发布标签中的清单和文件，无需联网。通过后仍需分别检查规则切换行为和实际转发。

```bash
sb="$repo/asuswrt/release/src/router/singbox"
python3 -B tools/test-bt10-builtins.py
(cd "$sb/feeds" && sha256sum -c SHA256SUMS)
grep -Fx '#define FEEDS_BUILTIN 3' "$sb/geo/store.h"
for f in dw-cn.srs dw-cnip.srs dw-proxy.srs ls-cn.srs NOTICE.txt GPL-3.0.txt CC-BY-SA-4.0.txt; do
  cmp "$sb/feeds/$f" "${ROOTFS:?}/usr/share/sing-box/feeds/$f"
done
```

如已按[原厂补件与最终打包](build.md#原厂补件与最终打包)提取原厂文件，继续在同一 Bash 会话运行。

```bash
for f in usr/sbin/dhd bin/FcStats.sh usr/sbin/public.pem; do
  cmp "$ROOTFS/$f" "${work:?}/root/$f"
done
```

## 源码检查

从仓库根目录运行。除 Python 3、Node.js 外还需要主机 C 编译器。发布器用离线数据模拟上游，不会修改 GitHub Releases。

```bash
python3 -B tools/test-bt10-version.py
python3 -B tools/test-bt10-onboarding.py
python3 -B tools/test-bt10-reboot-schedule.py
python3 -B tools/test-bt10-update-policy.py
python3 -B tools/test-bt10-core-publisher.py
python3 -B tools/test-bt10-rules-publisher.py
node tools/test-bt10-forms.cjs
```

- **版本编号**　检查跨年、同年最大序号、草稿和预发布排除、重复准备，以及构建使用已提交的版本。
- **首次组网与重启**　编译实际信道设置代码和重启回调，模拟自动与手动信道、保留配置、切换节点、写入重试，以及每周或每月计划遇到升级、重启时的重新调度。
- **升级与发布**　检查 128 种保留设置和升级标志组合、在线升级命令、下载类别，以及主程序和规则发布脚本的输入校验。
- **表单**　覆盖手动 IPTV 的三个 VLAN ID 字段和传统访客网络上下行限速的边界、粘贴及停用场景。

### 无线回程专项测试

在 Linux 离线运行，需要 C 编译器、pkg-config 和 json-c 开发包。涉及 `ROOTFS` 的命令使用与脚本匹配的固件根目录，安装 qemu-arm 后可额外覆盖 ARM BusyBox。现场对照方法见[无线回程](backhaul.md)和[实验手册](../tools/backhaul/README.md)。

```bash
python3 -B tools/test-bt10-radio.py
python3 -B tools/test-bt10-radio.py --lib "${ROOTFS:?}/usr/lib/libshared.so"
python3 -B tools/test-bt10-backhaul-service.py
sh tools/test-bt10-smarthaul.sh
python3 -B tools/test-bt10-probe.py
node tools/test-bt10-backhaul-ui.cjs
node tools/test-bt10-backhaul-ui.cjs "${ROOTFS:?}/www"
BT10_ROOTFS="$ROOTFS" python3 -B tools/test-bt10-affinity.py -v
BT10_ROOTFS="$ROOTFS" python3 -B tools/test-bt10-auto-qos.py -v
(cd tools/backhaul && python3 -B -m unittest discover && sh test_bt10_link.sh && sh test_observe.sh)
```

自动整形测试用合成计数和网关响应验证默认配置可触发、没有排队时跳过、QoS 冲突、加速绕过、无收益撤销、并发互斥和无线重启。模拟中上行稳定在 100 Mbit/s、空闲 RTT 2 ms、加载后 25 ms 时，预期试验速率为 92,000 kbit/s。这些数字仅为测试输入和预期值。

## 解包后的配置与管理页面

继续使用上面的 `ROOTFS`。菜单测试需要经过机型选择和翻译的页面。WAN 网页测试另需 Python Playwright 和 Chromium。

```bash
python3 -B tools/test-bt10-defaults.py --lib "${ROOTFS:?}/usr/lib/libshared.so"
node tools/test-bt10-forms.cjs "$ROOTFS/www"
node tools/test-bt10-menu.cjs "$ROOTFS/www"
python3 -B asuswrt/release/src/router/adguardhome/tests/wan_ui.py "$ROOTFS/www"
```

[默认表检查](../tools/test-bt10-defaults.py)读取 ARM 共享库中的 `router_defaults`。[菜单测试](../tools/test-bt10-menu.cjs)检查家长管理标签、菜单缓存键、WAN 和 Sing Box 入口及 AiMesh 版本格式。浏览器验收还应保留旧会话，分别打开 `AiProtection_WebProtector.asp` 和 `ParentalControl.asp`，确认首次进入时仅显示网页与 Apps 过滤、时间安排两个标签。

## ARM 目标验证

需要 `qemu-arm`。从仓库根目录执行，解包目录同时作为动态加载器的根目录和 iptables 安装目录。

```bash
qemu-arm "${ROOTFS:?}/usr/sbin/AdGuardHome" --version
for f in sbin/rc usr/sbin/{httpd,bt10-core,bt10-geo-update,dnsmasq}; do
  qemu-arm -L "$ROOTFS" "$ROOTFS/lib/ld-linux.so.3" \
    --library-path "$ROOTFS/lib:$ROOTFS/usr/lib:$ROOTFS/lib/public:$ROOTFS/lib/private" \
    --list "$ROOTFS/$f"
done
bash asuswrt/release/src/router/adguardhome/tests/xtables.sh \
  "$ROOTFS" "$(command -v qemu-arm)" "$ROOTFS"
```

[xtables 脚本](../asuswrt/release/src/router/adguardhome/tests/xtables.sh)检查 IPv4 和 IPv6 下 TCP、UDP 的 REDIRECT、owner 及 IPsec policy 参数解析。QEMU 下出现 `Could not determine whether revision 1 is supported` 时，owner 修订版本的内核支持仍需在目标设备上确认。语法测试不会验证实际转发路径。

## 可选的组件与网络测试

以下命令用于开发回归。各组对环境的要求不同，未列入本版验收报告的项目需单独记录结果。先从仓库根目录进入组件目录，后续各组沿用同一个 Bash 会话。

```bash
repo="$PWD"
cd asuswrt/release/src/router
```

### AdGuard Home 与网络

按[构建准备](build.md#构建准备)安装依赖。另需 C 编译器、json-c 和 OpenSSL 开发包、支持 bcrypt 的 `libcrypt.so.1`、openssl 命令。网络用例需要允许 `unshare -Urn` 的 Linux 主机，以及 iproute2、ping、sysctl、iptables-nft、ip6tables-nft 和相应的 save、restore 工具。使用安装脚本同时编译主机版与 ARM 版，供测试使用的是主机版。

```bash
testdir=$(mktemp -d)
unset BT10_AGH_BINARY
export BT10_AGH_HOST_OUT="$testdir/AdGuardHome"
sh adguardhome/install.sh "$testdir/rootfs"
export ADGUARD_HOME="$BT10_AGH_HOST_OUT"
export BT10_AGH_SHARE="$testdir/rootfs/usr/share/adguardhome"
python3 -B adguardhome/tests/credentials.py
python3 -B adguardhome/tests/startup.py
python3 -B adguardhome/tests/dns_switch.py
python3 -B adguardhome/tests/dhcp/test.py
python3 -B adguardhome/tests/vpn.py
python3 -B adguardhome/tests/failback.py
for test in managed recovery subscriptions doh smoke network; do
  python3 -B "adguardhome/tests/$test.py" "$ADGUARD_HOME"
done
```

[测试目录](../asuswrt/release/src/router/adguardhome/tests/)覆盖管理凭据、启动校时、配置恢复、订阅重试、模拟 DoH 上游、DNS 过滤、DHCP 配置、VPN 和双 WAN 回切。网络用例检查主网、访客网、WAN 桥和模拟 VPN 接口，覆盖服务中断和移除 NAT 等情况。需要验证真实 RA 与 DHCPv6 报文时，将 `DNSMASQ` 指向支持这些功能的主机可执行文件或 QEMU 包装脚本，运行 `python3 -B adguardhome/tests/dhcp/ipv6.py "$DNSMASQ"`。

### sing-box 主程序与配置

准备 C 编译器、pkg-config、curl、openssl、libcurl、json-c、OpenSSL 和 zlib 开发包。`SING_BOX` 应指向与[项目清单](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-core/latest.json)版本一致的主机版 sing-box 可执行文件，使用绝对路径。部分主机版 json-c 在严格模式下处理 UTF-8 名称时与 SDK 行为不同。界面测试默认在临时目录编译 SDK 的 json-c。需要复用主机编译的 SDK 头文件和静态库时，可设置 `JSON_C_FLAGS`。

```bash
python3 -B singbox/tests/core_fetch.py
python3 -B singbox/tests/core_unpack.py
python3 -B singbox/tests/core_lifecycle.py
python3 -B singbox/tests/core_activation.py
test -x "${SING_BOX:?}"
node singbox/tests/links.js
for test in config outbound server server_keys; do
  python3 -B "singbox/tests/$test.py" "$SING_BOX"
done
```

主程序测试分别覆盖本地 HTTPS 下载、XZ 解包、安装与缓存恢复、激活与回滚。`core_unpack.py` 默认根据仓库内的 ARMv7 归档生成测试流。配置测试覆盖节点、服务端、版本冲突与批量操作。

### sing-box 界面、分享与网络

[界面测试](../asuswrt/release/src/router/singbox/tests/ui.py)使用 Python Playwright 和 Chromium，测速与路由器状态为模拟数据。二维码交叉验证另需 Segno、zxing-cpp 和 Pillow。分享回连和第三方客户端测试也需要 zxing-cpp 和 Pillow。网络测试需要前述 Linux 隔离网络环境，透明代理用例另需 iptables-legacy、ip6tables-legacy 和相应的 restore 工具，以及 IPv4、IPv6 TPROXY、策略路由和 MAC 匹配支持。

```bash
python3 -B singbox/tests/qr.py
for test in ui notify outbound_ui; do
  python3 -B "singbox/tests/$test.py" "${SING_BOX:?}"
done
python3 -B adguardhome/tests/dns_proxy.py "$SING_BOX" "${ADGUARD_HOME:?}"
for test in transport_network server_network proxy rc_network share_network probe; do
  python3 -B "singbox/tests/$test.py" "$SING_BOX"
done
SB_TEST_TPROXY=1 python3 -B singbox/tests/regions_network.py "$SING_BOX"
```

要验证第三方客户端互通，将 `MIHOMO` 和 `HYSTERIA` 分别设为主机版 Mihomo 与 Hysteria 2 CLI 的绝对路径。脚本注明的参考版本分别为 v1.19.35 和 v2.14.1。以下脚本使用临时凭据和本地服务端。

```bash
python3 -B singbox/tests/mihomo_network.py "${SING_BOX:?}" "${MIHOMO:?}"
python3 -B singbox/tests/hysteria_client.py "$SING_BOX" "${HYSTERIA:?}"
```

### 地区库与补强规则

使用[复现说明](../asuswrt/release/src/router/singbox/geo/SOURCES.md)中锁定的 Linux amd64 版 sing-box 1.14.10。将 `SING_BOX` 指向该程序，`DBIP_CSV` 指向与[当前快照](../asuswrt/release/src/router/singbox/geo/snapshot.json)匹配的 CSV.gz 文件。地区更新测试在临时目录中回放归档和模拟月份。

```bash
python3 -B singbox/feeds/verify.py "${SING_BOX:?}"
python3 -B singbox/feeds/test_sync.py "$SING_BOX"
python3 -B singbox/geo/verify.py "$SING_BOX" "${DBIP_CSV:?}"
python3 -B singbox/tests/feeds.py
python3 -B singbox/tests/geo_fetch.py
python3 -B singbox/tests/geo_convert.py "$SING_BOX" "${DBIP_CSV:?}"
python3 -B singbox/tests/geo_update.py "$SING_BOX" "$DBIP_CSV"
```

核对已发布镜像时，请先检出该固件的标签并使用对应月份的 CSV。`main` 的规则可能已更新，直接比对会得到不同的摘要。以下命令检查四份补强规则和全部地区的 IPv4、IPv6 地址范围。

```bash
python3 -B singbox/feeds/verify.py "${SING_BOX:?}" "${ROOTFS:?}/usr/share/sing-box/feeds"
python3 -B singbox/geo/verify.py "$SING_BOX" "${DBIP_CSV:?}" "$ROOTFS/usr/share/sing-box/geo"
```

### 本地复现规则发布

请使用干净的 `main` 工作副本，将 `DIST` 指向 `bt10-rules` 分支的独立检出目录。以下[同步脚本](../tools/sync-bt10-builtins.py)会联网检查上游，验证后更新两个工作副本和内置规则版本号，不会提交或推送。源数据有变化时可用 `--compiler` 指定已校验的 Linux amd64 版 sing-box 1.14.10，省略时脚本按需下载并校验。

```bash
cd "$repo"
python3 -B tools/test-bt10-builtins.py
python3 -B tools/sync-bt10-builtins.py "${DIST:?}" dbip
python3 -B tools/sync-bt10-builtins.py "$DIST" feeds
git diff --stat
git -C "$DIST" status --short
```

检查 `geo/store.h` 的月份和修订号、两组清单与源文件摘要。上游不变时重复执行不应产生新差异。正式发布由[规则同步工作流](../.github/workflows/bt10-rules.yml)一次推送两个分支并校验 CDN。

## 实机验收

刷机前备份配置、断开 WAN 并隔离访客网络。在可信局域网中修改 [AdGuard Home 初始凭据](network.md#adguard-home-管理入口)，限制 17300 端口的外部访问后再联网。

分别核对[出厂设置](network.md#出厂设置)和保留配置升级后的自定义值。检查首次向导、PPPoE、地区设置、重启回连和升级后首屏菜单。按 [AiMesh 无线组网](network.md#aimesh-无线组网)步骤记录节点发现、加入、无线回程和断电重连。另行验证实际转发、[内核队列](build.md#内核与队列)与恢复流程。

保留配置升级前，记录 **VPN → Sing Box → 流量策略 → 规则库** 显示的补强规则指纹和来源。升级后先在离线环境核对[本地规则选择](updates.md#地区与补强规则)。使用内置规则时应显示 `70029a5da8a5 · 固件内置`。恢复联网后，再检查更新及实际分流结果。

[IP Geolocation by DB-IP](https://db-ip.com/)
