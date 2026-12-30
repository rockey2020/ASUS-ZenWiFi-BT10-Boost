# 回归测试

[返回首页](../README.md) · [构建与组件来源](build.md) · [更新与存储](updates.md)

## 本版已验证的内容

[asus-2026.23 软件与实机验收报告](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.23/BT10-asus-2026.23-validation.md)汇总了 `asus-2026.23` 的离线门禁、QEMU ARMv7、零绕过 Sing Box 低抖动专项回归与双节点实体 BT10（CAP + RE）真机验收结果。

- **100% 零绕过 Sing Box 低抖动回归**：`tools/test-bt10-singbox-lowjitter-202623.py`（5 组单元与对抗套件、193 项静态断言，含 80 条 Python `assert` + 113 处嵌入 C `assert(...)` 及 7 份 ARMv7 `sing-box 1.14.10 check -c` 校验）与 `asuswrt/release/src/router/singbox/tests/xtables.sh`（46 条 IPv4/IPv6 `iptables`/`ip6tables` v1.4.12.2 语法校验）全部通过，覆盖 `<tag>-udp`/`<via>-udp` 剥离 `multiplex` 双通道、零 `direct` 绕过与零 `invert:true`、`BT10_SB_TP` `CONNMARK` 顺序与 `conntrack` bit 18 清除、`BT10_SB_QOS`/`BT10_SB_OUT`、`lan.c` 7 项低时延 sysctl、CFS 优先级（`sing-box -10`、`bt10-bhd`/`smarthaul +5`）、`60s` `sb_ready()` 缓存、`120s` `sb_healthy()` 探针、`bh_accel_heal()` `>= 30s` 节流及 `KERNEL_EPOCH=1798649393` 解耦。
- **内核 161 补丁与 KABI 4-Gate**：161 条补丁（86 个 CVE）全部通过 20 组静态闭包/负向/构建测试（`test-bt10-tier0-202622.py` Suites 1–20），57 个核心结构体 DWARF `0-diff` + 2 个尾部只增结构体校验通过，139 个 `.ko` `vermagic`/符号/ARM32 重定位闭环，**6 节点 `boot.itb` 负载（含 `vmlinux.bin.lzma`）与全部 139 个 `.ko` 相对 `asus-2026.22` 逐字节 `0-diff`**，确定性 `FITS` 验签通过。
- **分流旁路、双链 MLO、4 核 CFS 与守护进程回归套件**：覆盖 `.srs -> ipset` 旁路、正交 `0x00010000`/`0x00020000`/`0x00040000`/`0x07E0` 共存与 `xt_LOG` 限速、纯净双链 MLO、全频段无线配置、WAN DNS `parallel` 竞速与空闲退避，以及 RE 内存态 `bt10_converge_bh_sta_policy()`、加权 CFS 与 `CLOCK_MONOTONIC`/`EINTR` 守护进程握手。
- **成品与双节点真机验证**：从最终 `.pkgtb`（`60,674,864` 字节，SHA-256 `0e8e058c37935b33c2d657cf3948f7346fcc8f0a6e85b04641add946376c7a9f`）解包复验两层 FIT 共 8 项摘要、4,058 项 SquashFS、ARMv7 栈帧门禁与动态依赖；在双节点实体 BT10（`6726b0`）上验证 100% 零绕过 `sing-box`（`VLESS + HTTPUpgrade + TLS + Multiplex` 全局代理）稳态 20Hz UDP `P95 - P50` 由 `15.77 ms` 降至 `2.23–2.90 ms`（`-85.8%`）、`IPDV` 降至 `1.06–1.42 ms`（`-82.2%`）、`> P50+30ms` 降至 `0.00%`；12.3 Mbps 持续并发下载下 UDP `P99` `-45.9%` / `Max` `-50.5%`；120 秒双端 `PAIRED_TEST` `120/120` 零丢包、`over50=0`（回程 `P50=5.25 ms / P95=8.36 ms`，接入 `P50=5.08 ms / P95=9.64 ms`），双端 `SOFTNET_DELTA drops=0 squeeze=0`、`0` 次 `RT throttling`。

