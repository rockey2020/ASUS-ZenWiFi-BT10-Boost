#!/usr/bin/env python3
"""Test the real mixed proxy against local DNS and SOCKS5 fixtures.

Run python3 proxy.py /path/to/native/sing-box on Linux with unshare, nsenter,
iproute2, curl, a C compiler and json-c. JSON_C_FLAGS overrides pkg-config.
"""
from contextlib import ExitStack
import ipaddress
import json
import os
from pathlib import Path
import shlex
import socketserver
import struct
import subprocess as sp
import sys
import tempfile
import threading
import time

SOURCE = Path(__file__).resolve().parents[1]
LAN = '192.168.50.1'
PORT = 7890
PUBLIC = '93.184.216.34'
RECORDS = {
    'upstream.test': '127.0.0.1',
    'allowed.test': PUBLIC,
    'filtered.test': '0.0.0.0',
    'local.test': LAN,
    'loopback.test': '127.0.0.1',
    'unspecified.test': '::',
    'private6.test': 'fd00::5',
}


def render(work, binary, upstream_port):
    (work / 'jffs').mkdir()
    (work / 'var/run').mkdir(parents=True)
    flags = os.environ.get('JSON_C_FLAGS') or sp.check_output(
        ['pkg-config', '--cflags', '--libs', 'json-c'], text=True)
    cli = work / 'profile'
    sp.run(['cc', '-std=gnu99', f'-DSB_ROOT="{work}"', f'-DSB_BINARY="{binary}"',
            '-DSB_TEST_LOOPBACK_DNS', '-include', SOURCE / 'tests/mock_entry.h',
            SOURCE / 'tests/config.c', SOURCE / 'config.c', *shlex.split(flags),
            "-lssl", "-lcrypto", "-lresolv", '-o', cli],
           check=True)
    payload = dict(enabled=False, mode='mixed', port=PORT,
                   outbound=dict(type='socks', server='upstream.test',
                                 server_port=upstream_port, version='5'))
    # Simulate an existing SOCKS profile upgraded to the two-protocol editor.
    profile = work/'jffs/bt10-singbox/profile.json'
    profile.parent.mkdir(mode=0o700)
    profile.write_text(json.dumps(payload))
    profile.chmod(0o600)
    event, response = sp.check_output([cli, json.dumps(dict(action='start'))], text=True).split('\n', 1)
    assert event == '1' and json.loads(response)['ok'], response
    sp.run([cli, 'render'], check=True)
    config = work / 'var/run/bt10-singbox/config.json'
    rendered = json.loads(config.read_bytes())
    inbound, = [item for item in rendered['inbounds'] if item['type'] == 'mixed']
    assert rendered['dns']['servers'][1]['predefined'] == {'upstream.test': ['127.0.0.1']}
    assert (inbound['type'], inbound['listen'], inbound['listen_port'],
            inbound['bind_interface']) == ('mixed', LAN, PORT, 'br0')
    return config


class DNS(socketserver.BaseRequestHandler):
    """Minimal UDP A/AAAA responder. Unknown labels return NXDOMAIN."""

    def handle(self):
        buf, sock = self.request
        i, labels = 12, []
        while buf[i]:
            size = buf[i]
            labels.append(buf[i+1:i+1+size].decode('ascii'))
            i += 1 + size
        name = '.'.join(labels).lower()
        kind = struct.unpack_from('!H', buf, i+1)[0]
        self.server.seen.append((name, kind))
        flags, answer = 0x8183, b''
        if name in RECORDS:
            flags = 0x8180
            addr = ipaddress.ip_address(RECORDS[name])
            if kind == (1 if addr.version == 4 else 28):
                answer = struct.pack('!HHHIH', 0xc00c, kind, 1, 30, len(addr.packed)) + addr.packed
        header = buf[:2] + struct.pack('!HHHHH', flags, 1, int(bool(answer)), 0, 0)
        sock.sendto(header + buf[12:i+5] + answer, self.client_address)


class SOCKS(socketserver.StreamRequestHandler):
    """Act as the destination for every CONNECT. Never dial the requested address."""

    def handle(self):
        self.connection.settimeout(4)
        read = self.rfile.read
        version, count = read(2)
        assert version == 5 and 0 in read(count)
        self.wfile.write(b'\x05\x00')
        assert read(3) == b'\x05\x01\x00'
        kind = read(1)[0]
        if kind == 3:
            host = read(read(1)[0]).decode('ascii')
        else:
            host = str(ipaddress.ip_address(read({1: 4, 4: 16}[kind])))
        port = int.from_bytes(read(2), 'big')
        self.server.seen.append((host, port))
        self.wfile.write(b'\x05\x00\x00\x01' + bytes(6))
        assert self.rfile.readline(4096).startswith(b'GET ')
        while self.rfile.readline(4096).strip():
            pass
        self.wfile.write(b'HTTP/1.1 200 OK\r\nContent-Length: 4\r\nConnection: close\r\n\r\nPASS')


