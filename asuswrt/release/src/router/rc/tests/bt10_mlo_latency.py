#!/usr/bin/env python3
"""Run SmartHaul with real SDK structures, synthetic counters and a local cfgmnt socket."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

RC = Path(__file__).resolve().parents[1]
SDK = RC.parents[2] / "src-rt-5.04behnd.4916/bcmdrivers/broadcom/net/wl/impl103/main"

TEST = r"""
#include <assert.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <sys/time.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <net/if.h>
#include <errno.h>
#include <wlioctl.h>
struct sh_mbh;
#include "smarthaul.h"
#undef CFGMNT_IPC_SOCKET_PATH
#define CFGMNT_IPC_SOCKET_PATH "./cfg"
#define BT10_MLO_STATUS "./status"
#define _dprintf(...) ((void)0)
#define asusdebuglog(...) ((void)0)
#define logmessage(...) ((void)0)
#define safe_atoi atoi
static int timer_fail, cap_fail_at, scb_fail, cap_unit, cap_links;
static uint8 cap_map[MAX_MLO_LINKS];
static struct itimerval programmed;
static int program_timer(int which, const struct itimerval *value, struct itimerval *old) {
    assert(which==ITIMER_REAL && !old);
    if (timer_fail) return -1;
    programmed=*value;
    return 0;
}
#define setitimer program_timer
#define nvram_get getenv
static int nvram_get_int(const char *k) { return getenv(k) ? atoi(getenv(k)) : 0; }
static int nvram_match(const char *k, const char *v) { return getenv(k) && !strcmp(getenv(k), v); }
static int ether_atoe(const char *s, uint8 *a) {
    return sscanf(s,"%hhx:%hhx:%hhx:%hhx:%hhx:%hhx",a,a+1,a+2,a+3,a+4,a+5)==6;
}
static void ether_etoa(uint8 *a, char *s) {
    snprintf(s,18,"%02X:%02X:%02X:%02X:%02X:%02X",a[0],a[1],a[2],a[3],a[4],a[5]);
}

static long now = 100;
static long uptime(void) { return now; }
static int listener, writes, reads, picked, congested, weak, missing, invalid, paused, reversed, changed;
static uint32 acked[2], retries[2], airtime[2];
static sh_root_info_t root;
static struct ether_addr mac(int n) {
    struct ether_addr a = {{2,0,0,0,0,n}};
    return a;
}
static int sh_get_chanim_stats(uint8 *txop, uint8 *obss, uint8 *own, uint8 *tx,
                               uint8 *nocat, uint8 *nopkt, uint8 unit) {
    if (missing && unit == 1) return -1;
    *txop = (unit==0 && congested) ? 28 : 50;
    *obss = 24; *own = *tx = 7; *nocat = *nopkt = 0;
    return 0;
}
static int sh_get_mlo_scb_stats(uint32 *tx, uint32 *rx, int *rssi, const struct ether_addr *peer, uint8 u) {
    if (scb_fail) return -1;
    tx[0]=now; tx[1]=10*now; tx[2]=now;
    rx[0]=rx[1]=rx[2]=now; rssi[0]=rssi[1]=rssi[2]=-50;
    return 0;
}
static int sh_set_cap_tidmap(int n, int unit, uint8 *map, struct ether_addr *peer) {
    assert((n==2 || n==3) && (map[0]==255 || map[1]==255));
    if (++writes==cap_fail_at) return -1;
    memcpy(cap_map,map,n); cap_unit=unit; cap_links=n;
    picked=peer->octet[5]; return 0;
}
static int sh_mlo_support(void) { return 2; }
static int sh_mlo_link_info_collect(uint8 *a,uint8 *b,uint8 *c,struct ether_addr *d,int i) {return -1;}
static int test_unit(const char *ifname) {
    if (getenv("wl0_ifname") && !strcmp(ifname,"eth6")) return 0;
    if (getenv("wl0_ifname") && !strcmp(ifname,"wl0")) abort();
    return ifname[2]-'0';
}
static int wl_ioctl(char *ifname, int cmd, void *data, int len) {
    assert(cmd==WLC_GET_BSSID && len==6);
    int unit=test_unit(ifname);
    assert(unit==0 || unit==1);
    if (strchr(ifname,'.')) return -1;
    struct ether_addr bssid=mac(10+unit);
    memcpy(data,&bssid,6);
    return 0;
}
static int wl_iovar_getbuf(char *ifname, char *name, void *param, int n, void *buf, int len) {
    int u=test_unit(ifname);
    struct ether_addr sta=mac(20+u);
    ++reads;
    if (!strcmp(name,"bs_data")) {
        assert(n==4 && *(uint32 *)param==SCB_BS_DATA_FLAG_NO_RESET);
        iov_bs_data_struct_t *data=buf;
        data->structure_version=invalid==1 ? 9 : SCB_BS_DATA_STRUCT_VERSION;
        data->structure_count=invalid==2 ? 65535 : 1;
        data->structure_record[0].station_address=sta;
        data->structure_record[0].station_counters.acked=acked[u];
        data->structure_record[0].station_counters.retry=retries[u];
        data->structure_record[0].station_counters.airtime=airtime[u];
        return invalid==3 ? -1 : 0;
    }
    assert(!strcmp(name,"sta_info") && n==6 && !memcmp(param,&sta,6));
    sta_info_t *s=buf;
    s->ver=WL_STA_VER_8; s->len=invalid==4 ? 40 : sizeof(*s);
    s->flags=WL_STA_ASSOC|WL_STA_AUTHO|WL_STA_MLO_CAP;
    s->ea=sta; s->peer_mld=mac(invalid==5 ? 99 : 1);
    s->in=invalid==6 ? 10 : now;
    s->chanspec=(u ? WL_CHANSPEC_BAND_5G : WL_CHANSPEC_BAND_6G) | (changed ? 44 : 36);
    s->srssi=weak ? -85 : -60;
    return 0;
}
#include "smarthaul.c"

