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
    # Unique (section, addr, name) function-instance tracking; objdump -dr/-t/-r
    # + readelf -S raw section/relocation resolution; strict simm > 0 Thumb-2/ARM
    # ldr pc,[sp],#imm return handling; full-function indirect-PC constant barrier;
    # conservative lr taint + bl/blx call-path dataflow + intra-function bl CFG
    # edges; full-symbol-range .rodata/.data/.data.rel.ro scanning (never break
    # on NULL/non-code words) with cross-jump-site target pool isolation; atomic
    # zero-hole tbb/tbh and unsigned-guarded add pc,pc jump-table verification;
    # inline .word literal sharing; DSP dual-dst RE_TWO_DST coverage; exact
    # ARM fp (r11) & Thumb/Thumb-2 r7 FP algebraic invariant with single-entry
    # epilogue dominance & zero-exemption tamper audit; and positive-whitelist
    # is_mem_unconditional.
    python3 - "$OBJDUMP" "$READELF" \
        "$SDK_ROUTER/rc/bt10-diag:$R/usr/sbin/bt10-diag" \
        "$SDK_ROUTER/rc/bt10-bhd:$R/usr/sbin/bt10-bhd" \
        "$SDK_ROUTER/rc/bt10-probe:$R/usr/sbin/bt10-probe" \
        "$SDK_ROUTER/rc/smarthaul.o:OBJECT:$SDK_ROUTER/rc/rc:$R/sbin/rc" <<'PYEOF'
from collections import deque
import re
import subprocess
import sys

objdump, readelf = sys.argv[1], sys.argv[2]
MAX_STACK_BYTES = 4096

REG_ALIAS = {
    "sl": "r10", "fp": "r11", "ip": "r12", "sp": "r13", "lr": "r14", "pc": "r15",
}
CALL_CLOBBER = ("r0", "r1", "r2", "r3", "r12", "r14")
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
RE_TB = re.compile(rf"^tb[bh]({COND_PAT})?$")
RE_RFE = re.compile(rf"^rfe(?:ia|fd|db|ea|ib|fa|da|ed)?({COND_PAT})?$")
RE_PUSH = re.compile(rf"^push({COND_PAT})?$")
RE_VPUSH = re.compile(rf"^vpush({COND_PAT})?(?:\.(?:32|64))?$")
RE_POP = re.compile(rf"^pop({COND_PAT})?$")
RE_VPOP = re.compile(rf"^vpop({COND_PAT})?(?:\.(?:32|64))?$")
RE_STM_DEC = re.compile(rf"^(?:stmdb|stmfd|stmda|stmed)({COND_PAT})?$")
RE_STM_INC = re.compile(rf"^(?:stm|stmia|stmea|stmib|stmfa)({COND_PAT})?$")
RE_VSTM_DEC = re.compile(rf"^(?:vstmdb|vstmfd|vstmda|vstmed)({COND_PAT})?(?:\.(?:32|64))?$")
RE_VSTM_INC = re.compile(rf"^(?:vstm|vstmia|vstmea|vstmib|vstmfa)({COND_PAT})?(?:\.(?:32|64))?$")
RE_SRS_DEC = re.compile(rf"^(?:srsdb|srsfd|srsda|srsed)({COND_PAT})?$")
RE_SRS_INC = re.compile(rf"^(?:srs|srsia|srsea|srsib|srsfa)({COND_PAT})?$")
RE_LDM = re.compile(rf"^ldm(?:ia|fd|db|ea|ib|fa|da|ed)?({COND_PAT})?$")
RE_LDM_DEC = re.compile(rf"^ldm(?:db|ea|da|fa)({COND_PAT})?$")
RE_VLDM = re.compile(rf"^vldm(?:ia|fd|db|ea|ib|fa|da|ed)?({COND_PAT})?(?:\.(?:32|64))?$")
RE_VLDM_DEC = re.compile(rf"^vldm(?:db|ea|da|fa)({COND_PAT})?(?:\.(?:32|64))?$")
RE_SUB = re.compile(rf"^(subw|sub)(s)?({COND_PAT})?$")
RE_ADD = re.compile(rf"^(addw|add)(s)?({COND_PAT})?$")
RE_ADR = re.compile(rf"^adr({COND_PAT})?$")
RE_CMP = re.compile(rf"^cmp({COND_PAT})?$")
RE_IT = re.compile(r"^it[te]{0,3}$")
RE_MOV = re.compile(rf"^(movw|movt|mov)(s)?({COND_PAT})?$")
RE_MVN = re.compile(rf"^mvn(s)?({COND_PAT})?$")
RE_ORR = re.compile(rf"^orr(s)?({COND_PAT})?$")
RE_LDR32 = re.compile(rf"^ldr({COND_PAT})?$")
RE_LDRD_EXD = re.compile(rf"^(?:ldrd|ldrexd|ldaexd)(?:{COND_PAT})?(?:\.[wn])?$")
RE_TWO_DST = re.compile(
    rf"^(?:smull|umull|smlaldx|smlald|smlsldx|smlsld|smlalbb|smlalbt|smlaltb|smlaltt|smlal|umlal|umaal)(s)?({COND_PAT})?$"
)
RE_MRRC = re.compile(rf"^mrrc2?({COND_PAT})?$")
RE_MRC = re.compile(rf"^mrc2?({COND_PAT})?$")
RE_MCR = re.compile(rf"^mcr2?({COND_PAT})?$")
RE_MCRR = re.compile(rf"^mcrr2?({COND_PAT})?$")
RE_MSR = re.compile(rf"^v?msr({COND_PAT})?$")
RE_VMRS = re.compile(rf"^vmrs({COND_PAT})?$")
RE_LDC_STC = re.compile(rf"^(?:ldc|stc)(?:2l?|({COND_PAT})?l?)$")
RE_VLD_VST_N = re.compile(rf"^v(?:ld|st)[1-4](?:{COND_PAT})?(?:\.[a-z0-9]+)*$")
RE_VMOV = re.compile(rf"^vmov(?:{COND_PAT})?(?:\.[a-z0-9]+)*$")
RE_NO_WRITE = re.compile(
    rf"^(?:cmp|cmn|tst|teq|nop|dmb|dsb|isb|pld|pldw|pli|bkpt|udf|yield|wfe|wfi|sev|it[te]{{0,3}})({COND_PAT})?$"
)
RE_SVC = re.compile(rf"^(?:svc|swi)({COND_PAT})?$")
RE_STORE = re.compile(
    rf"^(?:str(?:d|b|h|t|bt|ht)?|stm(?:ia|ib|da|db|fd|fa|ed|ea)?)(?:{COND_PAT})?$"
    rf"|^(?:vstr|vstm(?:ia|ib|da|db|fd|fa|ed|ea)?)(?:{COND_PAT})?(?:\.(?:32|64))?$"
)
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
RE_LDR_PC_MEM_BASE = re.compile(rf"^(?:pc|r15),\s*\[\s*({REG_PAT})\b")
RE_LDR_PC_REG_LSL2 = re.compile(
    rf"^(?:pc|r15),\s*\[\s*({NON_SP_REG_PAT})\s*,\s*{NON_SP_REG_PAT}\s*,\s*lsl\s*#2\s*\]$"
)
RE_LDR_LR_STACK_RESTORE = re.compile(
    rf"^(?:lr|r14),\s*\[\s*(?:sp|r13|fp|r11|r7)\s*(?:,\s*{ANY_IMM_PAT}\s*)?\]!?(?:\s*,\s*{ANY_IMM_PAT})?$"
)
RE_ADD_PC_PC = re.compile(
    rf"^(?:pc|r15),\s*(?:pc|r15),\s*({NON_SP_REG_PAT})(?:,\s*lsl\s*#(0x[0-9a-fA-F]+|\d+))?$"
)
RE_CMP_IMM = re.compile(rf"^({NON_SP_REG_PAT}),\s*{POS_IMM_PAT}$")
RE_TB_PC = re.compile(r"^\[\s*(?:pc|r15)\s*,")
RE_TB_PC_IDX = re.compile(rf"^\[\s*(?:pc|r15)\s*,\s*({NON_SP_REG_PAT})(?:\s*,\s*lsl\s*#1)?\s*\]$")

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
RE_ALU_IMM = re.compile(rf"^({REG_PAT}),\s*({REG_PAT}),\s*{ANY_IMM_PAT}$")
RE_ALU_PC_IMM = re.compile(rf"^({REG_PAT}),\s*(?:pc|r15),\s*{ANY_IMM_PAT}$")
RE_ADD_PC_REG_3 = re.compile(rf"^({REG_PAT}),\s*(?:pc|r15),\s*({NON_SP_REG_PAT})$")
RE_ADD_REG_PC_3 = re.compile(rf"^({REG_PAT}),\s*({NON_SP_REG_PAT}),\s*(?:pc|r15)$")
RE_ADD_REG_PC_2 = re.compile(rf"^({NON_SP_REG_PAT}),\s*(?:pc|r15)$")
RE_ADD_REG_3 = re.compile(rf"^({REG_PAT}),\s*({NON_SP_REG_PAT}),\s*({NON_SP_REG_PAT})(?:,\s*.+)?$")
RE_ADD_REG_2 = re.compile(rf"^({NON_SP_REG_PAT}),\s*({NON_SP_REG_PAT})$")
RE_LDR_PC = re.compile(rf"^({REG_PAT}),\s*\[pc(?:,\s*{ANY_IMM_PAT})?\]$")
RE_LDR_BASE_IMM = re.compile(rf"^({REG_PAT}),\s*\[\s*({NON_SP_REG_PAT})(?:,\s*{ANY_IMM_PAT})?\s*\]$")
RE_LDR_BASE_REG = re.compile(rf"^({REG_PAT}),\s*\[\s*({NON_SP_REG_PAT}),\s*({NON_SP_REG_PAT})\s*\]$")
RE_FIRST_REG = re.compile(rf"^({REG_PAT})(?:!)?(?:\s*,|$)")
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
        if len(cols) < 6 or cols[0] == "Name" or cols[1] == "NULL":
            continue
        if not re.fullmatch(r"[0-9a-fA-F]+", cols[2]):
            continue
        sec_name = cols[0]
        sec_type = cols[1]
        vma = int(cols[2], 16)
        off = int(cols[3], 16)
        size = int(cols[4], 16)
        data = b"" if sec_type == "NOBITS" or size == 0 else raw[off:off + size]
        sections[sec_name] = (vma, size, sec_type, data)
    return e_type, sections


