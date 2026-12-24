#!/usr/bin/env python3
"""Publish BT10 rule snapshots into a local checkout of the bt10-rules branch.

Only the publisher contacts DB-IP and GitHub. The router reads the manifests
and immutable hash-addressed data from jsDelivr. Each collection is validated
independently. Git commits the new manifest and its objects together.
"""
import argparse
import datetime as dt
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import socket
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener
import zlib

MIB = 1024 * 1024
MIN_ROWS, MAX_ROWS = 200_000, 700_000
REGIONS = Path(__file__).resolve().parents[1] / "asuswrt/release/src/router/singbox/geo/regions.h"
MONTH = re.compile(r"20[0-9]{2}-(0[1-9]|1[0-2])")
DB_INDEX = "https://db-ip.com/db/download/ip-to-country-lite"
DB_ARCHIVE = "https://download.db-ip.com/free/dbip-country-lite-{}.csv.gz"
DW_REPO = "DustinWin/ruleset_geodata"
DW_TAG = "sing-box-ruleset"
DW_API = f"https://api.github.com/repos/{DW_REPO}/releases/tags/{DW_TAG}"
DW_RELEASE = f"https://github.com/{DW_REPO}/releases/download/{DW_TAG}/"
DW_RAW = f"https://raw.githubusercontent.com/{DW_REPO}/{DW_TAG}/"
LS_API = "https://api.github.com/repos/Loyalsoldier/geoip/contents/srs/cn.srs?ref=release"
LS_RAW = "https://raw.githubusercontent.com/Loyalsoldier/geoip/release/srs/cn.srs"
DW_FILES = ("cn.srs", "cnip.srs", "proxy.srs")
SELECTORS = {"dw-cn.srs": 2, "dw-cnip.srs": 6, "dw-proxy.srs": 2, "ls-cn.srs": 6}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def rate_limit_delay(error, attempt):
    # GitHub reports Retry-After in seconds and X-RateLimit-Reset in UTC epoch seconds.
    retry = error.headers.get("Retry-After")
    exhausted = error.headers.get("X-RateLimit-Remaining") == "0"
    if retry is None and not exhausted:
        if error.code == 403 and b"rate limit" not in error.read(4096).lower():
            return None  # Ordinary permission error.
        return 60 * 2**attempt  # Secondary limit without a retry header.
    if retry is not None and not retry.isdecimal():
        return None
    delay = max(1, int(retry or 0))
    if exhausted:
        reset = error.headers.get("X-RateLimit-Reset", "")
        if not reset.isdecimal():
            return None
        delay = max(delay, int(reset) - int(time.time()) + 1)
    return delay


def open_source(url):
    # Only these two fixed metadata endpoints may receive the Actions token.
    api = url in (DW_API, LS_API)
    token = os.getenv("GH_TOKEN") if api else None
    opener = build_opener(NoRedirect)
    budget = 120  # Maximum cumulative sleep per endpoint in the 8-minute feeds step.
    for attempt in range(3):
        request = Request(url, headers={"User-Agent": "BT10-Boost-rules/1.0"})
        if token:
            require(token.isascii() and token.isprintable(), "invalid GH_TOKEN")
            request.add_unredirected_header("Authorization", "Bearer " + token)
        try:
            return opener.open(request, timeout=60)
        except HTTPError as error:
            with error:
                if not api or error.code not in (403, 429) or attempt == 2:
                    raise
                delay = rate_limit_delay(error, attempt)
                if delay is None or delay > budget:
                    raise
            print(f"GitHub API rate limit, retrying in {delay}s", file=sys.stderr)
            time.sleep(delay)
            budget -= delay


def download(url, limit):
    with open_source(url) as response:
        require(response.status == 200 and response.url == url, "unexpected endpoint")
        data = response.read(limit + 1)
    require(0 < len(data) <= limit, "invalid download size")
    return data


def checked_inflate(data, limit, window):
    decoder = zlib.decompressobj(window)
    result = decoder.decompress(data, limit + 1)
    require(0 < len(result) <= limit and decoder.eof and not decoder.unused_data,
            "truncated, oversized or trailing compressed data")
    return result


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def read_manifest(path):
    require(not path.is_symlink(), "refusing manifest symlink")
    if not path.exists():
        return None
    obj = json.loads(path.read_bytes())
    require(type(obj) is dict, "bad previous manifest")
    return obj


def replace(path, data):
    require(not path.is_symlink(), "refusing symlink")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = Path(tmp.name)
        try:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            name.replace(path)
        finally:
            name.unlink(missing_ok=True)


