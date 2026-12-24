#!/usr/bin/env python3
"""Test BT10 links and downloadable QR codes with an independent parser and two sing-box peers.

Run python3 -B share_network.py /path/to/sing-box [staged-www]. Prerequisites
are those of server_network.py plus Chromium, Playwright, zxing-cpp and Pillow.
The browser, router and peer use isolated test networks with no Internet route.
"""
from base64 import b64encode
from functools import partial
import hashlib
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess as sp
import sys
from urllib.parse import parse_qsl, unquote, urlsplit

from PIL import Image
from playwright.sync_api import sync_playwright
import zxingcpp

from server_network import HERE, HOST, LAN, SOURCE, run


def outbound(kind, payload, listener):
    """Construct a client solely from the QR payload, without BT10's importer or its JSON export."""
    url = urlsplit(payload.decode('utf-8'))
    assert (url.hostname, url.port) == (LAN, listener['listen_port'])
    assert url.username and not url.password and unquote(url.fragment) == kind
    pairs = parse_qsl(url.query, keep_blank_values=True, strict_parsing=True)
    args = dict(pairs)
    assert len(args) == len(pairs) and all(args.values())
    tls = dict(enabled=True, server_name=args['sni'])
    out = dict(type=url.scheme, tag=unquote(url.fragment), server=url.hostname, server_port=url.port, tls=tls)
    assert url.scheme == ('hysteria2' if kind == 'hysteria2' else 'vless')
    if url.scheme == 'vless':
        assert args['encryption'] == 'none'
        out['uuid'] = unquote(url.username)
    else:
        out['password'] = unquote(url.username)
    if kind == 'reality':
        assert args.keys() == {'security', 'type', 'encryption', 'flow', 'sni', 'fp', 'pbk', 'sid', 'headerType'}
        assert (args['security'], args['type'], args['sni']) == ('reality', 'tcp', HOST)
        assert args['headerType'] == 'none'
        assert args['flow'] == 'xtls-rprx-vision' and args['fp'] == 'chrome'
        out['flow'] = args['flow']
        tls['utls'] = dict(enabled=True, fingerprint=args['fp'])
        tls['reality'] = dict(enabled=True, public_key=args['pbk'], short_id=args['sid'])
        return out

    # The Hysteria certificate hash and sing-box's SPKI pin cover different
    # bytes. Check both, using only the advertised pin for the actual client.
    certificate = ssl.PEM_cert_to_DER_cert(listener['tls']['certificate'])
    pub = sp.check_output(['openssl', 'x509', '-inform', 'DER', '-noout', '-pubkey'], input=certificate)
    spki = sp.check_output(['openssl', 'pkey', '-pubin', '-outform', 'DER'], input=pub)
    assert args['bt10spki'] == b64encode(hashlib.sha256(spki).digest()).decode('ascii')
    digest = hashlib.sha256(certificate).digest()
    assert args['pinSHA256'] == digest.hex(':').upper()
    assert args['sni'] == url.hostname and args['security'] == 'tls'
    tls['certificate_public_key_sha256'] = [args['bt10spki']]
    tls['alpn'] = args['alpn'].split(',')
    if kind == 'ws':
        assert args.keys() == {'type', 'encryption', 'security', 'alpn', 'sni', 'host', 'path',
                               'pinSHA256', 'bt10spki', 'pcs'}
        assert args['pcs'] == digest.hex()
        assert args['type'] == 'ws' and args['alpn'] == 'http/1.1'
        assert args['path'] == '/test' and args['host'] == url.hostname
        out['transport'] = dict(type=args['type'], path=args['path'], headers={'Host': args['host']})
    else:
        assert args.keys() == {'security', 'alpn', 'insecure', 'sni', 'pinSHA256', 'pcs', 'bt10spki'}
        assert args['pcs'] == digest.hex()
        assert url.path == '/' and args['alpn'] == 'h3' and args['insecure'] == '0'
    return out


def read_qr(page, variant=None):
    """Read the downloaded PNG independently and restore the default format."""
    selector = page.locator('#sb-share-format')
    if variant:
        selector.select_option(variant)
    page.locator('#sb-copy').click()
    with page.expect_download() as download:
        page.locator('#sb-download').click()
    with Image.open(download.value.path()) as image:
        qr = zxingcpp.read_barcode(image)
        assert qr is not None and qr.bytes == page.locator('#sb-link').input_value().encode('utf-8')
        assert qr.bytes == page.evaluate('window.copied').encode('utf-8')
    if variant:
        selector.select_option('full')
    return qr.bytes