## 固件中的 OpenSSL 修复

本版沿用 `asus-2026.3` 回补后的 `/usr/lib/libcrypto.so.1.1`（SHA-256 `e71b2f0d0d0f191d780bf0543acb631ed8591fb2493589d953eb2c17ac242900`），采用 [Debian LTS DLA-4630-1](https://security-tracker.debian.org/tracker/DLA-4630-1) 补丁修复 [CVE-2026-45447](https://openssl-library.org/news/secadv/20260609.txt) 及同批四项 ASN.1/CMS 问题（CVE-2026-7383、CVE-2026-9076、CVE-2026-34180、CVE-2026-42766）。库文件保留原厂 `1.1.1t` 版本标识，因此应通过固件完整版本号或下方解包摘要确认，切勿仅凭版本字符串判断。

## 校验并解包固件

请检出 `asus-2026.23` 标签，在 Linux 宿主机或 `bt10-builder:local` 容器内从仓库根目录用 Bash 执行。准备 Python 3、Node.js、GNU Coreutils、U-Boot 工具与 SquashFS 工具，并将[正式版固件与校验文件](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/asus-2026.23)放入 `$HOME/Downloads`。

```bash
set -eo pipefail
repo="$PWD"
downloads="$HOME/Downloads"
name=BT10_3.0.0.6_102_39437-sb11410-asus-2026.23_nand_squashfs.pkgtb
(cd "$downloads" && sha256sum -c "$name.sha256")
image="$downloads/$name"
test "$(stat -Lc %s "$image")" = 60674864
echo "0e8e058c37935b33c2d657cf3948f7346fcc8f0a6e85b04641add946376c7a9f  $image" | sha256sum -c -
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
echo "63210edc0925d1a39c3b47970f9ef7f332c599540e6c149ac94a8980478ec167  $qa/boot.itb" | sha256sum -c -
echo "a2b28a284bc86b0c4db3328e77d451d2d10bb68f231dbaa63f371aeaa3f85eb4  $qa/part-3" | sha256sum -c -
export ROOTFS="$qa/root"
unsquashfs -d "$ROOTFS" "$qa/rootfs.img"
test "$(unsquashfs -lln "$qa/rootfs.img" | wc -l)" = 4058
test "$(find "$ROOTFS" -name '*.ko' | wc -l)" = 139
echo "c3d364a61476bb5932446a4e77b1ff161137afc9355b3bea4f912d11d41eee7d  $ROOTFS/lib/modules/4.19.294/kernel/net/ipv4/tcp_bbr3.ko" | sha256sum -c -
echo "89fb69ebabe88df4e336a0d101d38cd9e79de756fbcac7a230a26cc6fbc090fb  $ROOTFS/lib/modules/4.19.294/kernel/net/ipv4/tcp_roccet.ko" | sha256sum -c -
echo "7a89995776dbdea350e90ea495b874d22cd1ade4090a5a29af3112eb5479637f  $ROOTFS/lib/modules/4.19.294/kernel/net/sched/sch_cake.ko" | sha256sum -c -
echo "b7ccfc8e8e6627ef20cc2ab6465ebe399efda56800ddd117a570bbdf8fcb2e95  $ROOTFS/sbin/rc" | sha256sum -c -
echo "d46decdfbf4fbeb46b7d131575b744db8a4ea7cf2c448d4ed883bf483898a52f  $ROOTFS/usr/lib/libshared.so" | sha256sum -c -
echo "e71b2f0d0d0f191d780bf0543acb631ed8591fb2493589d953eb2c17ac242900  $ROOTFS/usr/lib/libcrypto.so.1.1" | sha256sum -c -
echo "a5641542d7ac7ce578cbd8e4f4f8bf61f6fe0ef95694c2c67e74967282320d60  $ROOTFS/usr/sbin/httpd" | sha256sum -c -
echo "73f3ee85a72463a51b49259d1d4a555fbc09659de3bb0bb75085f2fc1c1aa8fc  $ROOTFS/usr/sbin/AdGuardHome" | sha256sum -c -
echo "9054107be30a35f25749e5cad6a6ff6f960f715cb399c1bdf0c6ecb3af2613d8  $ROOTFS/usr/sbin/bt10-bhd" | sha256sum -c -
echo "b373b5335ef4cef34ba0c118c4035dcb78f317b82b8d6fe2657f053c79c8b739  $ROOTFS/usr/sbin/bt10-diag" | sha256sum -c -
echo "3c1f4ebdb1b0cab8dca502a4a838b9c8d58be8535bf621fd75fdfb851a8107aa  $ROOTFS/usr/sbin/bt10-probe" | sha256sum -c -
echo "7445d89e881dae57cf7a5ed18150d1d8270d70b243bde20951b5ede5c730cb00  $ROOTFS/usr/sbin/bt10-backhaul-qos" | sha256sum -c -
echo "3d90a7d422a8d5a80b3c492953d71a8a50b636ec38010abfe9cceab3e2d86ff2  $ROOTFS/bin/wlinc.sh" | sha256sum -c -
echo "60758e6cfedc3316aaf4276aee5ae6990cd63f6aa9021c84eec7cba7df69fa62  $ROOTFS/usr/share/adguardhome/AdGuardHome.yaml" | sha256sum -c -
echo "ac5624fa0c29e110c0c8657c378b0efb83f2960083d1ca4a7bc3f4c1e2d34b3e  $ROOTFS/www/Main_WirelessDiag_Content.asp" | sha256sum -c -
echo "e84ac334b2d2e1fa67cf8c4f78cb8a9930769d590117a60f97208d12628d08e4  $ROOTFS/www/aimesh/aimesh_topology.html" | sha256sum -c -
echo "3dd5d15c0b4377f152bb9e0d63ea3ba13ccbaadbaf0f762415fb45c2bc5f49e9  $ROOTFS/www/js/bt10-wireless-diag.js" | sha256sum -c -
echo "364bb31df1b4ed7ae8e69afc8103ba143595181cb1a170acf997a9db5227edbf  $ROOTFS/www/require/modules/menuTree.js" | sha256sum -c -
```

> 注：Smart Haul 为多调用二进制软链 `sbin/smarthaul -> rc`，不单独作为独立二进制文件存在。

核对内置补强规则（`asus-2026.23` 为修订 9，UI 显示 `822bcc51424c · 固件内置`）：

```bash
sb="$repo/asuswrt/release/src/router/singbox"
python3 -B tools/test-bt10-builtins.py
(cd "$sb/feeds" && sha256sum -c SHA256SUMS)
grep -Fx '#define FEEDS_BUILTIN 9' "$sb/geo/store.h"
for f in dw-cn.srs dw-cnip.srs dw-proxy.srs ls-cn.srs NOTICE.txt GPL-3.0.txt CC-BY-SA-4.0.txt; do
  cmp "$sb/feeds/$f" "${ROOTFS:?}/usr/share/sing-box/feeds/$f"
done
```

## 内核补丁、KABI 4-Gate 与低抖动/MLO/CFS 回归

从仓库根目录运行。以下覆盖 `asus-2026.23` 零绕过 Sing Box 低抖动架构回归、Linux `4.19.294` 161 补丁清单校验、Tier 0 Suites 1–20、分流旁路 / 双链 MLO / 4 核 CFS / 守护进程回归套件与 MU-MIMO 同步测试：

```bash
python3 -B tools/test-bt10-singbox-lowjitter-202623.py
bash asuswrt/release/src/router/singbox/tests/xtables.sh \
  "${ROOTFS:?}" "$(command -v qemu-arm)" "$ROOTFS"
python3 -B tools/apply-bt10-kernel-patches.py --verify-manifest-only
python3 -B tools/test-bt10-tier0-202622.py
python3 -B tools/test-bt10-stage2-202618.py
python3 -B tools/test-bt10-stage2-202620.py
python3 -B tools/test-bt10-stage2-202621.py
python3 -B tools/test-bt10-mumimo-sync.py
```

- **KABI 4-Gate 与 ARMv7 栈帧门禁**：由 `./tools/bt10-fast-build.sh` Phase 5 自动执行，对 57 个核心结构体 + 2 个尾部只增结构体、139 个 `.ko`、6 节点 `boot.itb`/`FITS` 与 136 个基线 `.ko` 实施硬门禁，并对 `bt10-diag`、`bt10-bhd`、`bt10-probe` 与 `smarthaul.o` 共 4 个目标执行 ARMv7 抽象解释栈帧检查（上限 `< 4096 B`），同时对 `lan.o`（8 个）与 `bt10_diag.o`（7 个）新增的 15 个 Tier 0 用户态函数执行反汇编栈帧检查（上限 `< 512 B`）；`asus-2026.23` 新增及受改用户态对象亦经反汇编核验无违例：`lan.o` `bt10_tier0_tune_lowjitter` 为 `16 B`，`bt10_singbox.o` 新增独立符号辅助函数均 `<= 72 B`（受改 `sb_ready` 为 `24 B`，内联 `srv_launch` 的 `start_bt10_server` 为 `864 B`，整对象上限 `3112 B < 4096 B`），`bt10_singbox_config.o` 新增及受改函数均 `<= 200 B`。需要导出完整门禁报告时，传入 `BT10_EXPORT_AUDIT_DIR=/tmp/bt10-audit ./tools/bt10-fast-build.sh`。
- **只读冷复现验证**：`BT10_DOCKER_CACHE_RO=1 ./tools/bt10-fast-build.sh --out-dir /tmp/bt10-repro`，确认输出 `.pkgtb` 与发布包 SHA-256 逐比特一致。

## 源码、无线回程与诊断回归

### 基础与策略测试

```bash
python3 -B tools/test-bt10-version.py
python3 -B tools/test-bt10-onboarding.py
python3 -B tools/test-bt10-reboot-schedule.py
python3 -B tools/test-bt10-update-policy.py
python3 -B tools/test-bt10-core-publisher.py
python3 -B tools/test-bt10-rules-publisher.py
node tools/test-bt10-forms.cjs
```

### 无线回程专项测试

需要 C 编译器、pkg-config、json-c 开发包和 SQLite 3 运行库：

```bash
python3 -B tools/test-bt10-radio.py
python3 -B tools/test-bt10-radio.py --lib "${ROOTFS:?}/usr/lib/libshared.so"
python3 -B tools/test-bt10-backhaul-service.py
sh tools/test-bt10-smarthaul.sh
sh tools/test-bt10-bh-topology.sh
sh tools/test-bt10-airtime.sh
cc -std=c99 -O2 -Wall -Wextra -Werror tools/test-bt10-wl-log.c -o "${qa:?}/wl-log" && "$qa/wl-log"
sh tools/test-bt10-bh-queue.sh
sh tools/test-bt10-bh-control.sh
python3 -B tools/test-bt10-probe.py
python3 -B tools/test-bt10-apsd.py
python3 -B tools/test-bt10-monitor.py
python3 -B tools/backhaul/check_mac_link.py
node tools/test-bt10-backhaul-ui.cjs "${ROOTFS:?}/www"
BT10_ROOTFS="$ROOTFS" python3 -B tools/test-bt10-affinity.py -v
python3 -B tools/test-bt10-auto-qos.py -v
(cd tools/backhaul && python3 -B -m unittest discover && sh test_bt10_link.sh && sh test_observe.sh)
```

复现 72 小时（129,600 周期）单出口合成回放：

```bash
sh tools/test-bt10-bh-control.sh --trace > "${qa:?}/bh.csv"
sh tools/test-bt10-bh-control.sh --replay "$qa/bh.csv" > "$qa/replay.csv"
cmp "$qa/bh.csv" "$qa/replay.csv"
```

### 无线诊断与页面回归

需要支持 TLS 1.3 的 OpenSSL 开发包、Node.js、Python Playwright 及 Chromium：

```bash
for suite in worker http radio peer re; do
  sh "tools/test-bt10-diag-$suite.sh" || exit 1
done
node tools/test-bt10-wireless-diag.cjs "${ROOTFS:?}/www"
python3 -B tools/test-bt10-diagnostic-download.py "$ROOTFS/www"
python3 -B tools/test-bt10-backhaul-browser.py "$ROOTFS/www"
python3 -B tools/test-bt10-defaults.py --lib "$ROOTFS/usr/lib/libshared.so"
node tools/test-bt10-forms.cjs "$ROOTFS/www"
node tools/test-bt10-menu.cjs "$ROOTFS/www"
python3 -B asuswrt/release/src/router/adguardhome/tests/wan_ui.py "$ROOTFS/www"
```

## ARM 目标验证

需要 `qemu-arm`：

```bash
qemu-arm "${ROOTFS:?}/usr/sbin/AdGuardHome" --version
for f in sbin/rc usr/sbin/{httpd,bt10-bhd,bt10-probe,bt10-diag,bt10-core,bt10-geo-update,dnsmasq}; do
  qemu-arm -L "$ROOTFS" "$ROOTFS/lib/ld-linux.so.3" \
    --library-path "$ROOTFS/lib:$ROOTFS/usr/lib:$ROOTFS/lib/public:$ROOTFS/lib/private" \
    --list "$ROOTFS/$f"
done
bash asuswrt/release/src/router/adguardhome/tests/xtables.sh \
  "$ROOTFS" "$(command -v qemu-arm)" "$ROOTFS"
bash asuswrt/release/src/router/singbox/tests/xtables.sh \
  "$ROOTFS" "$(command -v qemu-arm)" "$ROOTFS"
```

## 可选的组件与网络测试

以下命令用于开发阶段组件回归（先从仓库根目录进入 `asuswrt/release/src/router`）：

```bash
repo="$PWD"
cd asuswrt/release/src/router
```

### AdGuard Home 与网络

需要允许 `unshare -Urn` 的 Linux 主机、iproute2、iptables-nft/ip6tables-nft 及 C/json-c/OpenSSL 开发包：

```bash
testdir=$(mktemp -d)
unset BT10_AGH_BINARY
export BT10_AGH_HOST_OUT="$testdir/AdGuardHome"
sh adguardhome/install.sh "$testdir/rootfs"
export ADGUARD_HOME="$BT10_AGH_HOST_OUT"
export BT10_AGH_SHARE="$testdir/rootfs/usr/share/adguardhome"
for test in credentials startup dns_switch vpn failback; do
  python3 -B "adguardhome/tests/$test.py"
done
python3 -B adguardhome/tests/dhcp/test.py
for test in managed recovery subscriptions doh smoke network; do
  python3 -B "adguardhome/tests/$test.py" "$ADGUARD_HOME"
done
```

### sing-box 主程序与配置

将 `SING_BOX` 指向主机版 sing-box 绝对路径：

```bash
for test in core_fetch core_unpack core_lifecycle core_activation; do
  python3 -B "singbox/tests/$test.py"
done
test -x "${SING_BOX:?}"
node singbox/tests/links.js
for test in config outbound server server_keys; do
  python3 -B "singbox/tests/$test.py" "$SING_BOX"
done
```

### sing-box 界面、分享与网络

需要 Python Playwright、Chromium、Segno、zxing-cpp、Pillow 及支持 TPROXY 的 Linux 隔离网络环境：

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

第三方客户端互通（`MIHOMO` / `HYSTERIA` 指向对应 CLI）：

```bash
python3 -B singbox/tests/mihomo_network.py "${SING_BOX:?}" "${MIHOMO:?}"
python3 -B singbox/tests/hysteria_client.py "$SING_BOX" "${HYSTERIA:?}"
```

### 地区库与补强规则

使用 Linux amd64 版 sing-box `1.14.10` 及与[当前快照](../asuswrt/release/src/router/singbox/geo/snapshot.json)匹配的 `DBIP_CSV`：

```bash
python3 -B singbox/feeds/verify.py "${SING_BOX:?}" "${ROOTFS:?}/usr/share/sing-box/feeds"
python3 -B singbox/geo/verify.py "$SING_BOX" "${DBIP_CSV:?}" "$ROOTFS/usr/share/sing-box/geo"
python3 -B singbox/feeds/test_sync.py "$SING_BOX"
python3 -B singbox/tests/feeds.py
python3 -B singbox/tests/geo_fetch.py
python3 -B singbox/tests/geo_convert.py "$SING_BOX" "$DBIP_CSV"
python3 -B singbox/tests/geo_update.py "$SING_BOX" "$DBIP_CSV"
```

## 双端现场验收

刷机前备份配置、断开 WAN 并隔离访客网络；严格按“先子节点 RE、后主路由 CAP”顺序升级（选定 `.pkgtb` 一次即自动上传）。在可信局域网中修改 [AdGuard Home 初始凭据](network.md#adguard-home-管理入口)并限制 `17300` 端口后再联网。

1. **双端无线诊断与内核核验**：主路由与节点均上线 `asus-2026.23` 后，在直连主路由 Wi-Fi 的终端打开 **网络工具 → 无线诊断** 执行默认 120 秒同步短测与双端三轮采集，确认：
   - `PEER state=done`、`authenticated_report=1`、无 `-partial`；
   - 双端 `SYSTEM` 显示 `kernel=4.19.294`、`default_qdisc=fq`，且 `KERNEL_TIER0` 显示 `kpatch=bt10-2026.22-p161`、`tcp_cc=bbr3`、`tcp_avail_cc` 含 `bbr3`/`roccet` 及 `tier0_mods` 全部 3 个模块就绪；
   - `wl_mlo_config="0 1 -1 -1"`、`6G 320 MHz + 5G 160 MHz` 纯净双链 `assoc=0x03`、`RE_STANDBY` 为干净 `excluded_non_mlo`（无影子 `wds2.0.1`）；
   - `IRQ_CPUS` CPU0 零 Wi-Fi IRQ、`WLPID_RT` / `RT_THREAD_SUMMARY` 加权 CFS（含 `sing-box` `-10`、`bt10-bhd`/`smarthaul` `+5`）零 RT 限流、`SOFTNET_DELTA` 丢包增量为 `0`。
2. **零绕过 Sing Box 低抖动与四态共存验证**：交叉验证 `Adaptive QoS`（开/关）× `Sing Box`（地区分流/全局代理）四态组合，确认非 `443` 实时 UDP 走同节点 `<tag>-udp` 无 `direct` 绕过、`BT10_SB_TP`/`BT10_SB_QOS`/`BT10_SB_OUT` 规则生效、并发下载下实时 UDP 保持低抖动，且地区分流国内直连命中内核 `bt10_sb_direct4/6` 旁路、代理模式禁用 ECS、AdGuard Home `parallel` 竞速与乐观缓存工作正常。
3. **规则与转发**：在 **VPN → Sing Box → 流量策略 → 规则库** 离线核对内置补强规则，使用固件内置规则时应显示 **`822bcc51424c · 固件内置`**；联网后验证在线更新与实际分流结果。

[IP Geolocation by DB-IP](https://db-ip.com/)
