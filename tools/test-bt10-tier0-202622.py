#!/usr/bin/env python3
"""Comprehensive Wave 2 automated test suite for BT10 asus-2026.22.

Covers:
  1. ASan+UBSan C unit tests on real tcp_bbr3.c / tcp_roccet.c (test-bt10-tier0-cc.c)
     and real rc/lan.c bt10_init_tier0_net() (test-bt10-tier0-lan.c).
  2. Negative invariant tests for tools/apply-bt10-kernel-patches.py (forbidden .h,
     SUBLEVEL tamper, EXPORT_SYMBOL delta, patch SHA-256 tamper, source SHA-256 tamper).
  3. Negative exit-code tests for tools/test-bt10-kabi-guard.py (exit codes 2, 10, 11,
     12, 13, 14) using deterministic synthetic fixtures and mocked CLI shims.
  4. Deterministic RFC 8017 §8.1.1 RSASSA-PSS-SHA256 signing consistency & OpenSSL
     'Verified OK' validation against real targets/keys/demo/GEN3/Krot-fld.pem.
  5. Static security & redline audit of rc/lan.c, rc/bt10_diag.c, tools/check-bt10-bbr.sh,
     VERSION, and tools/bt10-kernel-patches.json.
"""

import hashlib
import json
import os
import re
import shutil
import stat
import struct
import subprocess as sp
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
RC = ROOT / "asuswrt/release/src/router/rc"
KROT_PEM = ROOT / "asuswrt/release/src-rt-5.04behnd.4916/targets/keys/demo/GEN3/Krot-fld.pem"


def pick_asan_cc(work: Path) -> str:
    env_cc = os.environ.get("CC")
    candidates = [env_cc] if env_cc else (
        ["gcc", "cc", "clang"] if sys.platform.startswith("linux") else ["clang", "cc", "gcc"]
    )
    probe_c = work / "_asan_probe.c"
    probe_bin = work / "_asan_probe"
    probe_c.write_text("int main(void){return 0;}\n", encoding="utf-8")
    for cand in candidates:
        if not cand or not shutil.which(cand):
            continue
        r = sp.run([cand, "-fsanitize=address,undefined", str(probe_c), "-o", str(probe_bin)],
                   capture_output=True)
        if r.returncode == 0:
            return cand
    raise RuntimeError(f"No C compiler with ASan+UBSan runtime found among {candidates}")


def run_c_asan_test(cc: str, src: Path, include_dirs, work: Path, tag: str):
    exe = work / tag
    cmd = [
        cc, "-O1", "-g", "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
        "-Wall", "-Wextra", "-Werror",
    ]
    for inc in include_dirs:
        cmd.extend(["-I", str(inc)])
    cmd.extend(["-o", str(exe), str(src)])
    sp.run(cmd, check=True)
    res = sp.run([str(exe)], check=True, capture_output=True, text=True)
    print(res.stdout.strip())


def test_c_unit_suites(work: Path):
    cc = pick_asan_cc(work)
    run_c_asan_test(cc, TOOLS / "test-bt10-tier0-cc.c", [TOOLS / "tier0_cc_stubs"], work, "test_tier0_cc")
    run_c_asan_test(cc, TOOLS / "test-bt10-tier0-lan.c", [], work, "test_tier0_lan")
    print(f"[PASS] 1. ASan+UBSan C unit suites (cc={cc}: tcp_bbr3 + tcp_roccet + lan.c bt10_init_tier0_net)")


