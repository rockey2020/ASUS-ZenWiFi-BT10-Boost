/* On-demand AiMesh echo sampler. Only httpd chooses a peer from the CAP table.
 * No shell, DNS, persistent state or transmit-side configuration changes. */
#define _GNU_SOURCE
#include <sys/types.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/prctl.h>
#include <sys/wait.h>
#include <sys/sysinfo.h>
#include <sys/socket.h>
#include <arpa/inet.h>
#include <poll.h>
#include <errno.h>
#include <stdlib.h>
#include <stdio.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <signal.h>
#include <ctype.h>
#include <unistd.h>
#include <fcntl.h>
#include <time.h>
#include "../shared/bt10_probe.h"
#define COUNT 120
#define PROBE_PRE_LEAD_US 15000LL
#define PROBE_ASSOC_CAP 512
#define PROBE_BAND_MAX_STA 64
struct sample {
    double ms[COUNT];
    unsigned char seen[COUNT];
    unsigned sent, reported, n;
    int done;
};
struct totals {
    unsigned long long total, idle, drops, squeeze;
    int softnet;
    unsigned squeeze_cpu[4];
    unsigned drops_cpu[4];
};

static char probe_softnet_row[512];
static double probe_sorted[COUNT];

static long seconds_now(void)
{
    struct timespec ts;
    return clock_gettime(CLOCK_MONOTONIC, &ts) ? 0 : ts.tv_sec;
}
static int64_t microseconds(void)
{
    struct timespec t;
    if(clock_gettime(CLOCK_MONOTONIC,&t)) return -1;
    return (int64_t)t.tv_sec*1000000+t.tv_nsec/1000;
}
static unsigned probe_clamp_u32(int64_t v)
{
    if(v<=0) return 0;
    return v>0x7fffffffLL ? 0x7fffffffU : (unsigned)v;
}
static struct totals read_totals(void) __attribute__((noinline));
static struct totals read_totals(void)
{
    static struct totals t;
    unsigned long long a,b,c,d,e,f,g,h;
    memset(&t,0,sizeof(t));
    FILE *in=fopen("/proc/stat","r");
    if(in) {
        if (fscanf(in,"cpu %llu %llu %llu %llu %llu %llu %llu %llu",&a,&b,&c,&d,&e,&f,&g,&h)==8) {
            t.total=a+b+c+d+e+f+g+h;
            t.idle=d+e;
        }
        fclose(in);
    }
    in=fopen("/proc/net/softnet_stat","r");
    if(in) {
        unsigned drop, squeeze;
        while(fgets(probe_softnet_row,sizeof(probe_softnet_row),in))
            if(sscanf(probe_softnet_row,"%*x %x %x",&drop,&squeeze)==2){
                if(t.softnet>=0 && t.softnet<4) {
                    t.squeeze_cpu[t.softnet]=squeeze;
                    t.drops_cpu[t.softnet]=drop;
                }
                t.drops+=drop; t.squeeze+=squeeze; t.softnet++;
            }
        fclose(in);
    }
    return t;
}
static void parse_echo(struct sample *s, const char *line) __attribute__((noinline));
static void parse_echo(struct sample *s, const char *line)
{
    unsigned sent, got, seq;
    double value;
    const char *q=strstr(line,"seq="), *t=strstr(line,"time=");
    if (sscanf(line,"%u packets transmitted, %u packets received",&sent,&got)==2 &&
        sent==COUNT && got<=sent) {
        s->done=1; s->reported=got; s->sent=sent;
    }
    if (!q || !t || strstr(line,"DUP!") || sscanf(q,"seq=%u",&seq)!=1 ||
        seq>=COUNT || sscanf(t,"time=%lf",&value)!=1 ||
        !__builtin_isfinite(value) || value<0 || value>130000 || s->seen[seq]) return;
    s->ms[seq]=value;
    s->seen[seq]=1; s->n++;
    if (s->sent<=seq) s->sent=seq+1;
}
static int compare_ms(const void *l,const void *r)
{
    double a=*(const double *)l, b=*(const double *)r;
    return (a>b)-(a<b);
}
/* Optional second path. The HTTP peer is not a test target unless br0 and
 * exactly one local AP both corroborate it. Never expose its address. */
#ifndef OFFSETOF
#define OFFSETOF(T,M) offsetof(T,M)
#endif
#include <wlioctl.h>
#ifndef WL_STA_WDS
#define WL_STA_WDS 0x00000040u
#endif
#ifndef WL_STA_DWDS
#define WL_STA_DWDS 0x02000000u
#endif
#ifndef WL_STA_MAP
#define WL_STA_MAP 0x04000000u
#endif
#define PROBE_BH_STA_FLAGS (WL_STA_WDS | WL_STA_DWDS | WL_STA_MAP)
extern char *nvram_get(const char *);
#if !defined(BT10_PROBE_TEST) && !defined(BT10_WL_TEST_STUBS)
#include "bt10_wl_abi.h"
#else
extern int wl_iovar_getint(char *,char *,int *);
extern int wl_ioctl(char *,int,void *,int);
extern int wl_iovar_getbuf(char *,char *,void *,int,void *,int);
#endif
#ifndef BT10_PROBE_ARP
#define BT10_PROBE_ARP "/proc/net/arp"
#endif
#ifndef BT10_PROBE_BRIF
#define BT10_PROBE_BRIF "/sys/class/net/br0/brif/"
#endif
#ifndef BT10_PROBE_SYSNET
#define BT10_PROBE_SYSNET "/sys/class/net/"
#endif

enum access_state {
    ACC_OK = 0,
    ACC_ROAM = 1,
    ACC_TRANSIENT = 2,
    ACC_HIJACK = 3
};

struct sta_snapshot {
    unsigned aid, age;
    int power, delivery, signal;
};

struct access_path {
    struct sample echo;
    const char *reason;
    char ea[18];
    int unit, ps, apsd, rssi;
    int ap_read, ap_apsd, ap_wmm, bi, dtim, max_us;
    int iface_verified;
    int err_no;
    unsigned char before[COUNT]; /* 0 missing, 1 awake, 2 PS, 3 ps_transition */
    unsigned samples, ps_samples, ps_transitions, aid, age, bss;
    unsigned slot, tx_sent, skipped;
    unsigned err_late, err_send, err_recv, err_poll, err_ioctl, err_arp, roam_count;
    unsigned max_late_us, ioctl_max_us;
};

struct probe_band_sta {
    unsigned char unit;
    unsigned char bss;
    unsigned char ea[6];
    uint16_t aid;
    uint32_t in_s;
    uint32_t tx_ok;
    uint32_t tx_ret;
    uint32_t tx_exh;
};

struct probe_band_metrics {
    unsigned sta;
    unsigned ps;
    int cca_ok;
    double txop_pct;
    double obss_pct;
    unsigned glitch;
    int bgnoise;
};

struct probe_band_snap {
    struct probe_band_metrics band[3];
    struct probe_band_sta stas[PROBE_BAND_MAX_STA];
    unsigned n_sta;
};

static struct access_path client;
static long started;
static char probe_arp_row[256];
static union {
    sta_info_t sta;
    unsigned char bytes[2048];
} probe_sta_buf;
static union {
    uint64_t align;
    struct {
        uint32_t count;
        unsigned char ea[PROBE_ASSOC_CAP][6];
    } data;
} probe_assoc_buf;
static union {
    wl_chanim_stats_t s;
    char buf[1536];
} probe_cca_buf;
static struct probe_band_snap probe_band_start, probe_band_end;
static int probe_band_has_start, probe_band_has_end;
static unsigned char probe_expected_mac[6];
static unsigned char probe_skipped_slot[COUNT];

static int probe_ip_on_lan(const char *ip) __attribute__((noinline));
static int probe_ip_on_lan(const char *ip)
{
    struct in_addr addr, lan, mask;
    const char *value;
    if (!ip || inet_pton(AF_INET,ip,&addr)!=1 ||
        !(value=nvram_get("lan_ipaddr")) || inet_pton(AF_INET,value,&lan)!=1 ||
        !(value=nvram_get("lan_netmask")) || inet_pton(AF_INET,value,&mask)!=1 ||
        !bt10_on_lan(ntohl(addr.s_addr),ntohl(lan.s_addr),ntohl(mask.s_addr))) return 0;
    return 1;
}

/* Parse ARP table for ip on br0. Returns 1 for unique valid entry, 0 if missing
 * or incomplete (flags==0), -1 if conflicting valid entries exist. */
static int probe_parse_arp(const char *ip, char ea_out[18]) __attribute__((noinline));
static int probe_parse_arp(const char *ip, char ea_out[18])
{
    char local[16], dev[16], hw[32], ea[18], saved[18];
    unsigned flags, type;
    int hits=0, conflict=0;
    FILE *fp=fopen(BT10_PROBE_ARP,"r");
    if(!fp) return 0;
    saved[0]=0;
    while(fgets(probe_arp_row,sizeof(probe_arp_row),fp)) {
        if(sscanf(probe_arp_row,"%15s %x %x %31s %*s %15s",local,&type,&flags,hw,dev)!=5 ||
           strcmp(ip,local) || strcmp(dev,"br0")) continue;
        if(type!=1 || !(flags&2) || !bt10_probe_mac(hw,ea)) continue;
        if(!hits) {
            memcpy(saved,ea,sizeof(saved));
            hits=1;
        } else if(strcmp(saved,ea)!=0) {
            conflict=1;
            break;
        }
    }
    fclose(fp);
    if(conflict) return -1;
    if(hits!=1) return 0;
    memcpy(ea_out,saved,18);
    return 1;
}

static int probe_iface_fast_ready(const char *ifname, int unit, int sub) __attribute__((noinline));
static int probe_band_iface_ready(const char *ifname, int unit, int sub) __attribute__((noinline));

static int probe_query_sta_mode(unsigned u, unsigned b, const unsigned char expected[6],
                                struct sta_snapshot *out, int fast) __attribute__((noinline));
static int probe_query_sta_mode(unsigned u, unsigned b, const unsigned char expected[6],
                                struct sta_snapshot *out, int fast)
{
    char iface[24];
    unsigned required=WL_STA_ASSOC|WL_STA_AUTHO;
    if(u>=3 || b>15) return 0;
    if(b) snprintf(iface,sizeof(iface),"wl%u.%u",u,b);
    else snprintf(iface,sizeof(iface),"wl%u",u);
    if(fast) {
        if(!probe_iface_fast_ready(iface,(int)u,(int)b)) return 0;
    } else {
        if(!probe_band_iface_ready(iface,(int)u,(int)b)) return 0;
    }
    memset(&probe_sta_buf,0,sizeof(probe_sta_buf));
    if(wl_iovar_getbuf(iface,"sta_info",(void *)expected,6,&probe_sta_buf,sizeof(probe_sta_buf)))
        return 0;
    const sta_info_t *s=&probe_sta_buf.sta;
    if(s->ver!=WL_STA_VER_8 || s->len<offsetof(sta_info_t,tx_pkts_fw_total) ||
       s->len>sizeof(probe_sta_buf) || memcmp(&s->ea,expected,6) ||
       (s->flags&required)!=required || (s->flags&WL_STA_WDS)) return 0;
    unsigned aid=s->aid&0x3fff;
    if(!aid) return 0;
    out->aid=aid;
    out->age=s->in;
    out->power=!!(s->flags&WL_STA_PS);
    out->delivery=(int)((s->flags&(WL_STA_APSD_BE|WL_STA_APSD_BK|WL_STA_APSD_VI|WL_STA_APSD_VO))/WL_STA_APSD_BE);
    out->signal=(s->len>offsetof(sta_info_t,srssi) && s->srssi<0 && s->srssi>-127) ? s->srssi : 0;
    return 1;
}

