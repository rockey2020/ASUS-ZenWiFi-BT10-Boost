# BT10 supplemental rule snapshots

The firmware contains four independent, unmodified SRS files. The local names
identify their publishers. The build verifies [SHA256SUMS](SHA256SUMS)
before installing the data, [notice](NOTICE.txt) and two license texts.
Building the firmware does not contact either upstream repository.

| Local file | Publisher and upstream file | Snapshot contents |
| --- | --- | --- |
| dw-cn.srs | [DustinWin cn.srs](https://github.com/DustinWin/ruleset_geodata/blob/445504b9ac6552b02183f81c2c2aa69fd161c3cc/cn.srs) | 401 exact domains and 108,125 suffixes |
| dw-cnip.srs | [DustinWin cnip.srs](https://github.com/DustinWin/ruleset_geodata/blob/445504b9ac6552b02183f81c2c2aa69fd161c3cc/cnip.srs) | 6,402 IPv4 and 3,120 IPv6 prefixes |
| dw-proxy.srs | [DustinWin proxy.srs](https://github.com/DustinWin/ruleset_geodata/blob/445504b9ac6552b02183f81c2c2aa69fd161c3cc/proxy.srs) | 91 exact domains and 25,834 suffixes |
| ls-cn.srs | [Loyalsoldier srs/cn.srs](https://github.com/Loyalsoldier/geoip/blob/8ab0c3ed11e36face92230aebb10ef45c22c7df7/srs/cn.srs) | 4,134 IPv4 and 1,293 IPv6 prefixes |

## Provenance and redistribution

[DustinWin/ruleset_geodata](https://github.com/DustinWin/ruleset_geodata)
publishes the [sing-box-ruleset assets](https://github.com/DustinWin/ruleset_geodata/releases/tag/sing-box-ruleset).
The 2026-12-22 SRS files and matching JSON sources in the branch at
`445504b9ac6552b02183f81c2c2aa69fd161c3cc` match the published GitHub
release asset SHA-256 digests. The
[build workflow](https://github.com/DustinWin/ruleset_geodata/blob/b36886f0df294f513478bdabfb13e219f7873294/.github/workflows/run.yml)
schedules daily runs at 03:00 Asia/Shanghai and also accepts other triggers.
The repository publishes [GNU GPL version 3](GPL-3.0.txt).
Keep the corresponding source, reproduction script and license available
when redistributing the compiled files.

[Loyalsoldier/geoip](https://github.com/Loyalsoldier/geoip) publishes weekly
on Thursdays. The release branch snapshot at
`8ab0c3ed11e36face92230aebb10ef45c22c7df7` is dated 2026-12-17.
The repository publishes [CC BY-SA 4.0](CC-BY-SA-4.0.txt). Retain attribution
and the license when redistributing. The `cn` category uses BGP-announced
prefixes from [gaoyifan/china-operator-ip](https://github.com/gaoyifan/china-operator-ip).
DustinWin uses a broader combination of that project's RIR list and
[IPNetDB](https://ispip.clang.cn/all_cn_ipv46.txt). The two lists overlap.
They may disagree with geographic locations assigned by DB-IP. Domain
suffixes in different categories can also overlap.

## Offline reproduction

The [source directory](source/) stores the three corresponding DustinWin JSON
files and the Loyalsoldier CIDR text, each compressed with `gzip -n -9`.
The [source checksums](source/SHA256SUMS) cover the archived bytes.
Use Python 3 and a host [sing-box 1.14.10](../geo/SOURCES.md) executable.
From this directory, the following checks reconstruct all four original
SRS files and compare every byte. The optional second argument checks the
files extracted from a firmware image.

```sh
sha256sum -c SHA256SUMS
sha256sum -c source/SHA256SUMS
python3 -B verify.py "$SING_BOX"
python3 -B verify.py "$SING_BOX" "$ROOTFS/usr/share/sing-box/feeds"
```

The DustinWin JSON uses source format version 5. The compiler emits SRS
version 2 for the fields present here. For Loyalsoldier the script places
the ordered lines of `text/cn.txt` in one version 1 `ip_cidr` rule. The
result is identical to the published SRS version 1 file.

## Runtime updates in R18

The [publisher](../../../../../../tools/publish-bt10-rules.py) checks both upstreams
and mirrors one complete set per revision. The initial revision 2 corresponds
to the four bundled files. Keep `FEEDS_BUILTIN` in sync when refreshing the
snapshot. Existing version 1 JFFS slots remain readable. A device downloads
[feeds.json](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-rules/feeds.json)
and only the changed `feeds/<sha256>.srs` objects from jsDelivr over HTTPS.
It rejects redirects, stale revisions, same-revision changes to valid data,
and incomplete or mismatched objects. The worker verifies the combined
candidate before switching slots. The two manifests are independent.
If the device skips an intermediate update and returns to identical content,
it advances only the revision marker. See the
[distribution branch](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/tree/bt10-rules)
for the corresponding DustinWin JSON sources and license texts.

## Fetching the same upstream files for offline reproduction

Run from this directory while the upstream commits are available. The
publishers may replace generated branch history. The archived source
above remains usable independently of those branches.

```sh
set -eu
tmp=$(mktemp -d)
dw=https://raw.githubusercontent.com/DustinWin/ruleset_geodata/445504b9ac6552b02183f81c2c2aa69fd161c3cc
lsrepo=https://raw.githubusercontent.com/Loyalsoldier/geoip/8ab0c3ed11e36face92230aebb10ef45c22c7df7
for file in cn cnip proxy; do
    curl -fsS "$dw/$file.srs" -o "$tmp/$file.srs"
    cmp "$tmp/$file.srs" "dw-$file.srs"
    curl -fsS "$dw/$file.json" -o "$tmp/$file.json"
    gzip -dc "source/dw-$file.json.gz" | cmp - "$tmp/$file.json"
done
curl -fsS "$lsrepo/srs/cn.srs" -o "$tmp/ls-cn.srs"
cmp "$tmp/ls-cn.srs" ls-cn.srs
curl -fsS "$lsrepo/text/cn.txt" -o "$tmp/ls-cn.txt"
gzip -dc source/ls-cn.txt.gz | cmp - "$tmp/ls-cn.txt"
```
