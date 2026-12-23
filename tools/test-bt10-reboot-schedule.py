#!/usr/bin/env python3
"""Compile the scheduler callback with simulated NVRAM, timer and reboot events."""

import os
from pathlib import Path
import shlex
import subprocess
import tempfile


ROUTER = Path(__file__).resolve().parents[1] / 'asuswrt/release/src/router'

STUBS = r'''
#include <assert.h>
#include <limits.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define USE_TIMERUTIL 1
#define RTCONFIG_REBOOT_SCHEDULE_V2 1
#define REBOOT_SCHED_TYPE_WEEKLY 0
#define REBOOT_SCHED_TYPE_MONTHLY 1
#define PERIOD_30_SEC 30
#define SCHED_DAEMON_DBG(...)
#define logmessage(...)
#define safe_atoi atoi
#define uptime() 301
#define nvram_match(key, value) 1
#define nvram_get_int(key) schedule_type
#define nvram_safe_get(key) (schedule_type ? "1,0500" : "11111110500")

struct timer_entry { int pending; };
static int schedule_type, busy, due, requests, reasons;

static int timecheck_reboot(int type, char *schedule) {
    assert(type == schedule_type && schedule[0]);
    return due;
}
static void f_read_string(const char *path, char *buf, size_t size) {
    int bit = !strcmp(path, "/tmp/reboot") ? 1 : 2;
    assert(bit == 1 || !strcmp(path, "/tmp/upgrade"));
    snprintf(buf, size, "%d", !!(busy & bit));
}
static void nvram_set(const char *key, const char *value) {
    assert(!strcmp(key, "sys_reboot_reason") && !strcmp(value, "rbt_scheduler"));
    ++reasons;
}
static void record_request(int pid, int sig) {
    assert(pid == 1 && sig == SIGTERM);
    ++requests;
}
#define kill record_request

static void mod_timer(struct timer_entry *timer, int delay) {
    assert(!timer->pending && delay == 30);
    timer->pending = 1;
}
'''

TEST = r'''
static void tick(struct timer_entry *timer, int match, int flags, int expected) {
    int before = requests;
    assert(timer->pending);
    timer->pending = 0;  /* The timer queue removes the item before dispatch. */
    due = match;
    busy = flags;
    task_reboot_schedule(timer, NULL);
    assert(timer->pending);
    assert(requests == before + expected && requests == reasons);
}

int main(void) {
    for (schedule_type = 0; schedule_type <= 1; ++schedule_type) {
        for (int flags = 1; flags <= 3; ++flags) {
            struct timer_entry timer = {1};
            tick(&timer, 1, flags, 0);
            tick(&timer, 1, flags, 0);
            tick(&timer, 0, 0, 0);
            tick(&timer, 1, 0, 1);
        }
    }
    puts("PASS weekly and monthly reboot checks rearm after reboot, upgrade or both");
}
'''


def main():
    source = (ROUTER / 'rc/sched_daemon.c').read_text(encoding='latin1')
    start = source.index('extern int timecheck_reboot(')
    end = source.index('\n#endif // #ifdef RTCONFIG_REBOOT_SCHEDULE', start)
    callback = source[start:end]
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / 'schedule'
        compiler = shlex.split(os.environ.get('CC', 'cc'))
        subprocess.run([*compiler, '-Wall', '-Werror', '-x', 'c', '-', '-o', exe],
                       input=STUBS + callback + TEST, check=True, text=True)
        subprocess.run([exe], check=True)


if __name__ == '__main__':
    main()
