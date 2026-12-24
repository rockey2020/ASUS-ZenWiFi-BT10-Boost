#!/bin/sh
# Developer-only regeneration on Linux x86_64. Firmware builds are offline.
set -eu
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' INT TERM HUP
cp sbqr-entry.mjs "$tmp"
(
    cd "$tmp"
    curl -fsSL https://registry.npmjs.org/@paulmillr/qr/-/qr-0.3.0.tgz -o qr.tgz
    curl -fsSL https://registry.npmjs.org/@esbuild/linux-x64/-/linux-x64-0.28.2.tgz -o esbuild.tgz
    sha256sum -c <<'SUMS'
d32744663a484e79f24d9fe06b8699c31cfb29a45b547414fb3bd71a28843236  qr.tgz
9573bb2233aab0f9ea7647d5cca9726113cc1768de61d66b17267f4db84488f6  esbuild.tgz
SUMS
    mkdir vendor
    tar -xzf qr.tgz --strip-components=2 -C vendor package/esm/index.js package/esm/decode.js
    tar -xOzf qr.tgz package/LICENSE-MIT > LICENSES.txt
    tar -xzf esbuild.tgz --strip-components=2 package/bin/esbuild
    # ZXing and other phone apps can emit a single-byte UTF-8 ECI marker.
    # Reject unsupported character sets instead of returning damaged credentials.
    sed -i '/const countBits = info.lengthBits(version, mode);/i\
        if (mode === "eci") {\
            if (toNum(readBits(8)) !== 26) throw new Error("Unsupported ECI");\
            continue;\
        }' vendor/decode.js
    grep -q 'Unsupported ECI' vendor/decode.js
    ./esbuild sbqr-entry.mjs --bundle --minify --platform=browser --target=es2019 \
        --legal-comments=none --banner:js='/*! Includes @paulmillr/qr 0.3.0 (c) 2023 Paul Miller, MIT. See /usr/share/sing-box/qr-LICENSES.txt */' \
        --outfile=sbqr.js
)
install -m 0644 "$tmp/sbqr.js" "$tmp/LICENSES.txt" .
sha256sum sbqr.js LICENSES.txt > SHA256SUMS
