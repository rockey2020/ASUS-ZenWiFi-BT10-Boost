#!/usr/bin/env python3
"""Check the BT10 upload result with stubbed image and boot-slot operations."""
from pathlib import Path
import os
import shlex
import subprocess
import tempfile

router = Path(__file__).resolve().parents[1] / 'asuswrt/release/src/router'
web = (router / 'httpd/web.c').read_text(encoding='latin1')
start = web.index('#if (defined(RTCONFIG_HND_ROUTER_AX_6756)', web.index('do_upgrade_post(char *url, FILE *stream, int len, char *boundary)\n{\n\tdo_html_get'))
end = web.index('#endif // ~RTCONFIG_HND_ROUTER_AX_6756', start)
cleanup = web.index('\nerr:\n', end)
tail = web.index('\n\tif (fifo)', cleanup)
source = r'''
#include <assert.h>
#include <string.h>
#define BT10 1
#define RTCONFIG_HND_ROUTER_BE_4916 1
#define ATE_FACTORY_MODE_STR() "factory"
#define ATE_UPGRADE_MODE_STR() "upgrade"
#define _dprintf(...) ((void)0)
#define eval(...) ((void)0)
#define upgrade_rc(...) ((void)0)
#define wait_rc_misc() ((void)0)
#define inc_uploadImg(...) (uploads++, write_error)
typedef unsigned int uint32;
enum { CMSRET_SUCCESS, BOOT_SET_NEW_IMAGE, BOOT_SET_NEW_IMAGE_ONCE,
       _ATE_FW_FAILURE, _ATE_FW_COMPLETE, FW_UPLOADING_ERROR, FW_WRITE_SUCCESS };
static int sec_upgrade, factory, upgrade, write_error, slot_error;
static int uploads, slot, done, ate, status, upgrade_err, stop_upgrade_once;
static int nvram_match(const char *k, const char *v) {
    assert(!strcmp(v, "1"));
    return !strcmp(k, "factory") ? factory : upgrade;
}
static void nvram_set(const char *k, const char *v) {
    assert(!strcmp(k, "upgrade_done"));
    if (!strcmp(v, "0")) {
        assert(!uploads && done == -1);
        done = 0;
    } else {
        assert(!strcmp(v, "1") && done == 0 && slot && !slot_error);
        done = 1;
    }
}
static void nvram_set_int(const char *k, int v) {
    if (!strcmp(k, "ate_upgrade_state")) ate = v;
    else { assert(!strcmp(k, "upgrade_fw_status")); status = v; }
}
static int setBootImageState(int mode) {
    assert(uploads == 1 && !write_error && !slot && !done);
    slot = mode;
    return slot_error;
}
static void upload(void) {
''' + web[start:end] + '#endif\n' + web[cleanup:tail] + r'''
}
int main(void) {
    for (int mask = 0; mask < 64; ++mask) {
        factory = !!(mask & 1);
        upgrade = !!(mask & 2);
        sec_upgrade = !!(mask & 4);
        write_error = !!(mask & 8);
        slot_error = (mask & 16) ? -1 : 0;
        upgrade_err = !!(mask & 32);
        done = -1;
        ate = status = uploads = slot = stop_upgrade_once = 0;
        upload();
        int success = !write_error && !slot_error;
        int permanent = factory || upgrade || sec_upgrade;
#ifdef RTCONFIG_BCM_MFG
        permanent = 1;
#endif
        assert(stop_upgrade_once && uploads == 1);
        assert(slot == (write_error ? 0 : permanent ? BOOT_SET_NEW_IMAGE : BOOT_SET_NEW_IMAGE_ONCE));
        assert(ate == (factory || upgrade ? success ? _ATE_FW_COMPLETE : _ATE_FW_FAILURE : 0));
        assert(upgrade_err == !success && done == success);
        assert(status == (success ? FW_WRITE_SUCCESS : FW_UPLOADING_ERROR));
    }
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe = str(Path(tmp) / 'upload')
    for flags in ([], ['-DRTCONFIG_BCM_MFG']):
        subprocess.run(shlex.split(os.getenv('CC', 'cc')) + flags +
                       ['-std=c99', '-x', 'c', '-', '-o', exe], input=source, text=True, check=True)
        subprocess.run(shlex.split(os.getenv('UPGRADE_RUNNER', '')) + [exe], cwd=tmp, check=True)
print('PASS BT10 upgrade results and boot selection (128 cases)')
