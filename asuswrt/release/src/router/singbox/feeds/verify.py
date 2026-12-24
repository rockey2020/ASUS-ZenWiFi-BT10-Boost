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
RULES = ("dw-cn", "dw-cnip", "dw-proxy", "ls-cn")
BINARIES = tuple(name + ".srs" for name in RULES)
SOURCES = tuple("source/" + name + (".txt.gz" if name == "ls-cn" else ".json.gz")
                for name in RULES)
LICENSES = ("GPL-3.0.txt", "CC-BY-SA-4.0.txt")
INSTALLED = BINARIES + ("NOTICE.txt",) + LICENSES
ASSETS = INSTALLED + ("feeds.json",)


def checksums(root, names):
    lines = []
    for name in names:
        path = root / name
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError(f"Unexpected symlink: {path}")
        lines.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {name}\n")
    return "".join(lines).encode()


def check_snapshot(root):
    for name, files in (("SHA256SUMS", ASSETS), ("source/SHA256SUMS", SOURCES)):
        path = root / name
        if path.is_symlink() or path.read_bytes() != checksums(root, files):
            raise ValueError(f"SHA-256 mismatch in {path}")


def rebuild(root, compiler):
    with tempfile.TemporaryDirectory() as tmp:
        for name, source in zip(RULES, SOURCES):
            target = Path(tmp) / (name + ".srs")
            src = Path(tmp) / (name + ".json")
            with gzip.open(root / source) as archive:
                data = archive.read(8 * 1024 * 1024 + 1)
            if len(data) > 8 * 1024 * 1024:
                raise ValueError(f"Oversized source: {source}")
            if name == "ls-cn":
                rule = {"ip_cidr": data.decode("ascii").splitlines()}
                data = json.dumps({"version": 1, "rules": [rule]}).encode()
            src.write_bytes(data)
            sp.run([compiler, "rule-set", "compile", "-o", target, src], check=True)
            if target.read_bytes() != (root / target.name).read_bytes():
                raise ValueError(f"{name}: compiled SRS differs from upstream")
            print(f"PASS {target.name} rebuilt byte for byte")


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        sys.exit("Usage: verify.py PATH_TO_SING_BOX [INSTALLED_FEEDS_DIR]")
    exe = Path(sys.argv[1]).resolve(strict=True)
    check_snapshot(HERE)
    if len(sys.argv) == 3:
        if checksums(Path(sys.argv[2]), INSTALLED) != checksums(HERE, INSTALLED):
            raise ValueError("Installed files differ from the bundled snapshot")
        print("PASS installed rule files, notice and both licenses")
    rebuild(HERE, exe)
