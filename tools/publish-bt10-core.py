#!/usr/bin/env python3
"""Prepare immutable BT10 Linux ARMv7 releases in a bt10-core branch checkout.

Supports dual channels on the same bt10-core branch:
  1. Legacy channel (latest.json, 6 fields, upstream prebuilt ELF -> XZ) for <= asus-2026.24.
  2. NEON channel (latest-neon.json, 7 fields with build revision, Go 1.27.5 +
     ARMv7 NEON vmull.p8 GHASH patch + trimmed 5-tag source build) for >= asus-2026.25.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tarfile
import tempfile
from urllib.request import Request, urlopen

UPSTREAM = "SagerNet/sing-box"
API = f"https://api.github.com/repos/{UPSTREAM}/releases/latest"
MIB = 1024 * 1024
VERSION = re.compile(r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}")
NEON_TAGS = "with_quic,with_utls,http2legacy,badlinkname,tfogo_checklinkname0"
NEON_PATCH_DEST = "go-1.27.5-armv7-neon-ghash.patch"
BUILD_MAX = 999999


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


def asset_key(version, build):
    require(type(build) is int and 0 <= build <= BUILD_MAX, "invalid build revision")
    return (*version_key(version), build)


def check_arm_elf(program, version, required_tags=(b"with_quic", b"with_utls")):
    require(program[:7] == b"\x7fELF\x01\x01\x01" and len(program) >= 52
            and struct.unpack_from("<HHI", program, 16) == (2, 40, 1)
            and struct.unpack_from("<I", program, 36)[0] & 0xff000400 == 0x05000000,
            "unsupported ARM executable")
    require(all(tag in program for tag in (*required_tags, version.encode())),
            "unexpected version or missing build tags")


def pack_xz(program):
    xz = subprocess.check_output(["xz", "--threads=1", "--check=crc32", "--arm",
                                  "--lzma2=dict=8MiB", "-c"], input=program,
                                 env={"PATH": "/usr/bin:/bin"})
    require(0 < len(xz) <= 20_000_000, "release exceeds CDN size limit")
    require(subprocess.check_output(["xz", "-dc"], input=xz,
                                    env={"PATH": "/usr/bin:/bin"}) == program, "XZ mismatch")
    return xz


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
    """Legacy 6-field channel (latest.json) for <= asus-2026.24 compatibility."""
    version, name, length, digest = describe(release)
    latest = directory / "latest.json"
    if latest.exists():
        current = json.loads(latest.read_text())["version"]
        require(version_key(version) >= version_key(current), "refusing downgrade")
        if version == current:
            print(f"Already published legacy {version}")
            return False

    base = name.removesuffix(".tar.gz")
    upstream = fetch(f"https://github.com/{UPSTREAM}/releases/download/v{version}/{name}", length)
    require(len(upstream) == length and sha(upstream) == digest, "upstream digest mismatch")
    with tarfile.open(fileobj=io.BytesIO(upstream), mode="r:gz") as tar:
        program = member(tar, base + "/sing-box", 96 * MIB)
        notice = member(tar, base + "/LICENSE", 128 * 1024)
    check_arm_elf(program, version)
    require(notice == (directory / "LICENSE").read_bytes(), "upstream license changed, review it")
    source_file = directory / f"sing-box-{version}.tar.gz"
    if source_file.exists():
        source = source_file.read_bytes()
    else:
        source = fetch(f"https://codeload.github.com/{UPSTREAM}/tar.gz/refs/tags/v{version}", 20 * MIB)
    with tarfile.open(fileobj=io.BytesIO(source), mode="r:gz") as tar:
        require(member(tar, f"sing-box-{version}/LICENSE", 128 * 1024) == notice,
                "source release license mismatch")

    xz = pack_xz(program)
    info = dict(version=version, size=len(xz), sha256=sha(xz),
                program_sha256=sha(program), arch="linux-armv7", format="xz")
    manifest = (json.dumps(info, indent=2) + "\n").encode()
    outputs = {base + ".xz": xz, f"sing-box-{version}.json": manifest}
    if not source_file.exists():
        outputs[f"sing-box-{version}.tar.gz"] = source
    for filename in outputs:
        require(not (directory / filename).exists(), "version already exists, refusing overwrite")
    for filename, data in outputs.items():
        with (directory / filename).open("xb") as out:
            out.write(data)
    latest.write_bytes(manifest)
    print("Verified legacy release", version, "upstream SHA-256", digest, "source SHA-256", sha(source))
    print(manifest.decode())
    return True


def build_neon_program(source_bytes, version, go_root, go_patch, qemu_arm="qemu-arm"):
    """Build trimmed 5-tag ARMv7 sing-box deterministically with patched Go 1.27.5."""
    go_root = Path(go_root)
    go_patch = Path(go_patch)
    require(go_root.is_dir() and (go_root / "bin/go").is_file(), "invalid go_root")
    require(go_patch.is_file(), "missing go_armv7_neon_ghash.patch")

    with tempfile.TemporaryDirectory(prefix="bt10_neon_build_") as td:
        work = Path(td)
        patched_goroot = work / "goroot"
        shutil.copytree(go_root, patched_goroot, symlinks=True)
        subprocess.run(
            ["patch", "--batch", "--fuzz=0", "-p1", "-i", str(go_patch)],
            cwd=patched_goroot, check=True, stdout=subprocess.DEVNULL,
        )
        env = dict(os.environ)
        env.update({
            "GOROOT": str(patched_goroot),
            "PATH": f"{patched_goroot / 'bin'}:{env.get('PATH', '/usr/bin:/bin')}",
            "GOCACHE": str(work / "gocache"),
            "GOPATH": env.get("GOPATH", str(work / "gopath")),
            "GOTOOLCHAIN": "local",
            "TZ": "UTC",
            "LC_ALL": "C",
            "CGO_ENABLED": "0",
            "GOOS": "linux",
            "GOARCH": "arm",
            "GOARM": "7",
        })
        # Mandatory NEON GHASH qemu-arm cortex-a7 stdlib gate before compiling sing-box.
        cipher_test = work / "cipher.test"
        subprocess.run(
            [str(patched_goroot / "bin/go"), "test", "-c", "-o", str(cipher_test), "crypto/cipher"],
            env=env, check=True,
        )
        nm_out = subprocess.check_output(
            [str(patched_goroot / "bin/go"), "tool", "nm", str(cipher_test)],
            env=env, text=True,
        )
        require("crypto/internal/fips140/aes/gcm.ghashNEON" in nm_out, "missing ghashNEON symbol in Go stdlib")
        subprocess.run([qemu_arm, "-cpu", "cortex-a7", str(cipher_test)], env=env, check=True)

        src_dir = work / "src"
        src_dir.mkdir()
        with tarfile.open(fileobj=io.BytesIO(source_bytes), mode="r:gz") as tar:
            tar.extractall(src_dir, filter="data")
        pkg_dir = src_dir / f"sing-box-{version}"
        require(pkg_dir.is_dir(), "missing extracted sing-box source dir")

        ldflags = (
            f"-X 'github.com/sagernet/sing-box/constant.Version={version}' "
            "-X runtime.godebugDefault=multipathtcp=0,tlssha1=1 -checklinkname=0 -s -w -buildid="
        )
        out_bin = work / "sing-box"
        subprocess.run(
            [
                str(patched_goroot / "bin/go"), "build", "-trimpath", "-buildvcs=false",
                "-tags", NEON_TAGS, "-ldflags", ldflags, "-o", str(out_bin), "./cmd/sing-box",
            ],
            cwd=pkg_dir, env=env, check=True,
        )
        ver_out = subprocess.check_output(
            [qemu_arm, "-cpu", "cortex-a7", str(out_bin), "version"],
            env=env, text=True,
        )
        require(ver_out.startswith(f"sing-box version {version}\n"), f"bad version output: {ver_out}")
        require(" linux/arm\n" in ver_out and NEON_TAGS in ver_out, f"bad tags/env output: {ver_out}")
        return out_bin.read_bytes()


def prepare_neon(directory, release, go_root=None, go_patch=None, build_rev=None,
                 qemu_arm="qemu-arm", fetch=download, builder=build_neon_program):
    """7-field NEON channel (latest-neon.json) for >= asus-2026.25."""
    version, _, _, _ = describe(release)
    latest = directory / "latest-neon.json"
    if latest.exists():
        cur = json.loads(latest.read_text())
        cur_ver = cur["version"]
        cur_build = cur["build"]
        require(version_key(version) >= version_key(cur_ver), "refusing NEON downgrade")
        if version == cur_ver:
            if build_rev is None:
                print(f"Already published NEON {version}-bt10.{cur_build}")
                return False
            require(type(build_rev) is int and build_rev > cur_build,
                    "refusing same/lower build revision")
            build = build_rev
        else:
            build = 1 if build_rev is None else build_rev
            require(type(build) is int and 1 <= build <= BUILD_MAX, "invalid build revision")
    else:
        build = 1 if build_rev is None else build_rev
        require(type(build) is int and 1 <= build <= BUILD_MAX, "invalid build revision")

    notice = (directory / "LICENSE").read_bytes()
    source_file = directory / f"sing-box-{version}.tar.gz"
    if source_file.exists():
        source = source_file.read_bytes()
    else:
        source = fetch(f"https://codeload.github.com/{UPSTREAM}/tar.gz/refs/tags/v{version}", 20 * MIB)
    with tarfile.open(fileobj=io.BytesIO(source), mode="r:gz") as tar:
        require(member(tar, f"sing-box-{version}/LICENSE", 128 * 1024) == notice,
                "source release license mismatch")

    program = builder(source, version, go_root, go_patch, qemu_arm=qemu_arm)
    check_arm_elf(program, version, required_tags=(b"with_quic", b"with_utls", b"http2legacy"))
    xz = pack_xz(program)
    info = dict(version=version, build=build, size=len(xz), sha256=sha(xz),
                program_sha256=sha(program), arch="linux-armv7", format="xz")
    manifest = (json.dumps(info, indent=2) + "\n").encode()

    xz_name = f"sing-box-{version}-bt10.{build}-linux-armv7.xz"
    json_name = f"sing-box-{version}-bt10.{build}.json"
    outputs = {xz_name: xz, json_name: manifest}
    if not source_file.exists():
        outputs[f"sing-box-{version}.tar.gz"] = source
    for filename in outputs:
        require(not (directory / filename).exists(), "NEON version/build already exists, refusing overwrite")
    for filename, data in outputs.items():
        with (directory / filename).open("xb") as out:
            out.write(data)
    if go_patch and Path(go_patch).is_file():
        (directory / NEON_PATCH_DEST).write_bytes(Path(go_patch).read_bytes())
    latest.write_bytes(manifest)
    print(f"Verified NEON release {version}-bt10.{build} source SHA-256 {sha(source)}")
    print(manifest.decode())
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="checkout of bt10-core")
    parser.add_argument("--channel", choices=("legacy", "neon", "both"), default="legacy")
    parser.add_argument("--go-root", type=Path, help="Go 1.27.5 root for NEON channel")
    parser.add_argument("--go-patch", type=Path,
                        default=Path(__file__).resolve().parent / "patches/go_armv7_neon_ghash.patch")
    parser.add_argument("--build-rev", type=int, default=None)
    parser.add_argument("--qemu-arm", default="qemu-arm")
    args = parser.parse_args()
    rel = json.loads(download(API, MIB))
    if args.channel in ("legacy", "both"):
        prepare(args.directory, rel)
    if args.channel in ("neon", "both"):
        prepare_neon(args.directory, rel, go_root=args.go_root, go_patch=args.go_patch,
                     build_rev=args.build_rev, qemu_arm=args.qemu_arm)
