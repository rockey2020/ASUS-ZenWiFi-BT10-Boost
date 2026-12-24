#!/usr/bin/env python3
"""Exercise Mihomo's own file-provider URI reader against live BT10 sing-box.

Linux requirements are those of share_network.py plus the upstream Mihomo
client. No preinstalled profiles, live credentials or Internet are used.
Verified with MetaCubeX/mihomo v1.19.35 linux-amd64.
Run: python3 -B mihomo_network.py /path/to/sing-box /path/to/mihomo [staged-www]
"""
from contextlib import ExitStack
from functools import partial
import json
import os
from pathlib import Path
import re
import socketserver
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import parse_qsl, urlsplit

from server_network import (DNS, Destination, HANDSHAKE, HERE, HOST, KINDS, NAS,
                            PUBLIC, RECORDS, SOURCE, build, create, fixture, handshake,
                            network, start)
from share_network import read_qr, share


def provider(stack, root, ns, mihomo, links):
    """Use the browser URLs verbatim, with a parallel negative case per URL."""
    groups, listeners, ports = [], [], {}
    lines = []
    for kind in KINDS:
        line = links[kind].decode()
        params = parse_qsl(urlsplit(line).query, keep_blank_values=True, strict_parsing=True)
        assert len(params) == len(dict(params)), kind
        for key, value in params:
            if key.lower() in {'allowinsecure', 'insecure', 'skip-cert-verify'}:
                assert value in {'0', 'false'}, kind
        if kind == 'reality':
            wrong = re.sub(r'://[^@]+@', '://12345678-1234-4abc-8234-0123456789ab@', line)
        else:
            key = 'pcs' if kind == 'ws' else 'pinSHA256'
            wrong = re.sub(key + '=[^&#]+', key + '=' + 'ab'*32, line)
        assert line != wrong and line.endswith('#'+kind), kind
        for tag, text in [(kind, line), (kind+'-invalid', wrong+'-invalid')]:
            lines.append(text)
            port = ports[tag] = 42800 + len(ports)
            groups.append({'name': 'use-'+tag, 'type': 'select', 'use': ['bt10'], 'filter': '^'+tag+'$'})
            listeners.append(dict(name='peer-'+tag, type='mixed', listen='127.0.0.1', port=port,
                                  proxy='use-'+tag))
    (root/'subscription.txt').write_text('\n'.join(lines)+'\n')
    config = {'listeners': listeners, 'rules': ['MATCH,REJECT'], 'log-level': 'info',
              'proxy-groups': groups, 'proxy-providers': {'bt10': {'type': 'file', 'path': './subscription.txt'}}}
    (root/'config.yaml').write_text(json.dumps(config))
    log = stack.enter_context(tempfile.TemporaryFile(mode='w+'))
    proc = stack.enter_context(sp.Popen([*ns, mihomo, '-d', root], cwd=root, stdout=log, stderr=sp.STDOUT))
    stack.callback(proc.terminate)
    for _ in range(400):
        assert proc.poll() is None, 'Mihomo stopped before provider initialization'
        tcp = Path(f'/proc/{proc.pid}/net/tcp').read_text().splitlines()[1:]
        ready = {int(row.split()[1].split(':')[1], 16) for row in tcp if row.split()[3] == '0A'}
        if ready.issuperset(ports.values()):
            return proc, ports, log
        time.sleep(.025)
    raise RuntimeError('Mihomo failed to start all provider listeners')


def capture_standard(uris, kind, page):
    if kind not in KINDS or kind in uris:
        return
    uris[kind] = read_qr(page, 'standard')
    assert b'bt10spki=' not in uris[kind]


def check_links(mihomo, peer, ns, mode, links, router, targets):
    peer.mkdir()
    with ExitStack() as stack:
        device, ports, log = provider(stack, peer, ns, mihomo, links)
        for kind in KINDS:
            for addr, bad in [(NAS, False), (PUBLIC, False), (PUBLIC, True)]:
                target = targets[addr]
                target.seen.clear()
                port = ports[kind+'-invalid' if bad else kind]
                response = sp.run([*ns, 'curl', '-q', '-fsS', '--max-time', '5', '--noproxy', '',
                                   '--proxy', f'socks5h://127.0.0.1:{port}', f'http://{addr}:8181/'],
                                  capture_output=True, timeout=8)
                assert router.poll() is None and device.poll() is None
                if bad:
                    assert response.returncode != 0 and not target.seen, kind
                else:
                    assert response.returncode == 0 and response.stdout == addr.encode(), kind
                    assert target.seen and all(src == addr for src, _ in target.seen), kind
            # A missing or rejected provider URL would also fail to connect.
            # Verify Mihomo selected the link and checked the actual TLS pin.
            report = os.pread(log.fileno(), os.fstat(log.fileno()).st_size, 0).decode(errors='replace')
            assert f'using use-{kind}[{kind}]' in report, kind
            if kind == 'reality':
                assert 'using use-reality-invalid[reality-invalid]' in report
            else:
                assert any(f'dial use-{kind}-invalid ' in line and 'certificate fingerprints do not match' in line
                           for line in report.splitlines()), kind
            print('PASS Mihomo', mode, kind, 'raw QR URI, LAN and public fixtures, rejected wrong',
                  'UUID' if kind == 'reality' else 'certificate fingerprint')


def test(binary, mihomo, www, original):
    with ExitStack() as stack:
        ns = network(stack, original)
        sp.run([*ns, 'ip', 'link', 'set', 'lo', 'up'], check=True)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        version = sp.check_output([*ns, mihomo, '-v'], text=True, cwd=root, timeout=5)
        print(version.splitlines()[0])
        cli = build(root, binary, SOURCE/'geo/rules', SOURCE/'feeds')
        for address in [HANDSHAKE, NAS, PUBLIC]:
            sp.run(['ip', 'addr', 'add', address+'/32', 'dev', 'lo'], check=True)
        RECORDS[HOST] = HANDSHAKE
        dns = fixture(stack, socketserver.UDPServer(('127.0.0.1', 53), DNS))
        hello = handshake(stack, root)
        targets = {addr: fixture(stack, socketserver.ThreadingTCPServer((addr, 8181), Destination))
                   for addr in (NAS, PUBLIC)}
        full, standard = {}, {}
        export = partial(share, Path(www), payloads=full, inspect=partial(capture_standard, standard))
        config, _ = create(cli, export)
        router = start(stack, binary, config, 41000)
        for mode, links in [('full', full), ('standard', standard)]:
            check_links(mihomo, root/mode, ns, mode, links, router, targets)
        assert hello.seen and (HOST, 1) in dns.seen


if __name__ == '__main__':
    if len(sys.argv) not in (3, 4):
        sys.exit('Usage: python3 mihomo_network.py /path/to/sing-box /path/to/mihomo [staged-www]')
    web = Path(sys.argv[3]).resolve(strict=True) if len(sys.argv) == 4 else SOURCE.parent/'www'
    sp.run(['unshare', '-Urn', sys.executable, '-B', '-c',
            'from mihomo_network import test; import sys; test(*sys.argv[1:])',
            Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True), web,
            str(os.stat('/proc/self/ns/net').st_ino)], check=True, cwd=HERE)
