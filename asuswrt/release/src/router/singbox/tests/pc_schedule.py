#!/usr/bin/env python3
"""Exercise the ASUS NVRAM schedule parser and firewall writer without hardware."""
from itertools import product
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

ROUTER = Path(__file__).resolve().parents[2]
ACTIVE = "02:00:00:00:00:44"
IDLE = "02:00:00:00:00:55"


def piece(source, first, end):
    offset = source.index(first)
    return source[offset:source.index(end, offset)] + "\n"


def build(exe):
    sched = (ROUTER / "shared/sched_v2.c").read_text()
    shutils = (ROUTER / "shared/shutils.h").read_text()
    pc = (ROUTER / "rc/pc.c").read_text()
    code = r"""
#include <time.h>
#include <stdio.h>
#include <stdlib.h>
#include <errno.h>
#include <string.h>
#include <net/if.h>
#include "sched_v2.h"
#define BT10
#define RTCONFIG_PC_REWARD
#define RTCONFIG_PC_SCHED_V3
#define RTCONFIG_SCHED_V2
#define _dprintf(...) ((void)0)
#undef SCHED_DBG
#define SCHED_DBG(...) ((void)0)
#define DAYS_PARAM " --kerneltz --weekdays "
#include "pc.h"
#define safe_atoi(s) atoi(s)
#define nvram_get_int(k) 0
#define nvram_safe_get(k) getenv(k)
#define strlcpy(d,s,n) snprintf(d,n,"%s",s)
#define isValidMacAddress(mac) (strlen(mac)==17)
static int get_char_count(const char *s, int c) {
    int n=0;
    for (; *s; ++s) n += *s==c;
    return n;
}
"""
    for name in ("foreach_60", "foreach_62_keep_empty_string"):
        code += piece(shutils, "#define " + name + "(", "\n\n")
    code += piece(sched, "static int strtonl(", "static int time_to_minute(")
    code += piece(sched, "void free_sched_v2_list(", "static char *convert_v1_str_to_v2(")
    for first, end in (
        ("pc_event_s *initial_event(", "pc_event_s *get_event_list("),
        ("pc_event_s *cp_event(", "void print_event_list("),
        ("pc_s *initial_pc(", "int is_same_event_list("),
        ("char *get_pc_date_str(", "\n#if 1"),
        ("pc_event_s *get_event_list_by_sched_v2(", "\n#else\nstatic int weekday_rotate"),
        ("pc_s *get_all_pc_list(", "void print_pc_list("),
        ("pc_s *match_enabled_pc_list(", "pc_s *match_day_pc_list("),
        ("void config_daytime_string(", "\n#else\n// Parental Control:")
    ):
        code += piece(pc, first, end)
    code += r"""
int main(void) {
    pc_s *devices=NULL;
    get_all_pc_list(&devices);
    config_daytime_string(devices,stdout,"br0","ACCEPT","DROP",
                          atoi(getenv("INET6")) ? PC_FILTER_IPV6 : 0);
    free_pc_list(&devices);
}
"""
    subprocess.run([*shlex.split(os.getenv("CC", "cc")), "-O2", "-I", ROUTER / "rc",
                    "-iquote", ROUTER / "shared", "-x", "c", "-", "-o", exe],
                   input=code, text=True, check=True)


def verify(exe, schedule, idle, reverse, ipv6):
    def pair(left, right):
        return ">".join((right, left) if reverse else (left, right))

    env = dict(os.environ, INET6=str(ipv6), MULTIFILTER_ENABLE="1>1",
               MULTIFILTER_DEVICENAME=pair("tablet", "phone"),
               MULTIFILTER_MAC=pair(ACTIVE, IDLE),
               MULTIFILTER_MACFILTER_DAYTIME_V2=pair(schedule, idle))
    output = subprocess.check_output([*shlex.split(os.getenv("PC_TEST_RUNNER", "")), exe],
                                     text=True, env=env)
    rules = [line for line in output.splitlines() if line.startswith("-A PControls")]
    assert rules and all(ACTIVE in rule and IDLE not in rule for rule in rules), (env["MULTIFILTER_MACFILTER_DAYTIME_V2"], output)
    if schedule.startswith("M"):
        assert rules[-1].endswith(ACTIVE + " -j DROP"), output
        assert all(rule.endswith("-j ACCEPT") for rule in rules[:-1]) and len(rules) > 1, output
    else:
        assert all("-m time" in rule and rule.endswith("-j DROP") for rule in rules), output
    if schedule == "W14023000600":
        assert "Sat" in output and "Sun" in output, output


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        binary = Path(work) / "schedule"
        build(binary)
        # W0 is the default new client schedule from ParentalControl.asp.
        enabled = ("M17F00002400", "M13E21000700", "W17F00002400", "W14023000600")
        inactive = ("W03E21000700<W04122000800", "M07F00002400", "")
        for case in product(enabled, inactive, (False, True), (0, 1)):
            verify(binary, *case)
    print("PASS 48 ASUS schedule combinations, both device orders, disabled periods and Saturday rollover")
