#!/usr/bin/env python3
"""Refresh the embedded DB-IP snapshot from a verified bt10-rules checkout."""
import datetime as dt
import json
from pathlib import Path
import re
import sys
import tempfile

from rebuild import HERE, checksums, compile_sets, install, metadata, read_csv
from verify import verify_coverage


def unique(pairs):
    if len(pairs) != len(dict(pairs)):
        raise ValueError("Duplicate DB-IP manifest field")
    return dict(pairs)


def month_name(month):
    return dt.datetime.strptime(month, "%Y-%m").strftime("%B %Y")


def sync(dist, exe):
    path = dist/"dbip.json"
    if path.is_symlink() or path.stat().st_size > 4096:
        raise ValueError("Invalid DB-IP manifest file")
    info = json.loads(path.read_bytes(), object_pairs_hook=unique)
    if (not isinstance(info, dict) or set(info) != {"month", "size", "sha256", "csv_sha1"} or
            not all(isinstance(info[field], str) for field in ("month", "sha256", "csv_sha1")) or
            not re.fullmatch(r"20[0-9]{2}-(?:0[1-9]|1[0-2])", info["month"]) or
            not re.fullmatch(r"[a-f0-9]{64}", info["sha256"])):
        raise ValueError("Invalid DB-IP manifest")
    current = json.loads((HERE/"snapshot.json").read_bytes())
    old, month = current["month"], info["month"]
    if not old <= month <= dt.datetime.now(dt.timezone.utc).strftime("%Y-%m"):
        raise ValueError("DB-IP rollback or future month")
    archive = dist/"dbip"/(info["sha256"]+".csv.gz")
    if archive.is_symlink() or archive.parent.is_symlink():
        raise ValueError("Invalid DB-IP object path")
    data = read_csv(archive, info)
    snapshot = metadata(info, data)
    notice = (HERE/"NOTICE.txt").read_text()
    if (checksums(HERE) != (HERE/"SHA256SUMS").read_text() or
            month_name(old) not in notice or f"dbip-country-lite-{old}.csv.gz" not in notice):
        raise ValueError("Damaged bundled DB-IP snapshot or attribution")
    if old == month:
        if snapshot != current:
            raise ValueError("DB-IP changed within the same month")
        print("DB-IP", month, "verified, unchanged")
        return

    exe = Path(exe).resolve(strict=True)
    with tempfile.TemporaryDirectory(dir=HERE) as directory:
        tmp = Path(directory)
        compile_sets(exe, data, tmp)
        verify_coverage(exe, data, tmp/"rules")
        (tmp/"snapshot.json").write_text(json.dumps(snapshot, indent=2) + "\n")
        (tmp/"NOTICE.txt").write_text(notice.replace(month_name(old), month_name(month)).replace(old, month))
        install(tmp)
    print("DB-IP", month, "verified and installed")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("Usage: sync.py DIST SING_BOX")
    sync(Path(sys.argv[1]), sys.argv[2])
