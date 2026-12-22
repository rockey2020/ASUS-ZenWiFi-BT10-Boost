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

publish = runpy.run_path(str(Path(__file__).with_name("publish-bt10-core.py")))["prepare"]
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


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        test(Path(tmp))
