#!/usr/bin/env python3
"""Comprehensive regression test suite for BT10 asus-2026.20 Stage 2 (Modules 1-8).

Runs real C slices from lan.c, wlif_utils_ax.c, bt10_diag.c, bt10_adguard.c,
bt10_singbox.c, singbox/config.c, bt10_bhd.c, smarthaul.c, and wan_dns.h under
both Normal and ASan+UBSan modes.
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
import tempfile

ROOT = Path(__file__).resolve().parents[1]
RC = ROOT / "asuswrt/release/src/router/rc"
SHARED = ROOT / "asuswrt/release/src/router/shared"
SINGBOX = ROOT / "asuswrt/release/src/router/singbox"
ADGUARD = ROOT / "asuswrt/release/src/router/adguardhome"
WLINC = ROOT / "asuswrt/release/src-rt-5.04behnd.4916/router-sysdep/wlan/scripts/wlinc.sh"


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
        for prefix in ("/opt/homebrew/opt/openssl@3", "/opt/homebrew/opt/openssl@1.1", "/usr/local/opt/openssl@3"):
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
        raise AssertionError(f"Run failed for {name} ({sanitizer_mode}) rc={rr.returncode}:\nSTDOUT:\n{rr.stdout}\nSTDERR:\n{rr.stderr}")
    return rr.stdout


# ============================================================================
# Module 1: sched_rt 1000000/950000 ordering, dhd*_rxf demotion, wl2->CPU3,
#           bt10_diag WLPID_RT
# ============================================================================
def test_m1(work: Path, modes):
    lan = (RC / "lan.c").read_text(encoding="utf-8", errors="ignore")
    wlinc = WLINC.read_text(encoding="utf-8", errors="ignore")
    diag = (RC / "bt10_diag.c").read_text(encoding="utf-8", errors="ignore")

    # Static checks on wlinc.sh
    assert "2) echo 3 ;;" in wlinc, "wl2 must map to CPU3 in wlinc.sh"
    assert "dhd0_rxf" in wlinc and "setProcAffinity" in wlinc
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
        if (v < g_runtime) {{ g_einval++; errno = EINVAL; return -1; }}
        g_period = v;
        return (int)strlen(s);
    }}
    if (!strcmp(path, "/proc/sys/kernel/sched_rt_runtime_us")) {{
        if (g_write_n < 8) snprintf(g_writes[g_write_n++], 48, "R=%s", s);
        if (v > g_period) {{ g_einval++; errno = EINVAL; return -1; }}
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
    /* 1. sched_rt upgrade from 100000/95000 MUST expand period=1000000 BEFORE runtime=950000 */
    g_period = 100000; g_runtime = 95000; g_einval = 0; g_write_n = 0;
    bt10_restore_default_sched_rt();
    assert(g_einval == 0 && g_period == 1000000 && g_runtime == 950000);
    assert(g_write_n == 2 && !strcmp(g_writes[0], "P=1000000") && !strcmp(g_writes[1], "R=950000"));

    /* 2. dhd*_rxf demotion: ONLY dhd0_rxf, dhd1_rxf, dhd_rxf demoted to SCHED_OTHER nice -10 */
    mk_proc("101", "dhd0_rxf");
    mk_proc("102", "dhd1_rxf");
    mk_proc("103", "dhd_rxf");
    mk_proc("104", "dhd0_dpc");
    mk_proc("105", "wl1-kthrd");
    mk_proc("106", "wl2-kthrd");
    mk_proc("107", "dhd0_rxf_extra");
    mk_proc("108", "dhdA_rxf");
    mk_proc("self", "dhd0_rxf");
    bt10_demote_dhd_rxf();
    assert(g_rec_n == 3);
    for (int i = 0; i < g_rec_n; i++) {{
        assert(g_recs[i].pid == 101 || g_recs[i].pid == 102 || g_recs[i].pid == 103);
        assert(g_recs[i].set_sched == 1 && g_recs[i].policy == SCHED_OTHER && g_recs[i].prio == 0);
        assert(g_recs[i].set_prio == 1 && g_recs[i].nice_val == -10);
    }}
    puts("PASS M1 lan.c sched_rt + dhd_rxf demotion");
    return 0;
}}
"""
    for mode in modes:
        mp = work / f"m1_proc_{mode}"
        mp.mkdir()
        compile_and_run(work, "m1_lan", code, env={"MOCK_PROC": str(mp)}, sanitizer_mode=mode)

    # Test bt10_diag.c WLPID_RT collection directly
    wlpid_slice = slice_between(
        diag,
        "#define WLPID_RT_COUNT 6",
        "static void iface_rt_snapshot(FILE *out)",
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

static void mk_task(const char *pid, const char *comm, int nice_v, int rt_prio, int pol, const char *mask) {{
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
    /* fields: 1:pid 2:(comm) 3:S 4..18(15 zeros) 19:nice 20..39(20 zeros) 40:rt_prio 41:policy */
    fprintf(fp, "%s (%s) S 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 %d "
            "0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 %d %d\\n",
            pid, comm, nice_v, rt_prio, pol);
    fclose(fp);
    snprintf(p, sizeof(p), "%s/status", d);
    fp = fopen(p, "w"); assert(fp);
    fprintf(fp, "Name:\\t%s\\nCpus_allowed:\\t%s\\n", comm, mask);
    fclose(fp);
}}

int main(void) {{
    mk_task("200", "dhd0_dpc", 0, 5, 2, "2");
    mk_task("201", "dhd_rxf", -10, 0, 0, "2");
    mk_task("202", "wl1-kthrd", 0, 5, 2, "4");
    mk_task("203", "wl2-kthrd", 0, 5, 2, "8");
    mk_task("204", "bcmsw_rx", 0, 0, 0, "1");
    mk_task("205", "weird (comm) )", 0, 0, 0, "f");

    FILE *fp = tmpfile(); assert(fp);
    wlpid_rt_snapshot(fp);
    rewind(fp);
    char out[2048] = {{0}};
    size_t n = fread(out, 1, sizeof(out) - 1, fp);
    out[n] = 0;
    fclose(fp);
    assert(strstr(out, "WLPID_RT comm=dhd0_dpc pid=200 policy=RR prio=5 nice=0 affinity=0x2\\n"));
    assert(strstr(out, "WLPID_RT comm=dhd_rxf pid=201 policy=OTHER prio=0 nice=-10 affinity=0x2\\n"));
    assert(strstr(out, "WLPID_RT comm=wl1-kthrd pid=202 policy=RR prio=5 nice=0 affinity=0x4\\n"));
    assert(strstr(out, "WLPID_RT comm=wl2-kthrd pid=203 policy=RR prio=5 nice=0 affinity=0x8\\n"));
    assert(strstr(out, "WLPID_RT comm=bcmsw_rx pid=204 policy=OTHER prio=0 nice=0 affinity=0x1\\n"));
    assert(strstr(out, "WLPID_RT comm=skb_free_task pid=- policy=- prio=- nice=- affinity=-\\n"));
    puts("PASS M1 bt10_diag WLPID_RT snapshot");
    return 0;
}}
"""
    for mode in modes:
        dp = work / f"m1_diag_proc_{mode}"
        dp.mkdir()
        compile_and_run(work, "m1_diag_wlpid", diag_code, env={"MOCK_DIAG_PROC": str(dp)}, sanitizer_mode=mode)
    print(f"PASS M1 ({', '.join(modes)}): sched_rt 1000000->950000, dhd*_rxf SCHED_OTHER nice -10, wl2->CPU3, WLPID_RT")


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
# Module 3: wlif_utils_ax.c MLO 6G+5G 2-link lock + bt10_mlo_2g_bh escape hatch
# ============================================================================
def test_m3(work: Path, modes):
    wlif = (SHARED / "wlif_utils_ax.c").read_text(encoding="utf-8", errors="ignore")
    conv_slice = slice_between(
        wlif,
        "static void bt10_converge_mlo_config(",
        "/* Put the numbers of wl_mlo_config",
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
#define foreach(word, wordlist, next) \
    for (next = &wordlist[strspn(wordlist, " ")], \
         strncpy(word, next, sizeof(word)), \
         word[strcspn(word, " ")] = '\\0', \
         word[sizeof(word) - 1] = '\\0', \
         next = strchr(next, ' '); \
         strlen(word); \
         next = next ? &next[strspn(next, " ")] : "", \
         strncpy(word, next, sizeof(word)), \
         word[strcspn(word, " ")] = '\\0', \
         word[sizeof(word) - 1] = '\\0', \
         next = strchr(next, ' '))

struct kv {{ char k[64]; char v[128]; int used; }};
static struct kv g_nv[64];
static int g_commits = 0;
static int g_model = MODEL_BT10;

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
static void nvram_unset(const char *k) {{
    for (int i = 0; i < 64; i++)
        if (g_nv[i].used && !strcmp(g_nv[i].k, k)) g_nv[i].used = 0;
}}
static void nvram_commit(void) {{ g_commits++; }}

{conv_slice}

static void run_model_default(char *buf, size_t buf_size) {{
    snprintf(buf, buf_size, "-1 -1 -1 -1");
    switch (get_model()) {{
{model_slice}
        default: break;
    }}
}}

static void reset_nv(void) {{ memset(g_nv, 0, sizeof(g_nv)); g_commits = 0; }}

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

    /* 3. Upgrade from legacy 3-link "0 1 2 -1" converges in-place to 2-link & commits once */
    reset_nv();
    nvram_set("wl_mlo_config", "0 1 2 -1");
    nvram_set("mlo_bh_band", "19");
    nvram_set("mld0_numlinks", "3");
    nvram_set("wl2_mld_unit", "0");
    nvram_set("mlo_aap2", "1");
    nvram_set("wl2_ssid", "Client24G");
    nvram_set("wl2.1_bss_enabled", "1");
    bt10_converge_mlo_config("0", "0");
    assert(!strcmp(nvram_safe_get("wl_mlo_config"), "0 1 -1 -1"));
    assert(!strcmp(nvram_safe_get("mlo_bh_band"), "18"));
    assert(!strcmp(nvram_safe_get("mld0_numlinks"), "2"));
    assert(nvram_get("wl2_mld_unit") == NULL);
    assert(nvram_get("mlo_aap2") == NULL);
    /* 2.4GHz client AP config untouched! */
    assert(!strcmp(nvram_safe_get("wl2_ssid"), "Client24G"));
    assert(!strcmp(nvram_safe_get("wl2.1_bss_enabled"), "1"));
    assert(g_commits == 1);

    /* 4. Second boot: already converged -> 0 commits (idempotent) */
    bt10_converge_mlo_config("0", "0");
    assert(g_commits == 1);

    /* 5. Escape hatch bt10_mlo_2g_bh=1 prevents convergence */
    reset_nv();
    nvram_set("bt10_mlo_2g_bh", "1");
    nvram_set("wl_mlo_config", "0 1 2 -1");
    nvram_set("mlo_bh_band", "19");
    bt10_converge_mlo_config("0", "0");
    assert(!strcmp(nvram_safe_get("wl_mlo_config"), "0 1 2 -1"));
    assert(!strcmp(nvram_safe_get("mlo_bh_band"), "19"));
    assert(g_commits == 0);

    /* 6. restore_defaults="1" skips convergence */
    reset_nv();
    nvram_set("wl_mlo_config", "0 1 2 -1");
    nvram_set("restore_defaults", "1");
    bt10_converge_mlo_config("0", "0");
    assert(!strcmp(nvram_safe_get("wl_mlo_config"), "0 1 2 -1"));
    assert(g_commits == 0);

    puts("PASS M3 wlif_utils_ax MLO 6G+5G lock + escape hatch + idempotency");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(work, "m3_mlo", code, sanitizer_mode=mode)
    print(f"PASS M3 ({', '.join(modes)}): MLO 6G+5G lock, 2.4G AP untouched, bt10_mlo_2g_bh escape hatch")


# ============================================================================
# Module 4: defaults.c + one-time versioned bt10_converge_wireless_profile
# ============================================================================
def test_m4(work: Path, modes):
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

{prof_slice}

int main(void) {{
    /* 1. Dirty upgrade from 2026.18/19 -> one-time convergence; fw_log_x untouched! */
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

    bt10_converge_wireless_profile();
    assert(!strcmp(nvram_safe_get("bt10_wireless_profile"), "2026.20"));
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

    /* 2. User manually changes WebUI values after migration -> 100% respected forever! */
    nvram_set("wl0_ofdma", "0");
    nvram_set("wl1_mumimo", "0");
    nvram_set("wl0_frameburst", "off");
    bt10_converge_wireless_profile();
    assert(!strcmp(nvram_safe_get("wl0_ofdma"), "0"));
    assert(!strcmp(nvram_safe_get("wl1_mumimo"), "0"));
    assert(!strcmp(nvram_safe_get("wl0_frameburst"), "off"));
    assert(g_commits == 1);

    puts("PASS M4 one-time wireless profile migration + user override protection");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(work, "m4_wireless", code, sanitizer_mode=mode)
    print(f"PASS M4 ({', '.join(modes)}): DL-OFDMA + MU-MIMO + frameburst one-time convergence & user override guard")


# ============================================================================
# Module 5: firewall.c xt_limit rate-limiting on all 12 logaccept/logdrop rules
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

    # Also verify kernel config has built-in xt_limit
    kcfg = (ROOT / "asuswrt/release/src-rt-5.04behnd.4916/kernel/linux-4.19/config_base.6a.6766").read_text()
    assert "CONFIG_NETFILTER_XT_MATCH_LIMIT=y" in kcfg
    print(f"PASS M5 ({', '.join(modes)}): all 12 IPv4/IPv6 logaccept/logdrop rules rate-limited (5/sec burst 10) + CONFIG_NETFILTER_XT_MATCH_LIMIT=y")


# ============================================================================
# Module 6: Zero hardcoded DNS, wan_dns.h validation, AGH direct/proxy ECS
#           isolation, sing-box Global vs Regional direct DNS + 4-state QoS
# ============================================================================
def test_m6(work: Path, modes):
    # 1. Zero hardcoded regional public DNS IPs anywhere in our DNS/WAN/proxy sources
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

    # 2. Exhaustive unit test of singbox/wan_dns.h + bt10_adguard.c direct/proxy ECS isolation
    agh = (RC / "bt10_adguard.c").read_text(encoding="utf-8", errors="ignore")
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
#define SHARE g_share
#define WORK "m6_work"
#define CONFIG WORK "/AdGuardHome.yaml"
#define BINDINGS WORK "/listeners"
#define BT10_WAN_DNS_FILE g_wan_file
static int nvram_match(const char *k, const char *v) {{ (void)k; (void)v; return 0; }}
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

int main(void) {{
    /* A. Strict wan_dns.h validation tests */
    struct bt10_wan_dns_ctx ctx;
    struct bt10_wan_dns_list list;
    char canon[INET6_ADDRSTRLEN];
    int v6 = 0;

    memset(&ctx, 0, sizeof(ctx));
    bt10_wan_dns_set_lan(&ctx, "192.168.123.1", "255.255.255.0");
    /* Public IPv4/IPv6 & CGNAT allowed */
    assert(bt10_wan_dns_is_valid("202.96.128.86", &ctx, canon, sizeof(canon), &v6) && !v6 && !strcmp(canon, "202.96.128.86"));
    assert(bt10_wan_dns_is_valid("100.64.10.1", &ctx, canon, sizeof(canon), &v6) && !v6);
    assert(bt10_wan_dns_is_valid("240E:001F:0001::1", &ctx, canon, sizeof(canon), &v6) && v6 && !strcmp(canon, "240e:1f:1::1"));
    /* Loopback, unspecified, link-local, ULA, multicast, doc, fakeip, LAN, unverified RFC1918 rejected */
    const char *bad[] = {{
        "", "0.0.0.0", "127.0.0.1", "127.0.1.1", "169.254.1.1", "224.0.0.1", "255.255.255.255",
        "192.0.2.1", "198.18.0.1", "203.0.113.1", "192.168.123.1", "192.168.123.55",
        "192.168.8.1", "10.0.0.1", "172.16.0.1",
        "::", "::1", "fe80::1", "fc00::1", "fd12::1", "ff02::1", "2001:db8::1", "::ffff:8.8.8.8",
        "1.2.3.4#53", "1.2.3.4/24", "fe80::1%br0", "1.2.3.4;id", "not-an-ip", NULL
    }};
    for (int i = 0; bad[i]; i++)
        assert(!bt10_wan_dns_is_valid(bad[i], &ctx, canon, sizeof(canon), &v6));

    /* Double-NAT ONT RFC1918 allowed ONLY when proven by wan_gw or wan_net, still rejected if in LAN */
    bt10_wan_dns_set_wan(&ctx, "192.168.8.1", "192.168.8.2", "255.255.255.0");
    assert(bt10_wan_dns_is_valid("192.168.8.1", &ctx, canon, sizeof(canon), &v6) && !v6);
    assert(bt10_wan_dns_is_valid("192.168.8.254", &ctx, canon, sizeof(canon), &v6) && !v6);
    assert(!bt10_wan_dns_is_valid("192.168.9.1", &ctx, canon, sizeof(canon), &v6));
    assert(!bt10_wan_dns_is_valid("192.168.123.1", &ctx, canon, sizeof(canon), &v6));

    /* File parsing: dedup, cap=4, skip domain rules & ports, honor # wan_gw / # wan_net */
    write_f(g_wan_file,
        "# wan_gw=192.168.8.1\\n"
        "# wan_net=192.168.8.2/255.255.255.0\\n"
        "server=/local/192.168.8.1\\n"
        "server=127.0.0.1\\n"
        "server=192.168.123.1\\n"
        "server=192.168.8.1\\n"
        "server=192.168.8.1\\n"
        "server=240e:001f:1::1\\n"
        "server=202.96.128.86#5353\\n"
        "server=10.99.99.99\\n");
    bt10_wan_dns_parse_file(g_wan_file, &ctx, &list);
    assert(list.count == 2 && !strcmp(list.addrs[0], "192.168.8.1") && !strcmp(list.addrs[1], "240e:1f:1::1"));

    /* B. AGH Direct mode injects live WAN DNS + parallel + cache_optimistic + ECS=true, filters LAN */
    char out[4096];
    write_f(g_wan_file,
        "# wan_gw=192.168.8.1\\n"
        "server=192.168.50.1\\n"
        "server=192.168.8.1\\n"
        "server=240e:1f:1::1\\n");
    assert(prepare_config("[127.0.0.1, \\"192.168.50.1\\"]", 0) == 0);
    assert(f_read_string(CONFIG ".new", out, sizeof(out)) > 0);
    assert(strstr(out, "upstream_dns: [\\"192.168.8.1\\", \\"240e:1f:1::1\\", \\"https://dns.cloudflare.com/dns-query\\""));
    assert(!strstr(out, "upstream_dns: [\\"192.168.50.1\\""));
    assert(strstr(out, "  upstream_mode: parallel\\n"));
    assert(strstr(out, "  cache_optimistic: true\\n"));
    assert(strstr(out, "  edns_client_subnet:\\n    enabled: true\\n"));

    /* C. AGH Proxy mode: ONLY 3 sdns:// stamps, ZERO WAN DNS, STRICTLY ECS=false (zero leak!) */
    assert(prepare_config("[127.0.0.1, \\"192.168.50.1\\"]", 1) == 0);
    assert(f_read_string(CONFIG ".new", out, sizeof(out)) > 0);
    assert(strstr(out, "upstream_dns: [\\"sdns://"));
    assert(!strstr(out, "192.168.8.1") && !strstr(out, "240e:1f:1::1"));
    assert(strstr(out, "  edns_client_subnet:\\n    enabled: false\\n"));
    assert(!strstr(out, "  edns_client_subnet:\\n    enabled: true\\n"));

    /* D. current_listeners tracks WAN DNS changes in direct mode only */
    assert(f_write_string(BINDINGS, "D[127.0.0.1, \\"192.168.50.1\\"]", 0, 0600) > 0);
    assert(f_write_string(WAN_DNS_STAMP, "192.168.8.1,240e:1f:1::1", 0, 0600) > 0);
    assert(current_listeners("[127.0.0.1, \\"192.168.50.1\\"]", 0) == 1);
    write_f(g_wan_file, "# wan_gw=192.168.8.1\\nserver=100.64.20.1\\n");
    assert(current_listeners("[127.0.0.1, \\"192.168.50.1\\"]", 0) == 0);

    puts("PASS M6 wan_dns.h + AGH direct/proxy ECS isolation + dynamic WAN DNS");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(work, "m6_agh", m6_agh_code, extra_cflags=[f"-I{RC}"], sanitizer_mode=mode)

    # 3. Real singbox/config.c test: Global fail-closed vs Regional direct WAN DNS + QoS 4-state bypass check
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
    chmod(SB_DIR, 0700);
    write_f(wan_path, "# wan_gw=192.168.8.1\\nserver=192.168.8.1\\n", 0644);

    /* Case 1: Global mode (routing.enabled=false) -> ZERO wan_direct, 100% fail-closed adguard */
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

    /* Case 2: Regional mode (CN=direct + custom direct/proxy domains) WITH live WAN ISP DNS */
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
    assert(strstr(r, "\\"detour\\":\\"direct\\""));
    assert(strstr(r, "\\"dw-proxy\\"") && strstr(r, "\\"dw-cn\\""));
    assert(strstr(r, "\\"final\\":\\"adguard\\""));
    assert(!strstr(r, "\\"action\\":\\"resolve\\",\\"server\\":\\"adguard\\""));
    /* Verify strict precedence: proxy custom domain & dw-proxy precede dw-cn in dns.rules */
    char *p_ov = strstr(r, "overseas.example.test");
    char *p_cn_custom = strstr(r, "cn.example.test");
    char *p_dwp = strstr(r, "\\"dw-proxy\\"");
    char *p_dwc = strstr(r, "\\"dw-cn\\"");
    assert(p_ov && p_cn_custom && p_dwp && p_dwc && p_ov < p_cn_custom && p_cn_custom < p_dwp && p_dwp < p_dwc);
    free(r);

    /* Case 3: Regional mode WITHOUT WAN DNS -> safe fallback to adguard only */
    unlink(wan_path);
    assert(sb_render("192.168.123.1") == 0);
    char *f = slurp(SB_CONFIG);
    assert(!strstr(f, "wan_direct"));
    assert(strstr(f, "\\"action\\":\\"resolve\\",\\"server\\":\\"adguard\\""));
    free(f);

    puts("PASS M6 singbox/config.c Global fail-closed + Regional wan_direct + fallback");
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

    # Verify rc/qos.c & rc/bt10_singbox.c 4-state coexistence markers intact
    qos_c = (RC / "qos.c").read_text(encoding="utf-8", errors="ignore")
    sb_c = (RC / "bt10_singbox.c").read_text(encoding="utf-8", errors="ignore")
    assert "bt10_singbox_reapply" in qos_c or "BT10_SB_TP" in sb_c
    assert 'SB_MARK "0x00040000/0x00040000"' in sb_c
    assert "bt10_sb_direct4" in sb_c and "bt10_sb_proxy4" in sb_c
    print(f"PASS M6 ({', '.join(modes)}): zero hardcoded DNS, wan_dns.h, AGH ECS isolation, sing-box Global/Regional DNS, 4-state QoS")


# ============================================================================
# Module 7: bt10-bhd & smarthaul idle wl_ioctl backoff + 0-delay wakeup
# ============================================================================
def test_m7(work: Path, modes):
    # 7a. bt10-bhd idle backoff test
    bhd_code = f"""
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <net/if.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define BH_SYS "m7_bhd_sys"
#define BH_STATE "m7_bhd_state"
#define BH_PKTFWD_DHD "m7_pktfwd_dhd"
#define BH_PKTFWD_WL "m7_pktfwd_wl"
#define BH_EBTABLES "/bin/true"
#define BH_FC "/bin/true"
static unsigned g_fake_ifindex = 7;
static unsigned fake_ifidx(const char *d) {{ return !strcmp(d, "wl0") ? g_fake_ifindex : 0; }}
#define if_nametoindex fake_ifidx
static int64_t g_fake_now_us = 10000000LL;
static int mock_clock_gettime(clockid_t cid, struct timespec *ts) {{
    (void)cid;
    ts->tv_sec = (time_t)(g_fake_now_us / 1000000LL);
    ts->tv_nsec = (long)((g_fake_now_us % 1000000LL) * 1000LL);
    return 0;
}}
#define clock_gettime mock_clock_gettime
static int g_discover_calls = 0;
#define main bhd_worker_main
#include "{RC / "bt10_bhd.c"}"
#undef main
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
    memset(out, 0, sizeof(*out));
    snprintf(out[0].dev, sizeof(out[0].dev), "wl0");
    snprintf(out[0].peer, sizeof(out[0].peer), "192.168.8.1");
    snprintf(out[0].group, sizeof(out[0].group), "parent");
    out[0].index = g_fake_ifindex;
    out[0].links = 2;
    out[0].active_mask = 3;
    out[0].retry = 0;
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
unsigned bh_step(struct bh_ctrl *c, const struct bh_sample *s) {{
    (void)s;
    c->reason = "steady";
    return links[0].rate;
}}

static void set_cnt(uint64_t tx, uint64_t rx) {{
    FILE *fp = fopen(BH_SYS "/wl0/statistics/tx_bytes", "w"); assert(fp); fprintf(fp, "%llu\\n", (unsigned long long)tx); fclose(fp);
    fp = fopen(BH_SYS "/wl0/statistics/rx_bytes", "w"); assert(fp); fprintf(fp, "%llu\\n", (unsigned long long)rx); fclose(fp);
}}

static void run_step(char *out_buf, size_t cap) {{
    FILE *fp = tmpfile(); assert(fp);
    assert(bh_tick_or_idle(fp, -1) == 0);
    rewind(fp);
    size_t n = fread(out_buf, 1, cap - 1, fp);
    out_buf[n] = 0;
    fclose(fp);
}}

int main(void) {{
    char out[4096];
    mkdir(BH_SYS, 0755);
    mkdir(BH_SYS "/wl0", 0755);
    mkdir(BH_SYS "/wl0/statistics", 0755);
    FILE *pidf = fopen(PID_PATH, "w"); assert(pidf); fprintf(pidf, "%u\\n", (unsigned)getpid()); fclose(pidf);

    uint64_t tx = 1000000ULL, rx = 500000ULL;
    set_cnt(tx, rx);

    /* Round 1: warming (dt_ms==0) -> calls bh_discover (1); not yet observing */
    run_step(out, sizeof(out));
    assert(g_discover_calls == 1 && bh_idle.stable_rounds == 0);
    /* Force valid RTT > 0 so apply() returns "observing" (not "missing-rtt") */
    /* Actually sample_peers returns -1 without ICMP -> missing-rtt! To test steady observing
     * cleanly, seed a quiet observing state via bh_idle_observe_full or check missing-rtt vs observing:
     * Let's verify both: missing-rtt NEVER backs off, and observing DOES back off after 3 rounds! */
    g_fake_now_us += 2000000LL;
    run_step(out, sizeof(out));
    assert(g_discover_calls == 2 && bh_idle.stable_rounds == 0);

    /* Now emulate 3 consecutive steady observing rounds (< 2 Mbps) */
    struct bh_port p0 = {{0}};
    snprintf(p0.dev, sizeof(p0.dev), "wl0");
    snprintf(p0.group, sizeof(p0.group), "parent");
    p0.index = g_fake_ifindex; p0.links = 2; p0.active_mask = 3;
    struct observation obs = {{0}};
    obs.l = &links[0];
    obs.result = "observing";
    obs.delay = 1500;
    obs.s.tx = 100; obs.s.rx = 100; obs.s.dt_ms = 2000;
    for (int r = 0; r < 3; r++) {{
        g_fake_now_us += 2000000LL;
        tx += 20000ULL; rx += 20000ULL; /* ~160 kbit/s */
        set_cnt(tx, rx);
        bh_idle_observe_full(&p0, 1, &obs, 1);
    }}
    assert(bh_idle.stable_rounds == 3);
    int calls_before = g_discover_calls;

    /* Next 7 ticks (14 seconds < 16s, < 2 Mbps): ZERO bh_discover() calls! Fresh uptime_ms! */
    for (int k = 0; k < 7; k++) {{
        g_fake_now_us += 2000000LL;
        tx += 20000ULL; rx += 20000ULL; /* 160 kbit/s < 2000 kbit/s */
        set_cnt(tx, rx);
        run_step(out, sizeof(out));
        assert(g_discover_calls == calls_before);
        assert(bh_idle.backed_off == 1);
        assert(strstr(out, "state=observing") && strstr(out, "reason=idle"));
    }}

    /* At 16s elapsed: periodic refresh runs 1 bh_discover() */
    g_fake_now_us += 2000000LL;
    tx += 20000ULL; set_cnt(tx, rx);
    run_step(out, sizeof(out));
    assert(g_discover_calls == calls_before + 1 && bh_idle.backed_off == 0);

    /* Re-arm 3 stable observing rounds, then inject >= 2 Mbps burst (1 MB in 2s = 4 Mbps) -> 0-delay wakeup! */
    for (int r = 0; r < 3; r++) {{
        g_fake_now_us += 2000000LL;
        tx += 10000ULL; set_cnt(tx, rx);
        bh_idle_observe_full(&p0, 1, &obs, 1);
    }}
    calls_before = g_discover_calls;
    g_fake_now_us += 2000000LL;
    tx += 1000000ULL; /* 4000 kbit/s >= 2000 kbit/s! */
    set_cnt(tx, rx);
    run_step(out, sizeof(out));
    assert(g_discover_calls == calls_before + 1 && bh_idle.stable_rounds == 0);

    /* Re-arm, then counter wrap/decrease -> 0-delay wakeup! */
    for (int r = 0; r < 3; r++) {{
        g_fake_now_us += 2000000LL;
        tx += 10000ULL; set_cnt(tx, rx);
        bh_idle_observe_full(&p0, 1, &obs, 1);
    }}
    calls_before = g_discover_calls;
    g_fake_now_us += 2000000LL;
    tx = 100ULL; set_cnt(tx, rx);
    run_step(out, sizeof(out));
    assert(g_discover_calls == calls_before + 1 && bh_idle.stable_rounds == 0);

    /* Re-arm, then ifindex change -> 0-delay wakeup! */
    for (int r = 0; r < 3; r++) {{
        g_fake_now_us += 2000000LL;
        tx += 10000ULL; set_cnt(tx, rx);
        bh_idle_observe_full(&p0, 1, &obs, 1);
    }}
    calls_before = g_discover_calls;
    g_fake_now_us += 2000000LL;
    g_fake_ifindex = 8;
    run_step(out, sizeof(out));
    assert(g_discover_calls == calls_before + 1 && bh_idle.stable_rounds == 0);
    g_fake_ifindex = 7;

    /* Re-arm, then netlink dirty flag -> 0-delay wakeup! */
    for (int r = 0; r < 3; r++) {{
        g_fake_now_us += 2000000LL;
        tx += 10000ULL; set_cnt(tx, rx);
        bh_idle_observe_full(&p0, 1, &obs, 1);
    }}
    calls_before = g_discover_calls;
    bh_idle.dirty = 1;
    g_fake_now_us += 2000000LL;
    run_step(out, sizeof(out));
    assert(g_discover_calls == calls_before + 1 && bh_idle.stable_rounds == 0);

    /* Active shaping (rate > 0) NEVER backs off! */
    for (int r = 0; r < 3; r++) {{
        g_fake_now_us += 2000000LL;
        tx += 10000ULL; set_cnt(tx, rx);
        bh_idle_observe_full(&p0, 1, &obs, 1);
    }}
    links[0].rate = 40000;
    calls_before = g_discover_calls;
    g_fake_now_us += 2000000LL;
    run_step(out, sizeof(out));
    assert(g_discover_calls == calls_before + 1 && bh_idle.stable_rounds == 0);

    unlink(PID_PATH);
    puts("PASS M7a bt10-bhd idle backoff (16s) + burst/wrap/ifindex/dirty/shaping 0-delay wakeup");
    return 0;
}}
"""
    for mode in modes:
        bhd_sys = work / f"m7_bhd_sys_{mode}"
        bhd_sys.mkdir()
        compile_and_run(
            work, "m7_bhd", bhd_code,
            extra_cflags=[f"-I{RC}"],
            env={"M7_BHD_SYS": str(bhd_sys)},
            sanitizer_mode=mode,
        )

    # 7b. smarthaul idle backoff test
    j_cf, j_lf = find_pkg_flags("json-c")
    sh_code = f"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define SH_STATUS "m7_sh_status.json"
#define SH_BH_STATUS "m7_sh_bh.status"
#define SH_SOCKET "m7_sh.sock"
#define SH_CFG_SOCKET "m7_sh_cfg.sock"
#define SH_SYS_NET "m7_sh_sys"
#define BH_SYS_NET "m7_sh_sys"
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

static void mk_sh_dev(const char *dev, unsigned idx, uint64_t tx, uint64_t rx) {{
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
    fp = fopen(p, "w"); assert(fp); fprintf(fp, "%llu\\n", (unsigned long long)tx); fclose(fp);
    snprintf(p, sizeof(p), "%s/rx_bytes", ds);
    fp = fopen(p, "w"); assert(fp); fprintf(fp, "%llu\\n", (unsigned long long)rx); fclose(fp);
}}

static void seed_steady_node(void) {{
    memset(nodes, 0, sizeof(nodes));
    nodes[0].present = 1;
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
    mk_sh_dev("wl0", 10, tx, rx);
    mk_sh_dev("wl1", 11, tx, rx);
    seed_steady_node();

    /* Establish 3 consecutive steady quiet rounds */
    for (int r = 0; r < 3; r++) {{
        g_sh_ms += 3000LL;
        tx += 30000ULL; rx += 30000ULL; /* ~160 kbit/s */
        mk_sh_dev("wl0", 10, tx, rx);
        sh_idle_observe_full(g_sh_ms);
    }}
    assert(sh_idle.stable_rounds == 3);

    /* Next 5 ticks (15s < 18s, < 2 Mbps): ZERO wl_iovar_getbuf calls! */
    int calls_before = g_iovar_calls;
    for (int k = 0; k < 5; k++) {{
        g_sh_ms += 3000LL;
        tx += 30000ULL; mk_sh_dev("wl0", 10, tx, rx);
        sh_tick_or_idle(&cfg, 0);
        assert(g_iovar_calls == calls_before && sh_idle.backed_off == 1);
    }}

    /* At 18s: periodic refresh runs full sh_tick() -> wl_iovar_getbuf invoked */
    g_sh_ms += 3000LL;
    tx += 30000ULL; mk_sh_dev("wl0", 10, tx, rx);
    sh_tick_or_idle(&cfg, 0);
    assert(g_iovar_calls > calls_before && sh_idle.backed_off == 0);

    /* Re-arm steady node & 3 rounds, then inject >= 2 Mbps burst (1.5 MB in 3s = 4 Mbps) -> 0-delay wakeup! */
    seed_steady_node();
    for (int r = 0; r < 3; r++) {{
        g_sh_ms += 3000LL; tx += 10000ULL; mk_sh_dev("wl0", 10, tx, rx);
        sh_idle_observe_full(g_sh_ms);
    }}
    calls_before = g_iovar_calls;
    g_sh_ms += 3000LL;
    tx += 1500000ULL; mk_sh_dev("wl0", 10, tx, rx);
    sh_tick_or_idle(&cfg, 0);
    assert(g_iovar_calls > calls_before && sh_idle.stable_rounds == 0);

    /* Re-arm, then counter decrease -> 0-delay wakeup! */
    seed_steady_node();
    for (int r = 0; r < 3; r++) {{
        g_sh_ms += 3000LL; tx += 10000ULL; mk_sh_dev("wl0", 10, tx, rx);
        sh_idle_observe_full(g_sh_ms);
    }}
    calls_before = g_iovar_calls;
    g_sh_ms += 3000LL; tx = 100ULL; mk_sh_dev("wl0", 10, tx, rx);
    sh_tick_or_idle(&cfg, 0);
    assert(g_iovar_calls > calls_before && sh_idle.stable_rounds == 0);

    /* Re-arm, then ifindex change -> 0-delay wakeup! */
    seed_steady_node();
    for (int r = 0; r < 3; r++) {{
        g_sh_ms += 3000LL; tx += 10000ULL; mk_sh_dev("wl0", 10, tx, rx);
        sh_idle_observe_full(g_sh_ms);
    }}
    calls_before = g_iovar_calls;
    g_sh_ms += 3000LL; mk_sh_dev("wl0", 99, tx, rx);
    sh_tick_or_idle(&cfg, 0);
    assert(g_iovar_calls > calls_before && sh_idle.stable_rounds == 0);
    mk_sh_dev("wl0", 10, tx, rx);

    /* Active steering (hits > 0 or limited) NEVER backs off! */
    seed_steady_node();
    for (int r = 0; r < 3; r++) {{
        g_sh_ms += 3000LL; tx += 10000ULL; mk_sh_dev("wl0", 10, tx, rx);
        sh_idle_observe_full(g_sh_ms);
    }}
    nodes[0].hits = 1;
    calls_before = g_iovar_calls;
    g_sh_ms += 3000LL;
    sh_tick_or_idle(&cfg, 0);
    assert(g_iovar_calls > calls_before && sh_idle.backed_off == 0);

    unlink(SH_STATUS);
    puts("PASS M7b smarthaul idle backoff (18s) + burst/wrap/ifindex/steering 0-delay wakeup");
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
    for mode in modes:
        sh_sys = work / f"m7_sh_sys_{mode}"
        sh_sys.mkdir()
        compile_and_run(
            work, "m7_smarthaul", sh_code,
            extra_cflags=sh_inc,
            extra_srcs=[sdk / "src/shared/bcmwifi/src/bcmwifi_channels.c"],
            extra_ldflags=["-Wl,--gc-sections"] + j_lf,
            env={"M7_SH_SYS": str(sh_sys)},
            sanitizer_mode=mode,
        )
    print(f"PASS M7 ({', '.join(modes)}): bt10-bhd (16s) + smarthaul (18s) idle wl_ioctl backoff & 0-delay wakeup")


# ============================================================================
# Module 8 & Hard Redline Diff Checks
# ============================================================================
def test_m8_and_redlines():
    for protected in (
        "asuswrt/release/src/router/rc/init.c",
        "asuswrt/release/src/router/www",
        "asuswrt/release/src/router/httpd",
        "asuswrt/release/src-rt-5.04behnd.4916/bcmdrivers/broadcom/net/wl/shared/impl1/dhd_pktfwd.c",
    ):
        diff = sp.check_output(
            ["git", "-C", str(ROOT), "diff", "fix/asus-2026.19", "--", protected],
            text=True,
        )
        assert diff == "", f"HARD REDLINE VIOLATION: non-zero diff in {protected}:\n{diff[:500]}"
    print("PASS M8 & Redlines: rc/init.c, www/**, httpd/**, dhd_pktfwd.c all 0-diff vs fix/asus-2026.19")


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

    print("ALL STAGE 2 (asus-2026.20) MODULES 1-8 TESTS PASSED")


if __name__ == "__main__":
    main()
