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

import doh
from dns_proxy import (ANSWER, HERE, LOCAL, PORT, SOURCE, USER, Proxy, adguard,
                       build, fixture, monitor, network, request, running, tls_fixture)
from smoke import question

HOSTS = dict(zip(doh.BOOTSTRAPS[::2], doh.HOSTS))
CN = {'223.5.5.5': 'dns.alidns.com', '1.12.12.12': 'doh.pub'}
HOSTS.update(CN)


class Provider(doh.DoH):
    """Serve the DNS payload and verify TLS identity, DNSSEC and outbound path."""
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        host = self.headers['Host']
        assert host == self.connection.sni and self.path == '/dns-query'
        assert self.headers['Content-Type'] == 'application/dns-message'
        wire = self.rfile.read(int(self.headers['Content-Length']))
        name, end = doh.decode(wire)
        opt = wire[end:]
        assert len(opt) >= 11 and opt[7] & 0x80, 'lost DNSSEC OK bit'
        self.server.seen.append((host, name))
        reply = doh.response(wire, end, ANSWER)
        if host in self.server.broken or name.startswith('nxdomain.'):
            flags = 0x8183 if name.startswith('nxdomain.') else 0x8182
            reply = reply[:2] + struct.pack('!5H', flags, 1, 0, 0, 0) + wire[12:end]
        self.send_response(200)
        self.send_header('Content-Type', 'application/dns-message')
        self.send_header('Content-Length', str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)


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
        doh.HOSTS.extend(CN.values())
        tls, cert = tls_fixture(work)
        os.environ['SSL_CERT_FILE'] = str(cert)
        _, plain, unused = monitor(stack, tls)
        direct = []
        for ip in HOSTS:
            if ip in CN:
                sp.run(['ip', 'address', 'add', ip + '/32', 'dev', 'lo'], check=True)
            server = doh.ThreadingHTTPServer((ip, 443), Provider)
            server.socket = tls.wrap_socket(server.socket, server_side=True)
            fixture(stack, server)
            server.seen, server.broken = direct, set()

        def endpoint():
            peer = fixture(stack, socketserver.ThreadingTCPServer((LOCAL, 0), Exit))
            peer.tls, peer.down, peer.refused, peer.broken = tls, False, 0, set()
            node = dict(type='vless', uuid=str(USER), server=LOCAL, server_port=peer.server_address[1])
            peer.id = request(cli, 'save', id=0, enabled=True, mode='mixed', port=PORT, outbound=node)['id']
            return peer

        primary, fixed = endpoint(), endpoint()
        groups = [primary.seen, fixed.seen, direct]

        def check(name, expected):
            for events in groups:
                events.clear()
            query(name, expected is not None)
            assert all(not rows for rows in groups if rows is not expected), (name, groups)
            if expected is not None:
                assert expected and all(q == name for _, q in expected), (name, groups)
            assert not plain and not unused

        policy = dict(enabled=True, fallback=0, rules=[
            dict(country='CN', target=0), dict(country='HK', target=fixed.id),
            dict(country='US', target=fixed.id)],
            custom=[dict(value='exception.example.hk', target=-1),
                    dict(value='pinned.example.org', target=fixed.id),
                    dict(value='direct.example.org', target=0)])
        request(cli, 'routing', routing=dict(policy, dns='auto'))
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
        request(cli, 'routing', routing=dict(policy, dns='auto'))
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
