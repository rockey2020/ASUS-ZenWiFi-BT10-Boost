#!/usr/bin/env python3
"""Exercise the offline importer in a disposable copy of this snapshot."""
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

from verify import BINARIES, HERE, SOURCES, check_snapshot


def run(work, compiler):
    root = shutil.copytree(HERE, work / "snapshot")
    dist = work / "dist"
    sources = dist / "feeds/source"
    sources.mkdir(parents=True)
    manifest = dist / "feeds.json"
    shutil.copyfile(root / "feeds.json", manifest)
    page = json.loads(manifest.read_bytes())
    objects = {}
    for name, source in zip(BINARIES, SOURCES):
        digest = page["files"][name]["sha256"]
        objects[name] = dist / "feeds" / (digest + ".srs")
        shutil.copyfile(root / name, objects[name])
        if name.startswith("dw-"):
            shutil.copyfile(root / source, sources / (digest + ".json.gz"))

    def snapshot():
        return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in root.rglob("*") if p.is_file()}

    def check(success, binary=compiler):
        before = snapshot()
        result = sp.run([sys.executable, "-B", root / "sync.py", dist, binary],
                        stdout=sp.PIPE, stderr=sp.STDOUT, text=True)
        assert (result.returncode == 0) == success, result.stdout
        after = snapshot()
        assert before.keys() == after.keys()
        return {p.relative_to(root) for p in before if before[p] != after[p]}

    assert not check(True, work / "no-compiler")
    manifest.write_bytes(b'{"revision":1,' + (root / "feeds.json").read_bytes()[1:])
    assert not check(False)
    shutil.copyfile(root / "feeds.json", manifest)
    bad = objects["ls-cn.srs"]
    original = bad.read_bytes()
    bad.write_bytes(bytes(len(original)))
    assert not check(False)
    bad.write_bytes(original)
    print("PASS identical snapshot without compiler or writes, duplicate fields and damaged object rejected")

    cidrs = ["192.0.2.0/24", "2001:db8::/32"]
    rule = work / "example.json"
    rule.write_text(json.dumps({"version": 1, "rules": [{"ip_cidr": cidrs}]}))
    new = work / "example.srs"
    sp.run([compiler, "rule-set", "compile", "-o", new, rule], check=True)
    digest = hashlib.sha256(new.read_bytes()).hexdigest()
    page["files"]["ls-cn.srs"] = dict(size=new.stat().st_size, sha256=digest)
    new.rename(dist / "feeds" / (digest + ".srs"))
    manifest.write_text(json.dumps(page))
    assert not check(False)
    page["revision"] += 1
    manifest.write_text(json.dumps(page))
    assert not check(False, rule)
    source = sources / (page["files"]["dw-cn.srs"]["sha256"] + ".json.gz")
    shutil.copyfile(root / "source/dw-proxy.json.gz", source)
    assert not check(False)
    print("PASS conflicting revision, wrong compiler and mismatched sources leave snapshot intact")

    shutil.copyfile(root / "source/dw-cn.json.gz", source)
    changed = check(True)
    assert changed == {Path(name) for name in ("feeds.json", "NOTICE.txt", "SHA256SUMS",
                       "source/SHA256SUMS", "ls-cn.srs", "source/ls-cn.txt.gz")}
    check_snapshot(root)
    assert gzip.decompress((root / "source/ls-cn.txt.gz").read_bytes()).decode().splitlines() == cidrs
    assert not check(True, work / "no-compiler")
    shutil.copyfile(HERE / "feeds.json", manifest)
    assert not check(False)
    print("PASS offline update, CIDR reconstruction, unchanged archive preservation and rollback guard")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: test_sync.py SING_BOX")
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp), Path(sys.argv[1]).resolve(strict=True))
