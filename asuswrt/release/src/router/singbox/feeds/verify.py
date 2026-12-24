#!/usr/bin/env python3
"""Offline source-to-binary comparison for the four bundled BT10 rule sets."""
import gzip
import hashlib
import json
from pathlib import Path
import subprocess as sp
import sys
import tempfile


HERE = Path(__file__).resolve().parent
SOURCE = HERE / "source"


def verify_manifest(manifest, directory):
    for line in manifest.read_text().splitlines():
        digest, name = line.split("  ")
        if hashlib.sha256((directory / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"SHA-256 mismatch for {directory / name}")


def rebuild(name, compiler, work):
    target = work / (name + ".srs")
    src = work / (name + ".json")
    if name == "ls-cn":
        cidrs = gzip.decompress((SOURCE / "ls-cn.txt.gz").read_bytes()).decode("ascii")
        data = {"version": 1, "rules": [{"ip_cidr": cidrs.splitlines()}]}
        src.write_text(json.dumps(data))
    else:
        src.write_bytes(gzip.decompress((SOURCE / (name + ".json.gz")).read_bytes()))
    sp.run([compiler, "rule-set", "compile", "-o", target, src], check=True)
    if target.read_bytes() != (HERE / target.name).read_bytes():
        raise ValueError(f"{name}: compiled SRS differs from upstream")
    print(f"PASS {target.name} rebuilt byte for byte")


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        sys.exit("Usage: verify.py PATH_TO_SING_BOX [INSTALLED_FEEDS_DIR]")
    exe = Path(sys.argv[1]).resolve(strict=True)
    verify_manifest(HERE / "SHA256SUMS", HERE)
    verify_manifest(SOURCE / "SHA256SUMS", HERE)
    if len(sys.argv) == 3:
        verify_manifest(HERE / "SHA256SUMS", Path(sys.argv[2]))
        print("PASS installed rule files, notice and both licenses")
    with tempfile.TemporaryDirectory() as tmp:
        for rule in ("dw-cn", "dw-cnip", "dw-proxy", "ls-cn"):
            rebuild(rule, exe, Path(tmp))
