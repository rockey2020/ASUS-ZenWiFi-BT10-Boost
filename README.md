# BT10 Boost · sing-box ARMv7

This distribution branch serves the BT10 installer and independent `sing-box` program updates via jsDelivr across two parallel channels:

## NEON Trimmed Channel (`asus-2026.25+` / `asus-2027.1+`)

Primary channel for BT10 firmware `asus-2026.25` and later (including `asus-2027.1+`):

- `latest-neon.json` — current 7-field NEON manifest (`version`, `build`, `size`, `sha256`, `program_sha256`, `arch`, `format`).
- `sing-box-<version>-bt10.<build>.json` — immutable versioned manifest for each NEON build revision.
- `sing-box-<version>-bt10.<build>-linux-armv7.xz` — XZ stream decompressing to the deterministically compiled Linux ARMv7 executable built from upstream source with Go 1.27.5, the alignment-safe ARMv7 NEON `vld1.8`/`vmull.p8` GHASH patch, and the trimmed 5-tag set (`with_quic,with_utls,http2legacy,badlinkname,tfogo_checklinkname0`).
- `go-1.27.5-armv7-neon-ghash.patch` — the Go 1.27.5 ARMv7 NEON GHASH patch applied during compilation; paired with the corresponding upstream source archive `sing-box-<version>.tar.gz` on this branch, it provides full build reproducibility and GNU GPL v3+ source compliance.

## Legacy Official Channel (`<= asus-2026.24` Compatibility Fallback)

Compatibility channel preserved for `<= asus-2026.24` installations and HTTP 404 fallback:

- `latest.json` — current 6-field legacy manifest (without `build`).
- `sing-box-<version>.json` — immutable versioned manifest for each upstream release.
- `sing-box-<version>-linux-armv7.xz` — XZ stream decompressing to the unmodified official Linux ARMv7 executable.
- `sing-box-<version>.tar.gz` — corresponding upstream source archive for `<version>` (shared with the NEON channel).

## References & Publishing Policy

- [Dual-channel specification and firmware updates](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/blob/main/docs/updates.md#sing-box-主程序)
- [Publisher script (`tools/publish-bt10-core.py`)](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/blob/main/tools/publish-bt10-core.py)
- [Legacy `<= asus-2026.24` archive notes (`singbox/SOURCES.md`)](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/tree/main/asuswrt/release/src/router/singbox)
- [Upstream releases](https://github.com/SagerNet/sing-box/releases)
- [Upstream notice](LICENSE) and [GNU GPL v3](COPYING)

Keep versioned assets immutable. Publish new manifests, XZ streams, corresponding upstream source archive, `go-1.27.5-armv7-neon-ghash.patch`, notices, and `latest-neon.json` / `latest.json` together.
