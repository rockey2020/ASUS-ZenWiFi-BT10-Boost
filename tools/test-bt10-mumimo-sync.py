#!/usr/bin/env python3
"""End-to-end TLS 1.3 External-PSK MU-MIMO sync + CAP state cache tests (Normal + ASan/UBSan/LSan)."""

import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
ROUTER = ROOT / "asuswrt/release/src/router"
SERVICES_C = ROUTER / "rc/services.c"
DIAG_C = ROUTER / "rc/bt10_diag.c"
LAN_C = ROUTER / "rc/lan.c"
WATCHDOG_C = ROUTER / "rc/watchdog.c"


def extract_check_mumimo_sync() -> str:
    txt = SERVICES_C.read_text(encoding="latin1")
    start = txt.index("void check_bt10_mumimo_sync(int force)")
    end = txt.index("\n/* The service owns only verified wireless egress queues", start)
    return txt[start:end]


def extract_sync_worker() -> str:
    txt = DIAG_C.read_text(encoding="latin1")
    start = txt.index("static void bt10_close_inherited_fds(void)")
    end = txt.index("\nint main(int argc,char **argv)", start)
    return txt[start:end]


def verify_callsites() -> None:
    svc = SERVICES_C.read_text(encoding="latin1")
    lan = LAN_C.read_text(encoding="latin1")
    wd = WATCHDOG_C.read_text(encoding="latin1")

    # 1) services.c: start_services() calls check_bt10_mumimo_sync(0) after start_acsd()
    ss_start = svc.index("start_services(void)\n{")
    ss_end = svc.index("\n}\n\nvoid\nstop_services", ss_start)
    ss_body = svc[ss_start:ss_end]
    assert "start_acsd();" in ss_body and "check_bt10_mumimo_sync(0);" in ss_body
    assert ss_body.index("start_acsd();") < ss_body.index("check_bt10_mumimo_sync(0);")

    # 2) lan.c: restart_wireless() calls check_bt10_mumimo_sync(1) after start_acsd()
    rw_start = lan.index("void restart_wireless(void)\n{")
    rw_end = lan.index("\n}\n", rw_start)
    rw_body = lan[rw_start:rw_end]
    assert "start_acsd();" in rw_body and "check_bt10_mumimo_sync(1);" in rw_body
    assert rw_body.index("start_acsd();") < rw_body.index("check_bt10_mumimo_sync(1);")

    # 3) watchdog.c calls check_bt10_mumimo_sync(0) next to check_bt10_diag()
    assert "check_bt10_diag();" in wd and "check_bt10_mumimo_sync(0);" in wd
    assert abs(wd.index("check_bt10_mumimo_sync(0);") - wd.index("check_bt10_diag();")) < 80


