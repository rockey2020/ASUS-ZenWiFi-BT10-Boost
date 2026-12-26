/* On-demand BT10 controller report. The browser supplies only a node and an
 * opaque job ID. Resolve every radio address locally on each round. No shell,
 * station writes, scans, NVRAM changes or counter resets. */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <fcntl.h>
#include <time.h>
#include <unistd.h>
#include <signal.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/shm.h>
#include <sys/sysinfo.h>
#include <sys/utsname.h>
#include <net/if.h>
#include <linux/types.h>
#include <linux/sockios.h>
#include <linux/ethtool.h>
#include <linux/if_bridge.h>
#include <dirent.h>
#ifndef OFFSETOF
#define OFFSETOF(T,M) offsetof(T,M)
#endif
#include <wlioctl.h>
#ifndef RTCONFIG_MAX_RE
#include <rtconfig.h>
#endif
#include "../cfg_mnt/cfg_slavelist.h"
#include "../shared/bt10_diag.h"
extern char *nvram_get(const char *);
#ifndef BT10_DIAG_TEST
/* Zero-initialized 32-byte ioctl wrapper for Broadcom wl.ko / dhd.ko.
 * libshared.so:wl_ioctl() leaves 3 bytes of stack padding after wl_ioctl_t.set
 * and omits the trailing dhd_ioctl_t.driver word read via 32-bit ldr in
 * dhd_ioctl_entry(). libshared.so:wl_iovar_get() also leaves its 256B smbuf
 * uninitialized. Keep all bt10-diag ioctls local, read-only and zeroed. */
struct bt10_wl_ioc_req {
    wl_ioctl_t ioc;
    uint32_t driver_pad[2];
};
_Static_assert(offsetof(struct bt10_wl_ioc_req, ioc) == 0, "wl_ioctl_t offset");
_Static_assert(sizeof(struct bt10_wl_ioc_req) >= 32, "32B zero-padded ioctl descriptor");

static int bt10_wl_drvinfo_ok(const char *name) __attribute__((noinline));
static int bt10_wl_drvinfo_ok(const char *name)
{
    if (!name || !*name || strlen(name) >= IFNAMSIZ)
        return 0;
    int s = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0);
    if (s < 0)
        return 0;
    struct ifreq ifr;
    struct ethtool_drvinfo info;
    memset(&ifr, 0, sizeof(ifr));
    memset(&info, 0, sizeof(info));
    info.cmd = ETHTOOL_GDRVINFO;
    memcpy(ifr.ifr_name, name, strlen(name) + 1);
    ifr.ifr_data = (caddr_t)&info;
    int rc = ioctl(s, SIOCETHTOOL, &ifr);
    close(s);
    if (rc < 0)
        return 0;
    info.driver[sizeof(info.driver) - 1] = 0;
    return !strncmp(info.driver, "wl", 2) || !strncmp(info.driver, "dhd", 3);
}

static int bt10_wl_ioctl(const char *name, int cmd, void *buf, int len) __attribute__((noinline));
static int bt10_wl_ioctl(const char *name, int cmd, void *buf, int len)
{
    if (!name || !*name || strlen(name) >= IFNAMSIZ || len < 0 || (!buf && len > 0)) {
        errno = EINVAL;
        return -EINVAL;
    }
    int s = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0);
    if (s < 0)
        return errno ? -errno : -1;
    struct ifreq ifr;
    struct bt10_wl_ioc_req req;
    memset(&ifr, 0, sizeof(ifr));
    memset(&req, 0, sizeof(req));
    req.ioc.cmd = (uint)cmd;
    req.ioc.buf = buf;
    req.ioc.len = (uint)len;
    req.ioc.set = 0;
    memcpy(ifr.ifr_name, name, strlen(name) + 1);
    ifr.ifr_data = (caddr_t)&req;
    int ret = ioctl(s, SIOCDEVPRIVATE, &ifr);
    int saved_errno = ret < 0 ? errno : 0;
    close(s);
    if (ret < 0) {
        errno = saved_errno;
        return saved_errno ? -saved_errno : -1;
    }
    return 0;
}

static int bt10_wl_iovar_getbuf(const char *ifname, const char *iovar,
                                const void *param, int paramlen,
                                void *bufptr, int buflen)
{
    if (!ifname || !iovar || !bufptr || paramlen < 0 || buflen <= 0) {
        errno = EINVAL;
        return -EINVAL;
    }
    size_t namelen = strlen(iovar) + 1;
    if (namelen > (size_t)buflen || (size_t)paramlen > (size_t)buflen - namelen) {
        errno = EINVAL;
        return -EINVAL;
    }
    size_t iolen = namelen + (size_t)paramlen;
    if (paramlen > 0) {
        if (!param) {
            errno = EINVAL;
            return -EINVAL;
        }
        memmove((char *)bufptr + namelen, param, (size_t)paramlen);
    }
    memcpy(bufptr, iovar, namelen);
    if ((size_t)buflen > iolen)
        memset((char *)bufptr + iolen, 0, (size_t)buflen - iolen);
    return bt10_wl_ioctl(ifname, WLC_GET_VAR, bufptr, buflen);
}

static int bt10_wl_iovar_get(const char *ifname, const char *iovar, void *bufptr, int buflen)
{
    char smbuf[WLC_IOCTL_SMLEN];
    if (!ifname || !iovar || !bufptr || buflen <= 0) {
        errno = EINVAL;
        return -EINVAL;
    }
    if ((size_t)buflen > sizeof(smbuf))
        return bt10_wl_iovar_getbuf(ifname, iovar, NULL, 0, bufptr, buflen);
    memset(smbuf, 0, sizeof(smbuf));
    int ret = bt10_wl_iovar_getbuf(ifname, iovar, NULL, 0, smbuf, (int)sizeof(smbuf));
    if (ret == 0)
        memcpy(bufptr, smbuf, (size_t)buflen);
    return ret;
}

static int bt10_wl_iovar_getint(const char *ifname, const char *iovar, int *val)
{
    if (!val) {
        errno = EINVAL;
        return -EINVAL;
    }
    return bt10_wl_iovar_get(ifname, iovar, val, (int)sizeof(*val));
}

#define BT10_WL_LOCAL_WRAPPERS 1
#define wl_ioctl bt10_wl_ioctl
#define wl_iovar_getbuf bt10_wl_iovar_getbuf
#define wl_iovar_get bt10_wl_iovar_get
#define wl_iovar_getint bt10_wl_iovar_getint
#else
extern int wl_ioctl(char *,int,void *,int);
extern int wl_iovar_getint(char *,char *,int *);
extern int wl_iovar_getbuf(char *,char *,void *,int,void *,int);
#ifndef bt10_wl_drvinfo_ok
static int bt10_wl_drvinfo_ok(const char *name) { (void)name; return 1; }
#endif
#endif
#include "bt10_diag_radio.h"
#include "bt10_diag_runtime.h"

