#!/usr/bin/env python3
"""Comprehensive regression & adversarial test suite for BT10 asus-2026.21 Stage 2.

Covers Track 1 (P0-HW-1), Track 2 (P0-HW-2), and Track 3 (P1-HW-3) by compiling
and executing real production C slices and headers under both normal and strict
ASan/UBSan (and LSan on Linux) modes, plus POSIX shell execution checks.
"""
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess as sp
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
RC = ROOT / "asuswrt/release/src/router/rc"
SHARED = ROOT / "asuswrt/release/src/router/shared"
ADGUARD = ROOT / "asuswrt/release/src/router/adguardhome"
WLINC = ROOT / "asuswrt/release/src-rt-5.04behnd.4916/router-sysdep/wlan/scripts/wlinc.sh"
CC = os.environ.get("CC", "cc")


def slice_between(text: str, start: str, end: str) -> str:
    i = text.index(start)
    j = text.index(end, i + len(start))
    return text[i:j]


def probe_sanitizers():
    if os.environ.get("BT10_NO_SAN") == "1":
        return []
    modes = []
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "probe.c"
        exe = Path(td) / "probe"
        src.write_text("int main(void){return 0;}\n", encoding="utf-8")
        flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"]
        if platform.system() == "Linux":
            flags.append("-fsanitize=leak")
        r = sp.run([CC, *flags, str(src), "-o", str(exe)], capture_output=True, text=True)
        if r.returncode == 0:
            rr = sp.run([str(exe)], capture_output=True, text=True)
            if rr.returncode == 0:
                modes.append("strict")
    return modes


def compile_and_run(work: Path, name: str, code: str, extra_cflags=None, extra_ldflags=None, sanitizer_mode="normal"):
    tag = f"{name}_{sanitizer_mode}"
    src = work / f"{tag}.c"
    exe = work / tag
    src.write_text(code, encoding="utf-8")
    cmd = [
        CC, "-std=gnu11", "-O1", "-g",
        "-Wall", "-Wextra", "-Werror=implicit-function-declaration",
        "-Wno-unused-function", "-Wno-unused-parameter",
    ]
    if sanitizer_mode == "strict":
        cmd += ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"]
        if platform.system() == "Linux":
            cmd.append("-fsanitize=leak")
    if extra_cflags:
        cmd += list(extra_cflags)
    cmd += [str(src), "-o", str(exe)]
    if extra_ldflags:
        cmd += list(extra_ldflags)
    r = sp.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise AssertionError(
            f"Compile failed for {tag}:\nCMD: {' '.join(cmd)}\nSTDERR:\n{r.stderr}"
        )
    run_dir = work / f"run_{tag}"
    if run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True)
    env = dict(os.environ)
    if sanitizer_mode == "strict":
        if platform.system() == "Linux":
            env["ASAN_OPTIONS"] = "detect_leaks=1:abort_on_error=1"
        else:
            env["ASAN_OPTIONS"] = "abort_on_error=1"
        env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
    rr = sp.run([str(exe)], cwd=run_dir, env=env, capture_output=True, text=True, timeout=60)
    if rr.returncode != 0:
        raise AssertionError(
            f"Run failed for {tag} (rc={rr.returncode}):\nSTDOUT:\n{rr.stdout}\nSTDERR:\n{rr.stderr}"
        )
    return rr.stdout


# ============================================================================
# Track 1 (P0-HW-1): Version, hooks, wlif_utils_ax BH STA policy, CAP/RE diag
# ============================================================================
def test_track1_static():
    ver = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert ver == "asus-2026.21", f"Expected VERSION=asus-2026.21, got {ver!r}"
    ext = sp.check_output(
        [sys.executable, str(ROOT / "tools/bt10-version.py"), "extendno"], text=True
    ).strip()
    assert ext == "39437-sb11410-asus-2026.21", f"Unexpected extendno: {ext!r}"

    shared_h = (SHARED / "shared.h").read_text(encoding="utf-8", errors="ignore")
    assert "extern void bt10_converge_bh_sta_policy(void);" in shared_h

    wlif = (SHARED / "wlif_utils_ax.c").read_text(encoding="utf-8", errors="ignore")
    assert "bt10_converge_bh_sta_policy();" in wlif
    assert 'nvram_match("mld0_numlinks", "2")' in wlif

    lan = (RC / "lan.c").read_text(encoding="utf-8", errors="ignore")
    assert lan.count("bt10_converge_bh_sta_policy();") == 2, "lan.c must have 2 BH STA policy hooks (start_lan + restart_wireless)"
    assert 'nvram_match("bt10_wireless_profile", "2026.20")' in lan
    assert 'nvram_set("bt10_wireless_profile", "2026.20")' in lan

    wireless = (RC / "wireless.c").read_text(encoding="utf-8", errors="ignore")
    assert wireless.count("bt10_converge_bh_sta_policy();") == 1
    assert wireless.index("bt10_converge_bh_sta_policy();") < wireless.index("start_hapd_wpasupp(0);")

    rc_c = (RC / "rc.c").read_text(encoding="utf-8", errors="ignore")
    assert rc_c.count("bt10_converge_bh_sta_policy();") == 1
    assert rc_c.index("bt10_converge_bh_sta_policy();") < rc_c.index("start_hapd_wpasupp(2);")

    svc = (RC / "services.c").read_text(encoding="utf-8", errors="ignore")
    assert svc.count("bt10_converge_bh_sta_policy();") == 5, "services.c must have 5 BH STA policy hooks"
    print("PASS Track 1 static: VERSION, extendno, shared.h, 8 open entry hooks, bt10_wireless_profile=2026.20")