static void timers(void) {
    const int cycles[][2]={{algo_info->cycle_ms,3000},{1500,1500},{500,1000},
                           {0,1000},{1000,1000},{65535,65535}};
    for (unsigned i=0; i<sizeof(cycles)/sizeof(cycles[0]); ++i) {
        int ms=cycles[i][1];
        assert(sh_add_timer(cycles[i][0])==SH_OK && timer_running);
        assert(programmed.it_interval.tv_sec==ms/1000 && programmed.it_interval.tv_usec==(ms%1000)*1000);
        assert(programmed.it_value.tv_sec==ms/1000 && programmed.it_value.tv_usec==(ms%1000)*1000);
        timer_fail=1;
        assert(sh_remove_timer()==SH_ERROR && timer_running);
        timer_fail=0;
        assert(sh_remove_timer()==SH_OK && !timer_running);
        assert(!programmed.it_value.tv_sec && !programmed.it_value.tv_usec);
    }
    timer_fail=1;
    assert(sh_add_timer(1500)==SH_ERROR && !timer_running);
    timer_fail=0;
    puts("PASS default 3s, fractional intervals, 1s minimum and timer failures");
}

static void expect_status(int mode,int oem,int valid,int ready,int assisted) {
    FILE *f=fopen(BT10_MLO_STATUS,"r");
    if (!mode) { assert(!f); return; }
    char text[128], expected[128];
    snprintf(expected,sizeof(expected),"%d %d 1 %d %d %d %ld\n",mode,oem,valid,ready,assisted,now);
    assert(f && fgets(text,sizeof(text),f) && fgetc(f)==EOF); fclose(f);
    if (strcmp(text,expected)) fprintf(stderr,"expected %sactual %s",expected,text);
    assert(!strcmp(text,expected));
}
static void drain(void) {
    char data[256];
    int fd=accept(listener,NULL,NULL);
    assert(fd>=0 && read(fd,data,sizeof(data))>0);
    close(fd);
}
static void tick(int count) {
    for (int i=0; i<count; ++i) {
        now+=3;
        for (int u=0; u<2 && !paused; ++u) {
            acked[u]+=100; retries[u]+=u==reversed ? 1 : 100; airtime[u]+=400;
        }
        timerHandler(SIGALRM);
    }
}
static void add(sh_repeater_node_t *node, int id) {
    node->mlo_info=root.local_dev.mlo_info;
    node->mlo_info.self_mld_addr=mac(id);
    node->sh_idx=id-1;
    node->next=root.rpt_list;
    root.rpt_list=node;
    assert(sh_add_bh(node->sh_idx,&root.local_dev.mlo_info,&node->mlo_info)==SH_OK);
}
static void ranking(void) {
    sh_repeater_node_t other={0};
    add(&other,2);
    sh_mbh_t *a=g_algo.mbh, *b=a->next;
    for (int reduce=0; reduce<=1; ++reduce) {
        int values[][2]={{9,2},{2,9},{5,5},{0,0}};
        for (unsigned i=0; i<4; ++i) {
            picked=0;
            a->anchor_link=b->anchor_link=0;
            a->cur_linkset=b->cur_linkset=reduce ? 3 : 1;
            a->link[1].stats.obss=b->link[1].stats.obss=40;
            a->link[1].stats.txop=reduce ? 40-values[i][0] : 60+values[i][0];
            b->link[1].stats.txop=reduce ? 40-values[i][1] : 60+values[i][1];
            assert(sh_algo_run()==SH_OK);
            assert(picked==(i==3 ? 0 : i==1 ? 1 : 2));
            if (picked) drain();
        }
    }
    assert(sh_del_bh(1)==SH_OK);
    root.rpt_list=other.next;
    puts("PASS expansion and reduction choose highest score, first on ties, no zero-score writes");
}


