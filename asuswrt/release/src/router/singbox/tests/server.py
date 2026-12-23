#!/usr/bin/env python3
"""Check the real BT10 server API and rendered configurations in a private directory."""
import fcntl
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

    def request(action='', event=0, ok=True, lan='192.168.50.1', **args):
        if action.startswith('srv_'):
            args.setdefault('srv_revision', request()['servers']['revision'])
        data = json.dumps(dict(action=action, **args)) if action else 'get'
        cmd, body = sp.check_output([cli, data], env=dict(os.environ, LAN=lan), text=True).split('\n', 1)
        result = json.loads(body)
        assert result['ok'] is ok and int(cmd) == event, (action, result['error'], cmd)
        return result

    def render(ok=True, wan='', iface='', lan='192.168.50.1'):
        rc = sp.call([cli, 'server_render'], env=dict(os.environ, WAN=wan, WAN_IF=iface, LAN=lan))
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
    assert request('srv_save', id=0, server={k:v for k,v in ws.items() if k!='host'})['id'] == 1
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

    moved = '192.168.88.1'
    before = profile.read_bytes()
    old = json.loads(before)['items']
    for missing in ('', 'not.an.ip', '0.0.0.0', '127.0.0.1', '255.255.255.255'):
        status = request(lan=missing)
        assert status['lan_ip'] == status['servers']['items'][0]['host'] == ''
        request('srv_save', lan=missing, id=1, server=ws, ok=False)
        request('srv_share', lan=missing, id=1, ok=False)
        render(False, lan=missing)
    public = request(lan=moved)['servers']['items']
    assert [x['host'] for x in public] == [moved, hy['host'], reality['host']]
    with (runtime.parents[1]/'lock').open() as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        render(False, lan=moved)
    state = runtime.with_name('state')
    state.touch()
    request('srv_share', lan=moved, id=1, ok=False)
    state.unlink()
    assert profile.read_bytes() == before
    current = render(lan=moved)['inbounds'][0]
    new = json.loads(profile.read_bytes())['items']
    assert old[1:] == new[1:] and current['listen'] == new[0]['host'] == moved
    assert all(old[0][k] == new[0][k] for k in ('uuid','key','pin'))
    assert old[0]['fingerprint'] != new[0]['fingerprint']
    snapshot = profile.stat().st_ino
    share = request('srv_share', lan=moved, id=1)
    assert current['tls']['certificate'] == share['public_certificate'] == new[0]['certificate']
    assert share['fingerprint'] == new[0]['fingerprint']
    assert moved == share['node']['server'] == share['node']['tls']['server_name']
    assert share['node']['transport']['headers']['Host'] == moved
    assert render(lan=moved)['inbounds'][0] == current
    assert profile.stat().st_ino == snapshot
    render()
    print('PASS LAN change, read-only status, write lock, TLS renewal with stable keys, unchanged WAN')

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
    request('srv_save', id=1, server=dict(ws, host='new.test'), ok=False)
    request('srv_save', id=1, server=dict(ws, host=moved))
    assert request('srv_share', id=1)['node'] == saved
    offline = request('srv_share', lan=moved, id=1)
    assert offline['node']['server'] == moved
    assert offline['node']['uuid'] == saved['uuid']
    assert request('srv_share', lan=moved, id=1) == offline
    assert request('srv_share', id=1)['node'] == saved
    # Reusing an address across the LAN/WAN boundary must not reuse its grants.
    for scope in ('wan', 'lan'):
        request('srv_save', id=1, server=dict(ws, scope=scope))
        fresh = request('srv_share', id=1)['node']
        assert fresh['server'] == saved['server'] and fresh['uuid'] != saved['uuid']
        assert fresh['tls']['certificate_public_key_sha256'] != saved['tls']['certificate_public_key_sha256']
        saved = fresh
    print('PASS listener scope changes rotate credentials even at an identical address')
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
    sp.run([cli, 'render'], env=dict(os.environ, LAN=moved), check=True)
    mixed = json.loads((root/'var/run/bt10-singbox/config.json').read_bytes())['inbounds'][0]
    assert mixed['type'] == 'mixed' and mixed['listen'] == moved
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
    snapshot = profile.read_bytes()
    initial = json.loads(snapshot)
    ids = [s['id'] for s in initial['items']]
    assert len(ids)==8 and ids[:2]==[1,3] and ids[-1]>8
    for bad in (None, 1, [], [1,1], [1,2], [0], [True], [3.0], ['1'], [None], ids+[1]):
        request('srv_delete_many', ids=bad, ok=False)
        request('srv_toggle_many', ids=bad, enabled=True, confirm_wan=True, ok=False)
    for opts in ({}, dict(id=1), dict(id=1,ids=[1]), dict(ids=ids,srv_revision=0),
                 dict(ids=ids,srv_revision=None)):
        request('srv_delete_many', ok=False, **opts)
        request('srv_toggle_many', enabled=True, confirm_wan=True, ok=False, **opts)
    request('srv_delete', ids=ids, ok=False)
    request('srv_delete_many', ids=ids, enabled=False, ok=False)
    request('srv_toggle_many', ids=ids, ok=False)
    request('srv_toggle_many', ids=ids, enabled=1, confirm_wan=True, ok=False)
    request('srv_toggle_many', ids=ids, enabled=True, confirm_wan='true', ok=False)
    request('srv_toggle_many', ids=ids, enabled=True, confirm_wan=True, lan='', ok=False)
    # LAN readdressing of the first selection must not leak through if a
    # subsequent WAN item rejects the batch.
    for kwargs in ({}, dict(confirm_wan=False)):
        assert request('srv_toggle_many', ids=ids, enabled=True, lan=moved, ok=False,
                       **kwargs)['error']=='Confirm WAN access'
    assert profile.read_bytes()==snapshot
    rev = initial['revision']
    assert request('srv_toggle_many', ids=ids, enabled=True, confirm_wan=True,
                   event=2)['srv_revision']==rev+1
    enabled = json.loads(profile.read_bytes())
    assert enabled['generation']==rev+1
    assert enabled['items']==[dict(s,enabled=True) for s in initial['items']]
    assert len(render(True,'192.0.2.1','eth0')['inbounds'])==8
    request('srv_toggle_many', ids=[1], enabled=True)
    request('srv_delete_many', ids=[1,3], srv_revision=rev, ok=False)
    assert json.loads(profile.read_bytes())==enabled
    request('srv_toggle_many', ids=[ids[-1],3], enabled=False, event=2)
    assert [s['id'] for s in request()['servers']['items'] if not s['enabled']]==[3,ids[-1]]
    request('srv_delete_many', ids=[3,ids[-1]])
    remaining = json.loads(profile.read_bytes())
    assert remaining['generation']==rev+2 and remaining['revision']==rev+3
    assert [s['id'] for s in remaining['items']]==[1]+ids[2:-1]
    request('srv_delete_many', ids=[1,ids[2]], event=2)
    request('srv_delete_many', ids=ids[3:-1], event=-2)
    assert not request()['servers']['items'] and request()['enabled']
    print('PASS atomic server batches, WAN consent, no-op, stale IDs, selective restart and last listener')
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
