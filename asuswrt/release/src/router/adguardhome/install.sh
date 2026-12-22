#!/bin/sh
# Build host only. Keep the static ARMv7 release executable unmodified.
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
cache=${BT10_STEVENBLACK_FILE:-}
case $cache in
    ""|/*) ;;
    *) cache=$PWD/$cache ;;
esac
CDPATH='' cd "$(dirname "$0")"
sha256sum -c SHA256SUMS
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' INT TERM HUP
# StevenBlack combines third-party sources with separate redistribution terms.
# Pin the same snapshot as the other lists and verify before touching DESTDIR.
if [ -n "$cache" ]; then
    cp "$cache" "$tmp/filter_33.txt"
else
    rev=7554c9e76bc773124d2b2a7eb258805ce9fe8f77
    curl --fail --silent --show-error --location --proto '=https' --retry 2 --max-time 90 \
        "https://raw.githubusercontent.com/AdguardTeam/HostlistsRegistry/$rev/assets/filter_33.txt" \
        -o "$tmp/filter_33.txt"
fi
(cd "$tmp" && sha256sum -c -) < StevenBlack.sha256
tar -xzf AdGuardHome_linux_armv7.tar.gz -C "$tmp" ./AdGuardHome/AdGuardHome
share=$dest/usr/share/adguardhome
install -d "$dest/usr/sbin" "$share/licenses"
install -m 0755 "$tmp/AdGuardHome/AdGuardHome" "$dest/usr/sbin/AdGuardHome"
install -m 0644 AdGuardHome.yaml resolv.conf SOURCES.txt "$share/"
for id in 1 5 21 48; do
    install -m 0644 "filter_$id.txt" "$share/$id.txt"
done
install -m 0644 "$tmp/filter_33.txt" "$share/33.txt"
install -m 0644 licenses/*.txt "$share/licenses/"
