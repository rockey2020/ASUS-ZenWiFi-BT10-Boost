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
DIGIT_CHAR_SET = frozenset("0123456789")
IDENT_CHAR_SET = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_"
)
UPPER_ALPHA_SET = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
UPPER_IDENT_CHAR_SET = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")
LOWER_IDENT_CHAR_SET = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_")
KC_TYPE_TITLE_SET = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 _().,/+:-"
)
KC_DEPENDS_CHAR_SET = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_!|&() \t"
)
MK_COMMENT_CHAR_SET = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 _.,:/()-"
)
SAFE_TEST_DEFINE_PREFIXES = (
    "BT10_SAMPLE_", "BT10_TEST_", "BT10_POS_", "BT10_ANCHOR_", "BT10_SAFE_",
)
INC_PATH_FIRST_SET = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_"
)
INC_PATH_CHAR_SET = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_./-"
)
WS_CHAR_SET = frozenset(" \t\r\n\f\v")
IDENT_SCAN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*", re.ASCII)
C_COMMENT_LEX_RE = re.compile(
    r'("[^"\\\n]*(?:\\.[^"\\\n]*)*\\?"?'
    r"|'[^'\\\n]*(?:\\.[^'\\\n]*)*\\?'?"
    r"|/\*[\s\S]*?(?:\*/|\Z)"
    r"|//[^\n]*)",
    re.ASCII,
)
_SIMPLE_C_ESCAPES = {
    "a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t",
    "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?",
}
ALLOWED_PP_DIRECTIVES = frozenset({
    "include", "define", "if", "ifdef", "ifndef",
    "elif", "else", "endif", "error", "warning",
})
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
    "BARE_CR": (r"\r(?!\n)", 0),
    "DIFF_GIT_BYTES": (rb"(?m)^diff --git ", 0),
    "BINARY_PATCH": (r"^(?:GIT binary patch\r?$|Binary files )", 0),
    "PASTE_BUILTIN": (r"___?PASTE\s*\(", re.ASCII | re.IGNORECASE),
    "C_TRIGRAPH": (r"\?\?[=/'()!<>-]", re.ASCII),
    "C_TRIGRAPH_SUB": (r"\?\?[=/]", re.ASCII),
    "C_DIGRAPH": (r"%:%:|%:|<:|:>|<%|%>", re.ASCII),
    "C_DIGRAPH_HASH_SUB": (r"%:%:|%:", re.ASCII),
    "C_RAW_DIGRAPH_PP": (r"^[ \t]*%:", re.ASCII | re.M),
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
    "C_STRLIT_NEED": (r'\\|/\*|"\s*"', re.ASCII),
    "C_STRLIT_WORK": (
        r'"(?:[^"\\\n]*(?:\\.[^"\\\n]*)*"(?:\s*"[^"\\\n]*(?:\\.[^"\\\n]*)*")+|[^"\\\n]*(?:\\.|/\*)(?:[^"\\\n]|\\.)*")',
        re.ASCII,
    ),
    "C_STRLIT_SINGLE": (r'"([^"\\\n]*(?:\\.[^"\\\n]*)*)"', re.ASCII),
    "C_STR_ESCAPE": (
        r"\\(?:x0*([0-9a-fA-F]{1,2})|([0-7]{1,3})|u([0-9a-fA-F]{4})|U([0-9a-fA-F]{8})|([abfnrtv\\'\"?])|([^\n]))",
        re.ASCII,
    ),
    "GAS_OCT_HEX_ESCAPE": (
        r"""\\(?:x0*([0-9a-fA-F]{1,2})|([0-7]{1,3})|([abfnrtv\\'"?]))""",
        re.ASCII,
    ),
    "STR_BLOCK_CMT": (r"/\*[\s\S]*?(?:\*/|\Z)", re.ASCII),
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
    "GAS_DIRECTIVE_IN_STRLIT": (
        r'''(?:^|[\s;:"'])\.(?:pushsection|popsection|section|sect|sec|previous|subsection|text|data|bss|rodata|macro|endm|exitm|purgem|globl|global|local|hidden|internal|protected|weak|extern|asciz|ascii|string|string8|string16|string32|string64|byte|2byte|4byte|8byte|short|word|hword|int|long|quad|octa|xword|dword|dc|dcb|ds|inst|incbin|include|reloc|altmacro|noaltmacro|irp|irpc|rept|rep|endr|symver|set|equ|equiv|eqv|type|size|comm|lcomm|balign|p2align|align|org|space|skip|fill|zero|if|ifdef|ifndef|ifeq|ifne|ifge|ifgt|ifle|iflt|ifb|ifnb|ifc|ifnc|ifs|ifns|ifnotdef|else|elseif|endif|sleb128|uleb128|cfi_[a-z0-9_]+|eabi_attribute|syntax|arch|cpu|fpu|arm|thumb|code)\b|\\\(\)''',
        re.ASCII | re.IGNORECASE,
    ),
    "GAS_ANY_DIRECTIVE": (
        r'''(?:^|[\s;:"'])\.[A-Za-z0-9_.$]+''',
        re.ASCII,
    ),
    "GAS_MACRO_PARAM": (
        r"\\(?:[()@+]|[A-Za-z_])",
        re.ASCII,
    ),
    "C_STRLIT_SEQ": (
        r'"[^"\\\n]*(?:\\.[^"\\\n]*)*"(?:\s*"[^"\\\n]*(?:\\.[^"\\\n]*)*")*',
        re.ASCII,
    ),
    "ASM_QUAL_OPEN": (
        r"^(?:\s+(?:__volatile__|__volatile|volatile|goto|__inline__|__inline|inline))*\s*\(",
        re.ASCII,
    ),
}
KC_TOPLEVEL_STMT_KW_SET = frozenset({
    "config", "menuconfig", "choice", "endchoice", "menu", "endmenu", "if", "endif", "comment", "source", "mainmenu",
})
KC_TOPLEVEL_KW_SET = frozenset({
    "config", "menuconfig", "choice", "menu", "endmenu", "if", "endif", "comment",
})
KC_TOPLEVEL_CLOSE_KW_SET = frozenset({"endchoice", "endmenu", "endif", "comment"})
_LAZY_RE_CACHE: Dict[str, re.Pattern] = {}


def _get_re(name: str) -> re.Pattern:
    pat = _LAZY_RE_CACHE.get(name)
    if pat is None:
        expr, flags = _LAZY_RE_SPECS[name]
        pat = re.compile(expr, flags)
        _LAZY_RE_CACHE[name] = pat
    return pat


