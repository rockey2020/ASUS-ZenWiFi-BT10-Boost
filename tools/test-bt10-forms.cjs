// Run with Node, optionally passing the extracted firmware's www directory.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = process.argv[2] || path.join(__dirname, '../asuswrt/release/src/router/www');
const read = name => fs.readFileSync(path.join(root, name), 'utf8');
const field = value => ({value, focus() {}, select() {}});
function formTest(page, nextFunction, form) {
    const text = read(page);
    const start = text.indexOf('function validForm()');
    const end = text.indexOf('function ' + nextFunction + '(', start);
    assert(start >= 0 && end > start, page);
    const ctx = vm.createContext({
        document: {form}, alert() {}, dsl_support: false, amazon_wss_support: false,
        check_port_conflicts: () => false
    });
    vm.runInContext(read('validator.js'), ctx);
    // The tests exercise only numeric fields with otherwise valid forms.
    ctx.validator.stringSSID = ctx.validator.wlKey = () => true;
    vm.runInContext(text.slice(start, end), ctx);
    return ctx.validForm;
}
let count = 0;
const failed = [];
function check(form, validate, name, valid, invalid) {
    const saved = form[name].value;
    for (const value of valid.concat(invalid)) {
        form[name].value = value;
        if (validate() !== valid.includes(value)) failed.push({name, value});
        count++;
    }
    form[name].value = saved;
}
const iptv = {switch_wantag: field('manual'), switch_stb_x: field('0'), udpxy_enable_x: field('')};
const vids = [0, 1, 2].map(i => 'switch_wan' + i + 'tagid');
for (const name of vids) {
    iptv[name] = field('');
    iptv[name.replace('tagid', 'prio')] = field('0');
}
const validateIPTV = formTest('Advanced_IPTV_Content.asp', 'check_port_conflicts', iptv);
for (const name of vids)
    check(iptv, validateIPTV, name, ['', '2', '0020', '4094'],
          ['1', '4095', 'abc', '2.5', '2.0', ' 20', '2e2', '0x20', '+20']);
const guest = {
    wl_auth_mode_x: field('open'), wl_wep_x: field('0'), wl_key: field('1'),
    wl_expire_radio: [{checked: false}], bw_enabled_x: [{checked: true}],
    wl_bw_ul_x: field('10'), wl_bw_dl_x: field('10')
};
const validateGuest = formTest('Guest_network.asp', 'done_validating', guest);
for (const name of ['wl_bw_ul_x', 'wl_bw_dl_x'])
    check(guest, validateGuest, name, ['0.1', '.5', '2.5', '10', '10.25'],
          ['', 'abc', '0', '0.09', '-1', 'NaN', 'Infinity', '1e3', '0x10', '1.2.3', ' 5', '.']);
assert.deepEqual(failed, []);
console.log('PASS', count, 'manual VLAN ID and legacy guest bandwidth cases');

// The native AdGuard Home panel owns TCP 17300 only on a BT10 gateway.
const state = read('state.js');
const start = state.indexOf('function isPortConflict(');
const end = state.indexOf('var isNotIE', start);
assert(start >= 0 && end > start);
const portCheck = state.slice(start, end);
const portCtx = vm.createContext({
    nodm_support: true, WebDav_support: false, ssh_support: true, openvpnd_support: true
});
vm.runInContext(portCheck, portCtx);
for (const gateway of [true, false]) {
    portCtx.bt10AdGuardHome = gateway;
    for (const [service, proto] of [['ssh'], [undefined], ['openvpn', 'tcp-server'], ['openvpn', 'udp']]) {
        for (const value of ['17299', '17300', '017300', '17301']) {
            const message = portCtx.isPortConflict(value, service, proto);
            if (gateway && Number(value) === 17300 && proto !== 'udp')
                assert.match(message, /AdGuard Home/);
            else
                assert.equal(message, false);
        }
    }
}
console.log('PASS 32 panel port, role and TCP/UDP cases');

