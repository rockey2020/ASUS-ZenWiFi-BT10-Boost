#!/usr/bin/env python3
"""Offline regression checks for BT10 online update policy (Python 3, Linux, cc).

The isolated native test has no flash or network access requirements. It
compiles the same policy functions used by httpd and rc, substitutes in-memory
NVRAM, and simulates the proprietary ASUS download provider.
"""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

ROUTER = Path(__file__).resolve().parents[1] / 'asuswrt/release/src/router'
CC = shlex.split(os.environ.get('CC', 'cc'))


def function(path, signature):
    source = (ROUTER / path).read_text(encoding='latin1')
    start = source.index(signature + '(')
    return source[start:source.index('\n}', start) + 2] + '\n'


PRELUDE = r'''
#define _GNU_SOURCE
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "libasc.h"
#define ARRAY_SIZE(x) (sizeof(x) / sizeof((x)[0]))
enum { ASUS_NV_PP_1 = 1, ASUS_NV_PP_2 = 2 };
static int webapi_get_b(int id, char *key, size_t size) {
    return snprintf(key, size, "security%d", id);
}
static const char *keys[] = {"webs_update_enable", "webs_update_beta",
    "auto_upgrade", "webs_state_flag", "webs_state_dl", "security1", "security2"};
static unsigned values[ARRAY_SIZE(keys)], writes;
static unsigned index_for(const char *key) {
    for (unsigned i = 0; i < ARRAY_SIZE(keys); ++i)
        if (!strcmp(key, keys[i])) return i;
    assert(!"unrelated setting changed");
    return 0;
}
static int nvram_match(const char *key, const char *val) {
    assert(!strcmp(val, "0"));
    return !values[index_for(key)];
}
static void nvram_set(const char *key, const char *val) {
    assert(!strcmp(val, "0"));
    values[index_for(key)] = 0;
    ++writes;
}
#define strlcpy(dst, src, n) snprintf(dst, n, "%s", src)
'''

MAIN = r'''
int main(void) {
    for (unsigned mask = 0; mask < (1u << ARRAY_SIZE(keys)); mask++) {
        for (unsigned i = 0; i < ARRAY_SIZE(keys); ++i)
            values[i] = mask & (1u << i) ? (i == 3 ? 2 : 1) : 0;
        bt10_disable_online_updates();
        for (unsigned i = 0; i < ARRAY_SIZE(keys); ++i) assert(!values[i]);
        writes = 0;
        bt10_disable_online_updates();
        assert(!writes);
    }
    puts("PASS 128 combinations of restored and forced flags, repeated checks do not write");
    const char *blocked[] = {"webs_update", "webs_upgrade", "webs_note",
        "rollback_upgrade", "release_note", "revertfw_release_note", "revert_fw",
        "fw_check", "firmware_check_update", "firmware_webs_update"};
    const char *ops[] = {"", "start_", "stop_", "restart_"};
    for (unsigned i = 0; i < ARRAY_SIZE(blocked); ++i)
        for (unsigned j = 0; j < ARRAY_SIZE(ops); ++j) {
            char event[256];
            snprintf(event, sizeof(event), "%s%s 1", ops[j], blocked[i]);
            assert(bt10_update_service(event) && bt10_online_upgrade(event));
            snprintf(event, sizeof(event), "stop_upgrade; %s%s 1;start_upgrade", ops[j], blocked[i]);
            assert(bt10_update_service(event) && bt10_online_upgrade(event));
        }
    /* httpd must not accept generic flash commands. A validated local
       upload invokes the trusted upgrade handler directly. */
    assert(bt10_update_service("restart_upgrade"));
    assert(!bt10_online_upgrade("restart_upgrade"));
    assert(!bt10_online_upgrade("stop_upgrade;start_upgrade"));
    const char *allowed[] = {"restart_wan", "start_sig_check", "restart_wireless",
        "start_sbcore", "restart_singbox", "start_sbserver", "start_apps_update",
        "start_ahs", "restart_adguardhome", "start_vpnclient1"};
    for (unsigned i = 0; i < ARRAY_SIZE(allowed); ++i)
        assert(!bt10_online_upgrade(allowed[i]) && !bt10_update_service(allowed[i]));
    assert(bt10_update_setting("webs_update_enable") && bt10_update_setting("webs_update_beta"));
    assert(bt10_update_setting("security1") && bt10_update_setting("security2"));
    assert(!bt10_update_setting("sig_update_t") && !bt10_update_setting("lan_ipaddr"));
    puts("PASS online service batches rejected, local upgrade, network and app services retained");
    assert(curl_download_file(AHS, "fixture", "out") == LIBASC_CANNOT_GET_DL_PATH);
    assert(curl_download_file(SECURITY_DAEMON, "fixture", "out") == LIBASC_CANNOT_GET_DL_PATH);
    for (int f = TPVPN_GET_CONF; f <= NETWORKMAP_DB; ++f)
        assert(curl_download_file(f, "fixture", "out") == 100 + f);
    puts("PASS AHS/ASD downloads blocked, all VPN and network map calls reach provider");
}
'''

PROVIDER = r'''
#include <assert.h>
#include <string.h>
#include "libasc.h"
int curl_download_file(int feature, const char *url, const char *file) {
    assert(feature != AHS && feature != SECURITY_DAEMON);
    assert(!strcmp(url,"fixture") && !strcmp(file,"out"));
    return 100 + feature;
}
'''


def main():
    sources = [
        ('rc/init.c', 'void bt10_disable_online_updates'),
        ('rc/services.c', 'static int bt10_online_upgrade'),
        ('httpd/web.c', 'static int bt10_update_setting'),
        ('httpd/web.c', 'static int bt10_update_service'),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        provider = root / 'provider.so'
        lib = ROUTER / 'libasc'
        flags = [*CC, '-Wall', '-Wextra', '-Werror', '-std=gnu99', '-I', lib]
        (root / 'provider.c').write_text(PROVIDER)
        (root / 'check.c').write_text(PRELUDE + ''.join(function(*s) for s in sources) + MAIN)
        subprocess.run([*flags, '-fPIC', '-shared', root / 'provider.c', '-o', provider], check=True)
        subprocess.run([*flags, f'-DBT10_ASC_PROVIDER="{provider}"', lib / 'bt10/download.c',
                        root / 'check.c', '-ldl', '-o', root / 'check'], check=True)
        subprocess.run([root / 'check'], check=True)


if __name__ == '__main__':
    main()
