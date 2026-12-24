#!/usr/bin/env python3
"""Exercise the BT10 status handler and the actual QoS controls in Chromium."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.parse import parse_qs, unquote, urlsplit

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
static int nvram_match(const char *name, const char *v) {
    const char *stored = getenv(name);
    return stored && !strcmp(stored, v);
}
#ifdef RTCONFIG_BWDPI
#define INDEX_ADAPTIVE_QOS 1
static int dump_dpi_support(int feature) {
    return feature == INDEX_ADAPTIVE_QOS && nvram_get_int("adaptive");
}
#endif
static int is_router_mode(void) { return !nvram_get_int("ap"); }
static long uptime(void) { return 100; }
#include "bt10_latency_status.h"
int main(void) { bt10_latency_status(NULL, stdout); }
'''


# The inline QoS script, forms, switch widget, validation and saves run
# unmodified. Supply the router globals normally provided by external modules.
ROUTER = r'''
var wl_info={},gn_array_2g=[],gn_array_5g=[],gn_array_5g_2=[],
  httpApi={nvramGet:function(){return {};}},FAQ_List=[],reset_wan_to_fo={check_status:function(){return true;},change_status:false},
  dualWAN_support=true,mtwancfg_support=true,adaptiveqos_support=true,router_boost_support=false,
  amazon_wss_support=false,pm_support=false,geforceNow_support=false,downsize_4m_support=false,
  downsize_8m_support=false,isOpera=false,isFirefox=false,lantiq_support=false,Rawifi_support=false,
  qca_support=false,mtk_support=false;
function wanlink_statusstr(){return "Connected";}
function get_faq_index(){return 0;}
function show_menu(){window.menuShown=true;}
function unload_body(){}
function showLoading(){}
function showDropdownClientList(){}
function add_option(el,text,value){el.add(new Option(text,value));}
'''


def render_qos(page, lang):
    if (WWW / 'Lang_Hdr.txt').exists():
        dictionary = (WWW / f'{lang}.dict').read_text().split('\n')
        page = re.sub(r'<#(\d+)#>', lambda m: dictionary[int(m[1])], page)
    nvram = dict(wans_dualwan='wan none', qos_enable='1', qos_type='1', qos_obw='0', qos_ibw='0',
                 rb_enable='0', re_rb_enable='0', TM_EULA='1', ctf_fa_mode='0', preferred_lang=lang)
    page = re.sub(r'<%\s*nvram_get\("([^"]+)"\);\s*%>', lambda m: nvram.get(m[1], ''), page)
    return re.sub(r'<%.*?%>', '', page)


def compile_status(directory, binary, *flags):
    subprocess.run(['cc', *flags, '-Wall', '-Wextra', '-Werror', '-I', ROOT / 'httpd',
                    f'-DBT10_RUN_DIR="{directory}"', '-x', 'c', '-', '-o', binary],
                   input=CODE, text=True, check=True)


def run(directory):
    binary = directory / 'status'
    compile_status(directory, binary)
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
    for dpi in [False, True]:
        if dpi:
            compile_status(directory, binary, '-DRTCONFIG_BWDPI')
        assert read()['qos'] == 1 and read(qos_enable='0')['qos'] == 0
        assert read(qos_enable='0', rb_enable='1')['qos'] == 1
        assert read(qos_enable='0', rog_enable='1')['qos'] == 1
        assert read(qos_enable='0', rog_enable='1', adaptive='1')['qos'] == int(not dpi)
    for wan, stamp in [('eth0', 69), ('eth0', 101), ('eth0"bad', 99), ('<br>', 99)]:
        qfile.write_text(f'active {wan} 1 9500 0 20 99 -1 {stamp}\n')
        assert read()['sqm'] is None
    for tx, rx in [(101, 100), (0, 9999), (-2, -1), (100, -2)]:
        qfile.write_text(f'active eth0 1 9500 8500 100 {tx} {rx} 97\n')
        assert read()['sqm'] is None
    for line in ('2 1 2 2 1 1 69', '2 1 2 1 2 0 97', '2 1 2 2 1 0 97 extra',
                 '0 1 1 1 1 0 97', '1 1 1 1 1 1 97', '2 0 2 2 1 1 97', '2 1 7 0 0 0 97'):
        mfile.write_text(line)
        assert read()['mlo'] is None
    # SmartHaul publishes observation without the OEM algorithm, but only
    # assists when both the requested mode and the OEM algorithm permit it.
    for mode, oem in [(1, 0), (1, 1), (2, 0), (2, 1)]:
        mfile.write_text(f'{mode} {oem} 6 6 6 0 70\n')
        assert read()['mlo']['ready'] == 6
    qfile.write_text('cleanup - 0 0 0 0 -1 -1 100\n')
    assert read()['sqm']['state'] == 'cleanup'
    qfile.write_text('active ppp0 1 9500 8500 100 100 0 70\n')
    assert read()['sqm']['tx'] == 100
    qfile.write_text('active ppp0 1 9500 0 35 98 -1 97\n')
    mfile.write_text('2 1 2 2 1 1 95\n')
    assert read()['sqm']['tx'] == 98 and read()['mlo']['assisted'] == 1
    print('PASS authenticated route, mode checks, absent, invalid, stale and fresh status')

    page_source = (WWW / 'QoS_EZQoS.asp').read_text()
    assert '/js/bt10_latency.js' in page_source and 'initBt10Latency();' in page_source
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get('CHROMIUM') or shutil.which('chromium'))
        for model, mode, node, lang in [('BT10', 'AP', '0', 'CN'), ('BT10', 'RT', '1', 'CN'),
                                         ('OTHER', 'RT', '0', 'EN'), ('BT10', 'RT', '0', 'CN'),
                                         ('BT10', 'RT', '0', 'EN')]:
            active = model == 'BT10' and mode == 'RT' and node == '0'
            events, errors, reads, stock = [], [], [], []
            ack = {'modify': '1'}
            skip_write = False
            page = browser.new_page(viewport=dict(width=1152, height=900))
            page.on('pageerror', lambda e: errors.append(str(e)))

            def route(r):
                req = r.request
                path = urlsplit(req.url).path
                if path == '/QoS_EZQoS.asp':
                    return r.fulfill(content_type='text/html', body=render_qos(page_source, lang))
                if path in ('/js/jquery.js', '/js/bt10_latency.js', '/validator.js',
                            '/switcherplugin/jquery.iphone-switch.js', '/index_style.css', '/form_style.css'):
                    return r.fulfill(path=WWW / path[1:])
                if path == '/state.js':
                    return r.fulfill(content_type='text/javascript', body=ROUTER + f'''
                        var based_modelid="{model}", re_mode="{node}";
                        function isSwMode(m) {{ return m==="{mode}"; }}''')
                if path.endswith('.js'):
                    return r.fulfill(content_type='text/javascript', body='')
                if path == '/start_apply.htm':
                    assert req.method == 'POST'
                    stock.append(parse_qs(req.post_data))
                    return r.fulfill(content_type='text/html', body='OK')
                if path == '/bt10_latency.cgi':
                    assert req.method == 'GET'
                    reads.append(1)
                    return r.fulfill(json=read())
                if path == '/applyapp.cgi':
                    assert req.method == 'POST'
                    data = json.loads(unquote(req.post_data))
                    events.append(data)
                    if not skip_write:
                        state.update({k: data[k] for k in KEYS if k in data})
                    return r.fulfill(json=ack)
                return r.abort()

            page.route('**/*', route)
            page.goto(ORIGIN + '/QoS_EZQoS.asp')
            assert page.evaluate('window.menuShown') and not errors, errors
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
                # Disable OEM QoS using the stock switch and original apply path.
                field('radio_qos_enable').click()
                expect(page.locator('[name=qos_enable]')).to_have_value('0')
                with page.expect_response('**/start_apply.htm'):
                    page.evaluate('submitQoS()')
                assert stock[0]['qos_enable'] == ['0'] and not events
                assert not any(k.startswith('bt10') for k in stock[0])
                assert stock[0]['action_script'] == ['restart_qos;restart_firewall;']
                state['qos_enable'] = '0'
                state['rog_enable'] = '1'
                field('bt10Refresh').click()
                expect(field(QUEUE)).to_have_value('0')
                field(QUEUE).select_option('1')
                expect(save).to_be_disabled()
                expect(field('bt10Conflict')).to_contain_text('设备加速器')
                state['rog_enable'] = '0'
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
                skip_write = True  # acknowledge once without actually saving
                field(QUEUE).select_option('0')
                save.click()
                expect(field('bt10Message')).to_contain_text('无法确认')
                skip_write = False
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
                # Independent saves refresh untouched values changed by another
                # session, but retain local edits to the other section.
                state[MLO] = '1'
                field(QUEUE).select_option('1')
                field('bt10_sqm_up').fill('9500')
                save.click()
                expect(field(MLO)).to_have_value('1')
                state.update(bt10_sqm='2', bt10_sqm_up='23456', bt10_sqm_down='0')
                field(MLO).select_option('2')
                field('bt10SaveMlo').click()
                expect(field(QUEUE)).to_have_value('2')
                expect(field('bt10_sqm_up')).to_have_value('23456')
                field('bt10_sqm_up').fill('45678')
                field(MLO).select_option('1')
                field('bt10SaveMlo').click()
                expect(save).to_be_enabled()
                expect(field('bt10_sqm_up')).to_have_value('45678')
                assert state['bt10_sqm_up'] == '23456'
                state.update(bt10_sqm='99', bt10_mlo_latency='-1')
                field('bt10Refresh').click()
                expect(field('bt10MloStatus')).to_contain_text('Invalid saved mode')
                expect(field('bt10QueueStatus')).to_contain_text('Invalid saved mode')
                expect(field('bt10SaveMlo')).to_be_disabled()
                expect(save).to_be_disabled()
                field(MLO).select_option('0')
                field('bt10SaveMlo').click()
                expect(field('bt10Message')).to_contain_text('Settings saved')
                assert state[MLO] == '0' and state[QUEUE] == '99'
                field(QUEUE).select_option('0')
                save.click()
                expect(save).to_be_enabled()
                assert state[QUEUE] == '0'
                # A malformed response must not report a successful reapply.
                ack.clear()
                save.click()
                expect(field('bt10Message')).to_contain_text('Could not verify')
                expect(save).to_be_disabled()
            assert len(stock) == int(active and lang == 'CN')
            assert not errors, errors
            page.close()
        browser.close()
    print('PASS Chromium full QoS form, role/language gating, stock submit, QoS and Gear Accelerator, '
          'saved modes, independent drafts, rollback and readback')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as d:
        run(Path(d))
