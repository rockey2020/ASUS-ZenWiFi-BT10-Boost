#!/usr/bin/env bash
# Fast persistent incremental BT10 firmware builder for Apple Silicon / Linux hosts.
# Uses a persistent native linux/arm64 Docker image (bt10-builder:local) + persistent
# named volume (bt10-build-cache) so SquashFS XZ/ARM packing, FIT mkimage/dumpimage,
# unsquashfs, ccache, and verification run natively at full multi-core speed while
# precompiled x86_64 am-toolchains cross-compile only modified .o files via binfmt.
set -euo pipefail

REPO_ROOT=$(cd "$(dirname "$0")/.." && pwd -P)
IMAGE_NAME="${BT10_BUILDER_IMAGE:-bt10-builder:local}"
CACHE_VOLUME="${BT10_BUILD_CACHE:-bt10-build-cache}"
OUT_DIR="$REPO_ROOT/out-fast"
SOURCE_MODE="head"
BOOTSTRAP_ONLY=0
REBUILD_IMAGE=0
SKIP_VERIFY=0

usage() {
    cat <<'EOF'
Usage: tools/bt10-fast-build.sh [options]

Options:
  --out-dir DIR       Output directory for .pkgtb and .pkgtb.sha256 (default: ./out-fast)
  --source head|worktree
                      Sync BT10 sources from git HEAD (default) or local working tree
  --bootstrap-only    Only initialize/refresh persistent builder image and cache volume
  --rebuild-image     Force rebuild of persistent Docker image (bt10-builder:local)
  --skip-verify       Skip post-build secondary unpack verification
  -h, --help          Show this help
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --out-dir) OUT_DIR="$2"; shift 2 ;;
        --source) SOURCE_MODE="$2"; shift 2 ;;
        --bootstrap-only) BOOTSTRAP_ONLY=1; shift ;;
        --rebuild-image) REBUILD_IMAGE=1; shift ;;
        --skip-verify) SKIP_VERIFY=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
done

case "$SOURCE_MODE" in
    head|worktree) ;;
    *) echo "Invalid --source '$SOURCE_MODE' (expected head or worktree)" >&2; exit 2 ;;
esac

mkdir -p "$OUT_DIR"
OUT_DIR=$(cd "$OUT_DIR" && pwd -P)

HOST_ARCH=$(uname -m)
case "$HOST_ARCH" in
    arm64|aarch64) DOCKER_PLATFORM="linux/arm64" ;;
    x86_64|amd64)  DOCKER_PLATFORM="linux/amd64" ;;
    *) echo "Unsupported host architecture: $HOST_ARCH" >&2; exit 1 ;;
esac

if [[ $REBUILD_IMAGE -eq 1 ]] || ! docker image inspect "$IMAGE_NAME" >/dev/null 2>&1; then
    echo "==> Building persistent Docker image $IMAGE_NAME ($DOCKER_PLATFORM)..."
    docker build --platform "$DOCKER_PLATFORM" \
        -f "$REPO_ROOT/tools/bt10-builder.Dockerfile" \
        -t "$IMAGE_NAME" "$REPO_ROOT/tools"
fi

if ! docker volume inspect "$CACHE_VOLUME" >/dev/null 2>&1; then
    echo "==> Creating persistent Docker cache volume $CACHE_VOLUME..."
    docker volume create "$CACHE_VOLUME" >/dev/null
fi

# Run inside persistent native container with persistent /cache volume.
exec docker run -i --rm --platform "$DOCKER_PLATFORM" \
    -v "$REPO_ROOT:/work:ro" \
    -v "$CACHE_VOLUME:/cache" \
    -v "$OUT_DIR:/out" \
    -e "SOURCE_MODE=$SOURCE_MODE" \
    -e "BOOTSTRAP_ONLY=$BOOTSTRAP_ONLY" \
    -e "SKIP_VERIFY=$SKIP_VERIFY" \
    -e "HOST_SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-}" \
    "$IMAGE_NAME" bash -s <<'CONTAINER_EOF'
set -euo pipefail

T_TOTAL_START=$(date +%s)
NPROC=$(nproc)

# Serialize concurrent fast builds sharing /cache (sdk, sysroot-libs, ccache).
mkdir -p /cache
exec 9>/cache/.build.lock
if ! flock -n 9; then
    echo "==> [lock] Waiting for exclusive lock on /cache/.build.lock..."
    flock -x 9
fi

BUILD_TMP=$(mktemp -d /tmp/bt10-build.XXXXXX)
OUT_TMP_PKGTB=""
OUT_TMP_SHA=""
cleanup() {
    local rc=$?
    rm -rf "${BUILD_TMP:-}" || true
    if [[ -n "${OUT_TMP_PKGTB:-}" ]]; then rm -f "$OUT_TMP_PKGTB" || true; fi
    if [[ -n "${OUT_TMP_SHA:-}" ]]; then rm -f "$OUT_TMP_SHA" || true; fi
    return "$rc"
}
trap cleanup EXIT

SRC_SNAP="$BUILD_TMP/src"
STAGE_ROOTFS="$BUILD_TMP/rootfs"
VERIFY_DIR="$BUILD_TMP/verify"
SORT_FILE="$BUILD_TMP/bt10.sort"
ROOTFS_IMG="$BUILD_TMP/rootfs.img"
OUTER_ITS="$BUILD_TMP/outer.its"
MAKE_LOG="$BUILD_TMP/make.log"
mkdir -p "$SRC_SNAP" "$STAGE_ROOTFS" "$VERIFY_DIR"

BASELINE_VER="asus-2026.10"
BASELINE_NAME="BT10_3.0.0.6_102_39437-sb11410-${BASELINE_VER}_nand_squashfs.pkgtb"
BASELINE_URL="https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/${BASELINE_VER}/${BASELINE_NAME}"
BASELINE_SHA="6d9326ffe833867de98da936f80c590845f1861fffe5b75c0d202c54d9b72611"
BASELINE_DIR="/cache/baseline/${BASELINE_VER}"
BASELINE_PKGTB="${BASELINE_DIR}/${BASELINE_NAME}"
MAX_PKGTB_BYTES=67108864

TC_DIR="/cache/am-toolchains"
TC_SHA="534d20bd56e90838e4aeeacfcd9cb80199545ac1"
TC_SUFFIX="gcc-10.3-linux-4.19-glibc-2.32-binutils-2.36.1"
TC_BIN="${TC_DIR}/brcm-arm-hnd/crosstools-arm_softfp-${TC_SUFFIX}/usr/bin"

SDK_DIR="/cache/sdk"
SDK_RT="${SDK_DIR}/asuswrt/release/src-rt-5.04behnd.4916"
SDK_ROUTER="${SDK_DIR}/asuswrt/release/src/router"
SYSROOT_LIBS="/cache/sysroot-libs"
CCACHE_BIN="/cache/ccache-bin"
export CCACHE_DIR="/cache/ccache"
export LC_ALL=C LANG=C CONFIG_SHELL=/bin/bash

if [[ "$SOURCE_MODE" == "head" ]]; then
    SOURCE_DATE_EPOCH=$(git -C /work log -1 --format=%ct HEAD)
else
    SOURCE_DATE_EPOCH="${HOST_SOURCE_DATE_EPOCH:-$(git -C /work log -1 --format=%ct HEAD)}"
fi
export SOURCE_DATE_EPOCH

mkdir -p "$BASELINE_DIR" /cache/bin "$CCACHE_DIR" "$CCACHE_BIN"

# ---------------------------------------------------------------------------
# Phase 0: One-time persistent bootstrap (skipped in <1s when warm)
# ---------------------------------------------------------------------------
T_BOOT_START=$(date +%s)

# 0a. Baseline .pkgtb, boot.itb, rootfs-template, and baseline-pinned sysroot libs
if [[ ! -f "$BASELINE_PKGTB" ]] || ! echo "$BASELINE_SHA  $BASELINE_PKGTB" | sha256sum -c --status -; then
    echo "==> [bootstrap] Downloading baseline ${BASELINE_NAME}..."
    curl -fL --retry 3 -o "${BASELINE_PKGTB}.part" "$BASELINE_URL"
    echo "$BASELINE_SHA  ${BASELINE_PKGTB}.part" | sha256sum -c -
    mv "${BASELINE_PKGTB}.part" "$BASELINE_PKGTB"
    rm -rf "$BASELINE_DIR/rootfs-template" "$BASELINE_DIR/boot.itb" "$BASELINE_DIR/rootfs.img"
fi

if [[ ! -f "$BASELINE_DIR/boot.itb" || ! -d "$BASELINE_DIR/rootfs-template/www" ]]; then
    echo "==> [bootstrap] Extracting baseline boot.itb and rootfs-template..."
    dumpimage -T flat_dt -p 0 -o "$BASELINE_DIR/boot.itb" "$BASELINE_PKGTB" >/dev/null
    dumpimage -T flat_dt -p 1 -o "$BASELINE_DIR/rootfs.img" "$BASELINE_PKGTB" >/dev/null
    rm -rf "$BASELINE_DIR/rootfs-template"
    unsquashfs -d "$BASELINE_DIR/rootfs-template" "$BASELINE_DIR/rootfs.img" >/dev/null
fi

if [[ "$(cat "$SYSROOT_LIBS/.ready" 2>/dev/null || true)" != "$BASELINE_SHA" ]]; then
    echo "==> [bootstrap] Indexing non-glibc vendor shared libraries (${BASELINE_SHA:0:12})..."
    rm -rf "$SYSROOT_LIBS" && mkdir -p "$SYSROOT_LIBS"
    for d in "$BASELINE_DIR/rootfs-template/lib" "$BASELINE_DIR/rootfs-template/usr/lib"; do
        for f in "$d"/*.so "$d"/*.so.*; do
            [[ -e "$f" ]] || continue
            base=$(basename "$f")
            case "$base" in
                libshared.so*|ld-*|libc.so*|libc-*|libm.so*|libm-*|libpthread*|libdl*|libcrypt.so*|libcrypt-*|librt*|libresolv*|libutil*|libnsl*|libnss_*|libgcc_s*|libstdc++*|libanl*|libBrokenLocale*|libSegFault*|libmemusage*|libpcprofile*|libthread_db*)
                    continue ;;
            esac
            ln -sf "$f" "$SYSROOT_LIBS/$base"
        done
    done
    for f in "$SYSROOT_LIBS"/*.so.*; do
        [[ -e "$f" ]] || continue
        base=$(basename "$f")
        unver="${base%%.so.*}.so"
        [[ -e "$SYSROOT_LIBS/$unver" ]] || ln -sf "$base" "$SYSROOT_LIBS/$unver"
    done
    printf '%s\n' "$BASELINE_SHA" > "$SYSROOT_LIBS/.ready"
fi

# 0b. Native bt10-mksquashfs (rebuilt only if source hash changes)
MKSQ_SRC="/work/asuswrt/release/src-rt-5.04behnd.4916/hostTools/bt10-squashfs"
MKSQ_HASH=$(sha256sum "$MKSQ_SRC/build.sh" "$MKSQ_SRC/bt10-xz.h" "$MKSQ_SRC/squashfs-tools-4.6.1.tar.gz" | sha256sum | awk '{print $1}')
if [[ ! -x /cache/bin/bt10-mksquashfs ]] || [[ "$(cat /cache/bin/bt10-mksquashfs.hash 2>/dev/null || true)" != "$MKSQ_HASH" ]]; then
    echo "==> [bootstrap] Compiling native $(uname -m) bt10-mksquashfs..."
    "$MKSQ_SRC/build.sh" /cache/bin
    echo "$MKSQ_HASH" > /cache/bin/bt10-mksquashfs.hash
fi

# 0c. Pinned am-toolchains + ccache/sysroot compiler wrappers
if [[ ! -x "$TC_BIN/arm-buildroot-linux-gnueabi-gcc" ]]; then
    echo "==> [bootstrap] Sparse-cloning pinned am-toolchains (${TC_SHA:0:12})..."
    rm -rf "$TC_DIR"
    git init "$TC_DIR" >/dev/null
    git -C "$TC_DIR" remote add origin https://github.com/Asuswrt-Merlin/am-toolchains.git
    git -C "$TC_DIR" sparse-checkout init --cone
    git -C "$TC_DIR" sparse-checkout set \
        "brcm-arm-hnd/crosstools-arm_softfp-${TC_SUFFIX}" \
        "brcm-arm-hnd/crosstools-arm-${TC_SUFFIX}" \
        "brcm-arm-hnd/crosstools-aarch64-${TC_SUFFIX}"
    git -C "$TC_DIR" fetch --depth=1 origin "$TC_SHA"
    git -C "$TC_DIR" checkout --quiet FETCH_HEAD
fi

ccache -M 4G >/dev/null
ccache -o sloppiness=time_macros,file_macro >/dev/null
ccache -o hash_dir=false >/dev/null
for tool in arm-buildroot-linux-gnueabi-gcc arm-linux-gcc arm-linux-gnueabi-gcc; do
    cat > "$CCACHE_BIN/$tool" <<EOF
#!/bin/sh
export CCACHE_DIR=/cache/ccache
linking=1
for a in "\$@"; do
  case "\$a" in
    -c|-E|-S|-M|-MM|-dumpmachine|-dumpversion|--version|-v) linking=0; break ;;
  esac
done
if [ "\$linking" = 1 ]; then
  exec "$TC_BIN/$tool" "\$@" -L/cache/sysroot-libs -Wl,-rpath-link,/cache/sysroot-libs
else
  exec /usr/bin/ccache "$TC_BIN/$tool" "\$@"
fi
EOF
    chmod +x "$CCACHE_BIN/$tool"
done

export TOOLCHAIN_BASE="${TC_DIR}/brcm-arm-hnd"
export PATH="${CCACHE_BIN}:${SDK_DIR}/.hostbin:${PATH}:${TC_BIN}:${TOOLCHAIN_BASE}/crosstools-aarch64-${TC_SUFFIX}/usr/bin"

# 0d. Persistent case-sensitive Linux SDK tree + one-time headers
if [[ ! -x "$SDK_DIR/bt10-make" ]]; then
    echo "==> [bootstrap] Preparing persistent case-sensitive Linux SDK in $SDK_DIR..."
    rm -rf "$SDK_DIR"
    /work/tools/prepare-bt10.sh "$SDK_DIR" "$TOOLCHAIN_BASE"
fi

cat > "$SDK_DIR/bt10-prep.mak" <<'EOF'
include Makefile
bin:
	@rm -f $(PROFILE_FILE_PUB) && ln -sf $(PROFILE_FILE) $(PROFILE_FILE_PUB)
	@rm -f $(SRCBASE)/.config && ln -sf $(HND_SRC)/.config $(SRCBASE)/.config
	@rm -f $(LINUXDIR)/.config
	@echo "#define BBOARD_ID $(BOARD_ID)" > router/shared/bbid.h
	@cp router/config_base router/config_$(lowercase_B)
	@cp $(BUSYBOX_DIR)/config_base $(BUSYBOX_DIR)/config_$(lowercase_B)
	@cp $(LINUXDIR)/config_base.6a.$(CUR_CHIP_PROFILE) $(LINUXDIR)/config_$(lowercase_B)
	@$(MAKE) setprofile
	@$(MAKE) cfe_sysdep wl_sysdep rt_ver
EOF

cat > "$SDK_DIR/bt10-top-fast.mak" <<'EOF'
include Makefile
bt10-fast-run:
	@$(MAKE) -C router -f /cache/sdk/bt10-router-fast.mak $(FAST_TARGET)
bt10-fast-rtver: rt_ver
EOF

cat > "$SDK_DIR/bt10-router-fast.mak" <<'EOF'
include Makefile
FAST_CC := /cache/ccache-bin/arm-buildroot-linux-gnueabi-gcc
bt10-fast-hdrs:
	@ln -sfn $(OPENSSL) openssl
	@$(MAKE) $(OPENSSL)/Makefile json-c/stamp-h1 zlib/stamp-h1
bt10-fast-shared:
	+$(MAKE) -C shared -j$(NPROC) CC="$(FAST_CC)" LD="$(FAST_CC)"
bt10-fast-rc:
	@if [ -d rc/prebuild ]; then rsync -rlc rc/prebuild/ rc/; fi
	+$(MAKE) -C rc -j$(NPROC) CC="$(FAST_CC)" LD="$(FAST_CC)" bt10-geo-update bt10-core bt10-probe bt10-diag bt10-bhd rc
bt10-fast-httpd:
	@cd httpd && for pair in \
		"wlioctl.h:$(SRCBASE_DHD)/../components/wlioctl/include/wlioctl.h" \
		"bcmwifi_rates.h:$(SRCBASE_DHD)/shared/bcmwifi/include/bcmwifi_rates.h" \
		"wlioctl_defs.h:$(SRCBASE_DHD)/../components/wlioctl/include/wlioctl_defs.h"; do \
		name=$${pair%%:*}; target=$${pair#*:}; \
		if [ ! -L "$$name" ] || [ "$$(readlink "$$name")" != "$$target" ]; then \
			ln -sfn "$$target" "$$name"; \
		fi; \
	done
	+$(MAKE) -C httpd -j$(NPROC) CC="$(FAST_CC)" LD="$(FAST_CC)"
EOF

if [[ ! -f "$SDK_RT/router/.config" || ! -f "$SDK_RT/router/shared/rtconfig.h" ]]; then
    echo "==> [bootstrap] Running one-time BT10 profile/config setup..."
    cd "$SDK_RT"
    rm -f chip_profile.tmp
    INIT_EXTENDNO=$(python3 /work/tools/bt10-version.py extendno)
    make -f "$SDK_DIR/bt10-prep.mak" SHELL=/bin/bash RCNO= EXTENDNO="$INIT_EXTENDNO" bt10 >/dev/null || true
    [[ -f "$SDK_RT/router/.config" && -f "$SDK_RT/router/shared/rtconfig.h" ]]
fi

if [[ ! -f "$SDK_RT/userspace/public/include/cms_version.h" ]]; then
    make -C "$SDK_RT/userspace/public/include" BUILD_DIR="$SDK_RT" cms_version.h >/dev/null
fi

if [[ ! -f "$SDK_ROUTER/openssl-1.1/include/openssl/opensslconf.h" || ! -f "$SDK_ROUTER/json-c/stamp-h1" || ! -f "$SDK_ROUTER/zlib/stamp-h1" ]]; then
    echo "==> [bootstrap] Generating one-time openssl/json-c/zlib headers..."
    cd "$SDK_RT"
    make -f "$SDK_DIR/bt10-top-fast.mak" SHELL=/bin/bash NPROC="$NPROC" FAST_TARGET=bt10-fast-hdrs bt10-fast-run >/dev/null
    make -C "$SDK_ROUTER/openssl-1.1" include/openssl/opensslconf.h >/dev/null
fi

[[ -L "$SDK_ROUTER/openssl" && "$(readlink "$SDK_ROUTER/openssl")" == "openssl-1.1" ]] || ln -sfn openssl-1.1 "$SDK_ROUTER/openssl"
[[ -L "$SDK_ROUTER/curl-7.21.7" && "$(readlink "$SDK_ROUTER/curl-7.21.7")" == "curl" ]] || ln -sfn curl "$SDK_ROUTER/curl-7.21.7"
rsync -rlc "$SDK_ROUTER/bwdpi_source/include/tdts/sysdeps/bcm6766-tmcfg.h" "$SDK_ROUTER/bwdpi_source/include/tdts/tmcfg.h"
rsync -rlc "$SDK_ROUTER/bwdpi_source/include/udb/sysdeps/bcm6766-tmcfg_udb.h" "$SDK_ROUTER/bwdpi_source/include/udb/tmcfg_udb.h"

# One-time migration on warm /cache/sdk: rebuild compiled (non-prebuilt) rc/*.o
# and BT10 binaries once so every object has a live .d header dependency file.
if [[ ! -f "$SDK_DIR/.rc-mmd-v1" ]]; then
    echo "==> [bootstrap] Seeding automatic .d header dependency tracking for rc/..."
    for obj in "$SDK_ROUTER/rc"/*.o; do
        [[ -e "$obj" ]] || continue
        base=$(basename "$obj")
        [[ -e "$SDK_ROUTER/rc/prebuild/$base" ]] && continue
        rm -f "$obj"
    done
    rm -f "$SDK_ROUTER/rc/bt10-probe" "$SDK_ROUTER/rc/bt10-diag" "$SDK_ROUTER/rc/bt10-bhd"
    touch "$SDK_DIR/.rc-mmd-v1"
fi

T_BOOT_END=$(date +%s)
echo "==> [phase] bootstrap check: $((T_BOOT_END - T_BOOT_START))s"

# ---------------------------------------------------------------------------
# Phase 1: Diff coverage gate + sync BT10 sources (preserving symlinks & .o mtimes)
# ---------------------------------------------------------------------------
T_SYNC_START=$(date +%s)

# Anti-silent-drop gate: inspect every change under asuswrt/release/src/router/
# relative to BASELINE_VER (works for both --source head and --source worktree).
python3 - "$BASELINE_VER" "$SOURCE_MODE" <<'PYEOF'
import fnmatch
import hashlib
import os
import subprocess
import sys

baseline_ver, source_mode = sys.argv[1], sys.argv[2]
prefix = "asuswrt/release/src/router/"


def git_blob_oid(data: bytes, use_sha256: bool) -> str:
    hdr = f"blob {len(data)}\0".encode("ascii")
    h = hashlib.sha256() if use_sha256 else hashlib.sha1()
    h.update(hdr)
    h.update(data)
    return h.hexdigest()


def parse_name_status(args):
    out = subprocess.check_output(["git", "-C", "/work"] + args)
    items = []
    parts = out.split(b"\0")
    i = 0
    while i < len(parts):
        if not parts[i]:
            i += 1
            continue
        status = parts[i].decode("ascii", "replace")
        if status.startswith(("R", "C")):
            if i + 2 >= len(parts):
                break
            old_p = parts[i + 1].decode("utf-8", "surrogateescape")
            new_p = parts[i + 2].decode("utf-8", "surrogateescape")
            items.append(("D", old_p))
            items.append(("A", new_p))
            i += 3
        else:
            if i + 1 >= len(parts):
                break
            p = parts[i + 1].decode("utf-8", "surrogateescape")
            items.append((status[0], p))
            i += 2
    return items


def collect_case_siblings(tree_prefix: str):
    tree_out = subprocess.check_output(["git", "-C", "/work", "ls-tree", "-r", "-z", "HEAD", "--", tree_prefix])
    by_lower = {}
    blob_of = {}
    for entry in tree_out.split(b"\0"):
        if not entry:
            continue
        meta, path_b = entry.split(b"\t", 1)
        sha = meta.decode("ascii").split()[2]
        path = path_b.decode("utf-8", "surrogateescape")
        blob_of[path] = sha
        by_lower.setdefault(path.lower(), []).append(path)
    case_siblings = {
        p: [s for s in group if s != p]
        for group in by_lower.values()
        if len(group) > 1
        for p in group
    }
    return blob_of, case_siblings


def collect_tree_changes(tree_prefix: str, handle_case_collisions: bool):
    tree_changed = {}
    for st, p in parse_name_status(["diff", "-z", "--name-status", f"{baseline_ver}..HEAD", "--", tree_prefix]):
        tree_changed[p] = st
    if source_mode == "worktree":
        blob_of, case_siblings = collect_case_siblings(tree_prefix) if handle_case_collisions else ({}, {})
        use_sha256 = any(len(sha) == 64 for sha in blob_of.values())
        for st, p in parse_name_status(["diff", "-z", "--name-status", "HEAD", "--", tree_prefix]):
            if handle_case_collisions and st == "M" and p in case_siblings:
                disk = os.path.join("/work", p)
                if os.path.isfile(disk) and not os.path.islink(disk):
                    with open(disk, "rb") as f:
                        disk_oid = git_blob_oid(f.read(), use_sha256)
                    if any(disk_oid == blob_of.get(sib) for sib in case_siblings[p]):
                        continue
            tree_changed[p] = st
        untracked = subprocess.check_output(
            ["git", "-C", "/work", "ls-files", "-z", "--others", "--exclude-standard", "--", tree_prefix]
        )
        for p_b in untracked.split(b"\0"):
            if not p_b:
                continue
            p = p_b.decode("utf-8", "surrogateescape")
            if p in blob_of:
                continue
            tree_changed[p] = "A"
    return tree_changed


# Identify macOS/Windows case-collision sibling blobs in HEAD across the ENTIRE
# asuswrt/ tree so checkout overwrite artifacts under iptables-* and
# kernel/linux-4.19 do not false-fail --source worktree, while ANY real edit or
# committed change anywhere under asuswrt/ (router/, router-sysdep/, kernel/,
# bcmdrivers/, userspace/, targets/, shared/, bootloaders/, rdp/, data-model/,
# etc.) outside explicit Phase 1-4 coverage rules is 100% intercepted.
all_changed = collect_tree_changes("asuswrt/", handle_case_collisions=True)

# Explicit coverage rules matching Phase 1-4 of bt10-fast-build.sh.
COVERED_EXACT = {
    "shared/Makefile",
    "rc/Makefile",
    "httpd/Makefile",
    "adguardhome/credentials.h",
    "singbox/feeds/install.sh",
    "singbox/feeds/NOTICE.txt",
    "singbox/feeds/SHA256SUMS",
    "singbox/feeds/feeds.json",
    "singbox/qr/sbqr.js",
    "singbox/qr/SHA256SUMS",
    "singbox/squash-order.py",
    "www/Advanced_SingBox.asp",
    "www/Main_WirelessDiag_Content.asp",
    "www/css/singbox.css",
    "www/js/singbox.js",
    "www/js/bt10-adguard.js",
    "www/js/bt10-wireless-diag.js",
    "www/require/menuTrees/menuTree.js",
    "www/aimesh/aimesh_topology.html",
}

COVERED_GLOBS = (
    "shared/*.c",
    "shared/*.h",
    "shared/sysdeps/broadcom/*.c",
    "shared/sysdeps/broadcom/*.h",
    "rc/*.c",
    "rc/*.h",
    "rc/sysdeps/broadcom/*.c",
    "rc/sysdeps/broadcom/*.h",
    "rc/prebuild/*.o",
    "httpd/*.c",
    "httpd/*.h",
    "httpd/sysdeps/broadcom/*.c",
    "httpd/sysdeps/broadcom/*.h",
    "singbox/*.c",
    "singbox/*.h",
    "singbox/geo/*.c",
    "singbox/geo/*.h",
    "singbox/core/*.c",
    "singbox/core/*.h",
    "singbox/core/xz/*.h",
    "singbox/feeds/*.srs",
)

NON_RUNTIME_EXACT = {
    "www/Makefile",
    "singbox/feeds/sync.py",
    "singbox/feeds/test_sync.py",
    "singbox/feeds/verify.py",
    "singbox/feeds/SOURCES.md",
    "singbox/feeds/.gitattributes",
    "singbox/feeds/CC-BY-SA-4.0.txt",
    "singbox/feeds/GPL-3.0.txt",
}

NON_RUNTIME_GLOBS = (
    "singbox/feeds/source/*",
    "singbox/tests/*",
    "adguardhome/tests/*",
)


def is_covered(rel: str, st: str) -> bool:
    if rel in NON_RUNTIME_EXACT or any(fnmatch.fnmatch(rel, g) for g in NON_RUNTIME_GLOBS):
        return True
    if st == "D":
        return False
    if rel in COVERED_EXACT:
        return True
    for g in COVERED_GLOBS:
        # Restrict top-level single-* globs to not cross subdirectories
        if rel.count("/") == g.count("/") and fnmatch.fnmatch(rel, g):
            return True
    return False


sysdep_prefix = "asuswrt/release/src-rt-5.04behnd.4916/router-sysdep/"
sysdep_covered = {"wlan/scripts/wlinc.sh"}

uncovered = []
router_cnt = 0
sysdep_cnt = 0
other_cnt = 0
for p in sorted(all_changed):
    st = all_changed[p]
    if p.startswith(prefix):
        router_cnt += 1
        rel = p[len(prefix):]
        if not is_covered(rel, st):
            uncovered.append(f"  [{st}] {p}")
    elif p.startswith(sysdep_prefix):
        sysdep_cnt += 1
        rel = p[len(sysdep_prefix):]
        if st == "D" or rel not in sysdep_covered:
            uncovered.append(f"  [{st}] {p}")
    else:
        other_cnt += 1
        uncovered.append(f"  [{st}] {p}")

if uncovered:
    sys.stderr.write(
        f"ERROR: Fast build does not cover {len(uncovered)} path(s) changed relative to {baseline_ver}.\n"
        f"Refusing to silently drop changes. Update tools/bt10-fast-build.sh or run a full SDK build:\n"
        + "\n".join(uncovered) + "\n"
    )
    sys.exit(1)

print(
    f"==> [gate] diff coverage check PASS ({len(all_changed)} asuswrt/ changed paths vs {baseline_ver}: "
    f"{router_cnt} router + {sysdep_cnt} router-sysdep + {other_cnt} other, 0 uncovered)"
)
PYEOF

SYNC_PATHS=(
    VERSION
    tools
    asuswrt/release/src-rt-5.04behnd.4916/router-sysdep/wlan/scripts/wlinc.sh
    asuswrt/release/src/router/shared
    asuswrt/release/src/router/rc
    asuswrt/release/src/router/httpd
    asuswrt/release/src/router/www
    asuswrt/release/src/router/singbox
    asuswrt/release/src/router/adguardhome
)

if [[ "$SOURCE_MODE" == "head" ]]; then
    SRC_REV=$(git -C /work rev-parse --short HEAD)
    echo "==> [sync] Exporting BT10 sources from git HEAD ($SRC_REV)..."
    git -C /work archive HEAD "${SYNC_PATHS[@]}" | tar -xf - -C "$SRC_SNAP"
else
    SRC_REV="worktree-$(git -C /work rev-parse --short HEAD)"
    echo "==> [sync] Exporting git-tracked & non-ignored BT10 sources from working tree ($SRC_REV)..."
    python3 - "$SRC_SNAP" "${SYNC_PATHS[@]}" <<'PYEOF'
import os
import shutil
import subprocess
import sys

dst_root = sys.argv[1]
paths = sys.argv[2:]
out = subprocess.check_output(
    ["git", "-C", "/work", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--"] + paths
)
for rel_b in out.split(b"\0"):
    if not rel_b:
        continue
    rel = rel_b.decode("utf-8", "surrogateescape")
    src = os.path.join("/work", rel)
    if not os.path.lexists(src):
        continue
    dst = os.path.join(dst_root, rel)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.islink(src):
        if os.path.lexists(dst):
            os.unlink(dst)
        os.symlink(os.readlink(src), dst)
    elif os.path.isfile(src):
        shutil.copy2(src, dst)
PYEOF
fi

# Checksum + symlink sync preserves mtimes of unchanged files and in-tree symlinks (e.g. rc/tc_ver.h).
rsync -rlc "$SRC_SNAP/VERSION" "$SDK_DIR/VERSION"
rsync -rlc --quiet "$SRC_SNAP/tools/" "$SDK_DIR/tools/"
rsync -rlc "$SRC_SNAP/asuswrt/release/src-rt-5.04behnd.4916/router-sysdep/wlan/scripts/wlinc.sh" \
    "$SDK_RT/router-sysdep/wlan/scripts/wlinc.sh"
for sub in shared rc httpd www singbox adguardhome; do
    extra_rsync=()
    if [[ "$sub" == "rc" ]]; then
        # Align with COVERED_GLOBS (rc/prebuild/*.o) and bt10-fast-rc while
        # still preserving mtimes of compiled rc/*.o objects.
        extra_rsync=(--include='/prebuild/' --include='/prebuild/*.o')
    fi
    rsync -rlc --quiet \
        "${extra_rsync[@]}" \
        --exclude='*.o' --exclude='*.d' --exclude='.*.d' --exclude='*.a' --exclude='*.so' \
        --exclude='.*.depend' --exclude='*.prep' \
        --exclude='version.h' --exclude='version' --exclude='rtconfig.h' --exclude='bbid.h' \
        --exclude='wlioctl.h' --exclude='bcmwifi_rates.h' --exclude='wlioctl_defs.h' \
        "$SRC_SNAP/asuswrt/release/src/router/$sub/" \
        "$SDK_ROUTER/$sub/"
done

EXTENDNO=$(python3 "$SRC_SNAP/tools/bt10-version.py" extendno)
FW_VER=$(tr -d '\r\n ' < "$SRC_SNAP/VERSION")
PKGTB_NAME="BT10_3.0.0.6_102_${EXTENDNO}_nand_squashfs.pkgtb"

# Update version.h ONLY when EXTENDNO changes so version.o/libshared.so aren't needlessly dirtied.
if [[ "$(cat "$SDK_DIR/.last-extendno" 2>/dev/null || true)" != "$EXTENDNO" ]]; then
    echo "==> [sync] Updating version.h for EXTENDNO=$EXTENDNO..."
    cd "$SDK_RT"
    make -f "$SDK_DIR/bt10-top-fast.mak" SHELL=/bin/bash RCNO= EXTENDNO="$EXTENDNO" bt10-fast-rtver >/dev/null
    echo "$EXTENDNO" > "$SDK_DIR/.last-extendno"
fi

T_SYNC_END=$(date +%s)
echo "==> [phase] source sync ($SOURCE_MODE $SRC_REV -> $FW_VER, epoch=$SOURCE_DATE_EPOCH): $((T_SYNC_END - T_SYNC_START))s"

# ---------------------------------------------------------------------------
# Phase 2: Incremental parallel cross-compilation with ccache
# ---------------------------------------------------------------------------
T_COMP_START=$(date +%s)
cd "$SDK_RT"
ccache -z >/dev/null
run_make() {
    local target="$1"
    if ! make -f "$SDK_DIR/bt10-top-fast.mak" SHELL=/bin/bash NPROC="$NPROC" FAST_TARGET="$target" bt10-fast-run >"$MAKE_LOG" 2>&1; then
        tail -n 80 "$MAKE_LOG" >&2
        return 1
    fi
}
run_make bt10-fast-shared
run_make bt10-fast-rc
run_make bt10-fast-httpd
rm -f "$MAKE_LOG"
T_COMP_END=$(date +%s)
echo "==> [phase] incremental cross-compile (shared + rc + bt10-* + httpd): $((T_COMP_END - T_COMP_START))s"
ccache -s | grep -E 'Hits:|Misses:|Cacheable calls:|Cache size' || true

if [[ $BOOTSTRAP_ONLY -eq 1 ]]; then
    echo "==> Bootstrap complete in $(($(date +%s) - T_TOTAL_START))s."
    exit 0
fi

# ---------------------------------------------------------------------------
# Phase 3: Stage rootfs from baseline template + updated BT10 binaries/assets
# ---------------------------------------------------------------------------
T_STAGE_START=$(date +%s)
cp -a "$BASELINE_DIR/rootfs-template/." "$STAGE_ROOTFS/"

STRIP="$TC_BIN/arm-buildroot-linux-gnueabi-strip"
install_bin() {
    local src="$1" dst="$2" mode="$3"
    install -m "$mode" "$src" "$STAGE_ROOTFS/$dst"
    "$STRIP" "$STAGE_ROOTFS/$dst"
    chmod "$mode" "$STAGE_ROOTFS/$dst"
}

install_bin "$SDK_ROUTER/shared/libshared.so" "usr/lib/libshared.so" 0755
install_bin "$SDK_ROUTER/rc/rc" "sbin/rc" 0500
install_bin "$SDK_ROUTER/httpd/httpd" "usr/sbin/httpd" 0500
install_bin "$SDK_ROUTER/rc/bt10-bhd" "usr/sbin/bt10-bhd" 0500
install_bin "$SDK_ROUTER/rc/bt10-diag" "usr/sbin/bt10-diag" 0500
install_bin "$SDK_ROUTER/rc/bt10-probe" "usr/sbin/bt10-probe" 0500
install_bin "$SDK_ROUTER/rc/bt10-core" "usr/sbin/bt10-core" 0500
install_bin "$SDK_ROUTER/rc/bt10-geo-update" "usr/sbin/bt10-geo-update" 0500
install -m 0755 "$SRC_SNAP/tools/bt10-backhaul-qos.sh" "$STAGE_ROOTFS/usr/sbin/bt10-backhaul-qos"
install -m 0755 "$SRC_SNAP/asuswrt/release/src-rt-5.04behnd.4916/router-sysdep/wlan/scripts/wlinc.sh" \
    "$STAGE_ROOTFS/bin/wlinc.sh"

# Sync bundled sing-box feeds (matches FEEDS_BUILTIN in singbox/geo/store.h)
sh "$SRC_SNAP/asuswrt/release/src/router/singbox/feeds/install.sh" "$STAGE_ROOTFS" >/dev/null

# Verify & sync pinned QR bundle (matches www/Makefile)
(cd "$SRC_SNAP/asuswrt/release/src/router/singbox/qr" && sha256sum -c SHA256SUMS >/dev/null)
install -d "$STAGE_ROOTFS/www/js/sbqr"
install -m 0644 "$SRC_SNAP/asuswrt/release/src/router/singbox/qr/sbqr.js" "$STAGE_ROOTFS/www/js/sbqr/sbqr.js"

# Sync all direct-copy BT10 custom Web files (0 dictionary tags)
install -m 0644 "$SRC_SNAP/asuswrt/release/src/router/www/Main_WirelessDiag_Content.asp" \
    "$STAGE_ROOTFS/www/Main_WirelessDiag_Content.asp"
install -m 0644 "$SRC_SNAP/asuswrt/release/src/router/www/css/singbox.css" \
    "$STAGE_ROOTFS/www/css/singbox.css"
install -m 0644 "$SRC_SNAP/asuswrt/release/src/router/www/js/singbox.js" \
    "$STAGE_ROOTFS/www/js/singbox.js"
install -m 0644 "$SRC_SNAP/asuswrt/release/src/router/www/js/bt10-adguard.js" \
    "$STAGE_ROOTFS/www/js/bt10-adguard.js"
install -m 0644 "$SRC_SNAP/asuswrt/release/src/router/www/js/bt10-wireless-diag.js" \
    "$STAGE_ROOTFS/www/js/bt10-wireless-diag.js"

# Sync dict-numbered BT10 custom Web files while preserving ASUS AUTODICT numeric IDs:
#   1) Advanced_SingBox.asp
#   2) require/menuTrees/menuTree.js -> require/modules/menuTree.js (with BT10 adGuard strip)
#   3) aimesh/aimesh_topology.html (BT10_BACKHAUL_BEGIN..END merge + outside-block drift guard)
python3 - "$BASELINE_VER" \
           "$SRC_SNAP/asuswrt/release/src/router/www" \
           "$BASELINE_DIR/rootfs-template/www" \
           "$STAGE_ROOTFS/www" <<'PYEOF'
import os
import re
import subprocess
import sys
from pathlib import Path

baseline_ver = sys.argv[1]
src_www = Path(sys.argv[2])
base_www = Path(sys.argv[3])
stage_www = Path(sys.argv[4])


def git_show_text(rel: str) -> str:
    return subprocess.check_output(
        ["git", "-C", "/work", "show", f"{baseline_ver}:asuswrt/release/src/router/www/{rel}"]
    ).decode("utf-8-sig")


def build_dict_map(base_src_text: str, base_dst_text: str, label: str) -> dict:
    s_tags = re.findall(r"<#([^#]+)#>", base_src_text)
    d_tags = re.findall(r"<#([^#]+)#>", base_dst_text)
    if len(s_tags) != len(d_tags):
        raise RuntimeError(f"{label}: dict tag count mismatch ({len(s_tags)} vs {len(d_tags)})")
    mapping = {}
    for sym, num in zip(s_tags, d_tags):
        if not num.isdigit():
            raise RuntimeError(f"{label}: expected numeric dict tag in baseline, got <#{num}#>")
        if sym in mapping and mapping[sym] != num:
            raise RuntimeError(f"{label}: conflicting mapping for <#{sym}#>: {mapping[sym]} vs {num}")
        mapping[sym] = num
    return mapping


def substitute_tags(text: str, mapping: dict, label: str) -> str:
    def repl(m):
        tok = m.group(1)
        if tok.isdigit():
            return m.group(0)
        if tok not in mapping:
            raise RuntimeError(f"{label}: unknown dictionary tag <#{tok}#>; run full SDK build")
        return f"<#{mapping[tok]}#>"
    out = re.sub(r"<#([^#]+)#>", repl, text)
    leftover = [t for t in re.findall(r"<#([^#]+)#>", out) if not t.isdigit()]
    if leftover:
        raise RuntimeError(f"{label}: unresolved dictionary tags remain: {leftover[:5]}")
    return out


# 1) Advanced_SingBox.asp
sb_map = build_dict_map(
    git_show_text("Advanced_SingBox.asp"),
    (base_www / "Advanced_SingBox.asp").read_text("utf-8-sig"),
    "Advanced_SingBox.asp",
)
sb_out = substitute_tags((src_www / "Advanced_SingBox.asp").read_text("utf-8-sig"), sb_map, "Advanced_SingBox.asp")
sb_dst = stage_www / "Advanced_SingBox.asp"
sb_dst.write_text(sb_out, "utf-8")
os.chmod(sb_dst, 0o644)


# 2) require/menuTrees/menuTree.js -> require/modules/menuTree.js
def preprocess_menu_tree(raw: str) -> str:
    # Mirror www/Makefile BT10 adGuard_DNS.asp removal + comment cleanup for AUTODICT mapping
    out_lines = []
    skip_adguard = False
    for line in raw.splitlines(True):
        if '{url: "adGuard_DNS.asp",' in line:
            continue
        if 'if(!isSupport("adguard_dns")){' in line:
            skip_adguard = True
            continue
        if skip_adguard:
            if line.strip() == "}":
                skip_adguard = False
            continue
        out_lines.append(line)
    text = "".join(out_lines)
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"(?m)^\s*//.*$", "", text)
    return text


mt_map = build_dict_map(
    preprocess_menu_tree(git_show_text("require/menuTrees/menuTree.js")),
    (base_www / "require/modules/menuTree.js").read_text("utf-8-sig"),
    "require/modules/menuTree.js",
)
mt_out = substitute_tags(
    preprocess_menu_tree((src_www / "require/menuTrees/menuTree.js").read_text("utf-8-sig")),
    mt_map,
    "require/modules/menuTree.js",
)
mt_dst = stage_www / "require/modules/menuTree.js"
mt_dst.write_text(mt_out, "utf-8")
os.chmod(mt_dst, 0o644)


# 3) aimesh/aimesh_topology.html
begin, end = "// BT10_BACKHAUL_BEGIN", "// BT10_BACKHAUL_END"


def split_bh(text: str, label: str):
    if begin not in text or end not in text:
        raise RuntimeError(f"{label}: missing BT10_BACKHAUL_BEGIN/END markers")
    i0 = text.index(begin)
    i1 = text.index(end, i0) + len(end)
    return text[:i0], text[i0:i1], text[i1:]


base_src_pre, _, base_src_post = split_bh(git_show_text("aimesh/aimesh_topology.html"), "baseline aimesh_topology.html")
cur_src_pre, cur_bh, cur_src_post = split_bh((src_www / "aimesh/aimesh_topology.html").read_text("utf-8-sig"), "source aimesh_topology.html")
if cur_src_pre != base_src_pre or cur_src_post != base_src_post:
    raise RuntimeError(
        "aimesh/aimesh_topology.html changed outside BT10_BACKHAUL_BEGIN..END relative to "
        f"{baseline_ver}; update merge logic or run full SDK build"
    )
dst_path = stage_www / "aimesh/aimesh_topology.html"
dst_pre, _, dst_post = split_bh(dst_path.read_text("utf-8-sig"), "staged aimesh_topology.html")
dst_path.write_text(dst_pre + cur_bh + dst_post, "utf-8")
os.chmod(dst_path, 0o644)
PYEOF

# Mirror asuswrt/release/src/router/www/Makefile:314-315 BOM strip & non-ASCII pre-escaping.
perl -CSD -pi -e 's/^\x{feff}//; s/([^\x00-\x7f])/sprintf("&#%d;",ord($1))/ge' \
    "$STAGE_ROOTFS/www/Advanced_SingBox.asp" \
    "$STAGE_ROOTFS/www/Main_WirelessDiag_Content.asp"
perl -CSD -pi -e 's/^\x{feff}//; s/([^\x00-\x7f])/sprintf("\\u%04x",ord($1))/ge' \
    "$STAGE_ROOTFS/www/js/singbox.js" \
    "$STAGE_ROOTFS/www/js/bt10-adguard.js" \
    "$STAGE_ROOTFS/www/js/bt10-wireless-diag.js" \
    "$STAGE_ROOTFS/www/require/modules/menuTree.js" \
    "$STAGE_ROOTFS/www/aimesh/aimesh_topology.html"

chmod 4755 "$STAGE_ROOTFS/bin/busybox"

# Clamp all staged timestamps deterministically to SOURCE_DATE_EPOCH.
find "$STAGE_ROOTFS" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +

T_STAGE_END=$(date +%s)
echo "==> [phase] rootfs staging: $((T_STAGE_END - T_STAGE_START))s"

# ---------------------------------------------------------------------------
# Phase 4: Native multi-core deterministic SquashFS 1 MiB XZ/ARM + local FIT .pkgtb
# ---------------------------------------------------------------------------
T_SQ_START=$(date +%s)
python3 "$SRC_SNAP/asuswrt/release/src/router/singbox/squash-order.py" "$STAGE_ROOTFS" > "$SORT_FILE"
env -u SOURCE_DATE_EPOCH /cache/bin/bt10-mksquashfs "$STAGE_ROOTFS" "$ROOTFS_IMG" \
    -noappend -all-root -reproducible \
    -mkfs-time "$SOURCE_DATE_EPOCH" -all-time "$SOURCE_DATE_EPOCH" -root-time "$SOURCE_DATE_EPOCH" \
    -comp xz -b 1M -Xbcj arm -always-use-fragments \
    -sort "$SORT_FILE" -processors "$NPROC" \
    -p 'bin/busybox m 4755 0 0' -quiet >/dev/null
T_SQ_END=$(date +%s)
echo "==> [phase] native $(uname -m) bt10-mksquashfs (${NPROC} cores): $((T_SQ_END - T_SQ_START))s ($(stat -c%s "$ROOTFS_IMG") bytes)"

T_FIT_START=$(date +%s)
cat > "$OUTER_ITS" <<EOF
/dts-v1/;

/ {
    description = "BT10";
    asus = "ASUSFLAG#1";
    #address-cells = <1>;

    images {
        bootfs_6766_a0+ {
            description = "bootfs";
            data = /incbin/("${BASELINE_DIR}/boot.itb");
            type = "multi";
            compression = "none";
            hash-1 {
                algo = "sha256";
            };
        };

        nand_squashfs {
            description = "rootfs";
            data = /incbin/("${ROOTFS_IMG}");
            type = "filesystem";
            compression = "none";
            hash-1 {
                algo = "sha256";
            };
        };
    };

    configurations {
        default = "conf_6766_a0+_nand_squashfs";

        conf_6766_a0+_nand_squashfs {
            description = "Brcm Image Bundle";
            bootfs = "bootfs_6766_a0+";
            rootfs = "nand_squashfs";
            compatible = "flash=nand;chip=6766;rev=a0+;ip=ipv6,ipv4;ddr=ddr3,ddr4,lpddr4;fstype=squashfs";
        };
    };
};
EOF

STAGED_PKGTB="${BUILD_TMP}/${PKGTB_NAME}.verified"
mkimage -E -f "$OUTER_ITS" "$STAGED_PKGTB" >/dev/null
PKGTB_BYTES=$(stat -c%s "$STAGED_PKGTB")
T_FIT_END=$(date +%s)
echo "==> [phase] outer FIT mkimage (local /tmp): $((T_FIT_END - T_FIT_START))s (${PKGTB_BYTES} bytes)"

# ---------------------------------------------------------------------------
# Phase 5: Secondary two-layer FIT + SquashFS + QEMU + Web verification (pre-publish)
# ---------------------------------------------------------------------------
if [[ $SKIP_VERIFY -eq 0 ]]; then
    T_VER_START=$(date +%s)
    echo "==> [verify] Unpacking and verifying ${PKGTB_NAME} before publish..."

    # 1. Enforce Broadcom CMS_IMAGE_MAX_ALLOC_LEN (< 64 MiB)
    if [[ "$PKGTB_BYTES" -ge "$MAX_PKGTB_BYTES" ]]; then
        echo "ERROR: .pkgtb size ${PKGTB_BYTES} >= ${MAX_PKGTB_BYTES} (64 MiB CMS_IMAGE_MAX_ALLOC_LEN)" >&2
        exit 1
    fi

    # 2. Verify outer FIT metadata, extract images, and directly check FIT DTB hash-1 values
    OUTER_DTS=$(dtc -I dtb -O dts "$STAGED_PKGTB" 2>/dev/null)
    grep -q 'asus = "ASUSFLAG#1";' <<<"$OUTER_DTS"
    grep -q 'default = "conf_6766_a0+_nand_squashfs";' <<<"$OUTER_DTS"
    grep -q 'compatible = "flash=nand;chip=6766;rev=a0+;ip=ipv6,ipv4;ddr=ddr3,ddr4,lpddr4;fstype=squashfs";' <<<"$OUTER_DTS"
    dumpimage -l "$STAGED_PKGTB" >/dev/null
    dumpimage -T flat_dt -p 0 -o "$VERIFY_DIR/boot.itb" "$STAGED_PKGTB" >/dev/null
    dumpimage -T flat_dt -p 1 -o "$VERIFY_DIR/rootfs.img" "$STAGED_PKGTB" >/dev/null
    cmp -s "$VERIFY_DIR/boot.itb" "$BASELINE_DIR/boot.itb"
    cmp -s "$VERIFY_DIR/rootfs.img" "$ROOTFS_IMG"

    python3 - "$STAGED_PKGTB" "$VERIFY_DIR/boot.itb" "$VERIFY_DIR/rootfs.img" <<'PYEOF'
import hashlib
import subprocess
import sys

pkgtb, boot_path, rootfs_path = sys.argv[1], sys.argv[2], sys.argv[3]
checks = [
    ("/images/bootfs_6766_a0+/hash-1", boot_path, "bootfs"),
    ("/images/nand_squashfs/hash-1", rootfs_path, "rootfs"),
]
for node, img_path, label in checks:
    algo = subprocess.check_output(["fdtget", pkgtb, node, "algo"], text=True).strip()
    if algo != "sha256":
        raise SystemExit(f"ERROR: FIT {label} hash-1 algo is '{algo}', expected 'sha256'")
    raw_hex = subprocess.check_output(["fdtget", "-t", "bx", pkgtb, node, "value"], text=True).split()
    if len(raw_hex) != 32:
        raise SystemExit(f"ERROR: FIT {label} hash-1 value length is {len(raw_hex)} bytes, expected 32")
    dtb_sha = bytes(int(tok, 16) for tok in raw_hex).hex()
    h = hashlib.sha256()
    with open(img_path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    actual_sha = h.hexdigest()
    if dtb_sha != actual_sha:
        raise SystemExit(f"ERROR: FIT {label} hash-1 mismatch: DTB={dtb_sha} vs actual={actual_sha}")
PYEOF

    # 3. Verify inner boot.itb FIT integrity (6 images + SHA-256)
    INNER_LIST=$(dumpimage -l "$VERIFY_DIR/boot.itb")
    [[ $(grep -c "Hash algo:    sha256" <<<"$INNER_LIST") -eq 6 ]]

    # 4. Verify SquashFS superblock, 0/0 ownership across ALL entries, and exact entry count
    SQ_SUPER=$(unsquashfs -s "$VERIFY_DIR/rootfs.img")
    grep -q "Compression xz" <<<"$SQ_SUPER"
    grep -q "Block size 1048576" <<<"$SQ_SUPER"
    grep -q "Filters selected: arm" <<<"$SQ_SUPER"
    grep -q "Always-use-fragments option is specified" <<<"$SQ_SUPER"

    BASE_ENTRIES=$(unsquashfs -lln "$BASELINE_DIR/rootfs.img" | wc -l)
    SQ_LIST="$VERIFY_DIR/rootfs.lln"
    unsquashfs -lln "$VERIFY_DIR/rootfs.img" > "$SQ_LIST"
    NEW_ENTRIES=$(wc -l < "$SQ_LIST")
    NON_ROOT_ENTRIES=$(awk '$2 != "0/0" {c++} END {print c+0}' "$SQ_LIST")
    if [[ "$NON_ROOT_ENTRIES" -ne 0 ]]; then
        echo "ERROR: Found ${NON_ROOT_ENTRIES} non-0/0 owned entries in SquashFS:" >&2
        awk '$2 != "0/0"' "$SQ_LIST" | head -n 20 >&2
        exit 1
    fi
    if [[ "$NEW_ENTRIES" -ne "$BASE_ENTRIES" ]]; then
        echo "ERROR: Entry count mismatch: got ${NEW_ENTRIES}, expected ${BASE_ENTRIES}" >&2
        exit 1
    fi

    # 5. Unpack rootfs and verify permissions, version, defaults, feeds, QEMU ld
    unsquashfs -d "$VERIFY_DIR/rootfs" "$VERIFY_DIR/rootfs.img" >/dev/null
    R="$VERIFY_DIR/rootfs"
    [[ "$(stat -c '%a' "$R/bin/busybox")" == "4755" ]]
    [[ "$(stat -c '%a' "$R/sbin/rc")" == "500" ]]
    [[ "$(stat -c '%a' "$R/usr/sbin/httpd")" == "500" ]]
    [[ "$(stat -c '%a' "$R/usr/lib/libshared.so")" == "755" ]]
    [[ "$(stat -c '%a' "$R/usr/sbin/bt10-backhaul-qos")" == "755" ]]
    [[ "$(stat -c '%a' "$R/bin/wlinc.sh")" == "755" ]]
    cmp -s "$SRC_SNAP/tools/bt10-backhaul-qos.sh" "$R/usr/sbin/bt10-backhaul-qos"
    cmp -s "$SRC_SNAP/asuswrt/release/src-rt-5.04behnd.4916/router-sysdep/wlan/scripts/wlinc.sh" "$R/bin/wlinc.sh"
    qemu-arm -L "$R" "$R/bin/busybox" sh -n "$R/usr/sbin/bt10-backhaul-qos"
    qemu-arm -L "$R" "$R/bin/busybox" sh -n "$R/bin/wlinc.sh"
    grep -Fq 'bt10_radio_cpu' "$R/bin/wlinc.sh"
    grep -Fq 'BT10:crossbow_socket\[[0-4]\])' "$R/bin/wlinc.sh"
    for b in bt10-bhd bt10-diag bt10-probe bt10-core bt10-geo-update; do
        [[ "$(stat -c '%a' "$R/usr/sbin/$b")" == "500" ]]
    done

    for sym in /proc/sys/net/core/netdev_budget /proc/sys/net/core/netdev_budget_usecs /proc/sys/net/core/netdev_max_backlog expected_count ext_busy; do
        grep -Fqa "$sym" "$R/sbin/rc" || { echo "ERROR: Missing '$sym' in unpacked /sbin/rc" >&2; exit 1; }
    done
    for sym in BT10_BH_SKIP /var/run/bt10-backhaul-qos.accel /proc/pktfwd_dhd/enable /proc/pktfwd_wl/enable "uplink dev=" bt10-bhq. fq_codel learning coverage; do
        grep -Fqa "$sym" "$R/usr/sbin/bt10-bhd" || { echo "ERROR: Missing '$sym' in unpacked /usr/sbin/bt10-bhd" >&2; exit 1; }
    done
    for sym in not-in-mlo CLIENTS_DELTA RADIO_RT PKTFWD ACS_RT; do
        grep -Fqa "$sym" "$R/usr/sbin/bt10-diag" || { echo "ERROR: Missing '$sym' in unpacked /usr/sbin/bt10-diag" >&2; exit 1; }
    done
    grep -Fqa "ps_transition" "$R/usr/sbin/bt10-probe" || { echo "ERROR: Missing 'ps_transition' in unpacked /usr/sbin/bt10-probe" >&2; exit 1; }

    # Stage 2 + R1-BE (asus-2026.13) PAN, ABI & stack-frame static regression gates:
    READELF="$TC_BIN/arm-buildroot-linux-gnueabi-readelf"
    OBJDUMP="$TC_BIN/arm-buildroot-linux-gnueabi-objdump"
    STRINGS="$TC_BIN/arm-buildroot-linux-gnueabi-strings"
    NM="$TC_BIN/arm-buildroot-linux-gnueabi-nm"
    for bin_pair in "$SDK_ROUTER/rc/bt10-bhd:$R/usr/sbin/bt10-bhd" "$SDK_ROUTER/rc/bt10-diag:$R/usr/sbin/bt10-diag"; do
        unstripped="${bin_pair%%:*}"
        stripped="${bin_pair#*:}"
        NM_OUT=$("$NM" "$unstripped" 2>/dev/null)
        STR_OUT=$("$STRINGS" "$stripped")
        if grep -Fq "pktfwd_read" <<<"$NM_OUT"; then
            echo "ERROR: Forbidden symbol 'pktfwd_read' found in $unstripped" >&2
            exit 1
        fi
        if grep -Fq "pktfwd_read" <<<"$STR_OUT"; then
            echo "ERROR: Forbidden string 'pktfwd_read' found in $stripped" >&2
            exit 1
        fi
    done
    DIAG_STR=$("$STRINGS" "$R/usr/sbin/bt10-diag")
    if grep -Exq '(taf|taf_enable|ampdu_atf_us)' <<<"$DIAG_STR"; then
        echo "ERROR: Forbidden iovar string (taf/taf_enable/ampdu_atf_us) found in $R/usr/sbin/bt10-diag" >&2
        exit 1
    fi
    if grep -Fqa "ampdu_atf_us" "$R/usr/sbin/bt10-diag"; then
        echo "ERROR: Forbidden substring 'ampdu_atf_us' found in $R/usr/sbin/bt10-diag" >&2
        exit 1
    fi
    for wl_bin in bt10-diag bt10-bhd bt10-probe; do
        BIN_UND=$("$READELF" --dyn-syms -W "$R/usr/sbin/$wl_bin" | awk '$7 == "UND" {print $8}' | sed 's/@.*//')
        if grep -Exq '(wl_ioctl|wl_iovar_get|wl_iovar_getint|wl_iovar_getbuf)' <<<"$BIN_UND"; then
            echo "ERROR: Unzeroed external libshared.so wl_ioctl/wl_iovar_* import found in $R/usr/sbin/$wl_bin" >&2
            exit 1
        fi
        BIN_NM=$("$NM" "$SDK_ROUTER/rc/$wl_bin" 2>/dev/null)
        grep -Fq "bt10_wl_ioctl" <<<"$BIN_NM" || {
            echo "ERROR: Missing local zeroed ioctl helper 'bt10_wl_ioctl' in $SDK_ROUTER/rc/$wl_bin" >&2
            exit 1
        }
    done
    DIAG_NM=$("$NM" "$SDK_ROUTER/rc/bt10-diag" 2>/dev/null)
    grep -Fq "bt10_wl_drvinfo_ok" <<<"$DIAG_NM" || {
        echo "ERROR: Missing local drvinfo helper 'bt10_wl_drvinfo_ok' in $SDK_ROUTER/rc/bt10-diag" >&2
        exit 1
    }

    # Automated ARMv7 stack-frame hard gate (< 4096 bytes per function) on
    # bt10-diag, bt10-bhd, bt10-probe, and /sbin/rc's smarthaul.o.
    # Pure Fail-Closed Abstract-Interpretation Lattice analyzer (R9-BE):
    # - Item 1: Deleted Case B unguarded RO-table exemption and unbounded
    #   table_bases; replaced with single bounded_table_slices (Case A1/A2).
    # - Item 2: find_cmp_branch_refinement enforces single-entry dominance
    #   windows, strict forward live_aliases, signed nonneg & dual-reg guards.
    # - Item 3: Pure Fail-Closed stack-write interval proof (no unclamped-param
    #   exemptions or blind return True), zero-ext/interval arithmetic, local
    #   scalar slot_bounds, and dominator-loop induction prover (Modes 1..4).
    # - Item 4: Constant add/sub/orr/bic code-addr validation + Gate D d >= 0
    #   static-constant indirect-jump rejection.
    # - Item 5: Cold-block sweep runs before Gates A-F; full Gates A-F on all
    #   non-data nodes 0..n-1.
    # - Item 6: Pass 0f exact CFG dominators (idx_setup in dom[idx_restore])
    #   for GCC shrink-wrapped d == 0 early-exit prefixes.
    # - Item 7: Expanded NORETURN_SYMS + whole-ELF noreturn/returning callee
    #   fixpoint + GCC (.comment) shrink-wrapped noreturn cold-stub detection.
    python3 - "$OBJDUMP" "$READELF" \
        "$SDK_ROUTER/rc/bt10-diag:$R/usr/sbin/bt10-diag" \
        "$SDK_ROUTER/rc/bt10-bhd:$R/usr/sbin/bt10-bhd" \
        "$SDK_ROUTER/rc/bt10-probe:$R/usr/sbin/bt10-probe" \
        "$SDK_ROUTER/rc/smarthaul.o:OBJECT:$SDK_ROUTER/rc/rc:$R/sbin/rc" <<'PYEOF'
from collections import deque
import os
import re
import subprocess
import sys
import tempfile
import traceback

objdump, readelf = sys.argv[1], sys.argv[2]
MAX_STACK_BYTES = 4096
MAX_LATTICE_SET = 4
MAX_STACK_PTR_SET = 4
MAX_INT_BOUND = 65536
INF_BOUND = 0x7FFFFFFF
MAX_SLOT_BOUNDS = 24
MAX_OUTER_RESTARTS = 32
AMBIGUOUS_DEPTH = -2

NORETURN_SYMS = frozenset({
    "abort", "exit", "_exit", "_Exit", "quick_exit",
    "__stack_chk_fail", "__stack_chk_fail_local",
    "__assert_fail", "__assert_perror_fail", "__assert", "__assert2",
    "err", "errx", "verr", "verrx",
    "longjmp", "_longjmp", "siglongjmp", "__longjmp_chk",
    "pthread_exit", "thrd_exit",
    "__cxa_throw", "__cxa_rethrow", "__cxa_bad_cast", "__cxa_bad_typeid",
    "_Unwind_Resume",
    "panic", "die", "fatal", "fatal_error", "bug", "unreachable",
})
ELF_META_SECS = frozenset({
    ".interp", ".hash", ".gnu.hash", ".dynsym", ".dynstr",
    ".gnu.version", ".gnu.version_d", ".gnu.version_r",
    ".rel.dyn", ".rel.plt", ".rela.dyn", ".rela.plt",
    ".dynamic", ".got", ".got.plt", ".eh_frame", ".eh_frame_hdr",
    ".ARM.exidx", ".ARM.extab",
})

REG_ALIAS = {
    "sl": "r10", "fp": "r11", "ip": "r12", "sp": "r13", "lr": "r14", "pc": "r15",
}
TRACKED_REGS = (
    "r0", "r1", "r2", "r3", "r4", "r5", "r6", "r7",
    "r8", "r9", "r10", "r11", "r12", "r14",
)
REG_IDX = {r: idx for idx, r in enumerate(TRACKED_REGS)}
CALL_CLOBBER = ("r0", "r1", "r2", "r3", "r12", "r14")
CALL_CLOBBER_NO_LR = ("r0", "r1", "r2", "r3", "r12")
CALLEE_SAVED_REGS = frozenset({"r4", "r5", "r6", "r7", "r8", "r9", "r10", "r11"})
COND_PAT = r"(?:eq|ne|cs|hs|cc|lo|mi|pl|vs|vc|hi|ls|ge|lt|gt|le|al)"
NON_AL_COND_PAT = r"(?:eq|ne|cs|hs|cc|lo|mi|pl|vs|vc|hi|ls|ge|lt|gt|le)"
REG_PAT = r"(?:r1[0-5]|r[0-9]|sl|fp|ip|sp|lr|pc)"
NON_SP_REG_PAT = r"(?:r1[0-2]|r14|r[0-9]|sl|fp|ip|lr)"
POS_IMM_PAT = r"#\+?(0x[0-9a-fA-F]+|\d+)"
NEG_IMM_PAT = r"#-(0x[0-9a-fA-F]+|\d+)"
ANY_IMM_PAT = r"#([+-]?(?:0x[0-9a-fA-F]+|\d+))"

UNCOND_MEM_WHITELIST = frozenset({
    "ldr", "ldral", "ldrb", "ldrbal", "ldrh", "ldrhal",
    "ldrsb", "ldrsbal", "ldrsh", "ldrshal", "ldrd", "ldrdal",
    "str", "stral", "strb", "strbal", "strh", "strhal",
    "strd", "strdal", "vldr", "vldral", "vstr", "vstral",
})

RE_RELOC = re.compile(r"^\s*([0-9a-fA-F]+):\s*(R_ARM_\S+)(?:\s+(\S+))?")
RE_RELOC_TBL_HDR = re.compile(r"^RELOCATION RECORDS FOR \[([^\]]+)\]:$")
RE_RELOC_TBL_ROW = re.compile(r"^([0-9a-fA-F]+)\s+(R_ARM_\S+)(?:\s+(\S+))?")
RE_SYM_EXPR = re.compile(r"^(.+?)(?:([+-])(0x[0-9a-fA-F]+|\d+))?$")
RE_GP_REG = re.compile(rf"\b({REG_PAT})\b")
RE_BRANCH = re.compile(rf"^b({COND_PAT})?$")
RE_BL = re.compile(rf"^bl({COND_PAT})?$")
RE_BLX = re.compile(rf"^blx({COND_PAT})?$")
RE_BX = re.compile(rf"^(bxj?)({COND_PAT})?$")
RE_CBZ = re.compile(r"^cbn?z$")
RE_TB = re.compile(rf"^tb([bh])({COND_PAT})?$")
RE_RFE = re.compile(rf"^rfe(?:ia|fd|db|ea|ib|fa|da|ed)?({COND_PAT})?$")
RE_PUSH = re.compile(rf"^push({COND_PAT})?$")
RE_VPUSH = re.compile(rf"^vpush({COND_PAT})?(?:\.(?:32|64))?$")
RE_POP = re.compile(rf"^pop({COND_PAT})?$")
RE_VPOP = re.compile(rf"^vpop({COND_PAT})?(?:\.(?:32|64))?$")
RE_STM_DEC = re.compile(rf"^(?:stmdb|stmfd|stmda|stmed)({COND_PAT})?$")
RE_STM_DA = re.compile(rf"^(?:stmda|stmed)({COND_PAT})?$")
RE_STM_INC = re.compile(rf"^(?:stm|stmia|stmea|stmib|stmfa)({COND_PAT})?$")
RE_STM_IB = re.compile(rf"^(?:stmib|stmfa)({COND_PAT})?$")
RE_VSTM_DEC = re.compile(rf"^(?:vstmdb|vstmfd|vstmda|vstmed)({COND_PAT})?(?:\.(?:32|64))?$")
RE_VSTM_INC = re.compile(rf"^(?:vstm|vstmia|vstmea|vstmib|vstmfa)({COND_PAT})?(?:\.(?:32|64))?$")
RE_SRS_DEC = re.compile(rf"^(?:srsdb|srsfd|srsda|srsed)({COND_PAT})?$")
RE_SRS_INC = re.compile(rf"^(?:srs|srsia|srsea|srsib|srsfa)({COND_PAT})?$")
RE_LDM = re.compile(rf"^ldm(?:ia|fd|db|ea|ib|fa|da|ed)?({COND_PAT})?$")
RE_LDM_DEC = re.compile(rf"^ldm(?:db|ea|da|fa)({COND_PAT})?$")
RE_LDM_IB = re.compile(rf"^ldm(?:ib|fa)({COND_PAT})?$")
RE_VLDM = re.compile(rf"^vldm(?:ia|fd|db|ea|ib|fa|da|ed)?({COND_PAT})?(?:\.(?:32|64))?$")
RE_VLDM_DEC = re.compile(rf"^vldm(?:db|ea|da|fa)({COND_PAT})?(?:\.(?:32|64))?$")
RE_SUB = re.compile(rf"^(subw|sub)(?:(s)({COND_PAT})?|({COND_PAT})(s)?)?$")
RE_ADD = re.compile(rf"^(addw|add)(?:(s)({COND_PAT})?|({COND_PAT})(s)?)?$")
RE_ADR = re.compile(rf"^adr({COND_PAT})?$")
RE_CMP = re.compile(rf"^cmp({COND_PAT})?$")
RE_CMN = re.compile(rf"^cmn({COND_PAT})?$")
RE_TST = re.compile(rf"^tst({COND_PAT})?$")
RE_IT = re.compile(r"^it[te]{0,3}$")
RE_MOV = re.compile(rf"^(movw|movt|mov)(?:(s)({COND_PAT})?|({COND_PAT})(s)?)?$")
RE_MVN = re.compile(rf"^(mvn)(?:(s)({COND_PAT})?|({COND_PAT})(s)?)?$")
RE_ORR = re.compile(rf"^(orr)(?:(s)({COND_PAT})?|({COND_PAT})(s)?)?$")
RE_BIC = re.compile(rf"^(bic)(?:(s)({COND_PAT})?|({COND_PAT})(s)?)?$")
RE_AND = re.compile(rf"^(and)(?:(s)({COND_PAT})?|({COND_PAT})(s)?)?$")
RE_LSL = re.compile(rf"^(lsl)(?:(s)({COND_PAT})?|({COND_PAT})(s)?)?$")
RE_LSR = re.compile(rf"^(lsr)(?:(s)({COND_PAT})?|({COND_PAT})(s)?)?$")
RE_ASR = re.compile(rf"^(asr)(?:(s)({COND_PAT})?|({COND_PAT})(s)?)?$")
RE_RSB = re.compile(rf"^(rsb)(?:(s)({COND_PAT})?|({COND_PAT})(s)?)?$")
RE_UXTB = re.compile(rf"^uxtb({COND_PAT})?$")
RE_UXTH = re.compile(rf"^uxth({COND_PAT})?$")
RE_UBFX = re.compile(rf"^ubfx({COND_PAT})?$")
RE_LDR32 = re.compile(rf"^ldr({COND_PAT})?$")
RE_LDRB = re.compile(rf"^(?:ldrb|ldrbt|ldrexb|ldaexb|ldab)({COND_PAT})?$")
RE_LDRH = re.compile(rf"^(?:ldrh|ldrht|ldrexh|ldaexh|ldah)({COND_PAT})?$")
RE_STR32 = re.compile(rf"^str({COND_PAT})?$")
RE_STREX = re.compile(rf"^(?:strex|stlex)[bdh]?({COND_PAT})?$")
RE_CALL_SYM = re.compile(r"<([^>@+\s]+)")
RE_LDRD_EXD = re.compile(rf"^(?:ldrd|ldrexd|ldaexd)(?:{COND_PAT})?(?:\.[wn])?$")
RE_TWO_DST = re.compile(
    rf"^(smull|umull|smlaldx|smlald|smlsldx|smlsld|smlalbb|smlalbt|smlaltb|smlaltt|smlal|umlal|umaal)(?:(s)({COND_PAT})?|({COND_PAT})(s)?)?$"
)
RE_MRRC = re.compile(rf"^mrrc2?({COND_PAT})?$")
RE_CLZ = re.compile(rf"^clz({COND_PAT})?$")
RE_MRC = re.compile(rf"^mrc2?({COND_PAT})?$")
RE_MCR = re.compile(rf"^mcr2?({COND_PAT})?$")
RE_MCRR = re.compile(rf"^mcrr2?({COND_PAT})?$")
RE_MSR = re.compile(rf"^v?msr({COND_PAT})?$")
RE_VMRS = re.compile(rf"^vmrs({COND_PAT})?$")
RE_LDC_STC = re.compile(rf"^(?:ldc|stc)(?:2l?|({COND_PAT})?l?)$")
RE_VLD_VST_N = re.compile(rf"^v(?:ld|st)[1-4](?:{COND_PAT})?(?:\.[a-z0-9]+)*$")
RE_VST_N = re.compile(rf"^vst[1-4](?:{COND_PAT})?(?:\.[a-z0-9]+)*$")
RE_VMOV = re.compile(rf"^vmov(?:{COND_PAT})?(?:\.[a-z0-9]+)*$")
RE_NO_WRITE = re.compile(
    rf"^(?:cmp|cmn|tst|teq|nop|dmb|dsb|isb|pld|pldw|pli|bkpt|udf|yield|wfe|wfi|sev|it[te]{{0,3}})({COND_PAT})?$"
)
RE_SVC = re.compile(rf"^(?:svc|swi)({COND_PAT})?$")
RE_STORE = re.compile(
    rf"^(?:str(?:d|b|h|t|bt|ht)?|stl[bh]?|stm(?:ia|ib|da|db|fd|fa|ed|ea)?)(?:{COND_PAT})?$"
    rf"|^(?:vstr|vstm(?:ia|ib|da|db|fd|fa|ed|ea)?)(?:{COND_PAT})?(?:\.(?:32|64))?$"
)
RE_SHIFT_IMM = re.compile(rf"^(lsl|lsr|asr|ror)\s*{POS_IMM_PAT}$")
RE_PC_WRITE_COND = re.compile(
    rf"^(?:ldr(?:s?[bh])?t?|mov|mvn|addw?|subw?|adc|sbc|rsb|rsc|and|orr|orn|eor|bic|lsl|lsr|asr|ror|rrx)"
    rf"(?:s?{NON_AL_COND_PAT}|{NON_AL_COND_PAT}s?)$"
)
RE_LDR_SP_POST_POS = re.compile(
    rf"^({REG_PAT}),\s*\[\s*(?:sp|r13)\s*\]\s*,\s*{POS_IMM_PAT}$"
)
RE_LDR_PC_SP_POST_IMM = re.compile(
    rf"^(?:pc|r15),\s*\[\s*(?:sp|r13)\s*\]\s*,\s*{ANY_IMM_PAT}$"
)
RE_LDR_PC_INDEXED = re.compile(rf"^(?:pc|r15),\s*\[\s*(?:pc|r15)\s*,\s*[+-]?{REG_PAT}\b")
RE_LDR_PC_IDX_LSL2 = re.compile(
    rf"^(?:pc|r15),\s*\[\s*(?:pc|r15)\s*,\s*({NON_SP_REG_PAT})\s*,\s*lsl\s*#2\s*\]$"
)
RE_LDR_PC_MEM_BASE = re.compile(rf"^(?:pc|r15),\s*\[\s*({REG_PAT})\b")
RE_LDR_PC_REG_LSL2 = re.compile(
    rf"^(?:pc|r15),\s*\[\s*({NON_SP_REG_PAT})\s*,\s*({NON_SP_REG_PAT})\s*,\s*lsl\s*#2\s*\]$"
)
RE_ADD_PC_PC = re.compile(
    rf"^(?:pc|r15),\s*(?:pc|r15),\s*({NON_SP_REG_PAT})(?:,\s*lsl\s*#(0x[0-9a-fA-F]+|\d+))?$"
)
RE_CMP_IMM = re.compile(rf"^({NON_SP_REG_PAT}),\s*{POS_IMM_PAT}$")
RE_CMP_REG = re.compile(rf"^({NON_SP_REG_PAT}),\s*({NON_SP_REG_PAT})$")
RE_AND_IMM_3 = re.compile(rf"^({NON_SP_REG_PAT}),\s*{NON_SP_REG_PAT},\s*{POS_IMM_PAT}$")
RE_AND_IMM_2 = re.compile(rf"^({NON_SP_REG_PAT}),\s*{POS_IMM_PAT}$")
RE_UBFX_OPS = re.compile(rf"^({NON_SP_REG_PAT}),\s*{NON_SP_REG_PAT},\s*{POS_IMM_PAT},\s*{POS_IMM_PAT}$")
RE_TB_PC = re.compile(r"^\[\s*(?:pc|r15)\s*,")
RE_TB_PC_TBB = re.compile(rf"^\[\s*(?:pc|r15)\s*,\s*({NON_SP_REG_PAT})\s*\]$")
RE_TB_PC_TBH = re.compile(rf"^\[\s*(?:pc|r15)\s*,\s*({NON_SP_REG_PAT})\s*,\s*lsl\s*#1\s*\]$")

RE_SP_BANG = re.compile(r"^(?:sp|r13)!(?:\s*,|$)")
RE_SP_PRE_WB = re.compile(r"\[\s*(?:sp|r13)(?:\s*[:@]\s*\d+)?(?:\s*,\s*([^\]]+))?\s*\]!")
RE_SP_POST_WB = re.compile(r"\[\s*(?:sp|r13)(?:\s*[:@]\s*\d+)?\s*\]\s*,\s*(.+)$")
RE_PURE_IMM = re.compile(r"^#([+-]?(?:0x[0-9a-fA-F]+|\d+))$")

RE_SUB_SP_IMM = re.compile(rf"^(?:sp|r13),\s*(?:(?:sp|r13),\s*)?{POS_IMM_PAT}$")
RE_SUB_SP_NEG_IMM = re.compile(rf"^(?:sp|r13),\s*(?:(?:sp|r13),\s*)?{NEG_IMM_PAT}$")
RE_SUB_SP_REG = re.compile(rf"^(?:sp|r13),\s*(?:(?:sp|r13),\s*)?({NON_SP_REG_PAT})$")
RE_ADD_SP_IMM = re.compile(rf"^(?:sp|r13),\s*(?:(?:sp|r13),\s*)?{POS_IMM_PAT}$")
RE_ADD_SP_NEG_IMM = re.compile(rf"^(?:sp|r13),\s*(?:(?:sp|r13),\s*)?{NEG_IMM_PAT}$")
RE_ADD_SP_REG = re.compile(rf"^(?:sp|r13),\s*(?:(?:sp|r13),\s*)?({NON_SP_REG_PAT})$")
RE_MOV_SP_FP_OR_R7 = re.compile(r"^(?:sp|r13),\s*(?:fp|r11|r7)$")
RE_MOV_PC_LR = re.compile(r"^(?:pc|r15),\s*(?:lr|r14)$")
RE_MOV_PC_REG = re.compile(rf"^(?:pc|r15),\s*({REG_PAT})$")

FP_PAT_BY_REG = {"r11": r"(?:fp|r11)", "r7": r"r7"}
RE_FP_SP_IMM_BY_REG = {
    r: re.compile(rf"^{p},\s*(?:sp|r13),\s*{POS_IMM_PAT}$")
    for r, p in FP_PAT_BY_REG.items()
}
RE_FP_SP_ZERO_BY_REG = {
    r: re.compile(rf"^{p},\s*(?:sp|r13),\s*#\+?0$")
    for r, p in FP_PAT_BY_REG.items()
}
RE_MOV_FP_SP_BY_REG = {
    r: re.compile(rf"^{p},\s*(?:sp|r13)$")
    for r, p in FP_PAT_BY_REG.items()
}
RE_SP_FP_IMM_BY_REG = {
    r: re.compile(rf"^(?:sp|r13),\s*{p},\s*{POS_IMM_PAT}$")
    for r, p in FP_PAT_BY_REG.items()
}
RE_MOV_SP_FP_BY_REG = {
    r: re.compile(rf"^(?:sp|r13),\s*{p}$")
    for r, p in FP_PAT_BY_REG.items()
}
RE_FP_ADJ_IMM_BY_REG = {
    r: re.compile(rf"^{p},\s*(?:{p},\s*)?{ANY_IMM_PAT}$")
    for r, p in FP_PAT_BY_REG.items()
}

RE_MOV_IMM = re.compile(rf"^({REG_PAT}),\s*{ANY_IMM_PAT}$")
RE_MOV_REG = re.compile(rf"^({REG_PAT}),\s*({REG_PAT})$")
RE_MOV_REG_SHIFT = re.compile(rf"^({REG_PAT}),\s*({NON_SP_REG_PAT}),\s*(lsl|lsr|asr)\s*{POS_IMM_PAT}$")
RE_CMP_ANY_IMM = re.compile(rf"^({NON_SP_REG_PAT}),\s*{ANY_IMM_PAT}$")
RE_ALU_IMM = re.compile(rf"^({REG_PAT}),\s*({REG_PAT}),\s*{ANY_IMM_PAT}$")
RE_ALU_PC_IMM = re.compile(rf"^({REG_PAT}),\s*(?:pc|r15),\s*{ANY_IMM_PAT}$")
RE_ADD_PC_REG_3 = re.compile(rf"^({REG_PAT}),\s*(?:pc|r15),\s*({NON_SP_REG_PAT})$")
RE_ADD_REG_PC_3 = re.compile(rf"^({REG_PAT}),\s*({NON_SP_REG_PAT}),\s*(?:pc|r15)$")
RE_ADD_REG_PC_2 = re.compile(rf"^({NON_SP_REG_PAT}),\s*(?:pc|r15)$")
RE_ADD_REG_3 = re.compile(rf"^({REG_PAT}),\s*({NON_SP_REG_PAT}),\s*({NON_SP_REG_PAT})(?:,\s*(.+))?$")
RE_ADD_REG_2 = re.compile(rf"^({NON_SP_REG_PAT}),\s*({NON_SP_REG_PAT})$")
RE_LDR_PC = re.compile(rf"^({REG_PAT}),\s*\[pc(?:,\s*{ANY_IMM_PAT})?\]$")
RE_FIRST_REG = re.compile(rf"^({REG_PAT})(?:!)?(?:\s*,|$)")
RE_REG_ONLY = re.compile(rf"^({REG_PAT})$")
RE_WB_PRE = re.compile(rf"\[\s*({REG_PAT})(?:\s*[:@]\s*\d+)?(?:\s*,[^\]]*)?\s*\]!")
RE_WB_POST = re.compile(rf"\[\s*({REG_PAT})(?:\s*[:@]\s*\d+)?\s*\]\s*,")


def norm_reg(tok: str) -> str:
    t = tok.strip().rstrip("!")
    return REG_ALIAS.get(t, t)


def to_u32(v: int) -> int:
    return v & 0xFFFFFFFF


def to_s32(v: int) -> int:
    v &= 0xFFFFFFFF
    return v - 0x100000000 if v >= 0x80000000 else v


def strip_width(ins: str) -> str:
    ins = ins.lower()
    if ins.endswith((".w", ".n")):
        return ins[:-2]
    return ins


def is_uncond(cond: str) -> bool:
    return not cond or cond == "al"


def alu_cond(m) -> str:
    return (m.group(3) or m.group(4) or "") if m else ""


def alu_sets_flags(m) -> bool:
    return bool(m.group(2) or m.group(5)) if m else False


def is_mem_unconditional(ins: str) -> bool:
    base = strip_width(ins)
    base = re.sub(r"\.(?:16|32|64)$", "", base)
    return base in UNCOND_MEM_WHITELIST


def is_pc_write_conditional(ins: str) -> bool:
    return bool(RE_PC_WRITE_COND.match(ins))


def is_ldr_pc_sp_post_ret(ins: str, ops: str) -> bool:
    if not RE_LDR32.match(ins):
        return False
    m = RE_LDR_PC_SP_POST_IMM.match(ops)
    if not m:
        return False
    return int(m.group(1), 0) > 0


def is_ldr_pc_sp_post_nonpos(ins: str, ops: str) -> bool:
    if not RE_LDR32.match(ins):
        return False
    m = RE_LDR_PC_SP_POST_IMM.match(ops)
    if not m:
        return False
    return int(m.group(1), 0) <= 0


def parse_sym_expr(expr: str) -> tuple[str, int]:
    if not expr:
        return ("", 0)
    m = RE_SYM_EXPR.match(expr)
    if not m:
        return (expr, 0)
    base = m.group(1)
    if m.group(2) is None:
        return (base, 0)
    val = int(m.group(3), 0)
    return (base, val if m.group(2) == "+" else -val)


def find_reloc(sec_reloc_map: dict, addr: int, size: int):
    if not sec_reloc_map:
        return None
    for off in range(max(1, size)):
        hit = sec_reloc_map.get(addr + off)
        if hit is not None:
            return hit
    return None


def has_reloc(sec_relocs: set, addr: int, size: int) -> bool:
    if not sec_relocs:
        return False
    return any((addr + off) in sec_relocs for off in range(max(1, size)))


def parse_mem_op(ops: str):
    lbr = ops.find("[")
    rbr = ops.rfind("]")
    if lbr < 0 or rbr < lbr:
        return None
    pre = ops[:lbr].strip().rstrip(",").strip()
    inside = ops[lbr + 1:rbr].strip()
    after = ops[rbr + 1:].strip()
    pre_bang = after.startswith("!")
    post_str = None
    if after.startswith(","):
        post_str = after[1:].strip()
    parts = [p.strip() for p in inside.split(",")]
    if not parts or not parts[0]:
        return None
    base_tok = re.split(r"[:@]", parts[0], 1)[0].strip()
    if not re.fullmatch(REG_PAT, base_tok):
        return None
    base = norm_reg(base_tok)
    off_kind = "imm"
    disp = 0
    idx_reg = None
    neg_idx = False
    shifted = False
    shift_kind = None
    shift_imm = 0
    if len(parts) == 2:
        p1 = parts[1]
        m_im = RE_PURE_IMM.match(p1)
        if m_im:
            disp = int(m_im.group(1), 0)
        else:
            off_kind = "reg"
            if p1.startswith("-"):
                neg_idx = True
                p1 = p1[1:].strip()
            elif p1.startswith("+"):
                p1 = p1[1:].strip()
            if re.fullmatch(REG_PAT, p1):
                idx_reg = norm_reg(p1)
            else:
                shifted = True
    elif len(parts) >= 3:
        off_kind = "reg"
        shifted = True
        p1 = parts[1]
        if p1.startswith("-"):
            neg_idx = True
            p1 = p1[1:].strip()
        elif p1.startswith("+"):
            p1 = p1[1:].strip()
        if re.fullmatch(REG_PAT, p1):
            idx_reg = norm_reg(p1)
        m_sh = RE_SHIFT_IMM.match(parts[2].lower())
        if m_sh:
            shift_kind = m_sh.group(1)
            shift_imm = int(m_sh.group(2), 0)
        else:
            shift_kind = parts[2].lower()
    wb_kind = None
    wb_imm = 0
    if pre_bang:
        if off_kind == "imm":
            wb_kind = "pre_imm"
            wb_imm = disp
        else:
            wb_kind = "pre_reg"
    elif post_str is not None:
        m_pi = RE_PURE_IMM.match(post_str)
        if m_pi:
            wb_kind = "post_imm"
            wb_imm = int(m_pi.group(1), 0)
        else:
            wb_kind = "post_reg"
    pre_regs = [norm_reg(r) for r in RE_GP_REG.findall(pre)]
    return {
        "pre_regs": pre_regs,
        "base": base,
        "off_kind": off_kind,
        "disp": disp,
        "idx_reg": idx_reg,
        "neg_idx": neg_idx,
        "shifted": shifted,
        "shift_kind": shift_kind,
        "shift_imm": shift_imm,
        "wb_kind": wb_kind,
        "wb_imm": wb_imm,
    }


def ldrd_dst_regs(pre_regs: list[str]) -> list[str]:
    # Thumb-2 ldrd/ldrexd/ldaexd explicitly list 2 arbitrary registers (e.g., ldrd ip, r7);
    # ONLY pre-UAL single-register shorthand (len == 1) implies an even/odd pair (rN, rN+1).
    if len(pre_regs) >= 2:
        return list(pre_regs[:2])
    if len(pre_regs) == 1:
        r0 = pre_regs[0]
        if r0.startswith("r") and r0[1:].isdigit():
            rnum = int(r0[1:])
            if rnum % 2 == 0 and rnum + 1 <= 15:
                return [r0, f"r{rnum + 1}"]
    return list(pre_regs)


def load_elf_sections(elf_path: str) -> tuple[int, dict]:
    with open(elf_path, "rb") as f:
        raw = f.read()
    e_type = int.from_bytes(raw[16:18], "little") if len(raw) >= 20 else 0
    out = subprocess.check_output([readelf, "-S", "-W", elf_path], text=True)
    sections = {}
    for line in out.splitlines():
        if "]" not in line:
            continue
        cols = line.split("]", 1)[1].split()
        if len(cols) < 9 or cols[0] == "Name" or cols[1] == "NULL":
            continue
        if not re.fullmatch(r"[0-9a-fA-F]+", cols[2]):
            continue
        sec_name = cols[0]
        sec_type = cols[1]
        vma = int(cols[2], 16)
        off = int(cols[3], 16)
        size = int(cols[4], 16)
        sec_flags = cols[6] if len(cols) >= 10 else ""
        data = b"" if sec_type == "NOBITS" or size == 0 else raw[off:off + size]
        sections[sec_name] = (vma, size, sec_type, sec_flags, data)
    return e_type, sections


def section_bytes(elf_path: str, sec_name: str) -> bytes:
    _, sections = load_elf_sections(elf_path)
    if sec_name not in sections:
        raise RuntimeError(f"Section {sec_name} not found in {elf_path}")
    return sections[sec_name][4]


def is_arm_mapping_symbol(name: str) -> bool:
    return name in ("$a", "$t", "$d") or name.startswith(("$a.", "$t.", "$d."))


def load_symbols(elf_path: str) -> tuple[dict, dict]:
    out = subprocess.check_output([objdump, "-t", elf_path], text=True)
    syms = {}
    sec_sym_ranges = {}
    for line in out.splitlines():
        if "\t" not in line:
            continue
        left, right = line.split("\t", 1)
        ltoks = left.split()
        rtoks = right.strip().split()
        if len(ltoks) < 2 or len(rtoks) < 2:
            continue
        if not re.fullmatch(r"[0-9a-fA-F]{8,16}", ltoks[0]):
            continue
        val = int(ltoks[0], 16)
        sec = ltoks[-1]
        if sec in ("*UND*", "*ABS*", "*COM*"):
            continue
        sym_size = int(rtoks[0], 16) if re.fullmatch(r"[0-9a-fA-F]+", rtoks[0]) else 0
        name = rtoks[-1]
        if is_arm_mapping_symbol(name):
            continue
        syms.setdefault(name, []).append((sec, val))
        if name != sec:
            sec_sym_ranges.setdefault(sec, []).append((val, sym_size, name))
    for s_list in sec_sym_ranges.values():
        s_list.sort(key=lambda item: (item[0], -item[1]))
    return syms, sec_sym_ranges


def load_all_relocs(elf_path: str) -> dict:
    out = subprocess.check_output([objdump, "-r", elf_path], text=True)
    relocs = {}
    cur_sec = None
    for line in out.splitlines():
        mh = RE_RELOC_TBL_HDR.match(line.strip())
        if mh:
            cur_sec = mh.group(1)
            continue
        if cur_sec is None:
            continue
        mr = RE_RELOC_TBL_ROW.match(line.strip())
        if mr:
            off = int(mr.group(1), 16)
            rtype = mr.group(2)
            sym_expr = mr.group(3) or ""
            relocs.setdefault(cur_sec, {})[off] = (rtype, sym_expr)
    return relocs


def load_dyn_relocs(elf_path: str) -> dict:
    try:
        out = subprocess.check_output([objdump, "-R", elf_path], text=True, stderr=subprocess.DEVNULL)
    except Exception:
        return {}
    dyn = {}
    for line in out.splitlines():
        mr = RE_RELOC_TBL_ROW.match(line.strip())
        if mr:
            vma = int(mr.group(1), 16)
            rtype = mr.group(2)
            sym_expr = mr.group(3) or ""
            dyn[vma] = (rtype, sym_expr.split("@", 1)[0])
    return dyn


def expand_reg_list(ops: str) -> list[str]:
    m = re.search(r"\{([^}]+)\}", ops)
    if not m:
        return []
    regs = []
    for tok in m.group(1).split(","):
        tok = tok.strip()
        if not tok:
            continue
        if "-" in tok:
            a, b = [norm_reg(x) for x in tok.split("-", 1)]
            if a.startswith("r") and b.startswith("r"):
                for n_r in range(int(a[1:]), int(b[1:]) + 1):
                    regs.append(f"r{n_r}")
            else:
                regs.append(a)
                regs.append(b)
        else:
            regs.append(norm_reg(tok))
    return regs


def sorted_gp_reg_list(ops: str) -> list[str]:
    regs = [r for r in set(expand_reg_list(ops)) if r.startswith("r") and r[1:].isdigit()]
    regs.sort(key=lambda r: int(r[1:]))
    return regs


def count_reg_bytes(ins: str, ops: str) -> int:
    m = re.search(r"\{([^}]+)\}", ops)
    if not m:
        return 0
    total = 0
    is_vfp = ins.startswith("v")
    for tok in m.group(1).split(","):
        tok = tok.strip()
        if not tok:
            continue
        if "-" in tok:
            a, b = [x.strip() for x in tok.split("-", 1)]
            if is_vfp:
                sz = 16 if a.startswith("q") else (8 if a.startswith("d") else 4)
                total += (int(b[1:]) - int(a[1:]) + 1) * sz
            else:
                an, bn = norm_reg(a), norm_reg(b)
                total += (int(bn[1:]) - int(an[1:]) + 1) * 4
        else:
            if is_vfp:
                total += 16 if tok.startswith("q") else (8 if tok.startswith("d") else 4)
            else:
                total += 4
    return total


def is_canonical_plt0(sec: str, fn: str, instrs: list) -> bool:
    if sec != ".plt" or fn != ".plt" or len(instrs) < 4 or len(instrs) > 6:
        return False
    seq = [(strip_width(ins_raw), ops) for _, ins_raw, ops, _, _, _ in instrs[:4]]
    return (
        seq[0][0] == "push" and seq[0][1] == "{lr}"
        and seq[1][0] == "ldr" and re.match(r"^lr,\s*\[pc,\s*#4\]$", seq[1][1]) is not None
        and seq[2][0] == "add" and re.match(r"^lr,\s*pc,\s*lr$", seq[2][1]) is not None
        and seq[3][0] == "ldr" and re.match(r"^pc,\s*\[lr,\s*#8\]!$", seq[3][1]) is not None
    )


def is_canonical_plt_stub(sec: str, fn: str, instrs: list) -> bool:
    if sec != ".plt":
        return False
    if is_canonical_plt0(sec, fn, instrs):
        return True
    seq = [(strip_width(ins_raw), ops) for _, ins_raw, ops, _, _, _ in instrs]
    # Optional Thumb-to-ARM PLT veneer prefix: `bx pc; nop` or `bx pc; b.n <self>`
    if len(seq) in (5, 6) and seq[0][0] == "bx" and seq[0][1].strip().lower() in ("pc", "r15") and seq[1][0] in ("nop", "b"):
        seq = seq[2:]
    if len(seq) in (3, 4):
        if (
            seq[0][0] == "add" and re.match(r"^(?:ip|r12),\s*(?:pc|r15),", seq[0][1]) is not None
            and seq[1][0] == "add" and re.match(r"^(?:ip|r12),\s*(?:ip|r12),", seq[1][1]) is not None
            and seq[2][0] == "ldr" and re.match(r"^(?:pc|r15),\s*\[\s*(?:ip|r12),\s*#[^]]+\]!$", seq[2][1]) is not None
            and (len(seq) == 3 or seq[3][0] == ".word")
        ):
            return True
    return False


def insn_written_regs(ins: str, ins_raw: str, ops: str, include_calls: bool = False) -> set[str]:
    if ins_raw.startswith("."):
        return set()
    written = set()
    first_part = ops.split(",", 1)[0]
    if "!" in first_part:
        m_fr = RE_FIRST_REG.match(ops)
        if m_fr:
            written.add(norm_reg(m_fr.group(1)))
    for r in RE_WB_PRE.findall(ops):
        written.add(norm_reg(r))
    for r in RE_WB_POST.findall(ops):
        written.add(norm_reg(r))
    if RE_PUSH.match(ins) or RE_VPUSH.match(ins) or RE_VPOP.match(ins):
        written.add("r13")
        return written
    if RE_POP.match(ins):
        written.add("r13")
        written.update(expand_reg_list(ops))
        return written
    if RE_LDM.match(ins):
        written.update(expand_reg_list(ops))
        return written
    if RE_BL.match(ins) or RE_BLX.match(ins):
        if include_calls:
            written.add("r14")
        return written
    if (
        RE_NO_WRITE.match(ins)
        or RE_BRANCH.match(ins) or RE_BX.match(ins) or RE_CBZ.match(ins)
        or RE_TB.match(ins) or RE_RFE.match(ins) or RE_SVC.match(ins)
        or RE_VLDM.match(ins) or RE_STORE.match(ins)
        or RE_MCR.match(ins) or RE_MCRR.match(ins) or RE_MSR.match(ins)
        or RE_LDC_STC.match(ins) or RE_VLD_VST_N.match(ins)
    ):
        return written
    if RE_STREX.match(ins):
        m_dst = RE_FIRST_REG.match(ops)
        if m_dst:
            written.add(norm_reg(m_dst.group(1)))
        return written
    pre_mem = ops.split("[", 1)[0]
    pre_regs = [norm_reg(r) for r in RE_GP_REG.findall(pre_mem)]
    if RE_MRC.match(ins) or RE_MRRC.match(ins) or RE_VMRS.match(ins):
        written.update(pre_regs)
        return written
    if RE_LDRD_EXD.match(ins_raw.lower()):
        written.update(ldrd_dst_regs(pre_regs))
        return written
    if RE_TWO_DST.match(ins):
        written.update(pre_regs[:2])
        return written
    if RE_VMOV.match(ins):
        if RE_FIRST_REG.match(ops):
            written.update(pre_regs)
        return written
    m_dst = RE_FIRST_REG.match(ops)
    if m_dst:
        written.add(norm_reg(m_dst.group(1)))
    return written


def insn_writes_reg(ins: str, ins_raw: str, ops: str, target_reg: str) -> bool:
    return target_reg in insn_written_regs(ins, ins_raw, ops, include_calls=False)


def insn_modifies_flags(ins: str, ins_raw: str, ops: str) -> bool:
    if ins_raw.startswith("."):
        return True
    if RE_IT.match(ins):
        return False
    if (
        RE_CMP.match(ins) or RE_CMN.match(ins) or RE_TST.match(ins) or RE_MSR.match(ins)
        or RE_BL.match(ins) or RE_BLX.match(ins) or RE_SVC.match(ins)
        or re.match(rf"^teq({COND_PAT})?$", ins)
    ):
        return True
    if RE_VMRS.match(ins) and ("apsr" in ops.lower() or "cpsr" in ops.lower()):
        return True
    for rx in (RE_SUB, RE_ADD, RE_MOV, RE_MVN, RE_ORR, RE_BIC, RE_AND, RE_LSL, RE_LSR, RE_ASR, RE_RSB, RE_TWO_DST):
        m = rx.match(ins)
        if m:
            return alu_sets_flags(m)
    base = re.sub(rf"{COND_PAT}$", "", ins)
    if base.endswith("s") and base not in ("mrs", "cps", "srs"):
        return True
    if re.match(rf"^(?:adc|sbc|rsb|rsc|orn|eor|mul|mla|lsl|lsr|asr|ror|rrx)(?:{COND_PAT})s$", ins):
        return True
    return False


def get_insn_cond(ins: str) -> str:
    for rx in (RE_SUB, RE_ADD, RE_MOV, RE_MVN, RE_ORR, RE_BIC, RE_AND, RE_LSL, RE_LSR, RE_ASR, RE_RSB, RE_TWO_DST):
        m = rx.match(ins)
        if m:
            return alu_cond(m)
    for rx, grp in (
        (RE_BRANCH, 1), (RE_BL, 1), (RE_BLX, 1), (RE_BX, 2), (RE_TB, 2),
        (RE_RFE, 1), (RE_PUSH, 1), (RE_VPUSH, 1), (RE_POP, 1), (RE_VPOP, 1),
        (RE_STM_DEC, 1), (RE_STM_INC, 1), (RE_VSTM_DEC, 1), (RE_VSTM_INC, 1),
        (RE_SRS_DEC, 1), (RE_SRS_INC, 1), (RE_LDM, 1), (RE_VLDM, 1),
        (RE_ADR, 1), (RE_CMP, 1), (RE_CMN, 1), (RE_TST, 1), (RE_UBFX, 1),
        (RE_UXTB, 1), (RE_UXTH, 1),
        (RE_LDR32, 1), (RE_LDRB, 1), (RE_LDRH, 1), (RE_STR32, 1), (RE_STREX, 1),
        (RE_MRRC, 1), (RE_MRC, 1), (RE_MCR, 1), (RE_MCRR, 1), (RE_MSR, 1),
        (RE_VMRS, 1), (RE_SVC, 1),
    ):
        m = rx.match(ins)
        if m:
            return m.group(grp) or ""
    if is_mem_unconditional(ins):
        return ""
    if is_pc_write_conditional(ins):
        return "ne"
    base = re.sub(r"\.(?:16|32|64|f32|f64|i8|i16|i32|u8|u16|u32|s8|s16|s32)$", "", ins)
    mc = re.search(rf"({NON_AL_COND_PAT})s?$", base)
    if mc:
        # Exclude mnemonics naturally ending in condition-like pairs (e.g. sxtb/uxtb/uxth/sbfx/clz/rbit/rev/bics)
        stem = base[:mc.start()]
        if stem in (
            "adc", "sbc", "rsb", "rsc", "orn", "eor", "mul", "mla", "mls",
            "lsl", "lsr", "asr", "ror", "rrx", "sdiv", "udiv", "bfi", "bfc",
            "sbfx", "uxtb", "uxth", "sxtb", "sxth", "uxtah", "uxtab", "sxtah",
            "sxtab", "rev", "rev16", "revsh", "rbit", "clz", "ldrb", "ldrh",
            "ldrsb", "ldrsh", "ldrd", "strb", "strh", "strd", "vldr", "vstr",
            "vmov", "ldr", "str", "ldrt", "strt",
        ) or (stem.endswith("s") and stem[:-1] in (
            "adc", "sbc", "rsb", "rsc", "orn", "eor", "mul", "mla",
            "lsl", "lsr", "asr", "ror", "rrx",
        )):
            return mc.group(1)
    return ""


def is_non_ret_indirect_pc_for_barrier(ins: str, ins_raw: str, ops: str, fn_writes_or_calls_lr: bool) -> bool:
    if ins_raw.startswith("."):
        return False
    if RE_TB.match(ins) or RE_RFE.match(ins):
        return True
    mbx = RE_BX.match(ins)
    if mbx:
        if mbx.group(1) != "bx":
            return True
        if norm_reg(ops.strip()) != "r14":
            return True
        return fn_writes_or_calls_lr
    mldm = RE_LDM.match(ins)
    if mldm:
        regs = expand_reg_list(ops)
        if "r15" in regs:
            if RE_SP_BANG.match(ops) and not RE_LDM_DEC.match(ins):
                return False
            return True
        return False
    if RE_POP.match(ins) or RE_VPOP.match(ins) or RE_VLDM.match(ins):
        return False
    if RE_PUSH.match(ins) or RE_VPUSH.match(ins) or RE_STORE.match(ins):
        return False
    if (
        RE_BRANCH.match(ins) or RE_BL.match(ins) or RE_BLX.match(ins)
        or RE_SVC.match(ins) or RE_CBZ.match(ins) or RE_NO_WRITE.match(ins)
        or RE_MCR.match(ins) or RE_MCRR.match(ins) or RE_MSR.match(ins)
        or RE_LDC_STC.match(ins) or RE_VLD_VST_N.match(ins)
    ):
        return False
    if is_ldr_pc_sp_post_ret(ins, ops):
        return False
    m_dst = RE_FIRST_REG.match(ops)
    dst_reg = norm_reg(m_dst.group(1)) if m_dst else None
    if dst_reg == "r15":
        mmov = RE_MOV.match(ins)
        if mmov and mmov.group(1) == "mov" and RE_MOV_PC_LR.match(ops):
            return fn_writes_or_calls_lr
        return True
    pre_mem = ops.split("[", 1)[0]
    pre_regs = [norm_reg(r) for r in RE_GP_REG.findall(pre_mem)]
    if RE_LDRD_EXD.match(ins_raw.lower()):
        return "r15" in ldrd_dst_regs(pre_regs)
    if RE_TWO_DST.match(ins):
        return "r15" in pre_regs[:2]
    if RE_MRRC.match(ins) or RE_MRC.match(ins) or RE_VMRS.match(ins) or (RE_VMOV.match(ins) and m_dst):
        return "r15" in pre_regs
    return False


def resolve_word_reloc_to_sec_addr(
    rtype: str,
    sym_expr: str,
    raw_word: int,
    target_sec: str,
    sym_table: dict,
) -> list[int]:
    if rtype not in (
        "R_ARM_ABS32", "R_ARM_ABS32_NOI", "R_ARM_TARGET1",
        "R_ARM_REL32", "R_ARM_REL32_NOI",
    ):
        return []
    base_sym, expr_addend = parse_sym_expr(sym_expr)
    sym_vals = []
    if base_sym == target_sec:
        sym_vals.append(0)
    for s_sec, s_val in sym_table.get(base_sym, ()):
        if s_sec == target_sec:
            sym_vals.append(s_val)
    if not sym_vals:
        return []
    addend = expr_addend if (expr_addend != 0 and raw_word == 0) else to_s32(raw_word)
    out = []
    for sv in sym_vals:
        out.append(((sv + addend) & 0xFFFFFFFF) & ~1)
        if rtype in ("R_ARM_REL32", "R_ARM_REL32_NOI") and base_sym != target_sec:
            out.append(sv & ~1)
    return out


def pow2_div(v: int) -> int:
    if v == 0:
        return 16
    a = abs(v)
    for p in (16, 8, 4, 2):
        if (a & (p - 1)) == 0:
            return p
    return 1


def compute_dominators(n: int, succs: list, is_data: list, entry: int = 0) -> tuple[list[int], list[bool]]:
    # Standard Cooper-Harvey-Kennedy / bitmask dominators from entry.
    # dom_mask[u] has bit d set iff d dominates u (0 if u is unreachable).
    reach = [False] * n
    if 0 <= entry < n and not is_data[entry]:
        dq = deque([entry])
        reach[entry] = True
        while dq:
            u = dq.popleft()
            for v in succs[u]:
                if 0 <= v < n and not is_data[v] and not reach[v]:
                    reach[v] = True
                    dq.append(v)
    preds = [[] for _ in range(n)]
    for u in range(n):
        if not reach[u]:
            continue
        for v in succs[u]:
            if 0 <= v < n and reach[v]:
                preds[v].append(u)
    reach_nodes = [i for i in range(n) if reach[i]]
    all_reach_mask = 0
    for i in reach_nodes:
        all_reach_mask |= (1 << i)
    dom = [0] * n
    for i in reach_nodes:
        dom[i] = (1 << entry) if i == entry else all_reach_mask
    changed = True
    while changed:
        changed = False
        for u in reach_nodes:
            if u == entry:
                continue
            ps = preds[u]
            if not ps:
                continue
            inter = dom[ps[0]]
            for p in ps[1:]:
                inter &= dom[p]
            new_d = inter | (1 << u)
            if new_d != dom[u]:
                dom[u] = new_d
                changed = True
    return dom, reach


class RegVal:
    __slots__ = (
        "has_unresolved",
        "has_entry_lr",
        "has_restored_lr",
        "code_ptrs",
        "const_vals",
        "reloc_refs",
        "bounded_table_slices",
        "pic_offs",
        "stack_ptrs",
        "stack_bounds",
        "is_unbounded_stack_ptr",
        "int_bounds",
        "int_scale",
        "is_nonneg",
        "is_nonzero",
        "slot_origin",
        "pred_bounds",
        "is_data_ptr",
    )

    def __init__(
        self,
        has_unresolved: bool = False,
        has_entry_lr: bool = False,
        has_restored_lr: bool = False,
        code_ptrs: frozenset = frozenset(),
        const_vals: frozenset = frozenset(),
        reloc_refs: frozenset = frozenset(),
        bounded_table_slices: frozenset = frozenset(),
        pic_offs: frozenset = frozenset(),
        stack_ptrs: frozenset = frozenset(),
        stack_bounds: tuple[int, int] | None = None,
        is_unbounded_stack_ptr: bool = False,
        int_bounds: tuple[int, int] | None = None,
        int_scale: int = 1,
        is_nonneg: bool = False,
        is_nonzero: bool = False,
        slot_origin: int | None = None,
        pred_bounds: tuple[str, int, int, bool] | None = None,
        is_data_ptr: bool = False,
    ):
        self.has_unresolved = has_unresolved
        self.has_entry_lr = has_entry_lr
        self.has_restored_lr = has_restored_lr
        self.code_ptrs = code_ptrs
        self.const_vals = const_vals
        self.reloc_refs = reloc_refs
        self.bounded_table_slices = bounded_table_slices
        self.pic_offs = pic_offs
        self.stack_ptrs = stack_ptrs
        self.stack_bounds = stack_bounds
        self.is_unbounded_stack_ptr = is_unbounded_stack_ptr
        self.int_bounds = int_bounds
        self.int_scale = int_scale
        self.is_nonneg = is_nonneg
        self.is_nonzero = is_nonzero
        self.slot_origin = slot_origin
        self.pred_bounds = pred_bounds
        self.is_data_ptr = is_data_ptr

    @property
    def has_caller_lr(self) -> bool:
        return self.has_entry_lr or self.has_restored_lr

    def is_stack_ptr(self) -> bool:
        return bool(self.stack_ptrs) or (self.stack_bounds is not None) or self.is_unbounded_stack_ptr

    def is_pure_entry_lr(self) -> bool:
        return (
            self.has_entry_lr
            and not self.has_restored_lr
            and not self.has_unresolved
            and not self.code_ptrs
            and not self.const_vals
            and not self.reloc_refs
            and not self.bounded_table_slices
            and not self.pic_offs
        )

    def is_pure_code_ptr(self) -> bool:
        return (
            bool(self.code_ptrs)
            and not self.has_unresolved
            and not self.has_entry_lr
            and not self.has_restored_lr
        )


EMPTY_FS = frozenset()
TOP_SET = frozenset({None})
VAL_UNRES = RegVal(has_unresolved=True)
VAL_ENTRY_LR = RegVal(has_entry_lr=True)
VAL_RESTORED_LR = RegVal(has_restored_lr=True)


def set_elems(s: frozenset) -> frozenset:
    return EMPTY_FS if s is TOP_SET else s


def join_capped(a: frozenset, b: frozenset, cap: int) -> tuple[frozenset, bool]:
    if a is TOP_SET or b is TOP_SET:
        return TOP_SET, True
    if a is b or not b:
        return a, False
    if not a:
        return b, False
    u = a | b
    if len(u) > cap:
        return TOP_SET, True
    return u, False


def join_int_bounds(
    a: tuple[int, int] | None,
    b: tuple[int, int] | None,
    widen_hi: tuple[int, ...] | None = None,
    widen_lo: tuple[int, ...] | None = None,
) -> tuple[int, int] | None:
    if a is None or b is None:
        return None
    if a == b:
        return a
    lo = min(a[0], b[0])
    hi = max(a[1], b[1])
    if a[1] == INF_BOUND or b[1] == INF_BOUND:
        if widen_lo is not None and lo < a[0]:
            snapped = None
            for t in widen_lo:
                if t <= lo:
                    snapped = t
                    break
            if snapped is None or snapped < 0:
                return None
            lo = snapped
        if 0 <= lo <= MAX_INT_BOUND:
            return (lo, INF_BOUND)
        return None
    if widen_hi is not None and hi > a[1]:
        snapped = None
        for t in widen_hi:
            if t >= hi:
                snapped = t
                break
        if snapped is None:
            return None
        hi = snapped
    if widen_lo is not None and lo < a[0]:
        snapped = None
        for t in widen_lo:
            if t <= lo:
                snapped = t
                break
        if snapped is None:
            return None
        lo = snapped
    if lo < -MAX_INT_BOUND or hi > MAX_INT_BOUND:
        return None
    return (lo, hi)


def bounds_from_const_vals(cv: frozenset, has_unresolved: bool) -> tuple[tuple[int, int] | None, int]:
    if has_unresolved or cv is TOP_SET or not cv:
        return None, 1
    svals = [to_s32(v) for v in cv]
    lo, hi = min(svals), max(svals)
    if lo < -MAX_INT_BOUND or hi > MAX_INT_BOUND:
        return None, 1
    sc = 16
    for v in svals:
        sc = min(sc, pow2_div(v))
    return (lo, hi), sc


def make_val(
    has_unresolved: bool = False,
    has_entry_lr: bool = False,
    has_restored_lr: bool = False,
    code_ptrs: frozenset = EMPTY_FS,
    const_vals: frozenset = EMPTY_FS,
    reloc_refs: frozenset = EMPTY_FS,
    bounded_table_slices: frozenset = EMPTY_FS,
    pic_offs: frozenset = EMPTY_FS,
    stack_ptrs: frozenset = EMPTY_FS,
    stack_bounds: tuple[int, int] | None = None,
    is_unbounded_stack_ptr: bool = False,
    int_bounds: tuple[int, int] | None = None,
    int_scale: int = 1,
    is_nonneg: bool = False,
    is_nonzero: bool = False,
    slot_origin: int | None = None,
    pred_bounds: tuple[str, int, int] | None = None,
    is_data_ptr: bool = False,
) -> RegVal:
    if const_vals is TOP_SET or len(const_vals) > MAX_LATTICE_SET:
        const_vals = TOP_SET
        has_unresolved = True
    if reloc_refs is TOP_SET or len(reloc_refs) > MAX_LATTICE_SET:
        reloc_refs = TOP_SET
        has_unresolved = True
    if bounded_table_slices is TOP_SET or len(bounded_table_slices) > MAX_LATTICE_SET:
        bounded_table_slices = EMPTY_FS
        has_unresolved = True
        is_data_ptr = True
    if pic_offs is TOP_SET or len(pic_offs) > MAX_LATTICE_SET:
        pic_offs = TOP_SET
        has_unresolved = True
    if is_unbounded_stack_ptr:
        stack_ptrs = TOP_SET
        stack_bounds = None
    elif stack_ptrs is TOP_SET or len(stack_ptrs) > MAX_STACK_PTR_SET:
        stack_ptrs = TOP_SET
        if stack_bounds is None:
            is_unbounded_stack_ptr = True
    if stack_bounds is not None and (stack_bounds[0] < -MAX_INT_BOUND or stack_bounds[1] > MAX_INT_BOUND):
        stack_bounds = None
        stack_ptrs = TOP_SET
        is_unbounded_stack_ptr = True
    if int_bounds is None and not has_unresolved and const_vals is not TOP_SET and const_vals:
        int_bounds, int_scale = bounds_from_const_vals(const_vals, False)
    if int_bounds is not None:
        is_inf_hi = (int_bounds[1] == INF_BOUND and 0 <= int_bounds[0] <= MAX_INT_BOUND)
        if not is_inf_hi and (int_bounds[0] < -MAX_INT_BOUND or int_bounds[1] > MAX_INT_BOUND or int_bounds[0] > int_bounds[1]):
            int_bounds = None
            int_scale = 1
        else:
            if is_nonzero and int_bounds[0] == 0 and int_bounds[1] >= 1:
                int_bounds = (1, int_bounds[1])
                int_scale = 1
            if int_bounds[0] >= 0:
                is_nonneg = True
            if int_bounds[0] > 0 or int_bounds[1] < 0:
                is_nonzero = True
            if is_inf_hi or int_scale not in (1, 2, 4, 8, 16) or (int_bounds[0] % int_scale) != 0 or (int_bounds[1] % int_scale) != 0:
                int_scale = 1
    else:
        int_scale = 1
    if bounded_table_slices:
        is_data_ptr = True
    if (
        not has_entry_lr and not has_restored_lr and not code_ptrs
        and not const_vals and not reloc_refs and not bounded_table_slices
        and not pic_offs and not stack_ptrs and stack_bounds is None
        and not is_unbounded_stack_ptr and int_bounds is None and not is_nonneg and not is_nonzero
        and slot_origin is None and pred_bounds is None and not is_data_ptr
    ):
        return VAL_UNRES
    if (
        has_entry_lr and not has_unresolved and not has_restored_lr and not code_ptrs
        and not const_vals and not reloc_refs and not bounded_table_slices
        and not pic_offs and not stack_ptrs and stack_bounds is None
        and not is_unbounded_stack_ptr and int_bounds is None and not is_nonneg and not is_nonzero
        and slot_origin is None and pred_bounds is None and not is_data_ptr
    ):
        return VAL_ENTRY_LR
    if (
        has_restored_lr and not has_unresolved and not has_entry_lr and not code_ptrs
        and not const_vals and not reloc_refs and not bounded_table_slices
        and not pic_offs and not stack_ptrs and stack_bounds is None
        and not is_unbounded_stack_ptr and int_bounds is None and not is_nonneg and not is_nonzero
        and slot_origin is None and pred_bounds is None and not is_data_ptr
    ):
        return VAL_RESTORED_LR
    return RegVal(
        has_unresolved=has_unresolved,
        has_entry_lr=has_entry_lr,
        has_restored_lr=has_restored_lr,
        code_ptrs=code_ptrs,
        const_vals=const_vals,
        reloc_refs=reloc_refs,
        bounded_table_slices=bounded_table_slices,
        pic_offs=pic_offs,
        stack_ptrs=stack_ptrs,
        stack_bounds=stack_bounds,
        is_unbounded_stack_ptr=is_unbounded_stack_ptr,
        int_bounds=int_bounds,
        int_scale=int_scale,
        is_nonneg=is_nonneg,
        is_nonzero=is_nonzero,
        slot_origin=slot_origin,
        pred_bounds=pred_bounds,
        is_data_ptr=is_data_ptr,
    )


def val_eq(a: RegVal, b: RegVal) -> bool:
    if a is b:
        return True
    return (
        a.has_unresolved == b.has_unresolved
        and a.has_entry_lr == b.has_entry_lr
        and a.has_restored_lr == b.has_restored_lr
        and a.code_ptrs == b.code_ptrs
        and a.const_vals == b.const_vals
        and a.reloc_refs == b.reloc_refs
        and a.bounded_table_slices == b.bounded_table_slices
        and a.pic_offs == b.pic_offs
        and a.stack_ptrs == b.stack_ptrs
        and a.stack_bounds == b.stack_bounds
        and a.is_unbounded_stack_ptr == b.is_unbounded_stack_ptr
        and a.int_bounds == b.int_bounds
        and a.int_scale == b.int_scale
        and a.is_nonneg == b.is_nonneg
        and a.is_nonzero == b.is_nonzero
        and a.slot_origin == b.slot_origin
        and a.pred_bounds == b.pred_bounds
        and a.is_data_ptr == b.is_data_ptr
    )


def join_val(
    a: RegVal,
    b: RegVal,
    widen_hi: tuple[int, ...] | None = None,
    widen_lo: tuple[int, ...] | None = None,
) -> RegVal:
    if a is b:
        return a
    if val_eq(a, b):
        return a
    cv, ov1 = join_capped(a.const_vals, b.const_vals, MAX_LATTICE_SET)
    rr, ov2 = join_capped(a.reloc_refs, b.reloc_refs, MAX_LATTICE_SET)
    bts, ov3 = join_capped(a.bounded_table_slices, b.bounded_table_slices, MAX_LATTICE_SET)
    po, ov4 = join_capped(a.pic_offs, b.pic_offs, MAX_LATTICE_SET)
    if ov3:
        bts = EMPTY_FS

    # Join stack pointer provenance:
    # non-stack < discrete stack_ptrs (<=4) / bounded stack_bounds < is_unbounded_stack_ptr
    a_is_sp = a.is_stack_ptr()
    b_is_sp = b.is_stack_ptr()
    unb_sp = a.is_unbounded_stack_ptr or b.is_unbounded_stack_ptr
    sp = EMPTY_FS
    sb = None
    if unb_sp:
        sp = TOP_SET
        sb = None
    elif a_is_sp and not b_is_sp:
        sp = a.stack_ptrs
        sb = a.stack_bounds
    elif b_is_sp and not a_is_sp:
        sp = b.stack_ptrs
        sb = b.stack_bounds
    elif a_is_sp and b_is_sp:
        if a.stack_bounds is None and b.stack_bounds is None:
            sp, sp_ov = join_capped(a.stack_ptrs, b.stack_ptrs, MAX_STACK_PTR_SET)
            if sp_ov:
                unb_sp = True
                sp = TOP_SET
                sb = None
        else:
            # Merge discrete/bounded stack depths into stack_bounds (no widening on back-edge:
            # if back-edge expands stack_bounds, promote directly to is_unbounded_stack_ptr for O(1) termination!)
            a_rng = a.stack_bounds if a.stack_bounds is not None else (
                (min(a.stack_ptrs), max(a.stack_ptrs)) if (a.stack_ptrs is not TOP_SET and a.stack_ptrs) else None
            )
            b_rng = b.stack_bounds if b.stack_bounds is not None else (
                (min(b.stack_ptrs), max(b.stack_ptrs)) if (b.stack_ptrs is not TOP_SET and b.stack_ptrs) else None
            )
            if a_rng is None or b_rng is None:
                unb_sp = True
                sp = TOP_SET
                sb = None
            else:
                merged_sb = (min(a_rng[0], b_rng[0]), max(a_rng[1], b_rng[1]))
                if widen_hi is not None and merged_sb != a_rng:
                    unb_sp = True
                    sp = TOP_SET
                    sb = None
                elif merged_sb[0] < -MAX_INT_BOUND or merged_sb[1] > MAX_INT_BOUND:
                    unb_sp = True
                    sp = TOP_SET
                    sb = None
                else:
                    sp = TOP_SET
                    sb = merged_sb

    ib = join_int_bounds(a.int_bounds, b.int_bounds, widen_hi, widen_lo)
    sc = min(a.int_scale, b.int_scale) if ib is not None else 1
    if ib is not None and ((ib[0] % sc) != 0 or (ib[1] % sc) != 0):
        sc = 1
    nn = a.is_nonneg and b.is_nonneg
    nz = a.is_nonzero and b.is_nonzero
    so = a.slot_origin if a.slot_origin == b.slot_origin else None
    pb = a.pred_bounds if a.pred_bounds == b.pred_bounds else None
    return make_val(
        has_unresolved=a.has_unresolved or b.has_unresolved or ov1 or ov2 or ov3 or ov4,
        has_entry_lr=a.has_entry_lr or b.has_entry_lr,
        has_restored_lr=a.has_restored_lr or b.has_restored_lr,
        code_ptrs=a.code_ptrs | b.code_ptrs,
        const_vals=cv,
        reloc_refs=rr,
        bounded_table_slices=bts,
        pic_offs=po,
        stack_ptrs=sp,
        stack_bounds=sb,
        is_unbounded_stack_ptr=unb_sp,
        int_bounds=ib,
        int_scale=sc,
        is_nonneg=nn,
        is_nonzero=nz,
        slot_origin=so,
        pred_bounds=pb,
        is_data_ptr=a.is_data_ptr or b.is_data_ptr or ov3,
    )


def join_state(
    s_old: tuple | None,
    s_new: tuple,
    widen_hi: tuple[int, ...] | None = None,
    widen_lo: tuple[int, ...] | None = None,
) -> tuple[tuple, bool]:
    if s_old is None:
        return s_new, True
    if s_old is s_new:
        return s_old, False
    changed = False
    out = None
    for idx_r in range(14):
        va = s_old[idx_r]
        vb = s_new[idx_r]
        if va is vb:
            continue
        vj = join_val(va, vb, widen_hi, widen_lo)
        if not val_eq(va, vj):
            if out is None:
                out = list(s_old)
            out[idx_r] = vj
            changed = True
    if not changed:
        return s_old, False
    return tuple(out), True


def join_slot_bounds(
    old_slots: dict | None,
    new_slots: dict,
    widen_hi: tuple[int, ...] | None = None,
    widen_lo: tuple[int, ...] | None = None,
) -> tuple[dict, bool]:
    if old_slots is None:
        return dict(new_slots), True
    if not old_slots:
        return old_slots, False
    out = {}
    changed = False
    for sd, (ib_a, nn_a, sc_a) in old_slots.items():
        ent_b = new_slots.get(sd)
        if ent_b is None:
            changed = True
            continue
        ib_b, nn_b, sc_b = ent_b
        ib = join_int_bounds(ib_a, ib_b, widen_hi, widen_lo)
        nn = nn_a and nn_b
        sc = min(sc_a, sc_b) if ib is not None else 1
        if ib is not None and ((ib[0] % sc) != 0 or (ib[1] % sc) != 0):
            sc = 1
        if ib is None and not nn:
            changed = True
            continue
        if (ib, nn, sc) != (ib_a, nn_a, sc_a):
            changed = True
        out[sd] = (ib, nn, sc)
    if not changed and len(out) == len(old_slots):
        return old_slots, False
    return out, True


def join_depth(d_old: int | None, d_new: int) -> tuple[int, bool]:
    if d_old is None:
        return d_new, True
    if d_old == AMBIGUOUS_DEPTH or d_old == d_new:
        return d_old, False
    return AMBIGUOUS_DEPTH, True


def analyze_function(
    label: str,
    fn: str,
    sec: str,
    fn_addr: int,
    instrs: list,
    literal_words: dict,
    sec_reloc_map: dict,
    all_relocs: dict,
    dyn_relocs: dict,
    sym_table: dict,
    sec_sym_ranges: dict,
    sections: dict,
    data_sections: list,
    e_type: int,
    confirmed_noreturn_syms: frozenset = NORETURN_SYMS,
    confirmed_returning_syms: frozenset = EMPTY_FS,
    is_gcc_compiled: bool = False,
    callee_clobbered_saved: dict | None = None,
    any_local_clobbered: frozenset = EMPTY_FS,
    addr_to_fn_name: dict | None = None,
    clobbered_saved_out: set | None = None,
    callee_preserved_scratch: dict | None = None,
) -> int:
    is_et_rel = (e_type == 1)
    n = len(instrs)
    if n == 0:
        return 0
    fn_id = f"{label}:{sec}:{fn}@0x{fn_addr:x}"
    fn_start = fn_addr & ~1
    fn_end = max(addr + insn_size for addr, _, _, _, insn_size, _ in instrs)
    addr_to_idx = {addr: i for i, (addr, _, _, _, _, _) in enumerate(instrs)}
    is_data = [ins_raw.startswith(".") for _, ins_raw, _, _, _, _ in instrs]
    sec_relocs = set(sec_reloc_map.keys()) if sec_reloc_map else set()
    canonical_plt = is_canonical_plt_stub(sec, fn, instrs)

    sec_entry = sections.get(sec)
    sec_vma = sec_entry[0] if sec_entry else 0
    sec_bytes = sec_entry[4] if sec_entry else b""

    data_sec_map = {sname: (svma, sbytes) for sname, svma, sbytes in data_sections}
    loaded_sections = [
        (sname, svma, svma + len(sdata), sdata)
        for sname, (svma, ssize, stype, _sflags, sdata) in sections.items()
        if stype != "NOBITS" and ssize > 0 and len(sdata) >= 4
    ]
    exec_ranges = [
        (svma, svma + ssize)
        for _sname, (svma, ssize, _stype, sflags, _sdata) in sections.items()
        if "X" in sflags and ssize > 0
    ]

    def is_in_exec_ranges(raw_addr: int) -> bool:
        cand = raw_addr & ~1
        return any(lo <= cand < hi for lo, hi in exec_ranges)

    def read_loaded_u32(vma_addr: int) -> tuple[str | None, int | None]:
        for sname, svma, send, sdata in loaded_sections:
            if svma <= vma_addr and vma_addr + 4 <= send:
                off = vma_addr - svma
                return sname, int.from_bytes(sdata[off:off + 4], "little")
        return None, None

    def find_data_sec_for_vma(vma_addr: int) -> str | None:
        for sname, svma, sbytes in data_sections:
            if svma <= vma_addr < svma + len(sbytes):
                return sname
        return None

    def is_relro_sec(sname: str) -> bool:
        return sname == ".data.rel.ro" or sname.startswith(".data.rel.ro.")

    def is_got_sec(sname: str) -> bool:
        return sname in (".got", ".got.plt")

    def is_writable_sec(sname: str) -> bool:
        se = sections.get(sname)
        if se is None:
            return True
        if is_relro_sec(sname) or is_got_sec(sname):
            return False
        return "W" in se[3]

    def is_ro_data_sec(sname: str) -> bool:
        se = sections.get(sname)
        if se is None:
            return False
        _svma, ssize, stype, sflags, _sdata = se
        if stype == "NOBITS" or ssize == 0 or "X" in sflags or is_got_sec(sname):
            return False
        if is_relro_sec(sname):
            return True
        return (sname == ".rodata" or sname.startswith(".rodata.")) and ("W" not in sflags)

    ro_data_sections = [
        (sname, svma, sbytes)
        for sname, svma, sbytes in data_sections
        if is_ro_data_sec(sname)
    ]

    def is_valid_code_addr(raw_addr: int) -> int | None:
        cand = raw_addr & ~1
        if fn_start <= cand < fn_end and cand in addr_to_idx:
            t_idx = addr_to_idx[cand]
            if not is_data[t_idx]:
                return t_idx
        return None

    all_exec_sym_addrs = set()
    for _sn, s_list in sym_table.items():
        for s_sec, s_val in s_list:
            se = sections.get(s_sec)
            if se is not None and "X" in se[3]:
                cand = s_val & ~1
                if not (fn_start <= cand < fn_end):
                    all_exec_sym_addrs.add(cand)

    all_data_code_ptrs_cache = [None]

    def scan_all_data_code_ptrs() -> frozenset:
        if all_data_code_ptrs_cache[0] is not None:
            return all_data_code_ptrs_cache[0]
        found = set()
        for dsec_name, dsec_vma, dsec_bytes in data_sections:
            if is_et_rel:
                drel_map = all_relocs.get(dsec_name, {})
                for r_off, (rtype, sym_expr) in drel_map.items():
                    off = r_off - dsec_vma
                    if off < 0 or off + 4 > len(dsec_bytes):
                        continue
                    raw_w = int.from_bytes(dsec_bytes[off:off + 4], "little")
                    for cand in resolve_word_reloc_to_sec_addr(rtype, sym_expr, raw_w, sec, sym_table):
                        ti = is_valid_code_addr(cand)
                        if ti is not None:
                            found.add(ti)
            else:
                for cur in range(0, len(dsec_bytes) - 3):
                    w = int.from_bytes(dsec_bytes[cur:cur + 4], "little")
                    ti = is_valid_code_addr(w)
                    if ti is not None:
                        found.add(ti)
        res = frozenset(found)
        all_data_code_ptrs_cache[0] = res
        return res

    def classify_const_vals(cv_set) -> tuple[set[int], bool]:
        # Closure 4: Any computed constant address falling inside [fn_start, fn_end)
        # MUST resolve to a valid instruction index (added to code_ptrs); landing on
        # data or mid-instruction bytes marks bad_mid_insn -> has_unresolved = True.
        c_p = set()
        bad_mid = False
        for v in cv_set:
            cand = v & ~1
            if fn_start <= cand < fn_end:
                ti = is_valid_code_addr(v)
                if ti is not None:
                    c_p.add(ti)
                else:
                    bad_mid = True
        return c_p, bad_mid

    def verify_ro_slot_abs(dsec_name: str, dsec_vma: int, dsec_bytes: bytes, slot_vma: int) -> int | None:
        if slot_vma < dsec_vma or slot_vma + 4 > dsec_vma + len(dsec_bytes):
            return None
        off = slot_vma - dsec_vma
        raw_w = int.from_bytes(dsec_bytes[off:off + 4], "little")
        if is_et_rel:
            drel_map = all_relocs.get(dsec_name, {})
            if any((slot_vma + b) in drel_map for b in (1, 2, 3)):
                return None
            r_hit = drel_map.get(slot_vma)
            if r_hit is None:
                return None
            if r_hit[0] not in ("R_ARM_ABS32", "R_ARM_ABS32_NOI", "R_ARM_TARGET1"):
                return None
            cands = resolve_word_reloc_to_sec_addr(r_hit[0], r_hit[1], raw_w, sec, sym_table)
            if not cands:
                return None
            valid_ts = [is_valid_code_addr(c) for c in cands]
            if any(t is None for t in valid_ts):
                return None
            return valid_ts[0]
        else:
            for b in range(4):
                dr = dyn_relocs.get(slot_vma + b)
                if dr is not None and (b != 0 or dr[0] != "R_ARM_RELATIVE"):
                    return None
            if raw_w == 0:
                return None
            return is_valid_code_addr(raw_w)

    def verify_ro_slot_rel32(dsec_name: str, dsec_vma: int, dsec_bytes: bytes, slot_vma: int) -> bool:
        if slot_vma < dsec_vma or slot_vma + 4 > dsec_vma + len(dsec_bytes):
            return False
        off = slot_vma - dsec_vma
        raw_w = int.from_bytes(dsec_bytes[off:off + 4], "little")
        if is_et_rel:
            drel_map = all_relocs.get(dsec_name, {})
            if any((slot_vma + b) in drel_map for b in (1, 2, 3)):
                return False
            r_hit = drel_map.get(slot_vma)
            if r_hit is None or r_hit[0] not in ("R_ARM_REL32", "R_ARM_REL32_NOI"):
                return False
            cands = resolve_word_reloc_to_sec_addr(r_hit[0], r_hit[1], raw_w, sec, sym_table)
            return bool(cands) and all(is_valid_code_addr(c) is not None for c in cands)
        else:
            for b in range(4):
                if (slot_vma + b) in dyn_relocs:
                    return False
            return True

    def verify_guarded_pic_slots(dsec_name: str, base_vma: int, stride: int, max_idx: int, anchor_addr: int) -> set[int] | None:
        entry = data_sec_map.get(dsec_name)
        if entry is None or not is_ro_data_sec(dsec_name):
            return None
        dsec_vma, dsec_bytes = entry
        out = set()
        for k_slot in range(max_idx + 1):
            slot_vma = base_vma + k_slot * stride
            if slot_vma < dsec_vma or slot_vma + 4 > dsec_vma + len(dsec_bytes):
                return None
            off = slot_vma - dsec_vma
            raw_w = int.from_bytes(dsec_bytes[off:off + 4], "little")
            if is_et_rel:
                drel_map = all_relocs.get(dsec_name, {})
                r_hit = drel_map.get(slot_vma)
                if r_hit is None or any((slot_vma + b) in drel_map for b in (1, 2, 3)):
                    return None
                cands = resolve_word_reloc_to_sec_addr(r_hit[0], r_hit[1], raw_w, sec, sym_table)
                hit_t = None
                for c in cands:
                    ti = is_valid_code_addr(c)
                    if ti is not None:
                        hit_t = ti
                        break
                if hit_t is None:
                    return None
                out.add(hit_t)
            else:
                if any((slot_vma + b) in dyn_relocs for b in range(4)):
                    return None
                ti = is_valid_code_addr((anchor_addr + to_s32(raw_w)) & 0xFFFFFFFF)
                if ti is None:
                    return None
                out.add(ti)
        return out if out else None

    # Pre-filter real (non-.LANCHOR) symbol boundaries per data section (mapping
    # symbols $a/$t/$d already stripped in load_symbols).
    real_data_syms = {}
    for dsec_name, _, _ in data_sections:
        real_data_syms[dsec_name] = [
            (sv, ss, sn)
            for sv, ss, sn in sec_sym_ranges.get(dsec_name, ())
            if not sn.startswith(".LANCHOR")
        ]

    table_scan_cache = {}

    def get_table_bounds(dsec_name: str, target_vma: int):
        entry = data_sec_map.get(dsec_name)
        if entry is None:
            return None
        dsec_vma, dsec_bytes = entry
        dsec_end = dsec_vma + len(dsec_bytes)
        if not (dsec_vma <= target_vma < dsec_end):
            return None
        rsyms = real_data_syms.get(dsec_name, ())
        sized_hits = [(sv, ss) for sv, ss, _ in rsyms if ss > 0 and sv <= target_vma < sv + ss]
        if sized_hits:
            scan_start = max(dsec_vma, min(sv for sv, _ in sized_hits))
            scan_end = min(dsec_end, max(sv + ss for sv, ss in sized_hits))
            rel_bases = frozenset({target_vma} | {sv for sv, _ in sized_hits})
        else:
            sym_vma = target_vma
            prev_cand = None
            next_vma = None
            for sv, ss, _ in rsyms:
                if sv <= target_vma:
                    prev_cand = (sv, ss)
                elif next_vma is None:
                    next_vma = sv
                    break
            if prev_cand is not None and prev_cand[1] == 0:
                sym_vma = prev_cand[0]
            scan_start = max(dsec_vma, sym_vma)
            if next_vma is not None:
                scan_end = min(dsec_end, next_vma)
            else:
                scan_end = min(dsec_end, target_vma + 16384)
            rel_bases = frozenset({target_vma, scan_start})
        return (dsec_vma, dsec_bytes, scan_start, scan_end, rel_bases)

    def scan_data_table(dsec_name: str, target_vma: int):
        bounds = get_table_bounds(dsec_name, target_vma)
        if bounds is None:
            return None
        dsec_vma, dsec_bytes, scan_start, scan_end, rel_bases = bounds
        cache_key = (dsec_name, scan_start, scan_end, rel_bases)
        hit = table_scan_cache.get(cache_key)
        if hit is not None:
            return hit
        sym_key = (dsec_name, scan_start, scan_end)
        t_abs = set()
        t_rel = set()
        off_start = scan_start - dsec_vma
        off_end = scan_end - dsec_vma
        if is_et_rel:
            drel_map = all_relocs.get(dsec_name, {})
            for r_off, (rtype, sym_expr) in drel_map.items():
                if not (scan_start <= r_off < scan_end):
                    continue
                off = r_off - dsec_vma
                if off < 0 or off + 4 > len(dsec_bytes):
                    continue
                raw_w = int.from_bytes(dsec_bytes[off:off + 4], "little")
                for cand in resolve_word_reloc_to_sec_addr(rtype, sym_expr, raw_w, sec, sym_table):
                    t_idx = is_valid_code_addr(cand)
                    if t_idx is not None:
                        if rtype in ("R_ARM_REL32", "R_ARM_REL32_NOI"):
                            t_rel.add(t_idx)
                        else:
                            t_abs.add(t_idx)
        else:
            # Strict 1-byte stride scan over [scan_start, scan_end) to capture
            # unaligned packed struct code pointers at any byte offset (+1/+7/+13).
            for cur in range(off_start, off_end - 3):
                w = int.from_bytes(dsec_bytes[cur:cur + 4], "little")
                t_hit = is_valid_code_addr(w)
                if t_hit is not None:
                    t_abs.add(t_hit)
                sw = to_s32(w)
                if sw != 0:
                    word_vma = dsec_vma + cur
                    for bv in rel_bases:
                        t_hit = is_valid_code_addr((bv + sw) & 0xFFFFFFFF)
                        if t_hit is not None:
                            t_rel.add(t_hit)
                    t_hit = is_valid_code_addr((word_vma + sw) & 0xFFFFFFFF)
                    if t_hit is not None:
                        t_rel.add(t_hit)
        res = (sym_key, frozenset(t_abs), frozenset(t_rel), scan_start, scan_end)
        table_scan_cache[cache_key] = res
        return res

    def scan_pic_table_with_anchor(dsec_name: str, scan_start: int, scan_end: int, anchor_addr: int) -> frozenset:
        entry = data_sec_map.get(dsec_name)
        if entry is None:
            return EMPTY_FS
        dsec_vma, dsec_bytes = entry
        out = set()
        if is_et_rel:
            drel_map = all_relocs.get(dsec_name, {})
            for r_off, (rtype, sym_expr) in drel_map.items():
                if not (scan_start <= r_off < scan_end):
                    continue
                off = r_off - dsec_vma
                if off < 0 or off + 4 > len(dsec_bytes):
                    continue
                raw_w = int.from_bytes(dsec_bytes[off:off + 4], "little")
                for cand in resolve_word_reloc_to_sec_addr(rtype, sym_expr, raw_w, sec, sym_table):
                    t_idx = is_valid_code_addr(cand)
                    if t_idx is not None:
                        out.add(t_idx)
        off_start = scan_start - dsec_vma
        off_end = scan_end - dsec_vma
        nonzero_hit = False
        zero_hit = None
        for cur in range(off_start, off_end - 3):
            sw = to_s32(int.from_bytes(dsec_bytes[cur:cur + 4], "little"))
            if sw == 0:
                t_z = is_valid_code_addr(anchor_addr)
                if t_z is not None:
                    zero_hit = t_z
            else:
                t_hit = is_valid_code_addr((anchor_addr + sw) & 0xFFFFFFFF)
                if t_hit is not None:
                    out.add(t_hit)
                    nonzero_hit = True
        if nonzero_hit and zero_hit is not None:
            out.add(zero_hit)
        return frozenset(out)

    # -----------------------------------------------------------------------
    # Pass 0a/0b: Direct branches + Invariant 3 unified atomic verification
    # for ALL 4 PC-relative inline jump-table families.
    # -----------------------------------------------------------------------
    def extract_cmp_imm(k: int, target_reg: str) -> tuple[int, int] | None:
        k_raw, k_ops = instrs[k][1], instrs[k][2]
        ki = strip_width(k_raw)
        mcmp_ins = RE_CMP.match(ki)
        if not (mcmp_ins and is_uncond(mcmp_ins.group(1))):
            return None
        mcmp = RE_CMP_IMM.match(k_ops)
        if mcmp and norm_reg(mcmp.group(1)) == target_reg:
            return (k, int(mcmp.group(2), 0))
        mcreg = RE_CMP_REG.match(k_ops)
        if mcreg and norm_reg(mcreg.group(1)) == target_reg:
            r_const = norm_reg(mcreg.group(2))
            if r_const == target_reg:
                return None
            # Look back up to 6 non-branch insns for unconditional mov[s]/movw r_const, #N
            p = k - 1
            st_c = 0
            while p >= 0 and st_c < 6:
                st_c += 1
                if is_data[p]:
                    return None
                p_raw, p_ops = instrs[p][1], instrs[p][2]
                pi = strip_width(p_raw)
                mmov = RE_MOV.match(pi)
                if mmov and mmov.group(1) in ("mov", "movw") and is_uncond(alu_cond(mmov)):
                    mi = RE_MOV_IMM.match(p_ops)
                    if mi and norm_reg(mi.group(1)) == r_const:
                        val_c = int(mi.group(2), 0)
                        if 0 <= val_c <= 4096:
                            return (p, val_c)
                    return None
                if (
                    RE_BRANCH.match(pi) or RE_CBZ.match(pi) or RE_BX.match(pi)
                    or RE_TB.match(pi) or RE_RFE.match(pi) or RE_BL.match(pi)
                    or RE_BLX.match(pi) or RE_SVC.match(pi)
                ):
                    return None
                pw = insn_written_regs(pi, p_raw, p_ops, include_calls=True)
                if r_const in pw or target_reg in pw:
                    return None
                p -= 1
        return None

    def find_unsigned_guard(idx: int, idx_reg: str, cond_str: str, allow_it: bool) -> tuple[int, int] | None:
        # Pattern A: cmp[.w] rIdx, #N (or rConst=#N) + conditional (ls / lo / cc) insn (with optional IT block)
        if cond_str in ("ls", "lo", "cc"):
            k = idx - 1
            steps = 0
            while k >= 0 and steps < 64:
                steps += 1
                if is_data[k]:
                    return None
                k_raw, k_ops = instrs[k][1], instrs[k][2]
                ki = strip_width(k_raw)
                if allow_it and RE_IT.match(ki):
                    k -= 1
                    continue
                mcmp_ins = RE_CMP.match(ki)
                if mcmp_ins and is_uncond(mcmp_ins.group(1)):
                    ci = extract_cmp_imm(k, idx_reg)
                    if ci is not None:
                        g_k, n_val = ci
                        max_idx = n_val if cond_str == "ls" else (n_val - 1)
                        if 0 <= max_idx <= 4096:
                            return (g_k, max_idx)
                    return None
                if (
                    RE_BRANCH.match(ki) or RE_CBZ.match(ki) or RE_BX.match(ki)
                    or RE_TB.match(ki) or RE_RFE.match(ki) or RE_BL.match(ki)
                    or RE_BLX.match(ki) or RE_SVC.match(ki)
                    or insn_modifies_flags(ki, k_raw, k_ops)
                    or idx_reg in insn_written_regs(ki, k_raw, k_ops, include_calls=True)
                ):
                    return None
                k -= 1
            return None

        if not is_uncond(cond_str):
            return None

        # Pattern B: cmp[.w] rIdx, #N + bhi / bcs / bhs <default> + unconditional jump-table insn
        # Pattern C: and[s][.w] rIdx, ..., #mask (0 <= mask <= 4096)
        # Pattern D: ubfx[.w] rIdx, ..., #lsb, #width (1 <= width <= 12)
        k = idx - 1
        steps = 0
        br_cond = None
        cur_reg = idx_reg
        while k >= 0 and steps < 12:
            steps += 1
            if is_data[k]:
                break
            k_raw, k_ops = instrs[k][1], instrs[k][2]
            ki = strip_width(k_raw)
            mbr = RE_BRANCH.match(ki)
            if mbr:
                c = mbr.group(1)
                if c in ("hi", "cs", "hs"):
                    br_cond = c
                    k -= 1
                    break
                return None
            mand = RE_AND.match(ki)
            if mand and is_uncond(alu_cond(mand)):
                ma3 = RE_AND_IMM_3.match(k_ops)
                ma2 = RE_AND_IMM_2.match(k_ops)
                if ma3 and norm_reg(ma3.group(1)) == cur_reg:
                    mask = int(ma3.group(2), 0)
                    if 0 <= mask <= 4096:
                        return (k, mask)
                    return None
                if ma2 and norm_reg(ma2.group(1)) == cur_reg:
                    mask = int(ma2.group(2), 0)
                    if 0 <= mask <= 4096:
                        return (k, mask)
                    return None
            mubfx = RE_UBFX.match(ki)
            if mubfx and is_uncond(mubfx.group(1)):
                mu = RE_UBFX_OPS.match(k_ops)
                if mu and norm_reg(mu.group(1)) == cur_reg:
                    width = int(mu.group(3), 0)
                    if 1 <= width <= 12:
                        return (k, (1 << width) - 1)
                    return None
            mmov = RE_MOV.match(ki)
            if mmov and mmov.group(1) == "mov" and is_uncond(alu_cond(mmov)):
                mmr = RE_MOV_REG.match(k_ops)
                if mmr and norm_reg(mmr.group(1)) == cur_reg:
                    src_r = norm_reg(mmr.group(2))
                    if src_r not in ("r13", "r15"):
                        cur_reg = src_r
                        k -= 1
                        continue
            if (
                RE_CBZ.match(ki) or RE_BX.match(ki) or RE_TB.match(ki)
                or RE_RFE.match(ki) or RE_BL.match(ki) or RE_BLX.match(ki)
                or RE_SVC.match(ki)
                or cur_reg in insn_written_regs(ki, k_raw, k_ops, include_calls=True)
            ):
                return None
            k -= 1

        if br_cond is None:
            return None
        same_taken_conds = {"hi"} if br_cond == "hi" else {"cs", "hs"}
        steps2 = 0
        while k >= 0 and steps2 < 16:
            steps2 += 1
            if is_data[k]:
                return None
            k_raw, k_ops = instrs[k][1], instrs[k][2]
            ki = strip_width(k_raw)
            mcmp_ins = RE_CMP.match(ki)
            if mcmp_ins and is_uncond(mcmp_ins.group(1)):
                ci = extract_cmp_imm(k, cur_reg)
                if ci is not None:
                    g_k, n_val = ci
                    max_idx = n_val if br_cond == "hi" else (n_val - 1)
                    if 0 <= max_idx <= 4096:
                        return (g_k, max_idx)
                return None
            if (
                RE_BRANCH.match(ki) or RE_CBZ.match(ki) or RE_BX.match(ki)
                or RE_TB.match(ki) or RE_RFE.match(ki) or RE_BL.match(ki)
                or RE_BLX.match(ki) or RE_SVC.match(ki)
                or insn_modifies_flags(ki, k_raw, k_ops)
            ):
                return None
            # Track non-flag-setting mov cur_reg, src_reg between cmp and bhi/bhs/bcs
            mmov = RE_MOV.match(ki)
            if mmov and mmov.group(1) == "mov" and is_uncond(alu_cond(mmov)):
                mmr = RE_MOV_REG.match(k_ops)
                if mmr and norm_reg(mmr.group(1)) == cur_reg:
                    src_r = norm_reg(mmr.group(2))
                    if src_r not in ("r13", "r15"):
                        cur_reg = src_r
                        k -= 1
                        continue
            # Ignore writes to cur_reg executed ONLY when the guard branch IS taken (e.g. movhi r0, r1 before bhi)
            if cur_reg in insn_written_regs(ki, k_raw, k_ops, include_calls=True):
                k_cond = get_insn_cond(ki)
                if k_cond in same_taken_conds:
                    k -= 1
                    continue
                return None
            k -= 1
        return None

    def find_unsigned_guard_for_load(idx: int, idx_reg: str, cond_str: str, allow_it: bool, init_stride: int) -> tuple[int, int, int] | None:
        g = find_unsigned_guard(idx, idx_reg, cond_str, allow_it)
        if g is not None:
            return (g[0], g[1], init_stride)
        if init_stride != 1 or not is_uncond(cond_str):
            return None
        # Allow a single unconditional lsl[s] idx_reg, src_reg, #sh (sh in 1..3) between guard and load
        k = idx - 1
        steps = 0
        while k >= 0 and steps < 6:
            steps += 1
            if is_data[k]:
                return None
            k_raw, k_ops = instrs[k][1], instrs[k][2]
            ki = strip_width(k_raw)
            mlsl = RE_LSL.match(ki)
            if mlsl and is_uncond(alu_cond(mlsl)):
                m3 = RE_ALU_IMM.match(k_ops)
                m2 = RE_MOV_IMM.match(k_ops)
                if m3 and norm_reg(m3.group(1)) == idx_reg:
                    src_r = norm_reg(m3.group(2))
                    sh = int(m3.group(3), 0)
                    if 1 <= sh <= 3:
                        g2 = find_unsigned_guard(k, src_r, "", allow_it)
                        if g2 is not None:
                            return (g2[0], g2[1], 1 << sh)
                    return None
                if m2 and norm_reg(m2.group(1)) == idx_reg:
                    sh = int(m2.group(2), 0)
                    if 1 <= sh <= 3:
                        g2 = find_unsigned_guard(k, idx_reg, "", allow_it)
                        if g2 is not None:
                            return (g2[0], g2[1], 1 << sh)
                    return None
                return None
            if (
                RE_BRANCH.match(ki) or RE_CBZ.match(ki) or RE_BX.match(ki)
                or RE_TB.match(ki) or RE_RFE.match(ki) or RE_BL.match(ki)
                or RE_BLX.match(ki) or RE_SVC.match(ki)
                or idx_reg in insn_written_regs(ki, k_raw, k_ops, include_calls=True)
            ):
                return None
            k -= 1
        return None

    def verify_inline_word_table(tbl_addr: int, max_idx: int) -> set[int] | None:
        if not sec_bytes or max_idx < 0 or max_idx > 4096:
            return None
        tbl_end = tbl_addr + 4 * (max_idx + 1)
        if not (fn_start <= tbl_addr and tbl_end <= fn_end):
            return None
        if tbl_addr < sec_vma or tbl_end - sec_vma > len(sec_bytes):
            return None
        slot_targets = set()
        for k_slot in range(max_idx + 1):
            slot_addr = tbl_addr + 4 * k_slot
            off = slot_addr - sec_vma
            raw_w = int.from_bytes(sec_bytes[off:off + 4], "little")
            if is_et_rel:
                wrel = find_reloc(sec_reloc_map, slot_addr, 4)
                if wrel is None:
                    return None
                cands = resolve_word_reloc_to_sec_addr(wrel[0], wrel[1], raw_w, sec, sym_table)
                hit_t = None
                for cand in cands:
                    ti = is_valid_code_addr(cand)
                    if ti is not None and not (tbl_addr <= instrs[ti][0] < tbl_end):
                        hit_t = ti
                        break
                if hit_t is None:
                    return None
                slot_targets.add(hit_t)
            else:
                if raw_w == 0:
                    return None
                ti = is_valid_code_addr(raw_w)
                if ti is None or (tbl_addr <= instrs[ti][0] < tbl_end):
                    return None
                slot_targets.add(ti)
        if not slot_targets:
            return None
        return slot_targets

    resolved_targets = [set() for _ in range(n)]
    malformed_indirect_jt = [False] * n
    is_inline_jt = [False] * n
    jt_guard_windows = {}  # jt_idx -> (win_start_idx, jt_idx)

    # Pass 0a: Atomic guarded zero-hole Thumb-2 tbb / tbh resolution.
    for i, (addr, ins_raw, ops, _, _, _) in enumerate(instrs):
        if is_data[i]:
            continue
        ins = strip_width(ins_raw)
        mtb = RE_TB.match(ins)
        if not mtb:
            continue
        is_inline_jt[i] = True
        is_tbh = (mtb.group(1) == "h")
        m_tb = RE_TB_PC_TBH.match(ops) if is_tbh else RE_TB_PC_TBB.match(ops)
        if not (m_tb and sec_bytes):
            malformed_indirect_jt[i] = True
            continue
        idx_reg = norm_reg(m_tb.group(1))
        tb_guard = find_unsigned_guard(i, idx_reg, mtb.group(2) or "", allow_it=True)
        if tb_guard is None:
            malformed_indirect_jt[i] = True
            continue
        guard_idx, max_idx = tb_guard
        entry_size = 2 if is_tbh else 1
        table_start = addr + 4
        table_end = table_start + (max_idx + 1) * entry_size
        table_end_aligned = ((table_end + 1) & ~1) if entry_size == 1 else table_end
        tb_targets = set()
        tb_ok = (
            table_start >= sec_vma
            and table_end_aligned <= fn_end
            and (table_end - sec_vma) <= len(sec_bytes)
        )
        if tb_ok:
            for k_ent in range(max_idx + 1):
                cur_addr = table_start + k_ent * entry_size
                off = cur_addr - sec_vma
                if entry_size == 1:
                    val = sec_bytes[off]
                else:
                    val = int.from_bytes(sec_bytes[off:off + 2], "little")
                if val == 0:
                    tb_ok = False
                    break
                target_k = table_start + 2 * val
                if not (table_end_aligned <= target_k < fn_end and target_k in addr_to_idx):
                    tb_ok = False
                    break
                t_idx = addr_to_idx[target_k]
                if is_data[t_idx]:
                    tb_ok = False
                    break
                tb_targets.add(t_idx)
        if tb_ok and tb_targets:
            for j in range(i + 1, n):
                ja = instrs[j][0]
                if table_start <= ja < table_end_aligned:
                    is_data[j] = True
                elif ja >= table_end_aligned:
                    break
            clean_tb = {t for t in tb_targets if not is_data[t]}
            if len(clean_tb) == len(tb_targets) and clean_tb:
                resolved_targets[i] = clean_tb
                jt_guard_windows[i] = (guard_idx, i)
            else:
                resolved_targets[i] = set()
                malformed_indirect_jt[i] = True
        else:
            resolved_targets[i] = set()
            malformed_indirect_jt[i] = True

    # Pass 0b: Direct branches, local_bl, single literal ldr pc,[pc,#imm],
    # Thumb-2 adr/add+ldr.w pc inline tables, ARM ldr pc,[pc,rIdx,lsl #2],
    # and ARM add pc,pc,rIdx[,lsl #shift].
    direct_targets = [[] for _ in range(n)]
    local_bl_indices = set()

    def resolve_branch_target(addr: int, ops: str, insn_size: int, is_cbz: bool) -> int | None:
        if is_cbz:
            mt = re.search(r",\s*([0-9a-fA-F]+)\b", ops)
        else:
            mt = re.match(r"^([0-9a-fA-F]+)\b", ops)
        disasm_addr = (int(mt.group(1), 16) & ~1) if mt else None
        rel = find_reloc(sec_reloc_map, addr, insn_size)
        if rel is None:
            return is_valid_code_addr(disasm_addr) if disasm_addr is not None else None
        _, sym_expr = rel
        base_sym, expr_addend = parse_sym_expr(sym_expr)
        if not base_sym:
            return None
        if base_sym == fn:
            if disasm_addr is not None:
                hit = is_valid_code_addr(disasm_addr)
                if hit is not None:
                    return hit
            return is_valid_code_addr(fn_start + expr_addend)
        if base_sym == sec:
            return is_valid_code_addr(disasm_addr) if disasm_addr is not None else None
        for s_sec, s_val in sym_table.get(base_sym, ()):
            if s_sec == sec and fn_start <= (s_val & ~1) < fn_end:
                if disasm_addr is not None:
                    hit = is_valid_code_addr(disasm_addr)
                    if hit is not None:
                        return hit
                return is_valid_code_addr((s_val & ~1) + expr_addend)
        return None

    for i, (addr, ins_raw, ops, comment, insn_size, is_thumb) in enumerate(instrs):
        if is_data[i]:
            continue
        ins = strip_width(ins_raw)
        if RE_BRANCH.match(ins):
            t_idx = resolve_branch_target(addr, ops, insn_size, False)
            if t_idx is not None:
                direct_targets[i].append(t_idx)
            continue
        if RE_BL.match(ins) or (RE_BLX.match(ins) and not RE_REG_ONLY.match(ops.strip())):
            t_idx = resolve_branch_target(addr, ops, insn_size, False)
            if t_idx is not None:
                direct_targets[i].append(t_idx)
                local_bl_indices.add(i)
            continue
        if RE_CBZ.match(ins):
            t_idx = resolve_branch_target(addr, ops, insn_size, True)
            if t_idx is not None:
                direct_targets[i].append(t_idx)
            continue
        if is_ldr_pc_sp_post_nonpos(ins, ops):
            malformed_indirect_jt[i] = True
            continue
        mldr = RE_LDR32.match(ins)
        if mldr:
            # 1) Single PC-relative literal pool load into pc
            if RE_LDR_PC.match(ops) and norm_reg(RE_LDR_PC.match(ops).group(1)) == "r15":
                is_inline_jt[i] = True
                mc = re.match(r"^\(?(?:0x)?([0-9a-fA-F]+)\b", comment)
                if mc:
                    lit_addr = int(mc.group(1), 16)
                    lit_rel = find_reloc(sec_reloc_map, lit_addr, 4)
                    if lit_rel is not None and is_et_rel:
                        raw_w = 0
                        if sec_bytes and 0 <= (lit_addr - sec_vma) <= len(sec_bytes) - 4:
                            raw_w = int.from_bytes(sec_bytes[lit_addr - sec_vma:lit_addr - sec_vma + 4], "little")
                        for cand in resolve_word_reloc_to_sec_addr(lit_rel[0], lit_rel[1], raw_w, sec, sym_table):
                            t_idx = is_valid_code_addr(cand)
                            if t_idx is not None:
                                resolved_targets[i].add(t_idx)
                    elif (sec, lit_addr) in literal_words:
                        t_idx = is_valid_code_addr(literal_words[(sec, lit_addr)])
                        if t_idx is not None:
                            resolved_targets[i].add(t_idx)
                continue
            # 2) ARM inline ldr[<cc>] pc, [pc, rIdx, lsl #2] (mandatory unsigned guard + zero holes)
            if RE_LDR_PC_INDEXED.match(ops):
                is_inline_jt[i] = True
                m_idx = RE_LDR_PC_IDX_LSL2.match(ops)
                if is_thumb or not m_idx:
                    malformed_indirect_jt[i] = True
                    continue
                idx_reg = norm_reg(m_idx.group(1))
                guard = find_unsigned_guard(i, idx_reg, mldr.group(1) or "", allow_it=False)
                if guard is None:
                    malformed_indirect_jt[i] = True
                    continue
                guard_idx, max_idx = guard
                tbl_addr = addr + 8
                slot_targets = verify_inline_word_table(tbl_addr, max_idx)
                if slot_targets is None:
                    malformed_indirect_jt[i] = True
                    continue
                tbl_end = tbl_addr + 4 * (max_idx + 1)
                for j in range(i + 1, n):
                    ja = instrs[j][0]
                    if tbl_addr <= ja < tbl_end:
                        is_data[j] = True
                    elif ja >= tbl_end:
                        break
                clean_s = {t for t in slot_targets if not is_data[t]}
                if len(clean_s) == len(slot_targets) and clean_s:
                    resolved_targets[i] = clean_s
                    jt_guard_windows[i] = (guard_idx, i)
                else:
                    malformed_indirect_jt[i] = True
                continue
            # 3) Thumb-2 / ARM adr/add rBase, pc, #imm + ldr[<cc>][.w] pc, [rBase, rIdx, lsl #2]
            m_rl2 = RE_LDR_PC_REG_LSL2.match(ops)
            if m_rl2:
                r_base = norm_reg(m_rl2.group(1))
                r_idx = norm_reg(m_rl2.group(2))
                tbl_addr = None
                base_def_idx = None
                p = i - 1
                steps_b = 0
                while p >= 0 and steps_b < 6:
                    steps_b += 1
                    if is_data[p]:
                        break
                    p_addr, p_raw, p_ops, _, _, p_thumb = instrs[p]
                    p_ins = strip_width(p_raw)
                    if RE_ADR.match(p_ins) and is_uncond(RE_ADR.match(p_ins).group(1)):
                        m_rd = RE_FIRST_REG.match(p_ops)
                        mt_adr = re.search(r",\s*(?:0x)?([0-9a-fA-F]+)\b", p_ops)
                        if m_rd and norm_reg(m_rd.group(1)) == r_base and mt_adr:
                            tbl_addr = int(mt_adr.group(1), 16)
                            base_def_idx = p
                            break
                    elif RE_ADD.match(p_ins) and is_uncond(alu_cond(RE_ADD.match(p_ins))) and RE_ALU_PC_IMM.match(p_ops):
                        m_apc = RE_ALU_PC_IMM.match(p_ops)
                        if norm_reg(m_apc.group(1)) == r_base:
                            imm = int(m_apc.group(2), 0)
                            pc_base = ((p_addr + 4) & ~3) if p_thumb else (p_addr + 8)
                            tbl_addr = to_u32(pc_base + imm)
                            base_def_idx = p
                            break
                    if (
                        RE_BRANCH.match(p_ins) or RE_CBZ.match(p_ins) or RE_BX.match(p_ins)
                        or RE_TB.match(p_ins) or RE_RFE.match(p_ins) or RE_BL.match(p_ins)
                        or RE_BLX.match(p_ins) or RE_SVC.match(p_ins)
                        or r_base in insn_written_regs(p_ins, p_raw, p_ops, include_calls=True)
                    ):
                        break
                    p -= 1
                if tbl_addr is not None and fn_start <= tbl_addr < fn_end:
                    is_inline_jt[i] = True
                    guard = find_unsigned_guard(i, r_idx, mldr.group(1) or "", allow_it=is_thumb)
                    if guard is None:
                        malformed_indirect_jt[i] = True
                        continue
                    guard_idx, max_idx = guard
                    slot_targets = verify_inline_word_table(tbl_addr, max_idx)
                    if slot_targets is None:
                        malformed_indirect_jt[i] = True
                        continue
                    tbl_end = tbl_addr + 4 * (max_idx + 1)
                    for j in range(i + 1, n):
                        ja = instrs[j][0]
                        if tbl_addr <= ja < tbl_end:
                            is_data[j] = True
                        elif ja >= tbl_end:
                            break
                    clean_s = {t for t in slot_targets if not is_data[t]}
                    if len(clean_s) == len(slot_targets) and clean_s:
                        resolved_targets[i] = clean_s
                        jt_guard_windows[i] = (min(guard_idx, base_def_idx), i)
                    else:
                        malformed_indirect_jt[i] = True
                continue

        # 4) ARM add[<cc>] pc, pc, rIdx[, lsl #shift]
        madd = RE_ADD.match(ins)
        if madd:
            m_dst = RE_FIRST_REG.match(ops)
            if m_dst and norm_reg(m_dst.group(1)) == "r15":
                m_apc = RE_ADD_PC_PC.match(ops)
                if m_apc:
                    is_inline_jt[i] = True
                    if is_thumb or alu_sets_flags(madd):
                        malformed_indirect_jt[i] = True
                        continue
                    idx_reg = norm_reg(m_apc.group(1))
                    shift = int(m_apc.group(2), 0) if m_apc.group(2) else 0
                    if shift not in (0, 1, 2, 3):
                        malformed_indirect_jt[i] = True
                        continue
                    guard = find_unsigned_guard(i, idx_reg, alu_cond(madd), allow_it=False)
                    if guard is None:
                        malformed_indirect_jt[i] = True
                        continue
                    guard_idx, max_idx = guard
                    pc_val = addr + 8
                    all_ok = True
                    slot_set = set()
                    for k_slot in range(max_idx + 1):
                        slot_addr = pc_val + (k_slot << shift)
                        if not (fn_start <= slot_addr < fn_end and slot_addr in addr_to_idx):
                            all_ok = False
                            break
                        s_idx = addr_to_idx[slot_addr]
                        if is_data[s_idx]:
                            all_ok = False
                            break
                        si = strip_width(instrs[s_idx][1])
                        mbr_s = RE_BRANCH.match(si)
                        if not (mbr_s and is_uncond(mbr_s.group(1))):
                            all_ok = False
                            break
                        slot_set.add(s_idx)
                    if all_ok and slot_set:
                        resolved_targets[i] = slot_set
                        jt_guard_windows[i] = (guard_idx, i)
                    else:
                        malformed_indirect_jt[i] = True

        # 5) Thumb-2 -O0 -fPIC inline .word offset jump table:
        #    add/adr rBase, pc, #imm; ldr.w rOff, [rBase, rIdx, lsl #2]; add rBase, rOff; bx rBase
        mbx_i = RE_BX.match(ins)
        if (
            is_thumb and sec_bytes and mbx_i and mbx_i.group(1) == "bx"
            and is_uncond(mbx_i.group(2)) and i >= 3
            and not (is_data[i - 1] or is_data[i - 2] or is_data[i - 3])
        ):
            r_base_b = norm_reg(ops.strip())
            if r_base_b not in ("r13", "r14", "r15"):
                a1_addr, a1_raw, a1_ops, _, _, _ = instrs[i - 1]
                a1_ins = strip_width(a1_raw)
                ma1 = RE_ADD.match(a1_ins)
                r_off_b = None
                if ma1 and is_uncond(alu_cond(ma1)):
                    m_r2 = RE_ADD_REG_2.match(a1_ops)
                    m_r3 = RE_ADD_REG_3.match(a1_ops)
                    if m_r2 and norm_reg(m_r2.group(1)) == r_base_b:
                        r_off_b = norm_reg(m_r2.group(2))
                    elif m_r3 and norm_reg(m_r3.group(1)) == r_base_b and m_r3.group(4) is None:
                        ra_1, rb_1 = norm_reg(m_r3.group(2)), norm_reg(m_r3.group(3))
                        if ra_1 == r_base_b:
                            r_off_b = rb_1
                        elif rb_1 == r_base_b:
                            r_off_b = ra_1
                if r_off_b is not None and r_off_b != r_base_b and r_off_b not in ("r13", "r15"):
                    _, l2_raw, l2_ops, _, _, _ = instrs[i - 2]
                    l2_ins = strip_width(l2_raw)
                    ml2 = RE_LDR32.match(l2_ins)
                    mo2 = parse_mem_op(l2_ops) if (ml2 and is_uncond(ml2.group(1))) else None
                    if (
                        mo2 is not None and mo2["pre_regs"] == [r_off_b]
                        and mo2["base"] == r_base_b and mo2["off_kind"] == "reg"
                        and mo2["idx_reg"] is not None and not mo2["neg_idx"]
                        and mo2["wb_kind"] is None and mo2["shifted"]
                        and mo2["shift_kind"] == "lsl" and mo2["shift_imm"] == 2
                    ):
                        r_idx_b = mo2["idx_reg"]
                        p3_addr, p3_raw, p3_ops, _, _, p3_thumb = instrs[i - 3]
                        p3_ins = strip_width(p3_raw)
                        tbl_addr_5 = None
                        if RE_ADR.match(p3_ins) and is_uncond(RE_ADR.match(p3_ins).group(1)):
                            m_rd3 = RE_FIRST_REG.match(p3_ops)
                            mt3 = re.search(r",\s*(?:0x)?([0-9a-fA-F]+)\b", p3_ops)
                            if m_rd3 and norm_reg(m_rd3.group(1)) == r_base_b and mt3:
                                tbl_addr_5 = int(mt3.group(1), 16)
                        elif RE_ADD.match(p3_ins) and is_uncond(alu_cond(RE_ADD.match(p3_ins))):
                            m_apc3 = RE_ALU_PC_IMM.match(p3_ops)
                            if m_apc3 and norm_reg(m_apc3.group(1)) == r_base_b:
                                imm3 = int(m_apc3.group(2), 0)
                                pc3 = ((p3_addr + 4) & ~3) if p3_thumb else (p3_addr + 8)
                                tbl_addr_5 = to_u32(pc3 + imm3)
                        if tbl_addr_5 is not None and addr < tbl_addr_5 < fn_end:
                            g5 = find_unsigned_guard(i - 2, r_idx_b, "", allow_it=True)
                            if g5 is not None:
                                guard_idx5, max_idx5 = g5
                                tbl_end5 = tbl_addr_5 + 4 * (max_idx5 + 1)
                                if (
                                    tbl_addr_5 >= sec_vma and tbl_end5 <= fn_end
                                    and (tbl_end5 - sec_vma) <= len(sec_bytes)
                                ):
                                    ok5 = True
                                    ts5 = set()
                                    for k5 in range(max_idx5 + 1):
                                        sa5 = tbl_addr_5 + 4 * k5
                                        if find_reloc(sec_reloc_map, sa5, 4) is not None:
                                            ok5 = False
                                            break
                                        off5 = sa5 - sec_vma
                                        raw_o5 = to_s32(int.from_bytes(sec_bytes[off5:off5 + 4], "little"))
                                        tk5 = to_u32(tbl_addr_5 + raw_o5) & ~1
                                        if not (tbl_end5 <= tk5 < fn_end and tk5 in addr_to_idx):
                                            ok5 = False
                                            break
                                        ti5 = addr_to_idx[tk5]
                                        if is_data[ti5]:
                                            ok5 = False
                                            break
                                        ts5.add(ti5)
                                    if ok5 and ts5:
                                        is_inline_jt[i] = True
                                        for j in range(i + 1, n):
                                            ja = instrs[j][0]
                                            if tbl_addr_5 <= ja < tbl_end5:
                                                is_data[j] = True
                                            elif ja >= tbl_end5:
                                                break
                                        clean5 = {t for t in ts5 if not is_data[t]}
                                        if len(clean5) == len(ts5) and clean5:
                                            resolved_targets[i] = clean5
                                            jt_guard_windows[i] = (min(guard_idx5, i - 3), i)
                                        else:
                                            malformed_indirect_jt[i] = True

    def collect_base_targets() -> set[int]:
        t_set = set()
        for idx_t in range(n):
            for t in direct_targets[idx_t]:
                t_set.add(t)
            t_set |= resolved_targets[idx_t]
        return t_set

    base_target_indices = collect_base_targets()
    # Immediate single-entry dominance enforcement on all 4 inline JT windows
    # (re-checked again after CFG lattice convergence against ALL indirect edges).
    for jt_i in list(jt_guard_windows.keys()):
        g_start, g_end = jt_guard_windows[jt_i]
        if any(k in base_target_indices for k in range(g_start + 1, g_end + 1)):
            resolved_targets[jt_i] = set()
            malformed_indirect_jt[jt_i] = True
            del jt_guard_windows[jt_i]
    base_target_indices = collect_base_targets()

    # Check if any instruction writes or calls lr (for Pass 1 constant barrier
    # and leaf-stub compatibility).
    fn_has_call_or_lr_touch = False
    for i, (_, ins_raw, ops, _, _, _) in enumerate(instrs):
        if is_data[i]:
            continue
        ins = strip_width(ins_raw)
        if RE_BL.match(ins) or RE_BLX.match(ins):
            fn_has_call_or_lr_touch = True
            break
        if "r14" in insn_written_regs(ins, ins_raw, ops, include_calls=False):
            fn_has_call_or_lr_touch = True
            break
        if (RE_PUSH.match(ins) or RE_STM_DEC.match(ins)) and "r14" in expand_reg_list(ops):
            fn_has_call_or_lr_touch = True
            break
        if RE_STR32.match(ins):
            mo = parse_mem_op(ops)
            if mo and "r14" in mo["pre_regs"]:
                fn_has_call_or_lr_touch = True
                break

    non_ret_ind_barrier = [
        (not is_data[i]) and is_non_ret_indirect_pc_for_barrier(
            strip_width(instrs[i][1]), instrs[i][1], instrs[i][2], fn_has_call_or_lr_touch
        )
        for i in range(n)
    ]
    has_indirect_pc = any(non_ret_ind_barrier)

    def get_external_call_sym(c_idx: int, c_addr: int, c_ops: str, c_size: int) -> str | None:
        if c_idx in local_bl_indices:
            return None
        sym_name = None
        rel = find_reloc(sec_reloc_map, c_addr, c_size)
        if rel is not None:
            sym_name, _ = parse_sym_expr(rel[1])
            if "@" in sym_name:
                sym_name = sym_name.split("@", 1)[0]
        else:
            msym = RE_CALL_SYM.search(c_ops)
            if msym:
                sym_name = msym.group(1).strip()
        return sym_name or None

    def is_external_noreturn_call(c_idx: int, c_addr: int, c_ops: str, c_size: int) -> bool:
        sym_name = get_external_call_sym(c_idx, c_addr, c_ops, c_size)
        if not sym_name or sym_name in confirmed_returning_syms:
            return False
        return sym_name in confirmed_noreturn_syms

    def build_static_succs(extra_succs: list | None = None, uncond_term_override: list | None = None) -> list[list[int]]:
        s_sets = [set() for _ in range(n)]
        for i, (addr_i, ins_raw_i, ops_i, _, sz_i, _) in enumerate(instrs):
            if is_data[i]:
                continue
            for t in direct_targets[i]:
                if not is_data[t]:
                    s_sets[i].add(t)
            for t in resolved_targets[i]:
                if not is_data[t]:
                    s_sets[i].add(t)
            if extra_succs is not None:
                for t in extra_succs[i]:
                    if not is_data[t]:
                        s_sets[i].add(t)
            if uncond_term_override is not None:
                u_term = uncond_term_override[i]
            else:
                ins_i = strip_width(ins_raw_i)
                u_term = False
                mbr = RE_BRANCH.match(ins_i)
                mbx = RE_BX.match(ins_i)
                mtb = RE_TB.match(ins_i)
                mrfe = RE_RFE.match(ins_i)
                mpop = RE_POP.match(ins_i)
                mldm = RE_LDM.match(ins_i)
                mbl = RE_BL.match(ins_i)
                mblx = RE_BLX.match(ins_i)
                if mbr and is_uncond(mbr.group(1)):
                    u_term = True
                elif mbx and is_uncond(mbx.group(2)):
                    u_term = True
                elif mtb and is_uncond(mtb.group(2)):
                    u_term = True
                elif mrfe and is_uncond(mrfe.group(1)):
                    u_term = True
                elif mpop and is_uncond(mpop.group(1)) and "r15" in expand_reg_list(ops_i):
                    u_term = True
                elif mldm and is_uncond(mldm.group(1)) and "r15" in expand_reg_list(ops_i):
                    u_term = True
                elif (mbl or (mblx and not RE_REG_ONLY.match(ops_i.strip()))):
                    cond_c = (mbl.group(1) if mbl else mblx.group(1)) or ""
                    if is_uncond(cond_c) and is_external_noreturn_call(i, addr_i, ops_i, sz_i):
                        u_term = True
                elif is_ldr_pc_sp_post_ret(ins_i, ops_i):
                    m_lp = RE_LDR32.match(ins_i)
                    if m_lp and is_uncond(m_lp.group(1)):
                        u_term = True
                else:
                    m_dst_i = RE_FIRST_REG.match(ops_i)
                    if m_dst_i and norm_reg(m_dst_i.group(1)) == "r15" and not is_pc_write_conditional(ins_i):
                        u_term = True
            if not u_term and i + 1 < n and not is_data[i + 1]:
                s_sets[i].add(i + 1)
        return [sorted(s_sets[i]) for i in range(n)]

    # -----------------------------------------------------------------------
    # Pass 0f: Parameterized ARM fp (r11) & Thumb/Thumb-2 r7 Frame-Pointer
    # verification with exact CFG Dominators (Item 6: shrink-wrapping support).
    # clean_fp_bases is STRICTLY equal to verified_fp_depths keys and gated by
    # idx_setup in dom[u]!
    # -----------------------------------------------------------------------
    def run_pass_0f(forbidden_targets: set[int], banned_fp_regs: set[str], cfg_succs: list):
        v_fp_restores = {}        # idx_restore -> (D_new, idx_term, fp_reg)
        v_fp_depths = {}          # fp_reg -> (D_setup - S)
        v_fp_setups = {}          # fp_reg -> idx_setup
        v_fp_ind_tail_terms = {}  # idx_term -> (tail_reg, fp_reg)
        v_fp_windows = []         # (fp_reg, idx_setup, idx_restore_start, idx_term)
        v_fp_adj_overrides = {}   # u_idx -> {fp_reg: adjusted_depth}
        dom_0f, _reach_0f = compute_dominators(n, cfg_succs, is_data, 0)

        for fp_reg in ("r11", "r7"):
            if fp_reg in banned_fp_regs:
                continue
            re_fp_sp_imm = RE_FP_SP_IMM_BY_REG[fp_reg]
            re_fp_sp_zero = RE_FP_SP_ZERO_BY_REG[fp_reg]
            re_mov_fp_sp = RE_MOV_FP_SP_BY_REG[fp_reg]
            re_sp_fp_imm = RE_SP_FP_IMM_BY_REG[fp_reg]
            re_mov_sp_fp = RE_MOV_SP_FP_BY_REG[fp_reg]
            re_fp_adj_imm = RE_FP_ADJ_IMM_BY_REG[fp_reg]

            fp_setup_info = None  # (idx_setup, D_setup, S)
            d_cur = 0
            lr_written_prefix = False
            for i, (_, ins_raw, ops, _, _, _) in enumerate(instrs):
                if is_data[i]:
                    break
                if i >= 1 and i in forbidden_targets:
                    break
                ins = strip_width(ins_raw)
                madd_fp = RE_ADD.match(ins)
                msub_fp = RE_SUB.match(ins)
                mmov_fp = RE_MOV.match(ins)
                s_val = None
                if madd_fp and is_uncond(alu_cond(madd_fp)):
                    m_f = re_fp_sp_imm.match(ops)
                    if m_f:
                        s_val = int(m_f.group(1), 0)
                elif msub_fp and is_uncond(alu_cond(msub_fp)) and re_fp_sp_zero.match(ops):
                    s_val = 0
                elif mmov_fp and mmov_fp.group(1) == "mov" and is_uncond(alu_cond(mmov_fp)) and re_mov_fp_sp.match(ops):
                    s_val = 0
                if s_val is not None:
                    if 0 <= s_val <= d_cur:
                        fp_setup_info = (i, d_cur, s_val)
                    break

                # Item 6: Allow conditional forward early-exit branches ONLY in the
                # d_cur == 0 prefix (before any stack push/allocation). Once d_cur > 0,
                # strictly forbid all branches/calls/indirect jumps until idx_setup.
                if d_cur == 0:
                    mbr_p = RE_BRANCH.match(ins)
                    if mbr_p and not is_uncond(mbr_p.group(1)) and all(t > i for t in direct_targets[i]):
                        continue
                    if RE_CBZ.match(ins) and all(t > i for t in direct_targets[i]):
                        continue
                    mbx_p = RE_BX.match(ins)
                    if (
                        mbx_p and mbx_p.group(1) == "bx"
                        and not is_uncond(mbx_p.group(2))
                        and norm_reg(ops.strip()) == "r14"
                        and not lr_written_prefix
                    ):
                        continue

                if (
                    non_ret_ind_barrier[i]
                    or RE_BRANCH.match(ins) or RE_CBZ.match(ins)
                    or RE_BL.match(ins) or RE_BLX.match(ins) or RE_SVC.match(ins)
                    or RE_BX.match(ins) or RE_TB.match(ins) or RE_RFE.match(ins)
                    or insn_writes_reg(ins, ins_raw, ops, fp_reg)
                    or is_ldr_pc_sp_post_ret(ins, ops)
                ):
                    break

                if insn_writes_reg(ins, ins_raw, ops, "r14"):
                    lr_written_prefix = True

                bad_entry_sp = False
                m_pre = RE_SP_PRE_WB.search(ops)
                if m_pre:
                    off_g = m_pre.group(1)
                    m_im = RE_PURE_IMM.match(off_g.strip()) if off_g is not None else None
                    if not m_im or not is_mem_unconditional(ins):
                        bad_entry_sp = True
                    else:
                        d_cur += -int(m_im.group(1), 0)
                m_post = RE_SP_POST_WB.search(ops)
                if m_post:
                    m_im = RE_PURE_IMM.match(m_post.group(1).strip())
                    if not m_im or not is_mem_unconditional(ins):
                        bad_entry_sp = True
                    else:
                        d_cur += -int(m_im.group(1), 0)
                if bad_entry_sp or d_cur < 0:
                    break

                mpush = RE_PUSH.match(ins)
                mvpush = RE_VPUSH.match(ins)
                if mpush or mvpush:
                    cond_g = mpush.group(1) if mpush else mvpush.group(1)
                    if not is_uncond(cond_g):
                        break
                    d_cur += count_reg_bytes(ins, ops)
                    continue
                mpop = RE_POP.match(ins)
                mldm = RE_LDM.match(ins)
                if mpop or mldm:
                    regs = expand_reg_list(ops)
                    if "r15" in regs or "r13" in regs:
                        break
                    if mpop:
                        if not is_uncond(mpop.group(1)):
                            break
                        d_cur -= count_reg_bytes(ins, ops)
                    elif RE_SP_BANG.match(ops):
                        if not is_uncond(mldm.group(1)):
                            break
                        if RE_LDM_DEC.match(ins):
                            d_cur += count_reg_bytes(ins, ops)
                        else:
                            d_cur -= count_reg_bytes(ins, ops)
                    if d_cur < 0:
                        break
                    continue
                mvpop = RE_VPOP.match(ins)
                mvldm = RE_VLDM.match(ins)
                if mvpop or mvldm:
                    if mvpop:
                        if not is_uncond(mvpop.group(1)):
                            break
                        d_cur -= count_reg_bytes(ins, ops)
                    elif RE_SP_BANG.match(ops):
                        if not is_uncond(mvldm.group(1)):
                            break
                        if RE_VLDM_DEC.match(ins):
                            d_cur += count_reg_bytes(ins, ops)
                        else:
                            d_cur -= count_reg_bytes(ins, ops)
                    if d_cur < 0:
                        break
                    continue
                if RE_SP_BANG.match(ops):
                    m_sd = RE_STM_DEC.match(ins)
                    m_vsd = RE_VSTM_DEC.match(ins)
                    m_srs = RE_SRS_DEC.match(ins)
                    if m_sd and is_uncond(m_sd.group(1)):
                        d_cur += count_reg_bytes(ins, ops)
                        continue
                    if m_vsd and is_uncond(m_vsd.group(1)):
                        d_cur += count_reg_bytes(ins, ops)
                        continue
                    if m_srs and is_uncond(m_srs.group(1)):
                        d_cur += 8
                        continue
                    break

                m_dst = RE_FIRST_REG.match(ops)
                dst_r = norm_reg(m_dst.group(1)) if m_dst else None
                if dst_r == "r15":
                    break
                if dst_r == "r13":
                    ms = RE_SUB.match(ins)
                    ma = RE_ADD.match(ins)
                    if ms and is_uncond(alu_cond(ms)):
                        m_im = RE_SUB_SP_IMM.match(ops)
                        m_ng = RE_SUB_SP_NEG_IMM.match(ops)
                        if m_im:
                            d_cur += int(m_im.group(1), 0)
                            continue
                        if m_ng:
                            d_cur -= int(m_ng.group(1), 0)
                            if d_cur < 0:
                                break
                            continue
                    elif ma and is_uncond(alu_cond(ma)):
                        m_im = RE_ADD_SP_IMM.match(ops)
                        m_ng = RE_ADD_SP_NEG_IMM.match(ops)
                        if m_im:
                            d_cur -= int(m_im.group(1), 0)
                            if d_cur < 0:
                                break
                            continue
                        if m_ng:
                            d_cur += int(m_ng.group(1), 0)
                            continue
                    break
                w_set = insn_written_regs(ins, ins_raw, ops, include_calls=False)
                if "r13" in w_set or "r15" in w_set:
                    break

            if fp_setup_info is None:
                continue

            idx_setup, d_setup, s_setup = fp_setup_info
            cand_restores = {}
            cand_ind_tails = {}
            cand_windows = []
            cand_adj_overrides = {}
            allowed_fp_write_indices = set()

            # Allow standalone unconditional terminal pop/ldmia {..., fp_reg, pc}
            # ONLY when dominated by idx_setup.
            for k_pop in range(idx_setup + 1, n):
                if is_data[k_pop]:
                    continue
                if ((dom_0f[k_pop] >> idx_setup) & 1) == 0:
                    continue
                ki = strip_width(instrs[k_pop][1])
                kops = instrs[k_pop][2]
                mp = RE_POP.match(ki)
                ml = RE_LDM.match(ki)
                if (mp and is_uncond(mp.group(1))) or (
                    ml and is_uncond(ml.group(1)) and not RE_LDM_DEC.match(ki) and RE_SP_BANG.match(kops)
                ):
                    rset = set(expand_reg_list(kops))
                    if "r15" in rset and fp_reg in rset and "r13" not in rset:
                        allowed_fp_write_indices.add(k_pop)

            for idx in range(idx_setup + 1, n):
                if is_data[idx]:
                    continue
                ins = strip_width(instrs[idx][1])
                ops = instrs[idx][2]
                m_dst = RE_FIRST_REG.match(ops)
                if not m_dst or norm_reg(m_dst.group(1)) != "r13":
                    continue
                idx_restore_start = idx
                fp_adj_indices = set()
                fp_adj_deltas = {}
                d_new = None
                ms = RE_SUB.match(ins)
                ma = RE_ADD.match(ins)
                mm = RE_MOV.match(ins)
                if ms and is_uncond(alu_cond(ms)):
                    m_fp = re_sp_fp_imm.match(ops)
                    if m_fp:
                        d_new = d_setup - s_setup + int(m_fp.group(1), 0)
                elif ma and is_uncond(alu_cond(ma)):
                    m_fp = re_sp_fp_imm.match(ops)
                    if m_fp and int(m_fp.group(1), 0) == 0:
                        d_new = d_setup - s_setup
                elif mm and mm.group(1) == "mov" and is_uncond(alu_cond(mm)) and re_mov_sp_fp.match(ops):
                    m_total = 0
                    p = idx - 1
                    steps_back = 0
                    while p > idx_setup and steps_back < 128:
                        steps_back += 1
                        if (p + 1) in forbidden_targets:
                            break
                        if is_data[p] or non_ret_ind_barrier[p]:
                            break
                        p_raw, p_ops = instrs[p][1], instrs[p][2]
                        pi = strip_width(p_raw)
                        if (
                            RE_BRANCH.match(pi) or RE_CBZ.match(pi) or RE_BL.match(pi)
                            or RE_BLX.match(pi) or RE_BX.match(pi) or RE_TB.match(pi)
                            or RE_RFE.match(pi) or RE_SVC.match(pi)
                        ):
                            break
                        p_add = RE_ADD.match(pi)
                        p_sub = RE_SUB.match(pi)
                        if p_add and is_uncond(alu_cond(p_add)) and re_fp_adj_imm.match(p_ops):
                            dm = int(re_fp_adj_imm.match(p_ops).group(1), 0)
                            m_total += dm
                            fp_adj_indices.add(p)
                            fp_adj_deltas[p] = dm
                            idx_restore_start = p
                            p -= 1
                            continue
                        if p_sub and is_uncond(alu_cond(p_sub)) and re_fp_adj_imm.match(p_ops):
                            dm = -int(re_fp_adj_imm.match(p_ops).group(1), 0)
                            m_total += dm
                            fp_adj_indices.add(p)
                            fp_adj_deltas[p] = dm
                            idx_restore_start = p
                            p -= 1
                            continue
                        p_written = insn_written_regs(pi, p_raw, p_ops, include_calls=True)
                        if "r13" in p_written or "r15" in p_written or fp_reg in p_written:
                            break
                        p -= 1
                    d_new = d_setup - s_setup - m_total

                if d_new is None or not (0 <= d_new < MAX_STACK_BYTES):
                    continue

                # Item 6: Strict CFG Dominator proof idx_setup in dom[idx_restore_start]!
                if ((dom_0f[idx_restore_start] >> idx_setup) & 1) == 0:
                    continue

                # Linear unconditional terminal epilogue (idx + 1 .. idx_term) with E_free == D_new.
                e_free = 0
                idx_term = None
                ind_tail_reg = None
                for k in range(idx + 1, min(n, idx + 17)):
                    if is_data[k]:
                        break
                    _, nins_raw, nops, _, _, _ = instrs[k]
                    ni = strip_width(nins_raw)
                    if ni in ("nop", "nopal"):
                        continue
                    mvpop = RE_VPOP.match(ni)
                    if mvpop and is_uncond(mvpop.group(1)):
                        e_free += count_reg_bytes(ni, nops)
                        continue
                    mvldm = RE_VLDM.match(ni)
                    if mvldm and is_uncond(mvldm.group(1)) and not RE_VLDM_DEC.match(ni) and RE_SP_BANG.match(nops):
                        e_free += count_reg_bytes(ni, nops)
                        continue
                    mpop = RE_POP.match(ni)
                    if mpop and is_uncond(mpop.group(1)):
                        regs = set(expand_reg_list(nops))
                        if "r13" in regs:
                            break
                        e_free += count_reg_bytes(ni, nops)
                        if "r15" in regs:
                            idx_term = k
                            break
                        continue
                    mldm = RE_LDM.match(ni)
                    if mldm and is_uncond(mldm.group(1)) and not RE_LDM_DEC.match(ni) and RE_SP_BANG.match(nops):
                        regs = set(expand_reg_list(nops))
                        if "r13" in regs:
                            break
                        e_free += count_reg_bytes(ni, nops)
                        if "r15" in regs:
                            idx_term = k
                            break
                        continue
                    mldr = RE_LDR32.match(ni)
                    if mldr and is_uncond(mldr.group(1)):
                        m_lp = RE_LDR_SP_POST_POS.match(nops)
                        if m_lp:
                            dst_r = norm_reg(m_lp.group(1))
                            if dst_r == "r13":
                                break
                            e_free += int(m_lp.group(2), 0)
                            if dst_r == "r15":
                                idx_term = k
                                break
                            continue
                    madd_e = RE_ADD.match(ni)
                    if madd_e and is_uncond(alu_cond(madd_e)):
                        m_ai = RE_ADD_SP_IMM.match(nops)
                        if m_ai:
                            e_free += int(m_ai.group(1), 0)
                            continue
                    mbx_e = RE_BX.match(ni)
                    if mbx_e and mbx_e.group(1) == "bx" and is_uncond(mbx_e.group(2)):
                        treg = norm_reg(nops.strip())
                        if treg == "r14":
                            idx_term = k
                            break
                        if treg not in ("r13", "r15") and e_free == d_new:
                            idx_term = k
                            ind_tail_reg = treg
                            break
                    mmov_e = RE_MOV.match(ni)
                    if mmov_e and mmov_e.group(1) == "mov" and is_uncond(alu_cond(mmov_e)):
                        m_mpr = RE_MOV_PC_REG.match(nops)
                        if m_mpr:
                            treg = norm_reg(m_mpr.group(1))
                            if treg == "r14":
                                idx_term = k
                                break
                            if treg not in ("r13", "r15") and e_free == d_new:
                                idx_term = k
                                ind_tail_reg = treg
                                break
                    mbr_e = RE_BRANCH.match(ni)
                    if mbr_e and is_uncond(mbr_e.group(1)) and not direct_targets[k]:
                        idx_term = k
                        break
                    break

                if idx_term is None or e_free != d_new:
                    continue
                if any(k in forbidden_targets for k in range(idx_restore_start + 1, idx_term + 1)):
                    continue
                if fp_adj_indices:
                    bad_fp_window = False
                    for w_i in range(idx_restore_start + 1, idx_term + 1):
                        if is_data[w_i]:
                            continue
                        w_raw, w_ops = instrs[w_i][1], instrs[w_i][2]
                        wi = strip_width(w_raw)
                        w_mo = parse_mem_op(w_ops)
                        if (RE_STORE.match(wi) or RE_STREX.match(wi) or RE_VST_N.match(wi)) and w_mo is not None and w_mo["base"] == fp_reg:
                            bad_fp_window = True
                            break
                        if RE_STM_DEC.match(wi) or RE_STM_INC.match(wi) or RE_VSTM_DEC.match(wi) or RE_VSTM_INC.match(wi):
                            mfr_w = RE_FIRST_REG.match(w_ops)
                            if mfr_w and norm_reg(mfr_w.group(1)) == fp_reg:
                                bad_fp_window = True
                                break
                        if (RE_LDR32.match(wi) or RE_LDRD_EXD.match(w_raw.lower())) and w_mo is not None and w_mo["base"] == fp_reg:
                            if "r14" in insn_written_regs(wi, w_raw, w_ops, include_calls=False):
                                bad_fp_window = True
                                break
                        if RE_LDM.match(wi):
                            mfr_w = RE_FIRST_REG.match(w_ops)
                            if mfr_w and norm_reg(mfr_w.group(1)) == fp_reg and "r14" in expand_reg_list(w_ops):
                                bad_fp_window = True
                                break
                    if bad_fp_window:
                        continue
                    cur_fp_d = d_setup - s_setup
                    for w_i in range(idx_restore_start, idx_term + 1):
                        if w_i > idx_restore_start:
                            cand_adj_overrides.setdefault(w_i, {})[fp_reg] = cur_fp_d
                        if w_i in fp_adj_deltas:
                            cur_fp_d -= fp_adj_deltas[w_i]
                cand_restores[idx] = (d_new, idx_term, fp_reg)
                if ind_tail_reg is not None:
                    cand_ind_tails[idx_term] = (ind_tail_reg, fp_reg)
                cand_windows.append((fp_reg, idx_setup, idx_restore_start, idx_term))
                allowed_fp_write_indices.update(fp_adj_indices)
                for w_i in range(idx + 1, idx_term + 1):
                    allowed_fp_write_indices.add(w_i)

            # Zero-exemption FP tamper scan across the entire function.
            fp_clobbered = False
            for j in range(n):
                if is_data[j] or j == idx_setup or j in allowed_fp_write_indices:
                    continue
                ji = strip_width(instrs[j][1])
                if insn_writes_reg(ji, instrs[j][1], instrs[j][2], fp_reg):
                    fp_clobbered = True
                    break
            if not fp_clobbered:
                v_fp_depths[fp_reg] = d_setup - s_setup
                v_fp_setups[fp_reg] = idx_setup
                if cand_restores:
                    v_fp_restores.update(cand_restores)
                    v_fp_ind_tail_terms.update(cand_ind_tails)
                    v_fp_windows.extend(cand_windows)
                    for w_i, ov_map in cand_adj_overrides.items():
                        v_fp_adj_overrides.setdefault(w_i, {}).update(ov_map)

        return v_fp_restores, v_fp_depths, v_fp_setups, v_fp_ind_tail_terms, v_fp_windows, v_fp_adj_overrides, dom_0f

    banned_fp_regs = set()
    static_succs_0f = build_static_succs()
    (
        valid_fp_restores,
        verified_fp_depths,
        verified_fp_setups,
        fp_ind_tail_terms,
        fp_epilogue_windows,
        fp_adj_overrides,
        cur_dom_masks,
    ) = run_pass_0f(base_target_indices, banned_fp_regs, static_succs_0f)

    # -----------------------------------------------------------------------
    # Pass 1: Instruction-level stack effect & dynamic SP audit.
    # -----------------------------------------------------------------------
    alloc_bytes = [0] * n
    free_bytes = [0] * n
    fp_restore_depth = [None] * n
    is_uncond_term = [False] * n
    is_call = [False] * n
    is_noreturn_call = [False] * n
    is_stack_pop_ret = [False] * n
    is_lr_jump = [False] * n
    non_lr_reg_jump = [None] * n    # (reg, is_cond)
    non_inline_ldr_pc = [None] * n  # (parsed_mem_op, is_cond)
    reg_blx_target = [None] * n     # (reg, is_cond)
    other_indirect_pc = [False] * n

    base_branch_addrs = {instrs[t][0] for t in base_target_indices}
    reg_vals = {}
    prev_uncond_jump = False

    for idx, (addr, ins_raw, ops, comment, insn_size, _) in enumerate(instrs):
        if addr in base_branch_addrs or prev_uncond_jump or has_indirect_pc:
            reg_vals.clear()
            prev_uncond_jump = False

        ins = strip_width(ins_raw)

        if is_data[idx]:
            is_uncond_term[idx] = True
            reg_vals.clear()
            prev_uncond_jump = True
            continue

        # 1. Pre-indexed [sp, ...]! and post-indexed [sp], ... writeback audit
        m_sp_pre = RE_SP_PRE_WB.search(ops)
        if m_sp_pre:
            off_group = m_sp_pre.group(1)
            if off_group is None:
                raise SystemExit(
                    f"ERROR: Dynamic stack writeback in {fn_id}: {ins_raw} {ops}"
                )
            m_imm = RE_PURE_IMM.match(off_group.strip())
            if not m_imm:
                raise SystemExit(
                    f"ERROR: Dynamic stack writeback in {fn_id}: {ins_raw} {ops}"
                )
            off_val = int(m_imm.group(1), 0)
            if off_val < 0:
                alloc_bytes[idx] += -off_val
            elif off_val > 0 and is_mem_unconditional(ins):
                free_bytes[idx] += off_val
        m_sp_post = RE_SP_POST_WB.search(ops)
        if m_sp_post:
            off_str = m_sp_post.group(1).strip()
            m_imm = RE_PURE_IMM.match(off_str)
            if not m_imm:
                raise SystemExit(
                    f"ERROR: Dynamic stack writeback in {fn_id}: {ins_raw} {ops}"
                )
            off_val = int(m_imm.group(1), 0)
            if off_val < 0:
                alloc_bytes[idx] += -off_val
            elif off_val > 0 and is_mem_unconditional(ins):
                free_bytes[idx] += off_val

        # 2. Stack push / store-multiple / srs to sp!
        if RE_PUSH.match(ins) or RE_VPUSH.match(ins):
            alloc_bytes[idx] += count_reg_bytes(ins, ops)
            continue
        has_sp_bang = bool(RE_SP_BANG.match(ops))
        if has_sp_bang:
            if RE_STM_DEC.match(ins) or RE_VSTM_DEC.match(ins):
                alloc_bytes[idx] += count_reg_bytes(ins, ops)
                continue
            if RE_SRS_DEC.match(ins):
                alloc_bytes[idx] += 8
                continue
            if RE_STM_INC.match(ins) or RE_VSTM_INC.match(ins) or RE_SRS_INC.match(ins):
                continue

        # 3. Stack pop / load-multiple (any base)
        mpop = RE_POP.match(ins)
        mldm = RE_LDM.match(ins)
        if mpop or mldm:
            uncond_pop = is_uncond(mpop.group(1)) if mpop else is_uncond(mldm.group(1))
            if mpop:
                if uncond_pop:
                    free_bytes[idx] += count_reg_bytes(ins, ops)
            elif has_sp_bang:
                if RE_LDM_DEC.match(ins):
                    alloc_bytes[idx] += count_reg_bytes(ins, ops)
                elif uncond_pop:
                    free_bytes[idx] += count_reg_bytes(ins, ops)
            regs = expand_reg_list(ops)
            if "r13" in regs:
                raise SystemExit(
                    f"ERROR: Dynamic stack pointer load in {fn_id}: {ins_raw} {ops}"
                )
            for r in regs:
                reg_vals.pop(r, None)
            if mldm and "!" in ops.split(",", 1)[0]:
                mfr = RE_FIRST_REG.match(ops)
                if mfr:
                    reg_vals.pop(norm_reg(mfr.group(1)), None)
            if "r15" in regs:
                reg_vals.clear()
                if uncond_pop:
                    is_uncond_term[idx] = True
                    prev_uncond_jump = True
                if mpop or (has_sp_bang and not RE_LDM_DEC.match(ins)):
                    is_stack_pop_ret[idx] = True
                else:
                    other_indirect_pc[idx] = True
            continue
        mvpop = RE_VPOP.match(ins)
        mvldm = RE_VLDM.match(ins)
        if mvpop or mvldm:
            uncond_vpop = is_uncond(mvpop.group(1)) if mvpop else is_uncond(mvldm.group(1))
            if mvpop:
                if uncond_vpop:
                    free_bytes[idx] += count_reg_bytes(ins, ops)
            elif has_sp_bang:
                if RE_VLDM_DEC.match(ins):
                    alloc_bytes[idx] += count_reg_bytes(ins, ops)
                elif uncond_vpop:
                    free_bytes[idx] += count_reg_bytes(ins, ops)
            if "!" in ops.split(",", 1)[0]:
                mfr = RE_FIRST_REG.match(ops)
                if mfr:
                    reg_vals.pop(norm_reg(mfr.group(1)), None)
            continue
        if has_sp_bang:
            raise SystemExit(
                f"ERROR: Unsupported stack writeback in {fn_id}: {ins_raw} {ops}"
            )

        # 4. Calls & syscalls
        mbl = RE_BL.match(ins)
        mblx = RE_BLX.match(ins)
        if mbl or mblx or RE_SVC.match(ins):
            is_call[idx] = True
            if mblx and RE_REG_ONLY.match(ops.strip()):
                reg_blx_target[idx] = (norm_reg(ops.strip()), not is_uncond(mblx.group(1)))
            elif mbl or mblx:
                cond_c = (mbl.group(1) if mbl else mblx.group(1)) or ""
                if is_external_noreturn_call(idx, addr, ops, insn_size):
                    is_noreturn_call[idx] = True
                    if is_uncond(cond_c):
                        is_uncond_term[idx] = True
                        reg_vals.clear()
                        prev_uncond_jump = True
                        continue
            for r in CALL_CLOBBER:
                reg_vals.pop(r, None)
            continue

        # 5. Branches, table branches & pure read-only whitelist
        mbr = RE_BRANCH.match(ins)
        if mbr:
            if is_uncond(mbr.group(1)):
                is_uncond_term[idx] = True
                reg_vals.clear()
                prev_uncond_jump = True
            continue
        mbx = RE_BX.match(ins)
        if mbx:
            reg_vals.clear()
            cond_bx = mbx.group(2) or ""
            if is_uncond(cond_bx):
                is_uncond_term[idx] = True
                prev_uncond_jump = True
            if mbx.group(1) != "bx":
                other_indirect_pc[idx] = True
            else:
                treg = norm_reg(ops.strip())
                if treg == "r14":
                    is_lr_jump[idx] = True
                elif not is_inline_jt[idx]:
                    non_lr_reg_jump[idx] = (treg, not is_uncond(cond_bx))
            continue
        mtb = RE_TB.match(ins)
        if mtb:
            reg_vals.clear()
            if is_uncond(mtb.group(2)):
                is_uncond_term[idx] = True
                prev_uncond_jump = True
            continue
        mrfe = RE_RFE.match(ins)
        if mrfe:
            reg_vals.clear()
            other_indirect_pc[idx] = True
            if is_uncond(mrfe.group(1)):
                is_uncond_term[idx] = True
                prev_uncond_jump = True
            continue
        if RE_CBZ.match(ins) or RE_NO_WRITE.match(ins):
            continue

        # 6. Pure stores & non-GP-writing coprocessor/NEON instructions
        if (
            RE_STORE.match(ins) or RE_MCR.match(ins) or RE_MCRR.match(ins)
            or RE_MSR.match(ins) or RE_LDC_STC.match(ins) or RE_VLD_VST_N.match(ins)
        ):
            for r in RE_WB_PRE.findall(ops):
                reg_vals.pop(norm_reg(r), None)
            for r in RE_WB_POST.findall(ops):
                reg_vals.pop(norm_reg(r), None)
            if (ins.startswith("stm") or ins.startswith("vstm")) and "!" in ops.split(",", 1)[0]:
                mfr = RE_FIRST_REG.match(ops)
                if mfr:
                    reg_vals.pop(norm_reg(mfr.group(1)), None)
            continue

        # 7. Instructions writing directly to sp (r13) or pc (r15)
        m_dst = RE_FIRST_REG.match(ops)
        dst_reg = norm_reg(m_dst.group(1)) if m_dst else None

        if dst_reg == "r13":
            msub = RE_SUB.match(ins)
            if msub:
                m_imm = RE_SUB_SP_IMM.match(ops)
                if m_imm:
                    alloc_bytes[idx] += int(m_imm.group(1), 0)
                    continue
                m_neg = RE_SUB_SP_NEG_IMM.match(ops)
                if m_neg:
                    if is_uncond(alu_cond(msub)):
                        free_bytes[idx] += int(m_neg.group(1), 0)
                    continue
                m_reg = RE_SUB_SP_REG.match(ops)
                if m_reg:
                    rsrc = norm_reg(m_reg.group(1))
                    if not has_indirect_pc and rsrc in reg_vals and to_s32(reg_vals[rsrc]) > 0:
                        alloc_bytes[idx] += to_s32(reg_vals[rsrc])
                        continue
                    raise SystemExit(
                        f"ERROR: Dynamic stack allocation (VLA/alloca) in {fn_id}: {ins_raw} {ops}"
                    )
                if idx in valid_fp_restores:
                    fp_restore_depth[idx] = valid_fp_restores[idx][0]
                    continue
                raise SystemExit(
                    f"ERROR: Dynamic stack allocation in {fn_id}: {ins_raw} {ops}"
                )

            madd = RE_ADD.match(ins)
            if madd:
                m_imm = RE_ADD_SP_IMM.match(ops)
                if m_imm:
                    if is_uncond(alu_cond(madd)):
                        free_bytes[idx] += int(m_imm.group(1), 0)
                    continue
                m_neg = RE_ADD_SP_NEG_IMM.match(ops)
                if m_neg:
                    alloc_bytes[idx] += int(m_neg.group(1), 0)
                    continue
                m_reg = RE_ADD_SP_REG.match(ops)
                if m_reg:
                    rsrc = norm_reg(m_reg.group(1))
                    if not has_indirect_pc and rsrc in reg_vals:
                        sval = to_s32(reg_vals[rsrc])
                        if sval < 0:
                            alloc_bytes[idx] += -sval
                        elif sval > 0 and is_uncond(alu_cond(madd)):
                            free_bytes[idx] += sval
                        continue
                    raise SystemExit(
                        f"ERROR: Dynamic stack adjustment in {fn_id}: {ins_raw} {ops}"
                    )
                if idx in valid_fp_restores:
                    fp_restore_depth[idx] = valid_fp_restores[idx][0]
                    continue
                raise SystemExit(
                    f"ERROR: Dynamic stack adjustment in {fn_id}: {ins_raw} {ops}"
                )

            mmov = RE_MOV.match(ins)
            if (
                mmov
                and mmov.group(1) == "mov"
                and is_uncond(alu_cond(mmov))
                and RE_MOV_SP_FP_OR_R7.match(ops)
                and idx in valid_fp_restores
            ):
                fp_restore_depth[idx] = valid_fp_restores[idx][0]
                continue

            raise SystemExit(
                f"ERROR: Dynamic stack pointer modification in {fn_id}: {ins_raw} {ops}"
            )

        if dst_reg == "r15":
            reg_vals.clear()
            if is_ldr_pc_sp_post_ret(ins, ops):
                m_lp = RE_LDR32.match(ins)
                if is_uncond(m_lp.group(1)):
                    is_uncond_term[idx] = True
                    prev_uncond_jump = True
                is_stack_pop_ret[idx] = True
                continue
            uncond_pc = not is_pc_write_conditional(ins)
            if uncond_pc:
                is_uncond_term[idx] = True
                prev_uncond_jump = True
            mmov = RE_MOV.match(ins)
            mldr = RE_LDR32.match(ins)
            if mmov and mmov.group(1) == "mov" and RE_MOV_PC_REG.match(ops):
                treg = norm_reg(RE_MOV_PC_REG.match(ops).group(1))
                if treg == "r14":
                    is_lr_jump[idx] = True
                else:
                    non_lr_reg_jump[idx] = (treg, not uncond_pc)
            elif mldr and not is_inline_jt[idx] and not is_ldr_pc_sp_post_nonpos(ins, ops):
                mo = parse_mem_op(ops)
                if mo and mo["base"] not in ("r13", "r15"):
                    non_inline_ldr_pc[idx] = (mo, not uncond_pc)
                else:
                    other_indirect_pc[idx] = True
            elif not is_inline_jt[idx]:
                other_indirect_pc[idx] = True
            continue

        # 8. Pure-constant construction whitelist (disabled when has_indirect_pc)
        if not has_indirect_pc and not has_reloc(sec_relocs, addr, insn_size):
            mmov = RE_MOV.match(ins)
            if mmov and is_uncond(alu_cond(mmov)):
                op_kind = mmov.group(1)
                m_mi = RE_MOV_IMM.match(ops)
                if m_mi:
                    rd = norm_reg(m_mi.group(1))
                    imm = int(m_mi.group(2), 0)
                    if op_kind in ("mov", "movw"):
                        reg_vals[rd] = to_u32(imm)
                    elif op_kind == "movt":
                        if rd in reg_vals:
                            reg_vals[rd] = (reg_vals[rd] & 0xFFFF) | ((imm & 0xFFFF) << 16)
                        else:
                            reg_vals.pop(rd, None)
                    continue

            mmvn = RE_MVN.match(ins)
            if mmvn and is_uncond(alu_cond(mmvn)):
                m_mi = RE_MOV_IMM.match(ops)
                if m_mi:
                    rd = norm_reg(m_mi.group(1))
                    reg_vals[rd] = to_u32(~int(m_mi.group(2), 0))
                    continue

            morr = RE_ORR.match(ins)
            madd = RE_ADD.match(ins)
            msub = RE_SUB.match(ins)
            if (morr and is_uncond(alu_cond(morr))) or (madd and is_uncond(alu_cond(madd))) or (msub and is_uncond(alu_cond(msub))):
                m_ai = RE_ALU_IMM.match(ops)
                if m_ai:
                    rd = norm_reg(m_ai.group(1))
                    rn = norm_reg(m_ai.group(2))
                    imm = int(m_ai.group(3), 0)
                    src = reg_vals.get(rn)
                    if src is not None:
                        if morr:
                            reg_vals[rd] = to_u32(src | imm)
                        elif madd:
                            reg_vals[rd] = to_u32(src + imm)
                        else:
                            reg_vals[rd] = to_u32(src - imm)
                    else:
                        reg_vals.pop(rd, None)
                    continue

            mldr32 = RE_LDR32.match(ins)
            if mldr32 and is_uncond(mldr32.group(1)):
                m_lpc = RE_LDR_PC.match(ops)
                if m_lpc:
                    rd = norm_reg(m_lpc.group(1))
                    mc = re.match(r"^\(?(?:0x)?([0-9a-fA-F]+)\b", comment)
                    if mc:
                        taddr = int(mc.group(1), 16)
                        if (sec, taddr) in literal_words:
                            reg_vals[rd] = literal_words[(sec, taddr)]
                            continue
                    reg_vals.pop(rd, None)
                    continue

        # 9. Conservative whitelist invalidation catch-all
        pre_mem = ops.split("[", 1)[0]
        pre_regs = [norm_reg(r) for r in RE_GP_REG.findall(pre_mem)]

        if RE_STREX.match(ins):
            if pre_regs:
                rd_ex = pre_regs[0]
                if rd_ex == "r13":
                    raise SystemExit(
                        f"ERROR: Dynamic stack pointer write in {fn_id}: {ins_raw} {ops}"
                    )
                if rd_ex == "r15":
                    reg_vals.clear()
                    other_indirect_pc[idx] = True
                    if is_uncond(RE_STREX.match(ins).group(1)):
                        is_uncond_term[idx] = True
                        prev_uncond_jump = True
                reg_vals.pop(rd_ex, None)
            continue

        if RE_LDRD_EXD.match(ins_raw.lower()):
            dst_pair = ldrd_dst_regs(pre_regs)
            if "r13" in dst_pair:
                raise SystemExit(
                    f"ERROR: Dynamic stack pointer write in {fn_id}: {ins_raw} {ops}"
                )
            if "r15" in dst_pair:
                reg_vals.clear()
                other_indirect_pc[idx] = True
                if is_mem_unconditional(ins):
                    is_uncond_term[idx] = True
                    prev_uncond_jump = True
            for r in dst_pair:
                reg_vals.pop(r, None)
            for r in RE_WB_PRE.findall(ops):
                reg_vals.pop(norm_reg(r), None)
            for r in RE_WB_POST.findall(ops):
                reg_vals.pop(norm_reg(r), None)
            continue
        elif RE_TWO_DST.match(ins):
            if "r13" in pre_regs[:2]:
                raise SystemExit(
                    f"ERROR: Dynamic stack pointer write in {fn_id}: {ins_raw} {ops}"
                )
            if "r15" in pre_regs[:2]:
                reg_vals.clear()
                other_indirect_pc[idx] = True
                if is_uncond(alu_cond(RE_TWO_DST.match(ins))):
                    is_uncond_term[idx] = True
                    prev_uncond_jump = True
        elif RE_MRRC.match(ins):
            if "r13" in pre_regs:
                raise SystemExit(
                    f"ERROR: Dynamic stack pointer write in {fn_id}: {ins_raw} {ops}"
                )
            if "r15" in pre_regs:
                reg_vals.clear()
                other_indirect_pc[idx] = True
                if is_uncond(RE_MRRC.match(ins).group(1)):
                    is_uncond_term[idx] = True
                    prev_uncond_jump = True
        elif RE_MRC.match(ins) or RE_VMRS.match(ins):
            if "r13" in pre_regs[:1]:
                raise SystemExit(
                    f"ERROR: Dynamic stack pointer write in {fn_id}: {ins_raw} {ops}"
                )
            if "r15" in pre_regs[:1]:
                reg_vals.clear()
                other_indirect_pc[idx] = True
                mc_m = RE_MRC.match(ins) or RE_VMRS.match(ins)
                if is_uncond(mc_m.group(1)):
                    is_uncond_term[idx] = True
                    prev_uncond_jump = True
        elif RE_VMOV.match(ins) and m_dst:
            if "r13" in pre_regs:
                raise SystemExit(
                    f"ERROR: Dynamic stack pointer write in {fn_id}: {ins_raw} {ops}"
                )
            if "r15" in pre_regs:
                reg_vals.clear()
                other_indirect_pc[idx] = True
                is_uncond_term[idx] = True
                prev_uncond_jump = True

        for r in pre_regs:
            reg_vals.pop(r, None)
        for r in RE_WB_PRE.findall(ops):
            reg_vals.pop(norm_reg(r), None)
        for r in RE_WB_POST.findall(ops):
            reg_vals.pop(norm_reg(r), None)

    # -----------------------------------------------------------------------
    # Post-Pass-1 Item 7: GCC (.comment) shrink-wrapped noreturn cold-stub
    # detection (revoked if Pass 2A discovers any fn_addr_taken_targets).
    # -----------------------------------------------------------------------
    gcc_shrinkwrap_noreturn = set()
    if is_gcc_compiled:
        def _is_lr_save_insn(k_i: int) -> bool:
            _, k_raw, k_ops, _, _, _ = instrs[k_i]
            ki = strip_width(k_raw)
            if (RE_PUSH.match(ki) or (RE_STM_DEC.match(ki) and RE_SP_BANG.match(k_ops))) and "r14" in expand_reg_list(k_ops):
                return True
            if RE_STR32.match(ki):
                kmo = parse_mem_op(k_ops)
                if kmo and kmo["pre_regs"] == ["r14"] and (kmo["base"] == "r13" or kmo["base"] in verified_fp_depths):
                    return True
            return False

        for cand_u in range(n):
            if (
                is_data[cand_u] or not is_call[cand_u] or is_noreturn_call[cand_u]
                or cand_u in local_bl_indices or reg_blx_target[cand_u] is not None
            ):
                continue
            c_addr, c_raw, c_ops, _, c_sz, _ = instrs[cand_u]
            c_ins = strip_width(c_raw)
            mbl_c = RE_BL.match(c_ins)
            if not (mbl_c and is_uncond(mbl_c.group(1))):
                continue
            ext_sym = get_external_call_sym(cand_u, c_addr, c_ops, c_sz)
            if not ext_sym or ext_sym in confirmed_returning_syms:
                continue
            if cand_u + 1 >= n or is_data[cand_u + 1] or (cand_u + 1) not in base_target_indices:
                continue
            # Static BFS from 0 WITHOUT edge cand_u -> cand_u + 1
            seen_states = [set() for _ in range(n)]
            bfs_q = deque()
            if not is_data[0]:
                seen_states[0].add((0, False))
                bfs_q.append((0, 0, False))
            depths_at_u = []
            hot_depths_next = []
            while bfs_q:
                cu, cd, clr = bfs_q.popleft()
                if cu == cand_u:
                    depths_at_u.append((cd, clr))
                    continue
                if cu == cand_u + 1:
                    hot_depths_next.append(cd)
                n_clr = clr or _is_lr_save_insn(cu)
                if fp_restore_depth[cu] is not None:
                    nd = fp_restore_depth[cu]
                else:
                    nd = max(0, cd + alloc_bytes[cu] - free_bytes[cu])
                nxt_nodes = list(direct_targets[cu]) + list(resolved_targets[cu])
                if not is_uncond_term[cu] and cu + 1 < n and not is_data[cu + 1]:
                    nxt_nodes.append(cu + 1)
                for nv in nxt_nodes:
                    if 0 <= nv < n and not is_data[nv] and len(seen_states[nv]) < 8:
                        st_k = (nd, n_clr)
                        if st_k not in seen_states[nv]:
                            seen_states[nv].add(st_k)
                            bfs_q.append((nv, nd, n_clr))
            if not depths_at_u or not hot_depths_next:
                continue
            min_d_u = min(d for d, _ in depths_at_u)
            if min_d_u <= 0 or not all(clr for _, clr in depths_at_u):
                continue
            min_hot_d = min(hot_depths_next)
            if min_hot_d >= min_d_u:
                continue
            # Verify hot path from cand_u + 1 reaches an immediate return/external tail-call
            # with zero stack release (free_bytes == 0, fp_restore_depth is None, no pop/ldm sp!).
            hot_ret_ok = False
            hq = deque([cand_u + 1])
            hseen = {cand_u + 1}
            hsteps = 0
            while hq and hsteps < 32:
                hsteps += 1
                hu = hq.popleft()
                if hu == cand_u or is_data[hu]:
                    continue
                if free_bytes[hu] > 0 or fp_restore_depth[hu] is not None or is_stack_pop_ret[hu]:
                    continue
                _, h_raw, h_ops, _, _, _ = instrs[hu]
                hi = strip_width(h_raw)
                if is_lr_jump[hu]:
                    hot_ret_ok = True
                    break
                mbr_h = RE_BRANCH.match(hi)
                if mbr_h and is_uncond(mbr_h.group(1)) and not direct_targets[hu]:
                    hot_ret_ok = True
                    break
                if alloc_bytes[hu] > 0:
                    continue
                for hv in direct_targets[hu]:
                    if hv not in hseen and not is_data[hv]:
                        hseen.add(hv)
                        hq.append(hv)
                if not is_uncond_term[hu] and hu + 1 < n and not is_data[hu + 1] and (hu + 1) not in hseen:
                    hseen.add(hu + 1)
                    hq.append(hu + 1)
            if hot_ret_ok:
                gcc_shrinkwrap_noreturn.add(cand_u)
                is_noreturn_call[cand_u] = True
                is_uncond_term[cand_u] = True

    # Refresh static CFG & dominators after Pass 1 / shrink-wrap noreturn detection
    cur_cfg_succs = build_static_succs(uncond_term_override=is_uncond_term)
    cur_dom_masks, _ = compute_dominators(n, cur_cfg_succs, is_data, 0)

    # -----------------------------------------------------------------------
    # Pass 2A: Coupled Abstract-Interpretation Lattice (r0..r12, lr) + local
    # scalar slot_bounds + CFG Fixed Point with outer restart for LR-slot
    # poisoning, writable .data* mutation, and guard/FP dominance invalidation.
    # -----------------------------------------------------------------------
    parsed_insns = []
    hi_thresh_set = {0, 1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024, 2048, 4096, 8192, 16384, 32768, 65535}
    lo_thresh_set = {0, -1, -4, -16, -64, -256, -1024, -4096, -16384, -65536}
    for i, (addr, ins_raw, ops, comment, insn_size, is_thumb) in enumerate(instrs):
        ins = strip_width(ins_raw)
        cond_s = "" if is_data[i] else get_insn_cond(ins)
        wregs = frozenset() if is_data[i] else frozenset(insn_written_regs(ins, ins_raw, ops, include_calls=False))
        mo = None if is_data[i] else parse_mem_op(ops)
        parsed_insns.append((addr, ins_raw, ins, ops, comment, insn_size, is_thumb, cond_s, wregs, mo))
        if not is_data[i]:
            if RE_CMP.match(ins):
                mc_t = RE_CMP_IMM.match(ops)
                if mc_t:
                    cv_t = int(mc_t.group(2), 0)
                    if 0 <= cv_t <= 4096:
                        hi_thresh_set.add(cv_t)
                        if cv_t > 0:
                            hi_thresh_set.add(cv_t - 1)
                        hi_thresh_set.add(cv_t + 1)
            elif RE_MOV.match(ins):
                mm_t = RE_MOV_IMM.match(ops)
                if mm_t:
                    cv_t = int(mm_t.group(2), 0)
                    if 0 <= cv_t <= 4096:
                        hi_thresh_set.add(cv_t)
                        if cv_t > 0:
                            hi_thresh_set.add(cv_t - 1)
            elif RE_SUB.match(ins):
                ms_t = RE_ALU_IMM.match(ops)
                if ms_t:
                    cv_t = int(ms_t.group(3), 0)
                    if 0 <= cv_t <= 4096:
                        hi_thresh_set.add(cv_t)
                        if cv_t > 0:
                            hi_thresh_set.add(cv_t - 1)
    widen_hi_thresh = tuple(sorted(hi_thresh_set))
    widen_lo_thresh = tuple(sorted(lo_thresh_set, reverse=True))

    _callee_clob_map = callee_clobbered_saved or {}
    _callee_pres_scratch = callee_preserved_scratch or {}
    _addr_to_fn = addr_to_fn_name or {}

    def get_callee_preserved_scratch_at(u_idx: int) -> frozenset:
        # GCC -fipa-ra exact scratch preservation for direct non-relocated PC-relative
        # calls to proven leaf functions in the same linked binary (no interposition possible).
        if is_et_rel or not _callee_pres_scratch or u_idx in local_bl_indices or reg_blx_target[u_idx] is not None:
            return EMPTY_FS
        a_u, _, i_u, o_u, _, sz_u, _, _, _, _ = parsed_insns[u_idx]
        if not RE_BL.match(i_u):
            return EMPTY_FS
        if find_reloc(sec_reloc_map, a_u, sz_u) is not None:
            return EMPTY_FS
        mt_c = re.match(r"^([0-9a-fA-F]+)\b", o_u)
        if not mt_c:
            return EMPTY_FS
        da_c = int(mt_c.group(1), 16) & ~1
        return _callee_pres_scratch.get((sec, da_c), EMPTY_FS)

    def get_callee_clobbered_at(u_idx: int) -> frozenset:
        if u_idx in local_bl_indices:
            return EMPTY_FS
        if reg_blx_target[u_idx] is not None:
            return any_local_clobbered
        a_u, _, i_u, o_u, _, sz_u, _, _, _, _ = parsed_insns[u_idx]
        if not (RE_BL.match(i_u) or RE_BLX.match(i_u)):
            return EMPTY_FS
        clob = set()
        sym_c = get_external_call_sym(u_idx, a_u, o_u, sz_u)
        if sym_c and sym_c in _callee_clob_map:
            clob |= _callee_clob_map[sym_c]
        rel_c = find_reloc(sec_reloc_map, a_u, sz_u)
        if not is_et_rel and rel_c is None:
            mt_c = re.match(r"^([0-9a-fA-F]+)\b", o_u)
            if mt_c:
                da_c = int(mt_c.group(1), 16) & ~1
                fn_c = _addr_to_fn.get((sec, da_c))
                if fn_c and fn_c in _callee_clob_map:
                    clob |= _callee_clob_map[fn_c]
        return frozenset(clob) if clob else EMPTY_FS

    INVERT_COND = {
        "eq": "ne", "ne": "eq",
        "cs": "cc", "hs": "lo", "cc": "cs", "lo": "hs",
        "mi": "pl", "pl": "mi",
        "vs": "vc", "vc": "vs",
        "hi": "ls", "ls": "hi",
        "ge": "lt", "lt": "ge",
        "gt": "le", "le": "gt",
    }

    def resolve_sym_to_refs(base_sym: str, offset_delta: int):
        c_ptrs = set()
        r_refs = set()
        found_local = False
        if base_sym == sec:
            found_local = True
            ti = is_valid_code_addr(offset_delta)
            if ti is not None:
                c_ptrs.add(ti)
        elif base_sym in data_sec_map:
            found_local = True
            r_refs.add(("SYM", base_sym, data_sec_map[base_sym][0] + offset_delta))
        for s_sec, s_val in sym_table.get(base_sym, ()):
            found_local = True
            if s_sec == sec:
                ti = is_valid_code_addr(s_val + offset_delta)
                if ti is not None:
                    c_ptrs.add(ti)
            elif s_sec in data_sec_map:
                r_refs.add(("SYM", s_sec, s_val + offset_delta))
        return found_local, c_ptrs, r_refs

    def fp_depths_at(u_idx: int) -> dict:
        if not verified_fp_depths:
            return {}
        d = {}
        dom_u = cur_dom_masks[u_idx]
        for fpr, base_d in verified_fp_depths.items():
            idx_s = verified_fp_setups.get(fpr)
            if idx_s is not None and u_idx > idx_s and ((dom_u >> idx_s) & 1) != 0:
                d[fpr] = base_d
        if fp_adj_overrides:
            ov = fp_adj_overrides.get(u_idx)
            if ov is not None:
                for fpr, ov_d in ov.items():
                    if fpr in d:
                        d[fpr] = ov_d
        return d

    def extract_exact_ro_bases(rv: RegVal, extra_disp: int = 0) -> tuple[list[tuple[str, int]], bool]:
        # Item 1: Exact unoffset RO base exists ONLY in const_vals / reloc_refs
        # (never in bounded_table_slices, never with has_unresolved or code_ptrs).
        if (
            rv.has_unresolved or rv.has_caller_lr or rv.code_ptrs
            or rv.bounded_table_slices or rv.pic_offs
            or rv.const_vals is TOP_SET or rv.reloc_refs is TOP_SET
        ):
            return [], False
        cv_el = set_elems(rv.const_vals)
        rr_el = set_elems(rv.reloc_refs)
        if not cv_el and not rr_el:
            return [], False
        refs = []
        for v in cv_el:
            ev = to_u32(v + extra_disp)
            dsec = find_data_sec_for_vma(ev)
            if dsec is None or not is_ro_data_sec(dsec) or is_writable_sec(dsec):
                return [], False
            bnds = get_table_bounds(dsec, ev)
            if bnds is not None and (dsec, bnds[2], bnds[3]) in mutated_tables:
                return [], False
            refs.append((dsec, ev))
        for rf in rr_el:
            if rf[0] != "SYM" or rf[1] not in data_sec_map:
                return [], False
            dsec, ev = rf[1], to_u32(rf[2] + extra_disp)
            if not is_ro_data_sec(dsec) or is_writable_sec(dsec):
                return [], False
            bnds = get_table_bounds(dsec, ev)
            if bnds is not None and (dsec, bnds[2], bnds[3]) in mutated_tables:
                return [], False
            refs.append((dsec, ev))
        return refs, bool(refs)

    def extract_any_data_refs(rv: RegVal, extra_disp: int = 0) -> list[tuple[str, int]]:
        refs = []
        for v in set_elems(rv.const_vals):
            ev = to_u32(v + extra_disp)
            dsec = find_data_sec_for_vma(ev)
            if dsec is not None:
                refs.append((dsec, ev))
        for rf in set_elems(rv.reloc_refs):
            if rf[0] == "SYM" and rf[1] in data_sec_map:
                refs.append((rf[1], to_u32(rf[2] + extra_disp)))
        for ds, bv, _st, _lo, _hi in set_elems(rv.bounded_table_slices):
            refs.append((ds, to_u32(bv + extra_disp)))
        return refs

    def prove_bounded_loop_store(
        u_idx: int,
        ins_u: str,
        ops_u: str,
        mo_u,
        rb: str,
        w_bytes: int,
        is_stm: bool,
        val_in_arr: list,
        edge_state_fn,
        cfg_succs: list,
        cfg_dom: list,
        exit_bounds_out: dict | None = None,
        reg_idx_spec: tuple | None = None,
    ):
        # Item 3(c)/(d): Pure Fail-Closed dominator natural-loop induction prover.
        # Supports single-cycle and forward-DAG natural loops, AAPCS-verified
        # callee-saved regs across direct bl, Modes 1..4, bounded conditional
        # index counters, and post-loop exit bound propagation.
        # Returns explicit [(wr_min_depth, wr_max_depth)] iff mathematically proven,
        # else None (poisoned_lr = True). Zero blind return True shortcuts!
        preds = [[] for _ in range(n)]
        for pu in range(n):
            for pv in cfg_succs[pu]:
                if 0 <= pv < n:
                    preds[pv].append(pu)

        # Find innermost natural loop containing u_idx via true back-edges (hdr in dom[tail])
        loop_by_hdr = {}  # hdr -> (lset, set_of_back_tails)
        for tail in range(n):
            dom_t = cfg_dom[tail]
            if dom_t == 0:
                continue
            for hdr in cfg_succs[tail]:
                if ((dom_t >> hdr) & 1) == 0:
                    continue
                lset = {hdr}
                if tail != hdr:
                    lset.add(tail)
                    stk = [tail]
                    while stk:
                        cur = stk.pop()
                        for pr in preds[cur]:
                            if pr not in lset:
                                lset.add(pr)
                                stk.append(pr)
                if hdr in loop_by_hdr:
                    loop_by_hdr[hdr][0].update(lset)
                    loop_by_hdr[hdr][1].add(tail)
                else:
                    loop_by_hdr[hdr] = (lset, {tail})

        best_loop = None  # (lset, hdr, back_tails)
        for hdr, (lset, btails) in loop_by_hdr.items():
            if u_idx in lset:
                if best_loop is None or len(lset) < len(best_loop[0]):
                    best_loop = (lset, hdr, btails)
        if best_loop is None:
            return None
        lset, hdr, back_tails = best_loop
        if len(lset) > 256:
            return None

        pre_preds = [p for p in preds[hdr] if p not in lset and val_in_arr[p] is not None]
        if not pre_preds:
            return None

        # Require clean loop body with no SP-changes, indirect-PC, local_bl, or blx
        # (Direct external/local bl IS permitted iff tracked loop regs are callee-saved
        # and NOT clobbered by get_callee_clobbered_at(k)!)
        for k in lset:
            _, _, ki_chk, _, _, _, _, _, _, _ = parsed_insns[k]
            if (
                is_data[k] or alloc_bytes[k] != 0 or free_bytes[k] != 0
                or fp_restore_depth[k] is not None or is_inline_jt[k]
                or is_lr_jump[k] or non_lr_reg_jump[k] is not None
                or non_inline_ldr_pc[k] is not None or other_indirect_pc[k]
                or k in local_bl_indices or reg_blx_target[k] is not None
                or RE_SVC.match(ki_chk)
            ):
                return None

        # Verify lset minus back-edges (* -> hdr) is a pure DAG rooted at hdr (no inner loops!)
        in_preds_dag = {k: [] for k in lset}
        in_succs_dag = {k: [] for k in lset}
        indeg = {k: 0 for k in lset}
        for k in lset:
            for v in cfg_succs[k]:
                if v in lset and v != hdr:
                    in_succs_dag[k].append(v)
                    in_preds_dag[v].append(k)
                    indeg[v] += 1
        if indeg[hdr] != 0:
            return None
        topo = []
        tq = deque([hdr])
        while tq:
            cur = tq.popleft()
            topo.append(cur)
            for nxt in in_succs_dag[cur]:
                indeg[nxt] -= 1
                if indeg[nxt] == 0:
                    tq.append(nxt)
        if len(topo) != len(lset):
            return None
        topo_pos = {node: idx_c for idx_c, node in enumerate(topo)}

        # Precompute per-node call clobber sets inside lset
        node_call_clob = {}
        for k in lset:
            _, _, ki_c, _, _, _, _, _, _, _ = parsed_insns[k]
            if RE_BL.match(ki_c) or RE_BLX.match(ki_c):
                node_call_clob[k] = set(CALL_CLOBBER) | set(get_callee_clobbered_at(k))
            else:
                node_call_clob[k] = set()

        # Precompute incoming edge states from ALL pre-header predecessors into hdr
        pre_states = [edge_state_fn(p, hdr) for p in pre_preds]

        # Collect all loop-written registers (including AAPCS + non-AAPCS call clobbers)
        loop_written = set()
        for k_c in topo:
            loop_written.update(parsed_insns[k_c][8])
            loop_written.update(node_call_clob[k_c])

        # Helper: check single-register exact constant step induction across ALL DAG paths hdr -> back_tails
        def analyze_reg_linear_step(r_ind: str, k_cmp: int):
            # Returns (step_total, delta_before_cmp) if EVERY path hdr -> back_tail
            # modifies r_ind unconditionally by the exact same constant sum != 0; else None.
            d_in_m = {}
            d_out_m = {}
            for k_c in topo:
                if k_c == hdr:
                    cur_d = 0
                else:
                    ps = [d_out_m[p] for p in in_preds_dag[k_c] if p in d_out_m]
                    if not ps or len(set(ps)) != 1:
                        return None
                    cur_d = ps[0]
                d_in_m[k_c] = cur_d
                _, _, ki, kops, _, _, _, kcond, kw, kmo = parsed_insns[k_c]
                if r_ind in node_call_clob[k_c]:
                    return None
                if r_ind in kw:
                    if not is_uncond(kcond):
                        return None
                    dv = None
                    ma = RE_ADD.match(ki)
                    ms = RE_SUB.match(ki)
                    if ma or ms:
                        m3 = RE_ALU_IMM.match(kops)
                        m2 = RE_MOV_IMM.match(kops)
                        if m3 and norm_reg(m3.group(1)) == r_ind and norm_reg(m3.group(2)) == r_ind:
                            im = int(m3.group(3), 0)
                            dv = im if ma else -im
                        elif m2 and norm_reg(m2.group(1)) == r_ind:
                            im = int(m2.group(2), 0)
                            dv = im if ma else -im
                    elif RE_LDM.match(ki) and not RE_LDM_DEC.match(ki) and "!" in kops.split(",", 1)[0]:
                        mfr_l = RE_FIRST_REG.match(kops)
                        if mfr_l and norm_reg(mfr_l.group(1)) == r_ind and r_ind not in expand_reg_list(kops):
                            dv = count_reg_bytes(ki, kops)
                    elif RE_VLDM.match(ki) and not RE_VLDM_DEC.match(ki) and "!" in kops.split(",", 1)[0]:
                        mfr_l = RE_FIRST_REG.match(kops)
                        if mfr_l and norm_reg(mfr_l.group(1)) == r_ind:
                            dv = count_reg_bytes(ki, kops)
                    elif kmo is not None and kmo["base"] == r_ind and kmo["wb_kind"] in ("pre_imm", "post_imm") and r_ind not in kmo["pre_regs"]:
                        dv = kmo["wb_imm"]
                    if dv is None:
                        return None
                    d_out_m[k_c] = cur_d + dv
                else:
                    d_out_m[k_c] = cur_d
            bt_steps = [d_out_m[bt] for bt in back_tails if bt in d_out_m]
            if not bt_steps or len(set(bt_steps)) != 1 or k_cmp not in d_in_m:
                return None
            return (bt_steps[0], d_in_m[k_cmp])

        # Helper: check conditional monotonic non-negative counter r_idx (each path adds [0, inc_max])
        def analyze_reg_bounded_inc(r_ind: str, target_k: int):
            lo_in, hi_in = {}, {}
            lo_out, hi_out = {}, {}
            for k_c in topo:
                if k_c == hdr:
                    clo, chi = 0, 0
                else:
                    ps = [p for p in in_preds_dag[k_c] if p in lo_out]
                    if not ps:
                        return None
                    clo = min(lo_out[p] for p in ps)
                    chi = max(hi_out[p] for p in ps)
                lo_in[k_c], hi_in[k_c] = clo, chi
                _, _, ki, kops, _, _, _, kcond, kw, _ = parsed_insns[k_c]
                if r_ind in node_call_clob[k_c]:
                    return None
                if r_ind in kw:
                    ma = RE_ADD.match(ki)
                    m3 = RE_ALU_IMM.match(kops) if ma else None
                    m2 = RE_MOV_IMM.match(kops) if ma else None
                    dv = None
                    if m3 and norm_reg(m3.group(1)) == r_ind and norm_reg(m3.group(2)) == r_ind:
                        dv = int(m3.group(3), 0)
                    elif m2 and norm_reg(m2.group(1)) == r_ind:
                        dv = int(m2.group(2), 0)
                    if dv is None or not (0 <= dv <= 16):
                        return None
                    if is_uncond(kcond):
                        lo_out[k_c], hi_out[k_c] = clo + dv, chi + dv
                    else:
                        lo_out[k_c], hi_out[k_c] = clo, chi + dv
                else:
                    lo_out[k_c], hi_out[k_c] = clo, chi
            if target_k not in hi_in:
                return None
            max_step = max(hi_out[bt] for bt in back_tails if bt in hi_out)
            if not (0 <= max_step <= 16):
                return None
            return (max_step, hi_in[target_k])

        # Helper: trace symbolic pre-header affine difference K = sym[rEnd] - sym[rSrc]
        def prove_preheader_ptr_diff(r_src: str, r_end: str) -> int | None:
            k_max = None
            for p_node in pre_preds:
                chain = [p_node]
                cur_p = p_node
                for _ in range(32):
                    ps_p = [pp for pp in preds[cur_p] if pp not in lset]
                    if len(ps_p) != 1:
                        break
                    prev_p = ps_p[0]
                    if prev_p in chain or is_data[prev_p]:
                        break
                    _, _, pi_p, _, _, _, _, _, _, _ = parsed_insns[prev_p]
                    if RE_BL.match(pi_p) or RE_BLX.match(pi_p) or RE_SVC.match(pi_p):
                        break
                    chain.append(prev_p)
                    cur_p = prev_p
                chain.reverse()
                sym = {r: (r, 0) for r in TRACKED_REGS}
                sym["r13"] = ("r13", 0)
                slot_sym = {}  # (base_sym_id, disp) -> (sym_id, off) for identical stack reloads
                for idx_ch, ch_u in enumerate(chain):
                    _, _, ci, cops, _, _, _, ccond, cw, cmo = parsed_insns[ch_u]
                    if not cw:
                        continue
                    if not is_uncond(ccond):
                        for wr in cw:
                            if wr in sym:
                                sym[wr] = (f"f_{idx_ch}_{wr}", 0)
                        continue
                    mm = RE_MOV.match(ci)
                    if mm and mm.group(1) == "mov" and RE_MOV_REG.match(cops):
                        mmr = RE_MOV_REG.match(cops)
                        dm, sm = norm_reg(mmr.group(1)), norm_reg(mmr.group(2))
                        if dm in sym:
                            sym[dm] = sym[sm] if sm in sym else (f"f_{idx_ch}_{dm}", 0)
                        continue
                    ma = RE_ADD.match(ci)
                    ms = RE_SUB.match(ci)
                    if ma or ms:
                        m3 = RE_ALU_IMM.match(cops)
                        m2 = RE_MOV_IMM.match(cops)
                        if m3 or m2:
                            dm = norm_reg((m3 or m2).group(1))
                            sm = norm_reg(m3.group(2)) if m3 else dm
                            im = int(m3.group(3) if m3 else m2.group(2), 0)
                            dv = im if ma else -im
                            if dm in sym:
                                if sm in sym:
                                    sym[dm] = (sym[sm][0], sym[sm][1] + dv)
                                else:
                                    sym[dm] = (f"f_{idx_ch}_{dm}", 0)
                            continue
                    # Identical unmodified stack reload: ldr r2, [sp, #56]; ldr r1, [sp, #56]
                    if RE_LDR32.match(ci) and cmo is not None and cmo["off_kind"] == "imm" and cmo["wb_kind"] is None and cmo["base"] == "r13" and len(cmo["pre_regs"]) == 1:
                        dm = cmo["pre_regs"][0]
                        if dm in sym:
                            sk = ("sp", cmo["disp"])
                            if sk not in slot_sym:
                                slot_sym[sk] = (f"ld_{idx_ch}_{dm}", 0)
                            sym[dm] = slot_sym[sk]
                            continue
                    if RE_STORE.match(ci) or RE_STREX.match(ci) or RE_PUSH.match(ci):
                        slot_sym.clear()
                    for wr in cw:
                        if wr in sym:
                            sym[wr] = (f"f_{idx_ch}_{wr}", 0)
                if r_src not in sym or r_end not in sym:
                    return None
                if sym[r_src][0] != sym[r_end][0]:
                    return None
                diff_k = sym[r_end][1] - sym[r_src][1]
                if not (0 < diff_k <= 4096):
                    return None
                k_max = diff_k if k_max is None else max(k_max, diff_k)
            return k_max

        def pre_int_bounds(reg_name: str):
            lo_a, hi_a, sc_a = None, None, 16
            for pst in pre_states:
                rv_p = pst[REG_IDX[reg_name]]
                if rv_p.int_bounds is None:
                    return None
                blo, bhi = rv_p.int_bounds
                lo_a = blo if lo_a is None else min(lo_a, blo)
                hi_a = bhi if hi_a is None else max(hi_a, bhi)
                sc_a = min(sc_a, rv_p.int_scale)
            return (lo_a, hi_a, sc_a) if lo_a is not None else None

        # Check whether u_idx dominates / is dominated by a loop exit branch in the DAG
        def can_reach_dag(src_k: int, dst_k: int) -> bool:
            if src_k == dst_k:
                return True
            vis_d = {src_k}
            dq_d = deque([src_k])
            while dq_d:
                cur_d = dq_d.popleft()
                for nxt_d in in_succs_dag[cur_d]:
                    if nxt_d == dst_k:
                        return True
                    if nxt_d not in vis_d:
                        vis_d.add(nxt_d)
                        dq_d.append(nxt_d)
            return False

        # --- Case 1: Pointer-induction store (r_dst_car carried across back-edge) ---
        cand_dst_cars = [] if reg_idx_spec is not None else [rb]
        # Walk backward inside straight-line preds in DAG from u_idx to find `mov rb, r_car`
        cur_w = u_idx
        for _ in range(16):
            ps_w = in_preds_dag[cur_w]
            if len(ps_w) != 1:
                break
            prev_w = ps_w[0]
            _, _, ki_w, kops_w, _, _, _, kcond_w, kw_w, _ = parsed_insns[prev_w]
            mm_w = RE_MOV.match(ki_w)
            if mm_w and mm_w.group(1) == "mov" and is_uncond(kcond_w):
                mmr_w = RE_MOV_REG.match(kops_w)
                if mmr_w and norm_reg(mmr_w.group(1)) == rb:
                    src_w = norm_reg(mmr_w.group(2))
                    if src_w in REG_IDX and src_w not in cand_dst_cars:
                        cand_dst_cars.insert(0, src_w)
                    break
            if rb in kw_w or rb in node_call_clob[prev_w]:
                break
            cur_w = prev_w

        r_dst_car = None
        d0_min = None
        d0_max = None
        for rc in cand_dst_cars:
            if rc not in REG_IDX:
                continue
            ok_rc = True
            lo_all, hi_all = None, None
            for pst in pre_states:
                rv_c = pst[REG_IDX[rc]]
                if rv_c.is_unbounded_stack_ptr:
                    ok_rc = False
                    break
                if rv_c.stack_bounds is not None:
                    c_lo, c_hi = rv_c.stack_bounds
                elif rv_c.stack_ptrs is not TOP_SET and rv_c.stack_ptrs:
                    c_lo, c_hi = min(rv_c.stack_ptrs), max(rv_c.stack_ptrs)
                else:
                    ok_rc = False
                    break
                lo_all = c_lo if lo_all is None else min(lo_all, c_lo)
                hi_all = c_hi if hi_all is None else max(hi_all, c_hi)
            if ok_rc and lo_all is not None:
                r_dst_car = rc
                d0_min, d0_max = lo_all, hi_all
                break

        off_before = {}
        off_after = {}
        wr_off_lo = None
        wr_off_hi = None
        step_dst = None
        if r_dst_car is not None:
            for k_c in topo:
                if k_c == hdr:
                    om = {r_dst_car: 0}
                else:
                    ps = [off_after[p] for p in in_preds_dag[k_c] if p in off_after]
                    if not ps:
                        om = {}
                    else:
                        om = {}
                        for r_k, v_k in ps[0].items():
                            if all(p_om.get(r_k) == v_k for p_om in ps[1:]):
                                om[r_k] = v_k
                off_before[k_c] = dict(om)
                _, _, ki, kops, _, _, _, kcond, kw, kmo = parsed_insns[k_c]
                if k_c == u_idx and rb in om:
                    base_off = om[rb]
                    if is_stm:
                        if RE_STM_INC.match(ki) or RE_VSTM_INC.match(ki):
                            if RE_STM_IB.match(ki):
                                wr_off_lo, wr_off_hi = base_off + 4, base_off + w_bytes + 4
                            else:
                                wr_off_lo, wr_off_hi = base_off, base_off + w_bytes
                    elif kmo is not None and kmo["off_kind"] == "imm":
                        if kmo["wb_kind"] == "pre_imm":
                            wr_off_lo, wr_off_hi = base_off + kmo["wb_imm"], base_off + kmo["wb_imm"] + w_bytes
                        elif kmo["wb_kind"] == "post_imm":
                            wr_off_lo, wr_off_hi = base_off, base_off + w_bytes
                        elif kmo["wb_kind"] is None:
                            wr_off_lo, wr_off_hi = base_off + kmo["disp"], base_off + kmo["disp"] + w_bytes
                # Apply call clobbers
                for rc_cl in node_call_clob[k_c]:
                    om.pop(rc_cl, None)
                if kw:
                    if not is_uncond(kcond):
                        for wr in kw:
                            om.pop(wr, None)
                    else:
                        mm = RE_MOV.match(ki)
                        ma = RE_ADD.match(ki)
                        ms = RE_SUB.match(ki)
                        if mm and mm.group(1) == "mov" and RE_MOV_REG.match(kops):
                            mmr = RE_MOV_REG.match(kops)
                            dm, sm = norm_reg(mmr.group(1)), norm_reg(mmr.group(2))
                            if sm in om:
                                om[dm] = om[sm]
                            else:
                                om.pop(dm, None)
                        elif ma or ms:
                            m3 = RE_ALU_IMM.match(kops)
                            m2 = RE_MOV_IMM.match(kops)
                            if m3 or m2:
                                dm = norm_reg((m3 or m2).group(1))
                                sm = norm_reg(m3.group(2)) if m3 else dm
                                imm_v = int(m3.group(3) if m3 else m2.group(2), 0)
                                delta_v = imm_v if ma else -imm_v
                                if sm in om:
                                    om[dm] = om[sm] + delta_v
                                else:
                                    om.pop(dm, None)
                            else:
                                for wr in kw:
                                    om.pop(wr, None)
                        elif (RE_STM_INC.match(ki) or RE_VSTM_INC.match(ki)) and "!" in kops.split(",", 1)[0]:
                            mfr_k = RE_FIRST_REG.match(kops)
                            if mfr_k:
                                rb_k = norm_reg(mfr_k.group(1))
                                if rb_k in om:
                                    om[rb_k] += count_reg_bytes(ki, kops)
                        elif kmo is not None and kmo["wb_kind"] in ("pre_imm", "post_imm"):
                            rb_k = kmo["base"]
                            if rb_k in om:
                                om[rb_k] += kmo["wb_imm"]
                            for wr in kw:
                                if wr != rb_k:
                                    om.pop(wr, None)
                        else:
                            for wr in kw:
                                om.pop(wr, None)
                off_after[k_c] = om

            bt_dst_steps = [off_after[bt].get(r_dst_car) for bt in back_tails]
            if bt_dst_steps and all(s is not None and s > 0 for s in bt_dst_steps) and len(set(bt_dst_steps)) == 1 and wr_off_lo is not None:
                step_dst = bt_dst_steps[0]
            else:
                r_dst_car = None

        # --- Case 2: Loop-local `[sp + const + r_idx << sh]` store (e.g., `collect`, `air`) ---
        local_idx_info = None  # (base_d_min, base_d_max, r_idx, idx_shift, add_k, disp_u, neg_idx)
        if reg_idx_spec is not None:
            local_idx_info = reg_idx_spec
        elif r_dst_car is None and not is_stm and mo_u is not None and mo_u["off_kind"] == "imm" and mo_u["wb_kind"] is None:
            # Trace backward in DAG straight-line block from u_idx to find `add rb, r_sp, r_idx[, lsl #sh]`
            cur_w = u_idx
            for _ in range(12):
                ps_w = in_preds_dag[cur_w]
                if len(ps_w) != 1:
                    break
                prev_w = ps_w[0]
                _, _, ki_w, kops_w, _, _, _, kcond_w, kw_w, _ = parsed_insns[prev_w]
                if rb in kw_w:
                    if is_uncond(kcond_w) and RE_ADD.match(ki_w):
                        mr3_w = RE_ADD_REG_3.match(kops_w)
                        if mr3_w and norm_reg(mr3_w.group(1)) == rb:
                            ra_w, rb_w, sh_s_w = norm_reg(mr3_w.group(2)), norm_reg(mr3_w.group(3)), mr3_w.group(4)
                            sh_amt_w = 0
                            if sh_s_w is not None:
                                msh_w = RE_SHIFT_IMM.match(sh_s_w.strip().lower())
                                sh_amt_w = int(msh_w.group(2), 0) if (msh_w and msh_w.group(1) == "lsl" and 0 <= int(msh_w.group(2), 0) <= 4) else None
                            if sh_amt_w is not None and val_in_arr[prev_w] is not None and ra_w in REG_IDX and rb_w in REG_IDX:
                                rv_a = val_in_arr[prev_w][REG_IDX[ra_w]]
                                rv_b = val_in_arr[prev_w][REG_IDX[rb_w]]
                                if not rv_a.is_unbounded_stack_ptr and rv_a.stack_ptrs is not TOP_SET and len(rv_a.stack_ptrs) == 1:
                                    d_sp_w = next(iter(rv_a.stack_ptrs))
                                    local_idx_info = (d_sp_w, d_sp_w, rb_w, sh_amt_w, prev_w, mo_u["disp"], False)
                                elif sh_amt_w == 0 and not rv_b.is_unbounded_stack_ptr and rv_b.stack_ptrs is not TOP_SET and len(rv_b.stack_ptrs) == 1:
                                    d_sp_w = next(iter(rv_b.stack_ptrs))
                                    local_idx_info = (d_sp_w, d_sp_w, ra_w, 0, prev_w, mo_u["disp"], False)
                    break
                cur_w = prev_w

        if r_dst_car is None and local_idx_info is None:
            return None

        # Evaluate every conditional exit branch in lset that controls ALL back_tails (i.e., post-dominates or IS on every back-edge)
        # In a DAG, a conditional branch k_br controls the loop bound iff EVERY back_tail is reachable ONLY through k_br's in-loop edge
        # (equivalently: removing k_br disconnects ALL back_tails from hdr, i.e. k_br dominates all back_tails in lset, or k_br == unique back_tail).
        def br_controls_all_backedges(k_br_chk: int) -> bool:
            if len(back_tails) == 1 and k_br_chk in back_tails:
                return True
            # Check if removing k_br_chk prevents hdr from reaching ANY back_tail in DAG
            if k_br_chk == hdr:
                return True
            vis_c = {hdr}
            dq_c = deque([hdr])
            while dq_c:
                cur_c = dq_c.popleft()
                if cur_c in back_tails:
                    return False
                for nxt_c in in_succs_dag[cur_c]:
                    if nxt_c != k_br_chk and nxt_c not in vis_c:
                        vis_c.add(nxt_c)
                        dq_c.append(nxt_c)
            return True

        best_M = None
        best_exit_br = None
        for k_br in topo:
            if not br_controls_all_backedges(k_br):
                continue
            _, _, bi, bops, _, _, _, bcond, _, _ = parsed_insns[k_br]
            out_succs = [v for v in cfg_succs[k_br] if v not in lset]
            in_succs = [v for v in cfg_succs[k_br] if v in lset]
            if not out_succs or len(in_succs) != 1:
                continue
            stay_cond = None
            cbz_reg = None
            if RE_BRANCH.match(bi) and not is_uncond(bcond):
                bt_in = any(t in lset for t in direct_targets[k_br])
                bt_out = any(t not in lset for t in direct_targets[k_br])
                if bt_in and not bt_out:
                    stay_cond = bcond
                elif bt_out and not bt_in:
                    stay_cond = INVERT_COND.get(bcond)
            elif RE_CBZ.match(bi):
                m_cr = RE_FIRST_REG.match(bops)
                if m_cr:
                    cbz_reg = norm_reg(m_cr.group(1))
                    bt_in = any(t in lset for t in direct_targets[k_br])
                    is_cbnz = bi.startswith("cbnz")
                    if bt_in:
                        stay_cond = "ne" if is_cbnz else "eq"
                    else:
                        stay_cond = "eq" if is_cbnz else "ne"
            if stay_cond is None:
                continue

            u_before_exit = can_reach_dag(u_idx, k_br) and not can_reach_dag(k_br, u_idx)
            # Find controlling flag setter k_cmp walking backward in straight-line preds before k_br
            k_cmp = None
            if cbz_reg is not None:
                k_cmp = k_br
            else:
                cur_p = k_br
                for _ in range(12):
                    ps_c = in_preds_dag[cur_p]
                    if len(ps_c) != 1:
                        break
                    kc = ps_c[0]
                    _, kr, ki_c, ko_c, _, _, _, kc_cond, _, _ = parsed_insns[kc]
                    if insn_modifies_flags(ki_c, kr, ko_c):
                        if is_uncond(kc_cond):
                            k_cmp = kc
                        break
                    cur_p = kc
            if k_cmp is None:
                continue
            _, _, ci, cops, _, _, _, _, _, _ = parsed_insns[k_cmp]

            def record_M(m_val: int) -> None:
                nonlocal best_M, best_exit_br
                if 0 <= m_val <= 1024:
                    if best_M is None or m_val < best_M:
                        best_M = m_val
                        best_exit_br = (k_br, out_succs)

            # --- Proof Mode 2: Countdown subs rCnt, rCnt, #dec (or sub + cmp #0 / cbnz) ---
            r_cnt_cd = None
            if cbz_reg is not None and cbz_reg in REG_IDX and stay_cond == "ne":
                r_cnt_cd = cbz_reg
            elif RE_SUB.match(ci) and alu_sets_flags(RE_SUB.match(ci)):
                m_rd_c = RE_FIRST_REG.match(cops)
                if m_rd_c:
                    r_cnt_cd = norm_reg(m_rd_c.group(1))
            elif RE_CMP.match(ci):
                mc0 = RE_CMP_IMM.match(cops)
                if mc0 and int(mc0.group(2), 0) == 0:
                    r_cnt_cd = norm_reg(mc0.group(1))
            if r_cnt_cd is not None and r_cnt_cd in REG_IDX and stay_cond in ("ne", "gt", "hi", "ge", "pl"):
                lin_cd = analyze_reg_linear_step(r_cnt_cd, k_cmp)
                pib_cd = pre_int_bounds(r_cnt_cd) if lin_cd is not None else None
                if lin_cd is not None and pib_cd is not None:
                    st_tot, d_bef = lin_cd
                    # For subs rCnt, rCnt, #dec, k_cmp itself applies st_tot to rCnt!
                    d_at_cmp = st_tot if (RE_SUB.match(ci) and alu_sets_flags(RE_SUB.match(ci))) else d_bef
                    c_lo, c_hi, c_sc = pib_cd
                    if st_tot < 0 and 0 <= c_lo <= c_hi <= 4096:
                        dec = -st_tot
                        if d_at_cmp == st_tot and u_before_exit:
                            if stay_cond == "ne":
                                if c_lo >= 1 and (dec == 1 or (c_sc % dec) == 0):
                                    record_M(c_hi // dec)
                            elif stay_cond in ("gt", "hi"):
                                record_M((c_hi + dec - 1) // dec)
                            elif stay_cond in ("ge", "pl"):
                                record_M((c_hi // dec) + 1)
                        elif d_at_cmp == 0 and not u_before_exit:
                            if stay_cond == "ne":
                                if dec == 1 or (c_sc % dec) == 0:
                                    record_M(c_hi // dec)
                            elif stay_cond in ("gt", "hi"):
                                record_M((c_hi + dec - 1) // dec)

            # --- Modes 1, 3, 4: cmp rA, rB or cmp rA, #imm ---
            if RE_CMP.match(ci):
                m_ci = RE_CMP_IMM.match(cops)
                m_cr = RE_CMP_REG.match(cops)
                if m_ci:
                    r_ind = norm_reg(m_ci.group(1))
                    lim_n = int(m_ci.group(2), 0)
                    if r_ind in REG_IDX and 0 <= lim_n <= 4096:
                        lin_u = analyze_reg_linear_step(r_ind, k_cmp)
                        pib_u = pre_int_bounds(r_ind) if lin_u is not None else None
                        if lin_u is not None and pib_u is not None:
                            inc, d_bef = lin_u
                            c_lo, c_hi, _ = pib_u
                            if inc > 0 and 0 <= c_lo <= c_hi <= 4096:
                                if stay_cond in ("lt", "lo", "cc") and ((u_before_exit and d_bef == inc) or (not u_before_exit and d_bef == 0)):
                                    if lim_n <= c_lo:
                                        record_M(1 if u_before_exit else 0)
                                    else:
                                        record_M((lim_n - c_lo + inc - 1) // inc)
                                elif stay_cond in ("le", "ls") and ((u_before_exit and d_bef == inc) or (not u_before_exit and d_bef == 0)):
                                    if lim_n < c_lo:
                                        record_M(1 if u_before_exit else 0)
                                    else:
                                        record_M(((lim_n - c_lo) // inc) + 1)
                                elif stay_cond == "ne":
                                    if inc == 1:
                                        if not u_before_exit and d_bef == 0 and c_hi <= lim_n:
                                            record_M(lim_n - c_lo)
                                        elif u_before_exit and d_bef == 1 and c_hi + 1 <= lim_n:
                                            record_M(lim_n - c_lo)
                                    elif c_lo == c_hi and c_lo <= lim_n and ((lim_n - c_lo) % inc) == 0:
                                        if not u_before_exit and d_bef == 0:
                                            record_M((lim_n - c_lo) // inc)
                                        elif u_before_exit and d_bef == inc and c_lo + inc <= lim_n:
                                            record_M((lim_n - c_lo) // inc)
                elif m_cr:
                    r_a, r_b = norm_reg(m_cr.group(1)), norm_reg(m_cr.group(2))
                    if r_a in REG_IDX and r_b in REG_IDX and r_a != r_b:
                        for op_left, op_right, flipped in ((r_a, r_b, False), (r_b, r_a, True)):
                            if op_right in loop_written:
                                continue
                            if not flipped:
                                eff_c = stay_cond
                            else:
                                flip_map = {
                                    "ne": "ne", "eq": "eq",
                                    "lt": "gt", "gt": "lt", "le": "ge", "ge": "le",
                                    "lo": "hi", "cc": "hi", "hi": "lo",
                                    "ls": "hs", "hs": "ls", "cs": "ls",
                                }
                                eff_c = flip_map.get(stay_cond)
                            if eff_c is None:
                                continue

                            # Mode 1: Direct destination pointer vs stack end pointer
                            if r_dst_car is not None and k_cmp in off_before and op_left in off_before[k_cmp]:
                                ok_end = True
                                end_lo, end_hi = None, None
                                for pst in pre_states:
                                    rv_e = pst[REG_IDX[op_right]]
                                    if rv_e.is_unbounded_stack_ptr:
                                        ok_end = False
                                        break
                                    if rv_e.stack_bounds is not None:
                                        elo, ehi = rv_e.stack_bounds
                                    elif rv_e.stack_ptrs is not TOP_SET and rv_e.stack_ptrs:
                                        elo, ehi = min(rv_e.stack_ptrs), max(rv_e.stack_ptrs)
                                    else:
                                        ok_end = False
                                        break
                                    end_lo = elo if end_lo is None else min(end_lo, elo)
                                    end_hi = ehi if end_hi is None else max(end_hi, ehi)
                                if ok_end and end_lo is not None:
                                    d_cmp = off_before[k_cmp][op_left]
                                    dist_min = d0_min - end_hi
                                    dist_max = d0_max - end_lo
                                    if eff_c in ("lo", "cc") and ((u_before_exit and d_cmp == step_dst) or (not u_before_exit and d_cmp == 0)):
                                        if dist_max <= 0:
                                            record_M(1 if u_before_exit else 0)
                                        else:
                                            record_M((dist_max + step_dst - 1) // step_dst)
                                    elif eff_c == "ne" and dist_min >= 0 and dist_max <= 4096:
                                        if d0_min == d0_max and end_lo == end_hi and (dist_max % step_dst) == 0:
                                            if not u_before_exit and d_cmp == 0:
                                                record_M(dist_max // step_dst)
                                            elif u_before_exit and d_cmp == step_dst and dist_min >= step_dst:
                                                record_M(dist_max // step_dst)

                            # Mode 3: Count-up integer counter op_left vs bounded invariant op_right
                            lin_3 = analyze_reg_linear_step(op_left, k_cmp)
                            if lin_3 is not None and lin_3[0] > 0:
                                inc3, d_bef3 = lin_3
                                pib_l = pre_int_bounds(op_left)
                                pib_r = pre_int_bounds(op_right)
                                if pib_l is not None and pib_r is not None:
                                    c_lo, c_hi, _ = pib_l
                                    lim_lo, lim_hi, _ = pib_r
                                    if 0 <= c_lo <= c_hi <= 4096 and 0 <= lim_lo <= lim_hi <= 4096:
                                        if eff_c in ("lt", "lo", "cc") and ((u_before_exit and d_bef3 == inc3) or (not u_before_exit and d_bef3 == 0)):
                                            if lim_hi <= c_lo:
                                                record_M(1 if u_before_exit else 0)
                                            else:
                                                record_M((lim_hi - c_lo + inc3 - 1) // inc3)
                                        elif eff_c in ("le", "ls") and ((u_before_exit and d_bef3 == inc3) or (not u_before_exit and d_bef3 == 0)):
                                            if lim_hi < c_lo:
                                                record_M(1 if u_before_exit else 0)
                                            else:
                                                record_M(((lim_hi - c_lo) // inc3) + 1)
                                        elif eff_c == "ne" and inc3 == 1:
                                            if not u_before_exit and d_bef3 == 0 and c_hi <= lim_lo:
                                                record_M(lim_hi - c_lo)
                                            elif u_before_exit and d_bef3 == 1 and c_hi + 1 <= lim_lo:
                                                record_M(lim_hi - c_lo)

                            # Mode 4: Source pointer op_left vs constant-offset end pointer op_right = op_left_init + K
                            if lin_3 is not None and lin_3[0] > 0:
                                step_src, d_bef4 = lin_3
                                k_diff = prove_preheader_ptr_diff(op_left, op_right)
                                if k_diff is not None and 0 < k_diff <= 4096:
                                    if eff_c == "ne" and (k_diff % step_src) == 0:
                                        if (u_before_exit and d_bef4 == step_src) or (not u_before_exit and d_bef4 == 0):
                                            record_M(k_diff // step_src)
                                    elif eff_c in ("lo", "cc"):
                                        if (u_before_exit and d_bef4 == step_src) or (not u_before_exit and d_bef4 == 0):
                                            record_M((k_diff + step_src - 1) // step_src)

        if best_M is None:
            return None
        if best_M == 0:
            return []

        if r_dst_car is not None:
            # Record post-loop exit stack bounds for carried stack pointers (e.g., memcpy tail copy)
            if exit_bounds_out is not None and best_exit_br is not None:
                k_eb, out_vs = best_exit_br
                om_eb = off_after.get(k_eb, {})
                for r_out, off_eb in om_eb.items():
                    if r_out in REG_IDX and off_eb >= 0:
                        lo_ex = d0_min - ((best_M - 1) * step_dst + off_eb)
                        hi_ex = d0_max
                        for ev_out in out_vs:
                            key_ex = (k_eb, ev_out, r_out)
                            prev_ex = exit_bounds_out.get(key_ex)
                            if prev_ex is None:
                                exit_bounds_out[key_ex] = (hdr, tuple(sorted(back_tails)), lo_ex, hi_ex)
                            else:
                                exit_bounds_out[key_ex] = (
                                    hdr, tuple(sorted(back_tails)),
                                    min(prev_ex[2], lo_ex), max(prev_ex[3], hi_ex),
                                )
            wr_min = d0_min - ((best_M - 1) * step_dst + wr_off_hi)
            wr_max = d0_max - wr_off_lo
            return [(wr_min, wr_max)]

        # Case 2: Loop-local `[sp_const + r_idx << sh]` or register-indexed `[rBase, r_idx, lsl #sh]` store
        base_d_min, base_d_max, r_idx_loc, sh_loc, add_k_loc, disp_loc, neg_loc = local_idx_info
        pib_idx = pre_int_bounds(r_idx_loc)
        binc_idx = analyze_reg_bounded_inc(r_idx_loc, add_k_loc)
        if pib_idx is None or binc_idx is None:
            return None
        i_lo, i_hi, _ = pib_idx
        max_step_i, delta_bef_i = binc_idx
        if i_lo < 0:
            return None
        # Also propagate proved post-loop exit integer bounds for r_idx_loc (e.g. `collect` buf[r3] = 0)
        if exit_bounds_out is not None and best_exit_br is not None:
            k_eb, out_vs = best_exit_br
            binc_ex = analyze_reg_bounded_inc(r_idx_loc, k_eb)
            if binc_ex is not None:
                hi_ex_i = i_hi + (best_M - 1) * binc_ex[0] + binc_ex[1]
                for ev_out in out_vs:
                    key_ex = ("INT", k_eb, ev_out, r_idx_loc)
                    prev_ex = exit_bounds_out.get(key_ex)
                    if prev_ex is None:
                        exit_bounds_out[key_ex] = (hdr, tuple(sorted(back_tails)), i_lo, hi_ex_i)
                    else:
                        exit_bounds_out[key_ex] = (
                            hdr, tuple(sorted(back_tails)),
                            min(prev_ex[2], i_lo), max(prev_ex[3], hi_ex_i),
                        )
        idx_hi_final = i_hi + (best_M - 1) * max_step_i + delta_bef_i
        if neg_loc:
            wr_min_l = base_d_min + (i_lo << sh_loc) - disp_loc - w_bytes
            wr_max_l = base_d_max + (idx_hi_final << sh_loc) - disp_loc
        else:
            wr_max_l = base_d_max - (i_lo << sh_loc) - disp_loc
            wr_min_l = base_d_min - (idx_hi_final << sh_loc) - disp_loc - w_bytes
        return [(wr_min_l, wr_max_l)]

    def store_stack_interval(
        u_idx: int,
        ins: str,
        ops: str,
        mo,
        d_in: int,
        fp_depths: dict,
        val_state: tuple,
        loop_ctx=None,
    ):
        # Item 3: Pure Fail-Closed stack-write depth interval computation across ALL
        # GP and VFP/NEON stores (push/vpush/stm*/vstm*/srs*/vst1..4/str*/strex*/vstr*).
        # Returns list of (lo, hi) stack depth intervals written, OR None (MUST poison LR!).
        intervals = []
        if RE_PUSH.match(ins) or RE_VPUSH.match(ins):
            if d_in == AMBIGUOUS_DEPTH:
                return None
            sz = count_reg_bytes(ins, ops)
            intervals.append((d_in, d_in + sz))
            return intervals
        if RE_SP_BANG.match(ops):
            if d_in == AMBIGUOUS_DEPTH:
                return None
            if RE_STM_DEC.match(ins) or RE_VSTM_DEC.match(ins):
                sz = count_reg_bytes(ins, ops)
                if RE_STM_DA.match(ins):
                    intervals.append((d_in - 4, d_in + sz - 4))
                else:
                    intervals.append((d_in, d_in + sz))
                return intervals
            if RE_SRS_DEC.match(ins):
                intervals.append((d_in, d_in + 8))
                return intervals
            if RE_STM_INC.match(ins) or RE_VSTM_INC.match(ins) or RE_SRS_INC.match(ins):
                sz = 8 if RE_SRS_INC.match(ins) else count_reg_bytes(ins, ops)
                if RE_STM_IB.match(ins):
                    intervals.append((d_in - sz - 4, d_in - 4))
                else:
                    intervals.append((d_in - sz, d_in))
                return intervals
        if RE_STM_DEC.match(ins) or RE_STM_INC.match(ins) or RE_VSTM_DEC.match(ins) or RE_VSTM_INC.match(ins):
            mfr = RE_FIRST_REG.match(ops)
            if mfr:
                rb = norm_reg(mfr.group(1))
                sz = count_reg_bytes(ins, ops)

                def append_stm_for_depth(bd_lo: int, bd_hi: int) -> None:
                    if RE_STM_DEC.match(ins) or RE_VSTM_DEC.match(ins):
                        if RE_STM_DA.match(ins):
                            intervals.append((bd_lo - 4, bd_hi + sz - 4))
                        else:
                            intervals.append((bd_lo, bd_hi + sz))
                    else:
                        if RE_STM_IB.match(ins):
                            intervals.append((bd_lo - sz - 4, bd_hi - 4))
                        else:
                            intervals.append((bd_lo - sz, bd_hi))

                if rb == "r13":
                    if d_in == AMBIGUOUS_DEPTH:
                        return None
                    append_stm_for_depth(d_in, d_in)
                    return intervals
                if rb in fp_depths:
                    fd = fp_depths[rb]
                    append_stm_for_depth(fd, fd)
                    return intervals
                if rb in REG_IDX and val_state is not None:
                    rv_b = val_state[REG_IDX[rb]]
                    if not rv_b.is_stack_ptr():
                        return intervals
                    if not rv_b.is_unbounded_stack_ptr:
                        if rv_b.stack_bounds is not None:
                            append_stm_for_depth(rv_b.stack_bounds[0], rv_b.stack_bounds[1])
                            return intervals
                        sp_el = set_elems(rv_b.stack_ptrs)
                        if sp_el:
                            for dp in sp_el:
                                append_stm_for_depth(dp, dp)
                            return intervals
                    if loop_ctx is not None and (RE_STM_INC.match(ins) or RE_VSTM_INC.match(ins)):
                        v_arr, es_fn, c_succs, c_dom, ex_out = loop_ctx
                        return prove_bounded_loop_store(
                            u_idx, ins, ops, None, rb, sz, True, v_arr, es_fn, c_succs, c_dom, ex_out
                        )
                    return None
        if RE_VST_N.match(ins) and mo is not None:
            rb = mo["base"]
            if rb == "r13":
                if d_in == AMBIGUOUS_DEPTH:
                    return None
                intervals.append((d_in - 64, d_in))
                return intervals
            if rb in fp_depths:
                fd = fp_depths[rb]
                intervals.append((fd - 64, fd))
                return intervals
            if rb in REG_IDX and val_state is not None:
                rv_b = val_state[REG_IDX[rb]]
                if not rv_b.is_stack_ptr():
                    return intervals
                if not rv_b.is_unbounded_stack_ptr:
                    if rv_b.stack_bounds is not None:
                        intervals.append((rv_b.stack_bounds[0] - 64, rv_b.stack_bounds[1]))
                        return intervals
                    sp_el = set_elems(rv_b.stack_ptrs)
                    if sp_el:
                        for dp in sp_el:
                            intervals.append((dp - 64, dp))
                        return intervals
                return None
        if (RE_STORE.match(ins) or RE_STREX.match(ins)) and mo is not None:
            if ins.startswith(("strb", "strbt", "strexb", "stlexb", "stlb")):
                w_bytes = 1
            elif ins.startswith(("strh", "strht", "strexh", "stlexh", "stlh")):
                w_bytes = 2
            elif ins.startswith(("strd", "strexd", "stlexd")) or ins.startswith("vstr.64") or (
                ins.startswith("vstr") and ops.lstrip().startswith("d")
            ):
                w_bytes = 8
            else:
                w_bytes = 4
            rb = mo["base"]
            ea_disp = 0 if mo["wb_kind"] in ("post_imm", "post_reg") else mo["disp"]

            def _extract_sp_info(rname: str):
                if rname == "r13":
                    if d_in == AMBIGUOUS_DEPTH:
                        return True, None, None, True
                    return True, frozenset({d_in}), None, False
                if rname in fp_depths:
                    return True, frozenset({fp_depths[rname]}), None, False
                if rname in REG_IDX and val_state is not None:
                    rv_x = val_state[REG_IDX[rname]]
                    if rv_x.is_stack_ptr():
                        if rv_x.is_unbounded_stack_ptr:
                            return True, None, None, True
                        if rv_x.stack_bounds is not None:
                            return True, None, rv_x.stack_bounds, False
                        if rv_x.stack_ptrs is not TOP_SET and rv_x.stack_ptrs:
                            return True, set_elems(rv_x.stack_ptrs), None, False
                        return True, None, None, True
                return False, None, None, False

            is_stack, sp_set, sp_bounds, unbounded_base = _extract_sp_info(rb)
            eff_idx_r = mo["idx_reg"]
            # Commutative unshifted `[rIdx, rBase]` where rIdx holds the stack pointer!
            if mo["off_kind"] != "imm" and not mo["shifted"] and not mo["neg_idx"] and eff_idx_r is not None:
                idx_is_sp, idx_sp_set, idx_sp_b, idx_unb = _extract_sp_info(eff_idx_r)
                if idx_is_sp:
                    if is_stack:
                        return None
                    is_stack, sp_set, sp_bounds, unbounded_base = idx_is_sp, idx_sp_set, idx_sp_b, idx_unb
                    eff_idx_r = rb

            if is_stack:
                if mo["off_kind"] == "imm":
                    if not unbounded_base:
                        if sp_set:
                            for dp in sp_set:
                                hi = dp - ea_disp
                                intervals.append((hi - w_bytes, hi))
                            return intervals
                        if sp_bounds is not None:
                            intervals.append((sp_bounds[0] - ea_disp - w_bytes, sp_bounds[1] - ea_disp))
                            return intervals
                    if loop_ctx is not None and rb in REG_IDX:
                        v_arr, es_fn, c_succs, c_dom, ex_out = loop_ctx
                        return prove_bounded_loop_store(
                            u_idx, ins, ops, mo, rb, w_bytes, False, v_arr, es_fn, c_succs, c_dom, ex_out
                        )
                    return None
                else:
                    if unbounded_base:
                        return None
                    idx_r = eff_idx_r
                    rv_idx = val_state[REG_IDX[idx_r]] if (idx_r is not None and idx_r in REG_IDX and val_state is not None) else None
                    idx_scale = None
                    if not mo["shifted"]:
                        idx_scale = 1
                    elif mo["shift_kind"] == "lsl" and 0 <= mo["shift_imm"] <= 4:
                        idx_scale = 1 << mo["shift_imm"]
                    eff_ib = rv_idx.int_bounds if rv_idx is not None else None
                    if idx_r is not None and u_idx not in ro_guard_invalid:
                        _, _, _, _, _, _, is_th_u, cond_st_u, _, _ = parsed_insns[u_idx]
                        if cond_st_u in ("ls", "lo", "cc"):
                            g_st = find_unsigned_guard(u_idx, idx_r, cond_st_u, allow_it=is_th_u)
                            if g_st is not None:
                                ro_guard_windows[u_idx] = (g_st[0], u_idx)
                                g_hi = g_st[1]
                                if eff_ib is not None:
                                    nlo = max(0, eff_ib[0])
                                    nhi = min(g_hi, eff_ib[1])
                                    eff_ib = (nlo, nhi) if nlo <= nhi else (0, g_hi)
                                else:
                                    eff_ib = (0, g_hi)
                    if sp_set and eff_ib is not None and eff_ib[1] <= MAX_INT_BOUND and idx_scale is not None:
                        ib_lo, ib_hi = eff_ib
                        off_lo = ib_lo * idx_scale
                        off_hi = ib_hi * idx_scale
                        for dp in sp_set:
                            if mo["neg_idx"]:
                                hi = dp + off_hi
                                lo = dp + off_lo - w_bytes
                            else:
                                hi = dp - off_lo
                                lo = dp - off_hi - w_bytes
                            intervals.append((lo, hi))
                        return intervals
                    if sp_bounds is not None and eff_ib is not None and eff_ib[1] <= MAX_INT_BOUND and idx_scale is not None:
                        ib_lo, ib_hi = eff_ib
                        off_lo = ib_lo * idx_scale
                        off_hi = ib_hi * idx_scale
                        if mo["neg_idx"]:
                            intervals.append((sp_bounds[0] + off_lo - w_bytes, sp_bounds[1] + off_hi))
                        else:
                            intervals.append((sp_bounds[0] - off_hi - w_bytes, sp_bounds[1] - off_lo))
                        return intervals
                    if loop_ctx is not None and idx_r in REG_IDX and idx_scale is not None:
                        bd_lo_s = sp_bounds[0] if sp_bounds is not None else (min(sp_set) if sp_set else None)
                        bd_hi_s = sp_bounds[1] if sp_bounds is not None else (max(sp_set) if sp_set else None)
                        if bd_lo_s is not None:
                            sh_s_idx = idx_scale.bit_length() - 1
                            v_arr, es_fn, c_succs, c_dom, ex_out = loop_ctx
                            return prove_bounded_loop_store(
                                u_idx, ins, ops, mo, rb, w_bytes, False, v_arr, es_fn, c_succs, c_dom, ex_out,
                                reg_idx_spec=(bd_lo_s, bd_hi_s, idx_r, sh_s_idx, u_idx, 0, bool(mo["neg_idx"])),
                            )
                    return None
        return intervals

    def compute_lr_save_slot(ins: str, ops: str, mo, d_in: int, fp_depths: dict, st_in: tuple | None = None) -> int | None:
        if d_in == AMBIGUOUS_DEPTH:
            return None
        if RE_PUSH.match(ins) or (RE_STM_DEC.match(ins) and RE_SP_BANG.match(ops)):
            regs_sorted = sorted_gp_reg_list(ops)
            if "r14" not in regs_sorted or (st_in is not None and not st_in[13].is_pure_entry_lr()):
                return None
            k_tot = len(regs_sorted)
            pos = regs_sorted.index("r14")
            if RE_STM_DA.match(ins):
                slot_d = d_in + 4 * (k_tot - 1 - pos)
            else:
                slot_d = d_in + 4 * (k_tot - pos)
            return slot_d if slot_d >= 4 else None
        if RE_STR32.match(ins) and mo is not None and len(mo["pre_regs"]) == 1 and mo["off_kind"] == "imm":
            r_src = mo["pre_regs"][0]
            if st_in is not None:
                if r_src not in REG_IDX or not st_in[REG_IDX[r_src]].is_pure_entry_lr():
                    return None
            elif r_src != "r14":
                return None
            rb = mo["base"]
            if rb == "r13":
                if mo["wb_kind"] == "pre_imm" and mo["disp"] < 0:
                    slot_d = d_in + (-mo["disp"])
                    return slot_d if slot_d >= 4 else None
                if mo["wb_kind"] is None and mo["disp"] >= 0:
                    slot_d = d_in - mo["disp"]
                    return slot_d if slot_d >= 4 else None
            elif rb in fp_depths and mo["wb_kind"] is None:
                slot_d = fp_depths[rb] - mo["disp"]
                return slot_d if slot_d >= 4 else None
        return None

    def compute_stack_load_slot(ins: str, ops: str, mo, target_reg: str, d_in: int, fp_depths: dict):
        # Returns (slot_d, ret_pop_bytes) or (None, 0)
        if RE_POP.match(ins) or (RE_LDM.match(ins) and not RE_LDM_DEC.match(ins) and RE_SP_BANG.match(ops)):
            if d_in == AMBIGUOUS_DEPTH:
                return None, 0
            regs_sorted = sorted_gp_reg_list(ops)
            if target_reg not in regs_sorted:
                return None, 0
            pos = regs_sorted.index(target_reg)
            pop_bytes = 4 * len(regs_sorted)
            if RE_LDM_IB.match(ins):
                slot_d = d_in - 4 * (pos + 1)
            else:
                slot_d = d_in - 4 * pos
            return slot_d, pop_bytes
        if RE_LDR32.match(ins) and mo is not None and mo["pre_regs"] == [target_reg] and mo["off_kind"] == "imm":
            rb = mo["base"]
            if rb == "r13":
                if d_in == AMBIGUOUS_DEPTH:
                    return None, 0
                if mo["wb_kind"] == "post_imm":
                    return d_in, mo["wb_imm"]
                if mo["wb_kind"] in (None, "pre_imm"):
                    return d_in - mo["disp"], 0
            elif rb in fp_depths:
                if mo["wb_kind"] == "post_imm":
                    return fp_depths[rb], 0
                if mo["wb_kind"] in (None, "pre_imm"):
                    return fp_depths[rb] - mo["disp"], 0
        return None, 0

    entry_state = tuple(
        VAL_ENTRY_LR if r == "r14" else VAL_UNRES
        for r in TRACKED_REGS
    )

    known_D_lr = None
    poisoned_lr = False
    mutated_tables = set()
    ro_guard_invalid = set()
    cmp_ref_invalid = set()  # (win_start, branch_idx)
    proved_loop_exit_bounds = {}  # (k_br, exit_v, r_out) -> (hdr, back_tails, d_lo, d_hi)
    proved_loop_header_bounds = {}  # (hdr, r_reg) -> (back_tails_tuple, kind_str, lo_v, hi_v)
    call_clobbered_fp_regs = set()
    restart_needed = True

    # Identify entry-pushed callee-saved register slots for AAPCS slot-integrity feedback
    entry_cs_push_indices = set()
    entry_cs_slots = {}  # reg -> depth_from_sp_entry
    _cs_d = 0
    for _ci in range(n):
        if is_data[_ci]:
            break
        _, _, _cins, _cops, _, _, _, _ccond, _cw, _cmo = parsed_insns[_ci]
        if _ci > 0 and _ci in base_target_indices:
            break
        if (RE_PUSH.match(_cins) or (RE_STM_DEC.match(_cins) and RE_SP_BANG.match(_cops))) and is_uncond(_ccond):
            _rs = sorted_gp_reg_list(_cops)
            _kt = len(_rs)
            _has_cs = any(_rn in CALLEE_SAVED_REGS for _rn in _rs)
            if _has_cs:
                entry_cs_push_indices.add(_ci)
                for _pos, _rn in enumerate(_rs):
                    if _rn in CALLEE_SAVED_REGS and _rn not in entry_cs_slots:
                        _sd = _cs_d + 4 * (_kt - 1 - _pos) if RE_STM_DA.match(_cins) else _cs_d + 4 * (_kt - _pos)
                        if _sd >= 4:
                            entry_cs_slots[_rn] = _sd
                break
            # Allow variadic `push {r0, r1, r2, r3}` before `push {r4.., lr}`
            _cs_d += alloc_bytes[_ci]
            continue
        if (
            is_uncond(_ccond) and RE_STR32.match(_cins) and _cmo is not None
            and _cmo["base"] == "r13" and _cmo["wb_kind"] == "pre_imm" and _cmo["disp"] < 0
            and len(_cmo["pre_regs"]) == 1 and _cmo["pre_regs"][0] in CALLEE_SAVED_REGS
        ):
            _rn = _cmo["pre_regs"][0]
            _sd = _cs_d + (-_cmo["disp"])
            if _sd >= 4:
                entry_cs_push_indices.add(_ci)
                entry_cs_slots[_rn] = _sd
            break
        if (
            RE_BL.match(_cins) or RE_BLX.match(_cins)
            or RE_TB.match(_cins) or RE_RFE.match(_cins) or alloc_bytes[_ci] != 0 or free_bytes[_ci] != 0
        ):
            break
        if RE_BX.match(_cins):
            if is_uncond(_ccond):
                break
            # Allow conditional early-exit `bxeq lr`
            continue
        if RE_BRANCH.match(_cins) or RE_CBZ.match(_cins):
            if RE_BRANCH.match(_cins) and is_uncond(_ccond):
                break
            if any(t <= _ci for t in direct_targets[_ci]):
                break
        if _cw & CALLEE_SAVED_REGS:
            break

    # Outer restart loop (strictly bounded and monotone; Fail-Closed if exhausted).
    for _outer_iter in range(MAX_OUTER_RESTARTS):
        val_in = [None] * n
        slot_in = [None] * n
        escaped_in = [False] * n
        depths_in = [None] * n
        in_local_subframe = [False] * n
        reachable = [False] * n
        dyn_succs = [set() for _ in range(n)]
        fn_addr_taken_targets = set()
        fn_escaped_or_gpr_code_targets = set()
        fn_mem_escaped_code_targets = set()
        stack_code_ptrs = {}  # slot_d -> set[int]
        caller_lr_saves = {}  # u -> slot_d
        blx_resolved_edges = [set() for _ in range(n)]
        ro_guard_windows = {}  # load_u -> (guard_idx, load_u)
        cmp_ref_windows = set()  # (win_start, branch_idx)
        pic_add_pc_resolved = [False] * n

        def eval_data_table_load(u_idx: int, rv_b: RegVal, mo_u, st_in: tuple, cond_s: str, is_thumb_u: bool):
            # Item 1: Pure Fail-Closed Case A1/A2 read-only jump-table evaluator.
            # Case B (unguarded exemption) & unbounded table_bases are DELETED!
            load_disp = 0 if mo_u["wb_kind"] in ("post_imm", "post_reg") else mo_u["disp"]
            c_p = set()
            p_o = set()

            def _verify_slice_slots(dsec: str, base_vma: int, stride: int, max_idx: int) -> bool:
                if not is_ro_data_sec(dsec) or is_writable_sec(dsec):
                    return False
                entry_s = data_sec_map.get(dsec)
                if entry_s is None:
                    return False
                bnds = get_table_bounds(dsec, base_vma)
                if bnds is not None and (dsec, bnds[2], bnds[3]) in mutated_tables:
                    return False
                dsec_vma, dsec_bytes = entry_s
                abs_ok = True
                abs_any = False
                local_cp = set()
                for k_slot in range(max_idx + 1):
                    slot_vma = to_u32(base_vma + k_slot * stride)
                    ti = verify_ro_slot_abs(dsec, dsec_vma, dsec_bytes, slot_vma)
                    if ti is not None:
                        local_cp.add(ti)
                        abs_any = True
                    else:
                        abs_ok = False
                if abs_ok and local_cp:
                    c_p.update(local_cp)
                    return True
                if not abs_any and all(
                    verify_ro_slot_rel32(dsec, dsec_vma, dsec_bytes, to_u32(base_vma + k_slot * stride))
                    for k_slot in range(max_idx + 1)
                ):
                    p_o.add(("GUARDED_PIC", dsec, base_vma, stride, max_idx))
                    return True
                return False

            # Form A1: Exact unoffset RO base + bounded register index [rBase, rIdx[, lsl #sh]]
            if mo_u["off_kind"] == "reg" and mo_u["idx_reg"] is not None and not mo_u["neg_idx"]:
                exact_bases, ok_exact = extract_exact_ro_bases(rv_b, 0)
                if ok_exact and exact_bases:
                    init_stride = None
                    if not mo_u["shifted"]:
                        init_stride = 1
                    elif mo_u["shift_kind"] == "lsl" and 0 <= mo_u["shift_imm"] <= 3:
                        init_stride = 1 << mo_u["shift_imm"]
                    if init_stride is not None:
                        guard_info = None
                        guard_is_lattice = False
                        idx_lo_shift = 0
                        if u_idx not in ro_guard_invalid:
                            guard_info = find_unsigned_guard_for_load(
                                u_idx, mo_u["idx_reg"], cond_s, is_thumb_u, init_stride
                            )
                        if guard_info is None and st_in is not None and mo_u["idx_reg"] in REG_IDX:
                            rv_idx_e = st_in[REG_IDX[mo_u["idx_reg"]]]
                            if rv_idx_e.int_bounds is not None:
                                ib_lo, ib_hi = rv_idx_e.int_bounds
                                sc_e = rv_idx_e.int_scale
                                eff_st = sc_e * init_stride
                                if (
                                    0 <= ib_lo <= ib_hi <= MAX_INT_BOUND
                                    and (ib_lo % sc_e) == 0 and (ib_hi % sc_e) == 0
                                    and eff_st in (1, 2, 4, 8)
                                ):
                                    k_hi_e = (ib_hi - ib_lo) // sc_e
                                    if 0 <= k_hi_e <= 4096:
                                        guard_info = (-1, k_hi_e, eff_st)
                                        idx_lo_shift = ib_lo * init_stride
                                        guard_is_lattice = True
                        if guard_info is not None:
                            guard_idx, max_idx, stride = guard_info
                            if not guard_is_lattice and guard_idx >= 0:
                                ro_guard_windows[u_idx] = (guard_idx, u_idx)
                            all_ok = all(
                                _verify_slice_slots(dsec, to_u32(ev + idx_lo_shift), stride, max_idx)
                                for dsec, ev in exact_bases
                            )
                            if all_ok:
                                fn_addr_taken_targets.update(c_p)
                                return frozenset(c_p), frozenset(p_o), False

            # Form A2: Constant displacement [rSlice, #disp] on pure bounded_table_slices
            if (
                mo_u["off_kind"] == "imm"
                and rv_b.bounded_table_slices
                and not rv_b.has_unresolved and not rv_b.has_caller_lr
                and not rv_b.code_ptrs and not rv_b.pic_offs
                and not rv_b.const_vals and not rv_b.reloc_refs
            ):
                slices = set_elems(rv_b.bounded_table_slices)
                all_ok = bool(slices)
                for dsec, base_vma, stride, idx_lo, idx_hi in slices:
                    if not (0 <= idx_lo <= idx_hi <= 4096):
                        all_ok = False
                        break
                    # Conservative 0 .. idx_hi coverage on base_vma + load_disp + k * stride
                    if not _verify_slice_slots(dsec, to_u32(base_vma + load_disp), stride, idx_hi):
                        all_ok = False
                        break
                if all_ok:
                    fn_addr_taken_targets.update(c_p)
                    return frozenset(c_p), frozenset(p_o), False

            # Fail-Closed fallback: unguarded / double-indexed / writable / non-slice load!
            any_refs = extract_any_data_refs(rv_b, load_disp if mo_u["off_kind"] == "imm" else 0)
            if rv_b.is_data_ptr or any_refs:
                c_p |= scan_all_data_code_ptrs()
                for dsec, ev in any_refs:
                    sc = scan_data_table(dsec, ev)
                    if sc is not None:
                        c_p |= sc[1]
            fn_addr_taken_targets.update(c_p)
            fn_escaped_or_gpr_code_targets.update(c_p)
            return frozenset(c_p), EMPTY_FS, True

        def eval_ldr_pc_base(u_idx: int, rv_b: RegVal, mo_u, st_in: tuple, cond_s: str, is_thumb_u: bool):
            t_abs, _p_o, unres_f = eval_data_table_load(u_idx, rv_b, mo_u, st_in, cond_s, is_thumb_u)
            return t_abs, unres_f

        def _pred_clauses(pb) -> list:
            if pb is None:
                return []
            if isinstance(pb, tuple) and pb and pb[0] == "AND":
                res_cl = []
                for sub_c in pb[1:]:
                    res_cl.extend(_pred_clauses(sub_c))
                return res_cl
            return [pb]

        def _pred_all_nz_true(pb) -> bool:
            cls = _pred_clauses(pb)
            return bool(cls) and all(c[3] is True for c in cls)

        def _pred_uses_reg(pb, written_regs) -> bool:
            for c in _pred_clauses(pb):
                if c[0] in ("REL_NN_LT", "REL_NN_LE"):
                    if c[1] in written_regs or c[2] in written_regs:
                        return True
                elif c[0] in written_regs:
                    return True
            return False

        def _pred_uses_slot(pb, intervals) -> bool:
            for c in _pred_clauses(pb):
                if isinstance(c[0], tuple) and len(c[0]) == 2 and c[0][0] == "SLOT":
                    if intervals is None or any(lo_w < c[0][1] and hi_w > c[0][1] - 4 for lo_w, hi_w in intervals):
                        return True
            return False

        def _clear_pred_for_written(out_l: list, written_regs) -> None:
            if not written_regs:
                return
            for idx_r in range(14):
                rv_r = out_l[idx_r]
                if rv_r.pred_bounds is not None and _pred_uses_reg(rv_r.pred_bounds, written_regs):
                    out_l[idx_r] = make_val(
                        has_unresolved=rv_r.has_unresolved,
                        has_entry_lr=rv_r.has_entry_lr,
                        has_restored_lr=rv_r.has_restored_lr,
                        code_ptrs=rv_r.code_ptrs,
                        const_vals=rv_r.const_vals,
                        reloc_refs=rv_r.reloc_refs,
                        bounded_table_slices=rv_r.bounded_table_slices,
                        pic_offs=rv_r.pic_offs,
                        stack_ptrs=rv_r.stack_ptrs,
                        stack_bounds=rv_r.stack_bounds,
                        is_unbounded_stack_ptr=rv_r.is_unbounded_stack_ptr,
                        int_bounds=rv_r.int_bounds,
                        int_scale=rv_r.int_scale,
                        is_nonneg=rv_r.is_nonneg,
                        is_nonzero=rv_r.is_nonzero,
                        slot_origin=rv_r.slot_origin,
                        pred_bounds=None,
                        is_data_ptr=rv_r.is_data_ptr,
                    )

        def _clear_slot_origins(out_l: list, intervals=None) -> None:
            for idx_r in range(14):
                rv_r = out_l[idx_r]
                sd = rv_r.slot_origin
                pb = rv_r.pred_bounds
                kill_sd = (
                    sd is not None
                    and (intervals is None or any(lo_w < sd and hi_w > sd - 4 for lo_w, hi_w in intervals))
                )
                kill_pb = (pb is not None and _pred_uses_slot(pb, intervals))
                if not kill_sd and not kill_pb:
                    continue
                out_l[idx_r] = make_val(
                    has_unresolved=rv_r.has_unresolved,
                    has_entry_lr=rv_r.has_entry_lr,
                    has_restored_lr=rv_r.has_restored_lr,
                    code_ptrs=rv_r.code_ptrs,
                    const_vals=rv_r.const_vals,
                    reloc_refs=rv_r.reloc_refs,
                    bounded_table_slices=rv_r.bounded_table_slices,
                    pic_offs=rv_r.pic_offs,
                    stack_ptrs=rv_r.stack_ptrs,
                    stack_bounds=rv_r.stack_bounds,
                    is_unbounded_stack_ptr=rv_r.is_unbounded_stack_ptr,
                    int_bounds=rv_r.int_bounds,
                    int_scale=rv_r.int_scale,
                    is_nonneg=rv_r.is_nonneg,
                    is_nonzero=rv_r.is_nonzero,
                    slot_origin=None if kill_sd else sd,
                    pred_bounds=None if kill_pb else pb,
                    is_data_ptr=rv_r.is_data_ptr,
                )

        # Item 2: Unified compare-refinement with single-entry dominance windows,
        # strict forward single-pass live_aliases, signed nonneg & dual-reg guards.
        def _forward_live_aliases(start_k: int, end_idx: int, seed_reg: str, skip_cond: str | None = None) -> set[str] | None:
            live = {seed_reg}
            for k in range(start_k + 1, end_idx):
                if is_data[k]:
                    return None
                _, k_raw, ki, k_ops, _, _, _, k_cond, k_wregs, _ = parsed_insns[k]
                if RE_IT.match(ki):
                    continue
                if (
                    RE_BRANCH.match(ki) or RE_CBZ.match(ki) or RE_BX.match(ki)
                    or RE_TB.match(ki) or RE_RFE.match(ki) or RE_BL.match(ki)
                    or RE_BLX.match(ki) or RE_SVC.match(ki)
                    or insn_modifies_flags(ki, k_raw, k_ops)
                ):
                    return None
                # An instruction predicated on `skip_cond` CANNOT execute on the `~skip_cond` edge!
                if skip_cond is not None and k_cond == skip_cond:
                    continue
                mmov = RE_MOV.match(ki)
                if mmov and mmov.group(1) == "mov" and is_uncond(k_cond):
                    mmr = RE_MOV_REG.match(k_ops)
                    if mmr:
                        dm, sm = norm_reg(mmr.group(1)), norm_reg(mmr.group(2))
                        if sm in live:
                            if dm in REG_IDX:
                                live.add(dm)
                        else:
                            live.discard(dm)
                        if not live:
                            return None
                        continue
                # Any other instruction (including conditional mov<cc>) discards all written regs
                for wr in k_wregs:
                    live.discard(wr)
                if not live:
                    return None
            return {r for r in live if r in REG_IDX}

        def find_cmp_cond_refinement(ref_idx: int, br_cond: str, reg_window_end: int | None = None):
            # Returns list of (side, reg, kind, payload) where side in ("taken", "fallthrough"),
            # and registers (win_start, win_end) in cmp_ref_windows.
            if br_cond not in INVERT_COND:
                return None
            win_end = ref_idx if reg_window_end is None else reg_window_end

            # Scan backward (up to 16 insns) to find controlling compare instruction(s)
            k2 = None
            k = ref_idx - 1
            steps = 0
            while k >= 0 and steps < 16:
                steps += 1
                if is_data[k]:
                    return None
                _, k_raw, ki, k_ops, _, _, _, k_cond, _, _ = parsed_insns[k]
                if RE_IT.match(ki):
                    k -= 1
                    continue
                if (
                    RE_BRANCH.match(ki) or RE_CBZ.match(ki) or RE_BX.match(ki)
                    or RE_TB.match(ki) or RE_RFE.match(ki) or RE_BL.match(ki)
                    or RE_BLX.match(ki) or RE_SVC.match(ki)
                ):
                    return None
                if insn_modifies_flags(ki, k_raw, k_ops):
                    k2 = k
                    break
                k -= 1
            if k2 is None or val_in[k2] is None:
                return None

            _, k2_raw, k2_ins, k2_ops, _, _, _, k2_cond, _, _ = parsed_insns[k2]
            st_k2 = val_in[k2]
            win_start = k2
            actions = []  # (side, reg, kind, payload)

            # Pattern A: ARM/Thumb-2 conditional compare `cmp rX, #0; cmpge/cmppl rBound, rX`
            mcmp2 = RE_CMP.match(k2_ins)
            if mcmp2 and k2_cond in ("ge", "pl"):
                mcr2 = RE_CMP_REG.match(k2_ops)
                if mcr2:
                    r_bnd, r_x = norm_reg(mcr2.group(1)), norm_reg(mcr2.group(2))
                    if r_bnd in REG_IDX and r_x in REG_IDX and r_bnd != r_x:
                        # Look backward from k2 - 1 for unconditional `cmp rX, #0` (or `tst rX, rX`)
                        k1 = None
                        p = k2 - 1
                        p_st = 0
                        while p >= 0 and p_st < 8:
                            p_st += 1
                            if is_data[p]:
                                break
                            _, p_raw, pi, p_ops, _, _, _, p_cond, p_wregs, _ = parsed_insns[p]
                            if RE_IT.match(pi):
                                p -= 1
                                continue
                            if (
                                RE_BRANCH.match(pi) or RE_CBZ.match(pi) or RE_BX.match(pi)
                                or RE_TB.match(pi) or RE_RFE.match(pi) or RE_BL.match(pi)
                                or RE_BLX.match(pi) or RE_SVC.match(pi)
                            ):
                                break
                            if insn_modifies_flags(pi, p_raw, p_ops):
                                if is_uncond(p_cond):
                                    if RE_CMP.match(pi):
                                        mc0 = RE_CMP_ANY_IMM.match(p_ops)
                                        if mc0 and norm_reg(mc0.group(1)) == r_x and int(mc0.group(2), 0) == 0:
                                            k1 = p
                                    elif RE_TST.match(pi):
                                        mt0 = RE_CMP_REG.match(p_ops)
                                        if mt0 and norm_reg(mt0.group(1)) == r_x and norm_reg(mt0.group(2)) == r_x:
                                            k1 = p
                                break
                            if r_x in p_wregs:
                                break
                            p -= 1
                        if k1 is not None and (k1, win_end) not in cmp_ref_invalid:
                            rv_bnd = st_k2[REG_IDX[r_bnd]]
                            side_a = None
                            is_strict_a = False
                            if br_cond == "gt":
                                side_a, is_strict_a = "taken", True
                            elif br_cond == "le":
                                side_a, is_strict_a = "fallthrough", True
                            elif br_cond == "ge":
                                side_a, is_strict_a = "taken", False
                            elif br_cond == "lt":
                                side_a, is_strict_a = "fallthrough", False
                            if side_a is not None:
                                if rv_bnd.int_bounds is not None and 0 <= rv_bnd.int_bounds[1] <= 4096:
                                    hi_x = rv_bnd.int_bounds[1] - (1 if is_strict_a else 0)
                                    aliases = _forward_live_aliases(k2, ref_idx, r_x)
                                    if hi_x < 0:
                                        actions.append((side_a, None, "dead", None))
                                        cmp_ref_windows.add((k1, win_end))
                                        return (k1, actions)
                                    if aliases:
                                        for ra in aliases:
                                            actions.append((side_a, ra, "bounds", (0, hi_x)))
                                        cmp_ref_windows.add((k1, win_end))
                                        return (k1, actions)
                                else:
                                    aliases_x = _forward_live_aliases(k2, ref_idx, r_x)
                                    aliases_b = _forward_live_aliases(k2, ref_idx, r_bnd)
                                    if aliases_x and aliases_b and r_x in aliases_x and r_bnd in aliases_b:
                                        rel_k = "rel_nn_lt" if is_strict_a else "rel_nn_le"
                                        actions.append((side_a, r_x, rel_k, r_bnd))
                                        cmp_ref_windows.add((k1, win_end))
                                        return (k1, actions)
                return None

            # Pattern A2: ARM/Thumb-2 conditional compare `cmp rX, #K; cmpls/cmplo/cmpcc rX, rB`
            # If rX >u K (for ls) or rX >=u K (for lo/cc), the conditional cmp does NOT run,
            # leaving C=1 (and Z=0 for >u) so bcs/bhs (and bhi for ls) is TAKEN.
            # Hence on bcs/bhs fallthrough (or bcc/blo taken), rX <=u K (or rX <u K) ALWAYS holds!
            if mcmp2 and k2_cond in ("ls", "lo", "cc"):
                mcr_u = RE_CMP_REG.match(k2_ops)
                mci_u = RE_CMP_ANY_IMM.match(k2_ops) if not mcr_u else None
                if mcr_u or mci_u:
                    r_xu = norm_reg((mcr_u or mci_u).group(1))
                    if r_xu in REG_IDX:
                        k1_u = None
                        k_bound = None
                        p_u = k2 - 1
                        p_stu = 0
                        while p_u >= 0 and p_stu < 8:
                            p_stu += 1
                            if is_data[p_u]:
                                break
                            _, pu_raw, pu_i, pu_ops, _, _, _, pu_cond, pu_wr, _ = parsed_insns[p_u]
                            if RE_IT.match(pu_i):
                                p_u -= 1
                                continue
                            if (
                                RE_BRANCH.match(pu_i) or RE_CBZ.match(pu_i) or RE_BX.match(pu_i)
                                or RE_TB.match(pu_i) or RE_RFE.match(pu_i) or RE_BL.match(pu_i)
                                or RE_BLX.match(pu_i) or RE_SVC.match(pu_i)
                            ):
                                break
                            if insn_modifies_flags(pu_i, pu_raw, pu_ops):
                                ci_u = extract_cmp_imm(p_u, r_xu)
                                if ci_u is not None and 0 <= ci_u[1] <= 4096:
                                    k1_u, k_bound = ci_u
                                break
                            if r_xu in pu_wr:
                                break
                            p_u -= 1
                        if k1_u is not None and k_bound is not None and (k1_u, win_end) not in cmp_ref_invalid:
                            side_u2 = None
                            hi_u2 = None
                            if k2_cond == "ls":
                                if br_cond in ("cs", "hs", "hi"):
                                    side_u2, hi_u2 = "fallthrough", k_bound
                                elif br_cond in ("cc", "lo", "ls"):
                                    side_u2, hi_u2 = "taken", k_bound
                            else:
                                if br_cond in ("cs", "hs"):
                                    side_u2, hi_u2 = "fallthrough", k_bound - 1
                                elif br_cond in ("cc", "lo"):
                                    side_u2, hi_u2 = "taken", k_bound - 1
                            if side_u2 is not None and hi_u2 >= 0:
                                sk_u2 = br_cond if side_u2 == "fallthrough" else INVERT_COND.get(br_cond)
                                aliases_u2 = _forward_live_aliases(k2, ref_idx, r_xu, skip_cond=sk_u2)
                                if aliases_u2:
                                    for ra_u2 in aliases_u2:
                                        actions.append((side_u2, ra_u2, "bounds", (0, hi_u2)))
                                    cmp_ref_windows.add((k1_u, win_end))
                                    return (k1_u, actions)
                return None

            # Pattern A3: ARM/Thumb-2 signed conditional compare `cmp rA, #K1; cmple/cmplt rB, #K2`
            # When `ble`/`blt` is taken (or `bgt`/`bge` falls through), BOTH rA <= K1 (or < K1) AND
            # rB <= K2 (or < K2) MUST hold (provided rA/rB are ALREADY proven non-negative)!
            if mcmp2 and k2_cond in ("le", "lt") and br_cond in ("le", "lt", "gt", "ge"):
                mci_s2 = RE_CMP_ANY_IMM.match(k2_ops)
                if mci_s2:
                    r_sb = norm_reg(mci_s2.group(1))
                    k2_lim = int(mci_s2.group(2), 0)
                    if r_sb in REG_IDX and 0 <= k2_lim <= 4096:
                        k1_s = None
                        r_sa = None
                        k1_lim = None
                        p_s2 = k2 - 1
                        p_sts = 0
                        while p_s2 >= 0 and p_sts < 8:
                            p_sts += 1
                            if is_data[p_s2]:
                                break
                            _, ps_raw, ps_i, ps_ops, _, _, _, ps_cond, _, _ = parsed_insns[p_s2]
                            if RE_IT.match(ps_i):
                                p_s2 -= 1
                                continue
                            if (
                                RE_BRANCH.match(ps_i) or RE_CBZ.match(ps_i) or RE_BX.match(ps_i)
                                or RE_TB.match(ps_i) or RE_RFE.match(ps_i) or RE_BL.match(ps_i)
                                or RE_BLX.match(ps_i) or RE_SVC.match(ps_i)
                            ):
                                break
                            if insn_modifies_flags(ps_i, ps_raw, ps_ops):
                                if is_uncond(ps_cond) and RE_CMP.match(ps_i):
                                    mci_s1 = RE_CMP_ANY_IMM.match(ps_ops)
                                    if mci_s1:
                                        r_sa = norm_reg(mci_s1.group(1))
                                        k1_lim = int(mci_s1.group(2), 0)
                                        if r_sa in REG_IDX and 0 <= k1_lim <= 4096:
                                            k1_s = p_s2
                                break
                            p_s2 -= 1
                        if k1_s is not None and (k1_s, win_end) not in cmp_ref_invalid:
                            side_s3 = None
                            hi_b3 = None
                            hi_a3 = k1_lim if k2_cond == "le" else (k1_lim - 1)
                            if k2_cond == "le":
                                if br_cond == "le":
                                    side_s3, hi_b3 = "taken", k2_lim
                                elif br_cond == "gt":
                                    side_s3, hi_b3 = "fallthrough", k2_lim
                                elif br_cond == "lt":
                                    side_s3, hi_b3 = "taken", k2_lim - 1
                                elif br_cond == "ge":
                                    side_s3, hi_b3 = "fallthrough", k2_lim - 1
                            else:
                                if br_cond == "lt":
                                    side_s3, hi_b3 = "taken", k2_lim - 1
                                elif br_cond == "ge":
                                    side_s3, hi_b3 = "fallthrough", k2_lim - 1
                            if side_s3 is not None and hi_b3 is not None and hi_b3 >= 0 and hi_a3 >= 0:
                                if st_k2[REG_IDX[r_sb]].is_nonneg:
                                    al_b3 = _forward_live_aliases(k2, ref_idx, r_sb)
                                    if al_b3:
                                        for rb3 in al_b3:
                                            actions.append((side_s3, rb3, "bounds", (0, hi_b3)))
                                if val_in[k1_s] is not None and val_in[k1_s][REG_IDX[r_sa]].is_nonneg:
                                    al_a3 = _forward_live_aliases(k1_s, ref_idx, r_sa)
                                    if al_a3:
                                        for ra3 in al_a3:
                                            actions.append((side_s3, ra3, "bounds", (0, hi_a3)))
                                if actions:
                                    cmp_ref_windows.add((k1_s, win_end))
                                    return (k1_s, actions)
                return None

            if not is_uncond(k2_cond):
                return None

            # Pattern B: Unconditional `tst rX, rX`
            if RE_TST.match(k2_ins):
                mt_r = RE_CMP_REG.match(k2_ops)
                if mt_r and norm_reg(mt_r.group(1)) == norm_reg(mt_r.group(2)):
                    r_g = norm_reg(mt_r.group(1))
                    if r_g in REG_IDX and (k2, win_end) not in cmp_ref_invalid:
                        aliases = _forward_live_aliases(k2, ref_idx, r_g)
                        if aliases:
                            if br_cond == "mi":
                                for ra in aliases:
                                    actions.append(("fallthrough", ra, "nonneg", None))
                            elif br_cond == "pl":
                                for ra in aliases:
                                    actions.append(("taken", ra, "nonneg", None))
                            elif br_cond == "eq":
                                for ra in aliases:
                                    actions.append(("taken", ra, "bounds", (0, 0)))
                                    actions.append(("fallthrough", ra, "nonzero", None))
                            elif br_cond == "ne":
                                for ra in aliases:
                                    actions.append(("fallthrough", ra, "bounds", (0, 0)))
                                    actions.append(("taken", ra, "nonzero", None))
                            if actions:
                                cmp_ref_windows.add((k2, win_end))
                                return (k2, actions)
                return None

            # Pattern C: Unconditional `cmn rX, #1` (equivalent to `cmp rX, #-1`)
            if RE_CMN.match(k2_ins):
                mc_n = RE_CMP_IMM.match(k2_ops)
                if mc_n and int(mc_n.group(2), 0) == 1:
                    r_g = norm_reg(mc_n.group(1))
                    if r_g in REG_IDX and (k2, win_end) not in cmp_ref_invalid:
                        aliases = _forward_live_aliases(k2, ref_idx, r_g)
                        if aliases:
                            if br_cond == "gt":
                                for ra in aliases:
                                    actions.append(("taken", ra, "nonneg", None))
                            elif br_cond == "le":
                                for ra in aliases:
                                    actions.append(("fallthrough", ra, "nonneg", None))
                            if actions:
                                cmp_ref_windows.add((k2, win_end))
                                return (k2, actions)
                return None

            # Pattern C2: Unconditional `orrs rD, rA, rB[, shift]` where rA (or unshifted rB)
            # has pred_bounds with nonzero_means_true == False (`rA == 0 => r_pt in (lo, hi)`).
            # Since `(a | b) == 0 ==> a == 0 && b == 0`, rD == 0 refines r_pt to (lo, hi)!
            morr2 = RE_ORR.match(k2_ins)
            if morr2 and alu_sets_flags(morr2) and br_cond in ("ne", "eq") and (k2, win_end) not in cmp_ref_invalid:
                m_o3 = RE_ADD_REG_3.match(k2_ops)
                m_o2 = RE_ADD_REG_2.match(k2_ops) if not m_o3 else None
                if m_o3 or m_o2:
                    if m_o3:
                        ra_o, rb_o, sh_o = norm_reg(m_o3.group(2)), norm_reg(m_o3.group(3)), m_o3.group(4)
                    else:
                        ra_o, rb_o, sh_o = norm_reg(m_o2.group(1)), norm_reg(m_o2.group(2)), None
                    cand_pbs = []
                    if ra_o in REG_IDX:
                        for c_o in _pred_clauses(st_k2[REG_IDX[ra_o]].pred_bounds):
                            if c_o[0] not in ("REL_NN_LT", "REL_NN_LE") and c_o[3] is False:
                                cand_pbs.append(c_o)
                    if sh_o is None and rb_o in REG_IDX:
                        for c_o in _pred_clauses(st_k2[REG_IDX[rb_o]].pred_bounds):
                            if c_o[0] not in ("REL_NN_LT", "REL_NN_LE") and c_o[3] is False:
                                cand_pbs.append(c_o)
                    z_side = "taken" if br_cond == "eq" else "fallthrough"
                    for r_pt, p_lo, p_hi, _ in cand_pbs:
                        if r_pt in REG_IDX:
                            pt_clean = True
                            for kw_i in range(k2, ref_idx):
                                if r_pt in parsed_insns[kw_i][8]:
                                    pt_clean = False
                                    break
                            if pt_clean:
                                actions.append((z_side, r_pt, "bounds", (p_lo, p_hi)))
                    if actions:
                        cmp_ref_windows.add((k2, win_end))
                        return (k2, actions)
                return None

            # Pattern C3: Unconditional `ands rD, rA, <op2>` or `bics rD, rA, <op2>`
            # `(a & x) != 0 ==> a != 0`; `(a & ~x) != 0 ==> a != 0` (works for reg, reg-shift, or imm!)
            mand2 = RE_AND.match(k2_ins)
            mbic2 = RE_BIC.match(k2_ins) if not mand2 else None
            if ((mand2 and alu_sets_flags(mand2)) or (mbic2 and alu_sets_flags(mbic2))) and br_cond in ("ne", "eq") and (k2, win_end) not in cmp_ref_invalid:
                m_ab_p = re.match(rf"^({REG_PAT}),\s*({REG_PAT})(?:,\s*({REG_PAT})(?:\s*$))?", k2_ops)
                m_ab2 = RE_ADD_REG_2.match(k2_ops) if not m_ab_p else None
                if m_ab_p or m_ab2:
                    if m_ab_p:
                        ra_ab = norm_reg(m_ab_p.group(2))
                        rb_ab = norm_reg(m_ab_p.group(3)) if m_ab_p.group(3) else None
                    else:
                        ra_ab, rb_ab = norm_reg(m_ab2.group(1)), norm_reg(m_ab2.group(2))
                    cand_pbs_ab = []
                    if ra_ab in REG_IDX:
                        for c_ab in _pred_clauses(st_k2[REG_IDX[ra_ab]].pred_bounds):
                            if c_ab[0] not in ("REL_NN_LT", "REL_NN_LE") and c_ab[3] is True:
                                cand_pbs_ab.append(c_ab)
                    if mand2 and rb_ab is not None and rb_ab in REG_IDX:
                        for c_ab in _pred_clauses(st_k2[REG_IDX[rb_ab]].pred_bounds):
                            if c_ab[0] not in ("REL_NN_LT", "REL_NN_LE") and c_ab[3] is True:
                                cand_pbs_ab.append(c_ab)
                    nz_side = "taken" if br_cond == "ne" else "fallthrough"
                    for target_ab, p_lo, p_hi, _ in cand_pbs_ab:
                        if isinstance(target_ab, str) and target_ab in REG_IDX:
                            pt_clean = all(target_ab not in parsed_insns[kw_i][8] for kw_i in range(k2, ref_idx))
                            if pt_clean:
                                actions.append((nz_side, target_ab, "bounds", (p_lo, p_hi)))
                        elif isinstance(target_ab, tuple) and len(target_ab) == 2 and target_ab[0] == "SLOT":
                            mem_clean = True
                            for kw_i in range(k2, ref_idx):
                                ki_m = parsed_insns[kw_i][2]
                                if (
                                    RE_PUSH.match(ki_m) or RE_VPUSH.match(ki_m) or RE_STORE.match(ki_m)
                                    or RE_STREX.match(ki_m) or RE_SRS_DEC.match(ki_m) or RE_SRS_INC.match(ki_m)
                                    or RE_VST_N.match(ki_m) or RE_BL.match(ki_m) or RE_BLX.match(ki_m) or RE_SVC.match(ki_m)
                                ):
                                    mem_clean = False
                                    break
                            if mem_clean:
                                actions.append((nz_side, target_ab, "slot_bounds", (p_lo, p_hi)))
                    if actions:
                        cmp_ref_windows.add((k2, win_end))
                        return (k2, actions)
                return None

            # Pattern C4: Unconditional `subs rD, rS, #0` / `adds rD, rS, #0` / `movs rD, rS`
            # `subs`/`adds #0` sets N,Z,V identically to `cmp rD, #0`; `movs` sets N,Z (mi/pl/eq/ne).
            msub_z = RE_SUB.match(k2_ins)
            madd_z = RE_ADD.match(k2_ins) if not msub_z else None
            mmov_z = RE_MOV.match(k2_ins) if (not msub_z and not madd_z) else None
            if (
                (msub_z and alu_sets_flags(msub_z))
                or (madd_z and alu_sets_flags(madd_z))
                or (mmov_z and mmov_z.group(1) == "mov" and alu_sets_flags(mmov_z))
            ) and (k2, win_end) not in cmp_ref_invalid:
                rd_z, rs_z, full_signed_z = None, None, False
                if msub_z or madd_z:
                    mz3 = RE_ALU_IMM.match(k2_ops)
                    mz2 = RE_MOV_IMM.match(k2_ops) if not mz3 else None
                    if mz3 and int(mz3.group(3), 0) == 0:
                        rd_z, rs_z, full_signed_z = norm_reg(mz3.group(1)), norm_reg(mz3.group(2)), True
                    elif mz2 and int(mz2.group(2), 0) == 0:
                        rd_z, rs_z, full_signed_z = norm_reg(mz2.group(1)), norm_reg(mz2.group(1)), True
                elif mmov_z:
                    mzr = RE_MOV_REG.match(k2_ops)
                    if mzr:
                        rd_z, rs_z, full_signed_z = norm_reg(mzr.group(1)), norm_reg(mzr.group(2)), False
                if rd_z in REG_IDX:
                    aliases_z = set(_forward_live_aliases(k2, ref_idx, rd_z) or ())
                    if rs_z in REG_IDX and rs_z != rd_z:
                        aliases_z |= set(_forward_live_aliases(k2, ref_idx, rs_z) or ())
                    if aliases_z:
                        if br_cond == "mi" or (full_signed_z and br_cond == "lt"):
                            for ra_z in aliases_z:
                                actions.append(("fallthrough", ra_z, "nonneg", None))
                        elif br_cond == "pl" or (full_signed_z and br_cond == "ge"):
                            for ra_z in aliases_z:
                                actions.append(("taken", ra_z, "nonneg", None))
                        elif full_signed_z and br_cond == "le":
                            for ra_z in aliases_z:
                                actions.append(("fallthrough", ra_z, "nonneg", None))
                                actions.append(("fallthrough", ra_z, "nonzero", None))
                        elif full_signed_z and br_cond == "gt":
                            for ra_z in aliases_z:
                                actions.append(("taken", ra_z, "nonneg", None))
                                actions.append(("taken", ra_z, "nonzero", None))
                        elif br_cond == "eq":
                            for ra_z in aliases_z:
                                actions.append(("taken", ra_z, "bounds", (0, 0)))
                                actions.append(("fallthrough", ra_z, "nonzero", None))
                        elif br_cond == "ne":
                            for ra_z in aliases_z:
                                actions.append(("fallthrough", ra_z, "bounds", (0, 0)))
                                actions.append(("taken", ra_z, "nonzero", None))
                        if actions:
                            cmp_ref_windows.add((k2, win_end))
                            return (k2, actions)
                return None

            # Pattern D: Unconditional `cmp rA, #imm` or `cmp rA, rB`
            if not mcmp2:
                return None

            m_ci = RE_CMP_ANY_IMM.match(k2_ops)
            m_cr = RE_CMP_REG.match(k2_ops) if not m_ci else None
            r_g = None
            imm_v = None
            if m_ci:
                r_g = norm_reg(m_ci.group(1))
                imm_v = int(m_ci.group(2), 0)
            elif m_cr:
                r_a, r_b = norm_reg(m_cr.group(1)), norm_reg(m_cr.group(2))
                ci = extract_cmp_imm(k2, r_a)
                if ci is not None:
                    win_start, imm_v = ci
                    r_g = r_a

            if r_g is not None and imm_v is not None:
                if r_g not in REG_IDX or (win_start, win_end) in cmp_ref_invalid:
                    return None
                # Also collect any straight-line pre-cmp alias `mov rA, r_g` / `mov r_g, rA` (up to 4 insns before k2)
                seed_regs_g = [r_g]
                p_al = k2 - 1
                wr_al = set()
                for _ in range(4):
                    if p_al < 0 or is_data[p_al]:
                        break
                    _, pa_raw, pa_i, pa_ops, _, _, _, pa_cond, pa_wr, _ = parsed_insns[p_al]
                    if RE_IT.match(pa_i):
                        p_al -= 1
                        continue
                    if (
                        RE_BRANCH.match(pa_i) or RE_CBZ.match(pa_i) or RE_BX.match(pa_i)
                        or RE_TB.match(pa_i) or RE_RFE.match(pa_i) or RE_BL.match(pa_i)
                        or RE_BLX.match(pa_i) or RE_SVC.match(pa_i)
                    ):
                        break
                    mm_al = RE_MOV.match(pa_i)
                    if mm_al and mm_al.group(1) == "mov" and is_uncond(pa_cond):
                        mr_al = RE_MOV_REG.match(pa_ops)
                        if mr_al:
                            da_l, sa_l = norm_reg(mr_al.group(1)), norm_reg(mr_al.group(2))
                            cand_a = None
                            if sa_l == r_g and da_l in REG_IDX and da_l != r_g and da_l not in wr_al and r_g not in wr_al:
                                cand_a = da_l
                            elif da_l == r_g and sa_l in REG_IDX and sa_l != r_g and sa_l not in wr_al and r_g not in wr_al:
                                cand_a = sa_l
                            if cand_a is not None and (min(win_start, p_al), win_end) not in cmp_ref_invalid:
                                seed_regs_g.append(cand_a)
                                win_start = min(win_start, p_al)
                    if r_g in pa_wr:
                        break
                    wr_al |= pa_wr
                    p_al -= 1
                aliases_taken = set()
                aliases_fall = set()
                inv_br = INVERT_COND.get(br_cond)
                for sr_g in seed_regs_g:
                    al_t = _forward_live_aliases(k2, ref_idx, sr_g, skip_cond=inv_br)
                    if al_t:
                        aliases_taken |= set(al_t)
                    al_f = _forward_live_aliases(k2, ref_idx, sr_g, skip_cond=br_cond)
                    if al_f:
                        aliases_fall |= set(al_f)
                aliases = aliases_taken | aliases_fall
                if not aliases:
                    return None

                def _side_aliases(sd_nm: str) -> set[str]:
                    return aliases_taken if sd_nm == "taken" else aliases_fall
                rv_g = st_k2[REG_IDX[r_g]]

                # Predicate materialization check: cmp rFlag, #0 + bne/beq
                if imm_v == 0 and rv_g.pred_bounds is not None and br_cond in ("ne", "eq"):
                    cl_list = _pred_clauses(rv_g.pred_bounds)
                    known_bnds_p = {}
                    for cl_p in cl_list:
                        if cl_p[0] in ("REL_NN_LT", "REL_NN_LE"):
                            continue
                        r_pt, p_lo, p_hi, nz_true = cl_p
                        p_side = ("taken" if br_cond == "ne" else "fallthrough") if nz_true else ("fallthrough" if br_cond == "ne" else "taken")
                        if isinstance(r_pt, str) and r_pt in REG_IDX:
                            if all(r_pt not in parsed_insns[kw_i][8] for kw_i in range(k2 + 1, ref_idx)):
                                actions.append((p_side, r_pt, "bounds", (p_lo, p_hi)))
                                known_bnds_p[(p_side, r_pt)] = (p_lo, p_hi)
                        elif isinstance(r_pt, tuple) and len(r_pt) == 2 and r_pt[0] == "SLOT":
                            mem_clean_c = all(
                                not (
                                    RE_PUSH.match(parsed_insns[kw_i][2]) or RE_VPUSH.match(parsed_insns[kw_i][2])
                                    or RE_STORE.match(parsed_insns[kw_i][2]) or RE_STREX.match(parsed_insns[kw_i][2])
                                    or RE_SRS_DEC.match(parsed_insns[kw_i][2]) or RE_SRS_INC.match(parsed_insns[kw_i][2])
                                    or RE_VST_N.match(parsed_insns[kw_i][2]) or RE_BL.match(parsed_insns[kw_i][2])
                                    or RE_BLX.match(parsed_insns[kw_i][2]) or RE_SVC.match(parsed_insns[kw_i][2])
                                )
                                for kw_i in range(k2 + 1, ref_idx)
                            )
                            if mem_clean_c:
                                actions.append((p_side, r_pt, "slot_bounds", (p_lo, p_hi)))
                    for cl_p in cl_list:
                        if cl_p[0] not in ("REL_NN_LT", "REL_NN_LE"):
                            continue
                        rel_tag, r_rx, r_rb, nz_true = cl_p
                        p_side = ("taken" if br_cond == "ne" else "fallthrough") if nz_true else ("fallthrough" if br_cond == "ne" else "taken")
                        if r_rx in REG_IDX and r_rb in REG_IDX:
                            if all(r_rx not in parsed_insns[kw_i][8] and r_rb not in parsed_insns[kw_i][8] for kw_i in range(k2 + 1, ref_idx)):
                                b_rng_p = known_bnds_p.get((p_side, r_rb)) or st_k2[REG_IDX[r_rb]].int_bounds
                                if b_rng_p is not None and 0 <= b_rng_p[1] <= 4096:
                                    hi_rx = b_rng_p[1] - (1 if rel_tag == "REL_NN_LT" else 0)
                                    if hi_rx >= 0:
                                        actions.append((p_side, r_rx, "bounds", (0, hi_rx)))
                                    else:
                                        actions.append((p_side, None, "dead", None))

                # Unsigned upper-bound comparisons (0 <= imm_v <= 4096)
                if 0 <= imm_v <= 4096:
                    if br_cond in ("hi", "cs", "hs", "ls", "lo", "cc"):
                        max_v = imm_v if br_cond in ("hi", "ls") else (imm_v - 1)
                        side_u = "fallthrough" if br_cond in ("hi", "cs", "hs") else "taken"
                        if max_v < 0:
                            actions.append((side_u, None, "dead", None))
                        else:
                            for ra in _side_aliases(side_u):
                                actions.append((side_u, ra, "bounds", (0, max_v)))
                            # Shifted unsigned range: `sub r_g, r_orig, #c; cmp r_g, #imm_v; bhi/bls`
                            # `((x - c) mod 2^32) <= max_v`  <==>  `c <= x <= c + max_v`!
                            p_s = k2 - 1
                            st_s = 0
                            while p_s >= 0 and st_s < 8:
                                st_s += 1
                                if is_data[p_s]:
                                    break
                                _, _, pi_s, po_s, _, _, _, pc_s, pw_s, _ = parsed_insns[p_s]
                                if RE_IT.match(pi_s):
                                    p_s -= 1
                                    continue
                                if (
                                    RE_BRANCH.match(pi_s) or RE_CBZ.match(pi_s) or RE_BX.match(pi_s)
                                    or RE_TB.match(pi_s) or RE_RFE.match(pi_s) or RE_BL.match(pi_s)
                                    or RE_BLX.match(pi_s) or RE_SVC.match(pi_s)
                                ):
                                    break
                                if r_g in pw_s:
                                    if is_uncond(pc_s) and RE_SUB.match(pi_s):
                                        m_sub3 = RE_ALU_IMM.match(po_s)
                                        if m_sub3 and norm_reg(m_sub3.group(1)) == r_g:
                                            r_orig = norm_reg(m_sub3.group(2))
                                            c_sh = int(m_sub3.group(3), 0)
                                            if (
                                                r_orig in REG_IDX and r_orig != r_g
                                                and 1 <= c_sh <= 4096 and c_sh + max_v <= MAX_INT_BOUND
                                                and (p_s, win_end) not in cmp_ref_invalid
                                            ):
                                                # Forward-track live aliases of r_orig from p_s + 1 .. ref_idx - 1
                                                # (k2 itself is the controlling cmp; no branches/calls allowed)
                                                live_o = {r_orig}
                                                ok_o = True
                                                for k_o in range(p_s + 1, ref_idx):
                                                    if is_data[k_o]:
                                                        ok_o = False
                                                        break
                                                    _, ko_raw, ki_o, kop_o, _, _, _, kc_o, kw_o, _ = parsed_insns[k_o]
                                                    if RE_IT.match(ki_o):
                                                        continue
                                                    if (
                                                        RE_BRANCH.match(ki_o) or RE_CBZ.match(ki_o) or RE_BX.match(ki_o)
                                                        or RE_TB.match(ki_o) or RE_RFE.match(ki_o) or RE_BL.match(ki_o)
                                                        or RE_BLX.match(ki_o) or RE_SVC.match(ki_o)
                                                    ):
                                                        ok_o = False
                                                        break
                                                    if k_o > k2 and insn_modifies_flags(ki_o, ko_raw, kop_o):
                                                        ok_o = False
                                                        break
                                                    mm_o = RE_MOV.match(ki_o)
                                                    if mm_o and mm_o.group(1) == "mov" and is_uncond(kc_o):
                                                        mmr_o = RE_MOV_REG.match(kop_o)
                                                        if mmr_o:
                                                            d_o, s_o = norm_reg(mmr_o.group(1)), norm_reg(mmr_o.group(2))
                                                            if s_o in live_o:
                                                                if d_o in REG_IDX:
                                                                    live_o.add(d_o)
                                                            else:
                                                                live_o.discard(d_o)
                                                            if not live_o:
                                                                ok_o = False
                                                                break
                                                            continue
                                                    for wr_o in kw_o:
                                                        live_o.discard(wr_o)
                                                    if not live_o:
                                                        ok_o = False
                                                        break
                                                if ok_o and live_o:
                                                    win_start = min(win_start, p_s)
                                                    for ra_o in live_o:
                                                        if ra_o in REG_IDX:
                                                            actions.append((side_u, ra_o, "bounds", (c_sh, c_sh + max_v)))
                                    break
                                p_s -= 1

                # Signed non-negativity & lower-bound comparisons against #imm_v
                if imm_v == 0:
                    if br_cond in ("lt", "mi"):
                        for ra in aliases_fall:
                            actions.append(("fallthrough", ra, "nonneg", None))
                    elif br_cond in ("ge", "pl"):
                        for ra in aliases_taken:
                            actions.append(("taken", ra, "nonneg", None))
                    elif br_cond == "le":
                        for ra in aliases_fall:
                            actions.append(("fallthrough", ra, "nonneg", None))
                            actions.append(("fallthrough", ra, "nonzero", None))
                    elif br_cond == "gt":
                        for ra in aliases_taken:
                            actions.append(("taken", ra, "nonneg", None))
                            actions.append(("taken", ra, "nonzero", None))
                    elif br_cond == "eq":
                        for ra in aliases_taken:
                            actions.append(("taken", ra, "bounds", (0, 0)))
                        for ra in aliases_fall:
                            actions.append(("fallthrough", ra, "nonzero", None))
                    elif br_cond == "ne":
                        for ra in aliases_fall:
                            actions.append(("fallthrough", ra, "bounds", (0, 0)))
                        for ra in aliases_taken:
                            actions.append(("taken", ra, "nonzero", None))
                elif imm_v == -1:
                    if br_cond == "gt":
                        for ra in aliases_taken:
                            actions.append(("taken", ra, "nonneg", None))
                    elif br_cond == "le":
                        for ra in aliases_fall:
                            actions.append(("fallthrough", ra, "nonneg", None))
                elif 1 <= imm_v <= 4096:
                    # Signed lower-bound: rX >s imm_v => imm_v + 1 <= rX <= INF_BOUND;
                    # rX >=s imm_v => imm_v <= rX <= INF_BOUND (exact 32-bit signed semantics).
                    if br_cond == "gt":
                        for ra in aliases_taken:
                            actions.append(("taken", ra, "bounds", (imm_v + 1, INF_BOUND)))
                    elif br_cond == "le":
                        for ra in aliases_fall:
                            actions.append(("fallthrough", ra, "bounds", (imm_v + 1, INF_BOUND)))
                    elif br_cond == "ge":
                        for ra in aliases_taken:
                            actions.append(("taken", ra, "bounds", (imm_v, INF_BOUND)))
                    elif br_cond == "lt":
                        for ra in aliases_fall:
                            actions.append(("fallthrough", ra, "bounds", (imm_v, INF_BOUND)))

                # Signed upper-bound comparisons: ONLY when rv_g.is_nonneg is ALREADY proven!
                if 0 <= imm_v <= 4096 and rv_g.is_nonneg:
                    if br_cond in ("le", "lt", "gt", "ge"):
                        side_s = "taken" if br_cond in ("le", "lt") else "fallthrough"
                        max_s = imm_v if br_cond in ("le", "gt") else (imm_v - 1)
                        if max_s < 0:
                            actions.append((side_s, None, "dead", None))
                        else:
                            for ra in _side_aliases(side_s):
                                actions.append((side_s, ra, "bounds", (0, max_s)))

                # Equality / disequality with constant immediate (-MAX_INT_BOUND <= imm_v <= MAX_INT_BOUND)
                if imm_v != 0 and -MAX_INT_BOUND <= imm_v <= MAX_INT_BOUND and br_cond in ("eq", "ne"):
                    side_e = "taken" if br_cond == "eq" else "fallthrough"
                    side_ne = "fallthrough" if br_cond == "eq" else "taken"
                    for ra in _side_aliases(side_e):
                        actions.append((side_e, ra, "bounds", (imm_v, imm_v)))
                    if 1 <= imm_v <= 4096:
                        for ra in _side_aliases(side_ne):
                            actions.append((side_ne, ra, "neq_const", imm_v))

                if actions:
                    cmp_ref_windows.add((win_start, win_end))
                    return (win_start, actions)
                return None

            # Dual-register comparison: cmp rA, rB
            if m_cr:
                r_a, r_b = norm_reg(m_cr.group(1)), norm_reg(m_cr.group(2))
                if r_a not in REG_IDX or r_b not in REG_IDX or r_a == r_b or (k2, win_end) in cmp_ref_invalid:
                    return None
                rv_a = st_k2[REG_IDX[r_a]]
                rv_b = st_k2[REG_IDX[r_b]]
                aliases_a = _forward_live_aliases(k2, ref_idx, r_a)
                aliases_b = _forward_live_aliases(k2, ref_idx, r_b)

                # Equality propagation: on rA == rB (beq taken / bne fallthrough), share bounds & nonneg
                if br_cond in ("eq", "ne"):
                    eq_side = "taken" if br_cond == "eq" else "fallthrough"
                    if aliases_a and rv_b.int_bounds is not None:
                        for ra in aliases_a:
                            actions.append((eq_side, ra, "bounds", rv_b.int_bounds))
                    elif aliases_a and rv_b.is_nonneg:
                        for ra in aliases_a:
                            actions.append((eq_side, ra, "nonneg", None))
                    if aliases_b and rv_a.int_bounds is not None:
                        for rb_a in aliases_b:
                            actions.append((eq_side, rb_a, "bounds", rv_a.int_bounds))
                    elif aliases_b and rv_a.is_nonneg:
                        for rb_a in aliases_b:
                            actions.append((eq_side, rb_a, "nonneg", None))

                # Unsigned relational: rA <u rB / rA <=u rB (requires rB proven non-negative finite!)
                if aliases_a and rv_b.int_bounds is not None and 0 <= rv_b.int_bounds[0] <= rv_b.int_bounds[1] <= 4096:
                    b_hi = rv_b.int_bounds[1]
                    if br_cond in ("lo", "cc", "hs", "cs", "ls", "hi"):
                        side_u = "taken" if br_cond in ("lo", "cc", "ls") else "fallthrough"
                        max_u = b_hi if br_cond in ("ls", "hi") else (b_hi - 1)
                        if max_u < 0:
                            actions.append((side_u, None, "dead", None))
                        else:
                            for ra in aliases_a:
                                actions.append((side_u, ra, "bounds", (0, max_u)))
                if aliases_b and rv_a.int_bounds is not None and 0 <= rv_a.int_bounds[0] <= rv_a.int_bounds[1] <= 4096:
                    a_hi = rv_a.int_bounds[1]
                    if br_cond in ("hi", "ls", "hs", "cs", "lo", "cc"):
                        side_u = "taken" if br_cond in ("hi", "hs", "cs") else "fallthrough"
                        max_u = a_hi if br_cond in ("hs", "cs", "lo", "cc") else (a_hi - 1)
                        if max_u < 0:
                            actions.append((side_u, None, "dead", None))
                        else:
                            for rb_a in aliases_b:
                                actions.append((side_u, rb_a, "bounds", (0, max_u)))

                # Signed relational: rX <s rBound / rX <=s rBound (ONLY when rX.is_nonneg!)
                if aliases_a and rv_a.is_nonneg and rv_b.int_bounds is not None and rv_b.int_bounds[1] <= 4096:
                    b_hi = rv_b.int_bounds[1]
                    if br_cond in ("lt", "le", "ge", "gt"):
                        side_s = "taken" if br_cond in ("lt", "le") else "fallthrough"
                        max_s = b_hi if br_cond in ("le", "gt") else (b_hi - 1)
                        if max_s < 0:
                            actions.append((side_s, None, "dead", None))
                        else:
                            for ra in aliases_a:
                                actions.append((side_s, ra, "bounds", (0, max_s)))
                if aliases_b and rv_b.is_nonneg and rv_a.int_bounds is not None and rv_a.int_bounds[1] <= 4096:
                    a_hi = rv_a.int_bounds[1]
                    if br_cond in ("gt", "ge", "le", "lt"):
                        side_s = "taken" if br_cond in ("gt", "ge") else "fallthrough"
                        max_s = a_hi if br_cond in ("ge", "lt") else (a_hi - 1)
                        if max_s < 0:
                            actions.append((side_s, None, "dead", None))
                        else:
                            for rb_a in aliases_b:
                                actions.append((side_s, rb_a, "bounds", (0, max_s)))

                if actions:
                    cmp_ref_windows.add((k2, win_end))
                    return (k2, actions)
            return None

        def apply_refinement_action(st: tuple, slots: dict, r_g, kind: str, payload, in_loop: bool = False):
            if kind == "dead":
                return st, slots, True
            if kind in ("rel_nn_lt", "rel_nn_le"):
                return st, slots, False
            if kind == "slot_bounds" and isinstance(r_g, tuple) and len(r_g) == 2 and r_g[0] == "SLOT":
                sd_s = r_g[1]
                lo_p, hi_p = payload
                cur_ent = slots.get(sd_s)
                s_ib = (lo_p, hi_p)
                s_nn = (lo_p >= 0)
                s_sc = 1
                if cur_ent is not None:
                    c_ib, c_nn, c_sc = cur_ent
                    s_nn = s_nn or c_nn
                    if c_ib is not None:
                        nlo = max(c_ib[0], lo_p)
                        nhi = min(c_ib[1], hi_p)
                        s_ib = (nlo, nhi) if nlo <= nhi else (lo_p, hi_p)
                    if s_ib[1] != INF_BOUND and (s_ib[0] % c_sc) == 0 and (s_ib[1] % c_sc) == 0:
                        s_sc = c_sc
                new_ent = (s_ib, s_nn, s_sc)
                if cur_ent != new_ent and (len(slots) < MAX_SLOT_BOUNDS or sd_s in slots):
                    slots_res = dict(slots)
                    slots_res[sd_s] = new_ent
                    return st, slots_res, False
                return st, slots, False
            idx_g = REG_IDX[r_g]
            old_rv = st[idx_g]
            new_ib = old_rv.int_bounds
            new_nn = old_rv.is_nonneg
            new_nz = old_rv.is_nonzero
            new_sc = old_rv.int_scale
            if kind == "bounds":
                lo_p, hi_p = payload
                if lo_p == 0 and hi_p == 0 and old_rv.is_nonzero and in_loop:
                    return st, slots, True
                if new_ib is not None:
                    nlo = max(lo_p, new_ib[0])
                    nhi = min(hi_p, new_ib[1])
                    new_ib = (nlo, nhi) if nlo <= nhi else (lo_p, hi_p)
                else:
                    new_ib = (lo_p, hi_p)
                if new_nz and new_ib[0] == 0 and new_ib[1] >= 1:
                    new_ib = (1, new_ib[1])
                    new_sc = 1
                if new_ib[0] >= 0:
                    new_nn = True
                if new_ib[0] > 0 or new_ib[1] < 0:
                    new_nz = True
                if new_ib[1] == INF_BOUND or (new_ib[0] % new_sc) != 0 or (new_ib[1] % new_sc) != 0:
                    new_sc = 1
            elif kind == "nonneg":
                new_nn = True
                if new_ib is not None:
                    nlo = max(0, new_ib[0])
                    if nlo <= new_ib[1]:
                        new_ib = (nlo, new_ib[1])
                        if new_ib[1] == INF_BOUND or (new_ib[0] % new_sc) != 0:
                            new_sc = 1
            elif kind == "nonzero":
                if new_ib == (0, 0) and (old_rv.slot_origin is not None or in_loop):
                    return st, slots, True
                new_nz = True
                if new_ib is not None and new_ib[0] == 0 and new_ib[1] >= 1:
                    new_ib = (1, new_ib[1])
                    new_sc = 1
            elif kind == "neq_const":
                c_neq = payload
                if new_ib is not None and new_ib[1] != INF_BOUND:
                    if new_ib[1] == c_neq and new_ib[0] < c_neq:
                        new_ib = (new_ib[0], c_neq - 1)
                        new_sc = 1
                    elif new_ib[0] == c_neq and new_ib[1] > c_neq:
                        new_ib = (c_neq + 1, new_ib[1])
                        new_sc = 1

            new_cv = old_rv.const_vals
            new_unres = old_rv.has_unresolved
            if kind == "nonzero" and new_cv is not TOP_SET and 0 in new_cv:
                new_cv = frozenset(v for v in new_cv if v != 0)
                if not new_cv:
                    new_unres = True

            new_rv = make_val(
                has_unresolved=new_unres,
                has_entry_lr=old_rv.has_entry_lr,
                has_restored_lr=old_rv.has_restored_lr,
                code_ptrs=old_rv.code_ptrs,
                const_vals=new_cv,
                reloc_refs=old_rv.reloc_refs,
                bounded_table_slices=old_rv.bounded_table_slices,
                pic_offs=old_rv.pic_offs,
                stack_ptrs=old_rv.stack_ptrs,
                stack_bounds=old_rv.stack_bounds,
                is_unbounded_stack_ptr=old_rv.is_unbounded_stack_ptr,
                int_bounds=new_ib,
                int_scale=new_sc,
                is_nonneg=new_nn,
                is_nonzero=new_nz,
                slot_origin=old_rv.slot_origin,
                pred_bounds=old_rv.pred_bounds,
                is_data_ptr=old_rv.is_data_ptr,
            )
            st_res = st
            if not val_eq(old_rv, new_rv):
                out_l = list(st)
                out_l[idx_g] = new_rv
                st_res = tuple(out_l)

            # Sync refinement to local scalar stack slot if register came unmodified from slot_origin!
            slots_res = slots
            sd = old_rv.slot_origin
            if sd is not None and (new_ib is not None or new_nn):
                cur_ent = slots.get(sd)
                s_ib = new_ib
                s_nn = new_nn
                s_sc = new_sc
                if cur_ent is not None:
                    c_ib, c_nn, c_sc = cur_ent
                    s_nn = s_nn or c_nn
                    if c_ib is not None and s_ib is not None:
                        nlo = max(c_ib[0], s_ib[0])
                        nhi = min(c_ib[1], s_ib[1])
                        s_ib = (nlo, nhi) if nlo <= nhi else s_ib
                    elif c_ib is not None:
                        s_ib = c_ib
                        if s_nn and s_ib[0] < 0 and 0 <= s_ib[1]:
                            s_ib = (0, s_ib[1])
                    if s_ib is not None and (s_ib[1] == INF_BOUND or (s_ib[0] % s_sc) != 0 or (s_ib[1] % s_sc) != 0):
                        s_sc = 1
                if s_ib is not None and s_ib[0] >= 0:
                    s_nn = True
                new_ent = (s_ib, s_nn, s_sc)
                if cur_ent != new_ent and (len(slots) < MAX_SLOT_BOUNDS or sd in slots):
                    slots_res = dict(slots)
                    slots_res[sd] = new_ent
            return st_res, slots_res, False

        def apply_transfer(u: int, st_in: tuple, slots_in: dict, esc_in: bool, d_in: int, sub_in: bool, force_uncond: bool = False):
            addr, ins_raw, ins, ops, comment, insn_size, is_thumb, cond_s, wregs, mo = parsed_insns[u]
            cond_exec = False if force_uncond else (not is_uncond(cond_s))
            fp_d_u = fp_depths_at(u)
            slots_out = slots_in
            esc_out = esc_in

            # Outgoing stack depth on fallthrough/normal successor
            if fp_restore_depth[u] is not None:
                d_out = fp_restore_depth[u]
            elif d_in == AMBIGUOUS_DEPTH:
                d_out = AMBIGUOUS_DEPTH
            else:
                d_out = max(0, d_in + alloc_bytes[u] - free_bytes[u])

            # Record pure ENTRY_CALLER_LR save candidates (including GPR-copied entry LR!)
            if not cond_exec and not sub_in:
                save_slot = compute_lr_save_slot(ins, ops, mo, d_in, fp_d_u, st_in=st_in)
                if save_slot is not None:
                    caller_lr_saves[u] = save_slot

            out_l = list(st_in)
            st_modified = False

            # Track CODE_PTR spills, stack-pointer escapes, and local scalar slot_bounds updates
            is_any_store = bool(
                RE_PUSH.match(ins) or RE_VPUSH.match(ins)
                or RE_STORE.match(ins) or RE_STREX.match(ins)
                or RE_SRS_DEC.match(ins) or RE_SRS_INC.match(ins)
                or RE_VST_N.match(ins)
            )
            if is_any_store:
                if RE_PUSH.match(ins) or (RE_STM_DEC.match(ins) and RE_SP_BANG.match(ops)):
                    rs = sorted_gp_reg_list(ops)
                    k_tot = len(rs)
                    for pos_r, rn in enumerate(rs):
                        if rn in REG_IDX:
                            rv_rn = st_in[REG_IDX[rn]]
                            if rv_rn.is_stack_ptr():
                                esc_out = True
                            if rv_rn.code_ptrs:
                                fn_escaped_or_gpr_code_targets.update(rv_rn.code_ptrs)
                                fn_mem_escaped_code_targets.update(rv_rn.code_ptrs)
                                if d_in != AMBIGUOUS_DEPTH:
                                    sd = d_in + 4 * (k_tot - 1 - pos_r) if RE_STM_DA.match(ins) else d_in + 4 * (k_tot - pos_r)
                                    stack_code_ptrs.setdefault(sd, set()).update(rv_rn.code_ptrs)
                elif RE_STM_DEC.match(ins) or RE_STM_INC.match(ins):
                    for rn in expand_reg_list(ops):
                        if rn in REG_IDX:
                            rv_rn = st_in[REG_IDX[rn]]
                            if rv_rn.is_stack_ptr():
                                esc_out = True
                            if rv_rn.code_ptrs:
                                fn_escaped_or_gpr_code_targets.update(rv_rn.code_ptrs)
                                fn_mem_escaped_code_targets.update(rv_rn.code_ptrs)
                elif (RE_STORE.match(ins) or RE_STREX.match(ins)) and mo is not None:
                    st_vals = mo["pre_regs"][1:] if RE_STREX.match(ins) else mo["pre_regs"]
                    for rval in st_vals:
                        if rval in REG_IDX:
                            rv_rn = st_in[REG_IDX[rval]]
                            if rv_rn.is_stack_ptr():
                                esc_out = True
                            if rv_rn.code_ptrs:
                                fn_escaped_or_gpr_code_targets.update(rv_rn.code_ptrs)
                                fn_mem_escaped_code_targets.update(rv_rn.code_ptrs)
                    if RE_STR32.match(ins) and mo["off_kind"] == "imm" and len(mo["pre_regs"]) == 1:
                        rval = mo["pre_regs"][0]
                        if rval in REG_IDX and d_in != AMBIGUOUS_DEPTH:
                            rb = mo["base"]
                            sd = None
                            if rb == "r13":
                                if mo["wb_kind"] == "pre_imm":
                                    sd = d_in - mo["disp"]
                                elif mo["wb_kind"] == "post_imm":
                                    sd = d_in
                                elif mo["wb_kind"] is None:
                                    sd = d_in - mo["disp"]
                            elif rb in fp_d_u:
                                ea_d = 0 if mo["wb_kind"] == "post_imm" else mo["disp"]
                                sd = fp_d_u[rb] - ea_d
                            if sd is not None and st_in[REG_IDX[rval]].code_ptrs:
                                stack_code_ptrs.setdefault(sd, set()).update(st_in[REG_IDX[rval]].code_ptrs)

                # Sound slot_bounds invalidation / update for all stack stores
                ivs_s = store_stack_interval(u, ins, ops, mo, d_in, fp_d_u, st_in, loop_ctx=None)
                if ivs_s is None and cond_exec and not force_uncond:
                    ivs_s = eval_predicated_store_interval(u, ins, ops, mo, d_in, fp_d_u, loop_ctx=None)
                if ivs_s is None:
                    slots_out = {}
                    _clear_slot_origins(out_l, None)
                    st_modified = True
                elif ivs_s:
                    if slots_out:
                        new_sl = {
                            sd_k: ent_k for sd_k, ent_k in slots_out.items()
                            if not any(lo_w < sd_k and hi_w > sd_k - 4 for lo_w, hi_w in ivs_s)
                        }
                        if len(new_sl) != len(slots_out):
                            slots_out = new_sl
                    _clear_slot_origins(out_l, ivs_s)
                    st_modified = True
                    # Update exact scalar 32-bit stack slot bound on unconditional str rS, [sp/fp, #imm]
                    if (
                        not cond_exec and RE_STR32.match(ins) and mo is not None
                        and mo["off_kind"] == "imm" and len(mo["pre_regs"]) == 1
                        and mo["pre_regs"][0] in REG_IDX and len(ivs_s) == 1
                    ):
                        sd_exact = ivs_s[0][1]
                        rv_st = st_in[REG_IDX[mo["pre_regs"][0]]]
                        if rv_st.int_bounds is not None or rv_st.is_nonneg:
                            if len(slots_out) < MAX_SLOT_BOUNDS or sd_exact in slots_out:
                                slots_out = dict(slots_out)
                                slots_out[sd_exact] = (rv_st.int_bounds, rv_st.is_nonneg, rv_st.int_scale)
                if cond_exec and slots_out is not slots_in:
                    slots_out, _ = join_slot_bounds(slots_in, slots_out)

            # Fast path for pure no-write / branches / push / vpush / vpop
            if (
                RE_BRANCH.match(ins) or RE_CBZ.match(ins) or RE_NO_WRITE.match(ins)
                or RE_BX.match(ins) or RE_TB.match(ins) or RE_RFE.match(ins)
                or RE_PUSH.match(ins) or RE_VPUSH.match(ins) or RE_VPOP.match(ins)
            ):
                st_ret = tuple(out_l) if st_modified else st_in
                if cond_exec and st_modified:
                    st_ret, _ = join_state(st_in, st_ret)
                return st_ret, slots_out, esc_out, d_out

            if RE_BL.match(ins) or RE_BLX.match(ins) or RE_SVC.match(ins):
                if is_noreturn_call[u]:
                    return st_in, slots_in, esc_in, d_out
                is_pure_local_call = (u in local_bl_indices)
                if not is_pure_local_call and reg_blx_target[u] is not None:
                    treg_c, _ = reg_blx_target[u]
                    rv_tc = st_in[REG_IDX[treg_c]] if treg_c in REG_IDX else VAL_UNRES
                    if rv_tc.is_pure_code_ptr():
                        is_pure_local_call = True
                if not is_pure_local_call:
                    for r_arg in ("r0", "r1", "r2", "r3"):
                        rv_a = st_in[REG_IDX[r_arg]]
                        if rv_a.code_ptrs:
                            fn_escaped_or_gpr_code_targets.update(rv_a.code_ptrs)
                        if rv_a.is_stack_ptr():
                            esc_out = True
                extra_clob = EMPTY_FS if is_pure_local_call else get_callee_clobbered_at(u)
                pres_scr = EMPTY_FS if is_pure_local_call else get_callee_preserved_scratch_at(u)
                if extra_clob:
                    for fpr_c in fp_d_u:
                        if fpr_c in extra_clob:
                            call_clobbered_fp_regs.add(fpr_c)
                all_clob_call = (set(CALL_CLOBBER) - set(pres_scr)) | set(extra_clob)
                _clear_pred_for_written(out_l, all_clob_call)
                for r_c in CALL_CLOBBER_NO_LR:
                    if r_c not in pres_scr:
                        out_l[REG_IDX[r_c]] = VAL_UNRES
                for r_ec in extra_clob:
                    if r_ec in REG_IDX:
                        out_l[REG_IDX[r_ec]] = VAL_UNRES
                if RE_BL.match(ins) or RE_BLX.match(ins):
                    if is_pure_local_call:
                        ret_idx = (u + 1) if (u + 1 < n and not is_data[u + 1]) else None
                        out_l[13] = make_val(code_ptrs=frozenset({ret_idx})) if ret_idx is not None else VAL_UNRES
                    else:
                        out_l[13] = VAL_UNRES
                if is_pure_local_call or esc_out:
                    slots_out = {}
                    _clear_slot_origins(out_l, None)
                st_res = tuple(out_l)
                if cond_exec:
                    st_res, _ = join_state(st_in, st_res)
                    slots_out, _ = join_slot_bounds(slots_in, slots_out)
                return st_res, slots_out, esc_out, d_out

            if not wregs:
                st_ret = tuple(out_l) if st_modified else st_in
                if cond_exec and st_modified:
                    st_ret, _ = join_state(st_in, st_ret)
                return st_ret, slots_out, esc_out, d_out

            _clear_pred_for_written(out_l, wregs)

            # strex*/stlex* writes status into Rd -> VAL_UNRES
            if RE_STREX.match(ins):
                m_rd = RE_FIRST_REG.match(ops)
                if m_rd:
                    rd_ex = norm_reg(m_rd.group(1))
                    if rd_ex in REG_IDX:
                        out_l[REG_IDX[rd_ex]] = VAL_UNRES
                st_res = tuple(out_l)
                if cond_exec:
                    st_res, _ = join_state(st_in, st_res)
                return st_res, slots_out, esc_out, d_out

            # Preserve/shift stack pointers across store writeback (str [rB],#imm / stmia rB!)
            if RE_STORE.match(ins):
                if (RE_STM_DEC.match(ins) or RE_STM_INC.match(ins) or RE_VSTM_DEC.match(ins) or RE_VSTM_INC.match(ins)) and "!" in ops.split(",", 1)[0]:
                    mfr = RE_FIRST_REG.match(ops)
                    if mfr:
                        rb = norm_reg(mfr.group(1))
                        if rb in REG_IDX:
                            rv_b = st_in[REG_IDX[rb]]
                            sz_s = count_reg_bytes(ins, ops)
                            delta_s = -sz_s if (RE_STM_DEC.match(ins) or RE_VSTM_DEC.match(ins)) else sz_s
                            if rv_b.is_stack_ptr():
                                if rv_b.is_unbounded_stack_ptr:
                                    out_l[REG_IDX[rb]] = make_val(has_unresolved=True, is_unbounded_stack_ptr=True)
                                elif rv_b.stack_bounds is not None:
                                    out_l[REG_IDX[rb]] = make_val(
                                        has_unresolved=True,
                                        stack_ptrs=TOP_SET,
                                        stack_bounds=(rv_b.stack_bounds[0] - delta_s, rv_b.stack_bounds[1] - delta_s),
                                    )
                                else:
                                    new_sp = frozenset(dp - delta_s for dp in set_elems(rv_b.stack_ptrs))
                                    out_l[REG_IDX[rb]] = make_val(has_unresolved=True, stack_ptrs=new_sp)
                            else:
                                out_l[REG_IDX[rb]] = VAL_UNRES
                elif mo is not None and mo["wb_kind"] is not None:
                    rb = mo["base"]
                    if rb in REG_IDX:
                        rv_b = st_in[REG_IDX[rb]]
                        if rv_b.is_stack_ptr():
                            if mo["wb_kind"] in ("pre_imm", "post_imm") and not rv_b.is_unbounded_stack_ptr:
                                wb_d = mo["wb_imm"]
                                if rv_b.stack_bounds is not None:
                                    out_l[REG_IDX[rb]] = make_val(
                                        has_unresolved=True,
                                        stack_ptrs=TOP_SET,
                                        stack_bounds=(rv_b.stack_bounds[0] - wb_d, rv_b.stack_bounds[1] - wb_d),
                                    )
                                else:
                                    new_sp = frozenset(dp - wb_d for dp in set_elems(rv_b.stack_ptrs))
                                    out_l[REG_IDX[rb]] = make_val(has_unresolved=True, stack_ptrs=new_sp)
                            else:
                                out_l[REG_IDX[rb]] = make_val(has_unresolved=True, is_unbounded_stack_ptr=True)
                        else:
                            out_l[REG_IDX[rb]] = VAL_UNRES
                else:
                    for wr in wregs:
                        if wr in REG_IDX:
                            out_l[REG_IDX[wr]] = VAL_UNRES
                st_res = tuple(out_l)
                if cond_exec:
                    st_res, _ = join_state(st_in, st_res)
                return st_res, slots_out, esc_out, d_out

            # Handle POP / LDM
            mpop = RE_POP.match(ins)
            mldm = RE_LDM.match(ins)
            if mpop or mldm:
                is_sp_pop = bool(mpop) or (RE_SP_BANG.match(ops) and not RE_LDM_DEC.match(ins))
                regs_s = sorted_gp_reg_list(ops)
                for pos_r, rn in enumerate(regs_s):
                    if rn not in REG_IDX:
                        continue
                    if rn == "r14" and is_sp_pop:
                        slot_d, _ = compute_stack_load_slot(ins, ops, mo, "r14", d_in, fp_d_u)
                        if (
                            known_D_lr is not None and not poisoned_lr and not sub_in
                            and slot_d is not None and slot_d == known_D_lr
                        ):
                            out_l[13] = VAL_RESTORED_LR
                        else:
                            sp_c = frozenset(stack_code_ptrs.get(slot_d, ())) if slot_d is not None else EMPTY_FS
                            out_l[13] = make_val(has_unresolved=True, code_ptrs=sp_c)
                    elif is_sp_pop and d_in != AMBIGUOUS_DEPTH:
                        slot_d = d_in - 4 * (pos_r + 1) if RE_LDM_IB.match(ins) else d_in - 4 * pos_r
                        sp_c = frozenset(stack_code_ptrs.get(slot_d, ()))
                        out_l[REG_IDX[rn]] = make_val(has_unresolved=True, code_ptrs=sp_c)
                    else:
                        out_l[REG_IDX[rn]] = VAL_UNRES
                if mldm and "!" in ops.split(",", 1)[0]:
                    mfr = RE_FIRST_REG.match(ops)
                    if mfr:
                        rb = norm_reg(mfr.group(1))
                        if rb in REG_IDX:
                            out_l[REG_IDX[rb]] = VAL_UNRES
                st_res = tuple(out_l)
                if cond_exec:
                    st_res, _ = join_state(st_in, st_res)
                return st_res, slots_out, esc_out, d_out

            # Handle MOV / MOVW / MOVT (including shifted mov, conditional clamp, and boolean predicate pair!)
            mmov = RE_MOV.match(ins)
            if mmov:
                opk = mmov.group(1)

                def _finish_cond_mov_rd(rd_m: str, val_taken_m: RegVal, cref_u_m, imm_const_m: int | None = None):
                    # Exact predicated ARM semantics for conditional `mov<c> rd, rhs`:
                    # 1) Complementary pair `mov<inv_c> rd, rhs1; [<=4 non-flag/non-br/non-rd]; mov<c> rd, rhs2`
                    #    overwrites rd on ALL paths (single-entry dominance window from cmp through u).
                    # 2) Single conditional move: `join(st_in[rd] | ~c, val_taken_m)`, plus contrapositive
                    #    predicate tracking for `mov<c> rd, #0` (`rd != 0 ==> ~c`) and `mov<c> rd, #nonzero` (`rd == 0 ==> ~c`).
                    inv_c = INVERT_COND.get(cond_s)
                    if opk == "mov" and inv_c is not None and u >= 1:
                        p_m = u - 1
                        steps_m = 0
                        written_between = set()
                        while p_m >= 0 and steps_m < 5:
                            steps_m += 1
                            if is_data[p_m]:
                                break
                            _, pm_raw, pm_i, pm_ops, _, _, _, pm_cond, pm_wr, _ = parsed_insns[p_m]
                            if RE_IT.match(pm_i):
                                p_m -= 1
                                continue
                            if (
                                RE_BRANCH.match(pm_i) or RE_CBZ.match(pm_i) or RE_BX.match(pm_i)
                                or RE_TB.match(pm_i) or RE_RFE.match(pm_i) or RE_BL.match(pm_i)
                                or RE_BLX.match(pm_i) or RE_SVC.match(pm_i)
                                or insn_modifies_flags(pm_i, pm_raw, pm_ops)
                            ):
                                break
                            mm_p = RE_MOV.match(pm_i)
                            if mm_p and mm_p.group(1) == "mov" and not alu_sets_flags(mm_p) and pm_cond == inv_c:
                                mi_p = RE_MOV_IMM.match(pm_ops)
                                mr_p = RE_MOV_REG.match(pm_ops) if not mi_p else None
                                if mi_p and norm_reg(mi_p.group(1)) == rd_m:
                                    if (p_m, u) not in cmp_ref_invalid:
                                        cmp_ref_windows.add((p_m, u))
                                        imm1 = to_u32(int(mi_p.group(2), 0))
                                        cp1, bad1 = classify_const_vals({imm1})
                                        ib1_c, sc1_c = bounds_from_const_vals(frozenset({imm1}), False)
                                        if not (is_et_rel and fn_start < 0x100):
                                            fn_addr_taken_targets.update(cp1)
                                            fn_escaped_or_gpr_code_targets.update(cp1)
                                        v1 = make_val(
                                            has_unresolved=bad1,
                                            code_ptrs=frozenset(cp1),
                                            const_vals=frozenset({imm1}),
                                            int_bounds=ib1_c,
                                            int_scale=sc1_c,
                                            is_data_ptr=(find_data_sec_for_vma(imm1) is not None),
                                        )
                                        out_l[REG_IDX[rd_m]] = join_val(v1, val_taken_m)
                                        return tuple(out_l)
                                elif mr_p and norm_reg(mr_p.group(1)) == rd_m:
                                    rs1 = norm_reg(mr_p.group(2))
                                    if rs1 in REG_IDX and rs1 not in written_between:
                                        cref_p = find_cmp_cond_refinement(p_m, inv_c, reg_window_end=u)
                                        if cref_p is not None:
                                            st_p_t = st_in
                                            for sa_p, ra_p, ka_p, pa_p in cref_p[1]:
                                                if sa_p == "taken" and ra_p == rs1:
                                                    st_p_t, _, _ = apply_refinement_action(st_p_t, slots_out, ra_p, ka_p, pa_p)
                                            out_l[REG_IDX[rd_m]] = join_val(st_p_t[REG_IDX[rs1]], val_taken_m)
                                            return tuple(out_l)
                                break
                            if rd_m in pm_wr:
                                break
                            written_between |= pm_wr
                            p_m -= 1
                    st_f_m = st_in
                    extra_pb = None
                    if cref_u_m is not None:
                        for sa_u, ra_u, ka_u, pa_u in cref_u_m[1]:
                            if sa_u == "fallthrough" and ra_u == rd_m:
                                st_f_m, _, _ = apply_refinement_action(st_f_m, slots_out, ra_u, ka_u, pa_u)
                            elif (
                                extra_pb is None and imm_const_m is not None
                                and sa_u == "fallthrough" and ka_u == "bounds"
                                and isinstance(ra_u, str) and ra_u in REG_IDX and ra_u != rd_m and pa_u is not None
                            ):
                                extra_pb = (ra_u, pa_u[0], pa_u[1], imm_const_m == 0)
                    joined_rd = join_val(st_f_m[REG_IDX[rd_m]], val_taken_m)
                    comb_pb = joined_rd.pred_bounds
                    if extra_pb is not None:
                        prev_rd_pb = st_in[REG_IDX[rd_m]].pred_bounds
                        if imm_const_m == 0 and extra_pb[3] is True and _pred_all_nz_true(prev_rd_pb):
                            prev_cls = _pred_clauses(prev_rd_pb)
                            if len(prev_cls) < 3:
                                comb_pb = ("AND", *prev_cls, extra_pb)
                        elif comb_pb is None:
                            comb_pb = extra_pb
                    if comb_pb != joined_rd.pred_bounds:
                        joined_rd = make_val(
                            has_unresolved=joined_rd.has_unresolved,
                            has_entry_lr=joined_rd.has_entry_lr,
                            has_restored_lr=joined_rd.has_restored_lr,
                            code_ptrs=joined_rd.code_ptrs,
                            const_vals=joined_rd.const_vals,
                            reloc_refs=joined_rd.reloc_refs,
                            bounded_table_slices=joined_rd.bounded_table_slices,
                            pic_offs=joined_rd.pic_offs,
                            stack_ptrs=joined_rd.stack_ptrs,
                            stack_bounds=joined_rd.stack_bounds,
                            is_unbounded_stack_ptr=joined_rd.is_unbounded_stack_ptr,
                            int_bounds=joined_rd.int_bounds,
                            int_scale=joined_rd.int_scale,
                            is_nonneg=joined_rd.is_nonneg,
                            is_nonzero=joined_rd.is_nonzero,
                            slot_origin=joined_rd.slot_origin,
                            pred_bounds=comb_pb,
                            is_data_ptr=joined_rd.is_data_ptr,
                        )
                    out_l[REG_IDX[rd_m]] = joined_rd
                    return tuple(out_l)

                m_mi = RE_MOV_IMM.match(ops)
                if m_mi:
                    rd = norm_reg(m_mi.group(1))
                    if rd in REG_IDX:
                        imm = int(m_mi.group(2), 0)
                        rel = find_reloc(sec_reloc_map, addr, insn_size)
                        if opk == "movw":
                            if rel is not None and is_et_rel:
                                base_sym, expr_addend = parse_sym_expr(rel[1])
                                found_l, c_p, rr_l = resolve_sym_to_refs(base_sym, expr_addend + (imm & 0xFFFF))
                                is_dp = bool(rr_l) or (base_sym in data_sec_map) or any(ss in data_sec_map for ss, _ in sym_table.get(base_sym, ()))
                                if found_l:
                                    fn_addr_taken_targets.update(c_p)
                                    fn_escaped_or_gpr_code_targets.update(c_p)
                                    out_l[REG_IDX[rd]] = make_val(
                                        code_ptrs=frozenset(c_p),
                                        reloc_refs=frozenset({("MOVW_SYM", base_sym, imm & 0xFFFF, expr_addend)}),
                                        is_data_ptr=is_dp,
                                    )
                                else:
                                    out_l[REG_IDX[rd]] = make_val(has_unresolved=True, is_data_ptr=is_dp)
                            else:
                                c_v = frozenset({imm & 0xFFFF})
                                c_p, bad_m = classify_const_vals(c_v)
                                ib_cw, sc_cw = bounds_from_const_vals(c_v, False)
                                if not (is_et_rel and fn_start < 0x100):
                                    fn_addr_taken_targets.update(c_p)
                                    fn_escaped_or_gpr_code_targets.update(c_p)
                                out_l[REG_IDX[rd]] = make_val(
                                    has_unresolved=bad_m,
                                    code_ptrs=frozenset(c_p),
                                    const_vals=c_v,
                                    int_bounds=ib_cw,
                                    int_scale=sc_cw,
                                    is_data_ptr=(find_data_sec_for_vma(imm & 0xFFFF) is not None),
                                )
                        elif opk == "movt":
                            prev_v = st_in[REG_IDX[rd]]
                            if rel is not None and is_et_rel:
                                base_sym, _ = parse_sym_expr(rel[1])
                                c_p = set()
                                r_r = set()
                                unres_f = prev_v.has_unresolved or (prev_v.reloc_refs is TOP_SET)
                                matched = False
                                for rf in set_elems(prev_v.reloc_refs):
                                    if rf[0] == "MOVW_SYM" and rf[1] == base_sym:
                                        matched = True
                                        comb = ((imm & 0xFFFF) << 16) | rf[2]
                                        found_l, cp2, rr2 = resolve_sym_to_refs(base_sym, rf[3] + comb)
                                        if found_l and (cp2 or rr2):
                                            c_p |= cp2
                                            r_r |= rr2
                                        else:
                                            unres_f = True
                                if not matched:
                                    unres_f = True
                                fn_addr_taken_targets.update(c_p)
                                fn_escaped_or_gpr_code_targets.update(c_p)
                                out_l[REG_IDX[rd]] = make_val(
                                    has_unresolved=unres_f,
                                    code_ptrs=frozenset(c_p),
                                    reloc_refs=frozenset(r_r),
                                    is_data_ptr=prev_v.is_data_ptr or bool(r_r),
                                )
                            else:
                                c_v = set()
                                pv_cv = set_elems(prev_v.const_vals)
                                unres_f = prev_v.has_unresolved or (not pv_cv)
                                for lo in pv_cv:
                                    c_v.add((lo & 0xFFFF) | ((imm & 0xFFFF) << 16))
                                c_p, bad_m = classify_const_vals(c_v)
                                if bad_m:
                                    unres_f = True
                                fn_addr_taken_targets.update(c_p)
                                fn_escaped_or_gpr_code_targets.update(c_p)
                                out_l[REG_IDX[rd]] = make_val(
                                    has_unresolved=unres_f,
                                    code_ptrs=frozenset(c_p),
                                    const_vals=TOP_SET if prev_v.const_vals is TOP_SET else frozenset(c_v),
                                    is_data_ptr=any(find_data_sec_for_vma(v) is not None for v in c_v),
                                )
                        else:
                            # Check complementary conditional predicate materialization:
                            # `mov<c1> rd, #1; mov<c2> rd, #0` (or `#0` then `#1`, with optional IT)
                            if cond_exec and imm in (0, 1) and u >= 1:
                                p_m1 = u - 1
                                if p_m1 >= 0 and not is_data[p_m1] and RE_IT.match(parsed_insns[p_m1][2]):
                                    p_m1 -= 1
                                if p_m1 >= 0 and not is_data[p_m1]:
                                    _, _, p1_i, p1_ops, _, _, _, p1_cond, _, _ = parsed_insns[p_m1]
                                    mm1 = RE_MOV.match(p1_i)
                                    mi1 = RE_MOV_IMM.match(p1_ops) if (mm1 and mm1.group(1) == "mov") else None
                                    if (
                                        mi1 and norm_reg(mi1.group(1)) == rd
                                        and p1_cond == INVERT_COND.get(cond_s)
                                        and int(mi1.group(2), 0) == (1 - imm)
                                    ):
                                        true_c = p1_cond if imm == 0 else cond_s
                                        cref = find_cmp_cond_refinement(p_m1, true_c, reg_window_end=u)
                                        if cref is not None:
                                            ws_p, acts = cref
                                            p_bound = None
                                            for side_a, r_a, kind_a, pay_a in acts:
                                                if side_a == "taken" and kind_a == "bounds" and r_a != rd and pay_a is not None:
                                                    p_bound = (r_a, pay_a[0], pay_a[1], True)
                                                    break
                                            if p_bound is None:
                                                for side_a, r_a, kind_a, pay_a in acts:
                                                    if side_a == "taken" and kind_a in ("rel_nn_lt", "rel_nn_le") and r_a != rd and pay_a != rd:
                                                        p_bound = ("REL_NN_LT" if kind_a == "rel_nn_lt" else "REL_NN_LE", r_a, pay_a, True)
                                                        break
                                            if p_bound is None:
                                                for side_a, r_a, kind_a, pay_a in acts:
                                                    if side_a == "fallthrough" and kind_a == "bounds" and r_a != rd and pay_a is not None:
                                                        p_bound = (r_a, pay_a[0], pay_a[1], False)
                                                        break
                                            if p_bound is None:
                                                for side_a, r_a, kind_a, pay_a in acts:
                                                    if side_a == "fallthrough" and kind_a in ("rel_nn_lt", "rel_nn_le") and r_a != rd and pay_a != rd:
                                                        p_bound = ("REL_NN_LT" if kind_a == "rel_nn_lt" else "REL_NN_LE", r_a, pay_a, False)
                                                        break
                                            if p_bound is None and val_in[ws_p] is not None:
                                                mem_clean_p = True
                                                for kw_p in range(ws_p, u):
                                                    ki_mp = parsed_insns[kw_p][2]
                                                    if (
                                                        RE_PUSH.match(ki_mp) or RE_VPUSH.match(ki_mp) or RE_STORE.match(ki_mp)
                                                        or RE_STREX.match(ki_mp) or RE_SRS_DEC.match(ki_mp) or RE_SRS_INC.match(ki_mp)
                                                        or RE_VST_N.match(ki_mp) or RE_BL.match(ki_mp) or RE_BLX.match(ki_mp) or RE_SVC.match(ki_mp)
                                                    ):
                                                        mem_clean_p = False
                                                        break
                                                if mem_clean_p:
                                                    for side_a, r_a, kind_a, pay_a in acts:
                                                        if kind_a == "bounds" and r_a == rd and pay_a is not None:
                                                            sd_p = val_in[ws_p][REG_IDX[rd]].slot_origin
                                                            if sd_p is not None:
                                                                p_bound = (("SLOT", sd_p), pay_a[0], pay_a[1], side_a == "taken")
                                                                break
                                            if p_bound is not None:
                                                out_l[REG_IDX[rd]] = make_val(
                                                    has_unresolved=True,
                                                    int_bounds=(0, 1),
                                                    is_nonneg=True,
                                                    pred_bounds=p_bound,
                                                )
                                                return tuple(out_l), slots_out, esc_out, d_out
                            c_v = frozenset({to_u32(imm)})
                            c_p, bad_m = classify_const_vals(c_v)
                            ib_cm, sc_cm = bounds_from_const_vals(c_v, False)
                            if not (is_et_rel and fn_start < 0x100):
                                fn_addr_taken_targets.update(c_p)
                                fn_escaped_or_gpr_code_targets.update(c_p)
                            new_imm_v = make_val(
                                has_unresolved=bad_m,
                                code_ptrs=frozenset(c_p),
                                const_vals=c_v,
                                int_bounds=ib_cm,
                                int_scale=sc_cm,
                                is_data_ptr=(find_data_sec_for_vma(to_u32(imm)) is not None),
                            )
                            if cond_exec:
                                cref_u_im = find_cmp_cond_refinement(u, cond_s)
                                return _finish_cond_mov_rd(rd, new_imm_v, cref_u_im, imm_const_m=to_u32(imm)), slots_out, esc_out, d_out
                            out_l[REG_IDX[rd]] = new_imm_v
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, slots_out, esc_out, d_out

                m_mr = RE_MOV_REG.match(ops)
                if m_mr and opk == "mov":
                    rd, rn = norm_reg(m_mr.group(1)), norm_reg(m_mr.group(2))
                    if rd in REG_IDX:
                        cref_u_rg = find_cmp_cond_refinement(u, cond_s) if cond_exec else None
                        if rn in fp_d_u:
                            val_rg = make_val(
                                has_unresolved=True,
                                stack_ptrs=frozenset({fp_d_u[rn]}),
                            )
                        elif rn in REG_IDX:
                            st_t_rg = st_in
                            if cref_u_rg is not None:
                                for sa_r, ra_r, ka_r, pa_r in cref_u_rg[1]:
                                    if sa_r == "taken" and ra_r == rn:
                                        st_t_rg, _, _ = apply_refinement_action(st_t_rg, slots_out, ra_r, ka_r, pa_r)
                            rv_mv = st_t_rg[REG_IDX[rn]]
                            if cond_exec and cond_s in ("ls", "lo", "cc") and u not in ro_guard_invalid:
                                g_mv = find_unsigned_guard(u, rn, cond_s, allow_it=is_thumb)
                                if g_mv is not None:
                                    ro_guard_windows[u] = (g_mv[0], u)
                                    g_hi = g_mv[1]
                                    old_ib = rv_mv.int_bounds
                                    n_ib = (max(0, old_ib[0]), min(g_hi, old_ib[1])) if (old_ib is not None and max(0, old_ib[0]) <= min(g_hi, old_ib[1])) else (0, g_hi)
                                    rv_mv = make_val(
                                        has_unresolved=rv_mv.has_unresolved,
                                        has_entry_lr=rv_mv.has_entry_lr,
                                        has_restored_lr=rv_mv.has_restored_lr,
                                        code_ptrs=rv_mv.code_ptrs,
                                        const_vals=rv_mv.const_vals,
                                        reloc_refs=rv_mv.reloc_refs,
                                        bounded_table_slices=rv_mv.bounded_table_slices,
                                        pic_offs=rv_mv.pic_offs,
                                        stack_ptrs=rv_mv.stack_ptrs,
                                        stack_bounds=rv_mv.stack_bounds,
                                        is_unbounded_stack_ptr=rv_mv.is_unbounded_stack_ptr,
                                        int_bounds=n_ib,
                                        int_scale=1,
                                        is_nonneg=True,
                                        slot_origin=rv_mv.slot_origin,
                                        pred_bounds=rv_mv.pred_bounds,
                                        is_data_ptr=rv_mv.is_data_ptr,
                                    )
                            val_rg = rv_mv
                        elif rn == "r13":
                            if d_in != AMBIGUOUS_DEPTH:
                                val_rg = make_val(
                                    has_unresolved=True,
                                    stack_ptrs=frozenset({d_in}),
                                )
                            else:
                                val_rg = make_val(has_unresolved=True, is_unbounded_stack_ptr=True)
                        elif rn == "r15":
                            pcv = (addr + 4) if is_thumb else (addr + 8)
                            c_p, bad_m = classify_const_vals({pcv})
                            fn_addr_taken_targets.update(c_p)
                            fn_escaped_or_gpr_code_targets.update(c_p)
                            val_rg = make_val(
                                has_unresolved=bad_m,
                                code_ptrs=frozenset(c_p),
                                const_vals=frozenset({pcv}),
                            )
                        else:
                            val_rg = VAL_UNRES
                        if cond_exec:
                            return _finish_cond_mov_rd(rd, val_rg, cref_u_rg), slots_out, esc_out, d_out
                        out_l[REG_IDX[rd]] = val_rg
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, slots_out, esc_out, d_out

                m_mrs = RE_MOV_REG_SHIFT.match(ops)
                if m_mrs and opk == "mov":
                    rd, rn, sh_k, sh_s = norm_reg(m_mrs.group(1)), norm_reg(m_mrs.group(2)), m_mrs.group(3).lower(), int(m_mrs.group(4), 0)
                    if rd in REG_IDX and rn in REG_IDX:
                        rv_n = st_in[REG_IDX[rn]]
                        rv_cv = set_elems(rv_n.const_vals)
                        new_ib = None
                        new_sc = 1
                        if sh_k == "lsl" and 0 <= sh_s <= 4 and rv_n.int_bounds is not None:
                            slo, shi = rv_n.int_bounds[0] << sh_s, rv_n.int_bounds[1] << sh_s
                            if -MAX_INT_BOUND <= slo <= shi <= MAX_INT_BOUND:
                                new_ib = (slo, shi)
                                new_sc = min(16, rv_n.int_scale << sh_s)
                        elif sh_k == "lsr" and 0 <= sh_s <= 31:
                            if rv_n.int_bounds is not None and 0 <= rv_n.int_bounds[0] <= rv_n.int_bounds[1] <= MAX_INT_BOUND:
                                new_ib = (rv_n.int_bounds[0] >> sh_s, rv_n.int_bounds[1] >> sh_s)
                            elif sh_s >= 16:
                                new_ib = (0, 0xFFFFFFFF >> sh_s)
                        elif sh_k == "asr" and 0 <= sh_s <= 31 and rv_n.int_bounds is not None and rv_n.int_bounds[1] <= MAX_INT_BOUND:
                            new_ib = (rv_n.int_bounds[0] >> sh_s, rv_n.int_bounds[1] >> sh_s)
                        if not rv_n.has_unresolved and rv_cv and 0 <= sh_s <= 31:
                            if sh_k == "lsl":
                                new_cv = frozenset(to_u32(v << sh_s) for v in rv_cv)
                            elif sh_k == "lsr":
                                new_cv = frozenset(to_u32((v & 0xFFFFFFFF) >> sh_s) for v in rv_cv)
                            else:
                                new_cv = frozenset(to_u32(to_s32(v) >> sh_s) for v in rv_cv)
                            c_p, bad_m = classify_const_vals(new_cv)
                            fn_addr_taken_targets.update(c_p)
                            fn_escaped_or_gpr_code_targets.update(c_p)
                            out_l[REG_IDX[rd]] = make_val(
                                has_unresolved=bad_m,
                                code_ptrs=frozenset(c_p),
                                const_vals=new_cv,
                                int_bounds=new_ib,
                                int_scale=new_sc,
                            )
                        else:
                            out_l[REG_IDX[rd]] = make_val(has_unresolved=True, int_bounds=new_ib, int_scale=new_sc)
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, slots_out, esc_out, d_out

            # Handle ADR
            if RE_ADR.match(ins):
                m_rd = RE_FIRST_REG.match(ops)
                mt_adr = re.search(r",\s*(?:0x)?([0-9a-fA-F]+)\b", ops)
                if m_rd and mt_adr:
                    rd = norm_reg(m_rd.group(1))
                    if rd in REG_IDX:
                        t_addr = int(mt_adr.group(1), 16)
                        ti = is_valid_code_addr(t_addr)
                        if ti is not None:
                            fn_addr_taken_targets.add(ti)
                            fn_escaped_or_gpr_code_targets.add(ti)
                            out_l[REG_IDX[rd]] = make_val(
                                code_ptrs=frozenset({ti}),
                                const_vals=frozenset({t_addr}),
                            )
                        else:
                            out_l[REG_IDX[rd]] = make_val(
                                const_vals=frozenset({t_addr}),
                                is_data_ptr=(find_data_sec_for_vma(t_addr) is not None),
                            )
                st_res = tuple(out_l)
                if cond_exec:
                    st_res, _ = join_state(st_in, st_res)
                return st_res, slots_out, esc_out, d_out

            # Handle zero-extending loads LDRB / LDRH (Item 3a)
            mldrb = RE_LDRB.match(ins)
            mldrh = RE_LDRH.match(ins)
            if (mldrb or mldrh) and mo is not None and len(mo["pre_regs"]) == 1:
                rd = mo["pre_regs"][0]
                rb = mo["base"]
                if rd in REG_IDX:
                    hi_z = 255 if mldrb else 65535
                    out_l[REG_IDX[rd]] = make_val(has_unresolved=True, int_bounds=(0, hi_z), is_nonneg=True)
                if mo["wb_kind"] is not None and rb in REG_IDX and rb != rd:
                    if mo["wb_kind"] in ("pre_imm", "post_imm"):
                        rv_b = st_in[REG_IDX[rb]]
                        wb_d = mo["wb_imm"]
                        if rv_b.is_stack_ptr() and not rv_b.is_unbounded_stack_ptr:
                            if rv_b.stack_bounds is not None:
                                out_l[REG_IDX[rb]] = make_val(
                                    has_unresolved=True, stack_ptrs=TOP_SET,
                                    stack_bounds=(rv_b.stack_bounds[0] - wb_d, rv_b.stack_bounds[1] - wb_d),
                                )
                            else:
                                out_l[REG_IDX[rb]] = make_val(
                                    has_unresolved=True,
                                    stack_ptrs=frozenset(dp - wb_d for dp in set_elems(rv_b.stack_ptrs)),
                                )
                        else:
                            out_l[REG_IDX[rb]] = make_val(has_unresolved=True, is_unbounded_stack_ptr=rv_b.is_stack_ptr())
                    else:
                        out_l[REG_IDX[rb]] = make_val(has_unresolved=True, is_unbounded_stack_ptr=st_in[REG_IDX[rb]].is_stack_ptr())
                st_res = tuple(out_l)
                if cond_exec:
                    st_res, _ = join_state(st_in, st_res)
                return st_res, slots_out, esc_out, d_out

            # Handle AND #mask / UBFX / UXTB / UXTH / LSL / LSR / ASR / RSB (Item 3a)
            mand = RE_AND.match(ins)
            if mand:
                m_a3 = RE_AND_IMM_3.match(ops)
                m_a2 = RE_AND_IMM_2.match(ops)
                if m_a3 or m_a2:
                    rd = norm_reg((m_a3 or m_a2).group(1))
                    rn_and = norm_reg(ops.split(",", 2)[1].strip()) if m_a3 else rd
                    mask = int(m_a3.group(2) if m_a3 else m_a2.group(2), 0)
                    if rd in REG_IDX:
                        ib = (0, mask) if 0 <= mask <= MAX_INT_BOUND else None
                        kept_pb = None
                        if rn_and in REG_IDX and (mask & 1) != 0:
                            src_pb = st_in[REG_IDX[rn_and]].pred_bounds
                            if _pred_all_nz_true(src_pb) and not _pred_uses_reg(src_pb, {rd}):
                                kept_pb = src_pb
                        out_l[REG_IDX[rd]] = make_val(
                            has_unresolved=True,
                            int_bounds=ib,
                            is_nonneg=(mask >= 0 and (mask & 0x80000000) == 0),
                            pred_bounds=kept_pb,
                        )
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, slots_out, esc_out, d_out

            if RE_UBFX.match(ins):
                mu = RE_UBFX_OPS.match(ops)
                if mu:
                    rd = norm_reg(mu.group(1))
                    width = int(mu.group(3), 0)
                    if rd in REG_IDX:
                        ib = (0, (1 << width) - 1) if 1 <= width <= 16 else None
                        out_l[REG_IDX[rd]] = make_val(has_unresolved=True, int_bounds=ib, is_nonneg=(width <= 31))
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, slots_out, esc_out, d_out

            if RE_UXTB.match(ins) or RE_UXTH.match(ins):
                m_rd = RE_FIRST_REG.match(ops)
                if m_rd:
                    rd = norm_reg(m_rd.group(1))
                    if rd in REG_IDX:
                        hi_u = 255 if RE_UXTB.match(ins) else 65535
                        out_l[REG_IDX[rd]] = make_val(has_unresolved=True, int_bounds=(0, hi_u), is_nonneg=True)
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, slots_out, esc_out, d_out

            mlsl = RE_LSL.match(ins)
            mlsr = RE_LSR.match(ins)
            masr = RE_ASR.match(ins)
            if mlsl or mlsr or masr:
                m_l3 = RE_ALU_IMM.match(ops)
                m_l2 = RE_MOV_IMM.match(ops)
                if m_l3 or m_l2:
                    rd = norm_reg((m_l3 or m_l2).group(1))
                    rn = norm_reg(m_l3.group(2)) if m_l3 else rd
                    sh = int(m_l3.group(3) if m_l3 else m_l2.group(2), 0)
                    if rd in REG_IDX and rn in REG_IDX:
                        rv_n = st_in[REG_IDX[rn]]
                        rv_cv = set_elems(rv_n.const_vals)
                        new_ib = None
                        new_sc = 1
                        if mlsl and rv_n.int_bounds is not None and 0 <= sh <= 4:
                            slo, shi = rv_n.int_bounds[0] << sh, rv_n.int_bounds[1] << sh
                            if -MAX_INT_BOUND <= slo <= shi <= MAX_INT_BOUND:
                                new_ib = (slo, shi)
                                new_sc = min(16, rv_n.int_scale << sh)
                        elif mlsr and 0 <= sh <= 31:
                            if rv_n.int_bounds is not None and 0 <= rv_n.int_bounds[0] <= rv_n.int_bounds[1] <= MAX_INT_BOUND:
                                new_ib = (rv_n.int_bounds[0] >> sh, rv_n.int_bounds[1] >> sh)
                            elif sh >= 16:
                                new_ib = (0, 0xFFFFFFFF >> sh)
                        elif masr and 0 <= sh <= 31 and rv_n.int_bounds is not None and rv_n.int_bounds[1] <= MAX_INT_BOUND:
                            new_ib = (rv_n.int_bounds[0] >> sh, rv_n.int_bounds[1] >> sh)
                        if not rv_n.has_unresolved and rv_cv and 0 <= sh <= 31:
                            if mlsl:
                                new_cv = frozenset(to_u32(v << sh) for v in rv_cv)
                            elif mlsr:
                                new_cv = frozenset(to_u32((v & 0xFFFFFFFF) >> sh) for v in rv_cv)
                            else:
                                new_cv = frozenset(to_u32(to_s32(v) >> sh) for v in rv_cv)
                            c_p, bad_m = classify_const_vals(new_cv)
                            fn_addr_taken_targets.update(c_p)
                            fn_escaped_or_gpr_code_targets.update(c_p)
                            out_l[REG_IDX[rd]] = make_val(
                                has_unresolved=bad_m,
                                code_ptrs=frozenset(c_p),
                                const_vals=new_cv,
                                int_bounds=new_ib,
                                int_scale=new_sc,
                            )
                        else:
                            out_l[REG_IDX[rd]] = make_val(
                                has_unresolved=True,
                                int_bounds=new_ib,
                                int_scale=new_sc,
                                is_nonneg=(new_ib is not None and new_ib[0] >= 0) or (bool(mlsr) and sh >= 1),
                            )
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, slots_out, esc_out, d_out

            if RE_CLZ.match(ins):
                m_clz = RE_MOV_REG.match(ops)
                if m_clz:
                    rd = norm_reg(m_clz.group(1))
                    if rd in REG_IDX:
                        out_l[REG_IDX[rd]] = make_val(
                            has_unresolved=True,
                            int_bounds=(0, 32),
                            is_nonneg=True,
                        )
                st_res = tuple(out_l)
                if cond_exec:
                    st_res, _ = join_state(st_in, st_res)
                return st_res, slots_out, esc_out, d_out

            if RE_RSB.match(ins):
                m_ai3 = RE_ALU_IMM.match(ops)
                if m_ai3:
                    rd, rn, imm_r = norm_reg(m_ai3.group(1)), norm_reg(m_ai3.group(2)), int(m_ai3.group(3), 0)
                    if rd in REG_IDX and rn in REG_IDX:
                        rv_n = st_in[REG_IDX[rn]]
                        new_ib = None
                        if rv_n.int_bounds is not None:
                            rlo, rhi = imm_r - rv_n.int_bounds[1], imm_r - rv_n.int_bounds[0]
                            if -MAX_INT_BOUND <= rlo <= rhi <= MAX_INT_BOUND:
                                new_ib = (rlo, rhi)
                        out_l[REG_IDX[rd]] = make_val(has_unresolved=True, int_bounds=new_ib)
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, slots_out, esc_out, d_out

            # Handle ORR / BIC #imm (Thumb-2 #1 interworking + Item 4 code-addr validation)
            morr = RE_ORR.match(ins)
            mbic = RE_BIC.match(ins)
            if morr or mbic:
                m_ai3 = RE_ALU_IMM.match(ops)
                m_ai2 = RE_MOV_IMM.match(ops)
                if m_ai3 or m_ai2:
                    rd = norm_reg((m_ai3 or m_ai2).group(1))
                    rn = norm_reg(m_ai3.group(2)) if m_ai3 else rd
                    imm = int(m_ai3.group(3) if m_ai3 else m_ai2.group(2), 0)
                    if rd in REG_IDX and rn in REG_IDX:
                        rv = st_in[REG_IDX[rn]]
                        rv_cv = set_elems(rv.const_vals)
                        if imm == 1 and rv.code_ptrs:
                            new_cv = TOP_SET if rv.const_vals is TOP_SET else frozenset((v | 1) if morr else (v & ~1) for v in rv_cv)
                            out_l[REG_IDX[rd]] = make_val(
                                has_unresolved=rv.has_unresolved,
                                has_entry_lr=rv.has_entry_lr,
                                has_restored_lr=rv.has_restored_lr,
                                code_ptrs=rv.code_ptrs,
                                const_vals=new_cv,
                            )
                        elif not rv.has_unresolved and rv_cv and not rv.code_ptrs and not rv.bounded_table_slices:
                            new_cv = frozenset(to_u32(v | imm) if morr else to_u32(v & ~imm) for v in rv_cv)
                            c_p, bad_m = classify_const_vals(new_cv)
                            ib_ob, sc_ob = bounds_from_const_vals(new_cv, False)
                            fn_addr_taken_targets.update(c_p)
                            fn_escaped_or_gpr_code_targets.update(c_p)
                            out_l[REG_IDX[rd]] = make_val(
                                has_unresolved=bad_m,
                                code_ptrs=frozenset(c_p),
                                const_vals=new_cv,
                                int_bounds=ib_ob,
                                int_scale=sc_ob,
                                is_data_ptr=any(find_data_sec_for_vma(v) is not None for v in new_cv),
                            )
                        elif morr and rv.pred_bounds is not None and not _pred_uses_reg(rv.pred_bounds, {rd}) and all(c[0] not in ("REL_NN_LT", "REL_NN_LE") and c[3] is False for c in _pred_clauses(rv.pred_bounds)):
                            out_l[REG_IDX[rd]] = make_val(has_unresolved=True, pred_bounds=rv.pred_bounds)
                        else:
                            out_l[REG_IDX[rd]] = VAL_UNRES
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, slots_out, esc_out, d_out
                if morr:
                    m_or3 = RE_ADD_REG_3.match(ops)
                    m_or2 = RE_ADD_REG_2.match(ops) if not m_or3 else None
                    if m_or3 or m_or2:
                        if m_or3:
                            rd, ra_o, rb_o, sh_o = norm_reg(m_or3.group(1)), norm_reg(m_or3.group(2)), norm_reg(m_or3.group(3)), m_or3.group(4)
                        else:
                            rd = ra_o = norm_reg(m_or2.group(1))
                            rb_o, sh_o = norm_reg(m_or2.group(2)), None
                        if rd in REG_IDX:
                            prop_pb = None
                            if ra_o in REG_IDX:
                                pba = st_in[REG_IDX[ra_o]].pred_bounds
                                if pba is not None and not _pred_uses_reg(pba, {rd}) and all(c[0] not in ("REL_NN_LT", "REL_NN_LE") and c[3] is False for c in _pred_clauses(pba)):
                                    prop_pb = pba
                            if prop_pb is None and sh_o is None and rb_o in REG_IDX:
                                pbb = st_in[REG_IDX[rb_o]].pred_bounds
                                if pbb is not None and not _pred_uses_reg(pbb, {rd}) and all(c[0] not in ("REL_NN_LT", "REL_NN_LE") and c[3] is False for c in _pred_clauses(pbb)):
                                    prop_pb = pbb
                            if prop_pb is not None:
                                out_l[REG_IDX[rd]] = make_val(has_unresolved=True, pred_bounds=prop_pb)
                            else:
                                out_l[REG_IDX[rd]] = VAL_UNRES
                        st_res = tuple(out_l)
                        if cond_exec:
                            st_res, _ = join_state(st_in, st_res)
                        return st_res, slots_out, esc_out, d_out

            # Handle ADD / SUB
            madd = RE_ADD.match(ins)
            msub = RE_SUB.match(ins)
            if madd or msub:
                is_add_op = bool(madd)
                # (a) add/sub rDst, pc, #imm
                m_apc = RE_ALU_PC_IMM.match(ops)
                if m_apc:
                    rd = norm_reg(m_apc.group(1))
                    if rd in REG_IDX:
                        imm = int(m_apc.group(2), 0)
                        pc_base = ((addr + 4) & ~3) if is_thumb else (addr + 8)
                        val_a = to_u32(pc_base + imm if is_add_op else pc_base - imm)
                        c_p, bad_m = classify_const_vals({val_a})
                        fn_addr_taken_targets.update(c_p)
                        fn_escaped_or_gpr_code_targets.update(c_p)
                        out_l[REG_IDX[rd]] = make_val(
                            has_unresolved=bad_m,
                            code_ptrs=frozenset(c_p),
                            const_vals=frozenset({val_a}),
                            is_data_ptr=(find_data_sec_for_vma(val_a) is not None),
                        )
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, slots_out, esc_out, d_out

                # (b) PIC add rDst, pc, rOff / add rDst, rOff, pc / Thumb add rOff, pc
                if is_add_op:
                    m3a = RE_ADD_PC_REG_3.match(ops)
                    m3b = RE_ADD_REG_PC_3.match(ops)
                    m2 = RE_ADD_REG_PC_2.match(ops)
                    if m3a or m3b or m2:
                        if m3a:
                            rd, rn = norm_reg(m3a.group(1)), norm_reg(m3a.group(2))
                        elif m3b:
                            rd, rn = norm_reg(m3b.group(1)), norm_reg(m3b.group(2))
                        else:
                            rd = rn = norm_reg(m2.group(1))
                        if rd in REG_IDX and rn in REG_IDX:
                            rv = st_in[REG_IDX[rn]]
                            pc_val = (addr + 4) if is_thumb else (addr + 8)
                            c_p = set()
                            c_v = set()
                            r_r = set()
                            unres_f = rv.has_unresolved
                            gpr_c_p = set()
                            rv_rr = set_elems(rv.reloc_refs)
                            rv_cv = set_elems(rv.const_vals)
                            rv_po = set_elems(rv.pic_offs)
                            if not rv_rr and not rv_cv and not rv_po:
                                unres_f = True
                            has_pic_rel = any(rf[0] in ("PCREL", "PIC_LIT_OFF") for rf in rv_rr)
                            for rf in rv_rr:
                                if rf[0] == "PCREL":
                                    _, bsym, rw, lit_a = rf
                                    if bsym == "_GLOBAL_OFFSET_TABLE_":
                                        r_r.add(("GOT_BASE",))
                                    else:
                                        off_in_sym = to_s32(rw) + pc_val - lit_a
                                        found_l, cp2, rr2 = resolve_sym_to_refs(bsym, off_in_sym)
                                        if found_l and (cp2 or rr2):
                                            c_p |= cp2
                                            gpr_c_p |= cp2
                                            r_r |= rr2
                                        else:
                                            unres_f = True
                                elif rf[0] == "PIC_LIT_OFF":
                                    res_v = to_u32(pc_val + rf[1])
                                    c_v.add(res_v)
                                    cp_v, bad_v = classify_const_vals({res_v})
                                    c_p |= cp_v
                                    gpr_c_p |= cp_v
                                    if bad_v:
                                        unres_f = True
                                else:
                                    unres_f = True
                            if not has_pic_rel:
                                for off_v in rv_cv:
                                    if is_et_rel and off_v == 0:
                                        continue
                                    res_v = to_u32(pc_val + off_v)
                                    c_v.add(res_v)
                                    cp_v, bad_v = classify_const_vals({res_v})
                                    c_p |= cp_v
                                    gpr_c_p |= cp_v
                                    if bad_v:
                                        unres_f = True
                            for po_item in rv_po:
                                if po_item[0] == "GUARDED_PIC":
                                    _, dsec_p, ev_p, st_p, max_p = po_item
                                    pts = verify_guarded_pic_slots(dsec_p, ev_p, st_p, max_p, pc_val)
                                    if pts is None:
                                        pts = verify_guarded_pic_slots(dsec_p, ev_p, st_p, max_p, ev_p)
                                    if pts:
                                        c_p |= pts
                                    else:
                                        unres_f = True
                                else:
                                    dsec, ss_s, ss_e, bv = po_item
                                    pts = scan_pic_table_with_anchor(dsec, ss_s, ss_e, pc_val)
                                    if not pts:
                                        pts = scan_pic_table_with_anchor(dsec, ss_s, ss_e, bv)
                                    if pts:
                                        c_p |= pts
                                    else:
                                        unres_f = True
                            fn_addr_taken_targets.update(c_p)
                            fn_escaped_or_gpr_code_targets.update(gpr_c_p)
                            is_dp = bool(r_r) or any(find_data_sec_for_vma(v) is not None for v in c_v)
                            out_l[REG_IDX[rd]] = make_val(
                                has_unresolved=unres_f,
                                code_ptrs=frozenset(c_p),
                                const_vals=frozenset(c_v),
                                reloc_refs=frozenset(r_r),
                                is_data_ptr=is_dp,
                            )
                        st_res = tuple(out_l)
                        if cond_exec:
                            st_res, _ = join_state(st_in, st_res)
                        return st_res, slots_out, esc_out, d_out

                # (c) add/sub rDst, rSrc, #imm (or 2-op adds/subs rDst, #imm)
                m_ai3 = RE_ALU_IMM.match(ops)
                m_ai2 = RE_MOV_IMM.match(ops)
                if m_ai3 or m_ai2:
                    rd = norm_reg((m_ai3 or m_ai2).group(1))
                    rn = norm_reg(m_ai3.group(2)) if m_ai3 else rd
                    imm = int(m_ai3.group(3) if m_ai3 else m_ai2.group(2), 0)
                    if 0xFFFFF000 <= imm <= 0xFFFFFFFF:
                        imm -= 0x100000000
                    delta = imm if is_add_op else -imm
                    if rd in REG_IDX:
                        if rn == "r13":
                            if d_in != AMBIGUOUS_DEPTH:
                                out_l[REG_IDX[rd]] = make_val(
                                    has_unresolved=True,
                                    stack_ptrs=frozenset({d_in - delta}),
                                )
                            else:
                                out_l[REG_IDX[rd]] = make_val(has_unresolved=True, is_unbounded_stack_ptr=True)
                        elif rn in fp_d_u:
                            out_l[REG_IDX[rd]] = make_val(
                                has_unresolved=True,
                                stack_ptrs=frozenset({fp_d_u[rn] - delta}),
                            )
                        elif rn in REG_IDX:
                            rv = st_in[REG_IDX[rn]]
                            if delta == 0:
                                out_l[REG_IDX[rd]] = rv
                            else:
                                rv_cv = set_elems(rv.const_vals)
                                rv_rr = set_elems(rv.reloc_refs)
                                rv_bts = set_elems(rv.bounded_table_slices)
                                rv_sp = set_elems(rv.stack_ptrs)
                                new_cv = TOP_SET if rv.const_vals is TOP_SET else frozenset(to_u32(v + delta) for v in rv_cv)
                                new_rr = TOP_SET if rv.reloc_refs is TOP_SET else frozenset(
                                    ("SYM", rf[1], rf[2] + delta)
                                    for rf in rv_rr
                                    if rf[0] == "SYM"
                                )
                                new_bts = frozenset(
                                    (ds, to_u32(bv + delta), st_b, lo_b, hi_b)
                                    for ds, bv, st_b, lo_b, hi_b in rv_bts
                                )
                                new_sp = TOP_SET if rv.stack_ptrs is TOP_SET else frozenset(dp - delta for dp in rv_sp)
                                new_sb = (rv.stack_bounds[0] - delta, rv.stack_bounds[1] - delta) if rv.stack_bounds is not None else None
                                new_ib = None
                                new_sc = 1
                                if rv.int_bounds is not None:
                                    if rv.int_bounds[1] == INF_BOUND:
                                        nlo = rv.int_bounds[0] + delta
                                        if 0 <= nlo <= MAX_INT_BOUND:
                                            new_ib = (nlo, INF_BOUND)
                                    else:
                                        nlo, nhi = rv.int_bounds[0] + delta, rv.int_bounds[1] + delta
                                        if -MAX_INT_BOUND <= nlo <= nhi <= MAX_INT_BOUND:
                                            new_ib = (nlo, nhi)
                                            new_sc = min(rv.int_scale, pow2_div(delta))
                                # Item 4: Validate shifted const_vals against [fn_start, fn_end)
                                c_p_add = set()
                                bad_mid_add = False
                                if new_cv is not TOP_SET and new_cv:
                                    c_p_add, bad_mid_add = classify_const_vals(new_cv)
                                fn_addr_taken_targets.update(c_p_add)
                                fn_escaped_or_gpr_code_targets.update(c_p_add)
                                unres_f = (
                                    rv.has_unresolved or rv.has_caller_lr or bool(rv.pic_offs)
                                    or bad_mid_add
                                    or (bool(rv.code_ptrs) and not rv_cv)
                                )
                                if any(rf[0] != "SYM" for rf in rv_rr):
                                    unres_f = True
                                is_dp = (
                                    rv.is_data_ptr or bool(new_bts) or bool(new_rr)
                                    or (new_cv is not TOP_SET and any(find_data_sec_for_vma(v) is not None for v in new_cv))
                                )
                                out_l[REG_IDX[rd]] = make_val(
                                    has_unresolved=unres_f,
                                    code_ptrs=frozenset(c_p_add),
                                    const_vals=new_cv,
                                    reloc_refs=new_rr,
                                    bounded_table_slices=new_bts,
                                    stack_ptrs=new_sp,
                                    stack_bounds=new_sb,
                                    is_unbounded_stack_ptr=rv.is_unbounded_stack_ptr,
                                    int_bounds=new_ib,
                                    int_scale=new_sc,
                                    is_data_ptr=is_dp,
                                )
                        else:
                            out_l[REG_IDX[rd]] = VAL_UNRES
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, slots_out, esc_out, d_out

                # (d) add/sub rDst, rA, rB[, shift] (or 2-op add rA, rB)
                m_r3 = RE_ADD_REG_3.match(ops)
                m_r2 = RE_ADD_REG_2.match(ops)
                if m_r3 or m_r2:
                    if m_r3:
                        rd = norm_reg(m_r3.group(1))
                        ra = norm_reg(m_r3.group(2))
                        rb = norm_reg(m_r3.group(3))
                        shift_str = m_r3.group(4)
                        has_shift = shift_str is not None
                    else:
                        rd = ra = norm_reg(m_r2.group(1))
                        rb = norm_reg(m_r2.group(2))
                        shift_str = None
                        has_shift = False
                    sh_lsl_amt = None
                    if not has_shift:
                        sh_lsl_amt = 0
                    else:
                        m_sh = RE_SHIFT_IMM.match(shift_str.strip().lower())
                        if m_sh and m_sh.group(1) == "lsl" and 0 <= int(m_sh.group(2), 0) <= 4:
                            sh_lsl_amt = int(m_sh.group(2), 0)

                    if rd in REG_IDX and ra in REG_IDX and rb in REG_IDX:
                        va = st_in[REG_IDX[ra]]
                        vb = st_in[REG_IDX[rb]]
                        if ra in fp_d_u and not va.is_stack_ptr():
                            va = make_val(has_unresolved=True, stack_ptrs=frozenset({fp_d_u[ra]}))
                        if rb in fp_d_u and not vb.is_stack_ptr():
                            vb = make_val(has_unresolved=True, stack_ptrs=frozenset({fp_d_u[rb]}))
                        va_rr, vb_rr = set_elems(va.reloc_refs), set_elems(vb.reloc_refs)
                        va_po, vb_po = set_elems(va.pic_offs), set_elems(vb.pic_offs)
                        va_cv, vb_cv = set_elems(va.const_vals), set_elems(vb.const_vals)
                        # Case i: .o GOT_BASE + GOTOFF
                        if is_add_op and not has_shift and (("GOT_BASE",) in va_rr or ("GOT_BASE",) in vb_rr):
                            g_v, o_v = (va, vb) if ("GOT_BASE",) in va_rr else (vb, va)
                            o_rr = set_elems(o_v.reloc_refs)
                            c_p = set()
                            r_r = set()
                            unres_f = g_v.has_unresolved or o_v.has_unresolved
                            for rf in o_rr:
                                if rf[0] == "GOTOFF":
                                    found_l, cp2, rr2 = resolve_sym_to_refs(rf[1], rf[2])
                                    if found_l and (cp2 or rr2):
                                        c_p |= cp2
                                        r_r |= rr2
                                    else:
                                        unres_f = True
                                else:
                                    unres_f = True
                            if not o_rr:
                                unres_f = True
                            fn_addr_taken_targets.update(c_p)
                            fn_escaped_or_gpr_code_targets.update(c_p)
                            out_l[REG_IDX[rd]] = make_val(
                                has_unresolved=unres_f,
                                code_ptrs=frozenset(c_p),
                                reloc_refs=frozenset(r_r),
                                is_data_ptr=bool(r_r),
                            )
                        # Case ii: PIC offset + base (table base or code_ptr anchor)
                        elif is_add_op and not has_shift and (va_po or vb_po):
                            p_v, b_v = (va, vb) if va_po else (vb, va)
                            c_p = set()
                            unres_f = p_v.has_unresolved or b_v.has_unresolved
                            anchors = set()
                            for v_b in set_elems(b_v.const_vals):
                                anchors.add(v_b)
                            for t_b in b_v.code_ptrs:
                                anchors.add(instrs[t_b][0])
                            for rf in set_elems(b_v.reloc_refs):
                                if rf[0] == "SYM":
                                    anchors.add(rf[2])
                            for po_item in set_elems(p_v.pic_offs):
                                if po_item[0] == "GUARDED_PIC":
                                    _, dsec_p, ev_p, st_p, max_p = po_item
                                    matched_any = False
                                    for anc in (anchors or {ev_p}):
                                        pts = verify_guarded_pic_slots(dsec_p, ev_p, st_p, max_p, anc)
                                        if pts:
                                            c_p |= pts
                                            matched_any = True
                                        else:
                                            unres_f = True
                                    if not matched_any:
                                        unres_f = True
                                else:
                                    dsec, ss_s, ss_e, bv = po_item
                                    if anchors:
                                        for anc in anchors:
                                            c_p |= scan_pic_table_with_anchor(dsec, ss_s, ss_e, anc)
                                    else:
                                        c_p |= scan_pic_table_with_anchor(dsec, ss_s, ss_e, bv)
                            if not c_p:
                                unres_f = True
                            fn_addr_taken_targets.update(c_p)
                            out_l[REG_IDX[rd]] = make_val(has_unresolved=unres_f, code_ptrs=frozenset(c_p))
                        # Case iii: Pure constant + constant (unshifted)
                        elif (
                            not has_shift and not va.has_unresolved and not vb.has_unresolved
                            and va_cv and vb_cv
                            and not va.bounded_table_slices and not vb.bounded_table_slices
                            and not va.reloc_refs and not vb.reloc_refs
                        ):
                            res_c = set()
                            for a_c in va_cv:
                                for b_c in vb_cv:
                                    res_c.add(to_u32(a_c + to_s32(b_c) if is_add_op else a_c - to_s32(b_c)))
                            c_p, bad_m = classify_const_vals(res_c)
                            ib_rc, sc_rc = bounds_from_const_vals(frozenset(res_c), False)
                            fn_addr_taken_targets.update(c_p)
                            fn_escaped_or_gpr_code_targets.update(c_p)
                            out_l[REG_IDX[rd]] = make_val(
                                has_unresolved=bad_m,
                                code_ptrs=frozenset(c_p),
                                const_vals=frozenset(res_c),
                                int_bounds=ib_rc,
                                int_scale=sc_rc,
                                is_data_ptr=any(find_data_sec_for_vma(v) is not None for v in res_c),
                            )
                        # Case iii-b: Stack pointer + register offset (Item 3a)
                        elif va.is_stack_ptr() or (is_add_op and not has_shift and vb.is_stack_ptr()):
                            sp_v, off_v, off_rname = (va, vb, rb) if va.is_stack_ptr() else (vb, va, ra)
                            if sp_v.is_unbounded_stack_ptr:
                                out_l[REG_IDX[rd]] = make_val(has_unresolved=True, is_unbounded_stack_ptr=True)
                            else:
                                sp_el = set_elems(sp_v.stack_ptrs) if sp_v.stack_bounds is None else EMPTY_FS
                                sp_rng = sp_v.stack_bounds if sp_v.stack_bounds is not None else (
                                    (min(sp_el), max(sp_el)) if (sp_v.stack_ptrs is not TOP_SET and sp_el) else None
                                )
                                off_cv = set_elems(off_v.const_vals)
                                eff_off_ib = off_v.int_bounds
                                if cond_exec and u not in ro_guard_invalid:
                                    if cond_s in ("ls", "lo", "cc"):
                                        g_ad = find_unsigned_guard(u, off_rname, cond_s, allow_it=is_thumb)
                                        if g_ad is not None:
                                            ro_guard_windows[u] = (g_ad[0], u)
                                            g_hi = g_ad[1]
                                            if eff_off_ib is not None:
                                                nlo = max(0, eff_off_ib[0])
                                                nhi = min(g_hi, eff_off_ib[1])
                                                eff_off_ib = (nlo, nhi) if nlo <= nhi else (0, g_hi)
                                            else:
                                                eff_off_ib = (0, g_hi)
                                    cref_ad = find_cmp_cond_refinement(u, cond_s)
                                    if cref_ad is not None:
                                        for sa_ad, ra_ad, ka_ad, pa_ad in cref_ad[1]:
                                            if sa_ad == "taken" and ra_ad == off_rname and ka_ad == "bounds" and pa_ad is not None:
                                                if eff_off_ib is not None:
                                                    nlo = max(pa_ad[0], eff_off_ib[0])
                                                    nhi = min(pa_ad[1], eff_off_ib[1])
                                                    eff_off_ib = (nlo, nhi) if nlo <= nhi else pa_ad
                                                else:
                                                    eff_off_ib = pa_ad
                                if (
                                    sp_el and sp_v.stack_ptrs is not TOP_SET and sp_v.stack_bounds is None
                                    and not off_v.has_unresolved and off_cv and sh_lsl_amt is not None
                                ):
                                    new_sp = set()
                                    for dp in sp_el:
                                        for oc in off_cv:
                                            d_step = to_s32(oc) << sh_lsl_amt
                                            new_sp.add(dp - d_step if is_add_op else dp + d_step)
                                    out_l[REG_IDX[rd]] = make_val(has_unresolved=True, stack_ptrs=frozenset(new_sp))
                                elif sp_rng is not None and eff_off_ib is not None and eff_off_ib[1] <= MAX_INT_BOUND and sh_lsl_amt is not None:
                                    ib_lo, ib_hi = eff_off_ib
                                    o_lo, o_hi = ib_lo << sh_lsl_amt, ib_hi << sh_lsl_amt
                                    if is_add_op:
                                        sb_new = (sp_rng[0] - o_hi, sp_rng[1] - o_lo)
                                    else:
                                        sb_new = (sp_rng[0] + o_lo, sp_rng[1] + o_hi)
                                    if -MAX_INT_BOUND <= sb_new[0] <= sb_new[1] <= MAX_INT_BOUND:
                                        out_l[REG_IDX[rd]] = make_val(has_unresolved=True, stack_ptrs=TOP_SET, stack_bounds=sb_new)
                                    else:
                                        out_l[REG_IDX[rd]] = make_val(has_unresolved=True, is_unbounded_stack_ptr=True)
                                else:
                                    out_l[REG_IDX[rd]] = make_val(has_unresolved=True, is_unbounded_stack_ptr=True)
                        # Case iv (Item 1): Single bounded_table_slices ONLY!
                        # Adding ANY register to an existing bounded_table_slices -> clear slices & VAL_UNRES (is_data_ptr=True)!
                        elif va.bounded_table_slices or vb.bounded_table_slices:
                            out_l[REG_IDX[rd]] = make_val(has_unresolved=True, is_data_ptr=True)
                        else:
                            made_slice = False
                            if is_add_op and sh_lsl_amt is not None and 0 <= sh_lsl_amt <= 3:
                                bases_a, ok_a = extract_exact_ro_bases(va, 0)
                                bases_b, ok_b = ([], False) if has_shift else extract_exact_ro_bases(vb, 0)
                                idx_cand = None
                                base_cand = None
                                if ok_a and bases_a:
                                    base_cand, idx_cand = bases_a, (vb, rb, sh_lsl_amt)
                                elif ok_b and bases_b:
                                    base_cand, idx_cand = bases_b, (va, ra, 0)
                                if base_cand is not None and idx_cand is not None:
                                    iv_val, iv_reg, iv_sh = idx_cand
                                    eff_ib = iv_val.int_bounds
                                    eff_sc = iv_val.int_scale
                                    if cond_s in ("ls", "lo", "cc") and u not in ro_guard_invalid:
                                        g_sl = find_unsigned_guard(u, iv_reg, cond_s, allow_it=is_thumb)
                                        if g_sl is not None:
                                            ro_guard_windows[u] = (g_sl[0], u)
                                            g_hi = g_sl[1]
                                            if eff_ib is not None:
                                                nlo = max(0, eff_ib[0])
                                                nhi = min(g_hi, eff_ib[1])
                                                eff_ib = (nlo, nhi) if nlo <= nhi else (0, g_hi)
                                            else:
                                                eff_ib = (0, g_hi)
                                            eff_sc = 1
                                    if eff_ib is not None and 0 <= eff_ib[0] <= eff_ib[1] <= MAX_INT_BOUND:
                                        lo_i, hi_i = eff_ib
                                        eff_st = eff_sc << iv_sh
                                        if (lo_i % eff_sc) == 0 and (hi_i % eff_sc) == 0 and eff_st in (1, 2, 4, 8):
                                            k_hi = (hi_i - lo_i) // eff_sc
                                            if 0 <= k_hi <= 4096:
                                                sl_set = frozenset(
                                                    (ds, to_u32(bv + (lo_i << iv_sh)), eff_st, 0, k_hi)
                                                    for ds, bv in base_cand
                                                )
                                                out_l[REG_IDX[rd]] = make_val(bounded_table_slices=sl_set)
                                                made_slice = True
                            if not made_slice:
                                # Pure integer interval add/sub OR Fail-Closed data-ptr propagation
                                new_ib = None
                                new_sc = 1
                                if (
                                    va.int_bounds is not None and vb.int_bounds is not None
                                    and sh_lsl_amt is not None and not va.is_data_ptr and not vb.is_data_ptr
                                ):
                                    alo, ahi = va.int_bounds
                                    blo, bhi = vb.int_bounds[0] << sh_lsl_amt, vb.int_bounds[1] << sh_lsl_amt
                                    nlo, nhi = (alo + blo, ahi + bhi) if is_add_op else (alo - bhi, ahi - blo)
                                    if -MAX_INT_BOUND <= nlo <= nhi <= MAX_INT_BOUND:
                                        new_ib = (nlo, nhi)
                                        new_sc = min(va.int_scale, min(16, vb.int_scale << sh_lsl_amt))
                                dp_flag = (
                                    va.is_data_ptr or vb.is_data_ptr
                                    or bool(extract_any_data_refs(va)) or bool(extract_any_data_refs(vb))
                                )
                                out_l[REG_IDX[rd]] = make_val(
                                    has_unresolved=True,
                                    int_bounds=new_ib,
                                    int_scale=new_sc,
                                    is_data_ptr=dp_flag,
                                )
                    elif rd in REG_IDX:
                        # Handle add/sub rD, sp, rB[, shift]
                        if ra == "r13" and rb in REG_IDX:
                            vb = st_in[REG_IDX[rb]]
                            eff_ib = vb.int_bounds
                            if cond_s in ("ls", "lo", "cc") and u not in ro_guard_invalid:
                                g_sp = find_unsigned_guard(u, rb, cond_s, allow_it=is_thumb)
                                if g_sp is not None:
                                    ro_guard_windows[u] = (g_sp[0], u)
                                    g_hi = g_sp[1]
                                    if eff_ib is not None:
                                        nlo = max(0, eff_ib[0])
                                        nhi = min(g_hi, eff_ib[1])
                                        eff_ib = (nlo, nhi) if nlo <= nhi else (0, g_hi)
                                    else:
                                        eff_ib = (0, g_hi)
                            if d_in != AMBIGUOUS_DEPTH and eff_ib is not None and eff_ib[1] <= MAX_INT_BOUND and sh_lsl_amt is not None:
                                o_lo, o_hi = eff_ib[0] << sh_lsl_amt, eff_ib[1] << sh_lsl_amt
                                if o_lo == o_hi:
                                    out_l[REG_IDX[rd]] = make_val(
                                        has_unresolved=True,
                                        stack_ptrs=frozenset({d_in - o_lo if is_add_op else d_in + o_lo}),
                                    )
                                else:
                                    sb_new = (d_in - o_hi, d_in - o_lo) if is_add_op else (d_in + o_lo, d_in + o_hi)
                                    if -MAX_INT_BOUND <= sb_new[0] <= sb_new[1] <= MAX_INT_BOUND:
                                        out_l[REG_IDX[rd]] = make_val(has_unresolved=True, stack_ptrs=TOP_SET, stack_bounds=sb_new)
                                    else:
                                        out_l[REG_IDX[rd]] = make_val(has_unresolved=True, is_unbounded_stack_ptr=True)
                            else:
                                out_l[REG_IDX[rd]] = make_val(has_unresolved=True, is_unbounded_stack_ptr=True)
                        else:
                            out_l[REG_IDX[rd]] = VAL_UNRES
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, slots_out, esc_out, d_out

            # Handle 32-bit LDR
            mldr = RE_LDR32.match(ins)
            if mldr and mo is not None and len(mo["pre_regs"]) == 1:
                rd = mo["pre_regs"][0]
                rb = mo["base"]
                # (a) PC-relative literal pool load
                if rb == "r15" and mo["off_kind"] == "imm":
                    if rd in REG_IDX:
                        mc = re.match(r"^\(?(?:0x)?([0-9a-fA-F]+)\b", comment)
                        if mc:
                            lit_addr = int(mc.group(1), 16)
                        else:
                            pc_base = ((addr + 4) & ~3) if is_thumb else (addr + 8)
                            lit_addr = to_u32(pc_base + mo["disp"])
                        lit_rel = find_reloc(sec_reloc_map, lit_addr, 4)
                        if lit_rel is not None and is_et_rel:
                            rtype, sym_expr = lit_rel
                            raw_w = 0
                            if sec_bytes and 0 <= (lit_addr - sec_vma) <= len(sec_bytes) - 4:
                                raw_w = int.from_bytes(sec_bytes[lit_addr - sec_vma:lit_addr - sec_vma + 4], "little")
                            base_sym, expr_addend = parse_sym_expr(sym_expr)
                            sym_is_dp = (base_sym in data_sec_map) or any(ss in data_sec_map for ss, _ in sym_table.get(base_sym, ()))
                            if rtype in ("R_ARM_GOTPC", "R_ARM_GOT_BREL12", "R_ARM_REL32", "R_ARM_REL32_NOI"):
                                out_l[REG_IDX[rd]] = make_val(
                                    reloc_refs=frozenset({("PCREL", base_sym, raw_w, lit_addr)}),
                                    is_data_ptr=sym_is_dp,
                                )
                            elif rtype == "R_ARM_GOT32":
                                out_l[REG_IDX[rd]] = make_val(
                                    reloc_refs=frozenset({("GOT32", base_sym, expr_addend)}),
                                    is_data_ptr=sym_is_dp,
                                )
                            elif rtype in ("R_ARM_GOTOFF32", "R_ARM_GOTOFF12"):
                                out_l[REG_IDX[rd]] = make_val(
                                    reloc_refs=frozenset({("GOTOFF", base_sym, expr_addend)}),
                                    is_data_ptr=sym_is_dp,
                                )
                            elif rtype in ("R_ARM_ABS32", "R_ARM_ABS32_NOI", "R_ARM_TARGET1"):
                                addend = expr_addend if (expr_addend != 0 and raw_w == 0) else to_s32(raw_w)
                                found_l, cp2, rr2 = resolve_sym_to_refs(base_sym, addend)
                                if found_l and (cp2 or rr2):
                                    fn_addr_taken_targets.update(cp2)
                                    fn_escaped_or_gpr_code_targets.update(cp2)
                                    out_l[REG_IDX[rd]] = make_val(
                                        code_ptrs=frozenset(cp2),
                                        reloc_refs=frozenset(rr2),
                                        is_data_ptr=bool(rr2) or sym_is_dp,
                                    )
                                else:
                                    out_l[REG_IDX[rd]] = make_val(has_unresolved=True, is_data_ptr=sym_is_dp)
                            else:
                                out_l[REG_IDX[rd]] = make_val(has_unresolved=True, is_data_ptr=sym_is_dp)
                        else:
                            lit_val = literal_words.get((sec, lit_addr))
                            if lit_val is None and sec_bytes and 0 <= (lit_addr - sec_vma) <= len(sec_bytes) - 4:
                                lit_val = int.from_bytes(sec_bytes[lit_addr - sec_vma:lit_addr - sec_vma + 4], "little")
                            if lit_val is not None:
                                is_pic_pc_off = False
                                for k_u in range(u + 1, min(n, u + 8)):
                                    if is_data[k_u]:
                                        break
                                    _, _, ki_u, kops_u, _, _, _, _, kw_u, mo_ku = parsed_insns[k_u]
                                    if RE_ADD.match(ki_u):
                                        ma_pc3 = RE_ADD_PC_REG_3.match(kops_u)
                                        mb_pc3 = RE_ADD_REG_PC_3.match(kops_u)
                                        mc_pc2 = RE_ADD_REG_PC_2.match(kops_u)
                                        if (
                                            (ma_pc3 and norm_reg(ma_pc3.group(2)) == rd)
                                            or (mb_pc3 and norm_reg(mb_pc3.group(2)) == rd)
                                            or (mc_pc2 and norm_reg(mc_pc2.group(1)) == rd)
                                        ):
                                            is_pic_pc_off = True
                                            break
                                    if (
                                        mo_ku is not None
                                        and mo_ku["base"] == "r15"
                                        and mo_ku["off_kind"] == "reg"
                                        and mo_ku["idx_reg"] == rd
                                        and "r15" not in mo_ku["pre_regs"]
                                    ):
                                        is_pic_pc_off = True
                                        break
                                    if (
                                        RE_BRANCH.match(ki_u) or RE_CBZ.match(ki_u)
                                        or RE_BX.match(ki_u) or RE_TB.match(ki_u)
                                        or RE_BL.match(ki_u) or RE_BLX.match(ki_u)
                                        or RE_STORE.match(ki_u) or RE_STREX.match(ki_u)
                                        or rd in kw_u
                                    ):
                                        break
                                ti = None if is_pic_pc_off else is_valid_code_addr(lit_val)
                                if is_pic_pc_off:
                                    out_l[REG_IDX[rd]] = make_val(
                                        reloc_refs=frozenset({("PIC_LIT_OFF", lit_val)}),
                                    )
                                elif ti is not None:
                                    fn_addr_taken_targets.add(ti)
                                    fn_escaped_or_gpr_code_targets.add(ti)
                                    out_l[REG_IDX[rd]] = make_val(
                                        code_ptrs=frozenset({ti}),
                                        const_vals=frozenset({lit_val}),
                                    )
                                else:
                                    out_l[REG_IDX[rd]] = make_val(
                                        const_vals=frozenset({lit_val}),
                                        is_data_ptr=(find_data_sec_for_vma(lit_val) is not None),
                                    )
                            else:
                                out_l[REG_IDX[rd]] = VAL_UNRES
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, slots_out, esc_out, d_out

                # (b) LR restore from SP or verified clean_fp_bases
                if rd == "r14" and (rb == "r13" or rb in fp_d_u):
                    slot_d, _ = compute_stack_load_slot(ins, ops, mo, "r14", d_in, fp_d_u)
                    if (
                        known_D_lr is not None and not poisoned_lr and not sub_in
                        and slot_d is not None and slot_d == known_D_lr
                    ):
                        out_l[13] = VAL_RESTORED_LR
                    else:
                        sp_c = frozenset(stack_code_ptrs.get(slot_d, ())) if slot_d is not None else EMPTY_FS
                        s_ib, s_nn, s_sc = None, False, 1
                        if slot_d is not None and slot_d in slots_in:
                            s_ib, s_nn, s_sc = slots_in[slot_d]
                        out_l[13] = make_val(
                            has_unresolved=True,
                            code_ptrs=sp_c,
                            int_bounds=s_ib,
                            int_scale=s_sc,
                            is_nonneg=s_nn,
                            slot_origin=slot_d if not cond_exec else None,
                        )
                    if mo["wb_kind"] is not None and rb in REG_IDX:
                        out_l[REG_IDX[rb]] = VAL_UNRES
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, slots_out, esc_out, d_out

                # (c) General 32-bit load [rBase, ...]
                if rd in REG_IDX:
                    if rb == "r13" or rb in fp_d_u:
                        # Item 3(b): Load local scalar stack slot bounds + record slot_origin
                        slot_d, _ = compute_stack_load_slot(ins, ops, mo, rd, d_in, fp_d_u)
                        sp_c = frozenset(stack_code_ptrs.get(slot_d, ())) if slot_d is not None else EMPTY_FS
                        s_ib, s_nn, s_sc = None, False, 1
                        if slot_d is not None and slot_d in slots_in:
                            s_ib, s_nn, s_sc = slots_in[slot_d]
                        is_lr_slot_rd = (
                            known_D_lr is not None and not sub_in
                            and slot_d is not None and slot_d == known_D_lr
                        )
                        out_l[REG_IDX[rd]] = make_val(
                            has_unresolved=True,
                            has_restored_lr=is_lr_slot_rd,
                            code_ptrs=sp_c,
                            int_bounds=s_ib,
                            int_scale=s_sc,
                            is_nonneg=s_nn,
                            slot_origin=slot_d if not cond_exec else None,
                        )
                    elif rb in REG_IDX:
                        rv_b = st_in[REG_IDX[rb]]
                        load_disp = 0 if mo["wb_kind"] in ("post_imm", "post_reg") else mo["disp"]
                        idx_r = mo["idx_reg"]
                        rv_idx = st_in[REG_IDX[idx_r]] if (idx_r is not None and idx_r in REG_IDX) else None

                        rv_b_rr = set_elems(rv_b.reloc_refs)
                        rv_b_cv = set_elems(rv_b.const_vals)
                        rv_idx_rr = set_elems(rv_idx.reloc_refs) if rv_idx is not None else EMPTY_FS
                        rv_idx_cv = set_elems(rv_idx.const_vals) if rv_idx is not None else EMPTY_FS

                        # (c0) Exact-depth stack-pointer scalar slot reload (e.g. Thumb -O0 `add r3, r7, #408; sub r3, #396; ldr r3, [r3, #0]`)
                        if (
                            mo["off_kind"] == "imm" and rv_b.is_stack_ptr()
                            and not rv_b.is_unbounded_stack_ptr and rv_b.stack_bounds is None
                            and rv_b.stack_ptrs is not TOP_SET and len(rv_b.stack_ptrs) == 1
                        ):
                            slot_d_sp = next(iter(rv_b.stack_ptrs)) - load_disp
                            sp_c = frozenset(stack_code_ptrs.get(slot_d_sp, ()))
                            s_ib, s_nn, s_sc = None, False, 1
                            if slot_d_sp in slots_in:
                                s_ib, s_nn, s_sc = slots_in[slot_d_sp]
                            out_l[REG_IDX[rd]] = make_val(
                                has_unresolved=True,
                                code_ptrs=sp_c,
                                int_bounds=s_ib,
                                int_scale=s_sc,
                                is_nonneg=s_nn,
                                slot_origin=slot_d_sp if not cond_exec else None,
                            )
                        # (c1) .o GOT slot load: ldr rDst, [rGot, rGot32Off]
                        elif (
                            is_et_rel and mo["off_kind"] == "reg" and not mo["shifted"]
                            and not mo["neg_idx"] and rv_idx is not None
                            and ("GOT_BASE",) in rv_b_rr and rv_idx_rr
                        ):
                            c_p = set()
                            r_r = set()
                            unres_f = rv_b.has_unresolved or rv_idx.has_unresolved
                            for rf in rv_idx_rr:
                                if rf[0] == "GOT32":
                                    found_l, cp2, rr2 = resolve_sym_to_refs(rf[1], rf[2])
                                    if found_l and (cp2 or rr2):
                                        c_p |= cp2
                                        r_r |= rr2
                                        if any(r_item[0] == "SYM" and is_writable_sec(r_item[1]) for r_item in rr2):
                                            unres_f = True
                                    else:
                                        unres_f = True
                                else:
                                    unres_f = True
                            fn_addr_taken_targets.update(c_p)
                            fn_escaped_or_gpr_code_targets.update(c_p)
                            out_l[REG_IDX[rd]] = make_val(
                                has_unresolved=unres_f,
                                code_ptrs=frozenset(c_p),
                                reloc_refs=frozenset(r_r),
                                is_data_ptr=bool(r_r),
                            )
                        # (c2) Linked ELF exact constant address load (handles .got slots & scalar pointers)
                        elif (
                            not is_et_rel and not rv_b.bounded_table_slices and rv_b_cv
                            and (
                                mo["off_kind"] == "imm"
                                or (
                                    mo["off_kind"] == "reg" and not mo["shifted"]
                                    and rv_idx is not None and rv_idx_cv and not rv_idx.has_unresolved
                                )
                            )
                        ):
                            c_p = set()
                            c_v = set()
                            p_o = set()
                            unres_f = rv_b.has_unresolved
                            eas = []
                            if mo["off_kind"] == "imm":
                                for vb_c in rv_b_cv:
                                    eas.append(to_u32(vb_c + load_disp))
                            else:
                                for vb_c in rv_b_cv:
                                    for vi_c in rv_idx_cv:
                                        delta_i = -to_s32(vi_c) if mo["neg_idx"] else to_s32(vi_c)
                                        eas.append(to_u32(vb_c + delta_i))
                            for ea in eas:
                                drel = dyn_relocs.get(ea)
                                if drel is not None and drel[0] == "R_ARM_GLOB_DAT":
                                    sym_hits = [(ss, sv) for ss, sv in sym_table.get(drel[1], ()) if ss in data_sec_map]
                                    if sym_hits:
                                        for ss, sv in sym_hits:
                                            c_v.add(sv)
                                            if is_writable_sec(ss):
                                                unres_f = True
                                    else:
                                        unres_f = True
                                    continue
                                ea_sec, deref = read_loaded_u32(ea)
                                if deref is None or ea_sec is None:
                                    unres_f = True
                                    continue
                                if is_got_sec(ea_sec):
                                    if deref != 0:
                                        d_s = find_data_sec_for_vma(deref)
                                        if d_s is not None:
                                            c_v.add(deref)
                                            if is_writable_sec(d_s):
                                                unres_f = True
                                        else:
                                            ti = is_valid_code_addr(deref)
                                            if ti is not None:
                                                c_p.add(ti)
                                            else:
                                                unres_f = True
                                    else:
                                        unres_f = True
                                elif ea_sec in data_sec_map:
                                    if is_writable_sec(ea_sec) or not is_ro_data_sec(ea_sec):
                                        unres_f = True
                                    else:
                                        bounds = get_table_bounds(ea_sec, ea)
                                        sym_k = (ea_sec, bounds[2], bounds[3]) if bounds else None
                                        if sym_k in mutated_tables:
                                            unres_f = True
                                        for b_off in range(4):
                                            dr_s = dyn_relocs.get(ea + b_off)
                                            if dr_s is not None and (b_off != 0 or dr_s[0] != "R_ARM_RELATIVE"):
                                                unres_f = True
                                    ti = is_valid_code_addr(deref)
                                    if ti is not None:
                                        c_p.add(ti)
                                    elif find_data_sec_for_vma(deref) is not None:
                                        c_v.add(deref)
                                    else:
                                        unres_f = True
                                else:
                                    unres_f = True
                                    ti = is_valid_code_addr(deref)
                                    if ti is not None:
                                        c_p.add(ti)
                            fn_addr_taken_targets.update(c_p)
                            fn_escaped_or_gpr_code_targets.update(c_p)
                            out_l[REG_IDX[rd]] = make_val(
                                has_unresolved=unres_f,
                                code_ptrs=frozenset(c_p),
                                const_vals=frozenset(c_v),
                                pic_offs=frozenset(p_o),
                                is_data_ptr=any(find_data_sec_for_vma(v) is not None for v in c_v),
                            )
                        # (c3) Exact scalar load in .o: ldr rDst, [rBase, #disp] where rBase is ("SYM", dsec, off)
                        elif (
                            is_et_rel and mo["off_kind"] == "imm"
                            and not rv_b.bounded_table_slices and rv_b_rr
                        ):
                            c_p = set()
                            r_r = set()
                            p_o = set()
                            unres_f = rv_b.has_unresolved
                            for rf in rv_b_rr:
                                if rf[0] == "SYM" and rf[1] in data_sec_map:
                                    dsec, ev = rf[1], rf[2] + load_disp
                                    if is_writable_sec(dsec) or not is_ro_data_sec(dsec):
                                        unres_f = True
                                    bounds = get_table_bounds(dsec, ev)
                                    sym_k = (dsec, bounds[2], bounds[3]) if bounds else None
                                    if sym_k in mutated_tables:
                                        unres_f = True
                                    drel_map = all_relocs.get(dsec, {})
                                    r_hit = drel_map.get(ev)
                                    if r_hit is not None:
                                        dvma, dbytes = data_sec_map[dsec]
                                        off_b = ev - dvma
                                        raw_w = int.from_bytes(dbytes[off_b:off_b + 4], "little") if 0 <= off_b <= len(dbytes) - 4 else 0
                                        cands = resolve_word_reloc_to_sec_addr(r_hit[0], r_hit[1], raw_w, sec, sym_table)
                                        matched_c = False
                                        for cand in cands:
                                            ti = is_valid_code_addr(cand)
                                            if ti is not None:
                                                matched_c = True
                                                if r_hit[0] in ("R_ARM_REL32", "R_ARM_REL32_NOI"):
                                                    if bounds:
                                                        p_o.add((dsec, bounds[2], bounds[3], ev))
                                                else:
                                                    c_p.add(ti)
                                        if not matched_c:
                                            bs_d, ea_d = parse_sym_expr(r_hit[1])
                                            add_d = ea_d if (ea_d != 0 and raw_w == 0) else to_s32(raw_w)
                                            fl_d, cp_d, rr_d = resolve_sym_to_refs(bs_d, add_d)
                                            if fl_d and rr_d:
                                                r_r |= rr_d
                                            else:
                                                unres_f = True
                                    else:
                                        unres_f = True
                                else:
                                    unres_f = True
                            fn_addr_taken_targets.update(c_p)
                            fn_escaped_or_gpr_code_targets.update(c_p)
                            out_l[REG_IDX[rd]] = make_val(
                                has_unresolved=unres_f,
                                code_ptrs=frozenset(c_p),
                                reloc_refs=frozenset(r_r),
                                pic_offs=frozenset(p_o),
                                is_data_ptr=bool(r_r),
                            )
                        # (c4) Indexed or bounded_table_slices load (Case A1 / A2 only!)
                        else:
                            t_abs, t_po, unres_f = eval_data_table_load(
                                u, rv_b, mo, st_in, cond_s, is_thumb
                            )
                            out_l[REG_IDX[rd]] = make_val(
                                has_unresolved=unres_f,
                                code_ptrs=t_abs,
                                pic_offs=t_po,
                            )
                    else:
                        out_l[REG_IDX[rd]] = VAL_UNRES
                if mo["wb_kind"] is not None and rb in REG_IDX and rb != rd:
                    if mo["wb_kind"] in ("pre_imm", "post_imm"):
                        rv_b = st_in[REG_IDX[rb]]
                        wb_d = mo["wb_imm"]
                        new_cv_wb = TOP_SET if rv_b.const_vals is TOP_SET else frozenset(to_u32(v + wb_d) for v in set_elems(rv_b.const_vals))
                        c_p_wb, bad_wb = (classify_const_vals(new_cv_wb) if new_cv_wb is not TOP_SET and new_cv_wb else (set(), False))
                        fn_addr_taken_targets.update(c_p_wb)
                        fn_escaped_or_gpr_code_targets.update(c_p_wb)
                        new_bts_wb = frozenset((ds, to_u32(bv + wb_d), st_b, lo_b, hi_b) for ds, bv, st_b, lo_b, hi_b in set_elems(rv_b.bounded_table_slices))
                        new_sb_wb = (rv_b.stack_bounds[0] - wb_d, rv_b.stack_bounds[1] - wb_d) if rv_b.stack_bounds is not None else None
                        out_l[REG_IDX[rb]] = make_val(
                            has_unresolved=rv_b.has_unresolved or rv_b.has_caller_lr or bool(rv_b.code_ptrs) or bad_wb,
                            code_ptrs=frozenset(c_p_wb),
                            const_vals=new_cv_wb,
                            reloc_refs=TOP_SET if rv_b.reloc_refs is TOP_SET else frozenset(("SYM", rf[1], rf[2] + wb_d) for rf in set_elems(rv_b.reloc_refs) if rf[0] == "SYM"),
                            bounded_table_slices=new_bts_wb,
                            stack_ptrs=TOP_SET if rv_b.stack_ptrs is TOP_SET else frozenset(dp - wb_d for dp in set_elems(rv_b.stack_ptrs)),
                            stack_bounds=new_sb_wb,
                            is_unbounded_stack_ptr=rv_b.is_unbounded_stack_ptr,
                            is_data_ptr=rv_b.is_data_ptr or bool(new_bts_wb),
                        )
                    else:
                        out_l[REG_IDX[rb]] = make_val(has_unresolved=True, is_unbounded_stack_ptr=st_in[REG_IDX[rb]].is_stack_ptr())
                st_res = tuple(out_l)
                if cond_exec:
                    st_res, _ = join_state(st_in, st_res)
                return st_res, slots_out, esc_out, d_out

            # Default catch-all for any other GP-writing instruction (ldrd/mul/smlald/vmov/...)
            for wr in wregs:
                if wr in REG_IDX:
                    out_l[REG_IDX[wr]] = VAL_UNRES
            st_res = tuple(out_l)
            if cond_exec:
                st_res, _ = join_state(st_in, st_res)
            return st_res, slots_out, esc_out, d_out

        def eval_predicated_store_interval(u_idx: int, ins_u: str, ops_u: str, mo_u, d_in: int, fp_d_u: dict, loop_ctx=None):
            # Pure sound Predicated Block Refinement for conditional ARM/Thumb-2 stores (str<cc>/stm<cc>/vstr<cc>):
            # Locate the controlling flag-setter `cmp_k` within <= 12 straight-line insns (no branches/calls/flag-mods),
            # register (win_start, u_idx) in cmp_ref_windows (single-entry dominance enforced!), refine state at
            # cmp_k + 1 by `cond_u`, forward-simulate cmp_k + 1 .. u_idx - 1 assuming `cond_u` is TRUE,
            # and evaluate store_stack_interval at u_idx on the resulting exact predicated state.
            cond_u = parsed_insns[u_idx][7]
            if is_uncond(cond_u) or cond_u not in INVERT_COND:
                return None
            inv_u = INVERT_COND[cond_u]
            cmp_k = None
            k_p = u_idx - 1
            st_p = 0
            while k_p >= 0 and st_p < 14:
                st_p += 1
                if is_data[k_p]:
                    return None
                _, kp_raw, kp_i, kp_ops, _, _, _, kp_cond, _, _ = parsed_insns[k_p]
                if RE_IT.match(kp_i):
                    k_p -= 1
                    continue
                if (
                    RE_BRANCH.match(kp_i) or RE_CBZ.match(kp_i) or RE_BX.match(kp_i)
                    or RE_TB.match(kp_i) or RE_RFE.match(kp_i) or RE_BL.match(kp_i)
                    or RE_BLX.match(kp_i) or RE_SVC.match(kp_i)
                ):
                    return None
                if insn_modifies_flags(kp_i, kp_raw, kp_ops):
                    cmp_k = k_p
                    break
                if not is_uncond(kp_cond) and kp_cond != cond_u and kp_cond != inv_u:
                    return None
                k_p -= 1
            if cmp_k is None or cmp_k + 1 > u_idx or val_in[cmp_k + 1] is None:
                return None
            if (cmp_k, u_idx) in cmp_ref_invalid:
                return None
            cref_ps = find_cmp_cond_refinement(cmp_k + 1, cond_u, reg_window_end=u_idx)
            if cref_ps is None:
                return None
            ws_ps, acts_ps = cref_ps
            if (ws_ps, u_idx) in cmp_ref_invalid:
                return None
            st_sim = val_in[cmp_k + 1]
            slots_sim = dict(slot_in[cmp_k + 1]) if slot_in[cmp_k + 1] is not None else {}
            esc_sim = escaped_in[cmp_k + 1]
            d_sim = depths_in[cmp_k + 1]
            sub_sim = in_local_subframe[cmp_k + 1]
            for sa_ps, ra_ps, ka_ps, pa_ps in acts_ps:
                if sa_ps == "taken":
                    st_sim, slots_sim, is_dead_ps = apply_refinement_action(st_sim, slots_sim, ra_ps, ka_ps, pa_ps)
                    if is_dead_ps:
                        return []
            for j_p in range(cmp_k + 1, u_idx):
                if is_data[j_p]:
                    return None
                _, _, jp_i, _, _, _, _, jp_cond, _, _ = parsed_insns[j_p]
                if RE_IT.match(jp_i):
                    continue
                if jp_cond == inv_u:
                    continue
                if not is_uncond(jp_cond) and jp_cond != cond_u:
                    return None
                st_sim, slots_sim, esc_sim, d_sim = apply_transfer(
                    j_p, st_sim, slots_sim, esc_sim, d_sim, sub_sim, force_uncond=True
                )
            return store_stack_interval(u_idx, ins_u, ops_u, mo_u, d_sim, fp_d_u, st_sim, loop_ctx=loop_ctx)

        # Identify nodes participating in any static CFG cycle via O(V+E) iterative Tarjan SCC
        # (for monotone iter-0 dead-edge pruning of loop guards; acyclic functions have in_cycle_mask == 0).
        in_cycle_mask = 0
        tj_idx = [-1] * n
        tj_low = [0] * n
        tj_on = [False] * n
        tj_stk = []
        tj_timer = 0
        for u_cy in range(n):
            if is_data[u_cy] or tj_idx[u_cy] != -1:
                continue
            call_st = [(u_cy, 0)]
            tj_idx[u_cy] = tj_low[u_cy] = tj_timer
            tj_timer += 1
            tj_stk.append(u_cy)
            tj_on[u_cy] = True
            while call_st:
                v_cy, ei_cy = call_st[-1]
                succs_v = cur_cfg_succs[v_cy]
                if ei_cy < len(succs_v):
                    call_st[-1] = (v_cy, ei_cy + 1)
                    w_cy = succs_v[ei_cy]
                    if w_cy == v_cy:
                        in_cycle_mask |= (1 << v_cy)
                    if 0 <= w_cy < n and not is_data[w_cy]:
                        if tj_idx[w_cy] == -1:
                            tj_idx[w_cy] = tj_low[w_cy] = tj_timer
                            tj_timer += 1
                            tj_stk.append(w_cy)
                            tj_on[w_cy] = True
                            call_st.append((w_cy, 0))
                        elif tj_on[w_cy] and tj_idx[w_cy] < tj_low[v_cy]:
                            tj_low[v_cy] = tj_idx[w_cy]
                else:
                    call_st.pop()
                    if tj_low[v_cy] == tj_idx[v_cy]:
                        scc_nodes = []
                        while True:
                            z_cy = tj_stk.pop()
                            tj_on[z_cy] = False
                            scc_nodes.append(z_cy)
                            if z_cy == v_cy:
                                break
                        if len(scc_nodes) > 1:
                            for z_cy in scc_nodes:
                                in_cycle_mask |= (1 << z_cy)
                    if call_st:
                        p_cy = call_st[-1][0]
                        if tj_low[v_cy] < tj_low[p_cy]:
                            tj_low[p_cy] = tj_low[v_cy]

        def compute_branch_states(u: int, st_u: tuple, slots_u: dict, esc_u: bool, d_u: int, sub_u: bool):
            st_out, slots_out, esc_out, d_out = apply_transfer(u, st_u, slots_u, esc_u, d_u, sub_u)
            st_taken, slots_taken = st_out, slots_out
            st_fall, slots_fall = st_out, slots_out
            dead_taken, dead_fall = False, False
            live_dead_t, live_dead_f = False, False
            u_in_loop = (in_cycle_mask != 0) and (
                ((in_cycle_mask >> u) & 1) != 0
                or any(0 <= t_cy < n and ((in_cycle_mask >> t_cy) & 1) != 0 for t_cy in direct_targets[u])
            )
            _, _, ins_u_w, ops_u_w, _, _, _, cond_u_w, _, _ = parsed_insns[u]
            if (RE_BRANCH.match(ins_u_w) or RE_BX.match(ins_u_w)) and not is_uncond(cond_u_w):
                # Predicated insns immediately preceding `b<cc>`:
                # (1) `mov<cc> rD, rS` definitely executed on the TAKEN edge;
                # (2) any `<op><cc>` writing rW did NOT execute on the FALLTHROUGH edge (~cc),
                #     so rW keeps its pre-<op> value;
                # (3) `mov<~cc> rD, #imm` definitely executed on the FALLTHROUGH edge (~cc)!
                if RE_BRANCH.match(ins_u_w) and u >= 1:
                    inv_u_w = INVERT_COND.get(cond_u_w)
                    k_pm = u - 1
                    steps_pm = 0
                    wr_after_pm = set()
                    while k_pm >= 0 and steps_pm < 4:
                        steps_pm += 1
                        if is_data[k_pm]:
                            break
                        _, kpm_raw, kpm_i, kpm_ops, _, _, _, kpm_cond, kpm_wr, _ = parsed_insns[k_pm]
                        if RE_IT.match(kpm_i):
                            k_pm -= 1
                            continue
                        if (
                            RE_BRANCH.match(kpm_i) or RE_CBZ.match(kpm_i) or RE_BX.match(kpm_i)
                            or RE_TB.match(kpm_i) or RE_RFE.match(kpm_i) or RE_BL.match(kpm_i)
                            or RE_BLX.match(kpm_i) or RE_SVC.match(kpm_i)
                            or insn_modifies_flags(kpm_i, kpm_raw, kpm_ops)
                        ):
                            break
                        if kpm_cond == cond_u_w and (k_pm, u) not in cmp_ref_invalid and val_in[k_pm] is not None:
                            mm_pm = RE_MOV.match(kpm_i)
                            if mm_pm and mm_pm.group(1) == "mov":
                                mr_pm = RE_MOV_REG.match(kpm_ops)
                                if mr_pm:
                                    rd_pm, rs_pm = norm_reg(mr_pm.group(1)), norm_reg(mr_pm.group(2))
                                    if rd_pm in REG_IDX and rs_pm in REG_IDX and rd_pm not in wr_after_pm:
                                        cmp_ref_windows.add((k_pm, u))
                                        st_tl = list(st_taken)
                                        st_tl[REG_IDX[rd_pm]] = val_in[k_pm][REG_IDX[rs_pm]]
                                        st_taken = tuple(st_tl)
                            # On fallthrough (~cond_u_w), kpm did NOT execute -> restore unwritten kpm_wr regs
                            rst_regs = [rw_p for rw_p in kpm_wr if rw_p in REG_IDX and rw_p not in wr_after_pm]
                            if rst_regs:
                                cmp_ref_windows.add((k_pm, u))
                                st_fl = list(st_fall)
                                for rw_p in rst_regs:
                                    st_fl[REG_IDX[rw_p]] = val_in[k_pm][REG_IDX[rw_p]]
                                st_fall = tuple(st_fl)
                        elif inv_u_w is not None and kpm_cond == inv_u_w and (k_pm, u) not in cmp_ref_invalid:
                            mm_pm = RE_MOV.match(kpm_i)
                            if mm_pm and mm_pm.group(1) == "mov":
                                mi_pm = RE_MOV_IMM.match(kpm_ops)
                                if mi_pm:
                                    rd_pm = norm_reg(mi_pm.group(1))
                                    if rd_pm in REG_IDX and rd_pm not in wr_after_pm:
                                        imm_pm = to_u32(int(mi_pm.group(2), 0))
                                        cp_pm, bad_pm = classify_const_vals({imm_pm})
                                        ib_pm, sc_pm = bounds_from_const_vals(frozenset({imm_pm}), False)
                                        cmp_ref_windows.add((k_pm, u))
                                        st_fl = list(st_fall)
                                        st_fl[REG_IDX[rd_pm]] = make_val(
                                            has_unresolved=bad_pm,
                                            code_ptrs=frozenset(cp_pm),
                                            const_vals=frozenset({imm_pm}),
                                            int_bounds=ib_pm,
                                            int_scale=sc_pm,
                                            is_data_ptr=(find_data_sec_for_vma(imm_pm) is not None),
                                        )
                                        st_fall = tuple(st_fl)
                        wr_after_pm |= kpm_wr
                        k_pm -= 1
                ref_res = find_cmp_cond_refinement(u, cond_u_w)
                if ref_res is not None:
                    _ws, ref_list = ref_res
                    for ref_side, ref_reg, ref_kind, ref_pay in ref_list:
                        if ref_reg in REG_IDX:
                            rv_chk_l = st_out[REG_IDX[ref_reg]]
                            if (ref_kind == "bounds" and ref_pay == (0, 0) and rv_chk_l.is_nonzero) or (
                                ref_kind == "nonzero" and rv_chk_l.int_bounds == (0, 0)
                            ):
                                if ref_side == "taken":
                                    live_dead_t = True
                                else:
                                    live_dead_f = True
                        if ref_side == "taken":
                            st_taken, slots_taken, dt_f = apply_refinement_action(st_taken, slots_taken, ref_reg, ref_kind, ref_pay, in_loop=u_in_loop)
                            dead_taken = dead_taken or dt_f
                        else:
                            st_fall, slots_fall, df_f = apply_refinement_action(st_fall, slots_fall, ref_reg, ref_kind, ref_pay, in_loop=u_in_loop)
                            dead_fall = dead_fall or df_f
            elif RE_CBZ.match(ins_u_w):
                m_cr = RE_FIRST_REG.match(ops_u_w)
                if m_cr:
                    r_cb = norm_reg(m_cr.group(1))
                    if r_cb in REG_IDX:
                        is_cbnz = ins_u_w.startswith("cbnz")
                        rv_cb = st_out[REG_IDX[r_cb]]
                        if is_cbnz:
                            if rv_cb.int_bounds == (0, 0):
                                live_dead_t = True
                            elif rv_cb.is_nonzero:
                                live_dead_f = True
                            st_taken, slots_taken, dt_f = apply_refinement_action(st_taken, slots_taken, r_cb, "nonzero", None, in_loop=u_in_loop)
                            dead_taken = dead_taken or dt_f
                            st_fall, slots_fall, df_f = apply_refinement_action(st_fall, slots_fall, r_cb, "bounds", (0, 0), in_loop=u_in_loop)
                            dead_fall = dead_fall or df_f
                        else:
                            if rv_cb.is_nonzero:
                                live_dead_t = True
                            elif rv_cb.int_bounds == (0, 0):
                                live_dead_f = True
                            st_taken, slots_taken, dt_f = apply_refinement_action(st_taken, slots_taken, r_cb, "bounds", (0, 0), in_loop=u_in_loop)
                            dead_taken = dead_taken or dt_f
                            st_fall, slots_fall, df_f = apply_refinement_action(st_fall, slots_fall, r_cb, "nonzero", None, in_loop=u_in_loop)
                            dead_fall = dead_fall or df_f
                        if rv_cb.pred_bounds is not None:
                            cl_cb = _pred_clauses(rv_cb.pred_bounds)
                            kb_cb = {}
                            for c_cb in cl_cb:
                                if c_cb[0] in ("REL_NN_LT", "REL_NN_LE"):
                                    continue
                                pr_t, p_lo, p_hi, nz_true = c_cb
                                go_taken = (is_cbnz == nz_true)
                                act_k = "slot_bounds" if (isinstance(pr_t, tuple) and len(pr_t) == 2 and pr_t[0] == "SLOT") else "bounds"
                                if go_taken:
                                    st_taken, slots_taken, dt_f = apply_refinement_action(st_taken, slots_taken, pr_t, act_k, (p_lo, p_hi))
                                    dead_taken = dead_taken or dt_f
                                    kb_cb[("taken", pr_t)] = (p_lo, p_hi)
                                else:
                                    st_fall, slots_fall, df_f = apply_refinement_action(st_fall, slots_fall, pr_t, act_k, (p_lo, p_hi))
                                    dead_fall = dead_fall or df_f
                                    kb_cb[("fallthrough", pr_t)] = (p_lo, p_hi)
                            for c_cb in cl_cb:
                                if c_cb[0] not in ("REL_NN_LT", "REL_NN_LE"):
                                    continue
                                rel_t, r_rx, r_rb, nz_true = c_cb
                                go_taken = (is_cbnz == nz_true)
                                sd_nm = "taken" if go_taken else "fallthrough"
                                b_rng_cb = kb_cb.get((sd_nm, r_rb)) or (st_out[REG_IDX[r_rb]].int_bounds if r_rb in REG_IDX else None)
                                if r_rx in REG_IDX and b_rng_cb is not None and 0 <= b_rng_cb[1] <= 4096:
                                    hi_rx = b_rng_cb[1] - (1 if rel_t == "REL_NN_LT" else 0)
                                    if hi_rx >= 0:
                                        if go_taken:
                                            st_taken, slots_taken, dt_f = apply_refinement_action(st_taken, slots_taken, r_rx, "bounds", (0, hi_rx))
                                            dead_taken = dead_taken or dt_f
                                        else:
                                            st_fall, slots_fall, df_f = apply_refinement_action(st_fall, slots_fall, r_rx, "bounds", (0, hi_rx))
                                            dead_fall = dead_fall or df_f
                                    else:
                                        if go_taken:
                                            dead_taken = True
                                        else:
                                            dead_fall = True
            return st_out, slots_out, st_taken, slots_taken, st_fall, slots_fall, esc_out, d_out, dead_taken, dead_fall, live_dead_t, live_dead_f

        # Inner monotone worklist from entry idx = 0 (unified fixpoint + back-edge threshold widening)
        wq = deque()
        in_wq = [False] * n
        visited_unres_blx = set()
        visited_unres_reg_jump = set()

        def enqueue_edge(u_from: int, v: int, st_v: tuple, slots_v: dict, esc_v: bool, d_v: int, sub_v: bool) -> None:
            if v < 0 or v >= n or is_data[v]:
                return
            if proved_loop_header_bounds:
                st_l_hb = None
                for (h_hb, r_hb), (_bts_hb, kd_hb, lo_hb, hi_hb) in proved_loop_header_bounds.items():
                    if h_hb == v and r_hb in REG_IDX:
                        if st_l_hb is None:
                            st_l_hb = list(st_v)
                        if kd_hb == "INT":
                            st_l_hb[REG_IDX[r_hb]] = make_val(
                                has_unresolved=True,
                                int_bounds=(lo_hb, hi_hb),
                                is_nonneg=(lo_hb >= 0),
                            )
                        elif kd_hb == "SP":
                            st_l_hb[REG_IDX[r_hb]] = make_val(
                                has_unresolved=True,
                                stack_ptrs=TOP_SET,
                                stack_bounds=(lo_hb, hi_hb),
                            )
                if st_l_hb is not None:
                    st_v = tuple(st_l_hb)
            if u_from >= 0 and proved_loop_exit_bounds:
                st_l_ex = None
                for key_eb, (_h_eb, _bt_eb, lo_eb, hi_eb) in proved_loop_exit_bounds.items():
                    if len(key_eb) == 4 and key_eb[0] == "INT":
                        _, k_eb, ev_eb, r_eb = key_eb
                        if k_eb == u_from and ev_eb == v and r_eb in REG_IDX:
                            rv_eb = st_v[REG_IDX[r_eb]]
                            if rv_eb.int_bounds is None or rv_eb.int_bounds[1] > hi_eb:
                                if st_l_ex is None:
                                    st_l_ex = list(st_v)
                                st_l_ex[REG_IDX[r_eb]] = make_val(
                                    has_unresolved=True,
                                    int_bounds=(lo_eb, hi_eb),
                                    is_nonneg=(lo_eb >= 0),
                                )
                    elif len(key_eb) == 3:
                        k_eb, ev_eb, r_eb = key_eb
                        if k_eb == u_from and ev_eb == v and r_eb in REG_IDX:
                            rv_eb = st_v[REG_IDX[r_eb]]
                            if rv_eb.is_stack_ptr() and (rv_eb.is_unbounded_stack_ptr or rv_eb.stack_bounds is None):
                                if st_l_ex is None:
                                    st_l_ex = list(st_v)
                                st_l_ex[REG_IDX[r_eb]] = make_val(
                                    has_unresolved=True,
                                    stack_ptrs=TOP_SET,
                                    stack_bounds=(lo_eb, hi_eb),
                                )
                if st_l_ex is not None:
                    st_v = tuple(st_l_ex)
            changed = False
            if not reachable[v]:
                reachable[v] = True
                changed = True
            is_back = (u_from >= 0 and (((cur_dom_masks[u_from] >> v) & 1) != 0 or v <= u_from))
            wh = widen_hi_thresh if is_back else None
            wl = widen_lo_thresh if is_back else None
            new_st, st_chg = join_state(val_in[v], st_v, wh, wl)
            if st_chg:
                val_in[v] = new_st
                changed = True
            new_sl, sl_chg = join_slot_bounds(slot_in[v], slots_v, wh, wl)
            if sl_chg:
                slot_in[v] = new_sl
                changed = True
            if esc_v and not escaped_in[v]:
                escaped_in[v] = True
                changed = True
            new_d, d_chg = join_depth(depths_in[v], d_v)
            if d_chg:
                depths_in[v] = new_d
                changed = True
            if sub_v and not in_local_subframe[v]:
                in_local_subframe[v] = True
                changed = True
            if changed and not in_wq[v]:
                wq.append(v)
                in_wq[v] = True

        if not is_data[0]:
            enqueue_edge(-1, 0, entry_state, {}, False, 0, False)

        live_succs = [set() for _ in range(n)]
        while wq:
            u = wq.popleft()
            in_wq[u] = False
            st_u = val_in[u]
            slots_u = slot_in[u]
            esc_u = escaped_in[u]
            d_u = depths_in[u]
            sub_u = in_local_subframe[u]

            prev_at_len = len(fn_addr_taken_targets)
            prev_esc_len = len(fn_escaped_or_gpr_code_targets)
            st_out, slots_out, st_taken, slots_taken, st_fall, slots_fall, esc_out, d_out, dead_taken, dead_fall, cbz_dead_t, cbz_dead_f = compute_branch_states(
                u, st_u, slots_u, esc_u, d_u, sub_u
            )

            # Unified main-worklist fixpoint wakeup when target sets grow
            if len(fn_addr_taken_targets) > prev_at_len:
                for b_u in visited_unres_blx:
                    if not in_wq[b_u]:
                        wq.append(b_u)
                        in_wq[b_u] = True
            if len(fn_escaped_or_gpr_code_targets) > prev_esc_len:
                for j_u in visited_unres_reg_jump:
                    if not in_wq[j_u]:
                        wq.append(j_u)
                        in_wq[j_u] = True

            # 1. Direct targets (branches, cbz, local_bl)
            if u in local_bl_indices:
                ret_idx = (u + 1) if (u + 1 < n and not is_data[u + 1]) else None
                ret_lr_v = make_val(code_ptrs=frozenset({ret_idx})) if ret_idx is not None else VAL_UNRES
                call_l = list(st_u)
                call_l[13] = ret_lr_v
                call_st = tuple(call_l)
                for t in direct_targets[u]:
                    dyn_succs[u].add(t)
                    live_succs[u].add(t)
                    enqueue_edge(u, t, call_st, {}, True, d_out, True)
            else:
                for t in direct_targets[u]:
                    dyn_succs[u].add(t)
                    if not dead_taken and not cbz_dead_t:
                        live_succs[u].add(t)
                    if not dead_taken:
                        enqueue_edge(u, t, st_taken, slots_taken, esc_out, d_out, sub_u)

            # 2. Resolved inline jump-table targets (Pass 0a/0b)
            if resolved_targets[u]:
                for t in resolved_targets[u]:
                    dyn_succs[u].add(t)
                    live_succs[u].add(t)
                    enqueue_edge(u, t, st_out, slots_out, esc_out, d_out, sub_u)

            # 3. Indirect register call blx[<cc>] rT (unified fixpoint)
            if reg_blx_target[u] is not None:
                treg, _ = reg_blx_target[u]
                rv_t = st_u[REG_IDX[treg]] if treg in REG_IDX else VAL_UNRES
                intra_t = set(rv_t.code_ptrs)
                if rv_t.has_unresolved:
                    visited_unres_blx.add(u)
                    if fn_addr_taken_targets:
                        intra_t |= fn_addr_taken_targets
                if intra_t:
                    ret_idx = (u + 1) if (u + 1 < n and not is_data[u + 1]) else None
                    ret_lr_v = make_val(code_ptrs=frozenset({ret_idx})) if ret_idx is not None else VAL_UNRES
                    call_l = list(st_u)
                    call_l[13] = ret_lr_v
                    call_st = tuple(call_l)
                    for t in intra_t:
                        blx_resolved_edges[u].add(t)
                        dyn_succs[u].add(t)
                        enqueue_edge(u, t, call_st, {}, True, d_out, True)

            # 4. bx[<cc>] lr / mov[<cc>] pc, lr
            if is_lr_jump[u]:
                rv_lr = st_u[13]
                for t in rv_lr.code_ptrs:
                    if t == u and alloc_bytes[u] == 0 and free_bytes[u] == 0:
                        continue
                    dyn_succs[u].add(t)
                    enqueue_edge(u, t, st_out, slots_out, esc_out, d_out, False)

            # 5. bx[<cc>] rT / mov[<cc>] pc, rT (rT != lr)
            if non_lr_reg_jump[u] is not None:
                treg, _ = non_lr_reg_jump[u]
                rv_t = st_u[REG_IDX[treg]] if treg in REG_IDX else VAL_UNRES
                jump_ts = set(rv_t.code_ptrs)
                if rv_t.has_unresolved:
                    visited_unres_reg_jump.add(u)
                    if fn_escaped_or_gpr_code_targets:
                        jump_ts |= fn_escaped_or_gpr_code_targets
                for t in jump_ts:
                    if t == u and alloc_bytes[u] == 0 and free_bytes[u] == 0:
                        continue
                    dyn_succs[u].add(t)
                    enqueue_edge(u, t, st_out, slots_out, esc_out, d_out, sub_u)

            # 6. Non-inline ldr[<cc>][.w] pc, [rBase, ...]
            if non_inline_ldr_pc[u] is not None and not canonical_plt:
                mo_u, _ = non_inline_ldr_pc[u]
                rb_u = mo_u["base"]
                rv_b = st_u[REG_IDX[rb_u]] if rb_u in REG_IDX else VAL_UNRES
                _, _, _, _, _, _, is_thumb_u, cond_u_l, _, _ = parsed_insns[u]
                t_set, _ = eval_ldr_pc_base(u, rv_b, mo_u, st_u, cond_u_l, is_thumb_u)
                for t in t_set:
                    if t == u and alloc_bytes[u] == 0 and free_bytes[u] == 0:
                        continue
                    dyn_succs[u].add(t)
                    enqueue_edge(u, t, st_out, slots_out, esc_out, d_out, sub_u)

            # 7. PIC add pc, rBase, rOff (if non-inline)
            if other_indirect_pc[u]:
                _, _, ins_u, ops_u, _, _, _, _, _, _ = parsed_insns[u]
                madd_p = RE_ADD.match(ins_u)
                if madd_p and not is_inline_jt[u]:
                    mr3 = RE_ADD_REG_3.match(ops_u)
                    if mr3 and norm_reg(mr3.group(1)) == "r15" and mr3.group(4) is None:
                        ra, rb = norm_reg(mr3.group(2)), norm_reg(mr3.group(3))
                        if ra in REG_IDX and rb in REG_IDX:
                            va, vb = st_u[REG_IDX[ra]], st_u[REG_IDX[rb]]
                            va_po, vb_po = set_elems(va.pic_offs), set_elems(vb.pic_offs)
                            if va_po or vb_po:
                                p_v, b_v = (va, vb) if va_po else (vb, va)
                                if not p_v.has_unresolved and not b_v.has_unresolved:
                                    anchors = set(set_elems(b_v.const_vals))
                                    anchors |= {instrs[t_b][0] for t_b in b_v.code_ptrs}
                                    anchors |= {rf[2] for rf in set_elems(b_v.reloc_refs) if rf[0] == "SYM"}
                                    all_po_ok = True
                                    resolved_po = set()
                                    for po_item in set_elems(p_v.pic_offs):
                                        if po_item[0] == "GUARDED_PIC":
                                            _, dsec_p, ev_p, st_p, max_p = po_item
                                            for anc in (anchors or {ev_p}):
                                                pts = verify_guarded_pic_slots(dsec_p, ev_p, st_p, max_p, anc)
                                                if pts:
                                                    resolved_po |= pts
                                                else:
                                                    all_po_ok = False
                                        else:
                                            all_po_ok = False
                                            dsec, ss_s, ss_e, bv = po_item
                                            for anc in (anchors or {bv}):
                                                resolved_po |= scan_pic_table_with_anchor(dsec, ss_s, ss_e, anc)
                                    for t in resolved_po:
                                        dyn_succs[u].add(t)
                                        enqueue_edge(u, t, st_out, slots_out, esc_out, d_out, sub_u)
                                    if all_po_ok and resolved_po:
                                        pic_add_pc_resolved[u] = True

            # 8. Fallthrough edge
            if not is_uncond_term[u] and u + 1 < n and not is_data[u + 1]:
                dyn_succs[u].add(u + 1)
                if not dead_fall and not cbz_dead_f:
                    live_succs[u].add(u + 1)
                if not dead_fall:
                    enqueue_edge(u, u + 1, st_fall, slots_fall, esc_out, d_out, sub_u)

        # --- Post-inner convergence checks for outer restart ---
        restart_needed = False

        # Recompute exact dominators on converged CFG (dyn_succs) and live CFG (live_succs for loop analysis)
        conv_cfg_succs = [sorted(dyn_succs[i]) for i in range(n)]
        conv_cfg_dom, _ = compute_dominators(n, conv_cfg_succs, is_data, 0)
        lp_cfg_succs = [sorted(live_succs[i]) if live_succs[i] else sorted(dyn_succs[i]) for i in range(n)]
        lp_cfg_dom, _ = compute_dominators(n, lp_cfg_succs, is_data, 0)
        if conv_cfg_dom != cur_dom_masks:
            cur_dom_masks = conv_cfg_dom

        # (0) Item 7 safety lock: revoke GCC shrink-wrap noreturn if fn_addr_taken_targets non-empty
        if gcc_shrinkwrap_noreturn and fn_addr_taken_targets:
            for nu in gcc_shrinkwrap_noreturn:
                is_noreturn_call[nu] = False
                is_uncond_term[nu] = False
            gcc_shrinkwrap_noreturn.clear()
            cur_cfg_succs = build_static_succs(uncond_term_override=is_uncond_term)
            cur_dom_masks, _ = compute_dominators(n, cur_cfg_succs, is_data, 0)
            restart_needed = True

        # Invalidate any proved_loop_exit_bounds / proved_loop_header_bounds whose loop dominator relation broke
        if proved_loop_exit_bounds:
            bad_eb = [
                k_eb for k_eb, (h_eb, bts_eb, _lo_eb, _hi_eb) in proved_loop_exit_bounds.items()
                if any(((conv_cfg_dom[bt_e] >> h_eb) & 1) == 0 for bt_e in bts_eb)
            ]
            if bad_eb:
                for k_eb in bad_eb:
                    proved_loop_exit_bounds.pop(k_eb, None)
                restart_needed = True
        if proved_loop_header_bounds:
            bad_hb = [
                k_hb for k_hb, (bts_hb, _kd_hb, _lo_hb, _hi_hb) in proved_loop_header_bounds.items()
                if any(((lp_cfg_dom[bt_e] >> k_hb[0]) & 1) == 0 for bt_e in bts_hb)
            ]
            if bad_hb:
                for k_hb in bad_hb:
                    proved_loop_header_bounds.pop(k_hb, None)
                restart_needed = True

        # (1) Determine unique D_lr from caller_lr_saves and audit LR & callee-saved slot poisoning
        save_slots = set(caller_lr_saves.values())
        new_D_lr = known_D_lr
        new_poisoned_lr = poisoned_lr
        if len(save_slots) > 1:
            new_D_lr = None
            new_poisoned_lr = True
        elif len(save_slots) == 1:
            cand_d = next(iter(save_slots))
            if new_D_lr is None:
                new_D_lr = cand_d
            elif new_D_lr != cand_d:
                new_D_lr = None
                new_poisoned_lr = True

        def _edge_state_for_loop(p_u: int, tgt_v: int) -> tuple:
            st_o, _slo, st_t, _slt, st_f, _slf, _eo, _do, _dt, _df, _lt, _lf = compute_branch_states(
                p_u, val_in[p_u], slot_in[p_u], escaped_in[p_u], depths_in[p_u], in_local_subframe[p_u]
            )
            if tgt_v in direct_targets[p_u]:
                return st_t
            if tgt_v == p_u + 1 and not is_uncond_term[p_u]:
                return st_f
            return st_o

        new_exit_bounds = {}
        loop_ctx_now = (val_in, _edge_state_for_loop, conv_cfg_succs, conv_cfg_dom, new_exit_bounds)
        saw_lr_poison = False
        iter_clobbered_saved = set()
        if (new_D_lr is not None and not new_poisoned_lr) or (clobbered_saved_out is not None and entry_cs_slots):
            for u in range(n):
                if not reachable[u] or is_data[u]:
                    continue
                _, _, ins_u, ops_u, _, _, _, cond_u_s, _, mo_u = parsed_insns[u]
                if not (
                    RE_PUSH.match(ins_u) or RE_VPUSH.match(ins_u)
                    or RE_STORE.match(ins_u) or RE_STREX.match(ins_u)
                    or RE_SRS_DEC.match(ins_u) or RE_SRS_INC.match(ins_u)
                    or RE_VST_N.match(ins_u)
                ):
                    continue
                ivs = store_stack_interval(
                    u, ins_u, ops_u, mo_u, depths_in[u], fp_depths_at(u),
                    val_in[u], loop_ctx=loop_ctx_now,
                )
                if ivs is None and not is_uncond(cond_u_s):
                    ivs = eval_predicated_store_interval(
                        u, ins_u, ops_u, mo_u, depths_in[u], fp_depths_at(u), loop_ctx=loop_ctx_now
                    )
                if new_D_lr is not None and not new_poisoned_lr and u not in caller_lr_saves:
                    if ivs is None:
                        saw_lr_poison = True
                    else:
                        for lo_iv, hi_iv in ivs:
                            if lo_iv < new_D_lr and hi_iv > new_D_lr - 4:
                                saw_lr_poison = True
                                break
                if clobbered_saved_out is not None and entry_cs_slots and u not in entry_cs_push_indices:
                    if ivs is None:
                        iter_clobbered_saved.update(entry_cs_slots.keys())
                    else:
                        for r_cs, d_cs in entry_cs_slots.items():
                            if any(lo_iv < d_cs and hi_iv > d_cs - 4 for lo_iv, hi_iv in ivs):
                                iter_clobbered_saved.add(r_cs)

        # Pure Sound Counted / Countdown Natural Loop Header Induction Prover
        # Proves exact header bounds for:
        #   (A) Upward counted loops (`step == +1`, bounded by loop-invariant `rB` or `#K`),
        #   (B) Downward countdown loops (`step == -1`, finite non-neg start, zero-exit dominating all back-edges),
        # plus companion stack-pointer induction registers advancing by constant byte delta per back-edge.
        new_hdr_bounds = {}
        rev_succs_lp = [[] for _ in range(n)]
        for u_rp in range(n):
            if reachable[u_rp] and not is_data[u_rp]:
                for v_rp in lp_cfg_succs[u_rp]:
                    if 0 <= v_rp < n and not is_data[v_rp]:
                        rev_succs_lp[v_rp].append(u_rp)
        hdr_to_backs = {}
        for bt_lp in range(n):
            if not reachable[bt_lp] or is_data[bt_lp]:
                continue
            for v_lp in lp_cfg_succs[bt_lp]:
                if ((lp_cfg_dom[bt_lp] >> v_lp) & 1) != 0:
                    hdr_to_backs.setdefault(v_lp, []).append(bt_lp)

        for hdr_lp, b_edges_lp in hdr_to_backs.items():
            b_edges_t = tuple(sorted(set(b_edges_lp)))
            # Build natural loop body L
            body_lp = {hdr_lp}
            stk_lp = list(b_edges_t)
            for b_x in stk_lp:
                body_lp.add(b_x)
            while stk_lp and len(body_lp) <= 256:
                cur_x = stk_lp.pop()
                if cur_x == hdr_lp:
                    continue
                for pr_x in rev_succs_lp[cur_x]:
                    if pr_x not in body_lp:
                        body_lp.add(pr_x)
                        stk_lp.append(pr_x)
            if len(body_lp) > 256:
                continue
            # Strict single-entry check: no reachable external node enters L - {hdr_lp}
            single_entry_lp = True
            for nd_x in body_lp:
                if nd_x == hdr_lp:
                    continue
                if any(pr_x not in body_lp for pr_x in rev_succs_lp[nd_x]):
                    single_entry_lp = False
                    break
            if not single_entry_lp:
                continue
            pre_preds_lp = [pr_x for pr_x in rev_succs_lp[hdr_lp] if pr_x not in body_lp]
            if not pre_preds_lp:
                continue
            pre_states_lp = [_edge_state_for_loop(pr_x, hdr_lp) for pr_x in pre_preds_lp]

            # Collect all registers written/clobbered anywhere in body_lp
            body_written_lp = set()
            for nd_x in body_lp:
                _, _, ins_nx, _, _, _, _, _, wr_nx, _ = parsed_insns[nd_x]
                body_written_lp |= wr_nx
                if RE_BL.match(ins_nx) or RE_BLX.match(ins_nx) or RE_SVC.match(ins_nx):
                    if nd_x not in local_bl_indices:
                        body_written_lp.update(CALL_CLOBBER)
                        body_written_lp.update(get_callee_clobbered_at(nd_x))

            def _symbolic_delta_in_loop(seed_reg: str):
                # Track exact symbolic offset from seed_reg@hdr_lp across all paths in body_lp (not crossing back-edges to hdr_lp)
                # Returns (delta_in_map, back_delta_map) where back_delta_map[bt] is exact int delta on bt -> hdr_lp (or None on conflict).
                sym_in = {hdr_lp: {seed_reg: 0}}
                dq_s = deque([hdr_lp])
                back_deltas = {}
                while dq_s:
                    u_s = dq_s.popleft()
                    env = sym_in[u_s]
                    _, _, ins_s, ops_s, _, _, _, cond_s_l, wr_s, mo_s = parsed_insns[u_s]
                    unc_s = is_uncond(cond_s_l)
                    out_env = dict(env)
                    if RE_BL.match(ins_s) or RE_BLX.match(ins_s) or RE_SVC.match(ins_s):
                        if u_s not in local_bl_indices:
                            clob_s = set(CALL_CLOBBER) | set(get_callee_clobbered_at(u_s))
                            for rc_s in clob_s:
                                out_env.pop(rc_s, None)
                        else:
                            out_env.clear()
                    elif wr_s:
                        handled_s = False
                        if unc_s:
                            ma_s = RE_ADD.match(ins_s)
                            ms_s = RE_SUB.match(ins_s) if not ma_s else None
                            if ma_s or ms_s:
                                m3_s = RE_ALU_IMM.match(ops_s)
                                m2_s = RE_MOV_IMM.match(ops_s) if not m3_s else None
                                if m3_s or m2_s:
                                    rd_s = norm_reg((m3_s or m2_s).group(1))
                                    rn_s = norm_reg(m3_s.group(2)) if m3_s else rd_s
                                    im_s = int(m3_s.group(3) if m3_s else m2_s.group(2), 0)
                                    if 0xFFFFF000 <= im_s <= 0xFFFFFFFF:
                                        im_s -= 0x100000000
                                    if rn_s in env:
                                        nv = env[rn_s] + im_s if ma_s else env[rn_s] - im_s
                                        if -MAX_INT_BOUND <= nv <= MAX_INT_BOUND:
                                            out_env[rd_s] = nv
                                            handled_s = True
                            mm_s = RE_MOV.match(ins_s) if not handled_s else None
                            if mm_s and mm_s.group(1) == "mov":
                                mr_s = RE_MOV_REG.match(ops_s)
                                if mr_s:
                                    rd_s, rn_s = norm_reg(mr_s.group(1)), norm_reg(mr_s.group(2))
                                    if rn_s in env:
                                        out_env[rd_s] = env[rn_s]
                                        handled_s = True
                            if not handled_s and (RE_STORE.match(ins_s) or RE_LDR32.match(ins_s)):
                                if (RE_STM_DEC.match(ins_s) or RE_STM_INC.match(ins_s) or RE_VSTM_DEC.match(ins_s) or RE_VSTM_INC.match(ins_s)) and "!" in ops_s.split(",", 1)[0]:
                                    mfr_s = RE_FIRST_REG.match(ops_s)
                                    if mfr_s:
                                        rb_s = norm_reg(mfr_s.group(1))
                                        if rb_s in env:
                                            sz_st = count_reg_bytes(ins_s, ops_s)
                                            dv_st = -sz_st if (RE_STM_DEC.match(ins_s) or RE_VSTM_DEC.match(ins_s)) else sz_st
                                            out_env[rb_s] = env[rb_s] + dv_st
                                            handled_s = True
                                elif mo_s is not None and mo_s["wb_kind"] in ("pre_imm", "post_imm"):
                                    rb_s = mo_s["base"]
                                    if rb_s in env and rb_s not in (mo_s["pre_regs"] if RE_LDR32.match(ins_s) else ()):
                                        for w_k in wr_s:
                                            out_env.pop(w_k, None)
                                        out_env[rb_s] = env[rb_s] + mo_s["wb_imm"]
                                        handled_s = True
                        if not handled_s:
                            for w_k in wr_s:
                                out_env.pop(w_k, None)
                    for v_s in lp_cfg_succs[u_s]:
                        if v_s == hdr_lp:
                            if u_s in b_edges_t:
                                dv_b = out_env.get(seed_reg)
                                if dv_b is None:
                                    return None, None
                                if u_s in back_deltas and back_deltas[u_s] != dv_b:
                                    return None, None
                                back_deltas[u_s] = dv_b
                            continue
                        if v_s not in body_lp:
                            continue
                        if v_s not in sym_in:
                            sym_in[v_s] = dict(out_env)
                            dq_s.append(v_s)
                        else:
                            old_e = sym_in[v_s]
                            inter_e = {k_e: val_e for k_e, val_e in old_e.items() if out_env.get(k_e) == val_e}
                            if inter_e != old_e:
                                sym_in[v_s] = inter_e
                                dq_s.append(v_s)
                if len(back_deltas) != len(b_edges_t):
                    return None, None
                return sym_in, back_deltas

            def _record_companion_sps(max_iters_lp: int, skip_r: str, active_bts: set[int] | None = None) -> None:
                if max_iters_lp < 0 or max_iters_lp > 4096:
                    return
                for r_sp in REG_IDX:
                    if r_sp == skip_r or r_sp not in body_written_lp:
                        continue
                    # Check all preheader edges have bounded stack depth for r_sp
                    p_lo_all, p_hi_all = None, None
                    sp_ok = True
                    for pst in pre_states_lp:
                        rv_p = pst[REG_IDX[r_sp]]
                        if not rv_p.is_stack_ptr() or rv_p.is_unbounded_stack_ptr:
                            sp_ok = False
                            break
                        if rv_p.stack_bounds is not None:
                            pl, ph = rv_p.stack_bounds
                        elif rv_p.stack_ptrs is not TOP_SET and rv_p.stack_ptrs:
                            pl, ph = min(rv_p.stack_ptrs), max(rv_p.stack_ptrs)
                        else:
                            sp_ok = False
                            break
                        p_lo_all = pl if p_lo_all is None else min(p_lo_all, pl)
                        p_hi_all = ph if p_hi_all is None else max(p_hi_all, ph)
                    if not sp_ok or p_lo_all is None:
                        continue
                    _si_p, bd_p = _symbolic_delta_in_loop(r_sp)
                    if bd_p is None:
                        continue
                    if active_bts is not None:
                        # Non-active back-edges (where r_ind delta == 0) must also keep r_sp delta == 0
                        if any(bd_p[bt_k] != 0 for bt_k in b_edges_t if bt_k not in active_bts):
                            continue
                        p_steps = {bd_p[bt_k] for bt_k in active_bts}
                    else:
                        p_steps = set(bd_p.values())
                    if len(p_steps) != 1:
                        continue
                    p_step = next(iter(p_steps))
                    if p_step == 0 or abs(p_step) > 256:
                        continue
                    if p_step > 0:
                        sb_lo = p_lo_all - max_iters_lp * p_step
                        sb_hi = p_hi_all
                    else:
                        sb_lo = p_lo_all
                        sb_hi = p_hi_all + max_iters_lp * (-p_step)
                    if -MAX_INT_BOUND <= sb_lo <= sb_hi <= MAX_INT_BOUND:
                        key_sp = (hdr_lp, r_sp)
                        prev_sp = new_hdr_bounds.get(key_sp)
                        if prev_sp is None or (sb_hi - sb_lo) < (prev_sp[3] - prev_sp[2]):
                            new_hdr_bounds[key_sp] = (b_edges_t, "SP", sb_lo, sb_hi)

            # Check each modified register in body_lp as candidate induction counter (Theorem A, A-diff, & Theorem B)
            for r_ind in REG_IDX:
                if r_ind not in body_written_lp:
                    continue
                sym_in_i, bd_i = _symbolic_delta_in_loop(r_ind)
                if bd_i is None:
                    continue
                steps_i = set(bd_i.values())
                is_zero_one_up = (steps_i == {0, 1})
                if len(steps_i) != 1 and not is_zero_one_up:
                    continue
                step_i = 1 if is_zero_one_up else next(iter(steps_i))

                # Theorem A-diff: Difference-bounded upward loop (step_i >= 1) with unknown start r_ind
                # Uses pure algebraic Linear Multiset Difference `diff = {r_end: +1, r_ind: -1} + [c_lo, c_hi]`
                # walking backward through straight-line preheader (including AAPCS-clean `bl` calls).
                if not is_zero_one_up and step_i >= 1 and step_i <= 64 and len(pre_preds_lp) == 1:
                    def _find_ctrl_cmp_d(br_node: int):
                        k_c = br_node - 1
                        for _ in range(12):
                            if k_c < 0 or is_data[k_c] or k_c not in body_lp:
                                break
                            _, kc_raw, kc_i, kc_ops, _, _, _, kc_cond, _, _ = parsed_insns[k_c]
                            if RE_IT.match(kc_i):
                                k_c -= 1
                                continue
                            if (
                                RE_BRANCH.match(kc_i) or RE_CBZ.match(kc_i) or RE_BX.match(kc_i)
                                or RE_TB.match(kc_i) or RE_RFE.match(kc_i) or RE_BL.match(kc_i)
                                or RE_BLX.match(kc_i) or RE_SVC.match(kc_i)
                            ):
                                break
                            if insn_modifies_flags(kc_i, kc_raw, kc_ops):
                                if is_uncond(kc_cond) and RE_CMP.match(kc_i):
                                    if not any(any(pr_m != km - 1 for pr_m in rev_succs_lp[km]) for km in range(k_c + 1, br_node + 1)):
                                        return k_c
                                break
                            k_c -= 1
                        return None

                    max_diff_backs = None
                    diff_ok = True
                    for bt_x in b_edges_t:
                        _, _, bt_ins, _, _, _, _, bt_cond, _, _ = parsed_insns[bt_x]
                        if not (RE_BRANCH.match(bt_ins) and bt_cond == "ne" and hdr_lp in direct_targets[bt_x]):
                            diff_ok = False
                            break
                        cmp_d = _find_ctrl_cmp_d(bt_x)
                        if cmp_d is None:
                            diff_ok = False
                            break
                        env_cd = sym_in_i.get(cmp_d, {})
                        mcr_d = RE_CMP_REG.match(parsed_insns[cmp_d][3])
                        if not mcr_d:
                            diff_ok = False
                            break
                        ra_d, rb_d = norm_reg(mcr_d.group(1)), norm_reg(mcr_d.group(2))
                        r_end_d = None
                        if env_cd.get(ra_d) == step_i and rb_d in REG_IDX and rb_d not in body_written_lp:
                            r_end_d = rb_d
                        elif env_cd.get(rb_d) == step_i and ra_d in REG_IDX and ra_d not in body_written_lp:
                            r_end_d = ra_d
                        if r_end_d is None:
                            diff_ok = False
                            break
                        pre_u0 = pre_preds_lp[0]
                        pre_edge_st = pre_states_lp[0]
                        pre_br_cond = None
                        _, _, pu0_i, _, _, _, _, pu0_c, _, _ = parsed_insns[pre_u0]
                        if RE_BRANCH.match(pu0_i) and not is_uncond(pu0_c):
                            if hdr_lp in direct_targets[pre_u0] and hdr_lp != pre_u0 + 1:
                                pre_br_cond = pu0_c
                            elif hdr_lp == pre_u0 + 1 and hdr_lp not in direct_targets[pre_u0]:
                                pre_br_cond = INVERT_COND.get(pu0_c)
                        # Linear expression `sum(coeff * r) + [c_lo, c_hi]` for `r_end_d - r_ind`
                        lin_diff = {r_end_d: 1, r_ind: -1}
                        c_lo_d, c_hi_d = 0, 0
                        k_ph = pre_u0 - 1 if pre_br_cond is not None else pre_u0
                        flags_clean_ph = True

                        def _add_term(d_map: dict, rg: str, coef: int) -> None:
                            nv_c = d_map.get(rg, 0) + coef
                            if nv_c == 0:
                                d_map.pop(rg, None)
                            else:
                                d_map[rg] = nv_c

                        for _ in range(20):
                            if not lin_diff or k_ph < 0 or is_data[k_ph]:
                                break
                            _, ph_raw, pi_h, po_h, _, _, _, pc_h, pw_h, _ = parsed_insns[k_ph]
                            if RE_IT.match(pi_h):
                                k_ph -= 1
                                continue
                            if (
                                RE_BRANCH.match(pi_h) or RE_CBZ.match(pi_h) or RE_BX.match(pi_h)
                                or RE_TB.match(pi_h) or RE_RFE.match(pi_h) or RE_SVC.match(pi_h)
                            ):
                                break
                            if RE_BL.match(pi_h) or RE_BLX.match(pi_h):
                                if k_ph in local_bl_indices:
                                    break
                                clob_ph = set(CALL_CLOBBER) | set(get_callee_clobbered_at(k_ph))
                                if any(r_ld in clob_ph for r_ld in lin_diff):
                                    break
                                flags_clean_ph = False
                                if k_ph > 0 and any(pr_m != k_ph - 1 for pr_m in rev_succs_lp[k_ph]):
                                    break
                                k_ph -= 1
                                continue
                            exec_sure_ph = is_uncond(pc_h) or (flags_clean_ph and pre_br_cond is not None and pc_h == pre_br_cond)
                            hit_regs = [r_ld for r_ld in list(lin_diff.keys()) if r_ld in pw_h]
                            if hit_regs:
                                if not exec_sure_ph or len(hit_regs) != 1:
                                    break
                                r_h = hit_regs[0]
                                cf_h = lin_diff[r_h]
                                rewritten = False
                                mm_h = RE_MOV.match(pi_h)
                                if mm_h and mm_h.group(1) == "mov":
                                    mr_h = RE_MOV_REG.match(po_h)
                                    if mr_h and norm_reg(mr_h.group(1)) == r_h and norm_reg(mr_h.group(2)) in REG_IDX:
                                        del lin_diff[r_h]
                                        _add_term(lin_diff, norm_reg(mr_h.group(2)), cf_h)
                                        rewritten = True
                                ma_h = RE_ADD.match(pi_h) if not rewritten else None
                                ms_h = RE_SUB.match(pi_h) if (not rewritten and not ma_h) else None
                                if ma_h or ms_h:
                                    sgn_op = 1 if ma_h else -1
                                    m3i = RE_ALU_IMM.match(po_h)
                                    m2i = RE_MOV_IMM.match(po_h) if not m3i else None
                                    m3r = RE_ADD_REG_3.match(po_h) if (not m3i and not m2i) else None
                                    m2r = RE_ADD_REG_2.match(po_h) if (not m3i and not m2i and not m3r) else None
                                    if (m3i or m2i) and norm_reg((m3i or m2i).group(1)) == r_h:
                                        b_r = norm_reg(m3i.group(2)) if m3i else r_h
                                        im_d = int(m3i.group(3) if m3i else m2i.group(2), 0)
                                        if b_r in REG_IDX and 0 <= im_d <= 4096:
                                            del lin_diff[r_h]
                                            _add_term(lin_diff, b_r, cf_h)
                                            c_lo_d += cf_h * sgn_op * im_d
                                            c_hi_d += cf_h * sgn_op * im_d
                                            rewritten = True
                                    elif (m3r or m2r) and norm_reg((m3r or m2r).group(1)) == r_h:
                                        r1_h = norm_reg(m3r.group(2)) if m3r else r_h
                                        r2_h = norm_reg(m3r.group(3)) if m3r else norm_reg(m2r.group(2))
                                        sh_str_h = m3r.group(4) if m3r else None
                                        sh_h = 0
                                        sh_ok_h = True
                                        if sh_str_h is not None:
                                            m_sh_h = RE_SHIFT_IMM.match(sh_str_h.strip().lower())
                                            if m_sh_h and m_sh_h.group(1) == "lsl":
                                                sh_h = int(m_sh_h.group(2), 0)
                                                sh_ok_h = (0 <= sh_h <= 4)
                                            else:
                                                sh_ok_h = False
                                        if sh_ok_h and r1_h in REG_IDX and r2_h in REG_IDX:
                                            st_cnt_h = pre_edge_st if (pre_br_cond is not None and flags_clean_ph) else val_in[k_ph]
                                            ib2 = st_cnt_h[REG_IDX[r2_h]].int_bounds if st_cnt_h is not None else None
                                            ib1 = st_cnt_h[REG_IDX[r1_h]].int_bounds if (sh_h == 0 and st_cnt_h is not None) else None
                                            if (
                                                cf_h * sgn_op == 1 and (1 << sh_h) == step_i
                                                and ib2 is not None and 1 <= ib2[0] <= ib2[1] <= 4096 and (ib2[1] << sh_h) <= 4096
                                                and r1_h in lin_diff and lin_diff[r1_h] == -1
                                            ):
                                                del lin_diff[r_h]
                                                _add_term(lin_diff, r1_h, cf_h)
                                                c_lo_d += (ib2[0] << sh_h)
                                                c_hi_d += (ib2[1] << sh_h)
                                                rewritten = True
                                            elif (
                                                sh_h == 0 and cf_h == 1 and sgn_op == 1 and step_i == 1
                                                and ib1 is not None and 1 <= ib1[0] <= ib1[1] <= 4096
                                                and r2_h in lin_diff and lin_diff[r2_h] == -1
                                            ):
                                                del lin_diff[r_h]
                                                _add_term(lin_diff, r2_h, cf_h)
                                                c_lo_d += ib1[0]
                                                c_hi_d += ib1[1]
                                                rewritten = True
                                            elif sh_h == 0 and len(lin_diff) <= 4:
                                                del lin_diff[r_h]
                                                _add_term(lin_diff, r1_h, cf_h)
                                                _add_term(lin_diff, r2_h, cf_h * sgn_op)
                                                rewritten = True
                                if not rewritten:
                                    break
                            if insn_modifies_flags(pi_h, ph_raw, po_h):
                                flags_clean_ph = False
                            if not lin_diff:
                                break
                            if k_ph > 0 and any(pr_m != k_ph - 1 for pr_m in rev_succs_lp[k_ph]):
                                break
                            k_ph -= 1
                        if not lin_diff and step_i <= c_lo_d <= c_hi_d <= 4096 and (c_lo_d % step_i) == 0 and (c_hi_d % step_i) == 0:
                            bt_b = (c_hi_d // step_i) - 1
                            if bt_b >= 0:
                                max_diff_backs = bt_b if max_diff_backs is None else max(max_diff_backs, bt_b)
                            else:
                                diff_ok = False
                                break
                        else:
                            diff_ok = False
                            break
                    if diff_ok and max_diff_backs is not None:
                        _record_companion_sps(max_diff_backs, "")

                # Preheader int_bounds of r_ind (for Theorem A & Theorem B)
                in_lo, in_hi = None, None
                ib_ok = True
                for pst in pre_states_lp:
                    rv_i = pst[REG_IDX[r_ind]]
                    if rv_i.int_bounds is None or rv_i.int_bounds[0] < 0 or rv_i.int_bounds[1] > 4096:
                        ib_ok = False
                        break
                    in_lo = rv_i.int_bounds[0] if in_lo is None else min(in_lo, rv_i.int_bounds[0])
                    in_hi = rv_i.int_bounds[1] if in_hi is None else max(in_hi, rv_i.int_bounds[1])
                if not ib_ok or in_lo is None:
                    continue

                # Theorem A: Upward counted loop (step == +1, or {0, 1} for shared nested header)
                if step_i == 1:
                    # Also collect constant-offset peer induction regs (same per-back-edge delta as r_ind
                    # and constant exact preheader offset `c_off = peer_init - r_ind_init`, e.g. r5 == lr + 1).
                    sym_in_ext = sym_in_i
                    if in_lo == in_hi:
                        peer_maps = []
                        for r_pr in REG_IDX:
                            if r_pr == r_ind or r_pr not in body_written_lp:
                                continue
                            p_lo_r, p_hi_r = None, None
                            p_ok = True
                            for pst in pre_states_lp:
                                rv_pr = pst[REG_IDX[r_pr]]
                                if rv_pr.int_bounds is None or rv_pr.int_bounds[0] != rv_pr.int_bounds[1] or not (-4096 <= rv_pr.int_bounds[0] <= 4096):
                                    p_ok = False
                                    break
                                v_pr = rv_pr.int_bounds[0]
                                p_lo_r = v_pr if p_lo_r is None else min(p_lo_r, v_pr)
                                p_hi_r = v_pr if p_hi_r is None else max(p_hi_r, v_pr)
                            if not p_ok or p_lo_r != p_hi_r:
                                continue
                            si_pr, bd_pr = _symbolic_delta_in_loop(r_pr)
                            if bd_pr is not None and bd_pr == bd_i:
                                peer_maps.append((si_pr, p_lo_r - in_lo))
                        if peer_maps:
                            sym_in_ext = {k_e: dict(v_e) for k_e, v_e in sym_in_i.items()}
                            for si_pr, c_off in peer_maps:
                                for u_pr, env_pr in si_pr.items():
                                    tgt_e = sym_in_ext.setdefault(u_pr, {})
                                    for rg_p, dv_p in env_pr.items():
                                        if rg_p not in tgt_e:
                                            tgt_e[rg_p] = dv_p + c_off

                    def _eval_up_cmp(cmp_node: int, cont_cond: str):
                        # Evaluate cmp_node where continuing the loop requires `cont_cond` to hold
                        # (e.g. `ne`, `lo`/`cc`, `ls`, `lt`, `le`), returning upper bound on r_ind@hdr_lp or None.
                        env_c = sym_in_ext.get(cmp_node, {})
                        _, _, _, c_ops, _, _, _, _, _, _ = parsed_insns[cmp_node]
                        m_ci_l = RE_CMP_ANY_IMM.match(c_ops)
                        m_cr_l = RE_CMP_REG.match(c_ops) if not m_ci_l else None
                        if m_ci_l:
                            rc_1 = norm_reg(m_ci_l.group(1))
                            d_c1 = env_c.get(rc_1)
                            lim_k = int(m_ci_l.group(2), 0)
                            if d_c1 is not None and -4 <= d_c1 <= 4 and 0 <= lim_k <= 4096:
                                if cont_cond == "ne" and in_hi + d_c1 <= lim_k:
                                    return lim_k - d_c1
                                if cont_cond in ("lo", "cc", "lt"):
                                    return lim_k - 1 + (1 - d_c1)
                                if cont_cond in ("ls", "le"):
                                    return lim_k + (1 - d_c1)
                            # Predicate-materialized loop bound: `cmp rFlag, #0; bne/beq` where rFlag.pred_bounds bounds r_ind!
                            if lim_k == 0 and cont_cond in ("ne", "eq") and rc_1 in REG_IDX and val_in[cmp_node] is not None:
                                rv_fl = val_in[cmp_node][REG_IDX[rc_1]]
                                want_nz = (cont_cond == "ne")
                                for cl_l in _pred_clauses(rv_fl.pred_bounds):
                                    if cl_l[0] in ("REL_NN_LT", "REL_NN_LE"):
                                        continue
                                    r_pt_l, _plo_l, phi_l, nz_t_l = cl_l
                                    if nz_t_l == want_nz and isinstance(r_pt_l, str) and r_pt_l in env_c:
                                        d_pl = env_c[r_pt_l]
                                        if -4 <= d_pl <= 4 and 0 <= phi_l <= 4096:
                                            return phi_l + (1 - d_pl)
                        elif m_cr_l:
                            ra_c, rb_c = norm_reg(m_cr_l.group(1)), norm_reg(m_cr_l.group(2))
                            r_lim = None
                            d_c1 = None
                            eff_c = cont_cond
                            if ra_c in env_c and -4 <= env_c[ra_c] <= 4 and rb_c in REG_IDX and rb_c != ra_c:
                                d_c1, r_lim = env_c[ra_c], rb_c
                            elif rb_c in env_c and -4 <= env_c[rb_c] <= 4 and ra_c in REG_IDX and ra_c != rb_c:
                                d_c1, r_lim = env_c[rb_c], ra_c
                                swap_map = {"ne": "ne", "hi": "lo", "hs": "ls", "cs": "ls", "gt": "lt", "ge": "le"}
                                eff_c = swap_map.get(cont_cond, "")
                            if r_lim is not None and r_lim not in body_written_lp and val_in[hdr_lp] is not None:
                                rv_lim = val_in[hdr_lp][REG_IDX[r_lim]]
                                if rv_lim.int_bounds is not None and 0 <= rv_lim.int_bounds[0] <= rv_lim.int_bounds[1] <= 4096:
                                    b_lo_l, b_hi_l = rv_lim.int_bounds
                                    if eff_c == "ne" and in_hi + d_c1 <= b_lo_l:
                                        return b_hi_l - d_c1
                                    if eff_c in ("lo", "cc", "lt"):
                                        return b_hi_l - 1 + (1 - d_c1)
                                    if eff_c in ("ls", "le"):
                                        return b_hi_l + (1 - d_c1)
                        return None

                    def _find_ctrl_cmp(br_node: int):
                        k_c = br_node - 1
                        for _ in range(12):
                            if k_c < 0 or is_data[k_c] or k_c not in body_lp:
                                break
                            _, kc_raw, kc_i, kc_ops, _, _, _, kc_cond, _, _ = parsed_insns[k_c]
                            if RE_IT.match(kc_i):
                                k_c -= 1
                                continue
                            if (
                                RE_BRANCH.match(kc_i) or RE_CBZ.match(kc_i) or RE_BX.match(kc_i)
                                or RE_TB.match(kc_i) or RE_RFE.match(kc_i) or RE_BL.match(kc_i)
                                or RE_BLX.match(kc_i) or RE_SVC.match(kc_i)
                            ):
                                break
                            if insn_modifies_flags(kc_i, kc_raw, kc_ops):
                                if is_uncond(kc_cond) and RE_CMP.match(kc_i):
                                    if not any(any(pr_m != km - 1 for pr_m in rev_succs_lp[km]) for km in range(k_c + 1, br_node + 1)):
                                        return k_c
                                break
                            k_c -= 1
                        return None

                    max_hdr_hi = None
                    all_bt_ok = True
                    inc_bts = {bt_k for bt_k in b_edges_t if bd_i[bt_k] == 1}
                    for bt_x in b_edges_t:
                        if bd_i[bt_x] == 0:
                            continue
                        _, _, bt_ins, bt_ops, _, _, _, bt_cond, _, _ = parsed_insns[bt_x]
                        bt_hi = None
                        if RE_BRANCH.match(bt_ins) and not is_uncond(bt_cond) and hdr_lp in direct_targets[bt_x]:
                            cmp_x = _find_ctrl_cmp(bt_x)
                            if cmp_x is not None:
                                bt_hi = _eval_up_cmp(cmp_x, bt_cond)
                        elif RE_BRANCH.match(bt_ins) and not is_uncond(bt_cond) and (bt_x + 1 == hdr_lp) and hdr_lp not in direct_targets[bt_x]:
                            inv_bt = INVERT_COND.get(bt_cond)
                            cmp_x = _find_ctrl_cmp(bt_x) if inv_bt is not None else None
                            if cmp_x is not None:
                                bt_hi = _eval_up_cmp(cmp_x, inv_bt)
                        if bt_hi is None:
                            # Generalized path-cut check: collect all bounding edges inside body_lp:
                            # (a) exit-check branch `chk_u` whose continuing edge proves `r_ind_next <= lim`,
                            # (b) `cmp r_ind, #0; beq/bne` or `cbz/cbnz r_ind` zero-shortcut edge (`r_ind == 0` => `r_ind_next == 1`).
                            # If removing all such edges makes `bt_x` unreachable from `hdr_lp` inside `body_lp`,
                            # then EVERY path from `hdr_lp` to `bt_x` is bounded by `max(cand_hi)`!
                            cut_edges = {}  # (u_c, v_c) -> bound_hi
                            for chk_u in body_lp:
                                _, _, cu_ins, cu_ops, _, _, _, cu_cond, _, _ = parsed_insns[chk_u]
                                if RE_CBZ.match(cu_ins):
                                    mcb_c = RE_FIRST_REG.match(cu_ops)
                                    if mcb_c and sym_in_i.get(chk_u, {}).get(norm_reg(mcb_c.group(1))) == 0:
                                        if cu_ins.startswith("cbz"):
                                            for t_c in direct_targets[chk_u]:
                                                if t_c in body_lp:
                                                    cut_edges[(chk_u, t_c)] = 1
                                        elif (chk_u + 1) in body_lp:
                                            cut_edges[(chk_u, chk_u + 1)] = 1
                                    continue
                                if not (RE_BRANCH.match(cu_ins) and not is_uncond(cu_cond)):
                                    continue
                                inv_cu = INVERT_COND.get(cu_cond)
                                if inv_cu is None:
                                    continue
                                cmp_c = _find_ctrl_cmp(chk_u)
                                if cmp_c is None:
                                    continue
                                # (a) Exit check edge continuing inside body_lp
                                if all(t_c not in body_lp for t_c in direct_targets[chk_u]) and (chk_u + 1) in body_lp:
                                    cand_hi = _eval_up_cmp(cmp_c, inv_cu)
                                    if cand_hi is not None:
                                        cut_edges[(chk_u, chk_u + 1)] = cand_hi
                                elif (chk_u + 1) not in body_lp and any(t_c in body_lp for t_c in direct_targets[chk_u]):
                                    cand_hi = _eval_up_cmp(cmp_c, cu_cond)
                                    if cand_hi is not None:
                                        for t_c in direct_targets[chk_u]:
                                            if t_c in body_lp:
                                                cut_edges[(chk_u, t_c)] = cand_hi
                                # (b) Constant-zero shortcut edge (`cmp r_ind, #0; beq` taken OR `bne` fallthrough => r_ind_next == 1)
                                if cu_cond in ("eq", "ne"):
                                    mc0_u = RE_CMP_ANY_IMM.match(parsed_insns[cmp_c][3])
                                    if mc0_u and int(mc0_u.group(2), 0) == 0 and sym_in_i.get(cmp_c, {}).get(norm_reg(mc0_u.group(1))) == 0:
                                        if cu_cond == "eq":
                                            for t_c in direct_targets[chk_u]:
                                                if t_c in body_lp:
                                                    cut_edges[(chk_u, t_c)] = 1
                                        elif (chk_u + 1) in body_lp:
                                            cut_edges[(chk_u, chk_u + 1)] = 1
                            if cut_edges:
                                # BFS from hdr_lp inside body_lp without traversing cut_edges or back-edges to hdr_lp
                                vis_cut = {hdr_lp}
                                dq_cut = deque([hdr_lp])
                                used_hi = None
                                while dq_cut:
                                    u_ct = dq_cut.popleft()
                                    for v_ct in lp_cfg_succs[u_ct]:
                                        if v_ct == hdr_lp or v_ct not in body_lp:
                                            continue
                                        if (u_ct, v_ct) in cut_edges:
                                            ch = cut_edges[(u_ct, v_ct)]
                                            used_hi = ch if used_hi is None else max(used_hi, ch)
                                            continue
                                        if v_ct not in vis_cut:
                                            vis_cut.add(v_ct)
                                            dq_cut.append(v_ct)
                                if bt_x not in vis_cut and used_hi is not None:
                                    bt_hi = used_hi
                        if bt_hi is None or bt_hi < in_lo:
                            all_bt_ok = False
                            break
                        max_hdr_hi = bt_hi if max_hdr_hi is None else max(max_hdr_hi, bt_hi)
                    if all_bt_ok and max_hdr_hi is not None:
                        hdr_hi_f = max(in_hi, max_hdr_hi)
                        if 0 <= in_lo <= hdr_hi_f <= 4096:
                            new_hdr_bounds[(hdr_lp, r_ind)] = (b_edges_t, "INT", in_lo, hdr_hi_f)
                            _record_companion_sps(hdr_hi_f - in_lo, r_ind, active_bts=inc_bts if is_zero_one_up else None)

                # Theorem B: Downward countdown loop (step == -1, exits on r_ind == 0 dominating all back-edges;
                # also accepts post-decrement delta == -1 at zero-check when preheader in_lo >= 1)
                elif step_i == -1:
                    has_zero_exit = False
                    max_dn_backs = in_hi
                    for chk_u in body_lp:
                        if not all(((lp_cfg_dom[bt_x] >> chk_u) & 1) != 0 for bt_x in b_edges_t):
                            continue
                        d_chk = sym_in_i.get(chk_u, {}).get(r_ind)
                        if d_chk not in (0, -1):
                            continue
                        if d_chk == -1 and in_lo < 1:
                            continue
                        _, _, ch_ins, ch_ops, _, _, _, ch_cond, _, _ = parsed_insns[chk_u]
                        if RE_CBZ.match(ch_ins) and ch_ins.startswith("cbz"):
                            mc_z = RE_FIRST_REG.match(ch_ops)
                            if mc_z and norm_reg(mc_z.group(1)) == r_ind and any(t_z not in body_lp for t_z in direct_targets[chk_u]):
                                has_zero_exit = True
                                max_dn_backs = (in_hi - 1) if d_chk == -1 else in_hi
                                break
                        elif RE_BRANCH.match(ch_ins) and ch_cond in ("eq", "ne"):
                            z_exits = (
                                (ch_cond == "eq" and any(t_z not in body_lp for t_z in direct_targets[chk_u]))
                                or (ch_cond == "ne" and (chk_u + 1) not in body_lp)
                            )
                            if z_exits:
                                k_cz = chk_u - 1
                                for _ in range(8):
                                    if k_cz < 0 or is_data[k_cz] or k_cz not in body_lp:
                                        break
                                    _, kz_raw, kz_i, kz_ops, _, _, _, kz_cond, _, _ = parsed_insns[k_cz]
                                    if RE_IT.match(kz_i):
                                        k_cz -= 1
                                        continue
                                    if (
                                        RE_BRANCH.match(kz_i) or RE_CBZ.match(kz_i) or RE_BX.match(kz_i)
                                        or RE_TB.match(kz_i) or RE_RFE.match(kz_i) or RE_BL.match(kz_i)
                                        or RE_BLX.match(kz_i) or RE_SVC.match(kz_i)
                                    ):
                                        break
                                    if insn_modifies_flags(kz_i, kz_raw, kz_ops):
                                        if is_uncond(kz_cond) and not any(any(pr_m != km - 1 for pr_m in rev_succs_lp[km]) for km in range(k_cz + 1, chk_u + 1)):
                                            if RE_CMP.match(kz_i):
                                                mc0_z = RE_CMP_ANY_IMM.match(kz_ops)
                                                if mc0_z and norm_reg(mc0_z.group(1)) == r_ind and int(mc0_z.group(2), 0) == 0:
                                                    has_zero_exit = True
                                                elif mc0_z and int(mc0_z.group(2), 0) == 0 and norm_reg(mc0_z.group(1)) in REG_IDX:
                                                    # Compound zero-flag: `subs rF, r_ind, #0; [movne rF, #1]; [mov<c> rF, #0]; cmp rF, #0; bne`
                                                    # Whenever r_ind == 0, rF is set to 0 and never made non-zero => loop exits!
                                                    rf_z = norm_reg(mc0_z.group(1))
                                                    kf_z = k_cz - 1
                                                    for _ in range(8):
                                                        if kf_z < 0 or is_data[kf_z] or kf_z not in body_lp:
                                                            break
                                                        if any(pr_m != kf_z for pr_m in rev_succs_lp[kf_z + 1]):
                                                            break
                                                        _, _, kfi, kfops, _, _, _, kfc, kfwr, _ = parsed_insns[kf_z]
                                                        if RE_IT.match(kfi):
                                                            kf_z -= 1
                                                            continue
                                                        if (
                                                            RE_BRANCH.match(kfi) or RE_CBZ.match(kfi) or RE_BX.match(kfi)
                                                            or RE_TB.match(kfi) or RE_RFE.match(kfi) or RE_BL.match(kfi)
                                                            or RE_BLX.match(kfi) or RE_SVC.match(kfi)
                                                        ):
                                                            break
                                                        if rf_z in kfwr:
                                                            msub_f = RE_SUB.match(kfi)
                                                            if is_uncond(kfc) and msub_f and alu_sets_flags(msub_f):
                                                                mf3 = RE_ALU_IMM.match(kfops)
                                                                if mf3 and norm_reg(mf3.group(1)) == rf_z and norm_reg(mf3.group(2)) == r_ind and int(mf3.group(3), 0) == 0:
                                                                    if sym_in_i.get(kf_z, {}).get(r_ind) == d_chk:
                                                                        has_zero_exit = True
                                                                break
                                                            mm_f = RE_MOV.match(kfi)
                                                            mi_f = RE_MOV_IMM.match(kfops) if (mm_f and mm_f.group(1) == "mov") else None
                                                            if mi_f and norm_reg(mi_f.group(1)) == rf_z:
                                                                iv_f = int(mi_f.group(2), 0)
                                                                if not is_uncond(kfc) and iv_f == 0:
                                                                    kf_z -= 1
                                                                    continue
                                                                if kfc == "ne" and iv_f == 1:
                                                                    # Allowed ONLY if immediately preceded by `subs rf_z, r_ind, #0` (which sets Z=1 on r_ind==0)
                                                                    kp_f = kf_z - 1
                                                                    if kp_f >= 0 and not is_data[kp_f] and kp_f in body_lp and not any(pr_m != kp_f for pr_m in rev_succs_lp[kf_z]):
                                                                        _, _, kpi, kpops, _, _, _, kpc, _, _ = parsed_insns[kp_f]
                                                                        ms_p = RE_SUB.match(kpi)
                                                                        mp3 = RE_ALU_IMM.match(kpops) if (is_uncond(kpc) and ms_p and alu_sets_flags(ms_p)) else None
                                                                        if mp3 and norm_reg(mp3.group(1)) == rf_z and norm_reg(mp3.group(2)) == r_ind and int(mp3.group(3), 0) == 0:
                                                                            if sym_in_i.get(kp_f, {}).get(r_ind) == d_chk:
                                                                                has_zero_exit = True
                                                                    break
                                                            break
                                                        kf_z -= 1
                                            elif RE_TST.match(kz_i):
                                                mt0_z = RE_CMP_REG.match(kz_ops)
                                                if mt0_z and norm_reg(mt0_z.group(1)) == r_ind and norm_reg(mt0_z.group(2)) == r_ind:
                                                    has_zero_exit = True
                                            elif RE_SUB.match(kz_i) and alu_sets_flags(RE_SUB.match(kz_i)):
                                                # `subs r_ind, r_ind, #1; bne` where r_ind was decremented at kz_i itself
                                                ms_z3 = RE_ALU_IMM.match(kz_ops)
                                                ms_z2 = RE_MOV_IMM.match(kz_ops) if not ms_z3 else None
                                                if (ms_z3 and norm_reg(ms_z3.group(1)) == r_ind and norm_reg(ms_z3.group(2)) == r_ind and int(ms_z3.group(3), 0) == 1) or (
                                                    ms_z2 and norm_reg(ms_z2.group(1)) == r_ind and int(ms_z2.group(2), 0) == 1
                                                ):
                                                    has_zero_exit = True
                                        break
                                    k_cz -= 1
                                if has_zero_exit:
                                    max_dn_backs = (in_hi - 1) if d_chk == -1 else in_hi
                                    break
                    if has_zero_exit:
                        new_hdr_bounds[(hdr_lp, r_ind)] = (b_edges_t, "INT", 1 if d_chk == -1 else 0, in_hi)
                        _record_companion_sps(max_dn_backs, r_ind)

        hb_grew = False
        for k_hb, val_hb in new_hdr_bounds.items():
            old_hb = proved_loop_header_bounds.get(k_hb)
            if old_hb is None:
                proved_loop_header_bounds[k_hb] = val_hb
                hb_grew = True
            else:
                merged_hb = (val_hb[0], val_hb[1], min(old_hb[2], val_hb[2]), max(old_hb[3], val_hb[3]))
                if merged_hb != old_hb:
                    proved_loop_header_bounds[k_hb] = merged_hb
                    hb_grew = True

        # Monotone propagation of newly proven post-loop exit stack bounds (e.g. memcpy tail)
        eb_grew = False
        for k_eb, val_eb in new_exit_bounds.items():
            old_eb = proved_loop_exit_bounds.get(k_eb)
            if old_eb is None:
                proved_loop_exit_bounds[k_eb] = val_eb
                eb_grew = True
            else:
                merged_eb = (val_eb[0], val_eb[1], min(old_eb[2], val_eb[2]), max(old_eb[3], val_eb[3]))
                if merged_eb != old_eb:
                    proved_loop_exit_bounds[k_eb] = merged_eb
                    eb_grew = True
        if eb_grew or hb_grew:
            restart_needed = True
        elif saw_lr_poison:
            new_poisoned_lr = True

        if new_D_lr != known_D_lr or new_poisoned_lr != poisoned_lr:
            known_D_lr = new_D_lr
            poisoned_lr = new_poisoned_lr
            restart_needed = True

        # (2) Detect writable data table mutations via reachable stores
        new_mutated = set(mutated_tables)
        for u in range(n):
            if not reachable[u] or is_data[u]:
                continue
            _, _, ins_u, ops_u, _, _, _, _, _, mo_u = parsed_insns[u]
            base_reg_s = None
            disp_s = 0
            if (RE_STORE.match(ins_u) or RE_STREX.match(ins_u) or RE_VST_N.match(ins_u)) and mo_u is not None:
                base_reg_s = mo_u["base"]
                disp_s = 0 if mo_u["wb_kind"] in ("post_imm", "post_reg") else (mo_u["disp"] if mo_u["off_kind"] == "imm" else 0)
            elif RE_STM_DEC.match(ins_u) or RE_STM_INC.match(ins_u) or RE_VSTM_DEC.match(ins_u) or RE_VSTM_INC.match(ins_u):
                mfr = RE_FIRST_REG.match(ops_u)
                if mfr:
                    base_reg_s = norm_reg(mfr.group(1))
            if base_reg_s in REG_IDX:
                rv_b = val_in[u][REG_IDX[base_reg_s]]
                for dsec, ev in extract_any_data_refs(rv_b, disp_s):
                    if is_writable_sec(dsec):
                        bnds = get_table_bounds(dsec, ev)
                        if bnds is not None:
                            new_mutated.add((dsec, bnds[2], bnds[3]))
        if new_mutated != mutated_tables:
            mutated_tables = new_mutated
            restart_needed = True

        # (3) Re-verify single-entry dominance on ALL inline JT guard windows,
        #     ALL guarded non-inline RO table windows, ALL cmp_ref_windows (Item 2),
        #     and ALL Pass 0f FP windows & dominators (Item 6).
        final_target_indices = set()
        for u in range(n):
            for v in dyn_succs[u]:
                if v != u + 1 or v in direct_targets[u] or v in resolved_targets[u] or (
                    is_lr_jump[u] or non_lr_reg_jump[u] is not None or non_inline_ldr_pc[u] is not None
                    or reg_blx_target[u] is not None or other_indirect_pc[u]
                ):
                    final_target_indices.add(v)

        for jt_i in list(jt_guard_windows.keys()):
            g_start, g_end = jt_guard_windows[jt_i]
            if any(k in final_target_indices for k in range(g_start + 1, g_end + 1)):
                resolved_targets[jt_i] = set()
                malformed_indirect_jt[jt_i] = True
                del jt_guard_windows[jt_i]
                restart_needed = True

        for ro_u, (g_start, g_end) in ro_guard_windows.items():
            if ro_u not in ro_guard_invalid and any(k in final_target_indices for k in range(g_start + 1, g_end + 1)):
                ro_guard_invalid.add(ro_u)
                restart_needed = True

        for win_s, win_e in cmp_ref_windows:
            if (win_s, win_e) not in cmp_ref_invalid:
                if (not reachable[win_s]) or any(k in final_target_indices for k in range(win_s + 1, win_e + 1)):
                    cmp_ref_invalid.add((win_s, win_e))
                    restart_needed = True

        newly_banned_fp = set(call_clobbered_fp_regs)
        full_cfg_for_fp = build_static_succs(extra_succs=dyn_succs, uncond_term_override=is_uncond_term)
        full_dom_fp, _ = compute_dominators(n, full_cfg_for_fp, is_data, 0)
        for fp_r, idx_s, idx_rs, idx_tm in fp_epilogue_windows:
            if (
                any(k in final_target_indices for k in range(1, idx_s + 1))
                or any(k in final_target_indices for k in range(idx_rs + 1, idx_tm + 1))
                or ((full_dom_fp[idx_rs] >> idx_s) & 1) == 0
            ):
                newly_banned_fp.add(fp_r)
        if newly_banned_fp - banned_fp_regs:
            banned_fp_regs |= newly_banned_fp
            old_restores = set(valid_fp_restores.keys())
            (
                valid_fp_restores,
                verified_fp_depths,
                verified_fp_setups,
                fp_ind_tail_terms,
                fp_epilogue_windows,
                fp_adj_overrides,
                cur_dom_masks,
            ) = run_pass_0f(base_target_indices | final_target_indices, banned_fp_regs, full_cfg_for_fp)
            for idx_r in old_restores - set(valid_fp_restores.keys()):
                raise SystemExit(
                    f"ERROR: Frame-pointer epilogue dominance violated in {fn_id} "
                    f"at 0x{instrs[idx_r][0]:x} ({instrs[idx_r][1]} {instrs[idx_r][2]})"
                )
            restart_needed = True

        if not restart_needed:
            if clobbered_saved_out is not None and iter_clobbered_saved:
                clobbered_saved_out.update(iter_clobbered_saved)
            break

    if restart_needed:
        raise SystemExit(
            f"ERROR: Abstract-interpretation lattice failed to converge within {MAX_OUTER_RESTARTS} restarts in {fn_id}"
        )

    # -----------------------------------------------------------------------
    # Pass 2B: Exact max-depth worklist, positive-weight cycle detection,
    # all-node static CFG edge pre-fill + unvisited cold-block sweep,
    # and ALL strict Fail-Closed gates (including d == 0 & cold blocks).
    # -----------------------------------------------------------------------
    succs_sets = [set(dyn_succs[i]) for i in range(n)]
    for i in range(n):
        if is_data[i]:
            continue
        for t in direct_targets[i]:
            if not is_data[t]:
                succs_sets[i].add(t)
        for t in resolved_targets[i]:
            if not is_data[t]:
                succs_sets[i].add(t)
        if not is_uncond_term[i] and i + 1 < n and not is_data[i + 1]:
            succs_sets[i].add(i + 1)
    succs = [sorted(succs_sets[i]) for i in range(n)]

    all_target_indices = set(base_target_indices)
    for u in range(n):
        for v in succs_sets[u]:
            if v != u + 1:
                all_target_indices.add(v)

    entry_prologue_depth = 0
    for i in range(n):
        if (
            is_data[i]
            or free_bytes[i] > 0
            or fp_restore_depth[i] is not None
            or is_call[i]
            or is_inline_jt[i]
            or is_lr_jump[i]
            or non_lr_reg_jump[i] is not None
            or non_inline_ldr_pc[i] is not None
            or other_indirect_pc[i]
            or is_uncond_term[i]
            or bool(direct_targets[i])
            or (i > 0 and i in all_target_indices)
        ):
            break
        entry_prologue_depth += alloc_bytes[i]

    depth_in = [-1] * n
    path_len = [0] * n
    relax_count = [0] * n
    max_peak = 0

    def out_depth_at(u: int) -> int:
        if fp_restore_depth[u] is not None:
            return fp_restore_depth[u]
        return max(0, depth_in[u] + alloc_bytes[u] - free_bytes[u])

    def can_reach_self(start_u: int) -> bool:
        seen = set()
        dq = deque(succs[start_u])
        while dq:
            cur = dq.popleft()
            if cur == start_u:
                return True
            if cur in seen:
                continue
            seen.add(cur)
            for nxt in succs[cur]:
                if nxt not in seen:
                    dq.append(nxt)
        return False

    def run_worklist(seeds: list[tuple[int, int]]) -> None:
        nonlocal max_peak
        q = deque()
        in_q = [False] * n
        for s_idx, s_depth in seeds:
            if is_data[s_idx]:
                continue
            if s_depth > depth_in[s_idx]:
                depth_in[s_idx] = s_depth
                if not in_q[s_idx]:
                    q.append(s_idx)
                    in_q[s_idx] = True
        while q:
            u = q.popleft()
            in_q[u] = False
            d_in = depth_in[u]
            if fp_restore_depth[u] is not None:
                peak = max(d_in, fp_restore_depth[u])
            else:
                peak = d_in + alloc_bytes[u]
            if peak >= MAX_STACK_BYTES:
                raise SystemExit(
                    f"ERROR: Stack frame gate FAILED (>= {MAX_STACK_BYTES}B) in {fn_id}: "
                    f"depth {peak}B at 0x{instrs[u][0]:x} ({instrs[u][1]} {instrs[u][2]})"
                )
            if peak > max_peak:
                max_peak = peak
            if malformed_indirect_jt[u] and not canonical_plt:
                raise SystemExit(
                    f"ERROR: Malformed or unguarded indirect jump table in {fn_id} "
                    f"at 0x{instrs[u][0]:x} ({instrs[u][1]} {instrs[u][2]})"
                )
            d_out = out_depth_at(u)
            for v in succs[u]:
                if d_out > depth_in[v]:
                    depth_in[v] = d_out
                    path_len[v] = path_len[u] + 1
                    relax_count[v] += 1
                    if relax_count[v] > n or path_len[v] > n:
                        raise SystemExit(
                            f"ERROR: Cyclic / unbounded loop stack allocation in {fn_id} "
                            f"at 0x{instrs[v][0]:x} ({instrs[v][1]} {instrs[v][2]})"
                        )
                    if not in_q[v]:
                        q.append(v)
                        in_q[v] = True

    if not is_data[0]:
        run_worklist([(0, 0)])

    # Item 5: Sweep ALL remaining unvisited/cold code components BEFORE Gates A-F
    # so cold blocks get exact depth_in/positive-weight-cycle checks AND full Gates A-F!
    while True:
        unvisited = [i for i in range(n) if not is_data[i] and depth_in[i] < 0]
        if not unvisited:
            break
        unvisited_set = set(unvisited)
        entries = [
            i for i in unvisited
            if (i - 1) not in unvisited_set
            or i not in succs[i - 1]
            or i in all_target_indices
        ]
        if not entries:
            entries = [unvisited[0]]
        run_worklist([(e, entry_prologue_depth) for e in entries])

    # Enforce strict per-site Fail-Closed Gates A-F across ALL non-data nodes 0..n-1
    # (including cold-block nodes with conservative VAL_UNRES & poisoned_lr=True).
    COLD_VAL_STATE = (VAL_UNRES,) * 14
    fn_touched_lr = (known_D_lr is not None) or fn_has_call_or_lr_touch
    for u in range(n):
        if is_data[u] or canonical_plt:
            continue
        _, ins_raw_u, ins_u, ops_u, _, _, is_thumb_u, cond_u, _, mo_u = parsed_insns[u]

        # Gate F / malformed / inline JT checks on ALL nodes (reachable + cold)
        if malformed_indirect_jt[u]:
            raise SystemExit(
                f"ERROR: Malformed or unguarded indirect jump table in {fn_id} "
                f"at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
            )
        if is_inline_jt[u] and not resolved_targets[u]:
            raise SystemExit(
                f"ERROR: Unresolved inline jump table in {fn_id} "
                f"at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
            )
        if other_indirect_pc[u] and not pic_add_pc_resolved[u]:
            raise SystemExit(
                f"ERROR: Unresolved indirect PC instruction in {fn_id} "
                f"at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
            )

        is_reach_u = reachable[u]
        st_u_gate = val_in[u] if is_reach_u else COLD_VAL_STATE
        eff_poisoned_lr = poisoned_lr if is_reach_u else True
        eff_depths_in_u = depths_in[u] if is_reach_u else AMBIGUOUS_DEPTH
        d_in_u = depth_in[u]
        d_out_u = out_depth_at(u)
        is_cond_u = not is_uncond(cond_u)

        # Gate A: Pass 0f indirect tail-call anti-backjump safety lock
        if u in fp_ind_tail_terms:
            tail_reg, _ = fp_ind_tail_terms[u]
            rv_tail = st_u_gate[REG_IDX[tail_reg]] if tail_reg in REG_IDX else VAL_UNRES
            if (not is_reach_u) or rv_tail.code_ptrs or succs[u] or d_out_u != 0:
                raise SystemExit(
                    f"ERROR: FP epilogue indirect tail call may jump back into function in {fn_id} "
                    f"at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                )

        # Gate B: Stack-pop return verification (signed d_ret == 0, d_pc_slot == D_lr)
        if is_stack_pop_ret[u]:
            if known_D_lr is None or eff_poisoned_lr or eff_depths_in_u == AMBIGUOUS_DEPTH or eff_depths_in_u is None:
                raise SystemExit(
                    f"ERROR: Stack-pop return with non-zero residual stack or unverified/poisoned LR slot "
                    f"in {fn_id} at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                )
            d_pc_slot, ret_pop_bytes = compute_stack_load_slot(ins_u, ops_u, mo_u, "r15", d_in_u, fp_depths_at(u))
            d_ret = d_in_u + alloc_bytes[u] - ret_pop_bytes
            if d_pc_slot != known_D_lr or d_ret != 0 or eff_depths_in_u != d_in_u:
                raise SystemExit(
                    f"ERROR: Stack-pop return with non-zero residual stack or unverified/poisoned LR slot "
                    f"(slot={d_pc_slot}, D_lr={known_D_lr}, d_ret={d_ret}B) in {fn_id} "
                    f"at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                )

        # Gate C: bx[<cc>] lr / mov[<cc>] pc, lr adjudication (ALL d >= 0 & cold blocks!)
        if is_lr_jump[u]:
            rv_lr = st_u_gate[13]
            if rv_lr.has_unresolved:
                raise SystemExit(
                    f"ERROR: Unresolved LR indirect jump (depth={d_out_u}B) "
                    f"in {fn_id} at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                )
            if rv_lr.has_caller_lr:
                if (is_cond_u or fn_touched_lr) and (d_out_u != 0 or alloc_bytes[u] > 0):
                    raise SystemExit(
                        f"ERROR: LR return with non-zero stack frame ({d_out_u}B) "
                        f"in {fn_id} at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                    )
            if not rv_lr.has_caller_lr and not rv_lr.code_ptrs:
                raise SystemExit(
                    f"ERROR: Unresolved LR indirect jump in {fn_id} "
                    f"at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                )

        # Gate D: bx[<cc>] rT / mov[<cc>] pc, rT (rT != lr) (Items 1, 4, 5)
        if non_lr_reg_jump[u] is not None:
            if not is_reach_u:
                raise SystemExit(
                    f"ERROR: Unresolved cold-block indirect PC jump (depth={d_out_u}B) "
                    f"in {fn_id} at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                )
            treg, _ = non_lr_reg_jump[u]
            rv_t = st_u_gate[REG_IDX[treg]] if treg in REG_IDX else VAL_UNRES
            if rv_t.has_restored_lr and poisoned_lr:
                raise SystemExit(
                    f"ERROR: Indirect PC jump via poisoned LR slot in {fn_id} at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                )
            if not rv_t.is_pure_code_ptr():
                if d_out_u > 0 or alloc_bytes[u] > 0:
                    raise SystemExit(
                        f"ERROR: Unresolved indirect PC jump with active non-zero stack frame "
                        f"({d_out_u}B) in {fn_id} at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                    )
                if rv_t.has_unresolved and rv_t.code_ptrs:
                    raise SystemExit(
                        f"ERROR: Hybrid/writable/unguarded indirect code-pointer jump "
                        f"in {fn_id} at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                    )
                # Item 4: Even at d == 0, reject known static integer/section constant that
                # is NOT a resolved local code_ptr and NOT a valid external exec symbol!
                if rv_t.const_vals is TOP_SET or (
                    rv_t.const_vals and any(
                        ((v & ~1) not in all_exec_sym_addrs) or (fn_start <= (v & ~1) < fn_end)
                        for v in set_elems(rv_t.const_vals)
                    )
                ):
                    raise SystemExit(
                        f"ERROR: Unresolved static-constant indirect PC jump "
                        f"in {fn_id} at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                    )
                if rv_t.has_unresolved and fn_escaped_or_gpr_code_targets:
                    if (
                        any(t > 0 for t in fn_escaped_or_gpr_code_targets)
                        or bool(fn_mem_escaped_code_targets)
                        or can_reach_self(u)
                    ):
                        raise SystemExit(
                            f"ERROR: Unresolved indirect jump with escaped/GPR local code target "
                            f"in {fn_id} at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                        )

        # Gate E: Non-inline ldr[<cc>][.w] pc, [rBase, ...] (Items 1, 5)
        if non_inline_ldr_pc[u] is not None:
            if not is_reach_u:
                raise SystemExit(
                    f"ERROR: Unresolved cold-block non-inline ldr pc jump table in {fn_id} "
                    f"at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                )
            mo_l, _ = non_inline_ldr_pc[u]
            rb_l = mo_l["base"]
            rv_b = st_u_gate[REG_IDX[rb_l]] if rb_l in REG_IDX else VAL_UNRES
            t_set, unres_b = eval_ldr_pc_base(u, rv_b, mo_l, st_u_gate, cond_u, is_thumb_u)
            if unres_b or not t_set:
                raise SystemExit(
                    f"ERROR: Unresolved non-inline ldr pc jump table in {fn_id} "
                    f"at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                )

    return max_peak


def analyze_elf_noreturn_syms(funcs: list, all_relocs: dict, sym_table: dict) -> tuple[frozenset, frozenset]:
    # Item 7: Whole-file transitive noreturn vs confirmed-returning callee analysis.
    # Locally defined non-.plt functions that contain any reachable return/indirect-PC/
    # external non-noreturn tail-call/fall-off are placed in confirmed_returning_syms
    # (never trusted as noreturn, even if spoofing a standard NORETURN_SYMS name!).
    fn_groups = {}
    for sec, fn_addr, fn, instrs in funcs:
        if sec == ".plt":
            continue
        fn_groups.setdefault(fn, []).append((sec, fn_addr, instrs))
    defined_non_plt = set(fn_groups.keys())

    # Pre-summarize each defined function instance for fast fixpoint iteration
    fn_summaries = {}  # fn_name -> list of per-instance summaries
    for fn_name, inst_list in fn_groups.items():
        sums = []
        for sec, fn_addr, instrs in inst_list:
            m_n = len(instrs)
            if m_n == 0:
                sums.append(None)
                continue
            f_start = fn_addr & ~1
            f_end = max(a + sz for a, _, _, _, sz, _ in instrs)
            a2i = {a: idx_f for idx_f, (a, _, _, _, _, _) in enumerate(instrs)}
            is_d = [ir.startswith(".") for _, ir, _, _, _, _ in instrs]
            sec_rmap = all_relocs.get(sec, {})
            nodes = []
            for idx_f, (a_i, ir_i, ops_i, _, sz_i, _) in enumerate(instrs):
                if is_d[idx_f]:
                    nodes.append(("data", None, False, None))
                    continue
                ins_i = strip_width(ir_i)
                # Direct branch/cbz/bl
                mbr = RE_BRANCH.match(ins_i)
                mcbz = RE_CBZ.match(ins_i)
                mbl = RE_BL.match(ins_i)
                mblx = RE_BLX.match(ins_i)
                if mbr or mcbz:
                    if mcbz:
                        mt = re.search(r",\s*([0-9a-fA-F]+)\b", ops_i)
                    else:
                        mt = re.match(r"^([0-9a-fA-F]+)\b", ops_i)
                    da = (int(mt.group(1), 16) & ~1) if mt else None
                    rel = find_reloc(sec_rmap, a_i, sz_i)
                    is_unc = bool(mbr and is_uncond(mbr.group(1)))
                    if rel is None and da is not None and f_start <= da < f_end and da in a2i and not is_d[a2i[da]]:
                        nodes.append(("loc_br", a2i[da], is_unc, None))
                    elif rel is not None:
                        bs, _ = parse_sym_expr(rel[1])
                        if "@" in bs:
                            bs = bs.split("@", 1)[0]
                        if (bs == fn_name or bs == sec) and da is not None and f_start <= da < f_end and da in a2i and not is_d[a2i[da]]:
                            nodes.append(("loc_br", a2i[da], is_unc, None))
                        else:
                            nodes.append(("ext_br", bs, is_unc, None))
                    else:
                        msym = RE_CALL_SYM.search(ops_i)
                        bs = msym.group(1).strip() if msym else ""
                        nodes.append(("ext_br", bs, is_unc, None))
                    continue
                if mbl or (mblx and not RE_REG_ONLY.match(ops_i.strip())):
                    cond_c = (mbl.group(1) if mbl else mblx.group(1)) or ""
                    is_unc = is_uncond(cond_c)
                    mt = re.match(r"^([0-9a-fA-F]+)\b", ops_i)
                    da = (int(mt.group(1), 16) & ~1) if mt else None
                    rel = find_reloc(sec_rmap, a_i, sz_i)
                    if rel is None and da is not None and f_start <= da < f_end and da in a2i and not is_d[a2i[da]]:
                        nodes.append(("loc_call", a2i[da], is_unc, None))
                    else:
                        bs = ""
                        if rel is not None:
                            bs, _ = parse_sym_expr(rel[1])
                            if "@" in bs:
                                bs = bs.split("@", 1)[0]
                        else:
                            msym = RE_CALL_SYM.search(ops_i)
                            if msym:
                                bs = msym.group(1).strip()
                        nodes.append(("ext_call", bs, is_unc, None))
                    continue
                if mblx:
                    # Indirect blx rReg may return
                    nodes.append(("other", None, False, None))
                    continue
                if (
                    RE_BX.match(ins_i) or RE_RFE.match(ins_i) or RE_TB.match(ins_i)
                    or is_ldr_pc_sp_post_ret(ins_i, ops_i)
                    or "r15" in insn_written_regs(ins_i, ir_i, ops_i, include_calls=False)
                ):
                    nodes.append(("ret_or_ind", None, True, None))
                    continue
                nodes.append(("other", None, False, None))
            sums.append((m_n, is_d, nodes))
        fn_summaries[fn_name] = sums

    confirmed_local_nr = set()
    changed = True
    while changed:
        changed = False
        known_nr = (NORETURN_SYMS - defined_non_plt) | confirmed_local_nr
        for fn_name in defined_non_plt:
            if fn_name in confirmed_local_nr:
                continue
            all_insts_nr = True
            for summ in fn_summaries[fn_name]:
                if summ is None:
                    all_insts_nr = False
                    break
                m_n, is_d, nodes = summ
                if is_d[0]:
                    all_insts_nr = False
                    break
                vis = [False] * m_n
                dq = deque([0])
                vis[0] = True
                inst_nr = True
                while dq:
                    u_f = dq.popleft()
                    kind_f, arg_f, is_unc_f, _ = nodes[u_f]
                    if kind_f == "ret_or_ind":
                        inst_nr = False
                        break
                    terminates = False
                    if kind_f == "loc_br":
                        if not vis[arg_f]:
                            vis[arg_f] = True
                            dq.append(arg_f)
                        terminates = is_unc_f
                    elif kind_f == "ext_br":
                        if not arg_f or arg_f not in known_nr:
                            inst_nr = False
                            break
                        terminates = is_unc_f
                    elif kind_f == "loc_call":
                        if not vis[arg_f]:
                            vis[arg_f] = True
                            dq.append(arg_f)
                    elif kind_f == "ext_call":
                        if is_unc_f and arg_f and arg_f in known_nr:
                            terminates = True
                    if not terminates:
                        nxt_f = u_f + 1
                        if nxt_f >= m_n or is_d[nxt_f]:
                            inst_nr = False
                            break
                        if not vis[nxt_f]:
                            vis[nxt_f] = True
                            dq.append(nxt_f)
                if not inst_nr:
                    all_insts_nr = False
                    break
            if all_insts_nr:
                confirmed_local_nr.add(fn_name)
                changed = True

    confirmed_noreturn_syms = frozenset((NORETURN_SYMS - defined_non_plt) | confirmed_local_nr)
    confirmed_returning_syms = frozenset(defined_non_plt - confirmed_local_nr)
    return confirmed_noreturn_syms, confirmed_returning_syms


def analyze_elf_callee_clobbers(
    funcs: list,
    all_relocs: dict,
    confirmed_noreturn_syms: frozenset,
    store_clobbers: dict | None = None,
) -> tuple[dict, frozenset, dict]:
    # Whole-ELF AAPCS callee-saved register (r4..r11) preservation verifier.
    # Tracks exact stack depth d_cur and per-register saved slot depth D_r across
    # push/stmdb/str[sp,#-imm]!, add/sub sp #imm, vpush/vpop, and pop/ldmia/ldr[sp],#imm.
    # Supports GCC push {r0..r2, r4, r5, lr} + add sp, #12 + pop {r4, r5, pc},
    # variadic double-push (`push {r0..r3}; push {r4..r6, lr}`), and shrink-wrapped
    # early exits. Any local function violating AAPCS has its clobbered r4..r11
    # returned so callers invalidate those regs to VAL_UNRES across bl/blx (Fail-Closed).
    addr_to_fn_name = {}
    fn_groups = {}
    for sec, fn_addr, fn, instrs in funcs:
        if sec == ".plt":
            continue
        addr_to_fn_name[(sec, fn_addr & ~1)] = fn
        fn_groups.setdefault(fn, []).append((sec, fn_addr, instrs))

    parsed_groups = {}
    for fn_name, inst_list in fn_groups.items():
        p_insts = []
        for sec, fn_addr, instrs in inst_list:
            m_n = len(instrs)
            if m_n == 0:
                p_insts.append(None)
                continue
            f_start = fn_addr & ~1
            f_end = max(a + sz for a, _, _, _, sz, _ in instrs)
            a2i = {a: idx_f for idx_f, (a, _, _, _, _, _) in enumerate(instrs)}
            is_d = [ir.startswith(".") for _, ir, _, _, _, _ in instrs]
            sec_rmap = all_relocs.get(sec, {})

            nodes = []
            for idx_f, (a_i, ir_i, ops_i, _, sz_i, _) in enumerate(instrs):
                if is_d[idx_f]:
                    nodes.append(("data", None, False, EMPTY_FS, 0, None))
                    continue
                ins_i = strip_width(ir_i)
                cond_i = get_insn_cond(ins_i)
                unc_i = is_uncond(cond_i)
                wr_i = frozenset(insn_written_regs(ins_i, ir_i, ops_i, include_calls=False))

                # Push / stmdb sp!
                if RE_PUSH.match(ins_i) or (RE_STM_DEC.match(ins_i) and RE_SP_BANG.match(ops_i)):
                    rs_p = tuple(sorted_gp_reg_list(ops_i))
                    is_da = bool(RE_STM_DA.match(ins_i))
                    nodes.append(("push", rs_p, unc_i, wr_i, 4 * len(rs_p), is_da))
                    continue
                # Pop / ldmia sp!
                if RE_POP.match(ins_i) or (RE_LDM.match(ins_i) and not RE_LDM_DEC.match(ins_i) and RE_SP_BANG.match(ops_i)):
                    rs_p = tuple(sorted_gp_reg_list(ops_i))
                    is_ib = bool(RE_LDM_IB.match(ins_i))
                    nodes.append(("pop", rs_p, unc_i, wr_i, -4 * len(rs_p), ("r15" in rs_p, is_ib)))
                    continue
                # VPUSH / VPOP / VSTMDB sp! / VLDMIA sp!
                if RE_VPUSH.match(ins_i) or (RE_VSTM_DEC.match(ins_i) and RE_SP_BANG.match(ops_i)):
                    nodes.append(("sp_delta", None, unc_i, wr_i, count_reg_bytes(ins_i, ops_i), None))
                    continue
                if RE_VPOP.match(ins_i) or (RE_VLDM.match(ins_i) and not RE_VLDM_DEC.match(ins_i) and RE_SP_BANG.match(ops_i)):
                    nodes.append(("sp_delta", None, unc_i, wr_i, -count_reg_bytes(ins_i, ops_i), None))
                    continue
                # Single-reg str rX, [sp, #-imm]! (save)
                if RE_STR32.match(ins_i):
                    mo_s = parse_mem_op(ops_i)
                    if mo_s and mo_s["base"] == "r13" and mo_s["wb_kind"] == "pre_imm" and mo_s["disp"] < 0 and len(mo_s["pre_regs"]) == 1:
                        nodes.append(("str_push", mo_s["pre_regs"][0], unc_i, wr_i, -mo_s["disp"], None))
                        continue
                    if mo_s and mo_s["base"] == "r13" and mo_s["wb_kind"] in ("pre_imm", "post_imm"):
                        nodes.append(("sp_delta", None, unc_i, wr_i, -mo_s["wb_imm"], None))
                        continue
                # Single-reg ldr rX, [sp], #imm or ldr rX, [sp, #imm] (restore)
                if RE_LDR32.match(ins_i):
                    mo_l = parse_mem_op(ops_i)
                    if mo_l and mo_l["base"] == "r13" and mo_l["off_kind"] == "imm" and len(mo_l["pre_regs"]) == 1:
                        rd_l = mo_l["pre_regs"][0]
                        if rd_l == "r15" and mo_l["wb_kind"] == "post_imm":
                            nodes.append(("ret", None, unc_i, wr_i, -mo_l["wb_imm"], None))
                            continue
                        if mo_l["wb_kind"] == "post_imm":
                            nodes.append(("ldr_pop", rd_l, unc_i, wr_i, -mo_l["wb_imm"], 0))
                            continue
                        if mo_l["wb_kind"] is None and rd_l in CALLEE_SAVED_REGS:
                            nodes.append(("ldr_slot", rd_l, unc_i, wr_i, 0, mo_l["disp"]))
                            continue
                # Direct branch / cbz
                mbr = RE_BRANCH.match(ins_i)
                mcbz = RE_CBZ.match(ins_i)
                if mbr or mcbz:
                    mt = re.search(r",\s*([0-9a-fA-F]+)\b", ops_i) if mcbz else re.match(r"^([0-9a-fA-F]+)\b", ops_i)
                    da = (int(mt.group(1), 16) & ~1) if mt else None
                    rel = find_reloc(sec_rmap, a_i, sz_i)
                    is_u_br = bool(mbr and unc_i)
                    if rel is None and da is not None and f_start <= da < f_end and da in a2i and not is_d[a2i[da]]:
                        nodes.append(("loc_br", a2i[da], is_u_br, wr_i, 0, None))
                    elif rel is not None:
                        bs, _ = parse_sym_expr(rel[1])
                        if "@" in bs:
                            bs = bs.split("@", 1)[0]
                        if (bs == fn_name or bs == sec) and da is not None and f_start <= da < f_end and da in a2i and not is_d[a2i[da]]:
                            nodes.append(("loc_br", a2i[da], is_u_br, wr_i, 0, None))
                        else:
                            nodes.append(("ext_br", bs, is_u_br, wr_i, 0, None))
                    else:
                        msym = RE_CALL_SYM.search(ops_i)
                        bs = msym.group(1).strip() if msym else ""
                        if not bs and da is not None:
                            bs = addr_to_fn_name.get((sec, da), "")
                        nodes.append(("ext_br", bs, is_u_br, wr_i, 0, None))
                    continue
                mbl = RE_BL.match(ins_i)
                mblx = RE_BLX.match(ins_i)
                if mbl or (mblx and not RE_REG_ONLY.match(ops_i.strip())):
                    mt = re.match(r"^([0-9a-fA-F]+)\b", ops_i)
                    da = (int(mt.group(1), 16) & ~1) if mt else None
                    rel = find_reloc(sec_rmap, a_i, sz_i)
                    if rel is None and da is not None and f_start <= da < f_end and da in a2i and not is_d[a2i[da]]:
                        nodes.append(("loc_call", a2i[da], unc_i, wr_i, 0, None))
                    else:
                        bs = ""
                        if rel is not None:
                            bs, _ = parse_sym_expr(rel[1])
                            if "@" in bs:
                                bs = bs.split("@", 1)[0]
                        else:
                            msym = RE_CALL_SYM.search(ops_i)
                            if msym:
                                bs = msym.group(1).strip()
                            elif da is not None:
                                bs = addr_to_fn_name.get((sec, da), "")
                        nodes.append(("ext_call", bs, unc_i, wr_i, 0, None))
                    continue
                if mblx:
                    nodes.append(("ind_call", None, unc_i, wr_i, 0, None))
                    continue
                if RE_BX.match(ins_i):
                    m_reg = RE_REG_ONLY.match(ops_i.strip())
                    if m_reg and norm_reg(m_reg.group(1)) == "r14":
                        nodes.append(("ret", None, unc_i, wr_i, 0, None))
                    else:
                        nodes.append(("ind_jmp", None, unc_i, wr_i, 0, None))
                    continue
                if RE_TB.match(ins_i):
                    nodes.append(("tb", None, True, wr_i, 0, None))
                    continue
                if RE_RFE.match(ins_i) or "r15" in wr_i:
                    if is_ldr_pc_sp_post_ret(ins_i, ops_i):
                        nodes.append(("ret", None, unc_i, wr_i, 0, None))
                    elif (
                        (RE_LDR32.match(ins_i) and RE_LDR_PC_INDEXED.match(ops_i))
                        or (RE_ADD.match(ins_i) and RE_ADD_PC_PC.match(ops_i))
                    ):
                        nodes.append(("tb", None, True, wr_i, 0, None))
                    else:
                        nodes.append(("ind_jmp", None, unc_i, wr_i, 0, None))
                    continue
                # Direct add/sub sp, sp, #imm OR frame-pointer restore (sub/add sp, fp/r7, #imm; mov sp, fp/r7)
                if "r13" in wr_i:
                    ma_s = RE_ADD.match(ins_i)
                    ms_s = RE_SUB.match(ins_i)
                    mm_s = RE_MOV.match(ins_i)
                    delta_sp = None
                    fp_rst_info = None
                    if ma_s or ms_s:
                        m3s = RE_ALU_IMM.match(ops_i)
                        m2s = RE_MOV_IMM.match(ops_i)
                        if m3s and norm_reg(m3s.group(1)) == "r13":
                            src_s = norm_reg(m3s.group(2))
                            im_s = int(m3s.group(3), 0)
                            if src_s == "r13":
                                delta_sp = -im_s if ma_s else im_s
                            elif src_s in ("r11", "r7"):
                                fp_rst_info = (src_s, -im_s if ma_s else im_s)
                        elif m2s and norm_reg(m2s.group(1)) == "r13":
                            im_s = int(m2s.group(2), 0)
                            delta_sp = -im_s if ma_s else im_s
                    elif mm_s and mm_s.group(1) == "mov":
                        mrs = RE_MOV_REG.match(ops_i)
                        if mrs and norm_reg(mrs.group(1)) == "r13" and norm_reg(mrs.group(2)) in ("r11", "r7"):
                            fp_rst_info = (norm_reg(mrs.group(2)), 0)
                    if delta_sp is not None:
                        nodes.append(("sp_delta", None, unc_i, wr_i, delta_sp, None))
                    elif fp_rst_info is not None:
                        nodes.append(("fp_rst", fp_rst_info[0], unc_i, wr_i, fp_rst_info[1], None))
                    else:
                        nodes.append(("sp_unk", None, unc_i, wr_i, 0, None))
                    continue
                # Frame-pointer setup / imm adjustment: add/sub/mov r11|r7, sp|r11|r7, #imm
                if "r11" in wr_i or "r7" in wr_i:
                    ma_f = RE_ADD.match(ins_i)
                    ms_f = RE_SUB.match(ins_i)
                    mm_f = RE_MOV.match(ins_i)
                    fp_op = None
                    if ma_f or ms_f:
                        m3f = RE_ALU_IMM.match(ops_i)
                        m2f = RE_MOV_IMM.match(ops_i)
                        if m3f and norm_reg(m3f.group(1)) in ("r11", "r7"):
                            dst_f = norm_reg(m3f.group(1))
                            src_f = norm_reg(m3f.group(2))
                            im_f = int(m3f.group(3), 0)
                            if src_f in ("r13", dst_f):
                                fp_op = (dst_f, src_f, -im_f if ma_f else im_f)
                        elif m2f and norm_reg(m2f.group(1)) in ("r11", "r7"):
                            dst_f = norm_reg(m2f.group(1))
                            im_f = int(m2f.group(2), 0)
                            fp_op = (dst_f, dst_f, -im_f if ma_f else im_f)
                    elif mm_f and mm_f.group(1) == "mov":
                        mrf = RE_MOV_REG.match(ops_i)
                        if mrf and norm_reg(mrf.group(1)) in ("r11", "r7") and norm_reg(mrf.group(2)) == "r13":
                            fp_op = (norm_reg(mrf.group(1)), "r13", 0)
                    if fp_op is not None:
                        nodes.append(("fp_set", fp_op[0], unc_i, wr_i, fp_op[2], fp_op[1]))
                        continue
                nodes.append(("other", None, unc_i, wr_i, 0, None))
            p_insts.append((m_n, is_d, nodes, sec, f_end))
        parsed_groups[fn_name] = p_insts

    cur_clob = {
        fn_name: set((store_clobbers or {}).get(fn_name, ())) & set(CALLEE_SAVED_REGS)
        for fn_name in fn_groups
    }

    changed = True
    while changed:
        changed = False
        any_clob = set()
        for cs in cur_clob.values():
            any_clob |= cs
        for fn_name, p_insts in parsed_groups.items():
            fn_c = cur_clob[fn_name]
            for r in CALLEE_SAVED_REGS:
                if r in fn_c:
                    continue
                r_clobbered = False
                for p_info in p_insts:
                    if p_info is None:
                        continue
                    m_n, is_d, nodes, sec_p, f_end_p = p_info
                    if is_d[0]:
                        continue
                    r_written_any = any(r in nd[3] for nd in nodes if nd[0] != "data")
                    # BFS state: (u, d_cur, r11_d, r7_d, saved_depth: int | None, dirty: bool)
                    # d_cur / r11_d / r7_d == -1 means unknown depth
                    seen = {(0, 0, -1, -1, None, False)}
                    dq = deque([(0, 0, -1, -1, None, False)])
                    max_states = max(256, 24 * m_n)
                    while dq and not r_clobbered:
                        if len(seen) > max_states:
                            r_clobbered = True
                            break
                        u_f, d_f, r11_d, r7_d, sv_d, dt = dq.popleft()
                        kd, arg, unc_f, wr_f, d_step, extra = nodes[u_f]
                        if kd == "data":
                            r_clobbered = True
                            break

                        def _adj_d(d_base: int, delta: int) -> int:
                            if d_base < 0:
                                return -1
                            nd = d_base + delta
                            return nd if 0 <= nd <= 16384 else -1

                        def _push_st(v_n: int, n_d: int, n_11: int, n_7: int, n_sv, n_dt: bool) -> None:
                            nonlocal r_clobbered
                            if v_n == m_n:
                                # Adjacent symbol tail fallthrough (e.g. libgcc __aeabi_dsub -> __aeabi_dadd)
                                nxt_sym = addr_to_fn_name.get((sec_p, f_end_p))
                                if nxt_sym and nxt_sym != fn_name:
                                    if n_dt or (r in cur_clob.get(nxt_sym, ())):
                                        r_clobbered = True
                                    return
                            if v_n < 0 or v_n >= m_n or is_d[v_n]:
                                r_clobbered = True
                                return
                            st_k = (v_n, n_d, n_11, n_7, n_sv, n_dt)
                            if st_k not in seen:
                                seen.add(st_k)
                                dq.append(st_k)

                        if kd == "push":
                            push_rs = arg
                            n_d = _adj_d(d_f, d_step)
                            if r in push_rs and sv_d is None and not dt and d_f >= 0:
                                pos_r = push_rs.index(r)
                                kt_r = len(push_rs)
                                sd_r = d_f + 4 * (kt_r - 1 - pos_r) if extra else d_f + 4 * (kt_r - pos_r)
                                _push_st(u_f + 1, n_d, r11_d, r7_d, sd_r, False)
                            else:
                                _push_st(u_f + 1, n_d, r11_d, r7_d, sv_d, dt)
                            if not unc_f:
                                _push_st(u_f + 1, d_f, r11_d, r7_d, sv_d, dt)
                            continue
                        if kd == "str_push":
                            n_d = _adj_d(d_f, d_step)
                            if arg == r and sv_d is None and not dt and d_f >= 0:
                                _push_st(u_f + 1, n_d, r11_d, r7_d, d_f + d_step, False)
                            else:
                                _push_st(u_f + 1, n_d, r11_d, r7_d, sv_d, dt)
                            if not unc_f:
                                _push_st(u_f + 1, d_f, r11_d, r7_d, sv_d, dt)
                            continue
                        if kd == "pop":
                            pop_rs = arg
                            is_ret_pop, is_ib = extra
                            n_d = _adj_d(d_f, d_step)
                            n_11 = -1 if "r11" in pop_rs else r11_d
                            n_7 = -1 if "r7" in pop_rs else r7_d
                            if r in pop_rs:
                                pos_r = pop_rs.index(r)
                                pop_sd = (d_f - 4 * (pos_r + 1) if is_ib else d_f - 4 * pos_r) if d_f >= 0 else -1
                                if sv_d is not None and pop_sd == sv_d:
                                    n_sv_p, n_dt_p = None, False
                                else:
                                    n_sv_p, n_dt_p = sv_d, True
                            else:
                                n_sv_p, n_dt_p = sv_d, dt
                            if is_ret_pop:
                                # Gate B unconditionally forbids returning via pop {..., pc} at d_f != pop_bytes
                                if n_dt_p and (d_f < 0 or d_f == -d_step):
                                    r_clobbered = True
                                    break
                                if not unc_f:
                                    _push_st(u_f + 1, d_f, r11_d, r7_d, sv_d, dt)
                            else:
                                _push_st(u_f + 1, n_d, n_11, n_7, n_sv_p, n_dt_p)
                                if not unc_f:
                                    _push_st(u_f + 1, d_f, r11_d, r7_d, sv_d, dt)
                            continue
                        if kd == "ldr_pop":
                            n_d = _adj_d(d_f, d_step)
                            n_11 = -1 if arg == "r11" else r11_d
                            n_7 = -1 if arg == "r7" else r7_d
                            if arg == r:
                                if sv_d is not None and d_f >= 0 and d_f == sv_d:
                                    n_sv_p, n_dt_p = None, False
                                else:
                                    n_sv_p, n_dt_p = sv_d, True
                            else:
                                n_sv_p, n_dt_p = sv_d, dt
                            _push_st(u_f + 1, n_d, n_11, n_7, n_sv_p, n_dt_p)
                            if not unc_f:
                                _push_st(u_f + 1, d_f, r11_d, r7_d, sv_d, dt)
                            continue
                        if kd == "ldr_slot":
                            n_11 = -1 if arg == "r11" else r11_d
                            n_7 = -1 if arg == "r7" else r7_d
                            if arg == r:
                                slot_d_l = (d_f - extra) if d_f >= 0 else -1
                                if sv_d is not None and slot_d_l == sv_d:
                                    n_sv_p, n_dt_p = None, False
                                else:
                                    n_sv_p, n_dt_p = sv_d, True
                            else:
                                n_sv_p, n_dt_p = sv_d, dt
                            _push_st(u_f + 1, d_f, n_11, n_7, n_sv_p, n_dt_p)
                            if not unc_f:
                                _push_st(u_f + 1, d_f, r11_d, r7_d, sv_d, dt)
                            continue
                        if kd == "sp_delta":
                            n_d = _adj_d(d_f, d_step)
                            _push_st(u_f + 1, n_d, r11_d, r7_d, sv_d, dt)
                            if not unc_f:
                                _push_st(u_f + 1, d_f, r11_d, r7_d, sv_d, dt)
                            continue
                        if kd == "fp_set":
                            base_v = d_f if extra == "r13" else (r11_d if extra == "r11" else r7_d)
                            n_fp = _adj_d(base_v, d_step)
                            n_11 = n_fp if arg == "r11" else (-1 if "r11" in wr_f else r11_d)
                            n_7 = n_fp if arg == "r7" else (-1 if "r7" in wr_f else r7_d)
                            n_dt = dt or (r in wr_f)
                            _push_st(u_f + 1, d_f, n_11, n_7, sv_d, n_dt)
                            if not unc_f:
                                _push_st(u_f + 1, d_f, r11_d, r7_d, sv_d, dt)
                            continue
                        if kd == "fp_rst":
                            base_v = r11_d if arg == "r11" else r7_d
                            n_d = _adj_d(base_v, d_step)
                            _push_st(u_f + 1, n_d, r11_d, r7_d, sv_d, dt)
                            if not unc_f:
                                _push_st(u_f + 1, d_f, r11_d, r7_d, sv_d, dt)
                            continue
                        if kd == "sp_unk":
                            _push_st(u_f + 1, -1, r11_d, r7_d, sv_d, dt)
                            continue
                        if kd == "loc_br":
                            _push_st(arg, d_f, r11_d, r7_d, sv_d, dt)
                            if not unc_f:
                                _push_st(u_f + 1, d_f, r11_d, r7_d, sv_d, dt)
                            continue
                        if kd == "ext_br":
                            if not (arg and arg in confirmed_noreturn_syms):
                                if dt or (arg and r in cur_clob.get(arg, ())) or (not arg and r in any_clob):
                                    r_clobbered = True
                                    break
                            if not unc_f:
                                _push_st(u_f + 1, d_f, r11_d, r7_d, sv_d, dt)
                            continue
                        if kd == "loc_call":
                            _push_st(arg, d_f, r11_d, r7_d, sv_d, dt)
                            _push_st(u_f + 1, d_f, -1, -1, sv_d, True if r_written_any else dt)
                            continue
                        if kd == "ext_call":
                            if unc_f and arg and arg in confirmed_noreturn_syms:
                                continue
                            call_clobs = cur_clob.get(arg, ()) if arg else ()
                            n_11 = -1 if "r11" in call_clobs else r11_d
                            n_7 = -1 if "r7" in call_clobs else r7_d
                            _push_st(u_f + 1, d_f, n_11, n_7, sv_d, dt or (r in call_clobs))
                            continue
                        if kd == "ind_call":
                            n_11 = -1 if "r11" in any_clob else r11_d
                            n_7 = -1 if "r7" in any_clob else r7_d
                            _push_st(u_f + 1, d_f, n_11, n_7, sv_d, dt or (r in any_clob))
                            continue
                        if kd == "ret":
                            # Gate B unconditionally forbids returning via bx lr at d_f > 0 (or ldr pc,[sp],#4 at d_f != -d_step)
                            if dt and (d_f < 0 or d_f == -d_step):
                                r_clobbered = True
                                break
                            if not unc_f:
                                _push_st(u_f + 1, d_f, r11_d, r7_d, sv_d, dt)
                            continue
                        if kd == "tb":
                            if sv_d is None and dt:
                                r_clobbered = True
                                break
                            if r_written_any or dt:
                                for k_tb in range(u_f + 1, m_n):
                                    if is_d[k_tb]:
                                        continue
                                    # Gate B unconditionally forbids reaching pop {..., pc} with non-zero residual stack
                                    if nodes[k_tb][0] == "pop" and "r15" in nodes[k_tb][1] and d_f != -nodes[k_tb][4]:
                                        continue
                                    if nodes[k_tb][0] == "other" and not nodes[k_tb][3] and (k_tb + 1 >= m_n or is_d[k_tb + 1]):
                                        continue
                                    _push_st(k_tb, d_f, r11_d, r7_d, sv_d, dt)
                            continue
                        if kd == "ind_jmp":
                            if d_f > 0:
                                # Intra-function computed goto / jump table (Gate D forbids external ind_jmp at d > 0;
                                # Gate A forbids positive-weight cycle to k_tb==0/push; Pass 0f forbids jumping to fp_set;
                                # Gate B forbids pop {..., pc} at d_f != pop_bytes)
                                if sv_d is None and dt:
                                    r_clobbered = True
                                    break
                                if r_written_any or dt:
                                    for k_tb in range(1, m_n):
                                        if is_d[k_tb]:
                                            continue
                                        if nodes[k_tb][0] in ("fp_set", "push"):
                                            continue
                                        if nodes[k_tb][0] == "sp_delta" and nodes[k_tb][4] > 0 and k_tb < u_f:
                                            continue
                                        if nodes[k_tb][0] == "pop" and "r15" in nodes[k_tb][1] and d_f != -nodes[k_tb][4]:
                                            continue
                                        if nodes[k_tb][0] == "other" and not nodes[k_tb][3] and (k_tb + 1 >= m_n or is_d[k_tb + 1]):
                                            continue
                                        _push_st(k_tb, d_f, r11_d, r7_d, sv_d, dt)
                            elif dt or (r in any_clob):
                                r_clobbered = True
                                break
                            if not unc_f:
                                _push_st(u_f + 1, d_f, r11_d, r7_d, sv_d, dt)
                            continue
                        # "other"
                        n_11 = -1 if "r11" in wr_f else r11_d
                        n_7 = -1 if "r7" in wr_f else r7_d
                        n_dt = dt or (r in wr_f)
                        _push_st(u_f + 1, d_f, n_11, n_7, sv_d, n_dt)
                        if not unc_f and (n_dt != dt or n_11 != r11_d or n_7 != r7_d):
                            _push_st(u_f + 1, d_f, r11_d, r7_d, sv_d, dt)
                    if r_clobbered:
                        break
                if r_clobbered:
                    fn_c.add(r)
                    changed = True

    clob_frozen = {k: frozenset(v) for k, v in cur_clob.items() if v}
    any_frozen = frozenset().union(*clob_frozen.values()) if clob_frozen else EMPTY_FS
    # Exact leaf scratch-register preservation (for GCC -fipa-ra on direct non-relocated PC-relative calls)
    preserved_scratch = {}
    for sec_s, fn_addr_s, fn_s, instrs_s in funcs:
        if sec_s == ".plt" or fn_s not in parsed_groups:
            continue
        p_list_s = parsed_groups[fn_s]
        if len(p_list_s) != 1 or p_list_s[0] is None:
            continue
        _mn_s, is_d_s, nodes_s, _sc_s, _fe_s = p_list_s[0]
        if is_d_s[0]:
            continue
        if any(nd[0] in ("ext_call", "ind_call", "ext_br", "sp_unk") for nd in nodes_s):
            continue
        # Ensure no fallthrough off end of function into adjacent symbol
        if nodes_s and nodes_s[-1][0] not in ("ret", "tb", "ind_jmp", "data") and not (
            nodes_s[-1][0] == "pop" and nodes_s[-1][5][0] and nodes_s[-1][2]
        ) and not (nodes_s[-1][0] == "loc_br" and nodes_s[-1][2]):
            continue
        wr_all_s = set()
        for nd in nodes_s:
            if nd[0] != "data":
                wr_all_s |= nd[3]
        kept_s = frozenset(r_sc for r_sc in ("r0", "r1", "r2", "r3", "r12") if r_sc not in wr_all_s)
        if kept_s:
            preserved_scratch[(sec_s, fn_addr_s & ~1)] = kept_s
    return clob_frozen, any_frozen, addr_to_fn_name, preserved_scratch


def scan_binary(spec: str) -> int:
    parts_spec = spec.split(":")
    unstripped = parts_spec[0]
    if len(parts_spec) >= 2 and parts_spec[1] == "OBJECT":
        label = unstripped
        if len(parts_spec) == 4:
            if section_bytes(parts_spec[2], ".text") != section_bytes(parts_spec[3], ".text"):
                raise SystemExit(f"ERROR: .text mismatch between {parts_spec[2]} and unpacked {parts_spec[3]}")
    else:
        stripped = parts_spec[1]
        label = stripped
        if section_bytes(unstripped, ".text") != section_bytes(stripped, ".text"):
            raise SystemExit(f"ERROR: .text mismatch between {unstripped} and unpacked {stripped}")

    e_type, sections = load_elf_sections(unstripped)
    is_et_rel = (e_type == 1)
    comment_sec = sections.get(".comment")
    is_gcc_compiled = bool(comment_sec is not None and b"GCC:" in comment_sec[4])
    sym_table, sec_sym_ranges = load_symbols(unstripped)
    all_relocs = load_all_relocs(unstripped)
    dyn_relocs = {} if is_et_rel else load_dyn_relocs(unstripped)
    data_sections = [
        (sname, svma, sdata)
        for sname, (svma, ssize, stype, sflags, sdata) in sections.items()
        if stype != "NOBITS" and ssize > 0 and (
            sname == ".rodata" or sname.startswith(".rodata.")
            or sname == ".data" or sname.startswith(".data.")
            or (
                stype == "PROGBITS" and "A" in sflags and "X" not in sflags
                and sname not in ELF_META_SECS
                and not sname.startswith((".note", ".rel.", ".rela.", ".debug"))
            )
        )
    ]

    out = subprocess.check_output([objdump, "-dr", unstripped], text=True)
    cur_sec = ".text"
    cur_fn = None
    cur_fn_addr = 0
    funcs = []
    cur_instrs = []
    raw_literal_words = {}
    disasm_relocs = {}

    for line in out.splitlines():
        msec = re.match(r"^Disassembly of section ([^:]+):$", line)
        if msec:
            if cur_fn is not None:
                funcs.append((cur_sec, cur_fn_addr, cur_fn, cur_instrs))
                cur_fn = None
                cur_instrs = []
            cur_sec = msec.group(1)
            continue
        mfn = re.match(r"^([0-9a-fA-F]+) <([^>]+)>:$", line)
        if mfn:
            if cur_fn is not None:
                funcs.append((cur_sec, cur_fn_addr, cur_fn, cur_instrs))
            cur_fn_addr = int(mfn.group(1), 16)
            cur_fn = mfn.group(2)
            cur_instrs = []
            continue
        mrel = RE_RELOC.match(line)
        if mrel:
            disasm_relocs.setdefault(cur_sec, {})[int(mrel.group(1), 16)] = (
                mrel.group(2), mrel.group(3) or ""
            )
            continue
        if cur_fn is None:
            continue
        parts = line.split("\t", 3)
        if len(parts) < 3:
            continue
        addr_tok = parts[0].strip().rstrip(":")
        if not re.fullmatch(r"[0-9a-fA-F]+", addr_tok):
            continue
        addr = int(addr_tok, 16)
        hex_toks = [t for t in parts[1].split() if re.fullmatch(r"[0-9a-fA-F]+", t)]
        insn_size = sum(len(t) // 2 for t in hex_toks)
        is_thumb = (len(hex_toks) == 2) or (len(hex_toks) == 1 and len(hex_toks[0]) == 4)
        ins = parts[2].strip()
        if insn_size == 0:
            insn_size = 4 if ins == ".word" else (2 if ins == ".short" else (1 if ins == ".byte" else 4))
        rest = parts[3] if len(parts) > 3 else ""
        m_cmt = re.search(r"[;@]", rest)
        if m_cmt:
            ops_part = rest[:m_cmt.start()]
            comment_part = rest[m_cmt.start() + 1:]
        else:
            ops_part = rest
            comment_part = ""
        ops = ops_part.strip()
        comment = comment_part.strip()
        if ins == ".word":
            mw = re.match(r"^(?:0x)?([0-9a-fA-F]+)\b", ops)
            if mw:
                val = int(mw.group(1), 16) & 0xFFFFFFFF
                if val != 0:
                    raw_literal_words[(cur_sec, addr)] = val
        cur_instrs.append((addr, ins, ops, comment, insn_size, is_thumb))

    if cur_fn is not None:
        funcs.append((cur_sec, cur_fn_addr, cur_fn, cur_instrs))

    # Merge objdump -dr relocations into all_relocs so both code & data relocs are complete.
    for rsec, rmap in disasm_relocs.items():
        all_relocs.setdefault(rsec, {}).update(rmap)

    # Whole-file noreturn vs returning callee pre-analysis (Item 7)
    confirmed_noreturn_syms, confirmed_returning_syms = analyze_elf_noreturn_syms(
        funcs, all_relocs, sym_table
    )

    # Exclude any .word literal-pool entry overlapping a relocation in its section (R4-F3).
    literal_words = {}
    for (sec, addr), val in raw_literal_words.items():
        sec_rmap = all_relocs.get(sec)
        if sec_rmap and any((addr + off) in sec_rmap for off in range(4)):
            continue
        literal_words[(sec, addr)] = val

    # Whole-ELF AAPCS callee-saved verification + slot-integrity feedback fixpoint
    store_clobbers = {}
    results = []
    frames = {}
    for _aapcs_pass in range(4):
        callee_clobbered_saved, any_local_clobbered, addr_to_fn_name, callee_preserved_scratch = analyze_elf_callee_clobbers(
            funcs, all_relocs, confirmed_noreturn_syms, store_clobbers=store_clobbers
        )
        results = []
        frames = {}
        new_store_clobbers = False
        for sec, fn_addr, fn, instrs in funcs:
            sec_rmap = all_relocs.get(sec, {})
            fn_store_clob = set()
            sz = analyze_function(
                label, fn, sec, fn_addr, instrs, literal_words, sec_rmap,
                all_relocs, dyn_relocs, sym_table, sec_sym_ranges, sections, data_sections, e_type,
                confirmed_noreturn_syms=confirmed_noreturn_syms,
                confirmed_returning_syms=confirmed_returning_syms,
                is_gcc_compiled=is_gcc_compiled,
                callee_clobbered_saved=callee_clobbered_saved,
                any_local_clobbered=any_local_clobbered,
                addr_to_fn_name=addr_to_fn_name,
                clobbered_saved_out=fn_store_clob,
                callee_preserved_scratch=callee_preserved_scratch,
            )
            if fn_store_clob:
                prev_sc = store_clobbers.get(fn, set())
                if not fn_store_clob.issubset(prev_sc):
                    store_clobbers[fn] = prev_sc | fn_store_clob
                    new_store_clobbers = True
            key = (sec, fn_addr, fn)
            frames[key] = sz
            results.append((sec, fn_addr, fn, sz))
        if not new_store_clobbers:
            break

    if not results:
        raise SystemExit(f"ERROR: No functions found in {label}")

    by_name = {}
    for sec, fn_addr, fn, sz in results:
        by_name.setdefault(fn, []).append((sec, fn_addr, sz))

    if len(parts_spec) >= 2 and parts_spec[1] == "OBJECT" and unstripped.endswith("smarthaul.o"):
        for req_fn in ("sh_receive", "smarthaul_main"):
            if req_fn not in by_name:
                raise SystemExit(f"ERROR: Expected symbol '{req_fn}' missing from {label}")
        sh_receive_max = max(sz for _, _, sz in by_name["sh_receive"])
        print(f"==> [gate] smarthaul.o verified ({len(results)} func instances, sh_receive={sh_receive_max}B)")

    def fmt_inst(sec: str, fn_addr: int, fn: str) -> str:
        return f"{fn}@0x{fn_addr:x}" if len(by_name[fn]) > 1 else fn

    top5 = sorted(results, key=lambda item: (-item[3], item[2], item[1], item[0]))[:5]
    summary = ", ".join(f"{fmt_inst(sec, fn_addr, fn)}={sz}B" for sec, fn_addr, fn, sz in top5)
    print(f"==> [gate] stack frames {label} (limit < {MAX_STACK_BYTES}B, {len(results)} func instances): {summary}")
    offenders = [item for item in results if item[3] >= MAX_STACK_BYTES]
    if offenders:
        offenders.sort(key=lambda item: (-item[3], item[2], item[1]))
        detail = ", ".join(f"{fn}@0x{fn_addr:x}={sz}B" for _, fn_addr, fn, sz in offenders[:10])
        raise SystemExit(
            f"ERROR: Stack frame gate FAILED for {label} (limit < {MAX_STACK_BYTES}B): {detail}"
        )
    return len(results)


specs_all = sys.argv[3:]
total_instances = 0
if len(specs_all) <= 1 or not hasattr(os, "fork"):
    for spec in specs_all:
        total_instances += scan_binary(spec)
else:
    _par_dir = tempfile.mkdtemp(prefix="bt10-p5-")
    _children = []
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        for _idx_s, spec in enumerate(specs_all):
            _out_p = os.path.join(_par_dir, f"out_{_idx_s}.txt")
            _err_p = os.path.join(_par_dir, f"err_{_idx_s}.txt")
            _cnt_p = os.path.join(_par_dir, f"cnt_{_idx_s}.txt")
            _pid = os.fork()
            if _pid == 0:
                _rc_c = 0
                try:
                    with open(_out_p, "w") as _fo, open(_err_p, "w") as _fe:
                        sys.stdout = _fo
                        sys.stderr = _fe
                        _c_n = scan_binary(spec)
                        with open(_cnt_p, "w") as _fc:
                            _fc.write(str(_c_n))
                except SystemExit as _se:
                    _rc_c = _se.code if isinstance(_se.code, int) else 1
                    if isinstance(_se.code, str) and _se.code:
                        with open(_err_p, "a") as _fe2:
                            _fe2.write(_se.code + "\n")
                except BaseException:
                    _rc_c = 1
                    with open(_err_p, "a") as _fe2:
                        traceback.print_exc(file=_fe2)
                finally:
                    os._exit(_rc_c)
            _children.append((_pid, _out_p, _err_p, _cnt_p))
        _first_fail = None
        for _pid, _out_p, _err_p, _cnt_p in _children:
            _, _wst = os.waitpid(_pid, 0)
            if os.path.exists(_out_p):
                with open(_out_p, "r") as _fo:
                    sys.stdout.write(_fo.read())
            if os.path.exists(_err_p):
                with open(_err_p, "r") as _fe:
                    sys.stderr.write(_fe.read())
            if not (os.WIFEXITED(_wst) and os.WEXITSTATUS(_wst) == 0):
                if _first_fail is None:
                    _first_fail = os.WEXITSTATUS(_wst) if os.WIFEXITED(_wst) else 1
            elif os.path.exists(_cnt_p):
                with open(_cnt_p, "r") as _fc:
                    total_instances += int(_fc.read().strip() or "0")
        if _first_fail is not None:
            sys.exit(_first_fail)
    finally:
        for _fn_c in os.listdir(_par_dir):
            try:
                os.unlink(os.path.join(_par_dir, _fn_c))
            except OSError:
                pass
        try:
            os.rmdir(_par_dir)
        except OSError:
            pass
print(f"==> [gate] stack frames total: {total_instances} func instances scanned across {len(specs_all)} targets (0 offenders)")
PYEOF

    grep -qa "$EXTENDNO" "$R/usr/lib/libshared.so"
    python3 "$SRC_SNAP/tools/test-bt10-defaults.py" --lib "$R/usr/lib/libshared.so" >/dev/null
    (cd "$R/usr/share/sing-box/feeds" && grep -v '  feeds\.json$' "$SRC_SNAP/asuswrt/release/src/router/singbox/feeds/SHA256SUMS" | sha256sum -c - >/dev/null)
    FEEDS_BUILTIN=$(sed -n 's/^#define FEEDS_BUILTIN \([0-9][0-9]*\)$/\1/p' "$SRC_SNAP/asuswrt/release/src/router/singbox/geo/store.h")
    [[ "$FEEDS_BUILTIN" == "4" ]]

    for bin in sbin/rc usr/sbin/httpd usr/sbin/bt10-bhd usr/sbin/bt10-diag usr/sbin/bt10-probe usr/sbin/bt10-core usr/sbin/bt10-geo-update; do
        LD_OUT=$(qemu-arm -L "$R" "$R/lib/ld-linux.so.3" --list "$R/$bin")
        if grep -q "not found" <<<"$LD_OUT"; then
            echo "ERROR: Missing shared library in $bin:" >&2
            echo "$LD_OUT" >&2
            exit 1
        fi
    done

    # 6. Verify ALL custom Web files have 0 non-ASCII bytes, 0 UTF-8 BOM, and 0 unresolved dict tags
    python3 - "$R/www" <<'PYEOF'
import re
import sys
from pathlib import Path

www = Path(sys.argv[1])
targets = [
    "Advanced_SingBox.asp",
    "Main_WirelessDiag_Content.asp",
    "js/singbox.js",
    "js/bt10-adguard.js",
    "js/bt10-wireless-diag.js",
    "require/modules/menuTree.js",
    "aimesh/aimesh_topology.html",
]
errors = []
for rel in targets:
    p = www / rel
    if not p.is_file() or p.stat().st_size == 0:
        errors.append(f"{rel}: missing or empty")
        continue
    data = p.read_bytes()
    if data.startswith(b"\xef\xbb\xbf"):
        errors.append(f"{rel}: has UTF-8 BOM")
    non_ascii = sum(1 for b in data if b >= 0x80)
    if non_ascii != 0:
        errors.append(f"{rel}: {non_ascii} non-ASCII byte(s) remain")
    if rel in ("Advanced_SingBox.asp", "require/modules/menuTree.js", "aimesh/aimesh_topology.html"):
        txt = data.decode("ascii", "ignore")
        sym_tags = [t for t in re.findall(r"<#([^#]+)#>", txt) if not t.isdigit()]
        if sym_tags:
            errors.append(f"{rel}: unresolved symbolic dict tags {sym_tags[:5]}")
if errors:
    sys.stderr.write("ERROR: Unpacked www integrity check failed:\n  " + "\n  ".join(errors) + "\n")
    sys.exit(1)
PYEOF

    # 7. Verify unpacked www root passes UI + menu + wireless-diag checks
    node "$SRC_SNAP/tools/test-bt10-backhaul-ui.cjs" "$R/www" >/dev/null
    node "$SRC_SNAP/tools/test-bt10-menu.cjs" "$R/www" >/dev/null
    node "$SRC_SNAP/tools/test-bt10-wireless-diag.cjs" "$R/www" >/dev/null

    T_VER_END=$(date +%s)
    echo "==> [phase] unpack & verification (${NEW_ENTRIES} entries, 0 non-0/0, <64MiB, FIT hash-1 DTB match, 0 non-ASCII/BOM, QEMU ld, defaults, UI): $((T_VER_END - T_VER_START))s"
fi

# ---------------------------------------------------------------------------
# Phase 6: Atomic publish to /out (only reached after all verifications pass)
# ---------------------------------------------------------------------------
PKGTB_SHA=$(sha256sum "$STAGED_PKGTB" | awk '{print $1}')
OUT_PKGTB="/out/${PKGTB_NAME}"
OUT_SHA="/out/${PKGTB_NAME}.sha256"
OUT_TMP_PKGTB="/out/.${PKGTB_NAME}.tmp.$$"
OUT_TMP_SHA="/out/.${PKGTB_NAME}.sha256.tmp.$$"

cp -f "$STAGED_PKGTB" "$OUT_TMP_PKGTB"
printf '%s  %s\n' "$PKGTB_SHA" "$PKGTB_NAME" > "$OUT_TMP_SHA"
mv -f "$OUT_TMP_PKGTB" "$OUT_PKGTB"
OUT_TMP_PKGTB=""
mv -f "$OUT_TMP_SHA" "$OUT_SHA"
OUT_TMP_SHA=""

(cd /out && sha256sum -c "${PKGTB_NAME}.sha256")

T_TOTAL_END=$(date +%s)
echo "==================================================================="
echo "FAST BUILD COMPLETE: ${PKGTB_NAME}"
echo "  Size:   ${PKGTB_BYTES} bytes (< ${MAX_PKGTB_BYTES})"
echo "  SHA256: ${PKGTB_SHA}"
echo "  Epoch:  ${SOURCE_DATE_EPOCH}"
echo "  Total:  $((T_TOTAL_END - T_TOTAL_START))s (bootstrap $((T_BOOT_END - T_BOOT_START))s, sync $((T_SYNC_END - T_SYNC_START))s, compile $((T_COMP_END - T_COMP_START))s, stage $((T_STAGE_END - T_STAGE_START))s, squashfs $((T_SQ_END - T_SQ_START))s, mkimage $((T_FIT_END - T_FIT_START))s)"
echo "==================================================================="
CONTAINER_EOF
