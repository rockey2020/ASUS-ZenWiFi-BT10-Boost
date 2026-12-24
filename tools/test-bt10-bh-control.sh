#!/bin/sh
# Host-only simulation. --trace emits a synthetic 72h CSV. --replay FILE
# reads one egress and emits the same format with computed target rates.
set -eu
tools=$(cd "$(dirname "$0")" && pwd)
rc=$tools/../asuswrt/release/src/router/rc
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' HUP INT TERM
"${CC:-cc}" -std=gnu99 -O2 -Wall -Wextra -Werror -I"$rc" \
    "$tools/test-bt10-bh-control.c" "$rc/bt10_bh_control.c" -o "$tmp/control"
"$tmp/control" "$@"
if [ "$#" -eq 0 ]; then
    "$tmp/control" --trace > "$tmp/trace"
    "$tmp/control" --replay "$tmp/trace" > "$tmp/replayed"
    cmp "$tmp/trace" "$tmp/replayed"
fi
