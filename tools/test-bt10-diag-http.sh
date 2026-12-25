#!/bin/sh
set -eu
root=$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)
router=$root/asuswrt/release/src/router
dir=$(mktemp -d)
trap 'rm -rf "$dir"' EXIT
cd "$dir"
for name in bt10_diag bt10_diag_status; do
    grep -F "{ \"$name.cgi\", \"application/json\"" "$router/httpd/web.c" |
        grep -q 'no-store.*nosniff.*bt10_diag_input, bt10_diag_output, do_auth'
done
grep -q '&& strcmp(handler->pattern, "bt10_diag_status.cgi")' "$router/httpd/httpd.c"
grep -q 'if (!diag_route || strcmp(file, handler->pattern)' "$router/httpd/httpd.c"
: "${JSON_C_CFLAGS:=$(pkg-config --cflags json-c)}"
: "${JSON_C_LIBS:=$(pkg-config --libs json-c)}"
# CC, JSON_C_* and RUNNER may point at the firmware SDK and QEMU.
${CC:-cc} -std=gnu99 -Wall -Wextra -Werror ${CFLAGS:-} -I"$router" $JSON_C_CFLAGS \
    "$root/tools/test-bt10-diag-http.c" $JSON_C_LIBS -o test-http
${RUNNER:-} ./test-http