def test_track1_wlif_bh_policy(work: Path, modes):
    wlif = (SHARED / "wlif_utils_ax.c").read_text(encoding="utf-8", errors="ignore")
    bh_slice = slice_between(
        wlif,
        "static int bt10_rewrite_sta_priority_band(",
        "void _set_wl_mlo_config_by_model(",
    )
    code = f"""
#define BT10 1
#define RTCONFIG_MLO 1
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MODEL_BT10 99
#define MODEL_OTHER 77
#define safe_atoi(s) atoi(s)
#define MLO_API_DBG(...) ((void)0)
#ifndef __APPLE__
static size_t strlcpy(char *dst, const char *src, size_t siz) {{
    size_t len = strlen(src);
    if (siz) {{
        size_t copy = len >= siz ? siz - 1 : len;
        memcpy(dst, src, copy);
        dst[copy] = '\\0';
    }}
    return len;
}}
static size_t strlcat(char *dst, const char *src, size_t siz) {{
    size_t dlen = strlen(dst), slen = strlen(src);
    if (dlen < siz) {{
        size_t copy = siz - dlen - 1;
        if (slen < copy) copy = slen;
        memcpy(dst + dlen, src, copy);
        dst[dlen + copy] = '\\0';
    }}
    return dlen + slen;
}}
#endif
#define foreach(word, wordlist, next) \\
    for (next = &wordlist[strspn(wordlist, " ")], \\
         strncpy(word, next, sizeof(word)), \\
         word[strcspn(word, " ")] = '\\0', \\
         word[sizeof(word) - 1] = '\\0', \\
         next = strchr(next, ' '); \\
         strlen(word); \\
         next = next ? &next[strspn(next, " ")] : "", \\
         strncpy(word, next, sizeof(word)), \\
         word[strcspn(word, " ")] = '\\0', \\
         word[sizeof(word) - 1] = '\\0', \\
         next = strchr(next, ' '))

struct kv {{ char k[64]; char v[256]; int used; }};
static struct kv g_nv[64];
static int g_model = MODEL_BT10;
static int g_dpsr = 1;
static int g_commits = 0, g_sets = 0, g_unsets = 0;

static int get_model(void) {{ return g_model; }}
static int dpsr_mode(void) {{ return g_dpsr; }}
static char *nvram_get(const char *k) {{
    for (int i = 0; i < 64; i++)
        if (g_nv[i].used && !strcmp(g_nv[i].k, k)) return g_nv[i].v;
    return NULL;
}}
static char *nvram_safe_get(const char *k) {{
    char *v = nvram_get(k);
    return v ? v : "";
}}
static int nvram_get_int(const char *k) {{ return atoi(nvram_safe_get(k)); }}
static int nvram_match(const char *k, const char *v) {{ return !strcmp(nvram_safe_get(k), v); }}
static int nvram_set(const char *k, const char *v) {{
    g_sets++;
    for (int i = 0; i < 64; i++) {{
        if (g_nv[i].used && !strcmp(g_nv[i].k, k)) {{
            snprintf(g_nv[i].v, sizeof(g_nv[i].v), "%s", v);
            return 0;
        }}
    }}
    for (int i = 0; i < 64; i++) {{
        if (!g_nv[i].used) {{
            g_nv[i].used = 1;
            snprintf(g_nv[i].k, sizeof(g_nv[i].k), "%s", k);
            snprintf(g_nv[i].v, sizeof(g_nv[i].v), "%s", v);
            return 0;
        }}
    }}
    assert(0);
    return -1;
}}
static int nvram_unset(const char *k) {{
    g_unsets++;
    for (int i = 0; i < 64; i++)
        if (g_nv[i].used && !strcmp(g_nv[i].k, k)) g_nv[i].used = 0;
    return 0;
}}
static void nvram_commit(void) {{ g_commits++; }}
static char *find_in_list(const char *haystack, const char *needle) {{
    const char *p = haystack;
    size_t nlen = strlen(needle);
    if (!haystack || !needle || !nlen) return NULL;
    while (*p) {{
        while (*p == ' ' || *p == '\\t') p++;
        if (!*p) break;
        const char *end = p;
        while (*end && *end != ' ' && *end != '\\t') end++;
        if ((size_t)(end - p) == nlen && memcmp(p, needle, nlen) == 0)
            return (char *)(uintptr_t)p;
        p = end;
    }}
    return NULL;
}}

{bh_slice}

static void reset_nv(void) {{
    memset(g_nv, 0, sizeof(g_nv));
    g_model = MODEL_BT10;
    g_dpsr = 1;
    g_commits = g_sets = g_unsets = 0;
}}

int main(void) {{
    /* 1. CAP (re_mode=0): strictly ZERO writes */
    reset_nv();
    nvram_set("re_mode", "0");
    nvram_set("mld_enable", "1");
    nvram_set("wl_mlo_config", "0 1 -1 -1");
    nvram_set("sta_priority", "6 2 2 1 5 1 3 1 2 0 4 1");
    nvram_set("dpsr_wpasupp_ifnames", "wl0 wl1 wl2");
    g_sets = g_unsets = g_commits = 0;
    bt10_converge_bh_sta_policy();
    assert(g_sets == 0 && g_unsets == 0 && g_commits == 0);
    assert(!strcmp(nvram_safe_get("sta_priority"), "6 2 2 1 5 1 3 1 2 0 4 1"));
    assert(!strcmp(nvram_safe_get("dpsr_wpasupp_ifnames"), "wl0 wl1 wl2"));
    assert(nvram_get("wl2_ap_scan") == NULL);

    /* 2. RE 2-link active: rewrites 2G used->0, strips wl2, sets wl2_ap_scan=0, 0 commits */
    reset_nv();
    nvram_set("re_mode", "1");
    nvram_set("mld_enable", "1");
    nvram_set("wl_mlo_config", "0 1 -1 -1");
    nvram_set("wl_ifnames", "wl0 wl1 wl2");
    nvram_set("sta_ifnames", "wl0 wl1 wl2");
    nvram_set("sta_phy_ifnames", "wl0 wl1 wl2");
    nvram_set("sta_priority", "6 2 2 1 5 1 3 1 2 0 4 1");
    nvram_set("dpsr_wpasupp_ifnames", "wl0 wl1 wl2");
    g_sets = g_unsets = g_commits = 0;
    bt10_converge_bh_sta_policy();
    assert(g_commits == 0);
    assert(g_sets == 3 && g_unsets == 0);
    assert(!strcmp(nvram_safe_get("sta_priority"), "6 2 2 1 5 1 3 1 2 0 4 0"));
    assert(!strcmp(nvram_safe_get("dpsr_wpasupp_ifnames"), "wl0 wl1"));
    assert(!strcmp(nvram_safe_get("wl2_ap_scan"), "0"));
    assert(!strcmp(nvram_safe_get("sta_ifnames"), "wl0 wl1 wl2"));
    assert(!strcmp(nvram_safe_get("sta_phy_ifnames"), "wl0 wl1 wl2"));

    /* 2b. Second invocation is 100% idempotent (0 nvram writes) */
    g_sets = g_unsets = g_commits = 0;
    bt10_converge_bh_sta_policy();
    assert(g_sets == 0 && g_unsets == 0 && g_commits == 0);

    /* 3. Token filtering edge cases: leading/middle wl2, preserve wl2.1, refuse empty result */
    nvram_set("dpsr_wpasupp_ifnames", "wl2 wl0 wl1");
    bt10_converge_bh_sta_policy();
    assert(!strcmp(nvram_safe_get("dpsr_wpasupp_ifnames"), "wl0 wl1"));

    nvram_set("dpsr_wpasupp_ifnames", "wl0 wl2 wl1 wl2.1");
    bt10_converge_bh_sta_policy();
    assert(!strcmp(nvram_safe_get("dpsr_wpasupp_ifnames"), "wl0 wl1 wl2.1"));

    nvram_set("dpsr_wpasupp_ifnames", "  wl2  ");
    g_sets = 0;
    bt10_converge_bh_sta_policy();
    assert(g_sets == 0 && !strcmp(nvram_safe_get("dpsr_wpasupp_ifnames"), "  wl2  "));

    /* 4. Symmetric reversal when escape hatch bt10_mlo_2g_bh=1 */
    nvram_set("dpsr_wpasupp_ifnames", "wl0 wl1");
    nvram_set("bt10_mlo_2g_bh", "1");
    nvram_set("mld0_numlinks", "2");
    nvram_set("mlo_bh_band", "18");
    g_sets = g_unsets = g_commits = 0;
    wl_mlo_config_sort("0", "0");
    assert(!strcmp(nvram_safe_get("wl_mlo_config"), "0 1 2 -1"));
    assert(!strcmp(nvram_safe_get("mlo_bh_band"), "19"));
    assert(!strcmp(nvram_safe_get("mld0_numlinks"), "3"));
    assert(!strcmp(nvram_safe_get("mld0_ifnames"), "wl0 wl1 wl2"));
    assert(g_commits == 1); /* from bt10_converge_mlo_config only, BEFORE bh_sta_policy */
    assert(!strcmp(nvram_safe_get("sta_priority"), "6 2 2 1 5 1 3 1 2 0 4 1"));
    assert(!strcmp(nvram_safe_get("dpsr_wpasupp_ifnames"), "wl0 wl1 wl2"));
    assert(nvram_get("wl2_ap_scan") == NULL);

    /* 4b. Non-"0" wl2_ap_scan preserved when want_2link==0; dpsr_mode==0 does not rewrite dpsr */
    nvram_set("wl2_ap_scan", "2");
    nvram_set("dpsr_wpasupp_ifnames", "wl0 wl1");
    g_dpsr = 0;
    g_sets = g_unsets = g_commits = 0;
    bt10_converge_bh_sta_policy();
    assert(!strcmp(nvram_safe_get("wl2_ap_scan"), "2"));
    assert(!strcmp(nvram_safe_get("dpsr_wpasupp_ifnames"), "wl0 wl1"));
    assert(g_sets == 0 && g_unsets == 0 && g_commits == 0);

    /* 5. Malformed & oversized sta_priority / dpsr_wpasupp_ifnames fail closed */
    reset_nv();
    nvram_set("re_mode", "1");
    nvram_set("mld_enable", "1");
    nvram_set("wl_mlo_config", "0 1 -1 -1");
    const char *bad_sp[] = {{
        "6 2 2 1 5 1 3 1 2 0 4 1 garbage",
        "6 2 2 1 5 1 3 1 2 0 4 1x",
        "6 2 2 1 5 1 3 1 2 0 4",
        "bad",
        NULL
    }};
    for (int i = 0; bad_sp[i]; i++) {{
        nvram_set("sta_priority", bad_sp[i]);
        assert(bt10_rewrite_sta_priority_band(2, 0) == 0);
        assert(!strcmp(nvram_safe_get("sta_priority"), bad_sp[i]));
    }}
    char huge[200];
    memset(huge, 'a', sizeof(huge) - 1);
    huge[sizeof(huge) - 1] = '\\0';
    nvram_set("dpsr_wpasupp_ifnames", huge);
    assert(bt10_filter_ifname_token("dpsr_wpasupp_ifnames", "wl2") == 0);
    assert(!strcmp(nvram_safe_get("dpsr_wpasupp_ifnames"), huge));

    char huge_sp[200];
    snprintf(huge_sp, sizeof(huge_sp),
             "6 2 2 1 5 1 3 1 2 0 4 1 6 2 2 1 5 1 3 1 2 0 4 1 "
             "6 2 2 1 5 1 3 1 2 0 4 1 6 2 2 1 5 1 3 1 2 0 4 1 "
             "6 2 2 1 5 1 3 1 2 0 4 1 6 2 2 1 5 1 3 1 2 0 4 1");
    nvram_set("sta_priority", huge_sp);
    assert(bt10_rewrite_sta_priority_band(2, 0) == 0);
    assert(!strcmp(nvram_safe_get("sta_priority"), huge_sp));

    /* 6. restore_defaults=1 or non-BT10 model skips completely */
    reset_nv();
    nvram_set("re_mode", "1");
    nvram_set("mld_enable", "1");
    nvram_set("wl_mlo_config", "0 1 -1 -1");
    nvram_set("sta_priority", "6 2 2 1 5 1 3 1 2 0 4 1");
    nvram_set("restore_defaults", "1");
    g_sets = 0;
    bt10_converge_bh_sta_policy();
    assert(g_sets == 0);
    nvram_unset("restore_defaults");
    g_model = MODEL_OTHER;
    g_sets = 0;
    bt10_converge_bh_sta_policy();
    assert(g_sets == 0);

    puts("PASS Track 1 wlif_utils_ax BH STA policy + -Wcast-qual + fail-closed");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(
            work, "t1_wlif_bh", code,
            extra_cflags=["-Wcast-qual", "-Wno-unused-variable"],
            sanitizer_mode=mode,
        )
    print(f"PASS Track 1 wlif_utils_ax ({', '.join(modes)}): BH STA policy, escape hatch mld0_numlinks=3, fail-closed")


def test_track1_diag_excluded_nonmlo(work: Path, modes):
    # 1. CAP-side bt10_diag_radio.h excluded_radio positive + 6 fail-closed negatives
    cap_code = r"""
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#define BT10_DIAG_TEST 1
#define DIAG_SYS_NET "cap_sysnet"
static int cap_drvinfo_ok(const char *dev) { (void)dev; return 1; }
#define bt10_wl_drvinfo_ok cap_drvinfo_ok
#include "bt10_diag_radio.h"

