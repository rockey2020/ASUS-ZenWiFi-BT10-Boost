/* BT10 CAP only. The node selector never supplies an IP or a free-form target. */
window.addEventListener("load", function () {
    "use strict";
    show_menu();
    const el = id => document.getElementById("wd-" + id);
    const chinese = /^(CN|TW|ZH)/i.test(ui_lang);
    const text = (cn, en) => chinese ? cn : en;
    const node = el("node"), refresh = el("refresh"), fresh = el("fresh");
    const start = el("start"), again = el("again"), progress = el("progress");
    const integer = (n, max = Number.MAX_SAFE_INTEGER) => Number.isInteger(n) && n >= 0 && n <= max;
    const mac = value => typeof value === "string" && /^[\da-f][02468ace](:[\da-f]{2}){5}$/i.test(value) &&
        value !== "00:00:00:00:00:00" ? value.toUpperCase() : "";
    const failed = text("采集失败，请刷新节点后重试。", "Collection failed. Refresh nodes and retry.");
    const timeout = text("采集超时，请稍后重试。", "Collection timed out. Try again later.");
    const unsupported = text("请使用支持文件下载的浏览器重试。", "Retry in a browser that supports file downloads.");
    const skipped = text("新短测未完成或无法核实，报告可能仅含旧短测。", "New test incomplete or unconfirmed. The report may include an older test.");
    const testTimeout = text("短测超时，继续导出其余数据。", "Test timed out. Exporting available data.");
    let job = null, list = null, fileURL = "", wanted = "";
    const online = new Set();

    document.documentElement.lang = text("zh-CN","en");
    el("home").textContent = text("‹ 首页", "‹ Home");
    el("title").textContent = text("无线诊断", "Wireless Diagnostics");
    document.title = "BT10 - " + el("title").textContent;
    el("about").textContent = text("采集主路由和所选 AiMesh 节点的无线数据，下载一份 TXT 报告。",
        "Collect wireless data from the main router and one AiMesh node in a single TXT report.");
    el("label").textContent = text("在线 AiMesh 节点", "Online AiMesh node");
    refresh.textContent = text("刷新节点", "Refresh nodes");
    el("mode").textContent = text("先做新的 120 秒接入与回程短测", "Run a new 120 s access and backhaul test first");
    el("hint").textContent = text("默认全程约 2 分 10 秒。测接入时，请用直连主路由的无线终端发起。取消勾选可快速采集三轮，附上本节点最近的可用短测。",
        "Allow about 2 min 10 s. For access measurements, use a Wi-Fi device connected directly to the main router. Uncheck for three quick rounds with this node’s latest available test.");
    start.textContent = text("一键采集并导出诊断", "Collect and export diagnostics");
    again.textContent = text("重新下载报告", "Download again");
    el("privacy").textContent = text("报告仅下载到本机，含原始 MAC 和 AID 等标识，请勿公开分享。未自动保存时，点“重新下载报告”。",
        "The local file includes raw MAC addresses and AIDs. Keep it private. If the download does not start, select Download again.");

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
        stop(changed ? text("已停止等待上一个节点。路由器上的任务可能仍在运行。",
            "Stopped waiting for the previous node. Its job may still be running.") :
            text("采集时请停留在当前页面和节点。", "Stay on this page and node during collection."), changed ? "warn" : "");
    }
    function loadNodes() {
        if (job || list) return;
        forget();
        note("");
        online.clear();
        node.textContent = "";
        status(text("正在读取节点…", "Loading nodes…"));
        function loaded(rows) {
            list = null;
            if (!Array.isArray(rows) || !rows.length || !mac(rows[0] && rows[0].mac))
                return stop(text("无法读取 AiMesh 节点，请刷新重试。", "Could not load AiMesh nodes. Refresh and retry."));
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
                option.textContent = (typeof model === "string" ? model.slice(0, 48) : "AiMesh") + " · " + id;
                online.add(id);
                node.appendChild(option);
            });
            if (!online.size) return stop(text("没有可用的在线节点。请确认节点已连接后刷新。",
                "No eligible nodes online. Check the node connection and refresh."));
            if (wanted && !online.has(wanted)) {
                const prompt = document.createElement("option");
                prompt.value = "";
                prompt.textContent = text("请选择在线节点", "Choose an online node");
                node.insertBefore(prompt, node.firstChild);
                node.value = "";
                return stop(text("原节点不可用，请重新选择。", "The requested node is unavailable. Select another node."));
            }
            node.value = wanted || online.values().next().value;
            wanted = node.value;
            selection();
        }
        list = $.ajax({url:"/appGet.cgi?hook=get_cfg_clientlist()", type:"GET", cache:false, dataType:"json", timeout:5000,
            success:data => loaded(data && data.get_cfg_clientlist), error:() => loaded(null)});
        controls();
    }

    function download(data) {
        const report = data.report;
        if (typeof report !== "string" || !report.trim() || report.length > 256 * 1024) return stop(failed);
        try {
            const file = new Blob([report], {type:"text/plain;charset=utf-8"});
            if (file.size > 256 * 1024) return stop(failed);
            fileURL = URL.createObjectURL(file);
        } catch (e) { return stop(unsupported); }
        const both = data.state === "done" && data.rounds === 3 && data.peer_state === "done";
        again.download = "BT10-diagnostics-" + Date.now() + (both ? "" : "-partial") + ".txt";
        again.href = fileURL;
        again.hidden = false;
        if (both) stop(text("主路由和节点均已完成采集。", "Main router and node collection complete."), "ok");
        else if (data.peer_state === "done")
            stop(text("节点已回传，主路由仅完成部分采集。", "Node data received. Main router data is partial."));
        else if (data.peer_state === "partial")
            stop(text("节点仅回传部分数据，已导出可用结果。", "Partial node data. Available results exported."));
        else stop(text("未取得节点端数据，已导出主路由可用结果。", "No node data. Available main router results exported."));
        again.click();
    }
    // Guard both job identity and request identity. An aborted test request can
    // complete after the export phase starts, including during the same job.
    function request(active, path, form, success, failure) {
        if (job !== active || node.value !== active.mac) return;
        const handle = $.ajax({url:path, type:form ? "POST" : "GET", data:form, cache:false, dataType:"json", timeout:5000,
            success:data => finish(success, data), error:(_, reason) => finish(failure, reason)});
        active.xhr = handle;
        function finish(callback, value) {
            if (job !== active || active.xhr !== handle || node.value !== active.mac) return;
            active.xhr = null;
            if (Date.now() >= active.until) return active.expire();
            callback(value);
        }
    }
    function deadline(active, ms, expire) {
        clearTimeout(active.limit);
        active.until = Date.now() + ms;
        active.expire = expire;
        active.limit = setTimeout(() => { if (job === active && active.expire === expire) expire(); }, ms);
    }
    function report(active) {
        if (job !== active) return;
        if (Date.now() >= active.until) return stop(timeout);
        const checking = !!active.id;
        const form = {node:active.mac};
        if (checking) form.job = active.id;
        const next = () => { active.timer = setTimeout(() => report(active), 1000); };
        function retry(reason) {
            // A cfg_server update can block status reads. Never replay a start POST.
            if (!checking || ++active.failures > 2) return stop(reason);
            status(text("正在重试读取进度…", "Retrying status…"));
            next();
        }
        request(active, checking ? "/bt10_diag_status.cgi" : "/bt10_diag.cgi", form, data => {
            if (!data || data.ok !== true) {
                const reason = data && data.error;
                if (reason === "busy") return stop(text("其他采集正在进行，请稍后重试。", "Another collection is running. Try again later."));
                if (reason === "expired") return stop(text("任务已过期，请重新采集。", "Job expired. Collect again."));
                if (reason === "unavailable") return retry(text("诊断暂不可用，请刷新节点后重试。", "Diagnostics unavailable. Refresh nodes and retry."));
                return stop(failed);
            }
            if (!checking) {
                if (typeof data.job !== "string" || !/^[0-9a-f]{32}$/.test(data.job)) return stop(failed);
                active.id = data.job;
            } else {
                if (data.job !== active.id || data.node !== active.mac || !integer(data.rounds, 3))
                    return stop(text("无法核对任务或节点，已停止下载。", "Could not verify job or node. Download stopped."));
                if (data.state === "done" || data.state === "partial") return download(data);
                if (data.state !== "running") return stop(failed);
                active.failures = 0;
            }
            const rounds = checking ? data.rounds : 0;
            status(text("正在采集主路由和节点数据 ", "Collecting router and node data ") + rounds + " / 3", "", rounds, 3);
            next();
        }, reason => retry(reason === "timeout" ? timeout : failed));
    }
    function collect(active, message) {
        if (job !== active || active.collecting) return;
        active.collecting = true;
        cancel(active);
        note(message);
        status(text("正在启动采集…", "Starting collection…"));
        deadline(active, 40000, () => stop(timeout));
        report(active);
    }
    function validTest(p) {
        return p.sent === 120 && integer(p.received, 120) && Array.isArray(p.history) && p.history.length === 120 &&
            p.history.every(n => n === null || (Number.isFinite(n) && n >= 0)) &&
            p.history.filter(n => n !== null).length === p.received;
    }
    function recent(data, p) {
        return p && integer(data.uptime) && integer(p.uptime) && data.uptime >= p.uptime && data.uptime - p.uptime <= 10;
    }
    function test(active) {
        status(text("正在核对短测状态…", "Checking test status…"));
        const expire = () => collect(active, testTimeout);
        const skip = () => collect(active, skipped);
        const busy = text("已有短测在运行，已跳过新短测。", "Another test is running. Skipped the new test.");
        deadline(active, 12000, expire);
        // The probe has one global slot and no job ID. Require a fresh baseline,
        // a new running snapshot and the matching final snapshot for this MAC.
        request(active, "/bt10_backhaul.cgi", null, before => {
            if (!before || !integer(before.uptime)) return skip();
            if (recent(before, before.probe) && before.probe.running === 1) return collect(active, busy);
            const previous = before.probe && before.probe.start_uptime;
            request(active, "/bt10_probe.cgi", {node:active.mac}, reply => {
                if (!reply || reply.ok !== true) return skip();
                status(text("等待新短测开始…", "Waiting for a new test…"));
                deadline(active, 15000, expire);
                let started;
                function next() { active.timer = setTimeout(read, 4000); }
                function read() {
                    if (job !== active || active.collecting) return;
                    if (Date.now() >= active.until) return expire();
                    request(active, "/bt10_backhaul.cgi", null, data => {
                        const p = data && data.probe;
                        if (!recent(data, p) || !integer(p.running, 1)) return next();
                        // Uptime can round up relative to the probe's monotonic seconds.
                        if (mac(p.mac) !== active.mac || !integer(p.start_uptime) || p.start_uptime > p.uptime ||
                            p.start_uptime < before.uptime - 1 || (integer(previous) && p.start_uptime <= previous))
                            return p.running || started !== undefined ? skip() : next();
                        if (started === undefined) {
                            if (!p.running) return next();
                            started = p.start_uptime;
                            deadline(active, 135000, expire);
                        }
                        if (p.start_uptime !== started || p.error) return skip();
                        const seconds = p.uptime - started;
                        if (p.running) {
                            status(text("短测进行中 ", "Test in progress ") + seconds + text(" 秒", " s"), "", seconds, 120);
                            return next();
                        }
                        if (seconds < 118 || seconds > 131 || !validTest(p)) return skip();
                        collect(active, p.access && p.access.reason === "done" && validTest(p.access) ?
                            text("本次接入与回程短测已完成。", "New access and backhaul test complete.") :
                            text("回程短测已完成，接入数据不完整。", "Backhaul test complete. Access data incomplete."));
                    }, next);
                }
                read();
            }, skip);
        }, skip);
    }

    if (based_modelid !== "BT10" || re_mode === "1" || !(isSwMode("RT") || isSwMode("ap")))
        return status(text("请在 BT10 主路由打开无线诊断。", "Open Wireless Diagnostics on the main BT10 router."), "warn");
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
        job = {mac:node.value, failures:0};
        controls();
        if (fresh.checked) test(job);
        else collect(job, "");
    };
    window.addEventListener("pagehide", () => {
        stop("");
        forget();
        note("");
        if (list) list.abort();
    });
    loadNodes();
});
