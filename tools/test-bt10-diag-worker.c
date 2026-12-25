/* Exercise the actual collector with per-test files, the radio test driver
 * and synthetic cfg_server records. Never use real device state. */
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/shm.h>
#include <sys/sysinfo.h>
#include <sys/types.h>
#include <sys/utsname.h>
#include <unistd.h>
#include <time.h>
#include <fcntl.h>
#include <assert.h>
#include <stdarg.h>
#include <dirent.h>
#include <json.h>
#include "cfg_mnt/cfg_slavelist.h"
#include "rc/bt10_diag_radio.h"
#define nvram_get mock_nvram
#define wl_ioctl mock_ioctl
#define wl_iovar_getbuf mock_iovar
#define main radio_suite
#include "test-bt10-diag-radio.c"
#undef main
#undef nvram_get
#undef wl_ioctl
#undef wl_iovar_getbuf

static long sec=1000;
static int offline, remote_replaced, sleep_count, zero_cca_ts;
static CM_CLIENT_TABLE table;
static const char *file_path(const char *path)
{
    if(!strcmp(path,"/var/run/bt10-diag.lock")) return "lock";
    if(!strcmp(path,"/tmp/bt10-diag.json")) return "job";
    if(!strcmp(path,"/var/lock/cfg_mnt.lock")) return "cfg";
    if(!strcmp(path,"/tmp/bt10-backhaul.json")) return "probe";
    if(!strcmp(path,"/var/run/bt10-backhaul-qos.status")) return "qos";
    if(!strcmp(path,"/tmp/bt10-smarthaul.json")) return "smart";
    if(!strcmp(path,"/proc/net/arp")) return "arp";
    if(!strcmp(path,"/proc/stat")) return "cpu";
    if(!strcmp(path,"/proc/net/softnet_stat")) return "softnet";
    if(!strcmp(path,"/proc/interrupts")) return "interrupts";
    if(!strcmp(path,"/proc/sys/net/core/netdev_budget")) return "netdev_budget";
    if(!strcmp(path,"/proc/sys/net/core/netdev_budget_usecs")) return "netdev_budget_usecs";
    if(!strcmp(path,"/dev/null")) return path;
    return "missing";
}
static int fake_open(const char *p,int flags,...){return open(file_path(p),flags,0600);}
static FILE *fake_fopen(const char *p,const char *mode){assert(!strcmp(mode,"r")||!strcmp(mode,"rb"));return fopen(file_path(p),mode);}
static int fake_fstat(int fd,struct stat *st){int e=fstat(fd,st);if(!e)st->st_uid=0;return e;}
static int fake_lstat(const char *s,struct stat *st){return lstat(file_path(s),st);}
static int fake_rename(const char *a,const char *b){return rename(a,file_path(b));}
static int fake_mkstemp(char *p){assert(!strcmp(p,"/tmp/bt10-diag.json.XXXXXX"));strcpy(p,"tmp.XXXXXX");return mkstemp(p);}
static int fake_unlink(const char *p){return unlink(!strncmp(p,"tmp.",4)?p:file_path(p));}
static int fake_access(const char *p,int mode){assert(mode==F_OK);return strcmp(p,"/sys/class/net/br0/brif/wl0.1")?-1:0;}
static int fake_sysinfo(struct sysinfo *info){memset(info,0,sizeof(*info));info->uptime=sec;return 0;}
static int fake_clock(clockid_t id,struct timespec *v){assert(id==CLOCK_MONOTONIC);v->tv_sec=sec;v->tv_nsec=0;return 0;}
static int fake_shmget(key_t k,size_t size,int flags){assert(k==KEY_SHM_CFG&&size==sizeof(table)&&!flags);return 7;}
static int fake_shmctl(int id,int cmd,struct shmid_ds *st){assert(id==7&&cmd==IPC_STAT);st->shm_segsz=sizeof(table);return 0;}
static void *fake_shmat(int id,void *addr,int flags){assert(id==7&&!addr&&flags==SHM_RDONLY);return &table;}
static int fake_shmdt(void *ptr){assert(ptr==&table);return 0;}
static unsigned fake_sleep(unsigned s)
{
    assert(s==3);sec+=s;sleep_count++;
    calls=map_gets=0;
    memset(queries,0,sizeof(queries));
    memset(sta_reads,0,sizeof(sta_reads));
    if(offline) table.count=1;
    if(remote_replaced && sleep_count==1){
        FILE *f=fopen("other","w");assert(f);fputs("other",f);fclose(f);
        assert(!rename("other","job"));
    }
    return 0;
}
char *nvram_get(const char *name)
{
    if(!strcmp(name,"mlo_map") || !strcmp(name,"re_mode")) return mock_nvram(name);
    if(!strcmp(name,"extendno")) return "diag-test";
    if(strstr(name,"password") || strstr(name,"psk") || strstr(name,"ssid")) return "SECRET";
    return NULL;
}
int wl_iovar_getint(char *d,char *name,int *v){(void)d;(void)name;*v=1;return 0;}
int wl_ioctl(char *d,int cmd,void *v,int n)
{
    if(cmd==WLC_GET_PHY_NOISE || cmd==WLC_GET_BCNPRD || cmd==WLC_GET_DTIMPRD){
        *(int *)v=cmd==WLC_GET_PHY_NOISE?-90:cmd==WLC_GET_BCNPRD?100:1; return 0;
    }
    return mock_ioctl(d,cmd,v,n);
}
int wl_iovar_getbuf(char *d,char *k,void *in,int size,void *out,int len)
{
    if(!strcmp(k,"chanim_stats")){
        wl_chanim_stats_t *r=out;
        r->buflen=sizeof(*r);r->count=1;r->version=4;
        r->stats[0].timestamp=zero_cca_ts?0:1;r->stats[0].acc_ms=100;r->stats[0].bgnoise=-89;
        return 0;
    }
    int rc=0;
    if(!strcmp(d,"wl0.1")){
        assert(!strcmp(k,"sta_info"));
        sta_info_t *v=out;
        v->ver=8;v->len=sizeof(*v);v->flags=WL_STA_ASSOC|WL_STA_AUTHO|WL_STA_SCBSTATS;
        v->aid=7;memcpy(&v->ea,in,6);
    }else rc=mock_iovar(d,k,in,size,out,len);
    if(!rc && !strcmp(k,"sta_info")){
        sta_info_t *v=out;
        v->tx_ucast_bytes=sec*125000;
        v->rx_ucast_bytes=sec*1000;
        v->tx_pkts_total=sec*20;
        v->tx_pkts_retries=sec*5;
        v->in=sec;
    }
    return rc;
}
#define open fake_open
#define fopen fake_fopen
#define fstat fake_fstat
#define lstat fake_lstat
#define rename fake_rename
#define mkstemp fake_mkstemp
#define unlink fake_unlink
#define access fake_access
#define clock_gettime fake_clock
#define sysinfo(i) fake_sysinfo(i)
#define shmget fake_shmget
#define shmat fake_shmat
#define shmdt fake_shmdt
#define shmctl fake_shmctl
#define sleep fake_sleep
#define main diag_suite
#include "rc/bt10_diag.c"
#undef main
#undef fopen
#undef open
#undef access
/* Transport has independent socket and TLS tests. Only stub the handoff. */
static int peer_failure;
struct diag_peer {int running;};
static struct diag_peer peer_stub;
struct diag_peer *diag_peer_start(const char *node,uint32_t addr,const char **reason)
{
    assert(!strcmp(node,"02:AA:BB:CC:DD:00") && addr && !peer_stub.running);
    if(peer_failure){*reason="peer_authentication_failed";return NULL;}
    peer_stub.running=1;
    return &peer_stub;
}
int diag_peer_finish(struct diag_peer *p,char *buf,const char **reason)
{
    assert(p==&peer_stub && p->running);
    p->running=0;
    if(!buf) return -1;
    *reason="ok";
    strcpy(buf,"source=RE node=02:AA:BB:CC:DD:00\n");
    return 0;
}
int diag_peer_daemon(void){ abort(); }
static void write_sample(const char *p,const char *body){
    FILE *f=fopen(p,"w");assert(f);fputs(body,f);assert(!fclose(f));assert(!chmod(p,0600));
}
static const char mac[]="02:AA:BB:CC:DD:00",job[]="1234567890abcdef1234567890abcdef";
static void reset_case(void)
{
    sec=1000;which=ZERO;calls=map_gets=0;offline=remote_replaced=sleep_count=0;
    memset(queries,0,sizeof(queries));memset(sta_reads,0,sizeof(sta_reads));
    memset(&table,0,sizeof(table));
    memcpy(table.ipAddr[1],(unsigned char[]){192,168,8,5},4);
    table.count=2;table.reportStartTime[1]=990;table.level[1]=1;table.activePath[1]=512;
    memcpy(table.sta6g[1],candidate(0).octet,6);
    memcpy(table.realMacAddr[1],candidate(2).octet,6);
    write_sample("cfg","");
    write_sample("arp","192.168.8.10 0x1 0x2 02:12:34:56:78:01 * br0\n");
    write_sample("probe","{\"mac\":\"02:AA:BB:CC:DD:00\",\"uptime\":998,\"history\":[5.5,null],\"access\":{\"ps_history\":[0,1]}}");
    write_sample("cpu","cpu 1 2 3 4 5 6 7 8\n");
    write_sample("softnet","00000100 00000001 00000002\n");
    write_sample("netdev_budget","300\n");
    write_sample("netdev_budget_usecs","2000\n");
    write_sample("interrupts",
        "           CPU0       CPU1       CPU2       CPU3\n"
        " 32:          1          2          3          4     GICv2  wl0\n"
        " 33:         10         20         30         40     GICv2  dhd0\n"
        " 34:         50         60         70         80     GICv2  crossbow_socket\n"
        " 35:         90        100        110        120     GICv2  archer_cpu\n"
        " 36:        999          0          0          0     GICv2  bowl_timer\n");
    write_sample("smart","{\"uptime\":999,\"enabled\":1,\"nodes\":[{\"mac\":\"02:AA:BB:CC:DD:EE\",\"secret\":\"SECRET\"},{\"mac\":\"02:AA:BB:CC:DD:00\",\"mld\":\"02:AA:BB:CC:DD:09\",\"reason\":\"msi_conflict\"}]}");
    write_sample("qos","uptime_ms=1000000 ports=1\nnode mac=02aabbccddee reason=SECRET\nnode mac=02aabbccdd00 reason=mlo detail=msi_conflict\ndown dev=wds0.1 links=3 group=d02aabbccdd00-02aabbccdd09-7 state=warming\n");
}
static void check_case(const char *state,const char *must,const char *exclude)
{
    assert(collect(mac,job,"192.168.8.10"));
    json_object *o=bt10_diag_read();
    assert(o && !strcmp(value(o,"state"),state));
    const char *s=value(o,"report");
    assert(*s && strstr(s,must) && !strstr(s,exclude) && !strstr(s,"SECRET"));
    if(!strcmp(state,"done")){
        assert(strstr(s,"=== sample 3/3") && strstr(s,"ACCESS source=http_peer unit=0 bss=1"));
        assert(strstr(s,"SELECT u=2") && strstr(s,"peer_class=zero") && strstr(s,"history_unit=ms"));
        assert(strstr(s,"BHD node mac=") && strstr(s,"BHD down dev=") && strstr(s,"retry_pct=20.000"));
        assert(strstr(s,"tx_mbps=1.000000") && strstr(s,"SOFTNET_DELTA") && strstr(s,"bgnoise=-89"));
        if(getenv("BT10_EXAMPLE")) puts(s);
    }
    json_object_put(o);
}

