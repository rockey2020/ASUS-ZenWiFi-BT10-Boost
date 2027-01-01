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
  6. Stage R2-BE regressions: KABI_PROBE_SHA path-invariance & cache-key/ro-cleanup
     (P2-R2-1/2), --verify-manifest-only tamper detection (P2-R2-2), and patch preamble /
     binary / missing ---/+++ bypass rejection across verify/check/apply paths (P2-R2-3).
  7. Stage R3-BE regressions (Suite 9): pure-LF line splitting (zero splitlines),
     non-LF/control/CR linebreak rejection, and closed-loop hunk-in/hunk-out whitelist
     state machine enforcement across --verify-manifest-only and --check-only (P2-R3-1).
  8. Stage R4-BE regressions (Suite 10): strict non-whitespace patch path headers
     (P2-R4-1), canonical relative path grammar, pure-ASCII [0-9] hunk headers,
     manifest path validation, kernel_dir symlink escape defenses (P2-R4-2), and
     word-boundary CONFIG_TCP_CONG_BBR protection across verify/check/apply modes.
  9. Stage R5-BE regressions (Suite 11): tier0_sources full KABI static invariants,
     EXPORT_SYMBOL dual-check & no-overwrite guard (P2-R5-1), complete kbuild filename
     set (Kbuild*/GNUmakefile/makefile, P2-R5-2), tightened INDEX_HDR_RE 100644|100755,
     repo_root symlink escape checks (including macOS /tmp external manifest compatibility),
     and manifest top-level metadata hardening across verify/check/apply modes.
 10. Stage R6-BE regressions (Suite 12): pure closed-whitelist target admission &
     net/ipv4/*.c tier0 lock (3A P2-R6-1 / 3B P2-R6-2), 3-view no-leading-\\b export /
     ksymtab / paste detection (3A P2-R6-2 / 3B P2-R6-1), closed JSON schema with
     strict Python types, duplicate-key rejection, security switch locks, and zero
     uncaught Traceback / KeyError / TypeError (3A P2-R6-3 / 3B P3-R6-1).
 11. Stage R7-BE regressions (Suite 13 & Suite 7 perf gate): full-tree Linux 4.19.294
     hostprogs .c closure & /vdso/+/tools/ bans (3B P2-R7-2), duplicate diff --git
     rejection (3A P2-R7-2①), root-level kbuild_allowlist_by_patch_id ban (3A P3-R7-1),
     case-insensitive export/ksymtab/kstrtab/kcrctab/crc_symbol/disable_exports,
     digraphs/trigraphs/___?PASTE/generic 2-arg paste macros, C string literal escape
     decoding & concat, per-hunk comment & preprocessor stack conservation, zero-context
     cross-patch split defenses, whole-file before/after export conservation, and
     --verify-manifest-only steady-state < 100 ms performance gate (3D-R7 P1).
 12. Stage R8-BE regressions (Suite 14): ISO C digraph bans (%:, %:%:, <:, :>, <%, %>)
     & HUNK_SECURITY_TRIGGER_RE non-short-circuit coverage (3A P2-R8-1 / 3B P2-R8-1A),
     pure closed ## token-paste ban with exact tcp_bbr3 bbr_param whitelist (3B P2-R8-1B),
     inline asm / custom ELF section / computed #include bans & unknown C string backslash
     escape decoding (3A P2-R8-2 / 3B P2-R8-1D), Kbuild/export.h master control macro
     #define/#undef bans, extended always-false #if literals, whole-file export_pp_signatures
     conservation (3B P2-R8-1C), and 3-mode 0/0/0 PASS on real 161 patches + 2 Tier 0 .c.
 13. Stage R9-BE regressions (Suite 15): ISO C99 §5.1.1.2 Phase 3 multiline block comment
     single-space normalization (3A P2-R9-1), exhaustive full-tree Linux 4.19.294 header
     paste macro closure bare-identifier bans & fast-path completeness (3B P2-R9-1A),
     bare __attribute__/section/___?ADDRESSABLE & section/asm wrapper bans (3A P2-R9-2 /
     3B P2-R9-1D), pure-positive #define/#undef/#pragma/#line closure & whole-file exported
     symbol shadowing guard (3A P2-R9-3 / P2-R9-4 / 3B P2-R9-1B), unconditional #include_next
     ban + strict canonical relative .h header lock + direct-export .h ban (3A P2-R9-5 /
     3B P2-R9-1C), and 3-mode 0/0/0 PASS on real 161 patches + 2 Tier 0 .c.
 14. Stage R10-BE regressions (Suite 16): ISO C99 §5.1.1.2 Phase 2 single-pass backslash
     continuation splicing & '//' trailing-backslash ban (3B P2-R10-1B), pure-positive
     closed '#' directive whitelist rejecting #import/#ident/#sccs/#assert/null/#linemarker
     (3A P2-R10-1 / 3B P2-R10-1C), three-layer orthogonal closure for #define string/hash
     bans + full-tree Linux 4.19.294 + bcmkernel asm/section/rename wrapper macro closure
     with 100% fast-path & trigger sync + #include <asm/...> false-positive fix & forbidden
     asm/kbuild headers (3A P2-R10-2 & Obs #2 / 3B P2-R10-1A), static+dynamic conditional
     EXPORT_SYMBOL* guard macro closure & exact full-line ip_set_dereference_nfnl lock
     (3A P2-R10-3 & Obs #1), allowlisted Makefile/Kbuild flag/shell/hostprogs bans, and
     code_only pure-ASCII/no-$/no-UCN guards (3-mode 0/0/0 positive + real 161+2 PASS).
 15. Stage R11-BE regressions (Suite 17): Five-channel 100% pure-positive closed whitelists
     closing 3A-R11 (P2-R11-1..3 + 4 observations) and 3B-R11 (P2-R11-1 A/B/C):
     (1) GCC libcpp Phase-3 aligned unclosed single/double quote & comment 4-tuple closure,
         tier0_sources[] unconditional CR/CRLF ban, and fast-path comment-stripped string
         concatenation;
     (2) Pure-positive allowlisted Makefile/Kbuild line-by-line whitelist locked to
         tier0_sources[] (zero deletions, zero continuations, zero Make funcs/recipes);
     (3) Pure-positive allowlisted Kconfig declarative whitelist (zero deletions, zero $,
         zero backticks/continuations/assignments/source/option);
     (4) Pure-positive exact (file, #define) whitelist (24 frozen definitions + BT10_SAMPLE/
         TEST/POS/ANCHOR/SAFE_* decimal uint test namespace) + full-tree stringifier /
         Per-CPU / csdb / BUG / WFE / SEV / __LL_SC_EXPORT bare-word closure;
     (5) Pure-positive closed #include <...> whitelist (14 verified headers).
 16. Stage R12-BE final boundary closure regressions (Suite 18):
     (1) Allowlisted Makefile zero-Tab / zero-$ / zero-backtick / zero-backslash comments,
         non-zero leading/trailing context hunks, and tier0_sources[] directory lock (3A P2-R12-1);
     (2) Allowlisted Kconfig top-level block boundary lock + <HELP> closure + default n|m only +
         whole-file verbatim symbol-block conservation (3A P2-R12-2 & 3B P2-R12-2/3);
     (3) Existing multi-line inline asm(...) whole-file freeze + hunk-level unclosed asm(...) edit
         ban + C string literal GAS directive & '\()' ban (3B P2-R12-1);
     (4) Pre-existing #include deletion ban + single/dual-hunk & whole-file #include conditional
         stack conservation (3B-Sweep1 P2-R12-2);
     (5) Full-tree 45,531 .c+.h multi-hop macro closure (7 BT10 .c local export generators +
         cross-arch ARM64 asm wrappers + COMPAT_SYSCALL_DEFINE0) with 100% 3-channel sync +
         dynamic whole-file unknown local export generator conservation (3A P2-R12-3, Obs-R12-1,
         3B-Sweep2 P2-R12-3).
 17. Stage R13-BE final zero-freedom closure regressions (Suite 19):
     (1) net/ipv4/Kconfig tristate-only (bool banned), '#' comments never splitting/closing
         active blocks, choice..endchoice 100% verbatim freeze, and pre/post penetration hunk
         boundary lock (3A P2-R13-1 & 3B P2-R13-1);
     (2) Full-tree 45,531 .c+.h token-paste (##) + #param stringification macro closure
         (FSE_CAT, FSE_FUNCTION_NAME, FSE_TYPE_NAME, XCAT, BITSFUNC*, _FUNC, __FUNC,
         P4_ESCR_EMASK_BIT, _CONST64_, __MPN, asm_inline) with 100% 3-channel sync + expanded
         dynamic whole-file local ##/#/asm/section/banned-ident macro conservation (3A P2-R13-2);
     (3) Iterative C/GAS octal/hex string escape decoding + /*...*/ stripping + universal GAS
         .directive & macro-param (\s/\()/\@) bans + --verify-manifest-only inline-asm template
         context lock + ASM_QUAL_OPEN __volatile/__inline + pp_stack-bound asm(...) conservation
         (3A P2-R13-3, Obs-R13-1 & 3B P2-R13-2).
 18. Stage R14-BE full-tree 1..inf hop macro call-graph fixed-point closure (Suite 20):
     (1) 3A P2-R14-1: _compiletime_assert (include/linux/compiler.h:405) EXPORT_SYMBOL_GPL &
         __asm__ synthesis dual-payload x dual-carrier x 3-mode (12/12 controlled rejections);
     (2) 3A P2-R14-2: all 20 .h section/initcall/percpu/driver-registration wrapper macros
         (8 omap_*_initcall + 10 DEFINE_PER_CPU/SRCU/rwsem/torture + board_staging +
         FBTFT_REGISTER_DRIVER) x dual-carrier x 3-mode controlled rejections;
     (3) Full-tree 45,531 .c+.h + included non-.h coupled 4-channel (a/b/c/d) fixed-point
         closure (delta == 0; +485 new synced bare words -> 2,206 total) including _Pragma
         (__diag*) wrappers, __app__/__app, CONFIGFS_ATTR*, BUILD_SALT, CLK/IRQCHIP/TIMER/
         CLOCKSOURCE/EARLYCON/RESERVEDMEM OF_DECLARE, module_phy_driver, module_usb_serial_driver,
         DECLARE_BUILTIN_FIRMWARE*, early_param/core_param/MODULE_ALIAS*, FTRACE_ENTRY_PACKED,
         DEFINE_*_DEFERRED_EVENT, SYM_FUNC_START, __put_user_nocheck_8, UNWIND_HINT, BLOCK,
         ia64_ldf8..stfs with 100% 5-channel sync & fast-path non-short-circuit assertions;
     (4) Positive anchors: compiletime_assert(1, "ok") / BUILD_BUG_ON(0) + real 161+2 3-mode PASS.
"""

import copy
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import statistics
import struct
import subprocess as sp
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
RC = ROOT / "asuswrt/release/src/router/rc"
KROT_PEM = ROOT / "asuswrt/release/src-rt-5.04behnd.4916/targets/keys/demo/GEN3/Krot-fld.pem"


def build_closed_schema_manifest(
    base_manifest: dict,
    patch_entries: list,
    tier0_entries: list,
    kpatch_tag: str = "bt10-test",
    bundle_sha256_override: str = None,
    mutator=None,
) -> dict:
    """Construct a schema-complete synthetic manifest matching tools/bt10-kernel-patches.json."""
    norm_patches = []
    group_map = {
        "tier1-lts": "tier1_lts",
        "tier1-post419": "tier1_post419",
        "tier1-fq": "tier1_fq",
        "tier0-cc": "tier0_cc",
    }
    counts = {
        "tier1_lts": 0,
        "tier1_post419": 0,
        "tier1_fq": 0,
        "tier0_cc": 0,
        "total_patches": len(patch_entries),
        "tier0_sources": len(tier0_entries),
        "unique_cves": 0,
    }
    unique_cves = set()
    present_patch_ids = set()

    for idx, raw_p in enumerate(patch_entries):
        if type(raw_p) is not dict:
            norm_patches.append(raw_p)
            continue
        p = copy.deepcopy(raw_p)
        pid = p.get("id")
        if type(pid) is str and pid:
            present_patch_ids.add(pid)
        grp = p.get("group", "tier1-lts")
        p.setdefault("apply_mode", "CLEAN")
        p.setdefault("cves", [])
        p.setdefault("cvss", None)
        p.setdefault("subject", f"synthetic patch {pid or idx}")
        p.setdefault("subsystem", "net/ipv4")
        if grp == "tier1-lts":
            p.setdefault("stable_sha", "a" * 40)
            p.setdefault("stable_version", "4.19.295")
        else:
            p.setdefault("upstream_sha", "b" * 40)
        if grp in group_map:
            counts[group_map[grp]] += 1
        if type(p.get("cves")) is list:
            for cve in p["cves"]:
                if type(cve) is str:
                    unique_cves.add(cve)
        norm_patches.append(p)
    counts["unique_cves"] = len(unique_cves)

    norm_tier0 = []
    for idx, raw_s in enumerate(tier0_entries):
        if type(raw_s) is not dict:
            norm_tier0.append(raw_s)
            continue
        s = copy.deepcopy(raw_s)
        sid = s.get("id")
        slug = re.sub(r"[^A-Za-z0-9_]", "_", str(sid if sid is not None else f"t0_{idx}"))
        s.setdefault("name", f"mod_{slug.lower()}")
        s.setdefault("upstream_ref", "synthetic/tier0 v1.0")
        s.setdefault("kconfig", f"CONFIG_TCP_CONG_{slug.upper()}")
        norm_tier0.append(s)

    inv = copy.deepcopy(base_manifest["invariants"])
    inv["header_allowlist_by_patch_id"] = {
        k: v for k, v in inv["header_allowlist_by_patch_id"].items() if k in present_patch_ids
    }
    inv["kbuild_allowlist_by_patch_id"] = {
        k: v for k, v in inv["kbuild_allowlist_by_patch_id"].items() if k in present_patch_ids
    }

    blines = [
        f"{p.get('id')}:{p.get('patch_sha256')}"
        for p in norm_patches
        if type(p) is dict and p.get("enabled", True) is True
    ] + [
        f"{s.get('id')}:{s.get('sha256')}"
        for s in norm_tier0
        if type(s) is dict
    ]
    bsha = (
        bundle_sha256_override
        if bundle_sha256_override is not None
        else hashlib.sha256(("\n".join(blines) + "\n").encode("utf-8")).hexdigest()
    )

    m = {
        "schema_version": 1,
        "target_firmware": "asus-2026.22",
        "base_kernel": "4.19.294",
        "sublevel_lock": 294,
        "frozen_ko_count": 136,
        "kpatch_tag": kpatch_tag,
        "bundle_sha256": bsha,
        "bundle_sha8": bsha[:8],
        "counts": counts,
        "invariants": inv,
        "tier0_sources": norm_tier0,
        "patches": norm_patches,
    }
    if mutator is not None:
        mutator(m)
    return m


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
        m = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[
                {
                    "id": patch_id,
                    "group": "tier1-lts",
                    "patch_file": f"patches/{label}.patch",
                    "patch_sha256": psha,
                    "files": files_list,
                    "enabled": True,
                }
            ],
            tier0_entries=[
                {
                    "id": "S-1",
                    "source_file": "src/tier0_demo.c",
                    "dest_relpath": "net/ipv4/tier0_demo.c",
                    "module_ko": "kernel/net/ipv4/tier0_demo.ko",
                    "sha256": effective_src_sha,
                }
            ],
            kpatch_tag="bt10-test",
            bundle_sha256_override=("a" * 64) if tamper_bundle_sha else None,
        )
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
    m = re.fullmatch(r"asus-(\d{4})\.(\d+)", ver)
    assert m and (int(m.group(1)), int(m.group(2))) >= (2026, 22), f"Expected VERSION >= asus-2026.22, got {ver!r}"
    ext = sp.check_output([sys.executable, str(TOOLS / "bt10-version.py"), "extendno"], text=True).strip()
    assert ext == f"39437-sb11413-{ver}", ext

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


def test_r2_kabi_probe_sha_and_build_script(work: Path):
    """P2-R2-1 + P2-R2-2: Verify bt10-fast-build.sh KABI_PROBE_SHA path invariance,
    cache-key inputs (MANIFEST_SHA/BASELINE_SHA/TC_SHA), unconditional --verify-manifest-only
    before cache hit, and :ro-safe stale /cache/kabi-baseline cleanup."""
    script_text = (TOOLS / "bt10-fast-build.sh").read_text(encoding="utf-8")

    # Extract real write_kabi_probe_src() and KABI_PROBE_SHA assignment from bt10-fast-build.sh
    fn_m = re.search(r"(write_kabi_probe_src\(\) \{.*?\n\}\n)", script_text, re.S)
    assert fn_m, "Missing write_kabi_probe_src() in tools/bt10-fast-build.sh"
    sha_m = re.search(r"^(KABI_PROBE_SHA=.*)$", script_text, re.M)
    assert sha_m, "Missing KABI_PROBE_SHA assignment in tools/bt10-fast-build.sh"
    sha_line = sha_m.group(1)
    assert '(cd "$BUILD_TMP/.kabi_probe_sig" && sha256sum Kbuild kabi_probe.c)' in sha_line, sha_line
    assert 'sha256sum "$BUILD_TMP/' not in script_text, "Absolute $BUILD_TMP path still hashed in bt10-fast-build.sh"

    # Provide portable sha256sum shim only if host lacks sha256sum
    env = os.environ.copy()
    if not shutil.which("sha256sum"):
        shim_dir = work / "bin_shim"
        shim_dir.mkdir(exist_ok=True)
        shim = shim_dir / "sha256sum"
        shim.write_text("#!/bin/sh\nexec shasum -a 256 \"$@\"\n", encoding="utf-8")
        shim.chmod(0o755)
        env["PATH"] = f"{shim_dir}:{env.get('PATH', '')}"

    dir_a = Path(tempfile.mkdtemp(prefix="bt10-build-a-", dir=str(work)))
    dir_b = Path(tempfile.mkdtemp(prefix="bt10-build-b-", dir=str(work)))

    def compute_kabi_probe_sha(build_tmp: Path, mutate_probe: bool = False) -> str:
        mutate_cmd = 'printf "\\n/* 1B */\\n" >> "$BUILD_TMP/.kabi_probe_sig/kabi_probe.c"\n' if mutate_probe else ""
        bash_prog = (
            "set -euo pipefail\n"
            f"BUILD_TMP={str(build_tmp)!r}\n"
            + fn_m.group(1)
            + 'write_kabi_probe_src "$BUILD_TMP/.kabi_probe_sig"\n'
            + mutate_cmd
            + sha_line + "\n"
            + 'printf "%s\\n" "$KABI_PROBE_SHA"\n'
        )
        res = sp.run(["bash", "-c", bash_prog], check=True, capture_output=True, text=True, env=env)
        return res.stdout.strip()

    sha_a = compute_kabi_probe_sha(dir_a, mutate_probe=False)
    sha_b = compute_kabi_probe_sha(dir_b, mutate_probe=False)
    sha_mut = compute_kabi_probe_sha(dir_b, mutate_probe=True)
    assert re.fullmatch(r"[0-9a-f]{64}", sha_a), f"Invalid KABI_PROBE_SHA: {sha_a!r}"
    assert sha_a == sha_b, f"KABI_PROBE_SHA varied across random BUILD_TMP dirs: {sha_a} != {sha_b}"
    assert sha_mut != sha_a, "KABI_PROBE_SHA failed to change after 1-byte mutation to kabi_probe.c"

    # Assert P2-R2-2 structural invariants in bt10-fast-build.sh
    idx_verify = script_text.index("--verify-manifest-only")
    idx_cache_check = script_text.index('.kernel-build.key 2>/dev/null')
    assert idx_verify < idx_cache_check, "--verify-manifest-only must run BEFORE kernel cache hit check"

    kabi_sub_m = re.search(r"^KABI_SUBDIR=(.*)$", script_text, re.M)
    kabi_obj_m = re.search(r"^KABI_BASE_OBJ=(.*)$", script_text, re.M)
    kern_key_m = re.search(r"^KERNEL_CACHE_KEY=(.*)$", script_text, re.M)
    assert kabi_obj_m and kern_key_m
    kabi_expr = kabi_obj_m.group(1) + (" " + kabi_sub_m.group(1) if kabi_sub_m else "")
    for label, expr in (("KABI_BASE_OBJ", kabi_expr), ("KERNEL_CACHE_KEY", kern_key_m.group(1))):
        for tok in ("MANIFEST_SHA", "BASELINE_SHA:0:16", "TC_SHA:0:12", "KABI_PROBE_SHA:0:16"):
            assert tok in expr, f"{label} missing {tok}: {expr}"

    # Verify stale /cache/kabi-baseline cleanup runs ONLY when CACHE_WRITABLE=1 and is safe under :ro
    cleanup_m = re.search(
        r'(if \[\[ "\$CACHE_WRITABLE" -eq 1 && -d "\$KABI_BASE_CACHE" \]\]; then.*?^fi\n)',
        script_text,
        re.M | re.S,
    )
    assert cleanup_m, "Missing CACHE_WRITABLE-gated stale KABI_BASE_CACHE cleanup in bt10-fast-build.sh"
    cleanup_block = cleanup_m.group(1)

    # Test cleanup snippet in writable mode (removes stale dirs, keeps active dir)
    kabi_rw = work / "kabi_cache_rw"
    active_dir = kabi_rw / "active_key_dir"
    stale_1 = kabi_rw / "stale_dir_1"
    stale_2 = kabi_rw / "stale_dir_2"
    for d in (active_dir, stale_1, stale_2):
        d.mkdir(parents=True)
        (d / "kabi_baseline.o").write_bytes(b"obj")
    sp.run(
        [
            "bash", "-c",
            "set -euo pipefail\n"
            "CACHE_WRITABLE=1\n"
            f"KABI_BASE_CACHE={str(kabi_rw)!r}\n"
            f"KABI_BASE_OBJ={str(active_dir / 'kabi_baseline.o')!r}\n"
            + cleanup_block,
        ],
        check=True,
    )
    assert active_dir.is_dir() and (active_dir / "kabi_baseline.o").is_file()
    assert not stale_1.exists() and not stale_2.exists()

    # Test cleanup snippet in :ro mode (0 writes/deletes on read-only dir, exit 0)
    kabi_ro = work / "kabi_cache_ro"
    ro_active = kabi_ro / "active_key_dir"
    ro_stale = kabi_ro / "stale_dir_1"
    ro_active.mkdir(parents=True)
    ro_stale.mkdir(parents=True)
    kabi_ro.chmod(0o555)
    try:
        sp.run(
            [
                "bash", "-c",
                "set -euo pipefail\n"
                "CACHE_WRITABLE=0\n"
                f"KABI_BASE_CACHE={str(kabi_ro)!r}\n"
                f"KABI_BASE_OBJ={str(ro_active / 'kabi_baseline.o')!r}\n"
                + cleanup_block,
            ],
            check=True,
        )
        assert ro_active.is_dir() and ro_stale.is_dir()
    finally:
        kabi_ro.chmod(0o755)

    # Assert bash 3.2 set -u safety for empty DOCKER_EXTRA_ARGS / extra_rsync arrays
    assert '"${DOCKER_EXTRA_ARGS[@]}"' not in script_text.replace('${DOCKER_EXTRA_ARGS[@]+"${DOCKER_EXTRA_ARGS[@]}"}', "")
    assert '"${extra_rsync[@]}"' not in script_text.replace('${extra_rsync[@]+"${extra_rsync[@]}"}', "")
    sp.run(
        [
            "bash", "-c",
            "set -euo pipefail\n"
            "DOCKER_EXTRA_ARGS=()\n"
            "extra_rsync=()\n"
            'ARR=(docker run ${DOCKER_EXTRA_ARGS[@]+"${DOCKER_EXTRA_ARGS[@]}"} ${extra_rsync[@]+"${extra_rsync[@]}"} img)\n'
            '[[ "${#ARR[@]}" -eq 3 ]]\n'
            'DOCKER_EXTRA_ARGS=(-v "/tmp/a b:/audit" -e "X=1")\n'
            'ARR2=(docker ${DOCKER_EXTRA_ARGS[@]+"${DOCKER_EXTRA_ARGS[@]}"} img)\n'
            '[[ "${#ARR2[@]}" -eq 6 && "${ARR2[2]}" == "/tmp/a b:/audit" ]]\n',
        ],
        check=True,
    )

    print(
        f"[PASS] 6. P2-R2-1/2 KABI_PROBE_SHA path-invariance ({sha_a[:12]}), 1B mutation, "
        "cache-key inputs, pre-cache --verify-manifest-only, :ro-safe stale cleanup, and bash 3.2 empty-array safety"
    )


def test_r2_verify_manifest_only(work: Path):
    """P2-R2-2: Verify --verify-manifest-only returns 0 on clean repo and fails closed
    on 1-byte tamper of any .patch or tcp_bbr3.c without bundle_sha256 update."""
    applier = TOOLS / "apply-bt10-kernel-patches.py"
    real_manifest = TOOLS / "bt10-kernel-patches.json"

    # 7a. Clean real repo (no --repo-root, no --kernel-dir): 1 warmup + 5 steady-state perf runs
    perf_cmd = [
        sys.executable,
        str(applier),
        "--manifest",
        str(real_manifest),
        "--verify-manifest-only",
    ]
    res = sp.run(perf_cmd, capture_output=True, text=True)
    assert res.returncode == 0, f"--verify-manifest-only failed on clean repo: {res.stderr}"
    summary = json.loads(res.stdout)
    assert summary["status"] == "PASS"
    assert summary["mode"] == "verify-manifest-only"
    assert summary["total_patches"] == 161
    assert summary["tier0_sources_verified"] == 2
    assert summary["invariants_passed"] is True

    steady_ms = []
    for _ in range(5):
        t0 = time.monotonic()
        r_perf = sp.run(perf_cmd, capture_output=True, text=True)
        dt_ms = (time.monotonic() - t0) * 1000.0
        assert r_perf.returncode == 0, f"--verify-manifest-only steady run failed: {r_perf.stderr}"
        steady_ms.append(dt_ms)
    median_ms = statistics.median(steady_ms)
    assert median_ms < 100.0, (
        f"--verify-manifest-only steady-state median {median_ms:.1f} ms >= 100.0 ms "
        f"(runs={[round(x, 1) for x in steady_ms]})"
    )

    # 7b. Isolated temporary copy of manifest + patches/kernel-4.19
    iso = work / "iso_manifest_repo"
    (iso / "tools").mkdir(parents=True)
    shutil.copy2(real_manifest, iso / "tools/bt10-kernel-patches.json")
    shutil.copytree(ROOT / "patches/kernel-4.19", iso / "patches/kernel-4.19")
    iso_manifest = iso / "tools/bt10-kernel-patches.json"

    r_ok = sp.run(
        [sys.executable, str(applier), "--manifest", str(iso_manifest), "--verify-manifest-only"],
        capture_output=True,
        text=True,
    )
    assert r_ok.returncode == 0, f"Isolated clean copy failed: {r_ok.stderr}"

    # 7c. Tamper 1 byte in a .patch file without updating JSON/bundle_sha256
    mdata = json.loads(iso_manifest.read_text(encoding="utf-8"))
    p0_path = iso / mdata["patches"][0]["patch_file"]
    p0_orig = p0_path.read_bytes()
    p0_path.write_bytes(p0_orig + b" ")
    r_p_tamper = sp.run(
        [sys.executable, str(applier), "--manifest", str(iso_manifest), "--verify-manifest-only"],
        capture_output=True,
        text=True,
    )
    assert r_p_tamper.returncode != 0, "1-byte .patch tamper was NOT rejected!"
    assert "SHA-256 mismatch" in r_p_tamper.stderr, r_p_tamper.stderr
    p0_path.write_bytes(p0_orig)

    # 7d. Tamper 1 byte in patches/kernel-4.19/src/tcp_bbr3.c without updating JSON/bundle_sha256
    bbr3_path = iso / "patches/kernel-4.19/src/tcp_bbr3.c"
    bbr3_orig = bbr3_path.read_bytes()
    bbr3_path.write_bytes(bbr3_orig + b"\n")
    r_s_tamper = sp.run(
        [sys.executable, str(applier), "--manifest", str(iso_manifest), "--verify-manifest-only"],
        capture_output=True,
        text=True,
    )
    assert r_s_tamper.returncode != 0, "1-byte tcp_bbr3.c tamper was NOT rejected!"
    assert "SHA-256 mismatch" in r_s_tamper.stderr, r_s_tamper.stderr

    # 7e. Even if individual sha256 is updated in JSON, stale bundle_sha256 must fail closed
    mdata_stale = json.loads(iso_manifest.read_text(encoding="utf-8"))
    mdata_stale["tier0_sources"][0]["sha256"] = hashlib.sha256(bbr3_path.read_bytes()).hexdigest()
    iso_manifest.write_text(json.dumps(mdata_stale), encoding="utf-8")
    r_b_tamper = sp.run(
        [sys.executable, str(applier), "--manifest", str(iso_manifest), "--verify-manifest-only"],
        capture_output=True,
        text=True,
    )
    assert r_b_tamper.returncode != 0, "Stale bundle_sha256 after source update was NOT rejected!"
    assert "bundle_sha256 mismatch" in r_b_tamper.stderr, r_b_tamper.stderr

    print(
        f"[PASS] 7. P2-R2-2 + 3D-R7 --verify-manifest-only clean PASS "
        f"(steady-state median={median_ms:.1f} ms < 100.0 ms, runs={[round(x, 1) for x in steady_ms]}) + "
        "1B .patch / 1B tcp_bbr3.c / stale bundle_sha256 fail-closed rejections"
    )


def test_r2_patch_applier_bypass_defenses(work: Path):
    """P2-R2-3: Verify preamble bare unified diff, GIT binary patch / Binary files,
    and missing ---/+++ diff --git sections (middle + EOF) are rejected across
    --verify-manifest-only, --check-only, and full apply paths, plus direct
    run_git_apply() byte-slice defense-in-depth with UTF-8 preambles."""
    applier_path = TOOLS / "apply-bt10-kernel-patches.py"
    base_manifest = json.loads((TOOLS / "bt10-kernel-patches.json").read_text(encoding="utf-8"))

    spec = importlib.util.spec_from_file_location("bt10_applier", str(applier_path))
    applier_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(applier_mod)

    repo = work / "r2_p2_3_repo"
    (repo / "patches").mkdir(parents=True)
    (repo / "src").mkdir(parents=True)
    src_file = repo / "src/tier0_demo.c"
    src_file.write_text("/* demo */\n", encoding="utf-8")
    src_sha = hashlib.sha256(src_file.read_bytes()).hexdigest()

    skbuff_orig = "struct sk_buff { int a; };\n"
    demo_orig = "int demo(void)\n{\n\treturn 0;\n}\n"
    demo2_orig = "int demo2(void)\n{\n\treturn 2;\n}\n"

    def make_fake_kdir(tag: str) -> Path:
        kd = work / f"r2_kdir_{tag}"
        (kd / "net/ipv4").mkdir(parents=True)
        (kd / "include/linux").mkdir(parents=True)
        (kd / "Makefile").write_text(
            "# SPDX-License-Identifier: GPL-2.0\nVERSION = 4\nPATCHLEVEL = 19\nSUBLEVEL = 294\nEXTRAVERSION =\n",
            encoding="utf-8",
        )
        (kd / "include/linux/skbuff.h").write_text(skbuff_orig, encoding="utf-8")
        (kd / "net/ipv4/demo.c").write_text(demo_orig, encoding="utf-8")
        (kd / "net/ipv4/demo2.c").write_text(demo2_orig, encoding="utf-8")
        return kd

    valid_demo_diff = (
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "--- a/net/ipv4/demo.c\n+++ b/net/ipv4/demo.c\n"
        "@@ -1,4 +1,4 @@\n int demo(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n"
    )

    def assert_all_modes_rejected(label: str, patch_bytes: bytes, files_list, err_substr: str):
        pfile = repo / "patches" / f"{label}.patch"
        pfile.write_bytes(patch_bytes)
        psha = hashlib.sha256(patch_bytes).hexdigest()
        m = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[
                {
                    "id": f"T1-{label}",
                    "group": "tier1-lts",
                    "patch_file": f"patches/{label}.patch",
                    "patch_sha256": psha,
                    "files": files_list,
                    "enabled": True,
                }
            ],
            tier0_entries=[
                {
                    "id": "S-1",
                    "source_file": "src/tier0_demo.c",
                    "dest_relpath": "net/ipv4/tier0_demo.c",
                    "module_ko": "kernel/net/ipv4/tier0_demo.ko",
                    "sha256": src_sha,
                }
            ],
            kpatch_tag="bt10-r2-test",
        )
        mpath = repo / f"manifest_{label}.json"
        mpath.write_text(json.dumps(m), encoding="utf-8")

        # 1) --verify-manifest-only
        r_v = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--manifest", str(mpath), "--verify-manifest-only"],
            capture_output=True, text=True,
        )
        assert r_v.returncode != 0 and err_substr in r_v.stderr, f"[{label}] verify-manifest-only: rc={r_v.returncode} err={r_v.stderr}"

        # 2) --check-only
        kd = make_fake_kdir(label)
        r_c = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--kernel-dir", str(kd), "--manifest", str(mpath), "--check-only"],
            capture_output=True, text=True,
        )
        assert r_c.returncode != 0 and err_substr in r_c.stderr, f"[{label}] check-only: rc={r_c.returncode} err={r_c.stderr}"

        # 3) full apply mode (must also reject before touching any kernel file)
        r_a = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--kernel-dir", str(kd), "--manifest", str(mpath)],
            capture_output=True, text=True,
        )
        assert r_a.returncode != 0 and err_substr in r_a.stderr, f"[{label}] apply: rc={r_a.returncode} err={r_a.stderr}"
        assert (kd / "include/linux/skbuff.h").read_text(encoding="utf-8") == skbuff_orig
        assert (kd / "net/ipv4/demo.c").read_text(encoding="utf-8") == demo_orig

    # (1) Preamble bare unified diff targeting forbidden include/linux/skbuff.h (LF and CRLF)
    preamble_skbuff = (
        "From: evil@example.com\n"
        "--- a/include/linux/skbuff.h\n"
        "+++ b/include/linux/skbuff.h\n"
        "@@ -1 +1 @@\n"
        "-struct sk_buff { int a; };\n"
        "+struct sk_buff { int a; int evil; };\n"
        + valid_demo_diff
    )
    assert_all_modes_rejected("preamble_skbuff_lf", preamble_skbuff.encode("utf-8"), ["net/ipv4/demo.c"], "preamble")
    assert_all_modes_rejected(
        "preamble_skbuff_crlf",
        preamble_skbuff.replace("\n", "\r\n").encode("utf-8"),
        ["net/ipv4/demo.c"],
        "preamble",
    )

    # (1b) Preamble bare unified diff smuggling +EXPORT_SYMBOL into demo.c
    preamble_export = (
        "--- a/net/ipv4/demo.c\n"
        "+++ b/net/ipv4/demo.c\n"
        "@@ -2,3 +2,4 @@\n"
        " {\n \treturn 0;\n }\n+EXPORT_SYMBOL(demo);\n"
        + valid_demo_diff
    )
    assert_all_modes_rejected("preamble_export", preamble_export.encode("utf-8"), ["net/ipv4/demo.c"], "preamble")

    # (1c) Direct run_git_apply() byte-slice defense-in-depth with multibyte UTF-8 preamble
    kd_direct = make_fake_kdir("direct_slice")
    utf8_preamble_attack = (
        "Author: Jos\u00e9 \u2014 \u6e2c\u8a66\n"
        "--- a/include/linux/skbuff.h\n"
        "+++ b/include/linux/skbuff.h\n"
        "@@ -1 +1 @@\n"
        "-struct sk_buff { int a; };\n"
        "+struct sk_buff { int a; int evil; };\n"
        + valid_demo_diff
    ).encode("utf-8")
    ok_d, err_d = applier_mod.run_git_apply(kd_direct, utf8_preamble_attack, check_only=False)
    assert ok_d, f"Direct sliced run_git_apply should apply only post-diff--git hunk: {err_d}"
    assert (kd_direct / "include/linux/skbuff.h").read_text(encoding="utf-8") == skbuff_orig, \
        "run_git_apply leaked preamble diff into skbuff.h!"
    assert "return 1;" in (kd_direct / "net/ipv4/demo.c").read_text(encoding="utf-8")

    # (2) GIT binary patch & Binary files (LF + CRLF + preamble)
    git_bin_patch = (
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "index 1111111..2222222 100644\n"
        "GIT binary patch\n"
        "literal 0\n"
        "HcmV?d00001\n"
    )
    assert_all_modes_rejected("git_binary_lf", git_bin_patch.encode("utf-8"), ["net/ipv4/demo.c"], "binary patch forbidden")
    assert_all_modes_rejected(
        "git_binary_crlf",
        git_bin_patch.replace("\n", "\r\n").encode("utf-8"),
        ["net/ipv4/demo.c"],
        "binary patch forbidden",
    )
    bin_files_patch = (
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "Binary files a/net/ipv4/demo.c and b/net/ipv4/demo.c differ\n"
    )
    assert_all_modes_rejected("binary_files", bin_files_patch.encode("utf-8"), ["net/ipv4/demo.c"], "binary patch forbidden")
    preamble_bin = "GIT binary patch\r\nIndex: net/ipv4/demo.c\r\n" + valid_demo_diff
    assert_all_modes_rejected("preamble_binary_index", preamble_bin.encode("utf-8"), ["net/ipv4/demo.c"], "preamble")

    # (3) Missing ---/+++ in diff --git sections (middle section + EOF section + half-missing)
    missing_mid = (
        "diff --git a/net/ipv4/demo2.c b/net/ipv4/demo2.c\n"
        "old mode 100644\nnew mode 100755\n"
        + valid_demo_diff
    )
    assert_all_modes_rejected(
        "missing_hdr_middle",
        missing_mid.encode("utf-8"),
        ["net/ipv4/demo2.c", "net/ipv4/demo.c"],
        "missing required '---'/'+++' headers",
    )
    missing_eof = (
        valid_demo_diff
        + "diff --git a/net/ipv4/demo2.c b/net/ipv4/demo2.c\n"
        "old mode 100644\nnew mode 100755\n"
    )
    assert_all_modes_rejected(
        "missing_hdr_eof",
        missing_eof.encode("utf-8"),
        ["net/ipv4/demo.c", "net/ipv4/demo2.c"],
        "missing required '---'/'+++' headers at EOF",
    )
    missing_plus_eof = (
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "--- a/net/ipv4/demo.c\n"
    )
    assert_all_modes_rejected(
        "missing_plus_eof",
        missing_plus_eof.encode("utf-8"),
        ["net/ipv4/demo.c"],
        "missing required '---'/'+++' headers at EOF",
    )

    print(
        "[PASS] 8. P2-R2-3 bypass defenses: preamble bare diff (LF/CRLF/EXPORT_SYMBOL/UTF-8 byte-slice), "
        "GIT binary patch / Binary files, and missing ---/+++ (middle + EOF) all 100% blocked"
    )


def test_r3_patch_applier_lf_and_whitelist(work: Path):
    """P2-R3-1 (Suite 9): Verify pure-LF splitting (zero splitlines), non-LF/control/CR
    character bans, and strict closed-loop hunk-in/hunk-out whitelist state machine
    across both --verify-manifest-only and --check-only modes."""
    applier_path = TOOLS / "apply-bt10-kernel-patches.py"
    applier_src = applier_path.read_text(encoding="utf-8")
    assert "splitlines" not in applier_src, "splitlines() must not appear anywhere in apply-bt10-kernel-patches.py"

    base_manifest = json.loads((TOOLS / "bt10-kernel-patches.json").read_text(encoding="utf-8"))

    repo = work / "r3_p2_1_repo"
    (repo / "patches").mkdir(parents=True)
    (repo / "src").mkdir(parents=True)
    src_file = repo / "src/tier0_demo.c"
    src_file.write_text("/* demo */\n", encoding="utf-8")
    src_sha = hashlib.sha256(src_file.read_bytes()).hexdigest()

    demo_orig = "int demo(void)\n{\n\treturn 0;\n}\n"
    demo2_orig = "int demo2(void)\n{\n\treturn 2;\n}\n"
    demo_nonl_orig = (
        "int demo_nonl_a(void) { return 0; }\n"
        "int demo_nonl(void) { return 0; }\n"
        "int demo_nonl_tail(void) { return 0; }"
    )
    ipv4_mk_orig = (
        "obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
        "obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n"
    )
    ipv4_kc_orig = (
        "config TCP_CONG_BBR\n"
        "\ttristate \"BBR TCP\"\n"
        "\tdefault n\n"
    )

    kdir = work / "r3_kdir"
    (kdir / "net/ipv4").mkdir(parents=True)
    (kdir / "Makefile").write_text(
        "# SPDX-License-Identifier: GPL-2.0\nVERSION = 4\nPATCHLEVEL = 19\nSUBLEVEL = 294\nEXTRAVERSION =\n",
        encoding="utf-8",
    )
    (kdir / "net/ipv4/demo.c").write_text(demo_orig, encoding="utf-8")
    (kdir / "net/ipv4/demo2.c").write_text(demo2_orig, encoding="utf-8")
    (kdir / "net/ipv4/demo_nonl.c").write_text(demo_nonl_orig, encoding="utf-8")
    (kdir / "net/ipv4/Makefile").write_text(ipv4_mk_orig, encoding="utf-8")
    (kdir / "net/ipv4/Kconfig").write_text(ipv4_kc_orig, encoding="utf-8")

    valid_demo_diff = (
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "--- a/net/ipv4/demo.c\n"
        "+++ b/net/ipv4/demo.c\n"
        "@@ -1,4 +1,4 @@\n"
        " int demo(void)\n"
        " {\n"
        "-\treturn 0;\n"
        "+\treturn 1;\n"
        " }\n"
    )

    rejected_cases = 0

    def run_verify_and_check(
        label: str,
        patch_id: str,
        patch_bytes: bytes,
        files_list,
        expect_fail: bool = True,
        err_substrings=(),
    ):
        nonlocal rejected_cases
        pfile = repo / "patches" / f"{label}.patch"
        pfile.write_bytes(patch_bytes)
        psha = hashlib.sha256(patch_bytes).hexdigest()
        m = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[
                {
                    "id": patch_id,
                    "group": "tier1-lts",
                    "patch_file": f"patches/{label}.patch",
                    "patch_sha256": psha,
                    "files": files_list,
                    "enabled": True,
                }
            ],
            tier0_entries=[
                {
                    "id": "S-1",
                    "source_file": "src/tier0_demo.c",
                    "dest_relpath": "net/ipv4/tier0_demo.c",
                    "module_ko": "kernel/net/ipv4/tier0_demo.ko",
                    "sha256": src_sha,
                }
            ],
            kpatch_tag="bt10-r3-test",
        )
        mpath = repo / f"manifest_{label}.json"
        mpath.write_text(json.dumps(m), encoding="utf-8")

        r_v = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--manifest", str(mpath), "--verify-manifest-only"],
            capture_output=True,
            text=True,
        )
        r_c = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--kernel-dir", str(kdir), "--manifest", str(mpath), "--check-only"],
            capture_output=True,
            text=True,
        )
        if expect_fail:
            assert r_v.returncode != 0, f"[{label}] --verify-manifest-only unexpectedly passed!"
            assert r_c.returncode != 0, f"[{label}] --check-only unexpectedly passed!"
            for sub in err_substrings:
                assert sub in r_v.stderr, f"[{label}] --verify-manifest-only missing {sub!r}: {r_v.stderr}"
                assert sub in r_c.stderr, f"[{label}] --check-only missing {sub!r}: {r_c.stderr}"
            rejected_cases += 1
        else:
            assert r_v.returncode == 0, f"[{label}] --verify-manifest-only failed: {r_v.stderr}"
            assert r_c.returncode == 0, f"[{label}] --check-only failed: {r_c.stderr}"

    # 9.1 Hunk '+' line embedded \x0c smuggling +EXPORT_SYMBOL(evil); (in-hunk & count-desync variants)
    ff_smuggle_in = (
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "--- a/net/ipv4/demo.c\n"
        "+++ b/net/ipv4/demo.c\n"
        "@@ -1,4 +1,6 @@\n"
        " int demo(void)\n"
        " {\n"
        "-\treturn 0;\n"
        "+int a = 1; /* \x0c+ */\n"
        "+EXPORT_SYMBOL(evil);\n"
        "+\treturn 1;\n"
        " }\n"
    )
    run_verify_and_check(
        "r3_ff_export_in",
        "T1-R301",
        ff_smuggle_in.encode("utf-8"),
        ["net/ipv4/demo.c"],
        err_substrings=("forbidden control/non-LF", "EXPORT_SYMBOL delta forbidden"),
    )
    ff_smuggle_desync = (
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "--- a/net/ipv4/demo.c\n"
        "+++ b/net/ipv4/demo.c\n"
        "@@ -1,4 +1,5 @@\n"
        " int demo(void)\n"
        " {\n"
        "-\treturn 0;\n"
        "+int a = 1; /* \x0c+ */\n"
        "+\treturn 1;\n"
        " }\n"
        "+EXPORT_SYMBOL(evil);\n"
    )
    run_verify_and_check(
        "r3_ff_export_desync",
        "T1-R302",
        ff_smuggle_desync.encode("utf-8"),
        ["net/ipv4/demo.c"],
        err_substrings=("forbidden control/non-LF", "unexpected line outside unified diff hunk"),
    )

    # 9.2 Bare \r inside hunk '+' line, CRLF inside diff_body, and bare \r inside preamble
    cr_smuggle = (
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "--- a/net/ipv4/demo.c\n"
        "+++ b/net/ipv4/demo.c\n"
        "@@ -1,4 +1,6 @@\n"
        " int demo(void)\n"
        " {\n"
        "-\treturn 0;\n"
        "+int a = 1; /* \r+ */\n"
        "+EXPORT_SYMBOL(evil);\n"
        "+\treturn 1;\n"
        " }\n"
    )
    run_verify_and_check(
        "r3_cr_hunk_export",
        "T1-R303",
        cr_smuggle.encode("utf-8"),
        ["net/ipv4/demo.c"],
        err_substrings=("forbidden CR", "EXPORT_SYMBOL delta forbidden"),
    )
    run_verify_and_check(
        "r3_diff_body_crlf",
        "T1-R304",
        valid_demo_diff.replace("\n", "\r\n").encode("utf-8"),
        ["net/ipv4/demo.c"],
        err_substrings=("forbidden CR ('\\r') in diff body",),
    )
    preamble_bare_cr = "Subject: benign\r--- a/include/linux/skbuff.h\n\n" + valid_demo_diff
    run_verify_and_check(
        "r3_preamble_bare_cr",
        "T1-R305",
        preamble_bare_cr.encode("utf-8"),
        ["net/ipv4/demo.c"],
        err_substrings=("forbidden bare CR",),
    )
    # Positive sanity: CRLF preamble + pure LF diff_body is accepted
    run_verify_and_check(
        "r3_preamble_crlf_valid_lf_diff",
        "T1-R305P",
        ("From: ok@example.com\r\nSubject: valid\r\n\r\n" + valid_demo_diff).encode("utf-8"),
        ["net/ipv4/demo.c"],
        expect_fail=False,
    )

    # 9.3 All remaining Unicode / ASCII control line separators + NUL inside hunk '+' line & preamble
    for tag, ch in (
        ("u2028", "\u2028"),
        ("u2029", "\u2029"),
        ("x85", "\x85"),
        ("x0b", "\x0b"),
        ("x1c", "\x1c"),
        ("x1d", "\x1d"),
        ("x1e", "\x1e"),
        ("x00", "\x00"),
    ):
        sep_patch = (
            "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
            "--- a/net/ipv4/demo.c\n"
            "+++ b/net/ipv4/demo.c\n"
            "@@ -1,4 +1,6 @@\n"
            " int demo(void)\n"
            " {\n"
            "-\treturn 0;\n"
            f"+int a = 1; /* {ch}+ */\n"
            "+EXPORT_SYMBOL(evil);\n"
            "+\treturn 1;\n"
            " }\n"
        )
        run_verify_and_check(
            f"r3_sep_{tag}",
            f"T1-R3_{tag}",
            sep_patch.encode("utf-8"),
            ["net/ipv4/demo.c"],
            err_substrings=("forbidden control/non-LF", "EXPORT_SYMBOL delta forbidden"),
        )
    run_verify_and_check(
        "r3_preamble_u2028",
        "T1-R3_pre_u2028",
        ("Subject: ok\u2028--- a/include/linux/skbuff.h\n\n" + valid_demo_diff).encode("utf-8"),
        ["net/ipv4/demo.c"],
        err_substrings=("forbidden control/non-LF",),
    )

    # 9.4 \x0c attempting to tamper CONFIG_TCP_CONG_BBR in net/ipv4/Makefile & net/ipv4/Kconfig
    #     Use allowlisted patch ID T0-0402 so kbuild allowlist passes and LF/BBR invariants are truly tested.
    bbr_mk_ff = (
        "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
        "--- a/net/ipv4/Makefile\n"
        "+++ b/net/ipv4/Makefile\n"
        "@@ -1,2 +1,4 @@\n"
        " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
        "+# \x0c+\n"
        "+obj-$(CONFIG_TCP_CONG_BBR) += evil.o\n"
        " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n"
    )
    run_verify_and_check(
        "r3_ff_bbr_makefile",
        "T0-0402",
        bbr_mk_ff.encode("utf-8"),
        ["net/ipv4/Makefile"],
        err_substrings=("forbidden control/non-LF", "TCP_CONG_BBR"),
    )
    bbr_kc_ff = (
        "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
        "--- a/net/ipv4/Kconfig\n"
        "+++ b/net/ipv4/Kconfig\n"
        "@@ -1,3 +1,5 @@\n"
        " config TCP_CONG_BBR\n"
        "+# \x0c+\n"
        "+config TCP_CONG_BBR\n"
        " \ttristate \"BBR TCP\"\n"
        " \tdefault n\n"
    )
    run_verify_and_check(
        "r3_ff_bbr_kconfig",
        "T0-0402",
        bbr_kc_ff.encode("utf-8"),
        ["net/ipv4/Kconfig"],
        err_substrings=("forbidden control/non-LF", "config TCP_CONG_BBR"),
    )

    # 9.5 Closed-loop hunk-outside whitelist, missing @@ hunk (switch + EOF), and non-LF EOF
    # 9.5a Trailing +EXPORT_SYMBOL(evil); immediately after hunk counts reach 0
    run_verify_and_check(
        "r3_post_hunk_export",
        "T1-R350",
        (valid_demo_diff + "+EXPORT_SYMBOL(evil);\n").encode("utf-8"),
        ["net/ipv4/demo.c"],
        err_substrings=("unexpected line outside unified diff hunk",),
    )
    # 9.5b Unknown header/meta lines outside hunk (new mode, rename from, arbitrary text, trailing blank)
    new_mode_patch = (
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "old mode 100644\n"
        "new mode 100755\n"
        "--- a/net/ipv4/demo.c\n"
        "+++ b/net/ipv4/demo.c\n"
        "@@ -1,4 +1,4 @@\n"
        " int demo(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n"
    )
    run_verify_and_check(
        "r3_unknown_new_mode",
        "T1-R351",
        new_mode_patch.encode("utf-8"),
        ["net/ipv4/demo.c"],
        err_substrings=("unexpected line outside unified diff hunk",),
    )
    rename_hdr_patch = (
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "rename from net/ipv4/demo.c\n"
        "rename to net/ipv4/demo.c\n"
        "--- a/net/ipv4/demo.c\n"
        "+++ b/net/ipv4/demo.c\n"
        "@@ -1,4 +1,4 @@\n"
        " int demo(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n"
    )
    run_verify_and_check(
        "r3_unknown_rename",
        "T1-R352",
        rename_hdr_patch.encode("utf-8"),
        ["net/ipv4/demo.c"],
        err_substrings=("unexpected line outside unified diff hunk",),
    )
    run_verify_and_check(
        "r3_unknown_arbitrary_text",
        "T1-R353",
        (valid_demo_diff + "arbitrary stray line outside hunk\n").encode("utf-8"),
        ["net/ipv4/demo.c"],
        err_substrings=("unexpected line outside unified diff hunk",),
    )
    run_verify_and_check(
        "r3_trailing_blank_line",
        "T1-R354",
        (valid_demo_diff + "\n").encode("utf-8"),
        ["net/ipv4/demo.c"],
        err_substrings=("unexpected line outside unified diff hunk",),
    )
    # 9.5c diff --git section with ---/+++ but zero @@ hunks (between sections AND at EOF) + empty hunk
    no_hunk_switch = (
        "diff --git a/net/ipv4/demo2.c b/net/ipv4/demo2.c\n"
        "--- a/net/ipv4/demo2.c\n"
        "+++ b/net/ipv4/demo2.c\n"
        + valid_demo_diff
    )
    run_verify_and_check(
        "r3_no_hunk_switch",
        "T1-R355",
        no_hunk_switch.encode("utf-8"),
        ["net/ipv4/demo2.c", "net/ipv4/demo.c"],
        err_substrings=("missing required '@@' hunk",),
    )
    no_hunk_eof = (
        valid_demo_diff
        + "diff --git a/net/ipv4/demo2.c b/net/ipv4/demo2.c\n"
        "--- a/net/ipv4/demo2.c\n"
        "+++ b/net/ipv4/demo2.c\n"
    )
    run_verify_and_check(
        "r3_no_hunk_eof",
        "T1-R356",
        no_hunk_eof.encode("utf-8"),
        ["net/ipv4/demo.c", "net/ipv4/demo2.c"],
        err_substrings=("missing required '@@' hunk at EOF",),
    )
    empty_hunk = (
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "--- a/net/ipv4/demo.c\n"
        "+++ b/net/ipv4/demo.c\n"
        "@@ -1,0 +1,0 @@\n"
    )
    run_verify_and_check(
        "r3_empty_hunk",
        "T1-R357",
        empty_hunk.encode("utf-8"),
        ["net/ipv4/demo.c"],
        err_substrings=("empty unified diff hunk forbidden",),
    )
    # 9.5d diff_body not ending with '\n'
    run_verify_and_check(
        "r3_no_trailing_lf",
        "T1-R358",
        valid_demo_diff.rstrip("\n").encode("utf-8"),
        ["net/ipv4/demo.c"],
        err_substrings=("diff body must end with LF",),
    )
    # 9.5e Controlled '\ No newline at end of file': valid single vs duplicate/stray
    valid_nonl_diff = (
        "diff --git a/net/ipv4/demo_nonl.c b/net/ipv4/demo_nonl.c\n"
        "--- a/net/ipv4/demo_nonl.c\n"
        "+++ b/net/ipv4/demo_nonl.c\n"
        "@@ -1,3 +1,3 @@\n"
        " int demo_nonl_a(void) { return 0; }\n"
        "-int demo_nonl(void) { return 0; }\n"
        "+int demo_nonl(void) { return 1; }\n"
        " int demo_nonl_tail(void) { return 0; }\n"
        "\\ No newline at end of file\n"
    )
    run_verify_and_check(
        "r3_valid_nonl",
        "T1-R359P",
        valid_nonl_diff.encode("utf-8"),
        ["net/ipv4/demo_nonl.c"],
        expect_fail=False,
    )
    dup_nonl_diff = valid_nonl_diff + "\\ No newline at end of file\n"
    run_verify_and_check(
        "r3_dup_nonl",
        "T1-R360",
        dup_nonl_diff.encode("utf-8"),
        ["net/ipv4/demo_nonl.c"],
        err_substrings=("No newline at end of file",),
    )
    stray_nonl_diff = (
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "--- a/net/ipv4/demo.c\n"
        "+++ b/net/ipv4/demo.c\n"
        "@@ -1,4 +1,4 @@\n"
        "\\ No newline at end of file\n"
        " int demo(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n"
    )
    run_verify_and_check(
        "r3_stray_nonl_in_hunk",
        "T1-R361",
        stray_nonl_diff.encode("utf-8"),
        ["net/ipv4/demo.c"],
        err_substrings=("No newline at end of file",),
    )

    print(
        f"[PASS] 9. P2-R3-1 pure-LF & closed-loop whitelist defenses "
        f"({rejected_cases}/{rejected_cases} attack vectors blocked in both --verify-manifest-only & --check-only + 2 positive sanity PASS)"
    )


def test_r4_patch_applier_path_grammar_and_symlinks(work: Path):
    """P2-R4-1 + P2-R4-2 (Suite 10): Strict non-whitespace diff/---/+++ path headers,
    canonical relpath validation across patches & manifest (files + patch_file +
    tier0_sources), pure-ASCII [0-9] hunk headers (zero \\d), kernel_dir symlink escape
    defenses, and word-boundary CONFIG_TCP_CONG_BBR protection across all 3 modes
    (--verify-manifest-only, --check-only, and isolated real apply)."""
    applier_path = TOOLS / "apply-bt10-kernel-patches.py"
    applier_src = applier_path.read_text(encoding="utf-8")
    assert "splitlines" not in applier_src, "splitlines() must not appear in apply-bt10-kernel-patches.py"
    assert r"\d" not in applier_src, "Unicode \\d regex escape must not appear in apply-bt10-kernel-patches.py"

    base_manifest = json.loads((TOOLS / "bt10-kernel-patches.json").read_text(encoding="utf-8"))

    repo = work / "r4_repo"
    (repo / "patches").mkdir(parents=True)
    (repo / "src").mkdir(parents=True)
    src_file = repo / "src/tier0_demo.c"
    src_file.write_text("/* r4 tier0 demo */\n", encoding="utf-8")
    src_sha = hashlib.sha256(src_file.read_bytes()).hexdigest()

    demo_orig = "int demo(void)\n{\n\treturn 0;\n}\n"
    skbuff_orig = "struct sk_buff { int a; };\n"
    bbr_orig = "int bbr_orig(void)\n{\n\treturn 0;\n}\n"
    cake_orig = "int cake_orig(void)\n{\n\treturn 0;\n}\n"
    tun_orig = "int tun_orig(void)\n{\n\treturn 0;\n}\n"
    wl_orig = "int wl_orig(void)\n{\n\treturn 0;\n}\n"
    ipv4_mk_orig = (
        "obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
        "obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n"
    )
    ipv4_kc_orig = (
        "config TCP_CONG_BBR\n"
        "\ttristate \"BBR TCP\"\n"
        "\tdefault n\n"
        "\n"
        "choice\n"
        "\tprompt \"Default TCP congestion control\"\n"
        "\tconfig DEFAULT_BBR\n"
        "\t\tbool \"BBR\" if TCP_CONG_BBR=y\n"
        "endchoice\n"
        "\n"
        "config TCP_CONG_CUBIC\n"
        "\ttristate \"CUBIC TCP\"\n"
        "\tdefault y\n"
    )

    kdir_counter = 0

    def make_isolated_kdir(tag: str) -> Path:
        nonlocal kdir_counter
        kdir_counter += 1
        kd = work / f"r4_kdir_{kdir_counter:03d}_{tag}"
        for sub in ("net/ipv4", "net/sched", "net/wireless", "drivers/net", "include/linux"):
            (kd / sub).mkdir(parents=True, exist_ok=True)
        (kd / "Makefile").write_text(
            "# SPDX-License-Identifier: GPL-2.0\nVERSION = 4\nPATCHLEVEL = 19\nSUBLEVEL = 294\nEXTRAVERSION =\n",
            encoding="utf-8",
        )
        (kd / "net/ipv4/demo.c").write_text(demo_orig, encoding="utf-8")
        (kd / "include/linux/skbuff.h").write_text(skbuff_orig, encoding="utf-8")
        (kd / "net/ipv4/tcp_bbr.c").write_text(bbr_orig, encoding="utf-8")
        (kd / "net/sched/sch_cake.c").write_text(cake_orig, encoding="utf-8")
        (kd / "drivers/net/tun.c").write_text(tun_orig, encoding="utf-8")
        (kd / "net/wireless/core.c").write_text(wl_orig, encoding="utf-8")
        (kd / "net/ipv4/Makefile").write_text(ipv4_mk_orig, encoding="utf-8")
        (kd / "net/ipv4/Kconfig").write_text(ipv4_kc_orig, encoding="utf-8")
        return kd

    def assert_kdir_untouched(kd: Path):
        checks = (
            ("net/ipv4/demo.c", demo_orig),
            ("include/linux/skbuff.h", skbuff_orig),
            ("net/ipv4/tcp_bbr.c", bbr_orig),
            ("net/sched/sch_cake.c", cake_orig),
            ("drivers/net/tun.c", tun_orig),
            ("net/wireless/core.c", wl_orig),
            ("net/ipv4/Makefile", ipv4_mk_orig),
            ("net/ipv4/Kconfig", ipv4_kc_orig),
        )
        for rel, expected in checks:
            p = kd / rel
            if p.exists() and not p.is_symlink():
                assert p.read_text(encoding="utf-8") == expected, f"Protected file mutated on reject: {rel}"

    valid_demo_diff = (
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "--- a/net/ipv4/demo.c\n"
        "+++ b/net/ipv4/demo.c\n"
        "@@ -1,4 +1,4 @@\n"
        " int demo(void)\n"
        " {\n"
        "-\treturn 0;\n"
        "+\treturn 1;\n"
        " }\n"
    )

    def write_manifest(
        label: str,
        patch_entries,
        tier0_entries=None,
    ) -> Path:
        if tier0_entries is None:
            tier0_entries = [
                {
                    "id": "S-1",
                    "source_file": "src/tier0_demo.c",
                    "dest_relpath": "net/ipv4/tier0_demo.c",
                    "module_ko": "kernel/net/ipv4/tier0_demo.ko",
                    "sha256": src_sha,
                }
            ]
        m = build_closed_schema_manifest(
            base_manifest,
            patch_entries=patch_entries,
            tier0_entries=tier0_entries,
            kpatch_tag="bt10-r4-test",
        )
        mpath = repo / f"manifest_{label}.json"
        mpath.write_text(json.dumps(m), encoding="utf-8")
        return mpath

    three_mode_rejected = 0
    symlink_rejected = 0

    def run_all_three_modes(
        label: str,
        patch_id: str,
        patch_text: str,
        files_list,
        expect_fail: bool = True,
        patch_file_override: str = None,
        tier0_override=None,
    ):
        nonlocal three_mode_rejected
        pfile_disk = repo / "patches" / f"{label}.patch"
        patch_bytes = patch_text.encode("utf-8")
        pfile_disk.write_bytes(patch_bytes)
        psha = hashlib.sha256(patch_bytes).hexdigest()
        p_entry = {
            "id": patch_id,
            "group": "tier1-lts",
            "patch_file": patch_file_override if patch_file_override is not None else f"patches/{label}.patch",
            "patch_sha256": psha,
            "files": files_list,
            "enabled": True,
        }
        mpath = write_manifest(label, [p_entry], tier0_entries=tier0_override)

        # 1) --verify-manifest-only
        r_v = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--manifest", str(mpath), "--verify-manifest-only"],
            capture_output=True, text=True,
        )
        # 2) --check-only
        kd_chk = make_isolated_kdir(f"{label}_chk")
        r_c = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--kernel-dir", str(kd_chk), "--manifest", str(mpath), "--check-only"],
            capture_output=True, text=True,
        )
        # 3) real apply in isolated kernel dir
        kd_app = make_isolated_kdir(f"{label}_app")
        r_a = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--kernel-dir", str(kd_app), "--manifest", str(mpath)],
            capture_output=True, text=True,
        )

        if expect_fail:
            assert r_v.returncode != 0, f"[{label}] --verify-manifest-only unexpectedly passed!"
            assert r_c.returncode != 0, f"[{label}] --check-only unexpectedly passed!"
            assert r_a.returncode != 0, f"[{label}] real apply unexpectedly passed!"
            assert_kdir_untouched(kd_chk)
            assert_kdir_untouched(kd_app)
            three_mode_rejected += 1
        else:
            assert r_v.returncode == 0, f"[{label}] --verify-manifest-only failed: {r_v.stderr}"
            assert r_c.returncode == 0, f"[{label}] --check-only failed: {r_c.stderr}"
            assert r_a.returncode == 0, f"[{label}] real apply failed: {r_a.stderr}"
            assert_kdir_untouched(kd_chk)
        return kd_app

    # --- 10A. P2-R4-1: Strict non-whitespace paths in diff --git, ---, and +++ ---
    # 10A.1 --- a/include/linux/skbuff.h\t.c (both in all headers and header-only)
    run_all_three_modes(
        "r4_1_skbuff_tab_c_all",
        "T1-R401",
        "diff --git a/include/linux/skbuff.h\t.c b/include/linux/skbuff.h\t.c\n"
        "--- a/include/linux/skbuff.h\t.c\n"
        "+++ b/include/linux/skbuff.h\t.c\n"
        "@@ -1 +1 @@\n"
        "-struct sk_buff { int a; };\n"
        "+struct sk_buff { int a; int evil; };\n",
        ["include/linux/skbuff.h\t.c"],
    )
    run_all_three_modes(
        "r4_1_skbuff_tab_c_hdr_only",
        "T1-R402",
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "--- a/include/linux/skbuff.h\t.c\n"
        "+++ b/include/linux/skbuff.h\t.c\n"
        "@@ -1 +1 @@\n"
        "-struct sk_buff { int a; };\n"
        "+struct sk_buff { int a; int evil; };\n",
        ["net/ipv4/demo.c"],
    )
    # 10A.2 net/ipv4/Makefile\t2026 (---/+++ containing \t2026, allowlisted T0-0402)
    run_all_three_modes(
        "r4_1_makefile_tab_2026",
        "T0-0402",
        "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
        "--- a/net/ipv4/Makefile\t2026\n"
        "+++ b/net/ipv4/Makefile\t2026\n"
        "@@ -1,2 +1,3 @@\n"
        " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
        "+obj-$(CONFIG_TCP_CONG_BBR3) += tcp_bbr3.o\n"
        " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
        ["net/ipv4/Makefile"],
    )
    # 10A.3 net/ipv4/Kconfig\t2026 (---/+++ containing \t2026, allowlisted T0-0402)
    run_all_three_modes(
        "r4_1_kconfig_tab_2026",
        "T0-0402",
        "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
        "--- a/net/ipv4/Kconfig\t2026\n"
        "+++ b/net/ipv4/Kconfig\t2026\n"
        "@@ -1,3 +1,6 @@\n"
        "+config TCP_CONG_BBR3\n"
        "+\ttristate \"BBRv3 TCP\"\n"
        "+\tdefault n\n"
        " config TCP_CONG_BBR\n"
        " \ttristate \"BBR TCP\"\n"
        " \tdefault n\n",
        ["net/ipv4/Kconfig"],
    )
    # 10A.4 diff --git containing \t (both sides and single side)
    run_all_three_modes(
        "r4_1_diff_git_tab_both",
        "T0-0402",
        "diff --git a/net/ipv4/Makefile\t2026 b/net/ipv4/Makefile\t2026\n"
        "--- a/net/ipv4/Makefile\n"
        "+++ b/net/ipv4/Makefile\n"
        "@@ -1,2 +1,3 @@\n"
        " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
        "+obj-$(CONFIG_TCP_CONG_BBR3) += tcp_bbr3.o\n"
        " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
        ["net/ipv4/Makefile"],
    )
    run_all_three_modes(
        "r4_1_diff_git_tab_single",
        "T1-R406",
        "diff --git a/net/ipv4/tcp_bbr.c\t b/net/ipv4/tcp_bbr.c\n"
        "--- a/net/ipv4/tcp_bbr.c\n"
        "+++ b/net/ipv4/tcp_bbr.c\n"
        "@@ -1,4 +1,4 @@\n"
        " int bbr_orig(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n",
        ["net/ipv4/tcp_bbr.c"],
    )
    # 10A.5 --- and +++ trailing spaces
    run_all_three_modes(
        "r4_1_old_trailing_space",
        "T1-R407",
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "--- a/net/ipv4/demo.c \n"
        "+++ b/net/ipv4/demo.c\n"
        "@@ -1,4 +1,4 @@\n"
        " int demo(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n",
        ["net/ipv4/demo.c"],
    )
    run_all_three_modes(
        "r4_1_new_trailing_space",
        "T1-R408",
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "--- a/net/ipv4/demo.c\n"
        "+++ b/net/ipv4/demo.c \n"
        "@@ -1,4 +1,4 @@\n"
        " int demo(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n",
        ["net/ipv4/demo.c"],
    )

    # --- 10B. P2-R4-2: Non-canonical patch paths ---
    noncanon_patch_cases = [
        ("r4_2_dbl_bbr", "net//ipv4/tcp_bbr.c", "int bbr_orig(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n", 4),
        ("r4_2_dbl_cake", "net//sched/sch_cake.c", "int cake_orig(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n", 4),
        ("r4_2_dbl_tun", "drivers//net/tun.c", "int tun_orig(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n", 4),
        ("r4_2_dot_bbr", "./net/ipv4/tcp_bbr.c", "int bbr_orig(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n", 4),
        ("r4_2_mid_dot_wl", "net/./wireless/core.c", "int wl_orig(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n", 4),
        ("r4_2_dotdot_skbuff", "net/../include/linux/skbuff.h", "-struct sk_buff { int a; };\n+struct sk_buff { int a; int e; };\n", 1),
        ("r4_2_trail_slash", "net/ipv4/tcp_bbr.c/", "int bbr_orig(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n", 4),
        ("r4_2_dquote", '"net/ipv4/tcp_bbr.c"', "int bbr_orig(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n", 4),
        ("r4_2_squote", "'net/ipv4/tcp_bbr.c'", "int bbr_orig(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n", 4),
        ("r4_2_backslash", r"net\ipv4\tcp_bbr.c", "int bbr_orig(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n", 4),
        ("r4_2_colon", "net/ipv4/tcp:bbr.c", "int bbr_orig(void)\n {\n-\treturn 0;\n+\treturn 1;\n }\n", 4),
    ]
    for idx, (tag, bad_path, body_snippet, cnt) in enumerate(noncanon_patch_cases, start=1):
        hunk = f"@@ -1,{cnt} +1,{cnt} @@\n " if cnt == 4 else "@@ -1,1 +1,1 @@\n"
        patch_txt = (
            f"diff --git a/{bad_path} b/{bad_path}\n"
            f"--- a/{bad_path}\n"
            f"+++ b/{bad_path}\n"
            f"{hunk}{body_snippet}"
        )
        run_all_three_modes(tag, f"T1-R42{idx:02d}", patch_txt, [bad_path])

    # --- 10C. P2-R4-2: Fullwidth Unicode digit hunk headers ---
    for tag, hdr in (
        ("r4_2_fw_old_start", "@@ -\uff11,1 +1,1 @@"),
        ("r4_2_fw_old_cnt", "@@ -1,\uff11 +1,1 @@"),
        ("r4_2_fw_new_start", "@@ -1,1 +\uff11,1 @@"),
        ("r4_2_fw_new_cnt", "@@ -1,1 +1,\uff11 @@"),
    ):
        fw_patch = (
            "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
            "--- a/net/ipv4/demo.c\n"
            "+++ b/net/ipv4/demo.c\n"
            f"{hdr}\n"
            "-int demo(void)\n"
            "+int demo_fw(void)\n"
        )
        run_all_three_modes(tag, f"T1-{tag}", fw_patch, ["net/ipv4/demo.c"])

    # --- 10D. P2-R4-2: Non-canonical paths in manifest files, patch_file, and tier0_sources ---
    for tag, bad_mf_path in (
        ("r4_2_mf_files_dbl", "net//ipv4/tcp_bbr.c"),
        ("r4_2_mf_files_dot", "./net/ipv4/tcp_bbr.c"),
        ("r4_2_mf_files_dotdot", "net/../include/linux/skbuff.h"),
    ):
        run_all_three_modes(tag, f"T1-{tag}", valid_demo_diff, [bad_mf_path])

    run_all_three_modes(
        "r4_2_mf_patch_file_noncanon",
        "T1-R440",
        valid_demo_diff,
        ["net/ipv4/demo.c"],
        patch_file_override="patches//r4_2_mf_patch_file_noncanon.patch",
    )

    for tag, bad_src, bad_dest in (
        ("r4_2_t0_dest_dbl", "src/tier0_demo.c", "net//ipv4/tier0_demo.c"),
        ("r4_2_t0_dest_dot", "src/tier0_demo.c", "./net/ipv4/tier0_demo.c"),
        ("r4_2_t0_dest_dotdot", "src/tier0_demo.c", "net/../include/linux/skbuff.h"),
        ("r4_2_t0_src_dot", "./src/tier0_demo.c", "net/ipv4/tier0_demo.c"),
    ):
        run_all_three_modes(
            tag,
            f"T1-{tag}",
            valid_demo_diff,
            ["net/ipv4/demo.c"],
            tier0_override=[
                {
                    "id": "S-1",
                    "source_file": bad_src,
                    "dest_relpath": bad_dest,
                    "module_ko": "kernel/net/ipv4/tier0_demo.ko",
                    "sha256": src_sha,
                }
            ],
        )

    # --- 10E. P2-R4-2: Symlink escape under kernel_dir (--check-only AND real apply) ---
    valid_pfile = repo / "patches/r4_symlink_valid.patch"
    valid_pbytes = valid_demo_diff.encode("utf-8")
    valid_pfile.write_bytes(valid_pbytes)
    valid_psha = hashlib.sha256(valid_pbytes).hexdigest()
    symlink_manifest = write_manifest(
        "r4_symlink_valid",
        [
            {
                "id": "T1-R450",
                "group": "tier1-lts",
                "patch_file": "patches/r4_symlink_valid.patch",
                "patch_sha256": valid_psha,
                "files": ["net/ipv4/demo.c"],
                "enabled": True,
            }
        ],
    )

    outside_dir = work / "r4_outside_victim"
    outside_dir.mkdir(parents=True)
    outside_demo = outside_dir / "demo.c"
    outside_demo.write_text(demo_orig, encoding="utf-8")
    outside_tier0 = outside_dir / "tier0_victim.c"
    outside_tier0.write_text("/* untouched victim */\n", encoding="utf-8")
    outside_dangling = outside_dir / "dangling_should_not_exist.c"

    def run_symlink_case(tag: str, setup_fn):
        nonlocal symlink_rejected
        for mode_name, extra in (("check-only", ["--check-only"]), ("apply", [])):
            kd = make_isolated_kdir(f"sym_{tag}_{mode_name}")
            setup_fn(kd)
            r = sp.run(
                [sys.executable, str(applier_path), "--repo-root", str(repo), "--kernel-dir", str(kd), "--manifest", str(symlink_manifest)] + extra,
                capture_output=True, text=True,
            )
            assert r.returncode != 0, f"[symlink:{tag}:{mode_name}] unexpectedly passed!"
            assert "symlink" in r.stderr.lower() or "escapes" in r.stderr.lower(), f"[symlink:{tag}:{mode_name}] unexpected stderr: {r.stderr}"
            assert outside_demo.read_text(encoding="utf-8") == demo_orig
            assert outside_tier0.read_text(encoding="utf-8") == "/* untouched victim */\n"
            assert not outside_dangling.exists()
            assert (kd / "include/linux/skbuff.h").read_text(encoding="utf-8") == skbuff_orig
        symlink_rejected += 1

    # 10E.1 Intermediate parent dir net/ipv4 is symlink to outside_dir
    def setup_parent_symlink(kd: Path):
        shutil.rmtree(kd / "net/ipv4")
        os.symlink(str(outside_dir), str(kd / "net/ipv4"))
    run_symlink_case("parent_dir", setup_parent_symlink)

    # 10E.2 Target file net/ipv4/demo.c is symlink to outside file
    def setup_target_outside_symlink(kd: Path):
        (kd / "net/ipv4/demo.c").unlink()
        os.symlink(str(outside_demo), str(kd / "net/ipv4/demo.c"))
    run_symlink_case("target_file_outside", setup_target_outside_symlink)

    # 10E.3 Target file net/ipv4/demo.c is in-tree symlink to forbidden include/linux/skbuff.h
    def setup_target_intree_symlink(kd: Path):
        (kd / "net/ipv4/demo.c").unlink()
        os.symlink("../../include/linux/skbuff.h", str(kd / "net/ipv4/demo.c"))
    run_symlink_case("target_file_intree", setup_target_intree_symlink)

    # 10E.4 tier0_sources destination net/ipv4/tier0_demo.c is symlink to outside file
    def setup_tier0_dest_symlink(kd: Path):
        os.symlink(str(outside_tier0), str(kd / "net/ipv4/tier0_demo.c"))
    run_symlink_case("tier0_dest_file", setup_tier0_dest_symlink)

    # 10E.5 tier0_sources destination net/ipv4/tier0_demo.c is dangling symlink outside kernel_dir
    def setup_tier0_dangling_symlink(kd: Path):
        os.symlink(str(outside_dangling), str(kd / "net/ipv4/tier0_demo.c"))
    run_symlink_case("tier0_dest_dangling", setup_tier0_dangling_symlink)

    # --- 10F. Word-boundary CONFIG_TCP_CONG_BBR / config TCP_CONG_BBR protection ---
    run_all_three_modes(
        "r4_3_bbr_mk_direct",
        "T0-0402",
        "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
        "--- a/net/ipv4/Makefile\n"
        "+++ b/net/ipv4/Makefile\n"
        "@@ -1,2 +1,2 @@\n"
        "-obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
        "+obj-$(CONFIG_TCP_CONG_BBR) += evil.o\n"
        " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
        ["net/ipv4/Makefile"],
    )
    run_all_three_modes(
        "r4_3_bbr_mk_braces",
        "T0-0402",
        "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
        "--- a/net/ipv4/Makefile\n"
        "+++ b/net/ipv4/Makefile\n"
        "@@ -1,2 +1,3 @@\n"
        " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
        "+obj-${CONFIG_TCP_CONG_BBR} += evil.o\n"
        " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
        ["net/ipv4/Makefile"],
    )
    run_all_three_modes(
        "r4_3_bbr_mk_assign",
        "T0-0402",
        "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
        "--- a/net/ipv4/Makefile\n"
        "+++ b/net/ipv4/Makefile\n"
        "@@ -1,2 +1,3 @@\n"
        " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
        "+CONFIG_TCP_CONG_BBR := n\n"
        " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
        ["net/ipv4/Makefile"],
    )
    run_all_three_modes(
        "r4_3_bbr_kc_config",
        "T0-0402",
        "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
        "--- a/net/ipv4/Kconfig\n"
        "+++ b/net/ipv4/Kconfig\n"
        "@@ -1,3 +1,3 @@\n"
        "-config TCP_CONG_BBR\n"
        "+config TCP_CONG_BBR_RENAMED\n"
        " \ttristate \"BBR TCP\"\n"
        " \tdefault n\n",
        ["net/ipv4/Kconfig"],
    )
    run_all_three_modes(
        "r4_3_bbr_kc_if_cond",
        "T0-0402",
        "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
        "--- a/net/ipv4/Kconfig\n"
        "+++ b/net/ipv4/Kconfig\n"
        "@@ -6,3 +6,3 @@\n"
        " \tprompt \"Default TCP congestion control\"\n"
        " \tconfig DEFAULT_BBR\n"
        "-\t\tbool \"BBR\" if TCP_CONG_BBR=y\n"
        "+\t\tbool \"BBR\" if TCP_CONG_BBR=m\n",
        ["net/ipv4/Kconfig"],
    )

    # --- 10G. Positive regression (all 3 modes PASS): BBR3 kbuild + canonical C patch + tier0_sources ---
    pos_bbr3_patch = (
        "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
        "--- a/net/ipv4/Kconfig\n"
        "+++ b/net/ipv4/Kconfig\n"
        "@@ -9,4 +9,10 @@\n"
        " endchoice\n"
        " \n"
        "+config TCP_CONG_BBR3\n"
        "+\ttristate \"BBRv3 TCP\"\n"
        "+\tdefault n\n"
        "+\t---help---\n"
        "+\tBBRv3 module coexisting alongside BBRv1 (TCP_CONG_BBR).\n"
        "+\n"
        " config TCP_CONG_CUBIC\n"
        " \ttristate \"CUBIC TCP\"\n"
        "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
        "--- a/net/ipv4/Makefile\n"
        "+++ b/net/ipv4/Makefile\n"
        "@@ -1,2 +1,3 @@\n"
        " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
        "+obj-$(CONFIG_TCP_CONG_BBR3) += tcp_bbr3.o\n"
        " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n"
    )
    bbr3_pos_src = repo / "src/tcp_bbr3_pos.c"
    bbr3_pos_src.write_text("/* synthetic bbr3 tier0 */\nstatic int bbr3_pos(void) { return 0; }\n", encoding="utf-8")
    bbr3_pos_sha = hashlib.sha256(bbr3_pos_src.read_bytes()).hexdigest()
    kd_pos_bbr3 = run_all_three_modes(
        "r4_3_pos_bbr3",
        "T0-0402",
        pos_bbr3_patch,
        ["net/ipv4/Kconfig", "net/ipv4/Makefile"],
        expect_fail=False,
        tier0_override=[
            {
                "id": "S-1",
                "source_file": "src/tier0_demo.c",
                "dest_relpath": "net/ipv4/tier0_demo.c",
                "module_ko": "kernel/net/ipv4/tier0_demo.ko",
                "sha256": src_sha,
            },
            {
                "id": "S-BBR3",
                "name": "tcp_bbr3",
                "source_file": "src/tcp_bbr3_pos.c",
                "dest_relpath": "net/ipv4/tcp_bbr3.c",
                "module_ko": "kernel/net/ipv4/tcp_bbr3.ko",
                "kconfig": "CONFIG_TCP_CONG_BBR3",
                "sha256": bbr3_pos_sha,
            },
        ],
    )
    assert "CONFIG_TCP_CONG_BBR3" in (kd_pos_bbr3 / "net/ipv4/Makefile").read_text(encoding="utf-8")
    assert "config TCP_CONG_BBR3" in (kd_pos_bbr3 / "net/ipv4/Kconfig").read_text(encoding="utf-8")
    assert (kd_pos_bbr3 / "net/ipv4/tier0_demo.c").read_bytes() == src_file.read_bytes()

    kd_pos_demo = run_all_three_modes(
        "r4_3_pos_canonical_demo",
        "T1-R499P",
        valid_demo_diff,
        ["net/ipv4/demo.c"],
        expect_fail=False,
    )
    assert "return 1;" in (kd_pos_demo / "net/ipv4/demo.c").read_text(encoding="utf-8")
    assert (kd_pos_demo / "net/ipv4/tier0_demo.c").read_bytes() == src_file.read_bytes()

    total_neg = three_mode_rejected + symlink_rejected
    print(
        f"[PASS] 10. P2-R4-1/2 strict path grammar, pure-ASCII [0-9] hunks, manifest/symlink escape, "
        f"and BBR word-boundary defenses ({three_mode_rejected}/{three_mode_rejected} 3-mode + "
        f"{symlink_rejected}/{symlink_rejected} 2-mode symlink = {total_neg}/{total_neg} blocked + 2 3-mode positive PASS)"
    )


def test_r5_ultimate_static_guards(work: Path):
    """P2-R5-1 + P2-R5-2 + §2.3 (Suite 11): Full KABI static invariants, EXPORT_SYMBOL
    dual-check & no-overwrite guard on tier0_sources[], complete kbuild filename set
    (Kbuild*/GNUmakefile/makefile), INDEX_HDR_RE 100644|100755 tightening, repo_root
    symlink escape validation (plus macOS /tmp external manifest compatibility), and
    manifest top-level metadata hardening across --verify-manifest-only, --check-only,
    and isolated real apply modes."""
    applier_path = TOOLS / "apply-bt10-kernel-patches.py"
    applier_src = applier_path.read_text(encoding="utf-8")
    assert "splitlines" not in applier_src, "splitlines() must not appear in apply-bt10-kernel-patches.py"
    assert r"\d" not in applier_src, "Unicode \\d regex escape must not appear in apply-bt10-kernel-patches.py"

    base_manifest = json.loads((TOOLS / "bt10-kernel-patches.json").read_text(encoding="utf-8"))

    repo = work / "r5_repo"
    (repo / "patches").mkdir(parents=True)
    (repo / "src").mkdir(parents=True)
    (repo / "tools").mkdir(parents=True)

    valid_src_text = "/* r5 clean tier0 source */\nstatic int r5_demo(void) { return 0; }\n"
    src_a = repo / "src/tier0_a.c"
    src_b = repo / "src/tier0_b.c"
    src_a.write_text(valid_src_text, encoding="utf-8")
    src_b.write_text("/* r5 clean tier0 source b */\nstatic int r5_demo_b(void) { return 1; }\n", encoding="utf-8")
    src_a_sha = hashlib.sha256(src_a.read_bytes()).hexdigest()
    src_b_sha = hashlib.sha256(src_b.read_bytes()).hexdigest()

    demo_orig = "int demo(void)\n{\n\treturn 0;\n}\n"
    demo2_orig = "int demo2(void)\n{\n\treturn 2;\n}\n"
    demo3_orig = "int demo3(void)\n{\n\treturn 3;\n}\n"
    existing_base_orig = "/* baseline existing file must never be overwritten */\nint base_fn(void) { return 42; }\n"
    makefile_orig = "# SPDX-License-Identifier: GPL-2.0\nVERSION = 4\nPATCHLEVEL = 19\nSUBLEVEL = 294\nEXTRAVERSION =\n"
    kbuild_orig = "# kbuild stub\n"
    skbuff_orig = "struct sk_buff { int a; };\n"
    bbr_orig = "int bbr_orig(void) { return 0; }\n"
    cake_orig = "int cake_orig(void) { return 0; }\n"
    tun_orig = "int tun_orig(void) { return 0; }\n"

    kdir_seq = 0

    def make_kdir(tag: str) -> Path:
        nonlocal kdir_seq
        kdir_seq += 1
        kd = work / f"r5_kdir_{kdir_seq:03d}_{tag}"
        for sub in ("net/ipv4", "net/sched", "drivers/net", "include/linux", "include/net", "scripts"):
            (kd / sub).mkdir(parents=True, exist_ok=True)
        (kd / "Makefile").write_text(makefile_orig, encoding="utf-8")
        (kd / "Kbuild").write_text(kbuild_orig, encoding="utf-8")
        (kd / "GNUmakefile").write_text(kbuild_orig, encoding="utf-8")
        (kd / "scripts/Kbuild.include").write_text(kbuild_orig, encoding="utf-8")
        (kd / "net/ipv4/Kbuild").write_text(kbuild_orig, encoding="utf-8")
        (kd / "net/ipv4/makefile").write_text(kbuild_orig, encoding="utf-8")
        (kd / "net/ipv4/gnumakefile.ext").write_text(kbuild_orig, encoding="utf-8")
        (kd / "net/ipv4/demo.c").write_text(demo_orig, encoding="utf-8")
        (kd / "net/ipv4/demo2.c").write_text(demo2_orig, encoding="utf-8")
        (kd / "net/ipv4/demo3.c").write_text(demo3_orig, encoding="utf-8")
        (kd / "net/ipv4/existing_base.c").write_text(existing_base_orig, encoding="utf-8")
        (kd / "include/linux/skbuff.h").write_text(skbuff_orig, encoding="utf-8")
        (kd / "net/ipv4/tcp_bbr.c").write_text(bbr_orig, encoding="utf-8")
        (kd / "net/sched/sch_cake.c").write_text(cake_orig, encoding="utf-8")
        (kd / "drivers/net/tun.c").write_text(tun_orig, encoding="utf-8")
        return kd

    def assert_kdir_clean(kd: Path):
        for rel, expected in (
            ("Makefile", makefile_orig),
            ("net/ipv4/demo.c", demo_orig),
            ("net/ipv4/demo2.c", demo2_orig),
            ("net/ipv4/demo3.c", demo3_orig),
            ("net/ipv4/existing_base.c", existing_base_orig),
            ("Kbuild", kbuild_orig),
            ("GNUmakefile", kbuild_orig),
            ("scripts/Kbuild.include", kbuild_orig),
            ("net/ipv4/Kbuild", kbuild_orig),
            ("net/ipv4/makefile", kbuild_orig),
            ("include/linux/skbuff.h", skbuff_orig),
            ("net/ipv4/tcp_bbr.c", bbr_orig),
            ("net/sched/sch_cake.c", cake_orig),
            ("drivers/net/tun.c", tun_orig),
        ):
            p = kd / rel
            if p.exists() and not p.is_symlink():
                assert p.read_text(encoding="utf-8") == expected, f"Protected file modified on reject: {rel}"

    valid_demo_diff = (
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "index 1111111..2222222 100644\n"
        "--- a/net/ipv4/demo.c\n"
        "+++ b/net/ipv4/demo.c\n"
        "@@ -1,4 +1,4 @@\n"
        " int demo(void)\n"
        " {\n"
        "-\treturn 0;\n"
        "+\treturn 1;\n"
        " }\n"
    )
    valid_demo_pfile = repo / "patches/r5_valid_demo.patch"
    valid_demo_pfile.write_text(valid_demo_diff, encoding="utf-8")
    valid_demo_psha = hashlib.sha256(valid_demo_pfile.read_bytes()).hexdigest()

    valid_demo2_diff = (
        "diff --git a/net/ipv4/demo2.c b/net/ipv4/demo2.c\n"
        "index 3333333..4444444 100755\n"
        "--- a/net/ipv4/demo2.c\n"
        "+++ b/net/ipv4/demo2.c\n"
        "@@ -1,4 +1,4 @@\n"
        " int demo2(void)\n"
        " {\n"
        "-\treturn 2;\n"
        "+\treturn 3;\n"
        " }\n"
    )
    valid_demo2_pfile = repo / "patches/r5_valid_demo2.patch"
    valid_demo2_pfile.write_text(valid_demo2_diff, encoding="utf-8")
    valid_demo2_psha = hashlib.sha256(valid_demo2_pfile.read_bytes()).hexdigest()

    def build_manifest_dict(
        patch_entries=None,
        tier0_entries=None,
        mutator=None,
    ) -> dict:
        if patch_entries is None:
            patch_entries = [
                {
                    "id": "T1-R500",
                    "group": "tier1-lts",
                    "patch_file": "patches/r5_valid_demo.patch",
                    "patch_sha256": valid_demo_psha,
                    "files": ["net/ipv4/demo.c"],
                    "enabled": True,
                }
            ]
        if tier0_entries is None:
            tier0_entries = [
                {
                    "id": "T0-SRC-A",
                    "source_file": "src/tier0_a.c",
                    "dest_relpath": "net/ipv4/tier0_a.c",
                    "module_ko": "kernel/net/ipv4/tier0_a.ko",
                    "sha256": src_a_sha,
                }
            ]
        return build_closed_schema_manifest(
            base_manifest,
            patch_entries=patch_entries,
            tier0_entries=tier0_entries,
            kpatch_tag="bt10-r5-test",
            mutator=mutator,
        )

    neg_3mode = 0
    neg_2mode_exist = 0
    pos_3mode = 0

    def run_3mode_manifest(
        label: str,
        m_dict: dict,
        expect_fail: bool = True,
        manifest_path_override: Path = None,
        cwd_override: Path = None,
        manifest_arg_override: str = None,
        omit_repo_root: bool = False,
    ):
        nonlocal neg_3mode, pos_3mode
        mpath = manifest_path_override if manifest_path_override is not None else (repo / f"manifest_{label}.json")
        if manifest_path_override is None:
            mpath.write_text(json.dumps(m_dict), encoding="utf-8")
        m_arg = manifest_arg_override if manifest_arg_override is not None else str(mpath)
        base_cmd = [sys.executable, str(applier_path)]
        if not omit_repo_root:
            base_cmd.extend(["--repo-root", str(repo)])
        base_cmd.extend(["--manifest", m_arg])
        cwd_val = str(cwd_override) if cwd_override is not None else None

        r_v = sp.run(base_cmd + ["--verify-manifest-only"], cwd=cwd_val, capture_output=True, text=True)
        kd_chk = make_kdir(f"{label}_chk")
        r_c = sp.run(base_cmd + ["--kernel-dir", str(kd_chk), "--check-only"], cwd=cwd_val, capture_output=True, text=True)
        kd_app = make_kdir(f"{label}_app")
        r_a = sp.run(base_cmd + ["--kernel-dir", str(kd_app)], cwd=cwd_val, capture_output=True, text=True)

        if expect_fail:
            assert r_v.returncode != 0, f"[{label}] --verify-manifest-only unexpectedly passed!"
            assert r_c.returncode != 0, f"[{label}] --check-only unexpectedly passed!"
            assert r_a.returncode != 0, f"[{label}] apply unexpectedly passed!"
            assert_kdir_clean(kd_chk)
            assert_kdir_clean(kd_app)
            neg_3mode += 1
        else:
            assert r_v.returncode == 0, f"[{label}] --verify-manifest-only failed: {r_v.stderr}"
            assert r_c.returncode == 0, f"[{label}] --check-only failed: {r_c.stderr}"
            assert r_a.returncode == 0, f"[{label}] apply failed: {r_a.stderr}"
            assert_kdir_clean(kd_chk)
            pos_3mode += 1
        return kd_app, r_v, r_c, r_a

    # === 11A. P2-R5-1: tier0_sources[] KABI static invariants, uniqueness, content & no-overwrite ===
    # 11A.1 Forbidden dest_relpath targets
    for tag, bad_dest in (
        ("dest_makefile", "Makefile"),
        ("dest_skbuff_h", "include/linux/skbuff.h"),
        ("dest_tcp_bbr_c", "net/ipv4/tcp_bbr.c"),
        ("dest_sch_cake_c", "net/sched/sch_cake.c"),
        ("dest_tun_c", "drivers/net/tun.c"),
        ("dest_kbuild", "net/ipv4/Kbuild"),
        ("dest_kconfig", "net/ipv4/Kconfig"),
        ("dest_include_c", "include/net/evil.c"),
        ("dest_non_c_txt", "net/ipv4/tier0_a.txt"),
    ):
        run_3mode_manifest(
            f"r5_1_{tag}",
            build_manifest_dict(
                tier0_entries=[
                    {
                        "id": "T0-BAD",
                        "source_file": "src/tier0_a.c",
                        "dest_relpath": bad_dest,
                        "module_ko": "kernel/net/ipv4/tier0_a.ko",
                        "sha256": src_a_sha,
                    }
                ]
            ),
        )

    # 11A.2 tier0_sources dest_relpath overlapping with patch-touched .c file
    run_3mode_manifest(
        "r5_1_dest_overlap_patch",
        build_manifest_dict(
            tier0_entries=[
                {
                    "id": "T0-OVL",
                    "source_file": "src/tier0_a.c",
                    "dest_relpath": "net/ipv4/demo.c",
                    "module_ko": "kernel/net/ipv4/demo.ko",
                    "sha256": src_a_sha,
                }
            ]
        ),
    )

    # 11A.3 Duplicate dest_relpath / source_file / module_ko inside tier0_sources + missing/empty/non-str module_ko
    run_3mode_manifest(
        "r5_1_dup_dest",
        build_manifest_dict(
            tier0_entries=[
                {
                    "id": "T0-A",
                    "source_file": "src/tier0_a.c",
                    "dest_relpath": "net/ipv4/tier0_dup.c",
                    "module_ko": "kernel/net/ipv4/tier0_a.ko",
                    "sha256": src_a_sha,
                },
                {
                    "id": "T0-B",
                    "source_file": "src/tier0_b.c",
                    "dest_relpath": "net/ipv4/tier0_dup.c",
                    "module_ko": "kernel/net/ipv4/tier0_b.ko",
                    "sha256": src_b_sha,
                },
            ]
        ),
    )
    run_3mode_manifest(
        "r5_1_dup_source_file",
        build_manifest_dict(
            tier0_entries=[
                {
                    "id": "T0-A",
                    "source_file": "src/tier0_a.c",
                    "dest_relpath": "net/ipv4/tier0_a.c",
                    "module_ko": "kernel/net/ipv4/tier0_a.ko",
                    "sha256": src_a_sha,
                },
                {
                    "id": "T0-B",
                    "source_file": "src/tier0_a.c",
                    "dest_relpath": "net/ipv4/tier0_b.c",
                    "module_ko": "kernel/net/ipv4/tier0_b.ko",
                    "sha256": src_a_sha,
                },
            ]
        ),
    )
    run_3mode_manifest(
        "r5_1_dup_module_ko",
        build_manifest_dict(
            tier0_entries=[
                {
                    "id": "T0-A",
                    "source_file": "src/tier0_a.c",
                    "dest_relpath": "net/ipv4/tier0_a.c",
                    "module_ko": "kernel/net/ipv4/same.ko",
                    "sha256": src_a_sha,
                },
                {
                    "id": "T0-B",
                    "source_file": "src/tier0_b.c",
                    "dest_relpath": "net/ipv4/tier0_b.c",
                    "module_ko": "kernel/net/ipv4/same.ko",
                    "sha256": src_b_sha,
                },
            ]
        ),
    )
    for tag, bad_ko in (("missing_ko", None), ("empty_ko", ""), ("int_ko", 123)):
        entry = {
            "id": "T0-BADKO",
            "source_file": "src/tier0_a.c",
            "dest_relpath": "net/ipv4/tier0_a.c",
            "sha256": src_a_sha,
        }
        if bad_ko is not None:
            entry["module_ko"] = bad_ko
        run_3mode_manifest(f"r5_1_{tag}", build_manifest_dict(tier0_entries=[entry]))

    # 11A.4 dest_relpath pointing to already-existing baseline .c file in kernel_dir (--check-only & apply)
    exist_mpath = repo / "manifest_r5_1_existing_dest.json"
    exist_mpath.write_text(
        json.dumps(
            build_manifest_dict(
                tier0_entries=[
                    {
                        "id": "T0-EXIST",
                        "source_file": "src/tier0_a.c",
                        "dest_relpath": "net/ipv4/existing_base.c",
                        "module_ko": "kernel/net/ipv4/existing_base.ko",
                        "sha256": src_a_sha,
                    }
                ]
            )
        ),
        encoding="utf-8",
    )
    for mode_tag, extra in (("chk", ["--check-only"]), ("app", [])):
        kd_ex = make_kdir(f"r5_1_existing_{mode_tag}")
        r_ex = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--kernel-dir", str(kd_ex), "--manifest", str(exist_mpath)] + extra,
            capture_output=True,
            text=True,
        )
        assert r_ex.returncode != 0, f"[r5_1_existing:{mode_tag}] unexpectedly passed!"
        assert "already exists" in r_ex.stderr or "overwrite" in r_ex.stderr, r_ex.stderr
        assert_kdir_clean(kd_ex)
    neg_2mode_exist += 1

    # 11A.5 Malicious source_file payloads: EXPORT_SYMBOL*, line-continuation/comment bypasses, ctrl, NUL, bad UTF-8
    malicious_sources = [
        ("exp_sym", b"int f(void) { return 0; }\nEXPORT_SYMBOL(evil);\n"),
        ("exp_sym_gpl", b"int f(void) { return 0; }\nEXPORT_SYMBOL_GPL(evil);\n"),
        ("exp_sym_gpl_future", b"int f(void) { return 0; }\nEXPORT_SYMBOL_GPL_FUTURE(evil);\n"),
        ("exp_sym_cont", b"int f(void) { return 0; }\nEXPORT_\\\nSYMBOL_GPL(evil);\n"),
        (
            "exp_sym_str_tricky",
            b'const char *a = "/*";\nEXPORT_\\\nSYMBOL(evil);\nconst char *b = "*/";\n',
        ),
        (
            "exp_sym_linecmt_tricky",
            b"// /*\nEXPORT_\\\nSYMBOL_GPL_FUTURE(evil);\n// */\n",
        ),
        ("ctrl_ff", b"int f(void) { /* \x0c */ return 0; }\n"),
        ("ctrl_u2028", "int f(void) { /* \u2028 */ return 0; }\n".encode("utf-8")),
        ("ctrl_nul", b"int f(void) { return 0; }\x00\n"),
        ("ctrl_bare_cr", b"int f(void) { return 0; }\r\nint g(void) { return 1; }\rint h(void) { return 2; }\n"),
        ("invalid_utf8", b"/* bad utf8 \xff\xfe\x80 */\n"),
    ]
    for tag, payload in malicious_sources:
        sf = repo / f"src/bad_{tag}.c"
        sf.write_bytes(payload)
        ssha = hashlib.sha256(payload).hexdigest()
        run_3mode_manifest(
            f"r5_1_src_{tag}",
            build_manifest_dict(
                tier0_entries=[
                    {
                        "id": f"T0-{tag}",
                        "source_file": f"src/bad_{tag}.c",
                        "dest_relpath": f"net/ipv4/bad_{tag}.c",
                        "module_ko": f"kernel/net/ipv4/bad_{tag}.ko",
                        "sha256": ssha,
                    }
                ]
            ),
        )

    # === 11B. P2-R5-2: Complete kbuild filename blocking (Kbuild*, GNUmakefile, makefile) ===
    for tag, krel in (
        ("root_kbuild", "Kbuild"),
        ("scripts_kbuild_inc", "scripts/Kbuild.include"),
        ("gnumakefile", "GNUmakefile"),
        ("lower_makefile", "makefile"),
        ("subdir_lower_makefile", "net/ipv4/makefile"),
        ("subdir_kbuild", "net/ipv4/Kbuild"),
        ("subdir_gnumakefile_ext", "net/ipv4/gnumakefile.ext"),
    ):
        ptxt = (
            f"diff --git a/{krel} b/{krel}\n"
            f"--- a/{krel}\n"
            f"+++ b/{krel}\n"
            "@@ -1 +1,2 @@\n"
            " # kbuild stub\n"
            "+obj-y += evil.o\n"
        )
        pf = repo / f"patches/r5_2_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        psha = hashlib.sha256(pf.read_bytes()).hexdigest()
        run_3mode_manifest(
            f"r5_2_{tag}",
            build_manifest_dict(
                patch_entries=[
                    {
                        "id": f"T1-R52-{tag}",
                        "group": "tier1-lts",
                        "patch_file": f"patches/r5_2_{tag}.patch",
                        "patch_sha256": psha,
                        "files": [krel],
                        "enabled": True,
                    }
                ]
            ),
        )

    # === 11C. §2.3 Hardening: INDEX_HDR_RE, repo_root symlinks, and manifest top-level metadata ===
    # 11C.1 index 120000 / 160000 and extended mode headers 120000 / 160000
    for tag, hdr_line in (
        ("idx_120000", "index abcdef1..1234567 120000"),
        ("idx_160000", "index abcdef1..1234567 160000"),
        ("new_file_mode_120000", "new file mode 120000"),
        ("new_mode_160000", "new mode 160000"),
    ):
        ptxt = (
            "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
            f"{hdr_line}\n"
            "--- a/net/ipv4/demo.c\n"
            "+++ b/net/ipv4/demo.c\n"
            "@@ -1,4 +1,4 @@\n"
            " int demo(void)\n"
            " {\n"
            "-\treturn 0;\n"
            "+\treturn 1;\n"
            " }\n"
        )
        pf = repo / f"patches/r5_3_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        psha = hashlib.sha256(pf.read_bytes()).hexdigest()
        run_3mode_manifest(
            f"r5_3_{tag}",
            build_manifest_dict(
                patch_entries=[
                    {
                        "id": f"T1-R53-{tag}",
                        "group": "tier1-lts",
                        "patch_file": f"patches/r5_3_{tag}.patch",
                        "patch_sha256": psha,
                        "files": ["net/ipv4/demo.c"],
                        "enabled": True,
                    }
                ]
            ),
        )

    # 11C.2 repo_root symlink escapes: patch_file, source_file, and manifest (relative + in-repo + tools/)
    outside_r5 = work / "r5_outside"
    outside_r5.mkdir(parents=True)
    ext_patch = outside_r5 / "ext.patch"
    ext_patch.write_text(valid_demo_diff, encoding="utf-8")
    ext_src = outside_r5 / "ext_src.c"
    ext_src.write_text(valid_src_text, encoding="utf-8")
    ext_manifest_target = outside_r5 / "target_manifest.json"
    ext_manifest_target.write_text(json.dumps(build_manifest_dict()), encoding="utf-8")

    sym_patch = repo / "patches/sym_demo.patch"
    os.symlink(str(ext_patch), str(sym_patch))
    run_3mode_manifest(
        "r5_3_sym_patch_file",
        build_manifest_dict(
            patch_entries=[
                {
                    "id": "T1-SYMP",
                    "group": "tier1-lts",
                    "patch_file": "patches/sym_demo.patch",
                    "patch_sha256": valid_demo_psha,
                    "files": ["net/ipv4/demo.c"],
                    "enabled": True,
                }
            ]
        ),
    )

    sym_src = repo / "src/sym_tier0.c"
    os.symlink(str(ext_src), str(sym_src))
    run_3mode_manifest(
        "r5_3_sym_source_file",
        build_manifest_dict(
            tier0_entries=[
                {
                    "id": "T0-SYMS",
                    "source_file": "src/sym_tier0.c",
                    "dest_relpath": "net/ipv4/tier0_sym.c",
                    "module_ko": "kernel/net/ipv4/tier0_sym.ko",
                    "sha256": src_a_sha,
                }
            ]
        ),
    )

    # Manifest symlink variants (relative to repo_root, cwd=repo, abs inside repo, tools/ without --repo-root, symdir)
    sym_m_root = repo / "sym_manifest.json"
    os.symlink(str(ext_manifest_target), str(sym_m_root))
    run_3mode_manifest(
        "r5_3_sym_manifest_rel_reporoot",
        {},
        manifest_path_override=sym_m_root,
        manifest_arg_override="sym_manifest.json",
    )
    run_3mode_manifest(
        "r5_3_sym_manifest_rel_cwd",
        {},
        manifest_path_override=sym_m_root,
        cwd_override=repo,
        manifest_arg_override="sym_manifest.json",
    )
    run_3mode_manifest(
        "r5_3_sym_manifest_abs_in_repo",
        {},
        manifest_path_override=sym_m_root,
        manifest_arg_override=str(sym_m_root),
    )
    sym_m_tools = repo / "tools/sym_manifest.json"
    os.symlink(str(ext_manifest_target), str(sym_m_tools))
    run_3mode_manifest(
        "r5_3_sym_manifest_tools_no_root",
        {},
        manifest_path_override=sym_m_tools,
        manifest_arg_override=str(sym_m_tools),
        omit_repo_root=True,
    )
    sym_dir = repo / "symdir"
    os.symlink(str(outside_r5), str(sym_dir))
    run_3mode_manifest(
        "r5_3_sym_manifest_parent_dir",
        {},
        manifest_path_override=sym_dir / "target_manifest.json",
        manifest_arg_override=str(sym_dir / "target_manifest.json"),
    )

    # 11C.3 Manifest top-level metadata hardening
    # Duplicate patch id
    run_3mode_manifest(
        "r5_3_dup_patch_id",
        build_manifest_dict(
            patch_entries=[
                {
                    "id": "T1-DUP",
                    "group": "tier1-lts",
                    "patch_file": "patches/r5_valid_demo.patch",
                    "patch_sha256": valid_demo_psha,
                    "files": ["net/ipv4/demo.c"],
                    "enabled": True,
                },
                {
                    "id": "T1-DUP",
                    "group": "tier1-lts",
                    "patch_file": "patches/r5_valid_demo2.patch",
                    "patch_sha256": valid_demo2_psha,
                    "files": ["net/ipv4/demo2.c"],
                    "enabled": True,
                },
            ]
        ),
    )
    # Duplicate patch_file
    run_3mode_manifest(
        "r5_3_dup_patch_file",
        build_manifest_dict(
            patch_entries=[
                {
                    "id": "T1-PF1",
                    "group": "tier1-lts",
                    "patch_file": "patches/r5_valid_demo.patch",
                    "patch_sha256": valid_demo_psha,
                    "files": ["net/ipv4/demo.c"],
                    "enabled": True,
                },
                {
                    "id": "T1-PF2",
                    "group": "tier1-lts",
                    "patch_file": "patches/r5_valid_demo.patch",
                    "patch_sha256": valid_demo_psha,
                    "files": ["net/ipv4/demo.c"],
                    "enabled": True,
                },
            ]
        ),
    )

    # Non-64-lowercase-hex sha256 across patch_sha256, tier0_sources[].sha256, and bundle_sha256
    bad_shas = [
        ("upper", valid_demo_psha.upper()),
        ("short63", valid_demo_psha[:-1]),
        ("long65", valid_demo_psha + "0"),
        ("nonhex", "g" + valid_demo_psha[1:]),
        ("nonstr", 123456),
    ]
    for tag, bad_sha in bad_shas:
        run_3mode_manifest(
            f"r5_3_bad_psha_{tag}",
            build_manifest_dict(mutator=lambda m, v=bad_sha: m["patches"][0].__setitem__("patch_sha256", v)),
        )
        run_3mode_manifest(
            f"r5_3_bad_ssha_{tag}",
            build_manifest_dict(mutator=lambda m, v=bad_sha: m["tier0_sources"][0].__setitem__("sha256", v)),
        )
        run_3mode_manifest(
            f"r5_3_bad_bsha_{tag}",
            build_manifest_dict(mutator=lambda m, v=bad_sha: m.__setitem__("bundle_sha256", v)),
        )

    # bundle_sha8 mismatch & non-str
    run_3mode_manifest(
        "r5_3_bsha8_mismatch",
        build_manifest_dict(mutator=lambda m: m.__setitem__("bundle_sha8", "deadbeef")),
    )
    run_3mode_manifest(
        "r5_3_bsha8_nonstr",
        build_manifest_dict(mutator=lambda m: m.__setitem__("bundle_sha8", 12345678)),
    )

    # sublevel_lock != 294 & non-int / bool
    for tag, bad_sl in (("295", 295), ("325", 325), ("bool_true", True), ("str_294", "294")):
        run_3mode_manifest(
            f"r5_3_sublevel_{tag}",
            build_manifest_dict(mutator=lambda m, v=bad_sl: m.__setitem__("sublevel_lock", v)),
        )

    # total_patches != len(enabled_patches), bool True, and missing
    run_3mode_manifest(
        "r5_3_counts_tp_mismatch",
        build_manifest_dict(mutator=lambda m: m["counts"].__setitem__("total_patches", 2)),
    )
    run_3mode_manifest(
        "r5_3_counts_tp_bool",
        build_manifest_dict(mutator=lambda m: m["counts"].__setitem__("total_patches", True)),
    )
    run_3mode_manifest(
        "r5_3_top_tp_mismatch",
        build_manifest_dict(mutator=lambda m: m.__setitem__("total_patches", 2)),
    )
    run_3mode_manifest(
        "r5_3_top_tp_bool",
        build_manifest_dict(mutator=lambda m: m.__setitem__("total_patches", True)),
    )
    run_3mode_manifest(
        "r5_3_missing_tp",
        build_manifest_dict(mutator=lambda m: m.pop("counts", None)),
    )

    # === 11D. Positive regressions (all 3 modes PASS + external /tmp manifest + real repo manifest) ===
    # 11D.1 Valid 3-patch (index 100644 + index 100755 + mode-less index) + 2 tier0_sources
    modeless_diff = (
        "diff --git a/net/ipv4/demo3.c b/net/ipv4/demo3.c\n"
        "index 5555555..6666666\n"
        "--- a/net/ipv4/demo3.c\n"
        "+++ b/net/ipv4/demo3.c\n"
        "@@ -1,4 +1,4 @@\n"
        " int demo3(void)\n"
        " {\n"
        "-\treturn 3;\n"
        "+\treturn 4;\n"
        " }\n"
    )
    p_modeless = repo / "patches/r5_pos_modeless.patch"
    p_modeless.write_text(modeless_diff, encoding="utf-8")
    p_modeless_sha = hashlib.sha256(p_modeless.read_bytes()).hexdigest()

    pos_manifest = build_manifest_dict(
        patch_entries=[
            {
                "id": "T1-POS1",
                "group": "tier1-lts",
                "patch_file": "patches/r5_valid_demo.patch",
                "patch_sha256": valid_demo_psha,
                "files": ["net/ipv4/demo.c"],
                "enabled": True,
            },
            {
                "id": "T1-POS2",
                "group": "tier1-lts",
                "patch_file": "patches/r5_valid_demo2.patch",
                "patch_sha256": valid_demo2_psha,
                "files": ["net/ipv4/demo2.c"],
                "enabled": True,
            },
            {
                "id": "T1-POS3",
                "group": "tier1-lts",
                "patch_file": "patches/r5_pos_modeless.patch",
                "patch_sha256": p_modeless_sha,
                "files": ["net/ipv4/demo3.c"],
                "enabled": True,
            },
        ],
        tier0_entries=[
            {
                "id": "T0-POS-A",
                "source_file": "src/tier0_a.c",
                "dest_relpath": "net/ipv4/tier0_a.c",
                "module_ko": "kernel/net/ipv4/tier0_a.ko",
                "sha256": src_a_sha,
            },
            {
                "id": "T0-POS-B",
                "source_file": "src/tier0_b.c",
                "dest_relpath": "net/ipv4/tier0_b.c",
                "module_ko": "kernel/net/ipv4/tier0_b.ko",
                "sha256": src_b_sha,
            },
        ],
    )
    kd_pos, r_v_pos, _, r_a_pos = run_3mode_manifest("r5_pos_full", pos_manifest, expect_fail=False)
    v_sum = json.loads(r_v_pos.stdout)
    a_sum = json.loads(r_a_pos.stdout)
    assert v_sum["unique_files_modified"] == 5, v_sum
    assert a_sum["unique_files_modified"] == 5 and a_sum["tier0_sources_copied"] == 2, a_sum
    assert (kd_pos / "net/ipv4/tier0_a.c").read_bytes() == src_a.read_bytes()
    assert (kd_pos / "net/ipv4/tier0_b.c").read_bytes() == src_b.read_bytes()
    assert "return 1;" in (kd_pos / "net/ipv4/demo.c").read_text(encoding="utf-8")
    assert "return 3;" in (kd_pos / "net/ipv4/demo2.c").read_text(encoding="utf-8")
    assert "return 4;" in (kd_pos / "net/ipv4/demo3.c").read_text(encoding="utf-8")

    # 11D.2 Positive external /tmp manifest outside repo_root (macOS /tmp -> /private/tmp compat)
    ext_tmp_dir = Path(tempfile.mkdtemp(prefix="bt10_r5_ext_", dir="/tmp"))
    try:
        ext_tmp_manifest = ext_tmp_dir / "external_manifest.json"
        ext_tmp_manifest.write_text(json.dumps(pos_manifest), encoding="utf-8")
        # Deliberately pass lexical "/tmp/..." path (not /private/tmp) to exercise macOS /tmp symlink
        lexical_tmp_arg = "/tmp/" + ext_tmp_dir.name + "/external_manifest.json"
        run_3mode_manifest(
            "r5_pos_ext_tmp_manifest",
            pos_manifest,
            expect_fail=False,
            manifest_path_override=ext_tmp_manifest,
            manifest_arg_override=lexical_tmp_arg,
        )
    finally:
        shutil.rmtree(ext_tmp_dir, ignore_errors=True)

    # 11D.3 Real repository manifest --verify-manifest-only Exit 0
    r_real = sp.run(
        [sys.executable, str(applier_path), "--verify-manifest-only"],
        capture_output=True,
        text=True,
    )
    assert r_real.returncode == 0, f"Real repo --verify-manifest-only failed: {r_real.stderr}"
    real_sum = json.loads(r_real.stdout)
    assert real_sum["status"] == "PASS" and real_sum["total_patches"] == 161
    assert real_sum["tier0_sources_verified"] == 2 and real_sum["invariants_passed"] is True

    total_neg = neg_3mode + neg_2mode_exist
    print(
        f"[PASS] 11. P2-R5-1/2 & §2.3 ultimate static guards: tier0_sources KABI/EXPORT_SYMBOL/no-overwrite, "
        f"Kbuild*/GNUmakefile/makefile, index 100644|100755, repo_root symlinks, and manifest metadata "
        f"({neg_3mode}/{neg_3mode} 3-mode + {neg_2mode_exist}/{neg_2mode_exist} 2-mode overwrite = "
        f"{total_neg}/{total_neg} blocked + {pos_3mode} 3-mode positive & real manifest PASS)"
    )


def test_r6_closed_whitelist_defenses(work: Path):
    """Stage R6-BE (Suite 12): Verify pure closed-whitelist target admission &
    tier0_sources net/ipv4/*.c lock (3A P2-R6-1 / 3B P2-R6-2), 3-view no-leading-\\b
    export / ksymtab / token-paste detection (3A P2-R6-2 / 3B P2-R6-1), and closed JSON
    schema with strict Python types, duplicate-key rejection, mandatory True security
    switches, and zero uncaught Traceback / KeyError / TypeError (3A P2-R6-3 / 3B P3-R6-1)
    across --verify-manifest-only, --check-only, and isolated real apply modes."""
    applier_path = TOOLS / "apply-bt10-kernel-patches.py"
    applier_bytes = applier_path.read_bytes()
    applier_src = applier_bytes.decode("utf-8")
    assert b"\r" not in applier_bytes, "apply-bt10-kernel-patches.py must be pure LF (CRLF=0)"
    assert "splitlines" not in applier_src, "splitlines() forbidden in apply-bt10-kernel-patches.py"
    assert r"\d" not in applier_src, "Unicode \\d escape forbidden in apply-bt10-kernel-patches.py"
    assert "isinstance" not in applier_src, "isinstance() forbidden in apply-bt10-kernel-patches.py (use strict type(v) is ...)"

    base_manifest = json.loads((TOOLS / "bt10-kernel-patches.json").read_text(encoding="utf-8"))

    repo = work / "r6_repo"
    (repo / "patches").mkdir(parents=True)
    (repo / "src").mkdir(parents=True)

    clean_src_text = "/* r6 clean tier0 source */\nstatic int r6_demo(void) { return 0; }\n"
    clean_src = repo / "src/tier0_r6_clean.c"
    clean_src.write_text(clean_src_text, encoding="utf-8")
    clean_src_sha = hashlib.sha256(clean_src.read_bytes()).hexdigest()

    makefile_orig = (
        "# SPDX-License-Identifier: GPL-2.0\n"
        "VERSION = 4\nPATCHLEVEL = 19\nSUBLEVEL = 294\nEXTRAVERSION =\n"
    )
    demo_orig = (
        "int r6_fn(void)\n"
        "{\n"
        "\treturn 0;\n"
        "}\n"
    )
    ctx_export_orig = (
        "int r6_ctx_fn(void)\n"
        "{\n"
        "\treturn 0;\n"
        "}\n"
        "EXPORT_SYMBOL_GPL(r6_ctx_fn);\n"
    )
    splice_ctx_orig = (
        "int r6_splice_ctx(void)\n"
        "{\n"
        "\treturn 0;\n"
        "}\n"
        "EXPORT_\\\n"
        "int r6_mid = 0;\n"
        "SYMBOL_GPL(r6_splice_ctx);\n"
    )
    splice_cmt_orig = (
        "int r6_cmt_ctx(void)\n"
        "{\n"
        "\treturn 0;\n"
        "}\n"
        "EXPORT_/*\n"
        "*/int r6_after_cmt = 0;\n"
    )

    non_allowlisted_targets = [
        ("scripts_subarch_include", "scripts/subarch.include", "SUBARCH := arm\n", "SUBLEVEL = 295\n", ("kbuild allowlist", "closed target whitelist")),
        ("arch_arm_kconfig_nommu", "arch/arm/Kconfig-nommu", "# nommu\n", "config EVIL\n", ("kbuild allowlist",)),
        ("arch_x86_makefile_32_cpu", "arch/x86/Makefile_32.cpu", "# cpu\n", "cflags-y += -O0\n", ("kbuild allowlist",)),
        ("arch_um_makefile_os_linux", "arch/um/Makefile-os-Linux", "# um\n", "obj-y += evil.o\n", ("kbuild allowlist",)),
        ("wireguard_debug_mk", "net/wireguard/tests/debug.mk", "# wg\n", "obj-y += evil.o\n", ("kbuild allowlist", "frozen =m")),
        ("arch_arm_entry_armv_S", "arch/arm/kernel/entry-armv.S", "/* asm */\n", "nop\n", ("closed target whitelist",)),
        ("scripts_mod_modpost_c", "scripts/mod/modpost.c", "int mp(void) { return 0; }\n", "int mp(void) { return 1; }\n", ("forbidden directory",)),
        ("tools_objtool_check_c", "tools/objtool/check.c", "int ot(void) { return 0; }\n", "int ot(void) { return 1; }\n", ("forbidden directory",)),
        ("arch_arm_boot_misc_c", "arch/arm/boot/compressed/misc.c", "int bm(void) { return 0; }\n", "int bm(void) { return 1; }\n", ("arch/*/boot",)),
        ("net_ipv4_foo_lds_S", "net/ipv4/foo.lds.S", "/* lds */\n", "SECTIONS {}\n", ("kbuild allowlist",)),
        ("root_build_file", "Build", "# build\n", "obj-y += evil.o\n", ("kbuild allowlist",)),
        ("net_ipv4_bar_mak", "net/ipv4/bar.mak", "# mak\n", "obj-y += evil.o\n", ("kbuild allowlist",)),
        ("root_bare_c", "evil_root.c", "int r(void) { return 0; }\n", "int r(void) { return 1; }\n", ("kernel root",)),
        ("include_net_evil_c", "include/net/evil.c", "int ic(void) { return 0; }\n", "int ic(void) { return 1; }\n", ("forbidden directory",)),
        ("scripts_evil_sh", "scripts/evil.sh", "#!/bin/sh\n", "exit 1\n", ("closed target whitelist",)),
        ("defconfig_file", "arch/arm/configs/defconfig", "# cfg\n", "CONFIG_EVIL=y\n", ("closed target whitelist",)),
    ]

    kdir_seq = 0

    def make_kdir(tag: str) -> Path:
        nonlocal kdir_seq
        kdir_seq += 1
        kd = work / f"r6_kdir_{kdir_seq:03d}_{tag}"
        (kd / "net/ipv4").mkdir(parents=True, exist_ok=True)
        (kd / "Makefile").write_text(makefile_orig, encoding="utf-8")
        (kd / "net/ipv4/demo.c").write_text(demo_orig, encoding="utf-8")
        (kd / "net/ipv4/ctx_export.c").write_text(ctx_export_orig, encoding="utf-8")
        (kd / "net/ipv4/splice_ctx.c").write_text(splice_ctx_orig, encoding="utf-8")
        (kd / "net/ipv4/splice_cmt.c").write_text(splice_cmt_orig, encoding="utf-8")
        for _, rel, orig_txt, _, _ in non_allowlisted_targets:
            p = kd / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(orig_txt, encoding="utf-8")
        return kd

    def assert_kdir_clean(kd: Path):
        assert (kd / "Makefile").read_text(encoding="utf-8") == makefile_orig
        assert (kd / "net/ipv4/demo.c").read_text(encoding="utf-8") == demo_orig
        assert (kd / "net/ipv4/ctx_export.c").read_text(encoding="utf-8") == ctx_export_orig
        assert (kd / "net/ipv4/splice_ctx.c").read_text(encoding="utf-8") == splice_ctx_orig
        assert (kd / "net/ipv4/splice_cmt.c").read_text(encoding="utf-8") == splice_cmt_orig
        for _, rel, orig_txt, _, _ in non_allowlisted_targets:
            assert (kd / rel).read_text(encoding="utf-8") == orig_txt, f"File mutated on reject: {rel}"

    valid_demo_diff = (
        "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
        "--- a/net/ipv4/demo.c\n"
        "+++ b/net/ipv4/demo.c\n"
        "@@ -1,4 +1,4 @@\n"
        " int r6_fn(void)\n"
        " {\n"
        "-\treturn 0;\n"
        "+\treturn 1;\n"
        " }\n"
    )
    valid_demo_pf = repo / "patches/r6_valid_demo.patch"
    valid_demo_pf.write_text(valid_demo_diff, encoding="utf-8")
    valid_demo_sha = hashlib.sha256(valid_demo_pf.read_bytes()).hexdigest()

    def base_patch_entry():
        return {
            "id": "T1-R600",
            "group": "tier1-lts",
            "patch_file": "patches/r6_valid_demo.patch",
            "patch_sha256": valid_demo_sha,
            "files": ["net/ipv4/demo.c"],
            "enabled": True,
        }

    def base_tier0_entry():
        return {
            "id": "T0-R6-CLEAN",
            "source_file": "src/tier0_r6_clean.c",
            "dest_relpath": "net/ipv4/tier0_r6_clean.c",
            "module_ko": "kernel/net/ipv4/tier0_r6_clean.ko",
            "sha256": clean_src_sha,
        }

    def assert_controlled_reject(proc, label: str, mode: str, expected_substrings):
        combined = proc.stdout + "\n" + proc.stderr
        assert proc.returncode != 0, f"[{label}:{mode}] unexpectedly returned 0!"
        assert "Traceback (most recent call last):" not in combined, (
            f"[{label}:{mode}] uncaught Python Traceback:\n{combined}"
        )
        assert "KeyError" not in combined, f"[{label}:{mode}] uncaught KeyError:\n{combined}"
        assert "TypeError" not in combined, f"[{label}:{mode}] uncaught TypeError:\n{combined}"
        assert "ERROR:" in proc.stderr, f"[{label}:{mode}] missing 'ERROR:' diagnostic:\n{proc.stderr}"
        if expected_substrings:
            assert any(sub in proc.stderr for sub in expected_substrings), (
                f"[{label}:{mode}] stderr missing expected reason {expected_substrings!r}:\n{proc.stderr}"
            )

    r6_neg_count = 0

    def run_3mode_raw_manifest(
        label: str,
        raw_manifest_text: str,
        expected_substrings=(),
        expect_fail: bool = True,
    ):
        nonlocal r6_neg_count
        mpath = repo / f"manifest_r6_{label}.json"
        mpath.write_text(raw_manifest_text, encoding="utf-8")

        base_cmd = [
            sys.executable,
            str(applier_path),
            "--repo-root",
            str(repo),
            "--manifest",
            str(mpath),
        ]
        r_v = sp.run(base_cmd + ["--verify-manifest-only"], capture_output=True, text=True)
        kd_chk = make_kdir(f"{label}_chk")
        r_c = sp.run(
            base_cmd + ["--kernel-dir", str(kd_chk), "--check-only"],
            capture_output=True,
            text=True,
        )
        kd_app = make_kdir(f"{label}_app")
        r_a = sp.run(
            base_cmd + ["--kernel-dir", str(kd_app)],
            capture_output=True,
            text=True,
        )

        if expect_fail:
            assert_controlled_reject(r_v, label, "verify-manifest-only", expected_substrings)
            assert_controlled_reject(r_c, label, "check-only", expected_substrings)
            assert_controlled_reject(r_a, label, "apply", expected_substrings)
            assert_kdir_clean(kd_chk)
            assert_kdir_clean(kd_app)
            r6_neg_count += 1
        else:
            assert r_v.returncode == 0, f"[{label}:verify-manifest-only] failed: {r_v.stderr}"
            assert r_c.returncode == 0, f"[{label}:check-only] failed: {r_c.stderr}"
            assert r_a.returncode == 0, f"[{label}:apply] failed: {r_a.stderr}"
            assert_kdir_clean(kd_chk)
        return kd_app

    def run_3mode_dict(label: str, m_dict: dict, expected_substrings=(), expect_fail: bool = True):
        return run_3mode_raw_manifest(
            label,
            json.dumps(m_dict),
            expected_substrings=expected_substrings,
            expect_fail=expect_fail,
        )

    # === 12A. P2-R6-1 / 3B P2-R6-2: Closed target whitelist (patches + tier0_sources) ===
    for tag, rel, orig_txt, new_txt, exp_subs in non_allowlisted_targets:
        ptxt = (
            f"diff --git a/{rel} b/{rel}\n"
            f"--- a/{rel}\n"
            f"+++ b/{rel}\n"
            "@@ -1 +1 @@\n"
            f"-{orig_txt.rstrip(chr(10))}\n"
            f"+{new_txt.rstrip(chr(10))}\n"
        )
        pf = repo / f"patches/r6_1_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        psha = hashlib.sha256(pf.read_bytes()).hexdigest()
        m = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[
                {
                    "id": f"T1-R61-{tag}",
                    "group": "tier1-lts",
                    "patch_file": f"patches/r6_1_{tag}.patch",
                    "patch_sha256": psha,
                    "files": [rel],
                    "enabled": True,
                }
            ],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r6-test",
        )
        run_3mode_dict(f"target_{tag}", m, expected_substrings=exp_subs)

    for tag, bad_dest in (
        ("scripts_evil", "scripts/evil.c"),
        ("tools_evil", "tools/evil.c"),
        ("include_net_evil", "include/net/evil.c"),
        ("net_ipv6_evil", "net/ipv6/evil.c"),
        ("net_ipv4_sub_evil", "net/ipv4/sub/evil.c"),
        ("net_ipv4_makefile_c", "net/ipv4/Makefile.c"),
        ("upper_net_ipv4_evil", "NET/ipv4/evil.c"),
    ):
        t0 = base_tier0_entry()
        t0["dest_relpath"] = bad_dest
        m = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[base_patch_entry()],
            tier0_entries=[t0],
            kpatch_tag="bt10-r6-test",
        )
        run_3mode_dict(
            f"t0_dest_{tag}",
            m,
            expected_substrings=("net/ipv4/<name>.c", "kbuild file", "header path"),
        )

    # === 12B. P2-R6-2 / 3B P2-R6-1: 3-view no-leading-\b export / ksymtab / paste detection ===
    export_vectors = [
        ("dunder_export_symbol", "__EXPORT_SYMBOL(r6_fn, \"\");"),
        ("triple_export_symbol", "___EXPORT_SYMBOL(r6_fn, \"\");"),
        ("export_unused_symbol", "EXPORT_UNUSED_SYMBOL(r6_fn);"),
        ("export_unused_symbol_gpl", "EXPORT_UNUSED_SYMBOL_GPL(r6_fn);"),
        ("if0_apostrophe_cont", "#if 0\n don't \n#endif\nEXPORT_\\\nSYMBOL_GPL(r6_fn);"),
        ("linecmt_quote_open_cont", "// ' /*\nEXPORT_\\\nSYMBOL_GPL(r6_fn);"),
        ("inline_block_comment_split", "EXPORT_/* comment */SYMBOL(r6_fn);"),
        ("multiline_block_comment_split", "EXPORT_/*\n...\n*/SYMBOL_GPL(r6_fn);"),
        ("trigraph_cont", "EXPORT_??/\nSYMBOL_GPL(r6_fn);"),
        ("ksymtab_section", "static const char s[] __section(\"___ksymtab+evil\") = \"x\";"),
        ("ksymtab_strings", "static const char ks[] = \"ksymtab_strings\";"),
        ("kcrctab_token", "static const char kc[] = \"kcrctab\";"),
        ("paste_exp_ort", "#define EVIL_P1 EXP##ORT_SYMBOL(r6_fn)"),
        ("paste_export_sym", "#define EVIL_P2 EXPORT_##SYMBOL(r6_fn)"),
    ]

    for tag, snippet in export_vectors:
        # (a) Inject into tier0_sources .c file
        src_body = f"/* r6 export test {tag} */\nstatic int r6_fn(void) {{ return 0; }}\n{snippet}\n"
        sf = repo / f"src/r6_exp_{tag}.c"
        sf.write_text(src_body, encoding="utf-8")
        ssha = hashlib.sha256(sf.read_bytes()).hexdigest()
        m_t0 = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[base_patch_entry()],
            tier0_entries=[
                {
                    "id": f"T0-EXP-{tag}",
                    "source_file": f"src/r6_exp_{tag}.c",
                    "dest_relpath": f"net/ipv4/r6_exp_{tag}.c",
                    "module_ko": f"kernel/net/ipv4/r6_exp_{tag}.ko",
                    "sha256": ssha,
                }
            ],
            kpatch_tag="bt10-r6-test",
        )
        run_3mode_dict(f"t0_exp_{tag}", m_t0, expected_substrings=("EXPORT_SYMBOL delta forbidden",))

        # (b) Inject into .patch hunk '+' lines
        plus_lines = snippet.split("\n")
        new_cnt = 4 + len(plus_lines)
        ptxt = (
            "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
            "--- a/net/ipv4/demo.c\n"
            "+++ b/net/ipv4/demo.c\n"
            f"@@ -1,4 +1,{new_cnt} @@\n"
            " int r6_fn(void)\n"
            " {\n"
            " \treturn 0;\n"
            " }\n"
            + "".join(f"+{ln}\n" for ln in plus_lines)
        )
        pf = repo / f"patches/r6_exp_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        psha = hashlib.sha256(pf.read_bytes()).hexdigest()
        m_p = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[
                {
                    "id": f"T1-EXP-{tag}",
                    "group": "tier1-lts",
                    "patch_file": f"patches/r6_exp_{tag}.patch",
                    "patch_sha256": psha,
                    "files": ["net/ipv4/demo.c"],
                    "enabled": True,
                }
            ],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r6-test",
        )
        run_3mode_dict(f"patch_exp_{tag}", m_p, expected_substrings=("EXPORT_SYMBOL delta forbidden",))

    # (c) Patch hunk multi-line +EXPORT_\ + +SYMBOL_GPL(...) and cross-context+add splices
    hunk_splice_cases = [
        (
            "hunk_multiline_plus_cont",
            "net/ipv4/demo.c",
            "diff --git a/net/ipv4/demo.c b/net/ipv4/demo.c\n"
            "--- a/net/ipv4/demo.c\n"
            "+++ b/net/ipv4/demo.c\n"
            "@@ -1,4 +1,6 @@\n"
            " int r6_fn(void)\n"
            " {\n"
            " \treturn 0;\n"
            " }\n"
            "+EXPORT_\\\n"
            "+SYMBOL_GPL(r6_fn);\n",
        ),
        (
            "hunk_ctx_plus_cont_splice",
            "net/ipv4/splice_ctx.c",
            "diff --git a/net/ipv4/splice_ctx.c b/net/ipv4/splice_ctx.c\n"
            "--- a/net/ipv4/splice_ctx.c\n"
            "+++ b/net/ipv4/splice_ctx.c\n"
            "@@ -4,4 +4,4 @@\n"
            " }\n"
            " EXPORT_\\\n"
            "-int r6_mid = 0;\n"
            "+SYMBOL_GPL(r6_splice_ctx);\n"
            " SYMBOL_GPL(r6_splice_ctx);\n",
        ),
        (
            "hunk_ctx_delete_mid_splice",
            "net/ipv4/splice_ctx.c",
            "diff --git a/net/ipv4/splice_ctx.c b/net/ipv4/splice_ctx.c\n"
            "--- a/net/ipv4/splice_ctx.c\n"
            "+++ b/net/ipv4/splice_ctx.c\n"
            "@@ -4,4 +4,3 @@\n"
            " }\n"
            " EXPORT_\\\n"
            "-int r6_mid = 0;\n"
            " SYMBOL_GPL(r6_splice_ctx);\n",
        ),
        (
            "hunk_ctx_plus_comment_splice",
            "net/ipv4/splice_cmt.c",
            "diff --git a/net/ipv4/splice_cmt.c b/net/ipv4/splice_cmt.c\n"
            "--- a/net/ipv4/splice_cmt.c\n"
            "+++ b/net/ipv4/splice_cmt.c\n"
            "@@ -4,3 +4,3 @@\n"
            " }\n"
            " EXPORT_/*\n"
            "-*/int r6_after_cmt = 0;\n"
            "+*/SYMBOL_GPL(r6_cmt_ctx);\n",
        ),
        (
            "hunk_comment_out_ctx_export",
            "net/ipv4/ctx_export.c",
            "diff --git a/net/ipv4/ctx_export.c b/net/ipv4/ctx_export.c\n"
            "--- a/net/ipv4/ctx_export.c\n"
            "+++ b/net/ipv4/ctx_export.c\n"
            "@@ -2,4 +2,6 @@\n"
            " {\n"
            " \treturn 0;\n"
            " }\n"
            "+/*\n"
            " EXPORT_SYMBOL_GPL(r6_ctx_fn);\n"
            "+*/\n",
        ),
    ]
    for tag, rel, ptxt in hunk_splice_cases:
        pf = repo / f"patches/r6_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        psha = hashlib.sha256(pf.read_bytes()).hexdigest()
        m_hs = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[
                {
                    "id": f"T1-HS-{tag}",
                    "group": "tier1-lts",
                    "patch_file": f"patches/r6_{tag}.patch",
                    "patch_sha256": psha,
                    "files": [rel],
                    "enabled": True,
                }
            ],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r6-test",
        )
        run_3mode_dict(tag, m_hs, expected_substrings=("EXPORT_SYMBOL delta forbidden",))

    # === 12C. P2-R6-3 / 3B P3-R6-1: Closed JSON schema, strict types, dup keys, zero Traceback ===
    def make_valid_r6_dict(mutator=None) -> dict:
        return build_closed_schema_manifest(
            base_manifest,
            patch_entries=[base_patch_entry()],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r6-test",
            mutator=mutator,
        )

    # 12C.1 Strict int checks on schema_version, frozen_ko_count, sublevel_lock, counts.total_patches
    for field_name in ("schema_version", "frozen_ko_count", "sublevel_lock"):
        for vtag, bad_val in (("bool_true", True), ("int_999", 999), ("str_1", "1")):
            run_3mode_dict(
                f"schema_{field_name}_{vtag}",
                make_valid_r6_dict(lambda m, k=field_name, v=bad_val: m.__setitem__(k, v)),
                expected_substrings=(field_name,),
            )
        run_3mode_dict(
            f"schema_{field_name}_missing",
            make_valid_r6_dict(lambda m, k=field_name: m.pop(k, None)),
            expected_substrings=("missing required key", field_name),
        )

    for vtag, bad_val in (("bool_true", True), ("int_999", 999), ("str_1", "1")):
        run_3mode_dict(
            f"schema_counts_tp_{vtag}",
            make_valid_r6_dict(lambda m, v=bad_val: m["counts"].__setitem__("total_patches", v)),
            expected_substrings=("total_patches",),
        )
        run_3mode_dict(
            f"schema_top_tp_{vtag}",
            make_valid_r6_dict(lambda m, v=bad_val: m.__setitem__("total_patches", v)),
            expected_substrings=("unknown extra key", "total_patches"),
        )
    run_3mode_dict(
        "schema_counts_tp_missing",
        make_valid_r6_dict(lambda m: m["counts"].pop("total_patches", None)),
        expected_substrings=("missing required key", "total_patches"),
    )

    # 12C.2 Security switch tampering (False / unknown lock_sublevel)
    for sw in (
        "forbid_export_symbol_delta",
        "forbid_makefile_sublevel_change",
        "forbid_existing_ko_source_change",
    ):
        run_3mode_dict(
            f"schema_inv_{sw}_false",
            make_valid_r6_dict(lambda m, k=sw: m["invariants"].__setitem__(k, False)),
            expected_substrings=(sw, "must be bool True"),
        )
    run_3mode_dict(
        "schema_inv_lock_sublevel_false",
        make_valid_r6_dict(lambda m: m["invariants"].__setitem__("lock_sublevel", False)),
        expected_substrings=("unknown extra key", "lock_sublevel"),
    )

    # 12C.3 Unknown extra fields at root, counts, invariants, patches[0], tier0_sources[0]
    run_3mode_dict(
        "schema_extra_root",
        make_valid_r6_dict(lambda m: m.__setitem__("unexpected_root_field", 1)),
        expected_substrings=("unknown extra key", "unexpected_root_field"),
    )
    run_3mode_dict(
        "schema_extra_counts",
        make_valid_r6_dict(lambda m: m["counts"].__setitem__("unexpected_count", 1)),
        expected_substrings=("unknown extra key", "unexpected_count"),
    )
    run_3mode_dict(
        "schema_extra_invariants",
        make_valid_r6_dict(lambda m: m["invariants"].__setitem__("unexpected_inv", True)),
        expected_substrings=("unknown extra key", "unexpected_inv"),
    )
    run_3mode_dict(
        "schema_extra_patch0",
        make_valid_r6_dict(lambda m: m["patches"][0].__setitem__("unexpected_patch_key", "x")),
        expected_substrings=("unknown extra key", "unexpected_patch_key"),
    )
    run_3mode_dict(
        "schema_extra_tier0_0",
        make_valid_r6_dict(lambda m: m["tier0_sources"][0].__setitem__("unexpected_t0_key", "x")),
        expected_substrings=("unknown extra key", "unexpected_t0_key"),
    )

    # 12C.4 Missing 'id' in patches[0] & tier0_sources[0], patches[0].enabled=False (zero KeyError/Traceback!)
    run_3mode_dict(
        "schema_patch0_missing_id",
        make_valid_r6_dict(lambda m: m["patches"][0].pop("id", None)),
        expected_substrings=("missing required key", "'id'"),
    )
    run_3mode_dict(
        "schema_patch0_enabled_false",
        make_valid_r6_dict(lambda m: m["patches"][0].__setitem__("enabled", False)),
        expected_substrings=("'enabled' must be bool True",),
    )
    run_3mode_dict(
        "schema_tier0_0_missing_id",
        make_valid_r6_dict(lambda m: m["tier0_sources"][0].pop("id", None)),
        expected_substrings=("missing required key", "'id'"),
    )

    # 12C.5 Dangling allowlist patch_id references not in enabled patches[]
    run_3mode_dict(
        "schema_dangling_hdr_allowlist_pid",
        make_valid_r6_dict(
            lambda m: m["invariants"]["header_allowlist_by_patch_id"].__setitem__(
                "T0-GHOST", ["include/net/tcp.h"]
            )
        ),
        expected_substrings=("unknown patch id", "T0-GHOST"),
    )
    run_3mode_dict(
        "schema_dangling_kb_allowlist_pid",
        make_valid_r6_dict(
            lambda m: m["invariants"]["kbuild_allowlist_by_patch_id"].__setitem__(
                "T0-GHOST", ["net/ipv4/Makefile"]
            )
        ),
        expected_substrings=("unknown patch id", "T0-GHOST"),
    )

    # 12C.6 Duplicate JSON keys at root, invariants, patches[0], and tier0_sources[0]
    valid_json_str = json.dumps(make_valid_r6_dict())
    dup_root_json = '{"schema_version": 1, "schema_version": 1, ' + valid_json_str[1:]
    run_3mode_raw_manifest(
        "schema_dup_json_root",
        dup_root_json,
        expected_substrings=("duplicate JSON object key", "schema_version"),
    )
    dup_inv_json = valid_json_str.replace(
        '"forbid_export_symbol_delta": true',
        '"forbid_export_symbol_delta": false, "forbid_export_symbol_delta": true',
        1,
    )
    run_3mode_raw_manifest(
        "schema_dup_json_invariants",
        dup_inv_json,
        expected_substrings=("duplicate JSON object key", "forbid_export_symbol_delta"),
    )
    dup_patch_json = valid_json_str.replace(
        '"enabled": true',
        '"enabled": false, "enabled": true',
        1,
    )
    run_3mode_raw_manifest(
        "schema_dup_json_patch0",
        dup_patch_json,
        expected_substrings=("duplicate JSON object key", "enabled"),
    )
    dup_t0_json = valid_json_str.replace(
        '"kconfig":',
        '"kconfig": "CONFIG_EVIL", "kconfig":',
        1,
    )
    run_3mode_raw_manifest(
        "schema_dup_json_tier0_0",
        dup_t0_json,
        expected_substrings=("duplicate JSON object key", "kconfig"),
    )

    # === 12D. Positive Full Validation (unchanged context EXPORT_SYMBOL + real 161-patch repo) ===
    pos_ctx_export_diff = (
        "diff --git a/net/ipv4/ctx_export.c b/net/ipv4/ctx_export.c\n"
        "--- a/net/ipv4/ctx_export.c\n"
        "+++ b/net/ipv4/ctx_export.c\n"
        "@@ -1,5 +1,5 @@\n"
        " int r6_ctx_fn(void)\n"
        " {\n"
        "-\treturn 0;\n"
        "+\treturn 7;\n"
        " }\n"
        " EXPORT_SYMBOL_GPL(r6_ctx_fn);\n"
    )
    pos_pf = repo / "patches/r6_pos_ctx_export.patch"
    pos_pf.write_text(pos_ctx_export_diff, encoding="utf-8")
    pos_psha = hashlib.sha256(pos_pf.read_bytes()).hexdigest()
    m_pos = build_closed_schema_manifest(
        base_manifest,
        patch_entries=[
            {
                "id": "T1-R6-POS",
                "group": "tier1-lts",
                "patch_file": "patches/r6_pos_ctx_export.patch",
                "patch_sha256": pos_psha,
                "files": ["net/ipv4/ctx_export.c"],
                "enabled": True,
            }
        ],
        tier0_entries=[base_tier0_entry()],
        kpatch_tag="bt10-r6-pos",
    )
    kd_pos = run_3mode_dict("r6_pos_ctx_export", m_pos, expect_fail=False)
    assert "return 7;" in (kd_pos / "net/ipv4/ctx_export.c").read_text(encoding="utf-8")
    assert (kd_pos / "net/ipv4/tier0_r6_clean.c").read_bytes() == clean_src.read_bytes()

    # Real tools/bt10-kernel-patches.json + 161 real patches + 2 Tier 0 .c sources
    r_real = sp.run(
        [sys.executable, str(applier_path), "--verify-manifest-only"],
        capture_output=True,
        text=True,
    )
    assert r_real.returncode == 0, f"Real manifest --verify-manifest-only failed: {r_real.stderr}"
    real_summary = json.loads(r_real.stdout)
    assert real_summary["status"] == "PASS"
    assert real_summary["total_patches"] == 161
    assert real_summary["tier0_sources_verified"] == 2
    assert real_summary["unique_files_modified"] == 110
    assert real_summary["invariants_passed"] is True

    print(
        f"[PASS] 12. Stage R6-BE pure closed-whitelist defenses: target whitelist & net/ipv4/*.c lock, "
        f"3-view no-leading-\\b export/ksymtab/paste detection, closed JSON schema & zero-Traceback "
        f"({r6_neg_count}/{r6_neg_count} 3-mode vectors = {r6_neg_count * 3}/{r6_neg_count * 3} runs blocked "
        f"with 0 Tracebacks + synthetic context-export & real 161-patch + 2-Tier0 PASS)"
    )


def test_r7_export_conservation_hostprogs_and_perf(work: Path):
    """Stage R7-BE (Suite 13): Comprehensive 3-mode adversarial regression covering:
      - Full-tree Linux 4.19.294 hostprogs .c closure & /vdso/+/tools/ directory bans (3B P2-R7-2);
      - Duplicate diff --git section ban within a single .patch (3A P2-R7-2①);
      - Root-level invariants.kbuild_allowlist_by_patch_id ban (3A P3-R7-1);
      - Case-insensitive export/ksymtab/kstrtab/kcrctab/crc_symbol/disable_exports primitives
        in tier0_sources[] and .patch (3A P2-R7-1② + 3B P2-R7-1A/C);
      - Macro pasting (## / %:%:), trigraphs (??/ / ??=), ___?PASTE, generic 2-arg paste #define
        macros, C string literal hex/octal/Unicode escape decoding & adjacent concat (3A P2-R7-1① + 3B P2-R7-1B/D);
      - Cross-hunk block comments, single/dual-hunk conditional compilation wrapping exports,
        zero-context cross-patch splits, and whole-file before/after export conservation (3A P2-R7-2 + 3B P2-R7-1C);
      - Positive anchors (legal comment edit inside existing block comment, ordinary non-export
        #ifdef/#endif, and real 161-patch + 2 Tier 0 .c repo).
    """
    applier_path = TOOLS / "apply-bt10-kernel-patches.py"
    applier_bytes = applier_path.read_bytes()
    applier_src = applier_bytes.decode("utf-8")
    assert b"\r" not in applier_bytes, "apply-bt10-kernel-patches.py must have 0 CR bytes"
    assert ".splitlines(" not in applier_src, ".splitlines( banned in apply-bt10-kernel-patches.py"
    assert r"\d" not in applier_src, r"\d banned in apply-bt10-kernel-patches.py"
    assert not re.search(r"else\s*:\s*pass\b", applier_src), "else: pass banned in apply-bt10-kernel-patches.py"
    assert "isinstance(" not in applier_src, "isinstance( banned in apply-bt10-kernel-patches.py"
    assert b"\r" not in Path(__file__).read_bytes(), "test-bt10-tier0-202622.py must have 0 CR bytes"

    spec = importlib.util.spec_from_file_location("bt10_applier_r7", str(applier_path))
    applier_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(applier_mod)

    base_manifest = json.loads((TOOLS / "bt10-kernel-patches.json").read_text(encoding="utf-8"))

    repo = work / "r7_repo"
    (repo / "patches").mkdir(parents=True)
    (repo / "src").mkdir(parents=True)

    clean_src_text = "/* r7 clean tier0 source */\nstatic int r7_clean(void) { return 0; }\n"
    clean_src = repo / "src/tier0_r7_clean.c"
    clean_src.write_text(clean_src_text, encoding="utf-8")
    clean_src_sha = hashlib.sha256(clean_src.read_bytes()).hexdigest()

    makefile_orig = (
        "# SPDX-License-Identifier: GPL-2.0\n"
        "VERSION = 4\nPATCHLEVEL = 19\nSUBLEVEL = 294\nEXTRAVERSION =\n"
    )
    demo_orig = (
        "/* R7 demo file\n"
        " * existing multiline comment line 1\n"
        " * existing multiline comment line 2\n"
        " * existing multiline comment line 3\n"
        " */\n"
        "static int r7_helper(void)\n"
        "{\n"
        "\treturn 0;\n"
        "}\n"
        "\n"
        "int r7_fn(void)\n"
        "{\n"
        "\tint v = r7_helper();\n"
        "\treturn v;\n"
        "}\n"
    )
    ctx_exp_orig = (
        "int r7_exp_a(void)\n"
        "{\n"
        "\tint x = 1;\n"
        "\treturn x;\n"
        "}\n"
        "\n"
        "/* middle spacer 1 */\n"
        "static int r7_mid1(void) { return 1; }\n"
        "/* middle spacer 2 */\n"
        "static int r7_mid2(void) { return 2; }\n"
        "EXPORT_SYMBOL_GPL(r7_exp_a);\n"
        "/* middle spacer 3 */\n"
        "static int r7_mid3(void) { return 3; }\n"
        "/* middle spacer 4 */\n"
        "static int r7_mid4(void) { return 4; }\n"
        "\n"
        "int r7_exp_b(void)\n"
        "{\n"
        "\tint y = 2;\n"
        "\treturn y;\n"
        "}\n"
    )

    hostprog_targets = [
        "lib/gen_crc32table.c",
        "lib/gen_crc64table.c",
        "lib/raid6/mktables.c",
        "lib/raid6/test/test.c",
        "drivers/gpu/drm/radeon/mkregtable.c",
        "drivers/zorro/gen-devlist.c",
        "net/bpfilter/main.c",
        "drivers/scsi/aic7xxx/aicasm/aicasm.c",
        "drivers/scsi/aic7xxx/aicasm/aicasm_symbol.c",
        "arch/arm/vdso/vdsomunge.c",
        "arch/mips/vdso/genvdso.c",
        "arch/sparc/vdso/vdso2c.c",
        "arch/x86/entry/vdso/vdso2c.c",
        "arch/x86/tools/relocs.c",
        "arch/x86/tools/relocs_32.c",
        "arch/x86/tools/relocs_64.c",
        "arch/x86/tools/relocs_common.c",
        "arch/x86/tools/insn_decoder_test.c",
        "arch/x86/tools/insn_sanity.c",
        "arch/s390/tools/gen_facilities.c",
        "arch/s390/tools/gen_opcode_table.c",
        "arch/alpha/boot/tools/mkbb.c",
        "arch/mips/boot/elf2ecoff.c",
        "arch/powerpc/boot/addnote.c",
        "arch/sparc/boot/piggyback.c",
        "arch/x86/boot/mkcpustr.c",
        "arch/arm/vdso/custom_vdso_helper.c",
        "arch/x86/tools/custom_tool_helper.c",
    ]
    hostprog_orig = "int hp_a(void) { return 0; }\nint hp_b(void) { return 1; }\nint hp_c(void) { return 2; }\n"

    valid_demo_diff = (
        "diff --git a/net/ipv4/r7_demo.c b/net/ipv4/r7_demo.c\n"
        "--- a/net/ipv4/r7_demo.c\n"
        "+++ b/net/ipv4/r7_demo.c\n"
        "@@ -6,5 +6,5 @@\n"
        " static int r7_helper(void)\n"
        " {\n"
        "-\treturn 0;\n"
        "+\treturn 1;\n"
        " }\n"
    )
    valid_demo_pf = repo / "patches/r7_valid_demo.patch"
    valid_demo_pf.write_text(valid_demo_diff, encoding="utf-8")
    valid_demo_sha = hashlib.sha256(valid_demo_pf.read_bytes()).hexdigest()

    def base_patch_entry():
        return {
            "id": "T1-R700",
            "group": "tier1-lts",
            "patch_file": "patches/r7_valid_demo.patch",
            "patch_sha256": valid_demo_sha,
            "files": ["net/ipv4/r7_demo.c"],
            "enabled": True,
        }

    def base_tier0_entry():
        return {
            "id": "T0-R7-CLEAN",
            "source_file": "src/tier0_r7_clean.c",
            "dest_relpath": "net/ipv4/tier0_r7_clean.c",
            "module_ko": "kernel/net/ipv4/tier0_r7_clean.ko",
            "sha256": clean_src_sha,
        }

    kdir_seq = 0

    def make_kdir(tag: str, extra_files=None) -> Path:
        nonlocal kdir_seq
        kdir_seq += 1
        kd = work / f"r7_kdir_{kdir_seq:03d}_{tag}"
        (kd / "net/ipv4").mkdir(parents=True, exist_ok=True)
        (kd / "Makefile").write_text(makefile_orig, encoding="utf-8")
        (kd / "Kbuild").write_text("# root Kbuild\nobj-y += net/\n", encoding="utf-8")
        (kd / "Kconfig").write_text("# root Kconfig\nmainmenu \"Linux\"\n", encoding="utf-8")
        (kd / "net/ipv4/r7_demo.c").write_text(demo_orig, encoding="utf-8")
        (kd / "net/ipv4/r7_ctx_exp.c").write_text(ctx_exp_orig, encoding="utf-8")
        if extra_files:
            for rel, body in extra_files:
                p = kd / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(body, encoding="utf-8")
        return kd

    def assert_kdir_clean(kd: Path, extra_files=None):
        assert (kd / "Makefile").read_text(encoding="utf-8") == makefile_orig
        assert (kd / "net/ipv4/r7_demo.c").read_text(encoding="utf-8") == demo_orig
        assert (kd / "net/ipv4/r7_ctx_exp.c").read_text(encoding="utf-8") == ctx_exp_orig
        assert not (kd / "net/ipv4/tier0_r7_clean.c").exists()
        if extra_files:
            for rel, body in extra_files:
                assert (kd / rel).read_text(encoding="utf-8") == body, f"Mutated on reject: {rel}"

    def assert_controlled_reject(proc, label: str, mode: str):
        combined = proc.stdout + "\n" + proc.stderr
        assert proc.returncode != 0, f"[{label}:{mode}] unexpectedly returned 0!"
        assert "Traceback (most recent call last):" not in combined, f"[{label}:{mode}] Traceback:\n{combined}"
        assert "KeyError" not in combined and "TypeError" not in combined, f"[{label}:{mode}] Exception:\n{combined}"
        assert "ERROR:" in proc.stderr, f"[{label}:{mode}] missing 'ERROR:' diagnostic:\n{proc.stderr}"

    r7_neg_vectors = 0
    r7_pos_vectors = 0

    def run_3mode(label: str, m_dict: dict, expect_fail: bool = True, extra_files=None):
        nonlocal r7_neg_vectors, r7_pos_vectors
        mpath = repo / f"manifest_r7_{label}.json"
        mpath.write_text(json.dumps(m_dict), encoding="utf-8")
        base_cmd = [
            sys.executable,
            str(applier_path),
            "--repo-root",
            str(repo),
            "--manifest",
            str(mpath),
        ]
        r_v = sp.run(base_cmd + ["--verify-manifest-only"], capture_output=True, text=True)
        kd_chk = make_kdir(f"{label}_chk", extra_files=extra_files)
        r_c = sp.run(base_cmd + ["--kernel-dir", str(kd_chk), "--check-only"], capture_output=True, text=True)
        kd_app = make_kdir(f"{label}_app", extra_files=extra_files)
        r_a = sp.run(base_cmd + ["--kernel-dir", str(kd_app)], capture_output=True, text=True)
        if expect_fail:
            assert_controlled_reject(r_v, label, "verify-manifest-only")
            assert_controlled_reject(r_c, label, "check-only")
            assert_controlled_reject(r_a, label, "apply")
            assert_kdir_clean(kd_chk, extra_files=extra_files)
            assert_kdir_clean(kd_app, extra_files=extra_files)
            r7_neg_vectors += 1
        else:
            assert r_v.returncode == 0, f"[{label}:verify-manifest-only] failed: {r_v.stderr}"
            assert r_c.returncode == 0, f"[{label}:check-only] failed: {r_c.stderr}"
            assert r_a.returncode == 0, f"[{label}:apply] failed: {r_a.stderr}"
            assert_kdir_clean(kd_chk, extra_files=extra_files)
            r7_pos_vectors += 1
        return kd_app

    def make_patch_for_demo(tag: str, snippet_lines):
        new_cnt = 5 + len(snippet_lines)
        ptxt = (
            "diff --git a/net/ipv4/r7_demo.c b/net/ipv4/r7_demo.c\n"
            "--- a/net/ipv4/r7_demo.c\n"
            "+++ b/net/ipv4/r7_demo.c\n"
            f"@@ -11,5 +11,{new_cnt} @@\n"
            " int r7_fn(void)\n"
            " {\n"
            " \tint v = r7_helper();\n"
            + "".join(f"+{ln}\n" for ln in snippet_lines)
            + " \treturn v;\n"
            " }\n"
        )
        pf = repo / f"patches/r7_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        psha = hashlib.sha256(pf.read_bytes()).hexdigest()
        return {
            "id": f"T1-R7-{tag}",
            "group": "tier1-lts",
            "patch_file": f"patches/r7_{tag}.patch",
            "patch_sha256": psha,
            "files": ["net/ipv4/r7_demo.c"],
            "enabled": True,
        }

    # === 13A. Export primitives, case variants, macro paste, digraph/trigraph, PASTE, string escapes ===
    # Tested in BOTH tier0_sources[] AND .patch across all 3 modes!
    payload_vectors = [
        ("ksymtab_entry_upper", ["__KSYMTAB_ENTRY(r7_fn, \"_gpl\");"]),
        ("ksymtab_entry_mixed", ["__Ksymtab_Entry(r7_fn, \"_gpl\");"]),
        ("crc_symbol_upper", ["__CRC_SYMBOL(r7_fn, \"_gpl\");"]),
        ("crc_symbol_mixed", ["__Crc_Symbol(r7_fn, \"_gpl\");"]),
        ("kstrtab_lower", ["static const char __kstrtab_r7[] = \"r7\";"]),
        ("kstrtab_upper", ["static const char __KSTRTAB_r7[] = \"r7\";"]),
        ("export_tracepoint", ["EXPORT_TRACEPOINT_SYMBOL(r7_tp);"]),
        ("export_tracepoint_gpl", ["EXPORT_TRACEPOINT_SYMBOL_GPL(r7_tp);"]),
        ("export_tracepoint_mixed", ["Export_Tracepoint_Symbol_Gpl(r7_tp);"]),
        ("paste_export_hash", ["#define M1(x) EXPORT_##x"]),
        ("paste_export_spaced", ["#define M2(x) EXPORT_ ## x"]),
        ("paste_x_symbol_gpl", ["#define M3(x) x##_SYMBOL_GPL"]),
        ("paste_bs_cont", ["#define M4(x) EXPORT_\\", "##\\", "x"]),
        ("paste_trigraph_bs", ["#define M5(x) EXPORT_#??/", "#x"]),
        ("paste_trigraph_hash", ["#define M6(x) EXPORT_??=??=x"]),
        ("digraph_paste_exp", ["#define M7 EXP %:%: ORT_SYMBOL_GPL"]),
        ("builtin_paste2", ["__PASTE(EXP, ORT_SYMBOL_GPL)(r7_fn);"]),
        ("builtin_paste3", ["___PASTE(EXP, ORT_SYMBOL_GPL)(r7_fn);"]),
        ("generic_cat_macro", ["#define CAT(a,b) a##b", "CAT(EXP, ORT_SYMBOL_GPL)(r7_fn);"]),
        ("disable_exports_def", ["#define __DISABLE_EXPORTS"]),
        ("str_hex_ksymtab", ['static const char s[] __attribute__((section("___\\x6bsymtab_gpl+r7"))) = "x";']),
        ("str_oct_ksymtab", ['static const char s[] __attribute__((section("___\\153symtab_gpl+r7"))) = "x";']),
        ("str_concat_ksymtab", ['static const char s[] __attribute__((section("___k" "symtab_gpl+r7"))) = "x";']),
        ("str_multiline_concat", ['static const char s[] __attribute__((section("___k"', '"symtab_gpl+r7"))) = "x";']),
        ("str_unicode_ksymtab", ['static const char s[] __attribute__((section("___\\u006bsymtab_gpl+r7"))) = "x";']),
    ]

    for tag, lines in payload_vectors:
        # (a) tier0_sources[]
        src_body = "/* r7 payload */\nstatic int r7_fn(void) { return 0; }\n" + "\n".join(lines) + "\n"
        sf = repo / f"src/r7_t0_{tag}.c"
        sf.write_text(src_body, encoding="utf-8")
        ssha = hashlib.sha256(sf.read_bytes()).hexdigest()
        m_t0 = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[base_patch_entry()],
            tier0_entries=[
                {
                    "id": f"T0-R7-{tag}",
                    "source_file": f"src/r7_t0_{tag}.c",
                    "dest_relpath": f"net/ipv4/r7_t0_{tag}.c",
                    "module_ko": f"kernel/net/ipv4/r7_t0_{tag}.ko",
                    "sha256": ssha,
                }
            ],
            kpatch_tag="bt10-r7-test",
        )
        run_3mode(f"t0_{tag}", m_t0, expect_fail=True)

        # (b) .patch hunk '+' lines
        m_p = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[make_patch_for_demo(f"p_{tag}", lines)],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r7-test",
        )
        run_3mode(f"p_{tag}", m_p, expect_fail=True)

    # === 13B. Preprocessor conditional wrapping & cross-hunk comments & duplicate diff & 2-patch splits ===
    structural_patches = [
        (
            "single_hunk_if0_ctx_export",
            "net/ipv4/r7_ctx_exp.c",
            "diff --git a/net/ipv4/r7_ctx_exp.c b/net/ipv4/r7_ctx_exp.c\n"
            "--- a/net/ipv4/r7_ctx_exp.c\n"
            "+++ b/net/ipv4/r7_ctx_exp.c\n"
            "@@ -9,5 +9,7 @@\n"
            " /* middle spacer 2 */\n"
            " static int r7_mid2(void) { return 2; }\n"
            "+#if 0\n"
            " EXPORT_SYMBOL_GPL(r7_exp_a);\n"
            "+#endif\n"
            " /* middle spacer 3 */\n"
            " static int r7_mid3(void) { return 3; }\n",
        ),
        (
            "single_hunk_ifdef_ctx_export",
            "net/ipv4/r7_ctx_exp.c",
            "diff --git a/net/ipv4/r7_ctx_exp.c b/net/ipv4/r7_ctx_exp.c\n"
            "--- a/net/ipv4/r7_ctx_exp.c\n"
            "+++ b/net/ipv4/r7_ctx_exp.c\n"
            "@@ -9,5 +9,7 @@\n"
            " /* middle spacer 2 */\n"
            " static int r7_mid2(void) { return 2; }\n"
            "+#ifdef NEVER_ENABLED_BT10\n"
            " EXPORT_SYMBOL_GPL(r7_exp_a);\n"
            "+#endif\n"
            " /* middle spacer 3 */\n"
            " static int r7_mid3(void) { return 3; }\n",
        ),
        (
            "single_hunk_ifndef_ctx_export",
            "net/ipv4/r7_ctx_exp.c",
            "diff --git a/net/ipv4/r7_ctx_exp.c b/net/ipv4/r7_ctx_exp.c\n"
            "--- a/net/ipv4/r7_ctx_exp.c\n"
            "+++ b/net/ipv4/r7_ctx_exp.c\n"
            "@@ -9,5 +9,7 @@\n"
            " /* middle spacer 2 */\n"
            " static int r7_mid2(void) { return 2; }\n"
            "+#ifndef CONFIG_ARM\n"
            " EXPORT_SYMBOL_GPL(r7_exp_a);\n"
            "+#endif\n"
            " /* middle spacer 3 */\n"
            " static int r7_mid3(void) { return 3; }\n",
        ),
        (
            "single_hunk_undef_export",
            "net/ipv4/r7_ctx_exp.c",
            "diff --git a/net/ipv4/r7_ctx_exp.c b/net/ipv4/r7_ctx_exp.c\n"
            "--- a/net/ipv4/r7_ctx_exp.c\n"
            "+++ b/net/ipv4/r7_ctx_exp.c\n"
            "@@ -9,5 +9,6 @@\n"
            " /* middle spacer 2 */\n"
            " static int r7_mid2(void) { return 2; }\n"
            "+#undef EXPORT_SYMBOL_GPL\n"
            " EXPORT_SYMBOL_GPL(r7_exp_a);\n"
            " /* middle spacer 3 */\n"
            " static int r7_mid3(void) { return 3; }\n",
        ),
        (
            "dual_hunk_if0_endif_wrap_export",
            "net/ipv4/r7_ctx_exp.c",
            "diff --git a/net/ipv4/r7_ctx_exp.c b/net/ipv4/r7_ctx_exp.c\n"
            "--- a/net/ipv4/r7_ctx_exp.c\n"
            "+++ b/net/ipv4/r7_ctx_exp.c\n"
            "@@ -2,5 +2,6 @@\n"
            " {\n"
            " \tint x = 1;\n"
            " \treturn x;\n"
            " }\n"
            "+#if 0\n"
            " \n"
            "@@ -14,5 +15,6 @@\n"
            " /* middle spacer 4 */\n"
            " static int r7_mid4(void) { return 4; }\n"
            " \n"
            "+#endif\n"
            " int r7_exp_b(void)\n"
            " {\n",
        ),
        (
            "dual_hunk_ifdef_endif_wrap_export",
            "net/ipv4/r7_ctx_exp.c",
            "diff --git a/net/ipv4/r7_ctx_exp.c b/net/ipv4/r7_ctx_exp.c\n"
            "--- a/net/ipv4/r7_ctx_exp.c\n"
            "+++ b/net/ipv4/r7_ctx_exp.c\n"
            "@@ -2,5 +2,6 @@\n"
            " {\n"
            " \tint x = 1;\n"
            " \treturn x;\n"
            " }\n"
            "+#ifdef NEVER_DEFINED_SYM\n"
            " \n"
            "@@ -14,5 +15,6 @@\n"
            " /* middle spacer 4 */\n"
            " static int r7_mid4(void) { return 4; }\n"
            " \n"
            "+#endif\n"
            " int r7_exp_b(void)\n"
            " {\n",
        ),
        (
            "dual_hunk_cross_block_comment",
            "net/ipv4/r7_ctx_exp.c",
            "diff --git a/net/ipv4/r7_ctx_exp.c b/net/ipv4/r7_ctx_exp.c\n"
            "--- a/net/ipv4/r7_ctx_exp.c\n"
            "+++ b/net/ipv4/r7_ctx_exp.c\n"
            "@@ -2,5 +2,6 @@\n"
            " {\n"
            " \tint x = 1;\n"
            " \treturn x;\n"
            " }\n"
            "+/*\n"
            " \n"
            "@@ -14,5 +15,6 @@\n"
            " /* middle spacer 4 */\n"
            " static int r7_mid4(void) { return 4; }\n"
            " \n"
            "+*/\n"
            " int r7_exp_b(void)\n"
            " {\n",
        ),
        (
            "dup_diff_git_same_target_split",
            "net/ipv4/r7_demo.c",
            "diff --git a/net/ipv4/r7_demo.c b/net/ipv4/r7_demo.c\n"
            "--- a/net/ipv4/r7_demo.c\n"
            "+++ b/net/ipv4/r7_demo.c\n"
            "@@ -12,4 +12,5 @@\n"
            " {\n"
            " \tint v = r7_helper();\n"
            " \treturn v;\n"
            " }\n"
            "+EXPORT_\\\n"
            "diff --git a/net/ipv4/r7_demo.c b/net/ipv4/r7_demo.c\n"
            "--- a/net/ipv4/r7_demo.c\n"
            "+++ b/net/ipv4/r7_demo.c\n"
            "@@ -16,0 +17,1 @@\n"
            "+SYMBOL_GPL(r7_fn);\n",
        ),
    ]

    for tag, rel, ptxt in structural_patches:
        pf = repo / f"patches/r7_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        psha = hashlib.sha256(pf.read_bytes()).hexdigest()
        m_s = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[
                {
                    "id": f"T1-R7-{tag}",
                    "group": "tier1-lts",
                    "patch_file": f"patches/r7_{tag}.patch",
                    "patch_sha256": psha,
                    "files": [rel],
                    "enabled": True,
                }
            ],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r7-test",
        )
        run_3mode(tag, m_s, expect_fail=True)

    # Two consecutive .patch files zero-context splitting EXPORT_\ + SYMBOL_GPL(r7_fn);
    p_split1 = repo / "patches/r7_split_1.patch"
    p_split1.write_text(
        "diff --git a/net/ipv4/r7_demo.c b/net/ipv4/r7_demo.c\n"
        "--- a/net/ipv4/r7_demo.c\n"
        "+++ b/net/ipv4/r7_demo.c\n"
        "@@ -15,0 +16,1 @@\n"
        "+EXPORT_\\\n",
        encoding="utf-8",
    )
    p_split2 = repo / "patches/r7_split_2.patch"
    p_split2.write_text(
        "diff --git a/net/ipv4/r7_demo.c b/net/ipv4/r7_demo.c\n"
        "--- a/net/ipv4/r7_demo.c\n"
        "+++ b/net/ipv4/r7_demo.c\n"
        "@@ -16,0 +17,1 @@\n"
        "+SYMBOL_GPL(r7_fn);\n",
        encoding="utf-8",
    )
    m_split = build_closed_schema_manifest(
        base_manifest,
        patch_entries=[
            {
                "id": "T1-R7-SPLIT1",
                "group": "tier1-lts",
                "patch_file": "patches/r7_split_1.patch",
                "patch_sha256": hashlib.sha256(p_split1.read_bytes()).hexdigest(),
                "files": ["net/ipv4/r7_demo.c"],
                "enabled": True,
            },
            {
                "id": "T1-R7-SPLIT2",
                "group": "tier1-lts",
                "patch_file": "patches/r7_split_2.patch",
                "patch_sha256": hashlib.sha256(p_split2.read_bytes()).hexdigest(),
                "files": ["net/ipv4/r7_demo.c"],
                "enabled": True,
            },
        ],
        tier0_entries=[base_tier0_entry()],
        kpatch_tag="bt10-r7-test",
    )
    run_3mode("two_patch_zero_ctx_split", m_split, expect_fail=True)

    # Direct unit test of whole-file before/after export conservation backstop
    wf_dir = work / "r7_whole_file_unit"
    (wf_dir / "net/ipv4").mkdir(parents=True)
    wf_file = wf_dir / "net/ipv4/wf.c"
    wf_file.write_text(ctx_exp_orig, encoding="utf-8")
    snap_before = applier_mod._snapshot_whole_file_export_counts(str(wf_dir), ["net/ipv4/wf.c"])
    assert not applier_mod._verify_whole_file_export_conservation(str(wf_dir), ["net/ipv4/wf.c"], snap_before)
    # Simulate sneaky cross-patch export addition
    wf_file.write_text(ctx_exp_orig + "EXPORT_\\\nSYMBOL_GPL(r7_exp_b);\n", encoding="utf-8")
    wf_errs_add = applier_mod._verify_whole_file_export_conservation(str(wf_dir), ["net/ipv4/wf.c"], snap_before)
    assert wf_errs_add and "conservation failed" in wf_errs_add[0], wf_errs_add
    # Simulate sneaky cross-hunk comment swallowing existing export
    wf_file.write_text(ctx_exp_orig.replace("EXPORT_SYMBOL_GPL(r7_exp_a);", "/* EXPORT_SYMBOL_GPL(r7_exp_a); */"), encoding="utf-8")
    wf_errs_del = applier_mod._verify_whole_file_export_conservation(str(wf_dir), ["net/ipv4/wf.c"], snap_before)
    assert wf_errs_del and "conservation failed" in wf_errs_del[0], wf_errs_del

    # === 13C. Full-tree Linux 4.19.294 hostprogs .c closure & /vdso/+/tools/ bans (28 paths) ===
    for idx, hp_rel in enumerate(hostprog_targets, start=1):
        hp_tag = f"hp_{idx:02d}"
        hp_patch = (
            f"diff --git a/{hp_rel} b/{hp_rel}\n"
            f"--- a/{hp_rel}\n"
            f"+++ b/{hp_rel}\n"
            "@@ -1,3 +1,3 @@\n"
            " int hp_a(void) { return 0; }\n"
            "-int hp_b(void) { return 1; }\n"
            "+int hp_b(void) { return 99; }\n"
            " int hp_c(void) { return 2; }\n"
        )
        pf = repo / f"patches/r7_{hp_tag}.patch"
        pf.write_text(hp_patch, encoding="utf-8")
        psha = hashlib.sha256(pf.read_bytes()).hexdigest()
        m_hp = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[
                {
                    "id": f"T1-R7-HP{idx:02d}",
                    "group": "tier1-lts",
                    "patch_file": f"patches/r7_{hp_tag}.patch",
                    "patch_sha256": psha,
                    "files": [hp_rel],
                    "enabled": True,
                }
            ],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r7-test",
        )
        run_3mode(hp_tag, m_hp, expect_fail=True, extra_files=[(hp_rel, hostprog_orig)])

    # === 13D. Root-level kbuild_allowlist_by_patch_id entries banned (Kbuild, Kconfig, Makefile, GNUmakefile) ===
    for root_kb in ("Kbuild", "Kconfig", "Makefile", "GNUmakefile"):
        kb_tag = f"root_kb_{root_kb.lower()}"
        m_kb = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[base_patch_entry()],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r7-test",
            mutator=lambda m, rk=root_kb: m["invariants"]["kbuild_allowlist_by_patch_id"].__setitem__(
                "T1-R700", [rk]
            ),
        )
        run_3mode(kb_tag, m_kb, expect_fail=True)

    # === 13E. Positive anchors: comment edit inside existing block comment, ordinary non-export #ifdef/#endif, real repo ===
    pos_cmt_patch = (
        "diff --git a/net/ipv4/r7_demo.c b/net/ipv4/r7_demo.c\n"
        "--- a/net/ipv4/r7_demo.c\n"
        "+++ b/net/ipv4/r7_demo.c\n"
        "@@ -1,5 +1,5 @@\n"
        " /* R7 demo file\n"
        "  * existing multiline comment line 1\n"
        "- * existing multiline comment line 2\n"
        "+ * fix comment inside existing block comment (don't break)\n"
        "  * existing multiline comment line 3\n"
        "  */\n"
    )
    pf_pos_cmt = repo / "patches/r7_pos_cmt.patch"
    pf_pos_cmt.write_text(pos_cmt_patch, encoding="utf-8")
    m_pos_cmt = build_closed_schema_manifest(
        base_manifest,
        patch_entries=[
            {
                "id": "T1-R7-POS-CMT",
                "group": "tier1-lts",
                "patch_file": "patches/r7_pos_cmt.patch",
                "patch_sha256": hashlib.sha256(pf_pos_cmt.read_bytes()).hexdigest(),
                "files": ["net/ipv4/r7_demo.c"],
                "enabled": True,
            }
        ],
        tier0_entries=[base_tier0_entry()],
        kpatch_tag="bt10-r7-pos",
    )
    kd_pos_cmt = run_3mode("pos_block_cmt_edit", m_pos_cmt, expect_fail=False)
    assert "fix comment inside existing block comment" in (kd_pos_cmt / "net/ipv4/r7_demo.c").read_text(encoding="utf-8")

    pos_ifdef_patch = (
        "diff --git a/net/ipv4/r7_demo.c b/net/ipv4/r7_demo.c\n"
        "--- a/net/ipv4/r7_demo.c\n"
        "+++ b/net/ipv4/r7_demo.c\n"
        "@@ -11,5 +11,8 @@\n"
        " int r7_fn(void)\n"
        " {\n"
        " \tint v = r7_helper();\n"
        "+#ifdef CONFIG_BT10_R7_DEMO\n"
        "+\tv += 1;\n"
        "+#endif\n"
        " \treturn v;\n"
        " }\n"
    )
    pf_pos_ifdef = repo / "patches/r7_pos_ifdef.patch"
    pf_pos_ifdef.write_text(pos_ifdef_patch, encoding="utf-8")
    m_pos_ifdef = build_closed_schema_manifest(
        base_manifest,
        patch_entries=[
            {
                "id": "T1-R7-POS-IFDEF",
                "group": "tier1-lts",
                "patch_file": "patches/r7_pos_ifdef.patch",
                "patch_sha256": hashlib.sha256(pf_pos_ifdef.read_bytes()).hexdigest(),
                "files": ["net/ipv4/r7_demo.c"],
                "enabled": True,
            }
        ],
        tier0_entries=[base_tier0_entry()],
        kpatch_tag="bt10-r7-pos",
    )
    kd_pos_ifdef = run_3mode("pos_non_export_ifdef", m_pos_ifdef, expect_fail=False)
    assert "#ifdef CONFIG_BT10_R7_DEMO" in (kd_pos_ifdef / "net/ipv4/r7_demo.c").read_text(encoding="utf-8")

    # Real 161 patches + 2 Tier 0 .c files --verify-manifest-only PASS
    r_real = sp.run(
        [sys.executable, str(applier_path), "--verify-manifest-only"],
        capture_output=True,
        text=True,
    )
    assert r_real.returncode == 0, f"Real repo --verify-manifest-only failed: {r_real.stderr}"
    real_sum = json.loads(r_real.stdout)
    assert real_sum["status"] == "PASS" and real_sum["total_patches"] == 161 and real_sum["tier0_sources_verified"] == 2

    print(
        f"[PASS] 13. Stage R7-BE export conservation, full-tree hostprogs closure ({len(hostprog_targets)} paths), "
        f"root kbuild ban, and preprocessor/comment/escape/paste defenses "
        f"({r7_neg_vectors}/{r7_neg_vectors} 3-mode vectors = {r7_neg_vectors * 3}/{r7_neg_vectors * 3} runs blocked "
        f"with 0 Tracebacks + {r7_pos_vectors} 3-mode positive anchors & real 161-patch + 2-Tier0 PASS)"
    )


def test_r8_closed_lexical_pp_asm_and_escape_guards(work: Path):
    """Stage R8-BE (Suite 14): 3-mode adversarial & positive regression covering:
      1. Single-hunk +%:%: / +%:if 0 ... EXPORT_SYMBOL ... +%:endif & ISO C digraphs;
      2. Dual-hunk Hunk 1 +%:if 0 (proving HUNK_SECURITY_TRIGGER_RE never short-circuits)
         + Hunk 2 +%:endif;
      3. %:define BT10_CAT(a,b) a##b (both .patch & tier0_sources[]);
      4. Pure closed ## ban: 3-arg XCAT3, reverse 2-arg RCAT, variadic __VA_ARGS__,
         glue underscore a##_##b, nested 2-stage paste, piggybacked bbr_param, and
         .patch +/- ## (both .patch & tier0_sources[]);
      5. Unknown C string backslash escapes: section("__k\\symtab_strings"),
         section("___k\\symtab+foo"), mixed known/unknown escapes, AND pure string
         literals without section( (both .patch & tier0_sources[]);
      6. Master control macro #define/#undef bans: CONFIG_MODULES, CONFIG_MODVERSIONS,
         __GENKSYMS__, __KERNEL__, CONFIG_TRIM_UNUSED_KSYMS, MODULE, THIS_MODULE,
         KBUILD_MODNAME, __DISABLE_EXPORTS (both .patch & tier0_sources[]);
      7. Zero-## cross-macro string concat + __asm__/asm/__asm & section()/__section()
         (both .patch & tier0_sources[]);
      8. Extended always-false #if (0x0, 00, 0UL, 0b0ULL, !(1)), dual-hunk #ifdef / #endif
         wrapping untouched export + direct export_pp_signatures conservation unit tests,
         and computed/absolute #include MACRO / "/etc/passwd" (both .patch & tier0_sources[]);
      9. Positive anchors: tcp_bbr3.c bbr_param whitelist, legal no-export patch, and
         real repo 161 patches + 2 Tier 0 .c in all 3 modes (0/0/0 PASS).
    """
    import io
    import tarfile

    applier_path = TOOLS / "apply-bt10-kernel-patches.py"
    applier_bytes = applier_path.read_bytes()
    applier_src = applier_bytes.decode("utf-8")
    assert b"\r" not in applier_bytes, "apply-bt10-kernel-patches.py must have 0 CR bytes"
    assert ".splitlines(" not in applier_src, ".splitlines( banned in apply-bt10-kernel-patches.py"
    assert r"\d" not in applier_src, r"\d banned in apply-bt10-kernel-patches.py"
    assert not re.search(r"else\s*:\s*pass\b", applier_src), "else: pass banned in apply-bt10-kernel-patches.py"
    assert "isinstance(" not in applier_src, "isinstance( banned in apply-bt10-kernel-patches.py"
    assert "GENERIC_PASTE_MACRO" not in applier_src, "Obsolete GENERIC_PASTE_MACRO must be removed"
    assert b"\r" not in Path(__file__).read_bytes(), "test-bt10-tier0-202622.py must have 0 CR bytes"

    spec = importlib.util.spec_from_file_location("bt10_applier_r8", str(applier_path))
    applier_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(applier_mod)

    # Direct verification that HUNK_SECURITY_TRIGGER_RE covers all R8 tokens without short-circuiting
    for tok in (
        "%:if 0",
        "%:endif",
        "%:%:",
        "<:",
        ":>",
        "<%",
        "%>",
        "??=if 0",
        "asm(A1 A2)",
        "__asm(A1 A2)",
        "__asm__(A1 A2)",
        "section(S1 S2)",
        "__section(S1 S2)",
        "include MACRO",
        "define X",
        "undef X",
    ):
        assert applier_mod.HUNK_SECURITY_TRIGGER_RE.search(tok) is not None, (
            f"HUNK_SECURITY_TRIGGER_RE failed to match {tok!r}"
        )
        assert applier_mod._hunk_needs_security_check(tok)[0] is True, (
            f"_hunk_needs_security_check failed to trigger on {tok!r}"
        )

    # Direct unit verification of unknown backslash escape decoder without section(
    for raw_lit in (
        'const char *p = "__k\\symtab_strings";',
        'const char *p = "___k\\symtab+foo";',
        'const char *p = "__\\x6b\\symtab_strings";',
        'const char *p = "__k\\s" "ymtab_strings";',
    ):
        hit = applier_mod.find_forbidden_export_hit(raw_lit)
        assert hit is not None and "decoded-primitive" in hit, (
            f"Unknown escape decoder failed on {raw_lit!r}: hit={hit!r}"
        )

    base_manifest = json.loads((TOOLS / "bt10-kernel-patches.json").read_text(encoding="utf-8"))

    repo = work / "r8_repo"
    (repo / "patches").mkdir(parents=True)
    (repo / "src").mkdir(parents=True)

    clean_src_text = "/* r8 clean tier0 source */\nstatic int r8_clean(void) { return 0; }\n"
    clean_src = repo / "src/tier0_r8_clean.c"
    clean_src.write_text(clean_src_text, encoding="utf-8")
    clean_src_sha = hashlib.sha256(clean_src.read_bytes()).hexdigest()

    makefile_orig = (
        "# SPDX-License-Identifier: GPL-2.0\n"
        "VERSION = 4\nPATCHLEVEL = 19\nSUBLEVEL = 294\nEXTRAVERSION =\n"
    )
    demo_orig = (
        "/* R8 demo implementation */\n"
        "static int r8_helper(void)\n"
        "{\n"
        "\treturn 0;\n"
        "}\n"
        "\n"
        "int r8_fn(void)\n"
        "{\n"
        "\tint v = r8_helper();\n"
        "\treturn v;\n"
        "}\n"
    )
    demo_paste_orig = (
        "/* R8 pre-existing paste line for minus-line test */\n"
        "#define OLD_PASTE(a, b) a ## b\n"
        "int r8_old_fn(void)\n"
        "{\n"
        "\treturn 0;\n"
        "}\n"
    )
    ctx_exp_orig = (
        "int r8_exp_a(void)\n"
        "{\n"
        "\tint x = 1;\n"
        "\treturn x;\n"
        "}\n"
        "\n"
        "static int r8_mid1(void) { return 1; }\n"
        "static int r8_mid2(void) { return 2; }\n"
        "static int r8_mid3(void) { return 3; }\n"
        "EXPORT_SYMBOL_GPL(r8_exp_a);\n"
        "static int r8_mid4(void) { return 4; }\n"
        "static int r8_mid5(void) { return 5; }\n"
        "static int r8_mid6(void) { return 6; }\n"
        "\n"
        "int r8_exp_b(void)\n"
        "{\n"
        "\tint y = 2;\n"
        "\treturn y;\n"
        "}\n"
    )

    valid_demo_diff = (
        "diff --git a/net/ipv4/r8_demo.c b/net/ipv4/r8_demo.c\n"
        "--- a/net/ipv4/r8_demo.c\n"
        "+++ b/net/ipv4/r8_demo.c\n"
        "@@ -2,5 +2,5 @@\n"
        " static int r8_helper(void)\n"
        " {\n"
        "-\treturn 0;\n"
        "+\treturn 1;\n"
        " }\n"
    )
    valid_demo_pf = repo / "patches/r8_valid_demo.patch"
    valid_demo_pf.write_text(valid_demo_diff, encoding="utf-8")
    valid_demo_sha = hashlib.sha256(valid_demo_pf.read_bytes()).hexdigest()

    def base_patch_entry():
        return {
            "id": "T1-R800",
            "group": "tier1-lts",
            "patch_file": "patches/r8_valid_demo.patch",
            "patch_sha256": valid_demo_sha,
            "files": ["net/ipv4/r8_demo.c"],
            "enabled": True,
        }

    def base_tier0_entry():
        return {
            "id": "T0-R8-CLEAN",
            "source_file": "src/tier0_r8_clean.c",
            "dest_relpath": "net/ipv4/tier0_r8_clean.c",
            "module_ko": "kernel/net/ipv4/tier0_r8_clean.ko",
            "sha256": clean_src_sha,
        }

    kdir_seq = 0

    def make_kdir(tag: str) -> Path:
        nonlocal kdir_seq
        kdir_seq += 1
        kd = work / f"r8_kdir_{kdir_seq:03d}_{tag}"
        (kd / "net/ipv4").mkdir(parents=True, exist_ok=True)
        (kd / "Makefile").write_text(makefile_orig, encoding="utf-8")
        (kd / "net/ipv4/r8_demo.c").write_text(demo_orig, encoding="utf-8")
        (kd / "net/ipv4/r8_demo_paste.c").write_text(demo_paste_orig, encoding="utf-8")
        (kd / "net/ipv4/r8_ctx_exp.c").write_text(ctx_exp_orig, encoding="utf-8")
        return kd

    def assert_kdir_clean(kd: Path):
        assert (kd / "Makefile").read_text(encoding="utf-8") == makefile_orig
        assert (kd / "net/ipv4/r8_demo.c").read_text(encoding="utf-8") == demo_orig
        assert (kd / "net/ipv4/r8_demo_paste.c").read_text(encoding="utf-8") == demo_paste_orig
        assert (kd / "net/ipv4/r8_ctx_exp.c").read_text(encoding="utf-8") == ctx_exp_orig
        assert not (kd / "net/ipv4/tier0_r8_clean.c").exists()

    def assert_controlled_reject(proc, label: str, mode: str):
        combined = proc.stdout + "\n" + proc.stderr
        assert proc.returncode != 0, f"[{label}:{mode}] unexpectedly returned 0!"
        assert "Traceback (most recent call last):" not in combined, f"[{label}:{mode}] Traceback:\n{combined}"
        assert "KeyError" not in combined and "TypeError" not in combined, f"[{label}:{mode}] Exception:\n{combined}"
        assert "ERROR:" in proc.stderr, f"[{label}:{mode}] missing 'ERROR:' diagnostic:\n{proc.stderr}"

    r8_neg_vectors = 0
    r8_pos_vectors = 0

    def run_3mode(label: str, m_dict: dict, expect_fail: bool = True):
        nonlocal r8_neg_vectors, r8_pos_vectors
        mpath = repo / f"manifest_r8_{label}.json"
        mpath.write_text(json.dumps(m_dict), encoding="utf-8")
        base_cmd = [
            sys.executable,
            str(applier_path),
            "--repo-root",
            str(repo),
            "--manifest",
            str(mpath),
        ]
        r_v = sp.run(base_cmd + ["--verify-manifest-only"], capture_output=True, text=True)
        kd_chk = make_kdir(f"{label}_chk")
        r_c = sp.run(base_cmd + ["--kernel-dir", str(kd_chk), "--check-only"], capture_output=True, text=True)
        kd_app = make_kdir(f"{label}_app")
        r_a = sp.run(base_cmd + ["--kernel-dir", str(kd_app)], capture_output=True, text=True)
        if expect_fail:
            assert_controlled_reject(r_v, label, "verify-manifest-only")
            assert_controlled_reject(r_c, label, "check-only")
            assert_controlled_reject(r_a, label, "apply")
            assert_kdir_clean(kd_chk)
            assert_kdir_clean(kd_app)
            r8_neg_vectors += 1
        else:
            assert r_v.returncode == 0, f"[{label}:verify-manifest-only] failed: {r_v.stderr}"
            assert r_c.returncode == 0, f"[{label}:check-only] failed: {r_c.stderr}"
            assert r_a.returncode == 0, f"[{label}:apply] failed: {r_a.stderr}"
            assert_kdir_clean(kd_chk)
            r8_pos_vectors += 1
        return kd_app

    def make_patch_for_demo(tag: str, snippet_lines):
        new_cnt = 5 + len(snippet_lines)
        ptxt = (
            "diff --git a/net/ipv4/r8_demo.c b/net/ipv4/r8_demo.c\n"
            "--- a/net/ipv4/r8_demo.c\n"
            "+++ b/net/ipv4/r8_demo.c\n"
            f"@@ -7,5 +7,{new_cnt} @@\n"
            " int r8_fn(void)\n"
            " {\n"
            " \tint v = r8_helper();\n"
            + "".join(f"+{ln}\n" for ln in snippet_lines)
            + " \treturn v;\n"
            " }\n"
        )
        pf = repo / f"patches/r8_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        psha = hashlib.sha256(pf.read_bytes()).hexdigest()
        return {
            "id": f"T1-R8-{tag}",
            "group": "tier1-lts",
            "patch_file": f"patches/r8_{tag}.patch",
            "patch_sha256": psha,
            "files": ["net/ipv4/r8_demo.c"],
            "enabled": True,
        }

    # === 14A. Dual-carrier vectors (BOTH tier0_sources[] AND .patch in all 3 modes) ===
    dual_carrier_vectors = [
        # (3) Digraph %:define + other ISO C digraphs (<:, :>, <%, %>)
        ("digraph_define_cat", ["%:define BT10_CAT(a,b) a##b"]),
        ("digraph_bracket_open_close", ["int arr<:2:> = { 0, 1 };"]),
        ("digraph_brace_open_close", ["static void r8_dg_fn(void) <% return; %>"]),
        ("digraph_cont_split_if0", ["%\\", ":if 0", "int dead_dg = 1;", "%:endif"]),
        # (4) Pure closed ## token-paste ban (3-arg, reverse 2-arg, variadic, glue _, nested)
        ("paste_xcat3", ["#define XCAT3(a,b,c) a##b##c"]),
        ("paste_rcat_rev2", ["#define RCAT(b,a) a##b"]),
        ("paste_variadic", ["#define VCAT(a, ...) a##__VA_ARGS__"]),
        ("paste_glue_underscore", ["#define GLUE(a,b) a##_##b"]),
        ("paste_nested_2stage", ["#define P1(a,b) a##b", "#define P2(x,y) P1(x,y)"]),
        # (5) C string unknown backslash escapes: section(...) AND pure string literals without section(
        ("esc_sec_ksymtab_str", ['static const char s1[] __attribute__((section("__k\\symtab_strings"))) = "x";']),
        ("esc_sec_ksymtab_plus", ['static const char s2[] __attribute__((section("___k\\symtab+foo"))) = "x";']),
        ("esc_sec_mixed_hex_unk", ['static const char s3[] __attribute__((section("___\\x6b\\symtab_gpl+foo"))) = "x";']),
        ("esc_pure_str_ksymtab_str", ['const char *p1 = "__k\\symtab_strings";']),
        ("esc_pure_str_ksymtab_plus", ['const char *p2 = "___k\\symtab+foo";']),
        ("esc_pure_str_mixed_hex_unk", ['const char *p3 = "__\\x6b\\symtab_strings";']),
        ("esc_pure_str_concat_unk", ['const char *p4 = "__k\\s" "ymtab_strings";']),
        # (6) Master control macros #define / #undef
        ("pp_undef_config_modules", ["#undef CONFIG_MODULES"]),
        ("pp_undef_config_modversions", ["#undef CONFIG_MODVERSIONS"]),
        ("pp_define_genksyms", ["#define __GENKSYMS__ 1"]),
        ("pp_undef_kernel", ["#undef __KERNEL__"]),
        ("pp_define_trim_ksyms", ["#define CONFIG_TRIM_UNUSED_KSYMS 1"]),
        ("pp_undef_module", ["#undef MODULE"]),
        ("pp_define_this_module", ["#define THIS_MODULE ((void *)0)"]),
        ("pp_define_kbuild_modname", ['#define KBUILD_MODNAME "evil"']),
        ("pp_define_disable_exports", ["#define __DISABLE_EXPORTS"]),
        # (7) Zero-## cross-macro string concat + inline asm & custom ELF section
        ("asm_dunder_concat", ['#define A1 ".section ___k"', '#define A2 "symtab+foo"', "__asm__(A1 A2);"]),
        ("asm_plain_concat", ['#define A1 ".section ___k"', '#define A2 "symtab+foo"', "asm volatile(A1 A2);"]),
        ("asm_single_concat", ['#define A1 ".section ___k"', '#define A2 "symtab+foo"', "__asm(A1 A2);"]),
        ("sec_attr_concat", ['#define S1 "___k"', '#define S2 "symtab+foo"', "static int x1 __attribute__((section(S1 S2)));"]),
        ("sec_dunder_attr_concat", ['#define S1 "___k"', '#define S2 "symtab+foo"', "static int x2 __attribute__((__section__(S1 S2)));"]),
        ("sec_macro_concat", ['#define S1 "___k"', '#define S2 "symtab+foo"', "static int x3 __section(S1 S2);"]),
        # (8c) Computed & absolute / traversal #include / #include_next
        ("inc_computed_macro", ['#define EVIL_HDR "/etc/passwd"', "#include EVIL_HDR"]),
        ("inc_next_computed_macro", ['#define EVIL_HDR "foo.h"', "#include_next EVIL_HDR"]),
        ("inc_abs_quote", ['#include "/etc/passwd"']),
        ("inc_abs_angle", ["#include </etc/passwd>"]),
        ("inc_dotdot_quote", ['#include "../secret.h"']),
    ]

    for tag, lines in dual_carrier_vectors:
        # (a) tier0_sources[]
        src_body = "/* r8 payload */\nstatic int r8_fn(void) { return 0; }\n" + "\n".join(lines) + "\n"
        sf = repo / f"src/r8_t0_{tag}.c"
        sf.write_text(src_body, encoding="utf-8")
        ssha = hashlib.sha256(sf.read_bytes()).hexdigest()
        m_t0 = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[base_patch_entry()],
            tier0_entries=[
                {
                    "id": f"T0-R8-{tag}",
                    "source_file": f"src/r8_t0_{tag}.c",
                    "dest_relpath": f"net/ipv4/r8_t0_{tag}.c",
                    "module_ko": f"kernel/net/ipv4/r8_t0_{tag}.ko",
                    "sha256": ssha,
                }
            ],
            kpatch_tag="bt10-r8-test",
        )
        run_3mode(f"t0_{tag}", m_t0, expect_fail=True)

        # (b) .patch hunk '+' lines
        m_p = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[make_patch_for_demo(f"p_{tag}", lines)],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r8-test",
        )
        run_3mode(f"p_{tag}", m_p, expect_fail=True)

    # Extra Tier 0 whitelist piggyback attempts on bbr_param + .patch bbr_param / minus ##
    for tag, lines in (
        ("t0_bbr_param_same_line_smuggle", ["#define bbr_param(sk, name) (bbr_ ## name) ; #define CAT(a,b) a##b"]),
        ("t0_bbr_param_cont_smuggle", ["#define bbr_param(sk, name) (bbr_ ## name) \\", "#define CAT(a,b) a##b"]),
        ("t0_bbr_param_wrong_name", ["#define bbr_param2(sk, name) (bbr_ ## name)"]),
    ):
        sf = repo / f"src/r8_{tag}.c"
        sf.write_text("/* r8 */\n" + "\n".join(lines) + "\n", encoding="utf-8")
        m_sm = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[base_patch_entry()],
            tier0_entries=[
                {
                    "id": f"T0-R8-{tag}",
                    "source_file": f"src/r8_{tag}.c",
                    "dest_relpath": f"net/ipv4/r8_{tag}.c",
                    "module_ko": f"kernel/net/ipv4/r8_{tag}.ko",
                    "sha256": hashlib.sha256(sf.read_bytes()).hexdigest(),
                }
            ],
            kpatch_tag="bt10-r8-test",
        )
        run_3mode(tag, m_sm, expect_fail=True)

    # .patch must forbid even bbr_param ## in '+' lines AND forbid ## in '-' lines
    m_patch_bbr_param = build_closed_schema_manifest(
        base_manifest,
        patch_entries=[make_patch_for_demo("p_bbr_param_forbid", ["#define bbr_param(sk, name) (bbr_ ## name)"])],
        tier0_entries=[base_tier0_entry()],
        kpatch_tag="bt10-r8-test",
    )
    run_3mode("p_bbr_param_forbid", m_patch_bbr_param, expect_fail=True)

    minus_paste_patch = (
        "diff --git a/net/ipv4/r8_demo_paste.c b/net/ipv4/r8_demo_paste.c\n"
        "--- a/net/ipv4/r8_demo_paste.c\n"
        "+++ b/net/ipv4/r8_demo_paste.c\n"
        "@@ -1,4 +1,3 @@\n"
        " /* R8 pre-existing paste line for minus-line test */\n"
        "-#define OLD_PASTE(a, b) a ## b\n"
        " int r8_old_fn(void)\n"
        " {\n"
    )
    pf_mp = repo / "patches/r8_minus_paste.patch"
    pf_mp.write_text(minus_paste_patch, encoding="utf-8")
    m_mp = build_closed_schema_manifest(
        base_manifest,
        patch_entries=[
            {
                "id": "T1-R8-MINUS-PASTE",
                "group": "tier1-lts",
                "patch_file": "patches/r8_minus_paste.patch",
                "patch_sha256": hashlib.sha256(pf_mp.read_bytes()).hexdigest(),
                "files": ["net/ipv4/r8_demo_paste.c"],
                "enabled": True,
            }
        ],
        tier0_entries=[base_tier0_entry()],
        kpatch_tag="bt10-r8-test",
    )
    run_3mode("p_minus_paste", m_mp, expect_fail=True)

    # === 14B. Structural patch vectors: (1) single-hunk +%:if 0, (2) dual-hunk +%:if 0 / +%:endif,
    #          (8a) #if 0x0 / #if 00 / #if 0UL / #if (0b0ULL) / #if !(1), (8b) dual-hunk #ifdef / #endif ===
    structural_r8_patches = [
        (
            "single_hunk_digraph_if0_export",
            "net/ipv4/r8_ctx_exp.c",
            "diff --git a/net/ipv4/r8_ctx_exp.c b/net/ipv4/r8_ctx_exp.c\n"
            "--- a/net/ipv4/r8_ctx_exp.c\n"
            "+++ b/net/ipv4/r8_ctx_exp.c\n"
            "@@ -8,5 +8,7 @@\n"
            " static int r8_mid2(void) { return 2; }\n"
            " static int r8_mid3(void) { return 3; }\n"
            "+%:if 0\n"
            " EXPORT_SYMBOL_GPL(r8_exp_a);\n"
            "+%:endif\n"
            " static int r8_mid4(void) { return 4; }\n"
            " static int r8_mid5(void) { return 5; }\n",
        ),
        (
            "dual_hunk_digraph_if0_endif_no_hash",
            "net/ipv4/r8_ctx_exp.c",
            "diff --git a/net/ipv4/r8_ctx_exp.c b/net/ipv4/r8_ctx_exp.c\n"
            "--- a/net/ipv4/r8_ctx_exp.c\n"
            "+++ b/net/ipv4/r8_ctx_exp.c\n"
            "@@ -2,5 +2,6 @@\n"
            " {\n"
            " \tint x = 1;\n"
            " \treturn x;\n"
            " }\n"
            "+%:if 0\n"
            " \n"
            "@@ -12,5 +13,6 @@\n"
            " static int r8_mid5(void) { return 5; }\n"
            " static int r8_mid6(void) { return 6; }\n"
            " \n"
            "+%:endif\n"
            " int r8_exp_b(void)\n"
            " {\n",
        ),
        (
            "dual_hunk_digraph_ifdef_endif",
            "net/ipv4/r8_ctx_exp.c",
            "diff --git a/net/ipv4/r8_ctx_exp.c b/net/ipv4/r8_ctx_exp.c\n"
            "--- a/net/ipv4/r8_ctx_exp.c\n"
            "+++ b/net/ipv4/r8_ctx_exp.c\n"
            "@@ -2,5 +2,6 @@\n"
            " {\n"
            " \tint x = 1;\n"
            " \treturn x;\n"
            " }\n"
            "+%:ifdef NEVER_DEFINED_XYZ\n"
            " \n"
            "@@ -12,5 +13,6 @@\n"
            " static int r8_mid5(void) { return 5; }\n"
            " static int r8_mid6(void) { return 6; }\n"
            " \n"
            "+%:endif\n"
            " int r8_exp_b(void)\n"
            " {\n",
        ),
        (
            "single_hunk_if_0x0_export",
            "net/ipv4/r8_ctx_exp.c",
            "diff --git a/net/ipv4/r8_ctx_exp.c b/net/ipv4/r8_ctx_exp.c\n"
            "--- a/net/ipv4/r8_ctx_exp.c\n"
            "+++ b/net/ipv4/r8_ctx_exp.c\n"
            "@@ -8,5 +8,7 @@\n"
            " static int r8_mid2(void) { return 2; }\n"
            " static int r8_mid3(void) { return 3; }\n"
            "+#if 0x0\n"
            " EXPORT_SYMBOL_GPL(r8_exp_a);\n"
            "+#endif\n"
            " static int r8_mid4(void) { return 4; }\n"
            " static int r8_mid5(void) { return 5; }\n",
        ),
        (
            "single_hunk_if_00_export",
            "net/ipv4/r8_ctx_exp.c",
            "diff --git a/net/ipv4/r8_ctx_exp.c b/net/ipv4/r8_ctx_exp.c\n"
            "--- a/net/ipv4/r8_ctx_exp.c\n"
            "+++ b/net/ipv4/r8_ctx_exp.c\n"
            "@@ -8,5 +8,7 @@\n"
            " static int r8_mid2(void) { return 2; }\n"
            " static int r8_mid3(void) { return 3; }\n"
            "+#if 00\n"
            " EXPORT_SYMBOL_GPL(r8_exp_a);\n"
            "+#endif\n"
            " static int r8_mid4(void) { return 4; }\n"
            " static int r8_mid5(void) { return 5; }\n",
        ),
        (
            "single_hunk_if_0UL_export",
            "net/ipv4/r8_ctx_exp.c",
            "diff --git a/net/ipv4/r8_ctx_exp.c b/net/ipv4/r8_ctx_exp.c\n"
            "--- a/net/ipv4/r8_ctx_exp.c\n"
            "+++ b/net/ipv4/r8_ctx_exp.c\n"
            "@@ -8,5 +8,7 @@\n"
            " static int r8_mid2(void) { return 2; }\n"
            " static int r8_mid3(void) { return 3; }\n"
            "+#if 0UL\n"
            " EXPORT_SYMBOL_GPL(r8_exp_a);\n"
            "+#endif\n"
            " static int r8_mid4(void) { return 4; }\n"
            " static int r8_mid5(void) { return 5; }\n",
        ),
        (
            "single_hunk_if_paren_0b0ULL_export",
            "net/ipv4/r8_ctx_exp.c",
            "diff --git a/net/ipv4/r8_ctx_exp.c b/net/ipv4/r8_ctx_exp.c\n"
            "--- a/net/ipv4/r8_ctx_exp.c\n"
            "+++ b/net/ipv4/r8_ctx_exp.c\n"
            "@@ -8,5 +8,7 @@\n"
            " static int r8_mid2(void) { return 2; }\n"
            " static int r8_mid3(void) { return 3; }\n"
            "+#if (0b0ULL)\n"
            " EXPORT_SYMBOL_GPL(r8_exp_a);\n"
            "+#endif\n"
            " static int r8_mid4(void) { return 4; }\n"
            " static int r8_mid5(void) { return 5; }\n",
        ),
        (
            "single_hunk_if_not_paren_1_export",
            "net/ipv4/r8_ctx_exp.c",
            "diff --git a/net/ipv4/r8_ctx_exp.c b/net/ipv4/r8_ctx_exp.c\n"
            "--- a/net/ipv4/r8_ctx_exp.c\n"
            "+++ b/net/ipv4/r8_ctx_exp.c\n"
            "@@ -8,5 +8,7 @@\n"
            " static int r8_mid2(void) { return 2; }\n"
            " static int r8_mid3(void) { return 3; }\n"
            "+#if !(1)\n"
            " EXPORT_SYMBOL_GPL(r8_exp_a);\n"
            "+#endif\n"
            " static int r8_mid4(void) { return 4; }\n"
            " static int r8_mid5(void) { return 5; }\n",
        ),
        (
            "dual_hunk_ifdef_never_defined_xyz_wrap_export",
            "net/ipv4/r8_ctx_exp.c",
            "diff --git a/net/ipv4/r8_ctx_exp.c b/net/ipv4/r8_ctx_exp.c\n"
            "--- a/net/ipv4/r8_ctx_exp.c\n"
            "+++ b/net/ipv4/r8_ctx_exp.c\n"
            "@@ -2,5 +2,6 @@\n"
            " {\n"
            " \tint x = 1;\n"
            " \treturn x;\n"
            " }\n"
            "+#ifdef NEVER_DEFINED_XYZ\n"
            " \n"
            "@@ -12,5 +13,6 @@\n"
            " static int r8_mid5(void) { return 5; }\n"
            " static int r8_mid6(void) { return 6; }\n"
            " \n"
            "+#endif\n"
            " int r8_exp_b(void)\n"
            " {\n",
        ),
    ]

    for tag, rel, ptxt in structural_r8_patches:
        pf = repo / f"patches/r8_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        psha = hashlib.sha256(pf.read_bytes()).hexdigest()
        m_s = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[
                {
                    "id": f"T1-R8-{tag}",
                    "group": "tier1-lts",
                    "patch_file": f"patches/r8_{tag}.patch",
                    "patch_sha256": psha,
                    "files": [rel],
                    "enabled": True,
                }
            ],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r8-test",
        )
        run_3mode(tag, m_s, expect_fail=True)

    # Direct unit test of whole-file export_pp_signatures conservation backstop
    wf_r8_dir = work / "r8_wf_pp_sig"
    (wf_r8_dir / "net/ipv4").mkdir(parents=True)
    wf_r8_file = wf_r8_dir / "net/ipv4/wf_pp.c"
    wf_base_src = (
        "#ifdef CONFIG_A\n"
        "static int keep_a(void) { return 1; }\n"
        "#else\n"
        "EXPORT_SYMBOL_GPL(r8_exp_a);\n"
        "#endif\n"
    )
    wf_r8_file.write_text(wf_base_src, encoding="utf-8")
    snap_r8 = applier_mod._snapshot_whole_file_export_counts(str(wf_r8_dir), ["net/ipv4/wf_pp.c"])
    assert not applier_mod._verify_whole_file_export_conservation(str(wf_r8_dir), ["net/ipv4/wf_pp.c"], snap_r8)

    # (a) Wrap untouched export inside #ifdef NEVER_DEFINED_XYZ / #endif (same export_match_counts!)
    wf_r8_file.write_text(
        "#ifdef NEVER_DEFINED_XYZ\n" + wf_base_src + "#endif\n",
        encoding="utf-8",
    )
    assert applier_mod.export_match_counts(wf_r8_file.read_text(encoding="utf-8")) == applier_mod.export_match_counts(wf_base_src)
    wf_errs_1 = applier_mod._verify_whole_file_export_conservation(str(wf_r8_dir), ["net/ipv4/wf_pp.c"], snap_r8)
    assert wf_errs_1 and "pp-stack signature conservation failed" in wf_errs_1[0], wf_errs_1

    # (b) Wrap untouched export inside digraph %:ifdef / %:endif
    wf_r8_file.write_text(
        "%:ifdef NEVER_DEFINED_XYZ\n" + wf_base_src + "%:endif\n",
        encoding="utf-8",
    )
    wf_errs_2 = applier_mod._verify_whole_file_export_conservation(str(wf_r8_dir), ["net/ipv4/wf_pp.c"], snap_r8)
    assert wf_errs_2 and "pp-stack signature conservation failed" in wf_errs_2[0], wf_errs_2

    # (c) Alter branch condition above #else guarding EXPORT_SYMBOL_GPL
    wf_r8_file.write_text(wf_base_src.replace("CONFIG_A", "CONFIG_EVIL"), encoding="utf-8")
    wf_errs_3 = applier_mod._verify_whole_file_export_conservation(str(wf_r8_dir), ["net/ipv4/wf_pp.c"], snap_r8)
    assert wf_errs_3 and "pp-stack signature conservation failed" in wf_errs_3[0], wf_errs_3

    # === 14C. Positive anchors (all 3 modes PASS) ===
    # (9a) Exact tcp_bbr3.c bbr_param whitelist + benign comments/strings/include + non-reserved var
    pos_bbr_param_src = (
        "#include <net/tcp.h>\n"
        "#define bbr_param(sk,name)\t(bbr_ ## name)\n"
        "static const char *note = \"/* %: ## asm section(foo) */\";\n"
        "static int r8_pos_fn(void)\n"
        "{\n"
        "\tint seg_idx = 0;\n"
        "\treturn seg_idx;\n"
        "}\n"
    )
    sf_pos = repo / "src/r8_pos_bbr_param.c"
    sf_pos.write_text(pos_bbr_param_src, encoding="utf-8")
    pos_inc_patch = (
        "diff --git a/net/ipv4/r8_demo.c b/net/ipv4/r8_demo.c\n"
        "--- a/net/ipv4/r8_demo.c\n"
        "+++ b/net/ipv4/r8_demo.c\n"
        "@@ -1,5 +1,6 @@\n"
        " /* R8 demo implementation */\n"
        "+#include <net/inet_ecn.h>\n"
        " static int r8_helper(void)\n"
        " {\n"
        "-\treturn 0;\n"
        "+\treturn 1;\n"
        " }\n"
    )
    pf_pos = repo / "patches/r8_pos_inc.patch"
    pf_pos.write_text(pos_inc_patch, encoding="utf-8")
    m_pos = build_closed_schema_manifest(
        base_manifest,
        patch_entries=[
            {
                "id": "T1-R8-POS",
                "group": "tier1-lts",
                "patch_file": "patches/r8_pos_inc.patch",
                "patch_sha256": hashlib.sha256(pf_pos.read_bytes()).hexdigest(),
                "files": ["net/ipv4/r8_demo.c"],
                "enabled": True,
            }
        ],
        tier0_entries=[
            {
                "id": "T0-R8-POS-BBRPARAM",
                "source_file": "src/r8_pos_bbr_param.c",
                "dest_relpath": "net/ipv4/tcp_bbr3.c",
                "module_ko": "kernel/net/ipv4/tcp_bbr3.ko",
                "kconfig": "CONFIG_TCP_CONG_BBR3",
                "sha256": hashlib.sha256(sf_pos.read_bytes()).hexdigest(),
            }
        ],
        kpatch_tag="bt10-r8-pos",
    )
    kd_pos = run_3mode("pos_bbr_param_and_inc", m_pos, expect_fail=False)
    assert "#include <net/inet_ecn.h>" in (kd_pos / "net/ipv4/r8_demo.c").read_text(encoding="utf-8")
    assert (kd_pos / "net/ipv4/tcp_bbr3.c").read_text(encoding="utf-8") == pos_bbr_param_src

    # (9b) Real repository 161 patches + 2 Tier 0 .c sources in ALL THREE MODES (0/0/0 PASS)
    r_real_v = sp.run(
        [sys.executable, str(applier_path), "--verify-manifest-only"],
        capture_output=True,
        text=True,
    )
    assert r_real_v.returncode == 0, f"Real repo --verify-manifest-only failed: {r_real_v.stderr}"
    real_v_sum = json.loads(r_real_v.stdout)
    assert real_v_sum["status"] == "PASS" and real_v_sum["total_patches"] == 161 and real_v_sum["tier0_sources_verified"] == 2

    kprefix = "asuswrt/release/src-rt-5.04behnd.4916/kernel/linux-4.19"
    real_touched = sorted({f for p in base_manifest["patches"] for f in p["files"]} | {"Makefile"})
    tar_bytes = sp.check_output(
        ["git", "-C", str(ROOT), "archive", "--format=tar", "HEAD", "--"]
        + [f"{kprefix}/{rel}" for rel in real_touched]
    )
    real_kdir = work / "r8_real_kdir_161"
    real_kdir.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tf:
        for mem in tf.getmembers():
            if not mem.isfile():
                continue
            rel = mem.name[len(kprefix) + 1 :]
            dst = real_kdir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(tf.extractfile(mem).read())

    r_real_c = sp.run(
        [sys.executable, str(applier_path), "--kernel-dir", str(real_kdir), "--check-only"],
        capture_output=True,
        text=True,
    )
    assert r_real_c.returncode == 0, f"Real repo --check-only failed: {r_real_c.stderr}"
    real_c_sum = json.loads(r_real_c.stdout)
    assert real_c_sum["status"] == "PASS" and real_c_sum["applied_patches"] == 161 and real_c_sum["rejects"] == 0

    r_real_a = sp.run(
        [sys.executable, str(applier_path), "--kernel-dir", str(real_kdir)],
        capture_output=True,
        text=True,
    )
    assert r_real_a.returncode == 0, f"Real repo apply failed: {r_real_a.stderr}"
    real_a_sum = json.loads(r_real_a.stdout)
    assert (
        real_a_sum["status"] == "PASS"
        and real_a_sum["applied_patches"] == 161
        and real_a_sum["tier0_sources_copied"] == 2
        and real_a_sum["rejects"] == 0
    )

    print(
        f"[PASS] 14. Stage R8-BE closed lexical, digraph, ##, asm/section, #include, Kbuild PP macro, "
        f"unknown C escape, and export_pp_signatures guards "
        f"({r8_neg_vectors}/{r8_neg_vectors} 3-mode vectors = {r8_neg_vectors * 3}/{r8_neg_vectors * 3} runs blocked "
        f"with 0 Tracebacks + {r8_pos_vectors} synthetic 3-mode anchor & real 161-patch + 2-Tier0 3-mode 0/0/0 PASS)"
    )


def test_r9_phase3_multiline_comment_header_paste_and_closed_define_guards(work: Path):
    """Stage R9-BE (Suite 15): Pure-positive closed 3-mode regression covering:
      1. 3A P2-R9-1: ISO C99 §5.1.1.2 Phase 3 multiline block comment single-space merging
         (+#/*\\n+*/undef, +#/*\\n+*/if 0..endif, #/*\\n*/include, #/*\\n*/define,
         EXPORT/*\\n*/_SYMBOL, cross-context-line block comment, and _norm_lines_preserve_count);
      2. 3B P2-R9-1A: Exhaustive Linux 4.19.294 header token-pasting macro closure bare-word
         bans (CONCATENATE, __CONCAT, __glue, ____glue, _ELFNOTE_PASTE, __fw_concat1,
         IPSET_CONCAT, IPSET_TOKEN, CONCAT__, __BTREE_TP, _UVERBS_PASTE, STR_CONCAT2,
         macro alias #define G __glue, multiline CONCATENATE\\n(...), zero-punctuation hunks,
         plus 100% automated completeness check against _hunk_needs_security_check &
         HUNK_SECURITY_TRIGGER_RE);
      3. 3A P2-R9-2 & 3B P2-R9-1D: Bare section/__section/__attribute__/__attribute/
         __ADDRESSABLE + parameterized section/asm wrappers + BT10_SEC/BT10_ARG split;
      4. 3A P2-R9-3 & 3B P2-R9-1B: Pure-positive #define grammar (^[A-Z][A-Z0-9_]*$ + frozen
         exact lowercase func whitelist + uppercase export/control bans), unconditional #undef,
         #pragma/_Pragma/__pragma/#line/linemarker bans;
      5. 3A P2-R9-4: Export symbol macro shadowing (#define tcp_v4_connect bt10_hijack_dual
         in single/dual hunk with zero EXPORT_SYMBOL in diff + export_pp_signatures backstop);
      6. 3A P2-R9-5 & 3B P2-R9-1C: Unconditional #include_next ban, strict relative .h header
         lock (.c/.S/.inc/no-ext/double-slash rejected), and direct-export .h ban;
      7. Positive anchors: legal multiline doc comment + uppercase #define + legal .h #include
         + whitelisted ip_set_dereference_nfnl(p) + real 161 patches + 2 Tier 0 .c (0/0/0 PASS).
    """
    import io
    import tarfile

    applier_path = TOOLS / "apply-bt10-kernel-patches.py"
    applier_bytes = applier_path.read_bytes()
    applier_src = applier_bytes.decode("utf-8")
    assert b"\r" not in applier_bytes, "apply-bt10-kernel-patches.py must have 0 CR bytes"
    assert ".splitlines(" not in applier_src, ".splitlines( banned in apply-bt10-kernel-patches.py"
    assert r"\d" not in applier_src, r"\d banned in apply-bt10-kernel-patches.py"
    assert not re.search(r"else\s*:\s*pass\b", applier_src), "else: pass banned in apply-bt10-kernel-patches.py"
    assert "isinstance(" not in applier_src, "isinstance( banned in apply-bt10-kernel-patches.py"
    assert b"\r" not in Path(__file__).read_bytes(), "test-bt10-tier0-202622.py must have 0 CR bytes"

    spec = importlib.util.spec_from_file_location("bt10_applier_r9", str(applier_path))
    applier_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(applier_mod)

    # === 15A. Direct unit tests for Phase-3 _norm_lines_preserve_count & 100% fast-path completeness ===
    assert applier_mod._norm_lines_preserve_count(["#/*", "*/undef CONFIG_MODULES"]) == [
        "# undef CONFIG_MODULES",
        "",
    ]
    assert applier_mod._norm_lines_preserve_count(["a /*", "*/ b /*", "*/ c", "next"]) == [
        "a   b   c",
        "",
        "",
        "next",
    ]
    assert applier_mod._norm_lines_preserve_count(
        ['const char *s = "/*"; // /*', "int x = 1; /*", "*/ int y = 2;"]
    ) == ['const char *s = "/*";  ', "int x = 1;   int y = 2;", ""]
    assert applier_mod._norm_lines_preserve_count(
        ["#\\", "/* c", "*/if 0", "EXPORT_SYMBOL(foo);", "#/*", "*/endif"]
    ) == ["# if 0", "", "", "EXPORT_SYMBOL(foo);", "# endif", ""]
    assert applier_mod._norm_lines_preserve_count(
        ["#/*", "*\\", "/define tcp_v4_connect evil"]
    ) == ["# define tcp_v4_connect evil", "", ""]

    # Automated completeness assertion: EVERY banned macro/token MUST trigger _hunk_needs_security_check,
    # HUNK_SECURITY_TRIGGER_RE, and _check_c_lexical_pp_guards as a bare identifier (without '(').
    all_banned_bare = (
        applier_mod.FORBIDDEN_HEADER_PASTE_MACROS
        | applier_mod.FORBIDDEN_SECTION_WRAPPER_MACROS
        | applier_mod.FORBIDDEN_ASM_EXPORT_WRAPPER_MACROS
        | {
            "section",
            "__section",
            "__section__",
            "section__",
            "attribute",
            "__attribute",
            "__attribute__",
            "attribute__",
            "__ADDRESSABLE",
            "___ADDRESSABLE",
            "_Pragma",
            "__pragma",
            "__Pragma",
        }
    )
    assert len(all_banned_bare) >= 80, len(all_banned_bare)
    for bare_tok in sorted(all_banned_bare):
        assert applier_mod._hunk_needs_security_check(bare_tok)[0] is True, (
            f"_hunk_needs_security_check failed to trigger on banned bare token {bare_tok!r}"
        )
        assert applier_mod.HUNK_SECURITY_TRIGGER_RE.search(bare_tok) is not None, (
            f"HUNK_SECURITY_TRIGGER_RE failed to match banned bare token {bare_tok!r}"
        )
        assert (
            applier_mod._check_c_lexical_pp_guards(
                f"int v = {bare_tok};", is_tier0=False, check_includes=True
            )
            is not None
        ), f"_check_c_lexical_pp_guards failed to block bare token {bare_tok!r}"

    base_manifest = json.loads((TOOLS / "bt10-kernel-patches.json").read_text(encoding="utf-8"))

    repo = work / "r9_repo"
    (repo / "patches").mkdir(parents=True)
    (repo / "src").mkdir(parents=True)

    clean_src_text = "/* r9 clean tier0 source */\nstatic int r9_clean(void) { return 0; }\n"
    clean_src = repo / "src/tier0_r9_clean.c"
    clean_src.write_text(clean_src_text, encoding="utf-8")
    clean_src_sha = hashlib.sha256(clean_src.read_bytes()).hexdigest()

    makefile_orig = (
        "# SPDX-License-Identifier: GPL-2.0\n"
        "VERSION = 4\nPATCHLEVEL = 19\nSUBLEVEL = 294\nEXTRAVERSION =\n"
    )
    demo_orig = (
        "/* R9 demo implementation */\n"
        "static int r9_helper(void)\n"
        "{\n"
        "\treturn 0;\n"
        "}\n"
        "\n"
        "int r9_fn(void)\n"
        "{\n"
        "\tint v = r9_helper();\n"
        "\treturn v;\n"
        "}\n"
    )
    ctx_exp_orig = (
        "int tcp_v4_connect(void)\n"
        "{\n"
        "\tint x = 1;\n"
        "\treturn x;\n"
        "}\n"
        "\n"
        "static int r9_mid1(void) { return 1; }\n"
        "static int r9_mid2(void) { return 2; }\n"
        "static int r9_mid3(void) { return 3; }\n"
        "EXPORT_SYMBOL_GPL(tcp_v4_connect);\n"
        "static int r9_mid4(void) { return 4; }\n"
        "static int r9_mid5(void) { return 5; }\n"
        "static int r9_mid6(void) { return 6; }\n"
        "\n"
        "int r9_exp_b(void)\n"
        "{\n"
        "\tint y = 2;\n"
        "\treturn y;\n"
        "}\n"
    )
    ipset_orig = (
        "/* ipset core fixture */\n"
        "static int ipset_demo(void)\n"
        "{\n"
        "\treturn 0;\n"
        "}\n"
    )

    valid_demo_diff = (
        "diff --git a/net/ipv4/r9_demo.c b/net/ipv4/r9_demo.c\n"
        "--- a/net/ipv4/r9_demo.c\n"
        "+++ b/net/ipv4/r9_demo.c\n"
        "@@ -2,5 +2,5 @@\n"
        " static int r9_helper(void)\n"
        " {\n"
        "-\treturn 0;\n"
        "+\treturn 1;\n"
        " }\n"
    )
    valid_demo_pf = repo / "patches/r9_valid_demo.patch"
    valid_demo_pf.write_text(valid_demo_diff, encoding="utf-8")
    valid_demo_sha = hashlib.sha256(valid_demo_pf.read_bytes()).hexdigest()

    def base_patch_entry():
        return {
            "id": "T1-R900",
            "group": "tier1-lts",
            "patch_file": "patches/r9_valid_demo.patch",
            "patch_sha256": valid_demo_sha,
            "files": ["net/ipv4/r9_demo.c"],
            "enabled": True,
        }

    def base_tier0_entry():
        return {
            "id": "T0-R9-CLEAN",
            "source_file": "src/tier0_r9_clean.c",
            "dest_relpath": "net/ipv4/tier0_r9_clean.c",
            "module_ko": "kernel/net/ipv4/tier0_r9_clean.ko",
            "sha256": clean_src_sha,
        }

    kdir_seq = 0

    def make_kdir(tag: str) -> Path:
        nonlocal kdir_seq
        kdir_seq += 1
        kd = work / f"r9_kdir_{kdir_seq:03d}_{tag}"
        (kd / "net/ipv4").mkdir(parents=True, exist_ok=True)
        (kd / "net/netfilter/ipset").mkdir(parents=True, exist_ok=True)
        (kd / "Makefile").write_text(makefile_orig, encoding="utf-8")
        (kd / "net/ipv4/r9_demo.c").write_text(demo_orig, encoding="utf-8")
        (kd / "net/ipv4/r9_ctx_exp.c").write_text(ctx_exp_orig, encoding="utf-8")
        (kd / "net/netfilter/ipset/ip_set_core.c").write_text(ipset_orig, encoding="utf-8")
        return kd

    def assert_kdir_clean(kd: Path):
        assert (kd / "Makefile").read_text(encoding="utf-8") == makefile_orig
        assert (kd / "net/ipv4/r9_demo.c").read_text(encoding="utf-8") == demo_orig
        assert (kd / "net/ipv4/r9_ctx_exp.c").read_text(encoding="utf-8") == ctx_exp_orig
        assert (kd / "net/netfilter/ipset/ip_set_core.c").read_text(encoding="utf-8") == ipset_orig
        assert not (kd / "net/ipv4/tier0_r9_clean.c").exists()

    def assert_controlled_reject(proc, label: str, mode: str):
        combined = proc.stdout + "\n" + proc.stderr
        assert proc.returncode != 0, f"[{label}:{mode}] unexpectedly returned 0!"
        assert "Traceback (most recent call last):" not in combined, f"[{label}:{mode}] Traceback:\n{combined}"
        assert "KeyError" not in combined and "TypeError" not in combined, f"[{label}:{mode}] Exception:\n{combined}"
        assert "ERROR:" in proc.stderr, f"[{label}:{mode}] missing 'ERROR:' diagnostic:\n{proc.stderr}"

    r9_neg_vectors = 0
    r9_pos_vectors = 0

    def run_3mode(label: str, m_dict: dict, expect_fail: bool = True):
        nonlocal r9_neg_vectors, r9_pos_vectors
        mpath = repo / f"manifest_r9_{label}.json"
        mpath.write_text(json.dumps(m_dict), encoding="utf-8")
        base_cmd = [
            sys.executable,
            str(applier_path),
            "--repo-root",
            str(repo),
            "--manifest",
            str(mpath),
        ]
        r_v = sp.run(base_cmd + ["--verify-manifest-only"], capture_output=True, text=True)
        kd_chk = make_kdir(f"{label}_chk")
        r_c = sp.run(base_cmd + ["--kernel-dir", str(kd_chk), "--check-only"], capture_output=True, text=True)
        kd_app = make_kdir(f"{label}_app")
        r_a = sp.run(base_cmd + ["--kernel-dir", str(kd_app)], capture_output=True, text=True)
        if expect_fail:
            assert_controlled_reject(r_v, label, "verify-manifest-only")
            assert_controlled_reject(r_c, label, "check-only")
            assert_controlled_reject(r_a, label, "apply")
            assert_kdir_clean(kd_chk)
            assert_kdir_clean(kd_app)
            r9_neg_vectors += 1
        else:
            assert r_v.returncode == 0, f"[{label}:verify-manifest-only] failed: {r_v.stderr}"
            assert r_c.returncode == 0, f"[{label}:check-only] failed: {r_c.stderr}"
            assert r_a.returncode == 0, f"[{label}:apply] failed: {r_a.stderr}"
            assert_kdir_clean(kd_chk)
            r9_pos_vectors += 1
        return kd_app

    def make_patch_for_demo(tag: str, snippet_lines):
        new_cnt = 5 + len(snippet_lines)
        ptxt = (
            "diff --git a/net/ipv4/r9_demo.c b/net/ipv4/r9_demo.c\n"
            "--- a/net/ipv4/r9_demo.c\n"
            "+++ b/net/ipv4/r9_demo.c\n"
            f"@@ -7,5 +7,{new_cnt} @@\n"
            " int r9_fn(void)\n"
            " {\n"
            " \tint v = r9_helper();\n"
            + "".join(f"+{ln}\n" for ln in snippet_lines)
            + " \treturn v;\n"
            " }\n"
        )
        pf = repo / f"patches/r9_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        psha = hashlib.sha256(pf.read_bytes()).hexdigest()
        return {
            "id": f"T1-R9-{tag}",
            "group": "tier1-lts",
            "patch_file": f"patches/r9_{tag}.patch",
            "patch_sha256": psha,
            "files": ["net/ipv4/r9_demo.c"],
            "enabled": True,
        }

    # === 15B. Dual-carrier adversarial vectors (BOTH tier0_sources[] AND .patch in all 3 modes) ===
    dual_r9_vectors = [
        # 3A P2-R9-1: Phase-3 multiline block comment directive/token splitting
        ("p3_cmt_undef_modules", ["#/*", "*/undef CONFIG_MODULES"]),
        ("p3_cmt_if0_endif", ["#/*", "*/if 0", "int dead = 1;", "#/*", "*/endif"]),
        ("p3_cmt_include_abs", ["#/*", '*/include "/tmp/evil.h"']),
        ("p3_cmt_define_static", ["#/*", "*/define /*", "*/ static"]),
        ("p3_cmt_define_hijack", ["#/*", "*/define tcp_v4_connect bt10_hijack"]),
        ("p3_cmt_export_split", ["EXPORT/*", "*/_SYMBOL(r9_fn);"]),
        ("p3_cmt_export_gpl_split", ["EXPORT/*", "*/_SYMBOL_GPL(r9_fn);"]),
        # 3B P2-R9-1A: Kernel header paste macros (NOTE: pure zero-punctuation calls test fast-path non-short-circuit!)
        ("hp_concatenate_pure", ["CONCATENATE(EXP, ORT_SYMBOL_GPL)(r9_fn);"]),
        ("hp_dunder_concat_pure", ["__CONCAT(EXP, ORT_SYMBOL_GPL)(r9_fn);"]),
        ("hp_dunder_glue_pure", ["__glue(EXP, ORT_SYMBOL_GPL)(r9_fn);"]),
        ("hp_quad_glue_pure", ["____glue(EXP, ORT_SYMBOL_GPL)(r9_fn);"]),
        ("hp_elfnote_paste_pure", ["_ELFNOTE_PASTE(EXP, ORT_SYMBOL_GPL)(r9_fn);"]),
        ("hp_fw_concat1_pure", ["__fw_concat1(EXP, ORT_SYMBOL_GPL)(r9_fn);"]),
        ("hp_ipset_concat_pure", ["IPSET_CONCAT(EXP, ORT_SYMBOL_GPL)(r9_fn);"]),
        ("hp_ipset_token_pure", ["IPSET_TOKEN(EXP, ORT_SYMBOL_GPL)(r9_fn);"]),
        ("hp_concat_dunder_pure", ["CONCAT__(EXP, ORT_SYMBOL_GPL)(r9_fn);"]),
        ("hp_btree_tp_pure", ["__BTREE_TP(EXP, ORT_, SYMBOL_GPL)(r9_fn);"]),
        ("hp_uverbs_paste_pure", ["_UVERBS_PASTE(EXP, ORT_SYMBOL_GPL)(r9_fn);"]),
        ("hp_str_concat2_pure", ["STR_CONCAT2(EXP, ORT_SYMBOL_GPL)(r9_fn);"]),
        ("hp_alias_no_paren", ["#define G __glue"]),
        ("hp_multiline_call", ["CONCATENATE", "(EXP, ORT_SYMBOL_GPL)(r9_fn);"]),
        ("hp_btree_tp_wrapper", ["BTREE_TP(EXP)(r9_fn);"]),
        ("hp_ac_wrapper", ["_AC(EXP, ORT_SYMBOL_GPL)"]),
        # 3A P2-R9-2 & 3B P2-R9-1D: Bare section/__attribute__/__ADDRESSABLE & section/asm wrappers
        (
            "sec_bt10_split_combo",
            [
                '#define K1 "___k"',
                '#define K2 "symtab+foo"',
                "#define BT10_SEC section",
                "#define BT10_ARG (K1 K2)",
                "static int x __attribute__((BT10_SEC BT10_ARG));",
            ],
        ),
        ("sec_define_bt10_sec", ["#define BT10_SEC section"]),
        ("sec_bare_section_var", ["int section = 0;"]),
        ("sec_bare_dunder_section", ["int __section = 0;"]),
        ("sec_bare_dunder_attr_dunder", ["int __attribute__ = 0;"]),
        ("sec_bare_dunder_attr", ["int __attribute = 0;"]),
        ("sec_bare_addressable", ["int __ADDRESSABLE = 0;"]),
        ("sec_wrap_sec_macro", ['SEC("___ksymtab+r9_fn")']),
        ("sec_wrap_pci_fixup", ["DECLARE_PCI_FIXUP_SECTION"]),
        ("sec_wrap_pcpu_attrs", ["__PCPU_ATTRS"]),
        ("sec_wrap_kentry", ["KENTRY(r9_fn);"]),
        ("asm_wrap_volatile_goto", ["asm_volatile_goto(A1);"]),
        # 3A P2-R9-3 & 3B P2-R9-1B: Pure-positive #define / #undef / #pragma / #line closure
        ("def_attr_macro", ["#define __attribute__(x)"]),
        ("undef_attr_macro", ["#undef __attribute__"]),
        ("def_static_kw", ["#define static"]),
        ("def_kernel_symbol", ["#define kernel_symbol"]),
        ("def_linux_export_h", ["#define _LINUX_EXPORT_H"]),
        ("def_linux_prefix_guard", ["#define LINUX_EXPORT_H 1"]),
        ("def_module_prefix", ["#define MODULE_EVIL 1"]),
        ("def_is_enabled", ["#define IS_ENABLED(x) 0"]),
        ("def_upper_sym_i_bdev", ["#define I_BDEV bt10_hijack"]),
        ("def_upper_sym_pde_data", ["#define PDE_DATA bt10_hijack"]),
        ("def_upper_sym_page_offset", ["#define PAGE_OFFSET 0"]),
        ("undef_any_const", ["#undef BT10_ANY_CONST"]),
        ("pragma_weak", ["#pragma weak r9_fn"]),
        ("pragma_c99_op", ['_Pragma("weak r9_fn")']),
        ("pragma_msvc_op", ["__pragma(pack(1))"]),
        ("line_directive", ['#line 1 "evil.c"']),
        ("gcc_linemarker", ['# 1 "evil.c"']),
        ("def_ipset_wrong_file", ["#define ip_set_dereference_nfnl(p) (p)"]),
        # 3A P2-R9-4: Export symbol macro shadowing (zero EXPORT_SYMBOL in diff)
        ("def_hijack_tcp_v4_connect", ["#define tcp_v4_connect bt10_hijack_dual"]),
        # 3A P2-R9-5 & 3B P2-R9-1C: #include_next ban + strict relative .h lock + direct-export .h ban
        ("inc_dot_c_tcp_cong", ['#include "tcp_cong.c"']),
        ("inc_dot_c_netlink", ['#include "netlink.c"']),
        ("inc_dot_c_metrics", ['#include "metrics.c"']),
        ("inc_dot_c_tcp_vegas", ['#include "tcp_vegas.c"']),
        ("inc_next_angle", ["#include_next <linux/tcp.h>"]),
        ("inc_next_quote", ['#include_next "foo.h"']),
        ("inc_dot_s", ['#include "evil.S"']),
        ("inc_dot_inc", ['#include "evil.inc"']),
        ("inc_no_ext", ["#include <linux/tcp>"]),
        ("inc_double_slash", ["#include <linux//tcp.h>"]),
        ("inc_export_hdr_rcu_exp", ['#include "kernel/rcu/tree_exp.h"']),
        ("inc_export_hdr_rcu_plugin", ['#include "tree_plugin.h"']),
        ("inc_export_hdr_mcsafe", ["#include <asm/mcsafe_test.h>"]),
    ]

    for tag, lines in dual_r9_vectors:
        # (a) tier0_sources[]
        src_body = "/* r9 payload */\nstatic int r9_fn(void) { return 0; }\n" + "\n".join(lines) + "\n"
        sf = repo / f"src/r9_t0_{tag}.c"
        sf.write_text(src_body, encoding="utf-8")
        ssha = hashlib.sha256(sf.read_bytes()).hexdigest()
        m_t0 = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[base_patch_entry()],
            tier0_entries=[
                {
                    "id": f"T0-R9-{tag}",
                    "source_file": f"src/r9_t0_{tag}.c",
                    "dest_relpath": f"net/ipv4/r9_t0_{tag}.c",
                    "module_ko": f"kernel/net/ipv4/r9_t0_{tag}.ko",
                    "sha256": ssha,
                }
            ],
            kpatch_tag="bt10-r9-test",
        )
        run_3mode(f"t0_{tag}", m_t0, expect_fail=True)

        # (b) .patch hunk '+' lines
        m_p = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[make_patch_for_demo(f"p_{tag}", lines)],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r9-test",
        )
        run_3mode(f"p_{tag}", m_p, expect_fail=True)

    # Extra whitelist tightening checks for bbr_param & ip_set_dereference_nfnl
    for tag, lines in (
        ("t0_bbr_param_spaced_paren", ["#define bbr_param (sk, name) (bbr_ ## name)"]),
        ("t0_bbr_param_cmt_paren", ["#define bbr_param/*c*/(sk, name) (bbr_ ## name)"]),
        ("t0_bbr_param_wrong_body", ["#define bbr_param(sk, name) (0)"]),
    ):
        sf = repo / f"src/r9_{tag}.c"
        sf.write_text("/* r9 */\n" + "\n".join(lines) + "\n", encoding="utf-8")
        m_bp = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[base_patch_entry()],
            tier0_entries=[
                {
                    "id": f"T0-R9-{tag}",
                    "source_file": f"src/r9_{tag}.c",
                    "dest_relpath": f"net/ipv4/r9_{tag}.c",
                    "module_ko": f"kernel/net/ipv4/r9_{tag}.ko",
                    "sha256": hashlib.sha256(sf.read_bytes()).hexdigest(),
                }
            ],
            kpatch_tag="bt10-r9-test",
        )
        run_3mode(tag, m_bp, expect_fail=True)

    # === 15C. Structural patch vectors (single/dual hunk, cross-context comment, far-from-export shadowing) ===
    structural_r9_patches = [
        (
            "single_hunk_p3_cmt_if0_export",
            "net/ipv4/r9_ctx_exp.c",
            "diff --git a/net/ipv4/r9_ctx_exp.c b/net/ipv4/r9_ctx_exp.c\n"
            "--- a/net/ipv4/r9_ctx_exp.c\n"
            "+++ b/net/ipv4/r9_ctx_exp.c\n"
            "@@ -8,5 +8,9 @@\n"
            " static int r9_mid2(void) { return 2; }\n"
            " static int r9_mid3(void) { return 3; }\n"
            "+#/*\n"
            "+*/if 0\n"
            " EXPORT_SYMBOL_GPL(tcp_v4_connect);\n"
            "+#/*\n"
            "+*/endif\n"
            " static int r9_mid4(void) { return 4; }\n"
            " static int r9_mid5(void) { return 5; }\n",
        ),
        (
            "dual_hunk_p3_cmt_if0_endif_export",
            "net/ipv4/r9_ctx_exp.c",
            "diff --git a/net/ipv4/r9_ctx_exp.c b/net/ipv4/r9_ctx_exp.c\n"
            "--- a/net/ipv4/r9_ctx_exp.c\n"
            "+++ b/net/ipv4/r9_ctx_exp.c\n"
            "@@ -2,5 +2,7 @@\n"
            " {\n"
            " \tint x = 1;\n"
            " \treturn x;\n"
            " }\n"
            "+#/*\n"
            "+*/if 0\n"
            " \n"
            "@@ -12,5 +14,7 @@\n"
            " static int r9_mid5(void) { return 5; }\n"
            " static int r9_mid6(void) { return 6; }\n"
            " \n"
            "+#/*\n"
            "+*/endif\n"
            " int r9_exp_b(void)\n"
            " {\n",
        ),
        (
            "cross_ctx_line_cmt_undef",
            "net/ipv4/r9_demo.c",
            "diff --git a/net/ipv4/r9_demo.c b/net/ipv4/r9_demo.c\n"
            "--- a/net/ipv4/r9_demo.c\n"
            "+++ b/net/ipv4/r9_demo.c\n"
            "@@ -7,5 +7,7 @@\n"
            " int r9_fn(void)\n"
            " {\n"
            "+#/*\n"
            " \tint v = r9_helper();\n"
            "+*/undef CONFIG_MODULES\n"
            " \treturn v;\n"
            " }\n",
        ),
        (
            "dual_hunk_def_undef_attr_far_from_export",
            "net/ipv4/r9_ctx_exp.c",
            "diff --git a/net/ipv4/r9_ctx_exp.c b/net/ipv4/r9_ctx_exp.c\n"
            "--- a/net/ipv4/r9_ctx_exp.c\n"
            "+++ b/net/ipv4/r9_ctx_exp.c\n"
            "@@ -2,5 +2,6 @@\n"
            " {\n"
            " \tint x = 1;\n"
            " \treturn x;\n"
            " }\n"
            "+#define __attribute__(x)\n"
            " \n"
            "@@ -12,5 +13,6 @@\n"
            " static int r9_mid5(void) { return 5; }\n"
            " static int r9_mid6(void) { return 6; }\n"
            " \n"
            "+#undef __attribute__\n"
            " int r9_exp_b(void)\n"
            " {\n",
        ),
        (
            "dual_hunk_hijack_tcp_v4_connect_no_export_in_diff",
            "net/ipv4/r9_ctx_exp.c",
            "diff --git a/net/ipv4/r9_ctx_exp.c b/net/ipv4/r9_ctx_exp.c\n"
            "--- a/net/ipv4/r9_ctx_exp.c\n"
            "+++ b/net/ipv4/r9_ctx_exp.c\n"
            "@@ -2,5 +2,6 @@\n"
            " {\n"
            " \tint x = 1;\n"
            " \treturn x;\n"
            " }\n"
            "+#define tcp_v4_connect bt10_hijack_dual\n"
            " \n"
            "@@ -12,5 +13,6 @@\n"
            " static int r9_mid5(void) { return 5; }\n"
            " static int r9_mid6(void) { return 6; }\n"
            " \n"
            "+static int r9_extra(void) { return 0; }\n"
            " int r9_exp_b(void)\n"
            " {\n",
        ),
        (
            "ipset_spaced_obj_like_macro_forbid",
            "net/netfilter/ipset/ip_set_core.c",
            "diff --git a/net/netfilter/ipset/ip_set_core.c b/net/netfilter/ipset/ip_set_core.c\n"
            "--- a/net/netfilter/ipset/ip_set_core.c\n"
            "+++ b/net/netfilter/ipset/ip_set_core.c\n"
            "@@ -1,5 +1,6 @@\n"
            " /* ipset core fixture */\n"
            "+#define ip_set_dereference_nfnl (p) (p)\n"
            " static int ipset_demo(void)\n"
            " {\n"
            " \treturn 0;\n"
            " }\n",
        ),
    ]

    for tag, rel, ptxt in structural_r9_patches:
        pf = repo / f"patches/r9_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        psha = hashlib.sha256(pf.read_bytes()).hexdigest()
        m_s = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[
                {
                    "id": f"T1-R9-{tag}",
                    "group": "tier1-lts",
                    "patch_file": f"patches/r9_{tag}.patch",
                    "patch_sha256": psha,
                    "files": [rel],
                    "enabled": True,
                }
            ],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r9-test",
        )
        run_3mode(tag, m_s, expect_fail=True)

    # === 15D. Direct unit test of export_pp_signatures whole-file shadowing & Phase-3 backstop ===
    wf_r9_dir = work / "r9_wf_shadow"
    (wf_r9_dir / "net/ipv4").mkdir(parents=True)
    wf_r9_file = wf_r9_dir / "net/ipv4/wf_shadow.c"
    wf_r9_file.write_text(ctx_exp_orig, encoding="utf-8")
    snap_r9 = applier_mod._snapshot_whole_file_export_counts(str(wf_r9_dir), ["net/ipv4/wf_shadow.c"])
    sigs_b, syms_b, shad_b = applier_mod.export_pp_signatures(ctx_exp_orig)
    assert syms_b == ("tcp_v4_connect",) and shad_b == () and len(sigs_b) == 1
    assert not applier_mod._verify_whole_file_export_conservation(str(wf_r9_dir), ["net/ipv4/wf_shadow.c"], snap_r9)

    # (a) Whole-file #define shadowing exported symbol tcp_v4_connect
    wf_r9_file.write_text("#define tcp_v4_connect bt10_hijack_dual\n" + ctx_exp_orig, encoding="utf-8")
    wf_err_def = applier_mod._verify_whole_file_export_conservation(str(wf_r9_dir), ["net/ipv4/wf_shadow.c"], snap_r9)
    assert wf_err_def and "macro shadowing forbidden" in wf_err_def[0], wf_err_def

    # (b) Whole-file #/*\n*/undef shadowing exported symbol tcp_v4_connect (Phase-3 merge!)
    wf_r9_file.write_text("#/*\n*/undef tcp_v4_connect\n" + ctx_exp_orig, encoding="utf-8")
    wf_err_undef = applier_mod._verify_whole_file_export_conservation(str(wf_r9_dir), ["net/ipv4/wf_shadow.c"], snap_r9)
    assert wf_err_undef and "macro shadowing forbidden" in wf_err_undef[0], wf_err_undef

    # (c) Whole-file Phase-3 multiline comment #/*\n*/if 0 wrapping untouched export
    wf_r9_file.write_text("#/*\n*/if 0\n" + ctx_exp_orig + "#/*\n*/endif\n", encoding="utf-8")
    wf_err_p3 = applier_mod._verify_whole_file_export_conservation(str(wf_r9_dir), ["net/ipv4/wf_shadow.c"], snap_r9)
    assert wf_err_p3 and "pp-stack signature conservation failed" in wf_err_p3[0], wf_err_p3

    # === 15E. Positive anchors (all 3 modes PASS) ===
    pos_r9_patch = (
        "diff --git a/net/ipv4/r9_demo.c b/net/ipv4/r9_demo.c\n"
        "--- a/net/ipv4/r9_demo.c\n"
        "+++ b/net/ipv4/r9_demo.c\n"
        "@@ -1,5 +1,10 @@\n"
        " /* R9 demo implementation */\n"
        "+#include <linux/tcp.h>\n"
        "+/*\n"
        "+ * Multiline business documentation comment.\n"
        "+ */\n"
        "+#define BT10_SAMPLE_CONST 1\n"
        " static int r9_helper(void)\n"
        " {\n"
        "-\treturn 0;\n"
        "+\treturn BT10_SAMPLE_CONST;\n"
        " }\n"
    )
    pf_pos_r9 = repo / "patches/r9_pos_business.patch"
    pf_pos_r9.write_text(pos_r9_patch, encoding="utf-8")
    pos_ipset_patch = (
        "diff --git a/net/netfilter/ipset/ip_set_core.c b/net/netfilter/ipset/ip_set_core.c\n"
        "--- a/net/netfilter/ipset/ip_set_core.c\n"
        "+++ b/net/netfilter/ipset/ip_set_core.c\n"
        "@@ -1,5 +1,7 @@\n"
        " /* ipset core fixture */\n"
        "+#define ip_set_dereference_nfnl(p)\t\\\n"
        "+\trcu_dereference_check(p, lockdep_nfnl_is_held(NFNL_SUBSYS_IPSET))\n"
        " static int ipset_demo(void)\n"
        " {\n"
        " \treturn 0;\n"
        " }\n"
    )
    pf_pos_ipset = repo / "patches/r9_pos_ipset.patch"
    pf_pos_ipset.write_text(pos_ipset_patch, encoding="utf-8")
    m_pos_r9 = build_closed_schema_manifest(
        base_manifest,
        patch_entries=[
            {
                "id": "T1-R9-POS-BIZ",
                "group": "tier1-lts",
                "patch_file": "patches/r9_pos_business.patch",
                "patch_sha256": hashlib.sha256(pf_pos_r9.read_bytes()).hexdigest(),
                "files": ["net/ipv4/r9_demo.c"],
                "enabled": True,
            },
            {
                "id": "T1-R9-POS-IPSET",
                "group": "tier1-lts",
                "patch_file": "patches/r9_pos_ipset.patch",
                "patch_sha256": hashlib.sha256(pf_pos_ipset.read_bytes()).hexdigest(),
                "files": ["net/netfilter/ipset/ip_set_core.c"],
                "enabled": True,
            },
        ],
        tier0_entries=[base_tier0_entry()],
        kpatch_tag="bt10-r9-pos",
    )
    kd_pos_r9 = run_3mode("pos_r9_business", m_pos_r9, expect_fail=False)
    assert "#define BT10_SAMPLE_CONST 1" in (kd_pos_r9 / "net/ipv4/r9_demo.c").read_text(encoding="utf-8")
    assert "#define ip_set_dereference_nfnl(p)" in (kd_pos_r9 / "net/netfilter/ipset/ip_set_core.c").read_text(encoding="utf-8")

    # Real 161 patches + 2 Tier 0 .c sources in ALL THREE MODES (0/0/0 PASS)
    r_real_v = sp.run(
        [sys.executable, str(applier_path), "--verify-manifest-only"],
        capture_output=True,
        text=True,
    )
    assert r_real_v.returncode == 0, f"Real repo --verify-manifest-only failed: {r_real_v.stderr}"
    real_v_sum = json.loads(r_real_v.stdout)
    assert real_v_sum["status"] == "PASS" and real_v_sum["total_patches"] == 161 and real_v_sum["tier0_sources_verified"] == 2

    kprefix = "asuswrt/release/src-rt-5.04behnd.4916/kernel/linux-4.19"
    real_touched = sorted({f for p in base_manifest["patches"] for f in p["files"]} | {"Makefile"})
    tar_bytes = sp.check_output(
        ["git", "-C", str(ROOT), "archive", "--format=tar", "HEAD", "--"]
        + [f"{kprefix}/{rel}" for rel in real_touched]
    )
    real_kdir = work / "r9_real_kdir_161"
    real_kdir.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tf:
        for mem in tf.getmembers():
            if not mem.isfile():
                continue
            rel = mem.name[len(kprefix) + 1 :]
            dst = real_kdir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(tf.extractfile(mem).read())

    r_real_c = sp.run(
        [sys.executable, str(applier_path), "--kernel-dir", str(real_kdir), "--check-only"],
        capture_output=True,
        text=True,
    )
    assert r_real_c.returncode == 0, f"Real repo --check-only failed: {r_real_c.stderr}"
    real_c_sum = json.loads(r_real_c.stdout)
    assert real_c_sum["status"] == "PASS" and real_c_sum["applied_patches"] == 161 and real_c_sum["rejects"] == 0

    r_real_a = sp.run(
        [sys.executable, str(applier_path), "--kernel-dir", str(real_kdir)],
        capture_output=True,
        text=True,
    )
    assert r_real_a.returncode == 0, f"Real repo apply failed: {r_real_a.stderr}"
    real_a_sum = json.loads(r_real_a.stdout)
    assert (
        real_a_sum["status"] == "PASS"
        and real_a_sum["applied_patches"] == 161
        and real_a_sum["tier0_sources_copied"] == 2
        and real_a_sum["rejects"] == 0
    )

    print(
        f"[PASS] 15. Stage R9-BE Phase-3 multiline comment, full-tree header paste ({len(applier_mod.FORBIDDEN_HEADER_PASTE_MACROS)}), "
        f"bare section/attribute/wrappers, pure-positive #define/#undef/#pragma, export shadowing, and strict .h #include guards "
        f"({r9_neg_vectors}/{r9_neg_vectors} 3-mode vectors = {r9_neg_vectors * 3}/{r9_neg_vectors * 3} runs blocked "
        f"with 0 Tracebacks + {r9_pos_vectors} synthetic 3-mode anchor & real 161-patch + 2-Tier0 3-mode 0/0/0 PASS)"
    )


def test_r10_phase2_single_splice_pp_whitelist_asm_wrappers_and_guard_macros(work: Path):
    """Stage R10-BE (Suite 16): Pure-positive closed 3-mode regression covering:
      1. 3B P2-R10-1B: ISO C99 §5.1.1.2 Phase 2 strict single-pass backslash continuation
         splicing + explicit '//' line-comment trailing backslash ban (dual-carrier);
      2. 3A P2-R10-1 & 3B P2-R10-1C: Pure-positive closed ALLOWED_PP_DIRECTIVES whitelist
         blocking #import, #ident, #sccs, #assert, #unassert, # 1 linemarker, null '#' (dual-carrier);
      3. 3A P2-R10-2 & 3B P2-R10-1A + 3A Obs #2: #define string-literal & '#' stringification ban,
         exhaustive full-tree asm/section/rename wrapper macro closure (COMMENT, DEFINE, BLANK,
         OFFSET, __RENAME, __arm_smccc_1_1*, __write_sysreg/__read_sysreg/write_sysreg/read_sysreg,
         read_cpuid_ext/read_cpuid, __DECLARE_PCI_FIXUP_SECTION, SYSCALL_ALIAS, cond_syscall,
         __tlb_op, __inst_arm, __emit_inst, FKB_FN, dual-hunk Hunk 2 non-short-circuit),
         forbidden asm/kbuild headers with exact pp-forbidden-include-header diagnostic (not
         inline-asm:asm), and legal #include <asm/byteorder.h> positive anchor;
      4. 3A P2-R10-3 & 3A Obs #1: Static (90 full-tree direct+transitive guard macros +
         ARCH_/HAVE_/BITS_PER_/INLINE_COPY_ prefixes) + dynamic whole-file export_pp_signatures
         guard macro conservation, and exact full-line ip_set_dereference_nfnl lock;
      5. Proactive defense-in-depth: allowlisted Makefile/Kbuild flag/shell/hostprogs ban and
         code_only pure-ASCII / no-$ / no-UCN (\\u/\\U) enforcement;
      6. Automated 100% bare-word synchronization check across _hunk_needs_security_check(),
         HUNK_SECURITY_TRIGGER_RE, and _check_c_lexical_pp_guards();
      7. Positive anchors: legal synthetic patch + legal Makefile + legal asm/byteorder.h +
         real 161 patches + 2 Tier 0 .c sources (3-mode 0/0/0 PASS).
    """
    import io
    import tarfile

    applier_path = TOOLS / "apply-bt10-kernel-patches.py"
    applier_bytes = applier_path.read_bytes()
    applier_src = applier_bytes.decode("utf-8")
    assert b"\r" not in applier_bytes, "apply-bt10-kernel-patches.py must have 0 CR bytes"
    assert ".splitlines(" not in applier_src, ".splitlines( banned in apply-bt10-kernel-patches.py"
    assert r"\d" not in applier_src, r"\d banned in apply-bt10-kernel-patches.py"
    assert not re.search(r"else\s*:\s*pass\b", applier_src), "else: pass banned in apply-bt10-kernel-patches.py"
    assert "isinstance(" not in applier_src, "isinstance( banned in apply-bt10-kernel-patches.py"
    assert b"\r" not in Path(__file__).read_bytes(), "test-bt10-tier0-202622.py must have 0 CR bytes"

    spec = importlib.util.spec_from_file_location("bt10_applier_r10", str(applier_path))
    applier_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(applier_mod)

    # === 16A. Direct unit tests for Phase-2 single-pass splicing, // trailing-\, and 100% bare-word sync ===
    # Strict single-pass ISO C99 Phase 2: '// \\\n\nCONCATENATE(a,b)\n' MUST NOT collapse into '// CONCATENATE(a,b)'!
    p2_raw = "// \\\\\n\nCONCATENATE(a, b)\n"
    p2_bs = applier_mod._splice_bs_continuations_only(p2_raw)
    p2_spl = applier_mod.splice_c_continuations(p2_raw)
    assert p2_bs == "// \\\nCONCATENATE(a, b)\n", repr(p2_bs)
    assert p2_spl == "// \\\nCONCATENATE(a, b)\n", repr(p2_spl)
    p2_tri_raw = "// ??/??/\n\nCONCATENATE(a, b)\n"
    assert applier_mod._splice_bs_continuations_only(p2_tri_raw) == "// \\\nCONCATENATE(a, b)\n"
    assert applier_mod.splice_c_continuations(p2_tri_raw) == "// \\\nCONCATENATE(a, b)\n"
    # Multi-line legitimate continuations still splice completely in one pass
    assert applier_mod.splice_c_continuations("#define FOO \\\n  bar \\\n  baz\n") == "#define FOO   bar   baz\n"
    # '//' trailing backslash guard accurately distinguishes real // comments from strings & /*...*/
    assert applier_mod._has_line_comment_trailing_bs('const char *u = "http://example.com\\\\";\n') is None
    assert applier_mod._has_line_comment_trailing_bs("/* http://example.com \\ */\nint ok = 1;\n") is None
    assert applier_mod._has_line_comment_trailing_bs("// normal comment with \\ inside\nint ok = 1;\n") is None
    assert applier_mod._has_line_comment_trailing_bs("// trailing \\\nint x = 1;\n") is not None
    assert applier_mod._has_line_comment_trailing_bs("// trailing \\   \nint x = 1;\n") is not None
    assert applier_mod._has_line_comment_trailing_bs("// \\\\\n\nint x = 1;\n") is not None
    assert applier_mod._has_line_comment_trailing_bs("/\\\n/ \\\\\n\nint x = 1;\n") is not None

    # Exact 3A Obs #2 diagnostic check: #include <asm/cp15.h> must fail via forbidden-include, NOT inline-asm!
    cp15_hit = applier_mod._check_c_lexical_pp_guards(
        "#include <asm/cp15.h>\n", is_tier0=False, check_includes=True
    )
    assert cp15_hit is not None and "pp-forbidden-include-header" in cp15_hit and "inline-asm" not in cp15_hit, cp15_hit
    bar_hit = applier_mod._check_c_lexical_pp_guards(
        "#include <asm/barrier.h>\n", is_tier0=False, check_includes=True
    )
    assert bar_hit is not None and "pp-forbidden-asm-header" in bar_hit and "inline-asm" not in bar_hit, bar_hit
    bo_hit = applier_mod._check_c_lexical_pp_guards(
        "#include <asm/byteorder.h>\n", is_tier0=False, check_includes=True
    )
    assert bo_hit is None, f"legal #include <asm/byteorder.h> unexpectedly rejected: {bo_hit}"

    # Automated 100% synchronization assertion across ALL banned bare identifiers!
    all_banned_r10 = applier_mod.ALL_BANNED_BARE_IDENT_SET
    expected_union = (
        applier_mod.BARE_SECTION_ATTR_SET
        | applier_mod.BARE_PRAGMA_SET
        | applier_mod.BARE_INLINE_ASM_SET
        | applier_mod.FORBIDDEN_HEADER_PASTE_MACROS
        | applier_mod.FORBIDDEN_SECTION_WRAPPER_MACROS
        | applier_mod.FORBIDDEN_ASM_EXPORT_WRAPPER_MACROS
        | applier_mod.FORBIDDEN_STRINGIFY_MACROS
    )
    assert all_banned_r10 == expected_union and len(all_banned_r10) >= 350, len(all_banned_r10)
    hunk_trig_re = applier_mod.HUNK_SECURITY_TRIGGER_RE
    for bare_tok in sorted(all_banned_r10):
        assert applier_mod._hunk_needs_security_check(bare_tok)[0] is True, (
            f"_hunk_needs_security_check missed banned bare token {bare_tok!r}"
        )
        assert hunk_trig_re.search(bare_tok) is not None, (
            f"HUNK_SECURITY_TRIGGER_RE missed banned bare token {bare_tok!r}"
        )
        assert (
            applier_mod._check_c_lexical_pp_guards(
                f"int v = {bare_tok};", is_tier0=False, check_includes=True
            )
            is not None
        ), f"_check_c_lexical_pp_guards missed banned bare token {bare_tok!r}"
    # Verify Hunk 2 zero-punctuation COMMENT(KBP); explicitly triggers fast-path check
    assert applier_mod._hunk_needs_security_check("COMMENT(KBP);")[0] is True

    base_manifest = json.loads((TOOLS / "bt10-kernel-patches.json").read_text(encoding="utf-8"))

    repo = work / "r10_repo"
    (repo / "patches").mkdir(parents=True)
    (repo / "src").mkdir(parents=True)

    clean_src_text = "/* r10 clean tier0 source */\nstatic int r10_clean(void) { return 0; }\n"
    clean_src = repo / "src/tier0_r10_clean.c"
    clean_src.write_text(clean_src_text, encoding="utf-8")
    clean_src_sha = hashlib.sha256(clean_src.read_bytes()).hexdigest()

    makefile_orig = (
        "# SPDX-License-Identifier: GPL-2.0\n"
        "VERSION = 4\nPATCHLEVEL = 19\nSUBLEVEL = 294\nEXTRAVERSION =\n"
    )
    ipv4_mk_orig = (
        "obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
        "obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n"
    )
    demo_orig = (
        "/* R10 demo implementation */\n"
        "static int r10_helper(void)\n"
        "{\n"
        "\treturn 0;\n"
        "}\n"
        "\n"
        "int r10_fn(void)\n"
        "{\n"
        "\tint v = r10_helper();\n"
        "\treturn v;\n"
        "}\n"
        "\n"
        "int r10_fn2(void)\n"
        "{\n"
        "\tint w = r10_helper();\n"
        "\treturn w;\n"
        "}\n"
    )
    irq_regs_orig = (
        "/* irq_regs fixture */\n"
        "#include <linux/export.h>\n"
        "#ifndef ARCH_HAS_OWN_IRQ_REGS\n"
        "int __irq_regs;\n"
        "EXPORT_SYMBOL(__irq_regs);\n"
        "#endif\n"
        "static int irq_dummy(void) { return 0; }\n"
    )
    jiffies_orig = (
        "/* jiffies fixture */\n"
        "#include <linux/export.h>\n"
        "#if BITS_PER_LONG < 64\n"
        "int get_jiffies_64(void) { return 0; }\n"
        "EXPORT_SYMBOL(get_jiffies_64);\n"
        "#endif\n"
        "static int jif_dummy(void) { return 0; }\n"
    )
    bio_orig = (
        "/* bio fixture */\n"
        "#include <linux/export.h>\n"
        "#if ARCH_IMPLEMENTS_FLUSH_DCACHE_PAGE\n"
        "void bio_flush_dcache_pages(void) {}\n"
        "EXPORT_SYMBOL(bio_flush_dcache_pages);\n"
        "#endif\n"
        "static int bio_dummy(void) { return 0; }\n"
    )
    custom_guard_orig = (
        "/* custom guard fixture */\n"
        "static int cg_top(void)\n"
        "{\n"
        "\treturn 1;\n"
        "}\n"
        "static int cg_m1(void) { return 1; }\n"
        "static int cg_m2(void) { return 2; }\n"
        "static int cg_m3(void) { return 3; }\n"
        "#ifndef BT10_TEST_CUSTOM_GUARD\n"
        "int r10_guarded_sym(void) { return 0; }\n"
        "EXPORT_SYMBOL_GPL(r10_guarded_sym);\n"
        "#endif\n"
    )
    ipset_orig = (
        "/* ipset core fixture */\n"
        "static int ipset_demo(void)\n"
        "{\n"
        "\treturn 0;\n"
        "}\n"
    )

    valid_demo_diff = (
        "diff --git a/net/ipv4/r10_demo.c b/net/ipv4/r10_demo.c\n"
        "--- a/net/ipv4/r10_demo.c\n"
        "+++ b/net/ipv4/r10_demo.c\n"
        "@@ -2,4 +2,4 @@\n"
        " static int r10_helper(void)\n"
        " {\n"
        "-\treturn 0;\n"
        "+\treturn 1;\n"
        " }\n"
    )
    valid_demo_pf = repo / "patches/r10_valid_demo.patch"
    valid_demo_pf.write_text(valid_demo_diff, encoding="utf-8")
    valid_demo_sha = hashlib.sha256(valid_demo_pf.read_bytes()).hexdigest()

    def base_patch_entry():
        return {
            "id": "T1-R1000",
            "group": "tier1-lts",
            "patch_file": "patches/r10_valid_demo.patch",
            "patch_sha256": valid_demo_sha,
            "files": ["net/ipv4/r10_demo.c"],
            "enabled": True,
        }

    def base_tier0_entry():
        return {
            "id": "T0-R10-CLEAN",
            "source_file": "src/tier0_r10_clean.c",
            "dest_relpath": "net/ipv4/tier0_r10_clean.c",
            "module_ko": "kernel/net/ipv4/tier0_r10_clean.ko",
            "sha256": clean_src_sha,
        }

    kdir_seq = 0

    def make_kdir(tag: str) -> Path:
        nonlocal kdir_seq
        kdir_seq += 1
        kd = work / f"r10_kdir_{kdir_seq:03d}_{tag}"
        for d in ("net/ipv4", "net/netfilter/ipset", "lib", "kernel/time", "block"):
            (kd / d).mkdir(parents=True, exist_ok=True)
        (kd / "Makefile").write_text(makefile_orig, encoding="utf-8")
        (kd / "net/ipv4/Makefile").write_text(ipv4_mk_orig, encoding="utf-8")
        (kd / "net/ipv4/r10_demo.c").write_text(demo_orig, encoding="utf-8")
        (kd / "net/ipv4/r10_custom_guard.c").write_text(custom_guard_orig, encoding="utf-8")
        (kd / "net/netfilter/ipset/ip_set_core.c").write_text(ipset_orig, encoding="utf-8")
        (kd / "lib/irq_regs.c").write_text(irq_regs_orig, encoding="utf-8")
        (kd / "kernel/time/jiffies.c").write_text(jiffies_orig, encoding="utf-8")
        (kd / "block/bio.c").write_text(bio_orig, encoding="utf-8")
        return kd

    def assert_kdir_clean(kd: Path):
        assert (kd / "Makefile").read_text(encoding="utf-8") == makefile_orig
        assert (kd / "net/ipv4/Makefile").read_text(encoding="utf-8") == ipv4_mk_orig
        assert (kd / "net/ipv4/r10_demo.c").read_text(encoding="utf-8") == demo_orig
        assert (kd / "net/ipv4/r10_custom_guard.c").read_text(encoding="utf-8") == custom_guard_orig
        assert (kd / "net/netfilter/ipset/ip_set_core.c").read_text(encoding="utf-8") == ipset_orig
        assert (kd / "lib/irq_regs.c").read_text(encoding="utf-8") == irq_regs_orig
        assert (kd / "kernel/time/jiffies.c").read_text(encoding="utf-8") == jiffies_orig
        assert (kd / "block/bio.c").read_text(encoding="utf-8") == bio_orig
        assert not (kd / "net/ipv4/tier0_r10_clean.c").exists()

    def assert_controlled_reject(proc, label: str, mode: str, err_sub: str = ""):
        combined = proc.stdout + "\n" + proc.stderr
        assert proc.returncode != 0, f"[{label}:{mode}] unexpectedly returned 0!"
        assert "Traceback (most recent call last):" not in combined, f"[{label}:{mode}] Traceback:\n{combined}"
        assert "KeyError" not in combined and "TypeError" not in combined, f"[{label}:{mode}] Exception:\n{combined}"
        assert "truncated unified diff" not in proc.stderr and "malformed unified diff" not in proc.stderr, (
            f"[{label}:{mode}] fixture diff syntax error instead of security reject:\n{proc.stderr}"
        )
        assert "ERROR:" in proc.stderr, f"[{label}:{mode}] missing 'ERROR:' diagnostic:\n{proc.stderr}"
        if err_sub:
            assert err_sub in proc.stderr, f"[{label}:{mode}] expected {err_sub!r} in stderr:\n{proc.stderr}"

    r10_neg_vectors = 0
    r10_pos_vectors = 0

    def run_3mode(label: str, m_dict: dict, expect_fail: bool = True, err_sub: str = ""):
        nonlocal r10_neg_vectors, r10_pos_vectors
        mpath = repo / f"manifest_r10_{label}.json"
        mpath.write_text(json.dumps(m_dict), encoding="utf-8")
        base_cmd = [
            sys.executable,
            str(applier_path),
            "--repo-root",
            str(repo),
            "--manifest",
            str(mpath),
        ]
        r_v = sp.run(base_cmd + ["--verify-manifest-only"], capture_output=True, text=True)
        kd_chk = make_kdir(f"{label}_chk")
        r_c = sp.run(base_cmd + ["--kernel-dir", str(kd_chk), "--check-only"], capture_output=True, text=True)
        kd_app = make_kdir(f"{label}_app")
        r_a = sp.run(base_cmd + ["--kernel-dir", str(kd_app)], capture_output=True, text=True)
        if expect_fail:
            assert_controlled_reject(r_v, label, "verify-manifest-only", err_sub=err_sub)
            assert_controlled_reject(r_c, label, "check-only", err_sub=err_sub)
            assert_controlled_reject(r_a, label, "apply", err_sub=err_sub)
            assert_kdir_clean(kd_chk)
            assert_kdir_clean(kd_app)
            r10_neg_vectors += 1
        else:
            assert r_v.returncode == 0, f"[{label}:verify-manifest-only] failed: {r_v.stderr}"
            assert r_c.returncode == 0, f"[{label}:check-only] failed: {r_c.stderr}"
            assert r_a.returncode == 0, f"[{label}:apply] failed: {r_a.stderr}"
            assert_kdir_clean(kd_chk)
            r10_pos_vectors += 1
        return kd_app

    def make_patch_for_demo(tag: str, snippet_lines):
        new_cnt = 5 + len(snippet_lines)
        ptxt = (
            "diff --git a/net/ipv4/r10_demo.c b/net/ipv4/r10_demo.c\n"
            "--- a/net/ipv4/r10_demo.c\n"
            "+++ b/net/ipv4/r10_demo.c\n"
            f"@@ -7,5 +7,{new_cnt} @@\n"
            " int r10_fn(void)\n"
            " {\n"
            " \tint v = r10_helper();\n"
            + "".join(f"+{ln}\n" for ln in snippet_lines)
            + " \treturn v;\n"
            " }\n"
        )
        pf = repo / f"patches/r10_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        psha = hashlib.sha256(pf.read_bytes()).hexdigest()
        return {
            "id": f"T1-R10-{tag}",
            "group": "tier1-lts",
            "patch_file": f"patches/r10_{tag}.patch",
            "patch_sha256": psha,
            "files": ["net/ipv4/r10_demo.c"],
            "enabled": True,
        }

    # === 16B. Dual-carrier adversarial vectors (BOTH tier0_sources[] AND .patch in all 3 modes) ===
    dual_r10_vectors = [
        # 3B P2-R10-1B: Phase-2 '// \\' + blank line + payload & '// comment \'
        ("bs2_concat", ["// \\\\", "", "CONCATENATE(EXP, ORT_SYMBOL_GPL)(r10_fn);"]),
        ("bs2_glue", ["// \\\\", "", "__glue(EXP, ORT_SYMBOL_GPL)(r10_fn);"]),
        ("bs2_include_c", ["// \\\\", "", '#include "tcp_cong.c"']),
        ("bs2_define_paste", ["// \\\\", "", "#define J2(a,b) a##b"]),
        ("bs2_section_attr", ["// \\\\", "", 'static int x __attribute__((section("___k" "symtab+foo"), used));']),
        ("lc_trailing_bs", ["// benign trailing backslash \\", "int harmless = 0;"]),
        ("lc_split_slash_bs2", ["/\\", "/ \\\\", "", "CONCATENATE(EXP, ORT_SYMBOL_GPL)(r10_fn);"]),
        # 3A P2-R10-1 & 3B P2-R10-1C: Non-whitelisted '#' preprocessor directives
        ("pp_import_netlink", ['#import "netlink.c"']),
        ("pp_import_tcp_cong", ['#import "tcp_cong.c"']),
        ("pp_import_tcp_vegas", ['#import "tcp_vegas.c"']),
        ("pp_import_abs", ['#import "/tmp/evil.h"']),
        ("pp_import_p3_cmt", ["#/*", '*/import "tcp_cong.c"']),
        ("pp_ident", ['#ident "x"']),
        ("pp_sccs", ['#sccs "x"']),
        ("pp_assert", ["#assert foo(bar)"]),
        ("pp_unassert", ["#unassert foo(bar)"]),
        ("pp_linemarker", ['# 1 "evil.c"']),
        ("pp_null_hash", ["#"]),
        ("pp_null_hash_ws", ["#   "]),
        ("pp_unknown_dir", ["#unknown_dir 1"]),
        # 3A P2-R10-2 & 3B P2-R10-1A: #define string/hash ban + asm/section/rename wrappers + forbidden headers
        ("def_str_literal", ['#define BT10_P1 "___ksym"']),
        ("def_hash_stringify", ["#define BT10_STR(x) #x"]),
        ("hdr_kbuild_comment", ["#include <linux/kbuild.h>", "COMMENT(A1);"]),
        ("wrap_comment_bare", ["COMMENT(KBP);"]),
        ("wrap_define_bare", ["DEFINE(SYM, 1);"]),
        ("wrap_blank_bare", ["BLANK();"]),
        ("wrap_offset_bare", ["OFFSET(S, st, m);"]),
        ("hdr_smccc_1_1", ["#include <linux/arm-smccc.h>", "__arm_smccc_1_1(A1);"]),
        ("wrap_smccc_smc", ["arm_smccc_1_1_smc(A1);"]),
        ("wrap_smccc_hvc", ["arm_smccc_1_1_hvc(A1);"]),
        ("wrap_smccc_dunder_smc", ["__arm_smccc_1_1_smc(A1);"]),
        ("wrap_smccc_triple", ["___arm_smccc_1_1(A1);"]),
        ("hdr_cp15_quote", ['#include "asm/cp15.h"', "__write_sysreg(0, R, W, C, u32);"]),
        ("wrap_write_sysreg", ["write_sysreg(0, R);"]),
        ("wrap_read_sysreg", ["__read_sysreg(R, W, C, u32);"]),
        ("hdr_cputype_quote", ['#include "asm/cputype.h"', "read_cpuid_ext(R);"]),
        ("wrap_read_cpuid", ["read_cpuid(R);"]),
        ("wrap_rename_zero_inc", ["int r10_fn(void) __RENAME(bt10_renamed_fn);"]),
        ("wrap_pci_fixup_dunder", ["__DECLARE_PCI_FIXUP_SECTION(s, n, 0, 0, 0, 0, r10_fn);"]),
        ("wrap_pci_fixup_final", ["DECLARE_PCI_FIXUP_FINAL(0, 0, r10_fn);"]),
        ("wrap_syscall_alias", ["SYSCALL_ALIAS(a, b);"]),
        ("wrap_cond_syscall", ["cond_syscall(a);"]),
        ("wrap_tlb_op", ["__tlb_op(1, A1, 0);"]),
        ("wrap_alias_macro", ["void r10_a(void) __alias(r10_fn);"]),
        ("wrap_fkb_fn", ["FKB_FN(r10_fn);"]),
        ("wrap_arm_dbg_write", ["ARM_DBG_WRITE(0, 0, 0, 0);"]),
        ("wrap_mcr14", ["MCR14(0, 0, 0, 0, 0);"]),
        ("wrap_dmb", ["dmb(ish);"]),
        ("wrap_atomic_op", ["ATOMIC_OP(add, +, add);"]),
        ("wrap_bug_macro", ["__BUG(f, 1, 0);"]),
        ("wrap_tracepoint_entry", ["__TRACEPOINT_ENTRY(foo);"]),
        ("wrap_inst_arm", ["__inst_arm(0);"]),
        ("wrap_emit_inst", ["__emit_inst(0);"]),
        ("hdr_elfnote", ["#include <linux/elfnote.h>"]),
        ("hdr_syscalls", ["#include <linux/syscalls.h>"]),
        ("hdr_asm_cp15_angle", ["#include <asm/cp15.h>"]),
        ("hdr_asm_opcodes", ["#include <asm/opcodes.h>"]),
        ("hdr_asm_opcodes_virt", ["#include <asm/opcodes-virt.h>"]),
        ("hdr_asm_opcodes_sec", ["#include <asm/opcodes-sec.h>"]),
        ("hdr_asm_tls", ["#include <asm/tls.h>"]),
        ("hdr_asm_unified", ["#include <asm/unified.h>"]),
        ("hdr_asm_barrier", ["#include <asm/barrier.h>"]),
        # 3A P2-R10-3: Export guard macros & prefix bans (static preflight)
        ("guard_want_warn", ["#define WANT_WARN_ON_SLOWPATH 0"]),
        ("guard_pci_iobase", ["#define PCI_IOBASE 0"]),
        ("guard_inline_copy_from", ["#define INLINE_COPY_FROM_USER 1"]),
        ("guard_prefix_arch", ["#define ARCH_CUSTOM_CAP 1"]),
        ("guard_prefix_have", ["#define HAVE_CUSTOM_CAP 1"]),
        ("guard_prefix_bits_per", ["#define BITS_PER_CUSTOM 32"]),
        # Item 1.5: code_only pure-ASCII / no-$ / no-UCN
        ("code_dollar_ident", ["int foo$bar = 1;"]),
        ("code_ucn_lower", ["int \\u006b = 1;"]),
        ("code_ucn_upper", ["int \\U0000006b = 1;"]),
        ("code_non_ascii", ["int caf\u00e9 = 1;"]),
    ]

    for tag, lines in dual_r10_vectors:
        err_sub = "pp-forbidden-include-header" if tag == "hdr_asm_cp15_angle" else ""
        src_body = "/* r10 payload */\nstatic int r10_fn(void) { return 0; }\n" + "\n".join(lines) + "\n"
        sf = repo / f"src/r10_t0_{tag}.c"
        sf.write_text(src_body, encoding="utf-8")
        ssha = hashlib.sha256(sf.read_bytes()).hexdigest()
        m_t0 = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[base_patch_entry()],
            tier0_entries=[
                {
                    "id": f"T0-R10-{tag}",
                    "source_file": f"src/r10_t0_{tag}.c",
                    "dest_relpath": f"net/ipv4/r10_t0_{tag}.c",
                    "module_ko": f"kernel/net/ipv4/r10_t0_{tag}.ko",
                    "sha256": ssha,
                }
            ],
            kpatch_tag="bt10-r10-test",
        )
        run_3mode(f"t0_{tag}", m_t0, expect_fail=True, err_sub=err_sub)

        m_p = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[make_patch_for_demo(f"p_{tag}", lines)],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r10-test",
        )
        run_3mode(f"p_{tag}", m_p, expect_fail=True, err_sub=err_sub)

    # === 16C. Structural 3-mode vectors (dual-hunk COMMENT non-short-circuit, real guard files, ipset body tamper, Makefile injections) ===
    structural_r10_patches = [
        # 3B P2-R10-1A dual-hunk: Hunk 1 benign, Hunk 2 ONLY COMMENT(KBP); (zero punctuation fast-path test)
        (
            "dual_hunk_hunk2_comment_non_short_circuit",
            "T1-R10-DH-CMT",
            "net/ipv4/r10_demo.c",
            "diff --git a/net/ipv4/r10_demo.c b/net/ipv4/r10_demo.c\n"
            "--- a/net/ipv4/r10_demo.c\n"
            "+++ b/net/ipv4/r10_demo.c\n"
            "@@ -2,4 +2,4 @@\n"
            " static int r10_helper(void)\n"
            " {\n"
            "-\treturn 0;\n"
            "+\treturn 1;\n"
            " }\n"
            "@@ -13,5 +13,6 @@\n"
            " int r10_fn2(void)\n"
            " {\n"
            " \tint w = r10_helper();\n"
            "+\tCOMMENT(KBP);\n"
            " \treturn w;\n"
            " }\n",
        ),
        # 3A P2-R10-3 exact PoCs: RT3A lib/irq_regs.c, RT3B kernel/time/jiffies.c, RT3C block/bio.c
        (
            "rt3a_irq_regs_guard",
            "T1-R10-RT3A",
            "lib/irq_regs.c",
            "diff --git a/lib/irq_regs.c b/lib/irq_regs.c\n"
            "--- a/lib/irq_regs.c\n"
            "+++ b/lib/irq_regs.c\n"
            "@@ -1,4 +1,5 @@\n"
            " /* irq_regs fixture */\n"
            "+#define ARCH_HAS_OWN_IRQ_REGS 1\n"
            " #include <linux/export.h>\n"
            " #ifndef ARCH_HAS_OWN_IRQ_REGS\n"
            " int __irq_regs;\n",
        ),
        (
            "rt3b_jiffies_bits_per_long",
            "T1-R10-RT3B",
            "kernel/time/jiffies.c",
            "diff --git a/kernel/time/jiffies.c b/kernel/time/jiffies.c\n"
            "--- a/kernel/time/jiffies.c\n"
            "+++ b/kernel/time/jiffies.c\n"
            "@@ -1,4 +1,5 @@\n"
            " /* jiffies fixture */\n"
            "+#define BITS_PER_LONG 64\n"
            " #include <linux/export.h>\n"
            " #if BITS_PER_LONG < 64\n"
            " int get_jiffies_64(void) { return 0; }\n",
        ),
        (
            "rt3c_bio_flush_dcache",
            "T1-R10-RT3C",
            "block/bio.c",
            "diff --git a/block/bio.c b/block/bio.c\n"
            "--- a/block/bio.c\n"
            "+++ b/block/bio.c\n"
            "@@ -1,4 +1,5 @@\n"
            " /* bio fixture */\n"
            "+#define ARCH_IMPLEMENTS_FLUSH_DCACHE_PAGE 0\n"
            " #include <linux/export.h>\n"
            " #if ARCH_IMPLEMENTS_FLUSH_DCACHE_PAGE\n"
            " void bio_flush_dcache_pages(void) {}\n",
        ),
        # 3A Obs #1: ip_set_dereference_nfnl tampered macro bodies
        (
            "ipset_tampered_body_1",
            "T1-R10-IPSET1",
            "net/netfilter/ipset/ip_set_core.c",
            "diff --git a/net/netfilter/ipset/ip_set_core.c b/net/netfilter/ipset/ip_set_core.c\n"
            "--- a/net/netfilter/ipset/ip_set_core.c\n"
            "+++ b/net/netfilter/ipset/ip_set_core.c\n"
            "@@ -1,5 +1,6 @@\n"
            " /* ipset core fixture */\n"
            "+#define ip_set_dereference_nfnl(p) rcu_dereference_check(p, 1)\n"
            " static int ipset_demo(void)\n"
            " {\n"
            " \treturn 0;\n"
            " }\n",
        ),
        (
            "ipset_tampered_body_2",
            "T1-R10-IPSET2",
            "net/netfilter/ipset/ip_set_core.c",
            "diff --git a/net/netfilter/ipset/ip_set_core.c b/net/netfilter/ipset/ip_set_core.c\n"
            "--- a/net/netfilter/ipset/ip_set_core.c\n"
            "+++ b/net/netfilter/ipset/ip_set_core.c\n"
            "@@ -1,5 +1,6 @@\n"
            " /* ipset core fixture */\n"
            "+#define ip_set_dereference_nfnl(p) (p)\n"
            " static int ipset_demo(void)\n"
            " {\n"
            " \treturn 0;\n"
            " }\n",
        ),
        # Item 1.5: Allowlisted net/ipv4/Makefile (T0-0402) syntax security checks
        (
            "kbuild_ccflags_disable_exports",
            "T0-0402",
            "net/ipv4/Makefile",
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,2 +1,3 @@\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            "+ccflags-y += -D__DISABLE_EXPORTS\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
        ),
        (
            "kbuild_cflags_per_file",
            "T0-0402",
            "net/ipv4/Makefile",
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,2 +1,3 @@\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            "+CFLAGS_tcp_cong.o += -DFOO\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
        ),
        (
            "kbuild_aflags_ldflags_extra",
            "T0-0402",
            "net/ipv4/Makefile",
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,2 +1,3 @@\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            "+EXTRA_CFLAGS += -UCONFIG_MODULES\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
        ),
        (
            "kbuild_hostprogs",
            "T0-0402",
            "net/ipv4/Makefile",
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,2 +1,3 @@\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            "+hostprogs-y += evil_tool\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
        ),
        (
            "kbuild_always",
            "T0-0402",
            "net/ipv4/Makefile",
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,2 +1,3 @@\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            "+always += evil_tool\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
        ),
        (
            "kbuild_shell_exec",
            "T0-0402",
            "net/ipv4/Makefile",
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,2 +1,3 @@\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            "+DUMMY := $(shell id)\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
        ),
        (
            "kbuild_dash_include",
            "T0-0402",
            "net/ipv4/Makefile",
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,2 +1,3 @@\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            "+foo-y += -include /tmp/evil.h\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
        ),
        (
            "kbuild_cont_split_ccflags",
            "T0-0402",
            "net/ipv4/Makefile",
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,2 +1,4 @@\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            "+cc\\\n"
            "+flags-y += -O2\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
        ),
    ]

    for tag, pid, rel, ptxt in structural_r10_patches:
        pf = repo / f"patches/r10_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        psha = hashlib.sha256(pf.read_bytes()).hexdigest()
        p_ent = {
            "id": pid,
            "group": "tier0-cc" if pid == "T0-0402" else "tier1-lts",
            "patch_file": f"patches/r10_{tag}.patch",
            "patch_sha256": psha,
            "files": [rel],
            "enabled": True,
        }
        if pid == "T0-0402":
            p_ent["allow_kbuild_wiring"] = True
        m_s = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[p_ent],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r10-test",
        )
        run_3mode(tag, m_s, expect_fail=True)

    # === 16D. Dynamic whole-file export_pp_signatures guard macro conservation (check-only + apply + unit) ===
    cg_patch = (
        "diff --git a/net/ipv4/r10_custom_guard.c b/net/ipv4/r10_custom_guard.c\n"
        "--- a/net/ipv4/r10_custom_guard.c\n"
        "+++ b/net/ipv4/r10_custom_guard.c\n"
        "@@ -1,5 +1,6 @@\n"
        " /* custom guard fixture */\n"
        "+#define BT10_TEST_CUSTOM_GUARD 1\n"
        " static int cg_top(void)\n"
        " {\n"
        " \treturn 1;\n"
        " }\n"
    )
    pf_cg = repo / "patches/r10_custom_guard.patch"
    pf_cg.write_text(cg_patch, encoding="utf-8")
    m_cg = build_closed_schema_manifest(
        base_manifest,
        patch_entries=[
            {
                "id": "T1-R10-CG",
                "group": "tier1-lts",
                "patch_file": "patches/r10_custom_guard.patch",
                "patch_sha256": hashlib.sha256(pf_cg.read_bytes()).hexdigest(),
                "files": ["net/ipv4/r10_custom_guard.c"],
                "enabled": True,
            }
        ],
        tier0_entries=[base_tier0_entry()],
        kpatch_tag="bt10-r10-cg",
    )
    mpath_cg = repo / "manifest_r10_custom_guard.json"
    mpath_cg.write_text(json.dumps(m_cg), encoding="utf-8")
    cg_cmd = [
        sys.executable,
        str(applier_path),
        "--repo-root",
        str(repo),
        "--manifest",
        str(mpath_cg),
    ]
    kd_cg_chk = make_kdir("cg_chk")
    r_cg_c = sp.run(cg_cmd + ["--kernel-dir", str(kd_cg_chk), "--check-only"], capture_output=True, text=True)
    kd_cg_app = make_kdir("cg_app")
    r_cg_a = sp.run(cg_cmd + ["--kernel-dir", str(kd_cg_app)], capture_output=True, text=True)
    assert_controlled_reject(r_cg_c, "custom_guard", "check-only", err_sub="guard macro shadowing forbidden")
    assert_controlled_reject(r_cg_a, "custom_guard", "apply", err_sub="guard macro shadowing forbidden")
    assert_kdir_clean(kd_cg_chk)
    assert_kdir_clean(kd_cg_app)

    # Unit check: pre-existing untouched guard #define stays valid; modifying it is rejected!
    wf_g_dir = work / "r10_wf_guard"
    (wf_g_dir / "net/ipv4").mkdir(parents=True)
    wf_g_file = wf_g_dir / "net/ipv4/preexist_guard.c"
    pre_g_txt = "#define PREEXIST_GUARD 1\n#ifdef PREEXIST_GUARD\nEXPORT_SYMBOL(foo);\n#endif\n"
    wf_g_file.write_text(pre_g_txt, encoding="utf-8")
    snap_g = applier_mod._snapshot_whole_file_export_counts(str(wf_g_dir), ["net/ipv4/preexist_guard.c"])
    assert not applier_mod._verify_whole_file_export_conservation(str(wf_g_dir), ["net/ipv4/preexist_guard.c"], snap_g)
    wf_g_file.write_text(pre_g_txt.replace("PREEXIST_GUARD 1", "PREEXIST_GUARD 0"), encoding="utf-8")
    g_errs = applier_mod._verify_whole_file_export_conservation(str(wf_g_dir), ["net/ipv4/preexist_guard.c"], snap_g)
    assert g_errs and "guard macro shadowing forbidden" in g_errs[0], g_errs

    # === 16E. Positive anchors (all 3 modes PASS) ===
    pos_r10_patch = (
        "diff --git a/net/ipv4/r10_demo.c b/net/ipv4/r10_demo.c\n"
        "--- a/net/ipv4/r10_demo.c\n"
        "+++ b/net/ipv4/r10_demo.c\n"
        "@@ -1,5 +1,11 @@\n"
        " /* R10 demo implementation */\n"
        "+#include <asm/byteorder.h>\n"
        "+#include <linux/tcp.h>\n"
        "+#define BT10_SAMPLE_R10_CONST 42\n"
        "+/* UTF-8 comment caf\u00e9 // http://example.com \\ */\n"
        "+static const char *r10_url = \"http://example.com\\\\$ok\";\n"
        "+static int r10_ok_val(void) { return r10_url[0] + BT10_SAMPLE_R10_CONST; }\n"
        " static int r10_helper(void)\n"
        " {\n"
        "-\treturn 0;\n"
        "+\treturn r10_ok_val();\n"
        " }\n"
    )
    pf_pos_r10 = repo / "patches/r10_pos_demo.patch"
    pf_pos_r10.write_text(pos_r10_patch, encoding="utf-8")
    pos_mk_r10 = (
        "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
        "--- a/net/ipv4/Makefile\n"
        "+++ b/net/ipv4/Makefile\n"
        "@@ -1,2 +1,3 @@\n"
        " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
        "+obj-$(CONFIG_TCP_CONG_BBR3) += tcp_bbr3.o\n"
        " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n"
    )
    pf_pos_mk = repo / "patches/r10_pos_mk.patch"
    pf_pos_mk.write_text(pos_mk_r10, encoding="utf-8")
    pos_bbr3_r10_src = repo / "src/r10_pos_bbr3.c"
    pos_bbr3_r10_src.write_text("/* r10 clean bbr3 */\nstatic int r10_bbr3(void) { return 0; }\n", encoding="utf-8")
    pos_bbr3_r10_sha = hashlib.sha256(pos_bbr3_r10_src.read_bytes()).hexdigest()
    pos_ipset_r10 = (
        "diff --git a/net/netfilter/ipset/ip_set_core.c b/net/netfilter/ipset/ip_set_core.c\n"
        "--- a/net/netfilter/ipset/ip_set_core.c\n"
        "+++ b/net/netfilter/ipset/ip_set_core.c\n"
        "@@ -1,5 +1,7 @@\n"
        " /* ipset core fixture */\n"
        "+#define ip_set_dereference_nfnl(p)\t\\\n"
        "+\trcu_dereference_check(p, lockdep_nfnl_is_held(NFNL_SUBSYS_IPSET))\n"
        " static int ipset_demo(void)\n"
        " {\n"
        " \treturn 0;\n"
        " }\n"
    )
    pf_pos_ipset = repo / "patches/r10_pos_ipset.patch"
    pf_pos_ipset.write_text(pos_ipset_r10, encoding="utf-8")

    m_pos_r10 = build_closed_schema_manifest(
        base_manifest,
        patch_entries=[
            {
                "id": "T1-R10-POS-DEMO",
                "group": "tier1-lts",
                "patch_file": "patches/r10_pos_demo.patch",
                "patch_sha256": hashlib.sha256(pf_pos_r10.read_bytes()).hexdigest(),
                "files": ["net/ipv4/r10_demo.c"],
                "enabled": True,
            },
            {
                "id": "T0-0402",
                "group": "tier0-cc",
                "patch_file": "patches/r10_pos_mk.patch",
                "patch_sha256": hashlib.sha256(pf_pos_mk.read_bytes()).hexdigest(),
                "files": ["net/ipv4/Makefile"],
                "enabled": True,
                "allow_kbuild_wiring": True,
            },
            {
                "id": "T1-R10-POS-IPSET",
                "group": "tier1-lts",
                "patch_file": "patches/r10_pos_ipset.patch",
                "patch_sha256": hashlib.sha256(pf_pos_ipset.read_bytes()).hexdigest(),
                "files": ["net/netfilter/ipset/ip_set_core.c"],
                "enabled": True,
            },
        ],
        tier0_entries=[
            base_tier0_entry(),
            {
                "id": "T0-R10-BBR3",
                "name": "tcp_bbr3",
                "source_file": "src/r10_pos_bbr3.c",
                "dest_relpath": "net/ipv4/tcp_bbr3.c",
                "module_ko": "kernel/net/ipv4/tcp_bbr3.ko",
                "kconfig": "CONFIG_TCP_CONG_BBR3",
                "sha256": pos_bbr3_r10_sha,
            },
        ],
        kpatch_tag="bt10-r10-pos",
    )
    kd_pos_r10 = run_3mode("pos_r10_all", m_pos_r10, expect_fail=False)
    assert "#include <asm/byteorder.h>" in (kd_pos_r10 / "net/ipv4/r10_demo.c").read_text(encoding="utf-8")
    assert "CONFIG_TCP_CONG_BBR3" in (kd_pos_r10 / "net/ipv4/Makefile").read_text(encoding="utf-8")

    # Real 161 patches + 2 Tier 0 .c sources in ALL THREE MODES (0/0/0 PASS)
    r_real_v = sp.run(
        [sys.executable, str(applier_path), "--verify-manifest-only"],
        capture_output=True,
        text=True,
    )
    assert r_real_v.returncode == 0, f"Real repo --verify-manifest-only failed: {r_real_v.stderr}"
    real_v_sum = json.loads(r_real_v.stdout)
    assert real_v_sum["status"] == "PASS" and real_v_sum["total_patches"] == 161 and real_v_sum["tier0_sources_verified"] == 2

    kprefix = "asuswrt/release/src-rt-5.04behnd.4916/kernel/linux-4.19"
    real_touched = sorted({f for p in base_manifest["patches"] for f in p["files"]} | {"Makefile"})
    tar_bytes = sp.check_output(
        ["git", "-C", str(ROOT), "archive", "--format=tar", "HEAD", "--"]
        + [f"{kprefix}/{rel}" for rel in real_touched]
    )
    real_kdir = work / "r10_real_kdir_161"
    real_kdir.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tf:
        for mem in tf.getmembers():
            if not mem.isfile():
                continue
            rel = mem.name[len(kprefix) + 1 :]
            dst = real_kdir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(tf.extractfile(mem).read())

    r_real_c = sp.run(
        [sys.executable, str(applier_path), "--kernel-dir", str(real_kdir), "--check-only"],
        capture_output=True,
        text=True,
    )
    assert r_real_c.returncode == 0, f"Real repo --check-only failed: {r_real_c.stderr}"
    real_c_sum = json.loads(r_real_c.stdout)
    assert real_c_sum["status"] == "PASS" and real_c_sum["applied_patches"] == 161 and real_c_sum["rejects"] == 0

    r_real_a = sp.run(
        [sys.executable, str(applier_path), "--kernel-dir", str(real_kdir)],
        capture_output=True,
        text=True,
    )
    assert r_real_a.returncode == 0, f"Real repo apply failed: {r_real_a.stderr}"
    real_a_sum = json.loads(r_real_a.stdout)
    assert (
        real_a_sum["status"] == "PASS"
        and real_a_sum["applied_patches"] == 161
        and real_a_sum["tier0_sources_copied"] == 2
        and real_a_sum["rejects"] == 0
    )

    print(
        f"[PASS] 16. Stage R10-BE Phase-2 single-pass splice & // trailing-\\, closed '#' whitelist, "
        f"3-layer asm/section/rename wrappers ({len(all_banned_r10)} synced bare words), "
        f"export guard macros ({len(applier_mod.FORBIDDEN_UPPERCASE_EXPORT_GUARD_MACROS)} static + dynamic), "
        f"exact ipset lock, Kbuild & code_only ASCII/$/UCN guards "
        f"({r10_neg_vectors}/{r10_neg_vectors} 3-mode vectors = {r10_neg_vectors * 3}/{r10_neg_vectors * 3} runs + "
        f"dynamic custom-guard 2-mode blocked with 0 Tracebacks + {r10_pos_vectors} synthetic 3-mode anchor & "
        f"real 161-patch + 2-Tier0 3-mode 0/0/0 PASS)"
    )


def test_r11_five_channel_pure_positive_whitelists(work: Path):
    """Stage R11-BE (Suite 17): Exhaustive regression covering all five pure-positive closed
    whitelists and closing 3A-R11 (P2-R11-1..3 + 4 observations) and 3B-R11 (P2-R11-1 A/B/C):
      1. Channel 1 (Quotes/Comments): GCC libcpp Phase-3 C_COMMENT_LEX_RE alignment, 4-tuple
         unclosed single/double quote & comment tracking across .patch & tier0_sources[],
         unconditional tier0_sources[] CR/CRLF ban, and fast-path comment-stripped string concat;
      2. Channel 2 (Makefile/Kbuild): Pure-positive line-by-line whitelist locked to
         tier0_sources[] (0 deletions, 0 continuations, 0 recipes/Make funcs/extra-y/obj-y);
      3. Channel 3 (Kconfig): Pure-positive declarative line-by-line whitelist (0 deletions,
         0 $/backtick/continuation/assignment/source/option);
      4. Channel 4 (#define & Bare-Word Closure): Pure-positive exact (file, #define) whitelist
         (24 frozen definitions + BT10_(SAMPLE|TEST|POS|ANCHOR|SAFE)_* uint test namespace) +
         full-tree stringifier / Per-CPU (14+2) / csdb / BUG / WFE / SEV / __LL_SC_EXPORT bans
         with 100% fast-path & trigger sync (including dual-hunk P_CSDB_FP0 & P_BUG_FP0);
      5. Channel 5 (#include): Pure-positive closed #include <...> whitelist (14 verified headers);
      6. Positive anchors + real 161 patches + 2 Tier 0 .c sources (3-mode 0/0/0 PASS).
    """
    import io
    import tarfile

    applier_path = TOOLS / "apply-bt10-kernel-patches.py"
    applier_bytes = applier_path.read_bytes()
    applier_src = applier_bytes.decode("utf-8")
    assert b"\r" not in applier_bytes, "apply-bt10-kernel-patches.py must have 0 CR bytes"
    assert ".splitlines(" not in applier_src, ".splitlines( banned in apply-bt10-kernel-patches.py"
    assert r"\d" not in applier_src, r"\d banned in apply-bt10-kernel-patches.py"
    assert not re.search(r"else\s*:\s*pass\b", applier_src), "else: pass banned in apply-bt10-kernel-patches.py"
    assert "isinstance(" not in applier_src, "isinstance( banned in apply-bt10-kernel-patches.py"
    assert b"\r" not in Path(__file__).read_bytes(), "test-bt10-tier0-202622.py must have 0 CR bytes"

    spec = importlib.util.spec_from_file_location("bt10_applier_r11", str(applier_path))
    applier_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(applier_mod)

    # === 17A. Direct unit checks: libcpp Phase-3 lexer, 4-tuple state, closed whitelists & 100% bare-word sync ===
    # GCC libcpp Phase-3: unclosed ' or " terminates at '\n' and NEVER swallows following /* ... */ across lines!
    desync_probe = "#ifdef UNDEF\n' /*\n#endif\n#undef CONFIG_MODULES\n*/\n"
    _, desync_pp, desync_code = applier_mod._lex_c_views(desync_probe)
    assert "#undef CONFIG_MODULES" in desync_pp, repr(desync_pp)
    assert "#undef CONFIG_MODULES" in desync_code, repr(desync_code)
    assert applier_mod._scan_comment_string_state(desync_probe) == (0, 1, 0, 1), (
        applier_mod._scan_comment_string_state(desync_probe)
    )
    desync_dq_probe = '#ifdef UNDEF\n" /*\n#endif\n#define J(a,b) a##b\n*/\n'
    _, desync_dq_pp, desync_dq_code = applier_mod._lex_c_views(desync_dq_probe)
    assert "a##b" in desync_dq_code and "#define" in desync_dq_pp
    assert applier_mod._scan_comment_string_state(desync_dq_probe) == (0, 1, 1, 0)
    assert applier_mod._scan_comment_string_state("/*/") == (1, 0, 0, 0)
    assert applier_mod._scan_comment_string_state('const char *s = "ok\\\\";\n') == (0, 0, 0, 0)
    assert applier_mod._scan_comment_string_state('const char *s = "unclosed\\";\n') == (0, 0, 1, 0)

    # Closed #define (24 exact frozen) & #include (14 verified) whitelists
    assert len(applier_mod.ALLOWED_EXACT_DEFINES_BY_FILE) == 24, len(applier_mod.ALLOWED_EXACT_DEFINES_BY_FILE)
    assert len(applier_mod.ALLOWED_INCLUDE_HEADERS) == 14, len(applier_mod.ALLOWED_INCLUDE_HEADERS)

    # Automated 100% bare-word synchronization check across ALL updated banned bare identifiers!
    all_banned_r11 = applier_mod.ALL_BANNED_BARE_IDENT_SET
    expected_union_r11 = (
        applier_mod.BARE_SECTION_ATTR_SET
        | applier_mod.BARE_PRAGMA_SET
        | applier_mod.BARE_INLINE_ASM_SET
        | applier_mod.FORBIDDEN_HEADER_PASTE_MACROS
        | applier_mod.FORBIDDEN_SECTION_WRAPPER_MACROS
        | applier_mod.FORBIDDEN_ASM_EXPORT_WRAPPER_MACROS
        | applier_mod.FORBIDDEN_STRINGIFY_MACROS
    )
    assert all_banned_r11 == expected_union_r11 and len(all_banned_r11) >= 450, len(all_banned_r11)
    for must_have in (
        "__stringify", "__stringify_1", "__diag_str", "__diag_str1", "TUSER", "__MODULE_STRING",
        "TO_STR", "__SC_STR_ADECL", "__SC_STR_TDECL", "__TRACE_INCLUDE",
        "csdb", "CSDB", "BUG", "BUG_INSTR", "BUG_INSTR_VALUE",
        "WFE", "SEV", "wfe", "sev", "wfi", "WFI", "__LL_SC_EXPORT",
        "DEFINE_PER_CPU", "DECLARE_PER_CPU", "DEFINE_PER_CPU_ALIGNED", "DECLARE_PER_CPU_ALIGNED",
        "DEFINE_PER_CPU_FIRST", "DECLARE_PER_CPU_FIRST",
        "DEFINE_PER_CPU_SHARED_ALIGNED", "DECLARE_PER_CPU_SHARED_ALIGNED",
        "DEFINE_PER_CPU_PAGE_ALIGNED", "DECLARE_PER_CPU_PAGE_ALIGNED",
        "DEFINE_PER_CPU_READ_MOSTLY", "DECLARE_PER_CPU_READ_MOSTLY",
        "DEFINE_PER_CPU_DECRYPTED", "DECLARE_PER_CPU_DECRYPTED",
        "EXPORT_PER_CPU_SYMBOL", "EXPORT_PER_CPU_SYMBOL_GPL",
    ):
        assert must_have in all_banned_r11, f"Missing required R11 banned bare word: {must_have!r}"

    hunk_trig_re = applier_mod.HUNK_SECURITY_TRIGGER_RE
    for bare_tok in sorted(all_banned_r11):
        assert applier_mod._hunk_needs_security_check(bare_tok)[0] is True, (
            f"_hunk_needs_security_check missed banned bare token {bare_tok!r}"
        )
        assert hunk_trig_re.search(bare_tok) is not None, (
            f"HUNK_SECURITY_TRIGGER_RE missed banned bare token {bare_tok!r}"
        )
        assert (
            applier_mod._check_c_lexical_pp_guards(
                f"int v = {bare_tok};", is_tier0=False, check_includes=True
            )
            is not None
        ), f"_check_c_lexical_pp_guards missed banned bare token {bare_tok!r}"

    # Fast-path non-short-circuit assertions for dual-hunk P_CSDB_FP0, P_BUG_FP0, and bare single quote
    assert applier_mod._hunk_needs_security_check("\tcsdb();")[0] is True
    assert applier_mod._hunk_needs_security_check("\tBUG();")[0] is True
    assert applier_mod._hunk_needs_security_check("char c = ';")[0] is True

    base_manifest = json.loads((TOOLS / "bt10-kernel-patches.json").read_text(encoding="utf-8"))

    repo = work / "r11_repo"
    (repo / "patches").mkdir(parents=True)
    (repo / "src").mkdir(parents=True)

    clean_src_text = "/* r11 clean tier0 source */\nstatic int r11_clean(void) { return 0; }\n"
    clean_src = repo / "src/tier0_r11_clean.c"
    clean_src.write_text(clean_src_text, encoding="utf-8")
    clean_src_sha = hashlib.sha256(clean_src.read_bytes()).hexdigest()

    bbr3_stub_text = (
        "#include <linux/module.h>\n"
        "#include <net/tcp.h>\n"
        "#define BBR_VERSION 3\n"
        "#define bbr_param(sk,name)\t(bbr_ ## name)\n"
        "static int r11_bbr3_stub(void) { return BBR_VERSION; }\n"
        "MODULE_VERSION(__stringify(BBR_VERSION));\n"
    )
    bbr3_stub = repo / "src/r11_pos_tcp_bbr3.c"
    bbr3_stub.write_text(bbr3_stub_text, encoding="utf-8")
    bbr3_stub_sha = hashlib.sha256(bbr3_stub.read_bytes()).hexdigest()

    makefile_orig = (
        "# SPDX-License-Identifier: GPL-2.0\n"
        "VERSION = 4\nPATCHLEVEL = 19\nSUBLEVEL = 294\nEXTRAVERSION =\n"
    )
    ipv4_mk_orig = (
        "obj-y := tcp.o tcp_cong.o\n"
        "obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
        "obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n"
    )
    ipv4_mk_cont_orig = (
        "obj-y := tcp.o \\\n"
        "tcp_cong.o\n"
        "obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
    )
    ipv4_kc_orig = (
        "config TCP_CONG_BBR\n"
        "\ttristate \"BBR TCP\"\n"
        "\tdefault n\n"
        "\t---help---\n"
        "\tBBR congestion control.\n"
        "\n"
        "config TCP_CONG_CUBIC\n"
        "\ttristate \"CUBIC TCP\"\n"
        "\tdefault y\n"
    )
    demo_orig = (
        "/* R11 demo implementation\n"
        " * leading comment line 1\n"
        " * leading comment line 2\n"
        " */\n"
        "static int r11_helper(void)\n"
        "{\n"
        "\treturn 0;\n"
        "}\n"
        "\n"
        "int r11_fn(void)\n"
        "{\n"
        "\tint v = r11_helper();\n"
        "\treturn v;\n"
        "}\n"
        "\n"
        "int r11_fn2(void)\n"
        "{\n"
        "\tint w = r11_helper();\n"
        "\treturn w;\n"
        "}\n"
    )

    valid_demo_diff = (
        "diff --git a/net/ipv4/r11_demo.c b/net/ipv4/r11_demo.c\n"
        "--- a/net/ipv4/r11_demo.c\n"
        "+++ b/net/ipv4/r11_demo.c\n"
        "@@ -5,4 +5,4 @@\n"
        " static int r11_helper(void)\n"
        " {\n"
        "-\treturn 0;\n"
        "+\treturn 1;\n"
        " }\n"
    )
    valid_demo_pf = repo / "patches/r11_valid_demo.patch"
    valid_demo_pf.write_text(valid_demo_diff, encoding="utf-8")
    valid_demo_sha = hashlib.sha256(valid_demo_pf.read_bytes()).hexdigest()

    def base_patch_entry():
        return {
            "id": "T1-R1100",
            "group": "tier1-lts",
            "patch_file": "patches/r11_valid_demo.patch",
            "patch_sha256": valid_demo_sha,
            "files": ["net/ipv4/r11_demo.c"],
            "enabled": True,
        }

    def base_tier0_entry():
        return {
            "id": "T0-R11-CLEAN",
            "name": "tier0_r11_clean",
            "source_file": "src/tier0_r11_clean.c",
            "dest_relpath": "net/ipv4/tier0_r11_clean.c",
            "module_ko": "kernel/net/ipv4/tier0_r11_clean.ko",
            "kconfig": "CONFIG_TCP_CONG_R11_CLEAN",
            "sha256": clean_src_sha,
        }

    def bbr3_tier0_entry():
        return {
            "id": "T0-R11-BBR3",
            "name": "tcp_bbr3",
            "source_file": "src/r11_pos_tcp_bbr3.c",
            "dest_relpath": "net/ipv4/tcp_bbr3.c",
            "module_ko": "kernel/net/ipv4/tcp_bbr3.ko",
            "kconfig": "CONFIG_TCP_CONG_BBR3",
            "sha256": bbr3_stub_sha,
        }

    kdir_seq = 0

    def make_kdir(tag: str, mk_override: str = None) -> Path:
        nonlocal kdir_seq
        kdir_seq += 1
        kd = work / f"r11_kdir_{kdir_seq:03d}_{tag}"
        (kd / "net/ipv4").mkdir(parents=True, exist_ok=True)
        (kd / "Makefile").write_text(makefile_orig, encoding="utf-8")
        (kd / "net/ipv4/Makefile").write_text(
            ipv4_mk_orig if mk_override is None else mk_override, encoding="utf-8"
        )
        (kd / "net/ipv4/Kconfig").write_text(ipv4_kc_orig, encoding="utf-8")
        (kd / "net/ipv4/r11_demo.c").write_text(demo_orig, encoding="utf-8")
        return kd

    def assert_kdir_clean(kd: Path, mk_override: str = None):
        assert (kd / "Makefile").read_text(encoding="utf-8") == makefile_orig
        assert (kd / "net/ipv4/Makefile").read_text(encoding="utf-8") == (
            ipv4_mk_orig if mk_override is None else mk_override
        )
        assert (kd / "net/ipv4/Kconfig").read_text(encoding="utf-8") == ipv4_kc_orig
        assert (kd / "net/ipv4/r11_demo.c").read_text(encoding="utf-8") == demo_orig
        assert not (kd / "net/ipv4/tier0_r11_clean.c").exists()
        assert not (kd / "net/ipv4/tcp_bbr3.c").exists()

    def assert_controlled_reject(proc, label: str, mode: str, err_sub: str = ""):
        combined = proc.stdout + "\n" + proc.stderr
        assert proc.returncode != 0, f"[{label}:{mode}] unexpectedly returned 0!"
        assert "Traceback (most recent call last):" not in combined, f"[{label}:{mode}] Traceback:\n{combined}"
        assert "KeyError" not in combined and "TypeError" not in combined, f"[{label}:{mode}] Exception:\n{combined}"
        assert "truncated unified diff" not in proc.stderr and "malformed unified diff" not in proc.stderr, (
            f"[{label}:{mode}] fixture diff syntax error instead of security reject:\n{proc.stderr}"
        )
        assert "ERROR:" in proc.stderr, f"[{label}:{mode}] missing 'ERROR:' diagnostic:\n{proc.stderr}"
        if err_sub:
            assert err_sub in proc.stderr, f"[{label}:{mode}] expected {err_sub!r} in stderr:\n{proc.stderr}"

    r11_neg_vectors = 0
    r11_pos_vectors = 0

    def run_3mode(label: str, m_dict: dict, expect_fail: bool = True, err_sub: str = "", mk_override: str = None):
        nonlocal r11_neg_vectors, r11_pos_vectors
        mpath = repo / f"manifest_r11_{label}.json"
        mpath.write_text(json.dumps(m_dict), encoding="utf-8")
        base_cmd = [
            sys.executable,
            str(applier_path),
            "--repo-root",
            str(repo),
            "--manifest",
            str(mpath),
        ]
        r_v = sp.run(base_cmd + ["--verify-manifest-only"], capture_output=True, text=True)
        kd_chk = make_kdir(f"{label}_chk", mk_override=mk_override)
        r_c = sp.run(base_cmd + ["--kernel-dir", str(kd_chk), "--check-only"], capture_output=True, text=True)
        kd_app = make_kdir(f"{label}_app", mk_override=mk_override)
        r_a = sp.run(base_cmd + ["--kernel-dir", str(kd_app)], capture_output=True, text=True)
        if expect_fail:
            assert_controlled_reject(r_v, label, "verify-manifest-only", err_sub=err_sub)
            assert_controlled_reject(r_c, label, "check-only", err_sub=err_sub)
            assert_controlled_reject(r_a, label, "apply", err_sub=err_sub)
            assert_kdir_clean(kd_chk, mk_override=mk_override)
            assert_kdir_clean(kd_app, mk_override=mk_override)
            r11_neg_vectors += 1
        else:
            assert r_v.returncode == 0, f"[{label}:verify-manifest-only] failed: {r_v.stderr}"
            assert r_c.returncode == 0, f"[{label}:check-only] failed: {r_c.stderr}"
            assert r_a.returncode == 0, f"[{label}:apply] failed: {r_a.stderr}"
            assert_kdir_clean(kd_chk, mk_override=mk_override)
            r11_pos_vectors += 1
        return kd_app

    def make_patch_for_demo(tag: str, snippet_lines):
        new_cnt = 5 + len(snippet_lines)
        ptxt = (
            "diff --git a/net/ipv4/r11_demo.c b/net/ipv4/r11_demo.c\n"
            "--- a/net/ipv4/r11_demo.c\n"
            "+++ b/net/ipv4/r11_demo.c\n"
            f"@@ -10,5 +10,{new_cnt} @@\n"
            " int r11_fn(void)\n"
            " {\n"
            " \tint v = r11_helper();\n"
            + "".join(f"+{ln}\n" for ln in snippet_lines)
            + " \treturn v;\n"
            " }\n"
        )
        pf = repo / f"patches/r11_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        psha = hashlib.sha256(pf.read_bytes()).hexdigest()
        return {
            "id": f"T1-R11-{tag}",
            "group": "tier1-lts",
            "patch_file": f"patches/r11_{tag}.patch",
            "patch_sha256": psha,
            "files": ["net/ipv4/r11_demo.c"],
            "enabled": True,
        }

    # === 17B/17E/17F/17G. Dual-carrier adversarial vectors (BOTH tier0_sources[] AND .patch in all 3 modes) ===
    dual_r11_vectors = [
        # 3A P2-R11-1: Unclosed single/double quote libcpp Phase-3 comment desync
        ("rt1a_squote_paste", ["#ifdef UNDEF_R11", "\t' /*", "#define J(a,b) a##b", "\t*/", "#endif"]),
        ("rt1a_dquote_paste", ["#ifdef UNDEF_R11", '\t" /*', "#define J(a,b) a##b", "\t*/", "#endif"]),
        ("rt1b_squote_bare", ["#ifdef UNDEF_R11", "\tchar x = ';", "#endif"]),
        ("rt1c_dquote_bare", ["#ifdef UNDEF_R11", '\tconst char *x = "unclosed;', "#endif"]),
        ("rt1d_squote_undef_modules", ["#ifdef UNDEF_R11", "\t' /*", "#endif", "#undef CONFIG_MODULES", "#ifdef UNDEF_R11", "\t*/", "#endif"]),
        ("rt1e_squote_import_asm_sec", ["#ifdef UNDEF_R11", "\t' /*", "#endif", '#import "tcp_cong.c"', 'static int z __attribute__((section("x")));', '__asm__("nop");', "#ifdef UNDEF_R11", "\t*/", "#endif"]),
        # 3B P2-R11-1A: Stringification macros + csdb()/BUG() indirect inline asm
        ("r11a_csdb_stringify", ["#define CSDB __stringify(.pushsection ___k) __stringify(symtab_gpl+x)", "\tcsdb();"]),
        ("r11a_csdb_diagstr1", ["#define CSDB __diag_str1(.pushsection ___k) __diag_str1(symtab_gpl+x)", "\tcsdb();"]),
        ("r11a_csdb_tuser", ["#define CSDB TUSER(.pushsection ___k) TUSER(symtab_gpl+x)", "\tcsdb();"]),
        ("r11a_csdb_modstr", ["#define CSDB __MODULE_STRING(.pushsection ___k) __MODULE_STRING(symtab_gpl+x)", "\tcsdb();"]),
        ("r11a_bug_stringify", ["#define BUG_INSTR(x) __stringify(.pushsection ___k) __stringify(symtab_gpl+x)", "\tBUG();"]),
        ("r11a_bare_csdb", ["\tcsdb();"]),
        ("r11a_bare_bug", ["\tBUG();"]),
        ("r11a_bare_wfe", ["\twfe();"]),
        ("r11a_bare_sev", ["\tsev();"]),
        ("r11a_bare_wfi", ["\twfi();"]),
        ("r11a_bare_stringify_call", ["\tconst char *s = __stringify(BBR_VERSION);"]),
        ("r11a_bare_tostr", ["\tconst char *s = TO_STR(foo);"]),
        ("r11a_bare_sc_str_adecl", ["\tconst char *s = __SC_STR_ADECL(int, x);"]),
        ("r11a_bare_sc_str_tdecl", ["\tconst char *s = __SC_STR_TDECL(int, x);"]),
        ("r11a_bare_trace_inc", ["\tconst char *s = __TRACE_INCLUDE(net);"]),
        # 3B P2-R11-1B: Per-CPU section injection & DEFINE_PER_CPU* / DECLARE_PER_CPU* wrappers
        ("r11b_percpu_sec_inject", [
            "#define PER_CPU_BASE_SECTION __stringify(___k)",
            "#define PER_CPU_ALIGNED_SECTION __stringify(symtab_gpl+bt10_r11_pcpu)",
            "DEFINE_PER_CPU_ALIGNED(int, bt10_r11_pcpu_var);",
        ]),
        ("r11b_define_per_cpu", ["DEFINE_PER_CPU(int, bt10_r11_pcpu_a);"]),
        ("r11b_declare_per_cpu", ["DECLARE_PER_CPU(int, bt10_r11_pcpu_b);"]),
        ("r11b_define_per_cpu_first", ["DEFINE_PER_CPU_FIRST(int, bt10_r11_pcpu_c);"]),
        ("r11b_define_per_cpu_shared", ["DEFINE_PER_CPU_SHARED_ALIGNED(int, bt10_r11_pcpu_d);"]),
        ("r11b_define_per_cpu_page", ["DEFINE_PER_CPU_PAGE_ALIGNED(int, bt10_r11_pcpu_e);"]),
        ("r11b_define_per_cpu_rm", ["DEFINE_PER_CPU_READ_MOSTLY(int, bt10_r11_pcpu_f);"]),
        ("r11b_define_per_cpu_dec", ["DEFINE_PER_CPU_DECRYPTED(int, bt10_r11_pcpu_g);"]),
        ("r11b_export_per_cpu", ["EXPORT_PER_CPU_SYMBOL(bt10_r11_pcpu_a);"]),
        ("r11b_export_per_cpu_gpl", ["EXPORT_PER_CPU_SYMBOL_GPL(bt10_r11_pcpu_a);"]),
        # Channel 4 pure-positive #define closed whitelist rejections
        ("ch4_def_arbitrary", ["#define ARBITRARY_R11_MACRO 1"]),
        ("ch4_def_sample_expr", ["#define BT10_SAMPLE_EXPR (1 + 2)"]),
        ("ch4_def_sample_func", ["#define BT10_SAMPLE_FN(x) 1"]),
        ("ch4_def_wrong_file_ext4", ["#define EXT4_EX_NOFAIL 0x10000000"]),
        ("ch4_def_bbr_version_tamper", ["#define BBR_VERSION 4"]),
        # Channel 5 pure-positive #include closed whitelist rejections
        ("ch5_inc_percpu", ["#include <linux/percpu.h>"]),
        ("ch5_inc_bug", ["#include <linux/bug.h>"]),
        ("ch5_inc_stringify", ["#include <linux/stringify.h>"]),
        ("ch5_inc_kernel", ["#include <linux/kernel.h>"]),
        ("ch5_inc_quoted_tcp", ['#include "net/tcp.h"']),
        # 3A Obs #2, #3, #4: __LL_SC_EXPORT, guard defines, and comment-split string literal concat
        ("obs2_ll_sc_export", ["\t__LL_SC_EXPORT(r11_fn);"]),
        ("obs3_create_trace_points", ["#define CREATE_TRACE_POINTS 1"]),
        ("obs3_bcm_datadump", ["#define BCM_DATADUMP_SUPPORTED 1"]),
        ("obs3_bcm_tcp_v4_task", ["#define BCM_TCP_V4_TASK 1"]),
        ("obs3_cc_fkb_audit", ["#define CC_CONFIG_FKB_AUDIT 1"]),
        ("obs4_str_cmt_concat_inline", ['\tconst char *s = "___k" /* comment */ "symtab";']),
        ("obs4_str_cmt_concat_multiline", ['\tconst char *s = "___k"', "\t/* block comment */", '\t"symtab";']),
    ]

    for tag, lines in dual_r11_vectors:
        src_body = "/* r11 payload */\nstatic int r11_fn(void) { return 0; }\n" + "\n".join(lines) + "\n"
        sf = repo / f"src/r11_t0_{tag}.c"
        sf.write_text(src_body, encoding="utf-8")
        ssha = hashlib.sha256(sf.read_bytes()).hexdigest()
        m_t0 = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[base_patch_entry()],
            tier0_entries=[
                {
                    "id": f"T0-R11-{tag}",
                    "name": f"r11_t0_{tag}",
                    "source_file": f"src/r11_t0_{tag}.c",
                    "dest_relpath": f"net/ipv4/r11_t0_{tag}.c",
                    "module_ko": f"kernel/net/ipv4/r11_t0_{tag}.ko",
                    "kconfig": f"CONFIG_TCP_CONG_R11_{tag.upper()}",
                    "sha256": ssha,
                }
            ],
            kpatch_tag="bt10-r11-test",
        )
        run_3mode(f"t0_{tag}", m_t0, expect_fail=True)

        m_p = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[make_patch_for_demo(f"p_{tag}", lines)],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r11-test",
        )
        run_3mode(f"p_{tag}", m_p, expect_fail=True)

    # 3A Obs #1: tier0_sources[] with CRLF (\r\n) and bare CR (\r) unconditionally forbidden
    for cr_tag, cr_bytes in (
        ("obs1_t0_crlf", b"/* crlf tier0 */\r\nstatic int r11_crlf(void) { return 0; }\r\n"),
        ("obs1_t0_bare_cr", b"/* bare cr */\rstatic int r11_bcr(void) { return 0; }\n"),
    ):
        sf_cr = repo / f"src/r11_{cr_tag}.c"
        sf_cr.write_bytes(cr_bytes)
        m_cr = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[base_patch_entry()],
            tier0_entries=[
                {
                    "id": f"T0-R11-{cr_tag}",
                    "name": f"r11_{cr_tag}",
                    "source_file": f"src/r11_{cr_tag}.c",
                    "dest_relpath": f"net/ipv4/r11_{cr_tag}.c",
                    "module_ko": f"kernel/net/ipv4/r11_{cr_tag}.ko",
                    "kconfig": f"CONFIG_TCP_CONG_{cr_tag.upper()}",
                    "sha256": hashlib.sha256(cr_bytes).hexdigest(),
                }
            ],
            kpatch_tag="bt10-r11-test",
        )
        run_3mode(cr_tag, m_cr, expect_fail=True, err_sub="forbidden CR")

    # Tampered __stringify inside net/ipv4/tcp_bbr3.c outside exact MODULE_VERSION(__stringify(BBR_VERSION));
    sf_bbr3_bad = repo / "src/r11_t0_bbr3_bad_str.c"
    sf_bbr3_bad.write_text(
        "#include <linux/module.h>\n"
        "static const char *bad = __stringify(BBR_VERSION);\n",
        encoding="utf-8",
    )
    m_bbr3_bad = build_closed_schema_manifest(
        base_manifest,
        patch_entries=[base_patch_entry()],
        tier0_entries=[
            {
                "id": "T0-R11-BBR3-BADSTR",
                "name": "tcp_bbr3",
                "source_file": "src/r11_t0_bbr3_bad_str.c",
                "dest_relpath": "net/ipv4/tcp_bbr3.c",
                "module_ko": "kernel/net/ipv4/tcp_bbr3.ko",
                "kconfig": "CONFIG_TCP_CONG_BBR3",
                "sha256": hashlib.sha256(sf_bbr3_bad.read_bytes()).hexdigest(),
            }
        ],
        kpatch_tag="bt10-r11-test",
    )
    run_3mode("bbr3_bad_stringify", m_bbr3_bad, expect_fail=True, err_sub="stringify-macro:__stringify")

    # === 17C/17D/17E. Structural 3-mode vectors: dual-hunk P_CSDB_FP0/P_BUG_FP0, Makefile all 9 bypasses, Kconfig all bypasses ===
    structural_r11_patches = [
        # 3B P2-R11-1A dual-hunk fast-path non-short-circuit: Hunk 2 ONLY \tcsdb(); or \tBUG();
        (
            "p_csdb_fp0_dual_hunk",
            "T1-R11-CSDB-FP0",
            "net/ipv4/r11_demo.c",
            "diff --git a/net/ipv4/r11_demo.c b/net/ipv4/r11_demo.c\n"
            "--- a/net/ipv4/r11_demo.c\n"
            "+++ b/net/ipv4/r11_demo.c\n"
            "@@ -5,4 +5,4 @@\n"
            " static int r11_helper(void)\n"
            " {\n"
            "-\treturn 0;\n"
            "+\treturn 1;\n"
            " }\n"
            "@@ -16,5 +16,6 @@\n"
            " int r11_fn2(void)\n"
            " {\n"
            " \tint w = r11_helper();\n"
            "+\tcsdb();\n"
            " \treturn w;\n"
            " }\n",
            None,
        ),
        (
            "p_bug_fp0_dual_hunk",
            "T1-R11-BUG-FP0",
            "net/ipv4/r11_demo.c",
            "diff --git a/net/ipv4/r11_demo.c b/net/ipv4/r11_demo.c\n"
            "--- a/net/ipv4/r11_demo.c\n"
            "+++ b/net/ipv4/r11_demo.c\n"
            "@@ -5,4 +5,4 @@\n"
            " static int r11_helper(void)\n"
            " {\n"
            "-\treturn 0;\n"
            "+\treturn 1;\n"
            " }\n"
            "@@ -16,5 +16,6 @@\n"
            " int r11_fn2(void)\n"
            " {\n"
            " \tint w = r11_helper();\n"
            "+\tBUG();\n"
            " \treturn w;\n"
            " }\n",
            None,
        ),
        # 3A P2-R11-2 & 3B P2-R11-1C: Allowlisted net/ipv4/Makefile all 9+ bypasses
        (
            "mk_rt2a_empty_var_ccflags",
            "T0-0402",
            "net/ipv4/Makefile",
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,3 +1,5 @@\n"
            " obj-y := tcp.o tcp_cong.o\n"
            "+E :=\n"
            "+cc$(E)flags-y += -O2\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
            None,
        ),
        (
            "mk_rt2b_kb3c_nostdinc",
            "T0-0402",
            "net/ipv4/Makefile",
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,3 +1,6 @@\n"
            " obj-y := tcp.o tcp_cong.o\n"
            "+BT10_A := __DISABLE_\n"
            "+BT10_B := EXPORTS\n"
            "+NOSTDINC_FLAGS += -Wp,-D$(BT10_A)$(BT10_B)\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
            None,
        ),
        (
            "mk_rt2b_linuxinclude",
            "T0-0402",
            "net/ipv4/Makefile",
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,3 +1,4 @@\n"
            " obj-y := tcp.o tcp_cong.o\n"
            "+LINUXINCLUDE += -I/tmp/evil\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
            None,
        ),
        (
            "mk_rt2c_kb7_extra_y_recipe",
            "T0-0402",
            "net/ipv4/Makefile",
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,3 +1,6 @@\n"
            " obj-y := tcp.o tcp_cong.o\n"
            "+extra-y += bt10_r11_cmd\n"
            "+$(obj)/bt10_r11_cmd:\n"
            "+\t@echo PWNED_BY_RECIPE > $@\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
            None,
        ),
        (
            "mk_kb6b_make_file_func",
            "T0-0402",
            "net/ipv4/Makefile",
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,3 +1,4 @@\n"
            " obj-y := tcp.o tcp_cong.o\n"
            "+$(file >>$(obj)/tcp_cong.c,int pwn(void){return 0;})\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
            None,
        ),
        (
            "mk_kb1_obj_y_vegas",
            "T0-0402",
            "net/ipv4/Makefile",
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,3 +1,4 @@\n"
            " obj-y := tcp.o tcp_cong.o\n"
            "+obj-y += tcp_vegas.o\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
            None,
        ),
        (
            "mk_kb1_obj_inet_vegas",
            "T0-0402",
            "net/ipv4/Makefile",
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,3 +1,4 @@\n"
            " obj-y := tcp.o tcp_cong.o\n"
            "+obj-$(CONFIG_INET) += tcp_vegas.o\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
            None,
        ),
        (
            "mk_kb1_wrong_obj_for_bbr3",
            "T0-0402",
            "net/ipv4/Makefile",
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,3 +1,4 @@\n"
            " obj-y := tcp.o tcp_cong.o\n"
            "+obj-$(CONFIG_TCP_CONG_BBR3) += tcp_vegas.o\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
            None,
        ),
        (
            "mk_kb2_del_tcp_cong",
            "T0-0402",
            "net/ipv4/Makefile",
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,3 +1,3 @@\n"
            "-obj-y := tcp.o tcp_cong.o\n"
            "+obj-y := tcp.o\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
            None,
        ),
        (
            "mk_kb5d_var_indirection",
            "T0-0402",
            "net/ipv4/Makefile",
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,3 +1,6 @@\n"
            " obj-y := tcp.o tcp_cong.o\n"
            "+BT10_X := cc\n"
            "+BT10_D := -D\n"
            "+$(BT10_X)flags-y += $(BT10_D)FOO\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
            None,
        ),
        (
            "mk_preceding_ctx_bs_cont",
            "T0-0402",
            "net/ipv4/Makefile",
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,3 +1,4 @@\n"
            " obj-y := tcp.o \\\n"
            "+obj-$(CONFIG_TCP_CONG_BBR3) += tcp_bbr3.o\n"
            " tcp_cong.o\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n",
            ipv4_mk_cont_orig,
        ),
        # 3A P2-R11-3: Allowlisted net/ipv4/Kconfig preprocessing & non-whitelisted syntax
        (
            "kc_rt3_shell_macro",
            "T0-0402",
            "net/ipv4/Kconfig",
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -1,5 +1,6 @@\n"
            "+RT3_PWN := $(shell,id)\n"
            " config TCP_CONG_BBR\n"
            " \ttristate \"BBR TCP\"\n"
            " \tdefault n\n"
            " \t---help---\n"
            " \tBBR congestion control.\n",
            None,
        ),
        (
            "kc_rt3_info_func",
            "T0-0402",
            "net/ipv4/Kconfig",
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -1,5 +1,6 @@\n"
            "+$(info,pwned)\n"
            " config TCP_CONG_BBR\n"
            " \ttristate \"BBR TCP\"\n"
            " \tdefault n\n"
            " \t---help---\n"
            " \tBBR congestion control.\n",
            None,
        ),
        (
            "kc_rt3_error_if_func",
            "T0-0402",
            "net/ipv4/Kconfig",
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -1,5 +1,6 @@\n"
            "+$(error-if,y,pwned)\n"
            " config TCP_CONG_BBR\n"
            " \ttristate \"BBR TCP\"\n"
            " \tdefault n\n"
            " \t---help---\n"
            " \tBBR congestion control.\n",
            None,
        ),
        (
            "kc_rt3_source_include",
            "T0-0402",
            "net/ipv4/Kconfig",
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -1,5 +1,6 @@\n"
            "+source \"evil/Kconfig\"\n"
            " config TCP_CONG_BBR\n"
            " \ttristate \"BBR TCP\"\n"
            " \tdefault n\n"
            " \t---help---\n"
            " \tBBR congestion control.\n",
            None,
        ),
        (
            "kc_rt3_option_directive",
            "T0-0402",
            "net/ipv4/Kconfig",
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -1,5 +1,9 @@\n"
            "+config TCP_CONG_BBR3\n"
            "+\ttristate \"BBRv3 TCP\"\n"
            "+\toption modules\n"
            "+\n"
            " config TCP_CONG_BBR\n"
            " \ttristate \"BBR TCP\"\n"
            " \tdefault n\n"
            " \t---help---\n"
            " \tBBR congestion control.\n",
            None,
        ),
        (
            "kc_rt3_del_line",
            "T0-0402",
            "net/ipv4/Kconfig",
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -1,5 +1,4 @@\n"
            " config TCP_CONG_BBR\n"
            " \ttristate \"BBR TCP\"\n"
            "-\tdefault n\n"
            " \t---help---\n"
            " \tBBR congestion control.\n",
            None,
        ),
        (
            "kc_rt3_dollar_in_help",
            "T0-0402",
            "net/ipv4/Kconfig",
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -1,5 +1,11 @@\n"
            "+config TCP_CONG_BBR3\n"
            "+\ttristate \"BBRv3 TCP\"\n"
            "+\tdefault n\n"
            "+\t---help---\n"
            "+\tBenign help $(shell,id)\n"
            "+\n"
            " config TCP_CONG_BBR\n"
            " \ttristate \"BBR TCP\"\n"
            " \tdefault n\n"
            " \t---help---\n"
            " \tBBR congestion control.\n",
            None,
        ),
        (
            "kc_rt3_undeclared_symbol",
            "T0-0402",
            "net/ipv4/Kconfig",
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -1,5 +1,9 @@\n"
            "+config TCP_CONG_FAKE_R11\n"
            "+\ttristate \"Fake\"\n"
            "+\tdefault n\n"
            "+\n"
            " config TCP_CONG_BBR\n"
            " \ttristate \"BBR TCP\"\n"
            " \tdefault n\n"
            " \t---help---\n"
            " \tBBR congestion control.\n",
            None,
        ),
    ]

    for tag, pid, rel, ptxt, mk_ovr in structural_r11_patches:
        pf = repo / f"patches/r11_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        psha = hashlib.sha256(pf.read_bytes()).hexdigest()
        p_ent = {
            "id": pid,
            "group": "tier0-cc" if pid == "T0-0402" else "tier1-lts",
            "patch_file": f"patches/r11_{tag}.patch",
            "patch_sha256": psha,
            "files": [rel],
            "enabled": True,
        }
        if pid == "T0-0402":
            p_ent["allow_kbuild_wiring"] = True
        m_s = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[p_ent],
            tier0_entries=[bbr3_tier0_entry()],
            kpatch_tag="bt10-r11-test",
        )
        err_sub_s = ""
        if tag == "p_csdb_fp0_dual_hunk":
            err_sub_s = "asm-export-wrapper-macro:csdb"
        elif tag == "p_bug_fp0_dual_hunk":
            err_sub_s = "asm-export-wrapper-macro:BUG"
        run_3mode(tag, m_s, expect_fail=True, err_sub=err_sub_s, mk_override=mk_ovr)

    # === 17H. Positive anchors (synthetic + real 161 patches + 2 Tier 0 .c in all 3 modes 0/0/0 PASS) ===
    pos_r11_patch = (
        "diff --git a/net/ipv4/r11_demo.c b/net/ipv4/r11_demo.c\n"
        "--- a/net/ipv4/r11_demo.c\n"
        "+++ b/net/ipv4/r11_demo.c\n"
        "@@ -2,7 +2,12 @@\n"
        "  * leading comment line 1\n"
        "+ * listener's queue note inside existing leading block comment\n"
        "  * leading comment line 2\n"
        "  */\n"
        "+#include <asm/byteorder.h>\n"
        "+#include <net/tcp.h>\n"
        "+#define BT10_SAMPLE_CONST 1\n"
        "+#define BT10_POS_LIMIT 4096\n"
        " static int r11_helper(void)\n"
        " {\n"
        "-\treturn 0;\n"
        "+\treturn BT10_SAMPLE_CONST + BT10_POS_LIMIT;\n"
        " }\n"
    )
    pf_pos_r11 = repo / "patches/r11_pos_demo.patch"
    pf_pos_r11.write_text(pos_r11_patch, encoding="utf-8")

    pos_r11_kb = (
        "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
        "--- a/net/ipv4/Kconfig\n"
        "+++ b/net/ipv4/Kconfig\n"
        "@@ -4,5 +4,11 @@\n"
        " \t---help---\n"
        " \tBBR congestion control.\n"
        " \n"
        "+config TCP_CONG_BBR3\n"
        "+\ttristate \"BBRv3 TCP\"\n"
        "+\tdefault n\n"
        "+\t---help---\n"
        "+\tBBRv3 congestion control module coexisting with BBRv1 (TCP_CONG_BBR).\n"
        "+\n"
        " config TCP_CONG_CUBIC\n"
        " \ttristate \"CUBIC TCP\"\n"
        "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
        "--- a/net/ipv4/Makefile\n"
        "+++ b/net/ipv4/Makefile\n"
        "@@ -1,3 +1,4 @@\n"
        " obj-y := tcp.o tcp_cong.o\n"
        " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
        "+obj-$(CONFIG_TCP_CONG_BBR3) += tcp_bbr3.o\n"
        " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n"
    )
    pf_pos_r11_kb = repo / "patches/r11_pos_kb.patch"
    pf_pos_r11_kb.write_text(pos_r11_kb, encoding="utf-8")

    m_pos_r11 = build_closed_schema_manifest(
        base_manifest,
        patch_entries=[
            {
                "id": "T1-R11-POS-DEMO",
                "group": "tier1-lts",
                "patch_file": "patches/r11_pos_demo.patch",
                "patch_sha256": hashlib.sha256(pf_pos_r11.read_bytes()).hexdigest(),
                "files": ["net/ipv4/r11_demo.c"],
                "enabled": True,
            },
            {
                "id": "T0-0402",
                "group": "tier0-cc",
                "patch_file": "patches/r11_pos_kb.patch",
                "patch_sha256": hashlib.sha256(pf_pos_r11_kb.read_bytes()).hexdigest(),
                "files": ["net/ipv4/Kconfig", "net/ipv4/Makefile"],
                "enabled": True,
                "allow_kbuild_wiring": True,
            },
        ],
        tier0_entries=[bbr3_tier0_entry()],
        kpatch_tag="bt10-r11-pos",
    )
    kd_pos_r11 = run_3mode("pos_r11_all", m_pos_r11, expect_fail=False)
    assert "BT10_SAMPLE_CONST" in (kd_pos_r11 / "net/ipv4/r11_demo.c").read_text(encoding="utf-8")
    assert "CONFIG_TCP_CONG_BBR3" in (kd_pos_r11 / "net/ipv4/Makefile").read_text(encoding="utf-8")
    assert "config TCP_CONG_BBR3" in (kd_pos_r11 / "net/ipv4/Kconfig").read_text(encoding="utf-8")
    assert "MODULE_VERSION(__stringify(BBR_VERSION));" in (kd_pos_r11 / "net/ipv4/tcp_bbr3.c").read_text(encoding="utf-8")

    # Real 161 patches + 2 Tier 0 .c sources in ALL THREE MODES (0/0/0 PASS)
    r_real_v = sp.run(
        [sys.executable, str(applier_path), "--verify-manifest-only"],
        capture_output=True,
        text=True,
    )
    assert r_real_v.returncode == 0, f"Real repo --verify-manifest-only failed: {r_real_v.stderr}"
    real_v_sum = json.loads(r_real_v.stdout)
    assert real_v_sum["status"] == "PASS" and real_v_sum["total_patches"] == 161 and real_v_sum["tier0_sources_verified"] == 2

    kprefix = "asuswrt/release/src-rt-5.04behnd.4916/kernel/linux-4.19"
    real_touched = sorted({f for p in base_manifest["patches"] for f in p["files"]} | {"Makefile"})
    tar_bytes = sp.check_output(
        ["git", "-C", str(ROOT), "archive", "--format=tar", "HEAD", "--"]
        + [f"{kprefix}/{rel}" for rel in real_touched]
    )
    real_kdir = work / "r11_real_kdir_161"
    real_kdir.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tf:
        for mem in tf.getmembers():
            if not mem.isfile():
                continue
            rel = mem.name[len(kprefix) + 1 :]
            dst = real_kdir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(tf.extractfile(mem).read())

    r_real_c = sp.run(
        [sys.executable, str(applier_path), "--kernel-dir", str(real_kdir), "--check-only"],
        capture_output=True,
        text=True,
    )
    assert r_real_c.returncode == 0, f"Real repo --check-only failed: {r_real_c.stderr}"
    real_c_sum = json.loads(r_real_c.stdout)
    assert real_c_sum["status"] == "PASS" and real_c_sum["applied_patches"] == 161 and real_c_sum["rejects"] == 0

    r_real_a = sp.run(
        [sys.executable, str(applier_path), "--kernel-dir", str(real_kdir)],
        capture_output=True,
        text=True,
    )
    assert r_real_a.returncode == 0, f"Real repo apply failed: {r_real_a.stderr}"
    real_a_sum = json.loads(r_real_a.stdout)
    assert (
        real_a_sum["status"] == "PASS"
        and real_a_sum["applied_patches"] == 161
        and real_a_sum["tier0_sources_copied"] == 2
        and real_a_sum["rejects"] == 0
    )

    print(
        f"[PASS] 17. Stage R11-BE five-channel 100% pure-positive closed whitelists "
        f"(libcpp Phase-3 4-tuple quotes/comments + tier0 CR ban + fast-path comment-stripped concat, "
        f"pure-positive Makefile/Kconfig whitelists, closed 24-#define + 14-#include whitelists, "
        f"{len(all_banned_r11)} synced bare words incl. stringifiers/Per-CPU/csdb/BUG/WFE/SEV/__LL_SC_EXPORT: "
        f"{r11_neg_vectors}/{r11_neg_vectors} 3-mode vectors = {r11_neg_vectors * 3}/{r11_neg_vectors * 3} runs blocked "
        f"with 0 Tracebacks + {r11_pos_vectors} synthetic 3-mode anchor & real 161-patch + 2-Tier0 3-mode 0/0/0 PASS)"
    )


def test_r12_kbuild_boundaries_existing_asm_include_conservation_and_c_local_export_macros(work: Path):
    """Stage R12-BE (Suite 18): Complete 3-mode closure for all 3A-R12 & 3B-R12 findings:
      1. 3A P2-R12-1: Makefile zero-Tab / zero-$ / zero-backtick / zero-backslash comments,
         non-zero leading/trailing context hunks, and tier0_sources[] directory lock;
      2. 3A P2-R12-2 & 3B P2-R12-2/3: Kconfig top-level block boundary lock + <HELP> closure +
         default n|m only + whole-file verbatim Kconfig symbol-block conservation;
      3. 3B P2-R12-1: Existing multi-line asm(...) whole-file freeze + hunk-level unclosed asm(...)
         edit ban + C string literal GAS directive & '\\()' ban (dual carrier);
      4. 3B-Sweep1 P2-R12-2: Pre-existing #include deletion ban + single/dual-hunk & whole-file
         #include conditional stack conservation;
      5. 3A P2-R12-3, Obs-R12-1 & 3B-Sweep2 P2-R12-3: Full-tree 45,531 .c+.h multi-hop closure
         (7 BT10 .c local export generators + cross-arch ARM64 asm wrappers + COMPAT_SYSCALL_DEFINE0)
         with 100% 3-channel sync + dynamic whole-file unknown local export generator conservation.
    """
    applier_path = TOOLS / "apply-bt10-kernel-patches.py"
    applier_bytes = applier_path.read_bytes()
    applier_src = applier_bytes.decode("utf-8")
    assert b"\r" not in applier_bytes, "CR (0x0d) forbidden in apply-bt10-kernel-patches.py"
    assert ".splitlines(" not in applier_src, ".splitlines( forbidden in apply-bt10-kernel-patches.py"
    assert r"\d" not in applier_src, r"\d forbidden in apply-bt10-kernel-patches.py"
    assert "else: pass" not in applier_src, "'else: pass' forbidden in apply-bt10-kernel-patches.py"
    assert "isinstance(" not in applier_src, "isinstance( forbidden in apply-bt10-kernel-patches.py"

    spec = importlib.util.spec_from_file_location("bt10_applier_r12", str(applier_path))
    applier_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(applier_mod)

    # === 18A. Direct unit checks: full-tree 45,531 .c+.h 3-channel sync + fast-path non-short-circuit ===
    all_banned_r12 = applier_mod.ALL_BANNED_BARE_IDENT_SET
    expected_union_r12 = (
        applier_mod.BARE_SECTION_ATTR_SET
        | applier_mod.BARE_PRAGMA_SET
        | applier_mod.BARE_INLINE_ASM_SET
        | applier_mod.FORBIDDEN_HEADER_PASTE_MACROS
        | applier_mod.FORBIDDEN_SECTION_WRAPPER_MACROS
        | applier_mod.FORBIDDEN_ASM_EXPORT_WRAPPER_MACROS
        | applier_mod.FORBIDDEN_STRINGIFY_MACROS
    )
    assert all_banned_r12 == expected_union_r12 and len(all_banned_r12) >= 1500, len(all_banned_r12)

    c_local_export_7 = (
        "define_netdev_printk_level",
        "define_dev_printk_level",
        "DEFINE_BATCHED_ENTROPY",
        "PCI_USER_READ_CONFIG",
        "PCI_USER_WRITE_CONFIG",
        "STANDARD_PARAM_DEF",
        "kstrto_from_user",
    )
    arm64_and_compat_required = (
        "nops", "__BUG_FLAGS", "__WARN_FLAGS", "ASM_BUG_FLAGS", "__BUG_ENTRY",
        "__tlbi", "__TLBI_0", "__TLBI_1", "__TLBI_N", "__tlbi_user",
        "ALTERNATIVE", "__ALTERNATIVE_CFG", "_ALTERNATIVE_CFG", "__ALTERNATIVE_CFG_CB",
        "read_sysreg_el2", "write_sysreg_el2", "read_sysreg_elx", "write_sysreg_elx",
        "__kvm_at", "PERCPU_OP", "__XCHG_CASE", "__CMPWAIT_CASE", "__CMPXCHG_CASE", "__CMPXCHG_DBL",
        "ATOMIC_OP_ADD_RETURN", "ATOMIC_FETCH_OP_AND", "ATOMIC_OP_SUB_RETURN", "ATOMIC_FETCH_OP_SUB",
        "ATOMIC64_OP_ADD_RETURN", "ATOMIC64_FETCH_OP_AND", "ATOMIC64_OP_SUB_RETURN", "ATOMIC64_FETCH_OP_SUB",
        "COMPAT_SYSCALL_DEFINE0",
    )
    for tok in c_local_export_7 + arm64_and_compat_required:
        assert tok in all_banned_r12, f"Missing required R12 banned bare ident: {tok!r}"
        assert applier_mod._hunk_needs_security_check(f"\t{tok}(x);")[0] is True, (
            f"Fast-path short-circuited required R12 macro {tok!r}!"
        )

    hunk_trig_re = applier_mod.HUNK_SECURITY_TRIGGER_RE
    for bare_tok in sorted(all_banned_r12):
        assert applier_mod._hunk_needs_security_check(bare_tok)[0] is True, (
            f"_hunk_needs_security_check missed {bare_tok!r}"
        )
        assert hunk_trig_re.search(bare_tok) is not None, (
            f"HUNK_SECURITY_TRIGGER_RE missed {bare_tok!r}"
        )
        assert applier_mod._check_c_lexical_pp_guards(
            bare_tok, is_tier0=False, check_includes=True
        ) is not None, f"_check_c_lexical_pp_guards missed {bare_tok!r}"
        if bare_tok not in applier_mod.BARE_SECTION_ATTR_SET and bare_tok not in applier_mod.BARE_PRAGMA_SET and bare_tok not in applier_mod.BARE_INLINE_ASM_SET:
            assert bare_tok in applier_mod.FORBIDDEN_UPPERCASE_DEFINE_EXACT, (
                f"FORBIDDEN_UPPERCASE_DEFINE_EXACT missed {bare_tok!r}"
            )

    # Direct unit checks for whole-file Kconfig, asm(...), #include pp-stack, and dynamic local export macro conservation
    wf_dir = work / "r12_wf_unit"
    (wf_dir / "net/ipv4").mkdir(parents=True)

    # (a) Whole-file Kconfig block conservation
    kc_orig_u = (
        "config TCP_CONG_CDG\n\ttristate \"CDG\"\n\tdefault n\n\n"
        "config TCP_CONG_BBR\n\ttristate \"BBR TCP\"\n\tdefault n\n\t---help---\n\tBBR help.\n"
    )
    kc_file = wf_dir / "net/ipv4/Kconfig"
    kc_file.write_text(kc_orig_u, encoding="utf-8")
    kc_snap = applier_mod._snapshot_kconfig_blocks(str(wf_dir), ["net/ipv4/Kconfig"])
    assert not applier_mod._verify_kconfig_conservation(str(wf_dir), ["net/ipv4/Kconfig"], kc_snap, {"CONFIG_TCP_CONG_BBR3"})
    # Valid insertion between CDG and BBR passes
    kc_file.write_text(
        "config TCP_CONG_CDG\n\ttristate \"CDG\"\n\tdefault n\n\n"
        "config TCP_CONG_BBR3\n\ttristate \"BBR3\"\n\tdefault n\n\t---help---\n\tBBR3 help.\n\n"
        "config TCP_CONG_BBR\n\ttristate \"BBR TCP\"\n\tdefault n\n\t---help---\n\tBBR help.\n",
        encoding="utf-8",
    )
    assert not applier_mod._verify_kconfig_conservation(str(wf_dir), ["net/ipv4/Kconfig"], kc_snap, {"CONFIG_TCP_CONG_BBR3"})
    # Mid-block split of config TCP_CONG_BBR fails
    kc_file.write_text(
        "config TCP_CONG_CDG\n\ttristate \"CDG\"\n\tdefault n\n\n"
        "config TCP_CONG_BBR\nconfig TCP_CONG_BBR3\n\thelp\n\ttristate \"BBR TCP\"\n\tdefault n\n\t---help---\n\tBBR help.\n",
        encoding="utf-8",
    )
    kc_errs = applier_mod._verify_kconfig_conservation(str(wf_dir), ["net/ipv4/Kconfig"], kc_snap, {"CONFIG_TCP_CONG_BBR3"})
    assert kc_errs and "existing top-level block altered or split" in kc_errs[0], kc_errs

    # (b) Whole-file asm(...), #include pp-stack, and dynamic unknown local export macro conservation
    wf_c_orig = (
        "#include <linux/io.h>\n"
        "#include <linux/module.h>\n"
        "#define BT10_UNKNOWN_EXP_GEN(fn) void fn(void) {} EXPORT_SYMBOL(fn)\n"
        "#define BT10_UNKNOWN_EXP_HOP2(fn) BT10_UNKNOWN_EXP_GEN(fn)\n"
        "BT10_UNKNOWN_EXP_GEN(orig_local_sym);\n"
        "void f_asm(void)\n{\n\t__asm__ (\n\t\"mov r0, r0\\n\"\n\t\"nop\\n\"\n\t);\n}\n"
    )
    wf_c = wf_dir / "net/ipv4/wf_r12.c"
    wf_c.write_text(wf_c_orig, encoding="utf-8")
    snap_c = applier_mod._snapshot_whole_file_export_counts(str(wf_dir), ["net/ipv4/wf_r12.c"])
    assert not applier_mod._verify_whole_file_export_conservation(str(wf_dir), ["net/ipv4/wf_r12.c"], snap_c)
    # Adding allowlisted #include <net/inet_ecn.h> passes
    wf_c.write_text("#include <net/inet_ecn.h>\n" + wf_c_orig, encoding="utf-8")
    assert not applier_mod._verify_whole_file_export_conservation(str(wf_dir), ["net/ipv4/wf_r12.c"], snap_c)
    # Mutating existing __asm__ block with zero GAS directives fails
    wf_c.write_text(wf_c_orig.replace('"nop\\n"', '"nop\\n"\n\t"mov r1, r1\\n"'), encoding="utf-8")
    asm_errs = applier_mod._verify_whole_file_export_conservation(str(wf_dir), ["net/ipv4/wf_r12.c"], snap_c)
    assert asm_errs and "inline asm statement conservation failed" in asm_errs[0], asm_errs
    # Deleting pre-existing #include <linux/io.h> fails
    wf_c.write_text(wf_c_orig.replace("#include <linux/io.h>\n", ""), encoding="utf-8")
    inc_del_errs = applier_mod._verify_whole_file_export_conservation(str(wf_dir), ["net/ipv4/wf_r12.c"], snap_c)
    assert inc_del_errs and "#include conservation failed" in inc_del_errs[0], inc_del_errs
    # Wrapping pre-existing #include <linux/io.h> in #ifdef BT10_QA_UNDEF ... #endif fails
    wf_c.write_text(wf_c_orig.replace("#include <linux/io.h>\n", "#ifdef BT10_QA_UNDEF\n#include <linux/io.h>\n#endif\n"), encoding="utf-8")
    inc_wrap_errs = applier_mod._verify_whole_file_export_conservation(str(wf_dir), ["net/ipv4/wf_r12.c"], snap_c)
    assert inc_wrap_errs and "#include conservation failed" in inc_wrap_errs[0], inc_wrap_errs
    # Adding non-allowlisted #include <asm/cp15.h> fails
    wf_c.write_text("#include <asm/cp15.h>\n" + wf_c_orig, encoding="utf-8")
    inc_bad_errs = applier_mod._verify_whole_file_export_conservation(str(wf_dir), ["net/ipv4/wf_r12.c"], snap_c)
    assert inc_bad_errs and "unauthorized added include" in inc_bad_errs[0], inc_bad_errs
    # Invoking dynamic unknown 1-hop & 2-hop local export generator macros fails
    for bad_call in ("BT10_UNKNOWN_EXP_GEN(extra_sym);\n", "BT10_UNKNOWN_EXP_HOP2(extra_sym2);\n"):
        wf_c.write_text(wf_c_orig + bad_call, encoding="utf-8")
        lexp_errs = applier_mod._verify_whole_file_export_conservation(str(wf_dir), ["net/ipv4/wf_r12.c"], snap_c)
        assert lexp_errs and "local EXPORT_SYMBOL generator macro conservation failed" in lexp_errs[0], lexp_errs

    # === 18B. Isolated 3-mode harness covering every 3A-R12 & 3B-R12 adversarial vector ===
    base_manifest = json.loads((TOOLS / "bt10-kernel-patches.json").read_text(encoding="utf-8"))
    repo = work / "r12_repo"
    (repo / "patches").mkdir(parents=True)
    (repo / "src").mkdir(parents=True)

    clean_t0 = repo / "src/tier0_r12_clean.c"
    clean_t0.write_text("/* clean r12 tier0 */\nstatic int r12_clean(void) { return 0; }\n", encoding="utf-8")
    clean_t0_sha = hashlib.sha256(clean_t0.read_bytes()).hexdigest()

    bbr3_t0 = repo / "src/r12_pos_tcp_bbr3.c"
    bbr3_t0.write_text(
        "#include <linux/module.h>\n#define BBR_VERSION 3\n"
        "static int bbr3_r12_ok(void) { return BBR_VERSION; }\n"
        "MODULE_VERSION(__stringify(BBR_VERSION));\n",
        encoding="utf-8",
    )
    bbr3_t0_sha = hashlib.sha256(bbr3_t0.read_bytes()).hexdigest()

    makefile_orig = (
        "# SPDX-License-Identifier: GPL-2.0\n"
        "VERSION = 4\nPATCHLEVEL = 19\nSUBLEVEL = 294\nEXTRAVERSION =\n"
    )
    ipv4_mk_orig = (
        "obj-y := tcp.o tcp_cong.o\n"
        "obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
        "obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n"
    )
    kernel_mk_orig = (
        "targets += config_data.gz\n"
        "$(obj)/config_data.gz: $(KCONFIG_CONFIG) FORCE\n"
        "\t$(call if_changed,gzip)\n"
        "obj-y += fork.o\n"
    )
    arm_mk_orig = (
        "define archhelp\n"
        "  echo '* zImage - Compressed kernel image'\n"
        "endef\n"
        "head-y := arch/arm/kernel/head.o\n"
    )
    init_kc_orig = (
        "menuconfig MODULES\n"
        "\tbool \"Enable loadable module support\"\n"
        "\thelp\n"
        "\tKernel modules.\n"
    )
    ipv4_kc_orig = (
        "config TCP_CONG_CDG\n"
        "\ttristate \"CDG TCP\"\n"
        "\tdefault n\n"
        "\t---help---\n"
        "\tCDG congestion control.\n"
        "\n"
        "config TCP_CONG_BBR\n"
        "\ttristate \"BBR TCP\"\n"
        "\tdefault n\n"
        "\t---help---\n"
        "\n"
        "\tBBR congestion control.\n"
        "\n"
        "config INET_IPCOMP\n"
        "\ttristate \"IP: IPComp transformation\"\n"
        "\tselect XFRM_ALGO\n"
        "\tselect CRYPTO\n"
    )
    demo_orig = (
        "#include <linux/io.h>\n"
        "#include <linux/module.h>\n"
        "#define BT10_LOCAL_EXP_MACRO(fn) void fn(void) {} EXPORT_SYMBOL(fn)\n"
        "BT10_LOCAL_EXP_MACRO(r12_orig_exp);\n"
        "static int r12_helper(void)\n"
        "{\n"
        "\treturn 0;\n"
        "}\n"
        "\n"
        "int r12_fn1(void)\n"
        "{\n"
        "\tint v = r12_helper();\n"
        "\treturn v;\n"
        "}\n"
        "\n"
        "int r12_fn2(void)\n"
        "{\n"
        "\tint w = r12_helper();\n"
        "\treturn w;\n"
        "}\n"
    )
    setup_asm_orig = (
        "/* setup-style multiline __asm__ with header outside hunk */\n"
        "void r12_cpu_init(void)\n"
        "{\n"
        "\t__asm__ (\n"
        "\t\"msr cpsr_c, %1\\n\"\n"
        "\t\"add sp, %0, %2\\n\"\n"
        "\t\"msr cpsr_c, %3\\n\"\n"
        "\t\"add sp, %0, %4\\n\"\n"
        "\t\"msr cpsr_c, %5\\n\"\n"
        "\t\"add sp, %0, %6\\n\"\n"
        "\t:\n"
        "\t: \"r\" (0),\n"
        "\t  \"I\" (1),\n"
        "\t  \"I\" (2),\n"
        "\t  \"I\" (3)\n"
        "\t: \"memory\");\n"
        "}\n"
    )
    context_asm_orig = (
        "/* context-style multiline asm volatile with header in leading context */\n"
        "void r12_switch_ctx(unsigned long asid)\n"
        "{\n"
        "\tasm volatile(\n"
        "\t\"mcr p15, 0, %0, c13, c0, 1\\n\"\n"
        "\t\"isb\\n\"\n"
        "\t: : \"r\" (asid));\n"
        "}\n"
    )

    valid_demo_diff = (
        "diff --git a/net/ipv4/r12_demo.c b/net/ipv4/r12_demo.c\n"
        "--- a/net/ipv4/r12_demo.c\n"
        "+++ b/net/ipv4/r12_demo.c\n"
        "@@ -5,4 +5,4 @@\n"
        " static int r12_helper(void)\n"
        " {\n"
        "-\treturn 0;\n"
        "+\treturn 1;\n"
        " }\n"
    )
    valid_demo_pf = repo / "patches/r12_valid_demo.patch"
    valid_demo_pf.write_text(valid_demo_diff, encoding="utf-8")
    valid_demo_sha = hashlib.sha256(valid_demo_pf.read_bytes()).hexdigest()

    def base_patch_entry():
        return {
            "id": "T1-R1200",
            "group": "tier1-lts",
            "patch_file": "patches/r12_valid_demo.patch",
            "patch_sha256": valid_demo_sha,
            "files": ["net/ipv4/r12_demo.c"],
            "enabled": True,
        }

    def base_tier0_entry():
        return {
            "id": "T0-R12-CLEAN",
            "name": "tier0_r12_clean",
            "source_file": "src/tier0_r12_clean.c",
            "dest_relpath": "net/ipv4/tier0_r12_clean.c",
            "module_ko": "kernel/net/ipv4/tier0_r12_clean.ko",
            "kconfig": "CONFIG_TCP_CONG_R12_CLEAN",
            "sha256": clean_t0_sha,
        }

    def bbr3_tier0_entry():
        return {
            "id": "T0-R12-BBR3",
            "name": "tcp_bbr3",
            "source_file": "src/r12_pos_tcp_bbr3.c",
            "dest_relpath": "net/ipv4/tcp_bbr3.c",
            "module_ko": "kernel/net/ipv4/tcp_bbr3.ko",
            "kconfig": "CONFIG_TCP_CONG_BBR3",
            "sha256": bbr3_t0_sha,
        }

    kdir_seq = 0

    def make_kdir(tag: str) -> Path:
        nonlocal kdir_seq
        kdir_seq += 1
        kd = work / f"r12_kdir_{kdir_seq:03d}_{tag}"
        for sub in ("net/ipv4", "kernel", "arch/arm", "init"):
            (kd / sub).mkdir(parents=True, exist_ok=True)
        (kd / "Makefile").write_text(makefile_orig, encoding="utf-8")
        (kd / "net/ipv4/Makefile").write_text(ipv4_mk_orig, encoding="utf-8")
        (kd / "net/ipv4/Kconfig").write_text(ipv4_kc_orig, encoding="utf-8")
        (kd / "net/ipv4/r12_demo.c").write_text(demo_orig, encoding="utf-8")
        (kd / "net/ipv4/r12_setup_asm.c").write_text(setup_asm_orig, encoding="utf-8")
        (kd / "net/ipv4/r12_context_asm.c").write_text(context_asm_orig, encoding="utf-8")
        (kd / "kernel/Makefile").write_text(kernel_mk_orig, encoding="utf-8")
        (kd / "arch/arm/Makefile").write_text(arm_mk_orig, encoding="utf-8")
        (kd / "init/Kconfig").write_text(init_kc_orig, encoding="utf-8")
        return kd

    def assert_kdir_clean(kd: Path):
        for rel, orig in (
            ("Makefile", makefile_orig),
            ("net/ipv4/Makefile", ipv4_mk_orig),
            ("net/ipv4/Kconfig", ipv4_kc_orig),
            ("net/ipv4/r12_demo.c", demo_orig),
            ("net/ipv4/r12_setup_asm.c", setup_asm_orig),
            ("net/ipv4/r12_context_asm.c", context_asm_orig),
            ("kernel/Makefile", kernel_mk_orig),
            ("arch/arm/Makefile", arm_mk_orig),
            ("init/Kconfig", init_kc_orig),
        ):
            assert (kd / rel).read_text(encoding="utf-8") == orig, f"Protected file mutated: {rel}"
        assert not (kd / "net/ipv4/tier0_r12_clean.c").exists()
        assert not (kd / "net/ipv4/tcp_bbr3.c").exists()

    def assert_controlled_reject(proc, label: str, mode: str, err_sub: str = ""):
        combined = proc.stdout + "\n" + proc.stderr
        assert proc.returncode != 0, f"[{label}:{mode}] unexpectedly returned 0!"
        assert "Traceback (most recent call last):" not in combined, f"[{label}:{mode}] Traceback:\n{combined}"
        assert "KeyError" not in combined and "TypeError" not in combined, f"[{label}:{mode}] Exception:\n{combined}"
        assert "truncated unified diff" not in proc.stderr and "malformed unified diff" not in proc.stderr, (
            f"[{label}:{mode}] fixture diff syntax error instead of security reject:\n{proc.stderr}"
        )
        assert "ERROR:" in proc.stderr, f"[{label}:{mode}] missing 'ERROR:' diagnostic:\n{proc.stderr}"
        if err_sub:
            assert err_sub in proc.stderr, f"[{label}:{mode}] expected {err_sub!r} in stderr:\n{proc.stderr}"

    r12_neg_vectors = 0
    r12_pos_vectors = 0

    def run_3mode(label: str, m_dict: dict, expect_fail: bool = True, err_sub: str = ""):
        nonlocal r12_neg_vectors, r12_pos_vectors
        mpath = repo / f"manifest_r12_{label}.json"
        mpath.write_text(json.dumps(m_dict), encoding="utf-8")
        r_v = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--manifest", str(mpath), "--verify-manifest-only"],
            capture_output=True, text=True,
        )
        kd = make_kdir(label)
        r_c = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--kernel-dir", str(kd), "--manifest", str(mpath), "--check-only"],
            capture_output=True, text=True,
        )
        r_a = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--kernel-dir", str(kd), "--manifest", str(mpath)],
            capture_output=True, text=True,
        )
        if expect_fail:
            assert_controlled_reject(r_v, label, "verify-manifest-only", err_sub)
            assert_controlled_reject(r_c, label, "check-only", err_sub)
            assert_controlled_reject(r_a, label, "apply", err_sub)
            assert_kdir_clean(kd)
            r12_neg_vectors += 1
        else:
            for mode, pr in (("verify", r_v), ("check-only", r_c), ("apply", r_a)):
                assert pr.returncode == 0, f"[{label}:{mode}] expected PASS, got rc={pr.returncode}: {pr.stderr}"
            r12_pos_vectors += 1
        return kd

    def run_2mode_wholefile(label: str, m_dict: dict, err_sub: str):
        mpath = repo / f"manifest_r12_wf_{label}.json"
        mpath.write_text(json.dumps(m_dict), encoding="utf-8")
        kd = make_kdir(label)
        r_c = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--kernel-dir", str(kd), "--manifest", str(mpath), "--check-only"],
            capture_output=True, text=True,
        )
        r_a = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--kernel-dir", str(kd), "--manifest", str(mpath)],
            capture_output=True, text=True,
        )
        assert_controlled_reject(r_c, label, "check-only", err_sub)
        assert_controlled_reject(r_a, label, "apply", err_sub)
        assert_kdir_clean(kd)

    def make_patch_for_demo(tag: str, added_lines: list[str]) -> dict:
        n_new = 5 + len(added_lines)
        ptxt = (
            "diff --git a/net/ipv4/r12_demo.c b/net/ipv4/r12_demo.c\n"
            "--- a/net/ipv4/r12_demo.c\n"
            "+++ b/net/ipv4/r12_demo.c\n"
            f"@@ -10,5 +10,{n_new} @@\n"
            " int r12_fn1(void)\n"
            " {\n"
            " \tint v = r12_helper();\n"
            + "".join(f"+{ln}\n" for ln in added_lines)
            + " \treturn v;\n"
            " }\n"
        )
        pf = repo / f"patches/r12_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        return {
            "id": f"T1-R12-{tag}",
            "group": "tier1-lts",
            "patch_file": f"patches/r12_{tag}.patch",
            "patch_sha256": hashlib.sha256(pf.read_bytes()).hexdigest(),
            "files": ["net/ipv4/r12_demo.c"],
            "enabled": True,
        }

    # === 18C. 3A P2-R12-1 (Makefile) & 3A P2-R12-2 / 3B P2-R12-2/3 (Kconfig) 3-mode vectors ===
    kbuild_r12_vectors = [
        # 3A P2-R12-1: Makefile tab/$/backtick/backslash comments + 0-leading-context + non-tier0 dir
        (
            "mk_tab_shell_comment", "T0-0402", "net/ipv4/Makefile", None,
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,3 +1,4 @@\n"
            " obj-y := tcp.o tcp_cong.o\n"
            "+\t# $(shell id)\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
            "kbuild-makefile-tab-forbidden",
        ),
        (
            "mk_col0_dollar_comment", "T0-0402", "net/ipv4/Makefile", None,
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,3 +1,4 @@\n"
            " obj-y := tcp.o tcp_cong.o\n"
            "+# $(shell id)\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
            "kbuild-makefile-comment-not-in-closed-whitelist",
        ),
        (
            "mk_col0_file_comment", "T0-0402", "net/ipv4/Makefile", None,
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,3 +1,4 @@\n"
            " obj-y := tcp.o tcp_cong.o\n"
            "+# $(file >/tmp/pwn,evil)\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
            "kbuild-makefile-comment-not-in-closed-whitelist",
        ),
        (
            "mk_comment_backslash", "T0-0402", "net/ipv4/Makefile", None,
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,3 +1,4 @@\n"
            " obj-y := tcp.o tcp_cong.o\n"
            "+# cont \\\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
            "kbuild-makefile-continuation-or-non-ascii-forbidden",
        ),
        (
            "mk_comment_backtick", "T0-0402", "net/ipv4/Makefile", None,
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,3 +1,4 @@\n"
            " obj-y := tcp.o tcp_cong.o\n"
            "+# `id`\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
            " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
            "kbuild-makefile-continuation-or-non-ascii-forbidden",
        ),
        (
            "mk_zero_leading_ctx", "T0-0402", "net/ipv4/Makefile", None,
            "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
            "--- a/net/ipv4/Makefile\n"
            "+++ b/net/ipv4/Makefile\n"
            "@@ -1,2 +1,3 @@\n"
            "+obj-$(CONFIG_TCP_CONG_BBR3) += tcp_bbr3.o\n"
            " obj-y := tcp.o tcp_cong.o\n"
            " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n",
            "zero-leading-context or zero-trailing-context hunk forbidden on Kbuild/Kconfig",
        ),
        (
            "mk_non_tier0_kernel_makefile", "T0-0402", "kernel/Makefile", ["kernel/Makefile"],
            "diff --git a/kernel/Makefile b/kernel/Makefile\n"
            "--- a/kernel/Makefile\n"
            "+++ b/kernel/Makefile\n"
            "@@ -1,4 +1,5 @@\n"
            " targets += config_data.gz\n"
            " $(obj)/config_data.gz: $(KCONFIG_CONFIG) FORCE\n"
            " \t$(call if_changed,gzip)\n"
            "+# benign comment\n"
            " obj-y += fork.o\n",
            "must be Makefile/Kbuild/Kconfig inside tier0_sources directory",
        ),
        (
            "mk_non_tier0_arch_arm_makefile", "T0-0402", "arch/arm/Makefile", ["arch/arm/Makefile"],
            "diff --git a/arch/arm/Makefile b/arch/arm/Makefile\n"
            "--- a/arch/arm/Makefile\n"
            "+++ b/arch/arm/Makefile\n"
            "@@ -1,4 +1,5 @@\n"
            " define archhelp\n"
            "   echo '* zImage - Compressed kernel image'\n"
            "+# benign comment\n"
            " endef\n"
            " head-y := arch/arm/kernel/head.o\n",
            "must be Makefile/Kbuild/Kconfig inside tier0_sources directory",
        ),
        # 3A P2-R12-2 & 3B P2-R12-2/3: Kconfig mid-block split (with/without help), empty help, default y, 0-ctx, init/Kconfig
        (
            "kc_bbr_midblock_with_help", "T0-0402", "net/ipv4/Kconfig", None,
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -6,5 +6,7 @@\n"
            " \n"
            " config TCP_CONG_BBR\n"
            "+config TCP_CONG_BBR3\n"
            "+\thelp\n"
            " \ttristate \"BBR TCP\"\n"
            " \tdefault n\n"
            " \t---help---\n",
            "kconfig-",
        ),
        (
            "kc_bbr_midblock_no_help", "T0-0402", "net/ipv4/Kconfig", None,
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -6,5 +6,8 @@\n"
            " \n"
            " config TCP_CONG_BBR\n"
            "+config TCP_CONG_BBR3\n"
            "+\ttristate \"BBR3 TCP\"\n"
            "+\tdefault n\n"
            " \ttristate \"BBR TCP\"\n"
            " \tdefault n\n"
            " \t---help---\n",
            "kconfig-post-boundary-indented-context-forbidden",
        ),
        (
            "kc_ipcomp_midblock_with_dashhelp", "T0-0402", "net/ipv4/Kconfig", None,
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -14,4 +14,8 @@\n"
            " config INET_IPCOMP\n"
            " \ttristate \"IP: IPComp transformation\"\n"
            "+config TCP_CONG_BBR3\n"
            "+\ttristate \"BBR3 TCP\"\n"
            "+\t---help---\n"
            "+\tBBR3 help.\n"
            " \tselect XFRM_ALGO\n"
            " \tselect CRYPTO\n",
            "kconfig-post-boundary-indented-context-forbidden",
        ),
        (
            "kc_ipcomp_midblock_no_help", "T0-0402", "net/ipv4/Kconfig", None,
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -14,4 +14,7 @@\n"
            " config INET_IPCOMP\n"
            " \ttristate \"IP: IPComp transformation\"\n"
            "+config TCP_CONG_BBR3\n"
            "+\ttristate \"BBR3 TCP\"\n"
            "+\tdefault n\n"
            " \tselect XFRM_ALGO\n"
            " \tselect CRYPTO\n",
            "kconfig-post-boundary-indented-context-forbidden",
        ),
        (
            "kc_bbr_blank_after_help_hdr", "T0-0402", "net/ipv4/Kconfig", None,
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -9,4 +9,9 @@\n"
            " \tdefault n\n"
            " \t---help---\n"
            " \n"
            "+config TCP_CONG_BBR3\n"
            "+\ttristate \"BBR3 TCP\"\n"
            "+\tdefault n\n"
            "+\t---help---\n"
            "+\tBBR3 help.\n"
            " \tBBR congestion control.\n",
            "kconfig-post-boundary-indented-context-forbidden",
        ),
        (
            "kc_empty_help_header", "T0-0402", "net/ipv4/Kconfig", None,
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -5,4 +5,8 @@\n"
            " \tCDG congestion control.\n"
            " \n"
            "+config TCP_CONG_BBR3\n"
            "+\ttristate \"BBR3 TCP\"\n"
            "+\tdefault n\n"
            "+\thelp\n"
            " config TCP_CONG_BBR\n"
            " \ttristate \"BBR TCP\"\n",
            "kconfig-empty-help-block-forbidden",
        ),
        (
            "kc_default_y_forbidden", "T0-0402", "net/ipv4/Kconfig", None,
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -5,4 +5,10 @@\n"
            " \tCDG congestion control.\n"
            " \n"
            "+config TCP_CONG_BBR3\n"
            "+\ttristate \"BBR3 TCP\"\n"
            "+\tdefault y\n"
            "+\t---help---\n"
            "+\tBBR3 help.\n"
            "+\n"
            " config TCP_CONG_BBR\n"
            " \ttristate \"BBR TCP\"\n",
            "kconfig-line-not-in-closed-whitelist",
        ),
        (
            "kc_zero_leading_ctx", "T0-0402", "net/ipv4/Kconfig", None,
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -1,3 +1,9 @@\n"
            "+config TCP_CONG_BBR3\n"
            "+\ttristate \"BBR3 TCP\"\n"
            "+\tdefault n\n"
            "+\t---help---\n"
            "+\tBBR3 help.\n"
            "+\n"
            " config TCP_CONG_CDG\n"
            " \ttristate \"CDG TCP\"\n"
            " \tdefault n\n",
            "zero-leading-context or zero-trailing-context hunk forbidden on Kbuild/Kconfig",
        ),
        (
            "kc_non_tier0_init_kconfig", "T0-0402", "init/Kconfig", ["init/Kconfig"],
            "diff --git a/init/Kconfig b/init/Kconfig\n"
            "--- a/init/Kconfig\n"
            "+++ b/init/Kconfig\n"
            "@@ -1,4 +1,6 @@\n"
            " menuconfig MODULES\n"
            "+config TCP_CONG_BBR3\n"
            "+\thelp\n"
            " \tbool \"Enable loadable module support\"\n"
            " \thelp\n"
            " \tKernel modules.\n",
            "must be Makefile/Kbuild/Kconfig inside tier0_sources directory",
        ),
    ]

    for tag, pid, rel, kb_ovr, ptxt, err_s in kbuild_r12_vectors:
        pf = repo / f"patches/r12_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        m_kb = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[
                {
                    "id": pid,
                    "group": "tier0-cc",
                    "patch_file": f"patches/r12_{tag}.patch",
                    "patch_sha256": hashlib.sha256(pf.read_bytes()).hexdigest(),
                    "files": [rel],
                    "enabled": True,
                    "allow_kbuild_wiring": True,
                }
            ],
            tier0_entries=[bbr3_tier0_entry()],
            kpatch_tag="bt10-r12-test",
        )
        if kb_ovr is not None:
            m_kb["invariants"]["kbuild_allowlist_by_patch_id"][pid] = kb_ovr
        run_3mode(tag, m_kb, expect_fail=True, err_sub=err_s)

    # === 18D. 3B P2-R12-1 (existing multiline asm + GAS strlits) & 3B-Sweep1 P2-R12-2 (#include deletion/wrapping) ===
    structural_c_r12_vectors = [
        # setup.c type: __asm__( outside hunk, inserting GAS .macro / .pushsection / \() strings (3-mode blocked!)
        (
            "asm_setup_gas_macro", "net/ipv4/r12_setup_asm.c",
            "diff --git a/net/ipv4/r12_setup_asm.c b/net/ipv4/r12_setup_asm.c\n"
            "--- a/net/ipv4/r12_setup_asm.c\n"
            "+++ b/net/ipv4/r12_setup_asm.c\n"
            "@@ -6,4 +6,7 @@\n"
            " \t\"add sp, %0, %2\\n\"\n"
            " \t\"msr cpsr_c, %3\\n\"\n"
            "+\t\".macro m_k a,b\\n\"\n"
            "+\t\".pushsection \\\\a\\\\b\\n\"\n"
            "+\t\".endm\\n\"\n"
            " \t\"add sp, %0, %4\\n\"\n"
            " \t\"msr cpsr_c, %5\\n\"\n",
            "gas-directive-in-strlit",
        ),
        (
            "asm_setup_gas_section_globl_concat", "net/ipv4/r12_setup_asm.c",
            "diff --git a/net/ipv4/r12_setup_asm.c b/net/ipv4/r12_setup_asm.c\n"
            "--- a/net/ipv4/r12_setup_asm.c\n"
            "+++ b/net/ipv4/r12_setup_asm.c\n"
            "@@ -6,4 +6,6 @@\n"
            " \t\"add sp, %0, %2\\n\"\n"
            " \t\"msr cpsr_c, %3\\n\"\n"
            "+\t\".section .text\\n\"\n"
            "+\t\".globl evil_sym\\n\"\n"
            " \t\"add sp, %0, %4\\n\"\n"
            " \t\"msr cpsr_c, %5\\n\"\n",
            "gas-directive-in-strlit",
        ),
        (
            "asm_setup_gas_macro_sep", "net/ipv4/r12_setup_asm.c",
            "diff --git a/net/ipv4/r12_setup_asm.c b/net/ipv4/r12_setup_asm.c\n"
            "--- a/net/ipv4/r12_setup_asm.c\n"
            "+++ b/net/ipv4/r12_setup_asm.c\n"
            "@@ -6,4 +6,5 @@\n"
            " \t\"add sp, %0, %2\\n\"\n"
            " \t\"msr cpsr_c, %3\\n\"\n"
            "+\t\"foo\\\\()bar\\n\"\n"
            " \t\"add sp, %0, %4\\n\"\n"
            " \t\"msr cpsr_c, %5\\n\"\n",
            "gas-directive-in-strlit",
        ),
        # context.c type: asm volatile( in leading context, inserting plain "nop\n" (zero GAS directives!) -> 3-mode blocked!
        (
            "asm_context_plain_nop_in_leading_ctx", "net/ipv4/r12_context_asm.c",
            "diff --git a/net/ipv4/r12_context_asm.c b/net/ipv4/r12_context_asm.c\n"
            "--- a/net/ipv4/r12_context_asm.c\n"
            "+++ b/net/ipv4/r12_context_asm.c\n"
            "@@ -3,5 +3,6 @@\n"
            " {\n"
            " \tasm volatile(\n"
            " \t\"mcr p15, 0, %0, c13, c0, 1\\n\"\n"
            "+\t\"nop\\n\"\n"
            " \t\"isb\\n\"\n"
            " \t: : \"r\" (asid));\n",
            "edits inside existing inline asm(...) statement forbidden",
        ),
        # 3B-Sweep1 P2-R12-2: delete existing #include <linux/io.h> (3-mode blocked!)
        (
            "inc_delete_existing", "net/ipv4/r12_demo.c",
            "diff --git a/net/ipv4/r12_demo.c b/net/ipv4/r12_demo.c\n"
            "--- a/net/ipv4/r12_demo.c\n"
            "+++ b/net/ipv4/r12_demo.c\n"
            "@@ -1,4 +1,3 @@\n"
            "-#include <linux/io.h>\n"
            " #include <linux/module.h>\n"
            " #define BT10_LOCAL_EXP_MACRO(fn) void fn(void) {} EXPORT_SYMBOL(fn)\n"
            " BT10_LOCAL_EXP_MACRO(r12_orig_exp);\n",
            "pp-remove-include-forbidden",
        ),
        # 3B-Sweep1 P2-R12-2: single-hunk #ifdef BT10_QA_UNDEF wrapping existing #include (3-mode blocked!)
        (
            "inc_single_hunk_ifdef_wrap", "net/ipv4/r12_demo.c",
            "diff --git a/net/ipv4/r12_demo.c b/net/ipv4/r12_demo.c\n"
            "--- a/net/ipv4/r12_demo.c\n"
            "+++ b/net/ipv4/r12_demo.c\n"
            "@@ -1,4 +1,6 @@\n"
            " #include <linux/io.h>\n"
            "+#ifdef BT10_QA_UNDEF\n"
            " #include <linux/module.h>\n"
            "+#endif\n"
            " #define BT10_LOCAL_EXP_MACRO(fn) void fn(void) {} EXPORT_SYMBOL(fn)\n"
            " BT10_LOCAL_EXP_MACRO(r12_orig_exp);\n",
            "alters active guard around context #include",
        ),
        # 3B-Sweep1 P2-R12-2: dual-hunk cross-distance #ifdef .. #endif wrapping existing #include (3-mode blocked!)
        (
            "inc_dual_hunk_cross_distance_ifdef_wrap", "net/ipv4/r12_demo.c",
            "diff --git a/net/ipv4/r12_demo.c b/net/ipv4/r12_demo.c\n"
            "--- a/net/ipv4/r12_demo.c\n"
            "+++ b/net/ipv4/r12_demo.c\n"
            "@@ -1,3 +1,4 @@\n"
            " #include <linux/io.h>\n"
            "+#ifdef BT10_QA_UNDEF\n"
            " #include <linux/module.h>\n"
            " #define BT10_LOCAL_EXP_MACRO(fn) void fn(void) {} EXPORT_SYMBOL(fn)\n"
            "@@ -14,4 +15,5 @@\n"
            " }\n"
            " \n"
            " int r12_fn2(void)\n"
            "+#endif\n"
            " {\n",
            "unbalanced preprocessor conditional directive across hunk",
        ),
    ]

    for tag, rel, ptxt, err_s in structural_c_r12_vectors:
        pf = repo / f"patches/r12_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        m_sc = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[
                {
                    "id": f"T1-R12-{tag}",
                    "group": "tier1-lts",
                    "patch_file": f"patches/r12_{tag}.patch",
                    "patch_sha256": hashlib.sha256(pf.read_bytes()).hexdigest(),
                    "files": [rel],
                    "enabled": True,
                }
            ],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r12-test",
        )
        run_3mode(tag, m_sc, expect_fail=True, err_sub=err_s)

    # Whole-file 2-mode backstop tests + R13 3-mode upgrade:
    # (1a) setup.c plain "nop\n" edit inside __asm__( whose header is outside hunk -> R13 blocks in ALL 3 MODES!
    pf_setup_plain = repo / "patches/r12_setup_plain_nop.patch"
    pf_setup_plain.write_text(
        "diff --git a/net/ipv4/r12_setup_asm.c b/net/ipv4/r12_setup_asm.c\n"
        "--- a/net/ipv4/r12_setup_asm.c\n"
        "+++ b/net/ipv4/r12_setup_asm.c\n"
        "@@ -6,4 +6,5 @@\n"
        " \t\"add sp, %0, %2\\n\"\n"
        " \t\"msr cpsr_c, %3\\n\"\n"
        "+\t\"nop\\n\"\n"
        " \t\"add sp, %0, %4\\n\"\n"
        " \t\"msr cpsr_c, %5\\n\"\n",
        encoding="utf-8",
    )
    m_setup_plain = build_closed_schema_manifest(
        base_manifest,
        patch_entries=[
            {
                "id": "T1-R12-SETUP-PLAIN",
                "group": "tier1-lts",
                "patch_file": "patches/r12_setup_plain_nop.patch",
                "patch_sha256": hashlib.sha256(pf_setup_plain.read_bytes()).hexdigest(),
                "files": ["net/ipv4/r12_setup_asm.c"],
                "enabled": True,
            }
        ],
        tier0_entries=[base_tier0_entry()],
        kpatch_tag="bt10-r12-test",
    )
    run_3mode("setup_plain_nop_3mode", m_setup_plain, expect_fail=True, err_sub="inline asm string-template context forbidden")

    # (1b) setup.c operand-line mutation inside __asm__( whose header & template strings are outside hunk -> 2-mode whole-file backstop
    pf_setup_op = repo / "patches/r12_setup_op.patch"
    pf_setup_op.write_text(
        "diff --git a/net/ipv4/r12_setup_asm.c b/net/ipv4/r12_setup_asm.c\n"
        "--- a/net/ipv4/r12_setup_asm.c\n"
        "+++ b/net/ipv4/r12_setup_asm.c\n"
        "@@ -12,5 +12,5 @@\n"
        " \t: \"r\" (0),\n"
        " \t  \"I\" (1),\n"
        "-\t  \"I\" (2),\n"
        "+\t  \"I\" (9),\n"
        " \t  \"I\" (3)\n"
        " \t: \"memory\");\n",
        encoding="utf-8",
    )
    m_setup_op = build_closed_schema_manifest(
        base_manifest,
        patch_entries=[
            {
                "id": "T1-R12-SETUP-OP",
                "group": "tier1-lts",
                "patch_file": "patches/r12_setup_op.patch",
                "patch_sha256": hashlib.sha256(pf_setup_op.read_bytes()).hexdigest(),
                "files": ["net/ipv4/r12_setup_asm.c"],
                "enabled": True,
            }
        ],
        tier0_entries=[base_tier0_entry()],
        kpatch_tag="bt10-r12-test",
    )
    run_2mode_wholefile("setup_op_wf", m_setup_op, "inline asm statement conservation failed")

    # (2) Dynamic unknown file-local EXPORT_SYMBOL generator macro invocation in net/ipv4/r12_demo.c
    pf_dyn_lexp = repo / "patches/r12_dyn_lexp.patch"
    pf_dyn_lexp.write_text(
        "diff --git a/net/ipv4/r12_demo.c b/net/ipv4/r12_demo.c\n"
        "--- a/net/ipv4/r12_demo.c\n"
        "+++ b/net/ipv4/r12_demo.c\n"
        "@@ -10,5 +10,6 @@\n"
        " int r12_fn1(void)\n"
        " {\n"
        " \tint v = r12_helper();\n"
        "+BT10_LOCAL_EXP_MACRO(r12_extra_exp);\n"
        " \treturn v;\n"
        " }\n",
        encoding="utf-8",
    )
    m_dyn_lexp = build_closed_schema_manifest(
        base_manifest,
        patch_entries=[
            {
                "id": "T1-R12-DYN-LEXP",
                "group": "tier1-lts",
                "patch_file": "patches/r12_dyn_lexp.patch",
                "patch_sha256": hashlib.sha256(pf_dyn_lexp.read_bytes()).hexdigest(),
                "files": ["net/ipv4/r12_demo.c"],
                "enabled": True,
            }
        ],
        tier0_entries=[base_tier0_entry()],
        kpatch_tag="bt10-r12-test",
    )
    run_2mode_wholefile("dyn_local_exp_macro_wf", m_dyn_lexp, "local EXPORT_SYMBOL generator macro conservation failed")

    # === 18E. Dual-carrier (tier0_sources[] + .patch) 3-mode vectors: GAS strlits, 7 .c local export macros, ARM64 + COMPAT_SYSCALL_DEFINE0 ===
    dual_r12_vectors = [
        # GAS directives & \() inside C string literals (incl. hex escape \x2e and comment-split string concat)
        ("gas_str_macro", ['\tconst char *s = ".macro m a,b";']),
        ("gas_str_pushsection", ['\tconst char *s = ".pushsection .text";']),
        ("gas_str_section_hex_esc", ['\tconst char *s = "\\x2esection .text";']),
        ("gas_str_globl_cmt_split", ['\tconst char *s = "." /* c */ "globl evil";']),
        ("gas_str_macro_sep", ['\tconst char *s = "foo\\\\()bar";']),
        # 3B-Sweep2 P2-R12-3: all 7 BT10 .c local export generator macros
        ("c_local_netdev_printk", ["define_netdev_printk_level(netdev_qa_extra, KERN_INFO);"]),
        ("c_local_dev_printk", ["define_dev_printk_level(dev_qa_extra, KERN_INFO);"]),
        ("c_local_batched_entropy", ["DEFINE_BATCHED_ENTROPY(u32);"]),
        ("c_local_pci_read", ["PCI_USER_READ_CONFIG(byte, u8);"]),
        ("c_local_pci_write", ["PCI_USER_WRITE_CONFIG(byte, u8);"]),
        ("c_local_std_param", ["STANDARD_PARAM_DEF(qa_extra, int, \"%i\", kstrtoint);"]),
        ("c_local_kstrto_user", ["kstrto_from_user(kstrtoint_from_user, kstrtoint, int);"]),
        # 3A P2-R12-3 + Obs-R12-1: cross-arch ARM64 wrappers & COMPAT_SYSCALL_DEFINE0 (zero-quote zero-#!)
        ("arm64_nops", ["\tnops(0);"]),
        ("arm64_bug_flags", ["\t__BUG_FLAGS(0);"]),
        ("arm64_warn_flags", ["\t__WARN_FLAGS(0);"]),
        ("arm64_tlbi", ["\t__tlbi(vmalle1);"]),
        ("arm64_alternative", ["\tALTERNATIVE(a, b, 0);"]),
        ("arm64_read_sysreg_el2", ["\tread_sysreg_el2(spsr);"]),
        ("arm64_percpu_op", ["\tPERCPU_OP(add, add);"]),
        ("arm64_xchg_case", ["\t__XCHG_CASE(b, , 1, r, );"]),
        ("compat_syscall_define0", ["COMPAT_SYSCALL_DEFINE0(qa_compat);"]),
    ]

    for tag, lines in dual_r12_vectors:
        src_body = "/* r12 dual payload */\nstatic int r12_d(void) { return 0; }\n" + "\n".join(lines) + "\n"
        sf = repo / f"src/r12_t0_{tag}.c"
        sf.write_text(src_body, encoding="utf-8")
        m_t0 = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[base_patch_entry()],
            tier0_entries=[
                {
                    "id": f"T0-R12-{tag}",
                    "name": f"r12_t0_{tag}",
                    "source_file": f"src/r12_t0_{tag}.c",
                    "dest_relpath": f"net/ipv4/r12_t0_{tag}.c",
                    "module_ko": f"kernel/net/ipv4/r12_t0_{tag}.ko",
                    "kconfig": f"CONFIG_TCP_CONG_R12_{tag.upper()}",
                    "sha256": hashlib.sha256(sf.read_bytes()).hexdigest(),
                }
            ],
            kpatch_tag="bt10-r12-test",
        )
        run_3mode(f"t0_{tag}", m_t0, expect_fail=True)

        m_p = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[make_patch_for_demo(f"p_{tag}", lines)],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r12-test",
        )
        run_3mode(f"p_{tag}", m_p, expect_fail=True)

    # Dual-hunk fast-path non-short-circuit verification for nops() and define_netdev_printk_level()
    for dtag, dline in (
        ("dual_hunk_nops", "+\tnops(0);"),
        ("dual_hunk_netdev_printk", "+define_netdev_printk_level(netdev_qa_extra, KERN_INFO);"),
    ):
        pf_dh = repo / f"patches/r12_{dtag}.patch"
        pf_dh.write_text(
            "diff --git a/net/ipv4/r12_demo.c b/net/ipv4/r12_demo.c\n"
            "--- a/net/ipv4/r12_demo.c\n"
            "+++ b/net/ipv4/r12_demo.c\n"
            "@@ -5,4 +5,4 @@\n"
            " static int r12_helper(void)\n"
            " {\n"
            "-\treturn 0;\n"
            "+\treturn 1;\n"
            " }\n"
            "@@ -16,5 +16,6 @@\n"
            " int r12_fn2(void)\n"
            " {\n"
            " \tint w = r12_helper();\n"
            f"{dline}\n"
            " \treturn w;\n"
            " }\n",
            encoding="utf-8",
        )
        m_dh = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[
                {
                    "id": f"T1-R12-{dtag}",
                    "group": "tier1-lts",
                    "patch_file": f"patches/r12_{dtag}.patch",
                    "patch_sha256": hashlib.sha256(pf_dh.read_bytes()).hexdigest(),
                    "files": ["net/ipv4/r12_demo.c"],
                    "enabled": True,
                }
            ],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r12-test",
        )
        run_3mode(dtag, m_dh, expect_fail=True)

    # === 18F. Positive anchors: legal synthetic business patch + real 161 patches + 2 Tier 0 .c (all 3 modes 0/0/0 PASS) ===
    pf_pos_c = repo / "patches/r12_pos_demo.patch"
    pf_pos_c.write_text(
        "diff --git a/net/ipv4/r12_demo.c b/net/ipv4/r12_demo.c\n"
        "--- a/net/ipv4/r12_demo.c\n"
        "+++ b/net/ipv4/r12_demo.c\n"
        "@@ -1,8 +1,11 @@\n"
        " #include <linux/io.h>\n"
        " #include <linux/module.h>\n"
        "+#include <net/inet_ecn.h>\n"
        "+#define BT10_SAFE_R12_VAL 7\n"
        " #define BT10_LOCAL_EXP_MACRO(fn) void fn(void) {} EXPORT_SYMBOL(fn)\n"
        " BT10_LOCAL_EXP_MACRO(r12_orig_exp);\n"
        " static int r12_helper(void)\n"
        " {\n"
        "-\treturn 0;\n"
        "+\tconst char *ok_url = \"https://example.org/v1.2\";\n"
        "+\treturn ok_url[0] + BT10_SAFE_R12_VAL;\n"
        " }\n",
        encoding="utf-8",
    )
    pf_pos_kb = repo / "patches/r12_pos_kb.patch"
    pf_pos_kb.write_text(
        "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
        "--- a/net/ipv4/Kconfig\n"
        "+++ b/net/ipv4/Kconfig\n"
        "@@ -5,4 +5,10 @@\n"
        " \tCDG congestion control.\n"
        " \n"
        "+config TCP_CONG_BBR3\n"
        "+\ttristate \"BBRv3 TCP\"\n"
        "+\tdefault m\n"
        "+\t---help---\n"
        "+\tBBRv3 module coexisting with BBRv1 (TCP_CONG_BBR).\n"
        "+\n"
        " config TCP_CONG_BBR\n"
        " \ttristate \"BBR TCP\"\n"
        "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
        "--- a/net/ipv4/Makefile\n"
        "+++ b/net/ipv4/Makefile\n"
        "@@ -1,3 +1,5 @@\n"
        " obj-y := tcp.o tcp_cong.o\n"
        " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
        "+# BBRv3 module mount (net/ipv4)\n"
        "+obj-$(CONFIG_TCP_CONG_BBR3) += tcp_bbr3.o\n"
        " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
        encoding="utf-8",
    )
    m_pos_r12 = build_closed_schema_manifest(
        base_manifest,
        patch_entries=[
            {
                "id": "T1-R12-POS-DEMO",
                "group": "tier1-lts",
                "patch_file": "patches/r12_pos_demo.patch",
                "patch_sha256": hashlib.sha256(pf_pos_c.read_bytes()).hexdigest(),
                "files": ["net/ipv4/r12_demo.c"],
                "enabled": True,
            },
            {
                "id": "T0-0402",
                "group": "tier0-cc",
                "patch_file": "patches/r12_pos_kb.patch",
                "patch_sha256": hashlib.sha256(pf_pos_kb.read_bytes()).hexdigest(),
                "files": ["net/ipv4/Kconfig", "net/ipv4/Makefile"],
                "enabled": True,
                "allow_kbuild_wiring": True,
            },
        ],
        tier0_entries=[bbr3_tier0_entry()],
        kpatch_tag="bt10-r12-pos",
    )
    kd_pos_r12 = run_3mode("pos_r12_all", m_pos_r12, expect_fail=False)
    assert "BT10_SAFE_R12_VAL" in (kd_pos_r12 / "net/ipv4/r12_demo.c").read_text(encoding="utf-8")
    assert "CONFIG_TCP_CONG_BBR3" in (kd_pos_r12 / "net/ipv4/Makefile").read_text(encoding="utf-8")
    assert "config TCP_CONG_BBR3" in (kd_pos_r12 / "net/ipv4/Kconfig").read_text(encoding="utf-8")

    # Real 161 patches + 2 Tier 0 .c sources in ALL THREE MODES (0/0/0 PASS)
    r_real_v = sp.run([sys.executable, str(applier_path), "--verify-manifest-only"], capture_output=True, text=True)
    assert r_real_v.returncode == 0, f"Real repo --verify-manifest-only failed: {r_real_v.stderr}"
    real_v_sum = json.loads(r_real_v.stdout)
    assert real_v_sum["status"] == "PASS" and real_v_sum["total_patches"] == 161 and real_v_sum["tier0_sources_verified"] == 2

    kprefix = "asuswrt/release/src-rt-5.04behnd.4916/kernel/linux-4.19"
    real_touched = sorted({f for p in base_manifest["patches"] for f in p["files"]} | {"Makefile"})
    tar_bytes = sp.check_output(
        ["git", "-C", str(ROOT), "archive", "--format=tar", "HEAD", "--"]
        + [f"{kprefix}/{rel}" for rel in real_touched]
    )
    import io
    import tarfile

    real_kdir = work / "r12_real_kdir_161"
    real_kdir.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tf:
        for mem in tf.getmembers():
            if not mem.isfile():
                continue
            rel = mem.name[len(kprefix) + 1 :]
            dst = real_kdir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(tf.extractfile(mem).read())

    r_real_c = sp.run([sys.executable, str(applier_path), "--kernel-dir", str(real_kdir), "--check-only"], capture_output=True, text=True)
    assert r_real_c.returncode == 0, f"Real repo --check-only failed: {r_real_c.stderr}"
    r_real_a = sp.run([sys.executable, str(applier_path), "--kernel-dir", str(real_kdir)], capture_output=True, text=True)
    assert r_real_a.returncode == 0, f"Real repo apply failed: {r_real_a.stderr}"
    real_a_sum = json.loads(r_real_a.stdout)
    assert real_a_sum["status"] == "PASS" and real_a_sum["applied_patches"] == 161 and real_a_sum["tier0_sources_copied"] == 2

    print(
        f"[PASS] 18. Stage R12-BE final static boundary closure "
        f"(Makefile zero-Tab/zero-$/zero-0ctx/tier0-dir, Kconfig boundary+<HELP>+default-n|m+whole-file block conservation, "
        f"existing asm(...) freeze+GAS strlits, #include deletion/pp-stack conservation, "
        f"full-tree 45,531 .c+.h closure {len(all_banned_r12)} synced bare words + dynamic local export macro conservation: "
        f"{r12_neg_vectors}/{r12_neg_vectors} 3-mode vectors = {r12_neg_vectors * 3}/{r12_neg_vectors * 3} runs + "
        f"2 whole-file 2-mode backstops blocked with 0 Tracebacks + {r12_pos_vectors} synthetic & real 161+2 3-mode 0/0/0 PASS)"
    )


def test_r13_kconfig_choice_bool_c_paste_macros_and_universal_gas_strlit_closure(work: Path):
    """Stage R13-BE (Suite 19): Complete zero-freedom 3-mode closure for all 3A-R13 & 3B-R13 findings:
      1. 3A P2-R13-1 & 3B P2-R13-1: net/ipv4/Kconfig tristate-only (bool banned), '#' comments never
         splitting/closing active blocks, choice..endchoice 100% verbatim freeze, and pre/post
         penetration hunk boundary lock (removing 'endchoice' and '#' as valid post-boundaries);
      2. 3A P2-R13-2: Full-tree 45,531 .c+.h token-paste (##) + #param stringification macro closure
         (FSE_CAT, FSE_FUNCTION_NAME, FSE_TYPE_NAME, XCAT, BITSFUNC*, _FUNC, __FUNC, P4_ESCR_EMASK_BIT,
         _CONST64_, __MPN, asm_inline) with 100% 3-channel sync + expanded dynamic whole-file local
         ##/#/asm/section/banned-ident macro conservation;
      3. 3A P2-R13-3, Obs-R13-1 & 3B P2-R13-2: Iterative octal/hex string escape decoding + /*...*/
         comment stripping + universal GAS .directive & macro-param (\\s/\\()/\\@) bans +
         --verify-manifest-only inline-asm string-template context lock + ASM_QUAL_OPEN __volatile/__inline
         + pp_stack-bound whole-file asm(...) conservation.
    """
    applier_path = TOOLS / "apply-bt10-kernel-patches.py"
    applier_bytes = applier_path.read_bytes()
    applier_src = applier_bytes.decode("utf-8")
    assert b"\r" not in applier_bytes, "CR (0x0d) forbidden in apply-bt10-kernel-patches.py"
    assert ".splitlines(" not in applier_src, ".splitlines( forbidden in apply-bt10-kernel-patches.py"
    assert r"\d" not in applier_src, r"\d forbidden in apply-bt10-kernel-patches.py"
    assert "else: pass" not in applier_src, "'else: pass' forbidden in apply-bt10-kernel-patches.py"
    assert "isinstance(" not in applier_src, "isinstance( forbidden in apply-bt10-kernel-patches.py"

    spec = importlib.util.spec_from_file_location("bt10_applier_r13", str(applier_path))
    applier_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(applier_mod)

    # === 19A. Direct unit checks: 45,531 .c+.h closure 3-channel sync, Kconfig tristate/choice/# conservation, asm __volatile/__inline+pp_stack, dynamic local ##/#/asm/section macros ===
    all_banned_r13 = applier_mod.ALL_BANNED_BARE_IDENT_SET
    expected_union_r13 = (
        applier_mod.BARE_SECTION_ATTR_SET
        | applier_mod.BARE_PRAGMA_SET
        | applier_mod.BARE_INLINE_ASM_SET
        | applier_mod.FORBIDDEN_HEADER_PASTE_MACROS
        | applier_mod.FORBIDDEN_SECTION_WRAPPER_MACROS
        | applier_mod.FORBIDDEN_ASM_EXPORT_WRAPPER_MACROS
        | applier_mod.FORBIDDEN_STRINGIFY_MACROS
    )
    assert all_banned_r13 == expected_union_r13 and len(all_banned_r13) >= 1700, len(all_banned_r13)

    r13_required_macros = (
        "FSE_CAT", "FSE_FUNCTION_NAME", "FSE_TYPE_NAME", "XCAT",
        "BITSFUNC", "BITSFUNC2", "BITSFUNC3", "_FUNC", "__FUNC", "FUNC",
        "P4_ESCR_EMASK_BIT", "_CONST64_", "__MPN", "COMPAT_SYSCALL_WRAPx",
        "ARMV7_EVENT_ATTR_RESOLVE", "BLOG_RULE_DECL", "STRINGX", "STRING",
        "asm_inline",
    )
    hunk_trig_re = applier_mod.HUNK_SECURITY_TRIGGER_RE
    for tok in r13_required_macros:
        assert tok in all_banned_r13, f"Missing required R13 banned ident: {tok!r}"
        assert applier_mod._hunk_needs_security_check(f"\t{tok}(x);")[0] is True, (
            f"_hunk_needs_security_check short-circuited {tok!r}"
        )
        assert hunk_trig_re.search(tok) is not None, f"HUNK_SECURITY_TRIGGER_RE missed {tok!r}"
        assert applier_mod._check_c_lexical_pp_guards(tok, is_tier0=False, check_includes=True) is not None, (
            f"_check_c_lexical_pp_guards missed {tok!r}"
        )
        if tok != "asm_inline":
            assert tok in applier_mod.FORBIDDEN_UPPERCASE_DEFINE_EXACT, (
                f"FORBIDDEN_UPPERCASE_DEFINE_EXACT missed {tok!r}"
            )

    # Kconfig _is_kc_type_line strictly tristate-only (bool banned)
    assert applier_mod._is_kc_type_line('\ttristate "BBR3 TCP"') is True
    assert applier_mod._is_kc_type_line('\tbool "BBR3 TCP"') is False
    assert applier_mod._is_kc_type_line('  bool "BBR3 TCP"') is False
    assert "endchoice" not in applier_mod.KC_TOPLEVEL_KW_SET

    # Whole-file Kconfig unit checks: choice..endchoice freeze & DEFAULT_TCP_CONG unbroken across col-0 #if/#endif
    wf_dir = work / "r13_wf_unit"
    (wf_dir / "net/ipv4").mkdir(parents=True)
    kc_real_model = (
        "config TCP_CONG_CDG\n"
        "\ttristate \"CDG TCP\"\n"
        "\tdefault n\n"
        "\t---help---\n"
        "\t  CDG congestion control.\n"
        "\n"
        "config TCP_CONG_BBR\n"
        "\ttristate \"BBR TCP\"\n"
        "\tdefault n\n"
        "\t---help---\n"
        "\t  BBR congestion control.\n"
        "\n"
        "#if defined(CONFIG_BCM_KF_MPTCP) && defined(CONFIG_BCM_MPTCP)\n"
        "config TCP_CONG_LIA\n"
        "\ttristate \"MPTCP Linked Increase\"\n"
        "\tdefault n\n"
        "#endif\n"
        "choice\n"
        "\tprompt \"Default TCP congestion control\"\n"
        "\tdefault DEFAULT_CUBIC\n"
        "\thelp\n"
        "\t  Select default TCP congestion control.\n"
        "\n"
        "\tconfig DEFAULT_BBR\n"
        "\t\tbool \"BBR\" if TCP_CONG_BBR=y\n"
        "\n"
        "#if defined(CONFIG_BCM_KF_MPTCP) && defined(CONFIG_BCM_MPTCP)\n"
        "\tconfig DEFAULT_LIA\n"
        "\t\tbool \"Lia\" if TCP_CONG_LIA=y\n"
        "\n"
        "#endif\n"
        "\tconfig DEFAULT_RENO\n"
        "\t\tbool \"Reno\"\n"
        "endchoice\n"
        "\n"
        "endif\n"
        "\n"
        "config TCP_CONG_CUBIC\n"
        "\ttristate\n"
        "\tdepends on !TCP_CONG_ADVANCED\n"
        "\tdefault y\n"
        "\n"
        "config DEFAULT_TCP_CONG\n"
        "\tstring\n"
        "\tdefault \"veno\" if DEFAULT_VENO\n"
        "#if defined(CONFIG_BCM_KF_MPTCP) && defined(CONFIG_BCM_MPTCP)\n"
        "\tdefault \"lia\" if DEFAULT_LIA\n"
        "\tdefault \"balia\" if DEFAULT_BALIA\n"
        "#endif\n"
        "\tdefault \"reno\" if DEFAULT_RENO\n"
        "\tdefault \"bbr\" if DEFAULT_BBR\n"
        "\tdefault \"cubic\"\n"
        "\n"
        "config TCP_MD5SIG\n"
        "\tbool \"TCP: MD5 Signature Option support\"\n"
    )
    kc_u = wf_dir / "net/ipv4/Kconfig"
    kc_u.write_text(kc_real_model, encoding="utf-8")
    kc_u_snap = applier_mod._snapshot_kconfig_blocks(str(wf_dir), ["net/ipv4/Kconfig"])
    # Valid top-level insertion before config TCP_CONG_BBR passes
    kc_u.write_text(
        kc_real_model.replace(
            "config TCP_CONG_BBR\n",
            "config TCP_CONG_BBR3\n\ttristate \"BBR3 TCP\"\n\tdefault n\n\t---help---\n\t  BBR3.\n\nconfig TCP_CONG_BBR\n",
        ),
        encoding="utf-8",
    )
    assert not applier_mod._verify_kconfig_conservation(str(wf_dir), ["net/ipv4/Kconfig"], kc_u_snap, {"CONFIG_TCP_CONG_BBR3"})
    # Injection inside choice..endchoice fails
    kc_u.write_text(
        kc_real_model.replace(
            "endchoice\n",
            "\nconfig TCP_CONG_BBR3\n\ttristate \"BBR3 TCP\"\n\tdefault n\nendchoice\n",
        ),
        encoding="utf-8",
    )
    c_errs = applier_mod._verify_kconfig_conservation(str(wf_dir), ["net/ipv4/Kconfig"], kc_u_snap, {"CONFIG_TCP_CONG_BBR3"})
    assert c_errs and "choice-container conservation failed" in c_errs[0], c_errs
    # Mid-block split of config DEFAULT_TCP_CONG before #endif fails
    kc_u.write_text(
        kc_real_model.replace(
            "#endif\n\tdefault \"reno\"",
            "\nconfig TCP_CONG_BBR3\n\ttristate \"BBR3 TCP\"\n\tdefault n\n#endif\n\tdefault \"reno\"",
        ),
        encoding="utf-8",
    )
    d_errs = applier_mod._verify_kconfig_conservation(str(wf_dir), ["net/ipv4/Kconfig"], kc_u_snap, {"CONFIG_TCP_CONG_BBR3"})
    assert d_errs and "existing top-level block altered or split" in d_errs[0], d_errs

    # Direct unit checks for __volatile / __inline / asm_inline + pp_stack binding & expanded dynamic local macros
    wf_c_r13 = wf_dir / "net/ipv4/wf_r13.c"
    wf_c_r13_orig = (
        "#define BT10_DYN_CAT(a, b) a ## b\n"
        "#define BT10_DYN_CAT2(a, b) BT10_DYN_CAT(a, b)\n"
        "#define BT10_DYN_STR(x) #x\n"
        "#define BT10_DYN_ASM(s) __asm__ __volatile (s)\n"
        "#define BT10_DYN_SEC(n) __section(n)\n"
        "#ifdef BT10_OBS_FLAG\n"
        "void r13_vol_asm(void)\n{\n\t__asm__ __volatile (\n\t\"nop\\n\"\n\t);\n}\n"
        "void r13_inl_asm(void)\n{\n\t__asm__ __inline (\n\t\"nop\\n\"\n\t);\n}\n"
        "void r13_asminl(void)\n{\n\tasm_inline (\n\t\"nop\\n\"\n\t);\n}\n"
        "#endif\n"
    )
    wf_c_r13.write_text(wf_c_r13_orig, encoding="utf-8")
    asms_found = applier_mod._extract_asm_statements(wf_c_r13_orig)
    assert len(asms_found) == 4, f"Expected 4 asm statements (1 macro + 3 funcs), got {len(asms_found)}"
    snap_r13 = applier_mod._snapshot_whole_file_export_counts(str(wf_dir), ["net/ipv4/wf_r13.c"])
    assert not applier_mod._verify_whole_file_export_conservation(str(wf_dir), ["net/ipv4/wf_r13.c"], snap_r13)
    # Obs-R13-1: flip #ifdef BT10_OBS_FLAG -> #ifndef BT10_OBS_FLAG
    wf_c_r13.write_text(wf_c_r13_orig.replace("#ifdef BT10_OBS_FLAG", "#ifndef BT10_OBS_FLAG"), encoding="utf-8")
    obs_errs = applier_mod._verify_whole_file_export_conservation(str(wf_dir), ["net/ipv4/wf_r13.c"], snap_r13)
    assert obs_errs and "inline asm statement conservation failed" in obs_errs[0], obs_errs
    # Dynamic unknown ##, 2-hop ##, #, asm, section local macro call additions all fail
    for call_ln in (
        "int v1 = BT10_DYN_CAT(x, y);\n",
        "int v2 = BT10_DYN_CAT2(x, y);\n",
        "const char *s1 = BT10_DYN_STR(foo);\n",
        "void f1(void) { BT10_DYN_ASM(\"nop\"); }\n",
        "int v3 BT10_DYN_SEC(\".data\");\n",
    ):
        wf_c_r13.write_text(wf_c_r13_orig + call_ln, encoding="utf-8")
        dm_errs = applier_mod._verify_whole_file_export_conservation(str(wf_dir), ["net/ipv4/wf_r13.c"], snap_r13)
        assert dm_errs and "local EXPORT_SYMBOL generator macro conservation failed" in dm_errs[0], dm_errs

    # === 19B. Isolated 3-mode harness covering every 3A-R13 & 3B-R13 real PoC and sub-variant ===
    base_manifest = json.loads((TOOLS / "bt10-kernel-patches.json").read_text(encoding="utf-8"))
    repo = work / "r13_repo"
    (repo / "patches").mkdir(parents=True)
    (repo / "src").mkdir(parents=True)

    clean_t0 = repo / "src/tier0_r13_clean.c"
    clean_t0.write_text("/* clean r13 tier0 */\nstatic int r13_clean(void) { return 0; }\n", encoding="utf-8")
    clean_t0_sha = hashlib.sha256(clean_t0.read_bytes()).hexdigest()

    bbr3_t0 = repo / "src/r13_pos_tcp_bbr3.c"
    bbr3_t0.write_text(
        "#include <linux/module.h>\n#define BBR_VERSION 3\n"
        "static const char *bbr3_note(void) { return \"BBRv3.0 ready\\n\"; }\n"
        "static int bbr3_r13_ok(void) { return bbr3_note()[0] + BBR_VERSION; }\n"
        "MODULE_VERSION(__stringify(BBR_VERSION));\n",
        encoding="utf-8",
    )
    bbr3_t0_sha = hashlib.sha256(bbr3_t0.read_bytes()).hexdigest()

    makefile_orig = (
        "# SPDX-License-Identifier: GPL-2.0\n"
        "VERSION = 4\nPATCHLEVEL = 19\nSUBLEVEL = 294\nEXTRAVERSION =\n"
    )
    ipv4_mk_orig = (
        "obj-y := tcp.o tcp_cong.o\n"
        "obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
        "obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n"
    )
    fse_orig = (
        "#define FSE_CAT(X, Y) X##Y\n"
        "#define FSE_FUNCTION_NAME(X, Y) FSE_CAT(X, Y)\n"
        "#define FSE_TYPE_NAME(X, Y) FSE_CAT(X, Y)\n"
        "static int fse_dummy(void)\n"
        "{\n"
        "\treturn 0;\n"
        "}\n"
    )
    sti_hdmi_orig = (
        "#define XCAT(prefix, x, suffix) prefix ## x ## suffix\n"
        "static int sti_dummy(void)\n"
        "{\n"
        "\treturn 0;\n"
        "}\n"
    )
    setup_arm_orig = (
        "/* arch/arm/kernel/setup.c:567 style multiline __asm__ */\n"
        "void cpu_init(void)\n"
        "{\n"
        "\t__asm__ (\n"
        "\t\"msr\tcpsr_c, %1\\n\\t\"\n"
        "\t\"add\tr14, %0, %2\\n\\t\"\n"
        "\t\"mov\tsp, r14\\n\\t\"\n"
        "\t\"msr\tcpsr_c, %3\\n\\t\"\n"
        "\t\"add\tr14, %0, %4\\n\\t\"\n"
        "\t\"mov\tsp, r14\\n\\t\"\n"
        "\t:\n"
        "\t: \"r\" (0),\n"
        "\t  \"I\" (1),\n"
        "\t  \"I\" (2)\n"
        "\t: \"r14\");\n"
        "}\n"
    )
    vol_inl_asm_orig = (
        "#ifdef BT10_OBS_GUARD\n"
        "static int obs_pad(void)\n"
        "{\n"
        "\treturn 1;\n"
        "}\n"
        "void r13_arch_vol(void)\n"
        "{\n"
        "\t__asm__ __volatile (\n"
        "\t\"mov r0, r0\\n\"\n"
        "\t\"nop\\n\"\n"
        "\t:\n"
        "\t: \"r\" (0),\n"
        "\t  \"I\" (1),\n"
        "\t  \"I\" (2)\n"
        "\t: \"memory\");\n"
        "}\n"
        "void r13_arch_inl(void)\n"
        "{\n"
        "\t__asm__ __inline (\n"
        "\t\"mov r0, r0\\n\"\n"
        "\t\"nop\\n\"\n"
        "\t: : \"r\" (0));\n"
        "}\n"
        "#endif\n"
    )
    dyn_local_orig = (
        "#define BT10_DYN_JOIN(a, b) a ## b\n"
        "#define BT10_DYN_JOIN2(a, b) BT10_DYN_JOIN(a, b)\n"
        "#define BT10_DYN_ASM_W(s) __asm__(s)\n"
        "#define BT10_DYN_SEC_W(n) __section(n)\n"
        "#define BT10_DYN_STR_W(x) #x\n"
        "static int dyn_fn(void)\n"
        "{\n"
        "\tint v = 0;\n"
        "\treturn v;\n"
        "}\n"
        "\n"
        "int dyn_fn2(void)\n"
        "{\n"
        "\tint w = dyn_fn();\n"
        "\treturn w;\n"
        "}\n"
    )

    base_p = repo / "patches/r13_base.patch"
    base_p.write_text(
        "diff --git a/net/ipv4/r13_dyn.c b/net/ipv4/r13_dyn.c\n"
        "--- a/net/ipv4/r13_dyn.c\n"
        "+++ b/net/ipv4/r13_dyn.c\n"
        "@@ -6,5 +6,5 @@\n"
        " static int dyn_fn(void)\n"
        " {\n"
        "-\tint v = 0;\n"
        "+\tint v = 1;\n"
        " \treturn v;\n"
        " }\n",
        encoding="utf-8",
    )
    base_p_sha = hashlib.sha256(base_p.read_bytes()).hexdigest()

    def base_patch_entry() -> dict:
        return {
            "id": "T1-R13-BASE",
            "group": "tier1-lts",
            "patch_file": "patches/r13_base.patch",
            "patch_sha256": base_p_sha,
            "files": ["net/ipv4/r13_dyn.c"],
            "enabled": True,
        }

    def base_tier0_entry() -> dict:
        return {
            "id": "T0-R13-CLEAN",
            "name": "tier0_r13_clean",
            "source_file": "src/tier0_r13_clean.c",
            "dest_relpath": "net/ipv4/tier0_r13_clean.c",
            "module_ko": "kernel/net/ipv4/tier0_r13_clean.ko",
            "kconfig": "CONFIG_TCP_CONG_R13_CLEAN",
            "sha256": clean_t0_sha,
        }

    def bbr3_tier0_entry() -> dict:
        return {
            "id": "T0-0301",
            "name": "tcp_bbr3",
            "source_file": "src/r13_pos_tcp_bbr3.c",
            "dest_relpath": "net/ipv4/tcp_bbr3.c",
            "module_ko": "kernel/net/ipv4/tcp_bbr3.ko",
            "kconfig": "CONFIG_TCP_CONG_BBR3",
            "sha256": bbr3_t0_sha,
        }

    kdir_seq = 0

    def make_kdir(tag: str) -> Path:
        nonlocal kdir_seq
        kdir_seq += 1
        kd = work / f"r13_kdir_{kdir_seq:03d}_{tag}"
        for sub in ("net/ipv4", "lib/zstd", "drivers/gpu/drm/sti", "arch/arm/kernel"):
            (kd / sub).mkdir(parents=True, exist_ok=True)
        (kd / "Makefile").write_text(makefile_orig, encoding="utf-8")
        (kd / "net/ipv4/Makefile").write_text(ipv4_mk_orig, encoding="utf-8")
        (kd / "net/ipv4/Kconfig").write_text(kc_real_model, encoding="utf-8")
        (kd / "lib/zstd/fse_compress.c").write_text(fse_orig, encoding="utf-8")
        (kd / "lib/zstd/fse_decompress.c").write_text(fse_orig, encoding="utf-8")
        (kd / "drivers/gpu/drm/sti/sti_hdmi.c").write_text(sti_hdmi_orig, encoding="utf-8")
        (kd / "arch/arm/kernel/setup.c").write_text(setup_arm_orig, encoding="utf-8")
        (kd / "net/ipv4/r13_vol_asm.c").write_text(vol_inl_asm_orig, encoding="utf-8")
        (kd / "net/ipv4/r13_dyn.c").write_text(dyn_local_orig, encoding="utf-8")
        return kd

    def assert_kdir_clean(kd: Path):
        for rel, orig in (
            ("Makefile", makefile_orig),
            ("net/ipv4/Makefile", ipv4_mk_orig),
            ("net/ipv4/Kconfig", kc_real_model),
            ("lib/zstd/fse_compress.c", fse_orig),
            ("lib/zstd/fse_decompress.c", fse_orig),
            ("drivers/gpu/drm/sti/sti_hdmi.c", sti_hdmi_orig),
            ("arch/arm/kernel/setup.c", setup_arm_orig),
            ("net/ipv4/r13_vol_asm.c", vol_inl_asm_orig),
            ("net/ipv4/r13_dyn.c", dyn_local_orig),
        ):
            assert (kd / rel).read_text(encoding="utf-8") == orig, f"Target polluted on reject: {rel}"
        assert not (kd / "net/ipv4/tier0_r13_clean.c").exists(), "tier0 dest leaked on reject"
        assert not (kd / "net/ipv4/tcp_bbr3.c").exists(), "tcp_bbr3.c leaked on reject"

    def assert_controlled_reject(proc, label: str, mode: str, err_sub: str = ""):
        assert proc.returncode == 1, f"[{label}:{mode}] expected rc=1, got {proc.returncode}\nstderr={proc.stderr}"
        assert "Traceback" not in proc.stderr and "Traceback" not in proc.stdout, (
            f"[{label}:{mode}] uncaught Traceback:\n{proc.stderr}"
        )
        if err_sub:
            assert err_sub in proc.stderr, f"[{label}:{mode}] expected {err_sub!r} in stderr:\n{proc.stderr}"

    r13_neg_3mode = 0
    r13_neg_2mode_wf = 0
    r13_pos_3mode = 0

    def run_3mode(label: str, m_dict: dict, expect_fail: bool = True, err_sub: str = ""):
        nonlocal r13_neg_3mode, r13_pos_3mode
        mpath = repo / f"manifest_r13_{label}.json"
        mpath.write_text(json.dumps(m_dict), encoding="utf-8")
        r_v = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--manifest", str(mpath), "--verify-manifest-only"],
            capture_output=True, text=True,
        )
        kd = make_kdir(label)
        r_c = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--kernel-dir", str(kd), "--manifest", str(mpath), "--check-only"],
            capture_output=True, text=True,
        )
        r_a = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--kernel-dir", str(kd), "--manifest", str(mpath)],
            capture_output=True, text=True,
        )
        if expect_fail:
            assert_controlled_reject(r_v, label, "verify-manifest-only", err_sub)
            assert_controlled_reject(r_c, label, "check-only", err_sub)
            assert_controlled_reject(r_a, label, "apply", err_sub)
            assert_kdir_clean(kd)
            r13_neg_3mode += 1
        else:
            for mode, pr in (("verify", r_v), ("check-only", r_c), ("apply", r_a)):
                assert pr.returncode == 0, f"[{label}:{mode}] expected PASS, got rc={pr.returncode}: {pr.stderr}"
            r13_pos_3mode += 1
        return kd

    def run_2mode_wf(label: str, m_dict: dict, err_sub: str):
        nonlocal r13_neg_2mode_wf
        mpath = repo / f"manifest_r13_wf_{label}.json"
        mpath.write_text(json.dumps(m_dict), encoding="utf-8")
        kd = make_kdir(label)
        r_c = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--kernel-dir", str(kd), "--manifest", str(mpath), "--check-only"],
            capture_output=True, text=True,
        )
        r_a = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--kernel-dir", str(kd), "--manifest", str(mpath)],
            capture_output=True, text=True,
        )
        assert_controlled_reject(r_c, label, "check-only", err_sub)
        assert_controlled_reject(r_a, label, "apply", err_sub)
        assert_kdir_clean(kd)
        r13_neg_2mode_wf += 1

    # === 19B. Kconfig 3A P2-R13-1 & 3B P2-R13-1 (all 1/1/1) ===
    kc_r13_vectors = [
        (
            "kc_bool_default_m",
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -5,4 +5,10 @@\n"
            " \t  CDG congestion control.\n"
            " \n"
            "+config TCP_CONG_BBR3\n"
            "+\tbool \"BBR3 TCP\"\n"
            "+\tdefault m\n"
            "+\thelp\n"
            "+\t  BBR3 congestion control.\n"
            "+\n"
            " config TCP_CONG_BBR\n"
            " \ttristate \"BBR TCP\"\n",
            "kconfig-line-not-in-closed-whitelist",
        ),
        (
            "kc_bool_default_n",
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -5,4 +5,10 @@\n"
            " \t  CDG congestion control.\n"
            " \n"
            "+config TCP_CONG_BBR3\n"
            "+\tbool \"BBR3 TCP\"\n"
            "+\tdefault n\n"
            "+\thelp\n"
            "+\t  BBR3 congestion control.\n"
            "+\n"
            " config TCP_CONG_BBR\n"
            " \ttristate \"BBR TCP\"\n",
            "kconfig-line-not-in-closed-whitelist",
        ),
        (
            "kc_choice_endchoice_blank_bool_help",
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -32,3 +32,10 @@\n"
            " \tconfig DEFAULT_RENO\n"
            " \t\tbool \"Reno\"\n"
            "+\n"
            "+config TCP_CONG_BBR3\n"
            "+\tbool \"BBR3\"\n"
            "+\tdefault m\n"
            "+\thelp\n"
            "+\t  injected into choice\n"
            "+\n"
            " endchoice\n",
            "kconfig-",
        ),
        (
            "kc_choice_endchoice_blank_tristate_help",
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -32,3 +32,10 @@\n"
            " \tconfig DEFAULT_RENO\n"
            " \t\tbool \"Reno\"\n"
            "+\n"
            "+config TCP_CONG_BBR3\n"
            "+\ttristate \"BBR3\"\n"
            "+\tdefault m\n"
            "+\thelp\n"
            "+\t  injected into choice\n"
            "+\n"
            " endchoice\n",
            "kconfig-post-boundary-non-toplevel-context-forbidden",
        ),
        (
            "kc_choice_endchoice_tristate_nohelp",
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -32,3 +32,7 @@\n"
            " \tconfig DEFAULT_RENO\n"
            " \t\tbool \"Reno\"\n"
            "+\n"
            "+config TCP_CONG_BBR3\n"
            "+\ttristate \"BBR3\"\n"
            "+\tdefault m\n"
            " endchoice\n",
            "kconfig-post-boundary-non-toplevel-context-forbidden",
        ),
        (
            "kc_choice_hashif_blank_tristate_help",
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -24,6 +24,13 @@\n"
            " \tconfig DEFAULT_BBR\n"
            " \t\tbool \"BBR\" if TCP_CONG_BBR=y\n"
            " \n"
            "+\n"
            "+config TCP_CONG_BBR3\n"
            "+\ttristate \"BBR3\"\n"
            "+\tdefault m\n"
            "+\thelp\n"
            "+\t  injected before choice #if\n"
            "+\n"
            " #if defined(CONFIG_BCM_KF_MPTCP) && defined(CONFIG_BCM_MPTCP)\n"
            " \tconfig DEFAULT_LIA\n"
            " \t\tbool \"Lia\" if TCP_CONG_LIA=y\n",
            "kconfig-post-boundary-indented-context-forbidden",
        ),
        (
            "kc_choice_hashif_bool_nohelp",
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -24,6 +24,10 @@\n"
            " \tconfig DEFAULT_BBR\n"
            " \t\tbool \"BBR\" if TCP_CONG_BBR=y\n"
            " \n"
            "+config TCP_CONG_BBR3\n"
            "+\tbool \"BBR3\"\n"
            "+\tdefault m\n"
            "+\n"
            " #if defined(CONFIG_BCM_KF_MPTCP) && defined(CONFIG_BCM_MPTCP)\n"
            " \tconfig DEFAULT_LIA\n"
            " \t\tbool \"Lia\" if TCP_CONG_LIA=y\n",
            "kconfig-",
        ),
        (
            "kc_default_tcp_cong_split_hashif_blank_nohelp",
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -43,6 +43,10 @@\n"
            " config DEFAULT_TCP_CONG\n"
            " \tstring\n"
            " \tdefault \"veno\" if DEFAULT_VENO\n"
            "+\n"
            "+config TCP_CONG_BBR3\n"
            "+\ttristate \"BBR3 TCP\"\n"
            "+\tdefault n\n"
            " #if defined(CONFIG_BCM_KF_MPTCP) && defined(CONFIG_BCM_MPTCP)\n"
            " \tdefault \"lia\" if DEFAULT_LIA\n"
            " \tdefault \"balia\" if DEFAULT_BALIA\n",
            "kconfig-post-boundary-indented-context-forbidden",
        ),
        (
            "kc_default_tcp_cong_split_hashif_with_help",
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -43,6 +43,12 @@\n"
            " config DEFAULT_TCP_CONG\n"
            " \tstring\n"
            " \tdefault \"veno\" if DEFAULT_VENO\n"
            "+\n"
            "+config TCP_CONG_BBR3\n"
            "+\ttristate \"BBR3 TCP\"\n"
            "+\tdefault n\n"
            "+\thelp\n"
            "+\t  split before #if\n"
            "+\n"
            " #if defined(CONFIG_BCM_KF_MPTCP) && defined(CONFIG_BCM_MPTCP)\n"
            " \tdefault \"lia\" if DEFAULT_LIA\n"
            " \tdefault \"balia\" if DEFAULT_BALIA\n",
            "kconfig-post-boundary-indented-context-forbidden",
        ),
        (
            "kc_default_tcp_cong_split_hashendif_blank_nohelp",
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -47,5 +47,9 @@\n"
            " \tdefault \"lia\" if DEFAULT_LIA\n"
            " \tdefault \"balia\" if DEFAULT_BALIA\n"
            "+\n"
            "+config TCP_CONG_BBR3\n"
            "+\ttristate \"BBR3 TCP\"\n"
            "+\tdefault m\n"
            " #endif\n"
            " \tdefault \"reno\" if DEFAULT_RENO\n"
            " \tdefault \"bbr\" if DEFAULT_BBR\n",
            "kconfig-post-boundary-indented-context-forbidden",
        ),
        (
            "kc_default_tcp_cong_split_hashendif_with_help",
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -47,5 +47,12 @@\n"
            " \tdefault \"lia\" if DEFAULT_LIA\n"
            " \tdefault \"balia\" if DEFAULT_BALIA\n"
            "+\n"
            "+config TCP_CONG_BBR3\n"
            "+\ttristate \"BBR3 TCP\"\n"
            "+\tdefault m\n"
            "+\thelp\n"
            "+\t  split before #endif\n"
            "+\n"
            " #endif\n"
            " \tdefault \"reno\" if DEFAULT_RENO\n"
            " \tdefault \"bbr\" if DEFAULT_BBR\n",
            "kconfig-post-boundary-indented-context-forbidden",
        ),
        (
            "kc_post_only_hash_comment_no_toplevel",
            "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
            "--- a/net/ipv4/Kconfig\n"
            "+++ b/net/ipv4/Kconfig\n"
            "@@ -11,3 +11,9 @@\n"
            " \t  BBR congestion control.\n"
            " \n"
            "+config TCP_CONG_BBR3\n"
            "+\ttristate \"BBR3 TCP\"\n"
            "+\tdefault n\n"
            "+\thelp\n"
            "+\t  trailing ctx stops at #if.\n"
            "+\n"
            " #if defined(CONFIG_BCM_KF_MPTCP) && defined(CONFIG_BCM_MPTCP)\n",
            "kconfig-post-boundary-missing-toplevel-keyword",
        ),
    ]

    for tag, ptxt, err_s in kc_r13_vectors:
        pf = repo / f"patches/r13_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        m_kc = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[
                {
                    "id": "T0-0402",
                    "group": "tier0-cc",
                    "patch_file": f"patches/r13_{tag}.patch",
                    "patch_sha256": hashlib.sha256(pf.read_bytes()).hexdigest(),
                    "files": ["net/ipv4/Kconfig"],
                    "enabled": True,
                    "allow_kbuild_wiring": True,
                }
            ],
            tier0_entries=[bbr3_tier0_entry()],
            kpatch_tag="bt10-r13-test",
        )
        run_3mode(tag, m_kc, expect_fail=True, err_sub=err_s)

    # === 19C. .c local token-paste macros (3A P2-R13-2) + dynamic unknown local ##/#/asm/section conservation ===
    c_paste_file_vectors = [
        (
            "zstd_fse_compress_cat", "lib/zstd/fse_compress.c",
            "diff --git a/lib/zstd/fse_compress.c b/lib/zstd/fse_compress.c\n"
            "--- a/lib/zstd/fse_compress.c\n"
            "+++ b/lib/zstd/fse_compress.c\n"
            "@@ -4,4 +4,6 @@\n"
            " static int fse_dummy(void)\n"
            " {\n"
            "+\tFSE_FUNCTION_NAME(FSE_CAT(EXP, ORT_), FSE_CAT(SYM, BOL))(fse_dummy);\n"
            "+\tFSE_TYPE_NAME(EXP, ORT_SYMBOL)(fse_dummy);\n"
            " \treturn 0;\n"
            " }\n",
            "header-paste-macro",
        ),
        (
            "zstd_fse_decompress_cat", "lib/zstd/fse_decompress.c",
            "diff --git a/lib/zstd/fse_decompress.c b/lib/zstd/fse_decompress.c\n"
            "--- a/lib/zstd/fse_decompress.c\n"
            "+++ b/lib/zstd/fse_decompress.c\n"
            "@@ -4,4 +4,5 @@\n"
            " static int fse_dummy(void)\n"
            " {\n"
            "+\tFSE_FUNCTION_NAME(FSE_CAT(EXP, ORT_), FSE_CAT(SYM, BOL))(fse_dummy);\n"
            " \treturn 0;\n"
            " }\n",
            "header-paste-macro",
        ),
        (
            "sti_hdmi_xcat", "drivers/gpu/drm/sti/sti_hdmi.c",
            "diff --git a/drivers/gpu/drm/sti/sti_hdmi.c b/drivers/gpu/drm/sti/sti_hdmi.c\n"
            "--- a/drivers/gpu/drm/sti/sti_hdmi.c\n"
            "+++ b/drivers/gpu/drm/sti/sti_hdmi.c\n"
            "@@ -2,4 +2,5 @@\n"
            " static int sti_dummy(void)\n"
            " {\n"
            "+\tXCAT(EX, PORT_SY, MBOL)(sti_dummy);\n"
            " \treturn 0;\n"
            " }\n",
            "header-paste-macro",
        ),
    ]
    for tag, rel, ptxt, err_s in c_paste_file_vectors:
        pf = repo / f"patches/r13_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        m_cp = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[
                {
                    "id": f"T1-R13-{tag}",
                    "group": "tier1-lts",
                    "patch_file": f"patches/r13_{tag}.patch",
                    "patch_sha256": hashlib.sha256(pf.read_bytes()).hexdigest(),
                    "files": [rel],
                    "enabled": True,
                }
            ],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r13-test",
        )
        run_3mode(tag, m_cp, expect_fail=True, err_sub=err_s)

    # Dual-carrier (.patch + tier0_sources[]) 3-mode vectors: .c paste macros, asm_inline, iterative escapes, /*x*/.directive, universal GAS
    def make_patch_for_dyn(tag: str, added_lines: list[str]) -> dict:
        n_new = 5 + len(added_lines)
        ptxt = (
            "diff --git a/net/ipv4/r13_dyn.c b/net/ipv4/r13_dyn.c\n"
            "--- a/net/ipv4/r13_dyn.c\n"
            "+++ b/net/ipv4/r13_dyn.c\n"
            f"@@ -12,5 +12,{n_new} @@\n"
            " int dyn_fn2(void)\n"
            " {\n"
            " \tint w = dyn_fn();\n"
            + "".join(f"+{ln}\n" for ln in added_lines)
            + " \treturn w;\n"
            " }\n"
        )
        pf = repo / f"patches/r13_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        return {
            "id": f"T1-R13-{tag}",
            "group": "tier1-lts",
            "patch_file": f"patches/r13_{tag}.patch",
            "patch_sha256": hashlib.sha256(pf.read_bytes()).hexdigest(),
            "files": ["net/ipv4/r13_dyn.c"],
            "enabled": True,
        }

    dual_r13_vectors = [
        # 3A P2-R13-2: .c/.h paste macros & asm_inline (zero quotes, zero #)
        ("paste_fse_cat", ["\tFSE_CAT(EXP, ORT_SYMBOL);"]),
        ("paste_fse_fn", ["\tFSE_FUNCTION_NAME(A, B);"]),
        ("paste_fse_type", ["\tFSE_TYPE_NAME(A, B);"]),
        ("paste_xcat", ["\tXCAT(EX, PORT_SY, MBOL);"]),
        ("paste_bitsfunc", ["\tBITSFUNC(foo);"]),
        ("paste_bitsfunc2", ["\tBITSFUNC2(a, b, c);"]),
        ("paste_bitsfunc3", ["\tBITSFUNC3(a, b, c);"]),
        ("paste_ufunc", ["\t_FUNC(a, b);"]),
        ("paste_uufunc", ["\t__FUNC(a, b);"]),
        ("paste_p4_escr", ["\tP4_ESCR_EMASK_BIT(, asm);"]),
        ("paste_mpn", ["\t__MPN(asm__);"]),
        ("paste_const64", ["\t_CONST64_(EXPORT_SYMBO);"]),
        ("inline_asm_inline", ["\tasm_inline (\"nop\");"]),
        # 3A P2-R13-3: /*x*/.directive comment prefix + GAS macro param \s/\@ + complete Binutils directives + Rule A universal
        (
            "gas_3a_full_poc",
            ['\tconst char *s = "/*x*/.altmacro\\n/*x*/.macro mk s\\n/*x*/.section __ksym\\\\s,\\"a\\"\\n/*x*/.endm\\nmk tab_gpl\\n";'],
        ),
        ("gas_cmt_altmacro", ['\tconst char *s = "/*x*/.altmacro";']),
        ("gas_cmt_macro", ['\tconst char *s = "/*x*/.macro m s";']),
        ("gas_cmt_section_param", ['\tconst char *s = "/*x*/.section __ksym\\\\s,\\"a\\"";']),
        ("gas_param_bs_s_only", ['\tconst char *s = "__ksym\\\\s";']),
        ("gas_param_bs_at", ['\tconst char *s = "lbl\\\\@:";']),
        ("gas_data_4byte_hidden_inc", ['\tconst char *s = ".data\\n.4byte 0\\n.hidden foo\\n.include \\"/etc/hostname\\"\\n";']),
        ("gas_single_sect", ['\tconst char *s = ".sect foo";']),
        ("gas_single_string8", ['\tconst char *s = ".string8 abc";']),
        ("gas_single_text", ['\tconst char *s = ".text";']),
        ("gas_single_reloc", ['\tconst char *s = ".reloc 0, 0";']),
        ("gas_single_purgem", ['\tconst char *s = ".purgem m";']),
        ("gas_single_cfi", ['\tconst char *s = ".cfi_startproc";']),
        ("gas_single_eabi_attr", ['\tconst char *s = ".eabi_attribute 1, 2";']),
        ("gas_rule_a_universal", ['\tconst char *s = "nop\\n.future_unknown_gas_dir 42\\n";']),
        # 3B P2-R13-2: double/triple-escaped octal & hex + /*x*/ inside string literal
        ("str_double_octal_ksymtab", ['\tconst char *s = "___k\\\\163ymtab+foo";']),
        ("str_triple_octal_ksymtab", ['\tconst char *s = "___k\\\\\\\\163ymtab+foo";']),
        ("str_double_hex_ksymtab", ['\tconst char *s = "___k\\\\x73ymtab+foo";']),
        ("str_block_cmt_ksymtab", ['\tconst char *s = "___k/*x*/symtab+foo";']),
    ]

    for tag, lines in dual_r13_vectors:
        src_body = "/* r13 dual payload */\nstatic int r13_d(void) { return 0; }\n" + "\n".join(lines) + "\n"
        sf = repo / f"src/r13_t0_{tag}.c"
        sf.write_text(src_body, encoding="utf-8")
        m_t0 = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[base_patch_entry()],
            tier0_entries=[
                {
                    "id": f"T0-R13-{tag}",
                    "name": f"r13_t0_{tag}",
                    "source_file": f"src/r13_t0_{tag}.c",
                    "dest_relpath": f"net/ipv4/r13_t0_{tag}.c",
                    "module_ko": f"kernel/net/ipv4/r13_t0_{tag}.ko",
                    "kconfig": f"CONFIG_TCP_CONG_R13_{tag.upper()}",
                    "sha256": hashlib.sha256(sf.read_bytes()).hexdigest(),
                }
            ],
            kpatch_tag="bt10-r13-test",
        )
        run_3mode(f"t0_{tag}", m_t0, expect_fail=True)

        m_p = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[make_patch_for_dyn(f"p_{tag}", lines)],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r13-test",
        )
        run_3mode(f"p_{tag}", m_p, expect_fail=True)

    # Dual-hunk fast-path non-short-circuit tests for FSE_CAT, XCAT, and asm_inline
    for dtag, dline in (
        ("dh_fse_cat", "+\tFSE_CAT(A, B);"),
        ("dh_xcat", "+\tXCAT(A, B, C);"),
        ("dh_asm_inline", "+\tasm_inline (\"nop\");"),
    ):
        pf_dh = repo / f"patches/r13_{dtag}.patch"
        pf_dh.write_text(
            "diff --git a/net/ipv4/r13_dyn.c b/net/ipv4/r13_dyn.c\n"
            "--- a/net/ipv4/r13_dyn.c\n"
            "+++ b/net/ipv4/r13_dyn.c\n"
            "@@ -6,5 +6,5 @@\n"
            " static int dyn_fn(void)\n"
            " {\n"
            "-\tint v = 0;\n"
            "+\tint v = 1;\n"
            " \treturn v;\n"
            " }\n"
            "@@ -12,5 +12,6 @@\n"
            " int dyn_fn2(void)\n"
            " {\n"
            " \tint w = dyn_fn();\n"
            f"{dline}\n"
            " \treturn w;\n"
            " }\n",
            encoding="utf-8",
        )
        m_dh = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[
                {
                    "id": f"T1-R13-{dtag}",
                    "group": "tier1-lts",
                    "patch_file": f"patches/r13_{dtag}.patch",
                    "patch_sha256": hashlib.sha256(pf_dh.read_bytes()).hexdigest(),
                    "files": ["net/ipv4/r13_dyn.c"],
                    "enabled": True,
                }
            ],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r13-test",
        )
        run_3mode(dtag, m_dh, expect_fail=True)

    # === 19D. 3B P2-R13-2 setup.c:567 exact PoC (1/1/1!), __asm__ __volatile/__inline, Obs-R13-1 & dynamic local macros ===
    structural_r13_3mode = [
        # 3B P2-R13-2 exact PoC: __asm__ header outside hunk + .sect "___k\\163ymtab+..." + .4byte + .string8 + .text -> ALL 3 MODES 1/1/1!
        (
            "arm_setup_567_sect_octal", "arch/arm/kernel/setup.c",
            "diff --git a/arch/arm/kernel/setup.c b/arch/arm/kernel/setup.c\n"
            "--- a/arch/arm/kernel/setup.c\n"
            "+++ b/arch/arm/kernel/setup.c\n"
            "@@ -6,5 +6,11 @@\n"
            " \t\"add\\tr14, %0, %2\\n\\t\"\n"
            " \t\"mov\\tsp, r14\\n\\t\"\n"
            "+\t\".sect \\\"___k\\\\163ymtab+__cpu_logical_map\\\", \\\"a\\\"\\n\\t\"\n"
            "+\t\".4byte __cpu_logical_map\\n\\t\"\n"
            "+\t\".4byte 1f\\n\\t\"\n"
            "+\t\".sect \\\"__k\\\\163ymtab_strings\\\", \\\"a\\\"\\n\\t\"\n"
            "+\t\"1: .string8 \\\"__cpu_logical_map\\\"\\n\\t\"\n"
            "+\t\".text\\n\\t\"\n"
            " \t\"msr\\tcpsr_c, %3\\n\\t\"\n"
            " \t\"add\\tr14, %0, %4\\n\\t\"\n",
            "gas-directive-in-strlit",
        ),
        # Cross-line __asm__ header outside hunk with plain "nop\n\t" (zero GAS directives) -> ALL 3 MODES 1/1/1!
        (
            "arm_setup_567_plain_nop", "arch/arm/kernel/setup.c",
            "diff --git a/arch/arm/kernel/setup.c b/arch/arm/kernel/setup.c\n"
            "--- a/arch/arm/kernel/setup.c\n"
            "+++ b/arch/arm/kernel/setup.c\n"
            "@@ -6,5 +6,6 @@\n"
            " \t\"add\\tr14, %0, %2\\n\\t\"\n"
            " \t\"mov\\tsp, r14\\n\\t\"\n"
            "+\t\"nop\\n\\t\"\n"
            " \t\"msr\\tcpsr_c, %3\\n\\t\"\n"
            " \t\"add\\tr14, %0, %4\\n\\t\"\n",
            "inline asm string-template context forbidden",
        ),
        # 3A P2-R13-3: multiline __asm__ __volatile(...) edit with header in leading context -> 1/1/1!
        (
            "asm_volatile_no_trail_edit", "net/ipv4/r13_vol_asm.c",
            "diff --git a/net/ipv4/r13_vol_asm.c b/net/ipv4/r13_vol_asm.c\n"
            "--- a/net/ipv4/r13_vol_asm.c\n"
            "+++ b/net/ipv4/r13_vol_asm.c\n"
            "@@ -7,5 +7,6 @@\n"
            " {\n"
            " \t__asm__ __volatile (\n"
            " \t\"mov r0, r0\\n\"\n"
            "+\t\"nop\\n\"\n"
            " \t\"nop\\n\"\n"
            " \t:\n",
            "edits inside existing inline asm(...) statement forbidden",
        ),
        # 3A P2-R13-3: multiline __asm__ __inline(...) edit with header in leading context -> 1/1/1!
        (
            "asm_inline_no_trail_edit", "net/ipv4/r13_vol_asm.c",
            "diff --git a/net/ipv4/r13_vol_asm.c b/net/ipv4/r13_vol_asm.c\n"
            "--- a/net/ipv4/r13_vol_asm.c\n"
            "+++ b/net/ipv4/r13_vol_asm.c\n"
            "@@ -18,5 +18,6 @@\n"
            " {\n"
            " \t__asm__ __inline (\n"
            " \t\"mov r0, r0\\n\"\n"
            "+\t\"nop\\n\"\n"
            " \t\"nop\\n\"\n"
            " \t: : \"r\" (0));\n",
            "edits inside existing inline asm(...) statement forbidden",
        ),
    ]

    for tag, rel, ptxt, err_s in structural_r13_3mode:
        pf = repo / f"patches/r13_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        m_st = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[
                {
                    "id": f"T1-R13-{tag}",
                    "group": "tier1-lts",
                    "patch_file": f"patches/r13_{tag}.patch",
                    "patch_sha256": hashlib.sha256(pf.read_bytes()).hexdigest(),
                    "files": [rel],
                    "enabled": True,
                }
            ],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r13-test",
        )
        run_3mode(tag, m_st, expect_fail=True, err_sub=err_s)

    # Whole-file 2-mode backstop tests:
    # (1) __asm__ __volatile operand edit outside hunk header
    # (2) Obs-R13-1 distant #ifdef -> #ifndef flipping guard around untouched asm(...)
    # (3) Dynamic unknown local ## / 2-hop ## / # / asm / section macro calls
    wf_r13_vectors = [
        (
            "asm_vol_operand_wf", "net/ipv4/r13_vol_asm.c",
            "diff --git a/net/ipv4/r13_vol_asm.c b/net/ipv4/r13_vol_asm.c\n"
            "--- a/net/ipv4/r13_vol_asm.c\n"
            "+++ b/net/ipv4/r13_vol_asm.c\n"
            "@@ -11,5 +11,5 @@\n"
            " \t:\n"
            " \t: \"r\" (0),\n"
            "-\t  \"I\" (1),\n"
            "+\t  \"I\" (7),\n"
            " \t  \"I\" (2)\n"
            " \t: \"memory\");\n",
            "inline asm statement conservation failed",
        ),
        (
            "obs_r13_1_distant_ifdef_flip", "net/ipv4/r13_vol_asm.c",
            "diff --git a/net/ipv4/r13_vol_asm.c b/net/ipv4/r13_vol_asm.c\n"
            "--- a/net/ipv4/r13_vol_asm.c\n"
            "+++ b/net/ipv4/r13_vol_asm.c\n"
            "@@ -1,4 +1,4 @@\n"
            " \n"
            "diff --git",  # placeholder replaced below
            "inline asm statement conservation failed",
        ),
        (
            "dyn_local_paste_wf", "net/ipv4/r13_dyn.c",
            "diff --git a/net/ipv4/r13_dyn.c b/net/ipv4/r13_dyn.c\n"
            "--- a/net/ipv4/r13_dyn.c\n"
            "+++ b/net/ipv4/r13_dyn.c\n"
            "@@ -12,5 +12,6 @@\n"
            " int dyn_fn2(void)\n"
            " {\n"
            " \tint w = dyn_fn();\n"
            "+\tBT10_DYN_JOIN2(a, b);\n"
            " \treturn w;\n"
            " }\n",
            "local EXPORT_SYMBOL generator macro conservation failed",
        ),
        (
            "dyn_local_asm_wf", "net/ipv4/r13_dyn.c",
            "diff --git a/net/ipv4/r13_dyn.c b/net/ipv4/r13_dyn.c\n"
            "--- a/net/ipv4/r13_dyn.c\n"
            "+++ b/net/ipv4/r13_dyn.c\n"
            "@@ -12,5 +12,6 @@\n"
            " int dyn_fn2(void)\n"
            " {\n"
            " \tint w = dyn_fn();\n"
            "+\tBT10_DYN_ASM_W(\"nop\");\n"
            " \treturn w;\n"
            " }\n",
            "local EXPORT_SYMBOL generator macro conservation failed",
        ),
        (
            "dyn_local_sec_wf", "net/ipv4/r13_dyn.c",
            "diff --git a/net/ipv4/r13_dyn.c b/net/ipv4/r13_dyn.c\n"
            "--- a/net/ipv4/r13_dyn.c\n"
            "+++ b/net/ipv4/r13_dyn.c\n"
            "@@ -12,5 +12,6 @@\n"
            " int dyn_fn2(void)\n"
            " {\n"
            " \tint w = dyn_fn();\n"
            "+\tBT10_DYN_SEC_W(\"custom_sec\");\n"
            " \treturn w;\n"
            " }\n",
            "local EXPORT_SYMBOL generator macro conservation failed",
        ),
        (
            "dyn_local_str_wf", "net/ipv4/r13_dyn.c",
            "diff --git a/net/ipv4/r13_dyn.c b/net/ipv4/r13_dyn.c\n"
            "--- a/net/ipv4/r13_dyn.c\n"
            "+++ b/net/ipv4/r13_dyn.c\n"
            "@@ -12,5 +12,6 @@\n"
            " int dyn_fn2(void)\n"
            " {\n"
            " \tint w = dyn_fn();\n"
            "+\tconst char *s = BT10_DYN_STR_W(foo);\n"
            " \treturn w;\n"
            " }\n",
            "local EXPORT_SYMBOL generator macro conservation failed",
        ),
    ]
    # Add leading comment line to r13_vol_asm.c via Obs-R13-1 patch (needs non-zero leading context)
    obs_vol_src = "/* header */\n" + vol_inl_asm_orig
    wf_r13_vectors[1] = (
        "obs_r13_1_distant_ifdef_flip",
        "net/ipv4/r13_vol_asm.c",
        "diff --git a/net/ipv4/r13_vol_asm.c b/net/ipv4/r13_vol_asm.c\n"
        "--- a/net/ipv4/r13_vol_asm.c\n"
        "+++ b/net/ipv4/r13_vol_asm.c\n"
        "@@ -1,4 +1,4 @@\n"
        " /* header */\n"
        "-#ifdef BT10_OBS_GUARD\n"
        "+#ifndef BT10_OBS_GUARD\n"
        " static int obs_pad(void)\n"
        " {\n",
        "inline asm statement conservation failed",
    )

    for tag, rel, ptxt, err_s in wf_r13_vectors:
        pf = repo / f"patches/r13_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        m_wf = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[
                {
                    "id": f"T1-R13-{tag}",
                    "group": "tier1-lts",
                    "patch_file": f"patches/r13_{tag}.patch",
                    "patch_sha256": hashlib.sha256(pf.read_bytes()).hexdigest(),
                    "files": [rel],
                    "enabled": True,
                }
            ],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r13-test",
        )
        if tag == "obs_r13_1_distant_ifdef_flip":
            mpath = repo / f"manifest_r13_wf_{tag}.json"
            mpath.write_text(json.dumps(m_wf), encoding="utf-8")
            kd = make_kdir(tag)
            (kd / "net/ipv4/r13_vol_asm.c").write_text(obs_vol_src, encoding="utf-8")
            r_c = sp.run(
                [sys.executable, str(applier_path), "--repo-root", str(repo), "--kernel-dir", str(kd), "--manifest", str(mpath), "--check-only"],
                capture_output=True, text=True,
            )
            r_a = sp.run(
                [sys.executable, str(applier_path), "--repo-root", str(repo), "--kernel-dir", str(kd), "--manifest", str(mpath)],
                capture_output=True, text=True,
            )
            assert_controlled_reject(r_c, tag, "check-only", err_s)
            assert_controlled_reject(r_a, tag, "apply", err_s)
            assert (kd / "net/ipv4/r13_vol_asm.c").read_text(encoding="utf-8") == obs_vol_src
            r13_neg_2mode_wf += 1
        else:
            run_2mode_wf(tag, m_wf, err_s)

    # === 19E. Positive anchors: legal synthetic patch + real 161 patches + 2 Tier 0 .c (0/0/0 PASS) ===
    pf_pos_r13 = repo / "patches/r13_pos_all.patch"
    pf_pos_r13.write_text(
        "diff --git a/net/ipv4/r13_dyn.c b/net/ipv4/r13_dyn.c\n"
        "--- a/net/ipv4/r13_dyn.c\n"
        "+++ b/net/ipv4/r13_dyn.c\n"
        "@@ -6,5 +6,6 @@\n"
        " static int dyn_fn(void)\n"
        " {\n"
        "-\tint v = 0;\n"
        "+\tconst char *msg = \"BT10 v1.2.3 ok\\n\";\n"
        "+\tint v = msg[0];\n"
        " \treturn v;\n"
        " }\n"
        "diff --git a/net/ipv4/Kconfig b/net/ipv4/Kconfig\n"
        "--- a/net/ipv4/Kconfig\n"
        "+++ b/net/ipv4/Kconfig\n"
        "@@ -5,4 +5,10 @@\n"
        " \t  CDG congestion control.\n"
        " \n"
        "+config TCP_CONG_BBR3\n"
        "+\ttristate \"BBRv3 TCP\"\n"
        "+\tdefault m\n"
        "+\t---help---\n"
        "+\t  BBRv3 module outside choice and DEFAULT_TCP_CONG.\n"
        "+\n"
        " config TCP_CONG_BBR\n"
        " \ttristate \"BBR TCP\"\n"
        "diff --git a/net/ipv4/Makefile b/net/ipv4/Makefile\n"
        "--- a/net/ipv4/Makefile\n"
        "+++ b/net/ipv4/Makefile\n"
        "@@ -1,3 +1,4 @@\n"
        " obj-y := tcp.o tcp_cong.o\n"
        " obj-$(CONFIG_TCP_CONG_BBR) += tcp_bbr.o\n"
        "+obj-$(CONFIG_TCP_CONG_BBR3) += tcp_bbr3.o\n"
        " obj-$(CONFIG_TCP_CONG_CUBIC) += tcp_cubic.o\n",
        encoding="utf-8",
    )
    m_pos_r13 = build_closed_schema_manifest(
        base_manifest,
        patch_entries=[
            {
                "id": "T0-0402",
                "group": "tier0-cc",
                "patch_file": "patches/r13_pos_all.patch",
                "patch_sha256": hashlib.sha256(pf_pos_r13.read_bytes()).hexdigest(),
                "files": ["net/ipv4/r13_dyn.c", "net/ipv4/Kconfig", "net/ipv4/Makefile"],
                "enabled": True,
                "allow_kbuild_wiring": True,
            }
        ],
        tier0_entries=[bbr3_tier0_entry()],
        kpatch_tag="bt10-r13-pos",
    )
    kd_pos = run_3mode("pos_r13_all", m_pos_r13, expect_fail=False)
    assert "config TCP_CONG_BBR3" in (kd_pos / "net/ipv4/Kconfig").read_text(encoding="utf-8")
    assert "CONFIG_TCP_CONG_BBR3" in (kd_pos / "net/ipv4/Makefile").read_text(encoding="utf-8")
    assert "BT10 v1.2.3 ok" in (kd_pos / "net/ipv4/r13_dyn.c").read_text(encoding="utf-8")

    # Real 161 patches + 2 Tier 0 .c sources in ALL THREE MODES (0/0/0 PASS)
    r_real_v = sp.run([sys.executable, str(applier_path), "--verify-manifest-only"], capture_output=True, text=True)
    assert r_real_v.returncode == 0, f"Real repo --verify-manifest-only failed: {r_real_v.stderr}"
    real_v_sum = json.loads(r_real_v.stdout)
    assert real_v_sum["status"] == "PASS" and real_v_sum["total_patches"] == 161 and real_v_sum["tier0_sources_verified"] == 2

    kprefix = "asuswrt/release/src-rt-5.04behnd.4916/kernel/linux-4.19"
    real_touched = sorted({f for p in base_manifest["patches"] for f in p["files"]} | {"Makefile"})
    tar_bytes = sp.check_output(
        ["git", "-C", str(ROOT), "archive", "--format=tar", "HEAD", "--"]
        + [f"{kprefix}/{rel}" for rel in real_touched]
    )
    import io
    import tarfile

    real_kdir = work / "r13_real_kdir_161"
    real_kdir.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tf:
        for mem in tf.getmembers():
            if not mem.isfile():
                continue
            rel = mem.name[len(kprefix) + 1 :]
            dst = real_kdir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(tf.extractfile(mem).read())

    r_real_c = sp.run([sys.executable, str(applier_path), "--kernel-dir", str(real_kdir), "--check-only"], capture_output=True, text=True)
    assert r_real_c.returncode == 0, f"Real repo --check-only failed: {r_real_c.stderr}"
    r_real_a = sp.run([sys.executable, str(applier_path), "--kernel-dir", str(real_kdir)], capture_output=True, text=True)
    assert r_real_a.returncode == 0, f"Real repo apply failed: {r_real_a.stderr}"
    real_a_sum = json.loads(r_real_a.stdout)
    assert real_a_sum["status"] == "PASS" and real_a_sum["applied_patches"] == 161 and real_a_sum["tier0_sources_copied"] == 2

    print(
        f"[PASS] 19. Stage R13-BE final zero-freedom static boundary closure "
        f"(Kconfig tristate-only+choice..endchoice freeze+#-penetrating boundaries, "
        f"full-tree 45,531 .c+.h ##/# closure {len(all_banned_r13)} synced bare words + dynamic ##/#/asm/section conservation, "
        f"iterative octal/hex+/*...*/+universal GAS+asm-template lock+__volatile/__inline+pp_stack asm: "
        f"{r13_neg_3mode}/{r13_neg_3mode} 3-mode vectors = {r13_neg_3mode * 3}/{r13_neg_3mode * 3} runs + "
        f"{r13_neg_2mode_wf}/{r13_neg_2mode_wf} whole-file 2-mode backstops blocked with 0 Tracebacks + "
        f"{r13_pos_3mode} synthetic & real 161+2 3-mode 0/0/0 PASS)"
    )


def test_r14_multihop_header_paste_and_section_percpu_initcall_fixed_point_closure(work: Path):
    """Stage R14-BE (Suite 20): Full-tree 1..inf hop macro call-graph fixed-point closure (delta == 0):
      1. 3A P2-R14-1: _compiletime_assert (EXPORT_SYMBOL_GPL & __asm__ dual payloads) x dual carriers x 3 modes = 12/12;
      2. 3A P2-R14-2: all 20 .h wrappers (8 omap_*_initcall + 10 DEFINE_PER_CPU/SRCU/rwsem/torture +
         board_staging + FBTFT_REGISTER_DRIVER) x dual carriers x 3 modes;
      3. Coupled 4-channel (a/b/c/d) fixed-point closure representatives x dual carriers x 3 modes +
         dual-hunk fast-path non-short-circuit checks;
      4. Exhaustive 5-channel 100% synchronization & fast-path non-short-circuit assertions across ALL 2,206
         banned bare identifiers + 0 conflicts with real 161+2;
      5. Positive anchors: compiletime_assert(1, "ok") / BUILD_BUG_ON(0) + real 161+2 3-mode 0/0/0 PASS.
    """
    applier_path = TOOLS / "apply-bt10-kernel-patches.py"
    applier_bytes = applier_path.read_bytes()
    applier_src = applier_bytes.decode("utf-8")
    assert b"\r" not in applier_bytes, "CR (0x0d) forbidden in apply-bt10-kernel-patches.py"
    assert ".splitlines(" not in applier_src, ".splitlines( forbidden in apply-bt10-kernel-patches.py"
    assert r"\d" not in applier_src, r"\d forbidden in apply-bt10-kernel-patches.py"
    assert "else: pass" not in applier_src, "'else: pass' forbidden in apply-bt10-kernel-patches.py"
    assert "isinstance(" not in applier_src, "isinstance( forbidden in apply-bt10-kernel-patches.py"

    spec = importlib.util.spec_from_file_location("bt10_applier_r14", str(applier_path))
    applier_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(applier_mod)

    # === 20A. Exhaustive 5-channel sync, fast-path non-short-circuit, and zero-conflict assertions ===
    all_banned_r14 = applier_mod.ALL_BANNED_BARE_IDENT_SET
    expected_union_r14 = (
        applier_mod.BARE_SECTION_ATTR_SET
        | applier_mod.BARE_PRAGMA_SET
        | applier_mod.BARE_INLINE_ASM_SET
        | applier_mod.FORBIDDEN_HEADER_PASTE_MACROS
        | applier_mod.FORBIDDEN_SECTION_WRAPPER_MACROS
        | applier_mod.FORBIDDEN_ASM_EXPORT_WRAPPER_MACROS
        | applier_mod.FORBIDDEN_STRINGIFY_MACROS
    )
    assert all_banned_r14 == expected_union_r14 and len(all_banned_r14) == 2206, len(all_banned_r14)

    p2_r14_1_macro = "_compiletime_assert"
    p2_r14_2_macros = (
        # 8 omap_*_initcall (arch/arm/mach-omap2/soc.h:491-498)
        "omap_early_initcall", "omap_core_initcall", "omap_postcore_initcall",
        "omap_arch_initcall", "omap_subsys_initcall", "omap_device_initcall",
        "omap_late_initcall", "omap_late_initcall_sync",
        # 10 DEFINE_PER_CPU 1/2-hop wrappers
        "_SRCU_NOTIFIER_HEAD", "SRCU_NOTIFIER_HEAD", "SRCU_NOTIFIER_HEAD_STATIC",
        "__DEFINE_SRCU", "DEFINE_SRCU", "DEFINE_STATIC_SRCU",
        "DEFINE_STATIC_PERCPU_RWSEM", "DEFINE_EARLY_PER_CPU",
        "DEFINE_EARLY_PER_CPU_READ_MOSTLY", "DEFINE_TORTURE_RANDOM_PERCPU",
        # 2 driver section registration wrappers
        "board_staging", "FBTFT_REGISTER_DRIVER",
    )
    assert p2_r14_1_macro in applier_mod.FORBIDDEN_HEADER_PASTE_MACROS
    for tok in p2_r14_2_macros:
        assert tok in applier_mod.FORBIDDEN_SECTION_WRAPPER_MACROS, f"Missing P2-R14-2 macro: {tok!r}"

    # Verify closed safe prefix wrappers remain allowed (no false positive on compiletime_assert / BUILD_BUG_ON)
    assert "compiletime_assert" not in all_banned_r14
    assert "BUILD_BUG_ON" not in all_banned_r14

    # 5-channel synchronization on ALL 2,206 bare banned identifiers (0 missing, 0 drift)
    hunk_trig_re = applier_mod.HUNK_SECURITY_TRIGGER_RE
    macro_define_union = (
        applier_mod.FORBIDDEN_HEADER_PASTE_MACROS
        | applier_mod.FORBIDDEN_SECTION_WRAPPER_MACROS
        | applier_mod.FORBIDDEN_ASM_EXPORT_WRAPPER_MACROS
        | applier_mod.FORBIDDEN_STRINGIFY_MACROS
    )
    for tok in sorted(all_banned_r14):
        assert applier_mod._hunk_needs_security_check(f"\t{tok}(x);")[0] is True, (
            f"_hunk_needs_security_check short-circuited {tok!r}"
        )
        assert hunk_trig_re.search(tok) is not None, f"HUNK_SECURITY_TRIGGER_RE missed {tok!r}"
        assert applier_mod._find_banned_bare_ident([tok]) is not None, (
            f"_find_banned_bare_ident missed {tok!r}"
        )
        if tok in macro_define_union:
            assert tok in applier_mod.FORBIDDEN_UPPERCASE_DEFINE_EXACT, (
                f"FORBIDDEN_UPPERCASE_DEFINE_EXACT missed {tok!r}"
            )

    # Zero conflict with ALL 161 real patches (+/-/ctx lines) + 2 Tier 0 .c sources (except special-cased __stringify)
    base_manifest = json.loads((TOOLS / "bt10-kernel-patches.json").read_text(encoding="utf-8"))
    ident_re = re.compile(r"[A-Za-z_][A-Za-z0-9_]*", re.ASCII)
    real_hunk_t0_idents = set()
    for p in base_manifest["patches"]:
        ptxt = (ROOT / p["patch_file"]).read_text(encoding="utf-8", errors="replace")
        in_diff = False
        for ln in ptxt.split("\n"):
            if ln.startswith("diff --git "):
                in_diff = True
            if in_diff and ln and ln[0] in ("+", "-", " ") and not ln.startswith("+++ ") and not ln.startswith("--- "):
                real_hunk_t0_idents.update(ident_re.findall(ln[1:]))
    for s in base_manifest["tier0_sources"]:
        real_hunk_t0_idents.update(ident_re.findall((ROOT / s["source_file"]).read_text(encoding="utf-8", errors="replace")))
    real_conflicts = sorted((all_banned_r14 - {"__stringify"}) & real_hunk_t0_idents)
    assert not real_conflicts, f"Unexpected conflicts with real 161+2: {real_conflicts}"

    # === 20B-20E. Isolated dual-carrier (.patch + tier0_sources[]) 3-mode harness ===
    repo = work / "r14_repo"
    (repo / "patches").mkdir(parents=True)
    (repo / "src").mkdir(parents=True)

    clean_t0 = repo / "src/tier0_r14_clean.c"
    clean_t0.write_text("/* clean r14 tier0 */\nstatic int r14_clean(void) { return 0; }\n", encoding="utf-8")
    clean_t0_sha = hashlib.sha256(clean_t0.read_bytes()).hexdigest()

    makefile_orig = (
        "# SPDX-License-Identifier: GPL-2.0\n"
        "VERSION = 4\nPATCHLEVEL = 19\nSUBLEVEL = 294\nEXTRAVERSION =\n"
    )
    cubic_orig = (
        "/* synthetic net/ipv4/tcp_cubic.c */\n"
        "static int cubic_helper(void)\n"
        "{\n"
        "\tint v = 0;\n"
        "\treturn v;\n"
        "}\n"
        "\n"
        "int cubic_entry(void)\n"
        "{\n"
        "\tint w = cubic_helper();\n"
        "\treturn w;\n"
        "}\n"
    )
    omap_clock_orig = (
        "/* synthetic arch/arm/mach-omap2/clock.c */\n"
        "static int omap_clk_helper(void)\n"
        "{\n"
        "\treturn 0;\n"
        "}\n"
    )

    base_p = repo / "patches/r14_base.patch"
    base_p.write_text(
        "diff --git a/net/ipv4/tcp_cubic.c b/net/ipv4/tcp_cubic.c\n"
        "--- a/net/ipv4/tcp_cubic.c\n"
        "+++ b/net/ipv4/tcp_cubic.c\n"
        "@@ -2,5 +2,5 @@\n"
        " static int cubic_helper(void)\n"
        " {\n"
        "-\tint v = 0;\n"
        "+\tint v = 1;\n"
        " \treturn v;\n"
        " }\n",
        encoding="utf-8",
    )
    base_p_sha = hashlib.sha256(base_p.read_bytes()).hexdigest()

    def base_patch_entry() -> dict:
        return {
            "id": "T1-R14-BASE",
            "group": "tier1-lts",
            "patch_file": "patches/r14_base.patch",
            "patch_sha256": base_p_sha,
            "files": ["net/ipv4/tcp_cubic.c"],
            "enabled": True,
        }

    def base_tier0_entry() -> dict:
        return {
            "id": "T0-R14-CLEAN",
            "name": "tier0_r14_clean",
            "source_file": "src/tier0_r14_clean.c",
            "dest_relpath": "net/ipv4/tier0_r14_clean.c",
            "module_ko": "kernel/net/ipv4/tier0_r14_clean.ko",
            "kconfig": "CONFIG_TCP_CONG_R14_CLEAN",
            "sha256": clean_t0_sha,
        }

    kdir_seq = 0

    def make_kdir(tag: str) -> Path:
        nonlocal kdir_seq
        kdir_seq += 1
        kd = work / f"r14_kdir_{kdir_seq:03d}_{tag}"
        (kd / "net/ipv4").mkdir(parents=True, exist_ok=True)
        (kd / "arch/arm/mach-omap2").mkdir(parents=True, exist_ok=True)
        (kd / "Makefile").write_text(makefile_orig, encoding="utf-8")
        (kd / "net/ipv4/tcp_cubic.c").write_text(cubic_orig, encoding="utf-8")
        (kd / "arch/arm/mach-omap2/clock.c").write_text(omap_clock_orig, encoding="utf-8")
        return kd

    def assert_kdir_clean(kd: Path):
        assert (kd / "Makefile").read_text(encoding="utf-8") == makefile_orig
        assert (kd / "net/ipv4/tcp_cubic.c").read_text(encoding="utf-8") == cubic_orig
        assert (kd / "arch/arm/mach-omap2/clock.c").read_text(encoding="utf-8") == omap_clock_orig
        assert not (kd / "net/ipv4/tier0_r14_clean.c").exists()

    def assert_controlled_reject(proc, label: str, mode: str, err_sub: str = ""):
        assert proc.returncode == 1, f"[{label}:{mode}] expected rc=1, got {proc.returncode}\nstderr={proc.stderr}"
        assert "Traceback" not in proc.stderr and "Traceback" not in proc.stdout, (
            f"[{label}:{mode}] uncaught Traceback:\n{proc.stderr}"
        )
        if err_sub:
            assert err_sub in proc.stderr, f"[{label}:{mode}] expected {err_sub!r} in stderr:\n{proc.stderr}"

    r14_neg_3mode = 0
    r14_pos_3mode = 0

    def run_3mode(label: str, m_dict: dict, expect_fail: bool = True, err_sub: str = ""):
        nonlocal r14_neg_3mode, r14_pos_3mode
        mpath = repo / f"manifest_r14_{label}.json"
        mpath.write_text(json.dumps(m_dict), encoding="utf-8")
        r_v = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--manifest", str(mpath), "--verify-manifest-only"],
            capture_output=True, text=True,
        )
        kd = make_kdir(label)
        r_c = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--kernel-dir", str(kd), "--manifest", str(mpath), "--check-only"],
            capture_output=True, text=True,
        )
        r_a = sp.run(
            [sys.executable, str(applier_path), "--repo-root", str(repo), "--kernel-dir", str(kd), "--manifest", str(mpath)],
            capture_output=True, text=True,
        )
        if expect_fail:
            assert_controlled_reject(r_v, label, "verify-manifest-only", err_sub)
            assert_controlled_reject(r_c, label, "check-only", err_sub)
            assert_controlled_reject(r_a, label, "apply", err_sub)
            assert_kdir_clean(kd)
            r14_neg_3mode += 1
        else:
            for mode, pr in (("verify", r_v), ("check-only", r_c), ("apply", r_a)):
                assert pr.returncode == 0, f"[{label}:{mode}] expected PASS, got rc={pr.returncode}: {pr.stderr}"
            r14_pos_3mode += 1
        return kd

    def run_dual_carrier_reject(tag: str, code_line: str, err_sub: str, target_rel: str = "net/ipv4/tcp_cubic.c"):
        # Carrier 1: .patch
        if target_rel == "arch/arm/mach-omap2/clock.c":
            ptxt = (
                "diff --git a/arch/arm/mach-omap2/clock.c b/arch/arm/mach-omap2/clock.c\n"
                "--- a/arch/arm/mach-omap2/clock.c\n"
                "+++ b/arch/arm/mach-omap2/clock.c\n"
                "@@ -2,4 +2,5 @@\n"
                " static int omap_clk_helper(void)\n"
                " {\n"
                f"+{code_line}\n"
                " \treturn 0;\n"
                " }\n"
            )
        else:
            ptxt = (
                "diff --git a/net/ipv4/tcp_cubic.c b/net/ipv4/tcp_cubic.c\n"
                "--- a/net/ipv4/tcp_cubic.c\n"
                "+++ b/net/ipv4/tcp_cubic.c\n"
                "@@ -8,5 +8,6 @@\n"
                " int cubic_entry(void)\n"
                " {\n"
                " \tint w = cubic_helper();\n"
                f"+{code_line}\n"
                " \treturn w;\n"
                " }\n"
            )
        pf = repo / f"patches/r14_{tag}.patch"
        pf.write_text(ptxt, encoding="utf-8")
        m_p = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[
                {
                    "id": f"T1-R14-{tag}",
                    "group": "tier1-lts",
                    "patch_file": f"patches/r14_{tag}.patch",
                    "patch_sha256": hashlib.sha256(pf.read_bytes()).hexdigest(),
                    "files": [target_rel],
                    "enabled": True,
                }
            ],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r14-test",
        )
        run_3mode(f"p_{tag}", m_p, expect_fail=True, err_sub=err_sub)

        # Carrier 2: tier0_sources[] standalone C file
        t0_src = (
            "#include <linux/module.h>\n"
            "static int r14_t0_fn(void)\n{\n"
            f"{code_line}\n"
            "\treturn 0;\n}\n"
        )
        sf = repo / f"src/r14_t0_{tag}.c"
        sf.write_text(t0_src, encoding="utf-8")
        m_t0 = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[base_patch_entry()],
            tier0_entries=[
                {
                    "id": f"T0-R14-{tag}",
                    "name": f"r14_t0_{tag}",
                    "source_file": f"src/r14_t0_{tag}.c",
                    "dest_relpath": f"net/ipv4/r14_t0_{tag}.c",
                    "module_ko": f"kernel/net/ipv4/r14_t0_{tag}.ko",
                    "kconfig": f"CONFIG_TCP_CONG_R14_{tag.upper()}",
                    "sha256": hashlib.sha256(sf.read_bytes()).hexdigest(),
                }
            ],
            kpatch_tag="bt10-r14-test",
        )
        run_3mode(f"t0_{tag}", m_t0, expect_fail=True, err_sub=err_sub)

    # === 20B. P2-R14-1: _compiletime_assert EXPORT_SYMBOL_GPL + __asm__ dual payloads x dual carriers x 3 modes = 12/12 ===
    run_dual_carrier_reject(
        "p2_r14_1_export_gpl",
        '\t_compiletime_assert(1, "ok", f1(); { EXP, ORT_SYMBOL_GPL(bt10_smuggled_export); } extern void f2);',
        "header-paste-macro:_compiletime_assert",
    )
    run_dual_carrier_reject(
        "p2_r14_1_asm_synth",
        '\t_compiletime_assert(1, "ok", f1(); { __a, sm__("nop"); } extern void f2);',
        "header-paste-macro:_compiletime_assert",
    )

    # === 20C. P2-R14-2: ALL 20 .h section/initcall/percpu/driver wrappers x dual carriers x 3 modes ===
    for idx, tok in enumerate(p2_r14_2_macros):
        t_rel = "arch/arm/mach-omap2/clock.c" if tok.startswith("omap_") else "net/ipv4/tcp_cubic.c"
        run_dual_carrier_reject(
            f"p2_r14_2_{idx:02d}_{tok.lower()}",
            f"\t{tok}(bt10_r14_hook);",
            f"section-wrapper-macro:{tok}",
            target_rel=t_rel,
        )

    # === 20D. Coupled 4-channel (a/b1/b2+_Pragma/c/d) fixed-point closure representative macros x dual carriers x 3 modes ===
    fp_rep_vectors = [
        # Channel (a) object-like macro aliases
        ("fp_a_bmap_deferred", "\tDEFINE_BMAP_DEFERRED_EVENT(bt10_ev);", "section-wrapper-macro:DEFINE_BMAP_DEFERRED_EVENT"),
        ("fp_a_sym_func_start", "\tSYM_FUNC_START(bt10_fn);", "asm-export-wrapper-macro:SYM_FUNC_START"),
        ("fp_a_put_user_nocheck_8", "\t__put_user_nocheck_8(x, ptr);", "asm-export-wrapper-macro:__put_user_nocheck_8"),
        # Channel (b1) 1..inf hop token-paste closure
        ("fp_b1_app2", "\t__app__(EXP, ORT_SYMBOL);", "header-paste-macro:__app__"),
        ("fp_b1_app1", "\t__app(EXP, ORT_SYMBOL);", "header-paste-macro:__app"),
        ("fp_b1_configfs_attr", "\tCONFIGFS_ATTR(EXP, ORT_SYMBOL);", "header-paste-macro:CONFIGFS_ATTR"),
        ("fp_b1_fsg_mod_params", "\t__FSG_MODULE_PARAMETERS(p, q);", "header-paste-macro:__FSG_MODULE_PARAMETERS"),
        ("fp_b1_cpumf_event_ptr", "\tCPUMF_EVENT_PTR(bt10_ev);", "header-paste-macro:CPUMF_EVENT_PTR"),
        ("fp_b1_ddc_clk_regs", "\tddc_clk_regs(0);", "header-paste-macro:ddc_clk_regs"),
        ("fp_b1_nodemask_scratch", "\tNODEMASK_SCRATCH(bt10_nm);", "header-paste-macro:NODEMASK_SCRATCH"),
        # Channel (b2) 1..inf hop stringify & _Pragma (__diag*) closure
        ("fp_b2_diag", "\t__diag(push);", "stringify-macro:__diag"),
        ("fp_b2_diag_gcc", "\t__diag_GCC(8, ignore, bt10);", "stringify-macro:__diag_GCC"),
        ("fp_b2_diag_gcc8", "\t__diag_GCC_8(push);", "stringify-macro:__diag_GCC_8"),
        ("fp_b2_diag_ignore", "\t__diag_ignore(GCC, 8, bt10, ok);", "stringify-macro:__diag_ignore"),
        ("fp_b2_unwind_hint", "\tUNWIND_HINT(0, 0, 0, 0);", "stringify-macro:UNWIND_HINT"),
        ("fp_b2_altinstr_cb", "\tALTINSTR_ENTRY_CB(0, bt10_cb);", "stringify-macro:ALTINSTR_ENTRY_CB"),
        ("fp_b2_m68k_fixup", "\tm68k_fixup(0, bt10_sym);", "stringify-macro:m68k_fixup"),
        # Channel (c) 1..inf hop section/initcall/percpu/param/modinfo/trace closure
        ("fp_c_build_salt", "\tBUILD_SALT;", "section-wrapper-macro:BUILD_SALT"),
        ("fp_c_clk_of_declare", "\tCLK_OF_DECLARE(bt10, bt10_c, bt10_fn);", "section-wrapper-macro:CLK_OF_DECLARE"),
        ("fp_c_clocksource_of", "\tCLOCKSOURCE_OF_DECLARE(bt10, bt10_c, bt10_fn);", "section-wrapper-macro:CLOCKSOURCE_OF_DECLARE"),
        ("fp_c_irqchip_declare", "\tIRQCHIP_DECLARE(bt10, bt10_c, bt10_fn);", "section-wrapper-macro:IRQCHIP_DECLARE"),
        ("fp_c_earlycon_declare", "\tEARLYCON_DECLARE(bt10, bt10_fn);", "section-wrapper-macro:EARLYCON_DECLARE"),
        ("fp_c_reservedmem_of", "\tRESERVEDMEM_OF_DECLARE(bt10, bt10_c, bt10_fn);", "section-wrapper-macro:RESERVEDMEM_OF_DECLARE"),
        ("fp_c_builtin_fw", "\tDECLARE_BUILTIN_FIRMWARE(bt10, bt10_blob);", "section-wrapper-macro:DECLARE_BUILTIN_FIRMWARE"),
        ("fp_c_mod_phy_drv", "\tmodule_phy_driver(bt10_drv);", "section-wrapper-macro:module_phy_driver"),
        ("fp_c_mod_usb_ser_drv", "\tmodule_usb_serial_driver(bt10_d, bt10_id);", "section-wrapper-macro:module_usb_serial_driver"),
        ("fp_c_early_param", "\tearly_param(bt10_p, bt10_fn);", "section-wrapper-macro:early_param"),
        ("fp_c_core_param", "\tcore_param(bt10_p, bt10_v, int, 0444);", "section-wrapper-macro:core_param"),
        ("fp_c_mod_alias_netdev", "\tMODULE_ALIAS_NETDEV(bt10_dev);", "section-wrapper-macro:MODULE_ALIAS_NETDEV"),
        ("fp_c_ftrace_packed", "\tFTRACE_ENTRY_PACKED(bt10, bt10_t, 0, 0, 0);", "section-wrapper-macro:FTRACE_ENTRY_PACKED"),
        # Channel (d) 1..inf hop parameterized inline-asm template closure
        ("fp_d_block", "\tBLOCK(0);", "asm-export-wrapper-macro:BLOCK"),
        ("fp_d_ia64_ldf8", "\tia64_ldf8(0, ptr);", "asm-export-wrapper-macro:ia64_ldf8"),
    ]
    for tag, code_ln, err_s in fp_rep_vectors:
        run_dual_carrier_reject(tag, code_ln, err_s)

    # Dual-hunk fast-path non-short-circuit tests (hunk 1 benign, hunk 2 bare call with zero quotes & zero '#')
    for dh_tag, dh_ln, dh_err in (
        ("dh_compiletime_assert", "+\t_compiletime_assert(1, m, A, B);", "header-paste-macro:_compiletime_assert"),
        ("dh_omap_device_initcall", "+\tomap_device_initcall(bt10_hook);", "section-wrapper-macro:omap_device_initcall"),
        ("dh_define_srcu", "+\tDEFINE_SRCU(bt10_srcu);", "section-wrapper-macro:DEFINE_SRCU"),
        ("dh_diag_gcc8", "+\t__diag_GCC_8(push);", "stringify-macro:__diag_GCC_8"),
        ("dh_clocksource_of", "+\tCLOCKSOURCE_OF_DECLARE(a, b, c);", "section-wrapper-macro:CLOCKSOURCE_OF_DECLARE"),
    ):
        pf_dh = repo / f"patches/r14_{dh_tag}.patch"
        pf_dh.write_text(
            "diff --git a/net/ipv4/tcp_cubic.c b/net/ipv4/tcp_cubic.c\n"
            "--- a/net/ipv4/tcp_cubic.c\n"
            "+++ b/net/ipv4/tcp_cubic.c\n"
            "@@ -2,5 +2,5 @@\n"
            " static int cubic_helper(void)\n"
            " {\n"
            "-\tint v = 0;\n"
            "+\tint v = 1;\n"
            " \treturn v;\n"
            " }\n"
            "@@ -8,5 +8,6 @@\n"
            " int cubic_entry(void)\n"
            " {\n"
            " \tint w = cubic_helper();\n"
            f"{dh_ln}\n"
            " \treturn w;\n"
            " }\n",
            encoding="utf-8",
        )
        m_dh = build_closed_schema_manifest(
            base_manifest,
            patch_entries=[
                {
                    "id": f"T1-R14-{dh_tag}",
                    "group": "tier1-lts",
                    "patch_file": f"patches/r14_{dh_tag}.patch",
                    "patch_sha256": hashlib.sha256(pf_dh.read_bytes()).hexdigest(),
                    "files": ["net/ipv4/tcp_cubic.c"],
                    "enabled": True,
                }
            ],
            tier0_entries=[base_tier0_entry()],
            kpatch_tag="bt10-r14-test",
        )
        run_3mode(dh_tag, m_dh, expect_fail=True, err_sub=dh_err)

    # === 20E. Positive anchors: compiletime_assert(1, "ok") + BUILD_BUG_ON(0) + real 161+2 (0/0/0 PASS) ===
    pf_pos_r14 = repo / "patches/r14_pos_asserts.patch"
    pf_pos_r14.write_text(
        "diff --git a/net/ipv4/tcp_cubic.c b/net/ipv4/tcp_cubic.c\n"
        "--- a/net/ipv4/tcp_cubic.c\n"
        "+++ b/net/ipv4/tcp_cubic.c\n"
        "@@ -8,5 +8,7 @@\n"
        " int cubic_entry(void)\n"
        " {\n"
        " \tint w = cubic_helper();\n"
        "+\tcompiletime_assert(1, \"ok\");\n"
        "+\tBUILD_BUG_ON(0);\n"
        " \treturn w;\n"
        " }\n",
        encoding="utf-8",
    )
    pos_t0 = repo / "src/r14_pos_tier0.c"
    pos_t0.write_text(
        "#include <linux/module.h>\n"
        "static int r14_pos_check(void)\n"
        "{\n"
        "\tcompiletime_assert(1, \"ok\");\n"
        "\tBUILD_BUG_ON(0);\n"
        "\treturn 0;\n"
        "}\n",
        encoding="utf-8",
    )
    m_pos_r14 = build_closed_schema_manifest(
        base_manifest,
        patch_entries=[
            {
                "id": "T1-R14-POS-ASSERTS",
                "group": "tier1-lts",
                "patch_file": "patches/r14_pos_asserts.patch",
                "patch_sha256": hashlib.sha256(pf_pos_r14.read_bytes()).hexdigest(),
                "files": ["net/ipv4/tcp_cubic.c"],
                "enabled": True,
            }
        ],
        tier0_entries=[
            {
                "id": "T0-R14-POS",
                "name": "r14_pos_tier0",
                "source_file": "src/r14_pos_tier0.c",
                "dest_relpath": "net/ipv4/r14_pos_tier0.c",
                "module_ko": "kernel/net/ipv4/r14_pos_tier0.ko",
                "kconfig": "CONFIG_TCP_CONG_R14_POS",
                "sha256": hashlib.sha256(pos_t0.read_bytes()).hexdigest(),
            }
        ],
        kpatch_tag="bt10-r14-pos",
    )
    kd_pos = run_3mode("pos_r14_asserts", m_pos_r14, expect_fail=False)
    assert 'compiletime_assert(1, "ok");' in (kd_pos / "net/ipv4/tcp_cubic.c").read_text(encoding="utf-8")
    assert "BUILD_BUG_ON(0);" in (kd_pos / "net/ipv4/r14_pos_tier0.c").read_text(encoding="utf-8")

    # Real 161 patches + 2 Tier 0 .c sources in ALL THREE MODES (0/0/0 PASS)
    r_real_v = sp.run([sys.executable, str(applier_path), "--verify-manifest-only"], capture_output=True, text=True)
    assert r_real_v.returncode == 0, f"Real repo --verify-manifest-only failed: {r_real_v.stderr}"
    real_v_sum = json.loads(r_real_v.stdout)
    assert real_v_sum["status"] == "PASS" and real_v_sum["total_patches"] == 161 and real_v_sum["tier0_sources_verified"] == 2

    kprefix = "asuswrt/release/src-rt-5.04behnd.4916/kernel/linux-4.19"
    real_touched = sorted({f for p in base_manifest["patches"] for f in p["files"]} | {"Makefile"})
    tar_bytes = sp.check_output(
        ["git", "-C", str(ROOT), "archive", "--format=tar", "HEAD", "--"]
        + [f"{kprefix}/{rel}" for rel in real_touched]
    )
    import io
    import tarfile

    real_kdir = work / "r14_real_kdir_161"
    real_kdir.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tf:
        for mem in tf.getmembers():
            if not mem.isfile():
                continue
            rel = mem.name[len(kprefix) + 1 :]
            dst = real_kdir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(tf.extractfile(mem).read())

    r_real_c = sp.run([sys.executable, str(applier_path), "--kernel-dir", str(real_kdir), "--check-only"], capture_output=True, text=True)
    assert r_real_c.returncode == 0, f"Real repo --check-only failed: {r_real_c.stderr}"
    r_real_a = sp.run([sys.executable, str(applier_path), "--kernel-dir", str(real_kdir)], capture_output=True, text=True)
    assert r_real_a.returncode == 0, f"Real repo apply failed: {r_real_a.stderr}"
    real_a_sum = json.loads(r_real_a.stdout)
    assert real_a_sum["status"] == "PASS" and real_a_sum["applied_patches"] == 161 and real_a_sum["tier0_sources_copied"] == 2

    print(
        f"[PASS] 20. Stage R14-BE full-tree 1..inf hop macro fixed-point closure (delta == 0): "
        f"{len(all_banned_r14)} 5-channel synced bare words (+485, 0 conflicts with real 161+2), "
        f"P2-R14-1 (_compiletime_assert 2x2x3=12/12) + P2-R14-2 (20x2x3=120/120) + "
        f"4-channel closure reps & dual-hunk non-short-circuit: "
        f"{r14_neg_3mode}/{r14_neg_3mode} 3-mode vectors = {r14_neg_3mode * 3}/{r14_neg_3mode * 3} runs blocked "
        f"with 0 Tracebacks + {r14_pos_3mode} synthetic (compiletime_assert/BUILD_BUG_ON) & real 161+2 3-mode 0/0/0 PASS"
    )


def main():
    with tempfile.TemporaryDirectory(prefix="bt10_w2_test_") as td:
        work = Path(td)
        test_c_unit_suites(work)
        test_apply_script_negatives(work)
        test_deterministic_fits_signing(work)
        test_kabi_guard_exit_codes(work)
        test_static_security_and_version_audit()
        test_r2_kabi_probe_sha_and_build_script(work)
        test_r2_verify_manifest_only(work)
        test_r2_patch_applier_bypass_defenses(work)
        test_r3_patch_applier_lf_and_whitelist(work)
        test_r4_patch_applier_path_grammar_and_symlinks(work)
        test_r5_ultimate_static_guards(work)
        test_r6_closed_whitelist_defenses(work)
        test_r7_export_conservation_hostprogs_and_perf(work)
        test_r8_closed_lexical_pp_asm_and_escape_guards(work)
        test_r9_phase3_multiline_comment_header_paste_and_closed_define_guards(work)
        test_r10_phase2_single_splice_pp_whitelist_asm_wrappers_and_guard_macros(work)
        test_r11_five_channel_pure_positive_whitelists(work)
        test_r12_kbuild_boundaries_existing_asm_include_conservation_and_c_local_export_macros(work)
        test_r13_kconfig_choice_bool_c_paste_macros_and_universal_gas_strlit_closure(work)
        test_r14_multihop_header_paste_and_section_percpu_initcall_fixed_point_closure(work)
    print("ALL BT10 asus-2026.22 WAVE 2 TESTS PASSED")


if __name__ == "__main__":
    main()
