#!/usr/bin/env python3
"""Comprehensive Stage 2 (asus-2026.18) regression suite for M1-M5.

Exercises sliced production C code from rc/services.c, rc/lan.c, rc/firewall.c,
rc/qos.c, rc/bt10_singbox.c, rc/bt10_adguard.c, shared/defaults.c, and
tools/check-bt10-bbr.sh under both Normal and ASan/UBSan(/LSan on Linux) builds.
"""
import argparse
import ipaddress
import os
import platform
import re
import stat
import struct
import subprocess as sp
import sys
import tempfile
import zlib
from pathlib import Path

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parents[1]
RC = REPO / "asuswrt/release/src/router/rc"
SHARED = REPO / "asuswrt/release/src/router/shared"
SINGBOX = REPO / "asuswrt/release/src/router/singbox"
ADGUARD = REPO / "asuswrt/release/src/router/adguardhome"
TOOLS = REPO / "tools"


def slice_between(src: str, start_marker: str, end_marker: str) -> str:
    i0 = src.index(start_marker)
    i1 = src.index(end_marker, i0)
    return src[i0:i1]


def find_pkg_flags(lib_name: str):
    """Return (cflags, ldflags) for json-c / zlib across macOS and Linux."""
    try:
        cf = sp.check_output(["pkg-config", "--cflags", lib_name], text=True).split()
        lf = sp.check_output(["pkg-config", "--libs", lib_name], text=True).split()
        return cf, lf
    except Exception:
        pass
    if lib_name == "zlib":
        return [], ["-lz"]
    if lib_name == "json-c":
        for prefix in ("/opt/homebrew", "/usr/local", "/usr"):
            inc = Path(prefix) / "include/json-c"
            if inc.is_dir():
                lib = Path(prefix) / "lib"
                lf = [f"-L{lib}", "-ljson-c"] if prefix != "/usr" else ["-ljson-c"]
                return [f"-I{inc}"], lf
    return [], [f"-l{lib_name}"]


def compile_and_run(work: Path, name: str, code: str, extra_cflags=None, extra_ldflags=None,
                    env=None, sanitizer_mode=None):
    cpath = work / f"{name}.c"
    exe = work / f"{name}_{sanitizer_mode or 'normal'}"
    cpath.write_text(code, encoding="utf-8")
    cmd = [os.environ.get("CC", "cc"), "-std=gnu11", "-O1", "-g",
           "-Wall", "-Wextra", "-Wno-unused-function", "-Wno-unused-parameter",
           "-Werror=implicit-function-declaration"]
    run_env = os.environ.copy()
    if env:
        run_env.update(env)
    if sanitizer_mode == "asan":
        san = "address,undefined"
        cmd += [f"-fsanitize={san}", "-fno-omit-frame-pointer"]
        if platform.system() == "Linux":
            run_env["ASAN_OPTIONS"] = "detect_leaks=1:abort_on_error=1:halt_on_error=1"
        else:
            run_env["ASAN_OPTIONS"] = "detect_leaks=0:abort_on_error=1:halt_on_error=1"
        run_env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
    if extra_cflags:
        cmd += list(extra_cflags)
    cmd += [str(cpath), "-o", str(exe)]
    if extra_ldflags:
        cmd += list(extra_ldflags)
    sp.run(cmd, check=True)
    res = sp.run([str(exe)], cwd=work, env=run_env, capture_output=True, text=True)
    if res.returncode != 0:
        sys.stderr.write(f"FAILED {exe} (rc={res.returncode}):\n{res.stdout}\n{res.stderr}\n")
        raise sp.CalledProcessError(res.returncode, [str(exe)], res.stdout, res.stderr)
    return res.stdout


# ============================================================================
# M1: printk / klogd clamping & firewall.c --log-level 6 audit
# ============================================================================
def test_m1(work: Path, modes):
    services = (RC / "services.c").read_text(encoding="utf-8", errors="ignore")
    lan = (RC / "lan.c").read_text(encoding="utf-8", errors="ignore")
    fw = (RC / "firewall.c").read_text(encoding="utf-8", errors="ignore")

    # 1) Static audit of ALL active -j LOG rules in firewall.c
    log_lines = []
    in_block_comment = False
    for lineno, raw in enumerate(fw.splitlines(), 1):
        line = raw
        if in_block_comment:
            if "*/" in line:
                line = line.split("*/", 1)[1]
                in_block_comment = False
            else:
                continue
        if "/*" in line:
            before, after = line.split("/*", 1)
            if "*/" in after:
                line = before + after.split("*/", 1)[1]
            else:
                line = before
                in_block_comment = True
        code_part = line.split("//", 1)[0]
        if "-j LOG" in code_part:
            log_lines.append((lineno, code_part.strip()))
    assert len(log_lines) >= 12, f"Expected >= 12 active -j LOG lines, got {len(log_lines)}"
    missing = [(ln, txt) for ln, txt in log_lines if "--log-level 6" not in txt]
    dup = [(ln, txt) for ln, txt in log_lines if txt.count("--log-level") != 1]
    assert not missing, f"firewall.c -j LOG lines missing --log-level 6: {missing}"
    assert not dup, f"firewall.c -j LOG lines with duplicate --log-level: {dup}"

    # 2) Behavioral test of services.c start_klogd/stop_klogd & lan.c bt10_clamp_printk_console
    svc_slice = slice_between(
        services,
        "#ifdef BT10\nstatic int bt10_effective_console_loglevel(void)",
        "#ifdef HND_ROUTER\nextern int dump_prev_oops(void);",
    )
    # Remove trailing #endif that belonged to outer #ifndef RTCONFIG_RSYSLOGD in services.c
    idx_stop = svc_slice.rindex("}\n")
    svc_slice = svc_slice[:idx_stop + 2]

    lan_slice = slice_between(
        lan,
        "static void bt10_clamp_printk_console(void)",
        "static void bt10_tune_sched_rt(void)",
    )

    code = f"""
#define BT10 1
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static char g_nv_level[32];
static int g_debug_flag;
static int g_klogd_running;
static int g_klog_level = 7;
static int g_klog_calls;
static int g_printk_writes;
static char g_printk_val[32];
static int g_eval_calls;
static char g_eval_argv[8][32];
static int g_eval_argc;

static char *nvram_safe_get(const char *k) {{
    assert(!strcmp(k, "console_loglevel"));
    return g_nv_level;
}}
static int nvram_get_int(const char *k) {{
    return atoi(nvram_safe_get(k));
}}
static int nvram_invmatch(const char *k, const char *v) {{
    return strcmp(nvram_safe_get(k), v) != 0;
}}
static int mock_access(const char *p, int mode) {{
    assert(mode == F_OK);
    if (!strcmp(p, "/tmp/bt10_uart_debug"))
        return g_debug_flag ? 0 : -1;
    return -1;
}}
static int mock_klogctl(int type, char *buf, int len) {{
    (void)buf;
    g_klog_calls++;
    if (type == 8) g_klog_level = len;
    else if (type == 7) g_klog_level = 7;
    return 0;
}}
static int f_write_string(const char *path, const char *s, int flags, int mode) {{
    (void)flags; (void)mode;
    assert(!strcmp(path, "/proc/sys/kernel/printk"));
    g_printk_writes++;
    snprintf(g_printk_val, sizeof(g_printk_val), "%s", s);
    return (int)strlen(s);
}}
static int _eval(char *const argv[], const char *path, int timeout, int *ppid) {{
    (void)path; (void)timeout; (void)ppid;
    g_eval_calls++;
    g_eval_argc = 0;
    while (argv[g_eval_argc] && g_eval_argc < 8) {{
        snprintf(g_eval_argv[g_eval_argc], sizeof(g_eval_argv[0]), "%s", argv[g_eval_argc]);
        g_eval_argc++;
    }}
    g_klogd_running = 1;
    return 0;
}}
static int pids(const char *name) {{
    assert(!strcmp(name, "klogd"));
    return g_klogd_running;
}}
static void killall_tk(const char *name) {{
    assert(!strcmp(name, "klogd"));
    g_klogd_running = 0;
    /* Emulate busybox klogd_close() resetting console loglevel back to 7! */
    mock_klogctl(7, NULL, 0);
}}

#define access mock_access
#define klogctl mock_klogctl

{svc_slice}
{lan_slice}

static void reset_state(const char *nv, int dbg) {{
    snprintf(g_nv_level, sizeof(g_nv_level), "%s", nv);
    g_debug_flag = dbg;
    g_klog_level = 7;
    g_klog_calls = 0;
    g_printk_writes = 0;
    g_printk_val[0] = 0;
    g_eval_calls = 0;
    g_eval_argc = 0;
    g_klogd_running = 0;
}}

int main(void) {{
    const char *clamped_cases[] = {{"", "0", "-1", "5", "6", "7", "8", NULL}};
    for (int i = 0; clamped_cases[i]; i++) {{
        reset_state(clamped_cases[i], 0);
        assert(bt10_effective_console_loglevel() == 4);
        assert(start_klogd() == 0);
        assert(g_eval_argc == 3);
        assert(!strcmp(g_eval_argv[0], "/sbin/klogd"));
        assert(!strcmp(g_eval_argv[1], "-c"));
        assert(!strcmp(g_eval_argv[2], "4"));
        assert(g_klog_level == 4);
        assert(g_printk_writes == 1 && !strcmp(g_printk_val, "4\\n"));

        /* stop_klogd MUST close busybox klogd_close() reset-to-7 window */
        stop_klogd();
        assert(g_klog_level == 4);
        assert(g_printk_writes == 2 && !strcmp(g_printk_val, "4\\n"));
    }}

    /* Preserve strict user levels 1..4 */
    for (int lv = 1; lv <= 4; lv++) {{
        char s[16], exp[16];
        snprintf(s, sizeof(s), "%d", lv);
        snprintf(exp, sizeof(exp), "%d\\n", lv);
        reset_state(s, 0);
        assert(bt10_effective_console_loglevel() == lv);
        assert(start_klogd() == 0);
        assert(g_eval_argc == 3 && !strcmp(g_eval_argv[2], s));
        assert(g_klog_level == lv && !strcmp(g_printk_val, exp));
        stop_klogd();
        assert(g_klog_level == lv && !strcmp(g_printk_val, exp));
    }}

    /* /tmp/bt10_uart_debug bypasses clamp for hardware UART debugging */
    reset_state("7", 1);
    assert(bt10_effective_console_loglevel() == 7);
    assert(start_klogd() == 0);
    assert(g_eval_argc == 3 && !strcmp(g_eval_argv[2], "7"));
    assert(g_klog_calls == 0 && g_printk_writes == 0);
    stop_klogd();
    assert(g_klog_level == 7 && g_printk_writes == 0);

    /* lan.c early boot double-insurance helper */
    reset_state("5", 0);
    bt10_clamp_printk_console();
    assert(g_klog_level == 4 && g_printk_writes == 1 && !strcmp(g_printk_val, "4\\n"));

    reset_state("2", 0);
    bt10_clamp_printk_console();
    assert(g_klog_level == 2 && g_printk_writes == 1 && !strcmp(g_printk_val, "2\\n"));

    reset_state("0", 0);
    bt10_clamp_printk_console();
    assert(g_klog_level == 4 && g_printk_writes == 1 && !strcmp(g_printk_val, "4\\n"));

    reset_state("7", 1);
    bt10_clamp_printk_console();
    assert(g_klog_calls == 0 && g_printk_writes == 0);

    puts("PASS M1 printk/klogd clamp, stop_klogd bounce guard, uart_debug bypass, lan.c double-insurance");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(work, "m1_printk", code, sanitizer_mode=mode)
    print(f"PASS M1 ({', '.join(modes)}): printk/klogd clamp + {len(log_lines)} firewall.c -j LOG --log-level 6 rules")


# ============================================================================
# M2: sched_rt, 3-guardrail handle 0: fq_codel graft, txqlen=256, check-bt10-bbr.sh
# ============================================================================
def test_m2(work: Path, modes):
    lan = (RC / "lan.c").read_text(encoding="utf-8", errors="ignore")
    m2_slice = slice_between(
        lan,
        "static void bt10_tune_sched_rt(void)",
        "void start_wl(void)",
    )
    # Strip trailing #endif before start_wl
    m2_slice = m2_slice[:m2_slice.rindex("#endif")]

    # Split before bt10_qdisc_should_graft so we can test bt10_qdisc_inspect_msg directly
    # AND supply a controllable mock bt10_qdisc_should_graft for bt10_graft_if_fq_codel.
    part1 = m2_slice[:m2_slice.index("static int bt10_qdisc_should_graft(")]
    part2 = m2_slice[m2_slice.index("static void bt10_graft_if_fq_codel("):]

    netlink_hdr = """
