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
assert.doesNotMatch(panel, /innerHTML|\.html\(|\.insertAdjacentHTML|document\.write/);

class Element {
    constructor(tag) {
        this.tag = tag;
        this.style = {};
        this.children = [];
        this.label = '';
        if(tag === 'a') this.download = '';
    }
    get isConnected() { return this.root || !!this.parent?.isConnected; }
    get textContent() { return this.label + this.children.map(c => c.textContent).join(' '); }
    set textContent(value) { this.label = value; this.children = []; }
    appendChild(el) { this.children.push(el); el.parent = this; }
    insertBefore(el) { this.appendChild(el); }
    querySelector() { return null; }
    setAttribute(name, val) { this[name] = val; }
    removeAttribute(name) { delete this[name]; }
    click() {
        if(this.disabled || !this.isConnected || this.onclick?.() === false) return;
        if(this.tag === 'a') {
            assert(files.has(this.href));
            downloads.push({name:this.download, file:files.get(this.href)});
        }
    }
    remove() { this.parent.children = this.parent.children.filter(c => c !== this); this.parent = null; }
    buttons() { return this.children.flatMap(c => c.tag === 'button' ? [c] : c.buttons()); }
}

const cap = '00:01:02:03:04:05', first = '02:11:22:33:44:AA', second = '02:11:22:33:44:BB';
const host = new Element('host');
host.root = true;
const requests = [], writes = [], timers = new Map();
const files = new Map(), downloads = [];
let clock = 1000, next = 0;
const group = {removeClass(){return this;}, addClass(){}, find(){return this;}, parent(){return this;}, hide(){}, show(){}};
const ctx = vm.createContext({
    based_modelid:'BT10', ui_lang:'EN', cap_mac:cap, current_click_mac:cap, current_click_tab:'client',
    aimesh_data:{cfg_clientlist:[cap,first,second].map(mac => ({mac,online:1}))},
    document:{getElementById:() => null, createElement:tag => new Element(tag), querySelector:key => {
        assert.equal(key, '#network_block .backhaul_info');
        return host;
    }},
    display_network_block(){}, display_client_block(){},
    handle_re_path:v => v, Date:{now:() => clock},
    Blob:class {
        constructor(parts,options){
            this.text = parts.join('');
            this.type = options.type;
            this.size = Buffer.byteLength(this.text);
        }
    },
    URL:{
        createObjectURL(file) { const url = 'blob:mock-' + ++next; files.set(url,file); return url; },
        revokeObjectURL(url) { assert(files.delete(url)); }
    },
    setTimeout:(fn,delay) => { timers.set(++next,{fn,delay}); return next; },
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
function take(method='GET') {
    const req = requests.shift();
    assert.equal(req.type,method);
    assert.equal(req.url, method === 'GET' ? '/bt10_backhaul.cgi' : '/bt10_probe.cgi');
    assert(req.timeout > 0 && req.dataType === 'json');
    return req;
}
function tick(delay=4000) {
    const pending = [...timers].filter(([,timer]) => timer.delay === delay);
    assert.equal(pending.length,1,'timer for ' + delay);
    const [id,{fn}] = pending[0];
    timers.delete(id);
    clock += delay;
    fn();
}
function mlo(data, online=1) {
    return ctx.get_connect_quality({product_id:'BT10',re_path:'512',online,mlo_status:data});
}
load();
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
for (const value of ['-65 dBm','-81 dBm','39% / 5%','0xff / 0xf0','Auto','48/160','10.0%','8 ms','31%','Absent','Read-only'])
    assert(host.textContent.includes(value),value);
assert.doesNotMatch(host.textContent, /-33 dBm|-1%|NaN/);
assert.equal(writes.length,0);
let [run,collect,toggle] = host.buttons();
assert.match(collect.textContent,/Collect and export diagnostics/);
assert.match(host.textContent,/raw MAC addresses and AIDs/);
run.onclick(); run.onclick();
const req = take('POST');
assert.equal(req.data.node,first);
assert.equal(requests.length,0);
req.success({ok:true});
take().success({...data,probe:{...data.probe,running:1}});
assert(run.disabled);
assert.match(host.textContent,/Replies so far/);
assert.doesNotMatch(host.textContent,/10\.0%|sent · loss/);
toggle.onclick(); toggle.onclick();
assert.equal(writes.length,1);
assert.deepEqual(writes[0].data,{action_mode:'apply',smarthaul_enable:'1'});
writes[0].callback();
take().success({...data,configured:true});
assert.match(host.textContent,/Setting confirmed/);
toggle.onclick();
assert.equal(writes[1].data.smarthaul_enable,'0');
clock += 11000; tick();
take().success({...data,configured:1,uptime:1020,probe:{...data.probe,running:1}});
assert.match(host.textContent,/unconfirmed/);
assert.match(host.textContent,/Stale/);
assert.match(host.textContent,/Test data stale/);
assert.doesNotMatch(host.textContent,/dBm|8 ms/);
tick(); take().success({...data, uptime:2000});
assert.doesNotMatch(host.textContent,/8 ms/);
tick(); take().success({...data,probe:{...data.probe,error:1}});
assert.match(host.textContent,/Incomplete test/);
assert.doesNotMatch(host.textContent,/8 ms/);
run.onclick();
take('POST').success({ok:true});
take().success(data);
assert.doesNotMatch(host.textContent,/8 ms/);
clock += 13000; tick(); take().success(data);
assert.match(host.textContent,/Test unconfirmed/);
assert(!run.disabled);
ctx.document.hidden = true;
tick(); assert.equal(requests.length,0);
ctx.document.hidden = false;
tick(); take().error();
assert.match(host.textContent,/retrying/);
assert(run.disabled && toggle.disabled);
tick();
const slow = take();
node(second);
assert(slow.aborted);
take().success(data);
slow.success(data);
assert.doesNotMatch(host.textContent,/-65 dBm|8 ms/);
assert.match(host.textContent,/-33 dBm/);
host.buttons()[0].onclick();
take('POST').error();
take().success({uptime:2,smart:null,probe:null,channels:['<img>']});
assert.match(host.textContent,/Test unconfirmed/);
assert.doesNotMatch(host.textContent,/dBm|8 ms/);
ctx.control_category_block('client');
assert(!timers.size && !host.children.length);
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
for(const value of ['No SCB stats', 'TID map mismatch', '2 / 5',second,'0x03 / 0x01','1.234 ms',
    '37 / 320 MHz', 'On / Off','6485.3 / 3629.6','12064.2 / 0','10 / 3 / 0.8 μs','9 / 2 / 1.6 μs',
    '0xff / 0x0f / 0xf0','91 / 3',ap,msta,'3000 ms','4524075000 / 0','75000 / 0',
    '74992 / 8 / 123','0x00 / — / —','— / 1','one station record','does not sum links'])
    assert(host.textContent.includes(value),value);
assert.doesNotMatch(host.textContent, /<img>|<script>|constructor|NaN|undefined|100 \/ 1|00:00:00:00:00:00/);
const details = el => el.tag === 'details' ? [el] : el.children.flatMap(details);
let extra = details(host)[0];
extra.open = true; extra.ontoggle();
tick(); take().success(expanded);
assert(details(host)[0].open && !details(host)[1].open);
tick(); take().success({...expanded,smart:{...expanded.smart,nodes:[snapshot,snapshot]}});
assert.doesNotMatch(host.textContent,/6485.3/);
assert.match(host.textContent,/No reliable/);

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
for(const value of ['Two links','Verified per link','0.00032 / 0','0x03 / 0x03 / 0x03',
    '2.5%','1–2, 55','1 / 2 / 1','CPU3 51','-47 dBm','2.934 ms','On / 5 / 12',
    'Group peer probe','wds0.1','2.345 ms / 6.543 ms / 8','199000 / 200000','99%',
    '5432 / 7','5678 μs','84 Mbps']) assert(host.textContent.includes(value),value);
assert.doesNotMatch(host.textContent,/other|NaN|undefined/);
refresh7({...smart7,maps:'partial',effective_active:1},
    [{...port,q_bytes:250001,coverage_pct:125}],{...probe7,access:{...access7,reason:'changed'}});
assert.match(host.textContent,/Single link/);
assert.match(host.textContent,/outside 80–125%/);
assert.doesNotMatch(host.textContent,/Two links|Missing on both|2.934 ms/);
refresh7({...smart7,maps:'unknown',reason:'msi_conflict'},[{...port,q_bytes:undefined}],
    {...probe7,access:{...access7,received:119}});
assert.match(host.textContent,/Unproven/);
assert.doesNotMatch(host.textContent,/Missing on both|5432|99%/);
refresh7(smart7,[{...port,group:'d0211223344aa-0211223344cc-3'}]);
assert.doesNotMatch(host.textContent,/wds0.1|6.543 ms/);
refresh7(smart7,[{mac:'0211223344aa',reason:'fdb',rtt_us:2654,rtt_n:1,rtt_p95_us:9753}],
    {...probe7,access:{...access7,received:0,history:Array(120).fill(null)}});
assert.match(host.textContent,/Node only/);
assert.match(host.textContent,/2.654 ms/);
assert.match(host.textContent,/ignore ICMP/);
assert.doesNotMatch(host.textContent,/Missing on both|9.753 ms/);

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
    'P99 / peak','116.912 ms','71, 81'])assert(host.textContent.includes(value),value);
assert.doesNotMatch(host.textContent,/Verified queue coverage|Three links|NaN|undefined/);
const filled8={...smart7,links:[{...primary8,sample_frames:38,sample_ready:1,sample_ms:6100},
    {...full,id:1,unit:1,verified:1,msi:'sta',tid_src:'peer',tx_bytes:375}]};
// A local third radio does not invalidate a verified two-link peer.
const peerPair={...filled8,expected:7,reported_assoc:3,maps:'full',links:[
    filled8.links[0],{...filled8.links[1],lookup:'auth'}]};
refresh7(peerPair,[observer8]);
assert.match(host.textContent,/Two links/);
assert.match(host.textContent,/0x07 \/ 0x03 \/ 0x03/);
assert.match(host.textContent,/Authenticated list/);
assert.doesNotMatch(host.textContent,/Three links|Verified queue coverage/);
const missingPair = {...peerPair,reason:'msi_missing',maps:'unknown',effective_assoc:undefined,
    effective_active:undefined,scb:'scb_zero',links:[primary8,{id:1,unit:1,verified:0,msi:'missing',lookup:'no_match'}]};
refresh7(missingPair,[observer8]);
for(const v of ['Primary MSI association','0x03','1 / 2','No matching station','Unproven'])
    assert(host.textContent.includes(v), v);
assert.doesNotMatch(host.textContent,/Two links|Three links|Verified queue coverage/);
for(const invalid of [{effective_active:5},{effective_assoc:2},{effective_assoc:4},
    {reported_assoc:7},{reported_assoc:8},{reported_assoc:undefined},
    {links:[peerPair.links[0],peerPair.links[0]]},{links:[primary8]},
    {links:peerPair.links.map(l=>({...l,verified:0})),scb:'ok',active:3}]) {
    refresh7({...peerPair,...invalid},[observer8]);
    assert.doesNotMatch(host.textContent,/Two links|Three links/);
}
refresh7({...smart7,expected:7,reported_assoc:7,effective_assoc:7,effective_active:3,
    maps:'partial',scb:'ok',active:3,reason:'partial_active',links:[...smart7.links,
    {...full,id:2,unit:2,verified:1}]},[observer8]);
assert.match(host.textContent,/Partial activity, steering paused/);
assert.match(host.textContent,/Two links/);
assert.doesNotMatch(host.textContent,/Link map mismatch|Three links/);
const active8={...port,qos:1,coexist:2,cov30:97,cov_n:4,filled:2,share_pct:83};
refresh7(filled8,[active8],p8);
for(const value of ['Verified queue coverage','Regulating','97% / 4','83%','STA only','Peer map','38 / 6100 ms','Two links'])
    assert(host.textContent.includes(value),value);
for (const invalid of [{q_bytes:0},{tx_bytes:0},{q_bytes:250001},{direct:1},{dt_ms:0},{state:'observing'}]) {
    refresh7(filled8,[{...active8,...invalid}],p8);
    assert.doesNotMatch(host.textContent,/Verified queue coverage/);
    assert.match(host.textContent,/Coverage unverified/);
}
refresh7(filled8,[{...active8,coexist:2,rate_kbit:0,cov_n:0,share_pct:101}],
    {...p8,access:{...a8,reason:'changed'}});
assert.doesNotMatch(host.textContent,/58 \/ 59 \/ 2|Verified queue coverage|101%|116.912|97%|wl0\.1/);
refresh7(sparse8,[{...observer8,detail:'<img>'}],
    {...p8,access:{...a8,ps_history:[1],ps_on:{...a8.ps_on,over50:125},ap_wmm:'<script>'}});
assert.doesNotMatch(host.textContent,/58 \/ 59 \/ 2|<script>|<img>|NaN|undefined/);
refresh7(filled8,[{...active8,coexist:4,rate_kbit:0,cov30:56,direct:509}],{...p8,access:{...a8,history:history([]),received:120}});
assert.match(host.textContent,/Coverage failed/);
assert.match(host.textContent,/HTB direct packets Δ 509/);
assert.doesNotMatch(host.textContent,/58 \/ 59 \/ 2|Verified queue coverage/);

// One-click diagnostics, using the same node selection and independent panel timer.
const job = '0123456789abcdef'.repeat(2);
const report = '节点 MAC=' + first + ' AID=216\n<em>text only</em>\n';
const completed = {ok:true,job,node:first,state:'done',rounds:3,report};
const exportButton = () => host.buttons()[1];
const checkbox = el => el.type === 'checkbox' ? el : el.children.map(checkbox).find(Boolean);
assert.equal(checkbox(host).checked,true);
assert.match(host.textContent,/2 min 10 s.*Uncheck for three quick rounds/);
function diagnosticPost(checking=false){
    const req = requests.shift();
    assert.equal(req.type,'POST');
    assert.equal(req.url,checking ? '/bt10_diag_status.cgi' : '/bt10_diag.cgi');
    assert.equal(req.dataType,'json');
    assert.equal(req.timeout,5000);
    assert.deepEqual({...req.data},checking ? {node:first,job} : {node:first});
    assert(!requests.length);
    return req;
}
function collectJob(){
    const button = exportButton();
    assert(!button.disabled);
    checkbox(host).checked = false; // Explicit quick mode, no probe.
    button.click();
    assert(button.disabled);
    button.onclick(); // rapid repeated press, even with the DOM guard bypassed
    return diagnosticPost();
}
function statusJob(){
    tick(1000);
    return diagnosticPost(true);
}
function started(){
    collectJob().success({ok:true,job});
    assert(exportButton().disabled);
    return statusJob();
}
const retryLink = el => el.tag === 'a' ? el : el.children.map(retryLink).find(Boolean);
const checkIdle = () => {
    assert(!requests.length && !files.size && !exportButton().disabled);
    assert.equal(timers.size,1);
    assert.equal(retryLink(host).style.display,'none');
};
for(const [error,expected] of [['busy',/Another collection/],['invalid',/Collection failed/],['unavailable',/Diagnostics unavailable/]]){
    collectJob().success({ok:false,error});
    assert.match(host.textContent,expected);
    checkIdle();
}
collectJob().error(null,'timeout');
assert.match(host.textContent,/timed out/);
checkIdle();
for(const invalid of [null,job.toUpperCase(),job+'0',job.slice(1),[],job.slice(1)+'!']){
    collectJob().success({ok:true,job:invalid});
    checkIdle();
}
for(const invalid of [{node:second},{job:'a'.repeat(32)},{node:undefined},{ok:1},
    {rounds:4},{rounds:-1},{rounds:'3'},{rounds:1.2},{state:'error'},{state:'bad'},
    {report:null},{report:'  '},{report:42},{report:'诊'.repeat(49153)}]){
    started().success({...completed,...invalid});
    checkIdle();
}
started().success({ok:false,error:'expired'});
assert.match(host.textContent,/Job expired/);
checkIdle();
const overdue = started();
tick(40000);
assert(overdue.aborted);
overdue.success(completed);
assert.match(host.textContent,/timed out/);
checkIdle();
const suspended = started();
clock += 41000;
suspended.success(completed);
checkIdle();
started().error();
statusJob().error();
statusJob().error();
checkIdle();
const unavailable = {ok:false,error:'unavailable'};
started().success(unavailable);
assert.match(host.textContent,/Retrying status/);
statusJob().error();
statusJob().success(unavailable);
assert.match(host.textContent,/Diagnostics unavailable/);
checkIdle(); // Network errors and transient lock contention share one retry budget.
started().success(unavailable);
statusJob().success(unavailable);
statusJob().success(unavailable);
checkIdle();
const stale = started();
node(second);
assert(stale.aborted);
take().success(data);
node(first); take().success(expanded);
assert(checkbox(host).checked);
const oldStart = collectJob();
ctx.control_category_block('client');
assert(oldStart.aborted && !timers.size);
node(first); take().success(expanded);
started().success(unavailable);
statusJob().success(unavailable);
statusJob().success({...completed,state:'running',rounds:1});
assert.match(host.textContent,/Collecting 1 \/ 3/);
assert(!downloads.length);
statusJob().error();
statusJob().success(unavailable);
assert.match(host.textContent,/Retrying status/);
tick(); take().success(expanded); // other panel fields keep updating
assert(exportButton().disabled);
const last = statusJob();
oldStart.success({ok:true,job});
stale.success(completed);
assert(!downloads.length);
last.success(completed);
last.success(completed);
assert.equal(downloads.length,1);
assert.equal(downloads[0].file.text,report);
assert.equal(downloads[0].file.type,'text/plain;charset=utf-8');
assert.match(downloads[0].name,/^BT10-diagnostics-\d+\.txt$/);
assert.doesNotMatch(host.textContent,/text only|AID=216/);
assert.match(host.textContent,/Report ready/);
tick(); take().success(expanded);
const link = retryLink(host);
assert.equal(link.style.display,'inline-block');
ctx.current_click_mac = second;
link.click();
assert.equal(downloads.length,1);
ctx.current_click_mac = first;
link.click();
assert.equal(downloads.length,2);
assert.equal(downloads[1].file,downloads[0].file);
assert(!requests.length && files.size===1);
const partial = started();
assert(!files.size);
partial.success({...completed,state:'partial',rounds:2,report:'Partial text'});
assert.equal(downloads[2].file.text,'Partial text');
assert.match(downloads[2].name,/-partial\.txt$/);
assert.match(host.textContent,/Partial report/);
assert.equal(timers.size,1);
assert.equal(writes.length,2);

// Default test first. A global probe is never treated as this export's work
// unless the same fresh start is seen running and then complete for this MAC.
const oldProbe = {...probe7,mac:first,running:0,uptime:999,start_uptime:879};
const newProbe = {...oldProbe,start_uptime:1000,uptime:1120,access:{...access7,reason:'done'}};
const running = {...newProbe,uptime:1002,sent:0,received:2,running:1};
const form = checkbox(host);
assert.equal(form.checked,false);
assert.match(host.textContent,/Include a new 120 s access and backhaul test/);
form.checked = true;
function beginPair(){
    exportButton().click();
    assert(exportButton().disabled && form.disabled && host.buttons()[0].disabled);
    host.buttons()[0].onclick();
    return take();
}
function pairRequest(){
    beginPair().success({...data,probe:oldProbe});
    const probe = take('POST');
    assert.deepEqual({...probe.data},{node:first});
    assert(!requests.length);
    return probe;
}
function firstUpdate(){
    pairRequest().success({ok:true});
    return take();
}
function resumeQuick(expected){
    diagnosticPost().success({ok:true,job});
    statusJob().success(completed);
    assert.match(host.textContent,expected);
    assert(!exportButton().disabled && !form.disabled);
    assert.equal(timers.size,1);
    assert(!requests.length);
}
firstUpdate().success({...data,probe:oldProbe}); // old completed snapshot remains while launching
assert(!requests.length && host.buttons()[0].disabled);
tick(); take().success({...data,uptime:1002,probe:running});
assert.match(host.textContent,/Test running for 2 s/);
ctx.document.hidden = true;
clock += 114000;
tick(); take().success({...data,uptime:1121,probe:newProbe});
ctx.document.hidden = false;
resumeQuick(/New access and backhaul test complete/);
assert(!host.buttons()[0].disabled);
beginPair().success({...data,uptime:1002,probe:{...running,mac:second}});
resumeQuick(/Another test is running/);
assert(host.buttons()[0].disabled);
tick(); take().success({...data,probe:oldProbe});
beginPair().error();
resumeQuick(/New test unconfirmed/);
pairRequest().success({ok:false});
resumeQuick(/New test unconfirmed/);
pairRequest().error(null,'timeout');
resumeQuick(/Test timed out/);
firstUpdate().success({...data,probe:oldProbe});
tick(15000);
resumeQuick(/Test timed out/);
firstUpdate().success({...data,uptime:1002,probe:running});
tick(135000);
resumeQuick(/Test timed out/);
tick(); take().success({...data,probe:oldProbe});
for(const variant of [{error:1},{start_uptime:1001},{mac:second},{sent:110},
    {access:{reason:'unavailable'}}]){
    firstUpdate().success({...data,uptime:1002,probe:running});
    tick(); take().success({...data,uptime:1120,probe:{...newProbe,...variant}});
    resumeQuick(variant.access ? /Access data incomplete/ : /New test unconfirmed/);
}
const abandoned = pairRequest();
node(second);
assert(abandoned.aborted && !files.size);
abandoned.success({ok:true});
take().success(data);
assert(!requests.length && timers.size===1);
node(first); take().success(expanded);
assert(checkbox(host).checked);
const beforeCN = downloads.length;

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
info.online=0;
node(first); take().success(expanded);
assert(!files.size && exportButton().disabled);
exportButton().onclick();
assert(!requests.length);
assert.match(host.textContent,/Node offline/);
assert.doesNotMatch(host.textContent,/6485.3|dBm/);
assert.equal(station(msta),undefined);
info.online=1;
ctx.ui_lang = 'CN'; load();
node(first); take().success(expanded);
assert.match(host.textContent,/无线回程监控/);
assert.match(host.textContent,/未取得 SCB 统计/);
assert.match(host.textContent,/页面不累加多链/);
assert.match(host.textContent,/TID 下行/);
assert.match(host.textContent,/全局启用调度/);
assert.match(host.textContent,/一键采集并导出诊断/);
assert.match(host.textContent,/含原始 MAC 和 AID/);
assert.match(host.textContent,/同时采集新的 120 秒接入与回程短测/);
assert.match(host.textContent,/2 分 10 秒.*取消勾选可快速采集三轮/);
assert(checkbox(host).checked);
started().success(completed);
assert.match(host.textContent,/采集完成/);
assert.equal(downloads.length,beforeCN+1);
assert.equal(mlo({rssi5g:'-81'}).quality_text,'弱');
host.root = false; tick();
assert(!timers.size && !host.children.length && !files.size);
host.root = true; node(first);
const pending = take();
ctx.based_modelid = 'OTHER'; load();
assert(pending.aborted && !host.children.length && !timers.size);
node(first);
assert(!ctx.bt10Backhaul && !requests.length);
console.log('PASS BT10 backhaul UI, MLO quality, per-link telemetry, diagnostic direction, isolation, freshness, probe, export, global switch and teardown:',root);
