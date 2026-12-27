/* On-demand AiMesh echo sampler. Only httpd chooses a peer from the CAP table.
 * No shell, DNS, persistent state or transmit-side configuration changes. */
#define _GNU_SOURCE
#include <sys/types.h>
#include <sys/file.h>
#include <sys/stat.h>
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
    int err_no;
    unsigned char before[COUNT]; /* 0 missing, 1 awake, 2 PS, 3 ps_transition */
    unsigned samples, ps_samples, ps_transitions, aid, age, bss;
    unsigned slot, tx_sent, skipped;
    unsigned err_late, err_send, err_recv, err_poll, err_ioctl, err_arp, roam_count;
    unsigned max_late_us;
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

static int probe_band_iface_ready(const char *ifname, int unit, int sub) __attribute__((noinline));

static int probe_query_sta(unsigned u, unsigned b, const unsigned char expected[6],
                           struct sta_snapshot *out) __attribute__((noinline));
static int probe_query_sta(unsigned u, unsigned b, const unsigned char expected[6],
                           struct sta_snapshot *out)
{
    char iface[24];
    unsigned required=WL_STA_ASSOC|WL_STA_AUTHO;
    if(u>=3 || b>15) return 0;
    if(b) snprintf(iface,sizeof(iface),"wl%u.%u",u,b);
    else snprintf(iface,sizeof(iface),"wl%u",u);
    if(!probe_band_iface_ready(iface,(int)u,(int)b)) return 0;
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
    p->rssi=matched.signal;
    p->samples++; p->ps_samples+=(unsigned)matched.power;
    return 1;
}