def test_apply_script_negatives(work: Path):
    applier = TOOLS / "apply-bt10-kernel-patches.py"
    base_manifest = json.loads((TOOLS / "bt10-kernel-patches.json").read_text(encoding="utf-8"))

    # Create minimal fake repo & kernel dir for negative invariant tests
    fake_repo = work / "neg_repo"
    fake_kdir = work / "neg_kdir"
    (fake_repo / "patches").mkdir(parents=True)
    (fake_repo / "src").mkdir(parents=True)
    (fake_kdir / "net/ipv4").mkdir(parents=True)
    (fake_kdir / "include/linux").mkdir(parents=True)

    (fake_kdir / "Makefile").write_text(
        "# SPDX-License-Identifier: GPL-2.0\nVERSION = 4\nPATCHLEVEL = 19\nSUBLEVEL = 294\nEXTRAVERSION =\n",
        encoding="utf-8",
    )
    (fake_kdir / "net/ipv4/demo.c").write_text("int demo(void)\n{\n\treturn 0;\n}\n", encoding="utf-8")
    (fake_kdir / "include/linux/skbuff.h").write_text("struct sk_buff { int a; };\n", encoding="utf-8")
    src_file = fake_repo / "src/tier0_demo.c"
    src_file.write_text("/* demo */\n", encoding="utf-8")
    src_sha = hashlib.sha256(src_file.read_bytes()).hexdigest()

    def run_case(
        label: str,
        patch_id: str,
        patch_body: str,
        files_list,
        tamper_patch_sha=False,
        tamper_src_sha=False,
        tamper_bundle_sha=False,
        expect_fail=True,
    ):
        pfile = fake_repo / "patches" / f"{label}.patch"
        pfile.write_text(patch_body, encoding="utf-8")
        psha = hashlib.sha256(pfile.read_bytes()).hexdigest()
        if tamper_patch_sha:
            psha = "0" * 64
        effective_src_sha = ("f" * 64) if tamper_src_sha else src_sha
        bundle_lines = [f"{patch_id}:{psha}", f"S-1:{effective_src_sha}"]
        bundle_sha = hashlib.sha256(("\n".join(bundle_lines) + "\n").encode("utf-8")).hexdigest()
        if tamper_bundle_sha:
            bundle_sha = "a" * 64
        m = {
            "schema_version": 1,
            "sublevel_lock": 294,
            "frozen_ko_count": 136,
            "kpatch_tag": "bt10-test",
            "bundle_sha256": bundle_sha,
            "bundle_sha8": bundle_sha[:8],
            "invariants": base_manifest["invariants"],
            "tier0_sources": [
                {
                    "id": "S-1",
                    "source_file": "src/tier0_demo.c",
                    "dest_relpath": "net/ipv4/tier0_demo.c",
                    "sha256": effective_src_sha,
                }
            ],
            "patches": [
                {
                    "id": patch_id,
                    "group": "tier1-lts",
                    "patch_file": f"patches/{label}.patch",
                    "patch_sha256": psha,
                    "files": files_list,
                    "enabled": True,
                }
            ],
        }
        mpath = fake_repo / f"manifest_{label}.json"
        mpath.write_text(json.dumps(m), encoding="utf-8")
        proc = sp.run(
            [sys.executable, str(applier), "--repo-root", str(fake_repo), "--kernel-dir", str(fake_kdir), "--manifest", str(mpath), "--check-only"],
            capture_output=True,
            text=True,
        )
        if expect_fail:
            assert proc.returncode != 0, f"Expected failure for negative case '{label}', got rc=0"
        else:
            assert proc.returncode == 0, f"Expected PASS for case '{label}', got rc={proc.returncode}: {proc.stderr}"
        return proc.stderr

    # 2a. Forbidden .h modification (skbuff.h)
    err = run_case(
        "forbid_hdr",
        "T1-9001",
        "diff --git a/include/linux/skbuff.h b/include/linux/skbuff.h\n"
        "--- a/include/linux/skbuff.h\n+++ b/include/linux/skbuff.h\n"
        "@@ -1 +1 @@\n-struct sk_buff { int a; };\n+struct sk_buff { int a; int b; };\n",
        ["include/linux/skbuff.h"],
    )
    assert "not permitted by allowlist" in err, err

    # 2b. Forbidden Makefile SUBLEVEL modification
    err = run_case(
        "forbid_sublevel",
        "T1-9002",
        "diff --git a/Makefile b/Makefile\n"
        "--- a/Makefile\n+++ b/Makefile\n"
        "@@ -2,3 +2,3 @@\n VERSION = 4\n PATCHLEVEL = 19\n-SUBLEVEL = 294\n+SUBLEVEL = 325\n",
        ["Makefile"],
    )
    assert "SUBLEVEL" in err or "forbidden" in err, err

    # 2c. Forbidden EXPORT_SYMBOL delta
    err = run_case(
        "forbid_export",
        "T1-9003",
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "--- a/net/ipv4/demo.c\n+++ b/net/ipv4/demo.c\n"
        "@@ -2,3 +2,4 @@\n {\n \treturn 0;\n }\n+EXPORT_SYMBOL(demo);\n",
        ["net/ipv4/demo.c"],
    )
    assert "EXPORT_SYMBOL" in err, err

    # 2d. Patch SHA-256 tampering
    err = run_case(
        "tamper_patch_sha",
        "T1-9004",
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "--- a/net/ipv4/demo.c\n+++ b/net/ipv4/demo.c\n"
        "@@ -1,4 +1,4 @@\n int demo(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n",
        ["net/ipv4/demo.c"],
        tamper_patch_sha=True,
    )
    assert "SHA-256 mismatch" in err, err

    # 2e. Tier 0 source SHA-256 tampering
    err = run_case(
        "tamper_src_sha",
        "T1-9005",
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "--- a/net/ipv4/demo.c\n+++ b/net/ipv4/demo.c\n"
        "@@ -1,4 +1,4 @@\n int demo(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n",
        ["net/ipv4/demo.c"],
        tamper_src_sha=True,
    )
    assert "SHA-256 mismatch" in err, err

    # 2f. [3A P2-7] Tampered bundle_sha256 rejection
    err = run_case(
        "tamper_bundle_sha",
        "T1-9006",
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "--- a/net/ipv4/demo.c\n+++ b/net/ipv4/demo.c\n"
        "@@ -1,4 +1,4 @@\n int demo(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n",
        ["net/ipv4/demo.c"],
        tamper_bundle_sha=True,
    )
    assert "bundle_sha256 mismatch" in err, err

    # 2g. [3A P2-7] Tampered +++ b/evil_path mismatch against diff --git header
    err = run_case(
        "tamper_plus_path",
        "T1-9007",
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "--- a/net/ipv4/demo.c\n+++ b/evil_path\n"
        "@@ -1,4 +1,4 @@\n int demo(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n",
        ["net/ipv4/demo.c"],
    )
    assert "does not match diff --git" in err, err

    # 2h. [3A P2-7] Line-anchored ^diff --git ignores mid-line prose mention
    run_case(
        "midline_diff_git_ok",
        "T1-9008",
        "Subject: note about diff --git formatting in commit log\n\n"
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "--- a/net/ipv4/demo.c\n+++ b/net/ipv4/demo.c\n"
        "@@ -1,4 +1,4 @@\n int demo(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n",
        ["net/ipv4/demo.c"],
        expect_fail=False,
    )
    print("[PASS] 2. apply-bt10-kernel-patches.py negative & anchor tests (7/7 rejected + 1/1 anchor PASS)")


