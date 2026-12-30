#!/usr/bin/env python3
"""BT10 asus-2026.22 deterministic kernel patch preflight & applier.

Pure Python 3 standard library implementation. Verifies SHA-256 integrity and
strict KABI static invariants across all Tier 1 + Tier 0 kernel patches,
validates sequential zero-reject / zero-fuzz application with `git apply`,
copies Tier 0 standalone C sources, and verifies `SUBLEVEL = 294` lock.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple


DIFF_GIT_RE = re.compile(r"^diff --git a/(.+?) b/(.+?)$", re.M)
DIFF_GIT_BYTES_RE = re.compile(rb"(?m)^diff --git ")
PREAMBLE_FORBID_RE = re.compile(
    r"^(--- |\+\+\+ |@@ -|GIT binary patch$|Binary files |Index: )"
)
BINARY_PATCH_RE = re.compile(r"^(?:GIT binary patch$|Binary files )")
HEADER_OLD_RE = re.compile(r"^--- (?:a/)?(.+?)(?:\t.*)?$", re.M)
HEADER_NEW_RE = re.compile(r"^\+\+\+ (?:b/)?(.+?)(?:\t.*)?$", re.M)
HUNK_HDR_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_diff_files_and_check_invariants(
    patch_entry: dict,
    patch_text: str,
    invariants: dict,
) -> Tuple[List[str], List[str]]:
    """Return (touched_files, errors)."""
    errors: List[str] = []
    pid = patch_entry["id"]
    pfile = patch_entry["patch_file"]

    m_start = re.search(r"^diff --git ", patch_text, re.M)
    if not m_start:
        return [], [f"{pid} ({pfile}): missing line-anchored 'diff --git ' header"]

    preamble = patch_text[:m_start.start()]
    for raw_pre_line in preamble.splitlines():
        pre_line = raw_pre_line.rstrip("\r")
        if PREAMBLE_FORBID_RE.match(pre_line):
            errors.append(
                f"{pid} ({pfile}): forbidden diff/binary line in preamble before 'diff --git ': {pre_line!r}"
            )

    diff_body = patch_text[m_start.start():]
    diff_body_lf = diff_body.replace("\r\n", "\n")

    pairs = DIFF_GIT_RE.findall(diff_body_lf)
    if not pairs:
        return [], errors + [f"{pid} ({pfile}): no diff file pairs found"]

    touched: List[str] = []
    global_allow_headers: Set[str] = set(invariants.get("allow_headers", []))
    patch_allow_headers: Set[str] = set(
        invariants.get("header_allowlist_by_patch_id", {}).get(pid, [])
    )
    patch_allow_kbuild: Set[str] = set(
        invariants.get("kbuild_allowlist_by_patch_id", {}).get(pid, [])
    )
    forbid_files: Set[str] = set(invariants.get("forbid_files", []))
    forbid_m_prefixes: List[str] = invariants.get("forbid_m_module_prefixes", [])

    for fa, fb in pairs:
        if fa != fb:
            errors.append(f"{pid}: rename/mismatch forbidden: {fa} -> {fb}")
        if fa.startswith("/") or ".." in Path(fa).parts:
            errors.append(f"{pid}: unsafe path: {fa}")
        touched.append(fa)

        if fa in forbid_files:
            errors.append(f"{pid}: forbidden file modified: {fa}")

        if fa.endswith(".h"):
            if fa not in global_allow_headers or fa not in patch_allow_headers:
                errors.append(
                    f"{pid}: header file '{fa}' not permitted by allowlist"
                )

        base = os.path.basename(fa)
        if base in ("Makefile", "Kconfig") or base.startswith("Makefile.") or base.startswith("Kconfig."):
            if fa == "Makefile" or fa not in patch_allow_kbuild:
                errors.append(
                    f"{pid}: build file '{fa}' not permitted by kbuild allowlist"
                )

        for pref in forbid_m_prefixes:
            if fa == pref or fa.startswith(pref):
                errors.append(
                    f"{pid}: frozen =m module source path forbidden: {fa}"
                )

    declared_files = patch_entry.get("files")
    if declared_files is not None and set(touched) != set(declared_files):
        errors.append(
            f"{pid}: diff files {sorted(touched)} != manifest files {sorted(declared_files)}"
        )

    # Scan per-file diff headers (--- / +++ must match diff --git, except /dev/null),
    # forbid binary patches, ensure every diff --git section has both --- and +++,
    # and scan hunk added/removed lines for EXPORT_SYMBOL* or SUBLEVEL changes.
    forbid_export = invariants.get("forbid_export_symbol_delta", True)
    forbid_sublevel = invariants.get("forbid_makefile_sublevel_change", True)
    cur_fa = ""
    cur_fb = ""
    in_section = False
    saw_old = False
    saw_new = False
    rem_old = 0
    rem_new = 0
    for raw_line in diff_body.splitlines():
        line = raw_line.rstrip("\r")
        if rem_old > 0 or rem_new > 0:
            if line.startswith("\\"):
                continue
            if line == "" or line.startswith(" "):
                rem_old -= 1
                rem_new -= 1
                continue
            if line.startswith("-"):
                rem_old -= 1
            elif line.startswith("+"):
                rem_new -= 1
            else:
                errors.append(
                    f"{pid} ({cur_fa}): malformed unified diff hunk line: {line!r}"
                )
                rem_old = 0
                rem_new = 0
                continue

            if forbid_export and "EXPORT_SYMBOL" in line:
                errors.append(
                    f"{pid} ({cur_fa}): EXPORT_SYMBOL delta forbidden: {line.strip()}"
                )
            if forbid_sublevel and cur_fa == "Makefile" and "SUBLEVEL" in line:
                errors.append(
                    f"{pid}: Makefile SUBLEVEL change forbidden: {line.strip()}"
                )
            if cur_fa == "net/ipv4/Makefile" and "CONFIG_TCP_CONG_BBR)" in line:
                errors.append(
                    f"{pid}: must not modify existing TCP_CONG_BBR line: {line.strip()}"
                )
            if cur_fa == "net/ipv4/Kconfig" and re.match(r"^[+-]\s*config\s+TCP_CONG_BBR\b", line):
                errors.append(
                    f"{pid}: must not modify existing config TCP_CONG_BBR: {line.strip()}"
                )
            continue

        if line.startswith("diff --git "):
            if in_section and not (saw_old and saw_new):
                errors.append(
                    f"{pid} ({cur_fa}): diff --git section missing required '---'/'+++' headers"
                )
            in_section = True
            m = DIFF_GIT_RE.match(line)
            if not m:
                errors.append(f"{pid}: malformed diff --git line: {line!r}")
                cur_fa = cur_fb = ""
            else:
                cur_fa, cur_fb = m.group(1), m.group(2)
            saw_old = False
            saw_new = False
            continue

        if BINARY_PATCH_RE.match(line):
            errors.append(
                f"{pid} ({cur_fa}): binary patch forbidden: {line!r}"
            )
            continue

        m_old = HEADER_OLD_RE.match(line)
        if m_old:
            old_p = m_old.group(1)
            if saw_old:
                errors.append(
                    f"{pid} ({cur_fa}): duplicate '---' header outside hunk: {line!r}"
                )
            saw_old = True
            if old_p != "/dev/null" and (not line.startswith("--- a/") or old_p != cur_fa):
                errors.append(
                    f"{pid} ({cur_fa}): '---' path '{old_p}' does not match diff --git '{cur_fa}'"
                )
            continue

        m_new = HEADER_NEW_RE.match(line)
        if m_new:
            new_p = m_new.group(1)
            if saw_new:
                errors.append(
                    f"{pid} ({cur_fb}): duplicate '+++' header outside hunk: {line!r}"
                )
            saw_new = True
            if new_p != "/dev/null" and (not line.startswith("+++ b/") or new_p != cur_fb):
                errors.append(
                    f"{pid} ({cur_fb}): '+++' path '{new_p}' does not match diff --git '{cur_fb}'"
                )
            continue

        m_hunk = HUNK_HDR_RE.match(line)
        if m_hunk:
            if not (saw_old and saw_new):
                errors.append(
                    f"{pid} ({cur_fa}): hunk encountered before valid '---'/'+++' headers"
                )
            rem_old = int(m_hunk.group(2)) if m_hunk.group(2) is not None else 1
            rem_new = int(m_hunk.group(4)) if m_hunk.group(4) is not None else 1
            continue

    if rem_old > 0 or rem_new > 0:
        errors.append(
            f"{pid} ({cur_fa}): truncated unified diff hunk at EOF (rem_old={rem_old}, rem_new={rem_new})"
        )
    if in_section and not (saw_old and saw_new):
        errors.append(
            f"{pid} ({cur_fa}): diff --git section missing required '---'/'+++' headers at EOF"
        )

    return touched, errors


def check_makefile_sublevel_lock(kernel_dir: Path, expected_sublevel: int) -> Tuple[bool, List[str]]:
    mf = kernel_dir / "Makefile"
    if not mf.is_file():
        return False, [f"Missing kernel Makefile at {mf}"]
    top_lines = mf.read_text(encoding="utf-8", errors="replace").splitlines()[:5]
    kv: Dict[str, str] = {}
    for line in top_lines:
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            kv[k.strip()] = v.strip()
    errs: List[str] = []
    if kv.get("VERSION") != "4":
        errs.append(f"VERSION expected '4', got {kv.get('VERSION')!r}")
    if kv.get("PATCHLEVEL") != "19":
        errs.append(f"PATCHLEVEL expected '19', got {kv.get('PATCHLEVEL')!r}")
    if kv.get("SUBLEVEL") != str(expected_sublevel):
        errs.append(
            f"SUBLEVEL expected '{expected_sublevel}', got {kv.get('SUBLEVEL')!r}"
        )
    if kv.get("EXTRAVERSION") != "":
        errs.append(f"EXTRAVERSION expected '', got {kv.get('EXTRAVERSION')!r}")
    return (len(errs) == 0), errs


def slice_git_diff_bytes(patch_bytes: bytes) -> Optional[bytes]:
    """Slice raw patch bytes from the exact byte offset of the first ^diff --git."""
    m = DIFF_GIT_BYTES_RE.search(patch_bytes)
    if not m:
        return None
    return patch_bytes[m.start():]


def run_git_apply(target_dir: Path, patch_bytes: bytes, check_only: bool) -> Tuple[bool, str]:
    diff_bytes = slice_git_diff_bytes(patch_bytes)
    if diff_bytes is None:
        return False, "missing line-anchored 'diff --git ' header"
    # Note: git apply strictly enforces 0-fuzz by default (exact 3-line context match).
    if check_only:
        cmd = ["git", "apply", "--check", "--whitespace=nowarn", "-"]
    else:
        cmd = ["git", "apply", "--whitespace=nowarn", "-"]
    proc = subprocess.run(
        cmd,
        cwd=str(target_dir),
        input=diff_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if proc.returncode != 0:
        return False, proc.stderr.decode("utf-8", errors="replace").strip()
    return True, ""


def copy_touched_subset(kernel_dir: Path, dst_dir: Path, rel_paths: Set[str]) -> List[str]:
    missing: List[str] = []
    for rel in sorted(rel_paths):
        src = kernel_dir / rel
        if not src.is_file():
            missing.append(rel)
            continue
        dst = dst_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    # Also copy root Makefile for post-check
    if (kernel_dir / "Makefile").is_file():
        shutil.copy2(kernel_dir / "Makefile", dst_dir / "Makefile")
    return missing


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Preflight and apply BT10 kernel 4.19.294 patches deterministically."
    )
    ap.add_argument(
        "--repo-root",
        default=None,
        help="Repository root directory containing patches/ and tools/ (derived from --manifest when omitted).",
    )
    ap.add_argument(
        "--kernel-dir",
        default=None,
        help="Target case-sensitive Linux 4.19.294 kernel source directory (not required with --verify-manifest-only).",
    )
    ap.add_argument(
        "--manifest",
        default=None,
        help="Path to bt10-kernel-patches.json (default: <repo-root>/tools/bt10-kernel-patches.json).",
    )
    ap.add_argument(
        "--verify-manifest-only",
        action="store_true",
        help="Verify manifest, all patch & Tier 0 source SHA-256 hashes, static invariants, and bundle_sha256 without touching a kernel tree.",
    )
    ap.add_argument(
        "--check-only",
        action="store_true",
        help="Validate hashes, invariants, and sequential 0-fuzz apply in a temporary copy without modifying --kernel-dir.",
    )
    ap.add_argument(
        "--summary-json",
        default=None,
        help="Optional output path for JSON summary report.",
    )
    args = ap.parse_args()

    if args.repo_root is not None:
        repo_root = Path(args.repo_root).resolve()
        manifest_path = (
            Path(args.manifest).resolve()
            if args.manifest
            else (repo_root / "tools" / "bt10-kernel-patches.json")
        )
    elif args.manifest is not None:
        manifest_path = Path(args.manifest).resolve()
        if manifest_path.parent.name == "tools":
            repo_root = manifest_path.parent.parent
        elif (manifest_path.parent / "patches").exists() or (manifest_path.parent / "tools").exists():
            repo_root = manifest_path.parent
        else:
            repo_root = manifest_path.parent.parent
    else:
        repo_root = Path(__file__).resolve().parent.parent
        manifest_path = repo_root / "tools" / "bt10-kernel-patches.json"

    if not manifest_path.is_file():
        print(f"ERROR: manifest not found: {manifest_path}", file=sys.stderr)
        return 2

    kernel_dir: Optional[Path] = None
    if not args.verify_manifest_only:
        if not args.kernel_dir:
            print(
                "ERROR: --kernel-dir is required unless --verify-manifest-only is set",
                file=sys.stderr,
            )
            return 2
        kernel_dir = Path(args.kernel_dir).resolve()
        if not (kernel_dir / "Makefile").is_file():
            print(f"ERROR: kernel-dir missing Makefile: {kernel_dir}", file=sys.stderr)
            return 2

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    sublevel_lock = int(manifest["sublevel_lock"])
    invariants = manifest["invariants"]
    patches = [p for p in manifest["patches"] if p.get("enabled", True)]
    tier0_sources = manifest.get("tier0_sources", [])

    # Pre-check kernel Makefile sublevel lock (skipped in --verify-manifest-only mode)
    if not args.verify_manifest_only:
        assert kernel_dir is not None
        ok_mf, mf_errs = check_makefile_sublevel_lock(kernel_dir, sublevel_lock)
        if not ok_mf:
            print(f"ERROR: pre-apply kernel Makefile lock failed: {mf_errs}", file=sys.stderr)
            return 1

    invariant_errors: List[str] = []
    sha_errors: List[str] = []
    all_touched_files: Set[str] = set()
    touched_headers: Set[str] = set()
    loaded_patches: List[Tuple[dict, bytes]] = []
    group_counts: Dict[str, int] = {}
    bundle_lines: List[str] = []

    # 1. Verify SHA-256 and static invariants for every patch
    for entry in patches:
        pfile = repo_root / entry["patch_file"]
        if not pfile.is_file():
            sha_errors.append(f"{entry['id']}: missing patch file {entry['patch_file']}")
            continue
        actual_sha = sha256_file(pfile)
        if actual_sha != entry["patch_sha256"]:
            sha_errors.append(
                f"{entry['id']}: SHA-256 mismatch (got {actual_sha}, expected {entry['patch_sha256']})"
            )
            continue
        bundle_lines.append(f"{entry['id']}:{actual_sha}")
        raw_bytes = pfile.read_bytes()
        text = raw_bytes.decode("utf-8", errors="replace")
        touched, errs = parse_diff_files_and_check_invariants(entry, text, invariants)
        if errs:
            invariant_errors.extend(errs)
        for tf in touched:
            all_touched_files.add(tf)
            if tf.endswith(".h"):
                touched_headers.add(tf)
        grp = entry.get("group", "unknown")
        group_counts[grp] = group_counts.get(grp, 0) + 1
        loaded_patches.append((entry, raw_bytes))

    # 2. Verify SHA-256 for Tier 0 standalone C sources
    for src_entry in tier0_sources:
        sfile = repo_root / src_entry["source_file"]
        if not sfile.is_file():
            sha_errors.append(f"{src_entry['id']}: missing source {src_entry['source_file']}")
            continue
        actual_sha = sha256_file(sfile)
        if actual_sha != src_entry["sha256"]:
            sha_errors.append(
                f"{src_entry['id']}: SHA-256 mismatch (got {actual_sha}, expected {src_entry['sha256']})"
            )
            continue
        bundle_lines.append(f"{src_entry['id']}:{actual_sha}")

    # 2b. Recompute & verify manifest bundle_sha256 (and bundle_sha8) over all verified artifacts
    if not sha_errors:
        computed_bundle_sha = hashlib.sha256(
            ("\n".join(bundle_lines) + "\n").encode("utf-8")
        ).hexdigest()
        expected_bundle_sha = manifest.get("bundle_sha256")
        if not expected_bundle_sha or computed_bundle_sha != expected_bundle_sha:
            sha_errors.append(
                f"bundle_sha256 mismatch (got {computed_bundle_sha}, expected {expected_bundle_sha!r})"
            )
        expected_bundle_sha8 = manifest.get("bundle_sha8")
        if not expected_bundle_sha8 or computed_bundle_sha[:8] != expected_bundle_sha8:
            sha_errors.append(
                f"bundle_sha8 mismatch (got {computed_bundle_sha[:8]}, expected {expected_bundle_sha8!r})"
            )

    if sha_errors or invariant_errors:
        for e in sha_errors + invariant_errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1

    if args.verify_manifest_only:
        summary = {
            "status": "PASS",
            "mode": "verify-manifest-only",
            "manifest": str(manifest_path),
            "repo_root": str(repo_root),
            "kpatch_tag": manifest.get("kpatch_tag"),
            "bundle_sha256": manifest.get("bundle_sha256"),
            "bundle_sha8": manifest.get("bundle_sha8"),
            "sublevel_lock": sublevel_lock,
            "frozen_ko_count": manifest.get("frozen_ko_count"),
            "total_patches": len(loaded_patches),
            "group_counts": group_counts,
            "tier0_sources_verified": len(tier0_sources),
            "unique_files_modified": len(all_touched_files),
            "headers_modified": sorted(touched_headers),
            "invariants_passed": True,
        }
        if args.summary_json:
            out_p = Path(args.summary_json)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(summary, indent=2))
        return 0

    assert kernel_dir is not None

    # 3. Verify sequential 0-reject / 0-fuzz apply
    apply_failures: List[str] = []
    applied_count = 0

    if args.check_only:
        with tempfile.TemporaryDirectory(prefix="bt10_patch_chk_") as tmpdir:
            tmp_path = Path(tmpdir)
            missing_targets = copy_touched_subset(kernel_dir, tmp_path, all_touched_files)
            if missing_targets:
                print(
                    f"ERROR: kernel-dir missing target files: {missing_targets}",
                    file=sys.stderr,
                )
                return 1
            for entry, raw_bytes in loaded_patches:
                ok_chk, err_chk = run_git_apply(tmp_path, raw_bytes, check_only=True)
                if not ok_chk:
                    apply_failures.append(f"{entry['id']} ({entry['patch_file']}): {err_chk}")
                    break
                ok_app, err_app = run_git_apply(tmp_path, raw_bytes, check_only=False)
                if not ok_app:
                    apply_failures.append(f"{entry['id']} ({entry['patch_file']}): {err_app}")
                    break
                applied_count += 1
            if not apply_failures:
                ok_post_mf, post_mf_errs = check_makefile_sublevel_lock(tmp_path, sublevel_lock)
                if not ok_post_mf:
                    apply_failures.extend(post_mf_errs)
    else:
        for entry, raw_bytes in loaded_patches:
            ok_chk, err_chk = run_git_apply(kernel_dir, raw_bytes, check_only=True)
            if not ok_chk:
                apply_failures.append(f"{entry['id']} ({entry['patch_file']}): {err_chk}")
                break
            ok_app, err_app = run_git_apply(kernel_dir, raw_bytes, check_only=False)
            if not ok_app:
                apply_failures.append(f"{entry['id']} ({entry['patch_file']}): {err_app}")
                break
            applied_count += 1

        if not apply_failures:
            for src_entry in tier0_sources:
                sfile = repo_root / src_entry["source_file"]
                dfile = kernel_dir / src_entry["dest_relpath"]
                dfile.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(sfile, dfile)
                if sha256_file(dfile) != src_entry["sha256"]:
                    apply_failures.append(
                        f"{src_entry['id']}: post-copy SHA-256 verification failed"
                    )
            ok_post_mf, post_mf_errs = check_makefile_sublevel_lock(kernel_dir, sublevel_lock)
            if not ok_post_mf:
                apply_failures.extend(post_mf_errs)

    summary = {
        "status": "PASS" if not apply_failures else "FAIL",
        "mode": "check-only" if args.check_only else "apply",
        "manifest": str(manifest_path),
        "kernel_dir": str(kernel_dir),
        "kpatch_tag": manifest.get("kpatch_tag"),
        "bundle_sha8": manifest.get("bundle_sha8"),
        "sublevel_lock": sublevel_lock,
        "frozen_ko_count": manifest.get("frozen_ko_count"),
        "total_patches": len(loaded_patches),
        "applied_patches": applied_count,
        "rejects": len(apply_failures),
        "fuzz": 0,
        "group_counts": group_counts,
        "tier0_sources_verified": len(tier0_sources),
        "tier0_sources_copied": 0 if args.check_only else (len(tier0_sources) if not apply_failures else 0),
        "unique_files_modified": len(all_touched_files),
        "headers_modified": sorted(touched_headers),
        "invariants_passed": (not sha_errors and not invariant_errors and not apply_failures),
        "failures": apply_failures,
    }

    if args.summary_json:
        out_p = Path(args.summary_json)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    print(json.dumps(summary, indent=2))
    return 0 if summary["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
