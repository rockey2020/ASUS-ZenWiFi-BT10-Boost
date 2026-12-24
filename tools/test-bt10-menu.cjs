#!/usr/bin/env node
// Compare two installed ASUSWRT menu trees, including the runtime exclusions.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const roots = process.argv.slice(2);
assert.equal(roots.length, 2, 'Usage: node tools/test-bt10-menu.cjs previous/www candidate/www');
function image(root) {
    const load = file => fs.readFileSync(path.join(root, file), 'utf8');
    const menu = load('require/modules/menuTree.js');
    const roles = load('state.js').match(/var bt10AdGuardHome = .*;/)[0];
    const languages = fs.readdirSync(root).filter(s => /^[A-Z]{2}\.dict$/.test(s)).sort();
    const flags = Object.fromEntries(Array.from(menu.matchAll(/\b(\w+_support)\b/g), m => [m[1], false]));
    return { root, load, menu, roles, languages, flags };
}
const [old, current] = roots.map(image);
assert.deepEqual(current.languages, old.languages);
assert(current.languages.includes('CN.dict') && current.languages.includes('EN.dict'));
const profiles = [
    ['RT', '0', false], ['RT', '0', true], ['AP', '0', false], ['RT', '1', false],
    ['AP', '1', false], ['RP', '0', false], ['MB', '0', false], ['WISP', '0', false],
];
const features = new Set(['webs_filter', 'adguard_dns', 'network_tool', 'adaptive_qos',
    'wifi7', 'mlo', 'mtlancfg', 'traffic_analyzer', 'bandwidth_monitor', 'Instant_Guard']);
const pages = new Set();
function compile(img, lang) {
    const dict = img.load(lang).split('\n');
    return new vm.Script(img.roles + '\n' + img.menu.replace(/<#(\d+)#>/g, (_, id) => {
        assert(+id < dict.length, lang + ' missing label ' + id);
        return dict[+id];
    }));
}
function snapshot(img, script, [mode, re_mode, dual]) {
    const ctx = {
        ...img.flags, based_modelid: 'BT10', support_site_modelid: 'BT10', odmpid: '', re_mode,
        define: f => ctx.tree = f(), isSwMode: s => s.toUpperCase() === mode,
        isSupport: name => features.has(name), Guest_Network_naming: 'Guest',
        usb_index: dual ? 1 : -1, dualwan_enabled: dual, tagged_based_vlan: dual,
        dualWAN_support: true, vpn_fusion_support: true, pptpd_support: true,
        openvpnd_support: true, vpnc_support: true, amesh_support: true,
        ameshRouter_support: true, ParentalCtrl2_support: true, IPv6_support: true,
        usb_support: true, cloudsync_support: true, WebDav_support: dual
    };
    script.runInNewContext(ctx, {timeout: 1500});
    const gateway = mode === 'RT' && re_mode === '0';
    assert.equal(ctx.bt10AdGuardHome, gateway);
    const {list, exclude} = ctx.tree;
    const menus = exclude.menus(), tabs = exclude.tabs();
    const visible = [];
    for (const group of list) {
        if (menus.includes(group.index)) continue;
        for (const entry of group.tab) {
            const url = entry.url;
            if (!url || url === 'NULL' || tabs.includes(url) || !/^[\w./-]+\.(asp|htm|html)([?#]|$)/i.test(url)) continue;
            const page = url.split(/[?#]/)[0];
            const available = fs.existsSync(path.join(img.root, page));
            visible.push([group.index, page, available]);
            if (available) pages.add(page);
        }
    }
    const count = file => visible.filter(([, name, exists]) => exists && name === file).length;
    assert.equal(count('Advanced_SingBox.asp'), Number(gateway));
    if (gateway) {
        assert(!list.some(group => group.index === 'menu_ParentalControl' &&
            group.tab.some(t => t.url === 'adGuard_DNS.asp')));
        for (const page of ['ParentalControl.asp', 'AiProtection_WebProtector.asp', 'Advanced_IPTV_Content.asp',
            'Advanced_WAN_Content.asp', 'Advanced_VPNClient_Content.asp', 'Advanced_VPNServer_Content.asp',
            'QoS_EZQoS.asp', 'cloud_settings.asp']) assert(count(page), page);
    }
    return JSON.stringify({list, menus, tabs, visible});
}
for (const lang of current.languages) {
    const before = compile(old, lang), after = compile(current, lang);
    for (const profile of profiles) {
        const reference = snapshot(old, before, profile);
        const result = snapshot(current, after, profile);
        assert(result === reference, 'Changed menu, exclusions or availability for ' + [lang, ...profile].join('/'));
    }
}
console.log('PASS %d translated menu comparisons, %d distinct local pages reachable across profiles',
    profiles.length * current.languages.length, pages.size);
