# sing-box v1.14.10 for ZenWiFi BT10

SagerNet published this stable release on 2026-12-18. The BT10 firmware uses
the unmodified, statically linked Linux ARMv7 executable with CGO disabled.
Only the executable and upstream license are installed in the router image.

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

To update, verify the new stable tag, source archive commit ID and GitHub
release digest before replacing the archives. Update the version in
`install.sh`, `config.h` and the version checks in `tests/`, regenerate `SHA256SUMS` and test the ARM binary on the target
or under QEMU. Exclude `/usr/sbin/sing-box` from any later ELF stripping step.
