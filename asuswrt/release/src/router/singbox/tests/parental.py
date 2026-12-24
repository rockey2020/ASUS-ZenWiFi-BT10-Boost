"""Isolated PC scheduling cases for rc_network.py (SB_TEST_PARENTAL=1)."""
from pathlib import Path
import os
import subprocess as sp

RC = Path(__file__).resolve().parents[2] / 'rc'


def build(root):
    """Use the ASUS pause, block-all and weekly rule writers with fixture devices."""
    pc = (RC / 'pc.c').read_text()
    fw = (RC / 'firewall.c').read_text()
    clamp = next(line.strip() for line in fw.splitlines() if 'fprintf(fp, "-I " PC_FORWARD_CHAIN' in line)
    assert fw.count('fputs(PC_FORWARD_INIT, fp);') == fw.count('fputs(PC_FORWARD_INIT, fp_ipv6);') == 2
    assert fw.count('"-I " PC_FORWARD_CHAIN') == 4
    assert fw.count('PC_FILTER_IPV6') == 24 and fw.count('IC_FILTER_IPV6') == 4
    code = r'''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <net/if.h>
#include <time.h>
#define BT10
#define RTCONFIG_AMAS
#define RTCONFIG_CAPTIVE_PORTAL
#define RTCONFIG_PC_REWARD
#define RTCONFIG_PC_SCHED_V3
#define RTCONFIG_SCHED_V2
#define _dprintf(...) ((void)0)
#define SCHED_DBG(...) ((void)0)
#define DAYS_PARAM " --kerneltz --weekdays "
typedef enum { SCHED_V2_TYPE_WEEK, SCHED_V2_TYPE_WEEK_ONLINE } sched_v2_type;
#include "pc.h"
#include "ic.h"
#define match_daytime(x) 1
#define clean_invalid_config(x) ((void)0)
#define illegal_ipv4_address(a) 0
#define check_chilli_ip(name) (getenv("CAPTIVE") != NULL)
#define get_ip_from_chilli(mac,ip,len) snprintf(ip,len,"192.168.123.2")
#define amas_lib_device_ip_query(mac,name,ip) (getenv("AMAS") && strcpy(ip,"192.168.123.2"))
char *target_chains[]={"PControls"};
char *datestr[]={"Sun","Mon","Tue","Wed","Thu","Fri","Sat"};
#define isValidMacAddress(mac) (strlen(mac)==17)
#define nvram_get_int(key) (!strcmp(getenv("PC_MODE"),"all"))
pc_s *match_enabled_pc_list(pc_s *pc, pc_s **out, int enabled) {
    return *out = pc->enabled == enabled ? pc : NULL;
}
void free_pc_list(pc_s **out) { *out=NULL; }
'''
    for start, end in (('char *get_pc_date_str(', '\n#if 1'),
                       ('void config_daytime_string(', '\n#else\n// Parental Control:'),
                       ('void config_pause_block_string(', '\nint count_pc_rules('),
                       ('void config_block_all_string(', '\n#ifdef RTCONFIG_MULTILAN_CFG')):
        index = pc.index(start)
        code += pc[index:pc.index(end, index)]
    ic = (RC / 'ic.c').read_text()
    reward = (RC / 'pc_reward.c').read_text()
    code += ic[ic.index('void config_ic_rule_string('):ic.index('int count_ic_rules(')]
    code += reward[reward.index('void config_pc_reward_string('):reward.index('void config_pc_reward_redirect(')]
    code += r'''
int main(int argc, char **argv) {
    FILE *fp = stdout;
    char *mode=getenv("PC_MODE");
    pc_event_s event={.day_of_week=127,.end_hour=24,
        .type=!strcmp(mode,"online") ? SCHED_V2_TYPE_WEEK_ONLINE : SCHED_V2_TYPE_WEEK};
    pc_s dev={.enabled=!strcmp(mode,"pause") ? 2 : 1,.events=&event};
    if (argc!=2 || strlen(argv[1])!=17) return 1;
    int v6=getenv("INET6")!=NULL;
    int flags=v6 ? PC_FILTER_IPV6 : 0;
    strcpy(dev.mac,argv[1]);
    puts(":IControls - [0:0]\n:PControls - [0:0]");
    fputs(PC_FORWARD_INIT,fp);
    config_block_all_string(fp,"br0");
    if (!strcmp(mode,"off") || !strcmp(mode,"all")) return 0;
    if (getenv("IC_MAC")) {
        ic_event_s block={.type=IC_TYPE_TIME,.access=IC_ACCESS_BLOCKED,
                          .start_year=2000,.start_mon=1,.start_day=1};
        ic_s ic={.enabled=1,.events=&block};
        strcpy(ic.mac,dev.mac);
        config_ic_rule_string(&ic,fp,"br0","ACCEPT","DROP",1 | (v6 ? IC_FILTER_IPV6 : 0));
    }
    if (!strcmp(mode,"reward")) {
        pc_event_s until={.end_year=2037,.end_mon=1,.end_day=1};
        pc_s reward=dev;
        reward.events=&until;
        config_pc_reward_string_flags(&reward,fp,"br0",flags);
    }
    pc_s other={.enabled=1,.events=&event}, *head=&dev;
    if (!strcmp(mode,"empty-first") || !strcmp(mode,"empty-last")) {
        /* The ASUS parser omits disabled periods, including both periods
         * of a new device's W03E21000700<W04122000800 default. */
        strcpy(other.mac,"02:00:00:00:00:33");
        event.type=SCHED_V2_TYPE_WEEK_ONLINE;
        dev.events=NULL;
        if (!strcmp(mode,"empty-first")) dev.next=&other;
        else { head=&other; other.next=&dev; }
    }
    config_pause_block_string(head,fp,"br0","ACCEPT","DROP",flags);
    config_daytime_string(head,fp,"br0","ACCEPT","DROP",flags);
''' + clamp + r'''
}
'''
    path = root / 'pc-rules'
    sp.run(['cc', '-I', RC, '-x', 'c', '-', '-o', path], input=code, text=True, check=True)
    return path


