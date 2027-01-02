# 构建与组件来源

[返回首页](../README.md) · [固件空间](updates.md#固件空间) · [回归测试](testing.md)

历史版本（`asus-2026.1` 至 `asus-2026.23`）的构建记录与产物散列均归档在对应的 [GitHub Releases](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases) 发布说明与验收报告中。本文聚焦当前 `asus-2027.1` 的确定性 Docker 快速构建流水线、零 kABI 内核补丁栈与完整 SDK 离线开发副本。

## 确定性快速构建（`bt10-fast-build.sh`）

推荐直接使用 [tools/bt10-fast-build.sh](../tools/bt10-fast-build.sh) 与 [tools/bt10-builder.Dockerfile](../tools/bt10-builder.Dockerfile) 在 Docker 持久化容器内构建。宿主仅需安装 **Docker**（自动识别 `linux/arm64` 与 `linux/amd64`；Apple Silicon 宿主机通过 Debian multiarch + binfmt 运行 x86_64 `am-toolchains` 交叉编译变更对象，而 SquashFS XZ/ARM、FIT `mkimage`/`dumpimage`、`ccache`、QEMU 与测试验证全部原生多核执行）。

```bash
# 1. 仅预热持久化镜像 bt10-builder:local 与缓存卷 bt10-build-cache（首次会自动下载并校验基线包、工具链、Go 1.27.5、Node v24.14.1）
./tools/bt10-fast-build.sh --bootstrap-only

# 2. 基于当前 git HEAD 执行确定性构建与完整解包/KABI 门禁验证，输出至 ./out-fast/
./tools/bt10-fast-build.sh

# 3. 使用只读缓存执行完全隔离的冷复现验证（验证与发布包逐比特一致）
BT10_DOCKER_CACHE_RO=1 ./tools/bt10-fast-build.sh --out-dir /tmp/bt10-repro
```

### 常用参数与环境变量

| 参数 / 环境变量 | 作用 |
| --- | --- |
| `--out-dir DIR` | 指定 `.pkgtb` 与 `.pkgtb.sha256` 输出目录（默认 `./out-fast`） |
| `--source head\|worktree` | 从 `git HEAD`（默认，确定性取 `%ct` 为 `SOURCE_DATE_EPOCH`）或当前工作树同步源码 |
| `--bootstrap-only` | 仅初始化或刷新 `bt10-builder:local` 与 `bt10-build-cache` |
| `--rebuild-image` | 强制重建 `bt10-builder:local` Docker 镜像 |
| `--skip-verify` | 跳过 Phase 5 二次解包验证（仅调试用，发版严禁跳过） |
| `BT10_DOCKER_CACHE_RO=1` / `BT10_ISOLATED_BUILD=1` | 以只读方式挂载 `/cache:ro`，所有可变构建状态隔离在临时目录，用于确定性复现证明 |
| `BT10_REBUILD_AGH=1` | 强制重新编译 AdGuard Home `v1.0.3`（命中源码、NEON 补丁与工具版本哈希缓存时默认复用） |
| `BT10_EXPORT_AUDIT_DIR=DIR` | 导出 KABI 4-Gate 审计报告与中间校验产物 |

### 6 阶段流水线与逐比特确定性

1. **Phase 0（持久化缓存预热）**：校验并缓存 `asus-2026.10` 基线 `.pkgtb`（`rootfs-template` 与基线 `boot.itb`）、固定提交 `534d20bd56e9` 的 `am-toolchains`、Go `1.27.5`、Node `v24.14.1` 及原生多核 `bt10-mksquashfs`（热缓存耗时 `< 1s`）。
2. **Phase 1（门禁与源码快照）**：执行变更覆盖白名单检查（完整覆盖 `singbox/geo/{install.sh,stage.py,NOTICE.txt,SHA256SUMS,snapshot.json,CC-BY-4.0.txt}` 与 `singbox/geo/rules/*.srs`，非运行态清单含 `singbox/geo/{rebuild.py,sync.py,verify.py,SOURCES.md,.gitattributes}` 与 `singbox/feeds/{sync.py,test_sync.py,verify.py,SOURCES.md,...}`）与相对冻结基线的红线 0-diff 检查，通过 `git archive` 导出白名单构建输入（`README.md`、`docs/` 与单测不进入固件）。默认 `--source head` 锁定 `SOURCE_DATE_EPOCH = git log -1 --format=%ct HEAD`（本版为 `1798802701`），覆写 `RT_BUILD_INFO` 为基于 `SOURCE_DATE_EPOCH` 的固定时间戳，不在固件内嵌入 Git SHA 或分支名。
3. **Phase 2（增量交叉编译与内核构建）**：
   - `2a`：通过 `SB_HDRS_SHA` 追踪 `singbox/{wan_dns.h,config.h,config.c}`（3 个）、`singbox/core/{fetch.h,state.h,job.h,unpack.h,fetch.c,unpack.c,worker.c}`（7 个）、`singbox/geo/` 全部 11 个 `.h`/`.c`（`{store,job,regions,cdn,feeds,fetch,convert}.h` 与 `{update,feeds,fetch,convert}.c`）及 `rc/{bt10_core.h,rc.h}`（2 个）共 23 份文件的联合摘要，任意变更自动失效重编 `httpd/{bt10_singbox_config.o,web.o,httpd.o,httpd}` 与 `rc/{bt10_singbox_config.o,bt10_adguard.o,bt10_singbox.o,bt10-core,bt10-geo-update,rc,services.o,lan.o,wan.o}`；并行增量编译 `libshared.so`、`rc`（含 `smarthaul`）、`bt10-bhd`、`bt10-diag`、`bt10-probe`、`bt10-core`、`bt10-geo-update`、`httpd`；
   - `2b`：按需在独立副本中向 Go `1.27.5` 标准库应用 [go_armv7_neon_ghash.patch](../tools/patches/go_armv7_neon_ghash.patch)（不污染缓存中的原始 Go 工具链），校验 `AdGuardHome-1.0.3.tar.gz`，应用 `bt10/native.patch`、`settings.go`、`subscriptions.go` 并编译 ARMv7 AdGuard Home `v1.0.3`（强制断言产物包含 `aes/gcm.ghashNEON` 与 BT10 运行时标记）；
   - `2c`：应用 161 条零 kABI 补丁并编译 Linux `4.19.294` 内核、3 个 Tier 0 `.ko` 模块及 59 结构体 DWARF `kabi_probe.o`。**`KERNEL_EPOCH` 解耦机制**：Phase 2c 通过 `git log -1 --format=%ct HEAD -- asuswrt/release/src-rt-5.04behnd.4916/kernel patches/kernel-4.19 tools/bt10-kernel-patches.json tools/apply-bt10-kernel-patches.py` 独立计算内核构建时间戳 `KERNEL_EPOCH`（当前为 `1798649393`，即 `2026-12-30T16:49:53Z`），并将其作为内核缓存键与 `KBUILD_BUILD_TIMESTAMP`/`SOURCE_DATE_EPOCH`（仅内核构建步骤），与外层固件 `SOURCE_DATE_EPOCH`（当前为 `1798802701`）解耦。因此纯用户态或纯文档迭代直接命中内核缓存，保持 `boot.itb` 全部 6 个负载节点（含 `vmlinux.bin.lzma`）与全部 `139` 个 `.ko` 模块相对 `asus-2026.22..25` 100% 逐字节 `0-diff`。
4. **Phase 3（rootfs 组装）**：合并编译产物与 `AdGuardHome.yaml`；先清空残留目录再幂等执行 `singbox/feeds/install.sh`（修订 11，指纹 `5c976569118b`）与 `singbox/geo/install.sh`（DB-IP `2027-01`，250 地区 `.srs`）；执行 `www/Makefile` 同口径的 AUTODICT 与非 ASCII 转义（`&#%d;` / `\u%04x`），安装 3 个 Tier 0 `.ko` 并更新 `modules.dep`/`modules.order`。
5. **Phase 4（确定性打包与重签）**：使用 `-reproducible -mkfs-time/-all-time/-root-time "$SOURCE_DATE_EPOCH"` 生成 1 MiB 块 XZ/ARM SquashFS；将 6 节点 `boot.itb`（复用 5 个非内核基线节点与缓存的 `vmlinux.bin.lzma`）以 `Krot-fld.pem` 执行确定性 `FITS` 重签（仅 FIT 容器头时间戳与 `FITS` 签名随 `SOURCE_DATE_EPOCH` 更新）；组装最终外层 `.pkgtb`。
6. **Phase 5 & 6（二次解包门禁与原子输出）**：解包核验两层 FIT 共 8 项 SHA-256、SquashFS `4,058` 项与全 `0/0` 属主、QEMU 动态库与 `AdGuardHome --version`（含 `aes/gcm.ghashNEON` 与 `AdGuardHome.yaml` `16 MiB` / `4s` / `24h` 配置断言）、ARMv7 栈帧门禁（对 `bt10-diag`、`bt10-bhd`、`bt10-probe` 与 `smarthaul.o` 共 4 个目标执行抽象解释栈帧检查 `< 4096 B`，共扫描 `792` 个函数实例零违例；对 `lan.o` 8 个与 `bt10_diag.o` 7 个共 15 个 Tier 0 用户态函数执行反汇编栈帧检查 `< 512 B`）、全部 7 份自定义 Web 文件 0 非 ASCII / 0 BOM / 0 未解析字典标签、动态核对 `FEEDS_BUILTIN == feeds.json["revision"]`（`11`）与 **`GEO_BUILTIN == snapshot.json YYYYMM`（`202701`）**（二次解包校验 `geo/SHA256SUMS`、`regions.h`、精确 `252` 个常规文件零缺失/零多余/零软链，以及 250 个 `.srs` 与 `stage.py` 确定性输出和解压负载 100% 逐字节匹配），加上完整的 4 道 KABI 门禁，全部通过后原子发布至 `./out-fast/BT10_3.0.0.6_102_39437-sb11413-asus-2027.1_nand_squashfs.pkgtb` 与 `.sha256`。

`asus-2027.1` 在热缓存增量构建下约需两分钟内即可完成全套编译、打包与验证；检出 `asus-2027.1` 标签并运行 `./tools/bt10-fast-build.sh` 可逐比特复现正式包（`60,633,904` 字节，`SOURCE_DATE_EPOCH=1798802701`，`KERNEL_EPOCH=1798649393`，SHA-256 `c52931323ff475250d602d3b42d425f8a388a28aa43bdda729ecd5848be4da62`）。

## 内核与队列

`asus-2027.1` 沿用并逐字节复用 `asus-2026.22` 的 Linux `4.19.294` 零 kABI 内核：严格锁定 `EXTRAVERSION=""`、`CONFIG_LOCALVERSION=""`、`UTS_RELEASE="4.19.294"` 与 `vermagic="4.19.294 SMP preempt mod_unload ARMv7 p2v8 "`，通过 `KBUILD_BUILD_VERSION="1 bt10-2026.22-p161"` 将补丁版本标识写入 `/proc/version` 与 `uname -v`，确保原厂闭源无线驱动（`dhd.ko`/`wl.ko`）、Archer、PKTFWD 与 Tuxera 文件系统等 **136 个既有模块无需重编且逐字节兼容**。

### 161 条零 kABI 补丁栈

补丁清单由 [tools/bt10-kernel-patches.json](../tools/bt10-kernel-patches.json)（`bundle_sha256`: `5936a86a4d095d3d9e7f26834a9eaa1464023c8eab8f6066fb33503c46e0bdd8`，`kpatch_tag`: `bt10-2026.22-p161`）与静态闭包验证器 [tools/apply-bt10-kernel-patches.py](../tools/apply-bt10-kernel-patches.py) 强制校验，共 161 条补丁（修改 108 个内核文件，另由 `tier0_sources` 新增 `tcp_bbr3.c` 与 `tcp_roccet.c` 共 2 个独立源文件，合计触及 110 个文件，覆盖 86 个唯一 CVE）：

| 补丁分组 | 数量 | 内容概要 |
| --- | ---: | --- |
| `patches/kernel-4.19/tier1-lts/` | 150 | 回补 Linux `4.19.295` 至 `4.19.325` 共 29 个 LTS 版本的零 kABI 安全与稳定性修复 |
| `patches/kernel-4.19/tier1-post419/` | 7 | 回补 2025–2026 post-EOL 高危网络 CVE：`CVE-2025-68241`、`CVE-2026-43037`、`CVE-2026-43038`、`CVE-2026-43452`、`CVE-2026-74705`、`CVE-2026-80590`、`CVE-2026-98532` |
| `patches/kernel-4.19/tier1-fq/` | 2 | `sch_fq` `initial_quantum` 溢出修复；回补 `TCA_FQ_CE_THRESHOLD=12` / `TCA_FQ_TIMER_SLACK=13` 与 `tc_fq_qd_stats.ce_mark` 尾部扩展（80B→88B，利用 `qdisc_skb_cb` 私有区保持 `sk_buff` 零偏移） |
| `patches/kernel-4.19/tier0-cc/` | 2 | `rate_sample` 保留原 13 成员零偏移并在尾部追加 5 字段；`tcp_skb_bbr_cb` 零偏移挂载于 80B `sk_buff.cb[72..79]`（72B `tcp_skb_cb` 零变动）；`net/ipv4/Kconfig` 与 `Makefile` 接线 |

### Tier 0 独立内核模块与运行时配置

固件内核模块总数为 `139` 个（`136` 基线 + `3` Tier 0，全部 `139` 个 `.ko` 相对 `asus-2026.22..25` 100% 逐字节 `0-diff`）：

- `lib/modules/4.19.294/kernel/net/ipv4/tcp_bbr3.ko`（来自 `patches/kernel-4.19/src/tcp_bbr3.c`，上游 `google/bbr bbr-v3-2026-09-16-01`）
- `lib/modules/4.19.294/kernel/net/ipv4/tcp_roccet.ko`（来自 `patches/kernel-4.19/src/tcp_roccet.c`，上游 `torvalds/linux v7.4`）
- `lib/modules/4.19.294/kernel/net/sched/sch_cake.ko`（内核原生 `net/sched/sch_cake.c`，`CONFIG_NET_SCH_CAKE=m`）

CAP 与 RE 双端在 `start_lan()` 中调用 `bt10_init_tier0_net()`（通过 `/var/lock/bt10-tier0.lock` 串行幂等加载全部 3 个模块）：若 `tcp_available_congestion_control` 包含 `bbr3`，立即将 `tcp_congestion_control` 设为 `bbr3` 并读回核验，否则回退内置 `bbr`；`roccet` 已注册供按需切换；`sch_cake.ko` 仅预载就绪，永不自动挂载到任何接口；`default_qdisc` 保持 `fq` 以兼容 Archer / PKTFWD / Adaptive QoS 硬件快转。紧随其后，`bt10_tier0_tune_lowjitter()` 写入 8 项低时延 TCP 与 Socket 缓冲参数（见[低时延参数与 fwmark 位域](network.md#低时延参数与-fwmark-位域)）。

### 6 节点 `boot.itb` 确定性重签与 KABI 4-Gate 门禁

- **`boot.itb` 重签**：复用基线 6 节点（`atf`、`uboot`、`fdt_uboot`、`kernel`、`fdt_96766`、`fdt_BT10`）中的 5 个非内核节点（0-diff），并打包由 `KERNEL_EPOCH=1798649393` 生成的确定性 `vmlinux.bin.lzma`（其未压缩镜像 `vmlinux.bin` 上限 `32,473,088` 字节，与 `asus-2026.22..25` 逐字节一致），经 `fit_header_tool --pad 1280` 预留头空间后，使用 `targets/keys/demo/GEN3/Krot-fld.pem` 按确定性 RFC 8017 §8.1.1 RSASSA-PSS-SHA256（`salt = SHA256("BT10-FITS-PSS-v1\0" || SHA256(hdr))`）写入 `FITS`（`STIF` + 256B 签名）并立即用 OpenSSL 验签。
- **4 道 KABI 门禁（[tools/test-bt10-kabi-guard.py](../tools/test-bt10-kabi-guard.py)）**：
  - **Gate 1（DWARF 布局）**：57 个核心内核结构体 `sizeof`/成员偏移/位域/类型签名严格 `0-diff`（含 `sk_buff.cb==80`、`tcp_skb_cb==72`、`ICSK_CA_PRIV_SIZE==104`），外加 2 个尾部只增结构体（`rate_sample` 原 13 成员 `0-diff` + 5 尾字段；`tc_fq_qd_stats` 原 12 成员 `0-diff` + `ce_mark`）。
  - **Gate 2（模块 ABI）**：139 个 `.ko` 数量闭环、`vermagic` 139/139 全匹配、`vmlinux` `__ksymtab == Module.symvers`、`SHN_UNDEF` 0 缺失、GPL 兼容、`modules.dep` 含 3 个 Tier 0 条目与 ARM32 `SHT_REL` 重定位预链接校验。
  - **Gate 3（镜像与签名）**：6 节点 `boot.itb` 中 5 个非内核节点 0-diff、LZMA 头校验、`vmlinux.bin <= 32,473,088 B`、`.pkgtb < 64 MiB` 且余量 `>= 5.5 MiB`、`FITS` RSA-2048 PSS-SHA256 验签。
  - **Gate 4（冻结红线）**：冻结路径源码 0-diff 且 **136 个基线 `.ko` 逐字节 0-diff**。

在实机上可将 [tools/check-bt10-bbr.sh](../tools/check-bt10-bbr.sh) 复制到路由器无参数运行，或直接查看无线诊断报告中的 `SYSTEM` 与 `KERNEL_TIER0` 行核对内核版本、默认队列（`default_qdisc`）、补丁标识（`kpatch`）、拥塞控制与模块状态。

## 正式版编号

重建已发布固件时，请检出对应标签（例如 `asus-2027.1`）。`main` 的内置规则会随[仓库同步](updates.md#仓库同步)递增，单看 [VERSION](../VERSION) 无法确定历史构建使用的规则修订号。以下命令读取当前检出的编号，无需联网：

```bash
python3 tools/bt10-version.py current
python3 tools/bt10-version.py extendno
```

本版输出 `asus-2027.1` 与 `39437-sb11413-asus-2027.1`。准备新正式版时，通过已登录的 GitHub CLI 执行：

```bash
python3 tools/bt10-version.py next
python3 tools/bt10-version.py prepare
```

[编号脚本](../tools/bt10-version.py)按 UTC 年份统计 `asus-YYYY.N` 已发布正式版（排除草稿与预发布），同年取最大序号加一，新年从 1 开始。

## 构建准备

以下内容适用于在 Linux x86_64 区分大小写文件系统上准备**离线完整 SDK 开发副本**（仅用于底层 SDK 调试或全量探索；日常生成正式可刷固件请直接使用上方的 `tools/bt10-fast-build.sh`，`prepare-bt10.sh` 不会自动应用 161 条内核补丁、Tier 0 `.ko` 注入与 KABI 4 门禁）。

- **宿主工具**：GNU Make、GCC/G++、Bash、Git、Python 3、Perl、curl、patch、Autoconf/Automake/Libtool、Flex/Bison、gawk、bc、CMake、gettext/autopoint、rsync、cpio、xxd、pkg-config、dtc、u-boot-tools、unzip、squashfs-tools 及 ncurses/zlib/LZO/liblzma/UUID/libelf/libltdl/OpenSSL 开发库（另见 [asuswrt/README.TXT](../asuswrt/README.TXT)）。
- **网页工具**：`LnxCodePrep` 等 5 个华硕网页预处理工具为 32 位 x86 可执行文件，需 `qemu-i386` 或 32 位运行库。
- **AdGuard Home**：Go `1.27.5`（含 [go_armv7_neon_ghash.patch](../tools/patches/go_armv7_neon_ghash.patch)）、Node.js `24`（`v24.14.1`）、npm 与 GNU patch。[build-bt10.sh](../asuswrt/release/src/router/adguardhome/build-bt10.sh) 校验 `AdGuardHome-1.0.3.tar.gz`，应用 `bt10/` 补丁并编译 ARMv7 二进制。

### 交叉工具链

[SDK 工具链目录](../asuswrt/release/src-rt-5.04behnd.4916/toolchains/brcm/)中的 GCC 10.3 归档为 Git LFS 指针，构建统一使用固定提交的 [Asuswrt-Merlin 工具链](https://github.com/Asuswrt-Merlin/am-toolchains)：

```bash
toolchain="$HOME/am-toolchains"
git clone --filter=blob:none --no-checkout https://github.com/Asuswrt-Merlin/am-toolchains.git "$toolchain"
git -C "$toolchain" sparse-checkout set --cone \
  brcm-arm-hnd/crosstools-{arm_softfp,arm,aarch64}-gcc-10.3-linux-4.19-glibc-2.32-binutils-2.36.1
git -C "$toolchain" checkout --detach 534d20bd56e90838e4aeeacfcd9cb80199545ac1
```

### 离线 SDK 副本与原厂补件

[tools/prepare-bt10.sh](../tools/prepare-bt10.sh) 从当前 `HEAD` 检出干净副本、恢复 `tools/asus-empty-dirs.txt` 记录的 492 个空目录并生成带 `RCNO=` 与 `EXTENDNO` 的 `bt10-make`（未提交改动不会进入副本）：

```bash
set -e
umask 022
build="$HOME/bt10-build"
tools/prepare-bt10.sh "$build" "$HOME/am-toolchains/brcm-arm-hnd"
export BT10_AGH_BINARY="$build/AdGuardHome-armv7"
sh "$build/asuswrt/release/src/router/adguardhome/build-bt10.sh" "$BT10_AGH_BINARY"
"$build/bt10-make" bt10
```

### 原厂补件与最终打包

基线固件中的 `/usr/sbin/dhd`、`/bin/FcStats.sh` 和 `/usr/sbin/public.pem` 来自[华硕 39437 原厂升级 ZIP](https://dlcdnets.asus.com/pub/ASUS/wireless/ZenWiFi%20BT10/FW_ZenWiFi_BT10_300610239437.zip?model=ZenWiFi%20BT10)（SHA-256 `c180fe149007b0d9909e4002f5a27df81ad02616678949813ebd6d2617db5f02`）。`bt10-fast-build.sh` 通过 `asus-2026.10` 基线镜像自动继承这三个已校验原厂补件；使用离线 SDK 手动打包时可按下列命令提取并在 `targets/buildROOTFS` 打包前装入：

```bash
set -e
stock="$HOME/FW_ZenWiFi_BT10_300610239437.zip"
echo "c180fe149007b0d9909e4002f5a27df81ad02616678949813ebd6d2617db5f02  $stock" | sha256sum -c -
work=$(mktemp -d)
unzip -p "$stock" '*.pkgtb' > "$work/stock.pkgtb"
dumpimage -T flat_dt -p 1 -o "$work/rootfs.img" "$work/stock.pkgtb"
unsquashfs -d "$work/root" "$work/rootfs.img" usr/sbin/dhd bin/FcStats.sh usr/sbin/public.pem
```

仅使用以 `_nand_squashfs.pkgtb` 结尾的镜像作为管理页手动升级文件，切勿上传带 `_loader` 的镜像。

## 版本与来源

| 组件 | `asus-2027.1` 来源与范围 |
| --- | --- |
| ASUSWRT 3.0.0.6.102_39437 | [华硕支持页](https://www.asus.com/supportonly/zenwifi%20bt10/helpdesk_download/) · [GPL 源码 ZIP](https://dlcdnets.asus.com/pub/ASUS/wireless/ZenWiFi%20BT10/GPL_BT10_300610239437.zip)（SHA-256 `549c01e23d3f7dc9e290bc9ab229e67214c5cd2f1bfdbc1f8c44a911b24b24c9`） |
| Linux `4.19.294` + 161 补丁 + Tier 0 | `4.19.295..325` LTS、7 项 post-EOL 网络 CVE、`sch_fq`、`google/bbr` (`bbr-v3-2026-09-16-01`)、`torvalds/linux v7.4` (`tcp_roccet.c`)、内核原生 `sch_cake.c` · [补丁清单](../tools/bt10-kernel-patches.json) |
| OpenSSL `1.1.1t` | [ASUS 源码](../asuswrt/release/src/router/openssl-1.1/)保留原版本标识，采用 [Debian LTS DLA-4630-1](https://security-tracker.debian.org/tracker/DLA-4630-1) 回补 [CVE-2026-45447](https://openssl-library.org/news/secadv/20260609.txt) 等五项修复 |
| AdGuard Home `v1.0.3` | Go `1.27.5` + [ARMv7 NEON GHASH 补丁](../tools/patches/go_armv7_neon_ghash.patch)编译，含 `EnableFilters(true)` 异步规则编译与 `bt10_sb_pxdom4/6` 同步 ipset · [上游归档、BT10 补丁与配置](../asuswrt/release/src/router/adguardhome/) · [默认订阅来源](../asuswrt/release/src/router/adguardhome/SOURCES.txt) |
| sing-box | NEON 锚定基线 **`v1.14.13-bt10.1`**（`CORE_BASE_*`，Go `1.27.5` NEON GHASH + 5-tag 精简编译，`.xz` `8,551,920 B` / `14b4b9b4a8a78660f5a2ba0f093e6aafee24e84daa9ad4806f826d329b7947ff`，ELF `38,404,220 B`，较官方 `v1.14.13` ARMv7 ELF `66,453,630 B` 缩减 `-42.2%` / `d1e9ae9fa2b69a71e9db1ad224b26583b2bce71120c47d38d6293bc086f648fa`），`bt10-core` 分支同步发布 `go-1.27.5-armv7-neon-ghash.patch`（对应仓内 [tools/patches/go_armv7_neon_ghash.patch](../tools/patches/go_armv7_neon_ghash.patch)）与上游源码归档 `sing-box-1.14.13.tar.gz`，并保留 `CORE_LEGACY_*` / `CORE_R16_*`（`v1.14.10`）离线恢复兼容；[发布脚本](../tools/publish-bt10-core.py)支持 `latest-neon.json` 与 `latest.json` 双通道 · [锚定与升级说明](updates.md#sing-box-主程序) · [singbox/SOURCES.md](../asuswrt/release/src/router/singbox/SOURCES.md)（历史 `<= asus-2026.24` 传统 `v1.14.10` / `latest.json` 归档说明，现行 `v1.14.13-bt10.1` 双通道契约以 [updates.md](updates.md#sing-box-主程序) 与本节为准） · [本地二维码组件](../asuswrt/release/src/router/singbox/qr/SOURCES.md) |
| 地区分流 | [IP Geolocation by DB-IP](https://db-ip.com/) Country Lite **`2027-01`**（`GEO_BUILTIN=202701`，250 个地区代码）· [当前源码快照](../asuswrt/release/src/router/singbox/geo/snapshot.json) · [转换方法](../asuswrt/release/src/router/singbox/geo/SOURCES.md) |
| 分流补强 | `asus-2027.1` 内置**修订 11**（`FEEDS_BUILTIN=11`，指纹 `5c976569118b`），含 DustinWin 代理域名、中国大陆域名/IP 与 Loyalsoldier 中国大陆 IP · [当前源码清单](../asuswrt/release/src/router/singbox/feeds/feeds.json) · [复现方法](../asuswrt/release/src/router/singbox/feeds/SOURCES.md) |

## 许可证

- [项目许可证](../LICENSE)为 MIT。华硕及第三方组件各自适用对应的许可条款，参见 [ASUSWRT 授权说明](../asuswrt/License)和各软件包的许可文件。
- Linux 内核补丁与 Tier 0 模块适用 GPLv2（`tcp_bbr3.c` 与 `sch_cake.c` 为双许可 Dual BSD/GPL，`tcp_roccet.c` 为 GPLv2）。
- AdGuard Home 使用 GPLv3。[过滤列表许可](../asuswrt/release/src/router/adguardhome/licenses/)按来源区分，StevenBlack 的部分数据有[署名和非商业使用要求](../asuswrt/release/src/router/adguardhome/licenses/StevenBlack-sources.txt)。
- [sing-box 授权说明](../asuswrt/release/src/router/singbox/LICENSE)注明 GPLv3 或更新版本，并对衍生作品使用名称或暗示关联作出限制。[二维码组件](../asuswrt/release/src/router/singbox/qr/LICENSES.txt)采用 MIT 许可。
- DB-IP 地区规则适用 [CC BY 4.0](../asuswrt/release/src/router/singbox/geo/NOTICE.txt)。[补强规则归属](../asuswrt/release/src/router/singbox/feeds/NOTICE.txt)分别为 DustinWin 的 GPLv3 和 Loyalsoldier 的 CC BY-SA 4.0。分发时应保留原始署名、许可和适用的源码说明。