# Exact whole-word banned bare identifiers (O(1) frozenset lookup via IDENT_SCAN_RE).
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
) + tuple((
    # R13 full-tree (45,531 .c + .h) token-paste (##) dangerous-target synthesis & multi-hop closure (+171)
    "ABM_SF ACT88xx_REG ACT89xx_REG APPEND_CMD_RAW_IMM2 ARIZONA_DSP_WIDGETS ATOMIC_BITOP "
    "ATOMIC_LONG_OP ATTR ATTR_LIST AXP_DESC AXP_DESC_FIXED AXP_DESC_IO AXP_DESC_RANGES "
    "AXP_DESC_SW BITSFUNC BITSFUNC2 BITSFUNC3 BPF_INSN_2_LBL BPF_INSN_3_LBL BTRFS_FEAT_ATTR "
    "CHECK_BIT_IN_MASK_WORD CLK_SF COMPAT_SYSCALL_WRAP1 COMPAT_SYSCALL_WRAP2 COMPAT_SYSCALL_WRAP3 "
    "COMPAT_SYSCALL_WRAP4 COMPAT_SYSCALL_WRAP5 COMPAT_SYSCALL_WRAP6 CRTC_REG_SET CRTC_REG_SET_2 "
    "CRTC_REG_SET_3 CRTC_REG_UPDATE CRTC_REG_UPDATE_2 CRTC_REG_UPDATE_3 CRTC_REG_UPDATE_4 "
    "CRTC_REG_UPDATE_5 CS_SF DA903x_DVC DA903x_LDO DA9063_BUCK DA9063_LDO DEBUGFS_FWSTATS_ADD "
    "DEBUGFS_FWSTATS_DEL DEBUGFS_QUEUE_DUMP DEBUGGER_BOILERPLATE DEFINE_CLK_RPM "
    "DEFINE_CLK_RPM_CXO_BRANCH DEFINE_CLK_RPM_FIXED DEFINE_CLK_RPM_PXO_BRANCH "
    "DEFINE_CLK_RPM_XO_BUFFER DEFINE_SPUFS_ATTRIBUTE DMCU_SF DOTSYM DO_TESTCASE_1 DO_TESTCASE_1B "
    "EF4_LOW_BIT EF4_WIDTH EFX_LOW_BIT EFX_WIDTH EVT_CFG FN FSE_CAT FSE_FUNCTION_NAME "
    "FSE_TYPE_NAME FUNC GATE GATE_BUS GATE_ON GATE_SCLK GS_STRINGS_RW HDMI_SW_DI_N_HEAD_WORD "
    "HDMI_SW_DI_N_PKT_WORD0 HDMI_SW_DI_N_PKT_WORD1 HDMI_SW_DI_N_PKT_WORD2 HDMI_SW_DI_N_PKT_WORD3 "
    "HDMI_SW_DI_N_PKT_WORD4 HDMI_SW_DI_N_PKT_WORD5 HDMI_SW_DI_N_PKT_WORD6 HUBBUB_SF HUBP_SF "
    "HWS_SF HWS_SF1 I2C_SF IA64_KR INT_CFG IPP_SF LE_SF MC13xxx_DEFINE MC13xxx_FIXED_DEFINE "
    "MC13xxx_GPO_DEFINE MUX_CFG NODEMASK_ALLOC OPP_SF P4_ESCR_EMASK_BIT P4_GEN_ESCR_EMASK "
    "PEDIT_FIELDS PFUZE100_COIN_REG PFUZE100_FIXED_REG PFUZE100_SWB_REG PFUZE100_SW_REG "
    "PFUZE100_VGEN_REG PFUZE3000_SW3_REG PFUZE3000_SW_REG PFUZE3000_VCC_REG PRINT_CREG_16bit "
    "PRINT_CREG_32bit PRINT_CREG_8bit PV88060_BUCK PV88060_LDO PV88060_SW PV88080_BUCK "
    "PV88080_HVBUCK PV88090_BUCK PV88090_LDO QM_CMD_SET_FIELD READ_RADIO_REG2 REGJ REQUEST_VALUE "
    "SE_SF SF SFB SF_DDC SF_HPD SMM665_ATTR STRUCT_NAME TF2_SF TF_SF UFS_POWER_DESC_PARAM "
    "UVERBS_HANDLER UVERBS_METHOD UVERBS_OBJECT WM2200_DSP_WIDGETS WRITE_RADIO_REG2 XCAT XFM_SF "
    "_CONST64_ _FSG_MODULE_PARAM _FSG_MODULE_PARAM_ARRAY _FUNC _IA64_KR_PREFIX "
    "__BUILD_IOPORT_SINGLE __DEFINE_CLK_RPMH __DEFINE_CLK_SMD_RPM __DEFINE_CLK_SMD_RPM_BRANCH "
    "__EXECUTE __FUNC __FUNCTION_TRANSFORM __GATE __GENERATE_SUMMARY __MAKE_PASS_NAME_PASS __MPN "
    "__PASS_NAME_PASS __PASS_NAME_PASS_DATA __READ_OPTIMIZATION_SUMMARY __READ_SUMMARY "
    "__STMT_FIXUP __TEST_F_IMPL __UNIQUE_ID __VARIABLE_TRANSFORM __WRITE_OPTIMIZATION_SUMMARY "
    "__WRITE_SUMMARY ____MAKE_OP __compiletime_assert __io_reads_ins __io_writes_outs "
    "__print_time_stat bitfs gb_loopback_ro_stats_attr omap_initcall setbitf test_key_func"
).split())
# Exhaustive Linux 4.19.294 (19,136 .h) + bcmkernel (76 .h) parameterized section / alias /
# initcall / trace / syscall / PCI-fixup wrapper macro fixed-point closure.
BARE_SECTION_WRAPPER_WORDS = tuple((
    "SEC DECLARE_PCI_FIXUP_SECTION __DECLARE_PCI_FIXUP_SECTION "
    "DECLARE_PCI_FIXUP_EARLY DECLARE_PCI_FIXUP_HEADER DECLARE_PCI_FIXUP_FINAL "
    "DECLARE_PCI_FIXUP_ENABLE DECLARE_PCI_FIXUP_RESUME DECLARE_PCI_FIXUP_RESUME_EARLY "
    "DECLARE_PCI_FIXUP_SUSPEND DECLARE_PCI_FIXUP_SUSPEND_LATE "
    "DECLARE_PCI_FIXUP_CLASS_EARLY DECLARE_PCI_FIXUP_CLASS_HEADER "
    "DECLARE_PCI_FIXUP_CLASS_FINAL DECLARE_PCI_FIXUP_CLASS_ENABLE "
    "DECLARE_PCI_FIXUP_CLASS_RESUME DECLARE_PCI_FIXUP_CLASS_RESUME_EARLY "
    "DECLARE_PCI_FIXUP_CLASS_SUSPEND DECLARE_PCI_FIXUP_CLASS_SUSPEND_LATE "
    "__PCPU_ATTRS DEFINE_PER_CPU_SECTION DECLARE_PER_CPU_SECTION KENTRY "
    "DEFINE_PER_CPU DECLARE_PER_CPU DEFINE_PER_CPU_FIRST DECLARE_PER_CPU_FIRST "
    "DEFINE_PER_CPU_SHARED_ALIGNED DECLARE_PER_CPU_SHARED_ALIGNED "
    "DEFINE_PER_CPU_ALIGNED DECLARE_PER_CPU_ALIGNED "
    "DEFINE_PER_CPU_PAGE_ALIGNED DECLARE_PER_CPU_PAGE_ALIGNED "
    "DEFINE_PER_CPU_READ_MOSTLY DECLARE_PER_CPU_READ_MOSTLY "
    "DEFINE_PER_CPU_DECRYPTED DECLARE_PER_CPU_DECRYPTED "
    "EXPORT_PER_CPU_SYMBOL EXPORT_PER_CPU_SYMBOL_GPL "
    "___define_initcall __define_initcall __initcall "
    "ACPI_DECLARE_PROBE_ENTRY _OF_DECLARE "
    "_ELFNOTE ELFNOTE ELFNOTE32 ELFNOTE64 ELFNOTE_START ELFNOTE_END "
    "DEFINE_VVAR BPF_ANNOTATE_KV_PAIR "
    "__alias MODULE_DEVICE_TABLE ALLOW_ERROR_INJECTION "
    "__NOKPROBE_SYMBOL STACK_FRAME_NON_STANDARD "
    "OF_DECLARE_1 OF_DECLARE_1_RET OF_DECLARE_2 "
    "CPUIDLE_METHOD_OF_DECLARE CPU_METHOD_OF_DECLARE _OF_EARLYCON_DECLARE "
    "MACHINE_START DT_MACHINE_START "
    "early_initcall pure_initcall core_initcall core_initcall_sync "
    "postcore_initcall postcore_initcall_sync arch_initcall arch_initcall_sync "
    "subsys_initcall subsys_initcall_sync fs_initcall fs_initcall_sync "
    "rootfs_initcall device_initcall device_initcall_sync "
    "late_initcall late_initcall_sync console_initcall security_initcall "
    "__TRACEPOINT_ENTRY DEFINE_TRACE DEFINE_TRACE_FN DECLARE_TRACE "
    "TRACE_EVENT TRACE_EVENT_FN TRACE_EVENT_FN_COND TRACE_EVENT_CONDITION "
    "TRACE_EVENT_FLAGS __TRACE_EVENT_FLAGS "
    "TRACE_EVENT_PERF_PERM __TRACE_EVENT_PERF_PERM "
    "DEFINE_EVENT DEFINE_EVENT_FN DEFINE_EVENT_PRINT DEFINE_EVENT_CONDITION "
    "TRACE_DEFINE_ENUM TRACE_DEFINE_SIZEOF "
    "DEFINE_BADREQ_EVENT DEFINE_CB_EVENT DEFINE_CHUNK_EVENT DEFINE_ERROR_EVENT "
    "DEFINE_FRWR_DONE_EVENT DEFINE_FSMAP_EVENT DEFINE_GETFSMAP_EVENT "
    "DEFINE_MR_EVENT DEFINE_PMD_FAULT_EVENT DEFINE_PMD_INSERT_MAPPING_EVENT "
    "DEFINE_PMD_LOAD_HOLE_EVENT DEFINE_PTE_FAULT_EVENT DEFINE_RDCH_EVENT "
    "DEFINE_REPLY_EVENT DEFINE_RPC_SOCKET_EVENT DEFINE_RPC_SOCKET_EVENT_DONE "
    "DEFINE_RXPRT_EVENT DEFINE_SEGMENT_EVENT DEFINE_SENDCOMP_EVENT "
    "DEFINE_SQ_EVENT DEFINE_WBC_EVENT DEFINE_WRCH_EVENT "
    "DEFINE_WRITEBACK_EVENT DEFINE_WRITEBACK_RANGE_EVENT "
    "DEFINE_WRITEBACK_WORK_EVENT DEFINE_XEN_MC_BATCH "
    "DEFINE_XEN_MMU_PGD_EVENT DEFINE_XEN_MMU_PTEP_MODIFY_PROT "
    "DEFINE_XEN_MMU_SET_PTE DEFINE_XPRT_EVENT __define_cpu_migrate_event "
    "SYSCALL_DEFINE0 SYSCALL_DEFINE1 SYSCALL_DEFINE2 SYSCALL_DEFINE3 "
    "SYSCALL_DEFINE4 SYSCALL_DEFINE5 SYSCALL_DEFINE6 "
    "SYSCALL_DEFINEx __SYSCALL_DEFINEx "
    "SYSCALL_METADATA SYSCALL_TRACE_ENTER_EVENT SYSCALL_TRACE_EXIT_EVENT "
    "COMPAT_SYSCALL_DEFINE1 COMPAT_SYSCALL_DEFINE2 COMPAT_SYSCALL_DEFINE3 "
    "COMPAT_SYSCALL_DEFINE4 COMPAT_SYSCALL_DEFINE5 COMPAT_SYSCALL_DEFINE6 "
    "COMPAT_SYSCALL_DEFINEx "
    "module_driver builtin_driver "
    "module_platform_driver builtin_platform_driver "
    "module_platform_driver_probe builtin_platform_driver_probe "
    "module_pci_driver builtin_pci_driver "
    "module_amba_driver builtin_amba_driver "
    "module_i2c_driver builtin_i2c_driver "
    "module_misc_device builtin_misc_device "
    "module_usb_driver module_usb_composite_driver DECLARE_USB_FUNCTION_INIT "
    "module_spi_driver module_spi_mem_driver "
    "module_hid_driver module_virtio_driver "
    "module_cpu_feature_match module_lowpan_nhc "
    "module_acpi_driver module_apr_driver module_bcma_driver "
    "module_fsi_driver module_fsl_mc_driver module_gameport_driver "
    "module_iio_sw_device_driver module_iio_sw_trigger_driver "
    "module_isa_driver module_led_trigger module_mcb_driver "
    "module_mei_cl_driver module_mipi_dsi_driver module_mtd_part_parser "
    "module_nd_driver module_ntb_client module_pcmcia_driver "
    "module_pnp_driver module_rpmsg_driver module_scmi_driver "
    "module_serdev_device_driver module_serio_driver module_slim_driver "
    "module_snd_seq_driver module_spmi_driver module_sunxi_rsb_driver "
    "module_typec_altmode_driver module_ulpi_driver "
    "module_w1_family module_wmi_driver "
    # R12 full-tree (45,531 .c + .h) section/syscall/trace/nokprobe multi-hop closure (+139)
    "COMPAT_SYSCALL_DEFINE0 COND_SYSCALL COND_SYSCALL_COMPAT DEFINE_AGF_EVENT "
    "DEFINE_AG_BTREE_LOOKUP_EVENT DEFINE_AG_ERROR_EVENT DEFINE_AG_EVENT DEFINE_AG_EXTENT_EVENT "
    "DEFINE_AG_RESV_EVENT DEFINE_AIL_EVENT DEFINE_ALLOC_EVENT DEFINE_ATTR_EVENT "
    "DEFINE_ATTR_LIST_EVENT DEFINE_BINDER_FUNCTION_RETURN_EVENT DEFINE_BINDER_LOCK_EVENT "
    "DEFINE_BMAP_EVENT DEFINE_BTREE_CUR_EVENT DEFINE_BUF_EVENT DEFINE_BUF_FLAGS_EVENT "
    "DEFINE_BUF_ITEM_EVENT DEFINE_BUNDLE_EVENT DEFINE_BUSY_EVENT DEFINE_CONNECTION_EVENT "
    "DEFINE_DA_EVENT DEFINE_DEFER_ERROR_EVENT DEFINE_DEFER_EVENT DEFINE_DEFER_PENDING_EVENT "
    "DEFINE_DIR2_EVENT DEFINE_DIR2_SPACE_EVENT DEFINE_DISCARD_EVENT DEFINE_DOUBLE_IO_EVENT "
    "DEFINE_DQUOT_EVENT DEFINE_FILESTREAM_EVENT DEFINE_HD_EVENT DEFINE_INODE_ERROR_EVENT "
    "DEFINE_INODE_EVENT DEFINE_INODE_IREC_EVENT DEFINE_INTERFACE_EVENT DEFINE_IOMAP_EVENT "
    "DEFINE_IREF_EVENT DEFINE_IRQ_VECTOR_ACTIVATE_EVENT DEFINE_IRQ_VECTOR_EVENT "
    "DEFINE_IRQ_VECTOR_MOD_EVENT DEFINE_IRQ_VECTOR_RESERVE_EVENT DEFINE_ITRUNC_EVENT "
    "DEFINE_LOCK_EVENT DEFINE_LOGGRANT_EVENT DEFINE_LOG_ITEM_EVENT "
    "DEFINE_MAP_EXTENT_DEFERRED_EVENT DEFINE_MESSAGE_EVENT DEFINE_MODULE_EVENT "
    "DEFINE_NAMESPACE_EVENT DEFINE_NFS4_CLIENTID_EVENT DEFINE_NFS4_COMMIT_EVENT "
    "DEFINE_NFS4_GETATTR_EVENT DEFINE_NFS4_IDMAP_EVENT DEFINE_NFS4_INODE_CALLBACK_EVENT "
    "DEFINE_NFS4_INODE_EVENT DEFINE_NFS4_INODE_STATEID_CALLBACK_EVENT "
    "DEFINE_NFS4_INODE_STATEID_EVENT DEFINE_NFS4_LOCK_EVENT DEFINE_NFS4_LOOKUP_EVENT "
    "DEFINE_NFS4_OPEN_EVENT DEFINE_NFS4_READ_EVENT DEFINE_NFS4_SET_DELEGATION_EVENT "
    "DEFINE_NFS4_TEST_STATEID_EVENT DEFINE_NFS4_WRITE_EVENT DEFINE_NFSD_ERR_EVENT "
    "DEFINE_NFSD_IO_EVENT DEFINE_NFS_DIRECTORY_EVENT DEFINE_NFS_DIRECTORY_EVENT_DONE "
    "DEFINE_NFS_INODE_EVENT DEFINE_NFS_INODE_EVENT_DONE DEFINE_NFS_LOOKUP_EVENT "
    "DEFINE_NFS_LOOKUP_EVENT_DONE DEFINE_NFS_RENAME_EVENT DEFINE_NFS_RENAME_EVENT_DONE "
    "DEFINE_OCFS2_BTREE_EVENT DEFINE_OCFS2_GET_BLOCK_EVENT DEFINE_OCFS2_INT_EVENT "
    "DEFINE_OCFS2_INT_INT_EVENT DEFINE_OCFS2_POINTER_EVENT DEFINE_OCFS2_REFCOUNT_TREE_OPS_EVENT "
    "DEFINE_OCFS2_STRING_EVENT DEFINE_OCFS2_TRUNCATE_LOG_OPS_EVENT DEFINE_OCFS2_UINT_EVENT "
    "DEFINE_OCFS2_UINT_INT_EVENT DEFINE_OCFS2_UINT_UINT_EVENT DEFINE_OCFS2_UINT_UINT_UINT_EVENT "
    "DEFINE_OCFS2_ULL_EVENT DEFINE_OCFS2_ULL_INT_EVENT DEFINE_OCFS2_ULL_INT_INT_INT_EVENT "
    "DEFINE_OCFS2_ULL_UINT_EVENT DEFINE_OCFS2_ULL_UINT_UINT_EVENT "
    "DEFINE_OCFS2_ULL_UINT_UINT_UINT_EVENT DEFINE_OCFS2_ULL_ULL_EVENT "
    "DEFINE_OCFS2_ULL_ULL_UINT_EVENT DEFINE_OCFS2_ULL_ULL_UINT_UINT_EVENT "
    "DEFINE_OCFS2_ULL_ULL_ULL_EVENT DEFINE_OCFS2_XATTR_FIND_EVENT DEFINE_OPERATION_EVENT "
    "DEFINE_PAGE_EVENT DEFINE_PAGE_FAULT_EVENT DEFINE_PERAG_REF_EVENT "
    "DEFINE_PHYS_EXTENT_DEFERRED_EVENT DEFINE_READPAGE_EVENT "
    "DEFINE_REFCOUNT_DOUBLE_EXTENT_AT_EVENT DEFINE_REFCOUNT_DOUBLE_EXTENT_EVENT "
    "DEFINE_REFCOUNT_EXTENT_AT_EVENT DEFINE_REFCOUNT_EXTENT_EVENT "
    "DEFINE_REFCOUNT_TRIPLE_EXTENT_EVENT DEFINE_REPAIR_EXTENT_EVENT DEFINE_REPAIR_RMAP_EVENT "
    "DEFINE_RESCHED_IPI_EVENT DEFINE_RMAPBT_EVENT DEFINE_RMAP_EVENT DEFINE_RW_EVENT "
    "DEFINE_SCRUB_BLOCK_ERROR_EVENT DEFINE_SCRUB_EVENT DEFINE_SCRUB_FBLOCK_ERROR_EVENT "
    "DEFINE_SCRUB_INO_ERROR_EVENT DEFINE_SCRUB_SBTREE_EVENT DEFINE_SIMPLE_IO_EVENT "
    "DEFINE_SMB3_CMD_DONE_EVENT DEFINE_SMB3_CMD_ERR_EVENT DEFINE_SMB3_ENTER_EXIT_EVENT "
    "DEFINE_SMB3_EXIT_ERR_EVENT DEFINE_SMB3_FD_ERR_EVENT DEFINE_SMB3_INF_ERR_EVENT "
    "DEFINE_SMB3_MID_EVENT DEFINE_SMB3_OPEN_DONE_EVENT DEFINE_SMB3_OPEN_ERR_EVENT "
    "DEFINE_SMB3_RECONNECT_EVENT DEFINE_SMB3_RW_DONE_EVENT DEFINE_SMB3_RW_ERR_EVENT "
    "DEFINE_STATEID_EVENT DEFINE_SWAPEXT_EVENT DEFINE_TRANS_EVENT NOKPROBE_SYMBOL "
    "COMPAT_SYSCALL_WRAPx"
).split())
# Exhaustive Linux 4.19.294 (26,252 .c + 19,136 .h) + bcmkernel (67 .c + 76 .h) = 45,531 files
# file-local & cross-tree EXPORT_SYMBOL* generator macro multi-hop fixed-point closure (+51).
BARE_FILE_LOCAL_EXPORT_GEN_WORDS = tuple((
    "ATOMIC64_DECL ATOMIC64_DECL_ONE ATOMIC64_EXPORT ATOMIC64_FETCH_OPS ATOMIC_FETCH_OPS "
    "BPF_TRACE_DEFN_x DECLARE_ACPI_FWNODE_OPS DECLARE_EXPORT DEFINE_ASAN_LOAD_STORE "
    "DEFINE_ASAN_REPORT_LOAD DEFINE_ASAN_REPORT_STORE DEFINE_ASAN_SET_SHADOW "
    "DEFINE_BATCHED_ENTROPY I_0 I_s3s1s2 I_u1 I_u1s2 I_u1u2 I_u1u2s3 I_u1u2u3 I_u2s3u1 I_u2u1 "
    "I_u2u1msb32msb3 I_u2u1msb32u3 I_u2u1msbdu3 I_u2u1msbu3 I_u2u1s3 I_u2u1u3 I_u3u1u2 I_u3u2u1 "
    "LV1_CALL MPC8XXX_SPI_RX_BUF MPC8XXX_SPI_TX_BUF PCI_PORT_IN PCI_PORT_OUT PCI_USER_READ_CONFIG "
    "PCI_USER_WRITE_CONFIG RODATA RO_DATA RO_DATA_SECTION STANDARD_PARAM_DEF SUBSYS VBG_LOG "
    "__CMPXCHG_CASE __CMPXCHG_DBL define_dev_printk_level define_fbtft_write_reg "
    "define_netdev_printk_level kstrto_from_user lm3533_ctrlbank_get lm3533_ctrlbank_set"
).split())
# Exhaustive Linux 4.19.294 + bcmkernel (45,531 .c + .h) inline asm template /
# symbol rename / coprocessor / export wrapper macro multi-hop fixed-point closure.
BARE_ASM_EXPORT_WRAPPER_WORDS = tuple((
    "asm_volatile_goto _BUG_FLAGS ALIAS_MV define_machine nfit_test_watermark "
    "COMMENT DEFINE BLANK OFFSET __RENAME SYSCALL_ALIAS cond_syscall "
    "__arm_smccc_1_1 ___arm_smccc_1_1 __arm_smccc_1_1_smc __arm_smccc_1_1_hvc "
    "arm_smccc_1_1_smc arm_smccc_1_1_hvc arm_smccc_1_1_invoke __fail_smccc_1_1 "
    "write_sysreg __write_sysreg read_sysreg __read_sysreg "
    "write_sysreg_s read_sysreg_s write_sysreg_el0 read_sysreg_el0 "
    "CPUIF_MAP CPUIF_MAP_LO_HI "
    "read_cpuid read_cpuid_ext read_cpuid_id read_cpuid_cachetype "
    "read_cpuid_tcmstatus read_cpuid_mpidr cpuid_feature_extract "
    "__tlb_op tlb_op tlb_l2_op "
    "mcr mcr2 mrc mrc2 mcrr mrrc MCR14 MRC14 "
    "ARM_DBG_READ ARM_DBG_WRITE cpu_get_ttbr write_special read_special "
    "__inst_arm ___inst_arm __inst_thumb16 ___inst_thumb16 "
    "__inst_thumb32 ___inst_thumb32 __inst_arm_thumb16 __inst_arm_thumb32 "
    "__emit_inst ____emit_inst __HVC __SMC __ERET __MSR_ELR_HYP WASM "
    "isb dsb dmb __arm_heavy_mb csdb CSDB WFE SEV wfe sev wfi WFI "
    "ATOMIC_OP ATOMIC_OP_RETURN ATOMIC_FETCH_OP ATOMIC_OPS "
    "ATOMIC64_OP ATOMIC64_OP_RETURN ATOMIC64_FETCH_OP ATOMIC64_OPS "
    "BUG BUG_INSTR BUG_INSTR_VALUE __BUG _BUG WARN_TAINT WARN_TAINT_ONCE "
    "__WARN_TAINT __WARN_ONCE_TAINT __WARN_printf_taint "
    "__get_user_asm __get_user_asm_byte __get_user_asm_half __get_user_asm_word "
    "__get_user_x __get_user_x_32t __get_user_x_64t "
    "__put_user_asm __put_user_asm_byte __put_user_asm_half __put_user_asm_word __put_user_asm_dword "
    "__put_user_check __put_user_nocheck_1 __put_user_nocheck_2 __put_user_nocheck_4 "
    "__futex_atomic_op __pv_stub __pv_add_carry_stub __pv_stub_mov_hi "
    "v7_exit_coherency_flush ALT_UP ALT_UP_B __ALT_SMP_ASM _ASM_NOKPROBE "
    "FKB_FN nbuff_flush_dcache_area nbuff_inval_dcache_range "
    "__cpuc_flush_line __cpuc_clean_line __cpuc_inv_line "
    "__cond_export_sym_1 EXPORT_WEXT_HANDLER __LL_SC_EXPORT "
    "rshift_rhlc mfspr mtspr SET_XMM __GEN_RMWcc __raw_cmpxchg membar_safe "
    # R12 full-tree (45,531 .c + .h) cross-arch parameterized inline-asm / GAS template closure (+877)
    "AARCH64_DBG_READ AARCH64_DBG_WRITE ALTERNATIVE ALTERNATIVE_2 ALTERNATIVE_CB ALTINSTR_ENTRY "
    "ALTINSTR_REPLACEMENT ARM ARM64_LSE_ATOMIC_INSN ASM_BUG_FLAGS ASM_EXCEPTIONTABLE_ENTRY "
    "ASM_EXCEPTIONTABLE_ENTRY_EFAULT ASM_FTR_IF ASM_FTR_IFCLR ASM_FTR_IFSET ASM_MFF "
    "ASM_MMU_FTR_IF ASM_MMU_FTR_IFCLR ASM_MMU_FTR_IFSET ASM_MTF ATOMIC64_FETCH_OP_AND "
    "ATOMIC64_FETCH_OP_RELAXED ATOMIC64_FETCH_OP_SUB ATOMIC64_OP_ADD_RETURN "
    "ATOMIC64_OP_RETURN_RELAXED ATOMIC64_OP_SUB_RETURN ATOMIC_FETCH_OP_AND "
    "ATOMIC_FETCH_OP_RELAXED ATOMIC_FETCH_OP_SUB ATOMIC_OP_ADD_RETURN ATOMIC_OP_RETURN_RELAXED "
    "ATOMIC_OP_SUB_RETURN BAT_SHOW_601 BAT_SHOW_603 BCM_BAR2_16M_QUIRK BFIRST BITMASK BIT_OP "
    "BIT_OPS BUILDIO CACHE_ALL_LOOP CACHE_RANGE_LOOP_1 CACHE_RANGE_LOOP_2 CC_SET CMPXCHG_GEN "
    "COMPAT_SYS_NI COPROCESSOR_INSTRUCTIONS_MC_MR COPROCESSOR_INSTRUCTIONS_ST_LD CRC32 CRC32C "
    "CURRENT_THREAD_INFO CVMX_CACHE CVMX_CACHE_LCKL2 CVMX_CACHE_LTGL2I CVMX_CACHE_WBIL2 "
    "CVMX_CACHE_WBIL2I CVMX_DONT_WRITE_BACK CVMX_PREPARE_FOR_STORE CVMX_RDHWR CVMX_RDHWRNV "
    "DATA_PROCESSING16 DATA_PROCESSING32_DM DATA_PROCESSING32_DNM DATA_PROCESSING32_NM "
    "DATA_PROCESSING_DM DATA_PROCESSING_DNM DATA_PROCESSING_NM DECLARE_DYN_IN DECLARE_DYN_OUT "
    "DECLARE_IO DEFINE_BASIC_PRINT_TYPE_FUNC DEFINE_BITOP DEFINE_FETCH_bitfield "
    "DEFINE_FETCH_deref DEFINE_FETCH_memory DEFINE_FETCH_reg DEFINE_FETCH_retval "
    "DEFINE_FETCH_stack DEFINE_FETCH_symbol DEFINE_LOG_RECOVER_BUF_ITEM "
    "DEFINE_LOG_RECOVER_ICREATE_ITEM DEFINE_LOG_RECOVER_INO_ITEM DEFINE_LOG_RECOVER_ITEM "
    "DEFINE_LONGS DEFINE_OCFS2_DENTRY_OPS DEFINE_OCFS2_FILE_OPS DEFINE_TESTOP DEF_MMIO_IN_D "
    "DEF_MMIO_IN_X DEF_MMIO_OUT_D DEF_MMIO_OUT_X DEF_NATIVE DEVICE_MASK DEVID DEVID_FIELD DV_SET "
    "ENTRY ENTRY_CFI EXC EX_TABLE FASTOP1 FASTOP1SRC2 FASTOP1SRC2EX FASTOP2 FASTOP2CL FASTOP2R "
    "FASTOP2W FASTOP3WCL FIRST_ENTRY FOP1E FOP1EEX FOP2E FOP3E FOP_FUNC FOP_START FPU_get_user "
    "FPU_put_user FUNCTION_FOR32 FUNCTION_INVARIANT GEN_BINARY_RMWcc GEN_BINARY_SUFFIXED_RMWcc "
    "GEN_READ_WB_REG_CASES GEN_UNARY_RMWcc GEN_UNARY_SUFFIXED_RMWcc GEN_WRITE_WB_REG_CASES "
    "GET_FPEMU_CTL GET_SIGSET GET_STATUS GET_UNALIGN_CTL GET_USER GET_VAL GLOBAL_ENTRY "
    "GPR_OFFSET_NAME GetBF H8300_GEN_BITOP H8300_GEN_TEST_BITOP HSTATE_FIELD "
    "INSTR_LEN_SANITY_CHECK IOCTL_IN JUMP_TO_ALIGN LBZCIX LDD_USER LDS LDT LOAD_DFORM_TEST "
    "LOAD_FLOAT_DFORM_TEST LOAD_FLOAT_XFORM_TEST LOAD_STORE LOAD_VMX_DFORM_TEST "
    "LOAD_VMX_XFORM_TEST LOAD_VSX_DFORM_TEST LOAD_VSX_XFORM_TEST LOAD_XFORM_TEST LXVD2X "
    "LXVD2X_ROT MAC_ESP_PDMA_LOOP MAC_ESP_PIO_FILL MAC_ESP_PIO_LOOP MASKEXPAND MFTMR MFVRD "
    "MOVE_16_WORDS MOVE_BYTE MOVE_WORD MRC MTTMR MTVRD MaskAndSetBF NATIVE_LABEL NEW_AUX_ENT "
    "OLDINSTR OLDINSTR_2 OLDINSTR_PADDING PARALLEL_ADD_SUB PBUS_Mask PCRTC_Mask PDAC_Mask "
    "PDMA_Mask PERCPU_OP PEXTDEV_Mask PFB_Mask PFIFO_Mask PGRAPH_Mask PMC_Mask PPC405_ERR77 "
    "PPC_ADD PPC_ADDI PPC_ADDIS PPC_AND PPC_ANDI PPC_AND_DOT PPC_BPF_LDARX PPC_BPF_LL "
    "PPC_BPF_LOAD_CPU PPC_BPF_LWARX PPC_BPF_STDCX PPC_BPF_STL PPC_BPF_STLU PPC_BPF_STWCX PPC_CMPD "
    "PPC_CMPDI PPC_CMPLD PPC_CMPLDI PPC_CMPLW PPC_CMPLWI PPC_CMPW PPC_CMPWI PPC_COPY PPC_DARN "
    "PPC_DCBAL PPC_DCBZL PPC_DIVDU PPC_DIVWU PPC_ERATILX PPC_ERATIVAX PPC_ERATRE PPC_ERATSX "
    "PPC_ERATSX_DOT PPC_ERATWE PPC_EXTSW PPC_FUNC_ADDR PPC_ICBT PPC_ICSWEPX PPC_ICSWX PPC_LBZ "
    "PPC_LBZ_OFFS PPC_LD PPC_LDARX PPC_LDBRX PPC_LDX PPC_LD_OFFS PPC_LHBRX PPC_LHBRX_OFFS PPC_LHZ "
    "PPC_LHZ_OFFS PPC_LI PPC_LI32 PPC_LI64 PPC_LIS PPC_LLARX PPC_LL_OFFS PPC_LQARX PPC_LWARX "
    "PPC_LWZ PPC_LWZ_OFFS PPC_MFBHRBE PPC_MR PPC_MSGCLR PPC_MSGCLRP PPC_MSGSND PPC_MSGSNDP "
    "PPC_MTCTR PPC_MTLR PPC_MULD PPC_MULHWU PPC_MULI PPC_MULW PPC_NEG PPC_NTOHS_OFFS PPC_OR "
    "PPC_ORI PPC_ORIS PPC_PASTE PPC_POPCNTB PPC_POPCNTD PPC_POPCNTW PPC_RLDICL PPC_RLDICR "
    "PPC_RLWIMI PPC_RLWINM PPC_SLBFEE_DOT PPC_SLBIA PPC_SLD PPC_SLDI PPC_SLW PPC_SLWI PPC_SRAD "
    "PPC_SRADI PPC_SRD PPC_SRDI PPC_SRW PPC_SRWI PPC_STB PPC_STD PPC_STDU PPC_STDX PPC_STH "
    "PPC_STQCX PPC_STW PPC_STWU PPC_SUB PPC_TLBIE PPC_TLBIEL PPC_TLBIE_5 PPC_TLBILX "
    "PPC_TLBILX_ALL PPC_TLBILX_PID PPC_TLBILX_VA PPC_TLBIVAX PPC_TLBSRX_DOT PPC_WAIT PPC_XOR "
    "PPC_XORI PPC_XORIS PRAMDAC_Mask PRAMFC_Mask PRAM_Mask PRM_Mask PROG PTIMER_Mask PUT_SIGSET "
    "PUT_USER PV_CALLEE_SAVE_REGS_THUNK PV_THUNK_NAME READ_WB_REG_CASE RELOAD_SEG RESERVE_BRK "
    "RESERVE_BRK_ARRAY REST_16VSRS REST_2VSRS REST_32VSRS REST_4VSRS REST_8VSRS REST_VSR "
    "RISCV_FENCE RMON_UPDATE RSR RSR_CCOMPARE SAVE_16VSRS SAVE_2VSRS SAVE_32VSRS SAVE_4VSRS "
    "SAVE_8VSRS SAVE_VSR SET_ABS SET_LOW_TERMIOS_BITS SET_PSTATE_PAN SET_PSTATE_SSBS "
    "SET_PSTATE_UAO SHARED_SPRNG_WRAPPER SHIFTS32 SINGLE_LOAD SINGLE_STORE SPRNG_WRAPPER "
    "SPRNG_WRAPPER_GET SPRNG_WRAPPER_SET STACK_PT_REGS_OFFSET STBCIX STD_USER STOP_SPR "
    "STORE_DFORM_TEST STORE_FLOAT_DFORM_TEST STORE_FLOAT_XFORM_TEST STORE_VMX_DFORM_TEST "
    "STORE_VMX_XFORM_TEST STORE_VSX_DFORM_TEST STORE_VSX_XFORM_TEST STORE_XFORM_TEST STR STS STT "
    "STXVD2X STXVD2X_ROT SVCPU_FIELD SWITCHTEC_QUIRK SYSFS_PMCSETUP SYSFS_SPRSETUP SYSNR SYS_NI "
    "SetBitField TABORT TEST TESTCASE_START TEST_ARM_TO_THUMB_INTERWORK_P "
    "TEST_ARM_TO_THUMB_INTERWORK_R TEST_BB TEST_BB_R TEST_BB_X TEST_BF TEST_BF_P TEST_BF_R "
    "TEST_BF_RR TEST_BF_RX TEST_BF_X TEST_COPROCESSOR TEST_IT TEST_ITBLOCK TEST_LD TEST_LDARX "
    "TEST_LFDX TEST_LFSX TEST_LVX TEST_LWZ TEST_LWZX TEST_LXVD2X TEST_N_BIT_OP TEST_P TEST_POPPC "
    "TEST_PR TEST_PRR TEST_R TEST_RMASKED TEST_RP TEST_RPR TEST_RR TEST_RRP TEST_RRR TEST_RRRR "
    "TEST_RRX TEST_RX TEST_STD TEST_STDCX TEST_STFDX TEST_STFSX TEST_STVX TEST_STXVD2X "
    "TEST_SUPPORTED TEST_THUMB_TO_ARM_INTERWORK_P TEST_UNSUPPORTED TEST_X THUMB TMRN TRECLAIM "
    "VCMPEQUB_RC VCMPEQUD_RC VDSO_AUX_ENT VPERMXOR VPMSUMD VPMSUMW VSX_XX1 WEAK WRITE_WB_REG_CASE "
    "WSR WSR_CCOMPARE XSTATE_OP XSTR XVCPSGNDP XXLOR XXSWAPD ZORRO_ESP_PIO_FILL "
    "ZORRO_ESP_PIO_LOOP _ALTERNATIVE_CFG _ASM_EXTABLE_EX _ASM_EXTABLE_FAULT _ASM_EXTABLE_HANDLE "
    "_ASM_EXTABLE_REFCOUNT _ASM_INSN32_IF_MM _ASM_INSN_IF_MIPS _ASM_MACRO_0 _ASM_MACRO_2R "
    "_ASM_MACRO_2R_1S _ASM_MACRO_3R _ASM_MACRO_CRC32 _BUGVERBOSE_LOCATION _CRC32 "
    "_DATA_PROCESSING32_DM _DATA_PROCESSING32_DNM _DATA_PROCESSING_DM _DATA_PROCESSING_DNM "
    "_LoadHW _LoadHWU _LoadW _LoadWU _StoreHW _StoreW __ALTERNATIVE_CFG __ALTERNATIVE_CFG_CB "
    "__AMO __ASM_SIZE __ATOMIC64_OP __ATOMIC64_OPS __ATOMIC_CONST_OP __ATOMIC_CONST_OPS "
    "__ATOMIC_OP __ATOMIC_OPS __BUGVERBOSE_LOCATION __BUG_ENTRY __BUG_FLAGS __BUG_REL "
    "__BUILD_EVA_INSN __BUILD_MSA_CTL_REG __CALL_PAL_R0 __CALL_PAL_RW1 __CALL_PAL_RW2 "
    "__CALL_PAL_W1 __CALL_PAL_W2 __CMPWAIT_CASE __DEC_PROM_O32 __GET_DW __IA32_COMPAT_SYS_STUBx "
    "__IA32_SYS_STUBx __INSTR_BSWAP __LL_SC_ATOMIC __LL_SC_ATOMIC64 __LL_SC_CALL __LL_SC_CMPXCHG "
    "__LL_SC_CMPXCHG_DBL __LL_SC_PREFIX __MODULE_JAL __OLDINSTR __PPC_EH __PPC_RA __PPC_RA0 "
    "__PPC_RB __PPC_RS __PPC_RT __PROM_O32 __PUT_DW __PVOP_CALL __PVOP_CALLEESAVE __PVOP_VCALL "
    "__PVOP_VCALLEESAVE __SET_ABS __SYSFS_SPRSETUP_READ_WRITE __TLBI_0 __TLBI_1 __TLBI_N "
    "__WARN_FLAGS __X32_COMPAT_SYS_STUBx __XCHG_CASE ___PPC_RA ___PPC_RB ___PPC_RS ___PPC_RT "
    "____PVOP_CALL ____PVOP_VCALL ____constant_copy_from_user_asm ____down_read ____down_write "
    "___asm_opcode_identity16 ___asm_opcode_identity32 ___asm_opcode_swab16 ___asm_opcode_swab32 "
    "___asm_opcode_thumb32_compose ___asm_opcode_thumb32_first ___asm_opcode_thumb32_second "
    "___asm_opcode_to_mem_arm ___asm_opcode_to_mem_thumb16 ___cond_export_sym "
    "___constant_copy_from_user_asm ___constraints ___count_args ___opcode_identity16 "
    "___opcode_identity32 ___opcode_swab16 ___opcode_swab32 __arc_get_user_one __arc_put_user_one "
    "__asmeq __cacheop_user_asmx __cmpxchg_asm __cmpxchg_double __cmpxchg_user __cond_export_sym "
    "__constant_copy_from_user_asm __constant_copy_to_user_asm __constraints __count_args "
    "__define_machine_initcall __do_in_asm __do_out_asm __fsl_a008585_read_reg "
    "__fsl_read_rio_config __futex_atomic_ex_table __futex_atomic_op1 __futex_atomic_op2 "
    "__futex_cas_op __get16_unaligned_check __get32_unaligned_check __get8_unaligned_check "
    "__get_data_asm __get_data_asm_ll32 __get_dbe_asm __get_kernel_common __get_user_8 "
    "__get_user_allowed __get_user_asm2 __get_user_asm_ex __get_user_asm_nozero "
    "__get_user_asm_u64 __get_user_asmx __get_user_check __get_user_common __get_user_err "
    "__get_user_error __get_user_internal __get_user_nocheck __get_user_size "
    "__get_user_size_allowed __hfi1_trace_def __hisi_161010101_read_reg __invoke_copy_from "
    "__invoke_copy_to __kvm_at __loadsegment_simple __mem_to_opcode_arm __mem_to_opcode_thumb16 "
    "__mtmsrd __op_bit __op_bit_ord __opcode_thumb32_compose __opcode_thumb32_first "
    "__opcode_thumb32_second __opcode_to_mem_arm __opcode_to_mem_thumb16 __percpu_arg "
    "__put16_unaligned_check __put32_unaligned_check __put_data_asm __put_data_asm_ll32 "
    "__put_dbe_asm __put_user_8 __put_user_allowed __put_user_asm2 __put_user_asm_ex "
    "__put_user_asm_u64 __put_user_asmx __put_user_err __put_user_error __put_user_internal "
    "__put_user_nocheck __put_user_size __put_user_size_allowed __put_user_x __raw_try_cmpxchg "
    "__read_32bit_c0_ctrl_register __read_32bit_c2_register __read_32bit_gc0_register "
    "__read_64bit_c2_register __read_64bit_c2_split __read_64bit_gc0_register "
    "__read_ulong_gc0_register __readx_32bit_c0_register __stringify_in_c __sun50i_a64_read_reg "
    "__test_and_op_bit __test_and_op_bit_ord __tlbi __tlbi_user __tsi108_read_pci_config "
    "__uaccess_disable __uaccess_enable __user_cache_maint __user_swpX_asm __user_swp_asm "
    "__user_swpb_asm __write_32bit_c0_ctrl_register __write_32bit_c0_register "
    "__write_32bit_c2_register __write_32bit_gc0_register __write_64bit_c0_register "
    "__write_64bit_c0_split __write_64bit_c2_register __write_64bit_c2_split "
    "__write_64bit_gc0_register __write_ulong_c0_register __write_ulong_gc0_register "
    "__writex_32bit_c0_register __xadd __xchg_asm __xchg_op _paravirt_alt "
    "_read_32bit_cp1_register _write_32bit_cp1_register alt_max_short alt_rlen alternative "
    "alternative_2 alternative_call alternative_call_2 alternative_input alternative_input_2 "
    "alternative_io altinstr_len and_creg arch_this_cpu_add arch_this_cpu_add_return "
    "arch_this_cpu_to_op arch_timer_reg_read_stable asm_safe assign_in_user assign_in_user_cast "
    "b_altinstr b_replacement build_mmio_read build_mmio_write builtin_mips_cdmm_driver cff "
    "cmpxchg_double_local convert_in_user csr_clear csr_read csr_read_clear csr_read_set csr_set "
    "csr_swap csr_write ctf e_altinstr e_replacement emu_cmp_ril emu_load_ril emu_store_ril "
    "exynos_v7_exit_coherency_flush f64reg fmrx fmxr get_creg get_single_pvr get_sr get_user_cast "
    "get_user_seg hyp_alternate_select kernel_insn kernel_ld kernel_ll kernel_sc kernel_sd "
    "kernel_termios_to_user_termio kernel_termios_to_user_termios "
    "kernel_termios_to_user_termios_1 lazy_load_gs loadsegment loadsegment_ds loadsegment_es "
    "loadsegment_fs machine_arch_initcall machine_arch_initcall_sync machine_core_initcall "
    "machine_core_initcall_sync machine_device_initcall machine_device_initcall_sync "
    "machine_early_initcall machine_fs_initcall machine_fs_initcall_sync machine_late_initcall "
    "machine_late_initcall_sync machine_postcore_initcall machine_postcore_initcall_sync "
    "machine_rootfs_initcall machine_subsys_initcall machine_subsys_initcall_sync mfctl mfpmr "
    "mfsp mftc0 mftgpr mftmr mftr module_comedi_driver module_comedi_pci_driver "
    "module_comedi_pcmcia_driver module_comedi_usb_driver module_gbphy_driver "
    "module_greybus_driver module_hda_codec_driver module_mips_cdmm_driver module_spk_synth "
    "module_usb_stor_driver module_vfio_reset_handler module_vop_driver mtpmr mttc0 mttgpr mttmr "
    "mttr nlm_read_c2_bucksize nlm_read_c2_cc0 nlm_read_c2_cc1 nlm_read_c2_cc10 nlm_read_c2_cc11 "
    "nlm_read_c2_cc12 nlm_read_c2_cc13 nlm_read_c2_cc14 nlm_read_c2_cc15 nlm_read_c2_cc2 "
    "nlm_read_c2_cc3 nlm_read_c2_cc4 nlm_read_c2_cc5 nlm_read_c2_cc6 nlm_read_c2_cc7 "
    "nlm_read_c2_cc8 nlm_read_c2_cc9 nlm_write_c2_bucksize nlm_write_c2_cc0 nlm_write_c2_cc1 "
    "nlm_write_c2_cc10 nlm_write_c2_cc11 nlm_write_c2_cc12 nlm_write_c2_cc13 nlm_write_c2_cc14 "
    "nlm_write_c2_cc15 nlm_write_c2_cc2 nlm_write_c2_cc3 nlm_write_c2_cc4 nlm_write_c2_cc5 "
    "nlm_write_c2_cc6 nlm_write_c2_cc7 nlm_write_c2_cc8 nlm_write_c2_cc9 nops oldinstr_pad_len "
    "or_creg paravirt_alt percpu_from_op percpu_stable_op percpu_to_op percpu_unary_op popb popl "
    "popw pushb pushl pushw put_user_force read_32bit_cp1_register read_debug read_gicreg "
    "read_octeon_64bit_hash_dword read_octeon_64bit_hash_sha512 read_sysreg_case read_sysreg_el1 "
    "read_sysreg_el2 read_sysreg_elx read_user_wptr restore_debug safe_load safe_store save_debug "
    "save_static_function savesegment set_creg set_sr set_user_gs set_user_seg stringify_in_c "
    "syscall_enter sysreg_clear_set test_illegal test_legit this_cpu_cmpxchg_double_8 user_cache "
    "user_insn user_lb user_lbu user_ld user_lh user_ll user_lw user_lwl user_lwr user_sb user_sc "
    "user_sd user_sh user_sw user_swl user_swr user_termio_to_kernel_termios "
    "user_termios_to_kernel_termios user_termios_to_kernel_termios_1 vhost_get_avail "
    "vhost_get_used vhost_get_user vhost_put_user write_32bit_cp1_register write_debug "
    "write_gicreg write_octeon_64bit_block_dword write_octeon_64bit_block_sha512 "
    "write_octeon_64bit_hash_dword write_octeon_64bit_hash_sha512 write_sysreg_el1 "
    "write_sysreg_el2 write_sysreg_elx wrtspr xstr"
).split()) + BARE_FILE_LOCAL_EXPORT_GEN_WORDS
# Exhaustive Linux 4.19.294 + bcmkernel (19,212 .h) pure #param stringification macro closure.
BARE_STRINGIFY_MACRO_WORDS = tuple((
    "__stringify __stringify_1 __diag_str __diag_str1 "
    "TUSER __MODULE_STRING TO_STR "
    "__SC_STR_ADECL __SC_STR_TDECL __TRACE_INCLUDE TRACE_INCLUDE "
    "__data_id_stringify __fid_stringify PALMAS_DATASHEET_NAME TP_printk "
    "stringify stringify_ to_string qqstr vfpreg _nblank nblank "
    "CVMX_TMP_STR CVMX_TMP_STR2 FSE_QUOTE FSE_EXPAND_AND_QUOTE "
    "NUM_TO_STR DEFINED_NUM_TO_STR MAKE_STR _MAKE_STR "
    "STR1 __STR __str __str2 _str "
    "__ASM_STR __ASM_FORM __ASM_FORM_RAW __ASM_FORM_COMMA "
    "__ASM_SEL __ASM_SEL_RAW __REG_SEL "
    "_GCC_PLUGIN_STRINGIFY __GCC_PLUGIN_STRINGIFY "
    "__rseq_str __rseq_str_1 CAT2_STR CAT2_STR_ "
    "DRX_VERSIONSTRING DRX_VERSIONSTRING_HELP "
    "_EXPAND_EXTABLE_HANDLE _ASM_EXTABLE __KVM_EXTABLE __nops "
    # R13 full-tree (45,531 .c + .h) pure #param stringification macro closure (+16)
    "ARMV7_EVENT_ATTR_RESOLVE ARMV8_EVENT_ATTR_RESOLVE BLOG_RULE_DECL GENERATE_STRING "
    "QEDE_RQSTAT_STRING QEDE_STAT_STRING QEDE_TQSTAT_STRING RCU_STATE_NAME STRING STRINGX "
    "TP_printk_btrfs VCPU_TP_PRINTK _STR __ASM_REG qstr sur40_str"
).split())
BARE_INLINE_ASM_WORDS = ("__asm__", "__asm", "asm", "asm_volatile_goto", "asm_inline")

