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
    # Scans entire function bodies with conservative whitelist invalidation,
    # ldrd/ldrexd implicit pair clobber, unified pre/post-indexed [sp] writeback
    # auditing, full stm*/vstm*/srs* sp! decrement accounting, call-clobber,
    # pc-write & embedded jump-table data invalidation, basic-block merge
    # invalidation, shifted/dynamic sub/add sp rejection, and signed literal-pool
    # tracking.
    python3 - "$OBJDUMP" "$READELF" \
        "$SDK_ROUTER/rc/bt10-diag:$R/usr/sbin/bt10-diag" \
        "$SDK_ROUTER/rc/bt10-bhd:$R/usr/sbin/bt10-bhd" \
        "$SDK_ROUTER/rc/bt10-probe:$R/usr/sbin/bt10-probe" \
        "$SDK_ROUTER/rc/smarthaul.o:OBJECT:$SDK_ROUTER/rc/rc:$R/sbin/rc" <<'PYEOF'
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
REG_PAT = r"(?:r1[0-5]|r[0-9]|sl|fp|ip|sp|lr|pc)"
NON_SP_REG_PAT = r"(?:r1[0-2]|r14|r[0-9]|sl|fp|ip|lr)"
POS_IMM_PAT = r"#\+?(0x[0-9a-fA-F]+|\d+)"
NEG_IMM_PAT = r"#-(0x[0-9a-fA-F]+|\d+)"
ANY_IMM_PAT = r"#([+-]?(?:0x[0-9a-fA-F]+|\d+))"

RE_GP_REG = re.compile(rf"\b({REG_PAT})\b")
RE_BRANCH = re.compile(rf"^b({COND_PAT})?$")
RE_BL = re.compile(rf"^bl({COND_PAT})?$")
RE_BLX = re.compile(rf"^blx({COND_PAT})?$")
RE_BX = re.compile(rf"^bxj?({COND_PAT})?$")
RE_CBZ = re.compile(r"^cbn?z$")
RE_TB = re.compile(r"^tb[bh]$")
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
RE_MOV = re.compile(rf"^(movw|movt|mov)(s)?({COND_PAT})?$")
RE_MVN = re.compile(rf"^mvn(s)?({COND_PAT})?$")
RE_ORR = re.compile(rf"^orr(s)?({COND_PAT})?$")
RE_LDR32 = re.compile(rf"^ldr({COND_PAT})?$")
RE_LDRD_EXD = re.compile(rf"^(?:ldrd|ldrexd)(?:{COND_PAT})?(?:\.[wn])?$")
RE_TWO_DST = re.compile(rf"^(?:smull|umull|smlal|umlal|umaal)(s)?({COND_PAT})?$")
RE_MRRC = re.compile(rf"^mrrc2?({COND_PAT})?$")
RE_MRC = re.compile(rf"^mrc2?({COND_PAT})?$")
RE_VMOV = re.compile(rf"^vmov(?:{COND_PAT})?(?:\.[a-z0-9]+)*$")
RE_NO_WRITE = re.compile(
    rf"^(?:cmp|cmn|tst|teq|nop|dmb|dsb|isb|pld|pldw|pli|bkpt|udf|yield|wfe|wfi|sev|it[te]{{0,3}})({COND_PAT})?$"
)
RE_SVC = re.compile(rf"^(?:svc|swi)({COND_PAT})?$")
RE_STORE = re.compile(
    rf"^(?:str(?:d|b|h|t|bt|ht)?|stm(?:ia|ib|da|db|fd|fa|ed|ea)?)(?:{COND_PAT})?$"
    rf"|^(?:vstr|vstm(?:ia|ib|da|db|fd|fa|ed|ea)?)(?:{COND_PAT})?(?:\.(?:32|64))?$"
)

RE_SP_BANG = re.compile(r"^(?:sp|r13)!(?:\s*,|$)")
RE_SP_PRE_WB = re.compile(r"\[\s*(?:sp|r13)\s*,\s*([^\]]+)\]!")
RE_SP_POST_WB = re.compile(r"\[\s*(?:sp|r13)\s*\]\s*,\s*(.+)$")
RE_PURE_IMM = re.compile(r"^#([+-]?(?:0x[0-9a-fA-F]+|\d+))$")

