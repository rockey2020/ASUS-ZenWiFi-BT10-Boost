#!/usr/bin/env python3
"""Exercise region and supplemental rules through the actual rendered sing-box configuration.

Run python3 -B regions_network.py /path/to/sing-box [geo-directory [feeds-directory]].
Requires Linux user/network namespaces, iproute2, curl, cc, json-c and OpenSSL.
The optional paths select installed geo and feeds rule sets for firmware tests.
SB_TEST_TPROXY=1 also exercises IPv4 TCP interception and, with an HTTP/3
capable curl, UDP interception using iptables-legacy.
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

from probe import DEST as TLS_HOST, Relay, server_certs
from proxy import DNS, LAN, PORT, RECORDS, SOURCE, fixture, network

HERE = Path(__file__).resolve().parent
# Representative public addresses in the bundled DB-IP snapshot. Only CN
# and JP have explicit rules in the two-region tests.
TARGETS = {
    'cn4.test': '223.5.5.5', 'cn6.test': '2400:3200::1',
    'jp4.test': '133.11.1.1', 'jp6.test': '2001:200::1',
    'other4.test': '8.8.8.8', 'other6.test': '2001:4860:4860::8888',
    'hk4.test': '203.198.7.66', 'hk6.test': '2406:da1e::1',
    'us6.test': '2001:400::1',
}
EXIT = ('127.0.0.2', 1080)
WEB = 8181
TLS_WEB = WEB + 1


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
        if self.server.seen[-1][1] == TLS_WEB:
            with self.tls.wrap_socket(self.connection, server_side=True) as tls:
                with tls.makefile('rb') as reader, tls.makefile('wb') as writer:
                    self.respond(reader, writer)
        else:
            self.respond(self.rfile, self.wfile)

    def respond(self, reader, writer):
        assert reader.readline(4096).startswith(b'GET ')
        while reader.readline(4096).strip():
            pass
        marker = self.server.path.encode()
        writer.write(b'HTTP/1.0 200 OK\r\nConnection: close\r\nContent-Length: %d\r\n\r\n' % len(marker) + marker)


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
def running(cli, binary, *, latency=True):
    sp.run([cli, 'render' if latency else 'render_legacy'], check=True)
    config = cli.parent/'var/run/bt10-singbox/config.json'
    # On slower routers or under QEMU the mixed socket can be ready several
    # ticks before the last DoH tunnel. Wait for every TCP listener.
    profile = json.loads(config.read_bytes())
    required = {item['listen_port'] for item in profile['inbounds'] if item.get('network') != 'udp'}
    controller = profile.get('experimental', {}).get('clash_api', {}).get('external_controller')
    if controller:
        required.add(int(controller.rsplit(':', 1)[1]))
    with tempfile.TemporaryFile(mode='w+') as log:
        proc = sp.Popen([binary, 'run', '-c', config], cwd=cli.parent, stdout=log, stderr=sp.STDOUT)
        try:
            for _ in range(500):
                if proc.poll() is not None:
                    log.seek(0)
                    raise RuntimeError('sing-box exited: ' + log.read())
                ready = {int(row.split()[1].split(':')[-1], 16)
                         for table in ('tcp', 'tcp6')
                         for row in Path('/proc/net', table).read_text().splitlines()[1:]
                         if row.split()[3] == '0A'}
                if required <= ready:
                    break
                time.sleep(.02)
            else:
                raise RuntimeError(f'listeners did not start: {required - ready}')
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
            trust, contexts = server_certs(cli.parent)
            Destination.tls = contexts['good']
            quic = 'HTTP3' in sp.check_output(['curl', '--version'], text=True)
            # Both namespaces are isolated. Our destinations are already
            # local to lo, so PREROUTING needs no additional policy route.
            sp.run([*ns, 'ip', 'route', 'add', 'default', 'via', LAN], check=True)
            for proto in (['tcp', 'udp'] if quic else ['tcp']):
                sp.run(['iptables-legacy', '-t', 'mangle', '-A', 'PREROUTING', '-i', 'br0',
                        '-p', proto, '--dport', f'{WEB}:{TLS_WEB}', '-j', 'TPROXY', '--on-port', '17890'],
                       check=True, env=dict(os.environ, XTABLES_LOCKFILE=str(cli.parent/'xtables.lock')))
        dns = fixture(stack, socketserver.UDPServer(('127.0.0.1', 53), SplitDNS))
        # These real rule names receive only synthetic answers in the isolated
        # namespace. Different names deliberately share one destination IP.
        names = {'www.baidu.com': TARGETS['other4.test'], 'www.google.com': TARGETS['other4.test'],
                 'a1.mzstatic.com': TARGETS['other4.test'], 'www.youtube.com': TARGETS['cn4.test'],
                 'jp.google.com': TARGETS['jp4.test'],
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
        if transparent:
            listener(TARGETS['other4.test'], TLS_WEB, 'direct')

        def proxy(path):
            peer = fixture(stack, socketserver.ThreadingTCPServer(('127.0.0.1', 0), Destination))
            peer.path = path
            return peer

        first, second, third = proxy('first'), proxy('second'), proxy('third')
        paths = {'direct': direct, 'first': first.seen, 'second': second.seen, 'third': third.seen}

        def socks(host, port):
            return dict(type='socks', version='5', server=host, server_port=port)

        # Boot saved legacy SOCKS nodes. New drafts only accept
        # VLESS and Hysteria 2. Resolve the active names via the actual API.
        a, b, c = 1, 2, 3
        profile=cli.parent/'jffs/bt10-singbox/profile.json'
        profile.parent.mkdir(mode=0o700, exist_ok=True)
        profile.write_text(json.dumps(dict(enabled=False, mode='both' if transparent else 'mixed',
            port=PORT, active=a, revision=3, generation=3, routing=dict(enabled=False, fallback=-1, rules=[]),
            nodes=[dict(id=a, outbound=socks('first.test', first.server_address[1])),
                   dict(id=b, outbound=socks('exit.test', EXIT[1]),
                        relay=socks('relay.test', second.server_address[1])),
                   dict(id=c, outbound=socks(*third.server_address))])))
        profile.chmod(0o600)
        request(cli, 'start')
        assert ('first.test', 1) in dns.seen, dns.seen
        active_hosts = {'first.test'}
        saved = request(cli)
        assert a != b and saved['active'] == a and not saved['routing']['enabled']
        assert {'CN', 'HK', 'US', 'JP'} <= set(saved['regions'])

        def check(name, path, port=WEB, proto='socks5h', *, header=None):
            for seen in (dns.seen, *paths.values()):
                seen.clear()
            host = f'[{name}]' if ':' in name else name
            url = f'{proto}://{LAN}:{PORT}' if proto else ''
            options = ['-H', 'Host: ' + header] if header else []
            target_url = f'http://{host}:{port}/'
            if port == TLS_WEB:
                options = ['--cacert', trust, '--resolve', f'{TLS_HOST}:{port}:{host}']
                target_url = f'https://{TLS_HOST}:{port}/'
            result = sp.run([*ns, 'curl', '-q', '-gfsS', '--max-time', '5', '--noproxy', '',
                             '--proxy', url, *options, target_url],
                            capture_output=True, timeout=7)
            event = (name, header, path, port, result.returncode, result.stderr, paths, dns.seen)
            name = name.lower().rstrip('.')
            assert not active_hosts.intersection(q[0] for q in dns.seen), event
            if header or port == TLS_WEB:
                # Routing should not turn an untrusted Host or SNI into a
                # new destination, trigger a lookup, or replace a SOCKS name.
                assert not any(q[0] == (header or TLS_HOST).lower() for q in dns.seen), event
            if (name.endswith('.test') or name in names) and port == WEB:
                assert any(q[0] == name for q in dns.seen), event
            if path is None:
                assert result.returncode not in (0, 28) and not any(paths.values()), event
                return
            if name == 'dual.test':
                assert {(name, 1), (name, 28)} <= set(dns.seen), event
                name = 'jp4.test'  # prefer_ipv4 applies after matching all addresses.
            target = (RECORDS.get(name, name), port)
            expected = {key: [] for key in paths}
            expected[path] = [EXIT, target] if path == 'second' else [target]
            assert result.returncode == 0 and result.stdout == path.encode(), event
            assert paths == expected, event

        def policy(enabled, fallback, cn, jp):
            rules = [dict(country='CN', target=cn), dict(country='JP', target=jp)]
            request(cli, 'routing', routing=dict(enabled=enabled, fallback=fallback, rules=rules))

        def check_tunnel(current):
            # Send a path marker instead of TLS. The real TLS and DNS exchange
            # is covered by adguardhome/tests/dns_proxy.py. Here both proxy
            # endpoints are hostnames and must be pinned before launch.
            for i, host in enumerate(('dns.cloudflare.com', 'dns.google', 'doh.opendns.com', 'family.adguard-dns.com')):
                for seen in (dns.seen, *paths.values()):
                    seen.clear()
                with socket.create_connection(('127.0.0.1', 17891+i), timeout=5) as conn:
                    conn.sendall(b'GET / HTTP/1.0\r\n\r\n')
                    with conn.makefile('rb') as reply:
                        assert reply.read().endswith(current.encode())
                assert not dns.seen and not direct and not third.seen, (dns.seen, paths)
                if current == 'first':
                    assert first.seen == [(host, 443)] and not second.seen
                else:
                    assert second.seen == [EXIT, (host, 443)] and not first.seen

        def check_target(name, path):
            ip = TARGETS[name]
            check(name, path)
            check(ip, path, proto='http')
            if transparent and ':' not in ip:
                check(ip, path, proto=None)

        def verify(cn, jp, other):
            for name in TARGETS:
                check_target(name, cn if name.startswith('cn') else jp if name.startswith('jp') else other)

        with running(cli, binary):
            check_tunnel('first')
            verify('first', 'first', 'first')
        print('PASS default global proxy, IPv4/IPv6 literals and domains across three saved profiles')

        policy(True, -1, 0, b)
        # Fixed exits and relays are bootstrapped on save, before data traffic.
        assert {('exit.test', 1), ('relay.test', 1)} <= set(dns.seen), dns.seen
        with running(cli, binary):
            check('jp4.test', 'second')
            assert not {'exit.test','relay.test'}.intersection(q[0] for q in dns.seen), dns.seen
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
        assert not {'exit.test','relay.test'}.intersection(q[0] for q in dns.seen), dns.seen
        active_hosts = {'exit.test', 'relay.test'}
        with running(cli, binary):
            verify('direct', 'second', 'second')
        policy(True, 0, -1, a)
        with running(cli, binary):
            check_tunnel('second')
            check('jp4.test', 'first')
            assert ('first.test', 1) not in dns.seen, dns.seen
            verify('second', 'first', 'direct')
            check('dual.test', 'second')  # two proxy matches, first configured rule wins
            check('filtered.test', None)
        policy(True, a, b, 0)
        with running(cli, binary):
            verify('second', 'direct', 'first')
        print('PASS switching active node, current-node rule, direct and pinned fallbacks')
        print('PASS four provider tunnels, pinned domain nodes, no recursive queries or policy bypass')
        print('PASS multi-region A/AAAA prioritizes proxies over direct, then follows rule order')

        # One policy for DB-IP, DustinWin and Loyalsoldier. Current is b.
        policy(True, -1, 0, a)
        with running(cli, binary):
            check('www.baidu.com', 'direct', proto='http')
            check('www.google.com', 'second')
            check('a1.mzstatic.com', 'second')  # dw-cn exact vs dw-proxy suffix
            check('www.youtube.com', 'second')  # domain proxy vs both CN IP sets
            check('jp.google.com', 'first')  # explicit JP before dw-proxy fallback
            check(TARGETS['other4.test'], 'second')
            check(TARGETS['cn4.test'], 'direct')
            check(TARGETS['cn6.test'], 'direct')
            if transparent:
                check(TARGETS['cn4.test'], 'direct', proto=None)
            for dest in ['blocked.google.com', 'local.baidu.com']:
                check(dest, None)
            for port in [53, 853]:
                check('www.youtube.com', None, port)
        print('PASS DustinWin domain matches via HTTP/SOCKS, CN addresses, DNS rejection and private guards')

        policy(True, a, b, 0)
        with running(cli, binary):
            # An overlap between the domain libraries and one between
            # proxy domains and CN IPs must both follow the CN proxy.
            check('a1.mzstatic.com', 'second')
            check('www.youtube.com', 'second')
            check('www.baidu.com', 'second')
            check('www.google.com', 'first')
            check(TARGETS['cn4.test'], 'second')
            check(TARGETS['cn6.test'], 'second')
            if transparent:
                check(TARGETS['cn4.test'], 'second', proto=None)
        policy(True, 0, a, b)
        with running(cli, binary):
            check('a1.mzstatic.com', 'first')
            check('www.youtube.com', 'first')  # direct fallback cannot override CN proxy
            check('www.google.com', 'direct')
            check('jp.google.com', 'second')
        request(cli, 'routing', routing=dict(enabled=True, fallback=a, rules=[]))
        with running(cli, binary):
            check('www.baidu.com', 'first')
            check('www.google.com', 'first')
            check(TARGETS['cn4.test'], 'first')
        print('PASS unified CN and fallback targets, source overlaps, explicit region before domain fallback')

        policy(False, a, 0, a)
        with running(cli, binary):
            verify('second', 'second', 'second')
            check('www.baidu.com', 'second')
            check('www.google.com', 'second')
            if transparent:
                check(TARGETS['other4.test'], 'second', TLS_WEB, proto=None)
            config = json.loads((cli.parent/'var/run/bt10-singbox/config.json').read_bytes())
            assert 'rule_set' not in config['route']
        print('PASS disabling regional routing restores global proxy and unloads supplemental files')
        if transparent:
            print('PASS IPv4 TCP TPROXY interception across global, regional and supplemental policies')

        # Specific domains overlap broader suffixes and IPs deliberately.
        # The selected rule decides only the egress; the original IP stays intact.
        names.update({'override.test': TARGETS['other4.test'], 'cdn.override.test': TARGETS['cn4.test'],
                      'proxy.override.test': TARGETS['cn4.test'], 'notoverride.test': TARGETS['other4.test'],
                      'ipfirst.test': TARGETS['jp4.test']})
        RECORDS.update(names)
        custom = [dict(value=value, target=target) for value, target in (
            ('proxy.override.test', -1), ('override.test', 0), (TLS_HOST, 0),
            ('dns.cloudflare.com', 0), ('dns.google', 0), ('doh.opendns.com', 0), ('family.adguard-dns.com', 0), ('google.com', 0),
            ('filtered.test', 0), ('local.test', 0), ('absent.test', -1),
            ('133.11.1.0/24', 0), ('ipfirst.test', -1), ('223.5.5.5', -1),
            ('2400:3200::/48', -1), ('2001:200::1', 0), ('2001:4860:4860::/64', 0))]
        for enabled in (False, True):
            rules = [dict(country='CN', target=0), dict(country='JP', target=a)]
            request(cli, 'routing', routing=dict(enabled=enabled, fallback=-1, rules=rules, custom=custom))
            with running(cli, binary):
                check_tunnel('second')
                check('override.test', 'direct', proto='http')
                check('OVERRIDE.test.', 'direct')
                check('cdn.override.test', 'direct')
                check('proxy.override.test', 'second')
                check('notoverride.test', 'second')
                check('www.google.com', 'direct')
                check('ipfirst.test', 'direct', header='proxy.override.test')
                for name in TARGETS:
                    path = 'direct' if name.startswith('jp') or name == 'other6.test' else 'second'
                    check(name, path)
                    check(TARGETS[name], path, proto='http')
                for blocked in ('filtered.test', 'local.test', 'absent.test'):
                    check(blocked, None)
                for port in (53, 853):
                    check(TARGETS['cn4.test'], None, port)
                    check('cdn.override.test', None, port)
                if transparent:
                    ip = TARGETS['other4.test']
                    check(ip, 'direct', proto=None, header='cdn.OVERRIDE.test')
                    check(TARGETS['jp4.test'], 'second', proto=None, header='proxy.override.test')
                    check(ip, 'second', proto=None, header='www.baidu.com')
                    check(ip, 'direct', TLS_WEB, proto=None)
                    check(TARGETS['jp4.test'], 'direct', proto=None)
                    if quic and not enabled:
                        # Only the hostname can select direct for this IP.
                        # The UDP origin deliberately stays silent; verify
                        # sing-box forwarded the Initial from its own socket.
                        dns.seen.clear()
                        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sink:
                            sink.bind((ip, TLS_WEB))
                            sink.settimeout(2)
                            sp.run([*ns, 'curl', '-q', '--http3-only', '--max-time', '1', '--proxy', '',
                                    '--resolve', f'{TLS_HOST}:{TLS_WEB}:{ip}', f'https://{TLS_HOST}:{TLS_WEB}/'],
                                   capture_output=True, timeout=4)
                            hello, (peer, _) = sink.recvfrom(65535)
                            assert len(hello) >= 1200 and peer == ip and not dns.seen, (peer, dns.seen)
                        print('PASS QUIC Initial routed by SNI, no extra DNS lookup or UDP destination change')
            print('PASS ordered custom rules, IPv4/IPv6, AGH guards and forced DoH in',
                  'regional mode' if enabled else 'global mode')
        if transparent:
            print('PASS HTTP Host and TLS SNI route without rewriting the original TCP destination')

            # Select the exit by an earlier IP rule without waiting for a
            # client preface. Unknown addresses must still inspect Host/SNI.
            ordered = [dict(value='133.11.1.0/24', target=0),
                       dict(value='proxy.override.test', target=-1),
                       dict(value='8.8.8.8', target=0)]
            request(cli, 'routing', routing=dict(enabled=False, fallback=-1, rules=[], custom=ordered))

            class Banner(socketserver.BaseRequestHandler):
                def handle(self):
                    self.request.sendall(b'hello')

            banner_ip = '133.11.1.42'
            sp.run(['ip', 'addr', 'add', banner_ip + '/32', 'dev', 'lo'], check=True)
            fixture(stack, socketserver.ThreadingTCPServer((banner_ip, WEB), Banner))
            client = """