// Test the submit handlers too. These pages do not use the SSH/OpenVPN
// validator. In particular, udpxy's client-facing listener speaks HTTP.
const role = state.match(/var bt10AdGuardHome = .*;/)[0];
const iptvPage = read('Advanced_IPTV_Content.asp');
const roles = [['BT10', 'RT', '0'], ['BT10', 'RT', '1'], ['BT10', 'AP', '0'], ['OTHER', 'RT', '0']];
let portCases = 0;
for (const [model, mode, node] of roles) {
    let submitted, alertText, focused;
    const gateway = model === 'BT10' && mode === 'RT' && node === '0';
    const ctx = vm.createContext({
        based_modelid: model, re_mode: node, isSwMode: name => name === mode,
        alert: msg => { alertText = msg; }, showLoading() {},
        dsl_support: false, check_port_conflicts: () => false
    });
    vm.runInContext(role + '\n' + portCheck, ctx);
    assert.equal(ctx.bt10AdGuardHome, gateway);
    vm.runInContext(read('validator.js'), ctx);
    function checkPort(input, apply, reserved) {
        alertText = focused = null;
        submitted = false;
        input.focus = () => { focused = input; };
        apply();
        assert.equal(submitted, !reserved);
        if (reserved) {
            assert.match(alertText, /17300.*AdGuard Home/);
            assert.equal(focused, input);
        } else {
            assert.equal(alertText, null);
        }
        portCases++;
    }
    vm.runInContext(iptvPage.slice(iptvPage.indexOf('function validForm()'),
                                    iptvPage.indexOf('function check_port_conflicts(')), ctx);
    ctx.document = {form: iptv};
    for (const port of ['', '0', '1024', '17299', '17300', '17301', '65535']) {
        iptv.udpxy_enable_x = field(port);
        checkPort(iptv.udpxy_enable_x, () => { submitted = ctx.validForm(); }, gateway && port === '17300');
    }
    for (const page of ['cloud_settings.asp', 'Advanced_AiDisk_webdav.asp']) {
        const source = read(page);
        const legacy = page.startsWith('Advanced_');
        const from = source.indexOf(legacy ? 'function hideAll(' : 'function applyRule()');
        const to = source.indexOf('</script>', from);
        assert(from >= 0 && to > from);
        vm.runInContext(source.slice(from, to), ctx);
        for (const protocol of ['http', 'https']) {
            const name = 'webdav_' + protocol + '_port';
            const single = protocol === 'http' ? '0' : '1';
            // Also cover BOTH, switching off the service, and a second listener irrespective of the access mode.
            const settings = legacy ? [['1', single], ['1', '2'], ['0', single],
                                       ['1', single === '0' ? '1' : '0']] : [['1', '2']];
            for (const [enable, selected] of settings) {
                for (const port of ['17299', '17300', '17301']) {
                    const form = {
                        webdav_lock_times: field('5'), webdav_lock_interval: field('5'),
                        webdav_http_port: field('8082'), webdav_https_port: field('443'),
                        enable_webdav: field(enable), st_webdav_mode: field(selected),
                        next_page: field(''), submit() { submitted = true; }
                    };
                    form[name].value = port;
                    ctx.document = {form, getElementById: () => ({style: {}}), createElement: () => ({})};
                    const children = new Set();
                    form.appendChild = n => children.add(n);
                    form.removeChild = n => assert.ok(children.delete(n));
                    if (legacy) {
                        ctx.hideAll(enable);
                        if (enable === '1') {
                            const active = gateway || selected === single || (selected === '2' && single === '1');
                            assert.equal(form[name].disabled, !active);
                        }
                    }
                    const reserved = gateway && port === '17300' && enable === '1';
                    checkPort(form[name], ctx.applyRule, reserved);
                    assert.equal(children.size, 0);
                }
            }
        }
    }
}
console.log('PASS', portCases, 'AiCloud, AiDisk and IPTV proxy submissions, disabled controls and warnings');