RE_SUB_SP_IMM = re.compile(rf"^(?:sp|r13),\s*(?:(?:sp|r13),\s*)?{POS_IMM_PAT}$")
RE_SUB_SP_NEG_IMM = re.compile(rf"^(?:sp|r13),\s*(?:(?:sp|r13),\s*)?{NEG_IMM_PAT}$")
RE_SUB_SP_REG = re.compile(rf"^(?:sp|r13),\s*(?:(?:sp|r13),\s*)?({NON_SP_REG_PAT})$")
RE_SP_FP_IMM = re.compile(rf"^(?:sp|r13),\s*(?:fp|r11),\s*{POS_IMM_PAT}$")
RE_ADD_SP_IMM = re.compile(rf"^(?:sp|r13),\s*(?:(?:sp|r13),\s*)?{POS_IMM_PAT}$")
RE_ADD_SP_NEG_IMM = re.compile(rf"^(?:sp|r13),\s*(?:(?:sp|r13),\s*)?{NEG_IMM_PAT}$")
RE_ADD_SP_REG = re.compile(rf"^(?:sp|r13),\s*(?:(?:sp|r13),\s*)?({NON_SP_REG_PAT})$")
RE_MOV_SP_FP = re.compile(r"^(?:sp|r13),\s*(?:fp|r11)$")

RE_MOV_IMM = re.compile(rf"^({REG_PAT}),\s*{ANY_IMM_PAT}$")
RE_ALU_IMM = re.compile(rf"^({REG_PAT}),\s*({REG_PAT}),\s*{ANY_IMM_PAT}$")
RE_LDR_PC = re.compile(rf"^({REG_PAT}),\s*\[pc(?:,\s*{ANY_IMM_PAT})?\]$")
RE_FIRST_REG = re.compile(rf"^({REG_PAT})(?:!)?(?:\s*,|$)")
RE_WB_PRE = re.compile(rf"\[({REG_PAT})\s*,[^\]]+\]!")
RE_WB_POST = re.compile(rf"\[({REG_PAT})\]\s*,")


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


def section_bytes(elf_path: str, sec_name: str) -> bytes:
    out = subprocess.check_output([readelf, "-S", "-W", elf_path], text=True)
    for line in out.splitlines():
        if "]" not in line:
            continue
        cols = line.split("]", 1)[1].split()
        if len(cols) >= 6 and cols[0] == sec_name:
            off = int(cols[3], 16)
            size = int(cols[4], 16)
            with open(elf_path, "rb") as f:
                f.seek(off)
                return f.read(size)
    raise RuntimeError(f"Section {sec_name} not found in {elf_path}")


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


def is_fp_epilogue(instrs: list, idx: int) -> bool:
    for k in range(idx + 1, min(len(instrs), idx + 5)):
        _, nins, nops, _ = instrs[k]
        ni = strip_width(nins)
        if RE_VPOP.match(ni) or (RE_VLDM.match(ni) and not RE_VLDM_DEC.match(ni)) or ni.startswith("nop"):
            continue
        if RE_POP.match(ni) or (RE_LDM.match(ni) and not RE_LDM_DEC.match(ni) and re.match(r"^(?:sp|r13)!?,\s*\{", nops)):
            regs = set(expand_reg_list(nops))
            if regs & {"r15", "r14", "r11"}:
                return True
        return False
    return False


