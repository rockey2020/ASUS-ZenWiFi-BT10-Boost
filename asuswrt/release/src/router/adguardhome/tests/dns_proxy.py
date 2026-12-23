#!/usr/bin/env python3
"""Offline DNS path test. Run with sing-box and AdGuardHome binaries (or QEMU wrappers).

Requires iptables-legacy-restore and the Linux dependencies of singbox/tests/
regions_network.py and adguardhome/tests/doh.py. No external routes or nodes.
"""
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import shlex
import socket
import socketserver
import ssl
import struct
import subprocess as sp
import sys
import tempfile
import threading
import time
from uuid import UUID

import doh
from smoke import ANSWER, LOCAL, PACKAGE, question, udp_ports

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(PACKAGE.parent / 'singbox/tests'))
from regions_network import PORT, SOURCE, build, fixture, network, request, running

USER = UUID('e90dfacb-84ff-4369-8c96-a22cb4bda7ed')


def config(work):
    """Compile the actual rc YAML transformer, with the same input capacity."""
    helper = work / 'transform'
    flags = os.environ.get('JSON_C_FLAGS') or sp.check_output(
        ['pkg-config', '--cflags', '--libs', 'json-c'], text=True)
    sp.run(['cc', '-std=gnu99', '-I', SOURCE, '-I', PACKAGE.parent/'rc',
            f'-DSB_ROOT="{work}"', SOURCE/'config.c', '-x', 'c', '-', '-x', 'none', '-o', helper,
            *shlex.split(flags), '-lssl', '-lcrypto'], input=b'''
#include <stdio.h>
#include <string.h>
#include "config.h"
#include "bt10_doh.h"
int main(int argc, char **argv) {
    if (argc==2 && !strcmp(argv[1],"-nat")) {
        bt10_doh_nat(stdout,0);
        return ferror(stdout);
    }
    char buf[4096] = {0};
    if (!fread(buf,1,sizeof(buf)-1,stdin) || getchar()!=EOF ||
        (sb_dns_mode()!=0 && bt10_doh_upstream_config(buf,sizeof(buf),sb_smart_dns()))) return 1;
    return fputs(buf,stdout)<0;
}
''', check=True)
    template = sp.check_output([helper], input=(PACKAGE/'AdGuardHome.yaml').read_bytes()).decode()
    # Only the loopback API is accessible in this namespace. Never fetch lists.
    template = template.replace("0.0.0.0:17300", "127.0.0.1:17300")
    for section, following in [('users', 'dns'), ('filters', 'filtering')]:
        start = template.index('\n' + section + ':')
        end = template.index('\n' + following + ':', start)
        template = template[:start] + f'\n{section}: []' + template[end:]
    path = work/'AdGuardHome.yaml'
    path.write_text(template.replace('filters_update_interval: 24', 'filters_update_interval: 0'))
    return path


def nat(work, enabled):
    # The unshared user namespace maps both the fixture and AGH to gid 0.
    assert os.getgid() == 0
    rules = sp.check_output([work/'transform', '-nat']) if enabled else b''
    sp.run(['iptables-legacy-restore'], input=b'*nat\n' + rules + b'COMMIT\n',
           env=dict(os.environ, XTABLES_LOCKFILE=str(work/'xtables.lock')), check=True)


def tls_fixture(work):
    key, cert = work/'key.pem', work/'cert.pem'
    names = ','.join('DNS:' + host for host in doh.HOSTS)
    sp.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
            '-keyout', key, '-out', cert, '-subj', '/CN=BT10 test',
            '-addext', 'subjectAltName=' + names], check=True, stderr=sp.DEVNULL)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    tls.sni_callback = lambda sock, host, ctx: setattr(sock, 'sni', host)
    return tls, cert


class StrictDoH(doh.DoH):
    """Reject a high port in HTTP Host, even with correct TLS SNI."""
    def do_GET(self):
        host = self.connection.sni
        assert self.headers['Host'] in (host, host + ':443'), self.headers['Host']
        super().do_GET()


