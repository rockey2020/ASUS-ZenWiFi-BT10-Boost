#!/usr/bin/env python3
"""Verify the router's jsDelivr URLs against the published rule manifests."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, build_opener

BRANCH = "/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-rules/"
CDN = "https://cdn.jsdelivr.net" + BRANCH
PURGE = "https://purge.jsdelivr.net" + BRANCH
FEEDS = {"dw-cn.srs", "dw-cnip.srs", "dw-proxy.srs", "ls-cn.srs"}
MIB = 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(url, limit):
    with build_opener(NoRedirect).open(url, timeout=10) as response:
        if response.status != 200 or response.url != url:
            raise ValueError(f"unexpected response for {url}")
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"oversized response for {url}")
    return data


def verify(root, group):
    name = group + ".json"
    expected = (root / name).read_bytes()
    manifest = json.loads(expected)
    if group == "dbip":
        objects, suffix, version, limit = [manifest], ".csv.gz", manifest["month"], 12 * MIB
    else:
        if set(manifest["files"]) != FEEDS:
            raise ValueError("unexpected supplemental rule files")
        objects, suffix, version, limit = manifest["files"].values(), ".srs", manifest["revision"], 2 * MIB

    # Do not invalidate a working manifest until its replacement's objects are live.
    for item in objects:
        digest, size = item["sha256"], item["size"]
        if type(size) is not int or not 0 < size <= limit or not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError(f"invalid object metadata in {name}")
        url = CDN + group + "/" + digest + suffix
        try:
            data = fetch(url, size)
        except HTTPError as error:
            if error.code != 404:
                raise
            error.close()
            time.sleep(3)  # Newly pushed objects can take a moment to appear.
            data = fetch(url, size)
        if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"size or SHA-256 mismatch for {url}")

    # Always read the exact manifest URL the firmware uses, without a cache buster.
    if fetch(CDN + name, 4096) != expected:
        print(f"{name} differs on jsDelivr, requesting a cache purge")
        try:
            fetch(PURGE + name, 65536)
        except (OSError, ValueError) as error:
            print(f"{name} purge request failed: {error}", file=sys.stderr)
        for delay in (2, 5, 10, 15):
            time.sleep(delay)
            if fetch(CDN + name, 4096) == expected:
                break
        else:
            raise ValueError(f"{name} still differs from the published manifest")
    print(f"Verified jsDelivr {name} version {version} and {len(objects)} rule file(s)")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("groups", nargs="+", choices=("dbip", "feeds"))
    args = parser.parse_args(argv)
    failed = False
    for group in dict.fromkeys(args.groups):
        try:
            verify(args.directory, group)
        except Exception as error:
            print(f"{group} CDN verification failed: {error}", file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
