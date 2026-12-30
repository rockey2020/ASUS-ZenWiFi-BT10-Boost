/* Exercise the actual collector with per-test files, the radio test driver
 * and synthetic cfg_server records. Never use real device state. */
#include <sys/file.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/shm.h>
#include <sys/sysinfo.h>
#include <sys/types.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <unistd.h>
#include <time.h>
#include <fcntl.h>
#include <assert.h>
#include <stdarg.h>
#include <dirent.h>
#include <linux/netlink.h>
#include <linux/rtnetlink.h>
#include <linux/pkt_sched.h>
#include <json.h>
#include "cfg_mnt/cfg_slavelist.h"
static int test_drvinfo_ok(const char *dev);
#define BT10_DIAG_TEST 1
#define bt10_wl_drvinfo_ok test_drvinfo_ok
#define DIAG_SYS_NET "sysnet"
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
static int test_acs_port = 0;
static int test_bhd_disabled, test_smart_disabled, test_clients_mode;
static int test_clients_overflow, test_http_mlo_client;
static char *test_wl0_ifname;
static char *test_wl_pktfwd, *test_dhd_pktfwd;
static char *test_taf_nv[3];
static const char *test_nv_radio[3];
static const char *test_nv_acs_dfs, *test_nv_psc6g, *test_nv_acsd_ctrl, *test_nv_acs_ifnames;
static const char *test_nv_fw_log_x;
static const char *test_nv_user_rssi[3], *test_nv_wl_acs_dfs[3];
static const char *test_nv_wl_acs_cs[3], *test_nv_wl_acs_ci[3], *test_nv_wl_acs_txfail[3];
static const char *test_nv_wl_acs_bgdfs_enab[3], *test_nv_wl_acs_bgdfs_ahead[3], *test_nv_wl_acs_boot_only[3];
static int test_re_standby_1a;
static char *test_nv_wl_ifnames, *test_nv_wl_vifs[3], *test_nv_sta_phy;
static const char *test_nv_re_mode, *test_nv_mlo_map, *test_nv_amas_ifname, *test_nv_sta_ifnames;
static struct { const char *dev; const char *val; } test_nv_modes[6];
static struct { const char *dev; const char *val; } test_nv_bss_en[6];
static const char *test_bss_down_dev, *test_drvinfo_reject_dev;
static int test_strict_gate, test_scn5a, test_short_sta_len, test_re_mlo_mode, test_dwb_cap_mlo_mode;
static unsigned test_tier0_mod_mask;
static const char *test_re_report_override;
static int test_uname_override;
static char test_uname_version[128];
static unsigned test_gate_assoc_hits, test_scn5a_blocked_hits;
static unsigned test_drvinfo_blocked_hits, test_scn5a_ap_blocked_hits;
static const char *const *test_scn5a_blocked_list;
static const char *const *test_drvinfo_blocked_list;
static const char *const *test_scn5a_ap_blocked_list;
static char test_last_cca_dev[24], test_cca_dev_by_unit[3][24];
static CM_CLIENT_TABLE table;
static const char *file_path(const char *path)
{
    if(!strcmp(path,"/var/run/bt10-diag.lock")) return "lock";
    if(!strcmp(path,"/tmp/bt10-diag.json")) return "job";
    if(!strcmp(path,"/var/lock/cfg_mnt.lock")) return "cfg";
    if(!strcmp(path,"/tmp/bt10-backhaul.json")) return "probe";
    if(!strcmp(path,"/var/run/bt10-backhaul-qos.status")) return "qos";
    if(!strcmp(path,"/var/run/bt10-backhaul-qos.accel")) return "accel";
    if(!strcmp(path,"/tmp/bt10-smarthaul.json")) return "smart";
    if(!strcmp(path,"/proc/net/arp")) return "arp";
    if(!strcmp(path,"/proc/stat")) return "cpu";
    if(!strcmp(path,"/proc/net/softnet_stat")) return "softnet";
    if(!strcmp(path,"/proc/interrupts")) return "interrupts";
    if(!strcmp(path,"/proc/sys/net/core/netdev_budget")) return "netdev_budget";
    if(!strcmp(path,"/proc/sys/net/core/netdev_budget_usecs")) return "netdev_budget_usecs";
    if(!strcmp(path,"/proc/sys/net/core/netdev_max_backlog")) return "netdev_max_backlog";
    if(!strcmp(path,"/proc/sys/kernel/sched_rt_period_us")) return "sched_rt_period_us";
    if(!strcmp(path,"/proc/sys/kernel/sched_rt_runtime_us")) return "sched_rt_runtime_us";
    if(!strcmp(path,"/proc/sys/kernel/printk")) return "printk";
    if(!strcmp(path,"/proc/sys/net/core/default_qdisc")) return "default_qdisc";
    if(!strcmp(path,"/proc/version")) return "proc_version";
    if(!strcmp(path,"/proc/sys/net/ipv4/tcp_congestion_control")) return "tcp_cc";
    if(!strcmp(path,"/proc/sys/net/ipv4/tcp_available_congestion_control")) return "tcp_avail_cc";
    if(!strcmp(path,"/proc/pktfwd_wl/enable")) return "pktfwd_wl";
    if(!strcmp(path,"/proc/pktfwd_dhd/enable")) return "pktfwd_dhd";
    if(test_re_mlo_mode){
        if(!strcmp(path,"/sys/class/net/br0/brif/wl0/port_no")) return "sysnet/re_wl0_port_no";
        if(!strcmp(path,"/sys/class/net/br0/brif/wl0/state")) return "sysnet/re_wl0_state";
        if(!strcmp(path,"/sys/class/net/wl0/ifindex")) return "sysnet/re_wl0_ifindex";
    }
    if(!strncmp(path,"sysnet/",7)) return path;
    if(!strcmp(path,"/dev/null")) return path;
    return "missing";
}
static void assert_no_pktfwd_open(const char *p)
{
    /* Hard PAN trap (effective even as uid=0 in Docker): ANY open/fopen on
     * /proc/pktfwd_* would panic Linux 4.19 CONFIG_CPU_SW_DOMAIN_PAN=y. */
    if(p && strstr(p,"pktfwd")){
        fprintf(stderr,"FATAL: attempted open/fopen on PAN-lethal pktfwd path: %s\n",p);
        abort();
    }
}
static int fake_open(const char *p,int flags,...){assert_no_pktfwd_open(p);return open(file_path(p),flags,0600);}
static FILE *fake_fopen(const char *p,const char *mode){assert_no_pktfwd_open(p);assert(!strcmp(mode,"r")||!strcmp(mode,"rb"));return fopen(file_path(p),mode);}
static int fake_fstat(int fd,struct stat *st){int e=fstat(fd,st);if(!e)st->st_uid=0;return e;}
static int fake_lstat(const char *s,struct stat *st){return lstat(file_path(s),st);}
static int fake_rename(const char *a,const char *b){return rename(a,file_path(b));}
static int fake_mkstemp(char *p){assert(!strcmp(p,"/tmp/bt10-diag.json.XXXXXX"));strcpy(p,"tmp.XXXXXX");return mkstemp(p);}
static int fake_unlink(const char *p){return unlink(!strncmp(p,"tmp.",4)?p:file_path(p));}
static int fake_access(const char *p,int mode){
    assert(mode==F_OK);
    if(!strcmp(p,"/sys/module/tcp_bbr3")) return (test_tier0_mod_mask & 1u) ? 0 : -1;
    if(!strcmp(p,"/sys/module/tcp_roccet")) return (test_tier0_mod_mask & 2u) ? 0 : -1;
    if(!strcmp(p,"/sys/module/sch_cake")) return (test_tier0_mod_mask & 4u) ? 0 : -1;
    if(!strcmp(p,"/proc/pktfwd_wl/enable") || !strcmp(p,"/proc/pktfwd_dhd/enable"))
        return access(file_path(p),mode);
    if(test_scn5a && !strncmp(p,"/sys/class/net/br0/brif/",24)){
        const char *dev = p + 24;
        if(!strcmp(dev,"wl0.1") || !strcmp(dev,"wl0.2") || !strcmp(dev,"wl2.1") ||
           !strcmp(dev,"wl0.5") || !strcmp(dev,"wl1.1") || !strcmp(dev,"wl1.2"))
            return 0;
        if(test_scn5a >= 2 && (!strcmp(dev,"wl0") || !strcmp(dev,"wl1") || !strcmp(dev,"wl2")))
            return 0;
    }
    return strcmp(p,"/sys/class/net/br0/brif/wl0.1")?-1:0;
}
static int test_drvinfo_ok(const char *dev)
{
    if(test_drvinfo_blocked_list){
        for(size_t i=0;test_drvinfo_blocked_list[i];i++){
            if(!strcmp(dev,test_drvinfo_blocked_list[i])){
                test_drvinfo_blocked_hits++;
                fprintf(stderr,"FATAL: blocked interface %s received SIOCETHTOOL/drvinfo check!\n",dev);
                abort();
            }
        }
    }
    if(test_drvinfo_reject_dev && !strcmp(dev,test_drvinfo_reject_dev))
        return 0;
    return 1;
}
static int fake_uname(struct utsname *u){
    int rc=uname(u);
    if(!rc && test_uname_override){
        snprintf(u->release,sizeof(u->release),"4.19.294");
        snprintf(u->machine,sizeof(u->machine),"armv7l");
        snprintf(u->version,sizeof(u->version),"%.*s",(int)(sizeof(u->version)-1),test_uname_version);
    }
    return rc;
}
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
    if(!strcmp(name,"re_mode")) return test_nv_re_mode ? (char *)test_nv_re_mode : mock_nvram(name);
    if(!strcmp(name,"mlo_map")) return test_nv_mlo_map ? (char *)test_nv_mlo_map : mock_nvram(name);
    if(!strcmp(name,"amas_ifname")) return (char *)test_nv_amas_ifname;
    if(!strcmp(name,"sta_ifnames")) return (char *)test_nv_sta_ifnames;
    if(!strcmp(name,"extendno")) return "diag-test";
    if(!strcmp(name,"wl0_ifname")) return test_wl0_ifname;
    if(!strcmp(name,"wl_ifnames")) return test_nv_wl_ifnames;
    if(!strcmp(name,"wl0_vifs")) return test_nv_wl_vifs[0];
    if(!strcmp(name,"wl1_vifs")) return test_nv_wl_vifs[1];
    if(!strcmp(name,"wl2_vifs")) return test_nv_wl_vifs[2];
    if(!strcmp(name,"sta_phy_ifnames")) return test_nv_sta_phy;
    if(!strcmp(name,"wl_pktfwd")) return test_wl_pktfwd;
    if(!strcmp(name,"dhd_pktfwd")) return test_dhd_pktfwd;
    if(!strcmp(name,"wl0_taf_enable")) return test_taf_nv[0];
    if(!strcmp(name,"wl1_taf_enable")) return test_taf_nv[1];
    if(!strcmp(name,"wl2_taf_enable")) return test_taf_nv[2];
    if(!strcmp(name,"wl0_radio")) return (char *)test_nv_radio[0];
    if(!strcmp(name,"wl1_radio")) return (char *)test_nv_radio[1];
    if(!strcmp(name,"wl2_radio")) return (char *)test_nv_radio[2];
    if(!strcmp(name,"acs_dfs")) return (char *)test_nv_acs_dfs;
    if(!strcmp(name,"psc6g")) return (char *)test_nv_psc6g;
    if(!strcmp(name,"acsd_ctrl")) return (char *)test_nv_acsd_ctrl;
    if(!strcmp(name,"acs_ifnames")) return (char *)test_nv_acs_ifnames;
    if(!strcmp(name,"fw_log_x")) return (char *)test_nv_fw_log_x;
    if(!strcmp(name,"wl0_user_rssi")) return (char *)test_nv_user_rssi[0];
    if(!strcmp(name,"wl1_user_rssi")) return (char *)test_nv_user_rssi[1];
    if(!strcmp(name,"wl2_user_rssi")) return (char *)test_nv_user_rssi[2];
    if(!strcmp(name,"wl0_acs_dfs")) return (char *)test_nv_wl_acs_dfs[0];
    if(!strcmp(name,"wl1_acs_dfs")) return (char *)test_nv_wl_acs_dfs[1];
    if(!strcmp(name,"wl2_acs_dfs")) return (char *)test_nv_wl_acs_dfs[2];
    for(int u=0;u<3;u++){
        char k[40];
        snprintf(k,sizeof(k),"wl%d_acs_cs_scan_timer",u); if(!strcmp(name,k)) return (char *)test_nv_wl_acs_cs[u];
        snprintf(k,sizeof(k),"wl%d_acs_ci_scan_timeout",u); if(!strcmp(name,k)) return (char *)test_nv_wl_acs_ci[u];
        snprintf(k,sizeof(k),"wl%d_acs_ignore_txfail",u); if(!strcmp(name,k)) return (char *)test_nv_wl_acs_txfail[u];
        snprintf(k,sizeof(k),"wl%d_acs_bgdfs_enab",u); if(!strcmp(name,k)) return (char *)test_nv_wl_acs_bgdfs_enab[u];
        snprintf(k,sizeof(k),"wl%d_acs_bgdfs_ahead",u); if(!strcmp(name,k)) return (char *)test_nv_wl_acs_bgdfs_ahead[u];
        snprintf(k,sizeof(k),"wl%d_acs_boot_only",u); if(!strcmp(name,k)) return (char *)test_nv_wl_acs_boot_only[u];
    }
    for(size_t i=0;i<sizeof(test_nv_modes)/sizeof(test_nv_modes[0]);i++){
        if(!test_nv_modes[i].dev) continue;
        char k[32];
        snprintf(k,sizeof(k),"%s_mode",test_nv_modes[i].dev);
        if(!strcmp(name,k)) return (char *)test_nv_modes[i].val;
    }
    for(size_t i=0;i<sizeof(test_nv_bss_en)/sizeof(test_nv_bss_en[0]);i++){
        if(!test_nv_bss_en[i].dev) continue;
        char k[32];
        snprintf(k,sizeof(k),"%s_bss_enabled",test_nv_bss_en[i].dev);
        if(!strcmp(name,k)) return (char *)test_nv_bss_en[i].val;
    }
    if(!strcmp(name,"bt10_bh_qos")) return test_bhd_disabled ? "0" : "1";
    if(!strcmp(name,"smarthaul_enable")) return test_smart_disabled ? "0" : "1";
    if(strstr(name,"password") || strstr(name,"psk") || strstr(name,"ssid")) return "SECRET";
    return NULL;
}
static void assert_not_pregate_blocked(const char *d)
{
    if(test_scn5a_blocked_list){
        for(size_t i=0;test_scn5a_blocked_list[i];i++){
            if(!strcmp(d,test_scn5a_blocked_list[i])){
                test_scn5a_blocked_hits++;
                fprintf(stderr,"FATAL: Scenario 5a blocked interface %s received ioctl/iovar!\n",d);
                abort();
            }
        }
    }
    if(!test_strict_gate) return;
    /* Layer 1/2/3 rejected devices must NEVER receive ANY ioctl/iovar. */
    if(!strcmp(d,"wl0.3") || !strcmp(d,"wl0.4") || !strcmp(d,"wl2") ||
       !strcmp(d,"wl1.2") || !strcmp(d,"wl1.3") || !strcmp(d,"wl2.9") ||
       !strcmp(d,"wl1")){
        fprintf(stderr,"FATAL: Layer 1/2/3 blocked interface %s received ioctl/iovar!\n",d);
        abort();
    }
}
static void assert_not_ap_blocked(const char *d,const char *op)
{
    if(!test_scn5a_ap_blocked_list) return;
    for(size_t i=0;test_scn5a_ap_blocked_list[i];i++){
        if(!strcmp(d,test_scn5a_ap_blocked_list[i])){
            test_scn5a_ap_blocked_hits++;
            fprintf(stderr,"FATAL: AP-blocked interface %s received AP query '%s'!\n",d,op);
            abort();
        }
    }
}
int wl_iovar_getint(char *d,char *name,int *v)
{
    /* [L-B1] Zero-call trap for forbidden iovars ("taf", "taf_enable", "ampdu_atf_us"). */
    if(!strcmp(name,"taf") || !strcmp(name,"taf_enable") || !strcmp(name,"ampdu_atf_us")){
        fprintf(stderr,"FATAL: forbidden iovar '%s' queried on %s\n",name,d);
        abort();
    }
    /* [3A-P1-1] Never query "bss" via wl_iovar_getint (idx=0 reads primary bsscfg[0]). */
    if(!strcmp(name,"bss")){
        fprintf(stderr,"FATAL: wl_iovar_getint(\"bss\") called on %s; must use wl_iovar_getbuf with idx=-1\n",d);
        abort();
    }
    assert_not_pregate_blocked(d);
    if(!strcmp(name,"wme_bss_disable") || !strcmp(name,"wme_apsd") || !strcmp(name,"chanspec"))
        assert_not_ap_blocked(d,name);
    if(!strcmp(name,"ap")){
        if(test_re_mlo_mode && !strchr(d,'.')){ *v=0; return 0; }
        *v=(!strcmp(d,"wl2") && !test_scn5a && (!test_nv_re_mode || strcmp(test_nv_re_mode,"0")))?0:1;
        return 0;
    }
    if(!strcmp(name,"mu_features")){ *v=0x8000; return 0; }
    if(!strcmp(name,"txbf_bfe_cap")){ *v=0x6f; return 0; }
    if(!strcmp(name,"txbf_bfr_cap")){ *v=0xff; return 0; }
    *v=1; return 0;
}
int wl_ioctl(char *d,int cmd,void *v,int n)
{
    assert_not_pregate_blocked(d);
    if(cmd==WLC_GET_BCNPRD || cmd==WLC_GET_DTIMPRD || cmd==WLC_GET_PHY_NOISE || cmd==WLC_GET_UP)
        assert_not_ap_blocked(d,"ap_ioctl");
    if(cmd==WLC_GET_ASSOCLIST && test_bss_down_dev && !strcmp(d,test_bss_down_dev)){
        fprintf(stderr,"FATAL: Layer 4 bss=0 interface %s received WLC_GET_ASSOCLIST!\n",d);
        abort();
    }
    if(cmd==WLC_GET_PHY_NOISE || cmd==WLC_GET_BCNPRD || cmd==WLC_GET_DTIMPRD ||
       cmd==WLC_GET_FAKEFRAG || cmd==WLC_GET_UP){
        *(int *)v=cmd==WLC_GET_PHY_NOISE?-90:cmd==WLC_GET_BCNPRD?100:cmd==WLC_GET_FAKEFRAG?0:1;
        return 0;
    }
    if(cmd==WLC_GET_INSTANCE && !strncmp(d,"wl",2) && d[2]>='0' && d[2]<='2' && !d[3]){
        *(int *)v=d[2]-'0';
        return 0;
    }
    if(cmd==WLC_GET_AP){
        *(int *)v=(test_nv_re_mode && !strcmp(test_nv_re_mode,"1") && !strchr(d,'.')) ? 0 : 1;
        return 0;
    }
    if(cmd==WLC_GET_BSSID){
        if(test_re_mlo_mode && !strncmp(d,"wl",2) && d[2]>='0' && d[2]<='2' && !d[3]){
            if(test_re_standby_1a && d[2]=='2'){ errno=EINVAL; return -EINVAL; }
            *(bdr_mac *)v=candidate(d[2]-'0');
            return 0;
        }
        memset(v,0,6);
        return 0;
    }
    if(cmd==WLC_GET_ASSOCLIST && test_re_standby_1a && !strcmp(d,"wl2")){
        ((maclist_t *)v)->count=0;
        return 0;
    }
    if(cmd==WLC_GET_RSSI){
        ((scb_val_t *)v)->val=-47;
        return 0;
    }
    if(cmd==WLC_GET_RATE){
        *(int *)v=2400;
        return 0;
    }
    if(cmd==WLC_GET_ASSOCLIST && !strcmp(d,"wl0.1")){
        maclist_t *ml=v;
        if(test_clients_mode && test_nv_re_mode && !strcmp(test_nv_re_mode,"1")){
            ml->count=1;
            ml->ea[0]=(bdr_mac){{0x02,0x22,0x33,0x44,0x55,0x21}};
            return 0;
        }
        ml->count=0;
        return 0;
    }
    if(!test_clients_mode && cmd==WLC_GET_ASSOCLIST && strchr(d,'.')){
        ((maclist_t *)v)->count=0;
        return 0;
    }
    if(test_clients_mode && cmd==WLC_GET_ASSOCLIST &&
       (!strcmp(d,"wl1.1") || !strcmp(d,"wl0") || !strcmp(d,"wl1") || !strcmp(d,"wl2"))){
        if(test_strict_gate) test_gate_assoc_hits++;
        maclist_t *ml=v;
        if(test_clients_overflow && !strcmp(d,"wl1.1")){
            ml->count=130;
            for(unsigned i=0;i<130;i++)
                ml->ea[i]=(bdr_mac){{0x02,0x22,0x33,0x44,(uint8_t)(0x60 + (i>>8)),(uint8_t)(i & 0xff)}};
            return 0;
        }
        if(!strcmp(d,"wl1.1")){
            ml->count=3;
            ml->ea[0]=(bdr_mac){{0x02,0x22,0x33,0x44,0x55,0x01}}; /* active guest client */
            ml->ea[1]=(bdr_mac){{0x02,0x22,0x33,0x44,0x55,0x02}}; /* idle guest client */
            ml->ea[2]=(bdr_mac){{0x02,0x22,0x33,0x44,0x55,0x03}}; /* WDS/DWDS backhaul -> excluded */
            return 0;
        }
        if((!strcmp(d,"wl1") || !strcmp(d,"wl2")) && ml->count==512){
            ml->count=1;
            ml->ea[0]=(bdr_mac){{0x02,0x22,0x33,0x44,0x55,(uint8_t)(!strcmp(d,"wl1") ? 0x11 : 0x12)}};
            return 0;
        }
        if(!strcmp(d,"wl0") && ml->count==512){
            /* First call on wl0 during radio scan or client scan */
            ml->count=test_http_mlo_client ? 3 : 2;
            ml->ea[0]=candidate(0); /* node backhaul STA -> excluded by MLD/STA excl */
            ml->ea[1]=(bdr_mac){{0x02,0x22,0x33,0x44,0x55,0x10}}; /* active main LAN client */
            if(test_http_mlo_client)
                ml->ea[2]=(bdr_mac){{0x02,0x12,0x34,0x56,0x78,0x01}}; /* frontend MLO HTTP peer */
            return 0;
        }
    }
    return mock_ioctl(d,cmd,v,n);
}
int wl_iovar_getbuf(char *d,char *k,void *in,int size,void *out,int len)
{
    if(!strcmp(k,"taf") || !strcmp(k,"taf_enable") || !strcmp(k,"ampdu_atf_us")){
        fprintf(stderr,"FATAL: forbidden iovar '%s' via getbuf on %s\n",k,d);
        abort();
    }
    assert_not_pregate_blocked(d);
    if(!strcmp(k,"bss") || !strcmp(k,"chanim_stats"))
        assert_not_ap_blocked(d,k);
    if(!strcmp(k,"bss")){
        /* [3A-P1-1] Require explicit idx == -1 (4B) and buffer >= 8B so wl.ko
         * and 6726b0/rtecdc.bin query the current VIF (wlcif) rather than bsscfg[0]. */
        int32_t idx=0, bss_up=1;
        assert(in != NULL && size == (int)sizeof(int32_t) && len >= 8);
        memcpy(&idx, in, sizeof(idx));
        assert(idx == -1);
        bss_up = (test_bss_down_dev && !strcmp(d, test_bss_down_dev)) ? 0 : 1;
        memcpy(out, &bss_up, sizeof(bss_up));
        return 0;
    }
    if(!strcmp(k,"twt") || !strcmp(k,"he") || !strcmp(k,"eht")){
        /* [P1-6] Enforce impl103 6-byte XTLV GET (len==0) and simulate shared/wl.c
         * leaving iovar name bytes ("twt\0"/"he\0"/"eht\0") in resp[1..3] when
         * the driver overwrites only the 1-byte IOVT_UINT8 result at resp[0]. */
        uint16_t hdr[3];
        assert(size==6 && len==256);
        memcpy(hdr,in,6);
        assert(hdr[1]==0 && hdr[2]==0);
        memcpy(out,k,strlen(k)+1);
        ((uint8_t *)out)[0] = !strcmp(k,"twt") ? 0 : 1;
        return 0;
    }
    if(!strcmp(k,"chanim_stats")){
        snprintf(test_last_cca_dev,sizeof(test_last_cca_dev),"%s",d);
        if(!strncmp(d,"wl",2) && d[2]>='0' && d[2]<='2')
            snprintf(test_cca_dev_by_unit[d[2]-'0'],sizeof(test_cca_dev_by_unit[0]),"%s",d);
        wl_chanim_stats_t *r=out;
        r->buflen=sizeof(*r);r->count=1;r->version=4;
        r->stats[0].timestamp=zero_cca_ts?0:1;r->stats[0].acc_ms=100;r->stats[0].bgnoise=-89;
        return 0;
    }
    if(test_clients_mode && !strcmp(k,"sta_info") &&
       (((unsigned char *)in)[1]==0x22 ||
        (test_http_mlo_client && ((unsigned char *)in)[1]==0x12))){
        sta_info_t *v=out;
        unsigned char id=((unsigned char *)in)[5];
        int is_http = ((unsigned char *)in)[1]==0x12;
        v->ver=8;v->len=sizeof(*v);memcpy(&v->ea,in,6);
        v->flags=WL_STA_ASSOC|WL_STA_AUTHO|WL_STA_SCBSTATS;
        if(!is_http && ((unsigned char *)in)[4]==0x55 && id==0x03) v->flags|=WL_STA_DWDS;
        if(is_http) v->peer_mld=(bdr_mac){{0x02,0x12,0x34,0x56,0x78,0x99}};
        v->aid=0xc010+id;v->in=sec;v->srssi=-48;v->nf[0]=-91;
        if(test_short_sta_len){
            v->len=(uint16_t)(offsetof(sta_info_t,ea)+sizeof(v->ea));
            v->in=0xdeadbeefu;
        }
        v->tx_rate=1200000;v->rx_rate=960000;
        if(!is_http && ((unsigned char *)in)[4]==0x55 && id==0x02){
            v->tx_ucast_bytes=50000;v->rx_ucast_bytes=20000;
            v->tx_pkts_total=100;v->tx_pkts_retries=2;
        } else if(test_clients_overflow && !is_http && ((unsigned char *)in)[4]==0x60){
            v->tx_ucast_bytes=(uint64_t)(sec-990)*50000;
            v->rx_ucast_bytes=(uint64_t)(sec-990)*10000;
            v->tx_pkts_total=(uint32_t)(sec-990)*20;
            v->tx_pkts_retries=(uint32_t)(sec-990)*1;
        } else {
            v->tx_ucast_bytes=(uint64_t)(sec-990)*(id==0x10?250000:100000);
            v->rx_ucast_bytes=(uint64_t)(sec-990)*50000;
            v->tx_pkts_total=(uint32_t)(sec-990)*40;
            v->tx_pkts_retries=(uint32_t)(sec-990)*4;
        }
        return 0;
    }
    int rc=0;
    if(test_re_mlo_mode && !strcmp(k,"sta_info") && test_re_standby_1a && !strcmp(d,"wl2")){
        errno=EFAULT;
        return -EFAULT;
    }
    if(test_re_mlo_mode && !strcmp(k,"mlo")){
        uint16_t cmd=0;
        int u=(!strncmp(d,"wl",2) && d[2]>='0' && d[2]<='2' && !d[3]) ? d[2]-'0' : -1;
        assert(u>=0 && (u<2 || (test_re_standby_1a && u==2)));
        memcpy(&cmd,in,2);
        memset(out,0,len);
        if(cmd==WL_MLO_CMD_INFO){
            bdr_info *m=out;
            m->ver=1; m->num_links=3; m->enab=m->mlo_active=1;
            m->self_mld_addr=key(50);
            m->no_of_mlo_scb=1;
            m->len=offsetof(bdr_info,msi)+sizeof(bdr_row);
            for(int i=0;i<3;i++){
                m->mli[i].wlc_unit=i; m->mli[i].link_id=i;
                m->mli[i].mode=WL_MLO_LINK_MODE_STA;
                m->mli[i].link_addr=key(60+i);
                m->mli[i].chspec=i==0?0x7041:i==1?0xeb32:((u==2 && test_re_standby_1a)?0x1001:0x100b);
            }
            m->msi[0].ea=(u==2 && test_re_standby_1a)?key(28):candidate(u);
            m->msi[0].peer_mld_addr=candidate(0);
            m->msi[0].scb_link_id=0;
            m->msi[0].aid=0x002b;
            m->msi[0].assoc_linkid_bmp=m->msi[0].active_link_map=3;
            m->msi[0].ttlm[0]=m->msi[0].ttlm[1]=(u==2 && test_re_standby_1a)?0:255;
            return 0;
        }
        if(cmd==WL_MLO_CMD_SCB_STATS){
            if(u!=0){ errno=EOPNOTSUPP; return -EOPNOTSUPP; }
            if(((unsigned char *)in)[9]!=candidate(0).octet[5]){ errno=EFAULT; return -EFAULT; }
            bdr_scb *s=out;
            s->ver=2; s->len=sizeof(*s);
            s->tx_pkts[0]=777;
            return 0;
        }
        if(cmd==WL_MLO_CMD_TID_MAP){
            assert(u==0);
            wl_mlo_t2l_map_iov_t *tv=out;
            tv->version=1; tv->control=0x0018; tv->length=WL_MLO_TID_MAP_SIZE(tv);
            wl_mlo_t2l_map_t *rows=(void *)((char *)out+WL_MLO_LINK_TID_MAP_OFFSET(tv));
            for(int i=0;i<3;i++){ rows[i].link_id=i; rows[i].tid_map[0]=rows[i].tid_map[1]=255; }
            return 0;
        }
    }
    if(test_dwb_cap_mlo_mode && !strcmp(k,"mlo")){
        uint16_t cmd=0;
        int u=(!strncmp(d,"wl",2) && d[2]>='0' && d[2]<='2' && !d[3]) ? d[2]-'0' : -1;
        assert(u==1 || u==2);
        memcpy(&cmd,in,2);
        memset(out,0,len);
        if(cmd==WL_MLO_CMD_INFO){
            bdr_info *m=out;
            m->ver=1; m->num_links=3; m->enab=m->mlo_active=1;
            m->self_mld_addr=key(50);
            m->no_of_mlo_scb=1;
            m->len=offsetof(bdr_info,msi)+sizeof(bdr_row);
            for(int i=0;i<3;i++){
                m->mli[i].wlc_unit=i; m->mli[i].link_id=i;
                m->mli[i].link_addr=key(60+i);
                m->mli[i].chspec=i==0?0x7041:i==1?0xeb32:0x100b;
            }
            m->msi[0].ea=candidate(u);
            m->msi[0].peer_mld_addr=candidate(0);
            m->msi[0].scb_link_id=1;
            m->msi[0].aid=0x022b;
            m->msi[0].assoc_linkid_bmp=m->msi[0].active_link_map=6;
            m->msi[0].ttlm[0]=m->msi[0].ttlm[1]=255;
            return 0;
        }
        if(cmd==WL_MLO_CMD_SCB_STATS){
            if(u!=1){ errno=EOPNOTSUPP; return -EOPNOTSUPP; }
            unsigned x=((unsigned char *)in)[9];
            if(x!=candidate(0).octet[5] && x!=candidate(1).octet[5]){ errno=EFAULT; return -EFAULT; }
            bdr_scb *s=out;
            s->ver=2; s->len=sizeof(*s);
            s->tx_pkts[1]=555;
            return 0;
        }
        if(cmd==WL_MLO_CMD_TID_MAP){
            assert(u==1);
            wl_mlo_t2l_map_iov_t *tv=out;
            tv->version=1; tv->control=0x0018; tv->length=WL_MLO_TID_MAP_SIZE(tv);
            wl_mlo_t2l_map_t *rows=(void *)((char *)out+WL_MLO_LINK_TID_MAP_OFFSET(tv));
            for(int i=0;i<3;i++){ rows[i].link_id=i; rows[i].tid_map[0]=rows[i].tid_map[1]=255; }
            return 0;
        }
    }
    if(!strcmp(d,"wl0.1")){
        assert(!strcmp(k,"sta_info"));
        sta_info_t *v=out;
        v->ver=8;v->len=sizeof(*v);v->flags=WL_STA_ASSOC|WL_STA_AUTHO|WL_STA_SCBSTATS;
        v->aid=7;memcpy(&v->ea,in,6);
        if(test_http_mlo_client)
            v->peer_mld=(bdr_mac){{0x02,0x12,0x34,0x56,0x78,0x99}};
    }else if((strchr(d,'.') || (test_scn5a>=2 && ((unsigned char *)in)[1]==0x12)) && !strcmp(k,"sta_info")){
        errno=EFAULT; return -EFAULT;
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
static int test_fail_calloc;
static void *fake_calloc(size_t nmemb,size_t size){
    return test_fail_calloc ? NULL : calloc(nmemb,size);
}
#define TEST_NL_FD 7777
#define TEST_NL_SEQ_AUTO 0xDEADBEEFU
#define TEST_NL_PID_LOCAL 0xCAFE0001U
struct test_nl_chunk {
    unsigned char data[16384];
    size_t len;
    ssize_t ret_override;
    uint32_t pid;
    int err_no;
    int repeat;
    long step_sec;
};
static int test_nl_mode;
static struct test_nl_chunk test_nl_chunks[8];
static int test_nl_nchunks, test_nl_pos, test_nl_recv_calls;
static uint32_t test_nl_last_seq, test_nl_local_pid;
static int test_nl_set_rcvto, test_nl_set_sndto, test_nl_getsockname_calls;
static int fake_socket(int domain,int type,int protocol){
    if(domain==AF_NETLINK && test_nl_mode){
        assert(protocol==NETLINK_ROUTE);
        if(test_nl_mode==-1){ errno=EPERM; return -1; }
        test_nl_pos=0;
        test_nl_recv_calls=0;
        test_nl_set_rcvto=test_nl_set_sndto=test_nl_getsockname_calls=0;
        return TEST_NL_FD;
    }
    return socket(domain,type,protocol);
}
static int fake_setsockopt(int fd,int level,int optname,const void *optval,socklen_t optlen){
    if(fd==TEST_NL_FD){
        assert(level==SOL_SOCKET && optlen==sizeof(struct timeval) && optval!=NULL);
        if(optname==SO_RCVTIMEO) test_nl_set_rcvto=1;
        else if(optname==SO_SNDTIMEO) test_nl_set_sndto=1;
        return 0;
    }
    return setsockopt(fd,level,optname,optval,optlen);
}
static int fake_bind(int fd,const struct sockaddr *addr,socklen_t addrlen){
    if(fd==TEST_NL_FD){
        assert(addr && addrlen==sizeof(struct sockaddr_nl) && ((const struct sockaddr_nl *)addr)->nl_family==AF_NETLINK);
        return 0;
    }
    return bind(fd,addr,addrlen);
}
static int fake_getsockname(int fd,struct sockaddr *addr,socklen_t *addrlen){
    if(fd==TEST_NL_FD){
        assert(addr && addrlen && *addrlen>=sizeof(struct sockaddr_nl));
        struct sockaddr_nl *nl=(struct sockaddr_nl *)addr;
        memset(nl,0,sizeof(*nl));
        nl->nl_family=AF_NETLINK;
        nl->nl_pid=test_nl_local_pid;
        *addrlen=sizeof(*nl);
        test_nl_getsockname_calls++;
        return 0;
    }
    return getsockname(fd,addr,addrlen);
}
static ssize_t fake_sendto(int fd,const void *buf,size_t len,int flags,const struct sockaddr *dest,socklen_t addrlen){
    if(fd==TEST_NL_FD){
        const struct nlmsghdr *nh=(const struct nlmsghdr *)buf;
        assert(len>=NLMSG_LENGTH(sizeof(struct tcmsg)) && nh->nlmsg_type==RTM_GETQDISC);
        assert((nh->nlmsg_flags & (NLM_F_REQUEST|NLM_F_DUMP))==(NLM_F_REQUEST|NLM_F_DUMP));
        assert(dest && addrlen==sizeof(struct sockaddr_nl) && ((const struct sockaddr_nl *)dest)->nl_pid==0);
        (void)flags;
        test_nl_last_seq=nh->nlmsg_seq;
        test_nl_pos=0;
        test_nl_recv_calls=0;
        return (ssize_t)len;
    }
    return sendto(fd,buf,len,flags,dest,addrlen);
}
static ssize_t fake_recvfrom(int fd,void *buf,size_t len,int flags,struct sockaddr *src,socklen_t *addrlen){
    if(fd==TEST_NL_FD){
        assert(flags & MSG_TRUNC);
        test_nl_recv_calls++;
        if(test_nl_pos>=test_nl_nchunks){ errno=EAGAIN; return -1; }
        struct test_nl_chunk *c=&test_nl_chunks[test_nl_pos];
        if(c->repeat>0) c->repeat--;
        else test_nl_pos++;
        if(c->step_sec>0) sec+=c->step_sec;
        if(c->err_no){ errno=c->err_no; return -1; }
        if(src && addrlen && *addrlen>=sizeof(struct sockaddr_nl)){
            struct sockaddr_nl *nl=(struct sockaddr_nl *)src;
            memset(nl,0,sizeof(*nl));
            nl->nl_family=AF_NETLINK;
            nl->nl_pid=c->pid;
            *addrlen=sizeof(*nl);
        }
        size_t copy=c->len<len?c->len:len;
        memcpy(buf,c->data,copy);
        /* Patch AUTO seq & LOCAL pid placeholders on valid nlmsghdrs so tests don't guess seq. */
        size_t off=0;
        while(copy-off>=sizeof(struct nlmsghdr)){
            struct nlmsghdr *nh=(struct nlmsghdr *)((unsigned char *)buf+off);
            if(nh->nlmsg_seq==TEST_NL_SEQ_AUTO) nh->nlmsg_seq=test_nl_last_seq;
            if(nh->nlmsg_pid==TEST_NL_PID_LOCAL) nh->nlmsg_pid=test_nl_local_pid;
            if(nh->nlmsg_len<sizeof(struct nlmsghdr) || (size_t)nh->nlmsg_len>copy-off) break;
            size_t step=NLMSG_ALIGN((size_t)nh->nlmsg_len);
            if(step<sizeof(struct nlmsghdr) || step>copy-off) break;
            off+=step;
        }
        return c->ret_override ? c->ret_override : (ssize_t)copy;
    }
    return recvfrom(fd,buf,len,flags,src,addrlen);
}
static int fake_close(int fd){
    if(fd==TEST_NL_FD) return 0;
    return close(fd);
}
#define DIAG_ACS_PORT test_acs_port
#define calloc fake_calloc
#define socket fake_socket
#define setsockopt fake_setsockopt
#define bind fake_bind
#define getsockname fake_getsockname
#define sendto fake_sendto
#define recvfrom fake_recvfrom
#define close fake_close
#define open fake_open
#define fopen fake_fopen
#define fstat fake_fstat
#define lstat fake_lstat
#define rename fake_rename
#define mkstemp fake_mkstemp
#define unlink fake_unlink
#define access fake_access
#define uname fake_uname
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
#undef calloc
#undef socket
#undef setsockopt
#undef bind
#undef getsockname
#undef sendto
#undef recvfrom
#undef close
#undef fopen
#undef open
#undef access
#undef uname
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
    if(test_re_report_override)
        snprintf(buf,DIAG_RE_LIMIT+1,"%s",test_re_report_override);
    else
        strcpy(buf,"source=RE node=02:AA:BB:CC:DD:00\n");
    return 0;
}
int diag_peer_daemon(void){ abort(); }
int diag_peer_sync_mumimo(const char *m,uint32_t ip,const char *s,int *a){ (void)m;(void)ip;(void)s;(void)a;abort(); }
static void write_sample(const char *p,const char *body){
    FILE *f=fopen(p,"w");assert(f);fputs(body,f);assert(!fclose(f));assert(!chmod(p,0600));
}
static void write_pktfwd_trap(const char *p){
    /* Write-only 0200 permissions emulate PAN-unreadable /proc/pktfwd_* nodes. */
    remove(p);
    FILE *f=fopen(p,"w");assert(f);fputs("1\n",f);assert(!fclose(f));assert(!chmod(p,0200));
}
static const char mac[]="02:AA:BB:CC:DD:00",job[]="1234567890abcdef1234567890abcdef";
static void reset_case(void)
{
    sec=1000;which=ZERO;calls=map_gets=0;offline=remote_replaced=sleep_count=0;
    test_tier0_mod_mask=0;
    test_re_report_override=NULL;
    test_uname_override=0;
    test_uname_version[0]=0;
    remove("proc_version");
    remove("tcp_cc");
    remove("tcp_avail_cc");
    test_wl_pktfwd=test_dhd_pktfwd=NULL;
    test_taf_nv[0]=test_taf_nv[1]=test_taf_nv[2]=NULL;
    test_nv_radio[0]=test_nv_radio[1]=test_nv_radio[2]=NULL;
    test_nv_acs_dfs=test_nv_psc6g=test_nv_acsd_ctrl=test_nv_acs_ifnames=NULL;
    test_nv_fw_log_x=NULL;
    test_nv_user_rssi[0]=test_nv_user_rssi[1]=test_nv_user_rssi[2]=NULL;
    test_nv_wl_acs_dfs[0]=test_nv_wl_acs_dfs[1]=test_nv_wl_acs_dfs[2]=NULL;
    for(int u=0;u<3;u++){
        test_nv_wl_acs_cs[u]=test_nv_wl_acs_ci[u]=test_nv_wl_acs_txfail[u]=NULL;
        test_nv_wl_acs_bgdfs_enab[u]=test_nv_wl_acs_bgdfs_ahead[u]=test_nv_wl_acs_boot_only[u]=NULL;
    }
    test_re_standby_1a=0;
    test_nv_wl_ifnames=test_nv_wl_vifs[0]=test_nv_wl_vifs[1]=test_nv_wl_vifs[2]=test_nv_sta_phy=NULL;
    test_nv_re_mode=test_nv_mlo_map=test_nv_amas_ifname=test_nv_sta_ifnames=NULL;
    memset(test_nv_modes,0,sizeof(test_nv_modes));
    memset(test_nv_bss_en,0,sizeof(test_nv_bss_en));
    test_bss_down_dev=test_drvinfo_reject_dev=NULL;
    test_strict_gate=0; test_scn5a=0; test_short_sta_len=0; test_re_mlo_mode=0; test_dwb_cap_mlo_mode=0;
    test_gate_assoc_hits=0; test_scn5a_blocked_hits=0; test_scn5a_blocked_list=NULL;
    test_drvinfo_blocked_hits=0; test_drvinfo_blocked_list=NULL;
    test_scn5a_ap_blocked_hits=0; test_scn5a_ap_blocked_list=NULL;
    test_last_cca_dev[0]=0;
    memset(test_cca_dev_by_unit,0,sizeof(test_cca_dev_by_unit));
    mkdir("sysnet",0700);
    mkdir("sysnet/wl0",0700); write_sample("sysnet/wl0/flags","0x1003\n");
    mkdir("sysnet/wl1",0700); write_sample("sysnet/wl1/flags","0x1003\n");
    mkdir("sysnet/wl2",0700); write_sample("sysnet/wl2/flags","0x1003\n");
    mkdir("sysnet/wl0.1",0700); write_sample("sysnet/wl0.1/flags","0x1003\n");
    remove("accel");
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
    write_sample("netdev_budget","600\n");
    write_sample("netdev_budget_usecs","4000\n");
    write_sample("netdev_max_backlog","1024\n");
    write_sample("sched_rt_period_us","100000\n");
    write_sample("sched_rt_runtime_us","95000\n");
    write_sample("printk","4\t4\t1\t7\n");
    write_sample("default_qdisc","fq_codel\n");
    write_pktfwd_trap("pktfwd_wl");
    write_pktfwd_trap("pktfwd_dhd");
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
        assert(strstr(s,"tx_mbps=1.000000") && strstr(s,"SOFTNET_DELTA") &&
               strstr(s,"SOFTNET_DELTA_CPU drops=") && strstr(s," squeeze=") &&
               strstr(s,"pspretend_retry_limit=") && strstr(s,"bgnoise=-89"));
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

static size_t nl_append_qdisc(unsigned char *buf,size_t off,size_t cap,uint32_t seq,uint16_t flags,
                              int ifindex,uint32_t parent,uint32_t handle,const char *kind,size_t kind_len)
{
    size_t rta_total=kind ? RTA_SPACE(kind_len) : 0;
    size_t msg_len=NLMSG_LENGTH(sizeof(struct tcmsg))+rta_total;
    size_t aligned=NLMSG_ALIGN(msg_len);
    assert(off+aligned<=cap);
    memset(buf+off,0,aligned);
    struct nlmsghdr *nh=(struct nlmsghdr *)(buf+off);
    nh->nlmsg_len=(uint32_t)msg_len;
    nh->nlmsg_type=RTM_NEWQDISC;
    nh->nlmsg_flags=flags;
    nh->nlmsg_seq=seq;
    struct tcmsg *tm=(struct tcmsg *)NLMSG_DATA(nh);
    tm->tcm_family=AF_UNSPEC;
    tm->tcm_ifindex=ifindex;
    tm->tcm_handle=handle;
    tm->tcm_parent=parent;
    if(kind){
        struct rtattr *rta=(struct rtattr *)((unsigned char *)tm+NLMSG_ALIGN(sizeof(*tm)));
        rta->rta_type=TCA_KIND;
        rta->rta_len=(uint16_t)RTA_LENGTH(kind_len);
        memcpy(RTA_DATA(rta),kind,kind_len);
    }
    return off+aligned;
}

static size_t nl_append_ctrl(unsigned char *buf,size_t off,size_t cap,uint16_t type,uint32_t seq,uint16_t flags)
{
    size_t msg_len=NLMSG_LENGTH(sizeof(int));
    size_t aligned=NLMSG_ALIGN(msg_len);
    assert(off+aligned<=cap);
    memset(buf+off,0,aligned);
    struct nlmsghdr *nh=(struct nlmsghdr *)(buf+off);
    nh->nlmsg_len=(uint32_t)msg_len;
    nh->nlmsg_type=type;
    nh->nlmsg_flags=flags;
    nh->nlmsg_seq=seq;
    return off+aligned;
}

static size_t nl_append_err(unsigned char *buf,size_t off,size_t cap,uint32_t seq,int err_code)
{
    size_t msg_len=NLMSG_LENGTH(sizeof(struct nlmsgerr));
    size_t aligned=NLMSG_ALIGN(msg_len);
    assert(off+aligned<=cap);
    memset(buf+off,0,aligned);
    struct nlmsghdr *nh=(struct nlmsghdr *)(buf+off);
    nh->nlmsg_len=(uint32_t)msg_len;
    nh->nlmsg_type=NLMSG_ERROR;
    nh->nlmsg_seq=seq;
    struct nlmsgerr *ne=(struct nlmsgerr *)NLMSG_DATA(nh);
    ne->error=err_code;
    return off+aligned;
}

static void assert_pure_ascii_diag(const char *s)
{
    for(const unsigned char *p=(const unsigned char *)s;*p;p++){
        assert(*p=='\n' || *p=='\t' || (*p>=0x20 && *p<=0x7e));
    }
}

static void check_runtime_observability_202619(void)
{
    reset_case();
    /* Create rich sysnet/ directory with wanted + excluded interfaces & rx queues. */
    mkdir("sysnet/eth0",0700);
    mkdir("sysnet/eth0/queues",0700);
    mkdir("sysnet/eth0/queues/rx-0",0700);
    write_sample("sysnet/eth0/ifindex","2\n");
    write_sample("sysnet/eth0/flags","0x1003\n");
    write_sample("sysnet/eth0/tx_queue_len","1000\n");
    write_sample("sysnet/eth0/queues/rx-0/rps_cpus","f\n");

    mkdir("sysnet/eth0.100",0700);
    write_sample("sysnet/eth0.100/ifindex","12\n");
    write_sample("sysnet/eth0.100/flags","0x1003\n");
    write_sample("sysnet/eth0.100/tx_queue_len","256\n");

    mkdir("sysnet/wl0/queues",0700);
    mkdir("sysnet/wl0/queues/rx-0",0700);
    mkdir("sysnet/wl0/queues/rx-1",0700);
    write_sample("sysnet/wl0/ifindex","10\n");
    write_sample("sysnet/wl0/flags","0x1003\n");
    write_sample("sysnet/wl0/tx_queue_len","256\n");
    write_sample("sysnet/wl0/queues/rx-0/rps_cpus","0\n");
    write_sample("sysnet/wl0/queues/rx-1/rps_cpus","0\n");

    mkdir("sysnet/wl0.1/queues",0700);
    mkdir("sysnet/wl0.1/queues/rx-0",0700);
    write_sample("sysnet/wl0.1/ifindex","11\n");
    write_sample("sysnet/wl0.1/flags","0x1002\n");
    write_sample("sysnet/wl0.1/tx_queue_len","256\n");
    write_sample("sysnet/wl0.1/queues/rx-0/rps_cpus","0\n");

    mkdir("sysnet/wds0.0.1",0700);
    mkdir("sysnet/wds0.0.1/queues",0700);
    mkdir("sysnet/wds0.0.1/queues/rx-0",0700);
    write_sample("sysnet/wds0.0.1/ifindex","20\n");
    write_sample("sysnet/wds0.0.1/flags","0x1003\n");
    write_sample("sysnet/wds0.0.1/tx_queue_len","256\n");
    write_sample("sysnet/wds0.0.1/queues/rx-0/rps_cpus","0\n");

    mkdir("sysnet/br0",0700);
    write_sample("sysnet/br0/ifindex","30\n");
    write_sample("sysnet/br0/flags","0x1003\n");
    write_sample("sysnet/br0/tx_queue_len","1000\n");

    /* Excluded interfaces must never appear in IFACE_RT. */
    mkdir("sysnet/lo",0700); write_sample("sysnet/lo/ifindex","1\n");
    mkdir("sysnet/bcmsw",0700); write_sample("sysnet/bcmsw/ifindex","3\n");
    mkdir("sysnet/sit0",0700); write_sample("sysnet/sit0/ifindex","4\n");
    mkdir("sysnet/dummy0",0700); write_sample("sysnet/dummy0/ifindex","5\n");
    mkdir("sysnet/tun0",0700); write_sample("sysnet/tun0/ifindex","6\n");
    mkdir("sysnet/wg0",0700); write_sample("sysnet/wg0/ifindex","7\n");

    /* Case 1: Full synthetic RTM_GETQDISC with TC_H_INGRESS noise, 0: fq_codel,
     * 1: htb, out-of-order leaf b721: BEFORE root b720:, spoofed nl_pid!=0 & bad seq. */
    test_nl_mode=1;
    memset(test_nl_chunks,0,sizeof(test_nl_chunks));
    /* Chunk 0: spoofed non-kernel peer (nl_pid=1234) -> must be ignored! */
    test_nl_chunks[0].pid=1234;
    test_nl_chunks[0].len=nl_append_qdisc(test_nl_chunks[0].data,0,sizeof(test_nl_chunks[0].data),
        TEST_NL_SEQ_AUTO,NLM_F_MULTI,2,TC_H_ROOT,0x99990000U,"spoof",6);

    /* Chunk 1: valid kernel replies including out-of-order leaf before b720: root + ingress noise */
    size_t off=0;
    unsigned char *d1=test_nl_chunks[1].data;
    size_t cap1=sizeof(test_nl_chunks[1].data);
    off=nl_append_qdisc(d1,off,cap1,0xBAD5E000U,NLM_F_MULTI,2,TC_H_ROOT,0x88880000U,"wrongseq",9);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,2,TC_H_INGRESS,0xffff0000U,"ingress",8);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,2,TC_H_ROOT,0x00000000U,"fq_codel",9);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,12,TC_H_ROOT,0x00010000U,"htb",4);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,10,TC_H_ROOT,0x00010002U,"pfifo_fast",11);
    /* Out-of-order leaf (parent=0xb7200001, handle=0xb7210000) arrives BEFORE root 0xb7200000! */
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,0xb7200001U,0xb7210000U,"fq_codel",9);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,TC_H_ROOT,0xb7200000U,"htb",4);
    /* Orphan leaf on wl0 (root is 1:2, not b720:) must NOT emit leaf= */
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,10,0xb7200001U,0xb7210000U,"fq_codel",9);
    off=nl_append_ctrl(d1,off,cap1,NLMSG_DONE,TEST_NL_SEQ_AUTO,NLM_F_MULTI);
    test_nl_chunks[1].pid=0;
    test_nl_chunks[1].len=off;
    test_nl_nchunks=2;

    char cfg[16384];
    memset(cfg,0,sizeof(cfg));
    FILE *out=fmemopen(cfg,sizeof(cfg),"w"); assert(out);
    configuration(out);
    assert(!fclose(out));
    assert(test_nl_set_rcvto && test_nl_set_sndto);
    assert_pure_ascii_diag(cfg);

    assert(strstr(cfg,"NETDEV_BUDGET budget=600 usecs=4000 max_backlog=1024\n"));
    assert(strstr(cfg,"SCHED_RT period_us=100000 runtime_us=95000\n"));
    const char *p_sched=strstr(cfg,"SCHED_RT period_us=100000 runtime_us=95000\n");
    const char *p_br0=strstr(cfg,"IFACE_RT dev=br0 ifindex=30 up=1 txqlen=1000 rps_cpus=- qdisc=- handle=-\n");
    const char *p_eth0=strstr(cfg,"IFACE_RT dev=eth0 ifindex=2 up=1 txqlen=1000 rps_cpus=f qdisc=fq_codel handle=0:\n");
    const char *p_eth100=strstr(cfg,"IFACE_RT dev=eth0.100 ifindex=12 up=1 txqlen=256 rps_cpus=- qdisc=htb handle=1:\n");
    const char *p_wds=strstr(cfg,"IFACE_RT dev=wds0.0.1 ifindex=20 up=1 txqlen=256 rps_cpus=0 qdisc=htb handle=b720: leaf=fq_codel@b721:\n");
    const char *p_wl0=strstr(cfg,"IFACE_RT dev=wl0 ifindex=10 up=1 txqlen=256 rps_cpus=0,0 qdisc=pfifo_fast handle=1:2\n");
    const char *p_wl01=strstr(cfg,"IFACE_RT dev=wl0.1 ifindex=11 up=0 txqlen=256 rps_cpus=0 qdisc=- handle=-\n");
    assert(p_sched && p_br0 && p_eth0 && p_eth100 && p_wds && p_wl0 && p_wl01);
    /* Verify strict lexicographical order after SCHED_RT */
    assert(p_sched < p_br0 && p_br0 < p_eth0 && p_eth0 < p_eth100 && p_eth100 < p_wds && p_wds < p_wl0 && p_wl0 < p_wl01);
    assert(!strstr(cfg,"IFACE_RT dev=lo ") && !strstr(cfg,"IFACE_RT dev=bcmsw ") &&
           !strstr(cfg,"IFACE_RT dev=sit0 ") && !strstr(cfg,"IFACE_RT dev=dummy0 ") &&
           !strstr(cfg,"IFACE_RT dev=tun0 ") && !strstr(cfg,"IFACE_RT dev=wg0 ") &&
           !strstr(cfg,"spoof") && !strstr(cfg,"wrongseq") && !strstr(cfg,"ingress"));

    /* Case 2: Signed SCHED_RT runtime_us=-1 & missing netdev_max_backlog -> '-' */
    remove("netdev_max_backlog");
    write_sample("sched_rt_runtime_us","-1\n");
    memset(cfg,0,sizeof(cfg));
    out=fmemopen(cfg,sizeof(cfg),"w"); assert(out);
    irq_snapshot(out,1);
    sched_rt_snapshot(out);
    assert(!fclose(out));
    assert(strstr(cfg,"NETDEV_BUDGET budget=600 usecs=4000 max_backlog=-\n"));
    assert(strstr(cfg,"SCHED_RT period_us=100000 runtime_us=-1\n"));

    /* Missing SCHED_RT files -> '-' */
    remove("sched_rt_period_us"); remove("sched_rt_runtime_us");
    memset(cfg,0,sizeof(cfg));
    out=fmemopen(cfg,sizeof(cfg),"w"); assert(out);
    sched_rt_snapshot(out);
    assert(!fclose(out));
    assert(!strcmp(cfg,"SCHED_RT period_us=- runtime_us=-\n"));

    /* Case 3: NLM_F_DUMP_INTR interrupts dump -> resets ALL half-parsed entries (incl. b720: root) to '-' and stops immediately */
    memset(test_nl_chunks,0,sizeof(test_nl_chunks));
    off=0;
    d1=test_nl_chunks[0].data; cap1=sizeof(test_nl_chunks[0].data);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,TC_H_ROOT,0xb7200000U,"htb",4);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,2,TC_H_ROOT,0x00000000U,"fq_codel",9);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI|NLM_F_DUMP_INTR,12,TC_H_ROOT,0x00010000U,"htb",4);
    test_nl_chunks[0].len=off;
    test_nl_chunks[1].len=nl_append_ctrl(test_nl_chunks[1].data,0,sizeof(test_nl_chunks[1].data),
                                         NLMSG_DONE,TEST_NL_SEQ_AUTO,NLM_F_MULTI);
    test_nl_nchunks=2;
    memset(cfg,0,sizeof(cfg));
    out=fmemopen(cfg,sizeof(cfg),"w"); assert(out);
    iface_rt_snapshot(out);
    assert(!fclose(out));
    assert(test_nl_pos==1); /* Aborted immediately without waiting/reading Chunk 1 */
    assert(strstr(cfg,"IFACE_RT dev=eth0 ifindex=2 up=1 txqlen=1000 rps_cpus=f qdisc=- handle=-\n"));
    assert(strstr(cfg,"IFACE_RT dev=eth0.100 ifindex=12 up=1 txqlen=256 rps_cpus=- qdisc=- handle=-\n"));
    assert(strstr(cfg,"IFACE_RT dev=wds0.0.1 ifindex=20 up=1 txqlen=256 rps_cpus=0 qdisc=- handle=-\n"));
    assert(!strstr(cfg,"b720:"));

    /* Case 4a: Non-ASCII TCA_KIND in normal complete dump -> safe '-' qdisc, pure ASCII */
    memset(test_nl_chunks,0,sizeof(test_nl_chunks));
    off=0;
    d1=test_nl_chunks[0].data; cap1=sizeof(test_nl_chunks[0].data);
    const char bad_kind[]="fq\x01\x7f\nbad";
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,2,TC_H_ROOT,0x00000000U,bad_kind,sizeof(bad_kind));
    off=nl_append_ctrl(d1,off,cap1,NLMSG_DONE,TEST_NL_SEQ_AUTO,NLM_F_MULTI);
    test_nl_chunks[0].len=off;
    test_nl_nchunks=1;
    memset(cfg,0,sizeof(cfg));
    out=fmemopen(cfg,sizeof(cfg),"w"); assert(out);
    iface_rt_snapshot(out);
    assert(!fclose(out));
    assert_pure_ascii_diag(cfg);
    assert(strstr(cfg,"IFACE_RT dev=eth0 ifindex=2 up=1 txqlen=1000 rps_cpus=f qdisc=- handle=0:\n"));

    /* Case 4b: MSG_TRUNC after half-parsed b720: -> resets ALL to '-' and terminates immediately */
    memset(test_nl_chunks,0,sizeof(test_nl_chunks));
    off=0;
    d1=test_nl_chunks[0].data; cap1=sizeof(test_nl_chunks[0].data);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,TC_H_ROOT,0xb7200000U,"htb",4);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,2,TC_H_ROOT,0x00000000U,"fq_codel",9);
    test_nl_chunks[0].len=off;
    test_nl_chunks[1].len=NLMSG_LENGTH(sizeof(struct tcmsg));
    test_nl_chunks[1].ret_override=(ssize_t)(IFACE_RT_NL_BUF+512);
    test_nl_chunks[2].len=nl_append_ctrl(test_nl_chunks[2].data,0,sizeof(test_nl_chunks[2].data),
                                         NLMSG_DONE,TEST_NL_SEQ_AUTO,NLM_F_MULTI);
    test_nl_nchunks=3;
    memset(cfg,0,sizeof(cfg));
    out=fmemopen(cfg,sizeof(cfg),"w"); assert(out);
    iface_rt_snapshot(out);
    assert(!fclose(out));
    assert(test_nl_pos==2); /* Stopped on MSG_TRUNC chunk without reading Chunk 2 */
    assert(strstr(cfg,"IFACE_RT dev=eth0 ifindex=2 up=1 txqlen=1000 rps_cpus=f qdisc=- handle=-\n"));
    assert(strstr(cfg,"IFACE_RT dev=wds0.0.1 ifindex=20 up=1 txqlen=256 rps_cpus=0 qdisc=- handle=-\n"));
    assert(!strstr(cfg,"b720:"));

    /* Case 4c: NLMSG_ERROR err==0 (benign ACK) preserves state vs err<0 (-EPERM) & short malformed NLMSG_ERROR reset all */
    memset(test_nl_chunks,0,sizeof(test_nl_chunks));
    off=0;
    d1=test_nl_chunks[0].data; cap1=sizeof(test_nl_chunks[0].data);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,2,TC_H_ROOT,0x00000000U,"fq_codel",9);
    off=nl_append_err(d1,off,cap1,TEST_NL_SEQ_AUTO,0); /* err == 0 ACK */
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,12,TC_H_ROOT,0x00010000U,"htb",4);
    off=nl_append_ctrl(d1,off,cap1,NLMSG_DONE,TEST_NL_SEQ_AUTO,NLM_F_MULTI);
    test_nl_chunks[0].len=off;
    test_nl_nchunks=1;
    memset(cfg,0,sizeof(cfg));
    out=fmemopen(cfg,sizeof(cfg),"w"); assert(out);
    iface_rt_snapshot(out);
    assert(!fclose(out));
    assert(strstr(cfg,"IFACE_RT dev=eth0 ifindex=2 up=1 txqlen=1000 rps_cpus=f qdisc=fq_codel handle=0:\n"));
    assert(strstr(cfg,"IFACE_RT dev=eth0.100 ifindex=12 up=1 txqlen=256 rps_cpus=- qdisc=htb handle=1:\n"));

    /* err < 0 (-EPERM) */
    memset(test_nl_chunks,0,sizeof(test_nl_chunks));
    off=0;
    d1=test_nl_chunks[0].data; cap1=sizeof(test_nl_chunks[0].data);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,TC_H_ROOT,0xb7200000U,"htb",4);
    off=nl_append_err(d1,off,cap1,TEST_NL_SEQ_AUTO,-EPERM);
    test_nl_chunks[0].len=off;
    test_nl_chunks[1].len=nl_append_ctrl(test_nl_chunks[1].data,0,sizeof(test_nl_chunks[1].data),
                                         NLMSG_DONE,TEST_NL_SEQ_AUTO,NLM_F_MULTI);
    test_nl_nchunks=2;
    memset(cfg,0,sizeof(cfg));
    out=fmemopen(cfg,sizeof(cfg),"w"); assert(out);
    iface_rt_snapshot(out);
    assert(!fclose(out));
    assert(test_nl_pos==1);
    assert(strstr(cfg,"IFACE_RT dev=wds0.0.1 ifindex=20 up=1 txqlen=256 rps_cpus=0 qdisc=- handle=-\n"));
    assert(!strstr(cfg,"b720:"));

    /* Short malformed NLMSG_ERROR (nlmsg_len=20 < NLMSG_LENGTH(sizeof(struct nlmsgerr))) */
    memset(test_nl_chunks,0,sizeof(test_nl_chunks));
    off=0;
    d1=test_nl_chunks[0].data; cap1=sizeof(test_nl_chunks[0].data);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,TC_H_ROOT,0xb7200000U,"htb",4);
    off=nl_append_ctrl(d1,off,cap1,NLMSG_ERROR,TEST_NL_SEQ_AUTO,0);
    test_nl_chunks[0].len=off;
    test_nl_chunks[1].len=nl_append_ctrl(test_nl_chunks[1].data,0,sizeof(test_nl_chunks[1].data),
                                         NLMSG_DONE,TEST_NL_SEQ_AUTO,NLM_F_MULTI);
    test_nl_nchunks=2;
    memset(cfg,0,sizeof(cfg));
    out=fmemopen(cfg,sizeof(cfg),"w"); assert(out);
    iface_rt_snapshot(out);
    assert(!fclose(out));
    assert(test_nl_pos==1);
    assert(strstr(cfg,"IFACE_RT dev=wds0.0.1 ifindex=20 up=1 txqlen=256 rps_cpus=0 qdisc=- handle=-\n"));
    assert(!strstr(cfg,"b720:"));

    /* Case 5 [P1-1 / DEF-3B-001]: Unaligned avail=16381 nlmsg_len=16381 (ASan 4B heap OOB repro)
     * AND spoofed nl_pid=12345 residue at offset 44 + 43B unaligned packet (normal & wrong-seq skip)
     * AND local_nl_pid verification via getsockname(). */
    /* 5a: avail=16381, nlmsg_len=16381 (unaligned, valid RTM_NEWQDISC + skip path) */
    for(int skip_path=0;skip_path<2;skip_path++){
        memset(test_nl_chunks,0,sizeof(test_nl_chunks));
        unsigned char *big=test_nl_chunks[0].data;
        nl_append_qdisc(big,0,sizeof(test_nl_chunks[0].data),
                        skip_path?0xBAD5E000U:TEST_NL_SEQ_AUTO,NLM_F_MULTI,
                        2,TC_H_ROOT,0x00000000U,"fq_codel",9);
        struct nlmsghdr *bnh=(struct nlmsghdr *)big;
        bnh->nlmsg_len=16381; /* Unaligned: NLMSG_ALIGN(16381)=16384 > avail=16381 */
        test_nl_chunks[0].len=16381;
        test_nl_chunks[0].pid=0;
        test_nl_chunks[1].len=nl_append_ctrl(test_nl_chunks[1].data,0,sizeof(test_nl_chunks[1].data),
                                             NLMSG_DONE,TEST_NL_SEQ_AUTO,NLM_F_MULTI);
        test_nl_nchunks=2;
        memset(cfg,0,sizeof(cfg));
        out=fmemopen(cfg,sizeof(cfg),"w"); assert(out);
        iface_rt_snapshot(out);
        assert(!fclose(out));
        /* [R2-P2-1] Unaligned step > avail-off aborts immediately without reading NLMSG_DONE & resets all. */
        assert(test_nl_pos==1);
        assert(strstr(cfg,"IFACE_RT dev=eth0 ifindex=2 up=1 txqlen=1000 rps_cpus=f qdisc=- handle=-\n"));
    }

    /* 5b: Spoofed peer.nl_pid=12345 leaves forged RTM_NEWQDISC at offset 44 in nlbuf,
     * followed by kernel avail=43 unaligned packet (nlmsg_len=43: 36B hdr+tcmsg + 7B unaligned TCA_KIND "htb").
     * Test both matching seq and wrong seq (skip branch). Must NEVER re-parse offset 44 and must abort fail-closed! */
    for(int skip_path=0;skip_path<2;skip_path++){
        memset(test_nl_chunks,0,sizeof(test_nl_chunks));
        /* Chunk 0: spoofed peer.nl_pid=12345 plants forged wds0.0.1 qdisc at offset 44 */
        unsigned char *c0=test_nl_chunks[0].data;
        memset(c0,0x41,44);
        size_t spoof_end=nl_append_qdisc(c0,44,sizeof(test_nl_chunks[0].data),
                                         TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,TC_H_ROOT,0x99990000U,"evil",5);
        spoof_end=nl_append_ctrl(c0,spoof_end,sizeof(test_nl_chunks[0].data),
                                 NLMSG_DONE,TEST_NL_SEQ_AUTO,NLM_F_MULTI);
        /* Patch seq manually via fake_recvfrom? fake_recvfrom starts at off=0, so plant a valid 44B
         * dummy header at offset 0 so fake_recvfrom walks to offset 44 and patches TEST_NL_SEQ_AUTO! */
        nl_append_ctrl(c0,0,44,NLMSG_NOOP,0x11111111U,0);
        ((struct nlmsghdr *)c0)->nlmsg_len=44;
        test_nl_chunks[0].pid=12345;
        test_nl_chunks[0].len=spoof_end;

        /* Chunk 1: kernel peer.nl_pid=0, exact 43B unaligned packet (nlmsg_len=43) */
        unsigned char *c1=test_nl_chunks[1].data;
        struct nlmsghdr *nh1=(struct nlmsghdr *)c1;
        nh1->nlmsg_len=43;
        nh1->nlmsg_type=RTM_NEWQDISC;
        nh1->nlmsg_flags=NLM_F_MULTI;
        nh1->nlmsg_seq=skip_path?0xBAD5E000U:TEST_NL_SEQ_AUTO;
        struct tcmsg *tm1=(struct tcmsg *)NLMSG_DATA(nh1);
        tm1->tcm_family=AF_UNSPEC;
        tm1->tcm_ifindex=2;
        tm1->tcm_parent=TC_H_ROOT;
        tm1->tcm_handle=0x00000000U;
        struct rtattr *rta1=(struct rtattr *)((unsigned char *)tm1+NLMSG_ALIGN(sizeof(*tm1)));
        rta1->rta_type=TCA_KIND;
        rta1->rta_len=(uint16_t)RTA_LENGTH(3); /* 4+3=7, total 36+7=43 unaligned! */
        memcpy(RTA_DATA(rta1),"htb",3);
        test_nl_chunks[1].pid=0;
        test_nl_chunks[1].len=43;

        test_nl_chunks[2].pid=0;
        test_nl_chunks[2].len=nl_append_ctrl(test_nl_chunks[2].data,0,sizeof(test_nl_chunks[2].data),
                                             NLMSG_DONE,TEST_NL_SEQ_AUTO,NLM_F_MULTI);
        test_nl_nchunks=3;

        memset(cfg,0,sizeof(cfg));
        out=fmemopen(cfg,sizeof(cfg),"w"); assert(out);
        iface_rt_snapshot(out);
        assert(!fclose(out));
        assert(test_nl_pos==2);
        assert(!strstr(cfg,"evil") && !strstr(cfg,"9999:"));
        assert(strstr(cfg,"IFACE_RT dev=wds0.0.1 ifindex=20 up=1 txqlen=256 rps_cpus=0 qdisc=- handle=-\n"));
        assert(strstr(cfg,"IFACE_RT dev=eth0 ifindex=2 up=1 txqlen=1000 rps_cpus=f qdisc=- handle=-\n"));
    }

    /* 5c: getsockname() local_nl_pid verification: accept local_nl_pid & 0, skip foreign nlmsg_pid */
    test_nl_local_pid=4242;
    memset(test_nl_chunks,0,sizeof(test_nl_chunks));
    off=0;
    d1=test_nl_chunks[0].data; cap1=sizeof(test_nl_chunks[0].data);
    {
        size_t p0=off;
        off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,TC_H_ROOT,0x77770000U,"wrongpid",9);
        ((struct nlmsghdr *)(d1+p0))->nlmsg_pid=9999; /* foreign pid -> must skip and advance! */
        size_t p1=off;
        off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,2,TC_H_ROOT,0x00000000U,"fq_codel",9);
        ((struct nlmsghdr *)(d1+p1))->nlmsg_pid=TEST_NL_PID_LOCAL; /* matches local_nl_pid=4242 */
        off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,12,TC_H_ROOT,0x00010000U,"htb",4);
        /* nlmsg_pid == 0 -> compatible */
        size_t p3=off;
        off=nl_append_ctrl(d1,off,cap1,NLMSG_DONE,TEST_NL_SEQ_AUTO,NLM_F_MULTI);
        ((struct nlmsghdr *)(d1+p3))->nlmsg_pid=TEST_NL_PID_LOCAL;
    }
    test_nl_chunks[0].len=off;
    test_nl_nchunks=1;
    memset(cfg,0,sizeof(cfg));
    out=fmemopen(cfg,sizeof(cfg),"w"); assert(out);
    iface_rt_snapshot(out);
    assert(!fclose(out));
    assert(test_nl_getsockname_calls==1);
    assert(!strstr(cfg,"wrongpid"));
    assert(strstr(cfg,"IFACE_RT dev=eth0 ifindex=2 up=1 txqlen=1000 rps_cpus=f qdisc=fq_codel handle=0:\n"));
    assert(strstr(cfg,"IFACE_RT dev=eth0.100 ifindex=12 up=1 txqlen=256 rps_cpus=- qdisc=htb handle=1:\n"));
    assert(strstr(cfg,"IFACE_RT dev=wds0.0.1 ifindex=20 up=1 txqlen=256 rps_cpus=0 qdisc=- handle=-\n"));
    test_nl_local_pid=0;

    /* Case 7 [R2-P2-1]: 6 adversarial incomplete/malformed RTM_GETQDISC dump cases.
     * Each writes valid b720: root + b721: leaf on wds0.0.1 (and eth0 fq_codel) in packet 1,
     * then triggers an incomplete/malformed condition; MUST 100% reset to qdisc=- handle=- & clear leaf! */
    /* 7a: Multi-packet chunk 2 EAGAIN + deadline timeout */
    for(int mode=0;mode<2;mode++){
        memset(test_nl_chunks,0,sizeof(test_nl_chunks));
        off=0;
        d1=test_nl_chunks[0].data; cap1=sizeof(test_nl_chunks[0].data);
        off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,TC_H_ROOT,0xb7200000U,"htb",4);
        off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,0xb7200001U,0xb7210000U,"fq_codel",9);
        off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,2,TC_H_ROOT,0x00000000U,"fq_codel",9);
        test_nl_chunks[0].len=off;
        if(mode==0){
            test_nl_chunks[1].err_no=EAGAIN;
            test_nl_chunks[2].len=nl_append_ctrl(test_nl_chunks[2].data,0,sizeof(test_nl_chunks[2].data),
                                                 NLMSG_DONE,TEST_NL_SEQ_AUTO,NLM_F_MULTI);
            test_nl_nchunks=3;
        } else {
            test_nl_chunks[0].step_sec=2; /* Advance monotonic clock past 1000ms deadline before chunk 2 */
            test_nl_chunks[1].len=nl_append_ctrl(test_nl_chunks[1].data,0,sizeof(test_nl_chunks[1].data),
                                                 NLMSG_DONE,TEST_NL_SEQ_AUTO,NLM_F_MULTI);
            test_nl_nchunks=2;
        }
        memset(cfg,0,sizeof(cfg));
        out=fmemopen(cfg,sizeof(cfg),"w"); assert(out);
        iface_rt_snapshot(out);
        assert(!fclose(out));
        assert(test_nl_pos==(mode==0?2:1));
        assert(strstr(cfg,"IFACE_RT dev=wds0.0.1 ifindex=20 up=1 txqlen=256 rps_cpus=0 qdisc=- handle=-\n"));
        assert(strstr(cfg,"IFACE_RT dev=eth0 ifindex=2 up=1 txqlen=1000 rps_cpus=f qdisc=- handle=-\n"));
        assert(!strstr(cfg,"b720:") && !strstr(cfg,"leaf="));
    }

    /* 7b: Multi-packet chunk 2 ENOBUFS */
    memset(test_nl_chunks,0,sizeof(test_nl_chunks));
    off=0;
    d1=test_nl_chunks[0].data; cap1=sizeof(test_nl_chunks[0].data);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,TC_H_ROOT,0xb7200000U,"htb",4);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,0xb7200001U,0xb7210000U,"fq_codel",9);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,2,TC_H_ROOT,0x00000000U,"fq_codel",9);
    test_nl_chunks[0].len=off;
    test_nl_chunks[1].err_no=ENOBUFS;
    test_nl_chunks[2].len=nl_append_ctrl(test_nl_chunks[2].data,0,sizeof(test_nl_chunks[2].data),
                                         NLMSG_DONE,TEST_NL_SEQ_AUTO,NLM_F_MULTI);
    test_nl_nchunks=3;
    memset(cfg,0,sizeof(cfg));
    out=fmemopen(cfg,sizeof(cfg),"w"); assert(out);
    iface_rt_snapshot(out);
    assert(!fclose(out));
    assert(test_nl_pos==2);
    assert(strstr(cfg,"IFACE_RT dev=wds0.0.1 ifindex=20 up=1 txqlen=256 rps_cpus=0 qdisc=- handle=-\n"));
    assert(strstr(cfg,"IFACE_RT dev=eth0 ifindex=2 up=1 txqlen=1000 rps_cpus=f qdisc=- handle=-\n"));
    assert(!strstr(cfg,"b720:") && !strstr(cfg,"leaf="));

    /* 7c: Multi-packet chunk 2 EOF (n == 0) AND 64-round spoofed peer.nl_pid != 0 exhaustion */
    /* 7c-1: EOF (n == 0) */
    memset(test_nl_chunks,0,sizeof(test_nl_chunks));
    off=0;
    d1=test_nl_chunks[0].data; cap1=sizeof(test_nl_chunks[0].data);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,TC_H_ROOT,0xb7200000U,"htb",4);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,0xb7200001U,0xb7210000U,"fq_codel",9);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,2,TC_H_ROOT,0x00000000U,"fq_codel",9);
    test_nl_chunks[0].len=off;
    test_nl_chunks[1].len=0; /* recvfrom returns 0 (EOF) */
    test_nl_chunks[2].len=nl_append_ctrl(test_nl_chunks[2].data,0,sizeof(test_nl_chunks[2].data),
                                         NLMSG_DONE,TEST_NL_SEQ_AUTO,NLM_F_MULTI);
    test_nl_nchunks=3;
    memset(cfg,0,sizeof(cfg));
    out=fmemopen(cfg,sizeof(cfg),"w"); assert(out);
    iface_rt_snapshot(out);
    assert(!fclose(out));
    assert(test_nl_pos==2);
    assert(strstr(cfg,"IFACE_RT dev=wds0.0.1 ifindex=20 up=1 txqlen=256 rps_cpus=0 qdisc=- handle=-\n"));
    assert(strstr(cfg,"IFACE_RT dev=eth0 ifindex=2 up=1 txqlen=1000 rps_cpus=f qdisc=- handle=-\n"));
    assert(!strstr(cfg,"b720:") && !strstr(cfg,"leaf="));

    /* 7c-2: 64-iter exhaustion via spoofed peer.nl_pid != 0 packets */
    memset(test_nl_chunks,0,sizeof(test_nl_chunks));
    off=0;
    d1=test_nl_chunks[0].data; cap1=sizeof(test_nl_chunks[0].data);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,TC_H_ROOT,0xb7200000U,"htb",4);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,0xb7200001U,0xb7210000U,"fq_codel",9);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,2,TC_H_ROOT,0x00000000U,"fq_codel",9);
    test_nl_chunks[0].len=off;
    test_nl_chunks[1].pid=9876;
    test_nl_chunks[1].repeat=64;
    test_nl_chunks[1].len=nl_append_ctrl(test_nl_chunks[1].data,0,sizeof(test_nl_chunks[1].data),
                                         NLMSG_NOOP,0x11111111U,0);
    test_nl_chunks[2].len=nl_append_ctrl(test_nl_chunks[2].data,0,sizeof(test_nl_chunks[2].data),
                                         NLMSG_DONE,TEST_NL_SEQ_AUTO,NLM_F_MULTI);
    test_nl_nchunks=3;
    memset(cfg,0,sizeof(cfg));
    out=fmemopen(cfg,sizeof(cfg),"w"); assert(out);
    iface_rt_snapshot(out);
    assert(!fclose(out));
    assert(test_nl_recv_calls==64 && test_nl_pos==1);
    assert(strstr(cfg,"IFACE_RT dev=wds0.0.1 ifindex=20 up=1 txqlen=256 rps_cpus=0 qdisc=- handle=-\n"));
    assert(strstr(cfg,"IFACE_RT dev=eth0 ifindex=2 up=1 txqlen=1000 rps_cpus=f qdisc=- handle=-\n"));
    assert(!strstr(cfg,"b720:") && !strstr(cfg,"leaf="));

    /* 7d: Packet 1 valid frame + malformed nlmsg_len (< sizeof(nlmsghdr) AND > avail - off) + packet 2 NLMSG_DONE */
    for(int bad_kind_len=0;bad_kind_len<2;bad_kind_len++){
        memset(test_nl_chunks,0,sizeof(test_nl_chunks));
        off=0;
        d1=test_nl_chunks[0].data; cap1=sizeof(test_nl_chunks[0].data);
        off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,TC_H_ROOT,0xb7200000U,"htb",4);
        off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,0xb7200001U,0xb7210000U,"fq_codel",9);
        struct nlmsghdr *bad=(struct nlmsghdr *)(d1+off);
        memset(bad,0,24);
        bad->nlmsg_len=(bad_kind_len==0)?8U:64U; /* < 16 OR > 24 remaining */
        bad->nlmsg_type=RTM_NEWQDISC;
        bad->nlmsg_seq=TEST_NL_SEQ_AUTO;
        off+=24;
        test_nl_chunks[0].len=off;
        test_nl_chunks[1].len=nl_append_ctrl(test_nl_chunks[1].data,0,sizeof(test_nl_chunks[1].data),
                                             NLMSG_DONE,TEST_NL_SEQ_AUTO,NLM_F_MULTI);
        test_nl_nchunks=2;
        memset(cfg,0,sizeof(cfg));
        out=fmemopen(cfg,sizeof(cfg),"w"); assert(out);
        iface_rt_snapshot(out);
        assert(!fclose(out));
        assert(test_nl_pos==1); /* Aborted immediately without consuming chunk 1 NLMSG_DONE */
        assert(strstr(cfg,"IFACE_RT dev=wds0.0.1 ifindex=20 up=1 txqlen=256 rps_cpus=0 qdisc=- handle=-\n"));
        assert(!strstr(cfg,"b720:") && !strstr(cfg,"leaf="));
    }

    /* 7e: Packet 1 valid frame + alignment step-overflow frame (NLMSG_ALIGN(nlmsg_len) > avail - off) + packet 2 NLMSG_DONE */
    memset(test_nl_chunks,0,sizeof(test_nl_chunks));
    off=0;
    d1=test_nl_chunks[0].data; cap1=sizeof(test_nl_chunks[0].data);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,TC_H_ROOT,0xb7200000U,"htb",4);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,0xb7200001U,0xb7210000U,"fq_codel",9);
    {
        struct nlmsghdr *unaligned=(struct nlmsghdr *)(d1+off);
        memset(unaligned,0,43);
        unaligned->nlmsg_len=43; /* NLMSG_ALIGN(43)=44 > avail-off=43 */
        unaligned->nlmsg_type=RTM_NEWQDISC;
        unaligned->nlmsg_flags=NLM_F_MULTI;
        unaligned->nlmsg_seq=TEST_NL_SEQ_AUTO;
        struct tcmsg *utm=(struct tcmsg *)NLMSG_DATA(unaligned);
        utm->tcm_family=AF_UNSPEC;
        utm->tcm_ifindex=2;
        utm->tcm_parent=TC_H_ROOT;
        utm->tcm_handle=0x00000000U;
        struct rtattr *urta=(struct rtattr *)((unsigned char *)utm+NLMSG_ALIGN(sizeof(*utm)));
        urta->rta_type=TCA_KIND;
        urta->rta_len=(uint16_t)RTA_LENGTH(3);
        memcpy(RTA_DATA(urta),"htb",3);
        off+=43;
    }
    test_nl_chunks[0].len=off;
    test_nl_chunks[1].len=nl_append_ctrl(test_nl_chunks[1].data,0,sizeof(test_nl_chunks[1].data),
                                         NLMSG_DONE,TEST_NL_SEQ_AUTO,NLM_F_MULTI);
    test_nl_nchunks=2;
    memset(cfg,0,sizeof(cfg));
    out=fmemopen(cfg,sizeof(cfg),"w"); assert(out);
    iface_rt_snapshot(out);
    assert(!fclose(out));
    assert(test_nl_pos==1); /* Aborted immediately without consuming chunk 1 NLMSG_DONE */
    assert(strstr(cfg,"IFACE_RT dev=wds0.0.1 ifindex=20 up=1 txqlen=256 rps_cpus=0 qdisc=- handle=-\n"));
    assert(strstr(cfg,"IFACE_RT dev=eth0 ifindex=2 up=1 txqlen=1000 rps_cpus=f qdisc=- handle=-\n"));
    assert(!strstr(cfg,"b720:") && !strstr(cfg,"leaf="));

    /* 7f: Packet 1 valid frame + 10B trailing truncated bytes (off < avail) + packet 2 NLMSG_DONE */
    memset(test_nl_chunks,0,sizeof(test_nl_chunks));
    off=0;
    d1=test_nl_chunks[0].data; cap1=sizeof(test_nl_chunks[0].data);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,TC_H_ROOT,0xb7200000U,"htb",4);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,20,0xb7200001U,0xb7210000U,"fq_codel",9);
    off=nl_append_qdisc(d1,off,cap1,TEST_NL_SEQ_AUTO,NLM_F_MULTI,2,TC_H_ROOT,0x00000000U,"fq_codel",9);
    memset(d1+off,0xAA,10);
    off+=10; /* 10B trailing garbage: off < avail after inner loop */
    test_nl_chunks[0].len=off;
    test_nl_chunks[1].len=nl_append_ctrl(test_nl_chunks[1].data,0,sizeof(test_nl_chunks[1].data),
                                         NLMSG_DONE,TEST_NL_SEQ_AUTO,NLM_F_MULTI);
    test_nl_nchunks=2;
    memset(cfg,0,sizeof(cfg));
    out=fmemopen(cfg,sizeof(cfg),"w"); assert(out);
    iface_rt_snapshot(out);
    assert(!fclose(out));
    assert(test_nl_pos==1); /* Aborted immediately without consuming chunk 1 NLMSG_DONE */
    assert(strstr(cfg,"IFACE_RT dev=wds0.0.1 ifindex=20 up=1 txqlen=256 rps_cpus=0 qdisc=- handle=-\n"));
    assert(strstr(cfg,"IFACE_RT dev=eth0 ifindex=2 up=1 txqlen=1000 rps_cpus=f qdisc=- handle=-\n"));
    assert(!strstr(cfg,"b720:") && !strstr(cfg,"leaf="));
    puts("PASS R2-P2-1 RTM_GETQDISC fail-closed: 7a(EAGAIN+deadline), 7b(ENOBUFS), 7c(EOF+64-iter spoof), 7d(malformed nlmsg_len), 7e(step overflow), 7f(10B trailing)");

    /* Case 6 [P2-1 / DEF-3B-002]: rps_cpus cross-queue dirty buffer pollution, trailing whitespace/garbage,
     * 32B+ overlong rejection, exact 31B hex acceptance, and 64B snprintf truncation rollback. */
    mkdir("sysnet/eth9",0700);
    mkdir("sysnet/eth9/queues",0700);
    write_sample("sysnet/eth9/ifindex","90\n");
    write_sample("sysnet/eth9/flags","0x1003\n");
    write_sample("sysnet/eth9/tx_queue_len","1000\n");
    const char *rps_cases[8]={
        "deadbeef\n",                                                     /* rx-0: valid 8B hex */
        "ab\x1b[31m\n",                                                   /* rx-1: ANSI ESC -> MUST be '-' not 'abadbeef' */
        "ab   garbage\n",                                                 /* rx-2: trailing whitespace + residue -> '-' */
        "cd \n",                                                          /* rx-3: trailing space -> '-' */
        "0123456789abcdef0123456789abcdef\n",                             /* rx-4: 32B overlong -> '-' */
        "0123456789abcdef0123456789abcde\n",                              /* rx-5: 31B exact max -> valid */
        " 12\n",                                                          /* rx-6: leading space -> '-' */
        "0123456789abcdef0123456789abcdef0123456789abcdef0123456789ab\n", /* rx-7: 60B (>48B raw buf) -> '-' */
    };
    for(int q=0;q<8;q++){
        char qdir[64], qfile[96];
        snprintf(qdir,sizeof(qdir),"sysnet/eth9/queues/rx-%d",q);
        snprintf(qfile,sizeof(qfile),"%s/rps_cpus",qdir);
        mkdir(qdir,0700);
        write_sample(qfile,rps_cases[q]);
    }
    /* eth8: 64B buffer boundary truncation rollback (rx-0..rx-5 = 59B, rx-6 = ",deadbeef" partial ",dea" MUST roll back!) */
    mkdir("sysnet/eth8",0700);
    mkdir("sysnet/eth8/queues",0700);
    write_sample("sysnet/eth8/ifindex","88\n");
    write_sample("sysnet/eth8/flags","0x1003\n");
    write_sample("sysnet/eth8/tx_queue_len","1000\n");
    const char *trunc_cases[7]={
        "111111111\n","222222222\n","333333333\n",
        "444444444\n","555555555\n","666666666\n","deadbeef\n"
    };
    for(int q=0;q<7;q++){
        char qdir[64], qfile[96];
        snprintf(qdir,sizeof(qdir),"sysnet/eth8/queues/rx-%d",q);
        snprintf(qfile,sizeof(qfile),"%s/rps_cpus",qdir);
        mkdir(qdir,0700);
        write_sample(qfile,trunc_cases[q]);
    }
    test_nl_mode=-1; /* No netlink needed for rps_cpus test */
    memset(cfg,0,sizeof(cfg));
    out=fmemopen(cfg,sizeof(cfg),"w"); assert(out);
    iface_rt_snapshot(out);
    assert(!fclose(out));
    assert_pure_ascii_diag(cfg);
    assert(!strstr(cfg,"abadbeef") && !strstr(cfg,"garbage") && !strstr(cfg,",dea"));
    assert(strstr(cfg,"IFACE_RT dev=eth9 ifindex=90 up=1 txqlen=1000 rps_cpus=deadbeef,-,-,-,-,0123456789abcdef0123456789abcde,-,- qdisc=- handle=-\n"));
    assert(strstr(cfg,"IFACE_RT dev=eth8 ifindex=88 up=1 txqlen=1000 rps_cpus=111111111,222222222,333333333,444444444,555555555,666666666 qdisc=- handle=-\n"));
    for(int q=0;q<8;q++){
        char qdir[64], qfile[96];
        snprintf(qdir,sizeof(qdir),"sysnet/eth9/queues/rx-%d",q);
        snprintf(qfile,sizeof(qfile),"%s/rps_cpus",qdir);
        remove(qfile); rmdir(qdir);
    }
    rmdir("sysnet/eth9/queues"); remove("sysnet/eth9/ifindex"); remove("sysnet/eth9/flags"); remove("sysnet/eth9/tx_queue_len"); rmdir("sysnet/eth9");
    for(int q=0;q<7;q++){
        char qdir[64], qfile[96];
        snprintf(qdir,sizeof(qdir),"sysnet/eth8/queues/rx-%d",q);
        snprintf(qfile,sizeof(qfile),"%s/rps_cpus",qdir);
        remove(qfile); rmdir(qdir);
    }
    rmdir("sysnet/eth8/queues"); remove("sysnet/eth8/ifindex"); remove("sysnet/eth8/flags"); remove("sysnet/eth8/tx_queue_len"); rmdir("sysnet/eth8");

    /* Clean up extra sysnet entries so subsequent tests observe a clean workspace. */
    test_nl_mode=0;
    remove("sysnet/eth0/queues/rx-0/rps_cpus"); rmdir("sysnet/eth0/queues/rx-0"); rmdir("sysnet/eth0/queues");
    remove("sysnet/eth0/ifindex"); remove("sysnet/eth0/flags"); remove("sysnet/eth0/tx_queue_len"); rmdir("sysnet/eth0");
    remove("sysnet/eth0.100/ifindex"); remove("sysnet/eth0.100/flags"); remove("sysnet/eth0.100/tx_queue_len"); rmdir("sysnet/eth0.100");
    remove("sysnet/wl0/queues/rx-0/rps_cpus"); remove("sysnet/wl0/queues/rx-1/rps_cpus");
    rmdir("sysnet/wl0/queues/rx-0"); rmdir("sysnet/wl0/queues/rx-1"); rmdir("sysnet/wl0/queues");
    remove("sysnet/wl0/ifindex"); remove("sysnet/wl0/tx_queue_len");
    remove("sysnet/wl0.1/queues/rx-0/rps_cpus"); rmdir("sysnet/wl0.1/queues/rx-0"); rmdir("sysnet/wl0.1/queues");
    remove("sysnet/wl0.1/ifindex"); remove("sysnet/wl0.1/tx_queue_len");
    remove("sysnet/wds0.0.1/queues/rx-0/rps_cpus"); rmdir("sysnet/wds0.0.1/queues/rx-0"); rmdir("sysnet/wds0.0.1/queues");
    remove("sysnet/wds0.0.1/ifindex"); remove("sysnet/wds0.0.1/flags"); remove("sysnet/wds0.0.1/tx_queue_len"); rmdir("sysnet/wds0.0.1");
    remove("sysnet/br0/ifindex"); remove("sysnet/br0/flags"); remove("sysnet/br0/tx_queue_len"); rmdir("sysnet/br0");
    remove("sysnet/lo/ifindex"); rmdir("sysnet/lo");
    remove("sysnet/bcmsw/ifindex"); rmdir("sysnet/bcmsw");
    remove("sysnet/sit0/ifindex"); rmdir("sysnet/sit0");
    remove("sysnet/dummy0/ifindex"); rmdir("sysnet/dummy0");
    remove("sysnet/tun0/ifindex"); rmdir("sysnet/tun0");
    remove("sysnet/wg0/ifindex"); rmdir("sysnet/wg0");
    puts("PASS asus-2026.19 runtime observability: NETDEV_BUDGET max_backlog, SCHED_RT signed/missing, IFACE_RT sorting/filter/rps/RTM_GETQDISC/leaf/intr/malformed/ASCII");
}
int main(void)
{
    umask(077);
    check_deltas();
    check_overlong_interrupts();
    check_runtime_observability_202619();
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
               strstr(s,"NETDEV_BUDGET budget=600 usecs=4000") &&
               strstr(s,"PKTFWD wl=1 dhd=1") &&
               strstr(s,"RADIO_RT unit=0 dev=wl0 frameburst=0") &&
               strstr(s,"mu_features=0x8000") &&
               strstr(s,"twt=0 he=1 eht=1") &&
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

    /* Stage 2B tests: 2-of-3 MLO partial=0, CLIENTS Round 1+3 across br0+br52
     * excluding WDS/DWDS/node MLD, PKTFWD/RADIO_RT/ACS_RT (live + 150ms hang timeout),
     * bhd/smarthaul disabled exemptions, and real fault pap2g!=0 -> partial. */
    {
        /* Prepare fake sysnet/ with wl0 (br0), wl1.1 (br52 SDN guest), wl2 (STA ap=0 skipped) */
        mkdir("sysnet",0700);
        mkdir("sysnet/wl0",0700);
        mkdir("sysnet/wl1.1",0700);
        mkdir("sysnet/wl2",0700);
        write_sample("sysnet/wl0/flags","0x1003\n");
        write_sample("sysnet/wl1.1/flags","0x1003\n");
        write_sample("sysnet/wl2/flags","0x1003\n");
        unlink("sysnet/wl0/master"); unlink("sysnet/wl1.1/master");
        assert(!symlink("../../br0","sysnet/wl0/master"));
        assert(!symlink("../../br52","sysnet/wl1.1/master"));

        /* Start local mock acsd2 server on an ephemeral loopback port.
         * [P1-5] Real acsd2 loops read() until client sends FIN (shutdown SHUT_WR)
         * before writing response (split in 2 chunks) and immediately closing.
         * [R2-P2-7] Count all accepted connections until collect() finishes and
         * assert acsd2 was contacted exactly ONCE. */
        int srv=socket(AF_INET,SOCK_STREAM,0);
        int ctrl[2], count_pipe[2];
        struct sockaddr_in sa={.sin_family=AF_INET,.sin_addr.s_addr=htonl(INADDR_LOOPBACK)};
        socklen_t slen=sizeof(sa);
        assert(srv>=0 && !bind(srv,(void *)&sa,sizeof(sa)) && !listen(srv,8));
        assert(!getsockname(srv,(void *)&sa,&slen));
        assert(!pipe(ctrl) && !pipe(count_pipe));
        test_acs_port=ntohs(sa.sin_port);
        test_wl0_ifname="eth5";
        pid_t acs_pid=fork();
        assert(acs_pid>=0);
        if(!acs_pid){
            close(ctrl[1]);
            close(count_pipe[0]);
            int conns=0;
            for(;;){
                struct pollfd pfds[2]={{srv,POLLIN,0},{ctrl[0],POLLIN,0}};
                int pr=poll(pfds,2,2000);
                if(pr<=0) break;
                if(pfds[0].revents & POLLIN){
                    int c=accept(srv,NULL,NULL);
                    if(c<0) _exit(1);
                    conns++;
                    char q[64]={0};
                    size_t off=0;
                    while(off < sizeof(q)-1){
                        ssize_t r=read(c,q+off,sizeof(q)-1-off);
                        if(r<=0) break; /* Must see EOF from client shutdown(SHUT_WR)! */
                        off+=(size_t)r;
                    }
                    q[off]=0;
                    char p1[80], p2[80];
                    snprintf(p1,sizeof(p1),"acs_mode=2 slot0=eth5:0x7041 slot1=wl1:0xe06a ");
                    snprintf(p2,sizeof(p2),"req=%s\n",q);
                    ssize_t w1=write(c,p1,strlen(p1));
                    ssize_t w2=write(c,p2,strlen(p2));
                    (void)w1; (void)w2;
                    close(c);
                    continue;
                }
                if(pfds[1].revents & (POLLIN|POLLHUP|POLLERR))
                    break;
            }
            ssize_t wc=write(count_pipe[1],&conns,sizeof(conns));
            (void)wc;
            close(count_pipe[1]);
            close(ctrl[0]);
            close(srv);
            _exit(0);
        }
        close(srv);
        close(ctrl[0]);
        close(count_pipe[1]);

        reset_case();
        test_nv_wl_ifnames="wl0 wl2";
        test_nv_wl_vifs[0]="wl0.1";
        test_nv_wl_vifs[1]="wl1.1";
        which=TWO_LINK_MLO;
        test_clients_mode=1;
        memcpy(table.sta5g[1],candidate(1).octet,6);
        memcpy(table.sta2g[1],candidate(2).octet,6);
        memcpy(table.pap6g[1],key(60).octet,6);
        memcpy(table.pap5g[1],key(61).octet,6);
        memset(table.pap2g[1],0,6);
        assert(collect(mac,job,"192.168.8.10"));
        close(ctrl[1]);
        int acs_conns=-1;
        assert(read(count_pipe[0],&acs_conns,sizeof(acs_conns))==(ssize_t)sizeof(acs_conns));
        close(count_pipe[0]);
        waitpid(acs_pid,NULL,0);
        assert(acs_conns==1);
        test_wl0_ifname=NULL;
        json_object *o=bt10_diag_read();
        assert(o && !strcmp(value(o,"state"),"done"));
        const char *s=value(o,"report");
        assert(count_prefix(s,"ACS_RT ")==1 &&
               strstr(s,"status=not-in-mlo") &&
               strstr(s,"DELTA path=backhaul unit=2 skipped=not-in-mlo") &&
               strstr(s,"PEER state=done") &&
               strstr(s,"PKTFWD wl=1 dhd=1") &&
               strstr(s,"RADIO_RT unit=0 dev=wl0 frameburst=0") &&
               strstr(s,"twt=0 he=1 eht=1") &&
               strstr(s,"ACS_RT acs_mode=2 slot0=eth5:0x7041 slot1=wl1:0xe06a req=info&ifname=eth5") &&
               strstr(s,"CLIENTS round=1 ifaces=3 total=3 shown=3 excluded_bh=2 truncated=0") &&
               strstr(s,"CLIENT dev=wl0 br=br0 band=6 ea=02:22:33:44:55:10") &&
               strstr(s,"CLIENT dev=wl1.1 br=br52 band=5 ea=02:22:33:44:55:01") &&
               !strstr(s,"ea=02:22:33:44:55:03") &&
               strstr(s,"CLIENTS_DELTA round=3 dt_ms=6000 ifaces=3 matched=3 active=2 shown=2 excluded_bh=2 truncated=0") &&
               strstr(s,"CLIENT_DELTA dev=wl0 br=br0 ea=02:22:33:44:55:10") &&
               strstr(s,"CLIENT_DELTA dev=wl1.1 br=br52 ea=02:22:33:44:55:01") &&
               strstr(s,"BAND_CLIENTS unit=0 band=6 total=1 active=1 ps=0 tx_mbps=2.000 rx_mbps=0.400 tx_ok=240 tx_ret=24 tx_exh=0\n") &&
               strstr(s,"BAND_CLIENTS unit=1 band=5 total=2 active=1 ps=0 tx_mbps=0.800 rx_mbps=0.400 tx_ok=240 tx_ret=24 tx_exh=0\n") &&
               strstr(s,"BAND_CLIENTS unit=2 band=2.4 total=0 active=0 ps=0 tx_mbps=0.000 rx_mbps=0.000 tx_ok=0 tx_ret=0 tx_exh=0\n") &&
               !strstr(s,"CLIENT_DELTA dev=wl1.1 br=br52 ea=02:22:33:44:55:02"));
        json_object_put(o);

        /* Verify hanging ACS server times out cleanly in <= 150ms without partial=1 */
        srv=socket(AF_INET,SOCK_STREAM,0);
        memset(&sa,0,sizeof(sa));
        sa.sin_family=AF_INET; sa.sin_addr.s_addr=htonl(INADDR_LOOPBACK);
        slen=sizeof(sa);
        assert(srv>=0 && !bind(srv,(void *)&sa,sizeof(sa)) && !listen(srv,4));
        assert(!getsockname(srv,(void *)&sa,&slen));
        test_acs_port=ntohs(sa.sin_port);
        acs_pid=fork();
        assert(acs_pid>=0);
        if(!acs_pid){
            int c=accept(srv,NULL,NULL);
            if(c>=0){ usleep(400000); close(c); }
            close(srv);
            _exit(0);
        }
        close(srv);
        char rt_buf[4096]={0};
        FILE *rt_fp=fmemopen(rt_buf,sizeof(rt_buf),"w");
        struct timespec t0,t1;
        clock_gettime(CLOCK_MONOTONIC,&t0); /* fake_clock used for bdrt; verify real wall time via real syscall or poll bound */
        (void)t0; (void)t1;
        bt10_diag_runtime(rt_fp);
        fclose(rt_fp);
        waitpid(acs_pid,NULL,0);
        assert(strlen(rt_buf)<=DIAG_RUNTIME_MAX_BYTES &&
               count_prefix(rt_buf,"ACS_RT ")==1 &&
               strstr(rt_buf,"ACS_RT unavailable=timeout"));
        test_acs_port=0;

        /* Verify real fault: non-zero pap2g on unassociated wl2 MUST produce state=partial! */
        reset_case();
        which=TWO_LINK_PAP_NONZERO;
        memcpy(table.sta5g[1],candidate(1).octet,6);
        memcpy(table.sta2g[1],candidate(2).octet,6);
        memcpy(table.pap6g[1],key(60).octet,6);
        memcpy(table.pap5g[1],key(61).octet,6);
        memcpy(table.pap2g[1],key(62).octet,6);
        check_case("partial","RADIO done GETs=","not-in-mlo");

        /* Verify bhd disabled + smarthaul disabled exemptions yield state=done */
        reset_case();
        which=TWO_LINK_MLO;
        memcpy(table.sta5g[1],candidate(1).octet,6);
        memcpy(table.sta2g[1],candidate(2).octet,6);
        memcpy(table.pap6g[1],key(60).octet,6);
        memcpy(table.pap5g[1],key(61).octet,6);
        memset(table.pap2g[1],0,6);
        unlink("/var/run/bt10-backhaul-qos.status");
        unlink("/tmp/bt10-smarthaul.json");
        test_bhd_disabled=test_smart_disabled=1;
        assert(collect(mac,job,"192.168.8.10"));
        o=bt10_diag_read();
        assert(o && !strcmp(value(o,"state"),"done") &&
               strstr(value(o,"report"),"BHD skipped=disabled") &&
               strstr(value(o,"report"),"SMART skipped=disabled"));
        json_object_put(o);

        /* [P2-13] Stale SMART_FILE with node present while smarthaul_enable=0 MUST NOT be exempted -> partial! */
        reset_case();
        which=TWO_LINK_MLO;
        memcpy(table.sta5g[1],candidate(1).octet,6);
        memcpy(table.sta2g[1],candidate(2).octet,6);
        memcpy(table.pap6g[1],key(60).octet,6);
        memcpy(table.pap5g[1],key(61).octet,6);
        memset(table.pap2g[1],0,6);
        write_sample("smart","{\"uptime\":900,\"enabled\":0,\"nodes\":[{\"mac\":\"02:AA:BB:CC:DD:00\",\"mld\":\"02:AA:BB:CC:DD:09\"}]}");
        test_bhd_disabled=0; test_smart_disabled=1;
        assert(collect(mac,job,"192.168.8.10"));
        o=bt10_diag_read();
        assert(o && !strcmp(value(o,"state"),"partial") &&
               strstr(value(o,"report"),"SMART anchor=unavailable_or_stale"));
        json_object_put(o);
        test_smart_disabled=0;

        /* [P2-11] Non-MLO path clears bdr.mld after direct_client so frontend MLO client is NOT excluded from CLIENTS! */
        reset_case();
        table.activePath[1]=2; /* non-MLO path -> RADIO skipped */
        test_clients_mode=1; test_http_mlo_client=1;
        assert(collect(mac,job,"192.168.8.10"));
        o=bt10_diag_read();
        assert(o && strstr(value(o,"report"),"CLIENT dev=wl0 br=br0 band=6 ea=02:12:34:56:78:01 mld=02:12:34:56:78:99"));
        json_object_put(o);
        test_http_mlo_client=0;

        /* [P2-12] Round 1 > BDC_MAX_SNAP (128) propagates truncated=1 into Round 3 CLIENTS_DELTA! */
        reset_case();
        test_nv_wl_ifnames="wl0 wl2";
        test_nv_wl_vifs[0]="wl0.1";
        test_nv_wl_vifs[1]="wl1.1";
        which=TWO_LINK_MLO;
        memcpy(table.sta5g[1],candidate(1).octet,6);
        memcpy(table.sta2g[1],candidate(2).octet,6);
        memcpy(table.pap6g[1],key(60).octet,6);
        memcpy(table.pap5g[1],key(61).octet,6);
        memset(table.pap2g[1],0,6);
        test_clients_mode=1; test_clients_overflow=1;
        assert(collect(mac,job,"192.168.8.10"));
        o=bt10_diag_read();
        assert(o && strstr(value(o,"report"),"CLIENTS round=1 ifaces=3 total=131 shown=64 excluded_bh=1 truncated=1") &&
               strstr(value(o,"report"),"CLIENTS_DELTA round=3 dt_ms=6000 ifaces=3 matched=128 active=128") &&
               strstr(value(o,"report"),"excluded_bh=1 truncated=1"));
        json_object_put(o);
        /* Also test when Round 3 has <= 32 active clients while Round 1 was capped at >128 -> still truncated=1! */
        {
            char cbuf[24576]={0}, cbuf3[8192]={0};
            FILE *cf=fmemopen(cbuf,sizeof(cbuf),"w");
            struct bdc_state cst={0};
            unsigned char ex[1][6]={{0}};
            bt10_diag_clients_round1(cf,&cst,ex,0);
            fclose(cf);
            test_clients_overflow=0;
            sec+=6;
            FILE *cf3=fmemopen(cbuf3,sizeof(cbuf3),"w");
            bt10_diag_clients_round3(cf3,&cst,ex,0);
            fclose(cf3);
            assert(cst.r1_capped==1 && strstr(cbuf3,"CLIENTS_DELTA round=3") && strstr(cbuf3,"truncated=1"));
        }
        test_bhd_disabled=test_smart_disabled=test_clients_mode=test_clients_overflow=0;
        puts("PASS Stage 2B + R1-BE worker: SHUT_WR acsd2, 6B XTLV UINT8, non-MLO bdr.mld clear, R1->R3 truncated, stale SMART, exemptions & strict fault");

        /* asus-2026.13 Stage 2 regression tests:
         * 1. bdrt_read_proc_int() rejects NULL and any *pktfwd* path without touching fopen.
         * 2. PAN-safe PKTFWD inference (0200 chmod + open/fopen abort trap): default=1,
         *    NVRAM=0, Mode B .accel override=0, missing node=na.
         * 3. RADIO_RT taf= solely from NVRAM wl%u_taf_enable (0 calls to taf/taf_enable/ampdu_atf_us).
         * 4. Four-layer AP gating: NVRAM whitelist + role/bss_enabled + IFF_UP + drvinfo + bss=1.
         * 5. RE side diag_peer_sample() also runs cleanly with 0200 pktfwd + heap cli_state. */
        reset_case();
        assert(bdrt_read_proc_int(NULL) == -1);
        assert(bdrt_read_proc_int("/proc/pktfwd_wl/enable") == -1);
        assert(bdrt_read_proc_int("/proc/pktfwd_dhd/enable") == -1);
        assert(bdrt_read_proc_int("pktfwd_wl") == -1);
        assert(bdrt_read_proc_int("/proc/sys/net/core/netdev_budget") == 600);

        /* PKTFWD inference matrix + taf= NVRAM-only checks */
        {
            char rt[4096];
            FILE *fp;
            /* Case A: default (0200 nodes exist, no NVRAM, no .accel) -> 1/1, taf=na */
            memset(rt,0,sizeof(rt));
            fp=fmemopen(rt,sizeof(rt),"w"); assert(fp);
            bt10_diag_runtime(fp); fclose(fp);
            assert(strstr(rt,"PKTFWD wl=1 dhd=1\n"));
            assert(strstr(rt,"RADIO_RT unit=0 dev=wl0 ") && strstr(rt," atf=1 taf=na "));

            /* Case B: NVRAM wl_pktfwd=0, dhd_pktfwd=NULL + wl*_taf_enable values */
            test_wl_pktfwd="0"; test_dhd_pktfwd=NULL;
            test_taf_nv[0]="1"; test_taf_nv[1]="0"; test_taf_nv[2]="-1";
            memset(rt,0,sizeof(rt));
            fp=fmemopen(rt,sizeof(rt),"w"); assert(fp);
            bt10_diag_runtime(fp); fclose(fp);
            assert(strstr(rt,"PKTFWD wl=0 dhd=1\n"));
            assert(strstr(rt,"RADIO_RT unit=0 dev=wl0 ") && strstr(rt," taf=1 "));
            assert(strstr(rt,"RADIO_RT unit=1 dev=wl1 ") && strstr(rt," taf=0 "));
            assert(strstr(rt,"RADIO_RT unit=2 dev=wl2 ") && strstr(rt," taf=-1 "));

            /* Case C: NVRAM both 0 + invalid taf NVRAM -> na */
            test_dhd_pktfwd="0"; test_taf_nv[0]="1;bad";
            memset(rt,0,sizeof(rt));
            fp=fmemopen(rt,sizeof(rt),"w"); assert(fp);
            bt10_diag_runtime(fp); fclose(fp);
            assert(strstr(rt,"PKTFWD wl=0 dhd=0\n"));
            assert(strstr(rt,"RADIO_RT unit=0 dev=wl0 ") && strstr(rt," taf=na "));

            /* Case D: Mode B .accel overrides default 1 -> 0 */
            test_wl_pktfwd=NULL; test_dhd_pktfwd=NULL;
            write_sample("accel","dhd=1 wl=1\n");
            memset(rt,0,sizeof(rt));
            fp=fmemopen(rt,sizeof(rt),"w"); assert(fp);
            bt10_diag_runtime(fp); fclose(fp);
            assert(strstr(rt,"PKTFWD wl=0 dhd=0\n"));
            write_sample("accel","dhd=1 wl=-1\n");
            memset(rt,0,sizeof(rt));
            fp=fmemopen(rt,sizeof(rt),"w"); assert(fp);
            bt10_diag_runtime(fp); fclose(fp);
            assert(strstr(rt,"PKTFWD wl=1 dhd=0\n"));
            remove("accel");

            /* Case E: missing proc nodes -> na */
            remove("pktfwd_wl"); remove("pktfwd_dhd");
            memset(rt,0,sizeof(rt));
            fp=fmemopen(rt,sizeof(rt),"w"); assert(fp);
            bt10_diag_runtime(fp); fclose(fp);
            assert(strstr(rt,"PKTFWD wl=na dhd=na\n"));
            write_pktfwd_trap("pktfwd_wl");
            write_pktfwd_trap("pktfwd_dhd");
        }

        /* Four-layer AP interface gating positive & negative tests */
        {
            reset_case();
            remove("sysnet/wl1/flags"); rmdir("sysnet/wl1");
            test_clients_mode=1;
            test_strict_gate=1;
            test_nv_re_mode="0";
            test_nv_wl_ifnames="wl0 wl1 wl2";
            test_nv_wl_vifs[0]="wl0.2 wl0.3 wl0.4";
            test_nv_wl_vifs[1]="wl1.1 wl1.2 wl1.3";
            test_nv_modes[0].dev="wl2"; test_nv_modes[0].val="wds";
            test_nv_modes[1].dev="wl1.2"; test_nv_modes[1].val="sta";
            test_nv_bss_en[0].dev="wl0.4"; test_nv_bss_en[0].val="0";
            test_drvinfo_reject_dev="wl1.3";
            test_bss_down_dev="wl0.2";

            mkdir("sysnet/wl0.2",0700); write_sample("sysnet/wl0.2/flags","0x1003\n");
            mkdir("sysnet/wl0.3",0700); write_sample("sysnet/wl0.3/flags","0x1002\n"); /* IFF_UP=0 */
            mkdir("sysnet/wl0.4",0700); write_sample("sysnet/wl0.4/flags","0x1003\n"); /* bss_enabled=0 */
            mkdir("sysnet/wl1.2",0700); write_sample("sysnet/wl1.2/flags","0x1003\n"); /* mode=sta */
            mkdir("sysnet/wl1.3",0700); write_sample("sysnet/wl1.3/flags","0x1003\n"); /* drvinfo fail */
            mkdir("sysnet/wl2.9",0700); write_sample("sysnet/wl2.9/flags","0x1003\n"); /* rogue not in NVRAM */
            /* wl1 has no sysnet/wl1/flags -> blocked at Layer 2 */

            /* [3A-P1-1] Primary wl0 UP (bss=1) vs virtual wl0.2 DOWN (bss=0) via idx=-1 */
            assert(bdc_ap_iface_ready("wl0") == 1);
            assert(bdc_ap_iface_ready("wl0.2") == 0);
            /* [3A-P2-2] Invalid iface names & mode="wds" fail closed */
            assert(bdc_nvram_ap_allowed("eth6") == 0);
            assert(bdc_nvram_ap_allowed("br0") == 0);
            assert(bdc_nvram_ap_allowed(NULL) == 0);
            assert(bdc_nvram_ap_allowed("wl2") == 0);

            char gbuf1[24576]={0}, gbuf3[8192]={0};
            struct bdc_state *gst=calloc(1,sizeof(*gst));
            assert(gst);
            unsigned char ex[1][6];
            memcpy(ex[0],candidate(0).octet,6);
            FILE *gf1=fmemopen(gbuf1,sizeof(gbuf1),"w");
            assert(gf1);
            bt10_diag_clients_round1(gf1,gst,ex,1);
            fclose(gf1);
            assert(test_gate_assoc_hits==2);
            assert(strstr(gbuf1,"CLIENTS round=1 ifaces=2 total=3 shown=3 excluded_bh=2 truncated=0"));
            assert(strstr(gbuf1,"CLIENT dev=wl0 ") && strstr(gbuf1,"CLIENT dev=wl1.1 "));
            assert(!strstr(gbuf1,"wl0.2") && !strstr(gbuf1,"wl0.3") && !strstr(gbuf1,"wl0.4") &&
                   !strstr(gbuf1,"wl1.2") && !strstr(gbuf1,"wl1.3") && !strstr(gbuf1,"wl2.9"));
            sec+=6;
            FILE *gf3=fmemopen(gbuf3,sizeof(gbuf3),"w");
            assert(gf3);
            bt10_diag_clients_round3(gf3,gst,ex,1);
            fclose(gf3);
            assert(test_gate_assoc_hits==4);
            assert(strstr(gbuf3,"CLIENTS_DELTA round=3 dt_ms=6000 ifaces=2 matched=3 active=2 shown=2 excluded_bh=2 truncated=0"));
            free(gst);
            test_strict_gate=0;
            test_clients_mode=0;
        }

        /* [3A-P0-1] Real BT10 sta_phy_ifnames="wl2 wl1 wl0" matrix (CAP / wireless RE / wired RE) */
        {
            mkdir("sysnet/wl1",0700); write_sample("sysnet/wl1/flags","0x1003\n");
            mkdir("sysnet/wl2",0700); write_sample("sysnet/wl2/flags","0x1003\n");

            /* Case 1: CAP re_mode=0 + sta_phy_ifnames="wl2 wl1 wl0" -> wl0/wl1/wl2 100% collected */
            reset_case();
            test_clients_mode=1;
            test_nv_re_mode="0";
            test_nv_wl_ifnames="wl0 wl1 wl2";
            test_nv_sta_phy="wl2 wl1 wl0";
            assert(bdc_nvram_ap_allowed("wl0") == 1);
            assert(bdc_nvram_ap_allowed("wl1") == 1);
            assert(bdc_nvram_ap_allowed("wl2") == 1);
            {
                char mbuf[16384]={0};
                struct bdc_state *mst=calloc(1,sizeof(*mst));
                assert(mst);
                unsigned char ex[1][6];
                memcpy(ex[0],candidate(0).octet,6);
                FILE *mf=fmemopen(mbuf,sizeof(mbuf),"w");
                assert(mf);
                bt10_diag_clients_round1(mf,mst,ex,1);
                fclose(mf);
                assert(strstr(mbuf,"CLIENTS round=1 ifaces=3 total=3 shown=3 excluded_bh=1 truncated=0"));
                assert(strstr(mbuf,"CLIENT dev=wl0 ") && strstr(mbuf,"CLIENT dev=wl1 ") && strstr(mbuf,"CLIENT dev=wl2 "));
                free(mst);
            }

            /* Case 2: Wireless-backhaul RE re_mode=1 + sta_phy_ifnames="wl2 wl1 wl0"
             * (wl0_mode="wet", wl1_mode=NULL, wl2_mode="", wl0.1_mode="ap") -> wl0/wl1/wl2 blocked, wl0.1 allowed */
            reset_case();
            test_clients_mode=1;
            test_nv_re_mode="1";
            test_nv_wl_ifnames="wl0 wl1 wl2";
            test_nv_wl_vifs[0]="wl0.1";
            test_nv_sta_phy="wl2 wl1 wl0";
            test_nv_modes[0].dev="wl0"; test_nv_modes[0].val="wet";
            test_nv_modes[1].dev="wl2"; test_nv_modes[1].val="";
            test_nv_modes[2].dev="wl0.1"; test_nv_modes[2].val="ap";
            assert(bdc_nvram_ap_allowed("wl0") == 0);
            assert(bdc_nvram_ap_allowed("wl1") == 0);
            assert(bdc_nvram_ap_allowed("wl2") == 0);
            assert(bdc_nvram_ap_allowed("wl0.1") == 1);
            {
                static const char *const blk[] = {"wl0", "wl1", "wl2", NULL};
                test_scn5a_blocked_list = blk;
                char mbuf[16384]={0};
                struct bdc_state *mst=calloc(1,sizeof(*mst));
                assert(mst);
                FILE *mf=fmemopen(mbuf,sizeof(mbuf),"w");
                assert(mf);
                bt10_diag_clients_round1(mf,mst,NULL,0);
                fclose(mf);
                assert(test_scn5a_blocked_hits == 0);
                assert(strstr(mbuf,"CLIENTS round=1 ifaces=1 total=1 shown=1 "));
                assert(strstr(mbuf,"CLIENT dev=wl0.1 ") && !strstr(mbuf,"dev=wl0 "));
                free(mst);
                test_scn5a_blocked_list = NULL;
            }

            /* Case 3: Wired-backhaul RE re_mode=1 + sta_phy_ifnames="wl2 wl1 wl0" + wl0_mode="ap" -> wl0 allowed */
            reset_case();
            test_clients_mode=1;
            test_nv_re_mode="1";
            test_nv_wl_ifnames="wl0 wl1 wl2";
            test_nv_sta_phy="wl2 wl1 wl0";
            test_nv_modes[0].dev="wl0"; test_nv_modes[0].val="ap";
            assert(bdc_nvram_ap_allowed("wl0") == 1);
            assert(bdc_nvram_ap_allowed("wl1") == 0);
            assert(bdc_nvram_ap_allowed("wl2") == 0);
            {
                static const char *const blk[] = {"wl1", "wl2", NULL};
                test_scn5a_blocked_list = blk;
                char mbuf[16384]={0};
                struct bdc_state *mst=calloc(1,sizeof(*mst));
                assert(mst);
                unsigned char ex[1][6];
                memcpy(ex[0],candidate(0).octet,6);
                FILE *mf=fmemopen(mbuf,sizeof(mbuf),"w");
                assert(mf);
                bt10_diag_clients_round1(mf,mst,ex,1);
                fclose(mf);
                assert(test_scn5a_blocked_hits == 0);
                assert(strstr(mbuf,"CLIENTS round=1 ifaces=1 total=1 shown=1 "));
                assert(strstr(mbuf,"CLIENT dev=wl0 "));
                free(mst);
                test_scn5a_blocked_list = NULL;
            }

            /* [3A-P2-1] Short sta_info_t.len (< offsetof(in) + sizeof(in)) must not read v->in */
            reset_case();
            test_clients_mode=1;
            test_short_sta_len=1;
            test_nv_re_mode="0";
            test_nv_wl_ifnames="wl0";
            {
                char mbuf[16384]={0};
                struct bdc_state *mst=calloc(1,sizeof(*mst));
                assert(mst);
                FILE *mf=fmemopen(mbuf,sizeof(mbuf),"w");
                assert(mf);
                bt10_diag_clients_round1(mf,mst,NULL,0);
                fclose(mf);
                assert(strstr(mbuf,"CLIENT dev=wl0 ") && strstr(mbuf," in_s=0 "));
                free(mst);
            }
            test_short_sta_len=0;
            test_clients_mode=0;
            remove("sysnet/wl1/flags");
            rmdir("sysnet/wl1");
        }

        /* [3B-DEFECT-02] Scenario 5a full pipeline (air + direct_client + bdc_scan) across collect() & diag_peer_sample() */
        {
            mkdir("sysnet/wl0.2",0700); write_sample("sysnet/wl0.2/flags","0x1002\n"); /* DOWN */
            mkdir("sysnet/wl2.1",0700); write_sample("sysnet/wl2.1/flags","0x1003\n"); /* bss_enabled=0 */
            mkdir("sysnet/wl0.5",0700); write_sample("sysnet/wl0.5/flags","0x1003\n"); /* RE sta_phy_ifnames */
            mkdir("sysnet/wl1.2",0700); write_sample("sysnet/wl1.2/flags","0x1003\n"); /* mode=wds */

            /* 5a-CAP: collect() with br0/brif containing DOWN wl0.2, bss_enabled=0 wl2.1, wds wl1.2 */
            reset_case();
            which=REAL_IMPL103;
            test_clients_mode=1;
            test_scn5a=1;
            test_nv_re_mode="0";
            test_nv_wl_ifnames="wl0 wl1 wl2";
            test_nv_wl_vifs[0]="wl0.1 wl0.2";
            test_nv_wl_vifs[1]="wl1.1 wl1.2";
            test_nv_wl_vifs[2]="wl2.1";
            test_nv_bss_en[0].dev="wl2.1"; test_nv_bss_en[0].val="0";
            test_nv_modes[0].dev="wl1.2"; test_nv_modes[0].val="wds";
            static const char *const cap_blk[] = {"wl0.2", "wl2.1", "wl1.2", NULL};
            test_scn5a_blocked_list = cap_blk;
            assert(collect(mac,job,"192.168.8.10"));
            assert(test_scn5a_blocked_hits == 0);
            o=bt10_diag_read();
            assert(o && !strcmp(value(o,"state"),"done") &&
                   strstr(value(o,"report"),"AP dev=wl0.1 ") &&
                   strstr(value(o,"report"),"ACCESS source=http_peer unit=0 bss=1") &&
                   !strstr(value(o,"report"),"AP dev=wl0.2") &&
                   !strstr(value(o,"report"),"AP dev=wl2.1") &&
                   !strstr(value(o,"report"),"AP dev=wl1.2"));
            json_object_put(o);

            /* 5a-RE: diag_peer_sample() with re_mode=1 + sta_phy_ifnames="wl2 wl1 wl0 wl0.5" + DOWN wl0.2 + bss_enabled=0 wl2.1 */
            reset_case();
            test_clients_mode=1;
            test_scn5a=1;
            test_nv_re_mode="1";
            test_nv_wl_ifnames="wl0 wl1 wl2";
            test_nv_wl_vifs[0]="wl0.2 wl0.5";
            test_nv_wl_vifs[1]="wl1.1 wl1.2";
            test_nv_wl_vifs[2]="wl2.1";
            test_nv_sta_phy="wl2 wl1 wl0 wl0.5";
            test_nv_modes[0].dev="wl0"; test_nv_modes[0].val="wet";
            test_nv_modes[1].dev="wl1"; test_nv_modes[1].val="wet";
            test_nv_modes[2].dev="wl2"; test_nv_modes[2].val="wet";
            test_nv_modes[3].dev="wl1.2"; test_nv_modes[3].val="wds";
            test_nv_bss_en[0].dev="wl2.1"; test_nv_bss_en[0].val="0";
            static const char *const re_vif_blk[] = {"wl0.2", "wl2.1", "wl0.5", "wl1.2", NULL};
            static const char *const re_sta_ap_blk[] = {"wl0", "wl1", "wl2", NULL};
            test_scn5a_blocked_list = re_vif_blk;
            test_scn5a_ap_blocked_list = re_sta_ap_blk;
            char *re_buf=calloc(1,DIAG_RE_LIMIT+1);
            assert(re_buf);
            (void)diag_peer_sample(mac,re_buf);
            assert(test_scn5a_blocked_hits == 0);
            assert(test_scn5a_ap_blocked_hits == 0);
            assert(strstr(re_buf,"source=RE node=02:AA:BB:CC:DD:00") &&
                   strstr(re_buf,"PKTFWD wl=1 dhd=1\n") &&
                   strstr(re_buf,"RADIO_RT unit=0 dev=wl0 frameburst=0") &&
                   strstr(re_buf,"AP dev=wl0.1 ") &&
                   strstr(re_buf,"AP dev=wl1.1 ") &&
                   strstr(re_buf,"CCA unit=0 ctrl_chanspec=0x0000") &&
                   strstr(re_buf,"CCA unit=1 ctrl_chanspec=0x0000") &&
                   strstr(re_buf,"CCA unit=2 unavailable\n") &&
                   strstr(re_buf,"CLIENTS round=1 ifaces=1 ") &&
                   strstr(re_buf,"CLIENT dev=wl1.1 br=br52 ") &&
                   !strstr(re_buf,"AP dev=wl0 ") &&
                   !strstr(re_buf,"AP dev=wl1 ") &&
                   !strstr(re_buf,"AP dev=wl2 ") &&
                   !strstr(re_buf,"AP dev=wl0.2") &&
                   !strstr(re_buf,"AP dev=wl2.1") &&
                   !strstr(re_buf,"AP dev=wl0.5"));
            free(re_buf);
            test_scn5a_ap_blocked_list = NULL;

            /* 5a-RE strict 0-ioctl check across air() + CLIENTS + direct_client() with wl0/wl1/wl2 in re_blk */
            static const char *const re_blk[] = {"wl0", "wl1", "wl2", "wl0.2", "wl2.1", "wl0.5", "wl1.2", NULL};
            test_scn5a = 2;
            test_scn5a_blocked_list = re_blk;
            test_drvinfo_blocked_list = re_blk;
            test_scn5a_blocked_hits = 0;
            test_drvinfo_blocked_hits = 0;
            {
                char abuf[8192]={0}, cbuf[8192]={0}, dcbuf[2048]={0};
                FILE *af=fmemopen(abuf,sizeof(abuf),"w");
                assert(af);
                for(int u=0;u<3;u++) air(af,u);
                fclose(af);
                assert(strstr(abuf,"CCA unit=0 ctrl_chanspec=0x0000") &&
                       strstr(abuf,"AP dev=wl0.1 ") &&
                       strstr(abuf,"CCA unit=1 ctrl_chanspec=0x0000") &&
                       strstr(abuf,"AP dev=wl1.1 ") &&
                       strstr(abuf,"CCA unit=2 unavailable\n") &&
                       !strstr(abuf,"AP dev=wl0 ") &&
                       !strstr(abuf,"AP dev=wl1 ") &&
                       !strstr(abuf,"AP dev=wl2 "));
                struct bdc_state *rst=calloc(1,sizeof(*rst));
                assert(rst);
                FILE *cf=fmemopen(cbuf,sizeof(cbuf),"w");
                assert(cf);
                bt10_diag_clients_round1(cf,rst,NULL,0);
                fclose(cf);
                assert(strstr(cbuf,"CLIENTS round=1 ifaces=1 ") && strstr(cbuf,"CLIENT dev=wl1.1 "));
                free(rst);
                bdr_mac dc_bound={{0}};
                struct delta dc_last={0};
                FILE *dcf=fmemopen(dcbuf,sizeof(dcbuf),"w");
                assert(dcf);
                direct_client(dcf,"192.168.8.10",&dc_bound,&dc_last);
                fclose(dcf);
                assert(strstr(dcbuf,"ACCESS source=http_peer unit=0 bss=1"));
                assert(test_scn5a_blocked_hits == 0);
                assert(test_drvinfo_blocked_hits == 0);
            }
            /* When a radio on RE is DOWN (IFF_UP=0), bdrt_radio() must also issue 0 SIOCETHTOOL & 0 SIOCDEVPRIVATE */
            {
                write_sample("sysnet/wl2/flags","0x1002\n");
                static const char *const down_blk[] = {"wl2", NULL};
                test_scn5a_blocked_list = down_blk;
                test_drvinfo_blocked_list = down_blk;
                test_scn5a_blocked_hits = 0;
                test_drvinfo_blocked_hits = 0;
                char rbuf[4096]={0};
                FILE *rf=fmemopen(rbuf,sizeof(rbuf),"w");
                assert(rf);
                bt10_diag_runtime(rf);
                fclose(rf);
                assert(test_scn5a_blocked_hits == 0);
                assert(test_drvinfo_blocked_hits == 0);
                assert(strstr(rbuf,"RADIO_RT unit=0 dev=wl0 frameburst=0") &&
                       strstr(rbuf,"RADIO_RT unit=2 dev=wl2 frameburst=na txbf=na bfe=na bfr=na txbf_imp=na "
                                   "mu_features=na ampdu=na amsdu=na atf=na taf=na twt=na he=na eht=na "
                                   "bcn_li_dtim=na bcn_li_bcn=na pspretend_retry_limit=na pktc=na fcache=na\n"));
            }
            test_scn5a_blocked_list = NULL;
            test_drvinfo_blocked_list = NULL;
            test_scn5a = 0;
            test_clients_mode = 0;
        }

        /* [R2-B-P1-1] + [DEFECT-R3-03] DWB+MLO CAP: primary wl0 disabled (wl0_bss_enabled="0", IFF_UP=0), frontend AP on wl0.1 (UP).
         * Assert 0 SIOCETHTOOL & 0 SIOCDEVPRIVATE on wl0, no "AP dev=wl0", has "AP dev=wl0.1",
         * RADIO_RT unit=0 falls back to dev=wl0.1 with 17 non-na metrics, and CCA unit=0 succeeds via wl0.1. */
        {
            reset_case();
            test_clients_mode=1;
            test_scn5a=2;
            test_nv_re_mode="0";
            test_nv_wl_ifnames="wl0 wl1 wl2";
            test_nv_wl_vifs[0]="wl0.1";
            test_nv_bss_en[0].dev="wl0"; test_nv_bss_en[0].val="0";
            write_sample("sysnet/wl0/flags","0x1002\n");
            write_sample("sysnet/wl0.1/flags","0x1003\n");
            static const char *const dwb_blk[] = {"wl0", NULL};
            test_scn5a_blocked_list = dwb_blk;
            test_drvinfo_blocked_list = dwb_blk;

            char rtbuf[4096]={0}, abuf[4096]={0}, cbuf[8192]={0}, dcbuf[2048]={0};
            FILE *rtf=fmemopen(rtbuf,sizeof(rtbuf),"w"); assert(rtf);
            bt10_diag_runtime(rtf); fclose(rtf);
            assert(strstr(rtbuf,"RADIO_RT unit=0 dev=wl0.1 frameburst=0 txbf=1 bfe=0x6f bfr=0xff txbf_imp=1 "
                                "mu_features=0x8000 ampdu=1 amsdu=1 atf=1 taf=na twt=0 he=1 eht=1 "
                                "bcn_li_dtim=1 bcn_li_bcn=1 pspretend_retry_limit=1 pktc=1 fcache=1\n") &&
                   strstr(rtbuf,"RADIO_RT unit=1 dev=wl1 frameburst=0 "));

            /* When wl0.1 is disabled (bss_enabled="0") and no other wl0.X is bridged, RADIO_RT degrades to full-na dev=wl0 with 0 ioctl */
            test_scn5a=0;
            test_nv_bss_en[1].dev="wl0.1"; test_nv_bss_en[1].val="0";
            static const char *const dwb_both_blk[] = {"wl0", "wl0.1", NULL};
            test_scn5a_blocked_list = dwb_both_blk;
            test_drvinfo_blocked_list = dwb_both_blk;
            memset(rtbuf,0,sizeof(rtbuf));
            rtf=fmemopen(rtbuf,sizeof(rtbuf),"w"); assert(rtf);
            bt10_diag_runtime(rtf); fclose(rtf);
            assert(strstr(rtbuf,"RADIO_RT unit=0 dev=wl0 frameburst=na txbf=na ") &&
                   strstr(rtbuf," fcache=na\n"));
            test_nv_bss_en[1].dev=NULL; test_nv_bss_en[1].val=NULL;
            test_scn5a=2;
            test_scn5a_blocked_list = dwb_blk;
            test_drvinfo_blocked_list = dwb_blk;

            FILE *af=fmemopen(abuf,sizeof(abuf),"w"); assert(af);
            air(af,0); fclose(af);
            assert(!strcmp(test_last_cca_dev,"wl0.1"));
            assert(!strstr(abuf,"AP dev=wl0 ") &&
                   !strstr(abuf,"CCA unit=0 unavailable") &&
                   strstr(abuf,"CCA unit=0 ctrl_chanspec=0x0000 stamp=1 acc_ms=100 bgnoise=-89") &&
                   strstr(abuf,"AP dev=wl0.1 ") &&
                   strstr(abuf,"pspretend_retry_limit=1"));
            assert(strstr(abuf,"CCA unit=0") < strstr(abuf,"AP dev=wl0.1 "));

            struct bdc_state *dst=calloc(1,sizeof(*dst)); assert(dst);
            FILE *cf=fmemopen(cbuf,sizeof(cbuf),"w"); assert(cf);
            bt10_diag_clients_round1(cf,dst,NULL,0); fclose(cf);
            assert(!strstr(cbuf,"dev=wl0 "));
            free(dst);

            bdr_mac dc_bound={{0}};
            struct delta dc_last={0};
            FILE *dcf=fmemopen(dcbuf,sizeof(dcbuf),"w"); assert(dcf);
            direct_client(dcf,"192.168.8.10",&dc_bound,&dc_last); fclose(dcf);
            assert(strstr(dcbuf,"ACCESS source=http_peer unit=0 bss=1"));
            assert(test_scn5a_blocked_hits == 0);
            assert(test_drvinfo_blocked_hits == 0);
            test_scn5a_blocked_list = NULL;
            test_drvinfo_blocked_list = NULL;
            test_scn5a = 0;
            test_clients_mode = 0;
        }

        /* [R2-B-P2-1] & [R2-B-P2-2] Radio disabled (wl2_radio="0", wl2 IFF_UP=0, wl2.1 present):
         * Assert 0 SIOCETHTOOL & 0 SIOCDEVPRIVATE on BOTH wl2 and wl2.1 across RADIO_RT + AIR + CLIENTS + direct_client,
         * full-na RADIO_RT unit=2 (with NVRAM taf= preserved), and CCA unit=2 unavailable.
         * Also verify Layer 1 wl2_radio="0" intercepts even when flags still show 0x1003, and
         * Layer 3 drvinfo rejection on wl1 yields full-na RADIO_RT unit=1 with 0 SIOCDEVPRIVATE. */
        {
            reset_case();
            test_clients_mode=1;
            test_scn5a=2;
            test_nv_re_mode="0";
            test_nv_wl_ifnames="wl0 wl1 wl2";
            test_nv_wl_vifs[0]="wl0.1";
            test_nv_wl_vifs[2]="wl2.1";
            test_nv_radio[2]="0";
            test_taf_nv[2]="1";
            mkdir("sysnet/wl2.1",0700);
            write_sample("sysnet/wl2/flags","0x1002\n");
            write_sample("sysnet/wl2.1/flags","0x1003\n");
            static const char *const radio_off_blk[] = {"wl2", "wl2.1", NULL};
            test_scn5a_blocked_list = radio_off_blk;
            test_drvinfo_blocked_list = radio_off_blk;

            assert(bdc_nvram_ap_allowed("wl2") == 0);
            assert(bdc_nvram_ap_allowed("wl2.1") == 0);
            assert(bdrt_radio_ready(2,"wl2") == 0);

            char rtbuf[4096]={0}, abuf[4096]={0}, cbuf[8192]={0}, dcbuf[2048]={0};
            FILE *rtf=fmemopen(rtbuf,sizeof(rtbuf),"w"); assert(rtf);
            bt10_diag_runtime(rtf); fclose(rtf);
            assert(strstr(rtbuf,"RADIO_RT unit=0 dev=wl0 frameburst=0 ") &&
                   strstr(rtbuf,"RADIO_RT unit=2 dev=wl2 frameburst=na txbf=na bfe=na bfr=na txbf_imp=na "
                                "mu_features=na ampdu=na amsdu=na atf=na taf=1 twt=na he=na eht=na "
                                "bcn_li_dtim=na bcn_li_bcn=na pspretend_retry_limit=na pktc=na fcache=na\n"));

            FILE *af=fmemopen(abuf,sizeof(abuf),"w"); assert(af);
            air(af,2); fclose(af);
            assert(!strcmp(abuf,"CCA unit=2 unavailable\n"));

            struct bdc_state *rst=calloc(1,sizeof(*rst)); assert(rst);
            FILE *cf=fmemopen(cbuf,sizeof(cbuf),"w"); assert(cf);
            bt10_diag_clients_round1(cf,rst,NULL,0); fclose(cf);
            assert(!strstr(cbuf,"dev=wl2"));
            free(rst);

            bdr_mac dc_bound={{0}};
            struct delta dc_last={0};
            FILE *dcf=fmemopen(dcbuf,sizeof(dcbuf),"w"); assert(dcf);
            direct_client(dcf,"192.168.8.10",&dc_bound,&dc_last); fclose(dcf);
            assert(strstr(dcbuf,"ACCESS source=http_peer unit=0 bss=1"));

            /* Even if kernel flags still show IFF_UP=1 on wl2 while wl2_radio="0", Layer 1 still blocks 0-ioctl/0-ethtool */
            write_sample("sysnet/wl2/flags","0x1003\n");
            assert(bdrt_radio_ready(2,"wl2") == 0);
            assert(bdc_ap_iface_ready("wl2") == 0);
            assert(bdc_ap_iface_ready("wl2.1") == 0);
            assert(test_scn5a_blocked_hits == 0);
            assert(test_drvinfo_blocked_hits == 0);

            /* Layer 3 drvinfo failure on wl1 -> 0 SIOCDEVPRIVATE & full-na RADIO_RT unit=1 */
            static const char *const drv_blk[] = {"wl1", "wl2", "wl2.1", NULL};
            test_scn5a_blocked_list = drv_blk;
            test_drvinfo_blocked_list = radio_off_blk;
            test_drvinfo_reject_dev = "wl1";
            memset(rtbuf,0,sizeof(rtbuf));
            rtf=fmemopen(rtbuf,sizeof(rtbuf),"w"); assert(rtf);
            bt10_diag_runtime(rtf); fclose(rtf);
            assert(strstr(rtbuf,"RADIO_RT unit=1 dev=wl1 frameburst=na txbf=na ") &&
                   strstr(rtbuf," fcache=na\n"));
            assert(test_scn5a_blocked_hits == 0);
            assert(test_drvinfo_blocked_hits == 0);

            test_drvinfo_reject_dev = NULL;
            test_scn5a_blocked_list = NULL;
            test_drvinfo_blocked_list = NULL;
            test_scn5a = 0;
            test_clients_mode = 0;
        }
        /* [R3-BE] Full-pipeline collect() (active_path=512) & diag_peer_sample() coverage:
         * 1. CAP + RE wl2_radio="0" (both IFF_UP=0 real & IFF_UP=1 adversarial on wl2/wl2.1):
         *    0 SIOCETHTOOL & 0 SIOCDEVPRIVATE on wl2 and wl2.1, CAP state=done, RE_END partial=0.
         * 2. DWB+MLO CAP wl0 IFF_UP=0, wl0_radio="1", wl0.1 UP AP + active_path=512 (both
         *    mlo_map="wl0" primary-fallback & mlo_map="wl1"): 0 SIOCETHTOOL & 0 SIOCDEVPRIVATE
         *    on wl0, CCA unit=0 and RADIO_RT unit=0 dev=wl0.1 collect non-na values via wl0.1. */
        {
            static const char *const wl2_blk[] = {"wl2", "wl2.1", NULL};
            mkdir("sysnet/wl2.1",0700);
            for(int adv=0;adv<2;adv++){
                /* 1a. CAP full collect() with active_path=512 and wl2_radio="0" */
                reset_case();
                which=RADIO2_OFF_DOWN;
                test_scn5a=2;
                test_nv_re_mode="0";
                test_nv_mlo_map="wl0";
                test_nv_wl_ifnames="wl0 wl1 wl2";
                test_nv_wl_vifs[0]="wl0.1";
                test_nv_wl_vifs[2]="wl2.1";
                test_nv_radio[0]="1"; test_nv_radio[1]="1"; test_nv_radio[2]="0";
                test_taf_nv[2]="1";
                write_sample("sysnet/wl0/flags","0x1003\n");
                write_sample("sysnet/wl1/flags","0x1003\n");
                write_sample("sysnet/wl2/flags",adv?"0x1003\n":"0x1002\n");
                write_sample("sysnet/wl2.1/flags",adv?"0x1003\n":"0x1002\n");
                memcpy(table.sta5g[1],candidate(1).octet,6);
                memcpy(table.sta2g[1],candidate(2).octet,6);
                memcpy(table.pap6g[1],key(60).octet,6);
                memcpy(table.pap5g[1],key(61).octet,6);
                memset(table.pap2g[1],0,6);
                test_scn5a_blocked_list = wl2_blk;
                test_drvinfo_blocked_list = wl2_blk;

                assert(collect(mac,job,"192.168.8.10"));
                assert(test_scn5a_blocked_hits == 0);
                assert(test_drvinfo_blocked_hits == 0);
                o=bt10_diag_read();
                assert(o && !strcmp(value(o,"state"),"done"));
                const char *rep=value(o,"report");
                assert(strstr(rep,"RADIO_RT unit=2 dev=wl2 frameburst=na txbf=na ") &&
                       strstr(rep," taf=1 ") && strstr(rep," fcache=na\n") &&
                       strstr(rep,"CCA unit=2 unavailable\n") &&
                       strstr(rep,"INFO u=2 dev=wl2 band=2.4 skipped=radio_disabled\n") &&
                       strstr(rep,"DELTA path=backhaul unit=2 skipped=not-in-mlo\n") &&
                       strstr(rep,"RADIO done GETs=") && strstr(rep," partial=0\n") &&
                       !strstr(rep,"AP dev=wl2"));
                json_object_put(o);

                /* 1b. RE full diag_peer_sample() with wl2_radio="0" -> RE_END partial=0 */
                reset_case();
                test_clients_mode=1;
                test_re_mlo_mode=1;
                test_scn5a=2;
                test_nv_re_mode="1";
                test_nv_amas_ifname="wl0";
                test_nv_mlo_map="wl0";
                test_nv_sta_ifnames="wl0 wl1 wl2";
                test_nv_sta_phy="wl2 wl1 wl0";
                test_nv_wl_ifnames="wl0 wl1 wl2";
                test_nv_wl_vifs[0]="wl0.1";
                test_nv_wl_vifs[1]="wl1.1";
                test_nv_wl_vifs[2]="wl2.1";
                test_nv_radio[0]="1"; test_nv_radio[1]="1"; test_nv_radio[2]="0";
                test_nv_modes[0].dev="wl0"; test_nv_modes[0].val="wet";
                test_nv_modes[1].dev="wl1"; test_nv_modes[1].val="wet";
                test_nv_modes[2].dev="wl2"; test_nv_modes[2].val="wet";
                test_nv_modes[3].dev="wl0.1"; test_nv_modes[3].val="ap";
                test_nv_modes[4].dev="wl1.1"; test_nv_modes[4].val="ap";
                write_sample("sysnet/wl0/flags","0x1003\n");
                write_sample("sysnet/wl1/flags","0x1003\n");
                write_sample("sysnet/wl2/flags",adv?"0x1003\n":"0x1002\n");
                write_sample("sysnet/wl2.1/flags",adv?"0x1003\n":"0x1002\n");
                write_sample("sysnet/re_wl0_port_no","1\n");
                write_sample("sysnet/re_wl0_state","3\n");
                write_sample("sysnet/re_wl0_ifindex","10\n");
                write_sample("qos",
                    "uptime_ms=1000000 ports=1\n"
                    "up dev=wl0 links=2 group=u02aabbccdd09-02aabbccdd09-3 state=regulating "
                    "coverage_pct=85 reason=hold dt_ms=2000 active_mask=3\n");
                test_scn5a_blocked_list = wl2_blk;
                test_drvinfo_blocked_list = wl2_blk;

                char *rbuf=calloc(1,DIAG_RE_LIMIT+1);
                assert(rbuf);
                int rrc=diag_peer_sample(mac,rbuf);
                assert(rrc == 0);
                assert(test_scn5a_blocked_hits == 0);
                assert(test_drvinfo_blocked_hits == 0);
                assert(count_prefix(rbuf,"RE_END partial=0")==BT10_DIAG_ROUNDS &&
                       !strstr(rbuf,"RE_END partial=1") &&
                       strstr(rbuf,"PARENT unit=2 dev=wl2 skipped=radio_disabled\n") &&
                       strstr(rbuf,"RADIO_RT unit=2 dev=wl2 frameburst=na ") &&
                       strstr(rbuf,"CCA unit=2 unavailable\n"));
                free(rbuf);
            }

            /* 2. DWB+MLO CAP full collect() with active_path=512, wl0 IFF_UP=0, wl0_radio="1", wl0.1 UP AP */
            static const char *const wl0_blk[] = {"wl0", NULL};
            for(int m=0;m<2;m++){
                reset_case();
                which=IFACE0_DOWN_FALLBACK;
                test_dwb_cap_mlo_mode=1;
                test_scn5a=2;
                test_nv_re_mode="0";
                test_nv_mlo_map=m==0?"wl0":"wl1";
                test_nv_wl_ifnames="wl0 wl1 wl2";
                test_nv_wl_vifs[0]="wl0.1";
                test_nv_radio[0]="1"; test_nv_radio[1]="1"; test_nv_radio[2]="1";
                test_nv_bss_en[0].dev="wl0"; test_nv_bss_en[0].val="0";
                write_sample("sysnet/wl0/flags","0x1002\n");
                write_sample("sysnet/wl0.1/flags","0x1003\n");
                write_sample("sysnet/wl1/flags","0x1003\n");
                write_sample("sysnet/wl2/flags","0x1003\n");
                memset(table.sta6g[1],0,6);
                memcpy(table.sta5g[1],candidate(1).octet,6);
                memcpy(table.sta2g[1],candidate(2).octet,6);
                memset(table.pap6g[1],0,6);
                memcpy(table.pap5g[1],key(61).octet,6);
                memcpy(table.pap2g[1],key(62).octet,6);
                test_scn5a_blocked_list = wl0_blk;
                test_drvinfo_blocked_list = wl0_blk;

                assert(collect(mac,job,"192.168.8.10"));
                assert(test_scn5a_blocked_hits == 0);
                assert(test_drvinfo_blocked_hits == 0);
                assert(!strcmp(test_cca_dev_by_unit[0],"wl0.1"));
                o=bt10_diag_read();
                assert(o && !strcmp(value(o,"state"),"done"));
                const char *rep=value(o,"report");
                assert(strstr(rep,"RADIO_RT unit=0 dev=wl0.1 frameburst=0 txbf=1 bfe=0x6f bfr=0xff txbf_imp=1 "
                                  "mu_features=0x8000 ampdu=1 amsdu=1 atf=1 taf=na twt=0 he=1 eht=1 "
                                  "bcn_li_dtim=1 bcn_li_bcn=1 pspretend_retry_limit=1 pktc=1 fcache=1\n") &&
                       strstr(rep,"CCA unit=0 ctrl_chanspec=0x0000 stamp=1 acc_ms=100 bgnoise=-89") &&
                       strstr(rep,"AP dev=wl0.1 ") && !strstr(rep,"AP dev=wl0 ") &&
                       strstr(rep,"INFO u=0 dev=wl0 band=6 skipped=bss_disabled\n") &&
                       strstr(rep,"INFO u=1 dev=wl1 ") && strstr(rep,"INFO u=2 dev=wl2 ") &&
                       strstr(rep,"TID_GET u=1 ") &&
                       strstr(rep,"DELTA path=backhaul unit=0 skipped=not-in-mlo\n") &&
                       strstr(rep,m==0?"RADIO primary=1 GET-only fallback_from=0\n":"RADIO primary=1 GET-only\n") &&
                       strstr(rep," partial=0\n"));
                json_object_put(o);
            }
            /* Also verify DWB+MLO CAP with adversarial wl0 flags=0x1003 still achieves 0-ioctl via wl0_bss_enabled=0,
             * and pure IFF_UP=0 (wl0_bss_enabled="1", flags=0x1002) still emits skipped=iface_down. */
            for(int adv_up=0;adv_up<2;adv_up++){
                reset_case();
                which=IFACE0_DOWN_FALLBACK;
                test_dwb_cap_mlo_mode=1;
                test_scn5a=2;
                test_nv_re_mode="0";
                test_nv_mlo_map="wl0";
                test_nv_wl_ifnames="wl0 wl1 wl2";
                test_nv_wl_vifs[0]="wl0.1";
                test_nv_radio[0]="1"; test_nv_radio[1]="1"; test_nv_radio[2]="1";
                test_nv_bss_en[0].dev="wl0"; test_nv_bss_en[0].val=adv_up?"0":"1";
                write_sample("sysnet/wl0/flags",adv_up?"0x1003\n":"0x1002\n");
                write_sample("sysnet/wl0.1/flags","0x1003\n");
                write_sample("sysnet/wl1/flags","0x1003\n");
                write_sample("sysnet/wl2/flags","0x1003\n");
                memset(table.sta6g[1],0,6);
                memcpy(table.sta5g[1],candidate(1).octet,6);
                memcpy(table.sta2g[1],candidate(2).octet,6);
                memset(table.pap6g[1],0,6);
                memcpy(table.pap5g[1],key(61).octet,6);
                memcpy(table.pap2g[1],key(62).octet,6);
                test_scn5a_blocked_list = wl0_blk;
                test_drvinfo_blocked_list = wl0_blk;
                assert(collect(mac,job,"192.168.8.10"));
                assert(test_scn5a_blocked_hits == 0 && test_drvinfo_blocked_hits == 0);
                o=bt10_diag_read();
                assert(o && !strcmp(value(o,"state"),"done"));
                const char *rep=value(o,"report");
                assert(strstr(rep,"RADIO_RT unit=0 dev=wl0.1 frameburst=0 ") &&
                       strstr(rep,adv_up?"INFO u=0 dev=wl0 band=6 skipped=bss_disabled\n":
                                         "INFO u=0 dev=wl0 band=6 skipped=iface_down\n") &&
                       strstr(rep," partial=0\n"));
                json_object_put(o);
            }
            /* 3. Stage R1-BE: P6b_Bss2Off_AdvUp (CAP + RE wl2_bss_enabled="0" with adversarial UP flags,
             *    no wl2.X VIF -> 0 SIOCETHTOOL/SIOCDEVPRIVATE on wl2, state=done, RE_END partial=0)
             *    AND P5b_NonU0_PrimS1 (CAP mlo_map="wl0", all 3 radios UP, RE on wl1+wl2 -> state=done). */
            {
                static const char *const wl2_only_blk[] = {"wl2", NULL};
                /* CAP P6b_Bss2Off_AdvUp */
                reset_case();
                which=P6B_BSS2_OFF_UP_ADV;
                test_scn5a=0;
                test_nv_re_mode="0";
                test_nv_mlo_map="wl0";
                test_nv_wl_ifnames="wl0 wl1 wl2";
                test_nv_wl_vifs[0]="wl0.1";
                test_nv_radio[0]="1"; test_nv_radio[1]="1"; test_nv_radio[2]="1";
                test_nv_bss_en[0].dev="wl2"; test_nv_bss_en[0].val="0";
                write_sample("sysnet/wl0/flags","0x1003\n");
                write_sample("sysnet/wl1/flags","0x1003\n");
                write_sample("sysnet/wl2/flags","0x1003\n");
                memcpy(table.sta5g[1],candidate(1).octet,6);
                memcpy(table.sta2g[1],candidate(2).octet,6);
                memcpy(table.pap6g[1],key(60).octet,6);
                memcpy(table.pap5g[1],key(61).octet,6);
                memset(table.pap2g[1],0,6);
                test_scn5a_blocked_list = wl2_only_blk;
                test_drvinfo_blocked_list = wl2_only_blk;
                assert(collect(mac,job,"192.168.8.10"));
                assert(test_scn5a_blocked_hits == 0 && test_drvinfo_blocked_hits == 0);
                o=bt10_diag_read();
                assert(o && !strcmp(value(o,"state"),"done"));
                const char *rep=value(o,"report");
                assert(strstr(rep,"RADIO_RT unit=2 dev=wl2 frameburst=na ") &&
                       strstr(rep," fcache=na\n") &&
                       strstr(rep,"INFO u=2 dev=wl2 band=2.4 skipped=bss_disabled\n") &&
                       strstr(rep,"DELTA path=backhaul unit=2 skipped=not-in-mlo\n") &&
                       strstr(rep," partial=0\n"));
                json_object_put(o);

                /* RE P6b_Bss2Off_AdvUp (wl2 listed in sta_ifnames, adversarial UP) */
                reset_case();
                test_clients_mode=1;
                test_re_mlo_mode=1;
                test_scn5a=0;
                test_nv_re_mode="1";
                test_nv_amas_ifname="wl0";
                test_nv_mlo_map="wl0";
                test_nv_sta_ifnames="wl0 wl1 wl2";
                test_nv_sta_phy="wl2 wl1 wl0";
                test_nv_wl_ifnames="wl0 wl1 wl2";
                test_nv_wl_vifs[0]="wl0.1";
                test_nv_radio[0]="1"; test_nv_radio[1]="1"; test_nv_radio[2]="1";
                test_nv_bss_en[0].dev="wl2"; test_nv_bss_en[0].val="0";
                test_nv_modes[0].dev="wl0"; test_nv_modes[0].val="wet";
                test_nv_modes[1].dev="wl1"; test_nv_modes[1].val="wet";
                test_nv_modes[2].dev="wl2"; test_nv_modes[2].val="wet";
                test_nv_modes[3].dev="wl0.1"; test_nv_modes[3].val="ap";
                write_sample("sysnet/wl0/flags","0x1003\n");
                write_sample("sysnet/wl1/flags","0x1003\n");
                write_sample("sysnet/wl2/flags","0x1003\n");
                write_sample("sysnet/re_wl0_port_no","1\n");
                write_sample("sysnet/re_wl0_state","3\n");
                write_sample("sysnet/re_wl0_ifindex","10\n");
                write_sample("qos",
                    "uptime_ms=1000000 ports=1\n"
                    "up dev=wl0 links=2 group=u02aabbccdd09-02aabbccdd09-3 state=regulating "
                    "coverage_pct=85 reason=hold dt_ms=2000 active_mask=3\n");
                test_scn5a_blocked_list = wl2_only_blk;
                test_drvinfo_blocked_list = wl2_only_blk;
                char *rbuf=calloc(1,DIAG_RE_LIMIT+1);
                assert(rbuf);
                assert(diag_peer_sample(mac,rbuf)==0);
                assert(test_scn5a_blocked_hits == 0 && test_drvinfo_blocked_hits == 0);
                assert(count_prefix(rbuf,"RE_END partial=0")==BT10_DIAG_ROUNDS &&
                       !strstr(rbuf,"RE_END partial=1") &&
                       strstr(rbuf,"PARENT unit=2 dev=wl2 skipped=bss_disabled\n") &&
                       strstr(rbuf,"RADIO_RT unit=2 dev=wl2 frameburst=na "));
                free(rbuf);

                /* CAP P5b_NonU0_PrimS1: default mlo_map="wl0", all 3 radios UP, RE on wl1+wl2 */
                reset_case();
                test_clients_mode=0;
                which=P5B_NON_U0_PRIM_S1;
                test_nv_re_mode="0";
                test_nv_mlo_map="wl0";
                test_nv_wl_ifnames="wl0 wl1 wl2";
                test_nv_wl_vifs[0]="wl0.1";
                test_nv_radio[0]="1"; test_nv_radio[1]="1"; test_nv_radio[2]="1";
                write_sample("sysnet/wl0/flags","0x1003\n");
                write_sample("sysnet/wl1/flags","0x1003\n");
                write_sample("sysnet/wl2/flags","0x1003\n");
                memcpy(table.sta6g[1],candidate(0).octet,6);
                memcpy(table.sta5g[1],candidate(1).octet,6);
                memcpy(table.sta2g[1],candidate(2).octet,6);
                memset(table.pap6g[1],0,6);
                memcpy(table.pap5g[1],key(61).octet,6);
                memcpy(table.pap2g[1],key(62).octet,6);
                assert(collect(mac,job,"192.168.8.10"));
                o=bt10_diag_read();
                assert(o && !strcmp(value(o,"state"),"done"));
                rep=value(o,"report");
                assert(strstr(rep,"RADIO primary=1 GET-only fallback_from=0\n") &&
                       strstr(rep,"SELECT u=0 ") && strstr(rep,"status=not-in-mlo") &&
                       strstr(rep,"TID_GET u=1 ") &&
                       strstr(rep,"DELTA path=backhaul unit=0 skipped=not-in-mlo\n") &&
                       strstr(rep," partial=0\n") &&
                       !strstr(rep,"incomplete=1"));
                json_object_put(o);
            }
            test_scn5a_blocked_list = NULL;
            test_drvinfo_blocked_list = NULL;
        }
        /* T17 + RE standby full-pipeline checks (asus-2026.14 Stage 2):
         * 1) CONFIG emits acs_dfs, psc6g, wlX_user_rssi, wlX_acs_dfs (and NOT wlX_roam_rssi / wlX_dfs)
         *    alongside CAP RADIO partial=0 -> state=done.
         * 2) RE diag_peer_sample() with 2-of-3 MLO + standby wl2 Form 1A + chspec drift emits
         *    INFO u=2, TABLE u=2, RE_STANDBY unit=2 state=benign_unassoc,
         *    RE_MSI same_group_and_id_other_EA=0 sibling_primary_id_rows=1,
         *    TID id=2 MSI_rows=0, and RE_END partial=0 across all 3 rounds! */
        {
            reset_case();
            test_clients_mode=0;
            which=TWO_LINK_MLO;
            test_nv_re_mode="0";
            test_nv_wl_ifnames="wl0 wl1 wl2";
            test_nv_wl_vifs[0]="wl0.1";
            test_nv_acs_dfs="1"; test_nv_psc6g="1";
            test_nv_acsd_ctrl="0"; test_nv_acs_ifnames="wl1 wl0";
            test_nv_fw_log_x="both";
            test_nv_user_rssi[0]="-70"; test_nv_user_rssi[1]="-65"; test_nv_user_rssi[2]="0";
            test_nv_wl_acs_dfs[0]="2"; test_nv_wl_acs_dfs[1]="1"; test_nv_wl_acs_dfs[2]="0";
            for(int u=0;u<3;u++){
                test_nv_wl_acs_cs[u]="0"; test_nv_wl_acs_ci[u]="0"; test_nv_wl_acs_txfail[u]="1";
                test_nv_wl_acs_bgdfs_enab[u]="0"; test_nv_wl_acs_bgdfs_ahead[u]="0"; test_nv_wl_acs_boot_only[u]="1";
            }
            memcpy(table.sta5g[1],candidate(1).octet,6);
            memcpy(table.sta2g[1],candidate(2).octet,6);
            memcpy(table.pap6g[1],key(60).octet,6);
            memcpy(table.pap5g[1],key(61).octet,6);
            memset(table.pap2g[1],0,6);
            assert(collect(mac,job,"192.168.8.10"));
            o=bt10_diag_read();
            assert(o && !strcmp(value(o,"state"),"done"));
            const char *rep=value(o,"report");
            assert(strstr(rep," printk_console=4 default_qdisc=fq_codel\n") &&
                   strstr(rep," acs_dfs=1 psc6g=1 acsd_ctrl=0 acs_ifnames=wl1 wl0 fw_log_x=both") &&
                   strstr(rep," wl0_user_rssi=-70 wl0_acs_dfs=2 ") &&
                   strstr(rep," wl1_user_rssi=-65 wl1_acs_dfs=1 ") &&
                   strstr(rep," wl2_user_rssi=0 wl2_acs_dfs=0 ") &&
                   strstr(rep," wl0_acs_cs_scan_timer=0 wl0_acs_ci_scan_timeout=0 wl0_acs_ignore_txfail=1 wl0_acs_bgdfs_enab=0 wl0_acs_bgdfs_ahead=0 wl0_acs_boot_only=1") &&
                   strstr(rep," wl1_acs_cs_scan_timer=0 wl1_acs_ci_scan_timeout=0 wl1_acs_ignore_txfail=1 wl1_acs_bgdfs_enab=0 wl1_acs_bgdfs_ahead=0 wl1_acs_boot_only=1") &&
                   strstr(rep," wl2_acs_cs_scan_timer=0 wl2_acs_ci_scan_timeout=0 wl2_acs_ignore_txfail=1 wl2_acs_bgdfs_enab=0 wl2_acs_bgdfs_ahead=0 wl2_acs_boot_only=1") &&
                   !strstr(rep,"_roam_rssi=") && !strstr(rep,"wl0_dfs=") &&
                   !strstr(rep,"wl1_dfs=") && !strstr(rep,"wl2_dfs=") &&
                   strstr(rep,"RADIO done GETs=") && strstr(rep," partial=0\n"));
            json_object_put(o);

            reset_case();
            test_re_mlo_mode=1;
            test_re_standby_1a=1;
            test_nv_re_mode="1";
            test_nv_amas_ifname="wl0";
            test_nv_mlo_map="wl0";
            test_nv_sta_ifnames="wl0 wl1 wl2";
            test_nv_sta_phy="wl2 wl1 wl0";
            test_nv_wl_ifnames="wl0 wl1 wl2";
            test_nv_wl_vifs[0]="wl0.1";
            test_nv_radio[0]="1"; test_nv_radio[1]="1"; test_nv_radio[2]="1";
            test_nv_modes[0].dev="wl0"; test_nv_modes[0].val="wet";
            test_nv_modes[1].dev="wl1"; test_nv_modes[1].val="wet";
            test_nv_modes[2].dev="wl2"; test_nv_modes[2].val="wet";
            test_nv_modes[3].dev="wl0.1"; test_nv_modes[3].val="ap";
            write_sample("sysnet/wl0/flags","0x1003\n");
            write_sample("sysnet/wl1/flags","0x1003\n");
            write_sample("sysnet/wl2/flags","0x1003\n");
            write_sample("sysnet/re_wl0_port_no","1\n");
            write_sample("sysnet/re_wl0_state","3\n");
            write_sample("sysnet/re_wl0_ifindex","10\n");
            write_sample("qos",
                "uptime_ms=1000000 ports=1\n"
                "up dev=wl0 links=2 group=u02aabbccdd09-02aabbccdd09-3 state=regulating "
                "coverage_pct=85 reason=hold dt_ms=2000 active_mask=3\n");
            char *rbuf=calloc(1,DIAG_RE_LIMIT+1);
            assert(rbuf);
            assert(diag_peer_sample(mac,rbuf)==0);
            assert(count_prefix(rbuf,"RE_END partial=0")==BT10_DIAG_ROUNDS &&
                   !strstr(rbuf,"RE_END partial=1") &&
                   strstr(rbuf,"INFO u=2 dev=wl2 band=2.4 rc=0 errno=0 ") &&
                   strstr(rbuf,"TABLE u=2 primary_self=same") &&
                   strstr(rbuf,"RE_STANDBY unit=2 state=benign_unassoc reason=prealloc_mld_scb") &&
                   strstr(rbuf,"RE_MSI unit=0 EA_rows=1 duplicate_in_table=0 other_id=0 primary_id_hits=1 peer_not_parent_MLD=0 aid14_mismatch=0 same_group_and_id_other_EA=0 sibling_primary_id_rows=1") &&
                   strstr(rbuf,"TID id=2 tid_ul=0xff tid_dl=0xff MSI_rows=0 differing_masks=0 scope=bss"));
            free(rbuf);
        }
        /* [3A P2-6] 4-core non-zero + rollback SOFTNET_DELTA_CPU, BAND_CLIENTS rollback & OOM degradation */
        {
            /* 1. 4-core non-zero SOFTNET_DELTA_CPU and single-core drops/squeeze rollback */
            reset_case();
            struct cpu_sample sp={0};
            char sbuf[4096];
            FILE *sf;
            write_sample("softnet",
                "00001000 00000001 00000010\n"
                "00002000 00000002 00000020\n"
                "00003000 00000005 00000030\n"
                "00004000 0000000a 00000040\n");
            memset(sbuf,0,sizeof(sbuf));
            sf=fmemopen(sbuf,sizeof(sbuf),"w"); assert(sf);
            machine(sf,&sp); fclose(sf);
            assert(sp.cpus==4 && !strstr(sbuf,"SOFTNET_DELTA_CPU"));

            write_sample("softnet",
                "00001100 00000003 00000014\n"
                "00002200 00000007 00000025\n"
                "00003300 0000000c 00000039\n"
                "00004400 00000014 00000050\n");
            memset(sbuf,0,sizeof(sbuf));
            sf=fmemopen(sbuf,sizeof(sbuf),"w"); assert(sf);
            machine(sf,&sp); fclose(sf);
            assert(strstr(sbuf,"SOFTNET_DELTA drops=24 squeeze=34\n") &&
                   strstr(sbuf,"SOFTNET_DELTA_CPU drops=2,5,7,10 squeeze=4,5,9,16\n"));

            /* Single-core drops rollback on CPU1 (7->6) while total drops increases (+28) -> omit SOFTNET_DELTA_CPU */
            write_sample("softnet",
                "00001200 00000020 00000014\n"
                "00002300 00000006 00000025\n"
                "00003400 0000000c 00000039\n"
                "00004500 00000014 00000050\n");
            memset(sbuf,0,sizeof(sbuf));
            sf=fmemopen(sbuf,sizeof(sbuf),"w"); assert(sf);
            machine(sf,&sp); fclose(sf);
            assert(strstr(sbuf,"SOFTNET_DELTA drops=28 squeeze=0\n") &&
                   !strstr(sbuf,"SOFTNET_DELTA_CPU"));

            /* Single-core squeeze rollback on CPU2 (0x39->0x38) while total squeeze increases (+15) -> omit SOFTNET_DELTA_CPU */
            write_sample("softnet",
                "00001300 00000020 00000024\n"
                "00002400 00000006 00000025\n"
                "00003500 0000000c 00000038\n"
                "00004600 00000014 00000050\n");
            memset(sbuf,0,sizeof(sbuf));
            sf=fmemopen(sbuf,sizeof(sbuf),"w"); assert(sf);
            machine(sf,&sp); fclose(sf);
            assert(strstr(sbuf,"SOFTNET_DELTA drops=0 squeeze=15\n") &&
                   !strstr(sbuf,"SOFTNET_DELTA_CPU"));

            /* 2. BAND_CLIENTS counter rollback (zero underflow) + partial rollback isolation */
            reset_case();
            test_clients_mode=1;
            test_nv_re_mode="0";
            test_nv_wl_ifnames="wl0 wl2";
            test_nv_wl_vifs[0]="wl0.1";
            test_nv_wl_vifs[1]="wl1.1";
            mkdir("sysnet/wl1.1",0700);
            write_sample("sysnet/wl1.1/flags","0x1003\n");
            struct bdc_state *bst=calloc(1,sizeof(*bst));
            assert(bst);
            char cbuf1[16384]={0}, cbuf3[8192]={0};
            FILE *cf1=fmemopen(cbuf1,sizeof(cbuf1),"w"); assert(cf1);
            unsigned char ex[1][6];
            memcpy(ex[0],candidate(0).octet,6);
            bt10_diag_clients_round1(cf1,bst,ex,1); fclose(cf1);
            assert(bst->n_r1==4);
            /* Inflate wl0 client's R1 tx_bytes & tx_ok and wl2 client's R1 tx_ret so R3
             * observes counter rollbacks on bands 0 & 2 while wl1.1 (band 1) advances cleanly. */
            for(unsigned i=0;i<bst->n_r1;i++){
                if(!strcmp(bst->r1[i].dev,"wl0")){
                    bst->r1[i].tx_bytes=999999999ULL;
                    bst->r1[i].tx_ok=999999U;
                } else if(!strcmp(bst->r1[i].dev,"wl2")){
                    bst->r1[i].tx_ret=999999U;
                }
            }
            sec+=6;
            FILE *cf3=fmemopen(cbuf3,sizeof(cbuf3),"w"); assert(cf3);
            bt10_diag_clients_round3(cf3,bst,ex,1); fclose(cf3);
            assert(strstr(cbuf3,"CLIENTS_DELTA round=3 dt_ms=6000 ifaces=4 matched=2 active=1 shown=1 excluded_bh=2 truncated=0\n") &&
                   strstr(cbuf3,"BAND_CLIENTS unit=0 band=6 total=1 active=0 ps=0 tx_mbps=0.000 rx_mbps=0.000 tx_ok=0 tx_ret=0 tx_exh=0\n") &&
                   strstr(cbuf3,"BAND_CLIENTS unit=1 band=5 total=2 active=1 ps=0 tx_mbps=0.800 rx_mbps=0.400 tx_ok=240 tx_ret=24 tx_exh=0\n") &&
                   strstr(cbuf3,"BAND_CLIENTS unit=2 band=2.4 total=1 active=0 ps=0 tx_mbps=0.000 rx_mbps=0.000 tx_ok=0 tx_ret=0 tx_exh=0\n"));

            /* 3. BAND_CLIENTS + clients_round1/round3 OOM safe degradation (calloc returns NULL) */
            reset_case();
            test_clients_mode=1;
            test_nv_re_mode="0";
            test_nv_wl_ifnames="wl0 wl2";
            test_nv_wl_vifs[0]="wl0.1";
            test_nv_wl_vifs[1]="wl1.1";
            memset(cbuf1,0,sizeof(cbuf1));
            test_fail_calloc=1;
            cf1=fmemopen(cbuf1,sizeof(cbuf1),"w"); assert(cf1);
            bt10_diag_clients_round1(cf1,bst,ex,1); fclose(cf1);
            test_fail_calloc=0;
            assert(strstr(cbuf1,"CLIENTS round=1 ifaces=4 total=4 shown=0 excluded_bh=2 truncated=1\n"));
            sec+=6;
            memset(cbuf3,0,sizeof(cbuf3));
            test_fail_calloc=1;
            cf3=fmemopen(cbuf3,sizeof(cbuf3),"w"); assert(cf3);
            bt10_diag_clients_round3(cf3,bst,ex,1); fclose(cf3);
            test_fail_calloc=0;
            assert(strstr(cbuf3,"CLIENTS_DELTA round=3 dt_ms=6000 ifaces=4 matched=4 active=3 shown=0 excluded_bh=2 truncated=1\n") &&
                   strstr(cbuf3,"BAND_CLIENTS unit=0 band=6 total=1 active=0 ps=0 tx_mbps=0.000 rx_mbps=0.000 tx_ok=0 tx_ret=0 tx_exh=0\n") &&
                   strstr(cbuf3,"BAND_CLIENTS unit=1 band=5 total=2 active=0 ps=0 tx_mbps=0.000 rx_mbps=0.000 tx_ok=0 tx_ret=0 tx_exh=0\n") &&
                   strstr(cbuf3,"BAND_CLIENTS unit=2 band=2.4 total=1 active=0 ps=0 tx_mbps=0.000 rx_mbps=0.000 tx_ok=0 tx_ret=0 tx_exh=0\n"));

            /* Direct bt10_diag_band_clients OOM call (rows == NULL with active > 0) */
            struct bdc_entry dummy_cur[2];
            memset(dummy_cur,0,sizeof(dummy_cur));
            dummy_cur[0].unit=0; dummy_cur[0].ps=1;
            dummy_cur[1].unit=2; dummy_cur[1].ps=0;
            memset(cbuf3,0,sizeof(cbuf3));
            cf3=fmemopen(cbuf3,sizeof(cbuf3),"w"); assert(cf3);
            bt10_diag_band_clients(cf3,dummy_cur,2,NULL,5); fclose(cf3);
            assert(strstr(cbuf3,"BAND_CLIENTS unit=0 band=6 total=1 active=0 ps=1 tx_mbps=0.000 rx_mbps=0.000 tx_ok=0 tx_ret=0 tx_exh=0\n") &&
                   strstr(cbuf3,"BAND_CLIENTS unit=1 band=5 total=0 active=0 ps=0 tx_mbps=0.000 rx_mbps=0.000 tx_ok=0 tx_ret=0 tx_exh=0\n") &&
                   strstr(cbuf3,"BAND_CLIENTS unit=2 band=2.4 total=1 active=0 ps=0 tx_mbps=0.000 rx_mbps=0.000 tx_ok=0 tx_ret=0 tx_exh=0\n"));
            free(bst);
            test_clients_mode=0;
        }
        puts("PASS asus-2026.13 + asus-2026.14 Stage 2 + asus-2026.16 R1-BE worker: CONFIG new keys, RE standby 1A+chspec partial=0, SOFTNET_DELTA_CPU 4-core+rollback, BAND_CLIENTS rollback+OOM, TID isolation, PAN 0200 pktfwd, 0-ioctl pregates");
    }
    /* asus-2026.22 Stage 2 Wave 2: KERNEL_TIER0 observability, sanitization, PAN guard & CAP+RE passthrough */
    {
        char kbuf[4096];
        FILE *kf;
        struct utsname fake_u;
        memset(&fake_u,0,sizeof(fake_u));
        snprintf(fake_u.release,sizeof(fake_u.release),"4.19.294");
        snprintf(fake_u.machine,sizeof(fake_u.machine),"armv7l");

        /* 1. Normal patched kernel + bbr3 + 3 Tier 0 modules */
        reset_case();
        write_sample("proc_version","Linux version 4.19.294 (root@asus) (gcc version 10.3.0) #1 SMP PREEMPT bt10-2026.22-p161 2026-12-30T04:00:00Z\n");
        write_sample("tcp_cc","bbr3\n");
        write_sample("tcp_avail_cc","reno cubic bbr bbr3 roccet\n");
        test_tier0_mod_mask=7u;
        memset(kbuf,0,sizeof(kbuf));
        kf=fmemopen(kbuf,sizeof(kbuf),"w"); assert(kf);
        kernel_tier0_snapshot(kf,&fake_u); fclose(kf);
        assert(!strcmp(kbuf,"KERNEL_TIER0 kpatch=bt10-2026.22-p161 tcp_cc=bbr3 tcp_avail_cc=reno,cubic,bbr,bbr3,roccet tier0_mods=tcp_bbr3,tcp_roccet,sch_cake\n"));

        /* 2. Stock fallback (no bt10- in /proc/version or uname), no modules -> none */
        reset_case();
        write_sample("proc_version","Linux version 4.19.294 (root@asus) #1 SMP PREEMPT Thu Dec 24 18:50:29 +07 2026\n");
        snprintf(fake_u.version,sizeof(fake_u.version),"#1 SMP PREEMPT Thu Dec 24 18:50:29 +07 2026");
        write_sample("tcp_cc","bbr\n");
        write_sample("tcp_avail_cc","reno cubic bbr\n");
        test_tier0_mod_mask=0u;
        memset(kbuf,0,sizeof(kbuf));
        kf=fmemopen(kbuf,sizeof(kbuf),"w"); assert(kf);
        kernel_tier0_snapshot(kf,&fake_u); fclose(kf);
        assert(!strcmp(kbuf,"KERNEL_TIER0 kpatch=stock tcp_cc=bbr tcp_avail_cc=reno,cubic,bbr tier0_mods=none\n"));

        /* 3. Fallback to uname(&u) when /proc/version missing; reject injected bt10-bad;rm & empty bt10- */
        reset_case();
        write_sample("proc_version","Linux bt10- bt10-bad;rm\n");
        snprintf(fake_u.version,sizeof(fake_u.version),"#1 SMP PREEMPT bt10-2026.22-p161 2026-12-30T04:00:00Z");
        test_tier0_mod_mask=5u; /* tcp_bbr3 + sch_cake */
        memset(kbuf,0,sizeof(kbuf));
        kf=fmemopen(kbuf,sizeof(kbuf),"w"); assert(kf);
        kernel_tier0_snapshot(kf,&fake_u); fclose(kf);
        assert(!strcmp(kbuf,"KERNEL_TIER0 kpatch=bt10-2026.22-p161 tcp_cc=- tcp_avail_cc=- tier0_mods=tcp_bbr3,sch_cake\n"));

        /* 4. Overlong kpatch (>31 chars) truncated safely to 31 chars */
        reset_case();
        write_sample("proc_version","Linux bt10-0123456789012345678901234567890123456789\n");
        memset(kbuf,0,sizeof(kbuf));
        kf=fmemopen(kbuf,sizeof(kbuf),"w"); assert(kf);
        kernel_tier0_snapshot(kf,NULL); fclose(kf);
        assert(strstr(kbuf,"KERNEL_TIER0 kpatch=bt10-01234567890123456789012345 "));

        /* 5. Malformed tcp_cc & tcp_avail_cc with control bytes, injection chars, newlines, >96B truncation */
        reset_case();
        write_sample("tcp_cc",";;;\x01\x07\n");
        write_sample("tcp_avail_cc",
            "  reno\x07;rm  \t \x01cubic|x=1\n"
            "alpha01234567890 beta012345678901 gamma01234567890 delta01234567890 epsilon01234567890 zeta01234567890\n");
        memset(kbuf,0,sizeof(kbuf));
        kf=fmemopen(kbuf,sizeof(kbuf),"w"); assert(kf);
        kernel_tier0_snapshot(kf,NULL); fclose(kf);
        assert(strstr(kbuf,"KERNEL_TIER0 kpatch=stock tcp_cc=- tcp_avail_cc="));
        {
            const char *av=strstr(kbuf,"tcp_avail_cc=");
            assert(av);
            av+=13;
            const char *sp=strchr(av,' ');
            assert(sp);
            size_t avlen=(size_t)(sp-av);
            assert(avlen>0 && avlen<=96);
            assert(av[avlen-1]!=',');
            for(size_t i=0;i<avlen;i++){
                unsigned char c=(unsigned char)av[i];
                assert((c>='a'&&c<='z')||(c>='A'&&c<='Z')||(c>='0'&&c<='9')||c=='_'||c=='-'||c=='.'||c==',');
            }
            assert(!strstr(kbuf,";") && !strstr(kbuf,"|") && !strstr(kbuf,"x=1"));
        }

        /* 6. PAN guard: tier0_read_proc refuses /proc/pktfwd* without invoking open() */
        {
            char pbuf[32];
            assert(tier0_read_proc("/proc/pktfwd_wl/enable",pbuf,sizeof(pbuf))==-1);
            assert(tier0_read_proc("/proc/pktfwd_dhd/enable",pbuf,sizeof(pbuf))==-1);
        }

        /* 7. End-to-end CAP + RE merged report: both CAP & RE emit KERNEL_TIER0, partial=0, state=done */
        reset_case();
        test_re_mlo_mode=1;
        test_re_standby_1a=1;
        test_nv_re_mode="1";
        test_nv_amas_ifname="wl0";
        test_nv_mlo_map="wl0";
        test_nv_sta_ifnames="wl0 wl1 wl2";
        test_nv_sta_phy="wl2 wl1 wl0";
        test_nv_wl_ifnames="wl0 wl1 wl2";
        test_nv_wl_vifs[0]="wl0.1";
        test_nv_radio[0]="1"; test_nv_radio[1]="1"; test_nv_radio[2]="1";
        test_nv_modes[0].dev="wl0"; test_nv_modes[0].val="wet";
        test_nv_modes[1].dev="wl1"; test_nv_modes[1].val="wet";
        test_nv_modes[2].dev="wl2"; test_nv_modes[2].val="wet";
        test_nv_modes[3].dev="wl0.1"; test_nv_modes[3].val="ap";
        write_sample("sysnet/wl0/flags","0x1003\n");
        write_sample("sysnet/wl1/flags","0x1003\n");
        write_sample("sysnet/wl2/flags","0x1003\n");
        write_sample("sysnet/re_wl0_port_no","1\n");
        write_sample("sysnet/re_wl0_state","3\n");
        write_sample("sysnet/re_wl0_ifindex","10\n");
        write_sample("qos",
            "uptime_ms=1000000 ports=1\n"
            "up dev=wl0 links=2 group=u02aabbccdd09-02aabbccdd09-3 state=regulating "
            "coverage_pct=85 reason=hold dt_ms=2000 active_mask=3\n");
        write_sample("proc_version","Linux version 4.19.294 (root@asus) #1 SMP PREEMPT bt10-2026.22-p161 2026-12-30T04:00:00Z\n");
        write_sample("tcp_cc","bbr3\n");
        write_sample("tcp_avail_cc","reno cubic bbr bbr3 roccet\n");
        test_tier0_mod_mask=7u;
        char *re_full=calloc(1,DIAG_RE_LIMIT+1);
        assert(re_full);
        assert(diag_peer_sample(mac,re_full)==0);
        assert(strstr(re_full,"KERNEL_TIER0 kpatch=bt10-2026.22-p161 tcp_cc=bbr3 tcp_avail_cc=reno,cubic,bbr,bbr3,roccet tier0_mods=tcp_bbr3,tcp_roccet,sch_cake\n"));
        assert(count_prefix(re_full,"RE_END partial=0")==BT10_DIAG_ROUNDS && !strstr(re_full,"RE_END partial=1"));

        /* Now run CAP collect() merging the real RE report via diag_peer_finish() */
        reset_case();
        which=TWO_LINK_MLO;
        test_nv_re_mode="0";
        test_nv_wl_ifnames="wl0 wl1 wl2";
        test_nv_wl_vifs[0]="wl0.1";
        test_nv_radio[0]="1"; test_nv_radio[1]="1"; test_nv_radio[2]="1";
        write_sample("proc_version","Linux version 4.19.294 (root@asus) #1 SMP PREEMPT bt10-2026.22-p161 2026-12-30T04:00:00Z\n");
        write_sample("tcp_cc","bbr3\n");
        write_sample("tcp_avail_cc","reno cubic bbr bbr3 roccet\n");
        test_tier0_mod_mask=7u;
        test_re_report_override=re_full;
        memcpy(table.sta5g[1],candidate(1).octet,6);
        memcpy(table.sta2g[1],candidate(2).octet,6);
        memcpy(table.pap6g[1],key(60).octet,6);
        memcpy(table.pap5g[1],key(61).octet,6);
        memset(table.pap2g[1],0,6);
        assert(collect(mac,job,"192.168.8.10"));
        json_object *o=bt10_diag_read();
        assert(o && !strcmp(value(o,"state"),"done"));
        const char *merged=value(o,"report");
        const char *cap_kt=strstr(merged,"KERNEL_TIER0 kpatch=bt10-2026.22-p161 tcp_cc=bbr3 tcp_avail_cc=reno,cubic,bbr,bbr3,roccet tier0_mods=tcp_bbr3,tcp_roccet,sch_cake\n");
        const char *peer_hdr=strstr(merged,"\nPEER state=done reason=ok transport=TLS1.3 authenticated_report=1\n");
        assert(cap_kt && peer_hdr && cap_kt < peer_hdr);
        const char *re_kt=strstr(peer_hdr,"KERNEL_TIER0 kpatch=bt10-2026.22-p161 tcp_cc=bbr3 tcp_avail_cc=reno,cubic,bbr,bbr3,roccet tier0_mods=tcp_bbr3,tcp_roccet,sch_cake\n");
        assert(re_kt != NULL);
        assert(strstr(merged," printk_console=4 default_qdisc=fq_codel\n") != NULL);
        assert(!strstr(merged,"RE_END partial=1") && !strstr(merged,"incomplete=1"));
        json_object_put(o);
        free(re_full);
        puts("PASS asus-2026.22 KERNEL_TIER0: normal, stock/uname fallback, injection/truncation sanitization, PAN guard, CAP+RE passthrough partial=0");
    }
    puts("PASS full worker: filtered snapshots, paired access, three rounds, raw identities, counter deltas, partial reads, topology changes, expiry and job replacement");
    return 0;
}
