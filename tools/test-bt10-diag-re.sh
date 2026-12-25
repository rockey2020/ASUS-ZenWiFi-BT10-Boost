#!/bin/sh
set -eu
base=$(cd "$(dirname "$0")/.." && pwd)
router=$base/asuswrt/release/src/router
sdk=$base/asuswrt/release/src-rt-5.04behnd.4916/bcmdrivers/broadcom/net/wl/impl103/main
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
: "${JSON_C_CFLAGS:=$(pkg-config --cflags json-c)}"
: "${JSON_C_LIBS:=$(pkg-config --libs json-c)}"
${CC:-cc} -std=gnu99 -D_GNU_SOURCE -DWL11BE -Wall -Wextra -Werror -O2 \
    -DRTCONFIG_MAX_RE=16 -DRTCONFIG_MLO -DRTCONFIG_MULTILAN_MWL \
    -DRTCONFIG_BHCOST_OPT -DRTCONFIG_PREFERAP_RE_SELFOPT \
    -I"$sdk/components/wlioctl/include" -I"$sdk/components/proto/include" \
    -I"$sdk/src/include" -I"$sdk/src/shared/bcmwifi/include" \
    -I"$router" $JSON_C_CFLAGS ${CFLAGS:-} "$base/tools/test-bt10-diag-re.c" $JSON_C_LIBS -ffunction-sections -Wl,--gc-sections -o re
${RUNNER:-} ./re
