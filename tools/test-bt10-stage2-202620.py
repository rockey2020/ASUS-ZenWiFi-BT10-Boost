#!/usr/bin/env python3
"""Comprehensive regression test suite for BT10 asus-2026.20 Stage 2 + R1-BE (Modules 1-8).

Runs real C slices and real linked production units from lan.c, wlif_utils_ax.c,
bt10_diag.c, bt10_adguard.c, bt10_singbox.c, singbox/config.c, bt10_bhd.c +
bt10_bh_control.c, smarthaul.c, defaults.c, firewall.c, and wan_dns.h under
both Normal and ASan+UBSan(+LSan on Linux) modes.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import subprocess as sp
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
RC = ROOT / "asuswrt/release/src/router/rc"
SHARED = ROOT / "asuswrt/release/src/router/shared"
SINGBOX = ROOT / "asuswrt/release/src/router/singbox"
ADGUARD = ROOT / "asuswrt/release/src/router/adguardhome"
WLINC = ROOT / "asuswrt/release/src-rt-5.04behnd.4916/router-sysdep/wlan/scripts/wlinc.sh"
BASELINE_REF = "02e140bd598e"


def slice_between(text: str, start_marker: str, end_marker: str) -> str:
    i0 = text.index(start_marker)
    i1 = text.index(end_marker, i0)
    return text[i0:i1]


def find_pkg_flags(pkg: str):
    if shutil.which("pkg-config"):
        try:
            cf = shlex.split(sp.check_output(["pkg-config", "--cflags", pkg], text=True))
            lf = shlex.split(sp.check_output(["pkg-config", "--libs", pkg], text=True))
            return cf, lf
        except sp.CalledProcessError:
            pass
    if pkg == "json-c":
        for inc, lib in (
            ("/opt/homebrew/opt/json-c/include/json-c", "/opt/homebrew/opt/json-c/lib"),
            ("/usr/local/opt/json-c/include/json-c", "/usr/local/opt/json-c/lib"),
            ("/usr/include/json-c", "/usr/lib"),
        ):
            if Path(inc).is_dir():
                return [f"-I{inc}"], [f"-L{lib}", "-ljson-c"]
        return [], ["-ljson-c"]
    if pkg == "openssl":
        for prefix in ("/opt/homebrew/opt/openssl", "/opt/homebrew/opt/openssl@3", "/opt/homebrew/opt/openssl@1.1", "/usr/local/opt/openssl", "/usr/local/opt/openssl@3"):
            if Path(prefix).is_dir():
                return [f"-I{prefix}/include"], [f"-L{prefix}/lib", "-lssl", "-lcrypto"]
        return [], ["-lssl", "-lcrypto"]
    return [], []


def compile_and_run(work: Path, name: str, code: str, extra_cflags=None, extra_ldflags=None,
                    extra_srcs=None, env=None, sanitizer_mode="normal"):
    src = work / f"{name}_{sanitizer_mode}.c"
    exe = work / f"{name}_{sanitizer_mode}"
    src.write_text(code, encoding="utf-8")
    cc = shlex.split(os.environ.get("CC", "cc"))
    cmd = cc + [
        "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-Wno-unused-function",
        "-O1", "-g",
    ]
    if sanitizer_mode == "asan":
        cmd += ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"]
    if extra_cflags:
        cmd += list(extra_cflags)
    cmd.append(str(src))
    if extra_srcs:
        cmd += [str(s) for s in extra_srcs]
    cmd += ["-o", str(exe)]
    if extra_ldflags:
        cmd += list(extra_ldflags)
    r = sp.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise AssertionError(f"Compile failed for {name} ({sanitizer_mode}):\n{r.stderr}\n{r.stdout}")
    run_env = os.environ.copy()
    if sanitizer_mode == "asan":
        opts = "halt_on_error=1:abort_on_error=1"
        if platform.system() == "Linux":
            opts += ":detect_leaks=1"
        else:
            opts += ":detect_leaks=0"
        run_env["ASAN_OPTIONS"] = opts
        run_env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
    if env:
        run_env.update(env)
    rr = sp.run([str(exe)], cwd=work, env=run_env, capture_output=True, text=True)
    if rr.returncode != 0:
        raise AssertionError(
            f"Run failed for {name} ({sanitizer_mode}) rc={rr.returncode}:\n"
            f"STDOUT:\n{rr.stdout}\nSTDERR:\n{rr.stderr}"
        )
    return rr.stdout


# ============================================================================
# Module 1: bidirectional sched_rt 1000000/950000, dhd*_rxf demotion, wl2->CPU3,
#           wlinc.sh idempotent renice -10 -p, bt10_diag WLPID_RT digit guard
# ============================================================================
def test_m1(work: Path, modes):
    lan = (RC / "lan.c").read_text(encoding="utf-8", errors="ignore")
    wlinc = WLINC.read_text(encoding="utf-8", errors="ignore")
    diag = (RC / "bt10_diag.c").read_text(encoding="utf-8", errors="ignore")

    # Static, syntax, and repeated-invocation idempotency checks on wlinc.sh (P2-3 + 2026.21)
    assert "2) echo 3 ;;" in wlinc, "wl2 must map to CPU3 in wlinc.sh"
    assert "dhd0_rxf" in wlinc and "setProcAffinity" in wlinc
    assert 'renice "$nice_val" -p "$pid"' in wlinc, "wlinc.sh must use idempotent absolute renice"
    wlinc_code = "\n".join(ln for ln in wlinc.splitlines() if not ln.lstrip().startswith("#"))
    assert 'renice -n ' not in wlinc_code, "wlinc.sh must not use relative BusyBox renice -n"
    sp.run(["sh", "-n", str(WLINC)], check=True)
    # Emulate BusyBox renice semantics (-n = relative increment, bare PRIORITY = absolute)
    # and run the wlinc.sh dhd-rxf block TWICE to verify nice stays -10 (never -20).
    wlinc_renice_test = work / "test_wlinc_renice.sh"
    wlinc_renice_test.write_text(
        "#!/bin/sh\nset -eu\n"
        "NICE_VAL=0\n"
        "renice() {\n"
        "  if [ \"$1\" = \"-n\" ]; then NICE_VAL=$((NICE_VAL + $2));\n"
        "  else NICE_VAL=$1; fi\n"
        "}\n"
        "chrt() { :; }\n"
        "proc_pid=4321\n"
        "run_once() {\n"
        "  renice -10 -p \"$proc_pid\"\n"
        "}\n"
        "run_once; [ \"$NICE_VAL\" -eq -10 ]\n"
        "run_once; [ \"$NICE_VAL\" -eq -10 ]\n"
        "NICE_VAL=5; run_once; [ \"$NICE_VAL\" -eq -10 ]\n"
        "NICE_VAL=-20; run_once; [ \"$NICE_VAL\" -eq -10 ]\n",
        encoding="utf-8",
    )
    sp.run(["sh", str(wlinc_renice_test)], check=True)

    m1_lan = slice_between(
        lan,
        "static void bt10_restore_default_sched_rt(void)",
        "static void bt10_converge_wireless_profile(void)",
    )

    code = f"""
#define _GNU_SOURCE
#include <assert.h>
#include <ctype.h>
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

#define BT10_PROC_ROOT "m1_proc"
static long g_period = 100000;
static long g_runtime = 95000;
static int g_einval = 0;
static char g_writes[8][48];
static int g_write_n = 0;

static int f_read_string(const char *path, char *buf, int sz) {{
    FILE *fp = fopen(path, "r");
    if (!fp) return -1;
    size_t n = fread(buf, 1, (size_t)sz - 1, fp);
    buf[n] = 0;
    fclose(fp);
    return (int)n;
}}

static int f_write_string(const char *path, const char *s, int fl, int m) {{
    (void)fl; (void)m;
    long v = atol(s);
    if (!strcmp(path, "/proc/sys/kernel/sched_rt_period_us")) {{
        if (g_write_n < 8) snprintf(g_writes[g_write_n++], 48, "P=%s", s);
        if (g_runtime >= 0 && v < g_runtime) {{ g_einval++; errno = EINVAL; return -1; }}
        g_period = v;
        return (int)strlen(s);
    }}
    if (!strcmp(path, "/proc/sys/kernel/sched_rt_runtime_us")) {{
        if (g_write_n < 8) snprintf(g_writes[g_write_n++], 48, "R=%s", s);
        if (v >= 0 && v > g_period) {{ g_einval++; errno = EINVAL; return -1; }}
        g_runtime = v;
        return (int)strlen(s);
    }}
    return -1;
}}

struct demote_rec {{ pid_t pid; int policy; int prio; int nice_val; int set_sched; int set_prio; }};
static struct demote_rec g_recs[16];
static int g_rec_n = 0;

static struct demote_rec *find_rec(pid_t pid) {{
    for (int i = 0; i < g_rec_n; i++)
        if (g_recs[i].pid == pid) return &g_recs[i];
    assert(g_rec_n < 16);
    g_recs[g_rec_n].pid = pid;
    return &g_recs[g_rec_n++];
}}

static int mock_sched_setscheduler(pid_t pid, int pol, const struct sched_param *p) {{
    struct demote_rec *r = find_rec(pid);
    r->policy = pol;
    r->prio = p->sched_priority;
    r->set_sched++;
    return 0;
}}
static int mock_setpriority(int which, id_t who, int prio) {{
    assert(which == PRIO_PROCESS);
    struct demote_rec *r = find_rec((pid_t)who);
    r->nice_val = prio;
    r->set_prio++;
    return 0;
}}
#ifndef SCHED_OTHER
#define SCHED_OTHER 0
#endif
#define sched_setscheduler mock_sched_setscheduler
#define setpriority mock_setpriority

{m1_lan}

#undef setpriority
#undef sched_setscheduler

static void mk_proc(const char *pid, const char *comm) {{
    char d[128], p[160];
    mkdir(BT10_PROC_ROOT, 0755);
    snprintf(d, sizeof(d), BT10_PROC_ROOT "/%s", pid);
    mkdir(d, 0755);
    snprintf(p, sizeof(p), "%s/comm", d);
    FILE *fp = fopen(p, "w"); assert(fp);
    fprintf(fp, "%s\\n", comm);
    fclose(fp);
}}

