#!/usr/bin/env python3
"""Compare each binary set's complete IPv4/IPv6 address coverage with DB-IP."""
from collections import defaultdict
import ipaddress
import json
from pathlib import Path
import subprocess as sp
import sys
import tempfile

from rebuild import HERE, pinned_csv
from stage import payload


def add_range(ranges, first, last):
    if ranges and first <= ranges[-1][1]:
        raise ValueError("Unsorted or overlapping IP ranges")
    if ranges and first == ranges[-1][1] + 1:
        ranges[-1] = (ranges[-1][0], last)
    else:
        ranges.append((first, last))


def verify(exe, csv, rules):
    sp.run(["sha256sum", "-c", "SHA256SUMS"], cwd=HERE, stdout=sp.DEVNULL, check=True)
    verify_coverage(exe, pinned_csv(csv), rules, HERE/"rules")


def verify_coverage(exe, data, rules, reference=None):
    db = defaultdict(lambda: {4: [], 6: []})
    for row in data.decode("ascii").splitlines():
        low, high, code = row.split(",")
        if code == "ZZ":
            continue
        a, b = ipaddress.ip_address(low), ipaddress.ip_address(high)
        add_range(db[code][a.version], int(a), int(b))

    if {p.stem for p in rules.glob("*.srs")} != set(db):
        raise ValueError("Unexpected region list")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)/"source.json"
        for code, expected in sorted(db.items()):
            name = code + ".srs"
            body = payload((rules/name).read_bytes())
            if reference is not None and body != payload((reference/name).read_bytes()):
                raise ValueError("SRS payload changed for " + code)
            sp.run([exe, "rule-set", "decompile", "-o", out, rules/name], check=True)
            rule, = json.loads(out.read_text())["rules"]
            if set(rule) != {"ip_cidr"}:
                raise ValueError("Unexpected selector for " + code)
            got = {4: [], 6: []}
            for prefix in rule["ip_cidr"]:
                block = ipaddress.ip_network(prefix)
                add_range(got[block.version], int(block.network_address), int(block.broadcast_address))
            if got != expected:
                raise ValueError("Mismatched coverage for " + code)
    print(f"PASS IPv4 and IPv6 ranges for all {len(db)} DB-IP region sets")


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        sys.exit("Usage: verify.py PATH_TO_SING_BOX CSV.gz [RULE_DIRECTORY]")
    verify(sys.argv[1], sys.argv[2], Path(sys.argv[3]) if len(sys.argv) == 4 else HERE/"rules")