enum cap_case {
    CAP_CLEAN_EXCL = 0,
    CAP_FAIL_STRAY_NONMLO_STA, /* d->count >= 1 (shadow wds2.0.1!) */
    CAP_FAIL_PAP_NONZERO,
    CAP_FAIL_SAME_MLD_UNIT,
    CAP_FAIL_MLO_ACTIVE,
    CAP_FAIL_STRAY_MSI,
    CAP_FAIL_UNCERTAIN_IO
};
static enum cap_case g_case;

static bdr_mac mk_mac(uint8_t b) { bdr_mac m = {{0x02, 0xaa, 0xbb, 0xcc, 0xdd, b}}; return m; }
char *nvram_get(const char *name) {
    if (!strcmp(name, "re_mode")) return "0";
    if (!strcmp(name, "mlo_map")) return "wl0";
    if (!strcmp(name, "wl0_radio") || !strcmp(name, "wl1_radio") || !strcmp(name, "wl2_radio")) return "1";
    if (!strcmp(name, "wl0_bss_enabled") || !strcmp(name, "wl1_bss_enabled") || !strcmp(name, "wl2_bss_enabled")) return "1";
    return NULL;
}
static int u_of(const char *dev) { assert(!strncmp(dev, "wl", 2)); return dev[2] - '0'; }

int wl_ioctl(char *dev, int cmd, void *buf, int size) {
    int u = u_of(dev);
    maclist_t *ml = buf;
    if (cmd == WLC_GET_ASSOCLIST) {
        if (size < 3076) { errno = E2BIG; return -E2BIG; }
        if (u < 2) { ml->count = 1; ml->ea[0] = mk_mac((uint8_t)(0x10 + u)); return 0; }
        if (g_case == CAP_FAIL_STRAY_NONMLO_STA) { ml->count = 1; ml->ea[0] = mk_mac(0x12); return 0; }
        ml->count = 0; return 0;
    }
    assert(cmd == WLC_GET_VAR);
    if (u == 2 && g_case == CAP_FAIL_UNCERTAIN_IO && !strcmp(buf, "authe_sta_list")) { errno = EIO; return -1; }
    if (u < 2) { ml->count = 1; ml->ea[0] = mk_mac((uint8_t)(0x10 + u)); return 0; }
    if (g_case == CAP_FAIL_STRAY_NONMLO_STA) { ml->count = 1; ml->ea[0] = mk_mac(0x12); return 0; }
    ml->count = 0; return 0;
}

int wl_iovar_getbuf(char *dev, char *name, void *input, int size, void *out, int len) {
    int u = u_of(dev);
    memset(out, 0, (size_t)len);
    if (!strcmp(name, "sta_info")) {
        sta_info_t *v = out;
        if (u == 2) {
            if (g_case == CAP_FAIL_STRAY_NONMLO_STA && !memcmp(input, mk_mac(0x12).octet, 6)) {
                v->ver = 8; v->len = sizeof(*v); v->ea = mk_mac(0x12);
                v->flags = WL_STA_ASSOC | WL_STA_AUTHO | WL_STA_SCBSTATS;
                v->aid = 0xc003; /* non-MLO: peer_mld = 0 */
                return 0;
            }
            errno = EFAULT; return -EFAULT;
        }
        v->ver = 8; v->len = sizeof(*v);
        memcpy(&v->ea, input, 6);
        v->flags = WL_STA_ASSOC | WL_STA_AUTHO | WL_STA_MLO_CAP | WL_STA_SCBSTATS;
        v->aid = 0xc02b; v->peer_mld = mk_mac(0x10);
        return 0;
    }
    if (!strcmp(name, "bs_data")) {
        iov_bs_data_struct_t *h = out;
        h->structure_version = SCB_BS_DATA_STRUCT_VERSION;
        h->structure_count = 1;
        h->structure_record[0].station_address = mk_mac((uint8_t)(0x10 + u));
        return 0;
    }
    assert(!strcmp(name, "mlo") && size >= 8);
    uint16_t hdr[2];
    memcpy(hdr, input, 4);
    if (hdr[0] == WL_MLO_CMD_INFO) {
        bdr_info *m = out;
        m->ver = WL_MLO_INFO_VER_1;
        m->enab = 1;
        if (u < 2) {
            m->mld_unit = 0;
            m->mlo_active = 1;
            m->self_mld_addr = mk_mac(0x50);
            m->num_links = 2;
            for (int i = 0; i < 2; i++) {
                m->mli[i].link_id = (uint8_t)i;
                m->mli[i].wlc_unit = (uint8_t)i;
                m->mli[i].link_addr = mk_mac((uint8_t)(0x60 + i));
            }
            m->no_of_mlo_scb = 1;
            m->msi[0].ea = mk_mac((uint8_t)(0x10 + u));
            m->msi[0].peer_mld_addr = mk_mac(0x10);
            m->msi[0].scb_link_id = (uint8_t)u;
            m->msi[0].assoc_linkid_bmp = 0x03;
            m->msi[0].active_link_map = 0x03;
            m->msi[0].aid = 0xc02b;
            m->len = (uint16_t)(offsetof(bdr_info, msi) + sizeof(bdr_row));
        } else {
            m->mld_unit = (g_case == CAP_FAIL_SAME_MLD_UNIT) ? 0 : 254;
            m->mlo_active = (g_case == CAP_FAIL_MLO_ACTIVE) ? 1 : 0;
            m->self_mld_addr = mk_mac(0x62);
            m->num_links = 1;
            m->mli[0].link_id = 0;
            m->mli[0].wlc_unit = 2;
            m->mli[0].link_addr = mk_mac(0x62);
            m->no_of_mlo_scb = (g_case == CAP_FAIL_STRAY_MSI) ? 1 : 0;
            if (m->no_of_mlo_scb) {
                m->msi[0].ea = mk_mac(0x12);
                m->msi[0].peer_mld_addr = mk_mac(0x10);
                m->msi[0].aid = 0xc02b;
            }
            m->len = (uint16_t)(offsetof(bdr_info, msi) + m->no_of_mlo_scb * sizeof(bdr_row));
        }
        return 0;
    }
    if (hdr[0] == WL_MLO_CMD_SCB_STATS) {
        if (u != 0) { errno = EOPNOTSUPP; return -EOPNOTSUPP; }
        bdr_scb *s = out;
        s->ver = WL_SCB_MLO_STATS_VER_2; s->len = sizeof(*s);
        s->mld_addr = mk_mac(0x10); s->active_link_bmp = 0x03;
        return 0;
    }
    assert(hdr[0] == WL_MLO_CMD_TID_MAP);
    wl_mlo_t2l_map_iov_t *v = out;
    v->version = 1;
    v->control = WL_MLO_TID_MAP_PEER_MASK | WL_MLO_TID_MAP_DEF_MASK |
                 (EHT_TID_MAP_DIR_BOTH << WL_MLO_TID_MAP_DIR_SHIFT);
    v->length = WL_MLO_TID_MAP_SIZE(v);
    memcpy((unsigned char *)out + WL_MLO_TID_MAP_PEER_OFFSET(v), mk_mac(0x10).octet, 6);
    return 0;
}

static void init_sysnet(void) {
    mkdir(DIAG_SYS_NET, 0700);
    for (int u = 0; u < 3; u++) {
        char d[64], p[80];
        snprintf(d, sizeof(d), DIAG_SYS_NET "/wl%d", u);
        mkdir(d, 0700);
        snprintf(p, sizeof(p), "%s/flags", d);
        FILE *f = fopen(p, "w"); assert(f); fputs("0x1003\n", f); fclose(f);
    }
}

