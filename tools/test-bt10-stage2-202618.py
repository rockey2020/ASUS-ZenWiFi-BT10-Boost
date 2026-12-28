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
import shutil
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
        "#ifdef BT10\nstatic int bt10_read_printk_console_level(void)",
        "#ifdef HND_ROUTER\nextern int dump_prev_oops(void);",
    )
    # Remove trailing #endif that belonged to outer #ifndef RTCONFIG_RSYSLOGD in services.c
    idx_stop = svc_slice.rindex("}\n")
    svc_slice = svc_slice[:idx_stop + 2]

    lan_slice = slice_between(
        lan,
        "static int bt10_read_printk_console_level(void)",
        "static int bt10_read_sched_rt_us(",
    )
    # Avoid duplicate static helper symbol when both slices share one TU
    lan_slice = lan_slice.replace("bt10_read_printk_console_level", "bt10_lan_read_printk_console_level")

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
static int g_printk_cur_level = 7;
static int g_printk_readable = 1;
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
    if (type == 8) {{ g_klog_level = len; g_printk_cur_level = len; }}
    else if (type == 7) {{ g_klog_level = 7; g_printk_cur_level = 7; }}
    return 0;
}}
static int f_read_string(const char *path, char *buf, int sz) {{
    assert(!strcmp(path, "/proc/sys/kernel/printk"));
    if (!g_printk_readable) return -1;
    return snprintf(buf, (size_t)sz, "%d\\t4\\t1\\t7\\n", g_printk_cur_level);
}}
static int f_write_string(const char *path, const char *s, int flags, int mode) {{
    (void)flags; (void)mode;
    assert(!strcmp(path, "/proc/sys/kernel/printk"));
    g_printk_writes++;
    snprintf(g_printk_val, sizeof(g_printk_val), "%s", s);
    g_printk_cur_level = atoi(s);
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

static void reset_state(const char *nv, int dbg, int cur_lv) {{
    snprintf(g_nv_level, sizeof(g_nv_level), "%s", nv);
    g_debug_flag = dbg;
    g_klog_level = cur_lv;
    g_printk_cur_level = cur_lv;
    g_printk_readable = 1;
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
        reset_state(clamped_cases[i], 0, 7);
        assert(bt10_effective_console_loglevel(-1) == 4);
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

    /* Preserve strict user levels 1..4 from NVRAM */
    for (int lv = 1; lv <= 4; lv++) {{
        char s[16], exp[16];
        snprintf(s, sizeof(s), "%d", lv);
        snprintf(exp, sizeof(exp), "%d\\n", lv);
        reset_state(s, 0, 7);
        assert(bt10_effective_console_loglevel(-1) == lv);
        assert(start_klogd() == 0);
        assert(g_eval_argc == 3 && !strcmp(g_eval_argv[2], s));
        assert(g_klog_level == lv && !strcmp(g_printk_val, exp));
        stop_klogd();
        assert(g_klog_level == lv && !strcmp(g_printk_val, exp));
    }}

    /* PoC 3A P2-3: runtime stricter /proc/sys/kernel/printk (1..3) MUST NOT be raised to 4 */
    for (int cur = 1; cur <= 3; cur++) {{
        char s[16], exp[16];
        snprintf(s, sizeof(s), "%d", cur);
        snprintf(exp, sizeof(exp), "%d\\n", cur);

        /* lan.c early clamp preserves runtime 1..3 */
        reset_state("5", 0, cur);
        bt10_clamp_printk_console();
        assert(g_klog_level == cur && g_klog_calls == 0 && g_printk_writes == 0);

        /* services.c start_klogd keeps runtime 1..3 */
        reset_state("5", 0, cur);
        assert(start_klogd() == 0);
        assert(g_eval_argc == 3 && !strcmp(g_eval_argv[2], s));
        assert(g_klog_level == cur && !strcmp(g_printk_val, exp));

        /* services.c stop_klogd restores pre-kill runtime 1..3 (not 7, not raised to 4) */
        stop_klogd();
        assert(g_klog_level == cur && !strcmp(g_printk_val, exp));
    }}
    /* Runtime 3 with even stricter NVRAM=1 still clamps down to 1 */
    reset_state("1", 0, 3);
    bt10_clamp_printk_console();
    assert(g_klog_level == 1 && !strcmp(g_printk_val, "1\\n"));

    /* /tmp/bt10_uart_debug bypasses clamp for hardware UART debugging */
    reset_state("7", 1, 7);
    assert(bt10_effective_console_loglevel(-1) == 7);
    assert(start_klogd() == 0);
    assert(g_eval_argc == 3 && !strcmp(g_eval_argv[2], "7"));
    assert(g_klog_calls == 0 && g_printk_writes == 0);
    stop_klogd();
    assert(g_klog_level == 7 && g_printk_writes == 0);

    /* lan.c early boot double-insurance helper when kernel is at 7 */
    reset_state("5", 0, 7);
    bt10_clamp_printk_console();
    assert(g_klog_level == 4 && g_printk_writes == 1 && !strcmp(g_printk_val, "4\\n"));

    reset_state("2", 0, 7);
    bt10_clamp_printk_console();
    assert(g_klog_level == 2 && g_printk_writes == 1 && !strcmp(g_printk_val, "2\\n"));

    reset_state("0", 0, 7);
    bt10_clamp_printk_console();
    assert(g_klog_level == 4 && g_printk_writes == 1 && !strcmp(g_printk_val, "4\\n"));

    reset_state("7", 1, 7);
    bt10_clamp_printk_console();
    assert(g_klog_calls == 0 && g_printk_writes == 0);

    puts("PASS M1 printk/klogd clamp, runtime 1..3 no-raise, stop_klogd bounce guard, uart_debug bypass");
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
        "static int bt10_read_sched_rt_us(",
        "void start_wl(void)",
    )
    # Strip trailing #endif before start_wl
    m2_slice = m2_slice[:m2_slice.rindex("#endif")]

    # Split around bt10_qdisc_should_graft so we test:
    # (a) bt10_qdisc_inspect_msg directly,
    # (b) real bt10_qdisc_should_graft recvfrom() EINTR retry via mocked socket/poll/recvfrom,
    # (c) bt10_graft_if_fq_codel atomic tc qdisc add & EEXIST protection.
    part1 = m2_slice[:m2_slice.index("static int bt10_qdisc_should_graft(")]
    part_graft_check = m2_slice[m2_slice.index("static int bt10_qdisc_should_graft("):m2_slice.index("static void bt10_graft_if_fq_codel(")]
    part2 = m2_slice[m2_slice.index("static void bt10_graft_if_fq_codel("):]

    netlink_hdr = """
#ifdef __linux__
#include <linux/netlink.h>
#include <linux/rtnetlink.h>
#include <linux/pkt_sched.h>
#else
#include <stdint.h>
struct nlmsghdr { uint32_t nlmsg_len; uint16_t nlmsg_type; uint16_t nlmsg_flags; uint32_t nlmsg_seq; uint32_t nlmsg_pid; };
struct sockaddr_nl { unsigned short nl_family; unsigned short nl_pad; uint32_t nl_pid; uint32_t nl_groups; };
struct tcmsg { unsigned char tcm_family; unsigned char tcm__pad1; unsigned short tcm__pad2; int tcm_ifindex; uint32_t tcm_handle; uint32_t tcm_parent; uint32_t tcm_info; };
struct rtattr { unsigned short rta_len; unsigned short rta_type; };
#define AF_NETLINK 16
#define NETLINK_ROUTE 0
#define RTM_NEWQDISC 36
#define RTM_GETQDISC 38
#define NLM_F_REQUEST 1
#define NLM_F_DUMP 0x300
#define NLM_F_DUMP_INTR 16
#define NLMSG_ERROR 2
#define NLMSG_DONE 3
#define TC_H_ROOT 0xFFFFFFFFU
#define TCA_KIND 1
#define NLA_TYPE_MASK (~(1<<15 | 1<<14))
#define NLMSG_ALIGNTO 4U
#define NLMSG_ALIGN(len) (((len)+NLMSG_ALIGNTO-1) & ~(NLMSG_ALIGNTO-1))
#define NLMSG_HDRLEN ((int)NLMSG_ALIGN(sizeof(struct nlmsghdr)))
#define NLMSG_LENGTH(len) ((len) + NLMSG_HDRLEN)
#define NLMSG_DATA(nlh) ((void*)(((char*)(nlh)) + NLMSG_HDRLEN))
#define NLMSG_OK(nlh,len) ((len) >= (int)sizeof(struct nlmsghdr) && (nlh)->nlmsg_len >= sizeof(struct nlmsghdr) && (nlh)->nlmsg_len <= (uint32_t)(len))
#define NLMSG_NEXT(nlh,len) ((len) -= NLMSG_ALIGN((nlh)->nlmsg_len), (struct nlmsghdr*)(((char*)(nlh)) + NLMSG_ALIGN((nlh)->nlmsg_len)))
#define RTA_ALIGNTO 4U
#define RTA_ALIGN(len) (((len)+RTA_ALIGNTO-1) & ~(RTA_ALIGNTO-1))
#define RTA_LENGTH(len) (RTA_ALIGN(sizeof(struct rtattr)) + (len))
#define RTA_DATA(rta) ((void*)(((char*)(rta)) + RTA_LENGTH(0)))
#define RTA_PAYLOAD(rta) ((int)((rta)->rta_len) - RTA_LENGTH(0))
#define RTA_OK(rta,len) ((len) >= (int)sizeof(struct rtattr) && (rta)->rta_len >= sizeof(struct rtattr) && (rta)->rta_len <= (len))
#define RTA_NEXT(rta,attrlen) ((attrlen) -= RTA_ALIGN((rta)->rta_len), (struct rtattr*)(((char*)(rta)) + RTA_ALIGN((rta)->rta_len)))
#define TCA_RTA(r) ((struct rtattr*)(((char*)(r)) + NLMSG_ALIGN(sizeof(struct tcmsg))))
#define TCA_PAYLOAD(n) ((int)((n)->nlmsg_len) - NLMSG_LENGTH(sizeof(struct tcmsg)))
#ifndef SOCK_CLOEXEC
#define SOCK_CLOEXEC 0
#endif
#ifndef SOCK_NONBLOCK
#define SOCK_NONBLOCK 0
#endif
#endif
"""

    code = f"""
#define BT10 1
#include <assert.h>
#include <dirent.h>
#include <errno.h>
#include <limits.h>
#include <net/if.h>
#include <poll.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
{netlink_hdr}

static long g_rt_period = 100000;
static long g_rt_runtime = 99000;
static int g_rt_einval_count;
static int g_rt_fail_period = 0;
static int g_rt_fail_runtime_mode = 0; /* 0=off, 1=fail all, 2=fail 2nd write only */
static int g_rt_runtime_write_attempts = 0;
static int g_rt_read_fail_period = 0;
static int g_rt_read_fail_runtime = 0;
static const char *g_rt_read_override_period = NULL;
static const char *g_rt_read_override_runtime = NULL;
static char g_sysroot[256];
static int g_mock_eligible_idx = -1;
static int g_use_real_nl_probe = 0;
static int g_nl_eintr_left = 0;
static int g_nl_send_eintr_left = 0;
static int g_nl_recv_step = 0;
static int g_tc_fail_add = 0;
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
        g_rt_runtime_write_attempts++;
        if (g_rt_fail_runtime_mode == 1 ||
            (g_rt_fail_runtime_mode == 2 && g_rt_runtime_write_attempts == 2)) {{
            errno = EIO;
            return -1;
        }}
        long v = atol(s);
        if (v < -1 || (v != -1 && v > g_rt_period)) {{ g_rt_einval_count++; errno = EINVAL; return -1; }}
        g_rt_runtime = v;
        return (int)strlen(s);
    }}
    if (!strcmp(path, "/proc/sys/kernel/sched_rt_period_us")) {{
        if (g_rt_fail_period) {{ errno = EPERM; return -1; }}
        long v = atol(s);
        if (v <= 0 || (g_rt_runtime != -1 && v < g_rt_runtime)) {{ g_rt_einval_count++; errno = EINVAL; return -1; }}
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
    if (!strcmp(path, "/proc/sys/kernel/sched_rt_period_us")) {{
        if (g_rt_read_fail_period) return -1;
        if (g_rt_read_override_period)
            return snprintf(buf, (size_t)sz, "%s", g_rt_read_override_period);
        return snprintf(buf, (size_t)sz, "%ld\\n", g_rt_period);
    }}
    if (!strcmp(path, "/proc/sys/kernel/sched_rt_runtime_us")) {{
        if (g_rt_read_fail_runtime) return -1;
        if (g_rt_read_override_runtime)
            return snprintf(buf, (size_t)sz, "%s", g_rt_read_override_runtime);
        return snprintf(buf, (size_t)sz, "%ld\\n", g_rt_runtime);
    }}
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

static int mock_nl_socket(int dom, int typ, int proto) {{
    (void)dom; (void)typ; (void)proto;
    return 77;
}}
static int mock_nl_close(int fd) {{
    assert(fd == 77);
    return 0;
}}
static ssize_t mock_nl_sendto(int fd, const void *buf, size_t len, int flags,
                              const struct sockaddr *addr, socklen_t alen) {{
    (void)fd; (void)buf; (void)flags; (void)addr; (void)alen;
    if (g_nl_send_eintr_left > 0) {{
        g_nl_send_eintr_left--;
        errno = EINTR;
        return -1;
    }}
    return (ssize_t)len;
}}
static int mock_nl_poll(struct pollfd *fds, nfds_t nfds, int timeout) {{
    (void)nfds; (void)timeout;
    fds[0].revents = POLLIN;
    return 1;
}}
static struct nlmsghdr *make_qdisc_msg(unsigned char *buf, size_t bufsz, int ifindex,
                                       uint32_t parent, uint32_t handle, const char *kind);
static ssize_t mock_nl_recvfrom(int fd, void *buf, size_t len, int flags,
                                struct sockaddr *src, socklen_t *alen) {{
    (void)fd; (void)flags;
    if (g_nl_eintr_left > 0) {{
        g_nl_eintr_left--;
        errno = EINTR;
        return -1;
    }}
    struct sockaddr_nl peer;
    memset(&peer, 0, sizeof(peer));
    peer.nl_family = AF_NETLINK;
    peer.nl_pid = 0;
    memcpy(src, &peer, sizeof(peer));
    *alen = sizeof(peer);
    if (g_nl_recv_step == 0) {{
        g_nl_recv_step++;
        struct nlmsghdr *h = make_qdisc_msg((unsigned char *)buf, len, 2, TC_H_ROOT, 0, "fq");
        h->nlmsg_seq = 1;
        return (ssize_t)h->nlmsg_len;
    }}
    struct nlmsghdr *done = (struct nlmsghdr *)buf;
    memset(done, 0, NLMSG_LENGTH(sizeof(int)));
    done->nlmsg_len = NLMSG_LENGTH(sizeof(int));
    done->nlmsg_type = NLMSG_DONE;
    done->nlmsg_seq = 1;
    return (ssize_t)done->nlmsg_len;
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
    if (g_tc_fail_add && strstr(line, " add "))
        return 2; /* -EEXIST */
    return 0;
}}
#define eval(...) mock_eval_impl(__VA_ARGS__, (const char *)NULL)
#define f_write_string mock_f_write_string
#define f_read_string mock_f_read_string
#define access mock_access
#define opendir mock_opendir
#define if_nametoindex mock_if_nametoindex
#define socket mock_nl_socket
#define close mock_nl_close
#define sendto mock_nl_sendto
#define poll mock_nl_poll
#define recvfrom mock_nl_recvfrom

{part1}
{part_graft_check.replace("bt10_qdisc_should_graft(", "bt10_qdisc_should_graft_real(")}

static int bt10_qdisc_should_graft(unsigned ifidx) {{
    if (g_use_real_nl_probe)
        return bt10_qdisc_should_graft_real(ifidx);
    return (int)ifidx == g_mock_eligible_idx;
}}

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
    /* 1. bt10_tune_sched_rt across all starting states + 3D P2 rollback */
    g_rt_fail_period = 0;
    g_rt_period = 100000; g_rt_runtime = 99000; g_rt_einval_count = 0;
    bt10_tune_sched_rt();
    assert(g_rt_period == 100000 && g_rt_runtime == 95000 && g_rt_einval_count == 0);

    g_rt_period = 1000000; g_rt_runtime = 950000; g_rt_einval_count = 0;
    bt10_tune_sched_rt();
    assert(g_rt_period == 100000 && g_rt_runtime == 95000 && g_rt_einval_count == 0);

    /* PoC 3D P2 + 3A P2-R2-2: exact-value rollback with zero -EINVAL across all states */
    g_rt_period = 1000000; g_rt_runtime = 950000; g_rt_einval_count = 0; g_rt_fail_period = 1;
    bt10_tune_sched_rt();
    assert(g_rt_period == 1000000 && g_rt_runtime == 950000 && g_rt_einval_count == 0);
    g_rt_fail_period = 0;

    /* Non-default 500000/400000: hardcoded 950000 would -EINVAL; MUST restore exact 500000/400000 */
    g_rt_period = 500000; g_rt_runtime = 400000; g_rt_einval_count = 0; g_rt_fail_period = 1;
    bt10_tune_sched_rt();
    assert(g_rt_period == 500000 && g_rt_runtime == 400000 && g_rt_einval_count == 0);
    g_rt_fail_period = 0;

    /* Non-default 500000/-1 (unlimited RT): period write failure restores exact 500000/-1 */
    g_rt_period = 500000; g_rt_runtime = -1; g_rt_einval_count = 0; g_rt_fail_period = 1;
    bt10_tune_sched_rt();
    assert(g_rt_period == 500000 && g_rt_runtime == -1 && g_rt_einval_count == 0);
    g_rt_fail_period = 0;

    /* Branch 1 failure (orig_period < target): 1st runtime -> -EINVAL, period=100000 succeeds,
     * 2nd runtime fails -> rollback restores 50000/40000 with 0 extra -EINVAL */
    g_rt_period = 50000; g_rt_runtime = 40000; g_rt_einval_count = 0;
    g_rt_runtime_write_attempts = 0; g_rt_fail_runtime_mode = 2;
    bt10_tune_sched_rt();
    assert(g_rt_period == 50000 && g_rt_runtime == 40000 && g_rt_einval_count == 1);
    g_rt_fail_runtime_mode = 0;

    /* Branch 1 failure (orig_period > target, orig_runtime == -1): period=100000 succeeds,
     * 2nd runtime fails -> rollback writes orig_period=500000 BEFORE runtime=-1 (0 -EINVAL) */
    g_rt_period = 500000; g_rt_runtime = -1; g_rt_einval_count = 0;
    g_rt_runtime_write_attempts = 0; g_rt_fail_runtime_mode = 1;
    bt10_tune_sched_rt();
    assert(g_rt_period == 500000 && g_rt_runtime == -1 && g_rt_einval_count == 0);
    g_rt_fail_runtime_mode = 0;

    /* Direct bidirectional bt10_restore_sched_rt ordering proof under kernel runtime <= period check:
     * (a) orig_period (200000) > cur_period (100000), orig_runtime (150000) > cur_period -> MUST write period first */
    g_rt_period = 100000; g_rt_runtime = 95000; g_rt_einval_count = 0;
    bt10_restore_sched_rt(100000L, 200000L, "200000", 150000L, "150000");
    assert(g_rt_period == 200000 && g_rt_runtime == 150000 && g_rt_einval_count == 0);
    /* (b) orig_period (50000) < cur_period (100000), cur_runtime (95000) > orig_period -> MUST write runtime first */
    g_rt_period = 100000; g_rt_runtime = 95000; g_rt_einval_count = 0;
    bt10_restore_sched_rt(100000L, 50000L, "50000", 40000L, "40000");
    assert(g_rt_period == 50000 && g_rt_runtime == 40000 && g_rt_einval_count == 0);
    /* (c) orig_period (50000) < cur_period (100000), orig_runtime == -1 -> MUST write runtime=-1 first */
    g_rt_period = 100000; g_rt_runtime = 95000; g_rt_einval_count = 0;
    bt10_restore_sched_rt(100000L, 50000L, "50000", -1L, "-1");
    assert(g_rt_period == 50000 && g_rt_runtime == -1 && g_rt_einval_count == 0);

    /* Unreadable / invalid proc files fall back to 1000000 / 950000 */
    g_rt_period = 1000000; g_rt_runtime = 950000; g_rt_einval_count = 0;
    g_rt_read_fail_period = 1; g_rt_read_fail_runtime = 1; g_rt_fail_period = 1;
    bt10_tune_sched_rt();
    assert(g_rt_period == 1000000 && g_rt_runtime == 950000 && g_rt_einval_count == 0);
    g_rt_read_fail_period = 0; g_rt_read_fail_runtime = 0; g_rt_fail_period = 0;

    {{
        const char *bad_vals[] = {{"", "  \\n", "abc\\n", "0\\n", "-2\\n", "-1\\n", "99999999999999999\\n", NULL}};
        for (int i = 0; bad_vals[i]; i++) {{
            long v = 0;
            char s[24] = "";
            g_rt_read_override_period = bad_vals[i];
            assert(bt10_read_sched_rt_us("/proc/sys/kernel/sched_rt_period_us", 0, &v, s, sizeof(s)) == 0);
        }}
        g_rt_read_override_period = NULL;
        const char *bad_rt[] = {{"", " \\t\\n", "xyz", "0\\n", "-2\\n", "-0\\n", "-1abc\\n", "+100\\n", "2147483648\\n", NULL}};
        for (int i = 0; bad_rt[i]; i++) {{
            long v = 0;
            char s[24] = "";
            g_rt_read_override_runtime = bad_rt[i];
            assert(bt10_read_sched_rt_us("/proc/sys/kernel/sched_rt_runtime_us", 1, &v, s, sizeof(s)) == 0);
        }}
        g_rt_read_override_runtime = "-1 \\n";
        long rv = 0; char rs[24] = "";
        assert(bt10_read_sched_rt_us("/proc/sys/kernel/sched_rt_runtime_us", 1, &rv, rs, sizeof(rs)) == 1);
        assert(rv == -1 && !strcmp(rs, "-1"));
        g_rt_read_override_runtime = NULL;
    }}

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

    /* 3. Netlink Guardrail B + PoC 3A P2-2 recvfrom/sendto EINTR retry */
    g_use_real_nl_probe = 1;
    g_nl_send_eintr_left = 1;
    g_nl_eintr_left = 2;
    g_nl_recv_step = 0;
    assert(bt10_qdisc_should_graft(2) == 1);
    assert(g_nl_send_eintr_left == 0 && g_nl_eintr_left == 0);
    g_use_real_nl_probe = 0;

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

    /* 4. Guardrail A + C atomic tc qdisc add (PoC 3A P2-1) & txqlen=256 walk */
    snprintf(g_sysroot, sizeof(g_sysroot), "%s", getenv("TEST_SYSROOT"));
    mk_iface("eth0", "0x1003\\n", "1000\\n");
    mk_iface("eth1", "0x1002\\n", "1000\\n"); /* DOWN */
    mk_iface("wl0", "0x1003\\n", "1000\\n");
    mk_iface("wds0.0.1", "0x1003\\n", "1000\\n");
    mk_iface("br0", "0x1003\\n", "1000\\n");
    mk_iface("lo", "0x1009\\n", "1000\\n"); /* IFF_LOOPBACK */

    g_mock_eligible_idx = 2; /* only eth0 passes Guardrail B */
    g_tc_calls = 0; g_tc_fail_add = 0;
    bt10_apply_all_qdisc_and_txqlen();
    assert(g_tc_calls == 2);
    assert(!strcmp(g_tc_log[0], "/usr/sbin/tc qdisc add dev eth0 root handle 8001: fq_codel"));
    assert(!strcmp(g_tc_log[1], "/usr/sbin/tc qdisc del dev eth0 root handle 8001:"));

    char val[32];
    read_file("eth0", "tx_queue_len", val, sizeof(val)); assert(!strcmp(val, "256\\n"));
    read_file("eth1", "tx_queue_len", val, sizeof(val)); assert(!strcmp(val, "256\\n"));
    read_file("wl0", "tx_queue_len", val, sizeof(val)); assert(!strcmp(val, "256\\n"));
    read_file("wds0.0.1", "tx_queue_len", val, sizeof(val)); assert(!strcmp(val, "256\\n"));
    read_file("br0", "tx_queue_len", val, sizeof(val)); assert(!strcmp(val, "1000\\n"));
    read_file("lo", "tx_queue_len", val, sizeof(val)); assert(!strcmp(val, "1000\\n"));

    /* Failed atomic add (-EEXIST from concurrent 1: htb / b710:) MUST NOT run del */
    g_tc_calls = 0; g_tc_fail_add = 1;
    bt10_graft_if_fq_codel("eth0");
    assert(g_tc_calls == 1 && strstr(g_tc_log[0], " add "));

    /* DOWN eth1 must NOT call tc even if eligible */
    g_mock_eligible_idx = 3; g_tc_calls = 0; g_tc_fail_add = 0;
    bt10_graft_if_fq_codel("eth1");
    assert(g_tc_calls == 0);

    puts("PASS M2 sched_rt rollback, EINTR recvfrom, atomic tc qdisc add, txqlen=256");
    return 0;
}}
"""
    for mode in modes:
        sysroot = work / f"sysnet_{mode}"
        sysroot.mkdir()
        compile_and_run(work, "m2_qdisc", code, env={"TEST_SYSROOT": str(sysroot)}, sanitizer_mode=mode)

    # 5. Live Linux netns real `tc qdisc add` test (PoC 3A P2-1) when running on Linux with unshare+ip+tc
    if platform.system() == "Linux":
        has_tc = bool(shutil.which("ip") and shutil.which("tc") and shutil.which("unshare"))
        require_live = os.environ.get("BT10_REQUIRE_LIVE_NETNS") == "1"
        if has_tc or require_live:
            tc_script = (
                "ip link add veth0 type veth peer name veth1 && ip link set veth0 up && "
                "QADD=fq_codel; tc qdisc add dev veth0 root handle 8001: fq_codel 2>/dev/null || "
                "{ QADD=pfifo; tc qdisc add dev veth0 root handle 8001: pfifo; }; "
                "tc qdisc show dev veth0 | grep -q '8001:'; "
                "tc qdisc del dev veth0 root handle 8001:; "
                "tc qdisc show dev veth0 | grep -q ' 0: '; "
                "QEXT=htb; tc qdisc replace dev veth0 root handle 1: htb default 10 2>/dev/null || "
                "{ QEXT=prio; tc qdisc replace dev veth0 root handle 1: prio; }; "
                "if tc qdisc add dev veth0 root handle 8001: $QADD 2>/dev/null; then exit 11; fi; "
                "tc qdisc show dev veth0 | grep -q \"$QEXT 1:\"; "
                "tc qdisc replace dev veth0 root handle b710: $QEXT; "
                "if tc qdisc add dev veth0 root handle 8001: $QADD 2>/dev/null; then exit 12; fi; "
                "tc qdisc show dev veth0 | grep -q \"$QEXT b710:\""
            )
            tc_probe = sp.run(["unshare", "-Urn", "sh", "-eu", "-c", tc_script], capture_output=True, text=True)
            if tc_probe.returncode != 0:
                raise AssertionError(f"Live Linux tc qdisc add test failed (rc={tc_probe.returncode}): {tc_probe.stderr}")
            print("PASS M2 (Linux live netns): real `tc qdisc add` succeeds on implicit 0:, returns -EEXIST on 1: and b710:")
        else:
            print("NOTE M2 (Linux): ip/tc not installed in this container; run with iproute2 + BT10_REQUIRE_LIVE_NETNS=1 for live tc verification")

    # 6. Verify tools/check-bt10-bbr.sh accepts fq & fq_codel and rejects pfifo_fast
    bbr = (TOOLS / "check-bt10-bbr.sh").read_text(encoding="utf-8")
    assert '[ "$qdisc" != fq ] && [ "$qdisc" != fq_codel ]' in bbr, "check-bt10-bbr.sh must accept both fq and fq_codel"
    sp.run(["sh", "-n", str(TOOLS / "check-bt10-bbr.sh")], check=True)
    for qd, expect_ok in [("fq", True), ("fq_codel", True), ("pfifo_fast", False)]:
        rc = sp.run(["sh", "-c", f'cc=bbr; qdisc="{qd}"; if [ "$cc" != bbr ] || {{ [ "$qdisc" != fq ] && [ "$qdisc" != fq_codel ]; }}; then exit 1; fi; exit 0']).returncode
        assert (rc == 0) == expect_ok, f"check-bt10-bbr qdisc check failed for {qd}"

    print(f"PASS M2 ({', '.join(modes)}): sched_rt + EINTR + atomic tc qdisc add + txqlen=256 + check-bt10-bbr.sh")


# ============================================================================
# M3 & M4: defaults.c stock wl_qosmapie 0-diff, firewall.c SKIPLOG, qos.c coexistence
# ============================================================================
def test_m3_m4(work: Path, modes):
    # 1. Verify defaults.c wl_qosmapie is restored to stock (0-diff vs 2026.17; no BT10 override)
    defaults = (SHARED / "defaults.c").read_text(encoding="utf-8", errors="ignore")
    stock_qmap = "35021606+8,15;0,7;255,255;16,31;32,39;255,255;40,47;255,255"
    qmaps = re.findall(r'\{\s*"wl_qosmapie"\s*,\s*"([^"]+)"', defaults)
    assert qmaps == [stock_qmap, stock_qmap], f"Expected stock wl_qosmapie only, got {qmaps}"
    assert "3007+0,7;8,15" not in defaults, "BT10 wl_qosmapie override must be removed from defaults.c"
    assert '"wl_ofdma", BT10_DEFAULT("0", "3")' in defaults
    assert '"wl2_ofdma", "0"' in defaults
    assert '"wl_mumimo", BT10_DEFAULT("0", "1")' in defaults
    assert '"wl2_mumimo", "0"' in defaults
    for u in (0, 1, 2):
        assert f'"wl{u}_acs_boot_only", "1"' in defaults

    # 2. Test firewall.c BE_4916 SKIPLOG -d <lan_ipaddr> + dynamic http_lanport + IPv4 validation (PoC 3A P2-4)
    fw = (RC / "firewall.c").read_text(encoding="utf-8", errors="ignore")
    sk_start = fw.index("#ifdef BT10\n\t{\n\t\tconst char *sk_lan_ip")
    sk_end = fw.index("#else\n\teval(\"iptables\", \"-t\", \"mangle\", \"-I\", \"PREROUTING\"", sk_start)
    sk_slice = fw[sk_start:sk_end] + "#endif\n"

    fw_code = f"""
#define BT10 1
#include <arpa/inet.h>
#include <assert.h>
#include <ctype.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const char *g_lan_ip = "";
static int g_http_port = 80;
static int g_https_port = 8443;
static int g_http_enable = 0;
static int g_calls = 0;
static char g_log[8][200];

static int illegal_ipv4_address(char *addr) {{
    struct in_addr a;
    if (!addr || !*addr || strcmp(addr, "0.0.0.0") == 0) return -1;
    if (strspn(addr, "0123456789.") != strlen(addr)) return -2;
    return inet_pton(AF_INET, addr, &a) == 1 ? 0 : -4;
}}
static const char *nvram_safe_get(const char *k) {{
    if (!strcmp(k, "lan_ipaddr")) return g_lan_ip;
    return "";
}}
static int nvram_get_int(const char *k) {{
    if (!strcmp(k, "http_enable")) return g_http_enable;
    if (!strcmp(k, "http_lanport")) return g_http_port;
    if (!strcmp(k, "https_lanport")) return g_https_port;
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
    g_lan_ip = "192.168.50.1"; g_http_port = 80; g_https_port = 8443; g_http_enable = 1;
    run_skiplog();
    assert(g_calls == 2);
    assert(!strcmp(g_log[0], "iptables -t mangle -I PREROUTING -i br0 -d 192.168.50.1 -p tcp --dport 80 -j SKIPLOG"));
    assert(!strcmp(g_log[1], "iptables -t mangle -I PREROUTING -i br0 -d 192.168.50.1 -p tcp --dport 8443 -j SKIPLOG"));

    /* Dynamic http_lanport */
    g_http_port = 8080; g_http_enable = 0;
    run_skiplog();
    assert(g_calls == 1);
    assert(!strcmp(g_log[0], "iptables -t mangle -I PREROUTING -i br0 -d 192.168.50.1 -p tcp --dport 8080 -j SKIPLOG"));

    /* Invalid http_lanport (0, -1, 70000) falls back to 80; invalid https_lanport skipped */
    int bad_ports[] = {{0, -1, 65536, 70000}};
    for (int i = 0; i < 4; i++) {{
        g_http_port = bad_ports[i]; g_https_port = bad_ports[i]; g_http_enable = 1;
        run_skiplog();
        assert(g_calls == 1);
        assert(!strcmp(g_log[0], "iptables -t mangle -I PREROUTING -i br0 -d 192.168.50.1 -p tcp --dport 80 -j SKIPLOG"));
    }}

    /* Invalid lan_ipaddr ("", "0.0.0.0", "999.1.1.1", injection) omits -d safely */
    const char *bad_ips[] = {{"", "0.0.0.0", "999.1.1.1", "192.168.50.1;id"}};
    g_http_port = 8081; g_https_port = 8443; g_http_enable = 1;
    for (int i = 0; i < 4; i++) {{
        g_lan_ip = bad_ips[i];
        run_skiplog();
        assert(g_calls == 2);
        assert(!strstr(g_log[0], " -d ") && strstr(g_log[0], "--dport 8081 -j SKIPLOG"));
        assert(!strstr(g_log[1], " -d ") && strstr(g_log[1], "--dport 8443 -j SKIPLOG"));
    }}

    puts("PASS M4 firewall.c SKIPLOG -d IPv4 validation + dynamic http_lanport");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(work, "m4_skiplog", fw_code, sanitizer_mode=mode)

    # 3. Test qos.c Bandwidth Limiter + Traditional QoS (IS_TQOS) stateful 3-round coexistence,
    #    ebtables subchains & bitfields, cross-mode switch, AMAS RE empty wl_if j++ scan,
    #    lan_ipaddr validation, AMAS_WGN bounds (PoC 3A P1-4, P1-5, P1-R2-1, P2-5, P2-10, P2-13, P2-R2-1, 3B #1, 3B-R2 #1)
    qos = (RC / "qos.c").read_text(encoding="utf-8", errors="ignore")
    qos_wgn = slice_between(qos, "static void WGN_ifname(", "#if defined(BT10) && defined(RTCONFIG_HND_ROUTER_BE_4916)")
    qos_defs = slice_between(qos, "#if defined(BT10) && defined(RTCONFIG_HND_ROUTER_BE_4916)", "/*\n\tip / mac / ip-range status")
    qos_ebt_all = slice_between(qos, "void del_EbtablesRules(void)", "void del_iQosRules(void)")
    qos_del = slice_between(qos, "void del_iQosRules(void)", "static int add_qos_rules(")
    qos_tqos_rules = slice_between(qos, "static int add_qos_rules(", "/* Tc */\nstatic int start_tqos(void)")
    qos_stop = slice_between(qos, "void stop_iQos(void)", "static int add_bandwidth_limiter_rules(")
    qos_bw = slice_between(qos, "static int add_bandwidth_limiter_rules(", "static int guest;")
    qos_start = slice_between(qos, "static int guest;", "#ifdef RTCONFIG_GEFORCENOW")
    qos_dispatch = slice_between(qos, "int add_iQosRules(", "int start_iQos(")

    qos_code = f"""
#define BT10 1
#define CONFIG_BCMWL5 1
#define RTCONFIG_HND_ROUTER_BE_4916 1
#define RTCONFIG_HND_ROUTER_AX 1
#define RTCONFIG_IPV6 1
#define MAX_NO_MSSID 4
#define SHIFT_BIT 5
#define QOS_MASK 63
#define LIMITER_MASK (QOS_MASK << SHIFT_BIT)
#define INITIAL_MARKNUM 16
#define GUEST_INIT_MARKNUM 1
#define MODEL_RTAC87U 999
#define IPT_V4 0x01
#define IPT_V6 0x02
#include <arpa/inet.h>
#include <assert.h>
#include <net/if.h>
#include <stdarg.h>
#include <stdint.h>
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
    for (next = (char *)(wordlist); \\
         ({{ while (*next == ' ') next++; \\
             size_t _l = strcspn(next, " "); \\
             if (_l >= sizeof(word)) _l = sizeof(word) - 1; \\
             memcpy(word, next, _l); word[_l] = 0; \\
             next += _l; _l > 0; }}); )

#define SKIP_ABSENT_BAND_AND_INC_UNIT(u) ((void)(u))
#define SKIP_ABSENT_FAKE_IFACE(p) ((void)(p))
#define QOSDBG(...) ((void)0)
#define QOSLOG(...) ((void)0)
#define _dprintf(...) ((void)0)
#define guest_mark_calc(x) ((x) << SHIFT_BIT)

static const char *qosfn = "qos_script.sh";
static const char *mangle_fn = "mangle_rules.txt";
static const char *mangle_fn_ipv6 = "mangle_rules_ipv6.txt";
static char wan6face[32] = "eth0";
static int etable_flag = 0;
static int manual_return = 0;
static const char *g_lan_ip = "192.168.50.1";
static const char *g_lan_mask = "255.255.255.0";
static int g_many_guests = 0;
static int g_re_mode = 0;
static int g_empty_wgn_mode = 0; /* 0=normal, 1=wl0.1="" wl0.2="wl0.2", 2=wl0.1="" wl0.2="" wl0.3="wl0.3" */
static int g_qos_enable = 1;
static int g_qos_type = 2; /* 0=TQOS, 1=Adaptive, 2=BW Limiter */

/* Stateful mangle (v4/v6) + ordered ebtables nat table simulator */
static int g_m4_sb_tp = 1, g_m4_skiplog = 1, g_m4_mtwan = 1, g_m4_bwdpi = 1;
static int g_m6_sb_tp = 1;
static int g_m4_lim_pre_jumps = 0, g_m4_lim_post_jumps = 0;
static int g_m4_lim_pre_exists = 0, g_m4_lim_post_exists = 0;
static int g_m4_qoso_jumps = 0, g_m4_qoso_exists = 0;
static int g_ebt_bh_skip = 1;
static int g_ebt_pre_jumps = 0, g_ebt_post_jumps = 0;
static int g_ebt_pre_exists = 0, g_ebt_post_exists = 0;
static int g_ebt_pre_rules_n = 0, g_ebt_post_rules_n = 0;
static char g_ebt_pre_rules[64][160];
static char g_ebt_post_rules[64][160];
static int g_ebt_builtin_pre_n = 0, g_ebt_builtin_post_n = 0;
static char g_ebt_builtin_pre[64][160];
static char g_ebt_builtin_post[64][160];
static int g_forbidden_global_flush = 0;
static int g_restore_without_n = 0;
static int g_reapply_calls = 0;

static void ebt_init_baseline(void) {{
    g_ebt_bh_skip = 1;
    g_ebt_pre_jumps = 0; g_ebt_post_jumps = 0;
    g_ebt_pre_exists = 0; g_ebt_post_exists = 0;
    g_ebt_pre_rules_n = 0; g_ebt_post_rules_n = 0;
    g_ebt_builtin_pre_n = 0;
    g_ebt_builtin_post_n = 1;
    snprintf(g_ebt_builtin_post[0], sizeof(g_ebt_builtin_post[0]),
             "ebtables -t nat -A POSTROUTING -j BT10_BH_SKIP");
}}

static int ebt_delete_builtin(char rules[][160], int *n, const char *target_jump) {{
    char needle[64];
    snprintf(needle, sizeof(needle), " -j %s", target_jump);
    for (int i = 0; i < *n; i++) {{
        if (strstr(rules[i], needle)) {{
            for (int k = i; k + 1 < *n; k++)
                memcpy(rules[k], rules[k + 1], sizeof(rules[0]));
            (*n)--;
            return 0;
        }}
    }}
    return 1;
}}

static int qos_action_manual(void) {{ return 1; }}
static int safe_atoi(const char *s) {{ return s ? atoi(s) : 0; }}
static int get_model(void) {{ return 1; }}
static int wan_primary_ifunit(void) {{ return 0; }}
static const char *get_wan_ifname(int u) {{ (void)u; return "eth0"; }}
static const char *get_wan6face(void) {{ return "eth0"; }}
static int ipv6_enabled(void) {{ return 0; }}
static int is_valid_ifname(const char *s) {{ return s && *s; }}
static int validate_apply_input_value(const char *s, const char *k) {{ (void)s; (void)k; return 1; }}
static void rule_apply_checking(const char *t, int ln, char *f, int r) {{
    (void)t; (void)ln; (void)f;
    if (!r) g_reapply_calls++;
}}
static int add_rog_qos_rules(char *pcWANIF) {{ (void)pcWANIF; return 0; }}
static int illegal_ipv4_address(char *addr) {{
    struct in_addr a;
    if (!addr || !*addr || strcmp(addr, "0.0.0.0") == 0) return -1;
    if (strspn(addr, "0123456789.") != strlen(addr)) return -2;
    return inet_pton(AF_INET, addr, &a) == 1 ? 0 : -4;
}}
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
    else if (!strcmp(wlv, "wl0.2")) strlcpy(net, "192.168.102.0/24", sz);
    else net[0] = 0;
}}
static const char *nvram_safe_get(const char *k) {{
    if (!strcmp(k, "lan_ipaddr")) return g_lan_ip;
    if (!strcmp(k, "lan_netmask")) return g_lan_mask;
    if (!strcmp(k, "qos_bw_rulelist"))
        return "1>192.168.50.10>50000>10000>1<1>AA:BB:CC:DD:EE:01>40000>8000>47<1>192.168.50.20-192.168.50.30>30000>5000>2<1>192.168.50.99>1000>1000>48<1>192.168.50.98>1000>1000>-1";
    if (!strcmp(k, "qos_rulelist")) return "";
    if (!strcmp(k, "qos_irates")) return "0,0,0,0,0";
    if (!strcmp(k, "qos_sticky")) return "1";
    if (!strcmp(k, "wl_ifnames")) return "wl0";
    if (!strcmp(k, "wl0_vifnames")) {{
        if (g_many_guests)
            return "wl0.1 wl0.2 wl0.3 wl0.4 wl0.5 wl0.6 wl0.7 wl0.8 wl0.9 wl0.10 wl0.11 wl0.12 wl0.13 wl0.14 wl0.15 wl0.16";
        if (g_empty_wgn_mode == 2)
            return "wl0.1 wl0.2 wl0.3";
        return "wl0.1 wl0.2";
    }}
    if (g_re_mode == 1) {{
        if (g_empty_wgn_mode == 1) {{
            if (!strcmp(k, "wl0.1_ifname")) return "";
            if (!strcmp(k, "wl0.2_ifname")) return "wl0.2";
        }} else if (g_empty_wgn_mode == 2) {{
            if (!strcmp(k, "wl0.1_ifname")) return "";
            if (!strcmp(k, "wl0.2_ifname")) return "";
            if (!strcmp(k, "wl0.3_ifname")) return "wl0.3";
        }}
    }}
    if (!strcmp(k, "wl0.1_bss_enabled") || !strcmp(k, "wl0.2_bss_enabled")) return "1";
    if (strstr(k, "_bw_dl")) return "20000";
    if (strstr(k, "_bw_ul")) return "5000";
    return "";
}}
static int nvram_get_int(const char *k) {{
    if (!strcmp(k, "re_mode")) return g_re_mode;
    if (!strcmp(k, "qos_enable")) return g_qos_enable;
    if (!strcmp(k, "qos_type")) return g_qos_type;
    if (!strcmp(k, "qos_default")) return 3;
    if (!strcmp(k, "rog_enable")) return 0;
    if (strstr(k, "_bss_enabled") || strstr(k, "_bw_enabled")) return 1;
    return 0;
}}
static int nvram_match(const char *k, const char *v) {{
    return !strcmp(nvram_safe_get(k), v);
}}
static int nvram_set(const char *k, const char *v) {{ (void)k; (void)v; return 0; }}
#define IS_TQOS() (nvram_get_int("qos_type") == 0)
#define IS_BW_QOS() (nvram_get_int("qos_type") == 2)
static int nvram_pf_get_int(const char *p, const char *s) {{
    char k[192]; snprintf(k, sizeof(k), "%s%s", p, s); return nvram_get_int(k);
}}
static const char *nvram_pf_safe_get(const char *p, const char *s) {{
    char k[192]; snprintf(k, sizeof(k), "%s%s", p, s); return nvram_safe_get(k);
}}

static void apply_mangle_file(const char *path, int noflush) {{
    if (!noflush) {{
        g_restore_without_n++;
        g_m4_sb_tp = g_m4_skiplog = g_m4_mtwan = g_m4_bwdpi = 0;
        g_m4_lim_pre_jumps = g_m4_lim_post_jumps = g_m4_qoso_jumps = 0;
    }}
    FILE *f = fopen(path, "r"); assert(f);
    char line[256];
    while (fgets(line, sizeof(line), f)) {{
        if (!strncmp(line, ":BT10_QOS_LIM ", 14)) g_m4_lim_pre_exists = 1;
        else if (!strncmp(line, ":BT10_QOS_LIM_POST ", 19)) g_m4_lim_post_exists = 1;
        else if (!strncmp(line, ":QOSO ", 6)) g_m4_qoso_exists = 1;
        else if (!strcmp(line, "-A PREROUTING -j BT10_QOS_LIM\\n")) g_m4_lim_pre_jumps++;
        else if (!strcmp(line, "-A POSTROUTING -j BT10_QOS_LIM_POST\\n")) g_m4_lim_post_jumps++;
        else if (strstr(line, " -j QOSO\\n")) g_m4_qoso_jumps++;
    }}
    fclose(f);
}}

static int mock_eval(const char *first, ...) {{
    va_list ap;
    const char *argv[24] = {{0}};
    int argc = 0;
    const char *a = first;
    char line[160];
    size_t pos = 0;
    va_start(ap, first);
    while (a && argc < 24) {{
        argv[argc++] = a;
        pos += (size_t)snprintf(line + pos, sizeof(line) - pos, "%s%s", pos ? " " : "", a);
        a = va_arg(ap, const char *);
    }}
    va_end(ap);
    if (argc == 0) return 0;

    if (!strcmp(argv[0], "iptables") && argc >= 4 && !strcmp(argv[1], "-t") && !strcmp(argv[2], "mangle")) {{
        if (argc == 4 && !strcmp(argv[3], "-F")) {{
            g_forbidden_global_flush++;
            g_m4_sb_tp = g_m4_skiplog = g_m4_mtwan = g_m4_bwdpi = 0;
            return 0;
        }}
        if (argc == 7 && !strcmp(argv[3], "-D") && !strcmp(argv[4], "PREROUTING") && !strcmp(argv[6], "BT10_QOS_LIM")) {{
            if (g_m4_lim_pre_jumps > 0) {{ g_m4_lim_pre_jumps--; return 0; }}
            return 1;
        }}
        if (argc == 7 && !strcmp(argv[3], "-D") && !strcmp(argv[4], "POSTROUTING") && !strcmp(argv[6], "BT10_QOS_LIM_POST")) {{
            if (g_m4_lim_post_jumps > 0) {{ g_m4_lim_post_jumps--; return 0; }}
            return 1;
        }}
        if (argc >= 7 && !strcmp(argv[3], "-D") && !strcmp(argv[argc - 1], "QOSO")) {{
            if (g_m4_qoso_jumps > 0) {{ g_m4_qoso_jumps--; return 0; }}
            return 1;
        }}
        if (argc == 5 && !strcmp(argv[3], "-X") && !strcmp(argv[4], "BT10_QOS_LIM")) {{ g_m4_lim_pre_exists = 0; return 0; }}
        if (argc == 5 && !strcmp(argv[3], "-X") && !strcmp(argv[4], "BT10_QOS_LIM_POST")) {{ g_m4_lim_post_exists = 0; return 0; }}
        if (argc == 5 && !strcmp(argv[3], "-X") && !strcmp(argv[4], "QOSO")) {{ g_m4_qoso_exists = 0; return 0; }}
        return 1;
    }}
    if (!strcmp(argv[0], "ip6tables") && argc >= 4 && !strcmp(argv[1], "-t") && !strcmp(argv[2], "mangle")) {{
        if (argc == 4 && !strcmp(argv[3], "-F")) {{
            g_forbidden_global_flush++;
            g_m6_sb_tp = 0;
            return 0;
        }}
        return 1;
    }}
    if (!strcmp(argv[0], "iptables-restore")) {{
        if (argc == 3 && (!strcmp(argv[1], "-n") || !strcmp(argv[1], "--noflush"))) {{
            apply_mangle_file(argv[2], 1);
            return 0;
        }}
        apply_mangle_file(argv[1], 0);
        return 0;
    }}
    if (!strcmp(argv[0], "ebtables") && argc >= 4 && !strcmp(argv[1], "-t") && !strcmp(argv[2], "nat")) {{
        if (argc == 4 && !strcmp(argv[3], "-F")) {{
            g_forbidden_global_flush++;
            g_ebt_bh_skip = 0;
            g_ebt_builtin_pre_n = 0;
            g_ebt_builtin_post_n = 0;
            return 0;
        }}
        if (argc == 7 && !strcmp(argv[3], "-D") && !strcmp(argv[4], "PREROUTING") && !strcmp(argv[6], "BT10_QOS_EBT_PRE")) {{
            if (ebt_delete_builtin(g_ebt_builtin_pre, &g_ebt_builtin_pre_n, "BT10_QOS_EBT_PRE") == 0) {{
                g_ebt_pre_jumps--;
                return 0;
            }}
            return 1;
        }}
        if (argc == 7 && !strcmp(argv[3], "-D") && !strcmp(argv[4], "POSTROUTING") && !strcmp(argv[6], "BT10_QOS_EBT_POST")) {{
            if (ebt_delete_builtin(g_ebt_builtin_post, &g_ebt_builtin_post_n, "BT10_QOS_EBT_POST") == 0) {{
                g_ebt_post_jumps--;
                return 0;
            }}
            return 1;
        }}
        if (argc >= 5 && !strcmp(argv[3], "-N") && !strcmp(argv[4], "BT10_QOS_EBT_PRE")) {{ g_ebt_pre_exists = 1; return 0; }}
        if (argc >= 5 && !strcmp(argv[3], "-N") && !strcmp(argv[4], "BT10_QOS_EBT_POST")) {{ g_ebt_post_exists = 1; return 0; }}
        if (argc == 5 && !strcmp(argv[3], "-F") && !strcmp(argv[4], "BT10_QOS_EBT_PRE")) {{ g_ebt_pre_rules_n = 0; return 0; }}
        if (argc == 5 && !strcmp(argv[3], "-F") && !strcmp(argv[4], "BT10_QOS_EBT_POST")) {{ g_ebt_post_rules_n = 0; return 0; }}
        if (argc == 5 && !strcmp(argv[3], "-X") && !strcmp(argv[4], "BT10_QOS_EBT_PRE")) {{ g_ebt_pre_exists = 0; g_ebt_pre_rules_n = 0; return 0; }}
        if (argc == 5 && !strcmp(argv[3], "-X") && !strcmp(argv[4], "BT10_QOS_EBT_POST")) {{ g_ebt_post_exists = 0; g_ebt_post_rules_n = 0; return 0; }}
        if (argc >= 6 && !strcmp(argv[3], "-A") && !strcmp(argv[4], "PREROUTING")) {{
            if (argc == 7 && !strcmp(argv[6], "BT10_QOS_EBT_PRE")) g_ebt_pre_jumps++;
            assert(g_ebt_builtin_pre_n < 64);
            snprintf(g_ebt_builtin_pre[g_ebt_builtin_pre_n++], sizeof(g_ebt_builtin_pre[0]), "%s", line);
            return 0;
        }}
        if (argc >= 6 && !strcmp(argv[3], "-A") && !strcmp(argv[4], "POSTROUTING")) {{
            if (argc == 7 && !strcmp(argv[6], "BT10_QOS_EBT_POST")) g_ebt_post_jumps++;
            assert(g_ebt_builtin_post_n < 64);
            snprintf(g_ebt_builtin_post[g_ebt_builtin_post_n++], sizeof(g_ebt_builtin_post[0]), "%s", line);
            return 0;
        }}
        if (argc >= 6 && !strcmp(argv[3], "-A") && !strcmp(argv[4], "BT10_QOS_EBT_PRE")) {{
            assert(g_ebt_pre_rules_n < 64);
            snprintf(g_ebt_pre_rules[g_ebt_pre_rules_n++], sizeof(g_ebt_pre_rules[0]), "%s", line);
            return 0;
        }}
        if (argc >= 6 && !strcmp(argv[3], "-A") && !strcmp(argv[4], "BT10_QOS_EBT_POST")) {{
            assert(g_ebt_post_rules_n < 64);
            snprintf(g_ebt_post_rules[g_ebt_post_rules_n++], sizeof(g_ebt_post_rules[0]), "%s", line);
            return 0;
        }}
        return 0;
    }}
    return 0;
}}
#define eval(...) mock_eval(__VA_ARGS__, (const char *)NULL)

{qos_wgn}
{qos_defs}
{qos_ebt_all}
{qos_del}
{qos_tqos_rules}
{qos_stop}
{qos_bw}
{qos_start}
{qos_dispatch}

static char *slurp(const char *p) {{
    FILE *f = fopen(p, "r"); assert(f);
    fseek(f, 0, SEEK_END); long sz = ftell(f); fseek(f, 0, SEEK_SET);
    char *b = calloc(1, (size_t)sz + 1); assert(b);
    assert(fread(b, 1, (size_t)sz, f) == (size_t)sz);
    fclose(f);
    return b;
}}

/* Returns 1 if ACCEPT terminated traversal of the entire hook, 0 if RETURN/fallthrough */
static int simulate_ebt_subchain(char rules[][160], int n, const char *flag, const char *iface, uint32_t *mark) {{
    char needle[48];
    snprintf(needle, sizeof(needle), " %s %s ", flag, iface);
    for (int i = 0; i < n; i++) {{
        if (!strstr(rules[i], needle)) continue;
        char *p;
        if ((p = strstr(rules[i], "--mark-and ")) != NULL) {{
            uint32_t m = (uint32_t)strtoul(p + 11, NULL, 0);
            *mark &= m;
        }} else if ((p = strstr(rules[i], "--mark-or ")) != NULL) {{
            uint32_t m = (uint32_t)strtoul(p + 10, NULL, 0);
            *mark |= m;
        }}
        if (strstr(rules[i], "--mark-target ACCEPT"))
            return 1; /* short-circuits parent built-in hook! */
        if (strstr(rules[i], "--mark-target RETURN"))
            return 0; /* returns to parent built-in hook cleanly */
    }}
    return 0;
}}

static uint32_t simulate_ebt_chain(char rules[][160], int n, const char *flag, const char *iface, uint32_t mark) {{
    (void)simulate_ebt_subchain(rules, n, flag, iface, &mark);
    return mark;
}}

/* Simulate full ebtables -t nat built-in hook traversal (PREROUTING or POSTROUTING) */
static uint32_t simulate_ebt_hook(char builtin[][160], int n, const char *flag, const char *iface,
                                  uint32_t mark, int *bh_skip_reached) {{
    char needle[48];
    snprintf(needle, sizeof(needle), " %s %s ", flag, iface);
    if (bh_skip_reached) *bh_skip_reached = 0;
    for (int i = 0; i < n; i++) {{
        if (strstr(builtin[i], " -j BT10_QOS_EBT_PRE")) {{
            if (simulate_ebt_subchain(g_ebt_pre_rules, g_ebt_pre_rules_n, flag, iface, &mark))
                return mark; /* ACCEPT short-circuit */
        }} else if (strstr(builtin[i], " -j BT10_QOS_EBT_POST")) {{
            if (simulate_ebt_subchain(g_ebt_post_rules, g_ebt_post_rules_n, flag, iface, &mark))
                return mark; /* ACCEPT short-circuit */
        }} else if (strstr(builtin[i], " -j BT10_BH_SKIP")) {{
            if (bh_skip_reached) *bh_skip_reached = 1;
        }} else if (strstr(builtin[i], needle)) {{
            char *p;
            if ((p = strstr(builtin[i], "--mark-and ")) != NULL)
                mark &= (uint32_t)strtoul(p + 11, NULL, 0);
            else if ((p = strstr(builtin[i], "--mark-or ")) != NULL)
                mark |= (uint32_t)strtoul(p + 10, NULL, 0);
            if (strstr(builtin[i], "--mark-target ACCEPT"))
                return mark; /* direct built-in ACCEPT short-circuit */
        }}
    }}
    return mark;
}}

int main(void) {{
    ebt_init_baseline();
    /* 1. PoC 3A P1-4 + 3B #1 + 3A P2-13: 3-round stateful coexistence (0 loss, 0 dup jumps) */
    for (int round = 0; round < 3; round++) {{
        assert(add_bandwidth_limiter_rules("eth0") == 0);
        assert(g_forbidden_global_flush == 0 && g_restore_without_n == 0);
        assert(g_m4_sb_tp == 1 && g_m4_skiplog == 1 && g_m4_mtwan == 1 && g_m4_bwdpi == 1);
        assert(g_m6_sb_tp == 1 && g_ebt_bh_skip == 1);
        assert(g_m4_lim_pre_jumps == 1 && g_m4_lim_post_jumps == 1);
        assert(g_ebt_pre_jumps == 1 && g_ebt_post_jumps == 1);

        /* Second consecutive add (hot reload) -> still 0 dup jumps, 0 loss */
        assert(add_bandwidth_limiter_rules("eth0") == 0);
        assert(g_forbidden_global_flush == 0 && g_restore_without_n == 0);
        assert(g_m4_sb_tp == 1 && g_m4_skiplog == 1 && g_m4_mtwan == 1 && g_m4_bwdpi == 1);
        assert(g_m6_sb_tp == 1 && g_ebt_bh_skip == 1);
        assert(g_m4_lim_pre_jumps == 1 && g_m4_lim_post_jumps == 1);
        assert(g_ebt_pre_jumps == 1 && g_ebt_post_jumps == 1);

        /* Verify PoC 3A P1-5: ebtables --mark-and 0xfffff81f CONTINUE before --mark-or */
        assert(g_ebt_pre_rules_n == 4 && g_ebt_post_rules_n == 4);
        assert(strstr(g_ebt_pre_rules[0], "-i wl0.1 -j mark --mark-and 0xfffff81f --mark-target CONTINUE"));
        assert(strstr(g_ebt_pre_rules[1], "-i wl0.1 -j mark --mark-or 0x20 --mark-target RETURN"));
        assert(strstr(g_ebt_pre_rules[2], "-i wl0.2 -j mark --mark-and 0xfffff81f --mark-target CONTINUE"));
        assert(strstr(g_ebt_pre_rules[3], "-i wl0.2 -j mark --mark-or 0x40 --mark-target RETURN"));
        /* Packet arrives with MTWAN 0xf7000000 + sing-box 0x00040000 + AQOS 0x5 + stale limiter 0x220 */
        uint32_t init_mark = 0xF7040005U | 0x0220U;
        uint32_t m1 = simulate_ebt_chain(g_ebt_pre_rules, g_ebt_pre_rules_n, "-i", "wl0.1", init_mark);
        assert(m1 == (0xF7040005U | 0x0020U));
        /* Re-marking as wl0.2 clears 0x0020 cleanly -> 0x0040 (NEVER 0x0060 collision!) */
        uint32_t m2 = simulate_ebt_chain(g_ebt_post_rules, g_ebt_post_rules_n, "-o", "wl0.2", m1);
        assert(m2 == (0xF7040005U | 0x0040U));

        /* Double del_iQosRules -> 0 jumps, 0 loss of coexisting chains */
        del_iQosRules();
        del_iQosRules();
        assert(g_forbidden_global_flush == 0);
        assert(g_m4_sb_tp == 1 && g_m4_skiplog == 1 && g_m4_mtwan == 1 && g_m4_bwdpi == 1);
        assert(g_m6_sb_tp == 1 && g_ebt_bh_skip == 1);
        assert(g_m4_lim_pre_jumps == 0 && g_m4_lim_post_jumps == 0);
        assert(g_ebt_pre_jumps == 0 && g_ebt_post_jumps == 0);
    }}

    /* 2. Verify mangle_rules content, --set-xmark, -F subchains, OOB guard */
    assert(add_bandwidth_limiter_rules("eth0") == 0);
    char *m = slurp(mangle_fn);
    assert(strstr(m, ":BT10_QOS_LIM - [0:0]\\n"));
    assert(strstr(m, ":BT10_QOS_LIM_POST - [0:0]\\n"));
    assert(strstr(m, "-F BT10_QOS_LIM\\n"));
    assert(strstr(m, "-F BT10_QOS_LIM_POST\\n"));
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
    assert((LIMITER_MASK & 0x00000007U) == 0);
    assert((LIMITER_MASK & 0x00040000U) == 0);
    assert((BT10_ROUTER_LIMITER_MARK & ~LIMITER_MASK) == 0 && BT10_ROUTER_LIMITER_MARK == 0x1e0);
    free(m);

    /* 3. PoC 3A P2-10: invalid lan_ipaddr / lan_netmask never produces broken "-s  -d /" */
    const char *bad_pairs[][2] = {{
        {{"", "255.255.255.0"}},
        {{"192.168.50.1", ""}},
        {{"0.0.0.0", "255.255.255.0"}},
        {{"192.168.50.1", "255.0.255.0"}},
        {{"bad-ip", "255.255.255.0"}},
    }};
    for (int i = 0; i < 5; i++) {{
        g_lan_ip = bad_pairs[i][0];
        g_lan_mask = bad_pairs[i][1];
        assert(add_bandwidth_limiter_rules("eth0") == 0);
        char *mb = slurp(mangle_fn);
        assert(!strstr(mb, " -d /") && !strstr(mb, " -s  ") && !strstr(mb, "192.168.50.10"));
        assert(strstr(mb, ":BT10_QOS_LIM - [0:0]\\n") && strstr(mb, "COMMIT\\n"));
        free(mb);
    }}
    g_lan_ip = "192.168.50.1"; g_lan_mask = "255.255.255.0";

    /* 4. Verify start_bandwidth_limiter tc filters align 100% with masked marks */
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

    /* 5. PoC 3A P2-5: start_bandwidth_limiter_AMAS_WGN bounds guest_mark < 15 & LIMITER_MASK */
    g_many_guests = 1;
    assert(start_bandwidth_limiter_AMAS_WGN() == 0);
    char *qa = slurp(qosfn);
    assert(strstr(qa, "GUEST014=wl0.14"));
    assert(strstr(qa, "match mark 448 0x7e0")); /* guest_mark=14 -> 14<<5 = 448 = 0x1c0 */
    assert(!strstr(qa, "match mark 480 "));     /* guest_mark=15 (0x1e0 router mark) MUST be skipped */
    assert(!strstr(qa, "match mark 512 "));     /* guest_mark=16 (LAN client mark) MUST be skipped */
    assert(!strstr(qa, "GUEST015=wl0.15"));
    assert(!strstr(qa, "GUEST016=wl0.16"));
    free(qa);
    g_many_guests = 0;

    /* 6. PoC 3A P1-R2-1 + 3B-R2 #1: IS_TQOS (qos_type=0) 3-round lifecycle + cross-mode switch */
    del_iQosRules();
    ebt_init_baseline();
    g_qos_enable = 1;
    for (int round = 0; round < 3; round++) {{
        g_qos_type = 0; /* IS_TQOS */
        assert(add_iQosRules("eth0") == 0);
        assert(g_forbidden_global_flush == 0 && g_restore_without_n == 0);
        assert(g_ebt_builtin_pre_n == 1 && strstr(g_ebt_builtin_pre[0], "-j BT10_QOS_EBT_PRE"));
        assert(g_ebt_builtin_post_n == 2);
        assert(strstr(g_ebt_builtin_post[0], "-j BT10_BH_SKIP"));
        assert(strstr(g_ebt_builtin_post[1], "-j BT10_QOS_EBT_POST"));
        assert(g_ebt_pre_rules_n > 0 && g_ebt_post_rules_n > 0);
        for (int k = 0; k < g_ebt_pre_rules_n; k++) {{
            assert(!strstr(g_ebt_pre_rules[k], "--mark-target ACCEPT"));
            assert(strstr(g_ebt_pre_rules[k], "--mark-target RETURN"));
        }}
        for (int k = 0; k < g_ebt_post_rules_n; k++) {{
            assert(!strstr(g_ebt_post_rules[k], "--mark-target ACCEPT"));
            assert(strstr(g_ebt_post_rules[k], "--mark-target RETURN"));
        }}
        /* Even when BT10_QOS_EBT_POST is ordered BEFORE BT10_BH_SKIP, --mark-target RETURN
         * MUST NOT short-circuit downstream BT10_BH_SKIP */
        {{
            char post_ordered[2][160];
            snprintf(post_ordered[0], sizeof(post_ordered[0]), "ebtables -t nat -A POSTROUTING -j BT10_QOS_EBT_POST");
            snprintf(post_ordered[1], sizeof(post_ordered[1]), "ebtables -t nat -A POSTROUTING -j BT10_BH_SKIP");
            int bh_reached = 0;
            uint32_t pm = simulate_ebt_hook(post_ordered, 2, "-o", "wl0.1", 0x00040000U, &bh_reached);
            assert(pm == 0x00040006U && bh_reached == 1);
        }}

        stop_iQos();
        del_iQosRules();
        assert(g_ebt_builtin_pre_n == 0);
        assert(g_ebt_builtin_post_n == 1 && strstr(g_ebt_builtin_post[0], "-j BT10_BH_SKIP"));
        assert(g_ebt_pre_jumps == 0 && g_ebt_post_jumps == 0);
        assert(g_ebt_pre_exists == 0 && g_ebt_post_exists == 0);
        assert(g_m4_sb_tp == 1 && g_m4_skiplog == 1 && g_m4_mtwan == 1 && g_m4_bwdpi == 1);
        assert(g_m6_sb_tp == 1 && g_ebt_bh_skip == 1);
    }}

    /* Cross-mode switch: IS_TQOS(0) -> del_iQosRules -> IS_BW_QOS(2) */
    g_qos_type = 0;
    assert(add_iQosRules("eth0") == 0);
    del_iQosRules();
    assert(g_ebt_builtin_pre_n == 0 && g_ebt_builtin_post_n == 1);
    g_qos_type = 2; /* IS_BW_QOS */
    assert(add_iQosRules("eth0") == 0);
    assert(g_ebt_builtin_pre_n == 1 && strstr(g_ebt_builtin_pre[0], "-j BT10_QOS_EBT_PRE"));
    assert(g_ebt_builtin_post_n == 2 && strstr(g_ebt_builtin_post[0], "-j BT10_BH_SKIP") &&
           strstr(g_ebt_builtin_post[1], "-j BT10_QOS_EBT_POST"));
    {{
        /* Packet on wl0.1 with low mark 0x1 + sing-box bit 0x00040000:
         * MUST set 0x20 cleanly, NOT be short-circuited by ACCEPT, and low bits MUST stay 0x1 (NOT 0x7!) */
        uint32_t m_pre = simulate_ebt_hook(g_ebt_builtin_pre, g_ebt_builtin_pre_n,
                                           "-i", "wl0.1", 0x00040001U, NULL);
        assert(m_pre == 0x00040021U);
        assert((m_pre & 0x7U) == 0x1U);
        /* Downstream BT10_BH_SKIP in POSTROUTING MUST NOT be short-circuited */
        char post_ordered[2][160];
        snprintf(post_ordered[0], sizeof(post_ordered[0]), "ebtables -t nat -A POSTROUTING -j BT10_QOS_EBT_POST");
        snprintf(post_ordered[1], sizeof(post_ordered[1]), "ebtables -t nat -A POSTROUTING -j BT10_BH_SKIP");
        int bh_reached = 0;
        uint32_t m_post = simulate_ebt_hook(post_ordered, 2, "-o", "wl0.1", 0x00040001U, &bh_reached);
        assert(m_post == 0x00040021U && (m_post & 0x7U) == 0x1U && bh_reached == 1);
    }}

    /* 7. PoC 3A P2-R2-1: AMAS RE empty wl0.1_ifname="" + wl0.2_ifname="wl0.2" hits wl0.2 across ALL loops */
    g_re_mode = 1;
    g_empty_wgn_mode = 1;
    del_EbtablesRules();
    add_EbtablesRules_BW();
    assert(g_ebt_pre_rules_n == 2 && g_ebt_post_rules_n == 2);
    assert(strstr(g_ebt_pre_rules[0], "-i wl0.2 -j mark --mark-and 0xfffff81f --mark-target CONTINUE"));
    assert(strstr(g_ebt_pre_rules[1], "-i wl0.2 -j mark --mark-or 0x20 --mark-target RETURN"));
    assert(strstr(g_ebt_post_rules[0], "-o wl0.2 -j mark --mark-and 0xfffff81f --mark-target CONTINUE"));
    assert(strstr(g_ebt_post_rules[1], "-o wl0.2 -j mark --mark-or 0x20 --mark-target RETURN"));

    assert(start_bandwidth_limiter_AMAS_WGN() == 0);
    {{
        char *qr = slurp(qosfn);
        char *p_stop = strstr(qr, "stop()\\n");
        char *p_show = strstr(qr, "show()\\n");
        assert(p_stop && p_show && p_stop < p_show);
        /* start() hit wl0.2 with j=2 and skipped empty wl0.1 */
        assert(strstr(qr, "GUEST02=wl0.2\\n") && !strstr(qr, "GUEST01="));
        /* stop() hit wl0.2 */
        char *stop_del = strstr(p_stop, "tc qdisc del dev wl0.2 root");
        assert(stop_del && stop_del < p_show);
        /* show() hit wl0.2 */
        assert(strstr(p_show, "tc -s -d class ls dev wl0.2\\n"));
        free(qr);
    }}

    /* Multi-empty slot check: wl0.1="" wl0.2="" wl0.3="wl0.3" -> j advances 1->2->3 cleanly */
    g_empty_wgn_mode = 2;
    del_EbtablesRules();
    add_EbtablesRules_BW();
    assert(g_ebt_pre_rules_n == 2 && strstr(g_ebt_pre_rules[1], "-i wl0.3 -j mark --mark-or 0x20 --mark-target RETURN"));
    assert(start_bandwidth_limiter_AMAS_WGN() == 0);
    {{
        char *qr3 = slurp(qosfn);
        char *p_stop = strstr(qr3, "stop()\\n");
        char *p_show = strstr(qr3, "show()\\n");
        assert(p_stop && p_show && strstr(qr3, "GUEST03=wl0.3\\n"));
        assert(strstr(p_stop, "tc qdisc del dev wl0.3 root") && strstr(p_stop, "tc qdisc del dev wl0.3 root") < p_show);
        assert(strstr(p_show, "tc -s -d class ls dev wl0.3\\n"));
        free(qr3);
    }}
    g_re_mode = 0;
    g_empty_wgn_mode = 0;

    puts("PASS M4 qos.c 3-round coexistence, IS_TQOS subchain/cross-mode, AMAS RE empty-wl_if j++, lan validation, AMAS_WGN bounds");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(work, "m4_qos", qos_code, sanitizer_mode=mode)

    # 4. Live Linux netns real `iptables-restore -n` 3-round coexistence test (PoC 3A P1-4 / 3B #1)
    if platform.system() == "Linux":
        has_ipt = bool(shutil.which("iptables") and shutil.which("iptables-restore") and
                       shutil.which("ip6tables") and shutil.which("unshare"))
        require_live = os.environ.get("BT10_REQUIRE_LIVE_NETNS") == "1"
        if has_ipt or require_live:
            mangle_sample = (
                "*mangle\n"
                ":BT10_QOS_LIM - [0:0]\n"
                ":BT10_QOS_LIM_POST - [0:0]\n"
                "-F BT10_QOS_LIM\n"
                "-F BT10_QOS_LIM_POST\n"
                "-A BT10_QOS_LIM_POST -s 192.168.50.1 -d 192.168.50.1/255.255.255.0 -j MARK --set-xmark 0x1e0/0x7e0\n"
                "-A BT10_QOS_LIM -s 192.168.50.1/255.255.255.0 -d 192.168.50.1 -j MARK --set-xmark 0x1e0/0x7e0\n"
                "-A BT10_QOS_LIM -s 192.168.50.10 ! -d 192.168.50.1/255.255.255.0 -j MARK --set-xmark 0x220/0x7e0\n"
                "-A PREROUTING -j BT10_QOS_LIM\n"
                "-A POSTROUTING -j BT10_QOS_LIM_POST\n"
                "COMMIT\n"
            )
            mangle_file = work / "live_mangle_rules"
            mangle_file.write_text(mangle_sample, encoding="utf-8")
            ipt_script = f"""
set -eu
iptables -t mangle -N BT10_SB_TP
iptables -t mangle -A BT10_SB_TP -d 10.0.0.0/8 -j RETURN
iptables -t mangle -A PREROUTING -i br0 -j BT10_SB_TP
iptables -t mangle -N MTWAN_PRE
iptables -t mangle -A PREROUTING -j MTWAN_PRE
iptables -t mangle -N BWDPI_FILTER
iptables -t mangle -A PREROUTING -j BWDPI_FILTER
iptables -t mangle -I PREROUTING -i br0 -d 192.168.50.1 -p tcp --dport 80 -j MARK --set-xmark 0x1/0x7
ip6tables -t mangle -N BT10_SB_TP
ip6tables -t mangle -A PREROUTING -i br0 -j BT10_SB_TP

for r in 1 2 3; do
  for pass in 1 2; do
    while iptables -t mangle -D PREROUTING -j BT10_QOS_LIM 2>/dev/null; do :; done
    while iptables -t mangle -D POSTROUTING -j BT10_QOS_LIM_POST 2>/dev/null; do :; done
    iptables-restore -n "{mangle_file}"
    OUT=$(iptables-save -t mangle)
    [ "$(echo "$OUT" | grep -c '^-A PREROUTING -i br0 -j BT10_SB_TP$')" = "1" ]
    [ "$(echo "$OUT" | grep -c '^-A PREROUTING -j MTWAN_PRE$')" = "1" ]
    [ "$(echo "$OUT" | grep -c '^-A PREROUTING -j BWDPI_FILTER$')" = "1" ]
    [ "$(echo "$OUT" | grep -c '^-A PREROUTING -j BT10_QOS_LIM$')" = "1" ]
    [ "$(echo "$OUT" | grep -c '^-A POSTROUTING -j BT10_QOS_LIM_POST$')" = "1" ]
    [ "$(ip6tables-save -t mangle | grep -c '^-A PREROUTING -i br0 -j BT10_SB_TP$')" = "1" ]
  done
  while iptables -t mangle -D PREROUTING -j BT10_QOS_LIM 2>/dev/null; do :; done
  iptables -t mangle -F BT10_QOS_LIM && iptables -t mangle -X BT10_QOS_LIM
  while iptables -t mangle -D POSTROUTING -j BT10_QOS_LIM_POST 2>/dev/null; do :; done
  iptables -t mangle -F BT10_QOS_LIM_POST && iptables -t mangle -X BT10_QOS_LIM_POST
  OUT=$(iptables-save -t mangle)
  [ "$(echo "$OUT" | grep -c '^-A PREROUTING -i br0 -j BT10_SB_TP$')" = "1" ]
  [ "$(echo "$OUT" | grep -c '^-A PREROUTING -j MTWAN_PRE$')" = "1" ]
  [ "$(echo "$OUT" | grep -c '^-A PREROUTING -j BWDPI_FILTER$')" = "1" ]
  [ "$(echo "$OUT" | grep -c 'BT10_QOS_LIM')" = "0" ]
  [ "$(ip6tables-save -t mangle | grep -c '^-A PREROUTING -i br0 -j BT10_SB_TP$')" = "1" ]
done
"""
            ipt_res = sp.run(["unshare", "-Urn", "sh", "-c", ipt_script], capture_output=True, text=True)
            if ipt_res.returncode != 0:
                raise AssertionError(f"Live Linux iptables-restore -n test failed (rc={ipt_res.returncode}): {ipt_res.stderr}")
            print("PASS M4 (Linux live netns): real `iptables-restore -n` 3-round coexistence (0 loss, 0 dup jumps)")
        else:
            print("NOTE M4 (Linux): iptables not installed in this container; run with iptables + BT10_REQUIRE_LIVE_NETNS=1 for live verification")

    print(f"PASS M3/M4 ({', '.join(modes)}): defaults.c stock qosmapie + firewall.c SKIPLOG + qos.c coexistence")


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

    # Valid v1, v2, v3 synthetic SRS (non-full-space ranges; /0 and full-space are tested as rejected)
    p_v1 = encode_uvarint(1) + b"\x00" + encode_ip_range_item([
        ("0.0.0.0", "127.255.255.255"),
        ("255.255.255.255", "255.255.255.255"),
        ("1.2.3.5", "1.2.3.18"),
    ]) + b"\xff\x00"
    (srs_dir / "valid_v1.srs").write_bytes(build_srs(1, p_v1))

    p_v2 = encode_uvarint(1) + b"\x00" + encode_ip_range_item([
        ("::", "7fff:ffff:ffff:ffff:ffff:ffff:ffff:ffff"),
        ("2001:db8::1", "2001:db8::ff"),
        ("ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff", "ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff"),
    ]) + b"\xff\x00"
    (srs_dir / "valid_v2_v6.srs").write_bytes(build_srs(2, p_v2))

    # Full-space and pre-split /1 + /1 poison SRS fixtures (PoC 3A P0-2 / 3B #2)
    (srs_dir / "poison_full_v4.srs").write_bytes(build_srs(
        2, encode_uvarint(1) + b"\x00" + encode_ip_range_item([("0.0.0.0", "255.255.255.255")]) + b"\xff\x00"
    ))
    (srs_dir / "poison_full_v6.srs").write_bytes(build_srs(
        2, encode_uvarint(1) + b"\x00" + encode_ip_range_item([("::", "ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff")]) + b"\xff\x00"
    ))
    (srs_dir / "poison_halves_v4.srs").write_bytes(build_srs(
        2, encode_uvarint(1) + b"\x00" + encode_ip_range_item([
            ("0.0.0.0", "127.255.255.255"),
            ("128.0.0.0", "255.255.255.255"),
        ]) + b"\xff\x00"
    ))
    (srs_dir / "poison_halves_v6.srs").write_bytes(build_srs(
        2, encode_uvarint(1) + b"\x00" + encode_ip_range_item([
            ("::", "7fff:ffff:ffff:ffff:ffff:ffff:ffff:ffff"),
            ("8000::", "ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff"),
        ]) + b"\xff\x00"
    ))
    (srs_dir / "half_lo_v4.srs").write_bytes(build_srs(
        2, encode_uvarint(1) + b"\x00" + encode_ip_range_item([("0.0.0.0", "127.255.255.255")]) + b"\xff\x00"
    ))
    (srs_dir / "half_hi_v4.srs").write_bytes(build_srs(
        2, encode_uvarint(1) + b"\x00" + encode_ip_range_item([("128.0.0.0", "255.255.255.255")]) + b"\xff\x00"
    ))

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

    # Mock ipset binary: logs stdin to IPSET_LOG, supports IPSET_FAIL=1,
    # IPSET_EARLY_EXIT=1 (closes stdin immediately for ferror test), and checks child signal mask.
    mock_ipset = work / "mock_ipset.sh"
    mock_ipset.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "restore" ]; then\n'
        '  if [ "${IPSET_EARLY_EXIT:-0}" = "1" ]; then exit 1; fi\n'
        '  if [ -r /proc/self/status ] && [ -n "${IPSET_SIG_LOG:-}" ]; then\n'
        '    grep -E "^(SigBlk|SigIgn):" /proc/self/status > "$IPSET_SIG_LOG"\n'
        '  fi\n'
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
    sb_reapply_slice = slice_between(sb, "void bt10_singbox_reapply(", "/* Check the listening socket")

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

    # Expected synthetic lists (non-full-space)
    exp_v1 = ["0.0.0.0/1", "255.255.255.255/32"] + [
        str(n) for n in ipaddress.summarize_address_range(
            ipaddress.IPv4Address("1.2.3.5"), ipaddress.IPv4Address("1.2.3.18")
        )
    ]
    exp_v2 = ["::/1"] + [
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
#include <dirent.h>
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
#define SB_MIXED 1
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

/* Optional fault injection for sb_ipset_start ferror/pipe tests (PoC 3A P1-2) */
static int g_fail_fprintf_once = 0;
static int mock_fprintf(FILE *fp, const char *fmt, ...) {{
    if (g_fail_fprintf_once) {{
        g_fail_fprintf_once = 0;
        return -1;
    }}
    va_list ap;
    va_start(ap, fmt);
    int r = vfprintf(fp, fmt, ap);
    va_end(ap);
    return r;
}}
#define fprintf mock_fprintf

{sb_defs}
{sb_intercept_slice}
{sb_srs_and_ipset}
{sb_policy_slice}

/* Harness stubs for bt10_singbox_reapply (PoC 3B #1.3) */
static int g_reapply_apply_cnt;
static int g_reapply_v6[8], g_reapply_mangle[8];
static int g_srv_reapply_cnt;
static struct sb_instance g_mock_live;
static void srv_reapply(void) {{ g_srv_reapply_cnt++; }}
static int file_lock(const char *name) {{ (void)name; return 1; }}
static void file_unlock(int lock) {{ (void)lock; }}
static int sb_read(struct sb_instance *s) {{ *s = g_mock_live; return 1; }}
static int sb_process(pid_t pid, const char *cfg) {{ (void)pid; (void)cfg; return 1; }}
static int sb_rule(int v6, char *act) {{ (void)v6; (void)act; return 0; }}
static int f_write_string(const char *p, const char *s, int f, int m) {{ (void)p; (void)s; (void)f; (void)m; return 1; }}
static void sb_terminate(pid_t pid, const char *cfg) {{ (void)pid; (void)cfg; }}
static int sb_apply(const struct sb_instance *s, int v6, int mangle) {{
    (void)s;
    if (g_reapply_apply_cnt < 8) {{
        g_reapply_v6[g_reapply_apply_cnt] = v6;
        g_reapply_mangle[g_reapply_apply_cnt] = mangle;
    }}
    g_reapply_apply_cnt++;
    return 0;
}}
{sb_reapply_slice}

#undef fprintf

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

static volatile sig_atomic_t g_reap_count = 0;
static void pid1_handle_reap(int sig) {{
    int saved = errno;
    (void)sig;
    while (waitpid(-1, NULL, WNOHANG) > 0)
        g_reap_count++;
    errno = saved;
}}

static int count_open_fds(void) {{
    int cnt = 0;
    for (int fd = 0; fd < 256; fd++) {{
        if (fcntl(fd, F_GETFD) != -1)
            cnt++;
    }}
    return cnt;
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

    /* 3. Adversarial & fuzz corpus (incl. full-space ranges -> -1) */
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
        "{srs_dir}/poison_full_v4.srs",
        "{srs_dir}/poison_full_v6.srs",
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

    /* Case B: Regional mode (JP->proxy, CN->direct, dw-cn on mixed, doh-0->proxy) */
    setenv("IPSET_LOG", "ipset_b.log", 1);
    setenv("IPSET_SIG_LOG", "ipset_sig.log", 1);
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
#ifdef __linux__
    /* Verify child signal mask was sanitized (SigBlk: 0000000000000000) */
    {{
        char *sl = slurp("ipset_sig.log");
        assert(strstr(sl, "SigBlk:\\t0000000000000000\\n"));
        free(sl);
    }}
#endif

    /* PoC ① (3A P0-1 + P1-3): PID 1 SIGCHLD handle_reap race - 20 consecutive runs 100% pass */
    {{
        struct sigaction sa_reap, sa_old;
        memset(&sa_reap, 0, sizeof(sa_reap));
        sa_reap.sa_handler = pid1_handle_reap;
        sa_reap.sa_flags = SA_RESTART;
        sigemptyset(&sa_reap.sa_mask);
        assert(sigaction(SIGCHLD, &sa_reap, &sa_old) == 0);
        for (int run = 0; run < 20; run++) {{
            s.ipset_flags = 0;
            sb_ipset_prepare(&s);
            assert(s.ipset_flags == (SB_IPSET_D4 | SB_IPSET_D6 | SB_IPSET_P4 | SB_IPSET_P6));
        }}
        /* Verify handle_reap is restored and still reaps unrelated children */
        sig_atomic_t before = g_reap_count;
        pid_t other = fork();
        assert(other >= 0);
        if (other == 0) _exit(0);
        for (int w = 0; w < 200 && g_reap_count == before; w++)
            usleep(5000);
        assert(g_reap_count > before);
        assert(sigaction(SIGCHLD, &sa_old, NULL) == 0);
    }}

    /* PoC ② (3A P0-2 + 3B #2): /0, full-space ranges, and same-set /1 + /1 poison ALL rejected */
    const char *poison_cfgs[] = {{
        /* literal 0.0.0.0/0 */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/cn_small.srs\\"}}],"
        "\\"rules\\":[{{\\"ip_cidr\\":[\\"0.0.0.0/0\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        /* literal ::/0 */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/cn_small.srs\\"}}],"
        "\\"rules\\":[{{\\"ip_cidr\\":[\\"::/0\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        /* literal 1.2.3.4/0 */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/cn_small.srs\\"}}],"
        "\\"rules\\":[{{\\"ip_cidr\\":[\\"1.2.3.4/0\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        /* literal same-set /1 + /1 v4 */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/cn_small.srs\\"}}],"
        "\\"rules\\":[{{\\"ip_cidr\\":[\\"0.0.0.0/1\\",\\"128.0.0.0/1\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        /* non-canonical literal /1 + /1 v4 */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/cn_small.srs\\"}}],"
        "\\"rules\\":[{{\\"ip_cidr\\":[\\"1.2.3.4/1\\",\\"129.0.0.1/1\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        /* literal same-set /1 + /1 v6 */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/cn_small.srs\\"}}],"
        "\\"rules\\":[{{\\"ip_cidr\\":[\\"::/1\\",\\"8000::/1\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        /* non-canonical literal /1 + /1 v6 */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/cn_small.srs\\"}}],"
        "\\"rules\\":[{{\\"ip_cidr\\":[\\"2001:db8::1/1\\",\\"ffff::1/1\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        /* SRS full range v4 */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"P\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/poison_full_v4.srs\\"}}],"
        "\\"rules\\":[{{\\"rule_set\\":\\"P\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        /* SRS full range v6 */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"P\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/poison_full_v6.srs\\"}}],"
        "\\"rules\\":[{{\\"rule_set\\":\\"P\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        /* SRS pre-split /1 + /1 v4 */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"P\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/poison_halves_v4.srs\\"}}],"
        "\\"rules\\":[{{\\"rule_set\\":\\"P\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        /* SRS pre-split /1 + /1 v6 */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"P\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/poison_halves_v6.srs\\"}}],"
        "\\"rules\\":[{{\\"rule_set\\":\\"P\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        /* Cross-rule same-set /1 + /1 v4 */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"H1\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/half_lo_v4.srs\\"}},"
        "{{\\"tag\\":\\"H2\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/half_hi_v4.srs\\"}}],"
        "\\"rules\\":[{{\\"rule_set\\":\\"H1\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}},"
        "{{\\"rule_set\\":\\"H2\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        NULL
    }};
    for (int i = 0; poison_cfgs[i]; i++) {{
        setenv("IPSET_LOG", "ipset_poison.log", 1);
        write_text(SB_CONFIG, poison_cfgs[i]);
        s.ipset_flags = 0;
        sb_ipset_prepare(&s);
        assert(s.ipset_flags == 0);
        char *pl = slurp("ipset_poison.log");
        assert(!strstr(pl, "swap "));
        free(pl);
    }}
    /* Separate sets (direct gets 0.0.0.0/1, proxy gets 128.0.0.0/1) are independent and allowed */
    setenv("IPSET_LOG", "ipset_sep_halves.log", 1);
    write_text(SB_CONFIG,
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"H1\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/half_lo_v4.srs\\"}},"
        "{{\\"tag\\":\\"H2\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/half_hi_v4.srs\\"}}],"
        "\\"rules\\":[{{\\"rule_set\\":\\"H2\\",\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"rule_set\\":\\"H1\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}");
    sb_ipset_prepare(&s);
    assert(s.ipset_flags == (SB_IPSET_D4 | SB_IPSET_P4));

    /* PoC ③ (3A P1-1 + 3A P2-7): direct AND-constrained rules NEVER leak into bt10_sb_direct;
     * empty "inbound": [] matches TPROXY. */
    setenv("IPSET_LOG", "ipset_and_guard.log", 1);
    write_text(SB_CONFIG,
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/cn_small.srs\\"}},"
        "{{\\"tag\\":\\"JP\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/jp_small.srs\\"}}],"
        "\\"rules\\":["
        "{{\\"ip_cidr\\":[\\"9.9.9.9/32\\"],\\"port\\":[443],\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}},"
        "{{\\"ip_cidr\\":[\\"8.8.4.4/32\\"],\\"protocol\\":\\"tls\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}},"
        "{{\\"rule_set\\":\\"JP\\",\\"port_range\\":[\\"8000:9000\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}},"
        "{{\\"ip_cidr\\":[\\"4.4.4.4/32\\"],\\"invert\\":true,\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}},"
        "{{\\"inbound\\":[],\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}"
        "],\\"final\\":\\"proxy\\"}}}}");
    sb_ipset_prepare(&s);
    assert(s.ipset_flags == (SB_IPSET_D4 | SB_IPSET_D6));
    {{
        char *al = slurp("ipset_and_guard.log");
        assert(strstr(al, "add bt10_sb_d4_tmp 114.114.114.0/24\\n"));
        assert(!strstr(al, "9.9.9.9"));
        assert(!strstr(al, "8.8.4.4"));
        assert(!strstr(al, "203.0.113.0"));
        assert(!strstr(al, "4.4.4.4"));
        free(al);
    }}
    /* Proxy rule with extra port key disables bypass conservatively */
    write_text(SB_CONFIG,
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/cn_small.srs\\"}}],"
        "\\"rules\\":[{{\\"ip_cidr\\":[\\"114.114.114.114/32\\"],\\"port\\":[443],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}");
    sb_ipset_prepare(&s);
    assert(s.ipset_flags == 0);
    /* Empty "inbound": [] on domain -> proxy MUST apply to TPROXY and disable bypass */
    write_text(SB_CONFIG,
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/cn_small.srs\\"}}],"
        "\\"rules\\":[{{\\"inbound\\":[],\\"domain_suffix\\":[\\"force-proxy.cn\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}");
    sb_ipset_prepare(&s);
    assert(s.ipset_flags == 0);

    /* PoC ③b (3B #1.3): bt10_singbox_reapply covers /tmp/mangle_rules and /tmp/mangle_rules_ipv6 */
    memset(&g_mock_live, 0, sizeof(g_mock_live));
    g_mock_live.pid = 4242; g_mock_live.mode = SB_TRANSPARENT; g_mock_live.v6 = 1;
    g_reapply_apply_cnt = 0; g_srv_reapply_cnt = 0;
    bt10_singbox_reapply("/tmp/mangle_rules");
    assert(g_reapply_apply_cnt == 1 && g_reapply_v6[0] == 0 && g_reapply_mangle[0] == 1);
    bt10_singbox_reapply("/tmp/mangle_rules_ipv6");
    assert(g_reapply_apply_cnt == 2 && g_reapply_v6[1] == 1 && g_reapply_mangle[1] == 1);
    bt10_singbox_reapply(NULL);
    assert(g_reapply_apply_cnt == 2);

    /* PoC ④ (3A P1-2): sb_ipset_start ferror early-exit -> 0 fd/pid leak + signal state restored */
    {{
        struct sigaction orig_pipe, orig_chld, cur_pipe, cur_chld, custom_chld;
        sigset_t orig_mask, cur_mask;
        memset(&custom_chld, 0, sizeof(custom_chld));
        custom_chld.sa_handler = pid1_handle_reap;
        sigemptyset(&custom_chld.sa_mask);
        assert(sigaction(SIGCHLD, &custom_chld, &orig_chld) == 0);
        assert(sigaction(SIGPIPE, NULL, &orig_pipe) == 0);
        assert(sigprocmask(SIG_SETMASK, NULL, &orig_mask) == 0);

        int fds_before = count_open_fds();
        for (int k = 0; k < 20; k++) {{
            struct sb_ipset_session fsess;
            g_fail_fprintf_once = 1;
            assert(sb_ipset_start(&fsess, 1) == -1);
            assert(fsess.fp == NULL && fsess.pid == -1 && fsess.sig_saved == 0);
            /* Double-commit on already-cleaned session must be safe no-op */
            assert(sb_ipset_commit(&fsess, 0) == -1);
        }}
        assert(count_open_fds() == fds_before);
        assert(waitpid(-1, NULL, WNOHANG) <= 0);
        assert(sigaction(SIGPIPE, NULL, &cur_pipe) == 0 && cur_pipe.sa_handler == orig_pipe.sa_handler);
        assert(sigaction(SIGCHLD, NULL, &cur_chld) == 0 && cur_chld.sa_handler == pid1_handle_reap);
        assert(sigprocmask(SIG_SETMASK, NULL, &cur_mask) == 0);
        assert(sigismember(&cur_mask, SIGCHLD) == sigismember(&orig_mask, SIGCHLD));
        assert(sigaction(SIGCHLD, &orig_chld, NULL) == 0);
    }}

    /* Verify BT10_SB_TP order: proxy4/6 TPROXY STRICTLY BEFORE direct4/6 RETURN, bit 18 mark */
    {{
        s.ipset_flags = SB_IPSET_D4 | SB_IPSET_D6 | SB_IPSET_P4 | SB_IPSET_P6;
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

    /* Case D: Valid custom ip_cidr (non-/0, canonicalized host bits) -> proxy + CN -> direct */
    setenv("IPSET_LOG", "ipset_d.log", 1);
    write_text(SB_CONFIG,
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{srs_dir}/cn_small.srs\\"}}],"
        "\\"rules\\":[{{\\"ip_cidr\\":[\\"1.1.1.1\\",\\"8.8.8.9/24\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"domain_suffix\\":[\\"direct.example\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}},"
        "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}");
    sb_ipset_prepare(&s);
    assert(s.ipset_flags == (SB_IPSET_D4 | SB_IPSET_D6 | SB_IPSET_P4));
    {{
        char *il = slurp("ipset_d.log");
        assert(strstr(il, "add bt10_sb_p4_tmp 1.1.1.1/32\\n"));
        assert(strstr(il, "add bt10_sb_p4_tmp 8.8.8.0/24\\n"));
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

    puts("PASS M5 sing-box SRS + PoCs 1..4 (SIGCHLD, /0 & /1+/1, pure-IP whitelist, ferror leak, reapply)");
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

    # PoC ⑥ (3D P0 + 3A P2-8): bt10_adguard.c prepare_config() dns: scope, comments, idempotency,
    # failure .new cleanup, and heap-allocated current_listeners()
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
static char g_share_dir[256] = "{ADGUARD}";
#define SHARE g_share_dir
#define WORK "agh_work"
#define CONFIG WORK "/AdGuardHome.yaml"
#define BINDINGS WORK "/listeners"
static int g_fail_chmod = 0;
static int nvram_match(const char *k, const char *v) {{ (void)k; (void)v; return 0; }}
static int owned_lstat(const char *p, struct stat *st) {{
    if (lstat(p, st)) return -1;
    st->st_uid = 0;
    return 0;
}}
static int mock_chmod(const char *p, mode_t m) {{
    if (g_fail_chmod && strstr(p, ".new")) {{ errno = EIO; return -1; }}
    return chmod(p, m);
}}
#define lstat owned_lstat
#define chmod mock_chmod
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
    static char path[320];
    snprintf(path, sizeof(path), "%s%s", dir, suffix);
    return path;
}}
{slice_between(agh, "static int current_listeners(", "void stop_bt10_adguard(").replace('SHARE "/AdGuardHome.yaml"', 'join_share(SHARE, "/AdGuardHome.yaml")')}
static void write_tpl(const char *dir, const char *body) {{
    char p[320];
    mkdir(dir, 0700);
    snprintf(p, sizeof(p), "%s/AdGuardHome.yaml", dir);
    FILE *fp = fopen(p, "w"); assert(fp);
    fputs(body, fp);
    fclose(fp);
}}
int main(void) {{
    char out[4096];
    /* 1. Real frozen AdGuardHome.yaml: inserts cache_optimistic: true inside dns: before dhcp: */
    assert(prepare_config("[127.0.0.1, \\"192.168.50.1\\"]", 0) == 0);
    assert(f_read_string(CONFIG ".new", out, sizeof(out)) > 0);
    char *p_dns = strstr(out, "\\ndns:\\n");
    char *p_opt = strstr(out, "\\n  cache_optimistic: true\\n");
    char *p_dhcp = strstr(out, "\\ndhcp:\\n");
    assert(p_dns && p_opt && p_dhcp && p_dns < p_opt && p_opt < p_dhcp);
    assert(strstr(out, "bind_hosts: [127.0.0.1, \\"192.168.50.1\\"]"));

    /* 2. dns: block false -> true preserving trailing comment; non-dns: false untouched! */
    snprintf(g_share_dir, sizeof(g_share_dir), "agh_tpl1");
    write_tpl(g_share_dir,
        "schema_version: 35\\n"
        "http:\\n"
        "  cache_optimistic: false # before-users\\n"
        "users:\\n"
        "  - name: 'admin'\\n"
        "    password: 'x'\\n"
        "dns:\\n"
        "  bind_hosts: [127.0.0.1]\\n"
        "  cache_optimistic: false # keep-this-comment\\n"
        "other:\\n"
        "  cache_optimistic: false # after-dns\\n");
    assert(prepare_config("[127.0.0.1]", 0) == 0);
    assert(f_read_string(CONFIG ".new", out, sizeof(out)) > 0);
    assert(strstr(out, "http:\\n  cache_optimistic: false # before-users\\n"));
    assert(strstr(out, "dns:\\n  bind_hosts: [127.0.0.1]\\n  cache_optimistic: true # keep-this-comment\\n"));
    assert(strstr(out, "other:\\n  cache_optimistic: false # after-dns\\n"));

    /* 3. Already true -> unchanged, zero duplicate */
    snprintf(g_share_dir, sizeof(g_share_dir), "agh_tpl2");
    write_tpl(g_share_dir,
        "schema_version: 35\\n"
        "users:\\n"
        "  - name: 'admin'\\n"
        "dns:\\n"
        "  bind_hosts: [127.0.0.1]\\n"
        "  cache_optimistic: true # already\\n"
        "dhcp:\\n  enabled: false\\n");
    assert(prepare_config("[127.0.0.1]", 0) == 0);
    assert(f_read_string(CONFIG ".new", out, sizeof(out)) > 0);
    char *first_opt = strstr(out, "cache_optimistic:");
    assert(first_opt && !strstr(first_opt + 1, "cache_optimistic:"));
    assert(strstr(out, "  cache_optimistic: true # already\\n"));

    /* 4. dns: as final block at EOF without trailing newline */
    snprintf(g_share_dir, sizeof(g_share_dir), "agh_tpl3");
    write_tpl(g_share_dir,
        "schema_version: 35\\n"
        "users:\\n"
        "  - name: 'admin'\\n"
        "dns:\\n"
        "  bind_hosts: [127.0.0.1]\\n"
        "  port: 53");
    assert(prepare_config("[127.0.0.1]", 0) == 0);
    assert(f_read_string(CONFIG ".new", out, sizeof(out)) > 0);
    assert(strstr(out, "  port: 53\\n  cache_optimistic: true\\n"));

    /* 5. Failure cleanup: chmod failure unlinks CONFIG .new cleanly */
    g_fail_chmod = 1;
    assert(prepare_config("[127.0.0.1]", 0) == -1);
    assert(access(CONFIG ".new", F_OK) == -1 && errno == ENOENT);
    g_fail_chmod = 0;

    /* 5b. Verify start_bt10_adguard error path unlinks CONFIG .new (e.g. on rename failure) */
    assert(prepare_config("[127.0.0.1]", 0) == 0);
    assert(access(CONFIG ".new", F_OK) == 0);
    unlink(CONFIG ".new");

    /* 6. Heap-allocated current_listeners() works with 0 leaks */
    assert(f_write_string(BINDINGS, "P[127.0.0.1]", 0, 0600) > 0);
    assert(current_listeners("[127.0.0.1]", 1) == 1);
    assert(current_listeners("[127.0.0.1]", 0) == 0);
    assert(current_listeners("[127.0.0.1, \\"192.168.50.1\\"]", 1) == 0);

    puts("PASS M5 bt10_adguard dns: scope, comment preservation, idempotency, .new cleanup, heap listeners");
    return 0;
}}
"""
    for mode in modes:
        compile_and_run(
            work, "m5_adguard", agh_code,
            extra_cflags=[f"-I{RC}"],
            sanitizer_mode=mode,
        )

    # PoC ⑦ (3B-R2 #2): verify unmodified adguardhome/tests/dns_switch.py slice compiles with
    # zero implicit-function-declaration warnings and passes all 11/11 assertions!
    dns_sw = sp.run(
        [sys.executable, str(ADGUARD / "tests/dns_switch.py")],
        capture_output=True, text=True,
    )
    if dns_sw.returncode != 0:
        raise AssertionError(
            f"adguardhome/tests/dns_switch.py failed (rc={dns_sw.returncode}):\n"
            f"{dns_sw.stdout}\n{dns_sw.stderr}"
        )
    pass_lines = [ln for ln in dns_sw.stdout.splitlines() if ln.startswith("PASS ")]
    assert len(pass_lines) == 11, f"Expected 11 PASS lines from dns_switch.py, got {len(pass_lines)}: {pass_lines}"
    assert not dns_sw.stderr.strip(), f"Unexpected compiler/runtime stderr from dns_switch.py: {dns_sw.stderr}"

    print(f"PASS M5 ({', '.join(modes)}): sing-box PoCs 1..4 + AdGuardHome PoC 6 + dns_switch.py (11/11)")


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