static void expect_delta(struct delta *old,const sta_info_t *v,int unit,int id,const char *body)
{
    char line[512],expected[512];
    FILE *out=fmemopen(line,sizeof(line),"w");
    assert(out);
    delta(out,"backhaul",unit,id,old,v);
    assert(!fclose(out));
    snprintf(expected,sizeof(expected),"DELTA path=backhaul unit=%d %s\n",unit,body);
    assert(!strcmp(line,expected));
}

static void check_deltas(void)
{
    const char reset[]="baseline=new_or_reset",missing[]="unavailable=identity_or_counters";
    sta_info_t first={0},next;
    struct delta base={0},old;
    sec=1000;
    first.len=sizeof(first);
    first.flags=WL_STA_ASSOC|WL_STA_AUTHO|WL_STA_SCBSTATS;
    first.ea=candidate(1);
    first.peer_mld=bdr.mld=candidate(0);
    first.aid=0xc02b;first.in=40;
    first.tx_ucast_bytes=(1ULL<<33)+100;
    first.rx_ucast_bytes=(1ULL<<34)+200;
    first.tx_pkts_total=100;first.tx_pkts_retries=30;
    first.tx_pkts_retry_exhausted=3;first.rx_ucast_pkts=70;
    expect_delta(&base,&first,1,2,reset);

    /* High AID bits are flags. The 32nd attempt enables a percentage,
     * with exhausted frames included in the denominator. */
    next=first;next.aid=43;next.in+=3;
    next.tx_ucast_bytes+=375000;next.rx_ucast_bytes+=187500;
    next.tx_pkts_total+=22;next.tx_pkts_retries+=8;
    next.tx_pkts_retry_exhausted+=2;next.rx_ucast_pkts+=50;
    sec+=3;old=base;
    expect_delta(&old,&next,1,2,"dt_ms=3000 tx_bytes=375000 rx_bytes=187500 tx_mbps=1.000000 rx_mbps=0.500000 "
        "tx_success=22 tx_retries=8 tx_exhausted=2 rx_packets=50 retry_pct=25.000");
    old=base;next.tx_pkts_total--;
    expect_delta(&old,&next,1,2,"dt_ms=3000 tx_bytes=375000 rx_bytes=187500 tx_mbps=1.000000 rx_mbps=0.500000 "
        "tx_success=21 tx_retries=8 tx_exhausted=2 rx_packets=50 retry_pct=insufficient_sample");
    next.tx_pkts_total++;

    /* Each counter must reject a rollback on its own. No stale window
     * survives a new association, link ID, radio or peer. */
    for(int i=0;i<12;i++){
        sta_info_t v=next;
        int unit=1,id=2;
        old=base;
        switch(i){
        case 0: v.tx_ucast_bytes=first.tx_ucast_bytes-1;break;
        case 1: v.rx_ucast_bytes=first.rx_ucast_bytes-1;break;
        case 2: v.tx_pkts_total=first.tx_pkts_total-1;break;
        case 3: v.tx_pkts_retries=first.tx_pkts_retries-1;break;
        case 4: v.tx_pkts_retry_exhausted=first.tx_pkts_retry_exhausted-1;break;
        case 5: v.rx_ucast_pkts=first.rx_ucast_pkts-1;break;
        case 6: v.in=first.in-1;break;
        case 7: v.aid++;break;
        case 8: v.ea=key(44);break;
        case 9: v.peer_mld=bdr.mld=key(45);break;
        case 10: unit=2;break;
        case 11: id=1;break;
        }
        expect_delta(&old,&v,unit,id,reset);
        sec+=3;
        expect_delta(&old,&v,unit,id,"dt_ms=3000 tx_bytes=0 rx_bytes=0 tx_mbps=0.000000 rx_mbps=0.000000 "
            "tx_success=0 tx_retries=0 tx_exhausted=0 rx_packets=0 retry_pct=insufficient_sample");
        sec-=3;bdr.mld=first.peer_mld;
    }
    for(int i=0;i<6;i++){
        sta_info_t v=next;
        old=base;
        switch(i){
        case 0: v.aid=0xc000;break;
        case 1: v.peer_mld=key(46);break;
        case 2: v.flags&=~WL_STA_AUTHO;break;
        case 3: v.flags&=~WL_STA_SCBSTATS;break;
        case 4: v.len=offsetof(sta_info_t,peer_mld);break;
        case 5: v.flags&=~WL_STA_ASSOC;break;
        }
        expect_delta(&old,&v,1,2,missing);
        assert(!old.stamp);
        expect_delta(&old,&next,1,2,reset);
    }
    old=base;sec=1000;expect_delta(&old,&next,1,2,reset);
    old=base;sec=1011;expect_delta(&old,&next,1,2,reset);
    old=base;sec=1010;
    expect_delta(&old,&next,1,2,"dt_ms=10000 tx_bytes=375000 rx_bytes=187500 tx_mbps=0.300000 rx_mbps=0.150000 "
        "tx_success=22 tx_retries=8 tx_exhausted=2 rx_packets=50 retry_pct=25.000");
    puts("PASS worker DELTA: six counter rollbacks, reassociation, identity loss, fresh baselines, timing and retry threshold");
}

