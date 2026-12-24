#!/usr/bin/env python3
"""Compile the production service hooks with an offline launcher and NVRAM."""
from pathlib import Path
import os
import shlex
import subprocess
import tempfile

rc = Path(__file__).resolve().parents[1] / 'asuswrt/release/src/router/rc'
services = (rc / 'services.c').read_text(encoding='latin1')
lan = (rc / 'lan.c').read_text(encoding='latin1')


def body(text, name):
    first = text.index(name + '(void)\n{')
    return text[first:text.index('\n}', first)]


for text, up, down in [(services, 'start_services', 'stop_services'),
                       (lan, 'start_lan_wl', 'stop_lan_wl'), (lan, 'start_lan', 'stop_lan')]:
    assert '#ifdef BT10\n\tstart_bt10_bh_qos();\n#endif' in body(text, up)
    assert '#ifdef BT10\n\tstop_bt10_bh_qos();\n#endif' in body(text, down)
assert body(lan, 'start_lan_wl').index('post_start_lan_wl();') < body(lan, 'start_lan_wl').index('start_bt10_bh_qos();')
assert body(lan, 'stop_lan_wl').index('stop_bt10_bh_qos();') < body(lan, 'stop_lan_wl').index('eval("ebtables"')
assert 'tools/bt10-backhaul-qos.sh $(INSTALLDIR)/usr/sbin/bt10-backhaul-qos' in (rc / 'Makefile').read_text()
assert 'check_bt10_bh_qos();' in (rc / 'watchdog.c').read_text(encoding='latin1')
assert 'bt10-bhd $(INSTALLDIR)/usr/sbin/bt10-bhd' in (rc / 'Makefile').read_text()
hooks = services[services.index('void check_bt10_bh_qos(void)'):services.index('\n#endif', services.index('void stop_bt10_bh_qos(void)'))]
source = r"""
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <sys/types.h>
static int recovery, recovered, enabled, maintenance, worker, paused, suspended, starts, stops, failure, warnings;
#define logmessage(...) ((void)++warnings)
static int nvram_match(const char *key, const char *value)
{
    assert(strcmp(value, "1") == 0);
    if (!strcmp(key, "no_service")) return maintenance;
    assert(!strcmp(key, "bt10_bh_qos"));
    return enabled;
}
static int f_exists(const char *path)
{
    if (!strcmp(path, "/var/run/bt10-backhaul-qos.recover")) return recovery;
    if (!strcmp(path, "/var/run/bt10-backhaul-qos.suspend")) return suspended;
    assert(!strcmp(path, "/var/run/bt10-backhaul-qos.paused"));
    return paused;
}
static void unlink(const char *path) {
    assert(strstr(path,".suspend")); suspended=0;
}
static void f_write_string(const char *path, const char *v, int a, int b) {
    assert(strstr(path,".suspend") && !strcmp(v,"1") && !a && b==0600);
    suspended=1;
}
static int pids(const char *name) { assert(!strcmp(name,"bt10-bhd")); return worker; }
static int _eval(char *const args[], const char *out, int timeout, pid_t *pid)
{
    assert(!strcmp(args[0], "/usr/sbin/bt10-backhaul-qos") && !args[2] && !out);
    if (!strcmp(args[1], "auto")) {
        assert(pid && timeout == 0);
        starts++;
    } else if (!strcmp(args[1], "recover")) {
        assert(pid && !timeout); recovered++;
    } else {
        assert(!strcmp(args[1], "shutdown") && !pid && timeout > 0 && timeout <= 10);
        stops++;
    }
    return failure;
}
""" + hooks + r"""
int main(void)
{
    start_bt10_bh_qos();
    enabled=maintenance=1; start_bt10_bh_qos();
    maintenance=0; paused=1; start_bt10_bh_qos();
    assert(!starts);
    paused=0; start_bt10_bh_qos(); /* CAP and RE share this hook */
    worker=1; check_bt10_bh_qos(); assert(starts==1);
    worker=0; check_bt10_bh_qos(); assert(starts==2); /* recovery */
    stop_bt10_bh_qos(); check_bt10_bh_qos();
    assert(stops==1 && starts==2 && suspended);
    recovery=1; check_bt10_bh_qos(); assert(recovered==1 && starts==2);
    recovery=0; start_bt10_bh_qos(); assert(!suspended && starts==3);
    enabled=0; stop_bt10_bh_qos(); assert(stops==2);
    failure=enabled=1; start_bt10_bh_qos(); stop_bt10_bh_qos();
    assert(warnings==2);
    puts("PASS BT10 CAP/RE, opt-out, pause, recovery, LAN/service/radio restart and bounded cleanup");
    return 0;
}
"""
with tempfile.TemporaryDirectory() as tmp:
    cc = shlex.split(os.getenv('CC', 'cc'))
    runner = shlex.split(os.getenv('RUNNER', ''))
    subprocess.run(cc + ['-std=gnu99', '-Wall', '-Wextra', '-Werror', '-x', 'c',
                         '-', '-o', 'hooks'], cwd=tmp, input=source, text=True, check=True)
    subprocess.run(runner + ['./hooks'], cwd=tmp, check=True)
