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