def fixture(stack, server):
    stack.enter_context(server)
    server.seen = []
    threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
    stack.callback(server.shutdown)
    return server


def network(stack, original):
    # The test uses an isolated veth pair with no internet route on either side.
    if str(os.stat('/proc/self/ns/net').st_ino) == original:
        raise RuntimeError('network namespace was not isolated')
    sp.run(['ip', 'link', 'set', 'lo', 'up'], check=True)
    # Keep the peer alive for the entire test, even on slow ARM emulation.
    # If the test exits unexpectedly, closing its pipe also releases the peer.
    peer = stack.enter_context(sp.Popen(['unshare', '-n', 'cat'], stdin=sp.PIPE))
    stack.callback(peer.terminate)
    for _ in range(100):
        if os.stat(f'/proc/{peer.pid}/ns/net').st_ino != os.stat('/proc/self/ns/net').st_ino:
            break
        time.sleep(.01)
    else:
        raise RuntimeError('could not create isolated client namespace')
    ns = ['nsenter', '-t', str(peer.pid), '-n']
    sp.run(['ip', 'link', 'add', 'br0', 'type', 'veth', 'peer', 'name', 'client',
            'netns', str(peer.pid)], check=True)
    for prefix, name, ip in [([], 'br0', LAN), (ns, 'client', '192.168.50.2')]:
        sp.run([*prefix, 'ip', 'addr', 'add', ip + '/24', 'dev', name], check=True)
        sp.run([*prefix, 'ip', 'link', 'set', name, 'up'], check=True)
    return ns


def test(binary, original):
    with ExitStack() as stack:
        ns = network(stack, original)
        work = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        dns = fixture(stack, socketserver.UDPServer(('127.0.0.1', 53), DNS))
        upstream = fixture(stack, socketserver.ThreadingTCPServer(('127.0.0.1', 0), SOCKS))
        config = render(work, binary, upstream.server_address[1])
        assert ('upstream.test', 1) in dns.seen, dns.seen
        dns.seen.clear()
        del RECORDS['upstream.test']  # Active connections must use the pinned address.
        # Expected NXDOMAINs and the absence of a default route generate error logs.
        logs = stack.enter_context(tempfile.TemporaryFile(mode='w+'))
        process = stack.enter_context(sp.Popen([binary, 'run', '-c', config], cwd=work,
                                               stdout=logs, stderr=sp.STDOUT))
        stack.callback(process.terminate)
        for _ in range(500):
            if process.poll() is not None:
                logs.seek(0)
                raise RuntimeError('sing-box exited before accepting requests: ' + logs.read())
            if f':{PORT:04X} ' in Path('/proc/net/tcp').read_text():
                break
            time.sleep(.01)
        else:
            raise RuntimeError('mixed listener did not start')

        def request(proto, host, port, allowed):
            baseline = len(upstream.seen)
            start = len(dns.seen)
            response = sp.run([*ns, 'curl', '-q', '-fsS', '--max-time', '4', '--noproxy', '',
                               '--proxy', f'{proto}://{LAN}:{PORT}', f'http://{host}:{port}/'],
                              capture_output=True, timeout=6)
            received = upstream.seen[baseline:]
            lookups = dns.seen[start:]
            if host.endswith('.test') and port not in (53, 853):
                assert any(q[0] == host for q in lookups), (host, lookups)
            event = (proto, host, port, response.returncode, response.stderr, received, lookups)
            if allowed:
                assert response.returncode == 0 and response.stdout == b'PASS', event
                assert received == [(PUBLIC, port)], event
            else:
                assert response.returncode not in (0, 28) and not received, event
            assert process.poll() is None, event

        for proto in ('http', 'socks5h'):
            request(proto, 'allowed.test', 80, True)
            for host in ('filtered.test', 'nxdomain.test', 'local.test', 'loopback.test',
                         'unspecified.test', 'private6.test', LAN, '127.0.0.1', '[::1]'):
                request(proto, host, 80, False)
            for port in (53, 853):
                request(proto, PUBLIC, port, False)
                request(proto, 'allowed.test', port, False)
            request(proto, PUBLIC, 8080, True)
            assert not any(q[0] == 'upstream.test' for q in dns.seen), dns.seen
            print('PASS', proto, 'forwarding, pinned node, AGH destination DNS, blocked domains,'
                  ' private IPs and ports 53/853')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit('Usage: python3 proxy.py /path/to/native/sing-box')
    sp.run(['unshare', '-Urn', sys.executable, '-B', '-c',
            'from proxy import test; import sys; test(*sys.argv[1:])',
            Path(sys.argv[1]).resolve(strict=True), str(os.stat('/proc/self/ns/net').st_ino)],
           check=True, cwd=Path(__file__).resolve().parent)