def section_bytes(elf_path: str, sec_name: str) -> bytes:
    _, sections = load_elf_sections(elf_path)
    if sec_name not in sections:
        raise RuntimeError(f"Section {sec_name} not found in {elf_path}")
    return sections[sec_name][3]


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
        syms.setdefault(name, []).append((sec, val))
        if name != sec and name not in ("$a", "$t", "$d") and not name.startswith(("$a.", "$t.", "$d.")):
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
                for n in range(int(a[1:]), int(b[1:]) + 1):
                    regs.append(f"r{n}")
            else:
                regs.append(a)
                regs.append(b)
        else:
            regs.append(norm_reg(tok))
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
    pre_mem = ops.split("[", 1)[0]
    pre_regs = [norm_reg(r) for r in RE_GP_REG.findall(pre_mem)]
    if RE_MRC.match(ins) or RE_MRRC.match(ins) or RE_VMRS.match(ins):
        written.update(pre_regs)
        return written
    if RE_LDRD_EXD.match(ins_raw.lower()):
        if pre_regs and pre_regs[0].startswith("r") and pre_regs[0][1:].isdigit():
            rnum = int(pre_regs[0][1:])
            if rnum % 2 == 0 and rnum + 1 <= 15:
                pair_reg = f"r{rnum + 1}"
                if pair_reg not in pre_regs:
                    pre_regs.append(pair_reg)
        written.update(pre_regs)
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
        RE_CMP.match(ins) or RE_MSR.match(ins)
        or RE_BL.match(ins) or RE_BLX.match(ins) or RE_SVC.match(ins)
        or re.match(rf"^(?:cmn|tst|teq)({COND_PAT})?$", ins)
    ):
        return True
    if RE_VMRS.match(ins) and ("apsr" in ops.lower() or "cpsr" in ops.lower()):
        return True
    base = re.sub(rf"{COND_PAT}$", "", ins)
    if base.endswith("s") and base not in ("mrs", "cps", "srs"):
        return True
    if re.match(rf"^(?:addw?|subw?|adc|sbc|rsb|rsc|and|orr|orn|eor|bic|mov|mvn|mul|mla|lsl|lsr|asr|ror|rrx|smull|umull|smlal|umlal)(?:{COND_PAT})s$", ins):
        return True
    return False


def is_lr_stack_restore(ins: str, ins_raw: str, ops: str, clean_fp_bases: frozenset = frozenset(("r11", "r7"))) -> bool:
    if ins_raw.startswith("."):
        return False
    if RE_POP.match(ins) and "r14" in expand_reg_list(ops):
        return True
    if RE_LDM.match(ins) and not RE_LDM_DEC.match(ins) and RE_SP_BANG.match(ops) and "r14" in expand_reg_list(ops):
        return True
    if RE_LDR32.match(ins) and RE_LDR_LR_STACK_RESTORE.match(ops):
        mb = re.search(rf"\[\s*({REG_PAT})\b", ops)
        if mb:
            rb = norm_reg(mb.group(1))
            if rb == "r13" or rb in clean_fp_bases:
                return True
    return False


def insn_writes_lr_non_restore(
    ins: str, ins_raw: str, ops: str, is_local_bl: bool, clean_fp_bases: frozenset = frozenset(("r11", "r7"))
) -> bool:
    if ins_raw.startswith("."):
        return False
    if RE_BL.match(ins) or RE_BLX.match(ins):
        return is_local_bl
    if "r14" not in insn_written_regs(ins, ins_raw, ops, include_calls=False):
        return False
    return not is_lr_stack_restore(ins, ins_raw, ops, clean_fp_bases)


def is_non_ret_indirect_pc_insn(ins: str, ins_raw: str, ops: str, lr_tainted: bool = False) -> bool:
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
        return lr_tainted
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
            return lr_tainted
        return True
    pre_mem = ops.split("[", 1)[0]
    pre_regs = [norm_reg(r) for r in RE_GP_REG.findall(pre_mem)]
    if RE_LDRD_EXD.match(ins_raw.lower()):
        if pre_regs and pre_regs[0].startswith("r") and pre_regs[0][1:].isdigit():
            rnum = int(pre_regs[0][1:])
            if rnum % 2 == 0 and rnum + 1 <= 15:
                pair_reg = f"r{rnum + 1}"
                if pair_reg not in pre_regs:
                    pre_regs.append(pair_reg)
        return "r15" in pre_regs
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