static int probe_query_sta(unsigned u, unsigned b, const unsigned char expected[6],
                           struct sta_snapshot *out) __attribute__((noinline));
static int probe_query_sta(unsigned u, unsigned b, const unsigned char expected[6],
                           struct sta_snapshot *out)
{
    return probe_query_sta_mode(u,b,expected,out,0);
}

/* Strict initial/direct access verification (used before launch and unit tests). */
static int read_access(const char *ip, struct access_path *p, int full) __attribute__((noinline));
static int read_access(const char *ip, struct access_path *p, int full)
{
    char ea[18];
    int unit=-1;
    unsigned bss=0;
    struct sta_snapshot matched={0};

    if(!probe_ip_on_lan(ip)) return 0;
    if(probe_parse_arp(ip,ea)!=1 || (p->samples && strcmp(p->ea,ea))) return 0;
    for(unsigned i=0;i<6;i++) probe_expected_mac[i]=(unsigned char)strtoul(ea+3*i,NULL,16);
    for(unsigned u=0;u<3;u++) for(unsigned b=0;b<=15;b++) {
        struct sta_snapshot snap;
        if(!full && (p->unit!=(int)u || p->bss!=b)) continue;
        if(!probe_query_sta(u,b,probe_expected_mac,&snap)) continue;
        if(unit>=0 || (p->samples && (p->unit!=(int)u || p->bss!=b ||
           p->aid!=snap.aid || snap.age<p->age))) return 0;
        unit=(int)u; bss=b; matched=snap;
    }
    if(unit<0) return 0;
    memcpy(p->ea,ea,sizeof(ea));
    p->aid=matched.aid; p->age=matched.age; p->bss=bss;
    p->unit=unit; p->ps=matched.power; p->apsd=matched.delivery;
    p->rssi=matched.signal; p->iface_verified=1;
    p->samples++; p->ps_samples+=(unsigned)matched.power;
    return 1;
}

/* Four-state transient-resilient runtime access verifier (6G/5G/2.4G).
 * Uses steady-state 0-ioctl readiness fast path + single sta_info ioctl once
 * (unit, bss) passed full 4-layer verification; clears cache immediately on
 * mid-run radio/BSS disable or miss and falls back to full 4-layer scan. */
static enum access_state probe_access_check(const char *ip, struct access_path *p) __attribute__((noinline));
static enum access_state probe_access_check(const char *ip, struct access_path *p)
{
    char ea[18];
    struct sta_snapshot cur_snap={0}, best_other={0};
    int other_matched=0;
    unsigned other_u=0, other_b=0;

    if(!p->samples || !probe_ip_on_lan(ip)) {
        p->err_arp++;
        return ACC_TRANSIENT;
    }
    int arp_rc=probe_parse_arp(ip,ea);
    if(arp_rc<0) {
        p->err_arp++;
        return ACC_HIJACK;
    }
    if(arp_rc==0) {
        p->err_arp++;
        return ACC_TRANSIENT;
    }
    if(strcmp(p->ea,ea)!=0)
        return ACC_HIJACK;

    for(unsigned i=0;i<6;i++) probe_expected_mac[i]=(unsigned char)strtoul(ea+3*i,NULL,16);

    int64_t t0=microseconds();
    if(p->unit>=0 && p->unit<3 && p->bss<=15) {
        int hit=0;
        if(p->iface_verified) {
            if(probe_query_sta_mode((unsigned)p->unit,p->bss,probe_expected_mac,&cur_snap,1)) {
                hit=1;
            } else {
                p->iface_verified=0;
            }
        } else if(probe_query_sta((unsigned)p->unit,p->bss,probe_expected_mac,&cur_snap)) {
            p->iface_verified=1;
            hit=1;
        }
        if(hit) {
            int64_t t1=microseconds();
            unsigned dur=probe_clamp_u32(t1-t0);
            if(dur>p->ioctl_max_us) p->ioctl_max_us=dur;
            int ok=(cur_snap.aid==p->aid && cur_snap.age>=p->age);
            p->aid=cur_snap.aid; p->age=cur_snap.age;
            p->ps=cur_snap.power; p->apsd=cur_snap.delivery;
            if(cur_snap.signal) p->rssi=cur_snap.signal;
            p->samples++; p->ps_samples+=(unsigned)cur_snap.power;
            if(ok) return ACC_OK;
            p->roam_count++;
            return ACC_ROAM;
        }
    }

    for(unsigned u=0;u<3;u++) for(unsigned b=0;b<=15;b++) {
        struct sta_snapshot snap;
        if((int)u==p->unit && b==p->bss) continue;
        if(!probe_query_sta(u,b,probe_expected_mac,&snap)) continue;
        if(!other_matched || snap.age<best_other.age) {
            other_u=u; other_b=b; best_other=snap;
        }
        other_matched++;
    }
    {
        int64_t t1=microseconds();
        unsigned dur=probe_clamp_u32(t1-t0);
        if(dur>p->ioctl_max_us) p->ioctl_max_us=dur;
    }

    if(other_matched>0) {
        p->unit=(int)other_u; p->bss=other_b;
        p->aid=best_other.aid; p->age=best_other.age;
        p->ps=best_other.power; p->apsd=best_other.delivery;
        if(best_other.signal) p->rssi=best_other.signal;
        p->iface_verified=1;
        p->samples++; p->ps_samples+=(unsigned)best_other.power;
        p->roam_count++;
        return ACC_ROAM;
    }
    p->err_ioctl++;
    return ACC_TRANSIENT;
}

/* Keep client delivery flags separate from the AP's BSS configuration.
 * Sticky non-null semantics: once valid values are read, transient ioctl
 * errors on later refreshes preserve the previously confirmed metadata. */
static int ap_value(char *dev, char *name, int command, int limit)
{
    int v=-1;
    int rc=name?wl_iovar_getint(dev,name,&v):wl_ioctl(dev,command,&v,sizeof(v));
    return rc || v<(name?0:1) || v>limit ? -1 : v;
}
static void read_ap(struct access_path *p) __attribute__((noinline));
static void read_ap(struct access_path *p)
{
    char iface[24];
    int v;
    if(!p->ap_read) {
        p->ap_apsd=-1; p->ap_wmm=-1; p->bi=-1; p->dtim=-1;
    }
    if(p->unit<0 || p->unit>=3 || p->bss>15) {
        p->ap_read=1;
        return;
    }
    if(p->bss) snprintf(iface,sizeof(iface),"wl%d.%u",p->unit,p->bss);
    else snprintf(iface,sizeof(iface),"wl%d",p->unit);
    if(!probe_band_iface_ready(iface,p->unit,(int)p->bss))
        return;
    v=ap_value(iface,"wme_apsd",0,1);
    if(v>=0) p->ap_apsd=v;
    v=ap_value(iface,"wme_bss_disable",0,1);
    if(v>=0) p->ap_wmm=!v;
    v=ap_value(iface,NULL,WLC_GET_BCNPRD,65535);
    if(v>=0) p->bi=v;
    v=ap_value(iface,NULL,WLC_GET_DTIMPRD,255);
    if(v>=0) p->dtim=v;
    p->ap_read=1;
}

static int probe_nvram_has_token(const char *key, const char *dev)
{
    const char *s=nvram_get(key);
    size_t dlen=strlen(dev);
    while(s && *s) {
        s+=strspn(s," \t\r\n");
        size_t n=strcspn(s," \t\r\n");
        if(n==dlen && !memcmp(s,dev,n))
            return 1;
        s+=n;
    }
    return 0;
}

/* Layers 1+2 pure userspace/sysfs AP readiness fast path (0 wl_ioctl, 0 SIOCETHTOOL):
 * NVRAM radio/BSS/mode + RE STA primary exclusion + br0 membership + sysfs IFF_UP. */
static int probe_iface_fast_ready(const char *ifname, int unit, int sub)
{
    char key[40], path[128];
    const char *v, *mode, *re;

    if(!ifname || !*ifname || strlen(ifname)>=24 ||
       unit<0 || unit>=3 || sub<0 || sub>15)
        return 0;
    snprintf(key,sizeof(key),"wl%d_radio",unit);
    v=nvram_get(key);
    if(v && !strcmp(v,"0")) return 0;
    if(sub>0) {
        snprintf(key,sizeof(key),"wl%d.%d_bss_enabled",unit,sub);
        v=nvram_get(key);
        if(!v || strcmp(v,"1")!=0) return 0;
        snprintf(key,sizeof(key),"wl%d.%d_mode",unit,sub);
        mode=nvram_get(key);
        if(mode && *mode && strcmp(mode,"ap")!=0) return 0;
    } else {
        snprintf(key,sizeof(key),"wl%d_bss_enabled",unit);
        v=nvram_get(key);
        if(v && !strcmp(v,"0")) return 0;
        snprintf(key,sizeof(key),"wl%d_mode",unit);
        mode=nvram_get(key);
        if(mode && *mode && strcmp(mode,"ap")!=0) return 0;
        re=nvram_get("re_mode");
        if(re && !strcmp(re,"1")) {
            if(!mode || strcmp(mode,"ap")!=0)
                return 0;
            if(probe_nvram_has_token("sta_phy_ifnames",ifname) ||
               probe_nvram_has_token("sta_ifnames",ifname))
                return 0;
        }
    }
    snprintf(path,sizeof(path),BT10_PROBE_BRIF "%s",ifname);
    if(access(path,F_OK)) return 0;
#if !defined(BT10_PROBE_TEST) && !defined(BT10_WL_TEST_STUBS)
    {
        char line[64];
        snprintf(path,sizeof(path),BT10_PROBE_SYSNET "%s/flags",ifname);
        FILE *f=fopen(path,"r");
        if(!f) return 0;
        int ok=fgets(line,sizeof(line),f)!=NULL;
        fclose(f);
        if(!ok) return 0;
        char *end=NULL;
        errno=0;
        unsigned long flags=strtoul(line,&end,0);
        if(errno || !end || end==line || !(flags&0x1UL)) return 0;
    }
#endif
    return 1;
}

static int probe_deadline_expired(int64_t deadline_us)
{
    if(deadline_us<=0) return 0;
    int64_t now=microseconds();
    return now>=deadline_us;
}

