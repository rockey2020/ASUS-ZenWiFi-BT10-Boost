#!/usr/bin/env bash
# Keep vendor build output, tags and host-specific paths outside the source tree.
set -euo pipefail
if [[ $# != 2 ]]; then
    echo "Usage: $0 NEW_BUILD_DIRECTORY PATH_TO_BRCM_ARM_HND" >&2
    exit 2
fi
repo=$(cd "$(dirname "$0")/.." && pwd -P)
out=$(realpath -m -- "$1")
tools=$(realpath -e -- "$2")
for path in "$out" "$tools"; do
    [[ $path =~ ^/[a-zA-Z0-9_./+-]+$ ]] || { echo "Unsupported build path: $path" >&2; exit 2; }
done
if [[ -e $out || $out/ == "$repo/"* ]]; then
    echo "Choose a new directory outside $repo" >&2
    exit 2
fi
suffix=gcc-10.3-linux-4.19-glibc-2.32-binutils-2.36.1
for arch in arm_softfp arm aarch64; do
    compiler=arm-linux-gcc
    if [[ $arch == aarch64 ]]; then compiler=aarch64-linux-gcc; fi
    "$tools/crosstools-$arch-$suffix/usr/bin/$compiler" -dumpmachine
done
git clone --local --no-hardlinks --no-checkout "$repo" "$out"
cd "$out"
git checkout --quiet --detach "$(git -C "$repo" rev-parse HEAD)"
git remote remove origin
# Use the version pinned in this checkout, including when rebuilding an older tag.
extendno=$(python3 tools/bt10-version.py extendno)

# Git omits empty directories. Never follow a vendor symlink outside the clone.
while IFS= read -r path; do
    [[ $path == asuswrt/* && $(realpath -m -- "$path") == "$out/$path" ]] || exit 1
    mkdir -p -- "$path"
done < "$repo/tools/asus-empty-dirs.txt"
# U-Boot already substitutes TOOLCHAIN_BASE. Leave its .conf files and
# Makefile intact, including the pattern it uses for the substitution.
for file in asuswrt/release/src-rt/platform.mak asuswrt/release/src/router/{Makefile,common.mak,iproute2-*/Makefile}; do
    [[ -f $file && ! -L $file ]] || continue
    sed -i "s|/opt/toolchains|$tools|g" "$file"
done
target=asuswrt/release/src-rt-5.04behnd.4916
sed -i 's/^PERL5LIB=$(HOSTTOOLS_PERL_LIB)$/PERL5LIB:=$(HOSTTOOLS_PERL_LIB):$(PERL5LIB)/' "$target/make.common"

# Newer host GCC versions reject declarations in legacy host utilities.
# Leave all cross compiler flags untouched.
mkdir .hostbin
if [[ $(gcc -dumpversion | cut -d. -f1) -ge 14 ]]; then
    cat > .hostbin/gcc <<'HOSTCC'
#!/bin/sh
exec /usr/bin/gcc -fcommon -Wno-error=implicit-int -Wno-error=implicit-function-declaration -Wno-error=incompatible-pointer-types "$@"
HOSTCC
    chmod +x .hostbin/gcc
    ln -s gcc .hostbin/cc
fi
cat > bt10-make <<BUILD
#!/usr/bin/env bash
set -eu
cd "$out/$target"
export TOOLCHAIN_BASE="$tools"
export PATH="$out/.hostbin:\$PATH:$tools/crosstools-arm_softfp-$suffix/usr/bin:$tools/crosstools-aarch64-$suffix/usr/bin"
export LC_ALL=C LANG=C CONFIG_SHELL=/bin/bash
exec make SHELL=/bin/bash RCNO= EXTENDNO=$extendno "\$@"
BUILD
chmod +x bt10-make
echo "Prepared $(git rev-parse --short HEAD). Start a build with $out/bt10-make bt10"