#ifdef __linux__
#include <linux/netlink.h>
#include <linux/rtnetlink.h>
#include <linux/pkt_sched.h>
#else
#include <stdint.h>
struct nlmsghdr { uint32_t nlmsg_len; uint16_t nlmsg_type; uint16_t nlmsg_flags; uint32_t nlmsg_seq; uint32_t nlmsg_pid; };
struct tcmsg { unsigned char tcm_family; unsigned char tcm__pad1; unsigned short tcm__pad2; int tcm_ifindex; uint32_t tcm_handle; uint32_t tcm_parent; uint32_t tcm_info; };
struct rtattr { unsigned short rta_len; unsigned short rta_type; };
#define RTM_NEWQDISC 36
#define TC_H_ROOT 0xFFFFFFFFU
#define TCA_KIND 1
#define NLA_TYPE_MASK (~(1<<15 | 1<<14))
#define NLMSG_ALIGNTO 4U
#define NLMSG_ALIGN(len) (((len)+NLMSG_ALIGNTO-1) & ~(NLMSG_ALIGNTO-1))
#define NLMSG_HDRLEN ((int)NLMSG_ALIGN(sizeof(struct nlmsghdr)))
#define NLMSG_LENGTH(len) ((len) + NLMSG_HDRLEN)
#define NLMSG_DATA(nlh) ((void*)(((char*)(nlh)) + NLMSG_HDRLEN))
#define RTA_ALIGNTO 4U
#define RTA_ALIGN(len) (((len)+RTA_ALIGNTO-1) & ~(RTA_ALIGNTO-1))
#define RTA_LENGTH(len) (RTA_ALIGN(sizeof(struct rtattr)) + (len))
#define RTA_DATA(rta) ((void*)(((char*)(rta)) + RTA_LENGTH(0)))
#define RTA_PAYLOAD(rta) ((int)((rta)->rta_len) - RTA_LENGTH(0))
#define RTA_OK(rta,len) ((len) >= (int)sizeof(struct rtattr) && (rta)->rta_len >= sizeof(struct rtattr) && (rta)->rta_len <= (len))
#define RTA_NEXT(rta,attrlen) ((attrlen) -= RTA_ALIGN((rta)->rta_len), (struct rtattr*)(((char*)(rta)) + RTA_ALIGN((rta)->rta_len)))
#define TCA_RTA(r) ((struct rtattr*)(((char*)(r)) + NLMSG_ALIGN(sizeof(struct tcmsg))))
#define TCA_PAYLOAD(n) ((int)((n)->nlmsg_len) - NLMSG_LENGTH(sizeof(struct tcmsg)))
#endif
"""

    code = f"""
#define BT10 1
#include <assert.h>
#include <dirent.h>
#include <errno.h>
#include <net/if.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
{netlink_hdr}

static long g_rt_period = 100000;
static long g_rt_runtime = 99000;
static int g_rt_einval_count;
static char g_sysroot[256];
static int g_mock_eligible_idx = -1;
static int g_tc_fail_replace = 0;
static int g_tc_calls = 0;
static char g_tc_log[16][160];

static void map_syspath(const char *p, char *out, size_t sz) {{
    if (!strncmp(p, "/sys/class/net", 14))
        snprintf(out, sz, "%s%s", g_sysroot, p + 14);
    else
        snprintf(out, sz, "%s", p);
}}

static int mock_f_write_string(const char *path, const char *s, int flags, int mode) {{
    (void)flags; (void)mode;
    if (!strcmp(path, "/proc/sys/kernel/sched_rt_runtime_us")) {{
        long v = atol(s);
        if (v > g_rt_period) {{ g_rt_einval_count++; errno = EINVAL; return -1; }}
        g_rt_runtime = v;
        return (int)strlen(s);
    }}
    if (!strcmp(path, "/proc/sys/kernel/sched_rt_period_us")) {{
        long v = atol(s);
        if (v < g_rt_runtime) {{ g_rt_einval_count++; errno = EINVAL; return -1; }}
        g_rt_period = v;
        return (int)strlen(s);
    }}
    char mapped[384];
    map_syspath(path, mapped, sizeof(mapped));
    FILE *fp = fopen(mapped, "w");
    if (!fp) return -1;
    fputs(s, fp);
    fclose(fp);
    return (int)strlen(s);
}}

static int mock_f_read_string(const char *path, char *buf, int sz) {{
    char mapped[384];
    map_syspath(path, mapped, sizeof(mapped));
    FILE *fp = fopen(mapped, "r");
    if (!fp) return -1;
    size_t n = fread(buf, 1, (size_t)sz - 1, fp);
    buf[n] = 0;
    fclose(fp);
    return (int)n;
}}

static int mock_access(const char *path, int mode) {{
    char mapped[384];
    map_syspath(path, mapped, sizeof(mapped));
    return access(mapped, mode);
}}

static DIR *mock_opendir(const char *path) {{
    char mapped[384];
    map_syspath(path, mapped, sizeof(mapped));
    return opendir(mapped);
}}

static unsigned mock_if_nametoindex(const char *name) {{
    if (!strcmp(name, "eth0")) return 2;
    if (!strcmp(name, "eth1")) return 3;
    if (!strcmp(name, "wl0")) return 4;
    if (!strcmp(name, "br0")) return 5;
    if (!strcmp(name, "wds0.0.1")) return 6;
    if (!strcmp(name, "wl0.1")) return 7;
    return 0;
}}

static int mock_qdisc_should_graft(unsigned ifidx) {{
    return (int)ifidx == g_mock_eligible_idx;
}}

static int mock_eval_impl(const char *first, ...) {{
    va_list ap;
    char line[160];
    size_t pos = 0;
    const char *arg = first;
    va_start(ap, first);
    while (arg) {{
        pos += (size_t)snprintf(line + pos, sizeof(line) - pos, "%s%s", pos ? " " : "", arg);
        arg = va_arg(ap, const char *);
    }}
    va_end(ap);
    if (g_tc_calls < 16)
        snprintf(g_tc_log[g_tc_calls], sizeof(g_tc_log[0]), "%s", line);
    g_tc_calls++;
    if (g_tc_fail_replace && strstr(line, " replace "))
        return 1;
    return 0;
}}
#define eval(...) mock_eval_impl(__VA_ARGS__, (const char *)NULL)
#define f_write_string mock_f_write_string
#define f_read_string mock_f_read_string
#define access mock_access
#define opendir mock_opendir
#define if_nametoindex mock_if_nametoindex
#define bt10_qdisc_should_graft mock_qdisc_should_graft

{part1}
{part2}

static struct nlmsghdr *make_qdisc_msg(unsigned char *buf, size_t bufsz, int ifindex,
                                       uint32_t parent, uint32_t handle, const char *kind) {{
    memset(buf, 0, bufsz);
    struct nlmsghdr *h = (struct nlmsghdr *)buf;
    struct tcmsg *t = (struct tcmsg *)NLMSG_DATA(h);
    t->tcm_ifindex = ifindex;
    t->tcm_parent = parent;
    t->tcm_handle = handle;
    struct rtattr *a = TCA_RTA(t);
    size_t klen = strlen(kind) + 1;
    a->rta_type = TCA_KIND;
    a->rta_len = (unsigned short)RTA_LENGTH(klen);
    memcpy(RTA_DATA(a), kind, klen);
    h->nlmsg_type = RTM_NEWQDISC;
    h->nlmsg_len = (uint32_t)(NLMSG_LENGTH(sizeof(*t)) + RTA_ALIGN(a->rta_len));
    return h;
}}

