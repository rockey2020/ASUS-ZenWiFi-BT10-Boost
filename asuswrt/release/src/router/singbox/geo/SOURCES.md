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
download or compiler. On the build host, Python 3 with zlib rewrites only
the SRS v2 compression envelope using stored DEFLATE blocks. This lets the
outer SquashFS XZ compressor see the original IP ranges. The installer
checks every decoded payload against the pinned source, byte for byte.
The source hashes apply to the original files. The router reads the staged
SRS files directly and keeps its existing compression for JFFS updates.

## Reproduction and full coverage check

Use Linux x86-64 with Python 3.9+, curl, GNU coreutils and tar. Run in a
working copy of this directory. `rebuild.py` rewrites the rules, region list
and checksums. To check existing files without modifying them, skip the
rebuild command and run `verify.py` directly. Keep the pinned CSV for reuse.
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

## On-device monthly updates

The embedded set is also the offline fallback. The BT10 rc build installs
`/usr/sbin/bt10-geo-update` alongside the existing sing-box service. While
regional routing is running and the router clock has synchronized, the
watchdog schedules a local check every 24 hours. A signed-in administrator
can also request a check. Neither the watchdog nor the web server performs
the network transfer. Manual and automatic checks for the same collection
share a nonblocking lock. DB-IP and supplemental updates use separate locks.
Each worker sets a five-minute timeout.

The [publisher](../../../../../../tools/publish-bt10-rules.py)
reads the [official release page](https://db-ip.com/db/download/ip-to-country-lite)
and the monthly CSV archive on `download.db-ip.com`. The router fetches
[dbip.json](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-rules/dbip.json)
and `dbip/<sha256>.csv.gz` via jsDelivr from the `bt10-rules` branch. When
the active set already matches the UTC month, the check is local. Otherwise,
the worker verifies the UTC month, compressed length, SHA-256 of the archive
and the upstream SHA-1 of the uncompressed CSV. Router downloads require
HTTPS and reject redirects.
The manifest and data share a trust boundary. A stale month, incomplete
CDN publication or failed check leaves the previous rules in use.
The archive is limited to 12 MiB compressed and 64 MiB uncompressed.
The parser checks gzip integrity, sequential address coverage for both
families, the supported country list and range counts. An unexpected format
or region change needs a firmware update before it will be accepted.

The converter preserves the IPv4 and IPv6 inclusive ranges in the SRS IP-set
format used by sing-box 1.14.10. The same CC BY 4.0 attribution and change
notice apply to the monthly DB-IP data. The management page identifies the
active release. The worker runs sing-box check in batches, copies the new
sets into an inactive JFFS slot and verifies the SHA-256 of the complete
ordered set, version and slot before publishing the marker. Only that marker
selects a new version. An interrupted attempt cannot select a partial set.
The checksum detects accidental damage. A local administrator with write
access can replace both the data and the marker.

The bundled fallback stays available on read-only storage. If a future
firmware bumps its month, update `GEO_BUILTIN` in store.h and refresh the
pinned replay tests along with the source snapshot and attribution.