// Account recovery submits through the same form as ordinary configuration.
// It must still work without saving unvalidated, possibly conflicting drafts.
let unlockCases = 0;
const cloud = read('cloud_settings.asp');
const unlock = cloud.slice(cloud.indexOf('function unlockAcc('), cloud.indexOf('</script>', cloud.indexOf('function unlockAcc(')));
for (const gateway of [true, false]) {
    for (const locked of [true, false]) {
        for (const script of ['restart_webdav', 'restart_setting_webdav']) {
            let submitted;
            const form = {webdav_acc_lock: field('1'), action_mode: field('apply'),
                          action_script: field(script), enable_webdav_lock: field(locked ? '1' : '0'),
                          webdav_lock_times: field('5'), webdav_lock_interval: field('10'),
                          webdav_http_port: field('17300'), webdav_https_port: field('443')};
            form.webdav_lock_times.disabled = form.webdav_lock_interval.disabled = !locked;
            const payload = () => Object.fromEntries(Object.keys(form).filter(k =>
                k !== 'submit' && !form[k].disabled).map(k => [k, String(form[k].value)]));
            form.submit = () => { submitted = payload(); };
            const restored = {...payload(), webdav_acc_lock: '0'};
            vm.runInNewContext(unlock + '\nunlockAcc();', {
                document: {form}, bt10AdGuardHome: gateway, showLoading() {}
            });
            assert.deepEqual(submitted, gateway ?
                {webdav_acc_lock: '0', action_mode: 'apply', action_script: script} : restored);
            assert.deepEqual(payload(), restored);
            unlockCases++;
        }
    }
}
console.log('PASS', unlockCases, 'AiCloud account unlock, form isolation and disabled state');

// The legacy VPN page hides managed DNS controls, so changing DNS must
// not silently relabel a saved route as a custom client access policy.
const vpn = read('Advanced_VPN_OpenVPN.asp');
const radios = state.slice(state.indexOf('function getRadioValue('), state.indexOf('function calGDpostion('));
const display = vpn.slice(vpn.indexOf('function updateVpnServerClientAccess('), vpn.indexOf('function exportCert('));
const radio = value => [{value, checked: true}];
const vpnCtx = vm.createContext({$: () => ({css() {}})});
vm.runInContext(radios + '\n' + display, vpnCtx);
let accessCases = 0;
for (const gateway of [false, true]) {
    vpnCtx.bt10AdGuardHome = gateway;
    for (const plan of ['0', '1']) for (const route of ['0', '1']) {
        for (const dns of ['0', '1']) for (const push of ['0', '1']) {
            const choices = ['0', '1', '2'].map(field);
            vpnCtx.document = {form: {
                vpn_server_plan: radio(plan), vpn_server_rgw: radio(route),
                vpn_server_x_dns: radio(dns), vpn_server_pdns: radio(push),
                vpn_server_client_access: choices
            }};
            vpnCtx.updateVpnServerClientAccess();
            const custom = plan === '0' || (!gateway && (route !== dns || route !== push));
            assert.equal(vpnCtx.getRadioValue(choices), custom ? '2' : route);
            accessCases++;
        }
    }
}
console.log('PASS', accessCases, 'legacy OpenVPN saved routes and custom policies');

if (process.argv[2]) {
    const languageNames = text => text.split(/\r?\n/).filter(line => /^LANG_[A-Z]{2}=/.test(line));
    const original = languageNames(fs.readFileSync(path.join(__dirname, '../asuswrt/release/src/router/www/Lang_Hdr'), 'utf8'));
    const installed = languageNames(read('Lang_Hdr.txt'));
    assert.deepEqual(installed.slice().sort(), original.sort());
    assert.equal(installed[0], 'LANG_EN=English');
    console.log('PASS', installed.length, 'firmware language names in UTF-8');
}
