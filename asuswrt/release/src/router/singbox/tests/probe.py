#!/usr/bin/env python3
"""End-to-end connection test in a disposable network namespace.

Run python3 probe.py /path/to/sing-box. Requires a C compiler, OpenSSL
(headers and command line), json-c, unshare, iproute2 and Python 3.
No real node or public service is contacted.
"""
from contextlib import ExitStack
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import shlex
import socketserver
import ssl
import subprocess as sp
import sys
import tempfile
import time

from proxy import DNS, RECORDS, fixture

HERE = Path(__file__).resolve().parent
DEST = 'www.gstatic.com'
PUBLIC = '93.184.216.34'
EXIT = '93.184.216.35'


class Relay(socketserver.StreamRequestHandler):
    """Emulate one or two SOCKS5 hops, followed by the TLS origin."""
    def handshake(self):
        read = self.rfile.read
        version, count = read(2)
        assert version == 5 and 0 in read(count)
        self.wfile.write(b'\x05\x00')
        assert read(3) == b'\x05\x01\x00'
        kind = read(1)[0]
        if kind == 3:
            host = read(read(1)[0]).decode('ascii')
        else:
            host = str(ipaddress.ip_address(read({1:4,4:16}[kind])))
        self.server.seen.append((host, int.from_bytes(read(2),'big')))
        self.wfile.write(b'\x05\x00\x00\x01'+bytes(6))

    def handle(self):
        self.connection.settimeout(10)
        self.handshake()
        if self.server.double:
            self.handshake()
        if self.server.status == 'stall':
            self.rfile.read(4096)
            return
        try:
            with self.server.ctx.wrap_socket(self.connection,server_side=True) as origin:
                req = b''
                while b'\r\n\r\n' not in req:
                    part = origin.recv(2048)
                    if not part:
                        return
                    req += part
                self.server.seen.append(req)
                origin.sendall(b'HTTP/1.1 ')
                origin.sendall(self.server.status.encode()+b' Probe\r\nContent-Length: 0\r\n\r\n')
        except ssl.SSLError:
            # Tests deliberately reject untrusted and mismatched certificates.
            return


def server_certs(work):
    trust = work/'trusted.pem'
    contexts = {}
    for key,name in [('good',DEST), ('wrong','other.test'), ('untrusted',DEST)]:
        cert = work/(key+'.pem')
        private = work/(key+'.key')
        sp.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1',
                '-subj','/CN='+name,'-addext','subjectAltName=DNS:'+name,
                '-keyout',private,'-out',cert],check=True,stderr=sp.DEVNULL)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert,private)
        contexts[key] = ctx
    trust.write_bytes((work/'good.pem').read_bytes()+(work/'wrong.pem').read_bytes())
    return trust, contexts


