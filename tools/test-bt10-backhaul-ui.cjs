// Run with Node.js, optionally passing an extracted firmware's www directory.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = process.argv[2] || path.join(__dirname, '../asuswrt/release/src/router/www');
const src = fs.readFileSync(path.join(root, 'aimesh/aimesh_topology.html'), 'utf8');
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
assert.doesNotMatch(panel, /innerHTML|\.html\(|\.insertAdjacentHTML|document\.write|<[^>]*\bonclick\s*=/i);

class Element {
    constructor(tag) {
        this.tag = tag;
        this.style = {};
        this.children = [];
        this.label = '';
        this.parent = null;
        this.scrollTop = 0;
    }
    get parentNode() { return this.parent; }
    get isConnected() { return this.root || !!this.parent?.isConnected; }
    get textContent() { return this.label + this.children.map(c => c.textContent).join(' '); }
    set textContent(value) { this.label = value; this.children = []; }
    appendChild(el) {
        if (el.parent) el.remove();
        this.children.push(el);
        el.parent = this;
    }
    insertBefore(el) { this.appendChild(el); }
    querySelector() { return null; }
    setAttribute(name, val) { this[name] = val; }
    remove() {
        if (!this.parent) return;
        this.parent.children = this.parent.children.filter(c => c !== this);
        this.parent = null;
    }
    links() { return this.children.flatMap(c => c.tag === 'a' ? [c] : c.links()); }
    buttons() { return this.children.flatMap(c => c.tag === 'button' ? [c] : c.buttons()); }
}

const cap = '00:01:02:03:04:05', first = '02:11:22:33:44:AA', second = '02:11:22:33:44:BB';
const host = new Element('host');
host.root = true;
const head = new Element('head');
head.root = true;
const body = new Element('body');
body.root = true;
const docListeners = new Map();
const requests = [], writes = [], timers = new Map();
let clock = 1000, next = 0;
const group = {removeClass(){return this;}, addClass(){}, find(){return this;}, parent(){return this;}, hide(){}, show(){}};
const ctx = vm.createContext({
    based_modelid:'BT10', ui_lang:'EN', cap_mac:cap, current_click_mac:cap, current_click_tab:'client',
    aimesh_data:{cfg_clientlist:[cap,first,second].map(mac => ({mac,online:1}))},
    document:{
        head,
        body,
        getElementById:id => head.children.find(c => c.id === id) || null,
        createElement:tag => new Element(tag),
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
    setTimeout:fn => { timers.set(++next,fn); return next; },
    clearTimeout:id => timers.delete(id),
    $:Object.assign(() => group, {ajax:options => {
        requests.push(options);
        return {abort(){ options.aborted = true; options.error(); }};
    }}),
    httpApi:{nvramSet(data, callback){ writes.push({data:JSON.parse(JSON.stringify(data)), callback}); }}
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
function modalButtons() {
    const m = modal();
    assert(m, 'modal must be open');
    const btns = m.buttons();
    const closeBtn = btns.find(b => b.textContent === '×');
    const toggle = btns.find(b => /read-only|Enable steering|Reading setting|只读|启用调度|读取设置/.test(b.textContent));
    const run = btns.find(b => /120 s|Test running|120 秒|短测进行中/.test(b.textContent));
    assert(closeBtn && toggle && run, 'expected close, toggle, and run buttons in modal');
    return {closeBtn, toggle, run};
}
function fireKey(key) {
    for (const fn of [...(docListeners.get('keydown') || [])]) fn({key});
}
function take(method='GET') {
    const req = requests.shift();
    assert.equal(req.type,method);
    assert.equal(req.url, method === 'GET' ? '/bt10_backhaul.cgi' : '/bt10_probe.cgi');
    assert(req.timeout > 0 && req.dataType === 'json');
    return req;
}
function tick() {
    assert.equal(timers.size,1);
    const [id,fn] = timers.entries().next().value;
    timers.delete(id);
    clock += 4000;
    fn();
}
function mlo(data, online=1) {
    return ctx.get_connect_quality({product_id:'BT10',re_path:'512',online,mlo_status:data});
}
load();
// Idempotent scoped style injection into document.head.
assert.equal(head.children.filter(c => c['data-bt10-style'] === '1').length, 1);
const styleNode = head.children.find(c => c['data-bt10-style'] === '1');
assert.match(styleNode.textContent, /not-allowed/);
assert.match(styleNode.textContent, /max-width:560px/);
assert.match(styleNode.textContent, /min-height:40px/);
load();
assert.equal(head.children.filter(c => c['data-bt10-style'] === '1').length, 1, 'reloading must not duplicate style tag');
for (const [value,expected] of [[-69,3],[-70,2],[-80,2],[-81,1],[0,-1],[-127,-1],['',-1],['-12px',-1],['<img>',-1]])
    assert.equal(mlo({rssi6g:value}).quality,expected);
assert.equal(mlo().quality,-1);
assert.equal(mlo(null,0).quality,0);
assert.equal(mlo({rssi5g:'-64',rssi6g:'-88'}).rssi,-88);
assert.equal(mlo({rssi5g:'-64',rssi6g:'-88'}).quality_text,'Weak');
const links = mlo({rssi2g:'',rssi5g:'-63',rssi6g:'<img>',rssi_bad:'<script>'}).rssi_info;
assert.equal(links.length,3);
assert.doesNotMatch(JSON.stringify(links), /<|NaN/);

node(cap);
assert.equal(requests.length,0);
node(first); node(first);
assert.equal(requests.length,1);
const data = {
    uptime:1000,configured:false,channels:['0','48/160','11'],
    smart:{uptime:990,enabled:0,nodes:[{mac:second, links:[{id:0,rssi:-33}]},
        {mac:first.toLowerCase(),control:1,pending:0,links:[
            {id:0,unit:1,band:5,rssi:-65,txop:50,retry:2,obss:39,exhausted:5,tid:255,requested:240},
            {id:1,unit:0,band:6,rssi:-81,retry:-1}]}]},
    probe:{mac:first,uptime:999,running:0,sent:10,received:9,p95:6,p99:8,jitter:2,
        history:[1,2,4,null,8],cpu:31,softdrops:3,squeeze:1,accel:0}
};
take().success(data);
// Sidebar stays compact: shows summary badges, band RSSI, and buttons, without the verbose modal dump.
for (const value of ['Wireless backhaul','-65 dBm','-81 dBm','Read-only','Backhaul Details','Diagnostics'])
    assert(host.textContent.includes(value), 'sidebar missing: ' + value);
assert.doesNotMatch(host.textContent, /-33 dBm|-1%|NaN|SCB reads|Driver verification/);
assert.equal(modal(), null);
assert.equal(writes.length,0);
const shortcut = host.links()[0];
assert.equal(shortcut.textContent, 'Diagnostics');
assert.equal(shortcut.href, '/Main_WirelessDiag_Content.asp?noWrapper#node=' + encodeURIComponent(first));

// Open modal and verify complete telemetry, controls, body overflow lock/restore, Esc/backdrop/X close, and in-place refresh.
body.style.overflow = 'auto';
openDetails();
assert.equal(body.style.overflow, 'hidden');
// Calling openDetails click again while already open must not clobber saved overflow.
host.buttons().find(b => /Backhaul Details/.test(b.textContent)).onclick();
assert.equal(body.style.overflow, 'hidden');
// Missing verified (undefined) pill uses neutral muted tone, not orange warn.
const findAll = (el, pred) => [...(pred(el) ? [el] : []), ...el.children.flatMap(c => findAll(c, pred))];
const vPills = findAll(modal(), el => el['data-bt10-verified-pill'] === '1');
assert.equal(vPills.length, 2);
assert(vPills.every(p => p['data-bt10-tone'] === 'muted'), 'undefined verified must use muted pill tone');
for (const value of ['-65 dBm','-81 dBm','50% / 39%','2% / 5%','0xff / 0xf0','Auto','48/160','10.0%','8 ms','31%','Absent','Read-only'])
    assert(modal().textContent.includes(value), 'modal missing: ' + value);
assert.doesNotMatch(modal().textContent, /-33 dBm|-1%|NaN/);
// Verify Esc closes modal and cleans up keydown listener & body overflow.
assert.equal(docListeners.get('keydown').size, 1);
fireKey('Escape');
assert.equal(modal(), null);
assert.equal(docListeners.get('keydown').size, 0);
assert.equal(body.style.overflow, 'auto');
// Re-open, click backdrop to close, re-open, click X to close, then keep open for full suite.
openDetails().onclick({target: modal()});
assert.equal(modal(), null);
assert.equal(body.style.overflow, 'auto');
openDetails();
assert.equal(body.style.overflow, 'hidden');
modalButtons().closeBtn.onclick();
assert.equal(modal(), null);
assert.equal(body.style.overflow, 'auto');
const persistentOverlay = openDetails();
assert.equal(body.style.overflow, 'hidden');
const persistentBody = persistentOverlay.children[0].children[1];
persistentBody.scrollTop = 185;

let {run, toggle} = modalButtons();
run.onclick(); run.onclick();
const req = take('POST');
assert.equal(req.data.node,first);
assert.equal(requests.length,0);
req.success({ok:true});
take().success({...data,probe:{...data.probe,running:1}});
assert.equal(modal(), persistentOverlay, 'modal overlay must persist without flicker across polls');
assert.equal(persistentBody.scrollTop, 185, 'modal scrollTop must be preserved across polls');
assert(run.disabled);
assert.match(modal().textContent,/Replies so far/);
assert.doesNotMatch(modal().textContent,/10\.0%|sent · loss/);
toggle.onclick(); toggle.onclick();
assert.equal(writes.length,1);
assert.deepEqual(writes[0].data,{action_mode:'apply',smarthaul_enable:'1'});
writes[0].callback();
take().success({...data,configured:true});
assert.match(modal().textContent,/Setting confirmed/);
toggle.onclick();
assert.equal(writes[1].data.smarthaul_enable,'0');
clock += 11000; tick();
take().success({...data,configured:1,uptime:1020,probe:{...data.probe,running:1}});
assert.match(modal().textContent,/unconfirmed/);
assert.match(host.textContent,/Stale/);
assert.match(modal().textContent,/Test data stale/);
assert.doesNotMatch(modal().textContent,/dBm|8 ms/);
tick(); take().success({...data, uptime:2000});
assert.doesNotMatch(modal().textContent,/8 ms/);
tick(); take().success({...data,probe:{...data.probe,error:1}});
assert.match(modal().textContent,/Incomplete test/);
assert.doesNotMatch(modal().textContent,/8 ms/);
run.onclick();
take('POST').success({ok:true});
take().success(data);
assert.doesNotMatch(modal().textContent,/8 ms/);
clock += 13000; tick(); take().success(data);
assert.match(modal().textContent,/Test unconfirmed/);
assert(!run.disabled);
ctx.document.hidden = true;
tick(); assert.equal(requests.length,0);
ctx.document.hidden = false;
tick(); take().error();
assert.match(host.textContent,/retrying/);
assert.match(modal().textContent,/retrying/);
assert(run.disabled && toggle.disabled);
tick();
const slow = take();
// Switching nodes cleanly closes the previous node's modal, keydown listener, and restores body overflow.
node(second);
assert(slow.aborted);
assert.equal(modal(), null);
assert.equal(docListeners.get('keydown').size, 0);
assert.equal(body.style.overflow, 'auto');
take().success(data);
slow.success(data);
assert.doesNotMatch(host.textContent,/-65 dBm|8 ms/);
assert.match(host.textContent,/-33 dBm/);
openDetails();
modalButtons().run.onclick();
take('POST').error();
take().success({uptime:2,smart:null,probe:null,channels:['<img>']});
assert.match(modal().textContent,/Test unconfirmed/);
assert.doesNotMatch(modal().textContent,/dBm|8 ms/);
ctx.control_category_block('client');
assert(!timers.size && !host.children.length && !modal() && !docListeners.get('keydown')?.size);
assert.equal(body.style.overflow, 'auto');

// Distinguish link activity from MLD membership. Include a genuine zero
// and a missing field in the same window, and an asymmetric TID map.
const ap = '00:11:22:33:44:DD', msta = '02:12:13:14:15:16';
const full = {id:1,unit:0,band:6,bss:0,channel:37,bw:320,bssid:ap,sta:msta,active:1,assoc:3,
    tid_dl:255,tid_ul:15,requested:240,reason:'tid',rssi:-57,rssi_src:'scb',windows:3,stability:91,
    tx_phy:6485300,rx_phy:3629600,tx_mcs:10,tx_nss:3,tx_gi:800,rx_mcs:9,rx_nss:2,rx_gi:1600,
    ms:3000,tx_kbps:12064200,rx_kbps:0,tx_bytes:4524075000,rx_bytes:0,stats_src:'scb',
    tx_pkts:75000,rx_pkts:0,successes:74992,retries:123,drops:8};
const bad = {id:0,unit:1,band:5,tx_phy:0,rx_phy:null,tx_kbps:'33',rx_kbps:-9,tx_mcs:-1,rx_nss:9,
    tx_gi:99,windows:1,stability:100,reason:'<img>',rssi_src:'constructor',stats_src:'<img>',
    sta:'<script>',bssid:'00:00:00:00:00:00',assoc:3,active:1,tid_dl:0,tid_ul:256};
const snapshot = {mac:first,mld:second,control:0,pending:0,reason:'no_scb',
    active:1,assoc:3,hits:2,wait:5,rtt_us:1234,links:[full,bad]};
const expanded = {...data, smart:{uptime:1000,enabled:1,nodes:[snapshot]}};
const info = ctx.aimesh_data.cfg_clientlist[1];
info.re_path = 512;
node(first); take().success(expanded);
openDetails();
for(const value of ['No SCB stats', 'TID map mismatch', '2 / 5',second,'0x03 / 0x01','1.234 ms',
    '37 / 320 MHz', 'On / Off','6485.3 / 3629.6','12064.2 / 0','10 / 3 / 0.8 μs','9 / 2 / 1.6 μs',
    '0xff / 0x0f / 0xf0','91 / 3',ap,msta,'3000 ms','4524075000 / 0','75000 / 0',
    '74992 / 8 / 123','0x00 / — / —','— / 1','one station record','does not sum links'])
    assert(modal().textContent.includes(value), 'modal missing: ' + value);
assert.doesNotMatch(modal().textContent, /<img>|<script>|constructor|NaN|undefined|100 \/ 1|00:00:00:00:00:00/);
const details = el => el.tag === 'details' ? [el] : el.children.flatMap(details);
let dList = details(modal());
// Per-link details + driver verification details: collapsed by default, preserved across polls.
assert(dList.length === 3 && dList.every(d => !d.open));
dList[0].open = true; dList[0].ontoggle();
dList[2].open = true; dList[2].ontoggle(); // driver verification <details>
tick(); take().success(expanded);
dList = details(modal());
assert(dList[0].open && !dList[1].open && dList[2].open);
tick(); take().success({...expanded,smart:{...expanded.smart,nodes:[snapshot,snapshot]}});
assert.doesNotMatch(modal().textContent,/6485.3/);
assert.match(modal().textContent,/No reliable/);

// Complete and partial maps are distinct from actual unicast deltas.
const smart7 = {...snapshot,expected:3,effective_active:3,effective_assoc:3,scb:'no_scb',maps:'local',
    links:[{...full,verified:1,msi:'primary',tx_bytes:120},
           {...full,id:0,unit:1,band:5,verified:1,msi:'secondary',tx_bytes:375}]};
const port = {dev:'wds0.1',group:'d0211223344aa-0211223344bb-3',state:'regulating',reason:'hold',
    dt_ms:2000,tx_bytes:200000,q_bytes:199000,coverage_pct:99,tx_kbit:800,q_kbit:796,
    rate_kbit:84000,active_mask:3,rtt_us:2345,rtt_p95_us:6543,rtt_n:8,air_us:5678,
    local_busy:1,air_busy:0,backlog:5432,drops:7};
const history = lost => Array.from({length:120},(_,i) => lost.includes(i) ? null : 1);
const access7 = {reason:'done',unit:1,ps:1,samples:12,ps_samples:5,apsd:3,rssi_dbm:-47,
    sent:120,received:118,p95_us:2934,history:history([2,3])};
const probe7 = {...data.probe,sent:120,received:117,history:history([1,2,55]),start_uptime:880,
    squeeze_cpu:[0,17,2,51],squeeze:70,access:access7};
function refresh7(n,queues,probe=probe7){
    tick(); take().success({...expanded,smart:{...expanded.smart,nodes:[n]},queues,probe});
}
refresh7(smart7,[port,{...port,group:'d0211223344bc-0211223344bb-3',dev:'other'}]);
// Sidebar compactly reflects verified MLO, shaping rate, and peer RTT / P95.
for (const value of ['Two links MLO','84 Mbps','2.345 ms / 6.543 ms','6 GHz','5 GHz','CH 37 · 320M','-57 dBm'])
    assert(host.textContent.includes(value), 'sidebar missing: ' + value);
for(const value of ['Two links','Verified per link','0.00032 / 0','Wireless backhaul links',
    'Local link map','Verified assoc.','Verified active','0x03 (2 links: 5G+6G)',
    '2.5%','1–2, 55','1 / 2 / 1','CPU3 51','-47 dBm','2.934 ms','On / 5 / 12',
    'Group peer probe','wds0.1','2.345 ms / 6.543 ms / 8','199000 / 200000','99%',
    '5432 / 7','5678 μs','84 Mbps']) assert(modal().textContent.includes(value), 'modal missing: ' + value);
assert.doesNotMatch(modal().textContent,/other|NaN|undefined/);

// Verified full-group impl103 with scb_zero shows clear STA-verified label instead of error.
refresh7({...smart7,maps:'full',scb:'scb_zero',reason:'ready',links:[
    {...full,verified:1,msi:'primary',reason:'ready',tx_bytes:120},
    {...full,id:0,unit:1,band:5,verified:1,msi:'secondary',reason:'ready',tx_bytes:375}]}, [port]);
assert.match(modal().textContent, /SCB address absent \(STA-verified\)/);
assert.doesNotMatch(host.textContent, /SCB address absent/);

refresh7({...smart7,maps:'partial',effective_active:1},
    [{...port,q_bytes:250001,coverage_pct:125}],{...probe7,access:{...access7,reason:'changed'}});
assert.match(modal().textContent,/Single link/);
assert.match(modal().textContent,/outside 80–125%/);
assert.doesNotMatch(modal().textContent,/Two links|Missing on both|2.934 ms/);
refresh7({...smart7,maps:'unknown',reason:'msi_conflict'},[{...port,q_bytes:undefined}],
    {...probe7,access:{...access7,received:119}});
assert.match(modal().textContent,/Unproven/);
assert.doesNotMatch(modal().textContent,/Missing on both|5432|99%/);
refresh7(smart7,[{...port,group:'d0211223344aa-0211223344cc-3'}]);
assert.doesNotMatch(modal().textContent,/wds0.1|6.543 ms/);
refresh7(smart7,[{mac:'0211223344aa',reason:'fdb',rtt_us:2654,rtt_n:1,rtt_p95_us:9753}],
    {...probe7,access:{...access7,received:0,history:Array(120).fill(null)}});
assert.match(modal().textContent,/Node only/);
assert.match(modal().textContent,/2.654 ms/);
assert.match(modal().textContent,/ignore ICMP/);
assert.doesNotMatch(modal().textContent,/Missing on both|9.753 ms/);

// .8: reproduce a single independently verified link, then a verified group.
const primary8 = {...full,unit:0,id:0,msi:'primary',verified:1,tx_bytes:13327,rx_bytes:4406,
    sample_ms:3004,sample_frames:17,sample_retries:5,sample_ready:0};
const sparse8 = {...snapshot,expected:7,scb:'scb_peer',maps:'unknown',reason:'scb_peer',
    scb_tries:5,scb_local:0,scb_zero:2,scb_alias:1,scb_foreign:1,scb_exact:0,scb_io:1,scb_bad:0,
    links:[primary8,{id:1,unit:1,msi:'missing',verified:0},{id:2,unit:2,msi:'missing',verified:0}]};
const observer8 = {mac:'0211223344aa',reason:'mlo',detail:'cfg_missing',qos:1};
const a8 = {...access7,unit:0,bss:1,ap_apsd:1,ap_wmm:1,bi_tu:100,dtim:1,ps_max_us:1700,
    history:history([2,3]).map((x,i)=>i===55||i===71||i===81 ? 116.912:x),
    ps_history:Array.from({length:120},(_,i)=>i===71 ? null : i%2),
    ps_on:{sent:59,received:58,over50:2,p95_us:1000},
    ps_off:{sent:60,received:59,over50:0,p95_us:1000}};
const p8 = {...probe7,history:probe7.history.map((x,i)=>i===81 ? 65:x),access:a8};
refresh7(sparse8,[observer8],p8);
for(const value of ['SCB peer mismatch','1 / 3','5 / 0 / 1','2 / 1 / 0','17 / 3004 ms','Missing band address',
    'Adaptive QoS','wl0.1','100 TU / 1','1.7 ms','58 / 59 / 2','59 / 60 / 0','1 / 0 / 1',
    'P99 / peak','116.912 ms','71, 81']) assert(modal().textContent.includes(value), 'modal missing: ' + value);
assert.doesNotMatch(modal().textContent,/Verified queue coverage|Three links|NaN|undefined/);
const filled8={...smart7,links:[{...primary8,sample_frames:38,sample_ready:1,sample_ms:6100},
    {...full,id:1,unit:1,band:5,verified:1,msi:'sta',tid_src:'peer',tx_bytes:375}]};
// A local third radio does not invalidate a verified two-link peer.
const peerPair={...filled8,expected:7,reported_assoc:3,maps:'full',links:[
    filled8.links[0],{...filled8.links[1],lookup:'auth'}]};
refresh7(peerPair,[observer8]);
assert.match(modal().textContent,/Two links/);
assert(modal().textContent.includes('0x07 (3 links: 6G+5G+2.4G)'));
assert(modal().textContent.includes('0x03 (2 links: 6G+5G)'));
assert.match(modal().textContent,/Authenticated list/);
assert.doesNotMatch(modal().textContent,/Three links|Verified queue coverage/);
const missingPair = {...peerPair,reason:'msi_missing',maps:'unknown',effective_assoc:undefined,
    effective_active:undefined,scb:'scb_zero',links:[primary8,{id:1,unit:1,verified:0,msi:'missing',lookup:'no_match'}]};
refresh7(missingPair,[observer8]);
for(const v of ['Primary MSI association','0x03','1 / 2','No matching station','Unproven'])
    assert(modal().textContent.includes(v), v);
assert.doesNotMatch(modal().textContent,/Two links|Three links|Verified queue coverage/);
for(const invalid of [{effective_active:5},{effective_assoc:2},{effective_assoc:4},
    {reported_assoc:7},{reported_assoc:8},{reported_assoc:undefined},
    {links:[peerPair.links[0],peerPair.links[0]]},{links:[primary8]},
    {links:peerPair.links.map(l=>({...l,verified:0})),scb:'ok',active:3}]) {
    refresh7({...peerPair,...invalid},[observer8]);
    assert.doesNotMatch(modal().textContent,/Two links|Three links/);
}
refresh7({...smart7,expected:7,reported_assoc:7,effective_assoc:7,effective_active:3,
    maps:'partial',scb:'ok',active:3,reason:'partial_active',links:[...smart7.links,
    {...full,id:2,unit:2,verified:1}]},[observer8]);
assert.match(modal().textContent,/Partial activity, steering paused/);
assert.match(modal().textContent,/Two links/);
assert.doesNotMatch(modal().textContent,/Link map mismatch|Three links/);
const active8={...port,qos:1,coexist:2,cov30:97,cov_n:4,filled:2,share_pct:83};
refresh7(filled8,[active8],p8);
for(const value of ['Verified queue coverage','Regulating','97% / 4','83%','STA only','Peer map','38 / 6100 ms','Two links'])
    assert(modal().textContent.includes(value),value);
for (const invalid of [{q_bytes:0},{tx_bytes:0},{q_bytes:250001},{direct:1},{dt_ms:0},{state:'observing'}]) {
    refresh7(filled8,[{...active8,...invalid}],p8);
    assert.doesNotMatch(modal().textContent,/Verified queue coverage/);
    assert.match(modal().textContent,/Coverage unverified/);
}
refresh7(filled8,[{...active8,coexist:2,rate_kbit:0,cov_n:0,share_pct:101}],
    {...p8,access:{...a8,reason:'changed'}});
assert.doesNotMatch(modal().textContent,/58 \/ 59 \/ 2|Verified queue coverage|101%|116.912|97%|wl0\.1/);
refresh7(sparse8,[{...observer8,detail:'<img>'}],
    {...p8,access:{...a8,ps_history:[1],ps_on:{...a8.ps_on,over50:125},ap_wmm:'<script>'}});
assert.doesNotMatch(modal().textContent,/58 \/ 59 \/ 2|<script>|<img>|NaN|undefined/);
refresh7(filled8,[{...active8,coexist:4,rate_kbit:0,cov30:56,direct:509}],{...p8,access:{...a8,history:history([]),received:120}});
assert.match(modal().textContent,/Coverage failed/);
assert.match(modal().textContent,/HTB direct packets Δ 509/);
assert.doesNotMatch(modal().textContent,/58 \/ 59 \/ 2|Verified queue coverage/);

// RT-202614-UI-01 + Stage R1-FE DEFECT-02: probe.access.ps_max_us valid domain [1, 30000000] us (EN & CN).
function assertPsMaxGap(lang) {
    const label = lang === 'CN' ? '状态取样至发送最长间隔' : 'Max sample-to-send gap';
    const gapRows = () => findAll(modal(), el => el.className === 'bt10-kv' && el.children[0]?.textContent === label);
    for (const [us, expected] of [[26000, '26 ms'], [100000, '100 ms'], [180000, '180 ms'], [650000, '650 ms'], [30000000, '30000 ms']]) {
        refresh7(filled8, [active8], {...p8, access:{...a8, ps_max_us:us}});
        assert(modal().textContent.includes('58 / 59 / 2'), `${lang} accessTail must render for ps_max_us=${us}`);
        const rows = gapRows();
        assert.equal(rows.length, 1, `${lang} ps_max_us=${us} should render gap row`);
        assert.equal(rows[0].children[1].textContent, expected, `${lang} ps_max_us=${us} should format as ${expected}`);
    }
    for (const badUs of [30000001, 0, -1]) {
        refresh7(filled8, [active8], {...p8, access:{...a8, ps_max_us:badUs}});
        assert(modal().textContent.includes('58 / 59 / 2'), `${lang} accessTail must render for rejected ps_max_us=${badUs}`);
        assert.equal(gapRows().length, 0, `${lang} ps_max_us=${badUs} must not render gap row`);
        assert(!modal().textContent.includes(label), `${lang} ps_max_us=${badUs} must omit gap label`);
    }
}
assertPsMaxGap('EN');

// Stage R1-FE (DEFECT-01..04 + 3A P2-4): skipped_seq separation, ps_max_us, unknown PS deduction, roam_count, tx_sent==0 (EN & CN).
function buildPsFields(hist, extraUnknown = []) {
    const ps_history = hist.map((v, i) => (v === null || extraUnknown.includes(i)) ? null : (i % 2));
    const agg = flag => {
        const sub = hist.filter((_, j) => ps_history[j] === flag);
        const rec = sub.filter(v => typeof v === 'number');
        return {sent: sub.length, received: rec.length, over50: rec.filter(v => v > 50).length, p95_us: rec.length >= 20 ? 1500 : null};
    };
    return {ps_history, ps_off: agg(0), ps_on: agg(1)};
}
function assertR1FeAccessCases(lang) {
    const cn = lang === 'CN';
    const L = {
        recvSent: cn ? '接入应答 / 发送 / P95' : 'Access received / sent / P95',
        skips: cn ? '本机抗尖峰跳拍' : 'Local spike-guard skips',
        missSeq: cn ? '缺失序号（从 0 起）' : 'Missing seq (zero-based)',
        lossRuns: cn ? '缺失段数 / 最长连续缺失' : 'Loss runs / longest',
        compare: cn ? '两路均缺失 / 仅节点 / 仅终端' : 'Missing on both / node only / client only',
        psGap: cn ? '状态取样至发送最长间隔' : 'Max sample-to-send gap',
        unknownPs: cn ? '发包前状态未知的次数' : 'Unknown pre-send status',
        roams: cn ? '期间漫游次数' : 'Roams during test',
        noTx: cn ? '本机未发出接入探测包，无法比较' : 'No client probes transmitted; cannot compare',
        ignoreIcmp: cn ? '不响应 ICMP' : 'ignore ICMP',
    };
    const kvRows = label => findAll(modal(), el => el.className === 'bt10-kv' && el.children[0]?.textContent === label);
    const kvOne = label => {
        const rows = kvRows(label);
        assert.equal(rows.length, 1, `${lang}: expected 1 row for ${label}, got ${rows.length}`);
        return rows[0].children[1].textContent;
    };

    // 1a. Pure skip (zero real air loss, zero node loss) with skipped_seq:[15,20,21].
    const pureSkipHist = history([15, 20, 21]);
    const pureSkipAccess = {
        ...a8, sent:120, tx_sent:117, skipped:3, skipped_seq:[15, 20, 21], received:117,
        p95_us:8320, ps_max_us:650000, roam_count:0, history:pureSkipHist, ...buildPsFields(pureSkipHist)
    };
    const cleanNodeProbe = {...p8, sent:120, received:120, history:history([]), access:pureSkipAccess};
    refresh7(filled8, [active8], cleanNodeProbe);
    assert.equal(kvOne(L.recvSent), '117 / 117 / 8.32 ms');
    assert.equal(kvOne(L.skips), '3 (15, 20–21)');
    assert.equal(kvOne(L.psGap), '650 ms');
    assert.equal(kvOne(L.unknownPs), '0');
    assert.equal(kvRows(L.missSeq).length, 0, `${lang}: pure skip must not render Missing seq`);
    assert.equal(kvRows(L.lossRuns).length, 0, `${lang}: pure skip must not render Loss runs`);
    assert.equal(kvRows(L.compare).length, 0, `${lang}: zero real loss on both sides must omit comparison row`);
    assert.equal(kvRows(L.roams).length, 0, `${lang}: roam_count=0 must omit roam row`);
    assert.doesNotMatch(modal().textContent, /NaN|undefined/);

    // 1b. Pure skip + 1 genuine unknown pre-send PS at slot 71 + node loss at skipped slot 15.
    const pureSkipWithUnk = {...pureSkipAccess, ...buildPsFields(pureSkipHist, [71])};
    refresh7(filled8, [active8], {...p8, sent:120, received:119, history:history([15]), access:pureSkipWithUnk});
    assert.equal(kvOne(L.recvSent), '117 / 117 / 8.32 ms');
    assert.equal(kvOne(L.skips), '3 (15, 20–21)');
    assert.equal(kvOne(L.unknownPs), '1');
    assert.equal(kvOne(L.compare), '0 / 1 / 0');
    assert.equal(kvRows(L.missSeq).length, 1, `${lang}: only node Missing seq should render`);
    assert.equal(kvRows(L.lossRuns).length, 1, `${lang}: only node Loss runs should render`);

    // 1c. Degraded pure skip payload without skipped_seq.
    const degradedPureSkip = {...pureSkipWithUnk};
    delete degradedPureSkip.skipped_seq;
    refresh7(filled8, [active8], {...p8, sent:120, received:119, history:history([15]), access:degradedPureSkip});
    assert.equal(kvOne(L.recvSent), '117 / 117 / 8.32 ms');
    assert.equal(kvOne(L.skips), '3');
    assert.equal(kvOne(L.unknownPs), '1');
    assert.equal(kvOne(L.compare), '0 / 1 / 0');
    assert.equal(kvRows(L.missSeq).length, 1);

    // 2a. Mixed skip [15,20,21] + real air losses [40,41], node lost [15,40], roam_count:2.
    const mixedHist = history([15, 20, 21, 40, 41]);
    const mixedAccess = {
        ...a8, sent:120, tx_sent:117, skipped:3, skipped_seq:[15, 20, 21], received:115,
        p95_us:8320, ps_max_us:650000, roam_count:2, history:mixedHist, ...buildPsFields(mixedHist, [71])
    };
    refresh7(filled8, [active8], {...p8, sent:120, received:118, history:history([15, 40]), access:mixedAccess});
    assert.equal(kvOne(L.recvSent), '115 / 117 / 8.32 ms');
    assert.equal(kvOne(L.skips), '3 (15, 20–21)');
    assert.equal(kvOne(L.roams), '2');
    assert.equal(kvOne(L.unknownPs), '3'); // non-skipped nulls: 40, 41, 71
    assert.equal(kvOne(L.compare), '1 / 1 / 1'); // both:40, node-only:15, client-only:41
    const missRows = kvRows(L.missSeq);
    assert.equal(missRows.length, 2);
    assert.equal(missRows[0].children[1].textContent, '15, 40');
    assert.equal(missRows[1].children[1].textContent, '40–41');
    const runRows = kvRows(L.lossRuns);
    assert.equal(runRows.length, 2);
    assert.equal(runRows[1].children[1].textContent, '1 / 2');

    // 2b. Degraded mixed payload without skipped_seq must not falsely attribute skips to client losses.
    const degradedMixed = {...mixedAccess};
    delete degradedMixed.skipped_seq;
    refresh7(filled8, [active8], {...p8, sent:120, received:118, history:history([15, 40]), access:degradedMixed});
    assert.equal(kvOne(L.recvSent), '115 / 117 / 8.32 ms');
    assert.equal(kvOne(L.skips), '3');
    assert.equal(kvRows(L.missSeq).length, 1, `${lang}: degraded mixed must omit ambiguous client Missing seq`);
    assert.equal(kvRows(L.compare).length, 0, `${lang}: degraded mixed must omit ambiguous two-way comparison`);

    // 4. roam_count domain check: 120 accepted; 0, 121, -1, '2' omitted.
    refresh7(filled8, [active8], {...cleanNodeProbe, access:{...pureSkipAccess, roam_count:120}});
    assert.equal(kvOne(L.roams), '120');
    for (const badRoam of [0, 121, -1, '2', null]) {
        refresh7(filled8, [active8], {...cleanNodeProbe, access:{...pureSkipAccess, roam_count:badRoam}});
        assert.equal(kvRows(L.roams).length, 0, `${lang}: roam_count=${badRoam} must omit roam row`);
    }

    // 5a. tx_sent:0, skipped:120 with reason:'done' defensive fallback (with and without skipped_seq).
    const allSkipSeq = Array.from({length:120}, (_, i) => i);
    const allSkipDone = {
        ...a8, reason:'done', sent:120, tx_sent:0, skipped:120, skipped_seq:allSkipSeq,
        received:0, p95_us:null, history:Array(120).fill(null), ps_history:Array(120).fill(null)
    };
    refresh7(filled8, [active8], {...cleanNodeProbe, access:allSkipDone});
    assert.equal(kvOne(L.recvSent), '0 / 0 / —');
    assert.equal(kvOne(L.skips), '120 (0–119)');
    assert(modal().textContent.includes(L.noTx), `${lang}: all-skip done must show no-tx message`);
    assert(!modal().textContent.includes(L.ignoreIcmp), `${lang}: all-skip done must never claim ignore ICMP`);
    assert.equal(kvRows(L.missSeq).length, 0);
    assert.equal(kvRows(L.lossRuns).length, 0);
    assert.equal(kvRows(L.compare).length, 0);
    assert.doesNotMatch(modal().textContent, /NaN|undefined/);

    const allSkipDoneDegraded = {...allSkipDone};
    delete allSkipDoneDegraded.skipped_seq;
    refresh7(filled8, [active8], {...cleanNodeProbe, access:allSkipDoneDegraded});
    assert.equal(kvOne(L.recvSent), '0 / 0 / —');
    assert.equal(kvOne(L.skips), '120');
    assert(modal().textContent.includes(L.noTx));
    assert(!modal().textContent.includes(L.ignoreIcmp));

    // 5b. tx_sent:0, skipped:120 with reason:'error' (Stage R1-BE contract).
    refresh7(filled8, [active8], {...cleanNodeProbe, access:{...allSkipDone, reason:'error'}});
    assert.equal(kvOne(L.skips), '120 (0–119)');
    assert(modal().textContent.includes(L.noTx), `${lang}: all-skip error must show no-tx message`);
    assert(!modal().textContent.includes(L.ignoreIcmp));
    assert.doesNotMatch(modal().textContent, /NaN|undefined/);

    // 6. Fail-closed when received > tx_sent.
    refresh7(filled8, [active8], {...cleanNodeProbe, access:{...pureSkipAccess, received:118, history:history([15, 20])}});
    assert.equal(kvRows(L.recvSent).length, 0, `${lang}: received > tx_sent must fail closed`);
}
assertR1FeAccessCases('EN');

// Stage 2A: maskLabel formatting, 2-link / 3-link / 0x00 / legacy JSON compatibility (EN).
const bt10Links2 = [{...primary8, id:0, unit:0, band:6, verified:1, msi:'primary'},
    {...full, id:1, unit:1, band:5, verified:1, msi:'secondary', tx_bytes:375}];
const bt10Links3 = [...bt10Links2, {...full, id:2, unit:2, band:2, verified:1, msi:'secondary', tx_bytes:120}];
const mlEn = ctx.bt10Backhaul.maskLabel;
assert.equal(mlEn(0, {links:bt10Links2}), '0x00 (0 links)');
assert.equal(mlEn('0x00', {links:bt10Links2}), '0x00 (0 links)');
assert.equal(mlEn('0', null), '0x00 (0 links)');
assert.equal(mlEn(1, {links:bt10Links2}), '0x01 (1 link: 6G)');
assert.equal(mlEn('0x1', {links:bt10Links2}), '0x01 (1 link: 6G)');
assert.equal(mlEn(3, {links:bt10Links2}), '0x03 (2 links: 6G+5G)');
assert.equal(mlEn('0x03', {links:bt10Links2}, 2), '0x03 (2 links: 6G+5G)');
assert.equal(mlEn(3, {links:bt10Links2}, 9), '0x03 (2 links: 6G+5G)');
assert.equal(mlEn(7, {links:bt10Links2}), '0x07 (3 links: 6G+5G+2.4G)');
assert.equal(mlEn('0X07', null), '0x07 (3 links: 6G+5G+2.4G)');
assert.equal(mlEn(5, {links:bt10Links3}), '0x05 (2 links: 6G+2.4G)');
assert.equal(mlEn(8, {links:bt10Links3}), '0x08 (1 link: L3)');
assert.equal(mlEn(3, {links:[{id:0, band:'5 GHz'}, {id:1, band:'6G'}]}), '0x03 (2 links: 5G+6G)');
for (const badMask of [null, undefined, NaN, -1, 1.5, '', '0x', '0xgg', '<img>', {}, true])
    assert.equal(mlEn(badMask, {links:bt10Links2}), '—', 'invalid mask must fallback safely: ' + String(badMask));

const maskRowVal = key => {
    const r = findAll(modal(), el => el['data-bt10-mask-row'] === key)[0];
    assert(r, 'missing mask row: ' + key);
    return findAll(r, el => el['data-bt10-kv-val'] === '1')[0].textContent;
};
// Real-device 2-link MLO (with new *_count fields).
const twoLinkNode = {...snapshot, expected:7, expected_count:3, reported_assoc:3, reported_assoc_count:2,
    effective_assoc:3, effective_assoc_count:2, effective_active:3, effective_active_count:2,
    maps:'full', scb:'scb_zero', reason:'ready', links:bt10Links2};
refresh7(twoLinkNode, [observer8]);
assert(modal().textContent.includes('Wireless backhaul links'));
assert.equal(maskRowVal('expected'), '0x07 (3 links: 6G+5G+2.4G)');
assert.equal(maskRowVal('reported_assoc'), '0x03 (2 links: 6G+5G)');
assert.equal(maskRowVal('effective_assoc'), '0x03 (2 links: 6G+5G)');
assert.equal(maskRowVal('effective_active'), '0x03 (2 links: 6G+5G)');
assert.doesNotMatch(modal().textContent, /NaN|undefined/);

// 3-link MLO (0x07).
const threeLinkNode = {...twoLinkNode, reported_assoc:7, reported_assoc_count:3,
    effective_assoc:7, effective_assoc_count:3, effective_active:7, effective_active_count:3, links:bt10Links3};
refresh7(threeLinkNode, [observer8]);
assert(modal().textContent.includes('Wireless backhaul links'));
assert(modal().textContent.includes('Three links'));
for (const k of ['expected', 'reported_assoc', 'effective_assoc', 'effective_active'])
    assert.equal(maskRowVal(k), '0x07 (3 links: 6G+5G+2.4G)');

// 0x00 boundary.
refresh7({...twoLinkNode, reported_assoc:0, reported_assoc_count:0, effective_assoc:0, effective_assoc_count:0,
    effective_active:0, effective_active_count:0, maps:'unknown'}, [observer8]);
assert.equal(maskRowVal('expected'), '0x07 (3 links: 6G+5G+2.4G)');
assert.equal(maskRowVal('reported_assoc'), '0x00 (0 links)');
assert.equal(maskRowVal('effective_assoc'), '0x00 (0 links)');
assert.equal(maskRowVal('effective_active'), '0x00 (0 links)');

// Legacy JSON missing effective_active and *_count fields.
refresh7({...snapshot, expected:7, reported_assoc:3, effective_assoc:3, maps:'unknown', links:bt10Links2}, [observer8]);
assert.equal(maskRowVal('expected'), '0x07 (3 links: 6G+5G+2.4G)');
assert.equal(maskRowVal('reported_assoc'), '0x03 (2 links: 6G+5G)');
assert.equal(maskRowVal('effective_assoc'), '0x03 (2 links: 6G+5G)');
assert.equal(maskRowVal('effective_active'), '—');
assert.doesNotMatch(modal().textContent, /NaN|undefined/);

// Replay the MLO diagnostic card. Its Tx/Rx are from the node's perspective.
const legacy = part('function network_set_backhaul_info(', 'function network_set_fronthaul_info(');
assert.match(legacy,/bt10Backhaul\.station\(_obj, _node_info, backhaul_parm\)/);
assert.match(legacy,/\(_node_info.mlo_status \|\| \{\}\).msta/);
const fields = {};
const obj = {find(id){return {show(){},text(v){fields[id]=v;},next(){return thisObj(id);}};}};
function thisObj(id){return {text(v){fields[id + '_unit']=v;}};}
ctx.diagnosticApi = {transform_unit:n => ({rate:n,unit:'Kbps'})};
function station(addr){
    ctx.bt10Backhaul.station(obj,info,{mac:ap,sta_mac:addr});
    return requests.shift();
}
const old = station(msta);
assert.equal(old.url,'/get_diag_sta_traffic.cgi');
assert.equal(old.data.node_mac,ap);
assert.equal(old.data.sta_mac,msta);
const current = station(msta);
assert(old.aborted);
const values = {error_status:'200',phy:{tx:'6485.3',rx:'3629.6'},
    data:{tx:'4.07',rx:'1.84',avg_tx:0,avg_rx:'<img>'}};
current.success(values);
assert.equal(fields['#backhaul_mac_title'],'Upstream MAC');
assert.equal(fields['#phy_rate_tx'],3629.6);
assert.equal(fields['#phy_rate_rx'],6485.3);
assert.equal(fields['#data_rate_cur_rx'],4.07);
assert.equal(fields['#data_rate_cur_tx'],1.84);
assert.equal(fields['#data_rate_avg_tx'],'—');
assert.equal(fields['#data_rate_avg_rx'],0);
station(msta).success({...values,rows:2,data:{tx:0.0002,rx:2.625,avg_tx:0.01,avg_rx:0.01}});
assert.equal(fields['#data_rate_cur_rx'],'<0.001');
assert.equal(fields['#data_rate_cur_tx'],2.625);
assert.equal(fields['#data_rate_avg_tx'],'—');
assert.equal(fields['#data_rate_avg_rx'],'—');
station(msta).success({...values,rows:1});
assert.equal(fields['#data_rate_cur_rx'],'—');
old.success({...values,phy:{tx:1,rx:2}});
assert.equal(fields['#phy_rate_tx'],3629.6);
station(msta).success({...values,phy:{tx:'0',rx:'<img>'}});
assert.equal(fields['#phy_rate_rx'],'—');
assert.equal(fields['#phy_rate_tx'],'—');
assert.equal(station('00:00:00:00:00:00'),undefined);
assert.equal(fields['#data_rate_cur_tx'],'—');

// Same-node offline transition updates sidebar and open modal in-place, removing diag links and collapsing sidebar grid to 1 col.
info.online=0;
node(first); take().success(expanded);
assert.match(host.textContent,/Node offline/);
assert.equal(host.links().length,0);
assert.equal(host.buttons()[0].parent.style.gridTemplateColumns, 'minmax(0,1fr)');
assert(modal(), 'open modal stays mounted and updates to offline banner');
assert.match(modal().textContent,/Node offline/);
assert.equal(modal().links().length,0);
assert.doesNotMatch(host.textContent,/6485.3|dBm/);
assert.doesNotMatch(modal().textContent,/6485.3|dBm/);
assert.equal(station(msta),undefined);

info.online=1;
ctx.ui_lang = 'CN'; load();
assert.equal(modal(), null, 'reload cleanly closes old modal');
node(first); take().success(expanded);
assert.match(host.textContent,/无线回程监控/);
assert.match(host.textContent,/查看回程详情/);
assert.equal(host.links()[0].textContent,'无线诊断导出');
openDetails();
assert.match(modal().textContent,/无线回程详情/);
assert.match(modal().textContent,/无线回程链路详情/);
assert.doesNotMatch(modal().textContent,/三频无线链路详情/);
assert.match(modal().textContent,/底层驱动核验与说明/);
assert.match(modal().textContent,/未取得 SCB 统计/);
assert.match(modal().textContent,/页面不累加多链/);
assert.match(modal().textContent,/TID 下行/);
assert.match(modal().textContent,/全局启用调度/);

// Stage 2A: CN maskLabel unit + 2-link / 3-link / 0x00 / legacy JSON modal checks.
const mlCn = ctx.bt10Backhaul.maskLabel;
assert.equal(mlCn(0, {links:bt10Links2}), '0x00 (0链)');
assert.equal(mlCn('0x00', null), '0x00 (0链)');
assert.equal(mlCn(1, {links:bt10Links2}), '0x01 (1链: 6G)');
assert.equal(mlCn(3, {links:bt10Links2}), '0x03 (2链: 6G+5G)');
assert.equal(mlCn('0x03', {links:bt10Links2}, 2), '0x03 (2链: 6G+5G)');
assert.equal(mlCn(7, {links:bt10Links2}), '0x07 (3链: 6G+5G+2.4G)');
assert.equal(mlCn(7, {links:bt10Links3}, 3), '0x07 (3链: 6G+5G+2.4G)');
assert.equal(mlCn(8, {links:bt10Links3}), '0x08 (1链: L3)');
assert.equal(mlCn(undefined, {links:bt10Links2}), '—');

refresh7(twoLinkNode, [observer8]);
assert(modal().textContent.includes('无线回程链路详情'));
assert.doesNotMatch(modal().textContent, /三频无线链路详情|NaN|undefined/);
assert.equal(maskRowVal('expected'), '0x07 (3链: 6G+5G+2.4G)');
assert.equal(maskRowVal('reported_assoc'), '0x03 (2链: 6G+5G)');
assert.equal(maskRowVal('effective_assoc'), '0x03 (2链: 6G+5G)');
assert.equal(maskRowVal('effective_active'), '0x03 (2链: 6G+5G)');

refresh7(threeLinkNode, [observer8]);
assert(modal().textContent.includes('无线回程链路详情'));
for (const k of ['expected', 'reported_assoc', 'effective_assoc', 'effective_active'])
    assert.equal(maskRowVal(k), '0x07 (3链: 6G+5G+2.4G)');

refresh7({...twoLinkNode, reported_assoc:0, reported_assoc_count:0, effective_assoc:0, effective_assoc_count:0,
    effective_active:0, effective_active_count:0, maps:'unknown'}, [observer8]);
assert.equal(maskRowVal('reported_assoc'), '0x00 (0链)');
assert.equal(maskRowVal('effective_assoc'), '0x00 (0链)');
assert.equal(maskRowVal('effective_active'), '0x00 (0链)');

refresh7({...snapshot, expected:7, reported_assoc:3, effective_assoc:3, maps:'unknown', links:bt10Links2}, [observer8]);
assert.equal(maskRowVal('expected'), '0x07 (3链: 6G+5G+2.4G)');
assert.equal(maskRowVal('reported_assoc'), '0x03 (2链: 6G+5G)');
assert.equal(maskRowVal('effective_assoc'), '0x03 (2链: 6G+5G)');
assert.equal(maskRowVal('effective_active'), '—');
assert.doesNotMatch(modal().textContent, /NaN|undefined/);

assertPsMaxGap('CN');
assertR1FeAccessCases('CN');

assert.equal(mlo({rssi5g:'-81'}).quality_text,'弱');
host.root = false; tick();
assert(!timers.size && !host.children.length && !modal());
host.root = true; node(first);
const pending = take();
ctx.based_modelid = 'OTHER'; load();
assert(pending.aborted && !host.children.length && !timers.size && !modal());
node(first);
assert(!ctx.bt10Backhaul && !requests.length);
console.log('PASS BT10 backhaul UI (summary + modal), MLO quality, per-link telemetry, diagnostic direction, isolation, freshness, probe, global switch and teardown:',root);
