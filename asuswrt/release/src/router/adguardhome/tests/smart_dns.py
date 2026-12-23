#!/usr/bin/env python3
"""Exercise AGH -> sing-box DNS policy -> real TLS via isolated local fixtures.

Run like dns_proxy.py with the sing-box and AdGuard Home binaries or wrappers.
Every public address in this test belongs to an isolated network namespace.
"""
from contextlib import ExitStack
import http.client
import json
import os
from pathlib import Path
import socket
import socketserver
import struct
import subprocess as sp
import sys
import tempfile
import time

import doh
from dns_proxy import (ANSWER, HERE, LOCAL, PORT, SOURCE, USER, Proxy, adguard,
                       build, fixture, monitor, network, request, running, tls_fixture)
from managed import api as adguard_api
from smoke import question, resolve

HOSTS = dict(zip(doh.BOOTSTRAPS[::2], doh.HOSTS))
CN = {'223.5.5.5': 'dns.alidns.com', '1.12.12.12': 'doh.pub'}
HOSTS.update(CN)
DOMESTIC = [dict(host='domestic.example.net', ip='114.114.114.114', path='/region/cn')]
INTERNATIONAL = [dict(host='primary.example.net', ip='2620:fe::fe', path='/family/first'),
                 dict(host='secondary.example.net', ip='9.9.9.9'),
                 dict(host='third.example.net', ip='149.112.112.112', path='/Third')]
HOSTS.update({p['ip']: p['host'] for p in DOMESTIC + INTERNATIONAL})
PATHS = {p['host']: p['path'] for p in DOMESTIC + INTERNATIONAL if 'path' in p}


class HTTP6(doh.ThreadingHTTPServer):
    address_family = socket.AF_INET6


class Provider(doh.DoH):
    """Serve the DNS payload and verify TLS identity, DNSSEC and outbound path."""
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        host = self.headers['Host']
        assert host == self.connection.sni and self.path == PATHS.get(host, '/dns-query')
        if self.server.server_address[1] == 443:  # direct, outside the VLESS fixture
            assert host == HOSTS[self.server.server_address[0]]
        assert self.headers['Content-Type'] == 'application/dns-message'
        wire = self.rfile.read(int(self.headers['Content-Length']))
        name, end = doh.decode(wire)
        opt = wire[end:]
        assert len(opt) >= 11 and opt[7] & 0x80, 'lost DNSSEC OK bit'
        self.server.seen.append((host, name))
        if name.startswith('stall.') and host in doh.HOSTS[:2]:
            # The selected exit is healthy, but two default DoH providers
            # accept a TLS connection and never answer within their budget.
            time.sleep(2.2)
            self.close_connection = True
            return
        nx = name.startswith('nxdomain.')
        if name.startswith('nxdomain.race.'):
            nx = host == doh.HOSTS[1]
        slow = name.startswith(('nxdomain.race.', 'retry.')) and host == doh.HOSTS[2]
        failed = host in self.server.broken
        if slow:
            time.sleep(.6)
        reply = doh.response(wire, end, ANSWER)
        if failed or nx:
            flags = 0x8183 if nx else 0x8182
            reply = reply[:2] + struct.pack('!5H', flags, 1, 0, 0, 0) + wire[12:end]
        self.send_response(200)
        self.send_header('Content-Type', 'application/dns-message')
        self.send_header('Content-Length', str(len(reply)))
        try:
            self.end_headers()
            self.wfile.write(reply)
        except (BrokenPipeError, ConnectionResetError):
            # The resolver cancels its losing HTTPS request on NXDOMAIN.
            if not (slow and name.startswith('nxdomain.race.')):
                raise
            self.close_connection = True


class Exit(Proxy):
    def handle(self):
        address, port = self.handshake()
        assert port == 443 and address in HOSTS
        if self.server.down:
            self.server.refused += 1
            return
        with self.server.tls.wrap_socket(self.request, server_side=True) as conn:
            if conn.sni:  # the initial HTTP/2 negotiation can retry with HTTP/1
                assert conn.sni == HOSTS[address]
            Provider(conn, self.client_address, self.server)


