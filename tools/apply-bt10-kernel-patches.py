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
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple


FORBIDDEN_CTRL_RE = re.compile(r"[\x00\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]")
BARE_CR_RE = re.compile(r"\r(?!\n)")
DIFF_GIT_RE = re.compile(r"^diff --git a/([^\s]+) b/([^\s]+)$")
DIFF_GIT_BYTES_RE = re.compile(rb"(?m)^diff --git ")
PREAMBLE_FORBID_RE = re.compile(
    r"^(--- |\+\+\+ |@@ -|GIT binary patch$|Binary files |Index: )"
)
BINARY_PATCH_RE = re.compile(r"^(?:GIT binary patch\r?$|Binary files )")
INDEX_HDR_RE = re.compile(r"^index [0-9a-f]+\.\.[0-9a-f]+(?: 100(?:644|755))?$", re.ASCII)
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$", re.ASCII)
EXPORT_SYMBOL_RE = re.compile(r"\bEXPORT_SYMBOL(?:_GPL|_GPL_FUTURE)?\b", re.ASCII)
HEADER_OLD_RE = re.compile(r"^--- a/([^\s]+)$")
HEADER_NEW_RE = re.compile(r"^\+\+\+ b/([^\s]+)$")
HUNK_HDR_RE = re.compile(
    r"^@@ -([0-9]+)(?:,([0-9]+))? \+([0-9]+)(?:,([0-9]+))? @@(?: .*)?$",
    re.ASCII,
)
CANONICAL_RELPATH_RE = re.compile(
    r"^[A-Za-z0-9._+-]+(?:/[A-Za-z0-9._+-]+)*$",
    re.ASCII,
)
MAKEFILE_BBR_RE = re.compile(
    r"(?<![A-Za-z0-9_])CONFIG_TCP_CONG_BBR(?![A-Za-z0-9_])",
    re.ASCII,
)
KCONFIG_BBR_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:CONFIG_)?TCP_CONG_BBR(?![A-Za-z0-9_])",
    re.ASCII,
)
KCONFIG_BBR_DIRECTIVE_RE = re.compile(
    r"^[+-][ \t]*(?:config|menuconfig|depends[ \t]+on|select|imply|if|default|"
    r"def_bool|def_tristate|bool|tristate|int|hex|string|prompt|range|"
    r"visible[ \t]+if)(?![A-Za-z0-9_]).*"
    r"(?<![A-Za-z0-9_])(?:CONFIG_)?TCP_CONG_BBR(?![A-Za-z0-9_])",
    re.ASCII,
)
KCONFIG_HELP_START_RE = re.compile(r"^[ \t]+(?:---help---|help)[ \t]*$", re.ASCII)
NO_NEWLINE_LINE = "\\ No newline at end of file"


def validate_canonical_relpath(p: object) -> str:
    """Validate that p is a strictly canonical printable-ASCII POSIX relative path."""
    if not isinstance(p, str) or not p:
        raise ValueError(f"non-canonical path (must be non-empty str): {p!r}")
    if not all(0x21 <= ord(ch) <= 0x7E for ch in p):
        raise ValueError(
            f"non-canonical path (whitespace/control/non-ASCII forbidden): {p!r}"
        )
    if any(ch in p for ch in ("\\", '"', "'", ":")):
        raise ValueError(f"non-canonical path (forbidden punctuation): {p!r}")
    if p.startswith("/") or p.endswith("/") or "//" in p:
        raise ValueError(
            f"non-canonical path (leading/trailing/double slash forbidden): {p!r}"
        )
    if not CANONICAL_RELPATH_RE.fullmatch(p):
        raise ValueError(
            f"non-canonical path (does not match canonical relpath grammar): {p!r}"
        )
    parts = p.split("/")
    if any(seg in ("", ".", "..") for seg in parts):
        raise ValueError(f"non-canonical path (empty or '.'/'..' segment): {p!r}")
    if p != posixpath.normpath(p):
        raise ValueError(
            f"non-canonical path (differs from posixpath.normpath): {p!r}"
        )
    return p


def is_kbuild_file(relpath: str) -> bool:
    """Return True if relpath targets any Kbuild / Makefile / Kconfig / GNUmakefile build file."""
    base = posixpath.basename(relpath)
    base_low = base.lower()
    return (
        base in ("Makefile", "Kconfig", "Kbuild", "GNUmakefile", "makefile")
        or base.startswith(("Makefile.", "Kconfig.", "Kbuild.", "GNUmakefile."))
        or base_low in ("makefile", "kconfig", "kbuild", "gnumakefile")
        or base_low.startswith(("makefile.", "kconfig.", "kbuild.", "gnumakefile."))
    )


def validate_sha256_hex(val: object, label: str) -> str:
    """Validate that val is strictly a 64-char lowercase ASCII hexadecimal SHA-256 string."""
    if not isinstance(val, str) or not SHA256_HEX_RE.fullmatch(val):
        raise ValueError(
            f"{label}: must be 64-char lowercase ASCII hex sha256 str, got {val!r}"
        )
    return val


