#!/usr/bin/env python3
"""Run the BT10 radio startup and cfgsync branches with host-side test doubles."""

import argparse
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import subprocess
import tempfile


ROUTER = Path(__file__).resolve().parents[1] / 'asuswrt/release/src/router'


def fragment(name, start, end, after=''):
    text = (ROUTER / name).read_text(encoding='latin1')
    pos = text.index(start, text.index(after))
    return text[pos:text.index(end, pos)]


def production(lib=None):
    defaults = (ROUTER / 'shared/defaults.c').read_text(encoding='latin1')
    keys = ['wl0_chanspec', 'wl1_chanspec', 'wl2_chanspec', 'wl0_bw', 'wl1_bw', 'wl2_bw',
            'smart_haul_enable', 'smarthaul_enable', 'bt10_bh_qos', 'acs_version',
            'qos_enable', 'qos_type', 'qos_obw', 'qos_ibw', 'restore_defaults', 'nvramver']
    keys += ['bt10_radio_rev', 'wl0_acs_chan_dwell_time', 'wl0_acs_chan_flop_period',
             'wl0_acs_ci_scan_timer', 'wl0_acs_cs_scan_timer', 'wl0_acs_ci_scan_timeout',
             'wl0_acs_ignore_txfail', 'wl0_acs_ignore_txfail_on_far_sta',
             'wl0_acs_bgdfs_enab', 'wl0_acs_bgdfs_ahead', 'wl0_acs_boot_only',
             'wl1_acs_chan_dwell_time', 'wl1_acs_chan_flop_period',
             'wl1_acs_ci_scan_timer', 'wl1_acs_cs_scan_timer', 'wl1_acs_ci_scan_timeout',
             'wl1_acs_ignore_txfail', 'wl1_acs_ignore_txfail_on_far_sta',
             'wl1_acs_bgdfs_enab', 'wl1_acs_bgdfs_ahead', 'wl1_acs_boot_only',
             'wl2_acs_cs_scan_timer', 'wl2_acs_ci_scan_timeout', 'wl2_acs_ignore_txfail',
             'wl2_acs_bgdfs_enab', 'wl2_acs_bgdfs_ahead', 'wl2_acs_boot_only',
             'wl0_dtim', 'wl0_wme_apsd', 'wl0_frameburst', 'wl0_mbo_enable',
             'wl1_dtim', 'wl1_wme_apsd', 'wl1_frameburst', 'wl1_mbo_enable']
    # Ignore the earlier non-Broadcom bandwidth profile.
    bcm = defaults[defaults.index('{ "wl_nmode_x"'):]
    entries = [re.search(r'\{ "' + key + r'", (.*?), CKN_',
                         bcm if key.endswith('_bw') else defaults).group(1) for key in keys]
    if lib:
        # Test the same upgrade paths with actual ARM router_defaults when supplied.
        reader = runpy.run_path(str(Path(__file__).with_name('test-bt10-defaults.py')))
        reader['EXPECTED'].update(dict.fromkeys(keys))
        actual = reader['factory_defaults'](lib.read_bytes())
        entries = [json.dumps(actual[key]) for key in keys]
    return {
        'VERSION': fragment('shared/shared.h', '#define RTCONFIG_NVRAM_VER ', '\n'),
        'RESTORE_FLAG': fragment('rc/init.c', '#define RESTORE_DEFAULTS()', '\n\n'),
        'DEFAULTS': ''.join('{"%s", %s},\n' % pair for pair in zip(keys, entries)),
        'RESTORE': fragment('rc/init.c', '/* Restore defaults */', '#ifdef RTCONFIG_TCODE'),
        'BANDS': fragment('shared/shared.h', 'enum wl_band_id {', '\n};') + '\n};',
        'ADTBW': fragment('rc/init.c', '#if defined(BT10) && defined(RTCONFIG_AMAS_ADTBW)',
                          '\n\n', 'int init_nvram2(void)'),
        'ACS_LIST': fragment('rc/sysdeps/init-broadcom.c', '#ifdef GT10', '/* default activate',
                             'void set_acs_ifnames()'),
        'ACS_START': fragment('rc/services.c', 'int no_need_acsd()', '\n}\n#endif', 'stop_acsd(void)') + '\n}',
        'COUNT': fragment('rc/watchdog.c', '#define CFGSYNC_RESTART_MAX_COUNT', '#endif'),
        'WATCHDOG': fragment('rc/watchdog.c', 'void cfgsync_check()', '#endif /* RTCONFIG_CFGSYNC */'),
    }