def analyze_function(label: str, fn: str, sec: str, instrs: list, literal_words: dict) -> int:
    branch_targets = set()
    pc_lit_addrs = set()
    instr_addrs = set()
    for addr, ins_raw, ops, comment in instrs:
        ins = strip_width(ins_raw)
        if not ins.startswith("."):
            instr_addrs.add(addr)
        if RE_BRANCH.match(ins):
            mt = re.match(r"^([0-9a-fA-F]+)\b", ops)
            if mt:
                branch_targets.add(int(mt.group(1), 16))
        elif RE_CBZ.match(ins):
            mt = re.search(r",\s*([0-9a-fA-F]+)\b", ops)
            if mt:
                branch_targets.add(int(mt.group(1), 16))
        elif RE_LDR32.match(ins) and RE_LDR_PC.match(ops):
            mc = re.match(r"^\(?(?:0x)?([0-9a-fA-F]+)\b", comment)
            if mc:
                pc_lit_addrs.add(int(mc.group(1), 16))

    # Treat non-literal-pool embedded .word targets pointing to instructions
    # inside this function (e.g., switch jump tables) as control-flow merge points.
    for addr, ins_raw, ops, _ in instrs:
        if ins_raw.lower() == ".word" and addr not in pc_lit_addrs:
            mw = re.match(r"^(?:0x)?([0-9a-fA-F]+)\b", ops)
            if mw:
                val = int(mw.group(1), 16) & 0xFFFFFFFF
                if val in instr_addrs:
                    branch_targets.add(val)
                if (val & ~1) in instr_addrs:
                    branch_targets.add(val & ~1)

    total_push = 0
    total_alloc = 0
    reg_vals = {}
    prev_uncond_jump = False

    for idx, (addr, ins_raw, ops, comment) in enumerate(instrs):
        if addr in branch_targets or prev_uncond_jump:
            reg_vals.clear()
            prev_uncond_jump = False

        ins = strip_width(ins_raw)

        # 0. Embedded data / jump-table directives (.word/.short/.byte/etc.)
        if ins.startswith("."):
            reg_vals.clear()
            prev_uncond_jump = True
            continue

        # 1. Unified pre-indexed [sp, ...]! and post-indexed [sp], ... audit
        #    across ALL memory-access instructions (str*/ldr*/vstr*/vldr*/etc.).
        m_sp_pre = RE_SP_PRE_WB.search(ops)
        if m_sp_pre:
            off_str = m_sp_pre.group(1).strip()
            m_imm = RE_PURE_IMM.match(off_str)
            if not m_imm:
                raise SystemExit(
                    f"ERROR: Dynamic stack writeback in {label}:{fn}: {ins_raw} {ops}"
                )
            off_val = int(m_imm.group(1), 0)
            if off_val < 0:
                total_alloc += -off_val
        m_sp_post = RE_SP_POST_WB.search(ops)
        if m_sp_post:
            off_str = m_sp_post.group(1).strip()
            m_imm = RE_PURE_IMM.match(off_str)
            if not m_imm:
                raise SystemExit(
                    f"ERROR: Dynamic stack writeback in {label}:{fn}: {ins_raw} {ops}"
                )
            off_val = int(m_imm.group(1), 0)
            if off_val < 0:
                total_alloc += -off_val

        # 2. Stack push / store-multiple / srs to sp!
        if RE_PUSH.match(ins) or RE_VPUSH.match(ins):
            total_push += count_reg_bytes(ins, ops)
            continue
        has_sp_bang = bool(RE_SP_BANG.match(ops))
        if has_sp_bang:
            if RE_STM_DEC.match(ins) or RE_VSTM_DEC.match(ins):
                total_push += count_reg_bytes(ins, ops)
                continue
            if RE_SRS_DEC.match(ins):
                total_push += 8
                continue
            if RE_STM_INC.match(ins) or RE_VSTM_INC.match(ins) or RE_SRS_INC.match(ins):
                continue

        # 3. Stack pop / load-multiple (any base)
        mpop = RE_POP.match(ins)
        mldm = RE_LDM.match(ins)
        if mpop or mldm:
            if mldm and has_sp_bang and RE_LDM_DEC.match(ins):
                total_push += count_reg_bytes(ins, ops)
            regs = expand_reg_list(ops)
            if "r13" in regs:
                raise SystemExit(
                    f"ERROR: Dynamic stack pointer load in {label}:{fn}: {ins_raw} {ops}"
                )
            for r in regs:
                reg_vals.pop(r, None)
            if mldm and "!" in ops.split(",", 1)[0]:
                mfr = RE_FIRST_REG.match(ops)
                if mfr:
                    reg_vals.pop(norm_reg(mfr.group(1)), None)
            if "r15" in regs:
                reg_vals.clear()
                prev_uncond_jump = True
            continue
        if RE_VPOP.match(ins) or RE_VLDM.match(ins):
            if has_sp_bang and RE_VLDM_DEC.match(ins):
                total_push += count_reg_bytes(ins, ops)
            if "!" in ops.split(",", 1)[0]:
                mfr = RE_FIRST_REG.match(ops)
                if mfr:
                    reg_vals.pop(norm_reg(mfr.group(1)), None)
            continue
        if has_sp_bang:
            raise SystemExit(
                f"ERROR: Unsupported stack writeback in {label}:{fn}: {ins_raw} {ops}"
            )

        # 4. Calls & syscalls: clobber caller-saved r0-r3, r12 (ip), r14 (lr)
        if RE_BL.match(ins) or RE_BLX.match(ins) or RE_SVC.match(ins):
            for r in CALL_CLOBBER:
                reg_vals.pop(r, None)
            continue

        # 5. Branches, table branches & pure read-only / no-dest whitelist
        mbr = RE_BRANCH.match(ins)
        if mbr:
            if is_uncond(mbr.group(1)):
                reg_vals.clear()
                prev_uncond_jump = True
            continue
        if RE_BX.match(ins) or RE_TB.match(ins) or RE_RFE.match(ins):
            reg_vals.clear()
            prev_uncond_jump = True
            continue
        if RE_CBZ.match(ins) or RE_NO_WRITE.match(ins):
            continue

        # 6. Pure stores (sp writebacks already audited in step 1 & 2; only
        #    invalidate non-sp base register writeback here).
        if RE_STORE.match(ins):
            for mwb in (RE_WB_PRE.search(ops), RE_WB_POST.search(ops)):
                if mwb:
                    reg_vals.pop(norm_reg(mwb.group(1)), None)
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
                    total_alloc += int(m_imm.group(1), 0)
                    continue
                if RE_SUB_SP_NEG_IMM.match(ops):
                    continue
                m_reg = RE_SUB_SP_REG.match(ops)
                if m_reg:
                    rsrc = norm_reg(m_reg.group(1))
                    if rsrc in reg_vals and to_s32(reg_vals[rsrc]) > 0:
                        total_alloc += to_s32(reg_vals[rsrc])
                        continue
                    raise SystemExit(
                        f"ERROR: Dynamic stack allocation (VLA/alloca) in {label}:{fn}: {ins_raw} {ops}"
                    )
                if RE_SP_FP_IMM.match(ops) and is_fp_epilogue(instrs, idx):
                    continue
                raise SystemExit(
                    f"ERROR: Dynamic stack allocation in {label}:{fn}: {ins_raw} {ops}"
                )

            madd = RE_ADD.match(ins)
            if madd:
                if RE_ADD_SP_IMM.match(ops):
                    continue
                m_neg = RE_ADD_SP_NEG_IMM.match(ops)
                if m_neg:
                    total_alloc += int(m_neg.group(1), 0)
                    continue
                m_reg = RE_ADD_SP_REG.match(ops)
                if m_reg:
                    rsrc = norm_reg(m_reg.group(1))
                    if rsrc in reg_vals:
                        sval = to_s32(reg_vals[rsrc])
                        if sval < 0:
                            total_alloc += -sval
                        continue
                    raise SystemExit(
                        f"ERROR: Dynamic stack adjustment in {label}:{fn}: {ins_raw} {ops}"
                    )
                if RE_SP_FP_IMM.match(ops) and is_fp_epilogue(instrs, idx):
                    continue
                raise SystemExit(
                    f"ERROR: Dynamic stack adjustment in {label}:{fn}: {ins_raw} {ops}"
                )

            mmov = RE_MOV.match(ins)
            if mmov and mmov.group(1) == "mov" and RE_MOV_SP_FP.match(ops) and is_fp_epilogue(instrs, idx):
                continue

            raise SystemExit(
                f"ERROR: Dynamic stack pointer modification in {label}:{fn}: {ins_raw} {ops}"
            )

        if dst_reg == "r15":
            reg_vals.clear()
            prev_uncond_jump = True
            continue

        # 8. Pure-constant construction whitelist (unconditional only)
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

        # 9. Conservative whitelist invalidation catch-all:
        #    Clear every GP register appearing before '[' (plus implicit r(2k+1)
        #    for binutils 2.36 single-operand ldrd/ldrexd shorthand and any
        #    non-sp base writeback register).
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
                    f"ERROR: Dynamic stack pointer write in {label}:{fn}: {ins_raw} {ops}"
                )
            if "r15" in pre_regs:
                reg_vals.clear()
                prev_uncond_jump = True
        elif RE_TWO_DST.match(ins):
            if "r13" in pre_regs[:2]:
                raise SystemExit(
                    f"ERROR: Dynamic stack pointer write in {label}:{fn}: {ins_raw} {ops}"
                )
            if "r15" in pre_regs[:2]:
                reg_vals.clear()
                prev_uncond_jump = True
        elif RE_MRRC.match(ins):
            if "r13" in pre_regs:
                raise SystemExit(
                    f"ERROR: Dynamic stack pointer write in {label}:{fn}: {ins_raw} {ops}"
                )
            if "r15" in pre_regs:
                reg_vals.clear()
                prev_uncond_jump = True
        elif RE_MRC.match(ins):
            if "r13" in pre_regs[:1]:
                raise SystemExit(
                    f"ERROR: Dynamic stack pointer write in {label}:{fn}: {ins_raw} {ops}"
                )
        elif RE_VMOV.match(ins) and m_dst:
            if "r13" in pre_regs:
                raise SystemExit(
                    f"ERROR: Dynamic stack pointer write in {label}:{fn}: {ins_raw} {ops}"
                )
            if "r15" in pre_regs:
                reg_vals.clear()
                prev_uncond_jump = True

        for r in pre_regs:
            reg_vals.pop(r, None)

        for mwb in (RE_WB_PRE.search(ops), RE_WB_POST.search(ops)):
            if mwb:
                reg_vals.pop(norm_reg(mwb.group(1)), None)

    return total_push + total_alloc


