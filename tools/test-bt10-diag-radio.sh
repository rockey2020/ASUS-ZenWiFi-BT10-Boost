#!/bin/sh
# No network, router, shell commands from the diagnostic code or live driver.
set -eu
tools=$(cd "$(dirname "$0")" && pwd)
sdk=$tools/../asuswrt/release/src-rt-5.04behnd.4916/bcmdrivers/broadcom/net/wl/impl103/main
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' INT TERM HUP
cd "$tmp"
"${CC:-cc}" -std=gnu99 -O2 -D_GNU_SOURCE -DWL11BE -Wall -Wextra -Werror \
    -I"$sdk/components/wlioctl/include" -I"$sdk/components/proto/include" \
    -I"$sdk/src/include" -I"$sdk/src/shared/bcmwifi/include" \
    "$tools/test-bt10-diag-radio.c" -o radio
${RUNNER:-} ./radio
