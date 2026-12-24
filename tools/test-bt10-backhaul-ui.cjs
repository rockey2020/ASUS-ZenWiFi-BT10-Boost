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
    }
    get isConnected() { return this.root || !!this.parent?.isConnected; }
    get textContent() { return this.label + this.children.map(c => c.textContent).join(' '); }
    set textContent(value) { this.label = value; this.children = []; }
    appendChild(el) { this.children.push(el); el.parent = this; }
    insertBefore(el) { this.appendChild(el); }
    querySelector() { return null; }
    setAttribute(name, val) { this[name] = val; }
    remove() { this.parent.children = this.parent.children.filter(c => c !== this); this.parent = null; }
    buttons() { return this.children.flatMap(c => c.tag === 'button' ? [c] : c.buttons()); }
}

const cap = '00:01:02:03:04:05', first = '02:11:22:33:44:AA', second = '02:11:22:33:44:BB';
const host = new Element('host');
host.root = true;
const requests = [], writes = [], timers = new Map();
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
let [run,toggle] = host.buttons();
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
ctx.ui_lang = 'CN'; load();
node(first); take().success(data);
assert.match(host.textContent,/无线回程监控/);
assert.match(host.textContent,/全局启用调度/);
assert.equal(mlo({rssi5g:'-81'}).quality_text,'弱');
host.root = false; tick();
assert(!timers.size && !host.children.length);
host.root = true; node(first);
const pending = take();
ctx.based_modelid = 'OTHER'; load();
assert(pending.aborted && !host.children.length && !timers.size);
node(first);
assert(!ctx.bt10Backhaul && !requests.length);
console.log('PASS BT10 backhaul UI, MLO quality, isolation, freshness, probe, global switch and teardown:',root);