#define LINK6 "\"0\":{\"pap_bssid\":\"02:00:00:00:00:0a\"}"
#define LINK5 "\"1\":{\"pap_bssid\":\"02:00:00:00:00:0b\"}"
#define LINK2 "\"2\":{\"pap_bssid\":\"02:00:00:00:00:0c\"}"
#define DUAL LINK5 "," LINK6
#define SWAP "\"1\":{\"pap_bssid\":\"02:00:00:00:00:0a\"},\"0\":{\"pap_bssid\":\"02:00:00:00:00:0b\"}"

static void *receive_event(void *arg) {
    sh_ipc_receive(&g_smarthaul,*(int *)arg);
    return NULL;
}
static void event(int eid, unsigned id, const char *links, int split) {
    int fds[2];
    char msg[512];
    int n=snprintf(msg,sizeof(msg),
        "{\"CFG\":{\"eid\":%d,\"re_mac\":\"02:00:00:00:00:%02x\","
        "\"device_info\":{\"mld_mac\":\"02:00:00:00:00:%02x\","
        "\"map_unit\":0,\"mlo_link_info\":{%s}}}}",eid,id,id,links);
    assert(n>8 && n<sizeof(msg) && !socketpair(AF_UNIX,SOCK_STREAM,0,fds));
    if (split) {
        pthread_t reader;
        assert(write(fds[0],msg,8)==8);
        assert(!pthread_create(&reader,NULL,receive_event,&fds[1]));
        usleep(20000);
        assert(write(fds[0],msg+8,n-8)==n-8);
        assert(!pthread_join(reader,NULL));
    } else {
        assert(write(fds[0],msg,n)==n);
        receive_event(&fds[1]);
    }
    close(fds[0]); close(fds[1]);
}
static void no_message(void) {
    assert(accept(listener,NULL,NULL)<0 && (errno==EAGAIN || errno==EWOULDBLOCK));
}
static void expect_peer_map(int zero, int one) {
    char data[256]={0};
    int fd=accept(listener,NULL,NULL);
    assert(fd>=0 && read(fd,data,sizeof(data)-1)>0);
    close(fd);
    json_object *response=json_tokener_parse(data), *body, *map, *a, *b;
    assert(response && json_object_object_get_ex(response,"SMARTHAUL",&body));
    assert(json_object_object_get_ex(body,"tidmap_info",&map));
    assert(json_object_object_get_ex(map,"0",&a) && json_object_get_int(a)==zero);
    assert(json_object_object_get_ex(map,"1",&b) && json_object_get_int(b)==one);
    json_object_put(response);
}
static void *churn(void *arg) {
    for (int i=0;i<200;i++) {
        event(1,2,DUAL,0);
        event(2,2,i%2 ? DUAL : LINK6 "," LINK5,0);
        event(3,2,"",0);
    }
    return NULL;
}
static void ipc_tests(sh_mlo_info_t *ap) {
    unsigned links[2];
    setenv("x_Setting","1",1); setenv("sw_mode","1",1); setenv("mld_enable","1",1);
    timer_fail=1;
    event(1,1,DUAL,0);
    assert(!root.num_repeaters && !g_algo.mbh && !timer_running && !sh_idx_bitvec[0]);
    timer_fail=0;
    event(2,1,DUAL,1);
    assert(root.num_repeaters==1 && timer_running && bt10_mlo_pair(g_algo.mbh,links));
    event(1,1,DUAL,0); event(2,1,DUAL,0);
    assert(root.num_repeaters==1 && g_algo.mbh_cnt==1 && bt10_mlo_pair(g_algo.mbh,links));
    event(3,1,"",0);
    assert(!root.num_repeaters && !g_algo.mbh && !timer_running);
    event(1,10,DUAL,0); event(3,10,"",0); /* lower-case event vs OEM upper-case formatter */
    assert(!root.num_repeaters);
    for (unsigned id=1;id<=MAP_MAX_AGENT_COUNT+1;id++) event(1,id,DUAL,0);
    assert(root.num_repeaters==MAP_MAX_AGENT_COUNT && g_algo.mbh_cnt==MAP_MAX_AGENT_COUNT);
    for (unsigned id=1;id<=MAP_MAX_AGENT_COUNT;id++) event(3,id,"",0);
    assert(!root.num_repeaters && !g_algo.mbh && !sh_idx_bitvec[0]);
    event(1,1,"\"0\":{}",0); event(1,1,"",0);
    assert(!g_algo.mbh && !writes);
    puts("PASS fragmented cfgmnt IPC, replay, MAC case, capacity, incomplete records and failed timer recovery");

    event(1,1,DUAL,0);
    setenv("bt10_mlo_latency","1",1);
    tick(1); /* One-time OEM reset before a second peer can join. */
    assert(writes==1); drain();
    pthread_t writer;
    assert(!pthread_create(&writer,NULL,churn,NULL));
    for(int i=0;i<200;i++) {
        pthread_mutex_lock(&sh_lock); tick(1); pthread_mutex_unlock(&sh_lock);
    }
    assert(!pthread_join(writer,NULL)); tick(4);
    assert(g_algo.mbh_cnt==1 && timer_running && root.num_repeaters==1 && writes==1);
    no_message();
    puts("PASS 200 timer cycles overlapping 600 add/update/delete events with one persistent peer");

    setenv("smarthaul_enable","1",1);
    event(2,1,SWAP,0); /* same radios, opposite RE units */
    assert(bt10_mlo_pair(g_algo.mbh,links));
    congested=1;
    int before=writes;
    missing=1; tick(1); missing=0; scb_fail=1; tick(1); scb_fail=0;
    assert(writes==before);
    cap_fail_at=writes+1; tick(1); no_message();
    assert(writes==before+1 && g_algo.mbh->cur_linkset==3);
    cap_fail_at=0; tick(1); expect_peer_map(256,192);
    assert(cap_unit==0 && cap_map[0]!=255 && cap_map[1]==255 && g_algo.mbh->cur_linkset==2);
    assert(sh_reset_tidmap()==SH_OK); drain();
    g_algo.info.min_cnt=2;
    tick(1); congested=0; tick(1); congested=1; tick(1); no_message();
    assert(g_algo.mbh->cur_linkset==3);
    tick(1); expect_peer_map(256,192); assert(g_algo.mbh->cur_linkset==2);
    assert(sh_reset_tidmap()==SH_OK); drain();
    g_algo.info.min_cnt=0;
    puts("PASS CAP/RE unit independence, stale stats, failed CAP write, retry and consecutive cycles");

    close(listener); before=writes; tick(1);
    assert(writes==before+2 && cap_map[0]==255 && cap_map[1]==255);
    assert(g_algo.mbh->cur_linkset==3 && !g_algo.mbh->restore_cap);
    cap_fail_at=writes+2; tick(1);
    assert(g_algo.mbh->restore_cap && g_algo.mbh->cur_linkset==3 && cap_map[0]!=255);
    cap_fail_at=0; congested=0; tick(1);
    assert(!g_algo.mbh->restore_cap && cap_map[0]==255 && cap_map[1]==255);
    puts("PASS cfgmnt outage, CAP rollback and deferred recovery after failed rollback");

    struct sockaddr_un addr={.sun_family=AF_UNIX,.sun_path=CFGMNT_IPC_SOCKET_PATH};
    assert(!unlink(CFGMNT_IPC_SOCKET_PATH));
    listener=socket(AF_UNIX,SOCK_STREAM|SOCK_NONBLOCK,0);
    assert(listener>=0 && !bind(listener,(void *)&addr,sizeof(addr)) && !listen(listener,10));
    event(3,1,"",0);
    ap->mlo_num_links=3;
    ap->mlo_link_info[2].link_id=ap->mlo_link_info[2].wlc_unit=ap->mlo_link_info[2].bandidx=2;
    ap->mlo_link_info[2].pap_bssid=mac(12);
    event(1,1,LINK2 "," DUAL,0); drain();
    assert(cap_links==3 && !cap_map[2] && g_algo.mbh->cur_linkset==3);
    event(2,1,DUAL,0); no_message();
    assert(g_algo.mbh->link_cnt==2 && g_algo.mbh->bsta->link_cnt==2 && bt10_mlo_pair(g_algo.mbh,links));
    congested=1; tick(1); expect_peer_map(192,256); assert(cap_links==2);
    event(2,1,LINK2 "," LINK5,0);
    assert(!g_algo.mbh && !timer_running);
    no_message();
    puts("PASS 3-band OEM policy, 3-to-2 link update and unsupported non-contiguous link IDs");

    congested=0;
    for (int guard=0;guard<3;guard++) {
        setenv("smarthaul_enable",guard ? "1" : "0",1);
        setenv("sh_algo_stop",guard==1 ? "1" : "0",1);
        event(1,1,DUAL,0);
        tick(2);
        if (guard!=2) drain(); /* one-time OEM disable/stop reset */
        event(3,1,"",0);
        for (int mode=0;mode<3;mode++) {
            char setting[2]={'0'+mode,0}; setenv("bt10_mlo_latency",setting,1);
            before=writes;
            event(1,2,LINK2 "," DUAL,0);
            tick(3);
            assert(g_algo.mbh->cfg_linkset==7);
            if (guard==2) {
                assert(writes==before+1 && g_algo.mbh->cur_linkset==3);
                drain();
            } else {
                assert(writes==before && g_algo.mbh->cur_linkset==7);
            }
            no_message();
            event(3,2,"",0);
        }
    }
    puts("PASS late 3-band joins across disabled, stopped and enabled OEM states in all three modes");

    /* A fixed link index also applies when it is the third (2 GHz) radio.
     * Joining or updating a peer must not remove its pinned anchor. */
    for (int mode=0;mode<3;mode++) {
        char setting[2]={'0'+mode,0}; setenv("bt10_mlo_latency",setting,1);
        g_algo.info.anchor_band=2;
        before=writes;
        event(1,1,LINK2 "," DUAL,0);
        assert(g_algo.mbh && g_algo.mbh->anchor_link==2 && g_algo.mbh->cur_linkset==7);
        tick(2);
        assert(writes==before && g_algo.mbh->cur_linkset==7);
        no_message();
        event(3,1,"",0);
    }
    g_algo.info.anchor_band=0;
    puts("PASS pinned 2 GHz anchor remains active at join and across OEM cycles in all modes");

    event(1,1,DUAL,0); tick(4);
    expect_status(2,1,1,1,0);
    event(2,1,"\"0\":{}",0); /* malformed row must not evict a healthy peer */
    event(2,2,"",0); /* unrelated peer */
    assert(root.num_repeaters==1 && g_algo.mbh && timer_running);
    event(2,1,"",0); /* explicit empty inventory retires this topology */
    assert(!root.num_repeaters && !g_algo.mbh && !timer_running);
    expect_status(0,0,0,0,0);
    event(2,1,DUAL,0); tick(1);
    expect_status(2,1,0,0,0);
    timer_fail=1;
    event(3,1,"",0);
    assert(timer_running && !g_algo.mbh);
    event(1,1,DUAL,0);
    assert(!root.num_repeaters && !g_algo.mbh);
    timer_fail=0;
    event(1,1,DUAL,0);
    assert(root.num_repeaters==1 && g_algo.mbh && timer_running);
    tick(1); expect_status(2,1,0,0,0);
    event(3,1,"",0);
    assert(!timer_running && !g_algo.mbh);
    puts("PASS empty topology update, fresh sampling after rejoin and failed timer disarm recovery");
}

