/* BT10 CAP only. The node selector never supplies an IP or a free-form target. */
window.addEventListener("load", function () {
    "use strict";
    show_menu();
    const NODES_XHR_MS = 10000;
    const PROBE_XHR_MS = 10000;
    const DIAG_START_XHR_MS = 12000;
    const DIAG_STATUS_XHR_MS = 15000;
    const TEST_INIT_MS = 25000;
    const TEST_INIT_RETRY_MS = 1500;
    const TEST_START_MS = 25000;
    const TEST_RUN_MS = 155000;
    const TEST_POLL_MS = 4000;
    const PROBE_FRESH_S = 15;
    const PROBE_DONE_MAX_AGE_S = 600;
    const PROBE_MIN_S = 115;
    const PROBE_MAX_S = 145;
    const COLLECT_MS = 75000;
    const FINAL_CHECK_MS = 10000;
    const MAX_START_RETRIES = 4;
    const START_RETRY_DELAYS = [1000, 2000, 2000, 2000];
    const MAX_STATUS_FAILURES = 6;
    const STATUS_POLL_MS = 1000;
    const STATUS_RETRY_MS = 1500;

    const el = id => document.getElementById("wd-" + id);
    const chinese = /^(CN|TW|ZH)/i.test(ui_lang);
    const text = (cn, en) => chinese ? cn : en;
    const node = el("node"), refresh = el("refresh"), fresh = el("fresh");
    const start = el("start"), again = el("again"), progress = el("progress");
    const integer = (n, max = Number.MAX_SAFE_INTEGER) => Number.isInteger(n) && n >= 0 && n <= max;
    const mac = value => typeof value === "string" && /^[\da-f][02468ace](:[\da-f]{2}){5}$/i.test(value) &&
        value !== "00:00:00:00:00:00" ? value.toUpperCase() : "";
    const failed = text("\u91c7\u96c6\u5931\u8d25\uff0c\u8bf7\u5237\u65b0\u8282\u70b9\u540e\u91cd\u8bd5\u3002", "Collection failed. Refresh nodes and retry.");
    const timeout = text("\u91c7\u96c6\u8d85\u65f6\uff0c\u8bf7\u7a0d\u540e\u91cd\u8bd5\u3002", "Collection timed out. Try again later.");
    const unsupported = text("\u8bf7\u4f7f\u7528\u652f\u6301\u6587\u4ef6\u4e0b\u8f7d\u7684\u6d4f\u89c8\u5668\u91cd\u8bd5\u3002", "Retry in a browser that supports file downloads.");
    const skipped = text("\u65b0\u77ed\u6d4b\u672a\u5b8c\u6210\u6216\u65e0\u6cd5\u6838\u5b9e\uff0c\u62a5\u544a\u53ef\u80fd\u4ec5\u542b\u65e7\u77ed\u6d4b\u3002", "New test incomplete or unconfirmed. The report may include an older test.");
    const testTimeout = text("\u77ed\u6d4b\u8d85\u65f6\uff0c\u7ee7\u7eed\u5bfc\u51fa\u5176\u4f59\u6570\u636e\u3002", "Test timed out. Exporting available data.");
    let job = null, list = null, fileURL = "", wanted = "";
    const online = new Set();

    document.documentElement.lang = text("zh-CN", "en");
    el("home").textContent = text("\u2039 \u9996\u9875", "\u2039 Home");
    el("title").textContent = text("\u65e0\u7ebf\u8bca\u65ad", "Wireless Diagnostics");
    document.title = "BT10 - " + el("title").textContent;
    el("about").textContent = text("\u91c7\u96c6\u4e3b\u8def\u7531\u548c\u6240\u9009 AiMesh \u8282\u70b9\u7684\u65e0\u7ebf\u6570\u636e\uff0c\u4e0b\u8f7d\u4e00\u4efd TXT \u62a5\u544a\u3002",
        "Collect wireless data from the main router and one AiMesh node in a single TXT report.");
    el("label").textContent = text("\u5728\u7ebf AiMesh \u8282\u70b9", "Online AiMesh node");
    refresh.textContent = text("\u5237\u65b0\u8282\u70b9", "Refresh nodes");
    el("mode").textContent = text("\u5148\u505a\u65b0\u7684 120 \u79d2\u63a5\u5165\u4e0e\u56de\u7a0b\u77ed\u6d4b", "Run a new 120 s access and backhaul test first");
    el("hint").textContent = text("\u9ed8\u8ba4\u5168\u7a0b\u7ea6 2 \u5206 10 \u79d2\u3002\u6d4b\u63a5\u5165\u65f6\uff0c\u8bf7\u7528\u76f4\u8fde\u4e3b\u8def\u7531\u7684\u65e0\u7ebf\u7ec8\u7aef\u53d1\u8d77\u3002\u53d6\u6d88\u52fe\u9009\u53ef\u5feb\u901f\u91c7\u96c6\u4e09\u8f6e\uff0c\u9644\u4e0a\u672c\u8282\u70b9\u6700\u8fd1\u7684\u53ef\u7528\u77ed\u6d4b\u3002",
        "Allow about 2 min 10 s. For access measurements, use a Wi-Fi device connected directly to the main router. Uncheck for three quick rounds with this node\u2019s latest available test.");
    start.textContent = text("\u4e00\u952e\u91c7\u96c6\u5e76\u5bfc\u51fa\u8bca\u65ad", "Collect and export diagnostics");
    again.textContent = text("\u91cd\u65b0\u4e0b\u8f7d\u62a5\u544a", "Download again");
    el("privacy").textContent = text("\u62a5\u544a\u4ec5\u4e0b\u8f7d\u5230\u672c\u673a\uff0c\u542b\u539f\u59cb MAC \u548c AID \u7b49\u6807\u8bc6\uff0c\u8bf7\u52ff\u516c\u5f00\u5206\u4eab\u3002\u672a\u81ea\u52a8\u4fdd\u5b58\u65f6\uff0c\u70b9\u201c\u91cd\u65b0\u4e0b\u8f7d\u62a5\u544a\u201d\u3002",
        "The local file includes raw MAC addresses and AIDs. Keep it private. If the download does not start, select Download again.");

    function nonce() {
        if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function" &&
            typeof Uint8Array === "function") {
            try {
                const bytes = new Uint8Array(16);
                crypto.getRandomValues(bytes);
                let out = "";
                for (let i = 0; i < bytes.length; i++) out += bytes[i].toString(16).padStart(2, "0");
                if (/^[0-9a-f]{32}$/.test(out)) return out;
            } catch (e) {}
        }
        let out = "", t = Date.now();
        for (let i = 0; i < 32; i++) {
            const v = (Math.floor(Math.random() * 16) ^ (t & 15)) & 15;
            t = Math.floor(t / 16) + i;
            out += v.toString(16);
        }
        return out;
    }

    function status(label, tone = "", value, max) {
        el("status").textContent = label;
        el("status").dataset.tone = tone;
        progress.hidden = !max;
        if (max) { progress.max = max; progress.value = value; }
    }
    function note(label) {
        el("probe").textContent = label;
        el("probe").hidden = !label;
    }
    function forget() {
        again.hidden = true;
        again.removeAttribute("href");
        if (fileURL) URL.revokeObjectURL(fileURL);
        fileURL = "";
    }
    function controls() {
        start.disabled = fresh.disabled = !!job || !online.has(node.value);
        refresh.disabled = !!job || !!list;
        node.disabled = !online.size || !!list;
    }
    function cancel(active) {
        if (!active) return;
        clearTimeout(active.timer);
        clearTimeout(active.limit);
        active.timer = null;
        active.limit = null;
        active.poke = null;
        active.finalCheck = false;
        active.backoff = false;
        active.retryAt = 0;
        const xhr = active.xhr;
        active.xhr = null;
        if (xhr) xhr.abort();
    }
    function stop(label, tone = "warn") {
        const old = job;
        job = null;
        cancel(old);
        status(label, tone);
        controls();
    }
    function selection() {
        const changed = !!job;
        forget();
        note("");
        stop(changed ? text("\u5df2\u505c\u6b62\u7b49\u5f85\u4e0a\u4e00\u4e2a\u8282\u70b9\u3002\u8def\u7531\u5668\u4e0a\u7684\u4efb\u52a1\u53ef\u80fd\u4ecd\u5728\u8fd0\u884c\u3002",
            "Stopped waiting for the previous node. Its job may still be running.") :
            text("\u91c7\u96c6\u65f6\u8bf7\u505c\u7559\u5728\u5f53\u524d\u9875\u9762\u548c\u8282\u70b9\u3002", "Stay on this page and node during collection."), changed ? "warn" : "");
    }
    function loadNodes() {
        if (job || list) return;
        forget();
        note("");
        online.clear();
        node.textContent = "";
        status(text("\u6b63\u5728\u8bfb\u53d6\u8282\u70b9\u2026", "Loading nodes\u2026"));
        function loaded(rows) {
            list = null;
            if (!Array.isArray(rows) || !rows.length || !mac(rows[0] && rows[0].mac))
                return stop(text("\u65e0\u6cd5\u8bfb\u53d6 AiMesh \u8282\u70b9\uff0c\u8bf7\u5237\u65b0\u91cd\u8bd5\u3002", "Could not load AiMesh nodes. Refresh and retry."));
            // cfg_server lists the CAP first. Mirror the worker's identity checks.
            const ids = rows.map(row => mac(row && row.mac));
            const up = row => row && (row.online === "1" || row.online === 1);
            rows.forEach((row, index) => {
                const id = ids[index];
                if (!index || !id || !up(row) || ids.indexOf(id) !== ids.lastIndexOf(id)) return;
                if (row.ip && rows.some((other, i) => index !== i && up(other) && other.ip === row.ip)) return;
                const model = row.ui_model_name || row.model_name || "AiMesh";
                const option = document.createElement("option");
                option.value = id;
                option.textContent = (typeof model === "string" ? model.slice(0, 48) : "AiMesh") + " \u00b7 " + id;
                online.add(id);
                node.appendChild(option);
            });
            if (!online.size) return stop(text("\u6ca1\u6709\u53ef\u7528\u7684\u5728\u7ebf\u8282\u70b9\u3002\u8bf7\u786e\u8ba4\u8282\u70b9\u5df2\u8fde\u63a5\u540e\u5237\u65b0\u3002",
                "No eligible nodes online. Check the node connection and refresh."));
            if (wanted && !online.has(wanted)) {
                const prompt = document.createElement("option");
                prompt.value = "";
                prompt.textContent = text("\u8bf7\u9009\u62e9\u5728\u7ebf\u8282\u70b9", "Choose an online node");
                node.insertBefore(prompt, node.firstChild);
                node.value = "";
                return stop(text("\u539f\u8282\u70b9\u4e0d\u53ef\u7528\uff0c\u8bf7\u91cd\u65b0\u9009\u62e9\u3002", "The requested node is unavailable. Select another node."));
            }
            node.value = wanted || online.values().next().value;
            wanted = node.value;
            selection();
        }
        list = $.ajax({url: "/appGet.cgi?hook=get_cfg_clientlist()", type: "GET", cache: false, dataType: "json", timeout: NODES_XHR_MS,
            success: data => loaded(data && data.get_cfg_clientlist), error: () => loaded(null)});
        controls();
    }

    function download(data) {
        const report = data.report;
        if (typeof report !== "string" || !report.trim() || report.length > 256 * 1024) return stop(failed);
        try {
            const file = new Blob([report], {type: "text/plain;charset=utf-8"});
            if (file.size > 256 * 1024) return stop(failed);
            fileURL = URL.createObjectURL(file);
        } catch (e) { return stop(unsupported); }
        const both = data.state === "done" && data.rounds === 3 && data.peer_state === "done";
        again.download = "BT10-diagnostics-" + Date.now() + (both ? "" : "-partial") + ".txt";
        again.href = fileURL;
        again.hidden = false;
        if (both) stop(text("\u4e3b\u8def\u7531\u548c\u8282\u70b9\u5747\u5df2\u5b8c\u6210\u91c7\u96c6\u3002", "Main router and node collection complete."), "ok");
        else if (data.peer_state === "done")
            stop(text("\u8282\u70b9\u5df2\u56de\u4f20\uff0c\u4e3b\u8def\u7531\u4ec5\u5b8c\u6210\u90e8\u5206\u91c7\u96c6\u3002", "Node data received. Main router data is partial."));
        else if (data.peer_state === "partial")
            stop(text("\u8282\u70b9\u4ec5\u56de\u4f20\u90e8\u5206\u6570\u636e\uff0c\u5df2\u5bfc\u51fa\u53ef\u7528\u7ed3\u679c\u3002", "Partial node data. Available results exported."));
        else stop(text("\u672a\u53d6\u5f97\u8282\u70b9\u7aef\u6570\u636e\uff0c\u5df2\u5bfc\u51fa\u4e3b\u8def\u7531\u53ef\u7528\u7ed3\u679c\u3002", "No node data. Available main router results exported."));
        again.click();
    }
    // Guard both job identity and request identity. An aborted test request can
    // complete after the export phase starts, including during the same job.
    function request(active, path, form, timeoutMs, success, failure) {
        if (job !== active || node.value !== active.mac) return;
        const handle = $.ajax({url: path, type: form ? "POST" : "GET", data: form, cache: false, dataType: "json", timeout: timeoutMs,
            success: data => finish(success, data, true), error: (_, reason) => finish(failure, reason, false)});
        active.xhr = handle;
        function finish(callback, value, ok) {
            if (job !== active || active.xhr !== handle || node.value !== active.mac) return;
            active.xhr = null;
            if (!active.finalCheck && !ok && Date.now() >= active.until) return active.expire();
            callback(value);
        }
    }
    function deadline(active, ms, expire) {
        clearTimeout(active.limit);
        active.until = Date.now() + ms;
        active.expire = expire;
        active.limit = setTimeout(() => { if (job === active && active.expire === expire) expire(); }, ms);
    }
    function schedule(active, fn, ms, backoff = false) {
        clearTimeout(active.timer);
        active.backoff = backoff;
        active.retryAt = backoff ? Date.now() + ms : 0;
        active.timer = setTimeout(() => {
            active.timer = null;
            fn();
        }, ms);
    }
    function report(active) {
        if (job !== active) return;
        active.backoff = false;
        active.retryAt = 0;
        if (!active.finalCheck && Date.now() >= active.until) return active.expire();
        const checking = !!active.id;
        const form = checking ? {node: active.mac, job: active.id} : {node: active.mac, req: active.req};
        const xhrMs = checking ? DIAG_STATUS_XHR_MS : DIAG_START_XHR_MS;
        const next = (ms, backoff = false) => {
            if (job !== active) return;
            if (active.finalCheck) return active.expire();
            if (Date.now() >= active.until) return active.expire();
            schedule(active, () => report(active), ms, backoff);
        };
        function retryStart(reason) {
            if (active.finalCheck) return active.expire();
            if (Date.now() >= active.until) return active.expire();
            if (active.startRetries < MAX_START_RETRIES) {
                active.startRetries += 1;
                status(text("\u6b63\u5728\u91cd\u8bd5\u542f\u52a8\u91c7\u96c6\u2026", "Retrying collection start\u2026"));
                next(START_RETRY_DELAYS[active.startRetries - 1], true);
                return;
            }
            return stop(reason);
        }
        function retryStatus(reason) {
            if (active.finalCheck) return active.expire();
            if (Date.now() >= active.until) return active.expire();
            if (++active.failures >= MAX_STATUS_FAILURES) return stop(reason);
            status(text("\u6b63\u5728\u91cd\u8bd5\u8bfb\u53d6\u8fdb\u5ea6\u2026", "Retrying status\u2026"));
            next(STATUS_RETRY_MS, true);
        }
        request(active, checking ? "/bt10_diag_status.cgi" : "/bt10_diag.cgi", form, xhrMs, data => {
            if (!data || data.ok !== true) {
                const reason = data && data.error;
                if (reason === "busy") return stop(text("\u5176\u4ed6\u91c7\u96c6\u6b63\u5728\u8fdb\u884c\uff0c\u8bf7\u7a0d\u540e\u91cd\u8bd5\u3002", "Another collection is running. Try again later."));
                if (reason === "expired") return stop(text("\u4efb\u52a1\u5df2\u8fc7\u671f\uff0c\u8bf7\u91cd\u65b0\u91c7\u96c6\u3002", "Job expired. Collect again."));
                if (reason === "unavailable") {
                    const msg = text("\u8bca\u65ad\u6682\u4e0d\u53ef\u7528\uff0c\u8bf7\u5237\u65b0\u8282\u70b9\u540e\u91cd\u8bd5\u3002", "Diagnostics unavailable. Refresh nodes and retry.");
                    return checking ? retryStatus(msg) : retryStart(msg);
                }
                return stop(failed);
            }
            if (!checking) {
                if (typeof data.job !== "string" || !/^[0-9a-f]{32}$/.test(data.job)) return stop(failed);
                active.id = data.job;
                active.failures = 0;
                if (active.finalCheck) return report(active);
            } else {
                if (data.job !== active.id || data.node !== active.mac || !integer(data.rounds, 3))
                    return stop(text("\u65e0\u6cd5\u6838\u5bf9\u4efb\u52a1\u6216\u8282\u70b9\uff0c\u5df2\u505c\u6b62\u4e0b\u8f7d\u3002", "Could not verify job or node. Download stopped."));
                if (data.state === "done" || data.state === "partial") return download(data);
                if (data.state !== "running") return stop(failed);
                active.failures = 0;
                if (active.finalCheck) return active.expire();
            }
            const rounds = checking ? data.rounds : 0;
            status(text("\u6b63\u5728\u91c7\u96c6\u4e3b\u8def\u7531\u548c\u8282\u70b9\u6570\u636e ", "Collecting router and node data ") + rounds + " / 3", "", rounds, 3);
            next(STATUS_POLL_MS);
        }, reason => {
            const msg = reason === "timeout" ? timeout : failed;
            return checking ? retryStatus(msg) : retryStart(msg);
        });
    }
    function collect(active, message) {
        if (job !== active || active.collecting) return;
        active.collecting = true;
        cancel(active);
        active.id = "";
        active.req = nonce();
        active.startRetries = 0;
        active.failures = 0;
        active.finalCheck = false;
        active.poke = () => report(active);
        const hardExpire = () => stop(timeout);
        const onCollectExpire = () => {
            if (job !== active) return;
            if (!active.finalCheck && typeof active.poke === "function") {
                active.finalCheck = true;
                clearTimeout(active.timer);
                active.timer = null;
                active.backoff = false;
                active.retryAt = 0;
                deadline(active, FINAL_CHECK_MS, hardExpire);
                if (!active.xhr) active.poke();
                return;
            }
            hardExpire();
        };
        note(message);
        status(text("\u6b63\u5728\u542f\u52a8\u91c7\u96c6\u2026", "Starting collection\u2026"));
        deadline(active, COLLECT_MS, onCollectExpire);
        report(active);
    }
    function validTest(p) {
        return p.sent === 120 && integer(p.received, 120) && Array.isArray(p.history) && p.history.length === 120 &&
            p.history.every(n => n === null || (Number.isFinite(n) && n >= 0)) &&
            p.history.filter(n => n !== null).length === p.received;
    }
    function test(active) {
        status(text("\u6b63\u5728\u6838\u5bf9\u77ed\u6d4b\u72b6\u6001\u2026", "Checking test status\u2026"));
        const hardExpire = () => collect(active, testTimeout);
        const skip = () => collect(active, skipped);
        const busy = text("\u5df2\u6709\u77ed\u6d4b\u5728\u8fd0\u884c\uff0c\u5df2\u8df3\u8fc7\u65b0\u77ed\u6d4b\u3002", "Another test is running. Skipped the new test.");
        active.poke = null;
        active.finalCheck = false;
        deadline(active, TEST_INIT_MS, hardExpire);
        let initRetries = 0;

        function startProbe(before, previous) {
            let probeRetries = 0;
            let started;
            const onTestExpire = () => {
                if (job !== active || active.collecting) return;
                if (!active.finalCheck && typeof active.poke === "function") {
                    active.finalCheck = true;
                    clearTimeout(active.timer);
                    active.timer = null;
                    active.backoff = false;
                    active.retryAt = 0;
                    deadline(active, FINAL_CHECK_MS, hardExpire);
                    if (!active.xhr) active.poke();
                    return;
                }
                hardExpire();
            };
            function next(backoff = false) {
                if (job !== active || active.collecting) return;
                if (active.finalCheck) return hardExpire();
                if (Date.now() >= active.until) return onTestExpire();
                schedule(active, read, TEST_POLL_MS, backoff);
            }
            function consume(data) {
                const p = data && data.probe;
                if (!data || !integer(data.uptime) || !p || !integer(p.running, 1) || !integer(p.uptime) || data.uptime < p.uptime)
                    return next();
                const sameMac = mac(p.mac) === active.mac;
                const validStart = integer(p.start_uptime) && p.start_uptime <= p.uptime &&
                    p.start_uptime >= before.uptime - 1 && (previous === undefined || p.start_uptime > previous);
                if (p.running === 1) {
                    if (data.uptime - p.uptime > PROBE_FRESH_S) return next();
                    if (!sameMac || !validStart) return skip();
                    if (started === undefined) {
                        started = p.start_uptime;
                        active.finalCheck = false;
                        deadline(active, TEST_RUN_MS, onTestExpire);
                    }
                    if (p.start_uptime !== started || p.error) return skip();
                    if (active.finalCheck) return hardExpire();
                    const seconds = p.uptime - started;
                    status(text("\u77ed\u6d4b\u8fdb\u884c\u4e2d ", "Test in progress ") + seconds + text(" \u79d2", " s"),
                        "", Math.min(120, seconds), 120);
                    return next();
                }
                if (started !== undefined) {
                    if (!sameMac || p.start_uptime !== started) return skip();
                } else {
                    if (!sameMac || !validStart) return next();
                    started = p.start_uptime;
                }
                if (data.uptime - p.uptime > PROBE_DONE_MAX_AGE_S || p.error) return skip();
                const seconds = p.uptime - started;
                if (seconds < PROBE_MIN_S || seconds > PROBE_MAX_S || !validTest(p)) return skip();
                collect(active, p.access && p.access.reason === "done" && validTest(p.access) ?
                    text("\u672c\u6b21\u63a5\u5165\u4e0e\u56de\u7a0b\u77ed\u6d4b\u5df2\u5b8c\u6210\u3002", "New access and backhaul test complete.") :
                    text("\u56de\u7a0b\u77ed\u6d4b\u5df2\u5b8c\u6210\uff0c\u63a5\u5165\u6570\u636e\u4e0d\u5b8c\u6574\u3002", "Backhaul test complete. Access data incomplete."));
            }
            function read() {
                if (job !== active || active.collecting) return;
                active.backoff = false;
                active.retryAt = 0;
                if (!active.finalCheck && Date.now() >= active.until) return onTestExpire();
                request(active, "/bt10_backhaul.cgi", null, PROBE_XHR_MS, consume, () => next(true));
            }
            function retryOrSkipProbe() {
                if (job !== active || active.collecting) return;
                if (active.finalCheck) return hardExpire();
                if (probeRetries < 1 && Date.now() < active.until) {
                    probeRetries += 1;
                    launchProbe();
                    return;
                }
                skip();
            }
            function launchProbe() {
                if (job !== active || active.collecting) return;
                if (!active.finalCheck && Date.now() >= active.until) return onTestExpire();
                request(active, "/bt10_probe.cgi", {node: active.mac}, PROBE_XHR_MS, reply => {
                    if (!reply || reply.ok !== true) {
                        if (reply && reply.error === "busy") return collect(active, busy);
                        return skip();
                    }
                    status(text("\u7b49\u5f85\u65b0\u77ed\u6d4b\u5f00\u59cb\u2026", "Waiting for a new test\u2026"));
                    read();
                }, () => {
                    if (job !== active || active.collecting) return;
                    request(active, "/bt10_backhaul.cgi", null, PROBE_XHR_MS, data => {
                        const p = data && data.probe;
                        if (data && integer(data.uptime) && p && integer(p.running, 1) && integer(p.uptime) && data.uptime >= p.uptime) {
                            const sameMac = mac(p.mac) === active.mac;
                            const validStart = integer(p.start_uptime) && p.start_uptime <= p.uptime &&
                                p.start_uptime >= before.uptime - 1 && (previous === undefined || p.start_uptime > previous);
                            if (p.running === 1 && data.uptime - p.uptime <= PROBE_FRESH_S) {
                                if (!sameMac || !validStart) return skip();
                                return consume(data);
                            }
                            if (p.running === 0 && sameMac && validStart) return consume(data);
                        }
                        retryOrSkipProbe();
                    }, retryOrSkipProbe);
                });
            }
            active.finalCheck = false;
            active.backoff = false;
            active.retryAt = 0;
            active.poke = read;
            deadline(active, TEST_START_MS, onTestExpire);
            launchProbe();
        }

        // The probe has one global slot and no job ID. Require a fresh baseline,
        // a matching start_uptime and either a live running snapshot or completed test.
        function checkBefore() {
            if (job !== active || active.collecting) return;
            active.backoff = false;
            active.retryAt = 0;
            if (Date.now() >= active.until) return hardExpire();
            request(active, "/bt10_backhaul.cgi", null, PROBE_XHR_MS, before => {
                if (!before || !integer(before.uptime)) return skip();
                const bp = before.probe;
                if (bp && bp.running === 1 && integer(bp.uptime) && before.uptime >= bp.uptime &&
                    before.uptime - bp.uptime <= PROBE_FRESH_S)
                    return collect(active, busy);
                const previous = bp && integer(bp.start_uptime) ? bp.start_uptime : undefined;
                startProbe(before, previous);
            }, () => {
                if (job !== active || active.collecting) return;
                if (initRetries < 1 && Date.now() < active.until) {
                    initRetries += 1;
                    schedule(active, checkBefore, TEST_INIT_RETRY_MS, true);
                    return;
                }
                skip();
            });
        }
        active.poke = checkBefore;
        checkBefore();
    }

    function wake() {
        if (document.hidden) {
            if (job) job.wasHidden = true;
            return;
        }
        if (!job) return;
        const resumed = job.wasHidden;
        job.wasHidden = false;
        if (job.xhr || typeof job.poke !== "function") return;
        if (job.backoff && (!resumed || (job.retryAt && Date.now() < job.retryAt))) return;
        clearTimeout(job.timer);
        job.timer = null;
        job.backoff = false;
        job.retryAt = 0;
        job.poke();
    }

    if (based_modelid !== "BT10" || re_mode === "1" || !(isSwMode("RT") || isSwMode("ap")))
        return status(text("\u8bf7\u5728 BT10 \u4e3b\u8def\u7531\u6253\u5f00\u65e0\u7ebf\u8bca\u65ad\u3002", "Open Wireless Diagnostics on the main BT10 router."), "warn");
    if (location.hash.startsWith("#node=")) {
        wanted = mac(new URLSearchParams(location.hash.slice(1)).get("node")) || "invalid";
        history.replaceState(null, "", location.pathname + location.search);
    }
    node.onchange = () => { wanted = node.value; selection(); };
    refresh.onclick = loadNodes;
    again.onclick = () => !!fileURL && wanted === node.value;
    start.onclick = () => {
        if (job || !online.has(node.value) || wanted !== node.value) return;
        if (!("download" in again) || typeof Blob !== "function" || typeof URL === "undefined" ||
            !URL.createObjectURL || !URL.revokeObjectURL) return stop(unsupported);
        forget();
        note("");
        job = {mac: node.value, failures: 0, startRetries: 0, req: "", finalCheck: false, poke: null, wasHidden: false, backoff: false, retryAt: 0};
        controls();
        if (fresh.checked) test(job);
        else collect(job, "");
    };
    if (typeof document.addEventListener === "function")
        document.addEventListener("visibilitychange", wake);
    if (typeof window.addEventListener === "function") {
        window.addEventListener("focus", wake);
        window.addEventListener("pageshow", wake);
        window.addEventListener("pagehide", () => {
            stop("");
            forget();
            note("");
            if (list) list.abort();
        });
    }
    loadNodes();
});
