#!/usr/bin/env python3
"""Run the actual watchdog worker and sing-box selectors, entirely offline."""
from contextlib import ExitStack
import http.client
import json
import os
from pathlib import Path
import socketserver
import ssl
import subprocess as sp
import sys
import tempfile
import threading
import time

from probe import Relay
from proxy import fixture, network, PORT
from regions_network import build, SOURCE, running, request


class Hop(Relay):
    def handle(self):
        self.handshake()
        if self.server.down:
            return
        if getattr(self.server,'hold',None):
            self.server.waiting.set()
            assert self.server.hold.wait(4)
        # The core treats sub-millisecond probes as inconclusive.
        time.sleep(.01)
        with self.server.tls.wrap_socket(self.connection,server_side=True) as conn:
            assert conn.recv(4096).startswith(b"HEAD /generate_204 ")
            conn.sendall(b"HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n")


def run(binary, original):
    with ExitStack() as stack:
        network(stack, original)
        tmp=Path(stack.enter_context(tempfile.TemporaryDirectory()))
        cli=build(tmp,binary,SOURCE/'geo/rules',SOURCE/'feeds')
        root=tmp/'var/run/bt10-singbox'
        profile=tmp/'jffs/bt10-singbox/profile.json'
        profile.parent.mkdir(mode=0o700)
        cert,key=tmp/'cert.pem',tmp/'key.pem'
        sp.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1',
                '-subj','/CN=cp.cloudflare.com','-addext',
                'subjectAltName=DNS:cp.cloudflare.com,DNS:www.gstatic.com',
                '-keyout',key,'-out',cert],check=True,stderr=sp.DEVNULL)
        os.environ['SSL_CERT_FILE']=str(cert)
        tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(cert,key)
        nodes=[]
        def add(name):
            peer=fixture(stack,socketserver.ThreadingTCPServer(('127.0.0.1',0),Hop))
            peer.tls,peer.down=tls,False
            nodes.append(dict(id=len(nodes)+1,outbound=dict(type='socks',version='5',tag=name,
                    server='127.0.0.1',server_port=peer.server_address[1])))
            return peer
        first,second,third=add('Tokyo 01'),add('Tokyo 02'),add('USA')
        policy=dict(enabled=True,rules=[dict(country='US',target=3)],fallback=-1)
        profile.write_text(json.dumps(dict(nodes=nodes,revision=3,active=1,generation=3,
            enabled=False,mode='mixed',port=PORT,routing=policy)))
        profile.chmod(0o600)
        request(cli,'start')
        saved=profile.read_bytes()
        marker=root/'dns-refresh'
        status=root/'health.json'
        def cycle():
            sp.check_output([cli,'health'],timeout=15)
            return json.loads(status.read_bytes())['paths'][0]
        with running(cli,binary):
            config=json.loads((root/'config.json').read_bytes())
            api=config['experimental']['clash_api']
            def current(token):
                conn=http.client.HTTPConnection(api['external_controller'],timeout=3)
                conn.request('GET','/proxies/proxy',headers={'Authorization':'Bearer '+token})
                with conn.getresponse() as response:
                    if token: assert response.status==200
                    else: assert response.status==401
                    return json.load(response).get('now')
            assert not current('') and current(api['secret'])=='line-1'
            ok=cycle()
            assert ok['backup']==2 and ok['available']==ok['spare_available']==1,ok
            assert not third.seen and api['secret'] not in json.dumps(request(cli))
            print('PASS local authenticated control, same-pool preferred, no unrelated probes')
            first.down=True
            for n in (1,2):
                state=cycle()
                assert state['failures']==n and not state.get('using') and not marker.exists(),state
            assert cycle()['using']==1 and current(api['secret'])=='line-2' and marker.is_file()
            marker.unlink()
            print('PASS three failed TLS paths change the active selector without rewriting the profile')
            first.down=False
            assert cycle()['using']==1 and not marker.exists()
            state=json.loads(status.read_bytes())
            state['paths'][0]['recovered']-=61
            status.write_text(json.dumps(state))
            assert not cycle()['using'] and current(api['secret'])=='line-1' and marker.is_file()
            assert profile.read_bytes()==saved
            print('PASS failback hold, resolver cache notification, no JFFS writes')
            first.down=second.down=True
            for _ in range(4): row=cycle()
            assert not row['using'] and current(api['secret'])=='line-1'
            print('PASS no direct or unhealthy fallback on double failure')
        def render(**changes):
            request(cli,'routing',routing=dict(policy,**changes))
            sp.run([cli,'render'],check=True)
            return json.loads((root/'config.json').read_bytes())
        assert 'experimental' not in render(backups=[dict(id=1,target=0)])
        forced=render(backups=[dict(id=1,target=3),dict(id=3,target=1)])
        assert all(tag.startswith('line-') for ob in forced['outbounds']
                   for tag in ob.get('outbounds',[]))
        print('PASS opt-out, explicit mutual spares without nested selectors')
        # The two paths share a spare. A slow fixed exit must not delay the
        # primary's selector switch or trigger a second check of the spare.
        first.down=second.down=False
        backups=[dict(id=1,target=2),dict(id=3,target=2)]
        for dns in ('proxy','auto'):
            render(dns=dns,backups=backups)
            with running(cli,binary):
                marker.unlink(missing_ok=True)
                cycle()
                state=json.loads(status.read_bytes())
                for row in state['paths']:
                    row['failures']=2
                status.write_text(json.dumps(state))
                first.down=True
                third.waiting,third.hold=threading.Event(),threading.Event()
                second.seen.clear()
                with sp.Popen([cli,'health'],stdout=sp.PIPE) as probe:
                    try:
                        assert third.waiting.wait(2)
                        limit=time.monotonic()+2
                        while not marker.exists() and time.monotonic()<limit:
                            time.sleep(.02)
                        assert marker.exists(), 'waiting for unrelated exit'
                    finally:
                        third.hold.set()
                    probe.communicate(timeout=8)
                assert len(second.seen)==1
                state=json.loads(status.read_bytes())
                rows={r['id']:r for r in state['paths']}
                assert rows[1]['using']==1 and rows[3]['using']==0
                marker.unlink()
                rows[3]['failures']=2
                status.write_text(json.dumps(state))
                third.down=True
                cycle()
                assert marker.exists()==(dns=='auto'), 'only invalidate AGH for DNS exits'
                assert all(row['using']==1 for row in json.loads(status.read_bytes())['paths'])
                first.down=third.down=False
        print('PASS independent selector completion, shared spare deduplication and DNS-aware cache refresh')
        for patch in [dict(backups=[dict(id=1,target=1)]),dict(backups=[dict(id=1,target=99)]),
                      dict(guard=3),dict(guard=False),dict(fast=0),dict(dns='typo')]:
            prior=profile.read_bytes()
            try: render(**patch)
            except AssertionError: pass
            else: raise AssertionError(patch)
            assert profile.read_bytes()==prior
        print('PASS invalid backup references, guards and DNS modes leave the catalog intact')
        # A pre-upgrade profile stores only the active address. Missing spare
        # addresses should be learned once, after DNS is ready, in RAM only.
        legacy=json.loads(saved)
        legacy['nodes'][1]['outbound']['server']='backup.example.org'
        profile.write_text(json.dumps(legacy))
        before=profile.read_bytes()
        sp.run([cli,'render'],check=True)
        assert (root/'peers-needed').exists() and not (root/'monitor').exists()
        sp.check_output([cli,'health'],timeout=10)
        assert (root/'reload').exists() and (root/'peers.json').exists()
        sp.run([cli,'render'],check=True)
        assert not (root/'peers-needed').exists() and (root/'monitor').exists()
        assert profile.read_bytes()==before
        assert 'backup.example.org' in json.loads((root/'config.json').read_text())['dns']['servers'][1]['predefined']
        print('PASS R32 spare migration learns endpoint addresses without rewriting the catalog')
        # Primary also pinned to a specific region, no matching spare.
        legacy['nodes'][1]['outbound']['tag']='Berlin'
        legacy['routing']['rules'].append(dict(country='JP',target=1))
        profile.write_text(json.dumps(legacy))
        sp.run([cli,'render'],check=True)
        assert 'experimental' not in json.loads((root/'config.json').read_bytes())
        print('PASS a primary assigned to a fixed region cannot borrow an unrelated regional exit')

        # Simulate R32 with a slow fixed exit before a working spare. The
        # first resolver timeout consumes the entire per-cycle budget.
        cold=json.loads(saved)
        cold['generation']=cold['revision']=4
        cold['routing']['backups']=[dict(id=1,target=2)]
        cold['nodes'][1]['outbound']['server']='standby.example.org'
        cold['nodes'][2]['outbound']['server']='slow-standby.test'
        cold['nodes'][1:]=reversed(cold['nodes'][1:])
        profile.write_text(json.dumps(cold))
        before=profile.read_bytes()
        sp.run([cli,'render'],check=True)
        assert not (root/'monitor').exists()
        for _ in range(2):
            sp.check_output([cli,'health'],timeout=15)
        assert 'standby.example.org' in json.loads((root/'peers.json').read_text())['entry']
        sp.run([cli,'render'],check=True)
        assert (root/'monitor').exists() and profile.read_bytes()==before
        print('PASS a slow fixed exit cannot starve standby DNS on subsequent rounds')

        # Legacy HTTP has no UDP transport even when "network" is absent.
        # Distinct display ports also need not imply distinct live endpoints.
        vless=dict(type='vless',server='127.0.0.1',server_port=8443,
                   uuid='2db7528a-1d5d-4e9e-9275-05687957a903')
        legacy_http=dict(type='http',server='127.0.0.1',server_port=8444)
        hy=dict(type='hysteria2',server='127.0.0.1',server_port=8443,
                password='test-only',tls=dict(enabled=True,server_name='test.example'),
                server_ports=['5432:5433'])
        for main, spare, allowed in [
                (vless,legacy_http,False),
                (vless,dict(vless,server='::ffff:127.0.0.1'),False),
                (hy,dict(hy,server_port=8444,server_ports=['5433:5434']),False),
                (hy,dict(hy,server_port=8444,server_ports=['5434:5435']),True),
                (dict(vless,network='tcp'),legacy_http,True)]:
            pair=json.loads(saved)
            pair['nodes']=[dict(id=1,outbound=dict(main,tag='Tokyo 01')),
                           dict(id=2,outbound=dict(spare,tag='Tokyo 02'))]
            pair['routing']=dict(enabled=False,rules=[],fallback=-1)
            profile.write_text(json.dumps(pair))
            assert not request(cli).get('unreadable')
            sp.run([cli,'render'],check=True)
            assert ('experimental' in json.loads((root/'config.json').read_bytes())) == allowed, (main,spare)
            prior=profile.read_bytes()
            change=dict(pair['routing'],backups=[dict(id=1,target=2)])
            result=sp.check_output([cli,json.dumps(dict(action='routing',revision=pair['revision'],routing=change))],text=True)
            reply=json.loads(result.split('\n',1)[1])
            assert reply['ok']==allowed,reply
            if not allowed:
                assert reply['error']=='Incompatible backup' and profile.read_bytes()==prior
        print('PASS automatic and manual backups preserve UDP, reject IP aliases and overlapping hopping ranges')


if __name__=='__main__':
    sp.run(['unshare','-Urn',sys.executable,'-B','-c','from health import run; import sys; run(*sys.argv[1:])',
            Path(sys.argv[1]).resolve(),str(os.stat('/proc/self/ns/net').st_ino)],
            cwd=Path(__file__).parent,check=True)
