#!/usr/bin/env python3
"""Verify the exported Hysteria 2 profile with the upstream CLI (tested v2.14.1).

Requires the Linux tools and Python dependencies used by share_network.py.
Run python3 -B hysteria_client.py /path/to/sing-box /path/to/hysteria [staged-www].
Only synthetic keys and two private network namespaces are used.
"""
from contextlib import ExitStack
from functools import partial
import json
import os
from pathlib import Path
import socketserver
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import parse_qs, urlencode, urlsplit

from server_network import DNS, Destination, HERE, NAS, SOURCE, build, create, fixture, network, start
from share_network import read_qr, share


def download(directory, files, kind, page):
    if kind != 'hysteria2':
        assert not page.locator('#sb-download-hy2').is_visible()
        return
    for what in ('cert', 'hy2'):
        with page.expect_download() as pending:
            page.locator('#sb-download-' + what).click()
        name = pending.value.suggested_filename
        assert name and Path(name).name == name and name not in ('.', '..')
        files[what] = directory/name
        pending.value.save_as(files[what])
    files['short'] = read_qr(page, 'hy2').decode()
    assert files['short'].startswith('hy2://')


def connect(ns, binary, config, target, error=None):
    target.seen.clear()
    with ExitStack() as scope:
        log = scope.enter_context(tempfile.TemporaryFile())
        client = scope.enter_context(sp.Popen(
            [*ns, binary, 'client', '--disable-update-check', '-c', config.name],
            cwd=config.parent, stdout=log, stderr=sp.STDOUT))
        scope.callback(client.terminate)
        if error:
            assert client.wait(timeout=10) != 0 and not target.seen
            log.seek(0)
            assert error in log.read(), 'Expected rejection: ' + error.decode()
            return
        for _ in range(400):
            assert client.poll() is None, 'Hysteria failed to load the downloaded profile'
            tcp = Path(f'/proc/{client.pid}/net/tcp').read_text().splitlines()[1:]
            if any(line.split()[1] == '0100007F:0438' and line.split()[3] == '0A' for line in tcp):
                break
            time.sleep(.02)
        else:
            raise RuntimeError('Hysteria did not start SOCKS5 on 127.0.0.1:1080')
        response = sp.run([*ns, 'curl', '-q', '-fsS', '--max-time', '5', '--noproxy', '',
                           '--proxy', 'socks5h://127.0.0.1:1080', f'http://{NAS}:8181/'],
                          capture_output=True, timeout=8)
        assert response.returncode == 0 and response.stdout == NAS.encode() and target.seen


def test(binary, hysteria, www, original):
    with ExitStack() as stack:
        ns = network(stack, original)
        sp.run([*ns, 'ip', 'link', 'set', 'lo', 'up'], check=True)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        cli = build(root, binary, SOURCE/'geo/rules', SOURCE/'feeds')
        sp.run(['ip', 'addr', 'add', NAS+'/32', 'dev', 'lo'], check=True)
        fixture(stack, socketserver.UDPServer(('127.0.0.1', 53), DNS))
        target = fixture(stack, socketserver.ThreadingTCPServer((NAS, 8181), Destination))
        peer = root/'peer'
        peer.mkdir()
        files, links = {}, {}
        server, _ = create(cli, partial(share, Path(www), payloads=links, inspect=partial(download, peer, files)))
        router = start(stack, binary, server, 41000)
        listener, = [i for i in json.loads(server.read_bytes())['inbounds'] if i['type'] == 'hysteria2']
        pem = files['cert'].read_text()
        assert pem.strip() == listener['tls']['certificate'].strip() and 'PRIVATE' not in pem
        profile = json.loads(files['hy2'].read_bytes())
        assert profile['socks5']['listen'] == '127.0.0.1:1080'
        assert profile['tls']['ca'] == files['cert'].name and not profile['tls'].get('insecure')
        assert profile['server'] == links['hysteria2'].decode()
        for uri in [profile['server'], files['short']]:
            params = parse_qs(urlsplit(uri).query)
            assert params.get('insecure', ['0']) == ['0'] and params['pinSHA256']
        # Load the exact two downloaded files. No system trust store changes.
        connect(ns, hysteria, files['hy2'], target)
        print('PASS Hysteria CLI loaded downloaded JSON and public certificate, reached LAN fixture')

        def probe(config, error=None):
            variant = peer/'variant.json'
            variant.write_text(json.dumps(config))
            connect(ns, hysteria, variant, target, error)

        probe(dict(profile, server=files['short']))
        print('PASS Hysteria CLI connected with hy2:// plus the same per-profile certificate')
        probe(dict(profile, tls={}), b'certificate signed by unknown authority')
        url = urlsplit(profile['server'])
        for key, value, error in [('pinSHA256', '00'*32, b'no certificate matches the pinned hash'),
                                  ('sni', 'wrong.test', b'failed to verify certificate')]:
            params = parse_qs(url.query)
            params[key] = [value]
            probe(dict(profile, server=url._replace(query=urlencode(params, doseq=True)).geturl()), error)
        assert router.poll() is None
        print('PASS Hysteria CLI refused missing trust, wrong certificate pin and wrong server name')


if __name__ == '__main__':
    if len(sys.argv) not in (3, 4):
        sys.exit('Usage: python3 hysteria_client.py /path/to/sing-box /path/to/hysteria [staged-www]')
    web = Path(sys.argv[3]).resolve(strict=True) if len(sys.argv) == 4 else SOURCE.parent/'www'
    sp.run(['unshare', '-Urn', sys.executable, '-B', '-c',
            'from hysteria_client import test; import sys; test(*sys.argv[1:])',
            Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True), web,
            str(os.stat('/proc/self/ns/net').st_ino)], check=True, cwd=HERE)
