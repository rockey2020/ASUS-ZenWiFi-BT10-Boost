#!/usr/bin/env python3
"""Exercise R3 regional policy through the actual rendered sing-box configuration.

Run python3 -B regions_network.py /path/to/sing-box [installed-geo-directory].
Requires Linux user/network namespaces, iproute2, curl, cc, json-c and OpenSSL.
The optional directory contains CN.srs and JP.srs from the installed firmware.
SB_TEST_TPROXY=1 also exercises IPv4 TCP interception using iptables-legacy.
All public IPs below are local fixtures in a namespace without internet access.
"""
from contextlib import ExitStack, contextmanager
import ipaddress
import json
import os
from pathlib import Path
import shlex
import socket
import socketserver
import subprocess as sp
import sys
import tempfile
import time

from probe import Relay
from proxy import DNS, LAN, PORT, RECORDS, SOURCE, fixture, network

HERE = Path(__file__).resolve().parent
# Representative public addresses in the bundled DB-IP snapshot. The third
# pair matches neither JP nor CN, so it should follow the configured fallback.
TARGETS = {
    'cn4.test': '223.5.5.5', 'cn6.test': '2400:3200::1',
    'jp4.test': '133.11.1.1', 'jp6.test': '2001:200::1',
    'other4.test': '8.8.8.8', 'other6.test': '2001:4860:4860::8888',
}
EXIT = ('127.0.0.2', 1080)
WEB = 8181


class SplitDNS(DNS):
    """Return JP for A, CN for AAAA on a single name in the serial DNS fixture."""

    def handle(self):
        question = self.request[0][12:]
        kind = int.from_bytes(question.partition(b'\0')[2][:2], 'big')
        RECORDS['dual.test'] = TARGETS['cn6.test' if kind == 28 else 'jp4.test']
        super().handle()


class TCP6(socketserver.ThreadingTCPServer):
    address_family = socket.AF_INET6


class Destination(Relay):
    """Record the exact destinations seen at each hop and return a path marker."""

    def handle(self):
        self.connection.settimeout(5)
        if self.server.path == 'direct':
            self.server.seen.append(self.server.server_address[:2])
        else:
            self.handshake()
            if self.server.path == 'second':
                self.handshake()
        assert self.rfile.readline(4096).startswith(b'GET ')
        while self.rfile.readline(4096).strip():
            pass
        self.wfile.write(b'HTTP/1.0 200 OK\r\nConnection: close\r\n\r\n' + self.server.path.encode())


def build(root, binary, geo):
    (root/'jffs').mkdir()
    (root/'var/run').mkdir(parents=True)
    flags = os.environ.get('JSON_C_FLAGS') or sp.check_output(
        ['pkg-config', '--cflags', '--libs', 'json-c'], text=True)
    cli = root/'profile'
    sp.run(['cc', '-std=gnu99', f'-DSB_ROOT="{root}"', f'-DSB_BINARY="{binary}"',
            f'-DSB_GEO_DIR="{geo}"', HERE/'config.c', SOURCE/'config.c',
            *shlex.split(flags), '-lssl', '-lcrypto', '-o', cli], check=True)
    return cli


def request(cli, action=None, **params):
    if action:
        params.setdefault('revision', request(cli)['revision'])
    data = json.dumps(dict(action=action, **params)) if action else 'get'
    event, reply = sp.check_output([cli, data], text=True, timeout=10).split('\n', 1)
    value = json.loads(reply)
    assert value['ok'], (action, event, reply)
    return value


@contextmanager
def running(cli, binary):
    sp.run([cli, 'render'], check=True)
    config = cli.parent/'var/run/bt10-singbox/config.json'
    with tempfile.TemporaryFile(mode='w+') as log:
        proc = sp.Popen([binary, 'run', '-c', config], cwd=cli.parent, stdout=log, stderr=sp.STDOUT)
        try:
            for _ in range(500):
                if proc.poll() is not None:
                    log.seek(0)
                    raise RuntimeError('sing-box exited: ' + log.read())
                sockets = Path('/proc/net/tcp').read_text().splitlines()[1:]
                if any(row.split()[1].endswith(f':{PORT:04X}') and row.split()[3] == '0A'
                       for row in sockets):
                    break
                time.sleep(.02)
            else:
                raise RuntimeError('mixed listener did not start')
            yield
            assert proc.poll() is None
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except sp.TimeoutExpired:
                proc.kill()
                proc.wait()


