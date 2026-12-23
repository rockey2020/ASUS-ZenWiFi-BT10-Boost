#!/usr/bin/env python3
"""Exercise the SmartHaul implementation with a local cfgmnt socket and synthetic radio reports."""
import os
import json
from pathlib import Path
import shlex
import socket
import subprocess
import tempfile
import time

RC = Path(__file__).resolve().parents[1]
SHIM = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <stdio.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/un.h>
typedef unsigned int uint;
typedef uint8_t uint8;
typedef uint16_t uint16;
typedef uint32_t uint32;
struct ether_addr { uint8 octet[6]; };
#define MACF "%s"
#define ETHER_TO_MACF(a) ""
#define FALSE false
#define TRUE true
#define UNUSED_VAR
#define eacmp(a,b) memcmp((a),(b),6)
#define _dprintf(...) ((void)0)
#define logmessage(...) ((void)0)
#define asusdebuglog(...) ((void)0)
#define safe_atoi atoi
static int ether_atoe(const char *s, uint8 *addr) {
    return s && sscanf(s,"%hhx:%hhx:%hhx:%hhx:%hhx:%hhx",addr,addr+1,addr+2,addr+3,addr+4,addr+5)==6;
}
static void ether_etoa(uint8 *a,char *s) {
    snprintf(s,18,"%02X:%02X:%02X:%02X:%02X:%02X",a[0],a[1],a[2],a[3],a[4],a[5]);
}
#define nvram_get getenv
static int nvram_match(const char *k,const char *s) {return getenv(k) && !strcmp(s,getenv(k));}
static int nvram_get_int(const char *k) {return getenv(k) ? atoi(getenv(k)) : 0;}
static int fail_call, links=2;
static int radio_busy=1, incomplete=-1, reset=0, quiet=0, sample=0, calls=0, cap_fail=0, current_mask=3;
static int sh_get_chanim_stats(uint8 *t,uint8 *o,uint8 *own,uint8 *tx,uint8 *no,uint8 *np,uint8 unit) {
    if (unit==incomplete) return -1;
    *t=unit==radio_busy?15:80; *o=unit==radio_busy?65:2;
    *own=*tx=6; *no=*np=0; return 0;
}
static int sh_get_mlo_scb_stats(uint32 *tx,uint32 *rx,int *rssi,const struct ether_addr *a,uint8 unit) {
    if (!quiet) ++sample;
    if (reset) sample=0;
    for(int i=0;i<links;i++) {
        tx[i]=sample*(i?1000:1); rx[i]=sample;
        if (incomplete!=2) rssi[i]=i?-70:-55;
    }
    return incomplete==3 ? -1 : 0;
}
static int sh_set_cap_tidmap(int n,int unit,const uint8 *map,const struct ether_addr *a) {
    ++calls;
    assert(unit==0);
    if(cap_fail || calls==fail_call) return -1;
    current_mask=0;
    for(int i=0;i<n;i++) if(map[i]==255) current_mask|=1<<i;
    assert(current_mask); return 0;
}
static int sh_mlo_support(void) { return links; }
static int sh_mlo_link_info_collect(uint8 *id,uint8 *unit,uint8 *band,struct ether_addr *addr,int i) {
    *id=*unit=i;
    *band=i?5:6;
    addr->octet[0]=2; addr->octet[5]=3+i;
    /* OEM helper fills output buffers even when its return value is -1. */
    return -1;
}
#define sleep(x) ((void)0)
#define setitimer(...) (getenv("live_timer") ? setitimer(__VA_ARGS__) : 0)
"""

TEST = r"""
#include <ethernet.h>
struct sh_mbh;
#include "smarthaul.h"
#undef SH_IPC_SOCKET_PATH
#define SH_IPC_SOCKET_PATH "./events"
#undef CFGMNT_IPC_SOCKET_PATH
#define CFGMNT_IPC_SOCKET_PATH "./cfgmnt"
#include "smarthaul.c"
static int server;
static void listen_cfg(void) {
    struct sockaddr_un a={.sun_family=AF_UNIX,.sun_path=CFGMNT_IPC_SOCKET_PATH};
    unlink(a.sun_path);
    server=socket(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK,0);
    assert(server>=0 && !bind(server,(struct sockaddr*)&a,sizeof(a)) && !listen(server,5));
}
static void message(int mask) {
    int fd=accept(server,NULL,NULL);
    char data[256]={0};
    assert(fd>=0 && read(fd,data,sizeof(data)-1)>0); close(fd);
    json_object *obj=json_tokener_parse(data);
    json_object *sh, *m, *v;
    assert(json_object_object_get_ex(obj,"SMARTHAUL",&sh));
    assert(json_object_object_get_ex(sh,"tidmap_info",&m));
    assert(json_object_object_get_ex(m,"1",&v) && json_object_get_int(v)==(mask&1?256:192));
    assert(json_object_object_get_ex(m,"0",&v) && json_object_get_int(v)==(mask&2?256:192));
    json_object_put(obj);
}
static void event(const char *cfg) {
    int fd[2];
    assert(!socketpair(AF_UNIX, SOCK_STREAM,0,fd));
    assert(write(fd[0],cfg,strlen(cfg))==(ssize_t)strlen(cfg));
    sh_ipc_receive(&g_smarthaul,fd[1]);
    close(fd[0]); close(fd[1]);
}
#define ADD "{\"CFG\":{\"eid\":1,\"re_mac\":\"02:00:00:00:00:01\",\"device_info\":{\"mld_mac\":\"02:00:00:00:00:02\",\"mlo_link_info\":{"
#define L0 "\"0\":{\"pap_bssid\":\"02:00:00:00:00:04\"}"
#define L1 "\"1\":{\"pap_bssid\":\"02:00:00:00:00:03\"}"
#define END "}}}}"
static void run(int ticks) {
    for(int i=0;i<ticks;i++) timerHandler(SIGALRM);
}
int main(void) {
    if (getenv("live_timer")) return smarthaul_main();
    sh_root_info_t root={0};
    g_smarthaul.dev_info=&root;
    assert(sh_algo_init(&g_smarthaul)==SH_OK);
    algo_info=sh_algo_info_get();
    sh_mlo_info_t *local=&root.local_dev.mlo_info;
    local->mlo_num_links=2;
    for(int i=0;i<2;i++) {
        sh_mlo_link_info_t *l=&local->mlo_link_info[i];
        l->link_id=i; l->wlc_unit=i; l->bandidx=i?5:6;
        l->pap_bssid.octet[0]=2; l->pap_bssid.octet[5]=3+i;
    }
    setenv("x_Setting","1",1);
    setenv("bt10_latency","",1);assert(sh_latency_enabled(&g_algo));
    unsetenv("bt10_latency");assert(sh_latency_enabled(&g_algo));
    setenv("smart_haul_enable","1",1);
    listen_cfg();
    event("[]");event("{\"CFG\":[]}");event("{}");event("{\"CFG\":{\"eid\":500}}");event(ADD L0 END);
    event(ADD L0 ",\"1\":{\"pap_bssid\":\"02:00:00:00:00:04\"}" END);
    assert(!g_algo.mbh && !root.num_repeaters);
    event(ADD L0 "," L1 END);
    event(ADD L1 "," L0 END);
    assert(root.num_repeaters==1 && g_algo.mbh && g_algo.mbh_cnt==1);
    run(10);
    assert(!calls && !sample);
    puts("PASS unpaired/incomplete messages, reordered peer IDs and OEM SmartHaul gate");
    setenv("smarthaul_enable","1",1);
    run(3); assert(!calls);
    radio_busy=0; run(1);
    radio_busy=1; run(2); assert(!calls);
    incomplete=1; run(4); assert(!calls);
    incomplete=2; run(4); assert(!calls);
    incomplete=3; run(4); assert(!calls);
    incomplete=-1; run(3); assert(!calls);
    reset=1; run(1); reset=0;
    quiet=1; run(6); quiet=0; assert(!calls);
    run(2); assert(!calls);
    run(1); assert(calls==1 && current_mask==1); message(1);
    puts("PASS missing metrics, idle, counter reset, transient interference and stable reduction");
    radio_busy=-1; run(7); assert(calls==1);
    run(1); assert(calls==2 && current_mask==3); message(3);
    puts("PASS recovery after cooldown");
    struct sh_mbh *bh=g_algo.mbh;
    assert(sh_apply_linkset(bh,0)==SH_ERROR && !sh_algo_find_mbh_by_ix(9));
    cap_fail=1;assert(sh_apply_linkset(bh,1)==SH_ERROR);
    assert(bh->cur_linkset==3 && accept(server,NULL,NULL)<0);
    cap_fail=0;close(server);unlink(CFGMNT_IPC_SOCKET_PATH);
    assert(sh_apply_linkset(bh,1)==SH_ERROR && current_mask==3 && bh->cur_linkset==3);
    fail_call=calls+2;
    assert(sh_apply_linkset(bh,1)==SH_ERROR && current_mask==1 && bh->cur_linkset==3);
    assert(bh->flags & SH_MAP_REPAIR);
    listen_cfg(); run(1); assert(current_mask==3 && !(bh->flags & SH_MAP_REPAIR)); message(3);
    puts("PASS CAP rejection, missing peer IPC and deferred rollback recovery");
    radio_busy=1;
    setenv("bt10_latency","1",1); run(10);
    assert(current_mask==1); message(1);
    /* Retain the old CAP mask until both endpoints accept the new map. */
    cap_fail=1;
    event(ADD "\"0\":{\"pap_bssid\":\"02:00:00:00:00:03\"},\"1\":{\"pap_bssid\":\"02:00:00:00:00:04\"}" END);
    assert(g_algo.mbh==bh && bh->cur_linkset==1 && current_mask==1);
    assert(bh->bsta->link[0].wlc_unit==0 && (bh->flags & SH_MAP_RESTORE));
    setenv("bt10_latency","0",1);run(1);
    assert(current_mask==1 && (bh->flags & SH_MAP_REPAIR));
    cap_fail=0;run(1);
    assert(current_mask==3 && bh->cur_linkset==3 && !bh->flags);message(3);
    setenv("bt10_latency","1",1);run(10);assert(current_mask==1);
    /* Message now uses the new peer numbering. */
    message(2);
    event(ADD L0 "," L1 END);
    assert(current_mask==3 && bh->cur_linkset==3 && !bh->flags);message(3);
    puts("PASS same-MLD peer renumbering, restore failure, retry and disable");
    run(10);assert(current_mask==1);message(1);
    incomplete=2;run(9);
    assert(current_mask==1 && accept(server,NULL,NULL)<0);
    cap_fail=1;run(1);
    assert(current_mask==1 && (bh->flags & SH_MAP_RESTORE));
    cap_fail=0;run(1);assert(current_mask==3 && !bh->flags);message(3);
    incomplete=-1;run(10);assert(current_mask==1);message(1);
    quiet=1;run(12);assert(current_mask==3 && !bh->flags);message(3);
    quiet=0;run(10);assert(current_mask==1);message(1);
    puts("PASS prolonged missing reports and idle release the reduced backhaul");
    setenv("sh_algo_stop","1",1);run(5);
    assert(current_mask==3);message(3);assert(accept(server,NULL,NULL)<0);
    unsetenv("sh_algo_stop");
    setenv("bt10_latency","0",1);
    /* OEM picks the busier link (1), preserving it as anchor. */
    run(5); assert(bh->anchor_link==1 && current_mask==3);
    event("{\"CFG\":{\"eid\":3,\"re_mac\":\"02:00:00:00:00:01\"}}");
    assert(!g_algo.mbh && !root.num_repeaters);
    puts("PASS explicit opt-in, stop/reset, OEM fallback, station removal");

    /* The driver reports unit 0 first but gives it link ID 1. SCB arrays
     * and the CAP map use link IDs. The peer map uses its own unit numbers. */
    unsetenv("bt10_latency");
    local->mlo_link_info[0].link_id=1;
    local->mlo_link_info[1].link_id=0;
    event(ADD L0 "," L1 END);
    run(4);
    bh=g_algo.mbh;
    assert(bh->link[0].stats.rssi==-70 && bh->link[1].stats.rssi==-55);
    assert(bh->cur_linkset==1 && current_mask==2);message(1);
    close(server);unlink(CFGMNT_IPC_SOCKET_PATH);
    assert(sh_reset_tidmap()==SH_ERROR && current_mask==2 && bh->cur_linkset==1);
    listen_cfg();setenv("bt10_latency","0",1);run(1);
    assert(current_mask==3 && !bh->flags);message(3);
    run(1);assert(bh->link[0].stats.rssi==-55); /* Original OEM indexing */
    event("{\"CFG\":{\"eid\":3,\"re_mac\":\"02:00:00:00:00:01\"}}");
    unsetenv("bt10_latency");
    for(int id=1;id<=2;id++) {
        local->mlo_link_info[1].link_id=id; /* duplicate or sparse ID */
        int before=calls;
        event(ADD L0 "," L1 END);
        run(10);assert(current_mask==3 && calls==before);
        event("{\"CFG\":{\"eid\":3,\"re_mac\":\"02:00:00:00:00:01\"}}");
    }
    local->mlo_link_info[0].link_id=0;
    local->mlo_link_info[1].link_id=1;
    puts("PASS CAP link ID permutation, peer unit alignment, rollback and invalid ID exclusion");

    links=3; local->mlo_num_links=3; current_mask=7; radio_busy=-1;
    local->mlo_link_info[2].link_id=2;
    local->mlo_link_info[2].wlc_unit=2;
    local->mlo_link_info[2].bandidx=2;
    local->mlo_link_info[2].pap_bssid.octet[0]=2;
    local->mlo_link_info[2].pap_bssid.octet[5]=5;
    unsetenv("bt10_latency");
    event(ADD L1 "," L0 ",\"2\":{\"pap_bssid\":\"02:00:00:00:00:05\"}" END);
    assert(g_algo.mbh && g_algo.mbh->cur_linkset==7);
    run(3);assert(current_mask==7);
    run(1);assert(current_mask==3);message(3);
    setenv("bt10_latency","0",1);run(1);assert(current_mask==7);message(7);
    setenv("bt10_latency","1",1);
    setenv("x_Setting","0",1);assert(!sh_latency_enabled(&g_algo));
    setenv("x_Setting","1",1);g_algo.info.anchor_band=1;assert(!sh_latency_enabled(&g_algo));
    g_algo.info.anchor_band=0;g_algo.info.type=1;assert(!sh_latency_enabled(&g_algo));
    assert(sh_del_bh(8)==SH_ERROR);
    event("{\"CFG\":{\"eid\":3,\"re_mac\":\"02:00:00:00:00:01\"}}");
    close(server);
    puts("PASS tri-band association, live disable, setup and manual anchor exclusions");
    return 0;
}
"""

def lifecycle(cmd, work):
    """Run production IPC worker, ITIMER_REAL and sigwait, with simulated radios."""
    env = dict(PATH=os.environ["PATH"], live_timer="1", x_Setting="1",
               smarthaul_enable="1", sh_algo_cycle_ms="40")
    events = str(work / "events")
    with socket.socket(socket.AF_UNIX) as server, socket.socket(socket.AF_UNIX) as stall:
        server.bind(str(work / "cfgmnt"))
        server.listen(4)
        server.settimeout(5)

        def read_map():
            conn, _ = server.accept()
            with conn:
                conn.settimeout(2)
                return json.loads(conn.recv(1024))["SMARTHAUL"]["tidmap_info"]

        with subprocess.Popen(cmd, cwd=work, env=env) as proc:
            try:
                for _ in range(300):
                    try:
                        stall.connect(events)
                        break
                    except (FileNotFoundError, ConnectionRefusedError):
                        time.sleep(0.01)
                else:
                    raise AssertionError("no SmartHaul listener")
                # Keep the first connection idle while a second reports the topology.
                dev = dict(mld_mac="02:00:00:00:00:02", mlo_link_info={
                    "1": dict(pap_bssid="02:00:00:00:00:03"),
                    "0": dict(pap_bssid="02:00:00:00:00:04")})
                cfg = dict(eid=1, re_mac="02:00:00:00:00:01", device_info=dev)
                with socket.socket(socket.AF_UNIX) as sender:
                    sender.connect(events)
                    sender.sendall(json.dumps(dict(CFG=cfg)).encode())
                assert read_map() == {"0": 192, "1": 256}
                proc.terminate()
                assert proc.wait(timeout=5) == 0
                assert read_map() == {"0": 256, "1": 256}
            finally:
                if proc.poll() is None:
                    proc.kill()
    print("PASS real IPC thread, stalled sender, timer, SIGTERM and shutdown map restoration")


def main():
    flags = os.getenv("JSON_C_FLAGS") or subprocess.check_output(
        ["pkg-config", "--cflags", "--libs", "json-c"], text=True
    )
    with tempfile.TemporaryDirectory() as d:
        work = Path(d)
        (work / "ethernet.h").write_text("#pragma once\n" + SHIM)
        for name in ["libasuslog.h", "rc.h"]:
            (work / name).touch()
        (work / "test.c").write_text(TEST)
        subprocess.run([*shlex.split(os.getenv("CC", "cc")), "-std=gnu11", "-DBT10",
                        "-DRTCONFIG_HND_ROUTER_BE_4916", "-Werror=implicit-function-declaration",
                        "-I" + d, "-I" + str(RC), work / "test.c", *shlex.split(flags), "-pthread", "-o", work / "test"],
                       cwd=work, check=True)
        cmd = [*shlex.split(os.getenv("RUNNER", "")), "./test"]
        subprocess.run(cmd, cwd=work, check=True,
                       env={"PATH": os.environ["PATH"]}, timeout=30)
        (work / "cfgmnt").unlink()
        lifecycle(cmd, work)

if __name__ == "__main__":
    main()