def strip_c_comments_and_continuations(src_text: str) -> str:
    """Join C backslash-newline continuations and replace C // and /*...*/ comments with spaces."""
    joined = re.sub(r"\\[ \t]*\r?\n", "", src_text)
    out: List[str] = []
    n = len(joined)
    i = 0
    while i < n:
        ch = joined[i]
        nxt = joined[i + 1] if i + 1 < n else ""
        if ch == "/" and nxt == "*":
            i += 2
            while i < n:
                if joined[i] == "*" and i + 1 < n and joined[i + 1] == "/":
                    i += 2
                    break
                i += 1
            out.append(" ")
        elif ch == "/" and nxt == "/":
            i += 2
            while i < n and joined[i] != "\n":
                i += 1
            out.append(" ")
        elif ch in ('"', "'"):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                c = joined[i]
                out.append(c)
                i += 1
                if c == "\\" and i < n:
                    out.append(joined[i])
                    i += 1
                elif c == quote:
                    break
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def check_no_symlink_escape(root_dir: Path, relpath: str, root_label: str = "kernel_dir") -> None:
    """Ensure no component of relpath under root_dir is a symlink and target stays within root_dir."""
    validate_canonical_relpath(relpath)
    real_root = os.path.realpath(str(root_dir))
    parts = relpath.split("/")
    for i in range(1, len(parts) + 1):
        prefix = os.path.join(real_root, *parts[:i])
        if os.path.islink(prefix):
            rel_prefix = "/".join(parts[:i])
            raise ValueError(
                f"symlink component forbidden under {root_label}: '{rel_prefix}' -> {os.readlink(prefix)!r}"
            )
    real_target = os.path.realpath(os.path.join(real_root, relpath))
    try:
        common = os.path.commonpath([real_root, real_target])
    except ValueError as exc:
        raise ValueError(
            f"path escapes {root_label}: '{relpath}' resolves to {real_target!r}"
        ) from exc
    if common != real_root or real_target == real_root:
        raise ValueError(
            f"path escapes {root_label}: '{relpath}' resolves to {real_target!r} outside {real_root!r}"
        )


def _find_relpath_under_root(root_dir: Path, abs_raw_path: str) -> Optional[str]:
    """Return raw POSIX suffix of abs_raw_path under root_dir without resolving symlinks below root_dir."""
    real_root = os.path.realpath(str(root_dir))
    if not abs_raw_path.startswith("/"):
        return None
    segs = [s for s in abs_raw_path.split("/") if s and s != "."]
    prefix = "/"
    if os.path.realpath(prefix) == real_root:
        return "/".join(segs)
    for idx, seg in enumerate(segs):
        prefix = "/" + seg if prefix == "/" else prefix + "/" + seg
        if os.path.realpath(prefix) == real_root:
            return "/".join(segs[idx + 1:])
    return None


def _check_relative_path_no_symlinks(base_dir: Path, raw_rel: str) -> None:
    """Reject any symlink component traversed along a relative manifest path."""
    real_base = os.path.realpath(str(base_dir))
    raw_parts = [p for p in raw_rel.split("/") if p and p != "."]
    cur = real_base
    for seg in raw_parts:
        cur = os.path.join(cur, seg)
        if seg != ".." and os.path.islink(cur):
            raise ValueError(
                f"symlink component forbidden in relative manifest path: {raw_rel!r} -> {os.readlink(cur)!r}"
            )


