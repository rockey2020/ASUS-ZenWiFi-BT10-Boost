#!/usr/bin/env python3
"""Exercise the actual PID 1 core swap on a private filesystem.

The test stubs only ASUS service state and process controls. Worker/gate
locks, request validation, executable inodes and rollback markers are real.
"""
from pathlib import Path
import subprocess as sp
import tempfile

ROUTER = Path(__file__).resolve().parents[2]
HARNESS = r'''
#include "singbox/core/state.h"
#include <assert.h>

enum { CLIENT=1, SERVER=2, AGH=4 };
struct sb_instance { pid_t pid; };
struct srv_instance { struct sb_server_live live; };
static ino_t last_inode;
static int active, failed, stuck, reboot, enabled=1;
static int starts[2], stops[2];
static int process[2];

static ino_t inode_of(const char *path)
{
    struct stat st;
    assert(!stat(path,&st));
    return st.st_ino;
}
static int candidate(void) { return inode_of(SB_BINARY)!=last_inode; }
static int f_exists(const char *p)
{
    return !strcmp(p,"/tmp/reboot") ? reboot : !access(p,F_OK);
}
static int bt10_adguard_enabled(void) { return enabled; }
static int bt10_adguard_dns_listening(void) { return !(candidate() && (failed&AGH)); }
static int sb_read(struct sb_instance *s)
{
    s->pid=process[0];
    return !!(active&CLIENT);
}
static int srv_read(struct srv_instance *s)
{
    s->live.pid=process[1];
    return !!(active&SERVER);
}
int sb_process(pid_t pid, const char *config)
{
    int i=!strcmp(config,SB_SERVER_CONFIG);
    assert(i || !strcmp(config,SB_CONFIG));
    return (active&(1<<i)) && pid==process[i] && pid==100+10*candidate()+i;
}
static int bt10_singbox_dns_ready(void)
{
    return sb_process(process[0],SB_CONFIG) && !(candidate() && (failed&CLIENT));
}
static int srv_ready(const struct srv_instance *s)
{
    return sb_process(s->live.pid,SB_SERVER_CONFIG) && !(candidate() && (failed&SERVER));
}
static void start_service(int i)
{
    ++starts[i];
    process[i]=100+10*candidate()+i;
    active|=1<<i;
}
static void stop_service(int i)
{
    /* Changing the executable before stopping a service loses its identity. */
    assert(sb_process(process[i],i ? SB_SERVER_CONFIG : SB_CONFIG));
    ++stops[i];
    if (!(stuck&(1<<i))) active&=~(1<<i);
}
static void start_bt10_singbox(void) { start_service(0); }
static void start_bt10_server(void) { start_service(1); }
static void stop_bt10_singbox(void) { stop_service(0); }
static void stop_bt10_server(void) { stop_service(1); }

#include "rc/bt10_core.h"

int main(int argc, char **argv)
{
    assert(argc==3);
    const char *scenario=argv[1];
    #define CASE(x) (!strcmp(scenario,(x)))
    int original=active=atoi(argv[2]);
    process[0]=100;
    process[1]=101;
    last_inode=inode_of(SB_BINARY);
    ino_t next=inode_of(CORE_NEXT);
    assert(next!=last_inode);
    int worker=core_enter(CORE_LOCK);
    assert(worker>=0);
    struct core_asset request={.version="99.1.0",.size=100};
    memset(request.digest,'a',64);
    memset(request.program,'b',64);
    if (CASE("malformed")) request.size=0;
    assert(geo_publish(CORE_REQUEST,&request,sizeof(request)));
    if (CASE("cancel")) assert(!unlink(CORE_REQUEST));
    if (CASE("busy")) assert(core_enter(CORE_GATE)>=0);
    if (CASE("orphan")) assert(!close(worker));
    if (CASE("reboot")) reboot=1;
    if (CASE("ap")) enabled=0;
    if (CASE("missing")) assert(!unlink(CORE_NEXT));
    if (CASE("nonexec")) assert(!chmod(CORE_NEXT,0600));
    if (CASE("client")) failed=CLIENT;
    if (CASE("server")) failed=SERVER;
    if (CASE("agh")) failed=AGH;
    if (CASE("ack")) assert(!mkdir(CORE_SUCCESS,0700));
    if (CASE("current")) assert(!mkdir(CORE_CURRENT,0700));
    if (CASE("stuck")) stuck=CLIENT;
    apply_bt10_core();
    int keep=CASE("ok");
    int ignore=CASE("cancel") || CASE("busy") || CASE("orphan") || CASE("malformed");
    assert(active==original);
    assert(inode_of(SB_BINARY)==(keep ? next : last_inode));
    assert(!f_exists(CORE_PREVIOUS));
    assert(f_exists(CORE_REQUEST)==(ignore && !CASE("cancel")));
    assert(f_exists(CORE_REJECT)==(!keep && !ignore));
    assert(f_exists(CORE_SUCCESS)==(keep || CASE("ack")));
    struct core_asset result;
    assert(core_read(CORE_CURRENT,&result)==keep);
    if (keep) assert(core_same(&request,&result));
    if (!ignore) {
        assert(core_read(keep ? CORE_SUCCESS : CORE_REJECT,&result));
        assert(core_same(&request,&result));
    }
    if (original&CLIENT) assert(bt10_singbox_dns_ready());
    if (original&SERVER) {
        struct srv_instance s;
        assert(srv_read(&s) && srv_ready(&s));
    }
    int trials=keep || stuck ? 1 : (failed || CASE("ack") || CASE("current") ? 2 : 0);
    for (int i=0;i<2;i++) {
        int expected=(original&(1<<i)) ? trials : 0;
        assert(starts[i]==expected && stops[i]==expected);
    }
    /* A delayed duplicate rc event must not re-run a completed upgrade. */
    apply_bt10_core();
    assert(active==original && inode_of(SB_BINARY)==(keep ? next : last_inode));
    assert(starts[0]+starts[1]==trials*((original&1)+!!(original&2)));
    return 0;
}
'''

with tempfile.TemporaryDirectory() as folder:
    root = Path(folder)
    src, exe = root/"trial.c", root/"trial"
    src.write_text(HARNESS)
    sp.run(["cc", "-std=gnu99", "-O2", "-Wall", "-Wextra", "-Werror",
            "-I", ROUTER, f'-DSB_ROOT="{root}"', src, "-lcrypto", "-o", exe], check=True)
    runtime = root/"var/run/bt10-singbox"
    runtime.mkdir(mode=0o700, parents=True)

    def check(scenario, original=3):
        with tempfile.TemporaryDirectory(dir=runtime) as private:
            core = runtime/"core"
            Path(private).rename(core)
            try:
                for name in ("sing-box", "candidate"):
                    (core/name).write_text(name)
                    (core/name).chmod(0o500)
                sp.run([exe, scenario, str(original)], check=True, timeout=5)
            finally:
                core.rename(private)

    for mode in range(4):
        check("ok", mode)
    print("PASS client, server, both and inactive core swaps, exact service restarts")
    for scenario in ("client", "server", "agh", "ack", "current", "stuck"):
        check(scenario)
    check("agh", 1)
    check("agh", 0)
    print("PASS DNS failure, server failure, AGH :53 failure rollback, acknowledgement failure and old process refusal")
    for scenario in ("ap", "reboot", "missing", "nonexec", "cancel", "busy", "orphan", "malformed"):
        check(scenario)
    print("PASS mode/reboot guards, candidate errors, cancellation, contention and stale requests")
