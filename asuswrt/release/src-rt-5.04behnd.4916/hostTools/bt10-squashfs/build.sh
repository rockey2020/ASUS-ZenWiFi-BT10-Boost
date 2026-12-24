#!/bin/bash
# Build a private host tool, without changing the SDK's mksquashfs.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
out=$1
mkdir -p "$out"
out=$(cd "$out" && pwd)
tmp=$(mktemp -d "$out/pack.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
cd "$here"
echo '9c4974e07c61547dae14af4ed1f358b7d04618ae194e54d6be72ee126f0d2f53  squashfs-tools-4.6.1.tar.gz' | sha256sum -c -
tar -xzf squashfs-tools-4.6.1.tar.gz -C "$tmp"
cd "$tmp/squashfs-tools-4.6.1/squashfs-tools"
cp "$here/bt10-xz.h" .
sed -i '/^struct compressor xz_comp_ops =/i #include "bt10-xz.h"
s/\.compress = xz_compress,/.compress = bt10_xz_compress,/' xz_wrapper.c
grep -q '\.compress = bt10_xz_compress,' xz_wrapper.c
# Keep cross compiler and router CFLAGS out of the host compressor.
env -u CFLAGS -u CPPFLAGS -u LDFLAGS -u MAKEFLAGS -u MFLAGS -u MAKEOVERRIDES \
    make -j2 mksquashfs CC="${HOSTCC:-cc}" GZIP_SUPPORT=0 XZ_SUPPORT=1 \
    COMP_DEFAULT=xz XATTR_SUPPORT=0 XATTR_DEFAULT=0
mv mksquashfs "$out/bt10-mksquashfs"
