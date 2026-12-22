#!/bin/sh
# Run on the build host only. Keep the release binary intact.
set -eu
if [ "$#" -ne 1 ] || [ -z "$1" ]; then
    echo "Usage: $0 DESTDIR" >&2
    exit 2
fi
case $1 in
    /*) dest=$1 ;;
    *) dest=$PWD/$1 ;;
esac
CDPATH='' cd "$(dirname "$0")"
sha256sum -c SHA256SUMS
(cd qr && sha256sum -c SHA256SUMS)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' INT TERM HUP
archive=sing-box-1.14.10-linux-armv7
tar -xzf "$archive.tar.gz" -C "$tmp" "$archive/sing-box"
mkdir -p "$dest"
dest=$(CDPATH='' cd -P "$dest" && pwd -P)
if [ "$dest" = / ]; then
    echo "Refusing to install into host root" >&2
    exit 2
fi
install -d "$dest/usr/sbin" "$dest/usr/share/sing-box"
install -m 0755 "$tmp/$archive/sing-box" "$dest/usr/sbin/sing-box"
install -m 0644 LICENSE "$dest/usr/share/sing-box/LICENSE"
install -m 0644 qr/LICENSES.txt "$dest/usr/share/sing-box/qr-LICENSES.txt"
sh geo/install.sh "$dest"
sh feeds/install.sh "$dest"