/* Four-state transient-resilient runtime access verifier (6G/5G/2.4G).
 * Distinguishes ACC_OK, ACC_ROAM (band/BSS/AID roam), ACC_TRANSIENT
 * (ARP refresh / ioctl error / reassociation gap) and ACC_HIJACK (IP bound
 * to a different valid unicast MAC or conflicting valid MACs on br0).
 * Checks current (unit, bss) first and scans other AP VIFs only on miss. */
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

    if(p->unit>=0 && p->unit<3 && p->bss<=15) {
        if(probe_query_sta((unsigned)p->unit,p->bss,probe_expected_mac,&cur_snap)) {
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

    if(other_matched>0) {
        p->unit=(int)other_u; p->bss=other_b;
        p->aid=best_other.aid; p->age=best_other.age;
        p->ps=best_other.power; p->apsd=best_other.delivery;
        if(best_other.signal) p->rssi=best_other.signal;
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

/* Four-layer AP readiness gate aligned with bt10_diag_clients.h:
 * (1) NVRAM radio/BSS/mode + RE STA primary exclusion + br0 membership (0 ioctl),
 * (2) sysfs IFF_UP, (3) SIOCETHTOOL wl/dhd driver check,
 * (4) WLC_GET_UP == 1, "ap" == 1, and per-VIF "bss" (idx = -1) == 1. */
static int probe_band_iface_ready(const char *ifname, int unit, int sub)
{
    char dev[24], key[40], path[128];
    const char *v, *mode, *re;
    int up=0, ap=-1;

    if(!ifname || !*ifname || strlen(ifname)>=sizeof(dev) ||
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
        if(!bt10_wl_drvinfo_ok(ifname)) return 0;
    }
#endif
    strcpy(dev,ifname);
    if(wl_ioctl(dev,WLC_GET_UP,&up,sizeof(up)) || up!=1) return 0;
    if(wl_iovar_getint(dev,"ap",&ap) || ap!=1) return 0;
#if !defined(BT10_PROBE_TEST) && !defined(BT10_WL_TEST_STUBS)
    {
        int32_t idx=-1, bss_up=0;
        unsigned char bss_buf[16];
        memset(bss_buf,0,sizeof(bss_buf));
        if(wl_iovar_getbuf(dev,"bss",&idx,(int)sizeof(idx),bss_buf,(int)sizeof(bss_buf))!=0)
            return 0;
        memcpy(&bss_up,bss_buf,sizeof(bss_up));
        if(bss_up!=1) return 0;
    }
#endif
    return 1;
}

static int probe_band_scan(struct probe_band_snap *snap) __attribute__((noinline));
static int probe_band_scan(struct probe_band_snap *snap)
{
    _Static_assert(sizeof(probe_assoc_buf.data)>=3076,"assoclist min size");
    memset(snap,0,sizeof(*snap));
    for(unsigned u=0;u<3;u++) {
        char cca_dev[24];
        cca_dev[0]=0;
        for(unsigned b=0;b<=15;b++) {
            char iface[24];
            if(b) snprintf(iface,sizeof(iface),"wl%u.%u",u,b);
            else snprintf(iface,sizeof(iface),"wl%u",u);
            if(!probe_band_iface_ready(iface,(int)u,(int)b)) continue;
            if(!cca_dev[0]) strcpy(cca_dev,iface);
            memset(&probe_assoc_buf,0,sizeof(probe_assoc_buf));
            probe_assoc_buf.data.count=PROBE_ASSOC_CAP;
            if(wl_ioctl(iface,WLC_GET_ASSOCLIST,&probe_assoc_buf.data,(int)sizeof(probe_assoc_buf.data)))
                continue;
            unsigned count=probe_assoc_buf.data.count & MACLIST_T_COUNT_MASK;
            if(count>PROBE_ASSOC_CAP) count=PROBE_ASSOC_CAP;
            for(unsigned k=0;k<count;k++) {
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
        if(cca_dev[0]) {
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
            "\"err_ioctl\":%u,\"err_arp\":%u,\"roam_count\":%u,",
            s->n,
            p->err_late,p->err_send,p->err_recv,p->err_poll,
            p->err_ioctl,p->err_arp,p->roam_count);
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

static int64_t microseconds(void)
{
    struct timespec t;
    if(clock_gettime(CLOCK_MONOTONIC,&t)) return -1;
    return (int64_t)t.tv_sec*1000000+t.tv_nsec/1000;
}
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
    if(!us || when<us || when-us>2000000 ||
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
static void finish_access(struct pollfd *f,const char *reason)
{
    if(f->fd>=0) close(f->fd);
    f->fd=-1;
    client.reason=reason;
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
/* Absolute deadlines bound drift. Late workers skip missed slots rather than
 * sending catch-up bursts or aborting the 120s run. A slow station query or
 * transient error leaves before[i] unset (null) so PS cohorts remain pure. */
static void step_access(struct access_run *run,struct pollfd *f,const char *ip) __attribute__((noinline));
static void step_access(struct access_run *run,struct pollfd *f,const char *ip)
{
    struct sample *s=&client.echo;
    if(f->revents&POLLNVAL){
        client.err_no=EBADF;
        finish_access(f,"error");
        return;
    }
    if(f->revents&(POLLERR|POLLHUP)){
        int soerr=access_drain_soerr(f->fd);
        if(soerr==EBADF || soerr==ENOTSOCK){
            client.err_no=soerr;
            finish_access(f,"error");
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
                    finish_access(f,"error");
                    return;
                }
                client.err_recv++;
                break;
            }
            if(n==0) break;
            accept_echo(run,s,packet,(int)n,microseconds());
        }
    }
    int64_t now=microseconds();
    if(now<0){
        client.err_no=errno?errno:EIO;
        finish_access(f,"error");
        return;
    }
    unsigned i=client.slot;
    if(i>=COUNT){
        int64_t due=access_due(run,COUNT);
        if((client.tx_sent>0 && s->n>=client.tx_sent) || now>=due){
            enum access_state st=probe_access_check(ip,&client);
            if(st==ACC_HIJACK) finish_access(f,"changed");
            else if(client.tx_sent==0){ read_ap(&client); finish_access(f,"error"); }
            else { read_ap(&client); finish_access(f,"done"); }
        }
        return;
    }
    int64_t due=access_due(run,i);
    if(now<due) return;
    while(i<COUNT && now-due>1000000LL){
        int64_t delta=now-due;
        unsigned late_us=(unsigned)(delta>0x7fffffffLL?0x7fffffffU:(unsigned)delta);
        if(late_us>client.max_late_us) client.max_late_us=late_us;
        probe_skipped_slot[i]=1;
        run->sent_us[i]=0;
        client.before[i]=0;
        client.err_late++;
        client.skipped++;
        i++;
        client.slot=i;
        s->sent=i;
        if(i>=COUNT) return;
        due=access_due(run,i);
    }
    if(now<due) return;
    if(now-due>500000LL){
        int64_t delta=now-due;
        unsigned late_us=(unsigned)(delta>0x7fffffffLL?0x7fffffffU:(unsigned)delta);
        if(late_us>client.max_late_us) client.max_late_us=late_us;
        probe_skipped_slot[i]=1;
        run->sent_us[i]=0;
        client.before[i]=0;
        client.err_late++;
        client.skipped++;
        client.slot=i+1;
        s->sent=client.slot;
        return;
    }
    enum access_state st=probe_access_check(ip,&client);
    int64_t us=microseconds();
    if(st==ACC_HIJACK){
        finish_access(f,"changed");
        return;
    }
    if(us<now || us-due>500000LL){
        if(us>=due){
            int64_t delta=us-due;
            unsigned late_us=(unsigned)(delta>0x7fffffffLL?0x7fffffffU:(unsigned)delta);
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
            finish_access(f,"error");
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
        int64_t gap64=us-now;
        int gap=(int)(gap64>0x7fffffffLL?0x7fffffff:gap64);
        if(gap>client.max_us) client.max_us=gap;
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
        if(ps_after>=0 && ps_after!=client.ps && after>=us && after-us<=25000){
            client.before[i]=3;
            client.ps_transitions++;
        } else {
            client.before[i]=(unsigned char)(client.ps+1);
        }
    } else {
        client.before[i]=0;
    }
}
int main(int argc,char **argv)
{
    struct in_addr a;
    char mac[18];
    struct pollfd f[2]={{-1,0,0},{-1,0,0}};
    struct totals start;
    long last;
    memset(&client,0,sizeof(client));
    memset(&probe_stream,0,sizeof(probe_stream));
    memset(&probe_node,0,sizeof(probe_node));
    memset(&probe_run,0,sizeof(probe_run));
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
    if(argc==4 && (strcmp(argv[2],argv[3])==0 || !read_access(argv[3],&client,1)))
        client.reason="unverified";
    if(client.samples){
        read_ap(&client);
        f[1].fd=open_access(&probe_run,argv[3]);
        f[1].events=POLLIN;
        client.reason=f[1].fd<0?"error":"running";
    }
    probe_band_has_start=probe_band_scan(&probe_band_start);
    start=read_totals();
    started=last=seconds_now();
    if(!launch_ping(&probe_stream,&f[0],argv[2],&probe_node)) {
        if(f[1].fd>=0) close(f[1].fd);
        close(lock);
        return 4;
    }
    probe_run.origin=microseconds();
    if(f[1].fd>=0) step_access(&probe_run,&f[1],argv[3]);
    publish(mac,&probe_node,1,start);
    /* Each path has its own sequence space. A missing or roaming client
     * must never cancel the node test. Align by sequence only approximately. */
    while((f[0].fd>=0 || f[1].fd>=0) && seconds_now()-started<130) {
        int timeout=1000;
        if(f[1].fd>=0){
            int64_t left=access_due(&probe_run,client.slot)-microseconds();
            if(left<1000000) timeout=left<=0?0:(int)((left+999)/1000);
        }
        int r=poll(f,2,timeout);
        if(r<0 && errno==EINTR) continue;
        if(r<0) break;
        if(f[1].fd>=0) step_access(&probe_run,&f[1],argv[3]);
        if(f[0].fd>=0 && f[0].revents) collect(&probe_stream,&f[0]);
        long now=seconds_now();
        if(now-last>=2) {
            publish(mac,&probe_node,1,start);
            last=now;
        }
    }
    stop_ping(&probe_stream,&f[0],1);
    if(f[1].fd>=0) {
        if(client.slot>=COUNT) {
            enum access_state st=probe_access_check(argv[3],&client);
            if(st==ACC_HIJACK) finish_access(&f[1],"changed");
            else if(client.tx_sent==0) { read_ap(&client); finish_access(&f[1],"error"); }
            else { read_ap(&client); finish_access(&f[1],"done"); }
        } else {
            finish_access(&f[1],"error");
        }
    }
    probe_band_has_end=probe_band_scan(&probe_band_end);
    publish(mac,&probe_node,0,start);
    close(lock);
    return !probe_node.done || probe_node.n!=probe_node.reported;
}
#endif
