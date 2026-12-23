#!/usr/bin/env python3
"""Run the actual controller, config renderer and a native sing-box in an isolated netns.

Usage: python3 rc_network.py /path/to/sing-box
Requires Linux user namespaces, iproute2, iptables-legacy, cc, json-c and Python 3.
SB_TEST_IPSET=1 runs only the separate DB-IP acceleration scenario. It requires
ipset, xt_set, hash:net, zlib and installed geo/feeds trees (all inside the VM).
"""
from contextlib import ExitStack
from ipaddress import ip_address
import json
import os
from pathlib import Path
import select
import shlex
import signal
import socket
import socketserver
import subprocess as sp
import sys
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent
LAN = '192.168.123.1'
WAN = '192.168.52.1'
FAST = os.environ.get('SB_TEST_IPSET') == '1'
PUBLIC = '223.5.5.5' if FAST else '93.184.216.34'
PUBLIC6 = '2400:3200::1' if FAST else '2606:4700:4700::1111'
LAN6 = '2a01:db8:123::1'
MARK = 'BT10_SB_'
run = lambda *cmd, **kw: sp.run(cmd, check=True, **kw)


def build(work, binary):
    code = (SOURCE.parent / 'rc/bt10_singbox.c').read_text().replace('#include "rc.h"', '#include "rc_fixture.h"')
    code += r'''
int main(int argc, char **argv) {
    if (argc != 2) return 2;
    if (!strcmp(argv[1],"start")) start_bt10_singbox();
    else if (!strcmp(argv[1],"latency")) bt10_singbox_latency_changed();
    else if (!strcmp(argv[1],"stop")) stop_bt10_singbox();
    else if (!strcmp(argv[1],"guard")) return bt10_singbox_guard() != 0;
    else if (!strncmp(argv[1],"full",4)) {
        puts("*filter\n:FORWARD ACCEPT [0:0]\n-A FORWARD -j ACCEPT");
        bt10_singbox_filter(stdout,argv[1][4]=='6');
        puts("COMMIT");
    }
    else if (!strcmp(argv[1],"check")) check_bt10_singbox();
    else if (!strcmp(argv[1],"server_start")) start_bt10_server();
    else if (!strcmp(argv[1],"server_stop")) stop_bt10_server();
    else if (!strcmp(argv[1],"server_pid")) {
        struct srv_instance s;
        if (srv_read(&s) && srv_ready(&s)) printf("%d\n",s.live.pid);
    }
    else if (!strcmp(argv[1],"api")) {
        int notify;
        char *response = sb_request(getenv("BODY"),nvram_safe_get("lan_ipaddr"),0,80,443,&notify);
        if (!response) return 1;
        printf("%d\n%s\n",notify,response);
        free(response);
    }
    else if (!strcmp(argv[1],"pid")) {
        struct sb_instance s;
        if (sb_read(&s) && sb_ready(&s)) printf("%d\n",s.pid);
    }
    else bt10_singbox_reapply(argv[1]);
}
'''
    flags = os.environ.get('JSON_C_FLAGS')
    if not flags:
        flags = sp.check_output(['pkg-config', '--cflags', '--libs', 'json-c'], text=True)
    run('cc', '-Wall', '-Werror', '-Wno-sign-compare', '-I', HERE, '-I', SOURCE.parent / 'rc',
        f'-DSB_ROOT="{work}"', f'-DSB_BINARY="{binary}"', '-x', 'c', '-', '-x', 'none', SOURCE / 'config.c',
        *shlex.split(flags), "-lssl", "-lcrypto", *(["-DSB_FAST_TEST", "-lz"] if FAST else []), '-o', work / 'controller', input=code, text=True)


