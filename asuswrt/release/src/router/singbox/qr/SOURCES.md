# BT10 local QR codec

The router serves `sbqr.js` to the signed-in browser. QR encoding and image
decoding run locally. The codec accepts no URLs or remote resources.
If an image fails to decode, the reader retries at 90°, 180° and 270°
to handle QR patterns that confuse detection in one orientation. Each
attempt uses a canvas with a maximum side of 1,600 pixels. The caller
handles node parsing.

The bundle uses [@paulmillr/qr 0.3.0](https://www.npmjs.com/package/@paulmillr/qr/v/0.3.0)
under the [MIT license](LICENSES.txt). Its published Git revision is
[afff28ee80154207a3dda46ca552f1028a4f0fa6](https://github.com/paulmillr/qr/tree/afff28ee80154207a3dda46ca552f1028a4f0fa6).
Only the encoder and decoder are bundled. A short patch in `rebuild.sh`
recognizes UTF-8 ECI 26 from third-party QR apps and rejects other ECI values.
The original reader does not support ECI segments.

Before showing or downloading a QR, the wrapper checks that the local decoder
recovers the entire URI. If a matrix confuses the finder detector, it retries
with the other standard masks. This never shortens or alters the payload.

Firmware builds consume the prebuilt files after checking [SHA256SUMS](SHA256SUMS).
For a manual rebuild, run `./rebuild.sh` on Linux x86_64 with curl, tar,
GNU sed and sha256sum. It downloads the published QR and esbuild 0.28.2
archives, verifies both SHA-256 digests and bundles [the local wrapper](sbqr-entry.mjs).
The esbuild executable is used only during regeneration. The original
downloads were also checked against both npm SHA-512 integrity values.

Run `python3 ../tests/qr.py` with Playwright and Chromium. Add Segno,
zxing-cpp and Pillow for cross-checks with independent QR implementations.
An optional script path runs the same checks on an installed firmware copy.
