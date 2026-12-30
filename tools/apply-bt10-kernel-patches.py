#!/usr/bin/env python3
"""BT10 asus-2026.22 deterministic kernel patch preflight & applier.

Pure Python 3 standard library implementation. Verifies closed JSON schema,
SHA-256 integrity, and strict KABI static invariants across all Tier 1 + Tier 0
kernel patches and Tier 0 standalone C sources, validates sequential zero-reject /
zero-fuzz application with `git apply`, copies Tier 0 standalone C sources, and
verifies `SUBLEVEL = 294` lock.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys


HEX_LOWER_SET = frozenset("0123456789abcdef")
IDENT_CHAR_SET = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_"
)
UPPER_ALPHA_SET = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
UPPER_IDENT_CHAR_SET = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")
INC_PATH_FIRST_SET = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_"
)
INC_PATH_CHAR_SET = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_./-"
)
WS_CHAR_SET = frozenset(" \t\r\n\f\v")
C_COMMENT_LEX_RE = re.compile(
    r'("[^"\\\n]*(?:\\.[^"\\\n]*)*"'
    r"|'[^'\\\n]*(?:\\.[^'\\\n]*)*'"
    r"|/\*[\s\S]*?(?:\*/|\Z)"
    r"|//[^\n]*)",
    re.ASCII,
)
_SIMPLE_C_ESCAPES = {
    "a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t",
    "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?",
}
HUNK_SECURITY_TRIGGER_RE = re.compile(
    r"(?i:export|symbol|ksymtab|kstrtab|kcrctab|crc_symbol|disable_exports|"
    r"paste|concat|glue|attribute|section|addressable|pragma|include|define|undef|"
    r"btree|ipset_token|uverbs|elfnote|cast_to_u64|get_buffers|pcpu_attrs|kentry|"
    r"define_initcall|acpi_declare_probe_entry|_of_declare|define_vvar|"
    r"bpf_annotate_kv_pair|ef4_val|efx_val|request_value_|struct_name_|"
    r"_gp_all|_port_all|_bug_flags|alias_mv|define_machine|nfit_test_watermark)"
    r'|##|%:|<:|:>|<%|%>|\\|\?\?|/\*|\*/|#|"'
    r"|\b(?:__asm__|__asm|asm|asm_volatile_goto)\b"
    r"|\b(?:SEC|EVAL|__?AC|(?:__)?CAT|CAT[123]_?)\b",
    re.ASCII,
)
INDEX_HDR_RE = re.compile(r"^index [0-9a-f]+\.\.[0-9a-f]+(?: 100(?:644|755))?$", re.ASCII)
HUNK_HDR_RE = re.compile(
    r"^@@ -([0-9]+)(?:,([0-9]+))? \+([0-9]+)(?:,([0-9]+))? @@(?: .*)?$",
    re.ASCII,
)
CANONICAL_RELPATH_RE = re.compile(
    r"^[A-Za-z0-9._+-]+(?:/[A-Za-z0-9._+-]+)*$",
    re.ASCII,
)
NO_NEWLINE_LINE = "\\ No newline at end of file"

# Lazily compiled regex cache for rare security/kbuild branches (saves startup compile time).
_LAZY_RE_SPECS = {
    "FORBIDDEN_EXPORT": (
        r"(?:EXPORT_(?:[A-Z0-9_]+_)?SYMBOL|KSYMTAB|KSTRTAB|KCRCTAB|CRC_SYMBOL|DISABLE_EXPORTS)",
        re.ASCII | re.IGNORECASE,
    ),
    "NEVER_ALLOWED_RAW_EXPORT_PRIMITIVE": (
        r"(?:KSYMTAB|KSTRTAB|KCRCTAB|CRC_SYMBOL|DISABLE_EXPORTS)",
        re.ASCII | re.IGNORECASE,
    ),
    "PASTE_OP": (r"##|%:%:", re.ASCII),
    "PASTE_SIDE_KW": (
        r"(?:EXPORT|SYMBOL|KSYMTAB|KSTRTAB|KCRCTAB|CRC_SYMBOL|DISABLE_EXPORTS)",
        re.ASCII | re.IGNORECASE,
    ),
    "C_BACKSLASH_CONT": (r"\\[ \t]*(?:\r\n|\r|\n)", re.ASCII),
    "C_COMMENT_STATE": (
        r'"[^"\\\n]*(?:\\.[^"\\\n]*)*"'
        r"|'[^'\\\n]*(?:\\.[^'\\\n]*)*'"
        r"|//[^\n]*"
        r"|/\*[\s\S]*?\*/"
        r"|(/\*)"
        r"|(\*/)"
        r'|(")',
        re.ASCII,
    ),
    "BARE_CR": (r"\r(?!\n)", 0),
    "DIFF_GIT_BYTES": (rb"(?m)^diff --git ", 0),
    "BINARY_PATCH": (r"^(?:GIT binary patch\r?$|Binary files )", 0),
    "PASTE_BUILTIN": (r"___?PASTE\s*\(", re.ASCII | re.IGNORECASE),
    "C_TRIGRAPH": (r"\?\?[=/'()!<>-]", re.ASCII),
    "C_TRIGRAPH_SUB": (r"\?\?[=/]", re.ASCII),
    "C_DIGRAPH": (r"%:%:|%:|<:|:>|<%|%>", re.ASCII),
    "C_DIGRAPH_HASH_SUB": (r"%:%:|%:", re.ASCII),
    "C_RAW_DIGRAPH_PP": (r"^[ \t]*%:", re.ASCII | re.M),
    "BBR_PARAM_WHITELIST": (
        r"^[ \t]*#[ \t]*define[ \t]+bbr_param\([ \t]*sk[ \t]*,[ \t]*name[ \t]*\)[ \t]*\([ \t]*bbr_[ \t]*##[ \t]*name[ \t]*\)[ \t]*$",
        re.ASCII,
    ),
    "C_CUSTOM_SECTION": (
        r"\b(?:__)?section(?:__)?\b|\b(?:__)?attribute(?:__)?\b|\b___?ADDRESSABLE\b",
        re.ASCII,
    ),
    "HEADER_PASTE_FAMILY": (
        r"\b[A-Za-z0-9_]*(?:PASTE|CONCAT|GLUE)[A-Za-z0-9_]*\b",
        re.ASCII | re.IGNORECASE,
    ),
    "PP_DEFINE_UNDEF_ANY": (
        r"^[ \t]*#[ \t]*(define|undef)[ \t]+([A-Za-z_][A-Za-z0-9_]*)(?![A-Za-z0-9_])",
        re.ASCII,
    ),
    "EXPORT_CALL_SYM": (
        r"\b(EXPORT_(?:[A-Z0-9_]+_)?SYMBOL(?:_[A-Z0-9_]+)?)\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:,|\))",
        re.ASCII,
    ),
    "PP_INCLUDE_VALID_ARG": (
        r'^(?:<[A-Za-z0-9_][A-Za-z0-9_./-]*\.h>|"[A-Za-z0-9_][A-Za-z0-9_./-]*\.h")$',
        re.ASCII,
    ),
    "ORPHAN_EXPORT_CONT": (
        r"(?:EXPORT|SYMBOL|KSYMTAB|KSTRTAB|KCRCTAB|CRC_SYMBOL|DISABLE_EXPORTS)[A-Za-z0-9_]*(?:\\|\?\?/)[ \t]*\Z",
        re.ASCII | re.IGNORECASE,
    ),
    "ORPHAN_SYM": (r"^[ \t]*_?SYMBOL(?:_[A-Z0-9_]+)?[ \t]*\(", re.ASCII | re.IGNORECASE | re.M),
    "PASTE_FOLD": (
        r"___?PASTE\s*\(\s*([A-Za-z0-9_]+)\s*,\s*([A-Za-z0-9_]+)\s*\)",
        re.ASCII | re.IGNORECASE,
    ),
    "C_STRLIT_NEED": (r'\\|"\s*"', re.ASCII),
    "C_STRLIT_WORK": (
        r'"(?:[^"\\\n]*(?:\\.[^"\\\n]*)*"(?:\s*"[^"\\\n]*(?:\\.[^"\\\n]*)*")+|[^"\\\n]*\\.(?:[^"\\\n]|\\.)*")',
        re.ASCII,
    ),
    "C_STRLIT_SINGLE": (r'"([^"\\\n]*(?:\\.[^"\\\n]*)*)"', re.ASCII),
    "C_STR_ESCAPE": (
        r"\\(?:x0*([0-9a-fA-F]{1,2})|([0-7]{1,3})|u([0-9a-fA-F]{4})|U([0-9a-fA-F]{8})|([abfnrtv\\'\"?])|([^\n]))",
        re.ASCII,
    ),
    "PP_COND": (r"^[ \t]*#[ \t]*(if|ifdef|ifndef|elif|else|endif)(?![A-Za-z0-9_])(.*)$", re.ASCII),
    "ALWAYS_FALSE_PP_IF": (
        r"^[ \t]*#[ \t]*if[ \t]+(?:\([ \t]*)*(?:"
        r"(?:0[xX]0+|0[bB]0+|0+)[uUlL]*(?![A-Za-z0-9_])"
        r"|false(?![A-Za-z0-9_])"
        r"|![ \t]*(?:\([ \t]*)*(?:0[xX]0*1|0[bB]0*1|0*1)[uUlL]*(?![A-Za-z0-9_])"
        r")",
        re.ASCII | re.IGNORECASE | re.M,
    ),
    "PP_DEFINE_UNDEF_EXP": (
        r"^[ \t]*#[ \t]*(?:define|undef)[ \t]+[A-Za-z0-9_]*(?:EXPORT|SYMBOL|KSYMTAB|KSTRTAB|KCRCTAB|CRC_SYMBOL|DISABLE_EXPORTS)",
        re.ASCII | re.IGNORECASE | re.M,
    ),
    "MAKEFILE_BBR": (r"(?<![A-Za-z0-9_])CONFIG_TCP_CONG_BBR(?![A-Za-z0-9_])", re.ASCII),
    "KCONFIG_BBR_TOKEN": (r"(?<![A-Za-z0-9_])(?:CONFIG_)?TCP_CONG_BBR(?![A-Za-z0-9_])", re.ASCII),
    "KCONFIG_BBR_DIRECTIVE": (
        r"^[+-][ \t]*(?:config|menuconfig|depends[ \t]+on|select|imply|if|default|"
        r"def_bool|def_tristate|bool|tristate|int|hex|string|prompt|range|"
        r"visible[ \t]+if)(?![A-Za-z0-9_]).*"
        r"(?<![A-Za-z0-9_])(?:CONFIG_)?TCP_CONG_BBR(?![A-Za-z0-9_])",
        re.ASCII,
    ),
    "KCONFIG_HELP_START": (r"^[ \t]+(?:---help---|help)[ \t]*$", re.ASCII),
}
_LAZY_RE_CACHE: Dict[str, re.Pattern] = {}


def _get_re(name: str) -> re.Pattern:
    pat = _LAZY_RE_CACHE.get(name)
    if pat is None:
        expr, flags = _LAZY_RE_SPECS[name]
        pat = re.compile(expr, flags)
        _LAZY_RE_CACHE[name] = pat
    return pat


# Exact whole-word banned bare identifiers (checked via C str.find + IDENT_CHAR_SET boundaries).
BARE_SECTION_ATTR_WORDS = (
    "section", "__section", "__section__", "section__",
    "attribute", "__attribute", "__attribute__", "attribute__",
    "__ADDRESSABLE", "___ADDRESSABLE",
)
BARE_PRAGMA_WORDS = ("_Pragma", "__pragma", "__Pragma")
BARE_HEADER_PASTE_EXACT_WORDS = (
    "IPSET_TOKEN", "__BTREE_TP", "_BTREE_TP", "BTREE_TP", "BTREE_FN",
    "_UVERBS_NAME", "CAST_TO_U64", "EVAL", "__get_buffers", "__AC", "_AC",
    "CAT", "CAT1", "CAT2", "CAT2_", "CAT3", "CAT3_", "__CAT",
    "EF4_VAL", "EFX_VAL", "REQUEST_VALUE__", "REQUEST_VALUE_",
    "STRUCT_NAME__", "STRUCT_NAME_", "_GP_ALL", "_PORT_ALL",
)
BARE_SECTION_WRAPPER_WORDS = (
    "SEC", "DECLARE_PCI_FIXUP_SECTION", "__PCPU_ATTRS",
    "DEFINE_PER_CPU_SECTION", "DECLARE_PER_CPU_SECTION", "KENTRY",
    "___define_initcall", "__define_initcall", "ACPI_DECLARE_PROBE_ENTRY",
    "_OF_DECLARE", "_ELFNOTE", "ELFNOTE", "ELFNOTE32", "ELFNOTE64",
    "DEFINE_VVAR", "BPF_ANNOTATE_KV_PAIR",
)
BARE_ASM_EXPORT_WRAPPER_WORDS = (
    "asm_volatile_goto", "_BUG_FLAGS", "ALIAS_MV",
    "define_machine", "nfit_test_watermark",
)
BARE_INLINE_ASM_WORDS = ("__asm__", "__asm", "asm", "asm_volatile_goto")
BARE_HUNK_UPPER_TRIGGERS = (
    "SEC", "EVAL", "_AC", "__AC", "CAT", "__CAT",
    "CAT1", "CAT2", "CAT2_", "CAT3", "CAT3_",
)

# Exhaustive Linux 4.19.294 full-tree (61,887 files, 19,143 .h) pure token-pasting
# macro fixed-point transitive closure (27 seeds + 23 transitive wrappers + STR_CONCAT2).
FORBIDDEN_HEADER_PASTE_MACROS = frozenset(BARE_HEADER_PASTE_EXACT_WORDS) | frozenset({
    "__CONCAT", "CONCATENATE", "CONCAT__", "CONCAT_",
    "____glue", "__glue", "GLUE", "XGLUE",
    "___PASTE", "__PASTE", "PASTE", "PASTE2",
    "_ELFNOTE_PASTE", "__fw_concat1", "__fw_concat", "IPSET_CONCAT",
    "_UVERBS_PASTE", "__D_PASTE__", "__D_PASTE", "_IO_CONCAT", "IO_CONCAT",
    "_IA64_KR_PASTE", "_GCC_PLUGIN_CONCAT2", "_GCC_PLUGIN_CONCAT3", "STR_CONCAT2",
})
FORBIDDEN_SECTION_WRAPPER_MACROS = frozenset(BARE_SECTION_WRAPPER_WORDS)
FORBIDDEN_ASM_EXPORT_WRAPPER_MACROS = frozenset(BARE_ASM_EXPORT_WRAPPER_WORDS)

# Exact frozen lowercase function-like #define whitelist across real 161 patches + 2 Tier 0 .c.
ALLOWED_EXACT_LOWERCASE_FUNC_DEFINES_TIER0 = frozenset({"bbr_param"})
ALLOWED_EXACT_LOWERCASE_FUNC_DEFINES_PATCH = frozenset({
    ("net/netfilter/ipset/ip_set_core.c", "ip_set_dereference_nfnl"),
})
ALLOWED_EXACT_LOWERCASE_FUNC_DEFINES = frozenset({
    ("net/ipv4/tcp_bbr3.c", "bbr_param"),
    ("net/netfilter/ipset/ip_set_core.c", "ip_set_dereference_nfnl"),
})

# Exhaustive Linux 4.19.294 uppercase-only EXPORT_SYMBOL* symbols (superset of Module.symvers
# 8,105 vmlinux + 1,729 .ko exports I_BDEV & PDE_DATA).
FORBIDDEN_UPPERCASE_EXPORT_SYMBOLS = frozenset({
    "ARCH_PFN_OFFSET", "DIVERT_REG_NAME", "DMA_MODE_READ", "DMA_MODE_WRITE",
    "GUESTID_FIRST_VERSION", "GUESTID_MASK", "GUESTID_VERSION_MASK",
    "HPAGE_SHIFT", "IPA_PDU_HEADER", "ISA_DMA_THRESHOLD", "I_BDEV",
    "PAGE_KERNEL", "PAGE_OFFSET", "PAGE_SHARED",
    "PCIBIOS_MIN_IO", "PCIBIOS_MIN_MEM", "PDE_DATA",
    "TAPE_DBF_AREA", "VMALLOC_END", "VMALLOC_START", "WILC_DEBUG_LEVEL",
})

FORBIDDEN_UPPERCASE_DEFINE_PREFIXES = (
    "CONFIG_", "KBUILD_", "MODULE", "EXPORT_",
    "KSYMTAB", "KSTRTAB", "KCRCTAB", "LINUX_",
)

FORBIDDEN_UPPERCASE_DEFINE_EXACT = (
    frozenset({
        "THIS_MODULE", "IS_ENABLED", "IS_BUILTIN", "IS_MODULE",
        "IS_REACHABLE", "DISABLE_EXPORTS", "CRC_SYMBOL",
    })
    | FORBIDDEN_UPPERCASE_EXPORT_SYMBOLS
    | FORBIDDEN_HEADER_PASTE_MACROS
    | FORBIDDEN_SECTION_WRAPPER_MACROS
    | FORBIDDEN_ASM_EXPORT_WRAPPER_MACROS
)

# Exhaustive Linux 4.19.294 full-tree .h files containing direct EXPORT_SYMBOL*( invocations
# outside #define macro bodies (3/19,143 .h files).
FORBIDDEN_INCLUDE_HEADER_BASENAMES = frozenset({
    "mcsafe_test.h", "tree_exp.h", "tree_plugin.h",
})
FORBIDDEN_INCLUDE_HEADERS = frozenset({
    "arch/x86/include/asm/mcsafe_test.h", "asm/mcsafe_test.h",
    "kernel/rcu/tree_exp.h", "kernel/rcu/tree_plugin.h",
    "mcsafe_test.h", "tree_exp.h", "tree_plugin.h",
})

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

FORBIDDEN_C_DIR_SEGMENTS = frozenset({
    "include",
    "vdso",
    "tools",
    "documentation",
})

# Exhaustive Linux 4.19.294 hostprogs / HOSTCC C sources outside FORBIDDEN_C_DIR_PREFIXES
# (includes defense-in-depth entries for arch/* hostprogs alongside segment bans).
FORBIDDEN_HOSTPROG_C_FILES = frozenset({
    "lib/gen_crc32table.c",
    "lib/gen_crc64table.c",
    "lib/raid6/mktables.c",
    "lib/raid6/test/test.c",
    "drivers/gpu/drm/radeon/mkregtable.c",
    "drivers/zorro/gen-devlist.c",
    "net/bpfilter/main.c",
    "drivers/scsi/aic7xxx/aicasm/aicasm.c",
    "drivers/scsi/aic7xxx/aicasm/aicasm_symbol.c",
    "arch/alpha/boot/tools/mkbb.c",
    "arch/alpha/boot/tools/objstrip.c",
    "arch/arm/vdso/vdsomunge.c",
    "arch/mips/boot/compressed/calc_vmlinuz_load_addr.c",
    "arch/mips/boot/elf2ecoff.c",
    "arch/mips/boot/tools/relocs.c",
    "arch/mips/boot/tools/relocs_32.c",
    "arch/mips/boot/tools/relocs_64.c",
    "arch/mips/boot/tools/relocs_main.c",
    "arch/mips/vdso/genvdso.c",
    "arch/powerpc/boot/addnote.c",
    "arch/powerpc/boot/hack-coff.c",
    "arch/powerpc/boot/mktree.c",
    "arch/s390/tools/gen_facilities.c",
    "arch/s390/tools/gen_opcode_table.c",
    "arch/sparc/boot/piggyback.c",
    "arch/sparc/vdso/vdso2c.c",
    "arch/x86/boot/compressed/mkpiggy.c",
    "arch/x86/boot/mkcpustr.c",
    "arch/x86/boot/tools/build.c",
    "arch/x86/entry/vdso/vdso2c.c",
    "arch/x86/tools/insn_decoder_test.c",
    "arch/x86/tools/insn_sanity.c",
    "arch/x86/tools/relocs.c",
    "arch/x86/tools/relocs_32.c",
    "arch/x86/tools/relocs_64.c",
    "arch/x86/tools/relocs_common.c",
})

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
    return type(val) is str and bool(val) and val.isascii() and val.isprintable() and " " not in val


def _is_nonempty_printable_ascii(val: object) -> bool:
    return type(val) is str and bool(val) and val.isascii() and val.isprintable() and bool(val.strip(" "))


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
    if CANONICAL_RELPATH_RE.fullmatch(p) is None:
        raise ValueError(
            f"non-canonical path (does not match canonical relpath grammar): {p!r}"
        )
    if "." in p and (p[0] == "." or "/." in p):
        for seg in p.split("/"):
            if seg == "." or seg == "..":
                raise ValueError(
                    f"non-canonical path (empty or '.'/'..' segment): {p!r}"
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
    base_low = relpath.rsplit("/", 1)[-1].lower()
    return (
        base_low in KBUILD_EXACT_NAMES
        or base_low.startswith(KBUILD_PREFIXES)
        or base_low.endswith(KBUILD_SUFFIXES)
    )


def validate_sha256_hex(val: object, label: str) -> str:
    """Validate that val is strictly a 64-char lowercase ASCII hexadecimal SHA-256 string."""
    if type(val) is not str or len(val) != 64 or not HEX_LOWER_SET.issuperset(val):
        raise ValueError(
            f"{label}: must be 64-char lowercase ASCII hex sha256 str, got {val!r}"
        )
    return val


def validate_sha8_hex(val: object, label: str) -> str:
    """Validate that val is strictly an 8-char lowercase ASCII hexadecimal SHA prefix."""
    if type(val) is not str or len(val) != 8 or not HEX_LOWER_SET.issuperset(val):
        raise ValueError(
            f"{label}: must be 8-char lowercase ASCII hex str, got {val!r}"
        )
    return val


def _trigraph_sub_cb(m: re.Match) -> str:
    return "\\" if m.group(0) == "??/" else "#"


def _digraph_hash_sub_cb(m: re.Match) -> str:
    return "##" if len(m.group(0)) == 4 else "#"


def _splice_bs_continuations_only(text: str) -> str:
    """Normalize '??/' -> '\\' and splice line continuations without converting digraphs."""
    if "\\" not in text and "??/" not in text:
        return text
    cur = text.replace("??/", "\\") if "??/" in text else text
    if "\\" not in cur:
        return cur
    bs_re = _get_re("C_BACKSLASH_CONT")
    prev: Optional[str] = None
    while cur != prev:
        prev = cur
        cur = bs_re.sub("", cur)
    return cur


def splice_c_continuations(text: str) -> str:
    """Normalize C trigraphs ('??/' -> '\\', '??=' -> '#'), splice line continuations, and normalize '%:'/'%:%:'."""
    if "\\" not in text and "??" not in text and "%:" not in text:
        return text
    cur = _get_re("C_TRIGRAPH_SUB").sub(_trigraph_sub_cb, text) if "??" in text else text
    if "\\" in cur:
        bs_re = _get_re("C_BACKSLASH_CONT")
        prev: Optional[str] = None
        while cur != prev:
            prev = cur
            cur = bs_re.sub("", cur)
    if "%:" in cur:
        cur = _get_re("C_DIGRAPH_HASH_SUB").sub(_digraph_hash_sub_cb, cur)
    return cur


def _strip_comment_cb(m: re.Match) -> str:
    tok = m.group(0)
    if tok[0] == '"' or tok[0] == "'":
        return tok
    return ""


def _strip_comment_space_cb(m: re.Match) -> str:
    tok = m.group(0)
    if tok[0] == '"' or tok[0] == "'":
        return tok
    return " "


def _strip_comments_and_str_cb(m: re.Match) -> str:
    tok = m.group(0)
    ch0 = tok[0]
    if ch0 == '"':
        return '""'
    if ch0 == "'":
        return "''"
    return " "


def _strip_comments_only(joined: str) -> str:
    if "/*" not in joined and "//" not in joined:
        return joined
    return C_COMMENT_LEX_RE.sub(_strip_comment_cb, joined)


def _strip_comments_to_space(joined: str) -> str:
    if "/*" not in joined and "//" not in joined:
        return joined
    return C_COMMENT_LEX_RE.sub(_strip_comment_space_cb, joined)


def _strip_comments_and_str_contents(joined: str) -> str:
    if "/*" not in joined and "//" not in joined and '"' not in joined and "'" not in joined:
        return joined
    return C_COMMENT_LEX_RE.sub(_strip_comments_and_str_cb, joined)


def _lex_c_views(spl: str) -> Tuple[str, str, str]:
    """Single C-lexer pass returning (comments_deleted, phase3_comments_to_space, code_only)."""
    if "/*" not in spl and "//" not in spl:
        if '"' not in spl and "'" not in spl:
            return (spl, spl, spl)
        return (spl, spl, _strip_comments_and_str_contents(spl))
    parts = C_COMMENT_LEX_RE.split(spl)
    del_parts: List[str] = []
    pp_parts: List[str] = []
    code_parts: List[str] = []
    for idx, part in enumerate(parts):
        if idx & 1:
            ch0 = part[0]
            if ch0 == '"':
                del_parts.append(part)
                pp_parts.append(part)
                code_parts.append('""')
            elif ch0 == "'":
                del_parts.append(part)
                pp_parts.append(part)
                code_parts.append("''")
            else:
                pp_parts.append(" ")
                code_parts.append(" ")
        else:
            del_parts.append(part)
            pp_parts.append(part)
            code_parts.append(part)
    return ("".join(del_parts), "".join(pp_parts), "".join(code_parts))


def strip_c_comments_and_continuations(src_text: str) -> str:
    """Expand C trigraphs/line continuations/digraphs, then strip // and /*...*/ comments.

    Uses a single precompiled C-engine regex lexer that preserves balanced single-line
    string and character literals intact while deleting // and /*...*/ comments
    without inserting spaces so split tokens such as EXPORT_/*...*/SYMBOL recombine.
    """
    return _strip_comments_only(splice_c_continuations(src_text))


def _decode_c_escape_cb(m: re.Match) -> str:
    g_hex = m.group(1)
    if g_hex is not None:
        return chr(int(g_hex, 16))
    g_oct = m.group(2)
    if g_oct is not None:
        return chr(int(g_oct, 8) & 0xFF)
    g_u4 = m.group(3)
    if g_u4 is not None:
        return chr(int(g_u4, 16))
    g_u8 = m.group(4)
    if g_u8 is not None:
        val = int(g_u8, 16)
        return chr(val) if val <= 0x10FFFF else ""
    g_simp = m.group(5)
    if g_simp is not None:
        return _SIMPLE_C_ESCAPES[g_simp]
    g_unk = m.group(6)
    return g_unk if g_unk is not None else m.group(0)


def _join_and_decode_strlit_seq(m: re.Match) -> str:
    raw_tok = m.group(0)
    if "\\" not in raw_tok and raw_tok.count('"') == 2:
        return raw_tok
    parts: List[str] = []
    single_re = _get_re("C_STRLIT_SINGLE")
    esc_re = _get_re("C_STR_ESCAPE")
    for sm in single_re.finditer(raw_tok):
        inner = sm.group(1)
        if "\\" in inner:
            inner = esc_re.sub(_decode_c_escape_cb, inner)
        parts.append(inner)
    return '"' + "".join(parts) + '"'


def _has_export_kw(text_low: str) -> bool:
    return (
        "export_" in text_low
        or "ksymtab" in text_low
        or "kstrtab" in text_low
        or "kcrctab" in text_low
        or "crc_symbol" in text_low
        or "disable_exports" in text_low
    )


def _has_never_primitive_kw(text_low: str) -> bool:
    return (
        "ksymtab" in text_low
        or "kstrtab" in text_low
        or "kcrctab" in text_low
        or "crc_symbol" in text_low
        or "disable_exports" in text_low
    )


def _find_forbidden_paste_hit(view: str, low: str) -> Optional[str]:
    """Fast exact matcher for forbidden export-adjacent token-pasting and ___?PASTE(."""
    if "paste" in low:
        mp = _get_re("PASTE_BUILTIN").search(view)
        if mp is not None:
            return mp.group(0)
    if "##" not in view and "%:%:" not in view:
        return None
    n = len(view)
    side_re = _get_re("PASTE_SIDE_KW")
    for m in _get_re("PASTE_OP").finditer(view):
        s = m.start()
        e = m.end()
        op_tok = m.group(0)
        # Left adjacent identifier
        i = s - 1
        while i >= 0 and view[i] in WS_CHAR_SET:
            i -= 1
        if i >= 0 and view[i] in IDENT_CHAR_SET:
            j = i
            while j > 0 and view[j - 1] in IDENT_CHAR_SET:
                j -= 1
            left_id = view[j : i + 1]
            if side_re.search(left_id) is not None:
                return f"{left_id}{op_tok}"
        # Right adjacent identifier
        k = e
        while k < n and view[k] in WS_CHAR_SET:
            k += 1
        if k < n and view[k] in IDENT_CHAR_SET:
            r = k + 1
            while r < n and view[r] in IDENT_CHAR_SET:
                r += 1
            right_id = view[k:r]
            if side_re.search(right_id) is not None:
                return f"{op_tok}{right_id}"
    return None


def _count_forbidden_paste(view: str, low: str) -> int:
    """Count forbidden export-adjacent paste and ___?PASTE hits."""
    cnt = len(_get_re("PASTE_BUILTIN").findall(view)) if "paste" in low else 0
    if "##" not in view and "%:%:" not in view:
        return cnt
    n = len(view)
    side_re = _get_re("PASTE_SIDE_KW")
    for m in _get_re("PASTE_OP").finditer(view):
        s = m.start()
        e = m.end()
        i = s - 1
        while i >= 0 and view[i] in WS_CHAR_SET:
            i -= 1
        if i >= 0 and view[i] in IDENT_CHAR_SET:
            j = i
            while j > 0 and view[j - 1] in IDENT_CHAR_SET:
                j -= 1
            if side_re.search(view[j : i + 1]) is not None:
                cnt += 1
        k = e
        while k < n and view[k] in WS_CHAR_SET:
            k += 1
        if k < n and view[k] in IDENT_CHAR_SET:
            r = k + 1
            while r < n and view[r] in IDENT_CHAR_SET:
                r += 1
            if side_re.search(view[k:r]) is not None:
                cnt += 1
    return cnt


def _strip_paste_ops(text: str) -> str:
    """Fast exact equivalent of re.sub(r'\\s*(?:##|%:%:)\\s*', '', text) anchored on ## / %:%:."""
    n = len(text)
    out: List[str] = []
    prev = 0
    for m in _get_re("PASTE_OP").finditer(text):
        s = m.start()
        e = m.end()
        while s > prev and text[s - 1] in WS_CHAR_SET:
            s -= 1
        while e < n and text[e] in WS_CHAR_SET:
            e += 1
        out.append(text[prev:s])
        prev = e
    if prev == 0:
        return text
    out.append(text[prev:])
    return "".join(out)


def _collapse_paste_and_strlit(text: str, text_low: Optional[str] = None) -> str:
    """Collapse '##'/'%:%:', fold ___?PASTE(...), and join/decode C string literals."""
    has_hash_paste = "##" in text or "%:%:" in text
    has_quote = '"' in text
    low = text.lower() if text_low is None else text_low
    has_paste_kw = "paste" in low
    needs_str_work = has_quote and (
        "\\" in text
        or (text.count('"') >= 4 and _get_re("C_STRLIT_NEED").search(text) is not None)
    )
    if not has_hash_paste and not has_paste_kw and not needs_str_work:
        return text
    cur = text
    if has_hash_paste:
        cur = _strip_paste_ops(cur)
    if has_paste_kw or (has_hash_paste and "paste" in cur.lower()):
        fold_re = _get_re("PASTE_FOLD")
        for _ in range(8):
            nxt = fold_re.sub(r"\1\2", cur)
            if nxt == cur:
                break
            cur = nxt
    if '"' in cur and (
        "\\" in cur
        or (cur.count('"') >= 4 and _get_re("C_STRLIT_NEED").search(cur) is not None)
    ):
        cur = _get_re("C_STRLIT_WORK").sub(_join_and_decode_strlit_seq, cur)
    return cur


def _single_view_export_counts(view: str) -> Tuple[int, int, int, int, int]:
    low = view.lower()
    if _has_export_kw(low):
        c_exp = len(_get_re("FORBIDDEN_EXPORT").findall(view))
        c_never = (
            len(_get_re("NEVER_ALLOWED_RAW_EXPORT_PRIMITIVE").findall(view))
            if _has_never_primitive_kw(low)
            else 0
        )
    else:
        c_exp = 0
        c_never = 0
    c_paste = _count_forbidden_paste(view, low)
    has_hash_paste = "##" in view or "%:%:" in view
    has_paste_kw = "paste" in low
    if not has_hash_paste and not has_paste_kw:
        if '"' not in view or (
            "\\" not in view
            and (view.count('"') < 4 or _get_re("C_STRLIT_NEED").search(view) is None)
        ):
            return (c_exp, c_paste, c_never, c_exp, c_never)
        d_exp = 0
        d_never = 0
        for m in _get_re("C_STRLIT_WORK").finditer(view):
            raw_tok = m.group(0)
            dec_tok = _join_and_decode_strlit_seq(m)
            if dec_tok == raw_tok:
                continue
            rlow = raw_tok.lower()
            r_exp = len(_get_re("FORBIDDEN_EXPORT").findall(raw_tok)) if _has_export_kw(rlow) else 0
            r_never = (
                len(_get_re("NEVER_ALLOWED_RAW_EXPORT_PRIMITIVE").findall(raw_tok))
                if r_exp and _has_never_primitive_kw(rlow)
                else 0
            )
            dlow = dec_tok.lower()
            a_exp = len(_get_re("FORBIDDEN_EXPORT").findall(dec_tok)) if _has_export_kw(dlow) else 0
            a_never = (
                len(_get_re("NEVER_ALLOWED_RAW_EXPORT_PRIMITIVE").findall(dec_tok))
                if a_exp and _has_never_primitive_kw(dlow)
                else 0
            )
            d_exp += a_exp - r_exp
            d_never += a_never - r_never
        return (c_exp, c_paste, c_never, c_exp + d_exp, c_never + d_never)
    collapsed = _collapse_paste_and_strlit(view, low)
    if collapsed is view:
        return (c_exp, c_paste, c_never, c_exp, c_never)
    clow = collapsed.lower()
    if _has_export_kw(clow):
        c_cexp = len(_get_re("FORBIDDEN_EXPORT").findall(collapsed))
        c_cnever = (
            len(_get_re("NEVER_ALLOWED_RAW_EXPORT_PRIMITIVE").findall(collapsed))
            if _has_never_primitive_kw(clow)
            else 0
        )
    else:
        c_cexp = 0
        c_cnever = 0
    return (c_exp, c_paste, c_never, c_cexp, c_cnever)


def export_match_counts(text: str) -> Tuple[int, ...]:
    """Compute forbidden export/ksymtab/paste match counts across all three views.

    View A: raw text.
    View B: trigraph & continuation-spliced text (zero quote/comment lexer state).
    View C: trigraph & continuation-spliced + comment-stripped text.
    Deduplicates identical views without weakening any check.
    """
    view_a = text
    view_b = splice_c_continuations(view_a)
    view_c = _strip_comments_only(view_b)
    cnt_a = _single_view_export_counts(view_a)
    cnt_b = cnt_a if view_b is view_a else _single_view_export_counts(view_b)
    cnt_c = cnt_b if view_c is view_b else _single_view_export_counts(view_c)
    return cnt_a + cnt_b + cnt_c


def _find_export_hit_in_view(vname: str, view: str) -> Optional[str]:
    low = view.lower()
    if _has_export_kw(low):
        if _has_never_primitive_kw(low):
            m_never = _get_re("NEVER_ALLOWED_RAW_EXPORT_PRIMITIVE").search(view)
            if m_never is not None:
                return f"{vname}:primitive:{m_never.group(0)}"
        m_exp = _get_re("FORBIDDEN_EXPORT").search(view)
        if m_exp is not None:
            return f"{vname}:{m_exp.group(0)}"
    paste_hit = _find_forbidden_paste_hit(view, low)
    if paste_hit is not None:
        return f"{vname}:paste:{paste_hit}"
    has_hash_paste = "##" in view or "%:%:" in view
    has_paste_kw = "paste" in low
    if has_hash_paste or has_paste_kw:
        if len(view) > 4096 and not has_paste_kw:
            paste_segs: List[str] = []
            if "##" in view:
                paste_segs.append(_extract_lines_with_sub(view, "##"))
            if "%:%:" in view:
                paste_segs.append(_extract_lines_with_sub(view, "%:%:"))
            paste_seg = "\n".join(paste_segs)
            p_coll = _collapse_paste_and_strlit(paste_seg)
            if p_coll is not paste_seg:
                plow = p_coll.lower()
                if _has_export_kw(plow):
                    if _has_never_primitive_kw(plow):
                        m_cnever = _get_re("NEVER_ALLOWED_RAW_EXPORT_PRIMITIVE").search(p_coll)
                        if m_cnever is not None:
                            return f"{vname}:decoded-primitive:{m_cnever.group(0)}"
                    m_coll = _get_re("FORBIDDEN_EXPORT").search(p_coll)
                    if m_coll is not None:
                        return f"{vname}:pasted:{m_coll.group(0)}"
        else:
            collapsed = _collapse_paste_and_strlit(view, low)
            if collapsed is not view:
                clow = collapsed.lower()
                if _has_export_kw(clow):
                    if _has_never_primitive_kw(clow):
                        m_cnever = _get_re("NEVER_ALLOWED_RAW_EXPORT_PRIMITIVE").search(collapsed)
                        if m_cnever is not None:
                            return f"{vname}:decoded-primitive:{m_cnever.group(0)}"
                    m_coll = _get_re("FORBIDDEN_EXPORT").search(collapsed)
                    if m_coll is not None:
                        return f"{vname}:pasted:{m_coll.group(0)}"
            return None
    if '"' in view and (
        "\\" in view
        or (view.count('"') >= 4 and _get_re("C_STRLIT_NEED").search(view) is not None)
    ):
        str_view = _extract_lines_with_sub(view, '"') if len(view) > 2048 else view
        if "\\" in str_view or (
            str_view.count('"') >= 4 and _get_re("C_STRLIT_NEED").search(str_view) is not None
        ):
            for m in _get_re("C_STRLIT_WORK").finditer(str_view):
                dec_tok = _join_and_decode_strlit_seq(m)
                dlow = dec_tok.lower()
                if _has_export_kw(dlow):
                    if _has_never_primitive_kw(dlow):
                        m_cnever = _get_re("NEVER_ALLOWED_RAW_EXPORT_PRIMITIVE").search(dec_tok)
                        if m_cnever is not None:
                            return f"{vname}:decoded-primitive:{m_cnever.group(0)}"
                    m_coll = _get_re("FORBIDDEN_EXPORT").search(dec_tok)
                    if m_coll is not None:
                        return f"{vname}:pasted:{m_coll.group(0)}"
    return None


def find_forbidden_export_hit(text: str, spliced: Optional[str] = None) -> Optional[str]:
    """Return a short diagnostic token if any of Views A/B/C hits export/ksymtab/paste rules."""
    view_a = text
    hit = _find_export_hit_in_view("raw", view_a)
    if hit is not None:
        return hit
    view_b = splice_c_continuations(view_a) if spliced is None else spliced
    if view_b is not view_a:
        hit = _find_export_hit_in_view("spliced", view_b)
        if hit is not None:
            return hit
    view_c = _strip_comments_only(view_b)
    if view_c is not view_b:
        hit = _find_export_hit_in_view("stripped", view_c)
        if hit is not None:
            return hit
    return None


def _extract_lines_with_sub(text: str, sub: str) -> str:
    """Extract only lines containing sub (preserving order) via C str.find."""
    if len(text) <= 2048:
        return text
    out: List[str] = []
    pos = 0
    last_ls = -1
    while True:
        idx = text.find(sub, pos)
        if idx < 0:
            break
        ls = text.rfind("\n", 0, idx) + 1
        le = text.find("\n", idx)
        if ls != last_ls:
            out.append(text[ls:] if le < 0 else text[ls:le])
            last_ls = ls
        if le < 0:
            break
        pos = le + 1
    return "\n".join(out)


def _ends_with_dangling_cont(text: str) -> bool:
    s = text.rstrip(" \t")
    return s.endswith("\\") or s.endswith("??/")


def _find_whole_word(text: str, words: Tuple[str, ...]) -> Optional[str]:
    """Fast C str.find whole-word matcher mathematically equivalent to \\b(?:w1|w2|...)\\b."""
    n = len(text)
    for w in words:
        pos = text.find(w)
        if pos < 0:
            continue
        wlen = len(w)
        while pos >= 0:
            if (pos == 0 or text[pos - 1] not in IDENT_CHAR_SET) and (
                pos + wlen == n or text[pos + wlen] not in IDENT_CHAR_SET
            ):
                return w
            pos = text.find(w, pos + wlen)
    return None


def _count_whole_words(text: str, words: Tuple[str, ...]) -> int:
    """Count total whole-word occurrences of words in text via C str.find."""
    n = len(text)
    total = 0
    for w in words:
        pos = text.find(w)
        if pos < 0:
            continue
        wlen = len(w)
        while pos >= 0:
            if (pos == 0 or text[pos - 1] not in IDENT_CHAR_SET) and (
                pos + wlen == n or text[pos + wlen] not in IDENT_CHAR_SET
            ):
                total += 1
            pos = text.find(w, pos + wlen)
    return total


def _has_header_paste_exact_sub(text: str, low: str) -> bool:
    return (
        ("CAT" in text and _find_whole_word(text, ("CAT", "CAT1", "CAT2", "CAT2_", "CAT3", "CAT3_", "__CAT")) is not None)
        or ("EVAL" in text and _find_whole_word(text, ("EVAL",)) is not None)
        or ("_AC" in text and _find_whole_word(text, ("_AC", "__AC")) is not None)
        or "btree" in low
        or "ipset_token" in low
        or "uverbs" in low
        or "cast_to_u64" in low
        or "get_buffers" in low
        or "ef4_val" in low
        or "efx_val" in low
        or "request_value_" in low
        or "struct_name_" in low
        or "_gp_all" in low
        or "_port_all" in low
    )


def _has_sec_asm_wrap_sub(text: str, low: str) -> bool:
    return (
        ("SEC" in text and _find_whole_word(text, ("SEC",)) is not None)
        or "pci_fixup_section" in low
        or "per_cpu_section" in low
        or "pcpu_attrs" in low
        or "kentry" in low
        or "define_initcall" in low
        or "acpi_declare_probe_entry" in low
        or "_of_declare" in low
        or "elfnote" in low
        or "define_vvar" in low
        or "bpf_annotate_kv_pair" in low
        or "asm_volatile_goto" in low
        or "_bug_flags" in low
        or "alias_mv" in low
        or "define_machine" in low
        or "nfit_test_watermark" in low
    )


def _is_valid_include_arg(inc_arg: str) -> bool:
    """Exact fast equivalent of PP_INCLUDE_VALID_ARG + no '..' / '//' check."""
    if len(inc_arg) < 5:
        return False
    ch0 = inc_arg[0]
    if not ((ch0 == "<" and inc_arg[-1] == ">") or (ch0 == '"' and inc_arg[-1] == '"')):
        return False
    inner = inc_arg[1:-1]
    if not inner.endswith(".h") or ".." in inner or "//" in inner:
        return False
    if inner[0] not in INC_PATH_FIRST_SET:
        return False
    for ch in inner:
        if ch not in INC_PATH_CHAR_SET:
            return False
    return True


def _check_pp_directives_text(
    pp_lines: str,
    is_tier0: bool,
    check_includes: bool,
    file_label: str = "",
) -> Optional[str]:
    """Enforce closed R9 preprocessor directive rules on Phase-3 normalized '#' lines."""
    if not pp_lines or "#" not in pp_lines:
        return None
    for full_line in pp_lines.split("\n"):
        s = full_line.lstrip(" \t")
        if not s.startswith("#"):
            continue
        after_hash = s[1:].lstrip(" \t")
        if not after_hash:
            continue
        c0 = after_hash[0]
        if "0" <= c0 <= "9":
            return "pp-linemarker-forbidden"
        if c0 not in IDENT_CHAR_SET:
            continue
        klen = 1
        n_ah = len(after_hash)
        while klen < n_ah and after_hash[klen] in IDENT_CHAR_SET:
            klen += 1
        kw = after_hash[:klen]
        rest = after_hash[klen:]
        if kw == "undef":
            return f"pp-undef-forbidden:{full_line.strip()[:80]}"
        if kw == "pragma":
            return f"pp-pragma-forbidden:{full_line.strip()[:80]}"
        if kw == "line":
            return f"pp-line-forbidden:{full_line.strip()[:80]}"
        if kw == "include_next":
            return f"pp-include-next-forbidden:{full_line.strip()[:80]}"
        if kw == "include":
            if check_includes:
                inc_arg = rest.strip()
                if not _is_valid_include_arg(inc_arg):
                    return f"pp-invalid-include:{full_line.strip()[:80]}"
                hdr_low = inc_arg[1:-1].lower()
                hdr_base = hdr_low.rsplit("/", 1)[-1]
                if (
                    hdr_low in FORBIDDEN_INCLUDE_HEADERS
                    or hdr_base in FORBIDDEN_INCLUDE_HEADER_BASENAMES
                ):
                    return f"pp-forbidden-export-header:{full_line.strip()[:80]}"
            continue
        if kw == "define":
            if not rest or rest[0] not in (" ", "\t"):
                return f"pp-define-malformed:{full_line.strip()[:80]}"
            after_sp = rest.lstrip(" \t")
            if not after_sp or after_sp[0] not in IDENT_CHAR_SET or ("0" <= after_sp[0] <= "9"):
                return f"pp-define-malformed:{full_line.strip()[:80]}"
            mlen = 1
            n_as = len(after_sp)
            while mlen < n_as and after_sp[mlen] in IDENT_CHAR_SET:
                mlen += 1
            mname = after_sp[:mlen]
            is_func_tight = mlen < n_as and after_sp[mlen] == "("
            is_upper_ok = mname[0] in UPPER_ALPHA_SET and all(
                ch in UPPER_IDENT_CHAR_SET for ch in mname
            )
            if not is_upper_ok:
                if is_tier0:
                    if (
                        not is_func_tight
                        or mname not in ALLOWED_EXACT_LOWERCASE_FUNC_DEFINES_TIER0
                        or _get_re("BBR_PARAM_WHITELIST").fullmatch(full_line) is None
                    ):
                        return f"pp-define-non-uppercase:{mname}"
                else:
                    if (
                        not is_func_tight
                        or (file_label, mname) not in ALLOWED_EXACT_LOWERCASE_FUNC_DEFINES_PATCH
                    ):
                        return f"pp-define-non-uppercase:{mname}"
            else:
                if (
                    mname in FORBIDDEN_UPPERCASE_DEFINE_EXACT
                    or mname.startswith(FORBIDDEN_UPPERCASE_DEFINE_PREFIXES)
                    or "EXPORT" in mname
                    or "SYMBOL" in mname
                    or "KSYMTAB" in mname
                    or "KSTRTAB" in mname
                    or "KCRCTAB" in mname
                    or "CRC_SYMBOL" in mname
                    or "DISABLE_EXPORTS" in mname
                    or "PASTE" in mname
                    or "CONCAT" in mname
                    or "GLUE" in mname
                ):
                    return f"pp-define-forbidden-macro:{mname}"
            continue
        if kw == "if" and check_includes:
            r_cond = rest.lstrip(" \t")
            if r_cond and r_cond[0] in ("0", "(", "!", "f", "F"):
                if _get_re("ALWAYS_FALSE_PP_IF").match(full_line) is not None:
                    return f"always-false-if:{full_line.strip()[:80]}"
    return None


def _check_c_lexical_pp_guards(
    raw_text: str,
    is_tier0: bool,
    check_includes: bool,
    spliced: Optional[str] = None,
    pp_text_pre: Optional[str] = None,
    code_only_pre: Optional[str] = None,
    file_label: str = "",
) -> Optional[str]:
    """Enforce closed R9 C lexical, paste-macro, inline asm, ELF section, #include, and pure-positive PP guards."""
    spl = splice_c_continuations(raw_text) if spliced is None else spliced

    # 1. Explicit ISO C digraph ban (%:, %:%:, <:, :>, <%, %>) outside comments & string/char literals
    has_raw_dg = (
        "%:" in raw_text
        or "<:" in raw_text
        or ":>" in raw_text
        or "<%" in raw_text
        or "%>" in raw_text
    )
    if has_raw_dg or (
        ("\\" in raw_text or "??/" in raw_text)
        and ("%" in raw_text or "<" in raw_text or ":" in raw_text)
    ):
        bs_spl = _splice_bs_continuations_only(raw_text)
        if (
            "%:" in bs_spl
            or "<:" in bs_spl
            or ":>" in bs_spl
            or "<%" in bs_spl
            or "%>" in bs_spl
        ):
            if not is_tier0 and check_includes and "%:" in bs_spl:
                if _get_re("C_RAW_DIGRAPH_PP").search(bs_spl) is not None:
                    return "digraph-pp:%:"
            bs_code = _strip_comments_and_str_contents(bs_spl)
            m_dg = _get_re("C_DIGRAPH").search(bs_code)
            if m_dg is not None:
                return f"digraph:{m_dg.group(0)}"

    # 2. Pure closed ## ban, header paste macros, inline asm, bare attribute/section/addressable,
    #    parameterized section/asm/export wrappers, and _Pragma/__pragma (outside comments & strings)
    spl_low = spl.lower()
    has_paste_cand = "##" in spl
    has_asm_cand = "asm" in spl_low
    has_sec_attr_cand = (
        "section" in spl_low or "attribute" in spl_low or "addressable" in spl_low
    )
    has_pragma_cand = "pragma" in spl_low
    has_hpaste_fam = "paste" in spl_low or "concat" in spl_low or "glue" in spl_low
    has_hpaste_exact = _has_header_paste_exact_sub(spl, spl_low)
    has_sec_wrap = _has_sec_asm_wrap_sub(spl, spl_low)

    if (
        has_paste_cand
        or has_asm_cand
        or has_sec_attr_cand
        or has_pragma_cand
        or has_hpaste_fam
        or has_hpaste_exact
        or has_sec_wrap
    ):
        code_only = (
            _strip_comments_and_str_contents(spl)
            if code_only_pre is None
            else code_only_pre
        )
        code_low = code_only.lower()
        if has_paste_cand and "##" in code_only:
            if not is_tier0:
                return "token-paste:##"
            wl_re = _get_re("BBR_PARAM_WHITELIST")
            paste_lines = _extract_lines_with_sub(code_only, "##")
            for ln in paste_lines.split("\n"):
                if "##" in ln and wl_re.fullmatch(ln) is None:
                    return f"token-paste:{ln.strip()[:80]}"
        if has_hpaste_fam and (
            "paste" in code_low or "concat" in code_low or "glue" in code_low
        ):
            m_hp = _get_re("HEADER_PASTE_FAMILY").search(code_only)
            if m_hp is not None:
                return f"header-paste-macro:{m_hp.group(0)}"
        if has_hpaste_exact:
            w_hpe = _find_whole_word(code_only, BARE_HEADER_PASTE_EXACT_WORDS)
            if w_hpe is not None:
                return f"header-paste-macro:{w_hpe}"
        if has_asm_cand and "asm" in code_low:
            w_asm = _find_whole_word(code_only, BARE_INLINE_ASM_WORDS)
            if w_asm is not None:
                return f"inline-asm:{w_asm}"
        if has_sec_attr_cand and (
            "section" in code_low or "attribute" in code_low or "addressable" in code_low
        ):
            w_sec = _find_whole_word(code_only, BARE_SECTION_ATTR_WORDS)
            if w_sec is not None:
                return f"custom-section:{w_sec}"
        if has_sec_wrap:
            w_sw = _find_whole_word(code_only, BARE_SECTION_WRAPPER_WORDS)
            if w_sw is not None:
                return f"section-wrapper-macro:{w_sw}"
            w_aw = _find_whole_word(code_only, BARE_ASM_EXPORT_WRAPPER_WORDS)
            if w_aw is not None:
                return f"asm-export-wrapper-macro:{w_aw}"
        if has_pragma_cand and "pragma" in code_low:
            w_pr = _find_whole_word(code_only, BARE_PRAGMA_WORDS)
            if w_pr is not None:
                return f"pragma-op:{w_pr}"

    # 3. Preprocessor directive guards (Phase-3 single-space block comment normalized)
    if "#" in spl:
        pp_text = (
            _strip_comments_to_space(spl)
            if pp_text_pre is None
            else pp_text_pre
        )
        pp_lines = _extract_lines_with_sub(pp_text, "#")
        pp_hit = _check_pp_directives_text(
            pp_lines,
            is_tier0=is_tier0,
            check_includes=check_includes,
            file_label=file_label,
        )
        if pp_hit is not None:
            return pp_hit

    return None


def find_tier0_extra_forbidden_hit(
    src_text: str,
    spliced: Optional[str] = None,
    stripped: Optional[str] = None,
    pp_text: Optional[str] = None,
    code_only: Optional[str] = None,
    file_label: str = "",
) -> Optional[str]:
    """Check Tier 0 C source for forbidden digraph/trigraph/dangling-cont/paste/asm/section/pp tokens."""
    if "%:%:" in src_text:
        return "digraph:%:%:"
    if "??" in src_text:
        m_tri = _get_re("C_TRIGRAPH").search(src_text)
        if m_tri is not None:
            return f"trigraph:{m_tri.group(0)}"
    trimmed = src_text[:-1] if src_text.endswith("\n") else src_text
    if (trimmed.endswith("\\") or "??/" in trimmed[-16:]) and _ends_with_dangling_cont(trimmed):
        return "dangling-eof-continuation"
    low_src = src_text.lower()
    if "symbol" in low_src:
        m_orph = _get_re("ORPHAN_SYM").search(src_text)
        if m_orph is not None:
            return f"orphan-symbol:{m_orph.group(0).strip()}"
    spl = splice_c_continuations(src_text) if spliced is None else spliced
    lex_hit = _check_c_lexical_pp_guards(
        src_text,
        is_tier0=True,
        check_includes=True,
        spliced=spl,
        pp_text_pre=pp_text,
        code_only_pre=code_only,
        file_label=file_label,
    )
    if lex_hit is not None:
        return lex_hit
    if stripped is not None and stripped is not spl and "#" in stripped:
        low_str = stripped.lower()
        if (
            "export" in low_str
            or "symbol" in low_str
            or _has_never_primitive_kw(low_str)
        ):
            m_ppdef = _get_re("PP_DEFINE_UNDEF_EXP").search(stripped)
            if m_ppdef is not None:
                return f"pp-export-macro:{m_ppdef.group(0).strip()}"
    return None


def _scan_comment_string_state(text: str) -> Tuple[int, int, int]:
    """Return (unclosed_block_comment_count, stray_comment_close_count, unclosed_dquote_count)."""
    if "/*" not in text and "*/" not in text and '"' not in text:
        return (0, 0, 0)
    unclosed_open = 0
    stray_close = 0
    unclosed_quote = 0
    for m in _get_re("C_COMMENT_STATE").finditer(text):
        if m.group(1) is not None:
            unclosed_open += 1
        elif m.group(2) is not None:
            stray_close += 1
        elif m.group(3) is not None:
            unclosed_quote += 1
    return (unclosed_open, stray_close, unclosed_quote)


def _norm_lines_preserve_count(lines: List[str]) -> List[str]:
    """Normalize trigraphs, splice continuations, and apply ISO C Phase-3 single-space block comment merging while preserving physical line count."""
    n = len(lines)
    if n == 0:
        return []
    work = list(lines)
    # Phase 1: normalize ??/ and ??= per line
    tri_re: Optional[re.Pattern] = None
    for i in range(n):
        ln = work[i]
        if "??" in ln:
            if tri_re is None:
                tri_re = _get_re("C_TRIGRAPH_SUB")
            work[i] = tri_re.sub(_trigraph_sub_cb, ln)
    # Phase 2: splice trailing backslash continuations onto starting line (empty string in continued slots)
    i = 0
    while i < n:
        ln = work[i]
        if "\\" in ln and ln.rstrip(" \t").endswith("\\"):
            parts = [ln.rstrip(" \t")[:-1]]
            j = i + 1
            while j < n:
                nxt = work[j]
                work[j] = ""
                if "\\" in nxt and nxt.rstrip(" \t").endswith("\\"):
                    parts.append(nxt.rstrip(" \t")[:-1])
                    j += 1
                else:
                    parts.append(nxt)
                    j += 1
                    break
            work[i] = "".join(parts)
            i = j
            continue
        i += 1
    # Phase 2b: normalize ISO C digraphs '%:%:' -> '##' and '%:' -> '#' after continuation splicing
    dg_re: Optional[re.Pattern] = None
    for i in range(n):
        ln = work[i]
        if "%:" in ln:
            if dg_re is None:
                dg_re = _get_re("C_DIGRAPH_HASH_SUB")
            work[i] = dg_re.sub(_digraph_hash_sub_cb, ln)
    # Phase 3: ISO C99 §5.1.1.2 single-space block comment merging with exact physical line count preservation.
    # A multiline /* ... */ spanning lines i..j merges line j's post-'*/' remainder back onto line i with " "
    # and emits "" for swallowed lines i+1..j (handling chained /*\n*/ ... /*\n*/, strings/chars, and //).
    joined = "\n".join(work)
    if "/*" not in joined and "//" not in joined:
        return work
    parts = C_COMMENT_LEX_RE.split(joined)
    out: List[str] = []
    cur: List[str] = []
    swallowed_nls = 0
    for idx, part in enumerate(parts):
        if idx & 1:
            ch0 = part[0]
            if ch0 == '"' or ch0 == "'":
                cur.append(part)
            else:
                cur.append(" ")
                if "\n" in part:
                    swallowed_nls += part.count("\n")
        else:
            if "\n" not in part:
                cur.append(part)
            else:
                segs = part.split("\n")
                cur.append(segs[0])
                out.append("".join(cur))
                if swallowed_nls:
                    out.extend([""] * swallowed_nls)
                    swallowed_nls = 0
                if len(segs) > 2:
                    out.extend(segs[1:-1])
                cur = [segs[-1]]
    out.append("".join(cur))
    if swallowed_nls:
        out.extend([""] * swallowed_nls)
    return out


def _simulate_pp_stack(
    entries: List[Tuple[int, str, str]],
) -> Tuple[int, int, Tuple[Tuple[int, str, str], ...], Dict[int, Tuple[object, ...]], List[str], List[str]]:
    """Track preprocessor conditional stack and normalized '#' lines across aligned hunk stream entries."""
    norm_lines = _norm_lines_preserve_count([b for _, _, b in entries])
    delta = 0
    stack: List[Tuple[Tuple[str, str], ...]] = []
    outer_branches: List[Tuple[int, str, str]] = []
    outer_endifs = 0
    ctx_exp_states: Dict[int, Tuple[object, ...]] = {}
    plus_false_ifs: List[str] = []
    pp_norm_lines: List[str] = []
    pp_cond_re = _get_re("PP_COND")

    for (idx, op, orig), nln in zip(entries, norm_lines):
        if op == " " and (
            (_has_export_kw(orig.lower()) and _get_re("FORBIDDEN_EXPORT").search(orig) is not None)
            or (_has_export_kw(nln.lower()) and _get_re("FORBIDDEN_EXPORT").search(nln) is not None)
        ):
            ctx_exp_states[idx] = (
                delta,
                tuple(stack),
                tuple(outer_branches),
                outer_endifs,
            )
        if "#" in nln:
            pp_norm_lines.append(nln)
            mm = pp_cond_re.match(nln)
            if mm is not None:
                kw = mm.group(1)
                rest = " ".join(mm.group(2).split())
                if kw == "if" and op == "+" and rest and rest[0] in ("0", "(", "!", "f", "F"):
                    if _get_re("ALWAYS_FALSE_PP_IF").match(nln) is not None:
                        plus_false_ifs.append(nln.strip())
                if kw in ("if", "ifdef", "ifndef"):
                    delta += 1
                    stack.append(((kw, rest),))
                elif kw in ("elif", "else"):
                    if stack:
                        stack[-1] = stack[-1] + ((kw, rest),)
                    else:
                        outer_branches.append((delta, kw, rest))
                elif kw == "endif":
                    delta -= 1
                    if stack:
                        stack.pop()
                    else:
                        outer_endifs += 1

    return (delta, outer_endifs, tuple(outer_branches), ctx_exp_states, plus_false_ifs, pp_norm_lines)


def export_pp_signatures(
    text: str,
) -> Tuple[
    Tuple[Tuple[str, str, str, int, Tuple[Tuple[Tuple[str, str], ...], ...]], ...],
    Tuple[str, ...],
    Tuple[Tuple[str, str], ...],
]:
    """Compute whole-file export signatures, exported symbol set S, and any #define/#undef shadowing S."""
    norm_lines = _norm_lines_preserve_count(split_lf_lines(text))
    pp_stack: List[Tuple[Tuple[str, str], ...]] = []
    unmatched_endif = 0
    sigs: List[Tuple[str, str, str, int, Tuple[Tuple[Tuple[str, str], ...], ...]]] = []
    exported_syms: Set[str] = set()
    pp_defs_undefs: List[Tuple[str, str]] = []
    non_pp_lines: List[str] = []
    pp_cond_re = _get_re("PP_COND")
    pp_def_undef_re = _get_re("PP_DEFINE_UNDEF_ANY")
    exp_call_re = _get_re("EXPORT_CALL_SYM")

    for nln in norm_lines:
        if "#" in nln:
            mm = pp_cond_re.match(nln)
            if mm is not None:
                kw = mm.group(1)
                rest = " ".join(mm.group(2).split())
                if kw in ("if", "ifdef", "ifndef"):
                    pp_stack.append(((kw, rest),))
                elif kw in ("elif", "else"):
                    if pp_stack:
                        pp_stack[-1] = pp_stack[-1] + ((kw, rest),)
                    else:
                        pp_stack.append(((kw, rest),))
                elif kw == "endif":
                    if pp_stack:
                        pp_stack.pop()
                    else:
                        unmatched_endif += 1
                continue
            md = pp_def_undef_re.match(nln)
            if md is not None:
                pp_defs_undefs.append((md.group(1), md.group(2)))
                continue
            if nln.lstrip().startswith("#"):
                continue
        non_pp_lines.append(nln)
        if _has_export_kw(nln.lower()) and _get_re("FORBIDDEN_EXPORT").search(nln) is not None:
            norm_s = " ".join(nln.split())
            stk_tup = tuple(pp_stack)
            found_call = False
            for em in exp_call_re.finditer(nln):
                found_call = True
                exported_syms.add(em.group(2))
                sigs.append((em.group(1), em.group(2), norm_s, unmatched_endif, stk_tup))
            if not found_call:
                sigs.append(("", "", norm_s, unmatched_endif, stk_tup))

    if non_pp_lines:
        non_pp_joined = "\n".join(non_pp_lines)
        if "EXPORT_" in non_pp_joined and "SYMBOL" in non_pp_joined:
            for em in exp_call_re.finditer(non_pp_joined):
                exported_syms.add(em.group(2))

    shadowed = tuple(
        sorted({(kw, name) for kw, name in pp_defs_undefs if name in exported_syms})
    )
    return (tuple(sigs), tuple(sorted(exported_syms)), shadowed)


def _snapshot_whole_file_export_counts(
    root_dir: str,
    ch_files: List[str],
) -> Dict[str, Optional[Tuple[Tuple[int, ...], Tuple[object, ...]]]]:
    """Snapshot whole-file 3-view export_match_counts and export_pp_signatures for every affected .c/.h file."""
    root_str = os.fspath(root_dir)
    snap: Dict[str, Optional[Tuple[Tuple[int, ...], Tuple[object, ...]]]] = {}
    for rel in ch_files:
        p = os.path.join(root_str, rel)
        if os.path.isfile(p):
            with open(p, "rb") as fh:
                txt = fh.read().decode("utf-8", errors="replace")
            snap[rel] = (export_match_counts(txt), export_pp_signatures(txt))
        else:
            snap[rel] = None
    return snap


def _verify_whole_file_export_conservation(
    root_dir: str,
    ch_files: List[str],
    before_snap: Dict[str, Optional[Tuple[Tuple[int, ...], Tuple[object, ...]]]],
) -> List[str]:
    """Verify strict whole-file before == after export count, pp-stack signature, and zero-shadowing conservation."""
    root_str = os.fspath(root_dir)
    errs: List[str] = []
    zero_counts = (0,) * 15
    empty_sig_bundle: Tuple[object, ...] = ((), (), ())
    for rel in ch_files:
        p = os.path.join(root_str, rel)
        if not os.path.isfile(p):
            errs.append(f"whole-file conservation: missing post-apply target '{rel}'")
            continue
        with open(p, "rb") as fh:
            after_txt = fh.read().decode("utf-8", errors="replace")
        after_counts = export_match_counts(after_txt)
        after_sig_bundle = export_pp_signatures(after_txt)
        before_entry = before_snap.get(rel)
        if before_entry is None:
            expected_counts = zero_counts
            expected_sig_bundle = empty_sig_bundle
        else:
            expected_counts, expected_sig_bundle = before_entry
        if after_counts != expected_counts:
            errs.append(
                f"whole-file EXPORT_SYMBOL conservation failed for '{rel}': "
                f"before={expected_counts}, after={after_counts}"
            )
        before_sigs, before_syms, _ = expected_sig_bundle
        after_sigs, after_syms, after_shadowed = after_sig_bundle
        if after_sigs != before_sigs or after_syms != before_syms:
            errs.append(
                f"whole-file EXPORT_SYMBOL pp-stack signature conservation failed for '{rel}': "
                f"before_count={len(before_sigs)}, after_count={len(after_sigs)}"
            )
        if after_shadowed:
            errs.append(
                f"whole-file EXPORT_SYMBOL macro shadowing forbidden for '{rel}': "
                f"shadowed={list(after_shadowed)}"
            )
    return errs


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

    forbid_m_tup = (
        forbid_m_prefixes_low
        if type(forbid_m_prefixes_low) is tuple
        else tuple(forbid_m_prefixes_low)
    )
    if forbid_m_tup and rel_low.startswith(forbid_m_tup):
        errs.append(f"{pid}: frozen =m module source path forbidden: {relpath}")

    # Branch 1: Explicit kbuild allowlist (root-level kbuild files without subdirectory always forbidden)
    if is_kbuild_file(relpath):
        if "/" not in relpath or relpath not in patch_allow_kbuild:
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
        elif rel_low in FORBIDDEN_HOSTPROG_C_FILES:
            errs.append(
                f"{pid}: C source path '{relpath}' targets forbidden hostprog C source (closed whitelist)"
            )
        elif parts_low[0] == "arch" and "boot" in parts_low[1:]:
            errs.append(
                f"{pid}: C source path '{relpath}' targets forbidden arch/*/boot directory (closed whitelist)"
            )
        elif any(seg in FORBIDDEN_C_DIR_SEGMENTS for seg in parts_low[:-1]):
            errs.append(
                f"{pid}: C source path '{relpath}' targets forbidden vdso/tools/documentation directory (closed whitelist)"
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


def check_no_symlink_escape(
    root_dir: str,
    relpath: str,
    root_label: str = "kernel_dir",
    real_root: Optional[str] = None,
    verified_dirs: Optional[Set[str]] = None,
) -> None:
    """Ensure no component of relpath under root_dir is a symlink and target stays within root_dir."""
    validate_canonical_relpath(relpath)
    resolved_root = os.path.realpath(os.fspath(root_dir)) if real_root is None else real_root
    parts = relpath.split("/")
    cur = resolved_root
    last_idx = len(parts) - 1
    for idx, seg in enumerate(parts):
        cur = os.path.join(cur, seg)
        if idx < last_idx and verified_dirs is not None and cur in verified_dirs:
            continue
        if os.path.islink(cur):
            rel_prefix = "/".join(parts[: idx + 1])
            raise ValueError(
                f"symlink component forbidden under {root_label}: '{rel_prefix}' -> {os.readlink(cur)!r}"
            )
        if idx < last_idx and verified_dirs is not None:
            verified_dirs.add(cur)
    real_target = os.path.realpath(cur) if verified_dirs is None else cur
    try:
        common = os.path.commonpath([resolved_root, real_target])
    except ValueError as exc:
        raise ValueError(
            f"path escapes {root_label}: '{relpath}' resolves to {real_target!r}"
        ) from exc
    if common != resolved_root or real_target == resolved_root:
        raise ValueError(
            f"path escapes {root_label}: '{relpath}' resolves to {real_target!r} outside {resolved_root!r}"
        )


_O_RDONLY_NOFOLLOW = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)


def _read_regular_no_symlink(
    real_root: str,
    relpath: str,
    root_label: str,
    verified_dirs: Set[str],
    skip_relpath_check: bool = False,
) -> Optional[bytes]:
    """Verify no directory or leaf symlink and read file bytes in one O_NOFOLLOW open + single read."""
    if not skip_relpath_check:
        validate_canonical_relpath(relpath)
    slash_pos = relpath.rfind("/")
    root_prefix = "" if real_root == "/" else real_root
    if slash_pos >= 0:
        dir_rel = relpath[:slash_pos]
        if dir_rel not in verified_dirs:
            cur = real_root
            parts = dir_rel.split("/")
            for idx, seg in enumerate(parts):
                cur = f"{root_prefix}/{seg}" if idx == 0 else f"{cur}/{seg}"
                if cur not in verified_dirs:
                    if os.path.islink(cur):
                        rel_prefix = "/".join(parts[: idx + 1])
                        raise ValueError(
                            f"symlink component forbidden under {root_label}: '{rel_prefix}' -> {os.readlink(cur)!r}"
                        )
                    verified_dirs.add(cur)
            verified_dirs.add(dir_rel)
    leaf = f"{root_prefix}/{relpath}"
    if not leaf.startswith(real_root + "/") and real_root != "/":
        raise ValueError(
            f"path escapes {root_label}: '{relpath}' resolves to {leaf!r} outside {real_root!r}"
        )
    try:
        fd = os.open(leaf, _O_RDONLY_NOFOLLOW)
    except OSError as exc:
        import errno as _errno
        if exc.errno == _errno.ELOOP or os.path.islink(leaf):
            raise ValueError(
                f"symlink component forbidden under {root_label}: '{relpath}' -> {os.readlink(leaf)!r}"
            ) from exc
        return None
    try:
        st = os.fstat(fd)
        if (st.st_mode & 0o170000) != 0o100000:
            return None
        size = st.st_size
        if size == 0:
            return b""
        data = os.read(fd, size + 1)
        if len(data) == size:
            return data
        chunks = [data]
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _find_relpath_under_root(root_dir: str, abs_raw_path: str) -> Optional[str]:
    """Return raw POSIX suffix of abs_raw_path under root_dir without resolving symlinks below root_dir."""
    real_root = os.path.realpath(os.fspath(root_dir))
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


def _check_relative_path_no_symlinks(base_dir: str, raw_rel: str) -> None:
    """Reject any symlink component traversed along a relative manifest path."""
    real_base = os.path.realpath(os.fspath(base_dir))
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


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(os.fspath(path), "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _find_forbidden_ctrls(text: str) -> List[str]:
    """Fast exact check for forbidden control/non-LF linebreak characters via C memchr."""
    if text.isascii():
        if (
            "\x00" not in text
            and "\x0b" not in text
            and "\x0c" not in text
            and "\x1c" not in text
            and "\x1d" not in text
            and "\x1e" not in text
        ):
            return []
        return sorted(
            ch for ch in ("\x00", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e") if ch in text
        )
    if (
        "\x00" not in text
        and "\x0b" not in text
        and "\x0c" not in text
        and "\x1c" not in text
        and "\x1d" not in text
        and "\x1e" not in text
        and "\x85" not in text
        and "\u2028" not in text
        and "\u2029" not in text
    ):
        return []
    return sorted(
        ch
        for ch in ("\x00", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")
        if ch in text
    )


def _has_any_hunk_low_kw(all_low: str) -> bool:
    if (
        "export" in all_low
        or "symbol" in all_low
        or "ksymtab" in all_low
        or "kstrtab" in all_low
        or "kcrctab" in all_low
        or "paste" in all_low
        or "concat" in all_low
        or "glue" in all_low
        or "asm" in all_low
        or "section" in all_low
        or "attribute" in all_low
        or "addressable" in all_low
        or "pragma" in all_low
        or "include" in all_low
        or "define" in all_low
        or "undef" in all_low
        or "btree" in all_low
        or "uverbs" in all_low
        or "elfnote" in all_low
        or "kentry" in all_low
    ):
        return True
    if "_" not in all_low:
        return False
    return (
        "crc_symbol" in all_low
        or "disable_exports" in all_low
        or "ipset_token" in all_low
        or "cast_to_u64" in all_low
        or "get_buffers" in all_low
        or "pcpu_attrs" in all_low
        or "define_initcall" in all_low
        or "acpi_declare_probe_entry" in all_low
        or "_of_declare" in all_low
        or "define_vvar" in all_low
        or "bpf_annotate_kv_pair" in all_low
        or "ef4_val" in all_low
        or "efx_val" in all_low
        or "request_value_" in all_low
        or "struct_name_" in all_low
        or "_gp_all" in all_low
        or "_port_all" in all_low
        or "_bug_flags" in all_low
        or "alias_mv" in all_low
        or "define_machine" in all_low
        or "nfit_test_watermark" in all_low
    )


def _hunk_needs_security_check(all_hunk_bodies: str) -> Tuple[bool, Optional[str]]:
    """Fast C-substring pre-filter mathematically equivalent to HUNK_SECURITY_TRIGGER_RE."""
    if (
        "#" in all_hunk_bodies
        or '"' in all_hunk_bodies
        or "\\" in all_hunk_bodies
        or "/*" in all_hunk_bodies
        or "*/" in all_hunk_bodies
        or "??" in all_hunk_bodies
        or "%:" in all_hunk_bodies
        or "<:" in all_hunk_bodies
        or ":>" in all_hunk_bodies
        or "<%" in all_hunk_bodies
        or "%>" in all_hunk_bodies
    ):
        return (True, None)
    if (
        "SEC" in all_hunk_bodies
        or "CAT" in all_hunk_bodies
        or "EVAL" in all_hunk_bodies
        or "_AC" in all_hunk_bodies
    ):
        if _find_whole_word(all_hunk_bodies, BARE_HUNK_UPPER_TRIGGERS) is not None:
            return (True, None)
    all_low = all_hunk_bodies.lower()
    if not _has_any_hunk_low_kw(all_low):
        return (False, None)
    return (HUNK_SECURITY_TRIGGER_RE.search(all_hunk_bodies) is not None, all_low)


def parse_diff_files_and_check_invariants(
    patch_entry: dict,
    patch_text: str,
    invariants: dict,
    _precomputed_inv: Optional[Tuple[Set[str], Dict[str, Set[str]], Dict[str, Set[str]], Set[str], List[str]]] = None,
) -> Tuple[List[str], List[str]]:
    """Return (touched_files, errors)."""
    errors: List[str] = []
    raw_pid = patch_entry.get("id") if type(patch_entry) is dict else None
    pid = raw_pid if type(raw_pid) is str and raw_pid else "<missing-id>"
    raw_pfile = patch_entry.get("patch_file") if type(patch_entry) is dict else None
    pfile = raw_pfile if type(raw_pfile) is str and raw_pfile else "<missing-patch_file>"

    bad_ctrls = _find_forbidden_ctrls(patch_text)
    if bad_ctrls:
        errors.append(
            f"{pid} ({pfile}): forbidden control/non-LF linebreak character(s) in patch: "
            f"{[repr(c) for c in bad_ctrls]}"
        )

    if patch_text.startswith("diff --git "):
        diff_start = 0
    else:
        pos_dg = patch_text.find("\ndiff --git ")
        diff_start = -1 if pos_dg < 0 else pos_dg + 1
    if diff_start < 0:
        return [], errors + [f"{pid} ({pfile}): missing line-anchored 'diff --git ' header"]

    preamble = patch_text[:diff_start]
    if "\r" in preamble and _get_re("BARE_CR").search(preamble) is not None:
        errors.append(
            f"{pid} ({pfile}): forbidden bare CR ('\\r') in preamble before 'diff --git '"
        )
    if preamble and (
        "--- " in preamble
        or "+++ " in preamble
        or "@@ -" in preamble
        or "GIT binary patch" in preamble
        or "Binary files " in preamble
        or "Index: " in preamble
    ):
        for raw_pre_line in preamble.split("\n"):
            pre_line = raw_pre_line[:-1] if raw_pre_line.endswith("\r") else raw_pre_line
            if (
                pre_line.startswith("--- ")
                or pre_line.startswith("+++ ")
                or pre_line.startswith("@@ -")
                or pre_line == "GIT binary patch"
                or pre_line.startswith("Binary files ")
                or pre_line.startswith("Index: ")
            ):
                errors.append(
                    f"{pid} ({pfile}): forbidden diff/binary line in preamble before 'diff --git ': {pre_line!r}"
                )

    diff_body = patch_text[diff_start:]
    if not diff_body.endswith("\n"):
        errors.append(f"{pid} ({pfile}): diff body must end with LF ('\\n')")
    if "\r" in diff_body:
        errors.append(f"{pid} ({pfile}): forbidden CR ('\\r') in diff body")

    touched: List[str] = []
    if _precomputed_inv is not None:
        global_allow_headers, hdr_map_pre, kb_map_pre, forbid_files_low, forbid_m_prefixes_low = _precomputed_inv
        patch_allow_headers = hdr_map_pre.get(pid, set())
        patch_allow_kbuild = kb_map_pre.get(pid, set())
    else:
        inv_dict = invariants if type(invariants) is dict else {}
        raw_allow_headers = inv_dict.get("allow_headers")
        global_allow_headers = (
            {x for x in raw_allow_headers if type(x) is str}
            if type(raw_allow_headers) is list
            else set()
        )
        raw_hdr_map = inv_dict.get("header_allowlist_by_patch_id")
        raw_patch_hdrs = raw_hdr_map.get(pid) if type(raw_hdr_map) is dict else None
        patch_allow_headers = (
            {x for x in raw_patch_hdrs if type(x) is str}
            if type(raw_patch_hdrs) is list
            else set()
        )
        raw_kb_map = inv_dict.get("kbuild_allowlist_by_patch_id")
        raw_patch_kb = raw_kb_map.get(pid) if type(raw_kb_map) is dict else None
        patch_allow_kbuild = (
            {x for x in raw_patch_kb if type(x) is str}
            if type(raw_patch_kb) is list
            else set()
        )
        raw_forbid_files = inv_dict.get("forbid_files")
        forbid_files_low = (
            {x.lower() for x in raw_forbid_files if type(x) is str}
            if type(raw_forbid_files) is list
            else set()
        )
        forbid_files_low.add("makefile")
        raw_forbid_m = inv_dict.get("forbid_m_module_prefixes")
        forbid_m_prefixes_low = (
            [x.lower() for x in raw_forbid_m if type(x) is str]
            if type(raw_forbid_m) is list
            else []
        )

    seen_targets_in_patch: Set[str] = set()

    def check_touched_pair(fa: str, fb: str) -> bool:
        canonical_ok = True
        try:
            validate_canonical_relpath(fa)
        except ValueError as exc:
            errors.append(f"{pid}: unsafe path 'a/{fa}': {exc}")
            canonical_ok = False
        if fb != fa:
            try:
                validate_canonical_relpath(fb)
            except ValueError as exc:
                errors.append(f"{pid}: unsafe path 'b/{fb}': {exc}")
                canonical_ok = False
            errors.append(f"{pid}: rename/mismatch forbidden: {fa} -> {fb}")
        section_targets = {
            cand.lower()
            for cand in (fa, fb)
            if cand and cand != "/dev/null"
        }
        dup_targets = sorted(section_targets & seen_targets_in_patch)
        if dup_targets:
            errors.append(
                f"{pid}: duplicate diff --git section targeting '{dup_targets[0]}' "
                f"forbidden within single patch"
            )
        seen_targets_in_patch.update(section_targets)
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
        return canonical_ok

    def check_hunk_export_streams(file_label: str, ops: List[Tuple[str, str]]) -> None:
        if not ops:
            return
        is_ch = file_label.endswith(".c") or file_label.endswith(".h")
        if is_ch:
            if ops[0][0] != " " or ops[-1][0] != " ":
                errors.append(
                    f"{pid} ({file_label}): zero-leading-context or zero-trailing-context "
                    f"hunk forbidden on C/H file"
                )

        all_hunk_bodies = "\n".join(body for _, body in ops)
        need_sec, all_low_cached = _hunk_needs_security_check(all_hunk_bodies)
        if not need_sec:
            return

        # Fast path for hunks triggered solely by comments ('/*','*/') or strings ('"')
        # with zero '#', '\\', '??', digraphs, or banned keywords/macros.
        if (
            "#" not in all_hunk_bodies
            and "\\" not in all_hunk_bodies
            and "??" not in all_hunk_bodies
            and "%:" not in all_hunk_bodies
            and "<:" not in all_hunk_bodies
            and ":>" not in all_hunk_bodies
            and "<%" not in all_hunk_bodies
            and "%>" not in all_hunk_bodies
        ):
            fast_low = all_hunk_bodies.lower() if all_low_cached is None else all_low_cached
            all_low_cached = fast_low
            if not _has_any_hunk_low_kw(fast_low) and (
                (
                    "SEC" not in all_hunk_bodies
                    and "CAT" not in all_hunk_bodies
                    and "EVAL" not in all_hunk_bodies
                    and "_AC" not in all_hunk_bodies
                )
                or _find_whole_word(all_hunk_bodies, BARE_HUNK_UPPER_TRIGGERS) is None
            ):
                fast_ok = True
                if "/*" in all_hunk_bodies or "*/" in all_hunk_bodies:
                    if _has_export_kw(_strip_comments_only(all_hunk_bodies).lower()):
                        fast_ok = False
                if fast_ok and '"' in all_hunk_bodies and all_hunk_bodies.count('"') >= 4:
                    if _get_re("C_STRLIT_NEED").search(all_hunk_bodies) is not None:
                        for ms in _get_re("C_STRLIT_WORK").finditer(all_hunk_bodies):
                            if _has_export_kw(_join_and_decode_strlit_seq(ms).lower()):
                                fast_ok = False
                                break
                if fast_ok:
                    if is_ch:
                        pm_lex = False
                        for op_c, b_c in ops:
                            if op_c != " " and ("*" in b_c or "/" in b_c or '"' in b_c or "'" in b_c):
                                pm_lex = True
                                break
                        if pm_lex:
                            o_txt = "\n".join(b_c for op_c, b_c in ops if op_c != "+")
                            n_txt = "\n".join(b_c for op_c, b_c in ops if op_c != "-")
                            o_cmt = _scan_comment_string_state(o_txt)
                            n_cmt = _scan_comment_string_state(n_txt)
                            if o_cmt != n_cmt:
                                errors.append(
                                    f"{pid} ({file_label}): unbalanced C block-comment or string state across hunk "
                                    f"(old={o_cmt}, new={n_cmt})"
                                )
                    return

        plus_blocks: List[str] = []
        minus_blocks: List[str] = []
        ctx_blocks: List[str] = []
        old_lines: List[str] = []
        new_lines: List[str] = []
        old_entries: List[Tuple[int, str, str]] = []
        new_entries: List[Tuple[int, str, str]] = []
        has_plus = False
        has_minus = False
        cur_op = ""
        cur_buf: List[str] = []

        for op_idx, (op, body) in enumerate(ops):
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
                old_entries.append((op_idx, op, body))
                new_entries.append((op_idx, op, body))
            elif op == "-":
                has_minus = True
                old_lines.append(body)
                old_entries.append((op_idx, op, body))
            elif op == "+":
                has_plus = True
                new_lines.append(body)
                new_entries.append((op_idx, op, body))

        if cur_buf:
            joined_blk = "\n".join(cur_buf)
            if cur_op == "+":
                plus_blocks.append(joined_blk)
            elif cur_op == "-":
                minus_blocks.append(joined_blk)
            elif cur_op == " ":
                ctx_blocks.append(joined_blk)

        for blk in plus_blocks:
            blk_spl = splice_c_continuations(blk)
            hit = find_forbidden_export_hit(blk, spliced=blk_spl)
            if hit is not None:
                errors.append(
                    f"{pid} ({file_label}): EXPORT_SYMBOL delta forbidden in added block ({hit})"
                )
            if "%:%:" in blk:
                errors.append(
                    f"{pid} ({file_label}): C digraph token-paste '%:%:' forbidden in added block"
                )
            if "??" in blk:
                m_tri = _get_re("C_TRIGRAPH").search(blk)
                if m_tri is not None:
                    errors.append(
                        f"{pid} ({file_label}): C trigraph '{m_tri.group(0)}' forbidden in added block"
                    )
            if is_ch:
                if ("\\" in blk or "??" in blk) and _ends_with_dangling_cont(blk):
                    errors.append(
                        f"{pid} ({file_label}): dangling line continuation forbidden at end of added block"
                    )
                    m_oexp = _get_re("ORPHAN_EXPORT_CONT").search(blk)
                    if m_oexp is not None:
                        errors.append(
                            f"{pid} ({file_label}): dangling EXPORT prefix continuation forbidden ({m_oexp.group(0)})"
                        )
                if "symbol" in blk.lower():
                    m_osym = _get_re("ORPHAN_SYM").search(blk)
                    if m_osym is not None:
                        errors.append(
                            f"{pid} ({file_label}): orphan SYMBOL continuation suffix forbidden ({m_osym.group(0).strip()})"
                        )
                lex_hit = _check_c_lexical_pp_guards(
                    blk,
                    is_tier0=False,
                    check_includes=True,
                    spliced=blk_spl,
                    file_label=file_label,
                )
                if lex_hit is not None:
                    errors.append(
                        f"{pid} ({file_label}): forbidden C lexical/preprocessor/section/asm construct "
                        f"in added block ({lex_hit})"
                    )

        for blk in minus_blocks:
            blk_spl = splice_c_continuations(blk)
            hit = find_forbidden_export_hit(blk, spliced=blk_spl)
            if hit is not None:
                errors.append(
                    f"{pid} ({file_label}): EXPORT_SYMBOL delta forbidden in removed block ({hit})"
                )
            if is_ch:
                lex_hit = _check_c_lexical_pp_guards(
                    blk,
                    is_tier0=False,
                    check_includes=False,
                    spliced=blk_spl,
                    file_label=file_label,
                )
                if lex_hit is not None:
                    errors.append(
                        f"{pid} ({file_label}): forbidden C lexical/preprocessor/section/asm construct "
                        f"in removed block ({lex_hit})"
                    )

        pm_combined = "\n".join(plus_blocks) + "\n" + "\n".join(minus_blocks)
        pm_has_lex = (
            "*" in pm_combined
            or "/" in pm_combined
            or '"' in pm_combined
            or "'" in pm_combined
            or "\\" in pm_combined
            or "??" in pm_combined
        )
        old_text = "\n".join(old_lines)
        new_text = "\n".join(new_lines)
        all_low = all_hunk_bodies.lower() if all_low_cached is None else all_low_cached

        if is_ch:
            if new_lines and ("\\" in new_lines[-1] or "??" in new_lines[-1]) and _ends_with_dangling_cont(new_lines[-1]):
                errors.append(
                    f"{pid} ({file_label}): dangling line continuation forbidden at hunk new_lines end"
                )
            if old_lines and ("\\" in old_lines[-1] or "??" in old_lines[-1]) and _ends_with_dangling_cont(old_lines[-1]):
                errors.append(
                    f"{pid} ({file_label}): dangling line continuation forbidden at hunk old_lines end"
                )

            if pm_has_lex:
                old_cmt_raw = _scan_comment_string_state(old_text)
                new_cmt_raw = _scan_comment_string_state(new_text)
                if old_cmt_raw != new_cmt_raw:
                    errors.append(
                        f"{pid} ({file_label}): unbalanced C block-comment or string state across hunk "
                        f"(old={old_cmt_raw}, new={new_cmt_raw})"
                    )
                else:
                    old_spl = splice_c_continuations(old_text)
                    new_spl = splice_c_continuations(new_text)
                    if old_spl is not old_text or new_spl is not new_text:
                        old_cmt_spl = _scan_comment_string_state(old_spl)
                        new_cmt_spl = _scan_comment_string_state(new_spl)
                        if old_cmt_spl != new_cmt_spl:
                            errors.append(
                                f"{pid} ({file_label}): unbalanced C block-comment or string state after "
                                f"continuation splice (old={old_cmt_spl}, new={new_cmt_spl})"
                            )

            if (
                "#" in all_hunk_bodies
                or "??=" in all_hunk_bodies
                or "%:" in all_hunk_bodies
                or ("%" in all_hunk_bodies and ("\\" in all_hunk_bodies or "??" in all_hunk_bodies))
            ):
                old_d, old_oe, old_ob, old_cexp, _, old_pp_lns = _simulate_pp_stack(old_entries)
                new_d, new_oe, new_ob, new_cexp, new_false, new_pp_lns = _simulate_pp_stack(new_entries)
                if new_false:
                    errors.append(
                        f"{pid} ({file_label}): unconditional always-false #if directive forbidden ({new_false[0]})"
                    )
                if old_d != new_d or old_oe != new_oe or old_ob != new_ob:
                    errors.append(
                        f"{pid} ({file_label}): unbalanced preprocessor conditional directive across hunk "
                        f"(old_delta={old_d}, new_delta={new_d}, old_outer_endif={old_oe}, new_outer_endif={new_oe})"
                    )
                if old_cexp != new_cexp:
                    errors.append(
                        f"{pid} ({file_label}): preprocessor conditional directive alters active guard "
                        f"around context EXPORT_SYMBOL"
                    )
                if old_pp_lns != new_pp_lns:
                    old_pp_cnt: Dict[str, int] = {}
                    for pln in old_pp_lns:
                        old_pp_cnt[pln] = old_pp_cnt.get(pln, 0) + 1
                    new_pp_cnt: Dict[str, int] = {}
                    for pln in new_pp_lns:
                        new_pp_cnt[pln] = new_pp_cnt.get(pln, 0) + 1
                    added_pp = [pln for pln in new_pp_cnt if new_pp_cnt[pln] > old_pp_cnt.get(pln, 0)]
                    if added_pp:
                        pp_delta_hit = _check_pp_directives_text(
                            "\n".join(added_pp),
                            is_tier0=False,
                            check_includes=True,
                            file_label=file_label,
                        )
                        if pp_delta_hit is not None:
                            errors.append(
                                f"{pid} ({file_label}): forbidden preprocessor directive across hunk stream ({pp_delta_hit})"
                            )
                    removed_pp = [pln for pln in old_pp_cnt if old_pp_cnt[pln] > new_pp_cnt.get(pln, 0)]
                    if removed_pp:
                        pp_rem_hit = _check_pp_directives_text(
                            "\n".join(removed_pp),
                            is_tier0=False,
                            check_includes=False,
                            file_label=file_label,
                        )
                        if pp_rem_hit is not None:
                            errors.append(
                                f"{pid} ({file_label}): forbidden removed preprocessor directive across hunk stream ({pp_rem_hit})"
                            )

            need_code_delta = (
                "asm" in all_low
                or "section" in all_low
                or "attribute" in all_low
                or "addressable" in all_low
                or "pragma" in all_low
                or "paste" in all_low
                or "concat" in all_low
                or "glue" in all_low
                or "##" in all_hunk_bodies
                or "%:" in all_hunk_bodies
                or "??" in all_hunk_bodies
                or _has_header_paste_exact_sub(all_hunk_bodies, all_low)
                or _has_sec_asm_wrap_sub(all_hunk_bodies, all_low)
            )
            if need_code_delta:
                old_code = _strip_comments_and_str_contents(splice_c_continuations(old_text))
                new_code = _strip_comments_and_str_contents(splice_c_continuations(new_text))
                old_code_low = old_code.lower()
                new_code_low = new_code.lower()
                if old_code.count("##") != new_code.count("##"):
                    errors.append(
                        f"{pid} ({file_label}): token-paste '##' delta forbidden across hunk stream"
                    )
                if "asm" in old_code_low or "asm" in new_code_low:
                    if _count_whole_words(old_code, BARE_INLINE_ASM_WORDS) != _count_whole_words(new_code, BARE_INLINE_ASM_WORDS):
                        errors.append(
                            f"{pid} ({file_label}): inline asm delta forbidden across hunk stream"
                        )
                if (
                    "section" in old_code_low
                    or "section" in new_code_low
                    or "attribute" in old_code_low
                    or "attribute" in new_code_low
                    or "addressable" in old_code_low
                    or "addressable" in new_code_low
                ):
                    if _count_whole_words(old_code, BARE_SECTION_ATTR_WORDS) != _count_whole_words(new_code, BARE_SECTION_ATTR_WORDS):
                        errors.append(
                            f"{pid} ({file_label}): custom ELF section/attribute delta forbidden across hunk stream"
                        )
                if (
                    "paste" in old_code_low
                    or "paste" in new_code_low
                    or "concat" in old_code_low
                    or "concat" in new_code_low
                    or "glue" in old_code_low
                    or "glue" in new_code_low
                ):
                    hp_re = _get_re("HEADER_PASTE_FAMILY")
                    if len(hp_re.findall(old_code)) != len(hp_re.findall(new_code)):
                        errors.append(
                            f"{pid} ({file_label}): header paste macro delta forbidden across hunk stream"
                        )
                if _has_header_paste_exact_sub(old_code, old_code_low) or _has_header_paste_exact_sub(new_code, new_code_low):
                    if _count_whole_words(old_code, BARE_HEADER_PASTE_EXACT_WORDS) != _count_whole_words(new_code, BARE_HEADER_PASTE_EXACT_WORDS):
                        errors.append(
                            f"{pid} ({file_label}): header paste macro delta forbidden across hunk stream"
                        )
                if _has_sec_asm_wrap_sub(old_code, old_code_low) or _has_sec_asm_wrap_sub(new_code, new_code_low):
                    if (
                        _count_whole_words(old_code, BARE_SECTION_WRAPPER_WORDS) != _count_whole_words(new_code, BARE_SECTION_WRAPPER_WORDS)
                        or _count_whole_words(old_code, BARE_ASM_EXPORT_WRAPPER_WORDS) != _count_whole_words(new_code, BARE_ASM_EXPORT_WRAPPER_WORDS)
                    ):
                        errors.append(
                            f"{pid} ({file_label}): section/asm/export wrapper macro delta forbidden across hunk stream"
                        )
                if "pragma" in old_code_low or "pragma" in new_code_low:
                    if _count_whole_words(old_code, BARE_PRAGMA_WORDS) != _count_whole_words(new_code, BARE_PRAGMA_WORDS):
                        errors.append(
                            f"{pid} ({file_label}): _Pragma/__pragma delta forbidden across hunk stream"
                        )

        needs_export_counts = (
            "\\" in all_hunk_bodies
            or "??" in all_hunk_bodies
            or "##" in all_hunk_bodies
            or "%:" in all_hunk_bodies
            or "export" in all_low
            or "symbol" in all_low
            or "paste" in all_low
            or _has_never_primitive_kw(all_low)
            or (pm_has_lex and ("/*" in all_hunk_bodies or "*/" in all_hunk_bodies))
            or (
                '"' in all_hunk_bodies
                and ("\\" in all_hunk_bodies or all_hunk_bodies.count('"') >= 4)
            )
        )
        if not needs_export_counts:
            return

        old_counts = export_match_counts(old_text)
        new_counts = export_match_counts(new_text)
        zero_counts = (0,) * len(old_counts)
        if old_counts == zero_counts and new_counts == zero_counts:
            # Check ctx_blocks only if +/- lines have comment/quote/backslash lexers that could
            # swallow an identical context export in both old and new views.
            ctx_counts = zero_counts
            if pm_has_lex:
                for cb in ctx_blocks:
                    cb_low = cb.lower()
                    if (
                        _has_export_kw(cb_low)
                        or "##" in cb
                        or "%:" in cb
                        or "paste" in cb_low
                        or "\\" in cb
                        or "??" in cb
                        or "/*" in cb
                        or ('"' in cb and cb.count('"') >= 4)
                    ):
                        cb_cnt = export_match_counts(cb)
                        if cb_cnt != zero_counts:
                            ctx_counts = tuple(a + b for a, b in zip(ctx_counts, cb_cnt))
        elif ctx_blocks:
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
    cur_fa_valid = False
    is_root_mf = False
    is_ipv4_mf = False
    is_ipv4_kc = False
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
            ch0 = line[0] if line else ""
            if ch0 == " ":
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
                if is_ipv4_kc:
                    in_kconfig_help = False
                    kconfig_help_hdr_indent = -1
                    kconfig_help_body_indent = -1
                if rem_old == 0 and rem_new == 0:
                    check_hunk_export_streams(cur_fa, hunk_ops)
                    hunk_ops = []
                continue
            if ch0 == "+":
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
            elif ch0 == "-":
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
                if is_ipv4_kc:
                    in_kconfig_help = False
                    kconfig_help_hdr_indent = -1
                    kconfig_help_body_indent = -1
            elif ch0 == "\\" and line == NO_NEWLINE_LINE:
                if not allow_no_newline:
                    errors.append(
                        f"{pid} ({cur_fa}): unexpected '{NO_NEWLINE_LINE}' without preceding hunk body line"
                    )
                allow_no_newline = False
                continue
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

            if is_root_mf or is_ipv4_mf or is_ipv4_kc:
                body = line[1:]
                if is_root_mf and "SUBLEVEL" in body:
                    errors.append(
                        f"{pid}: Makefile SUBLEVEL change forbidden: {line.strip()}"
                    )
                if is_ipv4_mf and _get_re("MAKEFILE_BBR").search(body):
                    errors.append(
                        f"{pid}: must not modify existing CONFIG_TCP_CONG_BBR line: {line.strip()}"
                    )
                if is_ipv4_kc:
                    if ch0 == "+":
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
                        if not in_kconfig_help and _get_re("KCONFIG_HELP_START").match(body):
                            in_kconfig_help = True
                            kconfig_help_hdr_indent = _kconfig_indent(body)
                            kconfig_help_body_indent = -1
                    if _get_re("KCONFIG_BBR_TOKEN").search(body):
                        if (
                            ch0 == "-"
                            or not in_kconfig_help
                            or _get_re("KCONFIG_BBR_DIRECTIVE").match(line)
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

        ch0 = line[0] if line else ""
        if ch0 == "@" and line.startswith("@@ "):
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
        elif ch0 == "d" and line.startswith("diff --git "):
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
            dg_rest = line[11:]
            dg_parts = dg_rest.split(" b/") if dg_rest.startswith("a/") else []
            if (
                len(dg_parts) != 2
                or not dg_parts[0][2:]
                or not dg_parts[1]
                or len(dg_parts[0].split()) != 1
                or len(dg_parts[1].split()) != 1
                or dg_parts[0].strip() != dg_parts[0]
                or dg_parts[1].strip() != dg_parts[1]
            ):
                errors.append(f"{pid}: malformed diff --git line: {line!r}")
                cur_fa = cur_fb = ""
                cur_fa_valid = False
                is_root_mf = is_ipv4_mf = is_ipv4_kc = False
            else:
                cur_fa, cur_fb = dg_parts[0][2:], dg_parts[1]
                cur_fa_low = cur_fa.lower()
                is_root_mf = cur_fa_low == "makefile"
                is_ipv4_mf = cur_fa_low == "net/ipv4/makefile"
                is_ipv4_kc = cur_fa_low == "net/ipv4/kconfig"
                cur_fa_valid = check_touched_pair(cur_fa, cur_fb)
            continue
        elif ch0 == "i" and INDEX_HDR_RE.match(line):
            if not in_section or saw_index or saw_old or saw_new or saw_hunk:
                errors.append(
                    f"{pid} ({cur_fa}): unexpected/duplicate 'index' header outside allowed position: {line!r}"
                )
            else:
                saw_index = True
            continue
        elif ch0 == "-":
            if line.startswith("--- a/"):
                old_p = line[6:]
                if old_p and len(old_p.split()) == 1 and old_p.strip() == old_p:
                    if not (cur_fa_valid and old_p == cur_fa):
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
        elif ch0 == "+":
            if line.startswith("+++ b/"):
                new_p = line[6:]
                if new_p and len(new_p.split()) == 1 and new_p.strip() == new_p:
                    if not (cur_fa_valid and new_p == cur_fb):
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
        elif (ch0 == "G" or ch0 == "B") and _get_re("BINARY_PATCH").match(line):
            errors.append(
                f"{pid} ({cur_fa}): binary patch forbidden: {line!r}"
            )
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
            if _precomputed_inv is None:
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


def check_makefile_sublevel_lock(kernel_dir: str, expected_sublevel: int) -> Tuple[bool, List[str]]:
    mf = os.path.join(os.fspath(kernel_dir), "Makefile")
    if not os.path.isfile(mf):
        return False, [f"Missing kernel Makefile at {mf}"]
    with open(mf, "rb") as fh:
        top_lines = split_lf_lines(fh.read().decode("utf-8", errors="replace"))[:5]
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
    m = _get_re("DIFF_GIT_BYTES").search(patch_bytes)
    if not m:
        return None
    return patch_bytes[m.start():]


def run_git_apply(target_dir: str, patch_bytes: bytes, check_only: bool) -> Tuple[bool, str]:
    import subprocess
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
        cwd=os.fspath(target_dir),
        input=diff_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if proc.returncode != 0:
        return False, proc.stderr.decode("utf-8", errors="replace").strip()
    return True, ""


def copy_touched_subset(kernel_dir: str, dst_dir: str, rel_paths: Set[str]) -> List[str]:
    import shutil
    kdir_s = os.fspath(kernel_dir)
    dst_s = os.fspath(dst_dir)
    missing: List[str] = []
    check_no_symlink_escape(kdir_s, "Makefile")
    for rel in sorted(rel_paths):
        check_no_symlink_escape(kdir_s, rel)
        src = os.path.join(kdir_s, rel)
        if not os.path.isfile(src):
            missing.append(rel)
            continue
        dst = os.path.join(dst_s, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
    # Also copy root Makefile for post-check
    mf_src = os.path.join(kdir_s, "Makefile")
    if os.path.isfile(mf_src):
        shutil.copy2(mf_src, os.path.join(dst_s, "Makefile"))
    return missing


class _CLIArgs:
    def __init__(self) -> None:
        self.repo_root: Optional[str] = None
        self.kernel_dir: Optional[str] = None
        self.manifest: Optional[str] = None
        self.verify_manifest_only: bool = False
        self.check_only: bool = False
        self.summary_json: Optional[str] = None


def _parse_cli_args(argv: List[str]) -> _CLIArgs:
    """Fast zero-import CLI parser with lazy argparse fallback for -h/--help/errors."""
    ns = _CLIArgs()
    value_opts = {
        "--repo-root": "repo_root",
        "--kernel-dir": "kernel_dir",
        "--manifest": "manifest",
        "--summary-json": "summary_json",
    }
    flag_opts = {
        "--verify-manifest-only": "verify_manifest_only",
        "--check-only": "check_only",
    }
    i = 0
    n = len(argv)
    fallback = False
    while i < n:
        tok = argv[i]
        if tok in flag_opts:
            setattr(ns, flag_opts[tok], True)
            i += 1
        elif tok in value_opts:
            if i + 1 >= n:
                fallback = True
                break
            setattr(ns, value_opts[tok], argv[i + 1])
            i += 2
        elif "=" in tok:
            opt, val = tok.split("=", 1)
            if opt in value_opts:
                setattr(ns, value_opts[opt], val)
                i += 1
            else:
                fallback = True
                break
        else:
            fallback = True
            break
    if not fallback:
        return ns
    import argparse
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
    return ap.parse_args(argv)


def _run_main() -> int:
    args = _parse_cli_args(sys.argv[1:])

    try:
        if args.repo_root is not None:
            repo_root = os.path.realpath(args.repo_root)
            if args.manifest is None:
                check_no_symlink_escape(
                    repo_root, "tools/bt10-kernel-patches.json", root_label="repo_root"
                )
                manifest_path = os.path.join(repo_root, "tools", "bt10-kernel-patches.json")
            else:
                raw_m = args.manifest
                if not raw_m:
                    raise ValueError("manifest path must not be empty")
                if not os.path.isabs(raw_m):
                    _check_relative_path_no_symlinks(repo_root, raw_m)
                    repo_cand = os.path.join(repo_root, raw_m)
                    cwd_cand = os.path.join(os.getcwd(), raw_m)
                    if os.path.lexists(repo_cand):
                        abs_raw_m = repo_cand
                    else:
                        _check_relative_path_no_symlinks(os.getcwd(), raw_m)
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
                manifest_path = os.path.normpath(abs_raw_m)
        elif args.manifest is not None:
            raw_m = args.manifest
            if not raw_m:
                raise ValueError("manifest path must not be empty")
            if not os.path.isabs(raw_m):
                _check_relative_path_no_symlinks(os.getcwd(), raw_m)
                abs_raw_m = os.path.join(os.getcwd(), raw_m)
            else:
                abs_raw_m = raw_m
            m_lex = os.path.normpath(abs_raw_m)
            m_parent = os.path.dirname(m_lex)
            if os.path.basename(m_parent) == "tools":
                repo_root = os.path.realpath(os.path.dirname(m_parent))
            elif os.path.exists(os.path.join(m_parent, "patches")) or os.path.exists(
                os.path.join(m_parent, "tools")
            ):
                repo_root = os.path.realpath(m_parent)
            else:
                repo_root = os.path.realpath(os.path.dirname(m_parent))
            rel_under_repo = _find_relpath_under_root(repo_root, abs_raw_m)
            if rel_under_repo is not None:
                check_no_symlink_escape(
                    repo_root, rel_under_repo, root_label="repo_root"
                )
            elif os.path.islink(m_lex):
                raise ValueError(
                    f"symlink manifest forbidden: {raw_m!r} -> {os.readlink(m_lex)!r}"
                )
            manifest_path = m_lex
        else:
            repo_root = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
            check_no_symlink_escape(
                repo_root, "tools/bt10-kernel-patches.json", root_label="repo_root"
            )
            manifest_path = os.path.join(repo_root, "tools", "bt10-kernel-patches.json")
    except ValueError as exc:
        print(f"ERROR: manifest symlink/escape check failed: {exc}", file=sys.stderr)
        return 1

    if not os.path.isfile(manifest_path):
        print(f"ERROR: manifest not found: {manifest_path}", file=sys.stderr)
        return 2

    kernel_dir: Optional[str] = None
    if not args.verify_manifest_only:
        if not args.kernel_dir:
            print(
                "ERROR: --kernel-dir is required unless --verify-manifest-only is set",
                file=sys.stderr,
            )
            return 2
        kernel_dir = os.path.realpath(args.kernel_dir)
        try:
            check_no_symlink_escape(kernel_dir, "Makefile", root_label="kernel_dir")
        except ValueError as exc:
            print(f"ERROR: kernel-dir Makefile symlink/escape check failed: {exc}", file=sys.stderr)
            return 1
        if not os.path.isfile(os.path.join(kernel_dir, "Makefile")):
            print(f"ERROR: kernel-dir missing Makefile: {kernel_dir}", file=sys.stderr)
            return 2

    try:
        with open(manifest_path, "rb") as mfh:
            manifest_text = mfh.read().decode("utf-8")
        manifest = load_json_no_duplicates(manifest_text)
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
                    if not is_kbuild_file(item) or len(item_parts_low) < 2:
                        invariant_errors.append(
                            f"invariants.kbuild_allowlist_by_patch_id[{map_pid}]: must be non-root kbuild path with subdirectory: {item!r}"
                        )
                        continue
                    if (
                        item_low.startswith(FORBIDDEN_C_DIR_PREFIXES)
                        or any(seg in FORBIDDEN_C_DIR_SEGMENTS for seg in item_parts_low[:-1])
                        or (item_parts_low[0] == "arch" and "boot" in item_parts_low[1:])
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
    forbid_m_prefixes_tup = tuple(forbid_m_prefixes_low)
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
                if df not in all_declared_patch_files:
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
                        forbid_m_prefixes_tup,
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
    real_repo_root = os.path.realpath(repo_root)
    verified_repo_dirs: Set[str] = set()
    precomputed_inv = (
        allow_headers_set,
        hdr_allow_map,
        kb_allow_map,
        forbid_files_low,
        forbid_m_prefixes_tup,
    )
    for _, entry, eid, _ in patches_checked:
        pfile_rel = entry.get("patch_file")
        if type(pfile_rel) is not str or pfile_rel not in seen_patch_files:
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
            raw_bytes = _read_regular_no_symlink(
                real_repo_root,
                pfile_rel,
                "repo_root",
                verified_repo_dirs,
                skip_relpath_check=True,
            )
        except ValueError as exc:
            invariant_errors.append(f"{eid}: patch_file symlink/escape check failed: {exc}")
            continue
        if raw_bytes is None:
            sha_errors.append(f"{eid}: missing patch file {pfile_rel}")
            continue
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
        touched, errs = parse_diff_files_and_check_invariants(
            entry, text, invariants, _precomputed_inv=precomputed_inv
        )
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
            raw_src_bytes = _read_regular_no_symlink(
                real_repo_root,
                src_rel,
                "repo_root",
                verified_repo_dirs,
                skip_relpath_check=True,
            )
        except ValueError as exc:
            invariant_errors.append(f"{sid}: source_file symlink/escape check failed: {exc}")
            continue
        if raw_src_bytes is None:
            sha_errors.append(f"{sid}: missing source {src_rel}")
            continue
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
            bad_ctrls = _find_forbidden_ctrls(src_text)
            if bad_ctrls:
                invariant_errors.append(
                    f"{sid} ({src_rel}): forbidden control/non-LF character(s) in tier0 source: "
                    f"{[repr(c) for c in bad_ctrls]}"
                )
            if "\r" in src_text and _get_re("BARE_CR").search(src_text) is not None:
                invariant_errors.append(
                    f"{sid} ({src_rel}): forbidden bare CR ('\\r') in tier0 source"
                )
            src_spliced = splice_c_continuations(src_text)
            src_stripped, src_pp_text, src_code_only = _lex_c_views(src_spliced)
            exp_hit = _find_export_hit_in_view("raw", src_text)
            if exp_hit is None and src_spliced is not src_text:
                exp_hit = _find_export_hit_in_view("spliced", src_spliced)
            if exp_hit is None and src_stripped is not src_spliced:
                exp_hit = _find_export_hit_in_view("stripped", src_stripped)
            if exp_hit is not None:
                invariant_errors.append(
                    f"{sid} ({src_rel}): forbidden export/ksymtab/paste pattern ({exp_hit}) "
                    f"in tier0 source (EXPORT_SYMBOL delta forbidden)"
                )
            extra_hit = find_tier0_extra_forbidden_hit(
                src_text,
                spliced=src_spliced,
                stripped=src_stripped,
                pp_text=src_pp_text,
                code_only=src_code_only,
                file_label=dest_rel if dest_path_ok else "",
            )
            if extra_hit is not None:
                invariant_errors.append(
                    f"{sid} ({src_rel}): forbidden C preprocessor/trigraph/continuation pattern ({extra_hit}) "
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
            out_dir = os.path.dirname(os.path.abspath(args.summary_json))
            if out_dir:
                os.makedirs(out_dir, exist_ok=True)
            with open(args.summary_json, "w", encoding="utf-8") as out_fh:
                out_fh.write(json.dumps(summary, indent=2) + "\n")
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

    # 3. Verify sequential 0-reject / 0-fuzz apply & whole-file export conservation
    import tempfile
    apply_failures: List[str] = []
    applied_count = 0
    patch_ch_files = sorted(
        f for f in patch_touched_files if f.endswith(".c") or f.endswith(".h")
    )

    if args.check_only:
        with tempfile.TemporaryDirectory(prefix="bt10_patch_chk_") as tmpdir:
            missing_targets = copy_touched_subset(kernel_dir, tmpdir, patch_touched_files)
            if missing_targets:
                print(
                    f"ERROR: kernel-dir missing target files: {missing_targets}",
                    file=sys.stderr,
                )
                return 1
            before_snap = _snapshot_whole_file_export_counts(tmpdir, patch_ch_files)
            for entry, raw_bytes in loaded_patches:
                ok_chk, err_chk = run_git_apply(tmpdir, raw_bytes, check_only=True)
                if not ok_chk:
                    apply_failures.append(f"{entry['id']} ({entry['patch_file']}): {err_chk}")
                    break
                ok_app, err_app = run_git_apply(tmpdir, raw_bytes, check_only=False)
                if not ok_app:
                    apply_failures.append(f"{entry['id']} ({entry['patch_file']}): {err_app}")
                    break
                applied_count += 1
            if not apply_failures:
                apply_failures.extend(
                    _verify_whole_file_export_conservation(
                        tmpdir, patch_ch_files, before_snap
                    )
                )
                ok_post_mf, post_mf_errs = check_makefile_sublevel_lock(tmpdir, sublevel_lock)
                if not ok_post_mf:
                    apply_failures.extend(post_mf_errs)
    else:
        # Atomic dry-run preflight in temporary directory so kernel_dir stays untouched
        # if any patch conflict or whole-file export conservation violation occurs.
        with tempfile.TemporaryDirectory(prefix="bt10_patch_pre_") as tmpdir:
            missing_targets = copy_touched_subset(kernel_dir, tmpdir, patch_touched_files)
            if missing_targets:
                print(
                    f"ERROR: kernel-dir missing target files: {missing_targets}",
                    file=sys.stderr,
                )
                return 1
            pre_snap = _snapshot_whole_file_export_counts(tmpdir, patch_ch_files)
            for entry, raw_bytes in loaded_patches:
                ok_chk, err_chk = run_git_apply(tmpdir, raw_bytes, check_only=True)
                if not ok_chk:
                    apply_failures.append(f"{entry['id']} ({entry['patch_file']}): {err_chk}")
                    break
                ok_app, err_app = run_git_apply(tmpdir, raw_bytes, check_only=False)
                if not ok_app:
                    apply_failures.append(f"{entry['id']} ({entry['patch_file']}): {err_app}")
                    break
            if not apply_failures:
                apply_failures.extend(
                    _verify_whole_file_export_conservation(
                        tmpdir, patch_ch_files, pre_snap
                    )
                )
                ok_pre_mf, pre_mf_errs = check_makefile_sublevel_lock(tmpdir, sublevel_lock)
                if not ok_pre_mf:
                    apply_failures.extend(pre_mf_errs)

        if not apply_failures:
            before_snap = _snapshot_whole_file_export_counts(kernel_dir, patch_ch_files)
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
            apply_failures.extend(
                _verify_whole_file_export_conservation(
                    kernel_dir, patch_ch_files, before_snap
                )
            )

        if not apply_failures:
            zero_counts = (0,) * 15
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
                dfile = os.path.join(real_kdir, src_entry["dest_relpath"])
                if os.path.lexists(dfile):
                    apply_failures.append(
                        f"{src_entry['id']}: tier0_sources destination already exists "
                        f"(overwrite forbidden): {src_entry['dest_relpath']}"
                    )
                    break
                os.makedirs(os.path.dirname(dfile), exist_ok=True)
                open_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
                if hasattr(os, "O_NOFOLLOW"):
                    open_flags |= os.O_NOFOLLOW
                try:
                    fd = os.open(dfile, open_flags, 0o644)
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
                else:
                    with open(dfile, "rb") as chk_fh:
                        post_t0_txt = chk_fh.read().decode("utf-8", errors="replace")
                    if (
                        export_match_counts(post_t0_txt) != zero_counts
                        or find_tier0_extra_forbidden_hit(
                            post_t0_txt, file_label=src_entry["dest_relpath"]
                        ) is not None
                    ):
                        apply_failures.append(
                            f"{src_entry['id']}: post-copy EXPORT_SYMBOL conservation failed"
                        )
            ok_post_mf, post_mf_errs = check_makefile_sublevel_lock(kernel_dir, sublevel_lock)
            if not ok_post_mf:
                apply_failures.extend(post_mf_errs)

    if apply_failures:
        for e in apply_failures:
            print(f"ERROR: {e}", file=sys.stderr)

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
        out_dir = os.path.dirname(os.path.abspath(args.summary_json))
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(args.summary_json, "w", encoding="utf-8") as out_fh:
            out_fh.write(json.dumps(summary, indent=2) + "\n")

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
