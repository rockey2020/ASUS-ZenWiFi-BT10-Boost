"""Replay the BT10 post-wlconf hook without NVRAM writes or a radio."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

router = Path(__file__).resolve().parents[1] / 'asuswrt/release/src/router'
lan = (router / 'rc/lan.c').read_text(encoding='latin1')
start = lan.index('static void bt10_vif_apsd(')
body = lan[start:lan.index('\n}\n', start)+3]
assert lan.count('&& wlconf(ifname, unit, subunit) == 0) {\n#ifdef BT10\n'
                 '\t\t\t\t\tbt10_vif_apsd(ifname, unit, subunit);') == 2
assert 'nvram_set' not in body and 'nvram_unset' not in body and 'nvram_commit' not in body
code = r'''
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#define RTCONFIG_MSSID_PRELINK 1
#define get_prelink_unit() 1
static int unit,bss,enabled,no_wmm,fail,reads,sets,warnings,race;
static char *override_value,*radio="on",*wme="auto",*mode="ap",*ifnames="wl0 wl1 wl2";
static char *front="",*back="",*active="1",*vif_wme="auto",*radio_name="wl0";
static char *nvram_get(const char *key){
    if(!strcmp(key,"lan_ifnames")) return "wl0 wl1 wl2 wl0.1 wl1.1";
    if(!strcmp(key,"wl_ifnames")) return ifnames;
    if(!strcmp(key,"wl0_ifname")) return radio_name;
    if(!strcmp(key,"wl1_ifname")) return "wl1";
    if(!strcmp(key,"wl0_vifs")) return "wl0.1 wl0.3";
    if(!strcmp(key,"wl1_vifs")) return "wl1.1 wl1.2";
    if(!strcmp(key,"apg_br0_fh_wlifnames")) return front;
    if(!strcmp(key,"apg_br0_bh_wlifnames")) return back;
    if(!strcmp(key,"plk_cap_subunit")) return "2";
    if(!strcmp(key,"wl0_wme_apsd") || !strcmp(key,"wl1_wme_apsd")) return radio;
    if(!strcmp(key,"wl0_wme") || !strcmp(key,"wl1_wme")) return wme;
    if(strstr(key,"_mode")) return mode;
    if(strstr(key,"_bss_enabled")) return active;
    if(strstr(key,"_wme_apsd")) return override_value;
    if(strstr(key,"_wme_bss_disable")) return "0";
    if(strstr(key,"_wme")) return vif_wme;
    return NULL;
}
#define nvram_safe_get(k) (nvram_get(k) ?: "")
#define nvram_get_int(k) atoi(nvram_safe_get(k))
#define nvram_match(k,v) (!strcmp(nvram_safe_get(k),v))
#define logmessage(...) (++warnings)
static int find_in_list(const char *haystack,const char *needle){
    const char *p=strstr(haystack,needle);
    return p && (p==haystack || p[-1]==' ') && (!p[strlen(needle)] || p[strlen(needle)]==' ');
}
#define WLC_GET_INSTANCE 14
static int wl_ioctl(char *dev,int cmd,void *p,int len){
    assert(cmd==WLC_GET_INSTANCE && len==sizeof(int));
    *(int *)p=dev[2]-'0';
    return 0;
}
static int wl_bssiovar_get(char *dev,char *key,int index,void *p,int len){
    assert(index==bss && len==sizeof(int) && !strcmp(dev,unit?"wl1":"wl0"));
    assert(!strcmp(key,"wme_bss_disable") || !strcmp(key,"wme_apsd"));
    reads++;
    *(int *)p=!strcmp(key,"wme_bss_disable")?no_wmm:enabled;
    if(race) override_value="off";
    return fail==1?-1:0;
}
static int wl_bssiovar_setint(char *dev,char *key,int index,int value){
    assert(!strcmp(dev,unit?"wl1":"wl0") && index==bss && !strcmp(key,"wme_apsd"));
    assert(value==1 && !override_value);
    sets++;
    if(fail==2) return -1;
    if(fail!=3) enabled=value;
    return 0;
}
/* hook */
int main(void){
    bss=1;
    bt10_vif_apsd("wl0",0,-1);
    assert(sets==1 && reads==3 && enabled && !warnings);
    bt10_vif_apsd("wl0.1",0,1);
    assert(sets==1);
    enabled=0;
    bt10_vif_apsd("wl0.1",0,1);
    assert(sets==2 && enabled);
    enabled=0;sets=0;
    override_value="off";bt10_vif_apsd("wl0",0,-1);
    override_value="on";bt10_vif_apsd("wl0",0,-1);
    override_value="";bt10_vif_apsd("wl0",0,-1);
    override_value=NULL;
    radio="off";bt10_vif_apsd("wl0",0,-1);radio="on";
    wme="off";bt10_vif_apsd("wl0",0,-1);wme="on";
    vif_wme="off";bt10_vif_apsd("wl0",0,-1);vif_wme="auto";
    mode="wet";bt10_vif_apsd("wl0",0,-1);mode="ap";
    active="0";bt10_vif_apsd("wl0",0,-1);active="1";
    back="wl0.1";bt10_vif_apsd("wl0",0,-1);back="";
    radio_name="wl1";bt10_vif_apsd("wl0",0,-1);bt10_vif_apsd("wl0.1",0,1);radio_name="wl0";
    bt10_vif_apsd("wl0.3",0,3);
    bt10_vif_apsd("wl0.10",0,1);
    bt10_vif_apsd("wl0",0,0);
    bt10_vif_apsd("wl2",2,-1);
    front="wl1.2";bt10_vif_apsd("wl1.2",1,2);
    bt10_vif_apsd("wl0.1",0,1);front="";
    no_wmm=1;bt10_vif_apsd("wl0",0,-1);no_wmm=0;
    fail=1;bt10_vif_apsd("wl0",0,-1);fail=0;
    race=1;bt10_vif_apsd("wl0",0,-1);race=0;
    assert(!sets && !enabled && !warnings && override_value);
    override_value=NULL;
    front="wl0.3";bss=3;
    bt10_vif_apsd("wl0.3",0,3);
    assert(sets==1 && enabled);
    unit=1;bss=1;enabled=0;front="";
    fail=2;bt10_vif_apsd("wl1",1,-1);
    fail=3;bt10_vif_apsd("wl1",1,-1);
    assert(sets==3 && !enabled && warnings==2);
    fail=0;bt10_vif_apsd("wl1",1,-1);
    assert(sets==4 && enabled);
    puts("PASS BT10 boot/restart APSD, physical and per-VIF overrides, WMM, roles, live readback and failure paths");
    return 0;
}
'''.replace('/* hook */',body)
with tempfile.TemporaryDirectory() as tmp:
    src = Path(tmp)/'apsd.c'
    src.write_text(code)
    cc = shlex.split(os.getenv('CC','cc'))
    runner = shlex.split(os.getenv('PROBE_RUN',''))
    subprocess.run([*cc,'-std=gnu99','-Wall','-Wextra','-Werror','-O2',str(src),'-o','test'],cwd=tmp,check=True)
    subprocess.run([*runner,'./test'],cwd=tmp,check=True)