static int run_inspect(int nmsgs, int ifindex, const uint32_t *parents,
                       const uint32_t *handles, const char *const *kinds,
                       const int *msg_ifidx) {{
    struct bt10_qdisc_state st;
    memset(&st, 0, sizeof(st));
    st.ifindex = (unsigned)ifindex;
    for (int i = 0; i < nmsgs; i++) {{
        unsigned char raw[256];
        struct nlmsghdr *h = make_qdisc_msg(raw, sizeof(raw), msg_ifidx ? msg_ifidx[i] : ifindex,
                                            parents[i], handles[i], kinds[i]);
        bt10_qdisc_inspect_msg(&st, h);
    }}
    return st.count == 1 && st.plain_eligible && !st.bad;
}}

static void mk_iface(const char *name, const char *flags, const char *txq) {{
    char d[384], p[416];
    snprintf(d, sizeof(d), "%s/%s", g_sysroot, name);
    assert(mkdir(d, 0700) == 0);
    snprintf(p, sizeof(p), "%s/flags", d);
    FILE *f = fopen(p, "w"); assert(f); fputs(flags, f); fclose(f);
    snprintf(p, sizeof(p), "%s/tx_queue_len", d);
    f = fopen(p, "w"); assert(f); fputs(txq, f); fclose(f);
}}

static void read_file(const char *name, const char *leaf, char *out, size_t sz) {{
    char p[416];
    snprintf(p, sizeof(p), "%s/%s/%s", g_sysroot, name, leaf);
    FILE *f = fopen(p, "r"); assert(f);
    size_t n = fread(out, 1, sz - 1, f);
    out[n] = 0;
    fclose(f);
}}

int main(void) {{
    /* 1. bt10_tune_sched_rt across all starting states */
    g_rt_period = 100000; g_rt_runtime = 99000; g_rt_einval_count = 0;
    bt10_tune_sched_rt();
    assert(g_rt_period == 100000 && g_rt_runtime == 95000 && g_rt_einval_count == 0);

    g_rt_period = 1000000; g_rt_runtime = 950000; g_rt_einval_count = 0;
    bt10_tune_sched_rt();
    assert(g_rt_period == 100000 && g_rt_runtime == 95000 && g_rt_einval_count == 0);

    /* Starting period < 95000 triggers first-write EINVAL -> period raised first -> runtime succeeds */
    g_rt_period = 50000; g_rt_runtime = 40000; g_rt_einval_count = 0;
    bt10_tune_sched_rt();
    assert(g_rt_period == 100000 && g_rt_runtime == 95000 && g_rt_einval_count == 1);

    /* 2. Interface validators */
    assert(bt10_is_phys_txq_ifname("eth0") == 1);
    assert(bt10_is_phys_txq_ifname("eth4.10") == 1);
    assert(bt10_is_phys_txq_ifname("wl0") == 1);
    assert(bt10_is_phys_txq_ifname("wl2.1") == 1);
    assert(bt10_is_phys_txq_ifname("wds0.0.1") == 1);
    assert(bt10_is_phys_txq_ifname("br0") == 0);
    assert(bt10_is_phys_txq_ifname("lo") == 0);
    assert(bt10_is_phys_txq_ifname("wl3") == 0);
    assert(bt10_is_phys_txq_ifname("wds0..1") == 0);
    assert(bt10_is_phys_txq_ifname("eth0;id") == 0);
    assert(bt10_is_phys_txq_ifname("../eth0") == 0);
    assert(bt10_is_phys_txq_ifname("eth01234567890123") == 0);

    assert(bt10_valid_qdisc_ifname("br0") == 1);
    assert(bt10_valid_qdisc_ifname("br52") == 1);
    assert(bt10_valid_qdisc_ifname("eth0") == 1);
    assert(bt10_valid_qdisc_ifname("wl0") == 1);
    assert(bt10_valid_qdisc_ifname("lo") == 0);
    assert(bt10_valid_qdisc_ifname("br") == 0);
    assert(bt10_valid_qdisc_ifname("br0a") == 0);

    /* 3. Netlink Guardrail B tests */
    {{
        uint32_t p1[] = {{TC_H_ROOT}};
        uint32_t h0[] = {{0}};
        uint32_t h_htb[] = {{0x00010000U}};
        uint32_t h_bhd[] = {{0xb7200000U}};
        uint32_t h_8001[] = {{0x80010000U}};
        const char *k_fq[] = {{"fq"}};
        const char *k_pfifo[] = {{"pfifo_fast"}};
        const char *k_fqcodel[] = {{"fq_codel"}};
        const char *k_noqueue[] = {{"noqueue"}};
        const char *k_mq[] = {{"mq"}};
        const char *k_htb[] = {{"htb"}};

        assert(run_inspect(1, 2, p1, h0, k_fq, NULL) == 1);
        assert(run_inspect(1, 2, p1, h0, k_pfifo, NULL) == 1);
        assert(run_inspect(1, 2, p1, h0, k_fqcodel, NULL) == 0);
        assert(run_inspect(1, 2, p1, h0, k_noqueue, NULL) == 0);
        assert(run_inspect(1, 2, p1, h0, k_mq, NULL) == 0);
        assert(run_inspect(1, 2, p1, h_htb, k_htb, NULL) == 0); /* Adaptive QoS 1: htb */
        assert(run_inspect(1, 2, p1, h_bhd, k_htb, NULL) == 0); /* bt10-bhd b720: */
        assert(run_inspect(1, 2, p1, h_8001, k_fqcodel, NULL) == 0); /* 8001: foreign */

        /* Multi-qdisc (0: fq + ffff: ingress) -> MUST SKIP */
        uint32_t p2[] = {{TC_H_ROOT, 0xFFFFFFF1U}};
        uint32_t h2[] = {{0, 0xFFFF0000U}};
        const char *k2[] = {{"fq", "ingress"}};
        assert(run_inspect(2, 2, p2, h2, k2, NULL) == 0);

        /* bt10-bhd b720: htb + b721: fq_codel -> MUST SKIP */
        uint32_t pb[] = {{TC_H_ROOT, 0xb7200001U}};
        uint32_t hb[] = {{0xb7200000U, 0xb7210000U}};
        const char *kb[] = {{"htb", "fq_codel"}};
        assert(run_inspect(2, 2, pb, hb, kb, NULL) == 0);

        /* Other ifindex has 0: fq, target ifindex has 1: htb -> MUST SKIP */
        uint32_t pm[] = {{TC_H_ROOT, TC_H_ROOT}};
        uint32_t hm[] = {{0, 0x00010000U}};
        const char *km[] = {{"fq", "htb"}};
        int idxm[] = {{99, 2}};
        assert(run_inspect(2, 2, pm, hm, km, idxm) == 0);

        /* Other ifindex has 1: htb, target ifindex has 0: fq -> GRAFT */
        int idxm2[] = {{99, 2}};
        uint32_t hm2[] = {{0x00010000U, 0}};
        const char *km2[] = {{"htb", "fq"}};
        assert(run_inspect(2, 2, pm, hm2, km2, idxm2) == 1);
    }}

    /* 4. Guardrail A + C graft & txqlen=256 walk */
    snprintf(g_sysroot, sizeof(g_sysroot), "%s", getenv("TEST_SYSROOT"));
    mk_iface("eth0", "0x1003\\n", "1000\\n");
    mk_iface("eth1", "0x1002\\n", "1000\\n"); /* DOWN */
    mk_iface("wl0", "0x1003\\n", "1000\\n");
    mk_iface("wds0.0.1", "0x1003\\n", "1000\\n");
    mk_iface("br0", "0x1003\\n", "1000\\n");
    mk_iface("lo", "0x1009\\n", "1000\\n"); /* IFF_LOOPBACK */

    g_mock_eligible_idx = 2; /* only eth0 passes Guardrail B */
    g_tc_calls = 0; g_tc_fail_replace = 0;
    bt10_apply_all_qdisc_and_txqlen();
    assert(g_tc_calls == 2);
    assert(!strcmp(g_tc_log[0], "/usr/sbin/tc qdisc replace dev eth0 root handle 8001: fq_codel"));
    assert(!strcmp(g_tc_log[1], "/usr/sbin/tc qdisc del dev eth0 root handle 8001:"));

    char val[32];
    read_file("eth0", "tx_queue_len", val, sizeof(val)); assert(!strcmp(val, "256\\n"));
    read_file("eth1", "tx_queue_len", val, sizeof(val)); assert(!strcmp(val, "256\\n"));
    read_file("wl0", "tx_queue_len", val, sizeof(val)); assert(!strcmp(val, "256\\n"));
    read_file("wds0.0.1", "tx_queue_len", val, sizeof(val)); assert(!strcmp(val, "256\\n"));
    read_file("br0", "tx_queue_len", val, sizeof(val)); assert(!strcmp(val, "1000\\n"));
    read_file("lo", "tx_queue_len", val, sizeof(val)); assert(!strcmp(val, "1000\\n"));

    /* Failed replace MUST NOT run del */
    g_tc_calls = 0; g_tc_fail_replace = 1;
    bt10_graft_if_fq_codel("eth0");
    assert(g_tc_calls == 1 && strstr(g_tc_log[0], " replace "));

    /* DOWN eth1 must NOT call tc even if eligible */
    g_mock_eligible_idx = 3; g_tc_calls = 0; g_tc_fail_replace = 0;
    bt10_graft_if_fq_codel("eth1");
    assert(g_tc_calls == 0);

    puts("PASS M2 sched_rt, 3-guardrail handle 0: fq_codel graft, txqlen=256");
    return 0;
}}
"""
    for mode in modes:
        sysroot = work / f"sysnet_{mode}"
        sysroot.mkdir()
        compile_and_run(work, "m2_qdisc", code, env={"TEST_SYSROOT": str(sysroot)}, sanitizer_mode=mode)

    # 5. Verify tools/check-bt10-bbr.sh accepts fq & fq_codel and rejects pfifo_fast
    bbr = (TOOLS / "check-bt10-bbr.sh").read_text(encoding="utf-8")
    assert '[ "$qdisc" != fq ] && [ "$qdisc" != fq_codel ]' in bbr, "check-bt10-bbr.sh must accept both fq and fq_codel"
    sp.run(["sh", "-n", str(TOOLS / "check-bt10-bbr.sh")], check=True)
    # Execute the actual conditional check with sh
    for qd, expect_ok in [("fq", True), ("fq_codel", True), ("pfifo_fast", False)]:
        rc = sp.run(["sh", "-c", f'cc=bbr; qdisc="{qd}"; if [ "$cc" != bbr ] || {{ [ "$qdisc" != fq ] && [ "$qdisc" != fq_codel ]; }}; then exit 1; fi; exit 0']).returncode
        assert (rc == 0) == expect_ok, f"check-bt10-bbr qdisc check failed for {qd}"

    print(f"PASS M2 ({', '.join(modes)}): sched_rt + 3-guardrail handle 0: fq_codel + txqlen=256 + check-bt10-bbr.sh")


# ============================================================================
# M3 & M4: defaults.c RFC 8325 qosmapie, firewall.c SKIPLOG -d, qos.c limiter
# ============================================================================
def test_m3_m4(work: Path, modes):
    # 1. Verify defaults.c RFC 8325 wl_qosmapie
    defaults = (SHARED / "defaults.c").read_text(encoding="utf-8", errors="ignore")
    expected_qmap = "3007+0,7;8,15;255,255;16,31;32,39;255,255;40,47;48,63"
    qmaps = re.findall(r'\{\s*"wl_qosmapie"\s*,\s*"([^"]+)"', defaults)
    assert len(qmaps) >= 3, f"Expected >= 3 wl_qosmapie definitions (incl. BT10), got {qmaps}"
    for val in qmaps:
        assert val == expected_qmap, f"Unexpected wl_qosmapie default: {val}"
    # Validate RFC 8325 mapping semantics: UP0=(0,7) BE, UP1=(8,15) BK, no overlaps
    exc, up_part = expected_qmap.split("+", 1)
    assert len(exc) == 4 and int(exc, 16) == 0x3007
    ups = up_part.split(";")
    assert len(ups) == 8 and ups[0] == "0,7" and ups[1] == "8,15"
    seen = set()
    for lo_s, hi_s in (u.split(",") for u in ups):
        lo, hi = int(lo_s), int(hi_s)
        if lo == 255 and hi == 255:
            continue
        assert 0 <= lo <= hi <= 63
        for d in range(lo, hi + 1):
            assert d not in seen, f"Overlapping DSCP {d}"
            seen.add(d)

    # 2. Test firewall.c BE_4916 SKIPLOG -d <lan_ipaddr>
    fw = (RC / "firewall.c").read_text(encoding="utf-8", errors="ignore")
    sk_start = fw.index("#ifdef BT10\n\t{\n\t\tconst char *sk_lan_ip")
    sk_end = fw.index("#else\n\teval(\"iptables\", \"-t\", \"mangle\", \"-I\", \"PREROUTING\"", sk_start)
    sk_slice = fw[sk_start:sk_end] + "#endif\n"

    fw_code = f"""
