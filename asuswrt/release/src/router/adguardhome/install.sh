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
CDPATH='' cd "$(dirname "$0")"
sha256sum -c SHA256SUMS
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' INT TERM HUP
tar -xzf AdGuardHome_linux_armv7.tar.gz -C "$tmp" ./AdGuardHome/AdGuardHome
share=$dest/usr/share/adguardhome
install -d "$dest/usr/sbin" "$share/licenses"
install -m 0755 "$tmp/AdGuardHome/AdGuardHome" "$dest/usr/sbin/AdGuardHome"
install -m 0644 AdGuardHome.yaml resolv.conf SOURCES.txt "$share/"
install -m 0644 filter_1.txt "$share/1.txt"
install -m 0644 licenses/*.txt "$share/licenses/"
