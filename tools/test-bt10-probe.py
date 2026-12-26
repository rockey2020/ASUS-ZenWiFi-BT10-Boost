"""Run the real echo parser and HTTP request handler with offline AiMesh data."""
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
#include <sys/socket.h>
#include <poll.h>
#include <time.h>
#include <arpa/inet.h>
#include <fcntl.h>
#include <unistd.h>
static int64_t tick=18000000, send_tick=-1;
static int wire=-1, queued, reads, sent;
static unsigned char reply[84];
static int clock_fake(clockid_t which,struct timespec *t) {
    assert(which==CLOCK_MONOTONIC);
    t->tv_sec=tick/1000000;
    t->tv_nsec=tick%1000000*1000;
    return 0;
}
static int socket_fake(int family,int kind,int proto) {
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
static int poll_fake(struct pollfd *events,nfds_t n,int timeout) {
    assert(n==2 && timeout>=0 && timeout<=1000);
    int r=poll(events,1,events[0].fd<0?0:5);
    assert(r>=0);
    events[1].revents=0;
    if(queued && events[1].fd>=0){
        /* seq 10 (sent==11) simulates an awake->PS transition right at send()
         * that experienced PS buffering delay (116.912 ms); it must be flagged
         * as ps_transition and NOT pollute ps_off! */
        tick+=(sent==11 || sent%2==0)?116912:3120;
        events[1].revents=POLLIN;
        r++;
    }else if(!r) tick+=timeout*1000;
    return r;
}
static ssize_t recv_fake(int fd,void *buf,size_t size,int flags) {
    assert(fd==wire && size>=sizeof(reply) && flags==0 && queued);
    memcpy(buf,reply,sizeof(reply));queued=0;
    return sizeof(reply);
}
static ssize_t send_fake(int fd,const void *buf,size_t size,int flags);
#define clock_gettime clock_fake
#define socket socket_fake
#define setsockopt bind_fake
#define connect connect_fake
#define poll(f,n,m) poll_fake(f,n,m)
#define recv recv_fake
#define send send_fake
#define BT10_WL_TEST_STUBS 1
#define main worker
#include "rc/bt10_probe.c"
#undef main
#undef clock_gettime
#undef socket
#undef setsockopt
#undef connect
#undef poll
#undef recv
#undef send
static int unsupported;
int wl_iovar_getint(char *dev,char *name,int *v){
    assert(!strcmp(dev,"wl1.1"));
    assert(!strcmp(name,"wme_apsd") || !strcmp(name,"wme_bss_disable"));
    *v=unsupported?3:!strcmp(name,"wme_apsd");
    return 0;
}
int wl_ioctl(char *dev,int cmd,void *v,int len){
    assert(!strcmp(dev,"wl1.1") && len==4);
    assert(cmd==WLC_GET_BCNPRD || cmd==WLC_GET_DTIMPRD);
    *(int *)v=cmd==WLC_GET_BCNPRD?100:1;
    return unsupported?-1:0;
}
static ssize_t send_fake(int fd,const void *buf,size_t size,int flags) {
    struct access_echo e;
    assert(fd==wire && size==sizeof(e) && size==64 && flags==0 && !queued);
    memcpy(&e,buf,size);
    assert(ntohs(e.seq)==sent && !echo_sum(&e) && e.type==8);
    reply[0]=0x45;reply[9]=IPPROTO_ICMP;
    reply[12]=192;reply[13]=168;reply[14]=8;reply[15]=6;
    e.type=0;e.sum=0;e.sum=echo_sum(&e);
    memcpy(reply+20,&e,size);
    queued=sent!=5;
    send_tick=tick;
    sent++;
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
    accept_echo(&r,&s,b,84,3000001);
    accept_echo(&r,&s,b,84,999999);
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
    accept_echo(&r,&s,b,84,1000100);
    accept_echo(&r,&s,b,84,1000200);
    assert(s.n==1 && s.ms[0]==0.1 && access_due(&r,119)==120000000);
}

static int duplicate, unit=1, authorized=1, psm=1, bss=1, aid=11, age=100;
char *nvram_get(const char *name) {
    return !strcmp(name,"lan_ipaddr")?"192.168.8.1":"255.255.255.0";
}
int wl_iovar_getbuf(char *dev,char *key,void *in,int len,void *out,int cap)
{
    sta_info_t *v=out;
    assert(!strcmp(key,"sta_info") && len==6 && cap>=(int)sizeof(*v));
    if(!duplicate && (dev[2]!='0'+unit || (dev[3] ? atoi(dev+4):0)!=bss)) return -1;
    if(wire>=0){
        reads++;
        if(tick!=send_tick){
            /* Pre-send read (or final identity check at sent==120). */
            psm=sent%2;
            tick+=sent==4?26000:500;
        } else {
            /* Post-send read_access_ps() right after send() incremented sent.
             * Inject two edge transitions: seq 10 (0->1) and seq 11 (1->0). */
            int seq=sent-1;
            send_tick=-1;
            if(seq==10) psm=1;
            else if(seq==11) psm=0;
            else psm=seq%2;
        }
    }
    v->aid=aid; v->in=age;
    v->ver=WL_STA_VER_8;v->len=sizeof(*v);
    memcpy(&v->ea,in,6);
    v->flags=WL_STA_ASSOC | WL_STA_APSD_BE | WL_STA_APSD_VO |
        (authorized?WL_STA_AUTHO:0) | (psm?WL_STA_PS:0);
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
int main(void) {
    struct sample s={0};
    struct totals a={10,8,1,2,2,{1,1}}, b={110,33,4,6,2,{1,5}};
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
    assert(!mkdir("brif",0700) && !mkdir("brif/wl1",0700) && !mkdir("brif/wl1.1",0700)
           && !mkdir("brif/wl0.1",0700) && !mkdir("brif/wl1.2",0700));
    const char *ip="192.168.8.6";
    arp("192.168.8.6 0x1 0x2 02:11:22:33:44:55 * br1\n");
    assert(!read_access(ip,&client,1));
    arp("192.168.8.6 0x1 0x0 02:11:22:33:44:55 * br0\n");
    assert(!read_access(ip,&client,1));
    arp("192.168.8.6 0x1 0x2 02:11:22:33:44:55 * br0\n");
    assert(!read_access("192.168.9.6",&client,1));
    duplicate=1;assert(!read_access(ip,&client,1));duplicate=0;
    authorized=0;assert(!read_access(ip,&client,1));authorized=1;
    assert(read_access(ip,&client,1));
    psm=0;assert(read_access(ip,&client,1));
    bss=2;assert(!read_access(ip,&client,1));bss=1;
    aid=12;assert(!read_access(ip,&client,1));aid=11;
    age=12;assert(!read_access(ip,&client,1));age=100;
    unit=0;assert(!read_access(ip,&client,1));unit=1;
    arp("192.168.8.6 0x1 0x2 02:11:22:33:44:56 * br0\n");
    assert(!read_access(ip,&client,1));
    unsupported=1;read_ap(&client);
    assert(client.bi<0 && client.dtim<0 && client.ap_wmm<0 && client.ap_apsd<0);
    unsupported=0;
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
    arp("192.168.8.6 0x1 0x2 02:11:22:33:44:55 * br0\n");
    char *args[]={"worker",mac,"192.168.8.5","192.168.8.6",NULL};
    assert(worker(4,args)==0);
    assert(sent==120 && reads==240);
    struct access_run late={.origin=tick-100001};
    struct pollfd f={open("/dev/null",O_RDONLY),POLLIN,0};
    memset(&client,0,sizeof(client));
    step_access(&late,&f,args[3]);
    assert(f.fd==-1 && !strcmp(client.reason,"error") && sent==120);
    return 0;
}
'''
with tempfile.TemporaryDirectory() as tmp:
    src=pathlib.Path(tmp)/'test.c'
    src.write_text(code)
    cc=shlex.split(os.environ.get("CC","cc"))
    libs=shlex.split(os.environ.get("PROBE_LIBS","")) or shlex.split(sp.check_output(['pkg-config','--cflags','--libs','json-c'],text=True))
    sdk=router.parents[1]/'src-rt-5.04behnd.4916/bcmdrivers/broadcom/net/wl/impl103/main'
    headers=['-I'+str(sdk/inc) for inc in ('components/wlioctl/include','components/proto/include','src/include','src/shared/bcmwifi/include')]
    sp.run([*cc,*headers,'-DWL11BE','-std=gnu99','-O2','-Wall','-Wextra','-I',str(router),str(src),*libs,'-lm','-o','test'],check=True,cwd=tmp)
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
echo "120 packets transmitted, 1 packets received, 99% packet loss"
""")
    ping.chmod(0o700)
    lines=sp.check_output([*run,'./test'],cwd=tmp,text=True).splitlines()
    ok, fail, loss, paired, *responses, denied, status=map(json.loads,lines)
    trial=json.loads((pathlib.Path(tmp)/'probe').read_text())
    assert sorted((pathlib.Path(tmp)/'targets').read_text().splitlines())==['192.168.8.5']
    assert trial['access']['reason']=='done' and trial['running']==0
    a=trial['access']
    assert trial['history'][2:4]==[3.12,None] and trial['received']==1
    assert a['history'][:6]==[3.120,116.912,3.120,116.912,3.120,None]
    assert a['ps_history'][:6]==[0,1,0,1,None,1]
    assert a['ps_transition']==2 and a['ps_history'][10] is None and a['ps_history'][11] is None
    assert a['ps_max_us']==26000 and a['ps_max_us']>25000 and len(a['ps_history'])==120
    assert (a['ap_apsd'],a['ap_wmm'],a['bi_tu'],a['dtim'],a['bss'])==(1,1,100,1,1)
    assert a['p95_us']==116912 and a['received']==119 and a['sent']==120
    assert a['ps_on']==dict(sent=59,received=58,over50=58,p95_us=116912)
    assert a['ps_off']==dict(sent=58,received=58,over50=0,p95_us=3120)
    assert paired['start_uptime']==18 and paired['history']==[None]*120
    a=paired['access']
    assert a['ps_on']['p95_us'] is None and a['ap_apsd'] is None
    for k,v in dict(reason='done',unit=1,ps=0,apsd=9,rssi_dbm=-52,samples=2,ps_samples=1,
                    sent=120,received=1,p95_us=7235,history=[None,7.235]+[None]*118).items():
        assert a[k]==v
    assert ok['access']['reason']=='unavailable' and ok['access']['unit'] is None
    assert ok['received']==119 and ok['sent']==120 and ok['history'][30] is None and 'error' not in ok
    assert (ok['p95'],ok['p99'],ok['jitter'])==(114.125,118.125,1)
    assert ok['squeeze_cpu']==[0,4] and 'squeeze_cpu' not in fail
    assert (ok['cpu'],ok['softdrops'],ok['squeeze'])==(75,3,4)
    assert fail['error']==1 and not {'cpu','softdrops','squeeze','p95','jitter'} & fail.keys()
    assert 'error' not in loss and loss['history']==[None]*120 and 'p95' not in loss
    assert [v['ok'] for v in responses]==[1,1,1,0,0,0,0,0,1,0,0,0,0,0,0]
    assert denied=={} and status['channels']==['0']*3 and status['configured'] is True
    assert status['probe']['history']==[None]*120
    assert 'strcmp(handler->pattern, "bt10_backhaul.cgi*")' in (router/'httpd/httpd.c').read_text()
    print("PASS pre-send PS cohorts, BSS readback, ICMP validation, drift limit, peer/ARP/STA authorization, roaming, PS/APSD, paired histories, percentiles, jitter, loss, invalid reports, CPU, resets, snapshots, 15 CAP requests and status")