class Proxy(socketserver.BaseRequestHandler):
    """Consume one or two VLESS TCP requests locally, then terminate DoH TLS."""
    def handshake(self):
        # VLESS can include the TLS ClientHello in its first write. Read only
        # the header from the raw socket so wrap_socket gets all TLS bytes.
        def read(size):
            buf = bytearray()
            while len(buf) < size:
                part = self.request.recv(size - len(buf))
                assert part
                buf.extend(part)
            return bytes(buf)

        assert read(17) == b'\x00' + USER.bytes
        assert read(2) == b'\x00\x01'  # no add-ons, TCP
        port = int.from_bytes(read(2), 'big')
        kind = read(1)[0]
        if kind == 2:
            host = read(read(1)[0]).decode('ascii')
        elif kind == 3:
            host = socket.inet_ntop(socket.AF_INET6, read(16))
        else:
            assert kind == 1
            host = socket.inet_ntoa(read(4))
        self.request.sendall(b'\x00\x00')
        return host, port

    def handle(self):
        self.request.settimeout(8)
        peer = self.server
        if peer.down:
            peer.refused += 1
            return
        chain = [self.handshake()]
        if peer.relay:
            chain.append(self.handshake())
        peer.seen.append(chain)
        with peer.tls.wrap_socket(self.request, server_side=True) as conn:
            assert chain[-1] == (conn.sni, 443), chain
            assert conn.sni in doh.HOSTS
            StrictDoH(conn, self.client_address, peer)


@contextmanager
def adguard(binary, work, ca, proxy=False):
    env = dict(os.environ, SSL_CERT_FILE=str(ca), NO_PROXY='*', no_proxy='*')
    env["BT10_AGH_PROXY"] = str(int(proxy))
    cmd = [binary, '-w', work, '-c', config(work), '--no-check-update']
    with tempfile.TemporaryFile(mode='w+') as log, sp.Popen(cmd, env=env, stdout=log, stderr=log) as proc:
        try:
            for _ in range(400):
                if proc.poll() is not None:
                    log.seek(0)
                    raise RuntimeError(log.read())
                if 53 in udp_ports(proc.pid):
                    break
                time.sleep(.05)
            else:
                raise RuntimeError('AdGuard Home not listening')
            yield
            assert proc.poll() is None
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except sp.TimeoutExpired:
                proc.kill()


def ask(name, ok):
    # A new question on each step prevents a cached response from hiding failures.
    doh.NAME = name + '.example.org'
    packet = struct.pack('!6H', 123, 0x0100, 1, 0, 0, 0) + question(doh.NAME)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
        client.settimeout(12)
        client.connect((LOCAL, 53))
        client.send(packet)
        reply = client.recv(4096)
    ident, flags, questions, answers = struct.unpack('!4H', reply[:8])
    assert ident == 123 and flags & 0x8000 and questions == 1
    if ok:
        assert flags & 15 == 0 and answers == 1 and socket.inet_ntoa(reply[-4:]) == ANSWER
    else:
        assert flags & 15 == 2 and not answers, 'expected SERVFAIL'


def monitor(stack, tls):
    """Observe outbound IPv4 and IPv6 bootstrap, DNS and direct DoH attempts."""
    plain, direct = [], []
    for addr in doh.BOOTSTRAPS:
        suffix = '/128' if ':' in addr else '/32'
        sp.run(['ip', 'addr', 'add', addr + suffix, 'dev', 'lo'] +
               (['nodad'] if ':' in addr else []), check=True)
        cls = doh.UDP6 if ':' in addr else socketserver.UDPServer
        doh.serve(stack, cls((addr, 53), doh.Bootstrap), plain)
    # Direct resolution would actually succeed if the proxy leaked requests.
    server = doh.ThreadingHTTPServer((doh.DOH_IP, 443), doh.DoH)
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    doh.serve(stack, server, direct)
    cap = stack.enter_context(socket.socket(socket.AF_PACKET, socket.SOCK_DGRAM, socket.htons(3)))
    cap.settimeout(.1)
    events = []
    stop = threading.Event()

    def read():
        while not stop.is_set():
            try:
                data, meta = cap.recvfrom(2048)
            except socket.timeout:
                continue
            if meta[2] != socket.PACKET_OUTGOING or meta[1] not in (0x0800, 0x86dd):
                continue
            if meta[1] == 0x0800:
                proto, start, addr = data[9], (data[0] & 15)*4, socket.inet_ntoa(data[16:20])
            else:
                proto, start, addr = data[6], 40, socket.inet_ntop(socket.AF_INET6, data[24:40])
            if proto not in (6, 17):
                continue
            port = int.from_bytes(data[start+2:start+4], 'big')
            if port in (53, 443, 853, 17900):
                events.append((addr, port, proto))

    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    stack.callback(thread.join)
    stack.callback(stop.set)
    return events, plain, direct


