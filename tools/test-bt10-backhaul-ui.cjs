// Run with Node.js, optionally passing an extracted firmware's www directory.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const root = process.argv[2] || path.join(__dirname, '../asuswrt/release/src/router/www');
const htmlPath = path.join(root, 'aimesh/aimesh_topology.html');
const rawBytes = fs.readFileSync(htmlPath);
assert(!rawBytes.slice(0, 3).equals(Buffer.from([0xef, 0xbb, 0xbf])), 'aimesh_topology.html must not have UTF-8 BOM');
assert(!rawBytes.includes(Buffer.from('\r\n')), 'aimesh_topology.html must use pure LF');
const src = rawBytes.toString('utf8');

function part(first, last) {
    const start = src.indexOf(first), end = src.indexOf(last, start);
    assert(start >= 0 && end > start, first);
    return src.slice(start, end);
}
const panel = part('// BT10_BACKHAUL_BEGIN', '// BT10_BACKHAUL_END');
const quality = part('function get_connect_quality(', 'function gen_real_port_type(');
const select = part('function control_category_block(', 'function gen_custom_select(');
assert.match(select, /window\.bt10Backhaul\.select\(_category\)/);
assert.match(src, /_signal_quality\.quality == -1\) quality_css = "unknown"/);
// Static DOM security & pure-ASCII guard on BT10_BACKHAUL block.
assert.doesNotMatch(panel, /innerHTML|\.html\(|\.insertAdjacentHTML|document\.write|\beval\s*\(|<[^>]*\bonclick\s*=/i);
assert.equal([...Buffer.from(panel, 'utf8')].filter(b => b >= 0x80).length, 0, 'BT10_BACKHAUL block must be 100% pure ASCII');
assert.doesNotMatch(panel, /<#[^#]+#>/, 'BT10_BACKHAUL block must have 0 dict tags');

class Element {
    constructor(tag) {
        this.tag = tag;
        this.style = {};
        this.children = [];
        this.label = '';
        this.parent = null;
        this.scrollTop = 0;
        this.disabled = false;
        this.open = false;
        this.className = '';
        this.attrs = {};
    }
    get parentNode() { return this.parent; }
    get isConnected() { return this.root || !!this.parent?.isConnected; }
    get textContent() { return this.label + this.children.map(c => c.textContent).join(' '); }
    set textContent(value) { this.label = String(value); this.children = []; }
    appendChild(el) {
        if (el.parent) el.remove();
        this.children.push(el);
        el.parent = this;
        return el;
    }
    insertBefore(el, ref) {
        if (el.parent) el.remove();
        const idx = ref ? this.children.indexOf(ref) : -1;
        if (idx >= 0) this.children.splice(idx, 0, el);
        else this.children.push(el);
        el.parent = this;
        return el;
    }
    querySelector() { return null; }
    setAttribute(name, val) { this[name] = String(val); this.attrs[name] = String(val); }
    getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attrs, name) ? this.attrs[name] : null; }
    remove() {
        if (!this.parent) return;
        this.parent.children = this.parent.children.filter(c => c !== this);
        this.parent = null;
    }
    links() { return this.children.flatMap(c => c.tag === 'a' ? [c] : c.links()); }
    buttons() { return this.children.flatMap(c => c.tag === 'button' ? [c] : c.buttons()); }
}

function findAll(el, pred) {
    if (!el) return [];
    return (pred(el) ? [el] : []).concat(el.children.flatMap(c => findAll(c, pred)));
}
function findOne(el, pred, msg) {
    const list = findAll(el, pred);
    assert(list.length >= 1, msg || 'expected matching element');
    return list[0];
}

const cap = '00:01:02:03:04:05', first = '02:11:22:33:44:AA', second = '02:11:22:33:44:BB';
const host = new Element('host'); host.root = true;
const head = new Element('head'); head.root = true;
const body = new Element('body'); body.root = true;
const docListeners = new Map();
const requests = [], writes = [], copied = [];
const timers = new Map();
let clock = 1000, nextTimerId = 0, throwOnNvram = false;
const group = {removeClass(){return this;}, addClass(){}, find(){return this;}, parent(){return this;}, hide(){}, show(){}};

const ctx = vm.createContext({
    based_modelid:'BT10', ui_lang:'EN', cap_mac:cap, current_click_mac:cap, current_click_tab:'client',
    aimesh_data:{cfg_clientlist:[cap,first,second].map(mac => ({mac,online:1}))},
    navigator:{clipboard:{writeText(s){ copied.push(s); return Promise.resolve(); }}},
    document:{
        head,
        body,
        getElementById:id => head.children.find(c => c.id === id) || null,
        createElement:tag => new Element(tag),
        createElementNS:(_ns, tag) => new Element(tag),
        querySelector:key => {
            assert.equal(key, '#network_block .backhaul_info');
            return host;
        },
        addEventListener(type, fn) {
            if (!docListeners.has(type)) docListeners.set(type, new Set());
            docListeners.get(type).add(fn);
        },
        removeEventListener(type, fn) {
            docListeners.get(type)?.delete(fn);
        }
    },
    display_network_block(){}, display_client_block(){},
    handle_re_path:v => v, Date:{now:() => clock},
    setTimeout:(fn, ms) => { const id = ++nextTimerId; timers.set(id, {fn, ms: ms || 0}); return id; },
    clearTimeout:id => timers.delete(id),
    $:Object.assign(() => group, {ajax:options => {
        requests.push(options);
        return {abort(){ options.aborted = true; options.error(); }};
    }}),
    httpApi:{nvramSet(data, callback){
        if (throwOnNvram) throw new Error('nvram write failed');
        writes.push({data:JSON.parse(JSON.stringify(data)), callback});
    }}
});
ctx.window = ctx;

function load() { vm.runInContext([panel,quality,select].join('\n'), ctx); }
function node(mac) { ctx.current_click_mac = mac; ctx.control_category_block('network'); }
function modal() { return body.children.find(c => c['data-bt10-modal'] === '1') || null; }
function openDetails() {
    const btn = host.buttons().find(b => /Backhaul Details|查看回程详情/.test(b.textContent));
    assert(btn, 'missing Backhaul Details button in sidebar');
    btn.onclick();
    assert(modal(), 'modal should mount into document.body on click');
    return modal();
}
function modalControls() {
    const m = modal();
    assert(m, 'modal must be open');
    const closeBtn = findOne(m, el => el.tag === 'button' && el.textContent === '\u00d7', 'close button');
    const autoBtn = findOne(m, el => el['data-bt10-sh-mode'] === 'auto', 'auto button');
    const roBtn = findOne(m, el => el['data-bt10-sh-mode'] === 'readonly', 'readonly button');
    const run = findOne(m, el => el['data-bt10-probe-run'] === '1', 'run probe button');
    const toggleProbe = findOne(m, el => el['data-bt10-probe-toggle'] === '1', 'toggle probe button');
    const macCopy = findOne(m, el => el['data-bt10-mac-copy'] === '1', 'mac copy button');
    const drawer = findOne(m, el => el.tag === 'details' && el['data-bt10-section'] === 'driver', 'engineering drawer');
    const modalBody = findOne(m, el => el['data-bt10-modal-body'] === '1', 'modal body');
    const tabs = {};
    for (const k of ['identity', 'links', 'queues', 'notes']) {
        tabs[k] = findOne(m, el => el['data-bt10-tab'] === k, 'tab ' + k);
    }
    return {closeBtn, autoBtn, roBtn, run, toggleProbe, macCopy, drawer, modalBody, tabs};
}
function selectTab(name) {
    const {tabs} = modalControls();
    tabs[name].onclick();
    assert.equal(tabs[name].getAttribute('aria-selected'), 'true');
}
function ensureProbeExpanded() {
    const {toggleProbe} = modalControls();
    if (toggleProbe.style.display !== 'none' && /View Results|展开结果/.test(toggleProbe.textContent)) {
        toggleProbe.onclick();
    }
}
function fireKey(key) {
    for (const fn of [...(docListeners.get('keydown') || [])]) fn({key});
}
function take(method='GET') {
    const req = requests.shift();
    assert(req, 'expected pending ajax request');
    assert.equal(req.type, method);
    assert.equal(req.url, method === 'GET' ? '/bt10_backhaul.cgi' : '/bt10_probe.cgi');
    assert(req.timeout > 0 && req.dataType === 'json');
    return req;
}
function tick() {
    const pollEntry = [...timers.entries()].find(([, t]) => t.ms === 4000);
    assert(pollEntry, 'expected active 4000ms poll timer');
    const [id, t] = pollEntry;
    timers.delete(id);
    clock += 4000;
    t.fn();
}
function fireShortTimer(ms) {
    const entry = [...timers.entries()].find(([, t]) => t.ms === ms);
    assert(entry, 'expected timer with ms=' + ms);
    const [id, t] = entry;
    timers.delete(id);
    clock += ms;
    t.fn();
}
function mlo(data, online=1) {
    return ctx.get_connect_quality({product_id:'BT10',re_path:'512',online,mlo_status:data});
}

// 1. Style injection & MLO quality scoring
load();
assert.equal(head.children.filter(c => c['data-bt10-style'] === '1').length, 1);
const styleNode = head.children.find(c => c['data-bt10-style'] === '1');
assert.match(styleNode.textContent, /not-allowed/);
assert.match(styleNode.textContent, /max-width:560px/);
assert.match(styleNode.textContent, /min-height:40px/);
assert.match(styleNode.textContent, /\.bt10-body > \*\{flex:0 0 auto;\}/);
load();
assert.equal(head.children.filter(c => c['data-bt10-style'] === '1').length, 1, 'reloading must not duplicate style tag');

for (const [value,expected] of [[-69,3],[-70,2],[-80,2],[-81,1],[0,-1],[-127,-1],['',-1],['-12px',-1],['<img>',-1]])
    assert.equal(mlo({rssi6g:value}).quality, expected);
assert.equal(mlo().quality, -1);
assert.equal(mlo(null, 0).quality, 0);
assert.equal(mlo({rssi5g:'-64',rssi6g:'-88'}).rssi, -88);
assert.equal(mlo({rssi5g:'-64',rssi6g:'-88'}).quality_text, 'Weak');
const qLinks = mlo({rssi2g:'',rssi5g:'-63',rssi6g:'<img>',rssi_bad:'<script>'}).rssi_info;
assert.equal(qLinks.length, 3);
assert.doesNotMatch(JSON.stringify(qLinks), /<|NaN/);

// 2. CAP skipped; sidebar compact; modal open/close/lock/restore + MAC copy + capsule switch + probe start
node(cap);
assert.equal(requests.length, 0);
node(first); node(first);
assert.equal(requests.length, 1);

const baseData = {
    uptime:1000, configured:false, channels:['0','48/160','11'],
    smart:{uptime:990, enabled:0, nodes:[
        {mac:second, links:[{id:0,rssi:-33}]},
        {mac:first.toLowerCase(), control:1, pending:0, reason:'disabled',
            expected:3, reported_assoc:3, effective_assoc:3, effective_active:3, maps:'full', scb:'ok', assoc:3, active:3,
            links:[
                {id:0,unit:0,band:6,bss:0,rssi:-54,txop:94,obss:0,retry:1,exhausted:0,verified:1,assoc:3,active:3,tid_dl:255,tid_ul:255,requested:240,tx_phy:6125000,rx_phy:3266660,tx_mcs:10,tx_nss:3,tx_gi:1600,rx_mcs:8,rx_nss:4,rx_gi:1600,ms:4000,tx_bytes:1840000,rx_bytes:420000,stability:98,windows:3,msi:'primary'},
                {id:1,unit:1,band:5,bss:0,rssi:-65,txop:58,obss:8,retry:-1,verified:1,assoc:3,active:3,tx_phy:3402770,ms:4000,rx_bytes:0,msi:'secondary'}
            ]}
    ]},
    queues:[{group:`d${first.toLowerCase().replace(/:/g,'')}-000000000000-3`,dev:'wds0.0.1',state:'observing',reason:'idle',rtt_us:9420,rtt_p95_us:10180,rtt_n:12,qos:0,coexist:1,rate_kbit:0,tx_kbit:4800,q_kbit:0,active_mask:3,dt_ms:2000,tx_bytes:1200000,q_bytes:0,backlog:0,drops:0,air_us:420,local_busy:0,air_busy:0,share_pct:100}],
    probe:{mac:first,uptime:999,running:0,sent:10,received:9,p95:6,p99:8,jitter:2,
        history:[1,2,4,null,8],cpu:31,softdrops:3,squeeze:1,accel:0}
};
take().success(baseData);

for (const value of ['Wireless backhaul','-54 dBm','-65 dBm','Read-only','Backhaul Details','Diagnostics'])
    assert(host.textContent.includes(value), 'sidebar missing: ' + value);
assert.doesNotMatch(host.textContent, /-33 dBm|-1%|NaN|SCB reads|Protocol & Engineering/);
assert.equal(modal(), null);
assert.equal(writes.length, 0);
assert.equal(host.links()[0].href, '/Main_WirelessDiag_Content.asp?noWrapper#node=' + encodeURIComponent(first));

body.style.overflow = 'auto';
openDetails();
assert.equal(body.style.overflow, 'hidden');
host.buttons().find(b => /Backhaul Details/.test(b.textContent)).onclick();
assert.equal(body.children.filter(c => c['data-bt10-modal'] === '1').length, 1);

const ctrls = modalControls();
assert.equal(ctrls.roBtn.getAttribute('aria-pressed'), 'true');
assert.equal(ctrls.autoBtn.getAttribute('aria-pressed'), 'false');
assert(!ctrls.autoBtn.disabled && !ctrls.roBtn.disabled);
assert(!ctrls.drawer.open, 'engineering drawer collapsed by default');
assert.equal(modal().links()[0].href, '/Main_WirelessDiag_Content.asp?noWrapper#node=' + encodeURIComponent(first));

// Clicking already-active Read-Only capsule is a no-op
ctrls.roBtn.onclick();
assert.equal(writes.length, 0);

// MAC copy feedback + 1200ms restore
ctrls.macCopy.onclick();
assert.equal(copied[copied.length - 1], first);
assert(ctrls.macCopy.textContent.includes('Copied ' + first));
fireShortTimer(1200);
assert(!ctrls.macCopy.textContent.includes('Copied'));
assert(ctrls.macCopy.textContent.includes(first));

// Smart Haul capsule switch: Read-Only -> Auto Steer (loading -> confirmed -> auto clear)
ctrls.autoBtn.onclick();
assert.equal(writes.length, 1);
assert.deepEqual(writes[0].data, {action_mode:'apply', smarthaul_enable:'1'});
assert(ctrls.autoBtn.disabled && ctrls.roBtn.disabled);
assert(modal().textContent.includes('Verifying global setting'));
writes.shift().callback();
take().success({...baseData, uptime:1004, configured:true, smart:{...baseData.smart, uptime:1002, enabled:1}});
assert(!ctrls.autoBtn.disabled && !ctrls.roBtn.disabled);
assert.equal(ctrls.autoBtn.getAttribute('aria-pressed'), 'true');
assert.equal(ctrls.roBtn.getAttribute('aria-pressed'), 'false');
assert(modal().textContent.includes('Setting confirmed'));
tick(); take().success({...baseData, uptime:1008, configured:true, smart:{...baseData.smart, uptime:1006, enabled:1}});
assert(!modal().textContent.includes('Setting confirmed'));

// Smart Haul timeout & error recovery
ctrls.roBtn.onclick();
assert.equal(writes.length, 1);
assert.deepEqual(writes[0].data, {action_mode:'apply', smarthaul_enable:'0'});
writes.shift().callback();
clock += 11000;
take().success({...baseData, uptime:1012, configured:true});
assert(!ctrls.roBtn.disabled);
assert(modal().textContent.includes('Change unconfirmed'));

throwOnNvram = true;
ctrls.roBtn.onclick();
assert(!ctrls.roBtn.disabled && !ctrls.autoBtn.disabled);
assert(modal().textContent.includes('Apply failed'));
throwOnNvram = false;

// ESC / backdrop / X close & body overflow restore
fireKey('Escape');
assert.equal(modal(), null);
assert.equal(body.style.overflow, 'auto');

openDetails();
assert.equal(body.style.overflow, 'hidden');
modal().onclick({target:modal()});
assert.equal(modal(), null);
assert.equal(body.style.overflow, 'auto');

openDetails();
modalControls().closeBtn.onclick();
assert.equal(modal(), null);
assert.equal(body.style.overflow, 'auto');

// 3. Re-open modal and verify 4-second polling preserves drawer open, active Tab, expanded probe results, and scrollTop
openDetails();
const c2 = modalControls();
c2.drawer.open = true; c2.drawer.ontoggle();
selectTab('links');
ensureProbeExpanded();
c2.modalBody.scrollTop = 240;
tick();
take().success({...baseData, uptime:1020, configured:true, smart:{...baseData.smart, uptime:1018, enabled:1}});
assert(c2.drawer.open, 'drawer must remain open across 4s poll');
assert.equal(c2.tabs.links.getAttribute('aria-selected'), 'true', 'selected tab must remain across 4s poll');
assert.equal(c2.modalBody.scrollTop, 240, 'scrollTop must be preserved across 4s poll');
assert(/Hide Results/.test(c2.toggleProbe.textContent), 'probe expanded state must remain across 4s poll');

// 4. Probe POST start, fail, running auto-expand, error, stale
c2.run.onclick();
assert(c2.run.disabled);
assert(modal().textContent.includes('Requesting test'));
take('POST').success({ok:false});
assert(modal().textContent.includes('Test unconfirmed'));
take().success({...baseData, uptime:1024, probe:null});
assert(!c2.run.disabled);

c2.run.onclick();
const postReq = take('POST');
assert.equal(postReq.data.node, first);
postReq.success({ok:true});
assert(modal().textContent.includes('Submitted, awaiting samples'));
take().success({...baseData, uptime:1028, probe:{mac:first,uptime:1027,running:1,received:12,history:[4,5,6]}});
assert(c2.run.disabled);
assert(modal().textContent.includes('Test running'));
assert(modal().textContent.includes('Sampling'));
assert(modal().textContent.includes('12'));

tick(); take().success({...baseData, uptime:1032, probe:{mac:first,uptime:1030,running:0,error:1}});
assert(modal().textContent.includes('Incomplete test'));
tick(); take().success({...baseData, uptime:2000, probe:{mac:first,uptime:1000,running:0,sent:120,received:120}});
assert(modal().textContent.includes('Test data stale'));

// 5. All 5 Redesigned Commercial States (Idle Healthy, Active Shaping, Degraded Single-Link, Read-Only, Tri-Band MLO)
const info = ctx.aimesh_data.cfg_clientlist.find(n => n.mac === first);
info.re_path = '512';
node(first);
const mld = '02:11:22:33:55:09';
const mldKey = mld.toLowerCase().replace(/:/g, '');
const firstKey = first.toLowerCase().replace(/:/g, '');

const idleRealPayload = {
    uptime: 48204, configured: true, channels: ['6g37/320', '48/160', '0'],
    smart: {
        uptime: 48200, enabled: 1,
        nodes: [{
            mac: first, mld, control: 1, pending: 0, scb: 'ok',
            scb_tries: 2, scb_exact: 2, scb_zero: 0, scb_alias: 0, scb_foreign: 0, scb_local: 0, scb_io: 0, scb_bad: 0,
            expected: 3, expected_count: 2, maps: 'full',
            reported_assoc: 3, reported_assoc_count: 2, effective_assoc: 3, effective_assoc_count: 2,
            effective_active: 3, effective_active_count: 2, assoc: 3, active: 3,
            rtt_us: 9911, rtt_tail_us: 8756, rtt_n: 12, reason: 'low_traffic', hits: 0, wait: 0,
            links: [
                {id:0, unit:0, band:6, bss:0, bssid:'02:11:22:33:44:10', sta:'02:11:22:33:55:10', channel:37, bw:320, rssi:-53, rssi_src:'sta', txop:95, obss:0, assoc:3, active:3, msi:'primary', verified:1, reason:'low_traffic', tx_phy:6125000, tx_mcs:10, tx_nss:3, tx_gi:1600, rx_phy:3266660, rx_mcs:8, rx_nss:4, rx_gi:1600, ms:4000, stats_src:'sta', tx_bytes:302, rx_bytes:229, tx_pkts:4, rx_pkts:3, successes:4, retries:0, drops:0, sample_ms:24023, sample_frames:9, sample_successes:9, sample_drops:0, sample_retries:0, windows:1, tid_dl:255, tid_ul:255},
                {id:1, unit:1, band:5, bss:0, bssid:'02:11:22:33:44:14', sta:'02:11:22:33:55:14', channel:48, bw:160, rssi:-38, rssi_src:'sta', txop:53, obss:10, assoc:3, active:3, msi:'secondary', verified:1, lookup:'assoc', reason:'low_traffic', tx_phy:3402770, tx_mcs:11, tx_nss:3, tx_gi:1600, ms:4000, stats_src:'sta', rx_bytes:0, tx_pkts:0, rx_pkts:0, successes:0, retries:0, drops:0, sample_ms:24023, sample_frames:8, sample_successes:8, sample_drops:0, sample_retries:0, windows:0, tid_dl:255, tid_ul:255}
            ]
        }]
    },
    queues: [{group:`d${firstKey}-${mldKey}-3`, dev:'wds0.0.1', state:'observing', reason:'idle', rtt_us:9911, rtt_p95_us:8756, rtt_n:12, qos:0, coexist:1, rate_kbit:0, tx_kbit:1, q_kbit:0, active_mask:3, dt_ms:2000, tx_bytes:302, q_bytes:0, backlog:0, drops:0, air_us:140, local_busy:0, air_busy:0, share_pct:100}],
    probe: null
};
take().success(idleRealPayload);
selectTab('identity');
for (const expected of ['Wi-Fi 7 Dual-Band MLO (6 GHz + 5 GHz)', 'Healthy', 'Dual-Link', '9.9', '30s P95 8.8 ms', 'Fastpath', 'Ready \u00b7 Idle', '6,125', '3,267', '3,403', 'Idle \u00b7 Standby', 'Probed on demand', 'Low standby', 'Idle \u00b7 Quiet', 'Clean', 'Light (9 frames)', 'Sampling']) {
    assert(modal().textContent.includes(expected), 'idle EN modal missing: ' + expected);
}
assert.doesNotMatch(modal().textContent, /Unproven|Too little traffic|NaN|undefined/);
assert.doesNotMatch(host.textContent, /Unproven|Too little traffic|NaN|undefined/);

// Active shaping state
const activeShapingPayload = {
    ...idleRealPayload,
    uptime: 51902,
    smart: {
        uptime: 51900, enabled: 1,
        nodes: [{
            ...idleRealPayload.smart.nodes[0],
            rtt_us: 12420, rtt_tail_us: 16840, rtt_n: 15, reason: 'ready',
            links: [
                {...idleRealPayload.smart.nodes[0].links[0], tx_phy:7205880, rx_phy:4323520, tx_bytes:545000000, rx_bytes:62000000, retry:2, exhausted:0, stability:96, windows:3, ext_busy:14},
                {...idleRealPayload.smart.nodes[0].links[1], tx_phy:3602940, rx_phy:2401960, tx_bytes:194000000, rx_bytes:28500000, retry:4, exhausted:0, stability:91, windows:3}
            ]
        }]
    },
    queues: [{group:`d${firstKey}-${mldKey}-3`, dev:'wds0.0.1', state:'regulating', reason:'hold', rtt_us:12420, rtt_p95_us:16840, rtt_n:15, qos:1, coexist:2, rate_kbit:1380000, tx_kbit:1324000, q_kbit:1309000, coverage_pct:99, cov30:98, cov_n:14, direct:0, active_mask:3, dt_ms:2000, tx_bytes:331000000, q_bytes:327250000, backlog:42800, drops:3, air_us:11840, local_busy:1, air_busy:0, share_pct:100, filled:2}]
};
tick(); take().success(activeShapingPayload);
for (const expected of ['High Load \u00b7 Shaping Active', '1,380', 'Shaping active \u00b7 Cov 98%', 'Active ready', '7,206', '4,324', '1.09 / \u2191 0.12 Gbps', '96 / 100', 'Stable consistency']) {
    assert(modal().textContent.includes(expected), 'active shaping missing: ' + expected);
}
selectTab('links');
for (const expected of ['02:11:22:33:44:10 / 02:11:22:33:55:10', '0x03 / 0x03', '0xff / 0xff / \u2014', '545000000 / 62000000', '14%']) {
    assert(modal().textContent.includes(expected), 'L3 links tab missing: ' + expected);
}
selectTab('queues');
for (const expected of ['Adaptive QoS', 'Group peer probe', '12.42 ms / 16.84 ms / 15', 'wds0.0.1', 'Holding', 'Regulating', 'Verified queue coverage', '98% / 14', '100%', '0x02', '327250000 / 331000000', '42800 / 3', '11840 \u03bcs']) {
    assert(modal().textContent.includes(expected), 'L3 queues tab missing: ' + expected);
}
selectTab('notes');
for (const expected of ['Fastpath bypass', 'normal standby behavior', 'does not sum links', 'Coverage compares queue and port bytes']) {
    assert(modal().textContent.includes(expected), 'L3 notes tab missing: ' + expected);
}

// Degraded single-link state
const degradedPayload = {
    ...idleRealPayload, uptime: 54128,
    smart: {
        uptime: 54125, enabled: 1,
        nodes: [{
            ...idleRealPayload.smart.nodes[0],
            maps:'partial', effective_active:2, effective_active_count:1, active:2,
            rtt_us:28640, rtt_tail_us:46200, rtt_n:14, reason:'partial_active', hits:2, wait:3,
            links:[
                {...idleRealPayload.smart.nodes[0].links[0], rssi:-83, rssi_src:'last', active:2, verified:0, reason:'unstable', tx_phy:0, rx_phy:0, tx_mcs:null, tx_nss:null, rx_mcs:null, rx_nss:null, tx_bytes:0, rx_bytes:0, retry:26, exhausted:4, stability:48, windows:2},
                {...idleRealPayload.smart.nodes[0].links[1], rssi:-73, rssi_src:'scb', txop:34, obss:36, active:2, verified:1, reason:'ready', tx_phy:1441170, tx_mcs:7, tx_nss:2, tx_gi:1600, rx_phy:1080880, rx_mcs:6, rx_nss:2, rx_gi:1600, tx_bytes:92000000, rx_bytes:14800000, retry:11, exhausted:1, stability:74, windows:3}
            ]
        }]
    },
    queues: [{group:`d${firstKey}-${mldKey}-2`, dev:'wds1.0.1', state:'probing', reason:'trial', rtt_us:28640, rtt_p95_us:46200, rtt_n:14, qos:0, coexist:3, rate_kbit:420000, tx_kbit:398000, q_kbit:392000, coverage_pct:98, cov30:96, cov_n:3, direct:0, active_mask:2, dt_ms:2000, tx_bytes:99500000, q_bytes:98000000, backlog:118400, drops:12, air_us:34200, local_busy:1, air_busy:1, share_pct:100}]
};
tick(); take().success(degradedPayload);
for (const expected of ['Single-Link Backhaul (5 GHz)', 'Single-Link Degraded', 'Cooldown 3', 'Single-Link', '28.6', '30s P95 46.2 ms', '420', 'Trial shaping \u00b7 Cov 96%', 'Paused', 'No active PHY', 'Awaiting recovery', '-83 dBm', 'Weak', '26% / 4%', 'High retry', '48 / 100', 'Severe variance']) {
    assert(modal().textContent.includes(expected), 'degraded modal missing: ' + expected);
}

// Tri-band 3-link MLO state
const tribandPayload = {
    ...idleRealPayload, uptime: 60120, channels:['6g37/320','48/160','6/40'],
    smart: {
        uptime: 60118, enabled: 1,
        nodes: [{
            ...idleRealPayload.smart.nodes[0],
            expected:7, expected_count:3, reported_assoc:7, reported_assoc_count:3,
            effective_assoc:7, effective_assoc_count:3, effective_active:7, effective_active_count:3,
            assoc:7, active:7, rtt_us:8340, rtt_tail_us:9120, rtt_n:15, reason:'ready',
            links:[
                {...idleRealPayload.smart.nodes[0].links[0], assoc:7, active:7, reason:'ready'},
                {...idleRealPayload.smart.nodes[0].links[1], assoc:7, active:7, reason:'ready', rx_phy:2161760},
                {id:2, unit:2, band:2, bss:0, channel:6, bw:40, rssi:-34, rssi_src:'sta', txop:48, obss:24, assoc:7, active:7, msi:'secondary', verified:1, reason:'ready', tx_phy:573500, tx_mcs:11, tx_nss:2, tx_gi:800, rx_phy:458800, rx_mcs:9, rx_nss:2, rx_gi:800, ms:4000, tx_bytes:2800000, rx_bytes:940000, retry:5, exhausted:0, stability:88, windows:3, tid_dl:255, tid_ul:255}
            ]
        }]
    },
    queues: [{...idleRealPayload.queues[0], group:`d${firstKey}-${mldKey}-7`, active_mask:7, rtt_us:8340, rtt_p95_us:9120}]
};
tick(); take().success(tribandPayload);
assert.equal(findAll(modal(), el => el['data-bt10-link-card'] === '1').length, 3);
for (const expected of ['Wi-Fi 7 Tri-Band MLO (6 GHz + 5 GHz + 2.4 GHz)', 'Tri-Link', '2.4 GHz', '574', '459']) {
    assert(modal().textContent.includes(expected), 'triband modal missing: ' + expected);
}

// 6. Exhaustive Dictionary Coverage: ALL 34 reasons + ALL 29 queueReasons + unknown/XSS fallback (EN & CN)
const ALL_REASONS = [
    'ready','disabled','no_info','topology','identity','duplicate','msi_missing','msi_conflict',
    'bss_mismatch','sta_conflict','sta_unverified','readback','latency','no_scb','scb_version',
    'scb_length','scb_peer','scb_zero','tid_missing','sta_ambiguous','sta_unauthorized',
    'cfg_missing','cfg_conflict','partial_active','bitmap','no_rssi','no_sta','stale',
    'warming','low_traffic','tid','cooldown','pending','unstable'
];
const ALL_QUEUE_REASONS = [
    'mlo','fdb','wds','shared','ambiguous','warming','idle','reverse','learning','unstable',
    'evidence','latency','missing-rtt','queue','interface','invalid','coverage','excess',
    'shift','guard','sibling','trial','no-gain','slack','cooldown','hold','increase',
    'rollback','decrease'
];

function verifyDictionaries(langCode) {
    const cn = langCode === 'CN';
    selectTab('identity');
    for (const r of ALL_REASONS) {
        tick();
        const pl = {
            ...idleRealPayload,
            uptime: 70000,
            smart: {
                uptime: 69998,
                enabled: r === 'disabled' ? 0 : 1,
                nodes: [{...idleRealPayload.smart.nodes[0], reason: r}]
            }
        };
        take().success(pl);
        const heroEl = findOne(modal(), el => el['data-bt10-hero'] === '1');
        assert(!heroEl.textContent.includes(cn ? '\u672a\u77e5' : 'Unknown'), `${langCode} reason ${r} fell back to Unknown`);
        assert.doesNotMatch(modal().textContent, /NaN|undefined|\[object Object\]/);
    }
    for (const badR of ['__future_reason__', '<img><script>']) {
        tick();
        take().success({...idleRealPayload, uptime: 70004, smart: {uptime: 70002, enabled: 1, nodes: [{...idleRealPayload.smart.nodes[0], reason: badR}]}});
        const heroEl = findOne(modal(), el => el['data-bt10-hero'] === '1');
        assert(heroEl.textContent.includes(cn ? '\u6838\u9a8c\u53d7\u9650' : 'Limited'));
        assert(heroEl.textContent.includes(cn ? '\u672a\u77e5' : 'Unknown'));
        assert.doesNotMatch(modal().textContent, /<img|<script/);
    }

    selectTab('queues');
    const freshSmart70 = {...activeShapingPayload.smart, uptime: 70008};
    for (const qr of ALL_QUEUE_REASONS) {
        tick();
        take().success({...activeShapingPayload, uptime: 70010, smart: freshSmart70, queues: [{...activeShapingPayload.queues[0], reason: qr}]});
        const panelEl = findOne(modal(), el => el['data-bt10-eng-panel'] === '1');
        assert(panelEl.textContent.includes('wds0.0.1'), `${langCode} queueReason ${qr} did not render matched queue card`);
        assert(!panelEl.textContent.includes(cn ? '\u672a\u77e5' : 'Unknown'), `${langCode} queueReason ${qr} fell back to Unknown`);
        assert.doesNotMatch(panelEl.textContent, /NaN|undefined/);
    }
    tick();
    take().success({...activeShapingPayload, uptime: 70014, smart: freshSmart70, queues: [{...activeShapingPayload.queues[0], reason: '<img>', detail: '<script>'}]});
    const qPanel = findOne(modal(), el => el['data-bt10-eng-panel'] === '1');
    assert(qPanel.textContent.includes(cn ? '\u672a\u77e5' : 'Unknown'));
    assert.doesNotMatch(qPanel.textContent, /<img|<script/);
}
tick();
take().success({...idleRealPayload, uptime: 65000, smart: {uptime: 64998, enabled: 1, nodes: [{...idleRealPayload.smart.nodes[0], scb: 'scb_zero', reason: 'ready'}]}});
selectTab('identity');
assert(modal().textContent.includes('SCB address absent (STA-verified)'), 'EN L3 must display STA-verified scb_zero');
verifyDictionaries('EN');

// 7. Queue coverage verification & R1-FE probe access telemetry (EN & CN)
const history = lost => Array.from({length:120}, (_, i) => lost.includes(i) ? null : 1);
function buildPsFields(hist, extraUnknown = []) {
    const ps_history = hist.map((v, i) => (v === null || extraUnknown.includes(i)) ? null : (i % 2));
    const agg = flag => {
        const sub = hist.filter((_, j) => ps_history[j] === flag);
        const rec = sub.filter(v => typeof v === 'number');
        return {sent: sub.length, received: rec.length, over50: rec.filter(v => v > 50).length, p95_us: rec.length >= 20 ? 1500 : null};
    };
    return {ps_history, ps_off: agg(0), ps_on: agg(1)};
}
function refreshProbe(probeObj, queuesOverride) {
    tick();
    take().success({...activeShapingPayload, uptime: 80000, smart: {...activeShapingPayload.smart, uptime: 79998}, queues: queuesOverride || activeShapingPayload.queues, probe: probeObj});
    ensureProbeExpanded();
}
function assertR1FeAccessCases(langCode) {
    const cn = langCode === 'CN';
    const L = {
        recvSent: cn ? '\u63a5\u5165\u5e94\u7b54 / \u53d1\u9001 / P95' : 'Access received / sent / P95',
        skips: cn ? '\u672c\u673a\u6297\u5c16\u5cf0\u8df3\u62cd' : 'Local spike-guard skips',
        missSeq: cn ? '\u7f3a\u5931\u5e8f\u53f7\uff08\u4ece 0 \u8d77\uff09' : 'Missing seq (zero-based)',
        lossRuns: cn ? '\u7f3a\u5931\u6bb5\u6570 / \u6700\u957f\u8fde\u7eed\u7f3a\u5931' : 'Loss runs / longest',
        compare: cn ? '\u4e24\u8def\u5747\u7f3a\u5931 / \u4ec5\u8282\u70b9 / \u4ec5\u7ec8\u7aef' : 'Missing on both / node only / client only',
        psGap: cn ? '\u72b6\u6001\u53d6\u6837\u81f3\u53d1\u9001\u6700\u957f\u95f4\u9694' : 'Max sample-to-send gap',
        unknownPs: cn ? '\u53d1\u5305\u524d\u72b6\u6001\u672a\u77e5\u7684\u6b21\u6570' : 'Unknown pre-send status',
        roams: cn ? '\u671f\u95f4\u6f2b\u6e38\u6b21\u6570' : 'Roams during test',
        noTx: cn ? '\u672c\u673a\u672a\u53d1\u51fa\u63a5\u5165\u63a2\u6d4b\u5305\uff0c\u65e0\u6cd5\u6bd4\u8f83' : 'No client probes transmitted; cannot compare',
        ignoreIcmp: cn ? '\u4e0d\u54cd\u5e94 ICMP' : 'ignore ICMP',
    };
    const kvRows = label => findAll(modal(), el => el.className === 'bt10-kv' && el.children[0]?.textContent === label);
    const kvOne = label => {
        const rows = kvRows(label);
        assert.equal(rows.length, 1, `${langCode}: expected 1 row for ${label}, got ${rows.length}`);
        return rows[0].children[1].textContent;
    };
    const baseProbe = {mac:first, uptime:79990, start_uptime:79870, running:0, sent:120, received:120, p95:5, p99:9, jitter:1, history:history([]), cpu:15, softdrops:0, squeeze:1, squeeze_cpu:[0,1,0,0], accel:1};
    const baseAccess = {reason:'done', unit:0, bss:1, rssi_dbm:-47, ap_wmm:1, ap_apsd:1, bi_tu:100, dtim:1, ps:0, ps_samples:5, samples:120, apsd:3, sent:120, p95_us:8320};

    const pureSkip = [15, 20, 21];
    const hPure = history(pureSkip);
    refreshProbe({...baseProbe, access:{...baseAccess, tx_sent:117, skipped:3, skipped_seq:pureSkip, received:117, ps_max_us:650000, roam_count:2, history:hPure, ...buildPsFields(hPure)}});
    assert.equal(kvOne(L.recvSent), '117 / 117 / 8.32 ms');
    assert.equal(kvOne(L.skips), '3 (15, 20\u201321)');
    assert.equal(kvOne(L.psGap), '650 ms');
    assert.equal(kvOne(L.unknownPs), '0');
    assert.equal(kvOne(L.roams), '2');
    assert.equal(kvRows(L.missSeq).length, 0);
    assert.equal(kvRows(L.compare).length, 0);

    for (const badUs of [0, -1, 30000001]) {
        refreshProbe({...baseProbe, access:{...baseAccess, tx_sent:117, skipped:3, skipped_seq:pureSkip, received:117, ps_max_us:badUs, history:hPure, ...buildPsFields(hPure)}});
        assert.equal(kvRows(L.psGap).length, 0, `${langCode}: bad ps_max_us=${badUs} must not render`);
    }

    const hMix = history([15, 20, 21, 40, 41]);
    refreshProbe({...baseProbe, received:118, history:history([15, 40]), access:{...baseAccess, tx_sent:117, skipped:3, skipped_seq:[15, 20, 21], received:115, ps_max_us:650000, roam_count:2, history:hMix, ...buildPsFields(hMix, [71])}});
    assert.equal(kvOne(L.recvSent), '115 / 117 / 8.32 ms');
    assert.equal(kvOne(L.skips), '3 (15, 20\u201321)');
    assert.equal(kvOne(L.unknownPs), '3');
    assert.deepEqual(kvRows(L.missSeq).map(r => r.children[1].textContent), ['15, 40', '40\u201341']);
    assert.equal(kvOne(L.compare), '1 / 1 / 1');

    refreshProbe({...baseProbe, access:{...baseAccess, tx_sent:0, skipped:120, skipped_seq:Array.from({length:120}, (_, i) => i), received:0, p95_us:null, history:Array(120).fill(null), ps_history:Array(120).fill(null)}});
    assert.equal(kvOne(L.recvSent), '0 / 0 / \u2014');
    assert.equal(kvOne(L.skips), '120 (0\u2013119)');
    assert(modal().textContent.includes(L.noTx));
    assert(!modal().textContent.includes(L.ignoreIcmp));

    refreshProbe({...baseProbe, access:{...baseAccess, reason:'error', tx_sent:0, skipped:120, skipped_seq:Array.from({length:120}, (_, i) => i), received:0, history:Array(120).fill(null)}});
    assert.equal(kvOne(L.skips), '120 (0\u2013119)');
    assert(modal().textContent.includes(L.noTx));
}
assertR1FeAccessCases('EN');

// Queue invalid coverage -> Coverage unverified & coexist=4 -> Withdrawn / Coverage failed
selectTab('queues');
for (const invalid of [{q_bytes:0},{tx_bytes:0},{q_bytes:420000000},{direct:1},{dt_ms:0},{state:'observing'}]) {
    tick();
    take().success({...activeShapingPayload, uptime: 81000, smart: {...activeShapingPayload.smart, uptime: 80998}, queues: [{...activeShapingPayload.queues[0], ...invalid}]});
    assert.doesNotMatch(modal().textContent, /Verified queue coverage/);
    assert.match(modal().textContent, /Coverage unverified/);
}
tick();
take().success({...activeShapingPayload, uptime: 81004, smart: {...activeShapingPayload.smart, uptime: 81002}, queues: [{...activeShapingPayload.queues[0], coexist:4, rate_kbit:0, cov30:56, direct:509}]});
assert.match(modal().textContent, /Withdrawn/);
assert.match(modal().textContent, /Coverage failed/);
assert.match(modal().textContent, /HTB direct packets \u0394 509/);

// 8. maskLabel & station() MLO diagnostic card + offline transition
const mlEn = ctx.bt10Backhaul.maskLabel;
const links2 = [{id:0,band:6},{id:1,band:5}];
const links3 = [{id:0,band:6},{id:1,band:5},{id:2,band:2}];
assert.equal(mlEn(0, {links:links2}), '0x00 (0 links)');
assert.equal(mlEn(1, {links:links2}), '0x01 (1 link: 6G)');
assert.equal(mlEn(3, {links:links2}), '0x03 (2 links: 6G+5G)');
assert.equal(mlEn(7, {links:links3}, 3), '0x07 (3 links: 6G+5G+2.4G)');
assert.equal(mlEn(8, {links:links3}), '0x08 (1 link: L3)');
assert.equal(mlEn(undefined, {links:links2}), '\u2014');

const legacy = part('function network_set_backhaul_info(', 'function network_set_fronthaul_info(');
assert.match(legacy, /bt10Backhaul\.station\(_obj, _node_info, backhaul_parm\)/);
const fields = {};
const obj = {find(id){return {show(){},text(v){fields[id]=v;},next(){return {text(v){fields[id+'_unit']=v;}};}};}};
const ap = '00:11:22:33:44:55', msta = '02:11:22:33:44:55';
function station(addr){ ctx.bt10Backhaul.station(obj, info, {mac:ap, sta_mac:addr}); return requests.shift(); }
const oldS = station(msta);
const curS = station(msta);
assert(oldS.aborted);
curS.success({error_status:'200', phy:{tx:'6485.3',rx:'3629.6'}, data:{tx:'4.07',rx:'1.84',avg_tx:0,avg_rx:'<img>'}});
assert.equal(fields['#backhaul_mac_title'], 'Upstream MAC');
assert.equal(fields['#phy_rate_tx'], 3629.6);
assert.equal(fields['#phy_rate_rx'], 6485.3);
assert.equal(fields['#data_rate_avg_tx'], '\u2014');

// Offline transition preserves open modal, removes diag links, collapses sidebar grid to 1 col
info.online = 0;
node(first); take().success(activeShapingPayload);
assert.match(host.textContent, /Node offline/);
assert.equal(host.links().length, 0);
assert.equal(host.buttons()[0].parent.style.gridTemplateColumns, 'minmax(0,1fr)');
assert(modal(), 'open modal stays mounted on offline transition');
assert.match(modal().textContent, /Node offline/);
assert.equal(modal().links().length, 0);
assert.equal(station(msta), undefined);

// 9. Full CN Bilingual Verification (Idle Healthy zero false alarm + Dictionaries + R1-FE + maskLabel CN)
info.online = 1;
ctx.ui_lang = 'CN'; load();
assert.equal(modal(), null, 'reload cleanly closes old modal');
node(first); take().success(idleRealPayload);
for (const expected of ['\u65e0\u7ebf\u56de\u7a0b\u76d1\u63a7', '\u67e5\u770b\u56de\u7a0b\u8be6\u60c5', '\u65e0\u7ebf\u8bca\u65ad\u5bfc\u51fa'])
    assert(host.textContent.includes(expected), 'CN sidebar missing: ' + expected);
assert.doesNotMatch(host.textContent, /\u65e0\u6cd5\u8bc1\u5b9e|\u4e1a\u52a1\u6837\u672c\u4e0d\u8db3/);

openDetails();
for (const expected of ['\u65e0\u7ebf\u56de\u7a0b\u8be6\u60c5', 'Wi-Fi 7 \u53cc\u9891 MLO \u805a\u5408\uff086 GHz + 5 GHz\uff09', '\u8fd0\u884c\u5065\u5eb7', '\u53cc\u94fe\u5e76\u884c', '\u7a7a\u95f2\u65c1\u8def', '\u5c31\u7eea\u5f85\u547d', '6,125', '3,403', '\u5f85\u673a\u65e0\u5e27', '\u8f7b\u8f7d\u6309\u9700\u63a2\u6d4b', '\u5e95\u5c42\u534f\u8bae\u4e0e\u5de5\u7a0b\u8bca\u65ad\u53c2\u6570', '\u81ea\u52a8\u8c03\u5ea6', '\u53ea\u8bfb\u89c2\u5bdf']) {
    assert(modal().textContent.includes(expected), 'CN idle modal missing: ' + expected);
}
assert.doesNotMatch(modal().textContent, /\u65e0\u6cd5\u8bc1\u5b9e|\u4e1a\u52a1\u6837\u672c\u4e0d\u8db3|NaN|undefined/);

const mlCn = ctx.bt10Backhaul.maskLabel;
assert.equal(mlCn(0, {links:links2}), '0x00 (0\u94fe)');
assert.equal(mlCn(3, {links:links2}), '0x03 (2\u94fe: 6G+5G)');
assert.equal(mlCn(7, {links:links3}, 3), '0x07 (3\u94fe: 6G+5G+2.4G)');

tick();
take().success({...idleRealPayload, uptime: 65004, smart: {uptime: 65002, enabled: 1, nodes: [{...idleRealPayload.smart.nodes[0], scb: 'scb_zero', reason: 'ready'}]}});
selectTab('identity');
assert(modal().textContent.includes('SCB \u5730\u5740\u672a\u56de\u586b\uff08\u5df2\u7531\u9010\u7ad9\u6838\u9a8c\uff09'), 'CN L3 must display STA-verified scb_zero');
verifyDictionaries('CN');
assertR1FeAccessCases('CN');

// 10. Teardown & non-BT10 model isolation
assert.equal(mlo({rssi5g:'-81'}).quality_text, '\u5f31');
host.root = false; tick();
assert(!timers.size && !host.children.length && !modal());
host.root = true; node(first);
const pending = take();
ctx.based_modelid = 'OTHER'; load();
assert(pending.aborted && !host.children.length && !timers.size && !modal());
node(first);
assert(!ctx.bt10Backhaul && !requests.length);

console.log('PASS BT10 redesigned backhaul UI (3-layer modal + sidebar, idle/shaping/degraded/readonly/triband, 34 reasons + 29 queueReasons, 4-tab L3, 4s poll preservation, Smart Haul capsule, 120s R1-FE probe, MAC copy, CN/EN, pure ASCII, safe DOM):', root);
