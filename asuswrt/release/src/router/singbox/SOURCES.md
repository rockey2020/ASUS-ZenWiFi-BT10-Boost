# sing-box v1.14.10 for ZenWiFi BT10

SagerNet published this stable release on 2026-12-18. The BT10 firmware uses
the unmodified, statically linked Linux ARMv7 executable with CGO disabled.
R17 and R18 retain the upstream license, management UI and rule sets in the image.
R18 uses a separate jsDelivr branch for [DB-IP](geo/SOURCES.md)
and [supplemental rule updates](feeds/SOURCES.md).
The release and source archives in this directory are build verification and
reproducibility inputs. Neither archive nor the executable is packaged in the
firmware. The router downloads the pinned release at first connectivity,
then verifies and restores a local archive on subsequent boots when available.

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
publishes the [version manifest](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-core/latest.json)
and the [1.14.10 ARMv7 package](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-core/sing-box-1.14.10-linux-armv7.xz).
The original 23,966,696-byte tarball exceeds jsDelivr's single-file limit.
Lossless XZ compression of the executable reduces the transfer to 14,543,980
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

The [worker](core/worker.c) requests only HTTPS resources on cdn.jsdelivr.net
for core installation, checks and upgrades. No redirects are followed.
The first install pins both SHA-256 values in the firmware. Future versions
trust the repository publisher and jsDelivr over TLS. The hashes in a
manifest check integrity. They provide no independent vendor signature. Protect
write access to the distribution branch. The worker rechecks the manifest
after user confirmation, verifies length, both digests, ARM ELF headers,
version and required features, and checks active runtime configurations
before restarting the services. See [activation](../rc/bt10_core.h) for
health checks and rollback. An intact original R16 1.14.10 cache is
accepted offline with the original pinned tarball digest.

To update the initial version in a future build, verify the stable tag,
source revision and release digest, update the local archives and
`SHA256SUMS`, then update `SB_VERSION`, the XZ size and hashes in
[state.h](core/state.h) and [fetch.h](core/fetch.h), and the corresponding
tests. Test the ARM program on the target or under QEMU.
