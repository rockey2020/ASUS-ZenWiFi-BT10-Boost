#!/usr/bin/env python3
"""Exercise the R17 userspace XZ decoder with the official ARMv7 program.

Pass the published .xz to verify its exact size and digest. With no argument,
a fresh test stream is compressed locally from the pinned upstream tarball.
Set QEMU_ARM to run the extracted ARM program.
"""
import hashlib
import lzma
import os
from pathlib import Path
import stat
import subprocess as sp
import sys
import tarfile
import tempfile


SRC = Path(__file__).resolve().parents[1]
KERNEL = SRC.parents[2] / "src-rt-5.04behnd.4916/kernel/linux-4.19"
RELEASE = "sing-box-1.14.10-linux-armv7"
UPSTREAM_SHA = "5f33cc0f630952d4440ab578e52155c58db344dfaaae1375c91af99ae8f40f4f"
ARCHIVE_SHA = "6987de7ebdf2335cd495ab0cab81695978e94297f3719a112f7beecf40562d6d"
PROGRAM_SHA = "661a57d858cfd91d46ab56d03ff9454e1d42fea0706697fd217fbbc80c0d6165"
MIB = 1024 * 1024
CLI = '''
#include <stdlib.h>
#include <stdio.h>
#include "unpack.h"
int main(int argc, char **argv) {
    if (argc!=7 && argc!=8) return 10;
    struct core_asset a={0};
    snprintf(a.version,sizeof(a.version),"%s",argv[3]);
    snprintf(a.digest,sizeof(a.digest),"%s",argv[4]);
    a.size=strtoul(argv[5],NULL,10);
    snprintf(a.program,sizeof(a.program),"%s",argv[6]);
    a.build=argc==8 ? (unsigned int)strtoul(argv[7],NULL,10) : 0U;
    return -core_unpack(argv[1],argv[2],&a);
}
'''


def sha(path):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
        return digest.hexdigest()


def filters(dictionary=8 * MIB):
    return [{"id": lzma.FILTER_ARM},
            {"id": lzma.FILTER_LZMA2, "preset": 0, "dict_size": dictionary}]


def pack(data, check=lzma.CHECK_CRC32, dictionary=8 * MIB):
    return lzma.compress(data, check=check, filters=filters(dictionary))


def fixture(path):
    upstream = SRC / (RELEASE + ".tar.gz")
    assert sha(upstream) == UPSTREAM_SHA
    with tarfile.open(upstream) as archive, archive.extractfile(RELEASE + "/sing-box") as binary:
        with lzma.open(path, "wb", check=lzma.CHECK_CRC32, filters=filters()) as out:
            for chunk in iter(lambda: binary.read(65536), b""):
                out.write(chunk)


with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    cli = tmp / "unpack"
    source = tmp / "main.c"
    source.write_text(CLI)
    decoder = [KERNEL/"lib/xz"/name for name in
               ("xz_crc32.c", "xz_dec_stream.c", "xz_dec_lzma2.c", "xz_dec_bcj.c")]
    sp.run(["cc", "-std=gnu99", "-O2", "-Wall", "-Wextra", "-Werror",
            "-I", SRC/"core", "-I", SRC/"core/xz", "-idirafter", KERNEL/"include",
            source, SRC/"core/unpack.c", *decoder, "-lcrypto", "-o", cli], check=True)
    dest = tmp / "program"
    sample = tmp / "input.xz"

    def run(path, expected, program, digest=None, size=None, version="1.14.11", build=0):
        status = sp.run([cli, path, dest, version, digest or sha(path),
                         str(size if size is not None else path.stat().st_size), program, str(build)],
                        timeout=30).returncode
        assert status == expected, (path, status, expected)
        if expected == 2:
            assert not dest.exists()

    if len(sys.argv) > 1:
        run(Path(sys.argv[1]), 0, PROGRAM_SHA, ARCHIVE_SHA, 14543980, "1.14.10")
    else:
        fixture(sample)
        run(sample, 0, PROGRAM_SHA, version="1.14.10")
    assert sha(dest) == PROGRAM_SHA
    assert stat.S_IMODE(dest.stat().st_mode) == 0o500
    if os.environ.get("QEMU_ARM"):
        version = sp.check_output([os.environ["QEMU_ARM"], "-cpu", "cortex-a9", dest, "version"])
        assert version.startswith(b"sing-box version 1.14.10\n")
        print("PASS extracted ARMv7 executable through QEMU")
    with dest.open("rb") as elf:
        header = elf.read(4096)
    dest.unlink()
    print("PASS XZ and official program SHA-256, permissions 0500")

    # These short fixtures use a simulated later version. The worker also
    # runs 'version' and tests runtime configurations before activation.
    compressed = pack(header)
    program = hashlib.sha256(header).hexdigest()
    sample.write_bytes(compressed)
    run(sample, 0, program)
    assert dest.read_bytes() == header
    run(sample, 1, program)
    assert dest.read_bytes() == header
    dest.unlink()
    dest.symlink_to(sample)
    run(sample, 1, program)
    assert dest.is_symlink() and sample.read_bytes() == compressed
    dest.unlink()
    alias = tmp / "alias"
    alias.symlink_to(sample)
    run(alias, 1, program)
    assert not dest.exists()
    run(sample, 2, program, size=len(compressed)+1)
    run(sample, 2, program, digest="0"*64)
    run(sample, 2, "0"*64)
    run(sample, 2, program, version="1.14.10", build=0)
    run(sample, 2, program, version="1.14.13", build=1)
    run(sample, 2, program, version="invalid")
    print("PASS size, both digests, pinned minimum version, existing files and symlink guards")

    def changed(at, byte):
        data = bytearray(header)
        data[at] = byte
        return data

    for raw in [b"", header[:51], b"not an executable", changed(4, 2),
                changed(5, 2), changed(18, 183), changed(37, 4), changed(45, 255)]:
        sample.write_bytes(pack(raw))
        run(sample, 2, hashlib.sha256(raw).hexdigest())
    corrupt = bytearray(compressed)
    corrupt[-8] ^= 1
    for invalid in [compressed[:-1], corrupt, compressed+pack(b""), compressed+b"extra",
                    compressed+bytes(4), header, pack(header, lzma.CHECK_NONE),
                    pack(header, lzma.CHECK_CRC64), pack(header, dictionary=16*MIB)]:
        sample.write_bytes(invalid)
        run(sample, 2, program)
    print("PASS malformed ELF, truncated or concatenated XZ, CRC, padding and dictionary cap")

    # Both digests are correct. The uncompressed size alone must reject this.
    h = hashlib.sha256(header)
    with lzma.open(sample, "wb", check=lzma.CHECK_CRC32, filters=filters()) as out:
        out.write(header)
        chunk = bytes(MIB)
        for _ in range(96):
            out.write(chunk)
            h.update(chunk)
    run(sample, 2, h.hexdigest())
    with sample.open("r+b") as stream:
        stream.truncate(20*MIB+1)
    run(sample, 2, h.hexdigest())
    assert set(tmp.iterdir()) == {sample, source, alias, cli}
    print("PASS archive and executable size limits, partial output cleanup")
