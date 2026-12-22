# sing-box v1.14.10 for ZenWiFi BT10

SagerNet published this stable release on 2026-12-18. The BT10 firmware uses
the unmodified, statically linked Linux ARMv7 executable with CGO disabled.
R16 retains the upstream license, management UI and rule sets in the image.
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

To upgrade the installed program, use the sing-box page in the VPN menu.
The [worker](core/worker.c) checks the latest official stable Linux ARMv7
asset via the GitHub API. It rechecks release metadata after confirmation.
The router verifies TLS, length, SHA-256, ELF format, version and required
features before accepting an upgrade. Existing runtime configurations are
checked before restarting active services. See [activation](../rc/bt10_core.h)
for the service health checks and rollback logic.

To update the initial version for a future firmware build, verify the new
stable tag, source archive commit ID and GitHub release digest. Replace
both archives, regenerate `SHA256SUMS`, update `SB_VERSION` in `config.h`,
the pinned size and digest in [state.h](core/state.h) and the corresponding
tests. Test the new ARM program on the target or under QEMU.
