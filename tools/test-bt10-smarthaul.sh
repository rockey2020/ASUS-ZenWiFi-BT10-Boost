#!/bin/sh
# Offline test. Requires a C compiler, the impl103 SDK in this tree and json-c.
set -eu
tools=$(cd "$(dirname "$0")" && pwd)
rel=$tools/../asuswrt/release
sdk=$rel/src-rt-5.04behnd.4916/bcmdrivers/broadcom/net/wl/impl103/main
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' INT TERM HUP
cc=$(command -v cc)
channels=$sdk/src/shared/bcmwifi/src/bcmwifi_channels.c
# Mirror the BT10 router_defaults entry used by rc/init.c when restoring a
# missing key. Catch drift between the behavioral fixture and production.
factory=$(awk -F '"' '$2 == "smarthaul_enable" { print $4 }' "$rel/src/router/shared/defaults.c")
[ "$factory" = 1 ] || { echo "Expected one smarthaul_enable=1 BT10 factory entry" >&2; exit 1; }
cd "$tmp"
# Prefer installed headers. Otherwise use public iterator calls from the
# bundled headers and the json-c runtime present on Debian build machines.
# Alternatively test the actual ARM ABI against an unpacked BT10 root.
if [ -n "${BT10_ARM_ROOT:-}" ]; then
	cc=$(command -v "${BT10_ARM_CC:-arm-linux-gcc}")
	channels=
	set -- -I"${BT10_JSON_INCLUDE:?set to configured ARM json-c headers}" \
		-L"$BT10_ARM_ROOT/usr/lib" -ljson-c -Wl,--allow-shlib-undefined -lshared
elif command -v pkg-config >/dev/null && pkg-config --exists json-c; then
	set -- $(pkg-config --cflags --libs json-c)
else
	echo '#define JSON_C_HAVE_INTTYPES_H 1' > json_config.h
	set -- -I"$rel/src/router/json-c" -I. -l:libjson-c.so.5
fi
"$cc" -D_GNU_SOURCE -DWL11BE -std=gnu99 -O2 -Wall -Wextra -Werror \
	-ffunction-sections -Wl,--gc-sections \
	-I"$sdk/components/wlioctl/include" -I"$sdk/components/proto/include" \
	-I"$sdk/src/include" -I"$sdk/src/shared/bcmwifi/include" \
	"$tools/test-bt10-smarthaul.c" ${channels:+"$channels"} "$@" -o test
if [ -n "${BT10_ARM_ROOT:-}" ]; then
	"${BT10_QEMU:-qemu-arm}" -L "$BT10_ARM_ROOT" \
		-E LD_LIBRARY_PATH="$BT10_ARM_ROOT/lib:$BT10_ARM_ROOT/usr/lib" ./test "$factory"
else
	./test "$factory"
fi
