#!/usr/bin/env python3
"""Exercise the BT10 status handler and the actual QoS controls in Chromium."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.parse import unquote, urlsplit

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1] / 'asuswrt/release/src/router'
WWW = Path(os.environ.get('BT10_WWW', ROOT / 'www'))
QUEUE = 'bt10_sqm'
MLO = 'bt10_mlo_latency'
KEYS = [QUEUE, QUEUE + '_up', QUEUE + '_down', MLO]
ORIGIN = 'http://router.test'
CODE = r'''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static int nvram_get_int(const char *name) {
    const char *v = getenv(name);
    return v ? atoi(v) : 0;
}
static int nvram_match(const char *name, const char *v) { return nvram_get_int(name)==atoi(v); }
static int is_router_mode(void) { return !nvram_get_int("ap"); }
static long uptime(void) { return 100; }
#include "bt10_latency_status.h"
int main(void) { bt10_latency_status(NULL, stdout); }
'''


def run(directory):
    binary = directory / 'status'
    subprocess.run(['cc', '-Wall', '-Wextra', '-Werror', '-I', ROOT / 'httpd',
                    f'-DBT10_RUN_DIR="{directory}"', '-x', 'c', '-', '-o', binary],
                   input=CODE, text=True, check=True)
    registry = (ROOT / 'httpd/web.c').read_text()
    assert re.search(r'\{ "bt10_latency.cgi", .*NULL, bt10_latency_status, do_auth \}', registry)
    defaults = (ROOT / 'shared/defaults.c').read_text()
    for key in KEYS:
        assert f'{{ "{key}", "0",' in defaults
    state = dict.fromkeys(KEYS, '0')
    state['qos_enable'] = '1'
    qfile = directory / 'bt10-sqm.status'
    mfile = directory / 'bt10-mlo-latency.status'

    def read(**other):
        return json.loads(subprocess.check_output([binary], env={**state, **other}))

    assert read(ap='1') == read(re_mode='1') == {}
    assert read()['sqm'] is None and read()['mlo'] is None
    for wan, stamp in [('eth0', 69), ('eth0', 101), ('eth0"bad', 99), ('<br>', 99)]:
        qfile.write_text(f'active {wan} 1 9500 0 20 99 -1 {stamp}\n')
        assert read()['sqm'] is None
    for line in ('2 1 2 2 1 1 69', '2 1 2 1 2 0 97', '2 1 2 2 1 0 97 extra'):
        mfile.write_text(line)
        assert read()['mlo'] is None
    qfile.write_text('active ppp0 1 9500 0 35 98 -1 97\n')
    mfile.write_text('2 1 2 2 1 1 95\n')
    assert read()['sqm']['tx'] == 98 and read()['mlo']['assisted'] == 1
    print('PASS authenticated route, mode checks, absent, invalid, stale and fresh status')

    page_source = (WWW / 'QoS_EZQoS.asp').read_text()
    assert '/js/bt10_latency.js' in page_source and 'initBt10Latency();' in page_source
    rows = re.findall(r'<tr class="bt10-latency".*?</tr>', page_source, re.S)
    assert len(rows) == 2
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get('CHROMIUM') or shutil.which('chromium'))
        for model, mode, node, lang in [('BT10', 'AP', '0', 'CN'), ('BT10', 'RT', '1', 'CN'),
                                         ('OTHER', 'RT', '0', 'EN'), ('BT10', 'RT', '0', 'CN'),
                                         ('BT10', 'RT', '0', 'EN')]:
            active = model == 'BT10' and mode == 'RT' and node == '0'
            events, errors, reads = [], [], []
            page = browser.new_page(viewport=dict(width=720, height=640))
            page.on('pageerror', lambda e: errors.append(str(e)))

            def route(r):
                req = r.request
                path = urlsplit(req.url).path
                if path == '/':
                    return r.fulfill(content_type='text/html', body=f"""
                    <meta charset="utf-8"><script src="/js/jquery.js"></script>
                    <script src="/js/bt10_latency.js"></script>
                    <form><input id="preferred_lang" type="hidden" value="{lang}">
                    <table><tbody>{''.join(rows)}</tbody></table></form>
                    <script>var based_modelid="{model}", re_mode="{node}";
                    function isSwMode(m) {{ return m==="{mode}"; }} initBt10Latency();</script>""")
                if path in ('/js/jquery.js', '/js/bt10_latency.js'):
                    return r.fulfill(path=WWW / path[1:])
                if path == '/bt10_latency.cgi':
                    assert req.method == 'GET'
                    reads.append(1)
                    return r.fulfill(json=read())
                if path == '/applyapp.cgi':
                    assert req.method == 'POST'
                    data = json.loads(unquote(req.post_data))
                    events.append(data)
                    if len(events) != 4:  # acknowledge once without actually saving
                        state.update({k: data[k] for k in KEYS if k in data})
                    return r.fulfill(json={'modify': '1'})
                return r.abort()

            page.route('**/*', route)
            page.goto(ORIGIN)
            field = lambda name: page.locator('#' + name)
            save = field('bt10SaveQueue')
            if not active:
                expect(field('bt10Queue')).to_be_hidden()
                assert not reads and not errors
            elif lang == 'CN':
                expect(save).to_be_enabled()
                field(QUEUE).select_option('1')
                expect(save).to_be_disabled()
                expect(field('bt10Conflict')).to_contain_text('QoS')
                state['qos_enable'] = '0'
                field('bt10Refresh').click()
                expect(save).to_be_enabled()
                field(QUEUE).select_option('1')
                for raw in ('0', '', '1', '-5', '0.5', '1e3', '63', '10000001', '9;id'):
                    field('bt10_sqm_up').fill(raw)
                    save.click()
                    assert field('bt10Message').inner_text() and not events
                field('bt10_sqm_up').fill('9500')
                save.click()
                expect(field('bt10QueueStatus')).to_contain_text('98%')
                assert events == [dict(bt10_sqm='1', bt10_sqm_up='9500', bt10_sqm_down='0',
                                       action_mode='apply', rc_service='restart_bt10sqm')]
                field(MLO).select_option('2')
                field('bt10SaveMlo').click()
                expect(field('bt10MloStatus')).to_contain_text('暂缓移除 1')
                assert events[-1] == dict(bt10_mlo_latency='2', action_mode='apply')
                field(QUEUE).select_option('2')
                field('bt10_sqm_up').fill('0')
                field('bt10_sqm_down').fill('10000000')
                qfile.write_text('bypass eth0 2 0 10000000 45 -1 34 97\n')
                save.click()
                expect(field('bt10QueueStatus')).to_contain_text('已回退')
                field(QUEUE).select_option('0')
                save.click()
                expect(field('bt10Message')).to_contain_text('无法确认')
                expect(save).to_be_disabled()
                field('bt10Refresh').click()
                expect(field(QUEUE)).to_have_value('2')
                field(QUEUE).select_option('0')
                save.click()
                expect(field('bt10Message')).to_have_text('设置已保存。')
                assert state[QUEUE] == '0' and state['bt10_sqm_down'] == '10000000'
            else:
                expect(save).to_be_enabled()
                expect(field(MLO)).to_have_value('2')
                expect(field('bt10MloStatus')).to_contain_text('Deferred 1')
            assert not errors, errors
            page.close()
        browser.close()
    print('PASS Chromium model gating, languages, QoS conflict, invalid input, separate saves, rollback and readback')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as d:
        run(Path(d))