int main(void) {
    init_sysnet();
    for (int c = CAP_CLEAN_EXCL; c <= CAP_FAIL_UNCERTAIN_IO; c++) {
        g_case = (enum cap_case)c;
        unsigned char mld[6];
        unsigned char sta[3][6] = {{0}}, pap[3][6] = {{0}};
        memcpy(mld, mk_mac(0x10).octet, 6);
        memcpy(sta[0], mk_mac(0x10).octet, 6);
        memcpy(sta[1], mk_mac(0x11).octet, 6);
        memcpy(pap[0], mk_mac(0x60).octet, 6);
        memcpy(pap[1], mk_mac(0x61).octet, 6);
        if (g_case == CAP_FAIL_PAP_NONZERO) memcpy(pap[2], mk_mac(0x62).octet, 6);
        if (g_case == CAP_FAIL_STRAY_NONMLO_STA) memcpy(sta[2], mk_mac(0x12).octet, 6);

        FILE *fp = tmpfile(); assert(fp);
        int rc = bt10_diag_radio_ex(fp, mld, sta, pap);
        rewind(fp);
        char buf[16384] = {0};
        size_t n = fread(buf, 1, sizeof(buf) - 1, fp);
        buf[n] = '\0';
        fclose(fp);
        if (g_case == CAP_CLEAN_EXCL) {
            assert(rc == 0 && bdr.partial == 0 && bdr.not_in_mlo[2] == 1);
            assert(strstr(buf, "SELECT u=2 expected_id=-1 ") && strstr(buf, "status=not-in-mlo"));
            assert(strstr(buf, "RADIO done ") && strstr(buf, "partial=0"));
        } else {
            assert(rc != 0 && bdr.partial == 1 && bdr.not_in_mlo[2] == 0);
        }
    }
    puts("PASS Track 1 CAP bt10_diag_radio excluded_radio positive + 6 fail-closed negatives");
    return 0;
}
"""
    wl_sdk = ROOT / "asuswrt/release/src-rt-5.04behnd.4916/bcmdrivers/broadcom/net/wl/impl103/main"
    wl_inc = [
        "-DWL11BE",
        f"-I{RC}",
        f"-I{wl_sdk / 'components/wlioctl/include'}",
        f"-I{wl_sdk / 'components/proto/include'}",
        f"-I{wl_sdk / 'src/include'}",
        f"-I{wl_sdk / 'src/shared/bcmwifi/include'}",
    ]
    for mode in modes:
        compile_and_run(work, "t1_diag_cap", cap_code, extra_cflags=wl_inc, sanitizer_mode=mode)

    # 2. RE-side bt10_diag_re.h excluded_non_mlo positives (num_links=0/1, zero-BSSID & assoc_unsup)
    #    + 8 fail-closed negatives
    re_code = r"""
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>

static long g_sec = 1000;
static int re_clock(clockid_t id, struct timespec *ts) { (void)id; ts->tv_sec = g_sec; ts->tv_nsec = 0; return 0; }
static int re_open(const char *path, int flags, ...) { (void)path; (void)flags; errno = ENOENT; return -1; }
static int re_fstat(int fd, struct stat *st) { int r = fstat(fd, st); if (!r) st->st_uid = 0; return r; }

enum re_case {
    RE_CLEAN_NL1_ZERO = 0,
    RE_CLEAN_NL0_ZERO,
    RE_CLEAN_NL1_ASSOC_UNSUP,
    RE_FAIL_SHADOW_ASSOC,     /* shadow non-MLO wds2.0.1 still connected! */
    RE_FAIL_SCB_NONZERO,
    RE_FAIL_MLO_ACTIVE,
    RE_FAIL_SAME_MLD_UNIT,
    RE_FAIL_SAME_SELF_MLD,
    RE_FAIL_BAD_MODE_AP,
    RE_FAIL_BAD_LINK_ADDR,
    RE_FAIL_NUM_LINKS_2,
    RE_FAIL_FORWARDING
};
static enum re_case g_case;

static FILE *re_fopen(const char *path, const char *mode) {
    if (!strncmp(path, "re_sysnet/", 10)) return fopen(path, mode);
    if (strstr(path, "brif/wl0/") || (g_case == RE_FAIL_FORWARDING && strstr(path, "brif/wl2/"))) {
        static char ok[] = "3\n";
        return fmemopen(ok, sizeof(ok), "r");
    }
    if (strstr(path, "/sys/class/net/")) {
        if (strstr(path, "brif/")) return NULL;
        static char num[] = "5\n";
        return fmemopen(num, sizeof(num), "r");
    }
    return NULL;
}
static int re_drv_ok(const char *dev) { (void)dev; return 1; }

#define BT10_DIAG_TEST 1
#define DIAG_SYS_NET "re_sysnet"
#define bt10_wl_drvinfo_ok re_drv_ok
#define open re_open
#define fstat re_fstat
#define fopen re_fopen
#define clock_gettime re_clock
#define main diag_worker_unused
#include "bt10_diag.c"
#undef main
#undef clock_gettime
#undef fopen
#undef fstat
#undef open

static bdr_mac mk_mac(uint8_t b) { bdr_mac m = {{0x02, 0x11, 0x22, 0x33, 0x44, b}}; return m; }
char *nvram_get(const char *k) {
    if (!strcmp(k, "re_mode")) return "1";
    if (!strcmp(k, "amas_ifname") || !strcmp(k, "mlo_map")) return "wl0";
    if (!strcmp(k, "sta_ifnames") || !strcmp(k, "sta_phy_ifnames")) return "wl0 wl1 wl2";
    if (!strcmp(k, "bt10_bh_qos")) return "0";
    if (!strcmp(k, "no_service")) return "0";
    if (!strcmp(k, "wl0_radio") || !strcmp(k, "wl1_radio") || !strcmp(k, "wl2_radio")) return "1";
    if (!strcmp(k, "wl0_bss_enabled") || !strcmp(k, "wl1_bss_enabled") || !strcmp(k, "wl2_bss_enabled")) return "1";
    return NULL;
}

int wl_ioctl(char *dev, int cmd, void *buf, int len) {
    int u = dev[2] - '0';
    switch (cmd) {
    case WLC_GET_INSTANCE: *(int *)buf = u; return 0;
    case WLC_GET_AP: *(int *)buf = 1; return 0;
    case WLC_GET_BSSID:
        if (u < 2) { *(bdr_mac *)buf = mk_mac((uint8_t)(0x60 + u)); return 0; }
        if (g_case == RE_FAIL_SHADOW_ASSOC) { *(bdr_mac *)buf = mk_mac(0x62); return 0; }
        if (g_case == RE_CLEAN_NL1_ASSOC_UNSUP || g_case == RE_FAIL_FORWARDING) { errno = EINVAL; return -EINVAL; }
        memset(buf, 0, 6);
        return 0;
    case WLC_GET_ASSOCLIST:
        errno = EOPNOTSUPP;
        return -EOPNOTSUPP;
    case WLC_GET_RSSI: ((scb_val_t *)buf)->val = (uint32_t)(-50); return 0;
    case WLC_GET_RATE: *(int *)buf = 1000; return 0;
    default: (void)len; errno = EOPNOTSUPP; return -EOPNOTSUPP;
    }
}

int wl_iovar_getint(char *dev, char *name, int *val) {
    (void)dev;
    if (!strcmp(name, "ap")) { *val = 0; return 0; }
    if (!strcmp(name, "apsta") || !strcmp(name, "wet")) { *val = 1; return 0; }
    return -1;
}

int wl_iovar_getbuf(char *dev, char *name, void *input, int size, void *out, int len) {
    int u = dev[2] - '0';
    memset(out, 0, (size_t)len);
    if (!strcmp(name, "sta_info")) {
        sta_info_t *v = out;
        v->ver = 8; v->len = sizeof(*v);
        memcpy(&v->ea, input, 6);
        v->flags = WL_STA_ASSOC | WL_STA_AUTHO | WL_STA_SCBSTATS;
        v->aid = 0xc02b;
        if (u < 2) {
            v->flags |= WL_STA_MLO_CAP;
            v->peer_mld = mk_mac(0x50);
        }
        return 0;
    }
    if (!strcmp(name, "bs_data")) {
        iov_bs_data_struct_t *h = out;
        h->structure_version = SCB_BS_DATA_STRUCT_VERSION;
        h->structure_count = 1;
        h->structure_record[0].station_address = mk_mac((uint8_t)(0x60 + u));
        return 0;
    }
    assert(!strcmp(name, "mlo") && size >= 8);
    uint16_t hdr[2];
    memcpy(hdr, input, 4);
    if (hdr[0] == WL_MLO_CMD_INFO) {
        bdr_info *m = out;
        m->ver = WL_MLO_INFO_VER_1;
        m->enab = 1;
        if (u < 2) {
            m->mld_unit = 0;
            m->mlo_active = 1;
            m->self_mld_addr = mk_mac(0x10);
            m->num_links = 2;
            for (int i = 0; i < 2; i++) {
                m->mli[i].link_id = (uint8_t)i;
                m->mli[i].wlc_unit = (uint8_t)i;
                m->mli[i].bsscfg_unit = 0;
                m->mli[i].mode = WL_MLO_LINK_MODE_STA;
                m->mli[i].link_addr = mk_mac((uint8_t)(0x10 + i));
            }
            m->no_of_mlo_scb = 1;
            m->msi[0].ea = mk_mac((uint8_t)(0x60 + u));
            m->msi[0].peer_mld_addr = mk_mac(0x50);
            m->msi[0].scb_link_id = (uint8_t)u;
            m->msi[0].assoc_linkid_bmp = 0x03;
            m->msi[0].active_link_map = 0x03;
            m->msi[0].aid = 0xc02b;
            m->len = (uint16_t)(offsetof(bdr_info, msi) + sizeof(bdr_row));
        } else {
            m->mld_unit = (g_case == RE_FAIL_SAME_MLD_UNIT) ? 0 : 254;
            m->mlo_active = (g_case == RE_FAIL_MLO_ACTIVE) ? 1 : 0;
            m->self_mld_addr = (g_case == RE_FAIL_SAME_SELF_MLD) ? mk_mac(0x10) : mk_mac(0x12);
            m->num_links = (g_case == RE_CLEAN_NL0_ZERO) ? 0 :
                           (g_case == RE_FAIL_NUM_LINKS_2) ? 2 : 1;
            if (m->num_links >= 1) {
                m->mli[0].link_id = 0;
                m->mli[0].wlc_unit = 2;
                m->mli[0].bsscfg_unit = 0;
                m->mli[0].mode = (g_case == RE_FAIL_BAD_MODE_AP) ? WL_MLO_LINK_MODE_AP : WL_MLO_LINK_MODE_STA;
                m->mli[0].link_addr = (g_case == RE_FAIL_BAD_LINK_ADDR) ? mk_mac(0x99) : m->self_mld_addr;
            }
            m->no_of_mlo_scb = (g_case == RE_FAIL_SCB_NONZERO) ? 1 : 0;
            if (m->no_of_mlo_scb) {
                m->msi[0].ea = mk_mac(0x62);
                m->msi[0].peer_mld_addr = mk_mac(0x50);
                m->msi[0].aid = 0xc02b;
            }
            m->len = (uint16_t)(offsetof(bdr_info, msi) + m->no_of_mlo_scb * sizeof(bdr_row));
        }
        return 0;
    }
    if (hdr[0] == WL_MLO_CMD_SCB_STATS) { errno = EOPNOTSUPP; return -EOPNOTSUPP; }
    assert(hdr[0] == WL_MLO_CMD_TID_MAP);
    wl_mlo_t2l_map_iov_t *v = out;
    v->version = 1;
    v->control = WL_MLO_TID_MAP_PEER_MASK | WL_MLO_TID_MAP_DEF_MASK |
                 (EHT_TID_MAP_DIR_BOTH << WL_MLO_TID_MAP_DIR_SHIFT);
    v->length = WL_MLO_TID_MAP_SIZE(v);
    memcpy((unsigned char *)out + WL_MLO_TID_MAP_PEER_OFFSET(v), mk_mac(0x50).octet, 6);
    return 0;
}

