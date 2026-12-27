// Offline diagnostic workflow. Fake both clocks so all timeout paths run instantly.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = process.argv[2] || path.resolve(__dirname, '../asuswrt/release/src/router/www');
const code = fs.readFileSync(path.join(root, 'js/bt10-wireless-diag.js'), 'utf8');
const html = fs.readFileSync(path.join(root, 'Main_WirelessDiag_Content.asp'), 'utf8');
assert.doesNotMatch(code, /innerHTML|\.html\(|\.insertAdjacentHTML|document\.write/);
assert.match(html, /id="wd-fresh" checked/);
const nodes = '/appGet.cgi?hook=get_cfg_clientlist()', snap = '/bt10_backhaul.cgi';
const probe = '/bt10_probe.cgi', start = '/bt10_diag.cgi', status = '/bt10_diag_status.cgi';
const cap = '02:11:22:33:44:00', first = '02:11:22:33:44:AA', second = '02:11:22:33:44:BB';
const row = (mac, online = '1') => ({mac, online});
const peers = [row(cap), row(second, 0), row(first.toLowerCase()), row('01:11:22:33:44:44')];
const both = [row(cap), row(first), row(second)];
const job = '0123456789abcdef'.repeat(2);
const done = {ok:true, job, node:first, state:'done', rounds:3, peer_state:'done', report:'<em>MAC AID</em>'};
function lab({hash = '', rows = both, model = 'BT10', re = '0', mode = 'RT'} = {}) {
    const dom = {}, events = {}, requests = [], timers = new Map(), downloads = [], files = new Set();
    let now = 0, nonce = 0;
    class Element {
        constructor() { this.children = []; this.dataset = {}; this.download = ''; this.value = ''; }
        set textContent(v) { this.label = v; this.children = []; this.value = ''; }
        get textContent() { return this.label; }
        appendChild(c) { this.children.push(c); }
        insertBefore(c) { this.children.unshift(c); }
        removeAttribute(k) { delete this[k]; }
        click() { if (this.onclick() && this.href) downloads.push(this.href); }
    }
    const ctx = {
        ui_lang:'EN', based_modelid:model, re_mode:re, isSwMode:m => m === mode,
        addEventListener:(kind, action) => { events[kind] = action; }, show_menu(){},
        location:{hash}, history:{replaceState(){}}, URLSearchParams,
        document:{documentElement:{}, getElementById:id => {
            assert(html.includes('id="' + id + '"'), id);
            return dom[id.slice(3)] ||= new Element();
        }, createElement:() => new Element()},
        Date:{now:() => now}, setTimeout(fn, ms) { timers.set(++nonce, {fn, at:now+ms}); return nonce; },
        clearTimeout:id => timers.delete(id), Blob,
        URL:{createObjectURL(f) { files.add(f); return f; }, revokeObjectURL:f => assert(files.delete(f))},
        $:{ajax(req) {
            assert.equal(req.type, [nodes,snap].includes(req.url) ? 'GET' : 'POST');
            assert.equal(req.dataType, 'json');
            assert.equal(req.timeout, 5000);
            requests.push(req);
            return {abort() { req.aborted = true; req.error(null,'abort'); }};
        }}
    };
    ctx.window = ctx;
    vm.runInNewContext(code,ctx);
    events.load();
    function take(url, selected = first) {
        const req = requests.shift();
        assert.equal(req?.url,url);
        if (req.type === 'POST') assert.deepEqual({...req.data}, url === status ? {node:selected,job} : {node:selected});
        return req;
    }
    function advance(ms) {
        const end = now+ms;
        for (;;) {
            const [id,t] = [...timers].sort((a,b) => a[1].at-b[1].at)[0] || [];
            if (!t || t.at > end) break;
            now = t.at;
            timers.delete(id);
            t.fn();
        }
        now = end;
    }
    function select(mac) { dom.node.value = mac; dom.node.onchange(); }
    function run(fresh = false) {
        assert(!dom.start.disabled);
        dom.fresh.checked = fresh;
        dom.start.click();
        assert(dom.start.disabled && dom.fresh.disabled && dom.refresh.disabled);
        dom.start.click();
        assert.equal(requests.length,1);
    }
    function launched(selected = first) {
        take(start,selected).success({ok:true,job});
        advance(1000);
        return take(status,selected);
    }
    function quick() { run(); return launched(); }
    function close() {
        events.pagehide?.();
        assert.equal(files.size + timers.size + requests.length,0);
    }
    if (rows) take(nodes).success({get_cfg_clientlist:rows});
    return {dom, take, select, run, launched, quick, close, downloads, files, advance, timers, requests, ctx};
}
for (const opts of [{model:'OTHER'},{re:'1'},{mode:'RP'}]) {
    const t = lab({...opts,rows:null});
    assert.match(t.dom.status.textContent,/main BT10/);
    t.close();
}
{
    const t = lab({rows:peers,mode:'ap'});
    assert.equal(t.dom.node.value,first);
    assert.equal(t.dom.node.children.length,1);
    t.dom.refresh.click();
    t.take(nodes).success({get_cfg_clientlist:[row(cap),row(first),row(first,0),row(second,0)]});
    assert(t.dom.start.disabled && !t.dom.refresh.disabled);
    t.dom.refresh.click();
    t.take(nodes).error();
    assert.match(t.dom.status.textContent,/Could not load/);
    t.dom.refresh.click();
    t.take(nodes).success({get_cfg_clientlist:[row(cap),{...row(first),ip:'192.0.2.5'},{...row(second),ip:'192.0.2.5'}]});
    assert(t.dom.start.disabled);
    t.close();
}
for (const hash of ['#node=bad', '#node='+cap, '#node='+second]) {
    const t = lab({hash,rows:peers});
    assert.equal(t.dom.node.value,'');
    assert(t.dom.start.disabled);
    t.select(first);
    t.quick().success(done);
    assert.equal(t.downloads.length,1);
    t.close();
}
{
    const t = lab({hash:'#node='+encodeURIComponent(second.toLowerCase())});
    assert.equal(t.dom.node.value,second);
    t.run();
    const old = t.launched(second);
    t.select(first);
    assert(old.aborted);
    old.success({...done,node:second});
    assert(!t.downloads.length && !t.timers.size);
    t.quick().success(done);
    t.dom.again.click();
    assert.equal(t.downloads.length,2);
    assert.equal(t.downloads[0],t.downloads[1]);
    assert.equal(t.downloads[0].size,Buffer.byteLength(done.report));
    assert(!t.dom.status.textContent.includes('MAC'));
    t.select(second);
    assert(t.dom.again.hidden && !t.files.size);
    t.close();
}
for (const change of [{node:second},{job:'0'.repeat(32)},{rounds:4},{rounds:'3'},{state:'error'},
    {ok:false,error:'expired'}, {report:' '}, {report:null}, {report:'A'.repeat(256*1024+1)}, {report:'中'.repeat(90000)}]) {
    const t = lab();
    t.quick().success({...done,...change});
    assert(!t.downloads.length && !t.dom.start.disabled);
    t.close();
}
for (const [state,peer_state,label] of [
    ['done','done',/Main router and node/], ['partial','done',/Main router data is partial/],
    ['partial','partial',/Partial node data/], ['partial','unavailable',/No node data/],
    ['done',undefined,/No node data/]]) {
    const t = lab();
    t.quick().success({...done,state,peer_state,report:'x'.repeat(256*1024)});
    assert.equal(t.downloads.length,1);
    assert.match(t.dom.status.textContent,label);
    assert.equal(t.dom.again.download.endsWith('-partial.txt'), state !== 'done' || peer_state !== 'done');
    t.close();
}
for (const reply of [{ok:true,job:'BAD'},{ok:false,error:'busy'},{ok:false,error:'unavailable'},null]) {
    const t = lab();
    t.run();
    const r = t.take(start);
    if (reply) r.success(reply); else r.error(null,'timeout');
    t.advance(45000);
    assert(!t.dom.start.disabled && !t.downloads.length);
    t.close();
}
{
    const t = lab(), retry = {ok:false,error:'unavailable'};
    t.quick().success(retry);
    t.advance(1000);
    t.take(status).error();
    t.advance(1000);
    t.take(status).success({...done,state:'running',rounds:2});
    assert.equal(t.dom.progress.value,2);
    for (let n=0;n<3;n++) { t.advance(1000); t.take(status).success(retry); }
    assert.match(t.dom.status.textContent,/unavailable/);
    t.close();
}
{
    const t = lab(), pending = t.quick();
    t.advance(39000);
    assert(pending.aborted && !t.dom.start.disabled);
    pending.success(done);
    assert(!t.downloads.length);
    assert.match(t.dom.status.textContent,/timed out/);
    t.close();
}
const running = {running:1,mac:first,start_uptime:999,uptime:1000};
const history = {sent:120,received:119,history:[null,...Array(119).fill(3)]};
const end = {...running, ...history, running:0, uptime:1119, access:{reason:'done',...history}};
const skippedAccess = {
    reason:'done', sent:120, tx_sent:118, skipped:2, received:117,
    err_late:1, err_send:1, err_recv:0, err_poll:0, err_ioctl:1, err_arp:1, roam_count:1,
    history:[null,null,null,...Array(117).fill(2.5)],
    ps_history:[null,null,null,...Array(117).fill(0)]
};
const endSkipped = {
    ...end,
    softdrops_cpu:[0,0,0,0],
    bands:[
        {unit:0,band:'6',sta:1,ps:0,tx_ok:100,tx_ret:2,tx_exh:0,txop_pct:90.5,obss_pct:1.2,glitch:0,bgnoise:-91},
        {unit:1,band:'5',sta:2,ps:1,tx_ok:50,tx_ret:1,tx_exh:0,txop_pct:82.0,obss_pct:4.5,glitch:3,bgnoise:-88},
        {unit:2,band:'2.4',sta:1,ps:0,tx_ok:20,tx_ret:0,tx_exh:0,txop_pct:70.0,obss_pct:8.0,glitch:5,bgnoise:-85}
    ],
    access:skippedAccess
};
const skippedSeqAccess = {
    reason:'done', sent:120, tx_sent:117, skipped:3, skipped_seq:[15,20,21], received:117,
    ps_max_us:650000, max_late_us:1200000, roam_count:2,
    history:Array.from({length:120}, (_,i) => [15,20,21].includes(i) ? null : 2.5),
    ps_history:Array.from({length:120}, (_,i) => [15,20,21].includes(i) ? null : (i % 2))
};
const allSkippedErrorAccess = {
    reason:'error', sent:120, tx_sent:0, skipped:120,
    skipped_seq:Array.from({length:120}, (_,i) => i), received:0,
    history:Array(120).fill(null), ps_history:Array(120).fill(null)
};
function withProbe() {
    const t = lab();
    t.run(true);
    t.take(snap).success({uptime:1000,probe:{...end,start_uptime:800,uptime:920}});
    t.take(probe).success({ok:true});
    return t;
}
for (const [change, pattern] of [[{}, /New access and backhaul/], [endSkipped, /New access and backhaul/],
    [{access:skippedSeqAccess}, /New access and backhaul/],
    [{access:allSkippedErrorAccess}, /Access data incomplete/],
    [{access:null},/Access data incomplete/],
    [{received:120},/unconfirmed/],[{start_uptime:1000},/unconfirmed/],[{mac:second},/unconfirmed/],
    [{error:1},/unconfirmed/],[{uptime:1110},/unconfirmed/]]) {
    const t = withProbe();
    t.take(snap).success({uptime:1000,probe:running});
    t.advance(4000);
    t.take(snap).success({uptime:1119,probe:{...end,...change}});
    assert.match(t.dom.probe.textContent,pattern);
    t.launched().success(done);
    assert.equal(t.downloads.length,1);
    t.close();
}
{
    const t = lab();
    t.run(true);
    t.take(snap).success({uptime:1000,probe:{...running,mac:second}});
    assert.match(t.dom.probe.textContent,/Another test/);
    t.launched().success(done);
    t.close();
}
{
    const t = withProbe();
    t.take(snap).success({uptime:1000,probe:{...end,uptime:1000,start_uptime:880}});
    t.advance(4000);
    const old = t.take(snap);
    t.advance(11000);
    assert(old.aborted);
    old.success({uptime:1000,probe:running});
    assert.match(t.dom.probe.textContent,/timed out/);
    t.launched().success(done);
    t.close();
}
{
    const t = withProbe();
    t.take(snap).success({uptime:1000,probe:running});
    t.advance(4000);
    const late = t.take(snap);
    t.advance(131000);
    late.success({uptime:1119,probe:end});
    assert.match(t.dom.probe.textContent,/timed out/);
    t.launched().success(done);
    assert.equal(t.downloads.length,1);
    t.close();
}
{
    const t = withProbe();
    const pending = t.take(snap);
    t.select(second);
    pending.success({uptime:1000,probe:running});
    assert(pending.aborted && !t.downloads.length);
    t.close();
}
console.log('PASS BT10 diagnostic tab eligibility, identity, probe matching, deadlines, status retries, peer states, 256 KiB, teardown:',root);
