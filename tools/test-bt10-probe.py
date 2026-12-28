"""Run the real echo parser, HTTP handler, and Stage 2 + 2026.17 async-worker fault-injection suite offline."""
import json, os, pathlib, shlex, subprocess as sp, tempfile
router = pathlib.Path(__file__).resolve().parents[1]/'asuswrt/release/src/router'
code = r'''
#define _GNU_SOURCE
#define BT10_PING "./fake-ping"
#include "shared/bt10_probe.h"
#include <assert.h>
#include <json.h>
#undef BT10_PROBE_LOCK
#undef BT10_PROBE_FILE
#define BT10_PROBE_LOCK "lock"
#define BT10_PROBE_FILE "probe"
#define BT10_PROBE_ARP "arp"
#define BT10_PROBE_BRIF "brif/"
#define BT10_PROBE_SYSNET "sysnet/"
#include <stdarg.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <net/if.h>
#include <linux/types.h>
#include <linux/sockios.h>
#include <linux/ethtool.h>
#include <poll.h>
#include <time.h>
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <unistd.h>

/* Shared state visible across fork() between parent and real access_sta_worker child. */
struct mock_shared {
    volatile int64_t tick;
    volatile int active_scn;
    volatile int unit;
    volatile int bss;
    volatile int aid;
    volatile int age;
    volatile int psm;
    volatile int authorized;
    volatile int duplicate;
    volatile int unsupported;
    volatile int force_sta_fail;
    volatile int nv_radio_off[3];
    volatile int nv_wl0_1_off;
    volatile int nv_wl0_2_off;
    volatile int nv_re_mode;
    volatile int nv_wl1_mode_empty;
    volatile int blocked_mode; /* 0=none, 1=prefix wl0, 2=exact wl0.1, 3=exact wl0.2, 4=exact wl1 */
    volatile unsigned blocked_ethtool_hits;
    volatile unsigned blocked_devpriv_hits;
    volatile unsigned wl01_ethtool_hits;
    volatile unsigned wl01_devpriv_hits;
    volatile unsigned reads;
    volatile unsigned parent_loop_ioctl_hits;
    volatile unsigned worker_steady_non_sta_hits;
    volatile int in_120s_loop;
    volatile int slow_block_active;
    volatile int64_t slow_block_until;
    volatile int stop_block;
    volatile int tail_scan_active;
    volatile unsigned tail_scan_vifs;
    volatile int extra_vifs_enabled;
    volatile pid_t tail_scan_child_pid;
    volatile int force_child_sigterm_ign;
    volatile int child_in_sleep;
};
static struct mock_shared *sh;
static pid_t parent_test_pid;
static int64_t child_clock_bias;

static int64_t send_tick=-1, last_wire_send_us=-1, min_send_gap_us=0x7fffffff;
static int wire=-1, last_dgram_fd=-1, queued, sent_calls;
static int drop_seq=5, inject_eintr_done=0, fake_soerr=0;
static unsigned char reply[84];
static unsigned char delayed_reply[84];
static int delayed_valid=0;
static int64_t delayed_deliver_at=0;
static const unsigned char client_ea[6]={0x02,0x11,0x22,0x33,0x44,0x55};
static unsigned last_read_ap_slot_disable_fired=0;
static unsigned poll_tail_calls=0, poll_tail_zero_calls=0;
static int p1_2_frozen_captured=0;
static pid_t p1_2_saved_wpid=-1;
static int64_t p2_3_tail_start_us=0;

static int64_t real_monotonic_us(void) {
    struct timespec ts;
    assert(clock_gettime(CLOCK_MONOTONIC, &ts)==0);
    return (int64_t)ts.tv_sec*1000000LL + ts.tv_nsec/1000LL;
}

static int is_worker_child(void) { return getpid()!=parent_test_pid; }

static int clock_fake(clockid_t which,struct timespec *t) {
    assert(which==CLOCK_MONOTONIC);
    int64_t v = sh->tick + (is_worker_child() ? child_clock_bias : 0);
    t->tv_sec=v/1000000;
    t->tv_nsec=v%1000000*1000;
    return 0;
}
static int socket_fake(int family,int kind,int proto) {
    if(family==AF_INET && kind==(SOCK_DGRAM|SOCK_CLOEXEC) && proto==0)
        return last_dgram_fd=open("/dev/null",O_RDONLY|O_CLOEXEC);
    assert(family==AF_INET && kind==(SOCK_RAW|SOCK_NONBLOCK|SOCK_CLOEXEC) && proto==IPPROTO_ICMP);
    return wire=open("/dev/null",O_RDONLY|O_CLOEXEC);
}
static int bind_fake(int fd,int level,int opt,const void *v,socklen_t n) {
    assert(fd==wire && level==SOL_SOCKET && opt==SO_BINDTODEVICE && n==4 && !memcmp(v,"br0",4));
    return 0;
}
static int connect_fake(int fd,const struct sockaddr *a,socklen_t n) {
    const struct sockaddr_in *to=(void *)a;
    assert(fd==wire && n==sizeof(*to) && to->sin_family==AF_INET &&
           ntohl(to->sin_addr.s_addr)==0xc0a80806);
    return 0;
}
static int getsockopt_fake(int fd,int level,int opt,void *val,socklen_t *len) {
    assert(fd==wire && level==SOL_SOCKET && opt==SO_ERROR && val && len && *len>=sizeof(int));
    *(int *)val=fake_soerr;
    *len=sizeof(int);
    return 0;
}
static void arp(const char *line);
static int dev_is_blocked(const char *dev) {
    int m=sh->blocked_mode;
    if(m==1) return !strncmp(dev,"wl0",3);
    if(m==2) return !strcmp(dev,"wl0.1");
    if(m==3) return !strcmp(dev,"wl0.2");
    if(m==4) return !strcmp(dev,"wl1");
    return 0;
}
static int worker_is_active(void);
static void record_wl_ioctl(const char *dev, unsigned long req) {
    if(!is_worker_child() && sh->in_120s_loop && worker_is_active())
        __sync_fetch_and_add(&sh->parent_loop_ioctl_hits, 1);
    if(!strcmp(dev,"wl0.1")) {
        if(req==SIOCETHTOOL) __sync_fetch_and_add(&sh->wl01_ethtool_hits, 1);
        else if(req==SIOCDEVPRIVATE) __sync_fetch_and_add(&sh->wl01_devpriv_hits, 1);
    }
    if(dev_is_blocked(dev)) {
        if(req==SIOCETHTOOL) __sync_fetch_and_add(&sh->blocked_ethtool_hits, 1);
        else if(req==SIOCDEVPRIVATE) __sync_fetch_and_add(&sh->blocked_devpriv_hits, 1);
    }
}
static int ioctl_fake(int fd, unsigned long req, ...);
static unsigned current_client_slot(void);
static int worker_is_busy(void);
static int worker_has_pre_for(unsigned slot);
static pid_t worker_pid_now(void);
static void p1_2_capture_frozen(void);
static int poll_fake(struct pollfd *events,nfds_t n,int timeout) {
    if(n==1) {
        assert(timeout>=0 && timeout<=1500);
        int64_t r0=real_monotonic_us();
        if(sh->active_scn==32 && sh->tail_scan_active && !p2_3_tail_start_us && sh->in_120s_loop)
            p2_3_tail_start_us=r0;
        int pr=poll(events, 1, timeout);
        int64_t r1=real_monotonic_us();
        if(pr==0 && r1>r0)
            sh->tick += (r1 - r0);
        return pr;
    }
    assert((n==2 || n==3) && timeout>=0 && timeout<=1000);
    sh->in_120s_loop=1;
    if(sh->active_scn==29 && current_client_slot()>=120) {
        poll_tail_calls++;
        if(timeout==0) poll_tail_zero_calls++;
        assert(poll_tail_calls < 200);
    }
    if(sh->active_scn==30 && events[1].fd>=0 && worker_pid_now()>0)
        p1_2_saved_wpid=worker_pid_now();
    if(sh->active_scn==30 && events[1].fd<0 && !p1_2_frozen_captured) {
        assert(n==3 && events[2].fd==-1 && !worker_is_active());
        p1_2_capture_frozen();
        p1_2_frozen_captured=1;
        /* Advance virtual clock past child's 2.5s slow block while fake-ping stays alive */
        sh->tick += 3000000;
    }
    events[1].revents=0;
    if(n==3) events[2].revents=0;

    /* If worker child has an in-flight non-blocking request, give real OS pipe
     * a short real-time window so fast requests finish deterministically before
     * advancing virtual tick. If child is intentionally in simulated D-state
     * slow block (tick < slow_block_until), do NOT wait — return immediately! */
    if(n==3 && events[2].fd>=0 && worker_is_busy()) {
        for(int spin=0; spin<200; spin++) {
            struct pollfd wp={events[2].fd, POLLIN, 0};
            if(poll(&wp, 1, 1)>0) {
                events[2].revents=wp.revents;
                break;
            }
            __sync_synchronize();
            if(sh->slow_block_active && sh->tick < sh->slow_block_until)
                break;
        }
    }

    int r=0;
    if(events[0].fd>=0) {
        int ping_wait=(sh->active_scn==30 && events[1].fd<0) ? timeout : 5;
        int pr=poll(events,1,ping_wait);
        assert(pr>=0);
        r+=pr;
    }
    if(n==3 && events[2].fd>=0 && !events[2].revents) {
        struct pollfd wp={events[2].fd, POLLIN, 0};
        if(poll(&wp, 1, 0)>0) events[2].revents=wp.revents;
    }
    if(n==3 && events[2].revents) r++;

    /* Check if delayed 5.8s reply (scn 26) is due now */
    if(delayed_valid && events[1].fd>=0 && sh->tick >= delayed_deliver_at) {
        events[1].revents=POLLIN;
        r++;
    } else if(queued && events[1].fd>=0 && !(n==3 && events[2].revents)) {
        /* seq 10 (sent_calls==11) simulates an awake->PS transition right at send()
         * that experienced PS buffering delay (116.912 ms); it must be flagged
         * as ps_transition and NOT pollute ps_off! */
        sh->tick+=(sh->active_scn==0 && (sent_calls==11 || sent_calls%2==0))?116912:3120;
        events[1].revents=POLLIN;
        r++;
    } else if(!r) {
        int64_t step_us = (int64_t)timeout*1000;
        int64_t target = sh->tick + step_us;
        int wake_delayed = 0;
        if(delayed_valid && events[1].fd>=0 && sh->tick < delayed_deliver_at &&
           delayed_deliver_at <= target) {
            target = delayed_deliver_at;
            wake_delayed = 1;
        }
        if(n==3 && events[2].fd>=0 && sh->slow_block_active &&
           sh->tick < sh->slow_block_until && sh->slow_block_until <= target) {
            target = sh->slow_block_until;
            wake_delayed = (delayed_valid && events[1].fd>=0 && delayed_deliver_at <= target);
        }
        sh->tick = target;
        if(wake_delayed) {
            events[1].revents=POLLIN;
            r++;
        }
        /* After advancing virtual tick, wake any child whose simulated D-state
         * slow block just expired! */
        if(n==3 && events[2].fd>=0 && sh->slow_block_active && sh->tick >= sh->slow_block_until) {
            for(int spin=0; spin<200; spin++) {
                struct pollfd wp={events[2].fd, POLLIN, 0};
                if(poll(&wp, 1, 2)>0) {
                    events[2].revents=wp.revents;
                    r++;
                    break;
                }
            }
        }
    }

    if(events[1].fd>=0) {
        if(sh->active_scn==4 && sent_calls==20 && !queued && !worker_is_busy()) {
            /* Inject a 2625 ms scheduler stall from due(20)-25ms -> 2600 ms past due(20). */
            sh->tick+=2625000;
            sh->active_scn=40;
        }
        if(sh->active_scn==9 && sent_calls==18 && !queued) {
            /* Non-fatal POLLERR with SO_ERROR=EHOSTUNREACH. */
            fake_soerr=EHOSTUNREACH;
            events[1].revents|=POLLERR;
            sh->active_scn=90;
            if(!r) r=1;
        }
        if(sh->active_scn==10) {
            if(sent_calls==25 || sent_calls==26)
                arp("192.168.8.6 0x1 0x0 02:11:22:33:44:55 * br0\n");
            else
                arp("192.168.8.6 0x1 0x2 02:11:22:33:44:55 * br0\n");
        }
        if(sh->active_scn==13 && sent_calls==10) {
            arp("192.168.8.6 0x1 0x2 02:11:22:33:44:99 * br0\n");
        }
        if(sh->active_scn==28 && sent_calls==17) {
            /* Hijack while worker is blocked in 6.5s D-state ioctl on slot 15! */
            arp("192.168.8.6 0x1 0x2 02:11:22:33:44:99 * br0\n");
        }
        if(sh->active_scn==30 && sent_calls==10) {
            /* [P1-2] Hijack at slot 10 while worker has a 2.5s slow PRE(9) in flight! */
            arp("192.168.8.6 0x1 0x2 02:11:22:33:44:99 * br0\n");
        }
        if(sh->active_scn==31 && current_client_slot()==20 && worker_has_pre_for(20) && !queued) {
            /* [P1-3] Fast PRE(20) received at due(20)-15ms; inject 410ms parent delay past due(20)
             * so sample-to-send gap is 425,000 us (> 25ms) while slot is still <= 500ms late! */
            sh->tick += 410000;
            sh->active_scn=310;
        }
        if(sh->active_scn==15 && sent_calls==5 && !queued) {
            /* Fatal POLLNVAL must abort with reason="error" and err_no=EBADF. */
            events[1].revents=POLLNVAL;
            sh->active_scn=150;
            if(!r) r=1;
        }
        if(sh->active_scn==17 && events[0].fd<0 && !queued) {
            /* After fake-ping completes, inject 135s stall: skips slots 1..119 and exits main() loop. */
            sh->tick+=135000000;
            sh->active_scn=170;
        }
        if(sh->active_scn==18 && sent_calls==10) {
            /* Two conflicting valid unicast MACs for same IP on br0 -> arp_rc == -1 -> ACC_HIJACK. */
            arp("192.168.8.6 0x1 0x2 02:11:22:33:44:55 * br0\n"
                "192.168.8.6 0x1 0x2 02:11:22:33:44:99 * br0\n");
            sh->active_scn=180;
        }
        if(sh->active_scn==19 && sent_calls==30 && !queued && !worker_is_busy()) {
            /* 725ms wakeup delay right before slot 30 (due(30)-25ms + 725ms = due(30)+700ms):
             * must skip BEFORE dispatching PRE(30)! */
            sh->tick+=725000;
            sh->active_scn=190;
        }
        if(sh->active_scn==20 && sent_calls==20 && !queued && !worker_is_busy()) {
            /* [R2-A-P2-1] Mid-run wl0_radio="0" disable (IFF_UP + br0/brif retained) -> tx_sent>0 "done" finalize. */
            assert(sh->wl01_ethtool_hits>0 && sh->wl01_devpriv_hits>0);
            sh->nv_radio_off[0]=1;
            sh->blocked_mode=1;
            sh->blocked_ethtool_hits=0; sh->blocked_devpriv_hits=0;
            __sync_synchronize();
            last_read_ap_slot_disable_fired=1;
            sh->active_scn=200;
        }
        if(sh->active_scn==21 && sent_calls==20 && !queued && !worker_is_busy()) {
            /* [R2-A-P2-1] Mid-run wl0.1_bss_enabled="0" disable (IFF_UP + br0/brif retained) -> tx_sent>0 "done" finalize. */
            assert(sh->wl01_ethtool_hits>0 && sh->wl01_devpriv_hits>0);
            sh->nv_wl0_1_off=1;
            sh->blocked_mode=2;
            sh->blocked_ethtool_hits=0; sh->blocked_devpriv_hits=0;
            __sync_synchronize();
            last_read_ap_slot_disable_fired=1;
            sh->active_scn=210;
        }
        if(sh->active_scn==22 && current_client_slot()==10 && !queued && !worker_is_busy()) {
            /* [R2-A-P2-1] Mid-run wl0_radio="0" disable -> tx_sent==0 "error" finalize (step_access path). */
            assert(sh->wl01_ethtool_hits>0 && sh->wl01_devpriv_hits>0);
            sh->nv_radio_off[0]=1;
            sh->blocked_mode=1;
            sh->blocked_ethtool_hits=0; sh->blocked_devpriv_hits=0;
            __sync_synchronize();
            last_read_ap_slot_disable_fired=1;
            sh->active_scn=220;
        }
        if(sh->active_scn==23 && events[0].fd<0 && !queued && !worker_is_busy()) {
            /* [R2-A-P2-1] Mid-run wl0.1_bss_enabled="0" disable + 135s stall -> tx_sent==0 "error" finalize (main path). */
            assert(sh->wl01_ethtool_hits>0 && sh->wl01_devpriv_hits>0);
            sh->nv_wl0_1_off=1;
            sh->blocked_mode=2;
            sh->blocked_ethtool_hits=0; sh->blocked_devpriv_hits=0;
            __sync_synchronize();
            last_read_ap_slot_disable_fired=1;
            sh->tick+=135000000;
            sh->active_scn=230;
        }
    }
    return r;
}
static ssize_t recv_fake(int fd,void *buf,size_t size,int flags) {
    assert(fd==wire && size>=sizeof(reply) && flags==0);
    if(delayed_valid && sh->tick >= delayed_deliver_at) {
        memcpy(buf, delayed_reply, sizeof(delayed_reply));
        delayed_valid=0;
        return sizeof(delayed_reply);
    }
    if(!queued) { errno=EAGAIN; return -1; }
    memcpy(buf,reply,sizeof(reply));queued=0;
    return sizeof(reply);
}
static ssize_t send_fake(int fd,const void *buf,size_t size,int flags);
#define clock_gettime clock_fake
#define socket socket_fake
#define setsockopt bind_fake
#define getsockopt getsockopt_fake
#define connect connect_fake
#define poll(f,n,m) poll_fake(f,n,m)
#define recv recv_fake
#define send send_fake
#define ioctl ioctl_fake
#define main worker
#include "rc/bt10_probe.c"
#undef main
#undef ioctl
#undef clock_gettime
#undef socket
#undef setsockopt
#undef getsockopt
#undef connect
#undef poll
#undef recv
#undef send
static unsigned current_client_slot(void) { return client.slot; }
static int worker_is_busy(void) { return acc_worker.active && acc_worker.busy; }
static int worker_is_active(void) { return acc_worker.active; }
static int worker_has_pre_for(unsigned slot) { return acc_worker.active && acc_worker.pre_valid && acc_worker.pre_seq==slot; }
static pid_t worker_pid_now(void) { return acc_worker.pid; }
static struct access_path p1_2_frozen_snap;
static void p1_2_capture_frozen(void) { p1_2_frozen_snap = client; }

static int mock_wl_iovar_getint(const char *dev,const char *name,int *v){
    if(!strcmp(name,"ap")){
        if(sh->extra_vifs_enabled && !strncmp(dev,"wl",2) && dev[3]=='.') { *v=1; return 0; }
        *v=(!strcmp(dev,"wl0.1") || !strcmp(dev,"wl1.1") || !strcmp(dev,"wl1.2") || !strcmp(dev,"wl2.1"))?1:0;
        return 0;
    }
    assert(!strcmp(name,"wme_apsd") || !strcmp(name,"wme_bss_disable"));
    *v=sh->unsupported?3:!strcmp(name,"wme_apsd");
    return 0;
}
static int mock_wl_ioctl(const char *dev,int cmd,void *v,int len){
    if(cmd==WLC_GET_UP){
        assert(len==4);
        if(sh->active_scn==32 && probe_band_has_start && sh->tail_scan_active) {
            /* [P2-3] Simulate single D-state blocking ioctl (6.5s) on first tail-scan VIF */
            sh->tail_scan_child_pid=getpid();
            __sync_synchronize();
            struct timespec ts={6, 500000000L};
            nanosleep(&ts, NULL);
        }
        *(int *)v=1;
        return 0;
    }
    if(cmd==WLC_GET_ASSOCLIST){
        struct { uint32_t count; unsigned char ea[512][6]; } *list=v;
        assert(len>=3076);
        int u=dev[2]-'0';
        if(sh->active_scn==27 && probe_band_has_start && sh->tail_scan_active) {
            /* Each VIF assoclist takes 600ms during end tail scan (10 VIFs = 6.0s unbounded) */
            __sync_fetch_and_add(&sh->tail_scan_vifs, 1);
            sh->tick += 600000;
        }
        if(!strcmp(dev,"wl0.1") || !strcmp(dev,"wl1.1") || !strcmp(dev,"wl2.1")){
            list->count=(u==0)?2:1;
            unsigned char sta[6]={0x02,0xaa,0xbb,0xcc,0xdd,(unsigned char)u};
            memcpy(list->ea[0],sta,6);
            if(u==0){
                /* Backhaul WDS STA on wl0.1 must be excluded from fronthaul counts. */
                unsigned char bh[6]={0x02,0xaa,0xbb,0xcc,0xee,0x00};
                memcpy(list->ea[1],bh,6);
            }
            return 0;
        }
        list->count=0;
        return 0;
    }
    assert(len==4 && (cmd==WLC_GET_BCNPRD || cmd==WLC_GET_DTIMPRD));
    *(int *)v=cmd==WLC_GET_BCNPRD?100:1;
    return sh->unsupported?-1:0;
}
static int mock_wl_iovar_getbuf(const char *dev,const char *key,const void *in,int len,void *out,int cap);
static int ioctl_fake(int fd, unsigned long req, ...) {
    va_list ap;
    va_start(ap, req);
    struct ifreq *ifr=va_arg(ap, struct ifreq *);
    va_end(ap);
    assert(fd>=0 && fd==last_dgram_fd && ifr && ifr->ifr_name[0]);
    record_wl_ioctl(ifr->ifr_name, req);
    /* Steady-state 0-ioctl verification: during normal PRE on verified wl1.1/wl0.1,
     * worker must NOT issue SIOCETHTOOL, WLC_GET_UP, ap, or bss ioctls! */
    if(is_worker_child() && probe_req_buf.kind==ACC_REQ_PRE && probe_req_buf.iface_verified &&
       sh->active_scn==24 && probe_req_buf.seq>0 && probe_req_buf.seq<15) {
        if(req==SIOCETHTOOL) __sync_fetch_and_add(&sh->worker_steady_non_sta_hits, 1);
    }
    if(req==SIOCETHTOOL) {
        struct ethtool_drvinfo *info=(struct ethtool_drvinfo *)ifr->ifr_data;
        assert(info && info->cmd==ETHTOOL_GDRVINFO);
        strcpy(info->driver, "wl0");
        return 0;
    }
    assert(req==SIOCDEVPRIVATE);
    struct bt10_wl_ioc_req *wreq=(struct bt10_wl_ioc_req *)ifr->ifr_data;
    assert(wreq && wreq->ioc.set==0);
    assert(wreq->driver_pad[0]==0 && wreq->driver_pad[1]==0);
    if(wreq->ioc.cmd==WLC_GET_VAR) {
        assert(wreq->ioc.buf && wreq->ioc.len>0);
        char key[32];
        size_t klen=strnlen((const char *)wreq->ioc.buf, sizeof(key)-1);
        assert(klen>0 && klen<sizeof(key)-1 && ((const char *)wreq->ioc.buf)[klen]=='\0');
        memcpy(key, wreq->ioc.buf, klen+1);
        if(is_worker_child() && probe_req_buf.kind==ACC_REQ_PRE && probe_req_buf.iface_verified &&
           sh->active_scn==24 && probe_req_buf.seq>0 && probe_req_buf.seq<15 &&
           strcmp(key,"sta_info")!=0) {
            __sync_fetch_and_add(&sh->worker_steady_non_sta_hits, 1);
        }
        if(!strcmp(key,"bss")) {
            int32_t idx=0, bss_up=0;
            assert(wreq->ioc.len>=8);
            memcpy(&idx, (const char *)wreq->ioc.buf + klen + 1, sizeof(idx));
            assert(idx==-1);
            if(sh->extra_vifs_enabled && !strncmp(ifr->ifr_name,"wl",2) && ifr->ifr_name[3]=='.')
                bss_up=1;
            else
                bss_up=(!strcmp(ifr->ifr_name,"wl0.1") || !strcmp(ifr->ifr_name,"wl1.1") ||
                        !strcmp(ifr->ifr_name,"wl1.2") || !strcmp(ifr->ifr_name,"wl2.1")) ? 1 : 0;
            memcpy(wreq->ioc.buf, &bss_up, sizeof(bss_up));
            return 0;
        }
        if(!strcmp(key,"ap") || !strcmp(key,"wme_apsd") || !strcmp(key,"wme_bss_disable")) {
            int v=0;
            int rc=mock_wl_iovar_getint(ifr->ifr_name, key, &v);
            if(rc) { errno=EOPNOTSUPP; return -1; }
            assert(wreq->ioc.len>=sizeof(v));
            memcpy(wreq->ioc.buf, &v, sizeof(v));
            return 0;
        }
        if(!strcmp(key,"sta_info")) {
            unsigned char mac_in[6];
            assert(wreq->ioc.len >= klen + 1 + 6);
            memcpy(mac_in, (const char *)wreq->ioc.buf + klen + 1, 6);
            int rc=mock_wl_iovar_getbuf(ifr->ifr_name, key, mac_in, 6, wreq->ioc.buf, (int)wreq->ioc.len);
            if(rc) { errno=ENODEV; return -1; }
            return 0;
        }
        if(!strcmp(key,"chanim_stats")) {
            wl_chanim_stats_t req_copy;
            assert(wreq->ioc.len >= klen + 1 + offsetof(wl_chanim_stats_t, stats));
            memcpy(&req_copy, (const char *)wreq->ioc.buf + klen + 1, offsetof(wl_chanim_stats_t, stats));
            int rc=mock_wl_iovar_getbuf(ifr->ifr_name, key, &req_copy,
                                        (int)offsetof(wl_chanim_stats_t, stats),
                                        wreq->ioc.buf, (int)wreq->ioc.len);
            if(rc) { errno=ENODEV; return -1; }
            return 0;
        }
        assert(0 && "unexpected WLC_GET_VAR iovar");
    }
    if(is_worker_child() && probe_req_buf.kind==ACC_REQ_PRE && probe_req_buf.iface_verified &&
       sh->active_scn==24 && probe_req_buf.seq>0 && probe_req_buf.seq<15) {
        __sync_fetch_and_add(&sh->worker_steady_non_sta_hits, 1);
    }
    int rc=mock_wl_ioctl(ifr->ifr_name, (int)wreq->ioc.cmd, wreq->ioc.buf, (int)wreq->ioc.len);
    if(rc) { errno=EOPNOTSUPP; return -1; }
    return 0;
}
static ssize_t send_fake(int fd,const void *buf,size_t size,int flags) {
    struct access_echo e;
    assert(fd==wire && size==sizeof(e) && size==64 && flags==0 && !queued);
    memcpy(&e,buf,size);
    unsigned seq=ntohs(e.seq);
    assert(!echo_sum(&e) && e.type==8);
    if(sh->active_scn==5 && seq==12){ errno=EAGAIN; sh->active_scn=50; return -1; }
    if(sh->active_scn==6 && seq==13){ errno=ENOBUFS; sh->active_scn=60; return -1; }
    if(sh->active_scn==7 && seq==14 && !inject_eintr_done){
        inject_eintr_done=1;
        errno=EINTR;
        return -1;
    }
    if(sh->active_scn==8 && seq==16){ errno=EHOSTUNREACH; sh->active_scn=80; return -1; }
    if(sh->active_scn==16 || (sh->active_scn==17 && seq==0) ||
       sh->active_scn==22 || sh->active_scn==220 ||
       ((sh->active_scn==23 || sh->active_scn==230) && seq==0)){ errno=EAGAIN; return -1; }
    if(last_wire_send_us>=0){
        int64_t g=sh->tick-last_wire_send_us;
        if(g<min_send_gap_us) min_send_gap_us=g;
    }
    last_wire_send_us=sh->tick;
    unsigned char pkt[84]={0};
    pkt[0]=0x45;pkt[9]=IPPROTO_ICMP;
    pkt[12]=192;pkt[13]=168;pkt[14]=8;pkt[15]=6;
    e.type=0;e.sum=0;e.sum=echo_sum(&e);
    memcpy(pkt+20,&e,size);
    if(sh->active_scn==26 && seq==10) {
        /* Delay seq 10 echo reply by exactly 5.8s (within 10s accept_echo window). */
        memcpy(delayed_reply, pkt, sizeof(pkt));
        delayed_deliver_at = sh->tick + 5800000LL;
        delayed_valid = 1;
        queued = 0;
    } else {
        memcpy(reply, pkt, sizeof(pkt));
        queued=(int)seq!=drop_seq;
    }
    send_tick=sh->tick;
    sent_calls++;
    return size;
}
static void replay_packets(void) {
    struct access_run r={.origin=1000000,.sent_us={1000000}};
    struct sample s={.sent=1};
    struct access_echo e=make_echo(0,1000000);
    unsigned char b[84]={0x45};
    b[9]=IPPROTO_ICMP;
    assert(inet_pton(AF_INET,"192.168.8.6",&r.peer.sin_addr)==1);
    memcpy(b+12,&r.peer.sin_addr,4);
    e.type=0;e.sum=0;e.sum=echo_sum(&e);memcpy(b+20,&e,64);
    accept_echo(&r,&s,b,83,1000100);
    accept_echo(&r,&s,b,84,11000001); /* > 10.0s window rejected */
    accept_echo(&r,&s,b,84,999999);   /* before send rejected */
    for(int i=0;i<84;i++) {
        if(i!=0 && i!=9 && i<12) continue;
        if(i>=16 && i<20) continue;
        b[i]^=1;accept_echo(&r,&s,b,84,1000100);b[i]^=1;
    }
    for(int m=0;m<5;m++){
        struct access_echo bad=e;
        if(!m) bad.seq=htons(1);
        if(m==1) bad.id++;
        if(m==2) bad.stamp[0]++;
        if(m==3) bad.code=1;
        if(m==4) bad.pad[4]=1;
        bad.sum=0;bad.sum=echo_sum(&bad);memcpy(b+20,&bad,64);
        accept_echo(&r,&s,b,84,1000100);
    }
    assert(s.n==0);
    memcpy(b+20,&e,64);
    /* Verify 5.8s delayed reply accepted cleanly under 10s window */
    {
        struct sample s58={.sent=1};
        accept_echo(&r,&s58,b,84,6800000);
        assert(s58.n==1 && s58.ms[0]==5800.0);
    }
    accept_echo(&r,&s,b,84,1000100);
    accept_echo(&r,&s,b,84,1000200);
    assert(s.n==1 && s.ms[0]==0.1 && access_due(&r,119)==120000000);
}

char *nvram_get(const char *name) {
    if(!strcmp(name,"lan_ipaddr")) return "192.168.8.1";
    if(!strcmp(name,"lan_netmask")) return "255.255.255.0";
    if(!strcmp(name,"re_mode")) return sh->nv_re_mode ? "1" : "0";
    if(!strcmp(name,"sta_phy_ifnames")) return "wl2 wl1 wl0";
    if(!strcmp(name,"sta_ifnames")) return "";
    if(!strcmp(name,"wl0_radio")) return sh->nv_radio_off[0] ? "0" : "1";
    if(!strcmp(name,"wl1_radio")) return sh->nv_radio_off[1] ? "0" : "1";
    if(!strcmp(name,"wl2_radio")) return sh->nv_radio_off[2] ? "0" : "1";
    if(!strcmp(name,"wl0_bss_enabled")) return "1";
    if(!strcmp(name,"wl1_bss_enabled")) return "1";
    if(!strcmp(name,"wl2_bss_enabled")) return "1";
    if(!strcmp(name,"wl0_mode")) return "ap";
    if(!strcmp(name,"wl1_mode")) return sh->nv_wl1_mode_empty ? "" : "ap";
    if(!strcmp(name,"wl2_mode")) return "ap";
    if(!strcmp(name,"wl0.1_bss_enabled")) return sh->nv_wl0_1_off ? "0" : "1";
    if(!strcmp(name,"wl0.2_bss_enabled")) return sh->nv_wl0_2_off ? "0" : "1";
    if(!strcmp(name,"wl1.1_bss_enabled") ||
       !strcmp(name,"wl1.2_bss_enabled") || !strcmp(name,"wl2.1_bss_enabled"))
        return "1";
    if(sh->extra_vifs_enabled && !strncmp(name,"wl",2) && strstr(name,"_bss_enabled"))
        return "1";
    if(!strncmp(name,"wl",2) && strstr(name,"_mode"))
        return "ap";
    return NULL;
}

static void child_simulate_block(int64_t dur_us) {
    int64_t t0 = sh->tick;
    sh->slow_block_until = t0 + dur_us;
    __sync_synchronize();
    sh->slow_block_active = 1;
    __sync_synchronize();
    while(sh->tick < sh->slow_block_until && !sh->stop_block)
        usleep(1000);
    sh->slow_block_active = 0;
    __sync_synchronize();
}

static int mock_wl_iovar_getbuf(const char *dev,const char *key,const void *in,int len,void *out,int cap)
{
    if(!strcmp(key,"chanim_stats")){
        wl_chanim_stats_t *r=out;
        assert(cap>=(int)sizeof(*r));
        int u=dev[2]-'0';
        memset(out,0,(size_t)cap);
        r->version=WL_CHANIM_STATS_VERSION_4;
        r->count=1;
        r->buflen=sizeof(*r);
        r->stats[0].acc_ms=100;
        r->stats[0].bgnoise=-91+u*3;
        r->stats[0].glitchcnt=(uint32_t)(u+1);
        r->stats[0].acc_ccastats[CCASTATS_TXOP]=90000-u*5000;
        r->stats[0].acc_ccastats[CCASTATS_OBSS]=1000+u*2000;
        return 0;
    }
    sta_info_t *v=out;
    assert(!strcmp(key,"sta_info") && len==6 && cap>=(int)sizeof(*v));
    /* Passive tri-band snapshot STAs (02:aa:bb:cc:dd:0u and backhaul 02:aa:bb:cc:ee:00) */
    const unsigned char *ea=in;
    if(ea[1]==0xaa && ea[2]==0xbb && ea[3]==0xcc){
        memset(v,0,sizeof(*v));
        v->ver=WL_STA_VER_8; v->len=sizeof(*v);
        memcpy(&v->ea,in,6);
        if(ea[4]==0xee){
            v->flags=WL_STA_ASSOC|WL_STA_AUTHO|WL_STA_WDS;
            v->aid=99;
            return 0;
        }
        int u=ea[5];
        int phase=probe_band_has_start?1:0;
        v->aid=(uint16_t)(20+u);
        v->in=(uint32_t)(50+phase*120);
        v->flags=WL_STA_ASSOC|WL_STA_AUTHO|(u==1?WL_STA_PS:0);
        v->tx_pkts_total=(uint32_t)(1000+phase*(100*(u+1)));
        v->tx_pkts_retries=(uint32_t)(10+phase*(u+1));
        v->tx_pkts_retry_exhausted=(uint32_t)(phase*u);
        return 0;
    }
    if(sh->force_sta_fail) return -1;
    if(is_worker_child() && memcmp(in,client_ea,6)==0) {
        unsigned cur_slot = probe_req_buf.seq;
        int is_pre = (probe_req_buf.kind==ACC_REQ_PRE);
        int is_post = (probe_req_buf.kind==ACC_REQ_POST);
        if(is_pre) {
            if(sh->active_scn==11 && (cur_slot==30 || cur_slot==31))
                return -1;
            if(sh->active_scn==12){
                if(cur_slot==20){ sh->unit=1; sh->bss=1; sh->aid=22; sh->age=5; }
                else if(cur_slot==50){ sh->unit=2; sh->bss=1; sh->aid=33; sh->age=5; }
            }
            if(sh->active_scn==14 && cur_slot==10)
                sh->unsupported=1;
        }
        if(!sh->duplicate && (dev[2]!='0'+sh->unit || (dev[3] ? atoi(dev+4):0)!=sh->bss))
            return -1;
        __sync_fetch_and_add(&sh->reads, 1);
        if(is_pre) {
            sh->psm = (int)(cur_slot % 2);
            if(sh->active_scn==0 && cur_slot==4) child_simulate_block(26000);
            else if(sh->active_scn==1 && cur_slot==31) child_simulate_block(150000);
            else if(sh->active_scn==2 && cur_slot==4) child_simulate_block(250000);
            else if(sh->active_scn==3 && cur_slot==15) child_simulate_block(650000);
            else if((sh->active_scn==24 || sh->active_scn==28) && cur_slot==15) child_simulate_block(6500000);
            else if(sh->active_scn==25) child_simulate_block(5000000);
            else if(sh->active_scn==30 && cur_slot==9) {
                child_simulate_block(2500000);
                sh->unit=2; sh->bss=2; sh->aid=77; sh->age=1;
            }
            else if(sh->active_scn==33) {
                if(sh->force_child_sigterm_ign) signal(SIGTERM, SIG_IGN);
                sh->child_in_sleep=1;
                __sync_synchronize();
                struct timespec ts={5, 0};
                nanosleep(&ts, NULL);
            }
            else child_clock_bias += 500;
            sh->age++;
        } else if(is_post) {
            if(sh->active_scn==29 && cur_slot==119) {
                child_simulate_block(300000);
            } else {
                child_clock_bias += 500;
            }
            if(sh->active_scn==0 && cur_slot==10) sh->psm=1;
            else if(sh->active_scn==0 && cur_slot==11) sh->psm=0;
            else sh->psm=(int)(cur_slot%2);
        } else {
            if(sh->active_scn==29 && probe_req_buf.kind==ACC_REQ_FINAL)
                child_simulate_block(300000);
            else
                child_clock_bias += 500;
        }
        v->aid=sh->aid; v->in=sh->age;
        v->ver=WL_STA_VER_8; v->len=sizeof(*v);
        memcpy(&v->ea,in,6);
        v->flags=WL_STA_ASSOC | WL_STA_APSD_BE | WL_STA_APSD_VO |
            (sh->authorized?WL_STA_AUTHO:0) | (sh->psm?WL_STA_PS:0);
        v->srssi=-52;
        return 0;
    }
    if(!sh->duplicate && (dev[2]!='0'+sh->unit || (dev[3] ? atoi(dev+4):0)!=sh->bss)) return -1;
    v->aid=sh->aid; v->in=sh->age;
    v->ver=WL_STA_VER_8;v->len=sizeof(*v);
    memcpy(&v->ea,in,6);
    v->flags=WL_STA_ASSOC | WL_STA_APSD_BE | WL_STA_APSD_VO |
        (sh->authorized?WL_STA_AUTHO:0) | (sh->psm?WL_STA_PS:0);
    v->srssi=-52;
    return 0;
}
static void arp(const char *line) {
    FILE *f=fopen("arp","w");
    assert(f && fputs(line,f)>=0 && !fclose(f));
}
#define RTCONFIG_HTTPS 1
static int do_ssl,ssl_stream_fd=19;
static const char *source;
static int test_socket(int fd, struct sockaddr *dst, socklen_t *len) {
    struct sockaddr_in peer={0};
    assert(fd==19 && *len>=sizeof(peer));
    peer.sin_family=AF_INET;
    assert(inet_pton(AF_INET,source,&peer.sin_addr)==1);
    *len=sizeof(peer);
    memcpy(dst,&peer,sizeof(peer));
    return 0;
}
#define getpeername test_socket
#define KEY_SHM_CFG 1
#define CFG_CLIENT_NUM 3
#define CFG_FILE_LOCK 2
#define SHM_RDONLY 4
#define OFFLINE_THRESHOLD 30
typedef struct {
    unsigned char ipAddr[CFG_CLIENT_NUM][4], realMacAddr[CFG_CLIENT_NUM][6];
    int count;
    time_t reportStartTime[CFG_CLIENT_NUM];
} CM_CLIENT_TABLE, *P_CM_CLIENT_TABLE;
static CM_CLIENT_TABLE table = {{{192,168,8,1},{192,168,8,5},{10,1,1,1}},
    {{2,3,4,5,6,7},{2,3,4,5,6,0xaa},{2,3,4,5,6,9}},3,{90,90,90}};
static int auth_result, re, called, lock_count;
static int file_lock(int key) {assert(key==2);return ++lock_count;}
static void file_unlock(int fd) {assert(fd==1);--lock_count;}
#define shmget(k,s,f) (1)
#define shmat(id,a,flag) ((void*)&table)
#define shmdt(c) ((void)0)
#define uptime() (100)
#define nvram_match(k,v) (re)
#define nvram_get_int(k) (1)
static const char *nvram_safe_get(const char *name) {
    return !strcmp(name,"lan_ipaddr")?"192.168.8.1":
        !strcmp(name,"lan_netmask")?"255.255.255.0":"0";
}
static int launch(char **v) {
    assert(!strcmp(v[0],"/usr/sbin/bt10-probe") && !strcmp(v[1],"02:03:04:05:06:AA")
       && !strcmp(v[2],"192.168.8.5") && !lock_count);
    if(do_ssl && !strcmp(source,"192.168.8.6")) assert(v[3] && !strcmp(v[3],source) && !v[4]);
    else assert(!v[3]);
    ++called;
    return 0;
}
#define _eval(v,a,b,c) ((void)(c),launch(v))
/* Our test owns the temporary files. Model the production worker uid. */
static int mock_stat(int fd, struct stat *st) {
    int ret=fstat(fd,st);
    if(!ret && st->st_uid==geteuid()) st->st_uid=0;
    return ret;
}
#define fstat mock_stat
#include "httpd/bt10_backhaul.h"
static void post(const char *body, int len, int expect) {
    int n=called;
    FILE *f=fmemopen((void*)body,strlen(body),"r");
    bt10_probe_input("", f, len, NULL);
    fclose(f);
    assert(called==n+expect && !lock_count);
    bt10_probe_output("",stdout);
    puts("");
}
static void reset_shared(int scn, int init_unit) {
    memset((void *)sh, 0, sizeof(*sh));
    sh->tick=18000000;
    sh->active_scn=scn;
    sh->unit=init_unit; sh->bss=1; sh->aid=11; sh->age=100; sh->psm=0;
    sh->authorized=1;
    sh->nv_wl0_2_off=1;
    child_clock_bias=0;
    send_tick=-1; last_wire_send_us=-1; min_send_gap_us=0x7fffffff;
    wire=-1; queued=0; sent_calls=0; inject_eintr_done=0; fake_soerr=0;
    delayed_valid=0; delayed_deliver_at=0;
    last_read_ap_slot_disable_fired=0;
    poll_tail_calls=0; poll_tail_zero_calls=0;
    p1_2_frozen_captured=0; p1_2_saved_wpid=-1;
    p2_3_tail_start_us=0;
    memset(&p1_2_frozen_snap, 0, sizeof(p1_2_frozen_snap));
}
static void assert_pid_not_zombie(pid_t pid) {
    char ppath[64], buf[256];
    int st=0;
    assert(pid > 0);
    pid_t wr=waitpid(pid, &st, WNOHANG);
    assert(wr == -1 && errno == ECHILD);
    snprintf(ppath, sizeof(ppath), "/proc/%d/stat", (int)pid);
    FILE *fp=fopen(ppath, "r");
    if(fp) {
        size_t nr=fread(buf, 1, sizeof(buf)-1, fp);
        fclose(fp);
        buf[nr]='\0';
        char *rp=strrchr(buf, ')');
        assert(rp && rp[1]==' ' && rp[2]!='Z');
    }
}
static void run_scenario(const char *tag, int scn, int init_unit)
{
    char *mac="02:03:04:05:06:AA";
    char *args[]={"worker",mac,"192.168.8.5","192.168.8.6",NULL};
    char outpath[64];
    reset_shared(scn, init_unit);
    drop_seq=(scn==29) ? 5 : -1;
    if(scn==27) { sh->extra_vifs_enabled=1; sh->tail_scan_active=1; }
    if(scn==32) { sh->tail_scan_active=1; }
    if(scn==30) setenv("BT10_FAKE_PING_SLOW", "1", 1);
    arp("192.168.8.6 0x1 0x2 02:11:22:33:44:55 * br0\n");
    int64_t t_start=sh->tick;
    int64_t w_start=real_monotonic_us();
    assert(worker(4,args)==0);
    int64_t w_end=real_monotonic_us();
    int64_t t_end=sh->tick;
    if(scn==30) unsetenv("BT10_FAKE_PING_SLOW");
    assert(sh->parent_loop_ioctl_hits==0);
    if(scn==4) assert(min_send_gap_us>=900000);
    if(scn>=20 && scn<=23) {
        assert(last_read_ap_slot_disable_fired==1);
        assert(sh->blocked_ethtool_hits==0 && sh->blocked_devpriv_hits==0);
    }
    if(scn==24) {
        assert(sh->worker_steady_non_sta_hits==0);
    }
    if(scn==27) {
        /* 5s+ slow tail scan must be cut off at 1.5s wall-clock ceiling & total <= 125s */
        assert(sh->tail_scan_vifs>=2 && sh->tail_scan_vifs<=4);
        assert(t_end - t_start <= 125000000LL);
    }
    if(scn==29) {
        /* [P1-1] Tail poll() calls after slow POST > 25ms must stay bounded (< 50, zero busy-spin) */
        assert(poll_tail_calls < 50 && poll_tail_zero_calls <= 2);
    }
    if(scn==30) {
        /* [P1-2] After finish_access("changed") with 1.5s live fake-ping, client.* stays 100% frozen */
        assert(p1_2_frozen_captured==1);
        assert(p1_2_saved_wpid > 0);
        assert_pid_not_zombie(p1_2_saved_wpid);
        assert(memcmp(&client, &p1_2_frozen_snap, sizeof(client))==0);
        assert(w_end - w_start >= 1300000LL);
    }
    if(scn==32) {
        /* [P2-3] 6.5s D-state tail scan ioctl must cut off cleanly at 1.5s wall-clock (<= 1.8s) */
        assert(p2_3_tail_start_us > 0);
        int64_t tail_wall = w_end - p2_3_tail_start_us;
        assert(tail_wall >= 1450000LL && tail_wall <= 1800000LL);
        assert(sh->tail_scan_child_pid > 0);
        assert_pid_not_zombie(sh->tail_scan_child_pid);
    }
    sh->in_120s_loop=0;
    snprintf(outpath,sizeof(outpath),"scn_%s.json",tag);
    assert(rename("probe",outpath)==0);
}
static void test_p1_2_drain_freeze(void)
{
    /* [P1-2] Direct hard-guard test: drain_access_worker() after client.reason is frozen
     * MUST discard queued PRE/POST responses and leave client.* 100% byte-identical. */
    struct pollfd pf={-1,0,0};
    struct access_worker w;
    for(int mode=0; mode<2; mode++) {
        reset_shared(0, 1);
        memset(&client,0,sizeof(client));
        strcpy(client.ea,"02:11:22:33:44:55");
        client.unit=1; client.bss=1; client.aid=11; client.age=100;
        client.iface_verified=1; client.samples=5; client.ioctl_max_us=1234;
        client.reason="running";
        assert(start_access_worker(&w,&pf,-1,-1,-1)==1);
        pid_t wpid=w.pid;
        if(mode==0) {
            sh->unit=2; sh->bss=1; sh->aid=44; sh->age=2;
            assert(dispatch_access_req(&w,&pf,ACC_REQ_PRE,5)==1);
        } else {
            w.post_waiting=1; w.post_seq=4; w.post_pre_ps=1; w.post_sent_us=sh->tick;
            sh->psm=0;
            assert(dispatch_access_req(&w,&pf,ACC_REQ_POST,4)==1);
        }
        /* Wait until response is actually sitting unread in w.resp_fd */
        struct pollfd wp={w.resp_fd, POLLIN, 0};
        assert(poll(&wp, 1, 1000) > 0 && (wp.revents & POLLIN));
        /* Freeze client report BEFORE drain_access_worker runs */
        client.reason = (mode==0) ? "changed" : "error";
        struct access_path frozen = client;
        drain_access_worker(&w, &pf);
        assert(memcmp(&client, &frozen, sizeof(client)) == 0);
        assert(!w.active && w.pid==-1 && pf.fd==-1);
        assert_pid_not_zombie(wpid);
    }
}
static void test_p2_4_sigterm_ign_no_zombie(void)
{
    /* [P2-4] Parent inherits signal(SIGTERM, SIG_IGN) + blocked SIGTERM:
     * 1) Worker resets SIGTERM to SIG_DFL & unblocks mask -> dies promptly on SIGTERM, 0 zombie.
     * 2) Even if child re-ignores SIGTERM -> SIGKILL + bounded 5x10ms WNOHANG reaps with 0 zombie. */
    void (*old_term)(int) = signal(SIGTERM, SIG_IGN);
    sigset_t blk, old_mask;
    sigemptyset(&blk);
    sigaddset(&blk, SIGTERM);
    assert(sigprocmask(SIG_BLOCK, &blk, &old_mask)==0);

    for(int force_ign=0; force_ign<2; force_ign++) {
        struct pollfd pf={-1,0,0};
        struct access_worker w;
        reset_shared(33, 1);
        sh->force_child_sigterm_ign = force_ign;
        memset(&client,0,sizeof(client));
        strcpy(client.ea,"02:11:22:33:44:55");
        client.unit=1; client.bss=1; client.aid=11; client.age=100;
        client.iface_verified=1; client.samples=1;
        assert(start_access_worker(&w,&pf,-1,-1,-1)==1);
        pid_t wpid=w.pid;
        assert(dispatch_access_req(&w,&pf,ACC_REQ_PRE,0)==1);
        for(int k=0;k<200 && !sh->child_in_sleep;k++) usleep(1000);
        assert(sh->child_in_sleep==1);
        int64_t t0=real_monotonic_us();
        stop_access_worker(&w,&pf);
        int64_t dt=real_monotonic_us()-t0;
        assert(!w.active && w.pid==-1 && pf.fd==-1);
        if(!force_ign) assert(dt < 100000LL); /* SIGTERM killed child promptly without 150ms wait */
        assert_pid_not_zombie(wpid);
    }

    assert(sigprocmask(SIG_SETMASK, &old_mask, NULL)==0);
    signal(SIGTERM, old_term);
}
static void test_lock_non_inherit(void)
{
    /* [2026.17] Worker child must close BT10_PROBE_LOCK immediately after fork() so even
     * if child is blocked in D-state ioctl, releasing parent lock frees BT10_PROBE_LOCK! */
    struct pollfd pf={-1,0,0};
    struct access_worker w;
    reset_shared(25, 1);
    memset(&client,0,sizeof(client));
    strcpy(client.ea,"02:11:22:33:44:55");
    client.unit=1; client.bss=1; client.aid=11; client.age=100; client.iface_verified=1; client.samples=1;
    int lfd=open(BT10_PROBE_LOCK,O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW,0600);
    assert(lfd>=0 && flock(lfd,LOCK_EX|LOCK_NB)==0);
    assert(start_access_worker(&w,&pf,lfd,-1,-1)==1);
    assert(dispatch_access_req(&w,&pf,ACC_REQ_PRE,0)==1);
    /* Wait until child enters blocking ioctl */
    for(int k=0;k<200 && !sh->slow_block_active;k++) usleep(1000);
    assert(sh->slow_block_active==1);
    /* Close parent lock fd while child is still alive and blocked! */
    close(lfd);
    /* External process must IMMEDIATELY acquire LOCK_EX|LOCK_NB on BT10_PROBE_LOCK! */
    pid_t chk=fork();
    assert(chk>=0);
    if(chk==0) {
        int fd2=open(BT10_PROBE_LOCK,O_RDWR);
        if(fd2<0) _exit(2);
        int rc=flock(fd2,LOCK_EX|LOCK_NB);
        close(fd2);
        _exit(rc==0 ? 0 : 1);
    }
    int status=0;
    assert(waitpid(chk,&status,0)==chk && WIFEXITED(status) && WEXITSTATUS(status)==0);
    sh->stop_block=1;
    stop_access_worker(&w,&pf);
}
static void mk_sysnet_up(const char *dev) {
    char p[64];
    snprintf(p,sizeof(p),"sysnet/%s",dev);
    assert(!mkdir(p,0700));
    snprintf(p,sizeof(p),"sysnet/%s/flags",dev);
    FILE *f=fopen(p,"w");
    assert(f && fputs("0x1003\n",f)>=0 && !fclose(f));
}
int main(void) {
    parent_test_pid = getpid();
    sh = mmap(NULL, sizeof(*sh), PROT_READ|PROT_WRITE, MAP_SHARED|MAP_ANONYMOUS, -1, 0);
    assert(sh != MAP_FAILED);
    reset_shared(0, 1);

    struct sample s={0};
    struct totals a={10,8,1,2,2,{1,1},{0,1}}, b={110,33,4,6,2,{1,5},{2,4}};
    char line[160];
    char *mac="02:03:04:05:06:AA", *body="node=02%3A03%3A04%3a05%3A06%3Aaa";
    int size=strlen(body);
    for (int i=119;i>=0;--i) {
        if(i==30) continue;
        snprintf(line,sizeof(line),"64 bytes from 192.168.8.5: seq=%d ttl=64 time=%d.125 ms",i,i);
        parse_echo(&s,line);
        parse_echo(&s,line);
    }
    parse_echo(&s,"seq=30 ttl=64 time=nan ms");
    parse_echo(&s,"seq=30 ttl=64 time=3.000 ms (DUP!)");
    parse_echo(&s,"seq=120 ttl=64 time=1.000 ms");
    parse_echo(&s,"120 packets transmitted, 119 packets received, 0% packet loss");
    emit(stdout,mac,&s,0,a,b);
    memset(&s,0,sizeof(s));
    emit(stdout,mac,&s,0,b,a);
    parse_echo(&s,"120 packets transmitted, 0 packets received, 100% packet loss");
    emit(stdout,mac,&s,0,a,b);
    assert(!mkdir("brif",0700) && !mkdir("brif/wl0",0700) && !mkdir("brif/wl0.2",0700)
           && !mkdir("brif/wl1",0700) && !mkdir("brif/wl1.1",0700)
           && !mkdir("brif/wl0.1",0700) && !mkdir("brif/wl1.2",0700) && !mkdir("brif/wl2.1",0700));
    assert(!mkdir("sysnet",0700));
    mk_sysnet_up("wl0"); mk_sysnet_up("wl0.1"); mk_sysnet_up("wl0.2");
    mk_sysnet_up("wl1"); mk_sysnet_up("wl1.1"); mk_sysnet_up("wl1.2");
    mk_sysnet_up("wl2.1");
    /* Extra VIFs for scn 27 (5s slow tail scan -> 1.5s truncation) */
    for(int b_i=3;b_i<=9;b_i++) {
        char d[24], bp[48];
        snprintf(d,sizeof(d),"wl0.%d",b_i);
        snprintf(bp,sizeof(bp),"brif/%s",d);
        assert(!mkdir(bp,0700));
        mk_sysnet_up(d);
    }
    /* [P1-3 + R2-A-P2-1] Complete 4-layer gate: disabled radio/BSS or RE STA primary
     * with lingering IFF_UP + br0 membership must trigger strictly 0 SIOCETHTOOL and
     * 0 SIOCDEVPRIVATE ioctls across probe_iface_fast_ready/probe_band_iface_ready/
     * probe_query_sta/read_ap/probe_band_scan. */
    {
        struct sta_snapshot snap_tmp={0};
        struct probe_band_snap bsnap_tmp;
        struct access_path ap_tmp={0};
        ap_tmp.unit=0; ap_tmp.bss=1;
        read_ap(&ap_tmp);
        assert(ap_tmp.ap_read==1 && ap_tmp.ap_apsd==1 && ap_tmp.ap_wmm==1 && ap_tmp.bi==100 && ap_tmp.dtim==1);

        sh->nv_radio_off[0]=1;
        sh->blocked_mode=1;
        sh->blocked_ethtool_hits=0; sh->blocked_devpriv_hits=0;
        assert(!probe_iface_fast_ready("wl0",0,0));
        assert(!probe_iface_fast_ready("wl0.1",0,1));
        assert(!probe_band_iface_ready("wl0",0,0));
        assert(!probe_band_iface_ready("wl0.1",0,1));
        assert(!probe_band_iface_ready("wl0.2",0,2));
        assert(!probe_query_sta(0,0,client_ea,&snap_tmp));
        assert(!probe_query_sta(0,1,client_ea,&snap_tmp));
        assert(!probe_query_sta(0,2,client_ea,&snap_tmp));
        read_ap(&ap_tmp);
        assert(ap_tmp.ap_read==1 && ap_tmp.ap_apsd==1 && ap_tmp.ap_wmm==1 && ap_tmp.bi==100 && ap_tmp.dtim==1);
        assert(probe_band_scan(&bsnap_tmp)==1);
        assert(sh->blocked_ethtool_hits==0 && sh->blocked_devpriv_hits==0);
        sh->nv_radio_off[0]=0;

        sh->nv_wl0_1_off=1;
        sh->blocked_mode=2;
        sh->blocked_ethtool_hits=0; sh->blocked_devpriv_hits=0;
        read_ap(&ap_tmp);
        assert(ap_tmp.ap_read==1 && ap_tmp.ap_apsd==1 && ap_tmp.ap_wmm==1 && ap_tmp.bi==100 && ap_tmp.dtim==1);
        assert(sh->blocked_ethtool_hits==0 && sh->blocked_devpriv_hits==0);
        sh->nv_wl0_1_off=0;

        sh->nv_wl0_2_off=1;
        sh->blocked_mode=3;
        sh->blocked_ethtool_hits=0; sh->blocked_devpriv_hits=0;
        assert(!probe_band_iface_ready("wl0.2",0,2));
        assert(!probe_query_sta(0,2,client_ea,&snap_tmp));
        assert(probe_band_scan(&bsnap_tmp)==1);
        assert(sh->blocked_ethtool_hits==0 && sh->blocked_devpriv_hits==0);

        sh->nv_re_mode=1; sh->nv_wl1_mode_empty=1;
        sh->blocked_mode=4;
        sh->blocked_ethtool_hits=0; sh->blocked_devpriv_hits=0;
        assert(!probe_band_iface_ready("wl1",1,0));
        assert(!probe_query_sta(1,0,client_ea,&snap_tmp));
        assert(sh->blocked_ethtool_hits==0 && sh->blocked_devpriv_hits==0);
        sh->nv_re_mode=0; sh->nv_wl1_mode_empty=0;
        sh->blocked_mode=0;
    }
    const char *ip="192.168.8.6";
    arp("192.168.8.6 0x1 0x2 02:11:22:33:44:55 * br1\n");
    assert(!read_access(ip,&client,1));
    arp("192.168.8.6 0x1 0x0 02:11:22:33:44:55 * br0\n");
    assert(!read_access(ip,&client,1));
    arp("192.168.8.6 0x1 0x2 02:11:22:33:44:55 * br0\n");
    assert(!read_access("192.168.9.6",&client,1));
    sh->duplicate=1;assert(!read_access(ip,&client,1));sh->duplicate=0;
    sh->authorized=0;assert(!read_access(ip,&client,1));sh->authorized=1;
    sh->psm=1;
    assert(read_access(ip,&client,1));
    sh->psm=0;assert(read_access(ip,&client,1));
    sh->bss=2;assert(!read_access(ip,&client,1));sh->bss=1;
    sh->aid=12;assert(!read_access(ip,&client,1));sh->aid=11;
    sh->age=12;assert(!read_access(ip,&client,1));sh->age=100;
    sh->unit=0;assert(!read_access(ip,&client,1));sh->unit=1;
    arp("192.168.8.6 0x1 0x2 02:11:22:33:44:56 * br0\n");
    assert(!read_access(ip,&client,1));
    sh->unsupported=1;read_ap(&client);
    assert(client.bi<0 && client.dtim<0 && client.ap_wmm<0 && client.ap_apsd<0);
    sh->unsupported=0;
    replay_packets();
    client.reason="done";
    parse_echo(&client.echo,"seq=1 time=7.235 ms");
    parse_echo(&client.echo,"120 packets transmitted, 1 packets received, 99% packet loss");
    started=18;
    emit(stdout,mac,&s,0,a,b);
    memset(&client,0,sizeof(client));
    char target[16];
    do_ssl=1;
    source=ip;post(body,size,1);
    assert(bt10_request_peer(stdin,"192.168.8.5",target) && !strcmp(target,ip));
    source="192.168.9.6";post(body,size,1);assert(!bt10_request_peer(stdin,"192.168.8.5",target));
    source="192.168.8.5";assert(!bt10_request_peer(stdin,"192.168.8.5",target));
    source="8.8.8.8";assert(!bt10_request_peer(stdin,"192.168.8.5",target));
    do_ssl=0;
    publish(mac,&s,0,read_totals());
    assert(!symlink("probe","link") && !bt10_snapshot("link"));
    assert(!chmod("probe",0644) && !bt10_snapshot("probe"));
    assert(!chmod("probe",0600));
    assert(!bt10_on_lan(0xc0a808ff,0xc0a80801,0xffffff00));
    assert(!bt10_on_lan(0xc0a80801,0xc0a80801,0xffffff00));
    assert(!bt10_on_lan(0xc0a80800,0xc0a80801,0xffffff00));
    assert(!bt10_on_lan(0xc0a80808,0xc0a80801,0xff00ff00));
    assert(!bt10_on_lan(0x08080808,0x08080801,0xffffff00));
    assert(bt10_on_lan(0xac10020a,0xac100001,0xffff0000));
    post(body,size,1);
    post(body,size-1,0);
    post(body,65,0);
    post("node=02:03:04:05:06:07",22,0);
    post("node=02:03:04:05:06:09",22,0);
    post("node=02:03:04:05:06:AA&x",24,0);
    post("node=02:03:04:05:06:AA",22,1);
    post("node=FF:FF:FF:FF:FF:FF",22,0);
    table.reportStartTime[1]=70;post(body,size,0);
    table.reportStartTime[1]=101;post(body,size,0);
    table.reportStartTime[1]=90;
    int fd=open("lock",O_RDWR);
    assert(fd>=0 && !flock(fd,LOCK_EX|LOCK_NB));
    post(body,size,0);close(fd);
    re=1;post(body,size,0);re=0;
    auth_result=1;post(body,size,0);
    bt10_status("",stdout);puts("");
    auth_result=0;
    bt10_status("",stdout);puts("");
    /* Test lock non-inheritance directly */
    test_lock_non_inherit();
    /* Stage 2 + R1-BE + R2-BE + 2026.17 fault-injection suite */
    run_scenario("r1_150ms", 1, 1);
    run_scenario("r2_250ms", 2, 1);
    run_scenario("late_650ms", 3, 1);
    run_scenario("stall_2600ms", 4, 1);
    run_scenario("send_eagain", 5, 1);
    run_scenario("send_enobufs", 6, 1);
    run_scenario("send_eintr", 7, 1);
    run_scenario("send_ehostunreach", 8, 1);
    run_scenario("pollerr", 9, 1);
    run_scenario("arp_flags0", 10, 1);
    run_scenario("sta_transient", 11, 1);
    run_scenario("roam_triband", 12, 0);
    run_scenario("hijack", 13, 1);
    run_scenario("sticky_ap", 14, 1);
    run_scenario("pollnval", 15, 1);
    run_scenario("all_skip_send", 16, 1);
    run_scenario("all_skip_stall", 17, 1);
    run_scenario("arp_conflict", 18, 1);
    run_scenario("early_late_700ms", 19, 1);
    run_scenario("mid_disable_radio_done", 20, 0);
    run_scenario("mid_disable_bss_done", 21, 0);
    run_scenario("mid_disable_radio_zero_tx_error", 22, 0);
    run_scenario("mid_disable_bss_zero_tx_stall_error", 23, 0);
    /* [2026.17] New async-worker, 10s echo window, 1.5s tail scan & hijack-while-blocked scenarios */
    run_scenario("slow_ioctl_6500ms", 24, 1);
    run_scenario("delayed_echo_5800ms", 26, 1);
    run_scenario("slow_tail_scan_5s", 27, 1);
    run_scenario("hijack_during_slow_ioctl", 28, 1);
    /* [2026.17 R1-BE] Stage 3A red-team regression PoCs: P1-1, P1-2, P1-3, P2-3, P2-4 */
    run_scenario("p1_1_post_tail_no_spin", 29, 1);
    run_scenario("p1_2_finish_freeze", 30, 1);
    test_p1_2_drain_freeze();
    run_scenario("p1_3_pre_wall_freshness", 31, 1);
    run_scenario("p2_3_tail_scan_dstate_6500ms", 32, 1);
    test_p2_4_sigterm_ign_no_zombie();
    /* [P2-6] emit_bands reconnect counter rollback + single-core softdrops_cpu rollback -> zero underflow */
    {
        struct sample s_rb={0};
        struct totals t_start={10,8,10,5,2,{1,1},{5,5}};
        struct totals t_end={110,33,18,9,2,{2,4},{15,3}};
        memset(&probe_band_start,0,sizeof(probe_band_start));
        memset(&probe_band_end,0,sizeof(probe_band_end));
        probe_band_has_start=1; probe_band_has_end=1;
        probe_band_start.n_sta=3; probe_band_end.n_sta=3;
        for(unsigned u=0;u<3;u++){
            probe_band_start.stas[u]=(struct probe_band_sta){
                .unit=(unsigned char)u,.bss=1,.ea={0x02,0xaa,0xbb,0xcc,0xdd,(unsigned char)u},
                .aid=(uint16_t)(20+u),.in_s=100,.tx_ok=1000,.tx_ret=50,.tx_exh=10
            };
            probe_band_end.stas[u]=probe_band_start.stas[u];
            probe_band_end.stas[u].in_s=220;
            probe_band_end.stas[u].tx_ok=1200;
            probe_band_end.stas[u].tx_ret=60;
            probe_band_end.stas[u].tx_exh=15;
            probe_band_end.band[u].sta=1;
        }
        probe_band_end.stas[0].in_s=10;
        probe_band_end.stas[1].tx_ret=5;
        probe_band_end.stas[2].tx_exh=1;
        FILE *rb=fopen("scn_rollback.json","w");
        assert(rb);
        emit(rb,mac,&s_rb,0,t_start,t_end);
        assert(!fclose(rb));
        probe_band_has_start=0; probe_band_has_end=0;
    }
    /* Restore baseline probe for legacy assertion block */
    reset_shared(0, 1);
    drop_seq=5;
    arp("192.168.8.6 0x1 0x2 02:11:22:33:44:55 * br0\n");
    char *args[]={"worker",mac,"192.168.8.5","192.168.8.6",NULL};
    assert(worker(4,args)==0);
    assert(sent_calls==120 && sh->parent_loop_ioctl_hits==0);
    munmap((void *)sh, sizeof(*sh));
    return 0;
}
'''
with tempfile.TemporaryDirectory() as tmp:
    src=pathlib.Path(tmp)/'test.c'
    src.write_text(code)
    cc=shlex.split(os.environ.get("CC","cc"))
    cflags=shlex.split(os.environ.get("CFLAGS",""))
    libs=shlex.split(os.environ.get("PROBE_LIBS","")) or shlex.split(sp.check_output(['pkg-config','--cflags','--libs','json-c'],text=True))
    sdk=router.parents[1]/'src-rt-5.04behnd.4916/bcmdrivers/broadcom/net/wl/impl103/main'
    headers=['-I'+str(sdk/inc) for inc in ('components/wlioctl/include','components/proto/include','src/include','src/shared/bcmwifi/include')]
    sp.run([*cc,*headers,*cflags,'-DWL11BE','-std=gnu99','-O2','-Wall','-Wextra','-Werror','-I',str(router),str(src),*libs,'-lm','-o','test'],check=True,cwd=tmp)
    run=shlex.split(os.environ.get("PROBE_RUN",""))
    ping=pathlib.Path(tmp)/'fake-ping'
    ping.write_text("""#!/bin/sh
set -eu
[ "$1 $2 $3 $4 $5 $6 $7" = "-4 -I br0 -c 120 -W 2" ]
case "$8" in
192.168.8.5) seq=2 ;;

*) exit 1 ;;
esac
echo "$8" >> targets
echo "64 bytes from $8: seq=$seq ttl=64 time=3.120 ms"
if [ "${BT10_FAKE_PING_SLOW:-0}" = "1" ]; then
    sleep 1.5
fi
echo "120 packets transmitted, 1 packets received, 99% packet loss"
""")
    ping.chmod(0o700)
    lines=sp.check_output([*run,'./test'],cwd=tmp,text=True).splitlines()
    ok, fail, loss, paired, *responses, denied, status=map(json.loads,lines)
    trial=json.loads((pathlib.Path(tmp)/'probe').read_text())
    assert set((pathlib.Path(tmp)/'targets').read_text().splitlines())=={'192.168.8.5'}
    assert trial['access']['reason']=='done' and trial['running']==0
    a=trial['access']
    assert trial['history'][2:4]==[3.12,None] and trial['received']==1
    assert a['history'][:6]==[3.120,116.912,3.120,116.912,3.120,None]
    assert a['ps_history'][:6]==[0,1,0,1,None,1]
    assert a['ps_transition']==2 and a['ps_history'][10] is None and a['ps_history'][11] is None
    assert a['ps_max_us']<=25000 and a['ioctl_max_us']>=26000 and len(a['ps_history'])==120
    assert (a['ap_apsd'],a['ap_wmm'],a['bi_tu'],a['dtim'],a['bss'])==(1,1,100,1,1)
    assert a['p95_us']==116912 and a['received']==119 and a['sent']==120 and a['tx_sent']==120 and a['skipped']==0 and a['skipped_seq']==[]
    assert a['ps_on']==dict(sent=59,received=58,over50=58,p95_us=116912)
    assert a['ps_off']==dict(sent=58,received=58,over50=0,p95_us=3120)
    # Passive tri-band snapshot + zero client MAC/IP leakage
    bands_raw = json.dumps(trial['bands'])
    assert '02:aa' not in bands_raw.lower() and '192.168.' not in bands_raw
    assert len(trial['bands']) == 3
    for u, bname, exp_ps, exp_ok, exp_ret, exp_exh in (
        (0, '6', 0, 100, 1, 0),
        (1, '5', 1, 200, 2, 1),
        (2, '2.4', 0, 300, 3, 2),
    ):
        b = trial['bands'][u]
        assert b['unit']==u and b['band']==bname and b['sta']==1 and b['ps']==exp_ps
        assert (b['tx_ok'],b['tx_ret'],b['tx_exh'])==(exp_ok,exp_ret,exp_exh)
        assert b['bgnoise']==-91+u*3 and b['glitch']==u+1
        assert abs(b['txop_pct']-(90.0-u*5.0))<0.01 and abs(b['obss_pct']-(1.0+u*2.0))<0.01
    assert paired['start_uptime']==18 and paired['history']==[None]*120
    a=paired['access']
    assert a['ps_on']['p95_us'] is None and a['ap_apsd'] is None
    for k,v in dict(reason='done',unit=1,ps=0,apsd=9,rssi_dbm=-52,samples=2,ps_samples=1,
                    sent=120,tx_sent=120,skipped=0,received=1,p95_us=7235,ioctl_max_us=0,
                    history=[None,7.235]+[None]*118).items():
        assert a[k]==v
    assert ok['access']['reason']=='unavailable' and ok['access']['unit'] is None
    assert ok['received']==119 and ok['sent']==120 and ok['history'][30] is None and 'error' not in ok
    assert (ok['p95'],ok['p99'],ok['jitter'])==(114.125,118.125,1)
    assert ok['squeeze_cpu']==[0,4] and ok['softdrops_cpu']==[2,3] and 'squeeze_cpu' not in fail and 'softdrops_cpu' not in fail
    assert (ok['cpu'],ok['softdrops'],ok['squeeze'])==(75,3,4)
    assert fail['error']==1 and not {'cpu','softdrops','squeeze','p95','jitter'} & fail.keys()
    assert 'error' not in loss and loss['history']==[None]*120 and 'p95' not in loss
    assert [v['ok'] for v in responses]==[1,1,1,0,0,0,0,0,1,0,0,0,0,0,0]
    assert denied=={} and status['channels']==['0']*3 and status['configured'] is True
    assert status['probe']['history']==[None]*120
    assert 'strcmp(handler->pattern, "bt10_backhaul.cgi*")' in (router/'httpd/httpd.c').read_text()

    def load_scn(tag):
        return json.loads((pathlib.Path(tmp)/f'scn_{tag}.json').read_text())['access']

    def assert_done_invariants(ax):
        assert ax['reason']=='done' and ax['sent']==120
        assert len(ax['history'])==120 and len(ax['ps_history'])==120
        assert ax['tx_sent']+ax['skipped']==ax['sent']
        assert isinstance(ax['skipped_seq'], list) and len(ax['skipped_seq'])==ax['skipped']
        assert ax['skipped_seq']==sorted(set(ax['skipped_seq']))
        assert all(isinstance(k, int) and 0<=k<ax['sent'] for k in ax['skipped_seq'])
        assert all(ax['history'][k] is None and ax['ps_history'][k] is None for k in ax['skipped_seq'])
        assert ax['received']<=ax['tx_sent']<=ax['sent']
        assert sum(1 for v in ax['history'] if v is not None)==ax['received']
        assert (ax['ap_apsd'],ax['ap_wmm'],ax['bi_tu'],ax['dtim'])==(1,1,100,1)
        assert isinstance(ax['ioctl_max_us'], int) and ax['ioctl_max_us']>=0

    # 1. R1 seq=31 150ms slow ioctl -> 0 skip, max_late_us < 50ms, ioctl_max_us >= 150ms
    s1=load_scn('r1_150ms'); assert_done_invariants(s1)
    assert s1['tx_sent']==120 and s1['skipped']==0 and s1['skipped_seq']==[] and s1['ioctl_max_us']>=150000 and s1.get('max_late_us',0)<50000 and s1['ps_history'][31] is None
    # 2. R2 seq=4 250ms slow ioctl -> 0 skip, max_late_us < 50ms, ioctl_max_us >= 250ms
    s2=load_scn('r2_250ms'); assert_done_invariants(s2)
    assert s2['tx_sent']==120 and s2['skipped']==0 and s2['skipped_seq']==[] and s2['ioctl_max_us']>=250000 and s2.get('max_late_us',0)<50000 and s2['ps_history'][4] is None
    # 3. 650ms slow ioctl -> with async worker, 0 skip, max_late_us < 50ms, ioctl_max_us >= 650ms, ps_history[15] is None
    s3=load_scn('late_650ms'); assert_done_invariants(s3)
    assert s3['err_late']==0 and s3['skipped']==0 and s3['skipped_seq']==[] and s3['tx_sent']==120 and s3['ps_history'][15] is None
    assert s3.get('max_late_us',0)<50000 and s3['ioctl_max_us']>=650000
    # 4. 2600ms multi-slot scheduler stall fast-forward without catch-up burst
    s4=load_scn('stall_2600ms'); assert_done_invariants(s4)
    assert s4['err_late']==3 and s4['skipped']==3 and s4['skipped_seq']==[20,21,22]
    assert s4['samples']==119 and s4['ps_max_us']<500000 and s4['max_late_us']>=2600000
    # 5-8. send() EAGAIN / ENOBUFS / EINTR retry / EHOSTUNREACH
    s5=load_scn('send_eagain'); assert_done_invariants(s5)
    assert s5['err_send']==1 and s5['skipped']==1 and s5['skipped_seq']==[12] and s5['tx_sent']==119 and s5['history'][12] is None
    s6=load_scn('send_enobufs'); assert_done_invariants(s6)
    assert s6['err_send']==1 and s6['skipped']==1 and s6['skipped_seq']==[13] and s6['tx_sent']==119 and s6['history'][13] is None
    s7=load_scn('send_eintr'); assert_done_invariants(s7)
    assert s7['err_send']==0 and s7['skipped']==0 and s7['skipped_seq']==[] and s7['tx_sent']==120
    s8=load_scn('send_ehostunreach'); assert_done_invariants(s8)
    assert s8['err_send']==1 and s8['skipped']==1 and s8['skipped_seq']==[16] and s8['tx_sent']==119 and s8['history'][16] is None
    # 9. Non-fatal POLLERR + SO_ERROR=EHOSTUNREACH
    s9=load_scn('pollerr'); assert_done_invariants(s9)
    assert s9['err_poll']>=1 and s9['tx_sent']==120 and s9['skipped_seq']==[]
    # 10. ARP flags=0 transient refresh (2 ticks)
    s10=load_scn('arp_flags0'); assert_done_invariants(s10)
    assert s10['err_arp']==2 and s10['ps_history'][25] is None and s10['ps_history'][26] is None and s10['skipped_seq']==[]
    # 11. sta_info transient error (2 ticks)
    s11=load_scn('sta_transient'); assert_done_invariants(s11)
    assert s11['err_ioctl']==2 and s11['ps_history'][30] is None and s11['ps_history'][31] is None and s11['skipped_seq']==[]
    # 12. 6G -> 5G -> 2.4G cross-band roaming
    s12=load_scn('roam_triband'); assert_done_invariants(s12)
    assert s12['roam_count']==2 and s12['unit']==2 and s12['ps_history'][20] is None and s12['ps_history'][50] is None and s12['skipped_seq']==[]
    # 13. True MAC hijack -> "changed" with startup-cached non-null AP metadata
    s13=load_scn('hijack')
    assert s13['reason']=='changed' and (s13['ap_apsd'],s13['ap_wmm'],s13['bi_tu'],s13['dtim'])==(1,1,100,1)
    # 14. Sticky non-null read_ap under later ioctl failure
    s14=load_scn('sticky_ap'); assert_done_invariants(s14)
    # 15. Fatal POLLNVAL -> "error" with err_no
    s15=load_scn('pollnval')
    assert s15['reason']=='error' and s15['err_no']>0 and (s15['ap_apsd'],s15['ap_wmm'],s15['bi_tu'],s15['dtim'])==(1,1,100,1)
    # 16-17. [P1-1] All 120 slots skipped (tx_sent==0) -> reason=="error"
    for tag in ('all_skip_send', 'all_skip_stall'):
        sx=load_scn(tag)
        assert sx['reason']=='error' and sx['sent']==120 and sx['tx_sent']==0 and sx['skipped']==120 and sx['received']==0
        assert sx['skipped_seq']==list(range(120))
        assert sx['history']==[None]*120 and sx['ps_history']==[None]*120 and sx['ps_max_us'] is None
        assert (sx['ap_apsd'],sx['ap_wmm'],sx['bi_tu'],sx['dtim'])==(1,1,100,1)
    assert load_scn('all_skip_send')['err_send']==120
    assert load_scn('all_skip_stall')['max_late_us']>=133000000
    # 18. [P1-2] br0 ARP conflicting valid unicast MACs (arp_rc == -1) -> immediate reason=="changed"
    s18=load_scn('arp_conflict')
    assert s18['reason']=='changed' and s18['err_arp']>=1 and s18['sent']==10 and s18['tx_sent']==10
    assert (s18['ap_apsd'],s18['ap_wmm'],s18['bi_tu'],s18['dtim'])==(1,1,100,1)
    # 19. [P2-3] Pre-check 500..1000ms late dead tick (700ms on slot 30) skipped with 0 wasted sta_info ioctl
    s19=load_scn('early_late_700ms'); assert_done_invariants(s19)
    assert s19['err_late']==1 and s19['skipped']==1 and s19['skipped_seq']==[30] and s19['tx_sent']==119
    assert s19['samples']==121 and s19['ps_max_us']<500000 and s19['max_late_us']>=700000
    # 20-21. [R2-A-P2-1] Mid-run wl0_radio="0" / wl0.1_bss_enabled="0" disable -> 0 ioctl through finalize + sticky AP
    for tag in ('mid_disable_radio_done', 'mid_disable_bss_done'):
        sd=json.loads((pathlib.Path(tmp)/f'scn_{tag}.json').read_text())
        sx=sd['access']
        assert_done_invariants(sx)
        assert sx['unit']==0 and sx['bss']==1 and sx['roam_count']==0
        assert sx['tx_sent']==120 and sx['skipped']==0 and sx['err_ioctl']>=100
        assert all(sx['ps_history'][k] is None for k in range(20, 120))
        assert (sx['ap_apsd'],sx['ap_wmm'],sx['bi_tu'],sx['dtim'])==(1,1,100,1)
        assert sd['bands'][0]['sta']==0 and sd['bands'][0]['txop_pct'] is None
    # 22-23. [R2-A-P2-1] Mid-run disable through tx_sent==0 -> "error" finalize: 0 ioctl + sticky AP
    for tag in ('mid_disable_radio_zero_tx_error', 'mid_disable_bss_zero_tx_stall_error'):
        sd=json.loads((pathlib.Path(tmp)/f'scn_{tag}.json').read_text())
        sx=sd['access']
        assert sx['reason']=='error' and sx['unit']==0 and sx['bss']==1 and sx['roam_count']==0
        assert sx['sent']==120 and sx['tx_sent']==0 and sx['skipped']==120 and sx['received']==0
        assert sx['skipped_seq']==list(range(120))
        assert sx['history']==[None]*120 and sx['ps_history']==[None]*120 and sx['ps_max_us'] is None
        assert (sx['ap_apsd'],sx['ap_wmm'],sx['bi_tu'],sx['dtim'])==(1,1,100,1)
        assert sd['bands'][0]['sta']==0 and sd['bands'][0]['txop_pct'] is None
    assert load_scn('mid_disable_radio_zero_tx_error')['err_send']==120
    assert load_scn('mid_disable_bss_zero_tx_stall_error')['max_late_us']>=133000000
    # 24. [2026.17] 6.5s slow sta_info ioctl -> 0 parent blocking, tx_sent==120, skipped==0, max_late_us<50ms, ioctl_max_us>=6s, ps_history[15..21]=None
    s24=load_scn('slow_ioctl_6500ms'); assert_done_invariants(s24)
    assert s24['tx_sent']==120 and s24['skipped']==0 and s24['skipped_seq']==[]
    assert s24.get('max_late_us',0)<50000 and s24['ioctl_max_us']>=6000000
    assert all(s24['ps_history'][k] is None for k in range(15, 22))
    assert all(s24['ps_history'][k] in (0, 1) for k in range(0, 15))
    assert all(s24['ps_history'][k] in (0, 1) for k in range(23, 120))
    # 26. [2026.17] 5.8s delayed ICMP echo reply accepted under 10s window
    s26=load_scn('delayed_echo_5800ms'); assert_done_invariants(s26)
    assert s26['tx_sent']==120 and s26['skipped']==0 and s26['received']==120
    assert s26['history'][10] is not None and abs(s26['history'][10] - 5800.0) < 1.0
    # 27. [2026.17] 5s slow tail scan truncated at 1.5s wall-clock ceiling & total <= 125s
    s27_full=json.loads((pathlib.Path(tmp)/'scn_slow_tail_scan_5s.json').read_text())
    assert_done_invariants(s27_full['access'])
    assert len(s27_full['bands'])==3
    # 28. [2026.17] ACC_HIJACK immediate abort even while worker is blocked in 6.5s D-state ioctl
    s28=load_scn('hijack_during_slow_ioctl')
    assert s28['reason']=='changed' and s28['sent']==17 and s28['tx_sent']==17
    assert s28['ioctl_max_us']>=2000000
    # 29. [R1-BE P1-1] Slot 119 slow POST (300ms) + missing echo tail -> poll() calls < 50 (0 busy-spin)
    s29=load_scn('p1_1_post_tail_no_spin'); assert_done_invariants(s29)
    assert s29['tx_sent']==120 and s29['received']==119 and s29['ioctl_max_us']>=300000
    assert s29['ps_history'][119] is None and s29['ps_history'][118] in (0, 1)
    # 30. [R1-BE P1-2] finish_access("changed") stops worker immediately & freezes client.* across 1.5s ping tail
    s30=load_scn('p1_2_finish_freeze')
    assert s30['reason']=='changed' and s30['unit']==1 and s30['bss']==1 and s30['roam_count']==0
    assert s30['ps_transition']==0 and s30['sent']==10 and s30['tx_sent']==10
    # 31. [R1-BE P1-3] Fast PRE (0.5ms) + 425ms parent send delay -> ps_history[20]=None & ps_max_us>=420000
    s31=load_scn('p1_3_pre_wall_freshness'); assert_done_invariants(s31)
    assert s31['tx_sent']==120 and s31['skipped']==0 and s31['ps_history'][20] is None
    assert s31['ps_max_us']>=420000 and s31['ioctl_max_us']<25000
    assert all(s31['ps_history'][k] in (0, 1) for k in range(120) if k != 20)
    # 32. [R1-BE P2-3] Tail scan 1st wl_ioctl D-state sleep 6.5s -> hard 1.5s cutoff (<=1.8s) & no distorted bands
    s32_full=json.loads((pathlib.Path(tmp)/'scn_p2_3_tail_scan_dstate_6500ms.json').read_text())
    assert_done_invariants(s32_full['access'])
    assert 'bands' not in s32_full
    # [P2-6] emit_bands reconnect counter rollback + single-core softdrops_cpu rollback -> zero underflow
    rb=json.loads((pathlib.Path(tmp)/'scn_rollback.json').read_text())
    assert rb['softdrops']==8 and rb['squeeze_cpu']==[1,3] and 'softdrops_cpu' not in rb
    assert len(rb['bands'])==3
    for u in range(3):
        assert (rb['bands'][u]['tx_ok'],rb['bands'][u]['tx_ret'],rb['bands'][u]['tx_exh'])==(0,0,0)
    print("PASS pre-send PS cohorts, BSS readback, ICMP 10s window (5.8s delayed echo), async fork+pipe STA worker (6.5s D-state ioctl 0-block, BT10_PROBE_LOCK non-inheritance, 0-ioctl steady-state fast path, 1.5s bounded fork+pipe tail-scan cutoff, hijack-while-blocked, R1-BE P1-1/P1-2/P1-3/P2-3/P2-4 red-team PoCs), Stage 2+R1-BE+R2-BE+2026.17 31-scenario fault suite, softdrops_cpu, 15 CAP requests and status")