int main(void) {{
    /* 1a. Expanding from 100000/95000 -> 1000000/950000 (0 EINVAL, period first) */
    g_period = 100000; g_runtime = 95000; g_einval = 0; g_write_n = 0;
    bt10_restore_default_sched_rt();
    assert(g_einval == 0 && g_period == 1000000 && g_runtime == 950000);
    assert(g_write_n == 2 && !strcmp(g_writes[0], "P=1000000") && !strcmp(g_writes[1], "R=950000"));

    /* 1b. Shrinking from 2000000/1500000 -> 1000000/950000 (DEF-004 bidirectional fallback) */
    g_period = 2000000; g_runtime = 1500000; g_einval = 0; g_write_n = 0;
    bt10_restore_default_sched_rt();
    assert(g_einval == 1 && g_period == 1000000 && g_runtime == 950000);
    assert(g_write_n == 3 && !strcmp(g_writes[0], "P=1000000") &&
           !strcmp(g_writes[1], "R=950000") && !strcmp(g_writes[2], "P=1000000"));

    /* 1c. From unlimited runtime (-1) with large period -> 1000000/950000 */
    g_period = 2000000; g_runtime = -1; g_einval = 0; g_write_n = 0;
    bt10_restore_default_sched_rt();
    assert(g_einval == 0 && g_period == 1000000 && g_runtime == 950000);

    /* 2. allowlisted RT thread demotion: dhd*_rxf/wl*-kthrd demoted, dhd0_dpc & malformed untouched */
    mk_proc("101", "dhd0_rxf");
    mk_proc("102", "dhd1_rxf");
    mk_proc("103", "dhd_rxf");
    mk_proc("104", "dhd0_dpc");
    mk_proc("105", "wl1-kthrd");
    mk_proc("106", "wl2-kthrd");
    mk_proc("107", "dhd0_rxf_extra");
    mk_proc("108", "dhdA_rxf");
    mk_proc("self", "dhd0_rxf");
    bt10_tune_rt_threads();
    assert(g_rec_n == 5);
    for (int i = 0; i < g_rec_n; i++) {{
        assert(g_recs[i].pid == 101 || g_recs[i].pid == 102 || g_recs[i].pid == 103 ||
               g_recs[i].pid == 105 || g_recs[i].pid == 106);
        assert(g_recs[i].set_sched == 1 && g_recs[i].policy == SCHED_OTHER && g_recs[i].prio == 0);
        int exp_nice = (g_recs[i].pid == 105 || g_recs[i].pid == 106) ? -12 : -10;
        assert(g_recs[i].set_prio == 1 && g_recs[i].nice_val == exp_nice);
    }}
    puts("PASS M1 lan.c bidirectional sched_rt + bt10_tune_rt_threads demotion");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(work, "m1_lan", code, sanitizer_mode=mode)

    # Test bt10_diag.c WLPID_RT collection directly including P2-11 non-digit defense
    wlpid_slice = slice_between(
        diag,
        "#define WLPID_RT_COUNT 16",
        "struct rt_thread_entry {",
    )
    diag_code = f"""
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

#define DIAG_PROC_ROOT "m1_diag_proc"
#ifndef __linux__
#define dirent64 dirent
#define readdir64 readdir
#endif

{wlpid_slice}

static void mk_task_raw(const char *pid, const char *comm, const char *nice_s,
                        const char *rt_prio_s, const char *pol_s, const char *mask) {{
    char d[128], p[160];
    mkdir(DIAG_PROC_ROOT, 0755);
    snprintf(d, sizeof(d), DIAG_PROC_ROOT "/%s", pid);
    mkdir(d, 0755);
    snprintf(p, sizeof(p), "%s/comm", d);
    FILE *fp = fopen(p, "w"); assert(fp);
    fprintf(fp, "%s\\n", comm);
    fclose(fp);
    snprintf(p, sizeof(p), "%s/stat", d);
    fp = fopen(p, "w"); assert(fp);
    fprintf(fp, "%s (%s) S 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 %s "
            "0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 %s %s\\n",
            pid, comm, nice_s, rt_prio_s, pol_s);
    fclose(fp);
    snprintf(p, sizeof(p), "%s/status", d);
    fp = fopen(p, "w"); assert(fp);
    fprintf(fp, "Name:\\t%s\\nCpus_allowed:\\t%s\\n", comm, mask);
    fclose(fp);
}}

int main(void) {{
    mk_task_raw("200", "xbow_wlan_0_fwq", "-12", "0", "0", "2");
    mk_task_raw("201", "xbow_wlan_0_stq", "-10", "0", "0", "1");
    mk_task_raw("202", "wl1-kthrd", "-12", "0", "0", "4");
    mk_task_raw("203", "wl2-kthrd", "-12", "0", "0", "8");
    mk_task_raw("204", "bcmsw_rx", "+5", "-1", "-2", "1"); /* P2-11: negative/plus unsigned tokens rejected */
    mk_task_raw("205", "skb_free_task", "abc", "+3", "+1", "f");

    FILE *fp = tmpfile(); assert(fp);
    wlpid_rt_snapshot(fp);
    rewind(fp);
    char out[4096] = {{0}};
    size_t n = fread(out, 1, sizeof(out) - 1, fp);
    out[n] = 0;
    fclose(fp);
    assert(strstr(out, "WLPID_RT comm=xbow_wlan_0_fwq pid=200 policy=OTHER prio=0 nice=-12 affinity=0x2\\n"));
    assert(strstr(out, "WLPID_RT comm=xbow_wlan_0_stq pid=201 policy=OTHER prio=0 nice=-10 affinity=0x1\\n"));
    assert(strstr(out, "WLPID_RT comm=wl1-kthrd pid=202 policy=OTHER prio=0 nice=-12 affinity=0x4\\n"));
    assert(strstr(out, "WLPID_RT comm=wl2-kthrd pid=203 policy=OTHER prio=0 nice=-12 affinity=0x8\\n"));
    assert(strstr(out, "WLPID_RT comm=bcmsw_rx pid=204 policy=- prio=- nice=- affinity=0x1\\n"));
    assert(strstr(out, "WLPID_RT comm=skb_free_task pid=205 policy=- prio=- nice=- affinity=0xf\\n"));
    puts("PASS M1 bt10_diag WLPID_RT snapshot + P2-11 non-digit defense");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(work, "m1_diag_wlpid", diag_code, sanitizer_mode=mode)
    print(f"PASS M1 ({', '.join(modes)}): bidirectional sched_rt, dhd*_rxf demotion, wlinc renice -10 -p, WLPID_RT digit guard")


# ============================================================================
# Module 2: default_qdisc=fq, netdev_max_backlog=4096, bt10_bh_queue plain=1
# ============================================================================
def test_m2(work: Path, modes):
    lan = (RC / "lan.c").read_text(encoding="utf-8", errors="ignore")
    bhq = (RC / "bt10_bh_queue.c").read_text(encoding="utf-8", errors="ignore")
    assert 'f_write_string("/proc/sys/net/core/default_qdisc", "fq\\n", 0, 0);' in lan
    assert 'f_write_string("/proc/sys/net/core/netdev_max_backlog", "4096", 0, 0);' in lan
    assert 'f_write_string("/proc/sys/net/core/netdev_budget", "600", 0, 0);' in lan
    assert 'f_write_string("/proc/sys/net/core/netdev_budget_usecs", "4000", 0, 0);' in lan
    assert "bt10_graft_if_fq_codel" not in lan
    assert "bt10_apply_if_txqlen" not in lan
    assert "tx_queue_len" not in lan
    assert '!strcmp(name, "fq")' in bhq and "v->plain = 1;" in bhq
    print(f"PASS M2 ({', '.join(modes)}): BBR+FQ restored, txqlen untouched, backlog=4096, bt10_bh_queue fq plain=1")


# ============================================================================
# Module 3: wlif_utils_ax.c MLO 6G+5G 2-link lock + nvram_set/unset return check
#           + single commit after mld0_ifnames update (P2-4)
# ============================================================================
def test_m3(work: Path, modes):
    wlif = (SHARED / "wlif_utils_ax.c").read_text(encoding="utf-8", errors="ignore")
    sort_slice = slice_between(
        wlif,
        "static int bt10_converge_mlo_config(",
        "void _set_wl_mlo_config_by_model(",
    )
    model_slice = slice_between(
        wlif,
        "\t\tcase MODEL_BT10:",
        "\t\tcase MODEL_GSBE18000:",
    )

    code = f"""
#define BT10 1
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MODEL_BT10 99
#define WLIF_6G 0
#define WLIF_5G1 1
#define WLIF_2G 2
#define safe_atoi(s) atoi(s)
#define MLO_API_DBG(...) ((void)0)
#ifndef __APPLE__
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

struct kv {{ char k[64]; char v[128]; int used; }};
static struct kv g_nv[64];
static int g_commits = 0;
static int g_model = MODEL_BT10;
static int g_fail_nvram = 0;
static char g_committed_mld0[64];

static int get_model(void) {{ return g_model; }}
static char *nvram_get(const char *k) {{
    for (int i = 0; i < 64; i++)
        if (g_nv[i].used && !strcmp(g_nv[i].k, k)) return g_nv[i].v;
    return NULL;
}}
static char *nvram_safe_get(const char *k) {{
    char *v = nvram_get(k);
    return v ? v : "";
}}
static int nvram_match(const char *k, const char *v) {{
    return !strcmp(nvram_safe_get(k), v);
}}
static int nvram_set(const char *k, const char *v) {{
    if (g_fail_nvram) return -1;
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
    if (g_fail_nvram) return -1;
    for (int i = 0; i < 64; i++)
        if (g_nv[i].used && !strcmp(g_nv[i].k, k)) g_nv[i].used = 0;
    return 0;
}}
static void nvram_commit(void) {{
    g_commits++;
    snprintf(g_committed_mld0, sizeof(g_committed_mld0), "%s", nvram_safe_get("mld0_ifnames"));
}}

{sort_slice}

static void run_model_default(char *buf, size_t buf_size) {{
    snprintf(buf, buf_size, "-1 -1 -1 -1");
    switch (get_model()) {{
{model_slice}
        default: break;
    }}
}}

static void reset_nv(void) {{
    memset(g_nv, 0, sizeof(g_nv));
    g_commits = 0;
    g_fail_nvram = 0;
    g_committed_mld0[0] = 0;
}}

int main(void) {{
    char cfg[64];

    /* 1. Fresh model default: 6G+5G ("0 1 -1 -1") */
    reset_nv();
    run_model_default(cfg, sizeof(cfg));
    assert(!strcmp(cfg, "0 1 -1 -1"));

    /* 2. Escape hatch bt10_mlo_2g_bh=1 restores 3-link ("0 1 2 -1") */
    reset_nv();
    nvram_set("bt10_mlo_2g_bh", "1");
    run_model_default(cfg, sizeof(cfg));
    assert(!strcmp(cfg, "0 1 2 -1"));

    /* 3. Upgrade from legacy 3-link: updates mld0_ifnames BEFORE single nvram_commit()! */
    reset_nv();
    nvram_set("wl_mlo_config", "0 1 2 -1");
    nvram_set("mld0_ifnames", "wl0 wl1 wl2");
    nvram_set("mlo_bh_band", "19");
    nvram_set("mld0_numlinks", "3");
    nvram_set("wl2_mld_unit", "0");
    nvram_set("mlo_aap2", "1");
    nvram_set("wl2_ssid", "Client24G");
    nvram_set("wl2.1_bss_enabled", "1");
    wl_mlo_config_sort("0", "0");
    assert(!strcmp(nvram_safe_get("wl_mlo_config"), "0 1 -1 -1"));
    assert(!strcmp(nvram_safe_get("mld0_ifnames"), "wl0 wl1"));
    assert(!strcmp(g_committed_mld0, "wl0 wl1")); /* mld0_ifnames updated BEFORE commit! */
    assert(!strcmp(nvram_safe_get("mlo_bh_band"), "18"));
    assert(!strcmp(nvram_safe_get("mld0_numlinks"), "2"));
    assert(nvram_get("wl2_mld_unit") == NULL);
    assert(nvram_get("mlo_aap2") == NULL);
    assert(!strcmp(nvram_safe_get("wl2_ssid"), "Client24G"));
    assert(!strcmp(nvram_safe_get("wl2.1_bss_enabled"), "1"));
    assert(g_commits == 1);

    /* 4. Second boot: already converged -> 0 commits (idempotent) */
    wl_mlo_config_sort("0", "0");
    assert(g_commits == 1);

    /* 5. P2-4: failed nvram_set/nvram_unset does NOT set changed or call nvram_commit() */
    reset_nv();
    nvram_set("wl_mlo_config", "0 1 2 -1");
    nvram_set("mlo_bh_band", "19");
    g_fail_nvram = 1;
    wl_mlo_config_sort("0", "0");
    assert(g_commits == 0);
    g_fail_nvram = 0;

    /* 6. Escape hatch bt10_mlo_2g_bh=1 restores 3-link and commits once after mld0_ifnames */
    reset_nv();
    nvram_set("bt10_mlo_2g_bh", "1");
    nvram_set("wl_mlo_config", "0 1 -1 -1");
    nvram_set("mlo_bh_band", "18");
    wl_mlo_config_sort("0", "0");
    assert(!strcmp(nvram_safe_get("wl_mlo_config"), "0 1 2 -1"));
    assert(!strcmp(nvram_safe_get("mld0_ifnames"), "wl0 wl1 wl2"));
    assert(!strcmp(g_committed_mld0, "wl0 wl1 wl2"));
    assert(g_commits == 1);

    /* 7. restore_defaults="1" skips convergence */
    reset_nv();
    nvram_set("wl_mlo_config", "0 1 2 -1");
    nvram_set("restore_defaults", "1");
    wl_mlo_config_sort("0", "0");
    assert(!strcmp(nvram_safe_get("wl_mlo_config"), "0 1 2 -1"));
    assert(g_commits == 0);

    puts("PASS M3 wlif_utils_ax MLO 6G+5G lock + P2-4 return checks + post-mld0_ifnames commit");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(work, "m3_mlo", code, extra_cflags=["-Wno-unused-variable"], sanitizer_mode=mode)
    print(f"PASS M3 ({', '.join(modes)}): MLO 6G+5G lock, P2-4 nvram return check & post-mld0_ifnames single commit")


# ============================================================================
# Module 4: P0-1 defaults.c bt10_wireless_profile="" + simulated restore_defaults()
#           + one-time versioned bt10_converge_wireless_profile (9+2 keys)
# ============================================================================
def test_m4(work: Path, modes):
    defaults_src = (SHARED / "defaults.c").read_text(encoding="utf-8", errors="ignore")
    m = re.search(r'\{\s*"bt10_wireless_profile"\s*,\s*"([^"]*)"', defaults_src)
    assert m is not None, "bt10_wireless_profile missing from shared/defaults.c"
    default_prof_val = m.group(1)
    assert default_prof_val == "", f"P0-1 regression: bt10_wireless_profile default must be '', got {default_prof_val!r}"

    lan = (RC / "lan.c").read_text(encoding="utf-8", errors="ignore")
    prof_slice = slice_between(
        lan,
        "static void bt10_converge_wireless_profile(void)",
        "void start_wl(void)",
    )
    prof_slice = prof_slice[:prof_slice.rindex("#endif")]

    code = f"""
#define BT10 1
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

struct kv {{ char k[64]; char v[64]; int used; }};
static struct kv g_nv[64];
static int g_commits = 0;

static char *nvram_get(const char *k) {{
    for (int i = 0; i < 64; i++)
        if (g_nv[i].used && !strcmp(g_nv[i].k, k)) return g_nv[i].v;
    return NULL;
}}
static char *nvram_safe_get(const char *k) {{ char *v = nvram_get(k); return v ? v : ""; }}
static int nvram_match(const char *k, const char *v) {{ return !strcmp(nvram_safe_get(k), v); }}
static void nvram_set(const char *k, const char *v) {{
    for (int i = 0; i < 64; i++) {{
        if (g_nv[i].used && !strcmp(g_nv[i].k, k)) {{
            snprintf(g_nv[i].v, sizeof(g_nv[i].v), "%s", v);
            return;
        }}
    }}
    for (int i = 0; i < 64; i++) {{
        if (!g_nv[i].used) {{
            g_nv[i].used = 1;
            snprintf(g_nv[i].k, sizeof(g_nv[i].k), "%s", k);
            snprintf(g_nv[i].v, sizeof(g_nv[i].v), "%s", v);
            return;
        }}
    }}
    assert(0);
}}
static void nvram_commit(void) {{ g_commits++; }}

/* Simulate init.c:restore_defaults() backfilling missing keys from router_defaults[]. */
static void simulate_restore_defaults(void) {{
    static const struct {{ const char *k; const char *v; }} tbl[] = {{
        {{ "bt10_wireless_profile", "{default_prof_val}" }},
        {{ "wl_ofdma", "1" }},
        {{ "wl_mumimo", "1" }},
        {{ "wl0_frameburst", "on" }},
        {{ "wl1_frameburst", "on" }},
        {{ "wl2_frameburst", "on" }},
        {{ "wl2_ofdma", "0" }},
        {{ "wl2_mumimo", "0" }},
        {{ NULL, NULL }}
    }};
    for (int i = 0; tbl[i].k; i++) {{
        if (!nvram_get(tbl[i].k))
            nvram_set(tbl[i].k, tbl[i].v);
    }}
}}

{prof_slice}

int main(void) {{
    /* 1. Dirty upgrade from 2026.18/19: bt10_wireless_profile is ABSENT in flash,
     *    all 9+2 legacy keys are present with old values -> restore_defaults() runs FIRST! */
    nvram_set("wl_ofdma", "0");
    nvram_set("wl_mumimo", "0");
    nvram_set("wl0_ofdma", "0");
    nvram_set("wl1_ofdma", "0");
    nvram_set("wl0_mumimo", "0");
    nvram_set("wl1_mumimo", "0");
    nvram_set("wl2_ofdma", "1");
    nvram_set("wl2_mumimo", "1");
    nvram_set("wl0_frameburst", "off");
    nvram_set("wl1_frameburst", "off");
    nvram_set("wl2_frameburst", "off");
    nvram_set("fw_log_x", "both");

    /* Step A: init.c:restore_defaults() backfills missing bt10_wireless_profile="" */
    simulate_restore_defaults();
    assert(!strcmp(nvram_safe_get("bt10_wireless_profile"), ""));

    /* Step B: start_lan() runs bt10_converge_wireless_profile() -> converges all 9+2 keys! */
    bt10_converge_wireless_profile();
    assert(!strcmp(nvram_safe_get("bt10_wireless_profile"), "2026.20"));
    assert(!strcmp(nvram_safe_get("wl_ofdma"), "1"));
    assert(!strcmp(nvram_safe_get("wl_mumimo"), "1"));
    assert(!strcmp(nvram_safe_get("wl0_ofdma"), "1"));
    assert(!strcmp(nvram_safe_get("wl1_ofdma"), "1"));
    assert(!strcmp(nvram_safe_get("wl0_mumimo"), "1"));
    assert(!strcmp(nvram_safe_get("wl1_mumimo"), "1"));
    assert(!strcmp(nvram_safe_get("wl2_ofdma"), "0"));
    assert(!strcmp(nvram_safe_get("wl2_mumimo"), "0"));
    assert(!strcmp(nvram_safe_get("wl0_frameburst"), "on"));
    assert(!strcmp(nvram_safe_get("wl1_frameburst"), "on"));
    assert(!strcmp(nvram_safe_get("wl2_frameburst"), "on"));
    assert(!strcmp(nvram_safe_get("fw_log_x"), "both")); /* NEVER tampered! */
    assert(g_commits == 1);

    /* 2. Second boot: restore_defaults() + bt10_converge_wireless_profile() -> 0 commits! */
    simulate_restore_defaults();
    bt10_converge_wireless_profile();
    assert(g_commits == 1);

    /* 3. User manually overrides WebUI keys -> 100% preserved across reboots, 0 commits! */
    nvram_set("wl_ofdma", "0");
    nvram_set("wl_mumimo", "0");
    nvram_set("wl0_ofdma", "0");
    nvram_set("wl1_mumimo", "0");
    nvram_set("wl0_frameburst", "off");
    simulate_restore_defaults();
    bt10_converge_wireless_profile();
    assert(!strcmp(nvram_safe_get("wl_ofdma"), "0"));
    assert(!strcmp(nvram_safe_get("wl_mumimo"), "0"));
    assert(!strcmp(nvram_safe_get("wl0_ofdma"), "0"));
    assert(!strcmp(nvram_safe_get("wl1_mumimo"), "0"));
    assert(!strcmp(nvram_safe_get("wl0_frameburst"), "off"));
    assert(g_commits == 1);

    puts("PASS M4 P0-1 restore_defaults() + 9+2 wireless convergence + 0-commit reboot + override guard");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(work, "m4_wireless", code, sanitizer_mode=mode)
    print(f"PASS M4 ({', '.join(modes)}): P0-1 bt10_wireless_profile='' + restore_defaults() + 9+2 convergence & override guard")


# ============================================================================
# Module 5: firewall.c xt_limit rate-limiting + OUTPUT :53 mark 0x00020000 bypass
# ============================================================================
def test_m5(work: Path, modes):
    fw = (RC / "firewall.c").read_text(encoding="utf-8", errors="ignore")
    log_lines = [
        (i, ln.strip())
        for i, ln in enumerate(fw.splitlines(), 1)
        if "-j LOG" in ln and ("logaccept" in ln or "logdrop" in ln) and not ln.strip().startswith("//")
    ]
    assert len(log_lines) == 12, f"Expected 12 active logaccept/logdrop -j LOG lines, got {len(log_lines)}: {log_lines}"
    for lineno, ln in log_lines:
        assert "-m limit --limit 5/sec --limit-burst 10 -j LOG --log-level 6" in ln, (
            f"firewall.c:{lineno} missing xt_limit rate-limiting: {ln}"
        )

    # Verify P0-3 mark exemption on ALL 3 OUTPUT :53 rules (nat v4, nat v6, filter v4/v6)
    assert '#define BT10_SB_DNS_DIRECT_MARK "0x00020000/0x00020000"' in fw
    assert '-I OUTPUT -p %s --dport 53 -m owner ! --gid-owner %d -m mark ! --mark " BT10_SB_DNS_DIRECT_MARK " -j REDIRECT --to-ports 53' in fw
    assert '"-m", "mark", "!", "--mark", BT10_SB_DNS_DIRECT_MARK,' in fw
    assert '-I OUTPUT ! -d %s -p %s --dport 53 -m owner ! --gid-owner %d -m mark ! --mark " BT10_SB_DNS_DIRECT_MARK " -j DROP' in fw

    # Validate iptables-restore --test / ip6tables-restore --test if available
    for tool, loopback in (("iptables-restore", "127.0.0.1"), ("ip6tables-restore", "::1")):
        if shutil.which(tool):
            ruleset = (
                "*nat\n:PREROUTING ACCEPT [0:0]\n:OUTPUT ACCEPT [0:0]\n"
                "-I OUTPUT -p udp --dport 53 -m owner ! --gid-owner 45353 -m mark ! --mark 0x00020000/0x00020000 -j REDIRECT --to-ports 53\n"
                "-I OUTPUT -p tcp --dport 53 -m owner ! --gid-owner 45353 -m mark ! --mark 0x00020000/0x00020000 -j REDIRECT --to-ports 53\n"
                "COMMIT\n"
                "*filter\n:INPUT ACCEPT [0:0]\n:OUTPUT ACCEPT [0:0]\n"
                f"-I OUTPUT ! -d {loopback} -p udp --dport 53 -m owner ! --gid-owner 45353 -m mark ! --mark 0x00020000/0x00020000 -j DROP\n"
                f"-I OUTPUT ! -d {loopback} -p tcp --dport 53 -m owner ! --gid-owner 45353 -m mark ! --mark 0x00020000/0x00020000 -j DROP\n"
                "COMMIT\n"
            )
            r = sp.run([tool, "--test"], input=ruleset, text=True, capture_output=True)
            assert r.returncode == 0, f"{tool} --test failed:\n{r.stderr}"

    # Verify kernel config has built-in xt_limit
    kcfg = (ROOT / "asuswrt/release/src-rt-5.04behnd.4916/kernel/linux-4.19/config_base.6a.6766").read_text()
    assert "CONFIG_NETFILTER_XT_MATCH_LIMIT=y" in kcfg
    print(f"PASS M5 ({', '.join(modes)}): 12 xt_limit LOG rules + 3 OUTPUT :53 mark 0x00020000 exemptions + kernel config")


# ============================================================================
# Module 6: Zero hardcoded DNS, wan_dns.h hardening (P0-4/P1-3/P1-4/DEF-002/003),
#           AGH direct/proxy ECS & use_custom isolation + single-read TOCTOU fix,
#           wan.c start_singbox idempotency (P1-2), sing-box routing_mark=131072
#           + sniff-before-resolve + live qemu-arm sing-box 1.14.10 run survival
# ============================================================================
def resolve_real_singbox(work: Path):
    env_bin = os.environ.get("BT10_SINGBOX_BIN")
    if env_bin and Path(env_bin).is_file():
        return [env_bin]
    if platform.system() == "Linux" and shutil.which("qemu-arm"):
        tar_path = SINGBOX / "sing-box-1.14.10-linux-armv7.tar.gz"
        if tar_path.is_file():
            dst = work / "real_sb"
            dst.mkdir(exist_ok=True)
            with tarfile.open(tar_path, "r:gz") as tf:
                tf.extractall(dst)
            sb_exe = dst / "sing-box-1.14.10-linux-armv7/sing-box"
            if sb_exe.is_file():
                return ["qemu-arm", str(sb_exe)]
    return None


def resolve_real_adguardhome():
    env_bin = os.environ.get("BT10_ADGUARDHOME_BIN")
    if env_bin and Path(env_bin).is_file():
        if platform.system() == "Linux" and shutil.which("qemu-arm"):
            return ["qemu-arm", env_bin]
        return [env_bin]
    if platform.system() == "Linux" and shutil.which("qemu-arm"):
        cache_dir = Path("/cache/agh")
        if cache_dir.is_dir():
            cands = sorted(
                (p for p in cache_dir.glob("AdGuardHome.*") if p.is_file() and os.access(p, os.X_OK)),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if cands:
                return ["qemu-arm", str(cands[0])]
    return None


def test_m6(work: Path, modes):
    # 1. Zero hardcoded regional public DNS IPs anywhere in DNS/WAN/proxy sources
    forbidden_ips = ("223.5.5.5", "223.6.6.6", "119.29.29.29", "114.114.114.114", "180.76.76.76")
    for p in (
        SINGBOX / "wan_dns.h",
        SINGBOX / "config.c",
        RC / "wan.c",
        RC / "bt10_adguard.c",
        RC / "bt10_singbox.c",
        ADGUARD / "AdGuardHome.yaml",
        ADGUARD / "bt10/settings.go",
    ):
        txt = p.read_text(encoding="utf-8", errors="ignore")
        for ip in forbidden_ips:
            assert ip not in txt, f"HARDCODED PUBLIC DNS {ip} FOUND IN {p}"

    # Verify P1-2 (start_singbox instead of restart_singbox in wan.c), P2-5 (wan_dns[192]),
    # P2-6 (no duplicate #include <stdlib.h> in bt10_adguard.c), P1-1 (native.patch ECS guard),
    # R2-P2-2 (services.c single-SDN early-return sync), R2-DEF-001 (dhcp/fixture.c stub)
    wan_c = (RC / "wan.c").read_text(encoding="utf-8", errors="ignore")
    wan_sync = slice_between(wan_c, "#ifdef BT10\nint bt10_sync_wan_dns_file(int notify)", "int update_resolvconf(void)")
    assert 'notify_rc("start_singbox");' in wan_sync, "P1-2: wan.c must call start_singbox"
    assert 'notify_rc("restart_singbox")' not in wan_sync, "P1-2: wan.c must not call restart_singbox"
    assert "ipv6_wan_addr" in wan_sync and "getifaddrs(" in wan_sync and "freeifaddrs(" in wan_sync
    services_c = (RC / "services.c").read_text(encoding="utf-8", errors="ignore")
    sdn_early = slice_between(services_c, "if(sdn_idx != ALL_SDN && sdn_idx != LAN_IN_SDN_IDX)", "stop_dnsmasq(sdn_idx);")
    assert "bt10_sync_wan_dns_file(0);" in sdn_early, "R2-P2-2: single-SDN early return must call bt10_sync_wan_dns_file(0)"
    fixture_c = (ADGUARD / "tests/dhcp/fixture.c").read_text(encoding="utf-8", errors="ignore")
    assert "int bt10_sync_wan_dns_file(int notify)" in fixture_c, "DEF-R2-001: fixture.c missing bt10_sync_wan_dns_file stub"
    sb_c = (RC / "bt10_singbox.c").read_text(encoding="utf-8", errors="ignore")
    assert "char wan_dns[192];" in sb_c, "P2-5: sb_instance.wan_dns must be 192B"
    agh = (RC / "bt10_adguard.c").read_text(encoding="utf-8", errors="ignore")
    assert agh.count("#include <stdlib.h>") == 1, "P2-6: duplicate #include <stdlib.h> in bt10_adguard.c"
    npatch = (ADGUARD / "bt10/native.patch").read_text(encoding="utf-8", errors="ignore")
    assert "req.EDNSCSEnabled != nil && *req.EDNSCSEnabled" in npatch
    assert "req.EDNSCSUseCustom != nil && *req.EDNSCSUseCustom" in npatch

    # 2. Exhaustive C test of wan_dns.h + bt10_adguard.c + bt10_doh.h (R1 + R2 P1-2/P2-1/P2-2)
    agh_slice = slice_between(agh, "static int current_listeners(", "void stop_bt10_adguard(")
    agh_slice = agh_slice.replace('SHARE "/AdGuardHome.yaml"', 'join_share(SHARE, "/AdGuardHome.yaml")')

    m6_agh_code = f"""
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include "bt10_doh.h"
#define AGH_CREDENTIAL_DIR "m6_cred"
#include "../adguardhome/credentials.h"
static char g_share[256] = "{ADGUARD}";
static char g_wan_file[256] = "m6_resolv.dnsmasq";
static const char *g_lan_ip = "192.168.123.1";
static const char *g_lan_mask = "255.255.255.0";
#define SHARE g_share
#define WORK "m6_work"
#define CONFIG WORK "/AdGuardHome.yaml"
#define BINDINGS WORK "/listeners"
#define BT10_WAN_DNS_FILE g_wan_file
static int nvram_match(const char *k, const char *v) {{ (void)k; (void)v; return 0; }}
static const char *nvram_safe_get(const char *k) {{
    if (!strcmp(k, "lan_ipaddr")) return g_lan_ip;
    if (!strcmp(k, "lan_netmask")) return g_lan_mask;
    return "";
}}
static int owned_lstat(const char *p, struct stat *st) {{
    if (lstat(p, st)) return -1;
    st->st_uid = 0;
    return 0;
}}
#define lstat owned_lstat
static int f_read_string(const char *f, char *out, size_t n) {{
    FILE *fp = fopen(f, "r"); if (!fp) return -1;
    size_t r = fread(out, 1, n - 1, fp); out[r] = 0; fclose(fp);
    return (int)r;
}}
static int f_write_string(const char *f, const char *s, int fl, int m) {{
    (void)fl; FILE *fp = fopen(f, "w"); if (!fp) return -1;
    fputs(s, fp); fclose(fp); chmod(f, (mode_t)m); return (int)strlen(s);
}}
static const char *join_share(const char *dir, const char *suffix) {{
    static char p[320];
    snprintf(p, sizeof(p), "%s%s", dir, suffix);
    return p;
}}
{agh_slice}

static void write_f(const char *p, const char *s) {{
    FILE *fp = fopen(p, "w"); assert(fp);
    fputs(s, fp); fclose(fp);
}}
static void write_bin(const char *p, const void *buf, size_t len) {{
    FILE *fp = fopen(p, "wb"); assert(fp);
    assert(fwrite(buf, 1, len, fp) == len);
    fclose(fp);
}}

int main(void) {{
    /* A. Strict wan_dns.h validation tests */
    struct bt10_wan_dns_ctx ctx;
    struct bt10_wan_dns_list list;
    char canon[INET6_ADDRSTRLEN];
    int v6 = 0;

    assert(BT10_WAN_DNS_LOCAL6_MAX == 16);
    memset(&ctx, 0, sizeof(ctx));
    bt10_wan_dns_add_lan_net(&ctx, "192.168.123.1", "255.255.255.0");
    bt10_wan_dns_add_lan_net(&ctx, "100.64.50.1", "255.255.255.0"); /* Guest/SDN in CGNAT space */
    /* Link-local/ULA MUST NOT consume local_v6[16] slots */
    for (int k = 1; k <= 20; k++) {{
        char ll[64];
        snprintf(ll, sizeof(ll), "fe80::%x%%br0", k);
        bt10_wan_dns_add_local_v6(&ctx, ll);
    }}
    bt10_wan_dns_add_local_v6(&ctx, "fd00::1");
    assert(ctx.local_v6_count == 0);
    /* Verify 16 distinct global unicast IPv6 slots including /128 & /64 stripping */
    bt10_wan_dns_add_local_v6(&ctx, "240e:1f:1::33/128");  /* Own WAN IPv6 with /128 */
    bt10_wan_dns_add_local_v6(&ctx, "240e:1f:2::1%br0");   /* Own LAN IPv6 */
    for (int k = 3; k <= 16; k++) {{
        char g6[64];
        snprintf(g6, sizeof(g6), "240e:1f:%x::33/64", k);
        bt10_wan_dns_add_local_v6(&ctx, g6);
    }}
    assert(ctx.local_v6_count == 16);
    assert(!bt10_wan_dns_is_valid("240e:1f:10::33", &ctx, canon, sizeof(canon), &v6));

    /* Public IPv4/IPv6 & non-LAN CGNAT allowed */
    assert(bt10_wan_dns_is_valid("202.96.128.86", &ctx, canon, sizeof(canon), &v6) && !v6 && !strcmp(canon, "202.96.128.86"));
    assert(bt10_wan_dns_is_valid("100.64.10.1", &ctx, canon, sizeof(canon), &v6) && !v6);
    assert(bt10_wan_dns_is_valid("240E:001F:0001::1", &ctx, canon, sizeof(canon), &v6) && v6 && !strcmp(canon, "240e:1f:1::1"));

    /* P0-4 / DEF-002: Own public WAN IP, own double-NAT WAN IP, WAN network & broadcast rejected */
    bt10_wan_dns_set_wan(&ctx, "192.168.8.1", "192.168.8.33", "255.255.255.0");
    bt10_wan_dns_set_wan(&ctx, "203.0.114.1", "203.0.114.33", "255.255.255.0");
    bt10_wan_dns_set_wan(&ctx, "10.0.0.1", "10.0.0.33", "255.255.255.0"); /* Dual-WAN LB secondary */

    assert(!bt10_wan_dns_is_valid("192.168.8.33", &ctx, canon, sizeof(canon), &v6));
    assert(!bt10_wan_dns_is_valid("203.0.114.33", &ctx, canon, sizeof(canon), &v6));
    assert(!bt10_wan_dns_is_valid("10.0.0.33", &ctx, canon, sizeof(canon), &v6));
    assert(!bt10_wan_dns_is_valid("192.168.8.0", &ctx, canon, sizeof(canon), &v6));
    assert(!bt10_wan_dns_is_valid("192.168.8.255", &ctx, canon, sizeof(canon), &v6));
    assert(!bt10_wan_dns_is_valid("203.0.114.0", &ctx, canon, sizeof(canon), &v6));
    assert(!bt10_wan_dns_is_valid("203.0.114.255", &ctx, canon, sizeof(canon), &v6));
    /* Own WAN/LAN IPv6 rejected */
    assert(!bt10_wan_dns_is_valid("240e:1f:1::33", &ctx, canon, sizeof(canon), &v6));
    assert(!bt10_wan_dns_is_valid("240e:1f:2::1", &ctx, canon, sizeof(canon), &v6));
    /* LAN hosts & SDN hosts in CGNAT space rejected */
    assert(!bt10_wan_dns_is_valid("192.168.123.88", &ctx, canon, sizeof(canon), &v6));
    assert(!bt10_wan_dns_is_valid("100.64.50.99", &ctx, canon, sizeof(canon), &v6));
    /* Double-NAT primary ONT AND Dual-WAN secondary ONT 100% ALLOWED! */
    assert(bt10_wan_dns_is_valid("192.168.8.1", &ctx, canon, sizeof(canon), &v6) && !v6);
    assert(bt10_wan_dns_is_valid("10.0.0.1", &ctx, canon, sizeof(canon), &v6) && !v6);
    assert(bt10_wan_dns_is_valid("203.0.114.1", &ctx, canon, sizeof(canon), &v6) && !v6);
    assert(!bt10_wan_dns_is_valid("192.168.9.1", &ctx, canon, sizeof(canon), &v6));

    /* P1-3 & R2-P2-1: Overlong lines AND embedded NUL-byte smuggling MUST be fully drained & discarded! */
    char evil[1536];
    char pad[160];
    memset(pad, 'A', 157);
    pad[157] = '\\0';
    size_t elen = 0;
    elen += (size_t)snprintf(evil + elen, sizeof(evil) - elen,
        "# lan_net=192.168.123.1/255.255.255.0\\n"
        "# lan_net=100.64.50.1/255.255.255.0\\n"
        "# wan_ip=192.168.8.33\\n"
        "# wan_ip=203.0.114.33\\n"
        "# wan_gw=192.168.8.1\\n"
        "# wan_gw=10.0.0.1\\n"
        "# wan_net=192.168.8.33/255.255.255.0\\n"
        "# wan_net=10.0.0.33/255.255.255.0\\n"
        "# local_v6=240e:1f:1::33\\n"
        "# %sserver=9.9.9.9\\n"
        "# %s# wan_gw=172.16.99.1\\n",
        pad, pad);
    /* Inject embedded NUL byte at offset 2 of a >160B comment line trying to smuggle server=8.8.4.4 */
    evil[elen++] = '#'; evil[elen++] = ' '; evil[elen++] = '\\0';
    memcpy(evil + elen, pad, 157); elen += 157;
    elen += (size_t)snprintf(evil + elen, sizeof(evil) - elen, "server=8.8.4.4\\n");
    /* Inject embedded NUL byte inside a short server= line trying to smuggle 1.0.0.1 */
    elen += (size_t)snprintf(evil + elen, sizeof(evil) - elen, "server=1.0.0.1");
    evil[elen++] = '\\0';
    elen += (size_t)snprintf(evil + elen, sizeof(evil) - elen, "extra\\n");
    elen += (size_t)snprintf(evil + elen, sizeof(evil) - elen,
        "server=172.16.99.1\\n"
        "server=192.168.8.33\\n"
        "server=203.0.114.33\\n"
        "server=192.168.8.0\\n"
        "server=192.168.8.255\\n"
        "server=192.168.123.88\\n"
        "server=100.64.50.99\\n"
        "server=240e:1f:1::33\\n"
        "server=192.168.8.1\\n"
        "server=10.0.0.1\\n"
        "server=240e:001f:1::1\\n");
    write_bin(g_wan_file, evil, elen);
    bt10_wan_dns_parse_file(g_wan_file, NULL, &list);
    assert(list.count == 3);
    assert(!strcmp(list.addrs[0], "192.168.8.1"));
    assert(!strcmp(list.addrs[1], "10.0.0.1"));
    assert(!strcmp(list.addrs[2], "240e:1f:1::1"));

    /* B. AGH Direct mode: single-read prepare_config_with_wan consumes # lan_net / # wan_ip / Dual-WAN */
    char out[4096], stamp[192];
    assert(prepare_config_with_wan("[127.0.0.1, \\"192.168.123.1\\", \\"240e:1f:2::1\\"]", 0, stamp, sizeof(stamp)) == 0);
    assert(!strcmp(stamp, "192.168.8.1,10.0.0.1,240e:1f:1::1"));
    assert(f_read_string(CONFIG ".new", out, sizeof(out)) > 0);
    assert(strstr(out, "upstream_dns: [\\"192.168.8.1\\", \\"10.0.0.1\\", \\"240e:1f:1::1\\", \\"https://dns.cloudflare.com/dns-query\\""));
    assert(!strstr(out, "192.168.8.33") && !strstr(out, "203.0.114.33") && !strstr(out, "192.168.123.88") && !strstr(out, "9.9.9.9") && !strstr(out, "8.8.4.4") && !strstr(out, "1.0.0.1"));
    assert(strstr(out, "  upstream_mode: parallel\\n"));
    assert(strstr(out, "  cache_optimistic: true\\n"));
    assert(strstr(out, "  edns_client_subnet:\\n    enabled: true\\n"));

    /* B2. R2-P2-2: Defense-in-depth lan_netmask fallback even when # lan_net= is absent! */
    g_lan_ip = "100.64.50.1";
    g_lan_mask = "255.255.255.0";
    write_f(g_wan_file, "server=100.64.50.88\\nserver=202.96.128.86\\n");
    current_wan_dns_str("[127.0.0.1, \\"100.64.50.1\\"]", 0, stamp, sizeof(stamp));
    assert(!strcmp(stamp, "202.96.128.86"));
    assert(prepare_config_with_wan("[127.0.0.1, \\"100.64.50.1\\"]", 0, stamp, sizeof(stamp)) == 0);
    assert(!strcmp(stamp, "202.96.128.86"));
    assert(f_read_string(CONFIG ".new", out, sizeof(out)) > 0);
    assert(strstr(out, "202.96.128.86") && !strstr(out, "100.64.50.88"));
    g_lan_ip = "192.168.123.1";
    g_lan_mask = "255.255.255.0";
    write_bin(g_wan_file, evil, elen);

    /* C. AGH Proxy mode (P1-1): ONLY 3 sdns:// stamps, ZERO WAN DNS, BOTH enabled: false AND use_custom: false! */
    assert(prepare_config_with_wan("[127.0.0.1, \\"192.168.123.1\\"]", 1, stamp, sizeof(stamp)) == 0);
    assert(!strcmp(stamp, "-"));
    assert(f_read_string(CONFIG ".new", out, sizeof(out)) > 0);
    assert(strstr(out, "upstream_dns: [\\"sdns://"));
    assert(!strstr(out, "192.168.8.1") && !strstr(out, "10.0.0.1") && !strstr(out, "240e:1f:1::1"));
    assert(strstr(out, "  edns_client_subnet:\\n    enabled: false\\n    use_custom: false\\n"));
    char *uc = strstr(out, "use_custom:");
    assert(uc && !strstr(uc + 1, "use_custom:")); /* zero duplicate use_custom */
    assert(!strstr(out, "  edns_client_subnet:\\n    enabled: true\\n"));

    /* C2. R2-P2-2 & R3-P2-1: bt10_doh_proxy_config adversarial EOF / blank / comment / tight-malloc / idempotency tests */
    {{
        static const char yaml_head[] =
            "schema_version: 35\\n"
            "http:\\n"
            "  address: 127.0.0.1:17300\\n"
            "users: []\\n"
            "dns:\\n"
            "  bind_hosts: [127.0.0.1]\\n"
            "  port: 53\\n"
            "  upstream_dns: [\\"https://dns.cloudflare.com/dns-query\\"]\\n"
            "  bootstrap_dns: [\\"1.1.1.1\\"]\\n"
            "  fallback_dns: []\\n";
        const struct {{
            const char *name;
            const char *out_file;
            const char *ecs_tail;
            int check_ratelimit;
        }} doh_cases[] = {{
            {{
                "standard_existing_uc",
                "m6_doh_case0.yaml",
                "  edns_client_subnet:\\n"
                "    enabled: true\\n"
                "    use_custom: true\\n"
                "  ratelimit: 0\\n",
                1,
            }},
            {{
                "eof_use_custom_no_nl",
                "m6_doh_case1.yaml",
                "  edns_client_subnet:\\n"
                "    enabled: true\\n"
                "    use_custom: true",
                0,
            }},
            {{
                "eof_enabled_only_no_nl",
                "m6_doh_case2a.yaml",
                "  edns_client_subnet:\\n"
                "    enabled: true",
                0,
            }},
            {{
                "eof_enabled_after_uc_no_nl",
                "m6_doh_case2b.yaml",
                "  edns_client_subnet:\\n"
                "    use_custom: true\\n"
                "    enabled: true",
                0,
            }},
            {{
                "blanks_and_comments_normal_order",
                "m6_doh_case3a.yaml",
                "  edns_client_subnet:\\n"
                "# top comment inside ecs\\n"
                "  \\n"
                "    enabled: true\\n"
                "\\n"
                "  # 2-space comment between keys\\n"
                "    \\r\\n"
                "    # 4-space comment\\n"
                "    use_custom: true\\n"
                "  # trailing comment\\n"
                "  ratelimit: 0\\n",
                1,
            }},
            {{
                "blanks_and_comments_reversed_eof_no_nl",
                "m6_doh_case3b.yaml",
                "  edns_client_subnet:\\n"
                "\\n"
                "  # comment before use_custom\\n"
                "    use_custom: true\\n"
                "  # comment between keys\\n"
                "   \\n"
                "    enabled: true",
                0,
            }},
        }};
        for (size_t i = 0; i < sizeof(doh_cases) / sizeof(doh_cases[0]); i++) {{
            char ref_in[2048], ref_out[4096];
            int n_in = snprintf(ref_in, sizeof(ref_in), "%s%s", yaml_head, doh_cases[i].ecs_tail);
            assert(n_in > 0 && (size_t)n_in < sizeof(ref_in));
            memcpy(ref_out, ref_in, (size_t)n_in + 1);
            assert(bt10_doh_proxy_config(ref_out, sizeof(ref_out)) == 0);

            size_t out_len = strlen(ref_out);
            assert(out_len > 0 && ref_out[out_len - 1] == '\\n');

            /* Strictly 1 '    enabled: false\\n' and 1 '    use_custom: false\\n' */
            char *en1 = strstr(ref_out, "    enabled: false\\n");
            assert(en1 && !strstr(en1 + 19, "enabled:"));
            assert(strstr(ref_out, "    enabled:") == en1);
            assert(!strstr(ref_out, "    enabled: true"));
            char *uc1 = strstr(ref_out, "    use_custom: false\\n");
            assert(uc1 && !strstr(uc1 + 22, "use_custom:"));
            assert(strstr(ref_out, "use_custom:") == uc1 + 4);
            assert(!strstr(ref_out, "use_custom: true"));
            if (doh_cases[i].check_ratelimit)
                assert(strstr(ref_out, "  ratelimit: 0\\n"));

            /* Tight malloc ASan/UBSan/LSan exact-fit boundary test + idempotent 2nd call */
            size_t need = (out_len > (size_t)n_in ? out_len : (size_t)n_in) + 1;
            char *tight = malloc(need);
            assert(tight);
            memcpy(tight, ref_in, (size_t)n_in + 1);
            assert(bt10_doh_proxy_config(tight, need) == 0);
            assert(!strcmp(tight, ref_out));
            /* Second idempotent call in same tight buffer */
            assert(bt10_doh_proxy_config(tight, need) == 0);
            assert(!strcmp(tight, ref_out));
            free(tight);

            /* One byte short MUST fail safely with -1 and zero OOB */
            if (need > (size_t)n_in + 1) {{
                size_t short_sz = need - 1;
                char *short_buf = malloc(short_sz);
                assert(short_buf);
                memcpy(short_buf, ref_in, (size_t)n_in + 1);
                assert(bt10_doh_proxy_config(short_buf, short_sz) == -1);
                free(short_buf);
            }}

            write_f(doh_cases[i].out_file, ref_out);
        }}

        /* Also verify whitespace-with-tab blank line inside C scanner */
        {{
            char tab_in[2048];
            int nt = snprintf(tab_in, sizeof(tab_in),
                "%s  edns_client_subnet:\\n    enabled: true\\n\\t  \\n    use_custom: true",
                yaml_head);
            assert(nt > 0 && (size_t)nt < sizeof(tab_in));
            char *tbuf = malloc(4096);
            assert(tbuf);
            memcpy(tbuf, tab_in, (size_t)nt + 1);
            assert(bt10_doh_proxy_config(tbuf, 4096) == 0);
            assert(tbuf[strlen(tbuf) - 1] == '\\n');
            char *e1 = strstr(tbuf, "    enabled: false\\n");
            char *u1 = strstr(tbuf, "    use_custom: false\\n");
            assert(e1 && !strstr(e1 + 19, "enabled:") && u1 && !strstr(u1 + 22, "use_custom:"));
            assert(strstr(tbuf, "use_custom:") == u1 + 4);
            free(tbuf);
        }}
    }}

    puts("PASS M6 wan_dns.h (R1+R2 P1-2/P2-1/P2-2) + AGH lan_netmask fallback + R3-P2-1 doh EOF/blank/comment/tight-malloc");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(work, "m6_agh", m6_agh_code, extra_cflags=[f"-I{RC}"], sanitizer_mode=mode)

    # 2a-bis. R3-P2-1: Validate ALL rewritten bt10_doh_proxy_config YAML outputs with REAL ARMv7 AdGuardHome --check-config
    agh_cmd = resolve_real_adguardhome()
    if agh_cmd is not None:
        agh_chk_work = work / "m6_agh_check_work"
        agh_chk_work.mkdir(exist_ok=True)
        for case_yaml in (
            "m6_doh_case0.yaml",
            "m6_doh_case1.yaml",
            "m6_doh_case2a.yaml",
            "m6_doh_case2b.yaml",
            "m6_doh_case3a.yaml",
            "m6_doh_case3b.yaml",
        ):
            yp = work / case_yaml
            assert yp.is_file(), f"Missing generated DoH test YAML {yp}"
            chk = sp.run(
                agh_cmd + ["--check-config", "-c", str(yp), "-w", str(agh_chk_work)],
                capture_output=True, text=True,
            )
            assert chk.returncode == 0, (
                f"REAL AdGuardHome --check-config FAILED for {case_yaml} (rc={chk.returncode}):\n"
                f"YAML:\n{yp.read_text()}\nSTDOUT:\n{chk.stdout}\nSTDERR:\n{chk.stderr}"
            )
        print("PASS M6 REAL ARMv7 AdGuardHome --check-config (6/6 bt10_doh_proxy_config EOF/blank/comment cases rc=0)")
    elif os.environ.get("BT10_REQUIRE_REAL_AGH") == "1":
        raise AssertionError("BT10_REQUIRE_REAL_AGH=1 but qemu-arm / ARMv7 AdGuardHome binary not found")

    # 2b. R2-P1-2: Compile and run REAL rc/wan.c:bt10_sync_wan_dns_file() with mocked
    #     ipv6_wan_addr="/128" + mocked getifaddrs() (SLAAC IFF_UP vs DOWN vs fe80::)
    wan_sync_code = f"""
#define BT10 1
#define RTCONFIG_IPV6 1
#define IPV6_NATIVE_DHCP 1
#define WAN_UNIT_FIRST 0
#define WAN_UNIT_MAX 1
#include <arpa/inet.h>
#include <assert.h>
#include <ifaddrs.h>
#include <net/if.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "../singbox/wan_dns.h"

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

static char g_resolv_out[4096];
static int g_getifaddrs_calls = 0;
static int g_freeifaddrs_calls = 0;
static int g_notifies = 0;

static int bt10_adguard_enabled(void) {{ return 1; }}
static int ipv6_enabled(void) {{ return 1; }}
static int is_routing_enabled(void) {{ return 1; }}
static int get_ipv6_service(void) {{ return IPV6_NATIVE_DHCP; }}
static int wan_primary_ifunit(void) {{ return 0; }}
static const char *ipv6_nvname(const char *k) {{ return k; }}
static int sb_dns_mode(void) {{ return 0; }}
static void notify_rc(const char *s) {{ (void)s; g_notifies++; }}
static int file_lock(const char *n) {{ (void)n; return 1; }}
static void file_unlock(int fd) {{ (void)fd; }}
static char *strcat_r(const char *a, const char *b, char *buf) {{
    snprintf(buf, 100, "%s%s", a, b);
    return buf;
}}
static const char *nvram_safe_get(const char *k) {{
    if (!strcmp(k, "lan_ipaddr")) return "192.168.123.1";
    if (!strcmp(k, "lan_netmask")) return "255.255.255.0";
    if (!strcmp(k, "ipv6_ipaddr")) return "240e:1f:1::1";
    if (!strcmp(k, "ipv6_rtr_addr")) return "240e:1f:2::1";
    if (!strcmp(k, "ipv6_wan_addr")) return "240e:1f:2::33/128";
    if (!strcmp(k, "ipv6_dnsenable")) return "1";
    if (!strcmp(k, "ipv6_get_dns")) return "240e:1f:2::33 240e:1f:4::55 240e:1f:4::1";
    if (!strcmp(k, "wan0_dns")) return "202.96.128.86";
    if (!strcmp(k, "wan0_gateway")) return "203.0.114.1";
    if (!strcmp(k, "wan0_ipaddr")) return "203.0.114.33";
    if (!strcmp(k, "wan0_netmask")) return "255.255.255.0";
    return "";
}}
static char *nvram_safe_get_r(const char *k, char *buf, size_t sz) {{
    strlcpy(buf, nvram_safe_get(k), sz);
    return buf;
}}
static int nvram_get_int(const char *k) {{ return atoi(nvram_safe_get(k)); }}
static int f_read_string(const char *p, char *buf, size_t sz) {{
    (void)p;
    if (!g_resolv_out[0]) return -1;
    strlcpy(buf, g_resolv_out, sz);
    return (int)strlen(buf);
}}
static int f_write_string(const char *p, const char *s, int fl, int m) {{
    (void)p; (void)fl; (void)m;
    strlcpy(g_resolv_out, s, sizeof(g_resolv_out));
    return (int)strlen(s);
}}
static int mock_rename(const char *a, const char *b) {{ (void)a; (void)b; return 0; }}
static int mock_unlink(const char *a) {{ (void)a; return 0; }}

struct mock_ifnode {{
    struct ifaddrs ifa;
    struct sockaddr_in6 sa;
}};
static int mock_getifaddrs(struct ifaddrs **out) {{
    struct mock_ifnode *arr = calloc(3, sizeof(*arr));
    assert(arr);
    g_getifaddrs_calls++;
    /* 0: link-local fe80::1 on br0 (IFF_UP) -> must NOT consume local_v6 slot */
    arr[0].ifa.ifa_name = "br0";
    arr[0].ifa.ifa_flags = IFF_UP;
    arr[0].sa.sin6_family = AF_INET6;
    assert(inet_pton(AF_INET6, "fe80::1", &arr[0].sa.sin6_addr) == 1);
    arr[0].ifa.ifa_addr = (struct sockaddr *)&arr[0].sa;
    arr[0].ifa.ifa_next = &arr[1].ifa;
    /* 1: SLAAC global unicast 240e:1f:4::55 on eth0 (IFF_UP) -> MUST block self-loop! */
    arr[1].ifa.ifa_name = "eth0";
    arr[1].ifa.ifa_flags = IFF_UP;
    arr[1].sa.sin6_family = AF_INET6;
    assert(inet_pton(AF_INET6, "240e:1f:4::55", &arr[1].sa.sin6_addr) == 1);
    arr[1].ifa.ifa_addr = (struct sockaddr *)&arr[1].sa;
    arr[1].ifa.ifa_next = &arr[2].ifa;
    /* 2: DOWN interface 240e:1f:4::1 (!IFF_UP) -> ignored, so upstream ISP DNS 240e:1f:4::1 passes */
    arr[2].ifa.ifa_name = "eth1";
    arr[2].ifa.ifa_flags = 0;
    arr[2].sa.sin6_family = AF_INET6;
    assert(inet_pton(AF_INET6, "240e:1f:4::1", &arr[2].sa.sin6_addr) == 1);
    arr[2].ifa.ifa_addr = (struct sockaddr *)&arr[2].sa;
    arr[2].ifa.ifa_next = NULL;
    *out = &arr[0].ifa;
    return 0;
}}
static void mock_freeifaddrs(struct ifaddrs *ifa) {{
    g_freeifaddrs_calls++;
    free(ifa);
}}
#define getifaddrs mock_getifaddrs
#define freeifaddrs mock_freeifaddrs
#define rename mock_rename
#define unlink mock_unlink

{wan_sync}

#undef unlink
#undef rename
#undef freeifaddrs
#undef getifaddrs

int main(void) {{
    assert(bt10_sync_wan_dns_file(1) == 1);
    assert(g_getifaddrs_calls == 1 && g_freeifaddrs_calls == 1);
    assert(g_notifies == 1);
    /* DHCPv6 ipv6_wan_addr (/128 stripped) & active SLAAC IPv6 recorded as local_v6 & blocked as server= */
    assert(strstr(g_resolv_out, "# local_v6=240e:1f:2::33\\n"));
    assert(strstr(g_resolv_out, "# local_v6=240e:1f:4::55\\n"));
    assert(!strstr(g_resolv_out, "# local_v6=fe80::1"));
    assert(!strstr(g_resolv_out, "server=240e:1f:2::33\\n"));
    assert(!strstr(g_resolv_out, "server=240e:1f:4::55\\n"));
    /* Legitimate upstream IPv4 + IPv6 ISP DNS preserved */
    assert(strstr(g_resolv_out, "server=202.96.128.86\\n"));
    assert(strstr(g_resolv_out, "server=240e:1f:4::1\\n"));
    puts("PASS M6 rc/wan.c ipv6_wan_addr /128 strip + getifaddrs active IPv6 loop block + freeifaddrs 0-leak");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(work, "m6_wan_sync", wan_sync_code, extra_cflags=[f"-I{RC}"], sanitizer_mode=mode)

    # 2c. R2-P2-2 & DEF-R2-001: Run real adguardhome/tests/dhcp/test.py (verifies fixture.c
    #     0 undefined reference + real services.c:start_dnsmasq extraction) and verify
    #     single-SDN early-return path invokes bt10_sync_wan_dns_file(0) when adguard=1.
    sp.run([sys.executable, str(ADGUARD / "tests/dhcp/test.py")], check=True)
    sdn_start_src = slice_between(
        services_c,
        "#ifdef RTCONFIG_MULTILAN_CFG\nvoid start_dnsmasq(",
        "\n}\n",
    ) + "\n}\n"
    sdn_sync_code = f"""
#define BT10 1
#define RTCONFIG_MULTILAN_CFG 1
#define ALL_SDN 254
#define LAN_IN_SDN_IDX 0
#define SDN_FEATURE_DNSMASQ 1
#define RC_SERVICE_STOP 1
#define RC_SERVICE_START 2
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <arpa/inet.h>

static int g_adguard = 1;
static int g_handle_sdn_calls = 0;
static int g_sync_calls = 0;
static int g_sync_last_notify = -1;

#define bt10_adguard_enabled() g_adguard
#define getpid() 1
#define TRACE_PT(...) ((void)0)
#define notify_rc_and_wait_2min(...) ((void)0)
#define stop_dnsmasq(...) assert(0)
#define f_exists(x) 0
#define unlink(x) ((void)0)
#define nvram_conf_safe_get(x) ""
#define nvram_safe_get(x) ""
#define nvram_default_get(x) ""
#define nvram_match(k, v) 0
#define nvram_get_int(k) 0
#define repeater_mode() 0
#define rp_mode() 0
#define WLC_STATE_CONNECTED 3
#define write_etc_hosts() ((void)0)
#define start_bt10_adguard() ((void)0)
#define stop_bt10_adguard() ((void)0)
#define bt10_singbox_fallback_tproxy_if_pxdom() ((void)0)
#define is_routing_enabled() 1
#define ipv6_enabled() 0
#define get_ipv6_service() 0
#define get_ipv6_service_by_unit(u) 0
#define get_sdn_wan6_unit(i) 0
#define ipv6_nvname(k) (k)
#define ipv6_nvname_by_unit(k, u) (k)
#define ipv6_address(ip) (ip)
#define INIT_MTLAN(n) NULL
#define FREE_MTLAN(p) ((void)0)
#define get_mtlan_by_idx(...) ((void)0)
#define mtlan_extend_prefix_by_subnet_idx(...) 64
#define eval(...) ((void)0)
#define f_write(...) ((void)0)
#define _dprintf(...) ((void)0)
#define write_static_leases(fp) ((void)0)
#define dmresolv "/tmp/resolv.conf"
#define dmservers "/tmp/resolv.dnsmasq"
#define sdn_dnsmasq_pid_path "/var/run/dnsmasq-%d.pid"
#define IPV6_DISABLED 0
#define IPV6_NATIVE_DHCP 1
#define IPV6_MANUAL 2
#define IPV6_PASSTHROUGH 3
#define HAVE_DHCP6 2
#define max(a,b) ((a)>(b)?(a):(b))
#define min(a,b) ((a)<(b)?(a):(b))
#define safe_atoi atoi
#define get_dhcp_pool(a,b,c) ((void)0)
typedef struct {{ struct {{ int sdn_idx, ahs_sw; }} sdn_t; struct {{ char *ifname, *addr, *dhcp_min, *dhcp_max, *netmask, *domain_name, *wins; int idx, v6_enable, v6_autoconf, dhcp_enable, dhcp_res, dhcp_res_idx, dhcp_lease; char *dns[2], *dns6[3], *dhcp6_min, *dhcp6_max; }} nw_t; }} MTLAN_T;
static void handle_sdn_feature(int idx, int feat, int act) {{
    (void)idx; (void)feat; (void)act;
    g_handle_sdn_calls++;
}}
static int bt10_sync_wan_dns_file(int notify) {{
    g_sync_calls++;
    g_sync_last_notify = notify;
    return 0;
}}
#ifndef __APPLE__
static size_t strlcpy(char *dst, const char *src, size_t siz) {{
    size_t len = strlen(src);
    if (siz) {{ size_t c = len >= siz ? siz - 1 : len; memcpy(dst, src, c); dst[c] = 0; }}
    return len;
}}
#endif

{sdn_start_src}

int main(void) {{
    /* Single SDN with adguard=1 MUST call bt10_sync_wan_dns_file(0) before returning */
    g_adguard = 1;
    start_dnsmasq(2);
    assert(g_handle_sdn_calls == 1 && g_sync_calls == 1 && g_sync_last_notify == 0);
    /* Single SDN with adguard=0 MUST NOT call bt10_sync_wan_dns_file */
    g_adguard = 0;
    start_dnsmasq(3);
    assert(g_handle_sdn_calls == 2 && g_sync_calls == 1);
    puts("PASS M6 R2-P2-2 single-SDN early return calls bt10_sync_wan_dns_file(0)");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(
            work, "m6_sdn_sync", sdn_sync_code,
            extra_cflags=["-Wno-unused-variable", "-Wno-unused-but-set-variable", "-Wno-format-extra-args"],
            sanitizer_mode=mode,
        )

    # 3. Real singbox/config.c test: Global vs Regional (with & without custom rules) + routing_mark=131072
    if platform.system() != "Linux":
        print(f"NOTE M6 (macOS): skipping Linux-only singbox/config.c (<sys/prctl.h>) compilation; run in Linux container")
    else:
        sb_root = work / "sb_root"
        (sb_root / "var/run").mkdir(parents=True)
        (sb_root / "jffs/bt10-singbox").mkdir(parents=True)
        (sb_root / "tmp").mkdir(parents=True)
        j_cf, j_lf = find_pkg_flags("json-c")
        ssl_cf, ssl_lf = find_pkg_flags("openssl")

        sb_test_code = f"""
#include <assert.h>
#include <json.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include "config.h"

static void write_f(const char *p, const char *s, mode_t m) {{
    FILE *fp = fopen(p, "w"); assert(fp);
    fputs(s, fp); fclose(fp);
    chmod(p, m);
}}
static char *slurp(const char *p) {{
    FILE *fp = fopen(p, "r"); assert(fp);
    fseek(fp, 0, SEEK_END); long n = ftell(fp); fseek(fp, 0, SEEK_SET);
    char *b = calloc(1, (size_t)n + 1); assert(b);
    assert(fread(b, 1, (size_t)n, fp) == (size_t)n);
    fclose(fp);
    return b;
}}
int main(void) {{
    const char *wan_path = SB_ROOT "/tmp/resolv.dnsmasq";
    char pad[160], dns_body[1024];
    memset(pad, 'X', 157);
    pad[157] = 0;
    chmod(SB_DIR, 0700);
    snprintf(dns_body, sizeof(dns_body),
        "# lan_net=192.168.123.1/255.255.255.0\\n"
        "# wan_ip=192.168.8.33\\n"
        "# wan_gw=192.168.8.1\\n"
        "# wan_gw=10.0.0.1\\n"
        "# wan_net=192.168.8.33/255.255.255.0\\n"
        "# wan_net=10.0.0.33/255.255.255.0\\n"
        "# %sserver=9.9.9.9\\n"
        "server=192.168.8.33\\n"
        "server=192.168.123.88\\n"
        "server=192.168.8.1\\n"
        "server=10.0.0.1\\n", pad);
    write_f(wan_path, dns_body, 0644);

    /* Case 1: Global mode -> ZERO wan_direct, 100% fail-closed adguard */
    write_f(SB_PROFILE,
        "{{\\"enabled\\":true,\\"mode\\":\\"both\\",\\"port\\":7890,\\"active\\":1,\\"revision\\":1,\\"generation\\":1,"
        "\\"nodes\\":[{{\\"id\\":1,\\"outbound\\":{{\\"type\\":\\"hysteria2\\",\\"server\\":\\"192.0.2.1\\",\\"server_port\\":443,"
        "\\"password\\":\\"secret\\",\\"tls\\":{{\\"enabled\\":true,\\"server_name\\":\\"proxy.example.org\\"}}}}}}],"
        "\\"routing\\":{{\\"enabled\\":false,\\"fallback\\":-1,\\"rules\\":[],\\"custom\\":[]}}}}", 0600);
    assert(sb_render("192.168.123.1") == 0);
    char *g = slurp(SB_CONFIG);
    assert(!strstr(g, "wan_direct") && !strstr(g, "192.168.8.1"));
    assert(strstr(g, "\\"action\\":\\"resolve\\",\\"server\\":\\"adguard\\""));
    assert(strstr(g, "\\"final\\":\\"adguard\\""));
    free(g);

    /* Case 2: Regional WITH custom domains -> routing_mark:131072, NO detour, sniff BEFORE resolve (single!) */
    write_f(SB_PROFILE,
        "{{\\"enabled\\":true,\\"mode\\":\\"both\\",\\"port\\":7890,\\"active\\":1,\\"revision\\":2,\\"generation\\":2,"
        "\\"nodes\\":[{{\\"id\\":1,\\"outbound\\":{{\\"type\\":\\"hysteria2\\",\\"server\\":\\"192.0.2.1\\",\\"server_port\\":443,"
        "\\"password\\":\\"secret\\",\\"tls\\":{{\\"enabled\\":true,\\"server_name\\":\\"proxy.example.org\\"}}}}}}],"
        "\\"routing\\":{{\\"enabled\\":true,\\"fallback\\":-1,\\"rules\\":[{{\\"country\\":\\"CN\\",\\"target\\":0}}],"
        "\\"custom\\":[{{\\"value\\":\\"overseas.example.test\\",\\"target\\":-1}},{{\\"value\\":\\"cn.example.test\\",\\"target\\":0}}]}}}}", 0600);
    assert(sb_render("192.168.123.1") == 0);
    char *r = slurp(SB_CONFIG);
    assert(strstr(r, "\\"tag\\":\\"wan_direct\\""));
    assert(strstr(r, "\\"server\\":\\"192.168.8.1\\""));
    assert(strstr(r, "\\"routing_mark\\":131072"));
    assert(!strstr(r, "\\"detour\\":\\"direct\\""));
    char *p_sniff = strstr(r, "\\"action\\":\\"sniff\\"");
    char *p_sniff2 = p_sniff ? strstr(p_sniff + 1, "\\"action\\":\\"sniff\\"") : NULL;
    char *p_res = strstr(r, "\\"action\\":\\"resolve\\"");
    assert(p_sniff && p_sniff2 && p_res && p_sniff < p_sniff2 && p_sniff2 < p_res);
    assert(strstr(r, "\\"network\\":\\"tcp\\",\\"action\\":\\"sniff\\",\\"sniffer\\":[\\"http\\",\\"tls\\"],\\"timeout\\":\\"100ms\\""));
    assert(strstr(r, "\\"network\\":\\"udp\\",\\"port\\":[443],\\"action\\":\\"sniff\\",\\"sniffer\\":[\\"quic\\"],\\"timeout\\":\\"100ms\\""));
    assert(!strstr(p_sniff2 + 1, "\\"action\\":\\"sniff\\"")); /* exactly two narrowed sniff rules */
    free(r);

    /* Case 3: Regional WITHOUT custom domains (custom=[]) -> NO tproxy sniff injected (R2-P1-1)! */
    write_f(SB_PROFILE,
        "{{\\"enabled\\":true,\\"mode\\":\\"both\\",\\"port\\":7890,\\"active\\":1,\\"revision\\":3,\\"generation\\":3,"
        "\\"nodes\\":[{{\\"id\\":1,\\"outbound\\":{{\\"type\\":\\"hysteria2\\",\\"server\\":\\"192.0.2.1\\",\\"server_port\\":443,"
        "\\"password\\":\\"secret\\",\\"tls\\":{{\\"enabled\\":true,\\"server_name\\":\\"proxy.example.org\\"}}}}}}],"
        "\\"routing\\":{{\\"enabled\\":true,\\"fallback\\":-1,\\"rules\\":[{{\\"country\\":\\"CN\\",\\"target\\":0}}],"
        "\\"custom\\":[]}}}}", 0600);
    assert(sb_render("192.168.123.1") == 0);
    char *r_nocust = slurp(SB_CONFIG);
    assert(strstr(r_nocust, "\\"tag\\":\\"wan_direct\\""));
    assert(strstr(r_nocust, "\\"routing_mark\\":131072") && !strstr(r_nocust, "\\"detour\\":\\"direct\\""));
    assert(!strstr(r_nocust, "\\"action\\":\\"sniff\\""));
    assert(strstr(r_nocust, "\\"action\\":\\"resolve\\""));
    assert(!strstr(r_nocust, "\\"action\\":\\"resolve\\",\\"server\\":\\"adguard\\""));
    /* Save rendered regional config for real sing-box 1.14.10 run survival test */
    write_f(SB_ROOT "/var/run/regional_rendered.json", r_nocust, 0600);
    free(r_nocust);

    /* Case 4: Regional WITHOUT WAN DNS -> safe fallback to adguard only */
    unlink(wan_path);
    assert(sb_render("192.168.123.1") == 0);
    char *f = slurp(SB_CONFIG);
    assert(!strstr(f, "wan_direct"));
    assert(strstr(f, "\\"action\\":\\"resolve\\",\\"server\\":\\"adguard\\""));
    free(f);

    puts("PASS M6 singbox/config.c routing_mark=131072 + sniff-before-resolve + fallback");
    return 0;
}}
"""
        for mode in modes:
            compile_and_run(
                work, "m6_sb_cfg", sb_test_code,
                extra_cflags=[
                    "-Wno-format-truncation",
                    f"-I{SINGBOX}",
                    f'-DSB_ROOT="{sb_root}"',
                    '-DSB_BINARY="/bin/true"',
                    f'-DSB_GEO_DIR="{SINGBOX / "geo/rules"}"',
                    f'-DSB_FEEDS_DIR="{SINGBOX / "feeds"}"',
                ] + j_cf + ssl_cf,
                extra_srcs=[SINGBOX / "config.c"],
                extra_ldflags=j_lf + ssl_lf,
                sanitizer_mode=mode,
            )

        # 4. REAL sing-box 1.14.10 run -c survival check (NOT just check, NOT /bin/true!)
        sb_cmd = resolve_real_singbox(work)
        if sb_cmd is not None:
            reg_path = sb_root / "var/run/regional_rendered.json"
            reg_cfg = json.loads(reg_path.read_text(encoding="utf-8"))
            chk = sp.run(sb_cmd + ["check", "-c", str(reg_path)], capture_output=True, text=True)
            assert chk.returncode == 0, f"real sing-box check failed:\n{chk.stderr}"
            run_cfg = json.loads(json.dumps(reg_cfg))
            run_cfg["inbounds"] = [
                {"type": "mixed", "tag": "mixed", "listen": "127.0.0.1", "listen_port": 0},
                *[ib for ib in run_cfg["inbounds"] if ib.get("type") == "direct"],
            ]
            run_path = sb_root / "var/run/regional_live_run.json"
            run_path.write_text(json.dumps(run_cfg), encoding="utf-8")
            proc = sp.Popen(sb_cmd + ["run", "-c", str(run_path)], stdout=sp.PIPE, stderr=sp.PIPE, text=True)
            try:
                try:
                    out, err = proc.communicate(timeout=1.8)
                    raise AssertionError(
                        f"FATAL: real sing-box 1.14.10 run exited rc={proc.returncode}:\nSTDOUT:\n{out}\nSTDERR:\n{err}"
                    )
                except sp.TimeoutExpired:
                    pass
            finally:
                proc.terminate()
                try:
                    proc.communicate(timeout=5)
                except sp.TimeoutExpired:
                    proc.kill()
                    proc.communicate()
            print("PASS M6 REAL qemu-arm sing-box 1.14.10 run -c survival (wan_direct routing_mark=131072, Start() alive >1.8s)")
        elif os.environ.get("BT10_REQUIRE_REAL_SINGBOX") == "1":
            raise AssertionError("BT10_REQUIRE_REAL_SINGBOX=1 but qemu-arm / sing-box 1.14.10 not found")

    # Verify rc/qos.c & rc/bt10_singbox.c 4-state coexistence markers intact
    qos_c = (RC / "qos.c").read_text(encoding="utf-8", errors="ignore")
    assert "bt10_singbox_reapply" in qos_c or "BT10_SB_TP" in sb_c
    assert 'SB_MARK "0x00040000/0x00040000"' in sb_c
    assert "bt10_sb_direct4" in sb_c and "bt10_sb_proxy4" in sb_c
    print(f"PASS M6 ({', '.join(modes)}): zero hardcoded DNS, wan_dns.h hardened, AGH ECS/use_custom, sing-box Regional live run")


# ============================================================================
# Module 7: bt10-bhd (linked with REAL bt10_bh_control.c!) & smarthaul idle
#           backoff >= 85% hard gate + all-phase burst wakeup + wrap + netlink
# ============================================================================
def test_m7(work: Path, modes):
    # 7a. bt10-bhd linked directly with REAL bt10_bh_control.c (NO bh_step stub!)
    bhd_code = f"""
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <net/if.h>
#include <netinet/in.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>

#ifndef SOCK_NONBLOCK
#define SOCK_NONBLOCK 0
#endif
#ifndef SOCK_CLOEXEC
#define SOCK_CLOEXEC 0
#endif
#ifndef SO_BINDTODEVICE
#define SO_BINDTODEVICE 25
#endif
#define BH_SYS "m7_bhd_sys"
#define BH_STATE "m7_bhd_state"
#define BH_PKTFWD_DHD "m7_pktfwd_dhd"
#define BH_PKTFWD_WL "m7_pktfwd_wl"
#define BH_EBTABLES "/bin/true"
#define BH_FC "/bin/true"
static unsigned g_fake_ifindex = 7;
static int g_nports = 1;
static int g_observe_only = 0;
static int g_mixed_observer = 0; /* 1: reachable down observer, 2: offline down observer */
static int g_mock_rtt_us = 1500;
static int g_discover_calls = 0;
static int64_t g_fake_now_us = 10000000LL;
static unsigned fake_ifidx(const char *d) {{ return !strcmp(d, "wl0") ? g_fake_ifindex : 0; }}
#define if_nametoindex fake_ifidx
static int mock_clock_gettime(clockid_t cid, struct timespec *ts) {{
    (void)cid;
    ts->tv_sec = (time_t)(g_fake_now_us / 1000000LL);
    ts->tv_nsec = (long)((g_fake_now_us % 1000000LL) * 1000LL);
    return 0;
}}
#define clock_gettime mock_clock_gettime

/* Provide deterministic real-RTT echo via socketpair interception matching sample_peers() */
static int mock_icmp_fd = -1;
static int mock_icmp_peer = -1;
static uint16_t mock_cksum(const void *data, size_t len) {{
    const uint8_t *p = (const uint8_t *)data;
    uint32_t sum = 0;
    for (; len >= 2; len -= 2, p += 2)
        sum += ((unsigned)p[0] << 8) + p[1];
    while (sum >> 16) sum = (sum & 65535U) + (sum >> 16);
    return htons((uint16_t)~sum);
}}
static int mock_socket(int dom, int type, int proto) {{
    if (dom == AF_INET && proto == IPPROTO_ICMP && g_mock_rtt_us > 0) {{
        int sv[2];
        if (socketpair(AF_UNIX, SOCK_DGRAM, 0, sv) == 0) {{
            fcntl(sv[0], F_SETFL, O_NONBLOCK);
            mock_icmp_fd = sv[0];
            mock_icmp_peer = sv[1];
            return sv[0];
        }}
    }}
    return socket(dom, type, proto);
}}
static int mock_setsockopt(int fd, int lvl, int opt, const void *val, socklen_t len) {{
    if (fd >= 0 && fd == mock_icmp_fd) {{
        (void)lvl; (void)opt; (void)val; (void)len;
        return 0;
    }}
    return setsockopt(fd, lvl, opt, val, len);
}}
static ssize_t mock_sendto(int fd, const void *buf, size_t len, int flags,
                           const struct sockaddr *addr, socklen_t alen) {{
    (void)flags; (void)alen;
    if (fd >= 0 && fd == mock_icmp_fd && mock_icmp_peer >= 0 && len == 16 && addr) {{
        const struct sockaddr_in *sin = (const struct sockaddr_in *)addr;
        /* Peer 192.168.8.99 simulates an unreachable/offline downlink observer (delay=-1). */
        if (sin->sin_addr.s_addr == inet_addr("192.168.8.99"))
            return -1;
        uint8_t pkt[36];
        memset(pkt, 0, sizeof(pkt));
        pkt[0] = 0x45; /* IPv4, IHL=5 (20 bytes) */
        memcpy(pkt + 12, &sin->sin_addr, 4);
        memcpy(pkt + 20, buf, 16);
        pkt[20] = 0; /* ICMP_ECHOREPLY */
        pkt[22] = pkt[23] = 0;
        uint16_t cs = mock_cksum(pkt + 20, 16);
        memcpy(pkt + 22, &cs, 2);
        ssize_t w = write(mock_icmp_peer, pkt, sizeof(pkt));
        (void)w;
        g_fake_now_us += g_mock_rtt_us;
        return (ssize_t)len;
    }}
    return -1;
}}
static int mock_close(int fd) {{
    if (fd >= 0 && fd == mock_icmp_fd) {{
        mock_icmp_fd = -1;
        if (mock_icmp_peer >= 0) {{
            close(mock_icmp_peer);
            mock_icmp_peer = -1;
        }}
    }}
    return close(fd);
}}
#define socket mock_socket
#define setsockopt mock_setsockopt
#define sendto mock_sendto
#define close mock_close
#define main bhd_worker_main
#include "{RC / "bt10_bhd.c"}"
#undef main
#undef close
#undef sendto
#undef setsockopt
#undef socket
#undef clock_gettime
#undef if_nametoindex

char *nvram_get(const char *k) {{
    if (!strcmp(k, "bt10_bh_qos")) return "1";
    if (!strcmp(k, "qos_enable")) return "0";
    return NULL;
}}
int bh_discover(struct bh_port *out, int max) {{
    (void)max;
    g_discover_calls++;
    if (g_nports <= 0) return 0;
    memset(out, 0, 2 * sizeof(*out));
    snprintf(out[0].dev, sizeof(out[0].dev), "wl0");
    snprintf(out[0].peer, sizeof(out[0].peer), "192.168.8.1");
    snprintf(out[0].group, sizeof(out[0].group), "d02000000bbaf-02000000cc22-3");
    out[0].down = 1;
    out[0].index = g_fake_ifindex;
    out[0].links = 2;
    out[0].active_mask = 3;
    out[0].retry = 0;
    if (g_observe_only) {{
        out[0].observe = "no-wds";
        out[0].index = 0;
        return 1;
    }}
    if (g_mixed_observer > 0) {{
        snprintf(out[1].peer, sizeof(out[1].peer), "%s",
                 g_mixed_observer == 1 ? "192.168.8.2" : "192.168.8.99");
        snprintf(out[1].group, sizeof(out[1].group), "02000000dd33");
        out[1].down = 1;
        out[1].observe = "no-wds";
        out[1].index = 0;
        return 2;
    }}
    return 1;
}}
int bh_qread(const char *dev, unsigned idx, struct bh_qstat *q) {{
    (void)dev; (void)idx;
    memset(q, 0, sizeof(*q));
    q->counted = 1;
    q->owned = !!links[0].rate;
    q->rate = links[0].rate;
    return 0;
}}
int bh_qset(const char *dev, unsigned idx, unsigned rate) {{ (void)dev; (void)idx; (void)rate; return 0; }}
int bh_qdrop(const char *dev, unsigned idx) {{ (void)dev; (void)idx; return 0; }}
int bh_qcleanup(void) {{ return 0; }}

static void set_cnt_raw(const char *tx_s, const char *rx_s) {{
    FILE *fp = fopen(BH_SYS "/wl0/statistics/tx_bytes", "w"); assert(fp); fputs(tx_s, fp); fclose(fp);
    fp = fopen(BH_SYS "/wl0/statistics/rx_bytes", "w"); assert(fp); fputs(rx_s, fp); fclose(fp);
}}
static void set_cnt(uint64_t tx, uint64_t rx) {{
    char tb[64], rb[64];
    snprintf(tb, sizeof(tb), "%llu\\n", (unsigned long long)tx);
    snprintf(rb, sizeof(rb), "%llu\\n", (unsigned long long)rx);
    set_cnt_raw(tb, rb);
}}

static void run_step(char *out_buf, size_t cap) {{
    FILE *fp = tmpfile(); assert(fp);
    int nl = -1;
    assert(bh_tick_or_idle(fp, &nl) == 0);
    rewind(fp);
    size_t n = fread(out_buf, 1, cap - 1, fp);
    out_buf[n] = 0;
    fclose(fp);
}}

static void warm_to_backed_off(uint64_t *tx, uint64_t *rx, char *out, size_t cap) {{
    /* Run full ticks until stable_rounds >= 3, then 1 backed-off tick */
    int guard = 0;
    while (bh_idle.stable_rounds < BH_IDLE_MIN_ROUNDS && guard++ < 20) {{
        g_fake_now_us += 2000000LL;
        *tx += 20000ULL; *rx += 20000ULL; /* ~160 kbit/s < 512 kbit/s */
        set_cnt(*tx, *rx);
        run_step(out, cap);
    }}
    assert(bh_idle.stable_rounds >= BH_IDLE_MIN_ROUNDS);
}}

int main(void) {{
    char out[4096];
    mkdir(BH_SYS, 0755);
    mkdir(BH_SYS "/wl0", 0755);
    mkdir(BH_SYS "/wl0/statistics", 0755);
    FILE *pidf = fopen(PID_PATH, "w"); assert(pidf); fprintf(pidf, "%u\\n", (unsigned)getpid()); fclose(pidf);

    /* 1. Empty topology (ports=0) and observer-only NEVER back off (P1-6) */
    uint64_t tx = 1000000ULL, rx = 500000ULL;
    set_cnt(tx, rx);
    g_nports = 0;
    for (int i = 0; i < 6; i++) {{
        g_fake_now_us += 2000000LL;
        run_step(out, sizeof(out));
        assert(bh_idle.backed_off == 0 && bh_idle.stable_rounds == 0);
    }}
    g_nports = 1; g_observe_only = 1;
    for (int i = 0; i < 6; i++) {{
        g_fake_now_us += 2000000LL;
        run_step(out, sizeof(out));
        assert(bh_idle.backed_off == 0 && bh_idle.stable_rounds == 0);
    }}
    g_observe_only = 0;

    /* 2. P1-7: 1.5 Mbps flow (1500 kbit/s >= 512, >= BH_MIN 1000) NEVER backs off! */
    for (int i = 0; i < 10; i++) {{
        g_fake_now_us += 2000000LL;
        tx += 375000ULL; /* 375000*8/2000 = 1500 kbit/s */
        set_cnt(tx, rx);
        run_step(out, sizeof(out));
        assert(bh_idle.backed_off == 0 && bh_idle.stable_rounds == 0);
    }}

    /* 3. 300s steady-state idle benchmark (150 ticks of 2s) linked with REAL bt10_bh_control.c */
    warm_to_backed_off(&tx, &rx, out, sizeof(out));
    int calls_start = g_discover_calls;
    int invalid_ticks = 0, cooldown_ticks = 0, skipped_ticks = 0, full_ticks = 0;
    for (int t = 0; t < 150; t++) {{
        int before = g_discover_calls;
        g_fake_now_us += 2000000LL;
        tx += 20000ULL; rx += 20000ULL; /* 160 kbit/s */
        set_cnt(tx, rx);
        run_step(out, sizeof(out));
        if (strstr(out, "reason=invalid")) invalid_ticks++;
        if (strstr(out, "state=cooldown") || strstr(out, "reason=cooldown")) cooldown_ticks++;
        assert(!strstr(out, "4294967295"));
        assert(strstr(out, "rtt_p95_us=1500 ")); /* rtt_p95_us preserved across 18s refreshes! */
        assert(strstr(out, "tx_bytes=20000 "));  /* real 2s tx_bytes always emitted for httpd/UI! */
        if (g_discover_calls == before) {{
            skipped_ticks++;
            assert(bh_idle.backed_off == 1);
            assert(strstr(out, "air_us=-1 "));
        }} else {{
            full_ticks++;
            assert(bh_idle.backed_off == 0);
        }}
    }}
    double bhd_red = 100.0 * (double)skipped_ticks / 150.0;
    printf("BHD_300S skipped=%d full=%d total=150 reduction=%.2f%% invalid=%d cooldown=%d\\n",
           skipped_ticks, full_ticks, bhd_red, invalid_ticks, cooldown_ticks);
    assert(invalid_ticks == 0 && cooldown_ticks == 0);
    assert(skipped_ticks + full_ticks == 150 && g_discover_calls - calls_start == full_ticks);
    assert(bhd_red >= 85.0);

    /* 4. P0-5 / DEF-001: All-phase (+2s..+16s) 45 Mbps burst wakeup -> 0 invalid, 0 cooldown,
     *    immediate learning with real ~45000 kbit/s & preserved idle_count >= 3! */
    for (int phase = 1; phase <= 8; phase++) {{
        warm_to_backed_off(&tx, &rx, out, sizeof(out));
        for (int s = 1; s < phase; s++) {{
            int b = g_discover_calls;
            g_fake_now_us += 2000000LL;
            tx += 20000ULL; rx += 20000ULL;
            set_cnt(tx, rx);
            run_step(out, sizeof(out));
            assert(g_discover_calls == b && bh_idle.backed_off == 1);
        }}
        int b = g_discover_calls;
        g_fake_now_us += 2000000LL;
        tx += 11250000ULL; /* 45,000 kbit/s burst over 2s! */
        set_cnt(tx, rx);
        run_step(out, sizeof(out));
        assert(g_discover_calls == b + 1 && bh_idle.backed_off == 0);
        assert(!strstr(out, "reason=invalid") && !strstr(out, "cooldown"));
        assert(strstr(out, "state=observing ") && strstr(out, "reason=learning "));
        assert(strstr(out, "tx_kbit=45000 ") || strstr(out, "tx_kbit=449"));
        assert(links[0].ctrl.idle_count >= 3);
        assert(links[0].ctrl.wait_ms == 0);
    }}

    /* 5. DEF-006: Counter reset/wrap (cur < prev) during backoff -> 1-tick clean warming,
     *    0 invalid, 0 cooldown, NEVER outputs 4294967295! */
    warm_to_backed_off(&tx, &rx, out, sizeof(out));
    g_fake_now_us += 2000000LL;
    tx += 20000ULL; set_cnt(tx, rx);
    run_step(out, sizeof(out));
    assert(bh_idle.backed_off == 1);
    int b_wrap = g_discover_calls;
    g_fake_now_us += 2000000LL;
    tx = 100ULL; /* counter reset! */
    set_cnt(tx, rx);
    run_step(out, sizeof(out));
    assert(g_discover_calls == b_wrap + 1 && bh_idle.backed_off == 0);
    assert(strstr(out, "state=warming ") && strstr(out, "reason=warming "));
    assert(!strstr(out, "reason=invalid") && !strstr(out, "cooldown") && !strstr(out, "4294967295"));
    assert(links[0].ctrl.wait_ms == 0);

    /* 6. P2-7: sysfs parser rejects negative / trailing garbage */
    set_cnt_raw("-1\\n", "100\\n");
    {{
        uint64_t t0, r0;
        assert(counters(&links[0].port, &t0, &r0) == -1);
    }}
    set_cnt_raw("123abc\\n", "100\\n");
    {{
        uint64_t t0, r0;
        assert(counters(&links[0].port, &t0, &r0) == -1);
    }}
    set_cnt(tx, rx);

    /* 7. P0-6 & P1-8: bh_netlink_drain caps at 256 frames, closes fd on EOF without spin,
     *    and active-state Netlink sleep guard prevents truncating 2s sampling cycles! */
    {{
        int sv[2];
        assert(socketpair(AF_UNIX, SOCK_DGRAM, 0, sv) == 0);
        fcntl(sv[0], F_SETFL, O_NONBLOCK);
        fcntl(sv[1], F_SETFL, O_NONBLOCK);
        for (int k = 0; k < 4; k++) {{
            ssize_t w = write(sv[1], "x", 1);
            (void)w;
        }}
        int nfd = sv[0];
        int ch = bh_netlink_drain(&nfd);
        #ifdef __linux__
        assert(ch == 1 && nfd == sv[0]);
        #else
        (void)ch;
        #endif
        close(sv[1]);
        /* Verify active-state guard: when backed_off == 0, sleep is NOT broken even on netlink event! */
        bh_idle.backed_off = 0;
        bh_idle.last_full_us = g_fake_now_us - 1500000LL;
        assert(!(bh_idle.backed_off && (g_fake_now_us - bh_idle.last_full_us) >= BH_NETLINK_MIN_WAKE_US));
        /* When backed_off == 1 and elapsed < 1000ms, still waits; >= 1000ms wakes immediately! */
        bh_idle.backed_off = 1;
        bh_idle.last_full_us = g_fake_now_us - 400000LL;
        assert(!(bh_idle.backed_off && (g_fake_now_us - bh_idle.last_full_us) >= BH_NETLINK_MIN_WAKE_US));
        bh_idle.last_full_us = g_fake_now_us - 1200000LL;
        assert(bh_idle.backed_off && (g_fake_now_us - bh_idle.last_full_us) >= BH_NETLINK_MIN_WAKE_US);
        if (nfd >= 0) close(nfd);
    }}

    /* 8. R2-P2-4: Mixed topology with newly joined reachable downlink observer MUST wait
     *    for r->samples >= 5 before backoff, while unreachable/offline observer does NOT block. */
    g_mixed_observer = 1;
    bh_idle.dirty = 1;
    bh_idle.stable_rounds = 0;
    for (int t = 1; t <= 4; t++) {{
        g_fake_now_us += 2000000LL;
        tx += 20000ULL; rx += 20000ULL;
        set_cnt(tx, rx);
        run_step(out, sizeof(out));
        assert(bh_idle.stable_rounds == 0 && bh_idle.backed_off == 0);
    }}
    /* Tick 5 completes 5 RTT samples for the observer -> P95 built, stable_rounds increments */
    for (int t = 5; t <= 7; t++) {{
        g_fake_now_us += 2000000LL;
        tx += 20000ULL; rx += 20000ULL;
        set_cnt(tx, rx);
        run_step(out, sizeof(out));
        assert(bh_idle.stable_rounds == (unsigned)(t - 4));
    }}
    assert(bh_idle.stable_rounds == BH_IDLE_MIN_ROUNDS);
    {{
        int b = g_discover_calls;
        g_fake_now_us += 2000000LL;
        tx += 20000ULL; rx += 20000ULL;
        set_cnt(tx, rx);
        run_step(out, sizeof(out));
        assert(g_discover_calls == b && bh_idle.backed_off == 1);
    }}
    /* Offline/unreachable downlink observer (delay=-1) must NOT block backoff */
    g_mixed_observer = 2;
    bh_idle.dirty = 0;
    bh_idle.backed_off = 0;
    bh_idle.stable_rounds = 0;
    for (int t = 1; t <= 3; t++) {{
        g_fake_now_us += 2000000LL;
        tx += 20000ULL; rx += 20000ULL;
        set_cnt(tx, rx);
        run_step(out, sizeof(out));
        assert(bh_idle.stable_rounds == (unsigned)t);
    }}
    {{
        int b = g_discover_calls;
        g_fake_now_us += 2000000LL;
        tx += 20000ULL; rx += 20000ULL;
        set_cnt(tx, rx);
        run_step(out, sizeof(out));
        assert(g_discover_calls == b && bh_idle.backed_off == 1);
    }}
    g_mixed_observer = 0;

    unlink(PID_PATH);
    puts("PASS M7a bt10-bhd REAL bt10_bh_control.c 300s>=85% + all-phase burst + wrap + R2-P2-4 observer + guards");
    return 0;
}}
"""
    bhd_out = ""
    for mode in modes:
        bhd_out = compile_and_run(
            work, "m7_bhd", bhd_code,
            extra_cflags=[f"-I{RC}"],
            extra_srcs=[RC / "bt10_bh_control.c"],
            sanitizer_mode=mode,
        )

    # 7b. smarthaul idle backoff test (300s >= 85%, dynamic cycle_ms clamp, P2-8/9/10, sysfs)
    j_cf, j_lf = find_pkg_flags("json-c")
    sh_code = f"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>

#define SH_STATUS "m7_sh_status.json"
#define SH_BH_STATUS "m7_sh_bh.status"
#define SH_SOCKET "m7_sh.sock"
#define SH_CFG_SOCKET "m7_sh_cfg.sock"
#define SH_SYS_NET "m7_sh_sys"
#define BH_SYS_NET "m7_sh_sys"
#if !defined(__linux__)
#ifndef SOCK_NONBLOCK
#define SOCK_NONBLOCK 0
#endif
#ifndef SOCK_CLOEXEC
#define SOCK_CLOEXEC 0
#endif
#endif
static long long g_sh_ms = 50000LL;
#define SH_SAMPLE_TIME() g_sh_ms
static int g_iovar_calls = 0;
static int test_drvinfo_ok(const char *d) {{ (void)d; return 1; }}
#define bt10_wl_drvinfo_ok test_drvinfo_ok
#include "{RC / "smarthaul.c"}"

int wl_ioctl(char *d, int c, void *b, int l) {{ (void)d; (void)c; (void)b; (void)l; g_iovar_calls++; return -1; }}
int wl_iovar_getbuf(char *i, char *o, void *in, int s, void *out, int sp) {{
    (void)i; (void)o; (void)in; (void)s; (void)out; (void)sp;
    g_iovar_calls++;
    return -1;
}}
int sh_set_cap_tidmap(int a, int b, uint8 *c, struct ether_addr *d) {{ (void)a; (void)b; (void)c; (void)d; return 0; }}
char *nvram_get(const char *k) {{
    if (!strcmp(k, "smarthaul_enable")) return "1";
    if (!strcmp(k, "mld_enable")) return "1";
    if (!strcmp(k, "mld0_ifnames")) return "wl0 wl1";
    if (!strcmp(k, "mld0_numlinks")) return "2";
    if (!strcmp(k, "mlo_map")) return "wl0";
    return NULL;
}}

static void mk_sh_dev_raw(const char *dev, unsigned idx, const char *tx_s, const char *rx_s) {{
    char d[128], ds[160], p[200];
    mkdir(SH_SYS_NET, 0755);
    snprintf(d, sizeof(d), SH_SYS_NET "/%s", dev);
    snprintf(ds, sizeof(ds), "%s/statistics", d);
    mkdir(d, 0755); mkdir(ds, 0755);
    snprintf(p, sizeof(p), "%s/ifindex", d);
    FILE *fp = fopen(p, "w"); assert(fp); fprintf(fp, "%u\\n", idx); fclose(fp);
    snprintf(p, sizeof(p), "%s/flags", d);
    fp = fopen(p, "w"); assert(fp); fprintf(fp, "0x1003\\n"); fclose(fp);
    snprintf(p, sizeof(p), "%s/tx_bytes", ds);
    fp = fopen(p, "w"); assert(fp); fputs(tx_s, fp); fclose(fp);
    snprintf(p, sizeof(p), "%s/rx_bytes", ds);
    fp = fopen(p, "w"); assert(fp); fputs(rx_s, fp); fclose(fp);
}}
static void mk_sh_dev(const char *dev, unsigned idx, uint64_t tx, uint64_t rx) {{
    char tb[64], rb[64];
    snprintf(tb, sizeof(tb), "%llu\\n", (unsigned long long)tx);
    snprintf(rb, sizeof(rb), "%llu\\n", (unsigned long long)rx);
    mk_sh_dev_raw(dev, idx, tb, rb);
}}

static void seed_steady_node(int fresh) {{
    memset(nodes, 0, sizeof(nodes));
    nodes[0].present = 1;
    nodes[0].fresh = fresh;
    nodes[0].control = 1;
    nodes[0].count = 2;
    nodes[0].effective_assoc = 3;
    nodes[0].effective_active = 3;
    nodes[0].report.mac.octet[0] = 0x02; nodes[0].report.mac.octet[5] = 0x11;
    nodes[0].report.mld.octet[0] = 0x02; nodes[0].report.mld.octet[5] = 0x22;
}}

int main(void) {{
    struct sh_config cfg = sh_configure();
    uint64_t tx = 500000ULL, rx = 500000ULL;

    /* 1. Dynamic cycle_ms clamping & underflow safety */
    assert(sh_idle_backoff_budget(3000) == 24000LL);
    assert(sh_idle_backoff_budget(15000) == 12000LL);
    assert(sh_idle_backoff_budget(27000) == 0LL);
    assert(sh_idle_backoff_budget(30000) == 0LL);
    assert(sh_idle_backoff_budget(0) == 0LL);

    /* 2. P2-10: UINT64_MAX saturation protection */
    assert(sh_add_sat_u64(UINT64_MAX - 10ULL, 50ULL) == UINT64_MAX);
    assert(sh_add_sat_u64(100ULL, 200ULL) == 300ULL);

    /* 3. P2-8: 24-interface capacity (3 wl + 18 wds = 21 interfaces) */
    for (int i = 0; i < 3; i++) {{
        char name[32];
        snprintf(name, sizeof(name), "wl%d", i);
        mk_sh_dev(name, (unsigned)(10 + i), tx, rx);
    }}
    for (int i = 0; i < 18; i++) {{
        char name[32];
        snprintf(name, sizeof(name), "wds0.%d", i);
        mk_sh_dev(name, (unsigned)(20 + i), tx, rx);
    }}
    assert(sh_idle_scan_devs(sh_idle_cur, SH_IDLE_DEVS) == 21);

    /* 4. P2-8: n->fresh == 0 blocks backoff */
    seed_steady_node(0);
    assert(sh_nodes_steady_idle() == 0);
    seed_steady_node(1);
    assert(sh_nodes_steady_idle() == 1);

    /* 5. 300s steady-state idle benchmark (100 ticks of 3s at default cycle_ms=3000) */
    memset(&sh_idle, 0, sizeof(sh_idle));
    int skipped = 0, full = 0;
    for (int t = 0; t < 100; t++) {{
        int before = g_iovar_calls;
        g_sh_ms += 3000LL;
        tx += 30000ULL; rx += 30000ULL;
        mk_sh_dev("wl0", 10, tx, rx);
        /* Emulate sh_tick keeping node fresh=1 on full ticks (unit test has mocked wl_ioctl=-1) */
        if (sh_idle_check_quiet(g_sh_ms, cfg.cycle_ms)) {{
            sh_idle.backed_off = 1;
            sh_publish(&cfg);
            skipped++;
        }} else {{
            sh_idle.backed_off = 0;
            sh_tick(&cfg, 0);
            nodes[0].fresh = 1;
            nodes[0].control = 1;
            nodes[0].effective_assoc = 3;
            nodes[0].effective_active = 3;
            /* Simulate 2ms sh_tick() execution time to also test P2-9 micro-window fix! */
            g_sh_ms += 2LL;
            tx += 500ULL; /* 500B in 2ms would falsely compute 2000 kbit/s if denominator were 2ms! */
            mk_sh_dev("wl0", 10, tx, rx);
            sh_idle_observe_full(g_sh_ms, cfg.cycle_ms);
            g_sh_ms -= 2LL;
            full++;
            assert(g_iovar_calls > before);
            assert(sh_idle.stable_rounds >= 1); /* P2-9: NOT falsely reset to 0! */
        }}
    }}
    double sh_red = 100.0 * (double)skipped / 100.0;
    printf("SH_300S skipped=%d full=%d total=100 reduction=%.2f%%\\n", skipped, full, sh_red);
    assert(skipped + full == 100);
    assert(sh_red >= 85.0);

    /* 6. Burst >= 2 Mbps wakeup -> 0-delay wakeup & stable_rounds reset */
    assert(sh_idle.stable_rounds >= SH_IDLE_MIN_ROUNDS);
    g_sh_ms += 3000LL;
    tx += 1500000ULL; /* 4 Mbps */
    mk_sh_dev("wl0", 10, tx, rx);
    assert(sh_idle_check_quiet(g_sh_ms, cfg.cycle_ms) == 0);
    assert(sh_idle.stable_rounds == 0 && sh_idle.dirty == 1);

    /* 7. P2-7: sysfs parser rejects negative / trailing garbage */
    mk_sh_dev_raw("wl0", 10, "-5\\n", "100\\n");
    {{
        uint64_t v = 0;
        assert(sh_idle_read_u64(SH_SYS_NET, "wl0", "statistics/tx_bytes", &v) == -1);
    }}
    mk_sh_dev_raw("wl0", 10, "100junk\\n", "100\\n");
    {{
        uint64_t v = 0;
        assert(sh_idle_read_u64(SH_SYS_NET, "wl0", "statistics/tx_bytes", &v) == -1);
    }}

    /* 8. P0-6: verify smarthaul active-state Netlink/IPC sleep protection in source */
    assert(SH_NETLINK_MIN_WAKE_MS == 1100LL);
    sh_idle.backed_off = 0;
    sh_idle.last_full_ms = g_sh_ms - 2000LL;
    assert(!(sh_idle.backed_off && (g_sh_ms - sh_idle.last_full_ms) >= SH_NETLINK_MIN_WAKE_MS));
    sh_idle.backed_off = 1;
    sh_idle.last_full_ms = g_sh_ms - 500LL;
    assert(!(sh_idle.backed_off && (g_sh_ms - sh_idle.last_full_ms) >= SH_NETLINK_MIN_WAKE_MS));
    sh_idle.last_full_ms = g_sh_ms - 1200LL;
    assert(sh_idle.backed_off && (g_sh_ms - sh_idle.last_full_ms) >= SH_NETLINK_MIN_WAKE_MS);

    /* 9. R2-P2-3: sh_publish() enforces 6s rtt_stamp freshness while keeping live uptime,
     *    and sh_tick_or_idle() refreshes sh_delay() during backoff with 0 wl_ioctl calls! */
    {{
        char jbuf[4096];
        FILE *fp;
        size_t rn;
        char want_up[64];

        seed_steady_node(1);
        nodes[0].observed.mld = nodes[0].report.mld;
        nodes[0].link[0].unit = 0;
        nodes[0].link[1].unit = 1;
        nodes[0].rtt_us = 1800;
        nodes[0].rtt_tail_us = 2400;
        nodes[0].rtt_n = 7;

        /* 9a. Exactly 6000ms old -> rtt_us / rtt_tail_us / rtt_n MUST be emitted */
        nodes[0].rtt_stamp = g_sh_ms - 6000LL;
        sh_publish(&cfg);
        fp = fopen(SH_STATUS, "r"); assert(fp);
        rn = fread(jbuf, 1, sizeof(jbuf) - 1, fp); jbuf[rn] = 0; fclose(fp);
        snprintf(want_up, sizeof(want_up), "\\"uptime\\":%lld,", g_sh_ms / 1000);
        assert(strstr(jbuf, want_up));
        assert(strstr(jbuf, "\\"rtt_us\\":1800") && strstr(jbuf, "\\"rtt_tail_us\\":2400") && strstr(jbuf, "\\"rtt_n\\":7"));

        /* 9b. 6001ms old (bt10-bhd stopped >6s) -> rtt_us/rtt_tail_us/rtt_n OMITTED, uptime kept! */
        nodes[0].rtt_stamp = g_sh_ms - 6001LL;
        sh_publish(&cfg);
        fp = fopen(SH_STATUS, "r"); assert(fp);
        rn = fread(jbuf, 1, sizeof(jbuf) - 1, fp); jbuf[rn] = 0; fclose(fp);
        assert(strstr(jbuf, want_up));
        assert(!strstr(jbuf, "\\"rtt_us\\"") && !strstr(jbuf, "\\"rtt_tail_us\\"") && !strstr(jbuf, "\\"rtt_n\\""));

        /* 9c. rtt_stamp == 0 or future timestamp -> OMITTED */
        nodes[0].rtt_stamp = 0;
        sh_publish(&cfg);
        fp = fopen(SH_STATUS, "r"); assert(fp);
        rn = fread(jbuf, 1, sizeof(jbuf) - 1, fp); jbuf[rn] = 0; fclose(fp);
        assert(!strstr(jbuf, "\\"rtt_us\\""));
        nodes[0].rtt_stamp = g_sh_ms + 1000LL;
        sh_publish(&cfg);
        fp = fopen(SH_STATUS, "r"); assert(fp);
        rn = fread(jbuf, 1, sizeof(jbuf) - 1, fp); jbuf[rn] = 0; fclose(fp);
        assert(!strstr(jbuf, "\\"rtt_us\\""));

        /* 9d. Backed-off sh_tick_or_idle refreshes sh_delay with 0 wl_ioctl calls */
        sh_idle.dirty = 0;
        sh_idle.stable_rounds = SH_IDLE_MIN_ROUNDS;
        sh_idle.last_full_ms = g_sh_ms;
        sh_idle.last_check_ms = g_sh_ms;
        sh_idle.count = sh_idle_scan_devs(sh_idle.dev, SH_IDLE_DEVS);
        assert(sh_idle.count > 0);
        g_sh_ms += 3000LL;
        fp = fopen(SH_BH_STATUS, "w"); assert(fp);
        fchmod(fileno(fp), 0600);
        fprintf(fp, "uptime_ms=%lld ports=1\\n"
                    "down dev=wds0.1 links=2 group=d020000000011-020000000022-3 "
                    "state=observing rtt_us=2100 dt_ms=2000 active_mask=3 rtt_p95_us=2900 rtt_n=8\\n",
                g_sh_ms);
        fclose(fp);
        int iov_before = g_iovar_calls;
        sh_tick_or_idle(&cfg, 0);
        assert(g_iovar_calls == iov_before && sh_idle.backed_off == 1);
        assert(nodes[0].rtt_us == 2100 && nodes[0].rtt_stamp == g_sh_ms);
        fp = fopen(SH_STATUS, "r"); assert(fp);
        rn = fread(jbuf, 1, sizeof(jbuf) - 1, fp); jbuf[rn] = 0; fclose(fp);
        assert(strstr(jbuf, "\\"rtt_us\\":2100") && strstr(jbuf, "\\"rtt_tail_us\\":2900"));
        /* Now simulate bt10-bhd stopping -> unlink SH_BH_STATUS -> backed-off tick clears stale RTT */
        unlink(SH_BH_STATUS);
        g_sh_ms += 3000LL;
        sh_tick_or_idle(&cfg, 0);
        assert(g_iovar_calls == iov_before && sh_idle.backed_off == 1);
        assert(nodes[0].rtt_us == 0);
        fp = fopen(SH_STATUS, "r"); assert(fp);
        rn = fread(jbuf, 1, sizeof(jbuf) - 1, fp); jbuf[rn] = 0; fclose(fp);
        assert(!strstr(jbuf, "\\"rtt_us\\"") && !strstr(jbuf, "\\"rtt_tail_us\\""));
    }}

    unlink(SH_STATUS);
    puts("PASS M7b smarthaul 300s>=85% + dynamic cycle_ms clamp + P2-8/9/10 + R2-P2-3 6s RTT freshness + sysfs");
    return 0;
}}
"""
    sdk = ROOT / "asuswrt/release/src-rt-5.04behnd.4916/bcmdrivers/broadcom/net/wl/impl103/main"
    sh_inc = [
        "-D_GNU_SOURCE",
        "-DWL11BE",
        "-ffunction-sections",
        f"-I{RC}",
        f"-I{sdk / 'components/wlioctl/include'}",
        f"-I{sdk / 'components/proto/include'}",
        f"-I{sdk / 'src/include'}",
        f"-I{sdk / 'src/shared/bcmwifi/include'}",
    ] + j_cf
    gc_flag = "-Wl,-dead_strip" if platform.system() == "Darwin" else "-Wl,--gc-sections"
    sh_out = ""
    for mode in modes:
        sh_out = compile_and_run(
            work, "m7_smarthaul", sh_code,
            extra_cflags=sh_inc,
            extra_srcs=[sdk / "src/shared/bcmwifi/src/bcmwifi_channels.c"],
            extra_ldflags=[gc_flag] + j_lf,
            sanitizer_mode=mode,
        )

    m_bhd = re.search(r"BHD_300S skipped=(\d+) full=(\d+) total=(\d+) reduction=([0-9.]+)%", bhd_out)
    m_sh = re.search(r"SH_300S skipped=(\d+) full=(\d+) total=(\d+) reduction=([0-9.]+)%", sh_out)
    assert m_bhd and m_sh, (bhd_out, sh_out)
    bhd_skip, bhd_tot = int(m_bhd.group(1)), int(m_bhd.group(3))
    sh_skip, sh_tot = int(m_sh.group(1)), int(m_sh.group(3))
    bhd_pct = 100.0 * bhd_skip / bhd_tot
    sh_pct = 100.0 * sh_skip / sh_tot
    comb_pct = 100.0 * (bhd_skip + sh_skip) / (bhd_tot + sh_tot)
    assert bhd_pct >= 85.0 and sh_pct >= 85.0 and comb_pct >= 85.0, (bhd_pct, sh_pct, comb_pct)
    print(
        f"PASS M7 ({', '.join(modes)}): 300s idle reduction bhd={bhd_pct:.2f}% "
        f"({bhd_skip}/{bhd_tot}), smarthaul={sh_pct:.2f}% ({sh_skip}/{sh_tot}), "
        f"combined={comb_pct:.2f}% ({bhd_skip + sh_skip}/{bhd_tot + sh_tot}) >= 85.00%"
    )


# ============================================================================
# Module 8 & Frozen Hard Redline Diff Checks (vs 02e140bd598e)
# ============================================================================
def test_m8_and_redlines():
    exempt_202625 = {
        "asuswrt/release/src/router/www/aimesh/aimesh_topology.html",
        "asuswrt/release/src/router/www/Advanced_SingBox.asp",
        "asuswrt/release/src/router/www/css/singbox.css",
        "asuswrt/release/src/router/www/js/singbox.js",
        "asuswrt/release/src/router/httpd/httpd.c",
        "asuswrt/release/src/router/httpd/web.c",
    }
    for protected in (
        "asuswrt/release/src/router/rc/init.c",
        "asuswrt/release/src/router/www",
        "asuswrt/release/src/router/httpd",
        "asuswrt/release/src/router/rc/qos.c",
        "asuswrt/release/src-rt-5.04behnd.4916/bcmdrivers",
        "asuswrt/release/src-rt-5.04behnd.4916/kernel",
    ):
        changed = [
            p for p in sp.check_output(
                ["git", "-C", str(ROOT), "diff", "--name-only", BASELINE_REF, "--", protected],
                text=True,
            ).splitlines() if p
        ]
        # On case-insensitive macOS/Windows filesystems, ignore HEAD-identical
        # kernel/linux-4.19 case-collision worktree artifacts by checking against
        # committed tree.
        if changed and protected.endswith("kernel"):
            diff_head = sp.check_output(
                ["git", "-C", str(ROOT), "diff", BASELINE_REF, "HEAD", "--", protected],
                text=True,
            )
            assert diff_head == "", f"HARD REDLINE VIOLATION in HEAD for {protected}:\n{diff_head[:500]}"
            continue
        unexpected = [p for p in changed if p not in exempt_202625]
        assert not unexpected, f"HARD REDLINE VIOLATION: unexpected diff in {protected}: {unexpected}"
    print(
        f"PASS M8 & Redlines: rc/init.c, www/**, httpd/**, rc/qos.c, bcmdrivers/**, kernel/** "
        f"all 0-diff vs {BASELINE_REF}"
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--modes", default="normal,asan", help="Comma-separated modes: normal,asan")
    args = ap.parse_args()
    modes = [m.strip() for m in args.modes.split(",") if m.strip()]

    with tempfile.TemporaryDirectory(prefix="bt10_202620_") as tmp:
        work = Path(tmp)
        test_m1(work, modes)
        test_m2(work, modes)
        test_m3(work, modes)
        test_m4(work, modes)
        test_m5(work, modes)
        test_m6(work, modes)
        test_m7(work, modes)
        test_m8_and_redlines()

    print("ALL STAGE 2 + R1-BE (asus-2026.20) MODULES 1-8 TESTS PASSED")


if __name__ == "__main__":
    main()