static void init_re_sysnet(void) {
    mkdir(DIAG_SYS_NET, 0700);
    for (int u = 0; u < 3; u++) {
        char d[64], p[80];
        snprintf(d, sizeof(d), DIAG_SYS_NET "/wl%d", u);
        mkdir(d, 0700);
        snprintf(p, sizeof(p), "%s/flags", d);
        FILE *f = fopen(p, "w"); assert(f); fputs("0x1003\n", f); fclose(f);
    }
}

int main(void) {
    init_re_sysnet();
    for (int c = RE_CLEAN_NL1_ZERO; c <= RE_FAIL_FORWARDING; c++) {
        g_case = (enum re_case)c;
        FILE *fp = tmpfile(); assert(fp);
        int rc = diag_re_snapshot(fp, 1);
        rewind(fp);
        char buf[16384] = {0};
        size_t n = fread(buf, 1, sizeof(buf) - 1, fp);
        buf[n] = '\0';
        fclose(fp);
        if (c <= RE_CLEAN_NL1_ASSOC_UNSUP) {
            assert(rc == 0 && bdr.partial == 0 && bdr.not_in_mlo[2] == 1);
            assert(strstr(buf, "RE_STANDBY unit=2 state=inactive_empty reason=excluded_non_mlo\n"));
            if (c == RE_CLEAN_NL1_ASSOC_UNSUP)
                assert(strstr(buf, "PARENT unit=2 status=not-in-mlo\n"));
        } else {
            assert(rc != 0 || bdr.partial != 0);
        }
    }
    puts("PASS Track 1 RE bt10_diag_re excluded_non_mlo positives + 9 fail-closed negatives");
    return 0;
}
"""
    # Check if json-c & linux headers are available (Linux container vs macOS host)
    if platform.system() == "Linux":
        jc_cflags = sp.check_output(["pkg-config", "--cflags", "json-c"], text=True).split()
        jc_libs = sp.check_output(["pkg-config", "--libs", "json-c"], text=True).split()
        re_inc = [
            *wl_inc,
            f"-I{ROOT / 'asuswrt/release/src/router'}",
            "-DRTCONFIG_MAX_RE=16", "-DRTCONFIG_MLO", "-DRTCONFIG_MULTILAN_MWL",
            "-DRTCONFIG_BHCOST_OPT", "-DRTCONFIG_PREFERAP_RE_SELFOPT",
            "-ffunction-sections",
            *jc_cflags,
        ]
        re_ld = ["-Wl,--gc-sections", *jc_libs, "-lssl", "-lcrypto"]
        for mode in modes:
            compile_and_run(work, "t1_diag_re", re_code, extra_cflags=re_inc, extra_ldflags=re_ld, sanitizer_mode=mode)
        print(f"PASS Track 1 diag CAP+RE ({', '.join(modes)}): excluded_radio + excluded_non_mlo positive & fail-closed")
    else:
        # On macOS host, CAP bt10_diag_radio.h compiles natively; RE bt10_diag_re.h uses Linux netlink/shm headers
        # and is verified by tools/test-bt10-diag-re.sh (and Linux container run). Still verify CAP natively + syntax!
        print(f"PASS Track 1 diag CAP ({', '.join(modes)}): excluded_radio positive + 6 fail-closed (RE C harness runs on Linux)")


# ============================================================================
# Track 2 (P0-HW-2): wlinc.sh CFS nice, bt10_tune_rt_threads, WLPID_RT 16 + RT_THREAD
# ============================================================================
def test_track2_wlinc_and_hooks(work: Path):
    wlinc = WLINC.read_text(encoding="utf-8", errors="ignore")
    assert "bt10_set_cfs_nice()" in wlinc
    assert 'chrt -o -p 0 "$pid"' in wlinc
    assert 'renice "$nice_val" -p "$pid"' in wlinc
    wlinc_code = "\n".join(ln for ln in wlinc.splitlines() if not ln.lstrip().startswith("#"))
    assert "renice -n" not in wlinc_code
    assert "command -v" not in wlinc_code, "BT10 BusyBox ash has no 'command' builtin; use 'type'"

    lan = (RC / "lan.c").read_text(encoding="utf-8", errors="ignore")
    assert "bt10_demote_dhd_rxf" not in lan
    assert lan.count("bt10_tune_rt_threads();") == 5, "lan.c must call bt10_tune_rt_threads() at all 5 sites"
    assert "#include <sys/resource.h>" in lan

    svc = (RC / "services.c").read_text(encoding="utf-8", errors="ignore")
    ss = slice_between(svc, "start_services(void)", "start_jitterentropy();")
    assert "bt10_tune_rt_threads();" in ss, "start_services() top must call bt10_tune_rt_threads()"

    # Execute extracted bt10_set_cfs_nice under POSIX sh with BusyBox renice semantics
    fn_match = re.search(r"^bt10_set_cfs_nice\(\)\s*\{.*?^\}", wlinc, re.M | re.S)
    assert fn_match
    sh_test = work / "t2_wlinc_cfs.sh"
    sh_test.write_text(
        "#!/bin/sh\nset -eu\n"
        + fn_match.group() + "\n"
        + """
NICE_VAL=0
POL="RR"
chrt() { [ "$1" = "-o" ] && [ "$2" = "-p" ] && [ "$3" = "0" ] && POL="OTHER"; }
renice() {
    case "$1" in -n) echo "FORBIDDEN -n" >&2; exit 99 ;; esac
    [ "$2" = "-p" ] || exit 98
    NICE_VAL="$1"
}
for want in -12 -10 -5; do
    POL="RR"; NICE_VAL=0
    bt10_set_cfs_nice 1234 "$want"
    [ "$POL" = "OTHER" ] && [ "$NICE_VAL" = "$want" ]
    # Idempotency on 2nd call (must NOT accumulate)
    bt10_set_cfs_nice 1234 "$want"
    [ "$POL" = "OTHER" ] && [ "$NICE_VAL" = "$want" ]
done
""",
        encoding="utf-8",
    )
    sp.run(["sh", "-n", str(WLINC)], check=True)
    sp.run(["sh", str(sh_test)], check=True)
    print("PASS Track 2 wlinc.sh + lan.c/services.c hooks: bt10_set_cfs_nice (-12/-10/-5) idempotent, 5+1 C hooks")


def test_track2_tune_rt_threads(work: Path, modes):
    lan = (RC / "lan.c").read_text(encoding="utf-8", errors="ignore")
    tune_slice = slice_between(
        lan,
        "static int bt10_is_digits_only(",
        "static void bt10_converge_wireless_profile(",
    )
    code = f"""
#define _GNU_SOURCE
#include <assert.h>
#include <dirent.h>
#include <errno.h>
#include <limits.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <unistd.h>

#define BT10_PROC_ROOT "t2_proc"
static int f_read_string(const char *path, char *buf, int sz) {{
    FILE *fp = fopen(path, "r");
    if (!fp) return -1;
    size_t n = fread(buf, 1, (size_t)sz - 1, fp);
    buf[n] = '\\0';
    fclose(fp);
    return (int)n;
}}

struct rec {{ pid_t tid; int pol; int prio; int nice_val; int sc; int pc; }};
static struct rec g_recs[64];
static int g_n = 0;