def retain(directory, suffix, old, current):
    # A CDN edge may still return yesterday's manifest. Keep its hash URLs
    # intact but bound the branch tip to nine feed sets / two monthly archives.
    index = directory / "history.json"
    previous = (read_manifest(index) or {}).get("previous", [])
    limit = 8 if directory.name == "feeds" else 1
    snapshots = ([old] + [item for item in previous if item != old])[:limit]
    keep = set()
    for item in [current] + snapshots:
        records = item["files"].values() if directory.name == "feeds" else [item]
        for record in records:
            digest = record["sha256"]
            require(re.fullmatch("[0-9a-f]{64}", digest), "invalid historical digest")
            keep.add(digest + suffix)
    replace(index, (json.dumps(dict(previous=snapshots), indent=2) + "\n").encode())
    for path in directory.glob("*" + suffix):
        if path.name not in keep and re.fullmatch("[0-9a-f]{64}", path.name[:-len(suffix)]):
            path.unlink()
    if directory.name == "feeds":
        for path in (directory / "source").glob("*.json.gz"):
            match = re.fullmatch(r"([0-9a-f]{64})\.json\.gz", path.name)
            if match and match[1] + ".srs" not in keep:
                path.unlink()


def publish(root, collection, manifest, suffix, objects, old, sources=None):
    directory = root / collection
    require(not directory.is_symlink(), "invalid object directory")
    directory.mkdir(exist_ok=True)
    for blob in objects:
        path = directory / (sha256(blob) + suffix)
        require(not path.is_symlink(), "refusing object symlink")
        if path.exists():
            require(path.read_bytes() == blob, "immutable object mismatch")
        else:
            replace(path, blob)
    if sources:
        (directory / "source").mkdir(exist_ok=True)
        for path, packed in sources.items():
            replace(path, packed)
    if old is not None:
        retain(directory, suffix, old, manifest)
    replace(root / (collection + ".json"), (json.dumps(manifest, indent=2) + "\n").encode())


def dbip_sha1(page, url):
    # DB-IP also offers MMDB. Bind the CSV checksum to its own download button.
    cards = re.findall(r"<dl\b[^>]*>(.*?)</dl>(.*?)(?=<dl\b|\Z)", page, re.S)
    csv = [(body, tail) for body, tail in cards if "<dd>CSV</dd>" in body]
    require(len(csv) == 1, "missing or ambiguous CSV card")
    body, tail = csv[0]
    sums = re.findall(r"<dt>SHA1SUM</dt>\s*<dd\b[^>]*>\s*([0-9a-fA-F]{40})\s*</dd>", body)
    link = re.search(r"""<a\b[^>]*?\shref=(['"])([^'"]+)\1""", tail)
    require(len(sums) == 1 and link and link[2] == url, "wrong DB-IP month, URL or digest")
    return sums[0].lower()


def firmware_regions():
    match = re.fullmatch(rb'#define SB_REGIONS "([A-Z ]+)"', REGIONS.read_bytes().strip())
    require(match, "bad firmware region list")
    return set(match[1].split())


def validate_csv(data):
    # Match geo/convert.c, including presence of every firmware region.
    regions = firmware_regions()
    seen = set()
    expected, counts, family = 0, [0, 0], 0
    for row in io.BytesIO(data):
        require(len(row) <= 96 and family < 2, "bad CSV row")
        start, end, country = row.removesuffix(b"\n").removesuffix(b"\r").split(b",")
        if country != b"ZZ":
            require(country in regions, "unsupported country")
            seen.add(country)
        af = (socket.AF_INET, socket.AF_INET6)[family]
        left = int.from_bytes(socket.inet_pton(af, start.decode("ascii")), "big")
        right = int.from_bytes(socket.inet_pton(af, end.decode("ascii")), "big")
        require(left == expected and left <= right, "gap or overlap in DB-IP")
        counts[family] += 1
        require(counts[family] <= MAX_ROWS, "too many DB-IP rows")
        expected = right + 1
        if expected == 1 << (32, 128)[family]:
            family += 1
            expected = 0
    require(family == 2 and min(counts) >= MIN_ROWS and seen == regions, "bad coverage")


def update_dbip(root, fetch=download, month=None):
    if month is None:
        month = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m")
    require(MONTH.fullmatch(month), "invalid month")
    old = read_manifest(root / "dbip.json")
    if old is not None:
        require(MONTH.fullmatch(old["month"]) and old["month"] <= month, "DB-IP rollback")
        if old["month"] == month:
            digest = old["sha256"]
            require(re.fullmatch("[0-9a-f]{64}", digest), "invalid cached digest")
            path = root / "dbip" / (digest + ".csv.gz")
            require(not path.is_symlink() and not path.parent.is_symlink(), "bad DB-IP path")
            blob = path.read_bytes()
            require(len(blob) == old["size"] and sha256(blob) == digest, "damaged DB-IP archive")
            print("DB-IP", month, "unchanged")
            return False
    url = DB_ARCHIVE.format(month)
    checksum = dbip_sha1(fetch(DB_INDEX, 128 * 1024).decode("utf-8"), url)
    blob = fetch(url, 12 * MIB)
    data = checked_inflate(blob, 64 * MIB, 31)
    require(hashlib.sha1(data).hexdigest() == checksum, "DB-IP CSV checksum mismatch")
    validate_csv(data)
    info = dict(month=month, size=len(blob), sha256=sha256(blob), csv_sha1=checksum)
    publish(root, "dbip", info, ".csv.gz", [blob], old)
    print("DB-IP", month, "verified original CSV SHA-1 and IPv4/IPv6 coverage", len(blob), sha256(blob))
    return True


