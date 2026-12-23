#!/usr/bin/env python3
"""Test the C UDP scheduler over real VLESS tunnels in a network namespace.

Usage: python3 -B health_udp.py /path/to/sing-box
The NTP destination is assigned to loopback. There is no Internet route.
"""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shlex
import socket
import socketserver
import subprocess as sp
import sys
import tempfile
import time

from proxy import SOURCE, fixture, network

ADDRESS = '162.159.200.1'
UUID = '2db7528a-1d5d-4e9e-9275-05687957a903'


class Echo(socketserver.BaseRequestHandler):
    def handle(self):
        data, sock = self.request
        assert len(data) == 48 and data[0] == 0x23 and not any(data[1:40])
        assert any(data[40:]) and data[40:] not in self.server.seen
        self.server.seen.append(data[40:])
        if self.server.silent:
            return
        response = bytearray(48)
        response[0] = 0x24
        response[24:32] = data[40:]
        if self.server.bad:
            response[24] ^= 1
        sock.sendto(response, self.client_address)


def build(tmp):
    runner = tmp/'test'
    flags = os.environ.get('JSON_C_FLAGS') or sp.check_output(
        ['pkg-config', '--cflags', '--libs', 'json-c'], text=True)
    sp.run(['cc', '-std=gnu99', '-I', SOURCE, '-x', 'c', '-', '-x', 'none',
            '-o', runner, *shlex.split(flags), '-lssl', '-lcrypto'], check=True, text=True, input=r'''
#include <config.c>
int main(int argc, char **argv) {
    Json *root=parse(argv[1]), *obj=parse(argv[2]);
    if (!root || !obj) return 1;
    if (argc==3) {
        if (!(get(obj,"enabled") ? health_config(root,obj) : health_udp_config(root,obj))) return 2;
        puts(encode(root));
    } else {
        health_udp_cycle(root,obj,atoi(argv[3]));
        puts(encode(obj));
    }
    return 0;
}
''')
    return runner


