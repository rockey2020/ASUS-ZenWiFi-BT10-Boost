#!/usr/bin/env python3
"""BT10 asus-2026.22 mandatory 4-gate KABI, ELF/reloc, FIT/FITS & redline guard.

Pure Python 3 standard library + toolchain CLI (readelf, openssl, dumpimage,
fdtget, xz, unsquashfs, git). Zero third-party Python dependencies.

Deterministic exit codes:
  0  - All requested gates PASS
  2  - CLI argument / missing input / dependency error
  10 - Gate 1 FAIL (57 core structs DWARF 0-diff + rate_sample/tc_fq/CB/ICSK)
  11 - Gate 2 FAIL (139 .ko vermagic, SHN_UNDEF closure, GPL, modules.dep, ARM32 relocs)
  12 - Gate 3 FAIL (boot.itb 6-node/5-node 0-diff, LZMA, vmlinux.bin limit, FITS verify, pkgtb budget/offsets)
  13 - Gate 4 FAIL (frozen redline source 0-diff + 136 baseline .ko 0-diff)
  14 - Multiple gates failed simultaneously
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

EXPECTED_VERMAGIC = "4.19.294 SMP preempt mod_unload ARMv7 p2v8 "
EXPECTED_UTS_RELEASE = "4.19.294"
MAX_PKGTB_BYTES = 67_108_864       # 64 MiB Broadcom CMS_IMAGE_MAX_ALLOC_LEN
MIN_PKGTB_MARGIN = 5_767_168       # 5.5 MiB safety margin
MAX_VMLINUX_BIN_BYTES = 32_473_088 # 0x02000000 - 0x00108000 = 0x01ef8000
EXPECTED_LZMA_HDR = bytes.fromhex("5d00008000ffffffffffffffff")
EXPECTED_KERNEL_LOAD = 0x00108000

TIER0_NEW_KOS = {
    "lib/modules/4.19.294/kernel/net/ipv4/tcp_bbr3.ko",
    "lib/modules/4.19.294/kernel/net/ipv4/tcp_roccet.ko",
    "lib/modules/4.19.294/kernel/net/sched/sch_cake.ko",
}

TIER0_DEP_KEYS = (
    "kernel/net/ipv4/tcp_bbr3.ko:",
    "kernel/net/ipv4/tcp_roccet.ko:",
    "kernel/net/sched/sch_cake.ko:",
)

STRUCTS_57 = [
    "sk_buff", "skb_shared_info", "net_device", "bcm_netdev_ext", "nf_conn",
    "bcm_nf_conn_ext", "blog_t", "fkbuff", "sock", "inet_sock",
    "inet_connection_sock", "tcp_sock", "tcp_congestion_ops", "tcp_skb_cb",
    "Qdisc", "Qdisc_ops", "inode", "super_block", "file", "dentry",
    "page", "vm_area_struct", "mm_struct", "address_space", "bio",
    "buffer_head", "task_struct", "thread_info", "mutex", "spinlock",
    "kmem_cache", "net", "dst_entry", "rtable", "wiphy",
    "wireless_dev", "cfg80211_bss", "module", "work_struct", "sock_common",
    "nf_conntrack_tuple_hash", "raw_spinlock", "net_device_ops", "tcp_bbr_info",
    "tcp_options_received", "request_sock", "inet_timewait_sock", "netdev_queue",
    "qdisc_skb_cb", "netns_ipv4", "neighbour", "nf_conntrack", "nf_hook_state",
    "xt_action_param", "xfrm_state", "cfg80211_ops", "file_operations",
]

RATE_SAMPLE_TAIL = [
    "prior_lost", "tx_in_flight", "lost", "is_acking_tlp_retrans_seq", "is_ece",
]

FQ_STATS_TAIL = [
    "ce_mark",
]

GPL_COMPATIBLE_LICENSES = frozenset({
    "GPL",
    "GPL v2",
    "GPL and additional rights",
    "Dual BSD/GPL",
    "Dual MIT/GPL",
    "Dual MPL/GPL",
})

SUPPORTED_ARM_RELOCS = {
    0: "R_ARM_NONE",
    2: "R_ARM_ABS32",
    28: "R_ARM_CALL",
    29: "R_ARM_JUMP24",
    42: "R_ARM_PREL31",
    43: "R_ARM_MOVW_ABS_NC",
    44: "R_ARM_MOVT_ABS",
}

FROZEN_PREFIXES = (
    "asuswrt/release/src-rt-5.04behnd.4916/",
    "asuswrt/release/src/router/www/",
    "asuswrt/release/src/router/httpd/",
)

FROZEN_EXACT = frozenset({
    "asuswrt/release/src-rt/Makefile",
    "asuswrt/release/src/router/rc/init.c",
    "asuswrt/release/src/router/rc/qos.c",
    "asuswrt/release/src/router/rc/bt10_bh_topology.c",
    "asuswrt/release/src/router/rc/smarthaul.c",
    "asuswrt/release/src/router/rc/watchdog.c",
    "asuswrt/release/src/router/shared/defaults.c",
})

FROZEN_EXEMPT_202625 = frozenset({
    "asuswrt/release/src/router/www/aimesh/aimesh_topology.html",
    "asuswrt/release/src/router/www/Advanced_SingBox.asp",
    "asuswrt/release/src/router/www/css/singbox.css",
    "asuswrt/release/src/router/www/js/singbox.js",
    "asuswrt/release/src/router/httpd/httpd.c",
    "asuswrt/release/src/router/httpd/web.c",
})


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def find_tool(name: str, toolchain_bin: Optional[str] = None) -> str:
    if toolchain_bin:
        cand = Path(toolchain_bin) / name
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    found = shutil.which(name)
    if found:
        return found
    raise FileNotFoundError(f"Required tool not found: {name}")


def resolve_readelf(toolchain_bin: Optional[str]) -> str:
    for name in ("arm-buildroot-linux-gnueabi-readelf", "arm-linux-gnueabi-readelf", "readelf"):
        try:
            return find_tool(name, toolchain_bin)
        except FileNotFoundError:
            continue
    raise FileNotFoundError("readelf (or arm-buildroot-linux-gnueabi-readelf) not found")


# ---------------------------------------------------------------------------
# Gate 1: 57 Core Structs DWARF 0-diff + rate_sample + tc_fq_qd_stats + CB/ICSK
# ---------------------------------------------------------------------------
DIE_HDR_RE = re.compile(r"^\s*<([0-9a-f]+)><([0-9a-f]+)>:\s+Abbrev Number:\s+\d+\s+\((\w+)\)")
ATTR_RE = re.compile(r"^\s*<[0-9a-f]+>\s+(DW_AT_\w+)\s*:\s*(.*)$")


def _parse_dwarf_int(s: str):
    s = s.strip()
    m = re.match(r"^(0x[0-9a-fA-F]+|\d+)$", s)
    if m:
        return int(s, 16) if s.startswith("0x") else int(s, 10)
    m = re.search(r"DW_OP_plus_uconst:\s*(\d+)", s)
    if m:
        return int(m.group(1))
    m = re.match(r"^(\d+)", s)
    if m:
        return int(m.group(1))
    return s


def _parse_dwarf_name(s: str) -> str:
    if "): " in s:
        return s.split("): ", 1)[1].strip()
    return s.strip()


def _parse_dwarf_ref(s: str) -> Optional[int]:
    m = re.search(r"<0x([0-9a-fA-F]+)>", s)
    return int(m.group(1), 16) if m else None


def extract_dwarf_structs(readelf_bin: str, obj_paths: List[Path], wanted: Set[str]) -> Dict[str, dict]:
    found: Dict[str, dict] = {}
    for obj_path in obj_paths:
        rem = wanted - set(found.keys())
        if not rem:
            break
        with tempfile.TemporaryFile(mode="w+t", encoding="utf-8", errors="replace") as err_f:
            proc = subprocess.Popen(
                [readelf_bin, "--debug-dump=info", str(obj_path)],
                stdout=subprocess.PIPE,
                stderr=err_f,
                text=True,
                errors="replace",
            )
            cu_candidates: List[dict] = []
            cu_types: Dict[int, dict] = {}
            anon_stack: List[Tuple[int, int, dict]] = []
            arr_stack: List[Tuple[int, int]] = []
            subr_stack: List[Tuple[int, int]] = []
            cur_member: Optional[Tuple[int, dict]] = None
            cur_param: Optional[Tuple[int, int, int]] = None
            cur_die_off: Optional[int] = None
            cur_die_tag: Optional[str] = None
            cur_die_depth: Optional[int] = None

            def resolve_type_sig(
                tref: Optional[int],
                through_ptr: bool = False,
                seen: frozenset = frozenset(),
                depth: int = 0,
                sig_cache: Optional[Dict[Tuple[Optional[int], bool], str]] = None,
            ) -> str:
                if tref is None:
                    return "void"
                if sig_cache is not None and not seen and (tref, through_ptr) in sig_cache:
                    return sig_cache[(tref, through_ptr)]
                if tref not in cu_types:
                    return f"unresolved<0x{tref:x}>"
                if tref in seen or depth > 16:
                    ti = cu_types[tref]
                    return f"cycle({ti.get('tag')}:{ti.get('name') or '<anon>'})"

                ti = cu_types[tref]
                tag = ti["tag"]
                next_seen = seen | {tref}
                if tag == "DW_TAG_base_type":
                    res = f"base({ti.get('name') or ''},sz={ti.get('byte_size')},enc={ti.get('encoding')})"
                elif tag == "DW_TAG_pointer_type":
                    res = f"ptr({ti.get('byte_size') or 4},{resolve_type_sig(ti.get('type_ref'), True, next_seen, depth + 1, sig_cache)})"
                elif tag == "DW_TAG_const_type":
                    res = f"const({resolve_type_sig(ti.get('type_ref'), through_ptr, next_seen, depth + 1, sig_cache)})"
                elif tag == "DW_TAG_volatile_type":
                    res = f"volatile({resolve_type_sig(ti.get('type_ref'), through_ptr, next_seen, depth + 1, sig_cache)})"
                elif tag == "DW_TAG_restrict_type":
                    res = f"restrict({resolve_type_sig(ti.get('type_ref'), through_ptr, next_seen, depth + 1, sig_cache)})"
                elif tag == "DW_TAG_typedef":
                    res = f"typedef({ti.get('name') or ''}:{resolve_type_sig(ti.get('type_ref'), through_ptr, next_seen, depth + 1, sig_cache)})"
                elif tag == "DW_TAG_enumeration_type":
                    sub = (
                        resolve_type_sig(ti.get("type_ref"), False, next_seen, depth + 1, sig_cache)
                        if ti.get("type_ref") is not None
                        else ""
                    )
                    res = f"enum({ti.get('name') or '<anon>'},sz={ti.get('byte_size')},enc={ti.get('encoding')},{sub})"
                elif tag == "DW_TAG_array_type":
                    elem = resolve_type_sig(ti.get("type_ref"), False, next_seen, depth + 1, sig_cache)
                    dims = "".join(f"[{d if d is not None else ''}]" for d in ti.get("dims", []))
                    res = f"arr({elem}{dims})"
                elif tag == "DW_TAG_subroutine_type":
                    ret_sig = resolve_type_sig(ti.get("type_ref"), False, next_seen, depth + 1, sig_cache)
                    psigs = [
                        resolve_type_sig(pt, False, next_seen, depth + 1, sig_cache)
                        for pt in ti.get("params", [])
                    ]
                    if ti.get("variadic"):
                        psigs.append("...")
                    res = f"fn({','.join(psigs)})->{ret_sig}"
                elif tag in ("DW_TAG_structure_type", "DW_TAG_union_type"):
                    kind = "struct" if tag == "DW_TAG_structure_type" else "union"
                    nm = ti.get("name")
                    if nm:
                        if through_ptr or ti.get("declaration"):
                            res = f"{kind} {nm}"
                        else:
                            res = f"{kind} {nm}(sz={ti.get('byte_size')})"
                    else:
                        if through_ptr:
                            res = f"{kind} <anon>(sz={ti.get('byte_size')})"
                        else:
                            m_parts = []
                            for am in ti.get("members", []):
                                msig = resolve_type_sig(am.get("type_ref"), False, next_seen, depth + 1, sig_cache)
                                m_parts.append(
                                    f"{am['name']}@{am['offset']}:{am['bit_size']}/{am['bit_offset']}/{am['data_bit_offset']}:{msig}"
                                )
                            res = f"{kind} <anon>(sz={ti.get('byte_size')},{{{';'.join(m_parts)}}})"
                else:
                    res = f"tag({tag})"

                if sig_cache is not None and not seen:
                    sig_cache[(tref, through_ptr)] = res
                return res

            def resolve_anon_members(
                tref: Optional[int],
                base_off: int,
                sig_cache: Dict[Tuple[Optional[int], bool], str],
                depth_guard: int = 0,
            ) -> Optional[List[dict]]:
                if tref is None or depth_guard > 16 or tref not in cu_types:
                    return None
                info = cu_types[tref]
                if info.get("tag") not in ("DW_TAG_structure_type", "DW_TAG_union_type") or info.get("name"):
                    return None
                flat: List[dict] = []
                for am in info.get("members", []):
                    sub_off = base_off + (am["offset"] if isinstance(am["offset"], int) else 0)
                    if am["name"] == "<anon>":
                        nested = resolve_anon_members(am.get("type_ref"), sub_off, sig_cache, depth_guard + 1)
                        if nested:
                            flat.extend(nested)
                            continue
                    flat.append({
                        "name": am["name"],
                        "offset": sub_off,
                        "bit_size": am["bit_size"],
                        "bit_offset": am["bit_offset"],
                        "data_bit_offset": am["data_bit_offset"],
                        "type": resolve_type_sig(am.get("type_ref"), False, frozenset(), 0, sig_cache),
                    })
                return flat if flat else None

            def pop_anon_to(min_depth: int):
                while anon_stack and anon_stack[-1][0] >= min_depth:
                    _d, _off, tinfo = anon_stack.pop()
                    if (
                        tinfo.get("tag") == "DW_TAG_structure_type"
                        and tinfo.get("name") in rem
                        and tinfo.get("byte_size") is not None
                        and not tinfo.get("declaration")
                    ):
                        cu_candidates.append(tinfo)

            def flush_cu():
                nonlocal cur_member, cur_param
                pop_anon_to(0)
                cur_member = None
                cur_param = None
                sig_cache: Dict[Tuple[Optional[int], bool], str] = {}
                for st in cu_candidates:
                    name = st["name"]
                    if name not in rem:
                        continue
                    resolved_members = []
                    for m in st["members"]:
                        tref = m.get("type_ref")
                        rm = {
                            "name": m["name"],
                            "offset": m["offset"],
                            "bit_size": m["bit_size"],
                            "bit_offset": m["bit_offset"],
                            "data_bit_offset": m["data_bit_offset"],
                            "type": resolve_type_sig(tref, False, frozenset(), 0, sig_cache),
                        }
                        if tref is not None and tref in cu_types:
                            info = cu_types[tref]
                            if info.get("tag") == "DW_TAG_array_type" and info.get("dims"):
                                rm["array_dims"] = list(info["dims"])
                                if info["dims"][0] is not None:
                                    rm["array_len"] = info["dims"][0]
                            elif info.get("tag") in ("DW_TAG_structure_type", "DW_TAG_union_type") and not info.get("name"):
                                if info.get("byte_size") is not None:
                                    rm["anon_size"] = info["byte_size"]
                                base_off = rm["offset"] if isinstance(rm["offset"], int) else 0
                                nested = resolve_anon_members(tref, base_off, sig_cache)
                                if nested:
                                    rm["nested"] = nested
                        resolved_members.append(rm)
                    out_st = {
                        "name": name,
                        "byte_size": st["byte_size"],
                        "declaration": False,
                        "members": resolved_members,
                        "source_obj": st["source_obj"],
                    }
                    if name not in found or len(out_st["members"]) > len(found[name]["members"]):
                        found[name] = out_st
                cu_candidates.clear()
                cu_types.clear()
                arr_stack.clear()
                subr_stack.clear()

            assert proc.stdout is not None
            for line in proc.stdout:
                m = DIE_HDR_RE.match(line)
                if m:
                    depth = int(m.group(1), 16)
                    die_off = int(m.group(2), 16)
                    tag = m.group(3)
                    while arr_stack and depth <= arr_stack[-1][0]:
                        arr_stack.pop()
                    while subr_stack and depth <= subr_stack[-1][0]:
                        subr_stack.pop()
                    if cur_member is not None and depth <= cur_member[0]:
                        cur_member = None
                    if cur_param is not None and depth <= cur_param[0]:
                        cur_param = None
                    pop_anon_to(depth)

                    cur_die_off = die_off
                    cur_die_tag = tag
                    cur_die_depth = depth

                    if tag == "DW_TAG_compile_unit":
                        flush_cu()
                    elif tag == "DW_TAG_base_type":
                        cu_types[die_off] = {"tag": tag, "name": None, "byte_size": None, "encoding": None}
                    elif tag == "DW_TAG_pointer_type":
                        cu_types[die_off] = {"tag": tag, "byte_size": None, "type_ref": None}
                    elif tag in ("DW_TAG_const_type", "DW_TAG_volatile_type", "DW_TAG_restrict_type"):
                        cu_types[die_off] = {"tag": tag, "type_ref": None}
                    elif tag == "DW_TAG_typedef":
                        cu_types[die_off] = {"tag": tag, "name": None, "type_ref": None}
                    elif tag == "DW_TAG_enumeration_type":
                        cu_types[die_off] = {
                            "tag": tag, "name": None, "byte_size": None, "encoding": None, "type_ref": None,
                        }
                    elif tag == "DW_TAG_array_type":
                        cu_types[die_off] = {"tag": tag, "type_ref": None, "dims": []}
                        arr_stack.append((depth, die_off))
                    elif tag == "DW_TAG_subrange_type":
                        if arr_stack:
                            cu_types[arr_stack[-1][1]]["dims"].append(None)
                    elif tag == "DW_TAG_subroutine_type":
                        cu_types[die_off] = {"tag": tag, "type_ref": None, "params": [], "variadic": False}
                        subr_stack.append((depth, die_off))
                    elif tag == "DW_TAG_formal_parameter":
                        if subr_stack and depth == subr_stack[-1][0] + 1:
                            so = subr_stack[-1][1]
                            cu_types[so]["params"].append(None)
                            cur_param = (depth, so, len(cu_types[so]["params"]) - 1)
                    elif tag == "DW_TAG_unspecified_parameters":
                        if subr_stack and depth == subr_stack[-1][0] + 1:
                            cu_types[subr_stack[-1][1]]["variadic"] = True
                    elif tag in ("DW_TAG_structure_type", "DW_TAG_union_type"):
                        tinfo = {
                            "tag": tag,
                            "name": None,
                            "byte_size": None,
                            "declaration": False,
                            "members": [],
                            "source_obj": obj_path.name,
                        }
                        cu_types[die_off] = tinfo
                        anon_stack.append((depth, die_off, tinfo))
                    elif tag == "DW_TAG_member":
                        if anon_stack and depth == anon_stack[-1][0] + 1:
                            mdict = {
                                "name": "<anon>",
                                "offset": None,
                                "bit_size": None,
                                "bit_offset": None,
                                "data_bit_offset": None,
                                "type_ref": None,
                            }
                            anon_stack[-1][2]["members"].append(mdict)
                            cur_member = (depth, mdict)
                    continue

                am = ATTR_RE.match(line)
                if not am:
                    continue
                attr, val = am.group(1), am.group(2).strip()

                if cur_member is not None and cur_die_depth == cur_member[0]:
                    md = cur_member[1]
                    if attr == "DW_AT_name":
                        md["name"] = _parse_dwarf_name(val)
                    elif attr == "DW_AT_data_member_location":
                        md["offset"] = _parse_dwarf_int(val)
                    elif attr == "DW_AT_bit_size":
                        md["bit_size"] = _parse_dwarf_int(val)
                    elif attr == "DW_AT_bit_offset":
                        md["bit_offset"] = _parse_dwarf_int(val)
                    elif attr == "DW_AT_data_bit_offset":
                        md["data_bit_offset"] = _parse_dwarf_int(val)
                    elif attr == "DW_AT_type":
                        md["type_ref"] = _parse_dwarf_ref(val)
                elif cur_param is not None and cur_die_depth == cur_param[0]:
                    if attr == "DW_AT_type":
                        cu_types[cur_param[1]]["params"][cur_param[2]] = _parse_dwarf_ref(val)
                elif cur_die_tag == "DW_TAG_subrange_type" and arr_stack:
                    dims = cu_types[arr_stack[-1][1]]["dims"]
                    if dims:
                        if attr == "DW_AT_upper_bound":
                            ub = _parse_dwarf_int(val)
                            if isinstance(ub, int):
                                dims[-1] = ub + 1
                        elif attr == "DW_AT_count":
                            cnt = _parse_dwarf_int(val)
                            if isinstance(cnt, int):
                                dims[-1] = cnt
                elif cur_die_off is not None and cur_die_off in cu_types:
                    ti = cu_types[cur_die_off]
                    if attr == "DW_AT_name":
                        ti["name"] = _parse_dwarf_name(val)
                    elif attr == "DW_AT_byte_size":
                        bs = _parse_dwarf_int(val)
                        if isinstance(bs, int):
                            ti["byte_size"] = bs
                    elif attr == "DW_AT_encoding":
                        ti["encoding"] = _parse_dwarf_int(val)
                    elif attr == "DW_AT_type":
                        ti["type_ref"] = _parse_dwarf_ref(val)
                    elif attr == "DW_AT_declaration":
                        ti["declaration"] = True

            flush_cu()
            rc = proc.wait()
            if rc != 0:
                err_f.seek(0)
                err_txt = err_f.read().strip()
                raise RuntimeError(
                    f"readelf --debug-dump=info failed (rc={rc}) on {obj_path}: {err_txt}"
                )
    return found


def run_gate1(readelf_bin: str, base_objs: List[Path], patch_objs: List[Path]) -> dict:
    errors: List[str] = []
    wanted = set(STRUCTS_57) | {"rate_sample", "tc_fq_qd_stats"}
    try:
        base_map = extract_dwarf_structs(readelf_bin, base_objs, wanted)
        patch_map = extract_dwarf_structs(readelf_bin, patch_objs, wanted)
    except RuntimeError as exc:
        return {
            "pass": False,
            "structs_zero_diff": 0,
            "structs_total": len(STRUCTS_57),
            "rate_sample_ok": False,
            "tc_fq_qd_stats_ok": False,
            "invariants": {},
            "errors": [f"Gate 1: {exc}"],
        }

    zero_diff = 0
    struct_table = []
    for name in STRUCTS_57:
        b = base_map.get(name)
        p = patch_map.get(name)
        if not b:
            errors.append(f"Gate 1: struct {name} missing from baseline DWARF")
            continue
        if not p:
            errors.append(f"Gate 1: struct {name} missing from patched DWARF")
            continue
        if b["byte_size"] != p["byte_size"]:
            errors.append(f"Gate 1: struct {name} sizeof drift: base={b['byte_size']} vs patched={p['byte_size']}")
            continue
        if b["members"] != p["members"]:
            errors.append(f"Gate 1: struct {name} member layout/offset/bitfield drift")
            continue
        zero_diff += 1
        struct_table.append({"name": name, "size": p["byte_size"], "members": len(p["members"])})

    # Verify sk_buff.cb == 80, tcp_skb_cb == 72, icsk_ca_priv == 104
    invariants = {}
    if "sk_buff" in patch_map:
        cb_mem = [m for m in patch_map["sk_buff"]["members"] if m["name"] == "cb"]
        if not cb_mem:
            errors.append("Gate 1: sk_buff.cb member not found")
        else:
            cb_off = cb_mem[0]["offset"]
            cb_len = cb_mem[0].get("array_len")
            if cb_len is None:
                # Fallback: compute gap to next member
                next_offs = [m["offset"] for m in patch_map["sk_buff"]["members"] if isinstance(m["offset"], int) and m["offset"] > cb_off]
                cb_len = (min(next_offs) - cb_off) if next_offs else None
            invariants["sk_buff_cb_offset"] = cb_off
            invariants["sk_buff_cb_size"] = cb_len
            if cb_len != 80:
                errors.append(f"Gate 1: sk_buff.cb size expected 80, got {cb_len}")

    if "tcp_skb_cb" in patch_map:
        sz = patch_map["tcp_skb_cb"]["byte_size"]
        invariants["tcp_skb_cb_size"] = sz
        if sz != 72:
            errors.append(f"Gate 1: sizeof(tcp_skb_cb) expected 72, got {sz}")

    if "inet_connection_sock" in patch_map:
        icsk = patch_map["inet_connection_sock"]
        ca_mem = [m for m in icsk["members"] if m["name"] == "icsk_ca_priv"]
        if not ca_mem:
            errors.append("Gate 1: inet_connection_sock.icsk_ca_priv not found")
        else:
            ca_off = ca_mem[0]["offset"]
            avail = icsk["byte_size"] - ca_off
            invariants["icsk_ca_priv_offset"] = ca_off
            invariants["icsk_ca_priv_size"] = avail
            if avail != 104:
                errors.append(f"Gate 1: ICSK_CA_PRIV_SIZE expected 104, got {avail}")

    # Verify rate_sample original 13 members 0-diff + 5 tail-appended members
    rs_ok = False
    if "rate_sample" in base_map and "rate_sample" in patch_map:
        rb, rp = base_map["rate_sample"], patch_map["rate_sample"]
        orig_n = len(rb["members"])
        tail_names = [m["name"] for m in rp["members"][orig_n:]]
        if orig_n != 13:
            errors.append(f"Gate 1: rate_sample baseline member count expected 13, got {orig_n}")
        elif rb["members"] != rp["members"][:orig_n]:
            errors.append("Gate 1: rate_sample original 13 members drifted!")
        elif tail_names != RATE_SAMPLE_TAIL:
            errors.append(f"Gate 1: rate_sample tail members expected {RATE_SAMPLE_TAIL}, got {tail_names}")
        else:
            rs_ok = True
        invariants["rate_sample"] = {
            "base_size": rb["byte_size"],
            "patched_size": rp["byte_size"],
            "orig_members_zero_diff": rb["members"] == rp["members"][:orig_n],
            "tail_members": tail_names,
        }
    else:
        errors.append("Gate 1: struct rate_sample missing from DWARF")

    # Verify tc_fq_qd_stats original 12 members 0-diff + 1 tail-appended member (ce_mark, 80B -> 88B)
    fq_ok = False
    if "tc_fq_qd_stats" in base_map and "tc_fq_qd_stats" in patch_map:
        fb, fp = base_map["tc_fq_qd_stats"], patch_map["tc_fq_qd_stats"]
        orig_n = len(fb["members"])
        tail_names = [m["name"] for m in fp["members"][orig_n:]]
        if orig_n != 12:
            errors.append(f"Gate 1: tc_fq_qd_stats baseline member count expected 12, got {orig_n}")
        elif fb["byte_size"] != 80 or fp["byte_size"] != 88:
            errors.append(
                f"Gate 1: tc_fq_qd_stats sizeof expected 80->88, got {fb['byte_size']}->{fp['byte_size']}"
            )
        elif fb["members"] != fp["members"][:orig_n]:
            errors.append("Gate 1: tc_fq_qd_stats original 12 members drifted!")
        elif tail_names != FQ_STATS_TAIL:
            errors.append(f"Gate 1: tc_fq_qd_stats tail members expected {FQ_STATS_TAIL}, got {tail_names}")
        else:
            fq_ok = True
        invariants["tc_fq_qd_stats"] = {
            "base_size": fb["byte_size"],
            "patched_size": fp["byte_size"],
            "orig_members_zero_diff": fb["members"] == fp["members"][:orig_n],
            "tail_members": tail_names,
        }
    else:
        errors.append("Gate 1: struct tc_fq_qd_stats missing from DWARF")

    return {
        "pass": len(errors) == 0,
        "structs_zero_diff": zero_diff,
        "structs_total": len(STRUCTS_57),
        "rate_sample_ok": rs_ok,
        "tc_fq_qd_stats_ok": fq_ok,
        "invariants": invariants,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# Gate 2: 139 .ko vermagic, SHN_UNDEF closure, GPL, modules.dep, ARM32 ELF relocs
# ---------------------------------------------------------------------------
def parse_elf_ksymtab(readelf_bin: str, elf_path: Path) -> Tuple[List[str], Set[str], Set[str]]:
    sh = subprocess.check_output([readelf_bin, "-SW", str(elf_path)], text=True, errors="replace")
    sec_by_idx: Dict[str, str] = {}
    for line in sh.splitlines():
        m = re.match(r"^\s*\[\s*(\d+)\]\s+(\S+)", line)
        if m:
            sec_by_idx[m.group(1)] = m.group(2)

    ws = subprocess.check_output([readelf_bin, "-Ws", str(elf_path)], text=True, errors="replace")
    line_re = re.compile(
        r"^\s*\d+:\s+[0-9a-fA-F]+\s+(?:0x[0-9a-fA-F]+|\d+)\s+(\S+)\s+(\S+)\s+\S+\s+(\S+)\s+(\S+)$"
    )
    undef: List[str] = []
    exp_non_gpl: Set[str] = set()
    exp_gpl: Set[str] = set()
    for line in ws.splitlines():
        m = line_re.match(line)
        if not m:
            continue
        stype, bind, ndx, name = m.groups()
        if ndx == "UND":
            if bind != "WEAK":
                undef.append(name)
            continue
        sec = sec_by_idx.get(ndx, "")
        if stype != "SECTION" and name.startswith("__ksymtab_"):
            sym = name[len("__ksymtab_"):]
            if sec in ("__ksymtab_gpl", "__ksymtab_gpl_future"):
                exp_gpl.add(sym)
            elif sec == "__ksymtab":
                exp_non_gpl.add(sym)
    return undef, exp_non_gpl, exp_gpl


def get_modinfo(readelf_bin: str, ko_path: Path) -> Dict[str, List[str]]:
    out = subprocess.check_output([readelf_bin, "-p", ".modinfo", str(ko_path)], text=True, errors="replace")
    info: Dict[str, List[str]] = {}
    for line in out.splitlines():
        m = re.match(r"^\s*\[\s*[0-9a-f]+\]\s+([^=]+)=(.*)$", line)
        if m:
            info.setdefault(m.group(1), []).append(m.group(2))
    return info


def verify_arm32_relocations(
    ko_path: Path,
    rel_name: str,
    resolved_exports: Set[str],
    readelf_bin: Optional[str] = None,
) -> Tuple[int, List[str]]:
    """Pure Python ELF32 ARM SHT_REL pre-link dry-run validator."""
    errs: List[str] = []
    data = ko_path.read_bytes()
    if len(data) < 52 or data[:4] != b"\x7fELF":
        return 0, [f"{rel_name}: not a valid ELF file"]
    ei_class, ei_data = data[4], data[5]
    if ei_class != 1 or ei_data != 1:
        return 0, [f"{rel_name}: expected ELF32 little-endian, got class={ei_class} data={ei_data}"]

    e_type, e_machine, _e_ver, _e_entry, _e_phoff, e_shoff, _e_flags, _e_ehsize, _e_phentsize, _e_phnum, e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHIIIIIHHHHHH", data, 16)
    if e_type != 1 or e_machine != 40:
        return 0, [f"{rel_name}: expected ET_REL(1) EM_ARM(40), got type={e_type} machine={e_machine}"]
    if e_shoff == 0 or e_shentsize < 40 or e_shoff + e_shnum * e_shentsize > len(data):
        return 0, [f"{rel_name}: corrupt section header table"]

    sections = []
    for i in range(e_shnum):
        off = e_shoff + i * e_shentsize
        sh_name, sh_type, sh_flags, sh_addr, sh_offset, sh_size, sh_link, sh_info, sh_addralign, sh_entsize = struct.unpack_from("<IIIIIIIIII", data, off)
        sections.append({
            "idx": i,
            "name_off": sh_name,
            "type": sh_type,
            "flags": sh_flags,
            "offset": sh_offset,
            "size": sh_size,
            "link": sh_link,
            "info": sh_info,
            "entsize": sh_entsize,
        })

    if e_shstrndx >= len(sections):
        return 0, [f"{rel_name}: invalid e_shstrndx={e_shstrndx}"]
    shstr_sec = sections[e_shstrndx]
    shstr = data[shstr_sec["offset"] : shstr_sec["offset"] + shstr_sec["size"]]

    def get_cstr(buf: bytes, off: int) -> str:
        if off >= len(buf):
            return ""
        end = buf.find(b"\x00", off)
        return buf[off : end if end >= 0 else len(buf)].decode("utf-8", "replace")

    for s in sections:
        s["name"] = get_cstr(shstr, s["name_off"])

    # Parse SHT_SYMTAB (type 2)
    symtabs: Dict[int, List[dict]] = {}
    for s in sections:
        if s["type"] == 2:
            if s["link"] >= len(sections):
                errs.append(f"{rel_name}: symtab invalid strtab link {s['link']}")
                continue
            str_s = sections[s["link"]]
            strtab = data[str_s["offset"] : str_s["offset"] + str_s["size"]]
            entsize = s["entsize"] or 16
            count = s["size"] // entsize
            syms = []
            for j in range(count):
                so = s["offset"] + j * entsize
                st_name, st_value, st_size, st_info, _st_other, st_shndx = struct.unpack_from("<IIIBBH", data, so)
                syms.append({
                    "name": get_cstr(strtab, st_name),
                    "bind": st_info >> 4,
                    "type": st_info & 0xF,
                    "shndx": st_shndx,
                })
            symtabs[s["idx"]] = syms

    reloc_total = 0
    SHF_ALLOC = 0x2
    SHF_EXECINSTR = 0x4
    STB_WEAK = 2

    for s in sections:
        if s["type"] == 4:  # SHT_RELA unexpected on ARM32 EABI
            errs.append(f"{rel_name}: unexpected SHT_RELA section {s['name']}")
            continue
        if s["type"] != 9:  # SHT_REL
            continue
        if s["info"] >= len(sections) or s["link"] not in symtabs:
            errs.append(f"{rel_name}: reloc section {s['name']} has invalid info/link")
            continue
        target = sections[s["info"]]
        if not (target["flags"] & SHF_ALLOC):
            # Ignore non-alloc debug relocations if any
            continue
        syms = symtabs[s["link"]]
        entsize = s["entsize"] or 8
        if s["size"] % entsize != 0 or s["offset"] + s["size"] > len(data):
            errs.append(f"{rel_name}: corrupt reloc section {s['name']} size/offset")
            continue
        nrel = s["size"] // entsize
        reloc_total += nrel
        for k in range(nrel):
            ro = s["offset"] + k * entsize
            r_offset, r_info = struct.unpack_from("<II", data, ro)
            r_type = r_info & 0xFF
            r_sym = r_info >> 8
            if r_type not in SUPPORTED_ARM_RELOCS:
                errs.append(f"{rel_name} ({s['name']}): unsupported ARM reloc type {r_type} at +0x{r_offset:x}")
                if len(errs) >= 20:
                    return reloc_total, errs
                continue
            if r_type == 0:  # R_ARM_NONE
                continue
            if target["type"] == 8:  # SHT_NOBITS cannot hold non-R_ARM_NONE relocations
                errs.append(
                    f"{rel_name} ({s['name']}): non-R_ARM_NONE reloc {SUPPORTED_ARM_RELOCS[r_type]} targeting SHT_NOBITS section {target['name']} at +0x{r_offset:x}"
                )
                continue
            if r_sym >= len(syms):
                errs.append(f"{rel_name} ({s['name']}): sym index {r_sym} out of bounds")
                continue
            sym = syms[r_sym]
            if sym["shndx"] == 0 and sym["bind"] != STB_WEAK and sym["name"] not in resolved_exports:
                errs.append(f"{rel_name} ({s['name']}): unresolved reloc target symbol '{sym['name']}'")
            if r_offset + 4 > target["size"]:
                errs.append(f"{rel_name} ({s['name']}): r_offset 0x{r_offset:x}+4 exceeds target {target['name']} size 0x{target['size']:x}")
                continue
            if r_type in (28, 29, 42, 43, 44) and (r_offset & 3) != 0:
                errs.append(f"{rel_name} ({s['name']}): unaligned {SUPPORTED_ARM_RELOCS[r_type]} at 0x{r_offset:x}")
                continue
            if target["offset"] + r_offset + 4 > len(data):
                errs.append(
                    f"{rel_name} ({s['name']}): target {target['name']} file slice +0x{r_offset:x}+4 exceeds ELF size"
                )
                continue
            # Inspect instruction word for executable code relocations
            insn = struct.unpack_from("<I", data, target["offset"] + r_offset)[0]
            if r_type in (28, 29):  # R_ARM_CALL / R_ARM_JUMP24
                if not (target["flags"] & SHF_EXECINSTR):
                    errs.append(f"{rel_name} ({s['name']}): {SUPPORTED_ARM_RELOCS[r_type]} in non-exec section {target['name']}")
                elif (insn & 0x0E000000) != 0x0A000000:
                    errs.append(f"{rel_name} ({s['name']}): invalid B/BL/BLX insn 0x{insn:08x} for {SUPPORTED_ARM_RELOCS[r_type]} at 0x{r_offset:x}")
            elif r_type == 43:  # R_ARM_MOVW_ABS_NC
                if (insn & 0x0FF00000) != 0x03000000:
                    errs.append(f"{rel_name} ({s['name']}): invalid MOVW insn 0x{insn:08x} at 0x{r_offset:x}")
            elif r_type == 44:  # R_ARM_MOVT_ABS
                if (insn & 0x0FF00000) != 0x03400000:
                    errs.append(f"{rel_name} ({s['name']}): invalid MOVT insn 0x{insn:08x} at 0x{r_offset:x}")

    # Cross-check relocation count against readelf -Wr on Tier 0 modules
    if readelf_bin and rel_name in TIER0_NEW_KOS and not errs:
        re_out = subprocess.check_output([readelf_bin, "-Wr", str(ko_path)], text=True, errors="replace")
        re_cnt = 0
        in_alloc_rel = False
        alloc_rel_secs = {s["name"] for s in sections if s["type"] == 9 and s["info"] < len(sections) and (sections[s["info"]]["flags"] & SHF_ALLOC)}
        for line in re_out.splitlines():
            m = re.match(r"^Relocation section '([^']+)'", line)
            if m:
                in_alloc_rel = m.group(1) in alloc_rel_secs
                continue
            if in_alloc_rel and re.match(r"^[0-9a-f]{8}\s+[0-9a-f]{8}\s+R_ARM_", line):
                re_cnt += 1
        if re_cnt != reloc_total:
            errs.append(f"{rel_name}: readelf -Wr reloc count ({re_cnt}) != ELF32 parser ({reloc_total})")

    return reloc_total, errs


def run_gate2(
    readelf_bin: str,
    rootfs_dir: Path,
    vmlinux_path: Path,
    symvers_path: Path,
    baseline_ko_rels: Set[str],
) -> dict:
    errors: List[str] = []
    ko_files = sorted(rootfs_dir.rglob("*.ko"))
    ko_rels = {str(p.relative_to(rootfs_dir)) for p in ko_files}
    expected_rels = baseline_ko_rels | TIER0_NEW_KOS

    if len(ko_files) != 139:
        errors.append(f"Gate 2: expected 139 .ko files in rootfs, found {len(ko_files)}")
    missing_kos = sorted(expected_rels - ko_rels)
    extra_kos = sorted(ko_rels - expected_rels)
    if missing_kos:
        errors.append(f"Gate 2: missing expected .ko files: {missing_kos[:10]}")
    if extra_kos:
        errors.append(f"Gate 2: unexpected extra .ko files: {extra_kos[:10]}")

    # Check vmlinux UTS_RELEASE banner
    vmlinux_bytes = vmlinux_path.read_bytes()
    if f"Linux version {EXPECTED_UTS_RELEASE} ".encode("ascii") not in vmlinux_bytes:
        errors.append(f"Gate 2: vmlinux missing 'Linux version {EXPECTED_UTS_RELEASE} ' banner")

    # Parse vmlinux __ksymtab + cross-check Module.symvers
    _, vm_non_gpl, vm_gpl = parse_elf_ksymtab(readelf_bin, vmlinux_path)
    symvers_map: Dict[str, str] = {}
    for line in symvers_path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.strip().split("\t")
        if len(parts) >= 4:
            symvers_map[parts[1]] = parts[3]

    if set(symvers_map.keys()) != (vm_non_gpl | vm_gpl):
        errors.append(
            f"Gate 2: vmlinux __ksymtab ({len(vm_non_gpl) + len(vm_gpl)}) != Module.symvers ({len(symvers_map)})"
        )

    # Check modules.dep contains all 3 Tier 0 modules
    moddep_path = rootfs_dir / "lib/modules/4.19.294/modules.dep"
    if not moddep_path.is_file():
        errors.append("Gate 2: missing lib/modules/4.19.294/modules.dep")
    else:
        moddep_lines = set(moddep_path.read_text(encoding="utf-8", errors="replace").splitlines())
        for key in TIER0_DEP_KEYS:
            if not any(ln.startswith(key) for ln in moddep_lines):
                errors.append(f"Gate 2: modules.dep missing entry '{key}'")

    # Scan all 139 .ko modules
    ko_meta = []
    ko_exp_non_gpl: Dict[str, str] = {}
    ko_exp_gpl: Dict[str, str] = {}
    vermagic_ok = 0

    for ko in ko_files:
        rel = str(ko.relative_to(rootfs_dir))
        undef, e_non, e_gpl = parse_elf_ksymtab(readelf_bin, ko)
        mi = get_modinfo(readelf_bin, ko)
        vm = mi.get("vermagic", [""])[0]
        lic = mi.get("license", ["<none>"])[0]
        if vm == EXPECTED_VERMAGIC:
            vermagic_ok += 1
        else:
            errors.append(f"Gate 2: {rel} vermagic={vm!r} != {EXPECTED_VERMAGIC!r}")
        ko_meta.append({
            "path": ko,
            "rel": rel,
            "undef": undef,
            "license": lic,
            "gpl_ok": lic in GPL_COMPATIBLE_LICENSES,
        })
        for s in e_non:
            ko_exp_non_gpl[s] = rel
        for s in e_gpl:
            ko_exp_gpl[s] = rel

    all_exports = vm_non_gpl | vm_gpl | set(ko_exp_non_gpl.keys()) | set(ko_exp_gpl.keys())
    missing_syms: List[Tuple[str, str]] = []
    gpl_violations: List[Tuple[str, str, str]] = []
    total_undef_edges = 0
    total_relocs = 0
    reloc_errors: List[str] = []

    for m in ko_meta:
        for sym in m["undef"]:
            total_undef_edges += 1
            if sym in vm_non_gpl or sym in ko_exp_non_gpl:
                continue
            elif sym in vm_gpl or sym in ko_exp_gpl:
                if not m["gpl_ok"]:
                    gpl_violations.append((m["rel"], m["license"], sym))
            else:
                missing_syms.append((m["rel"], sym))

        nrel, rerrs = verify_arm32_relocations(m["path"], m["rel"], all_exports, readelf_bin)
        total_relocs += nrel
        reloc_errors.extend(rerrs)

    if missing_syms:
        errors.append(f"Gate 2: {len(missing_syms)} unresolved SHN_UNDEF symbols (first 10: {missing_syms[:10]})")
    if gpl_violations:
        errors.append(f"Gate 2: {len(gpl_violations)} GPL license violations (first 10: {gpl_violations[:10]})")
    if reloc_errors:
        errors.extend([f"Gate 2 reloc: {e}" for e in reloc_errors[:20]])

    return {
        "pass": len(errors) == 0,
        "ko_count": len(ko_files),
        "vermagic_matches": vermagic_ok,
        "vmlinux_exports": len(vm_non_gpl) + len(vm_gpl),
        "ko_inter_exports": len(set(ko_exp_non_gpl) | set(ko_exp_gpl)),
        "total_undef_edges": total_undef_edges,
        "missing_symbols": len(missing_syms),
        "gpl_violations": len(gpl_violations),
        "arm32_relocations_checked": total_relocs,
        "arm32_relocation_errors": len(reloc_errors),
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# Gate 3: boot.itb 6-node/5-node 0-diff + LZMA + vmlinux.bin + FITS + pkgtb budget
# ---------------------------------------------------------------------------
def fdtget_bytes(fdtget_bin: str, fit_path: Path, node: str, prop: str) -> bytes:
    raw = subprocess.check_output([fdtget_bin, "-t", "bx", str(fit_path), node, prop], text=True).split()
    return bytes(int(tok, 16) for tok in raw)


def fdtget_str(fdtget_bin: str, fit_path: Path, node: str, prop: str) -> str:
    return subprocess.check_output([fdtget_bin, str(fit_path), node, prop], text=True).strip()


def fdtget_u32(fdtget_bin: str, fit_path: Path, node: str, prop: str) -> int:
    val = subprocess.check_output([fdtget_bin, "-t", "x", str(fit_path), node, prop], text=True).strip().split()[0]
    return int(val, 16)


def run_gate3(
    pkgtb_path: Path,
    baseline_boot_itb: Path,
    key_pem: Path,
    expected_kpatch: str,
    extracted_boot: Path,
    extracted_rootfs: Path,
    tmpdir: Path,
) -> dict:
    errors: List[str] = []
    dumpimage = find_tool("dumpimage")
    fdtget = find_tool("fdtget")
    xz = find_tool("xz")
    openssl = find_tool("openssl")

    pkgtb_bytes = pkgtb_path.stat().st_size
    pkgtb_margin = MAX_PKGTB_BYTES - pkgtb_bytes
    if pkgtb_bytes >= MAX_PKGTB_BYTES:
        errors.append(f"Gate 3: .pkgtb size {pkgtb_bytes} >= {MAX_PKGTB_BYTES} (64 MiB limit)")
    if pkgtb_margin < MIN_PKGTB_MARGIN:
        errors.append(f"Gate 3: .pkgtb margin {pkgtb_margin} < {MIN_PKGTB_MARGIN} (5.5 MiB minimum)")

    # httpd hardcoded offset 82..83 == 00 03 and offset 92 == "BT10\0"
    with pkgtb_path.open("rb") as fh:
        hdr128 = fh.read(128)
    if len(hdr128) < 97:
        errors.append("Gate 3: .pkgtb shorter than 97 bytes")
    else:
        if hdr128[82:84] != b"\x00\x03":
            errors.append(f"Gate 3: .pkgtb[82:84] expected 0003 (httpd FDT_PROP), got {hdr128[82:84].hex()}")
        if hdr128[92:97] != b"BT10\x00":
            errors.append(f"Gate 3: .pkgtb[92:97] expected b'BT10\\x00' (httpd description), got {hdr128[92:97]!r}")

    # Verify outer hash-1 SHA-256 for bootfs & rootfs
    for node, img_p, label in (
        ("/images/bootfs_6766_a0+/hash-1", extracted_boot, "bootfs_6766_a0+"),
        ("/images/nand_squashfs/hash-1", extracted_rootfs, "nand_squashfs"),
    ):
        try:
            algo = fdtget_str(fdtget, pkgtb_path, node, "algo")
            dtb_hash = fdtget_bytes(fdtget, pkgtb_path, node, "value").hex()
            actual_hash = sha256_file(img_p)
            if algo != "sha256" or dtb_hash != actual_hash:
                errors.append(f"Gate 3: outer {label} hash-1 mismatch (algo={algo}, dtb={dtb_hash}, actual={actual_hash})")
        except Exception as exc:
            errors.append(f"Gate 3: outer {label} hash-1 check error: {exc}")

    # Inner boot.itb 6 images + 6 configs + ident_1..4
    expected_images = ["atf", "uboot", "fdt_uboot", "kernel", "fdt_96766", "fdt_BT10"]
    expected_configs = ["conf_uboot", "conf_linux", "conf_lx_96766", "conf_ub_96766", "conf_lx_BT10", "conf_ub_BT10"]
    try:
        imgs = subprocess.check_output([fdtget, "-l", str(extracted_boot), "/images"], text=True).split()
        cfgs = subprocess.check_output([fdtget, "-l", str(extracted_boot), "/configurations"], text=True).split()
        def_cfg = fdtget_str(fdtget, extracted_boot, "/configurations", "default")
        if imgs != expected_images:
            errors.append(f"Gate 3: boot.itb images {imgs} != {expected_images}")
        if cfgs != expected_configs:
            errors.append(f"Gate 3: boot.itb configs {cfgs} != {expected_configs}")
        if def_cfg != "conf_uboot":
            errors.append(f"Gate 3: boot.itb default config expected 'conf_uboot', got {def_cfg!r}")
        for idx_id in range(1, 5):
            try:
                _ = fdtget_str(fdtget, extracted_boot, "/", f"ident_{idx_id}")
            except subprocess.CalledProcessError:
                errors.append(f"Gate 3: boot.itb missing /ident_{idx_id}")
    except Exception as exc:
        errors.append(f"Gate 3: boot.itb FDT structure inspection failed: {exc}")

    # Extract all 6 nodes, verify hash-1 on 6/6 and 0-diff vs baseline on 0,1,2,4,5
    first_data_pos = None
    kernel_lzma_path = tmpdir / "boot_node_3_kernel.lzma"
    for idx, name in enumerate(expected_images):
        node_out = kernel_lzma_path if idx == 3 else (tmpdir / f"boot_node_{idx}_{name}.bin")
        try:
            subprocess.run([dumpimage, "-T", "flat_dt", "-p", str(idx), "-o", str(node_out), str(extracted_boot)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            algo = fdtget_str(fdtget, extracted_boot, f"/images/{name}/hash-1", "algo")
            dtb_sha = fdtget_bytes(fdtget, extracted_boot, f"/images/{name}/hash-1", "value").hex()
            act_sha = sha256_file(node_out)
            if algo != "sha256" or dtb_sha != act_sha:
                errors.append(f"Gate 3: boot.itb node {name} hash-1 mismatch")
            pos = fdtget_u32(fdtget, extracted_boot, f"/images/{name}", "data-position")
            if first_data_pos is None or pos < first_data_pos:
                first_data_pos = pos
            if idx != 3:
                base_out = tmpdir / f"base_node_{idx}_{name}.bin"
                subprocess.run([dumpimage, "-T", "flat_dt", "-p", str(idx), "-o", str(base_out), str(baseline_boot_itb)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if node_out.read_bytes() != base_out.read_bytes():
                    errors.append(f"Gate 3: boot.itb immutable node[{idx}] ({name}) differs from baseline!")
        except Exception as exc:
            errors.append(f"Gate 3: boot.itb node[{idx}] ({name}) check failed: {exc}")

    # Kernel node metadata, LZMA 13-byte header, decompress, size limit, banner
    vmlinux_bin_size = 0
    kernel_lzma_size = kernel_lzma_path.stat().st_size if kernel_lzma_path.is_file() else 0
    try:
        k_type = fdtget_str(fdtget, extracted_boot, "/images/kernel", "type")
        k_os = fdtget_str(fdtget, extracted_boot, "/images/kernel", "os")
        k_arch = fdtget_str(fdtget, extracted_boot, "/images/kernel", "arch")
        k_comp = fdtget_str(fdtget, extracted_boot, "/images/kernel", "compression")
        k_load = fdtget_u32(fdtget, extracted_boot, "/images/kernel", "load")
        k_entry = fdtget_u32(fdtget, extracted_boot, "/images/kernel", "entry")
        if (k_type, k_os, k_arch, k_comp, k_load, k_entry) != ("kernel", "linux", "arm", "lzma", EXPECTED_KERNEL_LOAD, EXPECTED_KERNEL_LOAD):
            errors.append(f"Gate 3: kernel FDT attrs mismatch: {(k_type, k_os, k_arch, k_comp, hex(k_load), hex(k_entry))}")

        klzma = kernel_lzma_path.read_bytes()
        if klzma[:13] != EXPECTED_LZMA_HDR:
            errors.append(f"Gate 3: kernel LZMA 13B header {klzma[:13].hex()} != {EXPECTED_LZMA_HDR.hex()}")
        vmlinux_bin = subprocess.check_output([xz, "-dc", "--format=lzma", str(kernel_lzma_path)])
        vmlinux_bin_size = len(vmlinux_bin)
        if vmlinux_bin_size > MAX_VMLINUX_BIN_BYTES:
            errors.append(f"Gate 3: vmlinux.bin size {vmlinux_bin_size} > {MAX_VMLINUX_BIN_BYTES} (bootm_load_os overwrite limit)")
        if b"Linux version 4.19.294 (root@asus)" not in vmlinux_bin:
            errors.append("Gate 3: decompressed vmlinux.bin missing 'Linux version 4.19.294 (root@asus)'")
        if expected_kpatch and expected_kpatch.encode("ascii") not in vmlinux_bin:
            errors.append(f"Gate 3: decompressed vmlinux.bin missing expected kpatch banner '{expected_kpatch}'")
    except Exception as exc:
        errors.append(f"Gate 3: kernel LZMA/banner check failed: {exc}")

    # FITS RSA-2048 PSS-SHA256 verification
    fits_verified = False
    boot_bytes = extracted_boot.read_bytes()
    if len(boot_bytes) < 272 or boot_bytes[:4] != b"\xd0\x0d\xfe\xed":
        errors.append("Gate 3: boot.itb missing FDT magic 0xd00dfeed")
    else:
        totalsize = struct.unpack(">I", boot_bytes[4:8])[0]
        if totalsize + 260 > len(boot_bytes):
            errors.append(f"Gate 3: boot.itb totalsize={totalsize} out of range")
        elif boot_bytes[totalsize : totalsize + 4] != b"STIF":
            errors.append(f"Gate 3: boot.itb[{totalsize}:{totalsize+4}] expected b'STIF', got {boot_bytes[totalsize:totalsize+4]!r}")
        else:
            if first_data_pos is None or totalsize + 260 > first_data_pos:
                errors.append(f"Gate 3: FITS signature overlaps first payload (totalsize+260={totalsize+260}, first_data_pos={first_data_pos})")
            else:
                pad_slice = boot_bytes[totalsize + 260 : first_data_pos]
                if any(b != 0 for b in pad_slice):
                    errors.append(f"Gate 3: non-zero padding between FITS signature and first_data_pos (0x{first_data_pos:x})")

            hdr_f = tmpdir / "fits_hdr.bin"
            sig_f = tmpdir / "fits_sig.bin"
            pub_f = tmpdir / "krot_pub.pem"
            hdr_f.write_bytes(boot_bytes[:totalsize])
            sig_f.write_bytes(boot_bytes[totalsize + 4 : totalsize + 260])
            subprocess.run([openssl, "rsa", "-in", str(key_pem), "-pubout", "-out", str(pub_f)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            ver = subprocess.run(
                [
                    openssl, "dgst", "-verify", str(pub_f), "-sha256",
                    "-sigopt", "rsa_padding_mode:pss",
                    "-sigopt", "rsa_pss_saltlen:-1",
                    "-signature", str(sig_f), str(hdr_f),
                ],
                capture_output=True,
                text=True,
            )
            if ver.returncode == 0 and "Verified OK" in ver.stdout:
                fits_verified = True
            else:
                errors.append(f"Gate 3: FITS RSA-PSS verify failed (rc={ver.returncode}, out={ver.stdout.strip()}, err={ver.stderr.strip()})")

    return {
        "pass": len(errors) == 0,
        "pkgtb_bytes": pkgtb_bytes,
        "pkgtb_margin_bytes": pkgtb_margin,
        "kernel_lzma_bytes": kernel_lzma_size,
        "vmlinux_bin_bytes": vmlinux_bin_size,
        "vmlinux_bin_margin_bytes": MAX_VMLINUX_BIN_BYTES - vmlinux_bin_size if vmlinux_bin_size else 0,
        "fits_verified": fits_verified,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# Gate 4: Frozen source redlines 0-diff + 136 baseline .ko 0-diff
# ---------------------------------------------------------------------------
def _git_blob_oid(data: bytes, use_sha256: bool) -> str:
    hdr = f"blob {len(data)}\0".encode("ascii")
    h = hashlib.sha256() if use_sha256 else hashlib.sha1()
    h.update(hdr)
    h.update(data)
    return h.hexdigest()


def _parse_git_name_status(repo_root: Path, git_args: List[str]) -> List[Tuple[str, str]]:
    out = subprocess.check_output(["git", "-C", str(repo_root)] + git_args)
    items: List[Tuple[str, str]] = []
    parts = out.split(b"\0")
    i = 0
    while i < len(parts):
        if not parts[i]:
            i += 1
            continue
        st = parts[i].decode("ascii", "replace")
        if st.startswith(("R", "C")):
            if i + 2 >= len(parts):
                break
            items.append(("D", parts[i + 1].decode("utf-8", "surrogateescape")))
            items.append(("A", parts[i + 2].decode("utf-8", "surrogateescape")))
            i += 3
        else:
            if i + 1 >= len(parts):
                break
            items.append((st[0], parts[i + 1].decode("utf-8", "surrogateescape")))
            i += 2
    return items


def is_frozen_path(p: str) -> bool:
    if p in FROZEN_EXEMPT_202625:
        return False
    if p in FROZEN_EXACT:
        return True
    return any(p.startswith(pref) for pref in FROZEN_PREFIXES)


def run_gate4(
    repo_root: Path,
    base_ref: str,
    source_mode: str,
    rootfs_dir: Path,
    baseline_rootfs_dir: Path,
) -> dict:
    errors: List[str] = []
    frozen_hits: List[str] = []

    # Resolve base_ref (fallback to 57c90e072eec if branch name isn't present in detached clone)
    rev_check = subprocess.run(["git", "-C", str(repo_root), "rev-parse", "--verify", f"{base_ref}^{{commit}}"], capture_output=True)
    if rev_check.returncode != 0:
        errors.append(f"Gate 4: base-ref '{base_ref}' not resolvable in {repo_root}")
    else:
        changed: Dict[str, str] = {}
        for st, p in _parse_git_name_status(repo_root, ["diff", "-z", "--name-status", f"{base_ref}..HEAD"]):
            changed[p] = st

        if source_mode == "worktree":
            # Build case-collision map from HEAD to ignore the 83 APFS/NTFS sibling overwrites
            tree_out = subprocess.check_output(["git", "-C", str(repo_root), "ls-tree", "-r", "-z", "HEAD"])
            by_lower: Dict[str, List[str]] = {}
            blob_of: Dict[str, str] = {}
            for entry in tree_out.split(b"\0"):
                if not entry:
                    continue
                meta, path_b = entry.split(b"\t", 1)
                sha = meta.decode("ascii").split()[2]
                path = path_b.decode("utf-8", "surrogateescape")
                blob_of[path] = sha
                by_lower.setdefault(path.lower(), []).append(path)
            case_siblings = {p: [s for s in g if s != p] for g in by_lower.values() if len(g) > 1 for p in g}
            use_sha256 = any(len(s) == 64 for s in blob_of.values())

            for st, p in _parse_git_name_status(repo_root, ["diff", "-z", "--name-status", "HEAD"]):
                if st == "M" and p in case_siblings:
                    disk = repo_root / p
                    if disk.is_file() and not disk.is_symlink():
                        oid = _git_blob_oid(disk.read_bytes(), use_sha256)
                        if any(oid == blob_of.get(sib) for sib in case_siblings[p]):
                            continue
                changed[p] = st

            untracked = subprocess.check_output(["git", "-C", str(repo_root), "ls-files", "-z", "--others", "--exclude-standard"])
            for pb in untracked.split(b"\0"):
                if pb:
                    p = pb.decode("utf-8", "surrogateescape")
                    if p not in blob_of:
                        changed[p] = "A"

        for p, st in sorted(changed.items()):
            if is_frozen_path(p):
                frozen_hits.append(f"[{st}] {p}")
        if frozen_hits:
            errors.append(f"Gate 4: frozen redline path(s) modified ({len(frozen_hits)}): {frozen_hits[:10]}")

    # Compare all 136 baseline .ko files byte-for-byte
    base_kos = {str(p.relative_to(baseline_rootfs_dir)): p for p in sorted(baseline_rootfs_dir.rglob("*.ko"))}
    new_kos = {str(p.relative_to(rootfs_dir)): p for p in sorted(rootfs_dir.rglob("*.ko"))}
    if len(base_kos) != 136:
        errors.append(f"Gate 4: baseline rootfs expected 136 .ko, found {len(base_kos)}")

    ko_zero_diff = 0
    ko_diffs = []
    for rel, bp in sorted(base_kos.items()):
        np = new_kos.get(rel)
        if np is None:
            ko_diffs.append(f"MISSING:{rel}")
            continue
        if sha256_file(bp) == sha256_file(np):
            ko_zero_diff += 1
        else:
            ko_diffs.append(f"DIFF:{rel}")
    if ko_diffs:
        errors.append(f"Gate 4: baseline .ko mismatch ({len(ko_diffs)}): {ko_diffs[:10]}")

    extra_non_tier0 = sorted(set(new_kos.keys()) - set(base_kos.keys()) - TIER0_NEW_KOS)
    if extra_non_tier0:
        errors.append(f"Gate 4: non-allowlisted extra .ko in rootfs: {extra_non_tier0}")

    return {
        "pass": len(errors) == 0,
        "frozen_source_violations": len(frozen_hits),
        "baseline_ko_zero_diff": ko_zero_diff,
        "baseline_ko_total": len(base_kos),
        "extra_non_allowlisted_ko": extra_non_tier0,
        "errors": errors,
    }


def _expand_paths(items: Optional[List[str]]) -> List[Path]:
    out: List[Path] = []
    for item in items or []:
        for part in item.split(","):
            part = part.strip()
            if part:
                out.append(Path(part))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="BT10 asus-2026.22 4-gate KABI/ELF/FIT/Redline guard.")
    ap.add_argument("--pkgtb", required=True, help="Path to built .pkgtb firmware image")
    ap.add_argument("--baseline-boot-itb", required=True, help="Path to baseline boot.itb")
    ap.add_argument("--baseline-rootfs", required=True, help="Path to baseline rootfs-template dir or rootfs.img")
    ap.add_argument("--vmlinux", required=True, help="Path to patched unstripped vmlinux")
    ap.add_argument("--module-symvers", required=True, help="Path to patched Module.symvers")
    ap.add_argument("--baseline-dwarf", action="append", required=True, help="Baseline DWARF ELF/obj path(s) (repeatable or comma-separated)")
    ap.add_argument("--patched-dwarf", action="append", required=True, help="Patched DWARF ELF/obj path(s) (repeatable or comma-separated)")
    ap.add_argument("--repo-root", required=True, help="Path to git repository root")
    ap.add_argument("--base-ref", default="fix/asus-2026.21", help="Git ref of asus-2026.21 baseline")
    ap.add_argument("--key-pem", required=True, help="Path to GEN3/Krot-fld.pem")
    ap.add_argument("--toolchain-bin", default=None, help="Path to ARM cross-toolchain bin directory")
    ap.add_argument("--source-mode", choices=["head", "worktree"], default="head")
    ap.add_argument("--expected-kpatch", default="bt10-2026.22-p161")
    ap.add_argument("--json-report", default=None, help="Optional JSON output report path")
    args = ap.parse_args()

    try:
        readelf_bin = resolve_readelf(args.toolchain_bin)
        dumpimage = find_tool("dumpimage")
        unsquashfs = find_tool("unsquashfs")
        _ = find_tool("fdtget")
        _ = find_tool("xz")
        _ = find_tool("openssl")
        _ = find_tool("git")
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    pkgtb_path = Path(args.pkgtb)
    base_boot_path = Path(args.baseline_boot_itb)
    base_rootfs_in = Path(args.baseline_rootfs)
    vmlinux_path = Path(args.vmlinux)
    symvers_path = Path(args.module_symvers)
    base_dwarf_paths = _expand_paths(args.baseline_dwarf)
    patch_dwarf_paths = _expand_paths(args.patched_dwarf)
    repo_root = Path(args.repo_root)
    key_pem = Path(args.key_pem)

    required_files = [pkgtb_path, base_boot_path, vmlinux_path, symvers_path, key_pem] + base_dwarf_paths + patch_dwarf_paths
    for rf in required_files:
        if not rf.is_file():
            print(f"ERROR: required input file missing: {rf}", file=sys.stderr)
            return 2
    if not base_rootfs_in.exists() or not repo_root.is_dir():
        print(f"ERROR: baseline-rootfs or repo-root missing", file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory(prefix="bt10_kabi_guard_") as td:
        tmp = Path(td)
        ext_boot = tmp / "boot.itb"
        ext_rootfs_img = tmp / "rootfs.img"
        ext_rootfs_dir = tmp / "rootfs"

        # Extract boot.itb and rootfs.img from pkgtb once for Gates 2, 3, 4
        r0 = subprocess.run([dumpimage, "-T", "flat_dt", "-p", "0", "-o", str(ext_boot), str(pkgtb_path)], capture_output=True, text=True)
        r1 = subprocess.run([dumpimage, "-T", "flat_dt", "-p", "1", "-o", str(ext_rootfs_img), str(pkgtb_path)], capture_output=True, text=True)
        if r0.returncode != 0 or r1.returncode != 0:
            print(f"ERROR: dumpimage failed unpacking {pkgtb_path}: {r0.stderr} {r1.stderr}", file=sys.stderr)
            return 12
        r2 = subprocess.run([unsquashfs, "-no-xattrs", "-d", str(ext_rootfs_dir), str(ext_rootfs_img)], capture_output=True, text=True)
        if r2.returncode != 0:
            print(f"ERROR: unsquashfs failed on rootfs.img: {r2.stderr}", file=sys.stderr)
            return 12

        if base_rootfs_in.is_dir():
            base_rootfs_dir = base_rootfs_in
        else:
            base_rootfs_dir = tmp / "baseline_rootfs"
            r3 = subprocess.run([unsquashfs, "-no-xattrs", "-d", str(base_rootfs_dir), str(base_rootfs_in)], capture_output=True, text=True)
            if r3.returncode != 0:
                print(f"ERROR: unsquashfs failed on baseline rootfs.img: {r3.stderr}", file=sys.stderr)
                return 2

        baseline_ko_rels = {str(p.relative_to(base_rootfs_dir)) for p in base_rootfs_dir.rglob("*.ko")}

        g1 = run_gate1(readelf_bin, base_dwarf_paths, patch_dwarf_paths)
        g2 = run_gate2(readelf_bin, ext_rootfs_dir, vmlinux_path, symvers_path, baseline_ko_rels)
        g3 = run_gate3(pkgtb_path, base_boot_path, key_pem, args.expected_kpatch, ext_boot, ext_rootfs_img, tmp)
        g4 = run_gate4(repo_root, args.base_ref, args.source_mode, ext_rootfs_dir, base_rootfs_dir)

    failed_gates = []
    if not g1["pass"]:
        failed_gates.append(10)
    if not g2["pass"]:
        failed_gates.append(11)
    if not g3["pass"]:
        failed_gates.append(12)
    if not g4["pass"]:
        failed_gates.append(13)

    if not failed_gates:
        rc = 0
    elif len(failed_gates) == 1:
        rc = failed_gates[0]
    else:
        rc = 14

    report = {
        "status": "PASS" if rc == 0 else "FAIL",
        "exit_code": rc,
        "gate1_dwarf_57": g1,
        "gate2_ko139_relocs": g2,
        "gate3_fit_fits_lzma": g3,
        "gate4_redlines_ko136": g4,
    }

    if args.json_report:
        rp = Path(args.json_report)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(
        f"KABI-GUARD status={report['status']} exit_code={rc}\n"
        f"  Gate 1 (DWARF 57 structs + rate_sample/tc_fq): {'PASS' if g1['pass'] else 'FAIL'} "
        f"({g1['structs_zero_diff']}/{g1['structs_total']} 0-diff, rate_sample={g1['rate_sample_ok']}, tc_fq={g1['tc_fq_qd_stats_ok']})\n"
        f"  Gate 2 (139 .ko closure + ARM32 relocs):       {'PASS' if g2['pass'] else 'FAIL'} "
        f"(kos={g2['ko_count']}, vermagic={g2['vermagic_matches']}/{g2['ko_count']}, "
        f"missing={g2['missing_symbols']}, gpl_viol={g2['gpl_violations']}, "
        f"relocs={g2['arm32_relocations_checked']}, reloc_err={g2['arm32_relocation_errors']})\n"
        f"  Gate 3 (boot.itb + LZMA + FITS + pkgtb):       {'PASS' if g3['pass'] else 'FAIL'} "
        f"(pkgtb={g3['pkgtb_bytes']} B, margin={g3['pkgtb_margin_bytes']} B, "
        f"vmlinux.bin={g3['vmlinux_bin_bytes']} B [margin={g3['vmlinux_bin_margin_bytes']} B], "
        f"lzma={g3['kernel_lzma_bytes']} B, FITS_verified={g3['fits_verified']})\n"
        f"  Gate 4 (frozen redlines + 136 .ko 0-diff):     {'PASS' if g4['pass'] else 'FAIL'} "
        f"(frozen_src_viol={g4['frozen_source_violations']}, "
        f"baseline_ko_0diff={g4['baseline_ko_zero_diff']}/{g4['baseline_ko_total']})"
    )
    if rc != 0:
        for gname, gdata in (("Gate 1", g1), ("Gate 2", g2), ("Gate 3", g3), ("Gate 4", g4)):
            for e in gdata["errors"]:
                print(f"  ERROR [{gname}]: {e}", file=sys.stderr)
    return rc


if __name__ == "__main__":
    sys.exit(main())