HARNESS_TEMPLATE = r"""
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <arpa/inet.h>
#include <assert.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/shm.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/sysinfo.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define RTCONFIG_MAX_RE 16
#include "cfg_mnt/cfg_slavelist.h"

#define BT10_MUMIMO_TEST 1
#define BT10_MUMIMO_STATE_FILE "mu.state"
#define BT10_MUMIMO_LOCK_FILE "mu.lock"
#define BT10_MUMIMO_DIRTY_FILE "mu.dirty"
#define BT10_MUMIMO_CFG_LOCK "cfg.lock"
#define BT10_MUMIMO_BACKOFF_SEC 120LL

/* Mock NVRAM store + mutation/event log */
static char nv_keys[64][64];
static char nv_vals[64][128];
static int nv_used;
static int set_calls, commit_calls, restart_calls;
static char event_log[512];
static char g_node_mac[18] = "02:AA:BB:CC:DD:01";
static long long g_mono_sec = 1000;
static long g_uptime_sec = 1000;
static int restore_defaults_g;
static CM_CLIENT_TABLE g_table;
static int g_eval_calls;
static char g_eval_last_arg2[64];
static int g_slow_commit_ms;
static int g_fail_shmget, g_fail_shmat;
static long long g_worker_sync_step_sec;

static void log_ev(const char *ev) {
    size_t cur = strlen(event_log);
    snprintf(event_log + cur, sizeof(event_log) - cur, "%s%s", cur ? "," : "", ev);
}

static void nv_reset(void) {
    nv_used = 0;
    set_calls = commit_calls = restart_calls = 0;
    event_log[0] = 0;
    restore_defaults_g = 0;
}

static int nv_idx(const char *k) {
    for (int i = 0; i < nv_used; i++)
        if (!strcmp(nv_keys[i], k)) return i;
    return nv_used;
}

static void nv_put(const char *k, const char *v) {
    int i = nv_idx(k);
    assert(i < 64 && strlen(k) < 64 && strlen(v) < 128);
    if (i == nv_used) strcpy(nv_keys[nv_used++], k);
    strcpy(nv_vals[i], v);
}

char *nvram_get(const char *k) {
    int i = nv_idx(k);
    return i < nv_used ? nv_vals[i] : NULL;
}

int nvram_set(const char *k, const char *v) {
    nv_put(k, v);
    set_calls++;
    log_ev("set");
    return 0;
}

int nvram_commit(void) {
    if (g_slow_commit_ms > 0)
        usleep((useconds_t)g_slow_commit_ms * 1000U);
    commit_calls++;
    log_ev("commit");
    return 0;
}

int notify_rc(const char *ev) {
    assert(!strcmp(ev, "restart_wireless"));
    restart_calls++;
    log_ev("restart");
    return 0;
}

char *get_lan_hwaddr(void) { return g_node_mac; }
uint32_t diag_peer_table_cap(const char *mac) { (void)mac; return 0; }

static int g_sample_calls;
int diag_peer_sample(const char *mac, char *buf) {
    assert(!strcmp(mac, g_node_mac));
    g_sample_calls++;
    strcpy(buf, "source=RE\nRE_BHD up\n");
    return 0;
}

/* Hook clock_gettime / sysinfo / shm* for CAP-side bt10_mumimo_sync.h */
static int fake_clock_gettime(clockid_t id, struct timespec *ts) {
    (void)id;
    ts->tv_sec = (time_t)g_mono_sec;
    ts->tv_nsec = 0;
    return 0;
}
static int fake_sysinfo(struct sysinfo *si) {
    memset(si, 0, sizeof(*si));
    si->uptime = g_uptime_sec;
    return 0;
}
static int fake_shmget(key_t k, size_t sz, int fl) {
    assert(k == KEY_SHM_CFG && sz == sizeof(CM_CLIENT_TABLE) && fl == 0);
    return g_fail_shmget ? -1 : 99;
}
static int fake_shmctl(int id, int cmd, struct shmid_ds *st) {
    assert(id == 99 && cmd == IPC_STAT);
    st->shm_segsz = sizeof(CM_CLIENT_TABLE);
    return 0;
}
static void *fake_shmat(int id, const void *addr, int fl) {
    assert(id == 99 && addr == NULL && fl == SHM_RDONLY);
    return g_fail_shmat ? (void *)-1 : &g_table;
}
static int fake_shmdt(const void *ptr) {
    assert(ptr == &g_table);
    return 0;
}
static int f_exists(const char *path) { return access(path, F_OK) == 0; }
static int _eval(char *const argv[], const char *path, int timeout, pid_t *pid) {
    assert(!strcmp(argv[0], "/usr/sbin/bt10-diag"));
    assert(!strcmp(argv[1], "--sync-mumimo"));
    assert(path == NULL && timeout == 0 && pid != NULL);
    g_eval_calls++;
    snprintf(g_eval_last_arg2, sizeof(g_eval_last_arg2), "%s", argv[2] ? argv[2] : "");
    *pid = 12345;
    return 0;
}

/* Include production bt10_diag_peer.c directly (real TLS 1.3 External-PSK + MU1:) */
#include "rc/bt10_diag_peer.c"

/* Include production bt10_mumimo_sync.h with mocked monotonic clock & SHM */
static int g_worker_sync_calls, g_worker_sync_ret, g_worker_touch_dirty_on_first;
static int mock_worker_sync_mumimo(const char *mac, uint32_t ipv4, const char *spec, int *applied) {
    (void)mac; (void)ipv4; (void)spec;
    g_worker_sync_calls++;
    if (g_worker_sync_step_sec > 0)
        g_mono_sec += g_worker_sync_step_sec;
    if (g_worker_touch_dirty_on_first) {
        g_worker_touch_dirty_on_first = 0;
        int dfd = open(BT10_MUMIMO_DIRTY_FILE, O_CREAT | O_WRONLY | O_NOFOLLOW | O_CLOEXEC, 0600);
        if (dfd >= 0) close(dfd);
    }
    if (applied) *applied = (g_worker_sync_ret == 1);
    return g_worker_sync_ret;
}
#define clock_gettime fake_clock_gettime
#define sysinfo(s) fake_sysinfo(s)
#define shmget fake_shmget
#define shmctl fake_shmctl
#define shmat fake_shmat
#define shmdt fake_shmdt
#include "rc/bt10_mumimo_sync.h"
/* CHECK_MUMIMO_SYNC */
#define diag_peer_sync_mumimo mock_worker_sync_mumimo
/* SYNC_WORKER */
#undef diag_peer_sync_mumimo
#undef clock_gettime
#undef sysinfo
#undef shmget
#undef shmctl
#undef shmat
#undef shmdt

/* Run one TLS 1.3 External-PSK MU1: exchange over socketpair.
 * Returns client result (-1, 0=OK:0, 1=OK:1), writes server stats back via pipe. */
struct srv_stats {
    int served;
    int set_calls;
    int commit_calls;
    int restart_calls;
    int sample_calls;
    char mu0[8], mu1[8], mu2[8], mu3[8];
    char of0[8], of1[8], of2[8];
    char ev_log[256];
};

static void setup_base_re_nvram(void) {
    nv_reset();
    nv_put("cfg_group", "test-aimesh-group");
    nv_put("cfg_key", "0123456789abcdef0123456789abcdef");
    nv_put("cfg_masterip", "192.168.50.1");
    nv_put("re_mode", "1");
    nv_put("no_service", "0");
    nv_put("wl_ifnames", "wl0 wl1 wl2");
    nv_put("wl0_nband", "4");
    nv_put("wl1_nband", "1");
    nv_put("wl2_nband", "2");
    nv_put("wl0_mumimo", "1");
    nv_put("wl1_mumimo", "1");
    nv_put("wl2_mumimo", "1");
    nv_put("wl0_ofdma", "3");
    nv_put("wl1_ofdma", "0");
    nv_put("wl2_ofdma", "3");
}

static int run_mu1_exchange(const char *spec, const char *raw_hdr, const char *raw_payload,
                            int bad_ip, int bad_psk, int cap_mode_srv, int rotate_key,
                            struct srv_stats *out_st)
{
    int sp[2], rp[2];
    assert(!socketpair(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK, 0, sp));
    assert(!pipe(rp));

    struct diag_peer p_cli = { .fd = -1, .addr = inet_addr("192.168.50.1") };
    strcpy(p_cli.mac, g_node_mac);
    assert(d_key(g_node_mac, p_cli.secret));

    pid_t pid = fork();
    assert(pid >= 0);
    if (!pid) {
        close(sp[0]);
        close(rp[0]);
        struct diag_peer p_srv = { .fd = sp[1], .addr = inet_addr(bad_ip ? "192.168.50.99" : "192.168.50.1") };
        strcpy(p_srv.mac, g_node_mac);
        assert(d_key(g_node_mac, p_srv.secret));
        if (bad_psk) p_srv.secret[0] ^= 0xff;
        if (cap_mode_srv) nv_put("re_mode", "0");
        if (rotate_key) nv_put("cfg_key", "fedcba9876543210fedcba9876543210");
        int ok = d_serve(&p_srv);
        /* Verify TLS was already closed BEFORE restart_wireless when restart happened */
        if (restart_calls > 0) {
            assert(p_srv.ssl == NULL && p_srv.fd == -1);
        }
        d_close(&p_srv);
        struct srv_stats st;
        memset(&st, 0, sizeof(st));
        st.served = ok;
        st.set_calls = set_calls;
        st.commit_calls = commit_calls;
        st.restart_calls = restart_calls;
        st.sample_calls = g_sample_calls;
        snprintf(st.mu0, sizeof(st.mu0), "%s", d_nv("wl0_mumimo"));
        snprintf(st.mu1, sizeof(st.mu1), "%s", d_nv("wl1_mumimo"));
        snprintf(st.mu2, sizeof(st.mu2), "%s", d_nv("wl2_mumimo"));
        snprintf(st.mu3, sizeof(st.mu3), "%s", d_nv("wl3_mumimo"));
        snprintf(st.of0, sizeof(st.of0), "%s", d_nv("wl0_ofdma"));
        snprintf(st.of1, sizeof(st.of1), "%s", d_nv("wl1_ofdma"));
        snprintf(st.of2, sizeof(st.of2), "%s", d_nv("wl2_ofdma"));
        snprintf(st.ev_log, sizeof(st.ev_log), "%.255s", event_log);
        ssize_t wr = write(rp[1], &st, sizeof(st));
        assert(wr == (ssize_t)sizeof(st));
        close(rp[1]);
        _exit(0);
    }

    close(sp[1]);
    close(rp[1]);
    p_cli.fd = sp[0];
    int applied = -1, rc = -1;
    long long until = d_now() + (g_slow_commit_ms > 0 ? g_slow_commit_ms + 2000 : D_MU_SYNC_MS);
    if (raw_hdr || raw_payload) {
        if (d_tls(&p_cli, 0, until)) {
            char hdr[D_REQ];
            if (raw_hdr) {
                memcpy(hdr, raw_hdr, D_REQ);
            } else {
                size_t pl = strlen(raw_payload);
                snprintf(hdr, sizeof(hdr), "MU1:%04u" D_MU_HDR_TAIL, (unsigned)pl);
            }
            if (d_io(&p_cli, 1, hdr, D_REQ, until)) {
                if (raw_payload && strlen(raw_payload) > 0)
                    (void)d_io(&p_cli, 1, (void *)raw_payload, (int)strlen(raw_payload), until);
                char rep[5] = {0};
                if (d_io(&p_cli, 0, rep, 5, until)) {
                    if (!memcmp(rep, "OK:0\n", 5)) rc = 0;
                    else if (!memcmp(rep, "OK:1\n", 5)) rc = 1;
                }
            }
        }
    } else {
        rc = d_sync_mumimo_conn(&p_cli, spec, until, &applied);
    }
    d_close(&p_cli);
    struct srv_stats st;
    memset(&st, 0, sizeof(st));
    assert(read(rp[0], &st, sizeof(st)) == (ssize_t)sizeof(st));
    close(rp[0]);
    int wstatus = 0;
    assert(waitpid(pid, &wstatus, 0) == pid && WIFEXITED(wstatus) && WEXITSTATUS(wstatus) == 0);
    if (out_st) *out_st = st;
    return rc;
}

static void test_independent_ofdma_mumimo_and_idempotency(void) {
    struct srv_stats st;
    /* Four independent (ofdma, mumimo) combinations: (0,0), (0,1), (3,0), (3,1) */
    const struct { const char *ofdma; const char *init_mu; const char *want_mu; int expect_rc; } cases[] = {
        { "0", "1", "0", 1 },
        { "0", "0", "1", 1 },
        { "3", "1", "0", 1 },
        { "3", "0", "1", 1 },
        { "0", "0", "0", 0 },
        { "3", "1", "1", 0 },
    };
    for (size_t i = 0; i < sizeof(cases)/sizeof(cases[0]); i++) {
        setup_base_re_nvram();
        nv_put("wl0_ofdma", cases[i].ofdma);
        nv_put("wl0_mumimo", cases[i].init_mu);
        nv_put("wl1_ofdma", "3"); nv_put("wl1_mumimo", "0");
        nv_put("wl2_ofdma", "0"); nv_put("wl2_mumimo", "1");
        char spec[64];
        snprintf(spec, sizeof(spec), "0:4=%s,1:1=0,2:2=1", cases[i].want_mu);
        int rc = run_mu1_exchange(spec, NULL, NULL, 0, 0, 0, 0, &st);
        assert(rc == cases[i].expect_rc);
        assert(!strcmp(st.mu0, cases[i].want_mu));
        assert(!strcmp(st.mu1, "0"));
        assert(!strcmp(st.mu2, "1"));
        /* ofdma must NEVER be altered! */
        assert(!strcmp(st.of0, cases[i].ofdma) && !strcmp(st.of1, "3") && !strcmp(st.of2, "0"));
        if (cases[i].expect_rc == 0) {
            /* Strict idempotency: 0 nvram_set, 0 nvram_commit, 0 restart_wireless */
            assert(st.set_calls == 0 && st.commit_calls == 0 && st.restart_calls == 0);
            assert(st.ev_log[0] == '\0');
        } else {
            /* Change path: set -> commit -> OK:1 -> close -> restart_wireless */
            assert(st.set_calls == 1 && st.commit_calls == 1 && st.restart_calls == 1);
            assert(!strcmp(st.ev_log, "set,commit,restart"));
        }
    }

    /* Mixed per-band CAP values: wl0=1, wl1=0, wl2=1 (from all-0 RE) */
    setup_base_re_nvram();
    nv_put("wl0_mumimo", "0"); nv_put("wl1_mumimo", "0"); nv_put("wl2_mumimo", "0");
    assert(run_mu1_exchange("0:4=1,1:1=0,2:2=1", NULL, NULL, 0, 0, 0, 0, &st) == 1);
    assert(!strcmp(st.mu0, "1") && !strcmp(st.mu1, "0") && !strcmp(st.mu2, "1"));
    assert(st.set_calls == 2 && st.commit_calls == 1 && st.restart_calls == 1);
    assert(!strcmp(st.ev_log, "set,set,commit,restart"));

    puts("PASS MU1: independent (ofdma,mumimo) 4-matrix, per-band diff, strict OK:0 idempotency & OK:1 order");
}

static void test_heterogeneous_band_mapping(void) {
    struct srv_stats st;

    /* 1. Reversed unit numbering: CAP u0=6G(4),u1=5G(1),u2=2.4G(2) vs RE wl0=2.4G(2),wl1=5G(1),wl2=6G(4) */
    setup_base_re_nvram();
    nv_put("wl0_nband", "2"); nv_put("wl1_nband", "1"); nv_put("wl2_nband", "4");
    nv_put("wl0_mumimo", "1"); nv_put("wl1_mumimo", "0"); nv_put("wl2_mumimo", "1");
    assert(run_mu1_exchange("0:4=0,1:1=1,2:2=0", NULL, NULL, 0, 0, 0, 0, &st) == 1);
    assert(!strcmp(st.mu0, "0") && !strcmp(st.mu1, "1") && !strcmp(st.mu2, "0"));
    assert(st.set_calls == 3 && st.commit_calls == 1 && st.restart_calls == 1);

    /* 2. Dual-band RE (no 6GHz): CAP 6G(4)=0 safely skipped, 5G(1)=0 & 2.4G(2)=1 applied, zero cross-band */
    setup_base_re_nvram();
    nv_put("wl_ifnames", "wl0 wl1");
    nv_put("wl0_nband", "2"); nv_put("wl1_nband", "1"); nv_put("wl2_nband", "");
    nv_put("wl0_mumimo", "0"); nv_put("wl1_mumimo", "1"); nv_put("wl2_mumimo", "1");
    assert(run_mu1_exchange("0:4=0,1:1=0,2:2=1", NULL, NULL, 0, 0, 0, 0, &st) == 1);
    assert(!strcmp(st.mu0, "1") && !strcmp(st.mu1, "0") && !strcmp(st.mu2, "1"));
    assert(st.set_calls == 2 && st.commit_calls == 1 && st.restart_calls == 1);

    /* 3. Ambiguous multi-radio same nband (CAP 1x 5GHz vs RE 2x 5GHz at different units): safely skipped! */
    setup_base_re_nvram();
    nv_put("wl_ifnames", "wl0 wl1");
    nv_put("wl0_nband", "1"); nv_put("wl1_nband", "1");
    nv_put("wl0_mumimo", "1"); nv_put("wl1_mumimo", "1");
    assert(run_mu1_exchange("2:1=0", NULL, NULL, 0, 0, 0, 0, &st) == 0);
    assert(!strcmp(st.mu0, "1") && !strcmp(st.mu1, "1"));
    assert(st.set_calls == 0 && st.commit_calls == 0 && st.restart_calls == 0);

    /* 4. Equal-count multi-radio same nband (CAP 2x 5GHz u2,u3 -> RE 2x 5GHz wl0,wl1 by ordinal) */
    setup_base_re_nvram();
    nv_put("wl_ifnames", "wl0 wl1");
    nv_put("wl0_nband", "1"); nv_put("wl1_nband", "1");
    nv_put("wl0_mumimo", "1"); nv_put("wl1_mumimo", "0");
    assert(run_mu1_exchange("2:1=0,3:1=1", NULL, NULL, 0, 0, 0, 0, &st) == 1);
    assert(!strcmp(st.mu0, "0") && !strcmp(st.mu1, "1"));

    /* 5. Dynamic 4-band node (wl0..wl3, proving zero u < 3 hardcoding!) */
    setup_base_re_nvram();
    nv_put("wl_ifnames", "wl0 wl1 wl2 wl3");
    nv_put("wl0_nband", "4"); nv_put("wl1_nband", "1"); nv_put("wl2_nband", "2"); nv_put("wl3_nband", "6");
    nv_put("wl0_mumimo", "0"); nv_put("wl1_mumimo", "0"); nv_put("wl2_mumimo", "0"); nv_put("wl3_mumimo", "1");
    assert(run_mu1_exchange("0:4=0,1:1=0,2:2=0,3:6=0", NULL, NULL, 0, 0, 0, 0, &st) == 1);
    assert(!strcmp(st.mu3, "0") && st.set_calls == 1 && st.commit_calls == 1 && st.restart_calls == 1);

    puts("PASS MU1: heterogeneous unit:nband mapping, dual-band skip, ambiguous-band guard & 4-band dynamic enum");
}

static void test_security_and_fail_closed(void) {
    struct srv_stats st;

    /* 1. CAP mode (re_mode=0) MUST reject MU1: fail-closed with 0 writes */
    setup_base_re_nvram();
    assert(run_mu1_exchange("0:4=0,1:1=0,2:2=0", NULL, NULL, 0, 0, 1, 0, &st) == -1);
    assert(st.set_calls == 0 && st.commit_calls == 0 && st.restart_calls == 0 && !strcmp(st.mu0, "1"));

    /* 2. Wrong source IP (p.addr != cfg_masterip) rejected */
    setup_base_re_nvram();
    assert(run_mu1_exchange("0:4=0", NULL, NULL, 1, 0, 0, 0, &st) == -1);
    assert(st.set_calls == 0 && st.commit_calls == 0 && st.restart_calls == 0);

    /* 3. Wrong TLS PSK rejected at handshake */
    setup_base_re_nvram();
    assert(run_mu1_exchange("0:4=0", NULL, NULL, 0, 1, 0, 0, &st) == -1);
    assert(st.set_calls == 0 && st.commit_calls == 0 && st.restart_calls == 0);

    /* 4. Key rotation rejected */
    setup_base_re_nvram();
    assert(run_mu1_exchange("0:4=0", NULL, NULL, 0, 0, 0, 1, &st) == -1);
    assert(st.set_calls == 0 && st.commit_calls == 0 && st.restart_calls == 0);

    /* 5. Wrong MAC in payload rejected */
    setup_base_re_nvram();
    assert(run_mu1_exchange(NULL, NULL, "02:AA:BB:CC:DD:FF:0:4=0\n", 0, 0, 0, 0, &st) == -1);
    assert(st.set_calls == 0 && st.commit_calls == 0 && st.restart_calls == 0);

    /* 6. Malformed payloads: all fail closed atomically with 0 writes (even when first item valid!) */
    const char *bad_payloads[] = {
        "02:AA:BB:CC:DD:01:0:4=0",                    /* missing trailing \n */
        "02:AA:BB:CC:DD:01;0:4=0\n",                  /* wrong separator after MAC */
        "02:AA:BB:CC:DD:01:0:4=2\n",                  /* invalid value 2 */
        "02:AA:BB:CC:DD:01:0:4=01\n",                 /* 2-char value */
        "02:AA:BB:CC:DD:01:0:4=0,0:4=1\n",            /* duplicate unit -> reject whole frame */
        "02:AA:BB:CC:DD:01:0:4=0,\n",                 /* trailing comma -> reject whole frame */
        "02:AA:BB:CC:DD:01:0:4=0,16:1=0\n",           /* unit >= 16 -> reject whole frame */
        "02:AA:BB:CC:DD:01:0:4=0,1:16=0\n",           /* nband > 15 -> reject whole frame */
        "02:AA:BB:CC:DD:01:-1:4=0\n",                 /* negative unit */
        "02:AA:BB:CC:DD:01:0:4=0,1:1=x\n",            /* garbage value after valid item 0 */
        "02:AA:BB:CC:DD:01:0:4=0\x01\n",              /* non-ASCII byte */
    };
    for (size_t i = 0; i < sizeof(bad_payloads)/sizeof(bad_payloads[0]); i++) {
        setup_base_re_nvram();
        assert(run_mu1_exchange(NULL, NULL, bad_payloads[i], 0, 0, 0, 0, &st) == -1);
        assert(st.set_calls == 0 && st.commit_calls == 0 && st.restart_calls == 0);
        assert(!strcmp(st.mu0, "1") && !strcmp(st.mu1, "1") && !strcmp(st.mu2, "1"));
    }

    /* 7. Malformed 18B headers (oversized plen=0300, undersized plen=0010, bad magic, missing NUL) */
    const char bad_hdrs[4][D_REQ] = {
        "MU1:0300:BT10SYNC",
        "MU1:0010:BT10SYNC",
        "MU1:0025:BADMAGIC",
        { 'M','U','1',':','0','0','2','5',':','B','T','1','0','S','Y','N','C','X' },
    };
    for (int i = 0; i < 4; i++) {
        setup_base_re_nvram();
        assert(run_mu1_exchange(NULL, bad_hdrs[i], NULL, 0, 0, 0, 0, &st) == -1);
        assert(st.set_calls == 0 && st.commit_calls == 0 && st.restart_calls == 0);
    }

    /* 8. Legacy 18B diagnostic request still works 100% with 0 NVRAM writes! */
    setup_base_re_nvram();
    {
        int sp[2], wstatus = 0;
        assert(!socketpair(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK, 0, sp));
        struct diag_peer p = { .fd = -1, .addr = inet_addr("192.168.50.1") };
        strcpy(p.mac, g_node_mac);
        assert(d_key(g_node_mac, p.secret));
        pid_t pid = fork();
        assert(pid >= 0);
        if (!pid) {
            close(sp[0]); p.fd = sp[1];
            assert(d_serve(&p) == 1);
            assert(set_calls == 0 && commit_calls == 0 && restart_calls == 0 && g_sample_calls == 1);
            d_close(&p);
            _exit(0);
        }
        close(sp[1]); p.fd = sp[0];
        long long until = d_now() + (g_slow_commit_ms > 0 ? g_slow_commit_ms + 2000 : D_MU_SYNC_MS);
        assert(d_tls(&p, 0, until) && d_io(&p, 1, p.mac, D_REQ, until));
        char *buf = calloc(1, DIAG_RE_LIMIT + 1);
        const char *why = NULL;
        assert(d_recv(&p, buf, &why) == 0 && !strcmp(buf, "source=RE\nRE_BHD up\n"));
        free(buf);
        d_close(&p);
        assert(waitpid(pid, &wstatus, 0) == pid && WIFEXITED(wstatus) && WEXITSTATUS(wstatus) == 0);
    }

    puts("PASS MU1: fail-closed CAP reject, bad IP/MAC/PSK/key-rotate/malformed frames & legacy 18B compat");
}

static void setup_cap_nvram(void) {
    nv_reset();
    g_eval_calls = 0;
    g_eval_last_arg2[0] = 0;
    unlink(BT10_MUMIMO_STATE_FILE);
    unlink(BT10_MUMIMO_LOCK_FILE);
    unlink(BT10_MUMIMO_DIRTY_FILE);
    nv_put("re_mode", "0");
    nv_put("sw_mode", "1");
    nv_put("no_service", "0");
    nv_put("cfg_group", "test-aimesh-group");
    nv_put("cfg_key", "0123456789abcdef0123456789abcdef");
    nv_put("wl_ifnames", "wl0 wl1 wl2");
    nv_put("wl0_nband", "4"); nv_put("wl1_nband", "1"); nv_put("wl2_nband", "2");
    nv_put("wl0_mumimo", "0"); nv_put("wl1_mumimo", "0"); nv_put("wl2_mumimo", "0");
    nv_put("wl0_ofdma", "3"); nv_put("wl1_ofdma", "0"); nv_put("wl2_ofdma", "3");

    FILE *f = fopen(BT10_MUMIMO_CFG_LOCK, "w"); assert(f); fclose(f);
    memset(&g_table, 0, sizeof(g_table));
    g_table.count = 2;
    unsigned char cap_mac[6] = { 0x02, 0x00, 0x00, 0x00, 0x00, 0x01 };
    unsigned char re_mac[6]  = { 0x02, 0xAA, 0xBB, 0xCC, 0xDD, 0x01 };
    memcpy(g_table.realMacAddr[0], cap_mac, 6);
    memcpy(g_table.ipAddr[0], (unsigned char[]){ 192, 168, 50, 1 }, 4);
    memcpy(g_table.realMacAddr[1], re_mac, 6);
    memcpy(g_table.ipAddr[1], (unsigned char[]){ 192, 168, 50, 2 }, 4);
    g_table.reportStartTime[1] = 995;
    snprintf(g_table.fwVer[1], sizeof(g_table.fwVer[1]), "3.0.0.6.102_39437-sb11410-asus-2026.19");
    g_mono_sec = 1000;
    g_uptime_sec = 1000;
}

static void test_cap_trigger_and_state_cache(void) {
    /* 1. Cold start -> cache miss -> spawns async --sync-mumimo */
    setup_cap_nvram();
    char spec[192];
    assert(bt10_mu_build_cap_spec(spec, sizeof(spec)) == 3);
    assert(!strcmp(spec, "0:4=0,1:1=0,2:2=0"));
    check_bt10_mumimo_sync(0);
    assert(g_eval_calls == 1 && !strcmp(g_eval_last_arg2, ""));

    /* 2. After worker saves OK state -> steady state check_bt10_mumimo_sync(0) does 0 fork! */
    struct bt10_mu_state *st = calloc(1, sizeof(*st));
    assert(st);
    strcpy(st->spec, spec);
    st->count = 1;
    strcpy(st->entries[0].mac, "02:AA:BB:CC:DD:01");
    strcpy(st->entries[0].ip_str, "192.168.50.2");
    strcpy(st->entries[0].fwver, "3.0.0.6.102_39437-sb11410-asus-2026.19");
    st->entries[0].ok = 1;
    st->entries[0].mono_s = 1000;
    assert(bt10_mu_save_state(st));
    g_mono_sec = 5000;
    check_bt10_mumimo_sync(0);
    assert(g_eval_calls == 1); /* 0 fork! */

    /* 3. force=1 (restart_wireless) bypasses cache and passes --force */
    check_bt10_mumimo_sync(1);
    assert(g_eval_calls == 2 && !strcmp(g_eval_last_arg2, "--force"));
    unlink(BT10_MUMIMO_DIRTY_FILE);

    /* 4. CAP wl1_mumimo changes 0 -> 1 -> spec changes -> cache miss -> launches */
    nv_put("wl1_mumimo", "1");
    check_bt10_mumimo_sync(0);
    assert(g_eval_calls == 3);
    nv_put("wl1_mumimo", "0");

    /* 5. Unupgraded RE backoff (120s): suppressed within 120s, retried at >=120s, immediate on fwver change */
    st->entries[0].ok = 0;
    st->entries[0].mono_s = 1000;
    assert(bt10_mu_save_state(st));
    g_mono_sec = 1050;
    check_bt10_mumimo_sync(0);
    assert(g_eval_calls == 3); /* Still in 120s backoff: 0 fork! */
    /* fwver upgrade while in backoff -> immediate re-sync! */
    snprintf(g_table.fwVer[1], sizeof(g_table.fwVer[1]), "3.0.0.6.102_39437-sb11410-asus-2026.20");
    check_bt10_mumimo_sync(0);
    assert(g_eval_calls == 4);
    /* Restore old fwver & test 120s expiry */
    snprintf(g_table.fwVer[1], sizeof(g_table.fwVer[1]), "3.0.0.6.102_39437-sb11410-asus-2026.19");
    g_mono_sec = 1120;
    check_bt10_mumimo_sync(0);
    assert(g_eval_calls == 5);

    /* 6. RE goes offline then reconnects -> state pruned on offline -> immediate sync on reconnect! */
    st->entries[0].ok = 1;
    st->entries[0].mono_s = 1120;
    assert(bt10_mu_save_state(st));
    g_uptime_sec = 1200; /* 1200 - 995 = 205 >= OFFLINE_THRESHOLD (90) -> offline */
    check_bt10_mumimo_sync(0);
    assert(g_eval_calls == 5 && !f_exists(BT10_MUMIMO_STATE_FILE));
    g_table.reportStartTime[1] = 1198; /* RE back online */
    check_bt10_mumimo_sync(0);
    assert(g_eval_calls == 6);

    /* 7. Concurrent lock held + force=1 -> touches .dirty without extra fork */
    int lfd = open(BT10_MUMIMO_LOCK_FILE, O_CREAT | O_RDWR, 0600);
    assert(lfd >= 0 && !flock(lfd, LOCK_EX | LOCK_NB));
    check_bt10_mumimo_sync(1);
    assert(g_eval_calls == 6 && f_exists(BT10_MUMIMO_DIRTY_FILE));
    close(lfd);
    unlink(BT10_MUMIMO_DIRTY_FILE);

    /* 8. Role gates: RE mode, repeater, media bridge, restore_defaults_g (global) AND restore_defaults (NVRAM) -> 0 work; AP-mode CAP -> eligible */
    nv_put("re_mode", "1"); check_bt10_mumimo_sync(1); assert(g_eval_calls == 6);
    nv_put("re_mode", "0"); nv_put("sw_mode", "2"); check_bt10_mumimo_sync(1); assert(g_eval_calls == 6);
    nv_put("sw_mode", "3"); nv_put("wlc_psta", "1"); check_bt10_mumimo_sync(1); assert(g_eval_calls == 6);
    nv_put("wlc_psta", "0"); restore_defaults_g = 1; check_bt10_mumimo_sync(1); assert(g_eval_calls == 6);
    restore_defaults_g = 0;
    /* [P1-2] NVRAM restore_defaults="1" with restore_defaults_g==0 blocks both check & worker */
    nv_put("restore_defaults", "1");
    assert(bt10_mu_cap_eligible() == 0);
    check_bt10_mumimo_sync(1); assert(g_eval_calls == 6);
    g_worker_sync_calls = 0; g_worker_sync_ret = 1;
    assert(bt10_sync_mumimo_worker(1) == 0 && g_worker_sync_calls == 0);
    nv_put("restore_defaults", "0");
    assert(bt10_mu_cap_eligible() == 1);
    check_bt10_mumimo_sync(1); assert(g_eval_calls == 7); /* AP-mode CAP eligible! */

    /* 9. Exercise bt10_sync_mumimo_worker() end-to-end: failure->backoff->skip, success->ok->skip, dirty->2nd forced pass! */
    setup_cap_nvram();
    g_worker_sync_calls = 0;
    g_worker_sync_ret = -1; /* Simulate older RE rejecting MU1: */
    g_worker_touch_dirty_on_first = 0;
    g_worker_sync_step_sec = 0;
    assert(bt10_sync_mumimo_worker(0) == 0 && g_worker_sync_calls == 1);
    /* Within 120s backoff, check_bt10_mumimo_sync(0) does 0 fork and worker(0) does 0 calls! */
    g_mono_sec = 1050;
    check_bt10_mumimo_sync(0);
    assert(g_eval_calls == 0);
    assert(bt10_sync_mumimo_worker(0) == 0 && g_worker_sync_calls == 1);
    /* After 120s, RE upgraded -> returns 1 (OK:1) -> saved as ok; concurrent .dirty triggers 2nd pass! */
    g_mono_sec = 1130;
    g_worker_sync_ret = 1;
    g_worker_touch_dirty_on_first = 1;
    assert(bt10_sync_mumimo_worker(0) == 0 && g_worker_sync_calls == 3);
    /* Steady-state after OK: 0 fork and 0 worker sync calls */
    g_mono_sec = 5000;
    check_bt10_mumimo_sync(0);
    assert(g_eval_calls == 0);
    assert(bt10_sync_mumimo_worker(0) == 0 && g_worker_sync_calls == 3);

    /* 10. [P1-3] cfg_mnt.lock write-lock busy & SHM failure -> return -1 and preserve mu.state! */
    {
        setup_cap_nvram();
        assert(bt10_mu_save_state(st));
        assert(f_exists(BT10_MUMIMO_STATE_FILE));
        int p_ready[2], p_done[2];
        assert(!pipe(p_ready) && !pipe(p_done));
        pid_t holder = fork();
        assert(holder >= 0);
        if (!holder) {
            close(p_ready[0]); close(p_done[1]);
            int cfd = open(BT10_MUMIMO_CFG_LOCK, O_RDWR);
            assert(cfd >= 0);
            struct flock wl = { .l_type = F_WRLCK, .l_whence = SEEK_SET };
            assert(fcntl(cfd, F_SETLK, &wl) == 0);
            assert(write(p_ready[1], "1", 1) == 1);
            char b;
            (void)read(p_done[0], &b, 1);
            close(cfd);
            _exit(0);
        }
        close(p_ready[1]); close(p_done[0]);
        char b = 0;
        assert(read(p_ready[0], &b, 1) == 1);
        struct bt10_mu_node tmp_nodes[CFG_CLIENT_NUM];
        assert(bt10_mu_collect_online_res(tmp_nodes, CFG_CLIENT_NUM) == -1);
        check_bt10_mumimo_sync(0);
        assert(g_eval_calls == 0 && f_exists(BT10_MUMIMO_STATE_FILE));
        g_worker_sync_calls = 0;
        assert(bt10_sync_mumimo_worker(0) == 0 && g_worker_sync_calls == 0 && f_exists(BT10_MUMIMO_STATE_FILE));
        assert(!f_exists(BT10_MUMIMO_DIRTY_FILE));
        assert(write(p_done[1], "x", 1) == 1);
        close(p_ready[0]); close(p_done[1]);
        int ws = 0;
        assert(waitpid(holder, &ws, 0) == holder && WIFEXITED(ws) && WEXITSTATUS(ws) == 0);
        /* Also SHM failures (shmget / shmat) return -1 and preserve state file */
        g_fail_shmget = 1;
        assert(bt10_mu_collect_online_res(tmp_nodes, CFG_CLIENT_NUM) == -1);
        check_bt10_mumimo_sync(0);
        assert(g_eval_calls == 0 && f_exists(BT10_MUMIMO_STATE_FILE));
        g_fail_shmget = 0;
        g_fail_shmat = 1;
        assert(bt10_mu_collect_online_res(tmp_nodes, CFG_CLIENT_NUM) == -1);
        assert(bt10_sync_mumimo_worker(0) == 0 && f_exists(BT10_MUMIMO_STATE_FILE));
        g_fail_shmat = 0;
    }

    /* 11. [P1-4] Concurrent force=0 grabbing lock consumes .dirty & upgrades cur_force=1; orphan .dirty wakes check(0) */
    {
        setup_cap_nvram();
        st->entries[0].ok = 1;
        st->entries[0].mono_s = 1000;
        assert(bt10_mu_save_state(st));
        /* Plant .dirty as if concurrent force=1 raced with force=0 worker */
        int dfd = open(BT10_MUMIMO_DIRTY_FILE, O_CREAT | O_WRONLY | O_NOFOLLOW | O_CLOEXEC, 0600);
        assert(dfd >= 0); close(dfd);
        /* Orphan .dirty MUST prevent check_bt10_mumimo_sync(0) from skipping steady-state! */
        check_bt10_mumimo_sync(0);
        assert(g_eval_calls == 1);
        /* Worker started with force=0 MUST atomically unlink .dirty and upgrade cur_force=1! */
        g_worker_sync_calls = 0;
        g_worker_sync_ret = 1;
        assert(bt10_sync_mumimo_worker(0) == 0 && g_worker_sync_calls == 1);
        assert(!f_exists(BT10_MUMIMO_DIRTY_FILE));
        /* Once .dirty is consumed, check_bt10_mumimo_sync(0) returns to 0-fork steady state */
        check_bt10_mumimo_sync(0);
        assert(g_eval_calls == 1);
    }

    /* 12. [P2-4] Lockless steady-state 0-write & no lockless pruning/unlink while lock held */
    {
        setup_cap_nvram();
        /* Add a second online RE */
        g_table.count = 3;
        unsigned char re2_mac[6] = { 0x02, 0xAA, 0xBB, 0xCC, 0xDD, 0x02 };
        memcpy(g_table.realMacAddr[2], re2_mac, 6);
        memcpy(g_table.ipAddr[2], (unsigned char[]){ 192, 168, 50, 3 }, 4);
        g_table.reportStartTime[2] = 995;
        snprintf(g_table.fwVer[2], sizeof(g_table.fwVer[2]), "3.0.0.6.102_39437-sb11410-asus-2026.19");

        struct bt10_mu_state *st2 = calloc(1, sizeof(*st2));
        assert(st2);
        strcpy(st2->spec, spec);
        st2->count = 2;
        st2->entries[0] = st->entries[0];
        st2->entries[0].ok = 1; st2->entries[0].mono_s = 1000;
        strcpy(st2->entries[1].mac, "02:AA:BB:CC:DD:02");
        strcpy(st2->entries[1].ip_str, "192.168.50.3");
        strcpy(st2->entries[1].fwver, "3.0.0.6.102_39437-sb11410-asus-2026.19");
        st2->entries[1].ok = 1; st2->entries[1].mono_s = 1000;
        assert(bt10_mu_save_state(st2));

        /* Steady state: 0 writes (same inode), 0 forks, 0 lock creation */
        struct stat sb_before, sb_after;
        assert(!stat(BT10_MUMIMO_STATE_FILE, &sb_before));
        check_bt10_mumimo_sync(0);
        assert(g_eval_calls == 0);
        assert(!stat(BT10_MUMIMO_STATE_FILE, &sb_after) && sb_before.st_ino == sb_after.st_ino);
        assert(!f_exists(BT10_MUMIMO_LOCK_FILE));

        /* RE2 departs while worker holds mu.lock -> MUST NOT prune or unlink without lock! */
        g_table.reportStartTime[2] = 100; /* offline */
        int wlfd = open(BT10_MUMIMO_LOCK_FILE, O_CREAT | O_RDWR, 0600);
        assert(wlfd >= 0 && !flock(wlfd, LOCK_EX | LOCK_NB));
        /* Pure read-only bt10_mu_state_needs_sync reports has_stale=1 without rewriting file */
        struct bt10_mu_node cur_nodes[CFG_CLIENT_NUM];
        int cn = bt10_mu_collect_online_res(cur_nodes, CFG_CLIENT_NUM);
        assert(cn == 1);
        int has_stale = 0;
        assert(bt10_mu_state_needs_sync(spec, cur_nodes, cn, 1000, &has_stale) == 0 && has_stale == 1);
        assert(!stat(BT10_MUMIMO_STATE_FILE, &sb_after) && sb_before.st_ino == sb_after.st_ino);
        /* check_bt10_mumimo_sync(0) sees lock busy -> does NOT overwrite state file */
        check_bt10_mumimo_sync(0);
        assert(g_eval_calls == 0);
        assert(!stat(BT10_MUMIMO_STATE_FILE, &sb_after) && sb_before.st_ino == sb_after.st_ino);
        assert(bt10_mu_load_state(st2) && st2->count == 2);
        /* Even when all REs go offline (n_nodes == 0) while lock held -> MUST NOT unlink state file */
        g_table.reportStartTime[1] = 100;
        check_bt10_mumimo_sync(0);
        assert(g_eval_calls == 0 && f_exists(BT10_MUMIMO_STATE_FILE));
        close(wlfd);

        /* Once lock is free: RE1 online + RE2 offline -> prunes under lock to count=1 (0 forks) */
        g_table.reportStartTime[1] = 995;
        check_bt10_mumimo_sync(0);
        assert(g_eval_calls == 0 && bt10_mu_load_state(st2) && st2->count == 1 &&
               !strcmp(st2->entries[0].mac, "02:AA:BB:CC:DD:01"));
        /* All REs offline with lock free -> unlinks under lock (0 forks) */
        g_table.reportStartTime[1] = 100;
        check_bt10_mumimo_sync(0);
        assert(g_eval_calls == 0 && !f_exists(BT10_MUMIMO_STATE_FILE));
        free(st2);
    }

    /* 13. [P2-3 / DEF-3B-003] Negative timestamps (-50 and LLONG_MIN): 0 UBSan overflow, rejected & no permanent backoff */
    {
        setup_cap_nvram();
        FILE *sf = fopen(BT10_MUMIMO_STATE_FILE, "w");
        assert(sf);
        assert(!fchmod(fileno(sf), 0600));
        fprintf(sf, "spec=%s\n", spec);
        fprintf(sf, "node 02:AA:BB:CC:DD:01 192.168.50.2 3.0.0.6.102_39437-sb11410-asus-2026.19 backoff -50\n");
        fprintf(sf, "node 02:AA:BB:CC:DD:02 192.168.50.3 3.0.0.6.102_39437-sb11410-asus-2026.19 backoff %lld\n", (long long)LLONG_MIN);
        fprintf(sf, "node 02:AA:BB:CC:DD:03 192.168.50.4 3.0.0.6.102_39437-sb11410-asus-2026.19 ok -1\n");
        fclose(sf);
        struct bt10_mu_state *neg_st = calloc(1, sizeof(*neg_st));
        assert(neg_st);
        assert(bt10_mu_load_state(neg_st) == 1 && neg_st->count == 0);
        /* Not in permanent backoff: check_bt10_mumimo_sync(0) triggers sync! */
        check_bt10_mumimo_sync(0);
        assert(g_eval_calls == 1);
        /* Direct bt10_mu_entry_fresh() call with in-memory -50 & LLONG_MIN -> 0 UBSan overflow, returns 0 */
        struct bt10_mu_node n1 = { .mac = "02:AA:BB:CC:DD:01", .ip_str = "192.168.50.2",
                                   .fwver = "3.0.0.6.102_39437-sb11410-asus-2026.19" };
        strcpy(neg_st->spec, spec);
        neg_st->count = 1;
        strcpy(neg_st->entries[0].mac, n1.mac);
        strcpy(neg_st->entries[0].ip_str, n1.ip_str);
        strcpy(neg_st->entries[0].fwver, n1.fwver);
        neg_st->entries[0].ok = 0; neg_st->entries[0].mono_s = -50;
        assert(bt10_mu_entry_fresh(neg_st, spec, &n1, 1000, NULL, NULL) == 0);
        neg_st->entries[0].ok = 0; neg_st->entries[0].mono_s = LLONG_MIN;
        assert(bt10_mu_entry_fresh(neg_st, spec, &n1, 1000, NULL, NULL) == 0);
        neg_st->entries[0].ok = 1; neg_st->entries[0].mono_s = LLONG_MIN;
        assert(bt10_mu_entry_fresh(neg_st, spec, &n1, 1000, NULL, NULL) == 0);
        free(neg_st);
    }

    /* 14. [P2-5] 32s pass duration budget stops loop early, persists processed nodes, and preserves .dirty */
    {
        setup_cap_nvram();
        g_table.count = 13; /* 12 online REs */
        for (int i = 1; i < 13; i++) {
            unsigned char rmac[6] = { 0x02, 0xAA, 0xBB, 0xCC, 0xDD, (unsigned char)i };
            memcpy(g_table.realMacAddr[i], rmac, 6);
            unsigned char rip[4] = { 192, 168, 50, (unsigned char)(10 + i) };
            memcpy(g_table.ipAddr[i], rip, 4);
            g_table.reportStartTime[i] = 995;
            snprintf(g_table.fwVer[i], sizeof(g_table.fwVer[i]), "3.0.0.6.102_39437-sb11410-asus-2026.19");
        }
        g_worker_sync_calls = 0;
        g_worker_sync_ret = -1;
        g_worker_sync_step_sec = 4; /* 8 calls * 4s = 32s >= BT10_MUMIMO_PASS_BUDGET_MS */
        g_worker_touch_dirty_on_first = 1;
        assert(bt10_sync_mumimo_worker(0) == 0);
        assert(g_worker_sync_calls == 8);
        /* Budget exhausted -> pass 1 skipped & .dirty preserved for next fresh worker! */
        assert(f_exists(BT10_MUMIMO_DIRTY_FILE));
        struct bt10_mu_state *bst = calloc(1, sizeof(*bst));
        assert(bst && bt10_mu_load_state(bst) == 1 && bst->count == 8);
        for (int i = 0; i < 8; i++)
            assert(bst->entries[i].ok == 0 && bst->entries[i].mono_s > 1000);
        free(bst);
        g_worker_sync_step_sec = 0;
        unlink(BT10_MUMIMO_DIRTY_FILE);
    }

    /* 15. [P2-6] bt10_close_inherited_fds() closes inherited fd >= 3 (including >255 via /proc/self/fd) */
    {
        int devnull = open("/dev/null", O_RDONLY);
        assert(devnull >= 0);
        int fd_lo = fcntl(devnull, F_DUPFD, 17);
        assert(fd_lo >= 17);
        int fd_hi = fcntl(devnull, F_DUPFD, 300);
        pid_t ch = fork();
        assert(ch >= 0);
        if (!ch) {
            bt10_close_inherited_fds();
            assert(fcntl(0, F_GETFD) >= 0 && fcntl(1, F_GETFD) >= 0 && fcntl(2, F_GETFD) >= 0);
            assert(fcntl(devnull, F_GETFD) == -1 && errno == EBADF);
            assert(fcntl(fd_lo, F_GETFD) == -1 && errno == EBADF);
            if (fd_hi >= 300) assert(fcntl(fd_hi, F_GETFD) == -1 && errno == EBADF);
            _exit(0);
        }
        int ws = 0;
        assert(waitpid(ch, &ws, 0) == ch && WIFEXITED(ws) && WEXITSTATUS(ws) == 0);
        close(fd_lo);
        if (fd_hi >= 0) close(fd_hi);
        close(devnull);
    }

    /* 16. [R2-P2-2] 32s budget hit preserves ALL tail fresh ok=1 and unexpired backoff entries;
     * force=1 hitting 32s budget re-creates 0600 .dirty and exits cleanly without looping. */
    {
        setup_cap_nvram();
        g_table.count = 15; /* 14 online REs: 1..10 blackhole uncached, 11..12 ok=1, 13..14 unexpired backoff */
        for (int i = 1; i <= 14; i++) {
            unsigned char rmac[6] = { 0x02, 0xAA, 0xBB, 0xCC, 0xDD, (unsigned char)i };
            memcpy(g_table.realMacAddr[i], rmac, 6);
            unsigned char rip[4] = { 192, 168, 50, (unsigned char)(10 + i) };
            memcpy(g_table.ipAddr[i], rip, 4);
            g_table.reportStartTime[i] = 995;
            snprintf(g_table.fwVer[i], sizeof(g_table.fwVer[i]), "3.0.0.6.102_39437-sb11410-asus-2026.19");
        }
        struct bt10_mu_state *seed = calloc(1, sizeof(*seed));
        assert(seed);
        strcpy(seed->spec, spec);
        seed->count = 4;
        for (int k = 0; k < 4; k++) {
            int idx = 11 + k;
            snprintf(seed->entries[k].mac, sizeof(seed->entries[k].mac), "02:AA:BB:CC:DD:%02X", idx);
            snprintf(seed->entries[k].ip_str, sizeof(seed->entries[k].ip_str), "192.168.50.%d", 10 + idx);
            snprintf(seed->entries[k].fwver, sizeof(seed->entries[k].fwver), "3.0.0.6.102_39437-sb11410-asus-2026.19");
            seed->entries[k].ok = (k < 2) ? 1 : 0;
            seed->entries[k].mono_s = (k < 2) ? 950 : 980;
        }
        assert(bt10_mu_save_state(seed));

        /* 16a: force=0 -> 8 blackhole RPCs consume 32s, RE 9..10 skipped, ALL 4 tail entries preserved 100% */
        g_mono_sec = 1000;
        g_worker_sync_calls = 0;
        g_worker_sync_ret = -1;
        g_worker_sync_step_sec = 4;
        g_worker_touch_dirty_on_first = 0;
        assert(bt10_sync_mumimo_worker(0) == 0);
        assert(g_worker_sync_calls == 8);
        assert(!f_exists(BT10_MUMIMO_DIRTY_FILE));
        struct bt10_mu_state *bst = calloc(1, sizeof(*bst));
        assert(bst && bt10_mu_load_state(bst) == 1 && bst->count == 12);
        int found_tail = 0;
        for (int i = 0; i < bst->count; i++) {
            assert(strcmp(bst->entries[i].mac, "02:AA:BB:CC:DD:09") != 0);
            assert(strcmp(bst->entries[i].mac, "02:AA:BB:CC:DD:0A") != 0);
            if (!strcmp(bst->entries[i].mac, "02:AA:BB:CC:DD:0B") ||
                !strcmp(bst->entries[i].mac, "02:AA:BB:CC:DD:0C")) {
                assert(bst->entries[i].ok == 1 && bst->entries[i].mono_s == 950);
                found_tail++;
            } else if (!strcmp(bst->entries[i].mac, "02:AA:BB:CC:DD:0D") ||
                       !strcmp(bst->entries[i].mac, "02:AA:BB:CC:DD:0E")) {
                assert(bst->entries[i].ok == 0 && bst->entries[i].mono_s == 980);
                found_tail++;
            }
        }
        assert(found_tail == 4);

        /* Next tick (force=0): ONLY RE 9 & 10 need sync; RE 1..8 are in backoff & RE 11..14 stayed cached! */
        g_mono_sec = 1040;
        g_worker_sync_calls = 0;
        g_worker_sync_ret = 1;
        g_worker_sync_step_sec = 1;
        assert(bt10_sync_mumimo_worker(0) == 0 && g_worker_sync_calls == 2);
        assert(bt10_mu_load_state(bst) == 1 && bst->count == 14);

        /* 16b: force=1 hitting 32s budget preserves tail fresh cache, writes 0600 .dirty, exits cleanly (no loop) */
        assert(bt10_mu_save_state(seed));
        unlink(BT10_MUMIMO_DIRTY_FILE);
        mode_t old_um = umask(0022);
        g_mono_sec = 1000;
        g_worker_sync_calls = 0;
        g_worker_sync_ret = -1;
        g_worker_sync_step_sec = 4;
        assert(bt10_sync_mumimo_worker(1) == 0);
        umask(old_um);
        assert(g_worker_sync_calls == 8); /* Exited immediately without re-consuming its own .dirty! */
        struct stat dsb;
        assert(lstat(BT10_MUMIMO_DIRTY_FILE, &dsb) == 0 && S_ISREG(dsb.st_mode) && (dsb.st_mode & 0777) == 0600);
        assert(bt10_mu_load_state(bst) == 1 && bst->count == 12);
        found_tail = 0;
        for (int i = 0; i < bst->count; i++) {
            if (!strcmp(bst->entries[i].mac, "02:AA:BB:CC:DD:0B") ||
                !strcmp(bst->entries[i].mac, "02:AA:BB:CC:DD:0C")) {
                assert(bst->entries[i].ok == 1 && bst->entries[i].mono_s == 950);
                found_tail++;
            } else if (!strcmp(bst->entries[i].mac, "02:AA:BB:CC:DD:0D") ||
                       !strcmp(bst->entries[i].mac, "02:AA:BB:CC:DD:0E")) {
                assert(bst->entries[i].ok == 0 && bst->entries[i].mono_s == 980);
                found_tail++;
            }
        }
        assert(found_tail == 4);

        /* Next tick via .dirty (cur_force=1 upgraded from force=0) also re-writes 0600 .dirty on budget hit,
         * then succeeds once nodes respond within budget */
        g_mono_sec = 1050;
        g_worker_sync_calls = 0;
        g_worker_sync_step_sec = 4;
        assert(bt10_sync_mumimo_worker(0) == 0 && g_worker_sync_calls == 8);
        assert(lstat(BT10_MUMIMO_DIRTY_FILE, &dsb) == 0 && S_ISREG(dsb.st_mode) && (dsb.st_mode & 0777) == 0600);
        g_eval_calls = 0;
        check_bt10_mumimo_sync(0);
        assert(g_eval_calls == 1);
        g_worker_sync_calls = 0;
        g_worker_sync_ret = 1;
        g_worker_sync_step_sec = 0;
        assert(bt10_sync_mumimo_worker(0) == 0 && g_worker_sync_calls == 14);
        assert(!f_exists(BT10_MUMIMO_DIRTY_FILE));
        assert(bt10_mu_load_state(bst) == 1 && bst->count == 14);
        for (int i = 0; i < 14; i++) assert(bst->entries[i].ok == 1);
        free(bst);
        free(seed);
        puts("PASS R2-P2-2: 32s budget preserves all 4 tail ok/backoff entries; force=1 budget skip writes 0600 .dirty & exits cleanly");
    }

    /* 17. [R2-INFO-2] cur_force==1 (--force AND .dirty-upgraded force=0) hitting cross-process cfg_mnt.lock busy
     * (n_nodes < 0) re-creates 0600 .dirty, exits without dead-loop, preserves old mu.state, and completes on next tick. */
    {
        setup_cap_nvram();
        st->entries[0].ok = 1;
        st->entries[0].mono_s = 1000;
        assert(bt10_mu_save_state(st));
        struct stat sb_state_before, sb_state_after, dsb;
        assert(stat(BT10_MUMIMO_STATE_FILE, &sb_state_before) == 0);

        int p_ready[2], p_done[2];
        assert(!pipe(p_ready) && !pipe(p_done));
        pid_t holder = fork();
        assert(holder >= 0);
        if (!holder) {
            close(p_ready[0]); close(p_done[1]);
            int cfd = open(BT10_MUMIMO_CFG_LOCK, O_RDWR);
            assert(cfd >= 0);
            struct flock wl = { .l_type = F_WRLCK, .l_whence = SEEK_SET };
            assert(fcntl(cfd, F_SETLK, &wl) == 0);
            assert(write(p_ready[1], "1", 1) == 1);
            char b;
            (void)read(p_done[0], &b, 1);
            close(cfd);
            _exit(0);
        }
        close(p_ready[1]); close(p_done[0]);
        char b = 0;
        assert(read(p_ready[0], &b, 1) == 1);

        /* 17a: Direct --force (force=1) hits cfg_mnt.lock busy -> creates 0600 .dirty, preserves mu.state, exits cleanly */
        mode_t old_um = umask(0022);
        unlink(BT10_MUMIMO_DIRTY_FILE);
        g_worker_sync_calls = 0;
        g_worker_sync_ret = 1;
        assert(bt10_sync_mumimo_worker(1) == 0 && g_worker_sync_calls == 0);
        assert(lstat(BT10_MUMIMO_DIRTY_FILE, &dsb) == 0 && S_ISREG(dsb.st_mode) && (dsb.st_mode & 0777) == 0600);
        assert(stat(BT10_MUMIMO_STATE_FILE, &sb_state_after) == 0 && sb_state_after.st_ino == sb_state_before.st_ino);

        /* 17b: force=0 consumes .dirty -> upgrades cur_force=1 -> hits cfg_mnt.lock busy -> restores 0600 .dirty & exits! */
        assert(bt10_sync_mumimo_worker(0) == 0 && g_worker_sync_calls == 0);
        umask(old_um);
        assert(lstat(BT10_MUMIMO_DIRTY_FILE, &dsb) == 0 && S_ISREG(dsb.st_mode) && (dsb.st_mode & 0777) == 0600);
        assert(stat(BT10_MUMIMO_STATE_FILE, &sb_state_after) == 0 && sb_state_after.st_ino == sb_state_before.st_ino);

        /* Release cfg_mnt.lock */
        assert(write(p_done[1], "x", 1) == 1);
        close(p_ready[0]); close(p_done[1]);
        int ws = 0;
        assert(waitpid(holder, &ws, 0) == holder && WIFEXITED(ws) && WEXITSTATUS(ws) == 0);

        /* Next tick after lock release: check(0) sees .dirty -> worker consumes .dirty and completes forced sync! */
        g_mono_sec = 1050;
        g_eval_calls = 0;
        check_bt10_mumimo_sync(0);
        assert(g_eval_calls == 1);
        g_worker_sync_calls = 0;
        g_worker_sync_ret = 1;
        assert(bt10_sync_mumimo_worker(0) == 0 && g_worker_sync_calls == 1);
        assert(!f_exists(BT10_MUMIMO_DIRTY_FILE));
        struct bt10_mu_state *after_st = calloc(1, sizeof(*after_st));
        assert(after_st && bt10_mu_load_state(after_st) == 1 && after_st->count == 1 &&
               after_st->entries[0].ok == 1 && after_st->entries[0].mono_s == 1050);
        free(after_st);
        /* Steady state resumes 0-fork */
        check_bt10_mumimo_sync(0);
        assert(g_eval_calls == 1);
        puts("PASS R2-INFO-2: cur_force=1 (--force & .dirty-upgrade) on cfg_mnt.lock busy restores 0600 .dirty, preserves state & syncs next tick");
    }

    free(st);
    puts("PASS CAP MU-MIMO trigger: 0-fork cache hit, force=1, spec/fwver/offline invalidation, 120s backoff, lock+dirty, P1-2/3/4 & P2-3/4/5/6 hardening");
}

static void test_slow_nvram_commit_reply(void) {
    /* [P2-7] Slow NAND nvram_commit() (>3000ms initial handshake budget) MUST refresh until and still send OK:1 */
    struct srv_stats st;
    setup_base_re_nvram();
    nv_put("wl0_mumimo", "1");
    g_slow_commit_ms = 3100;
    int rc = run_mu1_exchange("0:4=0,1:1=1,2:2=1", NULL, NULL, 0, 0, 0, 0, &st);
    g_slow_commit_ms = 0;
    assert(rc == 1 && st.served == 1 && st.set_calls == 1 && st.commit_calls == 1 && st.restart_calls == 1);
    assert(!strcmp(st.mu0, "0") && !strcmp(st.ev_log, "set,commit,restart"));
    puts("PASS MU1 [P2-7]: slow nvram_commit (>3s) refreshes reply deadline and delivers OK:1");
}

int main(void) {
    signal(SIGPIPE, SIG_IGN);
    alarm(30);
    test_independent_ofdma_mumimo_and_idempotency();
    test_heterogeneous_band_mapping();
    test_security_and_fail_closed();
    test_cap_trigger_and_state_cache();
    test_slow_nvram_commit_reply();
    puts("PASS ALL BT10 MU-MIMO sync tests");
    return 0;
}
"""


