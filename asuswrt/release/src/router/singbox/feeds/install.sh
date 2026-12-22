#!/bin/sh
# Build-host only. Verify every firmware asset before touching the destination.
set -eu
if [ "$#" -ne 1 ] || [ -z "$1" ]; then
    echo "Usage: $0 DESTDIR" >&2
    exit 2
fi
mkdir -p "$1"
dest=$(CDPATH='' cd -P "$1" && pwd -P)
if [ "$dest" = / ]; then
    echo "Refusing to install into host root" >&2
    exit 1
fi
CDPATH='' cd "$(dirname "$0")"
sha256sum -c SHA256SUMS
out="$dest/usr/share/sing-box/feeds"
install -d "$out"
install -m 0644 dw-cn.srs dw-cnip.srs dw-proxy.srs ls-cn.srs \
    NOTICE.txt GPL-3.0.txt CC-BY-SA-4.0.txt "$out/"
