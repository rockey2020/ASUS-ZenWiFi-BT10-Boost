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
const state = read('state.js');
const diag = 'Main_WirelessDiag_Content.asp';
const render = state.slice(state.indexOf('function showMenuTree('), state.indexOf('if(document.getElementById("tabMenu").innerHTML)')) + '\n}';


for (const stockAdGuard of [false, true]) {
    let tree;
    const flags = {
        ui_lang: stockAdGuard ? 'CN' : 'EN', networkTool_support: true, smart_connect_v2_support: true,
        based_modelid: 'BT10', odmpid: '', re_mode: '0', usb_index: -1,
        Guest_Network_naming: 'Guest', ParentalCtrl2_support: true,
        isSwMode: mode => mode === 'RT',
        isSupport: id => id === 'adguard_dns' ? stockAdGuard : id === 'webs_filter',
        define: factory => { tree = factory(); }
    };
    // Other model and feature switches are off in this router fixture.
    const env = new Proxy(flags, {
        get: (obj, key) => key in obj ? obj[key] : false
    });
    vm.runInNewContext(menu, env);
    const hidden = tree.exclude.tabs();
    const tabs = name => Array.from(tree.list.find(item => item.index === name).tab,
        tab => tab.url).filter(url => url !== 'NULL' && !hidden.includes(url));
    assert.deepEqual(tabs('menu_ParentalControl'),
        ['AiProtection_WebProtector.asp', 'ParentalControl.asp']);
    assert(tabs('menu_VPN').includes('Advanced_SingBox.asp'));
    const networkTabs = tabs('menu_NekworkTool');
    assert.deepEqual(networkTabs.slice(-2), ['Advanced_Smart_Connect.asp',diag]);
    const target = {};
    Object.assign(flags, {
        parent:{webWrapper:stockAdGuard}, current_url:diag, cookie:{set(){}},
        document:{getElementById:id => target[id] = {}},
        tree
    });
    // Execute the firmware's own menu and tab renderer, including exclusions.
    vm.runInNewContext(render + '\nshowMenuTree(tree.list, {menus:tree.exclude.menus(), tabs:tree.exclude.tabs()})',env);
    assert.match(target.mainMenu.innerHTML,/menu_NekworkTool/);
    assert.match(target.tabMenu.innerHTML,/class="tabClicked"[^>]+id="Main_WirelessDiag_Content_tab"/);
    assert(target.tabMenu.innerHTML.includes(stockAdGuard ? '无线诊断' : 'Wireless Diagnostics'));
    for (const [model, re, mode, visible] of [['BT10','0','ap',true], ['BT10','1','ap',false],
        ['BT10','1','RT',false], ['BT10','0','RP',false], ['OTHER','0','RT',false]]) {
        Object.assign(flags,{based_modelid:model,re_mode:re,isSwMode:id => id === mode});
        vm.runInNewContext(menu, env);
        assert.equal(tabs('menu_NekworkTool').includes(diag),visible);
    }
}
assert.match(read('Advanced_WAN_Content.asp'), /id="agh-open"/);
assert(read('js/bt10-adguard.js').includes('adguardhome.cgi'));

// A browser tab can retain the old menu via window.name during an upgrade.
const [cacheKey] = state.match(/var menuListKey = [^]*?(?=\s*try\{)/);
function key(model, extension) {
    return vm.runInNewContext(cacheKey.replace('<% nvram_get("extendno"); %>', extension) +
        '\nmenuListKey', {based_modelid: model, ui_lang: 'CN'});
}
assert.equal(key('OEM', '39437'), 'menuList.CN');
assert.notEqual(key('BT10', '39437-sb11410-asus-2026.1'), 'menuList.CN');
assert.notEqual(key('BT10', '39437-sb11410-asus-2026.1'), key('BT10', '39437-sb11410-asus-2026.2'));
assert.notEqual(key('BT10', '39437-sb11413-asus-2027.1'), 'menuList.CN');
assert.notEqual(key('BT10', '39437-sb11410-asus-2026.25'), key('BT10', '39437-sb11413-asus-2027.1'));

const [formatter] = state.match(/function formatAiMeshFirmwareVersion\(version\)\s*\{[^]*?\n\}/);
const format = vm.runInNewContext('(' + formatter + ')');
const base = '3.0.0.6.102_39437';
for (const tag of ['-sb11410-', '-sb11413-']) {
    for (const id of ['asus-2026.1', 'asus-2026.10', 'asus-2027.1']) {
        const full = base + tag + id;
        assert.equal(format(full), full);
    }
}
assert.equal(format(base + '-g38863cf'), base);
assert.match(read('device-map/amesh.asp'), /\.text\(formatAiMeshFirmwareVersion\(node_info\.fwver\)\)/);
assert.match(read('aimesh/aimesh_topology.html'), /\.text\(formatAiMeshFirmwareVersion\(fwver\)\)/);
console.log('PASS BT10 parental tabs with both OEM flags, cache keys, WAN, Sing Box, AiMesh versions and wireless diagnostics placement');
