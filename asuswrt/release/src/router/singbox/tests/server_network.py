#!/usr/bin/env python3
"""Exercise BT10 server creation, sharing, TLS and routing with two real sing-box peers.

Run python3 -B server_network.py /path/to/sing-box on Linux. Uses the same
prerequisites as regions_network.py, plus openssl. Both sides run in private
network namespaces with no internet route. No keys or traffic leave the test.
"""
from contextlib import ExitStack
from copy import deepcopy
import json
import os
from pathlib import Path
import socket
import socketserver
import ssl
import subprocess as sp
import sys
import tempfile
import time

from proxy import DNS, LAN, PUBLIC, RECORDS, SOURCE, fixture, network
from regions_network import build

HERE = Path(__file__).resolve().parent
NAS = '192.168.50.99'
HANDSHAKE = '93.184.216.35'
HOST = 'handshake.test'
KINDS = ('reality', 'ws', 'hysteria2')


class Destination(socketserver.StreamRequestHandler):
    def handle(self):
        self.server.seen.append(self.client_address)
        self.connection.settimeout(5)
        assert self.rfile.readline(4096).startswith(b'GET ')
        while self.rfile.readline(4096).strip():
            pass
        self.wfile.write(b'HTTP/1.0 200 OK\r\nConnection: close\r\n\r\n' +
                         self.server.server_address[0].encode())


class Handshake(socketserver.BaseRequestHandler):
    """Local TLS 1.3 handshake target for Reality. The transport may close early."""

    def handle(self):
        self.server.seen.append(self.client_address)
        self.request.settimeout(4)
        try:
            with self.server.tls.wrap_socket(self.request, server_side=True) as conn:
                conn.recv(100)
        except OSError:
            pass


def handshake(stack, root):
    cert, key = root/'fixture.crt', root/'fixture.key'
    sp.run(['openssl', 'req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:P-256',
            '-nodes', '-subj', f'/CN={HOST}', '-addext', f'subjectAltName=DNS:{HOST}',
            '-keyout', key, '-out', cert, '-days', '1'], check=True, stderr=sp.PIPE)
    server = fixture(stack, socketserver.ThreadingTCPServer((HANDSHAKE, 443), Handshake))
    server.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.tls.load_cert_chain(cert, key)
    server.tls.set_alpn_protocols(['h2', 'http/1.1'])
    return server


def create(cli, exporter=None):
    revision = 0
    # Simulate a change of LAN between setup and startup. The three real
    # handshakes below must use the new address and the original credentials.
    env = dict(os.environ, LAN='192.168.88.1', WAN='', WAN_IF='')

    def request(action, ident, **params):
        req = dict(action=action, id=ident, srv_revision=revision, **params)
        _, payload = sp.check_output([cli, json.dumps(req)], env=env, text=True, timeout=15).split('\n', 1)
        reply = json.loads(payload)
        assert reply['ok'], (action, ident, reply.get('error'))
        return reply

    ids = {}
    for port, kind in enumerate(KINDS, 41000):
        options = dict(name=kind, type=kind, scope='lan', port=port, enabled=True)
        if kind == 'reality':
            options['sni'] = HOST
        elif kind == 'ws':
            options['path'] = '/test'
        saved = request('srv_save', 0, server=options)
        ids[kind], revision = saved['id'], saved['srv_revision']
    before = {k: request('srv_share', v) for k, v in ids.items()}
    assert all(item['node']['server'] == env['LAN'] for item in before.values())
    env['LAN'] = LAN
    sp.run([cli, 'server_render'], check=True, env=env)
    config = cli.parent/'var/run/bt10-singbox/server/config.json'
    listeners = json.loads(config.read_bytes())['inbounds']
    assert len(listeners) == len(ids)
    assert all(i['listen'] == LAN and i['bind_interface'] == 'br0' for i in listeners)
    nodes = {}
    for kind, ident in ids.items():
        original = before[kind]
        current = request('srv_share', ident)
        node = nodes[kind] = current['node']
        assert node['server'] == LAN
        for key in ('uuid','password'):
            assert node.get(key) == original['node'].get(key)
        if kind == 'reality':
            assert node['tls'] == original['node']['tls']
        else:
            assert current['fingerprint'] != original['fingerprint']
            assert node['tls']['certificate_public_key_sha256'] == original['node']['tls']['certificate_public_key_sha256']
    if exporter:
        nodes = exporter(cli, ids, listeners)
    return config, nodes


def client(root, nodes):
    # One mixed port per shared node and one for each negative control, all
    # confined to client loopback. No direct outbound is available.
    inbounds, outbounds, rules, ports = [], [], [], {}
    for kind, node in nodes.items():
        bad = deepcopy(node)
        if kind == 'ws':
            bad['tls']['certificate_public_key_sha256'] = ['AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=']
        elif kind == 'hysteria2':
            bad['password'] += 'wrong'
        else:
            bad['uuid'] = '12345678-1234-4abc-8234-0123456789ab'
        bad['tag'] = kind+'-invalid'
        for tag, outbound in [(kind, node), (bad['tag'], bad)]:
            port = ports[tag] = 42000+len(ports)
            inbounds.append(dict(type='mixed', tag=tag, listen='127.0.0.1', listen_port=port))
            outbounds.append(outbound)
            rules.append(dict(inbound=tag, action='route', outbound=outbound['tag']))
        inbounds.append(dict(type='direct', tag=kind+'-dns', listen='127.0.0.1',
                             listen_port=ports[kind]+1000, override_address=PUBLIC, override_port=53))
        rules.append(dict(inbound=kind+'-dns', action='route', outbound=node['tag']))
    path = root/'client.json'
    path.write_text(json.dumps(dict(inbounds=inbounds, outbounds=outbounds, route=dict(rules=rules))))
    return path, ports


