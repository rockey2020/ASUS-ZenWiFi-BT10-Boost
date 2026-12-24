/* On-demand AiMesh echo sampler. Only httpd chooses a peer from the CAP table.
 * No shell, DNS, persistent state or transmit-side configuration changes. */
#define _GNU_SOURCE
#include <sys/types.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <sys/sysinfo.h>
#include <arpa/inet.h>
#include <poll.h>
#include <errno.h>
#include <stdlib.h>
#include <stdio.h>
#include <stddef.h>
#include <string.h>
#include <signal.h>
#include <ctype.h>
#include <unistd.h>
#include <fcntl.h>
#include <time.h>
#include "../shared/bt10_probe.h"
#define COUNT 120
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
};

static long seconds_now(void)
{
    struct timespec ts;
    return clock_gettime(CLOCK_MONOTONIC, &ts) ? 0 : ts.tv_sec;
}
static struct totals read_totals(void)
{
    struct totals t={0};
    unsigned long long a,b,c,d,e,f,g,h;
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
        char row[512];
        unsigned drop, squeeze;
        while(fgets(row,sizeof(row),in))
            if(sscanf(row,"%*x %x %x",&drop,&squeeze)==2){
                if(t.softnet<4) t.squeeze_cpu[t.softnet]=squeeze;
                t.drops+=drop; t.squeeze+=squeeze; t.softnet++;
            }
        fclose(in);
    }
    return t;
}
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
extern char *nvram_get(const char *);
extern int wl_iovar_getbuf(char *,char *,void *,int,void *,int);
#ifndef BT10_PROBE_ARP
#define BT10_PROBE_ARP "/proc/net/arp"
#endif
#ifndef BT10_PROBE_BRIF
#define BT10_PROBE_BRIF "/sys/class/net/br0/brif/"
#endif
struct access_path {
    struct sample echo;
    const char *reason;
    char ea[18];
    int unit, ps, apsd, rssi;
    unsigned samples, ps_samples, aid, age, bss;
};
static struct access_path client;
static long started;

static int read_access(const char *ip, struct access_path *p)
{
    struct in_addr addr, lan, mask;
    const char *value;
    char row[256], local[16], dev[16], hw[32], ea[18];
    unsigned flags, type, aid=0, age=0, bss=0;
    unsigned char expected[6];
    int unit=-1, power=0, delivery=0, signal=0, hits=0, i;
    FILE *fp;

    if (!ip || inet_pton(AF_INET,ip,&addr)!=1 ||
        !(value=nvram_get("lan_ipaddr")) || inet_pton(AF_INET,value,&lan)!=1 ||
        !(value=nvram_get("lan_netmask")) || inet_pton(AF_INET,value,&mask)!=1 ||
        !bt10_on_lan(ntohl(addr.s_addr),ntohl(lan.s_addr),ntohl(mask.s_addr))) return 0;
    fp=fopen(BT10_PROBE_ARP,"r");
    if(!fp) return 0;
    while(fgets(row,sizeof(row),fp)) {
        if(sscanf(row,"%15s %x %x %31s %*s %15s",local,&type,&flags,hw,dev)!=5 ||
           strcmp(ip,local) || strcmp(dev,"br0")) continue;
        if(type!=1 || !(flags&2) || !bt10_probe_mac(hw,ea)) {hits=0;break;}
        hits++;
    }
    fclose(fp);
    if(hits!=1 || (p->samples && strcmp(p->ea,ea))) return 0;
    for(i=0;i<6;i++) expected[i]=(unsigned char)strtoul(ea+3*i,NULL,16);
    /* Include main-LAN virtual APs. Ignore guest bridges and WDS.
     * Query just the confirmed ARP peer. Keep the search bounded. */
    for(i=0;i<3;i++) for(unsigned b=0;b<=15;b++) {
        char iface[16], member[128];
        union {sta_info_t sta; unsigned char bytes[2048];} result={0};
        const sta_info_t *s=&result.sta;
        unsigned required=WL_STA_ASSOC|WL_STA_AUTHO;
        if(b) snprintf(iface,sizeof(iface),"wl%d.%u",i,b);
        else snprintf(iface,sizeof(iface),"wl%d",i);
        snprintf(member,sizeof(member),BT10_PROBE_BRIF "%s",iface);
        if(access(member,F_OK)) continue;
        if(wl_iovar_getbuf(iface,"sta_info",expected,6,&result,sizeof(result)) ||
           s->ver!=WL_STA_VER_8 || s->len<offsetof(sta_info_t,tx_pkts_fw_total) ||
           s->len>sizeof(result) || memcmp(&s->ea,expected,6) ||
           (s->flags&required)!=required || (s->flags&WL_STA_WDS)) continue;
        aid=s->aid&0x3fff;
        age=s->in;
        bss=b;
        if(!aid || unit>=0 || (p->samples && (p->unit!=i || p->bss!=bss ||
           p->aid!=aid || age<p->age))) return 0;
        unit=i;
        power=!!(s->flags&WL_STA_PS);
        delivery=(s->flags& (WL_STA_APSD_BE|WL_STA_APSD_BK|WL_STA_APSD_VI|WL_STA_APSD_VO))/WL_STA_APSD_BE;
        if(s->len>offsetof(sta_info_t,srssi) && s->srssi<0 && s->srssi>-127) signal=s->srssi;
    }
    if(unit<0) return 0;
    memcpy(p->ea,ea,sizeof(ea));
    p->aid=aid;p->age=age;p->bss=bss;
    p->unit=unit;p->ps=power;p->apsd=delivery;p->rssi=signal;
    p->samples++;p->ps_samples+=power;
    return 1;
}