def run(binary, original, geo):
    with ExitStack() as stack:
        ns = network(stack, original)
        cli = build(Path(stack.enter_context(tempfile.TemporaryDirectory())), binary, geo)
        transparent = os.getenv('SB_TEST_TPROXY') == '1'
        if transparent:
            # Both namespaces are isolated. Our TCP destinations are already
            # local to lo, so PREROUTING needs no additional policy route.
            sp.run([*ns, 'ip', 'route', 'add', 'default', 'via', LAN], check=True)
            sp.run(['iptables-legacy', '-t', 'mangle', '-A', 'PREROUTING', '-i', 'br0',
                    '-p', 'tcp', '--dport', str(WEB), '-j', 'TPROXY', '--on-port', '17890'],
                   check=True, env=dict(os.environ, XTABLES_LOCKFILE=str(cli.parent/'xtables.lock')))
        dns = fixture(stack, socketserver.UDPServer(('127.0.0.1', 53), SplitDNS))
        RECORDS.update(TARGETS)
        RECORDS.update({'first.test':'127.0.0.1', 'relay.test':'127.0.0.1', 'exit.test':EXIT[0]})
        direct = []

        def listener(addr, port, path):
            server = TCP6 if ':' in addr else socketserver.ThreadingTCPServer
            endpoint = fixture(stack, server((addr, port), Destination))
            endpoint.path = path
            if path == 'direct':
                endpoint.seen = direct

        for address in TARGETS.values():
            ip = ipaddress.ip_address(address)
            sp.run(['ip', 'addr', 'add', f'{ip}/{ip.max_prefixlen}', 'dev', 'lo',
                    *(['nodad'] if ip.version == 6 else [])], check=True)
            listener(address, WEB, 'direct')
        # A leaked request to a DNS port or a private destination would succeed
        # against a real TCP listener here, rather than fail by coincidence.
        for endpoint in ['cn4.test', 'cn6.test']:
            for port in [53, 853]:
                listener(TARGETS[endpoint], port, 'direct')
        listener(LAN, WEB, 'direct')

        def proxy(path):
            peer = fixture(stack, socketserver.ThreadingTCPServer(('127.0.0.1', 0), Destination))
            peer.path = path
            return peer

        first, second = proxy('first'), proxy('second')

        def socks(host, port):
            return dict(type='socks', version='5', server=host, server_port=port)

        def add(exit_node, **extra):
            return request(cli, 'save', id=0, enabled=True, mode='both' if transparent else 'mixed',
                           port=PORT, outbound=exit_node, **extra)['id']

        a = add(socks('first.test', first.server_address[1]))
        b = add(socks('exit.test', EXIT[1]), relay=socks('relay.test', second.server_address[1]))
        saved = request(cli)
        assert a != b and saved['active'] == a and not saved['routing']['enabled']
        assert {'CN', 'JP'} <= set(saved['regions'])

        def check(name, path, port=WEB, proto='socks5h'):
            for seen in (dns.seen, direct, first.seen, second.seen):
                seen.clear()
            host = f'[{name}]' if ':' in name else name
            url = f'{proto}://{LAN}:{PORT}' if proto else ''
            result = sp.run([*ns, 'curl', '-q', '-gfsS', '--max-time', '5', '--noproxy', '',
                             '--proxy', url, f'http://{host}:{port}/'],
                            capture_output=True, timeout=7)
            records = [direct, first.seen, second.seen]
            event = (name, path, port, result.returncode, result.stderr, records, dns.seen)
            if name.endswith('.test') and port == WEB:
                assert any(q[0] == name for q in dns.seen), event
            if path is None:
                assert result.returncode not in (0, 28) and not any(records), event
                return
            if name == 'dual.test':
                assert {(name, 1), (name, 28)} <= set(dns.seen), event
                name = 'jp4.test'  # prefer_ipv4 applies after matching all addresses.
            target = (TARGETS.get(name, name), port)
            expected = {'direct': [[target], [], []], 'first': [[], [target], []],
                        'second': [[], [], [EXIT, target]]}
            assert result.returncode == 0 and result.stdout == path.encode(), event
            assert records == expected[path], event

        def policy(enabled, fallback, cn, jp):
            rules = [dict(country='CN', target=cn), dict(country='JP', target=jp)]
            request(cli, 'routing', routing=dict(enabled=enabled, fallback=fallback, rules=rules))

        def verify(cn, jp, other):
            for name, ip in TARGETS.items():
                path = cn if name.startswith('cn') else jp if name.startswith('jp') else other
                check(name, path)
                check(ip, path, proto='http')
                if transparent and ':' not in ip:
                    check(ip, path, proto=None)

        with running(cli, binary):
            verify('first', 'first', 'first')
        print('PASS default global proxy, IPv4/IPv6 literals and domains across two saved profiles')

        policy(True, -1, 0, b)
        with running(cli, binary):
            check('jp4.test', 'second')
            assert {('exit.test', 1), ('relay.test', 1)} <= set(dns.seen), dns.seen
            verify('direct', 'second', 'first')
            # The earlier CN direct rule matches AAAA. An explicit proxy
            # matching A must take precedence regardless of family or order.
            check('dual.test', 'second')
            for dest in ['cn4.test', 'cn6.test', 'jp4.test', 'other6.test']:
                for port in [53, 853]:
                    check(TARGETS[dest], None, port)
                    check(dest, None, port)
            for blocked in ['filtered.test', 'absent.test', 'local.test', 'private6.test', LAN]:
                check(blocked, None)
        print('PASS direct, pinned two-hop and default paths, local DNS, blocked names and 53/853')

        request(cli, 'select', id=b)
        with running(cli, binary):
            verify('direct', 'second', 'second')
        policy(True, 0, -1, a)
        with running(cli, binary):
            verify('second', 'first', 'direct')
            check('dual.test', 'second')  # two proxy matches, first configured rule wins
            check('filtered.test', None)
        policy(True, a, b, 0)
        with running(cli, binary):
            verify('second', 'direct', 'first')
        print('PASS switching active node, current-node rule, direct and pinned fallbacks')
        print('PASS multi-region A/AAAA prioritizes proxies over direct, then follows rule order')

        policy(False, a, b, 0)
        with running(cli, binary):
            verify('second', 'second', 'second')
        print('PASS disabling regional routing restores global proxy for all destinations')
        if transparent:
            print('PASS IPv4 TCP TPROXY interception across all six policies')


if __name__ == '__main__':
    if not 2 <= len(sys.argv) <= 3:
        sys.exit('Usage: python3 regions_network.py /path/to/sing-box [geo-directory]')
    geo = Path(sys.argv[2]) if len(sys.argv) == 3 else SOURCE/'geo/rules'
    sp.run(['unshare', '-Urn', sys.executable, '-B', '-c',
            'from regions_network import run; import sys; run(*sys.argv[1:])',
            Path(sys.argv[1]).resolve(strict=True), str(os.stat('/proc/self/ns/net').st_ino),
            geo.resolve(strict=True)], check=True, cwd=HERE)