def analyze_function(
    label: str,
    fn: str,
    sec: str,
    fn_addr: int,
    instrs: list,
    literal_words: dict,
    sec_reloc_map: dict,
    all_relocs: dict,
    sym_table: dict,
    sec_sym_ranges: dict,
    sections: dict,
    data_sections: list,
    is_et_rel: bool,
) -> int:
    n = len(instrs)
    if n == 0:
        return 0
    fn_id = f"{label}:{sec}:{fn}@0x{fn_addr:x}"
    fn_start = fn_addr & ~1
    fn_end = max(addr + insn_size for addr, _, _, _, insn_size, _ in instrs)
    addr_to_idx = {addr: i for i, (addr, _, _, _, _, _) in enumerate(instrs)}
    is_data = [ins_raw.startswith(".") for _, ins_raw, _, _, _, _ in instrs]
    sec_relocs = set(sec_reloc_map.keys()) if sec_reloc_map else set()
    canonical_plt0 = is_canonical_plt0(sec, fn, instrs)

    sec_entry = sections.get(sec)
    sec_vma = sec_entry[0] if sec_entry else 0
    sec_bytes = sec_entry[3] if sec_entry else b""

    def is_valid_code_addr(raw_addr: int) -> int | None:
        cand = raw_addr & ~1
        if fn_start <= cand < fn_end and cand in addr_to_idx:
            t_idx = addr_to_idx[cand]
            if not is_data[t_idx]:
                return t_idx
        return None

    def find_cmp_unsigned_guard(idx: int, idx_reg: str, cond_str: str, allow_it: bool) -> tuple[int, int] | None:
        # Pattern A: cmp rM, #N + conditional (ls / lo / cc) jump-table insn.
        # Pattern B: cmp rM, #N + bhi / bcs / bhs <default> + unconditional jump-table insn.
        if cond_str in ("ls", "lo", "cc"):
            k = idx - 1
            steps = 0
            while k >= 0 and steps < 8:
                steps += 1
                if is_data[k]:
                    return None
                k_raw, k_ops = instrs[k][1], instrs[k][2]
                ki = strip_width(k_raw)
                if allow_it and RE_IT.match(ki):
                    k -= 1
                    continue
                if RE_CMP.match(ki) and is_uncond(RE_CMP.match(ki).group(1)):
                    mcmp = RE_CMP_IMM.match(k_ops)
                    if mcmp and norm_reg(mcmp.group(1)) == idx_reg:
                        n_val = int(mcmp.group(2), 0)
                        max_idx = n_val if cond_str == "ls" else (n_val - 1)
                        return (k, max_idx)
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

        if is_uncond(cond_str):
            k = idx - 1
            steps = 0
            br_cond = None
            while k >= 0 and steps < 6:
                steps += 1
                if is_data[k]:
                    return None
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
                if (
                    RE_CBZ.match(ki) or RE_BX.match(ki) or RE_TB.match(ki)
                    or RE_RFE.match(ki) or RE_BL.match(ki) or RE_BLX.match(ki)
                    or RE_SVC.match(ki)
                    or idx_reg in insn_written_regs(ki, k_raw, k_ops, include_calls=True)
                ):
                    return None
                k -= 1
            if br_cond is None:
                return None
            steps2 = 0
            while k >= 0 and steps2 < 8:
                steps2 += 1
                if is_data[k]:
                    return None
                k_raw, k_ops = instrs[k][1], instrs[k][2]
                ki = strip_width(k_raw)
                if RE_CMP.match(ki) and is_uncond(RE_CMP.match(ki).group(1)):
                    mcmp = RE_CMP_IMM.match(k_ops)
                    if mcmp and norm_reg(mcmp.group(1)) == idx_reg:
                        n_val = int(mcmp.group(2), 0)
                        max_idx = n_val if br_cond == "hi" else (n_val - 1)
                        return (k, max_idx)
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

    # Pass 0a: Atomic full-span Thumb-2 tbb / tbh resolution (zero holes:
    # either 100% valid across [table_start, min_target) or Fail-Closed).
    resolved_targets = [set() for _ in range(n)]
    malformed_indirect_jt = [False] * n
    tb_table_indices = set()
    for i, (addr, ins_raw, ops, _, _, _) in enumerate(instrs):
        if is_data[i]:
            continue
        ins = strip_width(ins_raw)
        mtb = RE_TB.match(ins)
        if not mtb:
            continue
        if not (RE_TB_PC.match(ops) and sec_bytes):
            malformed_indirect_jt[i] = True
            continue
        entry_size = 2 if ins.startswith("tbh") else 1
        table_start = addr + 4
        m_tb_idx = RE_TB_PC_IDX.match(ops)
        tb_guard = None
        if m_tb_idx:
            tb_guard = find_cmp_unsigned_guard(i, norm_reg(m_tb_idx.group(1)), mtb.group(1) or "", allow_it=True)
        min_target = None
        cur_addr = table_start
        tb_targets = set()
        valid_entries = 0
        tb_ok = True
        while min_target is None or cur_addr < min_target:
            if cur_addr >= fn_end:
                tb_ok = False
                break
            if min_target is not None and cur_addr + entry_size > min_target:
                tb_ok = False
                break
            off = cur_addr - sec_vma
            if off < 0 or off + entry_size > len(sec_bytes):
                tb_ok = False
                break
            if entry_size == 1:
                val = sec_bytes[off]
            else:
                val = int.from_bytes(sec_bytes[off:off + 2], "little")
            if val == 0:
                if entry_size == 1 and min_target is not None and cur_addr == min_target - 1:
                    cur_addr += 1
                    break
                tb_ok = False
                break
            target_k = table_start + 2 * val
            if not (table_start < target_k < fn_end and target_k in addr_to_idx):
                tb_ok = False
                break
            t_idx = addr_to_idx[target_k]
            if is_data[t_idx]:
                tb_ok = False
                break
            tb_targets.add(t_idx)
            valid_entries += 1
            if min_target is None or target_k < min_target:
                min_target = target_k
            cur_addr += entry_size
        if not (tb_ok and min_target is not None and tb_targets and cur_addr == min_target):
            tb_ok = False
        if tb_ok and tb_guard is not None:
            if tb_guard[1] < 0 or valid_entries < tb_guard[1] + 1:
                tb_ok = False
        if tb_ok:
            for j in range(i + 1, n):
                ja = instrs[j][0]
                if table_start <= ja < min_target:
                    is_data[j] = True
                    tb_table_indices.add(j)
                elif ja >= min_target:
                    break
            clean_tb = {t for t in tb_targets if not is_data[t]}
            if len(clean_tb) == len(tb_targets) and clean_tb:
                resolved_targets[i] = clean_tb
            else:
                resolved_targets[i] = set()
                malformed_indirect_jt[i] = True
        else:
            resolved_targets[i] = set()
            malformed_indirect_jt[i] = True

    # Pass 0b: Direct branch / cbz / intra-function local bl resolution,
    # literal pool addresses, malformed non-positive SP post-inc PC loads,
    # Thumb-2 adr+ldr.w pc inline tables, and strictly-guarded ARM add pc, pc.
    direct_targets = [[] for _ in range(n)]
    local_bl_indices = set()
    pc_lit_addrs = set()
    add_pc_guard_windows = {}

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
        elif RE_BL.match(ins) or (RE_BLX.match(ins) and not RE_FIRST_REG.match(ops)):
            t_idx = resolve_branch_target(addr, ops, insn_size, False)
            if t_idx is not None:
                direct_targets[i].append(t_idx)
                local_bl_indices.add(i)
        elif RE_CBZ.match(ins):
            t_idx = resolve_branch_target(addr, ops, insn_size, True)
            if t_idx is not None:
                direct_targets[i].append(t_idx)
        elif is_ldr_pc_sp_post_nonpos(ins, ops):
            malformed_indirect_jt[i] = True
        elif RE_LDR32.match(ins) and RE_LDR_PC.match(ops):
            mc = re.match(r"^\(?(?:0x)?([0-9a-fA-F]+)\b", comment)
            if mc:
                lit_addr = int(mc.group(1), 16)
                pc_lit_addrs.add(lit_addr)
                if norm_reg(RE_LDR_PC.match(ops).group(1)) == "r15":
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
        elif RE_LDR32.match(ins) and RE_LDR_PC_REG_LSL2.match(ops) and i > 0 and not is_data[i - 1]:
            # Thumb-2 -O0 switch idiom: add rBase, pc, #imm ; ldr.w pc, [rBase, rIdx, lsl #2] + inline .word table
            r_base = norm_reg(RE_LDR_PC_REG_LSL2.match(ops).group(1))
            p_addr, p_raw, p_ops, p_cmt, _, p_thumb = instrs[i - 1]
            p_ins = strip_width(p_raw)
            tbl_addr = None
            if RE_ADR.match(p_ins):
                m_rd = RE_FIRST_REG.match(p_ops)
                mt_adr = re.search(r",\s*(?:0x)?([0-9a-fA-F]+)\b", p_ops)
                if m_rd and norm_reg(m_rd.group(1)) == r_base and mt_adr:
                    tbl_addr = int(mt_adr.group(1), 16)
            elif RE_ADD.match(p_ins) and RE_ALU_PC_IMM.match(p_ops):
                m_apc = RE_ALU_PC_IMM.match(p_ops)
                if norm_reg(m_apc.group(1)) == r_base:
                    imm = int(m_apc.group(2), 0)
                    pc_base = ((p_addr + 4) & ~3) if p_thumb else (p_addr + 8)
                    tbl_addr = to_u32(pc_base + imm)
            if tbl_addr is not None and tbl_addr in addr_to_idx:
                j = addr_to_idx[tbl_addr]
                tbl_set = set()
                while j < n and instrs[j][1].lower() == ".word":
                    wa = instrs[j][0]
                    wops = instrs[j][2]
                    mw = re.match(r"^(?:0x)?([0-9a-fA-F]+)\b", wops)
                    raw_w = int(mw.group(1), 16) & 0xFFFFFFFF if mw else 0
                    wrel = find_reloc(sec_reloc_map, wa, 4)
                    if wrel is not None and is_et_rel:
                        for cand in resolve_word_reloc_to_sec_addr(wrel[0], wrel[1], raw_w, sec, sym_table):
                            t_idx = is_valid_code_addr(cand)
                            if t_idx is not None:
                                tbl_set.add(t_idx)
                    elif mw:
                        t_idx = is_valid_code_addr(raw_w)
                        if t_idx is not None:
                            tbl_set.add(t_idx)
                    j += 1
                if tbl_set:
                    resolved_targets[i] |= tbl_set

    # Resolve ARM add[<cc>] pc, pc, rM[, lsl #shift] strictly requiring a
    # preceding unsigned upper-bound cmp guard and 100% hole-free b slots.
    for i, (addr, ins_raw, ops, _, insn_size, is_thumb) in enumerate(instrs):
        if is_data[i]:
            continue
        ins = strip_width(ins_raw)
        madd = RE_ADD.match(ins)
        if not madd:
            continue
        m_dst = RE_FIRST_REG.match(ops)
        if not m_dst or norm_reg(m_dst.group(1)) != "r15":
            continue
        m_apc = RE_ADD_PC_PC.match(ops)
        if is_thumb or not m_apc or madd.group(2) is not None:
            resolved_targets[i] = set()
            malformed_indirect_jt[i] = True
            continue
        idx_reg = norm_reg(m_apc.group(1))
        shift = int(m_apc.group(2), 0) if m_apc.group(2) else 0
        if shift not in (0, 1, 2, 3):
            resolved_targets[i] = set()
            malformed_indirect_jt[i] = True
            continue
        guard = find_cmp_unsigned_guard(i, idx_reg, madd.group(3) or "", allow_it=False)
        if guard is None:
            resolved_targets[i] = set()
            malformed_indirect_jt[i] = True
            continue
        cmp_idx, max_idx = guard
        if not (0 <= max_idx <= 4096):
            resolved_targets[i] = set()
            malformed_indirect_jt[i] = True
            continue
        pc_val = addr + 8
        all_ok = True
        slot_set = set()
        for k in range(max_idx + 1):
            slot_addr = pc_val + (k << shift)
            if not (fn_start <= slot_addr < fn_end and slot_addr in addr_to_idx):
                all_ok = False
                break
            s_idx = addr_to_idx[slot_addr]
            if is_data[s_idx]:
                all_ok = False
                break
            si = strip_width(instrs[s_idx][1])
            mbr = RE_BRANCH.match(si)
            if not (mbr and is_uncond(mbr.group(1))):
                all_ok = False
                break
            slot_set.add(s_idx)
        if all_ok and slot_set:
            resolved_targets[i] = slot_set
            add_pc_guard_windows[i] = (cmp_idx, i)
        else:
            resolved_targets[i] = set()
            malformed_indirect_jt[i] = True

    # Pass 0c: Collect (i) inline_jt_targets (never filtering pc_lit_addrs),
    # (ii) lr_code_targets (adr/add/sub/ldr pc-rel into lr in both .o and ELF),
    # and (iii) fn_data_code_targets (full symbol/section scan, never break on NULL).
    inline_jt_targets = set()
    for idx_w, (addr, ins_raw, ops, _, _, _) in enumerate(instrs):
        if ins_raw.lower() != ".word" or idx_w in tb_table_indices:
            continue
        rel = find_reloc(sec_reloc_map, addr, 4)
        mw = re.match(r"^(?:0x)?([0-9a-fA-F]+)\b", ops)
        raw_w = int(mw.group(1), 16) & 0xFFFFFFFF if mw else 0
        if rel is not None:
            if is_et_rel:
                for cand in resolve_word_reloc_to_sec_addr(rel[0], rel[1], raw_w, sec, sym_table):
                    t_idx = is_valid_code_addr(cand)
                    if t_idx is not None:
                        inline_jt_targets.add(t_idx)
        elif mw:
            t_idx = is_valid_code_addr(raw_w)
            if t_idx is not None:
                inline_jt_targets.add(t_idx)

    lr_code_targets = set()
    for i, (addr, ins_raw, ops, comment, insn_size, is_thumb) in enumerate(instrs):
        if is_data[i]:
            continue
        ins = strip_width(ins_raw)
        if RE_ADR.match(ins):
            m_rd = RE_FIRST_REG.match(ops)
            mt_adr = re.search(r",\s*(?:0x)?([0-9a-fA-F]+)\b", ops)
            if m_rd and norm_reg(m_rd.group(1)) == "r14" and mt_adr:
                t_idx = is_valid_code_addr(int(mt_adr.group(1), 16))
                if t_idx is not None:
                    lr_code_targets.add(t_idx)
        elif (RE_ADD.match(ins) or RE_SUB.match(ins)) and RE_ALU_PC_IMM.match(ops):
            m_apc = RE_ALU_PC_IMM.match(ops)
            if norm_reg(m_apc.group(1)) == "r14":
                imm = int(m_apc.group(2), 0)
                is_add_op = bool(RE_ADD.match(ins))
                pc_bases = [((addr + 4) & ~3), addr + 4] if is_thumb else [addr + 8]
                for pb in pc_bases:
                    cand = to_u32(pb + imm if is_add_op else pb - imm)
                    t_idx = is_valid_code_addr(cand)
                    if t_idx is not None:
                        lr_code_targets.add(t_idx)
        elif RE_LDR32.match(ins) and RE_LDR_PC.match(ops):
            if norm_reg(RE_LDR_PC.match(ops).group(1)) == "r14":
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
                                lr_code_targets.add(t_idx)
                    elif (sec, lit_addr) in literal_words:
                        t_idx = is_valid_code_addr(literal_words[(sec, lit_addr)])
                        if t_idx is not None:
                            lr_code_targets.add(t_idx)
        if "adr " in comment:
            mc_a = re.search(r"adr\s+(lr|r14),\s*(?:0x)?([0-9a-fA-F]+)\b", comment)
            if mc_a:
                t_idx = is_valid_code_addr(int(mc_a.group(2), 16))
                if t_idx is not None:
                    lr_code_targets.add(t_idx)

    fn_data_code_targets = set()
    if is_et_rel:
        # In ET_REL (.o), collect every relocation in this function body or any
        # .rodata*/.data* section whose resolved target lands in (sec, [fn_start, fn_end)).
        movw_rel_state = {}
        for i, (addr, ins_raw, ops, _, insn_size, _) in enumerate(instrs):
            rel = find_reloc(sec_reloc_map, addr, insn_size)
            if rel is None:
                continue
            rtype, sym_expr = rel
            if ins_raw.lower() == ".word":
                mw = re.match(r"^(?:0x)?([0-9a-fA-F]+)\b", ops)
                raw_w = int(mw.group(1), 16) & 0xFFFFFFFF if mw else 0
                for cand in resolve_word_reloc_to_sec_addr(rtype, sym_expr, raw_w, sec, sym_table):
                    t_idx = is_valid_code_addr(cand)
                    if t_idx is not None:
                        fn_data_code_targets.add(t_idx)
            elif "MOVW" in rtype or "MOVT" in rtype:
                ins = strip_width(ins_raw)
                mmov = RE_MOV.match(ins)
                m_mi = RE_MOV_IMM.match(ops) if mmov else None
                if mmov and m_mi:
                    rd = norm_reg(m_mi.group(1))
                    imm = int(m_mi.group(2), 0) & 0xFFFF
                    base_sym, expr_addend = parse_sym_expr(sym_expr)
                    sym_vals = [0] if base_sym == sec else [
                        sv for ss, sv in sym_table.get(base_sym, ()) if ss == sec
                    ]
                    if sym_vals:
                        if "MOVW" in rtype:
                            movw_rel_state[rd] = (base_sym, imm, sym_vals, expr_addend)
                            for sv in sym_vals:
                                t_idx = is_valid_code_addr(sv + expr_addend + imm)
                                if t_idx is not None:
                                    fn_data_code_targets.add(t_idx)
                        elif "MOVT" in rtype and rd in movw_rel_state and movw_rel_state[rd][0] == base_sym:
                            _, lo_imm, _, lo_add = movw_rel_state[rd]
                            comb = ((imm << 16) | lo_imm) + lo_add
                            for sv in sym_vals:
                                t_idx = is_valid_code_addr(sv + comb)
                                if t_idx is not None:
                                    fn_data_code_targets.add(t_idx)
        for dsec_name, dsec_vma, dsec_bytes in data_sections:
            drel_map = all_relocs.get(dsec_name)
            if not drel_map:
                continue
            for r_off, (rtype, sym_expr) in drel_map.items():
                off = r_off - dsec_vma
                if off < 0 or off + 4 > len(dsec_bytes):
                    continue
                raw_w = int.from_bytes(dsec_bytes[off:off + 4], "little")
                for cand in resolve_word_reloc_to_sec_addr(rtype, sym_expr, raw_w, sec, sym_table):
                    t_idx = is_valid_code_addr(cand)
                    if t_idx is not None:
                        fn_data_code_targets.add(t_idx)
    else:
        # In linked ELF (ET_EXEC / ET_DYN), extract candidate pointers V referenced
        # strictly by THIS function (literal pools, movw+movt, adr, add/sub pc, PIC/GOT).
        loaded_sections = [
            (svma, svma + len(sdata), sdata)
            for _, (svma, ssize, stype, sdata) in sections.items()
            if stype != "NOBITS" and ssize > 0 and len(sdata) >= 4
        ]

        def read_loaded_u32(vma_addr: int) -> int | None:
            for svma, send, sdata in loaded_sections:
                if svma <= vma_addr and vma_addr + 4 <= send:
                    off = vma_addr - svma
                    return int.from_bytes(sdata[off:off + 4], "little")
            return None

        cand_addrs = set()
        movw_lo = {}
        movt_hi = {}
        ptr_vals = {}
        base_ptr_vals = {}

        def record_ptr(reg: str, val: int) -> None:
            val = to_u32(val)
            ptr_vals[reg] = val
            base_ptr_vals[reg] = val
            cand_addrs.add(val)

        for i, (addr, ins_raw, ops, comment, insn_size, is_thumb) in enumerate(instrs):
            if is_data[i]:
                continue
            ins = strip_width(ins_raw)
            mmov = RE_MOV.match(ins)
            if mmov:
                opk = mmov.group(1)
                m_mi = RE_MOV_IMM.match(ops)
                if m_mi:
                    rd = norm_reg(m_mi.group(1))
                    imm = int(m_mi.group(2), 0) & 0xFFFF
                    if opk == "movw":
                        movw_lo[rd] = imm
                        movt_hi.pop(rd, None)
                        record_ptr(rd, imm)
                    elif opk == "movt":
                        movt_hi[rd] = imm
                        if rd in movw_lo:
                            record_ptr(rd, (imm << 16) | movw_lo[rd])
                    else:
                        movw_lo.pop(rd, None)
                        movt_hi.pop(rd, None)
                        ptr_vals.pop(rd, None)
                        base_ptr_vals.pop(rd, None)
                    continue
                m_mr = RE_MOV_REG.match(ops)
                if m_mr and opk == "mov":
                    rd, rn = norm_reg(m_mr.group(1)), norm_reg(m_mr.group(2))
                    if rn in ptr_vals:
                        record_ptr(rd, ptr_vals[rn])
                    else:
                        ptr_vals.pop(rd, None)
                        if rn in base_ptr_vals:
                            base_ptr_vals[rd] = base_ptr_vals[rn]
                        else:
                            base_ptr_vals.pop(rd, None)
                    movw_lo.pop(rd, None)
                    movt_hi.pop(rd, None)
                    continue
            if RE_ADR.match(ins):
                m_rd = RE_FIRST_REG.match(ops)
                mt_adr = re.search(r",\s*(?:0x)?([0-9a-fA-F]+)\b", ops)
                if m_rd and mt_adr:
                    record_ptr(norm_reg(m_rd.group(1)), int(mt_adr.group(1), 16))
                continue
            mldr = RE_LDR32.match(ins)
            if mldr and RE_LDR_PC.match(ops):
                rd = norm_reg(RE_LDR_PC.match(ops).group(1))
                mc = re.match(r"^\(?(?:0x)?([0-9a-fA-F]+)\b", comment)
                if mc:
                    taddr = int(mc.group(1), 16)
                    if (sec, taddr) in literal_words:
                        v = literal_words[(sec, taddr)]
                        record_ptr(rd, v)
                        continue
                ptr_vals.pop(rd, None)
                base_ptr_vals.pop(rd, None)
                continue
            if mldr and RE_LDR_BASE_IMM.match(ops):
                m_bi = RE_LDR_BASE_IMM.match(ops)
                rd = norm_reg(m_bi.group(1))
                rb = norm_reg(m_bi.group(2))
                imm = int(m_bi.group(3), 0) if m_bi.group(3) is not None else 0
                if rb in ptr_vals:
                    ea = to_u32(ptr_vals[rb] + imm)
                    cand_addrs.add(ea)
                    deref = read_loaded_u32(ea)
                    if deref is not None:
                        record_ptr(rd, deref)
                    else:
                        ptr_vals.pop(rd, None)
                        base_ptr_vals.pop(rd, None)
                    continue
                elif rb in base_ptr_vals:
                    ea = to_u32(base_ptr_vals[rb] + imm)
                    cand_addrs.add(ea)
                    ptr_vals.pop(rd, None)
                    base_ptr_vals.pop(rd, None)
                    continue
            if mldr and RE_LDR_BASE_REG.match(ops):
                m_br = RE_LDR_BASE_REG.match(ops)
                rd = norm_reg(m_br.group(1))
                rb = norm_reg(m_br.group(2))
                rm = norm_reg(m_br.group(3))
                if rb in ptr_vals and rm in ptr_vals:
                    ea = to_u32(ptr_vals[rb] + to_s32(ptr_vals[rm]))
                    cand_addrs.add(ea)
                    deref = read_loaded_u32(ea)
                    if deref is not None:
                        record_ptr(rd, deref)
                    else:
                        ptr_vals.pop(rd, None)
                        base_ptr_vals.pop(rd, None)
                    continue
            madd = RE_ADD.match(ins)
            msub = RE_SUB.match(ins)
            if madd or msub:
                m_apc = RE_ALU_PC_IMM.match(ops)
                if m_apc:
                    rd = norm_reg(m_apc.group(1))
                    imm = int(m_apc.group(2), 0)
                    pc_base = ((addr + 4) & ~3) if is_thumb else (addr + 8)
                    val = pc_base + imm if madd else pc_base - imm
                    record_ptr(rd, val)
                    continue
                if madd:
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
                        if rn in ptr_vals:
                            off_v = ptr_vals[rn]
                            if is_thumb:
                                cand_addrs.add(to_u32(((addr + 4) & ~3) + off_v))
                                record_ptr(rd, (addr + 4) + off_v)
                            else:
                                record_ptr(rd, (addr + 8) + off_v)
                            continue
                m_ai = RE_ALU_IMM.match(ops)
                if m_ai:
                    rd, rn = norm_reg(m_ai.group(1)), norm_reg(m_ai.group(2))
                    imm = int(m_ai.group(3), 0)
                    if rn in ptr_vals:
                        record_ptr(rd, ptr_vals[rn] + imm if madd else ptr_vals[rn] - imm)
                        continue
                m_ai2 = RE_MOV_IMM.match(ops)
                if m_ai2:
                    rd = norm_reg(m_ai2.group(1))
                    imm = int(m_ai2.group(2), 0)
                    if rd in ptr_vals:
                        record_ptr(rd, ptr_vals[rd] + imm if madd else ptr_vals[rd] - imm)
                        continue
                if madd:
                    m_r3 = RE_ADD_REG_3.match(ops)
                    m_r2 = RE_ADD_REG_2.match(ops)
                    if m_r3 or m_r2:
                        if m_r3:
                            rd, rn, rm = norm_reg(m_r3.group(1)), norm_reg(m_r3.group(2)), norm_reg(m_r3.group(3))
                            has_shift = ops.count(",") >= 3
                        else:
                            rd = rn = norm_reg(m_r2.group(1))
                            rm = norm_reg(m_r2.group(2))
                            has_shift = False
                        if not has_shift and rn in ptr_vals and rm in ptr_vals:
                            record_ptr(rd, ptr_vals[rn] + to_s32(ptr_vals[rm]))
                            continue
                        if rn in base_ptr_vals:
                            base_v = base_ptr_vals[rn]
                            ptr_vals.pop(rd, None)
                            base_ptr_vals[rd] = base_v
                            movw_lo.pop(rd, None)
                            movt_hi.pop(rd, None)
                            continue
                        if not has_shift and rm in base_ptr_vals:
                            base_v = base_ptr_vals[rm]
                            ptr_vals.pop(rd, None)
                            base_ptr_vals[rd] = base_v
                            movw_lo.pop(rd, None)
                            movt_hi.pop(rd, None)
                            continue
            if "adr " in comment:
                mc_a = re.search(r"adr\s+\S+,\s*(?:0x)?([0-9a-fA-F]+)\b", comment)
                if mc_a:
                    cand_addrs.add(int(mc_a.group(1), 16))
            for wr in insn_written_regs(ins, ins_raw, ops, include_calls=False):
                movw_lo.pop(wr, None)
                movt_hi.pop(wr, None)
                ptr_vals.pop(wr, None)
                base_ptr_vals.pop(wr, None)

        for lit_a in pc_lit_addrs:
            if (sec, lit_a) in literal_words:
                cand_addrs.add(literal_words[(sec, lit_a)])

        # Probe each candidate V against [fn_start, fn_end) and full symbol/section
        # ranges in .rodata*/.data*/.data.rel.ro* (NEVER break on NULL/non-code words).
        scanned_rel = set()
        scanned_abs = set()
        for v in cand_addrs:
            t_idx = is_valid_code_addr(v)
            if t_idx is not None:
                fn_data_code_targets.add(t_idx)
            for dsec_name, dsec_vma, dsec_bytes in data_sections:
                dsec_len = len(dsec_bytes)
                dsec_end = dsec_vma + dsec_len
                if not (dsec_vma <= v < dsec_end):
                    continue
                dsyms = sec_sym_ranges.get(dsec_name, ())
                sized_hits = [(sv, ss) for sv, ss, _ in dsyms if ss > 0 and sv <= v < sv + ss]
                anchor_hit = any(ss == 0 and sname.startswith(".LANCHOR") and sv == v for sv, ss, sname in dsyms)
                if sized_hits and not anchor_hit:
                    scan_start = max(dsec_vma, min(sv for sv, _ in sized_hits))
                    scan_end = min(dsec_end, max(sv + ss for sv, ss in sized_hits))
                    rel_bases = tuple(sorted({v} | {sv for sv, _ in sized_hits}))
                else:
                    scan_start = v
                    scan_end = min(dsec_end, v + 16384)
                    rel_bases = tuple(sorted({v} | {sv for sv, _ in sized_hits}))

                rel_key = (dsec_name, scan_start, scan_end, rel_bases)
                if rel_key not in scanned_rel:
                    scanned_rel.add(rel_key)
                    off_start = scan_start - dsec_vma
                    off_end = scan_end - dsec_vma
                    offsets = []
                    if off_start & 1 and off_start + 4 <= off_end:
                        offsets.append(off_start)
                    even_start = (off_start + 1) & ~1
                    offsets.extend(range(even_start, off_end - 3, 2))
                    for cur in offsets:
                        w = int.from_bytes(dsec_bytes[cur:cur + 4], "little")
                        word_vma = dsec_vma + cur
                        t_hit = is_valid_code_addr(w)
                        if t_hit is not None:
                            fn_data_code_targets.add(t_hit)
                        sw = to_s32(w)
                        for bv in rel_bases:
                            t_hit = is_valid_code_addr((bv + sw) & 0xFFFFFFFF)
                            if t_hit is not None:
                                fn_data_code_targets.add(t_hit)
                        t_hit = is_valid_code_addr((word_vma + sw) & 0xFFFFFFFF)
                        if t_hit is not None:
                            fn_data_code_targets.add(t_hit)

                # Also guard GCC -fsection-anchors where stripped .LANCHOR lands on
                # a neighboring sized symbol: scan absolute in-function pointers in
                # [v - 4096, v + 4096) without breaking on NULL/non-code words.
                if sized_hits and not anchor_hit:
                    abs_start = max(dsec_vma, v - 4096)
                    abs_end = min(dsec_end, v + 4096)
                    abs_key = (dsec_name, abs_start, abs_end)
                    if abs_key not in scanned_abs:
                        scanned_abs.add(abs_key)
                        a_off_start = (abs_start - dsec_vma + 1) & ~1
                        a_off_end = abs_end - dsec_vma
                        for cur in range(a_off_start, a_off_end - 3, 2):
                            w = int.from_bytes(dsec_bytes[cur:cur + 4], "little")
                            t_hit = is_valid_code_addr(w)
                            if t_hit is not None:
                                fn_data_code_targets.add(t_hit)
                break

    # Pass 0d: Collect all intra-function target indices & addresses, then
    # enforce single-entry dominance on add pc, pc guard windows.
    def rebuild_target_sets() -> tuple[set[int], set[int]]:
        t_indices = set()
        for idx_t in range(n):
            for t in direct_targets[idx_t]:
                t_indices.add(t)
            t_indices |= resolved_targets[idx_t]
        t_indices |= inline_jt_targets
        t_indices |= fn_data_code_targets
        t_indices |= lr_code_targets
        return t_indices, {instrs[t][0] for t in t_indices}

    all_target_indices, branch_targets = rebuild_target_sets()
    if add_pc_guard_windows:
        invalidated_add = False
        for add_i, (g_start, g_end) in add_pc_guard_windows.items():
            if any(k in all_target_indices for k in range(g_start + 1, g_end + 1)):
                resolved_targets[add_i] = set()
                malformed_indirect_jt[add_i] = True
                invalidated_add = True
        if invalidated_add:
            all_target_indices, branch_targets = rebuild_target_sets()

    # Pass 0e: Function-wide written-reg set (for cross-jump-site isolation),
    # conservative lr taint + CFG bl/blx unrestored call-return dataflow,
    # and full-function non-return indirect PC constant barrier.
    fn_written_regs = set()
    clean_fp_bases_set = set()
    for cand_fp in ("r11", "r7"):
        has_sp_init = False
        has_bad_write = False
        re_init_add = RE_FP_SP_IMM_BY_REG[cand_fp]
        re_init_sub = RE_FP_SP_ZERO_BY_REG[cand_fp]
        re_init_mov = RE_MOV_FP_SP_BY_REG[cand_fp]
        re_adj = RE_FP_ADJ_IMM_BY_REG[cand_fp]
        for i_f, (_, f_raw, f_ops, _, _, _) in enumerate(instrs):
            if is_data[i_f]:
                continue
            fi = strip_width(f_raw)
            if not insn_writes_reg(fi, f_raw, f_ops, cand_fp):
                continue
            if (
                (RE_ADD.match(fi) and is_uncond(RE_ADD.match(fi).group(3)) and re_init_add.match(f_ops))
                or (RE_SUB.match(fi) and is_uncond(RE_SUB.match(fi).group(3)) and re_init_sub.match(f_ops))
                or (RE_MOV.match(fi) and RE_MOV.match(fi).group(1) == "mov" and is_uncond(RE_MOV.match(fi).group(3)) and re_init_mov.match(f_ops))
            ):
                has_sp_init = True
                continue
            if (
                (RE_POP.match(fi) and is_uncond(RE_POP.match(fi).group(1)))
                or (RE_LDM.match(fi) and not RE_LDM_DEC.match(fi) and is_uncond(RE_LDM.match(fi).group(1)) and RE_SP_BANG.match(f_ops))
                or (RE_LDR32.match(fi) and is_uncond(RE_LDR32.match(fi).group(1)) and RE_LDR_SP_POST_POS.match(f_ops))
                or ((RE_ADD.match(fi) or RE_SUB.match(fi)) and re_adj.match(f_ops))
            ):
                continue
            has_bad_write = True
            break
        if has_sp_init and not has_bad_write:
            clean_fp_bases_set.add(cand_fp)
    clean_fp_bases = frozenset(clean_fp_bases_set)

    fn_lr_tainted = False
    for i, (addr, ins_raw, ops, _, _, _) in enumerate(instrs):
        if is_data[i]:
            continue
        ins = strip_width(ins_raw)
        fn_written_regs.update(insn_written_regs(ins, ins_raw, ops, include_calls=False))
        if insn_writes_lr_non_restore(ins, ins_raw, ops, i in local_bl_indices, clean_fp_bases):
            fn_lr_tainted = True

    lr_may_hold_data_target = False
    for i, (addr, ins_raw, ops, _, _, _) in enumerate(instrs):
        if is_data[i]:
            continue
        ins = strip_width(ins_raw)
        if not insn_writes_lr_non_restore(ins, ins_raw, ops, i in local_bl_indices, clean_fp_bases):
            continue
        if RE_BL.match(ins) or RE_BLX.match(ins):
            continue
        if RE_LDR32.match(ins) or re.match(rf"^ldr(?:s?[bh]|d|t|bt|ht)?({COND_PAT})?$", ins):
            m_b = re.search(rf"\[\s*({REG_PAT})\b", ops)
            if m_b:
                rb = norm_reg(m_b.group(1))
                if rb != "r15" and rb in fn_written_regs:
                    lr_may_hold_data_target = True
        elif RE_LDM.match(ins):
            m_fr = RE_FIRST_REG.match(ops)
            if m_fr and norm_reg(m_fr.group(1)) in fn_written_regs:
                lr_may_hold_data_target = True
        elif RE_MOV.match(ins):
            opk = RE_MOV.match(ins).group(1)
            if opk in ("movw", "movt"):
                lr_may_hold_data_target = True
            else:
                m_mr = RE_MOV_REG.match(ops)
                if m_mr and norm_reg(m_mr.group(2)) in fn_written_regs:
                    lr_may_hold_data_target = True
        elif RE_ADD.match(ins) or RE_SUB.match(ins):
            if not RE_ALU_PC_IMM.match(ops):
                src_regs = [norm_reg(r) for r in RE_GP_REG.findall(ops.split(",", 1)[1])] if "," in ops else []
                if any(sr != "r15" and sr in fn_written_regs for sr in src_regs):
                    lr_may_hold_data_target = True
        else:
            lr_may_hold_data_target = True

    # CFG path dataflow: track reachable bl/blx return points (u_call + 1)
    # reaching any instruction without an intervening unconditional lr stack restore.
    pre_succs = [[] for _ in range(n)]
    for i, (addr, ins_raw, ops, _, _, _) in enumerate(instrs):
        if is_data[i]:
            continue
        ins = strip_width(ins_raw)
        s_seen = set()
        for t in direct_targets[i]:
            if t not in s_seen:
                pre_succs[i].append(t)
                s_seen.add(t)
        for t in sorted(resolved_targets[i]):
            if t not in s_seen:
                pre_succs[i].append(t)
                s_seen.add(t)
        if RE_LDR32.match(ins) and RE_LDR_PC_INDEXED.match(ops):
            for t in sorted(inline_jt_targets):
                if t not in s_seen:
                    pre_succs[i].append(t)
                    s_seen.add(t)
        elif is_non_ret_indirect_pc_insn(ins, ins_raw, ops, False) and not resolved_targets[i] and not malformed_indirect_jt[i]:
            for t in sorted(fn_data_code_targets):
                if t not in s_seen:
                    pre_succs[i].append(t)
                    s_seen.add(t)
        uncond_stop = False
        mbr = RE_BRANCH.match(ins)
        mbx = RE_BX.match(ins)
        mtb = RE_TB.match(ins)
        mrfe = RE_RFE.match(ins)
        mpop = RE_POP.match(ins)
        mldm = RE_LDM.match(ins)
        if mbr and is_uncond(mbr.group(1)):
            uncond_stop = True
        elif mbx and is_uncond(mbx.group(2)):
            uncond_stop = True
        elif mtb and is_uncond(mtb.group(1)):
            uncond_stop = True
        elif mrfe and is_uncond(mrfe.group(1)):
            uncond_stop = True
        elif mpop and is_uncond(mpop.group(1)) and "r15" in expand_reg_list(ops):
            uncond_stop = True
        elif mldm and is_uncond(mldm.group(1)) and "r15" in expand_reg_list(ops):
            uncond_stop = True
        else:
            m_dst = RE_FIRST_REG.match(ops)
            if m_dst and norm_reg(m_dst.group(1)) == "r15" and not is_pc_write_conditional(ins):
                uncond_stop = True
        if not uncond_stop and i + 1 < n and not is_data[i + 1] and (i + 1) not in s_seen:
            pre_succs[i].append(i + 1)

    lr_call_taint_in = [set() for _ in range(n)]
    lr_q = deque()
    lr_in_q = [False] * n
    lr_visited = [False] * n

    def run_lr_taint_from(start_idx: int) -> None:
        if is_data[start_idx]:
            return
        if not lr_visited[start_idx]:
            lr_visited[start_idx] = True
            lr_q.append(start_idx)
            lr_in_q[start_idx] = True
        while lr_q:
            u = lr_q.popleft()
            lr_in_q[u] = False
            _, u_raw, u_ops, _, _, _ = instrs[u]
            ui = strip_width(u_raw)
            mbl = RE_BL.match(ui)
            mblx = RE_BLX.match(ui)
            if mbl or mblx:
                cond_c = mbl.group(1) if mbl else mblx.group(1)
                ret_pt = (u + 1) if (u + 1 < n and not is_data[u + 1]) else -1
                if is_uncond(cond_c):
                    out_t = {ret_pt}
                else:
                    out_t = lr_call_taint_in[u] | {ret_pt}
            elif is_lr_stack_restore(ui, u_raw, u_ops, clean_fp_bases):
                mp = RE_POP.match(ui)
                ml = RE_LDM.match(ui)
                mldr_lr = RE_LDR32.match(ui)
                c_str = mp.group(1) if mp else (ml.group(1) if ml else (mldr_lr.group(1) if mldr_lr else ""))
                out_t = set() if is_uncond(c_str) else set(lr_call_taint_in[u])
            else:
                out_t = lr_call_taint_in[u]
            for v in pre_succs[u]:
                if is_data[v]:
                    continue
                if not lr_visited[v]:
                    lr_visited[v] = True
                    lr_call_taint_in[v] |= out_t
                    if not lr_in_q[v]:
                        lr_q.append(v)
                        lr_in_q[v] = True
                elif not out_t.issubset(lr_call_taint_in[v]):
                    lr_call_taint_in[v] |= out_t
                    if not lr_in_q[v]:
                        lr_q.append(v)
                        lr_in_q[v] = True

    if not is_data[0]:
        run_lr_taint_from(0)
    for idx_u in range(n):
        if not is_data[idx_u] and not lr_visited[idx_u]:
            run_lr_taint_from(idx_u)

    non_ret_ind_pc = [False] * n
    is_tainted_lr_jump = [False] * n
    for i, (addr, ins_raw, ops, _, _, _) in enumerate(instrs):
        if is_data[i]:
            continue
        ins = strip_width(ins_raw)
        lr_tainted_at_i = fn_lr_tainted or bool(lr_call_taint_in[i])
        if is_non_ret_indirect_pc_insn(ins, ins_raw, ops, lr_tainted_at_i):
            non_ret_ind_pc[i] = True
            mbx = RE_BX.match(ins)
            mmov = RE_MOV.match(ins)
            if (
                (mbx and mbx.group(1) == "bx" and norm_reg(ops.strip()) == "r14")
                or (mmov and mmov.group(1) == "mov" and RE_MOV_PC_LR.match(ops))
            ):
                is_tainted_lr_jump[i] = True
                for t in lr_call_taint_in[i]:
                    if 0 <= t < n and t != i and not is_data[t]:
                        all_target_indices.add(t)
                        branch_targets.add(instrs[t][0])
    has_indirect_pc = any(non_ret_ind_pc)

    # Pass 0f: Parameterized ARM fp (r11) & Thumb/Thumb-2 r7 frame pointer
    # analysis with strict entry-block setup dominance, single- & multi-insn
    # epilogue restore, single-entry epilogue dominance, exact algebraic
    # invariant D_new == E_free, and zero-exemption full-function tamper audit.
    valid_fp_restores = {}  # idx_restore -> (D_new, idx_term)
    for fp_reg in ("r11", "r7"):
        re_fp_sp_imm = RE_FP_SP_IMM_BY_REG[fp_reg]
        re_fp_sp_zero = RE_FP_SP_ZERO_BY_REG[fp_reg]
        re_mov_fp_sp = RE_MOV_FP_SP_BY_REG[fp_reg]
        re_sp_fp_imm = RE_SP_FP_IMM_BY_REG[fp_reg]
        re_mov_sp_fp = RE_MOV_SP_FP_BY_REG[fp_reg]
        re_fp_adj_imm = RE_FP_ADJ_IMM_BY_REG[fp_reg]

        fp_setup_info = None  # (idx_setup, D_setup, S)
        d_cur = 0
        for i, (addr, ins_raw, ops, _, _, _) in enumerate(instrs):
            if is_data[i]:
                break
            if i >= 1 and i in all_target_indices:
                break
            ins = strip_width(ins_raw)
            madd_fp = RE_ADD.match(ins)
            msub_fp = RE_SUB.match(ins)
            mmov_fp = RE_MOV.match(ins)
            s_val = None
            if madd_fp and is_uncond(madd_fp.group(3)):
                m_f = re_fp_sp_imm.match(ops)
                if m_f:
                    s_val = int(m_f.group(1), 0)
            elif msub_fp and is_uncond(msub_fp.group(3)) and re_fp_sp_zero.match(ops):
                s_val = 0
            elif mmov_fp and mmov_fp.group(1) == "mov" and is_uncond(mmov_fp.group(3)) and re_mov_fp_sp.match(ops):
                s_val = 0
            if s_val is not None:
                if 0 <= s_val <= d_cur:
                    fp_setup_info = (i, d_cur, s_val)
                break

            if (
                non_ret_ind_pc[i]
                or RE_BRANCH.match(ins) or RE_CBZ.match(ins)
                or RE_BL.match(ins) or RE_BLX.match(ins) or RE_SVC.match(ins)
                or RE_BX.match(ins) or RE_TB.match(ins) or RE_RFE.match(ins)
                or insn_writes_reg(ins, ins_raw, ops, fp_reg)
                or is_ldr_pc_sp_post_ret(ins, ops)
            ):
                break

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
                if ms and is_uncond(ms.group(3)):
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
                elif ma and is_uncond(ma.group(3)):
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
        allowed_fp_write_indices = set()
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
            d_new = None
            ms = RE_SUB.match(ins)
            ma = RE_ADD.match(ins)
            mm = RE_MOV.match(ins)
            if ms and is_uncond(ms.group(3)):
                m_fp = re_sp_fp_imm.match(ops)
                if m_fp:
                    d_new = d_setup - s_setup + int(m_fp.group(1), 0)
            elif ma and is_uncond(ma.group(3)):
                m_fp = re_sp_fp_imm.match(ops)
                if m_fp and int(m_fp.group(1), 0) == 0:
                    d_new = d_setup - s_setup
            elif mm and mm.group(1) == "mov" and is_uncond(mm.group(3)) and re_mov_sp_fp.match(ops):
                # Check for paired Thumb/ARM pre-restore add/sub <fp_reg>, [<fp_reg>,] #M
                # (allowing benign scheduled return-value ops in between within same block).
                m_total = 0
                p = idx - 1
                steps_back = 0
                while p > idx_setup and steps_back < 6:
                    steps_back += 1
                    if is_data[p] or non_ret_ind_pc[p]:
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
                    if p_add and is_uncond(p_add.group(3)) and re_fp_adj_imm.match(p_ops):
                        m_total += int(re_fp_adj_imm.match(p_ops).group(1), 0)
                        fp_adj_indices.add(p)
                        idx_restore_start = p
                        p -= 1
                        continue
                    if p_sub and is_uncond(p_sub.group(3)) and re_fp_adj_imm.match(p_ops):
                        m_total -= int(re_fp_adj_imm.match(p_ops).group(1), 0)
                        fp_adj_indices.add(p)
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

            # Verify linear unconditional terminal return / external tail-call
            # sequence (idx_restore + 1 .. idx_term) with exact E_free == D_new.
            e_free = 0
            idx_term = None
            for k in range(idx + 1, min(n, idx + 17)):
                if is_data[k] or non_ret_ind_pc[k]:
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
                if madd_e and is_uncond(madd_e.group(3)):
                    m_ai = RE_ADD_SP_IMM.match(nops)
                    if m_ai:
                        e_free += int(m_ai.group(1), 0)
                        continue
                mbx_e = RE_BX.match(ni)
                if mbx_e and mbx_e.group(1) == "bx" and is_uncond(mbx_e.group(2)) and norm_reg(nops.strip()) == "r14":
                    idx_term = k
                    break
                mmov_e = RE_MOV.match(ni)
                if mmov_e and mmov_e.group(1) == "mov" and is_uncond(mmov_e.group(3)) and RE_MOV_PC_LR.match(nops):
                    idx_term = k
                    break
                mbr_e = RE_BRANCH.match(ni)
                if mbr_e and is_uncond(mbr_e.group(1)) and not direct_targets[k]:
                    idx_term = k
                    break
                break

            if idx_term is None or e_free != d_new:
                continue
            # Single-entry dominance: forbid any branch/bl/indirect target inside
            # (idx_restore_start + 1 .. idx_term).
            if any(k in all_target_indices for k in range(idx_restore_start + 1, idx_term + 1)):
                continue
            cand_restores[idx] = (d_new, idx_term)
            allowed_fp_write_indices.update(fp_adj_indices)
            for w_i in range(idx + 1, idx_term + 1):
                allowed_fp_write_indices.add(w_i)

        if not cand_restores:
            continue

        # Zero-exemption FP tamper scan across the entire function:
        # only idx_setup, paired pre-restore add/sub <fp_reg>, and verified
        # terminal epilogue windows may write fp_reg.
        fp_clobbered = False
        for j in range(n):
            if is_data[j] or j == idx_setup or j in allowed_fp_write_indices:
                continue
            ji = strip_width(instrs[j][1])
            if insn_writes_reg(ji, instrs[j][1], instrs[j][2], fp_reg):
                fp_clobbered = True
                break
        if not fp_clobbered:
            valid_fp_restores.update(cand_restores)

    # Pass 1: Instruction-level stack effect & dynamic SP audit.
    alloc_bytes = [0] * n
    free_bytes = [0] * n
    fp_restore_depth = [None] * n
    is_uncond_term = [False] * n
    is_indirect_pc = [False] * n
    is_call = [False] * n

    reg_vals = {}
    prev_uncond_jump = False

    for idx, (addr, ins_raw, ops, comment, insn_size, _) in enumerate(instrs):
        if addr in branch_targets or prev_uncond_jump or has_indirect_pc:
            reg_vals.clear()
            prev_uncond_jump = False

        ins = strip_width(ins_raw)

        # 0. Embedded data / jump-table directives (.word/.short/.byte/tbb/tbh table)
        if is_data[idx]:
            is_uncond_term[idx] = True
            reg_vals.clear()
            prev_uncond_jump = True
            continue

        # 1. Unified pre-indexed [sp, ...]! and post-indexed [sp], ... audit
        #    using positive whitelist is_mem_unconditional(ins) for frees.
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
                if non_ret_ind_pc[idx]:
                    is_indirect_pc[idx] = True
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

        # 4. Calls & syscalls: clobber caller-saved r0-r3, r12 (ip), r14 (lr)
        if RE_BL.match(ins) or RE_BLX.match(ins) or RE_SVC.match(ins):
            is_call[idx] = True
            for r in CALL_CLOBBER:
                reg_vals.pop(r, None)
            continue

        # 5. Branches, table branches & pure read-only / no-dest whitelist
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
            if is_uncond(mbx.group(2)):
                is_uncond_term[idx] = True
                prev_uncond_jump = True
            if non_ret_ind_pc[idx]:
                is_indirect_pc[idx] = True
            continue
        mtb = RE_TB.match(ins)
        if mtb:
            reg_vals.clear()
            is_indirect_pc[idx] = True
            if is_uncond(mtb.group(1)):
                is_uncond_term[idx] = True
                prev_uncond_jump = True
            continue
        mrfe = RE_RFE.match(ins)
        if mrfe:
            reg_vals.clear()
            is_indirect_pc[idx] = True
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

        # 7. Any instruction writing directly to sp (r13) or pc (r15)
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
                    if is_uncond(msub.group(3)):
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
                    if is_uncond(madd.group(3)):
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
                        elif sval > 0 and is_uncond(madd.group(3)):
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
                and is_uncond(mmov.group(3))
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
                continue
            uncond_pc = not is_pc_write_conditional(ins)
            if uncond_pc:
                is_uncond_term[idx] = True
                prev_uncond_jump = True
            if non_ret_ind_pc[idx]:
                is_indirect_pc[idx] = True
            continue

        # 8. Pure-constant construction whitelist (unconditional, non-relocated,
        #    and strictly disabled across the entire function when has_indirect_pc).
        if not has_indirect_pc and not has_reloc(sec_relocs, addr, insn_size):
            mmov = RE_MOV.match(ins)
            if mmov and is_uncond(mmov.group(3)):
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
            if mmvn and is_uncond(mmvn.group(2)):
                m_mi = RE_MOV_IMM.match(ops)
                if m_mi:
                    rd = norm_reg(m_mi.group(1))
                    reg_vals[rd] = to_u32(~int(m_mi.group(2), 0))
                    continue

            morr = RE_ORR.match(ins)
            madd = RE_ADD.match(ins)
            msub = RE_SUB.match(ins)
            if (morr and is_uncond(morr.group(2))) or (madd and is_uncond(madd.group(3))) or (msub and is_uncond(msub.group(3))):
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

        if RE_LDRD_EXD.match(ins_raw.lower()):
            if pre_regs:
                r0 = pre_regs[0]
                if r0.startswith("r") and r0[1:].isdigit():
                    rnum = int(r0[1:])
                    if rnum % 2 == 0 and rnum + 1 <= 15:
                        pair_reg = f"r{rnum + 1}"
                        if pair_reg not in pre_regs:
                            pre_regs.append(pair_reg)
            if "r13" in pre_regs:
                raise SystemExit(
                    f"ERROR: Dynamic stack pointer write in {fn_id}: {ins_raw} {ops}"
                )
            if "r15" in pre_regs:
                reg_vals.clear()
                is_indirect_pc[idx] = True
                if is_mem_unconditional(ins):
                    is_uncond_term[idx] = True
                    prev_uncond_jump = True
        elif RE_TWO_DST.match(ins):
            if "r13" in pre_regs[:2]:
                raise SystemExit(
                    f"ERROR: Dynamic stack pointer write in {fn_id}: {ins_raw} {ops}"
                )
            if "r15" in pre_regs[:2]:
                reg_vals.clear()
                is_indirect_pc[idx] = True
                m2 = RE_TWO_DST.match(ins)
                if is_uncond(m2.group(2)):
                    is_uncond_term[idx] = True
                    prev_uncond_jump = True
        elif RE_MRRC.match(ins):
            if "r13" in pre_regs:
                raise SystemExit(
                    f"ERROR: Dynamic stack pointer write in {fn_id}: {ins_raw} {ops}"
                )
            if "r15" in pre_regs:
                reg_vals.clear()
                is_indirect_pc[idx] = True
                mmr = RE_MRRC.match(ins)
                if is_uncond(mmr.group(1)):
                    is_uncond_term[idx] = True
                    prev_uncond_jump = True
        elif RE_MRC.match(ins) or RE_VMRS.match(ins):
            if "r13" in pre_regs[:1]:
                raise SystemExit(
                    f"ERROR: Dynamic stack pointer write in {fn_id}: {ins_raw} {ops}"
                )
            if "r15" in pre_regs[:1]:
                reg_vals.clear()
                is_indirect_pc[idx] = True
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
                is_indirect_pc[idx] = True
                is_uncond_term[idx] = True
                prev_uncond_jump = True

        for r in pre_regs:
            reg_vals.pop(r, None)

        for r in RE_WB_PRE.findall(ops):
            reg_vals.pop(norm_reg(r), None)
        for r in RE_WB_POST.findall(ops):
            reg_vals.pop(norm_reg(r), None)

    # Pass 2: Full intra-function CFG construction (unconditional edges for
    # all resolved indirect targets regardless of visit order) + Worklist
    # max stack-depth propagation, positive-weight cycle detection, and
    # Fail-Closed guard on unresolved indirect PC with active non-zero frame.
    ind_targets = [set() for _ in range(n)]
    succs = [[] for _ in range(n)]
    for i in range(n):
        if is_data[i]:
            continue
        seen_s = set()
        for t in direct_targets[i]:
            if t not in seen_s:
                succs[i].append(t)
                seen_s.add(t)
        if is_indirect_pc[i]:
            ins_i = strip_width(instrs[i][1])
            ops_i = instrs[i][2]
            if malformed_indirect_jt[i]:
                t_set = set()
            elif RE_TB.match(ins_i) or (RE_ADD.match(ins_i) and RE_ADD_PC_PC.match(ops_i)):
                t_set = resolved_targets[i]
            elif RE_LDR32.match(ins_i) and RE_LDR_PC_INDEXED.match(ops_i):
                t_set = inline_jt_targets
            elif RE_LDR32.match(ins_i) and RE_LDR_PC.match(ops_i):
                t_set = resolved_targets[i]
            elif is_ldr_pc_sp_post_nonpos(ins_i, ops_i):
                t_set = set()
            elif resolved_targets[i]:
                t_set = resolved_targets[i]
            elif is_tainted_lr_jump[i]:
                t_set = set(lr_code_targets) | {
                    t for t in lr_call_taint_in[i] if 0 <= t < n and t != i and not is_data[t]
                }
                if lr_may_hold_data_target:
                    t_set |= fn_data_code_targets
            else:
                param_reg = None
                mbx_i = RE_BX.match(ins_i)
                mmov_i = RE_MOV.match(ins_i)
                mldr_i = RE_LDR32.match(ins_i)
                mldm_i = RE_LDM.match(ins_i)
                if mbx_i:
                    param_reg = norm_reg(ops_i.strip())
                elif mmov_i and mmov_i.group(1) == "mov" and RE_MOV_PC_REG.match(ops_i):
                    param_reg = norm_reg(RE_MOV_PC_REG.match(ops_i).group(1))
                elif mldr_i and RE_LDR_PC_MEM_BASE.match(ops_i):
                    param_reg = norm_reg(RE_LDR_PC_MEM_BASE.match(ops_i).group(1))
                elif mldm_i:
                    m_fr_i = RE_FIRST_REG.match(ops_i)
                    if m_fr_i:
                        param_reg = norm_reg(m_fr_i.group(1))
                if param_reg is not None:
                    if (param_reg != "r14" and param_reg not in fn_written_regs) or (
                        param_reg == "r13" and alloc_bytes[i] > 0
                    ):
                        t_set = set()
                    else:
                        t_set = fn_data_code_targets
                else:
                    t_set = set()
            ind_targets[i] = t_set
            for t in sorted(t_set):
                if t == i and alloc_bytes[i] == 0 and free_bytes[i] == 0:
                    continue
                if t not in seen_s:
                    succs[i].append(t)
                    seen_s.add(t)
        if not is_uncond_term[i] and i + 1 < n and not is_data[i + 1]:
            if (i + 1) not in seen_s:
                succs[i].append(i + 1)

    entry_prologue_depth = 0
    for i in range(n):
        if (
            is_data[i]
            or free_bytes[i] > 0
            or fp_restore_depth[i] is not None
            or is_call[i]
            or is_indirect_pc[i]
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
            if malformed_indirect_jt[u] and not canonical_plt0:
                raise SystemExit(
                    f"ERROR: Malformed or unguarded indirect jump table in {fn_id} "
                    f"at 0x{instrs[u][0]:x} ({instrs[u][1]} {instrs[u][2]})"
                )
            d_out = out_depth_at(u)
            if is_indirect_pc[u] and not ind_targets[u] and not canonical_plt0:
                if d_out > 0 or alloc_bytes[u] > 0:
                    raise SystemExit(
                        f"ERROR: Unresolved indirect PC jump with active non-zero stack frame "
                        f"({d_out}B) in {fn_id} at 0x{instrs[u][0]:x} ({instrs[u][1]} {instrs[u][2]})"
                    )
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

    # Sweep any remaining isolated/unvisited code components so dead/cold blocks
    # cannot hide >=4096B frames or back-edges into unresolved indirect jumps.
    while True:
        unvisited = [i for i in range(n) if not is_data[i] and depth_in[i] < 0]
        if not unvisited:
            break
        unvisited_set = set(unvisited)
        unresolved_ind = [
            u for u in range(n)
            if is_indirect_pc[u] and not ind_targets[u] and not canonical_plt0 and depth_in[u] >= 0
        ]
        seed_depth = entry_prologue_depth
        if unresolved_ind:
            seed_depth = max(seed_depth, max(out_depth_at(u) for u in unresolved_ind))
        entries = [
            i for i in unvisited
            if (i - 1) not in unvisited_set
            or i not in succs[i - 1]
            or i in inline_jt_targets
            or i in fn_data_code_targets
            or i in lr_code_targets
        ]
        if not entries:
            entries = [unvisited[0]]
        if unresolved_ind:
            for u in unresolved_ind:
                s_set = set(succs[u])
                for e in entries:
                    if e != u and e not in s_set:
                        succs[u].append(e)
                        s_set.add(e)
        run_worklist([(e, seed_depth) for e in entries])

    return max_peak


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
    sym_table, sec_sym_ranges = load_symbols(unstripped)
    all_relocs = load_all_relocs(unstripped)
    data_sections = [
        (sname, svma, sdata)
        for sname, (svma, ssize, stype, sdata) in sections.items()
        if stype != "NOBITS" and ssize > 0 and (
            sname == ".rodata" or sname.startswith(".rodata.")
            or sname == ".data" or sname.startswith(".data.")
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

    # Exclude any .word literal-pool entry overlapping a relocation in its section (R4-F3).
    literal_words = {}
    for (sec, addr), val in raw_literal_words.items():
        sec_rmap = all_relocs.get(sec)
        if sec_rmap and any((addr + off) in sec_rmap for off in range(4)):
            continue
        literal_words[(sec, addr)] = val

    # Analyze every unique (section, fn_addr, fn_name) instance without overwriting (R4-F1).
    results = []
    frames = {}
    for sec, fn_addr, fn, instrs in funcs:
        sec_rmap = all_relocs.get(sec, {})
        sz = analyze_function(
            label, fn, sec, fn_addr, instrs, literal_words, sec_rmap,
            all_relocs, sym_table, sec_sym_ranges, sections, data_sections, is_et_rel,
        )
        key = (sec, fn_addr, fn)
        frames[key] = sz
        results.append((sec, fn_addr, fn, sz))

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


total_instances = 0
for spec in sys.argv[3:]:
    total_instances += scan_binary(spec)
print(f"==> [gate] stack frames total: {total_instances} func instances scanned across {len(sys.argv) - 3} targets (0 offenders)")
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
