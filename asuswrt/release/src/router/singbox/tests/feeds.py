#!/usr/bin/env python3
"""Loopback HTTPS tests of the BT10 jsDelivr SRS updater with real libcurl.

Optionally pass feeds.json alongside its feeds/<sha256>.srs directory.
GEO_CC, GEO_FEED_FLAGS and GEO_RUNNER select the SDK and ARM emulator.
"""
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import zlib

from geo_fetch import BASE, CDN

INDEX = BASE + "feeds.json"
NAMES = ["dw-cn.srs", "dw-cnip.srs", "dw-proxy.srs", "ls-cn.srs"]
MAIN = r"""
#include "feeds.h"
int main(int argc, char **argv) {
    if (argc != 4) return 1;
    int revision = 0;
    int result = feeds_fetch(argv[1], *argv[2] ? argv[2] : NULL, atoi(argv[3]), &revision);
    printf("%d %d", result, revision);
    return 0;
}
"""


def metadata(files, revision=2):
    return dict(revision=revision, files={
        name: dict(size=len(data), sha256=hashlib.sha256(data).hexdigest())
        for name, data in zip(NAMES, files)})


def check(root, cdn):
    stage, active = root/"stage", root/"active"
    stage.mkdir(mode=0o700)
    active.mkdir(mode=0o700)

    def feed(files, revision=2, manifest=None):
        cdn.replies.clear()
        if manifest is None:
            manifest = json.dumps(metadata(files, revision)).encode()
        cdn.replies[INDEX] = manifest, 200, True
        for data in files:
            path = BASE + "feeds/" + hashlib.sha256(data).hexdigest() + ".srs"
            cdn.replies[path] = data, 200, True
        return list(cdn.replies)

    def run(expected, requests, current=1, src="", revision=2, tls_error=False):
        before = {f:f.read_bytes() for f in stage.iterdir()}
        snapshot = {f:f.read_bytes() for f in active.iterdir()}
        cdn.run(f"{expected} {revision if expected >= 0 else 0}", requests,
                stage, src, str(current), tls_error=tls_error)
        assert snapshot == {f:f.read_bytes() for f in active.iterdir()}
        if expected == 0:
            info = json.loads(cdn.replies[INDEX][0])["files"]
            for name in NAMES:
                path = BASE + "feeds/" + info[name]["sha256"] + ".srs"
                file = stage/name
                assert file.read_bytes() == cdn.replies[path][0]
                assert stat.S_IMODE(file.stat().st_mode) == 0o600
                if (active/name).exists():
                    assert not file.samefile(active/name)
                file.unlink()
        assert before == {f:f.read_bytes() for f in stage.iterdir()}, list(stage.iterdir())

    # Minimal envelopes exercise download checks. Actual sing-box parsing
    # is tested separately with genuine rule sets.
    fixture = [b"SRS\x02"+zlib.compress(bytes([1,0,selector])+name.encode())
               for selector, name in zip((2,6,2,6), NAMES)]
    paths = feed(fixture)
    run(0, paths)
    old = stage/NAMES[2]
    old.write_bytes(b"old")
    run(-1, paths[:4])
    old.unlink()
    stage.chmod(0o755)
    run(-1, [])
    stage.chmod(0o700)
    print("PASS five fixed jsDelivr paths, TLS, proxy ignored, private staging and no overwrite")

    for name, data in zip(NAMES, fixture):
        (active/name).write_bytes(data)
    run(1, [INDEX], src=active)
    run(1, [INDEX], 2, active)
    run(-2, [INDEX], 3, active)
    run(-2, [INDEX], 2)  # cannot prove that equal revisions have the same content
    for i in range(len(NAMES)):
        (active/NAMES[i]).write_bytes(fixture[i][:-1]+bytes([fixture[i][-1]^1]))
        run(-2, [INDEX], 2, active)
        run(0, [INDEX, paths[i+1]], 1, active)
        (active/NAMES[i]).write_bytes(fixture[i])
    changed = fixture[:2] + [b"SRS\x02"+zlib.compress(b"\x01\x00\x02new payload")] + fixture[3:]
    updated = feed(changed, 3)
    run(0, [INDEX, updated[3]], 2, active, 3)
    cdn.replies[updated[3]] = b"", 503, True
    run(-1, [INDEX, updated[3]], 2, active)
    print("PASS unchanged files skipped, only changes fetched, rollback and same-version changes blocked")

    paths = feed(fixture)
    page = cdn.replies[INDEX][0]
    cdn.failures(paths, run)
    cdn.replies[INDEX] = page.ljust(4096), 200, False
    run(0, paths)

    def reject(doc):
        cdn.replies[INDEX] = doc if isinstance(doc, bytes) else json.dumps(doc).encode(), 200, True
        run(-2, [INDEX])

    for rev in (-1, 0, 1, True, "2", 2.5, None, 2**31, 2**32+2):
        reject(metadata(fixture, rev))
    for doc in (b"{", b"[]", page+b"{}", page+b"\0", b'{"revision":1,'+page[1:],
                page.replace(b'"size":', b'"size":0,"size":', 1),
                page.replace(b"ls-cn.srs", b"../cn.srs"),
                page.replace(b"dw-proxy.srs", b"dw-cn.srs"),
                dict(metadata(fixture), url="https://example.org/")):
        reject(doc)
    for name in NAMES:
        doc = metadata(fixture)
        del doc["files"][name]
        reject(doc)
        for wrong in [dict(size=False), dict(size=15), dict(size="16"), dict(size=2*1024**2+1),
                      dict(sha256=None), dict(sha256="g"*64), dict(sha256="B"*64),
                      dict(sha256="b"*63), dict(sha256="b"*64+"\0"), dict(url="file")]:
            doc = metadata(fixture)
            doc["files"][name].update(wrong)
            reject(doc)
    print("PASS strict revision, filenames, object sizes, digest syntax and duplicate key checks")

    for i, original in enumerate(fixture):
        paths = feed(fixture)
        for body in (original[:-1], original[:-1]+bytes([original[-1]^1]), original+b"X"):
            for length in (True, False):
                cdn.replies[paths[i+1]] = body, 200, length
                run(-2, paths[:i+2])
    for invalid in [b"garbage "*4, fixture[1], fixture[0][:-1], fixture[0]+b"junk",
                    b"SRS\x03"+fixture[0][4:],
                    b"SRS\x02"+zlib.compress(b"\1\0\2"+bytes(4*1024*1024))]:
        paths = feed([invalid]+fixture[1:])
        run(-2, paths[:2])
    print("PASS SHA-256, length, SRS selector and version, zlib integrity and expansion limits")

    if len(sys.argv)>1:
        assert len(sys.argv)==2
        manifest = Path(sys.argv[1])
        raw = manifest.read_bytes()
        doc = json.loads(raw)
        files = [(manifest.parent/"feeds"/(doc["files"][name]["sha256"]+".srs")).read_bytes()
                 for name in NAMES]
        paths = feed(files, manifest=raw)
        run(0, paths, revision=doc["revision"])
        for name, data in zip(NAMES, files):
            (active/name).write_bytes(data)
        run(1, [INDEX], doc["revision"], active, doc["revision"])
        print("PASS replayed jsDelivr manifest and original DustinWin and Loyalsoldier SRS files")
    cdn.bad_tls(INDEX, run)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        with CDN(Path(temp), "feeds.c", MAIN, os.getenv("GEO_FEED_FLAGS")) as server:
            check(Path(temp), server)
