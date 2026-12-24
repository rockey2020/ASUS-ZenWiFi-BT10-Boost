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
#define main worker
#include "rc/bt10_probe.c"
#undef main
static int duplicate, unit=1, authorized=1, psm=1, bss=1, aid=11, age=100;
char *nvram_get(const char *name) {
    return !strcmp(name,"lan_ipaddr")?"192.168.8.1":"255.255.255.0";
}
int wl_iovar_getbuf(char *dev,char *key,void *in,int len,void *out,int cap)
{
    sta_info_t *v=out;
    assert(!strcmp(key,"sta_info") && len==6 && cap>=(int)sizeof(*v));
    if(!duplicate && (dev[2]!='0'+unit || (dev[3] ? atoi(dev+4):0)!=bss)) return -1;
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
    assert(!read_access(ip,&client));
    arp("192.168.8.6 0x1 0x0 02:11:22:33:44:55 * br0\n");
    assert(!read_access(ip,&client));
    arp("192.168.8.6 0x1 0x2 02:11:22:33:44:55 * br0\n");
    assert(!read_access("192.168.9.6",&client));
    duplicate=1;assert(!read_access(ip,&client));duplicate=0;
    authorized=0;assert(!read_access(ip,&client));authorized=1;
    assert(read_access(ip,&client));
    psm=0;assert(read_access(ip,&client));
    bss=2;assert(!read_access(ip,&client));bss=1;
    aid=12;assert(!read_access(ip,&client));aid=11;
    age=12;assert(!read_access(ip,&client));age=100;
    unit=0;assert(!read_access(ip,&client));unit=1;
    arp("192.168.8.6 0x1 0x2 02:11:22:33:44:56 * br0\n");
    assert(!read_access(ip,&client));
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
192.168.8.6) seq=3 ;;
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
    assert sorted((pathlib.Path(tmp)/'targets').read_text().splitlines())==['192.168.8.5','192.168.8.6']
    assert trial['access']['reason']=='done' and trial['running']==0
    assert trial['history'][2:4]==[3.12,None] and trial['access']['history'][2:4]==[None,3.12]
    assert trial['access']['p95_us']==3120 and trial['received']==1
    assert paired['start_uptime']==18 and paired['history']==[None]*120
    assert paired['access']==dict(reason='done',unit=1,ps=0,apsd=9,rssi_dbm=-52,samples=2,ps_samples=1,
        sent=120,received=1,p95_us=7235,history=[None,7.235]+[None]*118)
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
    print("PASS peer/ARP/STA authorization, roaming, PS/APSD, paired histories, percentiles, jitter, loss, invalid reports, CPU, resets, snapshots, 15 CAP requests and status")
