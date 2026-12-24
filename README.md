# BT10 Boost routing rule updates

This data-only branch serves [BT10 Boost](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/tree/main)
through jsDelivr. The [publisher](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/blob/main/tools/publish-bt10-rules.py)
and [scheduled workflow](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/blob/main/.github/workflows/bt10-rules.yml)
update the two collections independently.

| Collection | Manifest | Data path |
| --- | --- | --- |
| DB-IP Country Lite | [dbip.json](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-rules/dbip.json) | `dbip/<sha256>.csv.gz` |
| DustinWin and Loyalsoldier | [feeds.json](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-rules/feeds.json) | `feeds/<sha256>.srs` |

Object names use SHA-256 over the exact distributed file. The publisher keeps the previous
DB-IP snapshot and up to eight previous supplemental revisions to allow for
manifest caching.
The [firmware snapshot](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/blob/main/asuswrt/release/src/router/singbox/feeds/SOURCES.md)
documents the bundled revision and its sources.
Preserve increasing revision numbers and do not overwrite existing objects.

## Attribution and licenses

- [IP Geolocation by DB-IP](https://db-ip.com/). The
  [IP to Country Lite CSV](https://db-ip.com/db/download/ip-to-country-lite) is
  redistributed in the original gzip format under [CC BY 4.0](CC-BY-4.0.txt).
  The router converts the data into destination IP sets, excluding unknown ranges.
- [DustinWin/ruleset_geodata](https://github.com/DustinWin/ruleset_geodata/releases/tag/sing-box-ruleset)
  publishes `cn.srs`, `cnip.srs` and `proxy.srs` as `sing-box-ruleset`.
  The three `dw-` entries are unmodified and governed by [GPL v3](GPL-3.0.txt).
  For each of these entries, the [corresponding source](feeds/source/) is
  `feeds/source/<srs-sha256>.json.gz` in the same Git revision. Use
  `gzip -dc FILE.json.gz > rule.json` followed by
  `sing-box rule-set compile --output rule.srs rule.json`.
  See the [compiler and offline reproduction notes](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/blob/main/asuswrt/release/src/router/singbox/feeds/SOURCES.md).
- [Loyalsoldier/geoip](https://github.com/Loyalsoldier/geoip/tree/release/srs)
  publishes the unmodified `srs/cn.srs` entry labeled `ls-cn.srs` under
  [CC BY-SA 4.0](CC-BY-SA-4.0.txt). BGP prefix data is from
  [gaoyifan/china-operator-ip](https://github.com/gaoyifan/china-operator-ip).

The upstream files retain their respective licenses. Only the object names
and distribution layout have changed.