BARE_SECTION_ATTR_SET = frozenset(BARE_SECTION_ATTR_WORDS)
BARE_PRAGMA_SET = frozenset(BARE_PRAGMA_WORDS)
BARE_INLINE_ASM_SET = frozenset(BARE_INLINE_ASM_WORDS)
BARE_HEADER_PASTE_EXACT_SET = frozenset(BARE_HEADER_PASTE_EXACT_WORDS)

# Exhaustive Linux 4.19.294 full-tree (61,887 files, 19,143 .h) pure token-pasting
# macro fixed-point transitive closure (27 seeds + 23 transitive wrappers + STR_CONCAT2).
FORBIDDEN_HEADER_PASTE_MACROS = BARE_HEADER_PASTE_EXACT_SET | frozenset({
    "__CONCAT", "CONCATENATE", "CONCAT__", "CONCAT_",
    "____glue", "__glue", "GLUE", "XGLUE",
    "___PASTE", "__PASTE", "PASTE", "PASTE2",
    "_ELFNOTE_PASTE", "__fw_concat1", "__fw_concat", "IPSET_CONCAT",
    "_UVERBS_PASTE", "__D_PASTE__", "__D_PASTE", "_IO_CONCAT", "IO_CONCAT",
    "_IA64_KR_PASTE", "_GCC_PLUGIN_CONCAT2", "_GCC_PLUGIN_CONCAT3", "STR_CONCAT2",
})
FORBIDDEN_SECTION_WRAPPER_MACROS = frozenset(BARE_SECTION_WRAPPER_WORDS)
FORBIDDEN_FILE_LOCAL_EXPORT_GEN_MACROS = frozenset(BARE_FILE_LOCAL_EXPORT_GEN_WORDS)
FORBIDDEN_ASM_EXPORT_WRAPPER_MACROS = frozenset(BARE_ASM_EXPORT_WRAPPER_WORDS)
FORBIDDEN_STRINGIFY_MACROS = frozenset(BARE_STRINGIFY_MACRO_WORDS)

# Unified 100%-synchronized bare banned identifier set for fast-path, trigger regex, and lexical guard.
ALL_BANNED_BARE_IDENT_SET = (
    BARE_SECTION_ATTR_SET
    | BARE_PRAGMA_SET
    | BARE_INLINE_ASM_SET
    | FORBIDDEN_HEADER_PASTE_MACROS
    | FORBIDDEN_SECTION_WRAPPER_MACROS
    | FORBIDDEN_ASM_EXPORT_WRAPPER_MACROS
    | FORBIDDEN_STRINGIFY_MACROS
)

def _build_hunk_security_trigger_re() -> re.Pattern:
    return re.compile(
        r"(?i:export|symbol|ksymtab|kstrtab|kcrctab|crc_symbol|disable_exports|"
        r"paste|concat|glue|include|define|undef|pragma)"
        r'''|##|%:|<:|:>|<%|%>|\\|\?\?|/\*|\*/|#|"|'|\$|[^\x00-\x7f]'''
        r"|\b(?:" + "|".join(sorted(ALL_BANNED_BARE_IDENT_SET)) + r")\b",
        re.ASCII,
    )


def __getattr__(name: str):
    if name == "HUNK_SECURITY_TRIGGER_RE":
        pat = _build_hunk_security_trigger_re()
        globals()["HUNK_SECURITY_TRIGGER_RE"] = pat
        return pat
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

# Pure-positive closed #define whitelist: exact (relpath, canonical_define_line) frozen across
# all 161 real patches (8 defines) + 2 Tier 0 .c sources (16 defines) = 24 exact definitions.
ALLOWED_EXACT_DEFINES_BY_FILE = frozenset({
    # Tier 0: net/ipv4/tcp_bbr3.c (10)
    ("net/ipv4/tcp_bbr3.c", "#define GSO_LEGACY_MAX_SIZE GSO_MAX_SIZE"),
    ("net/ipv4/tcp_bbr3.c", "#define BBR_INFLIGHT_BITS 20"),
    ("net/ipv4/tcp_bbr3.c", "#define BBR_INFLIGHT_UNBOUNDED ((1U << BBR_INFLIGHT_BITS) - 1U)"),
    ("net/ipv4/tcp_bbr3.c", "#define BBR_INFLIGHT_MAX (BBR_INFLIGHT_UNBOUNDED - 1U)"),
    ("net/ipv4/tcp_bbr3.c", "#define BBR_VERSION 3"),
    ("net/ipv4/tcp_bbr3.c", "#define bbr_param(sk,name) (bbr_ ## name)"),
    ("net/ipv4/tcp_bbr3.c", "#define BW_SCALE 24"),
    ("net/ipv4/tcp_bbr3.c", "#define BW_UNIT (1U << BW_SCALE)"),
    ("net/ipv4/tcp_bbr3.c", "#define BBR_SCALE 8"),
    ("net/ipv4/tcp_bbr3.c", "#define BBR_UNIT (1 << BBR_SCALE)"),
    # Tier 0: net/ipv4/tcp_roccet.c (6)
    ("net/ipv4/tcp_roccet.c", "#define BICTCP_BETA_SCALE 1024"),
    ("net/ipv4/tcp_roccet.c", "#define BICTCP_HZ 10"),
    ("net/ipv4/tcp_roccet.c", "#define ROCCET_ALPHA_TIMES_100 20"),
    ("net/ipv4/tcp_roccet.c", "#define ROCCET_NEXT_MIN_RTT_PROBE_MS 5000"),
    ("net/ipv4/tcp_roccet.c", "#define ROCCET_MAX_PROBE_INTERVAL_MS 10000"),
    ("net/ipv4/tcp_roccet.c", "#define ROCCET_MAX_SRRTT_CHECK_INTERVAL_MS (5 * 200)"),
    # Patches: 8 exact definitions across 161 patches
    ("net/netfilter/ipset/ip_set_hash_netportnet.c", "#define IP_SET_HASH_WITH_NET0"),
    (
        "net/netfilter/ipset/ip_set_core.c",
        "#define ip_set_dereference_nfnl(p) rcu_dereference_check(p, lockdep_nfnl_is_held(NFNL_SUBSYS_IPSET))",
    ),
    ("fs/ext4/extents.c", "#define EXT4_EX_NOFAIL 0x10000000"),
    ("include/net/tcp.h", "#define TCPCB_IN_FLIGHT_BITS 20"),
    ("include/net/tcp.h", "#define TCPCB_IN_FLIGHT_MAX ((1U << TCPCB_IN_FLIGHT_BITS) - 1U)"),
    (
        "include/net/tcp.h",
        "#define TCP_SKB_BBR_CB(__skb) ((struct tcp_skb_bbr_cb *)&((__skb)->cb[sizeof(struct tcp_skb_cb)]))",
    ),
    ("include/net/tcp.h", "#define TCP_CONG_FAST_ACK_MODE 0x8"),
    ("include/net/tcp.h", "#define TCP_CONG_HAS_EXT_OPS 0x10"),
})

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

# Exhaustive Linux 4.19.294 full-tree (45,388 .c/.h) pure-uppercase conditional EXPORT_SYMBOL*
# guard macros (41 direct across 130 sites + 49 transitive header dependency macros = 90 total).
FORBIDDEN_UPPERCASE_EXPORT_GUARD_MACROS = frozenset((
    "ARCH_HAS_DMA_GET_REQUIRED_MASK ARCH_HAS_OWN_IRQ_REGS "
    "ARCH_IMPLEMENTS_FLUSH_DCACHE_PAGE ARCNET_DEBUG_MAX BITS_PER_LONG "
    "BOOTLOADER DCACHE_WAY_SIZE DEBUG DEBUG_QMGR D_SKB "
    "ENABLE_DEBUGGER FSM_DEBUG_HISTORY HASHED_PAGE_VIRTUAL "
    "HAS_8BIT_TABLES INLINE_COPY_FROM_USER INLINE_COPY_TO_USER "
    "MAX_NUMNODES MULTI_CACHE MULTI_CPU MULTI_ISA MULTI_TLB "
    "MULTI_USER NEEDS_TXX9_IOSWABW NEEDS_TXX9_SWIZZLE_ADDR_B "
    "NEED_DAC1064 NFS_DEBUG NODE_NOT_IN_PAGE_FLAGS "
    "OPL3_SUPPORT_SYNTH ORINOCO_DEBUG PAGE_SIZE PCI_IOBASE "
    "RAID6_USE_EMPTY_ZERO_PAGE SNDRV_PCM_INFO_MMAP_IOMEM STATIC "
    "USE_V8_CRYPTO_EXTENSIONS VT_SINGLE_DRIVER WANT_WARN_ON_SLOWPATH "
    "WILC_DEBUGFS XCHAL_DCACHE_IS_WRITEBACK XCHAL_HAVE_PTP_MMU "
    "XCHAL_HAVE_SPANNING_WAY "
    "ASM_CONST ASM_GLUE_CACHE_H ASM_GLUE_PROC_H BITS_PER_BYTE "
    "BTRFS_CTREE_H COLDFIRE CPU_NAME DECOMPR_MM_H IXP4XX_QMGR_H "
    "KERNEL_H KERN_DEBUG KERN_SOH KVM_UTIL_INTERNAL_H K_DEBUG "
    "MATROXFB_DEBUG MAX_NR_ZONES MAX_PHYSMEM_BITS NCR_700_DEBUG "
    "NODES_SHIFT NODES_WIDTH NR_PAGEFLAGS PAGE_FLAGS_LAYOUT_H "
    "PAGE_OFFSET PAGE_SHIFT PCI_IO_END PCI_IO_PA PCI_IO_SIZE "
    "PCI_IO_START PCI_IO_VIRT_BASE PKUNITY_PCILIO_BASE "
    "PKUNITY_PCI_BASE QL_DEBUG RT2X00_H S5P_MFC_DEBUG_H_ "
    "SECTIONS_SHIFT SECTIONS_WIDTH SECTION_SIZE_BITS "
    "SNDRV_PCM_INFO_MMAP SZ_16M SZ_2M UL VMEMMAP_SIZE "
    "VMEMMAP_START WANT_PAGE_VIRTUAL XCHAL_DCACHE_SIZE "
    "XCHAL_DCACHE_WAYS XTENSA_HAL_NON_PRIVILEGED_ONLY "
    "ZONES_SHIFT ZONES_WIDTH"
).split())

FORBIDDEN_UPPERCASE_DEFINE_PREFIXES = (
    "CONFIG_", "KBUILD_", "MODULE", "EXPORT_",
    "KSYMTAB", "KSTRTAB", "KCRCTAB", "LINUX_",
    "ARCH_", "HAVE_", "BITS_PER_", "INLINE_COPY_",
    "PER_CPU_",
)

FORBIDDEN_UPPERCASE_DEFINE_EXACT = (
    frozenset({
        "THIS_MODULE", "IS_ENABLED", "IS_BUILTIN", "IS_MODULE",
        "IS_REACHABLE", "DISABLE_EXPORTS", "CRC_SYMBOL",
        "BCM_DATADUMP_SUPPORTED", "BCM_TCP_V4_TASK",
        "CC_CONFIG_FKB_AUDIT", "CREATE_TRACE_POINTS",
        "PER_CPU_BASE_SECTION", "PER_CPU_ALIGNED_SECTION",
        "PER_CPU_SHARED_ALIGNED_SECTION", "PER_CPU_FIRST_SECTION",
        "PER_CPU_ATTRIBUTES", "PER_CPU_DEF_ATTRIBUTES",
    })
    | FORBIDDEN_UPPERCASE_EXPORT_SYMBOLS
    | FORBIDDEN_UPPERCASE_EXPORT_GUARD_MACROS
    | FORBIDDEN_HEADER_PASTE_MACROS
    | FORBIDDEN_SECTION_WRAPPER_MACROS
    | FORBIDDEN_ASM_EXPORT_WRAPPER_MACROS
    | FORBIDDEN_STRINGIFY_MACROS
)

# Pure-positive closed #include <...> whitelist across all 161 real patches,
# 2 Tier 0 .c sources, and verified benign synthetic test headers (14 headers total).
ALLOWED_INCLUDE_HEADERS = frozenset({
    "asm/byteorder.h",
    "linux/inet.h",
    "linux/inet_diag.h",
    "linux/jiffies.h",
    "linux/math64.h",
    "linux/mm.h",
    "linux/module.h",
    "linux/moduleparam.h",
    "linux/printk.h",
    "linux/random.h",
    "linux/tcp.h",
    "linux/time.h",
    "net/inet_ecn.h",
    "net/tcp.h",
})

# Strict asm/* header allowlist (all other asm/*.h and */asm/*.h headers forbidden).
ALLOWED_ASM_INCLUDE_HEADERS = frozenset({
    "asm/byteorder.h",
})