def scan_binary(spec: str) -> None:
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

    out = subprocess.check_output([objdump, "-d", unstripped], text=True)
    cur_sec = ".text"
    cur_fn = None
    funcs = []
    cur_instrs = []
    literal_words = {}

    for line in out.splitlines():
        msec = re.match(r"^Disassembly of section ([^:]+):$", line)
        if msec:
            if cur_fn is not None:
                funcs.append((cur_sec, cur_fn, cur_instrs))
                cur_fn = None
                cur_instrs = []
            cur_sec = msec.group(1)
            continue
        mfn = re.match(r"^[0-9a-f]+ <([^>]+)>:$", line)
        if mfn:
            if cur_fn is not None:
                funcs.append((cur_sec, cur_fn, cur_instrs))
            cur_fn = mfn.group(1)
            cur_instrs = []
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
        ins = parts[2].strip()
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
                    literal_words[(cur_sec, addr)] = val
            cur_instrs.append((addr, ins, ops, comment))
            continue
        if ins.startswith("."):
            cur_instrs.append((addr, ins, ops, comment))
            continue
        cur_instrs.append((addr, ins, ops, comment))

    if cur_fn is not None:
        funcs.append((cur_sec, cur_fn, cur_instrs))

    frames = {}
    for sec, fn, instrs in funcs:
        frames[fn] = analyze_function(label, fn, sec, instrs, literal_words)

    if not frames:
        raise SystemExit(f"ERROR: No functions found in {label}")
    if len(parts_spec) >= 2 and parts_spec[1] == "OBJECT" and unstripped.endswith("smarthaul.o"):
        for req_fn in ("sh_receive", "smarthaul_main"):
            if req_fn not in frames:
                raise SystemExit(f"ERROR: Expected symbol '{req_fn}' missing from {label}")
        print(f"==> [gate] smarthaul.o verified ({len(frames)} funcs, sh_receive={frames['sh_receive']}B)")

    top5 = sorted(frames.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
    summary = ", ".join(f"{name}={sz}B" for name, sz in top5)
    print(f"==> [gate] stack frames {label} (limit < {MAX_STACK_BYTES}B, {len(frames)} funcs): {summary}")
    offenders = [(k, v) for k, v in frames.items() if v >= MAX_STACK_BYTES]
    if offenders:
        offenders.sort(key=lambda kv: -kv[1])
        detail = ", ".join(f"{k}={v}B" for k, v in offenders[:10])
        raise SystemExit(
            f"ERROR: Stack frame gate FAILED for {label} (limit < {MAX_STACK_BYTES}B): {detail}"
        )


for spec in sys.argv[3:]:
    scan_binary(spec)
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