def peer(stack, name, subnet):
    proc = stack.enter_context(sp.Popen(['unshare', '-n', 'sleep', '120']))
    stack.callback(proc.terminate)
    for _ in range(100):
        if os.stat(f'/proc/{proc.pid}/ns/net').st_ino != os.stat('/proc/self/ns/net').st_ino:
            break
        time.sleep(.01)
    else:
        raise RuntimeError('could not create peer netns')
    ns = ['nsenter', '-t', str(proc.pid), '-n']
    run('ip', 'link', 'add', name, 'type', 'veth', 'peer', 'name', 'client', 'netns', str(proc.pid))
    for prefix, nic, host in [([], name, 1), (ns, 'client', 2)]:
        run(*prefix, 'ip', 'link', 'set', nic, 'up')
        run(*prefix, 'ip', 'addr', 'add', f'192.168.{subnet}.{host}/24', 'dev', nic)
        run(*prefix, 'ip', '-6', 'addr', 'add', f'2a01:db8:{subnet}::{host}/64', 'dev', nic, 'nodad')
    run(*ns, 'ip', '-6', 'route', 'add', 'default', 'via', f'2a01:db8:{subnet}::1')
    run(*ns, 'ip', 'route', 'add', 'default', 'via', f'192.168.{subnet}.1')
    return ns


class Relay(socketserver.StreamRequestHandler):
    """Small isolated SOCKS5 echo server. Inspect original addresses and ports."""
    def handle(self):
        assert self.rfile.read(3) == b'\x05\x01\x00'
        self.wfile.write(b'\x05\x00')
        version, cmd, reserved, typ = self.rfile.read(4)
        target = self.rfile.read(4 if typ == 1 else 16)
        port = int.from_bytes(self.rfile.read(2), 'big')
        reply = b'\x05\x00\x00\x01\x7f\x00\x00\x01'
        if cmd == 1:
            self.server.seen.append(('tcp', str(ip_address(target)), port))
            self.wfile.write(reply + b'\x00\x00')
            self.wfile.write(b'echo:' + self.rfile.readline())
        else:
            assert cmd == 3
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as srv:
                srv.bind(('127.0.0.1',0))
                srv.settimeout(8)
                self.wfile.write(reply + srv.getsockname()[1].to_bytes(2,'big'))
                data, peer = srv.recvfrom(2048)
                end = 8 if data[3] == 1 else 20
                self.server.seen.append(('udp', str(ip_address(data[4:end])), int.from_bytes(data[end:end+2],'big')))
                srv.sendto(data[:end+2] + b'echo:' + data[end+2:], peer)


def direct_echo():
    """Run on the isolated WAN peer. Responses distinguish ordinary forwarding from the relay."""
    sockets = []
    for family, host in ((socket.AF_INET, PUBLIC), (socket.AF_INET6, PUBLIC6)):
        for typ in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
            sock = socket.socket(family, typ)
            sock.bind((host, 443))
            if typ == socket.SOCK_STREAM:
                sock.listen()
            sockets.append(sock)
    print('ready', flush=True)
    while True:
        for sock in select.select(sockets, [], [])[0]:
            if sock.type == socket.SOCK_STREAM:
                with sock.accept()[0] as client:
                    client.sendall(b'direct:' + client.recv(2048))
            else:
                data, peer = sock.recvfrom(2048)
                sock.sendto(b'direct:' + data, peer)


