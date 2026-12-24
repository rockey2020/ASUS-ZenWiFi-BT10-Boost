// Run on the installed BT10 web root after ASUS menu selection and translation.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = process.argv[2];
assert(root, 'Pass the extracted firmware www directory');
const read = name => fs.readFileSync(path.join(root, name), 'utf8');
const menu = read('require/modules/menuTree.js');

for (const stockAdGuard of [false, true]) {
    let tree;
    const flags = {
        based_modelid: 'BT10', odmpid: '', re_mode: '0', usb_index: -1,
        Guest_Network_naming: 'Guest', ParentalCtrl2_support: true,
        isSwMode: mode => mode === 'RT',
        isSupport: id => id === 'adguard_dns' ? stockAdGuard : id === 'webs_filter',
        define: factory => { tree = factory(); }
    };
    // Other model and feature switches are off in this router fixture.
    vm.runInNewContext(menu, new Proxy(flags, {
        get: (obj, key) => key in obj ? obj[key] : false
    }));
    const hidden = tree.exclude.tabs();
    const tabs = name => Array.from(tree.list.find(item => item.index === name).tab,
        tab => tab.url).filter(url => url !== 'NULL' && !hidden.includes(url));
    assert.deepEqual(tabs('menu_ParentalControl'),
        ['AiProtection_WebProtector.asp', 'ParentalControl.asp']);
    assert(tabs('menu_VPN').includes('Advanced_SingBox.asp'));
}
assert.match(read('Advanced_WAN_Content.asp'), /id="agh-open"/);
assert(read('js/bt10-adguard.js').includes('adguardhome.cgi'));

const state = read('state.js');
// A browser tab can retain the old menu via window.name during an upgrade.
const [cacheKey] = state.match(/var menuListKey = [^]*?(?=\s*try\{)/);
function key(model, extension) {
    return vm.runInNewContext(cacheKey.replace('<% nvram_get("extendno"); %>', extension) +
        '\nmenuListKey', {based_modelid: model, ui_lang: 'CN'});
}
assert.equal(key('OEM', '39437'), 'menuList.CN');
assert.notEqual(key('BT10', '39437-sb11410-asus-2026.1'), 'menuList.CN');
assert.notEqual(key('BT10', '39437-sb11410-asus-2026.1'), key('BT10', '39437-sb11410-asus-2026.2'));

const [formatter] = state.match(/function formatAiMeshFirmwareVersion\(version\)\s*\{[^]*?\n\}/);
const format = vm.runInNewContext('(' + formatter + ')');
const base = '3.0.0.6.102_39437';
for (const id of ['asus-2026.1', 'asus-2026.10', 'asus-2027.1']) {
    const full = base + '-sb11410-' + id;
    assert.equal(format(full), full);
}
assert.equal(format(base + '-g38863cf'), base);
assert.match(read('device-map/amesh.asp'), /\.text\(formatAiMeshFirmwareVersion\(node_info\.fwver\)\)/);
assert.match(read('aimesh/aimesh_topology.html'), /\.text\(formatAiMeshFirmwareVersion\(fwver\)\)/);
console.log('PASS BT10 parental tabs with both OEM flags, cache keys, WAN, Sing Box and AiMesh versions');
