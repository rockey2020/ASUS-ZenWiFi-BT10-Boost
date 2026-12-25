#!/bin/sh
set -eu
base=$(cd "$(dirname "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
${CC:-cc} -D_GNU_SOURCE -std=gnu99 -O2 -Wall -Wextra -Werror -I"$base/asuswrt/release/src/router" \
   ${CFLAGS:-} ${TLS_CFLAGS:-} "$base/tools/test-bt10-diag-peer.c" ${TLS_LIBS:--lssl -lcrypto} -o "$tmp/test"
${RUNNER:-} "$tmp/test" >"$tmp/result"
grep -F 'PASS paired TLS 1.3' "$tmp/result"