static unsigned count_prefix(const char *text,const char *prefix)
{
    unsigned n=0;
    size_t plen=strlen(prefix);
    for(const char *p=text;*p;){
        if(!strncmp(p,prefix,plen)) n++;
        const char *nl=strchr(p,'\n');
        if(!nl) break;
        p=nl+1;
    }
    return n;
}

static void check_overlong_interrupts(void)
{
    char pad[620], split_pad[495], buf[8192];
    memset(pad,'x',sizeof(pad)-1);
    pad[sizeof(pad)-1]=0;
    /* Make "crossbow_socket" straddle byte 511 of row[512]. */
    memset(split_pad,'z',sizeof(split_pad)-1);
    split_pad[sizeof(split_pad)-1]=0;

    FILE *f=fopen("interrupts","w");
    assert(f);
    fprintf(f,"           CPU0       CPU1 %s CPU_TAIL\n",pad);
    fprintf(f," 99:          1          2     GICv2  %s_bowl_timer\n",pad);
    fprintf(f," 41:         11         22     GICv2  %s, wl1\n",pad);
    fprintf(f," 42:  1  2  %s crossbow_socket\n",split_pad);
    fprintf(f," 43:         33         44     GICv2  wl0, %s, archer_cpu\n",pad);
    fprintf(f," 44:         55         66     GICv2  dhd0\n");
    assert(!fclose(f) && !chmod("interrupts",0600));

    memset(buf,0,sizeof(buf));
    FILE *out=fmemopen(buf,sizeof(buf),"w");
    assert(out);
    irq_snapshot(out,0);
    assert(!fclose(out));

    /* Exactly 1 IRQ_CPUS and 4 IRQ rows (41, 42, 43, 44); 99 dropped, zero split/duplicate rows. */
    assert(count_prefix(buf,"IRQ_CPUS ")==1);
    assert(count_prefix(buf,"IRQ ")==4);
    assert(!strstr(buf,"99:") && !strstr(buf,"bowl_timer") && !strstr(buf,"CPU_TAIL"));
    assert(strstr(buf,"IRQ 41: 11 22 GICv2 ") && strstr(buf," ... ") && strstr(buf,"wl1\n"));
    assert(strstr(buf,"IRQ 42: 1 2 ") && strstr(buf,"crossbow_socket\n"));
    assert(strstr(buf,"IRQ 43: 33 44 GICv2 wl0,") && strstr(buf,"archer_cpu\n"));
    assert(strstr(buf,"IRQ 44: 55 66 GICv2 dhd0\n"));
    puts("PASS overlong /proc/interrupts: header/row draining, boundary split match, head+tail preservation and zero split rows");
}
int main(void)
{
    umask(077);
    check_deltas();
    check_overlong_interrupts();
    reset_case();
    memcpy(table.ipAddr[0],(unsigned char[]){192,168,8,1},4);
    uint32_t addr=diag_peer_table_cap(mac);
    assert(!memcmp(&addr,table.ipAddr[0],4));
    table.reportStartTime[1]=1;
    assert(!diag_peer_table_cap(mac));
    table.reportStartTime[1]=990;
    memcpy(table.ipAddr[1],table.ipAddr[0],4);
    assert(!diag_peer_table_cap(mac));
    reset_case(); check_case("done","ps_history","unavailable=identity");
    reset_case(); which=REAL_IMPL103; zero_cca_ts=1;
    assert(collect(mac,job,"192.168.8.10"));
    {
        json_object *o=bt10_diag_read();
        assert(o && !strcmp(value(o,"state"),"done"));
        const char *s=value(o,"report");
        assert(strstr(s,"RADIO done GETs=32 partial=0") && strstr(s,"PEER state=done") &&
               strstr(s,"mld_echo=absent") && strstr(s,"scope=bss") &&
               strstr(s,"NETDEV_BUDGET budget=300 usecs=2000") &&
               strstr(s,"IRQ_CPUS CPU0 CPU1 CPU2 CPU3") &&
               strstr(s,"IRQ 32: 1 2 3 4 GICv2 wl0") &&
               strstr(s,"IRQ 34: 50 60 70 80 GICv2 crossbow_socket") &&
               strstr(s,"IRQ 35: 90 100 110 120 GICv2 archer_cpu") &&
               !strstr(s,"bowl_timer") &&
               strstr(s,"BS_DATA u=0 EA=02:AA:BB:CC:DD:09") &&
               strstr(s,"MAP_AAP_PHY slot0=10:3:800/-") &&
               strstr(s,"CCA unit=0 ctrl_chanspec=0x0000 stamp=0 acc_ms=100") &&
               !strstr(s,"CCA unit=0 unavailable"));
        json_object_put(o);
    }
    zero_cca_ts=0;
    reset_case(); peer_failure=1;
    check_case("partial","PEER state=unavailable reason=peer_authentication_failed","source=RE node=");
    peer_failure=0;
    reset_case(); which=SCB_ZERO; check_case("partial","address=zero","SECRET");
    reset_case(); offline=1; check_case("partial","CFG unavailable","=== sample 4");
    reset_case(); table.activePath[1]=2; check_case("partial","skipped=no_direct","TID_GET");
    reset_case(); write_sample("probe","{\"mac\":\"02:AA:BB:CC:DD:EE\",\"uptime\":998,\"history\":\"SECRET\"}");
    write_sample("arp",""); which=GET_FAIL; check_case("partial","unavailable_for_selected_node","ACCESS source=");
    reset_case(); table.count=3;table.reportStartTime[2]=990;memcpy(table.realMacAddr[2],table.realMacAddr[1],6);
    check_case("partial","CFG unavailable","RADIO primary");
    reset_case();
    int fd=open("lock",O_CREAT|O_RDWR,0600); assert(fd>=0 && !flock(fd,LOCK_EX));
    assert(bt10_diag_write(mac,job,"done",3,"report",1000));
    expire(fd,job);assert(access("job",F_OK)!=0 && sec==1120);
    reset_case();assert(!flock(fd,LOCK_EX));remote_replaced=1;
    assert(bt10_diag_write(mac,job,"done",3,"report",1000));
    expire(fd,job);FILE *f=fopen("job","r");assert(f && fgetc(f)=='o');fclose(f);close(fd);
    puts("PASS full worker: filtered snapshots, paired access, three rounds, raw identities, counter deltas, partial reads, topology changes, expiry and job replacement");
    return 0;
}