def run_build_and_test(src: str, extra_cflags: list[str], label: str) -> None:
    cc = shlex.split(os.environ.get("CC", "cc"))
    tls_cflags = shlex.split(os.environ.get("TLS_CFLAGS", ""))
    tls_libs = shlex.split(os.environ.get("TLS_LIBS", "-lssl -lcrypto"))
    json_cflags = shlex.split(
        os.environ.get(
            "JSON_C_CFLAGS",
            subprocess.check_output(["pkg-config", "--cflags", "json-c"], text=True).strip(),
        )
    )
    json_libs = shlex.split(
        os.environ.get(
            "JSON_C_LIBS",
            subprocess.check_output(["pkg-config", "--libs", "json-c"], text=True).strip(),
        )
    )
    with tempfile.TemporaryDirectory(prefix="bt10-mumimo-test-") as tmp:
        cfile = Path(tmp) / "test_mumimo.c"
        binfile = Path(tmp) / "test_mumimo"
        cfile.write_text(src, encoding="utf-8")
        cmd = (
            cc
            + [
                "-std=gnu99",
                "-D_GNU_SOURCE",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-O2",
                f"-I{ROUTER}",
            ]
            + json_cflags
            + tls_cflags
            + extra_cflags
            + [str(cfile)]
            + json_libs
            + tls_libs
            + ["-o", str(binfile)]
        )
        subprocess.run(cmd, check=True)
        env = os.environ.copy()
        if any("address" in f for f in extra_cflags):
            env.setdefault("ASAN_OPTIONS", "detect_leaks=1:abort_on_error=1:halt_on_error=1")
            env.setdefault("UBSAN_OPTIONS", "print_stacktrace=1:halt_on_error=1")
        out = subprocess.check_output([str(binfile)], cwd=tmp, env=env, text=True)
        assert "PASS ALL BT10 MU-MIMO sync tests" in out, out
        print(f"[{label}] {out.strip()}")


def main() -> int:
    verify_callsites()
    src = HARNESS_TEMPLATE.replace("/* CHECK_MUMIMO_SYNC */", extract_check_mumimo_sync())
    src = src.replace("/* SYNC_WORKER */", extract_sync_worker())
    modes = [("normal", [])]
    if os.environ.get("BT10_SKIP_ASAN", "0") != "1":
        modes.append(("asan+ubsan", ["-fsanitize=address,undefined", "-fno-omit-frame-pointer", "-g"]))
    for label, flags in modes:
        run_build_and_test(src, flags, label)
    return 0


if __name__ == "__main__":
    sys.exit(main())