def start(stack, binary, path, port, ns=()):
    log = stack.enter_context(tempfile.TemporaryFile(mode='w+'))
    proc = stack.enter_context(sp.Popen([*ns, binary, 'run', '-c', path], stdout=log, stderr=sp.STDOUT))
    stack.callback(proc.terminate)
    for _ in range(400):
        if proc.poll() is not None:
            log.seek(0)
            raise RuntimeError(path.name + ' exited: ' + log.read())
        sockets = Path(f'/proc/{proc.pid}/net/tcp').read_text().splitlines()[1:]
        if any(row.split()[1].endswith(f':{port:04X}') and row.split()[3] == '0A' for row in sockets):
            return proc
        time.sleep(.02)
    raise RuntimeError(path.name + ' failed to listen')


def query(port, kind):
    """Address DNS packets to the simulated public server, tunneled through the shared node."""
    target = ('127.0.0.1', int(port)+1000)
    for suffix in ('-tcp', '-udp'):
        label = (kind+suffix).encode()
        packet = (b'\x12\x34\x01\x00\x00\x01' + bytes(6) + bytes([len(label)]) + label +
                  b'\x04test\x00\x00\x01\x00\x01')
        if suffix == '-tcp':
            with socket.create_connection(target, timeout=5) as sock, sock.makefile('rb') as f:
                sock.sendall(len(packet).to_bytes(2, 'big') + packet)
                answer = f.read(int.from_bytes(f.read(2), 'big'))
        else:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.settimeout(5)
                sock.sendto(packet, target)
                answer = sock.recv(2048)
        assert answer[:2] == packet[:2] and answer[-4:] == socket.inet_aton(NAS)


def run(binary, original, exporter=None):
    with ExitStack() as stack:
        ns = network(stack, original)
        sp.run([*ns, 'ip', 'link', 'set', 'lo', 'up'], check=True)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        cli = build(root, binary, SOURCE/'geo/rules', SOURCE/'feeds')
        for addr in (NAS, PUBLIC, HANDSHAKE):
            sp.run(['ip', 'addr', 'add', addr+'/32', 'dev', 'lo'], check=True)
        dns = fixture(stack, socketserver.UDPServer(('127.0.0.1', 53), DNS))
        public_dns = fixture(stack, socketserver.UDPServer((PUBLIC, 53), DNS))
        RECORDS[HOST] = HANDSHAKE
        hello = handshake(stack, root)
        targets = {(host, port): fixture(stack, socketserver.ThreadingTCPServer((host, port), Destination))
                   for host, port in [(LAN, 8080), (NAS, 8181), (PUBLIC, 8181), (PUBLIC, 53),
                                      (PUBLIC, 853), ('127.0.0.1', 8080)]}
        server, nodes = create(cli, exporter)
        peer, ports = client(root, nodes)
        router = start(stack, binary, server, 41000)
        device = start(stack, binary, peer, ports['reality'], ns)

        def visit(tag, host, port, expected):
            for target in targets.values():
                target.seen.clear()
            response = sp.run([*ns, 'curl', '-q', '-fsS', '--max-time', '5', '--noproxy', '',
                               '--proxy', f'socks5h://127.0.0.1:{ports[tag]}', f'http://{host}:{port}/'],
                              capture_output=True, timeout=8)
            seen = [addr for addr, target in targets.items() if target.seen]
            event = tag, host, port, response.returncode, response.stderr, seen, dns.seen
            if expected:
                assert response.returncode == 0 and response.stdout == expected.encode(), event
                assert seen == [(expected, port)], event
            else:
                assert response.returncode != 0 and not seen, event
            assert router.poll() is None and device.poll() is None

        for kind in KINDS:
            label = kind+'.test'
            names = [kind+'-tcp.test', kind+'-udp.test']
            RECORDS[label] = PUBLIC
            RECORDS.update(dict.fromkeys(names, NAS))
            visit(kind, label, 8181, PUBLIC)
            assert (label, 1) in dns.seen
            visit(kind, NAS, 8181, NAS)
            visit(kind, LAN, 8080, LAN)
            visit(kind, '127.0.0.1', 8080, None)
            visit(kind, PUBLIC, 853, None)
            visit(kind, 'filtered.test', 8080, None)
            assert ('filtered.test', 1) in dns.seen
            sp.run([*ns, sys.executable, '-B', '-c',
                    'from server_network import query; import sys; query(*sys.argv[1:])',
                    str(ports[kind]), kind], check=True, cwd=HERE, timeout=8)
            assert all((name, 1) in dns.seen for name in names), dns.seen
            assert not public_dns.seen and not targets[PUBLIC, 53].seen
            visit(kind+'-invalid', PUBLIC, 8181, None)
            print('PASS', kind, 'shared node, LAN, router UI, internet fixture, AGH TCP/UDP DNS, rejected bad credentials')
        assert hello.seen and (HOST, 1) in dns.seen


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit('Usage: python3 server_network.py /path/to/sing-box')
    sp.run(['unshare', '-Urn', sys.executable, '-B', '-c',
            'from server_network import run; import sys; run(*sys.argv[1:])',
            Path(sys.argv[1]).resolve(strict=True), str(os.stat('/proc/self/ns/net').st_ino)],
           check=True, cwd=HERE)