static void emit_access(FILE *out,const struct access_path *p)
{
    const struct sample *s=&p->echo;
    double sorted[COUNT];
    unsigned n=0,i;
    fprintf(out,",\"start_uptime\":%ld,\"access\":{\"reason\":\"%s\",\"samples\":%u,"
            "\"ps_samples\":%u,",started,p->reason?p->reason:"unavailable",p->samples,p->ps_samples);
    if(p->samples) fprintf(out,"\"unit\":%d,\"ps\":%d,\"apsd\":%d,",p->unit,p->ps,p->apsd);
    else fputs("\"unit\":null,\"ps\":null,\"apsd\":null,",out);
    if(p->rssi) fprintf(out,"\"rssi_dbm\":%d,",p->rssi);
    else fputs("\"rssi_dbm\":null,",out);
    fprintf(out,"\"sent\":%u,\"received\":%u,\"history\":[",s->sent,s->n);
    for(i=0;i<s->sent;i++) {
        if(i) fputc(',',out);
        if(!s->seen[i]) { fputs("null",out); continue; }
        sorted[n++]=s->ms[i];
        fprintf(out,"%.3f",s->ms[i]);
    }
    fputs("],\"p95_us\":",out);
    if(n) {
        qsort(sorted,n,sizeof(double),compare_ms);
        fprintf(out,"%.0f",sorted[(95*n-1)/100]*1000);
    } else fputs("null",out);
    fputc('}',out);
}