def check_policy(root, rc, check, lan, guest, mac, save, devices, paths, drop, forwarded,
                 lan_ip, public, public6):
    generator = build(root)

    def install(mode, device=mac, lookup=None):
        os.environ['PC_MODE'] = mode
        for tool, family in (('iptables', '4'), ('ip6tables', '6')):
            env = os.environ.copy()
            if lookup:
                env[lookup] = '1'
            if family == '6':
                env['INET6'] = '1'
            stock = sp.check_output([generator, device], env=env, text=True)
            if lookup:
                assert (' -s 192.168.123.2 ' in stock) == (family == '4'), stock
                assert (' --mac-source ' + device in stock) == (family == '6'), stock
            rules = rc('full' + family).replace('-A FORWARD -j ACCEPT', stock + '-A FORWARD -j ACCEPT')
            sp.run([tool + '-restore'], input=rules + '\n', text=True, check=True)

    def blocked():
        check(lan, lan_ip, 7890, 'blocked')
        drop()

    # A disabled policy must not depend on any parent chain. When active,
    # use the actual early boot policy for IPv4 with no IPv6 chain at all.
    save('both')
    rc('start', NO_IPV6='1')
    assert rc('pid') and not rc('check', NO_IPV6='1')
    check(lan, lan_ip, 7890, 'mixed')
    check(lan, public, 443, 'transparent')
    rc('stop')
    os.environ['PC_MODE'] = 'pause'
    boot = ':PControls - [0:0]\n-A PControls -j DROP\n'
    assert (RC / 'firewall.c').read_text().count(boot.replace('\n', r'\n')) == 2
    sp.run(['iptables-restore'], input='*filter\n' + boot + 'COMMIT\n', text=True, check=True)
    rc('start', NO_IPV6='1')
    assert rc('pid') and not rc('check', NO_IPV6='1')
    assert 'PControls' not in sp.check_output(['ip6tables-save'], text=True)
    check(lan, lan_ip, 7890, 'blocked')
    check(lan, public, 443, 'blocked')
    save('both', False)
    rc('stop')
    print('PASS boot with no policy, early ASUS policy and IPv6 disabled', flush=True)

    for mode in ('off', 'empty-first', 'empty-last'):
        install(mode)
        forwarded('direct', 'udp-direct')
    install('pause', lookup='AMAS')
    drop()
    save('both')
    rc('start')
    pid = rc('pid')
    assert pid and not rc('check')
    blocked()
    for mode in ('empty-first', 'empty-last'):
        install(mode)
        assert rc('pid') == pid and not rc('check')
        paths(True)
    print('PASS online schedule isolated from unscheduled device in both orders, direct and proxied', flush=True)
    install('pause', lookup='AMAS')
    blocked()
    for addr in (public, public6):
        check(guest, addr, 443, 'direct')
    check(guest, lan_ip, 7890, 'blocked')
    install('pause', '02:00:00:00:00:33')
    paths(True)
    install('all')
    blocked()
    install('online')
    paths(True)
    # Internet Control precedes the scheduled allow. Verify both local
    # proxy paths, then remove the rule without restarting the process.
    os.environ['IC_MAC'] = mac
    install('online', lookup='AMAS')
    rc('firewall')
    assert rc('pid') == pid and not rc('check')
    blocked()
    os.environ.pop('IC_MAC')
    install('online')
    rc('firewall')
    paths(True)
    install('offline', lookup='CAPTIVE')
    blocked()
    rc('firewall')
    assert rc('pid') == pid and not rc('check')
    blocked()
    # An active reward returns from PControls without overriding a mixed MAC exclusion.
    install('reward', lookup='AMAS')
    paths(True)
    devices([mac])
    paths(False)
    for tool in ('iptables', 'ip6tables'):
        counters = sp.check_output([tool + '-save', '-c'], text=True)
        assert any(' -A BT10_PC_FWD ' in row and '-j TCPMSS' in row and not row.startswith('[0:')
                   for row in counters.splitlines()), counters
    install('pause')
    blocked()
    devices([])
    blocked()
    rc('firewall', FAIL_RESTORE='1')
    assert not rc('pid') and rc('check') == 'restart_singbox'
    rc('start')
    assert rc('pid') and not rc('check')
    for tool in ('iptables', 'ip6tables'):
        sp.run([tool, '-F', 'BT10_SB_IN'], check=True)
        assert rc('check') == 'restart_singbox'
        rc('start')
        assert rc('pid') and not rc('check')
    blocked()
    install('off')
    paths(True)
    rc('stop')
    save('both', False)
    rc('stop')
    forwarded('direct', 'udp-direct')
    install('pause')
    drop()
    install('off')
    os.environ.pop('PC_MODE')
    print('PASS AiMesh and captive IPv4 lookups with IPv6 MAC fallback', flush=True)
    print('PASS ASUS pause/all, Internet Control, online/offline, reward, MAC exclusion, guest isolation, '
          'atomic reload, watchdog and FORWARD-only PMTU clamp over IPv4/IPv6', flush=True)