# Exhaustive Linux 4.19.294 direct-export .h (3/19,136) + high-risk asm/kbuild/elfnote/syscall .h.
FORBIDDEN_INCLUDE_HEADER_BASENAMES = frozenset({
    "mcsafe_test.h", "tree_exp.h", "tree_plugin.h",
    "kbuild.h", "arm-smccc.h", "elfnote.h", "syscalls.h",
    "cp15.h", "cputype.h", "opcodes.h", "opcodes-virt.h",
    "opcodes-sec.h", "tls.h", "unified.h",
})
FORBIDDEN_INCLUDE_HEADERS = frozenset({
    "arch/x86/include/asm/mcsafe_test.h", "asm/mcsafe_test.h", "mcsafe_test.h",
    "kernel/rcu/tree_exp.h", "tree_exp.h",
    "kernel/rcu/tree_plugin.h", "tree_plugin.h",
    "linux/kbuild.h", "linux/arm-smccc.h", "linux/elfnote.h", "linux/syscalls.h",
    "asm/cp15.h", "asm/cputype.h", "asm/opcodes.h", "asm/opcodes-virt.h",
    "asm/opcodes-sec.h", "asm/tls.h", "asm/unified.h",
    "arch/arm/include/asm/cp15.h", "arch/arm/include/asm/cputype.h",
    "arch/arm/include/asm/opcodes.h", "arch/arm/include/asm/opcodes-virt.h",
    "arch/arm/include/asm/opcodes-sec.h", "arch/arm/include/asm/tls.h",
    "arch/arm/include/asm/unified.h",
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


def is_kconfig_file(relpath: str) -> bool:
    """Return True if relpath targets a Kconfig definition file."""
    base_low = relpath.rsplit("/", 1)[-1].lower()
    return base_low == "kconfig" or base_low.startswith(("kconfig.", "kconfig-", "kconfig_"))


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
    """Normalize '??/' -> '\\' and perform strict ISO C99 Phase-2 single-pass line splicing."""
    if "\\" not in text and "??/" not in text:
        return text
    cur = text.replace("??/", "\\") if "??/" in text else text
    if "\\" not in cur:
        return cur
    return _get_re("C_BACKSLASH_CONT").sub("", cur)


def splice_c_continuations(text: str) -> str:
    """Normalize C trigraphs ('??/' -> '\\', '??=' -> '#'), perform strict Phase-2 single-pass splicing, and normalize '%:'/'%:%:'."""
    if "\\" not in text and "??" not in text and "%:" not in text:
        return text
    cur = _get_re("C_TRIGRAPH_SUB").sub(_trigraph_sub_cb, text) if "??" in text else text
    if "\\" in cur:
        cur = _get_re("C_BACKSLASH_CONT").sub("", cur)
    if "%:" in cur:
        cur = _get_re("C_DIGRAPH_HASH_SUB").sub(_digraph_hash_sub_cb, cur)
    return cur


def _has_line_comment_trailing_bs(raw_text: str) -> Optional[str]:
    """Reject any real '//' single-line comment ending with '\\[ \\t]*$' after '??/' -> '\\'."""
    if ("\\" not in raw_text and "??/" not in raw_text) or "/" not in raw_text:
        return None
    norm = raw_text.replace("??/", "\\") if "??/" in raw_text else raw_text
    if "\\" not in norm:
        return None
    has_split_slash = "/\\" in norm
    has_cand_line = False
    if "//" in norm:
        pos = 0
        while True:
            idx = norm.find("//", pos)
            if idx < 0:
                break
            le = norm.find("\n", idx)
            seg = norm[idx:] if le < 0 else norm[idx:le]
            if "\\" in seg and seg.rstrip(" \t").endswith("\\"):
                has_cand_line = True
                break
            if le < 0:
                break
            pos = le + 1
    if not has_cand_line and not has_split_slash:
        return None
    if has_cand_line:
        for m in C_COMMENT_LEX_RE.finditer(norm):
            tok = m.group(0)
            if tok.startswith("//") and tok.rstrip(" \t").endswith("\\"):
                return f"line-comment-continuation:{tok.strip()[:60]}"
    if has_split_slash:
        bs_spl = _get_re("C_BACKSLASH_CONT").sub("", norm)
        if bs_spl != norm and "//" in bs_spl and "\\" in bs_spl:
            for m in C_COMMENT_LEX_RE.finditer(bs_spl):
                tok = m.group(0)
                if tok.startswith("//") and tok.rstrip(" \t").endswith("\\"):
                    return f"line-comment-continuation:{tok.strip()[:60]}"
    return None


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


def _is_closed_c_quote(tok: str, qch: str) -> bool:
    """Return True iff C string/char token tok is closed by an unescaped qch."""
    n = len(tok)
    if n < 2 or tok[-1] != qch:
        return False
    if tok[-2] != "\\":
        return True
    bs = 0
    i = n - 2
    while i > 0 and tok[i] == "\\":
        bs += 1
        i -= 1
    return (bs & 1) == 0


def _lex_c_views_with_state(
    spl: str,
) -> Tuple[str, str, str, Tuple[int, int, int, int]]:
    """Single C-lexer pass returning (comments_deleted, phase3_comments_to_space, code_only, cmt_quote_state)."""
    if "/*" not in spl and "//" not in spl and '"' not in spl and "'" not in spl:
        s_close = spl.count("*/") if "*/" in spl else 0
        return (spl, spl, spl, (0, s_close, 0, 0))
    parts = C_COMMENT_LEX_RE.split(spl)
    del_parts: List[str] = []
    pp_parts: List[str] = []
    code_parts: List[str] = []
    u_open = 0
    s_close = 0
    u_dq = 0
    u_sq = 0
    for idx, part in enumerate(parts):
        if idx & 1:
            ch0 = part[0]
            if ch0 == '"':
                if not _is_closed_c_quote(part, '"'):
                    u_dq += 1
                del_parts.append(part)
                pp_parts.append(part)
                code_parts.append('""')
            elif ch0 == "'":
                if not _is_closed_c_quote(part, "'"):
                    u_sq += 1
                del_parts.append(part)
                pp_parts.append(part)
                code_parts.append("''")
            else:
                if ch0 == "/" and len(part) >= 2 and part[1] == "*":
                    if len(part) < 4 or not part.endswith("*/"):
                        u_open += 1
                pp_parts.append(" ")
                code_parts.append(" ")
        else:
            if "*/" in part:
                s_close += part.count("*/")
            del_parts.append(part)
            pp_parts.append(part)
            code_parts.append(part)
    return (
        "".join(del_parts),
        "".join(pp_parts),
        "".join(code_parts),
        (u_open, s_close, u_dq, u_sq),
    )


def _lex_c_views(spl: str) -> Tuple[str, str, str]:
    """Single C-lexer pass returning (comments_deleted, phase3_comments_to_space, code_only)."""
    d_v, p_v, c_v, _ = _lex_c_views_with_state(spl)
    return (d_v, p_v, c_v)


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


def _decode_gas_oct_hex_cb(m: re.Match) -> str:
    g_hex = m.group(1)
    if g_hex is not None:
        return chr(int(g_hex, 16))
    g_oct = m.group(2)
    if g_oct is not None:
        return chr(int(g_oct, 8) & 0xFF)
    g_simp = m.group(3)
    return _SIMPLE_C_ESCAPES[g_simp]


def _decode_strlit_rounds(raw_tok: str, max_extra_rounds: int = 3) -> Tuple[str, List[str]]:
    """Join adjacent C string literals and iteratively decode C/GAS octal/hex/simple escapes to fixed point."""
    single_re = _get_re("C_STRLIT_SINGLE")
    raw_parts: List[str] = []
    dec_parts: List[str] = []
    esc_re = None
    for sm in single_re.finditer(raw_tok):
        inner = sm.group(1)
        raw_parts.append(inner)
        if "\\" in inner:
            if esc_re is None:
                esc_re = _get_re("C_STR_ESCAPE")
            dec_parts.append(esc_re.sub(_decode_c_escape_cb, inner))
        else:
            dec_parts.append(inner)
    raw_inner = "".join(raw_parts)
    dec1 = "".join(dec_parts)
    rounds = [dec1]
    cur = dec1
    if "\\" in cur:
        gas_esc_re = _get_re("GAS_OCT_HEX_ESCAPE")
        for _ in range(max_extra_rounds):
            if "\\" not in cur:
                break
            nxt = gas_esc_re.sub(_decode_gas_oct_hex_cb, cur)
            if nxt == cur:
                break
            rounds.append(nxt)
            cur = nxt
    return (raw_inner, rounds)


def _join_and_decode_strlit_seq(m: re.Match) -> str:
    raw_tok = m.group(0)
    if "\\" not in raw_tok and "/*" not in raw_tok and raw_tok.count('"') == 2:
        return raw_tok
    _, rounds = _decode_strlit_rounds(raw_tok, max_extra_rounds=3)
    final_s = rounds[-1]
    if "/*" in final_s:
        final_s = _get_re("STR_BLOCK_CMT").sub("", final_s)
    return '"' + final_s + '"'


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
        or "/*" in cur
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
            and "/*" not in view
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


def _find_export_hit_in_view(vname: str, view: str, view_low: Optional[str] = None) -> Optional[str]:
    low = view.lower() if view_low is None else view_low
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
        or "/*" in view
        or (view.count('"') >= 4 and _get_re("C_STRLIT_NEED").search(view) is not None)
    ):
        str_view = _extract_lines_with_sub(view, '"') if len(view) > 2048 else view
        if "\\" in str_view or "/*" in str_view or (
            str_view.count('"') >= 4 and _get_re("C_STRLIT_NEED").search(str_view) is not None
        ):
            cmt_re = None
            for m in _get_re("C_STRLIT_WORK").finditer(str_view):
                raw_inner, rounds = _decode_strlit_rounds(m.group(0), max_extra_rounds=3)
                cand_strs: List[str] = [raw_inner]
                for r_str in rounds:
                    if r_str != cand_strs[-1]:
                        cand_strs.append(r_str)
                for cs in cand_strs:
                    variants = [cs]
                    if "/*" in cs:
                        if cmt_re is None:
                            cmt_re = _get_re("STR_BLOCK_CMT")
                        variants.append(cmt_re.sub(" ", cs))
                        variants.append(cmt_re.sub("", cs))
                    for var_s in variants:
                        dlow = var_s.lower()
                        if _has_export_kw(dlow):
                            if _has_never_primitive_kw(dlow):
                                m_cnever = _get_re("NEVER_ALLOWED_RAW_EXPORT_PRIMITIVE").search(var_s)
                                if m_cnever is not None:
                                    return f"{vname}:decoded-primitive:{m_cnever.group(0)}"
                            m_coll = _get_re("FORBIDDEN_EXPORT").search(var_s)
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


def _find_banned_bare_ident(code_idents: List[str]) -> Optional[str]:
    """Return categorized diagnostic if any identifier in code_idents is in ALL_BANNED_BARE_IDENT_SET."""
    if ALL_BANNED_BARE_IDENT_SET.isdisjoint(code_idents):
        return None
    for tok in code_idents:
        if tok not in ALL_BANNED_BARE_IDENT_SET:
            continue
        if tok in BARE_INLINE_ASM_SET:
            return f"inline-asm:{tok}"
        if tok in BARE_SECTION_ATTR_SET:
            return f"custom-section:{tok}"
        if tok in FORBIDDEN_HEADER_PASTE_MACROS:
            return f"header-paste-macro:{tok}"
        if tok in FORBIDDEN_SECTION_WRAPPER_MACROS:
            return f"section-wrapper-macro:{tok}"
        if tok in FORBIDDEN_ASM_EXPORT_WRAPPER_MACROS:
            return f"asm-export-wrapper-macro:{tok}"
        if tok in FORBIDDEN_STRINGIFY_MACROS:
            return f"stringify-macro:{tok}"
        if tok in BARE_PRAGMA_SET:
            return f"pragma-op:{tok}"
    return None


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


KC_BBR_DIRECTIVE_KWS = frozenset({
    "config", "menuconfig", "select", "imply", "if", "default",
    "def_bool", "def_tristate", "bool", "tristate", "int", "hex",
    "string", "prompt", "range",
})


def _strip_valid_include_lines_for_code(code_only: str) -> str:
    """Strip syntactically valid '#include <...h>' / '#include \"\"' directive lines before bare-word code checks."""
    if "#" not in code_only or "include" not in code_only:
        return code_only
    last_inc = code_only.rfind("include")
    tail_nl = code_only.find("\n", last_inc)
    if tail_nl >= 0 and tail_nl + 1 < len(code_only):
        head = code_only[:tail_nl]
        tail = code_only[tail_nl:]
    else:
        head = code_only
        tail = ""
    out: List[str] = []
    changed = False
    for ln in head.split("\n"):
        if "#" in ln and "include" in ln:
            s = ln.lstrip(" \t")
            if s.startswith("#"):
                ah = s[1:].lstrip(" \t")
                if ah.startswith(("include ", "include\t")):
                    arg = ah[7:].strip(" \t")
                    if arg == '""' or (arg.startswith("<") and _is_valid_include_arg(arg)):
                        out.append("")
                        changed = True
                        continue
        out.append(ln)
    if not changed:
        return code_only
    return "\n".join(out) + tail


def _is_kc_bbr_directive_line(body: str) -> bool:
    st = body.lstrip(" \t")
    if not st:
        return False
    toks = st.split(None, 2)
    kw = toks[0]
    if kw in KC_BBR_DIRECTIVE_KWS:
        return True
    return len(toks) >= 2 and (
        (kw == "depends" and toks[1] == "on")
        or (kw == "visible" and toks[1] == "if")
    )


def _is_printable_ascii_tab(s: str) -> bool:
    if not s.isascii():
        return False
    return s.replace("\t", " ").isprintable() if "\t" in s else s.isprintable()


def _is_cmt_cont_line(s: str) -> bool:
    st = s.lstrip(" \t")
    return st == "*" or st.startswith(("* ", "*\t"))


def _has_exact_word_token(text: str, tok: str) -> bool:
    pos = 0
    tlen = len(tok)
    n = len(text)
    while True:
        idx = text.find(tok, pos)
        if idx < 0:
            return False
        left_ok = idx == 0 or text[idx - 1] not in IDENT_CHAR_SET
        right_ok = (idx + tlen) == n or text[idx + tlen] not in IDENT_CHAR_SET
        if left_ok and right_ok:
            return True
        pos = idx + 1


def _is_bbr_module_version_line(ln: str) -> bool:
    s = ln.strip(" \t")
    if not (s.startswith("MODULE_VERSION(") and s.endswith(");")):
        return False
    inner = s[15:-2].strip(" \t")
    if not (inner.startswith("__stringify(") and inner.endswith(")")):
        return False
    return inner[12:-1].strip(" \t") == "BBR_VERSION"


def _strip_bbr_module_version_lines(code_src: str) -> str:
    if "__stringify" not in code_src:
        return code_src
    pos = 0
    out_parts: List[str] = []
    prev = 0
    while True:
        idx = code_src.find("__stringify", pos)
        if idx < 0:
            break
        ls = code_src.rfind("\n", 0, idx) + 1
        le = code_src.find("\n", idx)
        ln = code_src[ls:] if le < 0 else code_src[ls:le]
        if _is_bbr_module_version_line(ln):
            out_parts.append(code_src[prev:ls])
            prev = len(code_src) if le < 0 else le
        if le < 0:
            break
        pos = le + 1
    if not out_parts:
        return code_src
    out_parts.append(code_src[prev:])
    return "".join(out_parts)


def _is_safe_test_define(mname: str, body_norm: str) -> bool:
    return (
        mname.startswith(SAFE_TEST_DEFINE_PREFIXES)
        and UPPER_IDENT_CHAR_SET.issuperset(mname)
        and 1 <= len(body_norm) <= 9
        and DIGIT_CHAR_SET.issuperset(body_norm)
    )


def _parse_mk_obj_mount(body: str) -> Optional[Tuple[str, str]]:
    if not body.startswith("obj-$(CONFIG_"):
        return None
    rp = body.find(")", 13)
    if rp <= 13:
        return None
    cfg_sym = body[6:rp]
    if not UPPER_IDENT_CHAR_SET.issuperset(cfg_sym):
        return None
    rest = body[rp + 1 :].lstrip(" \t")
    if not rest.startswith("+="):
        return None
    rhs = rest[2:].strip(" \t")
    if not rhs.endswith(".o") or len(rhs) <= 2:
        return None
    stem = rhs[:-2]
    if not LOWER_IDENT_CHAR_SET.issuperset(stem):
        return None
    return (cfg_sym, stem)


def _parse_kc_config_hdr(body: str) -> Optional[str]:
    if not body.startswith(("config ", "config\t")):
        return None
    sym = body[6:].strip(" \t")
    if len(sym) > 9 and sym.startswith("TCP_CONG_") and UPPER_IDENT_CHAR_SET.issuperset(sym):
        return sym
    return None


def _is_kc_type_line(body: str) -> bool:
    if not body or body[0] not in (" ", "\t"):
        return False
    st = body.lstrip(" \t")
    if st.startswith(("tristate ", "tristate\t")):
        rest = st[8:].strip(" \t")
    else:
        return False
    return (
        len(rest) >= 3
        and rest[0] == '"'
        and rest[-1] == '"'
        and KC_TYPE_TITLE_SET.issuperset(rest[1:-1])
    )


def _is_mk_comment_line(body: str) -> bool:
    """Strict allowlist ^ *#[A-Za-z0-9 _.,:/()-]*$ for Makefile comments (zero Tab, $, `, \\)."""
    if "\t" in body or "$" in body or "`" in body or "\\" in body:
        return False
    b_strip = body.lstrip(" ")
    return b_strip.startswith("#") and MK_COMMENT_CHAR_SET.issuperset(b_strip[1:])


def _find_gas_directive_in_strlits(text: str) -> Optional[str]:
    """Reject GAS directives (universal on asm-shaped literals, complete Binutils set on single-line) and GAS macro param escapes inside C string literals."""
    if '"' not in text or ("." not in text and "\\" not in text):
        return None
    scan_txt = _extract_lines_with_sub(text, '"') if len(text) > 2048 else text
    seq_re = _get_re("C_STRLIT_SEQ")
    gas_re = None
    any_dir_re = None
    gas_param_re = None
    cmt_re = None
    for m in seq_re.finditer(scan_txt):
        raw_tok = m.group(0)
        if "." not in raw_tok and "\\" not in raw_tok:
            continue
        raw_inner, rounds = _decode_strlit_rounds(raw_tok, max_extra_rounds=3)
        for r_dec in rounds:
            if "\\" in r_dec:
                if gas_param_re is None:
                    gas_param_re = _get_re("GAS_MACRO_PARAM")
                mp = gas_param_re.search(r_dec)
                if mp is not None:
                    return f"gas-directive-in-strlit:macro-param:{mp.group(0)}"
        all_views: List[str] = [raw_inner]
        for r_dec in rounds:
            if r_dec != all_views[-1]:
                all_views.append(r_dec)
        is_asm_shape = any(
            ("\n" in v or "\t" in v or ";" in v or "/*" in v) for v in all_views
        )
        for v in all_views:
            if "/*" in v:
                if cmt_re is None:
                    cmt_re = _get_re("STR_BLOCK_CMT")
                v_clean = cmt_re.sub(" ", v)
            else:
                v_clean = v
            if "." not in v_clean:
                continue
            if is_asm_shape:
                if any_dir_re is None:
                    any_dir_re = _get_re("GAS_ANY_DIRECTIVE")
                ma = any_dir_re.search(v_clean)
                if ma is not None:
                    return f"gas-directive-in-strlit:{ma.group(0).strip()[:40]}"
            else:
                if gas_re is None:
                    gas_re = _get_re("GAS_DIRECTIVE_IN_STRLIT")
                mg = gas_re.search(v_clean)
                if mg is not None:
                    return f"gas-directive-in-strlit:{mg.group(0).strip()[:40]}"
    return None


def _is_bare_strlit_line(body: str) -> Optional[str]:
    if '"' not in body:
        return None
    nc = _strip_comments_only(body).strip(" \t")
    if len(nc) < 2 or nc[0] != '"' or nc[-1] != '"':
        return None
    if _get_re("C_STRLIT_SEQ").fullmatch(nc) is None:
        return None
    return nc


def _is_asm_template_bare_strlit(nc: str) -> bool:
    return (
        '\\n"' in nc
        or '\\t"' in nc
        or "\\n\\t" in nc
        or ";\\n" in nc
        or ';"' in nc
        or "\\012" in nc
        or "\\x0a" in nc
        or "\\x0A" in nc
        or "\\011" in nc
        or "\\x09" in nc
        or ";" in nc
    )


def _hunk_edits_asm_template_ctx(ops: List[Tuple[str, str]]) -> bool:
    """Reject edits inside an inline-asm bare string-template context even when asm(...) header lies outside the hunk."""
    has_pm_content = False
    has_pm_bare_str = False
    for op, b in ops:
        if op != " ":
            st = _strip_comments_only(b).strip(" \t")
            if st:
                has_pm_content = True
                if _is_bare_strlit_line(b) is not None:
                    has_pm_bare_str = True
    if not has_pm_content:
        return False
    consec_bare = 0
    for op, b in ops:
        if op == "+":
            continue
        nc = _is_bare_strlit_line(b)
        if nc is not None:
            if _is_asm_template_bare_strlit(nc):
                return True
            consec_bare += 1
            if consec_bare >= 2 and has_pm_bare_str:
                return True
        elif b.strip(" \t"):
            consec_bare = 0
    return False


def _is_kc_default_line(body: str) -> bool:
    if not body or body[0] not in (" ", "\t"):
        return False
    st = body.lstrip(" \t")
    if not st.startswith(("default ", "default\t")):
        return False
    return st[7:].strip(" \t") in ("n", "m")


def _is_kc_depends_line(body: str) -> bool:
    if not body or body[0] not in (" ", "\t"):
        return False
    st = body.lstrip(" \t")
    if not st.startswith(("depends ", "depends\t")):
        return False
    after_dep = st[7:].lstrip(" \t")
    if not after_dep.startswith(("on ", "on\t")):
        return False
    expr = after_dep[2:].strip(" \t")
    return bool(expr) and KC_DEPENDS_CHAR_SET.issuperset(expr)


def _is_kc_help_start(body: str) -> bool:
    return bool(body) and body[0] in (" ", "\t") and body.strip(" \t") in ("help", "---help---")


def _check_pp_directives_text(
    pp_lines: str,
    is_tier0: bool,
    check_includes: bool,
    file_label: str = "",
    forbid_includes: bool = False,
) -> Optional[str]:
    """Enforce closed R10/R12 pure-positive preprocessor directive rules on Phase-3 normalized '#' lines."""
    if not pp_lines or "#" not in pp_lines:
        return None
    for full_line in pp_lines.split("\n"):
        s = full_line.lstrip(" \t")
        if not s.startswith("#"):
            continue
        after_hash = s[1:].lstrip(" \t")
        if not after_hash:
            return "pp-null-directive-forbidden"
        c0 = after_hash[0]
        if "0" <= c0 <= "9":
            return "pp-linemarker-forbidden"
        if c0 not in IDENT_CHAR_SET:
            return f"pp-invalid-directive:{full_line.strip()[:80]}"
        klen = 1
        n_ah = len(after_hash)
        while klen < n_ah and after_hash[klen] in IDENT_CHAR_SET:
            klen += 1
        kw = after_hash[:klen]
        rest = after_hash[klen:]
        if kw not in ALLOWED_PP_DIRECTIVES:
            return f"pp-directive-forbidden:{kw}:{full_line.strip()[:80]}"
        if kw == "include":
            if forbid_includes:
                return f"pp-remove-include-forbidden:{full_line.strip()[:80]}"
            if check_includes:
                inc_arg = rest.strip()
                if not _is_valid_include_arg(inc_arg):
                    return f"pp-invalid-include:{full_line.strip()[:80]}"
                hdr_raw = inc_arg[1:-1]
                hdr_low = hdr_raw.lower()
                hdr_base = hdr_low.rsplit("/", 1)[-1]
                if (
                    hdr_low in FORBIDDEN_INCLUDE_HEADERS
                    or hdr_base in FORBIDDEN_INCLUDE_HEADER_BASENAMES
                ):
                    return f"pp-forbidden-include-header:{full_line.strip()[:80]}"
                if (
                    (hdr_low.startswith("asm/") or "/asm/" in hdr_low)
                    and hdr_low not in ALLOWED_ASM_INCLUDE_HEADERS
                ):
                    return f"pp-forbidden-asm-header:{full_line.strip()[:80]}"
                if inc_arg[0] != "<" or hdr_raw not in ALLOWED_INCLUDE_HEADERS:
                    return f"pp-include-not-in-closed-whitelist:{full_line.strip()[:80]}"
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
            def_body = after_sp[mlen:]
            is_func_tight = mlen < n_as and after_sp[mlen] == "("
            is_upper_ok = mname[0] in UPPER_ALPHA_SET and all(
                ch in UPPER_IDENT_CHAR_SET for ch in mname
            )
            body_norm = " ".join(def_body.split())
            if is_func_tight:
                canon_def = f"#define {mname}{body_norm}"
            elif body_norm:
                canon_def = f"#define {mname} {body_norm}"
            else:
                canon_def = f"#define {mname}"
            if not is_upper_ok:
                if is_tier0:
                    if (
                        not is_func_tight
                        or file_label != "net/ipv4/tcp_bbr3.c"
                        or mname not in ALLOWED_EXACT_LOWERCASE_FUNC_DEFINES_TIER0
                        or (file_label, canon_def) not in ALLOWED_EXACT_DEFINES_BY_FILE
                    ):
                        return f"pp-define-non-uppercase:{mname}"
                else:
                    if (
                        not is_func_tight
                        or (file_label, mname) not in ALLOWED_EXACT_LOWERCASE_FUNC_DEFINES_PATCH
                        or (file_label, canon_def) not in ALLOWED_EXACT_DEFINES_BY_FILE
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
            if '"' in def_body:
                return f"pp-define-string-literal-forbidden:{mname}"
            if "#" in def_body and not (is_tier0 and file_label == "net/ipv4/tcp_bbr3.c" and mname == "bbr_param"):
                return f"pp-define-hash-op-forbidden:{mname}"
            if not FORBIDDEN_STRINGIFY_MACROS.isdisjoint(IDENT_SCAN_RE.findall(def_body)):
                return f"pp-define-stringify-macro-forbidden:{mname}"
            if (file_label, canon_def) not in ALLOWED_EXACT_DEFINES_BY_FILE:
                if is_func_tight or not _is_safe_test_define(mname, body_norm):
                    return f"pp-define-not-in-closed-whitelist:{mname}"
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
    stripped_pre: Optional[str] = None,
    forbid_includes: bool = False,
) -> Optional[str]:
    """Enforce closed R10/R12 C lexical, continuation, paste-macro, inline asm, ELF section, GAS strlit, #include, and pure-positive PP guards."""
    # 0. Defense-in-depth: reject any '//' line comment ending with trailing backslash continuation
    lc_hit = _has_line_comment_trailing_bs(raw_text)
    if lc_hit is not None:
        return lc_hit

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
    #    full-tree section/asm/export wrappers, _Pragma/__pragma, and pure-ASCII/no-$/no-UCN code_only
    code_only_raw = (
        _strip_comments_and_str_contents(spl)
        if code_only_pre is None
        else code_only_pre
    )
    code_clean = _strip_valid_include_lines_for_code(code_only_raw)
    if not code_clean.isascii():
        return "code-non-ascii-forbidden"
    if "$" in code_clean:
        return "code-dollar-ident-forbidden"
    if "\\u" in code_clean or "\\U" in code_clean:
        return "code-ucn-escape-forbidden"
    if "##" in code_clean:
        if not is_tier0 or file_label != "net/ipv4/tcp_bbr3.c":
            return "token-paste:##"
        paste_lines = _extract_lines_with_sub(code_clean, "##")
        for ln in paste_lines.split("\n"):
            if "##" in ln and " ".join(ln.split()) != "#define bbr_param(sk,name) (bbr_ ## name)":
                return f"token-paste:{ln.strip()[:80]}"
    code_low = code_clean.lower()
    if "paste" in code_low or "concat" in code_low or "glue" in code_low:
        m_hp = _get_re("HEADER_PASTE_FAMILY").search(code_clean)
        if m_hp is not None:
            return f"header-paste-macro:{m_hp.group(0)}"
    code_ident_src = code_clean
    if is_tier0 and file_label == "net/ipv4/tcp_bbr3.c" and "__stringify" in code_ident_src:
        code_ident_src = _strip_bbr_module_version_lines(code_ident_src)
    code_idents = IDENT_SCAN_RE.findall(code_ident_src)
    bare_hit = _find_banned_bare_ident(code_idents)
    if bare_hit is not None:
        return bare_hit

    # 2b. Ban GAS assembler directives / macro concat '\()' inside decoded/merged C string literals
    if check_includes and '"' in spl and ("." in spl or "\\" in spl):
        gas_src = _strip_comments_only(spl) if stripped_pre is None else stripped_pre
        gas_hit = _find_gas_directive_in_strlits(gas_src)
        if gas_hit is not None:
            return gas_hit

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
            forbid_includes=forbid_includes,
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
    spl_cmt_state: Optional[Tuple[int, int, int, int]] = None,
    src_low: Optional[str] = None,
    stripped_low: Optional[str] = None,
) -> Optional[str]:
    """Check Tier 0 C source for forbidden digraph/trigraph/dangling-cont/paste/asm/section/pp tokens."""
    if "\r" in src_text:
        return "cr-forbidden-in-tier0"
    if "%:%:" in src_text:
        return "digraph:%:%:"
    if "??" in src_text:
        m_tri = _get_re("C_TRIGRAPH").search(src_text)
        if m_tri is not None:
            return f"trigraph:{m_tri.group(0)}"
    spl = splice_c_continuations(src_text) if spliced is None else spliced
    if spl_cmt_state is not None:
        if spl_cmt_state != (0, 0, 0, 0):
            return f"unbalanced-comment-or-quote-spliced:{spl_cmt_state}"
        if spl is not src_text:
            raw_cmt = _scan_comment_string_state(src_text)
            if raw_cmt != (0, 0, 0, 0):
                return f"unbalanced-comment-or-quote-raw:{raw_cmt}"
    else:
        raw_cmt = _scan_comment_string_state(src_text)
        if raw_cmt != (0, 0, 0, 0):
            return f"unbalanced-comment-or-quote-raw:{raw_cmt}"
        if spl is not src_text:
            spl_cmt = _scan_comment_string_state(spl)
            if spl_cmt != (0, 0, 0, 0):
                return f"unbalanced-comment-or-quote-spliced:{spl_cmt}"
    trimmed = src_text[:-1] if src_text.endswith("\n") else src_text
    if (trimmed.endswith("\\") or "??/" in trimmed[-16:]) and _ends_with_dangling_cont(trimmed):
        return "dangling-eof-continuation"
    low_src = src_text.lower() if src_low is None else src_low
    if "symbol" in low_src:
        m_orph = _get_re("ORPHAN_SYM").search(src_text)
        if m_orph is not None:
            return f"orphan-symbol:{m_orph.group(0).strip()}"
    lex_hit = _check_c_lexical_pp_guards(
        src_text,
        is_tier0=True,
        check_includes=True,
        spliced=spl,
        pp_text_pre=pp_text,
        code_only_pre=code_only,
        file_label=file_label,
        stripped_pre=stripped,
    )
    if lex_hit is not None:
        return lex_hit
    if stripped is not None and stripped is not spl and "#" in stripped:
        low_str = stripped.lower() if stripped_low is None else stripped_low
        if (
            "export" in low_str
            or "symbol" in low_str
            or _has_never_primitive_kw(low_str)
        ):
            m_ppdef = _get_re("PP_DEFINE_UNDEF_EXP").search(stripped)
            if m_ppdef is not None:
                return f"pp-export-macro:{m_ppdef.group(0).strip()}"
    return None


