# BT10 destination-IP region sets

[IP Geolocation by DB-IP](https://db-ip.com/). The data comes from the
[December 2026 IP to Country Lite database](https://db-ip.com/db/download/ip-to-country-lite).
The [attribution and change notice](NOTICE.txt) and the
[CC BY 4.0 license](CC-BY-4.0.txt) ship with the rules. Retain the DB-IP link
on pages using the data. The license text comes from
[Creative Commons](https://creativecommons.org/licenses/by/4.0/legalcode.txt).

The input contained 711,243 inclusive IPv4 and IPv6 ranges. The conversion
preserves their coverage by splitting each range into CIDRs. The 18 `ZZ`
ranges are omitted. There are 250 destination codes, including DB-IP's
`XK` code. Some regions have only one address family in the source. An
unmatched address falls back to the configured routing policy, subject to
the router's existing rules for local, blocked and reserved addresses.

The database estimates the location of the destination IP. Results can
differ from the location of a website operator or a domain registration,
particularly for CDNs, anycast addresses and VPNs.

## Offline builds

Run `sh install.sh DESTDIR` from this directory. It verifies [SHA256SUMS](SHA256SUMS)
and matches the available codes to [regions.h](regions.h). It installs the
binary SRS files and attribution into `/usr/share/sing-box/geo/` in the staging
directory. Firmware builds use the checked-in sets and require no DB-IP
download or compiler.

## Reproduction and full coverage check

Use Linux x86-64 with Python 3.9+, curl, GNU coreutils and tar in this
directory. Retain a copy of the versioned CSV if upstream rotates old files.
The compiler comes from the [sing-box v1.14.10 release](https://github.com/SagerNet/sing-box/releases/tag/v1.14.10).

```sh
set -eu
tmp=$(mktemp -d)
archive="$tmp/sing-box-1.14.10-linux-amd64.tar.gz"
csv="$tmp/dbip-country-lite-2026-12.csv.gz"
curl -fsSL https://github.com/SagerNet/sing-box/releases/download/v1.14.10/sing-box-1.14.10-linux-amd64.tar.gz -o "$archive"
echo "735c69efe07748af75f29ab5cb6c75b233980cc8591cb8439b037e2d1d1d00ef  $archive" | sha256sum -c -
tar -xzf "$archive" -C "$tmp" sing-box-1.14.10-linux-amd64/sing-box
exe="$tmp/sing-box-1.14.10-linux-amd64/sing-box"
curl -fsSL https://download.db-ip.com/free/dbip-country-lite-2026-12.csv.gz -o "$csv"
python3 -B rebuild.py "$exe" "$csv"
python3 -B verify.py "$exe" "$csv"
```

The compiler executable and the decompressed CSV are pinned by SHA-256 in
[rebuild.py](rebuild.py). The uncompressed CSV SHA-256 is
`e6737dffa9fa0b5586ae25ccfebfd8fcc3d81bcc85e842735d414495a1c50fa0`.
Its SHA-1 matches DB-IP's published checksum
`54e57bdfda449e0be2dc91c3331e1a6aa6f5d7ac`.
[verify.py](verify.py) decompiles every set and compares all coverage
intervals to the CSV by region and address family. Supply a third argument
to check the rule directory extracted from a built image.
