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
#include <linux/netlink.h>
#include <linux/rtnetlink.h>
#include <linux/pkt_sched.h>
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
#if !defined(BT10_DIAG_TEST) && !defined(BT10_WL_TEST_STUBS)
#include "bt10_wl_abi.h"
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
#include "bt10_mumimo_sync.h"

#ifndef TC_H_ROOT
#define TC_H_ROOT 0xFFFFFFFFU
#endif
#ifndef TC_H_INGRESS
#define TC_H_INGRESS 0xFFFFFFF1U
#endif
#ifndef NLM_F_DUMP_INTR
#define NLM_F_DUMP_INTR 0x10
#endif
#define IFACE_RT_MAX 48
#define IFACE_RT_NL_BUF 16384
#define BT10_BHD_ROOT_HANDLE 0xb7200000U
#define BT10_BHD_LEAF_PARENT 0xb7200001U
#ifndef DIAG_PROC_ROOT
#define DIAG_PROC_ROOT "/proc"
#endif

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

#include "bt10_diag_clients.h"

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
static int proc_long(const char *path,long *out_val) __attribute__((noinline));
static int proc_long(const char *path,long *out_val)
{
    if(!path || !out_val || strstr(path,"pktfwd")) return 0;
    FILE *in=fopen(path,"r");
    if(!in) return 0;
    char raw[48];
    int ok=0;
    if(fgets(raw,sizeof(raw),in)){
        char *p=raw, *end=NULL;
        while(*p==' ' || *p=='\t') p++;
        errno=0;
        long v=strtol(p,&end,10);
        if(!errno && end && end!=p){
            while(*end==' ' || *end=='\t' || *end=='\r' || *end=='\n') end++;
            if(*end=='\0'){ *out_val=v; ok=1; }
        }
    }
    fclose(in);
    return ok;
}
static int proc_flags_up(const char *path) __attribute__((noinline));
static int proc_flags_up(const char *path)
{
    if(!path || strstr(path,"pktfwd")) return -1;
    FILE *in=fopen(path,"r");
    if(!in) return -1;
    char raw[48];
    int res=-1;
    if(fgets(raw,sizeof(raw),in)){
        char *end=NULL;
        errno=0;
        unsigned long fl=strtoul(raw,&end,0);
        if(!errno && end && end!=raw) res=((fl & 0x1UL) != 0) ? 1 : 0;
    }
    fclose(in);
    return res;
}
static void proc_token(const char *path,char *dst,size_t cap)
{
    if(!cap) return;
    snprintf(dst,cap,"-");
    if(!path || strstr(path,"pktfwd")) return;
    FILE *in=fopen(path,"r");
    if(!in) return;
    char raw[40];
    if(fgets(raw,sizeof(raw),in)){
        size_t n=strcspn(raw," \t\r\n");
        if(n>0 && n<cap &&
           strspn(raw,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-.")==n){
            memcpy(dst,raw,n);
            dst[n]=0;
        }
    }
    fclose(in);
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
static void irq_line(FILE *out,const char *tag,const char *src,const char *tail) __attribute__((noinline));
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
static int irq_read_row(FILE *in,char *row,size_t row_cap,char *tail,size_t tail_cap,int *tail_match) __attribute__((noinline));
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
            size_t k=keep<sizeof(buf)?keep:sizeof(buf)-1;
            buf[k]=0;
            if(tail_match && k>seed && irq_wanted(buf)) *tail_match=1;
            break;
        }
        if(ring_cap && !ring_seeded){
            ring_seeded=1;
            size_t rseed=len<ring_cap?len:ring_cap;
            for(size_t i=len-rseed;i<len;i++){
                unsigned char c=(unsigned char)row[i];
                if(c==' ' || c=='\t' || c=='\r'){
                    if(!ring_space){
                        if(pos<sizeof(ring)) ring[pos]=' ';
                        pos=(pos+1)%ring_cap;
                        if(count<ring_cap) count++;
                        ring_space=1;
                    }
                } else if(c>=0x20 && c<=0x7e){
                    if(pos<sizeof(ring)) ring[pos]=(char)c;
                    pos=(pos+1)%ring_cap;
                    if(count<ring_cap) count++;
                    ring_space=0;
                }
            }
        }
        if(ring_cap){
            unsigned char c=(unsigned char)ch;
            if(c==' ' || c=='\t' || c=='\r'){
                if(!ring_space){
                    if(pos<sizeof(ring)) ring[pos]=' ';
                    pos=(pos+1)%ring_cap;
                    if(count<ring_cap) count++;
                    ring_space=1;
                }
            } else if(c>=0x20 && c<=0x7e){
                if(pos<sizeof(ring)) ring[pos]=(char)c;
                pos=(pos+1)%ring_cap;
                if(count<ring_cap) count++;
                ring_space=0;
            }
        }
        if(keep<sizeof(buf)-1) buf[keep++]=(char)ch;
        if(keep==sizeof(buf)-1){
            buf[sizeof(buf)-1]=0;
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
    if(include_budget){
        long backlog=0;
        char bl_str[24];
        if(proc_long("/proc/sys/net/core/netdev_max_backlog",&backlog) && backlog>=0)
            snprintf(bl_str,sizeof(bl_str),"%ld",backlog);
        else
            snprintf(bl_str,sizeof(bl_str),"-");
        fprintf(out,"NETDEV_BUDGET budget=%d usecs=%d max_backlog=%s\n",
                proc_int("/proc/sys/net/core/netdev_budget"),
                proc_int("/proc/sys/net/core/netdev_budget_usecs"),
                bl_str);
    }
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

struct iface_rt_entry {
    char dev[16];
    int ifindex;
    int up;
    long txqlen;
    char rps_cpus[64];
    int has_root;
    uint32_t root_handle;
    char qdisc[24];
    char handle_str[20];
    int has_leaf;
    char leaf_kind[24];
    char leaf_handle_str[20];
};
struct iface_rt_work {
    struct iface_rt_entry ents[IFACE_RT_MAX];
    struct iface_rt_entry sort_tmp;
    int n_ents;
    unsigned qnums[16];
    char path[192];
    char raw[48];
    char tok[32];
    char kind[24];
    struct sockaddr_nl nl_local;
    socklen_t nl_local_len;
};

static int iface_rt_digits_dots(const char *p,int require_dot) __attribute__((noinline));
static int iface_rt_digits_dots(const char *p,int require_dot)
{
    int dots=0, seg_digits=0;
    if(!p || *p<'0' || *p>'9') return 0;
    for(;*p;p++){
        if(*p>='0' && *p<='9'){ seg_digits++; }
        else if(*p=='.'){
            if(!seg_digits) return 0;
            dots++;
            seg_digits=0;
        } else return 0;
    }
    if(!seg_digits) return 0;
    return require_dot ? (dots>=1) : 1;
}

static int iface_rt_wanted(const char *name) __attribute__((noinline));
static int iface_rt_wanted(const char *name)
{
    if(!name || !*name || strlen(name)>=16) return 0;
    if(!strncmp(name,"eth",3)) return iface_rt_digits_dots(name+3,0);
    if(!strncmp(name,"wl",2))  return iface_rt_digits_dots(name+2,0);
    if(!strncmp(name,"wds",3)) return iface_rt_digits_dots(name+3,1);
    if(!strncmp(name,"br",2)){
        const char *p=name+2;
        if(*p<'0' || *p>'9') return 0;
        while(*p>='0' && *p<='9') p++;
        return *p=='\0';
    }
    return 0;
}

static void iface_rt_fmt_handle(uint32_t h,char dst[20]) __attribute__((noinline));
static void iface_rt_fmt_handle(uint32_t h,char dst[20])
{
    unsigned maj=(h>>16)&0xffffU, min=h&0xffffU;
    if(!min) snprintf(dst,20,"%x:",maj);
    else snprintf(dst,20,"%x:%x",maj,min);
}

static void iface_rt_read_rps(struct iface_rt_work *w,struct iface_rt_entry *e) __attribute__((noinline));
static void iface_rt_read_rps(struct iface_rt_work *w,struct iface_rt_entry *e)
{
    snprintf(e->rps_cpus,sizeof(e->rps_cpus),"-");
    snprintf(w->path,sizeof(w->path),DIAG_SYS_NET "/%.15s/queues",e->dev);
    DIR *dir=opendir(w->path);
    if(!dir) return;
    int nq=0;
    struct dirent64 *ent;
    for(int iter=0;iter<64 && nq<16 && (ent=readdir64(dir));iter++){
        const char *nm=ent->d_name;
        if(strncmp(nm,"rx-",3) || nm[3]<'0' || nm[3]>'9') continue;
        unsigned q=0;
        const char *p=nm+3;
        int ok=1;
        while(*p){
            if(*p<'0' || *p>'9'){ ok=0; break; }
            q=q*10+(unsigned)(*p-'0');
            if(q>255){ ok=0; break; }
            p++;
        }
        if(!ok) continue;
        int dup=0;
        for(int k=0;k<nq;k++) if(w->qnums[k]==q){ dup=1; break; }
        if(!dup) w->qnums[nq++]=q;
    }
    closedir(dir);
    if(!nq) return;
    /* Inline insertion sort by ascending queue index (zero qsort / indirect call). */
    for(int i=1;i<nq;i++){
        unsigned key=w->qnums[i];
        int j=i-1;
        while(j>=0 && w->qnums[j]>key){
            w->qnums[j+1]=w->qnums[j];
            j--;
        }
        w->qnums[j+1]=key;
    }
    size_t used=0;
    e->rps_cpus[0]=0;
    for(int i=0;i<nq;i++){
        snprintf(w->path,sizeof(w->path),DIAG_SYS_NET "/%.15s/queues/rx-%u/rps_cpus",e->dev,w->qnums[i]);
        w->tok[0]='-';
        w->tok[1]='\0';
        FILE *in=fopen(w->path,"r");
        if(in){
            memset(w->raw,0,sizeof(w->raw));
            size_t nr=fread(w->raw,1,sizeof(w->raw),in);
            int extra=(nr==sizeof(w->raw) && fgetc(in)!=EOF);
            int ferr=ferror(in);
            fclose(in);
            if(!ferr && !extra && nr>0){
                while(nr>0 && (w->raw[nr-1]=='\n' || w->raw[nr-1]=='\r')) nr--;
                int valid=(nr>=1 && nr<=31);
                for(size_t k=0;valid && k<nr;k++){
                    unsigned char c=(unsigned char)w->raw[k];
                    if(!((c>='0'&&c<='9')||(c>='a'&&c<='f')||(c>='A'&&c<='F')))
                        valid=0;
                }
                if(valid){
                    memcpy(w->tok,w->raw,nr);
                    w->tok[nr]='\0';
                }
            }
        }
        int n=snprintf(e->rps_cpus+used,sizeof(e->rps_cpus)-used,"%s%s",i?",":"",w->tok);
        if(n<0 || (size_t)n>=sizeof(e->rps_cpus)-used){
            e->rps_cpus[used]='\0';
            break;
        }
        used+=(size_t)n;
    }
    if(!used) snprintf(e->rps_cpus,sizeof(e->rps_cpus),"-");
}

static void iface_rt_scan_sysfs(struct iface_rt_work *w) __attribute__((noinline));
static void iface_rt_scan_sysfs(struct iface_rt_work *w)
{
    DIR *dir=opendir(DIAG_SYS_NET);
    if(!dir) return;
    struct dirent64 *ent;
    for(int iter=0;iter<256 && w->n_ents<IFACE_RT_MAX && (ent=readdir64(dir));iter++){
        const char *dev=ent->d_name;
        if(!iface_rt_wanted(dev)) continue;
        struct iface_rt_entry *e=&w->ents[w->n_ents];
        memset(e,0,sizeof(*e));
        snprintf(e->dev,sizeof(e->dev),"%.15s",dev);
        long val=0;
        snprintf(w->path,sizeof(w->path),DIAG_SYS_NET "/%.15s/ifindex",dev);
        e->ifindex=(proc_long(w->path,&val) && val>0 && val<=0x7fffffffL) ? (int)val : -1;
        snprintf(w->path,sizeof(w->path),DIAG_SYS_NET "/%.15s/flags",dev);
        e->up=proc_flags_up(w->path);
        snprintf(w->path,sizeof(w->path),DIAG_SYS_NET "/%.15s/tx_queue_len",dev);
        e->txqlen=(proc_long(w->path,&val) && val>=0) ? val : -1;
        iface_rt_read_rps(w,e);
        w->n_ents++;
    }
    closedir(dir);
    /* Inline lexicographical insertion sort by dev (zero qsort / indirect call). */
    for(int i=1;i<w->n_ents;i++){
        w->sort_tmp=w->ents[i];
        int j=i-1;
        while(j>=0 && strcmp(w->ents[j].dev,w->sort_tmp.dev)>0){
            w->ents[j+1]=w->ents[j];
            j--;
        }
        w->ents[j+1]=w->sort_tmp;
    }
}

static int iface_rt_parse_kind(const struct nlmsghdr *nh,const struct tcmsg *tm,char kind[24]) __attribute__((noinline));
static int iface_rt_parse_kind(const struct nlmsghdr *nh,const struct tcmsg *tm,char kind[24])
{
    size_t hdr_len=NLMSG_LENGTH(sizeof(*tm));
    snprintf(kind,24,"-");
    if((size_t)nh->nlmsg_len<=hdr_len) return 0;
    size_t rta_total=(size_t)nh->nlmsg_len-hdr_len;
    const unsigned char *base=(const unsigned char *)tm+NLMSG_ALIGN(sizeof(*tm));
    size_t roff=0;
    while(rta_total-roff>=sizeof(struct rtattr)){
        const struct rtattr *rta=(const struct rtattr *)(base+roff);
        if(rta->rta_len<sizeof(struct rtattr) || (size_t)rta->rta_len>rta_total-roff) break;
        if(rta->rta_type==TCA_KIND){
            size_t pl=RTA_PAYLOAD(rta);
            const char *raw=(const char *)RTA_DATA(rta);
            size_t sl=strnlen(raw,pl);
            if(!sl || sl>=24) return 0;
            size_t k=0;
            for(size_t j=0;j<sl;j++){
                unsigned char c=(unsigned char)raw[j];
                if((c>='a'&&c<='z')||(c>='A'&&c<='Z')||(c>='0'&&c<='9')||c=='_'||c=='-'||c=='.')
                    kind[k++]=(char)c;
                else { snprintf(kind,24,"-"); return 0; }
            }
            kind[k]=0;
            return k>0;
        }
        size_t rstep=RTA_ALIGN((size_t)rta->rta_len);
        if(rstep<sizeof(struct rtattr) || rstep>rta_total-roff) break;
        roff+=rstep;
    }
    return 0;
}

static void iface_rt_reset_qdiscs(struct iface_rt_work *w) __attribute__((noinline));
static void iface_rt_reset_qdiscs(struct iface_rt_work *w)
{
    for(int i=0;i<w->n_ents;i++){
        struct iface_rt_entry *e=&w->ents[i];
        e->has_root=0;
        e->root_handle=0;
        e->qdisc[0]=0;
        e->handle_str[0]=0;
        e->has_leaf=0;
        e->leaf_kind[0]=0;
        e->leaf_handle_str[0]=0;
    }
}

static void iface_rt_query_qdiscs(struct iface_rt_work *w) __attribute__((noinline));
static void iface_rt_query_qdiscs(struct iface_rt_work *w)
{
    if(!w || w->n_ents<=0) return;
    unsigned char *nlbuf=calloc(1,IFACE_RT_NL_BUF);
    if(!nlbuf) return;
    int fd=socket(AF_NETLINK,SOCK_RAW|SOCK_CLOEXEC,NETLINK_ROUTE);
    if(fd<0){ free(nlbuf); return; }
    struct timeval tv={.tv_sec=1,.tv_usec=0};
    setsockopt(fd,SOL_SOCKET,SO_RCVTIMEO,&tv,sizeof(tv));
    setsockopt(fd,SOL_SOCKET,SO_SNDTIMEO,&tv,sizeof(tv));
    memset(&w->nl_local,0,sizeof(w->nl_local));
    w->nl_local.nl_family=AF_NETLINK;
    if(bind(fd,(struct sockaddr *)&w->nl_local,sizeof(w->nl_local))<0) goto out;
    w->nl_local_len=sizeof(w->nl_local);
    if(getsockname(fd,(struct sockaddr *)&w->nl_local,&w->nl_local_len)<0 ||
       w->nl_local_len<(socklen_t)sizeof(w->nl_local) || w->nl_local.nl_family!=AF_NETLINK)
        goto out;
    uint32_t local_nl_pid=w->nl_local.nl_pid;

    struct {
        struct nlmsghdr nh;
        struct tcmsg tm;
    } req;
    memset(&req,0,sizeof(req));
    uint32_t seq=(uint32_t)(mono_ms()^(long long)getpid())|1U;
    req.nh.nlmsg_len=NLMSG_LENGTH(sizeof(req.tm));
    req.nh.nlmsg_type=RTM_GETQDISC;
    req.nh.nlmsg_flags=NLM_F_REQUEST|NLM_F_DUMP;
    req.nh.nlmsg_seq=seq;
    req.tm.tcm_family=AF_UNSPEC;

    struct sockaddr_nl dst;
    memset(&dst,0,sizeof(dst));
    dst.nl_family=AF_NETLINK;
    dst.nl_pid=0;
    if(sendto(fd,&req,req.nh.nlmsg_len,0,(struct sockaddr *)&dst,sizeof(dst))!=(ssize_t)req.nh.nlmsg_len)
        goto out;

    long long deadline=mono_ms()+1000;
    int done=0, aborted=0;
    for(int iter=0;iter<64 && !done && !aborted;iter++){
        if(mono_ms()>=deadline) break;
        struct sockaddr_nl peer;
        socklen_t peer_len=sizeof(peer);
        memset(&peer,0,sizeof(peer));
        ssize_t n=recvfrom(fd,nlbuf,IFACE_RT_NL_BUF,MSG_TRUNC,(struct sockaddr *)&peer,&peer_len);
        if(n<0){
            if(errno==EINTR) continue;
            break;
        }
        if(n==0) break;
        if(peer_len<(socklen_t)sizeof(peer) || peer.nl_family!=AF_NETLINK || peer.nl_pid!=0)
            continue;
        if((size_t)n>IFACE_RT_NL_BUF){
            aborted=1;
            break;
        }
        size_t avail=(size_t)n;
        size_t off=0;
        while(avail-off>=sizeof(struct nlmsghdr)){
            const struct nlmsghdr *nh=(const struct nlmsghdr *)(nlbuf+off);
            if(nh->nlmsg_len<sizeof(struct nlmsghdr) || (size_t)nh->nlmsg_len>avail-off){
                aborted=1;
                break;
            }
            int pid_ok=(nh->nlmsg_pid==0 || (local_nl_pid!=0 && nh->nlmsg_pid==local_nl_pid));
            if(nh->nlmsg_seq==seq && pid_ok){
                if(nh->nlmsg_flags & NLM_F_DUMP_INTR){
                    aborted=1;
                    break;
                }
                if(nh->nlmsg_type==NLMSG_DONE){
                    done=1;
                    break;
                }
                if(nh->nlmsg_type==NLMSG_ERROR){
                    if(nh->nlmsg_len<NLMSG_LENGTH(sizeof(struct nlmsgerr))){
                        aborted=1;
                        break;
                    }
                    const struct nlmsgerr *ne=(const struct nlmsgerr *)NLMSG_DATA(nh);
                    if(ne->error!=0){
                        aborted=1;
                        break;
                    }
                } else if(nh->nlmsg_type==RTM_NEWQDISC &&
                          nh->nlmsg_len>=NLMSG_LENGTH(sizeof(struct tcmsg))){
                    const struct tcmsg *tm=(const struct tcmsg *)NLMSG_DATA(nh);
                    if(tm->tcm_ifindex>0 && tm->tcm_parent!=TC_H_INGRESS &&
                       (tm->tcm_parent==TC_H_ROOT || tm->tcm_parent==BT10_BHD_LEAF_PARENT)){
                        for(int i=0;i<w->n_ents;i++){
                            struct iface_rt_entry *e=&w->ents[i];
                            if(e->ifindex!=tm->tcm_ifindex) continue;
                            int kind_ok=iface_rt_parse_kind(nh,tm,w->kind);
                            if(tm->tcm_parent==TC_H_ROOT){
                                e->has_root=1;
                                e->root_handle=tm->tcm_handle;
                                snprintf(e->qdisc,sizeof(e->qdisc),"%s",kind_ok?w->kind:"-");
                                iface_rt_fmt_handle(tm->tcm_handle,e->handle_str);
                            } else if(kind_ok){
                                e->has_leaf=1;
                                snprintf(e->leaf_kind,sizeof(e->leaf_kind),"%s",w->kind);
                                iface_rt_fmt_handle(tm->tcm_handle,e->leaf_handle_str);
                            }
                            break;
                        }
                    }
                }
            }
            size_t step=NLMSG_ALIGN((size_t)nh->nlmsg_len);
            if(step<sizeof(struct nlmsghdr) || step>avail-off){
                aborted=1;
                break;
            }
            off+=step;
        }
        if(!done && !aborted && off<avail)
            aborted=1;
    }
    if(aborted || !done) iface_rt_reset_qdiscs(w);
out:
    close(fd);
    free(nlbuf);
}

static void sched_rt_snapshot(FILE *out) __attribute__((noinline));
static void sched_rt_snapshot(FILE *out)
{
    long period=0, runtime=0;
    char p_str[24], r_str[24];
    if(proc_long("/proc/sys/kernel/sched_rt_period_us",&period))
        snprintf(p_str,sizeof(p_str),"%ld",period);
    else
        snprintf(p_str,sizeof(p_str),"-");
    if(proc_long("/proc/sys/kernel/sched_rt_runtime_us",&runtime))
        snprintf(r_str,sizeof(r_str),"%ld",runtime);
    else
        snprintf(r_str,sizeof(r_str),"-");
    fprintf(out,"SCHED_RT period_us=%s runtime_us=%s\n",p_str,r_str);
}

#define WLPID_RT_COUNT 16
#define RT_THREAD_RESET_ON_FORK 0x40000000UL
#define RT_THREAD_MAX_SHOW 64
struct wlpid_rt_entry {
    long pid;
    char comm[24];
    char policy[16];
    char prio[16];
    char nice_str[16];
    char affinity[32];
};
struct wlpid_rt_work {
    struct wlpid_rt_entry ents[WLPID_RT_COUNT];
    char path[128];
    char comm[32];
    char buf[512];
};

static const char *wlpid_policy_name(unsigned long pol,char tmp[16]) __attribute__((noinline));
static const char *wlpid_policy_name(unsigned long pol,char tmp[16])
{
    switch(pol){
    case 0: return "OTHER";
    case 1: return "FIFO";
    case 2: return "RR";
    case 3: return "BATCH";
    case 5: return "IDLE";
    case 6: return "DEADLINE";
    default:
        snprintf(tmp,16,"%u",(unsigned)(pol&0xFFFFUL));
        return tmp;
    }
}

static void wlpid_rt_fill(struct wlpid_rt_work *w,struct wlpid_rt_entry *e,long pid,const char *comm) __attribute__((noinline));
static void wlpid_rt_fill(struct wlpid_rt_work *w,struct wlpid_rt_entry *e,long pid,const char *comm)
{
    e->pid=pid;
    snprintf(e->comm,sizeof(e->comm),"%.23s",comm);
    snprintf(e->policy,sizeof(e->policy),"-");
    snprintf(e->prio,sizeof(e->prio),"-");
    snprintf(e->nice_str,sizeof(e->nice_str),"-");
    snprintf(e->affinity,sizeof(e->affinity),"-");

    /* Parse /proc/<pid>/stat strictly after the last ')' so unusual comm names
     * cannot desynchronize field indices: field 19 (idx 16) = nice,
     * field 40 (idx 37) = rt_priority, field 41 (idx 38) = policy. */
    snprintf(w->path,sizeof(w->path),DIAG_PROC_ROOT "/%ld/stat",pid);
    FILE *in=fopen(w->path,"r");
    if(in){
        size_t nr=fread(w->buf,1,sizeof(w->buf)-1,in);
        int ferr=ferror(in);
        fclose(in);
        if(!ferr && nr>0){
            w->buf[nr]='\0';
            char *rp=strrchr(w->buf,')');
            if(rp && rp[1]==' '){
                char *p=rp+2;
                int field=0;
                while(*p && field<=38){
                    while(*p==' ' || *p=='\t') p++;
                    if(!*p || *p=='\n' || *p=='\r') break;
                    char *tok=p;
                    while(*p && *p!=' ' && *p!='\t' && *p!='\n' && *p!='\r') p++;
                    char saved=*p;
                    *p='\0';
                    if(field==16){
                        if(isdigit((unsigned char)tok[0]) || (tok[0]=='-' && isdigit((unsigned char)tok[1]))){
                            char *ep=NULL;
                            errno=0;
                            long nv=strtol(tok,&ep,10);
                            if(!errno && ep && ep!=tok && *ep=='\0' && nv>=-20 && nv<=19)
                                snprintf(e->nice_str,sizeof(e->nice_str),"%ld",nv);
                        }
                    } else if(field==37){
                        if(isdigit((unsigned char)tok[0])){
                            char *ep=NULL;
                            errno=0;
                            unsigned long rv=strtoul(tok,&ep,10);
                            if(!errno && ep && ep!=tok && *ep=='\0' && rv<=99UL)
                                snprintf(e->prio,sizeof(e->prio),"%lu",rv);
                        }
                    } else if(field==38){
                        if(isdigit((unsigned char)tok[0])){
                            char *ep=NULL;
                            errno=0;
                            unsigned long pv=strtoul(tok,&ep,10);
                            if(!errno && ep && ep!=tok && *ep=='\0'){
                                unsigned long pol=pv & ~RT_THREAD_RESET_ON_FORK;
                                if(pol<=64UL){
                                    char tmp[16];
                                    snprintf(e->policy,sizeof(e->policy),"%s",wlpid_policy_name(pol,tmp));
                                }
                            }
                        }
                    }
                    *p=saved;
                    field++;
                }
            }
        }
    }

    /* Parse /proc/<pid>/status for Cpus_allowed: hex mask. */
    snprintf(w->path,sizeof(w->path),DIAG_PROC_ROOT "/%ld/status",pid);
    in=fopen(w->path,"r");
    if(in){
        while(fgets(w->buf,sizeof(w->buf),in)){
            if(strncmp(w->buf,"Cpus_allowed:",13)!=0) continue;
            const char *p=w->buf+13;
            while(*p==' ' || *p=='\t') p++;
            size_t n=0;
            while(p[n] && p[n]!='\n' && p[n]!='\r' && p[n]!=' ' && p[n]!='\t') n++;
            if(n>0 && n<28){
                size_t k=0;
                int ok=1;
                for(;k<n;k++){
                    unsigned char c=(unsigned char)p[k];
                    if(!((c>='0'&&c<='9')||(c>='a'&&c<='f')||(c>='A'&&c<='F')||c==','))
                        { ok=0; break; }
                }
                if(ok){
                    size_t lead=0;
                    while(lead+1<n && (p[lead]=='0' || p[lead]==',')) lead++;
                    snprintf(e->affinity,sizeof(e->affinity),"0x%.*s",(int)(n-lead),p+lead);
                }
            }
            break;
        }
        fclose(in);
    }
}

static void wlpid_rt_snapshot(FILE *out) __attribute__((noinline));
static void wlpid_rt_snapshot(FILE *out)
{
    static const char *const targets[WLPID_RT_COUNT]={
        "wl1-kthrd","wl2-kthrd","wl1-scheduler","wl2-scheduler","wl1-avs","wl2-avs",
        "xbow_wlan_0_fwq","xbow_wlan_1_fwq","xbow_wlan_2_fwq",
        "xbow_wlan_0_stq","xbow_wlan_1_stq","xbow_wlan_2_stq",
        "xbow_gdx_fwq","xbow_gdx_stq","bcmsw_rx","skb_free_task"
    };
    struct wlpid_rt_work *w=calloc(1,sizeof(*w));
    if(!w) return;
    for(int i=0;i<WLPID_RT_COUNT;i++){
        w->ents[i].pid=-1;
        snprintf(w->ents[i].comm,sizeof(w->ents[i].comm),"%s",targets[i]);
        snprintf(w->ents[i].policy,sizeof(w->ents[i].policy),"-");
        snprintf(w->ents[i].prio,sizeof(w->ents[i].prio),"-");
        snprintf(w->ents[i].nice_str,sizeof(w->ents[i].nice_str),"-");
        snprintf(w->ents[i].affinity,sizeof(w->ents[i].affinity),"-");
    }
    DIR *dir=opendir(DIAG_PROC_ROOT);
    if(dir){
        struct dirent64 *ent;
        int matched=0;
        for(int iter=0;iter<4096 && matched<WLPID_RT_COUNT && (ent=readdir64(dir));iter++){
            const char *nm=ent->d_name;
            long pid=0;
            if(nm[0]<'1' || nm[0]>'9') continue;
            int ok=1;
            for(const char *p=nm;*p;p++){
                if(*p<'0' || *p>'9'){ ok=0; break; }
                if(pid>(0x7fffffffL-(*p-'0'))/10){ ok=0; break; }
                pid=pid*10+(*p-'0');
            }
            if(!ok || pid<=0) continue;
            snprintf(w->path,sizeof(w->path),DIAG_PROC_ROOT "/%ld/comm",pid);
            FILE *cf=fopen(w->path,"r");
            if(!cf) continue;
            size_t nr=fread(w->comm,1,sizeof(w->comm)-1,cf);
            int ferr=ferror(cf);
            fclose(cf);
            if(ferr || nr==0) continue;
            w->comm[nr]='\0';
            while(nr>0 && (w->comm[nr-1]=='\n' || w->comm[nr-1]=='\r')) w->comm[--nr]='\0';
            int slot=-1;
            for(int i=0;i<WLPID_RT_COUNT;i++){
                if(!strcmp(w->comm,targets[i])){ slot=i; break; }
            }
            if(slot>=0 && w->ents[slot].pid<0){
                wlpid_rt_fill(w,&w->ents[slot],pid,w->comm);
                matched++;
            }
        }
        closedir(dir);
    }
    for(int i=0;i<WLPID_RT_COUNT;i++){
        const struct wlpid_rt_entry *e=&w->ents[i];
        if(e->pid>0)
            fprintf(out,"WLPID_RT comm=%s pid=%ld policy=%s prio=%s nice=%s affinity=%s\n",
                    e->comm,e->pid,e->policy,e->prio,e->nice_str,e->affinity);
        else
            fprintf(out,"WLPID_RT comm=%s pid=- policy=- prio=- nice=- affinity=-\n",e->comm);
    }
    free(w);
}

struct rt_thread_entry {
    long pid;
    long tid;
    char comm[32];
    char policy[16];
    unsigned long prio;
    long nice_val;
    char affinity[32];
    unsigned long long utime;
    unsigned long long stime;
};
struct rt_thread_work {
    struct rt_thread_entry ents[RT_THREAD_MAX_SHOW];
    struct rt_thread_entry tmp;
    int total;
    int shown;
    int truncated;
    char path[160];
    char task_dir[128];
    char buf[768];
    char pol_tmp[16];
};

static long rt_parse_pos_id(const char *nm)
{
    long v=0;
    if(!nm || nm[0]<'1' || nm[0]>'9') return -1;
    for(const char *p=nm;*p;p++){
        if(*p<'0' || *p>'9') return -1;
        if(v>(0x7fffffffL-(*p-'0'))/10) return -1;
        v=v*10+(*p-'0');
    }
    return v>0 ? v : -1;
}

static int rt_parse_stat_buf(struct rt_thread_work *w,long pid,long tid,struct rt_thread_entry *e) __attribute__((noinline));
static int rt_parse_stat_buf(struct rt_thread_work *w,long pid,long tid,struct rt_thread_entry *e)
{
    char *lp=strchr(w->buf,'(');
    char *rp=strrchr(w->buf,')');
    if(!lp || !rp || rp<=lp || rp[1]!=' ') return 0;

    memset(e,0,sizeof(*e));
    e->pid=pid;
    e->tid=tid;
    snprintf(e->affinity,sizeof(e->affinity),"-");

    /* Parse fields strictly after last ')' so embedded spaces/parentheses in
     * comm never shift indices: 11=utime, 12=stime, 16=nice, 37=rt_priority, 38=policy. */
    char *p=rp+2;
    int field=0, saw_pol=0;
    unsigned long pol=0;
    while(*p && field<=38){
        while(*p==' ' || *p=='\t') p++;
        if(!*p || *p=='\n' || *p=='\r') break;
        char *tok=p;
        while(*p && *p!=' ' && *p!='\t' && *p!='\n' && *p!='\r') p++;
        char saved=*p;
        *p='\0';
        if(field==11 || field==12){
            if(isdigit((unsigned char)tok[0])){
                char *ep=NULL;
                errno=0;
                unsigned long long uv=strtoull(tok,&ep,10);
                if(!errno && ep && ep!=tok && *ep=='\0'){
                    if(field==11) e->utime=uv;
                    else e->stime=uv;
                }
            }
        } else if(field==16){
            if(isdigit((unsigned char)tok[0]) || (tok[0]=='-' && isdigit((unsigned char)tok[1]))){
                char *ep=NULL;
                errno=0;
                long nv=strtol(tok,&ep,10);
                if(!errno && ep && ep!=tok && *ep=='\0' && nv>=-20 && nv<=19)
                    e->nice_val=nv;
            }
        } else if(field==37){
            if(isdigit((unsigned char)tok[0])){
                char *ep=NULL;
                errno=0;
                unsigned long rv=strtoul(tok,&ep,10);
                if(!errno && ep && ep!=tok && *ep=='\0' && rv<=99UL)
                    e->prio=rv;
            }
        } else if(field==38){
            if(isdigit((unsigned char)tok[0])){
                char *ep=NULL;
                errno=0;
                unsigned long raw_pol=strtoul(tok,&ep,10);
                if(!errno && ep && ep!=tok && *ep=='\0'){
                    pol=raw_pol & ~RT_THREAD_RESET_ON_FORK;
                    saw_pol=1;
                }
            }
        }
        *p=saved;
        field++;
    }
    if(!saw_pol || pol==0 || pol>64UL) return 0;
    snprintf(e->policy,sizeof(e->policy),"%s",wlpid_policy_name(pol,w->pol_tmp));

    size_t clen=(size_t)(rp-(lp+1));
    if(clen>=sizeof(e->comm)) clen=sizeof(e->comm)-1;
    size_t out_i=0;
    for(size_t ci=0;ci<clen;ci++){
        unsigned char c=(unsigned char)lp[1+ci];
        if(c>=0x21 && c<=0x7e && c!='=') e->comm[out_i++]=(char)c;
        else e->comm[out_i++]='_';
    }
    if(out_i==0){ e->comm[0]='-'; out_i=1; }
    e->comm[out_i]='\0';
    return 1;
}

static void rt_read_affinity(struct rt_thread_work *w,long pid,long tid,int use_task,char dst[32]) __attribute__((noinline));
static void rt_read_affinity(struct rt_thread_work *w,long pid,long tid,int use_task,char dst[32])
{
    snprintf(dst,32,"-");
    if(use_task)
        snprintf(w->path,sizeof(w->path),DIAG_PROC_ROOT "/%ld/task/%ld/status",pid,tid);
    else
        snprintf(w->path,sizeof(w->path),DIAG_PROC_ROOT "/%ld/status",pid);
    FILE *in=fopen(w->path,"r");
    if(!in) return;
    while(fgets(w->buf,sizeof(w->buf),in)){
        if(strncmp(w->buf,"Cpus_allowed:",13)!=0) continue;
        const char *p=w->buf+13;
        while(*p==' ' || *p=='\t') p++;
        size_t n=0;
        while(p[n] && p[n]!='\n' && p[n]!='\r' && p[n]!=' ' && p[n]!='\t') n++;
        if(n>0 && n<28){
            int ok=1;
            for(size_t k=0;k<n;k++){
                unsigned char c=(unsigned char)p[k];
                if(!((c>='0'&&c<='9')||(c>='a'&&c<='f')||(c>='A'&&c<='F')||c==',')){ ok=0; break; }
            }
            if(ok){
                size_t lead=0;
                while(lead+1<n && (p[lead]=='0' || p[lead]==',')) lead++;
                snprintf(dst,32,"0x%.*s",(int)(n-lead),p+lead);
            }
        }
        break;
    }
    fclose(in);
}

static int rt_scan_task(struct rt_thread_work *w,long pid,long tid,int use_task) __attribute__((noinline));
static int rt_scan_task(struct rt_thread_work *w,long pid,long tid,int use_task)
{
    if(use_task)
        snprintf(w->path,sizeof(w->path),DIAG_PROC_ROOT "/%ld/task/%ld/stat",pid,tid);
    else
        snprintf(w->path,sizeof(w->path),DIAG_PROC_ROOT "/%ld/stat",pid);
    errno=0;
    FILE *in=fopen(w->path,"r");
    if(!in) return (errno==ENOENT) ? -1 : 0;
    size_t nr=fread(w->buf,1,sizeof(w->buf)-1,in);
    int ferr=ferror(in);
    fclose(in);
    if(ferr || nr==0) return 0;
    w->buf[nr]='\0';
    if(!rt_parse_stat_buf(w,pid,tid,&w->tmp)) return 1;
    if(w->total<0x7fffffff) w->total++;
    if(w->shown<RT_THREAD_MAX_SHOW){
        rt_read_affinity(w,pid,tid,use_task,w->tmp.affinity);
        w->ents[w->shown++]=w->tmp;
    } else {
        w->truncated=1;
    }
    return 1;
}

static void rt_scan_pid(struct rt_thread_work *w,long pid) __attribute__((noinline));
static void rt_scan_pid(struct rt_thread_work *w,long pid)
{
    snprintf(w->task_dir,sizeof(w->task_dir),DIAG_PROC_ROOT "/%ld/task",pid);
    errno=0;
    DIR *tdir=opendir(w->task_dir);
    if(!tdir){
        if(errno==ENOENT || errno==ENOTDIR)
            (void)rt_scan_task(w,pid,pid,0);
        return;
    }
    struct dirent64 *tent;
    int seen_tid=0;
    for(int titer=0;titer<256 && (tent=readdir64(tdir));titer++){
        long tid=rt_parse_pos_id(tent->d_name);
        if(tid<=0) continue;
        seen_tid=1;
        int rc=rt_scan_task(w,pid,tid,1);
        if(rc<0 && tid==pid)
            (void)rt_scan_task(w,pid,pid,0);
    }
    closedir(tdir);
    if(!seen_tid)
        (void)rt_scan_task(w,pid,pid,0);
}

static void rt_threads_snapshot(FILE *out) __attribute__((noinline));
static void rt_threads_snapshot(FILE *out)
{
    struct rt_thread_work *w=calloc(1,sizeof(*w));
    if(!w) return;
    DIR *dir=opendir(DIAG_PROC_ROOT);
    if(dir){
        struct dirent64 *ent;
        for(int iter=0;iter<4096 && (ent=readdir64(dir));iter++){
            long pid=rt_parse_pos_id(ent->d_name);
            if(pid<=0) continue;
            rt_scan_pid(w,pid);
        }
        closedir(dir);
    }
    for(int i=1;i<w->shown;i++){
        w->tmp=w->ents[i];
        int j=i-1;
        while(j>=0 && (w->ents[j].pid>w->tmp.pid ||
              (w->ents[j].pid==w->tmp.pid && w->ents[j].tid>w->tmp.tid))){
            w->ents[j+1]=w->ents[j];
            j--;
        }
        w->ents[j+1]=w->tmp;
    }
    for(int i=0;i<w->shown;i++){
        const struct rt_thread_entry *e=&w->ents[i];
        fprintf(out,"RT_THREAD pid=%ld tid=%ld comm=%s policy=%s prio=%lu nice=%ld affinity=%s utime=%llu stime=%llu\n",
                e->pid,e->tid,e->comm,e->policy,e->prio,e->nice_val,e->affinity,e->utime,e->stime);
    }
    fprintf(out,"RT_THREAD_SUMMARY total=%d shown=%d truncated=%d\n",
            w->total,w->shown,w->truncated);
    free(w);
}

static void iface_rt_snapshot(FILE *out) __attribute__((noinline));
static void iface_rt_snapshot(FILE *out)
{
    struct iface_rt_work *w=calloc(1,sizeof(*w));
    if(!w) return;
    iface_rt_scan_sysfs(w);
    iface_rt_query_qdiscs(w);
    for(int i=0;i<w->n_ents;i++){
        const struct iface_rt_entry *e=&w->ents[i];
        fprintf(out,"IFACE_RT dev=%s ifindex=%d up=%d txqlen=%ld rps_cpus=%s qdisc=%s handle=%s",
                e->dev,e->ifindex,e->up,e->txqlen,e->rps_cpus,
                e->has_root?e->qdisc:"-",
                e->has_root?e->handle_str:"-");
        if(e->has_root && e->root_handle==BT10_BHD_ROOT_HANDLE && e->has_leaf)
            fprintf(out," leaf=%s@%s",e->leaf_kind,e->leaf_handle_str);
        fputc('\n',out);
    }
    free(w);
}

static int tier0_char_ok(unsigned char c)
{
    return (c>='a' && c<='z') || (c>='A' && c<='Z') ||
           (c>='0' && c<='9') || c=='_' || c=='-' || c=='.';
}

static ssize_t tier0_read_proc(const char *path,char *buf,size_t cap) __attribute__((noinline));
static ssize_t tier0_read_proc(const char *path,char *buf,size_t cap)
{
    size_t total=0;
    int fd;
    if(!path || !buf || cap<2 || strstr(path,"pktfwd")) return -1;
    do {
        fd=open(path,O_RDONLY|O_CLOEXEC);
    } while(fd<0 && errno==EINTR);
    if(fd<0){ buf[0]=0; return -1; }
    while(total<cap-1){
        ssize_t n=read(fd,buf+total,(cap-1)-total);
        if(n<0){
            if(errno==EINTR) continue;
            close(fd);
            buf[0]=0;
            return -1;
        }
        if(n==0) break;
        total+=(size_t)n;
    }
    close(fd);
    buf[total]=0;
    return (ssize_t)total;
}

static int tier0_extract_kpatch(const char *src,char *dst,size_t cap) __attribute__((noinline));
static int tier0_extract_kpatch(const char *src,char *dst,size_t cap)
{
    const char *p=src;
    if(!src || !dst || cap<8) return 0;
    while(*p){
        const char *start;
        size_t len, max_len=cap-1;
        while(*p==' ' || *p=='\t' || *p=='\r' || *p=='\n') p++;
        if(!*p) break;
        start=p;
        while(*p && *p!=' ' && *p!='\t' && *p!='\r' && *p!='\n') p++;
        len=(size_t)(p-start);
        if(len<=5 || memcmp(start,"bt10-",5)!=0) continue;
        if(max_len>31) max_len=31;
        size_t valid=0;
        for(size_t i=0;i<len;i++){
            if(!tier0_char_ok((unsigned char)start[i])){ valid=0; break; }
            if(valid<max_len) dst[valid++]=start[i];
        }
        if(valid>5){
            dst[valid]=0;
            return 1;
        }
    }
    return 0;
}

static void tier0_read_kpatch(const struct utsname *u,char dst[32]) __attribute__((noinline));
static void tier0_read_kpatch(const struct utsname *u,char dst[32])
{
    char ver[256];
    snprintf(dst,32,"stock");
    if(tier0_read_proc("/proc/version",ver,sizeof(ver))>0 &&
       tier0_extract_kpatch(ver,dst,32))
        return;
    if(u && tier0_extract_kpatch(u->version,dst,32))
        return;
    snprintf(dst,32,"stock");
}

static void tier0_read_cc(char dst[32]) __attribute__((noinline));
static void tier0_read_cc(char dst[32])
{
    char raw[64];
    size_t out_n=0;
    snprintf(dst,32,"-");
    if(tier0_read_proc("/proc/sys/net/ipv4/tcp_congestion_control",raw,sizeof(raw))<=0)
        return;
    const char *p=raw;
    while(*p==' ' || *p=='\t' || *p=='\r' || *p=='\n') p++;
    while(*p && *p!=' ' && *p!='\t' && *p!='\r' && *p!='\n' && out_n<31){
        if(tier0_char_ok((unsigned char)*p))
            dst[out_n++]=*p;
        p++;
    }
    if(out_n>0) dst[out_n]=0;
}

static void tier0_read_avail_cc(char dst[97]) __attribute__((noinline));
static void tier0_read_avail_cc(char dst[97])
{
    char raw[256];
    size_t used=0;
    snprintf(dst,97,"-");
    if(tier0_read_proc("/proc/sys/net/ipv4/tcp_available_congestion_control",raw,sizeof(raw))<=0)
        return;
    const char *p=raw;
    while(*p){
        const char *tok_start;
        size_t tlen=0, copied=0;
        while(*p==' ' || *p=='\t' || *p=='\r' || *p=='\n') p++;
        if(!*p) break;
        tok_start=p;
        while(*p && *p!=' ' && *p!='\t' && *p!='\r' && *p!='\n'){
            if(tier0_char_ok((unsigned char)*p) && tlen<31)
                tlen++;
            p++;
        }
        if(!tlen) continue;
        size_t need=(used?1:0)+tlen;
        if(used+need>96) break;
        if(used) dst[used++]=',';
        for(const char *q=tok_start;q<p && copied<tlen;q++){
            if(tier0_char_ok((unsigned char)*q)){
                dst[used++]=*q;
                copied++;
            }
        }
    }
    if(used>0) dst[used]=0;
}

static void tier0_read_mods(char dst[48]) __attribute__((noinline));
static void tier0_read_mods(char dst[48])
{
    static const struct { const char *name; const char *path; } mods[]={
        {"tcp_bbr3","/sys/module/tcp_bbr3"},
        {"tcp_roccet","/sys/module/tcp_roccet"},
        {"sch_cake","/sys/module/sch_cake"},
    };
    size_t used=0;
    for(size_t i=0;i<sizeof(mods)/sizeof(mods[0]);i++){
        if(access(mods[i].path,F_OK)!=0) continue;
        size_t nlen=strlen(mods[i].name);
        size_t need=(used?1:0)+nlen;
        if(used+need>=48) break;
        if(used) dst[used++]=',';
        memcpy(dst+used,mods[i].name,nlen);
        used+=nlen;
    }
    if(used>0) dst[used]=0;
    else snprintf(dst,48,"none");
}

static void kernel_tier0_snapshot(FILE *out,const struct utsname *u) __attribute__((noinline));
static void kernel_tier0_snapshot(FILE *out,const struct utsname *u)
{
    char kpatch[32], tcp_cc[32], avail[97], mods[48];
    tier0_read_kpatch(u,kpatch);
    tier0_read_cc(tcp_cc);
    tier0_read_avail_cc(avail);
    tier0_read_mods(mods);
    fprintf(out,"KERNEL_TIER0 kpatch=%s tcp_cc=%s tcp_avail_cc=%s tier0_mods=%s\n",
            kpatch,tcp_cc,avail,mods);
}

static void configuration(FILE *out)
{
    static const char *const keys[]={
        "productid","firmver","buildno","extendno","sw_mode","re_mode","mld_enable","mlo_map",
        "wl_mlo_config","mlo_bh_band","mld0_ifnames","mld0_numlinks","bt10_wireless_profile",
        "dwb_mode","dwb_band","smart_connect_x",
        "smarthaul_enable","sh_algo_type","sh_algo_stop","sh_algo_disable_band",
        "sh_algo_anchor_band","sh_algo_cycle_ms","sh_algo_min_cnt","sh_algo_min_cycle",
        "sh_algo_txop_lo","sh_algo_txop_hi","sh_algo_retry","bt10_bh_qos","qos_enable",
        "qos_type","qos_ibw","qos_obw","ctf_disable","fc_disable","runner_disable",
        "acs_dfs","psc6g","acsd_ctrl","acs_ifnames","fw_log_x",NULL};
    static const char *const wl[]={
        "radio","ifname","chanspec","bw","bw_160","bw_320","nmode_x","11ax","11be",
        "dtim","bcn","wme","wme_apsd","ampdu","amsdu","txbf","mumimo","ofdma",
        "atf","twt","txpower","frameburst","user_rssi","acs_dfs","reg_mode","country_code",
        "acs_cs_scan_timer","acs_ci_scan_timeout","acs_ignore_txfail",
        "acs_bgdfs_enab","acs_bgdfs_ahead","acs_boot_only",NULL};
    struct utsname u;
    char qdisc[32];
    int printk_con=proc_int("/proc/sys/kernel/printk");
    int have_uname=(uname(&u)==0);
    proc_token("/proc/sys/net/core/default_qdisc",qdisc,sizeof(qdisc));
    if(have_uname) fprintf(out,"SYSTEM kernel=%s arch=%s printk_console=%d default_qdisc=%s\n",
                           u.release,u.machine,printk_con,qdisc);
    else fprintf(out,"SYSTEM printk_console=%d default_qdisc=%s\n",printk_con,qdisc);
    kernel_tier0_snapshot(out,have_uname?&u:NULL);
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
    sched_rt_snapshot(out);
    wlpid_rt_snapshot(out);
    rt_threads_snapshot(out);
    iface_rt_snapshot(out);
}

struct cpu_sample {
    unsigned long long ticks, idle, drops, squeeze;
    unsigned drops_cpu[8], squeeze_cpu[8];
    int cpus;
};
static void machine(FILE *out,struct cpu_sample *prev)
{
    static struct cpu_sample now;
    struct sysinfo si;
    memset(&now,0,sizeof(now));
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
            now.drops_cpu[now.cpus]=drops;
            now.squeeze_cpu[now.cpus]=squeeze;
            now.drops+=drops; now.squeeze+=squeeze; now.cpus++;
        }
        fclose(in);
    }
    if(!now.ticks || !now.cpus) fputs("CPU_OR_SOFTNET unavailable\n",out);
    if(prev->ticks && now.ticks>prev->ticks && now.idle>=prev->idle && now.idle-prev->idle<=now.ticks-prev->ticks)
        fprintf(out,"CPU_DELTA busy_pct=%.2f\n",100.0*(1.0-(double)(now.idle-prev->idle)/(now.ticks-prev->ticks)));
    if(prev->cpus && prev->cpus==now.cpus && now.drops>=prev->drops && now.squeeze>=prev->squeeze){
        fprintf(out,"SOFTNET_DELTA drops=%llu squeeze=%llu\n",now.drops-prev->drops,now.squeeze-prev->squeeze);
        if(now.cpus<=8){
            int mono=1;
            for(int i=0;i<now.cpus;i++){
                if(now.drops_cpu[i]<prev->drops_cpu[i] || now.squeeze_cpu[i]<prev->squeeze_cpu[i]){
                    mono=0; break;
                }
            }
            if(mono){
                fputs("SOFTNET_DELTA_CPU drops=",out);
                for(int i=0;i<now.cpus;i++)
                    fprintf(out,"%s%u",i?",":"",now.drops_cpu[i]-prev->drops_cpu[i]);
                fputs(" squeeze=",out);
                for(int i=0;i<now.cpus;i++)
                    fprintf(out,"%s%u",i?",":"",now.squeeze_cpu[i]-prev->squeeze_cpu[i]);
                fputc('\n',out);
            }
        }
    }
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
        {"chanspec","chanspec",0},{"phy_noise_dbm",NULL,WLC_GET_PHY_NOISE},
        {"pspretend_retry_limit","pspretend_retry_limit",0}};
    for(size_t i=0;i<sizeof(query)/sizeof(query[0]);i++){
        v=0;
        int rc=query[i].iovar?wl_iovar_getint(dev,query[i].iovar,&v):wl_ioctl(dev,query[i].cmd,&v,sizeof(v));
        if(rc) fprintf(out," %s=unavailable(%d)",query[i].label,rc);
        else fprintf(out," %s=%d",query[i].label,v);
    }
    fputc('\n',out);
}
static void air(FILE *out,int u) __attribute__((noinline));
static void air(FILE *out,int u)
{
    char main_dev[24],vif_dev[24],cca_dev[24]="",path[96];
    unsigned char vif_ready[16]={0};
    snprintf(main_dev,sizeof(main_dev),"wl%d",u);
    int main_ready=bdc_ap_iface_ready(main_dev);
    for(int b=1;b<=15;b++){
        snprintf(vif_dev,sizeof(vif_dev),"wl%d.%d",u,b);
        snprintf(path,sizeof(path),BRIDGE_DIR "brif/%s",vif_dev);
        if(!access(path,F_OK) && bdc_ap_iface_ready(vif_dev))
            vif_ready[b]=1;
    }
    if(main_ready){
        ap_info(out,main_dev);
        strcpy(cca_dev,main_dev);
    } else {
        for(int b=1;b<=15;b++){
            if(vif_ready[b]){
                snprintf(cca_dev,sizeof(cca_dev),"wl%d.%d",u,b);
                break;
            }
        }
    }
    if(!cca_dev[0]){
        fprintf(out,"CCA unit=%d unavailable\n",u);
    } else {
        union {wl_chanim_stats_t s; char buf[1536];} data={0};
        wl_chanim_stats_t req={0},*r=&data.s;
        req.version=WL_CHANIM_STATS_VERSION_4;
        req.count=1; req.buflen=sizeof(data);
        int rc=wl_iovar_getbuf(cca_dev,"chanim_stats",&req,offsetof(wl_chanim_stats_t,stats),r,sizeof(data));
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
    }
    for(int b=1;b<=15;b++){
        if(!vif_ready[b]) continue;
        snprintf(vif_dev,sizeof(vif_dev),"wl%d.%d",u,b);
        ap_info(out,vif_dev);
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
            if(!e.is_local && port){
                if(!i) ports[0]=ports[0] && ports[0]!=port?-1:port;
                else ports[1]=ports[1] && ports[1]!=port?-1:port;
            }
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
static void direct_client(FILE *out,const char *ip,bdr_mac *bound,struct delta *last) __attribute__((noinline));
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
        if(access(path,F_OK) || !bdc_ap_iface_ready(dev)) continue;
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

static int collect(const char *mac,const char *job,const char *client) __attribute__((noinline));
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

static void bt10_close_inherited_fds(void) __attribute__((noinline));
static void bt10_close_inherited_fds(void)
{
    DIR *dir=opendir("/proc/self/fd");
    if(dir){
        int dfd=dirfd(dir);
        struct dirent64 *ent;
        while((ent=readdir64(dir))){
            const char *s=ent->d_name;
            if(s[0]<'0' || s[0]>'9') continue;
            int fd=0, valid=1;
            for(const char *p=s;*p;p++){
                if(*p<'0' || *p>'9'){ valid=0; break; }
                if(fd>1000000){ valid=0; break; }
                fd=fd*10+(*p-'0');
            }
            if(valid && fd>=3 && fd!=dfd) close(fd);
        }
        closedir(dir);
        return;
    }
    for(int fd=3;fd<=255;fd++) close(fd);
}

static void bt10_mu_touch_dirty(void) __attribute__((noinline));
static void bt10_mu_touch_dirty(void)
{
    int dfd=open(BT10_MUMIMO_DIRTY_FILE,O_CREAT|O_WRONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK,0600);
    if(dfd<0) return;
    struct stat sb;
    if(!fstat(dfd,&sb) && S_ISREG(sb.st_mode) && (sb.st_mode&0777)!=0600){
        int rc=fchmod(dfd,0600);
        (void)rc;
    }
    close(dfd);
}

static int bt10_sync_mumimo_pass(int force,long long start_ms,int *budget_skipped) __attribute__((noinline));
static int bt10_sync_mumimo_pass(int force,long long start_ms,int *budget_skipped)
{
    char spec[192];
    if(budget_skipped) *budget_skipped=0;
    if(!bt10_mu_cap_eligible()) return 0;
    if(!bt10_mu_build_cap_spec(spec,sizeof(spec))) return 0;
    struct bt10_mu_node *nodes=calloc(CFG_CLIENT_NUM,sizeof(*nodes));
    struct bt10_mu_state *old_st=calloc(1,sizeof(*old_st));
    struct bt10_mu_state *new_st=calloc(1,sizeof(*new_st));
    if(!nodes || !old_st || !new_st){
        free(nodes); free(old_st); free(new_st);
        return -1;
    }
    int n_nodes=bt10_mu_collect_online_res(nodes,CFG_CLIENT_NUM);
    if(n_nodes<0){
        free(nodes); free(old_st); free(new_st);
        return -1;
    }
    if(n_nodes==0){
        unlink(BT10_MUMIMO_STATE_FILE);
        free(nodes); free(old_st); free(new_st);
        return 0;
    }
    int have_old=bt10_mu_load_state(old_st);
    snprintf(new_st->spec,sizeof(new_st->spec),"%s",spec);
    long long now_s=bt10_mu_mono_sec();
    int budget_hit=0;
    for(int i=0;i<n_nodes && new_st->count<CFG_CLIENT_NUM;i++){
        int prev_ok=0;
        long long prev_ts=0;
        int fresh=have_old && bt10_mu_entry_fresh(old_st,spec,&nodes[i],now_s,&prev_ok,&prev_ts);
        if(!force && fresh){
            struct bt10_mu_state_entry *dst=&new_st->entries[new_st->count++];
            memcpy(dst->mac,nodes[i].mac,18);
            snprintf(dst->ip_str,sizeof(dst->ip_str),"%s",nodes[i].ip_str);
            snprintf(dst->fwver,sizeof(dst->fwver),"%s",nodes[i].fwver);
            dst->ok=prev_ok;
            dst->mono_s=prev_ts;
            continue;
        }
        if(!budget_hit){
            long long now_ms=bt10_mu_mono_ms();
            if(now_ms>=start_ms && (now_ms-start_ms)>=BT10_MUMIMO_PASS_BUDGET_MS)
                budget_hit=1;
        }
        if(budget_hit){
            if(budget_skipped) (*budget_skipped)++;
            if(fresh){
                struct bt10_mu_state_entry *dst=&new_st->entries[new_st->count++];
                memcpy(dst->mac,nodes[i].mac,18);
                snprintf(dst->ip_str,sizeof(dst->ip_str),"%s",nodes[i].ip_str);
                snprintf(dst->fwver,sizeof(dst->fwver),"%s",nodes[i].fwver);
                dst->ok=prev_ok;
                dst->mono_s=prev_ts;
            }
            continue;
        }
        int applied=0;
        int rc=diag_peer_sync_mumimo(nodes[i].mac,nodes[i].ip,spec,&applied);
        struct bt10_mu_state_entry *dst=&new_st->entries[new_st->count++];
        memcpy(dst->mac,nodes[i].mac,18);
        snprintf(dst->ip_str,sizeof(dst->ip_str),"%s",nodes[i].ip_str);
        snprintf(dst->fwver,sizeof(dst->fwver),"%s",nodes[i].fwver);
        dst->ok=(rc>=0);
        dst->mono_s=bt10_mu_mono_sec();
    }
    bt10_mu_save_state(new_st);
    free(nodes);
    free(old_st);
    free(new_st);
    return 1;
}

static int bt10_sync_mumimo_worker(int force) __attribute__((noinline));
static int bt10_sync_mumimo_worker(int force)
{
    int lock_fd=open(BT10_MUMIMO_LOCK_FILE,O_CREAT|O_NOFOLLOW|O_CLOEXEC|O_RDWR,0600);
    if(lock_fd<0 || flock(lock_fd,LOCK_EX|LOCK_NB)){
        if(lock_fd>=0) close(lock_fd);
        return 0;
    }
    long long start_ms=bt10_mu_mono_ms();
    int cur_force=force;
    for(int pass=0;pass<2;pass++){
        if(unlink(BT10_MUMIMO_DIRTY_FILE)==0)
            cur_force=1;
        int budget_skipped=0;
        int pass_rc=bt10_sync_mumimo_pass(cur_force,start_ms,&budget_skipped);
        if(pass_rc<0 || budget_skipped>0){
            if(cur_force)
                bt10_mu_touch_dirty();
            break;
        }
        long long now_ms=bt10_mu_mono_ms();
        if(pass==0 && now_ms>=start_ms &&
           (now_ms-start_ms)<BT10_MUMIMO_PASS_BUDGET_MS &&
           unlink(BT10_MUMIMO_DIRTY_FILE)==0){
            cur_force=1;
            continue;
        }
        break;
    }
    close(lock_fd);
    return 0;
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
    if((argc==2 && !strcmp(argv[1],"--sync-mumimo")) ||
       (argc==3 && !strcmp(argv[1],"--sync-mumimo") && !strcmp(argv[2],"--force"))){
        umask(077);
        sigemptyset(&empty);
        sigprocmask(SIG_SETMASK,&empty,NULL);
        signal(SIGALRM,SIG_DFL);
        signal(SIGTERM,SIG_DFL);
        alarm(45);
        int sink=open("/dev/null",O_RDWR);
        if(sink>=0){
            dup2(sink,STDIN_FILENO);
            dup2(sink,STDOUT_FILENO);
            dup2(sink,STDERR_FILENO);
            if(sink>2) close(sink);
        }
        bt10_close_inherited_fds();
        return bt10_sync_mumimo_worker(argc==3);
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