def _kconfig_indent(s: str) -> int:
    col = 0
    for ch in s:
        if ch == " ":
            col += 1
        elif ch == "\t":
            col = (col // 8 + 1) * 8
        else:
            break
    return col


def split_lf_lines(s: str) -> List[str]:
    if s.endswith("\n"):
        s = s[:-1]
    return s.split("\n") if s else []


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

    bad_ctrls = sorted({m.group(0) for m in FORBIDDEN_CTRL_RE.finditer(patch_text)})
    if bad_ctrls:
        errors.append(
            f"{pid} ({pfile}): forbidden control/non-LF linebreak character(s) in patch: "
            f"{[repr(c) for c in bad_ctrls]}"
        )

    m_start = re.search(r"^diff --git ", patch_text, re.M)
    if not m_start:
        return [], errors + [f"{pid} ({pfile}): missing line-anchored 'diff --git ' header"]

    preamble = patch_text[:m_start.start()]
    if BARE_CR_RE.search(preamble):
        errors.append(
            f"{pid} ({pfile}): forbidden bare CR ('\\r') in preamble before 'diff --git '"
        )
    for raw_pre_line in split_lf_lines(preamble):
        pre_line = raw_pre_line[:-1] if raw_pre_line.endswith("\r") else raw_pre_line
        if PREAMBLE_FORBID_RE.match(pre_line):
            errors.append(
                f"{pid} ({pfile}): forbidden diff/binary line in preamble before 'diff --git ': {pre_line!r}"
            )

    diff_body = patch_text[m_start.start():]
    if not diff_body.endswith("\n"):
        errors.append(f"{pid} ({pfile}): diff body must end with LF ('\\n')")
    if "\r" in diff_body:
        errors.append(f"{pid} ({pfile}): forbidden CR ('\\r') in diff body")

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

    def check_touched_pair(fa: str, fb: str) -> None:
        for side, path_val in (("a", fa), ("b", fb)):
            try:
                validate_canonical_relpath(path_val)
            except ValueError as exc:
                errors.append(f"{pid}: unsafe path '{side}/{path_val}': {exc}")
        if fa != fb:
            errors.append(f"{pid}: rename/mismatch forbidden: {fa} -> {fb}")
        touched.append(fa)

        if fa in forbid_files:
            errors.append(f"{pid}: forbidden file modified: {fa}")

        if fa.endswith(".h"):
            if fa not in global_allow_headers or fa not in patch_allow_headers:
                errors.append(
                    f"{pid}: header file '{fa}' not permitted by allowlist"
                )

        if is_kbuild_file(fa):
            if fa == "Makefile" or fa not in patch_allow_kbuild:
                errors.append(
                    f"{pid}: build file '{fa}' not permitted by kbuild allowlist"
                )

        for pref in forbid_m_prefixes:
            if fa == pref or fa.startswith(pref):
                errors.append(
                    f"{pid}: frozen =m module source path forbidden: {fa}"
                )

    # Strict closed-loop whitelist state machine over pure-LF lines (1:1 with git apply 0x0a).
    forbid_export = invariants.get("forbid_export_symbol_delta", True) is not False
    forbid_sublevel = invariants.get("forbid_makefile_sublevel_change", True) is not False
    cur_fa = ""
    cur_fb = ""
    in_section = False
    saw_index = False
    saw_old = False
    saw_new = False
    saw_hunk = False
    rem_old = 0
    rem_new = 0
    allow_no_newline = False
    in_kconfig_help = False
    kconfig_help_hdr_indent = -1
    kconfig_help_body_indent = -1

    for line in split_lf_lines(diff_body):
        if rem_old > 0 or rem_new > 0:
            if line == NO_NEWLINE_LINE:
                if not allow_no_newline:
                    errors.append(
                        f"{pid} ({cur_fa}): unexpected '{NO_NEWLINE_LINE}' without preceding hunk body line"
                    )
                allow_no_newline = False
                continue
            if line.startswith(" "):
                if rem_old <= 0 or rem_new <= 0:
                    errors.append(
                        f"{pid} ({cur_fa}): context line exceeds hunk count "
                        f"(rem_old={rem_old}, rem_new={rem_new}): {line!r}"
                    )
                    allow_no_newline = False
                else:
                    rem_old -= 1
                    rem_new -= 1
                    allow_no_newline = True
                in_kconfig_help = False
                kconfig_help_hdr_indent = -1
                kconfig_help_body_indent = -1
                continue
            if line.startswith("-"):
                if rem_old <= 0:
                    errors.append(
                        f"{pid} ({cur_fa}): removed line exceeds hunk count "
                        f"(rem_old={rem_old}, rem_new={rem_new}): {line!r}"
                    )
                    allow_no_newline = False
                else:
                    rem_old -= 1
                    allow_no_newline = True
                in_kconfig_help = False
                kconfig_help_hdr_indent = -1
                kconfig_help_body_indent = -1
            elif line.startswith("+"):
                if rem_new <= 0:
                    errors.append(
                        f"{pid} ({cur_fa}): added line exceeds hunk count "
                        f"(rem_old={rem_old}, rem_new={rem_new}): {line!r}"
                    )
                    allow_no_newline = False
                else:
                    rem_new -= 1
                    allow_no_newline = True
            else:
                errors.append(
                    f"{pid} ({cur_fa}): malformed unified diff hunk line: {line!r}"
                )
                allow_no_newline = False
                rem_old = 0
                rem_new = 0
                in_kconfig_help = False
                kconfig_help_hdr_indent = -1
                kconfig_help_body_indent = -1
                continue

            if forbid_export and "EXPORT_SYMBOL" in line:
                errors.append(
                    f"{pid} ({cur_fa}): EXPORT_SYMBOL delta forbidden: {line.strip()}"
                )
            if forbid_sublevel and cur_fa == "Makefile" and "SUBLEVEL" in line:
                errors.append(
                    f"{pid}: Makefile SUBLEVEL change forbidden: {line.strip()}"
                )
            if cur_fa == "net/ipv4/Makefile" and MAKEFILE_BBR_RE.search(line[1:]):
                errors.append(
                    f"{pid}: must not modify existing CONFIG_TCP_CONG_BBR line: {line.strip()}"
                )
            if cur_fa == "net/ipv4/Kconfig":
                body = line[1:]
                if line.startswith("+"):
                    if in_kconfig_help:
                        if body.strip():
                            ind = _kconfig_indent(body)
                            if kconfig_help_body_indent < 0:
                                if ind < kconfig_help_hdr_indent or ind == 0:
                                    in_kconfig_help = False
                                    kconfig_help_hdr_indent = -1
                                    kconfig_help_body_indent = -1
                                else:
                                    kconfig_help_body_indent = ind
                            elif ind < kconfig_help_body_indent or ind == 0:
                                in_kconfig_help = False
                                kconfig_help_hdr_indent = -1
                                kconfig_help_body_indent = -1
                    if not in_kconfig_help and KCONFIG_HELP_START_RE.match(body):
                        in_kconfig_help = True
                        kconfig_help_hdr_indent = _kconfig_indent(body)
                        kconfig_help_body_indent = -1
                if KCONFIG_BBR_TOKEN_RE.search(body):
                    if (
                        line.startswith("-")
                        or not in_kconfig_help
                        or KCONFIG_BBR_DIRECTIVE_RE.match(line)
                    ):
                        errors.append(
                            f"{pid}: must not modify existing config TCP_CONG_BBR: {line.strip()}"
                        )
            continue

        # Outside hunk (rem_old == 0 and rem_new == 0): strict whitelist only, zero silent pass.
        if line == NO_NEWLINE_LINE:
            if not allow_no_newline:
                errors.append(
                    f"{pid} ({cur_fa}): unexpected '{NO_NEWLINE_LINE}' outside hunk"
                )
            allow_no_newline = False
            continue
        allow_no_newline = False

        if line.startswith("diff --git "):
            if in_section:
                if not (saw_old and saw_new):
                    errors.append(
                        f"{pid} ({cur_fa}): diff --git section missing required '---'/'+++' headers"
                    )
                elif not saw_hunk:
                    errors.append(
                        f"{pid} ({cur_fa}): diff --git section missing required '@@' hunk"
                    )
            in_section = True
            saw_index = False
            saw_old = False
            saw_new = False
            saw_hunk = False
            in_kconfig_help = False
            kconfig_help_hdr_indent = -1
            kconfig_help_body_indent = -1
            m = DIFF_GIT_RE.match(line)
            if not m:
                errors.append(f"{pid}: malformed diff --git line: {line!r}")
                cur_fa = cur_fb = ""
            else:
                cur_fa, cur_fb = m.group(1), m.group(2)
                check_touched_pair(cur_fa, cur_fb)
            continue

        if BINARY_PATCH_RE.match(line):
            errors.append(
                f"{pid} ({cur_fa}): binary patch forbidden: {line!r}"
            )
            continue

        if INDEX_HDR_RE.match(line):
            if not in_section or saw_index or saw_old or saw_new or saw_hunk:
                errors.append(
                    f"{pid} ({cur_fa}): unexpected/duplicate 'index' header outside allowed position: {line!r}"
                )
            else:
                saw_index = True
            continue

        m_old = HEADER_OLD_RE.match(line)
        if m_old:
            old_p = m_old.group(1)
            try:
                validate_canonical_relpath(old_p)
            except ValueError as exc:
                errors.append(f"{pid} ({cur_fa}): unsafe '---' path: {exc}")
            if not in_section or saw_old or saw_new or saw_hunk:
                errors.append(
                    f"{pid} ({cur_fa}): unexpected/duplicate '---' header outside allowed position: {line!r}"
                )
            else:
                saw_old = True
                if old_p != cur_fa:
                    errors.append(
                        f"{pid} ({cur_fa}): '---' path '{old_p}' does not match diff --git '{cur_fa}'"
                    )
            continue

        m_new = HEADER_NEW_RE.match(line)
        if m_new:
            new_p = m_new.group(1)
            try:
                validate_canonical_relpath(new_p)
            except ValueError as exc:
                errors.append(f"{pid} ({cur_fb}): unsafe '+++' path: {exc}")
            if not in_section or not saw_old or saw_new or saw_hunk:
                errors.append(
                    f"{pid} ({cur_fb}): unexpected/duplicate '+++' header outside allowed position: {line!r}"
                )
            else:
                saw_new = True
                if new_p != cur_fb:
                    errors.append(
                        f"{pid} ({cur_fb}): '+++' path '{new_p}' does not match diff --git '{cur_fb}'"
                    )
            continue

        m_hunk = HUNK_HDR_RE.match(line)
        if m_hunk:
            if not (in_section and saw_old and saw_new):
                errors.append(
                    f"{pid} ({cur_fa}): hunk encountered before valid '---'/'+++' headers"
                )
            h_old = int(m_hunk.group(2)) if m_hunk.group(2) is not None else 1
            h_new = int(m_hunk.group(4)) if m_hunk.group(4) is not None else 1
            if h_old + h_new <= 0:
                errors.append(
                    f"{pid} ({cur_fa}): empty unified diff hunk forbidden: {line!r}"
                )
            else:
                if in_section and saw_old and saw_new:
                    saw_hunk = True
                rem_old = h_old
                rem_new = h_new
                in_kconfig_help = False
                kconfig_help_hdr_indent = -1
                kconfig_help_body_indent = -1
            continue

        errors.append(
            f"{pid} ({cur_fa}): unexpected line outside unified diff hunk: {line!r}"
        )

    if rem_old > 0 or rem_new > 0:
        errors.append(
            f"{pid} ({cur_fa}): truncated unified diff hunk at EOF (rem_old={rem_old}, rem_new={rem_new})"
        )
    if not in_section or not touched:
        errors.append(f"{pid} ({pfile}): no diff file pairs found")
    elif not (saw_old and saw_new):
        errors.append(
            f"{pid} ({cur_fa}): diff --git section missing required '---'/'+++' headers at EOF"
        )
    elif not saw_hunk:
        errors.append(
            f"{pid} ({cur_fa}): diff --git section missing required '@@' hunk at EOF"
        )

    declared_files = patch_entry.get("files")
    if declared_files is not None:
        if not isinstance(declared_files, list):
            errors.append(f"{pid}: manifest 'files' must be a list")
        else:
            for df in declared_files:
                try:
                    validate_canonical_relpath(df)
                except ValueError as exc:
                    errors.append(f"{pid}: manifest 'files' entry invalid: {exc}")
            if set(touched) != set(declared_files):
                errors.append(
                    f"{pid}: diff files {sorted(touched)} != manifest files {sorted(declared_files)}"
                )

    return touched, errors


def check_makefile_sublevel_lock(kernel_dir: Path, expected_sublevel: int) -> Tuple[bool, List[str]]:
    mf = kernel_dir / "Makefile"
    if not mf.is_file():
        return False, [f"Missing kernel Makefile at {mf}"]
    top_lines = split_lf_lines(mf.read_text(encoding="utf-8", errors="replace"))[:5]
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
    if not diff_bytes.endswith(b"\n"):
        return False, "diff body must end with LF ('\\n')"
    if b"\r" in diff_bytes or any(
        tok in diff_bytes
        for tok in (
            b"\x00",
            b"\x0b",
            b"\x0c",
            b"\x1c",
            b"\x1d",
            b"\x1e",
            b"\xc2\x85",
            b"\xe2\x80\xa8",
            b"\xe2\x80\xa9",
        )
    ):
        return False, "diff body contains forbidden CR or non-LF control/linebreak bytes"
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
    check_no_symlink_escape(kernel_dir, "Makefile")
    for rel in sorted(rel_paths):
        check_no_symlink_escape(kernel_dir, rel)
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

    try:
        if args.repo_root is not None:
            repo_root = Path(args.repo_root).resolve()
            if args.manifest is None:
                check_no_symlink_escape(
                    repo_root, "tools/bt10-kernel-patches.json", root_label="repo_root"
                )
                manifest_path = repo_root / "tools" / "bt10-kernel-patches.json"
            else:
                raw_m = args.manifest
                if not raw_m:
                    raise ValueError("manifest path must not be empty")
                if not os.path.isabs(raw_m):
                    _check_relative_path_no_symlinks(repo_root, raw_m)
                    repo_cand = os.path.join(str(repo_root), raw_m)
                    cwd_cand = os.path.join(os.getcwd(), raw_m)
                    if os.path.lexists(repo_cand):
                        abs_raw_m = repo_cand
                    else:
                        _check_relative_path_no_symlinks(Path(os.getcwd()), raw_m)
                        abs_raw_m = cwd_cand
                else:
                    abs_raw_m = raw_m
                rel_under_repo = _find_relpath_under_root(repo_root, abs_raw_m)
                if rel_under_repo is not None:
                    check_no_symlink_escape(
                        repo_root, rel_under_repo, root_label="repo_root"
                    )
                elif os.path.islink(os.path.normpath(abs_raw_m)):
                    raise ValueError(
                        f"symlink manifest forbidden: {raw_m!r} -> {os.readlink(os.path.normpath(abs_raw_m))!r}"
                    )
                manifest_path = Path(os.path.normpath(abs_raw_m))
        elif args.manifest is not None:
            raw_m = args.manifest
            if not raw_m:
                raise ValueError("manifest path must not be empty")
            if not os.path.isabs(raw_m):
                _check_relative_path_no_symlinks(Path(os.getcwd()), raw_m)
                abs_raw_m = os.path.join(os.getcwd(), raw_m)
            else:
                abs_raw_m = raw_m
            m_lex = Path(os.path.normpath(abs_raw_m))
            if m_lex.parent.name == "tools":
                repo_root = Path(os.path.realpath(str(m_lex.parent.parent)))
            elif (m_lex.parent / "patches").exists() or (m_lex.parent / "tools").exists():
                repo_root = Path(os.path.realpath(str(m_lex.parent)))
            else:
                repo_root = Path(os.path.realpath(str(m_lex.parent.parent)))
            rel_under_repo = _find_relpath_under_root(repo_root, abs_raw_m)
            if rel_under_repo is not None:
                check_no_symlink_escape(
                    repo_root, rel_under_repo, root_label="repo_root"
                )
            elif os.path.islink(os.path.normpath(abs_raw_m)):
                raise ValueError(
                    f"symlink manifest forbidden: {raw_m!r} -> {os.readlink(os.path.normpath(abs_raw_m))!r}"
                )
            manifest_path = m_lex
        else:
            repo_root = Path(__file__).resolve().parent.parent
            check_no_symlink_escape(
                repo_root, "tools/bt10-kernel-patches.json", root_label="repo_root"
            )
            manifest_path = repo_root / "tools" / "bt10-kernel-patches.json"
    except ValueError as exc:
        print(f"ERROR: manifest symlink/escape check failed: {exc}", file=sys.stderr)
        return 1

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
        try:
            check_no_symlink_escape(kernel_dir, "Makefile", root_label="kernel_dir")
        except ValueError as exc:
            print(f"ERROR: kernel-dir Makefile symlink/escape check failed: {exc}", file=sys.stderr)
            return 1
        if not (kernel_dir / "Makefile").is_file():
            print(f"ERROR: kernel-dir missing Makefile: {kernel_dir}", file=sys.stderr)
            return 2

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        print(f"ERROR: failed to parse manifest JSON: {exc}", file=sys.stderr)
        return 1

    if not isinstance(manifest, dict):
        print("ERROR: manifest top-level JSON must be an object", file=sys.stderr)
        return 1

    invariant_errors: List[str] = []
    sha_errors: List[str] = []

    # 0a. Validate top-level manifest metadata strictly (type-safe, reject bool as int)
    raw_sublevel = manifest.get("sublevel_lock")
    if type(raw_sublevel) is not int or raw_sublevel != 294:
        invariant_errors.append(
            f"manifest 'sublevel_lock' must be int 294, got {raw_sublevel!r} ({type(raw_sublevel).__name__})"
        )
        sublevel_lock = 294
    else:
        sublevel_lock = raw_sublevel

    invariants = manifest.get("invariants")
    if not isinstance(invariants, dict):
        invariant_errors.append("manifest 'invariants' must be an object")
        invariants = {}

    for bool_key in ("forbid_export_symbol_delta", "forbid_makefile_sublevel_change"):
        if bool_key in invariants and type(invariants[bool_key]) is not bool:
            invariant_errors.append(
                f"manifest invariants.{bool_key} must be bool, got {invariants[bool_key]!r}"
            )
    forbid_export_tier0 = (
        invariants["forbid_export_symbol_delta"]
        if type(invariants.get("forbid_export_symbol_delta")) is bool
        else True
    )

    raw_patches = manifest.get("patches")
    if not isinstance(raw_patches, list):
        invariant_errors.append("manifest 'patches' must be a list")
        raw_patches = []

    patches: List[dict] = []
    seen_patch_ids: Set[str] = set()
    seen_patch_files: Set[str] = set()
    for idx, entry in enumerate(raw_patches):
        if not isinstance(entry, dict):
            invariant_errors.append(f"manifest patches[{idx}] must be an object")
            continue
        eid = entry.get("id")
        if not isinstance(eid, str) or not eid:
            invariant_errors.append(f"manifest patches[{idx}] 'id' must be non-empty str")
        elif eid in seen_patch_ids:
            invariant_errors.append(f"manifest duplicate patch id: {eid!r}")
        else:
            seen_patch_ids.add(eid)
        pf_val = entry.get("patch_file")
        if isinstance(pf_val, str) and pf_val:
            if pf_val in seen_patch_files:
                invariant_errors.append(
                    f"{eid if isinstance(eid, str) and eid else f'patches[{idx}]'}: duplicate patch_file: {pf_val!r}"
                )
            else:
                seen_patch_files.add(pf_val)
        if "enabled" in entry and type(entry["enabled"]) is not bool:
            invariant_errors.append(
                f"{eid if isinstance(eid, str) and eid else f'patches[{idx}]'}: 'enabled' must be bool"
            )
            continue
        if entry.get("enabled", True):
            patches.append(entry)

    tier0_sources_raw = manifest.get("tier0_sources", [])
    if not isinstance(tier0_sources_raw, list):
        invariant_errors.append("manifest 'tier0_sources' must be a list")
        tier0_sources: List[dict] = []
    else:
        tier0_sources = []
        for idx, se in enumerate(tier0_sources_raw):
            if not isinstance(se, dict):
                invariant_errors.append(f"manifest tier0_sources[{idx}] must be an object")
                continue
            tier0_sources.append(se)

    has_total_patches_meta = False
    if "counts" in manifest:
        counts_obj = manifest["counts"]
        if not isinstance(counts_obj, dict):
            invariant_errors.append("manifest 'counts' must be an object")
        else:
            has_total_patches_meta = True
            cnt_tp = counts_obj.get("total_patches")
            if type(cnt_tp) is not int or cnt_tp != len(patches):
                invariant_errors.append(
                    f"manifest counts.total_patches must be int == {len(patches)}, "
                    f"got {cnt_tp!r} ({type(cnt_tp).__name__})"
                )
            if "tier0_sources" in counts_obj:
                cnt_t0 = counts_obj["tier0_sources"]
                if type(cnt_t0) is not int or cnt_t0 != len(tier0_sources):
                    invariant_errors.append(
                        f"manifest counts.tier0_sources must be int == {len(tier0_sources)}, "
                        f"got {cnt_t0!r} ({type(cnt_t0).__name__})"
                    )
    if "total_patches" in manifest:
        has_total_patches_meta = True
        top_tp = manifest["total_patches"]
        if type(top_tp) is not int or top_tp != len(patches):
            invariant_errors.append(
                f"manifest total_patches must be int == {len(patches)}, "
                f"got {top_tp!r} ({type(top_tp).__name__})"
            )
    if not has_total_patches_meta:
        invariant_errors.append(
            "manifest missing required integer 'counts.total_patches' or 'total_patches'"
        )

    raw_bundle_sha256 = manifest.get("bundle_sha256")
    bundle_sha256_valid = False
    try:
        validate_sha256_hex(raw_bundle_sha256, "manifest.bundle_sha256")
        bundle_sha256_valid = True
    except ValueError as exc:
        sha_errors.append(str(exc))

    raw_bundle_sha8 = manifest.get("bundle_sha8")
    if not isinstance(raw_bundle_sha8, str) or len(raw_bundle_sha8) != 8:
        sha_errors.append(
            f"manifest.bundle_sha8 must be 8-char str, got {raw_bundle_sha8!r}"
        )
    elif bundle_sha256_valid and raw_bundle_sha8 != raw_bundle_sha256[:8]:
        sha_errors.append(
            f"manifest.bundle_sha8 mismatch (got {raw_bundle_sha8!r}, expected {raw_bundle_sha256[:8]!r})"
        )

    # Pre-check kernel Makefile sublevel lock (skipped in --verify-manifest-only mode)
    if not args.verify_manifest_only:
        assert kernel_dir is not None
        ok_mf, mf_errs = check_makefile_sublevel_lock(kernel_dir, sublevel_lock)
        if not ok_mf:
            print(f"ERROR: pre-apply kernel Makefile lock failed: {mf_errs}", file=sys.stderr)
            return 1

    patch_touched_files: Set[str] = set()
    all_declared_patch_files: Set[str] = set()
    all_touched_files: Set[str] = set()
    touched_headers: Set[str] = set()
    loaded_patches: List[Tuple[dict, bytes]] = []
    loaded_tier0_sources: List[Tuple[dict, bytes]] = []
    group_counts: Dict[str, int] = {}
    bundle_lines: List[str] = []

    # 0b. Validate manifest invariants field types and path entries
    for list_field in ("allow_headers", "forbid_files", "forbid_m_module_prefixes"):
        if list_field in invariants:
            val = invariants[list_field]
            if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
                invariant_errors.append(
                    f"invariants.{list_field} must be a list of str"
                )
    for field in ("allow_headers", "forbid_files"):
        items = invariants.get(field, [])
        if isinstance(items, list):
            for item in items:
                try:
                    validate_canonical_relpath(item)
                except ValueError as exc:
                    invariant_errors.append(f"invariants.{field}: {exc}")
    for map_field in ("header_allowlist_by_patch_id", "kbuild_allowlist_by_patch_id"):
        mobj = invariants.get(map_field, {})
        if not isinstance(mobj, dict):
            invariant_errors.append(f"invariants.{map_field} must be an object")
            continue
        for map_pid, path_list in mobj.items():
            if not isinstance(path_list, list):
                invariant_errors.append(
                    f"invariants.{map_field}[{map_pid}] must be a list"
                )
                continue
            for item in path_list:
                try:
                    validate_canonical_relpath(item)
                except ValueError as exc:
                    invariant_errors.append(f"invariants.{map_field}[{map_pid}]: {exc}")

    # 1. Verify canonical paths, repo_root symlink defense, SHA-256, and static invariants for every patch
    for entry in patches:
        eid = entry.get("id", "<unknown>")
        declared_files = entry.get("files")
        if declared_files is not None:
            if not isinstance(declared_files, list):
                invariant_errors.append(f"{eid}: manifest 'files' must be a list")
            else:
                for df in declared_files:
                    try:
                        validate_canonical_relpath(df)
                        all_declared_patch_files.add(df)
                    except ValueError as exc:
                        invariant_errors.append(f"{eid}: manifest 'files' invalid: {exc}")

        pfile_rel = entry.get("patch_file")
        try:
            validate_canonical_relpath(pfile_rel)
        except ValueError as exc:
            invariant_errors.append(f"{eid}: manifest 'patch_file' invalid: {exc}")
            continue
        if "patch" in entry and entry["patch"] is not None:
            try:
                validate_canonical_relpath(entry["patch"])
            except ValueError as exc:
                invariant_errors.append(f"{eid}: manifest 'patch' invalid: {exc}")
                continue

        expected_psha = entry.get("patch_sha256")
        psha_valid = False
        try:
            validate_sha256_hex(expected_psha, f"{eid}.patch_sha256")
            psha_valid = True
        except ValueError as exc:
            sha_errors.append(str(exc))
        if "sha256" in entry and entry["sha256"] is not None:
            try:
                validate_sha256_hex(entry["sha256"], f"{eid}.sha256")
            except ValueError as exc:
                sha_errors.append(str(exc))

        try:
            check_no_symlink_escape(repo_root, pfile_rel, root_label="repo_root")
        except ValueError as exc:
            invariant_errors.append(f"{eid}: patch_file symlink/escape check failed: {exc}")
            continue

        pfile = repo_root / pfile_rel
        if not pfile.is_file():
            sha_errors.append(f"{eid}: missing patch file {pfile_rel}")
            continue
        raw_bytes = pfile.read_bytes()
        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        if not psha_valid:
            continue
        if actual_sha != expected_psha:
            sha_errors.append(
                f"{eid}: SHA-256 mismatch (got {actual_sha}, expected {expected_psha})"
            )
            continue
        bundle_lines.append(f"{eid}:{actual_sha}")
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            invariant_errors.append(
                f"{eid} ({pfile_rel}): invalid UTF-8 encoding: {exc}"
            )
            continue
        touched, errs = parse_diff_files_and_check_invariants(entry, text, invariants)
        if errs:
            invariant_errors.extend(errs)
        for tf in touched:
            patch_touched_files.add(tf)
            all_touched_files.add(tf)
            if tf.endswith(".h"):
                touched_headers.add(tf)
        grp = entry.get("group", "unknown")
        group_counts[grp] = group_counts.get(grp, 0) + 1
        loaded_patches.append((entry, raw_bytes))

    # 2. Verify canonical paths, KABI static invariants, repo_root symlink defense,
    #    SHA-256, UTF-8/control chars, and EXPORT_SYMBOL dual-check for Tier 0 C sources
    forbid_files_set: Set[str] = set(invariants.get("forbid_files", []))
    forbid_m_prefixes_list: List[str] = invariants.get("forbid_m_module_prefixes", [])
    seen_tier0_ids: Set[str] = set()
    seen_tier0_sources: Set[str] = set()
    seen_tier0_dests: Set[str] = set()
    seen_tier0_kos: Set[str] = set()

    for idx, src_entry in enumerate(tier0_sources):
        raw_sid = src_entry.get("id")
        if not isinstance(raw_sid, str) or not raw_sid:
            sid = f"tier0_sources[{idx}]"
            invariant_errors.append(f"{sid}: manifest tier0_sources 'id' must be non-empty str")
        else:
            sid = raw_sid
            if sid in seen_tier0_ids or sid in seen_patch_ids:
                invariant_errors.append(f"{sid}: duplicate tier0_sources id")
            else:
                seen_tier0_ids.add(sid)

        src_path_ok = True
        dest_path_ok = True

        src_rel = src_entry.get("source_file")
        try:
            validate_canonical_relpath(src_rel)
        except ValueError as exc:
            invariant_errors.append(f"{sid}: manifest tier0_sources 'source_file' invalid: {exc}")
            src_path_ok = False
        else:
            if src_rel in seen_tier0_sources:
                invariant_errors.append(
                    f"{sid}: duplicate tier0_sources source_file: {src_rel!r}"
                )
            else:
                seen_tier0_sources.add(src_rel)

        dest_rel = src_entry.get("dest_relpath")
        try:
            validate_canonical_relpath(dest_rel)
        except ValueError as exc:
            invariant_errors.append(f"{sid}: manifest tier0_sources 'dest_relpath' invalid: {exc}")
            dest_path_ok = False
        else:
            if dest_rel in seen_tier0_dests:
                invariant_errors.append(
                    f"{sid}: duplicate tier0_sources dest_relpath: {dest_rel!r}"
                )
            else:
                seen_tier0_dests.add(dest_rel)

        mod_ko = src_entry.get("module_ko")
        try:
            validate_canonical_relpath(mod_ko)
        except ValueError as exc:
            invariant_errors.append(f"{sid}: manifest tier0_sources 'module_ko' invalid: {exc}")
        else:
            if mod_ko in seen_tier0_kos:
                invariant_errors.append(
                    f"{sid}: duplicate tier0_sources module_ko: {mod_ko!r}"
                )
            else:
                seen_tier0_kos.add(mod_ko)

        for opt_key in ("src", "dst", "dest", "target"):
            if opt_key in src_entry and src_entry[opt_key] is not None:
                try:
                    validate_canonical_relpath(src_entry[opt_key])
                except ValueError as exc:
                    invariant_errors.append(f"{sid}: manifest tier0_sources '{opt_key}' invalid: {exc}")

        if dest_path_ok:
            if dest_rel in forbid_files_set:
                invariant_errors.append(
                    f"{sid}: tier0_sources dest_relpath targets forbidden file: {dest_rel}"
                )
            if is_kbuild_file(dest_rel):
                invariant_errors.append(
                    f"{sid}: tier0_sources dest_relpath targets kbuild file (forbidden): {dest_rel}"
                )
            if dest_rel.endswith(".h") or dest_rel.startswith("include/") or "/include/" in dest_rel:
                invariant_errors.append(
                    f"{sid}: tier0_sources dest_relpath targets header path (forbidden): {dest_rel}"
                )
            if not dest_rel.endswith(".c"):
                invariant_errors.append(
                    f"{sid}: tier0_sources dest_relpath must end with '.c': {dest_rel}"
                )
            for pref in forbid_m_prefixes_list:
                if dest_rel == pref or dest_rel.startswith(pref):
                    invariant_errors.append(
                        f"{sid}: tier0_sources dest_relpath targets frozen =m module prefix (forbidden): {dest_rel}"
                    )
            if dest_rel in patch_touched_files or dest_rel in all_declared_patch_files:
                invariant_errors.append(
                    f"{sid}: tier0_sources dest_relpath overlaps with patch-modified file: {dest_rel}"
                )
            all_touched_files.add(dest_rel)

        expected_ssha = src_entry.get("sha256")
        ssha_valid = False
        try:
            validate_sha256_hex(expected_ssha, f"{sid}.sha256")
            ssha_valid = True
        except ValueError as exc:
            sha_errors.append(str(exc))

        if not src_path_ok:
            continue

        try:
            check_no_symlink_escape(repo_root, src_rel, root_label="repo_root")
        except ValueError as exc:
            invariant_errors.append(f"{sid}: source_file symlink/escape check failed: {exc}")
            continue

        sfile = repo_root / src_rel
        if not sfile.is_file():
            sha_errors.append(f"{sid}: missing source {src_rel}")
            continue
        raw_src_bytes = sfile.read_bytes()
        actual_sha = hashlib.sha256(raw_src_bytes).hexdigest()
        if ssha_valid and actual_sha != expected_ssha:
            sha_errors.append(
                f"{sid}: SHA-256 mismatch (got {actual_sha}, expected {expected_ssha})"
            )

        try:
            src_text = raw_src_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            invariant_errors.append(
                f"{sid} ({src_rel}): invalid UTF-8 encoding in tier0 source: {exc}"
            )
            src_text = None

        if src_text is not None:
            bad_ctrls = sorted({m.group(0) for m in FORBIDDEN_CTRL_RE.finditer(src_text)})
            if bad_ctrls:
                invariant_errors.append(
                    f"{sid} ({src_rel}): forbidden control/non-LF character(s) in tier0 source: "
                    f"{[repr(c) for c in bad_ctrls]}"
                )
            if BARE_CR_RE.search(src_text):
                invariant_errors.append(
                    f"{sid} ({src_rel}): forbidden bare CR ('\\r') in tier0 source"
                )
            if forbid_export_tier0:
                raw_exp = EXPORT_SYMBOL_RE.search(src_text)
                stripped_src = strip_c_comments_and_continuations(src_text)
                stripped_exp = EXPORT_SYMBOL_RE.search(stripped_src)
                if raw_exp or stripped_exp:
                    hit = raw_exp.group(0) if raw_exp else stripped_exp.group(0)
                    invariant_errors.append(
                        f"{sid} ({src_rel}): forbidden {hit} in tier0 source (EXPORT_SYMBOL delta forbidden)"
                    )

        if ssha_valid and actual_sha == expected_ssha:
            bundle_lines.append(f"{sid}:{actual_sha}")
            loaded_tier0_sources.append((src_entry, raw_src_bytes))

    # 2b. Recompute & verify manifest bundle_sha256 (and bundle_sha8) over all verified artifacts
    if not sha_errors and not invariant_errors:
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

    # 2c. Symlink escape pre-check across all patch targets and tier0_sources destinations,
    #     plus no-overwrite check for tier0_sources destinations.
    symlink_errors: List[str] = []
    target_paths_to_check: Set[str] = set(all_touched_files)
    target_paths_to_check.add("Makefile")
    for src_entry in tier0_sources:
        target_paths_to_check.add(src_entry["dest_relpath"])
    for rel in sorted(target_paths_to_check):
        try:
            check_no_symlink_escape(kernel_dir, rel, root_label="kernel_dir")
        except ValueError as exc:
            symlink_errors.append(f"kernel_dir target '{rel}': {exc}")
    real_kdir = os.path.realpath(str(kernel_dir))
    for src_entry in tier0_sources:
        dest_rel = src_entry["dest_relpath"]
        dest_parts = dest_rel.split("/")
        for i in range(1, len(dest_parts)):
            anc_abs = os.path.join(real_kdir, *dest_parts[:i])
            if os.path.lexists(anc_abs) and not os.path.isdir(anc_abs):
                symlink_errors.append(
                    f"{src_entry['id']}: tier0_sources destination parent is not a directory: "
                    f"'{'/'.join(dest_parts[:i])}'"
                )
                break
        dest_abs = os.path.join(real_kdir, dest_rel)
        if os.path.lexists(dest_abs):
            symlink_errors.append(
                f"{src_entry['id']}: tier0_sources destination already exists in kernel_dir "
                f"(overwrite forbidden): '{dest_rel}'"
            )
    if symlink_errors:
        for e in symlink_errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1

    # 3. Verify sequential 0-reject / 0-fuzz apply
    apply_failures: List[str] = []
    applied_count = 0

    if args.check_only:
        with tempfile.TemporaryDirectory(prefix="bt10_patch_chk_") as tmpdir:
            tmp_path = Path(tmpdir)
            missing_targets = copy_touched_subset(kernel_dir, tmp_path, patch_touched_files)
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
            for src_entry, raw_src_bytes in loaded_tier0_sources:
                try:
                    check_no_symlink_escape(
                        repo_root, src_entry["source_file"], root_label="repo_root"
                    )
                    check_no_symlink_escape(
                        kernel_dir, src_entry["dest_relpath"], root_label="kernel_dir"
                    )
                except ValueError as exc:
                    apply_failures.append(f"{src_entry['id']}: {exc}")
                    break
                dfile = Path(real_kdir) / src_entry["dest_relpath"]
                if os.path.lexists(str(dfile)):
                    apply_failures.append(
                        f"{src_entry['id']}: tier0_sources destination already exists "
                        f"(overwrite forbidden): {src_entry['dest_relpath']}"
                    )
                    break
                dfile.parent.mkdir(parents=True, exist_ok=True)
                open_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
                if hasattr(os, "O_NOFOLLOW"):
                    open_flags |= os.O_NOFOLLOW
                try:
                    fd = os.open(str(dfile), open_flags, 0o644)
                except OSError as exc:
                    apply_failures.append(
                        f"{src_entry['id']}: atomic create failed for {src_entry['dest_relpath']}: {exc}"
                    )
                    break
                try:
                    with os.fdopen(fd, "wb") as out_fh:
                        out_fh.write(raw_src_bytes)
                except OSError as exc:
                    apply_failures.append(
                        f"{src_entry['id']}: write failed for {src_entry['dest_relpath']}: {exc}"
                    )
                    break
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
