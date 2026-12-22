#!/usr/bin/env python3
"""Offline verification of the BT10 release reader. Pass the v1.14.10 ARMv7 tar.gz
as the first argument if it is not stored in the singbox source directory.
Set QEMU_ARM to run the extracted binary with qemu-arm.
"""
import gzip
import hashlib
import os
from pathlib import Path
import stat
import subprocess as sp
import sys
import tarfile
import tempfile


SRC = Path(__file__).resolve().parents[1]
RELEASE = "sing-box-1.14.10-linux-armv7"
ARCHIVE = Path(sys.argv[1]) if len(sys.argv) > 1 else SRC / (RELEASE + ".tar.gz")
ARCHIVE_SHA = "5f33cc0f630952d4440ab578e52155c58db344dfaaae1375c91af99ae8f40f4f"
PROGRAM_SHA = "661a57d858cfd91d46ab56d03ff9454e1d42fea0706697fd217fbbc80c0d6165"
CLI = '''
#include <stdlib.h>
#include <stdio.h>
#include "unpack.h"
int main(int argc, char **argv) {
    if (argc!=6) return 10;
    struct core_asset a={0};
    snprintf(a.version,sizeof(a.version),"%s",argv[3]);
    snprintf(a.digest,sizeof(a.digest),"%s",argv[4]);
    a.size=strtoul(argv[5],NULL,10);
    return -core_unpack(argv[1],argv[2],&a);
}
'''


def sha(path):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
        return digest.hexdigest()


def record(data, relative="sing-box", kind=tarfile.REGTYPE, size=None):
    entry = tarfile.TarInfo(f"{RELEASE}/{relative}")
    entry.size = len(data) if size is None else size
    entry.type = kind
    if kind in (tarfile.LNKTYPE, tarfile.SYMTYPE):
        entry.linkname = "unused"
    return entry.tobuf(format=tarfile.USTAR_FORMAT) + data + bytes(-len(data) % 512)


with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    cli = tmp / "unpack"
    source = tmp / "main.c"
    source.write_text(CLI)
    sp.run(["cc", "-std=gnu99", "-O2", "-Wall", "-Wextra", "-Werror", "-I", SRC/"core",
            source, SRC/"core/unpack.c", "-lz", "-lcrypto", "-o", cli], check=True)
    dest = tmp / "program"
    sample = tmp / "input.gz"

    def run(path, expected, digest=None, size=None, version="1.14.10"):
        status = sp.run([cli, path, dest, version, digest or sha(path),
                         str(size if size is not None else path.stat().st_size)],
                        timeout=30).returncode
        assert status == expected, (path, status, expected)
        if expected == 2:
            assert not dest.exists()

    run(ARCHIVE, 0, ARCHIVE_SHA, 23966696)
    assert sha(dest) == PROGRAM_SHA
    assert stat.S_IMODE(dest.stat().st_mode) == 0o500
    if os.environ.get("QEMU_ARM"):
        version = sp.check_output([os.environ["QEMU_ARM"], "-cpu", "cortex-a9", dest, "version"])
        assert version.startswith(b"sing-box version 1.14.10\n")
        print("PASS extracted ARMv7 executable through QEMU")
    with dest.open("rb") as elf:
        header = elf.read(4096)
    dest.unlink()
    print("PASS upstream release and program SHA-256, permissions 0500")

    # Short fixtures are for the archive reader only. The updater separately
    # executes 'version' and checks generated configurations before activation.
    good = record(header)
    end = bytes(1024)
    compressed = gzip.compress(good + end)
    sample.write_bytes(compressed)
    run(sample, 0)
    assert dest.read_bytes() == header
    run(sample, 1)
    assert dest.read_bytes() == header
    dest.unlink()
    dest.symlink_to(sample)
    run(sample, 1)
    assert dest.is_symlink() and sample.read_bytes() == compressed
    dest.unlink()
    alias = tmp / "alias"
    alias.symlink_to(sample)
    run(alias, 1)
    assert not dest.exists()
    run(sample, 2, size=len(compressed) + 1)
    run(sample, 2, digest="0"*64)
    run(sample, 2, version="1.14.11")
    print("PASS size, digest, version, existing files and symlink guards")

    def changed(at, byte):
        data = bytearray(header)
        data[at] = byte
        return record(data)

    cases = [
        end, good, good+end[:512], good+end+b"x", good+end+good+end,
        good+good+end, good+record(b"", "../unused")+end,
        good+record(b"", kind=tarfile.SYMTYPE)+end,
        record(b"", kind=tarfile.LNKTYPE)+end,
        record(b"", kind=tarfile.CHRTYPE)+end,
        record(b"", size=96*1024*1024+1)+end,
        record(header, size=96*1024*1024)+end,
        record(header, "../sing-box")+end,
        b"X"+good[1:]+end, record(b"not an executable")+end,
        changed(4, 2)+end, changed(5, 2)+end, changed(18, 183)+end,
        changed(37, 4)+end,
    ]
    corrupt = bytearray(compressed)
    corrupt[-8] ^= 1
    for invalid in [gzip.compress(raw) for raw in cases] + [
            compressed[:-1], corrupt, compressed + gzip.compress(b""),
            compressed + b"extra", good+end]:
        sample.write_bytes(invalid)
        run(sample, 2)  # matching SHA-256, but invalid contents
    assert set(tmp.iterdir()) == {sample, source, alias, cli}
    print("PASS invalid tar, ELF and gzip, bounded extraction and cleanup")