def _scan_comment_string_state_ext(text: str) -> Tuple[int, int, int, int, int]:
    """Return (unclosed_open, stray_close, unclosed_dquote, unclosed_squote, unclosed_open_tail_lines)."""
    if "/*" not in text and "*/" not in text and '"' not in text and "'" not in text:
        return (0, 0, 0, 0, 0)
    unclosed_open = 0
    stray_close = 0
    unclosed_dquote = 0
    unclosed_squote = 0
    unclosed_tail_lines = 0
    parts = C_COMMENT_LEX_RE.split(text)
    for idx, part in enumerate(parts):
        if idx & 1:
            ch0 = part[0]
            if ch0 == '"':
                if not _is_closed_c_quote(part, '"'):
                    unclosed_dquote += 1
            elif ch0 == "'":
                if not _is_closed_c_quote(part, "'"):
                    unclosed_squote += 1
            elif ch0 == "/" and len(part) >= 2 and part[1] == "*":
                if len(part) < 4 or not part.endswith("*/"):
                    unclosed_open += 1
                    unclosed_tail_lines = part.count("\n") + 1
        elif "*/" in part:
            stray_close += part.count("*/")
    return (unclosed_open, stray_close, unclosed_dquote, unclosed_squote, unclosed_tail_lines)


def _scan_comment_string_state(text: str) -> Tuple[int, int, int, int]:
    """Return (unclosed_block_comment_count, stray_comment_close_count, unclosed_dquote_count, unclosed_squote_count)."""
    u_open, s_close, u_dq, u_sq, _ = _scan_comment_string_state_ext(text)
    return (u_open, s_close, u_dq, u_sq)


def _wrap_hunk_boundary_comments(
    ops: List[Tuple[str, str]],
    old_text: str,
    new_text: str,
) -> Tuple[str, str]:
    """Model genuine pre-existing enclosing kernel block comments using unmodified context lines only."""
    if not ops or "*" not in ops[0][1]:
        return (old_text, new_text)
    if ops[0][0] != " " or not _is_cmt_cont_line(ops[0][1]) or "/*" in ops[0][1] or "*/" in ops[0][1]:
        return (old_text, new_text)
    ctx_lines = [b for o, b in ops if o == " "]
    if ctx_lines and all(
        _is_cmt_cont_line(b) and "/*" not in b and "*/" not in b
        for b in ctx_lines
    ):
        if all(
            "/*" not in b
            and "*/" not in b
            and (_is_cmt_cont_line(b) or not b.strip())
            for o, b in ops
            if o != " "
        ):
            return ("/*\n" + old_text + "\n*/", "/*\n" + new_text + "\n*/")
    close_op_idx = -1
    for i, (o, b) in enumerate(ops):
        if "/*" in b:
            break
        if "*/" in b:
            if o == " ":
                close_op_idx = i
            break
        if not _is_cmt_cont_line(b) and b.strip():
            break
    if close_op_idx > 0:
        return ("/*\n" + old_text, "/*\n" + new_text)
    return (old_text, new_text)


def _check_hunk_comment_quote_balance(
    ops: List[Tuple[str, str]],
    old_text: str,
    new_text: str,
    pid: str,
    file_label: str,
    errors: List[str],
    check_spliced: bool,
) -> None:
    """Enforce zero unclosed quotes and balanced/boundary-preserving block comments across a C/H hunk."""
    old_w, new_w = _wrap_hunk_boundary_comments(ops, old_text, new_text)
    o_raw = _scan_comment_string_state_ext(old_w)
    n_raw = _scan_comment_string_state_ext(new_w)
    last_pm_idx = -1
    for idx_o, (op_o, _) in enumerate(ops):
        if op_o != " ":
            last_pm_idx = idx_o
    trail_ctx_len = (len(ops) - 1 - last_pm_idx) if last_pm_idx >= 0 else len(ops)
    if (
        o_raw != n_raw
        or o_raw[2] != 0
        or o_raw[3] != 0
        or n_raw[2] != 0
        or n_raw[3] != 0
        or (n_raw[0] != 0 and n_raw[4] > trail_ctx_len)
    ):
        errors.append(
            f"{pid} ({file_label}): unbalanced C block-comment or quote state across hunk "
            f"(old={o_raw[:4]}, new={n_raw[:4]})"
        )
        return
    if check_spliced:
        old_spl = splice_c_continuations(old_w)
        new_spl = splice_c_continuations(new_w)
        if old_spl is not old_w or new_spl is not new_w:
            o_spl = _scan_comment_string_state_ext(old_spl)
            n_spl = _scan_comment_string_state_ext(new_spl)
            if (
                o_spl != n_spl
                or o_spl[2] != 0
                or o_spl[3] != 0
                or n_spl[2] != 0
                or n_spl[3] != 0
                or (n_spl[0] != 0 and n_spl[4] > trail_ctx_len)
            ):
                errors.append(
                    f"{pid} ({file_label}): unbalanced C block-comment or quote state after "
                    f"continuation splice (old={o_spl[:4]}, new={n_spl[:4]})"
                )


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


def _is_pp_include_line(ln: str) -> bool:
    if "#" not in ln:
        return False
    s = ln.lstrip(" \t")
    if not s.startswith("#"):
        return False
    ah = s[1:].lstrip(" \t")
    for kw in ("include", "include_next", "import"):
        if ah.startswith(kw):
            klen = len(kw)
            if len(ah) == klen or ah[klen] not in IDENT_CHAR_SET:
                return True
    return False


def _canon_pp_include_line(ln: str) -> str:
    s = ln.lstrip(" \t")
    if s.startswith("#"):
        s = s[1:].lstrip(" \t")
    return " ".join(s.split())


def _is_allowed_added_canon_include(canon_inc: str) -> bool:
    if not canon_inc.startswith(("include ", "include<")):
        return False
    arg = canon_inc[7:].strip(" \t")
    if not arg.startswith("<") or not _is_valid_include_arg(arg):
        return False
    return arg[1:-1] in ALLOWED_INCLUDE_HEADERS


def _strip_comments_keep_newlines(text: str) -> str:
    """Strip C comments while preserving exact line indices and string/char literals."""
    if "/*" not in text and "//" not in text:
        return text
    parts = C_COMMENT_LEX_RE.split(text)
    out: List[str] = []
    for idx, part in enumerate(parts):
        if idx & 1:
            ch0 = part[0]
            if ch0 == '"' or ch0 == "'":
                out.append(part)
            elif "\n" in part:
                out.append("\n" * part.count("\n"))
            else:
                out.append(" ")
        else:
            out.append(part)
    return "".join(out)


def _extract_asm_statements(
    src_text: str,
) -> Tuple[Tuple[str, int, Tuple[Tuple[Tuple[str, str], ...], ...], int, Tuple[Tuple[Tuple[str, str], ...], ...]], ...]:
    """Extract normalized balanced-paren inline asm(...) statements bound to their enclosing preprocessor conditional stacks."""
    if "asm" not in src_text:
        return ()
    norm_lines = _norm_lines_preserve_count(split_lf_lines(src_text))
    nc = "\n".join(norm_lines)
    if "asm" not in nc:
        return ()
    pp_cond_re = _get_re("PP_COND")
    pp_stack: List[Tuple[Tuple[str, str], ...]] = []
    unmatched_endif = 0
    line_stacks: List[Tuple[int, Tuple[Tuple[Tuple[str, str], ...], ...]]] = []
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
        line_stacks.append((unmatched_endif, tuple(pp_stack)))
    qual_re = _get_re("ASM_QUAL_OPEN")
    out: List[Tuple[str, int, Tuple[Tuple[Tuple[str, str], ...], ...], int, Tuple[Tuple[Tuple[str, str], ...], ...]]] = []
    n = len(nc)
    i = 0
    line_idx = 0
    n_lines = len(line_stacks)
    while i < n:
        ch = nc[i]
        if ch == "\n":
            line_idx += 1
            i += 1
            continue
        if ch == '"' or ch == "'":
            q = ch
            i += 1
            while i < n:
                c = nc[i]
                if c == "\\":
                    if i + 1 < n and nc[i + 1] == "\n":
                        line_idx += 1
                    i += 2
                elif c == "\n":
                    line_idx += 1
                    i += 1
                    break
                elif c == q:
                    i += 1
                    break
                else:
                    i += 1
            continue
        if ch in IDENT_CHAR_SET and not ("0" <= ch <= "9"):
            j = i + 1
            while j < n and nc[j] in IDENT_CHAR_SET:
                j += 1
            tok = nc[i:j]
            if tok in BARE_INLINE_ASM_SET:
                qm = qual_re.match(nc[j:])
                if qm is not None:
                    s_uend, s_stk = line_stacks[line_idx] if line_idx < n_lines else (unmatched_endif, ())
                    span_q = nc[j : j + qm.end()]
                    line_idx += span_q.count("\n")
                    k = j + qm.end()
                    depth = 1
                    while k < n and depth > 0:
                        c2 = nc[k]
                        if c2 == "\n":
                            line_idx += 1
                            k += 1
                            continue
                        if c2 == '"' or c2 == "'":
                            q2 = c2
                            k += 1
                            while k < n:
                                c3 = nc[k]
                                if c3 == "\\":
                                    if k + 1 < n and nc[k + 1] == "\n":
                                        line_idx += 1
                                    k += 2
                                elif c3 == "\n":
                                    line_idx += 1
                                    k += 1
                                    break
                                elif c3 == q2:
                                    k += 1
                                    break
                                else:
                                    k += 1
                            continue
                        if c2 == "(":
                            depth += 1
                        elif c2 == ")":
                            depth -= 1
                        k += 1
                    e_uend, e_stk = line_stacks[line_idx] if line_idx < n_lines else (unmatched_endif, ())
                    out.append((nc[i:k], s_uend, s_stk, e_uend, e_stk))
                    i = k
                    continue
            i = j
            continue
        i += 1
    return tuple(out)


def _line_indices_inside_asm(lines: List[str]) -> Set[int]:
    """Return 0-based line indices covered by any inline asm(...) span (including unclosed spans)."""
    joined = "\n".join(lines)
    if "asm" not in joined:
        return set()
    nc = _strip_comments_keep_newlines(joined)
    if "asm" not in nc:
        return set()
    qual_re = _get_re("ASM_QUAL_OPEN")
    marked: Set[int] = set()
    n = len(nc)
    i = 0
    line_idx = 0
    while i < n:
        ch = nc[i]
        if ch == "\n":
            line_idx += 1
            i += 1
            continue
        if ch == '"' or ch == "'":
            q = ch
            i += 1
            while i < n:
                c = nc[i]
                if c == "\\":
                    if i + 1 < n and nc[i + 1] == "\n":
                        line_idx += 1
                    i += 2
                elif c == "\n":
                    line_idx += 1
                    i += 1
                    break
                elif c == q:
                    i += 1
                    break
                else:
                    i += 1
            continue
        if ch in IDENT_CHAR_SET and not ("0" <= ch <= "9"):
            j = i + 1
            while j < n and nc[j] in IDENT_CHAR_SET:
                j += 1
            tok = nc[i:j]
            if tok in BARE_INLINE_ASM_SET:
                qm = qual_re.match(nc[j:])
                if qm is not None:
                    marked.add(line_idx)
                    # Advance through qualifier & opening '(' counting newlines
                    span_q = nc[j : j + qm.end()]
                    for _ in range(span_q.count("\n")):
                        line_idx += 1
                        marked.add(line_idx)
                    k = j + qm.end()
                    depth = 1
                    while k < n and depth > 0:
                        c2 = nc[k]
                        if c2 == "\n":
                            line_idx += 1
                            marked.add(line_idx)
                            k += 1
                            continue
                        if c2 == '"' or c2 == "'":
                            q2 = c2
                            k += 1
                            while k < n:
                                c3 = nc[k]
                                if c3 == "\\":
                                    if k + 1 < n and nc[k + 1] == "\n":
                                        line_idx += 1
                                        marked.add(line_idx)
                                    k += 2
                                elif c3 == "\n":
                                    line_idx += 1
                                    marked.add(line_idx)
                                    k += 1
                                    break
                                elif c3 == q2:
                                    k += 1
                                    break
                                else:
                                    k += 1
                            continue
                        if c2 == "(":
                            depth += 1
                        elif c2 == ")":
                            depth -= 1
                        k += 1
                    i = k
                    continue
            i = j
            continue
        i += 1
    return marked


def _hunk_edits_inside_asm(
    old_entries: List[Tuple[int, str, str]],
    new_entries: List[Tuple[int, str, str]],
) -> bool:
    """Return True if any '+' or '-' line in the hunk edits inside a pre-existing or unclosed asm(...) span."""
    old_marked = _line_indices_inside_asm([b for _, _, b in old_entries])
    for idx, (_, op, _) in enumerate(old_entries):
        if op == "-" and idx in old_marked:
            return True
    new_marked = _line_indices_inside_asm([b for _, _, b in new_entries])
    for idx, (_, op, _) in enumerate(new_entries):
        if op == "+" and idx in new_marked:
            return True
    return False


def _kc_col0_stmt_kw(ln: str) -> str:
    """Return real column-0 Kconfig top-level statement keyword, or '' for indented/blank/'#' comment lines."""
    if not ln or ln[0] in (" ", "\t", "#"):
        return ""
    tok = ln.split(None, 1)[0]
    return tok if tok in KC_TOPLEVEL_STMT_KW_SET else ""


def _parse_kconfig_toplevel_blocks(text: str) -> Tuple[Tuple[str, Tuple[str, ...]], ...]:
    """Split a Kconfig file into verbatim top-level blocks without splitting on '#' comments and keeping choice..endchoice compound containers intact."""
    blocks: List[Tuple[str, Tuple[str, ...]]] = []
    cur: List[str] = []
    cur_kind = ""
    choice_depth = 0

    def _flush() -> None:
        nonlocal cur, cur_kind
        if cur:
            while cur and not cur[-1].strip(" \t"):
                cur.pop()
            if cur:
                blocks.append((cur_kind or "other", tuple(cur)))
        cur = []
        cur_kind = ""

    for ln in split_lf_lines(text):
        kw = _kc_col0_stmt_kw(ln)
        if choice_depth > 0:
            cur.append(ln)
            if kw == "choice":
                choice_depth += 1
            elif kw == "endchoice":
                choice_depth -= 1
                if choice_depth == 0:
                    _flush()
            continue
        if kw == "choice":
            _flush()
            choice_depth = 1
            cur_kind = "choice"
            cur = [ln]
        elif kw == "endchoice":
            _flush()
            blocks.append(("choice_unbalanced", (ln,)))
        elif kw:
            _flush()
            cur_kind = "config" if kw in ("config", "menuconfig") else "other"
            cur = [ln]
        else:
            cur.append(ln)
    if choice_depth > 0:
        cur_kind = "choice_unbalanced"
    _flush()
    return tuple(blocks)


