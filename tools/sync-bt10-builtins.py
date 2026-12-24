#!/usr/bin/env python3
"""Prepare one matched pair of distribution and firmware rule snapshots."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tarfile
from tempfile import TemporaryDirectory

TOOLS = Path(__file__).resolve().parent
SB = TOOLS.parent / "asuswrt/release/src/router/singbox"
COMPILER = "sing-box-1.14.10-linux-amd64"
ARCHIVE_SHA256 = "735c69efe07748af75f29ab5cb6c75b233980cc8591cb8439b037e2d1d1d00ef"


def compiler(tmp, env):
    # Both importers also check the pinned executable digest before running it.
    url = f"https://github.com/SagerNet/sing-box/releases/download/v1.14.10/{COMPILER}.tar.gz"
    archive = tmp / "compiler.tar.gz"
    sp.run(["curl", "-q", "-fsSL", "--proto", "=https", "--retry", "2", "--max-time", "120",
            url, "-o", archive], check=True, env=env)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != ARCHIVE_SHA256:
        raise ValueError("Unexpected compiler archive digest")
    binary = tmp / "sing-box"
    with tarfile.open(archive, "r:gz") as package:
        binary.write_bytes(package.extractfile(COMPILER + "/sing-box").read())
    binary.chmod(0o700)
    return binary


def update_header(header, name, value):
    pattern = rf"(?m)^#define {name} ([0-9]+)$"
    matches = re.findall(pattern, header)
    if len(matches) != 1 or int(matches[0]) > value:
        raise ValueError(f"Missing, ambiguous or newer {name}")
    return re.sub(pattern, f"#define {name} {value}", header)


def stage(source, target):
    # The distribution checkout is data only. Never follow a link out of it.
    if source.is_symlink() or any(p.is_symlink() for p in source.rglob("*")):
        raise ValueError(f"Unexpected symlink under {source}")
    if source.is_dir():
        shutil.copytree(source, target)
    else:
        shutil.copy2(source, target)


def install(changes):
    # Staging directories are on the same filesystem as their destinations.
    # Restore previous paths if a local rename fails before Git can stage them.
    with ExitStack() as undo:
        for src, dest in changes:
            old = src.with_name(src.name + ".old")
            dest.replace(old)
            undo.callback(old.replace, dest)
            src.replace(dest)
            undo.callback(dest.replace, src)
        undo.pop_all()


def sync(dist, group, binary=None):
    feeds = group == "feeds"
    folder = "feeds" if feeds else "geo"
    name = group + ".json"
    snapshot = "feeds.json" if feeds else "snapshot.json"
    header = SB / "geo/store.h"
    env = os.environ.copy()
    for key in ("GH_TOKEN", "GITHUB_TOKEN"):
        env.pop(key, None)

    # The two collections are independent. Nothing in either checkout is
    # replaced until the publisher and the matching offline import both pass.
    with TemporaryDirectory(dir=dist) as td, TemporaryDirectory(dir=SB) as ts:
        candidate, work = Path(td), Path(ts)
        stage(dist / name, candidate / name)
        stage(dist / group, candidate / group)
        stage(SB / folder, work / folder)
        sp.run([sys.executable, "-B", TOOLS / "publish-bt10-rules.py", candidate, group],
               check=True, env=None if feeds else env)
        manifest = json.loads((candidate / name).read_bytes())
        current = work / folder / snapshot
        if feeds:
            changed = current.read_bytes() != (candidate / name).read_bytes()
            macro, value = "FEEDS_BUILTIN", manifest["revision"]
        else:
            changed = json.loads(current.read_bytes())["month"] != manifest["month"]
            macro, value = "GEO_BUILTIN", int(manifest["month"].replace("-", ""))
        new_header = update_header(header.read_text(), macro, value)
        if changed and not binary:
            binary = compiler(work, env)
        sp.run([sys.executable, "-B", work / folder / "sync.py", candidate, binary or "-"],
               check=True, env=env)
        # DB-IP also records coverage and the decoded CSV checksum.
        embedded = json.loads(current.read_bytes())
        if not all(embedded.get(k) == v for k, v in manifest.items()):
            raise ValueError(f"{name} differs from the generated snapshot")

        changes = []
        if (candidate / name).read_bytes() != (dist / name).read_bytes():
            changes.extend([(candidate / group, dist / group), (candidate / name, dist / name)])
        if new_header != header.read_text():
            h = work / "geo/store.h"
            h.parent.mkdir(exist_ok=True)
            h.write_text(new_header)
            if feeds or not changed:
                changes.append((h, header))
        if changed:
            changes.append((work / folder, SB / folder))
        install(changes)
        print(f"Verified {macro}={value} against {name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", type=Path)
    parser.add_argument("group", choices=("dbip", "feeds"))
    parser.add_argument("--compiler", type=Path, help="Pinned sing-box v1.14.10 Linux amd64 executable")
    args = parser.parse_args()
    sync(args.dist.resolve(strict=True), args.group, args.compiler)