def query(name, ok=True):
    packet = struct.pack('!6H', 123, 0x0100, 1, 0, 0, 0) + question(name)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
        client.settimeout(14)
        client.connect((LOCAL, 53))
        client.send(packet)
        reply = client.recv(4096)
    _, flags, _, answers = struct.unpack('!4H', reply[:8])
    if name.startswith('nxdomain.'):
        assert flags & 15 == 3 and not answers
    elif ok:
        assert flags & 15 == 0 and answers and socket.inet_aton(ANSWER) in reply, (name, reply)
    else:
        assert flags & 15 == 2 and not answers, (name, reply)


def test(box, agh, original):
    with ExitStack() as stack:
        network(stack, original)
        work = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        cli = build(work, box, SOURCE/'geo/rules', SOURCE/'feeds')
        doh.HOSTS[:] = HOSTS.values()
        tls, cert = tls_fixture(work)
        os.environ['SSL_CERT_FILE'] = str(cert)
        _, plain, stock = monitor(stack, tls)
        direct, direct_broken = [], set()
        for ip in HOSTS:
            ipv6 = ':' in ip
            if ip not in doh.BOOTSTRAPS:
                sp.run(['ip', 'address', 'add', ip + ('/128' if ipv6 else '/32'), 'dev', 'lo']
                       + (['nodad'] if ipv6 else []), check=True)
            server = (HTTP6 if ipv6 else doh.ThreadingHTTPServer)((ip, 443), Provider)
            server.socket = tls.wrap_socket(server.socket, server_side=True)
            fixture(stack, server)
            server.seen, server.broken = direct, direct_broken

        def endpoint():
            peer = fixture(stack, socketserver.ThreadingTCPServer((LOCAL, 0), Exit))
            peer.tls, peer.down, peer.refused, peer.broken = tls, False, 0, set()
            node = dict(type='vless', uuid=str(USER), server=LOCAL, server_port=peer.server_address[1])
            peer.id = request(cli, 'save', id=0, enabled=True, mode='mixed', port=PORT, outbound=node)['id']
            return peer

        primary, fixed = endpoint(), endpoint()
        groups = [primary.seen, fixed.seen, direct]

        def check(name, expected, *, failure=False):
            for events in groups:
                events.clear()
            query(name, expected is not None and not failure)
            assert all(not rows for rows in groups if rows is not expected), (name, groups)
            if expected is not None:
                assert expected and all(q == name for _, q in expected), (name, groups)
            assert not plain and not stock

        policy = dict(enabled=True, fallback=0, rules=[
            dict(country='CN', target=0), dict(country='HK', target=fixed.id),
            dict(country='US', target=fixed.id)],
            custom=[dict(value='exception.example.hk', target=-1),
                    dict(value='pinned.example.org', target=fixed.id),
                    dict(value='direct.example.org', target=0)])
        request(cli, 'routing', routing=dict(policy, dns='auto'))
        config_path = work/'var/run/bt10-singbox/config.json'

        def deadlines(tag):
            config = json.loads(config_path.read_bytes())
            return {r['server']: r['timeout'] for r in config['dns']['rules']
                    if r.get('server', '').startswith('dns-' + tag + '-')}

        for latency in (False, True):
            with running(cli, box, latency=latency), adguard(agh, work, cert, proxy=True):
                assert deadlines('cn') == {'dns-cn-0': '2s', 'dns-cn-1': '2s'}
                prefix = f'proxy-{fixed.id}'
                assert deadlines(prefix) == {f'dns-{prefix}-{i}': '2s' for i in range(3)}
                rules = json.loads(config_path.read_bytes())['dns']['rules']
                assert any(r.get('race') for r in rules) == latency
                assert any(r.get('speculative') for r in rules) == latency
                start = time.monotonic()
                check('stall.example.hk', fixed.seen)
                elapsed = time.monotonic() - start
                assert fixed.seen[0][0] == doh.HOSTS[0] and fixed.seen[-1][0] in doh.HOSTS[1:3], groups
                assert any(h == doh.HOSTS[2] for h, _ in fixed.seen)
                print('PASS same-exit DNS timeout recovery, latency', latency, round(elapsed, 3))
                check('nxdomain.example.hk', fixed.seen)
                assert len(fixed.seen) == 1
                fixed.broken.add(doh.HOSTS[0])
                check('nxdomain.race.example.hk', fixed.seen)
                assert any(h == doh.HOSTS[1] for h, _ in fixed.seen)
                fixed.broken.update(doh.HOSTS[:3])
                check('exhausted.example.hk', fixed.seen, failure=True)
                assert {h for h, _ in fixed.seen} == set(doh.HOSTS[:3]), groups
                fixed.broken.clear()
                check('recovered.example.hk', fixed.seen)
                assert fixed.seen == [(doh.HOSTS[0], 'recovered.example.hk')]
                print('PASS terminal NXDOMAIN, isolated failure and recovery, latency', latency)
        with running(cli, box), adguard(agh, work, cert, proxy=True):
            info = doh.control('dns_info')
            assert info['upstream_dns'] == ['tcp://127.0.0.1:17895'] and not info['fallback_dns']
            check('first.example.hk', fixed.seen)
            check('second.example.us', fixed.seen)
            check('cached.example.hk', fixed.seen)
            query('cached.example.hk')
            assert len(fixed.seen) == 1, 'AGH cache bypassed'
            check('nxdomain.example.hk', fixed.seen)
            assert len(fixed.seen) == 1, 'NXDOMAIN should not trigger another provider'
            check('exception.example.hk', primary.seen)
            check('vid.pinned.example.org', fixed.seen)
            check('unknown.example.org', primary.seen)
            check('direct.example.org', direct)
            check('third.example.com.cn', direct)
            assert direct[-1][0] in CN.values()
            check('www.baidu.com', direct)
            assert direct[-1][0] in CN.values()
            print('PASS domain exceptions, fixed HK/US exits, direct .cn and CN feed, protected unknowns')
            fixed.broken.update(doh.HOSTS[:2])
            check('retry.example.hk', fixed.seen)
            assert {h for h, _ in fixed.seen} == set(doh.HOSTS[:3]), groups
            print('PASS failed providers retry on the same egress with TLS and DNSSEC intact')
            fixed.broken.clear()
            api = json.loads((work/'var/run/bt10-singbox/config.json').read_bytes())['experimental']['clash_api']

            def select(exit_id):
                conn = http.client.HTTPConnection(api['external_controller'], timeout=5)
                try:
                    conn.request('PUT', '/proxies/proxy', json.dumps({'name': 'line-' + str(exit_id)}),
                                 {'Authorization': 'Bearer ' + api['secret'], 'Content-Type': 'application/json'})
                    assert conn.getresponse().status in (200, 204)
                finally:
                    conn.close()

            select(fixed.id)
            check('switched.example.org', fixed.seen)
            select(primary.id)
            check('restored.example.org', primary.seen)
            print('PASS live selector changes cannot reuse a previous egress DoH connection')
            select(fixed.id)
            primary.down = True
            select(primary.id)
            check('fail.example.org', None)
            assert primary.refused
            check('live.example.hk', fixed.seen)
            check('live.example.cn', direct)
            print('PASS offline primary isolates failures with no bootstrap or direct fallback')
            primary.down = False
        request(cli, 'routing', routing=dict(policy, fallback=fixed.id))
        with running(cli, box), adguard(agh, work, cert, proxy=True):
            check('fallback.example.org', fixed.seen)
        print('PASS unknown domains follow a pinned default and NXDOMAIN is final')
        request(cli, 'routing', routing=dict(policy, dns='direct'))
        with running(cli, box), adguard(agh, work, cert, proxy=True):
            check('direct-mode.example.hk', direct)
        request(cli, 'routing', routing=dict(policy, dns='proxy'))
        with running(cli, box), adguard(agh, work, cert, proxy=True):
            assert all(url.startswith('sdns://') for url in doh.control('dns_info')['upstream_dns'])
        print('PASS explicit direct DNS and legacy stamped all-proxy DNS modes')

        # Keep the stock DoH and plaintext listeners live so any fallback to
        # a built-in service is observable even when custom services fail.
        providers = {'cn': DOMESTIC, 'global': INTERNATIONAL}
        names = [p['host'] for p in INTERNATIONAL]
        request(cli, 'routing', routing=dict(policy, dns='auto', doh=providers))
        with running(cli, box), adguard(agh, work, cert, proxy=True):
            assert set(deadlines('cn').values()) == set(deadlines('proxy').values()) == {'2s'}
            assert not any(r.get('race') or r.get('speculative')
                           for r in json.loads(config_path.read_bytes())['dns']['rules'])
            adguard_api('/control/filtering/set_rules', {'rules': ['||blocked.example.hk^']})
            for events in groups:
                events.clear()
            assert resolve(LOCAL, 53, False, 'blocked.example.hk') == '0.0.0.0'
            assert not any(groups) and not plain and not stock
            check('domestic.example.cn', direct)
            assert direct == [(DOMESTIC[0]['host'], 'domestic.example.cn')]
            direct_broken.add(DOMESTIC[0]['host'])
            check('failed.example.cn', direct, failure=True)
            assert direct == [(DOMESTIC[0]['host'], 'failed.example.cn')]
            direct_broken.clear()
            check('custom.example.hk', fixed.seen)
            assert fixed.seen == [(names[0], 'custom.example.hk')]
            check('direct.example.org', direct)
            assert direct == [(names[0], 'direct.example.org')]
            fixed.broken.update(names[:2])
            check('ordered.example.hk', fixed.seen)
            assert [host for host, _ in fixed.seen] == names, groups
            fixed.broken.add(names[2])
            check('exhausted.example.hk', fixed.seen, failure=True)
            assert [host for host, _ in fixed.seen] == names, groups
            fixed.broken.clear()
            check('nxdomain.custom.example.hk', fixed.seen)
            assert len(fixed.seen) == 1
        print('PASS custom DoH TLS, paths, IPv6, filtering, ordered retries and no implicit fallback')

        request(cli, 'stop')
        with adguard(agh, work, cert):
            info = doh.control('dns_info')
            assert info['upstream_dns'] == [f'https://{h}/dns-query' for h in doh.HOSTS[:3]]
            assert info['bootstrap_dns'] == doh.BOOTSTRAPS
            query(doh.NAME)
            assert plain and all(name in doh.HOSTS[:3] for _, name in plain)
            assert stock and all(host in doh.HOSTS[:3] for host, _, _ in stock)
        plain.clear()
        stock.clear()
        request(cli, 'start')
        print('PASS client stop restores independent AdGuard Home upstreams')

        # Older clients send no DoH field. Changing modes must preserve
        # custom providers, even without active region or domain rules.
        for mode, enabled, expected in [('proxy', True, primary.seen),
                                        ('auto', False, primary.seen),
                                        ('direct', True, direct)]:
            name = mode + '.example.cn'
            request(cli, 'routing', routing=dict(policy, dns=mode, enabled=enabled, custom=[]))
            with running(cli, box), adguard(agh, work, cert, proxy=True):
                check(name, expected)
                assert expected == [(names[0], name)], groups
        print('PASS all-proxy, global and all-direct DNS honor custom international providers')
        request(cli, 'routing', routing=dict(policy, dns='auto', doh={'cn': DOMESTIC}))
        with running(cli, box), adguard(agh, work, cert, proxy=True):
            check('partial.example.hk', fixed.seen)
            assert fixed.seen == [(doh.HOSTS[0], 'partial.example.hk')]
            check('partial.example.cn', direct)
            assert direct == [(DOMESTIC[0]['host'], 'partial.example.cn')]
        request(cli, 'routing', routing=dict(policy, dns='auto', doh={}))
        with running(cli, box), adguard(agh, work, cert, proxy=True):
            check('reset.example.cn', direct)
            assert direct == [(CN['223.5.5.5'], 'reset.example.cn')]
        print('PASS independent provider reset and full return to built-in DoH')
        profile = work / 'jffs/bt10-singbox/profile.json'
        saved = json.loads(profile.read_text())
        # Before R33 only the active pair was pinned. A fixed node cannot
        # resolve its hostname via a DNS path that first needs that node.
        for target in ({'server': 'legacy.example.hk'}, {'network': 'udp'}):
            restored = json.loads(json.dumps(saved))
            second = next(node for node in restored['nodes'] if node['id'] == fixed.id)
            second['outbound'].update(target)
            profile.write_text(json.dumps(restored))
            with running(cli, box), adguard(agh, work, cert, proxy=True):
                check('legacy.example.hk', primary.seen)
        print('PASS unpinned legacy and UDP-only exits use a non-recursive protected DNS path')


if __name__ == '__main__':
    if len(sys.argv) != 3 or not __debug__:
        sys.exit('Usage: python3 -B smart_dns.py /path/to/sing-box /path/to/AdGuardHome')
    sp.run(['unshare', '-Urn', sys.executable, '-B', '-c',
            'from smart_dns import test; import sys; test(*sys.argv[1:])',
            Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True),
            str(os.stat('/proc/self/ns/net').st_ino)], check=True, cwd=HERE)
