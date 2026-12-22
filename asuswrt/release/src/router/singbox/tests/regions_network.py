#!/usr/bin/env python3
"""Exercise region and supplemental rules through the actual rendered sing-box configuration.

Run python3 -B regions_network.py /path/to/sing-box [geo-directory [feeds-directory]].
Requires Linux user/network namespaces, iproute2, curl, cc, json-c and OpenSSL.
The optional paths select installed geo and feeds rule sets for firmware tests.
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


def build(root, binary, geo, feeds, *, loopback_dns=False):
    (root/'jffs').mkdir()
    (root/'var/run').mkdir(parents=True)
    flags = os.environ.get('JSON_C_FLAGS') or sp.check_output(
        ['pkg-config', '--cflags', '--libs', 'json-c'], text=True)
    cli = root/'profile'
    # server.py also uses this builder for sample hostnames (new.test and
    # example.org), without a network namespace or DNS fixture.
    dns_flags = ['-include', HERE/'mock_entry.h']
    if loopback_dns:
        dns_flags += ['-DSB_TEST_LOOPBACK_DNS', '-lresolv']
    sp.run(['cc', '-std=gnu99', f'-DSB_ROOT="{root}"', f'-DSB_BINARY="{binary}"',
            f'-DSB_GEO_DIR="{geo}"', f'-DSB_FEEDS_DIR="{feeds}"', HERE/'config.c', SOURCE/'config.c',
            *dns_flags, *shlex.split(flags), '-lssl', '-lcrypto', '-o', cli], check=True)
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


def run(binary, original, geo, feeds):
    with ExitStack() as stack:
        ns = network(stack, original)
        cli = build(Path(stack.enter_context(tempfile.TemporaryDirectory())), binary, geo, feeds, loopback_dns=True)
        transparent = os.getenv('SB_TEST_TPROXY') == '1'
        if transparent:
            # Both namespaces are isolated. Our TCP destinations are already
            # local to lo, so PREROUTING needs no additional policy route.
            sp.run([*ns, 'ip', 'route', 'add', 'default', 'via', LAN], check=True)
            sp.run(['iptables-legacy', '-t', 'mangle', '-A', 'PREROUTING', '-i', 'br0',
                    '-p', 'tcp', '--dport', str(WEB), '-j', 'TPROXY', '--on-port', '17890'],
                   check=True, env=dict(os.environ, XTABLES_LOCKFILE=str(cli.parent/'xtables.lock')))
        dns = fixture(stack, socketserver.UDPServer(('127.0.0.1', 53), SplitDNS))
        # These real rule names receive only synthetic answers in the isolated
        # namespace. Different names deliberately share one destination IP.
        names = {'www.baidu.com': TARGETS['other4.test'], 'www.google.com': TARGETS['other4.test'],
                 'a1.mzstatic.com': TARGETS['other4.test'], 'www.youtube.com': TARGETS['cn4.test'],
                 'blocked.google.com': '0.0.0.0', 'local.baidu.com': LAN}
        RECORDS.update(names)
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
        assert ('first.test', 1) in dns.seen, dns.seen
        active_hosts = {'first.test'}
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
            assert not active_hosts.intersection(q[0] for q in dns.seen), event
            if (name.endswith('.test') or name in names) and port == WEB:
                assert any(q[0] == name for q in dns.seen), event
            if path is None:
                assert result.returncode not in (0, 28) and not any(records), event
                return
            if name == 'dual.test':
                assert {(name, 1), (name, 28)} <= set(dns.seen), event
                name = 'jp4.test'  # prefer_ipv4 applies after matching all addresses.
            target = (RECORDS.get(name, name), port)
            expected = {'direct': [[target], [], []], 'first': [[], [target], []],
                        'second': [[], [], [EXIT, target]]}
            assert result.returncode == 0 and result.stdout == path.encode(), event
            assert records == expected[path], event

        def policy(enabled, fallback, cn, jp):
            rules = [dict(country='CN', target=cn), dict(country='JP', target=jp)]
            request(cli, 'routing', routing=dict(enabled=enabled, fallback=fallback, rules=rules))

        def check_tunnel(current):
            # Send a path marker instead of TLS. The real TLS and DNS exchange
            # is covered by adguardhome/tests/dns_proxy.py. Here both proxy
            # endpoints are hostnames and must be pinned before launch.
            for i, host in enumerate(('dns.cloudflare.com', 'dns.google', 'doh.opendns.com')):
                for seen in (dns.seen, direct, first.seen, second.seen):
                    seen.clear()
                with socket.create_connection(('127.0.0.1', 17891+i), timeout=5) as conn:
                    conn.sendall(b'GET / HTTP/1.0\r\n\r\n')
                    with conn.makefile('rb') as reply:
                        assert reply.read().endswith(current.encode())
                assert not dns.seen and not direct, (dns.seen, direct)
                if current == 'first':
                    assert first.seen == [(host, 443)] and not second.seen
                else:
                    assert second.seen == [EXIT, (host, 443)] and not first.seen

        def verify(cn, jp, other):
            for name, ip in TARGETS.items():
                path = cn if name.startswith('cn') else jp if name.startswith('jp') else other
                check(name, path)
                check(ip, path, proto='http')
                if transparent and ':' not in ip:
                    check(ip, path, proto=None)

        with running(cli, binary):
            check_tunnel('first')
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

        dns.seen.clear()
        request(cli, 'select', id=b)
        assert {('exit.test', 1), ('relay.test', 1)} <= set(dns.seen), dns.seen
        active_hosts = {'exit.test', 'relay.test'}
        with running(cli, binary):
            verify('direct', 'second', 'second')
        policy(True, 0, -1, a)
        with running(cli, binary):
            check_tunnel('second')
            check('jp4.test', 'first')
            assert ('first.test', 1) in dns.seen, dns.seen
            verify('second', 'first', 'direct')
            check('dual.test', 'second')  # two proxy matches, first configured rule wins
            check('filtered.test', None)
        policy(True, a, b, 0)
        with running(cli, binary):
            verify('second', 'direct', 'first')
        print('PASS switching active node, current-node rule, direct and pinned fallbacks')
        print('PASS three provider tunnels, pinned domain nodes, no recursive queries or policy bypass')
        print('PASS multi-region A/AAAA prioritizes proxies over direct, then follows rule order')

        # Send in reverse order to ensure that input order cannot change
        # the precedence of colliding supplemental sources. Current is b.
        def boost(proxy, cn, cnip, loyal, region, enabled=True):
            sources = [('ls-cn', loyal), ('dw-cnip', cnip), ('dw-cn', cn), ('dw-proxy', proxy)]
            supplemental = [dict(source=k, target=v) for k, v in sources if v is not None]
            rules = [] if region is None else [dict(country='CN', target=region)]
            request(cli, 'routing', routing=dict(enabled=enabled, fallback=a, rules=rules,
                                                  boost=supplemental))

        boost(-1, 0, 0, 0, None)
        with running(cli, binary):
            check('www.baidu.com', 'direct', proto='http')
            check('www.google.com', 'second')
            check('a1.mzstatic.com', 'second')  # dw-cn exact vs dw-proxy suffix
            check('www.youtube.com', 'second')  # domain proxy vs both CN IP sets
            check(TARGETS['other4.test'], 'first')
            check(TARGETS['cn4.test'], 'direct')
            check(TARGETS['cn6.test'], 'direct')
            if transparent:
                check(TARGETS['cn4.test'], 'direct', proto=None)
            for dest in ['blocked.google.com', 'local.baidu.com']:
                check(dest, None)
            for port in [53, 853]:
                check('www.youtube.com', None, port)
        print('PASS DustinWin domain matches via HTTP/SOCKS, CN addresses, DNS rejection and private guards')

        boost(a, b, a, -1, b)
        with running(cli, binary):
            check('a1.mzstatic.com', 'first')
            check('www.baidu.com', 'second')
            check(TARGETS['cn4.test'], 'first')  # dw-cnip outranks ls-cn and regional CN
            check(TARGETS['cn6.test'], 'first')
            if transparent:
                check(TARGETS['cn4.test'], 'first', proto=None)
        boost(None, None, 0, -1, a)
        with running(cli, binary):
            check(TARGETS['cn4.test'], 'second')  # ls-cn before region, proxy before direct
            check(TARGETS['cn6.test'], 'second')
            if transparent:
                check(TARGETS['cn4.test'], 'second', proto=None)
        boost(None, None, 0, 0, b)
        with running(cli, binary):
            check(TARGETS['cn4.test'], 'second')  # regional proxy before both direct feeds
        print('PASS overlapping DustinWin, Loyalsoldier and DB-IP sets obey proxy and source precedence')

        boost(a, 0, 0, 0, 0, enabled=False)
        with running(cli, binary):
            verify('second', 'second', 'second')
            check('www.baidu.com', 'second')
            check('www.google.com', 'second')
            config = json.loads((cli.parent/'var/run/bt10-singbox/config.json').read_bytes())
            assert 'rule_set' not in config['route']
        print('PASS disabling regional routing restores global proxy and unloads supplemental files')
        if transparent:
            print('PASS IPv4 TCP TPROXY interception across global, regional and supplemental policies')


if __name__ == '__main__':
    if not 2 <= len(sys.argv) <= 4:
        sys.exit('Usage: python3 regions_network.py /path/to/sing-box [geo-directory [feeds-directory]]')
    geo = Path(sys.argv[2]) if len(sys.argv) >= 3 else SOURCE/'geo/rules'
    feeds = Path(sys.argv[3]) if len(sys.argv) >= 4 else SOURCE/'feeds'
    sp.run(['unshare', '-Urn', sys.executable, '-B', '-c',
            'from regions_network import run; import sys; run(*sys.argv[1:])',
            Path(sys.argv[1]).resolve(strict=True), str(os.stat('/proc/self/ns/net').st_ino),
            geo.resolve(strict=True), feeds.resolve(strict=True)], check=True, cwd=HERE)