static void emit(FILE *out,const char *mac,const struct sample *s,int running,
                 struct totals start,struct totals now)
{
    double sorted[COUNT], diff=0;
    unsigned n=0, i, pairs=0;
    fprintf(out,"{\"mac\":\"%s\",\"uptime\":%ld,\"running\":%d,\"sent\":%u,\"received\":%u,"
                "\"accel\":%d,\"history\":[",mac,seconds_now(),running,s->sent,s->n,
            !access("/sys/module/archer",F_OK) || !access("/sys/module/pktflow",F_OK));
    for(i=0;i<s->sent;i++) {
        if(i) fputc(',',out);
        if (!s->seen[i]) { fputs("null",out); continue; }
        sorted[n++]=s->ms[i];
        fprintf(out,"%.3f",s->ms[i]);
        if(i && s->seen[i-1]) { diff+=__builtin_fabs(s->ms[i]-s->ms[i-1]); pairs++; }
    }
    fputc(']',out);
    if(n) {
        qsort(sorted,n,sizeof(double),compare_ms);
        fprintf(out,",\"p95\":%.3f,\"p99\":%.3f",sorted[(95*n-1)/100],sorted[(99*n-1)/100]);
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
    }
    if(!running && (!s->done || s->n!=s->reported)) fputs(",\"error\":1",out);
    emit_access(out,&client);
    fputs("}\n",out);
}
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
static void stop_ping(struct stream *s,struct pollfd *f,int cancel)
{
    if(f->fd<0) return;
    close(f->fd);
    f->fd=-1;
    if(cancel) kill(s->pid,SIGKILL);
    while(waitpid(s->pid,NULL,0)<0 && errno==EINTR) {}
}
static void collect(struct stream *s,struct pollfd *f)
{
    char data[1024];
    ssize_t n=read(f->fd,data,sizeof(data));
    if(n<0 && errno==EINTR) return;
    if(n<=0){stop_ping(s,f,n<0);return;}
    for(ssize_t i=0;i<n;i++) {
        if(data[i]=='\n') {
            s->line[s->used]=0;
            parse_echo(s->sample,s->line);
            s->used=0;
        } else if(s->used<sizeof(s->line)-1) s->line[s->used++]=data[i];
    }
}
int main(int argc,char **argv)
{
    struct in_addr a;
    char mac[18];
    struct stream streams[2]={0};
    struct pollfd f[2]={{-1,0,0},{-1,0,0}};
    struct sample node={0};
    struct totals start;
    long last;
    if((argc!=3 && argc!=4) || !bt10_probe_mac(argv[1],mac) || inet_pton(AF_INET,argv[2],&a)!=1 ||
       !bt10_private_ip(ntohl(a.s_addr))) return 2;
    umask(077);
    int lock=open(BT10_PROBE_LOCK,O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW,0600);
    if(lock<0 || flock(lock,LOCK_EX|LOCK_NB)) return 3;
    signal(SIGCHLD,SIG_DFL);
    if(argc==4 && (strcmp(argv[2],argv[3])==0 || !read_access(argv[3],&client)))
        client.reason="unverified";
    start=read_totals();
    started=last=seconds_now();
    if(!launch_ping(&streams[0],&f[0],argv[2],&node)) return 4;
    if(client.samples)
        client.reason=launch_ping(&streams[1],&f[1],argv[3],&client.echo)?"running":"error";
    publish(mac,&node,1,start);
    /* Start both BusyBox samplers back to back. Each owns its sequence
     * space. A missing or roaming client must never cancel the node test. */
    while((f[0].fd>=0 || f[1].fd>=0) && seconds_now()-started<130) {
        int r=poll(f,2,1000);
        if(r<0 && errno==EINTR) continue;
        if(r<0) break;
        for(int i=0;i<2;i++) if(f[i].fd>=0 && f[i].revents) collect(&streams[i],&f[i]);
        long now=seconds_now();
        if(now-last>=2) {
            if(f[1].fd>=0 && !read_access(argv[3],&client)) {
                stop_ping(&streams[1],&f[1],1);
                client.reason="changed";
            }
            publish(mac,&node,1,start);
            last=now;
        }
    }
    for(int i=0;i<2;i++) stop_ping(&streams[i],&f[i],1);
    if(client.samples && !strcmp(client.reason,"running"))
        client.reason=!read_access(argv[3],&client)?"changed":
            client.echo.done && client.echo.n==client.echo.reported?"done":"error";
    publish(mac,&node,0,start);
    return !node.done || node.n!=node.reported;
}
#endif