def _snapshot_kconfig_blocks(
    root_dir: str,
    kc_files: List[str],
) -> Dict[str, Optional[Tuple[Tuple[str, Tuple[str, ...]], ...]]]:
    root_str = os.fspath(root_dir)
    snap: Dict[str, Optional[Tuple[Tuple[str, Tuple[str, ...]], ...]]] = {}
    for rel in kc_files:
        p = os.path.join(root_str, rel)
        if os.path.isfile(p):
            with open(p, "rb") as fh:
                txt = fh.read().decode("utf-8", errors="replace")
            snap[rel] = _parse_kconfig_toplevel_blocks(txt)
        else:
            snap[rel] = None
    return snap


def _verify_kconfig_conservation(
    root_dir: str,
    kc_files: List[str],
    before_snap: Dict[str, Optional[Tuple[Tuple[str, Tuple[str, ...]], ...]]],
    tier0_kc_syms: Set[str],
) -> List[str]:
    """Verify every pre-existing choice..endchoice container and top-level Kconfig block is preserved verbatim and only allowed choice_depth==0 tier0 config blocks are added."""
    root_str = os.fspath(root_dir)
    errs: List[str] = []
    for rel in kc_files:
        p = os.path.join(root_str, rel)
        if not os.path.isfile(p):
            errs.append(f"whole-file kconfig conservation: missing post-apply target '{rel}'")
            continue
        with open(p, "rb") as fh:
            after_txt = fh.read().decode("utf-8", errors="replace")
        after_blocks = _parse_kconfig_toplevel_blocks(after_txt)
        before_blocks = before_snap.get(rel)
        if before_blocks is None:
            before_blocks = ()
        if any(kind == "choice_unbalanced" for kind, _ in after_blocks):
            errs.append(
                f"whole-file Kconfig choice-container conservation failed for '{rel}': "
                f"unbalanced choice..endchoice structure"
            )
            continue
        before_choices = [blk for kind, blk in before_blocks if kind == "choice"]
        after_choices = [blk for kind, blk in after_blocks if kind == "choice"]
        if after_choices != before_choices:
            errs.append(
                f"whole-file Kconfig choice-container conservation failed for '{rel}': "
                f"choice..endchoice block altered or injected"
            )
            continue
        bi = 0
        nb = len(before_blocks)
        extra_blocks: List[Tuple[str, Tuple[str, ...]]] = []
        for entry_blk in after_blocks:
            if bi < nb and entry_blk == before_blocks[bi]:
                bi += 1
            else:
                extra_blocks.append(entry_blk)
        if bi != nb:
            errs.append(
                f"whole-file Kconfig symbol-block conservation failed for '{rel}': "
                f"existing top-level block altered or split ({before_blocks[bi][1][0]!r})"
            )
            continue
        for kind, blk in extra_blocks:
            hdr = blk[0]
            if kind != "config":
                errs.append(
                    f"whole-file Kconfig conservation failed for '{rel}': "
                    f"unauthorized new non-config top-level block ({kind}: {hdr!r})"
                )
                continue
            kc_name = _parse_kc_config_hdr(hdr)
            if kc_name is None or ("CONFIG_" + kc_name) not in tier0_kc_syms:
                errs.append(
                    f"whole-file Kconfig conservation failed for '{rel}': "
                    f"unauthorized new top-level block {hdr!r}"
                )
    return errs


