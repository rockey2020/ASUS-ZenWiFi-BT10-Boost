/* Compile the real node snapshot and delta implementation. Only the private
 * queue snapshot, fake sysfs and a synthetic impl103 driver are visible. */
#include <assert.h>
#include <stdio.h>
#include <time.h>
#include <sys/stat.h>
#include <fcntl.h>
#include <string.h>
static long seconds=1000;
static int test_clock(clockid_t id,struct timespec *ts)
{
    assert(id==CLOCK_MONOTONIC);
    ts->tv_sec=seconds;ts->tv_nsec=0;
    return 0;
}
static int test_open(const char *path,int flags,...)
{
    assert(!strcmp(path,"/var/run/bt10-backhaul-qos.status") && !(flags&(O_CREAT|O_WRONLY|O_RDWR)));
    return open("queue",flags);
}
static int test_fstat(int fd,struct stat *st)
{
    int rc=fstat(fd,st);
    if(!rc) st->st_uid=0;
    return rc;
}
enum test {
    NORMAL,SPLIT,SINGLE,IDLE,UNSTABLE,INVALID_BSSID,STA_WRONG,WRONG_MLD,
    MISSING,STALE,DIFFERENT,NO_STATS,CAP,NO_AMAS,NO_MAP,RESTART,DUP_ID,
    BAD_STA_LEN,NO_BRIDGE,UNKNOWN_MODE,NO_LIST,WRONG_MODE,ACTIVE_SUBSET,
    WRONG_MASK,WRONG_INSTANCE,OLD_QUEUE,SEPARATE,PARTIAL_INFO,CHANGED_AID,
    REAL_APSTA,AP_FALLBACK,FOREIGN_SCB,STA_UNSUP,TID_DEFAULT,MSI_FALLBACK,
    MSI_FALLBACK_LOCAL,
    TWO_LINK_MLO_RE,THREE_LINK_FAULT_RE,TWO_LINK_BAD_EA_MSI_RE,
    TWO_LINK_ZERO_PEER_PARENT_EA_MSI_RE,TWO_LINK_ZERO_PEER_OTHER_EA_MSI_RE,
    ZERO_BSSID_CLEAN,ZERO_BSSID_MCAST_PEER,ZERO_BSSID_STRAY_PEER,
    ZERO_BSSID_DUP_ROW,ZERO_BSSID_TRUNC_INFO,ZERO_BSSID_MLO_FAIL,ZERO_BSSID_STA_FAIL,
    ASSOC_EMPTY_MCAST_PEER,ASSOC_EMPTY_STRAY_PEER,ASSOC_EMPTY_DUP_ROW,
    ASSOC_EMPTY_TRUNC_INFO,ASSOC_EMPTY_STA_FAIL,
    UPLINK_WIRED,UPLINK_ONBOARDING,
    UPLINK_REAL_FAIL,BHD_DISABLED,
    RADIO2_OFF_DOWN,RADIO2_OFF_UP_ADV,IFACE2_DOWN_LISTED,
    IFACE2_DOWN_UNLISTED,IFACE2_DRVINFO_FAIL,RADIO0_PRIMARY_OFF,
    /* asus-2026.14 Stage 2 18-group RE scenarios */
    T01_STANDBY_1A,T01_STANDBY_ENOENT,T01_STANDBY_V8_UNASSOC,
    T01E_AID0,T01E_ACTIVE0,T01E_ASSOC0_SID0,T01B_ZERO_INIT,
    T02_CHSPEC_1A_1C,T02_CHSPEC_1B_1C,T02_INACTIVE_EMPTY,
    T04_NON_U0_S1,T04_NON_U0_S2,
    T06_SELF_MLD_TAMPER,T06_INACTIVE_WITH_ROW,T06_FOREIGN_M,
    T06_MCAST_EA,T06_LOCAL_EA,T06_PARENT_MLD_EA,
    T07_AID14_MISMATCH,T07_1B_AID_HIGHBITS,T07_1B_AID_OOB,
    T08_WRONG_SID2,T08_ASSOC_SELF_BIT,T08_ACTIVE_SELF_BIT,
    T09_STA_ASSOC_SET,T09_STA_EIO,T09_STA_GENERIC_NEG1,
    T10_TWO_NONZERO_ROWS,T10_CROSS_RADIO_EA_C2,
    T12_RE_1OF3_DEGRADED,
    T13_T14_TID_ISOLATION,
    T15_EVIDENCE_C1,T15_EVIDENCE_C2,T15_EVIDENCE_C3,T15_EVIDENCE_C4,
    T15_EVIDENCE_C5_AID,T15_EVIDENCE_C5_ASSOC,
    /* asus-2026.15 Stage 2 + R1-BE Report C golden + teardown_inactive adversarial matrix */
    REPORT_C_GOLDEN_RE,REPORT_C_GOLDEN_EFAULT,REPORT_C_GOLDEN_ENOENT,REPORT_C_MEMBER1_EA,
    REPORT_C_PREV_2G_EA,REPORT_C_MAX_AID_2007,REPORT_C_NON_U0_S1_TEARDOWN,
    TEARDOWN_TTLM_NONZERO,TEARDOWN_TTLM1_NONZERO,TEARDOWN_ASSOC_NONZERO,TEARDOWN_ACTIVE_NONZERO,
    TEARDOWN_MODE_NONZERO,TEARDOWN_EML_NONZERO,
    TEARDOWN_TID_MAP_NONZERO,TEARDOWN_SID_NONZERO,
    TEARDOWN_AID_BIT14,TEARDOWN_AID_BIT15,
    TEARDOWN_LOCAL_EA,TEARDOWN_MCAST_EA,TEARDOWN_ZERO_EA,
    TEARDOWN_TWO_ROWS,
    TEARDOWN_STA_ASSOC,TEARDOWN_STA_NONZERO_MLD,TEARDOWN_STA_EIO,
    TEARDOWN_STA_SHORT_PEER,TEARDOWN_STA_HALF_PEER,
    /* asus-2026.14 Stage R1-BE regressions */
    POC_B1A_DIRTY_1C,POC_B1B_INACTIVE_ZERO_ROW,POC_B1B_INACTIVE_LINKS_NONZERO,
    POC_B2_C2_BEFORE_MEMBER_FALLBACK,POC_B2_CLEAN_MEMBER_FALLBACK,
    P6B_BSS2_OFF_DOWN_LISTED,P6B_BSS2_OFF_UP_ADV_LISTED,
    P6B_BSS2_OFF_UNLISTED,P6B_BSS0_PRIMARY_OFF,
    /* asus-2026.14 Stage R2-BE regressions (PROBE R5a/R5b/R5c & 2-link MLI) */
    PROBE_R5A_BSS1_OFF,PROBE_R5B_RADIO1_OFF,
    PROBE_R5C_MEMBER_EMPTY_MSI,PROBE_R5C_MEMBER_INACTIVE_EMPTY,
    HEALTHY_2OF3_MLI2_RADIO2_OFF,HEALTHY_2OF3_MLI2_BSS2_OFF
};
static enum test scenario;
static int is_s14_scn(void) {
    return scenario >= T01_STANDBY_1A &&
           !(scenario >= P6B_BSS2_OFF_DOWN_LISTED && scenario <= HEALTHY_2OF3_MLI2_BSS2_OFF);
}
static int is_r5_scn(void) {
    return scenario >= PROBE_R5A_BSS1_OFF && scenario <= PROBE_R5C_MEMBER_INACTIVE_EMPTY;
}
static int is_mli2_healthy_scn(void) {
    return scenario == HEALTHY_2OF3_MLI2_RADIO2_OFF || scenario == HEALTHY_2OF3_MLI2_BSS2_OFF;
}
static int is_report_c_scn(void) {
    return scenario >= REPORT_C_GOLDEN_RE && scenario <= TEARDOWN_STA_HALF_PEER;
}
static int is_report_c_mac_scn(void) {
    return scenario >= REPORT_C_GOLDEN_RE && scenario <= REPORT_C_MAX_AID_2007;
}
static int is_t04_scn(void) {
    return scenario == T04_NON_U0_S1 || scenario == T04_NON_U0_S2 ||
           scenario == REPORT_C_NON_U0_S1_TEARDOWN ||
           scenario == POC_B2_C2_BEFORE_MEMBER_FALLBACK ||
           scenario == POC_B2_CLEAN_MEMBER_FALLBACK;
}
static int is_t15_scn(void) { return scenario >= T15_EVIDENCE_C1 && scenario <= T15_EVIDENCE_C5_ASSOC; }
static unsigned re_drvinfo_hits[3], re_flag_fopen_hits[3], re_ioctl_hits[3];
static int re_radio_is_off(int u)
{
    if(u==2) return scenario==RADIO2_OFF_DOWN || scenario==RADIO2_OFF_UP_ADV ||
                    scenario==HEALTHY_2OF3_MLI2_RADIO2_OFF;
    if(u==1) return scenario==PROBE_R5B_RADIO1_OFF;
    if(u==0) return scenario==RADIO0_PRIMARY_OFF;
    return 0;
}
static int re_bss_is_off(int u)
{
    if(u==2) return scenario==P6B_BSS2_OFF_DOWN_LISTED ||
                    scenario==P6B_BSS2_OFF_UP_ADV_LISTED ||
                    scenario==P6B_BSS2_OFF_UNLISTED ||
                    scenario==HEALTHY_2OF3_MLI2_BSS2_OFF;
    if(u==1) return scenario==PROBE_R5A_BSS1_OFF;
    if(u==0) return scenario==P6B_BSS0_PRIMARY_OFF;
    return 0;
}
static int re_iface_is_down(int u)
{
    if(u==2) return scenario==IFACE2_DOWN_LISTED || scenario==IFACE2_DOWN_UNLISTED;
    return 0;
}
static int is_zero_bssid_scn(void)
{
    return scenario>=ZERO_BSSID_CLEAN && scenario<=ZERO_BSSID_STA_FAIL;
}
static int is_assoc_empty_scn(void)
{
    return scenario>=ASSOC_EMPTY_MCAST_PEER && scenario<=ASSOC_EMPTY_STA_FAIL;
}
static int is_two_link_unassoc_scn(void)
{
    return scenario==IDLE || scenario==TWO_LINK_MLO_RE || scenario==THREE_LINK_FAULT_RE ||
           scenario==TWO_LINK_BAD_EA_MSI_RE ||
           scenario==TWO_LINK_ZERO_PEER_PARENT_EA_MSI_RE ||
           scenario==TWO_LINK_ZERO_PEER_OTHER_EA_MSI_RE ||
           scenario==RADIO2_OFF_DOWN || scenario==RADIO2_OFF_UP_ADV ||
           scenario==IFACE2_DOWN_LISTED || scenario==IFACE2_DOWN_UNLISTED ||
           scenario==IFACE2_DRVINFO_FAIL ||
           (scenario>=P6B_BSS2_OFF_DOWN_LISTED && scenario<=P6B_BSS2_OFF_UNLISTED) ||
           is_r5_scn() || is_mli2_healthy_scn() ||
           is_zero_bssid_scn() || is_assoc_empty_scn() ||
           (is_s14_scn() && !is_t15_scn() && !is_t04_scn() && scenario!=T12_RE_1OF3_DEGRADED);
}
static FILE *test_fopen(const char *path,const char *mode)
{
    if(!strncmp(path,"sysnet/",7)){
        assert(!strcmp(mode,"r"));
        if(!strncmp(path,"sysnet/wl",9) && path[9]>='0' && path[9]<='2' && !strcmp(path+10,"/flags")){
            int u=path[9]-'0';
            re_flag_fopen_hits[u]++;
            assert(!re_radio_is_off(u) && !re_bss_is_off(u));
        }
        return fopen(path,mode);
    }
    assert(!strncmp(path,"/sys/class/net/",15) && !strcmp(mode,"r"));
    if(strstr(path,"brif/") && (scenario==NO_BRIDGE ||
       (is_t04_scn() ? !strstr(path,"brif/wl1/") : (!strstr(path,"brif/wl0/") && scenario!=SEPARATE)))) return NULL;
    static char normal[]="3\n";
    return fmemopen(normal,sizeof(normal),"r");
}
static int test_re_drvinfo_ok(const char *dev)
{
    assert(!strncmp(dev,"wl",2) && dev[2]>='0' && dev[2]<='2' && !dev[3]);
    int u=dev[2]-'0';
    re_drvinfo_hits[u]++;
    assert(!re_radio_is_off(u) && !re_bss_is_off(u) && !re_iface_is_down(u));
    if(scenario==IFACE2_DRVINFO_FAIL && u==2) return 0;
    return 1;
}
#define BT10_DIAG_TEST 1
#define DIAG_SYS_NET "sysnet"
#define bt10_wl_drvinfo_ok test_re_drvinfo_ok
#define open test_open
#define fstat test_fstat
#define fopen test_fopen
#define clock_gettime test_clock
#define main re_worker
#include "rc/bt10_diag.c"
#include "rc/bt10_diag_re.h"
#undef main
#undef clock_gettime
#undef open
#undef fopen
#undef fstat

