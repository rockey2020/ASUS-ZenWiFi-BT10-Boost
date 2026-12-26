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
    # Strict Abstract-Interpretation Lattice analyzer:
    # - Invariant 1: 1-byte-stride per-symbol .rodata*/.data.rel.ro*/.data*
    #   table extraction (stripping ARM $a/$t/$d mapping symbols, isolating UND
    #   external tables, detecting writable .data* mutation) + full-register
    #   (r0..r12, lr) CFG lattice dataflow with per-site resolution (bx/mov pc,
    #   non-inline ldr pc,[rBase,...], and intra-function blx rT).
    # - Invariant 2: Pass-0f-only verified clean_fp_bases + exact entry-prologue
    #   CALLER_LR slot D_lr tracking & store-overlap poisoning + strict stack-pop
    #   return (d_pc_slot == D_lr and d_ret == 0) + per-site val(lr) adjudication.
    # - Invariant 3: Unified atomic verification across all 4 PC-relative inline
    #   jump-table families (tbb, tbh, Thumb-2 adr/add+ldr.w pc, ARM ldr pc,[pc]
    #   & ARM add pc,pc): mandatory unsigned bound guard, single-entry dominance,
    #   and 100% zero-hole slot validation.
    # - Invariant 4: Pass 0f FP epilogue zero-frame external indirect tail call
    #   (bx <reg> / mov pc,<reg> when e_free == d_new) with Pass 2 anti-backjump
    #   safety lock.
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
MAX_LATTICE_SET = 4
AMBIGUOUS_DEPTH = -2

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
RE_IT = re.compile(r"^it[te]{0,3}$")
RE_MOV = re.compile(rf"^(movw|movt|mov)(?:(s)({COND_PAT})?|({COND_PAT})(s)?)?$")
RE_MVN = re.compile(rf"^(mvn)(?:(s)({COND_PAT})?|({COND_PAT})(s)?)?$")
RE_ORR = re.compile(rf"^(orr)(?:(s)({COND_PAT})?|({COND_PAT})(s)?)?$")
RE_BIC = re.compile(rf"^(bic)(?:(s)({COND_PAT})?|({COND_PAT})(s)?)?$")
RE_AND = re.compile(rf"^(and)(?:(s)({COND_PAT})?|({COND_PAT})(s)?)?$")
RE_UBFX = re.compile(rf"^ubfx({COND_PAT})?$")
RE_LDR32 = re.compile(rf"^ldr({COND_PAT})?$")
RE_STR32 = re.compile(rf"^str({COND_PAT})?$")
RE_LDRD_EXD = re.compile(rf"^(?:ldrd|ldrexd|ldaexd)(?:{COND_PAT})?(?:\.[wn])?$")
RE_TWO_DST = re.compile(
    rf"^(?:smull|umull|smlaldx|smlald|smlsldx|smlsld|smlalbb|smlalbt|smlaltb|smlaltt|smlal|umlal|umaal)(?:(s)({COND_PAT})?|({COND_PAT})(s)?)?$"
)
RE_MRRC = re.compile(rf"^mrrc2?({COND_PAT})?$")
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
    rf"^(?:str(?:d|b|h|t|bt|ht|ex[bdh]?|l(?:ex)?[bdh]?)?|stm(?:ia|ib|da|db|fd|fa|ed|ea)?)(?:{COND_PAT})?$"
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
        "wb_kind": wb_kind,
        "wb_imm": wb_imm,
    }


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
    if len(instrs) in (3, 4):
        seq = [(strip_width(ins_raw), ops) for _, ins_raw, ops, _, _, _ in instrs]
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
    for rx in (RE_SUB, RE_ADD, RE_MOV, RE_MVN, RE_ORR, RE_BIC, RE_AND, RE_TWO_DST):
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
    for rx in (RE_SUB, RE_ADD, RE_MOV, RE_MVN, RE_ORR, RE_BIC, RE_AND, RE_TWO_DST):
        m = rx.match(ins)
        if m:
            return alu_cond(m)
    for rx, grp in (
        (RE_BRANCH, 1), (RE_BL, 1), (RE_BLX, 1), (RE_BX, 2), (RE_TB, 2),
        (RE_RFE, 1), (RE_PUSH, 1), (RE_VPUSH, 1), (RE_POP, 1), (RE_VPOP, 1),
        (RE_STM_DEC, 1), (RE_STM_INC, 1), (RE_VSTM_DEC, 1), (RE_VSTM_INC, 1),
        (RE_SRS_DEC, 1), (RE_SRS_INC, 1), (RE_LDM, 1), (RE_VLDM, 1),
        (RE_ADR, 1), (RE_CMP, 1), (RE_UBFX, 1), (RE_LDR32, 1), (RE_STR32, 1),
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


class RegVal:
    __slots__ = (
        "has_unresolved",
        "has_entry_lr",
        "has_restored_lr",
        "code_ptrs",
        "const_vals",
        "reloc_refs",
        "table_bases",
        "pic_offs",
        "stack_ptrs",
    )

    def __init__(
        self,
        has_unresolved: bool = False,
        has_entry_lr: bool = False,
        has_restored_lr: bool = False,
        code_ptrs: frozenset = frozenset(),
        const_vals: frozenset = frozenset(),
        reloc_refs: frozenset = frozenset(),
        table_bases: frozenset = frozenset(),
        pic_offs: frozenset = frozenset(),
        stack_ptrs: frozenset = frozenset(),
    ):
        self.has_unresolved = has_unresolved
        self.has_entry_lr = has_entry_lr
        self.has_restored_lr = has_restored_lr
        self.code_ptrs = code_ptrs
        self.const_vals = const_vals
        self.reloc_refs = reloc_refs
        self.table_bases = table_bases
        self.pic_offs = pic_offs
        self.stack_ptrs = stack_ptrs

    @property
    def has_caller_lr(self) -> bool:
        return self.has_entry_lr or self.has_restored_lr

    def is_pure_entry_lr(self) -> bool:
        return (
            self.has_entry_lr
            and not self.has_restored_lr
            and not self.has_unresolved
            and not self.code_ptrs
            and not self.const_vals
            and not self.reloc_refs
            and not self.table_bases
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


def make_val(
    has_unresolved: bool = False,
    has_entry_lr: bool = False,
    has_restored_lr: bool = False,
    code_ptrs: frozenset = EMPTY_FS,
    const_vals: frozenset = EMPTY_FS,
    reloc_refs: frozenset = EMPTY_FS,
    table_bases: frozenset = EMPTY_FS,
    pic_offs: frozenset = EMPTY_FS,
    stack_ptrs: frozenset = EMPTY_FS,
) -> RegVal:
    if const_vals is TOP_SET or len(const_vals) > MAX_LATTICE_SET:
        const_vals = TOP_SET
        has_unresolved = True
    if reloc_refs is TOP_SET or len(reloc_refs) > MAX_LATTICE_SET:
        reloc_refs = TOP_SET
        has_unresolved = True
    if table_bases is TOP_SET or len(table_bases) > MAX_LATTICE_SET:
        table_bases = TOP_SET
        has_unresolved = True
    if pic_offs is TOP_SET or len(pic_offs) > MAX_LATTICE_SET:
        pic_offs = TOP_SET
        has_unresolved = True
    if stack_ptrs is TOP_SET or len(stack_ptrs) > 1:
        stack_ptrs = TOP_SET
    if (
        not has_entry_lr and not has_restored_lr and not code_ptrs
        and not const_vals and not reloc_refs and not table_bases
        and not pic_offs and not stack_ptrs
    ):
        return VAL_UNRES
    if (
        has_entry_lr and not has_unresolved and not has_restored_lr and not code_ptrs
        and not const_vals and not reloc_refs and not table_bases
        and not pic_offs and not stack_ptrs
    ):
        return VAL_ENTRY_LR
    if (
        has_restored_lr and not has_unresolved and not has_entry_lr and not code_ptrs
        and not const_vals and not reloc_refs and not table_bases
        and not pic_offs and not stack_ptrs
    ):
        return VAL_RESTORED_LR
    return RegVal(
        has_unresolved=has_unresolved,
        has_entry_lr=has_entry_lr,
        has_restored_lr=has_restored_lr,
        code_ptrs=code_ptrs,
        const_vals=const_vals,
        reloc_refs=reloc_refs,
        table_bases=table_bases,
        pic_offs=pic_offs,
        stack_ptrs=stack_ptrs,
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
        and a.table_bases == b.table_bases
        and a.pic_offs == b.pic_offs
        and a.stack_ptrs == b.stack_ptrs
    )


def join_val(a: RegVal, b: RegVal) -> RegVal:
    if a is b:
        return a
    if val_eq(a, b):
        return a
    cv, ov1 = join_capped(a.const_vals, b.const_vals, MAX_LATTICE_SET)
    rr, ov2 = join_capped(a.reloc_refs, b.reloc_refs, MAX_LATTICE_SET)
    tb, ov3 = join_capped(a.table_bases, b.table_bases, MAX_LATTICE_SET)
    po, ov4 = join_capped(a.pic_offs, b.pic_offs, MAX_LATTICE_SET)
    sp, _ = join_capped(a.stack_ptrs, b.stack_ptrs, 1)
    return make_val(
        has_unresolved=a.has_unresolved or b.has_unresolved or ov1 or ov2 or ov3 or ov4,
        has_entry_lr=a.has_entry_lr or b.has_entry_lr,
        has_restored_lr=a.has_restored_lr or b.has_restored_lr,
        code_ptrs=a.code_ptrs | b.code_ptrs,
        const_vals=cv,
        reloc_refs=rr,
        table_bases=tb,
        pic_offs=po,
        stack_ptrs=sp,
    )


def join_state(s_old: tuple | None, s_new: tuple) -> tuple[tuple, bool]:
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
        vj = join_val(va, vb)
        if not val_eq(va, vj):
            if out is None:
                out = list(s_old)
            out[idx_r] = vj
            changed = True
    if not changed:
        return s_old, False
    return tuple(out), True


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
    canonical_plt = is_canonical_plt_stub(sec, fn, instrs)

    sec_entry = sections.get(sec)
    sec_vma = sec_entry[0] if sec_entry else 0
    sec_bytes = sec_entry[3] if sec_entry else b""

    data_sec_map = {sname: (svma, sbytes) for sname, svma, sbytes in data_sections}
    loaded_sections = [
        (sname, svma, svma + len(sdata), sdata)
        for sname, (svma, ssize, stype, sdata) in sections.items()
        if stype != "NOBITS" and ssize > 0 and len(sdata) >= 4
    ]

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

    def is_writable_data_sec(dsec_name: str) -> bool:
        return dsec_name == ".data" or (
            dsec_name.startswith(".data.") and not dsec_name.startswith(".data.rel.ro")
        )

    def is_valid_code_addr(raw_addr: int) -> int | None:
        cand = raw_addr & ~1
        if fn_start <= cand < fn_end and cand in addr_to_idx:
            t_idx = addr_to_idx[cand]
            if not is_data[t_idx]:
                return t_idx
        return None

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
    def find_unsigned_guard(idx: int, idx_reg: str, cond_str: str, allow_it: bool) -> tuple[int, int] | None:
        # Pattern A: cmp[.w] rIdx, #N + conditional (ls / lo / cc) jump-table insn (with optional IT block)
        if cond_str in ("ls", "lo", "cc"):
            k = idx - 1
            steps = 0
            while k >= 0 and steps < 10:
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
                    mcmp = RE_CMP_IMM.match(k_ops)
                    if mcmp and norm_reg(mcmp.group(1)) == idx_reg:
                        n_val = int(mcmp.group(2), 0)
                        max_idx = n_val if cond_str == "ls" else (n_val - 1)
                        if 0 <= max_idx <= 4096:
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

        if not is_uncond(cond_str):
            return None

        # Pattern B: cmp[.w] rIdx, #N + bhi / bcs / bhs <default> + unconditional jump-table insn
        # Pattern C: and[s][.w] rIdx, ..., #mask (0 <= mask <= 4096)
        # Pattern D: ubfx[.w] rIdx, ..., #lsb, #width (1 <= width <= 12)
        k = idx - 1
        steps = 0
        br_cond = None
        while k >= 0 and steps < 8:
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
                if ma3 and norm_reg(ma3.group(1)) == idx_reg:
                    mask = int(ma3.group(2), 0)
                    if 0 <= mask <= 4096:
                        return (k, mask)
                    return None
                if ma2 and norm_reg(ma2.group(1)) == idx_reg:
                    mask = int(ma2.group(2), 0)
                    if 0 <= mask <= 4096:
                        return (k, mask)
                    return None
            mubfx = RE_UBFX.match(ki)
            if mubfx and is_uncond(mubfx.group(1)):
                mu = RE_UBFX_OPS.match(k_ops)
                if mu and norm_reg(mu.group(1)) == idx_reg:
                    width = int(mu.group(3), 0)
                    if 1 <= width <= 12:
                        return (k, (1 << width) - 1)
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
        while k >= 0 and steps2 < 10:
            steps2 += 1
            if is_data[k]:
                return None
            k_raw, k_ops = instrs[k][1], instrs[k][2]
            ki = strip_width(k_raw)
            mcmp_ins = RE_CMP.match(ki)
            if mcmp_ins and is_uncond(mcmp_ins.group(1)):
                mcmp = RE_CMP_IMM.match(k_ops)
                if mcmp and norm_reg(mcmp.group(1)) == idx_reg:
                    n_val = int(mcmp.group(2), 0)
                    max_idx = n_val if br_cond == "hi" else (n_val - 1)
                    if 0 <= max_idx <= 4096:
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
        if tb_ok and valid_entries < max_idx + 1:
            tb_ok = False
        if tb_ok:
            for j in range(i + 1, n):
                ja = instrs[j][0]
                if table_start <= ja < min_target:
                    is_data[j] = True
                elif ja >= min_target:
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

    # -----------------------------------------------------------------------
    # Pass 0f: Parameterized ARM fp (r11) & Thumb/Thumb-2 r7 Frame-Pointer
    # verification (Invariant 2.1 + Invariant 4).
    # clean_fp_bases is STRICTLY equal to verified_fp_depths keys!
    # -----------------------------------------------------------------------
    def run_pass_0f(forbidden_targets: set[int], banned_fp_regs: set[str]):
        v_fp_restores = {}        # idx_restore -> (D_new, idx_term, fp_reg)
        v_fp_depths = {}          # fp_reg -> (D_setup - S)
        v_fp_ind_tail_terms = {}  # idx_term -> (tail_reg, fp_reg)
        v_fp_windows = []         # (fp_reg, idx_setup, idx_restore_start, idx_term)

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

                if (
                    non_ret_ind_barrier[i]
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
            allowed_fp_write_indices = set()

            # Allow standalone unconditional terminal pop/ldmia {..., fp_reg, pc}
            for k_pop in range(idx_setup + 1, n):
                if is_data[k_pop]:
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
                    while p > idx_setup and steps_back < 6:
                        steps_back += 1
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
                            m_total += int(re_fp_adj_imm.match(p_ops).group(1), 0)
                            fp_adj_indices.add(p)
                            idx_restore_start = p
                            p -= 1
                            continue
                        if p_sub and is_uncond(alu_cond(p_sub)) and re_fp_adj_imm.match(p_ops):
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

                # Linear unconditional terminal epilogue (idx + 1 .. idx_term) with E_free == D_new.
                # Invariant 4: when e_free == d_new, also allow unconditional bx <reg> / mov pc,<reg>
                # (reg not in {sp, pc}) as external zero-frame tail call (verified in Pass 2).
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
                if cand_restores:
                    v_fp_restores.update(cand_restores)
                    v_fp_ind_tail_terms.update(cand_ind_tails)
                    v_fp_windows.extend(cand_windows)

        return v_fp_restores, v_fp_depths, v_fp_ind_tail_terms, v_fp_windows

    banned_fp_regs = set()
    valid_fp_restores, verified_fp_depths, fp_ind_tail_terms, fp_epilogue_windows = run_pass_0f(
        base_target_indices, banned_fp_regs
    )

    # -----------------------------------------------------------------------
    # Pass 1: Instruction-level stack effect & dynamic SP audit.
    # -----------------------------------------------------------------------
    alloc_bytes = [0] * n
    free_bytes = [0] * n
    fp_restore_depth = [None] * n
    is_uncond_term = [False] * n
    is_call = [False] * n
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
                else:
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
                other_indirect_pc[idx] = True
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
    # Pass 2A: Coupled Abstract-Interpretation Lattice (r0..r12, lr) + CFG
    # Fixed Point with outer restart for LR-slot poisoning, writable .data*
    # table mutation, and post-CFG jump-table/FP dominance invalidation.
    # -----------------------------------------------------------------------
    parsed_insns = []
    for i, (addr, ins_raw, ops, comment, insn_size, is_thumb) in enumerate(instrs):
        ins = strip_width(ins_raw)
        cond_s = "" if is_data[i] else get_insn_cond(ins)
        wregs = frozenset() if is_data[i] else frozenset(insn_written_regs(ins, ins_raw, ops, include_calls=False))
        mo = None if is_data[i] else parse_mem_op(ops)
        parsed_insns.append((addr, ins_raw, ins, ops, comment, insn_size, is_thumb, cond_s, wregs, mo))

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

    def store_stack_interval(ins: str, ops: str, mo, d_in: int, fp_depths: dict, val_state: tuple):
        # Returns list of (lo, hi) depth intervals written on stack, OR None if
        # non-constant stack/fp offset (conservative poison!).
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
                base_d = None
                if rb == "r13":
                    if d_in == AMBIGUOUS_DEPTH:
                        return None
                    base_d = d_in
                elif rb in fp_depths:
                    base_d = fp_depths[rb]
                if base_d is not None:
                    sz = count_reg_bytes(ins, ops)
                    if RE_STM_DEC.match(ins) or RE_VSTM_DEC.match(ins):
                        if RE_STM_DA.match(ins):
                            intervals.append((base_d - 4, base_d + sz - 4))
                        else:
                            intervals.append((base_d, base_d + sz))
                    else:
                        if RE_STM_IB.match(ins):
                            intervals.append((base_d - sz - 4, base_d - 4))
                        else:
                            intervals.append((base_d - sz, base_d))
                    return intervals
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
        if RE_STORE.match(ins) and mo is not None:
            if ins.startswith(("strb", "strbt", "strexb", "stlxb", "stlb")):
                w_bytes = 1
            elif ins.startswith(("strh", "strht", "strexh", "stlxh", "stlh")):
                w_bytes = 2
            elif ins.startswith(("strd", "strexd", "stlxd")) or ins.startswith("vstr.64") or (
                ins.startswith("vstr") and ops.lstrip().startswith("d")
            ):
                w_bytes = 8
            else:
                w_bytes = 4
            rb = mo["base"]
            ea_disp = 0 if mo["wb_kind"] in ("post_imm", "post_reg") else mo["disp"]
            if rb == "r13":
                if d_in == AMBIGUOUS_DEPTH or mo["off_kind"] != "imm":
                    return None
                hi = d_in - ea_disp
                intervals.append((hi - w_bytes, hi))
                return intervals
            if rb in fp_depths:
                if mo["off_kind"] != "imm":
                    return None
                hi = fp_depths[rb] - ea_disp
                intervals.append((hi - w_bytes, hi))
                return intervals
            if rb in REG_IDX and val_state is not None:
                rv_b = val_state[REG_IDX[rb]]
                sp_el = set_elems(rv_b.stack_ptrs)
                if sp_el and mo["off_kind"] == "imm":
                    for dp in sp_el:
                        hi = dp - ea_disp
                        intervals.append((hi - w_bytes, hi))
                    return intervals
        return intervals

    def compute_lr_save_slot(ins: str, ops: str, mo, d_in: int, fp_depths: dict) -> int | None:
        if d_in == AMBIGUOUS_DEPTH:
            return None
        if RE_PUSH.match(ins) or (RE_STM_DEC.match(ins) and RE_SP_BANG.match(ops)):
            regs_sorted = sorted_gp_reg_list(ops)
            if "r14" not in regs_sorted:
                return None
            k_tot = len(regs_sorted)
            pos = regs_sorted.index("r14")
            if RE_STM_DA.match(ins):
                slot_d = d_in + 4 * (k_tot - 1 - pos)
            else:
                slot_d = d_in + 4 * (k_tot - pos)
            return slot_d if slot_d >= 4 else None
        if RE_STR32.match(ins) and mo is not None and mo["pre_regs"] == ["r14"] and mo["off_kind"] == "imm":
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

    def extract_pure_table_refs(rv: RegVal, extra_disp: int = 0):
        # Extract data-section (dsec, eff_vma) targets from a register value.
        # Returns (refs_list, has_unres_flag).
        refs = []
        tb_el = set_elems(rv.table_bases)
        cv_el = set_elems(rv.const_vals)
        rr_el = set_elems(rv.reloc_refs)
        unres = (
            rv.has_unresolved or rv.has_entry_lr or rv.has_restored_lr
            or bool(rv.code_ptrs) or bool(set_elems(rv.pic_offs))
            or rv.table_bases is TOP_SET or rv.const_vals is TOP_SET
            or rv.reloc_refs is TOP_SET or rv.pic_offs is TOP_SET
        )
        if not tb_el and not cv_el and not rr_el:
            return refs, True
        for dsec, bv in tb_el:
            refs.append((dsec, to_u32(bv + extra_disp)))
        for v in cv_el:
            ev = to_u32(v + extra_disp)
            dsec = find_data_sec_for_vma(ev)
            if dsec is not None:
                refs.append((dsec, ev))
            else:
                unres = True
        for ref in rr_el:
            if ref[0] == "SYM" and ref[1] in data_sec_map:
                refs.append((ref[1], ref[2] + extra_disp))
            else:
                unres = True
        return refs, unres

    entry_state = tuple(VAL_ENTRY_LR if r == "r14" else VAL_UNRES for r in TRACKED_REGS)

    known_D_lr = None
    poisoned_lr = False
    mutated_tables = set()

    # Outer restart loop (typically 1-2 iterations; strictly bounded and monotone).
    for _outer_iter in range(16):
        val_in = [None] * n
        depths_in = [None] * n
        in_local_subframe = [False] * n
        reachable = [False] * n
        dyn_succs = [set() for _ in range(n)]
        fn_addr_taken_targets = set()
        stack_code_ptrs = {}  # slot_d -> set[int]
        caller_lr_saves = {}  # u -> slot_d
        blx_resolved_edges = [set() for _ in range(n)]

        def eval_ldr_pc_base(u_idx: int, rv_b: RegVal, mo_u):
            # Evaluate non-inline ldr[<cc>][.w] pc, [rBase, ...].
            # Only pure DATA_TABLE_BASE / CONST_ADDR / SYM pointing to local
            # non-mutated data table with non-empty T_abs resolves cleanly.
            load_disp = 0 if mo_u["wb_kind"] in ("post_imm", "post_reg") else mo_u["disp"]
            refs, unres = extract_pure_table_refs(rv_b, load_disp if mo_u["off_kind"] == "imm" else 0)
            if not refs:
                return EMPTY_FS, True
            t_all = set()
            for dsec, ev in refs:
                sc = scan_data_table(dsec, ev)
                if sc is None:
                    unres = True
                    continue
                sym_key, t_abs, _, _, _ = sc
                if sym_key in mutated_tables or not t_abs:
                    unres = True
                t_all |= t_abs
            return frozenset(t_all), unres

        def apply_transfer(u: int, st_in: tuple, d_in: int, sub_in: bool):
            addr, ins_raw, ins, ops, comment, insn_size, is_thumb, cond_s, wregs, mo = parsed_insns[u]
            cond_exec = not is_uncond(cond_s)

            # Outgoing stack depth on fallthrough/normal successor
            if fp_restore_depth[u] is not None:
                d_out = fp_restore_depth[u]
            elif d_in == AMBIGUOUS_DEPTH:
                d_out = AMBIGUOUS_DEPTH
            else:
                d_out = max(0, d_in + alloc_bytes[u] - free_bytes[u])

            # Record pure ENTRY_CALLER_LR save candidates
            if not cond_exec and not sub_in and st_in[13].is_pure_entry_lr():
                save_slot = compute_lr_save_slot(ins, ops, mo, d_in, verified_fp_depths)
                if save_slot is not None:
                    caller_lr_saves[u] = save_slot

            # Track CODE_PTR spills onto stack slots (to defeat stack-spill laundering)
            if d_in != AMBIGUOUS_DEPTH:
                if RE_PUSH.match(ins) or (RE_STM_DEC.match(ins) and RE_SP_BANG.match(ops)):
                    rs = sorted_gp_reg_list(ops)
                    k_tot = len(rs)
                    for pos_r, rn in enumerate(rs):
                        if rn in REG_IDX and st_in[REG_IDX[rn]].code_ptrs:
                            sd = d_in + 4 * (k_tot - 1 - pos_r) if RE_STM_DA.match(ins) else d_in + 4 * (k_tot - pos_r)
                            stack_code_ptrs.setdefault(sd, set()).update(st_in[REG_IDX[rn]].code_ptrs)
                elif RE_STR32.match(ins) and mo is not None and mo["off_kind"] == "imm" and len(mo["pre_regs"]) == 1:
                    rval = mo["pre_regs"][0]
                    if rval in REG_IDX and st_in[REG_IDX[rval]].code_ptrs:
                        rb = mo["base"]
                        sd = None
                        if rb == "r13":
                            if mo["wb_kind"] == "pre_imm":
                                sd = d_in - mo["disp"]
                            elif mo["wb_kind"] == "post_imm":
                                sd = d_in
                            elif mo["wb_kind"] is None:
                                sd = d_in - mo["disp"]
                        elif rb in verified_fp_depths:
                            ea_d = 0 if mo["wb_kind"] == "post_imm" else mo["disp"]
                            sd = verified_fp_depths[rb] - ea_d
                        if sd is not None:
                            stack_code_ptrs.setdefault(sd, set()).update(st_in[REG_IDX[rval]].code_ptrs)

            # Fast path for pure no-write / branches / stores without writeback
            if (
                RE_BRANCH.match(ins) or RE_CBZ.match(ins) or RE_NO_WRITE.match(ins)
                or RE_BX.match(ins) or RE_TB.match(ins) or RE_RFE.match(ins)
                or RE_PUSH.match(ins) or RE_VPUSH.match(ins) or RE_VPOP.match(ins)
            ):
                return st_in, d_out

            if RE_BL.match(ins) or RE_BLX.match(ins) or RE_SVC.match(ins):
                out_l = list(st_in)
                for r_c in CALL_CLOBBER_NO_LR:
                    out_l[REG_IDX[r_c]] = VAL_UNRES
                if RE_BL.match(ins) or RE_BLX.match(ins):
                    ret_idx = (u + 1) if (u + 1 < n and not is_data[u + 1]) else None
                    out_l[13] = make_val(code_ptrs=frozenset({ret_idx})) if ret_idx is not None else VAL_UNRES
                st_res = tuple(out_l)
                if cond_exec:
                    st_res, _ = join_state(st_in, st_res)
                return st_res, d_out

            if not wregs:
                return st_in, d_out

            out_l = list(st_in)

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
                        slot_d, _ = compute_stack_load_slot(ins, ops, mo, "r14", d_in, verified_fp_depths)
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
                        out_l[REG_IDX[rn]] = make_val(has_unresolved=True, code_ptrs=sp_c) if sp_c else VAL_UNRES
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
                return st_res, d_out

            # Handle MOV / MOVW / MOVT
            mmov = RE_MOV.match(ins)
            if mmov:
                opk = mmov.group(1)
                m_mi = RE_MOV_IMM.match(ops)
                if m_mi:
                    rd = norm_reg(m_mi.group(1))
                    if rd in REG_IDX:
                        imm = int(m_mi.group(2), 0)
                        rel = find_reloc(sec_reloc_map, addr, insn_size)
                        if opk == "movw":
                            if rel is not None and is_et_rel:
                                base_sym, expr_addend = parse_sym_expr(rel[1])
                                found_l, c_p, _ = resolve_sym_to_refs(base_sym, expr_addend + (imm & 0xFFFF))
                                if found_l:
                                    fn_addr_taken_targets.update(c_p)
                                    out_l[REG_IDX[rd]] = make_val(
                                        code_ptrs=frozenset(c_p),
                                        reloc_refs=frozenset({("MOVW_SYM", base_sym, imm & 0xFFFF, expr_addend)}),
                                    )
                                else:
                                    out_l[REG_IDX[rd]] = VAL_UNRES
                            else:
                                out_l[REG_IDX[rd]] = make_val(const_vals=frozenset({imm & 0xFFFF}))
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
                                out_l[REG_IDX[rd]] = make_val(
                                    has_unresolved=unres_f,
                                    code_ptrs=frozenset(c_p),
                                    reloc_refs=frozenset(r_r),
                                )
                            else:
                                c_v = set()
                                c_p = set()
                                pv_cv = set_elems(prev_v.const_vals)
                                unres_f = prev_v.has_unresolved or (not pv_cv)
                                for lo in pv_cv:
                                    full = (lo & 0xFFFF) | ((imm & 0xFFFF) << 16)
                                    c_v.add(full)
                                    ti = is_valid_code_addr(full)
                                    if ti is not None:
                                        c_p.add(ti)
                                fn_addr_taken_targets.update(c_p)
                                out_l[REG_IDX[rd]] = make_val(
                                    has_unresolved=unres_f,
                                    code_ptrs=frozenset(c_p),
                                    const_vals=TOP_SET if prev_v.const_vals is TOP_SET else frozenset(c_v),
                                )
                        else:
                            out_l[REG_IDX[rd]] = make_val(const_vals=frozenset({to_u32(imm)}))
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, d_out

                m_mr = RE_MOV_REG.match(ops)
                if m_mr and opk == "mov":
                    rd, rn = norm_reg(m_mr.group(1)), norm_reg(m_mr.group(2))
                    if rd in REG_IDX:
                        if rn in REG_IDX:
                            out_l[REG_IDX[rd]] = st_in[REG_IDX[rn]]
                        elif rn == "r13":
                            if d_in != AMBIGUOUS_DEPTH:
                                out_l[REG_IDX[rd]] = make_val(has_unresolved=True, stack_ptrs=frozenset({d_in}))
                            else:
                                out_l[REG_IDX[rd]] = VAL_UNRES
                        elif rn == "r15":
                            pcv = (addr + 4) if is_thumb else (addr + 8)
                            ti = is_valid_code_addr(pcv)
                            if ti is not None:
                                fn_addr_taken_targets.add(ti)
                                out_l[REG_IDX[rd]] = make_val(code_ptrs=frozenset({ti}), const_vals=frozenset({pcv}))
                            else:
                                out_l[REG_IDX[rd]] = make_val(const_vals=frozenset({pcv}))
                        else:
                            out_l[REG_IDX[rd]] = VAL_UNRES
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, d_out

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
                            out_l[REG_IDX[rd]] = make_val(code_ptrs=frozenset({ti}), const_vals=frozenset({t_addr}))
                        else:
                            out_l[REG_IDX[rd]] = make_val(const_vals=frozenset({t_addr}))
                st_res = tuple(out_l)
                if cond_exec:
                    st_res, _ = join_state(st_in, st_res)
                return st_res, d_out

            # Handle ORR / BIC #1 (Thumb-2 interworking bit preservation on CODE_PTR)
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
                        elif not rv.has_unresolved and rv_cv and not rv.code_ptrs and not rv.table_bases:
                            new_cv = frozenset(to_u32(v | imm) if morr else to_u32(v & ~imm) for v in rv_cv)
                            out_l[REG_IDX[rd]] = make_val(const_vals=new_cv)
                        else:
                            out_l[REG_IDX[rd]] = VAL_UNRES
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, d_out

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
                        ti = is_valid_code_addr(val_a)
                        if ti is not None:
                            fn_addr_taken_targets.add(ti)
                            out_l[REG_IDX[rd]] = make_val(code_ptrs=frozenset({ti}), const_vals=frozenset({val_a}))
                        else:
                            out_l[REG_IDX[rd]] = make_val(const_vals=frozenset({val_a}))
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, d_out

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
                            rv_rr = set_elems(rv.reloc_refs)
                            rv_cv = set_elems(rv.const_vals)
                            rv_po = set_elems(rv.pic_offs)
                            if not rv_rr and not rv_cv and not rv_po:
                                unres_f = True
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
                                            r_r |= rr2
                                        else:
                                            unres_f = True
                                else:
                                    unres_f = True
                            for off_v in rv_cv:
                                res_v = to_u32(pc_val + off_v)
                                c_v.add(res_v)
                                ti = is_valid_code_addr(res_v)
                                if ti is not None:
                                    c_p.add(ti)
                            for dsec, ss_s, ss_e, bv in rv_po:
                                pts = scan_pic_table_with_anchor(dsec, ss_s, ss_e, pc_val)
                                if not pts:
                                    pts = scan_pic_table_with_anchor(dsec, ss_s, ss_e, bv)
                                if pts:
                                    c_p |= pts
                                else:
                                    unres_f = True
                            fn_addr_taken_targets.update(c_p)
                            out_l[REG_IDX[rd]] = make_val(
                                has_unresolved=unres_f,
                                code_ptrs=frozenset(c_p),
                                const_vals=frozenset(c_v),
                                reloc_refs=frozenset(r_r),
                            )
                        st_res = tuple(out_l)
                        if cond_exec:
                            st_res, _ = join_state(st_in, st_res)
                        return st_res, d_out

                # (c) add/sub rDst, rSrc, #imm (or 2-op adds/subs rDst, #imm)
                m_ai3 = RE_ALU_IMM.match(ops)
                m_ai2 = RE_MOV_IMM.match(ops)
                if m_ai3 or m_ai2:
                    rd = norm_reg((m_ai3 or m_ai2).group(1))
                    rn = norm_reg(m_ai3.group(2)) if m_ai3 else rd
                    imm = int(m_ai3.group(3) if m_ai3 else m_ai2.group(2), 0)
                    delta = imm if is_add_op else -imm
                    if rd in REG_IDX:
                        if rn == "r13":
                            if d_in != AMBIGUOUS_DEPTH:
                                out_l[REG_IDX[rd]] = make_val(has_unresolved=True, stack_ptrs=frozenset({d_in - delta}))
                            else:
                                out_l[REG_IDX[rd]] = VAL_UNRES
                        elif rn in verified_fp_depths:
                            out_l[REG_IDX[rd]] = make_val(
                                has_unresolved=True,
                                stack_ptrs=frozenset({verified_fp_depths[rn] - delta}),
                            )
                        elif rn in REG_IDX:
                            rv = st_in[REG_IDX[rn]]
                            if delta == 0:
                                out_l[REG_IDX[rd]] = rv
                            else:
                                rv_cv = set_elems(rv.const_vals)
                                rv_rr = set_elems(rv.reloc_refs)
                                rv_tb = set_elems(rv.table_bases)
                                rv_sp = set_elems(rv.stack_ptrs)
                                new_cv = TOP_SET if rv.const_vals is TOP_SET else frozenset(to_u32(v + delta) for v in rv_cv)
                                new_rr = TOP_SET if rv.reloc_refs is TOP_SET else frozenset(
                                    ("SYM", rf[1], rf[2] + delta)
                                    for rf in rv_rr
                                    if rf[0] == "SYM"
                                )
                                new_tb = TOP_SET if rv.table_bases is TOP_SET else frozenset((ds, to_u32(bv + delta)) for ds, bv in rv_tb)
                                new_sp = TOP_SET if rv.stack_ptrs is TOP_SET else frozenset(dp - delta for dp in rv_sp)
                                unres_f = rv.has_unresolved or rv.has_caller_lr or bool(rv.code_ptrs) or bool(rv.pic_offs)
                                if any(rf[0] != "SYM" for rf in rv_rr):
                                    unres_f = True
                                out_l[REG_IDX[rd]] = make_val(
                                    has_unresolved=unres_f,
                                    const_vals=new_cv,
                                    reloc_refs=new_rr,
                                    table_bases=new_tb,
                                    stack_ptrs=new_sp,
                                )
                        else:
                            out_l[REG_IDX[rd]] = VAL_UNRES
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, d_out

                # (d) add/sub rDst, rA, rB[, shift] (or 2-op add rA, rB)
                m_r3 = RE_ADD_REG_3.match(ops)
                m_r2 = RE_ADD_REG_2.match(ops)
                if m_r3 or m_r2:
                    if m_r3:
                        rd = norm_reg(m_r3.group(1))
                        ra = norm_reg(m_r3.group(2))
                        rb = norm_reg(m_r3.group(3))
                        has_shift = m_r3.group(4) is not None
                    else:
                        rd = ra = norm_reg(m_r2.group(1))
                        rb = norm_reg(m_r2.group(2))
                        has_shift = False
                    if rd in REG_IDX and ra in REG_IDX and rb in REG_IDX:
                        va = st_in[REG_IDX[ra]]
                        vb = st_in[REG_IDX[rb]]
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
                            out_l[REG_IDX[rd]] = make_val(
                                has_unresolved=unres_f,
                                code_ptrs=frozenset(c_p),
                                reloc_refs=frozenset(r_r),
                            )
                        # Case ii: PIC offset + base (table base or code_ptr anchor)
                        elif is_add_op and not has_shift and (va_po or vb_po):
                            p_v, b_v = (va, vb) if va_po else (vb, va)
                            c_p = set()
                            unres_f = p_v.has_unresolved or b_v.has_unresolved
                            anchors = set()
                            for v_b in set_elems(b_v.const_vals):
                                anchors.add(v_b)
                            for _, bv in set_elems(b_v.table_bases):
                                anchors.add(bv)
                            for t_b in b_v.code_ptrs:
                                anchors.add(instrs[t_b][0])
                            for rf in set_elems(b_v.reloc_refs):
                                if rf[0] == "SYM":
                                    anchors.add(rf[2])
                            for dsec, ss_s, ss_e, bv in set_elems(p_v.pic_offs):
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
                            and not va.table_bases and not vb.table_bases
                            and not va.reloc_refs and not vb.reloc_refs
                        ):
                            res_c = set()
                            c_p = set()
                            for a_c in va_cv:
                                for b_c in vb_cv:
                                    rv_c = to_u32(a_c + to_s32(b_c) if is_add_op else a_c - to_s32(b_c))
                                    res_c.add(rv_c)
                                    ti = is_valid_code_addr(rv_c)
                                    if ti is not None:
                                        c_p.add(ti)
                            fn_addr_taken_targets.update(c_p)
                            out_l[REG_IDX[rd]] = make_val(code_ptrs=frozenset(c_p), const_vals=frozenset(res_c))
                        else:
                            # Case iv: Table base + non-constant index preserves dedicated DATA_TABLE_BASE
                            refs_a, unres_a = extract_pure_table_refs(va)
                            refs_b, unres_b = ([], True) if (has_shift or not is_add_op) else extract_pure_table_refs(vb)
                            if refs_a and not unres_a:
                                out_l[REG_IDX[rd]] = make_val(table_bases=frozenset(refs_a))
                            elif refs_b and not unres_b:
                                out_l[REG_IDX[rd]] = make_val(table_bases=frozenset(refs_b))
                            elif refs_a:
                                out_l[REG_IDX[rd]] = make_val(has_unresolved=True, table_bases=frozenset(refs_a))
                            elif refs_b:
                                out_l[REG_IDX[rd]] = make_val(has_unresolved=True, table_bases=frozenset(refs_b))
                            else:
                                out_l[REG_IDX[rd]] = VAL_UNRES
                    elif rd in REG_IDX:
                        out_l[REG_IDX[rd]] = VAL_UNRES
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, d_out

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
                            if rtype in ("R_ARM_GOTPC", "R_ARM_GOT_BREL12", "R_ARM_REL32", "R_ARM_REL32_NOI"):
                                out_l[REG_IDX[rd]] = make_val(
                                    reloc_refs=frozenset({("PCREL", base_sym, raw_w, lit_addr)})
                                )
                            elif rtype == "R_ARM_GOT32":
                                out_l[REG_IDX[rd]] = make_val(
                                    reloc_refs=frozenset({("GOT32", base_sym, expr_addend)})
                                )
                            elif rtype in ("R_ARM_GOTOFF32", "R_ARM_GOTOFF12"):
                                out_l[REG_IDX[rd]] = make_val(
                                    reloc_refs=frozenset({("GOTOFF", base_sym, expr_addend)})
                                )
                            elif rtype in ("R_ARM_ABS32", "R_ARM_ABS32_NOI", "R_ARM_TARGET1"):
                                addend = expr_addend if (expr_addend != 0 and raw_w == 0) else to_s32(raw_w)
                                found_l, cp2, rr2 = resolve_sym_to_refs(base_sym, addend)
                                if found_l and (cp2 or rr2):
                                    fn_addr_taken_targets.update(cp2)
                                    out_l[REG_IDX[rd]] = make_val(
                                        code_ptrs=frozenset(cp2), reloc_refs=frozenset(rr2)
                                    )
                                else:
                                    out_l[REG_IDX[rd]] = VAL_UNRES
                            else:
                                out_l[REG_IDX[rd]] = VAL_UNRES
                        else:
                            lit_val = literal_words.get((sec, lit_addr))
                            if lit_val is None and sec_bytes and 0 <= (lit_addr - sec_vma) <= len(sec_bytes) - 4:
                                lit_val = int.from_bytes(sec_bytes[lit_addr - sec_vma:lit_addr - sec_vma + 4], "little")
                            if lit_val is not None:
                                ti = is_valid_code_addr(lit_val)
                                if ti is not None:
                                    fn_addr_taken_targets.add(ti)
                                    out_l[REG_IDX[rd]] = make_val(
                                        code_ptrs=frozenset({ti}), const_vals=frozenset({lit_val})
                                    )
                                else:
                                    out_l[REG_IDX[rd]] = make_val(const_vals=frozenset({lit_val}))
                            else:
                                out_l[REG_IDX[rd]] = VAL_UNRES
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, d_out

                # (b) LR restore from SP or verified clean_fp_bases
                if rd == "r14" and (rb == "r13" or rb in verified_fp_depths):
                    slot_d, _ = compute_stack_load_slot(ins, ops, mo, "r14", d_in, verified_fp_depths)
                    if (
                        known_D_lr is not None and not poisoned_lr and not sub_in
                        and slot_d is not None and slot_d == known_D_lr
                    ):
                        out_l[13] = VAL_RESTORED_LR
                    else:
                        sp_c = frozenset(stack_code_ptrs.get(slot_d, ())) if slot_d is not None else EMPTY_FS
                        out_l[13] = make_val(has_unresolved=True, code_ptrs=sp_c)
                    if mo["wb_kind"] is not None and rb in REG_IDX:
                        out_l[REG_IDX[rb]] = VAL_UNRES
                    st_res = tuple(out_l)
                    if cond_exec:
                        st_res, _ = join_state(st_in, st_res)
                    return st_res, d_out

                # (c) General 32-bit load [rBase, ...]
                if rd in REG_IDX:
                    if rb == "r13" or rb in verified_fp_depths:
                        slot_d, _ = compute_stack_load_slot(ins, ops, mo, rd, d_in, verified_fp_depths)
                        sp_c = frozenset(stack_code_ptrs.get(slot_d, ())) if slot_d is not None else EMPTY_FS
                        out_l[REG_IDX[rd]] = make_val(has_unresolved=True, code_ptrs=sp_c) if sp_c else VAL_UNRES
                    elif rb in REG_IDX:
                        rv_b = st_in[REG_IDX[rb]]
                        load_disp = 0 if mo["wb_kind"] in ("post_imm", "post_reg") else mo["disp"]
                        idx_r = mo["idx_reg"]
                        rv_idx = st_in[REG_IDX[idx_r]] if (idx_r is not None and idx_r in REG_IDX) else None

                        rv_b_rr = set_elems(rv_b.reloc_refs)
                        rv_b_cv = set_elems(rv_b.const_vals)
                        rv_idx_rr = set_elems(rv_idx.reloc_refs) if rv_idx is not None else EMPTY_FS
                        rv_idx_cv = set_elems(rv_idx.const_vals) if rv_idx is not None else EMPTY_FS

                        # (c1) .o GOT slot load: ldr rDst, [rGot, rGot32Off]
                        if (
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
                                    else:
                                        unres_f = True
                                else:
                                    unres_f = True
                            fn_addr_taken_targets.update(c_p)
                            out_l[REG_IDX[rd]] = make_val(
                                has_unresolved=unres_f,
                                code_ptrs=frozenset(c_p),
                                reloc_refs=frozenset(r_r),
                            )
                        # (c2) Linked ELF exact constant address load (handles .got slots & scalar pointers)
                        elif (
                            not is_et_rel and not rv_b.table_bases and rv_b_cv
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
                                    # Dynamic GOT slot pointing to a symbol
                                    sym_hits = [sv for ss, sv in sym_table.get(drel[1], ()) if ss in data_sec_map]
                                    if sym_hits:
                                        for sv in sym_hits:
                                            c_v.add(sv)
                                    else:
                                        unres_f = True
                                    continue
                                ea_sec, deref = read_loaded_u32(ea)
                                if deref is None:
                                    unres_f = True
                                    continue
                                if ea_sec in data_sec_map:
                                    bounds = get_table_bounds(ea_sec, ea)
                                    sym_k = (ea_sec, bounds[2], bounds[3]) if bounds else None
                                    if sym_k in mutated_tables:
                                        unres_f = True
                                    ti = is_valid_code_addr(deref)
                                    if ti is not None:
                                        c_p.add(ti)
                                    elif find_data_sec_for_vma(deref) is not None:
                                        c_v.add(deref)
                                    else:
                                        sc = scan_data_table(ea_sec, ea)
                                        if sc is not None and sc[2]:
                                            p_o.add((ea_sec, sc[3], sc[4], ea))
                                        else:
                                            unres_f = True
                                else:
                                    # .got / .got.plt / other loaded section dereference
                                    if deref != 0 and find_data_sec_for_vma(deref) is not None:
                                        c_v.add(deref)
                                    else:
                                        ti = is_valid_code_addr(deref)
                                        if ti is not None:
                                            c_p.add(ti)
                                        else:
                                            unres_f = True
                            fn_addr_taken_targets.update(c_p)
                            out_l[REG_IDX[rd]] = make_val(
                                has_unresolved=unres_f,
                                code_ptrs=frozenset(c_p),
                                const_vals=frozenset(c_v),
                                pic_offs=frozenset(p_o),
                            )
                        # (c3) Exact scalar load in .o: ldr rDst, [rBase, #disp] where rBase is ("SYM", dsec, off)
                        elif (
                            is_et_rel and mo["off_kind"] == "imm"
                            and not rv_b.table_bases and rv_b_rr
                        ):
                            c_p = set()
                            p_o = set()
                            unres_f = rv_b.has_unresolved
                            for rf in rv_b_rr:
                                if rf[0] == "SYM" and rf[1] in data_sec_map:
                                    dsec, ev = rf[1], rf[2] + load_disp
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
                                            unres_f = True
                                    else:
                                        unres_f = True
                                else:
                                    unres_f = True
                            fn_addr_taken_targets.update(c_p)
                            out_l[REG_IDX[rd]] = make_val(
                                has_unresolved=unres_f,
                                code_ptrs=frozenset(c_p),
                                pic_offs=frozenset(p_o),
                            )
                        # (c4) Indexed table load (DATA_TABLE_BASE or [rTable, rIdx, ...])
                        else:
                            refs, unres_f = extract_pure_table_refs(
                                rv_b, load_disp if mo["off_kind"] == "imm" else 0
                            )
                            c_p = set()
                            p_o = set()
                            if not refs:
                                unres_f = True
                            for dsec, ev in refs:
                                sc = scan_data_table(dsec, ev)
                                if sc is None:
                                    unres_f = True
                                    continue
                                sym_key, t_abs, t_rel, sc_s, sc_e = sc
                                if sym_key in mutated_tables:
                                    unres_f = True
                                    c_p |= t_abs
                                elif t_abs:
                                    c_p |= t_abs
                                elif t_rel or not is_writable_data_sec(dsec):
                                    p_o.add((dsec, sc_s, sc_e, ev))
                                else:
                                    unres_f = True
                            fn_addr_taken_targets.update(c_p)
                            out_l[REG_IDX[rd]] = make_val(
                                has_unresolved=unres_f,
                                code_ptrs=frozenset(c_p),
                                pic_offs=frozenset(p_o),
                            )
                    else:
                        out_l[REG_IDX[rd]] = VAL_UNRES
                if mo["wb_kind"] is not None and rb in REG_IDX and rb != rd:
                    if mo["wb_kind"] in ("pre_imm", "post_imm"):
                        rv_b = st_in[REG_IDX[rb]]
                        wb_d = mo["wb_imm"]
                        out_l[REG_IDX[rb]] = make_val(
                            has_unresolved=rv_b.has_unresolved or rv_b.has_caller_lr or bool(rv_b.code_ptrs),
                            const_vals=TOP_SET if rv_b.const_vals is TOP_SET else frozenset(to_u32(v + wb_d) for v in set_elems(rv_b.const_vals)),
                            reloc_refs=TOP_SET if rv_b.reloc_refs is TOP_SET else frozenset(("SYM", rf[1], rf[2] + wb_d) for rf in set_elems(rv_b.reloc_refs) if rf[0] == "SYM"),
                            table_bases=TOP_SET if rv_b.table_bases is TOP_SET else frozenset((ds, to_u32(bv + wb_d)) for ds, bv in set_elems(rv_b.table_bases)),
                        )
                    else:
                        out_l[REG_IDX[rb]] = VAL_UNRES
                st_res = tuple(out_l)
                if cond_exec:
                    st_res, _ = join_state(st_in, st_res)
                return st_res, d_out

            # Default catch-all for any other GP-writing instruction (ldrb/ldrh/ldrd/mul/smlald/vmov/...)
            for wr in wregs:
                if wr in REG_IDX:
                    out_l[REG_IDX[wr]] = VAL_UNRES
            st_res = tuple(out_l)
            if cond_exec:
                st_res, _ = join_state(st_in, st_res)
            return st_res, d_out

        # Inner monotone worklist from entry idx = 0
        wq = deque()
        in_wq = [False] * n

        def enqueue_edge(v: int, st_v: tuple, d_v: int, sub_v: bool) -> None:
            if v < 0 or v >= n or is_data[v]:
                return
            changed = False
            if not reachable[v]:
                reachable[v] = True
                changed = True
            new_st, st_chg = join_state(val_in[v], st_v)
            if st_chg:
                val_in[v] = new_st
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
            enqueue_edge(0, entry_state, 0, False)

        while wq:
            u = wq.popleft()
            in_wq[u] = False
            st_u = val_in[u]
            d_u = depths_in[u]
            sub_u = in_local_subframe[u]

            st_out, d_out = apply_transfer(u, st_u, d_u, sub_u)

            # 1. Direct targets (branches, cbz, local_bl)
            if u in local_bl_indices:
                ret_idx = (u + 1) if (u + 1 < n and not is_data[u + 1]) else None
                ret_lr_v = make_val(code_ptrs=frozenset({ret_idx})) if ret_idx is not None else VAL_UNRES
                call_l = list(st_u)
                call_l[13] = ret_lr_v
                call_st = tuple(call_l)
                for t in direct_targets[u]:
                    dyn_succs[u].add(t)
                    enqueue_edge(t, call_st, d_out, True)
            else:
                for t in direct_targets[u]:
                    dyn_succs[u].add(t)
                    enqueue_edge(t, st_out, d_out, sub_u)

            # 2. Resolved inline jump-table targets (Pass 0a/0b)
            if resolved_targets[u]:
                for t in resolved_targets[u]:
                    dyn_succs[u].add(t)
                    enqueue_edge(t, st_out, d_out, sub_u)

            # 3. Indirect register call blx[<cc>] rT (Invariant 1.2 / 3D-R7 R7-F5)
            if reg_blx_target[u] is not None:
                treg, _ = reg_blx_target[u]
                rv_t = st_u[REG_IDX[treg]] if treg in REG_IDX else VAL_UNRES
                intra_t = set(rv_t.code_ptrs)
                if rv_t.has_unresolved and fn_addr_taken_targets:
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
                        enqueue_edge(t, call_st, d_out, True)

            # 4. bx[<cc>] lr / mov[<cc>] pc, lr (Invariant 2.4)
            if is_lr_jump[u]:
                rv_lr = st_u[13]
                for t in rv_lr.code_ptrs:
                    if t == u and alloc_bytes[u] == 0 and free_bytes[u] == 0:
                        continue
                    dyn_succs[u].add(t)
                    enqueue_edge(t, st_out, d_out, False)

            # 5. bx[<cc>] rT / mov[<cc>] pc, rT (rT != lr) (Invariant 1.2)
            if non_lr_reg_jump[u] is not None:
                treg, _ = non_lr_reg_jump[u]
                rv_t = st_u[REG_IDX[treg]] if treg in REG_IDX else VAL_UNRES
                for t in rv_t.code_ptrs:
                    if t == u and alloc_bytes[u] == 0 and free_bytes[u] == 0:
                        continue
                    dyn_succs[u].add(t)
                    enqueue_edge(t, st_out, d_out, sub_u)

            # 6. Non-inline ldr[<cc>][.w] pc, [rBase, ...] (Invariant 1.2)
            if non_inline_ldr_pc[u] is not None and not canonical_plt:
                mo_u, _ = non_inline_ldr_pc[u]
                rb_u = mo_u["base"]
                rv_b = st_u[REG_IDX[rb_u]] if rb_u in REG_IDX else VAL_UNRES
                t_set, _ = eval_ldr_pc_base(u, rv_b, mo_u)
                for t in t_set:
                    if t == u and alloc_bytes[u] == 0 and free_bytes[u] == 0:
                        continue
                    dyn_succs[u].add(t)
                    enqueue_edge(t, st_out, d_out, sub_u)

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
                                    anchors = set(set_elems(b_v.const_vals)) | {bv for _, bv in set_elems(b_v.table_bases)}
                                    anchors |= {instrs[t_b][0] for t_b in b_v.code_ptrs}
                                    anchors |= {rf[2] for rf in set_elems(b_v.reloc_refs) if rf[0] == "SYM"}
                                    for dsec, ss_s, ss_e, bv in set_elems(p_v.pic_offs):
                                        for anc in (anchors or {bv}):
                                            for t in scan_pic_table_with_anchor(dsec, ss_s, ss_e, anc):
                                                dyn_succs[u].add(t)
                                                enqueue_edge(t, st_out, d_out, sub_u)

            # 8. Fallthrough edge
            if not is_uncond_term[u] and u + 1 < n and not is_data[u + 1]:
                dyn_succs[u].add(u + 1)
                enqueue_edge(u + 1, st_out, d_out, sub_u)

        # If any blx rT had UNRESOLVED and fn_addr_taken_targets grew after blx was
        # processed, re-enqueue those blx nodes until fn_addr_taken_targets stabilizes.
        if fn_addr_taken_targets:
            need_blx_fix = False
            for u in range(n):
                if reachable[u] and reg_blx_target[u] is not None:
                    treg, _ = reg_blx_target[u]
                    rv_t = val_in[u][REG_IDX[treg]] if treg in REG_IDX else VAL_UNRES
                    if rv_t.has_unresolved and not fn_addr_taken_targets.issubset(blx_resolved_edges[u]):
                        need_blx_fix = True
                        if not in_wq[u]:
                            wq.append(u)
                            in_wq[u] = True
            while need_blx_fix and wq:
                u = wq.popleft()
                in_wq[u] = False
                st_u, d_u, sub_u = val_in[u], depths_in[u], in_local_subframe[u]
                st_out, d_out = apply_transfer(u, st_u, d_u, sub_u)
                if reg_blx_target[u] is not None:
                    treg, _ = reg_blx_target[u]
                    rv_t = st_u[REG_IDX[treg]] if treg in REG_IDX else VAL_UNRES
                    intra_t = set(rv_t.code_ptrs)
                    if rv_t.has_unresolved:
                        intra_t |= fn_addr_taken_targets
                    ret_idx = (u + 1) if (u + 1 < n and not is_data[u + 1]) else None
                    ret_lr_v = make_val(code_ptrs=frozenset({ret_idx})) if ret_idx is not None else VAL_UNRES
                    call_l = list(st_u)
                    call_l[13] = ret_lr_v
                    call_st = tuple(call_l)
                    for t in intra_t:
                        blx_resolved_edges[u].add(t)
                        dyn_succs[u].add(t)
                        enqueue_edge(t, call_st, d_out, True)
                for t in list(dyn_succs[u]):
                    if t != u + 1 or not is_uncond_term[u]:
                        enqueue_edge(t, st_out, d_out, sub_u)

        # --- Post-inner convergence checks for outer restart ---
        restart_needed = False

        # (1) Determine unique D_lr from caller_lr_saves and audit LR slot poisoning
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

        if new_D_lr is not None and not new_poisoned_lr:
            for u in range(n):
                if not reachable[u] or is_data[u] or u in caller_lr_saves:
                    continue
                _, _, ins_u, ops_u, _, _, _, _, _, mo_u = parsed_insns[u]
                if not (
                    RE_PUSH.match(ins_u) or RE_VPUSH.match(ins_u)
                    or RE_STORE.match(ins_u) or RE_SRS_DEC.match(ins_u)
                    or RE_SRS_INC.match(ins_u) or RE_VST_N.match(ins_u)
                ):
                    continue
                ivs = store_stack_interval(ins_u, ops_u, mo_u, depths_in[u], verified_fp_depths, val_in[u])
                if ivs is None:
                    new_poisoned_lr = True
                    break
                for lo_iv, hi_iv in ivs:
                    if lo_iv < new_D_lr and hi_iv > new_D_lr - 4:
                        new_poisoned_lr = True
                        break
                if new_poisoned_lr:
                    break

        if new_D_lr != known_D_lr or new_poisoned_lr != poisoned_lr:
            known_D_lr = new_D_lr
            poisoned_lr = new_poisoned_lr
            restart_needed = True

        # (2) Detect writable .data* table mutations via reachable stores
        new_mutated = set(mutated_tables)
        for u in range(n):
            if not reachable[u] or is_data[u]:
                continue
            _, _, ins_u, ops_u, _, _, _, _, _, mo_u = parsed_insns[u]
            base_reg_s = None
            disp_s = 0
            if (RE_STORE.match(ins_u) or RE_VST_N.match(ins_u)) and mo_u is not None:
                base_reg_s = mo_u["base"]
                disp_s = 0 if mo_u["wb_kind"] in ("post_imm", "post_reg") else (mo_u["disp"] if mo_u["off_kind"] == "imm" else 0)
            elif RE_STM_DEC.match(ins_u) or RE_STM_INC.match(ins_u) or RE_VSTM_DEC.match(ins_u) or RE_VSTM_INC.match(ins_u):
                mfr = RE_FIRST_REG.match(ops_u)
                if mfr:
                    base_reg_s = norm_reg(mfr.group(1))
            if base_reg_s in REG_IDX:
                rv_b = val_in[u][REG_IDX[base_reg_s]]
                refs_w, _ = extract_pure_table_refs(rv_b, disp_s)
                for dsec, ev in refs_w:
                    if is_writable_data_sec(dsec):
                        bnds = get_table_bounds(dsec, ev)
                        if bnds is not None:
                            new_mutated.add((dsec, bnds[2], bnds[3]))
        if new_mutated != mutated_tables:
            mutated_tables = new_mutated
            restart_needed = True

        # (3) Re-verify single-entry dominance on ALL inline JT guard windows
        #     and ALL Pass 0f FP setup/epilogue windows against converged CFG targets.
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

        newly_banned_fp = set()
        for fp_r, idx_s, idx_rs, idx_tm in fp_epilogue_windows:
            if any(k in final_target_indices for k in range(1, idx_s + 1)) or any(
                k in final_target_indices for k in range(idx_rs + 1, idx_tm + 1)
            ):
                newly_banned_fp.add(fp_r)
        if newly_banned_fp - banned_fp_regs:
            banned_fp_regs |= newly_banned_fp
            old_restores = set(valid_fp_restores.keys())
            valid_fp_restores, verified_fp_depths, fp_ind_tail_terms, fp_epilogue_windows = run_pass_0f(
                base_target_indices | final_target_indices, banned_fp_regs
            )
            for idx_r in old_restores - set(valid_fp_restores.keys()):
                raise SystemExit(
                    f"ERROR: Frame-pointer epilogue dominance violated in {fn_id} "
                    f"at 0x{instrs[idx_r][0]:x} ({instrs[idx_r][1]} {instrs[idx_r][2]})"
                )
            restart_needed = True

        if not restart_needed:
            break

    # -----------------------------------------------------------------------
    # Pass 2B: Exact max-depth worklist, positive-weight cycle detection,
    # unvisited cold-block sweep, and ALL strict Fail-Closed gates.
    # -----------------------------------------------------------------------
    succs = [sorted(dyn_succs[i]) for i in range(n)]

    all_target_indices = set(base_target_indices)
    for u in range(n):
        for v in dyn_succs[u]:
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

    # Enforce strict per-site abstract-interpretation Fail-Closed gates on all
    # reachable nodes BEFORE unvisited sweep (so real violations report cleanly).
    fn_touched_lr = (known_D_lr is not None) or fn_has_call_or_lr_touch
    for u in range(n):
        if not reachable[u] or is_data[u] or canonical_plt:
            continue
        _, ins_raw_u, ins_u, ops_u, _, _, _, cond_u, _, mo_u = parsed_insns[u]
        d_in_u = depth_in[u]
        d_out_u = out_depth_at(u)
        is_cond_u = not is_uncond(cond_u)

        # Gate A: Pass 0f indirect tail-call anti-backjump safety lock (Invariant 4)
        if u in fp_ind_tail_terms:
            tail_reg, _ = fp_ind_tail_terms[u]
            rv_tail = val_in[u][REG_IDX[tail_reg]] if tail_reg in REG_IDX else VAL_UNRES
            if rv_tail.code_ptrs or succs[u] or d_out_u != 0:
                raise SystemExit(
                    f"ERROR: FP epilogue indirect tail call may jump back into function in {fn_id} "
                    f"at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                )

        # Gate B: Stack-pop return verification (Invariant 2.3)
        if is_stack_pop_ret[u]:
            if known_D_lr is None or poisoned_lr or depths_in[u] == AMBIGUOUS_DEPTH or depths_in[u] is None:
                raise SystemExit(
                    f"ERROR: Stack-pop return with non-zero residual stack or unverified/poisoned LR slot "
                    f"in {fn_id} at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                )
            d_pc_slot, ret_pop_bytes = compute_stack_load_slot(ins_u, ops_u, mo_u, "r15", d_in_u, verified_fp_depths)
            d_ret = d_in_u + alloc_bytes[u] - ret_pop_bytes
            if d_pc_slot != known_D_lr or d_ret != 0 or depths_in[u] != d_in_u:
                raise SystemExit(
                    f"ERROR: Stack-pop return with non-zero residual stack or unverified/poisoned LR slot "
                    f"(slot={d_pc_slot}, D_lr={known_D_lr}, d_ret={d_ret}B) in {fn_id} "
                    f"at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                )

        # Gate C: bx[<cc>] lr / mov[<cc>] pc, lr adjudication (Invariant 2.4)
        if is_lr_jump[u]:
            rv_lr = val_in[u][13]
            if rv_lr.has_unresolved:
                if d_out_u > 0 or alloc_bytes[u] > 0 or is_cond_u:
                    raise SystemExit(
                        f"ERROR: Unresolved LR indirect jump with active stack frame ({d_out_u}B) "
                        f"in {fn_id} at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                    )
            if rv_lr.has_caller_lr:
                if (is_cond_u or fn_touched_lr) and (d_out_u != 0 or alloc_bytes[u] > 0):
                    raise SystemExit(
                        f"ERROR: LR return with non-zero stack frame ({d_out_u}B) "
                        f"in {fn_id} at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                    )
            if not rv_lr.has_caller_lr and not rv_lr.code_ptrs and (d_out_u > 0 or alloc_bytes[u] > 0 or is_cond_u):
                raise SystemExit(
                    f"ERROR: Unresolved LR indirect jump in {fn_id} "
                    f"at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                )

        # Gate D: bx[<cc>] rT / mov[<cc>] pc, rT (rT != lr) (Invariant 1.2)
        if non_lr_reg_jump[u] is not None:
            treg, _ = non_lr_reg_jump[u]
            rv_t = val_in[u][REG_IDX[treg]] if treg in REG_IDX else VAL_UNRES
            if not rv_t.is_pure_code_ptr():
                if d_out_u > 0 or alloc_bytes[u] > 0:
                    raise SystemExit(
                        f"ERROR: Unresolved indirect PC jump with active non-zero stack frame "
                        f"({d_out_u}B) in {fn_id} at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                    )

        # Gate E: Non-inline ldr[<cc>][.w] pc, [rBase, ...] (Invariant 1.2)
        if non_inline_ldr_pc[u] is not None:
            mo_l, _ = non_inline_ldr_pc[u]
            rb_l = mo_l["base"]
            rv_b = val_in[u][REG_IDX[rb_l]] if rb_l in REG_IDX else VAL_UNRES
            t_set, unres_b = eval_ldr_pc_base(u, rv_b, mo_l)
            if unres_b or not t_set:
                raise SystemExit(
                    f"ERROR: Unresolved non-inline ldr pc jump table in {fn_id} "
                    f"at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                )

        # Gate F: Single literal ldr pc,[pc,#imm] unresolved or other indirect PC
        if is_inline_jt[u] and not resolved_targets[u]:
            raise SystemExit(
                f"ERROR: Unresolved inline jump table in {fn_id} "
                f"at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
            )
        if other_indirect_pc[u] and not dyn_succs[u]:
            if d_out_u > 0 or alloc_bytes[u] > 0 or not is_uncond(cond_u):
                raise SystemExit(
                    f"ERROR: Unresolved indirect PC instruction in {fn_id} "
                    f"at 0x{instrs[u][0]:x} ({ins_raw_u} {ops_u})"
                )

    # Sweep any remaining unvisited/cold code components so dead blocks cannot
    # hide >= 4096B frames, positive-weight cycles, or malformed jump tables.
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
    dyn_relocs = {} if is_et_rel else load_dyn_relocs(unstripped)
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
            all_relocs, dyn_relocs, sym_table, sec_sym_ranges, sections, data_sections, is_et_rel,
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