#ifdef __arm__
typedef char diag_cfg_abi[sizeof(CM_CLIENT_TABLE)==20348 ? 1 : -1];
#endif
#define SMART_FILE "/tmp/bt10-smarthaul.json"
#define QUEUE_FILE "/var/run/bt10-backhaul-qos.status"
#define BRIDGE_DIR "/sys/class/net/br0/"
#define ROUND_SECONDS 3
#define MAC_FMT "%02X:%02X:%02X:%02X:%02X:%02X"
#define MAC_ARG(a) (a)[0],(a)[1],(a)[2],(a)[3],(a)[4],(a)[5]

static long long mono_ms(void)
{
    struct timespec ts;
    return clock_gettime(CLOCK_MONOTONIC,&ts) ? 0 : ts.tv_sec*1000LL+ts.tv_nsec/1000000;
}

static json_object *field(json_object *o,const char *key)
{
    json_object *v=NULL;
    if(o && json_object_is_type(o,json_type_object)) json_object_object_get_ex(o,key,&v);
    return v;
}
static const char *value(json_object *o,const char *key)
{
    json_object *v=field(o,key);
    return v && json_object_is_type(v,json_type_string) ? json_object_get_string(v) : "";
}

static int decode_mac(const char *s,unsigned char addr[6])
{
    char text[18];
    if(!bt10_probe_mac(s,text)) return 0;
    for(int i=0;i<6;i++) addr[i]=(unsigned char)strtoul(text+3*i,NULL,16);
    return 1;
}

/* Read only fixed, private snapshot files written by the three local workers. */
static char *read_snapshot(const char *path)
{
    struct stat st;
    int fd=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
    char *s=NULL;
    if(fd<0) return NULL;
    if(!fstat(fd,&st) && S_ISREG(st.st_mode) && !st.st_uid && !(st.st_mode&0077) &&
       st.st_size>0 && st.st_size<=65536 && (s=malloc(st.st_size+1))){
        if(read(fd,s,st.st_size)!=st.st_size || memchr(s,0,st.st_size)){free(s);s=NULL;}
        else s[st.st_size]=0;
    }
    close(fd);
    return s;
}
static json_object *read_json(const char *path)
{
    char *s=read_snapshot(path);
    json_object *o=s?json_tokener_parse(s):NULL;
    free(s);
    return o;
}

