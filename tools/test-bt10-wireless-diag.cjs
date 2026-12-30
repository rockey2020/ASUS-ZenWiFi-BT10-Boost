// Offline diagnostic workflow. Fake both clocks so all timeout paths run instantly.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = process.argv[2] || path.resolve(__dirname, '../asuswrt/release/src/router/www');
const codePath = path.join(root, 'js/bt10-wireless-diag.js');
const rawCode = fs.readFileSync(codePath);
assert(!rawCode.subarray(0, 3).equals(Buffer.from([0xef, 0xbb, 0xbf])), 'UTF-8 BOM forbidden');
assert(!rawCode.includes(0x0d), 'CRLF forbidden');
for (let i = 0; i < rawCode.length; i++) assert(rawCode[i] <= 0x7f, 'Non-ASCII byte at ' + i);
const code = rawCode.toString('ascii');
const html = fs.readFileSync(path.join(root, 'Main_WirelessDiag_Content.asp'), 'utf8');
assert.doesNotMatch(code, /innerHTML|\.html\(|\.insertAdjacentHTML|document\.write|\beval\b|crypto\.subtle/);
assert.match(html, /id="wd-fresh" checked/);
const nodes = '/appGet.cgi?hook=get_cfg_clientlist()', snap = '/bt10_backhaul.cgi';
const probe = '/bt10_probe.cgi', start = '/bt10_diag.cgi', status = '/bt10_diag_status.cgi';
const timeouts = {[nodes]: 10000, [snap]: 10000, [probe]: 10000, [start]: 12000, [status]: 15000};
const cap = '02:11:22:33:44:00', first = '02:11:22:33:44:AA', second = '02:11:22:33:44:BB';
const row = (mac, online = '1') => ({mac, online});
const peers = [row(cap), row(second, 0), row(first.toLowerCase()), row('01:11:22:33:44:44')];
const both = [row(cap), row(first), row(second)];
const job = '0123456789abcdef'.repeat(2);
const done = {ok:true, job, node:first, state:'done', rounds:3, peer_state:'done', report:'<em>MAC AID</em>'};
function lab({hash = '', rows = both, model = 'BT10', re = '0', mode = 'RT', lang = 'EN', cryptoObj} = {}) {
    const dom = {}, events = {}, docEvents = {}, requests = [], timers = new Map(), downloads = [], files = new Set();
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
    const doc = {
        hidden: false,
        documentElement: {},
        addEventListener: (kind, action) => { docEvents[kind] = action; },
        getElementById: id => {
            assert(html.includes('id="' + id + '"'), id);
            return dom[id.slice(3)] ||= new Element();
        },
        createElement: () => new Element()
    };
    const ctx = {
        ui_lang: lang, based_modelid: model, re_mode: re, isSwMode: m => m === mode,
        addEventListener: (kind, action) => { events[kind] = action; }, show_menu(){},
        location: {hash}, history: {replaceState(){}}, URLSearchParams,
        document: doc,
        Date: {now: () => now}, setTimeout(fn, ms) { timers.set(++nonce, {fn, at: now + ms}); return nonce; },
        clearTimeout: id => timers.delete(id), Blob,
        URL: {createObjectURL(f) { files.add(f); return f; }, revokeObjectURL: f => assert(files.delete(f))},
        $: {ajax(req) {
            assert.equal(req.type, [nodes, snap].includes(req.url) ? 'GET' : 'POST');
            assert.equal(req.dataType, 'json');
            assert.equal(req.timeout, timeouts[req.url], 'timeout for ' + req.url);
            requests.push(req);
            return {abort() { req.aborted = true; req.error(null, 'abort'); }};
        }}
    };
    if (cryptoObj !== undefined) ctx.crypto = cryptoObj;
    ctx.window = ctx;
    vm.runInNewContext(code, ctx);
    events.load();
    function take(url, selected = first) {
        const req = requests.shift();
        assert.equal(req?.url, url);
        if (req.type === 'POST') {
            if (url === start) {
                assert.deepEqual(Object.keys(req.data), ['node', 'req']);
                assert.equal(req.data.node, selected);
                assert.match(req.data.req, /^[0-9a-f]{32}$/);
            } else {
                assert.deepEqual({...req.data}, url === status ? {node: selected, job} : {node: selected});
            }
        }
        return req;
    }
    function advance(ms) {
        const end = now + ms;
        for (;;) {
            const [id, t] = [...timers].sort((a, b) => a[1].at - b[1].at)[0] || [];
            if (!t || t.at > end) break;
            now = Math.max(now, t.at);
            timers.delete(id);
            t.fn();
        }
        now = end;
    }
    function freeze(ms) { now += ms; }
    function setHidden(hidden) {
        doc.hidden = hidden;
        docEvents.visibilitychange?.();
    }
    function fireWindow(kind) { events[kind]?.(); }
    function select(mac) { dom.node.value = mac; dom.node.onchange(); }
    function run(fresh = false) {
        assert(!dom.start.disabled);
        dom.fresh.checked = fresh;
        dom.start.click();
        assert(dom.start.disabled && dom.fresh.disabled && dom.refresh.disabled);
        dom.start.click();
        assert.equal(requests.length, 1);
    }
    function launched(selected = first) {
        take(start, selected).success({ok: true, job});
        advance(1000);
        return take(status, selected);
    }
    function quick() { run(); return launched(); }
    function close() {
        events.pagehide?.();
        assert.equal(files.size + timers.size + requests.length, 0);
    }
    if (rows) take(nodes).success({get_cfg_clientlist: rows});
    return {
        dom, take, select, run, launched, quick, close, downloads, files,
        advance, freeze, setHidden, fireWindow, timers, requests, ctx, doc
    };
}

// 1. Model / mode eligibility
for (const opts of [{model:'OTHER'},{re:'1'},{mode:'RP'}]) {
    const t = lab({...opts,rows:null});
    assert.match(t.dom.status.textContent,/main BT10/);
    t.close();
}

// 2. Node filtering, duplicate MAC/IP, refresh errors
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

// 3. Hash preselection fallback & valid selection + teardown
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

// 4. Status response validation & 256 KiB cap
for (const change of [{node:second},{job:'0'.repeat(32)},{rounds:4},{rounds:'3'},{state:'error'},
    {ok:false,error:'expired'}, {report:' '}, {report:null}, {report:'A'.repeat(256*1024+1)}, {report:'中'.repeat(90000)}]) {
    const t = lab();
    t.quick().success({...done,...change});
    assert(!t.downloads.length && !t.dom.start.disabled);
    t.close();
}

// 5. All (state, peer_state) combinations and -partial filename suffix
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

// 6. nonce() generation with crypto.getRandomValues (including leading zero bytes) and without crypto
{
    const fixedBytes = Uint8Array.from([0, 1, 10, 15, 16, 171, 205, 239, 18, 52, 86, 120, 154, 188, 222, 240]);
    const t = lab({cryptoObj: {getRandomValues(arr) { arr.set(fixedBytes); return arr; }}});
    t.run();
    const req = t.take(start);
    assert.equal(req.data.req, '00010a0f10abcdef123456789abcdef0');
    req.success({ok: true, job});
    t.advance(1000);
    t.take(status).success(done);
    assert.equal(t.downloads.length, 1);
    t.close();
}
{
    // HTTP / no crypto.getRandomValues fallback
    const t = lab({cryptoObj: {}});
    t.run();
    const r1 = t.take(start);
    assert.match(r1.data.req, /^[0-9a-f]{32}$/);
    r1.success({ok: true, job});
    t.advance(1000);
    t.take(status).success(done);
    t.run();
    const r2 = t.take(start);
    assert.match(r2.data.req, /^[0-9a-f]{32}$/);
    assert.notEqual(r1.data.req, r2.data.req);
    r2.success({ok: false, error: 'busy'});
    t.close();
}

// 7. POST /bt10_diag.cgi deterministic errors never retry; busy/expired/invalid stop immediately
for (const reply of [{ok:true,job:'BAD'},{ok:false,error:'busy'},{ok:false,error:'expired'},{ok:false,error:'invalid'}]) {
    const t = lab();
    t.run();
    t.take(start).success(reply);
    assert(!t.dom.start.disabled && !t.downloads.length && t.requests.length === 0 && t.timers.size === 0);
    t.close();
}

// 8. POST /bt10_diag.cgi idempotent retries (MAX_START_RETRIES=4 at 1000,2000,2000,2000ms with identical req)
for (const [mode, lang, retryLabel, failLabel] of [
    ['unavailable', 'EN', /Retrying collection start/, /unavailable/],
    ['timeout', 'CN', /正在重试启动采集/, /采集超时/],
    ['error', 'EN', /Retrying collection start/, /Collection failed/]
]) {
    const t = lab({lang});
    t.run();
    const firstReq = t.take(start);
    const token = firstReq.data.req;
    const triggerFail = r => mode === 'unavailable' ? r.success({ok: false, error: 'unavailable'}) : r.error(null, mode);
    triggerFail(firstReq);
    for (const delay of [1000, 2000, 2000, 2000]) {
        assert.match(t.dom.status.textContent, retryLabel);
        assert(t.dom.start.disabled);
        t.advance(delay - 1);
        assert.equal(t.requests.length, 0);
        t.advance(1);
        const retryReq = t.take(start);
        assert.equal(retryReq.data.req, token, 'must reuse identical req token across retries');
        triggerFail(retryReq);
    }
    assert(!t.dom.start.disabled && !t.downloads.length && t.requests.length === 0 && t.timers.size === 0);
    assert.match(t.dom.status.textContent, failLabel);
    t.close();
}

// 9. POST /bt10_diag_status.cgi consecutive failures: 5 failures + 6th done succeeds; 6th failure stops; busy stops immediately
{
    const t = lab(), unavail = {ok: false, error: 'unavailable'};
    const s0 = t.quick();
    s0.error(null, 'timeout'); // failure 1
    t.advance(1499);
    assert.equal(t.requests.length, 0);
    t.advance(1);
    t.take(status).success(unavail); // failure 2
    t.advance(1500);
    t.take(status).error(null, 'error'); // failure 3
    t.advance(1500);
    t.take(status).success(unavail); // failure 4
    t.advance(1500);
    t.take(status).error(null, 'timeout'); // failure 5
    t.advance(1500);
    t.take(status).success(done); // 6th attempt returns done -> succeeds!
    assert.equal(t.downloads.length, 1);
    assert.match(t.dom.status.textContent, /Main router and node/);
    t.close();
}
{
    // Running response resets active.failures to 0; 6 consecutive failures stops
    const t = lab(), unavail = {ok: false, error: 'unavailable'};
    t.quick().success(unavail); // 1
    t.advance(1500);
    t.take(status).error(); // 2
    t.advance(1500);
    t.take(status).success({...done, state: 'running', rounds: 2}); // resets failures = 0
    assert.equal(t.dom.progress.value, 2);
    t.advance(1000);
    t.take(status).success(unavail); // 1
    for (let n = 2; n <= 6; n++) {
        assert(t.dom.start.disabled);
        t.advance(1500);
        t.take(status).success(unavail);
    }
    assert(!t.dom.start.disabled && !t.downloads.length);
    assert.match(t.dom.status.textContent, /unavailable/);
    t.close();
}
{
    // Busy during status stops immediately without retrying
    const t = lab();
    t.quick().success({ok: false, error: 'busy'});
    assert(!t.dom.start.disabled && t.requests.length === 0 && t.timers.size === 0);
    assert.match(t.dom.status.textContent, /Another collection is running/);
    t.close();
}

// 10. collect() COLLECT_MS (75000ms) + FINAL_CHECK_MS (10000ms)
{
    // In-flight request preserved through COLLECT_MS, aborted only after FINAL_CHECK_MS
    const t = lab(), pending = t.quick();
    t.advance(74000); // now = 75000 (COLLECT_MS)
    assert(!pending.aborted && t.dom.start.disabled);
    t.advance(9999);
    assert(!pending.aborted && t.dom.start.disabled);
    t.advance(1); // now = 85000 (COLLECT_MS + FINAL_CHECK_MS)
    assert(pending.aborted && !t.dom.start.disabled);
    pending.success(done);
    assert(!t.downloads.length);
    assert.match(t.dom.status.textContent, /timed out/);
    t.close();
}
{
    // In-flight request completing during FINAL_CHECK_MS downloads cleanly
    const t = lab(), pending = t.quick();
    t.advance(74000); // now = 75000 -> finalCheck=true, deadline +10000
    assert(!pending.aborted);
    t.advance(5000); // now = 80000
    pending.success(done);
    assert.equal(t.downloads.length, 1);
    assert.match(t.dom.status.textContent, /Main router and node/);
    t.close();
}
{
    // FinalCheck receiving running or failure stops immediately (no infinite loop)
    for (const outcome of ['running', 'unavailable', 'timeout']) {
        const t = lab();
        t.quick().success({...done, state: 'running', rounds: 1});
        // Freeze past COLLECT_MS while waiting on 1s timer
        t.freeze(75000);
        t.advance(1000); // fires timer / limit -> triggers finalCheck status request
        const finalReq = t.take(status);
        if (outcome === 'running') finalReq.success({...done, state: 'running', rounds: 2});
        else if (outcome === 'unavailable') finalReq.success({ok: false, error: 'unavailable'});
        else finalReq.error(null, 'timeout');
        assert(!t.dom.start.disabled && !t.downloads.length && t.requests.length === 0 && t.timers.size === 0);
        assert.match(t.dom.status.textContent, /timed out/);
        t.close();
    }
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
function withProbe(opts) {
    const t = lab(opts);
    t.run(true);
    t.take(snap).success({uptime:1000,probe:{...end,start_uptime:800,uptime:920}});
    t.take(probe).success({ok:true});
    return t;
}

// 11. Standard probe completion, access completeness, and tail-slip/duration boundaries [115, 145]
for (const [change, dataUptime, pattern] of [
    [{}, 1119, /New access and backhaul/],
    [endSkipped, 1119, /New access and backhaul/],
    [{access:skippedSeqAccess}, 1119, /New access and backhaul/],
    [{uptime: 999 + 115}, 1114, /New access and backhaul/],   // exact PROBE_MIN_S = 115
    [{uptime: 999 + 138}, 1137, /New access and backhaul/],   // tail slip 138s <= 145
    [{uptime: 999 + 145}, 1144, /New access and backhaul/],   // exact PROBE_MAX_S = 145
    [{}, 1119 + 600, /New access and backhaul/],              // exact PROBE_DONE_MAX_AGE_S = 600
    [{access:allSkippedErrorAccess}, 1119, /Access data incomplete/],
    [{access:null}, 1119, /Access data incomplete/],
    [{received:120}, 1119, /unconfirmed/],
    [{start_uptime:1000}, 1119, /unconfirmed/],
    [{mac:second}, 1119, /unconfirmed/],
    [{error:1}, 1119, /unconfirmed/],
    [{uptime:1110}, 1110, /unconfirmed/],                     // 111s < 115
    [{uptime: 999 + 114}, 1113, /unconfirmed/],               // 114s < 115
    [{uptime: 999 + 146}, 1145, /unconfirmed/],               // 146s > 145
    [{}, 1119 + 601, /unconfirmed/]                           // age 601s > 600
]) {
    const t = withProbe();
    t.take(snap).success({uptime:1000,probe:running});
    t.advance(4000);
    t.take(snap).success({uptime:dataUptime,probe:{...end,...change}});
    assert.match(t.dom.probe.textContent,pattern);
    t.launched().success(done);
    assert.equal(t.downloads.length,1);
    t.close();
}

// 12. Progress bar clamped to 120 when running seconds exceed 120
{
    const t = withProbe();
    t.take(snap).success({uptime: 1127, probe: {...running, uptime: 1127}});
    assert.equal(t.dom.progress.max, 120);
    assert.equal(t.dom.progress.value, 120);
    assert.match(t.dom.status.textContent, /128 s/);
    t.close();
}

// 13. Pre-check busy boundary (PROBE_FRESH_S = 15), stale running ignored, pre-check transient retry
{
    // Fresh running (age 15s) -> busy
    const t = lab();
    t.run(true);
    t.take(snap).success({uptime:1015,probe:{...running,mac:second,uptime:1000}});
    assert.match(t.dom.probe.textContent,/Another test/);
    t.launched().success(done);
    t.close();
}
{
    // Stale running (age 16s > PROBE_FRESH_S) -> NOT busy, starts new probe
    const t = lab();
    t.run(true);
    t.take(snap).success({uptime:1016,probe:{...running,mac:second,start_uptime:950,uptime:1000}});
    t.take(probe).success({ok:true});
    t.take(snap).success({uptime:1017,probe:{running:1,mac:first,start_uptime:1016,uptime:1017}});
    t.advance(4000);
    t.take(snap).success({uptime:1140,probe:{...end,start_uptime:1016,uptime:1140}});
    assert.match(t.dom.probe.textContent,/New access and backhaul/);
    t.launched().success(done);
    assert.equal(t.downloads.length,1);
    t.close();
}
{
    // Pre-check transient network failure retries once after 1500ms and succeeds
    const t = lab();
    t.run(true);
    t.take(snap).error(null, 'timeout');
    t.advance(1499);
    assert.equal(t.requests.length, 0);
    t.advance(1);
    t.take(snap).success({uptime:1000,probe:null});
    t.take(probe).success({ok:true});
    t.take(snap).success({uptime:1001,probe:{running:1,mac:first,start_uptime:1000,uptime:1001}});
    t.advance(4000);
    t.take(snap).success({uptime:1122,probe:{...end,start_uptime:1000,uptime:1122}});
    assert.match(t.dom.probe.textContent,/New access and backhaul/);
    t.launched().success(done);
    assert.equal(t.downloads.length,1);
    t.close();
}
{
    // Pre-check failing twice skips probe cleanly
    const t = lab();
    t.run(true);
    t.take(snap).error(null, 'error');
    t.advance(1500);
    t.take(snap).error(null, 'timeout');
    assert.match(t.dom.probe.textContent, /unconfirmed/);
    t.launched().success(done);
    assert.equal(t.downloads.length, 1);
    t.close();
}

// 14. POST /bt10_probe.cgi error handling: business busy, timeout takeover (running & done), and safe 1x retry
{
    // Business busy from /bt10_probe.cgi -> collect(active, busy) without retry
    const t = lab();
    t.run(true);
    t.take(snap).success({uptime:1000,probe:null});
    t.take(probe).success({ok:false,error:'busy'});
    assert.match(t.dom.probe.textContent, /Another test/);
    t.launched().success(done);
    assert.equal(t.downloads.length, 1);
    t.close();
}
{
    // POST /bt10_probe.cgi times out, recovery GET sees matching probe running -> seamless takeover without 2nd POST
    const t = lab();
    t.run(true);
    t.take(snap).success({uptime:1000,probe:{...end,start_uptime:800,uptime:920}});
    t.take(probe).error(null, 'timeout');
    t.take(snap).success({uptime:1005,probe:{running:1,mac:first,start_uptime:1000,uptime:1005}});
    assert.match(t.dom.status.textContent, /Test in progress 5 s/);
    t.advance(4000);
    t.take(snap).success({uptime:1125,probe:{...end,start_uptime:1000,uptime:1124}});
    assert.match(t.dom.probe.textContent, /New access and backhaul/);
    t.launched().success(done);
    assert.equal(t.downloads.length, 1);
    t.close();
}
{
    // POST /bt10_probe.cgi times out, recovery GET sees matching probe already finished -> seamless takeover
    const t = lab();
    t.run(true);
    t.take(snap).success({uptime:1000,probe:{...end,start_uptime:800,uptime:920}});
    t.take(probe).error(null, 'timeout');
    t.take(snap).success({uptime:1160,probe:{...end,start_uptime:1000,uptime:1124}});
    assert.match(t.dom.probe.textContent, /New access and backhaul/);
    t.launched().success(done);
    assert.equal(t.downloads.length, 1);
    t.close();
}
{
    // POST /bt10_probe.cgi times out, recovery GET sees old snapshot -> retries POST /bt10_probe.cgi once -> succeeds
    const t = lab();
    t.run(true);
    t.take(snap).success({uptime:1000,probe:{...end,start_uptime:800,uptime:920}});
    t.take(probe).error(null, 'timeout');
    t.take(snap).success({uptime:1006,probe:{...end,start_uptime:800,uptime:920}});
    t.take(probe).success({ok:true});
    t.take(snap).success({uptime:1007,probe:{running:1,mac:first,start_uptime:1006,uptime:1007}});
    t.advance(4000);
    t.take(snap).success({uptime:1130,probe:{...end,start_uptime:1006,uptime:1130}});
    assert.match(t.dom.probe.textContent, /New access and backhaul/);
    t.launched().success(done);
    assert.equal(t.downloads.length, 1);
    t.close();
}
{
    // POST /bt10_probe.cgi fails twice and recovery GET still sees old snapshot -> skips (never 3rd POST)
    const t = lab();
    t.run(true);
    t.take(snap).success({uptime:1000,probe:{...end,start_uptime:800,uptime:920}});
    t.take(probe).error(null, 'timeout');
    t.take(snap).success({uptime:1006,probe:{...end,start_uptime:800,uptime:920}});
    t.take(probe).error(null, 'timeout');
    t.take(snap).success({uptime:1012,probe:{...end,start_uptime:800,uptime:920}});
    assert.match(t.dom.probe.textContent, /unconfirmed/);
    t.launched().success(done);
    assert.equal(t.downloads.length, 1);
    t.close();
}

// 15. Old running===0 snapshot with start_uptime===previous keeps waiting (never prematurely skipped)
{
    const t = withProbe();
    t.take(snap).success({uptime:1001,probe:{...end,start_uptime:800,uptime:920}});
    assert.equal(t.dom.probe.textContent, '');
    t.advance(4000);
    t.take(snap).success({uptime:1005,probe:{running:1,mac:first,start_uptime:1002,uptime:1005}});
    t.advance(4000);
    t.take(snap).success({uptime:1126,probe:{...end,start_uptime:1002,uptime:1126}});
    assert.match(t.dom.probe.textContent, /New access and backhaul/);
    t.launched().success(done);
    assert.equal(t.downloads.length, 1);
    t.close();
}

// 16. TEST_START_MS (25000) & TEST_RUN_MS (155000) deadlines + FINAL_CHECK_MS (10000)
{
    // In-flight during TEST_START_MS kept alive until TEST_START_MS + FINAL_CHECK_MS (35000)
    const t = withProbe();
    t.take(snap).success({uptime:1000,probe:{...end,uptime:920,start_uptime:800}});
    t.advance(4000);
    const old = t.take(snap);
    t.advance(21000); // now = 25000 (TEST_START_MS) -> enters finalCheck
    assert(!old.aborted);
    t.advance(10000); // now = 35000 (+FINAL_CHECK_MS)
    assert(old.aborted);
    old.success({uptime:1000,probe:running});
    assert.match(t.dom.probe.textContent,/timed out/);
    t.launched().success(done);
    t.close();
}
{
    // TEST_START_MS finalCheck sees running===1 -> resets finalCheck and enters TEST_RUN_MS
    const t = withProbe();
    for (let i = 0; i < 6; i++) {
        t.take(snap).success({uptime:1000 + i * 4, probe:{...end, start_uptime:800, uptime:920}});
        t.advance(4000);
    }
    t.take(snap).success({uptime:1024, probe:{...end, start_uptime:800, uptime:920}});
    t.advance(1000); // now = 25000 -> finalCheck fires immediately
    t.take(snap).success({uptime:1025, probe:{running:1, mac:first, start_uptime:1024, uptime:1025}});
    assert.match(t.dom.status.textContent, /Test in progress 1 s/);
    t.advance(4000);
    t.take(snap).success({uptime:1148, probe:{...end, start_uptime:1024, uptime:1148}});
    assert.match(t.dom.probe.textContent, /New access and backhaul/);
    t.launched().success(done);
    assert.equal(t.downloads.length, 1);
    t.close();
}
{
    // TEST_RUN_MS + FINAL_CHECK_MS hard expiry when in-flight request never answers
    const t = withProbe();
    t.take(snap).success({uptime:1000,probe:running});
    t.advance(4000);
    const late = t.take(snap);
    t.advance(151000); // now = 155000 (TEST_RUN_MS)
    assert(!late.aborted);
    t.advance(10000); // now = 165000 (+FINAL_CHECK_MS)
    assert(late.aborted);
    late.success({uptime:1119,probe:end});
    assert.match(t.dom.probe.textContent,/timed out/);
    t.launched().success(done);
    assert.equal(t.downloads.length,1);
    t.close();
}
{
    // TEST_RUN_MS finalCheck still seeing running===1 immediately transitions to testTimeout (no loop)
    const t = withProbe();
    t.take(snap).success({uptime:1000, probe:running});
    t.freeze(156000); // past TEST_RUN_MS
    t.advance(4000); // fires timer / limit -> finalCheck poll
    t.take(snap).success({uptime:1156, probe:{...running, uptime:1156}});
    assert.match(t.dom.probe.textContent, /timed out/);
    t.launched().success(done);
    assert.equal(t.downloads.length, 1);
    t.close();
}
{
    // Node change aborts in-flight probe poll
    const t = withProbe();
    const pending = t.take(snap);
    t.select(second);
    pending.success({uptime:1000,probe:running});
    assert(pending.aborted && !t.downloads.length);
    t.close();
}

// 17. Crime scene exact replay:
// start_uptime=12188, uptime=12312, sent=120, received=120,
// access: sent=120, tx_sent=62, skipped=58, received=60, reason="done",
// observed at data.uptime=12355 (+43s after done),
// then POST /bt10_diag.cgi times out after 6s and retries with identical &req=<32hex> -> full non-partial download!
{
    const t = lab({lang: 'CN'});
    t.run(true);
    const crimeHistory = Array(120).fill(1.8);
    const crimeAccessHistory = [...Array(60).fill(2.4), ...Array(60).fill(null)];
    const crimeDone = {
        running: 0, mac: first, start_uptime: 12188, uptime: 12312,
        sent: 120, received: 120, history: crimeHistory,
        access: {
            reason: 'done', sent: 120, tx_sent: 62, skipped: 58, received: 60,
            history: crimeAccessHistory
        }
    };
    t.take(snap).success({uptime: 12188, probe: {...end, start_uptime: 11000, uptime: 11120}});
    t.take(probe).success({ok: true});
    t.take(snap).success({uptime: 12192, probe: {running: 1, mac: first, start_uptime: 12188, uptime: 12192}});
    t.advance(4000);
    t.take(snap).success({uptime: 12355, probe: crimeDone}); // 43s post-completion!
    assert.match(t.dom.probe.textContent, /本次接入与回程短测已完成/);

    // First POST /bt10_diag.cgi times out after 6s
    const start1 = t.take(start);
    const reqToken = start1.data.req;
    t.advance(6000);
    start1.error(null, 'timeout');
    assert.match(t.dom.status.textContent, /正在重试启动采集/);

    // Retries after 1000ms with the EXACT SAME req token
    t.advance(1000);
    const start2 = t.take(start);
    assert.equal(start2.data.req, reqToken);
    start2.success({ok: true, job});
    t.advance(1000);
    t.take(status).success(done);
    assert.equal(t.downloads.length, 1);
    assert.match(t.dom.again.download, /^BT10-diagnostics-\d+\.txt$/);
    assert(!t.dom.again.download.endsWith('-partial.txt'));
    assert.match(t.dom.status.textContent, /主路由和节点均已完成采集/);
    t.close();
}

// 18. Background tab throttling (65s~130s+) + visibilitychange / focus / pageshow + finalCheck rescue
{
    // 18a: Tab hidden right after POST /bt10_probe.cgi -> misses ALL running=1 snapshots, frozen 130s (> TEST_START_MS)
    // Wakes via visibilitychange -> finalCheck rescues completed probe -> collect() runs cleanly!
    const t = withProbe();
    t.take(snap).success({uptime: 1000, probe: {...end, start_uptime: 800, uptime: 920}});
    t.setHidden(true);
    t.freeze(130000); // > TEST_START_MS (25s), timers throttled
    t.setHidden(false); // visibilitychange wakes immediately with 0 wait
    t.take(snap).success({uptime: 1165, probe: {...end, start_uptime: 1000, uptime: 1124}});
    assert.match(t.dom.probe.textContent, /New access and backhaul/);
    t.launched().success(done);
    assert.equal(t.downloads.length, 1);
    assert(!t.dom.again.download.endsWith('-partial.txt'));
    t.close();
}
{
    // 18b: Tab hidden during TEST_RUN_MS for 165s (> TEST_RUN_MS=155s), wakes via timer -> finalCheck rescues!
    const t = withProbe();
    t.take(snap).success({uptime: 1000, probe: running});
    t.setHidden(true);
    t.freeze(165000); // > TEST_RUN_MS
    t.advance(4000); // overdue timers fire -> finalCheck triggers GET /bt10_backhaul.cgi
    t.take(snap).success({uptime: 1175, probe: {...end, uptime: 1122}});
    assert.match(t.dom.probe.textContent, /New access and backhaul/);
    // Also verify test()'s finalCheck did NOT leak into collect(): collect() gets full 75s + 10s
    const st = t.launched();
    t.advance(40000); // well past old 40s, still alive inside 75s
    assert(!st.aborted);
    st.success(done);
    assert.equal(t.downloads.length, 1);
    t.close();
}
{
    // 18c: Tab hidden during collect() for 85s (> COLLECT_MS=75s), wakes via visibilitychange / focus / pageshow -> rescued!
    for (const wakeMode of ['visibilitychange', 'focus', 'pageshow']) {
        const t = lab();
        t.quick().success({...done, state: 'running', rounds: 2});
        t.setHidden(true);
        t.freeze(85000); // > COLLECT_MS (75s)
        if (wakeMode === 'visibilitychange') {
            t.setHidden(false);
        } else {
            t.doc.hidden = false;
            t.fireWindow(wakeMode);
        }
        const finalReq = t.take(status);
        // Even if response arrives right at FINAL_CHECK_MS boundary (Date.now() === active.until), finalCheck MUST consume it!
        t.freeze(10000);
        finalReq.success(done);
        assert.equal(t.downloads.length, 1, wakeMode + ' must rescue download');
        assert.match(t.dom.status.textContent, /Main router and node/);
        assert(!t.dom.again.download.endsWith('-partial.txt'));
        t.close();
    }
}
{
    // 18d: visibilitychange/focus/pageshow wakes waiting timer with 0ms delay, and does NOT duplicate in-flight XHR
    const t = lab();
    t.quick().success({...done, state: 'running', rounds: 1});
    assert.equal(t.requests.length, 0);
    t.advance(200);
    t.fireWindow('focus');
    assert.equal(t.requests.length, 1); // woke immediately without waiting remaining 800ms!
    t.fireWindow('pageshow');
    t.setHidden(false);
    assert.equal(t.requests.length, 1); // no duplicate while XHR in-flight!
    t.take(status).success(done);
    assert.equal(t.downloads.length, 1);
    t.close();
}
{
    // 18e: collect() start retry frozen past COLLECT_MS -> finalCheck idempotent start succeeds -> immediately polls status -> downloads!
    const t = lab();
    t.run();
    const s1 = t.take(start);
    const token = s1.data.req;
    s1.error(null, 'timeout');
    t.setHidden(true);
    t.freeze(80000); // > COLLECT_MS
    t.setHidden(false);
    const s2 = t.take(start);
    assert.equal(s2.data.req, token);
    s2.success({ok: true, job});
    // Immediately chains a single status check inside FINAL_CHECK_MS
    t.take(status).success(done);
    assert.equal(t.downloads.length, 1);
    assert.match(t.dom.status.textContent, /Main router and node/);
    t.close();
}
{
    // 18f: Overdue limit timer firing before poll timer after freeze still rescues via finalCheck
    const t = lab();
    t.quick().success({...done, state: 'running', rounds: 2});
    t.setHidden(true);
    t.freeze(90000);
    // Force overdue limit timer (latest at) to fire first by firing timers in reverse order
    const ordered = [...t.timers].sort((a, b) => b[1].at - a[1].at);
    const [limitId, limitTimer] = ordered[0];
    t.timers.delete(limitId);
    limitTimer.fn();
    t.take(status).success(done);
    assert.equal(t.downloads.length, 1);
    assert.match(t.dom.status.textContent, /Main router and node/);
    t.close();
}
{
    // 19. Stale running===1 snapshot (age > PROBE_FRESH_S=15) keeps waiting; foreign live running on probe recovery skips
    const t = withProbe();
    t.take(snap).success({uptime: 1020, probe: {running: 1, mac: second, start_uptime: 950, uptime: 1000}}); // age 20s > 15s -> ignore
    assert.equal(t.dom.probe.textContent, '');
    t.advance(4000);
    t.take(snap).success({uptime: 1024, probe: {running: 1, mac: first, start_uptime: 1021, uptime: 1024}});
    t.advance(4000);
    t.take(snap).success({uptime: 1145, probe: {...end, start_uptime: 1021, uptime: 1145}});
    assert.match(t.dom.probe.textContent, /New access and backhaul/);
    t.launched().success(done);
    assert.equal(t.downloads.length, 1);
    t.close();
}
{
    // POST /bt10_probe.cgi timeout -> recovery GET sees foreign live running test -> skip without 2nd POST
    const t = lab();
    t.run(true);
    t.take(snap).success({uptime: 1000, probe: null});
    t.take(probe).error(null, 'timeout');
    t.take(snap).success({uptime: 1005, probe: {running: 1, mac: second, start_uptime: 1002, uptime: 1005}});
    assert.match(t.dom.probe.textContent, /unconfirmed/);
    t.launched().success(done);
    assert.equal(t.downloads.length, 1);
    t.close();
}
{
    // 20a. Backoff protection on POST /bt10_diag.cgi (1000ms / 2000ms):
    // foreground focus/pageshow & short visibilitychange (< retryAt) must NOT preempt backoff;
    // background throttle past retryAt (>= retryAt) & regular poll visibilitychange wake at 0ms
    const t = lab();
    t.run();
    const s1 = t.take(start);
    const token = s1.data.req;
    s1.error(null, 'timeout'); // enters 1000ms start backoff
    t.advance(300);
    t.fireWindow('focus');
    t.fireWindow('pageshow');
    assert.equal(t.requests.length, 0);
    t.setHidden(true);
    t.advance(300); // 600ms < 1000ms
    t.setHidden(false);
    t.fireWindow('focus');
    assert.equal(t.requests.length, 0);
    t.advance(399); // 999ms < 1000ms
    assert.equal(t.requests.length, 0);
    t.advance(1); // 1000ms -> natural retry
    const s2 = t.take(start);
    assert.equal(s2.data.req, token);

    s2.success({ok: false, error: 'unavailable'}); // enters 2000ms start backoff
    t.advance(500);
    t.fireWindow('focus');
    t.fireWindow('pageshow');
    assert.equal(t.requests.length, 0);
    t.setHidden(true);
    t.advance(500); // 1000ms < 2000ms
    t.setHidden(false);
    assert.equal(t.requests.length, 0);
    t.advance(999); // 1999ms < 2000ms
    assert.equal(t.requests.length, 0);
    t.advance(1); // 2000ms -> natural retry
    const s3 = t.take(start);
    assert.equal(s3.data.req, token);

    s3.error(null, 'timeout'); // enters next 2000ms start backoff
    t.setHidden(true);
    t.freeze(2000); // Date.now() === retryAt (< COLLECT_MS)
    t.setHidden(false); // wakes immediately at 0ms!
    const s4 = t.take(start);
    assert.equal(s4.data.req, token);
    s4.success({ok: true, job}); // schedules regular 1000ms status poll (backoff=false)
    t.setHidden(true);
    t.advance(200); // regular poll wait (200ms < 1000ms)
    t.setHidden(false); // wakes immediately at 0ms!
    t.take(status).success(done);
    assert.equal(t.downloads.length, 1);
    t.close();
}
{
    // 20b. Backoff protection on POST /bt10_diag_status.cgi (1500ms) + wake after >= retryAt & long sleep rescue
    const t = lab();
    t.quick().success({ok: false, error: 'unavailable'}); // enters 1500ms status backoff
    t.advance(400);
    t.fireWindow('focus');
    t.fireWindow('pageshow');
    assert.equal(t.requests.length, 0);
    t.setHidden(true);
    t.advance(500); // 900ms < 1500ms
    t.setHidden(false);
    t.fireWindow('focus');
    assert.equal(t.requests.length, 0);
    t.advance(599); // 1499ms < 1500ms
    assert.equal(t.requests.length, 0);
    t.advance(1); // 1500ms -> natural retry
    t.take(status).error(null, 'timeout'); // enters another 1500ms backoff
    t.setHidden(true);
    t.freeze(5000); // Date.now() >= retryAt (< COLLECT_MS)
    t.setHidden(false); // wakes immediately at 0ms!
    t.take(status).success({...done, state: 'running', rounds: 2}); // resets to regular 1000ms poll
    t.setHidden(true);
    t.advance(150);
    t.setHidden(false); // regular poll wakes immediately at 0ms!
    t.take(status).success(done);
    assert.equal(t.downloads.length, 1);
    t.close();
}
{
    // Status 1500ms backoff frozen past COLLECT_MS (80s) -> visibilitychange wakes at 0ms & finalCheck rescues
    const t = lab();
    t.quick().error(null, 'timeout');
    t.setHidden(true);
    t.freeze(80000); // >= retryAt and > COLLECT_MS
    t.setHidden(false);
    t.take(status).success(done);
    assert.equal(t.downloads.length, 1);
    assert.match(t.dom.status.textContent, /Main router and node/);
    t.close();
}
{
    // 20c. Backoff protection on pre-check checkBefore (1500ms) + wake after >= retryAt + regular TEST_POLL_MS 0ms wake
    const t = lab();
    t.run(true);
    t.take(snap).error(null, 'timeout'); // enters 1500ms pre-check backoff
    t.advance(300);
    t.fireWindow('focus');
    t.fireWindow('pageshow');
    assert.equal(t.requests.length, 0);
    t.setHidden(true);
    t.advance(600); // 900ms < 1500ms
    t.setHidden(false);
    t.fireWindow('focus');
    assert.equal(t.requests.length, 0);
    t.advance(599); // 1499ms < 1500ms
    assert.equal(t.requests.length, 0);
    t.advance(1); // 1500ms -> natural retry
    t.take(snap).success({uptime: 1000, probe: null});
    t.take(probe).success({ok: true});
    t.take(snap).success({uptime: 1001, probe: {running: 1, mac: first, start_uptime: 1000, uptime: 1001}});
    t.setHidden(true);
    t.advance(500); // regular TEST_POLL_MS (500ms < 4000ms)
    t.setHidden(false); // wakes immediately at 0ms!
    t.take(snap).success({uptime: 1122, probe: {...end, start_uptime: 1000, uptime: 1122}});
    assert.match(t.dom.probe.textContent, /New access and backhaul/);
    t.launched().success(done);
    assert.equal(t.downloads.length, 1);
    t.close();
}
{
    // Pre-check 1500ms backoff throttled in background >= retryAt -> wakes immediately at 0ms on visibilitychange
    const t = lab();
    t.run(true);
    t.take(snap).error(null, 'timeout');
    t.setHidden(true);
    t.freeze(5000); // >= 1500ms, < TEST_INIT_MS (25000ms)
    t.setHidden(false);
    t.take(snap).success({uptime: 1000, probe: null});
    t.take(probe).success({ok: true});
    t.take(snap).success({uptime: 1001, probe: {running: 1, mac: first, start_uptime: 1000, uptime: 1001}});
    t.advance(4000);
    t.take(snap).success({uptime: 1122, probe: {...end, start_uptime: 1000, uptime: 1122}});
    t.launched().success(done);
    assert.equal(t.downloads.length, 1);
    t.close();
}
{
    // 20d. Probe poll read() XHR error backoff (4000ms) & non-stale wasHidden consumption during in-flight XHR
    const t = withProbe();
    t.take(snap).error(null, 'timeout'); // read() XHR error -> 4000ms backoff
    t.advance(500);
    t.fireWindow('focus');
    assert.equal(t.requests.length, 0);
    t.setHidden(true);
    t.advance(1000); // 1500ms < 4000ms
    t.setHidden(false);
    assert.equal(t.requests.length, 0);
    t.advance(2499); // 3999ms < 4000ms
    assert.equal(t.requests.length, 0);
    t.advance(1); // 4000ms -> natural retry
    t.take(snap).error(null, 'timeout');
    t.setHidden(true);
    t.freeze(4500); // >= 4000ms
    t.setHidden(false); // wakes at 0ms
    t.take(snap).success({uptime: 1122, probe: {...end, start_uptime: 1000, uptime: 1122}});
    t.launched().success(done);
    assert.equal(t.downloads.length, 1);
    t.close();
}
{
    // wasHidden consumed while XHR is in flight must NOT leak to a later foreground backoff
    const t = lab();
    t.run();
    const s1 = t.take(start);
    t.setHidden(true);
    t.setHidden(false); // consumed while s1 is in flight
    assert.equal(t.requests.length, 0);
    s1.error(null, 'timeout'); // enters 1000ms backoff while visible
    t.freeze(1200); // even if clock >= retryAt, page was NOT hidden during backoff
    t.fireWindow('focus');
    assert.equal(t.requests.length, 0);
    t.advance(1000); // timer fires naturally
    t.take(start).success({ok: true, job});
    t.advance(1000);
    t.take(status).success(done);
    assert.equal(t.downloads.length, 1);
    t.close();
}
{
    // Defensive check: minimal environment without document.addEventListener still initializes and runs cleanly
    const dom = {}, events = {}, requests = [], timers = new Map(), downloads = [], files = new Set();
    let now = 0, tid = 0;
    class El {
        constructor() { this.children = []; this.dataset = {}; this.download = ''; this.value = ''; }
        set textContent(v) { this.label = v; this.children = []; this.value = ''; }
        get textContent() { return this.label; }
        appendChild(c) { this.children.push(c); }
        insertBefore(c) { this.children.unshift(c); }
        removeAttribute(k) { delete this[k]; }
        click() { if (this.onclick() && this.href) downloads.push(this.href); }
    }
    const ctx = {
        ui_lang: 'EN', based_modelid: 'BT10', re_mode: '0', isSwMode: m => m === 'RT',
        addEventListener: (k, fn) => { events[k] = fn; }, show_menu() {},
        location: {hash: ''}, history: {replaceState() {}}, URLSearchParams,
        document: {documentElement: {}, getElementById: id => dom[id.slice(3)] ||= new El(), createElement: () => new El()},
        Date: {now: () => now}, setTimeout: (fn, ms) => { timers.set(++tid, {fn, at: now + ms}); return tid; },
        clearTimeout: id => timers.delete(id), Blob,
        URL: {createObjectURL: f => (files.add(f), f), revokeObjectURL: f => files.delete(f)},
        $: {ajax: req => { requests.push(req); return {abort() {}}; }}
    };
    ctx.window = ctx;
    vm.runInNewContext(code, ctx);
    events.load();
    requests.shift().success({get_cfg_clientlist: both});
    dom.fresh.checked = false;
    dom.start.click();
    requests.shift().success({ok: true, job});
    const [nextId, nextTimer] = [...timers].sort((a, b) => a[1].at - b[1].at)[0];
    timers.delete(nextId);
    now = nextTimer.at;
    nextTimer.fn();
    requests.shift().success(done);
    assert.equal(downloads.length, 1);
    events.pagehide();
    assert.equal(files.size + timers.size + requests.length, 0);
}

console.log('PASS BT10 diagnostic tab eligibility, ASCII/security, timeouts, nonce, idempotent start retries, crime scene replay, background tab finalCheck rescue, tail slip, status retries, peer states, 256 KiB, teardown:', root);
