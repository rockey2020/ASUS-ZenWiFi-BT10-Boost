/* The production TLS implementation runs on both sides of a private socketpair.
 * No LAN traffic, no real mesh credentials and no wireless devices. */
#include <assert.h>
#include <sys/wait.h>
#include "rc/bt10_diag_peer.c"
static char group[34]="unit-test";
static char testkey[68]="fixture-not-a-router-credential";
static char node[18]="02:AA:BB:CC:DD:00";
static int kind;
enum { OK, PARTIAL, BAD_SECRET, BAD_MAC, ROTATED, BAD_SOURCE, EMPTY_REPLY, LONG_REPLY, NUL_REPLY, BAD_ID, STALL, WRONG_ROLE, LIMIT, CHANGED_IP, SLOW_SEND };
_Static_assert(D_REPLY_MS == 9000, "CAP/RE reply timeout alignment");
uint32_t diag_peer_table_cap(const char *m){ (void)m;return 0; }
char *get_lan_hwaddr(void){ return node; }
int nvram_set(const char *k,const char *v){ (void)k;(void)v;abort(); }
int nvram_commit(void){ abort(); }
int notify_rc(const char *ev){ (void)ev;abort(); }
char *nvram_get(const char *name)
{
    if(!strcmp(name,"cfg_group")) return group;
    if(!strcmp(name,"cfg_key")) return testkey;
    if(!strcmp(name,"cfg_masterip")) return kind==CHANGED_IP?"192.168.8.9":"192.168.8.1";
    if(!strcmp(name,"re_mode")) return kind==WRONG_ROLE?"0":"1";
    assert(!strcmp(name,"no_service"));
    return "";
}
int diag_peer_sample(const char *mac,char *buf)
{
    assert(!strcmp(mac,node));
    assert(kind!=BAD_SECRET && kind!=BAD_MAC);
    if(kind==ROTATED) testkey[0]='!';
    if(kind==LIMIT || kind==SLOW_SEND){memset(buf,'x',DIAG_RE_LIMIT);return 0;}
    strcpy(buf,"source=RE\nRE_BHD up\n");
    return kind==PARTIAL;
}
static void fake_response(struct diag_peer *p)
{
    char h[D_REQ+5]={0},msg[]="X\0Y";
    uint32_t n=htonl(kind==EMPTY_REPLY?0:kind==LONG_REPLY?DIAG_RE_LIMIT+1:3);
    long long end=d_now()+3000;
    assert(d_tls(p,1,end) && d_io(p,0,h,D_REQ,end));
    if(kind==BAD_ID) h[16]='1';
    memcpy(h+D_REQ+1,&n,sizeof(n));
    assert(d_io(p,1,h,sizeof(h),end));
    if(kind==NUL_REPLY) assert(d_io(p,1,msg,3,end));
}
static void check(int mode)
{
    kind=mode;
    int f[2],status;
    assert(!socketpair(AF_UNIX,SOCK_STREAM|SOCK_NONBLOCK,0,f));
    if(mode==SLOW_SEND){
        int small=4096;
        setsockopt(f[0],SOL_SOCKET,SO_RCVBUF,&small,sizeof(small));
        setsockopt(f[1],SOL_SOCKET,SO_SNDBUF,&small,sizeof(small));
    }
    struct diag_peer p={.addr=inet_addr("192.168.8.1")};
    strcpy(p.mac,node);
    assert(d_key(node,p.secret));
    pid_t pid=fork();
    assert(pid>=0);
    if(!pid){
        close(f[0]);p.fd=f[1];
        if(mode==BAD_SECRET) p.secret[0]^=1;
        if(mode==STALL) usleep(160000);
        else if(mode>=EMPTY_REPLY && mode<=BAD_ID) fake_response(&p);
        else {
            if(mode==BAD_SOURCE) p.addr=inet_addr("192.168.8.10");
            int sent=d_serve(&p);
            assert(sent==(mode==OK || mode==PARTIAL || mode==LIMIT || mode==SLOW_SEND));
        }
        d_close(&p);
        _exit(0);
    }
    close(f[1]);p.fd=f[0];
    long long until=d_now()+(mode==STALL?60:4500);
    int tls=d_tls(&p,0,until);
    assert(tls==(mode!=BAD_SECRET && mode!=STALL));
    if(tls){
        char *reply=calloc(1,DIAG_RE_LIMIT+1);
        const char *why=NULL;
        char mac[D_REQ];
        strcpy(mac,node);
        if(mode==BAD_MAC) mac[16]='1';
        assert(d_io(&p,1,mac,D_REQ,until));
        if(mode==SLOW_SEND) usleep(3200000);
        int rc=d_recv(&p,reply,&why);
        if(mode==OK || mode==PARTIAL) assert(rc==mode && !strcmp(reply,"source=RE\nRE_BHD up\n"));
        else if(mode==LIMIT || mode==SLOW_SEND) assert(!rc && strlen(reply)==DIAG_RE_LIMIT);
        else assert(rc<0 && why);
        free(reply);
    }
    d_close(&p);
    assert(waitpid(pid,&status,0)==pid && WIFEXITED(status) && !WEXITSTATUS(status));
}
int main(void)
{
    signal(SIGPIPE,SIG_IGN);
    alarm(40);
    unsigned char a[D_SIZE],b[D_SIZE];
    assert(d_key(node,a));
    assert(d_key("02:AA:BB:CC:DD:02",b) && memcmp(a,b,sizeof(a)));
    for(int i=0;i<=SLOW_SEND;i++) check(i);
    group[0]=0;
    assert(!d_key(node,a));
    strcpy(group,"test");
    memset(testkey,'x',sizeof(testkey)-1);testkey[32]=0;
    assert(!d_key(node,a));
    testkey[0]=0;
    assert(!d_key(node,a));
    puts("PASS paired TLS 1.3, node identity, key mismatch/rotation, timeout, role/IP change, invalid frames and 104 KiB limit");
}