def deterministic_fits_sign(hdr: bytes, key_pem: Path) -> bytes:
    txt = sp.check_output(["openssl", "rsa", "-in", str(key_pem), "-text", "-noout"], text=True, stderr=sp.DEVNULL)

    def parse_hex_block(label: str) -> int:
        m = re.search(rf"{re.escape(label)}:\s*\n((?:\s+[0-9a-fA-F:]+\n)+)", txt)
        assert m, f"Missing {label}"
        return int(re.sub(r"[^0-9a-fA-F]", "", m.group(1)), 16)

    n = parse_hex_block("modulus")
    d = parse_hex_block("privateExponent")
    em_bits = n.bit_length() - 1
    em_len = (em_bits + 7) // 8
    m_hash = hashlib.sha256(hdr).digest()
    salt = hashlib.sha256(b"BT10-FITS-PSS-v1\x00" + m_hash).digest()
    h = hashlib.sha256(b"\x00" * 8 + m_hash + salt).digest()
    db = b"\x00" * (em_len - 32 - 32 - 2) + b"\x01" + salt
    db_len = em_len - 32 - 1
    out = bytearray()
    ctr = 0
    while len(out) < db_len:
        out.extend(hashlib.sha256(h + struct.pack(">I", ctr)).digest())
        ctr += 1
    masked_db = bytearray(a ^ b for a, b in zip(db, out[:db_len]))
    masked_db[0] &= (0xFF >> (8 * em_len - em_bits))
    em = bytes(masked_db) + h + b"\xbc"
    return pow(int.from_bytes(em, "big"), d, n).to_bytes(em_len, "big")


