#!/usr/bin/env python3
"""Test the real dashboard, API, flash preferences and proxy transitions offline."""
from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time

PACKAGE = Path(__file__).resolve().parents[1]
RC = PACKAGE.parent / 'rc'


def api(path, data=None, cookie='', status=(200,), host='127.0.0.1'):
    conn = http.client.HTTPConnection(host, 17300, timeout=18)
    try:
        headers = {'Content-Type': 'application/json', 'Cookie': cookie}
        conn.request('GET' if data is None else 'POST', path,
                     None if data is None else json.dumps(data), headers)
        r = conn.getresponse()
        text = r.read()
        assert r.status in status, (path, r.status, text[:250])
        if path == '/control/login' and r.status == 200:
            return r.getheader('Set-Cookie').split(';')[0]
        if r.status == 200 and text and r.getheader('Content-Type', '').startswith('application/json'):
            return json.loads(text)
        return text
    finally:
        conn.close()


def main(binary, original):
    assert str(os.stat('/proc/self/ns/net').st_ino) != original
    sp.run(['ip', 'link', 'set', 'lo', 'up'], check=True)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        store = root/'private'
        doc = (PACKAGE/'AdGuardHome.yaml').read_text()
        doc = doc[:doc.index('filters:\n')] + 'filters: []\n' + doc[doc.index('filtering:\n'):]
        doc = doc.replace('filters_update_interval: 24', 'filters_update_interval: 0')
        helper = root/'transform'
        sp.run(['cc', '-I', RC, '-x', 'c', '-', '-o', helper], check=True, text=True, input=r'''
#include <stdio.h>
#include <string.h>
#include "bt10_doh.h"
int main(void) {
    char buf[4096] = {0};
    if (!fread(buf,1,sizeof(buf)-1,stdin) || bt10_doh_proxy_config(buf, sizeof(buf))) return 1;
    return fputs(buf,stdout)<0;
}
''')
        stamped = sp.check_output([helper], input=doc, text=True)

        @contextmanager
        def launch(proxy):
            # Recreate the volatile work directory just like a power cycle.
            with tempfile.TemporaryDirectory(dir=tmp) as wd:
                yaml = Path(wd)/'AdGuardHome.yaml'
                yaml.write_text(stamped if proxy else doc)
                env = dict(os.environ, BT10_AGH_DIR=str(store), BT10_AGH_PROXY=str(int(proxy)))
                cmd = [binary,'-w',wd,'-c',yaml,'--no-check-update']
                proc = sp.Popen(cmd, env=env)
                try:
                    for _ in range(180):
                        assert proc.poll() is None
                        try:
                            assert b'<html' in api('/login.html').lower()
                            break
                        except ConnectionRefusedError:
                            time.sleep(0.1)
                    else:
                        raise AssertionError('dashboard not ready')
                    for addr in ['127.0.0.1', '::1']:
                        api('/control/status', status=(401,), host=addr)
                    key = api('/control/login', {'name':'admin','password':'admin'})
                    assert key.startswith('agh_session=')
                    def control(name, data=None, **kwargs):
                        return api('/control/'+name, data, key, **kwargs)
                    for _ in range(100):
                        stat = control('status')
                        if stat['running']:
                            break
                        time.sleep(.15)
                    assert stat['running'] and not stat['dhcp_available']
                    control('dhcp/set_config', {'enabled':True}, status=(404,405,403))
                    yield control
                finally:
                    proc.terminate()
                    proc.wait(timeout=20)

        rule = '||bt10-blocked.example^'
        direct = ['https://dns.example.org/dns-query']
        with launch(False) as control:
            control('filtering/set_rules', {'rules':[rule]})
            control('dns_config', {'upstream_dns':direct})
            assert control('dns_info')['upstream_dns'] == direct
            assert control('filtering/status')['user_rules'] == [rule]
            saved = store/'settings.yaml'
            assert saved.stat().st_mode & 0o077 == 0
            assert all(s not in saved.read_text() for s in ('password:', 'bind_hosts:', 'sdns://', 'users:'))
            print('PASS login, dual-stack HTTP, DHCP locked, private preferences')
        with launch(True) as control:
            assert control('filtering/status')['user_rules'] == [rule]
            stamps = control('dns_info')['upstream_dns']
            assert len(stamps)==3 and all(x.startswith('sdns://') for x in stamps)
            control('dns_config', {'upstream_dns':['9.9.9.9']}, status=(409,))
            control('test_upstream_dns', {'upstream_dns':['9.9.9.9']}, status=(409,))
            control('filtering/set_rules', {'rules':[rule, '||more.example^']})
            assert 'sdns://' not in saved.read_text()
            print('PASS managed proxy, no direct override, saved filter edit')
        with launch(False) as control:
            assert control('dns_info')['upstream_dns'] == direct
            assert control('filtering/status')['user_rules'] == [rule,'||more.example^']
            print('PASS power-cycle retention, direct upstreams restored')


if __name__ == '__main__':
    if len(sys.argv) == 3:
        main(*sys.argv[1:])
    else:
        sp.run(['unshare','-Urn',sys.executable,'-B',__file__,
                str(Path(sys.argv[1]).resolve(strict=True)),str(os.stat('/proc/self/ns/net').st_ino)],
               check=True)