HARNESS = r"""
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#define BT10 1
#define BT10_DEFAULT(bt10, other) bt10
#define RTCONFIG_AMAS 1
#define RTCONFIG_AMAS_ADTBW 1
#define RTCONFIG_BCMWL6 1
#define RTCONFIG_HND_ROUTER_AX 1
#define RTCONFIG_PROXYSTA 1
#define RTCONFIG_SW_HW_AUTH 1
#define RTCONFIG_AVBLCHAN 1
#define _dprintf(...) ((void)0)
#define logmessage(...) (++logs)
#define safe_atoi atoi
static int logs, used, fail_write, set_writes;
static char keys[128][64], values[128][128];
static int index_of(const char *key) {
    for (int i = 0; i < used; ++i) if (!strcmp(keys[i], key)) return i;
    return used;
}
static char *nvram_get(const char *key) {
    int i = index_of(key);
    return i < used ? values[i] : NULL;
}
static int nvram_set(const char *key, const char *val) {
    int i = index_of(key);
    if (fail_write) return -1;
    assert(i < 128 && strlen(key) < 64 && strlen(val) < 128);
    if (i == used) strcpy(keys[used++], key);
    strcpy(values[i], val);
    ++set_writes;
    return 0;
}
static int nvram_set_int(const char *key, int val) {
    char s[16];
    snprintf(s, sizeof(s), "%d", val);
    return nvram_set(key, s);
}
#define nvram_safe_get(k) (nvram_get(k) ?: "")
#define nvram_match(k,v) (!strcmp(nvram_safe_get(k), v))
#define nvram_get_int(k) atoi(nvram_safe_get(k))
#define nvram_unset(k) nvram_set(k,"")
#include "bt10_onboarding.h"
/* BANDS */
/* VERSION */
/* RESTORE_FLAG */
static void restore(int restore_defaults) {
    int skiplan = 0;
    struct tuple { const char *name, *value; } *t, router_defaults[] = {
        /* DEFAULTS */
        {NULL, NULL}
    };
    /* RESTORE */
}
static void init_unit(void) {
    /* ADTBW */
}
static int proxy, psta, eligible;
#define dpsta_mode() 0
#define dpsr_mode() proxy
#define rp_mode() 0
#define psta_exist() psta
#define is_psr(unit) proxy
#define add_interface_for_acsd(unit) eligible
#define wl_ioctl(ifname,op,ptr,len) (*(ptr) = (ifname)[2] - '0')
#define strcat_r(prefix,key,tmp) strcat(strcpy(tmp,prefix),key)
static size_t fake_strlcpy(char *dst, const char *src, size_t n) {
    size_t len = strlen(src);
    if (n) {
        size_t copy = len < n - 1 ? len : n - 1;
        memcpy(dst, src, copy);
        dst[copy] = '\0';
    }
    return len;
}
#undef strlcpy
#define strlcpy fake_strlcpy
#define MAX_NVPARSE 16
#define foreach(word,wordlist,next) \
    for (next = &wordlist[strspn(wordlist, " ")], \
            strncpy(word, next, sizeof(word)), \
            word[sizeof(word) - 1] = '\0', \
            word[strcspn(word, " ")] = '\0', \
            next = strchr(next, ' '); \
            strlen(word); \
            next = next ? &next[strspn(next, " ")] : "", \
            strncpy(word, next, sizeof(word)), \
            word[sizeof(word) - 1] = '\0', \
            word[strcspn(word, " ")] = '\0', \
            next = strchr(next, ' '))
static int fake_num_wl_if = 3;
static int num_of_wl_if(void) { return fake_num_wl_if; }
static int get_ifname_unit(const char *ifname, int *unit, int *subunit) {
    if (unit) *unit = -1;
    if (subunit) *subunit = -1;
    if (!ifname || strncmp(ifname, "wl", 2) || ifname[2] < '0' || ifname[2] > '9') return -1;
    char *end = NULL;
    long u = strtol(ifname + 2, &end, 10);
    if (!end || u < 0 || u >= MAX_NVPARSE) return -1;
    if (unit) *unit = (int)u;
    if (*end == '.') {
        char *sub_end = NULL;
        long sub = strtol(end + 1, &sub_end, 10);
        if (!sub_end || sub_end == end + 1 || *sub_end != '\0' || sub < 0) return -1;
        if (subunit) *subunit = (int)sub;
        return 0;
    }
    return *end == '\0' ? 0 : -1;
}
#define init_cfg_excl(...) ((void)0)
static void collect(void) {
    char word[64], *next, prefix[32], tmp[128], tmp2[128], wlvif[16], *cfg_excl;
    char acs_ifnames[64] = "", acs_ifnames2[128] = "";
    int unit, ifnum = 0;
    /* ACS_LIST */
    assert(ifnum == 3);
}
static int restore_defaults_g, stops, starts, status, reset_exclusions;
#define stop_acsd() (++stops)
#define reset_exclvalid() (++reset_exclusions)
static int eval(const char *path) {
    assert(!strcmp(path, "/usr/sbin/acsd2"));
    ++starts;
    return status;
}
/* ACS_START */
static int client = 1, file_pid = 42, restarts;
#define pids(name) (!strcmp(name,"cfg_client") ? client : 1)
#define f_exists(path) (file_pid != 0)
#define repeater_mode() 0
#define mediabridge_mode() 0
#define psr_mode() 0
#define is_router_mode() 0
#define access_point_mode() 0
#define AMAS_RE 1
#define AMAS_CAP 2
#define LAN_STATE_CONNECTED 2
#define getAmasSupportMode() AMAS_RE
#define notify_rc_and_wait_2min(name) (++restarts)
pid_t get_pid_by_process_name(char *name) {
    assert(!strcmp(name, "cfg_client"));
    return 42;
}
static int f_read_string(const char *path, char *buf, size_t len) {
    if (strcmp(path, "/var/run/cfg_client.pid")) return 0;
    return snprintf(buf, len, "%d", file_pid);
}
/* COUNT */
/* WATCHDOG */
static void check_profile(const char *steering, const char *shaping) {
    assert(nvram_match("smarthaul_enable",steering));
    assert(nvram_match("bt10_bh_qos",shaping));
}
static void test_upgrade(void) {
    // Empty NVRAM and explicit factory resets both use the new defaults.
    restore(RESTORE_DEFAULTS());
    check_profile("1","1");
    assert(nvram_match("nvramver","1") && nvram_match("restore_defaults","0"));
    assert(nvram_match("smart_haul_enable","0"));
    assert(nvram_match("qos_enable","1") && nvram_match("qos_type","1"));
    assert(nvram_match("wl0_wme_apsd","on") && nvram_match("wl1_dtim","1"));
    assert(nvram_match("wl0_acs_ci_scan_timer","20") && nvram_match("wl1_acs_ci_scan_timer","20"));
    assert(nvram_match("wl0_acs_ignore_txfail","1") && nvram_match("wl1_acs_ignore_txfail","1") && nvram_match("wl2_acs_ignore_txfail","1"));
    assert(nvram_match("wl0_acs_cs_scan_timer","0") && nvram_match("wl1_acs_cs_scan_timer","0") && nvram_match("wl2_acs_cs_scan_timer","0"));
    assert(nvram_match("wl0_acs_ci_scan_timeout","0") && nvram_match("wl1_acs_ci_scan_timeout","0") && nvram_match("wl2_acs_ci_scan_timeout","0"));
    assert(nvram_match("wl0_acs_bgdfs_enab","0") && nvram_match("wl1_acs_bgdfs_enab","0") && nvram_match("wl2_acs_bgdfs_enab","0"));
    assert(nvram_match("wl0_acs_bgdfs_ahead","0") && nvram_match("wl1_acs_bgdfs_ahead","0") && nvram_match("wl2_acs_bgdfs_ahead","0"));
    assert(nvram_match("wl0_acs_boot_only","1") && nvram_match("wl1_acs_boot_only","1") && nvram_match("wl2_acs_boot_only","1"));
    for (int i=0;i<5;i++) {
        used=0;
        nvram_set("wl0_chanspec",i==1?"6g37/320-2":"0");
        nvram_set("wl0_wme_apsd","off"); nvram_set("wl0_frameburst","off");
        nvram_set("wl0_mbo_enable","1"); nvram_set("wl0_dtim",i==2?"2":"3");
        nvram_set("wl0_acs_chan_dwell_time","70");
        nvram_set("wl0_acs_ignore_txfail","1");
        if (i==2) nvram_set("wl0_acs_ci_scan_timer","18");
        if (i==3) nvram_set("bt10_radio_rev","0");
        if (i==4) nvram_set("acs_disable","1");
        nvram_set("wl1_wme_apsd","off"); nvram_set("wl1_frameburst","on");
        nvram_set("wl1_dtim","3"); nvram_set("wl1_mbo_enable","1");
        nvram_set("wl2_dtim","2"); nvram_set("qos_enable","0");
        restore(0);
        assert(nvram_match("wl0_wme_apsd",i==2||i==3?"off":"on"));
        assert(nvram_match("wl0_dtim",i==2?"2":i==3?"3":"1"));
        assert(nvram_match("wl1_wme_apsd","off") && nvram_match("wl1_dtim","3"));
        assert(nvram_match("wl2_dtim","2") && nvram_match("qos_enable","0"));
        assert(nvram_match("wl0_acs_chan_dwell_time",i?"70":"300"));
        assert(nvram_match("wl0_acs_ignore_txfail",i?"1":"0"));
        assert(nvram_match("wl0_chanspec",i==1?"6g37/320-2":"0"));
        nvram_set("wl0_wme_apsd","off"); nvram_set("wl0_dtim","3");
        restore(0);
        assert(nvram_match("wl0_wme_apsd","off") && nvram_match("wl0_dtim","3"));
    }
    // .3 has neither switch. .4 can have an explicit zero or one for Smart Haul.
    const char *old[] = {NULL, "0", "1"};
    for (int i = 0; i < 3; i++) {
        used = 0;
        nvram_set("nvramver","1"); nvram_set("restore_defaults","0");
        nvram_set("wl0_chanspec","6g37/320-1"); nvram_set("wl1_chanspec","48/160");
        nvram_set("wl2_chanspec","6"); nvram_set("wl1_bw","3");
        nvram_set("qos_enable","0"); nvram_set("qos_type","2");
        nvram_set("qos_obw","10000"); nvram_set("qos_ibw","20000");
        nvram_set("smart_haul_enable",i ? "1" : "0");
        if (old[i]) nvram_set("smarthaul_enable",old[i]);
        assert(!RESTORE_DEFAULTS());
        restore(RESTORE_DEFAULTS());
        check_profile(old[i] ? old[i] : "1","1");
        assert(nvram_match("smart_haul_enable",i ? "1" : "0"));
        assert(nvram_match("wl0_chanspec","6g37/320-1") && nvram_match("wl1_chanspec","48/160"));
        assert(nvram_match("wl2_chanspec","6") && nvram_match("wl1_bw","3"));
        assert(nvram_match("qos_enable","0") && nvram_match("qos_type","2"));
        assert(nvram_match("qos_obw","10000") && nvram_match("qos_ibw","20000"));
        nvram_set("bt10_bh_qos","0");
        restore(RESTORE_DEFAULTS());
        check_profile(old[i] ? old[i] : "1","0");
    }
    nvram_set("smarthaul_enable","0"); nvram_set("restore_defaults","1");
    restore(RESTORE_DEFAULTS());
    check_profile("1","1");
    assert(nvram_match("smart_haul_enable","0"));
    assert(nvram_match("qos_enable","1") && nvram_match("qos_type","1"));
    assert(nvram_match("qos_obw","") && nvram_match("qos_ibw",""));
    used = 0;
}
static void test_radio(void) {
    nvram_set("wl_ifnames","wl2 wl1 wl0");
    nvram_set("wl2_nband","2"); nvram_set("wl1_nband","1"); nvram_set("wl0_nband","4");
    nvram_set("wl0_radio","1"); nvram_set("wl1_radio","1"); nvram_set("wl2_radio","1");
    nvram_set("wl0_mode","ap"); nvram_set("wl1_mode","ap"); nvram_set("wl2_mode","ap");
    nvram_set("wl0_chanspec","6g37/320-1"); nvram_set("wl1_chanspec","48/160");
    nvram_set("wl1_bw","3"); nvram_set("smarthaul_enable","1");
    restore(0); init_unit(); collect();
    assert(nvram_match("wl0_chanspec","6g37/320-1") && nvram_match("wl1_chanspec","48/160"));
    assert(nvram_match("wl1_bw","3") && nvram_match("smarthaul_enable","1"));
    assert(nvram_match("amas_adtbw_unit","1") && nvram_match("acs_ifnames",""));
    assert(start_acsd() == 0 && !starts);
    nvram_set("amas_adtbw_unit","0"); init_unit();
    assert(nvram_match("amas_adtbw_unit","0"));
    nvram_set("amas_adtbw_unit",""); fail_write = 1; init_unit(); fail_write = 0;
    assert(logs == 1 && nvram_match("amas_adtbw_unit",""));
    init_unit(); restore(1); collect();
    assert(nvram_match("amas_adtbw_unit","1") && nvram_match("acs_ifnames","wl1 wl0"));
    assert(nvram_match("wl0_bw","0") && nvram_match("wl1_bw","0"));
    assert(nvram_match("smart_haul_enable","0"));
    check_profile("1","1");
    nvram_set("x_Setting","0"); nvram_set("sw_mode","1"); bt10_prepare_ob_channel(); collect();
    assert(nvram_match("acs_ifnames","wl2 wl1 wl0"));
    nvram_set("x_Setting","1"); bt10_prepare_ob_channel(); collect();
    assert(nvram_match("acs_ifnames","wl1 wl0") && nvram_match("wl2_chanspec","11"));
    nvram_set("wl0_radio","0"); collect();
    assert(nvram_match("acs_ifnames","wl1"));
    nvram_set("wl0_radio","1"); nvram_set("wl1_chanspec","48/160"); collect();
    assert(nvram_match("acs_ifnames","wl0"));
    nvram_set("acs_disable","1"); start_acsd(); nvram_set("acs_disable","0");
    psta = 1; start_acsd(); psta = 0;
    restore_defaults_g = 1; start_acsd(); restore_defaults_g = 0;
    proxy = 1; nvram_set("re_mode","1"); nvram_set("channel_plan","4"); collect();
    assert(nvram_match("acs_ifnames",""));
    eligible = 1; collect(); assert(nvram_match("acs_ifnames","wl0.1"));
    start_acsd(); assert(!starts && !stops);
    nvram_set("amas_lanctrl_service_ready","1"); nvram_set("amas_bhctrl_service_ready","1");
    nvram_set("amas_misc_service_ready","1");
    const char *versions[] = {"2","1","","bad"};
    for (int i = 0; i < 4; i++) {
        nvram_set("acs_version", versions[i]);
        assert(start_acsd() == 0 && starts == i + 1 && nvram_match("acs_version", versions[i]));
    }
    status = 7;
    assert(start_acsd() == 7 && logs == 2 && starts == 5 && stops == 5 && reset_exclusions == 5);
    /* Verify bt10_acsd_guard tri-band runtime off-channel scan, TXFAIL & BGDFS full clamping
     * across acsd_ctrl unset (NULL), "", "2", and "0"; only "1" bypasses. */
    status = 0;
    const char *clamp_modes[] = {NULL, "", "2", "0"};
    for (int m = 0; m < 4; m++) {
        if (clamp_modes[m]) nvram_set("acsd_ctrl", clamp_modes[m]);
        else assert(nvram_get("acsd_ctrl") == NULL);
        nvram_set("wl0_acs_ignore_txfail","0"); nvram_set("wl1_acs_ignore_txfail",""); nvram_set("wl2_acs_ignore_txfail","2");
        nvram_set("wl0_acs_cs_scan_timer","900"); nvram_set("wl1_acs_cs_scan_timer","600"); nvram_set("wl2_acs_cs_scan_timer","1800");
        nvram_set("wl0_acs_ci_scan_timeout","300"); nvram_set("wl1_acs_ci_scan_timeout","3600"); nvram_set("wl2_acs_ci_scan_timeout","120");
        nvram_set("wl0_acs_bgdfs_enab","1"); nvram_set("wl1_acs_bgdfs_enab","1"); nvram_set("wl2_acs_bgdfs_enab","");
        nvram_set("wl0_acs_bgdfs_ahead","1"); nvram_set("wl1_acs_bgdfs_ahead","2"); nvram_set("wl2_acs_bgdfs_ahead","1");
        nvram_set("wl0_acs_boot_only","0"); nvram_set("wl1_acs_boot_only",""); nvram_set("wl2_acs_boot_only","2");
        assert(start_acsd() == 0 && logs == 2);
        assert(nvram_match("wl0_acs_ignore_txfail","1") && nvram_match("wl1_acs_ignore_txfail","1") && nvram_match("wl2_acs_ignore_txfail","1"));
        assert(nvram_match("wl0_acs_cs_scan_timer","0") && nvram_match("wl1_acs_cs_scan_timer","0") && nvram_match("wl2_acs_cs_scan_timer","0"));
        assert(nvram_match("wl0_acs_ci_scan_timeout","0") && nvram_match("wl1_acs_ci_scan_timeout","0") && nvram_match("wl2_acs_ci_scan_timeout","0"));
        assert(nvram_match("wl0_acs_bgdfs_enab","0") && nvram_match("wl1_acs_bgdfs_enab","0") && nvram_match("wl2_acs_bgdfs_enab","0"));
        assert(nvram_match("wl0_acs_bgdfs_ahead","0") && nvram_match("wl1_acs_bgdfs_ahead","0") && nvram_match("wl2_acs_bgdfs_ahead","0"));
        assert(nvram_match("wl0_acs_boot_only","1") && nvram_match("wl1_acs_boot_only","1") && nvram_match("wl2_acs_boot_only","1"));
        /* Idempotent re-run must perform 0 nvram_set writes when already clamped. */
        int before_writes = set_writes;
        assert(start_acsd() == 0 && logs == 2 && set_writes == before_writes);
    }
    /* acsd_ctrl=1 must bypass bt10_acsd_guard completely */
    nvram_set("acsd_ctrl","1");
    nvram_set("wl0_acs_ignore_txfail","0");
    nvram_set("wl0_acs_cs_scan_timer","1800");
    nvram_set("wl0_acs_ci_scan_timeout","600");
    nvram_set("wl0_acs_bgdfs_enab","1");
    nvram_set("wl0_acs_bgdfs_ahead","1");
    nvram_set("wl0_acs_boot_only","0");
    int before_bypass = set_writes;
    assert(start_acsd() == 0 && logs == 2 && set_writes == before_bypass);
    assert(nvram_match("wl0_acs_ignore_txfail","0") && nvram_match("wl0_acs_cs_scan_timer","1800") && nvram_match("wl0_acs_ci_scan_timeout","600"));
    assert(nvram_match("wl0_acs_bgdfs_enab","1") && nvram_match("wl0_acs_bgdfs_ahead","1") && nvram_match("wl0_acs_boot_only","0"));
    nvram_set("acsd_ctrl","0");

    /* asus-2026.19 Stage 2: bt10_acsd_guard runs BEFORE no_need_acsd() (RE mode)
     * and dynamically enumerates wl_ifnames (zero u < 3 hardcoding) with dedup + fallback. */
    {
        /* 1. RE mode with no_need_acsd()==1 (acs_ifnames="" & re_mode=1): acsd2 NOT started,
         *    yet bt10_acsd_guard() still converges all bands in wl_ifnames (including 4th band wl3)! */
        int starts_before = starts, stops_before = stops;
        nvram_set("re_mode", "1");
        nvram_set("acs_ifnames", "");
        nvram_set("wl_ifnames", "wl0 wl1 wl2 wl3 wl0.1");
        nvram_set("wl0_acs_cs_scan_timer", "900"); nvram_set("wl0_acs_ci_scan_timeout", "300");
        nvram_set("wl0_acs_ignore_txfail", "0"); nvram_set("wl0_acs_bgdfs_enab", "1");
        nvram_set("wl0_acs_bgdfs_ahead", "1"); nvram_set("wl0_acs_boot_only", "0");
        nvram_set("wl3_acs_cs_scan_timer", "1800"); nvram_set("wl3_acs_ci_scan_timeout", "600");
        nvram_set("wl3_acs_ignore_txfail", "0"); nvram_set("wl3_acs_bgdfs_enab", "1");
        nvram_set("wl3_acs_bgdfs_ahead", "1"); nvram_set("wl3_acs_boot_only", "0");
        assert(no_need_acsd() == 1);
        assert(start_acsd() == 0 && starts == starts_before && stops == stops_before);
        assert(nvram_match("wl0_acs_cs_scan_timer", "0") && nvram_match("wl0_acs_ci_scan_timeout", "0") &&
               nvram_match("wl0_acs_ignore_txfail", "1") && nvram_match("wl0_acs_bgdfs_enab", "0") &&
               nvram_match("wl0_acs_bgdfs_ahead", "0") && nvram_match("wl0_acs_boot_only", "1"));
        assert(nvram_match("wl3_acs_cs_scan_timer", "0") && nvram_match("wl3_acs_ci_scan_timeout", "0") &&
               nvram_match("wl3_acs_ignore_txfail", "1") && nvram_match("wl3_acs_bgdfs_enab", "0") &&
               nvram_match("wl3_acs_bgdfs_ahead", "0") && nvram_match("wl3_acs_boot_only", "1"));
        int writes_idem = set_writes;
        assert(start_acsd() == 0 && set_writes == writes_idem);

        /* 2. Duplicate/non-contiguous wl_ifnames ("wl0 wl0.1 wl2"): deduplicates unit 0 and skips wl1 */
        nvram_set("wl_ifnames", "wl0 wl0.1 wl2");
        nvram_set("wl0_acs_boot_only", "0");
        nvram_set("wl1_acs_boot_only", "0");
        nvram_set("wl2_acs_boot_only", "0");
        int writes_dedup = set_writes;
        assert(start_acsd() == 0);
        assert(set_writes == writes_dedup + 2);
        assert(nvram_match("wl0_acs_boot_only", "1") && nvram_match("wl1_acs_boot_only", "0") &&
               nvram_match("wl2_acs_boot_only", "1"));

        /* 3. Empty wl_ifnames falls back to num_of_wl_if() (e.g. 4 units) */
        nvram_set("wl_ifnames", "");
        fake_num_wl_if = 4;
        nvram_set("wl1_acs_boot_only", "0");
        nvram_set("wl3_acs_boot_only", "0");
        assert(start_acsd() == 0);
        assert(nvram_match("wl1_acs_boot_only", "1") && nvram_match("wl3_acs_boot_only", "1"));

        /* 4. [P1-2] restore_defaults_g (C global) AND restore_defaults (NVRAM) bypass bt10_acsd_guard completely */
        nvram_set("wl_ifnames", "wl0 wl1 wl2");
        nvram_set("wl0_acs_boot_only", "0");
        restore_defaults_g = 1;
        int writes_rd = set_writes;
        assert(start_acsd() == 0 && set_writes == writes_rd && nvram_match("wl0_acs_boot_only", "0"));
        restore_defaults_g = 0;
        nvram_set("restore_defaults", "1");
        writes_rd = set_writes;
        assert(start_acsd() == 0 && set_writes == writes_rd && nvram_match("wl0_acs_boot_only", "0"));
        nvram_set("restore_defaults", "0");
        /* Confirm non-existent restore_defaults_g NVRAM key alone does NOT suppress guard */
        nvram_set("restore_defaults_g", "1");
        assert(start_acsd() == 0 && nvram_match("wl0_acs_boot_only", "1"));
        nvram_set("restore_defaults_g", "0");
        nvram_set("wl_ifnames", "wl2 wl1 wl0");
    }
}
static void test_sync(void) {
    nvram_set("w_Setting","1"); nvram_set("lan_state_t","2");
    for (int i = 0; i < 5; i++) {
        file_pid = 0; cfgsync_check(); file_pid = 21; cfgsync_check();
        assert(!restarts && cfgsync_restart_count == 2);
        file_pid = 42; cfgsync_check(); assert(!cfgsync_restart_count);
    }
    file_pid = 0; cfgsync_check(); cfgsync_check();
    nvram_set("cfg_pause","2"); cfgsync_check();
    assert(!cfgsync_restart_count && !restarts);
    cfgsync_check(); cfgsync_check(); assert(!restarts);
    cfgsync_check(); assert(restarts == 1 && !cfgsync_restart_count);
    client = 0; cfgsync_check(); assert(restarts == 2);
}
int main(void) {
    test_upgrade();
    test_radio();
    test_sync();
    puts("PASS BT10 Smart Haul/shaping factory and upgrade, onboarding, ACS admission and launch, ADTBW and cfgsync");
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lib', type=Path, help='use the built ARM libshared.so defaults')
    args = parser.parse_args()
    code = HARNESS
    for name, body in production(args.lib).items():
        code = code.replace('/* ' + name + ' */', body)
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / 'radio'
        subprocess.run([*shlex.split(os.environ.get('CC', 'cc')), '-std=gnu99',
                        '-Wall', '-Wextra', '-Werror', '-I', ROUTER / 'shared',
                        '-x', 'c', '-', '-o', binary], input=code, text=True, check=True)
        subprocess.run([*shlex.split(os.environ.get('RUNNER', '')), binary], check=True)


if __name__ == '__main__':
    main()