def probe(host, port, mode):
    if mode.startswith('udp'):
        with socket.socket(socket.AF_INET6 if ':' in host else socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(.4 if mode == 'udp-blocked' else 4)
            sock.sendto(b'forwarded', (host,int(port)))
            try:
                data, peer = sock.recvfrom(2048)
            except OSError:
                assert mode == 'udp-blocked', (host, port, mode)
                return
            expected = b'direct:' if mode == 'udp-direct' else b'echo:'
            assert mode != 'udp-blocked' and data == expected + b'forwarded' and peer[:2] == (host,int(port))
        return
    try:
        sock = socket.create_connection((host, int(port)), timeout=.4)
    except OSError:
        assert mode == 'blocked', (host, port, mode)
        return
    with sock:
        sock.settimeout(3)
        assert mode != 'blocked', (host, port)
        if mode == 'mixed':
            sock.sendall(b'\x05\x01\x00')
            assert sock.recv(2) == b'\x05\x00'
        elif mode in ('transparent', 'direct'):
            sock.sendall(b'forwarded\n')
            expected = b'direct:' if mode == 'direct' else b'echo:'
            assert sock.recv(100) == expected + b'forwarded\n'
        else:
            assert mode == 'open'


def main(work, original):
    assert os.stat('/proc/self/ns/net').st_ino != int(original)
    root = Path(work)
    profile = root / 'jffs/bt10-singbox/profile.json'
    profile.parent.mkdir(parents=True, mode=0o700)
    (root / 'var/run').mkdir(parents=True)
    cmd = root / 'controller'
    def rc(action, **env):
        return run(cmd, action, env=dict(os.environ, **env), stdout=sp.PIPE, text=True).stdout.strip()
    def check(ns, host, port, mode):
        if not hasattr(os, 'setns'):
            run(*ns, sys.executable, '-B', __file__, 'probe', host, str(port), mode)
            return
        with open('/proc/self/ns/net', 'rb', buffering=0) as original, open(f'/proc/{ns[2]}/ns/net', 'rb', buffering=0) as peer_ns:
            os.setns(peer_ns.fileno())
            try:
                probe(host, port, mode)
            finally:
                os.setns(original.fileno())
    def save(mode, enabled=True):
        tmp = profile.with_suffix('.next')
        tmp.write_text(json.dumps({'enabled': enabled, 'mode': mode, 'port': 7890,
           'outbound': {'type': 'socks', 'server': '127.0.0.1', 'server_port': relay.server_address[1]}}))
        tmp.chmod(0o600)
        tmp.replace(profile)
    def view(v6=False):
        return sp.check_output(['ip6tables-save' if v6 else 'iptables-save'], text=True)
    def routes(family):
        return sp.check_output(['ip',family,'rule','show'], text=True)
    failed = root / 'var/run/bt10-singbox/failed'
    server_dir = failed.parent / 'server'
    def server_api(expected=0, **body):
        event, result = rc('api', **({'BODY': json.dumps(body)} if body else {})).split('\n', 1)
        result = json.loads(result)
        assert int(event) == expected and result['ok'], (event, result.get('error'))
        return result
    def guarded(v6):
        rules = view(v6)
        chain = MARK+'FW'
        assert rules.count('-j ' + chain) == 1
        for proto in ('tcp', 'udp'):
            assert any(f'-A {chain} {nic}-p {proto} -j DROP' in rules for nic in ('','-i br0 '))
    def clean(protected=False):
        for v6 in (False,True):
            if protected:
                guarded(v6)
            rules = view(v6)
            assert MARK not in (rules.replace(MARK+'FW','') if protected else rules), rules
        assert not rc('pid')
        for family in ('-4','-6'):
            assert 'lookup 17890' not in routes(family)
            assert 'table 17890' not in sp.check_output(['ip',family,'route','show','table','all'], text=True)
        assert not (root/'var/run/bt10-singbox/config.json').exists()
    with ExitStack() as stack:
        run('ip', 'link', 'set', 'lo', 'up')
        relay = stack.enter_context(socketserver.ThreadingTCPServer(('127.0.0.1',0), Relay))
        relay.daemon_threads = True
        relay.seen = []
        threading.Thread(target=relay.serve_forever,daemon=True).start()
        stack.callback(relay.shutdown)
        lan = peer(stack, 'br0', 123)
        guest = peer(stack, 'br52', 51)
        wan = peer(stack, 'wan0', 52)
        stack.callback(rc, 'stop')
        stack.callback(rc, 'server_stop')
        if not FAST:
            rc('start')
            clean()
            save('both')
            rc('start', REPEATER='1')
            rc('start', IFACE='wan0')
            clean()
            rc('start', LAN='bad-address')
            clean(True)
            rc('start', FAIL_RESTORE='1')
            clean(True)
            with socket.socket() as occupied:
                occupied.bind((LAN,17890))
                occupied.listen()
                rc('start')
                clean(True)
                assert failed.exists()
            rc('start')
            assert not failed.exists()
            pid = rc('pid')
            assert pid, 'sing-box did not start'
            for family in ('-4','-6'):
                assert routes(family).count('lookup 17890') == 1
            assert not rc('check')
            rc('start')
            assert rc('pid') == pid
            for value in ('0', '1'):
                assert rc('check', BT10_LATENCY=value) == 'restart_singbox'
                rc('start', BT10_LATENCY=value)
                current = rc('pid')
                assert current and current != pid and not rc('check', BT10_LATENCY=value)
                rc('start', BT10_LATENCY=value)
                assert rc('pid') == current
                pid = current
            assert not rc('check')  # Missing key equals explicit enable.
            print('PASS latency toggles reload the client once and retain dual-stack guards')
            check(lan, LAN, 7890, 'mixed')
            for host in (PUBLIC, PUBLIC6):
                check(lan, host, 443, 'transparent')
                check(lan, host, 443, 'udp')
                for port in (53,853):
                    check(lan, host, port, 'udp-blocked')
            assert relay.seen == [(proto,host,443) for host in (PUBLIC,PUBLIC6) for proto in ('tcp','udp')], relay.seen
            print('PASS IPv4 + IPv6 TPROXY, TCP and UDP through local SOCKS5 relay', flush=True)
            for host in (LAN, LAN6, PUBLIC, PUBLIC6):
                for port in (53,853):
                    check(lan,host,port,'blocked')
            check(lan, '192.168.52.2',443,'blocked')
            check(lan, '2a01:db8:52::2',443,'blocked')
            for ns in (guest,wan):
                check(ns, PUBLIC,443,'blocked')
                check(ns, PUBLIC6,443,'blocked')
                check(ns, LAN,7890,'blocked')
            for ns in (lan,guest,wan):
                check(ns, LAN,17890,'blocked')
                check(ns, LAN6,17890,'blocked')
            assert len(relay.seen) == 4
            assert rc('check', REPEATER='1') == 'stop_singbox'
            assert rc('check', LAN='192.168.123.3') == 'stop_singbox'
            print('PASS disabled, AP, LAN change, port collision, WAN/guest isolation, TCP transparent, DNS exceptions')
            for table, path in [('filter','/tmp/filter_rules'),('mangle','firewall')]:
                run('iptables-restore', input=f'*{table}\nCOMMIT\n', text=True)
                rc(path)
                rc(path)
            rules = view()
            assert rules.count('-j BT10_SB_IN') == rules.count('-j BT10_SB_TP') == 1, rules
            check(lan, PUBLIC,443,'transparent')
            assert len(relay.seen) == 5
            run('ip','-4','rule','del','pref','60')
            rc('routes')
            rc('routes')
            assert routes('-4').count('lookup 17890') == 1
            for command in [
                ('ip','-4','rule','del','pref','60'),
                ('ip','-6','rule','del','pref','60'),
                ('ip','-4','route','del','local','default','dev','lo','table','17890'),
                ('ip6tables','-t','mangle','-F','BT10_SB_TP'),
                ('iptables','-t','mangle','-F','BT10_SB_TP'),
                ('ip6tables','-t','mangle','-F'),
                ('iptables','-t','mangle','-F'),
            ]:
                run(*command)
                assert rc('check') == 'restart_singbox', command
                rc('start')
                assert not rc('check') and rc('pid'), command
                for family in ('-4','-6'):
                    assert routes(family).count('lookup 17890') == 1
            check(lan, PUBLIC6,443,'transparent')
            check(lan, PUBLIC,443,'transparent')
            print('PASS policy recovery after WAN route rebuilds, missing IPv4/IPv6 rules, route and QoS flush')
            pid = rc('pid')
            os.kill(int(pid), signal.SIGKILL)
            time.sleep(.2)
            assert rc('check') == 'restart_singbox'
            rc('start')
            assert rc('pid') != pid and rc('pid')
            save('mixed')
            assert rc('check') == 'restart_singbox'
            rc('start')
            assert MARK+'TP' not in view()
            check(lan, LAN,7890,'mixed')
            check(lan, PUBLIC,443,'blocked')
            save('transparent')
            rc('start')
            check(lan, LAN,7890,'blocked')
            check(lan, PUBLIC,443,'transparent')
            save('both', False)
            assert rc('check') == 'stop_singbox'
            rc('stop')
            clean()
            assert not rc('check') and not failed.exists()
            print('PASS firewall reload, duplicate suppression, crash recovery, mode updates, disable and cleanup')

        # Put the test addresses behind WAN. A blocked or simply dropped request
        # cannot be mistaken for a successful direct connection.
        for family, public, router, width, knob in [
            ('-4', PUBLIC, '192.168.52.2', 32, 'ipv4/ip_forward'),
            ('-6', PUBLIC6, '2a01:db8:52::2', 128, 'ipv6/conf/all/forwarding')
        ]:
            (Path('/proc/sys/net') / knob).write_text('1\n')
            run(*wan, 'ip', family, 'addr', 'add', f'{public}/{width}', 'dev', 'client',
                *(['nodad'] if family == '-6' else []))
            run('ip', family, 'route', 'add', public, 'via', router, 'dev', 'wan0')
        echo = stack.enter_context(sp.Popen([*wan, sys.executable, '-B', __file__, 'direct'],
                                           stdout=sp.PIPE, text=True))
        stack.callback(echo.terminate)
        assert echo.stdout.readline().strip() == 'ready'
        mac = json.loads(sp.check_output([*lan, 'ip', '-j', 'link', 'show', 'client']))[0]['address']
        def devices(exceptions, **options):
            policy = dict(enabled=False, fallback=-1, rules=[], bypass=exceptions)
            policy.update(options)
            server_api(1, action='routing', routing=policy, revision=server_api()['revision'])
            assert rc('check') == 'restart_singbox'
            rc('start')
            assert rc('pid') and not rc('check')
        def paths(enabled):
            check(lan, LAN, 7890, 'mixed' if enabled else 'blocked')
            for host in (PUBLIC, PUBLIC6):
                check(lan, host, 443, 'transparent' if enabled else 'direct')
                check(lan, host, 443, 'udp' if enabled else 'udp-direct')
        def forwarded(tcp,udp):
            for host in (PUBLIC, PUBLIC6):
                check(lan, host, 443, tcp)
                check(lan, host, 443, udp)

        def drop():
            forwarded('blocked','udp-blocked')

        if FAST:
            direct=[dict(country='CN',target=0)]
            forwarded('direct','udp-direct')
            save('both')
            rc('start')
            paths(True)
            devices([],enabled=True,rules=direct)
            for v6,ip in ((False,PUBLIC),(True,PUBLIC6)):
                name = 'BT10_CN6' if v6 else 'BT10_CN4'
                run('ipset','test',name,ip)
                assert view(v6).count('--match-set ' + name + ' dst') == 2, view(v6)
            forwarded('direct','udp-direct')
            for save_cmd in ('iptables-save','ip6tables-save'):
                rows=sp.check_output([save_cmd,'-c'],text=True).splitlines()
                counters=[int(row.split(':',1)[0][1:]) for row in rows if '--match-set BT10_CN' in row]
                assert len(counters)==2 and min(counters)>0, rows
            def cn_hooks(expected):
                for v6, name in ((False, 'BT10_CN4'), (True, 'BT10_CN6')):
                    guarded(v6)
                    hooks = [row.split()[1] for row in view(v6).splitlines()
                             if '--match-set ' + name + ' dst' in row]
                    assert sorted(hooks) == expected, hooks
            def reload_fast(**env):
                pid = rc('pid')
                rc('firewall', **env)
                assert pid and rc('pid') == pid and not rc('check', **env)
                cn_hooks([MARK+'FW', MARK+'TP'])
                forwarded('direct','udp-direct')
            reload_fast()  # Missing NVRAM key defaults to enabled.
            for value in ('0', '1'):
                previous = rc('pid')
                rc('latency', BT10_LATENCY=value)
                assert rc('pid') != previous
                reload_fast(BT10_LATENCY=value)
            print('PASS matching CN forwarding and TPROXY exceptions after default, off and on firewall reloads')
            # The saved LAN and IPv6 prefixes still match the live snapshot,
            # but br0 has temporarily lost its configured IPv4 address.
            run('ip', 'addr', 'del', LAN+'/24', 'dev', 'br0')
            try:
                rc('firewall')
                cn_hooks([MARK+'TP'])
            finally:
                run('ip', 'addr', 'add', LAN+'/24', 'dev', 'br0')
            drop()
            reload_fast()
            print('PASS missing bridge address revokes both CN forwarding exceptions until verified reload')
            devices([],enabled=True,rules=[dict(country='CN',target=-1)])
            for v6 in (False,True):
                assert 'BT10_CN' not in view(v6)
            paths(True)
            rc('stop')
            drop()
            print('PASS DB-IP ipset v4/v6, both table counters, TCP/UDP bypass, firewall reload, policy reversal')
            return

        # Establish that real WAN TCP and UDP replies are possible. Protect
        # before listeners exist and during a full ASUS filter replacement.
        forwarded('direct','udp-direct')
        save('both')
        rc('guard')
        drop()
        for tool,family in [('iptables','4'),('ip6tables','6')]:
            run(tool+'-restore',input=rc('full'+family)+'\n',text=True)
            guarded(family=='6')
        drop()
        rc('start')
        paths(True)
        # A missing policy hook, SIGKILL, and a scheduled restart must all
        # leave the forwarding block in place, without relying on DNS.
        for tool in ('iptables','ip6tables'):
            run(tool,'-t','mangle','-F',MARK+'TP')
        os.kill(int(rc('pid')), signal.SIGKILL)
        drop()
        rc('stop')
        clean(True)
        drop()
        rc('start', REPEATER='1')
        clean()
        forwarded('direct','udp-direct')
        rc('start')
        paths(True)
        print('PASS IPv4/IPv6 WAN protection at boot, atomic filter replacement, hook loss, crash, restart and AP')
        direct=[dict(value=x,target=0) for x in ('93.184.216.0/24',PUBLIC6)]
        devices([],custom=direct)
        forwarded('direct','udp-direct')
        for v6 in (False, True):
            assert '-A BT10_SB_TP -d ' + (PUBLIC6 if v6 else '93.184.216.0/24') in view(v6)
        rc('stop')
        forwarded('direct','udp-direct')
        rc('start')
        devices([],custom=[dict(value=PUBLIC,target=-1)] + direct)
        check(lan, PUBLIC,443,'transparent')
        check(lan, PUBLIC6,443,'direct')
        devices([],custom=[dict(value='example.org',target=-1)] + direct)
        for v6 in (False, True):
            assert (PUBLIC6 if v6 else '93.184.216.0/24') not in view(v6)
        devices([],custom=direct,guard=2)
        rc('stop')
        drop()
        rc('start')
        devices([],guard=0)
        rc('stop')
        clean()
        forwarded('direct','udp-direct')
        print('PASS kernel direct IPv4/IPv6, ordered CIDRs, prior domain exception, strict and opt-out')
        save('both')
        rc('start')
        paths(True)
        previous = rc('pid')
        devices([mac])
        assert rc('pid') != previous
        paths(False)
        for tool in ('iptables', 'ip6tables'):
            run(tool + '-restore', input='*mangle\nCOMMIT\n*filter\nCOMMIT\n', text=True)
        rc('firewall')
        rc('firewall')
        for v6 in (False, True):
            assert view(v6).lower().count('--mac-source ' + mac) == (2 if v6 else 3)
        paths(False)
        # Another device reusing the exact IPv4 and IPv6 addresses must still be proxied.
        alias = '02:00:00:00:00:42'
        run(*lan, 'ip', 'link', 'set', 'client', 'address', alias)
        for address in ('192.168.123.2', '2a01:db8:123::2'):
            run('ip', 'neigh', 'replace', address, 'lladdr', alias, 'dev', 'br0')
        paths(True)
        devices([mac, alias] + [f'02:11:22:33:44:{i:02X}' for i in range(62)])
        paths(False)
        rc('/tmp/filter_rules', FAIL_RESTORE='1')
        assert not rc('pid') and rc('check') == 'restart_singbox'
        rc('start')
        paths(False)
        devices([])
        assert '--mac-source' not in view() and '--mac-source' not in view(True)
        paths(True)
        rc('stop')
        clean(True)
        save('mixed')
        rc('start')
        devices([alias])
        check(lan, LAN, 7890, 'blocked')
        for chain in ('BT10_SB_IN', 'BT10_SB_ACL'):
            run('iptables', '-F', chain)
            assert rc('check') == 'restart_singbox', chain
            rc('start')
            assert rc('pid') and not rc('check'), chain
            check(lan, LAN, 7890, 'blocked')
        rc('stop')
        clean()
        print('PASS per-MAC IPv4/IPv6 TCP/UDP direct paths, mixed ACL, address reuse, reload and opt-in', flush=True)

        # Create servers through the real API with no client profile.
        profile.unlink()
        ids = []
        for revision, (scope, typ) in enumerate([('lan','ws'), ('wan','ws'), ('wan','hysteria2')]):
            server = dict(name='test-' + str(revision), type=typ, scope=scope,
                          port=34567 + revision, enabled=True)
            if scope == 'wan':
                server['host'] = 'wan.example.org'
            if typ == 'ws':
                server['path'] = '/connect'
            reply = server_api(2, action='srv_save', srv_revision=revision, id=0, server=server,
                               **({'confirm_wan':True} if scope == 'wan' else {}))
            assert reply['srv_revision'] == revision+1
            ids.append(reply['id'])
        def server_down():
            assert MARK+'SRV' not in view() and not rc('server_pid')
            assert not (server_dir/'config.json').exists() and not (server_dir/'state').exists()
        for invalid in ({'REPEATER':'1'}, {'IFACE':'wan0'}, {'LAN':'192.168.123.3'}):
            rc('server_start', **invalid)
            server_down()
        for failure in ({'FAIL_RESTORE':'1'}, {'WAN_ADMIN_PORT':'34568'}, {'SSH_PORT':'34568'}):
            rc('server_start', **failure)
            server_down()
            assert (server_dir/'failed').exists()
        with socket.socket() as occupied:
            occupied.bind((WAN,34568))
            occupied.listen()
            rc('server_start')
            server_down()
        run('iptables','-P','INPUT','DROP')
        rc('server_start', WAN_OFFLINE='1')
        status = server_api()['servers']
        assert status['running'] and not status['wan_ready'] and not status['failed']
        assert not rc('check', WAN_OFFLINE='1') and rc('server_pid')
        check(lan, LAN,34567,'open')
        check(guest, LAN,34567,'blocked')
        check(wan, LAN,34567,'blocked')
        assert '34568' not in view() and '34569' not in view()
        for invalid in ({'WAN_IP':'0.0.0.0'}, {'WAN_IP':'192.168.52.3'}, {'WAN_IF':'br0'}, {'WAN_IF':'wan+'}):
            assert not rc('check', **invalid)
        assert rc('check') == 'restart_sbserver'
        rc('server_start')
        pid = rc('server_pid')
        assert pid and not rc('check') and server_api()['servers']['wan_ready']
        assert all((server_dir/name).stat().st_mode & 0o777 == 0o600 for name in ('state','config.json'))
        rc('server_start')
        assert rc('server_pid') == pid
        run('iptables-restore', input='*filter\n:INPUT DROP [0:0]\nCOMMIT\n', text=True)
        for path in ('/tmp/filter_rules','firewall','routes'):
            rc(path)
        rules = view()
        assert rules.count('-j BT10_SB_SRV') == 1 and rules.count('-j ACCEPT') == 3, rules
        for iface, addr, proto, port in [('br0',LAN,'tcp',34567), ('wan0',WAN,'tcp',34568), ('wan0',WAN,'udp',34569)]:
            accept = next(line for line in rules.splitlines() if f'--dport {port} -j ACCEPT' in line)
            assert f'-d {addr}/32' in accept and f'-i {iface} ' in accept and f'-p {proto} ' in accept
        check(lan, LAN,34567,'open')
        check(wan, WAN,34568,'open')
        check(lan, WAN,34568,'blocked')
        check(guest, WAN,34568,'blocked')
        print('PASS independent LAN and WAN, TCP/UDP scope, port ownership, offline LAN and firewall reload')
        new_ip = '192.168.52.9'
        run('ip','address','add',new_ip+'/24','dev','wan0')
        rc('routes', WAN_IP=new_ip)
        assert MARK+'SRV' not in view() and rc('check', WAN_IP=new_ip) == 'restart_sbserver'
        rc('server_start', WAN_IP=new_ip)
        assert rc('server_pid') and rc('server_pid') != pid
        check(wan, new_ip,34568,'open')
        check(wan, WAN,34568,'blocked')
        assert rc('check', REPEATER='1') == 'stop_sbserver'
        assert MARK+'SRV' not in view()
        rc('server_stop')
        server_down()
        rc('server_start')
        os.kill(int(rc('server_pid')), signal.SIGKILL)
        time.sleep(.2)
        assert rc('check') == 'restart_sbserver' and MARK+'SRV' not in view()
        rc('server_start')
        assert rc('server_pid')
        run('iptables','-P','INPUT','ACCEPT')
        save('mixed')
        rc('start')
        client = rc('pid')
        assert client and not rc('check')
        # A recycled PID identifying the client must never be signalled by the server.
        os.kill(int(rc('server_pid')), signal.SIGKILL)
        with (server_dir/'state').open('r+b') as state:
            state.write(int(client).to_bytes(4,sys.byteorder))
        rc('server_stop')
        server_down()
        assert rc('pid') == client
        rc('server_start')
        for revision, ident in enumerate(ids, start=3):
            last = revision == 5
            server_api(-2 if last else 2, action='srv_toggle', srv_revision=revision, id=ident, enabled=False)
            assert rc('check') == ('stop_sbserver' if last else 'restart_sbserver')
            rc('server_stop' if last else 'server_start')
            if revision == 3:
                assert rc('check', WAN_OFFLINE='1') == 'stop_sbserver'
                rc('server_start', WAN_OFFLINE='1')
                server_down()
                assert not rc('check', WAN_OFFLINE='1') and rc('check') == 'restart_sbserver'
                rc('server_start')
        server_down()
        assert rc('pid') == client and not rc('check')
        check(lan, LAN,7890,'mixed')
        rc('stop')
        clean()
        print('PASS server WAN rebind, AP transition, watchdog, client coexistence, PID reuse and cleanup')


if __name__ == '__main__':
    if sys.argv[1] == 'probe':
        probe(*sys.argv[2:])
    elif sys.argv[1] == 'direct':
        direct_echo()
    elif sys.argv[1] == 'run':
        main(*sys.argv[2:])
    else:
        with tempfile.TemporaryDirectory() as tmp:
            build(Path(tmp),Path(sys.argv[1]).resolve(strict=True))
            os.environ['XTABLES_LOCKFILE'] = str(Path(tmp) / 'xtables.lock')
            run('unshare', '-Urn', sys.executable, '-B', __file__, 'run', tmp,
                str(os.stat('/proc/self/ns/net').st_ino))