def test_deterministic_fits_signing(work: Path):
    assert KROT_PEM.is_file(), f"Missing {KROT_PEM}"
    sample_hdr = b"\xd0\x0d\xfe\xed" + struct.pack(">I", 2516) + (b"BT10-FITS-HDR" * 200)[:2508]
    sig1 = deterministic_fits_sign(sample_hdr, KROT_PEM)
    sig2 = deterministic_fits_sign(sample_hdr, KROT_PEM)
    assert len(sig1) == 256 and sig1 == sig2, "RSASSA-PSS signature not deterministic!"

    pub = work / "krot_pub.pem"
    hdr_f = work / "hdr.bin"
    sig_f = work / "sig.bin"
    hdr_f.write_bytes(sample_hdr)
    sig_f.write_bytes(sig1)
    sp.run(["openssl", "rsa", "-in", str(KROT_PEM), "-pubout", "-out", str(pub)], check=True, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    ver = sp.run(
        [
            "openssl", "dgst", "-verify", str(pub), "-sha256",
            "-sigopt", "rsa_padding_mode:pss", "-sigopt", "rsa_pss_saltlen:-1",
            "-signature", str(sig_f), str(hdr_f),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "Verified OK" in ver.stdout, ver.stdout
    print("[PASS] 3. Deterministic RFC 8017 RSASSA-PSS-SHA256 FITS signing (sig1 == sig2 & Verified OK)")


def test_kabi_guard_exit_codes(work: Path):
    """Test tools/test-bt10-kabi-guard.py deterministic exit codes: 0, 2, 10, 11, 12, 13, 14."""
    sys.path.insert(0, str(TOOLS))
    import importlib.util
    spec = importlib.util.spec_from_file_location("kabi_guard", str(TOOLS / "test-bt10-kabi-guard.py"))
    kg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(kg)

    # 4a. Exit code 2 on missing input file
    proc2 = sp.run(
        [
            sys.executable, str(TOOLS / "test-bt10-kabi-guard.py"),
            "--pkgtb", str(work / "missing.pkgtb"),
            "--baseline-boot-itb", str(work / "missing.itb"),
            "--baseline-rootfs", str(work / "missing_dir"),
            "--vmlinux", str(work / "missing.vmlinux"),
            "--module-symvers", str(work / "missing.symvers"),
            "--baseline-dwarf", str(work / "missing.o"),
            "--patched-dwarf", str(work / "missing.o"),
            "--repo-root", str(ROOT),
            "--key-pem", str(KROT_PEM),
        ],
        capture_output=True,
        text=True,
    )
    assert proc2.returncode == 2, f"Expected exit code 2, got {proc2.returncode}: {proc2.stderr}"

    # 4b. Test Gate 1 / 2 / 3 / 4 exit code mapping (10, 11, 12, 13, 14) via synthetic harness
    harness = work / "kabi_exit_harness.py"
    harness.write_text(
        f"""
import importlib.util, os, sys
from pathlib import Path
from unittest import mock

spec = importlib.util.spec_from_file_location("kg", {str(TOOLS / "test-bt10-kabi-guard.py")!r})
kg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kg)

td = Path({str(work / "kg_mock")!r})
td.mkdir(parents=True, exist_ok=True)
for f in ("a.pkgtb", "b.itb", "vmlinux", "symvers", "base.o", "patch.o", "key.pem"):
    (td / f).write_bytes(b"stub")
(td / "base_rootfs").mkdir(exist_ok=True)

def invoke(g1_ok, g2_ok, g3_ok, g4_ok):
    def fake_run(cmd, **kw):
        class R:
            returncode = 0
            stdout = ""
            stderr = ""
        # Ensure unpacked rootfs dir exists
        if "unsquashfs" in str(cmd[0]) and "-d" in cmd:
            Path(cmd[cmd.index("-d") + 1]).mkdir(parents=True, exist_ok=True)
        if "dumpimage" in str(cmd[0]) and "-o" in cmd:
            Path(cmd[cmd.index("-o") + 1]).write_bytes(b"stub")
        return R()

    with mock.patch.object(kg, "resolve_readelf", return_value="/bin/true"), \\
         mock.patch.object(kg, "find_tool", side_effect=lambda name, *a: name), \\
         mock.patch.object(kg.subprocess, "run", side_effect=fake_run), \\
         mock.patch.object(kg, "run_gate1", return_value={{"pass": g1_ok, "structs_zero_diff": 57 if g1_ok else 56, "structs_total": 57, "rate_sample_ok": g1_ok, "tc_fq_qd_stats_ok": g1_ok, "invariants": {{}}, "errors": [] if g1_ok else ["g1 fail"]}}), \\
         mock.patch.object(kg, "run_gate2", return_value={{"pass": g2_ok, "ko_count": 139, "vermagic_matches": 139, "vmlinux_exports": 8105, "ko_inter_exports": 1729, "total_undef_edges": 7893, "missing_symbols": 0 if g2_ok else 1, "gpl_violations": 0, "arm32_relocations_checked": 1000, "arm32_relocation_errors": 0, "errors": [] if g2_ok else ["g2 fail"]}}), \\
         mock.patch.object(kg, "run_gate3", return_value={{"pass": g3_ok, "pkgtb_bytes": 60530000, "pkgtb_margin_bytes": 6578864, "kernel_lzma_bytes": 3549000, "vmlinux_bin_bytes": 11805764, "vmlinux_bin_margin_bytes": 20667324, "fits_verified": g3_ok, "errors": [] if g3_ok else ["g3 fail"]}}), \\
         mock.patch.object(kg, "run_gate4", return_value={{"pass": g4_ok, "frozen_source_violations": 0 if g4_ok else 1, "baseline_ko_zero_diff": 136, "baseline_ko_total": 136, "extra_non_allowlisted_ko": [], "errors": [] if g4_ok else ["g4 fail"]}}), \\
         mock.patch.object(sys, "argv", [
             "guard", "--pkgtb", str(td/"a.pkgtb"), "--baseline-boot-itb", str(td/"b.itb"),
             "--baseline-rootfs", str(td/"base_rootfs"), "--vmlinux", str(td/"vmlinux"),
             "--module-symvers", str(td/"symvers"), "--baseline-dwarf", str(td/"base.o"),
             "--patched-dwarf", str(td/"patch.o"), "--repo-root", str(td),
             "--key-pem", str(td/"key.pem"),
         ]):
        return kg.main()

assert invoke(True, True, True, True) == 0
assert invoke(False, True, True, True) == 10
assert invoke(True, False, True, True) == 11
assert invoke(True, True, False, True) == 12
assert invoke(True, True, True, False) == 13
assert invoke(False, False, True, True) == 14
assert invoke(False, True, False, False) == 14
print("OK_EXIT_CODES")
""",
        encoding="utf-8",
    )
    res = sp.run([sys.executable, str(harness)], check=True, capture_output=True, text=True)
    assert "OK_EXIT_CODES" in res.stdout

    # 4c. Real ARM32 ELF relocation parser negative test (unsupported reloc type must be rejected!)
    bad_elf = bytearray(256)
    bad_elf[0:4] = b"\x7fELF"
    bad_elf[4] = 1  # ELF32
    bad_elf[5] = 1  # LE
    bad_elf[6] = 1
    # e_type=1 (ET_REL), e_machine=40 (EM_ARM), e_shoff=64, e_shentsize=40, e_shnum=4, e_shstrndx=3
    struct.pack_into("<HHIIIIIHHHHHH", bad_elf, 16, 1, 40, 1, 0, 0, 64, 0, 52, 0, 0, 40, 4, 3)
    # Sections at 64..224: [0]=NULL, [1]=.text (SHF_ALLOC|EXEC, off=224, sz=4), [2]=.rel.text (type=9, off=228, sz=8, link=0, info=1), [3]=.shstrtab (off=236, sz=20)
    # Make minimal symtab at [3] and shstrtab at [4]
    bad_elf = bytearray(320)
    bad_elf[0:4] = b"\x7fELF"
    bad_elf[4] = 1; bad_elf[5] = 1; bad_elf[6] = 1
    struct.pack_into("<HHIIIIIHHHHHH", bad_elf, 16, 1, 40, 1, 0, 0, 64, 0, 52, 0, 0, 40, 5, 4)
    # [1] .text
    struct.pack_into("<IIIIIIIIII", bad_elf, 64 + 40 * 1, 1, 1, 6, 0, 264, 4, 0, 0, 4, 0)
    # [2] .rel.text (type=9, link=3, info=1, off=268, sz=8, entsize=8)
    struct.pack_into("<IIIIIIIIII", bad_elf, 64 + 40 * 2, 7, 9, 0, 0, 268, 8, 3, 1, 4, 8)
    # [3] .symtab (type=2, link=4, off=276, sz=16, entsize=16)
    struct.pack_into("<IIIIIIIIII", bad_elf, 64 + 40 * 3, 17, 2, 0, 0, 276, 16, 4, 1, 4, 16)
    # [4] .shstrtab (type=3, off=292, sz=28)
    struct.pack_into("<IIIIIIIIII", bad_elf, 64 + 40 * 4, 25, 3, 0, 0, 292, 28, 0, 0, 1, 0)
    # Put unsupported reloc type 99 at offset 268
    struct.pack_into("<II", bad_elf, 268, 0, 99)
    bad_ko = work / "bad_reloc.ko"
    bad_ko.write_bytes(bad_elf)
    _, rerrs = kg.verify_arm32_relocations(bad_ko, "bad_reloc.ko", set())
    assert any("unsupported ARM reloc type 99" in e for e in rerrs), rerrs

    # 4d. [3A P2-6] SHT_NOBITS non-R_ARM_NONE relocation must be rejected fail-closed!
    nobits_elf = bytearray(320)
    nobits_elf[0:4] = b"\x7fELF"
    nobits_elf[4] = 1; nobits_elf[5] = 1; nobits_elf[6] = 1
    struct.pack_into("<HHIIIIIHHHHHH", nobits_elf, 16, 1, 40, 1, 0, 0, 64, 0, 52, 0, 0, 40, 5, 4)
    # [1] .bss (SHT_NOBITS=8, SHF_ALLOC|WRITE=3, off=264, sz=16)
    struct.pack_into("<IIIIIIIIII", nobits_elf, 64 + 40 * 1, 1, 8, 3, 0, 264, 16, 0, 0, 4, 0)
    # [2] .rel.bss (SHT_REL=9, link=3, info=1, off=268, sz=8, entsize=8)
    struct.pack_into("<IIIIIIIIII", nobits_elf, 64 + 40 * 2, 6, 9, 0, 0, 268, 8, 3, 1, 4, 8)
    # [3] .symtab (type=2, link=4, off=276, sz=16, entsize=16)
    struct.pack_into("<IIIIIIIIII", nobits_elf, 64 + 40 * 3, 15, 2, 0, 0, 276, 16, 4, 1, 4, 16)
    # [4] .shstrtab (type=3, off=292, sz=28)
    struct.pack_into("<IIIIIIIIII", nobits_elf, 64 + 40 * 4, 23, 3, 0, 0, 292, 28, 0, 0, 1, 0)
    nobits_elf[292:320] = b"\x00.bss\x00.rel.bss\x00.symtab\x00.shstr\x00"
    # Put R_ARM_ABS32 (type 2, sym 0) targeting .bss
    struct.pack_into("<II", nobits_elf, 268, 0, 2)
    nobits_ko = work / "nobits_reloc.ko"
    nobits_ko.write_bytes(nobits_elf)
    _, nb_errs = kg.verify_arm32_relocations(nobits_ko, "nobits_reloc.ko", set())
    assert any("SHT_NOBITS" in e for e in nb_errs), nb_errs

    # 4e. [3A P2-5] DWARF full member type signature detection (u32 -> s32, fn ptr signature,
    #     multi-level nested anon_stack, and readelf non-zero exit fail-closed)
    dwarf_base = """
  Compilation Unit @ offset 0x0:
 <0><b>: Abbrev Number: 1 (DW_TAG_compile_unit)
 <1><20>: Abbrev Number: 2 (DW_TAG_base_type)
    <21>   DW_AT_byte_size   : 4
    <22>   DW_AT_encoding    : 7\t(unsigned)
    <23>   DW_AT_name        : (indirect string, offset: 0x1): unsigned int
 <1><30>: Abbrev Number: 2 (DW_TAG_base_type)
    <31>   DW_AT_byte_size   : 4
    <32>   DW_AT_encoding    : 5\t(signed)
    <33>   DW_AT_name        : (indirect string, offset: 0x2): int
 <1><40>: Abbrev Number: 3 (DW_TAG_subroutine_type)
    <41>   DW_AT_type        : <0x30>
 <2><45>: Abbrev Number: 4 (DW_TAG_formal_parameter)
    <46>   DW_AT_type        : <0x20>
 <1><50>: Abbrev Number: 5 (DW_TAG_pointer_type)
    <51>   DW_AT_byte_size   : 4
    <52>   DW_AT_type        : <0x40>
 <1><60>: Abbrev Number: 6 (DW_TAG_structure_type)
    <61>   DW_AT_name        : (indirect string, offset: 0x3): demo_abi
    <65>   DW_AT_byte_size   : 12
 <2><66>: Abbrev Number: 7 (DW_TAG_member)
    <67>   DW_AT_name        : (indirect string, offset: 0x4): count
    <6b>   DW_AT_type        : <0x20>
    <6f>   DW_AT_data_member_location: 0
 <2><70>: Abbrev Number: 7 (DW_TAG_member)
    <71>   DW_AT_name        : (indirect string, offset: 0x5): cb
    <75>   DW_AT_type        : <0x50>
    <79>   DW_AT_data_member_location: 4
 <2><80>: Abbrev Number: 8 (DW_TAG_union_type)
    <81>   DW_AT_byte_size   : 4
 <3><82>: Abbrev Number: 9 (DW_TAG_structure_type)
    <83>   DW_AT_byte_size   : 4
 <4><84>: Abbrev Number: 7 (DW_TAG_member)
    <85>   DW_AT_name        : (indirect string, offset: 0x6): deep_val
    <89>   DW_AT_type        : <0x20>
    <8d>   DW_AT_data_member_location: 0
 <3><8e>: Abbrev Number: 7 (DW_TAG_member)
    <8f>   DW_AT_type        : <0x82>
 <2><90>: Abbrev Number: 7 (DW_TAG_member)
    <91>   DW_AT_type        : <0x80>
    <95>   DW_AT_data_member_location: 8
"""
    # Variant 1: same sizeof/offsetof, but count changed from u32 (<0x20>) to s32 (<0x30>)
    dwarf_sign_drift = dwarf_base.replace(
        "<67>   DW_AT_name        : (indirect string, offset: 0x4): count\n    <6b>   DW_AT_type        : <0x20>",
        "<67>   DW_AT_name        : (indirect string, offset: 0x4): count\n    <6b>   DW_AT_type        : <0x30>",
    )
    # Variant 2: same sizeof/offsetof, but fn ptr cb return type changed from int (<0x30>) to void
    dwarf_fn_drift = dwarf_base.replace("    <41>   DW_AT_type        : <0x30>\n", "")
    # Variant 3: nested anon depth-3 member deep_val changed from u32 (<0x20>) to s32 (<0x30>)
    dwarf_anon_drift = dwarf_base.replace(
        "<85>   DW_AT_name        : (indirect string, offset: 0x6): deep_val\n    <89>   DW_AT_type        : <0x20>",
        "<85>   DW_AT_name        : (indirect string, offset: 0x6): deep_val\n    <89>   DW_AT_type        : <0x30>",
    )

    fake_re = work / "fake_readelf.py"
    fake_re.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "from pathlib import Path\n"
        "arg = sys.argv[-1]\n"
        "if arg.endswith('.fail'):\n"
        "    sys.stderr.write('readelf simulated error\\n')\n"
        "    sys.exit(1)\n"
        "if sys.argv[1] == '-SW':\n"
        "    print('  [ 5] __ksymtab PROGBITS 00000000 000000 000008')\n"
        "    print('  [28] .bss NOBITS b0c4ff14 000000 050000')\n"
        "elif sys.argv[1] == '-Ws':\n"
        "    print('  6791: b0c4ff14 0x20000 OBJECT  LOCAL  DEFAULT   28 __log_buf')\n"
        "    print(' 84789: b0ca5944 0x30804 OBJECT  LOCAL  DEFAULT   28 fdbid_tbl')\n"
        "    print(' 90001: b0a43ff0 0x20000 OBJECT  GLOBAL DEFAULT    5 __ksymtab_big_hex_exp')\n"
        "    print(' 90002: 00000000 0x30804 OBJECT  GLOBAL DEFAULT  UND big_hex_undef')\n"
        "else:\n"
        "    sys.stdout.write(Path(arg).read_text())\n",
        encoding="utf-8",
    )
    fake_re.chmod(0o755)
    f_base = work / "d_base.txt"; f_base.write_text(dwarf_base, encoding="utf-8")
    f_sign = work / "d_sign.txt"; f_sign.write_text(dwarf_sign_drift, encoding="utf-8")
    f_fn = work / "d_fn.txt"; f_fn.write_text(dwarf_fn_drift, encoding="utf-8")
    f_anon = work / "d_anon.txt"; f_anon.write_text(dwarf_anon_drift, encoding="utf-8")
    f_fail = work / "d_err.fail"; f_fail.write_text("", encoding="utf-8")

    m_base = kg.extract_dwarf_structs(str(fake_re), [f_base], {"demo_abi"})["demo_abi"]
    m_sign = kg.extract_dwarf_structs(str(fake_re), [f_sign], {"demo_abi"})["demo_abi"]
    m_fn = kg.extract_dwarf_structs(str(fake_re), [f_fn], {"demo_abi"})["demo_abi"]
    m_anon = kg.extract_dwarf_structs(str(fake_re), [f_anon], {"demo_abi"})["demo_abi"]

    assert m_base["byte_size"] == m_sign["byte_size"] == m_fn["byte_size"] == m_anon["byte_size"] == 12
    assert m_base["members"] != m_sign["members"], "Failed to detect u32 -> s32 member type drift!"
    assert m_base["members"] != m_fn["members"], "Failed to detect fn ptr signature drift!"
    assert m_base["members"] != m_anon["members"], "Failed to detect depth-3 nested anon_stack type drift!"
    assert "fn(base(unsigned int,sz=4,enc=7))->base(int,sz=4,enc=5)" in m_base["members"][1]["type"]
    assert "fn(base(unsigned int,sz=4,enc=7))->void" in m_fn["members"][1]["type"]

    # Non-zero readelf exit code must fail closed
    failed_closed = False
    try:
        kg.extract_dwarf_structs(str(fake_re), [f_fail], {"demo_abi"})
    except RuntimeError:
        failed_closed = True
    assert failed_closed, "extract_dwarf_structs did not fail-closed on readelf exit != 0"

    # 4f. [3A P2-6] Hex-sized symbols in readelf -Ws (0x20000 / 0x30804)
    undef, exp_non_gpl, exp_gpl = kg.parse_elf_ksymtab(str(fake_re), f_base)
    assert "big_hex_exp" in exp_non_gpl, exp_non_gpl
    assert "big_hex_undef" in undef, undef

    print("[PASS] 4. test-bt10-kabi-guard.py exit codes, SHT_NOBITS, DWARF type-sig/anon_stack/rc, and hex ksymtab checks")


def test_static_security_and_version_audit():
    # VERSION & extendno
    ver = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert ver == "asus-2026.22", f"Expected VERSION=asus-2026.22, got {ver!r}"
    ext = sp.check_output([sys.executable, str(TOOLS / "bt10-version.py"), "extendno"], text=True).strip()
    assert ext == "39437-sb11410-asus-2026.22", ext

    # lan.c Tier 0 static security audit
    lan = (RC / "lan.c").read_text(encoding="utf-8", errors="replace")
    i0 = lan.index("static int bt10_has_token(")
    i1 = lan.index("void start_lan(void)", i0)
    tier0_lan = lan[i0:i1]
    assert "system(" not in tier0_lan and "popen(" not in tier0_lan, "lan.c Tier 0 must never call system()/popen()"
    assert "O_CLOEXEC | O_NOFOLLOW" in tier0_lan, "lan.c lock must use O_CLOEXEC | O_NOFOLLOW"
    assert "tc qdisc" not in tier0_lan and "qdisc replace" not in tier0_lan, "lan.c must never auto-attach sch_cake"
    assert 'f_write_string("/proc/sys/net/core/default_qdisc", "fq\\n", 0, 0);' in lan
    assert "bt10_init_tier0_net();" in lan

    # bt10_diag.c static audit
    diag = (RC / "bt10_diag.c").read_text(encoding="utf-8", errors="replace")
    assert 'fprintf(out,"SYSTEM kernel=%s arch=%s printk_console=%d default_qdisc=%s\\n",' in diag
    assert 'fprintf(out,"KERNEL_TIER0 kpatch=%s tcp_cc=%s tcp_avail_cc=%s tier0_mods=%s\\n",' in diag
    assert 'strstr(path,"pktfwd")' in diag[diag.index("tier0_read_proc"):diag.index("static void configuration(")]

    # check-bt10-bbr.sh audit
    bbr_sh = (TOOLS / "check-bt10-bbr.sh").read_text(encoding="utf-8")
    assert 'want["CONFIG_TCP_CONG_BBR"] = "y"' in bbr_sh
    assert 'want["CONFIG_DEFAULT_TCP_CONG"] = "\\"bbr\\""' in bbr_sh
    assert '*" bbr3 "*|*" bbr "*' in bbr_sh
    assert '[ "$cc" != bbr3 ] && [ "$cc" != bbr ]' in bbr_sh

    # Manifest inventory audit (150 + 7 + 2 + 2 = 161 patches, 2 Tier 0 sources)
    manifest = json.loads((TOOLS / "bt10-kernel-patches.json").read_text(encoding="utf-8"))
    assert len(manifest["patches"]) == 161
    assert len(manifest["tier0_sources"]) == 2
    assert manifest["sublevel_lock"] == 294
    assert manifest["frozen_ko_count"] == 136
    assert manifest["kpatch_tag"] == "bt10-2026.22-p161"
    for p in manifest["patches"]:
        pf = ROOT / p["patch_file"]
        assert pf.is_file() and hashlib.sha256(pf.read_bytes()).hexdigest() == p["patch_sha256"], p["id"]
    for s in manifest["tier0_sources"]:
        sf = ROOT / s["source_file"]
        assert sf.is_file() and hashlib.sha256(sf.read_bytes()).hexdigest() == s["sha256"], s["id"]
    bundle_lines = [f"{p['id']}:{p['patch_sha256']}" for p in manifest["patches"] if p.get("enabled", True)] + [
        f"{s['id']}:{s['sha256']}" for s in manifest["tier0_sources"]
    ]
    calc_bundle = hashlib.sha256(("\n".join(bundle_lines) + "\n").encode("utf-8")).hexdigest()
    assert manifest["bundle_sha256"] == calc_bundle, (manifest["bundle_sha256"], calc_bundle)
    assert manifest["bundle_sha8"] == calc_bundle[:8]
    print("[PASS] 5. Static security, VERSION, check-bt10-bbr.sh, and 161-patch manifest + bundle_sha256 audit")


def main():
    with tempfile.TemporaryDirectory(prefix="bt10_w2_test_") as td:
        work = Path(td)
        test_c_unit_suites(work)
        test_apply_script_negatives(work)
        test_deterministic_fits_signing(work)
        test_kabi_guard_exit_codes(work)
        test_static_security_and_version_audit()
    print("ALL BT10 asus-2026.22 WAVE 2 TESTS PASSED")


if __name__ == "__main__":
    main()