static void multi_peer_tests(sh_mlo_info_t *ap) {
    setenv("x_Setting","1",1); setenv("sw_mode","1",1); setenv("mld_enable","1",1);
    setenv("bt10_mlo_latency","2",1); setenv("smarthaul_enable","1",1);
    event(1,1,DUAL,0); tick(4); congested=1; tick(1);
    expect_status(2,1,1,1,1);
    assert(bt10_history[0].held == 1 && bt10_history[0].hold_until==now+30);
    long until = bt10_history[0].hold_until;
    event(1,2,DUAL,0); event(3,2,"",0);
    assert(g_algo.mbh_cnt==1 && g_algo.mbh->ix==0 && timer_running);
    assert(bt10_history[0].hold_until == until && access(BT10_MLO_STATUS,F_OK));
    reversed=1; congested=0; tick(4);
    assert(now < until && bt10_history[0].protect != 2);
    tick(9);
    assert(now > until && bt10_history[0].protect == 2);
    puts("PASS a different repeater leaving preserves the active peer cooldown");

    /* Same repeater, different MLD after a real rejoin. */
    char newer[]="{\"CFG\":{\"eid\":2,\"re_mac\":\"02:00:00:00:00:01\","
        "\"device_info\":{\"mld_mac\":\"02:00:00:00:00:09\",\"mlo_link_info\":{" DUAL "}}}}";
    assert(sh_sta_upd(&g_smarthaul,newer));
    assert(root.num_repeaters==1 && root.rpt_list->mlo_info.self_mld_addr.octet[5]==9);
    assert(!bt10_history[0].hold_until);
    event(3,1,"",0);
    assert(root.num_repeaters==1 && g_algo.mbh_cnt==1 && timer_running);
    char legacy[]="{\"CFG\":{\"eid\":3,\"re_mac\":\"02:00:00:00:00:01\"}}";
    assert(sh_sta_del(&g_smarthaul,legacy) && !root.num_repeaters && !timer_running);
    puts("PASS delayed deletion for a previous MLD and legacy MAC-only departure");

    ap->mlo_num_links=3;
    ap->mlo_link_info[2].link_id=ap->mlo_link_info[2].wlc_unit=ap->mlo_link_info[2].bandidx=2;
    ap->mlo_link_info[2].pap_bssid=mac(12);
    for (int stopped=0;stopped<2;stopped++) {
        setenv("smarthaul_enable",stopped?"1":"0",1);
        setenv("sh_algo_stop",stopped?"1":"0",1);
        event(1,1,DUAL,0); tick(2); drain(); event(3,1,"",0);
        setenv("smarthaul_enable","1",1); setenv("sh_algo_stop","0",1);
        event(1,2,LINK2 "," DUAL,0);
        assert(g_algo.mbh->cur_linkset==3); drain();
        setenv("smarthaul_enable",stopped?"1":"0",1);
        setenv("sh_algo_stop",stopped?"1":"0",1);
        int before=writes;
        cap_fail_at=writes+1;
        tick(1); no_message();
        assert(writes==before+1 && g_algo.mbh->cur_linkset==3);
        cap_fail_at=0; tick(3);
        assert(writes==before+2 && g_algo.mbh->cur_linkset==7);
        drain(); event(3,2,"",0);
    }
    puts("PASS rapid disable or stop after three-band join restores all links and retries once");
}

