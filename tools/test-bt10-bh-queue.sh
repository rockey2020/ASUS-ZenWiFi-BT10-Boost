#!/bin/sh
# Offline. Optional ARM_CC, QEMU_ARM and BT10_ROOTFS enable the SDK replay.
set -eu
tools=$(cd "$(dirname "$0")" && pwd)
rc=$tools/../asuswrt/release/src/router/rc
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' HUP INT TERM
cd "$tmp"
build() {
	set -- "$1" -std=gnu99 -O2 -Wall -Wextra -Werror -I"$rc"
	"$@" -c "$rc/bt10_bh_queue.c" -o production.o
	"$@" "$tools/test-bt10-bh-queue.c" -o replay
}
build "${CC:-cc}"
./replay
if [ -n "${ARM_CC:-}" ]; then
	build "$ARM_CC"
	LD_LIBRARY_PATH=${QEMU_LIBS:-} "${QEMU_ARM:-qemu-arm}" -L "${BT10_ROOTFS:?}" \
		-E "LD_LIBRARY_PATH=$BT10_ROOTFS/lib:$BT10_ROOTFS/usr/lib" ./replay
fi
