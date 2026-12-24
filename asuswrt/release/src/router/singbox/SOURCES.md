# sing-box for ZenWiFi BT10

The firmware includes the installer, management UI, license notices and
bundled routing rules. On first install the main router reads the
[stable release manifest](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-core/latest.json)
and downloads the upstream Linux ARMv7 executable, even if the proxy is off.
The [DB-IP](geo/SOURCES.md) and [supplemental rules](feeds/SOURCES.md)
use a separate distribution branch.

## Minimum supported version and build inputs

SagerNet published v1.14.10 on 2026-12-18. This is the minimum accepted version.
The release and source archives in this directory are build verification and
reproducibility inputs. Neither archive nor the executable is packaged in the
firmware.

- [Official release](https://github.com/SagerNet/sing-box/releases/tag/v1.14.10)
- [ARMv7 release archive](https://github.com/SagerNet/sing-box/releases/download/v1.14.10/sing-box-1.14.10-linux-armv7.tar.gz)
- [Release metadata with the archive digest](https://api.github.com/repos/SagerNet/sing-box/releases/tags/v1.14.10)
- [Corresponding source archive](https://codeload.github.com/SagerNet/sing-box/tar.gz/refs/tags/v1.14.10)
- [Source revision b6687472371b340a3eb800beeba34d899c5df659](https://github.com/SagerNet/sing-box/commit/b6687472371b340a3eb800beeba34d899c5df659)

The ARMv7 archive digest in [SHA256SUMS](SHA256SUMS) matches GitHub's
release metadata. The corresponding source archive is pinned locally.
Its Git archive commit ID agrees with the version tag and the binary's
reported revision. The extracted executable has SHA-256
`661a57d858cfd91d46ab56d03ff9454e1d42fea0706697fd217fbbc80c0d6165`.

The [upstream license notice](LICENSE) is included verbatim. It specifies
GNU GPL version 3 or later and includes a restriction on naming and implying
association. The [GPLv3 text](../adguardhome/licenses/AdGuardHome.txt) is
also installed with the BT10 AdGuard Home component. Keep the source
archive and license notices available when distributing the firmware.

## Distribution via jsDelivr

The [distribution branch](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/tree/bt10-core)
publishes `latest.json` and a versioned ARMv7 package, manifest and source
archive for each release. For the [1.14.10 ARMv7 package](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-core/sing-box-1.14.10-linux-armv7.xz),
the original ARMv7 tarball is 23,966,696 bytes. The installer accepts XZ
packages up to 20 MiB. Compressing the executable alone produces 14,543,980
bytes, SHA-256 `6987de7ebdf2335cd495ab0cab81695978e94297f3719a112f7beecf40562d6d`.
The compressed stream uses CRC32, ARM BCJ and an 8 MiB LZMA2 dictionary.
The decoder uses XZ Embedded from the BT10 kernel source tree.

The [publisher](../../../../../tools/publish-bt10-core.py) runs on a GitHub Actions
schedule or manual dispatch. It checks the latest stable Linux ARMv7 release,
verifies its size and digest from GitHub, checks the license, then publishes
the XZ stream, source archive and manifests together. Versioned files are
immutable. CDN caches can delay discovery. A release that exceeds the size
limit or changes the license requires maintainer review. The publisher can
also be run against a clean checkout of the distribution branch. Run
`python3 tools/test-bt10-core-publisher.py` at the repository root for the
offline publisher tests.

## Installation, recovery and upgrades

The [worker](core/worker.c) requests only HTTPS resources on cdn.jsdelivr.net
and refuses redirects. With no saved release metadata, it fetches and validates
`latest.json` after clock synchronization. If the manifest is unavailable or
invalid, installation waits for a retry. When the proxy is enabled but the
program is missing, the installer uses preset IPv4 addresses for both requests
and still verifies the TLS hostname.

The firmware checks the minimum version (`CORE_BASE_VERSION`) and pins its
XZ size and both SHA-256 digests in [state.h](core/state.h) and
[fetch.h](core/fetch.h). For newer versions, the worker gets the size and
digests from the manifest. This trusts the publisher and jsDelivr over TLS
even on first install. The hashes provide integrity checks without an
independent vendor signature. Protect write access to the distribution branch.
The worker verifies the package length, both digests, ARM ELF headers,
version and required features before activation.

On reboot, the worker first tries to restore a verified local cache offline.
The XZ file and release record are stored as `core.xz` and `core.asset` in
`/jffs/bt10-singbox/`. If the file is missing or corrupt but the record is
valid, the worker downloads that same version again. Upgrades require user
confirmation. The worker then rechecks the manifest and validates active
configurations before restarting services. See [activation](../rc/bt10_core.h)
for health checks and rollback.
