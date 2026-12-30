#!/usr/bin/env python3
"""BT10 asus-2026.22 deterministic kernel patch preflight & applier.

Pure Python 3 standard library implementation. Verifies closed JSON schema,
SHA-256 integrity, and strict KABI static invariants across all Tier 1 + Tier 0
kernel patches and Tier 0 standalone C sources, validates sequential zero-reject /
zero-fuzz application with `git apply`, copies Tier 0 standalone C sources, and
verifies `SUBLEVEL = 294` lock.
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
SHA8_HEX_RE = re.compile(r"^[0-9a-f]{8}$", re.ASCII)
FORBIDDEN_EXPORT_RE = re.compile(
    r"(?:EXPORT_(?:UNUSED_)?SYMBOL|__ksymtab|ksymtab_strings|kcrctab)",
    re.ASCII,
)
FORBIDDEN_PASTE_RE = re.compile(
    r"(?:EXPORT|SYMBOL|ksymtab|kcrctab)\s*##|##\s*(?:EXPORT|SYMBOL|ksymtab|kcrctab)",
    re.ASCII,
)
C_CONTINUATION_RE = re.compile(r"(?:\\|\?\?/)[ \t]*\r?\n", re.ASCII)
TOKEN_PASTE_COLLAPSE_RE = re.compile(r"[ \t]*##[ \t]*", re.ASCII)
STRLIT_CONCAT_RE = re.compile(r'"[ \t\r\n]*"', re.ASCII)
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

KBUILD_EXACT_NAMES = frozenset({
    "makefile",
    "kconfig",
    "kbuild",
    "gnumakefile",
    "build",
})
KBUILD_PREFIXES = tuple(
    f"{name}{sep}"
    for name in sorted(KBUILD_EXACT_NAMES)
    for sep in (".", "-", "_")
)
KBUILD_SUFFIXES = (".include", ".mk", ".mak", ".lds", ".lds.s")

FORBIDDEN_C_DIR_PREFIXES = (
    "scripts/",
    "tools/",
    "documentation/",
    "samples/",
    "certs/",
    "usr/",
    "firmware/",
    "include/",
)

MANIFEST_REQUIRED_KEYS = frozenset({
    "schema_version",
    "target_firmware",
    "base_kernel",
    "sublevel_lock",
    "frozen_ko_count",
    "kpatch_tag",
    "bundle_sha256",
    "bundle_sha8",
    "counts",
    "invariants",
    "tier0_sources",
    "patches",
})
MANIFEST_ALLOWED_KEYS = MANIFEST_REQUIRED_KEYS

COUNTS_REQUIRED_KEYS = frozenset({
    "tier1_lts",
    "tier1_post419",
    "tier1_fq",
    "tier0_cc",
    "total_patches",
    "tier0_sources",
    "unique_cves",
})
COUNTS_ALLOWED_KEYS = COUNTS_REQUIRED_KEYS

INVARIANTS_REQUIRED_KEYS = frozenset({
    "allow_headers",
    "header_allowlist_by_patch_id",
    "kbuild_allowlist_by_patch_id",
    "forbid_files",
    "forbid_makefile_sublevel_change",
    "forbid_export_symbol_delta",
    "forbid_existing_ko_source_change",
    "forbid_m_module_prefixes",
})
INVARIANTS_ALLOWED_KEYS = INVARIANTS_REQUIRED_KEYS
INVARIANTS_REQUIRED_TRUE_BOOLS = (
    "forbid_makefile_sublevel_change",
    "forbid_export_symbol_delta",
    "forbid_existing_ko_source_change",
)

PATCH_REQUIRED_KEYS = frozenset({
    "id",
    "group",
    "patch_file",
    "patch_sha256",
    "files",
    "enabled",
    "apply_mode",
    "cves",
    "cvss",
    "subject",
    "subsystem",
})
PATCH_ALLOWED_KEYS = PATCH_REQUIRED_KEYS | frozenset({
    "stable_sha",
    "stable_version",
    "upstream_sha",
    "allowed_headers",
    "allow_kbuild_wiring",
})
VALID_PATCH_GROUPS = frozenset({
    "tier1-lts",
    "tier1-post419",
    "tier1-fq",
    "tier0-cc",
})
GROUP_TO_COUNT_KEY = {
    "tier1-lts": "tier1_lts",
    "tier1-post419": "tier1_post419",
    "tier1-fq": "tier1_fq",
    "tier0-cc": "tier0_cc",
}

TIER0_SOURCE_REQUIRED_KEYS = frozenset({
    "id",
    "name",
    "source_file",
    "dest_relpath",
    "sha256",
    "upstream_ref",
    "module_ko",
    "kconfig",
})
TIER0_SOURCE_ALLOWED_KEYS = TIER0_SOURCE_REQUIRED_KEYS


class DuplicateJSONKeyError(ValueError):
    """Raised when a JSON object contains duplicate keys."""


def _reject_json_constant(token: str) -> None:
    raise ValueError(f"non-standard JSON constant forbidden: {token!r}")


def load_json_no_duplicates(raw_text: str) -> object:
    """Parse JSON strictly rejecting duplicate object keys and NaN/Infinity constants."""

    def _object_pairs_hook(pairs: List[Tuple[str, object]]) -> dict:
        obj: dict = {}
        for k, v in pairs:
            if k in obj:
                raise DuplicateJSONKeyError(f"duplicate JSON object key: {k!r}")
            obj[k] = v
        return obj

    return json.loads(
        raw_text,
        object_pairs_hook=_object_pairs_hook,
        parse_constant=_reject_json_constant,
    )


def _is_nonempty_ascii_token(val: object) -> bool:
    return type(val) is str and bool(val) and all(0x21 <= ord(ch) <= 0x7E for ch in val)


def _is_nonempty_printable_ascii(val: object) -> bool:
    return (
        type(val) is str
        and bool(val.strip())
        and all(0x20 <= ord(ch) <= 0x7E for ch in val)
    )


def _check_closed_keys(
    obj: dict,
    required: frozenset,
    allowed: frozenset,
    label: str,
    errors: List[str],
) -> Tuple[List[str], List[str]]:
    keys = set(obj.keys())
    missing = sorted(required - keys)
    extra = sorted(keys - allowed)
    if missing:
        errors.append(f"{label}: missing required key(s): {missing}")
    if extra:
        errors.append(f"{label}: unknown extra key(s) forbidden: {extra}")
    return missing, extra


def validate_canonical_relpath(p: object) -> str:
    """Validate that p is a strictly canonical printable-ASCII POSIX relative path."""
    if type(p) is not str or not p:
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


def validate_canonical_prefix(p: object) -> str:
    """Validate canonical POSIX relative path or directory prefix (optional single trailing '/')."""
    if type(p) is not str or not p:
        raise ValueError(f"non-canonical prefix (must be non-empty str): {p!r}")
    if p.endswith("/"):
        body = p[:-1]
        if not body or body.endswith("/"):
            raise ValueError(f"non-canonical prefix (invalid trailing slash): {p!r}")
        validate_canonical_relpath(body)
        return p
    validate_canonical_relpath(p)
    return p


def is_kbuild_file(relpath: str) -> bool:
    """Return True if relpath targets any Kbuild / Makefile / Kconfig / GNUmakefile / build / linker file."""
    base_low = posixpath.basename(relpath).lower()
    return (
        base_low in KBUILD_EXACT_NAMES
        or base_low.startswith(KBUILD_PREFIXES)
        or base_low.endswith(KBUILD_SUFFIXES)
    )


def validate_sha256_hex(val: object, label: str) -> str:
    """Validate that val is strictly a 64-char lowercase ASCII hexadecimal SHA-256 string."""
    if type(val) is not str or not SHA256_HEX_RE.fullmatch(val):
        raise ValueError(
            f"{label}: must be 64-char lowercase ASCII hex sha256 str, got {val!r}"
        )
    return val


def validate_sha8_hex(val: object, label: str) -> str:
    """Validate that val is strictly an 8-char lowercase ASCII hexadecimal SHA prefix."""
    if type(val) is not str or not SHA8_HEX_RE.fullmatch(val):
        raise ValueError(
            f"{label}: must be 8-char lowercase ASCII hex str, got {val!r}"
        )
    return val


def splice_c_continuations(text: str) -> str:
    """Collapse C backslash-newline and trigraph '??/'-newline line continuations."""
    prev: Optional[str] = None
    cur = text
    while cur != prev:
        prev = cur
        cur = C_CONTINUATION_RE.sub("", cur)
    return cur


def strip_c_comments_and_continuations(src_text: str) -> str:
    """Expand C line continuations (\\ and ??/), then strip // and /*...*/ comments.

    String and character literals immediately terminate on unescaped '\\n' so
    unmatched quotes in skipped #if 0 blocks cannot desynchronize comment stripping.
    Block comments /*...*/ are deleted without inserting spaces so split tokens
    such as EXPORT_/*...*/SYMBOL recombine for detection.
    """
    joined = splice_c_continuations(src_text)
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
        elif ch == "/" and nxt == "/":
            i += 2
            while i < n and joined[i] != "\n":
                i += 1
            if i < n and joined[i] == "\n":
                out.append("\n")
                i += 1
        elif ch in ('"', "'"):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                c = joined[i]
                if c == "\n":
                    out.append(c)
                    i += 1
                    break
                out.append(c)
                i += 1
                if c == "\\" and i < n:
                    nxt_c = joined[i]
                    out.append(nxt_c)
                    i += 1
                    if nxt_c == "\n":
                        break
                elif c == quote:
                    break
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _collapse_paste_and_strlit(text: str) -> str:
    """Collapse C preprocessor token-pasting '##' and adjacent string literal concatenation."""
    collapsed = TOKEN_PASTE_COLLAPSE_RE.sub("", text)
    return STRLIT_CONCAT_RE.sub("", collapsed)


def export_match_counts(text: str) -> Tuple[int, ...]:
    """Compute forbidden export/ksymtab/paste match counts across all three views.

    View A: raw text.
    View B: pure continuation-spliced text (zero quote/comment lexer state).
    View C: continuation-spliced + comment-stripped text.
    """
    views = (
        text,
        splice_c_continuations(text),
        strip_c_comments_and_continuations(text),
    )
    counts: List[int] = []
    for view in views:
        counts.append(len(FORBIDDEN_EXPORT_RE.findall(view)))
        counts.append(len(FORBIDDEN_PASTE_RE.findall(view)))
        counts.append(len(FORBIDDEN_EXPORT_RE.findall(_collapse_paste_and_strlit(view))))
    return tuple(counts)


def find_forbidden_export_hit(text: str) -> Optional[str]:
    """Return a short diagnostic token if any of Views A/B/C hits export/ksymtab/paste rules."""
    views = (
        ("raw", text),
        ("spliced", splice_c_continuations(text)),
        ("stripped", strip_c_comments_and_continuations(text)),
    )
    for vname, view in views:
        m_exp = FORBIDDEN_EXPORT_RE.search(view)
        if m_exp:
            return f"{vname}:{m_exp.group(0)}"
        m_paste = FORBIDDEN_PASTE_RE.search(view)
        if m_paste:
            return f"{vname}:paste:{m_paste.group(0)}"
        m_coll = FORBIDDEN_EXPORT_RE.search(_collapse_paste_and_strlit(view))
        if m_coll:
            return f"{vname}:pasted:{m_coll.group(0)}"
    return None


def contains_forbidden_export(text: str) -> bool:
    """Return True if any of Views A/B/C detects a forbidden export, ksymtab, or paste token."""
    return find_forbidden_export_hit(text) is not None


def check_patch_target_allowed(
    pid: str,
    relpath: str,
    global_allow_headers: Set[str],
    patch_allow_headers: Set[str],
    patch_allow_kbuild: Set[str],
    forbid_files_low: Set[str],
    forbid_m_prefixes_low: List[str],
) -> List[str]:
    """Enforce 100% closed 3-branch whitelist for any patch target file."""
    errs: List[str] = []
    rel_low = relpath.lower()

    if rel_low in forbid_files_low:
        errs.append(f"{pid}: forbidden file modified: {relpath}")

    for pref in forbid_m_prefixes_low:
        if rel_low == pref or rel_low.startswith(pref):
            errs.append(f"{pid}: frozen =m module source path forbidden: {relpath}")
            break

    # Branch 1: Explicit kbuild allowlist
    if is_kbuild_file(relpath):
        if rel_low == "makefile" or relpath not in patch_allow_kbuild:
            errs.append(
                f"{pid}: build file '{relpath}' not permitted by kbuild allowlist"
            )
        return errs

    # Branch 2: Explicit header allowlist
    if rel_low.endswith(".h"):
        if (
            not relpath.endswith(".h")
            or relpath not in global_allow_headers
            or relpath not in patch_allow_headers
        ):
            errs.append(
                f"{pid}: header file '{relpath}' not permitted by allowlist"
            )
        return errs

    # Branch 3: Permitted kernel C implementation file
    if relpath.endswith(".c"):
        parts = relpath.split("/")
        parts_low = [seg.lower() for seg in parts]
        if len(parts) < 2 or len(parts[-1]) <= 2:
            errs.append(
                f"{pid}: C source path '{relpath}' forbidden at kernel root (closed whitelist)"
            )
        elif rel_low.startswith(FORBIDDEN_C_DIR_PREFIXES) or "include" in parts_low[:-1]:
            errs.append(
                f"{pid}: C source path '{relpath}' targets forbidden directory (closed whitelist)"
            )
        elif parts_low[0] == "arch" and "boot" in parts_low[1:]:
            errs.append(
                f"{pid}: C source path '{relpath}' targets forbidden arch/*/boot directory (closed whitelist)"
            )
        return errs

    # Closed default: reject every other file type (.S, .sh, .txt, defconfig, uppercase .C, etc.)
    errs.append(
        f"{pid}: file '{relpath}' rejected by closed target whitelist "
        f"(only allowlisted kbuild/.h or permitted kernel .c files allowed)"
    )
    return errs


def check_tier0_dest_allowed(
    sid: str,
    dest_rel: str,
    forbid_files_low: Set[str],
    forbid_m_prefixes_low: List[str],
) -> List[str]:
    """Enforce closed single-level net/ipv4/<name>.c whitelist for tier0_sources[].dest_relpath."""
    errs: List[str] = []
    dest_low = dest_rel.lower()
    if dest_low in forbid_files_low:
        errs.append(
            f"{sid}: tier0_sources dest_relpath targets forbidden file: {dest_rel}"
        )
    if is_kbuild_file(dest_rel):
        errs.append(
            f"{sid}: tier0_sources dest_relpath targets kbuild file (forbidden): {dest_rel}"
        )
    if dest_low.endswith(".h") or dest_low.startswith("include/") or "/include/" in dest_low:
        errs.append(
            f"{sid}: tier0_sources dest_relpath targets header path (forbidden): {dest_rel}"
        )
    for pref in forbid_m_prefixes_low:
        if dest_low == pref or dest_low.startswith(pref):
            errs.append(
                f"{sid}: tier0_sources dest_relpath targets frozen =m module prefix (forbidden): {dest_rel}"
            )
            break
    parts = dest_rel.split("/")
    if (
        len(parts) != 3
        or parts[0] != "net"
        or parts[1] != "ipv4"
        or not parts[2].endswith(".c")
        or len(parts[2]) <= 2
    ):
        errs.append(
            f"{sid}: tier0_sources dest_relpath must be a single-level canonical "
            f"'net/ipv4/<name>.c' file (closed whitelist), got {dest_rel!r}"
        )
    return errs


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
    raw_pid = patch_entry.get("id") if type(patch_entry) is dict else None
    pid = raw_pid if type(raw_pid) is str and raw_pid else "<missing-id>"
    raw_pfile = patch_entry.get("patch_file") if type(patch_entry) is dict else None
    pfile = raw_pfile if type(raw_pfile) is str and raw_pfile else "<missing-patch_file>"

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
    inv_dict = invariants if type(invariants) is dict else {}
    raw_allow_headers = inv_dict.get("allow_headers")
    global_allow_headers: Set[str] = (
        {x for x in raw_allow_headers if type(x) is str}
        if type(raw_allow_headers) is list
        else set()
    )
    raw_hdr_map = inv_dict.get("header_allowlist_by_patch_id")
    raw_patch_hdrs = raw_hdr_map.get(pid) if type(raw_hdr_map) is dict else None
    patch_allow_headers: Set[str] = (
        {x for x in raw_patch_hdrs if type(x) is str}
        if type(raw_patch_hdrs) is list
        else set()
    )
    raw_kb_map = inv_dict.get("kbuild_allowlist_by_patch_id")
    raw_patch_kb = raw_kb_map.get(pid) if type(raw_kb_map) is dict else None
    patch_allow_kbuild: Set[str] = (
        {x for x in raw_patch_kb if type(x) is str}
        if type(raw_patch_kb) is list
        else set()
    )
    raw_forbid_files = inv_dict.get("forbid_files")
    forbid_files_low: Set[str] = (
        {x.lower() for x in raw_forbid_files if type(x) is str}
        if type(raw_forbid_files) is list
        else set()
    )
    forbid_files_low.add("makefile")
    raw_forbid_m = inv_dict.get("forbid_m_module_prefixes")
    forbid_m_prefixes_low: List[str] = (
        [x.lower() for x in raw_forbid_m if type(x) is str]
        if type(raw_forbid_m) is list
        else []
    )

    def check_touched_pair(fa: str, fb: str) -> None:
        canonical_ok = True
        for side, path_val in (("a", fa), ("b", fb)):
            try:
                validate_canonical_relpath(path_val)
            except ValueError as exc:
                errors.append(f"{pid}: unsafe path '{side}/{path_val}': {exc}")
                canonical_ok = False
        if fa != fb:
            errors.append(f"{pid}: rename/mismatch forbidden: {fa} -> {fb}")
        touched.append(fa)
        if canonical_ok:
            errors.extend(
                check_patch_target_allowed(
                    pid,
                    fa,
                    global_allow_headers,
                    patch_allow_headers,
                    patch_allow_kbuild,
                    forbid_files_low,
                    forbid_m_prefixes_low,
                )
            )

    def check_hunk_export_streams(file_label: str, ops: List[Tuple[str, str]]) -> None:
        if not ops:
            return
        plus_blocks: List[str] = []
        minus_blocks: List[str] = []
        ctx_blocks: List[str] = []
        old_lines: List[str] = []
        new_lines: List[str] = []
        has_plus = False
        has_minus = False
        cur_op = ""
        cur_buf: List[str] = []

        for op, body in ops:
            if op != cur_op:
                if cur_buf:
                    joined_blk = "\n".join(cur_buf)
                    if cur_op == "+":
                        plus_blocks.append(joined_blk)
                    elif cur_op == "-":
                        minus_blocks.append(joined_blk)
                    elif cur_op == " ":
                        ctx_blocks.append(joined_blk)
                cur_op = op
                cur_buf = [body]
            else:
                cur_buf.append(body)

            if op == " ":
                old_lines.append(body)
                new_lines.append(body)
            elif op == "-":
                has_minus = True
                old_lines.append(body)
            elif op == "+":
                has_plus = True
                new_lines.append(body)

        if cur_buf:
            joined_blk = "\n".join(cur_buf)
            if cur_op == "+":
                plus_blocks.append(joined_blk)
            elif cur_op == "-":
                minus_blocks.append(joined_blk)
            elif cur_op == " ":
                ctx_blocks.append(joined_blk)

        for blk in plus_blocks:
            hit = find_forbidden_export_hit(blk)
            if hit is not None:
                errors.append(
                    f"{pid} ({file_label}): EXPORT_SYMBOL delta forbidden in added block ({hit})"
                )
        for blk in minus_blocks:
            hit = find_forbidden_export_hit(blk)
            if hit is not None:
                errors.append(
                    f"{pid} ({file_label}): EXPORT_SYMBOL delta forbidden in removed block ({hit})"
                )

        old_counts = export_match_counts("\n".join(old_lines))
        new_counts = export_match_counts("\n".join(new_lines))
        zero_counts = (0,) * len(old_counts)
        if ctx_blocks:
            ctx_counts = tuple(
                sum(vals) for vals in zip(*(export_match_counts(cb) for cb in ctx_blocks))
            )
        else:
            ctx_counts = zero_counts

        if new_counts != old_counts:
            errors.append(
                f"{pid} ({file_label}): EXPORT_SYMBOL delta forbidden across hunk stream "
                f"(old_counts={old_counts}, new_counts={new_counts})"
            )
        elif has_plus and new_counts != ctx_counts:
            errors.append(
                f"{pid} ({file_label}): EXPORT_SYMBOL delta forbidden in hunk new stream "
                f"(ctx_counts={ctx_counts}, new_counts={new_counts})"
            )
        elif has_minus and old_counts != ctx_counts:
            errors.append(
                f"{pid} ({file_label}): EXPORT_SYMBOL delta forbidden in hunk old stream "
                f"(ctx_counts={ctx_counts}, old_counts={old_counts})"
            )

    # Strict closed-loop whitelist state machine over pure-LF lines (1:1 with git apply 0x0a).
    # Export and SUBLEVEL guards are unconditionally active regardless of manifest tampering.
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
    hunk_ops: List[Tuple[str, str]] = []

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
                    hunk_ops.append((" ", line[1:]))
                in_kconfig_help = False
                kconfig_help_hdr_indent = -1
                kconfig_help_body_indent = -1
                if rem_old == 0 and rem_new == 0:
                    check_hunk_export_streams(cur_fa, hunk_ops)
                    hunk_ops = []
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
                    hunk_ops.append(("-", line[1:]))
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
                    hunk_ops.append(("+", line[1:]))
            else:
                errors.append(
                    f"{pid} ({cur_fa}): malformed unified diff hunk line: {line!r}"
                )
                check_hunk_export_streams(cur_fa, hunk_ops)
                hunk_ops = []
                allow_no_newline = False
                rem_old = 0
                rem_new = 0
                in_kconfig_help = False
                kconfig_help_hdr_indent = -1
                kconfig_help_body_indent = -1
                continue

            body = line[1:]
            line_exp_hit = find_forbidden_export_hit(body)
            if line_exp_hit is not None:
                errors.append(
                    f"{pid} ({cur_fa}): EXPORT_SYMBOL delta forbidden ({line_exp_hit}): {line.strip()}"
                )
            if cur_fa.lower() == "makefile" and "SUBLEVEL" in body:
                errors.append(
                    f"{pid}: Makefile SUBLEVEL change forbidden: {line.strip()}"
                )
            if cur_fa.lower() == "net/ipv4/makefile" and MAKEFILE_BBR_RE.search(body):
                errors.append(
                    f"{pid}: must not modify existing CONFIG_TCP_CONG_BBR line: {line.strip()}"
                )
            if cur_fa.lower() == "net/ipv4/kconfig":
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
            if rem_old == 0 and rem_new == 0:
                check_hunk_export_streams(cur_fa, hunk_ops)
                hunk_ops = []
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
            hunk_ops = []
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
                hunk_ops = []
                in_kconfig_help = False
                kconfig_help_hdr_indent = -1
                kconfig_help_body_indent = -1
            continue

        errors.append(
            f"{pid} ({cur_fa}): unexpected line outside unified diff hunk: {line!r}"
        )

    if hunk_ops:
        check_hunk_export_streams(cur_fa, hunk_ops)
        hunk_ops = []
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

    declared_files = patch_entry.get("files") if type(patch_entry) is dict else None
    if declared_files is not None:
        if type(declared_files) is not list:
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


def _run_main() -> int:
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
        manifest = load_json_no_duplicates(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: failed to parse manifest JSON: {exc}", file=sys.stderr)
        return 1

    if type(manifest) is not dict:
        print("ERROR: manifest top-level JSON must be an object", file=sys.stderr)
        return 1

    invariant_errors: List[str] = []
    sha_errors: List[str] = []

    # 0a. Closed top-level manifest schema & strict Python type validation
    _check_closed_keys(
        manifest,
        MANIFEST_REQUIRED_KEYS,
        MANIFEST_ALLOWED_KEYS,
        "manifest",
        invariant_errors,
    )

    raw_schema_version = manifest.get("schema_version")
    if type(raw_schema_version) is not int or raw_schema_version != 1:
        invariant_errors.append(
            f"manifest 'schema_version' must be int 1, got {raw_schema_version!r} ({type(raw_schema_version).__name__})"
        )

    raw_target_fw = manifest.get("target_firmware")
    if not _is_nonempty_ascii_token(raw_target_fw):
        invariant_errors.append(
            f"manifest 'target_firmware' must be non-empty canonical ASCII str, got {raw_target_fw!r}"
        )

    raw_base_kernel = manifest.get("base_kernel")
    if type(raw_base_kernel) is not str or raw_base_kernel != "4.19.294":
        invariant_errors.append(
            f"manifest 'base_kernel' must be '4.19.294', got {raw_base_kernel!r}"
        )

    raw_sublevel = manifest.get("sublevel_lock")
    if type(raw_sublevel) is not int or raw_sublevel != 294:
        invariant_errors.append(
            f"manifest 'sublevel_lock' must be int 294, got {raw_sublevel!r} ({type(raw_sublevel).__name__})"
        )
        sublevel_lock = 294
    else:
        sublevel_lock = raw_sublevel

    raw_frozen_ko = manifest.get("frozen_ko_count")
    if type(raw_frozen_ko) is not int or raw_frozen_ko != 136:
        invariant_errors.append(
            f"manifest 'frozen_ko_count' must be int 136, got {raw_frozen_ko!r} ({type(raw_frozen_ko).__name__})"
        )

    raw_kpatch_tag = manifest.get("kpatch_tag")
    if not _is_nonempty_ascii_token(raw_kpatch_tag):
        invariant_errors.append(
            f"manifest 'kpatch_tag' must be non-empty canonical ASCII str, got {raw_kpatch_tag!r}"
        )

    raw_bundle_sha256 = manifest.get("bundle_sha256")
    bundle_sha256_valid = False
    try:
        validate_sha256_hex(raw_bundle_sha256, "manifest.bundle_sha256")
        bundle_sha256_valid = True
    except ValueError as exc:
        sha_errors.append(str(exc))

    raw_bundle_sha8 = manifest.get("bundle_sha8")
    try:
        validate_sha8_hex(raw_bundle_sha8, "manifest.bundle_sha8")
    except ValueError as exc:
        sha_errors.append(str(exc))
    else:
        if bundle_sha256_valid and raw_bundle_sha8 != raw_bundle_sha256[:8]:
            sha_errors.append(
                f"manifest.bundle_sha8 mismatch (got {raw_bundle_sha8!r}, expected {raw_bundle_sha256[:8]!r})"
            )

    raw_patches = manifest.get("patches")
    if type(raw_patches) is not list:
        invariant_errors.append("manifest 'patches' must be a list")
        raw_patches = []
    elif len(raw_patches) == 0:
        invariant_errors.append("manifest 'patches' must be non-empty")

    raw_tier0_sources = manifest.get("tier0_sources")
    if type(raw_tier0_sources) is not list:
        invariant_errors.append("manifest 'tier0_sources' must be a list")
        raw_tier0_sources = []

    raw_invariants = manifest.get("invariants")
    if type(raw_invariants) is not dict:
        invariant_errors.append("manifest 'invariants' must be an object")
        invariants: dict = {}
    else:
        invariants = raw_invariants
        _check_closed_keys(
            invariants,
            INVARIANTS_REQUIRED_KEYS,
            INVARIANTS_ALLOWED_KEYS,
            "manifest.invariants",
            invariant_errors,
        )

    # 0b. Strict validation of invariants booleans and path/prefix lists
    for bool_key in INVARIANTS_REQUIRED_TRUE_BOOLS:
        if bool_key in invariants:
            bval = invariants[bool_key]
            if type(bval) is not bool or bval is not True:
                invariant_errors.append(
                    f"manifest invariants.{bool_key} must be bool True, got {bval!r} ({type(bval).__name__})"
                )

    allow_headers_set: Set[str] = set()
    allow_headers_low: Set[str] = set()
    if "allow_headers" in invariants:
        ah_val = invariants["allow_headers"]
        if type(ah_val) is not list:
            invariant_errors.append("invariants.allow_headers must be a list of str")
        else:
            for item in ah_val:
                try:
                    validate_canonical_relpath(item)
                except ValueError as exc:
                    invariant_errors.append(f"invariants.allow_headers: {exc}")
                    continue
                if not item.endswith(".h") or is_kbuild_file(item):
                    invariant_errors.append(
                        f"invariants.allow_headers: entry must be non-kbuild '.h' path: {item!r}"
                    )
                    continue
                item_low = item.lower()
                if item_low in allow_headers_low:
                    invariant_errors.append(
                        f"invariants.allow_headers: duplicate entry: {item!r}"
                    )
                    continue
                allow_headers_set.add(item)
                allow_headers_low.add(item_low)

    forbid_files_low: Set[str] = {"makefile"}
    if "forbid_files" in invariants:
        ff_val = invariants["forbid_files"]
        if type(ff_val) is not list:
            invariant_errors.append("invariants.forbid_files must be a list of str")
        else:
            seen_ff_low: Set[str] = set()
            for item in ff_val:
                try:
                    validate_canonical_relpath(item)
                except ValueError as exc:
                    invariant_errors.append(f"invariants.forbid_files: {exc}")
                    continue
                item_low = item.lower()
                if item_low in seen_ff_low:
                    invariant_errors.append(
                        f"invariants.forbid_files: duplicate entry: {item!r}"
                    )
                    continue
                seen_ff_low.add(item_low)
                forbid_files_low.add(item_low)
            if "makefile" not in seen_ff_low:
                invariant_errors.append(
                    "invariants.forbid_files must include 'Makefile'"
                )

    forbid_m_prefixes_low: List[str] = []
    if "forbid_m_module_prefixes" in invariants:
        fm_val = invariants["forbid_m_module_prefixes"]
        if type(fm_val) is not list:
            invariant_errors.append(
                "invariants.forbid_m_module_prefixes must be a list of str"
            )
        else:
            seen_fm_exact: Set[str] = set()
            for item in fm_val:
                try:
                    validate_canonical_prefix(item)
                except ValueError as exc:
                    invariant_errors.append(
                        f"invariants.forbid_m_module_prefixes: {exc}"
                    )
                    continue
                if item in seen_fm_exact:
                    invariant_errors.append(
                        f"invariants.forbid_m_module_prefixes: duplicate entry: {item!r}"
                    )
                    continue
                seen_fm_exact.add(item)
                forbid_m_prefixes_low.append(item.lower())

    for ah_item in sorted(allow_headers_set):
        ah_low = ah_item.lower()
        if ah_low in forbid_files_low or any(
            ah_low == pref or ah_low.startswith(pref) for pref in forbid_m_prefixes_low
        ):
            invariant_errors.append(
                f"invariants.allow_headers: header conflicts with forbidden files/prefixes: {ah_item!r}"
            )

    # 0c. Pre-scan patches[] safely (closed keys, strict types, enabled is True, zero KeyError)
    patches_checked: List[Tuple[int, dict, str, bool]] = []
    seen_patch_ids: Set[str] = set()
    seen_patch_files: Set[str] = set()
    actual_group_counts: Dict[str, int] = {g: 0 for g in VALID_PATCH_GROUPS}
    actual_unique_cves: Set[str] = set()

    for idx, entry in enumerate(raw_patches):
        if type(entry) is not dict:
            invariant_errors.append(f"manifest patches[{idx}] must be an object")
            continue

        raw_eid = entry.get("id")
        if _is_nonempty_ascii_token(raw_eid):
            eid = raw_eid
            id_ok = True
            if eid in seen_patch_ids:
                invariant_errors.append(f"manifest duplicate patch id: {eid!r}")
                id_ok = False
            else:
                seen_patch_ids.add(eid)
        else:
            eid = f"patches[{idx}]"
            id_ok = False
            invariant_errors.append(
                f"manifest patches[{idx}] 'id' must be non-empty canonical ASCII str, got {raw_eid!r}"
            )

        missing_k, extra_k = _check_closed_keys(
            entry,
            PATCH_REQUIRED_KEYS,
            PATCH_ALLOWED_KEYS,
            f"manifest patches[{idx}] ({eid})",
            invariant_errors,
        )
        entry_struct_ok = id_ok and not missing_k and not extra_k

        raw_group = entry.get("group")
        if type(raw_group) is not str or raw_group not in VALID_PATCH_GROUPS:
            invariant_errors.append(
                f"{eid}: 'group' must be one of {sorted(VALID_PATCH_GROUPS)}, got {raw_group!r}"
            )
            entry_struct_ok = False
        else:
            actual_group_counts[raw_group] += 1
            if raw_group == "tier1-lts":
                if "stable_sha" not in entry or "stable_version" not in entry:
                    invariant_errors.append(
                        f"{eid}: tier1-lts patch requires 'stable_sha' and 'stable_version'"
                    )
                    entry_struct_ok = False
                if "upstream_sha" in entry:
                    invariant_errors.append(
                        f"{eid}: tier1-lts patch must not contain 'upstream_sha'"
                    )
                    entry_struct_ok = False
            else:
                if "upstream_sha" not in entry:
                    invariant_errors.append(
                        f"{eid}: group '{raw_group}' patch requires 'upstream_sha'"
                    )
                    entry_struct_ok = False
                if "stable_sha" in entry or "stable_version" in entry:
                    invariant_errors.append(
                        f"{eid}: group '{raw_group}' patch must not contain 'stable_sha'/'stable_version'"
                    )
                    entry_struct_ok = False

        for opt_tok_key in ("stable_sha", "stable_version", "upstream_sha"):
            if opt_tok_key in entry and not _is_nonempty_ascii_token(entry[opt_tok_key]):
                invariant_errors.append(
                    f"{eid}: '{opt_tok_key}' must be non-empty canonical ASCII str, got {entry[opt_tok_key]!r}"
                )
                entry_struct_ok = False

        if "enabled" in entry:
            raw_enabled = entry["enabled"]
            if type(raw_enabled) is not bool or raw_enabled is not True:
                invariant_errors.append(
                    f"{eid}: 'enabled' must be bool True, got {raw_enabled!r} ({type(raw_enabled).__name__})"
                )
                entry_struct_ok = False

        if "apply_mode" in entry and not _is_nonempty_ascii_token(entry["apply_mode"]):
            invariant_errors.append(
                f"{eid}: 'apply_mode' must be non-empty canonical ASCII str, got {entry['apply_mode']!r}"
            )
            entry_struct_ok = False

        if "subsystem" in entry and not _is_nonempty_ascii_token(entry["subsystem"]):
            invariant_errors.append(
                f"{eid}: 'subsystem' must be non-empty canonical ASCII str, got {entry['subsystem']!r}"
            )
            entry_struct_ok = False

        if "subject" in entry and not _is_nonempty_printable_ascii(entry["subject"]):
            invariant_errors.append(
                f"{eid}: 'subject' must be non-empty printable ASCII str, got {entry['subject']!r}"
            )
            entry_struct_ok = False

        if "cves" in entry:
            cves_val = entry["cves"]
            if type(cves_val) is not list:
                invariant_errors.append(f"{eid}: 'cves' must be a list of str")
                entry_struct_ok = False
            else:
                seen_entry_cves: Set[str] = set()
                for cve in cves_val:
                    if not _is_nonempty_ascii_token(cve):
                        invariant_errors.append(
                            f"{eid}: 'cves' entry must be non-empty canonical ASCII str, got {cve!r}"
                        )
                        entry_struct_ok = False
                    elif cve in seen_entry_cves:
                        invariant_errors.append(f"{eid}: duplicate CVE in 'cves': {cve!r}")
                        entry_struct_ok = False
                    else:
                        seen_entry_cves.add(cve)
                        actual_unique_cves.add(cve)

        if "cvss" in entry:
            cvss_val = entry["cvss"]
            if cvss_val is not None:
                if type(cvss_val) not in (int, float) or not (0.0 <= float(cvss_val) <= 10.0):
                    invariant_errors.append(
                        f"{eid}: 'cvss' must be null or number in [0.0, 10.0], got {cvss_val!r} ({type(cvss_val).__name__})"
                    )
                    entry_struct_ok = False

        if "patch_file" in entry:
            pf_val = entry["patch_file"]
            try:
                validate_canonical_relpath(pf_val)
            except ValueError as exc:
                invariant_errors.append(f"{eid}: manifest 'patch_file' invalid: {exc}")
                entry_struct_ok = False
            else:
                if not pf_val.endswith(".patch"):
                    invariant_errors.append(
                        f"{eid}: manifest 'patch_file' must end with '.patch': {pf_val!r}"
                    )
                    entry_struct_ok = False
                if pf_val in seen_patch_files:
                    invariant_errors.append(f"{eid}: duplicate patch_file: {pf_val!r}")
                    entry_struct_ok = False
                else:
                    seen_patch_files.add(pf_val)

        if "files" in entry:
            df_val = entry["files"]
            if type(df_val) is not list or len(df_val) == 0:
                invariant_errors.append(f"{eid}: manifest 'files' must be a non-empty list")
                entry_struct_ok = False
            else:
                seen_df: Set[str] = set()
                for df in df_val:
                    try:
                        validate_canonical_relpath(df)
                    except ValueError as exc:
                        invariant_errors.append(f"{eid}: manifest 'files' invalid: {exc}")
                        entry_struct_ok = False
                        continue
                    if df in seen_df:
                        invariant_errors.append(
                            f"{eid}: duplicate entry in manifest 'files': {df!r}"
                        )
                        entry_struct_ok = False
                    else:
                        seen_df.add(df)

        patches_checked.append((idx, entry, eid, entry_struct_ok))

    # 0d. Validate invariants allowlist maps against verified patch IDs & target semantics
    hdr_allow_map: Dict[str, Set[str]] = {}
    if "header_allowlist_by_patch_id" in invariants:
        mobj = invariants["header_allowlist_by_patch_id"]
        if type(mobj) is not dict:
            invariant_errors.append("invariants.header_allowlist_by_patch_id must be an object")
        else:
            for map_pid, path_list in mobj.items():
                if not _is_nonempty_ascii_token(map_pid):
                    invariant_errors.append(
                        f"invariants.header_allowlist_by_patch_id: invalid patch id key {map_pid!r}"
                    )
                    continue
                if map_pid not in seen_patch_ids:
                    invariant_errors.append(
                        f"invariants.header_allowlist_by_patch_id: unknown patch id {map_pid!r} not in enabled patches"
                    )
                if type(path_list) is not list or len(path_list) == 0:
                    invariant_errors.append(
                        f"invariants.header_allowlist_by_patch_id[{map_pid}] must be a non-empty list"
                    )
                    continue
                seen_map_paths: Set[str] = set()
                for item in path_list:
                    try:
                        validate_canonical_relpath(item)
                    except ValueError as exc:
                        invariant_errors.append(
                            f"invariants.header_allowlist_by_patch_id[{map_pid}]: {exc}"
                        )
                        continue
                    item_low = item.lower()
                    if not item.endswith(".h") or is_kbuild_file(item):
                        invariant_errors.append(
                            f"invariants.header_allowlist_by_patch_id[{map_pid}]: must be non-kbuild '.h': {item!r}"
                        )
                        continue
                    if item not in allow_headers_set:
                        invariant_errors.append(
                            f"invariants.header_allowlist_by_patch_id[{map_pid}]: '{item}' not in invariants.allow_headers"
                        )
                        continue
                    if item_low in forbid_files_low or any(
                        item_low == pref or item_low.startswith(pref)
                        for pref in forbid_m_prefixes_low
                    ):
                        invariant_errors.append(
                            f"invariants.header_allowlist_by_patch_id[{map_pid}]: forbidden path '{item}'"
                        )
                        continue
                    if item_low in seen_map_paths:
                        invariant_errors.append(
                            f"invariants.header_allowlist_by_patch_id[{map_pid}]: duplicate path '{item}'"
                        )
                        continue
                    seen_map_paths.add(item_low)
                    hdr_allow_map.setdefault(map_pid, set()).add(item)

    kb_allow_map: Dict[str, Set[str]] = {}
    if "kbuild_allowlist_by_patch_id" in invariants:
        mobj = invariants["kbuild_allowlist_by_patch_id"]
        if type(mobj) is not dict:
            invariant_errors.append("invariants.kbuild_allowlist_by_patch_id must be an object")
        else:
            for map_pid, path_list in mobj.items():
                if not _is_nonempty_ascii_token(map_pid):
                    invariant_errors.append(
                        f"invariants.kbuild_allowlist_by_patch_id: invalid patch id key {map_pid!r}"
                    )
                    continue
                if map_pid not in seen_patch_ids:
                    invariant_errors.append(
                        f"invariants.kbuild_allowlist_by_patch_id: unknown patch id {map_pid!r} not in enabled patches"
                    )
                if type(path_list) is not list or len(path_list) == 0:
                    invariant_errors.append(
                        f"invariants.kbuild_allowlist_by_patch_id[{map_pid}] must be a non-empty list"
                    )
                    continue
                seen_map_paths = set()
                for item in path_list:
                    try:
                        validate_canonical_relpath(item)
                    except ValueError as exc:
                        invariant_errors.append(
                            f"invariants.kbuild_allowlist_by_patch_id[{map_pid}]: {exc}"
                        )
                        continue
                    item_low = item.lower()
                    item_parts_low = item_low.split("/")
                    if not is_kbuild_file(item) or item_low == "makefile":
                        invariant_errors.append(
                            f"invariants.kbuild_allowlist_by_patch_id[{map_pid}]: must be non-root kbuild path: {item!r}"
                        )
                        continue
                    if item_low.startswith(FORBIDDEN_C_DIR_PREFIXES) or (
                        item_parts_low[0] == "arch" and "boot" in item_parts_low[1:]
                    ):
                        invariant_errors.append(
                            f"invariants.kbuild_allowlist_by_patch_id[{map_pid}]: forbidden build directory path '{item}'"
                        )
                        continue
                    if item_low in forbid_files_low or any(
                        item_low == pref or item_low.startswith(pref)
                        for pref in forbid_m_prefixes_low
                    ):
                        invariant_errors.append(
                            f"invariants.kbuild_allowlist_by_patch_id[{map_pid}]: forbidden path '{item}'"
                        )
                        continue
                    if item_low in seen_map_paths:
                        invariant_errors.append(
                            f"invariants.kbuild_allowlist_by_patch_id[{map_pid}]: duplicate path '{item}'"
                        )
                        continue
                    seen_map_paths.add(item_low)
                    kb_allow_map.setdefault(map_pid, set()).add(item)

    # Cross-check per-patch optional allowlist annotations & declared files against closed whitelist
    all_declared_patch_files: Set[str] = set()
    all_declared_patch_files_low: Set[str] = set()
    for _, entry, eid, _ in patches_checked:
        if "allowed_headers" in entry:
            ah_entry = entry["allowed_headers"]
            if type(ah_entry) is not list or len(ah_entry) == 0:
                invariant_errors.append(f"{eid}: 'allowed_headers' must be a non-empty list")
            else:
                valid_ah_items: List[str] = []
                for h_item in ah_entry:
                    try:
                        validate_canonical_relpath(h_item)
                    except ValueError as exc:
                        invariant_errors.append(f"{eid}: 'allowed_headers' invalid: {exc}")
                        continue
                    if not h_item.endswith(".h"):
                        invariant_errors.append(
                            f"{eid}: 'allowed_headers' entry must end with '.h': {h_item!r}"
                        )
                        continue
                    valid_ah_items.append(h_item)
                if set(valid_ah_items) != hdr_allow_map.get(eid, set()):
                    invariant_errors.append(
                        f"{eid}: 'allowed_headers' {sorted(valid_ah_items)} != invariants.header_allowlist_by_patch_id[{eid}]"
                    )
        if "allow_kbuild_wiring" in entry:
            akw = entry["allow_kbuild_wiring"]
            if type(akw) is not bool or akw is not True:
                invariant_errors.append(
                    f"{eid}: 'allow_kbuild_wiring' must be bool True, got {akw!r}"
                )
            elif eid not in kb_allow_map:
                invariant_errors.append(
                    f"{eid}: 'allow_kbuild_wiring' set but patch id not in invariants.kbuild_allowlist_by_patch_id"
                )
        df_val = entry.get("files")
        if type(df_val) is list:
            patch_hdrs = hdr_allow_map.get(eid, set())
            patch_kbs = kb_allow_map.get(eid, set())
            for df in df_val:
                try:
                    validate_canonical_relpath(df)
                except ValueError:
                    continue
                all_declared_patch_files.add(df)
                all_declared_patch_files_low.add(df.lower())
                invariant_errors.extend(
                    check_patch_target_allowed(
                        eid,
                        df,
                        allow_headers_set,
                        patch_hdrs,
                        patch_kbs,
                        forbid_files_low,
                        forbid_m_prefixes_low,
                    )
                )

    # 0e. Strict closed validation of manifest.counts
    raw_counts = manifest.get("counts")
    if type(raw_counts) is not dict:
        invariant_errors.append("manifest 'counts' must be an object")
    else:
        _check_closed_keys(
            raw_counts,
            COUNTS_REQUIRED_KEYS,
            COUNTS_ALLOWED_KEYS,
            "manifest.counts",
            invariant_errors,
        )
        for ck in sorted(COUNTS_REQUIRED_KEYS):
            if ck in raw_counts:
                cv = raw_counts[ck]
                if type(cv) is not int or cv < 0:
                    invariant_errors.append(
                        f"manifest counts.{ck} must be non-negative int, got {cv!r} ({type(cv).__name__})"
                    )
        if "total_patches" in raw_counts and type(raw_counts["total_patches"]) is int:
            if raw_counts["total_patches"] != len(raw_patches):
                invariant_errors.append(
                    f"manifest counts.total_patches must be int == {len(raw_patches)}, "
                    f"got {raw_counts['total_patches']!r}"
                )
        if "tier0_sources" in raw_counts and type(raw_counts["tier0_sources"]) is int:
            if raw_counts["tier0_sources"] != len(raw_tier0_sources):
                invariant_errors.append(
                    f"manifest counts.tier0_sources must be int == {len(raw_tier0_sources)}, "
                    f"got {raw_counts['tier0_sources']!r}"
                )
        for grp_name, cnt_key in GROUP_TO_COUNT_KEY.items():
            if cnt_key in raw_counts and type(raw_counts[cnt_key]) is int:
                if raw_counts[cnt_key] != actual_group_counts[grp_name]:
                    invariant_errors.append(
                        f"manifest counts.{cnt_key} must be int == {actual_group_counts[grp_name]}, "
                        f"got {raw_counts[cnt_key]!r}"
                    )
        if "unique_cves" in raw_counts and type(raw_counts["unique_cves"]) is int:
            if raw_counts["unique_cves"] != len(actual_unique_cves):
                invariant_errors.append(
                    f"manifest counts.unique_cves must be int == {len(actual_unique_cves)}, "
                    f"got {raw_counts['unique_cves']!r}"
                )

    # Pre-check kernel Makefile sublevel lock (skipped in --verify-manifest-only mode)
    if not args.verify_manifest_only:
        assert kernel_dir is not None
        ok_mf, mf_errs = check_makefile_sublevel_lock(kernel_dir, sublevel_lock)
        if not ok_mf:
            print(f"ERROR: pre-apply kernel Makefile lock failed: {mf_errs}", file=sys.stderr)
            return 1

    patch_touched_files: Set[str] = set()
    patch_touched_files_low: Set[str] = set()
    all_touched_files: Set[str] = set()
    touched_headers: Set[str] = set()
    loaded_patches: List[Tuple[dict, bytes]] = []
    loaded_tier0_sources: List[Tuple[dict, bytes]] = []
    group_counts: Dict[str, int] = {}
    bundle_lines: List[str] = []

    # 1. Verify repo_root symlink defense, SHA-256, UTF-8, and static invariants for every patch
    for _, entry, eid, _ in patches_checked:
        pfile_rel = entry.get("patch_file")
        try:
            validate_canonical_relpath(pfile_rel)
        except ValueError:
            continue

        expected_psha = entry.get("patch_sha256")
        psha_valid = False
        try:
            validate_sha256_hex(expected_psha, f"{eid}.patch_sha256")
            psha_valid = True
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
            patch_touched_files_low.add(tf.lower())
            all_touched_files.add(tf)
            if tf.endswith(".h"):
                touched_headers.add(tf)
        grp = entry.get("group")
        if type(grp) is str:
            group_counts[grp] = group_counts.get(grp, 0) + 1
        loaded_patches.append((entry, raw_bytes))

    # 2. Verify closed schema, single-level net/ipv4/*.c lock, repo_root symlink defense,
    #    SHA-256, UTF-8/control chars, and 3-view export/ksymtab/paste check for Tier 0 C sources
    seen_tier0_ids: Set[str] = set()
    seen_tier0_names: Set[str] = set()
    seen_tier0_sources: Set[str] = set()
    seen_tier0_dests_low: Set[str] = set()
    seen_tier0_kos_low: Set[str] = set()
    valid_tier0_entries: List[dict] = []

    for idx, src_entry in enumerate(raw_tier0_sources):
        if type(src_entry) is not dict:
            invariant_errors.append(f"manifest tier0_sources[{idx}] must be an object")
            continue

        raw_sid = src_entry.get("id")
        if not _is_nonempty_ascii_token(raw_sid):
            sid = f"tier0_sources[{idx}]"
            invariant_errors.append(
                f"{sid}: manifest tier0_sources 'id' must be non-empty canonical ASCII str, got {raw_sid!r}"
            )
        else:
            sid = raw_sid
            if sid in seen_tier0_ids or sid in seen_patch_ids:
                invariant_errors.append(f"{sid}: duplicate tier0_sources id")
            else:
                seen_tier0_ids.add(sid)

        _check_closed_keys(
            src_entry,
            TIER0_SOURCE_REQUIRED_KEYS,
            TIER0_SOURCE_ALLOWED_KEYS,
            f"manifest tier0_sources[{idx}] ({sid})",
            invariant_errors,
        )

        raw_name = src_entry.get("name")
        if not _is_nonempty_ascii_token(raw_name):
            invariant_errors.append(
                f"{sid}: tier0_sources 'name' must be non-empty canonical ASCII str, got {raw_name!r}"
            )
        elif raw_name in seen_tier0_names:
            invariant_errors.append(f"{sid}: duplicate tier0_sources name: {raw_name!r}")
        else:
            seen_tier0_names.add(raw_name)

        raw_upstream_ref = src_entry.get("upstream_ref")
        if not _is_nonempty_printable_ascii(raw_upstream_ref):
            invariant_errors.append(
                f"{sid}: tier0_sources 'upstream_ref' must be non-empty printable ASCII str, got {raw_upstream_ref!r}"
            )

        raw_kconfig = src_entry.get("kconfig")
        if not _is_nonempty_ascii_token(raw_kconfig) or not raw_kconfig.startswith("CONFIG_"):
            invariant_errors.append(
                f"{sid}: tier0_sources 'kconfig' must be canonical 'CONFIG_*' str, got {raw_kconfig!r}"
            )

        src_path_ok = True
        dest_path_ok = True

        src_rel = src_entry.get("source_file")
        try:
            validate_canonical_relpath(src_rel)
        except ValueError as exc:
            invariant_errors.append(f"{sid}: manifest tier0_sources 'source_file' invalid: {exc}")
            src_path_ok = False
        else:
            if not src_rel.endswith(".c"):
                invariant_errors.append(
                    f"{sid}: manifest tier0_sources 'source_file' must end with '.c': {src_rel!r}"
                )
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
            dest_low = dest_rel.lower()
            if dest_low in seen_tier0_dests_low:
                invariant_errors.append(
                    f"{sid}: duplicate tier0_sources dest_relpath: {dest_rel!r}"
                )
            else:
                seen_tier0_dests_low.add(dest_low)

        mod_ko = src_entry.get("module_ko")
        try:
            validate_canonical_relpath(mod_ko)
        except ValueError as exc:
            invariant_errors.append(f"{sid}: manifest tier0_sources 'module_ko' invalid: {exc}")
        else:
            if not mod_ko.endswith(".ko"):
                invariant_errors.append(
                    f"{sid}: manifest tier0_sources 'module_ko' must end with '.ko': {mod_ko!r}"
                )
            mod_ko_low = mod_ko.lower()
            if mod_ko_low in seen_tier0_kos_low:
                invariant_errors.append(
                    f"{sid}: duplicate tier0_sources module_ko: {mod_ko!r}"
                )
            else:
                seen_tier0_kos_low.add(mod_ko_low)

        if dest_path_ok:
            invariant_errors.extend(
                check_tier0_dest_allowed(
                    sid, dest_rel, forbid_files_low, forbid_m_prefixes_low
                )
            )
            dest_low = dest_rel.lower()
            if dest_low in patch_touched_files_low or dest_low in all_declared_patch_files_low:
                invariant_errors.append(
                    f"{sid}: tier0_sources dest_relpath overlaps with patch-modified file: {dest_rel}"
                )
            all_touched_files.add(dest_rel)
            valid_tier0_entries.append(src_entry)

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
            exp_hit = find_forbidden_export_hit(src_text)
            if exp_hit is not None:
                invariant_errors.append(
                    f"{sid} ({src_rel}): forbidden export/ksymtab/paste pattern ({exp_hit}) "
                    f"in tier0 source (EXPORT_SYMBOL delta forbidden)"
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
            "tier0_sources_verified": len(valid_tier0_entries),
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
    for src_entry in valid_tier0_entries:
        target_paths_to_check.add(src_entry["dest_relpath"])
    for rel in sorted(target_paths_to_check):
        try:
            check_no_symlink_escape(kernel_dir, rel, root_label="kernel_dir")
        except ValueError as exc:
            symlink_errors.append(f"kernel_dir target '{rel}': {exc}")
    real_kdir = os.path.realpath(str(kernel_dir))
    for src_entry in valid_tier0_entries:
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
        "tier0_sources_verified": len(valid_tier0_entries),
        "tier0_sources_copied": 0 if args.check_only else (len(valid_tier0_entries) if not apply_failures else 0),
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


def main() -> int:
    try:
        return _run_main()
    except Exception as exc:
        print(f"ERROR: unexpected failure ({type(exc).__name__}): {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