#define BT10 1
#include <assert.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const char *g_lan_ip = "";
static const char *g_https_port = "";
static int g_http_enable = 0;
static int g_calls = 0;
static char g_log[8][200];

static const char *nvram_safe_get(const char *k) {{
    if (!strcmp(k, "lan_ipaddr")) return g_lan_ip;
    if (!strcmp(k, "https_lanport")) return g_https_port;
    return "";
}}
static int nvram_get_int(const char *k) {{
    if (!strcmp(k, "http_enable")) return g_http_enable;
    return 0;
}}
static int mock_eval(const char *first, ...) {{
    va_list ap;
    char line[200];
    size_t pos = 0;
    const char *a = first;
    va_start(ap, first);
    while (a) {{
        pos += (size_t)snprintf(line + pos, sizeof(line) - pos, "%s%s", pos ? " " : "", a);
        a = va_arg(ap, const char *);
    }}
    va_end(ap);
    snprintf(g_log[g_calls++], sizeof(g_log[0]), "%s", line);
    return 0;
}}
#define eval(...) mock_eval(__VA_ARGS__, (const char *)NULL)

static void run_skiplog(void) {{
    g_calls = 0;
{sk_slice}
}}

int main(void) {{
    g_lan_ip = "192.168.50.1"; g_https_port = "8443"; g_http_enable = 1;
    run_skiplog();
    assert(g_calls == 2);
    assert(!strcmp(g_log[0], "iptables -t mangle -I PREROUTING -i br0 -d 192.168.50.1 -p tcp --dport 80 -j SKIPLOG"));
    assert(!strcmp(g_log[1], "iptables -t mangle -I PREROUTING -i br0 -d 192.168.50.1 -p tcp --dport 8443 -j SKIPLOG"));

    g_http_enable = 0;
    run_skiplog();
    assert(g_calls == 1);
    assert(!strcmp(g_log[0], "iptables -t mangle -I PREROUTING -i br0 -d 192.168.50.1 -p tcp --dport 80 -j SKIPLOG"));

    g_lan_ip = ""; g_http_enable = 1; g_https_port = "8443";
    run_skiplog();
    assert(g_calls == 2);
    assert(!strstr(g_log[0], " -d ") && strstr(g_log[0], "--dport 80 -j SKIPLOG"));
    assert(!strstr(g_log[1], " -d ") && strstr(g_log[1], "--dport 8443 -j SKIPLOG"));

    puts("PASS M4 firewall.c SKIPLOG -d <lan_ipaddr>");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(work, "m4_skiplog", fw_code, sanitizer_mode=mode)

    # 3. Test qos.c Bandwidth Limiter (del_iQosRules, add_iptables_AMAS_WGN,
    #    add_bandwidth_limiter_rules, start_bandwidth_limiter)
    qos = (RC / "qos.c").read_text(encoding="utf-8", errors="ignore")
    qos_defs = slice_between(qos, "#if defined(BT10) && defined(RTCONFIG_HND_ROUTER_BE_4916)", "/*\n\tip / mac / ip-range status")
    qos_del = slice_between(qos, "void del_iQosRules(void)", "static int add_qos_rules(")
    qos_bw = slice_between(qos, "static int add_bandwidth_limiter_rules(", "static int guest;")
    qos_start = slice_between(qos, "static int guest;", "static int start_bandwidth_limiter_AMAS_WGN(")

    qos_code = f"""
#define BT10 1
#define RTCONFIG_HND_ROUTER_BE_4916 1
#define RTCONFIG_HND_ROUTER_AX 1
#define SHIFT_BIT 5
#define QOS_MASK 63
#define LIMITER_MASK (QOS_MASK << SHIFT_BIT)
#define INITIAL_MARKNUM 16
#define GUEST_INIT_MARKNUM 1
#define MODEL_RTAC87U 999
#include <assert.h>
#include <net/if.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static size_t mock_strlcpy(char *dst, const char *src, size_t sz) {{
    size_t n = strlen(src);
    if (sz) {{
        size_t c = n >= sz ? sz - 1 : n;
        memcpy(dst, src, c);
        dst[c] = 0;
    }}
    return n;
}}
#undef strlcpy
#define strlcpy mock_strlcpy

#define foreach(word, wordlist, next) \\
    for (next = &word[0], strncpy(word, wordlist, sizeof(word) - 1), word[sizeof(word) - 1] = 0; \\
         *next; ) \\
        if (0) {{}} else
#undef foreach
/* Minimal standard ASUSWRT foreach macro */
#define foreach(word, wordlist, next) \\
    for (next = (char *)(wordlist); \\
         ({{ while (*next == ' ') next++; \\
             size_t _l = strcspn(next, " "); \\
             if (_l >= sizeof(word)) _l = sizeof(word) - 1; \\
             memcpy(word, next, _l); word[_l] = 0; \\
             next += _l; _l > 0; }}); )

#define SKIP_ABSENT_BAND_AND_INC_UNIT(u) ((void)(u))
#define QOSDBG(...) ((void)0)
#define guest_mark_calc(x) ((x) << SHIFT_BIT)

static const char *qosfn = "qos_script.sh";
static const char *mangle_fn = "mangle_rules.txt";
static int manual_return = 0;
static int g_eval_n = 0;
static char g_eval_log[64][160];

static int qos_action_manual(void) {{ return 1; }}
static int safe_atoi(const char *s) {{ return s ? atoi(s) : 0; }}
static int get_model(void) {{ return 1; }}
static int wan_primary_ifunit(void) {{ return 0; }}
static const char *get_wan_ifname(int u) {{ (void)u; return "eth0"; }}
static int is_valid_ifname(const char *s) {{ return s && *s; }}
static int validate_apply_input_value(const char *s, const char *k) {{ (void)s; (void)k; return 1; }}
static void rule_apply_checking(const char *t, int ln, char *f, int r) {{ (void)t; (void)ln; (void)f; (void)r; }}
static void del_EbtablesRules(void) {{}}
static void add_EbtablesRules_BW(void) {{}}
static char *strcat_r(const char *s1, const char *s2, char *buf) {{
    strcpy(buf, s1); strcat(buf, s2); return buf;
}}
static void get_wlxy_ifname(int i, int j, char *out) {{
    snprintf(out, IFNAMSIZ, "wl%d.%d", i, j);
}}
static int mock_vstrsep(char *str, const char *sep, ...) {{
    va_list ap;
    char **p;
    int n = 0;
    va_start(ap, sep);
    while ((p = va_arg(ap, char **)) != NULL) {{
        *p = strsep(&str, sep);
        if (!*p) break;
        n++;
    }}
    va_end(ap);
    return n;
}}
#define vstrsep(...) mock_vstrsep(__VA_ARGS__, (char **)NULL)
enum {{ TYPE_UNKNOWN = -1, TYPE_IP = 0, TYPE_MAC, TYPE_IPRANGE }};
static void address_format_checker(int *type, char *old, char *out, int len) {{
    if (strchr(old, ':')) {{ *type = TYPE_MAC; strlcpy(out, old, (size_t)len); }}
    else if (strchr(old, '-')) {{ *type = TYPE_IPRANGE; strlcpy(out, old, (size_t)len); }}
    else {{ *type = TYPE_IP; strlcpy(out, old, (size_t)len); }}
}}
static void wl_vif_to_subnet(const char *wlv, char *net, size_t sz) {{
    if (!strcmp(wlv, "wl0.1")) strlcpy(net, "192.168.101.0/24", sz);
    else net[0] = 0;
}}
static const char *nvram_safe_get(const char *k) {{
    if (!strcmp(k, "lan_ipaddr")) return "192.168.50.1";
    if (!strcmp(k, "lan_netmask")) return "255.255.255.0";
    if (!strcmp(k, "qos_bw_rulelist"))
        return "1>192.168.50.10>50000>10000>1<1>AA:BB:CC:DD:EE:01>40000>8000>47<1>192.168.50.20-192.168.50.30>30000>5000>2<1>192.168.50.99>1000>1000>48<1>192.168.50.98>1000>1000>-1";
    if (!strcmp(k, "wl_ifnames")) return "wl0";
    if (!strcmp(k, "wl0_vifnames")) return "wl0.1";
    if (!strcmp(k, "wl0.1_bw_dl")) return "20000";
    if (!strcmp(k, "wl0.1_bw_ul")) return "5000";
    return "";
}}
static int nvram_get_int(const char *k) {{
    if (!strcmp(k, "re_mode")) return 0;
    if (!strcmp(k, "wl0.1_bss_enabled")) return 1;
    if (!strcmp(k, "wl0.1_bw_enabled")) return 1;
    return 0;
}}
static int mock_eval(const char *first, ...) {{
    va_list ap;
    char line[160];
    size_t pos = 0;
    const char *a = first;
    va_start(ap, first);
    while (a) {{
        pos += (size_t)snprintf(line + pos, sizeof(line) - pos, "%s%s", pos ? " " : "", a);
        a = va_arg(ap, const char *);
    }}
    va_end(ap);
    if (g_eval_n < 64) snprintf(g_eval_log[g_eval_n++], sizeof(g_eval_log[0]), "%s", line);
    return 0;
}}
#define eval(...) mock_eval(__VA_ARGS__, (const char *)NULL)

{qos_defs}
{qos_del}
{qos_bw}
{qos_start}

static char *slurp(const char *p) {{
    FILE *f = fopen(p, "r"); assert(f);
    fseek(f, 0, SEEK_END); long sz = ftell(f); fseek(f, 0, SEEK_SET);
    char *b = calloc(1, (size_t)sz + 1); assert(b);
    assert(fread(b, 1, (size_t)sz, f) == (size_t)sz);
    fclose(f);
    return b;
}}

int main(void) {{
    g_eval_n = 0;
    assert(add_bandwidth_limiter_rules("eth0") == 0);

    /* Verify del_iQosRules cleaned both BT10_QOS_LIM chains */
    int saw_d_pre = 0, saw_f_pre = 0, saw_x_pre = 0, saw_d_post = 0, saw_f_post = 0, saw_x_post = 0;
    for (int i = 0; i < g_eval_n; i++) {{
        if (!strcmp(g_eval_log[i], "iptables -t mangle -D PREROUTING -j BT10_QOS_LIM")) saw_d_pre = 1;
        if (!strcmp(g_eval_log[i], "iptables -t mangle -F BT10_QOS_LIM")) saw_f_pre = 1;
        if (!strcmp(g_eval_log[i], "iptables -t mangle -X BT10_QOS_LIM")) saw_x_pre = 1;
        if (!strcmp(g_eval_log[i], "iptables -t mangle -D POSTROUTING -j BT10_QOS_LIM_POST")) saw_d_post = 1;
        if (!strcmp(g_eval_log[i], "iptables -t mangle -F BT10_QOS_LIM_POST")) saw_f_post = 1;
        if (!strcmp(g_eval_log[i], "iptables -t mangle -X BT10_QOS_LIM_POST")) saw_x_post = 1;
    }}
    assert(saw_d_pre && saw_f_pre && saw_x_pre && saw_d_post && saw_f_post && saw_x_post);

    /* Verify mangle_rules uses subchains, --set-xmark <val>/0x7e0, zero --set-mark, and skips OOB ids */
    char *m = slurp(mangle_fn);
    assert(strstr(m, ":BT10_QOS_LIM - [0:0]\\n"));
    assert(strstr(m, ":BT10_QOS_LIM_POST - [0:0]\\n"));
    assert(strstr(m, "-A PREROUTING -j BT10_QOS_LIM\\n"));
    assert(strstr(m, "-A POSTROUTING -j BT10_QOS_LIM_POST\\n"));
    assert(!strstr(m, "--set-mark"));
    assert(strstr(m, "-A BT10_QOS_LIM -s 192.168.50.1/255.255.255.0 -d 192.168.50.1 -j MARK --set-xmark 0x1e0/0x7e0\\n"));
    assert(strstr(m, "-A BT10_QOS_LIM -s 192.168.50.1/255.255.255.0 -d 192.168.50.1 -j RETURN\\n"));
    assert(strstr(m, "-A BT10_QOS_LIM -s 192.168.50.10 ! -d 192.168.50.1/255.255.255.0 -j MARK --set-xmark 0x220/0x7e0\\n"));
    assert(strstr(m, "-A BT10_QOS_LIM -m mac --mac-source AA:BB:CC:DD:EE:01 ! -d 192.168.50.1/255.255.255.0 -j MARK --set-xmark 0x7e0/0x7e0\\n"));
    assert(strstr(m, "-A BT10_QOS_LIM -m iprange --src-range 192.168.50.20-192.168.50.30 ! -d 192.168.50.1/255.255.255.0 -j MARK --set-xmark 0x240/0x7e0\\n"));
    assert(strstr(m, "-A BT10_QOS_LIM -s 192.168.101.0/24 -j MARK --set-xmark 0x20/0x7e0\\n"));
    assert(!strstr(m, "192.168.50.99")); /* prio=48 -> id=64 > QOS_MASK=63 skipped */
    assert(!strstr(m, "192.168.50.98")); /* prio=-1 -> id=15 < INITIAL_MARKNUM=16 skipped */
    /* Orthogonal bit check: Adaptive QoS bits 0..2 (0x7) + sing-box bit 18 (0x00040000) disjoint from LIMITER_MASK */
    assert((LIMITER_MASK & 0x00000007U) == 0);
    assert((LIMITER_MASK & 0x00040000U) == 0);
    assert((BT10_ROUTER_LIMITER_MARK & ~LIMITER_MASK) == 0 && BT10_ROUTER_LIMITER_MARK == 0x1e0);
    free(m);

    /* Verify start_bandwidth_limiter tc filters align 100% with masked marks */
    assert(start_bandwidth_limiter() == 0);
    char *q = slurp(qosfn);
    assert(strstr(q, "handle 0x1e0/0x7e0 fw flowid 1:9\\n"));
    assert(strstr(q, "handle 0x1e0/0x7e0 fw flowid 2:9\\n"));
    assert(strstr(q, "handle 0x220/0x7e0 fw flowid 1:544\\n"));
    assert(strstr(q, "handle 0x220/0x7e0 fw flowid 2:544\\n"));
    assert(strstr(q, "handle 0x7e0/0x7e0 fw flowid 2:2016\\n"));
    assert(strstr(q, "handle 0x240/0x7e0 fw flowid 1:576\\n"));
    assert(strstr(q, "handle 0x20/0x7e0 fw flowid 3:32\\n"));
    assert(strstr(q, "handle 0x20/0x7e0 fw flowid 2:32\\n"));
    assert(!strstr(q, "handle 9/0x7e0"));
    free(q);

    puts("PASS M4 qos.c masked xmark, BT10_QOS_LIM subchains, tc filter alignment, OOB guard");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(work, "m4_qos", qos_code, sanitizer_mode=mode)
    print(f"PASS M3/M4 ({', '.join(modes)}): RFC 8325 qosmapie + firewall.c SKIPLOG -d + qos.c masked xmark/BT10_QOS_LIM")


# ============================================================================
# M5: sing-box .srs v1/v2/v3 parser, fuzzing, ipset bypass, AdGuardHome
# ============================================================================
def encode_uvarint(v: int) -> bytes:
    out = bytearray()
    while v >= 0x80:
        out.append((v & 0x7F) | 0x80)
        v >>= 7
    out.append(v)
    return bytes(out)


def encode_ip_range_item(ranges):
    buf = bytearray([0x06, 0x01])
    buf += struct.pack(">Q", len(ranges))
    for a, b in ranges:
        ab = ipaddress.ip_address(a).packed
        bb = ipaddress.ip_address(b).packed
        buf += encode_uvarint(len(ab)) + ab
        buf += encode_uvarint(len(bb)) + bb
    return bytes(buf)


def build_srs(ver: int, payload: bytes, trailing: bytes = b"") -> bytes:
    return b"SRS" + bytes([ver]) + zlib.compress(payload) + trailing


def reference_srs_cidrs(path: Path):
    raw = path.read_bytes()
    assert raw[:3] == b"SRS" and 1 <= raw[3] <= 3
    dec = zlib.decompress(raw[4:])

    def rd_uv(off):
        x = 0
        s = 0
        for _ in range(10):
            b = dec[off]
            off += 1
            if b < 0x80:
                return x | (b << s), off
            x |= (b & 0x7F) << s
            s += 7
        raise ValueError("uvarint")

    rc, off = rd_uv(0)
    out = []
    for _ in range(rc):
        rt = dec[off]
        off += 1
        assert rt == 0
        item = dec[off]
        off += 1
        assert item == 0x06
        ver = dec[off]
        off += 1
        assert ver == 1
        cnt = struct.unpack(">Q", dec[off:off + 8])[0]
        off += 8
        for _ in range(cnt):
            fl, off = rd_uv(off)
            fb = dec[off:off + fl]
            off += fl
            tl, off = rd_uv(off)
            tb = dec[off:off + tl]
            off += tl
            a = ipaddress.ip_address(fb)
            b = ipaddress.ip_address(tb)
            for net in ipaddress.summarize_address_range(a, b):
                if net.prefixlen == 0:
                    if net.version == 4:
                        out.extend(["0.0.0.0/1", "128.0.0.0/1"])
                    else:
                        out.extend(["::/1", "8000::/1"])
                else:
                    out.append(str(net))
        assert dec[off] == 0xFF and dec[off + 1] == 0x00
        off += 2
    assert off == len(dec)
    return out


def test_m5(work: Path, modes):
    sb = (RC / "bt10_singbox.c").read_text(encoding="utf-8", errors="ignore")
    # Verify zero legacy 0x08000000 mark anywhere in bt10_singbox.c
    assert "0x08000000" not in sb, "Legacy 0x08000000 mark still present in bt10_singbox.c!"
    assert '#define SB_MARK "0x00040000/0x00040000"' in sb
    assert '#define SB_MARK_VAL 0x00040000U' in sb
    assert 'setenv("GOMAXPROCS", "2", 1)' in sb
    assert "CPU_SET(0, &set);" in sb and "CPU_SET(3, &set);" in sb
    assert "setpriority(PRIO_PROCESS, 0, -5)" in sb

    # Verify bt10_adguard.c affinity + nice + GOMAXPROCS + cache_optimistic + static template untouched
    agh = (RC / "bt10_adguard.c").read_text(encoding="utf-8", errors="ignore")
    assert 'setenv("GOMAXPROCS", "2", 1)' in agh
    assert "CPU_SET(0, &set);" in agh and "CPU_SET(3, &set);" in agh
    assert "setpriority(PRIO_PROCESS, 0, -5)" in agh
    assert "cache_optimistic: true" in agh
    static_yaml = (ADGUARD / "AdGuardHome.yaml").read_text(encoding="utf-8")
    assert "cache_optimistic" not in static_yaml, "Frozen static AdGuardHome.yaml must not be modified!"

    # Create synthetic SRS fixtures & fuzz corpus
    srs_dir = work / "srs"
    srs_dir.mkdir()

    # Valid v1, v2, v3 synthetic SRS
    p_v1 = encode_uvarint(1) + b"\x00" + encode_ip_range_item([
        ("0.0.0.0", "255.255.255.255"),
        ("255.255.255.255", "255.255.255.255"),
        ("1.2.3.5", "1.2.3.18"),
    ]) + b"\xff\x00"
    (srs_dir / "valid_v1.srs").write_bytes(build_srs(1, p_v1))

    p_v2 = encode_uvarint(1) + b"\x00" + encode_ip_range_item([
        ("::", "ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff"),
        ("2001:db8::1", "2001:db8::ff"),
        ("ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff", "ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff"),
    ]) + b"\xff\x00"
    (srs_dir / "valid_v2_v6.srs").write_bytes(build_srs(2, p_v2))

    # Logical OR (ruleType=1, mode=1) of 2 pure-IP sub-rules in SRS v3
    sub1 = b"\x00" + encode_ip_range_item([("10.0.0.0", "10.0.0.255")]) + b"\xff\x00"
    sub2 = b"\x00" + encode_ip_range_item([("2001:db8:1::", "2001:db8:1::ffff")]) + b"\xff\x00"
    p_v3 = encode_uvarint(1) + b"\x01\x01" + encode_uvarint(2) + sub1 + sub2 + b"\x00"
    (srs_dir / "valid_v3_or.srs").write_bytes(build_srs(3, p_v3))

    # Small direct & proxy SRS for policy-engine tests
    (srs_dir / "cn_small.srs").write_bytes(build_srs(
        2, encode_uvarint(1) + b"\x00" + encode_ip_range_item([
            ("114.114.114.0", "114.114.114.255"),
            ("2400:3200::", "2400:3200::ffff"),
        ]) + b"\xff\x00"
    ))
    (srs_dir / "jp_small.srs").write_bytes(build_srs(
        2, encode_uvarint(1) + b"\x00" + encode_ip_range_item([
            ("203.0.113.0", "203.0.113.255"),
            ("2001:db8:9::", "2001:db8:9::ffff"),
        ]) + b"\xff\x00"
    ))

    # Fail-safe (rc == 1) & corrupt (rc == -1) fuzz corpus
    (srs_dir / "fs_invert.srs").write_bytes(build_srs(
        2, encode_uvarint(1) + b"\x00" + encode_ip_range_item([("1.1.1.0", "1.1.1.255")]) + b"\xff\x01"
    ))
    (srs_dir / "fs_log_invert.srs").write_bytes(build_srs(
        2, encode_uvarint(1) + b"\x01\x01" + encode_uvarint(1) + sub1 + b"\x01"
    ))
    (srs_dir / "fs_log_and2.srs").write_bytes(build_srs(
        2, encode_uvarint(1) + b"\x01\x00" + encode_uvarint(2) + sub1 + sub2 + b"\x00"
    ))
    (srs_dir / "fs_domain.srs").write_bytes(build_srs(
        2, encode_uvarint(1) + b"\x00\x02\x00\xff\x00"
    ))
    (srs_dir / "fs_empty_rule.srs").write_bytes(build_srs(
        2, encode_uvarint(1) + b"\x00\xff\x00"
    ))
    (srs_dir / "fs_dup_ip.srs").write_bytes(build_srs(
        2, encode_uvarint(1) + b"\x00" + encode_ip_range_item([("1.1.1.1", "1.1.1.1")])
        + encode_ip_range_item([("2.2.2.2", "2.2.2.2")]) + b"\xff\x00"
    ))

    # Corrupt inputs -> rc == -1
    (srs_dir / "bad_empty.srs").write_bytes(b"")
    (srs_dir / "bad_short.srs").write_bytes(b"SR")
    (srs_dir / "bad_magic.srs").write_bytes(b"SRX\x02" + zlib.compress(p_v1))
    (srs_dir / "bad_ver0.srs").write_bytes(build_srs(0, p_v1))
    (srs_dir / "bad_ver4.srs").write_bytes(build_srs(4, p_v1))
    (srs_dir / "bad_zlib.srs").write_bytes(b"SRS\x02\x78\x9c\xff\xff\xff\x00\x01")
    (srs_dir / "bad_trunc_zlib.srs").write_bytes(build_srs(2, p_v1)[:12])
    (srs_dir / "bad_trailing.srs").write_bytes(build_srs(2, p_v1, trailing=b"GARBAGE"))
    (srs_dir / "bad_uvarint.srs").write_bytes(build_srs(2, b"\x80" * 11))
    (srs_dir / "bad_rc0.srs").write_bytes(build_srs(2, encode_uvarint(0)))
    (srs_dir / "bad_rc_huge.srs").write_bytes(build_srs(2, encode_uvarint(5000)))
    (srs_dir / "bad_ipver.srs").write_bytes(build_srs(2, encode_uvarint(1) + b"\x00\x06\x02" + struct.pack(">Q", 0) + b"\xff\x00"))
    (srs_dir / "bad_from_gt_to.srs").write_bytes(build_srs(
        2, encode_uvarint(1) + b"\x00" + encode_ip_range_item([("10.0.0.5", "10.0.0.1")]) + b"\xff\x00"
    ))
    (srs_dir / "bad_addrlen5.srs").write_bytes(build_srs(
        2, encode_uvarint(1) + b"\x00\x06\x01" + struct.pack(">Q", 1) + b"\x0512345\x0512345\xff\x00"
    ))
    (srs_dir / "bad_mismatch_len.srs").write_bytes(build_srs(
        2, encode_uvarint(1) + b"\x00\x06\x01" + struct.pack(">Q", 1)
        + b"\x04\x01\x02\x03\x04\x10" + b"\x00" * 16 + b"\xff\x00"
    ))
    (srs_dir / "bad_invert2.srs").write_bytes(build_srs(
        2, encode_uvarint(1) + b"\x00" + encode_ip_range_item([("1.1.1.1", "1.1.1.1")]) + b"\xff\x02"
    ))
    # Depth 18 > SB_SRS_MAX_DEPTH (16)
    deep = sub1
    for _ in range(18):
        deep = b"\x01\x01" + encode_uvarint(1) + deep + b"\x00"
    (srs_dir / "bad_depth18.srs").write_bytes(build_srs(2, encode_uvarint(1) + deep))
    sym = srs_dir / "bad_symlink.srs"
    sym.symlink_to(srs_dir / "cn_small.srs")

    # Mock ipset binary that logs stdin to IPSET_LOG (and fails if IPSET_FAIL=1)
    mock_ipset = work / "mock_ipset.sh"
    mock_ipset.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "restore" ]; then\n'
        '  cat > "$IPSET_LOG"\n'
        '  [ "${IPSET_FAIL:-0}" = "1" ] && exit 1\n'
        '  exit 0\n'
        'fi\n'
        'echo "CMD:$*" >> "$IPSET_CMD_LOG"\n'
        'exit 0\n',
        encoding="utf-8",
    )
    mock_ipset.chmod(0o755)

    # Slice real functions from bt10_singbox.c
    sb_defs = slice_between(sb, "#define SB_RULES", "static int sb_read(")
    sb_intercept_slice = slice_between(sb, "static void sb_devices(", "static void sb_input(")
    sb_srs_and_ipset = slice_between(sb, "typedef int (*sb_cidr_cb)", "static int sb_launch(")
    sb_policy_slice = slice_between(sb, "static int sb_policy(int v6)", "static int sb_healthy(")

    # Compute exact reference CIDR lists for bundled files
    cn_srs = SINGBOX / "geo/rules/CN.srs"
    jp_srs = SINGBOX / "geo/rules/JP.srs"
    dw_cnip = SINGBOX / "feeds/dw-cnip.srs"
    ls_cn = SINGBOX / "feeds/ls-cn.srs"
    dw_cn = SINGBOX / "feeds/dw-cn.srs"
    dw_proxy = SINGBOX / "feeds/dw-proxy.srs"
    ref_files = [
        ("CN", cn_srs),
        ("JP", jp_srs),
        ("dw_cnip", dw_cnip),
        ("ls_cn", ls_cn),
    ]
    ref_map = {}
    for label, p in ref_files:
        ref_map[label] = reference_srs_cidrs(p)
        (work / f"ref_{label}.txt").write_text("\n".join(ref_map[label]) + "\n", encoding="utf-8")

    # Expected synthetic lists
    exp_v1 = ["0.0.0.0/1", "128.0.0.0/1", "255.255.255.255/32"] + [
        str(n) for n in ipaddress.summarize_address_range(
            ipaddress.IPv4Address("1.2.3.5"), ipaddress.IPv4Address("1.2.3.18")
        )
    ]
    exp_v2 = ["::/1", "8000::/1"] + [
        str(n) for n in ipaddress.summarize_address_range(
            ipaddress.IPv6Address("2001:db8::1"), ipaddress.IPv6Address("2001:db8::ff")
        )
    ] + ["ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff/128"]
    (work / "ref_v1.txt").write_text("\n".join(exp_v1) + "\n", encoding="utf-8")
    (work / "ref_v2.txt").write_text("\n".join(exp_v2) + "\n", encoding="utf-8")

    c_code = f"""
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <json.h>
#include <net/if.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#include <zlib.h>

#define SB_RUNTIME "."
#define SB_CONFIG "sb_config.json"
#define SB_TRANSPARENT 2
#define SB_TRANSPARENT_PORT 17890
#define SB_BYPASS_MAX 16
#define SB_IPSET_BIN "{mock_ipset}"
struct sb_bypass {{ int count; unsigned char mac[SB_BYPASS_MAX][6]; }};

static int g_eval_n;
static char g_eval_log[32][160];
static int mock_eval(const char *first, ...) {{
    va_list ap;
    char line[160];
    size_t pos = 0;
    const char *a = first;
    va_start(ap, first);
    while (a) {{
        pos += (size_t)snprintf(line + pos, sizeof(line) - pos, "%s%s", pos ? " " : "", a);
        a = va_arg(ap, const char *);
    }}
    va_end(ap);
    if (g_eval_n < 32) snprintf(g_eval_log[g_eval_n++], sizeof(g_eval_log[0]), "%s", line);
    return 0;
}}
#define eval(...) mock_eval(__VA_ARGS__, (const char *)NULL)

static const char *g_popen_text = "";
static FILE *mock_popen(const char *cmd, const char *mode) {{
    (void)cmd; (void)mode;
    FILE *fp = tmpfile();
    assert(fp);
    fputs(g_popen_text, fp);
    rewind(fp);
    return fp;
}}
static int mock_pclose(FILE *fp) {{ return fclose(fp); }}
#define popen mock_popen
#define pclose mock_pclose

{sb_defs}
{sb_intercept_slice}
{sb_srs_and_ipset}
{sb_policy_slice}

struct collect_ctx {{ FILE *fp; unsigned cnt; }};
static int collect_cb(void *v, int v6, const char *cidr) {{
    (void)v6;
    struct collect_ctx *c = (struct collect_ctx *)v;
    fprintf(c->fp, "%s\\n", cidr);
    c->cnt++;
    return 0;
}}

static char *slurp(const char *p) {{
    FILE *f = fopen(p, "r"); assert(f);
    fseek(f, 0, SEEK_END); long sz = ftell(f); fseek(f, 0, SEEK_SET);
    char *b = calloc(1, (size_t)sz + 1); assert(b);
    assert(fread(b, 1, (size_t)sz, f) == (size_t)sz);
    fclose(f);
    return b;
}}

static void check_srs_matches(const char *srs_path, const char *ref_path) {{
    struct collect_ctx ctx;
    ctx.fp = fopen("got.txt", "w"); assert(ctx.fp);
    ctx.cnt = 0;
    int rc = sb_srs_stream_file(srs_path, collect_cb, &ctx);
    fclose(ctx.fp);
    assert(rc == 0 && ctx.cnt > 0);
    char *got = slurp("got.txt");
    char *ref = slurp(ref_path);
    assert(strcmp(got, ref) == 0);
    free(got);
    free(ref);
}}

static void write_text(const char *p, const char *s) {{
    FILE *f = fopen(p, "w"); assert(f);
    fputs(s, f);
    fclose(f);
}}

int main(void) {{
    /* 1. Real bundled .srs files: exact CIDR equivalence + non-IP fail-safe */
    check_srs_matches("{cn_srs}", "ref_CN.txt");
    check_srs_matches("{jp_srs}", "ref_JP.txt");
    check_srs_matches("{dw_cnip}", "ref_dw_cnip.txt");
    check_srs_matches("{ls_cn}", "ref_ls_cn.txt");
    {{
        struct collect_ctx ctx = {{ fopen("/dev/null", "w"), 0 }};
        assert(sb_srs_stream_file("{dw_cn}", collect_cb, &ctx) == 1);
        assert(sb_srs_stream_file("{dw_proxy}", collect_cb, &ctx) == 1);
        fclose(ctx.fp);
    }}

    /* 2. Synthetic SRS v1, v2 (IPv6), v3 (logical OR) */
    check_srs_matches("{srs_dir}/valid_v1.srs", "ref_v1.txt");
    check_srs_matches("{srs_dir}/valid_v2_v6.srs", "ref_v2.txt");
    {{
        struct collect_ctx ctx = {{ fopen("v3.txt", "w"), 0 }};
        assert(sb_srs_stream_file("{srs_dir}/valid_v3_or.srs", collect_cb, &ctx) == 0);
        fclose(ctx.fp);
        char *v3 = slurp("v3.txt");
        assert(!strcmp(v3, "10.0.0.0/24\\n2001:db8:1::/112\\n"));
        free(v3);
    }}

    /* 3. Adversarial & fuzz corpus (0 leaks, 0 OOB, 0 crashes) */
    const char *fs_files[] = {{
        "{srs_dir}/fs_invert.srs",
        "{srs_dir}/fs_log_invert.srs",
        "{srs_dir}/fs_log_and2.srs",
        "{srs_dir}/fs_domain.srs",
        "{srs_dir}/fs_empty_rule.srs",
        "{srs_dir}/fs_dup_ip.srs",
        NULL
    }};
    for (int i = 0; fs_files[i]; i++) {{
        struct collect_ctx ctx = {{ fopen("/dev/null", "w"), 0 }};
        int rc = sb_srs_stream_file(fs_files[i], collect_cb, &ctx);
        fclose(ctx.fp);
        assert(rc == 1);
    }}
    const char *bad_files[] = {{
        "{srs_dir}/bad_empty.srs",
        "{srs_dir}/bad_short.srs",
        "{srs_dir}/bad_magic.srs",
        "{srs_dir}/bad_ver0.srs",
        "{srs_dir}/bad_ver4.srs",
        "{srs_dir}/bad_zlib.srs",
        "{srs_dir}/bad_trunc_zlib.srs",
        "{srs_dir}/bad_trailing.srs",
        "{srs_dir}/bad_uvarint.srs",
        "{srs_dir}/bad_rc0.srs",
        "{srs_dir}/bad_rc_huge.srs",
        "{srs_dir}/bad_ipver.srs",
        "{srs_dir}/bad_from_gt_to.srs",
        "{srs_dir}/bad_addrlen5.srs",
        "{srs_dir}/bad_mismatch_len.srs",
        "{srs_dir}/bad_invert2.srs",
        "{srs_dir}/bad_depth18.srs",
        "{srs_dir}/bad_symlink.srs",
        "{srs_dir}/does_not_exist.srs",
        NULL
    }};
    for (int i = 0; bad_files[i]; i++) {{
        struct collect_ctx ctx = {{ fopen("/dev/null", "w"), 0 }};
        int rc = sb_srs_stream_file(bad_files[i], collect_cb, &ctx);
        fclose(ctx.fp);
        assert(rc == -1);
    }}

    /* 4. Policy-equivalence guardrail + sb_ipset_prepare + sb_intercept order */
    struct sb_instance s;
    memset(&s, 0, sizeof(s));
    s.mode = SB_TRANSPARENT;
    s.v6 = 1;

    /* Case A: Global proxy mode (no rule_set) -> bypass disabled */
    write_text(SB_CONFIG, "{{\\"route\\":{{\\"rules\\":[{{\\"action\\":\\"resolve\\"}}],\\"final\\":\\"proxy\\"}}}}");
    sb_ipset_prepare(&s);
    assert(s.ipset_flags == 0);

    /* Case B: Regional mode (JP->proxy, CN->direct, dw-cn/dw-proxy on mixed, doh-0->proxy) */
    setenv("IPSET_LOG", "ipset_b.log", 1);
    setenv("IPSET_FAIL", "0", 1);
    write_text(SB_CONFIG,
        "{{\\"route\\":{{\\"rule_set\\":["
        "{{\\"tag\\":\\"JP\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/jp_small.srs\\"}},"
        "{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/cn_small.srs\\"}},"
        "{{\\"tag\\":\\"dw-cn\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{dw_cn}\\"}}"
        "],\\"rules\\":["
        "{{\\"inbound\\":[\\"doh-0\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"action\\":\\"resolve\\",\\"strategy\\":\\"prefer_ipv4\\"}},"
        "{{\\"ip_is_private\\":true,\\"action\\":\\"reject\\"}},"
        "{{\\"rule_set\\":\\"JP\\",\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}},"
        "{{\\"rule_set\\":\\"dw-cn\\",\\"inbound\\":\\"mixed\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}"
        "],\\"final\\":\\"proxy\\"}}}}");
    sb_ipset_prepare(&s);
    assert(s.ipset_flags == (SB_IPSET_D4 | SB_IPSET_D6 | SB_IPSET_P4 | SB_IPSET_P6));
    {{
        char *il = slurp("ipset_b.log");
        assert(strstr(il, "create bt10_sb_d4_tmp hash:net family inet hashsize 4096 maxelem 524288 -exist\\n"));
        assert(strstr(il, "add bt10_sb_p4_tmp 203.0.113.0/24\\n"));
        assert(strstr(il, "add bt10_sb_p6_tmp 2001:db8:9::/112\\n"));
        assert(strstr(il, "add bt10_sb_d4_tmp 114.114.114.0/24\\n"));
        assert(strstr(il, "add bt10_sb_d6_tmp 2400:3200::/112\\n"));
        assert(strstr(il, "swap bt10_sb_d4_tmp bt10_sb_direct4\\n"));
        assert(strstr(il, "swap bt10_sb_p4_tmp bt10_sb_proxy4\\n"));
        assert(strstr(il, "swap bt10_sb_d6_tmp bt10_sb_direct6\\n"));
        assert(strstr(il, "swap bt10_sb_p6_tmp bt10_sb_proxy6\\n"));
        assert(strstr(il, "destroy bt10_sb_d4_tmp\\n"));
        assert(strstr(il, "destroy bt10_sb_p6_tmp\\n"));
        free(il);
    }}

    /* Verify BT10_SB_TP order: proxy4/6 TPROXY STRICTLY BEFORE direct4/6 RETURN, bit 18 mark */
    {{
        FILE *fp4 = fopen("tp4.txt", "w"); assert(fp4);
        sb_intercept(fp4, &s, 0, "192.168.50.1", "255.255.255.0");
        fclose(fp4);
        char *tp4 = slurp("tp4.txt");
        char *p_proxy_tcp = strstr(tp4, "-A BT10_SB_TP -m set --match-set bt10_sb_proxy4 dst -p tcp -j TPROXY --on-port 17890 --tproxy-mark 0x00040000/0x00040000\\n");
        char *p_proxy_udp = strstr(tp4, "-A BT10_SB_TP -m set --match-set bt10_sb_proxy4 dst -p udp -j TPROXY --on-port 17890 --tproxy-mark 0x00040000/0x00040000\\n");
        char *p_direct = strstr(tp4, "-A BT10_SB_TP -m set --match-set bt10_sb_direct4 dst -j RETURN\\n");
        char *p_catch = strstr(tp4, "-A BT10_SB_TP -p tcp -j TPROXY --on-port 17890 --tproxy-mark 0x00040000/0x00040000\\n");
        assert(p_proxy_tcp && p_proxy_udp && p_direct && p_catch);
        assert(p_proxy_tcp < p_proxy_udp && p_proxy_udp < p_direct && p_direct < p_catch);
        free(tp4);

        FILE *fp6 = fopen("tp6.txt", "w"); assert(fp6);
        sb_intercept(fp6, &s, 1, "192.168.50.1", "255.255.255.0");
        fclose(fp6);
        char *tp6 = slurp("tp6.txt");
        char *q_proxy = strstr(tp6, "-A BT10_SB_TP -m set --match-set bt10_sb_proxy6 dst -p tcp -j TPROXY --on-port 17890 --tproxy-mark 0x00040000/0x00040000\\n");
        char *q_direct = strstr(tp6, "-A BT10_SB_TP -m set --match-set bt10_sb_direct6 dst -j RETURN\\n");
        assert(q_proxy && q_direct && q_proxy < q_direct);
        free(tp6);
    }}

    /* Case C: ANY custom domain rule -> proxy disables direct bypass */
    const char *dom_keys[] = {{"domain", "domain_suffix", "domain_keyword", "domain_regex", "geosite", NULL}};
    for (int i = 0; dom_keys[i]; i++) {{
        char cfg[1024];
        snprintf(cfg, sizeof(cfg),
            "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/cn_small.srs\\"}}],"
            "\\"rules\\":[{{\\"%s\\":[\\"example.cn\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
            "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
            dom_keys[i]);
        write_text(SB_CONFIG, cfg);
        sb_ipset_prepare(&s);
        assert(s.ipset_flags == 0);
    }}

    /* Case D: Custom ip_cidr (incl 0.0.0.0/0 split) -> proxy + CN -> direct */
    setenv("IPSET_LOG", "ipset_d.log", 1);
    write_text(SB_CONFIG,
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/cn_small.srs\\"}}],"
        "\\"rules\\":[{{\\"ip_cidr\\":[\\"1.1.1.1\\",\\"0.0.0.0/0\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"domain_suffix\\":[\\"direct.example\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}},"
        "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}");
    sb_ipset_prepare(&s);
    assert(s.ipset_flags == (SB_IPSET_D4 | SB_IPSET_D6 | SB_IPSET_P4));
    {{
        char *il = slurp("ipset_d.log");
        assert(strstr(il, "add bt10_sb_p4_tmp 1.1.1.1/32\\n"));
        assert(strstr(il, "add bt10_sb_p4_tmp 0.0.0.0/1\\n"));
        assert(strstr(il, "add bt10_sb_p4_tmp 128.0.0.0/1\\n"));
        free(il);
    }}

    /* Case E: Non-IP domain .srs without inbound:mixed -> fail-safe abort, zero swap */
    setenv("IPSET_LOG", "ipset_e.log", 1);
    write_text(SB_CONFIG,
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"DOM\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{dw_cn}\\"}}],"
        "\\"rules\\":[{{\\"rule_set\\":\\"DOM\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}");
    sb_ipset_prepare(&s);
    assert(s.ipset_flags == 0);
    {{
        char *il = slurp("ipset_e.log");
        assert(!strstr(il, "swap "));
        assert(strstr(il, "destroy bt10_sb_d4_tmp\\n"));
        free(il);
    }}

    /* Case F: ipset restore failure -> fail-safe ipset_flags == 0 */
    setenv("IPSET_LOG", "ipset_f.log", 1);
    setenv("IPSET_FAIL", "1", 1);
    write_text(SB_CONFIG,
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/cn_small.srs\\"}}],"
        "\\"rules\\":[{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}");
    sb_ipset_prepare(&s);
    assert(s.ipset_flags == 0);
    setenv("IPSET_FAIL", "0", 1);

    /* Case G: sb_policy recognizes bit 18 (0x40000/0x40000) and rejects legacy 0x8000000 */
    g_popen_text = "60:\\tfrom all iif br0 fwmark 0x40000/0x40000 lookup 17890\\n";
    assert(sb_policy(0) == 1);
    g_popen_text = "60:\\tfrom all iif br0 fwmark 0x8000000/0x8000000 lookup 17890\\n";
    assert(sb_policy(0) == 0);

    /* Case H: sb_ipset_destroy_all destroys all 8 sets cleanly */
    g_eval_n = 0;
    sb_ipset_destroy_all();
    assert(g_eval_n == 8);
    assert(strstr(g_eval_log[0], "destroy bt10_sb_direct4"));
    assert(strstr(g_eval_log[3], "destroy bt10_sb_proxy6"));
    assert(strstr(g_eval_log[7], "destroy bt10_sb_p6_tmp"));

    puts("PASS M5 sing-box SRS v1/v2/v3 parser, fuzz corpus, policy guardrail, ipset order, bit-18 mark");
    return 0;
}}
"""
    z_cf, z_lf = find_pkg_flags("zlib")
    j_cf, j_lf = find_pkg_flags("json-c")
    for mode in modes:
        compile_and_run(
            work, "m5_singbox", c_code,
            extra_cflags=z_cf + j_cf,
            extra_ldflags=z_lf + j_lf,
            sanitizer_mode=mode,
        )

    # Also test bt10_adguard.c prepare_config() emits cache_optimistic: true
    agh_code = f"""
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include "bt10_doh.h"
#define AGH_CREDENTIAL_DIR "agh_cred"
#include "../adguardhome/credentials.h"
#define SHARE "{ADGUARD}"
#define WORK "agh_work"
#define CONFIG WORK "/AdGuardHome.yaml"
#define BINDINGS WORK "/listeners"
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
{slice_between(agh, "static void note_clock_sync(", "void stop_bt10_adguard(")}
int main(void) {{
    char out[4096];
    assert(prepare_config("[127.0.0.1, \\"192.168.50.1\\"]", 0) == 0);
    assert(f_read_string(CONFIG ".new", out, sizeof(out)) > 0);
    assert(strstr(out, "\\ndns:\\n"));
    assert(strstr(out, "\\n  cache_optimistic: true\\n"));
    assert(strstr(out, "bind_hosts: [127.0.0.1, \\"192.168.50.1\\"]"));
    puts("PASS M5 bt10_adguard prepare_config cache_optimistic: true");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(
            work, "m5_adguard", agh_code,
            extra_cflags=[f"-I{RC}"],
            sanitizer_mode=mode,
        )

    print(f"PASS M5 ({', '.join(modes)}): sing-box SRS v1/v2/v3 + fuzz + policy guardrail + ipset + AdGuardHome")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--modes", default="normal,asan", help="Comma-separated modes: normal,asan")
    args = ap.parse_args()
    modes = [m.strip() for m in args.modes.split(",") if m.strip()]

    with tempfile.TemporaryDirectory(prefix="bt10_s2_") as tmp:
        work = Path(tmp)
        test_m1(work, modes)
        test_m2(work, modes)
        test_m3_m4(work, modes)
        test_m5(work, modes)

    print("ALL STAGE 2 (asus-2026.18) M1-M5 TESTS PASSED")


if __name__ == "__main__":
    main()
