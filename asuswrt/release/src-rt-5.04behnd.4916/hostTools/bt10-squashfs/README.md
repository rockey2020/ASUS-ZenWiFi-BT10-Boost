# BT10 SquashFS host build

The archive is the unmodified [SquashFS Tools 4.6.1 release](https://github.com/plougher/squashfs-tools/releases/tag/4.6.1) from
[GitHub codeload](https://codeload.github.com/plougher/squashfs-tools/tar.gz/refs/tags/4.6.1).
The upstream source and COPYING (GPL v2) are inside the archive.
The build checks its SHA-256 before extraction and requires no network.

`build.sh` compiles a private, XZ-only mksquashfs in the build directory with
the host compiler and liblzma development files. It adds the BT10 compression
callback to xz_wrapper.c in a temporary source copy. Each worker compares
ordinary LZMA2 streams with and without the ARM BCJ filter, varying the
literal and position contexts. The shortest successful stream wins.
Each block retains a CRC32. Metadata uses the upstream compression path.
The router needs the kernel XZ ARM decoder and no new userspace library.
The stock mksquashfs is still used for other models.
