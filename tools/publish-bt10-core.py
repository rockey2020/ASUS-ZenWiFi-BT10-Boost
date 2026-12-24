#!/usr/bin/env python3
"""Prepare an immutable BT10 Linux ARMv7 release in a bt10-core branch checkout.

Run from a trusted host. Only the publisher needs access to GitHub Releases.
No downloaded program or upstream build script is executed by this job.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import struct
import subprocess
import tarfile
from urllib.request import Request, urlopen

UPSTREAM = "SagerNet/sing-box"
API = f"https://api.github.com/repos/{UPSTREAM}/releases/latest"
MIB = 1024 * 1024
VERSION = re.compile(r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def download(url, limit):
    request = Request(url, headers={"User-Agent": "BT10-Boost-release"})
    with urlopen(request, timeout=90) as response:
        require(response.status == 200 and response.url.startswith("https://"), "bad response")
        data = response.read(limit + 1)
    require(0 < len(data) <= limit, "file size out of bounds")
    return data


def sha(data):
    return hashlib.sha256(data).hexdigest()


def version_key(version):
    require(isinstance(version, str) and VERSION.fullmatch(version), "invalid stable version")
    return tuple(map(int, version.split(".")))


def describe(release):
    require(release.get("draft") is False and release.get("prerelease") is False, "unstable")
    tag = release["tag_name"]
    require(tag.startswith("v"), "missing v prefix")
    version_key(tag[1:])
    name = f"sing-box-{tag[1:]}-linux-armv7.tar.gz"
    assets = [a for a in release["assets"] if a.get("name") == name]
    require(len(assets) == 1, "expected one ARMv7 asset")
    asset = assets[0]
    require(asset["state"] == "uploaded" and type(asset["size"]) is int
            and 0 < asset["size"] <= 32 * MIB, "invalid upstream size or state")
    require(re.fullmatch(r"sha256:[a-f0-9]{64}", asset["digest"]), "missing SHA-256")
    return tag[1:], name, asset["size"], asset["digest"][7:]


def member(tar, name, limit):
    matches = [m for m in tar if m.name == name]
    require(len(matches) == 1 and matches[0].isfile()
            and 0 < matches[0].size <= limit, f"invalid archive member {name}")
    return tar.extractfile(matches[0]).read()


def prepare(directory, release, fetch=download):
    version, name, length, digest = describe(release)
    latest = directory / "latest.json"
    if latest.exists():
        current = json.loads(latest.read_text())["version"]
        require(version_key(version) >= version_key(current), "refusing downgrade")
        if version == current:
            print(f"Already published {version}")
            return False

    base = name.removesuffix(".tar.gz")
    upstream = fetch(f"https://github.com/{UPSTREAM}/releases/download/v{version}/{name}", length)
    require(len(upstream) == length and sha(upstream) == digest, "upstream digest mismatch")
    with tarfile.open(fileobj=io.BytesIO(upstream), mode="r:gz") as tar:
        program = member(tar, base + "/sing-box", 96 * MIB)
        notice = member(tar, base + "/LICENSE", 128 * 1024)
    require(program[:7] == b"\x7fELF\x01\x01\x01" and len(program) >= 52
            and struct.unpack_from("<HHI", program, 16) == (2, 40, 1)
            and struct.unpack_from("<I", program, 36)[0] & 0xff000400 == 0x05000000,
            "unsupported ARM executable")
    require(all(tag in program for tag in (b"with_quic", b"with_utls", version.encode())),
            "unexpected version or missing build tags")
    require(notice == (directory / "LICENSE").read_bytes(), "upstream license changed, review it")
    source = fetch(f"https://codeload.github.com/{UPSTREAM}/tar.gz/refs/tags/v{version}", 20 * MIB)
    with tarfile.open(fileobj=io.BytesIO(source), mode="r:gz") as tar:
        require(member(tar, f"sing-box-{version}/LICENSE", 128 * 1024) == notice,
                "source release license mismatch")

    xz = subprocess.check_output(["xz", "--threads=1", "--check=crc32", "--arm",
                                  "--lzma2=dict=8MiB", "-c"], input=program,
                                 env={"PATH": "/usr/bin:/bin"})
    require(0 < len(xz) <= 20_000_000, "release exceeds CDN size limit")
    require(subprocess.check_output(["xz", "-dc"], input=xz,
                                    env={"PATH": "/usr/bin:/bin"}) == program, "XZ mismatch")
    info = dict(version=version, size=len(xz), sha256=sha(xz),
                program_sha256=sha(program), arch="linux-armv7", format="xz")
    manifest = (json.dumps(info, indent=2) + "\n").encode()
    outputs = {base + ".xz": xz, f"sing-box-{version}.tar.gz": source,
               f"sing-box-{version}.json": manifest}
    for filename in outputs:
        require(not (directory / filename).exists(), "version already exists, refusing overwrite")
    for filename, data in outputs.items():
        with (directory / filename).open("xb") as out:
            out.write(data)
    latest.write_bytes(manifest)
    print("Verified release", version, "upstream SHA-256", digest, "source SHA-256", sha(source))
    print(manifest.decode())
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="checkout of bt10-core")
    args = parser.parse_args()
    prepare(args.directory, json.loads(download(API, MIB)))