static void check_matrix(unsigned mask) {
    unsigned slots=0, peers=0, bhs=0;
    int count=0;
    for(sh_repeater_node_t *p=root.rpt_list;p;p=p->next) {
        assert(++count<=6);
        unsigned id=p->self_mac.octet[5];
        assert(id>=1 && id<=6 && p->sh_idx<6);
        assert(!(peers&(1u<<(id-1))) && !(slots&(1u<<p->sh_idx)));
        peers|=1u<<(id-1);
        slots|=1u<<p->sh_idx;
        sh_mbh_t *bh=sh_algo_find_mbh_by_ix(p->sh_idx);
        assert(bh && bh->bsta && bh->bsta->mlo_info==&p->mlo_info);
    }
    for(sh_mbh_t *b=g_algo.mbh;b;b=b->next) {
        if (b->next) assert(b->ix > b->next->ix);
        assert(b->ix<6 && !(bhs&(1u<<b->ix)));
        bhs|=1u<<b->ix;
    }
    assert(peers==mask && slots==sh_idx_bitvec[0] && slots==bhs);
    assert(count==g_algo.mbh_cnt && count==root.num_repeaters && !!count==timer_running);
}
static unsigned perms=0;
static void matrix(int depth,unsigned used,int *p) {
    if(depth<6) {
        for(int i=0;i<6;i++) if(!(used&(1u<<i))) {
            p[depth]=i;
            matrix(depth+1,used|(1u<<i),p);
        }
        return;
    }
    for(int i=0;i<6;i++) {
        event(1,i+1,DUAL,0);
        check_matrix((1u<<(i+1))-1);
        bt10_history[i].hold_until=now+100+i;
    }
    event(1,7,DUAL,0);
    check_matrix(63);
    for(int i=0;i<6;i++) {
        int index=p[i];
        char stale[256];
        snprintf(stale,sizeof(stale),"{\"CFG\":{\"eid\":3,\"re_mac\":\"02:00:00:00:00:%02x\",\"device_info\":{\"mld_mac\":\"02:00:00:00:00:99\"}}}",index+1);
        assert(!sh_sta_del(&g_smarthaul,stale));
        check_matrix(used);
        event(3,index+1,"",0); event(3,index+1,"",0);
        used&=~(1u<<index);
        check_matrix(used);
        for(int j=0;j<6;j++) assert(bt10_history[j].hold_until==((used&(1u<<j))?now+100+j:0));
    }
    ++perms;
}
static void independent(sh_mlo_info_t *ap) {
    setenv("x_Setting","1",1); setenv("sw_mode","1",1); setenv("mld_enable","1",1);
    setenv("bt10_mlo_latency","2",1); setenv("smarthaul_enable","1",1);
    int p[6]; matrix(0,0,p);
    assert(perms==720);
    printf("PASS %u departure permutations x six peers, full table, duplicates, unrelated MLD, cooldowns, indices, timers\n",perms);
    event(1,1,DUAL,0); event(1,2,DUAL,0); event(1,3,DUAL,0);
    assert(g_algo.mbh->ix==2 && g_algo.mbh->next->ix==1 && g_algo.mbh->next->next->ix==0);
    event(3,1,"",0);
    assert(g_algo.mbh->ix==2 && g_algo.mbh->next->ix==1);
    event(3,2,"",0);
    char malformed[]="{\"CFG\":{\"eid\":3,\"re_mac\":\"02:00:00:00:00:03\",\"device_info\":null}}";
    assert(!sh_sta_del(&g_smarthaul,malformed) && root.num_repeaters==1);
    event(3,3,"",0);
    ap->mlo_num_links=3;
    ap->mlo_link_info[2].link_id=ap->mlo_link_info[2].wlc_unit=ap->mlo_link_info[2].bandidx=2;
    ap->mlo_link_info[2].pap_bssid=mac(12);
    for (int stop=0; stop<2; ++stop) {
        setenv("smarthaul_enable","1",1); setenv("sh_algo_stop","0",1);
        event(1,1,LINK2 "," DUAL,0); drain(); event(1,2,LINK2 "," DUAL,0); drain();
        setenv("smarthaul_enable",stop?"1":"0",1); setenv("sh_algo_stop",stop?"1":"0",1);
        int start=writes;
        for(int i=0;i<4;i++) {
            cap_fail_at=writes+1;
            tick(1);
            if(i==0 || writes==cap_fail_at+1) drain();
        }
        assert(writes-start==5); /* One healthy write, four retries on its peer. */
        cap_fail_at=0;
        int prior=writes; tick(1);
        for(int i=prior;i<writes;i++)drain();
        assert(g_algo.mbh->cur_linkset==7 && g_algo.mbh->next->cur_linkset==7);
        prior=writes; tick(3); assert(writes==prior);
        event(3,1,"",0); event(3,2,"",0);
    }
    puts("PASS two-peer stop/disable and recovery after repeated failure");
}