static struct rec *find_or_add(pid_t tid) {{
    for (int i = 0; i < g_n; i++) if (g_recs[i].tid == tid) return &g_recs[i];
    assert(g_n < 64);
    g_recs[g_n].tid = tid;
    return &g_recs[g_n++];
}}
static int mock_sched(pid_t pid, int pol, const struct sched_param *sp) {{
    struct rec *r = find_or_add(pid);
    r->pol = pol; r->prio = sp->sched_priority; r->sc++;
    return 0;
}}
static int mock_prio(int which, id_t who, int prio) {{
    assert(which == PRIO_PROCESS);
    struct rec *r = find_or_add((pid_t)who);
    r->nice_val = prio; r->pc++;
    return 0;
}}
#ifndef SCHED_OTHER
#define SCHED_OTHER 0
#endif
#define sched_setscheduler mock_sched
#define setpriority mock_prio

{tune_slice}

#undef setpriority
#undef sched_setscheduler

static void mk_proc(int pid, const char *comm, const int *tids, int ntids) {{
    char d[128], p[160];
    mkdir(BT10_PROC_ROOT, 0755);
    snprintf(d, sizeof(d), BT10_PROC_ROOT "/%d", pid);
    mkdir(d, 0755);
    snprintf(p, sizeof(p), "%s/comm", d);
    FILE *fp = fopen(p, "w"); assert(fp); fprintf(fp, "%s\\n", comm); fclose(fp);
    if (ntids > 0) {{
        snprintf(p, sizeof(p), "%s/task", d);
        mkdir(p, 0755);
        for (int i = 0; i < ntids; i++) {{
            snprintf(p, sizeof(p), "%s/task/%d", d, tids[i]);
            mkdir(p, 0755);
        }}
    }}
}}

static void assert_tuned(pid_t tid, int expected_nice) {{
    for (int i = 0; i < g_n; i++) {{
        if (g_recs[i].tid == tid) {{
            assert(g_recs[i].sc == 1 && g_recs[i].pol == SCHED_OTHER && g_recs[i].prio == 0);
            assert(g_recs[i].pc == 1 && g_recs[i].nice_val == expected_nice);
            return;
        }}
    }}
    assert(0 && "expected tid not tuned");
}}

static void assert_untouched(pid_t tid) {{
    for (int i = 0; i < g_n; i++)
        assert(g_recs[i].tid != tid);
}}