def test(box, agh, original):
    with ExitStack() as stack:
        network(stack, original)
        work = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        cli = build(work, box, SOURCE/'geo/rules', SOURCE/'feeds')
        tls, cert = tls_fixture(work)
        events, plain, direct = monitor(stack, tls)

        def endpoint(relay):
            s = fixture(stack, socketserver.ThreadingTCPServer((LOCAL, 0), Proxy))
            s.relay, s.tls, s.queries, s.down, s.refused = relay, tls, [], False, 0
            return s

        def add(port, **extra):
            node = dict(type='vless', uuid=str(USER), server=LOCAL, server_port=port)
            return request(cli, 'save', id=0, enabled=True, mode='mixed', port=PORT,
                           outbound=node, **extra)['id']

        first, second = endpoint(False), endpoint(True)
        a = add(first.server_address[1])
        b = add(1080, relay=dict(type='vless', uuid=str(USER), server=LOCAL,
                                 server_port=second.server_address[1]))
        assert a != b and request(cli)['active'] == a
        request(cli, 'routing', routing=dict(enabled=True, fallback=0, rules=[]))
        assert request(cli)['routing']['fallback'] == 0

        with adguard(agh, work, cert, proxy=True):
            nat(work, True)
            info = doh.control('dns_info')
            assert not info['fallback_dns'] and len(info['upstream_dns']) == 3
            assert all(url.startswith('sdns://') for url in info['upstream_dns'])
            assert info['bootstrap_dns'] == ['127.0.0.1:17900']
            with running(cli, box):
                ask('first', True)
                assert (doh.NAME, True) in [(q, do) for _, q, do in first.queries]
                status = doh.control('test_upstream_dns', {key: info[key] for key in
                                                          ('upstream_dns', 'bootstrap_dns')})
                assert len(status) == 3 and set(status.values()) == {'OK'}, status
                assert {tuple(path) for path in first.seen} == {((h, 443),) for h in doh.HOSTS}
                assert not second.seen
                print('PASS all three DoH SNI and standard Host headers, DNSSEC and current proxy despite direct fallback')
                baseline = len(first.seen)
                nat(work, False)
                ask('missing-nat', False)
                assert len(first.seen) == baseline and not plain and not direct
                nat(work, True)
                ask('nat-restored', True)
                assert len(first.seen) > baseline
                print('PASS missing NAT fails locally, reinstalling rules restores proxied DoH')
                first.down = True
                ask('offline', False)
                assert first.refused
                first.down = False
                ask('recovered', True)
            ask('stopped', False)
            print('PASS failed node and missing listener return SERVFAIL, recovered node works')
            baseline = len(first.seen)
            request(cli, 'select', id=b)
            with running(cli, box):
                ask('switched', True)
                assert len(first.seen) == baseline and second.seen
                assert all(path[0] == (LOCAL, 1080) and len(path) == 2 for path in second.seen)
                assert any(q == doh.NAME and do for _, q, do in second.queries)
            print('PASS switch to second node, relay then exit then DoH')
        assert not plain and not direct, (plain, direct)
        # Missing OUTPUT rules can only cause loopback SYNs to the three
        # static stamp addresses, never an external connection.
        dns = [(LOCAL, 53, 17)] * 7
        loop = {(f'127.0.0.{n}', 443, 6) for n in (11, 12, 13)}
        assert [event for event in events if event not in loop] == dns, events
        assert loop <= set(events), events
        print('PASS only seven client questions, no extra 53/853, bootstrap or direct 443')
        request(cli, 'stop')
        with adguard(agh, work, cert):
            info = doh.control('dns_info')
            assert info['bootstrap_dns'] == doh.BOOTSTRAPS
            assert info['upstream_dns'] == [f'https://{h}/dns-query' for h in doh.HOSTS]
            ask('direct', True)
            assert plain and all(name in doh.HOSTS for _, name in plain)
            assert any(name == doh.NAME and do for _, name, do in direct)
        print('PASS explicit disable restores stock bootstrap and direct verified DoH')


if __name__ == '__main__':
    if len(sys.argv) != 3 or not __debug__:
        sys.exit('Usage: python3 -B dns_proxy.py /path/to/sing-box /path/to/AdGuardHome')
    sp.run(['unshare', '-Urn', sys.executable, '-B', '-c',
            'from dns_proxy import test; import sys; test(*sys.argv[1:])',
            Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True),
            str(os.stat('/proc/self/ns/net').st_ino)], check=True, cwd=HERE)
