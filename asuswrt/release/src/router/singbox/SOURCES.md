# sing-box v1.14.11 for ZenWiFi BT10

SagerNet published this stable release on 2026-12-23. The BT10 firmware uses
the unmodified, statically linked Linux ARMv7 executable with CGO disabled.
The image retains the upstream license, management UI and rule sets.
BT10 uses a separate jsDelivr branch for [DB-IP](geo/SOURCES.md)
and [supplemental rule updates](feeds/SOURCES.md).
The release and source archives in this directory are build verification and
reproducibility inputs. Neither archive nor the executable is packaged in the
firmware. The router downloads the pinned release at first connectivity,
then verifies and restores a local archive on subsequent boots when available.

- [Official release](https://github.com/SagerNet/sing-box/releases/tag/v1.14.11)
- [ARMv7 release archive](https://github.com/SagerNet/sing-box/releases/download/v1.14.11/sing-box-1.14.11-linux-armv7.tar.gz)
- [Release metadata with the archive digest](https://api.github.com/repos/SagerNet/sing-box/releases/tags/v1.14.11)
- [Corresponding source archive](https://codeload.github.com/SagerNet/sing-box/tar.gz/refs/tags/v1.14.11)
- [Source revision dd41fd809165ededc39f55d8017713cc7a223b30](https://github.com/SagerNet/sing-box/commit/dd41fd809165ededc39f55d8017713cc7a223b30)

The ARMv7 archive digest in [SHA256SUMS](SHA256SUMS) matches GitHub's
release metadata. The corresponding source archive is pinned locally.
Its Git archive commit ID agrees with the version tag and the binary's
reported revision. The extracted executable has SHA-256
`cebd529ac929eddf78360160ae9beb501a4164e33a491d15f76d432b1efea757`.

The [upstream license notice](LICENSE) is included verbatim. It specifies
GNU GPL version 3 or later and includes a restriction on naming and implying
association. The [GPLv3 text](../adguardhome/licenses/AdGuardHome.txt) is
also installed with the BT10 AdGuard Home component. Keep the source
archive and license notices available when distributing the firmware.

## Distribution via jsDelivr

The [distribution branch](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/tree/bt10-core)
publishes the [version manifest](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-core/latest.json)
and the [1.14.11 ARMv7 package](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-core/sing-box-1.14.11-linux-armv7.xz).
The original 23,942,068-byte tarball exceeds jsDelivr's single-file limit.
Lossless XZ compression of the executable reduces the transfer to 14,532,464
bytes, SHA-256 `33b4e11316941dc74a06af2140ca2081e6df832b047670ff5aa5feebdf6a0b97`.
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

The [worker](core/worker.c) requests only HTTPS resources on cdn.jsdelivr.net
for core installation, checks and upgrades. No redirects are followed.
The first install pins both SHA-256 values in the firmware. Future versions
trust the repository publisher and jsDelivr over TLS. The hashes in a
manifest check integrity. They provide no independent vendor signature. Protect
write access to the distribution branch. The worker rechecks the manifest
after user confirmation, verifies length, both digests, ARM ELF headers,
version and required features, and checks active runtime configurations
before restarting the services. See [activation](../rc/bt10_core.h) for
health checks and rollback. Offline restores still accept the original R16
tarball and the 1.14.10 XZ cache with their pinned digests. A missing or
corrupt 1.14.10 cache falls back to 1.14.11 on the next online install.

To update the initial version in a future build, verify the stable tag,
source revision and release digest, update the local archives and
`SHA256SUMS`, then update `SB_VERSION` in [config.h](config.h), the XZ size
and hashes in [state.h](core/state.h) and [fetch.h](core/fetch.h), and the corresponding
tests. Test the ARM program on the target or under QEMU.
