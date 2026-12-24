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

if (process.argv[2]) {
    const languageNames = text => text.split(/\r?\n/).filter(line => /^LANG_[A-Z]{2}=/.test(line));
    const original = languageNames(fs.readFileSync(path.join(__dirname, '../asuswrt/release/src/router/www/Lang_Hdr'), 'utf8'));
    const installed = languageNames(read('Lang_Hdr.txt'));
    assert.deepEqual(installed.slice().sort(), original.sort());
    assert.equal(installed[0], 'LANG_EN=English');
    console.log('PASS', installed.length, 'firmware language names in UTF-8');
}
