#!/bin/sh
# Build host only. A stock binary lacks the BT10 settings and DHCP safeguards.
set -eu
if [ "$#" -ne 1 ] || [ -z "$1" ] || [ "$1" = / ]; then
    echo "Usage: $0 DESTDIR" >&2
    exit 2
fi
case $1 in
    /*) dest=$1 ;;
    *)  dest=$PWD/$1 ;;
esac
# Accept an offline, caller-relative cache file as well as an absolute path.
binary=${BT10_AGH_BINARY:-}
case $binary in
    ""|/*) ;;
    *) binary=$PWD/$binary ;;
esac
CDPATH='' cd "$(dirname "$0")"
sha256sum -c SHA256SUMS
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' INT TERM HUP
if [ -z "$binary" ]; then
    binary="$tmp/AdGuardHome"
    sh ./build-bt10.sh "$binary"
fi
grep -aqF 'BT10_AGH_CLOCK' "$binary" && grep -aqF 'BT10_AGH_PROXY' "$binary" && grep -aqF 'BT10_AGH_DIR' "$binary" &&
    grep -aqF 'BT10 settings recovered from backup' "$binary" &&
    grep -aqF 'incomplete BT10 settings' "$binary" || {
    echo "BT10 requires the managed AdGuard Home build" >&2
    exit 1
}
share=$dest/usr/share/adguardhome
install -d "$dest/usr/sbin" "$share/licenses"
install -m 0755 "$binary" "$dest/usr/sbin/AdGuardHome"
install -m 0644 AdGuardHome.yaml resolv.conf SOURCES.txt "$share/"
# Incremental builds may reuse R21 staging. Remove only the old image seeds.
for id in 1 5 21 33 48; do
    rm -f "$share/$id.txt"
done
install -m 0644 licenses/*.txt "$share/licenses/"