/* Layers 3+4 driver/firmware AP readiness gate (caller already passed fast_ready). */
static int probe_band_iface_ready_slow(const char *ifname, int64_t deadline_us) __attribute__((noinline));
static int probe_band_iface_ready_slow(const char *ifname, int64_t deadline_us)
{
    char dev[24];
    int up=0, ap=-1;
    if(!ifname || !*ifname || strlen(ifname)>=sizeof(dev)) return 0;
    if(probe_deadline_expired(deadline_us)) return 0;
#if !defined(BT10_PROBE_TEST) && !defined(BT10_WL_TEST_STUBS)
    if(!bt10_wl_drvinfo_ok(ifname)) return 0;
#endif
    snprintf(dev,sizeof(dev),"%s",ifname);
    if(probe_deadline_expired(deadline_us)) return 0;
    if(wl_ioctl(dev,WLC_GET_UP,&up,sizeof(up)) || up!=1) return 0;
    if(probe_deadline_expired(deadline_us)) return 0;
    if(wl_iovar_getint(dev,"ap",&ap) || ap!=1) return 0;
#if !defined(BT10_PROBE_TEST) && !defined(BT10_WL_TEST_STUBS)
    {
        int32_t idx=-1, bss_up=0;
        unsigned char bss_buf[16];
        if(probe_deadline_expired(deadline_us)) return 0;
        memset(bss_buf,0,sizeof(bss_buf));
        if(wl_iovar_getbuf(dev,"bss",&idx,(int)sizeof(idx),bss_buf,(int)sizeof(bss_buf))!=0)
            return 0;
        memcpy(&bss_up,bss_buf,sizeof(bss_up));
        if(bss_up!=1) return 0;
    }
#endif
    return 1;
}

/* Complete four-layer AP readiness gate aligned with bt10_diag_clients.h. */
static int probe_band_iface_ready(const char *ifname, int unit, int sub)
{
    if(!probe_iface_fast_ready(ifname,unit,sub))
        return 0;
    return probe_band_iface_ready_slow(ifname,0);
}

static int probe_band_scan_until(struct probe_band_snap *snap, int64_t deadline_us) __attribute__((noinline));
static int probe_band_scan_until(struct probe_band_snap *snap, int64_t deadline_us)
{
    _Static_assert(sizeof(probe_assoc_buf.data)>=3076,"assoclist min size");
    memset(snap,0,sizeof(*snap));
    for(unsigned u=0;u<3;u++) {
        char cca_dev[24];
        cca_dev[0]=0;
        if(probe_deadline_expired(deadline_us)) return 1;
        for(unsigned b=0;b<=15;b++) {
            char iface[24];
            if(probe_deadline_expired(deadline_us)) return 1;
            if(b) snprintf(iface,sizeof(iface),"wl%u.%u",u,b);
            else snprintf(iface,sizeof(iface),"wl%u",u);
            if(!probe_iface_fast_ready(iface,(int)u,(int)b)) continue;
            if(!probe_band_iface_ready_slow(iface,deadline_us)) {
                if(probe_deadline_expired(deadline_us)) return 1;
                continue;
            }
            if(!cca_dev[0]) snprintf(cca_dev,sizeof(cca_dev),"%s",iface);
            if(probe_deadline_expired(deadline_us)) return 1;
            memset(&probe_assoc_buf,0,sizeof(probe_assoc_buf));
            probe_assoc_buf.data.count=PROBE_ASSOC_CAP;
            if(wl_ioctl(iface,WLC_GET_ASSOCLIST,&probe_assoc_buf.data,(int)sizeof(probe_assoc_buf.data)))
                continue;
            unsigned count=probe_assoc_buf.data.count & MACLIST_T_COUNT_MASK;
            if(count>PROBE_ASSOC_CAP) count=PROBE_ASSOC_CAP;
            for(unsigned k=0;k<count;k++) {
                if(probe_deadline_expired(deadline_us)) return 1;
                const unsigned char *ea=probe_assoc_buf.data.ea[k];
                if((ea[0]&1) || !(ea[0]|ea[1]|ea[2]|ea[3]|ea[4]|ea[5])) continue;
                memset(&probe_sta_buf,0,sizeof(probe_sta_buf));
                if(wl_iovar_getbuf(iface,"sta_info",(void *)ea,6,&probe_sta_buf,(int)sizeof(probe_sta_buf)))
                    continue;
                const sta_info_t *s=&probe_sta_buf.sta;
                unsigned required=WL_STA_ASSOC|WL_STA_AUTHO;
                if(s->ver!=WL_STA_VER_8 || s->len<offsetof(sta_info_t,ea)+sizeof(s->ea) ||
                   s->len>sizeof(probe_sta_buf) || memcmp(&s->ea,ea,6) ||
                   (s->flags&required)!=required || (s->flags&PROBE_BH_STA_FLAGS)) continue;
                snap->band[u].sta++;
                if(s->flags&WL_STA_PS) snap->band[u].ps++;
                if(snap->n_sta<PROBE_BAND_MAX_STA &&
                   s->len>=offsetof(sta_info_t,tx_pkts_retries)+sizeof(s->tx_pkts_retries)) {
                    struct probe_band_sta *st=&snap->stas[snap->n_sta++];
                    st->unit=(unsigned char)u;
                    st->bss=(unsigned char)b;
                    memcpy(st->ea,ea,6);
                    st->aid=(uint16_t)(s->aid&0x3fff);
                    st->in_s=s->in;
                    st->tx_ok=s->tx_pkts_total;
                    st->tx_ret=s->tx_pkts_retries;
                    st->tx_exh=s->tx_pkts_retry_exhausted;
                }
            }
        }
        if(cca_dev[0] && !probe_deadline_expired(deadline_us)) {
            wl_chanim_stats_t req={0};
            memset(&probe_cca_buf,0,sizeof(probe_cca_buf));
            req.version=WL_CHANIM_STATS_VERSION_4;
            req.count=1;
            req.buflen=sizeof(probe_cca_buf);
            int rc=wl_iovar_getbuf(cca_dev,"chanim_stats",&req,
                                   (int)offsetof(wl_chanim_stats_t,stats),
                                   &probe_cca_buf.s,(int)sizeof(probe_cca_buf));
            wl_chanim_stats_t *r=&probe_cca_buf.s;
            chanim_stats_t *cs=r->stats;
            if(!rc && r->version==req.version && r->count==1 &&
               r->buflen>=sizeof(*r) && r->buflen<=sizeof(probe_cca_buf) && cs->acc_ms) {
                snap->band[u].cca_ok=1;
                snap->band[u].txop_pct=cs->acc_ccastats[CCASTATS_TXOP]/(10.0*cs->acc_ms);
                snap->band[u].obss_pct=cs->acc_ccastats[CCASTATS_OBSS]/(10.0*cs->acc_ms);
                snap->band[u].glitch=cs->glitchcnt;
                snap->band[u].bgnoise=cs->bgnoise;
            }
        }
    }
    return 1;
}

static int probe_band_scan(struct probe_band_snap *snap) __attribute__((noinline, unused));
static int probe_band_scan(struct probe_band_snap *snap)
{
    int64_t t0=microseconds();
    int64_t deadline=t0>0 ? t0+1500000LL : 0;
    return probe_band_scan_until(snap,deadline);
}

static void emit_bands(FILE *out) __attribute__((noinline));
static void emit_bands(FILE *out)
{
    static const char *const band_names[3]={"6","5","2.4"};
    static unsigned long long tx_ok[3], tx_ret[3], tx_exh[3];
    unsigned n_start, n_end;
    if(!probe_band_has_start || !probe_band_has_end) return;
    memset(tx_ok,0,sizeof(tx_ok));
    memset(tx_ret,0,sizeof(tx_ret));
    memset(tx_exh,0,sizeof(tx_exh));
    n_start=probe_band_start.n_sta<=PROBE_BAND_MAX_STA ? probe_band_start.n_sta : PROBE_BAND_MAX_STA;
    n_end=probe_band_end.n_sta<=PROBE_BAND_MAX_STA ? probe_band_end.n_sta : PROBE_BAND_MAX_STA;
    for(unsigned i=0;i<n_end;i++) {
        const struct probe_band_sta *c=&probe_band_end.stas[i];
        if(c->unit>=3) continue;
        const struct probe_band_sta *p=NULL;
        for(unsigned j=0;j<n_start;j++) {
            const struct probe_band_sta *cand=&probe_band_start.stas[j];
            if(cand->unit==c->unit && cand->bss==c->bss &&
               cand->aid==c->aid && memcmp(cand->ea,c->ea,6)==0) {
                p=cand;
                break;
            }
        }
        if(p) {
            if(c->in_s>=p->in_s && c->tx_ok>=p->tx_ok &&
               c->tx_ret>=p->tx_ret && c->tx_exh>=p->tx_exh) {
                tx_ok[c->unit]+=c->tx_ok-p->tx_ok;
                tx_ret[c->unit]+=c->tx_ret-p->tx_ret;
                tx_exh[c->unit]+=c->tx_exh-p->tx_exh;
            }
        } else if(c->in_s>0 && c->in_s<=135) {
            tx_ok[c->unit]+=c->tx_ok;
            tx_ret[c->unit]+=c->tx_ret;
            tx_exh[c->unit]+=c->tx_exh;
        }
    }
    fputs(",\"bands\":[",out);
    for(unsigned u=0;u<3;u++) {
        const struct probe_band_metrics *m=&probe_band_end.band[u];
        fprintf(out,"%s{\"unit\":%u,\"band\":\"%s\",\"sta\":%u,\"ps\":%u,"
                "\"tx_ok\":%llu,\"tx_ret\":%llu,\"tx_exh\":%llu,",
                u?",":"",u,band_names[u],m->sta,m->ps,
                tx_ok[u],tx_ret[u],tx_exh[u]);
        if(m->cca_ok) {
            fprintf(out,"\"txop_pct\":%.2f,\"obss_pct\":%.2f,\"glitch\":%u,\"bgnoise\":%d}",
                    m->txop_pct,m->obss_pct,m->glitch,m->bgnoise);
        } else {
            fputs("\"txop_pct\":null,\"obss_pct\":null,\"glitch\":null,\"bgnoise\":null}",out);
        }
    }
    fputc(']',out);
}

static void emit_value(FILE *out,const char *name,int value)
{
    fprintf(out,"\"%s\":",name);
    if(value<0) fputs("null,",out);
    else fprintf(out,"%d,",value);
}
static void emit_group(FILE *out,const struct access_path *p,int flag) __attribute__((noinline));
static void emit_group(FILE *out,const struct access_path *p,int flag)
{
    unsigned sent=0,n=0,slow=0;
    unsigned lim=p->echo.sent<COUNT?p->echo.sent:COUNT;
    for(unsigned i=0;i<lim;i++){
        if(p->before[i]!=flag+1) continue;
        sent++;
        if(!p->echo.seen[i]) continue;
        if(n<COUNT) probe_sorted[n++]=p->echo.ms[i];
        slow+=p->echo.ms[i]>50;
    }
    fprintf(out,",\"ps_%s\":{\"sent\":%u,\"received\":%u,\"over50\":%u,\"p95_us\":",
            flag?"on":"off",sent,n,slow);
    if(n>=20){
        qsort(probe_sorted,n,sizeof(double),compare_ms);
        fprintf(out,"%.0f",probe_sorted[(95*n-1)/100]*1000);
    } else fputs("null",out);
    fputc('}',out);
}