def _simulate_pp_stack(entries):
    """Track preprocessor conditional stack, context EXPORT_SYMBOL & #include guard states, and normalized '#' lines."""
    norm_lines = _norm_lines_preserve_count([b for _, _, b in entries])
    delta = 0
    stack: List[Tuple[Tuple[str, str], ...]] = []
    outer_branches: List[Tuple[int, str, str]] = []
    outer_endifs = 0
    ctx_exp_states: Dict[int, Tuple[object, ...]] = {}
    ctx_inc_states: Dict[int, Tuple[object, ...]] = {}
    plus_false_ifs: List[str] = []
    pp_norm_lines: List[str] = []
    pp_cond_re = _get_re("PP_COND")

    for (idx, op, orig), nln in zip(entries, norm_lines):
        if op == " ":
            if (
                (_has_export_kw(orig.lower()) and _get_re("FORBIDDEN_EXPORT").search(orig) is not None)
                or (_has_export_kw(nln.lower()) and _get_re("FORBIDDEN_EXPORT").search(nln) is not None)
            ):
                ctx_exp_states[idx] = (
                    delta,
                    tuple(stack),
                    tuple(outer_branches),
                    outer_endifs,
                )
            if _is_pp_include_line(orig) or _is_pp_include_line(nln):
                ctx_inc_states[idx] = (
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

    return (delta, outer_endifs, tuple(outer_branches), ctx_exp_states, ctx_inc_states, plus_false_ifs, pp_norm_lines)


def _compute_whole_file_pp_bundle(text: str):
    """Single-pass whole-file PP analyzer: export sigs, shadowed syms, #include pp-stack sigs, and dynamic local export macro conservation."""
    norm_lines = _norm_lines_preserve_count(split_lf_lines(text))
    pp_stack: List[Tuple[Tuple[str, str], ...]] = []
    unmatched_endif = 0
    sigs: List[Tuple[str, str, str, int, Tuple[Tuple[Tuple[str, str], ...], ...]]] = []
    inc_sigs: List[Tuple[str, int, Tuple[Tuple[Tuple[str, str], ...], ...]]] = []
    exported_syms: Set[str] = set()
    guard_syms: Set[str] = set()
    pp_defs_undefs: List[Tuple[str, str, str]] = []
    file_define_bodies: List[Tuple[str, str, str, int, Tuple[Tuple[Tuple[str, str], ...], ...]]] = []
    non_pp_lines: List[str] = []
    non_pp_with_stack: List[Tuple[str, int, Tuple[Tuple[Tuple[str, str], ...], ...]]] = []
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
            if _is_pp_include_line(nln):
                inc_sigs.append((_canon_pp_include_line(nln), unmatched_endif, tuple(pp_stack)))
                continue
            md = pp_def_undef_re.match(nln)
            if md is not None:
                dkw = md.group(1)
                dname = md.group(2)
                norm_def = " ".join(nln.split())
                pp_defs_undefs.append((dkw, dname, norm_def))
                if dkw == "define":
                    file_define_bodies.append((dname, nln[md.end():], norm_def, unmatched_endif, tuple(pp_stack)))
                continue
            if nln.lstrip().startswith("#"):
                continue
        non_pp_lines.append(nln)
        stk_tup = tuple(pp_stack)
        non_pp_with_stack.append((nln, unmatched_endif, stk_tup))
        if _has_export_kw(nln.lower()) and _get_re("FORBIDDEN_EXPORT").search(nln) is not None:
            norm_s = " ".join(nln.split())
            for frame in pp_stack:
                for _, cond_expr in frame:
                    if cond_expr:
                        for tok in IDENT_SCAN_RE.findall(cond_expr):
                            if tok != "defined":
                                guard_syms.add(tok)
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

    protected_syms = exported_syms | guard_syms
    shadowed = tuple(
        sorted({(kw, name, norm_ln) for kw, name, norm_ln in pp_defs_undefs if name in protected_syms})
    )

    # Dynamic intra-file multi-hop closure of file-local export / token-paste / stringify / asm / section / banned-ident macros
    local_exp_macros: Set[str] = set()
    def_ident_cache: List[Tuple[str, Set[str], str, int, Tuple[Tuple[Tuple[str, str], ...], ...]]] = []
    exp_re = _get_re("FORBIDDEN_EXPORT")
    for dname, dbody, norm_def, def_uend, def_stk in file_define_bodies:
        if exp_re.search(dname) is not None:
            continue
        body_code = _strip_comments_and_str_contents(dbody)
        body_ids = set(IDENT_SCAN_RE.findall(body_code))
        def_ident_cache.append((dname, body_ids, norm_def, def_uend, def_stk))
        if (
            (_has_export_kw(dbody.lower()) and exp_re.search(dbody) is not None)
            or "#" in body_code
            or not ALL_BANNED_BARE_IDENT_SET.isdisjoint(body_ids)
        ):
            local_exp_macros.add(dname)
    if local_exp_macros:
        for _ in range(8):
            added_local: Set[str] = set()
            for dname, body_ids, _, _, _ in def_ident_cache:
                if dname not in local_exp_macros and not local_exp_macros.isdisjoint(body_ids):
                    added_local.add(dname)
            if not added_local:
                break
            local_exp_macros |= added_local

    local_exp_defs: List[Tuple[str, str, int, Tuple[Tuple[Tuple[str, str], ...], ...]]] = []
    local_exp_calls: List[Tuple[Tuple[str, ...], str, int, Tuple[Tuple[Tuple[str, str], ...], ...]]] = []
    if local_exp_macros:
        local_exp_defs = sorted(
            {
                (dname, norm_def, def_uend, def_stk)
                for dname, _, norm_def, def_uend, def_stk in def_ident_cache
                if dname in local_exp_macros
            }
        )
        for nln, u_end, stk_tup in non_pp_with_stack:
            if not nln.strip():
                continue
            l_ids = set(IDENT_SCAN_RE.findall(_strip_comments_and_str_contents(nln)))
            hits = l_ids & local_exp_macros
            if hits:
                local_exp_calls.append((tuple(sorted(hits)), " ".join(nln.split()), u_end, stk_tup))

    return (
        tuple(sigs),
        tuple(sorted(exported_syms)),
        shadowed,
        tuple(inc_sigs),
        tuple(local_exp_defs),
        tuple(local_exp_calls),
    )


def export_pp_signatures(
    text: str,
) -> Tuple[
    Tuple[Tuple[str, str, str, int, Tuple[Tuple[Tuple[str, str], ...], ...]], ...],
    Tuple[str, ...],
    Tuple[Tuple[str, str, str], ...],
]:
    """Compute whole-file export signatures, exported symbol set S, and any #define/#undef touching S | guard_syms."""
    sigs, exported_syms, shadowed, _, _, _ = _compute_whole_file_pp_bundle(text)
    return (sigs, exported_syms, shadowed)


def _snapshot_whole_file_export_counts(
    root_dir: str,
    ch_files: List[str],
) -> Dict[str, Optional[Tuple[Tuple[int, ...], Tuple[object, ...], Tuple[object, ...]]]]:
    """Snapshot whole-file 3-view export_match_counts, pp/include/local-export-macro signatures, and asm statements."""
    root_str = os.fspath(root_dir)
    snap: Dict[str, Optional[Tuple[Tuple[int, ...], Tuple[object, ...], Tuple[object, ...]]]] = {}
    for rel in ch_files:
        p = os.path.join(root_str, rel)
        if os.path.isfile(p):
            with open(p, "rb") as fh:
                txt = fh.read().decode("utf-8", errors="replace")
            snap[rel] = (
                export_match_counts(txt),
                _compute_whole_file_pp_bundle(txt),
                _extract_asm_statements(txt),
            )
        else:
            snap[rel] = None
    return snap


def _verify_whole_file_export_conservation(
    root_dir: str,
    ch_files: List[str],
    before_snap: Dict[str, Optional[Tuple[Tuple[int, ...], Tuple[object, ...], Tuple[object, ...]]]],
) -> List[str]:
    """Verify strict whole-file before == after export count, pp-stack, asm-block, #include, and local export macro conservation."""
    root_str = os.fspath(root_dir)
    errs: List[str] = []
    zero_counts = (0,) * 15
    empty_sig_bundle: Tuple[object, ...] = ((), (), (), (), (), ())
    for rel in ch_files:
        p = os.path.join(root_str, rel)
        if not os.path.isfile(p):
            errs.append(f"whole-file conservation: missing post-apply target '{rel}'")
            continue
        with open(p, "rb") as fh:
            after_txt = fh.read().decode("utf-8", errors="replace")
        after_counts = export_match_counts(after_txt)
        after_sig_bundle = _compute_whole_file_pp_bundle(after_txt)
        after_asms = _extract_asm_statements(after_txt)
        before_entry = before_snap.get(rel)
        if before_entry is None:
            expected_counts = zero_counts
            expected_sig_bundle = empty_sig_bundle
            expected_asms: Tuple[object, ...] = ()
        else:
            expected_counts, expected_sig_bundle, expected_asms = before_entry
        if after_counts != expected_counts:
            errs.append(
                f"whole-file EXPORT_SYMBOL conservation failed for '{rel}': "
                f"before={expected_counts}, after={after_counts}"
            )
        (
            before_sigs,
            before_syms,
            before_shadowed,
            before_incs,
            before_lexp_defs,
            before_lexp_calls,
        ) = expected_sig_bundle
        (
            after_sigs,
            after_syms,
            after_shadowed,
            after_incs,
            after_lexp_defs,
            after_lexp_calls,
        ) = after_sig_bundle
        if after_sigs != before_sigs or after_syms != before_syms:
            errs.append(
                f"whole-file EXPORT_SYMBOL pp-stack signature conservation failed for '{rel}': "
                f"before_count={len(before_sigs)}, after_count={len(after_sigs)}"
            )
        after_syms_set = set(after_syms)
        exp_shadowed = [item for item in after_shadowed if item[1] in after_syms_set]
        if exp_shadowed:
            errs.append(
                f"whole-file EXPORT_SYMBOL macro shadowing forbidden for '{rel}': "
                f"shadowed={exp_shadowed}"
            )
        elif after_shadowed != before_shadowed:
            errs.append(
                f"whole-file EXPORT_SYMBOL guard macro shadowing forbidden for '{rel}': "
                f"before={list(before_shadowed)}, after={list(after_shadowed)}"
            )
        if after_asms != expected_asms:
            errs.append(
                f"whole-file inline asm statement conservation failed for '{rel}': "
                f"before_count={len(expected_asms)}, after_count={len(after_asms)}"
            )
        # Verify pre-existing #include directives & pp-stacks are preserved in order and only allowlisted <...> headers added
        bi_inc = 0
        nb_inc = len(before_incs)
        added_incs: List[str] = []
        for inc_item in after_incs:
            if bi_inc < nb_inc and inc_item == before_incs[bi_inc]:
                bi_inc += 1
            else:
                added_incs.append(inc_item[0])
        if bi_inc != nb_inc:
            errs.append(
                f"whole-file #include conservation failed for '{rel}': "
                f"pre-existing #include removed or conditional guard altered ({before_incs[bi_inc][0]!r})"
            )
        else:
            for ainc in added_incs:
                if not _is_allowed_added_canon_include(ainc):
                    errs.append(
                        f"whole-file #include conservation failed for '{rel}': "
                        f"unauthorized added include ({ainc!r})"
                    )
        # Verify dynamic file-local export generator macro definitions & call sites are 100% conserved
        if after_lexp_defs != before_lexp_defs or after_lexp_calls != before_lexp_calls:
            errs.append(
                f"whole-file local EXPORT_SYMBOL generator macro conservation failed for '{rel}': "
                f"defs=({len(before_lexp_defs)}->{len(after_lexp_defs)}), "
                f"calls=({len(before_lexp_calls)}->{len(after_lexp_calls)})"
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
_O_DIR_NOFOLLOW = (
    os.O_RDONLY
    | getattr(os, "O_DIRECTORY", 0)
    | getattr(os, "O_NOFOLLOW", 0)
)


def _read_fd_regular_all(fd: int) -> Optional[bytes]:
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


def _start_prefetch_regular_no_symlink(
    real_root: str,
    relpaths: List[str],
    root_label: str,
    verified_dirs: Set[str],
):
    """Verify unique parent dirs once via lstat/O_NOFOLLOW dir_fd; stream reads sequentially on ext4 or pipelined on VirtioFS."""
    import errno as _errno
    out = {}
    if not relpaths:
        return (out.get, lambda: None)
    root_prefix = "" if real_root == "/" else real_root
    if len(relpaths) < 5:
        for rel in relpaths:
            if rel in out:
                continue
            try:
                raw = _read_regular_no_symlink(
                    real_root, rel, root_label, verified_dirs, skip_relpath_check=True
                )
            except ValueError as exc:
                out[rel] = (None, exc)
            else:
                out[rel] = (raw, None)
        return (out.get, lambda: None)

    dir_fds = {}
    dir_errs = {}
    dir_missing = set()
    work_items = []
    seen_rel = set()

    def _read_one_raw(rel_i, dfd_i, leaf_i, leaf_abs_i):
        try:
            fd = os.open(leaf_i, _O_RDONLY_NOFOLLOW, dir_fd=dfd_i)
        except OSError as exc:
            if exc.errno == _errno.ELOOP or os.path.islink(leaf_abs_i):
                return (
                    None,
                    ValueError(
                        f"symlink component forbidden under {root_label}: '{rel_i}' -> {os.readlink(leaf_abs_i)!r}"
                    ),
                )
            return (None, None)
        try:
            raw_i = _read_fd_regular_all(fd)
        finally:
            os.close(fd)
        return (raw_i, None)

    def _close_dir_fds():
        for dfd in dir_fds.values():
            try:
                os.close(dfd)
            except OSError:
                continue
        dir_fds.clear()

    try:
        for rel in relpaths:
            if rel in seen_rel:
                continue
            seen_rel.add(rel)
            leaf_abs = f"{root_prefix}/{rel}"
            if not leaf_abs.startswith(real_root + "/") and real_root != "/":
                out[rel] = (
                    None,
                    ValueError(
                        f"path escapes {root_label}: '{rel}' resolves to {leaf_abs!r} outside {real_root!r}"
                    ),
                )
                continue
            slash_pos = rel.rfind("/")
            if slash_pos >= 0:
                dir_rel = rel[:slash_pos]
                leaf_name = rel[slash_pos + 1 :]
                dir_abs = f"{root_prefix}/{dir_rel}"
            else:
                dir_rel = ""
                leaf_name = rel
                dir_abs = real_root

            if dir_rel not in dir_fds and dir_rel not in dir_errs and dir_rel not in dir_missing:
                dir_err_cur = None
                if dir_rel and dir_rel not in verified_dirs:
                    cur = real_root
                    parts = dir_rel.split("/")
                    for idx, seg in enumerate(parts):
                        cur = f"{root_prefix}/{seg}" if idx == 0 else f"{cur}/{seg}"
                        if cur not in verified_dirs:
                            if os.path.islink(cur):
                                rel_prefix = "/".join(parts[: idx + 1])
                                dir_err_cur = ValueError(
                                    f"symlink component forbidden under {root_label}: '{rel_prefix}' -> {os.readlink(cur)!r}"
                                )
                                break
                            verified_dirs.add(cur)
                    if dir_err_cur is None:
                        verified_dirs.add(dir_rel)
                if dir_err_cur is not None:
                    dir_errs[dir_rel] = dir_err_cur
                else:
                    try:
                        dir_fds[dir_rel] = os.open(dir_abs, _O_DIR_NOFOLLOW)
                    except OSError as exc:
                        if exc.errno == _errno.ELOOP or os.path.islink(dir_abs):
                            dir_errs[dir_rel] = ValueError(
                                f"symlink component forbidden under {root_label}: '{dir_rel}' -> {os.readlink(dir_abs)!r}"
                            )
                        else:
                            dir_missing.add(dir_rel)

            if dir_rel in dir_errs:
                out[rel] = (None, dir_errs[dir_rel])
            elif dir_rel in dir_missing:
                out[rel] = (None, None)
            else:
                work_items.append((rel, dir_fds[dir_rel], leaf_name, leaf_abs))

        if not work_items:
            _close_dir_fds()
            return (out.get, lambda: None)

        import time as _time
        probe_n = 3 if len(work_items) > 12 else len(work_items)
        t_p0 = _time.perf_counter()
        for wi in range(probe_n):
            rel_i, dfd_i, leaf_i, leaf_abs_i = work_items[wi]
            out[rel_i] = _read_one_raw(rel_i, dfd_i, leaf_i, leaf_abs_i)
        rem = work_items[probe_n:]
        if not rem or (_time.perf_counter() - t_p0) < 0.00008:
            for rel_i, dfd_i, leaf_i, leaf_abs_i in rem:
                out[rel_i] = _read_one_raw(rel_i, dfd_i, leaf_i, leaf_abs_i)
            _close_dir_fds()
            return (out.get, lambda: None)

        import _thread
        n_rem = len(rem)
        n_workers = 6 if n_rem >= 6 else n_rem
        rem_res = [None] * n_rem
        done_locks = []

        def _worker(w_id, done_lk):
            try:
                for wi in range(w_id, n_rem, n_workers):
                    rel_i, dfd_i, leaf_i, leaf_abs_i = rem[wi]
                    rem_res[wi] = _read_one_raw(rel_i, dfd_i, leaf_i, leaf_abs_i)
            finally:
                done_lk.release()

        for w_id in range(n_workers):
            dlk = _thread.allocate_lock()
            dlk.acquire()
            done_locks.append(dlk)
            _thread.start_new_thread(_worker, (w_id, dlk))
        for dlk in done_locks:
            dlk.acquire()
        for wi in range(n_rem):
            out[rem[wi][0]] = rem_res[wi]
        _close_dir_fds()
        return (out.get, lambda: None)
    except Exception:
        _close_dir_fds()
        raise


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


def _find_relpath_under_root(
    root_dir: str,
    abs_raw_path: str,
    real_root: Optional[str] = None,
) -> Optional[str]:
    """Return raw POSIX suffix of abs_raw_path under root_dir without resolving symlinks below root_dir."""
    resolved_root = os.path.realpath(os.fspath(root_dir)) if real_root is None else real_root
    if not abs_raw_path.startswith("/"):
        return None
    if resolved_root != "/" and abs_raw_path.startswith(resolved_root + "/"):
        cand = abs_raw_path[len(resolved_root) + 1 :]
        if cand and "/../" not in ("/" + cand + "/") and "/./" not in ("/" + cand + "/") and "//" not in cand:
            return cand
    segs = [s for s in abs_raw_path.split("/") if s and s != "."]
    prefix = "/"
    if os.path.realpath(prefix) == resolved_root:
        return "/".join(segs)
    for idx, seg in enumerate(segs):
        prefix = "/" + seg if prefix == "/" else prefix + "/" + seg
        if os.path.realpath(prefix) == resolved_root:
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


def _has_any_hunk_substr_kw(all_low: str) -> bool:
    return (
        "export" in all_low
        or "symbol" in all_low
        or "ksymtab" in all_low
        or "kstrtab" in all_low
        or "kcrctab" in all_low
        or "crc_symbol" in all_low
        or "disable_exports" in all_low
        or "paste" in all_low
        or "concat" in all_low
        or "glue" in all_low
        or "pragma" in all_low
        or "include" in all_low
        or "define" in all_low
        or "undef" in all_low
    )


def _hunk_needs_security_check(
    all_hunk_bodies: str,
    patch_has_substr_kw: bool = True,
    patch_has_banned_ident: bool = True,
) -> Tuple[bool, Optional[str]]:
    """Fast O(1)-set pre-filter mathematically >= HUNK_SECURITY_TRIGGER_RE."""
    if (
        "#" in all_hunk_bodies
        or '"' in all_hunk_bodies
        or "'" in all_hunk_bodies
        or "\\" in all_hunk_bodies
        or "/*" in all_hunk_bodies
        or "*/" in all_hunk_bodies
        or "$" in all_hunk_bodies
        or not all_hunk_bodies.isascii()
        or "??" in all_hunk_bodies
        or "%:" in all_hunk_bodies
        or "<:" in all_hunk_bodies
        or ":>" in all_hunk_bodies
        or "<%" in all_hunk_bodies
        or "%>" in all_hunk_bodies
    ):
        return (True, None)
    if not patch_has_substr_kw and not patch_has_banned_ident:
        return (False, None)
    all_low = None
    if patch_has_substr_kw:
        all_low = all_hunk_bodies.lower()
        if _has_any_hunk_substr_kw(all_low):
            return (True, all_low)
    if patch_has_banned_ident:
        if not ALL_BANNED_BARE_IDENT_SET.isdisjoint(IDENT_SCAN_RE.findall(all_hunk_bodies)):
            return (True, all_low)
    return (False, None)


def _kc_col0_tok(s: str) -> str:
    if not s or s[0] in (" ", "\t"):
        return ""
    return s.split(None, 1)[0]


def _check_kconfig_hunk_boundaries(
    pid: str,
    file_label: str,
    ops: List[Tuple[str, str]],
    errors: List[str],
) -> None:
    """Enforce top-level block boundary & <HELP> closure invariants on every contiguous '+' run in a Kconfig hunk."""
    n_ops = len(ops)
    i = 0
    while i < n_ops:
        if ops[i][0] != "+":
            i += 1
            continue
        s = i
        while i < n_ops and ops[i][0] == "+":
            i += 1
        e = i
        plus_bodies = [ops[k][1] for k in range(s, e)]

        seen_cfg = False
        seen_type = False
        in_help = False
        saw_help = False
        seen_help_body = False
        help_hdr_ind = -1
        help_body_ind = -1
        has_non_comment_plus = False
        first_plus_is_blank = bool(plus_bodies) and not plus_bodies[0].strip(" \t")

        for body in plus_bodies:
            b_strip = body.lstrip(" \t")
            if not b_strip:
                continue
            if in_help:
                ind = _kconfig_indent(body)
                if ind == 0 or (help_body_ind < 0 and ind < help_hdr_ind) or (help_body_ind >= 0 and ind < help_body_ind):
                    if not seen_help_body:
                        errors.append(
                            f"{pid} ({file_label}): kconfig-empty-help-block-forbidden before {body.strip()[:60]!r}"
                        )
                    in_help = False
                    help_hdr_ind = -1
                    help_body_ind = -1
                else:
                    if help_body_ind < 0:
                        help_body_ind = ind
                    seen_help_body = True
                    continue

            if b_strip.startswith("#"):
                continue
            has_non_comment_plus = True
            kc_name = _parse_kc_config_hdr(body)
            if kc_name is not None:
                if seen_cfg:
                    if not seen_type:
                        errors.append(
                            f"{pid} ({file_label}): kconfig-missing-type-declaration before {body.strip()[:60]!r}"
                        )
                    if saw_help and not seen_help_body:
                        errors.append(
                            f"{pid} ({file_label}): kconfig-empty-help-block-forbidden before {body.strip()[:60]!r}"
                        )
                seen_cfg = True
                seen_type = False
                in_help = False
                saw_help = False
                seen_help_body = False
                help_hdr_ind = -1
                help_body_ind = -1
            elif seen_cfg and _is_kc_help_start(body):
                if not seen_type:
                    errors.append(
                        f"{pid} ({file_label}): kconfig-help-before-type-declaration-forbidden"
                    )
                in_help = True
                saw_help = True
                seen_help_body = False
                help_hdr_ind = _kconfig_indent(body)
                help_body_ind = -1
            elif seen_cfg and _is_kc_type_line(body):
                if saw_help:
                    errors.append(
                        f"{pid} ({file_label}): kconfig-attribute-after-help-forbidden: {body.strip()[:60]}"
                    )
                seen_type = True
            elif seen_cfg and (_is_kc_default_line(body) or _is_kc_depends_line(body)):
                if saw_help:
                    errors.append(
                        f"{pid} ({file_label}): kconfig-attribute-after-help-forbidden: {body.strip()[:60]}"
                    )

        if seen_cfg:
            if not seen_type:
                errors.append(
                    f"{pid} ({file_label}): kconfig-missing-type-declaration in added config block"
                )
            if saw_help and not seen_help_body:
                errors.append(
                    f"{pid} ({file_label}): kconfig-empty-help-block-forbidden at end of added '+' block"
                )

        if not has_non_comment_plus:
            continue

        if s > 0:
            # Never skip pre-boundary checks even when first '+' line is blank or '#' comment.
            pre_choice_depth = 0
            in_default_tcp_cong = False
            saw_choice_member_in_pre = False
            for k in range(0, s):
                if ops[k][0] != " ":
                    continue
                ctx_ln = ops[k][1]
                ctx_kw = _kc_col0_stmt_kw(ctx_ln)
                if ctx_kw == "choice":
                    pre_choice_depth += 1
                    in_default_tcp_cong = False
                    saw_choice_member_in_pre = False
                elif ctx_kw == "endchoice":
                    if pre_choice_depth > 0:
                        pre_choice_depth -= 1
                    in_default_tcp_cong = False
                    saw_choice_member_in_pre = False
                elif ctx_kw:
                    in_default_tcp_cong = ctx_ln.strip(" \t") == "config DEFAULT_TCP_CONG"
                    saw_choice_member_in_pre = False
                elif ctx_ln and ctx_ln[0] in (" ", "\t"):
                    c_st = ctx_ln.lstrip(" \t")
                    if c_st and not c_st.startswith("#"):
                        if (
                            c_st.startswith(("config ", "config\t", "menuconfig ", "menuconfig\t", "choice"))
                            or c_st.startswith(("bool ", "bool\t"))
                            or c_st.startswith(('default "', 'default\t"'))
                        ):
                            saw_choice_member_in_pre = True
            if pre_choice_depth > 0:
                errors.append(
                    f"{pid} ({file_label}): kconfig-pre-boundary-inside-open-choice-forbidden"
                )
            if in_default_tcp_cong:
                errors.append(
                    f"{pid} ({file_label}): kconfig-pre-boundary-inside-default-tcp-cong-forbidden"
                )
            if saw_choice_member_in_pre:
                errors.append(
                    f"{pid} ({file_label}): kconfig-pre-boundary-choice-or-string-default-member-forbidden"
                )
            # Penetrate ALL blank lines and '#...' comment lines backwards to inspect preceding real Kconfig line
            prev_real = None
            for k in range(s - 1, -1, -1):
                if ops[k][0] != " ":
                    continue
                cand_p = ops[k][1]
                cand_p_st = cand_p.lstrip(" \t")
                if not cand_p_st or cand_p_st.startswith("#"):
                    continue
                prev_real = cand_p
                break
            if prev_real is not None:
                p_tok = _kc_col0_tok(prev_real)
                p_st = prev_real.lstrip(" \t")
                if p_tok in ("config", "menuconfig", "choice"):
                    errors.append(
                        f"{pid} ({file_label}): kconfig-pre-boundary-after-bare-config-header-forbidden: "
                        f"{prev_real.strip()[:60]!r}"
                    )
                elif _is_kc_help_start(prev_real):
                    errors.append(
                        f"{pid} ({file_label}): kconfig-pre-boundary-after-help-header-forbidden: "
                        f"{prev_real.strip()[:60]!r}"
                    )
                elif prev_real[0] in (" ", "\t") and (
                    p_st.startswith(("config ", "config\t", "menuconfig ", "menuconfig\t", "choice"))
                    or p_st.startswith(("bool ", "bool\t"))
                    or p_st.startswith(('default "', 'default\t"'))
                ):
                    errors.append(
                        f"{pid} ({file_label}): kconfig-pre-boundary-choice-member-or-string-default-forbidden: "
                        f"{prev_real.strip()[:60]!r}"
                    )
            prev_ctx = ops[s - 1][1]
            if not first_plus_is_blank and prev_ctx.strip(" \t"):
                if _kc_col0_tok(prev_ctx) not in KC_TOPLEVEL_CLOSE_KW_SET:
                    errors.append(
                        f"{pid} ({file_label}): kconfig-pre-boundary-requires-blank-or-closed-toplevel: "
                        f"{prev_ctx.strip()[:60]!r}"
                    )

        # Post-boundary penetration: penetrate blank lines & '#...' comments; never accept '#' or 'endchoice';
        # reject any indented line and require at least 1 valid col-0 non-endchoice top-level Kconfig keyword.
        found_valid_post = False
        for k in range(e, n_ops):
            if ops[k][0] != " ":
                break
            cand = ops[k][1]
            cand_st = cand.lstrip(" \t")
            if not cand_st or cand_st.startswith("#"):
                continue
            if cand[0] in (" ", "\t"):
                errors.append(
                    f"{pid} ({file_label}): kconfig-post-boundary-indented-context-forbidden: "
                    f"{cand.strip()[:60]!r}"
                )
            elif _kc_col0_tok(cand) not in KC_TOPLEVEL_KW_SET:
                errors.append(
                    f"{pid} ({file_label}): kconfig-post-boundary-non-toplevel-context-forbidden: "
                    f"{cand.strip()[:60]!r}"
                )
            else:
                found_valid_post = True
            break
        if not found_valid_post:
            errors.append(
                f"{pid} ({file_label}): kconfig-post-boundary-missing-toplevel-keyword"
            )


def parse_diff_files_and_check_invariants(
    patch_entry: dict,
    patch_text: str,
    invariants: dict,
    _precomputed_inv: Optional[Tuple[Set[str], Dict[str, Set[str]], Dict[str, Set[str]], Set[str], List[str]]] = None,
    _tier0_kbuild_info: Optional[Tuple[Dict[str, Set[Tuple[str, str]]], Set[str]]] = None,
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
    diff_has_substr_kw = _has_any_hunk_substr_kw(diff_body.lower())
    diff_has_banned_ident = not ALL_BANNED_BARE_IDENT_SET.isdisjoint(IDENT_SCAN_RE.findall(diff_body))

    touched: List[str] = []
    if _precomputed_inv is not None:
        global_allow_headers, hdr_map_pre, kb_map_pre, forbid_files_low, forbid_m_prefixes_low, verified_targets_pre = _precomputed_inv
        patch_allow_headers = hdr_map_pre.get(pid, set())
        patch_allow_kbuild = kb_map_pre.get(pid, set())
    else:
        verified_targets_pre = set()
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
        if fb == fa and (pid, fa) in verified_targets_pre:
            fa_low = fa.lower()
            if fa_low in seen_targets_in_patch:
                errors.append(
                    f"{pid}: duplicate diff --git section targeting '{fa_low}' "
                    f"forbidden within single patch"
                )
            seen_targets_in_patch.add(fa_low)
            touched.append(fa)
            return True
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

    def check_hunk_export_streams(
        file_label: str,
        ops: Optional[List[Tuple[str, str]]],
        hunk_bodies_list: Optional[List[str]],
        is_ch: bool,
        is_mk_kb: bool = False,
        is_kc_kb: bool = False,
        hunk_raw: Optional[List[str]] = None,
    ) -> None:
        if hunk_raw is not None:
            if not hunk_raw:
                return
            if is_ch:
                if hunk_raw[0][0] != " " or hunk_raw[-1][0] != " ":
                    errors.append(
                        f"{pid} ({file_label}): zero-leading-context or zero-trailing-context "
                        f"hunk forbidden on C/H file"
                    )
            hunk_bodies_list = [ln[1:] for ln in hunk_raw]
            all_hunk_bodies = "\n".join(hunk_bodies_list)
            need_sec, all_low_cached = _hunk_needs_security_check(
                all_hunk_bodies, diff_has_substr_kw, diff_has_banned_ident
            )
            if not need_sec:
                return
            ops = None
        else:
            if not ops:
                return
            if is_ch:
                if ops[0][0] != " " or ops[-1][0] != " ":
                    errors.append(
                        f"{pid} ({file_label}): zero-leading-context or zero-trailing-context "
                        f"hunk forbidden on C/H file"
                    )
            elif is_mk_kb or is_kc_kb:
                if ops[0][0] != " " or ops[-1][0] != " ":
                    errors.append(
                        f"{pid} ({file_label}): zero-leading-context or zero-trailing-context "
                        f"hunk forbidden on Kbuild/Kconfig file"
                    )
                if is_kc_kb:
                    _check_kconfig_hunk_boundaries(pid, file_label, ops, errors)
            all_hunk_bodies = "\n".join(hunk_bodies_list)
            need_sec, all_low_cached = _hunk_needs_security_check(
                all_hunk_bodies, diff_has_substr_kw, diff_has_banned_ident
            )
            if not need_sec:
                return

        # Fast path for hunks triggered solely by comments ('/*','*/') or quotes ('"', "'")
        # with zero '#', '\\', '$', non-ASCII, '??', digraphs, or banned keywords/macros.
        all_idents_cached: Optional[List[str]] = None
        if (
            "#" not in all_hunk_bodies
            and "\\" not in all_hunk_bodies
            and "$" not in all_hunk_bodies
            and all_hunk_bodies.isascii()
            and "??" not in all_hunk_bodies
            and "%:" not in all_hunk_bodies
            and "<:" not in all_hunk_bodies
            and ":>" not in all_hunk_bodies
            and "<%" not in all_hunk_bodies
            and "%>" not in all_hunk_bodies
        ):
            if diff_has_substr_kw:
                fast_low = all_hunk_bodies.lower() if all_low_cached is None else all_low_cached
                all_low_cached = fast_low
                has_sub_kw_cur = _has_any_hunk_substr_kw(fast_low)
            else:
                has_sub_kw_cur = False
            if not has_sub_kw_cur:
                if diff_has_banned_ident:
                    all_idents_cached = IDENT_SCAN_RE.findall(all_hunk_bodies)
                    bare_disjoint = ALL_BANNED_BARE_IDENT_SET.isdisjoint(all_idents_cached)
                else:
                    bare_disjoint = True
                if bare_disjoint:
                    fast_ok = True
                    str_scan_src = all_hunk_bodies
                    if "/*" in all_hunk_bodies or "*/" in all_hunk_bodies or "//" in all_hunk_bodies:
                        str_scan_src = _strip_comments_only(all_hunk_bodies)
                        if _has_export_kw(str_scan_src.lower()):
                            fast_ok = False
                    if fast_ok and '"' in str_scan_src and (
                        "/*" in str_scan_src or str_scan_src.count('"') >= 4
                    ):
                        if _get_re("C_STRLIT_NEED").search(str_scan_src) is not None:
                            for ms in _get_re("C_STRLIT_WORK").finditer(str_scan_src):
                                if _has_export_kw(_join_and_decode_strlit_seq(ms).lower()):
                                    fast_ok = False
                                    break
                    if fast_ok and is_ch and '"' in str_scan_src:
                        if "." in str_scan_src and _find_gas_directive_in_strlits(str_scan_src) is not None:
                            fast_ok = False
                        elif ops is None:
                            for ln_q in hunk_raw:
                                if ln_q[0] != "+" and '"' in ln_q and _is_bare_strlit_line(ln_q[1:]) is not None:
                                    fast_ok = False
                                    break
                        else:
                            for op_q, b_q in ops:
                                if op_q != "+" and '"' in b_q and _is_bare_strlit_line(b_q) is not None:
                                    fast_ok = False
                                    break
                    if fast_ok:
                        if is_ch:
                            pm_lex = False
                            if ops is None:
                                for ln_c in hunk_raw:
                                    if ln_c[0] != " " and (
                                        "/*" in ln_c
                                        or "*/" in ln_c
                                        or "//" in ln_c
                                        or '"' in ln_c
                                        or "'" in ln_c
                                    ):
                                        pm_lex = True
                                        break
                            else:
                                for op_c, b_c in ops:
                                    if op_c != " " and (
                                        "/*" in b_c
                                        or "*/" in b_c
                                        or "//" in b_c
                                        or '"' in b_c
                                        or "'" in b_c
                                    ):
                                        pm_lex = True
                                        break
                            if pm_lex:
                                if ops is None:
                                    ops = [(ln[0], b) for ln, b in zip(hunk_raw, hunk_bodies_list)]
                                o_txt = "\n".join(b_c for op_c, b_c in ops if op_c != "+")
                                n_txt = "\n".join(b_c for op_c, b_c in ops if op_c != "-")
                                _check_hunk_comment_quote_balance(
                                    ops, o_txt, n_txt, pid, file_label, errors, check_spliced=False
                                )
                        return

        if ops is None:
            ops = [(ln[0], b) for ln, b in zip(hunk_raw, hunk_bodies_list)]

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
                    forbid_includes=True,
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
                _check_hunk_comment_quote_balance(
                    ops, old_text, new_text, pid, file_label, errors, check_spliced=True
                )

            if '"' in all_hunk_bodies and _hunk_edits_asm_template_ctx(ops):
                errors.append(
                    f"{pid} ({file_label}): edits inside inline asm string-template context forbidden"
                )

            if (
                "#" in all_hunk_bodies
                or "??=" in all_hunk_bodies
                or "%:" in all_hunk_bodies
                or ("%" in all_hunk_bodies and ("\\" in all_hunk_bodies or "??" in all_hunk_bodies))
            ):
                old_d, old_oe, old_ob, old_cexp, old_cinc, _, old_pp_lns = _simulate_pp_stack(old_entries)
                new_d, new_oe, new_ob, new_cexp, new_cinc, new_false, new_pp_lns = _simulate_pp_stack(new_entries)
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
                if old_cinc != new_cinc:
                    errors.append(
                        f"{pid} ({file_label}): preprocessor conditional directive alters active guard "
                        f"around context #include"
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
                            forbid_includes=True,
                        )
                        if pp_rem_hit is not None:
                            errors.append(
                                f"{pid} ({file_label}): forbidden removed preprocessor directive across hunk stream ({pp_rem_hit})"
                            )

            need_code_delta = (
                "paste" in all_low
                or "concat" in all_low
                or "glue" in all_low
                or "##" in all_hunk_bodies
                or "%:" in all_hunk_bodies
                or "??" in all_hunk_bodies
                or "$" in all_hunk_bodies
                or not all_hunk_bodies.isascii()
                or not ALL_BANNED_BARE_IDENT_SET.isdisjoint(
                    IDENT_SCAN_RE.findall(all_hunk_bodies)
                    if all_idents_cached is None
                    else all_idents_cached
                )
            )
            if need_code_delta:
                old_code = _strip_valid_include_lines_for_code(
                    _strip_comments_and_str_contents(splice_c_continuations(old_text))
                )
                new_code = _strip_valid_include_lines_for_code(
                    _strip_comments_and_str_contents(splice_c_continuations(new_text))
                )
                old_code_low = old_code.lower()
                new_code_low = new_code.lower()
                if old_code.count("##") != new_code.count("##"):
                    errors.append(
                        f"{pid} ({file_label}): token-paste '##' delta forbidden across hunk stream"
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
                old_idents = IDENT_SCAN_RE.findall(old_code)
                new_idents = IDENT_SCAN_RE.findall(new_code)
                if (
                    not ALL_BANNED_BARE_IDENT_SET.isdisjoint(old_idents)
                    or not ALL_BANNED_BARE_IDENT_SET.isdisjoint(new_idents)
                ):
                    o_asm = sum(1 for t in old_idents if t in BARE_INLINE_ASM_SET)
                    n_asm = sum(1 for t in new_idents if t in BARE_INLINE_ASM_SET)
                    if o_asm != n_asm:
                        errors.append(
                            f"{pid} ({file_label}): inline asm delta forbidden across hunk stream"
                        )
                    elif (o_asm > 0 or n_asm > 0) and _hunk_edits_inside_asm(old_entries, new_entries):
                        errors.append(
                            f"{pid} ({file_label}): edits inside existing inline asm(...) statement forbidden"
                        )
                    o_sec = sum(1 for t in old_idents if t in BARE_SECTION_ATTR_SET)
                    n_sec = sum(1 for t in new_idents if t in BARE_SECTION_ATTR_SET)
                    if o_sec != n_sec:
                        errors.append(
                            f"{pid} ({file_label}): custom ELF section/attribute delta forbidden across hunk stream"
                        )
                    o_hpe = sum(1 for t in old_idents if t in FORBIDDEN_HEADER_PASTE_MACROS)
                    n_hpe = sum(1 for t in new_idents if t in FORBIDDEN_HEADER_PASTE_MACROS)
                    if o_hpe != n_hpe:
                        errors.append(
                            f"{pid} ({file_label}): header paste macro delta forbidden across hunk stream"
                        )
                    o_wrap = sum(
                        1
                        for t in old_idents
                        if t in FORBIDDEN_SECTION_WRAPPER_MACROS or t in FORBIDDEN_ASM_EXPORT_WRAPPER_MACROS
                    )
                    n_wrap = sum(
                        1
                        for t in new_idents
                        if t in FORBIDDEN_SECTION_WRAPPER_MACROS or t in FORBIDDEN_ASM_EXPORT_WRAPPER_MACROS
                    )
                    if o_wrap != n_wrap:
                        errors.append(
                            f"{pid} ({file_label}): section/asm/export wrapper macro delta forbidden across hunk stream"
                        )
                    o_str = sum(1 for t in old_idents if t in FORBIDDEN_STRINGIFY_MACROS)
                    n_str = sum(1 for t in new_idents if t in FORBIDDEN_STRINGIFY_MACROS)
                    if o_str != n_str:
                        errors.append(
                            f"{pid} ({file_label}): stringify macro delta forbidden across hunk stream"
                        )
                    o_pr = sum(1 for t in old_idents if t in BARE_PRAGMA_SET)
                    n_pr = sum(1 for t in new_idents if t in BARE_PRAGMA_SET)
                    if o_pr != n_pr:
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
    is_cur_ch = False
    is_root_mf = False
    is_ipv4_mf = False
    is_ipv4_kc = False
    is_cur_kc = False
    is_mk_kbuild = False
    is_special_kb = False
    in_section = False
    saw_index = False
    saw_old = False
    saw_new = False
    saw_hunk = False
    rem_old = 0
    rem_new = 0
    allow_no_newline = False
    in_kconfig_help = False
    seen_kconfig_config = False
    kconfig_help_hdr_indent = -1
    kconfig_help_body_indent = -1
    hunk_ops: List[Tuple[str, str]] = []
    hunk_bodies: List[str] = []
    hunk_raw: List[str] = []

    for line in split_lf_lines(diff_body):
        if rem_old > 0 or rem_new > 0:
            ch0 = line[0] if line else ""
            if not is_special_kb:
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
                        hunk_raw.append(line)
                elif ch0 == "+":
                    if rem_new <= 0:
                        errors.append(
                            f"{pid} ({cur_fa}): added line exceeds hunk count "
                            f"(rem_old={rem_old}, rem_new={rem_new}): {line!r}"
                        )
                        allow_no_newline = False
                    else:
                        rem_new -= 1
                        allow_no_newline = True
                        hunk_raw.append(line)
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
                        hunk_raw.append(line)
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
                    check_hunk_export_streams(cur_fa, None, None, is_cur_ch, False, False, hunk_raw=hunk_raw)
                    hunk_raw = []
                    allow_no_newline = False
                    rem_old = 0
                    rem_new = 0
                    continue
                if rem_old == 0 and rem_new == 0:
                    check_hunk_export_streams(cur_fa, None, None, is_cur_ch, False, False, hunk_raw=hunk_raw)
                    hunk_raw = []
                continue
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
                    body_s = line[1:]
                    hunk_ops.append((" ", body_s))
                    hunk_bodies.append(body_s)
                if is_cur_kc:
                    in_kconfig_help = False
                    seen_kconfig_config = False
                    kconfig_help_hdr_indent = -1
                    kconfig_help_body_indent = -1
                if rem_old == 0 and rem_new == 0:
                    check_hunk_export_streams(cur_fa, hunk_ops, hunk_bodies, is_cur_ch, is_mk_kbuild, is_cur_kc)
                    hunk_ops = []
                    hunk_bodies = []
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
                    body_s = line[1:]
                    hunk_ops.append(("+", body_s))
                    hunk_bodies.append(body_s)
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
                    body_s = line[1:]
                    hunk_ops.append(("-", body_s))
                    hunk_bodies.append(body_s)
                if is_cur_kc:
                    in_kconfig_help = False
                    seen_kconfig_config = False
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
                check_hunk_export_streams(cur_fa, hunk_ops, hunk_bodies, is_cur_ch, is_mk_kbuild, is_cur_kc)
                hunk_ops = []
                hunk_bodies = []
                allow_no_newline = False
                rem_old = 0
                rem_new = 0
                in_kconfig_help = False
                seen_kconfig_config = False
                kconfig_help_hdr_indent = -1
                kconfig_help_body_indent = -1
                continue

            if is_special_kb:
                body = line[1:]
                if is_root_mf and "SUBLEVEL" in body:
                    errors.append(
                        f"{pid}: Makefile SUBLEVEL change forbidden: {line.strip()}"
                    )
                if is_ipv4_mf and "CONFIG_TCP_CONG_BBR" in body and _has_exact_word_token(body, "CONFIG_TCP_CONG_BBR"):
                    errors.append(
                        f"{pid}: must not modify existing CONFIG_TCP_CONG_BBR line: {line.strip()}"
                    )
                if is_mk_kbuild:
                    if ch0 == "-":
                        errors.append(
                            f"{pid} ({cur_fa}): kbuild-makefile-deletion-forbidden: {line.strip()[:80]}"
                        )
                    elif ch0 == "+":
                        mk_dir = cur_fa.rsplit("/", 1)[0] if "/" in cur_fa else ""
                        if _tier0_kbuild_info is not None and mk_dir not in _tier0_kbuild_info[0]:
                            errors.append(
                                f"{pid} ({cur_fa}): kbuild-makefile-dir-not-in-tier0-sources: {mk_dir!r}"
                            )
                        elif (
                            len(hunk_ops) >= 2
                            and hunk_ops[-2][0] == " "
                            and hunk_ops[-2][1].rstrip(" \t").endswith("\\")
                        ):
                            errors.append(
                                f"{pid} ({cur_fa}): kbuild-makefile-preceding-continuation-forbidden: {line.strip()[:80]}"
                            )
                        elif "\t" in body:
                            errors.append(
                                f"{pid} ({cur_fa}): kbuild-makefile-tab-forbidden: {line.strip()[:80]}"
                            )
                        elif not body.isascii() or not body.isprintable() or "`" in body or "\\" in body:
                            errors.append(
                                f"{pid} ({cur_fa}): kbuild-makefile-continuation-or-non-ascii-forbidden: {line.strip()[:80]}"
                            )
                        else:
                            b_strip = body.lstrip(" ")
                            if b_strip:
                                if b_strip.startswith("#"):
                                    if not _is_mk_comment_line(body):
                                        errors.append(
                                            f"{pid} ({cur_fa}): kbuild-makefile-comment-not-in-closed-whitelist: {line.strip()[:80]}"
                                        )
                                else:
                                    m_obj = _parse_mk_obj_mount(body)
                                    if m_obj is None:
                                        errors.append(
                                            f"{pid} ({cur_fa}): kbuild-makefile-line-not-in-closed-whitelist: {line.strip()[:80]}"
                                        )
                                    else:
                                        cfg_sym, obj_stem = m_obj
                                        if _tier0_kbuild_info is not None:
                                            allowed_pairs = _tier0_kbuild_info[0].get(mk_dir, set())
                                            if (cfg_sym, obj_stem) not in allowed_pairs:
                                                errors.append(
                                                    f"{pid} ({cur_fa}): kbuild-makefile-target-not-in-tier0-sources: "
                                                    f"({cfg_sym}, {mk_dir}/{obj_stem}.c)"
                                                )
                                        elif not cfg_sym.startswith("CONFIG_TCP_CONG_") or cfg_sym == "CONFIG_TCP_CONG_BBR":
                                            errors.append(
                                                f"{pid} ({cur_fa}): kbuild-makefile-target-not-in-closed-whitelist: {line.strip()[:80]}"
                                            )
                if is_cur_kc:
                    if ch0 == "-":
                        errors.append(
                            f"{pid} ({cur_fa}): kconfig-deletion-forbidden: {line.strip()[:80]}"
                        )
                    elif ch0 == "+":
                        kc_dir = cur_fa.rsplit("/", 1)[0] if "/" in cur_fa else ""
                        if _tier0_kbuild_info is not None and kc_dir not in _tier0_kbuild_info[0]:
                            errors.append(
                                f"{pid} ({cur_fa}): kconfig-dir-not-in-tier0-sources: {kc_dir!r}"
                            )
                        if (
                            len(hunk_ops) >= 2
                            and hunk_ops[-2][0] == " "
                            and hunk_ops[-2][1].rstrip(" \t").endswith("\\")
                        ):
                            errors.append(
                                f"{pid} ({cur_fa}): kconfig-preceding-continuation-forbidden: {line.strip()[:80]}"
                            )
                        if not body.isascii():
                            errors.append(
                                f"{pid} ({cur_fa}): kconfig-non-ascii-forbidden: {line.strip()[:80]}"
                            )
                        elif "$" in body:
                            errors.append(
                                f"{pid} ({cur_fa}): kconfig-dollar-expansion-forbidden: {line.strip()[:80]}"
                            )
                        elif "`" in body:
                            errors.append(
                                f"{pid} ({cur_fa}): kconfig-backtick-forbidden: {line.strip()[:80]}"
                            )
                        elif "\\" in body:
                            errors.append(
                                f"{pid} ({cur_fa}): kconfig-continuation-forbidden: {line.strip()[:80]}"
                            )
                        elif ":=" in body or "+=" in body or "=" in body:
                            errors.append(
                                f"{pid} ({cur_fa}): kconfig-assignment-forbidden: {line.strip()[:80]}"
                            )
                        else:
                            if in_kconfig_help and body.strip(" \t"):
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
                            b_strip = body.lstrip(" \t")
                            if b_strip:
                                if in_kconfig_help:
                                    if not _is_printable_ascii_tab(body):
                                        errors.append(
                                            f"{pid} ({cur_fa}): kconfig-help-line-invalid: {line.strip()[:80]}"
                                        )
                                elif b_strip.startswith("#"):
                                    if not _is_printable_ascii_tab(body):
                                        errors.append(
                                            f"{pid} ({cur_fa}): kconfig-comment-line-invalid: {line.strip()[:80]}"
                                        )
                                else:
                                    kc_name = _parse_kc_config_hdr(body)
                                    if kc_name is not None:
                                        seen_kconfig_config = True
                                        kc_sym = "CONFIG_" + kc_name
                                        if _tier0_kbuild_info is not None and kc_sym not in _tier0_kbuild_info[1]:
                                            errors.append(
                                                f"{pid} ({cur_fa}): kconfig-symbol-not-in-tier0-sources: {kc_sym}"
                                            )
                                    elif seen_kconfig_config and _is_kc_help_start(body):
                                        in_kconfig_help = True
                                        kconfig_help_hdr_indent = _kconfig_indent(body)
                                        kconfig_help_body_indent = -1
                                    elif not (
                                        seen_kconfig_config
                                        and (
                                            _is_kc_type_line(body)
                                            or _is_kc_default_line(body)
                                            or _is_kc_depends_line(body)
                                        )
                                    ):
                                        errors.append(
                                            f"{pid} ({cur_fa}): kconfig-line-not-in-closed-whitelist: {line.strip()[:80]}"
                                        )
                    if is_ipv4_kc and "TCP_CONG_BBR" in body and (
                        _has_exact_word_token(body, "TCP_CONG_BBR")
                        or _has_exact_word_token(body, "CONFIG_TCP_CONG_BBR")
                    ):
                        if (
                            ch0 == "-"
                            or not in_kconfig_help
                            or _is_kc_bbr_directive_line(body)
                        ):
                            errors.append(
                                f"{pid}: must not modify existing config TCP_CONG_BBR: {line.strip()}"
                            )
            if rem_old == 0 and rem_new == 0:
                check_hunk_export_streams(cur_fa, hunk_ops, hunk_bodies, is_cur_ch, is_mk_kbuild, is_cur_kc)
                hunk_ops = []
                hunk_bodies = []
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
                    hunk_bodies = []
                    hunk_raw = []
                    in_kconfig_help = False
                    seen_kconfig_config = False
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
            seen_kconfig_config = False
            kconfig_help_hdr_indent = -1
            kconfig_help_body_indent = -1
            hunk_ops = []
            hunk_bodies = []
            hunk_raw = []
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
                is_cur_ch = is_root_mf = is_ipv4_mf = is_ipv4_kc = is_cur_kc = is_mk_kbuild = is_special_kb = False
            else:
                cur_fa, cur_fb = dg_parts[0][2:], dg_parts[1]
                cur_fa_low = cur_fa.lower()
                is_cur_ch = cur_fa.endswith(".c") or cur_fa.endswith(".h")
                is_root_mf = cur_fa_low == "makefile"
                is_ipv4_mf = cur_fa_low == "net/ipv4/makefile"
                is_ipv4_kc = cur_fa_low == "net/ipv4/kconfig"
                is_cur_kc = is_kconfig_file(cur_fa)
                is_mk_kbuild = is_kbuild_file(cur_fa) and not is_cur_kc
                is_special_kb = is_root_mf or is_ipv4_mf or is_cur_kc or is_mk_kbuild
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

    if hunk_raw:
        check_hunk_export_streams(cur_fa, None, None, is_cur_ch, False, False, hunk_raw=hunk_raw)
        hunk_raw = []
    if hunk_ops:
        check_hunk_export_streams(cur_fa, hunk_ops, hunk_bodies, is_cur_ch, is_mk_kbuild, is_cur_kc)
        hunk_ops = []
        hunk_bodies = []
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
    real_kdir_s = os.path.realpath(kdir_s)
    verified_nonsymlink_dirs: Set[str] = set()
    dst_s = os.fspath(dst_dir)
    missing: List[str] = []
    check_no_symlink_escape(
        kdir_s,
        "Makefile",
        real_root=real_kdir_s,
        verified_dirs=verified_nonsymlink_dirs,
    )
    for rel in sorted(rel_paths):
        check_no_symlink_escape(
            kdir_s,
            rel,
            real_root=real_kdir_s,
            verified_dirs=verified_nonsymlink_dirs,
        )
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
    verified_nonsymlink_dirs: Set[str] = set()
    verified_kdir_dirs: Set[str] = set()

    try:
        if args.repo_root is not None:
            repo_root = os.path.realpath(args.repo_root)
            if args.manifest is None:
                check_no_symlink_escape(
                    repo_root,
                    "tools/bt10-kernel-patches.json",
                    root_label="repo_root",
                    real_root=repo_root,
                    verified_dirs=verified_nonsymlink_dirs,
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
                rel_under_repo = _find_relpath_under_root(repo_root, abs_raw_m, real_root=repo_root)
                if rel_under_repo is not None:
                    check_no_symlink_escape(
                        repo_root,
                        rel_under_repo,
                        root_label="repo_root",
                        real_root=repo_root,
                        verified_dirs=verified_nonsymlink_dirs,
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
            rel_under_repo = _find_relpath_under_root(repo_root, abs_raw_m, real_root=repo_root)
            if rel_under_repo is not None:
                check_no_symlink_escape(
                    repo_root,
                    rel_under_repo,
                    root_label="repo_root",
                    real_root=repo_root,
                    verified_dirs=verified_nonsymlink_dirs,
                )
            elif os.path.islink(m_lex):
                raise ValueError(
                    f"symlink manifest forbidden: {raw_m!r} -> {os.readlink(m_lex)!r}"
                )
            manifest_path = m_lex
        else:
            repo_root = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
            check_no_symlink_escape(
                repo_root,
                "tools/bt10-kernel-patches.json",
                root_label="repo_root",
                real_root=repo_root,
                verified_dirs=verified_nonsymlink_dirs,
            )
            manifest_path = os.path.join(repo_root, "tools", "bt10-kernel-patches.json")
    except ValueError as exc:
        print(f"ERROR: manifest symlink/escape check failed: {exc}", file=sys.stderr)
        return 1

    try:
        mfd = os.open(manifest_path, _O_RDONLY_NOFOLLOW)
    except OSError as exc:
        import errno as _errno
        if exc.errno == _errno.ELOOP or os.path.islink(manifest_path):
            print(
                f"ERROR: manifest symlink/escape check failed: symlink manifest forbidden: {manifest_path!r}",
                file=sys.stderr,
            )
            return 1
        print(f"ERROR: manifest not found: {manifest_path}", file=sys.stderr)
        return 2
    try:
        manifest_raw = _read_fd_regular_all(mfd)
    except OSError as exc:
        print(f"ERROR: failed to parse manifest JSON: {exc}", file=sys.stderr)
        return 1
    finally:
        os.close(mfd)
    if manifest_raw is None:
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
            check_no_symlink_escape(
                kernel_dir,
                "Makefile",
                root_label="kernel_dir",
                real_root=kernel_dir,
                verified_dirs=verified_kdir_dirs,
            )
        except ValueError as exc:
            print(f"ERROR: kernel-dir Makefile symlink/escape check failed: {exc}", file=sys.stderr)
            return 1
        if not os.path.isfile(os.path.join(kernel_dir, "Makefile")):
            print(f"ERROR: kernel-dir missing Makefile: {kernel_dir}", file=sys.stderr)
            return 2

    try:
        manifest_text = manifest_raw.decode("utf-8")
        manifest = load_json_no_duplicates(manifest_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: failed to parse manifest JSON: {exc}", file=sys.stderr)
        return 1

    if type(manifest) is not dict:
        print("ERROR: manifest top-level JSON must be an object", file=sys.stderr)
        return 1

    # Start pipelined O_NOFOLLOW dir_fd prefetch right after JSON parse so VirtioFS I/O overlaps 0a..0e + parsing
    early_prefetch_rels: List[str] = []
    _raw_p_early = manifest.get("patches")
    if type(_raw_p_early) is list:
        for _pe in _raw_p_early:
            if type(_pe) is dict:
                _pf = _pe.get("patch_file")
                if type(_pf) is str and _pf.endswith(".patch"):
                    try:
                        validate_canonical_relpath(_pf)
                    except ValueError:
                        continue
                    early_prefetch_rels.append(_pf)
    _raw_t_early = manifest.get("tier0_sources")
    if type(_raw_t_early) is list:
        for _te in _raw_t_early:
            if type(_te) is dict:
                _sf = _te.get("source_file")
                if type(_sf) is str and _sf:
                    try:
                        validate_canonical_relpath(_sf)
                    except ValueError:
                        continue
                    early_prefetch_rels.append(_sf)
    get_prefetched, close_prefetch = _start_prefetch_regular_no_symlink(
        repo_root, early_prefetch_rels, "repo_root", verified_nonsymlink_dirs
    )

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

    tier0_mk_bindings: Dict[str, Set[Tuple[str, str]]] = {}
    tier0_kc_syms: Set[str] = set()
    tier0_dest_dirs: Set[str] = set()
    for raw_s in raw_tier0_sources:
        if type(raw_s) is not dict:
            continue
        d_rel = raw_s.get("dest_relpath")
        kc_sym = raw_s.get("kconfig")
        if (
            type(d_rel) is str
            and "/" in d_rel
            and d_rel.endswith(".c")
            and type(kc_sym) is str
            and kc_sym.startswith("CONFIG_")
        ):
            d_parts = d_rel.split("/")
            if (
                len(d_parts) == 3
                and d_parts[0] == "net"
                and d_parts[1] == "ipv4"
                and len(d_parts[2]) > 2
            ):
                d_dir, d_base = d_rel.rsplit("/", 1)
                tier0_mk_bindings.setdefault(d_dir, set()).add((kc_sym, d_base[:-2]))
                tier0_kc_syms.add(kc_sym)
                tier0_dest_dirs.add(d_dir)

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
                    item_dir = item.rsplit("/", 1)[0]
                    item_base_low = item_parts_low[-1]
                    if item_dir not in tier0_dest_dirs or not (
                        item_base_low in ("makefile", "kbuild") or is_kconfig_file(item)
                    ):
                        invariant_errors.append(
                            f"invariants.kbuild_allowlist_by_patch_id[{map_pid}]: kbuild path '{item}' "
                            f"must be Makefile/Kbuild/Kconfig inside tier0_sources directory ({sorted(tier0_dest_dirs)})"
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
    verified_patch_targets: Set[Tuple[str, str]] = set()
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
                t_errs = check_patch_target_allowed(
                    eid,
                    df,
                    allow_headers_set,
                    patch_hdrs,
                    patch_kbs,
                    forbid_files_low,
                    forbid_m_prefixes_tup,
                )
                if t_errs:
                    invariant_errors.extend(t_errs)
                else:
                    verified_patch_targets.add((eid, df))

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
            close_prefetch()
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
    real_repo_root = repo_root
    verified_repo_dirs = verified_nonsymlink_dirs
    precomputed_inv = (
        allow_headers_set,
        hdr_allow_map,
        kb_allow_map,
        forbid_files_low,
        forbid_m_prefixes_tup,
        verified_patch_targets,
    )
    tier0_kbuild_info = (tier0_mk_bindings, tier0_kc_syms)

    try:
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

            pf_hit = get_prefetched(pfile_rel)
            if pf_hit is not None:
                raw_bytes, pf_err = pf_hit
                if pf_err is not None:
                    invariant_errors.append(f"{eid}: patch_file symlink/escape check failed: {pf_err}")
                    continue
            else:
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
                entry,
                text,
                invariants,
                _precomputed_inv=precomputed_inv,
                _tier0_kbuild_info=tier0_kbuild_info,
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

            src_hit = get_prefetched(src_rel)
            if src_hit is not None:
                raw_src_bytes, src_err = src_hit
                if src_err is not None:
                    invariant_errors.append(f"{sid}: source_file symlink/escape check failed: {src_err}")
                    continue
            else:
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
                if "\r" in src_text:
                    invariant_errors.append(
                        f"{sid} ({src_rel}): forbidden CR ('\\r') in tier0 source"
                    )
                src_spliced = splice_c_continuations(src_text)
                src_stripped, src_pp_text, src_code_only, src_spl_cmt = _lex_c_views_with_state(src_spliced)
                src_low = src_text.lower()
                exp_hit = _find_export_hit_in_view("raw", src_text, src_low)
                if exp_hit is None and src_spliced is not src_text:
                    exp_hit = _find_export_hit_in_view("spliced", src_spliced)
                src_stripped_low = None
                if exp_hit is None and src_stripped is not src_spliced:
                    src_stripped_low = src_stripped.lower()
                    exp_hit = _find_export_hit_in_view("stripped", src_stripped, src_stripped_low)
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
                    spl_cmt_state=src_spl_cmt,
                    src_low=src_low,
                    stripped_low=src_stripped_low,
                )
                if extra_hit is not None:
                    invariant_errors.append(
                        f"{sid} ({src_rel}): forbidden C preprocessor/trigraph/continuation pattern ({extra_hit}) "
                        f"in tier0 source (EXPORT_SYMBOL delta forbidden)"
                    )

            if ssha_valid and actual_sha == expected_ssha:
                bundle_lines.append(f"{sid}:{actual_sha}")
                loaded_tier0_sources.append((src_entry, raw_src_bytes))
    finally:
        close_prefetch()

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
    real_kdir = kernel_dir
    for rel in sorted(target_paths_to_check):
        try:
            check_no_symlink_escape(
                kernel_dir,
                rel,
                root_label="kernel_dir",
                real_root=real_kdir,
                verified_dirs=verified_kdir_dirs,
            )
        except ValueError as exc:
            symlink_errors.append(f"kernel_dir target '{rel}': {exc}")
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

    # 3. Verify sequential 0-reject / 0-fuzz apply & whole-file export/asm/include/Kconfig conservation
    import tempfile
    apply_failures: List[str] = []
    applied_count = 0
    patch_ch_files = sorted(
        f for f in patch_touched_files if f.endswith(".c") or f.endswith(".h")
    )
    patch_kc_files = sorted(f for f in patch_touched_files if is_kconfig_file(f))

    def _apply_and_verify_dir(target_dir: str, track_count: bool) -> int:
        cnt = 0
        b_snap = _snapshot_whole_file_export_counts(target_dir, patch_ch_files)
        b_kc_snap = _snapshot_kconfig_blocks(target_dir, patch_kc_files)
        for entry, raw_bytes in loaded_patches:
            ok_chk, err_chk = run_git_apply(target_dir, raw_bytes, check_only=True)
            if not ok_chk:
                apply_failures.append(f"{entry['id']} ({entry['patch_file']}): {err_chk}")
                break
            ok_app, err_app = run_git_apply(target_dir, raw_bytes, check_only=False)
            if not ok_app:
                apply_failures.append(f"{entry['id']} ({entry['patch_file']}): {err_app}")
                break
            if track_count:
                cnt += 1
        if not apply_failures:
            apply_failures.extend(_verify_whole_file_export_conservation(target_dir, patch_ch_files, b_snap))
            if patch_kc_files:
                apply_failures.extend(_verify_kconfig_conservation(target_dir, patch_kc_files, b_kc_snap, tier0_kc_syms))
            ok_post_mf, post_mf_errs = check_makefile_sublevel_lock(target_dir, sublevel_lock)
            if not ok_post_mf:
                apply_failures.extend(post_mf_errs)
        return cnt

    if args.check_only:
        with tempfile.TemporaryDirectory(prefix="bt10_patch_chk_") as tmpdir:
            missing_targets = copy_touched_subset(kernel_dir, tmpdir, patch_touched_files)
            if missing_targets:
                print(f"ERROR: kernel-dir missing target files: {missing_targets}", file=sys.stderr)
                return 1
            applied_count = _apply_and_verify_dir(tmpdir, track_count=True)
    else:
        # Atomic dry-run preflight in temporary directory so kernel_dir stays untouched
        # if any patch conflict or whole-file conservation violation occurs.
        with tempfile.TemporaryDirectory(prefix="bt10_patch_pre_") as tmpdir:
            missing_targets = copy_touched_subset(kernel_dir, tmpdir, patch_touched_files)
            if missing_targets:
                print(f"ERROR: kernel-dir missing target files: {missing_targets}", file=sys.stderr)
                return 1
            _apply_and_verify_dir(tmpdir, track_count=False)

        if not apply_failures:
            applied_count = _apply_and_verify_dir(kernel_dir, track_count=True)

        if not apply_failures:
            zero_counts = (0,) * 15
            for src_entry, raw_src_bytes in loaded_tier0_sources:
                try:
                    check_no_symlink_escape(
                        repo_root,
                        src_entry["source_file"],
                        root_label="repo_root",
                        real_root=real_repo_root,
                        verified_dirs=verified_repo_dirs,
                    )
                    check_no_symlink_escape(
                        kernel_dir,
                        src_entry["dest_relpath"],
                        root_label="kernel_dir",
                        real_root=real_kdir,
                        verified_dirs=verified_kdir_dirs,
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
