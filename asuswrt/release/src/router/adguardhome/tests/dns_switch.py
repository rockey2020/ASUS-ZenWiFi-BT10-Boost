#!/usr/bin/env python3
"""Exercise the production AGH start/stop and watchdog code with a fake PID 1."""
from pathlib import Path
import subprocess as sp
import tempfile

PACKAGE = Path(__file__).resolve().parents[1]
RC = PACKAGE.parent / "rc"


def fixture():
    source = (RC / "bt10_adguard.c").read_text()
    code = r"""
#include <assert.h>
#include <errno.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#include "bt10_doh.h"
#define AGH_CREDENTIAL_DIR "profile"
#include "../adguardhome/credentials.h"
#define SHARE "share"
#define WORK "run"
#define CONFIG WORK "/AdGuardHome.yaml"
#define BINDINGS WORK "/listeners"
#define SYNC_FILE WORK "/clock-ready"
#define bt10_adguard_enabled() 1
#define sb_dns_mode() mode
#define bt10_singbox_dns_ready() ready
#define pids(name) agh_running
#define killall_tk(name) (agh_running = 0)
#define f_exists(path) rebooting
#define syslog(...) ((void)0)
static int mode, ready, agh_running, pending, starts, rebooting, flip, bad_template, launch_error;
static int ntp_ready, sync_writes;
static int launch_mode; /* 0: immediate alive, 1: early exit, 2: hang timeout */
static int waitpid_calls, kill_terms, kill_kills;
static pid_t last_child_pid;
static const char *rc_service_val = "";
static int nvram_match(const char *key, const char *value) {
    assert(!strcmp(key, "ntp_ready") && !strcmp(value, "1"));
    return ntp_ready;
}
static const char *nvram_safe_get(const char *key) {
    if (!strcmp(key, "lan_ipaddr")) return "192.168.50.1";
    if (!strcmp(key, "lan_netmask")) return "255.255.255.0";
    if (!strcmp(key, "rc_service")) return rc_service_val;
    return "";
}
static pid_t mock_waitpid(pid_t pid, int *status, int options) {
    (void)status;
    ++waitpid_calls;
    assert(pid > 0 && pid == last_child_pid);
    if (launch_mode == 1) return pid;
    if (launch_mode == 2) {
        if (kill_kills > 0) return pid;
        if (options & WNOHANG) return 0;
        return pid;
    }
    return 0;
}
static int mock_kill(pid_t pid, int sig) {
    assert(pid > 0 && pid == last_child_pid);
    if (sig == SIGTERM) ++kill_terms;
    else if (sig == SIGKILL) ++kill_kills;
    return 0;
}
static int mock_usleep(useconds_t usec) { (void)usec; return 0; }
#define waitpid mock_waitpid
#define kill mock_kill
#define usleep mock_usleep
static const char *addresses = "[127.0.0.1, \"192.168.50.1\"]";
static int listeners(char *out, size_t size) {
    return snprintf(out, size, "%s", addresses) < (int)size ? 0 : -1;
}
static void notify_rc(const char *name) {
    assert(!strcmp(name, "start_adguardhome"));
    ++pending;
}
static int owned_directory(const char *path, struct stat *st) {
    if (lstat(path, st) || st->st_uid != getuid()) return -1;
    st->st_uid = 0;
    return 0;
}
#define lstat owned_directory
static int f_read_string(const char *file, char *out, size_t n) {
    FILE *fp = fopen(file, "r");
    if (!fp) return -1;
    int len = fread(out, 1, n - 1, fp);
    assert(!ferror(fp) && fclose(fp) == 0);
    out[len] = 0;
    if (!strcmp(file, SHARE "/AdGuardHome.yaml")) {
        if (flip) mode = !mode;
        if (bad_template) {
            char *p = strstr(out, "fallback_dns: []");
            assert(p);
            *p = 'x';
        }
    }
    return len;
}
static int f_write_string(const char *file, const char *s, int flags, int perms) {
    FILE *fp = fopen(file, "w");
    assert(fp && fputs(s, fp) >= 0 && !fclose(fp) && !chmod(file, perms));
    if (!strcmp(file, SYNC_FILE)) {
        assert(ntp_ready && perms == 0600 && !strcmp(s, "1"));
        ++sync_writes;
    }
    return strlen(s);
}
static int _eval(char **argv, char *path, int timeout, pid_t *pid) {
    char yaml[4096], state[4097];
    assert(!agh_running && (mode == 0 || (mode == 1 && ready)));
    if (ntp_ready) assert(!access(SYNC_FILE, F_OK));
    assert(!strcmp(argv[0], "/sbin/rc") && !strcmp(argv[1], "--bt10-adguard"));
    assert(f_read_string(BINDINGS, state, sizeof(state)) > 1);
    assert(state[0] == (mode ? 'P' : 'D') && !strcmp(state + 1, addresses));
    assert(f_read_string(CONFIG, yaml, sizeof(yaml)) > 0);
    assert(strstr(yaml, addresses) && strstr(yaml, "fallback_dns: []"));
    assert(strstr(yaml, "enable_dnssec: true") && strstr(yaml, "dhcp:\n  enabled: false"));
    if (mode) {
        assert(strstr(yaml, "upstream_dns: [\"sdns://"));
        assert(strstr(yaml, "bootstrap_dns: [\"127.0.0.1:17900\"]"));
        assert(!strstr(yaml, "/dns-query") && !strstr(yaml, "1.1.1.1"));
    } else {
        assert(!strstr(yaml, "sdns://") && strstr(yaml, "https://dns.google/dns-query"));
        assert(strstr(yaml, "bootstrap_dns: [\"1.1.1.1\""));
    }
    if (launch_error) return -1;
    ++starts;
    last_child_pid = 4000 + starts;
    if (pid) *pid = last_child_pid;
    if (launch_mode == 0) agh_running = 1;
    return 0;
}
"""
    code += source[source.index("static int current_listeners("):source.index("int bt10_adguard_exec(")]
    code += source[source.index("void start_bt10_adguard("):]
    return code + r"""
static void watchdog(int expected) {
    check_bt10_adguard();
    assert(pending == expected);
    if (pending) {
        pending = 0;
        start_bt10_adguard();
    }
}
static void expect_stopped(void) {
    assert(!agh_running && access(BINDINGS, F_OK) != 0);
}
int main(void) {
    watchdog(1);
    watchdog(0);
    start_bt10_adguard();
    assert(agh_running && starts == 1);
    assert(access(WORK "/data/filters", F_OK) == -1 && errno == ENOENT);
    puts("PASS disabled client starts direct AGH once, repeated checks are idle");
    assert(!sync_writes && access(SYNC_FILE, F_OK) == -1 && errno == ENOENT);
    ntp_ready = 1;
    watchdog(0);
    watchdog(0);
    assert(agh_running && starts == 1 && sync_writes == 1 && !access(SYNC_FILE, F_OK));
    puts("PASS first clock sync signaled once without restarting DNS");
    char yaml[4096], changed[] = "newUser\n" AGH_DEFAULT_HASH "\n";
    assert(!mkdir(WORK "/data", 0700));
    f_write_string(WORK "/data/sessions.db", "old session", 0, 0600);
    assert(!prepare_config(addresses, 0) && !access(WORK "/data/sessions.db", F_OK));
    assert(!mkdir(AGH_CREDENTIAL_DIR, 0700));
    f_write_string(AGH_CREDENTIAL_PATH, changed, 0, 0600);
    assert(!prepare_config(addresses, 0) && access(WORK "/data/sessions.db", F_OK) < 0);
    assert(f_read_string(CONFIG ".new", yaml, sizeof(yaml)) > 0 && strstr(yaml, "name: 'newUser'"));
    f_write_string(WORK "/data/sessions.db", "new session", 0, 0600);
    changed[sizeof(changed)-4] = 'A';
    f_write_string(AGH_CREDENTIAL_PATH, changed, 0, 0600);
    assert(!prepare_config(addresses, 0) && access(WORK "/data/sessions.db", F_OK) < 0);
    puts("PASS unchanged login keeps sessions, user or password rotation revokes them");

    mode = 1;
    watchdog(1);
    expect_stopped();
    watchdog(0);
    start_bt10_adguard();
    expect_stopped();
    puts("PASS pending proxy stops direct AGH and waits without fallback");
    ready = 1;
    watchdog(1);
    watchdog(0);
    start_bt10_adguard();
    assert(agh_running && starts == 2);
    addresses = "[127.0.0.1, \"192.168.51.1\"]";
    watchdog(1);
    watchdog(0);
    assert(agh_running && starts == 3);
    puts("PASS ready proxy starts stamped DoH once and preserves it across LAN changes");
    agh_running = 0;
    watchdog(1);
    assert(agh_running && starts == 4);
    ready = 0;
    watchdog(1);
    watchdog(0);
    expect_stopped();
    ready = 1;
    watchdog(1);
    assert(agh_running && starts == 5);
    puts("PASS AGH crash, proxy loss and recovery never start direct upstreams");
    mode = -1;
    watchdog(1);
    watchdog(0);
    start_bt10_adguard();
    expect_stopped();
    puts("PASS unreadable client state blocks both restart and direct fallback");
    mode = 1;
    bad_template = 1;
    watchdog(1);
    expect_stopped();
    bad_template = 0;
    launch_error = 1;
    watchdog(1);
    expect_stopped();
    launch_error = 0;
    watchdog(1);
    assert(agh_running && starts == 6);
    puts("PASS malformed template and failed launcher leave no active bindings");
    mode = 0;
    flip = 1;
    watchdog(1);
    expect_stopped();
    flip = 0;
    assert(mode == 1 && starts == 6);
    watchdog(1);
    assert(agh_running && starts == 7);
    puts("PASS enable during direct config preparation aborts the stale launch");
    mode = 0;
    watchdog(1);
    watchdog(0);
    assert(agh_running && starts == 8);
    mode = 1;
    watchdog(1);
    assert(agh_running && starts == 9);
    mode = 0;
    ready = 0;
    watchdog(1);
    assert(agh_running && starts == 10);
    puts("PASS explicit disable restores direct DNS regardless of lingering proxy sockets");
    assert(sync_writes == 1 && !unlink(SYNC_FILE));
    agh_running = 0;
    start_bt10_adguard();
    assert(agh_running && starts == 11 && sync_writes == 2);
    puts("PASS already synchronized clock signaled before launch");

    /* Bounded launcher wait: early child exit cleans BINDINGS & WAN_DNS_STAMP without SIGTERM */
    agh_running = 0;
    launch_mode = 1; waitpid_calls = kill_terms = kill_kills = 0;
    start_bt10_adguard();
    expect_stopped();
    assert(access(WAN_DNS_STAMP, F_OK) != 0);
    assert(waitpid_calls == 1 && kill_terms == 0 && kill_kills == 0);
    puts("PASS early launcher exit cleans bindings without signaling reaped PID");

    /* Bounded launcher wait: hung child receives SIGTERM -> SIGKILL + waitpid and cleans bindings */
    launch_mode = 2; waitpid_calls = kill_terms = kill_kills = 0;
    start_bt10_adguard();
    expect_stopped();
    assert(access(WAN_DNS_STAMP, F_OK) != 0);
    assert(kill_terms == 1 && kill_kills == 1 && waitpid_calls >= 102);
    launch_mode = 0;
    puts("PASS hung launcher terminates via SIGTERM->SIGKILL and cleans bindings");

    /* Watchdog rc_service race guard: singbox / sbcore / adguardhome suppress notification */
    agh_running = 0;
    rc_service_val = "restart_singbox"; watchdog(0);
    rc_service_val = "start_sbcore"; watchdog(0);
    rc_service_val = "start_adguardhome"; watchdog(0);
    rc_service_val = "restart_wireless"; watchdog(1);
    assert(agh_running);
    rc_service_val = "";
    puts("PASS watchdog backs off during singbox/sbcore/adguardhome rc_service");

    rebooting = 1;
    agh_running = 0;
    watchdog(0);
    return 0;
}
"""


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "share").symlink_to(PACKAGE, target_is_directory=True)
        sp.run(["cc", "-std=gnu11", "-Werror=implicit-function-declaration",
                "-I", RC, "-x", "c", "-", "-o", work / "switch"],
               input=fixture(), text=True, check=True)
        sp.run([work / "switch"], cwd=work, check=True)