static void emit_access(FILE *out,const struct access_path *p) __attribute__((noinline));
static void emit_access(FILE *out,const struct access_path *p)
{
    const struct sample *s=&p->echo;
    unsigned n=0,i;
    unsigned lim=s->sent<COUNT?s->sent:COUNT;
    unsigned tx_sent=(p->slot || p->tx_sent || p->skipped) ? p->tx_sent : s->sent;
    fprintf(out,",\"start_uptime\":%ld,\"access\":{\"reason\":\"%s\",\"samples\":%u,"
            "\"ps_samples\":%u,\"ps_transition\":%u,",started,
            p->reason?p->reason:"unavailable",p->samples,p->ps_samples,p->ps_transitions);
    if(p->samples) fprintf(out,"\"unit\":%d,\"ps\":%d,\"apsd\":%d,",p->unit,p->ps,p->apsd);
    else fputs("\"unit\":null,\"ps\":null,\"apsd\":null,",out);
    emit_value(out,"bss",p->samples?(int)p->bss:-1);
    emit_value(out,"ap_apsd",p->ap_read?p->ap_apsd:-1);
    emit_value(out,"ap_wmm",p->ap_read?p->ap_wmm:-1);
    emit_value(out,"bi_tu",p->ap_read?p->bi:-1);
    emit_value(out,"dtim",p->ap_read?p->dtim:-1);
    emit_value(out,"ps_max_us",p->max_us?p->max_us:-1);
    if(p->rssi) fprintf(out,"\"rssi_dbm\":%d,",p->rssi);
    else fputs("\"rssi_dbm\":null,",out);
    fprintf(out,"\"sent\":%u,\"tx_sent\":%u,\"skipped\":%u,\"skipped_seq\":[",
            s->sent,tx_sent,p->skipped);
    if(p->skipped) {
        unsigned sk_first=1;
        for(i=0;i<lim;i++) {
            if(!probe_skipped_slot[i]) continue;
            if(!sk_first) fputc(',',out);
            sk_first=0;
            fprintf(out,"%u",i);
        }
    }
    fprintf(out,"],\"received\":%u,"
            "\"err_late\":%u,\"err_send\":%u,\"err_recv\":%u,\"err_poll\":%u,"
            "\"err_ioctl\":%u,\"err_arp\":%u,\"roam_count\":%u,\"ioctl_max_us\":%u,",
            s->n,
            p->err_late,p->err_send,p->err_recv,p->err_poll,
            p->err_ioctl,p->err_arp,p->roam_count,p->ioctl_max_us);
    if(p->max_late_us) fprintf(out,"\"max_late_us\":%u,",p->max_late_us);
    if(p->err_no) fprintf(out,"\"err_no\":%d,",p->err_no);
    fputs("\"history\":[",out);
    for(i=0;i<lim;i++) {
        if(i) fputc(',',out);
        if(!s->seen[i]) { fputs("null",out); continue; }
        if(n<COUNT) probe_sorted[n++]=s->ms[i];
        fprintf(out,"%.3f",s->ms[i]);
    }
    fputs("],\"p95_us\":",out);
    if(n) {
        qsort(probe_sorted,n,sizeof(double),compare_ms);
        fprintf(out,"%.0f",probe_sorted[(95*n-1)/100]*1000);
    } else fputs("null",out);
    fputs(",\"ps_history\":[",out);
    for(i=0;i<lim;i++){
        if(i) fputc(',',out);
        if(p->before[i]==1 || p->before[i]==2) fprintf(out,"%d",p->before[i]-1);
        else fputs("null",out);
    }
    fputc(']',out);
    if(p->reason && !strcmp(p->reason,"done")){
        emit_group(out,p,1);
        emit_group(out,p,0);
    }
    fputc('}',out);
}

static void emit(FILE *out,const char *mac,const struct sample *s,int running,
                 struct totals start,struct totals now) __attribute__((noinline));
static void emit(FILE *out,const char *mac,const struct sample *s,int running,
                 struct totals start,struct totals now)
{
    double diff=0;
    unsigned n=0, i, pairs=0;
    fprintf(out,"{\"mac\":\"%s\",\"uptime\":%ld,\"running\":%d,\"sent\":%u,\"received\":%u,"
                "\"accel\":%d,\"history\":[",mac,seconds_now(),running,s->sent,s->n,
            !access("/sys/module/archer",F_OK) || !access("/sys/module/pktflow",F_OK));
    unsigned lim=s->sent<COUNT?s->sent:COUNT;
    for(i=0;i<lim;i++) {
        if(i) fputc(',',out);
        if (!s->seen[i]) { fputs("null",out); continue; }
        if(n<COUNT) probe_sorted[n++]=s->ms[i];
        fprintf(out,"%.3f",s->ms[i]);
        if(i && s->seen[i-1]) { diff+=__builtin_fabs(s->ms[i]-s->ms[i-1]); pairs++; }
    }
    fputc(']',out);
    if(n) {
        qsort(probe_sorted,n,sizeof(double),compare_ms);
        fprintf(out,",\"p95\":%.3f,\"p99\":%.3f",probe_sorted[(95*n-1)/100],probe_sorted[(99*n-1)/100]);
    }
    if(pairs) fprintf(out,",\"jitter\":%.3f",diff/pairs);
    if(start.total && now.total>start.total && now.idle>=start.idle &&
       now.idle-start.idle<=now.total-start.total)
        fprintf(out,",\"cpu\":%.1f",100.0*(1.0-(double)(now.idle-start.idle)/(now.total-start.total)));
    if(start.softnet>0 && now.softnet==start.softnet && now.drops>=start.drops &&
       now.squeeze>=start.squeeze)
        fprintf(out,",\"softdrops\":%llu,\"squeeze\":%llu",now.drops-start.drops,now.squeeze-start.squeeze);
    if(start.softnet>0 && now.softnet==start.softnet && now.softnet<=4) {
        for(i=0;i<(unsigned)now.softnet;i++)
            if(now.squeeze_cpu[i]<start.squeeze_cpu[i]) break;
        if(i==(unsigned)now.softnet) {
            fputs(",\"squeeze_cpu\":[",out);
            for(i=0;i<(unsigned)now.softnet;i++)
                fprintf(out,"%s%u",i?",":"",now.squeeze_cpu[i]-start.squeeze_cpu[i]);
            fputc(']',out);
        }
        for(i=0;i<(unsigned)now.softnet;i++)
            if(now.drops_cpu[i]<start.drops_cpu[i]) break;
        if(i==(unsigned)now.softnet) {
            fputs(",\"softdrops_cpu\":[",out);
            for(i=0;i<(unsigned)now.softnet;i++)
                fprintf(out,"%s%u",i?",":"",now.drops_cpu[i]-start.drops_cpu[i]);
            fputc(']',out);
        }
    }
    if(!running && (!s->done || s->n!=s->reported)) fputs(",\"error\":1",out);
    if(!running) emit_bands(out);
    emit_access(out,&client);
    fputs("}\n",out);
}
static void publish(const char *mac,const struct sample *s,int running,struct totals start) __attribute__((noinline));
static void publish(const char *mac,const struct sample *s,int running,struct totals start)
{
    char path[]=BT10_PROBE_FILE ".XXXXXX";
    int fd=mkstemp(path);
    if(fd<0) return;
    FILE *fp=fdopen(fd,"w");
    if(fp) {
        emit(fp,mac,s,running,start,read_totals());
        int bad=ferror(fp);
        if(!fclose(fp) && !bad && !rename(path,BT10_PROBE_FILE)) return;
    } else close(fd);
    unlink(path);
}
#ifndef BT10_PROBE_TEST
#ifndef BT10_PING
#define BT10_PING "/bin/ping"
#endif
struct stream {
    pid_t pid;
    struct sample *sample;
    char line[512];
    size_t used;
};
static char probe_collect_buf[1024];

static int launch_ping(struct stream *s,struct pollfd *f,const char *ip,struct sample *echo) __attribute__((noinline));
static int launch_ping(struct stream *s,struct pollfd *f,const char *ip,struct sample *echo)
{
    int p[2];
    if(pipe2(p,O_CLOEXEC)) return 0;
    s->pid=fork();
    if(!s->pid) {
        close(p[0]);
        if(dup2(p[1],STDOUT_FILENO)<0 || fcntl(STDOUT_FILENO,F_SETFD,0)) _exit(126);
        if(p[1]!=STDOUT_FILENO) close(p[1]);
        execl(BT10_PING,"ping","-4","-I","br0","-c","120","-W","2",ip,(char *)NULL);
        _exit(127);
    }
    close(p[1]);
    if(s->pid<0) { close(p[0]); return 0; }
    s->sample=echo;
    *f=(struct pollfd){p[0],POLLIN,0};
    return 1;
}
static void stop_ping(struct stream *s,struct pollfd *f,int cancel) __attribute__((noinline));
static void stop_ping(struct stream *s,struct pollfd *f,int cancel)
{
    if(f->fd<0) return;
    close(f->fd);
    f->fd=-1;
    if(cancel) kill(s->pid,SIGKILL);
    while(waitpid(s->pid,NULL,0)<0 && errno==EINTR) {}
}
static void collect(struct stream *s,struct pollfd *f) __attribute__((noinline));
static void collect(struct stream *s,struct pollfd *f)
{
    ssize_t n=read(f->fd,probe_collect_buf,sizeof(probe_collect_buf));
    if(n<0 && errno==EINTR) return;
    if(n<=0){stop_ping(s,f,n<0);return;}
    for(ssize_t i=0;i<n;i++) {
        if(probe_collect_buf[i]=='\n') {
            size_t u=s->used<sizeof(s->line)?s->used:sizeof(s->line)-1;
            s->line[u]=0;
            parse_echo(s->sample,s->line);
            s->used=0;
        } else if(s->used<sizeof(s->line)-1) s->line[s->used++]=probe_collect_buf[i];
    }
}
/* One local 56-byte-payload echo per second, without a second traffic
 * source. Record power state BEFORE transmission, never on receipt. */
struct access_echo {
    uint8_t type, code;
    uint16_t sum, id, seq;
    uint32_t stamp[2], pad[12];
};
struct access_run {
    struct sockaddr_in peer;
    int64_t origin, sent_us[COUNT];
};
static struct stream probe_stream;
static struct sample probe_node;
static struct access_run probe_run;

static uint16_t echo_sum(const struct access_echo *pkt)
{
    const unsigned char *p=(const unsigned char *)pkt;
    unsigned sum=0;
    for(size_t i=0;i<sizeof(*pkt);i+=2) sum+=(unsigned)p[i]*256+p[i+1];
    while(sum>>16) sum=(sum&65535)+(sum>>16);
    return htons((uint16_t)~sum);
}
static struct access_echo make_echo(unsigned i,int64_t us)
{
    struct access_echo e={.type=8,.id=htons(getpid()),.seq=htons(i),
        .stamp={(uint32_t)us,(uint32_t)(us>>32)}};
    e.sum=echo_sum(&e);
    return e;
}
static int open_access(struct access_run *run,const char *ip) __attribute__((noinline));
static int open_access(struct access_run *run,const char *ip)
{
    run->peer.sin_family=AF_INET;
    if(inet_pton(AF_INET,ip,&run->peer.sin_addr)!=1) return -1;
    int fd=socket(AF_INET,SOCK_RAW|SOCK_NONBLOCK|SOCK_CLOEXEC,IPPROTO_ICMP);
    if(fd<0) return -1;
    if(setsockopt(fd,SOL_SOCKET,SO_BINDTODEVICE,"br0",4) ||
       connect(fd,(struct sockaddr *)&run->peer,sizeof(run->peer))){
        close(fd);
        return -1;
    }
    return fd;
}
static void accept_echo(struct access_run *run,struct sample *s,
                        const unsigned char *buf,int len,int64_t when) __attribute__((noinline));
