#!/usr/bin/env python3
"""Check the real BT10 server API and rendered configurations in a private directory."""
import json
import os
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile

from regions_network import build, SOURCE


def test(root, binary):
    cli = build(root, binary, SOURCE/'geo/rules', SOURCE/'feeds')
    profile = root/'jffs/bt10-singbox/servers.json'
    runtime = root/'var/run/bt10-singbox/server/config.json'

    def request(action='', event=0, ok=True, **args):
        if action.startswith('srv_'):
            args.setdefault('srv_revision', request()['servers']['revision'])
        data = json.dumps(dict(action=action, **args)) if action else 'get'
        cmd, body = sp.check_output([cli, data], text=True).split('\n', 1)
        result = json.loads(body)
        assert result['ok'] is ok and int(cmd) == event, (action, result['error'], cmd)
        return result

    def render(ok=True, wan='', iface=''):
        rc = sp.call([cli, 'server_render'], env=dict(os.environ, WAN=wan, WAN_IF=iface))
        assert rc == 0 if ok else rc > 0
        if ok:
            assert stat.S_IMODE(runtime.stat().st_mode) == 0o600
            sp.run([binary, 'check', '-c', runtime], check=True)
            return json.loads(runtime.read_bytes())

    initial = request()['servers']
    assert initial['applied'] and not any(initial[k] for k in ('running', 'items', 'revision', 'wan_ready'))
    assert not profile.exists()
    ws = dict(type='ws', name='Home', host='192.168.50.1', scope='lan', port=9443, path='/chat', enabled=False)
    hy = dict(type='hysteria2', name='Mobile', host='example.org', scope='wan', port=9444, enabled=True)
    reality = dict(hy, name='Remote', type='reality', sni='tls.test', port=9445)
    for bad in (dict(port=0), dict(port=17890), dict(port=17300), dict(port=8443), dict(port=65536),
                dict(port='9999'), dict(type='direct'), dict(path='x'), dict(scope='all'),
                dict(host='0.0.0.0'), dict(host='127.0.0.1'), dict(host='x!x.test'),
                dict(enabled=1), dict(private_key='secret'), dict(key='/etc/test'), dict(listen='::'),
                dict(name='fake\0label'), dict(sni='name.test')):
        request('srv_save', ok=False, id=0, server={**ws, **bad})
    request('srv_save', ok=False, id=0, server=hy)
    request('srv_save', ok=False, id=0, server=hy, confirm_wan='true')
    request('srv_save', ok=False, id=0, server=hy, confirm_wan=False)
    request('srv_save', ok=False, id=0, server=ws, srv_revision=None)
    assert not profile.exists()
    assert request('srv_save', id=0, server=ws)['id'] == 1
    assert stat.S_IMODE(profile.stat().st_mode) == 0o600
    assert stat.S_IMODE(profile.parent.stat().st_mode) == 0o700
    render(False)
    request('srv_save', ok=False, id=0, server=ws)
    request('srv_share', ok=False, id=1, srv_revision=0)
    request('srv_delete', ok=False, id=1, srv_revision=0)
    print('PASS defaults, closed WAN, settings allowlist, reserved ports, stale changes, private storage')

    request('srv_save', id=0, server=hy, event=2, confirm_wan=True)
    render(False)
    render(False, '0.0.0.0', 'eth0')
    render(False, '192.0.2.1', 'br0 *')
    request('srv_save', id=0, server=reality, event=2, confirm_wan=True)
    request('srv_toggle', id=1, enabled=True, event=2)
    assert len(render()['inbounds']) == 1
    config = render(True, '192.0.2.1', 'eth0')
    assert [(s['listen'], s['bind_interface'], s['listen_port']) for s in config['inbounds']] == [
        ('192.168.50.1', 'br0', 9443), ('192.0.2.1', 'eth0', 9444), ('192.0.2.1', 'eth0', 9445)]
    assert config['outbounds'] == [dict(type='direct', tag='home')]
    assert config['dns']['final'] == config['route']['default_domain_resolver'] == 'adguard'
    assert config['route']['rules'][0] == dict(port=53, action='hijack-dns')
    assert config['route']['rules'][1] == dict(port=853, action='reject')
    assert config['route']['rules'][2]['server'] == 'adguard'
    assert 'ip_is_private' not in str(config['route'])
    assert '127.0.0.0/8' in config['route']['rules'][3]['ip_cidr']
    print('PASS strict interface bindings, WAN offline, LAN, router, direct egress and AdGuard rules')

    client = dict(mode='mixed', enabled=True, port=7890)
    for item in json.loads(profile.read_bytes())['items']:
        sid = item['id']
        share = request('srv_share', id=sid)
        node = share['node']
        request('check', outbound=node, **client)
        for field in ('uuid', 'password', 'short_id', 'private_key', 'key', 'pin', 'certificate'):
            if field in item:
                assert item[field] not in str(request()['servers'])
                if field in ('private_key', 'key'):
                    assert item[field] not in str(share)
        assert 'PRIVATE KEY' not in str(share)
        assert 'certificate' not in node['tls']
        assert share.get('public_certificate') == item.get('certificate')
        if item['type'] != 'reality':
            assert node['tls']['certificate_public_key_sha256'] == [item['pin']]
            assert share['fingerprint'] == item['fingerprint']
            before = profile.read_bytes()
            proof = request('cert_pin', certificate=share['public_certificate'])
            assert proof['pin'] == item['pin'] and proof['fingerprint'] == item['fingerprint']
            for invalid in (None, {}, item['key'], item['certificate'] * 2,
                            item['certificate'] + item['key'], '-----BEGIN CERTIFICATE-----\nQQ==\n-----END CERTIFICATE-----\n'):
                request('cert_pin', certificate=invalid, ok=False)
            request('cert_pin', certificate=item['certificate'], id=1, ok=False)
            assert profile.read_bytes() == before
            bad = dict(node, tls=dict(node['tls'], certificate_public_key_sha256=['bad']))
            request('check', ok=False, outbound=bad, **client)
        request('srv_reset', id=sid, event=2)
        updated = request('srv_share', id=sid)['node']
        assert updated['tls'] != node['tls']
        assert updated.get('uuid', updated.get('password')) != node.get('uuid', node.get('password'))
    print('PASS credentials redacted, private keys excluded, three client imports and credential rotation')

    request('srv_toggle', id=2, enabled=False, event=2)
    request('srv_toggle', id=2, enabled=True, ok=False)
    request('srv_toggle', id=2, enabled=True, event=2, confirm_wan=True)
    request('srv_save', id=2, server=hy, ok=False)
    saved = request('srv_share', id=1)['node']
    request('srv_save', id=1, server=dict(ws, name='Main'), event=2)
    assert request('srv_share', id=1)['node'] == dict(saved, tag='Main')
    request('srv_save', id=1, server=dict(ws, host='new.test'))
    assert request('srv_share', id=1)['node']['tls'] != saved['tls']
    request('save', outbound=saved, **dict(client, port=9443), ok=False)
    # Verify persistence for both hops. Only the SPKI pin goes to sing-box.
    relay = request('srv_share', id=2)
    first = request('srv_share', id=1)
    exit_node = dict(first['node'], bt10_cert_sha256=first['fingerprint'])
    via = dict(relay['node'], bt10_cert_sha256=relay['fingerprint'])
    for bad in (None, '00', 'AB:' * 31 + 'ZZ', '00' * 32):
        request('check', ok=False, outbound=dict(exit_node, bt10_cert_sha256=bad), **client)
    request('save', outbound=exit_node, relay=via, **client, event=1)
    for target, expected in [('outbound', exit_node), ('relay', via)]:
        assert request('share', id=1, target=target)['node'] == expected
    sp.run([cli, 'render'], check=True)
    rendered = json.loads((root/'var/run/bt10-singbox/config.json').read_bytes())['outbounds']
    for hop, expected in zip(rendered[:2], [exit_node, via]):
        assert 'bt10_cert_sha256' not in hop and hop['tls'] == expected['tls']
    print('PASS both certificate fingerprints persist across saves and shares, runtime uses SPKI only')
    request('srv_save', id=0, server=dict(ws, port=7890), ok=False)
    request('srv_delete', id=2, event=2)
    request('srv_share', id=2, ok=False)
    generation = json.loads(profile.read_bytes())['generation']
    for port in range(9500, 9506):
        request('srv_save', id=0, server=dict(ws, port=port))
    request('srv_save', id=0, server=dict(ws, port=9506), ok=False)
    assert json.loads(profile.read_bytes())['generation'] == generation
    request('srv_stop', event=-2)
    assert not any(s['enabled'] for s in request()['servers']['items'])
    render(False)
    profile.chmod(0o644)
    assert request()['servers']['unreadable']
    request('srv_share', id=1, ok=False)
    request('srv_stop', ok=False, event=-2)
    profile.chmod(0o600)
    profile.write_bytes(b'{')
    assert request()['servers']['unreadable'] and request()['enabled']
    request('srv_save', id=0, server=hy, ok=False, confirm_wan=True)
    assert profile.read_bytes() == b'{'
    print('PASS independent client state, duplicate ports, WAN re-confirmation, limit, stop and corrupt JFFS')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        test(Path(tmp), Path(sys.argv[1]).resolve(strict=True))
