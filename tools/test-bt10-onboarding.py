#!/usr/bin/env python3
"""Exercise the BT10 temporary 2.4 GHz channel across setup and reboot."""

import os
from pathlib import Path
import shlex
import subprocess
import tempfile


ROUTER = Path(__file__).resolve().parents[1] / 'asuswrt/release/src/router'
HARNESS = r'''
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static struct field { const char *name, *initial, *value; } fields[] = {
    { "sw_mode", "1", NULL }, { "x_Setting", "0", NULL },
    { "cfg_master", "0", NULL }, { "cfg_group", "", NULL },
    { "re_mode", "0", NULL }, { "wl2_radio", "1", NULL },
    { "wl2_mode", "ap", NULL }, { "wl2_bw", "1", NULL },
    { "wl2_chanspec", "11", NULL }, { "bt10_ob_auto", "", NULL }
};
static const char *fail;
static struct field *field(const char *name) {
    for (size_t i = 0; i < sizeof(fields)/sizeof(*fields); ++i)
        if (!strcmp(name, fields[i].name)) return &fields[i];
    abort();
}
static void reset(void) {
    fail = NULL;
    for (size_t i = 0; i < sizeof(fields)/sizeof(*fields); ++i)
        fields[i].value = fields[i].initial;
}
#define nvram_safe_get(k) field(k)->value
#define nvram_match(k, v) (!strcmp(nvram_safe_get(k), (v)))
#define nvram_get_int(k) atoi(nvram_safe_get(k))
static int nvram_set(const char *name, const char *value) {
    assert(!strcmp(name, "bt10_ob_auto") || !strcmp(name, "wl2_chanspec"));
    if (fail && !strcmp(fail, name)) return -1;
    field(name)->value = value;
    return 0;
}
#define nvram_unset(k) nvram_set(k, "")
#include "bt10_onboarding.h"

static void check(const char *channel, const char *owned) {
    assert(nvram_match("wl2_chanspec", channel));
    assert(nvram_match("bt10_ob_auto", owned));
}
static void candidate(void) {
    reset();
    bt10_prepare_ob_channel();
    check("0", "1");
    bt10_prepare_ob_channel();
    check("0", "1");
}
int main(void) {
    const char *excluded[][2] = {
        {"x_Setting", "1"}, {"sw_mode", "3"}, {"re_mode", "1"},
        {"cfg_master", "1"}, {"cfg_group", "mesh"}, {"wl2_radio", "0"},
        {"wl2_mode", "sta"}, {"wl2_bw", "0"}
    };
    for (size_t i = 0; i < sizeof(excluded)/sizeof(*excluded); ++i) {
        reset();
        field(excluded[i][0])->value = excluded[i][1];
        bt10_prepare_ob_channel();
        check("11", "");
    }
    candidate();
    field("x_Setting")->value = "1";
    bt10_finish_ob_channel(0);
    check("11", "");
    bt10_prepare_ob_channel();
    check("11", "");

    /* Reboot after an interrupted first-run commit. */
    candidate();
    field("x_Setting")->value = "1";
    bt10_prepare_ob_channel();
    check("11", "");

    /* An AiMesh node must take its settings from its controller. */
    candidate();
    field("sw_mode")->value = "3";
    field("re_mode")->value = "1";
    field("x_Setting")->value = "1";
    bt10_prepare_ob_channel();
    check("0", "");

    const char *channels[] = {"0", "6", "11"};
    for (size_t i = 0; i < sizeof(channels)/sizeof(*channels); ++i) {
        candidate();
        field("wl2_chanspec")->value = channels[i];
        field("x_Setting")->value = "1";
        bt10_finish_ob_channel(1);
        check(channels[i], "");
        bt10_prepare_ob_channel();
        check(channels[i], "");
    }
    candidate();
    field("wl2_bw")->value = "0";
    field("x_Setting")->value = "1";
    bt10_finish_ob_channel(0);
    check("0", "");

    reset();
    fail = "bt10_ob_auto";
    bt10_prepare_ob_channel();
    check("11", "");
    fail = "wl2_chanspec";
    bt10_prepare_ob_channel();
    check("11", "");
    candidate();
    field("x_Setting")->value = "1";
    fail = "wl2_chanspec";
    bt10_finish_ob_channel(0);
    check("0", "1");
    fail = NULL;
    bt10_prepare_ob_channel();
    check("11", "");
    puts("PASS BT10 onboarding, QIS, reboot, existing channels, RE and failed writes");
}
'''


def main():
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / 'onboarding'
        subprocess.run([*shlex.split(os.environ.get('CC', 'cc')), '-std=c99',
                        '-Wall', '-Wextra', '-Werror', '-I', ROUTER / 'shared',
                        '-x', 'c', '-', '-o', binary], input=HARNESS, text=True, check=True)
        subprocess.run([*shlex.split(os.environ.get('RUNNER', '')), binary], check=True)


if __name__ == '__main__':
    main()