def get_srs(fetch, url, asset, selector, git_blob=False):
    size = asset["size"]
    require(type(size) is int and 16 <= size <= 2 * MIB, "invalid SRS size")
    blob = fetch(url, size)
    require(len(blob) == size, "SRS length mismatch")
    if git_blob:
        digest = hashlib.sha1(f"blob {size}\0".encode() + blob).hexdigest()
        require(digest == asset["sha"], "Loyalsoldier Git blob mismatch")
    else:
        require("sha256:" + sha256(blob) == asset["digest"], "DustinWin release digest mismatch")
    require(blob[:3] == b"SRS" and blob[3] in (1, 2), "invalid SRS header")
    data = checked_inflate(blob[4:], 4 * MIB, 15)
    require(data[:3] == bytes((1, 0, selector)), "wrong SRS type")
    return blob


def dw_asset(release, name):
    assets = [a for a in release["assets"] if a["name"] == name]
    require(len(assets) == 1 and assets[0]["state"] == "uploaded", "missing or duplicate asset")
    require(assets[0]["browser_download_url"] == DW_RELEASE + name, "wrong DustinWin URL")
    return assets[0]


def dw_source(fetch, release, name, path, sources):
    # Ship the corresponding GPL source alongside every binary. Match both
    # digests against the same release snapshot before replacing any manifest.
    asset = dw_asset(release, name)
    size = asset["size"]
    require(type(size) is int and 0 < size <= 8 * MIB, "invalid source size")
    require(not path.is_symlink(), "invalid source path")
    if path.exists():
        data = checked_inflate(path.read_bytes(), size, 31)
    else:
        data = fetch(DW_RAW + name, size)
        sources[path] = gzip.compress(data, mtime=0)
    require(len(data) == size and "sha256:" + sha256(data) == asset["digest"],
            "DustinWin source digest mismatch")
    rules = json.loads(data)["rules"]
    require(len(rules) == 1 and isinstance(rules[0], dict), "wrong source structure")
    fields = {"ip_cidr"} if name == "cnip.json" else {"domain", "domain_suffix"}
    require(fields.intersection(rules[0]), "wrong source type")


def update_feeds(root, fetch=download):
    release = json.loads(fetch(DW_API, 512 * 1024))
    require(release["tag_name"] == DW_TAG and release["draft"] is False
            and release["prerelease"] is False, "wrong DustinWin release")
    source_dir = root / "feeds" / "source"
    require(not source_dir.is_symlink() and not source_dir.parent.is_symlink(), "bad source path")
    blobs, sources = {}, {}
    for name in DW_FILES:
        label = "dw-" + name
        blobs[label] = get_srs(fetch, DW_RAW + name, dw_asset(release, name), SELECTORS[label])
        source = source_dir / (sha256(blobs[label]) + ".json.gz")
        dw_source(fetch, release, name.removesuffix(".srs") + ".json", source, sources)
    ls = json.loads(fetch(LS_API, 512 * 1024))
    require(ls["type"] == "file" and ls["path"] == "srs/cn.srs"
            and ls["download_url"] == LS_RAW, "wrong Loyalsoldier resource")
    blobs["ls-cn.srs"] = get_srs(fetch, LS_RAW, ls, SELECTORS["ls-cn.srs"], True)
    files = {name: dict(size=len(data), sha256=sha256(data)) for name, data in blobs.items()}
    old = read_manifest(root / "feeds.json")
    revision = 2
    if old is not None:
        previous = old["revision"]
        require(type(previous) is int and 2 <= previous <= 2_147_483_647, "invalid revision")
        if old["files"] == files:
            require(not sources, "missing published source")
            for key, data in blobs.items():
                path = root / "feeds" / (files[key]["sha256"] + ".srs")
                require(not path.is_symlink() and not path.parent.is_symlink()
                        and path.read_bytes() == data, "damaged feed object")
            print("DustinWin and Loyalsoldier unchanged", previous)
            return False
        revision = previous + 1
        require(revision <= 2_147_483_647, "revision exhausted")
    publish(root, "feeds", dict(revision=revision, files=files), ".srs", blobs.values(), old, sources)
    print("Verified DustinWin SRS and source digests, Loyalsoldier Git blob and SRS headers, revision", revision)
    for key, info in files.items():
        print(key, info["size"], info["sha256"])
    return True


def main(argv=None, fetch=download):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="checkout of bt10-rules")
    parser.add_argument("collection", nargs="?", choices=("dbip", "feeds", "all"), default="all")
    args = parser.parse_args(argv)
    failed = False
    for key, update in (("dbip", update_dbip), ("feeds", update_feeds)):
        if args.collection in ("all", key):
            try:
                update(args.directory, fetch)
            except Exception as exc:
                print(key, "not published:", exc, file=sys.stderr)
                failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