static void accept_echo(struct access_run *run,struct sample *s,
                        const unsigned char *buf,int len,int64_t when)
{
    struct access_echo e;
    unsigned off,seq;
    if(len<20 || buf[0]>>4!=4 || buf[9]!=IPPROTO_ICMP ||
       memcmp(buf+12,&run->peer.sin_addr,4)) return;
    off=(buf[0]&15)*4;
    if(off<20 || off+sizeof(e)!=(size_t)len) return;
    memcpy(&e,buf+off,sizeof(e));
    seq=ntohs(e.seq);
    if(seq>=COUNT || seq>=s->sent || s->seen[seq] || e.type || e.code || e.id!=htons(getpid()) ||
       echo_sum(&e)) return;
    int64_t us=run->sent_us[seq];
    struct access_echo expected=make_echo(seq,us);
    if(!us || when<us || when-us>10000000LL ||
       memcmp(e.stamp,expected.stamp,sizeof(e.stamp)) ||
       memcmp(e.pad,expected.pad,sizeof(e.pad))) return;
    s->ms[seq]=(when-us)/1000.0;
    s->seen[seq]=1;
    s->n++;
}
static int64_t access_due(const struct access_run *run,unsigned seq)
{
    return run->origin+(seq<COUNT?seq:COUNT+1)*1000000LL;
}
static int access_is_frozen(const struct access_path *p)
{
    return p->reason!=NULL && strcmp(p->reason,"running")!=0;
}
static int access_drain_soerr(int fd) __attribute__((noinline));
static int access_drain_soerr(int fd)
{
    static int soerr;
    static socklen_t slen;
    soerr=0;
    slen=sizeof(soerr);
    if(getsockopt(fd,SOL_SOCKET,SO_ERROR,&soerr,&slen)<0)
        return errno;
    return soerr;
}
static int read_access_ps(const struct access_path *p) __attribute__((noinline));
static int read_access_ps(const struct access_path *p)
{
    char iface[24];
    unsigned required=WL_STA_ASSOC|WL_STA_AUTHO;
    if(!p->samples || p->unit<0 || p->unit>=3 || p->bss>15) return -1;
    for(unsigned i=0;i<6;i++) probe_expected_mac[i]=(unsigned char)strtoul(p->ea+3*i,NULL,16);
    if(p->bss) snprintf(iface,sizeof(iface),"wl%d.%u",p->unit,p->bss);
    else snprintf(iface,sizeof(iface),"wl%d",p->unit);
    if(!probe_iface_fast_ready(iface,p->unit,(int)p->bss)) return -1;
    memset(&probe_sta_buf,0,sizeof(probe_sta_buf));
    if(wl_iovar_getbuf(iface,"sta_info",probe_expected_mac,6,&probe_sta_buf,sizeof(probe_sta_buf)))
        return -1;
    const sta_info_t *s=&probe_sta_buf.sta;
    if(s->ver!=WL_STA_VER_8 || s->len<offsetof(sta_info_t,tx_pkts_fw_total) ||
       s->len>sizeof(probe_sta_buf) || memcmp(&s->ea,probe_expected_mac,6) ||
       (s->flags&required)!=required || (s->flags&WL_STA_WDS) ||
       (s->aid&0x3fff)!=p->aid) return -1;
    return !!(s->flags&WL_STA_PS);
}

/* Non-blocking fork()+pipe STA ioctl worker: isolates dhd_wl_ioctl D-state
 * sleeps from the 120s ICMP parent loop without linking -lpthread. */
enum acc_req_kind {
    ACC_REQ_PRE = 1,
    ACC_REQ_POST = 2,
    ACC_REQ_FINAL = 3,
    ACC_REQ_QUIT = 4
};

struct acc_worker_req {
    uint32_t seq;
    uint8_t kind;
    uint8_t unit;
    uint8_t bss;
    uint8_t iface_verified;
    uint8_t expected_mac[6];
    uint8_t pad[2];
    uint32_t aid;
    uint32_t age;
};

struct acc_worker_resp {
    uint32_t seq;
    uint8_t kind;
    uint8_t state;
    uint8_t unit;
    uint8_t bss;
    uint8_t iface_verified;
    uint8_t ps_ok;
    int8_t ps;
    int8_t apsd;
    int8_t rssi;
    uint8_t ap_valid;
    int8_t ap_apsd;
    int8_t ap_wmm;
    int32_t bi;
    int32_t dtim;
    uint32_t aid;
    uint32_t age;
    uint32_t dur_us;
};

struct access_worker {
    pid_t pid;
    int req_fd;
    int resp_fd;
    int active;
    int busy;
    uint8_t pending_kind;
    uint32_t pending_seq;
    int64_t req_sent_us;
    int pre_valid;
    uint32_t pre_seq;
    int64_t pre_sent_us;
    int64_t pre_recv_us;
    struct acc_worker_resp pre_resp;
    int post_waiting;
    uint32_t post_seq;
    int8_t post_pre_ps;
    int64_t post_sent_us;
    int final_sent;
    int final_done;
    int64_t final_sent_us;
};

static struct access_worker acc_worker;
static struct acc_worker_req probe_req_buf;
static struct acc_worker_resp probe_resp_buf;
static struct acc_worker_resp probe_pre_copy;

static int worker_read_full(int fd, void *buf, size_t len) __attribute__((noinline));
static int worker_read_full(int fd, void *buf, size_t len)
{
    unsigned char *p=(unsigned char *)buf;
    size_t got=0;
    if(len>80) return 0;
    while(got<len) {
        ssize_t n=read(fd,p+got,len-got);
        if(n<0 && errno==EINTR) continue;
        if(n<=0) return 0;
        got+=(size_t)n;
    }
    return 1;
}

static int worker_write_full(int fd, const void *buf, size_t len) __attribute__((noinline));
static int worker_write_full(int fd, const void *buf, size_t len)
{
    const unsigned char *p=(const unsigned char *)buf;
    size_t put=0;
    if(len>80) return 0;
    while(put<len) {
        ssize_t n=write(fd,p+put,len-put);
        if(n<0 && errno==EINTR) continue;
        if(n<=0) return 0;
        put+=(size_t)n;
    }
    return 1;
}

static void worker_fill_ap(unsigned u, unsigned b, struct acc_worker_resp *resp) __attribute__((noinline));
static void worker_fill_ap(unsigned u, unsigned b, struct acc_worker_resp *resp)
{
    char iface[24];
    int v;
    resp->ap_valid=0;
    resp->ap_apsd=-1; resp->ap_wmm=-1; resp->bi=-1; resp->dtim=-1;
    if(u>=3 || b>15) return;
    if(b) snprintf(iface,sizeof(iface),"wl%u.%u",u,b);
    else snprintf(iface,sizeof(iface),"wl%u",u);
    if(!probe_band_iface_ready(iface,(int)u,(int)b))
        return;
    resp->ap_valid=1;
    v=ap_value(iface,"wme_apsd",0,1);
    if(v>=0) resp->ap_apsd=(int8_t)v;
    v=ap_value(iface,"wme_bss_disable",0,1);
    if(v>=0) resp->ap_wmm=(int8_t)(!v);
    v=ap_value(iface,NULL,WLC_GET_BCNPRD,65535);
    if(v>=0) resp->bi=v;
    v=ap_value(iface,NULL,WLC_GET_DTIMPRD,255);
    if(v>=0) resp->dtim=v;
}

static void worker_handle_pre(const struct acc_worker_req *req, struct acc_worker_resp *resp) __attribute__((noinline));
static void worker_handle_pre(const struct acc_worker_req *req, struct acc_worker_resp *resp)
{
    struct sta_snapshot cur_snap={0}, best_other={0};
    int hit=0, other_matched=0;
    unsigned other_u=0, other_b=0;
    uint8_t verified=req->iface_verified ? 1 : 0;
    int64_t t0=microseconds();

    resp->seq=req->seq;
    resp->kind=req->kind;
    resp->unit=req->unit;
    resp->bss=req->bss;
    resp->aid=req->aid;
    resp->age=req->age;
    resp->ap_apsd=-1; resp->ap_wmm=-1; resp->bi=-1; resp->dtim=-1;

    if(req->unit<3 && req->bss<=15) {
        if(verified) {
            if(probe_query_sta_mode(req->unit,req->bss,req->expected_mac,&cur_snap,1)) {
                hit=1;
            } else {
                verified=0;
            }
        } else if(probe_query_sta(req->unit,req->bss,req->expected_mac,&cur_snap)) {
            verified=1;
            hit=1;
        }
    }
    if(hit) {
        int ok=(cur_snap.aid==req->aid && cur_snap.age>=req->age);
        resp->state=(uint8_t)(ok ? ACC_OK : ACC_ROAM);
        resp->unit=req->unit; resp->bss=req->bss;
        resp->iface_verified=verified;
        resp->aid=cur_snap.aid; resp->age=cur_snap.age;
        resp->ps=(int8_t)cur_snap.power;
        resp->apsd=(int8_t)cur_snap.delivery;
        resp->rssi=(int8_t)cur_snap.signal;
    } else {
        for(unsigned u=0;u<3;u++) for(unsigned b=0;b<=15;b++) {
            struct sta_snapshot snap;
            if(u==req->unit && b==req->bss) continue;
            if(!probe_query_sta(u,b,req->expected_mac,&snap)) continue;
            if(!other_matched || snap.age<best_other.age) {
                other_u=u; other_b=b; best_other=snap;
            }
            other_matched++;
        }
        if(other_matched>0) {
            resp->state=ACC_ROAM;
            resp->unit=(uint8_t)other_u; resp->bss=(uint8_t)other_b;
            resp->iface_verified=1;
            resp->aid=best_other.aid; resp->age=best_other.age;
            resp->ps=(int8_t)best_other.power;
            resp->apsd=(int8_t)best_other.delivery;
            resp->rssi=(int8_t)best_other.signal;
        } else {
            resp->state=ACC_TRANSIENT;
            resp->iface_verified=verified;
        }
    }
    {
        int64_t t1=microseconds();
        resp->dur_us=probe_clamp_u32(t1-t0);
    }
    if(resp->state==ACC_ROAM || req->kind==ACC_REQ_FINAL)
        worker_fill_ap(resp->unit,resp->bss,resp);
}

static void worker_handle_post(const struct acc_worker_req *req, struct acc_worker_resp *resp) __attribute__((noinline));
static void worker_handle_post(const struct acc_worker_req *req, struct acc_worker_resp *resp)
{
    char iface[24];
    unsigned required=WL_STA_ASSOC|WL_STA_AUTHO;
    int64_t t0=microseconds();

    resp->seq=req->seq;
    resp->kind=ACC_REQ_POST;
    resp->unit=req->unit;
    resp->bss=req->bss;
    resp->iface_verified=req->iface_verified;
    resp->ps_ok=0;
    resp->ps=0;
    resp->ap_apsd=-1; resp->ap_wmm=-1; resp->bi=-1; resp->dtim=-1;

    if(req->unit<3 && req->bss<=15) {
        if(req->bss) snprintf(iface,sizeof(iface),"wl%u.%u",req->unit,req->bss);
        else snprintf(iface,sizeof(iface),"wl%u",req->unit);
        if(!probe_iface_fast_ready(iface,(int)req->unit,(int)req->bss)) {
            resp->iface_verified=0;
        } else {
            memset(&probe_sta_buf,0,sizeof(probe_sta_buf));
            if(!wl_iovar_getbuf(iface,"sta_info",(void *)req->expected_mac,6,&probe_sta_buf,sizeof(probe_sta_buf))) {
                const sta_info_t *s=&probe_sta_buf.sta;
                if(s->ver==WL_STA_VER_8 && s->len>=offsetof(sta_info_t,tx_pkts_fw_total) &&
                   s->len<=sizeof(probe_sta_buf) && !memcmp(&s->ea,req->expected_mac,6) &&
                   (s->flags&required)==required && !(s->flags&WL_STA_WDS) &&
                   (s->aid&0x3fff)==req->aid) {
                    resp->ps_ok=1;
                    resp->ps=(int8_t)(!!(s->flags&WL_STA_PS));
                }
            }
        }
    }
    {
        int64_t t1=microseconds();
        resp->dur_us=probe_clamp_u32(t1-t0);
    }
}

