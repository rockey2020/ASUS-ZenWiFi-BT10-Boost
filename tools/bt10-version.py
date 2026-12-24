#!/usr/bin/env python3
"""Pin a reproducible BT10 build and allocate official release numbers."""
import argparse
import datetime
import json
import re
import subprocess
from pathlib import Path

VERSION = Path(__file__).resolve().parents[1] / "VERSION"
RELEASES = "repos/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases?per_page=100"
TAG = re.compile(r"asus-([0-9]{4})\.([1-9][0-9]*)")


def number(tag):
    match = TAG.fullmatch(tag)
    if not match:
        raise ValueError(f"Invalid BT10 release tag: {tag!r}")
    return tuple(map(int, match.groups()))


def next_tag(year, releases):
    highest = 0
    for release in releases:
        if release["draft"] or release["prerelease"] or not release["published_at"]:
            continue
        tag = release["tag_name"]
        if TAG.fullmatch(tag):
            tag_year, sequence = number(tag)
            if tag_year == year:
                highest = max(highest, sequence)
    return f"asus-{year}.{highest + 1}"


def github_releases():
    rows = subprocess.check_output([
        "gh", "api", "--paginate", RELEASES,
        "--jq", ".[] | {tag_name,draft,prerelease,published_at} | @json",
    ], text=True)
    return map(json.loads, rows.splitlines())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["current", "extendno", "next", "prepare"])
    action = parser.parse_args().action
    tag = VERSION.read_text().strip()
    current = number(tag)
    if action in ("next", "prepare"):
        year = datetime.datetime.now(datetime.timezone.utc).year
        tag = next_tag(year, github_releases())
        if number(tag) < current:
            raise SystemExit(f"Release history would roll VERSION back to {tag}")
        if action == "prepare":
            VERSION.write_text(tag + "\n")
    print("39437-sb11410-" + tag if action == "extendno" else tag)


if __name__ == "__main__":
    main()