/* Snapshot only the requested entry. Respect cfg_server's POSIX lock. */
struct target {
    unsigned char sta[3][6], pap[3][6], traffic[6];
    int path, direct;
    uint32_t ip;
};
static int cfg_node(FILE *out,const char *mac,struct target *t)
{
    struct flock lock={.l_type=F_RDLCK,.l_whence=SEEK_SET};
    struct shmid_ds st;
    struct sysinfo si;
    int fd=open("/var/lock/" CFG_FILE_LOCK ".lock",O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    if(fd<0) return 0;
    int found=0,i,id;
    unsigned char key[6];
    CM_CLIENT_TABLE *c;
    if(!decode_mac(mac,key) || sysinfo(&si) || fcntl(fd,F_SETLK,&lock)) goto done;
    id=shmget(KEY_SHM_CFG,sizeof(*c),0);
    if(id<0 || shmctl(id,IPC_STAT,&st) || st.shm_segsz!=sizeof(*c)) goto done;
    c=shmat(id,NULL,SHM_RDONLY);
    if(c==(void *)-1) goto done;
    if(c->count>=2 && c->count<=CFG_CLIENT_NUM) for(i=1;i<c->count;i++){
        if(memcmp(key,c->realMacAddr[i],6) || c->reportStartTime[i]<=0 ||
           c->reportStartTime[i]>si.uptime || si.uptime-c->reportStartTime[i]>=OFFLINE_THRESHOLD) continue;
        if(found){found=0;break;}
        found=i;
    }
    if(found){
        i=found;
        memcpy(&t->ip,c->ipAddr[i],4);
        for(int j=0;j<c->count;j++)
            if(j!=i && !memcmp(c->ipAddr[i],c->ipAddr[j],4)) t->ip=0;
        t->path=c->activePath[i];
        t->direct=(c->level[i]>0 && c->level[i]-1==c->level[0]);
        memcpy(t->sta[0],c->sta6g[i],6);
        memcpy(t->sta[1],c->sta5g[i],6);
        memcpy(t->sta[2],c->sta2g[i],6);
        memcpy(t->pap[0],c->pap6g[i],6);
        memcpy(t->pap[1],c->pap5g[i],6);
        memcpy(t->pap[2],c->pap2g[i],6);
        memcpy(t->traffic,c->macAddr[i],6);
        fprintf(out,"CFG node=%s traffic=" MAC_FMT " path=%d level=%d direct=%d age_s=%ld cost=%d dwb_band=%d\n",
                mac,MAC_ARG(t->traffic),t->path,c->level[i],t->direct,
                (long)(si.uptime-c->reportStartTime[i]),c->cost[i],c->dwb_band[i]);
        const char *fw=c->fwVer[i];
        size_t len=strnlen(fw,sizeof(c->fwVer[i]));
        if(len && len<sizeof(c->fwVer[i]) && strspn(fw,"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789.-_+ ")==len)
            fprintf(out,"CFG node_fw=%s\n",fw);
        int rssi[]={c->rssi6g[i],c->rssi5g[i],c->rssi2g[i]};
        for(int u=0;u<3;u++)
            fprintf(out,"CFG unit=%d STA=" MAC_FMT " parent=" MAC_FMT " rssi=%d\n",
                    u,MAC_ARG(t->sta[u]),MAC_ARG(t->pap[u]),rssi[u]);
    }
    shmdt(c);
done:
    close(fd);
    return found!=0;
}

static int bhd_expected_running(void)
{
    const char *v=nvram_get("bt10_bh_qos");
    if(v && *v && strcmp(v,"1")) return 0;
    v=nvram_get("no_service");
    if(v && !strcmp(v,"1")) return 0;
    if(!access("/var/run/bt10-backhaul-qos.paused",F_OK) ||
       !access("/var/run/bt10-backhaul-qos.suspend",F_OK))
        return 0;
    return 1;
}

static int smarthaul_expected_running(void)
{
    const char *v=nvram_get("smarthaul_enable");
    if(v && *v && strcmp(v,"1")) return 0;
    v=nvram_get("sh_algo_type");
    if(v && !strcmp(v,"0")) return 0;
    v=nvram_get("sh_algo_stop");
    if(v && *v && strcmp(v,"0")) return 0;
    v=nvram_get("sh_algo_disable_band");
    if(v && *v && strcmp(v,"0")) return 0;
    return 1;
}

static int read_smart(FILE *out,const char *mac,unsigned char mld[6])
{
    json_object *root=read_json(SMART_FILE), *nodes=field(root,"nodes"), *node=NULL;
    int ok=0;
    long long stamp=json_object_get_int64(field(root,"uptime"));
    long long age=mono_ms()/1000-stamp;
    if(nodes && json_object_is_type(nodes,json_type_array)){
        int n=json_object_array_length(nodes);
        for(int i=0;i<n;i++){
            json_object *row=json_object_array_get_idx(nodes,i);
            if(strcasecmp(value(row,"mac"),mac)) continue;
            if(node){node=NULL;break;}
            node=row;
        }
    }
    if(node){
        fprintf(out,"SMART enabled=%d age_s=%lld selected_node=%s\n",json_object_get_int(field(root,"enabled")),
                age,json_object_to_json_string_ext(node,JSON_C_TO_STRING_PLAIN));
        if(stamp>0 && age>=0 && age<=30) ok=decode_mac(value(node,"mld"),mld);
        if(!ok) fputs("SMART anchor=unavailable_or_stale\n",out);
    } else if(!smarthaul_expected_running()){
        fputs("SMART skipped=disabled\n",out);
        ok=1;
    } else fputs("SMART selected_node=unavailable_or_ambiguous\n",out);
    if(root) json_object_put(root);
    return ok;
}

/* Retain the whole paired series, including missing replies and pre-send PS.
 * It is an earlier measurement, never a claim that a new 120s test ran. */
static void prior_probe(FILE *out,const char *mac)
{
    json_object *p=read_json(BT10_PROBE_FILE);
    long long stamp=json_object_get_int64(field(p,"uptime"));
    if(!strcasecmp(value(p,"mac"),mac) && stamp>0){
        long long age=mono_ms()/1000-stamp;
        fprintf(out,"PAIRED_TEST age_s=%lld running=%d history_unit=ms ps_history=0_awake,1_ps,null_unknown\n%s\n",
                age,json_object_get_int(field(p,"running")),
                json_object_to_json_string_ext(p,JSON_C_TO_STRING_PLAIN));
    } else fputs("PAIRED_TEST unavailable_for_selected_node\n",out);
    if(p) json_object_put(p);
}

/* The shaper uses compact management MACs for both node observers and
 * downlink groups. Do not export other nodes or claim access to RE queues. */
static int queues(FILE *out,const char *mac)
{
    char key[13], *text=read_snapshot(QUEUE_FILE), *save=NULL, *line, extra;
    int ports,found=0,n=0;
    long long stamp=0;
    for(int i=0;i<17;i++) if(mac[i]!=':') key[n++]=mac[i];
    key[n]=0;
    line=text?strtok_r(text,"\n",&save):NULL;
    if(line && sscanf(line,"uptime_ms=%lld ports=%d%c",&stamp,&ports,&extra)==2 &&
       stamp>0 && ports>=0 && ports<=24){
        fprintf(out,"BHD age_ms=%lld total_ports=%d scope=CAP\n",mono_ms()-stamp,ports);
        while((line=strtok_r(NULL,"\n",&save))){
            char *group;
            if(strlen(line)>1024 || strspn(line,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_ =.-")!=strlen(line)) continue;
            if((!strncmp(line,"node mac=",9) && !strncasecmp(line+9,key,12) && line[21]==' ') ||
               (!strncmp(line,"down dev=",9) && (group=strstr(line," group=d")) &&
                !strncasecmp(group+8,key,12) && group[20]=='-')){
                fprintf(out,"BHD %s\n",line);
                found++;
            }
        }
    }
    free(text);
    if(!found){
        if(!bhd_expected_running()){
            fputs("BHD skipped=disabled\n",out);
            return 1;
        }
        fputs("BHD no_selected_port_or_snapshot\n",out);
    }
    long long age=mono_ms()-stamp;
    return (found && age>=0 && age<=6000) || !bhd_expected_running();
}

/* Only these knobs influence the measured paths. No dump of NVRAM, logs,
 * SSIDs, ARP tables, clients, credentials or management-session headers. */
static void setting(FILE *out,const char *name)
{
    const char *v=nvram_get(name);
    if(!v || !*v) v="-";
    else if(strlen(v)>80 || v[strspn(v,"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789.-_ /,+")])
        v="invalid";
    fprintf(out," %s=%s",name,v);
}
/* Compact filtered IRQ distribution & netdev_budget snapshot to diagnose
 * per-CPU softirq squeeze and wireless/archer IRQ affinity on CAP and RE. */
static int proc_int(const char *path)
{
    return bdrt_read_proc_int(path);
}
static int irq_wanted(const char *line)
{
    static const char *const keys[]={"wl","dhd","crossbow_socket","archer",NULL};
    for(int k=0;keys[k];k++){
        size_t kl=strlen(keys[k]);
        for(const char *p=line;*p;p++){
            if(strncasecmp(p,keys[k],kl)) continue;
            if(kl<=3){
                /* Match token boundary for short tags like "wl" or "dhd". */
                int prev=p==line || (!((p[-1]>='a'&&p[-1]<='z')||(p[-1]>='A'&&p[-1]<='Z')));
                unsigned char nxt=(unsigned char)p[kl];
                int next=!nxt || (!(nxt>='a'&&nxt<='z') && !(nxt>='A'&&nxt<='Z'));
                if(!prev || !next) continue;
            }
            return 1;
        }
    }
    return 0;
}
static size_t irq_compact(char *dst,size_t cap,const char *src)
{
    size_t n=0;
    int space=1;
    for(const unsigned char *p=(const unsigned char *)src;*p && *p!='\n' && n<cap-1;p++){
        unsigned char c=*p;
        if(c==' ' || c=='\t' || c=='\r'){
            if(!space && n<cap-1) dst[n++]=' ';
            space=1;
        } else if(c>=0x20 && c<=0x7e){
            dst[n++]=(char)c;
            space=0;
        }
    }
    while(n && dst[n-1]==' ') n--;
    dst[n]=0;
    return n;
}
static void irq_line(FILE *out,const char *tag,const char *src,const char *tail)
{
    char clean[180];
    size_t n=0;
    if(tail && *tail){
        char head[104], end[64];
        size_t hn=irq_compact(head,sizeof(head),src);
        size_t en=irq_compact(end,sizeof(end),tail);
        if(hn && en){
            snprintf(clean,sizeof(clean),"%s ... %s",head,end);
            n=strlen(clean);
        } else {
            n=irq_compact(clean,sizeof(clean),hn?head:end);
        }
    } else {
        n=irq_compact(clean,sizeof(clean),src);
    }
    if(n) fprintf(out,"%s %s\n",tag,clean);
}
static int irq_read_row(FILE *in,char *row,size_t row_cap,char *tail,size_t tail_cap,int *tail_match)
{
    if(tail && tail_cap) tail[0]=0;
    if(tail_match) *tail_match=0;
    if(!fgets(row,(int)row_cap,in)) return 0;
    size_t len=strlen(row);
    if(len && row[len-1]=='\n') return 1;
    /* Overlong line (or final line without trailing '\n'): drain remainder to
     * '\n'/EOF so a truncated suffix is never re-parsed as a separate IRQ row. */
    char buf[256], ring[64];
    size_t seed=len<32?len:32, keep=seed, pos=0, count=0;
    size_t ring_cap=(tail && tail_cap>1) ? (tail_cap-1<sizeof(ring)?tail_cap-1:sizeof(ring)) : 0;
    int ring_space=0, ring_seeded=0;
    memcpy(buf,row+len-seed,seed);
    for(;;){
        int ch=fgetc(in);
        if(ch==EOF || ch=='\n'){
            buf[keep]=0;
            if(tail_match && keep>seed && irq_wanted(buf)) *tail_match=1;
            break;
        }
        if(ring_cap && !ring_seeded){
            ring_seeded=1;
            size_t rseed=len<ring_cap?len:ring_cap;
            for(size_t i=len-rseed;i<len;i++){
                unsigned char c=(unsigned char)row[i];
                if(c==' ' || c=='\t' || c=='\r'){
                    if(!ring_space){ ring[pos]=' '; pos=(pos+1)%ring_cap; if(count<ring_cap) count++; ring_space=1; }
                } else if(c>=0x20 && c<=0x7e){
                    ring[pos]=(char)c; pos=(pos+1)%ring_cap; if(count<ring_cap) count++; ring_space=0;
                }
            }
        }
        if(ring_cap){
            unsigned char c=(unsigned char)ch;
            if(c==' ' || c=='\t' || c=='\r'){
                if(!ring_space){
                    ring[pos]=' ';
                    pos=(pos+1)%ring_cap;
                    if(count<ring_cap) count++;
                    ring_space=1;
                }
            } else if(c>=0x20 && c<=0x7e){
                ring[pos]=(char)c;
                pos=(pos+1)%ring_cap;
                if(count<ring_cap) count++;
                ring_space=0;
            }
        }
        buf[keep++]=(char)ch;
        if(keep==sizeof(buf)-1){
            buf[keep]=0;
            if(tail_match && irq_wanted(buf)) *tail_match=1;
            memmove(buf,buf+keep-32,32);
            keep=32;
            seed=0;
        }
    }
    if(ring_cap && count){
        size_t start=count<ring_cap?0:pos;
        for(size_t i=0;i<count;i++) tail[i]=ring[(start+i)%ring_cap];
        tail[count]=0;
    }
    return 1;
}
static void irq_snapshot(FILE *out,int include_budget)
{
    if(include_budget)
        fprintf(out,"NETDEV_BUDGET budget=%d usecs=%d\n",
                proc_int("/proc/sys/net/core/netdev_budget"),
                proc_int("/proc/sys/net/core/netdev_budget_usecs"));
    FILE *in=fopen("/proc/interrupts","r");
    if(!in){ fputs("IRQ unavailable\n",out); return; }
    char row[512], tail[64];
    int shown=0, tail_match=0;
    if(irq_read_row(in,row,sizeof(row),NULL,0,NULL)) irq_line(out,"IRQ_CPUS",row,NULL);
    while(shown<32 && irq_read_row(in,row,sizeof(row),tail,sizeof(tail),&tail_match)){
        if(!irq_wanted(row) && !tail_match) continue;
        irq_line(out,"IRQ",row,tail[0]?tail:NULL);
        shown++;
    }
    if(!shown) fputs("IRQ none_matched\n",out);
    fclose(in);
}

static void configuration(FILE *out)
{
    static const char *const keys[]={
        "productid","firmver","buildno","extendno","sw_mode","re_mode","mld_enable","mlo_map",
        "mld0_ifnames","mld0_numlinks","dwb_mode","dwb_band","smart_connect_x",
        "smarthaul_enable","sh_algo_type","sh_algo_stop","sh_algo_disable_band",
        "sh_algo_anchor_band","sh_algo_cycle_ms","sh_algo_min_cnt","sh_algo_min_cycle",
        "sh_algo_txop_lo","sh_algo_txop_hi","sh_algo_retry","bt10_bh_qos","qos_enable",
        "qos_type","qos_ibw","qos_obw","ctf_disable","fc_disable","runner_disable",NULL};
    static const char *const wl[]={
        "radio","ifname","chanspec","bw","bw_160","bw_320","nmode_x","11ax","11be",
        "dtim","bcn","wme","wme_apsd","ampdu","amsdu","txbf","mumimo","ofdma",
        "atf","twt","txpower","frameburst","roam_rssi","dfs","reg_mode","country_code",NULL};
    struct utsname u;
    if(!uname(&u)) fprintf(out,"SYSTEM kernel=%s arch=%s\n",u.release,u.machine);
    fprintf(out,"ACCEL archer_module=%d pktflow_module=%d module_presence_only=1\n",
            !access("/sys/module/archer",F_OK),!access("/sys/module/pktflow",F_OK));
    irq_snapshot(out,1);
    fputs("CONFIG",out);
    for(int i=0;keys[i];i++) setting(out,keys[i]);
    for(int u=0;u<3;u++){
        fprintf(out,"\nCONFIG unit=%d",u);
        for(int i=0;wl[i];i++){
            char name[40];
            snprintf(name,sizeof(name),"wl%d_%s",u,wl[i]);
            setting(out,name);
        }
    }
    fputc('\n',out);
    bt10_diag_runtime(out);
}

struct cpu_sample {
    unsigned long long ticks, idle, drops, squeeze;
    int cpus;
};
static void machine(FILE *out,struct cpu_sample *prev)
{
    struct cpu_sample now={0};
    struct sysinfo si;
    if(!sysinfo(&si))
        fprintf(out,"SYSTEM uptime_s=%ld load_x65536=%lu/%lu/%lu free_bytes=%llu total_bytes=%llu\n",
                (long)si.uptime,si.loads[0],si.loads[1],si.loads[2],
                (unsigned long long)si.freeram*si.mem_unit,(unsigned long long)si.totalram*si.mem_unit);
    char row[512];
    FILE *in=fopen("/proc/stat","r");
    if(in){
        for(int i=0;i<9 && fgets(row,sizeof(row),in);i++){
            char cpu[10];
            unsigned long long a,b,c,d,e,f,g,h;
            if(strncmp(row,"cpu",3) ||
               sscanf(row,"%9s %llu %llu %llu %llu %llu %llu %llu %llu",cpu,&a,&b,&c,&d,&e,&f,&g,&h)!=9) break;
            if(!i){now.ticks=a+b+c+d+e+f+g+h; now.idle=d+e;}
            fprintf(out,"CPU %s user=%llu nice=%llu sys=%llu idle=%llu iowait=%llu irq=%llu softirq=%llu steal=%llu\n",
                    cpu,a,b,c,d,e,f,g,h);
        }
        fclose(in);
    }
    in=fopen("/proc/net/softnet_stat","r");
    if(in){
        unsigned processed,drops,squeeze;
        while(now.cpus<8 && fgets(row,sizeof(row),in) && sscanf(row,"%x %x %x",&processed,&drops,&squeeze)==3){
            fprintf(out,"SOFTNET cpu=%d processed=%u drops=%u squeeze=%u\n",now.cpus,processed,drops,squeeze);
            now.drops+=drops; now.squeeze+=squeeze; now.cpus++;
        }
        fclose(in);
    }
    if(!now.ticks || !now.cpus) fputs("CPU_OR_SOFTNET unavailable\n",out);
    if(prev->ticks && now.ticks>prev->ticks && now.idle>=prev->idle && now.idle-prev->idle<=now.ticks-prev->ticks)
        fprintf(out,"CPU_DELTA busy_pct=%.2f\n",100.0*(1.0-(double)(now.idle-prev->idle)/(now.ticks-prev->ticks)));
    if(prev->cpus && prev->cpus==now.cpus && now.drops>=prev->drops && now.squeeze>=prev->squeeze)
        fprintf(out,"SOFTNET_DELTA drops=%llu squeeze=%llu\n",now.drops-prev->drops,now.squeeze-prev->squeeze);
    irq_snapshot(out,0);
    *prev=now;
}

static void ap_info(FILE *out,char *dev)
{
    int v;
    fprintf(out,"AP dev=%s",dev);
    static const struct {const char *label; char *iovar; int cmd;} query[]={
        {"beacon_tu",NULL,WLC_GET_BCNPRD},{"dtim",NULL,WLC_GET_DTIMPRD},
        {"wme_bss_disable","wme_bss_disable",0},{"wme_apsd","wme_apsd",0},
        {"chanspec","chanspec",0},{"phy_noise_dbm",NULL,WLC_GET_PHY_NOISE}};
    for(size_t i=0;i<sizeof(query)/sizeof(query[0]);i++){
        v=0;
        int rc=query[i].iovar?wl_iovar_getint(dev,query[i].iovar,&v):wl_ioctl(dev,query[i].cmd,&v,sizeof(v));
        if(rc) fprintf(out," %s=unavailable(%d)",query[i].label,rc);
        else fprintf(out," %s=%d",query[i].label,v);
    }
    fputc('\n',out);
}
static void air(FILE *out,int u)
{
    char dev[24],path[96];
    snprintf(dev,sizeof(dev),"wl%d",u);
    ap_info(out,dev);
    union {wl_chanim_stats_t s; char buf[1536];} data={0};
    wl_chanim_stats_t req={0},*r=&data.s;
    req.version=WL_CHANIM_STATS_VERSION_4;
    req.count=1; req.buflen=sizeof(data);
    int rc=wl_iovar_getbuf(dev,"chanim_stats",&req,offsetof(wl_chanim_stats_t,stats),r,sizeof(data));
    chanim_stats_t *cs=r->stats;
    if(rc || r->version!=req.version || r->count!=1 || r->buflen<sizeof(*r) ||
       r->buflen>sizeof(data) || !cs->acc_ms)
        fprintf(out,"CCA unit=%d unavailable rc=%d version=%u count=%u\n",u,rc,r->version,r->count);
    else {
        fprintf(out,"CCA unit=%d ctrl_chanspec=0x%04x stamp=%u acc_ms=%u bgnoise=%d glitch=%u badplcp=%u "
                "bphy_glitch=%u bphy_badplcp=%u idle_raw=%u utilization_raw=%u txop_pct=%.2f obss_pct=%.2f acc_us=",
                u,cs->chanspec,cs->timestamp,cs->acc_ms,cs->bgnoise,cs->glitchcnt,cs->badplcp,
                cs->bphy_glitchcnt,cs->bphy_badplcp,cs->chan_idle,cs->channel_utilization,
                cs->acc_ccastats[CCASTATS_TXOP]/(10.0*cs->acc_ms),cs->acc_ccastats[CCASTATS_OBSS]/(10.0*cs->acc_ms));
        for(int i=0;i<CCASTATS_MAX;i++) fprintf(out,"%s%u",i?",":"",cs->acc_ccastats[i]);
        fputc('\n',out);
    }
    for(int b=1;b<=15;b++){
        snprintf(dev,sizeof(dev),"wl%d.%d",u,b);
        snprintf(path,sizeof(path),BRIDGE_DIR "brif/%s",dev);
        if(!access(path,F_OK)) ap_info(out,dev);
    }
}

static long long counter(const char *dev,const char *leaf)
{
    char path[160];
    snprintf(path,sizeof(path),"/sys/class/net/%s/%s",dev,leaf);
    FILE *in=fopen(path,"r");
    if(!in) return -1;
    long long result;
    if(fscanf(in,"%lli",&result)!=1) result=-1;
    fclose(in);
    return result;
}

static void netdev(FILE *out,const char *dev)
{
    static const char *const fields[]={"rx_bytes","tx_bytes","rx_packets","tx_packets",
        "rx_errors","tx_errors","rx_dropped","tx_dropped",NULL};
    fprintf(out,"NETDEV dev=%s ifindex=%lld carrier=%lld mtu=%lld txqlen=%lld",dev,
            counter(dev,"ifindex"),counter(dev,"carrier"),counter(dev,"mtu"),counter(dev,"tx_queue_len"));
    for(int i=0;fields[i];i++){
        char leaf[48];
        snprintf(leaf,sizeof(leaf),"statistics/%s",fields[i]);
        fprintf(out," %s=%lld",fields[i],counter(dev,leaf));
    }
    fputc('\n',out);
}

/* A bridge FDB entry is an observation, never an ownership decision. */
static void bridge(FILE *out,const char *mac,const struct target *t)
{
    unsigned char node[6];
    if(!decode_mac(mac,node)) return;
    FILE *f=fopen(BRIDGE_DIR "brforward","rb");
    netdev(out,"br0");
    if(!f){fputs("FDB unavailable\n",out);return;}
    struct __fdb_entry e;
    int ports[2]={0},total=0;
    while(total<4096 && fread(&e,sizeof(e),1,f)==1){
        total++;
        int port=e.port_no | (e.port_hi<<8);
        for(int i=0;i<2;i++){
            if(memcmp(e.mac_addr,i?t->traffic:node,6)) continue;
            fprintf(out,"FDB key=%s port=%d local=%u age_ticks=%u\n",i?"traffic":"node",port,e.is_local,e.ageing_timer_value);
            if(!e.is_local && port) ports[i]=ports[i] && ports[i]!=port?-1:port;
        }
    }
    if(total==4096 || ferror(f)) fputs("FDB incomplete\n",out);
    if(!ports[0] && !ports[1]) fputs("FDB no_forwarding_entry\n",out);
    fclose(f);
    DIR *dir=opendir(BRIDGE_DIR "brif");
    if(!dir){ fputs("BRIDGE brif=unavailable\n",out); return; }
    struct dirent64 *ent;
    for(int i=0;i<96 && (ent=readdir64(dir));i++){
        char *dev=ent->d_name;
        if(!*dev || strlen(dev)>=16 || !strcmp(dev,".") || !strcmp(dev,"..") ||
           dev[strspn(dev,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")]) continue;
        long long p=counter(dev,"brport/port_no");
        if(p<=0 || (p!=ports[0] && p!=ports[1])) continue;
        fprintf(out,"BRIDGE dev=%s port=%lld state=%lld\n",dev,p,counter(dev,"brport/state"));
        netdev(out,dev);
    }
    closedir(dir);
}

static long long diag_uptime(void)
{
    /* httpd's uptime() uses sysinfo, rounded up, unlike the radio clock. */
    struct sysinfo si;
    return sysinfo(&si)?mono_ms()/1000:si.uptime;
}

struct delta {
    bdr_mac ea,peer;
    unsigned aid,age,success,retries,exhaust,rx;
    int unit,id;
    unsigned long long tx_bytes,rx_bytes;
    long long stamp;
};
static void delta(FILE *out,const char *path,int unit,int id,struct delta *old,const sta_info_t *v)
{
    unsigned req=WL_STA_ASSOC|WL_STA_SCBSTATS;
    if(strcmp(path,"parent")) req|=WL_STA_AUTHO;
    fprintf(out,"DELTA path=%s unit=%d ",path,unit);
    if(v->len<offsetof(sta_info_t,peer_mld)+sizeof(v->peer_mld) ||
       (v->flags&req)!=req || !(v->aid&0x3fff) || !bdr_valid(&v->ea) || id<0 ||
       (!strcmp(path,"backhaul") && (!bdr_valid(&bdr.mld) || !bdr_eq(&v->peer_mld,&bdr.mld)))){
        memset(old,0,sizeof(*old));
        fputs("unavailable=identity_or_counters\n",out);
        return;
    }
    struct delta s={v->ea,v->peer_mld,v->aid&0x3fff,v->in,v->tx_pkts_total,v->tx_pkts_retries,
                    v->tx_pkts_retry_exhausted,v->rx_ucast_pkts,unit,id,v->tx_ucast_bytes,v->rx_ucast_bytes,mono_ms()};
    long long dt=s.stamp-old->stamp;
    if(!old->stamp || dt<1 || dt>10000 || s.age<old->age || s.unit!=old->unit || s.id!=old->id ||
       s.aid!=old->aid || !bdr_eq(&s.ea,&old->ea) || !bdr_eq(&s.peer,&old->peer) ||
       s.tx_bytes<old->tx_bytes || s.rx_bytes<old->rx_bytes || s.success<old->success ||
       s.retries<old->retries || s.exhaust<old->exhaust || s.rx<old->rx)
        fputs("baseline=new_or_reset\n",out);
    else {
        unsigned long long tx=s.tx_bytes-old->tx_bytes,rx=s.rx_bytes-old->rx_bytes;
        unsigned a=s.success-old->success,b=s.retries-old->retries,c=s.exhaust-old->exhaust;
        unsigned long long attempts=(unsigned long long)a+b+c;
        fprintf(out,"dt_ms=%lld tx_bytes=%llu rx_bytes=%llu tx_mbps=%.6f rx_mbps=%.6f "
                "tx_success=%u tx_retries=%u tx_exhausted=%u rx_packets=%u retry_pct=",
                dt,tx,rx,tx*0.008/dt,rx*0.008/dt,a,b,c,s.rx-old->rx);
        if(attempts>=32) fprintf(out,"%.3f\n",100.0*b/attempts);
        else fputs("insufficient_sample\n",out);
    }
    *old=s;
}

/* The only additional client we may query is httpd's own verified LAN peer.
 * Require an unambiguous br0 ARP result, BSS membership and an authorized
 * association. If the IP is reused mid-report, stop following it. */
static void direct_client(FILE *out,const char *ip,bdr_mac *bound,struct delta *last)
{
    char row[256],addr[16],hw[32],name[16];
    unsigned type,flags;
    bdr_mac ea={{0}};
    int found=0,unit=-1,bss=-1;
    struct bdr_station sample={0};
    FILE *arp=ip?fopen("/proc/net/arp","r"):NULL;
    if(arp){
        while(fgets(row,sizeof(row),arp)){
            if(sscanf(row,"%15s %x %x %31s %*s %15s",addr,&type,&flags,hw,name)!=5 ||
               strcmp(ip,addr) || strcmp(name,"br0")) continue;
            if(type!=1 || !(flags&2) || !decode_mac(hw,ea.octet)){ found=-1;break; }
            found++;
        }
        fclose(arp);
    }
    if(found!=1 || (!bdr_zero(bound) && !bdr_eq(bound,&ea))) goto unavailable;
    *bound=ea;
    memset(&bdr,0,sizeof(bdr));
    bdr.out=out; bdr.primary=-1;
    for(unsigned u=0;u<3;u++) for(unsigned b=0;b<=15;b++){
        char path[96], *dev=bdr.tab[u].dev;
        struct bdr_station s;
        if(!b) snprintf(dev,16,"wl%u",u);
        else snprintf(dev,16,"wl%u.%u",u,b);
        snprintf(path,sizeof(path),BRIDGE_DIR "brif/%s",dev);
        if(access(path,F_OK)) continue;
        bdr_station_read((int)u,&ea,"http",&s);
        unsigned req=WL_STA_ASSOC|WL_STA_AUTHO;
        if(s.v.len<offsetof(sta_info_t,tx_pkts_fw_total) || (s.v.flags&req)!=req ||
           (s.v.flags&WL_STA_WDS) || !(s.v.aid&0x3fff)) continue;
        if(unit>=0) goto unavailable;
        unit=(int)u; bss=(int)b; sample=s;
    }
    if(unit<0) goto unavailable;
    sample.status="direct-client";
    if(bdr_valid(&sample.v.peer_mld)) bdr.mld=sample.v.peer_mld;
    fprintf(out,"ACCESS source=http_peer unit=%d bss=%d\n",unit,bss);
    bdr_sta_report(unit,&sample);
    delta(out,"access",unit,bss,last,&sample.v);
    memset(&bdr,0,sizeof(bdr));
    return;
unavailable:
    memset(&bdr,0,sizeof(bdr));
    fputs("ACCESS unavailable=no_unique_direct_LAN_station\n",out);
    memset(last,0,sizeof(*last));
}

#include "bt10_diag_peer.h"
#include "bt10_diag_re.h"
#include "bt10_diag_clients.h"

/* Some repeaters publish the controller in the shared AiMesh view before
 * cfg_masterip appears. Do not use the default gateway in AP/bridge mode. */
uint32_t diag_peer_table_cap(const char *mac)
{
    struct flock lock={.l_type=F_RDLCK,.l_whence=SEEK_SET};
    struct shmid_ds st;
    unsigned char key[6];
    uint32_t cap=0;
    long long now=diag_uptime();
    if(!decode_mac(mac,key)) return 0;
    int fd=open("/var/lock/" CFG_FILE_LOCK ".lock",O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    if(fd<0) return 0;
    int id=shmget(KEY_SHM_CFG,sizeof(CM_CLIENT_TABLE),0);
    if(id>=0 && !fcntl(fd,F_SETLK,&lock) && !shmctl(id,IPC_STAT,&st) &&
       st.shm_segsz==sizeof(CM_CLIENT_TABLE)){
        CM_CLIENT_TABLE *c=shmat(id,NULL,SHM_RDONLY);
        if(c!=(void*)-1){
            if(c->count>=2 && c->count<=CFG_CLIENT_NUM && memcmp(key,c->realMacAddr[0],6)){
                int self=0;
                for(int i=1;i<c->count;i++){
                    if(!memcmp(c->ipAddr[i],c->ipAddr[0],4)){self=0;break;}
                    if(memcmp(c->realMacAddr[i],key,6)) continue;
                    if(self || c->reportStartTime[i]<=0 || c->reportStartTime[i]>now ||
                       now-c->reportStartTime[i]>=OFFLINE_THRESHOLD){self=0;break;}
                    self=i;
                }
                if(self) memcpy(&cap,c->ipAddr[0],4);
            }
            shmdt(c);
        }
    }
    close(fd);
    return cap;
}

static int seal_report(FILE *out,char *report,size_t limit)
{
    int bad=fflush(out)!=0 || ferror(out);
    if(fclose(out)) bad=1;
    report[limit]=0;
    if(bad){
        static const char note[]="REPORT truncated=1\n";
        report[limit-sizeof(note)]=0;
        char *nl=strrchr(report,'\n');
        strcpy(nl?nl+1:report,note);
    }
    return bad;
}

static unsigned add_excl_mac(unsigned char list[][6],unsigned n,unsigned cap,const unsigned char m[6])
{
    bdr_mac tmp;
    memcpy(tmp.octet,m,6);
    if(n>=cap || !bdr_valid(&tmp)) return n;
    for(unsigned i=0;i<n;i++) if(!memcmp(list[i],m,6)) return n;
    memcpy(list[n],m,6);
    return n+1;
}

static unsigned collect_bdr_excl(unsigned char list[][6],unsigned n,unsigned cap)
{
    if(bdr_valid(&bdr.mld)) n=add_excl_mac(list,n,cap,bdr.mld.octet);
    for(int u=0;u<3;u++){
        if(bdr_valid(&bdr.tab[u].sta.ea)) n=add_excl_mac(list,n,cap,bdr.tab[u].sta.ea.octet);
        bdr_info *m=bdr.tab[u].m;
        if(!m) continue;
        n=add_excl_mac(list,n,cap,m->self_mld_addr.octet);
        for(int j=0;j<m->num_links;j++)
            n=add_excl_mac(list,n,cap,m->mli[j].link_addr.octet);
    }
    return n;
}

static unsigned collect_cap_excl(unsigned char list[][6],unsigned cap,const unsigned char mld[6],const struct target *t)
{
    unsigned n=0;
    if(mld) n=add_excl_mac(list,n,cap,mld);
    if(t){
        n=add_excl_mac(list,n,cap,t->traffic);
        for(int u=0;u<3;u++) n=add_excl_mac(list,n,cap,t->sta[u]);
    }
    n=collect_bdr_excl(list,n,cap);
    struct flock lock={.l_type=F_RDLCK,.l_whence=SEEK_SET};
    struct shmid_ds st;
    int fd=open("/var/lock/" CFG_FILE_LOCK ".lock",O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    if(fd<0) return n;
    int id=shmget(KEY_SHM_CFG,sizeof(CM_CLIENT_TABLE),0);
    if(id>=0 && !fcntl(fd,F_SETLK,&lock) && !shmctl(id,IPC_STAT,&st) &&
       st.shm_segsz==sizeof(CM_CLIENT_TABLE)){
        CM_CLIENT_TABLE *c=shmat(id,NULL,SHM_RDONLY);
        if(c!=(void *)-1){
            if(c->count>=1 && c->count<=CFG_CLIENT_NUM){
                for(int i=0;i<c->count;i++){
                    n=add_excl_mac(list,n,cap,c->realMacAddr[i]);
                    n=add_excl_mac(list,n,cap,c->macAddr[i]);
                    n=add_excl_mac(list,n,cap,c->sta6g[i]);
                    n=add_excl_mac(list,n,cap,c->sta5g[i]);
                    n=add_excl_mac(list,n,cap,c->sta2g[i]);
                }
            }
            shmdt(c);
        }
    }
    close(fd);
    return n;
}

/* Run on the authenticated RE, in parallel with the controller rounds. */
int diag_peer_sample(const char *mac,char *buf)
{
    FILE *out=fmemopen(buf,DIAG_RE_LIMIT+1,"w");
    struct cpu_sample prev={0};
    struct bdc_state *cli_state=NULL;
    unsigned char excl[64][6];
    if(!out) return -1;
    cli_state=calloc(1,sizeof(*cli_state));
    int partial=0;
    fprintf(out,"source=RE node=%s epoch_s=%lld rounds=%d spacing_s=%d tx=upstream\n",
            mac,(long long)time(NULL),BT10_DIAG_ROUNDS,ROUND_SECONDS);
    configuration(out);
    for(int i=1;i<=BT10_DIAG_ROUNDS;i++){
        if(i!=1) sleep(ROUND_SECONDS);
        long long start=mono_ms();
        fprintf(out,"\n=== RE sample %d/%d monotonic_ms=%lld ===\n",i,BT10_DIAG_ROUNDS,start);
        machine(out,&prev);
        for(int u=0;u<3;u++) air(out,u);
        int missing=diag_re_snapshot(out,i);
        if(cli_state && (i==1 || i==BT10_DIAG_ROUNDS)){
            unsigned n_excl=collect_bdr_excl(excl,0,64);
            unsigned char self_mac[6];
            if(decode_mac(mac,self_mac)) n_excl=add_excl_mac(excl,n_excl,64,self_mac);
            if(i==1) bt10_diag_clients_round1(out,cli_state,excl,n_excl);
            else bt10_diag_clients_round3(out,cli_state,excl,n_excl);
        }
        fprintf(out,"END RE sample=%d duration_ms=%lld incomplete=%d\n",i,mono_ms()-start,missing);
        partial|=!!missing;
        if(ferror(out)) break;
    }
    free(cli_state);
    return seal_report(out,buf,DIAG_RE_LIMIT) || partial;
}

static int collect(const char *mac,const char *job,const char *client)
{
    struct cpu_sample last={0};
    struct delta hist[4]={0};
    struct bdc_state *cli_state=NULL;
    unsigned char excl[128][6];
    bdr_mac bound={{0}};
    int partial=0,round=0;
    char *report=calloc(BT10_DIAG_REPORT_MAX+1,1);
    FILE *out=report?fmemopen(report,DIAG_CAP_LIMIT+1,"w"):NULL;
    if(!out){free(report);return 0;}
    cli_state=calloc(1,sizeof(*cli_state));
    fprintf(out,"BT10 AiMesh wireless diagnostics v2\nnode=%s epoch_s=%lld source=CAP rounds=%d spacing_s=%d\n"
            "Scope: controller, paired node and verified direct HTTP peer. CAP and RE clocks are independent. Raw addresses and association IDs included.\n"
            "Dashes are missing settings. NETDEV -1 is unavailable. A missing counter is not zero.\n"
            "u0=6GHz u1=5GHz u2=2.4GHz. Link IDs are read from MLI. No write or steering request.\n"
            "SMART and BHD are independent daemon snapshots; BHD -1/4294967295 can denote unavailable values.\n",
            mac,(long long)time(NULL),BT10_DIAG_ROUNDS,ROUND_SECONDS);
    configuration(out);
    prior_probe(out,mac);
    struct diag_peer *peer=NULL;
    const char *reason="no_verified_target";
    uint32_t endpoint=0;
    int changed=0;
    for(int i=1;i<=BT10_DIAG_ROUNDS;i++){
        if(i!=1) sleep(ROUND_SECONDS);
        struct target t={0};
        unsigned char mld[6]={0};
        long long start=mono_ms();
        int missing=0;
        fprintf(out,"\n=== sample %d/%d monotonic_ms=%lld ===\n",i,BT10_DIAG_ROUNDS,start);
        if(!cfg_node(out,mac,&t)){
            fputs("CFG unavailable, offline or ambiguous. No station queries this round.\n",out);
            partial=1;
            memset(hist,0,sizeof(hist));
            continue;
        }
        if(i==1){
            endpoint=t.ip;
            peer=diag_peer_start(mac,endpoint,&reason);
            fprintf(out,"CAP peer_start_ms=%lld connected=%d\n",mono_ms()-start,!!peer);
        }else if(t.ip!=endpoint) changed=1;
        missing|=!read_smart(out,mac,mld);
        missing|=!queues(out,mac);
        machine(out,&last);
        bridge(out,mac,&t);
        for(int u=0;u<3;u++) air(out,u);
        direct_client(out,client,&bound,&hist[3]);
        if(t.direct && t.path==512){
            missing|=bt10_diag_radio_ex(out,mld,t.sta,t.pap);
            for(int u=0;u<3;u++){
                if(bdr.not_in_mlo[u]){
                    memset(&hist[u],0,sizeof(hist[u]));
                    fprintf(out,"DELTA path=backhaul unit=%d skipped=not-in-mlo\n",u);
                    continue;
                }
                delta(out,"backhaul",u,bdr.tab[u].id,&hist[u],&bdr.tab[u].sta.v);
            }
        } else {
            memset(&bdr,0,sizeof(bdr));
            memset(hist,0,3*sizeof(*hist));
            fputs("RADIO skipped=no_direct_MLO_path_from_controller\n",out);
            missing=1;
        }
        if(cli_state && (i==1 || i==BT10_DIAG_ROUNDS)){
            unsigned n_excl=collect_cap_excl(excl,128,mld,&t);
            if(i==1) bt10_diag_clients_round1(out,cli_state,excl,n_excl);
            else bt10_diag_clients_round3(out,cli_state,excl,n_excl);
        }
        fprintf(out,"END sample=%d duration_ms=%lld incomplete=%d\n",i,mono_ms()-start,missing);
        partial|=missing;
        round++;
        if(ferror(out) || !bt10_diag_write(mac,job,"running",i,NULL,diag_uptime())) break;
    }
    free(cli_state);
    partial|=seal_report(out,report,DIAG_CAP_LIMIT);
    char *remote=peer && !changed?calloc(1,DIAG_RE_LIMIT+1):NULL;
    if(peer && !remote) reason=changed?"node_address_changed":"allocation_failed";
    int status=peer?diag_peer_finish(peer,remote,&reason):-1;
    size_t offset=strlen(report);
    int n=snprintf(report+offset,BT10_DIAG_REPORT_MAX+1-offset,
        "\nPEER state=%s reason=%s transport=TLS1.3 authenticated_report=%d\n%s",
        status<0?"unavailable":status?"partial":"done",reason,status>=0,status>=0?remote:"");
    free(remote);
    if(n<0 || (size_t)n>BT10_DIAG_REPORT_MAX-offset){ free(report);return 0; }
    partial|=status!=0;
    int ok=bt10_diag_write(mac,job,partial || round!=BT10_DIAG_ROUNDS?"partial":"done",
                          round,report,diag_uptime());
    free(report);
    return ok;
}

/* Drop the lock immediately after publishing. An older worker may only
 * remove its own file, under the same lock. Exit early on replacement. */
static void expire(int fd,const char *job)
{
    struct stat original,current;
    if(lstat(BT10_DIAG_FILE,&original)) return;
    if(flock(fd,LOCK_UN)) return;
    long long end=mono_ms()+1000LL*BT10_DIAG_TTL;
    for(;;){
        sleep(3);
        if(lstat(BT10_DIAG_FILE,&current) || current.st_dev!=original.st_dev ||
           current.st_ino!=original.st_ino) return;
        if(mono_ms()>=end) break;
    }
    if(!flock(fd,LOCK_EX) && !lstat(BT10_DIAG_FILE,&current) &&
       current.st_dev==original.st_dev && current.st_ino==original.st_ino)
    {
        json_object *o=bt10_diag_read();
        if(o && !strcmp(value(o,"job"),job)) unlink(BT10_DIAG_FILE);
        if(o) json_object_put(o);
    }
}

int main(int argc,char **argv)
{
    char mac[18];
    struct stat st;
    sigset_t empty;
    signal(SIGPIPE,SIG_IGN);
    if(argc==2 && !strcmp(argv[1],"--node")){
        umask(077);
        sigemptyset(&empty);
        sigprocmask(SIG_SETMASK,&empty,NULL);
        signal(SIGALRM,SIG_DFL);
        signal(SIGTERM,SIG_DFL);
        alarm(0);
        return diag_peer_daemon();
    }
    if((argc!=3 && argc!=4) || !bt10_probe_mac(argv[1],mac) || strcmp(mac,argv[1]) ||
       !bt10_diag_job(argv[2])) return 2;
    umask(077);
    sigemptyset(&empty);
    sigprocmask(SIG_SETMASK,&empty,NULL);
    signal(SIGALRM,SIG_DFL);
    alarm(35);
    int sink=open("/dev/null",O_RDWR);
    if(sink<0 || dup2(sink,STDIN_FILENO)<0 || dup2(sink,STDOUT_FILENO)<0 ||
       dup2(sink,STDERR_FILENO)<0) return 3;
    if(sink>2) close(sink);
    int fd=open(BT10_DIAG_LOCK,O_CREAT|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK|O_RDWR,0600);
    if(fd<0 || fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_uid || (st.st_mode&0077) ||
       flock(fd,LOCK_EX)) return 3;
    json_object *o=bt10_diag_read();
    if(!o) return 3;
    const char *job=argv[2];
    long long age=diag_uptime()-json_object_get_int64(field(o,"uptime"));
    int match=!strcmp(value(o,"node"),mac) && !strcmp(value(o,"job"),job) &&
              !strcmp(value(o,"state"),"running") && !json_object_get_int(field(o,"rounds")) &&
              age>=-2 && age<BT10_DIAG_RUNNING_TTL;
    json_object_put(o);
    if(!match) return 3;
    const char *role=nvram_get("re_mode");
    int ok=(!role || !*role || !strcmp(role,"0")) && collect(mac,job,argc==4?argv[3]:NULL);
    if(!ok) bt10_diag_write(mac,job,"error",0,NULL,diag_uptime());
    alarm(BT10_DIAG_TTL+10);
    expire(fd,job);
    close(fd);
    return ok?0:1;
}