static void access_sta_worker_loop(int req_fd, int resp_fd) __attribute__((noinline));
static void access_sta_worker_loop(int req_fd, int resp_fd)
{
    _Static_assert(sizeof(struct acc_worker_req)<=80,"req fits PIPE_BUF");
    _Static_assert(sizeof(struct acc_worker_resp)<=80,"resp fits PIPE_BUF");
    for(;;) {
        if(!worker_read_full(req_fd,&probe_req_buf,sizeof(probe_req_buf)))
            break;
        if(probe_req_buf.kind==ACC_REQ_QUIT)
            break;
        memset(&probe_resp_buf,0,sizeof(probe_resp_buf));
        if(probe_req_buf.kind==ACC_REQ_POST)
            worker_handle_post(&probe_req_buf,&probe_resp_buf);
        else
            worker_handle_pre(&probe_req_buf,&probe_resp_buf);
        if(!worker_write_full(resp_fd,&probe_resp_buf,sizeof(probe_resp_buf)))
            break;
    }
    close(req_fd);
    close(resp_fd);
    _exit(0);
}

static void reap_child_after_sigkill(pid_t pid) __attribute__((noinline));
static void reap_child_after_sigkill(pid_t pid)
{
    int st=0;
    if(pid<=0) return;
    kill(pid,SIGKILL);
    pid_t r=waitpid(pid,&st,WNOHANG);
    if(r==pid || (r<0 && errno==ECHILD)) return;
    for(unsigned k=0;k<5;k++) {
        usleep(10000);
        r=waitpid(pid,&st,WNOHANG);
        if(r==pid || (r<0 && errno==ECHILD)) return;
    }
}

static int run_band_scan_bounded(struct probe_band_snap *out, int64_t budget_us,
                                 int lock_fd, int icmp_fd) __attribute__((noinline));
static int run_band_scan_bounded(struct probe_band_snap *out, int64_t budget_us,
                                 int lock_fd, int icmp_fd)
{
    int p[2]={-1,-1};
    if(!out) return 0;
    int64_t t0=microseconds();
    int64_t deadline=(t0>0 && budget_us>0) ? t0+budget_us : 0;
    if(pipe2(p,O_CLOEXEC)) {
        return probe_band_scan_until(out,deadline);
    }
    pid_t parent_pid=getpid();
    fflush(NULL);
    pid_t pid=fork();
    if(pid<0) {
        close(p[0]); close(p[1]);
        return probe_band_scan_until(out,deadline);
    }
    if(pid==0) {
        sigset_t mask;
        prctl(PR_SET_PDEATHSIG,SIGKILL);
        if(getppid()!=parent_pid) _exit(0);
        signal(SIGTERM,SIG_DFL);
        signal(SIGINT,SIG_DFL);
        signal(SIGPIPE,SIG_IGN);
        sigemptyset(&mask);
        sigprocmask(SIG_SETMASK,&mask,NULL);
        if(lock_fd>=0) close(lock_fd);
        if(icmp_fd>=0) close(icmp_fd);
        close(p[0]);
        int64_t ct0=microseconds();
        int64_t cdl=(ct0>0 && budget_us>0) ? ct0+budget_us : 0;
        int ok=probe_band_scan_until(out,cdl);
        if(ok) {
            const unsigned char *src=(const unsigned char *)out;
            size_t put=0;
            while(put<sizeof(*out)) {
                ssize_t n=write(p[1],src+put,sizeof(*out)-put);
                if(n<0 && errno==EINTR) continue;
                if(n<=0) break;
                put+=(size_t)n;
            }
        }
        close(p[1]);
        _exit(0);
    }
    close(p[1]);
    int fl=fcntl(p[0],F_GETFL,0);
    if(fl<0 || fcntl(p[0],F_SETFL,fl|O_NONBLOCK)<0) {
        close(p[0]);
        reap_child_after_sigkill(pid);
        memset(out,0,sizeof(*out));
        return 0;
    }
    unsigned char *dst=(unsigned char *)out;
    size_t got=0;
    int ok=0;
    while(got<sizeof(*out)) {
        int wait_ms=100;
        if(deadline>0) {
            int64_t now=microseconds();
            int64_t left=deadline-now;
            wait_ms=left<=0 ? 0 : (int)((left+999)/1000);
            if(wait_ms>1000) wait_ms=1000;
        }
        struct pollfd pf={p[0],POLLIN,0};
        int r=poll(&pf,1,wait_ms);
        if(r<0 && errno==EINTR) continue;
        if(r>0 && (pf.revents&(POLLIN|POLLHUP))) {
            ssize_t n=read(p[0],dst+got,sizeof(*out)-got);
            if(n<0 && errno==EINTR) continue;
            if(n<0 && (errno==EAGAIN || errno==EWOULDBLOCK)) {
                if(deadline>0 && microseconds()>=deadline) break;
                continue;
            }
            if(n<=0) break;
            got+=(size_t)n;
            if(got==sizeof(*out)) { ok=1; break; }
            continue;
        }
        if(r<0 || (r>0 && (pf.revents&(POLLERR|POLLNVAL)))) break;
        if(deadline>0 && microseconds()>=deadline) break;
    }
    close(p[0]);
    if(ok) {
        int st=0, reaped=0;
        for(unsigned k=0;k<5;k++) {
            pid_t wr=waitpid(pid,&st,WNOHANG);
            if(wr==pid || (wr<0 && errno==ECHILD)) { reaped=1; break; }
            usleep(10000);
        }
        if(!reaped) reap_child_after_sigkill(pid);
        return 1;
    }
    reap_child_after_sigkill(pid);
    memset(out,0,sizeof(*out));
    return 0;
}

static int start_access_worker(struct access_worker *w, struct pollfd *pf,
                               int lock_fd, int ping_fd, int icmp_fd) __attribute__((noinline));
static int start_access_worker(struct access_worker *w, struct pollfd *pf,
                               int lock_fd, int ping_fd, int icmp_fd)
{
    int req_p[2]={-1,-1}, resp_p[2]={-1,-1};
    memset(w,0,sizeof(*w));
    w->pid=-1; w->req_fd=-1; w->resp_fd=-1;
    if(pf) { pf->fd=-1; pf->events=0; pf->revents=0; }
    if(pipe2(req_p,O_CLOEXEC)) return 0;
    if(pipe2(resp_p,O_CLOEXEC)) {
        close(req_p[0]); close(req_p[1]);
        return 0;
    }
    pid_t parent_pid=getpid();
    fflush(NULL);
    pid_t pid=fork();
    if(pid<0) {
        close(req_p[0]); close(req_p[1]);
        close(resp_p[0]); close(resp_p[1]);
        return 0;
    }
    if(pid==0) {
        sigset_t mask;
        prctl(PR_SET_PDEATHSIG,SIGKILL);
        if(getppid()!=parent_pid) _exit(0);
        signal(SIGTERM,SIG_DFL);
        signal(SIGINT,SIG_DFL);
        signal(SIGPIPE,SIG_IGN);
        sigemptyset(&mask);
        sigprocmask(SIG_SETMASK,&mask,NULL);
        if(lock_fd>=0) close(lock_fd);
        if(ping_fd>=0) close(ping_fd);
        if(icmp_fd>=0) close(icmp_fd);
        close(req_p[1]);
        close(resp_p[0]);
        access_sta_worker_loop(req_p[0],resp_p[1]);
        _exit(0);
    }
    close(req_p[0]);
    close(resp_p[1]);
    int fl1=fcntl(req_p[1],F_GETFL,0);
    int fl2=fcntl(resp_p[0],F_GETFL,0);
    if(fl1<0 || fcntl(req_p[1],F_SETFL,fl1|O_NONBLOCK)<0 ||
       fl2<0 || fcntl(resp_p[0],F_SETFL,fl2|O_NONBLOCK)<0) {
        close(req_p[1]); close(resp_p[0]);
        reap_child_after_sigkill(pid);
        return 0;
    }
    w->pid=pid;
    w->req_fd=req_p[1];
    w->resp_fd=resp_p[0];
    w->active=1;
    if(pf) { pf->fd=w->resp_fd; pf->events=POLLIN; pf->revents=0; }
    return 1;
}

static void stop_access_worker(struct access_worker *w, struct pollfd *pf) __attribute__((noinline));
static void stop_access_worker(struct access_worker *w, struct pollfd *pf)
{
    if(w->req_fd>=0) { close(w->req_fd); w->req_fd=-1; }
    if(w->pid>0) {
        pid_t pid=w->pid;
        int reaped=0, st=0;
        kill(pid,SIGTERM);
        for(unsigned k=0;k<15;k++) {
            pid_t r=waitpid(pid,&st,WNOHANG);
            if(r==pid || (r<0 && errno==ECHILD)) { reaped=1; break; }
            usleep(10000);
        }
        if(!reaped)
            reap_child_after_sigkill(pid);
        w->pid=-1;
    }
    if(w->resp_fd>=0) { close(w->resp_fd); w->resp_fd=-1; }
    if(pf) { pf->fd=-1; pf->events=0; pf->revents=0; }
    w->active=0;
    w->busy=0;
    w->pre_valid=0;
    w->post_waiting=0;
    w->final_sent=0;
    w->final_done=0;
}

static void finish_access(struct pollfd *f, struct pollfd *wf, const char *reason)
{
    if(f->fd>=0) close(f->fd);
    f->fd=-1;
    client.reason=reason;
    stop_access_worker(&acc_worker,wf);
}

static void merge_worker_ap(struct access_path *p, const struct acc_worker_resp *r)
{
    if(!r->ap_valid) return;
    if(r->ap_apsd>=0) p->ap_apsd=r->ap_apsd;
    if(r->ap_wmm>=0) p->ap_wmm=r->ap_wmm;
    if(r->bi>=0) p->bi=r->bi;
    if(r->dtim>=0) p->dtim=r->dtim;
    p->ap_read=1;
}

static void apply_worker_sta(struct access_path *p, const struct acc_worker_resp *r) __attribute__((noinline));
static void apply_worker_sta(struct access_path *p, const struct acc_worker_resp *r)
{
    p->iface_verified=r->iface_verified ? 1 : 0;
    if(r->state==ACC_OK || r->state==ACC_ROAM) {
        p->unit=(int)r->unit;
        p->bss=r->bss;
        p->aid=r->aid;
        p->age=r->age;
        p->ps=r->ps;
        p->apsd=r->apsd;
        if(r->rssi) p->rssi=r->rssi;
        p->samples++;
        p->ps_samples+=(unsigned)(r->ps!=0);
        if(r->state==ACC_ROAM) {
            p->roam_count++;
            merge_worker_ap(p,r);
        }
    } else {
        p->err_ioctl++;
    }
    if(r->kind==ACC_REQ_FINAL)
        merge_worker_ap(p,r);
}