int main(int argc, char **argv) {
    struct sockaddr_un addr={.sun_family=AF_UNIX,.sun_path=CFGMNT_IPC_SOCKET_PATH};
    listener=socket(AF_UNIX,SOCK_STREAM|SOCK_NONBLOCK,0);
    assert(listener>=0 && bind(listener,(void *)&addr,sizeof(addr))==0 && !listen(listener,10));
    g_smarthaul.dev_info=&root;
    assert(sh_algo_init(&g_smarthaul)==SH_OK);
    algo_info=sh_algo_info_get();
    if (argc==1) timers();
    sh_mlo_info_t *ap=&root.local_dev.mlo_info;
    ap->mlo_num_links=2;
    for (int i=0; i<2; ++i) {
        ap->mlo_link_info[i].link_id=ap->mlo_link_info[i].wlc_unit=i;
        ap->mlo_link_info[i].bandidx=i ? 5 : 6;
        ap->mlo_link_info[i].pap_bssid=mac(10+i);
    }
    if (argc==2) {
        if (!strcmp(argv[1],"peers")) multi_peer_tests(ap);
        else if (!strcmp(argv[1],"matrix")) independent(ap);
        else ipc_tests(ap);
        close(listener);
        return 0;
    }
    sh_repeater_node_t node={0};
    add(&node,1);
    setenv("x_Setting","1",1); setenv("sw_mode","1",1); setenv("mld_enable","1",1);
    setenv("smart_haul_enable","1",1);
    tick(1); assert(writes==1 && !reads); drain(); /* OEM reset on disable */
    expect_status(0,0,0,0,0);
    setenv("bt10_mlo_latency","1",1);
    tick(3); expect_status(1,0,1,0,0);
    tick(1); expect_status(1,0,1,1,0);
    assert(writes==1);
    for (invalid=1;invalid<=6;++invalid) {
        tick(1); expect_status(1,0,0,0,0);
    }
    invalid=0;
    setenv("wl0_ifname","wrong/name",1);
    tick(4); expect_status(1,0,0,0,0);
    setenv("wl0_ifname","eth6",1);
    tick(4); expect_status(1,0,1,1,0);
    missing=1; tick(1); expect_status(1,0,0,0,0); missing=0;
    weak=1; tick(1); expect_status(1,0,0,0,0); weak=0;
    paused=1; tick(3); expect_status(1,0,0,0,0); paused=0;
    acked[0]=0; tick(1); expect_status(1,0,0,0,0);
    changed=1; tick(1); expect_status(1,0,0,0,0);
    node.mlo_info.mlo_link_info[1].pap_bssid=mac(10);
    tick(4); expect_status(1,0,0,0,0);
    node.mlo_info.mlo_link_info[1].pap_bssid=mac(11);
    assert(writes==1);
    puts("PASS opt-in observation, OEM gate, mapping, malformed reports, resets, idle, weak signal and channel change");

    setenv("smarthaul_enable","1",1); tick(4); expect_status(1,1,1,1,0);
    congested=1; tick(1); assert(writes==2); drain(); /* observe never vetoes */
    assert(g_algo.mbh->cur_linkset==2);
    congested=0; sh_reset_tidmap(); drain();
    setenv("bt10_mlo_latency","2",1);
    tick(3); expect_status(2,1,1,0,0);
    /* Station reports can fail while bs_data and channel counters are
     * still healthy. No pre-failure window may help veto a later change. */
    scb_fail=1; tick(2); expect_status(2,1,0,0,0);
    scb_fail=0; tick(1); expect_status(2,1,0,0,0);
    tick(2); expect_status(2,1,1,0,0);
    puts("PASS missing station statistics invalidate the entire assisted window");
    congested=1; tick(1); expect_status(2,1,1,1,1);
    assert(writes==3 && g_algo.mbh->cur_linkset==3);
    reversed=1; congested=0;
    tick(9); expect_status(2,1,1,0,0);
    tick(3); expect_status(2,1,1,1,0);
    setenv("cfg_obstatus","4",1); tick(1); expect_status(0,0,0,0,0);
    unsetenv("cfg_obstatus"); setenv("re_mode","1",1); tick(1); expect_status(0,0,0,0,0);
    unsetenv("re_mode"); setenv("x_Setting","0",1); tick(1); expect_status(0,0,0,0,0);
    setenv("x_Setting","1",1); tick(1); expect_status(2,1,0,0,0);
    setenv("bt10_mlo_latency","0",1); tick(1); expect_status(0,0,0,0,0);
    assert(writes==3);
    puts("PASS observer leaves vendor decisions untouched, assisted veto, 30s cooldown and pairing guards");
    ranking();
    assert(sh_del_bh(0)==SH_OK);
    close(listener);
    return 0;
}
"""

with tempfile.TemporaryDirectory() as directory:
    work = Path(directory)
    for header in ("wlutils.h", "rc.h", "libasuslog.h"):
        (work / header).touch()
    flags = os.getenv("JSON_C_FLAGS") or subprocess.check_output(
        ["pkg-config", "--cflags", "--libs", "json-c"], text=True)
    paths = ["src/include", "components/proto/include", "components/wlioctl/include",
             "src/shared/bcmwifi/include"]
    subprocess.run([os.getenv("CC", "cc"), "-std=gnu11", "-O2", "-pthread",
                    "-DBT10", "-DRTCONFIG_HND_ROUTER_BE_4916", "-I", work, "-I", RC,
                    *["-I" + str(SDK / p) for p in paths], "-x", "c", "-", "-x", "none",
                    *shlex.split(flags), "-o", work/"test"], input=TEST, text=True, check=True)
    runner = shlex.split(os.getenv("MLO_TEST_RUNNER", ""))
    subprocess.run([*runner, work/"test"], cwd=work, check=True, timeout=60)
    for suite in ("ipc", "peers", "matrix"):
        (work/suite).mkdir()
        subprocess.run([*runner, work/"test", suite], cwd=work/suite, check=True, timeout=120)