static void write_sysnet_flag(const char *dev,const char *val)
{
    char d[64],p[80];
    mkdir("sysnet",0700);
    snprintf(d,sizeof(d),"sysnet/%s",dev);
    mkdir(d,0700);
    snprintf(p,sizeof(p),"sysnet/%s/flags",dev);
    FILE *f=fopen(p,"w");
    assert(f);
    fputs(val,f);
    assert(!fclose(f));
}

static unsigned queries,bssid_count[3],sta_gets,maps;
static bdr_mac addr(int id)
{
    bdr_mac a={{2,3,4,5,6,(uint8_t)id}};
    return a;
}
static bdr_mac rc_mac(uint8_t last_byte)
{
    bdr_mac a={{0x02,0xaa,0xbb,0xcc,0x95,last_byte}};
    return a;
}
static bdr_mac re_peer_mac(int u)
{
    if(is_report_c_mac_scn()) return rc_mac(u==0?0x18:u==1?0x14:0x10);
    return addr(16+u);
}
static int unit_of(const char *dev)
{
    assert(!strncmp(dev,"wl",2) && dev[2]>='0' && dev[2]<='2' && !dev[3]);
    int u=dev[2]-'0';
    assert(!re_radio_is_off(u) && !re_bss_is_off(u) && !re_iface_is_down(u) &&
           !(scenario==IFACE2_DRVINFO_FAIL && u==2));
    re_ioctl_hits[u]++;
    assert(++queries<=60);
    return u;
}
static int is_real_apsta(void)
{
    return scenario==REAL_APSTA || scenario==STA_UNSUP ||
           scenario==TID_DEFAULT || scenario==MSI_FALLBACK ||
           scenario==MSI_FALLBACK_LOCAL || scenario>=TWO_LINK_MLO_RE;
}
char *nvram_get(const char *name)
{
    if(!strcmp(name,"re_mode")) return scenario==CAP?"0":"1";
    if(!strcmp(name,"wl0_radio")) return re_radio_is_off(0)?"0":"1";
    if(!strcmp(name,"wl1_radio")) return re_radio_is_off(1)?"0":"1";
    if(!strcmp(name,"wl2_radio")) return re_radio_is_off(2)?"0":"1";
    if(!strcmp(name,"wl0_bss_enabled")) return re_bss_is_off(0)?"0":"1";
    if(!strcmp(name,"wl1_bss_enabled")) return re_bss_is_off(1)?"0":"1";
    if(!strcmp(name,"wl2_bss_enabled")) return re_bss_is_off(2)?"0":"1";
    if(!strcmp(name,"amas_ifname")) return scenario==NO_AMAS?"wan0":is_t04_scn()?"wl1":"wl0";
    if(!strcmp(name,"mlo_map")) return scenario==NO_MAP?"wl9":is_t04_scn()?"wl1":is_real_apsta()?"wl0":"wl1";
    if(!strcmp(name,"bt10_bh_qos")) return scenario==BHD_DISABLED?"0":"1";
    if(!strcmp(name,"no_service")) return "0";
    assert(!strcmp(name,"sta_ifnames") || !strcmp(name,"sta_phy_ifnames"));
    if(scenario==IFACE2_DOWN_UNLISTED || scenario==P6B_BSS2_OFF_UNLISTED) return "wl0 wl1";
    return scenario==NO_LIST?"wl0":"wl0 wl1 wl2";
}
int wl_ioctl(char *dev,int cmd,void *buf,int len)
{
    int u=unit_of(dev);
    switch(cmd){
    case WLC_GET_INSTANCE:
        *(int *)buf=(u==1 && scenario==WRONG_INSTANCE)?0:u;
        return 0;
    case WLC_GET_AP:
        if(u==1 && scenario==UNKNOWN_MODE) return -1;
        *(int *)buf=is_real_apsta() ? 1 : (scenario==SINGLE && u!=0);
        return 0;
    case WLC_GET_BSSID:
        assert(len==6 && !(scenario==SINGLE && u));
        bssid_count[u]++;
        if(is_zero_bssid_scn() && u==2){ memset(buf,0,6); return 0; }
        if(is_r5_scn() && u==2){ memset(buf,0,6); return 0; }
        if((scenario==PROBE_R5C_MEMBER_EMPTY_MSI || scenario==PROBE_R5C_MEMBER_INACTIVE_EMPTY) && u==1){
            memset(buf,0,6); return 0;
        }
        if(is_t04_scn() && u==0){ errno=EINVAL; return -EINVAL; }
        if((scenario==POC_B2_C2_BEFORE_MEMBER_FALLBACK || scenario==POC_B2_CLEAN_MEMBER_FALLBACK) && u==2){
            errno=EINVAL; return -EINVAL;
        }
        if(scenario==T12_RE_1OF3_DEGRADED && (u==1 || u==2)){ errno=EINVAL; return -EINVAL; }
        if(is_s14_scn() && !is_t04_scn() && !is_t15_scn() && scenario!=T12_RE_1OF3_DEGRADED && u==2){
            errno=EINVAL; return -EINVAL;
        }
        if((scenario==IDLE || is_assoc_empty_scn()) && u==2) return -1;
        if((scenario==TWO_LINK_MLO_RE || scenario==THREE_LINK_FAULT_RE ||
            scenario==TWO_LINK_BAD_EA_MSI_RE ||
            scenario==TWO_LINK_ZERO_PEER_PARENT_EA_MSI_RE ||
            scenario==TWO_LINK_ZERO_PEER_OTHER_EA_MSI_RE) && u==2) return -1;
        if((scenario==MSI_FALLBACK || scenario==MSI_FALLBACK_LOCAL) && u==1) return -1;
        if(scenario==INVALID_BSSID && u==1){ memset(buf,0xff,6);return 0; }
        if(is_report_c_mac_scn()){ *(bdr_mac *)buf=re_peer_mac(u); return 0; }
        *(bdr_mac *)buf=addr(scenario==UNSTABLE && u==1 && bssid_count[u]>1?88:16+u);
        return 0;
    case WLC_GET_ASSOCLIST:
        assert((u==2 && (scenario==IDLE || is_assoc_empty_scn() ||
                         scenario==TWO_LINK_MLO_RE ||
                         scenario==THREE_LINK_FAULT_RE || scenario==TWO_LINK_BAD_EA_MSI_RE ||
                         scenario==TWO_LINK_ZERO_PEER_PARENT_EA_MSI_RE ||
                         scenario==TWO_LINK_ZERO_PEER_OTHER_EA_MSI_RE ||
                         scenario==POC_B2_C2_BEFORE_MEMBER_FALLBACK ||
                         scenario==POC_B2_CLEAN_MEMBER_FALLBACK ||
                         (is_s14_scn() && !is_t04_scn() && !is_t15_scn()))) ||
               (u==0 && is_t04_scn()) ||
               (u==1 && (scenario==MSI_FALLBACK || scenario==MSI_FALLBACK_LOCAL ||
                         scenario==T12_RE_1OF3_DEGRADED)));
        if(scenario==MSI_FALLBACK || scenario==MSI_FALLBACK_LOCAL ||
           scenario==TWO_LINK_MLO_RE || scenario==THREE_LINK_FAULT_RE ||
           scenario==TWO_LINK_BAD_EA_MSI_RE ||
           scenario==TWO_LINK_ZERO_PEER_PARENT_EA_MSI_RE ||
           scenario==TWO_LINK_ZERO_PEER_OTHER_EA_MSI_RE ||
           ((scenario==POC_B2_C2_BEFORE_MEMBER_FALLBACK || scenario==POC_B2_CLEAN_MEMBER_FALLBACK) && u==2)){
            errno=EOPNOTSUPP; return -EOPNOTSUPP;
        }
        if(len < 3076) { errno=E2BIG; return -E2BIG; }
        assert(((maclist_t *)buf)->count >= 512);
        ((maclist_t *)buf)->count=0;
        return 0;
    case WLC_GET_RATE:
        *(int *)buf=2400;
        return 0;
    case WLC_GET_RSSI:
        if(is_report_c_mac_scn()){
            bdr_mac exp=re_peer_mac(u);
            assert(!memcmp(&((scb_val_t *)buf)->ea,&exp,6));
            ((scb_val_t *)buf)->val=u==0?-55:-38;
            return 0;
        }
        assert(((scb_val_t *)buf)->ea.octet[5]==(scenario==MSI_FALLBACK_LOCAL && u==1 ? 66 : 16+u));
        ((scb_val_t *)buf)->val=-47;
        return 0;
    default: assert(0);return -1;
    }
}
int wl_iovar_getint(char *dev,char *key,int *value)
{
    int u=unit_of(dev);
    if(!strcmp(key,"apsta")){ *value=is_real_apsta()?1:0; return 0; }
    if(!strcmp(key,"wet")){ *value=0; return 0; }
    assert(!strcmp(key,"ap"));
    if(scenario==AP_FALLBACK || (u==1 && scenario==UNKNOWN_MODE)) return -1;
    *value=scenario==SINGLE && u!=0;
    return 0;
}
int wl_iovar_getbuf(char *dev,char *name,void *req,int size,void *out,int len)
{
    int u=unit_of(dev);
    memset(out,0,len);
    if(!strcmp(name,"sta_info")){
        sta_info_t *v=out;
        if(is_s14_scn() && !is_t15_scn() &&
           ((is_t04_scn() && u==0) ||
            (scenario==T12_RE_1OF3_DEGRADED && (u==1 || u==2)) ||
            (!is_t04_scn() && scenario!=T12_RE_1OF3_DEGRADED && u==2))){
            assert(size==6);
            bdr_mac exp_ea;
            if(is_report_c_mac_scn()){
                exp_ea = scenario==REPORT_C_MEMBER1_EA ? rc_mac(0x14) :
                         scenario==REPORT_C_PREV_2G_EA ? rc_mac(0x10) : rc_mac(0x18);
            } else if(scenario==REPORT_C_NON_U0_S1_TEARDOWN){
                exp_ea = addr(17);
            } else if(scenario>=TEARDOWN_TTLM_NONZERO && scenario<=TEARDOWN_STA_HALF_PEER){
                exp_ea = addr(16);
            } else {
                int expected_id = (scenario==T12_RE_1OF3_DEGRADED && u==1) ? 27 : 28;
                exp_ea = addr(expected_id);
            }
            assert(!memcmp(req,&exp_ea,6));
            sta_gets++;
            if(scenario==T09_STA_EIO || scenario==TEARDOWN_STA_EIO){ errno=EIO; return -EIO; }
            if(scenario==T09_STA_GENERIC_NEG1){ errno=0; return -1; }
            if(scenario==T09_STA_ASSOC_SET || scenario==TEARDOWN_STA_ASSOC){
                v->ver=8; v->len=sizeof(*v); v->flags=WL_STA_ASSOC|WL_STA_SCBSTATS;
                v->aid=0xc02a; v->in=seconds; v->ea=exp_ea; v->peer_mld=addr(16);
                return 0;
            }
            if(scenario==TEARDOWN_STA_NONZERO_MLD){
                v->ver=8; v->len=sizeof(*v); v->flags=0; v->ea=exp_ea; v->peer_mld=addr(16);
                return 0;
            }
            if(scenario==TEARDOWN_STA_SHORT_PEER || scenario==TEARDOWN_STA_HALF_PEER){
                v->ver=8;
                v->len=scenario==TEARDOWN_STA_SHORT_PEER ? offsetof(sta_info_t,peer_mld) :
                       offsetof(sta_info_t,peer_mld)+3;
                v->flags=0; v->ea=exp_ea;
                return 0;
            }
            if(scenario==T01_STANDBY_V8_UNASSOC || scenario==REPORT_C_GOLDEN_RE ||
               scenario==REPORT_C_MEMBER1_EA || scenario==REPORT_C_PREV_2G_EA ||
               scenario==REPORT_C_MAX_AID_2007 || scenario==REPORT_C_NON_U0_S1_TEARDOWN){
                v->ver=8; v->len=sizeof(*v); v->flags=0; v->ea=exp_ea;
                return 0;
            }
            if(scenario==T01_STANDBY_ENOENT || scenario==REPORT_C_GOLDEN_ENOENT){ errno=ENOENT; return -ENOENT; }
            errno=EFAULT; return -EFAULT;
        }
        bdr_mac want_ea = is_report_c_mac_scn() ? re_peer_mac(u) :
                          addr((scenario==MSI_FALLBACK_LOCAL && u==1) ? 66 : 16+u);
        assert(size==6 && !memcmp(req,&want_ea,6));
        if(u==2 && (scenario==ZERO_BSSID_STA_FAIL || scenario==ASSOC_EMPTY_STA_FAIL))
            return -1;
        sta_gets++;
        v->ver=8;v->len=sizeof(*v);v->flags=WL_STA_ASSOC|WL_STA_SCBSTATS;
        v->aid=is_report_c_mac_scn()?0x022d:0xc02a;v->in=seconds;
        v->ea=want_ea;
        if(is_real_apsta()){
            v->peer_mld=is_report_c_mac_scn() ? rc_mac(0x18) :
                        is_t04_scn() ? addr(17) : addr(16);
            if(!u) v->rspec_map_aap[0]=EHT_RSPEC(11,2)|WL_RSPEC_BW_160MHZ|
                EHT_GI_TO_RSPEC(WL_RSPEC_EHT_2x_LTF_GI_0_8us);
        }
        else if(scenario!=SINGLE) v->peer_mld=addr(32);
        v->tx_ucast_bytes=125000*seconds;
        v->rx_ucast_bytes=250000*seconds;
        v->tx_pkts_total=20*seconds;
        v->tx_pkts_retries=5*seconds;
        if(!u && scenario==RESTART) v->tx_pkts_total=0;
        if(!u && scenario==CHANGED_AID) v->aid++;
        if(u==1 && (scenario==STA_WRONG || scenario==T15_EVIDENCE_C4)) v->ea=addr(91);
        if(u==1 && scenario==WRONG_MLD) v->peer_mld=addr(33);
        if(u==1 && scenario==NO_STATS) v->flags&=~WL_STA_SCBSTATS;
        if(u==1 && scenario==BAD_STA_LEN) v->len=offsetof(sta_info_t,peer_mld);
        return 0;
    }
    if(!strcmp(name,"bs_data")){
        iov_bs_data_struct_t *h=out;
        iov_bs_data_counters_t c={0};
        assert(size==4 && len==8192 && *(uint32_t *)req==SCB_BS_DATA_FLAG_NO_RESET);
        h->structure_version=SCB_BS_DATA_STRUCT_VERSION;
        h->structure_count=1;
        h->structure_record[0].station_address=re_peer_mac(u);
        c.throughput=4567890;c.acked=300;c.retry=12;c.airtime=80000;
        c.time_delta=1000000;c.txbw=3;c.txmcs=11;c.txnss=2;
        memcpy(&h->structure_record[0].station_counters,&c,sizeof(c));
        return 0;
    }
    assert(!strcmp(name,"mlo"));
    uint16_t cmd;
    memcpy(&cmd,req,2);
    if(cmd==WL_MLO_CMD_INFO){
        bdr_info *m=out;
        assert(size==8 && len==16384);
        if(scenario==PARTIAL_INFO && u==2) return -1;
        if(scenario==ZERO_BSSID_MLO_FAIL && u==2) return -1;
        if(is_s14_scn()){
            bdr_mac pmld = is_report_c_mac_scn() ? rc_mac(0x18) :
                           is_t04_scn() ? addr(17) : addr(16);
            unsigned amap = is_t04_scn() ? 6 : scenario==T12_RE_1OF3_DEGRADED ? 1 : is_t15_scn() ? 7 : 3;
            unsigned sstar = (scenario==T04_NON_U0_S1 ||
                              scenario==REPORT_C_NON_U0_S1_TEARDOWN ||
                              scenario==POC_B2_C2_BEFORE_MEMBER_FALLBACK ||
                              scenario==POC_B2_CLEAN_MEMBER_FALLBACK) ? 1 :
                             scenario==T04_NON_U0_S2 ? 2 : 0;
            int sb_u = is_t04_scn() ? 0 : 2;
            m->ver=1; m->num_links=3; m->enab=m->mlo_active=1;
            m->self_mld_addr=is_report_c_mac_scn() ? rc_mac(0x09) : addr(64);
            for(int i=0;i<3;i++){
                m->mli[i].wlc_unit=i; m->mli[i].link_id=i;
                m->mli[i].mode=WL_MLO_LINK_MODE_STA;
                m->mli[i].link_addr=is_report_c_mac_scn() ? rc_mac(i==0?0x09:i==1?0x04:0x00) : addr(65+i);
                m->mli[i].chspec=i==0?0x7041:i==1?0xeb32:0x100b;
            }
            if(is_t15_scn()){
                m->no_of_mlo_scb=1;
                bdr_row *s=&m->msi[0];
                s->ea=addr(16+u); s->peer_mld_addr=pmld; s->aid=42;
                s->scb_link_id=0; s->assoc_linkid_bmp=s->active_link_map=7;
                s->ttlm[0]=s->ttlm[1]=255;
                if(scenario==T15_EVIDENCE_C1 && u==0){
                    m->no_of_mlo_scb=2;
                    m->msi[1]=*s; m->msi[1].ea=addr(88);
                } else if(scenario==T15_EVIDENCE_C2 && u==1){
                    s->ea=addr(18); /* impersonate wl2's EA on wl1 */
                } else if(scenario==T15_EVIDENCE_C3 && u==2){
                    s->scb_link_id=1; /* usurp non-primary link_id=1 */
                } else if(scenario==T15_EVIDENCE_C5_AID && u==1){
                    s->aid=43; /* aid14 mismatch */
                } else if(scenario==T15_EVIDENCE_C5_ASSOC && u==1){
                    s->assoc_linkid_bmp=1; /* missing bit 1 */
                }
                m->len=offsetof(bdr_info,msi)+m->no_of_mlo_scb*sizeof(bdr_row);
                return 0;
            }
            if(scenario==T12_RE_1OF3_DEGRADED && u==1){
                m->no_of_mlo_scb=1;
                bdr_row *s=&m->msi[0];
                s->ea=addr(27); s->peer_mld_addr=pmld; s->aid=42;
                s->scb_link_id=0; s->assoc_linkid_bmp=1; s->active_link_map=1;
                s->ttlm[0]=s->ttlm[1]=0;
                m->len=offsetof(bdr_info,msi)+sizeof(bdr_row);
                return 0;
            }
            if(u==sb_u){
                if(scenario==T02_INACTIVE_EMPTY){
                    m->mlo_active=0; m->num_links=0; m->no_of_mlo_scb=0;
                    m->len=offsetof(bdr_info,msi);
                    return 0;
                }
                if(scenario==POC_B1B_INACTIVE_ZERO_ROW){
                    m->mlo_active=0; m->num_links=0; m->no_of_mlo_scb=1;
                    memset(&m->msi[0],0,sizeof(m->msi[0]));
                    m->len=offsetof(bdr_info,msi)+sizeof(bdr_row);
                    return 0;
                }
                if(scenario==POC_B1B_INACTIVE_LINKS_NONZERO){
                    m->mlo_active=0; m->num_links=3; m->no_of_mlo_scb=0;
                    m->len=offsetof(bdr_info,msi);
                    return 0;
                }
                if(scenario==POC_B1A_DIRTY_1C){
                    m->no_of_mlo_scb=1;
                    memset(&m->msi[0],0,sizeof(m->msi[0]));
                    m->msi[0].aid=42; m->msi[0].assoc_linkid_bmp=3; m->msi[0].scb_link_id=2;
                    m->len=offsetof(bdr_info,msi)+sizeof(bdr_row);
                    return 0;
                }
                if(scenario==T02_CHSPEC_1A_1C || scenario==T02_CHSPEC_1B_1C || scenario==T12_RE_1OF3_DEGRADED)
                    m->mli[u].chspec^=0x000a;
                if(scenario==T06_SELF_MLD_TAMPER) m->self_mld_addr.octet[5]^=0x33;
                if(scenario==T06_INACTIVE_WITH_ROW) m->mlo_active=0;
                int idx = (scenario==T02_CHSPEC_1A_1C || scenario==T02_CHSPEC_1B_1C) ? 1 : 0;
                m->no_of_mlo_scb = (scenario==T02_CHSPEC_1A_1C || scenario==T02_CHSPEC_1B_1C) ? 3 :
                                   (scenario==T10_TWO_NONZERO_ROWS || scenario==TEARDOWN_TWO_ROWS) ? 2 : 1;
                bdr_row *s=&m->msi[idx];
                if(is_report_c_scn()){
                    memset(s,0,sizeof(*s));
                    s->ea = scenario==REPORT_C_MEMBER1_EA ? rc_mac(0x14) :
                            scenario==REPORT_C_PREV_2G_EA ? rc_mac(0x10) : pmld;
                    s->aid = scenario==REPORT_C_MAX_AID_2007 ? 2007 : 0x022c;
                    s->amt_idx = 27;
                    if(scenario==TEARDOWN_TTLM_NONZERO) s->ttlm[0]=0xff;
                    else if(scenario==TEARDOWN_TTLM1_NONZERO) s->ttlm[1]=0xff;
                    else if(scenario==TEARDOWN_ASSOC_NONZERO) s->assoc_linkid_bmp=3;
                    else if(scenario==TEARDOWN_ACTIVE_NONZERO) s->active_link_map=3;
                    else if(scenario==TEARDOWN_MODE_NONZERO) s->mode=1;
                    else if(scenario==TEARDOWN_EML_NONZERO) s->eml_bitmap=1;
                    else if(scenario==TEARDOWN_TID_MAP_NONZERO) s->tid_map=1;
                    else if(scenario==TEARDOWN_SID_NONZERO) s->scb_link_id=1;
                    else if(scenario==TEARDOWN_AID_BIT14) s->aid=0x4000;
                    else if(scenario==TEARDOWN_AID_BIT15) s->aid=0x8000;
                    else if(scenario==TEARDOWN_LOCAL_EA) s->ea=addr(67);
                    else if(scenario==TEARDOWN_MCAST_EA) s->ea=(bdr_mac){{0x01,0x00,0x5e,0x00,0x00,0x01}};
                    else if(scenario==TEARDOWN_ZERO_EA) memset(&s->ea,0,6);
                    else if(scenario==TEARDOWN_TWO_ROWS){
                        m->msi[1]=*s; m->msi[1].ea=addr(29);
                    }
                    m->len=offsetof(bdr_info,msi)+m->no_of_mlo_scb*sizeof(bdr_row);
                    return 0;
                }
                s->ea=addr(28); s->peer_mld_addr=pmld; s->aid=42;
                s->scb_link_id=sstar; s->assoc_linkid_bmp=amap; s->active_link_map=amap;
                s->ttlm[0]=s->ttlm[1]=(scenario==T13_T14_TID_ISOLATION)?0:255;
                if(scenario==T01E_AID0) s->aid=0;
                else if(scenario==T01E_ACTIVE0) s->active_link_map=0;
                else if(scenario==T01E_ASSOC0_SID0){ s->assoc_linkid_bmp=0; s->active_link_map=0; s->scb_link_id=0; s->aid=0; }
                else if(scenario==T01B_ZERO_INIT || scenario==T02_CHSPEC_1B_1C || scenario==T12_RE_1OF3_DEGRADED){
                    memset(s,0,sizeof(*s)); s->ea=addr(28);
                } else if(scenario==T06_FOREIGN_M){ s->peer_mld_addr=addr(89); }
                else if(scenario==T06_MCAST_EA){ s->ea=(bdr_mac){{0x01,0x00,0x5e,0x00,0x00,0x01}}; }
                else if(scenario==T06_LOCAL_EA){ s->ea=addr(67); }
                else if(scenario==T06_PARENT_MLD_EA){ s->ea=pmld; }
                else if(scenario==T07_AID14_MISMATCH){ s->aid=43; }
                else if(scenario==T07_1B_AID_HIGHBITS){ memset(s,0,sizeof(*s)); s->ea=addr(28); s->aid=0xc22c; }
                else if(scenario==T07_1B_AID_OOB){ memset(s,0,sizeof(*s)); s->ea=addr(28); s->aid=2008; }
                else if(scenario==T08_WRONG_SID2){ s->scb_link_id=2; }
                else if(scenario==T08_ASSOC_SELF_BIT){ s->assoc_linkid_bmp=7; }
                else if(scenario==T08_ACTIVE_SELF_BIT){ s->active_link_map=7; }
                else if(scenario==T10_TWO_NONZERO_ROWS){ m->msi[1]=*s; m->msi[1].ea=addr(29); }
                else if(scenario==T10_CROSS_RADIO_EA_C2){ s->ea=addr(17); }
                else if(scenario==POC_B2_C2_BEFORE_MEMBER_FALLBACK){ s->ea=addr(18); }
                m->len=offsetof(bdr_info,msi)+m->no_of_mlo_scb*sizeof(bdr_row);
                return 0;
            }
            m->no_of_mlo_scb=1;
            bdr_row *s=&m->msi[0];
            s->ea=re_peer_mac(u); s->peer_mld_addr=pmld;
            s->aid=is_report_c_mac_scn()?0x022d:42;
            s->amt_idx=is_report_c_mac_scn()?26:0;
            s->scb_link_id=sstar; s->assoc_linkid_bmp=s->active_link_map=amap;
            s->ttlm[0]=s->ttlm[1]=255;
            m->len=offsetof(bdr_info,msi)+sizeof(bdr_row);
            return 0;
        }
        if(is_real_apsta()){
            if(scenario==PROBE_R5C_MEMBER_INACTIVE_EMPTY && u==1){
                m->ver=1;m->num_links=0;m->enab=1;m->mlo_active=0;
                m->self_mld_addr=addr(64);
                m->no_of_mlo_scb=0;
                m->len=offsetof(bdr_info,msi);
                return 0;
            }
            int rows = 1;
            if((u==2 && (scenario==TWO_LINK_MLO_RE || scenario==THREE_LINK_FAULT_RE ||
                         scenario==ZERO_BSSID_CLEAN || is_r5_scn())) ||
               (u==1 && scenario==PROBE_R5C_MEMBER_EMPTY_MSI))
                rows = 0;
            else if(u==2 && (scenario==ZERO_BSSID_DUP_ROW || scenario==ASSOC_EMPTY_DUP_ROW))
                rows = 2;
            m->ver=1;m->num_links=is_mli2_healthy_scn()?2:3;m->enab=m->mlo_active=1;
            m->self_mld_addr=addr(64);
            m->no_of_mlo_scb=rows;
            m->len=offsetof(bdr_info,msi)+m->no_of_mlo_scb*sizeof(bdr_row);
            if(u==2 && (scenario==ZERO_BSSID_TRUNC_INFO || scenario==ASSOC_EMPTY_TRUNC_INFO))
                m->len=offsetof(bdr_info,msi); /* truncated len < header + rows */
            for(int i=0;i<m->num_links;i++){
                m->mli[i].wlc_unit=i;m->mli[i].link_id=i;
                m->mli[i].mode=WL_MLO_LINK_MODE_STA;
                m->mli[i].link_addr=addr(65+i);
            }
            if(rows){
                bdr_row *s=&m->msi[0];
                if(scenario==TWO_LINK_BAD_EA_MSI_RE && u==2){
                    memset(&s->ea,0,6); /* malformed !bdr_valid(&r->ea) row hitting parent_mld */
                    s->peer_mld_addr=addr(16);
                } else if(scenario==TWO_LINK_ZERO_PEER_PARENT_EA_MSI_RE && u==2){
                    s->ea=addr(16); /* {ea=parent_mld, peer_mld=0} */
                    memset(&s->peer_mld_addr,0,6);
                } else if(scenario==TWO_LINK_ZERO_PEER_OTHER_EA_MSI_RE && u==2){
                    s->ea=addr(99); /* stray {ea=other, peer_mld=0} on unassociated STA */
                    memset(&s->peer_mld_addr,0,6);
                } else if(scenario==ZERO_BSSID_MCAST_PEER && u==2){
                    s->ea=addr(18);
                    bdr_mac mc={{0x01,0x00,0x5e,0x00,0x00,0x01}};
                    s->peer_mld_addr=mc; /* multicast peer_mld */
                } else if(scenario==ASSOC_EMPTY_MCAST_PEER && u==2){
                    s->ea=addr(18);
                    memset(&s->peer_mld_addr,0xff,6); /* broadcast peer_mld */
                } else if((scenario==ZERO_BSSID_STRAY_PEER || scenario==ASSOC_EMPTY_STRAY_PEER) && u==2){
                    s->ea=addr(18);
                    s->peer_mld_addr=addr(99); /* stray foreign unicast peer_mld */
                } else {
                    s->ea=addr(scenario==MSI_FALLBACK_LOCAL && u==1 ? 66 : 16+u);
                    s->peer_mld_addr=addr(16);
                }
                s->aid=42;s->scb_link_id=0;
                s->assoc_linkid_bmp=s->active_link_map=
                    (is_two_link_unassoc_scn() && scenario!=THREE_LINK_FAULT_RE)?3:7;
                s->ttlm[0]=s->ttlm[1]=255;
                if(rows==2){
                    m->msi[1]=*s;
                    if(scenario==ASSOC_EMPTY_DUP_ROW)
                        m->msi[1].ea=addr(88); /* conflicting duplicate EA */
                }
            }
            return 0;
        }
        m->ver=1;m->num_links=scenario==SPLIT?1:3;m->enab=m->mlo_active=1;
        m->self_mld_addr=addr(64);
        m->no_of_mlo_scb=(scenario==IDLE && u==2)?0:m->num_links+1;
        m->len=offsetof(bdr_info,msi)+m->no_of_mlo_scb*sizeof(bdr_row);
        for(int i=0;i<m->num_links;i++){
            int unit=scenario==SPLIT?u:i;
            int id=scenario==DUP_ID?1:(unit+2)%3;
            m->mli[i].wlc_unit=unit;m->mli[i].link_id=id;
            m->mli[i].mode=scenario==WRONG_MODE?WL_MLO_LINK_MODE_AP:WL_MLO_LINK_MODE_STA;
            m->mli[i].link_addr=addr(65+unit);
            if(!m->no_of_mlo_scb) continue;
            bdr_row *s=&m->msi[i];
            s->ea=addr(16+unit);s->peer_mld_addr=addr(32);
            s->aid=42;s->scb_link_id=id;
            s->assoc_linkid_bmp=scenario==IDLE?5:7;s->active_link_map=(scenario==ACTIVE_SUBSET||scenario==IDLE)?5:7;
            s->ttlm[0]=s->ttlm[1]=255;
        }
        if(m->no_of_mlo_scb){
            m->msi[m->num_links].ea=addr(99);
            m->msi[m->num_links].peer_mld_addr=addr(100);
        }
        return 0;
    }
    if(cmd==WL_MLO_CMD_SCB_STATS){
        bdr_scb *s=out;
        assert(size==12 && len==1536);
        unsigned x=((unsigned char *)req)[9];
        if(is_real_apsta()){
            if(scenario==STA_UNSUP){ errno=EOPNOTSUPP; return -EOPNOTSUPP; }
            int prim_u = is_t04_scn() ? 1 : 0;
            unsigned prim_x = is_report_c_mac_scn() ? 0x18 : is_t04_scn() ? 17 : 16;
            if(u!=prim_u){ errno=EOPNOTSUPP; return -EOPNOTSUPP; }
            if(x!=prim_x){ errno=EFAULT; return -EFAULT; }
            s->ver=2;s->len=sizeof(*s);
            memset(&s->mld_addr,0,6);
            s->active_link_bmp=0;
            s->tx_pkts[0]=777;
            return 0;
        }
        assert(x==32 || x==16u+u || (u==1 && (x==16 || x==18)));
        s->ver=2;s->len=sizeof(*s);
        s->mld_addr=scenario==FOREIGN_SCB && u==1 ? addr(99) : addr(32);
        s->active_link_bmp=7;
        return 0;
    }
    if(is_real_apsta()){
        int prim_u = is_t04_scn() ? 1 : 0;
        assert(cmd==WL_MLO_CMD_TID_MAP && u==prim_u && !maps++);
        wl_mlo_t2l_map_iov_t *v=out;
        v->version=1;
        if(scenario==TID_DEFAULT){
            v->control=WL_MLO_TID_MAP_DEF_MASK;
            v->length=WL_MLO_TID_MAP_SIZE(v);
            return 0;
        }
        v->control=0x0018;v->length=WL_MLO_TID_MAP_SIZE(v);
        wl_mlo_t2l_map_t *t=(void *)((char *)out+WL_MLO_LINK_TID_MAP_OFFSET(v));
        for(int i=0;i<3;i++){ t[i].link_id=i;t[i].tid_map[0]=t[i].tid_map[1]=255; }
        return 0;
    }
    assert(cmd==WL_MLO_CMD_TID_MAP && u==1 && !maps++);
    static const unsigned char q[44]={1,0,38,0,1,0,14,0,0,8,0,0,2,3,4,5,6,32};
    assert(size==44 && !memcmp(req,q,44));
    wl_mlo_t2l_map_iov_t *v=out;
    v->version=1;v->control=0x81c;v->length=WL_MLO_TID_MAP_SIZE(v);
    bdr_mac mld=addr(32);
    memcpy((char *)out+WL_MLO_TID_MAP_PEER_OFFSET(v),&mld,6);
    wl_mlo_t2l_map_t *t=(void *)((char *)out+WL_MLO_LINK_TID_MAP_OFFSET(v));
    for(int i=0;i<3;i++){ t[i].link_id=i;t[i].tid_map[0]=t[i].tid_map[1]=255; }
    return 0;
}
static void queue(void)
{
    if(scenario==MISSING || scenario==BHD_DISABLED){ unlink("queue");return; }
    FILE *f=fopen("queue","w");
    assert(f);
    if(scenario==UPLINK_WIRED || scenario==UPLINK_ONBOARDING || scenario==UPLINK_REAL_FAIL){
        fprintf(f,"uptime_ms=%ld ports=0\n",(seconds-1)*1000);
        if(scenario==UPLINK_WIRED) fputs("uplink dev=eth1 reason=wired detail=fdb\n",f);
        else if(scenario==UPLINK_ONBOARDING) fputs("uplink dev=none reason=onboarding detail=cfg_group_or_setup\n",f);
        else fputs("uplink dev=wl0 reason=mlo detail=msi_conflict\n",f);
        assert(!fclose(f) && !chmod("queue",0600));
        return;
    }
    if(is_report_c_mac_scn()){
        fprintf(f,"uptime_ms=%ld ports=1\n",(seconds-1)*1000);
        fputs("up dev=wl0 links=2 group=u02aabbcc9518-02aabbcc9518-3 state=regulating "
            "coverage_pct=85 reason=hold dt_ms=2000 q_bytes=123 tx_bytes=144 rtt_us=2000 "
            "active_mask=3 cov30=84 cov_n=8 share_pct=25 filled=0 direct=0 token=SECRET\n",f);
        assert(!fclose(f) && !chmod("queue",0600));
        return;
    }
    fprintf(f,"uptime_ms=%ld ports=%d\n",(seconds-(scenario==STALE?10:1))*1000,
        scenario==SEPARATE?4:2);
    fputs("node mac=SECRET\ndown dev=wds1.2 links=2 group=SECRET\n",f);
    for(int i=0;i<(scenario==SEPARATE?3:1);i++){
        int dev_u = is_t04_scn() ? 1 : i;
        int nlinks = (scenario==SINGLE || scenario==T12_RE_1OF3_DEGRADED || is_r5_scn()) ? 1 :
                     (is_two_link_unassoc_scn() || is_t04_scn()) ? 2 : 3;
        int gmask = (scenario==SINGLE || scenario==T12_RE_1OF3_DEGRADED || is_r5_scn()) ? 1 :
                    is_t04_scn() ? 6 : is_two_link_unassoc_scn() ? 3 : 7;
        int amask = (scenario==SINGLE || scenario==T12_RE_1OF3_DEGRADED || is_r5_scn()) ? 1 :
                    is_t04_scn() ? 6 : is_two_link_unassoc_scn() ? 3 :
                    scenario==WRONG_MASK ? 8 : scenario==ACTIVE_SUBSET ? 5 : 7;
        const char *b0 = scenario==OLD_QUEUE ? "98" : is_t04_scn() ? "11" : "10";
        const char *gmld = scenario==SINGLE ? "000000000000" :
                           scenario==DIFFERENT ? "020304050699" :
                           is_t04_scn() ? "020304050611" :
                           is_real_apsta() ? "020304050610" : "020304050620";
        fprintf(f,"up dev=wl%d links=%d group=u0203040506%s-%s-%d state=regulating "
            "coverage_pct=85 reason=hold dt_ms=2000 q_bytes=123 tx_bytes=144 rtt_us=2000 "
            "active_mask=%d cov30=84 cov_n=8 share_pct=25 filled=0 direct=0 token=SECRET\n",
            dev_u,nlinks,b0,gmld,gmask,amask);
    }
    assert(!fclose(f) && !chmod("queue",0600));
}
static char report[49152];
static void sample(enum test which_test,int round,int partial,const char *must)
{
    scenario=which_test;queries=sta_gets=maps=0;
    memset(bssid_count,0,sizeof(bssid_count));
    memset(re_drvinfo_hits,0,sizeof(re_drvinfo_hits));
    memset(re_flag_fopen_hits,0,sizeof(re_flag_fopen_hits));
    memset(re_ioctl_hits,0,sizeof(re_ioctl_hits));
    write_sysnet_flag("wl0",(which_test==RADIO0_PRIMARY_OFF || which_test==P6B_BSS0_PRIMARY_OFF)?"0x1002\n":"0x1003\n");
    write_sysnet_flag("wl1","0x1003\n");
    write_sysnet_flag("wl2",(which_test==RADIO2_OFF_DOWN || which_test==P6B_BSS2_OFF_DOWN_LISTED || re_iface_is_down(2))?"0x1002\n":"0x1003\n");
    seconds+=3;queue();
    FILE *out=fmemopen(report,sizeof(report),"w");
    assert(out);
    int result=diag_re_snapshot(out,round);
    assert(!fclose(out));
    if(result!=partial || !strstr(report,must))
        fprintf(stderr,"scenario %d expected %d and '%s'\n%s\n",scenario,partial,must,report);
    assert(result==partial && strstr(report,must));
    assert(!strstr(report,"SECRET") && !strstr(report,"02:03:04:05:06:63"));
    assert(!strstr(report,"02:03:04:05:06:64") && !strstr(report,"02:03:04:05:06:5B"));
    if(getenv("BT10_RE_EXAMPLE") && scenario==NORMAL && round==2) puts(report);
}
int main(void)
{
    sample(NORMAL,1,0,"RE_PATH connected_units=0x7 verified_STA_units=0x7 forwarding_units=0x1");
    assert(sta_gets==3 && maps==1 && strstr(report,"RE_LINK unit=0 id=2") &&
        strstr(report,"rssi_dbm=-47") && strstr(report,"authorized=0") && strstr(report,"coverage_pct=85"));
    sample(NORMAL,2,0,"DELTA path=parent unit=0 dt_ms=3000 tx_bytes=375000 rx_bytes=750000");
    assert(strstr(report,"tx_mbps=1.000000 rx_mbps=2.000000") && strstr(report,"retry_pct=20.000"));
    sample(RESTART,3,0,"DELTA path=parent unit=0 baseline=new_or_reset");
    sample(NORMAL,1,0,"DELTA path=parent unit=1 baseline=new_or_reset");
    sample(CHANGED_AID,2,0,"DELTA path=parent unit=0 baseline=new_or_reset");
    sample(UNSTABLE,3,1,"BSSID_changed_or_unverified");
    assert(!strstr(report,"retry_pct="));
    sample(SPLIT,1,0,"RE_LINK unit=2 id=1");
    sample(SINGLE,1,0,"associated-single");
    assert(sta_gets==1 && !maps && !strstr(report,"TID_GET"));
    sample(IDLE,1,0,"status=not_associated");
    sample(SEPARATE,1,0,"selected_units=0x7");
    sample(ACTIVE_SUBSET,1,0,"active_mask=5");
    sample(CAP,1,1,"not_a_node");assert(!queries);
    sample(OLD_QUEUE,1,1,"rejected_up=1");
    sample(DIFFERENT,1,1,"rejected_up=1");assert(!strstr(report,"coverage_pct"));
    sample(WRONG_MASK,1,1,"rejected_up=1");
    sample(MISSING,1,1,"missing_or_invalid_snapshot");
    sample(STALE,1,1,"fresh=0");
    sample(INVALID_BSSID,1,1,"status=unknown");
    sample(STA_WRONG,1,1,"EA-mismatch");
    sample(WRONG_MLD,1,1,"no_unambiguous_parent_MLD");assert(!maps);
    sample(NO_STATS,1,1,"unavailable=identity_or_counters");
    sample(NO_AMAS,1,1,"identity=unverified");
    sample(NO_MAP,1,1,"identity=unverified");
    sample(DUP_ID,1,1,"identity=unverified");
    sample(BAD_STA_LEN,1,1,"status=short-peer");
    sample(NO_BRIDGE,1,1,"forwarding=0");
    sample(UNKNOWN_MODE,1,1,"unavailable=interface_or_mode");
    sample(NO_LIST,1,1,"sta_phy_ifnames=0");
    sample(WRONG_MODE,1,1,"identity=unverified");
    sample(WRONG_INSTANCE,1,1,"unavailable=interface_or_mode");
    sample(PARTIAL_INFO,1,1,"unavailable");
    sample(REAL_APSTA,1,0,"RE_END partial=0");
    assert(strstr(report,"RE_PORT unit=0 band=6 dev=wl0 instance=0 instance_rc=0 ap=0 mode_rc=0 bss_ap=0 radio_ap=1 apsta=1 wet=0") &&
        strstr(report,"station_identity=consistent") && strstr(report,"mld_echo=absent") &&
        strstr(report,"SCB_LINK slot=0 tx=777") && strstr(report,"expected=aux-unsupported") &&
        strstr(report,"expected=aux-ea-on-primary") && strstr(report,"peer_echo=absent") &&
        strstr(report,"scope=bss") && strstr(report,"selected_units=0x1") &&
        strstr(report,"MAP_AAP_PHY slot0=11:2:800/-") &&
        strstr(report,"BS_DATA u=0 EA=02:03:04:05:06:10 throughput=4567890 acked=300") &&
        strstr(report,"RE_MSI unit=0 EA_rows=1 duplicate_in_table=0 other_id=0 primary_id_hits=1 peer_not_parent_MLD=0 aid14_mismatch=0 same_group_and_id_other_EA=0 sibling_primary_id_rows=2") &&
        strstr(report,"RE_MSI unit=1 EA_rows=1 duplicate_in_table=0 other_id=1 primary_id_hits=1 peer_not_parent_MLD=0 aid14_mismatch=0 same_group_and_id_other_EA=0 sibling_primary_id_rows=0"));
    sample(STA_UNSUP,1,0,"expected=sta-unsupported");
    sample(TID_DEFAULT,1,0,"TID_DEFAULT all_tids=0xff scope=bss");
    sample(MSI_FALLBACK,1,0,"PARENT unit=1 source=MSI_fallback BSSID=02:03:04:05:06:11");
    assert(strstr(report,"RE_PATH connected_units=0x7 verified_STA_units=0x7") && strstr(report,"RE_END partial=0"));
    sample(MSI_FALLBACK_LOCAL,1,1,"RE_LINK unit=1 unavailable=BSSID_is_local");
    assert(strstr(report,"RE_PATH connected_units=0x5 verified_STA_units=0x5") &&
           strstr(report,"station_identity=unverified") &&
           strstr(report,"RE_BHD omitted=unverified_parent") &&
           !strstr(report,"BS_DATA u=1") &&
           strstr(report,"RE_END partial=1"));
    sample(AP_FALLBACK,1,0,"RE_END partial=0");
    sample(FOREIGN_SCB,1,1,"omitted=unverified-peer");
    sample(TWO_LINK_MLO_RE,1,0,"PARENT unit=2 status=not-in-mlo");
    assert(strstr(report,"RE_PATH connected_units=0x3 verified_STA_units=0x3") && strstr(report,"RE_END partial=0"));
    sample(THREE_LINK_FAULT_RE,1,1,"RE_END partial=1");
    sample(TWO_LINK_BAD_EA_MSI_RE,1,1,"RE_END partial=1");
    assert(sta_gets==2 && !strstr(report,"status=not-in-mlo"));
    sample(TWO_LINK_ZERO_PEER_PARENT_EA_MSI_RE,1,1,"RE_END partial=1");
    assert(sta_gets==2 && !strstr(report,"status=not-in-mlo"));
    sample(TWO_LINK_ZERO_PEER_OTHER_EA_MSI_RE,1,1,"RE_END partial=1");
    assert(sta_gets==2 && !strstr(report,"status=not-in-mlo"));
    /* [R3-C-P2-1] + T16: ZERO_BSSID & ASSOC_EMPTY paths preserve RE_END partial=1 and 0 sta_info calls on structural rejects */
    sample(ZERO_BSSID_CLEAN,1,0,"RE_END partial=0");
    assert(strstr(report,"PARENT unit=2 bssid_rc=0 status=not_associated") &&
           strstr(report,"selected_units=0x1"));
    for(enum test sc=ZERO_BSSID_MCAST_PEER; sc<=ASSOC_EMPTY_STA_FAIL; sc++){
        sample(sc,1,1,"RE_END partial=1");
        assert(strstr(report,"status=not_associated") &&
               strstr(report,"selected_units=0x1") &&
               !strstr(report,"rejected_up=1"));
        if(sc!=ZERO_BSSID_STA_FAIL && sc!=ASSOC_EMPTY_STA_FAIL)
            assert(sta_gets==2);
    }
    sample(UPLINK_WIRED,1,0,"RE_BHD fresh=1 uplink dev=eth1 reason=wired detail=fdb");
    sample(UPLINK_ONBOARDING,1,0,"RE_BHD fresh=1 uplink dev=none reason=onboarding detail=cfg_group_or_setup");
    sample(UPLINK_REAL_FAIL,1,1,"RE_BHD fresh=1 uplink dev=wl0 reason=mlo detail=msi_conflict");
    sample(BHD_DISABLED,1,0,"RE_BHD skipped=disabled");
    /* [DEFECT-R3-02] Radio disabled / IFF_UP=0 / drvinfo-fail 0-ioctl pregate */
    sample(RADIO2_OFF_DOWN,1,0,"PARENT unit=2 dev=wl2 skipped=radio_disabled");
    assert(re_flag_fopen_hits[2]==0 && re_drvinfo_hits[2]==0 && re_ioctl_hits[2]==0 &&
           strstr(report,"RE_END partial=0") && strstr(report,"connected_units=0x3"));
    sample(RADIO2_OFF_UP_ADV,1,0,"PARENT unit=2 dev=wl2 skipped=radio_disabled");
    assert(re_flag_fopen_hits[2]==0 && re_drvinfo_hits[2]==0 && re_ioctl_hits[2]==0 &&
           strstr(report,"RE_END partial=0") && strstr(report,"connected_units=0x3"));
    sample(IFACE2_DOWN_LISTED,1,1,"PARENT unit=2 dev=wl2 skipped=iface_down");
    assert(re_drvinfo_hits[2]==0 && re_ioctl_hits[2]==0 && strstr(report,"RE_END partial=1"));
    sample(IFACE2_DOWN_UNLISTED,1,0,"PARENT unit=2 dev=wl2 skipped=iface_down");
    assert(re_drvinfo_hits[2]==0 && re_ioctl_hits[2]==0 && strstr(report,"RE_END partial=0"));
    sample(IFACE2_DRVINFO_FAIL,1,1,"PARENT unit=2 dev=wl2 skipped=iface_down");
    assert(re_drvinfo_hits[2]==1 && re_ioctl_hits[2]==0 && strstr(report,"RE_END partial=1"));
    sample(RADIO0_PRIMARY_OFF,1,1,"PARENT unit=0 dev=wl0 skipped=radio_disabled");
    assert(re_flag_fopen_hits[0]==0 && re_drvinfo_hits[0]==0 && re_ioctl_hits[0]==0 &&
           strstr(report,"RE_END partial=1"));

    /* asus-2026.14 Stage 2 RE 18-group adversarial suite (T01..T16): */
    /* T01, T01E, T01B positive mirrors */
    sample(T01_STANDBY_1A,1,0,"RE_END partial=0");
    assert(strstr(report,"RE_STANDBY unit=2 state=benign_unassoc reason=prealloc_mld_scb") &&
           strstr(report,"RE_MSI unit=0 EA_rows=1 duplicate_in_table=0 other_id=0 primary_id_hits=1 peer_not_parent_MLD=0 aid14_mismatch=0 same_group_and_id_other_EA=0 sibling_primary_id_rows=1") &&
           strstr(report,"INFO u=2 dev=wl2 band=2.4 rc=0") &&
           strstr(report,"TABLE u=2 primary_self=same") &&
           strstr(report,"RE_BHD selected_units=0x1"));
    sample(T01_STANDBY_ENOENT,1,0,"RE_END partial=0");
    sample(T01_STANDBY_V8_UNASSOC,1,0,"RE_END partial=0");
    sample(T01E_AID0,1,0,"RE_END partial=0");
    sample(T01E_ACTIVE0,1,0,"RE_END partial=0");
    sample(T01E_ASSOC0_SID0,1,0,"RE_END partial=0");
    sample(T01B_ZERO_INIT,1,0,"RE_END partial=0");
    assert(strstr(report,"RE_STANDBY unit=2 state=benign_unassoc reason=zero_init_scb"));

    /* T02: Report B mirror (1F-chspec + 1A/1B/1C + 1F-inactive-empty) */
    sample(T02_CHSPEC_1A_1C,1,0,"RE_END partial=0");
    assert(strstr(report,"RE_STANDBY unit=2 state=benign_unassoc reason=prealloc_mld_scb") &&
           strstr(report,"same_group_and_id_other_EA=0 sibling_primary_id_rows=1"));
    sample(T02_CHSPEC_1B_1C,1,0,"RE_END partial=0");
    assert(strstr(report,"RE_STANDBY unit=2 state=benign_unassoc reason=zero_init_scb"));
    sample(T02_INACTIVE_EMPTY,1,0,"RE_END partial=0");
    assert(strstr(report,"RE_STANDBY unit=2 state=inactive_empty reason=mlo_inactive_empty") &&
           strstr(report,"INFO u=2 dev=wl2 band=2.4 rc=0 errno=0 ") &&
           strstr(report,"links=0 rows=0"));

    /* T04: Non-unit=0 primary (wl1+wl2 connected, wl0 standby, s*=1 and s*=2) */
    sample(T04_NON_U0_S1,1,0,"RE_END partial=0");
    assert(strstr(report,"RE_STANDBY unit=0 state=benign_unassoc reason=prealloc_mld_scb") &&
           strstr(report,"RE_MSI unit=1 EA_rows=1 duplicate_in_table=0 other_id=0 primary_id_hits=1 peer_not_parent_MLD=0 aid14_mismatch=0 same_group_and_id_other_EA=0 sibling_primary_id_rows=1") &&
           strstr(report,"RE_BHD selected_units=0x2"));
    sample(T04_NON_U0_S2,1,0,"RE_END partial=0");
    assert(strstr(report,"RE_STANDBY unit=0 state=benign_unassoc reason=prealloc_mld_scb") &&
           strstr(report,"RE_MSI unit=2 EA_rows=1 duplicate_in_table=0 other_id=0 primary_id_hits=1 peer_not_parent_MLD=0 aid14_mismatch=0 same_group_and_id_other_EA=0 sibling_primary_id_rows=1") &&
           strstr(report,"RE_BHD selected_units=0x2"));

    /* T06..T10: Fail-Closed standby rejections (0 sta_info calls for structural rejects!) */
    for(enum test sc=T06_SELF_MLD_TAMPER; sc<=T10_CROSS_RADIO_EA_C2; sc++){
        sample(sc,1,1,"RE_END partial=1");
        assert(strstr(report,"RE_STANDBY unit=2 state=conflict"));
        if(sc==T06_PARENT_MLD_EA)
            assert(strstr(report,"RE_STANDBY unit=2 state=conflict reason=parent_mld_ea_collision"));
        if(sc < T09_STA_ASSOC_SET || sc > T09_STA_GENERIC_NEG1)
            assert(sta_gets==2);
        else
            assert(strstr(report,"RE_STANDBY unit=2 state=conflict reason=sta_info_active_or_failed"));
    }

    /* asus-2026.15 Stage 2 + R1-BE: Report C golden snapshot (positive 6+1) & teardown_inactive
     * red-team negatives (19 new + 2 rebaselined T07_1B_AID_HIGHBITS / T07_1B_AID_OOB above). */
    for(int r=1;r<=3;r++){
        sample(REPORT_C_GOLDEN_RE,r,0,"RE_END partial=0");
        assert(sta_gets==3 &&
               strstr(report,"RE_STANDBY unit=2 state=benign_unassoc reason=teardown_inactive") &&
               strstr(report,"RE_MSI unit=0 EA_rows=1 duplicate_in_table=0 other_id=0 primary_id_hits=1 peer_not_parent_MLD=0 aid14_mismatch=0 same_group_and_id_other_EA=0 sibling_primary_id_rows=1") &&
               strstr(report,"RE_MSI unit=1 EA_rows=1 duplicate_in_table=0 other_id=1 primary_id_hits=1 peer_not_parent_MLD=0 aid14_mismatch=0 same_group_and_id_other_EA=0 sibling_primary_id_rows=0") &&
               strstr(report," MSI table=2 row=0 id=0 EA=02:AA:BB:CC:95:18 peer=00:00:00:00:00:00 peer_class=zero aid=0x022c amt=27 mode=0 assoc=0x00 active=0x00 eml=0x0 tid_map=0x00 tid_ul=0x00 tid_dl=0x00") &&
               strstr(report," STANDBY table=2 row=0 status=not_in_mlo\n") &&
               strstr(report," MSI table=2 target_rows=1 hits_u0_u1_u2=0/0/0\n") &&
               !strstr(report,"MATCH target=u0 table=2") &&
               strstr(report,"RE_BHD age_ms=") &&
               strstr(report," total_ports=1 direction=up\n") &&
               strstr(report,"RE_BHD selected_units=0x1 rejected_up=0\n") &&
               strstr(report,"TID id=2 tid_ul=0xff tid_dl=0xff MSI_rows=0 differing_masks=0 scope=bss"));
    }
    /* Cross-round state reset proof: immediately after REPORT_C_GOLDEN_RE round 3
     * (not_in_mlo[2]==1), round 4 true conflict on u=2 must zero-leak not_in_mlo[2]
     * and enter conflict + MATCH + RE_END partial=1. */
    sample(TEARDOWN_STA_SHORT_PEER,4,1,"RE_END partial=1");
    assert(sta_gets==3 &&
           strstr(report,"RE_STANDBY unit=2 state=conflict reason=sta_info_active_or_failed") &&
           !strstr(report,"STANDBY table=2") &&
           strstr(report,"MATCH target=u0 table=2"));
    sample(REPORT_C_GOLDEN_EFAULT,1,0,"RE_END partial=0");
    assert(sta_gets==3 &&
           strstr(report,"RE_STANDBY unit=2 state=benign_unassoc reason=teardown_inactive") &&
           strstr(report," STANDBY table=2 row=0 status=not_in_mlo\n") &&
           strstr(report," MSI table=2 target_rows=1 hits_u0_u1_u2=0/0/0\n") &&
           !strstr(report,"MATCH target=u0 table=2"));
    sample(REPORT_C_GOLDEN_ENOENT,1,0,"RE_END partial=0");
    assert(sta_gets==3 &&
           strstr(report,"RE_STANDBY unit=2 state=benign_unassoc reason=teardown_inactive") &&
           strstr(report," STANDBY table=2 row=0 status=not_in_mlo\n") &&
           strstr(report," MSI table=2 target_rows=1 hits_u0_u1_u2=0/0/0\n") &&
           !strstr(report,"MATCH target=u0 table=2"));
    sample(REPORT_C_MEMBER1_EA,1,0,"RE_END partial=0");
    assert(sta_gets==3 &&
           strstr(report,"RE_STANDBY unit=2 state=benign_unassoc reason=teardown_inactive") &&
           strstr(report," MSI table=2 row=0 id=0 EA=02:AA:BB:CC:95:14 peer=00:00:00:00:00:00 peer_class=zero aid=0x022c amt=27 ") &&
           strstr(report," STANDBY table=2 row=0 status=not_in_mlo\n") &&
           strstr(report," MSI table=2 target_rows=1 hits_u0_u1_u2=0/0/0\n") &&
           !strstr(report,"MATCH target=u1 table=2"));
    sample(REPORT_C_PREV_2G_EA,1,0,"RE_END partial=0");
    assert(sta_gets==3 &&
           strstr(report,"RE_STANDBY unit=2 state=benign_unassoc reason=teardown_inactive") &&
           strstr(report," MSI table=2 target_rows=0 hits_u0_u1_u2=0/0/0\n"));
    sample(REPORT_C_MAX_AID_2007,1,0,"RE_END partial=0");
    assert(sta_gets==3 &&
           strstr(report,"RE_STANDBY unit=2 state=benign_unassoc reason=teardown_inactive") &&
           strstr(report,"aid=0x07d7 amt=27 ") &&
           strstr(report," STANDBY table=2 row=0 status=not_in_mlo\n") &&
           strstr(report," MSI table=2 target_rows=1 hits_u0_u1_u2=0/0/0\n"));
    sample(REPORT_C_NON_U0_S1_TEARDOWN,1,0,"RE_END partial=0");
    assert(sta_gets==3 &&
           strstr(report,"RE_STANDBY unit=0 state=benign_unassoc reason=teardown_inactive") &&
           strstr(report,"RE_MSI unit=1 EA_rows=1 duplicate_in_table=0 other_id=0 primary_id_hits=1 peer_not_parent_MLD=0 aid14_mismatch=0 same_group_and_id_other_EA=0 sibling_primary_id_rows=1") &&
           strstr(report," STANDBY table=0 row=0 status=not_in_mlo\n") &&
           strstr(report," MSI table=0 target_rows=1 hits_u0_u1_u2=0/0/0\n") &&
           !strstr(report,"MATCH target=u1 table=0") &&
           strstr(report,"RE_BHD selected_units=0x2"));
    for(enum test sc=TEARDOWN_TTLM_NONZERO; sc<=TEARDOWN_STA_HALF_PEER; sc++){
        sample(sc,1,1,"RE_END partial=1");
        assert(strstr(report,"RE_STANDBY unit=2 state=conflict"));
        assert(!strstr(report,"STANDBY table=2"));
        if(sc < TEARDOWN_STA_ASSOC){
            assert(sta_gets==2);
            if(sc==TEARDOWN_LOCAL_EA || sc==TEARDOWN_MCAST_EA || sc==TEARDOWN_ZERO_EA)
                assert(strstr(report,"reason=invalid_or_local_ea"));
            else if(sc==TEARDOWN_TWO_ROWS)
                assert(strstr(report,"reason=multiple_msi_rows"));
            else
                assert(strstr(report,"reason=parent_mld_ea_collision"));
        } else {
            assert(sta_gets==3 &&
                   strstr(report,"RE_STANDBY unit=2 state=conflict reason=sta_info_active_or_failed"));
        }
    }

    /* T12: RE 1-of-3 single-link degradation with both wl1 & wl2 standby */
    sample(T12_RE_1OF3_DEGRADED,1,0,"RE_END partial=0");
    assert(strstr(report,"RE_STANDBY unit=1 state=benign_unassoc reason=prealloc_mld_scb") &&
           strstr(report,"RE_STANDBY unit=2 state=benign_unassoc reason=zero_init_scb") &&
           strstr(report,"RE_PATH connected_units=0x1 verified_STA_units=0x1"));

    /* T13/T14: INFO u=2 / TABLE u=2 visible AND bdr_tid() TID MSI_rows/differing_masks unpolluted */
    sample(T13_T14_TID_ISOLATION,1,0,"RE_END partial=0");
    assert(strstr(report,"INFO u=2 dev=wl2 band=2.4 rc=0 errno=0 ") &&
           strstr(report,"TABLE u=2 primary_self=same") &&
           strstr(report,"TID id=0 tid_ul=0xff tid_dl=0xff MSI_rows=1 differing_masks=0 scope=bss") &&
           strstr(report,"TID id=1 tid_ul=0xff tid_dl=0xff MSI_rows=1 differing_masks=0 scope=bss") &&
           strstr(report,"TID id=2 tid_ul=0xff tid_dl=0xff MSI_rows=0 differing_masks=0 scope=bss") &&
           strstr(report,"TID_CHECK link_ids=0x7 invalid_ids=0 conflicting_masks=0"));

    /* T15: dre_evidence C1/C2/C3/C4/C5 conflict injections -> same_group_and_id_other_EA >= 1 */
    sample(T15_EVIDENCE_C1,1,0,"RE_MSI unit=0 ");
    assert(strstr(report,"RE_MSI unit=0 EA_rows=1 duplicate_in_table=0 other_id=0 primary_id_hits=1 peer_not_parent_MLD=0 aid14_mismatch=0 same_group_and_id_other_EA=1 sibling_primary_id_rows=2"));
    sample(T15_EVIDENCE_C2,1,0,"RE_MSI unit=0 ");
    assert(strstr(report,"RE_MSI unit=0 EA_rows=1 duplicate_in_table=0 other_id=0 primary_id_hits=1 peer_not_parent_MLD=0 aid14_mismatch=0 same_group_and_id_other_EA=1 sibling_primary_id_rows=1"));
    sample(T15_EVIDENCE_C3,1,0,"RE_MSI unit=1 ");
    assert(strstr(report,"RE_MSI unit=1 EA_rows=1 duplicate_in_table=0 other_id=1 primary_id_hits=1 peer_not_parent_MLD=0 aid14_mismatch=0 same_group_and_id_other_EA=1 sibling_primary_id_rows=0"));
    sample(T15_EVIDENCE_C4,1,1,"RE_MSI unit=0 ");
    assert(strstr(report,"RE_MSI unit=0 EA_rows=1 duplicate_in_table=0 other_id=0 primary_id_hits=1 peer_not_parent_MLD=0 aid14_mismatch=0 same_group_and_id_other_EA=1 sibling_primary_id_rows=1"));
    sample(T15_EVIDENCE_C5_AID,1,0,"RE_MSI unit=0 ");
    assert(strstr(report,"RE_MSI unit=0 EA_rows=1 duplicate_in_table=0 other_id=0 primary_id_hits=1 peer_not_parent_MLD=0 aid14_mismatch=0 same_group_and_id_other_EA=1 sibling_primary_id_rows=1"));
    sample(T15_EVIDENCE_C5_ASSOC,1,0,"RE_MSI unit=0 ");
    assert(strstr(report,"RE_MSI unit=0 EA_rows=1 duplicate_in_table=0 other_id=0 primary_id_hits=1 peer_not_parent_MLD=0 aid14_mismatch=0 same_group_and_id_other_EA=1 sibling_primary_id_rows=1"));

    /* Stage R1-BE regressions: PoC B1a/B1b, PoC B2 two-phase order-independent fallback,
     * and P6b wl2_bss_enabled=0 0-ioctl pre-gate (DOWN/UP-adv, listed/unlisted, primary). */
    sample(POC_B1A_DIRTY_1C,1,1,"RE_STANDBY unit=2 state=conflict reason=invalid_or_local_ea");
    assert(sta_gets==2 && strstr(report,"RE_END partial=1"));
    sample(POC_B1B_INACTIVE_ZERO_ROW,1,1,"RE_STANDBY unit=2 state=conflict reason=mlo_inactive_with_rows");
    assert(sta_gets==2 && strstr(report,"RE_END partial=1"));
    sample(POC_B1B_INACTIVE_LINKS_NONZERO,1,1,"RE_STANDBY unit=2 state=conflict reason=mlo_inactive_with_rows");
    assert(sta_gets==2 && strstr(report,"RE_END partial=1"));
    sample(POC_B2_C2_BEFORE_MEMBER_FALLBACK,1,1,"RE_STANDBY unit=0 state=conflict reason=member_ea_collision");
    assert(sta_gets==2 && strstr(report,"PARENT unit=2 source=MSI_fallback BSSID=02:03:04:05:06:12") &&
           strstr(report,"RE_END partial=1"));
    sample(POC_B2_CLEAN_MEMBER_FALLBACK,1,0,"RE_END partial=0");
    assert(strstr(report,"PARENT unit=2 source=MSI_fallback BSSID=02:03:04:05:06:12") &&
           strstr(report,"RE_STANDBY unit=0 state=benign_unassoc reason=prealloc_mld_scb"));
    sample(P6B_BSS2_OFF_DOWN_LISTED,1,0,"PARENT unit=2 dev=wl2 skipped=bss_disabled");
    assert(re_flag_fopen_hits[2]==0 && re_drvinfo_hits[2]==0 && re_ioctl_hits[2]==0 &&
           strstr(report,"RE_END partial=0") && strstr(report,"connected_units=0x3"));
    sample(P6B_BSS2_OFF_UP_ADV_LISTED,1,0,"PARENT unit=2 dev=wl2 skipped=bss_disabled");
    assert(re_flag_fopen_hits[2]==0 && re_drvinfo_hits[2]==0 && re_ioctl_hits[2]==0 &&
           strstr(report,"RE_END partial=0") && strstr(report,"connected_units=0x3"));
    sample(P6B_BSS2_OFF_UNLISTED,1,0,"PARENT unit=2 dev=wl2 skipped=bss_disabled");
    assert(re_flag_fopen_hits[2]==0 && re_drvinfo_hits[2]==0 && re_ioctl_hits[2]==0 &&
           strstr(report,"RE_END partial=0") && strstr(report,"connected_units=0x3"));
    sample(P6B_BSS0_PRIMARY_OFF,1,1,"PARENT unit=0 dev=wl0 skipped=bss_disabled");
    assert(re_flag_fopen_hits[0]==0 && re_drvinfo_hits[0]==0 && re_ioctl_hits[0]==0 &&
           strstr(report,"RE_END partial=1"));

    /* Stage R2-BE regressions: PROBE R5a/R5b/R5c (assoc_mask declared member disabled
     * or empty MSI must fail closed with partial=1) + healthy 2-of-3 RE disabling
     * non-member wl2 (both 3-link MLI above and 2-link MLI below -> partial=0, 0 ioctl). */
    sample(PROBE_R5A_BSS1_OFF,1,1,"PARENT unit=1 dev=wl1 skipped=bss_disabled");
    assert(re_flag_fopen_hits[1]==0 && re_drvinfo_hits[1]==0 && re_ioctl_hits[1]==0 &&
           strstr(report,"station_identity=unverified") && strstr(report,"RE_END partial=1"));
    sample(PROBE_R5B_RADIO1_OFF,1,1,"PARENT unit=1 dev=wl1 skipped=radio_disabled");
    assert(re_flag_fopen_hits[1]==0 && re_drvinfo_hits[1]==0 && re_ioctl_hits[1]==0 &&
           strstr(report,"station_identity=unverified") && strstr(report,"RE_END partial=1"));
    sample(PROBE_R5C_MEMBER_EMPTY_MSI,1,1,"RE_STANDBY unit=1 state=conflict reason=member_empty_msi");
    assert(strstr(report,"station_identity=unverified") && strstr(report,"RE_END partial=1"));
    sample(PROBE_R5C_MEMBER_INACTIVE_EMPTY,1,1,"RE_STANDBY unit=1 state=conflict reason=member_empty_msi");
    assert(strstr(report,"station_identity=unverified") && strstr(report,"RE_END partial=1"));
    sample(HEALTHY_2OF3_MLI2_RADIO2_OFF,1,0,"PARENT unit=2 dev=wl2 skipped=radio_disabled");
    assert(re_flag_fopen_hits[2]==0 && re_drvinfo_hits[2]==0 && re_ioctl_hits[2]==0 &&
           strstr(report,"RE_END partial=0") && strstr(report,"connected_units=0x3"));
    sample(HEALTHY_2OF3_MLI2_BSS2_OFF,1,0,"PARENT unit=2 dev=wl2 skipped=bss_disabled");
    assert(re_flag_fopen_hits[2]==0 && re_drvinfo_hits[2]==0 && re_ioctl_hits[2]==0 &&
           strstr(report,"RE_END partial=0") && strstr(report,"connected_units=0x3"));

    puts("PASS RE: primary and per-STA queues, 2-link MLO partial=0, 18-group + R1-BE/R2-BE (B1a/B1b/B2/P6b/R5a/R5b/R5c/2-link-MLI) standby/evidence/TID-isolation/non-u0/T15/T16, radio/bss/iface pregate 0-ioctl, uplink wired/onboarding exemption, bhd disabled, strict fault detection");
    return 0;
}
