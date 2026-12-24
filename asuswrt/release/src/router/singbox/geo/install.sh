#!/bin/sh
# Offline, host-side installer for the BT10 firmware staging directory.
set -eu
export LC_ALL=C
if [ "$#" -ne 1 ] || [ -z "$1" ]; then
    echo "Usage: $0 DESTDIR" >&2
    exit 2
fi
mkdir -p "$1"
dest=$(CDPATH='' cd -P "$1" && pwd -P)
if [ "$dest" = / ]; then
    echo "Refusing to install into host root" >&2
    exit 2
fi
CDPATH='' cd "$(dirname "$0")"
sha256sum -c SHA256SUMS >/dev/null
codes=$(sed -n 's|^[0-9a-f]\{64\}  rules/\([A-Z][A-Z]\)\.srs$|\1|p' SHA256SUMS | paste -sd ' ' -)
if [ -z "$codes" ] || [ "$(cat regions.h)" != "#define SB_REGIONS \"$codes\"" ]; then
    echo "The installed rule list would differ from the BT10 region selector" >&2
    exit 1
fi
out="$dest/usr/share/sing-box/geo"
install -d "$out"
install -m 0644 NOTICE.txt CC-BY-4.0.txt "$out/"
# Let SquashFS compress the ranges instead of an already compressed stream.
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' INT TERM HUP
python3 -B stage.py "$tmp" $codes
install -m 0644 "$tmp"/*.srs "$out/"
