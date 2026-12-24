# BT10 supplemental rule snapshots

[feeds.json](feeds.json) records the exact `bt10-rules` revision, byte count
and SHA-256 of each bundled SRS file. It is copied from the distribution
branch. The firmware build uses these local snapshots without downloading
rules or running a compiler. [install.sh](install.sh) verifies
[SHA256SUMS](SHA256SUMS) before copying the four binaries, [attribution](NOTICE.txt)
and two license texts. The manifest stays in the source tree.

| Bundled file | Upstream path | Content |
| --- | --- | --- |
| dw-cn.srs | DustinWin `cn.srs` | Mainland China domains and suffixes |
| dw-cnip.srs | DustinWin `cnip.srs` | Mainland China IP networks |
| dw-proxy.srs | DustinWin `proxy.srs` | Proxy domains and suffixes |
| ls-cn.srs | Loyalsoldier `srs/cn.srs` | BGP-announced Mainland China IP networks |

## Provenance and redistribution

The [publisher](../../../../../../tools/publish-bt10-rules.py) verifies the
DustinWin release digests for the SRS and JSON files, and the Loyalsoldier
Git blob ID for the SRS. The [distribution branch](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/tree/bt10-rules)
stores each SRS as `feeds/<sha256>.srs`. The bundled copies retain the
upstream bytes under local filenames.

- [DustinWin/ruleset_geodata](https://github.com/DustinWin/ruleset_geodata/releases/tag/sing-box-ruleset)
  distributes the three `dw-` rules under [GPL v3](GPL-3.0.txt). Each
  corresponding archive in [source/](source/) is a copy of
  `feeds/source/<srs-sha256>.json.gz` from the distribution branch. Keep the
  corresponding sources, reproduction script and license available.
- [Loyalsoldier/geoip](https://github.com/Loyalsoldier/geoip/tree/release/srs)
  distributes `srs/cn.srs` under [CC BY-SA 4.0](CC-BY-SA-4.0.txt) using
  data from [gaoyifan/china-operator-ip](https://github.com/gaoyifan/china-operator-ip).
  [ls-cn.txt.gz](source/ls-cn.txt.gz) contains equivalent CIDR text
  reconstructed by decompiling the bundled SRS. It preserves the ordered
  IP prefixes for recompilation. The original upstream text was not copied.
  Retain attribution and the license when redistributing.

IP and domain lists may overlap. IP assignments can differ from the
[DB-IP geographic data](../geo/SOURCES.md).

## Offline reproduction

Use Python 3.9+ and the [sing-box v1.14.10 Linux amd64 executable](../geo/SOURCES.md).
From this directory, set `SING_BOX` to its absolute path. The verifier
reconstructs the three JSON rule sets and a version 1 `ip_cidr` rule
from the CIDR list, then compares all four compiled SRS files byte for byte.

```sh
sha256sum -c SHA256SUMS
sha256sum -c source/SHA256SUMS
python3 -B verify.py "$SING_BOX"
```

To verify a staged build or extracted image of this same snapshot,
run `python3 -B verify.py "$SING_BOX" "$ROOTFS/usr/share/sing-box/feeds"`.
For a released image, check out its firmware tag before comparing files.

## Refreshing the bundled snapshot

Set `DIST` to a verified checkout of the `bt10-rules` branch. Use a clean
working copy of the firmware source. Run from this directory.

```sh
python3 -B sync.py "$DIST" "$SING_BOX"
python3 -B test_sync.py "$SING_BOX"
```

[sync.py](sync.py) verifies both local checksum lists, the distribution
manifest, and the objects named by their SHA-256 digests. An identical
manifest requires matching SRS files and DustinWin source archives. In
that case the script exits without running a compiler or writing files.
For a changed snapshot it checks the compiler SHA-256, reconstructs the
Loyalsoldier CIDRs, and stages and recompiles all four rules before
replacing changed files. It rejects older revisions and conflicting
content at the same revision. The caller updates
[`FEEDS_BUILTIN`](../geo/store.h) to the manifest revision in the same
firmware commit.

## Runtime updates

The router reads [feeds.json](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-rules/feeds.json)
and downloads only changed SRS objects over HTTPS. It rejects redirects,
stale revisions, same-revision changes to valid data, and incomplete or
mismatched objects. The worker verifies the combined candidate before
switching slots. If the device skips an intermediate revision and the
newest content matches its active files, it advances only the revision
marker. These checks run independently of DB-IP updates.
