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
#include <math.h>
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
        !isfinite(value) || value<0 || value>130000 || s->seen[seq]) return;
    s->ms[seq]=value;
    s->seen[seq]=1; s->n++;
    if (s->sent<=seq) s->sent=seq+1;
}
static int compare_ms(const void *l,const void *r)
{
    double a=*(const double *)l, b=*(const double *)r;
    return (a>b)-(a<b);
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
        if(i && s->seen[i-1]) { diff+=fabs(s->ms[i]-s->ms[i-1]); pairs++; }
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
    if(!running && (!s->done || s->n!=s->reported)) fputs(",\"error\":1",out);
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
int main(int argc,char **argv)
{
    struct in_addr a;
    char mac[18];
    if(argc!=3 || !bt10_probe_mac(argv[1],mac) || inet_pton(AF_INET,argv[2],&a)!=1 ||
       !bt10_private_ip(ntohl(a.s_addr))) return 2;
    umask(077);
    int lock=open(BT10_PROBE_LOCK,O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW,0600);
    if(lock<0 || flock(lock,LOCK_EX|LOCK_NB)) return 3;
    int p[2];
    if(pipe(p)) return 4;
    signal(SIGCHLD,SIG_DFL);
    pid_t pid=fork();
    if(pid<0) return 5;
    if(!pid) {
        close(p[0]);
        if(dup2(p[1],STDOUT_FILENO)<0) _exit(126);
        if(p[1]!=STDOUT_FILENO) close(p[1]);
        execl("/bin/ping","ping","-4","-I","br0","-c","120","-W","2",argv[2],(char *)NULL);
        _exit(127);
    }
    close(p[1]);
    struct sample s={0};
    struct totals start=read_totals();
    long begin=seconds_now(), last=begin;
    publish(mac,&s,1,start);
    struct pollfd f={p[0],POLLIN,0};
    char line[512], data[1024];
    int end=0; size_t used=0;
    while(seconds_now()-begin<130) {
        int r=poll(&f,1,1000);
        if(r<0 && errno==EINTR) continue;
        if(r<0) break;
        if(r) {
            ssize_t n=read(p[0],data,sizeof(data));
            if(n<0 && errno==EINTR) continue;
            if(n<=0){end=n==0;break;}
            for(ssize_t i=0;i<n;i++) {
                if(data[i]=='\n') {
                    line[used]=0;parse_echo(&s,line);used=0;
                } else if(used<sizeof(line)-1) line[used++]=data[i];
            }
        }
        long now=seconds_now();
        if(now-last>=2){publish(mac,&s,1,start);last=now;}
    }
    close(p[0]);
    if(!end) kill(pid,SIGKILL);
    while(waitpid(pid,NULL,0)<0 && errno==EINTR) {}
    publish(mac,&s,0,start);
    return !s.done;
}
#endif