def share(www, cli, ids, listeners, payloads=None, inspect=None):
    """Serve the actual management page and native CGI handler locally."""
    assets = {name: www/name for name in ('Advanced_SingBox.asp', 'js/singbox.js', 'css/singbox.css')}
    assets['js/sbqr/sbqr.js'] = SOURCE/'qr/sbqr.js' if www == SOURCE.parent/'www' else www/'js/sbqr/sbqr.js'

    def serve(route):
        request = route.request
        url = urlsplit(request.url)
        assert url.hostname == 'router.asus.com'
        name = url.path.lstrip('/')
        if name == 'singbox.cgi':
            assert request.method == 'GET' or request.post_data_json['action'] in ('srv_share', 'srv_save')
            result = sp.check_output([cli, request.post_data or 'get'], timeout=15)
            route.fulfill(body=result.split(b'\n', 1)[1], content_type='application/json')
        elif name == 'Advanced_SingBox.asp':
            html = re.sub(r'<%.*?%>', '', assets[name].read_text())
            route.fulfill(body=html, content_type='text/html; charset=utf-8')
        elif name in assets:
            route.fulfill(path=assets[name])
        elif name.endswith('.js'):
            route.fulfill(body='function show_menu() {} function unload_body() {}' if name == 'state.js' else '',
                          content_type='text/javascript')
        else:
            route.abort()

    nodes = {}
    with sync_playwright() as pw, pw.chromium.launch(executable_path=shutil.which('chromium')) as browser:
        page = browser.new_page()
        page.set_default_timeout(8000)
        # Capture the clipboard argument without writing any secrets to the host.
        page.add_init_script("""Object.defineProperty(navigator, 'clipboard', {
            value: {writeText: async text => { window.copied = text; }}
        })""")
        page.route('**/*', serve)
        page.goto('http://router.asus.com/Advanced_SingBox.asp')
        page.locator('#sb-srv-tab').click()

        def capture(ident, kind=None):
            row = page.locator(f'#sb-srv-list [data-id="{ident}"]')
            row.locator('[data-action="share"]').click()
            page.locator('#sb-reveal').click()
            raw = read_qr(page)
            if kind == 'ws':
                args = dict(parse_qsl(urlsplit(read_qr(page, 'nekobox').decode()).query))
                pem = args['cert']
                assert pem.count('BEGIN CERTIFICATE') == 1 and 'PRIVATE KEY' not in pem
                assert hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest() == args['pcs']
                expected = dict(parse_qsl(urlsplit(raw.decode()).query))
                for key in ('path', 'host', 'sni', 'security', 'alpn', 'pcs'):
                    assert args[key] == expected[key]
                print('PASS NekoBox QR contains matching leaf certificate, WS fields and fingerprint')
            if kind and inspect:
                inspect(kind, page)
            page.locator('#sb-dismiss').click()
            return raw

        for kind, ident in ids.items():
            listener, = [s for s in listeners if s['tag'] == f'server-{ident}']
            raw = capture(ident, kind)
            if payloads is not None:
                payloads[kind] = raw
            nodes[kind] = outbound(kind, raw, listener)
            print('PASS', kind, 'PNG, clipboard and displayed link byte-identical, independently parsed')

        # Exercise the longest allowed WS form with characters that require
        # percent escaping. Save disabled so no peer ever resolves this name.
        host = '.'.join(['a'*63, 'b'*63, 'c'*63, 'd'*56, 'test'])
        name, path = '#'*64, '/'*128
        assert len(host) == 253
        page.locator('#sb-srv-new').click()
        page.locator('#sb-srv-type').select_option('ws')
        page.locator('#sb-srv-scope').select_option('wan')
        for key, value in [('name', name), ('host', host), ('port', '65535'), ('path', path)]:
            page.locator('#sb-srv-'+key).fill(value)
        assert not page.locator('#sb-srv-enable').is_checked()
        with page.expect_response(lambda r: r.request.method == 'POST') as response:
            page.locator('#sb-srv-save').click()
        result = response.value.json()
        assert result['ok'], result.get('error')
        payload = capture(result['id'])
        url = urlsplit(payload.decode('utf-8'))
        args = dict(parse_qsl(url.query, strict_parsing=True))
        assert url.hostname == args['host'] == args['sni'] == host and url.port == 65535
        assert url.username and unquote(url.fragment) == name and args['path'] == path
        assert args['pcs'] == args['pinSHA256'].replace(':', '').lower() and args['bt10spki']
        print('PASS maximum WS fields, downloaded PNG and clipboard intact,', len(payload), 'bytes')
    return nodes


def test(binary, original, www):
    run(binary, original, exporter=partial(share, Path(www)))


if __name__ == '__main__':
    if len(sys.argv) not in (2, 3):
        sys.exit('Usage: python3 share_network.py /path/to/sing-box [staged-www]')
    web = Path(sys.argv[2]).resolve(strict=True) if len(sys.argv) == 3 else SOURCE.parent/'www'
    sp.run(['unshare', '-Urn', sys.executable, '-B', '-c',
            'from share_network import test; import sys; test(*sys.argv[1:])',
            Path(sys.argv[1]).resolve(strict=True), str(os.stat('/proc/self/ns/net').st_ino), web],
           check=True, cwd=HERE)