import socket, statistics, sys, time
samples = []
for _ in range(3):
    start = time.monotonic()
    with socket.create_connection((sys.argv[1], int(sys.argv[2])), 3) as s:
        assert s.recv(5, socket.MSG_WAITALL) == b'hello'
        samples.append((time.monotonic() - start) * 1000)
print(round(statistics.median(samples), 2))
"""
            for latency in (False, True):
                with running(cli, binary, latency=latency):
                    config = json.loads((cli.parent/'var/run/bt10-singbox/config.json').read_bytes())
                    rules = config['route']['rules']
                    early, sniff, suffix, late = (next(i for i, rule in enumerate(rules)
                                                       if rule.get(key) == value) for key, value in (
                        ('ip_cidr', '133.11.1.0/24'), ('action', 'sniff'),
                        ('domain_suffix', ['proxy.override.test', 'proxy.override.test.']),
                        ('ip_cidr', '8.8.8.8')))
                    assert (early < sniff if latency else sniff < early) and max(early, sniff) < suffix < late
                    assert rules[sniff]['timeout'] == '300ms'
                    check(TARGETS['jp4.test'], 'direct', proto=None, header='proxy.override.test')
                    check(TARGETS['other4.test'], 'second', proto=None, header='proxy.override.test')
                    median = sp.check_output([*ns, sys.executable, '-B', '-c', client, banner_ip, str(WEB)],
                                             timeout=12, text=True)
                    print('PASS server-first CIDR median ms, latency', latency, float(median))
            print('PASS leading CIDR skips sniff only with low latency, higher-priority domain still wins')

        # Move a domain before the overlapping CIDR and switch the active
        # node. A regional edit from an older page must not drop the list.
        priority = [dict(value='ipfirst.test', target=-1), dict(value='133.11.1.0/24', target=0)]
        request(cli, 'routing', routing=dict(enabled=False, fallback=-1, rules=[], custom=priority))
        request(cli, 'select', id=a)
        active_hosts = {'first.test'}
        policy(True, 0, 0, 0)
        with running(cli, binary):
            check_tunnel('first')
            check('ipfirst.test', 'first')
            check(TARGETS['jp4.test'], 'direct')
        request(cli, 'routing', routing=dict(enabled=True, fallback=0, rules=[], custom=[]))
        with running(cli, binary):
            check('ipfirst.test', 'direct')
            config = json.loads((cli.parent/'var/run/bt10-singbox/config.json').read_bytes())
            assert not any(rule.get('action') == 'sniff' for rule in config['route']['rules'])
        print('PASS custom rule reordering, active node switch, legacy edit and explicit removal')

        # All three regions are pinned. Only the unmatched JP destinations
        # should move when the current profile changes.
        rules = [dict(country='CN', target=a), dict(country='HK', target=b), dict(country='US', target=c)]
        request(cli, 'routing', routing=dict(enabled=True, fallback=-1, rules=rules))
        for node, current in [(a, 'first'), (b, 'second')]:
            if node == b:
                request(cli, 'select', id=node)
                active_hosts = {'exit.test', 'relay.test'}
            saved = request(cli)
            assert saved['active'] == node and saved['routing']['rules'] == rules
            with running(cli, binary):
                check_tunnel(current)
                for path, v4, v6 in [('first', 'cn4.test', 'cn6.test'), ('second', 'hk4.test', 'hk6.test'),
                                     ('third', 'other4.test', 'us6.test'), (current, 'jp4.test', 'jp6.test')]:
                    check_target(v4, path)
                    check_target(v6, path)
        print('PASS separate CN, HK and US nodes stay pinned after switching the current fallback')

        # A failed US node must not leak traffic to direct or to the active
        # fallback. The other regional routes should continue to work.
        with running(cli, binary):
            check('other4.test', 'third')
            third.shutdown()
            third.server_close()
            check_target('other4.test', None)
            check_target('us6.test', None)
            check('cn4.test', 'first')
            check('hk4.test', 'second')
            check('jp4.test', 'second')
        print('PASS offline fixed US node fails closed without affecting CN, HK or fallback')


if __name__ == '__main__':
    if not 2 <= len(sys.argv) <= 4:
        sys.exit('Usage: python3 regions_network.py /path/to/sing-box [geo-directory [feeds-directory]]')
    geo = Path(sys.argv[2]) if len(sys.argv) >= 3 else SOURCE/'geo/rules'
    feeds = Path(sys.argv[3]) if len(sys.argv) >= 4 else SOURCE/'feeds'
    sp.run(['unshare', '-Urn', sys.executable, '-B', '-c',
            'from regions_network import run; import sys; run(*sys.argv[1:])',
            Path(sys.argv[1]).resolve(strict=True), str(os.stat('/proc/self/ns/net').st_ino),
            geo.resolve(strict=True), feeds.resolve(strict=True)], check=True, cwd=HERE)