def run(box, original):
    with ExitStack() as stack:
        network(stack, original)
        work = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        runner = build(work)
        sp.run(['ip', 'addr', 'add', ADDRESS + '/32', 'dev', 'lo'], check=True)
        ntp = fixture(stack, socketserver.UDPServer((ADDRESS, 123), Echo))
        ntp.bad = ntp.silent = False

        # Exercise the actual controller/selector generator separately from
        # the deliberately unsupported synthetic members checked below.
        def group(target):
            nodes = [dict(id=i, outbound=dict(type='vless', uuid=UUID, server='127.0.0.1',
                                               server_port=20100+i)) for i in (1, 2)]
            policy = dict(enabled=True, active=1, nodes=nodes,
                          routing=dict(backups=[dict(id=1, target=target)]))
            runtime = dict(inbounds=[], route=dict(rules=[]), outbounds=[
                dict(item['outbound'], tag=tag) for item, tag in zip(nodes, ['proxy', 'proxy-2'])])
            return json.loads(sp.check_output([runner, json.dumps(runtime), json.dumps(policy)]))

        disabled = group(0)
        assert not disabled['inbounds'] and 'experimental' not in disabled
        enabled = group(2)
        api = enabled['experimental']['clash_api']
        assert api['external_controller'] == '127.0.0.1:17896' and len(api['secret']) == 48
        groups = {x['tag']: x for x in enabled['outbounds']}
        assert groups['proxy']['outbounds'] == ['line-1', 'line-2']
        assert groups['line-1']['server_port'] == 20101 and groups['line-2']['server_port'] == 20102
        assert [x['tag'] for x in enabled['inbounds']] == ['udp-test-1', 'udp-test-2']
        print('PASS private controller with two physical paths, no probe without a standby')

        peers = [dict(id=i, outbound=dict(type='vless')) for i in range(1, 8)]
        peers[2]['outbound']['type'] = 'hysteria2'
        peers[3]['outbound']['network'] = 'tcp'
        peers[4]['outbound']['type'] = 'socks'
        peers[5]['outbound']['type'] = 'http'
        root = dict(route={'rules': [dict(action='reject')]}, inbounds=[],
                    outbounds=[dict(type='selector', tag='group-' + str(i),
                                    outbounds=['line-1', f'line-{i}']) for i in range(2, 7)])

        def render():
            return json.loads(sp.check_output([runner, json.dumps(root), json.dumps(dict(nodes=peers))]))

        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as busy:
            busy.bind(('127.0.0.1', 17920))
            assert [x['listen_port'] for x in render()['inbounds']] == [17921, 17922]
        root = render()
        listeners = root['inbounds']
        assert [x['listen_port'] for x in listeners] == [17920, 17921, 17922]
        assert all(x['listen'] == '127.0.0.1' and x['network'] == 'udp' and x['bind_interface'] == 'lo'
                   and x['override_address'] == ADDRESS and x['override_port'] == 123 for x in listeners)
        assert [r['outbound'] for r in root['route']['rules'][:-1]] == ['line-1', 'line-2', 'line-3']
        print('PASS loopback-only UDP ports, occupied socket, protocol eligibility and physical routing')

        # Use VLESS transport on all three fixture lines after verifying that
        # a Hysteria 2 member is also scheduled. No real credentials or WAN.
        root['outbounds'] = []
        for i in range(1, 4):
            root['outbounds'].append(dict(type='vless', tag=f'line-{i}', server='127.0.0.1',
                                          server_port=20100+i, uuid=UUID))
            root['inbounds'].append(dict(type='vless', tag=f'local-{i}', listen='127.0.0.1',
                                         listen_port=20100+i, users=[dict(uuid=UUID)]))
            root['route']['rules'].insert(-1, dict(inbound=f'local-{i}', action='route', outbound='local-ntp'))
        root['outbounds'].append(dict(type='direct', tag='local-ntp'))
        config = work/'config.json'
        config.write_text(json.dumps(root))
        with tempfile.TemporaryFile(mode='w+') as logs:
            core = sp.Popen([box, 'run', '-c', config], stdout=logs, stderr=logs)
            try:
                for _ in range(300):
                    if core.poll() is not None:
                        logs.seek(0)
                        raise RuntimeError(logs.read())
                    # sing-box opens the diagnostic sockets before the fixture
                    # VLESS listeners. Sending before both are ready loses a probe.
                    udp = Path('/proc/net/udp').read_text()
                    tcp = {int(row.split()[1].split(':')[-1], 16)
                           for row in Path('/proc/net/tcp').read_text().splitlines()[1:]
                           if row.split()[3] == '0A'}
                    if (all(f':{port:04X} ' in udp for port in range(17920, 17923))
                            and {20101, 20102, 20103} <= tcp):
                        break
                    time.sleep(.02)
                else:
                    raise RuntimeError('UDP listeners did not start')
                state = dict(paths=[dict(id=1, backup=2, using=0), dict(id=3, backup=4, using=1)])

                def cycle(now):
                    nonlocal state
                    state = json.loads(sp.check_output([runner, json.dumps(root), json.dumps(state), str(now)]))
                    assert [row['using'] for row in state['paths']] == [0, 1]
                    return [(row['udp'], row['spare_udp']) for row in state['paths']]

                assert cycle(100) == [(1, 1), (-1, -1)], state
                assert len(ntp.seen) == 2
                ntp.bad = True
                assert cycle(115) == [(1, 1), (0, -1)], state
                assert cycle(219) == [(1, 1), (0, -1)] and len(ntp.seen) == 3
                assert cycle(220) == [(0, 0), (0, -1)] and len(ntp.seen) == 5
                ntp.bad = False
                assert cycle(235) == [(0, 0), (1, -1)] and len(ntp.seen) == 6
                print('PASS real VLESS UDP, nonce rejection, 120s spacing, two per round and no route change')
                ntp.silent = True
                before = time.monotonic()
                assert cycle(340) == [(0, 0), (1, -1)] and len(ntp.seen) == 8
                elapsed = time.monotonic() - before
                assert 1.9 <= elapsed < 3.5, elapsed
                print('PASS two silent UDP paths share a single two-second deadline')
            finally:
                core.terminate()
                core.wait(timeout=10)


if __name__ == '__main__':
    if len(sys.argv) != 2 or not __debug__:
        sys.exit('Usage: python3 -B health_udp.py /path/to/sing-box')
    sp.run(['unshare', '-Urn', sys.executable, '-B', '-c',
            'from health_udp import run; import sys; run(*sys.argv[1:])',
            Path(sys.argv[1]).resolve(strict=True), str(os.stat('/proc/self/ns/net').st_ino)],
           check=True, cwd=Path(__file__).resolve().parent)
