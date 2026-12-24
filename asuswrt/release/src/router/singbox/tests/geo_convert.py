#!/usr/bin/env python3
"""Validate the on-router converter using the pinned DB-IP release and native sing-box.

Usage: python3 -B geo_convert.py /path/to/sing-box CSV.gz
Requires host zlib and OpenSSL development packages. No downloads or privileges.
"""
import gzip
import hashlib
import ipaddress
import json
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import zlib


GEO = Path(__file__).resolve().parents[1] / "geo"
DRIVER = r"""
#include <stdio.h>
#include "convert.h"

int main(int argc, char **argv)
{
    unsigned char sha1[20];
    if (argc!=3 && argc!=4) return 2;
    if (geo_convert(argv[1], argv[2], argc==3 ? sha1 : NULL)) return 1;
    if (argc==3) {
        for (unsigned i=0; i<sizeof(sha1); ++i) printf("%02x", sha1[i]);
        putchar('\n');
    }
    return 0;
}
"""


def run(exe, archive, tmp):
    driver = tmp / "driver.c"
    driver.write_text(DRIVER)
    tool = tmp / "convert"
    sp.run(["cc", "-std=c99", "-Os", "-Wall", "-Wextra", "-Werror", "-I", GEO,
            driver, GEO / "convert.c", "-o", tool, "-lz", "-lcrypto"], check=True)
    packed = archive.read_bytes()
    csv = gzip.decompress(packed)
    checksum = hashlib.sha1(csv).hexdigest()
    pin = json.loads((GEO / "snapshot.json").read_bytes())
    assert checksum == pin["csv_sha1"] and hashlib.sha256(packed).hexdigest() == pin["sha256"]

    good = tmp / "good"
    good.mkdir()
    assert sp.check_output([tool, archive, good], text=True).strip() == checksum
    assert {p.name for p in good.iterdir()} == {p.name for p in (GEO/"rules").glob("*.srs")}
    for rule in (GEO / "rules").glob("*.srs"):
        actual = (good / rule.name).read_bytes()
        expected = rule.read_bytes()
        assert actual[:4] == expected[:4] == b"SRS\x02", rule
        assert zlib.decompress(actual[4:]) == zlib.decompress(expected[4:]), rule
    print("PASS digest, 250 SRS headers and packed range payloads match pinned rules", flush=True)

    bad_archive = tmp / "bad.gz"
    out = tmp / "staging"
    out.mkdir()

    def reject(label, data):
        bad_archive.write_bytes(data)
        assert sp.run([tool, bad_archive, out]).returncode == 1, label
        assert not list(out.iterdir()), label

    reject("empty", b"")
    reject("not gzip", csv[:2048])
    reject("length", b"\0" * (12 * 1024 * 1024 + 1))
    reject("truncated trailer", packed[:-1])
    reject("corrupt CRC", packed[:-8] + bytes([packed[-8] ^ 1]) + packed[-7:])
    reject("trailing byte", packed + b"\0")
    reject("second gzip member", packed + gzip.compress(b""))
    print("PASS gzip-only input, size limit, truncation, CRC and trailing data", flush=True)

    # Mutate a real interior range, independent of monthly address assignments.
    row = csv.split(b"\n", 2)[1].rstrip(b"\r")
    left, right, _ = row.split(b",")
    first = ipaddress.IPv4Address(left.decode())
    for label, new in [
        ("gap", str(first + 1).encode() + b"," + right + b",AU"),
        ("overlap", str(first - 1).encode() + b"," + right + b",AU"),
        ("backwards", left + b"," + str(first - 1).encode() + b",AU"),
        ("mixed families", left + b",::1,AU"),
        ("unknown region", left + b"," + right + b",XX"),
        ("NUL", row+b"\0"),
        ("long row", b"1" * 96),
    ]:
        edited = csv.replace(row, new, 1)
        reject(label, gzip.compress(edited, compresslevel=1))
    reject("missing region", gzip.compress(csv.replace(b",AD", b",AU"), compresslevel=1))
    reject("no IPv6", gzip.compress(csv[:csv.index(b"\n::,")+1], compresslevel=1))
    reject("incomplete IPv6", gzip.compress(csv.rstrip(b"\r\n").rsplit(b"\n", 1)[0], compresslevel=1))
    reject("too few rows", gzip.compress(b"0.0.0.0,255.255.255.255,AU\n"
                                        b"::,ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff,AU\n"))
    print("PASS address order, dual-stack coverage, invalid records and missing country", flush=True)

    existing = tmp / "existing"
    existing.write_bytes(b"unchanged")
    (out / "AD.srs").symlink_to(existing)
    assert sp.run([tool, archive, out, "no-digest"]).returncode == 1
    assert existing.read_bytes() == b"unchanged"
    (out / "AD.srs").unlink()
    assert not sp.check_output([tool, archive, out, "no-digest"])
    assert (out / "AD.srs").read_bytes() == (good / "AD.srs").read_bytes()
    print("PASS exclusive staging and optional digest", flush=True)
    sp.run([sys.executable, "-B", GEO / "verify.py", exe, archive, good], check=True)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    with tempfile.TemporaryDirectory() as directory:
        run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(directory))
