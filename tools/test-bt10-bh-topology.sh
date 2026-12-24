#!/bin/sh
# Offline fixtures against impl103 headers. CC and RUNNER can select ARM/QEMU.
set -eu
tools=$(cd "$(dirname "$0")" && pwd)
rel=$tools/../asuswrt/release
sdk=$rel/src-rt-5.04behnd.4916/bcmdrivers/broadcom/net/wl/impl103/main
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' INT TERM HUP
cd "$tmp"
echo '#define JSON_C_HAVE_INTTYPES_H 1' > json_config.h
"${CC:-cc}" -std=gnu99 -D_GNU_SOURCE -D_FILE_OFFSET_BITS=64 -DWL11BE -Wall -Wextra -Werror -O2 \
	-DRTCONFIG_MAX_RE=16 -DRTCONFIG_MLO -DRTCONFIG_MULTILAN_MWL \
	-DRTCONFIG_BHCOST_OPT -DRTCONFIG_PREFERAP_RE_SELFOPT \
	-I"$sdk/components/wlioctl/include" -I"$sdk/components/proto/include" \
	-I"$sdk/src/include" -I"$sdk/src/shared/bcmwifi/include" \
	-I"$rel/src/router/json-c" -I. "$tools/test-bt10-bh-topology.c" -o test
${RUNNER:-} ./test