static int dispatch_access_req(struct access_worker *w, struct pollfd *wf,
                               uint8_t kind, uint32_t seq) __attribute__((noinline));
static int dispatch_access_req(struct access_worker *w, struct pollfd *wf,
                               uint8_t kind, uint32_t seq)
{
    if(!w->active || w->busy || w->req_fd<0) return 0;
    memset(&probe_req_buf,0,sizeof(probe_req_buf));
    probe_req_buf.seq=seq;
    probe_req_buf.kind=kind;
    probe_req_buf.unit=(uint8_t)(client.unit>=0 && client.unit<3 ? client.unit : 0);
    probe_req_buf.bss=(uint8_t)(client.bss<=15 ? client.bss : 0);
    probe_req_buf.iface_verified=(uint8_t)(client.iface_verified ? 1 : 0);
    for(unsigned k=0;k<6;k++)
        probe_req_buf.expected_mac[k]=(unsigned char)strtoul(client.ea+3*k,NULL,16);
    probe_req_buf.aid=client.aid;
    probe_req_buf.age=client.age;
    ssize_t n=write(w->req_fd,&probe_req_buf,sizeof(probe_req_buf));
    if(n==(ssize_t)sizeof(probe_req_buf)) {
        w->busy=1;
        w->pending_kind=kind;
        w->pending_seq=seq;
        w->req_sent_us=microseconds();
        return 1;
    }
    if(n<0 && (errno==EAGAIN || errno==EWOULDBLOCK || errno==EINTR))
        return 0;
    stop_access_worker(w,wf);
    return 0;
}

static void drain_access_worker(struct access_worker *w, struct pollfd *wf) __attribute__((noinline));
static void drain_access_worker(struct access_worker *w, struct pollfd *wf)
{
    if(!w->active || w->resp_fd<0) return;
    if(access_is_frozen(&client)) {
        for(unsigned r=0;r<8;r++) {
            ssize_t n=read(w->resp_fd,&probe_resp_buf,sizeof(probe_resp_buf));
            if(n<=0) break;
        }
        stop_access_worker(w,wf);
        return;
    }
    for(unsigned r=0;r<8;r++) {
        ssize_t n=read(w->resp_fd,&probe_resp_buf,sizeof(probe_resp_buf));
        if(n<0) {
            if(errno==EINTR) continue;
            if(errno==EAGAIN || errno==EWOULDBLOCK) break;
            stop_access_worker(w,wf);
            return;
        }
        if(n!=(ssize_t)sizeof(probe_resp_buf)) {
            stop_access_worker(w,wf);
            return;
        }
        w->busy=0;
        if(probe_resp_buf.dur_us>client.ioctl_max_us)
            client.ioctl_max_us=probe_resp_buf.dur_us;
        if(probe_resp_buf.kind==ACC_REQ_PRE) {
            if(probe_resp_buf.seq==client.slot && probe_resp_buf.seq<COUNT) {
                w->pre_resp=probe_resp_buf;
                w->pre_seq=probe_resp_buf.seq;
                w->pre_sent_us=w->req_sent_us;
                w->pre_recv_us=microseconds();
                w->pre_valid=1;
            } else {
                /* Stale slow PRE for an already-sent/skipped slot: sync state only. */
                apply_worker_sta(&client,&probe_resp_buf);
            }
        } else if(probe_resp_buf.kind==ACC_REQ_POST) {
            client.iface_verified=probe_resp_buf.iface_verified ? 1 : 0;
            if(w->post_waiting && probe_resp_buf.seq==w->post_seq && probe_resp_buf.seq<COUNT) {
                int64_t now=microseconds();
                unsigned slot=probe_resp_buf.seq;
                if(probe_resp_buf.ps_ok && probe_resp_buf.dur_us<=25000U &&
                   now>=w->post_sent_us && now-w->post_sent_us<=25000LL) {
                    if(probe_resp_buf.ps!=w->post_pre_ps) {
                        client.before[slot]=3;
                        client.ps_transitions++;
                    } else {
                        client.before[slot]=(unsigned char)(w->post_pre_ps+1);
                    }
                }
                w->post_waiting=0;
            }
        } else if(probe_resp_buf.kind==ACC_REQ_FINAL) {
            apply_worker_sta(&client,&probe_resp_buf);
            w->final_done=1;
        }
    }
}

static int parent_arp_check(const char *ip, int *arp_ok) __attribute__((noinline));
static int parent_arp_check(const char *ip, int *arp_ok)
{
    char ea[18];
    *arp_ok=0;
    if(!client.samples || !probe_ip_on_lan(ip)) {
        client.err_arp++;
        return 0;
    }
    int rc=probe_parse_arp(ip,ea);
    if(rc<0) {
        client.err_arp++;
        return -1; /* hijack/conflict */
    }
    if(rc==0) {
        client.err_arp++;
        return 0; /* transient */
    }
    if(strcmp(client.ea,ea)!=0)
        return -1; /* hijack */
    *arp_ok=1;
    return 1;
}

static void step_access_sync_slot(struct access_run *run, struct pollfd *f, struct pollfd *wf,
                                  const char *ip, unsigned i, int64_t now, int64_t due) __attribute__((noinline));
static void step_access_sync_slot(struct access_run *run, struct pollfd *f, struct pollfd *wf,
                                  const char *ip, unsigned i, int64_t now, int64_t due)
{
    struct sample *s=&client.echo;
    if(i>=COUNT) return;
    enum access_state st=probe_access_check(ip,&client);
    int64_t us=microseconds();
    if(st==ACC_HIJACK){
        finish_access(f,wf,"changed");
        return;
    }
    if(us<now || us-due>500000LL){
        if(us>=due){
            unsigned late_us=probe_clamp_u32(us-due);
            if(late_us>client.max_late_us) client.max_late_us=late_us;
        }
        probe_skipped_slot[i]=1;
        run->sent_us[i]=0;
        client.before[i]=0;
        client.err_late++;
        client.skipped++;
        client.slot=i+1;
        s->sent=client.slot;
        if(st==ACC_ROAM) read_ap(&client);
        return;
    }
    struct access_echo e=make_echo(i,us);
    ssize_t wr=send(f->fd,&e,sizeof(e),0);
    if(wr<0 && errno==EINTR)
        wr=send(f->fd,&e,sizeof(e),0);
    if(wr!=(ssize_t)sizeof(e)){
        int se=wr<0?errno:EAGAIN;
        if(se==EBADF || se==ENOTSOCK || se==EINVAL){
            client.err_no=se;
            finish_access(f,wf,"error");
            return;
        }
        probe_skipped_slot[i]=1;
        run->sent_us[i]=0;
        client.before[i]=0;
        client.err_send++;
        client.skipped++;
        client.slot=i+1;
        s->sent=client.slot;
        if(st==ACC_ROAM) read_ap(&client);
        return;
    }
    if(us>=now){
        unsigned gap=probe_clamp_u32(us-now);
        if((int)gap>client.max_us) client.max_us=(int)gap;
    }
    run->sent_us[i]=us;
    client.tx_sent++;
    client.slot=i+1;
    s->sent=client.slot;
    if(st==ACC_ROAM){
        client.before[i]=0;
        read_ap(&client);
        return;
    }
    if(st==ACC_OK && us>=now && us-now<=25000){
        int ps_after=read_access_ps(&client);
        int64_t after=microseconds();
        unsigned pdur=probe_clamp_u32(after-us);
        if(pdur>client.ioctl_max_us) client.ioctl_max_us=pdur;
        if(ps_after>=0 && ps_after!=client.ps && after>=us && after-us<=25000){
            client.before[i]=3;
            client.ps_transitions++;
        } else if(ps_after>=0 && after>=us && after-us<=25000) {
            client.before[i]=(unsigned char)(client.ps+1);
        } else {
            client.before[i]=0;
        }
    } else {
        client.before[i]=0;
    }
}

/* Absolute deadlines bound drift. Non-blocking async STA worker ensures slow
 * dhd_wl_ioctl sleeps never stall ICMP tx/rx. Unknown/slow PS leaves before[i]
 * unset (null) so ps_on/ps_off cohorts remain 100% pure. */
static void step_access(struct access_run *run, struct pollfd *f,
                        struct pollfd *wf, const char *ip) __attribute__((noinline));
