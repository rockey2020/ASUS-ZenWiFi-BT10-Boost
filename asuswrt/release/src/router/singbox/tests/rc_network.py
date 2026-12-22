#!/usr/bin/env python3
"""Run the actual controller, config renderer and a native sing-box in an isolated netns.

Usage: python3 rc_network.py /path/to/sing-box
Requires Linux user namespaces, iproute2, iptables-legacy, cc, json-c and Python 3.
"""
from contextlib import ExitStack
from ipaddress import ip_address
import json
import os
from pathlib import Path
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
LAN = '192.168.50.1'
PUBLIC = '93.184.216.34'
PUBLIC6 = '2606:4700:4700::1111'
LAN6 = '2a01:db8:50::1'
MARK = 'BT10_SB_'
run = lambda *cmd, **kw: sp.run(cmd, check=True, **kw)


def build(work, binary):
    code = (SOURCE.parent / 'rc/bt10_singbox.c').read_text().replace('#include "rc.h"', '#include "rc_fixture.h"')
    code += r'''
int main(int argc, char **argv) {
    if (argc != 2) return 2;
    if (!strcmp(argv[1],"start")) start_bt10_singbox();
    else if (!strcmp(argv[1],"stop")) stop_bt10_singbox();
    else if (!strcmp(argv[1],"check")) check_bt10_singbox();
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
        f'-DSB_ROOT="{work}"', f'-DSB_BINARY="{binary}"', '-x', 'c', '-', SOURCE / 'config.c',
        *shlex.split(flags), "-lssl", "-lcrypto", '-o', work / 'controller', input=code, text=True)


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
            assert mode == 'udp' and data == b'echo:forwarded' and peer[:2] == (host,int(port))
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
        elif mode == 'transparent':
            sock.sendall(b'forwarded\n')
            assert sock.recv(100) == b'echo:forwarded\n'


def main(work, original):
    assert os.stat('/proc/self/ns/net').st_ino != int(original)
    root = Path(work)
    profile = root / 'jffs/bt10-singbox/profile.json'
    profile.parent.mkdir(parents=True)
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
    def clean():
        assert MARK not in view() and MARK not in view(True) and not rc('pid')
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
        lan = peer(stack, 'br0', 50)
        guest = peer(stack, 'br52', 51)
        wan = peer(stack, 'wan0', 52)
        stack.callback(rc, 'stop')
        rc('start')
        clean()
        save('both')
        rc('start', REPEATER='1')
        rc('start', IFACE='wan0')
        rc('start', LAN='bad-address')
        clean()
        rc('start', FAIL_RESTORE='1')
        clean()
        with socket.socket() as occupied:
            occupied.bind((LAN,17890))
            occupied.listen()
            rc('start')
            clean()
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
        assert rc('check', LAN='192.168.50.3') == 'stop_singbox'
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


if __name__ == '__main__':
    if sys.argv[1] == 'probe':
        probe(*sys.argv[2:])
    elif sys.argv[1] == 'run':
        main(*sys.argv[2:])
    else:
        with tempfile.TemporaryDirectory() as tmp:
            build(Path(tmp),Path(sys.argv[1]).resolve(strict=True))
            os.environ['XTABLES_LOCKFILE'] = str(Path(tmp) / 'xtables.lock')
            run('unshare', '-Urn', sys.executable, '-B', __file__, 'run', tmp,
                str(os.stat('/proc/self/ns/net').st_ino))
