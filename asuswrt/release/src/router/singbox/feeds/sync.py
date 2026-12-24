#!/usr/bin/env python3
"""Import a verified bt10-rules checkout into the offline firmware snapshot."""
import gzip
import hashlib
import json
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile

from verify import ASSETS, BINARIES, HERE, LICENSES, SOURCES, check_snapshot, checksums, rebuild

# Official sing-box v1.14.10 Linux amd64 executable, also used for DB-IP.
COMPILER_SHA256 = "ad30edb02d7341fdadc7ec9d84e4a31206a001c6a6f99347bac3c3d1a18de39a"
MIB = 1024 * 1024


def read(path, limit):
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError(f"Invalid distribution file: {path}")
    return path.read_bytes()


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate feed manifest field")
    return result


def manifest(data):
    info = json.loads(data, object_pairs_hook=unique)
    if (set(info) != {"revision", "files"} or type(info["revision"]) is not int
            or not 2 <= info["revision"] <= 2_147_483_647 or set(info["files"]) != set(BINARIES)):
        raise ValueError("Invalid feeds manifest")
    for item in info["files"].values():
        if (set(item) != {"size", "sha256"} or type(item["size"]) is not int
                or not 16 <= item["size"] <= 2 * MIB or not re.fullmatch("[a-f0-9]{64}", item["sha256"])):
            raise ValueError("Invalid feed object metadata")
    return info


def cidr_source(stage, compiler):
    output = stage / "ls-cn.json"
    sp.run([compiler, "rule-set", "decompile", "-o", output, stage / "ls-cn.srs"], check=True)
    decoded = json.loads(read(output, 8 * MIB))
    rule, = decoded["rules"]
    if decoded["version"] != 1 or set(rule) != {"ip_cidr"} or not rule["ip_cidr"]:
        raise ValueError("Unexpected Loyalsoldier rule format")
    return ("\n".join(rule["ip_cidr"]) + "\n").encode("ascii")


def sync(dist, compiler):
    check_snapshot(HERE)
    previous = (HERE / "feeds.json").read_bytes()
    old = manifest(previous)
    marker = f'BT10 distribution revision: {old["revision"]}\n'
    notice = (HERE / "NOTICE.txt").read_text()
    if notice.count(marker) != 1:
        raise ValueError("Missing or inconsistent feed attribution")
    raw = read(dist / "feeds.json", 4096)
    current = manifest(raw)
    revision = current["revision"]
    if revision < old["revision"] or (revision == old["revision"] and current != old):
        raise ValueError("Older or conflicting feed revision")
    objects = dist / "feeds"
    if objects.is_symlink() or (objects / "source").is_symlink():
        raise ValueError("Unexpected distribution symlink")

    files = {"feeds.json": raw}
    for name, source in zip(BINARIES, SOURCES):
        item = current["files"][name]
        digest = item["sha256"]
        blob = read(objects / (digest + ".srs"), item["size"])
        if len(blob) != item["size"] or hashlib.sha256(blob).hexdigest() != digest:
            raise ValueError(f"{name}: distribution object mismatch")
        files[name] = blob
        if name.startswith("dw-"):
            files[source] = read(objects / "source" / (digest + ".json.gz"), 9 * MIB)

    # The existing checksums also cover the reconstructed CIDRs and notices.
    if raw == previous:
        for name, data in files.items():
            if data != (HERE / name).read_bytes():
                raise ValueError(f"{name}: changed under the same manifest")
        print(f"Verified unchanged bundled feeds revision {revision}")
        return

    compiler = Path(compiler).resolve(strict=True)
    if hashlib.sha256(compiler.read_bytes()).hexdigest() != COMPILER_SHA256:
        raise ValueError("Expected official sing-box v1.14.10 Linux amd64")
    files["NOTICE.txt"] = notice.replace(marker, f"BT10 distribution revision: {revision}\n").encode()
    for name in LICENSES:
        files[name] = (HERE / name).read_bytes()

    # Validate the entire candidate before replacing any checked-in file.
    with tempfile.TemporaryDirectory(dir=HERE) as tmp:
        stage = Path(tmp)
        (stage / "source").mkdir()
        for name, data in files.items():
            (stage / name).write_bytes(data)
        cidrs = cidr_source(stage, compiler)
        source = Path("source/ls-cn.txt.gz")
        packed = (HERE / source).read_bytes()
        if gzip.decompress(packed) != cidrs:
            packed = gzip.compress(cidrs, compresslevel=9, mtime=0)
        (stage / source).write_bytes(packed)
        rebuild(stage, compiler)
        (stage / "source/SHA256SUMS").write_bytes(checksums(stage, SOURCES))
        (stage / "SHA256SUMS").write_bytes(checksums(stage, ASSETS))
        check_snapshot(stage)
        for name in ASSETS + SOURCES + ("source/SHA256SUMS", "SHA256SUMS"):
            if (stage / name).read_bytes() != (HERE / name).read_bytes():
                (stage / name).replace(HERE / name)
    print(f"Updated bundled feeds to revision {revision}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("Usage: sync.py DIST SING_BOX")
    sync(Path(sys.argv[1]), sys.argv[2])
