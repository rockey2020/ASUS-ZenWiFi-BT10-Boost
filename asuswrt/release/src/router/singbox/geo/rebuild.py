#!/usr/bin/env python3
"""Reproduce the offline sets from the pinned DB-IP CSV. Not run by the firmware build."""
from collections import defaultdict
import gzip
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tempfile


HERE = Path(__file__).resolve().parent
CSV_HASH = "e6737dffa9fa0b5586ae25ccfebfd8fcc3d81bcc85e842735d414495a1c50fa0"
COMPILER_HASH = "ad30edb02d7341fdadc7ec9d84e4a31206a001c6a6f99347bac3c3d1a18de39a"
RECORDS = 711243
REGIONS = 250


def digest(data):
    return hashlib.sha256(data).hexdigest()


def convert(data):
    # DB-IP ranges are inclusive, sorted and non-overlapping within each family.
    # Use the original address type so small IPv6 integers remain IPv6.
    groups = defaultdict(list)
    last = {4: -1, 6: -1}
    for row in data.decode("ascii").splitlines():
        low, high, code = row.split(",")
        if not re.fullmatch("[A-Z]{2}", code):
            raise ValueError("Invalid region code")
        start, end = ipaddress.ip_address(low), ipaddress.ip_address(high)
        if start.version != end.version or start > end or int(start) <= last[start.version]:
            raise ValueError("Overlapping or invalid IP range")
        last[start.version] = int(end)
        if code != "ZZ":
            groups[code].extend(map(str, ipaddress.summarize_address_range(start, end)))
    if len(groups) != REGIONS:
        raise ValueError("Unexpected region count")
    return groups


def compile_sets(binary, groups, tmp):
    rules = tmp/"rules"
    rules.mkdir()
    src = tmp/"source.json"
    for code, cidrs in sorted(groups.items()):
        src.write_text(json.dumps({"version": 2, "rules": [{"ip_cidr": cidrs}]}))
        path = rules/(code+".srs")
        sp.run([binary, "rule-set", "compile", "-o", path, src], check=True)
    (tmp/"regions.h").write_text('#define SB_REGIONS "' + ' '.join(sorted(groups)) + '"\n')


def rebuild(exe, archive):
    binary = Path(exe).resolve(strict=True)
    if digest(binary.read_bytes()) != COMPILER_HASH:
        raise ValueError("Expected the official sing-box v1.14.10 Linux amd64 binary")
    with gzip.open(archive) as csv:
        data = csv.read(40_000_000)
    if digest(data) != CSV_HASH or len(data.splitlines()) != RECORDS:
        raise ValueError("Expected DB-IP Country Lite 2026-12 CSV")
    groups = convert(data)
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        compile_sets(binary, groups, tmp)
        for notice in ["CC-BY-4.0.txt", "NOTICE.txt"]:
            shutil.copyfile(HERE/notice, tmp/notice)
        files = sorted(tmp.glob("*.txt")) + [tmp/"regions.h"] + sorted((tmp/"rules").glob("*.srs"))
        (tmp/"SHA256SUMS").write_text(''.join(
            f"{digest(f.read_bytes())}  {f.relative_to(tmp)}\n" for f in files))
        (HERE/"rules").mkdir(exist_ok=True)
        if any(p.stem not in groups for p in (HERE/"rules").glob("*.srs")):
            raise ValueError("Unexpected rule files in destination")
        for src in files + [tmp/"SHA256SUMS"]:
            dest = HERE/src.relative_to(tmp)
            shutil.copyfile(src, dest)
            dest.chmod(0o644)
    print(f"Compiled {len(groups)} region sets from {RECORDS} records")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("Usage: rebuild.py PATH_TO_SING_BOX dbip-country-lite-2026-12.csv.gz")
    rebuild(*sys.argv[1:])
