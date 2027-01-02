#!/usr/bin/env python3
"""Offline tests for the BT10 program publisher. No upstream code is executed."""
from pathlib import Path
import hashlib
import io
import json
import lzma
import runpy
import struct
import tarfile
import tempfile

mod = runpy.run_path(str(Path(__file__).with_name("publish-bt10-core.py")))
publish = mod["prepare"]
publish_neon = mod["prepare_neon"]
notice = b"upstream license"
version = "1.14.11"
name = f"sing-box-{version}-linux-armv7"


def archive(files):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as tar:
        for path, data in files:
            member = tarfile.TarInfo(path)
            member.size = len(data)
            tar.addfile(member, io.BytesIO(data))
    return stream.getvalue()


def asset(blob):
    return {"state": "uploaded", "name": name + ".tar.gz", "size": len(blob),
            "digest": "sha256:" + hashlib.sha256(blob).hexdigest()}


def test(directory):
    header = bytearray(52)
    header[:7] = b"\x7fELF\x01\x01\x01"
    struct.pack_into("<HHI", header, 16, 2, 40, 1)
    struct.pack_into("<I", header, 36, 0x05000000)
    program = bytes(header) + b"with_quic,with_utls " + version.encode()
    upstream = archive([(name + "/sing-box", program), (name + "/LICENSE", notice)])
    source = archive([(f"sing-box-{version}/LICENSE", notice)])
    original = {"draft": False, "prerelease": False, "tag_name": "v" + version,
                "assets": [asset(upstream)]}
    def fetch(url, maximum):
        assert url.startswith(("https://github.com/SagerNet/sing-box/releases/download/",
                               "https://codeload.github.com/SagerNet/sing-box/tar.gz/refs/tags/"))
        return upstream if url.endswith(".tar.gz") else source

    (directory / "LICENSE").write_bytes(notice)
    latest = directory / "latest.json"
    def expect_reject(**kwargs):
        snapshot = {p.name: p.read_bytes() for p in directory.iterdir()}
        try:
            publish(directory, {**original, **kwargs}, fetch)
        except ValueError:
            assert snapshot == {p.name: p.read_bytes() for p in directory.iterdir()}
            return
        raise AssertionError("accepted bad release")

    expect_reject(draft=True)
    expect_reject(prerelease=True)
    expect_reject(tag_name="v1.14.11-beta.1")
    expect_reject(tag_name="v1.14.11/../bad")
    expect_reject(assets=[asset(upstream)] * 2)
    expect_reject(assets=[dict(asset(upstream), digest="sha256:" + "a" * 64)])
    expect_reject(assets=[dict(asset(upstream), size=len(upstream) + 1)])
    expect_reject(assets=[])
    (directory / "LICENSE").write_bytes(b"different license")
    expect_reject()
    (directory / "LICENSE").write_bytes(notice)
    latest.write_text('{"version":"1.14.12"}')
    expect_reject()
    latest.write_text('{"version":"1.14.10"}')
    print("PASS rejected downgrade, altered digest or size, license change, draft, pre-release and duplicate asset")
    assert publish(directory, original, fetch)
    info = json.loads(latest.read_bytes())
    packed = (directory / (name + ".xz")).read_bytes()
    assert lzma.decompress(packed) == program
    assert info["program_sha256"] == hashlib.sha256(program).hexdigest()
    assert info["sha256"] == hashlib.sha256(packed).hexdigest()
    assert info["size"] == len(packed)
    assert (directory / f"sing-box-{version}.json").read_bytes() == latest.read_bytes()
    assert (directory / f"sing-box-{version}.tar.gz").read_bytes() == source
    assert not publish(directory, original, lambda *_: (_ for _ in ()).throw(AssertionError()))
    latest.write_text('{"version":"1.14.10"}')
    expect_reject()
    print("PASS simulated update, double digest, source, unchanged release and immutable files")

    # Dual-channel NEON publisher tests (latest-neon.json, 7 fields + build bump + immutable artifacts)
    neon_program = bytes(header) + b"with_quic,with_utls,http2legacy,badlinkname,tfogo_checklinkname0 " + version.encode()
    patch_file = directory.parent / "go_armv7_neon_ghash.patch"
    patch_file.write_bytes(b"diff --git a/x b/x\n")
    def fake_builder(src_bytes, ver, go_root, go_patch, qemu_arm="qemu-arm"):
        assert src_bytes == source and ver == version
        return neon_program

    neon_latest = directory / "latest-neon.json"
    assert publish_neon(directory, original, go_patch=patch_file, fetch=fetch, builder=fake_builder)
    ninfo = json.loads(neon_latest.read_bytes())
    assert set(ninfo.keys()) == {"version", "build", "size", "sha256", "program_sha256", "arch", "format"}
    assert ninfo["version"] == version and ninfo["build"] == 1
    neon_xz = (directory / f"sing-box-{version}-bt10.1-linux-armv7.xz").read_bytes()
    assert lzma.decompress(neon_xz) == neon_program
    assert ninfo["sha256"] == hashlib.sha256(neon_xz).hexdigest()
    assert ninfo["program_sha256"] == hashlib.sha256(neon_program).hexdigest()
    assert (directory / f"sing-box-{version}-bt10.1.json").read_bytes() == neon_latest.read_bytes()
    assert (directory / "go-1.27.5-armv7-neon-ghash.patch").read_bytes() == b"diff --git a/x b/x\n"
    # Same version without build_rev is a clean no-op
    assert not publish_neon(directory, original, go_patch=patch_file, fetch=fetch, builder=fake_builder)
    # Same version with build_rev=1 (not strictly greater) rejected
    try:
        publish_neon(directory, original, go_patch=patch_file, build_rev=1, fetch=fetch, builder=fake_builder)
        raise AssertionError("accepted duplicate build_rev")
    except ValueError:
        pass
    # Same version with build_rev=2 succeeds and publishes immutable bt10.2!
    assert publish_neon(directory, original, go_patch=patch_file, build_rev=2, fetch=fetch, builder=fake_builder)
    ninfo2 = json.loads(neon_latest.read_bytes())
    assert ninfo2["version"] == version and ninfo2["build"] == 2
    assert (directory / f"sing-box-{version}-bt10.2-linux-armv7.xz").is_file()
    # Downgrade to lower version rejected
    try:
        older = dict(original, tag_name="v1.14.10", assets=[dict(asset(upstream), name="sing-box-1.14.10-linux-armv7.tar.gz")])
        publish_neon(directory, older, go_patch=patch_file, fetch=fetch, builder=fake_builder)
        raise AssertionError("accepted NEON downgrade")
    except ValueError:
        pass
    print("PASS NEON dual-channel manifest (7 fields), build bump 1->2, patch archiving and downgrade rejection")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        test(Path(tmp))
