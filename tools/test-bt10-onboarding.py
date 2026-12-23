#!/usr/bin/env python3
"""Exercise the BT10 temporary 2.4 GHz channel across setup and reboot."""

import os
from pathlib import Path
import shlex
import subprocess
import tempfile


ROUTER = Path(__file__).resolve().parents[1] / 'asuswrt/release/src/router'


def web_apply():
    """Use httpd's actual prefix writer, first-run checks and commit branch."""
    web = (ROUTER / 'httpd/web.c').read_text(encoding='latin1')
    writer = web.index('static\nint nvram_check_and_set_for_prefix(')
    finish = web.index('\t\tif (nvram_match("bt10_ob_auto", "1"))', web.index('int validate_apply('))
    retry = web.index('\tif (!nvram_modified && nvram_match("bt10_ob_auto",', web.index('int validate_apply('))
    commit = web.index('\t\thttpd_nvram_commit();', finish)
    return (web[writer:web.index('\n}', writer) + 2] + r'''
static int apply(struct form *root) {
    int nvram_modified = !errors;  /* identical retry has no new changes */
''' + web[retry:web.index('\n#endif', retry)] + r'''
    if (nvram_modified) {
''' + web[finish:web.index('\n#endif\n\t\tif (nvram_modified_wl)', finish)] + '\n' +
            web[commit:web.index('handle_nvram_modify_log(', commit)] + 'return nvram_modified;\n}\n')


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
static int failed_deletes, ignored_deletes, blocked, commits, errors;
static struct field *field(const char *name) {
    for (size_t i = 0; i < sizeof(fields)/sizeof(*fields); ++i)
        if (!strcmp(name, fields[i].name)) return &fields[i];
    abort();
}
static void reset(void) {
    fail = NULL;
    failed_deletes = ignored_deletes = blocked = commits = errors = 0;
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
static int nvram_unset(const char *name) {
    assert(!strcmp(name, "bt10_ob_auto"));
    if (failed_deletes) { --failed_deletes; return -1; }
    if (ignored_deletes) { --ignored_deletes; return 0; }
    return nvram_set(name, "");
}
#include "bt10_onboarding.h"

#define BT10 1
#define RTCONFIG_AMAS 1
#define RTCONFIG_AMAS_CENTRAL_CONTROL 1
#define RTCONFIG_AMAS_CAP_CONFIG 1
struct form { char *direct, *unit, *subunit, *channel; };
static char *get_cgi_json(const char *key, struct form *form) {
    if (!strcmp(key, "wl2_chanspec")) return form->direct;
    if (!strcmp(key, "wl_unit")) return form->unit;
    if (!strcmp(key, "wl_subunit")) return form->subunit;
    if (!strcmp(key, "wl_chanspec")) return form->channel;
    if (!strcmp(key, "x_Setting")) return NULL;
    abort();
}
static struct nvram_tuple { const char *name; } router_defaults[] = {{"wl_chanspec"}, {NULL}};
#define nvram_check(name, value, tuple, output) (strlen(value) > 16)
#define is_cap_private_cfg(key) (blocked == 1)
#define validate_apply_input_value(key, value) (blocked != 2)
#define check_apply_nvram_lan_only(key) (blocked != 3)
#define logmessage(tag, message) (++errors)
#define httpd_nvram_commit() (++commits)
/* WEB_APPLY */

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
static void first_run(void) {
    candidate();
    field("x_Setting")->value = "1";
}
static void faults(void) {
    struct form automatic = {.direct = "0"};
    struct form manual = {.unit = "2", .subunit = "-1", .channel = "6"};

    first_run();
    failed_deletes = 1;
    assert(apply(&automatic) && commits == 1 && !errors);
    check("0", "");
    bt10_prepare_ob_channel();
    check("0", "");

    first_run();
    ignored_deletes = 2;
    assert(apply(&automatic) && commits == 1 && !errors);
    check("0", "0");
    bt10_prepare_ob_channel();
    check("0", "0");

    first_run();
    fail = "bt10_ob_auto";
    assert(apply(&automatic) < 0 && !commits && errors == 1);
    check("0", "1");
    fail = NULL;
    assert(apply(&automatic) && commits == 1);
    check("0", "");

    first_run();
    fail = "wl2_chanspec";
    assert(nvram_set("wl2_chanspec", "6") != 0);
    fail = NULL;
    assert(apply(&manual) && commits == 1 && !errors);
    check("6", "");
    bt10_prepare_ob_channel();
    check("6", "");

    first_run();
    fail = "wl2_chanspec";
    assert(apply(&manual) < 0 && !commits && errors == 1);
    check("0", "1");
    fail = NULL;
    assert(apply(&(struct form){.direct = "6"}) && commits == 1);
    check("6", "");

    for (int i = 1; i <= 3; ++i) {
        first_run();
        blocked = i;
        assert(apply(&manual) < 0 && !commits && errors == 1);
        check("0", "1");
    }
    first_run();
    assert(apply(&(struct form){.direct = "01234567890123456"}) < 0 && !commits);
    check("0", "1");

    first_run();
    assert(apply(&(struct form){.unit = "2", .subunit = "1", .channel = "0"}));
    check("11", "");
    first_run();
    assert(apply(&(struct form){.unit = "1", .channel = "0"}));
    check("11", "");
    first_run();
    field("sw_mode")->value = "3";
    assert(apply(&(struct form){0}));
    check("0", "");
    field("sw_mode")->value = "1";
    bt10_prepare_ob_channel();
    check("0", "");
    puts("PASS httpd first-run Auto and manual writes, retry, readback, commit guard and AP");
}
int main(void) {
    faults();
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
                        '-x', 'c', '-', '-o', binary],
                       input=HARNESS.replace('/* WEB_APPLY */', web_apply()), text=True, check=True)
        subprocess.run([*shlex.split(os.environ.get('RUNNER', '')), binary], check=True)


if __name__ == '__main__':
    main()