static void step_access(struct access_run *run, struct pollfd *f,
                        struct pollfd *wf, const char *ip)
{
    struct sample *s=&client.echo;
    if(f->revents&POLLNVAL){
        client.err_no=EBADF;
        finish_access(f,wf,"error");
        return;
    }
    if(f->revents&(POLLERR|POLLHUP)){
        int soerr=access_drain_soerr(f->fd);
        if(soerr==EBADF || soerr==ENOTSOCK){
            client.err_no=soerr;
            finish_access(f,wf,"error");
            return;
        }
        client.err_poll++;
    }
    if(f->revents&POLLIN){
        unsigned char packet[128];
        for(unsigned r=0;r<16;r++){
            ssize_t n=recv(f->fd,packet,sizeof(packet),0);
            if(n<0){
                if(errno==EINTR) continue;
                if(errno==EAGAIN || errno==EWOULDBLOCK) break;
                if(errno==EBADF || errno==ENOTSOCK){
                    client.err_no=errno;
                    finish_access(f,wf,"error");
                    return;
                }
                client.err_recv++;
                break;
            }
            if(n==0) break;
            accept_echo(run,s,packet,(int)n,microseconds());
        }
    }
    drain_access_worker(&acc_worker,wf);
    int64_t now=microseconds();
    if(now<0){
        client.err_no=errno?errno:EIO;
        finish_access(f,wf,"error");
        return;
    }
    unsigned i=client.slot;
    if(i>=COUNT){
        int64_t due=access_due(run,COUNT);
        if(acc_worker.active){
            if(acc_worker.post_waiting){
                if(now>=acc_worker.post_sent_us && now-acc_worker.post_sent_us<25000LL)
                    return;
                acc_worker.post_waiting=0;
            }
            if(acc_worker.final_sent){
                if(!acc_worker.final_done && now>=acc_worker.final_sent_us &&
                   now-acc_worker.final_sent_us<250000LL)
                    return;
                if(!acc_worker.final_done && acc_worker.busy){
                    unsigned el=probe_clamp_u32(now-acc_worker.req_sent_us);
                    if(el>client.ioctl_max_us) client.ioctl_max_us=el;
                }
                int arp_ok=0;
                if(parent_arp_check(ip,&arp_ok)<0) finish_access(f,wf,"changed");
                else finish_access(f,wf,client.tx_sent==0?"error":"done");
                return;
            }
            if((client.tx_sent>0 && s->n>=client.tx_sent) || now>=due){
                if(!acc_worker.busy && dispatch_access_req(&acc_worker,wf,ACC_REQ_FINAL,COUNT)){
                    acc_worker.final_sent=1;
                    acc_worker.final_done=0;
                    acc_worker.final_sent_us=now;
                    return;
                }
                if(acc_worker.busy){
                    unsigned el=probe_clamp_u32(now-acc_worker.req_sent_us);
                    if(el>client.ioctl_max_us) client.ioctl_max_us=el;
                }
                int arp_ok=0;
                if(parent_arp_check(ip,&arp_ok)<0) finish_access(f,wf,"changed");
                else finish_access(f,wf,client.tx_sent==0?"error":"done");
            }
            return;
        }
        if((client.tx_sent>0 && s->n>=client.tx_sent) || now>=due){
            enum access_state st=probe_access_check(ip,&client);
            if(st==ACC_HIJACK) finish_access(f,wf,"changed");
            else if(client.tx_sent==0){ read_ap(&client); finish_access(f,wf,"error"); }
            else { read_ap(&client); finish_access(f,wf,"done"); }
        }
        return;
    }
    int64_t due=access_due(run,i);
    if(now<due){
        if(acc_worker.active && !acc_worker.busy &&
           !(acc_worker.pre_valid && acc_worker.pre_seq==i) &&
           due-now<=PROBE_PRE_LEAD_US)
            dispatch_access_req(&acc_worker,wf,ACC_REQ_PRE,i);
        return;
    }
    while(i<COUNT && now-due>1000000LL){
        unsigned late_us=probe_clamp_u32(now-due);
        if(late_us>client.max_late_us) client.max_late_us=late_us;
        probe_skipped_slot[i]=1;
        run->sent_us[i]=0;
        client.before[i]=0;
        client.err_late++;
        client.skipped++;
        i++;
        client.slot=i;
        s->sent=i;
        if(acc_worker.pre_valid && acc_worker.pre_seq<i) acc_worker.pre_valid=0;
        if(i>=COUNT) return;
        due=access_due(run,i);
    }
    if(now<due){
        if(acc_worker.active && !acc_worker.busy &&
           !(acc_worker.pre_valid && acc_worker.pre_seq==i) &&
           due-now<=PROBE_PRE_LEAD_US)
            dispatch_access_req(&acc_worker,wf,ACC_REQ_PRE,i);
        return;
    }
    if(now-due>500000LL){
        unsigned late_us=probe_clamp_u32(now-due);
        if(late_us>client.max_late_us) client.max_late_us=late_us;
        probe_skipped_slot[i]=1;
        run->sent_us[i]=0;
        client.before[i]=0;
        client.err_late++;
        client.skipped++;
        client.slot=i+1;
        s->sent=client.slot;
        if(acc_worker.pre_valid && acc_worker.pre_seq<=i) acc_worker.pre_valid=0;
        return;
    }
    if(!acc_worker.active){
        step_access_sync_slot(run,f,wf,ip,i,now,due);
        return;
    }
    {
        if(acc_worker.busy){
            unsigned el=probe_clamp_u32(now-acc_worker.req_sent_us);
            if(el>client.ioctl_max_us) client.ioctl_max_us=el;
        }
        int arp_ok=0;
        if(parent_arp_check(ip,&arp_ok)<0){
            finish_access(f,wf,"changed");
            return;
        }
        drain_access_worker(&acc_worker,wf);
        int had_pre=(acc_worker.pre_valid && acc_worker.pre_seq==i);
        int64_t pre_sent_us=0;
        if(had_pre){
            probe_pre_copy=acc_worker.pre_resp;
            pre_sent_us=acc_worker.pre_sent_us;
            acc_worker.pre_valid=0;
            apply_worker_sta(&client,&probe_pre_copy);
        }
        int64_t us=microseconds();
        struct access_echo e=make_echo(i,us);
        ssize_t wr=send(f->fd,&e,sizeof(e),0);
        if(wr<0 && errno==EINTR)
            wr=send(f->fd,&e,sizeof(e),0);
        if(wr!=(ssize_t)sizeof(e)){
            int se=wr<0?errno:EAGAIN;
            if(se==EBADF || se==ENOTSOCK || se==EINVAL){
                client.err_no=se;
                finish_access(f,wf,"error");
                return;
            }
            probe_skipped_slot[i]=1;
            run->sent_us[i]=0;
            client.before[i]=0;
            client.err_send++;
            client.skipped++;
            client.slot=i+1;
            s->sent=client.slot;
            return;
        }
        int64_t send_done_us=microseconds();
        if(send_done_us<us) send_done_us=us;
        run->sent_us[i]=us;
        client.tx_sent++;
        client.slot=i+1;
        s->sent=client.slot;
        client.before[i]=0;
        if(had_pre && (probe_pre_copy.state==ACC_OK || probe_pre_copy.state==ACC_ROAM)){
            int64_t sample_to_send_us=send_done_us-pre_sent_us;
            unsigned gap=probe_clamp_u32(sample_to_send_us);
            if((int)gap>client.max_us)
                client.max_us=(int)gap;
            if(arp_ok && probe_pre_copy.state==ACC_OK &&
               probe_pre_copy.dur_us<=25000U &&
               sample_to_send_us>=0 && sample_to_send_us<=25000LL){
                if(!acc_worker.busy && dispatch_access_req(&acc_worker,wf,ACC_REQ_POST,i)){
                    acc_worker.post_waiting=1;
                    acc_worker.post_seq=i;
                    acc_worker.post_pre_ps=probe_pre_copy.ps;
                    acc_worker.post_sent_us=send_done_us;
                }
            }
        }
    }
}
int main(int argc,char **argv)
{
    struct in_addr a;
    char mac[18];
    struct pollfd f[3]={{-1,0,0},{-1,0,0},{-1,0,0}};
    struct totals start;
    long last;
    memset(&client,0,sizeof(client));
    memset(&probe_stream,0,sizeof(probe_stream));
    memset(&probe_node,0,sizeof(probe_node));
    memset(&probe_run,0,sizeof(probe_run));
    memset(&acc_worker,0,sizeof(acc_worker));
    acc_worker.pid=-1; acc_worker.req_fd=-1; acc_worker.resp_fd=-1;
    memset(probe_skipped_slot,0,sizeof(probe_skipped_slot));
    probe_band_has_start=0;
    probe_band_has_end=0;
    if((argc!=3 && argc!=4) || !bt10_probe_mac(argv[1],mac) || inet_pton(AF_INET,argv[2],&a)!=1 ||
       !bt10_private_ip(ntohl(a.s_addr))) return 2;
    umask(077);
    int lock=open(BT10_PROBE_LOCK,O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW,0600);
    if(lock<0 || flock(lock,LOCK_EX|LOCK_NB)) {
        if(lock>=0) close(lock);
        return 3;
    }
    signal(SIGCHLD,SIG_DFL);
    signal(SIGPIPE,SIG_IGN);
    if(argc==4 && (strcmp(argv[2],argv[3])==0 || !read_access(argv[3],&client,1)))
        client.reason="unverified";
    if(client.samples){
        read_ap(&client);
        f[1].fd=open_access(&probe_run,argv[3]);
        f[1].events=POLLIN;
        client.reason=f[1].fd<0?"error":"running";
    }
    probe_band_has_start=run_band_scan_bounded(&probe_band_start,1500000LL,lock,f[1].fd);
    if(f[1].fd>=0)
        start_access_worker(&acc_worker,&f[2],lock,-1,f[1].fd);
    start=read_totals();
    started=last=seconds_now();
    if(!launch_ping(&probe_stream,&f[0],argv[2],&probe_node)) {
        stop_access_worker(&acc_worker,&f[2]);
        if(f[1].fd>=0) close(f[1].fd);
        close(lock);
        return 4;
    }
    probe_run.origin=microseconds()+(acc_worker.active?PROBE_PRE_LEAD_US:0LL);
    if(f[1].fd>=0) step_access(&probe_run,&f[1],&f[2],argv[3]);
    publish(mac,&probe_node,1,start);
    /* Each path has its own sequence space. A missing or roaming client
     * must never cancel the node test. Align by sequence only approximately. */
    while((f[0].fd>=0 || f[1].fd>=0) && seconds_now()-started<130) {
        int timeout=1000;
        if(f[1].fd>=0){
            int64_t now_us=microseconds();
            int64_t next_ev=access_due(&probe_run,client.slot);
            if(client.slot<COUNT && acc_worker.active && !acc_worker.busy &&
               !(acc_worker.pre_valid && acc_worker.pre_seq==client.slot)){
                int64_t pre_due=next_ev-PROBE_PRE_LEAD_US;
                if(pre_due<next_ev) next_ev=pre_due;
            } else if(client.slot>=COUNT && acc_worker.active){
                if(acc_worker.post_waiting){
                    int64_t post_dl=acc_worker.post_sent_us+25000LL;
                    if(now_us<acc_worker.post_sent_us || post_dl<=now_us)
                        acc_worker.post_waiting=0;
                    else
                        next_ev=post_dl;
                }
                if(!acc_worker.post_waiting && acc_worker.final_sent && !acc_worker.final_done){
                    next_ev=acc_worker.final_sent_us+250000LL;
                }
            }
            int64_t left=next_ev-now_us;
            if(left<1000000) timeout=left<=0?0:(int)((left+999)/1000);
        }
        int r=poll(f,3,timeout);
        if(r<0 && errno==EINTR) continue;
        if(r<0) break;
        if(f[1].fd<0 && f[2].fd>=0)
            stop_access_worker(&acc_worker,&f[2]);
        else if(f[1].fd>=0 && !access_is_frozen(&client) && f[2].fd>=0 && f[2].revents)
            drain_access_worker(&acc_worker,&f[2]);
        if(f[1].fd>=0) step_access(&probe_run,&f[1],&f[2],argv[3]);
        if(f[0].fd>=0 && f[0].revents) collect(&probe_stream,&f[0]);
        long now=seconds_now();
        if(now-last>=2) {
            publish(mac,&probe_node,1,start);
            last=now;
        }
    }
    stop_ping(&probe_stream,&f[0],1);
    if(f[1].fd>=0) {
        if(acc_worker.active){
            if(!access_is_frozen(&client))
                drain_access_worker(&acc_worker,&f[2]);
            if(acc_worker.busy){
                unsigned el=probe_clamp_u32(microseconds()-acc_worker.req_sent_us);
                if(el>client.ioctl_max_us) client.ioctl_max_us=el;
            }
            int arp_ok=0;
            if(client.slot>=COUNT){
                if(parent_arp_check(argv[3],&arp_ok)<0) finish_access(&f[1],&f[2],"changed");
                else finish_access(&f[1],&f[2],client.tx_sent==0?"error":"done");
            } else {
                finish_access(&f[1],&f[2],"error");
            }
        } else if(client.slot>=COUNT) {
            enum access_state st=probe_access_check(argv[3],&client);
            if(st==ACC_HIJACK) finish_access(&f[1],&f[2],"changed");
            else if(client.tx_sent==0) { read_ap(&client); finish_access(&f[1],&f[2],"error"); }
            else { read_ap(&client); finish_access(&f[1],&f[2],"done"); }
        } else {
            finish_access(&f[1],&f[2],"error");
        }
    }
    stop_access_worker(&acc_worker,&f[2]);
    probe_band_has_end=run_band_scan_bounded(&probe_band_end,1500000LL,lock,-1);
    publish(mac,&probe_node,0,start);
    close(lock);
    return !probe_node.done || probe_node.n!=probe_node.reported;
}
#endif