def run(binary, original):
    assert str(os.stat('/proc/self/ns/net').st_ino) != original
    sp.run(['ip','link','set','lo','up'],check=True)
    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        (root/'var/run').mkdir(parents=True)
        (root/'jffs').mkdir()
        run_dir = root/'var/run/bt10-singbox'
        ca,contexts = server_certs(root)
        RECORDS.update({DEST:PUBLIC,'exit.test':EXIT,'relay.test':'127.0.0.1'})
        dns = fixture(stack,socketserver.UDPServer(('127.0.0.1',53), DNS))
        proxy = fixture(stack,socketserver.ThreadingTCPServer(('127.0.0.1',0), Relay))
        flags = os.environ.get('JSON_C_FLAGS') or sp.check_output(
            ['pkg-config','--cflags','--libs','json-c'],text=True)
        cli = root/'request'
        sp.run(['cc','-std=gnu99','-Wall','-Werror','-Wextra',f'-DSB_ROOT="{root}"',
                f'-DSB_PROBE_CA="{ca}"',f'-DSB_BINARY="{binary}"',
                HERE/'config.c',HERE.parent/'config.c',*shlex.split(flags),
                '-lssl','-lcrypto','-o',cli],check=True)
        entry = dict(type='socks',version='5',server='relay.test',server_port=proxy.server_address[1])
        exit_node = dict(type='socks',version='5',server='exit.test',server_port=1080)

        def request(obj):
            event,reply = sp.check_output([cli,json.dumps(obj)],text=True,timeout=3).split('\n',1)
            assert event == '0', event
            return json.loads(reply)

        def test(status='204',cert='good',double=False,blocked=False):
            dns.seen.clear()
            proxy.seen.clear()
            RECORDS[DEST] = '0.0.0.0' if blocked else PUBLIC
            proxy.status,proxy.ctx,proxy.double = status,contexts[cert],double
            payload = dict(action='test',enabled=True,mode='both',port=7890,outbound=entry)
            if double:
                payload.update(outbound=exit_node,relay=entry)
            # An existing saved SOCKS pair can still be probed. It cannot be
            # introduced via an unsaved draft or modified by a probe.
            profile = root/'jffs/bt10-singbox/profile.json'
            profile.parent.mkdir(mode=0o700,exist_ok=True)
            profile.write_text(json.dumps({k:v for k,v in payload.items() if k!='action'}))
            profile.chmod(0o600)
            saved = profile.read_bytes()
            before = time.monotonic()
            start = request(payload)
            assert start['ok'] and start['pending'] and start['id'] > 0, start
            if status == 'stall':
                assert request(payload)['error'] == 'Test already running'
                assert request(dict(action='result',id=0))['ok'] is False
                assert request(dict(action='result',id=start['id']))['pending']
            while True:
                result = request(dict(action='result',id=start['id']))
                if not result.get('pending'):
                    break
                assert time.monotonic() - before < 11, result
                time.sleep(.05)
            assert result['ok'] == (status=='204' and cert=='good' and not blocked), result
            assert (DEST,1) in dns.seen, (dns.seen,proxy.seen,result)
            if blocked:
                assert not proxy.seen, proxy.seen
            elif result['ok']:
                expected = ([(EXIT,1080)] if double else []) + [(PUBLIC,443)]
                assert proxy.seen[:-1] == expected, (proxy.seen,dns.seen)
                assert proxy.seen[-1].startswith(b'GET /generate_204 HTTP/1.1\r\nHost: www.gstatic.com\r\n')
                assert result['latency_ms'] > 0
                assert ('relay.test',1) in dns.seen
                if double:
                    assert ('exit.test',1) in dns.seen
            elif status=='stall':
                assert result['error'] == 'Connection test timed out', result
                assert 7.5 < time.monotonic() - before < 10
            else:
                assert result['error'] == 'Connection test failed', result
            assert profile.read_bytes()==saved
            assert not (run_dir/'config.json').exists()
            assert not list(run_dir.glob('probe.*'))
            assert not any(k in (run_dir/'test.json').read_text() for k in ['outbound','relay','password'])
            print('PASS',status,cert,'two hops' if double else 'one hop',
                  'blocked' if blocked else '',result,flush=True)

        # Reproduce the interval between publishing a final result and
        # releasing the worker lock, without depending on CPU scheduling.
        run_dir.mkdir(mode=0o700)
        status = run_dir/'test.json'
        poll = dict(action='result', id=7)
        for outcome in (dict(latency_ms=12), dict(error=-2)):
            with (run_dir/'test.lock').open('a+') as guard:
                fcntl.flock(guard, fcntl.LOCK_EX)
                final = dict(id=7, started=int(time.monotonic()), pending=False, **outcome)
                status.write_text(json.dumps(final))
                status.chmod(0o600)
                assert request(poll) == dict(ok=True, error='', id=7, pending=True)
                assert json.loads(status.read_bytes()) == final
            if 'latency_ms' in outcome:
                assert request(poll) == dict(ok=True, error='', id=7, pending=False, latency_ms=12)
            else:
                assert request(poll) == dict(ok=False, error='Connection test timed out')
        print('PASS completed probes remain pending until the worker releases the batch lock')

        test()
        test(double=True)
        test('200')
        test('302')
        test('500')
        test(cert='wrong')
        test(cert='untrusted')
        test(blocked=True)
        test('stall')
        test()


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit('Usage: python3 probe.py /path/to/native/sing-box')
    sp.run(['unshare','-Urn',sys.executable,'-B','-c',
            'from probe import run; import sys; run(*sys.argv[1:])',
            str(Path(sys.argv[1]).resolve(strict=True)),str(os.stat('/proc/self/ns/net').st_ino)],
           check=True,cwd=HERE)
