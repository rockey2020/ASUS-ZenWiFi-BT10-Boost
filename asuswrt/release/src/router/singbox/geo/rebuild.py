#!/usr/bin/env python3
"""Reproduce the offline sets from the pinned DB-IP CSV. Not run by the firmware build."""
from collections import defaultdict
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import zlib


HERE = Path(__file__).resolve().parent
COMPILER_HASH = "ad30edb02d7341fdadc7ec9d84e4a31206a001c6a6f99347bac3c3d1a18de39a"
MIB = 1024 * 1024


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_csv(archive, info):
    size = info["size"]
    if type(size) is not int or not 0 < size <= 12*MIB or archive.stat().st_size != size:
        raise ValueError("Wrong DB-IP archive size")
    packed = archive.read_bytes()
    if digest(packed) != info["sha256"]:
        raise ValueError("DB-IP archive SHA-256 mismatch")
    decoder = zlib.decompressobj(31)
    data = decoder.decompress(packed, 64*MIB + 1)
    if not decoder.eof or decoder.unused_data or len(data) > 64*MIB:
        raise ValueError("Expected a single complete gzip member within the router limit")
    if hashlib.sha1(data).hexdigest() != info["csv_sha1"]:
        raise ValueError("DB-IP CSV SHA-1 mismatch")
    return data


def metadata(info, data):
    lines = data.splitlines()
    return dict(month=info["month"], size=info["size"], sha256=info["sha256"],
                csv_sha1=info["csv_sha1"], csv_sha256=digest(data), records=len(lines),
                unknown=sum(line.endswith(b",ZZ") for line in lines))


def pinned_csv(archive):
    pin = json.loads((HERE/"snapshot.json").read_bytes())
    data = read_csv(Path(archive), pin)
    if metadata(pin, data) != pin:
        raise ValueError("Expected the pinned DB-IP Country Lite CSV")
    return data


def convert(data):
    # Match convert.c: require gap-free IPv4 then IPv6 coverage, including ZZ.
    groups = defaultdict(list)
    counts = {4: 0, 6: 0}
    family, first = 4, 0
    for line in data.decode("ascii").removesuffix("\n").split("\n"):
        if first is None:
            raise ValueError("Extra DB-IP record")
        if len(line) >= 96:
            raise ValueError("Oversized DB-IP record")
        low, high, code = line.removesuffix("\r").split(",")
        if not re.fullmatch("[A-Z]{2}", code):
            raise ValueError("Invalid region code")
        start, end = ipaddress.ip_address(low), ipaddress.ip_address(high)
        if (start.version != family or end.version != family or
                int(start) != first or start > end):
            raise ValueError("Non-contiguous or invalid IP range")
        counts[family] += 1
        first = int(end) + 1
        if first == 1 << start.max_prefixlen:
            family, first = (6, 0) if family == 4 else (None, None)
        if code != "ZZ":
            groups[code].extend(map(str, ipaddress.summarize_address_range(start, end)))
    if first is not None or not all(200_000 <= n <= 700_000 for n in counts.values()):
        raise ValueError("Invalid DB-IP coverage or row counts")
    expected = '#define SB_REGIONS "' + ' '.join(sorted(groups)) + '"\n'
    if (HERE/"regions.h").read_text() != expected:
        raise ValueError("DB-IP region codes differ from the firmware")
    return groups


def compile_sets(exe, data, tmp):
    binary = Path(exe).resolve(strict=True)
    if digest(binary.read_bytes()) != COMPILER_HASH:
        raise ValueError("Expected the official sing-box v1.14.10 Linux amd64 binary")
    groups = convert(data)
    rules = tmp/"rules"
    rules.mkdir()
    src = tmp/"source.json"
    for code, cidrs in sorted(groups.items()):
        src.write_text(json.dumps({"version": 2, "rules": [{"ip_cidr": cidrs}]}))
        sp.run([binary, "rule-set", "compile", "-o", rules/(code+".srs"), src], check=True)
    print(f"Compiled {len(groups)} region sets")


def checksums(root):
    names = ["CC-BY-4.0.txt", "NOTICE.txt", "regions.h", "snapshot.json"]
    names.extend("rules/" + p.name for p in sorted((root/"rules").glob("*.srs")))
    return ''.join(f"{digest((root/name).read_bytes())}  {name}\n" for name in names)


def install(tmp):
    # Only replace validated files. The compiler input in tmp is never shipped.
    rules = sorted((tmp/"rules").glob("*.srs"))
    if not {p.name for p in (HERE/"rules").glob("*.srs")} <= {p.name for p in rules}:
        raise ValueError("Unexpected rule files in destination")
    for name in ("CC-BY-4.0.txt", "regions.h"):
        (tmp/name).write_bytes((HERE/name).read_bytes())
    (tmp/"SHA256SUMS").write_text(checksums(tmp))
    (HERE/"rules").mkdir(exist_ok=True)
    for src in rules + [tmp/"NOTICE.txt", tmp/"snapshot.json", tmp/"SHA256SUMS"]:
        dest = HERE/src.relative_to(tmp)
        if not dest.exists() or dest.read_bytes() != src.read_bytes():
            src.chmod(0o644)
            src.replace(dest)


def rebuild(exe, archive):
    with tempfile.TemporaryDirectory(dir=HERE) as directory:
        tmp = Path(directory)
        compile_sets(exe, pinned_csv(archive), tmp)
        for name in ("NOTICE.txt", "snapshot.json"):
            (tmp/name).write_bytes((HERE/name).read_bytes())
        install(tmp)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("Usage: rebuild.py PATH_TO_SING_BOX CSV.gz")
    rebuild(*sys.argv[1:])