int main(void) {{
    /* All 5 allowlist tiers */
    mk_proc(10, "ksoftirqd/0", NULL, 0);
    mk_proc(11, "ksoftirqd/3", NULL, 0);
    mk_proc(12, "skb_free_task", NULL, 0);
    mk_proc(13, "bcmsw_rx", NULL, 0);
    mk_proc(14, "wl1-kthrd", NULL, 0);
    mk_proc(15, "wl2-kthrd", NULL, 0);
    mk_proc(16, "xbow_wlan_0_fwq", NULL, 0);
    mk_proc(17, "xbow_gdx_fwq", NULL, 0);
    mk_proc(18, "bcm_tcp_task", NULL, 0);
    mk_proc(19, "sw_gso_0", NULL, 0);
    mk_proc(20, "wl1-scheduler", NULL, 0);
    mk_proc(21, "xbow_wlan_1_stq", NULL, 0);
    mk_proc(22, "xbow_gdx_stq", NULL, 0);
    mk_proc(23, "bpm_monitor", NULL, 0);
    mk_proc(24, "dhd_rxf", NULL, 0);
    mk_proc(25, "dhd0_rxf", NULL, 0);
    mk_proc(26, "wl2-avs", NULL, 0);
    int mcpd_tids[] = {{ 27, 2701, 2702 }};
    mk_proc(27, "mcpd", mcpd_tids, 3);

    /* Strictly forbidden threads: MUST remain 100% untouched */
    mk_proc(1, "mcpd", NULL, 0); /* PID 1 skipped */
    mk_proc(100, "migration/0", NULL, 0);
    mk_proc(101, "irq/36-wl0", NULL, 0);
    mk_proc(102, "button", NULL, 0);
    mk_proc(103, "bcmsw_recycle", NULL, 0);
    mk_proc(104, "sing-box", NULL, 0);
    mk_proc(105, "AdGuardHome", NULL, 0);
    mk_proc(106, "dhd0_dpc", NULL, 0);
    mk_proc(107, "ksoftirqd/", NULL, 0);
    mk_proc(108, "ksoftirqd/0a", NULL, 0);
    mk_proc(109, "wl-kthrd", NULL, 0);
    mk_proc(110, "sw_gso_", NULL, 0);
    mk_proc(111, "dhdA_rxf", NULL, 0);
    mk_proc(112, "xbow_wlan__fwq", NULL, 0);

    bt10_tune_rt_threads();
    assert(g_n == 20); /* 17 single-thread + 3 mcpd TIDs */
    assert_tuned(10, -15); assert_tuned(11, -15); assert_tuned(12, -15);
    assert_tuned(13, -14);
    assert_tuned(14, -12); assert_tuned(15, -12); assert_tuned(16, -12);
    assert_tuned(17, -12); assert_tuned(18, -12); assert_tuned(19, -12);
    assert_tuned(20, -10); assert_tuned(21, -10); assert_tuned(22, -10);
    assert_tuned(23, -10); assert_tuned(24, -10); assert_tuned(25, -10);
    assert_tuned(26, -5);
    assert_tuned(27, -5); assert_tuned(2701, -5); assert_tuned(2702, -5);

    assert_untouched(1);
    for (int p = 100; p <= 112; p++) assert_untouched(p);
    puts("PASS Track 2 bt10_tune_rt_threads 5-tier allowlist + TID scan + forbidden isolation");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(work, "t2_tune_rt", code, sanitizer_mode=mode)
    print(f"PASS Track 2 bt10_tune_rt_threads ({', '.join(modes)}): all 5 tiers, task/ TIDs, forbidden untouched")


def test_track2_diag_rt_threads(work: Path, modes):
    diag = (RC / "bt10_diag.c").read_text(encoding="utf-8", errors="ignore")
    rt_slice = slice_between(
        diag,
        "#define WLPID_RT_COUNT 16",
        "static void iface_rt_snapshot(FILE *out)",
    )
    code = f"""
#define _GNU_SOURCE
#include <assert.h>
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define DIAG_PROC_ROOT "t2_diag_proc"
#ifndef __linux__
#define dirent64 dirent
#define readdir64 readdir
#endif

{rt_slice}

static void write_stat_status(const char *dir, int tid, const char *comm,
                              unsigned long long ut, unsigned long long st,
                              const char *nice_s, const char *prio_s,
                              const char *pol_s, const char *mask) {{
    char p[192];
    snprintf(p, sizeof(p), "%s/stat", dir);
    FILE *fp = fopen(p, "w"); assert(fp);
    /* Fields: 1=pid 2=(comm) 3=S 4..13=0 (10 zeros) 14=utime 15=stime 16..18=0 (3) 19=nice 20..39=0 (20) 40=rt_prio 41=policy */
    fprintf(fp, "%d (%s) S 0 0 0 0 0 0 0 0 0 0 %llu %llu 0 0 0 %s "
            "0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 %s %s\\n",
            tid, comm, ut, st, nice_s, prio_s, pol_s);
    fclose(fp);
    snprintf(p, sizeof(p), "%s/status", dir);
    fp = fopen(p, "w"); assert(fp);
    fprintf(fp, "Name:\\t%s\\nCpus_allowed:\\t%s\\n", comm, mask);
    fclose(fp);
}}

static void mk_pid_task(int pid, int tid, const char *comm,
                        unsigned long long ut, unsigned long long st,
                        const char *nice_s, const char *prio_s,
                        const char *pol_s, const char *mask, int with_task_dir) {{
    char d[160], td[192], p[192];
    mkdir(DIAG_PROC_ROOT, 0755);
    snprintf(d, sizeof(d), DIAG_PROC_ROOT "/%d", pid);
    mkdir(d, 0755);
    snprintf(p, sizeof(p), "%s/comm", d);
    FILE *fp = fopen(p, "w"); assert(fp); fprintf(fp, "%s\\n", comm); fclose(fp);
    if (with_task_dir) {{
        snprintf(td, sizeof(td), "%s/task", d);
        mkdir(td, 0755);
        snprintf(td, sizeof(td), "%s/task/%d", d, tid);
        mkdir(td, 0755);
        write_stat_status(td, tid, comm, ut, st, nice_s, prio_s, pol_s, mask);
    }}
    if (!with_task_dir || tid == pid) {{
        write_stat_status(d, pid, comm, ut, st, nice_s, prio_s, pol_s, mask);
    }}
}}

int main(void) {{
    /* Test 1: Boundary cases (nested parens+spaces, SCHED_RESET_ON_FORK, ENOENT fallback, dead sibling TID) */
    /* 1a. Nested parens & spaces in comm */
    mk_pid_task(10, 10, "foo (bar) baz", 123, 456, "0", "50", "1", "00000001", 1);
    /* 1b. SCHED_OTHER | SCHED_RESET_ON_FORK (0x40000000 = 1073741824) -> MUST BE EXCLUDED */
    mk_pid_task(11, 11, "cfs_reset", 10, 20, "-10", "0", "1073741824", "2", 1);
    /* 1c. SCHED_RR | SCHED_RESET_ON_FORK (0x40000002 = 1073741826) -> INCLUDED as policy=RR */
    mk_pid_task(12, 12, "rr_reset", 77, 88, "0", "10", "1073741826", "4", 1);
    /* 1d. ENOENT fallback: no task/ dir -> reads /proc/13/stat */
    mk_pid_task(13, 13, "no_task_dir", 9, 8, "0", "99", "1", "8", 0);
    /* 1e. ENOENT short-lived sibling TID (dir exists, no stat) + main TID missing stat -> falls back to /proc/14/stat */
    mk_pid_task(14, 14, "enoent_fb", 5, 6, "0", "5", "2", "1", 0);
    mkdir(DIAG_PROC_ROOT "/14/task", 0755);
    mkdir(DIAG_PROC_ROOT "/14/task/14", 0755);
    mkdir(DIAG_PROC_ROOT "/14/task/1401", 0755);
    /* 1f. Normal CFS thread -> excluded */
    mk_pid_task(15, 15, "wl1-kthrd", 1, 2, "-12", "0", "0", "4", 1);

    FILE *fp = tmpfile(); assert(fp);
    rt_threads_snapshot(fp);
    rewind(fp);
    char out[16384] = {{0}};
    size_t n = fread(out, 1, sizeof(out) - 1, fp);
    out[n] = '\\0';
    fclose(fp);
    assert(strstr(out, "RT_THREAD pid=10 tid=10 comm=foo_(bar)_baz policy=FIFO prio=50 nice=0 affinity=0x1 utime=123 stime=456\\n"));
    assert(!strstr(out, "cfs_reset"));
    assert(!strstr(out, "wl1-kthrd"));
    assert(strstr(out, "RT_THREAD pid=12 tid=12 comm=rr_reset policy=RR prio=10 nice=0 affinity=0x4 utime=77 stime=88\\n"));
    assert(strstr(out, "RT_THREAD pid=13 tid=13 comm=no_task_dir policy=FIFO prio=99 nice=0 affinity=0x8 utime=9 stime=8\\n"));
    assert(strstr(out, "RT_THREAD pid=14 tid=14 comm=enoent_fb policy=RR prio=5 nice=0 affinity=0x1 utime=5 stime=6\\n"));
    assert(strstr(out, "RT_THREAD_SUMMARY total=4 shown=4 truncated=0\\n"));

    /* Test 2: 80 RT threads -> exact truncation at 64 (total=80 shown=64 truncated=1) */
    for (int i = 0; i < 76; i++) {{
        int p = 200 + i;
        char c[24];
        snprintf(c, sizeof(c), "rt_worker_%02d", i);
        mk_pid_task(p, p, c, (unsigned long long)i, (unsigned long long)(i * 2), "0", "20", "1", "f", 1);
    }}
    fp = tmpfile(); assert(fp);
    rt_threads_snapshot(fp);
    rewind(fp);
    n = fread(out, 1, sizeof(out) - 1, fp);
    out[n] = '\\0';
    fclose(fp);
    assert(strstr(out, "RT_THREAD_SUMMARY total=80 shown=64 truncated=1\\n"));

    /* Test 3: Verify WLPID_RT emits all 16 real BCM6766 targets */
    fp = tmpfile(); assert(fp);
    wlpid_rt_snapshot(fp);
    rewind(fp);
    n = fread(out, 1, sizeof(out) - 1, fp);
    out[n] = '\\0';
    fclose(fp);
    int wlpid_lines = 0;
    for (char *q = out; (q = strstr(q, "WLPID_RT ")) != NULL; q += 9) wlpid_lines++;
    assert(wlpid_lines == 16);
    assert(strstr(out, "WLPID_RT comm=wl1-kthrd pid=15 policy=OTHER prio=0 nice=-12 affinity=0x4\\n"));
    assert(strstr(out, "WLPID_RT comm=xbow_wlan_0_fwq "));
    assert(strstr(out, "WLPID_RT comm=xbow_gdx_stq "));
    assert(!strstr(out, "dhd0_dpc"));
    puts("PASS Track 2 bt10_diag 16 WLPID_RT + RT_THREAD boundary/truncation/parens/RESET_ON_FORK/ENOENT");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(work, "t2_diag_rt", code, sanitizer_mode=mode)
    print(f"PASS Track 2 bt10_diag ({', '.join(modes)}): 16 WLPID_RT + RT_THREAD 80-thread truncation, parens, RESET_ON_FORK, ENOENT")


# ============================================================================
# Track 3 (P1-HW-3): bt10_adguard.c & bt10_singbox.c race elimination
# ============================================================================
def test_track3_adguard_and_singbox(work: Path, modes):
    agh = (RC / "bt10_adguard.c").read_text(encoding="utf-8", errors="ignore")
    sb = (RC / "bt10_singbox.c").read_text(encoding="utf-8", errors="ignore")
    assert "static pid_t pid" not in agh, "start_bt10_adguard must use local pid_t pid = 0"
    assert "bt10_dns_rc_busy()" in agh
    assert "bt10_sb_rc_busy()" in sb

    # 1. bt10_adguard.c: delayed startup, early exit, SIGTERM clean exit, SIGKILL fallback, rc_service busy
    agh_slice = slice_between(agh, "static int current_listeners(", "int bt10_adguard_exec(") + "\n" + agh[agh.index("void start_bt10_adguard("):]
    agh_code = f"""
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#include "bt10_doh.h"
#define AGH_CREDENTIAL_DIR "t3_cred"
#include "../adguardhome/credentials.h"
#define SHARE "{ADGUARD}"
#define WORK "t3_agh"
#define CONFIG WORK "/AdGuardHome.yaml"
#define BINDINGS WORK "/listeners"
#ifndef LOG_ERR
#define LOG_ERR 3
#endif

static int g_proxy = 0, g_sb_ready = 0, g_agh_pid = 0, g_polls = 0, g_notifies = 0;
static int g_appear_on_poll = 0; /* >0: appear after N pids() polls */
static int g_exit_on_wait = 0;   /* >0: waitpid returns pid on poll N */
static int g_die_on_term = 0;    /* 1: SIGTERM exits child cleanly before SIGKILL */
static int g_terms = 0, g_kills = 0, g_waits = 0, g_usleeps = 0;
static pid_t g_child = 7777;
static const char *g_rc_service = "";

static int bt10_adguard_enabled(void) {{ return 1; }}
static int sb_dns_mode(void) {{ return g_proxy; }}
static int bt10_singbox_dns_ready(void) {{ return g_sb_ready; }}
static int f_exists(const char *p) {{ (void)p; return 0; }}
static void syslog(int pri, const char *fmt, ...) {{ (void)pri; (void)fmt; }}
static int nvram_match(const char *k, const char *v) {{ (void)k; (void)v; return 0; }}
static const char *nvram_safe_get(const char *k) {{
    if (!strcmp(k, "lan_ipaddr")) return "192.168.50.1";
    if (!strcmp(k, "lan_netmask")) return "255.255.255.0";
    if (!strcmp(k, "rc_service")) return g_rc_service;
    return "";
}}
static int listeners(char *out, size_t sz) {{ return snprintf(out, sz, "[127.0.0.1]") < (int)sz ? 0 : -1; }}
static void notify_rc(const char *s) {{ assert(!strcmp(s, "start_adguardhome")); g_notifies++; }}
static int pids(const char *name) {{
    assert(!strcmp(name, "AdGuardHome"));
    g_polls++;
    if (g_appear_on_poll > 0 && g_polls >= g_appear_on_poll) g_agh_pid = 9999;
    return g_agh_pid;
}}
static void killall_tk(const char *name) {{ (void)name; g_agh_pid = 0; }}
static int owned_lstat(const char *p, struct stat *st) {{ if (lstat(p, st)) return -1; st->st_uid = 0; return 0; }}
static int f_read_string(const char *f, char *out, size_t n) {{
    FILE *fp = fopen(f, "r"); if (!fp) return -1;
    size_t r = fread(out, 1, n - 1, fp); out[r] = 0; fclose(fp); return (int)r;
}}
static int f_write_string(const char *f, const char *s, int fl, int m) {{
    (void)fl; FILE *fp = fopen(f, "w"); if (!fp) return -1;
    fputs(s, fp); fclose(fp); chmod(f, (mode_t)m); return (int)strlen(s);
}}
static int _eval(char **argv, char *path, int timeout, pid_t *pid) {{
    (void)argv; (void)path; (void)timeout;
    if (pid) *pid = g_child;
    return 0;
}}
static pid_t mock_waitpid(pid_t pid, int *st, int opt) {{
    (void)st;
    assert(pid == g_child);
    g_waits++;
    if (g_exit_on_wait > 0 && g_waits >= g_exit_on_wait) return pid;
    if (g_die_on_term && g_terms > 0) return pid;
    if (g_kills > 0) return pid;
    return (opt & WNOHANG) ? 0 : pid;
}}
static int mock_kill(pid_t pid, int sig) {{
    assert(pid == g_child);
    if (sig == SIGTERM) g_terms++;
    else if (sig == SIGKILL) g_kills++;
    return 0;
}}
static int mock_usleep(useconds_t u) {{ (void)u; g_usleeps++; return 0; }}
#define lstat owned_lstat
#define waitpid mock_waitpid
#define kill mock_kill
#define usleep mock_usleep

{agh_slice}

static void reset_state(void) {{
    g_agh_pid = g_polls = g_notifies = g_appear_on_poll = g_exit_on_wait = g_die_on_term = 0;
    g_terms = g_kills = g_waits = g_usleeps = 0;
    g_rc_service = "";
}}

int main(void) {{
    /* 1. Delayed appearance on poll #5 succeeds & preserves BINDINGS/WAN_DNS_STAMP */
    reset_state();
    g_appear_on_poll = 5;
    start_bt10_adguard();
    assert(g_agh_pid == 9999 && g_terms == 0 && g_kills == 0);
    assert(access(BINDINGS, F_OK) == 0 && access(WAN_DNS_STAMP, F_OK) == 0);

    /* 2. Early child exit: breaks immediately, 0 SIGTERM/SIGKILL, cleans BINDINGS/WAN_DNS_STAMP */
    reset_state();
    g_exit_on_wait = 2;
    start_bt10_adguard();
    assert(g_agh_pid == 0 && g_waits == 2 && g_terms == 0 && g_kills == 0);
    assert(access(BINDINGS, F_OK) != 0 && access(WAN_DNS_STAMP, F_OK) != 0);

    /* 3. Timeout with clean SIGTERM exit: sends SIGTERM, skips SIGKILL, cleans stamps */
    reset_state();
    g_die_on_term = 1;
    start_bt10_adguard();
    assert(g_terms == 1 && g_kills == 0 && g_usleeps == 101);
    assert(access(BINDINGS, F_OK) != 0 && access(WAN_DNS_STAMP, F_OK) != 0);

    /* 4. Timeout with hung child: SIGTERM -> 100ms -> SIGKILL + blocking waitpid, cleans stamps */
    reset_state();
    start_bt10_adguard();
    assert(g_terms == 1 && g_kills == 1 && g_usleeps == 101);
    assert(access(BINDINGS, F_OK) != 0 && access(WAN_DNS_STAMP, F_OK) != 0);

    /* 5. Watchdog rc_service race backoff */
    reset_state();
    g_rc_service = "start_singbox"; check_bt10_adguard(); assert(g_notifies == 0);
    g_rc_service = "restart_singbox"; check_bt10_adguard(); assert(g_notifies == 0);
    g_rc_service = "start_sbcore"; check_bt10_adguard(); assert(g_notifies == 0);
    g_rc_service = "restart_adguardhome"; check_bt10_adguard(); assert(g_notifies == 0);
    g_rc_service = "start_adguardhome"; check_bt10_adguard(); assert(g_notifies == 0);
    g_rc_service = "restart_firewall"; check_bt10_adguard(); assert(g_notifies == 1);
    puts("PASS Track 3 bt10_adguard bounded wait + SIGTERM/SIGKILL + rc_service backoff");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(work, "t3_adguard", agh_code, extra_cflags=[f"-I{RC}"], sanitizer_mode=mode)

    # 2. bt10_singbox.c: bt10_sb_rc_busy (excludes adguardhome!), CORE_REQUEST guard,
    #    SB_RETRY write ok -> start_singbox, write fail -> restart_singbox, L1765 -> start_singbox
    sb_slice = sb[sb.index("static int bt10_sb_rc_busy("):]
    sb_code = f"""
#define _GNU_SOURCE
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define SB_MANAGED_CORE 1
#define CORE_REQUEST "sb_core_req"
#define SB_BINARY "sb_bin"
#define SB_FAILED "sb_failed"
#define SB_RETRY "sb_retry"
#define SB_TRANSPARENT 1

struct sb_instance {{
    int mode;
    int geo_version;
    char feeds[16];
    struct {{ int count; }} bypass;
}};

static long g_now = 100;
static int g_reboot = 0, g_core_req = 0, g_core_busy = 0, g_running = 0, g_wanted = 1;
static int g_same = 1, g_ready = 1, g_retry_exists = 0, g_healthy = 1, g_fail_write = 0;
static int g_srv_checks = 0;
static const char *g_rc_service = "";
static char g_last_rc[64];
static int g_rc_count = 0;

static long uptime(void) {{ return g_now; }}
static int bt10_adguard_enabled(void) {{ return 1; }}
static int core_busy(void) {{ return g_core_busy; }}
static void sb_core_schedule(int ntp) {{ (void)ntp; }}
static void sb_geo_schedule(int f) {{ (void)f; }}
static void srv_check(void) {{ g_srv_checks++; }}
static int sb_read(struct sb_instance *s) {{ memset(s, 0, sizeof(*s)); s->mode = SB_TRANSPARENT; return g_running; }}
static int sb_wanted(struct sb_instance *s) {{ memset(s, 0, sizeof(*s)); s->mode = SB_TRANSPARENT; return g_wanted; }}
static int sb_same(const struct sb_instance *a, const struct sb_instance *b) {{ (void)a; (void)b; return g_same; }}
static int sb_ready(const struct sb_instance *s) {{ (void)s; return g_ready; }}
static int sb_healthy(const struct sb_instance *s) {{ (void)s; return g_healthy; }}
static int nvram_match(const char *k, const char *v) {{ (void)k; (void)v; return 0; }}
static const char *nvram_safe_get(const char *k) {{
    if (!strcmp(k, "rc_service")) return g_rc_service;
    return "";
}}
static int f_exists(const char *p) {{
    if (!strcmp(p, "/tmp/reboot")) return g_reboot;
    if (!strcmp(p, CORE_REQUEST)) return g_core_req;
    if (!strcmp(p, SB_RETRY)) return g_retry_exists;
    if (!strcmp(p, SB_FAILED)) return 0;
    return 0;
}}
static int mock_access(const char *p, int m) {{ (void)p; (void)m; return 0; }}
#define access mock_access
static int f_write_string(const char *p, const char *s, int fl, int m) {{
    (void)p; (void)fl; (void)m;
    if (g_fail_write) return -1;
    g_retry_exists = 1;
    return (int)strlen(s);
}}
static void notify_rc(const char *s) {{
    snprintf(g_last_rc, sizeof(g_last_rc), "%s", s);
    g_rc_count++;
}}

{sb_slice}

static void clear_rc(void) {{ g_last_rc[0] = 0; g_rc_count = 0; }}

int main(void) {{
    /* 1. CORE_REQUEST suppressed when rc_service has singbox/sbcore, allowed on adguardhome or idle */
    g_core_req = 1; g_core_busy = 1;
    g_rc_service = "start_sbcore"; clear_rc(); check_bt10_singbox(); assert(g_rc_count == 0);
    g_rc_service = "restart_singbox"; clear_rc(); check_bt10_singbox(); assert(g_rc_count == 0);
    g_rc_service = "start_adguardhome"; clear_rc(); check_bt10_singbox();
    assert(g_rc_count == 1 && !strcmp(g_last_rc, "start_sbcore"));
    g_core_req = 0; g_core_busy = 0;

    /* 2. Down instance: suppressed on singbox/sbcore, fires idempotent start_singbox on adguardhome & idle */
    g_running = 0; g_wanted = 1; g_now = 200;
    g_rc_service = "restart_singbox"; clear_rc(); check_bt10_singbox(); assert(g_rc_count == 0);
    g_rc_service = "start_sbcore"; clear_rc(); check_bt10_singbox(); assert(g_rc_count == 0);
    g_rc_service = "start_adguardhome"; clear_rc(); check_bt10_singbox();
    assert(g_rc_count == 1 && !strcmp(g_last_rc, "start_singbox"));

    /* 3. Unhealthy live instance: SB_RETRY write succeeds -> start_singbox */
    g_running = 1; g_wanted = 1; g_same = 1; g_ready = 1; g_retry_exists = 0; g_healthy = 0; g_fail_write = 0;
    g_rc_service = ""; g_now = 300; clear_rc();
    check_bt10_singbox();
    assert(g_rc_count == 1 && !strcmp(g_last_rc, "start_singbox") && g_retry_exists == 1);

    /* 4. Unhealthy live instance: SB_RETRY write FAILS -> fallback restart_singbox */
    g_retry_exists = 0; g_fail_write = 1; g_now = 400; clear_rc();
    check_bt10_singbox();
    assert(g_rc_count == 1 && !strcmp(g_last_rc, "restart_singbox") && g_retry_exists == 0);

    puts("PASS Track 3 bt10_singbox rc_busy + CORE_REQUEST + SB_RETRY fallback + idempotent start_singbox");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(work, "t3_singbox", sb_code, sanitizer_mode=mode)
    print(f"PASS Track 3 AdGuard+sing-box ({', '.join(modes)}): all 3 race fixes + fallback verified")


def main():
    modes = ["normal"] + probe_sanitizers()
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        test_track1_static()
        test_track1_wlif_bh_policy(work, modes)
        test_track1_diag_excluded_nonmlo(work, modes)
        test_track2_wlinc_and_hooks(work)
        test_track2_tune_rt_threads(work, modes)
        test_track2_diag_rt_threads(work, modes)
        test_track3_adguard_and_singbox(work, modes)
    print(f"ALL STAGE 2 (asus-2026.21) TRACKS 1-3 TESTS PASSED ({', '.join(modes)})")


if __name__ == "__main__":
    main()
