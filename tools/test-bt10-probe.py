"""Run the real echo parser and HTTP request handler with offline AiMesh data."""
import json, os, pathlib, shlex, subprocess as sp, tempfile
router = pathlib.Path(__file__).resolve().parents[1]/'asuswrt/release/src/router'
code = r'''
#define BT10_PROBE_TEST
#include "shared/bt10_probe.h"
#include <assert.h>
#include <json.h>
#undef BT10_PROBE_LOCK
#undef BT10_PROBE_FILE
#define BT10_PROBE_LOCK "lock"
#define BT10_PROBE_FILE "probe"
#include "rc/bt10_probe.c"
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
       && !strcmp(v[2],"192.168.8.5") && !v[3] && !lock_count);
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
    struct totals a={10,8,1,2,1}, b={110,33,4,6,1};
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
    return 0;
}
'''
with tempfile.TemporaryDirectory() as tmp:
    src=pathlib.Path(tmp)/'test.c'
    src.write_text(code)
    cc=shlex.split(os.environ.get("CC","cc"))
    libs=shlex.split(os.environ.get("PROBE_LIBS","")) or shlex.split(sp.check_output(['pkg-config','--cflags','--libs','json-c'],text=True))
    sp.run([*cc,'-std=gnu99','-O2','-Wall','-Wextra','-I',str(router),str(src),*libs,'-lm','-o','test'],check=True,cwd=tmp)
    run=shlex.split(os.environ.get("PROBE_RUN",""))
    lines=sp.check_output([*run,'./test'],cwd=tmp,text=True).splitlines()
    ok, fail, loss, *responses, denied, status=map(json.loads,lines)
    assert ok['received']==119 and ok['sent']==120 and ok['history'][30] is None and 'error' not in ok
    assert (ok['p95'],ok['p99'],ok['jitter'])==(114.125,118.125,1)
    assert (ok['cpu'],ok['softdrops'],ok['squeeze'])==(75,3,4)
    assert fail['error']==1 and not {'cpu','softdrops','squeeze','p95','jitter'} & fail.keys()
    assert 'error' not in loss and loss['history']==[None]*120 and 'p95' not in loss
    assert [v['ok'] for v in responses]==[1,0,0,0,0,0,1,0,0,0,0,0,0]
    assert denied=={} and status['channels']==['0']*3 and status['configured'] is True
    assert status['probe']['history']==[None]*120
    assert 'strcmp(handler->pattern, "bt10_backhaul.cgi*")' in (router/'httpd/httpd.c').read_text()
    print("PASS percentiles, jitter, loss, invalid reports, CPU, resets, snapshots, 13 CAP requests and status")
