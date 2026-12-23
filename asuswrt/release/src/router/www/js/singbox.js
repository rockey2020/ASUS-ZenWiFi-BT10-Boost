(function () {
    "use strict";
    const el = name => document.getElementById("sb-" + name);
    const val = name => el(name).value.trim();
    const mode = () => el("access-form").elements.mode.value;
    const mask = "********";
    let saved = null, active = false, pending = false, generation = 0, timer, edits = false;
    let editing = 0, routeEdits = false;
    let view = "client", editorOpen = false, accessEdits = false, importingNew = false;
    let baseline = "", probe = null, noticeTimer, serverNoticeTimer;
    const modes = {both:"同时启用", mixed:"手动代理", transparent:"透明代理"};
    const nodeDraft = () => edits || (editorOpen && !editing);
    const dirtyClient = () => nodeDraft() || routeEdits || accessEdits;
    const tests = new Map();
    let lanAddress = "";
    const databases = ["geo", "feeds"];
    const updating = new Set();
    const uuidType = t => t === "vmess" || t === "vless";
    const optionalAuth = t => t === "socks" || t === "http";
    const supportsWS = t => uuidType(t) || t === "trojan";
    const tlsOnly = t => t === "hysteria2" || t === "trojan";

    // Native focus scrolling cannot see sticky overlays. Recheck after layout,
    // including the first edit that makes the save bar appear.
    function keepFocusVisible() {
        requestAnimationFrame(() => {
            const item = document.activeElement;
            if (!item || !item.closest("#sb") || item.closest("dialog,.sb-actions,.sb-sticky")) return;
            const rect = item.getBoundingClientRect();
            const x = rect.left + rect.width / 2;
            for (const y of [rect.top + 1, rect.bottom - 1]) {
                const cover = document.elementFromPoint(x,y);
                if (cover && cover.closest(".sb-actions,.sb-sticky,#sb-message,#sb-srv-message,#sb-failed,#sb-srv-alert") &&
                    !cover.contains(item) && !item.contains(cover)) {
                    item.scrollIntoView({block:"center"});
                    break;
                }
            }
        });
    }
    const workspace = document.getElementById("sb");
    workspace.addEventListener("focusin",keepFocusVisible);
    workspace.addEventListener("input",keepFocusVisible);

    function requireValue(test, message) {
        if (!test) throw new Error(message);
    }

    function notice(text, error, retry) {
        showNotice(text, error ? "error" : "info", retry);
    }

    function showNotice(text, level, retry) {
        const node = el("message");
        if (el("notify")) el("notify").remove();
        node.querySelector("span").textContent = text;
        node.hidden = !text;
        node.dataset.alert = level;
        el("retry").hidden = !retry;
        clearTimeout(noticeTimer);
        if (text && level !== "error") noticeTimer = setTimeout(() => { node.hidden = true; }, 4500);
    }

    function controls() {
        const busy = !saved || pending, dirty = dirtyClient();
        el("edit").disabled = busy || routeEdits || accessEdits;
        el("route-edit").disabled = busy || nodeDraft() || accessEdits;
        el("access-edit").disabled = busy || nodeDraft() || routeEdits || !saved.active;
        el("access-save").disabled = el("access-reset").disabled = !accessEdits;
        el("library").disabled = busy || dirty;
        el("import-new").disabled = el("new").disabled = busy || dirty || saved.nodes.length >= 32;
        const owner = nodeDraft() ? "client" : routeEdits ? "route" : accessEdits ? "access" : "";
        el("draft").hidden = !dirty || view === owner;
        el("draft").querySelector("span").textContent =
            (nodeDraft() ? "节点" : routeEdits ? "流量策略" : "接入设置") + "有未保存的修改。请先保存或返回取消。";
        el("resume").onclick = () => panel(owner);
        for (const key of ["client","route","access"]) el(key+"-tab").classList.toggle("sb-dirty", key === owner);
        const stop = saved && (saved.enabled || active);
        el("toggle").disabled = busy || (!stop && (!saved.outbound || dirty));
        el("restart").disabled = busy || !saved.outbound || !stop || dirty;
        el("toggle").textContent = stop ? "停用代理" : "启用代理";
        el("retry").disabled = pending;
        for (const button of el("core-actions").children) button.disabled = pending || coreBusy();
        const prompt = el("core-prompt");
        prompt.disabled = prompt.dataset.alert === "update" && (pending || coreBusy());
        el("update-all").disabled = busy || updating.size > 0;
        el("update-all").querySelector("span").textContent = updating.size ? "检查中…" : "检查更新";
        el("reset").hidden = !edits;
        const secondary = !!saved && !!saved.active && editing !== saved.active;
        el("enable").parentElement.hidden = secondary;
        el("save").textContent = !secondary && el("enable").checked ? "保存并应用" : "保存节点";
        el("test").disabled = !!probe;
        el("search").disabled = !!queue;
        for (const bar of batchBars) bar.sync();
        for (const button of el("nodes").querySelectorAll('[data-action="test"]')) button.disabled = !!probe;
    }

    // Browser confirmations may be suppressed in embedded views. Resolve
    // Escape, pagehide and a changed profile as cancellation, never consent.
    const decision = el("decision");
    el("decision-cancel").onclick = () => decision.close("cancel");
    el("decision-accept").onclick = () => decision.close("accept");
    async function confirmAction(label, message) {
        if (decision.open) return false;
        const revision = saved && saved.revision, servers = serverData && serverData.revision;
        el("decision-title").textContent = label;
        el("decision-text").textContent = message;
        el("decision-accept").textContent = "确认" + label;
        decision.returnValue = "";
        const answer = new Promise(resolve => {
            decision.addEventListener("close", () => resolve(decision.returnValue), {once:true});
        });
        decision.showModal();
        if (await answer !== "accept") return false;
        if (revision !== (saved && saved.revision) || servers !== (serverData && serverData.revision)) {
            const warn = view === "srv" ? serverNotice : notice;
            warn("配置已变化，请核对后重试。", true);
            return false;
        }
        return true;
    }

    // The executable is shared by the client and server. It has its own
    // lifecycle, independent of either profile's revision and edit buffers.
    let core = null;
    const coreBusy = () => core && ["checking", "downloading", "applying"].includes(core.state);
    const corePanel = el("core");
    let approval = null;
    function coreView(target) {
        approval = target;
        el("core-title").textContent = target ? "确认升级主程序？" : "主程序版本";
        el("core-details").hidden = !!target;
        el("core-approval").hidden = !target;
        if (target) {
            el("core-from").textContent = "v" + target.from;
            el("core-to").textContent = "v" + target.to;
            corePanel.setAttribute("aria-describedby", "sb-core-question");
        } else {
            corePanel.removeAttribute("aria-describedby");
        }
    }
    function openCore() {
        coreView(null);
        // The update prompt disappears on success. Give the native dialog a
        // permanent focus target to restore on close, without scrolling.
        el("core-open").focus({preventScroll:true});
        corePanel.showModal();
    }
    function askUpgrade() {
        if (!core || !saved || pending || coreBusy() || !newerCore(core.version, core.latest)) return;
        const fromDetails = corePanel.open;
        if (!fromDetails) openCore();
        coreView({from:core.version, to:core.latest, fromDetails});
        el("core-cancel").focus({preventScroll:true});
    }
    el("core-cancel").onclick = () => {
        if (!approval || !approval.fromDetails) return corePanel.close();
        coreView(null);
        el("core-upgrade").focus({preventScroll:true});
    };
    el("core-confirm").onclick = () => {
        if (!approval || !corePanel.open || pending || coreBusy()) return;
        const target = approval;
        coreView(null);
        el("core-close").focus({preventScroll:true});
        if (core && target.from === core.version && target.to === core.latest)
            coreAction("core_upgrade", target.to);
    };
    corePanel.onclose = () => { if (!corePanel.open) coreView(null); };
    el("core-open").onclick = openCore;
    el("core-close").onclick = () => corePanel.close();
    corePanel.onclick = event => {
        if (event.target !== corePanel) return;
        const box = corePanel.getBoundingClientRect();
        if (event.clientX < box.left || event.clientX > box.right ||
            event.clientY < box.top || event.clientY > box.bottom) corePanel.close();
    };

    function newerCore(installed, latest) {
        if (![installed, latest].every(v => typeof v === "string" && /^\d+\.\d+\.\d+$/.test(v))) return false;
        const current = installed.split(".").map(Number), next = latest.split(".").map(Number);
        const i = next.findIndex((n,j) => n !== current[j]);
        return i >= 0 && next[i] > current[i];
    }

    function coreError(message) {
        el("core-error").textContent = message;
        el("core-error").hidden = !message;
    }

    function showCore(info, enabled, legacyVersion) {
        const versionButton = el("core-open"), prompt = el("core-prompt");
        versionButton.hidden = !info && !legacyVersion;
        versionButton.disabled = !info;
        if (!info) {
            core = null;
            el("latest").hidden = true;
            versionButton.removeAttribute("data-new");
            prompt.hidden = true;
            versionButton.removeAttribute("aria-label");
            versionButton.removeAttribute("title");
            versionButton.removeAttribute("data-alert");
            if (corePanel.open) corePanel.close();
            el("version").textContent = legacyVersion ? "v" + legacyVersion : "";
            return;
        }
        const previous = core;
        core = info;
        const {version, latest, state, error, cached} = core;
        const busy = coreBusy(), missing = !version, failed = state === "failed" || !!error;
        const upgrade = newerCore(version, latest);
        const percent = Math.round(Math.max(0, Math.min(100, Number(core.progress) || 0)));
        const errors = {
            network:"无法连接 jsDelivr，请检查网络后重试。",
            verify:"文件校验失败，请重新下载。",
            storage:"无法写入缓存，请检查 JFFS 剩余空间及写入权限。",
            memory:"可用内存不足，请释放内存后重试。",
            check:"主程序未通过兼容性检查，请查看系统日志。",
            busy:"主程序正在处理其他任务，请稍后重试。",
            dns:"通过预设 IP 下载失败，请检查网络后重试。",
            interrupted:"上次操作已中断，请重试。",
            rollback:"新版本未能启动，已尝试恢复原版本。请核对版本和运行状态。",
            cache:"主程序可用，但未保存离线缓存。重启前请重试缓存。",
            clock:"路由器尚未完成校时，请稍后重试。"
        };
        el("version").textContent = version ? "v" + version : "未安装";
        const installing = state === "downloading" || state === "applying" || (state === "checking" && percent === 100);
        const offer = upgrade && !busy;
        versionButton.toggleAttribute("data-new", offer);
        el("latest").hidden = !offer;
        const announcement = offer ? "新版本 v" + latest : "";
        if (el("latest").textContent !== announcement) el("latest").textContent = announcement;
        const hint = failed ? "检查或安装失败，点击查看详情" : missing ? "查看安装状态" :
            (offer ? announcement + "，" : "每天自动检查新版本，") + "点击查看版本详情";
        versionButton.dataset.alert = failed ? "error" : "";
        versionButton.title = hint;
        versionButton.setAttribute("aria-label", el("version").textContent + "，" + hint);
        // A routine background check is silent. Offer an explicit action only
        // for a newer release, recovery or an installation already in progress.
        prompt.hidden = !(upgrade || installing || missing || failed);
        prompt.dataset.alert = busy ? "progress" : upgrade ? "update" : "detail";
        const label = busy ? "进度" : upgrade ? "升级" : missing ? "安装" : "详情";
        prompt.textContent = label;
        prompt.title = busy ? "查看主程序进度" : offer ? "升级至 v" + latest : hint;
        prompt.setAttribute("aria-label", prompt.title);
        const activity = {
            checking:missing || percent === 100 ? "正在校验主程序…" : "正在检查更新…",
            downloading:"正在下载主程序 · " + percent + "%",
            applying:"正在校验并应用主程序…", waiting:"等待路由器联网和校时"
        };
        const installed = missing ? "尚未安装" : "当前版本 v" + version;
        const available = upgrade ? " · 可升级至 v" + latest :
            version && version === latest && !failed ? " · 已是最新版本" : "";
        const summary = activity[state] || installed + available;
        if (el("core-status").textContent !== summary) el("core-status").textContent = summary;
        el("core-progress").hidden = state !== "downloading";
        el("core-progress").value = percent;
        el("core-note").textContent = missing && enabled ?
            failed && (error === "dns" || error === "network") ?
                "可先重新下载。若仍失败，可停用代理让 DNS 临时直连，重新下载后再启用代理。" :
                "DNS 正在等待主程序。路由器会自动尝试通过预设 IP 下载，无需停用代理。" :
            missing ? "首次联网后通过 jsDelivr 自动下载主程序。地区库和补强规则已内置。" :
            !cached ? "当前版本仅保存在内存中，重启后可能恢复旧版本或需要重新下载。" :
            "每天自动检查新版本，确认后才会升级。已保存离线缓存，升级保留节点、服务端和分流设置。";
        if (!previous || previous.state !== state || previous.error !== error || previous.version !== version)
            coreError(failed ? errors[error] || "操作失败，请查看系统日志后重试。" : "");
        el("core-install").hidden = busy || !!(version && cached);
        el("core-check").textContent = state === "checking" ? "检查中…" : "检查版本";
        el("core-install").textContent = !missing ? "重试缓存" : failed ? "重新下载" : "立即下载";
        el("core-install").classList.toggle("sb-primary", missing);
        el("core-check").hidden = missing;
        el("core-upgrade").hidden = !upgrade || busy;
        // Never substitute a different release while the user is deciding.
        if (approval && (approval.from !== version || approval.to !== latest || busy)) {
            coreView(null);
            if (corePanel.open) el("core-close").focus({preventScroll:true});
            if (!busy && !failed) coreError("版本信息已变化，请核对后再操作。");
        }
    }

    el("core-prompt").onclick = () => {
        if (el("core-prompt").dataset.alert === "update") askUpgrade();
        else openCore();
    };

    async function coreAction(action, target) {
        if (!core || !saved || pending || coreBusy()) return;
        const payload = {action};
        if (action === "core_upgrade") {
            if (!newerCore(core.version, target) || target !== core.latest) return;
            payload.version = target;
            el("core-status").textContent = "正在提交升级请求…";
            el("core-upgrade").hidden = true;
        }
        ++generation;
        clearTimeout(timer);
        pending = true;
        controls();
        coreError("");
        if (action === "core_check") el("core-check").textContent = "检查中…";
        try {
            const result = await request(payload);
            if (result.core) showCore(result.core, saved.enabled);
        } catch (error) {
            if (core) showCore(core, saved.enabled);
            coreError(error.message);
        } finally {
            pending = false;
            controls();
            schedule(500);
        }
    }

    el("core-upgrade").onclick = askUpgrade;
    for (const key of ["install", "check"])
        el("core-" + key).onclick = () => coreAction("core_" + key);

    // Database checks do not change the profile revision. Refresh their status
    // on every poll without replacing open node or region drafts.
    function databaseStatus(db, message, alert = "info") {
        const text = el(db + "-status");
        if (text.textContent !== message) text.textContent = message;
        text.dataset.alert = alert;
        text.hidden = !message;
    }

    function showDatabase(db, info) {
        const states = {
            idle:"", updating:"正在检查更新…", waiting:"等待路由器校时",
            current:"已是最新版本", updated:"已更新"
        };
        const errors = {
            clock:"路由器尚未校时", download:"下载失败，请检查网络", verify:"数据校验失败",
            convert:"地区规则转换失败", storage:"请检查 JFFS 空间和写入权限",
            install:"安装失败", check:"规则检查失败", interrupted:"更新中断"
        };
        if (info.state === "updating") updating.add(db);
        else updating.delete(db);
        el(db + "-version").textContent = info.version + (info.source === "jffs" ? " · 本地更新" : " · 固件内置");
        el(db + "-time").hidden = !info.checked;
        el(db + "-time").textContent = info.checked > 0 ? "上次检查 " +
            new Date(info.checked * 1000).toLocaleString("zh-CN", {hour12:false}) : "";
        if (info.state === "failed") databaseStatus(db, (errors[info.error] || "更新失败") + "，继续使用原库。", "error");
        else databaseStatus(db, states[info.state] || "", info.state === "current" || info.state === "updated" ? "success" : "info");
    }

    // Never bind a LAN address to a profile or freeze it with an open draft.
    function syncLan(ip) {
        const address = ip && ip !== "0.0.0.0" ? ip : "";
        if (address !== lanAddress && draft && draft.server && draft.server.scope === "lan") {
            closeShare();
            serverNotice("局域网地址已变化，请重新分享。");
        }
        lanAddress = address;
        for (const output of [el("lan"), srv("lan")]) {
            const text = address || "等待局域网连接";
            if (output.textContent !== text) output.textContent = text;
        }
    }

    let livePaths = [];
    function showPathHints() {
        for (const select of el("backups").querySelectorAll("select")) {
            const path = livePaths.find(p => p.id === Number(select.dataset.id));
            const hint = select.parentNode.querySelector("span");
            if (!hint) continue;
            hint.textContent = path && path.failures >= 3 && path.spare_available !== 1 ? "线路不可用" :
                path && path.using ? "已切换至 #" + path.backup + (path.spare_udp === 0 ? " · UDP 暂无响应" : "") :
                path && path.udp === 0 ? "UDP 暂无响应" : path ? "备用 #" + path.backup : "";
            hint.hidden = !hint.textContent;
        }
    }

    function showStatus(data) {
        el("geo").hidden = !data.geo;
        el("update-all").hidden = !data.geo && !data.feeds;
        showDatabase("geo", data.geo || {state:"idle", version:"DB-IP Country Lite"});
        el("feeds").hidden = !data.feeds;
        if (data.feeds) showDatabase("feeds", data.feeds);
        else updating.delete("feeds");
        active = !!data.running;
        const state = el("state");
        showCore(data.core, data.enabled, data.version);
        el("failed").hidden = !data.failed || !!(core && !core.version);
        state.dataset.state = data.failed ? "error" : active ? "running" : "stopped";
        state.textContent = data.failed ? "启动失败" : active ? "运行中" : data.enabled ? "等待启动" : "已停用";
        const node = data.outbound;
        const strategy = data.routing && data.routing.enabled ? "地区分流" : "全局代理";
        el("active").textContent = node ?
            strategy + " · 主节点 " + label(node) : active ? "没有可读取的节点配置" : "请先配置节点";
        const paths = active ? data.paths || [] : [];
        const switched = paths.filter(p => p.using);
        const unavailable = paths.filter(p => p.failures >= 3 && p.spare_available !== 1);
        if (unavailable.length) {
            el("active").textContent = strategy + " · " + unavailable.length + " 条线路暂不可用";
        } else if (switched.length) {
            const primary = switched.find(p => p.id === data.active);
            const spare = primary && data.nodes.find(n => n.id === primary.backup);
            el("active").textContent = strategy + " · " + (spare ? "备用 " + label(spare.outbound) :
                switched.length + " 条线路已切换备用");
        }
        livePaths = paths;
        showPathHints();
        el("active").title = el("active").textContent;
        syncLan(data.lan_ip);
        el("mode-value").textContent = modes[data.mode] || modes.both;
        el("route-value").textContent = strategy;
        el("dns-value").textContent = data.unreadable && data.enabled ? "暂停解析" :
            data.enabled ? (active ? ({proxy:"经主节点", direct:"直连 DoH"}[(data.routing || {}).dns] ||
                ((data.routing && (data.routing.enabled || (data.routing.custom || []).some(r => /[a-z]/i.test(r.value) && !r.value.includes(":")))) ?
                    "智能分流" : "经主节点")) : "等待代理") : active ? "切换中" : "直连 DoH";
        el("access-empty").hidden = !!node;
    }

    // Both hops use identical protocol validation and isolated secret state.
    for (const child of el("fields").children) {
        const clone = child.cloneNode(true);
        for (const item of [clone, ...clone.querySelectorAll("[id]")]) {
            if (item.id) item.id = item.id.replace(/^sb-/, "sb-relay-");
        }
        el("relay-fields").appendChild(clone);
    }

    function sameValue(a, b) {
        if (a === b) return true;
        if (!a || !b || typeof a !== "object" || typeof b !== "object" || Array.isArray(a) !== Array.isArray(b)) return false;
        return Object.keys(a).length === Object.keys(b).length &&
            Object.keys(a).every(k => Object.prototype.hasOwnProperty.call(b, k) && sameValue(a[k], b[k]));
    }

    const editableType = t => t === "vless" || t === "hysteria2";
    const editablePair = item => editableType(item.outbound.type) && (!item.relay || editableType(item.relay.type));

    function sameEndpoint(a, b) {
        return !!a && !!b && ["type", "server", "server_port", "server_ports", "username", "tls", "transport", "obfs", "bt10_cert_sha256"]
            .every(key => sameValue(a[key], b[key]));
    }

    const listFields = s => s.split(/[,，]/).map(v => v.trim());
    const joinFields = list => Array.isArray(list) ? list.join(", ") : list || "";
    const headerValues = o => o.transport && o.transport.headers || {};
    const hasMaskedSecret = o => o.password === mask || o.uuid === mask ||
        (o.obfs && o.obfs.password === mask) || Object.values(headerValues(o)).includes(mask);

    function editor(prefix, target) {
        const el = name => document.getElementById("sb-" + prefix + name);
        const val = name => el(name).value.trim();
        const original = () => selectedNode() && selectedNode()[target];
        const hyOptions = ["up-mbps", "down-mbps", "bbr-profile", "initial-packet-size", "max-concurrent-streams",
            "keep-alive-period", "stream-receive-window", "connection-receive-window",
            "disable-path-mtu-discovery", "disable-chrome-parrot", "brutal-debug"];
        const tlsOptions = ["min-version", "max-version", "disable-sni", "handshake-timeout", "cipher-suites", "curve-preferences"];
        const muxOptions = ["max-connections", "min-streams", "max-streams", "padding"];
        const httpOptions = ["max-early-data", "early-data-header-name", "service-name", "idle-timeout", "ping-timeout", "permit-without-stream"];
        const key = name => name.replace(/-/g, "_");
        let keepSecret = false, keepObfs = false, loaded = {};

        function row(name, visible, required) {
            el(name + "-row").hidden = !visible;
            el(name).disabled = !visible;
            el(name).required = !!visible && !!required;
        }

        function adjust() {
            const hy = val("type") === "hysteria2", tr = hy ? "" : val("transport");
            const quic = hy || tr === "quic", grpc = tr === "grpc", http = tr === "http";
            const path = ["ws","http","httpupgrade"].includes(tr);
            const hops = hy && !!val("server-ports"), gecko = hy && val("obfs") === "gecko";
            row("transport", !hy);
            el("hy-transport").hidden = !hy;
            row("path", path);
            row("host", path);
            el("host").placeholder = http ? "多个主机用逗号分隔" : "默认使用服务器地址";
            row("headers", path);
            row("max-early-data", tr === "ws");
            row("early-data-header-name", tr === "ws");
            row("http-method", http);
            row("service-name", grpc);
            row("idle-timeout", grpc || http);
            row("ping-timeout", grpc || http);
            row("permit-without-stream", grpc);
            row("server-ports", hy);
            el("server-port").required = !hops;
            el("server-port").placeholder = hops ? "默认取首个跳跃端口" : "1 – 65535";
            row("hop-interval", hops);
            row("hop-interval-max", hops);
            row("obfs", hy);
            row("obfs-password", hy && !!val("obfs"));
            row("min-packet-size", gecko);
            row("max-packet-size", gecko);
            row("quic-idle-timeout", hy);
            for (const name of hyOptions) row(name, hy);

            if (quic) el("tls").value = "tls";
            el("quic-note").hidden = tr !== "quic";
            const tls = val("tls") !== "off", reality = val("tls") === "reality";
            row("tls", !hy);
            for (const opt of el("tls").options) opt.disabled = quic && opt.value !== "tls";
            row("sni", tls, reality);
            row("alpn-preset", tls);
            row("alpn", tls && val("alpn-preset") === "custom", true);
            const auto = quic ? "h3" : grpc || http ? "h2" : path ? "http/1.1" : "";
            el("alpn-preset").options[0].textContent = auto ? "自动 · " + auto : "自动协商";
            el("alpn-note").hidden = !tls || !auto || !val("alpn-preset");
            el("alpn-note").textContent = "此传输通常使用 " + auto + "。自定义协商顺序需与服务端一致。";
            el("tls-extra").hidden = !tls;
            for (const name of tlsOptions) row(name, tls && !(name === "disable-sni" && reality));
            for (const opt of el("max-version").options) opt.disabled = quic && !!opt.value && opt.value !== "1.3";
            row("pin", tls && !reality);
            row("cert-hash", tls && !reality && !!val("cert-hash"));
            row("fp", tls && !quic, reality);
            row("key", reality, true);
            row("sid", reality);
            if (reality && !val("fp")) el("fp").value = "chrome";
            row("flow", tr === "tcp" && tls);
            const vision = !el("flow").disabled && !!val("flow");
            row("mux", !hy && !vision);
            row("tcp-fast-open", !quic);
            for (const name of muxOptions) row(name, !hy && !vision && !!val("mux"));
            row("packet-encoding", !hy);
            el("network-label").textContent = hy ? "QUIC 与拥塞控制" : vision ? "UDP 封装" : "UDP 封装与多路复用";
            el("network-note").hidden = val("network") !== "udp";
            el("secret-title").textContent = hy ? "密码" : "UUID";
            el("secret-hint").textContent = hy ? "也支持 用户名:密码" : "";
            const same = mayReuse();
            el("secret").required = !same;
            el("secret").placeholder = same ? "留空沿用已保存的凭据" : "";
            const reusableObfs = same && keepObfs;
            el("obfs-password").required = !el("obfs-password").disabled && !reusableObfs;
            el("obfs-password").placeholder = reusableObfs ? "留空沿用混淆密码" : "";
            el("reenter").hidden = !keepSecret || same || !!el("secret").value;
        }

        function fill(o, fromRouter) {
            if (!editableType(o.type)) o = {};
            loaded = o;
            el("import-note").textContent = importNotes.get(o) || "";
            el("import-note").hidden = !el("import-note").textContent;
            const tls = o.tls || {}, tr = o.transport || {}, reality = tls.reality || {};
            const mux = o.multiplex || {}, obfs = o.obfs || {}, headers = headerValues(o);
            const secret = o.password || o.uuid || "";
            keepSecret = fromRouter && secret === mask;
            keepObfs = fromRouter && obfs.password === mask;
            const alpn = (tls.alpn || []).join(",");
            const preset = Array.from(el("alpn-preset").options).find(x => x.value !== "custom" && x.value === alpn);
            const host = tr.type === "ws" && typeof headers.Host === "string";
            const lines = [];
            for (const name of Object.keys(headers)) {
                if (host && name === "Host") continue;
                for (const v of [].concat(headers[name])) lines.push(name + ": " + v);
            }
            const values = {
                type:o.type || "vless", tag:o.tag, server:o.server, "server-port":o.server_port, secret:keepSecret ? "" : secret,
                transport:tr.type || "tcp", path:tr.path, host:host ? headers.Host : joinFields(tr.host),
                headers:lines.join("\n"), "http-method":tr.method, flow:o.flow, network:joinFields(o.network),
                "packet-encoding":o.packet_encoding === undefined ? "auto" : o.packet_encoding,
                "tcp-fast-open":o.tcp_fast_open,
                mux:mux.enabled ? mux.protocol || "h2mux" : "",
                "server-ports":(o.server_ports || []).map(range => range.replace(":", "-")).join(", "),
                "hop-interval":o.hop_interval, "hop-interval-max":o.hop_interval_max,
                "quic-idle-timeout":o.idle_timeout, obfs:obfs.type, "obfs-password":keepObfs ? "" : obfs.password,
                "min-packet-size":obfs.min_packet_size, "max-packet-size":obfs.max_packet_size,
                tls:!tls.enabled ? "off" : reality.enabled ? "reality" : "tls",
                sni:tls.server_name, "alpn-preset":preset ? preset.value : "custom", alpn:joinFields(tls.alpn),
                fp:tls.utls && tls.utls.enabled && tls.utls.fingerprint,
                key:reality.public_key, sid:reality.short_id,
                pin:tls.certificate_public_key_sha256 && tls.certificate_public_key_sha256[0],
                "cert-hash":o.bt10_cert_sha256
            };
            for (const [fields, source] of [[hyOptions,o], [tlsOptions,tls], [muxOptions,mux], [httpOptions,tr]])
                for (const name of fields) values[name] = source[key(name)];
            for (const [name, v] of Object.entries(values)) {
                if (el(name).type === "checkbox") el(name).checked = !!v;
                else el(name).value = v == null ? "" : Array.isArray(v) ? joinFields(v) : v;
            }
            el("pin").readOnly = !!o.bt10_cert_sha256;
            el("advanced").open = el("tls-extra").open = false;
        }

        // Read only currently applicable options. Preserve explicit zero, false and
        // single-element arrays when a node is edited without changing those fields.
        function collect(dest, fields, source = {}) {
            for (const name of fields) {
                const input = el(name), value = val(name), k = key(name);
                if (input.disabled) continue;
                if (input.type === "checkbox") {
                    if (input.checked || source[k] === false) dest[k] = input.checked;
                } else if (value) {
                    if (input.type === "number" || (name.endsWith("-window") && /^\d+$/.test(value))) dest[k] = Number(value);
                    else if (name === "cipher-suites" || name === "curve-preferences") dest[k] = listFields(value);
                    else dest[k] = value;
                }
            }
        }

        function transport(type, strict) {
            const tr = {type}, old = loaded.transport || {};
            collect(tr, httpOptions, old);
            if (!el("http-method").disabled && val("http-method")) tr.method = val("http-method");
            if (type === "grpc" && (el("service-name").value || old.service_name === ""))
                tr.service_name = el("service-name").value;
            if (el("path").disabled) return tr;
            if (el("path").value || old.path === "") tr.path = el("path").value;
            const headers = Object.create(null), host = el("host").value;
            if (host) {
                if (type === "ws") headers.Host = host;
                else tr.host = type === "http" ? listFields(host) : host;
            }
            for (const line of el("headers").value.split("\n")) {
                if (!line.trim()) continue;
                const split = line.indexOf(":"), name = line.slice(0, split).trim();
                const value = line.slice(split + 1).replace(/^ /, "");
                if (strict) {
                    requireValue(split > 0 && name && !/^(?:__proto__|prototype|constructor)$/i.test(name), "每行请求头请填写“名称: 值”。");
                    requireValue(!host || name.toLowerCase() !== "host", "请勿重复填写 Host 和同名请求头。");
                }
                if (headers[name] !== undefined) headers[name] = [].concat(headers[name], value);
                else headers[name] = Array.isArray(headerValues(loaded)[name]) ? [value] : value;
            }
            if (Object.keys(headers).length) tr.headers = headers;
            return tr;
        }

        function outbound(strict = false) {
            const t = val("type"), o = {type:t, server:val("server"), server_port:Number(val("server-port"))};
            if (el("tag").value) o.tag = el("tag").value;
            if (val("network")) o.network = val("network");
            if (t === "vless") {
                collect(o, ["tcp-fast-open"], loaded);
                if (!el("flow").disabled && val("flow")) o.flow = val("flow");
                if (val("packet-encoding") !== "auto") o.packet_encoding = val("packet-encoding");
                if (!el("mux").disabled && val("mux")) {
                    o.multiplex = {enabled:true, protocol:val("mux")};
                    collect(o.multiplex, muxOptions, loaded.multiplex);
                }
                if (val("transport") !== "tcp") o.transport = transport(val("transport"), strict);
            } else {
                collect(o, hyOptions, loaded);
                if (val("quic-idle-timeout")) o.idle_timeout = val("quic-idle-timeout");
                if (val("server-ports")) {
                    o.server_ports = listFields(val("server-ports")).map(range => {
                        const pair = range.match(/^(\d+)(?:\s*[:-]\s*(\d+))?$/);
                        return pair ? pair[1] + ":" + (pair[2] || pair[1]) : range;
                    });
                    if (!val("server-port")) o.server_port = Number(o.server_ports[0].split(":")[0]);
                    collect(o, ["hop-interval","hop-interval-max"]);
                }
                if (val("obfs")) {
                    o.obfs = {type:val("obfs"), password:el("obfs-password").value || (keepObfs ? mask : "")};
                    collect(o.obfs, ["min-packet-size","max-packet-size"]);
                }
            }
            if (!el("sni").disabled) {
                const tls = o.tls = {enabled:true};
                collect(tls, tlsOptions, loaded.tls);
                if (val("sni")) tls.server_name = val("sni");
                if (!el("pin").disabled && val("pin")) tls.certificate_public_key_sha256 = [val("pin")];
                if (!el("cert-hash").disabled && val("cert-hash")) o.bt10_cert_sha256 = val("cert-hash");
                const preset = val("alpn-preset");
                if (preset) tls.alpn = listFields(preset === "custom" ? val("alpn") : preset);
                if (!el("fp").disabled && val("fp")) tls.utls = {enabled:true, fingerprint:val("fp")};
                if (val("tls") === "reality") {
                    tls.reality = {enabled:true, public_key:val("key")};
                    if (val("sid") || (loaded.tls && loaded.tls.reality && loaded.tls.reality.short_id === ""))
                        tls.reality.short_id = val("sid");
                }
            }
            return o;
        }

        function mayReuse() {
            return keepSecret && sameEndpoint(outbound(), original());
        }

        function node() {
            const o = outbound(true), secret = el("secret").value;
            requireValue(!val("pin") || (o.tls && !o.tls.reality), "此节点已固定证书公钥，请保留 TLS 或重新导入节点。");
            requireValue(o.server && editableType(o.type), "请填写服务器地址并检查协议。");
            requireValue(secret !== mask && (!o.obfs || el("obfs-password").value !== mask), "请填写真实凭据。沿用已保存的密码时请留空。");
            o[o.type === "vless" ? "uuid" : "password"] = secret || mask;
            requireValue(!hasMaskedSecret(o) || mayReuse(), "连接信息已更改，请重新输入节点凭据、混淆密码及已隐藏的请求头。");
            return validateNode(o, true);
        }

        function changeType(input) {
            if (input === el("transport") && val("transport") === "quic" && val("max-version"))
                el("max-version").value = "1.3";
            if (input === el("type")) {
                fill({type:val("type"), tag:val("tag"), server:val("server"), server_port:val("server-port")}, false);
            }
        }
        return {fill, adjust, node, outbound, changeType, mayReuse, target};
    }

    const exit = editor("", "outbound"), relay = editor("relay-", "relay");
    const chained = () => !el("relay-tools").hidden;
    const label = (node, fallback) => node.tag || node.server || fallback;
    const relaySource = el("relay-source");
    const pickedRelay = () => relaySource.value && saved.nodes.find(item => String(item.id) === relaySource.value);

    function setRelay(enabled) {
        el("relay-tools").hidden = !enabled;
        el("add-relay").hidden = enabled;
        relaySource.value = "";
        const choices = el("relay-saved");
        choices.replaceChildren();
        el("relay-picker").hidden = relaySource.disabled = !enabled || !saved.nodes.length;
        if (relaySource.disabled) return;
        for (const {id, outbound, relay} of saved.nodes) {
            const option = new Option("", String(id));
            option.dataset.name = "#" + id + " · " + (outbound.tag ? outbound.tag + " · " : "") +
                outbound.server + ":" + outbound.server_port;
            if (id === editing) option.dataset.block = "当前出口";
            else if (relay) option.dataset.block = "已使用中转";
            else if (!editableType(outbound.type)) option.dataset.block = "不支持此协议";
            choices.append(option);
        }
    }

    function adjustRelay(outbound) {
        const selected = pickedRelay();
        el("relay-fields").hidden = el("relay-fields").disabled = !chained() || !!selected;
        let error = "";
        for (const option of el("relay-saved").children) {
            const item = saved.nodes.find(node => String(node.id) === option.value);
            let reason = option.dataset.block;
            if (!reason) {
                try { checkHops(outbound, item.outbound); }
                catch (e) { reason = e instanceof TypeError ? "请检查出口地址" : e.message; }
            }
            option.disabled = !!reason;
            const text = option.dataset.name + (reason ? "（" + reason + "）" : "");
            if (option.text !== text) option.text = text;
            if (option.selected && reason) error = reason;
        }
        relaySource.setCustomValidity(error);
        const note = el("relay-note");
        note.dataset.alert = error ? "error" : "";
        const text = error || (!chained() ? "可选择已有节点，或单独填写中转配置。" :
            selected ? "保存时复制该节点的配置。之后修改或删除原节点，不会影响这条中转。" :
            "路由器先连接中转节点，再连接出口节点。使用 UDP 时请确认两端均支持。");
        if (note.textContent !== text) note.textContent = text;
        return selected ? selected.outbound : relay.outbound();
    }

    function adjust() {
        exit.adjust();
        relay.adjust();
        const outbound = exit.outbound(), via = adjustRelay(outbound);
        el("via").hidden = !chained();
        el("via").textContent = label(via, "中转节点");
        el("exit").textContent = label(outbound, "出口节点");
        const changedRelay = chained() && (relaySource.value || !sameEndpoint(via, selectedNode() && selectedNode().relay));
        const prompt = changedRelay && exit.mayReuse() && !el("secret").value;
        el("reenter").textContent = prompt ?
            "添加或更换中转后，请重新输入出口凭据或重新导入完整的出口节点。" :
            "连接信息已更改，请重新输入凭据。";
        if (prompt) el("reenter").hidden = false;
        controls();
    }

    function profile(action) {
        const o = exit.node();
        const enabled = saved.active && editing !== saved.active ? saved.enabled : el("enable").checked;
        const payload = {action, id:editing, enabled, mode:saved.mode, port:saved.port, outbound:o};
        if (chained()) {
            // Only the server resolves the relay's secrets against this catalogue revision.
            const source = pickedRelay(), via = source ? source.outbound : relay.node();
            if (source) payload.relay_id = source.id;
            else payload.relay = via;
            checkHops(o, via);
            requireValue((!source && sameEndpoint(via, selectedNode() && selectedNode().relay)) || !hasMaskedSecret(o),
                "请重新输入出口凭据，或重新导入完整的出口节点。");
        }
        return payload;
    }

    async function request(body, timeoutMs = 20000) {
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), timeoutMs);
        const opts = {headers:{"X-BT10-SingBox":"1"}, cache:"no-store",
            credentials:"same-origin", redirect:"error", signal:controller.signal};
        if (body) {
            if (body.action !== "result" && !body.action.startsWith("srv_") &&
                !body.action.startsWith("core_") && body.revision === undefined &&
                saved && Number.isInteger(saved.revision)) {
                body.revision = saved.revision;
            }
            opts.method = "POST";
            opts.headers["Content-Type"] = "application/json";
            opts.body = JSON.stringify(body);
            requireValue(new TextEncoder().encode(opts.body).length <= 32768, "配置超过 32 KiB，请精简节点参数或规则。");
        }
        let result;
        try {
            const response = await fetch("/singbox.cgi", opts);
            result = await response.json();
            if (!response.ok && !result.error) throw new Error();
        } catch (_) {
            throw new Error("无法连接路由器，请检查网络或重新登录管理页面。");
        } finally {
            clearTimeout(timeout);
        }
        const messages = {
            "Core update busy":"主程序正在更新，请稍后重试。",
            "Invalid core update":"主程序更新请求无效，请重新检查更新。",
            "Core update unavailable":"暂时无法更新主程序，请稍后重试。",
            "Check for a new version first":"版本信息已变化，请重新检查更新。",
            "Install sing-box first":"请先在页面顶部安装 sing-box 主程序。",
            "Invalid public certificate":"无法解析公开证书，请选择单个 PEM 证书。",
            "Cannot bootstrap proxy endpoint":"无法通过本机 AdGuard 解析节点或中转地址，未更改原设置。请检查域名或填写可用的 IP。",
            "First hop uses a reserved DNS port":"首跳不能使用路由器保留的 DNS 端口 53 或 853，请更换节点或中转端口。",
            "Incompatible backup":"备用节点不能与原节点使用同一服务器和端口，也要支持原节点的网络类型。",
            "Active outbound must support TCP for AdGuard Home":"主节点必须支持 TCP，才能连接 AdGuard Home 上游 DoH。",
            "Only VLESS and Hysteria 2 are supported for new or edited nodes":"请检查 VLESS 或 Hysteria 2 的协议参数。",
            "Only SOCKS5 is supported":"SOCKS 节点和中转仅支持 SOCKS5，以免上游域名解析循环。",
            "LAN address unavailable":"路由器尚未获取局域网地址，请稍后重试。",
            "Invalid server settings":"请检查名称、地址、端口、握手域名或 WebSocket 路径。",
            "Invalid server request":"服务端请求无效，请重新读取。",
            "Server limit reached":"最多可保存 8 个服务端。",
            "Server not found":"找不到该服务端，请重新读取。",
            "Server port already in use":"监听端口已被使用，请换一个端口。",
            "Confirm WAN access":"请重新确认是否开放公网入口。",
            "Server key generation failed":"凭据生成失败，请检查路由器时间和存储空间。",
            "Server configuration check failed":"配置检查失败，请检查协议、端口和地址。",
            "Server profile unreadable":"无法读取服务端配置，请检查 JFFS。",
            "Could not save server settings":"无法保存服务端配置，请检查 JFFS 剩余空间。",
            "Server changed, reload first":"服务端已在其他页面修改，请取消编辑后重试。",
            "Server command failed":"操作失败，请检查服务端状态和系统日志。",
            "Service notification failed":"服务通知失败，请检查运行状态后重试。",
            "Configuration changed, reload first":"配置已在其他页面更新。请保留需要的修改，刷新页面后重试。",
            "Node not found":"找不到该节点，请刷新页面。",
            "Node limit reached":"最多可保存 32 个节点。",
            "Node is used by routing":"已保存的流量策略仍引用该节点，请先修改策略。",
            "Switch to another node first":"请先切换主节点。",
            "Stop the proxy first":"请先停用代理。",
            "Invalid region or target":"地区或出口无效，请检查分流规则。",
            "Invalid device list":"请检查设备 MAC 地址，最多可关闭 64 台设备。",
            "Invalid custom rule":"请检查自定义域名和 IP 段，最多可设置 64 条规则。",
            "Invalid DNS provider":"请检查 DNS 服务商的域名、固定公网 IP 和路径。每组可设置 1 至 3 个不同的地址。",
            "Invalid node or action":"节点或操作无效，请检查配置。",
            "Profile is unreadable":"无法读取已保存的配置，请检查 JFFS。",
            "No saved node to share":"没有可分享的已保存节点，请重新读取。",
            "Test result expired":"测试结果已过期，请重新测试。",
            "Test already running":"正在测试连接，请稍后重试。",
            "Connection test failed":"连接失败，请检查出口、中转、DNS 和网络状态。",
            "Connection test timed out":"连接超时，请检查节点和网络状态。",
            "Re-enter outbound credentials after changing the relay":"中转节点已更改，请重新输入出口节点的凭据。",
            "Invalid relay selection":"请选择其他未使用中转的独立节点。",
            "Relay and outbound must differ":"中转节点和出口节点不能相同。",
            "QUIC requires a UDP-capable relay":"Hysteria 2 和 VLESS QUIC 需要支持 UDP 的中转。",
            "Relay must support TCP":"请使用支持 TCP 的中转节点。",
            "Invalid node, mode, port or unsupported option":"请检查节点、代理模式和端口，或移除不支持的选项。",
            "Re-enter credentials after changing the node or TLS settings":"节点或 TLS 设置已更改，请重新输入凭据。",
            "Service busy or runtime directory unavailable":"服务正忙或运行目录不可用，请稍后重试。",
            "Save a node first":"请先保存节点。",
            "Port is used by router management":"此端口已用于路由器管理，请换一个端口。",
            "sing-box check failed. Verify node and TLS settings":"配置检查失败，请核对节点信息和 TLS 设置。",
            "Could not save profile to JFFS":"配置无法写入 JFFS，请检查剩余空间。"
        };
        // Older firmware only returned the error string. The write succeeded
        // in either case, so finish the edit and read back the committed state.
        if (body && result && result.error === "Saved, service notification failed")
            return {...result, notifyFailed:true};
        // Another administrator or the daily timer may have started the same job.
        if (body && (body.action === "geo_update" || body.action === "feeds_update") && result && result.error === "Update in progress") return;
        requireValue(result && result.ok, result && (messages[result.error] || result.error) || "请求失败，请检查配置。");
        return result;
    }

    function notificationWarning(result, server) {
        const text = "配置已保存，但服务通知失败，新配置可能尚未生效。";
        if (server) serverNotice(text, true);
        else notice(text, true, !saved);
        // Pin the notification to this commit, even if a later poll sees a
        // different revision. Never re-send the node, credentials or edit.
        const revision = server ? result.srv_revision : result.revision;
        if (!Number.isInteger(revision)) return;
        const retry = element("button", "", "重试应用");
        retry.type = "button";
        retry.id = server ? "sb-srv-notify" : "sb-notify";
        retry.onclick = () => server ?
            serverSend("notify", {srv_revision:revision}, "已重新发送服务请求。") :
            send("notify", {revision});
        (server ? srv("message") : el("message")).append(retry);
    }

    // The edited node can differ from the primary and the fixed regional exits.
    function selectedNode() {
        return saved && saved.nodes.find(item => item.id === editing);
    }

    function element(tag, className, text) {
        const item = document.createElement(tag);
        if (className) item.className = className;
        if (text) item.textContent = text;
        return item;
    }

    // Only visible rows participate. Drop selections when a row is filtered
    // out, deleted or replaced by another revision, including on select-all.
    const batchBars = [];
    function batchBar(id, {list, actions, extra, run, disabled = () => false}) {
        const bar = el(id), rows = el(list), selected = new Set();
        const label = element("label", ""), count = element("output", "");
        bar.className = "sb-batch";
        const all = checkbox("全选当前列表");
        all.id = "sb-" + id + "-all";
        label.append(all, "全选");
        bar.append(label, count);
        const tools = element("div", "sb-batch-tools");
        if (extra) tools.append(extra);
        const buttons = new Map();
        let running = null;
        for (const [key, text] of actions) {
            const button = element("button", "", text);
            button.type = "button";
            button.id = "sb-" + id + "-" + key;
            button.dataset.batchAction = key;
            button.onclick = () => {
                if (running && running.key === key) return running.stop();
                sync();
                if (!button.disabled && selected.size) run(key, Array.from(selected));
            };
            tools.append(button);
            buttons.set(key, button);
        }
        bar.append(tools);

        function checkbox(name) {
            const box = element("input", "sb-select-check");
            box.type = "checkbox";
            box.setAttribute("aria-label", name);
            box.autocomplete = "off";
            for (const type of ["input", "change"]) box.addEventListener(type, event => event.stopPropagation());
            return box;
        }

        function check(key, name) {
            const box = checkbox("选择 · " + name);
            box.value = String(key);
            box.checked = selected.has(box.value);
            box.onchange = () => {
                if (box.checked) selected.add(box.value);
                else selected.delete(box.value);
                sync();
            };
            return box;
        }

        function visible() {
            return Array.from(rows.querySelectorAll(".sb-select-check")).filter(box =>
                !rows.contains(box.closest("[hidden]")));
        }

        function sync() {
            const boxes = visible(), locked = disabled() || !!running;
            const keys = new Set(boxes.map(box => box.value));
            for (const key of selected) if (!keys.has(key)) selected.delete(key);
            bar.hidden = !boxes.length && !running;
            for (const box of rows.querySelectorAll(".sb-select-check")) {
                box.checked = selected.has(box.value);
                box.disabled = locked;
            }
            all.checked = !!boxes.length && selected.size === boxes.length;
            all.indeterminate = !!selected.size && !all.checked;
            all.disabled = !boxes.length || locked;
            const summary = running ? running.progress : "已选 " + selected.size;
            if (summary !== count.textContent) count.textContent = summary;
            if (extra) extra.disabled = locked || !selected.size;
            for (const [key, text] of actions) {
                const button = buttons.get(key);
                const cancel = running && running.key === key;
                button.disabled = cancel ? running.stopping : locked || !selected.size;
                button.textContent = cancel ? running.stopping ? "停止中…" : "停止测试" : text;
            }
        }
        all.onchange = () => {
            selected.clear();
            if (all.checked) for (const box of visible()) selected.add(box.value);
            sync();
        };
        const api = {
            check, sync,
            clear() { selected.clear(); sync(); },
            task(job) { running = job; sync(); }
        };
        batchBars.push(api);
        return api;
    }

    const nodeBatch = batchBar("node-batch", {
        list:"nodes", actions:[["test","批量测试"],["delete","批量删除"]],
        disabled:() => !!probe || pending || !saved || dirtyClient(),
        run(key, ids) {
            const targets = ids.map(Number);
            if (key === "test") testNodes(targets);
            else deleteNodes(targets);
        }
    });

    // The saved row, not the form, is authoritative for quick actions.
    function storedPayload(id, action) {
        const item = saved.nodes.find(row => row.id === id);
        requireValue(item, "节点已变化，请重新读取。");
        return {action, id, mode:saved.mode, port:saved.port, enabled:saved.enabled,
            outbound:item.outbound, relay:item.relay || undefined};
    }

    function filterNodes() {
        const query = val("search").toLowerCase();
        let hits = 0;
        for (const row of el("nodes").children) {
            const info = row.querySelector(".sb-node-info");
            row.hidden = !!query && !(info.title + " " + row.dataset.id).toLowerCase().includes(query);
            if (!row.hidden) hits++;
        }
        nodeBatch.sync();
        el("no-match").hidden = hits > 0 || !saved || !saved.nodes.length;
        el("count").textContent = query ? hits + " 个匹配" : (saved ? saved.nodes.length : 0) + " / 32";
    }
    el("search").oninput = filterNodes;
    el("clear-search").onclick = () => {
        el("search").value = "";
        filterNodes();
        el("search").focus();
    };

    const symbols = {
        up:"M12 20V4m-7 7 7-7 7 7",
        down:"M12 4v16m-7-7 7 7 7-7",
        edit:"M15 5l4 4M4 16 17 3l4 4L8 20l-5 1 1-5ZM13 21h8",
        share:"M8 11l8-5M8 13l8 5M8 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0M22 5a3 3 0 1 1-6 0 3 3 0 1 1 6 0M22 19a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
        delete:"M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7",
        reset:"M14 14a6 6 0 1 0-4-4L3 17v4h4v-3h3v-3l2-2M16 7h.1",
        test:"M2 12h5l3-8 4 16 3-8h5"
    };
    function rowAction(action, caption, name) {
        const b = element("button", "");
        b.type = "button";
        b.dataset.action = action;
        b.setAttribute("aria-label", caption + " · " + name);
        if (symbols[action]) {
            const icon = document.createElementNS("http://www.w3.org/2000/svg","svg");
            icon.setAttribute("viewBox","0 0 24 24");
            icon.setAttribute("aria-hidden","true");
            const path = document.createElementNS(icon.namespaceURI,"path");
            path.setAttribute("d",symbols[action]);
            icon.append(path);
            b.append(icon);
            b.title = caption;
        }
        b.append(element("span", "", caption));
        return b;
    }

    // Only show saved regional assignments, never drafts or live connection claims.
    function fixedDestinations(id) {
        const {enabled, rules, fallback} = saved.routing;
        const custom = (saved.routing.custom || []).some(rule => rule.target === id);
        if (!enabled) return custom ? ["自定义规则"] : [];
        const places = rules.filter(rule => rule.target === id).map(rule => regionName(rule.country));
        if (custom) places.push("自定义规则");
        if (fallback === id) places.push("其他地区及未知地址");
        return places;
    }

    function nodeList() {
        const list = el("nodes"), scroll = list.scrollTop;
        list.textContent = "";
        el("empty").hidden = !!saved.nodes.length;
        el("node-roles").hidden = !saved.nodes.length || !saved.routing.enabled;
        el("find").hidden = !saved.nodes.length;
        if (el("find").hidden) el("search").value = "";
        for (const {id, outbound, relay} of saved.nodes) {
            const current = id === saved.active;
            const row = element("div", "sb-node");
            row.dataset.id = id;
            row.setAttribute("aria-current", String(current));
            row.setAttribute("role", "listitem");
            const name = label(outbound);
            const title = element("div", "sb-line");
            title.append(element("strong", "", name), element("span", "sb-node-id", "#" + id));

            const server = outbound.server.includes(":") ? "[" + outbound.server + "]" : outbound.server;
            const detail = outbound.type.toUpperCase() + " · " + server + ":" + outbound.server_port +
                (relay ? " · 经 " + label(relay) + " 中转" : "");
            const info = element("div", "sb-node-info");
            info.title = name + "\n" + detail;
            const places = fixedDestinations(id);
            if (places.length) {
                const summary = places.length === 1 ? places[0] : places[0] + "等 " + places.length + " 项";
                const badge = element("span", "sb-fixed", "固定 · " + summary);
                badge.title = "固定出口 · " + places.join("、");
                badge.setAttribute("aria-label", badge.title);
                title.append(badge);
                info.title += "\n" + badge.title;
            }
            const latency = element("span", "sb-latency");
            latency.setAttribute("role", "status");
            const test = tests.get(id);
            if (test) latencyLabel(latency, test.text, test.error);
            title.append(latency);
            info.append(title, element("p", "sb-server", detail));
            const actions = element("div", "sb-line sb-node-actions");
            for (const [action, caption] of [["select", "设为主节点"], ["test", "测试"], ["edit", "编辑"],
                ["share", "分享"], ["delete", "删除"]]) {
                const button = rowAction(action, caption, name);
                if (current && action === "select") {
                    const mark = element("span", "sb-selected", "主节点");
                    mark.tabIndex = -1;
                    actions.append(mark);
                    continue;
                }
                if (action === "edit" && !editablePair({outbound,relay})) {
                    button.disabled = true;
                    button.title = "旧协议仅保留使用和分享。请新建 VLESS 或 Hysteria 2 节点。";
                }
                button.onclick = () => nodeAction(action, id, name);
                actions.append(button);
            }
            const badge = element("span", "sb-protocol", ({shadowsocks:"SS",socks:"S5",vmess:"VM",
                vless:"VL",hysteria2:"H2",trojan:"TR",http:"HT"})[outbound.type]);
            badge.dataset.type = outbound.type;
            badge.setAttribute("aria-hidden","true");
            row.append(nodeBatch.check(id, name), badge, info, actions);
            list.append(row);
        }
        filterNodes();
        list.scrollTop = scroll;
    }

    // A rejected deletion is a local hint, not a service failure requiring a retry.
    function canDeleteNodes(ids) {
        const {rules, fallback} = saved.routing;
        if ([...(saved.routing.custom || []), ...(saved.routing.backups || [])].some(rule => ids.includes(rule.target))) {
            showNotice("自定义规则或备用节点仍在使用该节点，请先修改流量策略。", "warning");
        } else if (rules.some(rule => ids.includes(rule.target)) || ids.includes(fallback)) {
            showNotice("流量策略已指定该节点为固定出口。请先修改对应的地区规则或默认出口并保存。", "warning");
        } else if (ids.includes(saved.active) && ids.length !== saved.nodes.length) {
            showNotice("请先切换主节点，再删除原主节点。", "warning");
        } else if (ids.includes(saved.active) && (saved.enabled || active)) {
            showNotice("请先停用代理，再删除最后一个节点。", "warning");
        } else {
            return true;
        }
        return false;
    }

    async function deleteNodes(ids) {
        if (!canDeleteNodes(ids)) return;
        if (await confirmAction("删除节点", "确定删除所选的 " + ids.length + " 个节点及其保存的中转配置？此操作无法撤销。"))
            send("delete_many", {ids});
    }

    // The router has one probe worker. Finish the in-flight request on stop
    // so its result never gets attributed to a subsequent probe.
    let queue = null;
    async function testNodes(ids) {
        if (queue || pending || probe || !saved || dirtyClient()) return;
        const profile = saved;
        const job = queue = {key:"test", stopping:false, stop() {
            job.stopping = true;
            nodeBatch.sync();
        }};
        try {
            for (const [index, id] of ids.entries()) {
                if (queue !== job || job.stopping || saved !== profile || pending || dirtyClient()) break;
                job.progress = (index + 1) + " / " + ids.length;
                nodeBatch.task(job);
                await testConnection(storedPayload(id, "test"), id);
            }
        } finally {
            if (queue === job) {
                queue = null;
                nodeBatch.task(null);
                controls();
            }
        }
    }

    function latencyLabel(result, text, error) {
        result.textContent = "";
        result.title = text;
        result.dataset.alert = error ? "error" : "info";
        if (error) {
            const detail = element("button", "", text.includes("超时") ? "超时" : "失败");
            detail.type = "button";
            detail.setAttribute("aria-label", "查看测试详情 · " + text);
            detail.onclick = () => window.alert(text);
            result.append(detail);
        } else {
            result.textContent = text.replace(/^连接成功 · /, "").replace("正在测试连接…", "测试中…");
        }
    }

    async function nodeAction(action, id, name) {
        if (!saved || pending || dirtyClient()) return;
        if (action === "delete") {
            if (!canDeleteNodes([id])) return;
            if (await confirmAction("删除节点", "确定删除节点“" + name + "”及其保存的中转配置？")) {
                send(action, {id});
            }
            return;
        }
        if (action === "select") {
            send(action, {id});
            return;
        }
        if (action === "test") return testConnection(storedPayload(id,"test"), id);
        notice("");
        if (action === "share") shareDialog(exit, saved.nodes.find(item => item.id === id));
        else {
            if (id && !editablePair(saved.nodes.find(item => item.id === id))) return;
            editing = id;
            editorOpen = true;
            restore();
            panel("client");
            revealEditor(el("form"));
            el("type").focus({preventScroll:true});
        }
    }
    el("new").onclick = () => nodeAction("edit", 0);
    el("import-new").onclick = () => {
        nodeAction("edit",0);
        importingNew = true;
        importDialog(exit);
    };

    async function leaveEditor() {
        if (edits && !await confirmAction("放弃修改", "放弃尚未保存的节点修改，返回列表？")) return;
        const id = editing;
        editorOpen = false;
        editing = saved.active;
        restore();
        panel("client");
        const row = el("nodes").querySelector('[data-id="' + id + '"] [data-action="edit"]');
        (row || el("new")).focus();
    }
    el("back").onclick = leaveEditor;

    function revealEditor(form) {
        const top = form.getBoundingClientRect().top;
        if (top < 0 || top > window.innerHeight / 2) form.scrollIntoView({block:"start"});
    }

    const common = {CN:"中国大陆", HK:"中国香港", TW:"中国台湾", MO:"中国澳门", JP:"日本", SG:"新加坡",
        US:"美国", KR:"韩国", GB:"英国", DE:"德国", FR:"法国", CA:"加拿大", AU:"澳大利亚", IN:"印度",
        NL:"荷兰", RU:"俄罗斯", BR:"巴西", VN:"越南", MY:"马来西亚", TH:"泰国"};
    let names;
    if (window.Intl && Intl.DisplayNames) names = new Intl.DisplayNames(["zh-CN"], {type:"region"});

    function regionName(code) {
        return common[code] || (names && names.of(code)) || code;
    }

    function targets(select, target) {
        select.options.length = 0;
        const main = saved.nodes.find(item => item.id === saved.active);
        select.add(new Option(main ? "跟随主节点 · " + label(main.outbound) : "跟随主节点", "-1"));
        select.add(new Option("直连", "0"));
        for (const item of saved.nodes) {
            select.add(new Option("固定 · #" + item.id + " " + label(item.outbound), item.id));
        }
        select.value = String(target);
    }

    // Only MAC exceptions are persistent. Names and DHCP leases come from ASUS.
    let bypass = new Set(), clients = new Map(), clientStatus = "";
    const deviceBatch = batchBar("device-batch", {
        list:"devices", actions:[["enable","启用代理"], ["disable","关闭代理"]],
        run(action, ids) {
            if (setDevices(ids, action === "enable")) deviceBatch.clear();
        }
    });

    function setDevices(ids, enabled) {
        // Preflight the entire selection, including exceptions outside the search results.
        const next = new Set(bypass);
        for (const mac of ids) {
            if (enabled) next.delete(mac);
            else next.add(mac);
        }
        if (next.size > 64) {
            notice("最多可关闭 64 台设备，请减少所选设备或先启用部分设备。", true);
            return false;
        }
        bypass = next;
        for (const row of el("devices").children) {
            const toggle = row.querySelector('[role="switch"]');
            toggle.checked = !bypass.has(row.dataset.mac);
            toggle.previousElementSibling.textContent = toggle.checked ? "启用" : "关闭";
        }
        updateStrategy();
        return true;
    }

    function deviceMAC(text) {
        const value = String(text).trim().toUpperCase().replace(/-/g, ":");
        const mac = /^[A-F\d]{12}$/.test(value) ? value.match(/../g).join(":") : value;
        return /^[A-F\d][02468ACE](:[A-F\d]{2}){5}$/.test(mac) && mac !== "00:00:00:00:00:00" ? mac : "";
    }

    function filterDevices() {
        const query = val("device-search").toLowerCase(), mac = deviceMAC(query);
        let hits = 0;
        for (const row of el("devices").children) {
            row.hidden = !!query && row.dataset.mac !== mac && !row.querySelector(".sb-device-info").textContent.toLowerCase().includes(query);
            if (!row.hidden) hits++;
        }
        deviceBatch.sync();
        const add = el("device-add");
        add.hidden = !!hits || !mac;
        add.disabled = bypass.size >= 64;
        let status = clientStatus || (!hits ? "暂无在线设备。" : "");
        if (!hits && query) {
            status = "未找到设备，请检查名称、IP 或 MAC 地址。";
            if (mac) status = add.disabled ? "已关闭 64 台设备，请先启用一台。" : "可按此 MAC 地址添加离线设备。";
        }
        el("device-status").textContent = status;
    }

    function showDevices() {
        const list = el("devices"), rows = new Map(clients);
        for (const mac of [...(saved.routing.bypass || []), ...bypass]) {
            if (!rows.has(mac)) rows.set(mac, {name:"未检测到的设备"});
        }
        deviceBatch.clear();
        list.textContent = "";
        for (const [mac, {name,ip}] of rows) {
            const row = element("div","sb-device-row");
            const label = element("label", "sb-device"), info = element("span","sb-device-info");
            const toggle = element("input"), state = element("span");
            row.dataset.mac = mac;
            info.append(element("b", "", name), element("small", "", (ip ? ip + " · " : "") + mac));
            toggle.type = "checkbox";
            toggle.setAttribute("role", "switch");
            toggle.setAttribute("aria-label", "代理 · " + name + " · " + mac);
            toggle.checked = !bypass.has(mac);
            state.textContent = toggle.checked ? "启用" : "关闭";
            toggle.onchange = event => {
                event.stopPropagation();
                if (!setDevices([mac], toggle.checked)) toggle.checked = true;
            };
            label.append(info, state, toggle);
            row.append(deviceBatch.check(mac, name + " · " + mac), label);
            list.append(row);
        }
        filterDevices();
    }

    function refreshDevices() {
        const refresh = el("device-refresh");
        if (refresh.disabled || !saved) return;
        refresh.disabled = true;
        clientStatus = "正在读取设备…";
        filterDevices();
        let timer = setTimeout(() => finish(), 9000);
        function finish(data) {
            if (!timer) return;
            clearTimeout(timer);
            timer = null;
            refresh.disabled = false;
            const records = data && Array.isArray(data.maclist) && data.maclist;
            clientStatus = records ? "" : "无法刷新列表。可手动输入 MAC 地址，已保存的设置会保留。";
            if (records) {
                clients.clear();
                for (const key of records) {
                    const item = data[key];
                    if (!item || Number(item.isOnline) !== 1 || Number(item.isGateway) || Number(item.amesh_isRe) ||
                        (item.sdn_type !== "MAINFH" && (Number(item.isGN) > 0 || Number(item.sdn_idx) > 0))) continue;
                    const mac = deviceMAC(item.mac || key);
                    if (!mac) continue;
                    const name = String(item.nickName || "").trim() || String(item.name || "").trim() || "未知设备";
                    clients.set(mac, {name, ip:item.ip});
                }
            }
            if (saved) showDevices();
        }
        try {
            if (window.httpApi.hookGetAsync)
                window.httpApi.hookGetAsync({data:"get_clientlist", success:finish, error:() => finish()});
            else finish(window.httpApi.hookGet("get_clientlist",true));
        } catch (_) { finish(); }
    }
    el("device-policy").ontoggle = () => { if (el("device-policy").open) refreshDevices(); };
    el("device-refresh").onclick = refreshDevices;
    el("device-search").oninput = filterDevices;
    el("device-search").onkeydown = event => {
        if (event.key === "Enter") event.preventDefault();
    };
    el("device-add").onclick = () => {
        const mac = deviceMAC(val("device-search"));
        if (!mac || bypass.size >= 64) return;
        bypass.add(mac);
        showDevices();
        updateStrategy();
    };

    // Match the firmware's canonical form. Never turn a host inside a subnet
    // into a broader rule by silently clearing its host bits.
    function destination(text) {
        const [host, prefix, ...extra] = text.trim().split("/");
        const bad = "请输入域名、IPv4、IPv6 或 CIDR 网段，无需协议和端口。";
        requireValue(host && !extra.length, bad);
        let address = host, units, size;
        if (host.includes(":")) {
            requireValue(/^[a-f\d.:]+$/i.test(host), bad);
            try { address = canonicalHost(host).slice(1,-1); }
            catch (_) { throw new Error("请检查 IPv6 地址。"); }
            const [left,right] = address.split("::");
            const a = left ? left.split(":") : [], b = right ? right.split(":") : [];
            units = [...a, ...Array(8-a.length-b.length).fill("0"), ...b].map(part => parseInt(part,16));
            requireValue(!units.slice(0,5).every(n => !n) || units[5] !== 65535, "请使用原始 IPv4 地址。");
            size = 16;
        } else if (/^[\d.]+$/.test(host)) {
            const parts = host.split(".");
            requireValue(parts.length === 4 && parts.every(part => /^(0|[1-9]\d{0,2})$/.test(part) && Number(part)<256),
                "请检查 IPv4 地址。");
            units = parts.map(Number);
            size = 8;
        } else {
            requireValue(prefix === undefined && !/[\s@%\\?#]/.test(host), bad);
            let value;
            try { value = new URL("http://" + host).hostname.replace(/\.$/,""); }
            catch (_) { throw new Error(bad); }
            const labels = value.split(".");
            requireValue(value.length <= 253 && labels.length > 1 && /[a-z]/.test(labels[labels.length-1]) &&
                labels.every(label => /^[a-z\d]([a-z\d-]{0,61}[a-z\d])?$/.test(label)), bad);
            return value;
        }
        if (prefix === undefined) return address;
        const width = units.length * size, bits = Number(prefix);
        requireValue(/^[1-9]\d{0,2}$/.test(prefix) && bits <= width, "网段前缀长度应为 1 至 " + width + "。");
        requireValue(units.every((part,i) => !(part % (2 ** Math.min(size,Math.max(0,(i+1)*size-bits))))),
            "请填写网段的起始地址，例如 192.0.2.0/24。");
        return bits === width ? address : address + "/" + bits;
    }

    // A draft's values and order can change. A stable key keeps selection attached to its row.
    let draftKey = 0;
    const batchTarget = element("select");
    batchTarget.setAttribute("aria-label", "所选地区的出口");
    const regionBatch = batchBar("rule-batch", {
        list:"rules", extra:batchTarget, actions:[["apply","应用出口"], ["delete","移除"]],
        run:(action, ids) => editRules(true, action, ids)
    });
    const customBatch = batchBar("custom-batch", {
        list:"custom", actions:[["direct","直连"], ["proxy","跟随主节点"], ["delete","移除"]],
        run:(action, ids) => editRules(false, action, ids)
    });

    async function editRules(regional, action, ids) {
        const selected = new Set(ids);
        const list = el(regional ? "rules" : "custom");
        const target = regional ? batchTarget.value : action === "proxy" ? "-1" : "0";
        if (action === "delete" && !await confirmAction("移除规则", "确定移除所选的 " + ids.length + " 条规则？保存策略后生效。")) return;
        for (const row of Array.from(list.children)) {
            if (!selected.has(row.dataset.key)) continue;
            if (action === "delete") row.remove();
            else row.querySelector(regional ? ".sb-target" : "select").value = target;
        }
        if (regional) {
            regionBatch.clear();
            updateRouting();
        } else {
            customBatch.clear();
            updateCustom();
            updateStrategy();
        }
    }

    function pasteCustom(event, row) {
        const text = event.clipboardData && event.clipboardData.getData("text/plain");
        if (!text || !/[\r\n]/.test(text)) return;
        const lines = text.trim().split(/\r\n?|\n/).filter(line => line.trim());
        if (lines.length < 2) return;
        event.preventDefault();
        const field = event.target, list = el("custom");
        const error = row.lastElementChild;
        try {
            requireValue(!field.value.trim(), "请先添加一条空白规则，再粘贴多个目标。");
            requireValue(list.children.length + lines.length - 1 <= 64, "最多可保存 64 条自定义规则，本次未添加。");
            const seen = new Set();
            for (const rule of list.querySelectorAll(".sb-field")) {
                if (rule.value.trim()) {
                    try { seen.add(destination(rule.value)); } catch (_) { /* Validated on save. */ }
                }
            }
            const values = lines.map((line, i) => {
                try {
                    const value = destination(line);
                    requireValue(!seen.has(value), "此目标已存在，请合并重复规则。");
                    seen.add(value);
                    return value;
                } catch (e) { throw new Error("第 " + (i + 1) + " 个目标无效。" + e.message); }
            });
            const target = row.querySelector("select").value, next = row.nextElementSibling;
            field.value = values.shift();
            for (const value of values) addCustom({value, target}, next);
            updateCustom();
            field.oninput();
        } catch (e) {
            error.textContent = e.message;
            error.hidden = false;
        }
    }

    function addCustom({value = "", target = 0} = {}, before = null) {
        const list = el("custom"), row = element("div","sb-custom-rule");
        row.dataset.key = String(++draftKey);
        const field = element("input","sb-field"), select = element("select");
        field.value = value;
        field.spellcheck = false;
        field.placeholder = "example.com 或 192.0.2.0/24";
        field.setAttribute("aria-label","域名、IP 或 CIDR 网段");
        select.setAttribute("aria-label","自定义出口");
        targets(select, target);
        const actions = element("div","sb-order"), error = element("p");
        error.setAttribute("role","alert");
        error.hidden = true;
        const check = customBatch.check(row.dataset.key, value || "自定义规则");
        field.onpaste = event => pasteCustom(event, row);
        field.oninput = () => {
            error.textContent = "";
            error.hidden = true;
            field.removeAttribute("aria-invalid");
            check.setAttribute("aria-label", "选择规则 " + (field.value.trim() || "（空白）"));
            updateStrategy();
        };
        for (const [action,title] of [["up","上移"],["down","下移"],["delete","移除"]]) {
            const button = rowAction(action, title, "自定义规则");
            button.onclick = () => {
                const next = row.nextElementSibling, prev = row.previousElementSibling;
                if (action === "delete") row.remove();
                else if (action === "up" && prev) list.insertBefore(row,prev);
                else if (action === "down" && next) list.insertBefore(next,row);
                updateCustom();
                updateStrategy();
                if (action === "delete") (next || prev ? (next || prev).querySelector(".sb-field") : el("add-custom")).focus();
                else (button.disabled ? field : button).focus();
            };
            actions.append(button);
        }
        row.append(check,field,select,actions,error);
        list.insertBefore(row, before);
        return field;
    }

    function updateCustom() {
        const rows = el("custom").children;
        for (const [index,row] of Array.from(rows).entries()) {
            row.querySelector('[data-action=up]').disabled = index === 0;
            row.querySelector('[data-action=down]').disabled = index === rows.length-1;
            row.lastElementChild.id = "sb-rule-error-" + index;
            row.querySelector(".sb-field").setAttribute("aria-describedby",row.lastElementChild.id);
        }
        customBatch.sync();
        el("custom-count").textContent = rows.length + " / 64";
        el("add-custom").disabled = rows.length >= 64;
    }
    el("add-custom").onclick = () => {
        if (el("custom").children.length >= 64) return;
        const input = addCustom();
        updateCustom();
        updateStrategy();
        input.focus();
    };

    const dohPresets = [
        ["阿里 DNS", {host:"dns.alidns.com", ip:"223.5.5.5"}],
        ["DNSPod", {host:"doh.pub", ip:"1.12.12.12"}],
        ["Cloudflare", {host:"dns.cloudflare.com", ip:"1.1.1.1"}],
        ["Google", {host:"dns.google", ip:"8.8.8.8"}],
        ["OpenDNS", {host:"doh.opendns.com", ip:"208.67.222.222"}]
    ];
    const dohDefaults = {cn:dohPresets.slice(0,2).map(p => p[1]), global:dohPresets.slice(2).map(p => p[1])};
    let dohBaseline;

    function dohValue(row) {
        const preset = dohPresets.find(([,p]) => p.host === row.querySelector("select").value);
        if (preset) return preset[1];
        const [host,ip,path] = Array.from(row.querySelectorAll("input"), field => field.value.trim());
        const provider = {host:host.toLowerCase(), ip};
        if (path && path !== "/dns-query") provider.path = path;
        return provider;
    }

    function addProvider(group, provider = {}) {
        const id = "doh-" + group, list = el(id);
        const row = el("doh-row").content.firstElementChild.cloneNode(true);
        const select = row.querySelector("select"), fields = row.querySelector(".sb-grid");
        const title = el(id + "-title").textContent;
        for (const [name,p] of dohPresets) select.add(new Option(name,p.host));
        select.add(new Option("自定义", "custom"));
        const preset = dohPresets.find(([,p]) => sameValue(p,provider));
        select.value = preset ? provider.host : "custom";
        if (!preset) {
            for (const input of fields.querySelectorAll("input")) input.value = provider[input.dataset.field] || "";
        }
        select.onchange = () => {
            fields.hidden = select.value !== "custom";
            row.querySelector(".sb-doh-ip").textContent = fields.hidden ? dohValue(row).ip : "";
        };
        select.onchange();
        fields.oninput = () => updateStrategy();
        for (const [action,label] of [["up","上移"],["down","下移"],["delete","移除"]]) {
            const button = rowAction(action,label,title);
            button.onclick = () => {
                const next = row.nextElementSibling, prev = row.previousElementSibling;
                if (action === "delete") row.remove();
                else if (action === "up") list.insertBefore(row,prev);
                else list.insertBefore(next,row);
                updateStrategy();
                if (action === "delete") (next || prev).querySelector("select").focus();
                else (button.disabled ? select : button).focus();
            };
            row.querySelector(".sb-order").append(button);
        }
        list.append(row);
        return select;
    }

    function showProviders(group, providers) {
        const list = el("doh-" + group);
        list.textContent = "";
        for (const provider of providers || dohDefaults[group]) addProvider(group,provider);
        // An explicitly ordered list can match the stock addresses. Only
        // reset it on request, since the default may use AGH load balancing.
        list.dataset.pinnedOrder = providers && sameValue(Array.from(list.children,dohValue),dohDefaults[group]) ? "1" : "0";
    }

    for (const group of Object.keys(dohDefaults)) {
        const id = "doh-" + group;
        el(id + "-add").onclick = () => {
            const select = addProvider(group);
            updateStrategy();
            select.focus();
        };
        el(id + "-reset").onclick = () => {
            showProviders(group);
            updateStrategy();
            el(id).querySelector("select").focus();
        };
    }

    function dohDraft() {
        const result = {};
        for (const group of Object.keys(dohDefaults)) {
            const id = "doh-" + group, rows = Array.from(el(id).children);
            rows.forEach((row,i) => {
                row.querySelector("select").setAttribute("aria-label", el(id + "-title").textContent + " 服务商 " + (i+1));
                row.querySelector("[data-action=up]").disabled = i === 0;
                row.querySelector("[data-action=down]").disabled = i === rows.length-1;
                row.querySelector("[data-action=delete]").disabled = rows.length === 1;
                row.lastElementChild.hidden = true;
                for (const field of row.querySelectorAll("[aria-invalid]")) field.removeAttribute("aria-invalid");
            });
            const values = rows.map(dohValue);
            if (el(id).dataset.pinnedOrder === "1" || !sameValue(values,dohDefaults[group])) result[group] = values;
            el(id + "-add").disabled = rows.length >= 3;
            el(id + "-reset").disabled = !result[group];
        }
        el("doh-state").textContent = !Object.keys(result).length ? "默认" :
            result.cn && result.global ? "均已自定义" : result.cn ? "国内已自定义" : "国际已自定义";
        return result;
    }

    function dohAddress(ip) {
        const bad = "请填写服务商的固定公网 IPv4 或 IPv6 地址。";
        requireValue(ip.includes(":") || /^[\d.]+$/.test(ip),bad);
        requireValue(!ip.includes("/"),bad);
        const address = destination(ip);
        if (ip.includes(":")) {
            const [a,b] = address.split(":").map(x => parseInt(x || "0",16));
            requireValue(a >= 0x2000 && a < 0x4000 && a !== 0x2002 &&
                !(a === 0x2001 && (b < 0x200 || b === 0xdb8)) && !(a === 0x3fff && b < 0x1000),bad);
        } else {
            const [a,b,c] = address.split(".").map(Number);
            requireValue(a > 0 && a < 224 && a !== 10 && a !== 127 && !(a === 100 && b >= 64 && b < 128) &&
                !(a === 169 && b === 254) && !(a === 172 && b >= 16 && b < 32) &&
                !(a === 192 && (b === 168 || (b === 0 && (c === 0 || c === 2)) || (b === 88 && c === 99))) &&
                !(a === 198 && (b === 18 || b === 19 || (b === 51 && c === 100))) &&
                !(a === 203 && b === 0 && c === 113),bad);
        }
        return address;
    }

    function checkProviders() {
        for (const group of Object.keys(dohDefaults)) {
            const seen = new Set();
            for (const row of el("doh-" + group).children) {
                const {host,ip,path = "/dns-query"} = dohValue(row);
                const fields = row.querySelectorAll("input");
                let field = fields[0];
                try {
                    requireValue(/^[a-z\d.-]+$/.test(host) && !host.endsWith(".") && !/^[\d.]+$/.test(host) &&
                        destination(host) === host, "请填写 DoH 证书域名，无需协议、端口或路径。");
                    field = fields[1];
                    const address = dohAddress(ip);
                    field = fields[2];
                    requireValue(/^\/[a-z\d._~\/-]*$/i.test(path) && !path.includes("//") &&
                        !path.split("/").some(s => s === "." || s === ".."), "路径应以 / 开头，不能包含查询参数、连续斜杠或相对目录。");
                    field = row.querySelector("select");
                    const key = host + " " + address + " " + path;
                    requireValue(!seen.has(key), "同组已有相同的 DNS 地址，请修改或移除。");
                    seen.add(key);
                } catch (e) {
                    el("smart").open = el("doh-panel").open = true;
                    row.lastElementChild.textContent = e.message;
                    row.lastElementChild.hidden = false;
                    field.setAttribute("aria-invalid","true");
                    field.focus();
                    return false;
                }
            }
        }
        return true;
    }

    function showSmart(policy) {
        for (const group of Object.keys(dohDefaults)) showProviders(group,(policy.doh || {})[group]);
        dohBaseline = dohDraft();
        el("smart-dns").value = policy.dns || "auto";
        el("smart-guard").value = String(policy.guard === undefined ? 1 : policy.guard);
        el("smart-fast").value = policy.fast === false ? "0" : "1";
        const slots = el("backups");
        slots.textContent = "";
        el("backup-panel").hidden = saved.nodes.length < 2;
        for (const node of saved.nodes) {
            const field = element("label", "", "#" + node.id + " " + label(node.outbound));
            const select = element("select");
            select.dataset.id = node.id;
            select.add(new Option("自动选择", "-1"));
            select.add(new Option("不切换", "0"));
            for (const item of saved.nodes) {
                if (item.id !== node.id) select.add(new Option("#" + item.id + " " + label(item.outbound), item.id));
            }
            const choice = (policy.backups || []).find(b => b.id === node.id);
            select.value = String(choice ? choice.target : -1);
            const hint = element("span");
            hint.hidden = true;
            field.append(hint,select);
            slots.append(field);
        }
        showPathHints();
    }

    function smartDraft(draft) {
        const guard = Number(el("smart-guard").value), fast = el("smart-fast").value === "1";
        const dns = el("smart-dns").value;
        const backups = Array.from(el("backups").querySelectorAll("select"), s =>
            ({id:Number(s.dataset.id), target:Number(s.value)})).filter(b => b.target >= 0);
        const prior = saved.routing;
        const doh = dohDraft();
        if (Object.keys(doh).length || prior.doh) draft.doh = doh;
        if (dns !== "auto" || prior.dns !== undefined) draft.dns = dns;
        if (guard !== 1 || prior.guard !== undefined) draft.guard = guard;
        if (!fast || prior.fast !== undefined) draft.fast = fast;
        if (backups.length || prior.backups) draft.backups = backups;
        el("smart-state").textContent = ["优先联网", "智能保护", "严格保护"][guard];
        el("backup-count").textContent = backups.length ? "已指定 " + backups.length + " 项" : "自动选择";
        el("smart-note").textContent = (dns === "direct" ? "普通 DNS 查询直连，安全浏览和家长控制仍经主节点。" :
            dns === "proxy" ? "所有上游查询都依赖主节点。" : "无法判断地区的域名使用默认代理。") +
            (guard === 2 ? "严格保护时不启用直连加速。" : guard === 0 ?
            "代理异常时可能通过本地宽带直接访问。" : "保护仅适用于透明代理覆盖的设备。");
    }

    function routing() {
        const rules = Array.from(el("rules").children, row => ({
            country:row.querySelector(".sb-country").value, target:Number(row.querySelector(".sb-target").value)
        }));
        const custom = Array.from(el("custom").children, row => ({
            value:row.querySelector(".sb-field").value.trim(), target:Number(row.querySelector("select").value)
        }));
        const draft = {enabled:el("route-form").elements.strategy.value === "regional",
            fallback:Number(el("fallback").value), rules};
        // Omitted fields preserve old clients' settings. Explicit [] clears them.
        smartDraft(draft);
        if (custom.length || saved.routing.custom) draft.custom = custom;
        if (bypass.size || saved.routing.bypass) draft.bypass = Array.from(bypass);
        return draft;
    }

    function updateRouting() {
        const draft = routing();
        el("regional").hidden = !draft.enabled;
        el("global").hidden = draft.enabled;
        const countries = new Set(draft.rules.map(rule => rule.country));
        // Disable duplicate choices while retaining the row's own selected country.
        for (const select of el("rules").querySelectorAll(".sb-country")) {
            for (const option of select.options) {
                option.disabled = !option.selected && countries.has(option.value);
            }
        }
        el("rule-count").textContent = draft.rules.length + " / 64";
        regionBatch.sync();
        el("add-rule").disabled = countries.size >= Math.min(saved.regions.length, 64);
        el("presets").hidden = !saved.regions.includes("CN");
        updateStrategy(draft);
    }

    function updateStrategy(draft = routing()) {
        el("device-count").textContent = bypass.size ? "已关闭 " + bypass.size + " 台" : "全部设备已启用";
        const previous = saved.routing;
        const excluded = previous.bypass || [];
        routeEdits = draft.enabled !== previous.enabled || draft.fallback !== previous.fallback ||
            ["guard","fast","dns"].some(k => draft[k] !== previous[k]) ||
            !sameValue(draft.doh || {}, dohBaseline) ||
            !sameValue(draft.backups || [], previous.backups || []) ||
            !sameValue(draft.rules, previous.rules) || !sameValue(draft.custom || [], previous.custom || []) ||
            bypass.size !== excluded.length || excluded.some(mac => !bypass.has(mac));
        el("strategy-state").textContent = routeEdits ? "尚未保存" : "";
        el("route-actions").hidden = !routeEdits;
        if (routeEdits) keepFocusVisible();
        controls();
    }

    function addRule({country, target}) {
        const row = element("div", "sb-rule");
        row.dataset.key = String(++draftKey);
        const location = element("select", "sb-country"), destination = element("select", "sb-target");
        location.setAttribute("aria-label", "目标 IP 地区");
        destination.setAttribute("aria-label", "地区出口");
        for (const code of saved.regions) {
            const name = regionName(code);
            location.add(new Option(name !== code ? name + " · " + code : code, code));
        }
        location.value = country;
        targets(destination, target);
        const remove = element("button", "", "移除");
        remove.type = "button";
        remove.onclick = () => {
            row.remove();
            updateRouting();
        };
        const check = regionBatch.check(row.dataset.key, location.selectedIndex < 0 ? country : location.selectedOptions[0].text);
        location.onchange = () => check.setAttribute("aria-label", "选择地区 " + location.selectedOptions[0].text);
        row.append(check, location, destination, remove);
        el("rules").append(row);
        return location;
    }

    function showRouting({enabled, rules, fallback, custom = [], bypass:excluded = []}) {
        showSmart(saved.routing);
        bypass = new Set(excluded);
        showDevices();
        customBatch.clear();
        el("custom").textContent = "";
        for (const rule of custom) addCustom(rule);
        updateCustom();
        showRegions(enabled, rules, fallback);
    }

    function showRegions(enabled, rules, fallback) {
        el("route-form").elements.strategy.value = enabled ? "regional" : "global";
        targets(el("fallback"), fallback);
        targets(batchTarget, -1);
        regionBatch.clear();
        el("rules").textContent = "";
        for (const rule of rules) addRule(rule);
        updateRouting();
    }

    async function preset(target) {
        const {rules} = routing();
        if (rules.length && (rules.length !== 1 || rules[0].country !== "CN") &&
            !await confirmAction("替换地区规则", "应用此预设会替换全部地区规则。确定继续？")) return;
        showRegions(true, [{country:"CN", target}], target === 0 ? -1 : 0);
    }

    el("update-all").onclick = () => send("updates");
    el("bypass-cn").onclick = () => preset(0);
    el("proxy-cn").onclick = () => preset(-1);
    el("add-rule").onclick = () => {
        const used = new Set(routing().rules.map(rule => rule.country));
        const country = saved.regions.find(code => !used.has(code));
        if (!country || used.size >= 64) return;
        const select = addRule({country, target:0});
        updateRouting();
        select.focus();
    };
    el("route-reset").onclick = () => {
        showRouting(saved.routing);
        notice("");
    };
    el("route-form").onchange = event => {
        if (event.target.closest(".sb-batch, .sb-select-check")) return;
        if (event.target.name === "strategy" || event.target.classList.contains("sb-country")) updateRouting();
        else updateStrategy();
    };
    el("route-form").onsubmit = event => {
        event.preventDefault();
        if (!routeEdits || pending || el("route-edit").disabled) return;
        const policy = routing(), seen = new Set();
        for (const [i,rule] of (policy.custom || []).entries()) {
            const row = el("custom").children[i], field = row.querySelector(".sb-field"), error = row.lastElementChild;
            try {
                rule.value = destination(rule.value);
                requireValue(!seen.has(rule.value), "此目标已存在，请合并重复规则。");
                seen.add(rule.value);
                field.removeAttribute("aria-invalid");
                error.hidden = true;
            } catch (e) {
                el("custom-policy").open = true;
                error.textContent = e.message;
                error.hidden = false;
                field.setAttribute("aria-invalid","true");
                field.focus();
                return;
            }
        }
        if (checkProviders()) send("routing", {routing:policy});
    };

    function accessChanged() {
        el("auto").hidden = mode() === "mixed";
        el("manual").hidden = mode() === "transparent";
        el("port").disabled = el("manual").hidden;
        accessEdits = mode() !== saved.mode || (!el("port").disabled && Number(val("port")) !== saved.port);
        el("access-actions").hidden = !accessEdits;
        controls();
    }

    function restoreAccess() {
        el("access-form").elements.mode.value = saved.mode;
        el("port").value = saved.port || 7890;
        accessChanged();
    }

    function snapshot() {
        // Never store a plaintext draft or a copy of a password.
        const manual = !el("relay-fields").disabled;
        return JSON.stringify([exit.outbound(), relaySource.value, manual && relay.outbound(), el("enable").checked,
            !!el("secret").value, manual && !!el("relay-secret").value,
            exit.mayReuse(), manual && relay.mayReuse()]);
    }
    el("access-form").oninput = () => { notice(""); accessChanged(); };
    el("access-reset").onclick = () => { notice(""); restoreAccess(); };
    el("access-form").onsubmit = event => {
        event.preventDefault();
        if (accessEdits && saved && saved.active) send("access");
    };

    function restore() {
        if (probe && probe.fromEditor) cancelProbe();
        edits = false;
        const item = selectedNode() || {};
        el("enable").checked = !!saved.enabled;
        setRelay(!!item.relay);
        relay.fill(item.relay || {}, true);
        exit.fill(item.outbound || {}, true);
        el("editing").textContent = item.id ? "编辑 · " + label(item.outbound) : "新增节点";
        const access = saved.mode === "both" ? "同时启用手动代理和透明代理" : "使用" + modes[saved.mode];
        el("edit-note").textContent = !saved.active ? "首个节点将成为主节点。开启服务后将" + access + "，可在接入设置中更改。" :
            saved.active === editing ? "正在编辑主节点。代理运行时，保存会重新连接。" :
            editing && fixedDestinations(editing).length ? "此节点已设为地区固定出口。保存后绑定保持不变。" :
            "保存后可在节点列表设为主节点，或在流量策略中指定为地区固定出口。";
        testStatus("");
        adjust();
        baseline = snapshot();
    }

    function refresh(data) {
        // Poll service status while typing, but pin node IDs, credentials and revision to the same snapshot.
        if (saved && (dirtyClient() || dialog.open || share.open)) return;
        if (saved && Number.isInteger(data.revision) && data.revision === saved.revision) return;
        if (saved) {
            cancelProbe();
            tests.clear();
        }
        nodeBatch.clear();
        saved = data;
        saved.mode = data.mode || "both";
        saved.nodes = data.nodes || (data.outbound ? [{id:1, outbound:data.outbound, relay:data.relay}] : []);
        saved.active = data.active || (data.outbound ? 1 : 0);
        saved.routing = data.routing || {enabled:false, fallback:-1, rules:[]};
        const preferred = Object.keys(common);
        saved.regions = Array.from(new Set(data.regions || [])).filter(code => /^[A-Z]{2}$/.test(code));
        saved.regions.sort((a, b) => {
            const rank = code => preferred.includes(code) ? preferred.indexOf(code) : preferred.length;
            return rank(a) - rank(b) || a.localeCompare(b);
        });
        if (!selectedNode()) {
            editing = saved.active;
            editorOpen = false;
        }
        restoreAccess();
        nodeList();
        showRouting(saved.routing);
        restore();
        showView();
    }

    function schedule(delay) {
        clearTimeout(timer);
        if (!document.hidden) timer = setTimeout(read, delay);
    }

    async function read() {
        if (pending || document.hidden) return;
        clearTimeout(timer);
        const id = ++generation, srvEpoch = serverEpoch;
        try {
            const data = await request();
            if (id !== generation) return;
            showStatus(data);
            if (srvEpoch === serverEpoch && !serverBusy) showServers(data.servers);
            refresh(data);
            if (data.unreadable) notice(data.enabled ?
                "无法读取节点配置，DNS 已暂停。可点“停用代理”暂时恢复直连，请检查 JFFS。" :
                "无法读取节点配置，已暂时恢复 DNS 直连。请在重启前检查 JFFS。", true);
            else if (data.error) notice(data.error, true);
            else if (!el("retry").hidden) {
                // Reading status again does not retry an unacknowledged service request.
                if (el("notify")) el("retry").hidden = true;
                else notice("");
            }
        } catch (e) {
            if (id !== generation) return;
            el("state").textContent = "读取失败";
            el("state").dataset.state = "error";
            if (srvEpoch === serverEpoch && !serverBusy) serverAlert(e.message);
            if (el("notify")) el("retry").hidden = false;
            else notice(e.message, true, true);
        } finally {
            if (id === generation) {
                controls();
                if (saved) schedule(coreBusy() || updating.size ? 2000 : 10000);
            }
        }
    }

    function testStatus(text, error = false, rowId = 0) {
        if (!rowId) {
            el("test-result").textContent = text;
            el("test-result").dataset.alert = error ? "error" : "info";

        }
        const id = rowId || (text && !edits && editing);
        if (id) {
            const result = el("nodes").querySelector('[data-id="' + id + '"] .sb-latency');
            if (text) tests.set(id, {text,error});
            else tests.delete(id);
            if (result) latencyLabel(result, text, error);
        }
    }

    function cancelProbe() {
        if (queue) {
            queue = null;
            nodeBatch.task(null);
        }
        if (!probe) return;
        testStatus("",false,probe.id);
        if (probe.fromEditor && probe.id) testStatus("");
        probe = null;
        el("test-label").textContent = "测试连接";
        controls();
    }

    async function testConnection(payload, rowId = 0) {
        if (probe || pending) return;
        const current = probe = {id:rowId || (!edits && editing) || 0, fromEditor:!rowId};
        controls();
        const deadline = Date.now() + 16000;
        testStatus("正在测试连接…", false, rowId);
        el("test-label").textContent = "测试中…";
        try {
            let result = await request(payload, 16000);
            const id = result.id;
            while (result.pending) {
                if (probe !== current) return;
                requireValue(Number.isInteger(id) && id > 0 && result.id === id, "测试编号无效，请重新测试。");
                await new Promise(resolve => setTimeout(resolve, 500));
                if (probe !== current) return;
                const remaining = deadline - Date.now();
                requireValue(remaining > 0, "连接测试超时。");
                result = await request({action:"result", id}, remaining);
            }
            requireValue(Number.isFinite(result.latency_ms) && result.latency_ms >= 0, "未能取得测试耗时。");
            if (probe === current) testStatus("连接成功 · " + result.latency_ms + " ms", false, rowId);
        } catch (e) {
            if (probe === current) testStatus(Date.now() >= deadline ? "连接测试超时。" : e.message, true, rowId);
        } finally {
            if (probe === current) {
                probe = null;
                el("test-label").textContent = "测试连接";
                controls();
            }
        }
    }

    async function send(action, options = {}) {
        if (pending || (!saved && action !== "notify")) return;
        const restoreSelection = action === "select" && document.activeElement.matches('[data-action="select"]:focus-visible');
        const checking = action === "updates";
        const settings = action === "save" || action === "check" || action === "test";
        if (settings && !el("form").reportValidity()) return;
        if (action === "test") {
            try { notice(""); testConnection(profile(action)); }
            catch (e) { notice(e.message,true); }
            return;
        }
        if (!checking) cancelProbe();
        ++generation;
        clearTimeout(timer);
        let delay = 10000;
        try {
            const payload = settings ? profile(action) : {action, ...options};
            if (action === "access") {
                const port = mode() === "transparent" ? saved.port : Number(val("port"));
                requireValue(port !== 17300 && port !== 17890, "此端口已被路由器保留，请换一个端口。");
                Object.assign(payload, storedPayload(saved.active,"save"), {mode:mode(), port});
            }
            pending = true;
            controls();
            if (checking) {
                // The two workers take separate locks. Submit sequentially because
                // the CGI uses a single non-blocking configuration lock.
                const errors = [];
                for (const db of databases) {
                    if (el(db).hidden) continue;
                    databaseStatus(db, "正在检查更新…");
                    try {
                        await request({action:db + "_update"});
                        updating.add(db);
                    } catch (error) {
                        errors.push((db === "geo" ? "DB-IP · " : "DustinWin / Loyalsoldier · ") + error.message);
                        databaseStatus(db, error.message, "error");
                    }
                }
                notice(errors.join("　"), errors.length > 0);
                delay = 1000;
                return;
            }
            notice("正在处理…");
            const result = await request(payload);
            if (action === "check") {
                notice("配置检查通过。尚未测试节点连接。");
            } else {
                pending = false;
                if (action === "stop" && dirtyClient()) {
                    el("enable").checked = saved.enabled = false;
                    const initial = JSON.parse(baseline);
                    initial[3] = false;
                    baseline = JSON.stringify(initial);
                    edits = snapshot() !== baseline;
                    if (Number.isInteger(result.revision)) saved.revision = result.revision;
                } else if (action !== "notify") {
                    if (action === "select") editing = options.id;
                    if (action === "save") {
                        editorOpen = false;
                        showView();
                        tests.delete(result.id);
                        el("search").value = "";
                        editing = saved.active;
                    }
                    if (action === "delete") tests.delete(options.id);
                    if (action === "delete_many") for (const id of options.ids) tests.delete(id);
                    saved = null;
                    edits = routeEdits = accessEdits = false;
                    el("secret").value = el("relay-secret").value = "";
                    testStatus("");
                }
                const messages = {save:"节点已保存。", access:"接入设置已保存。", select:"已切换主节点。", delete:"节点已删除。", delete_many:"已删除所选节点。", routing:"流量策略已保存。"};
                if (!result.notifyFailed) notice(messages[action] || "已发送服务请求。");
                await read();
                if (result.notifyFailed) notificationWarning(result, false);
                if (restoreSelection && saved && view === "client" && saved.active === options.id &&
                    document.activeElement === document.body) {
                    const mark = el("nodes").querySelector(".sb-selected");
                    if (mark) mark.focus({preventScroll:true});
                }
                if (action === "save" && saved && view === "client") {
                    const target = el("nodes").querySelector('[data-id="' + result.id + '"] [data-action="edit"]');
                    if (target) target.focus();
                }
                delay = 1800;
            }
        } catch (e) {
            notice(e.message, true);
        } finally {
            pending = false;
            controls();
            schedule(delay);
        }
    }

    function change(event) {
        cancelProbe();
        if (event && event.target) {
            exit.changeType(event.target);
            relay.changeType(event.target);
        }
        testStatus("");
        notice("");
        adjust();
        edits = snapshot() !== baseline;
        controls();
    }

    el("add-relay").onclick = () => {
        setRelay(true);
        change();
        (relaySource.disabled ? el("relay-type") : relaySource).focus();
    };
    el("remove-relay").onclick = () => {
        setRelay(false);
        relay.fill({}, false);
        change();
        el("add-relay").focus({preventScroll:true});
    };

    // Server operations have a separate revision, request lifetime and editor.
    // A client draft (including unsaved credentials) never enters an inbound request.
    let serverData, serverDraft, serverBusy = false, serverEpoch = 0;
    const srv = name => el("srv-" + name);
    const serverTypes = {reality:"VLESS + Reality", ws:"VLESS + WS + TLS", hysteria2:"Hysteria 2"};
    const network = item => item.type === "hysteria2" ? "UDP" : "TCP";

    function showView() {
        const server = view === "srv";
        for (const key of ["client", "srv"]) {
            for (const suffix of ["", "-summary", "-tools"]) el(key + suffix).hidden = server !== (key === "srv");
        }
        for (const key of ["client","route","access","srv"]) {
            el(key + "-tab").setAttribute("aria-pressed", String(view === key));
        }
        el("catalog").hidden = view !== "client" || editorOpen;
        el("form").hidden = view !== "client" || !editorOpen;
        el("route-form").hidden = view !== "route";
        el("access-form").hidden = view !== "access";
    }
    function panel(name) {
        if ((name === "access" || name === "route") && !nodeDraft()) {
            if (probe && probe.fromEditor) cancelProbe();
            editorOpen = false;
        }
        view = name;
        showView();
        controls();
        if (!el("retry").hidden || el("notify") || (saved && saved.unreadable)) return;
        notice("");
    }
    for (const name of ["client","route","access","srv"]) el(name + "-tab").onclick = () => panel(name);
    el("to-access").onclick = () => panel("access");
    el("to-route").onclick = () => panel("route");
    window.addEventListener("beforeunload", event => {
        if (edits || routeEdits || accessEdits || serverDraft) {
            event.preventDefault();
            event.returnValue = "";
        }
    });

    const serverBatch = batchBar("srv-batch", {
        list:"srv-list", actions:[["enable","启用"], ["disable","停用"], ["delete","删除"]],
        async run(key, keys) {
            if (!serverData || serverBusy || serverDraft || serverData.unreadable) return;
            const items = serverData.items.filter(item => keys.includes(String(item.id)));
            if (items.length !== keys.length) return serverNotice("服务端列表已变化，请重新选择。", true);
            const ids = items.map(item => item.id);
            if (key === "delete") {
                if (await confirmAction("删除服务端", "确定删除所选的 " + ids.length + " 个服务端及其凭据？原有连接将中断，此操作无法撤销。"))
                    serverSend("delete_many", {ids}, "已删除所选服务端。");
                return;
            }
            const enabled = key === "enable";
            const changed = items.filter(item => item.enabled !== enabled);
            if (!changed.length) return serverNotice(enabled ? "所选服务端均已启用。" : "所选服务端均已停用。");
            const payload = {ids:changed.map(item => item.id), enabled};
            const wan = changed.filter(item => item.scope === "wan");
            if (enabled && wan.length) {
                const ports = wan.map(item => item.name + " · " + network(item) + " " + item.port).join("\n");
                if (!await confirmAction("开放公网入口", "确认在主 WAN IPv4 开放以下公网入口？\n" + ports +
                    "\n持有凭据的设备可访问整个家庭局域网、NAS、路由器管理地址和公网。")) return;
                payload.confirm_wan = true;
            } else if (!enabled && !await confirmAction("停用服务端", "停用所选服务端将中断现有连接。确定继续？")) return;
            serverSend("toggle_many", payload, enabled ? "已提交启用请求。" : "已提交停用请求。");
        }
    });

    function serverControls() {
        const busy = !serverData || serverData.unreadable || serverBusy || !!serverDraft;
        srv("fields").disabled = serverBusy;
        srv("catalog").hidden = !!serverDraft;
        srv("tab").classList.toggle("sb-dirty", !!serverDraft);
        srv("library").disabled = busy;
        srv("new").disabled = busy || serverData.items.length >= 8;
        srv("stop").disabled = !serverData || serverBusy ||
            !(serverData.unreadable || serverData.running || serverData.items.some(item => item.enabled));
    }

    function serverAlert(text) {
        srv("alert").hidden = !text;
        srv("alert").textContent = text;
    }

    function serverNotice(text, error = false) {
        const target = serverDraft ? srv("error") : srv("message");
        target.textContent = text;
        target.hidden = !text;
        target.dataset.alert = error ? "error" : "info";
        clearTimeout(serverNoticeTimer);
        if (!serverDraft && text && !error)
            serverNoticeTimer = setTimeout(() => { target.hidden = true; }, 4500);
    }

    function showServers(data) {
        if (!data) {
            serverAlert("无法读取服务端状态，请检查固件版本。");
            return;
        }
        const changed = !serverData || ["revision", "running", "failed", "applied", "wan_ready", "unreadable"]
            .some(key => serverData[key] !== data[key]) ||
            data.items.some((entry, i) => entry.host !== (serverData.items[i] || {}).host);
        if (!serverData || data.revision !== serverData.revision) serverBatch.clear();
        serverData = data;
        serverControls();
        serverAlert(data.unreadable ? "无法读取服务端配置，请检查 JFFS。" :
            data.failed ? "服务端启动失败，请检查端口、接口和系统日志。" : "");
        if (!changed) return;
        const items = data.items, enabled = items.filter(item => item.enabled);
        const wan = enabled.filter(item => item.scope === "wan").length;
        const failed = data.failed || data.unreadable, running = data.running && data.applied;
        const state = srv("state");
        state.dataset.state = failed ? "error" : running ? "running" : "stopped";
        state.textContent = data.unreadable ? "读取失败" : data.failed ? "启动失败" :
            wan && !data.wan_ready ? (running ? "部分运行" : "等待 WAN") : running ? "运行中" : enabled.length ? "等待启动" :
                data.running ? "正在停用" : "已停用";
        srv("active").textContent = data.wan_ready ? "公网入口已开放" : data.unreadable ? "请检查服务端状态" :
            wan ? "公网入口待连接" : "公网入口已关闭";
        srv("count").textContent = items.length + " / 8";
        srv("empty").hidden = !!items.length || data.unreadable;
        const list = srv("list"), scroll = list.scrollTop;
        list.textContent = "";
        for (const item of items) {
            const row = element("div", "sb-node");
            row.setAttribute("role", "listitem");
            row.dataset.id = item.id;
            const info = element("div", "sb-node-info"), title = element("div", "sb-line");
            const isWAN = item.scope === "wan";
            const ready = item.enabled && running && (!isWAN || data.wan_ready);
            const status = !item.enabled ? "已停用" : failed ? "异常" : ready ? "运行中" :
                isWAN && !data.wan_ready ? "等待 WAN" : "等待启动";
            title.append(element("strong", "", item.name), element("span", isWAN ? "sb-node-id sb-wan" : "sb-node-id",
                isWAN ? "公网" : "主局域网"), element("span", ready ? "sb-current" : "sb-node-id", status));
            const detail = (item.host ? item.host + ":" + item.port : "等待局域网连接") + " · " + network(item);
            info.append(title, element("p", "sb-server", serverTypes[item.type]), element("p", "sb-server", detail));
            info.title = item.name + "\n" + detail;
            const actions = element("div", "sb-line sb-node-actions");
            for (const [action, text] of [["toggle", item.enabled ? "停用" : "启用"], ["edit","编辑"],
                ["share","分享"], ["reset","重置密钥"], ["delete","删除"]]) {
                const button = rowAction(action, text, item.name);
                button.onclick = () => serverAction(action, item);
                actions.append(button);
            }
            row.append(serverBatch.check(item.id, item.name), info, actions);
            list.append(row);
        }
        serverBatch.sync();
        list.scrollTop = scroll;
    }

    function serverFields() {
        const type = srv("type").value, reality = type === "reality";
        srv("network").textContent = network({type});
        srv("sni-row").hidden = srv("sni").disabled = !reality;
        srv("path-row").hidden = srv("path").disabled = type !== "ws";
        srv("sni").required = reality;
        srv("path").required = type === "ws";
        srv("auth").textContent = reality ? "自动生成 UUID 和 Reality 密钥，使用 xtls-rprx-vision。握手域名应支持 TCP 443 上的 TLS 1.3。" :
            "自动生成" + (type === "ws" ? " UUID " : "强密码") + "和自签证书。分享的客户端配置会固定证书公钥。";
        const lan = srv("scope").value === "lan";
        srv("warning").hidden = srv("host-row").hidden = srv("host").disabled = lan;
        srv("lan-row").hidden = !lan;
        srv("save").textContent = srv("enable").checked ? "保存并启用" : "保存";
    }

    function editServer(item) {
        serverNotice("");
        serverDraft = {item, revision:serverData.revision};
        srv("host").value = item.scope === "wan" ? item.host : "";
        srv("title").textContent = item.id ? "编辑服务端" : "创建服务端";
        for (const key of ["name","type","port","scope","sni","path"]) srv(key).value = item[key] || "";
        if (!item.path) srv("path").value = "/connect";
        srv("enable").checked = !!item.enabled;
        srv("form").hidden = false;
        serverNotice("");
        serverFields();
        serverControls();
        revealEditor(srv("form"));
        srv("name").focus();
    }

    function endServerEdit() {
        serverDraft = null;
        srv("form").hidden = true;
        serverControls();
    }

    async function serverSend(action, options, message) {
        if (serverBusy) return;
        const revision = action === "notify" ? options.srv_revision :
            serverDraft ? serverDraft.revision : serverData.revision;
        ++serverEpoch;
        serverBusy = true;
        serverControls();
        serverNotice("");
        let accepted = false;
        try {
            const result = await request({action:"srv_" + action, srv_revision:revision, ...options});
            accepted = true;
            if (serverDraft && action !== "notify") endServerEdit();
            if (result.notifyFailed) notificationWarning(result, true);
            else serverNotice(message);
        } catch (error) {
            serverNotice(error.message, true);
        }
        try {
            const data = await request();
            syncLan(data.lan_ip);
            showServers(data.servers);
        } catch (error) {
            if (accepted && action !== "notify") serverData = null;
            serverAlert(error.message);
        } finally {
            serverBusy = false;
            serverControls();
            const updated = ++serverEpoch;
            if (accepted) setTimeout(async () => {
                if (serverEpoch !== updated) return;
                try {
                    const data = await request();
                    if (serverEpoch === updated) { syncLan(data.lan_ip); showServers(data.servers); }
                } catch (_) { /* The regular status poll will retry. */ }
            }, 1800);
        }
    }

    async function confirmWAN(item, payload) {
        if (item.scope !== "wan") return true;
        if (!await confirmAction("开放公网入口", "确认在主 WAN IPv4 开放 " + network(item) + " " + item.port + " 端口？\n" +
            "持有凭据的设备可访问整个家庭局域网、NAS、路由器管理地址和公网。")) return false;
        payload.confirm_wan = true;
        return true;
    }

    async function serverAction(action, item) {
        if (serverBusy || serverDraft) return;
        const payload = {id:item.id};
        if (action === "edit") editServer(item);
        if (action === "toggle") {
            payload.enabled = !item.enabled;
            if (!payload.enabled || await confirmWAN(item, payload)) serverSend(action, payload, "已提交入口状态变更。");
        }
        if (action === "delete" && await confirmAction("删除服务端", "确定删除服务端“" + item.name + "”及其凭据？原有连接将中断。"))
            serverSend(action, payload, "服务端已删除。");
        if (action === "reset" && await confirmAction("重置凭据", "确定重置“" + item.name + "”的全部凭据？所有设备都需要重新导入配置。"))
            serverSend(action, payload, "凭据已重置，请重新分享配置。");
        if (action === "share") {
            clearShare();
            draft = {server:item, id:item.id, revision:serverData.revision};
            el("share-title").textContent = "分享服务端";
            el("share-name").textContent = item.name + " · " + serverTypes[item.type] + (item.enabled ? "" : " · 已停用");
            srv("permission").hidden = false;
            share.showModal();
        }
    }

    srv("new").onclick = () => {
        let port = 9443;
        while (serverData.items.some(item => item.port === port) || (saved && port === saved.port)) port += 1000;
        editServer({id:0, type:"ws", scope:"lan", port});
    };
    srv("cancel").onclick = endServerEdit;
    srv("stop").onclick = async () => {
        if (!await confirmAction("停用全部入口", "确定停用全部服务端入口？所有服务端连接将中断。" +
            (serverDraft ? "当前服务端草稿会被丢弃。" : ""))) return;
        endServerEdit();
        serverSend("stop", {}, "已请求停用全部入口。");
    };
    srv("form").onchange = serverFields;
    srv("form").onsubmit = async event => {
        event.preventDefault();
        const item = serverDraft.item;
        const server = {enabled:srv("enable").checked, port:Number(srv("port").value)};
        for (const key of ["name","type","scope"]) server[key] = srv(key).value.trim();
        if (server.scope === "wan") server.host = srv("host").value.trim();
        else if (!lanAddress) return serverNotice("等待路由器获取局域网地址后再保存。", true);
        if (server.type === "ws") server.path = srv("path").value.trim();
        if (server.type === "reality") server.sni = srv("sni").value.trim();
        if (!server.name || new TextEncoder().encode(server.name).length > 64)
            return serverNotice("请输入名称，最多 64 个 UTF-8 字节。", true);
        if (server.scope === "wan" && (!server.host || !/^[a-zA-Z0-9.-]+$/.test(server.host)))
            return serverNotice("请填写分享域名或 IPv4 地址，无需协议或端口。", true);
        if (server.type === "ws" && !/^\/[A-Za-z0-9/_.~-]*$/.test(server.path))
            return serverNotice("路径必须以 / 开头，仅支持英文字母、数字和 / _ . ~ -。", true);
        if (server.type === "reality" && !/^[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/.test(server.sni))
            return serverNotice("请填写支持 TLS 1.3 的公网握手域名。", true);
        if (server.sni && server.host && server.sni.toLowerCase() === server.host.toLowerCase())
            return serverNotice("握手域名必须与分享地址不同。", true);
        const payload = {id:item.id, server};
        if (item.id && (server.type !== item.type || server.scope !== item.scope || (server.scope === "wan" && server.host !== item.host)) &&
            !await confirmAction("重置凭据", "更换协议、监听范围或公网分享地址会重置凭据，所有设备都需重新导入配置。确定继续？")) return;
        if (!server.enabled || await confirmWAN(server, payload)) serverSend("save", payload, "服务端已保存。请通过“分享”获取客户端配置。");
    };

    // Parse locally. Never send a subscription URL, full config, or raw link to the router.
    function base64(text) {
        const binary = atob(text.replace(/-/g, "+").replace(/_/g, "/"));
        return new TextDecoder("utf-8", {fatal:true}).decode(Uint8Array.from(binary, x => x.charCodeAt(0)));
    }

    function fields(obj, keys) {
        requireValue(obj && typeof obj === "object" && !Array.isArray(obj), "节点格式错误。");
        const allowed = keys.split(" ");
        for (const k of Object.keys(obj)) {
            requireValue(k && allowed.includes(k) && obj[k] != null, "包含不支持的选项，请检查配置。");
            if (typeof obj[k] === "string") {
                requireValue(!/[\x00-\x1f\x7f]/.test(obj[k]), "节点字段中包含控制字符。");
            }
        }
    }

    // JSON.parse keeps the last duplicate key. Reject ambiguous JSON before
    // using it in a link, including escaped aliases such as "t\u0079pe".
    function nodeJSON(text) {
        const value = JSON.parse(text), stack = [];
        const token = /"(?:[^"\\]|\\.)*"(\s*:)?|[{}]/g;
        let match;
        while ((match = token.exec(text))) {
            if (match[0] === "{") stack.push(new Set());
            else if (match[0] === "}") stack.pop();
            else if (match[1]) {
                const key = JSON.parse(match[0].slice(0, -match[1].length));
                const names = stack[stack.length - 1];
                requireValue(!names.has(key), "节点 JSON 中有重复字段。");
                names.add(key);
            }
        }
        return value;
    }

    const tlsExtras = "min_version max_version disable_sni handshake_timeout cipher_suites curve_preferences";
    const transportExtras = "headers idle_timeout ping_timeout permit_without_stream";
    const hyExtras = "hop_interval_max bbr_profile disable_chrome_parrot brutal_debug idle_timeout keep_alive_period " +
        "stream_receive_window connection_receive_window max_concurrent_streams initial_packet_size disable_path_mtu_discovery";
    const obfsExtras = "min_packet_size max_packet_size";

    // Keep the ordinary link usable by other clients. Encode only the fields
    // without a portable URI spelling, never duplicate the endpoint or auth.
    function linkExtras(o) {
        function select(obj, names) {
            const result = {};
            for (const key of names.split(" ")) if (obj && key in obj) result[key] = obj[key];
            return result;
        }
        const extra = select(o, "network " + (o.type === "vless" ? "multiplex" : hyExtras));
        for (const [key, names] of [["tls", tlsExtras], ["transport", transportExtras], ["obfs", obfsExtras]]) {
            const data = select(o[key], names);
            if (key === "transport" && data.headers && o.transport.type === "ws" && typeof data.headers.Host === "string") {
                data.headers = {...data.headers};
                delete data.headers.Host;
                if (!Object.keys(data.headers).length) delete data.headers;
            }
            if (Object.keys(data).length) extra[key] = data;
        }
        return extra;
    }

    function applyLinkExtras(o, encoded) {
        requireValue(/^[a-z0-9_-]+$/i.test(encoded), "分享链接中的扩展参数格式有误。");
        const extra = nodeJSON(base64(encoded));
        fields(extra, "tls network " + (o.type === "vless" ? "transport multiplex" : "obfs " + hyExtras));
        for (const [key, names] of [["tls", tlsExtras], ["transport", transportExtras], ["obfs", obfsExtras]]) {
            if (!(key in extra)) continue;
            fields(extra[key], names);
            requireValue(o[key] && Object.keys(extra[key]).length, "扩展参数与链接中的协议或传输方式不符。");
            if (key === "transport" && extra[key].headers && o[key].headers) {
                requireValue(typeof extra[key].headers === "object" && !Array.isArray(extra[key].headers) &&
                    !Object.keys(extra[key].headers).some(k => k.toLowerCase() === "host"), "分享链接中有重复的 Host。");
                extra[key].headers = {...extra[key].headers, ...o[key].headers};
            }
            Object.assign(o[key], extra[key]);
            delete extra[key];
        }
        Object.assign(o, extra);
    }

    function readTransport(o, q) {
        const type = q.type || "tcp";
        const options = {
            tcp:"", ws:"path host ed eh", http:"path host method", httpupgrade:"path host",
            grpc:"serviceName mode", quic:"quicSecurity key"
        };
        requireValue(Object.prototype.hasOwnProperty.call(options, type), "不支持此传输方式。");
        for (const key of "path host ed eh method serviceName mode quicSecurity key".split(" ")) {
            requireValue(!(key in q) || options[type].split(" ").includes(key), "传输参数与传输方式不符。");
        }
        if (type === "tcp") return;
        const tr = o.transport = {type};
        if ("path" in q) tr.path = q.path;
        if ("host" in q) {
            if (type === "ws") tr.headers = {Host:q.host};
            else tr.host = type === "http" ? q.host.split(",") : q.host;
        }
        if ("method" in q) tr.method = q.method;
        if ("serviceName" in q) tr.service_name = q.serviceName;
        if ("ed" in q) tr.max_early_data = linkNumber(q.ed);
        if ("eh" in q) tr.early_data_header_name = q.eh;
        requireValue(!q.mode || q.mode === "gun", "不支持此 gRPC 模式。");
        requireValue((!q.quicSecurity || q.quicSecurity === "none") && !q.key, "QUIC 不支持额外加密。");
    }

    function linkNumber(value) {
        requireValue(/^\d+$/.test(value) && Number.isSafeInteger(Number(value)), "请检查链接中的数值。");
        return Number(value);
    }

    function readHysteria(o, q) {
        if ("obfs" in q || "obfs-password" in q) o.obfs = {type:q.obfs, password:q["obfs-password"]};
        if ("mport" in q) {
            o.server_ports = q.mport.split(",").map(part => {
                const match = /^(\d{1,5})(?:[:-](\d{1,5}))?$/.exec(part);
                requireValue(match, "请检查 Hysteria 2 跳跃端口。");
                return match[1] + ":" + (match[2] || match[1]);
            });
        }
        if ("hop-interval" in q) o.hop_interval = /^\d+$/.test(q["hop-interval"]) ? q["hop-interval"] + "s" : q["hop-interval"];
        if ("upmbps" in q) o.up_mbps = linkNumber(q.upmbps);
        if ("downmbps" in q) o.down_mbps = linkNumber(q.downmbps);
    }

    function vmessLink(text) {
        const v = JSON.parse(base64(text.slice(8)));
        fields(v, "v ps add port id aid scy net type host path tls sni alpn fp");
        requireValue(!v.type || v.type === "none", "不支持此 VMess 伪装方式。");
        return linkedNode({
            type:"vmess", tag:v.ps || "", server:v.add, server_port:Number(v.port),
            uuid:v.id, alter_id:Number(v.aid || 0), security:v.scy || "auto"
        }, {type:v.net, path:v.path, host:v.host, security:v.tls, sni:v.sni, alpn:v.alpn, fp:v.fp});
    }

    class NeedCertificate extends Error {
        constructor(pem) {
            super("请提供链接对应的公开证书，或改用通用链接。");
            this.pem = pem;
        }
    }

    function linkedNode(o, q, proof, pem) {
        const security = q.security || (tlsOnly(o.type) ? "tls" : "none");
        requireValue(["tls", "none", "reality"].includes(security) && (!tlsOnly(o.type) || security === "tls"), "不支持此连接安全选项。");
        requireValue(security === "reality" || !(q.pbk || q.sid), "Reality 参数与安全设置不符。");
        requireValue(security !== "none" || !(q.sni || q.alpn || q.fp), "请明确指定 TLS 或 Reality。");
        if ("pinSHA256" in q || "pcs" in q || "bt10spki" in q || pem !== undefined) {
            requireValue(security === "tls" && ["vless","hysteria2"].includes(o.type) &&
                (!("bt10spki" in q) || q.bt10spki), "请检查证书校验参数。");
            for (const key of ["pinSHA256", "pcs"]) {
                if (!(key in q)) continue;
                const value = q[key];
                requireValue(validFingerprint(value) || /^[0-9a-f]{64}$/i.test(value), "请检查证书 SHA-256 指纹。");
                const hash = value.toUpperCase().replace(/:/g, "").match(/../g).join(":");
                requireValue(!o.bt10_cert_sha256 || o.bt10_cert_sha256 === hash, "链接中的证书指纹不一致。");
                o.bt10_cert_sha256 = hash;
            }
            if (!q.bt10spki || pem !== undefined) {
                requireValue(o.bt10_cert_sha256 && (pem === undefined || pem),
                    "缺少完整的证书或证书 SHA-256 指纹。");
                if (!proof) throw new NeedCertificate(pem);
                requireValue(proof.fingerprint === o.bt10_cert_sha256 && (!q.bt10spki || proof.pin === q.bt10spki),
                    "公开证书与链接中的指纹或公钥不匹配。");
                q.bt10spki = proof.pin;
            }
        }
        if (security !== "none") {
            const tls = o.tls = {enabled:true};
            if (q.sni) tls.server_name = q.sni;
            if (q.bt10spki) tls.certificate_public_key_sha256 = [q.bt10spki];
            if (q.alpn) {
                requireValue(!/[^\x20-\x7e]/.test(q.alpn), "ALPN 仅支持可见 ASCII 字符。");
                tls.alpn = q.alpn.split(",").map(a => a.trim());
            }
            if (q.fp || security === "reality") tls.utls = {enabled:true, fingerprint:q.fp || "chrome"};
            if (security === "reality") {
                tls.reality = {enabled:true, public_key:q.pbk};
                if ("sid" in q) tls.reality.short_id = q.sid;
            }
        }
        if (o.type === "vless") {
            readTransport(o, q);
            if ("packetEncoding" in q) o.packet_encoding = q.packetEncoding;
            if ("flow" in q) o.flow = q.flow;
        } else if (o.type === "hysteria2") {
            readHysteria(o, q);
        } else if (q.type === "ws") {
            o.transport = {type:"ws", path:q.path || "/"};
            if (q.host) o.transport.headers = {Host:q.host};
        }
        if ("bt10" in q) applyLinkExtras(o, q.bt10);
        return o;
    }

    function encode64(text, urlSafe) {
        const bytes = new TextEncoder().encode(text);
        let data = "";
        for (let i = 0; i < bytes.length; i += 16384) data += String.fromCharCode(...bytes.subarray(i, i + 16384));
        const encoded = btoa(data);
        return urlSafe ? encoded.replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "") : encoded;
    }

    function validFingerprint(text) {
        return typeof text === "string" && /^(?:[0-9a-f]{2}:){31}[0-9a-f]{2}$/i.test(text);
    }

    function exportLink(o) {
        validateNode(o);
        const tls = o.tls || {}, reality = tls.reality, tr = o.transport;
        const host = tr && tr.type === "ws" && tr.headers && tr.headers.Host;
        const fp = tls.utls && tls.utls.fingerprint;
        const alpn = tls.alpn && tls.alpn.join(",");
        if (o.type === "vmess") {
            const vm = {
                v:"2", ps:o.tag || "", add:o.server, port:String(o.server_port), id:o.uuid,
                aid:String(o.alter_id || 0), scy:o.security || "auto", net:tr ? tr.type : "tcp",
                type:"none", host, path:tr && tr.path, tls:tls.enabled ? "tls" : "",
                sni:tls.server_name, alpn, fp
            };
            return "vmess://" + encode64(JSON.stringify(vm), false);
        }
        let proto = o.type, user;
        const q = new URLSearchParams();
        if (optionalAuth(o.type)) {
            proto = o.type === "socks" ? "socks5" : tls.enabled ? "https" : "http";
            user = encodeURIComponent(o.username || "");
            if (o.password) user += ":" + encodeURIComponent(o.password);
        } else if (o.type === "shadowsocks") {
            proto = "ss";
            user = o.method.startsWith("2022-") ?
                o.method + ":" + encodeURIComponent(o.password) : encode64(o.method + ":" + o.password, true);
        } else {
            user = encodeURIComponent(o.uuid || o.password);
        }
        if (o.type === "vless") q.set("encryption", "none");
        if (o.type === "vless" || o.type === "trojan") {
            q.set("security", reality ? "reality" : tls.enabled ? "tls" : "none");
            q.set("type", tr ? tr.type : "tcp");
            if (reality) q.set("headerType", "none");
        }
        if (o.type === "hysteria2") {
            q.set("security", "tls");
            q.set("insecure", "0");
        }
        if ("flow" in o) q.set("flow", o.flow);
        if ("packet_encoding" in o) q.set("packetEncoding", o.packet_encoding);
        if ("tcp_fast_open" in o) q.set("tfo", o.tcp_fast_open ? "1" : "0");
        if (tr) {
            if ("path" in tr) q.set("path", tr.path);
            if (typeof host === "string") q.set("host", host);
            if (tr.host) q.set("host", Array.isArray(tr.host) ? tr.host.join(",") : tr.host);
            if ("service_name" in tr) q.set("serviceName", tr.service_name);
            if ("method" in tr) q.set("method", tr.method);
            if ("max_early_data" in tr) q.set("ed", tr.max_early_data);
            if ("early_data_header_name" in tr) q.set("eh", tr.early_data_header_name);
        }
        if (o.type === "hysteria2") {
            if (o.server_ports) q.set("mport", o.server_ports.map(x => x.replace(":", "-")).join(","));
            if (o.hop_interval) q.set("hop-interval", o.hop_interval);
            if ("up_mbps" in o) q.set("upmbps", o.up_mbps);
            if ("down_mbps" in o) q.set("downmbps", o.down_mbps);
            if (o.obfs) {
                q.set("obfs", o.obfs.type);
                q.set("obfs-password", o.obfs.password);
            }
        }
        if (o.type === "vless" || o.type === "hysteria2") {
            const extra = linkExtras(o);
            if (Object.keys(extra).length) q.set("bt10", encode64(JSON.stringify(extra), true));
        }
        if (tls.server_name) q.set("sni", tls.server_name);
        if (tls.certificate_public_key_sha256) {
            if (o.bt10_cert_sha256) {
                q.set("pinSHA256", o.bt10_cert_sha256);
                q.set("pcs", o.bt10_cert_sha256.replace(/:/g, "").toLowerCase());
            }
            q.set("bt10spki", tls.certificate_public_key_sha256[0]);
        }
        if (alpn) q.set("alpn", alpn);
        if (fp) q.set("fp", fp);
        if (reality) {
            q.set("pbk", reality.public_key);
            if ("short_id" in reality) q.set("sid", reality.short_id);
        }
        const server = o.server.includes(":") ? "[" + o.server + "]" : o.server;
        return proto + "://" + (user ? user + "@" : "") + server + ":" + o.server_port +
            (o.type === "hysteria2" ? "/" : "") +
            (q.toString() ? "?" + q.toString().replace(/\+/g, "%20") : "") +
            (o.tag ? "#" + encodeURIComponent(o.tag) : "");
    }

    // Notes belong to the imported draft only. Do not persist source links,
    // client-specific hints or a second copy of the credentials.
    const importNotes = new WeakMap();

    function shadowAddress(encoded) {
        const data = decodeURIComponent(encoded);
        const invalid = "小火箭链接中的 UUID、地址或端口无效。";
        requireValue(data.length <= 512 && /^[a-z0-9+/_-]+={0,2}$/i.test(data), invalid);
        const address = base64(data);
        requireValue(encode64(address, true) === data.replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, ""), invalid);
        // An empty encryption label is common, e.g. Base64(":UUID@host:port").
        // Match the whole value before URL parsing, which strips some controls.
        const match = /^(?:(?:none)?:)?([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}@(?:[a-z0-9.-]+|\[[0-9a-f:.]+\]):[0-9]{1,5})$/i.exec(address);
        requireValue(match, invalid);
        return match[1];
    }

    function shadowOptions(o, q) {
        const notes = [];
        const duplicate = "小火箭链接中有重复或冲突的参数。";
        requireValue(!("bt10" in q), duplicate);
        for (const flag of ["tls", "udp", "mux", "h2"])
            requireValue(!(flag in q) || /^[01]$/.test(q[flag]), "请检查小火箭链接的开关参数。");
        if ("remarks" in q) {
            requireValue(!o.tag || q.remarks === o.tag, duplicate);
            o.tag = q.remarks;
        }
        if ("obfs" in q) {
            requireValue(!("type" in q), duplicate);
            const type = q.obfs.toLowerCase();
            q.type = type === "none" ? "tcp" : type === "websocket" ? "ws" : type;
        }
        if ("tls" in q) {
            requireValue(!("security" in q), duplicate);
            q.security = q.tls === "0" ? "none" : q.pbk ? "reality" : "tls";
        }
        if (q.fp) {
            if (/^chrome\d{1,3}$/i.test(q.fp)) {
                notes.push(q.fp + " 使用内核自带的 Chrome 指纹，版本可能不同。");
                q.fp = "chrome";
            } else q.fp = q.fp.toLowerCase();
        }
        if (q.h2 === "1" && !("alpn" in q)) {
            requireValue(q.type !== "quic", "QUIC 不支持 HTTP/2，请检查链接中的 h2 开关。");
            // HTTP Upgrade and WebSocket start with an HTTP/1.1 handshake.
            // Advertising h2 here can make a working node fail to connect.
            const upgrade = q.type === "httpupgrade" || q.type === "ws";
            if (upgrade) notes.push("升级握手使用 HTTP/1.1，已忽略 h2 开关。");
            if (q.security === "tls" || q.security === "reality")
                q.alpn = upgrade ? "http/1.1" : q.type === "grpc" ? "h2" : "h2,http/1.1";
        }
        if (q.udp === "0") o.network = "tcp"; // Default includes TCP and UDP.
        if (q.mux === "1") {
            o.multiplex = {enabled:true, protocol:"h2mux"};
            notes.push("多路复用采用 h2mux，请确认服务端支持。");
        }
        for (const key of ["remarks", "obfs", "tls", "udp", "mux", "h2"]) delete q[key];
        if (notes.length) importNotes.set(o, "小火箭导入提示 · " + notes.join(""));
    }

    function shareLink(text, proof) {
        // URLSearchParams would replace malformed UTF-8 with U+FFFD.
        decodeURIComponent(text);
        // The official Hysteria URI permits a port list directly after the
        // hostname. Temporarily substitute the first port for the URL parser.
        let ranges;
        text = text.replace(/^(hy(?:steria)?2:\/\/[^/?#@]*@(?:\[[\da-f:.]+\]|[\w.-]+):)(\d{1,5})([-,][\d,-]+)(?=[/?#]|$)/i,
            (_, prefix, first, rest) => {
                ranges = first + rest;
                return prefix + first;
            });
        // URL strips tabs and line breaks, potentially turning a second credential into a display name.
        requireValue(!/[\x00-\x1f\x7f]| -> |:\/\/.*:\/\//.test(text), "请一次导入一个节点。");
        if (text.startsWith("vmess://")) return vmessLink(text);
        if (text.startsWith("ss://") && !text.split("#")[0].includes("@")) {
            const [encoded, tag] = text.slice(5).split("#");
            const data = base64(encoded);
            const split = data.lastIndexOf("@");
            requireValue(split > 0, "无法解析 Shadowsocks 链接。");
            text = "ss://" + encodeURIComponent(data.slice(0, split)) + data.slice(split) + "#" + (tag || "");
        }
        const shadow = /^vless:\/\/([^?#@]+)([?#].*)?$/i.exec(text);
        if (shadow) text = "vless://" + shadowAddress(shadow[1]) + (shadow[2] || "");
        // Preserve explicit 80/443 ports and the original host for HTTP proxy URIs.
        const web = /^https?:\/\//i.test(text);
        const url = new URL(web ? text.replace(/^http/i, "proxy") : text);
        const proto = web ? text.slice(0, text.indexOf(":")).toLowerCase() : url.protocol.slice(0, -1);
        const type = proto === "ss" ? "shadowsocks" : proto === "hy2" ? "hysteria2" :
            proto === "socks5" ? "socks" : proto === "https" ? "http" : proto;
        requireValue(["vless", "trojan", "hysteria2", "shadowsocks", "socks", "http"].includes(type) &&
            (!url.pathname || url.pathname === "/") && (url.port || type === "hysteria2"),
            "请提供带端口的单个节点链接，不支持订阅网址。");
        const o = {type:type, server:url.hostname.replace(/^\[|\]$/g, ""),
            server_port:Number(url.port || 443), tag:decodeURIComponent(url.hash.slice(1))};
        let user = decodeURIComponent(url.username);
        let password = decodeURIComponent(url.password);
        if (proto === "socks" && user && !url.password && !text.slice(8).split("@")[0].includes(":")) {
            // v2rayN and v2rayNG use base64url(user:password) under socks://.
            const auth = base64(user);
            const split = auth.indexOf(":");
            requireValue(split > 0 || auth === ":", "无法解析 SOCKS5 凭据。");
            user = auth.slice(0, split);
            password = auth.slice(split + 1);
        }
        const q = Object.create(null);
        for (const [k, v] of url.searchParams) {
            requireValue(q[k] === undefined, "分享链接中有重复参数。");
            q[k] = v;
        }
        if (ranges) {
            requireValue(!("mport" in q), "分享链接中有重复的跳跃端口。");
            q.mport = ranges;
        }
        // Normalize equivalent names, never let an alias override an explicit value.
        for (const [alias, key] of [["peer","sni"], ["serverName","sni"], ["publicKey","pbk"],
                ["shortId","sid"], ["fingerprint","fp"], ["pinsha256","pinSHA256"],
                ["packet_encoding","packetEncoding"], ["packet-encoding","packetEncoding"],
                ["service_name","serviceName"], ["max_early_data","ed"], ["early_data_header_name","eh"],
                ["ports","mport"], ["server_ports","mport"], ["obfs_password","obfs-password"],
                ["hop_interval","hop-interval"], ["hopInterval","hop-interval"],
                ["up_mbps","upmbps"], ["down_mbps","downmbps"], ["allowInsecure","insecure"]]) {
            if (!(alias in q)) continue;
            requireValue(!(key in q), "分享链接中有重复参数。");
            q[key] = q[alias];
            delete q[alias];
        }
        if (shadow) shadowOptions(o, q);
        if (q.type === "raw") q.type = "tcp";
        if (q.type === "h2") q.type = "http";
        if (q.pbk && !("security" in q)) q.security = "reality";
        const pem = q.cert;
        delete q.cert;
        const common = "security sni alpn insecure pinSHA256 pcs bt10spki bt10";
        if (type === "vless") {
            fields(q, common + " type encryption flow fp pbk sid host path headerType method ed eh serviceName mode " +
                "packetEncoding quicSecurity key tfo");
            if ("tfo" in q) {
                requireValue(/^[01]$/.test(q.tfo), "请检查 TCP 快速打开参数。");
                o.tcp_fast_open = q.tfo === "1";
            }
        } else if (type === "hysteria2") {
            fields(q, common + " obfs obfs-password mport hop-interval upmbps downmbps");
        } else {
            // For completeLink's internal round trip of saved legacy profiles.
            fields(q, "type security sni fp alpn host path");
        }
        requireValue((!q.encryption || q.encryption === "none") && (!q.headerType || q.headerType === "none")
            && (!("insecure" in q) || q.insecure === "0" || q.insecure === "false"),
            "不支持此加密选项或跳过证书验证。");
        if (type === "shadowsocks") {
            const credentials = url.password ? user + ":" + decodeURIComponent(url.password) :
                user.includes(":") ? user : base64(user);
            const i = credentials.indexOf(":");
            requireValue(i > 0, "无法解析 Shadowsocks 凭据。");
            o.method = credentials.slice(0, i);
            o.password = credentials.slice(i + 1);
        } else if (optionalAuth(type)) {
            if (type === "socks") o.version = "5";
            if (user) o.username = user;
            if (password) o.password = password;
            if (proto === "https") {
                requireValue(!q.security || q.security === "tls", "HTTPS 代理必须启用 TLS。");
                q.security = "tls";
            }
        } else if (type === "hysteria2") {
            // Preserve the separator even for a userpass with an empty password.
            const auth = text.slice(text.indexOf("://") + 3).split(/[/?#]/)[0];
            requireValue(auth.includes("@"), "缺少 Hysteria 2 密码。");
            o.password = decodeURIComponent(auth.slice(0, auth.lastIndexOf("@")));
        } else {
            requireValue(!url.password && !(type === "vless" && /^vless:\/\/[^@]*:/i.test(text.split("@")[0])),
                "凭据中的特殊字符需要 URL 编码。");
            o[type === "vless" ? "uuid" : "password"] = user;
        }
        return linkedNode(o, q, proof, pem);
    }

    function validOption(id, value) {
        return Array.from(el(id).options).some(option => option.value === value);
    }

    function canonicalHost(host) {
        return host.includes(":") ? new URL("http://[" + host + "]/").hostname : host.toLowerCase();
    }

    function checkHops(outbound, via) {
        const host = value => {
            const name = value.replace(/\.$/, "");
            // Match literal IPv4 and its IPv4-mapped IPv6 spelling as the same peer.
            return canonicalHost(/^\d+\.\d+\.\d+\.\d+$/.test(name) ? "::ffff:" + name : name);
        };
        if (host(outbound.server) === host(via.server)) {
            const ranges = n => n.server_ports ? n.server_ports.map(r => r.split(":").map(Number)) :
                [[n.server_port, n.server_port]];
            const peer = ranges(via);
            requireValue(!ranges(outbound).some(([lo, hi]) => peer.some(([left, right]) => lo <= right && left <= hi)),
                "出口和中转地址相同，端口或跳跃范围重叠。");
        }
        const quic = outbound.type === "hysteria2" || (outbound.transport && outbound.transport.type === "quic");
        const network = quic ? "udp" : "tcp";
        requireValue(!(quic && via.type === "http") && (!via.network || [].concat(via.network).includes(network)),
            "此出口需要支持 " + network.toUpperCase() + " 的中转节点。");
    }

    function importNode(text, proof) {
        requireValue(text.length > 0 && text.length <= (text.startsWith("{") ? 24576 : 131072), "请检查节点长度。");
        if (text.startsWith("{")) return importedNode(nodeJSON(text));
        requireValue(!/[\x00-\x1f\x7f]/.test(text), "请逐条导入节点，双跳请使用完整双跳链接。");
        if (text.includes(" -> ")) {
            const parts = text.split(" -> ");
            requireValue(parts.length === 2 && parts.every(s => /^\S+:\/\/\S+$/.test(s)), "请检查双跳链接。");
            text = "bt10://chain?" + new URLSearchParams({v:"1", outbound:parts[0], relay:parts[1]});
        }
        if (text.startsWith("bt10://")) {
            decodeURIComponent(text);
            const url = new URL(text);
            const params = url.searchParams;
            requireValue(importer === exit && text.startsWith("bt10://chain?") && !url.hash &&
                Array.from(params).length === 3 && params.get("v") === "1" &&
                params.get("outbound") && params.get("relay"), "请从出口节点导入完整的双跳链接。");
            // Only two ordinary proxy URIs. No nested profiles, rules, or server-side fetches.
            function hop(name) {
                try {
                    return importedLink(params.get(name));
                } catch (e) {
                    if (e instanceof NeedCertificate) throw new Error("请分别导入带证书的节点，或使用完整双跳链接。");
                    throw e;
                }
            }
            const outbound = hop("outbound");
            const via = hop("relay");
            checkHops(outbound, via);
            return {outbound, relay:via};
        }
        return importedLink(text, proof);
    }

    function importedLink(text, proof) {
        requireValue(/^(?:vless|hy2|hysteria2):\/\//i.test(text), "仅支持导入 VLESS 或 Hysteria 2 节点。");
        return importedNode(shareLink(text, proof));
    }

    function importedNode(o) {
        requireValue(o && ["vless", "hysteria2"].includes(o.type), "仅支持导入 VLESS 或 Hysteria 2 节点。");
        // sing-box accepts a scalar for Listable values. Normalize the editor's
        // representation only on import, never modify an existing saved node.
        function asList(obj, names) {
            for (const key of names.split(" ")) if (obj && typeof obj[key] === "string") obj[key] = [obj[key]];
        }
        asList(o.tls, "alpn cipher_suites curve_preferences certificate_public_key_sha256");
        asList(o, "server_ports");
        // Native Hysteria 2 also accepts ranges without a primary port.
        if (o.type === "hysteria2" && !("server_port" in o) && Array.isArray(o.server_ports) &&
            typeof o.server_ports[0] === "string") o.server_port = Number(o.server_ports[0].split(":")[0]);
        if (o.transport && o.transport.type === "http") asList(o.transport, "host");
        if (typeof o.bt10_cert_sha256 === "string") o.bt10_cert_sha256 = o.bt10_cert_sha256.toUpperCase();
        if (o.tls && o.tls.insecure === false) delete o.tls.insecure;
        if (o.tls && o.tls.enabled === false && Object.keys(o.tls).length === 1) delete o.tls;
        if (o.multiplex && o.multiplex.enabled === false && Object.keys(o.multiplex).length === 1) delete o.multiplex;
        if (o.multiplex && o.multiplex.enabled === true && !("protocol" in o.multiplex)) o.multiplex.protocol = "h2mux";
        validateNode(o);
        if (Array.isArray(o.network)) {
            if (o.network.length === 1) o.network = o.network[0];
            else delete o.network;
        }
        return o;
    }

    function nodeString(value, max, empty = false) {
        return typeof value === "string" && (empty || value.length > 0) && !/[\x00-\x1f\x7f\uD800-\uDFFF]/u.test(value) &&
            new TextEncoder().encode(value).length <= max;
    }

    function validNodeList(list, check) {
        return Array.isArray(list) && list.length > 0 && list.length <= 32 && list.every(check);
    }

    function nodeNumbers(o, names, min, max) {
        for (const k of names.split(" ")) {
            requireValue(!(k in o) || (Number.isInteger(o[k]) && o[k] >= min && o[k] <= max),
                "请检查 " + k + "，范围为 " + min + " 至 " + max + "。");
        }
    }

    function nodeFlags(o, names) {
        for (const k of names.split(" ")) requireValue(!(k in o) || typeof o[k] === "boolean", k + " 必须为布尔值。");
    }

    function durationMS(value) {
        const parts = typeof value === "string" && /^([1-9][0-9]*)(ms|s|m|h)$/.exec(value);
        const ms = parts && Number(parts[1]) * ({ms:1, s:1000, m:60000, h:3600000})[parts[2]];
        requireValue(Number.isSafeInteger(ms) && Number(parts[1]) <= 2147483647 && ms <= 9223372036854, "时长须为正整数和单位 ms、s、m 或 h。");
        return ms;
    }

    function nodeHost(value) {
        if (!nodeString(value, 253)) return false;
        if (!value.includes(":")) return /^[A-Za-z0-9.-]+$/.test(value);
        if (!/^[0-9a-f:.]+$/i.test(value)) return false;
        try { canonicalHost(value); return true; }
        catch (_) { return false; }
    }

    function validateTransport(tr, allowMask) {
        const names = {
            ws:"path headers max_early_data early_data_header_name", http:"host path method headers idle_timeout ping_timeout",
            httpupgrade:"host path headers", grpc:"service_name idle_timeout ping_timeout permit_without_stream", quic:""
        };
        const token = s => nodeString(s, 128) && /^[!#$%&'*+.^_`|~a-z0-9-]+$/i.test(s);
        requireValue(typeof tr.type === "string" && Object.prototype.hasOwnProperty.call(names, tr.type), "不支持此传输方式。");
        fields(tr, "type " + names[tr.type]);
        for (const key of ["path", "service_name"]) {
            if (key in tr) requireValue(nodeString(tr[key], 1024, true), "请检查传输路径或服务名。");
        }
        for (const key of ["method", "early_data_header_name"]) {
            if (key in tr) requireValue(token(tr[key]), "请检查 HTTP 方法或早期数据头名称。");
        }
        if ("host" in tr) {
            const hosts = tr.type === "http" ? tr.host : [tr.host];
            requireValue(validNodeList(hosts, s => nodeString(s, 256) && !/[\s,]/.test(s)), "请检查传输 Host。");
        }
        nodeNumbers(tr, "max_early_data", 0, 65535);
        nodeFlags(tr, "permit_without_stream");
        for (const key of ["idle_timeout", "ping_timeout"]) if (key in tr) durationMS(tr[key]);
        if ("headers" in tr) {
            const headers = tr.headers, seen = new Set();
            requireValue(typeof headers === "object" && !Array.isArray(headers) && Object.keys(headers).length <= 32,
                "传输请求头必须为对象，最多 32 组。");
            for (const [key, value] of Object.entries(headers)) {
                const name = key.toLowerCase(), list = Array.isArray(value) ? value : [value];
                requireValue(name !== "host" || tr.type === "ws", "请在专用 Host 栏填写主机名。");
                requireValue(token(key) && !seen.has(name) && !["__proto__", "constructor", "prototype"].includes(name) &&
                    validNodeList(list, s => nodeString(s, 2048, true) && (allowMask || s !== mask)),
                    "请求头名称重复、格式错误或值已隐藏。");
                seen.add(name);
            }
        }
    }

    function validateTLS(tls, type, quic) {
        fields(tls, "enabled server_name utls reality alpn certificate_public_key_sha256 " + tlsExtras);
        requireValue((type === "http" || supportsWS(type) || type === "hysteria2") && tls.enabled === true &&
            (!("server_name" in tls) || nodeHost(tls.server_name)), "请检查 TLS 和服务器名称。");
        nodeFlags(tls, "disable_sni");
        if ("handshake_timeout" in tls) durationMS(tls.handshake_timeout);
        for (const key of ["min_version", "max_version"]) {
            requireValue(!(key in tls) || ["1.0","1.1","1.2","1.3"].includes(tls[key]), "请检查 TLS 版本。");
        }
        requireValue(!(tls.min_version > tls.max_version), "TLS 最低版本不能超过最高版本。");
        requireValue(!quic || (!tls.utls && !tls.reality && (!tls.max_version || tls.max_version === "1.3")),
            "QUIC 需要 TLS 1.3，不支持 uTLS 或 Reality。");
        for (const key of ["alpn", "curve_preferences", "cipher_suites"]) {
            if (!(key in tls)) continue;
            const list = tls[key];
            requireValue(validNodeList(list, s => typeof s === "string" && /^[\x21-\x2b\x2d-\x7e]{1,255}$/.test(s)) &&
                new Set(list).size === list.length, "请检查 " + key + "，最多 32 项，不能重复或包含空格和逗号。");
            if (key === "curve_preferences") {
                const curves = list.map(s => s.toUpperCase());
                requireValue(curves.every(s => ["P256","P384","P521","X25519","X25519MLKEM768"].includes(s)) &&
                    new Set(curves).size === curves.length, "请检查 TLS 曲线。");
            }
            if (key === "cipher_suites") requireValue(list.every(s => s.length <= 128), "请检查 TLS 密码套件。");
        }
        if ("certificate_public_key_sha256" in tls) {
            const pins = tls.certificate_public_key_sha256;
            requireValue((type === "vless" || type === "hysteria2") && !tls.reality &&
                Array.isArray(pins) && pins.length === 1 && typeof pins[0] === "string" &&
                /^[A-Za-z0-9+/]{43}=$/.test(pins[0]) && btoa(atob(pins[0])) === pins[0],
                "请提供单个 Base64 格式的证书公钥 SHA-256。");
        }
        if ("utls" in tls) {
            fields(tls.utls, "enabled fingerprint");
            requireValue(tls.utls.enabled === true && tls.utls.fingerprint && validOption("fp", tls.utls.fingerprint),
                "不支持此 uTLS 指纹。");
        }
        if ("reality" in tls) {
            const r = tls.reality;
            fields(r, "enabled public_key short_id");
            requireValue(type === "vless" && r.enabled === true && tls.utls && tls.server_name && !tls.disable_sni &&
                typeof r.public_key === "string" && /^[a-z0-9_-]{43}$/i.test(r.public_key) &&
                (!("short_id" in r) || (typeof r.short_id === "string" && /^(?:[a-f0-9]{2}){0,8}$/i.test(r.short_id))),
                "请检查 Reality 的服务器名称、指纹、公钥和 Short ID。");
        }
    }

    function validateHysteria(o, allowMask) {
        if ("server_ports" in o) {
            const previous = [];
            requireValue(validNodeList(o.server_ports, range => {
                const pair = typeof range === "string" && /^(\d{1,5}):(\d{1,5})$/.exec(range);
                if (!pair) return false;
                const a = Number(pair[1]), b = Number(pair[2]);
                if (previous.some(([low, high]) => a <= high && b >= low)) return false;
                previous.push([a, b]);
                return a > 0 && a <= b && b <= 65535 &&
                    ![53, 853, 17891, 17892, 17893, 17894].some(p => p >= a && p <= b);
            }), "请检查跳跃端口，最多 32 段，不能重叠或包含 DNS 和内部服务端口。");
        }
        if ("hop_interval" in o || "hop_interval_max" in o) {
            const low = "hop_interval" in o ? durationMS(o.hop_interval) : 30000;
            requireValue(o.server_ports && low >= 1000 && (!("hop_interval_max" in o) || durationMS(o.hop_interval_max) >= low),
                "请设置跳跃端口并检查跳跃间隔，最小间隔为 1 秒。");
        }
        if ("obfs" in o) {
            const obfs = o.obfs;
            fields(obfs, "type password" + (obfs.type === "gecko" ? " " + obfsExtras : ""));
            requireValue(["salamander", "gecko"].includes(obfs.type) && nodeString(obfs.password, 1024) &&
                (allowMask || obfs.password !== mask), "请检查混淆方式和混淆密码。");
            nodeNumbers(obfs, obfsExtras, 1, 65535);
            requireValue((obfs.min_packet_size || 512) <= (obfs.max_packet_size || 1200), "Gecko 包大小范围有误。");
        }
        requireValue(!("bbr_profile" in o) || ["standard", "conservative", "aggressive"].includes(o.bbr_profile),
            "请检查 BBR 配置。");
        nodeNumbers(o, "up_mbps down_mbps", 0, 10000);
        nodeNumbers(o, "initial_packet_size", 1200, 65535);
        nodeNumbers(o, "max_concurrent_streams", 0, 65535);
        nodeFlags(o, "brutal_debug disable_chrome_parrot disable_path_mtu_discovery");
        for (const key of ["idle_timeout", "keep_alive_period"]) if (key in o) durationMS(o[key]);
        for (const key of ["stream_receive_window", "connection_receive_window"]) {
            const v = o[key];
            const size = typeof v === "string" && /^([1-9]\d*) ?([KMG]?B)$/.exec(v);
            const bytes = size ? Number(size[1]) * (1024 ** ["B","KB","MB","GB"].indexOf(size[2])) : v;
            requireValue(!(key in o) || (Number.isInteger(bytes) && bytes > 0 && bytes <= 2147483647), "请检查 QUIC 接收窗口。");
        }
    }

    function validateNode(o, allowMask = false) {
        const t = o.type, tls = o.tls, tr = o.transport;
        const strings = {
            socks:"username password version", http:"username password", shadowsocks:"method password",
            hysteria2:"password", trojan:"password", vless:"uuid flow packet_encoding", vmess:"uuid security"
        };
        requireValue(typeof t === "string" && Object.prototype.hasOwnProperty.call(strings, t), "请提供单个支持的出站节点。");
        const extras = t === "vless" ? " network multiplex tcp_fast_open" : t === "vmess" ? " alter_id" :
            t === "hysteria2" ? " network server_ports hop_interval up_mbps down_mbps obfs " + hyExtras : "";
        fields(o, "type tag server server_port tls transport bt10_cert_sha256 " + strings[t] + extras);
        if ("bt10_cert_sha256" in o) {
            requireValue(tls && tls.certificate_public_key_sha256 && validFingerprint(o.bt10_cert_sha256),
                "证书指纹必须与证书公钥校验值一起导入。");
        }
        for (const key of ("tag server " + strings[t]).split(" ")) {
            requireValue(!(key in o) || nodeString(o[key], 1024, true), "节点字段应为长度不超过 1024 字节的文本。");
        }
        requireValue(nodeHost(o.server) && Number.isInteger(o.server_port) && o.server_port >= 1 && o.server_port <= 65535,
            "请检查服务器地址和端口。");
        requireValue((optionalAuth(t) || o.uuid || o.password) && (allowMask || (o.uuid !== mask && o.password !== mask)),
            "无法导入缺失或已隐藏的凭据。");
        requireValue(!o.version || o.version === "5", "仅支持 SOCKS5。");
        if (t === "shadowsocks") requireValue(o.method, "缺少加密方式。");
        if ("alter_id" in o) nodeNumbers(o, "alter_id", 0, 65535);
        if ("network" in o) {
            const net = Array.isArray(o.network) ? o.network : [o.network];
            requireValue(net.length && net.every(v => v === "tcp" || v === "udp") && new Set(net).size === net.length,
                "网络类型应为 TCP、UDP 或两者。");
        }
        if ("packet_encoding" in o) requireValue(["", "xudp", "packetaddr"].includes(o.packet_encoding), "不支持此 UDP 编码。");
        nodeFlags(o, "tcp_fast_open");
        requireValue(!("tcp_fast_open" in o) || !tr || tr.type !== "quic", "QUIC 不支持 TCP 快速打开。");
        if ("multiplex" in o) {
            const mux = o.multiplex;
            fields(mux, "enabled protocol max_connections min_streams max_streams padding");
            requireValue(mux.enabled === true && ["h2mux", "smux", "yamux"].includes(mux.protocol) &&
                !(mux.max_streams && (mux.max_connections || mux.min_streams)), "请检查多路复用协议和并发上限。");
            nodeNumbers(mux, "max_connections min_streams max_streams", 0, 65535);
            nodeFlags(mux, "padding");
        }
        if (o.flow) requireValue(o.flow === "xtls-rprx-vision" && !tr && tls && tls.enabled && !o.multiplex,
            "Vision 仅支持 TCP 与 TLS 或 Reality，不能启用多路复用。");
        if ("transport" in o) {
            requireValue(t === "vless" || (supportsWS(t) && tr.type === "ws"), "此协议不支持该传输方式。");
            validateTransport(tr, allowMask);
        }
        const quic = t === "hysteria2" || (tr && tr.type === "quic");
        if (tlsOnly(t) || quic) requireValue(tls && tls.enabled, "此协议必须启用 TLS。");
        if ("tls" in o) validateTLS(tls, t, quic);
        if (t === "hysteria2") validateHysteria(o, allowMask);
        return o;
    }

    const dialog = el("dialog"), importError = el("import-error");
    let importer, scanId = 0;

    function importDialog(editor) {
        clearImport();
        importer = editor;
        el("import-title").textContent = editor === exit ? "导入出口节点" : "导入中转节点";
        dialog.showModal();
    }

    function scanStatus(text) {
        el("scan-status").textContent = text;
        el("scan-status").hidden = !text;
    }

    function cancelScan() {
        scanId++;
        scanStatus("");
    }

    // A new scan replaces the previous candidate, even if decoding fails.
    function clearImport() {
        cancelScan();
        el("source").value = "";
        el("image").value = "";
        resetCertificate();
    }

    function importFailure(message) {
        cancelScan();
        importError.hidden = false;
        importError.textContent = message;
    }

    function scanned(text) {
        cancelScan();
        resetCertificate();
        try {
            const decoded = importNode(text.trim());
            el("source").value = text.trim();
            scanStatus(decoded.relay ? "已识别双跳链接。将同时填入出口和中转。" : "已识别节点。请核对内容后填入表单。");
        } catch (e) {
            if (e instanceof NeedCertificate) {
                el("source").value = text.trim();
                el("import-cert-row").hidden = !!e.pem;
                scanStatus(e.pem ? "已识别内嵌公开证书，填入时会核对指纹。" : e.message);
                return;
            }
            importFailure(e.constructor === Error ? e.message : "二维码中没有可用的节点或双跳链接。");
        }
    }

    el("import").onclick = () => importDialog(exit);
    el("relay-import").onclick = () => importDialog(relay);
    el("cancel").onclick = () => dialog.close();
    el("upload").onclick = () => {
        cancelScan();
        el("image").click();
    };
    el("image").onchange = async () => {
        const file = el("image").files[0];
        el("image").value = "";
        if (!file || !dialog.open) return;
        clearImport();
        const id = scanId;
        scanStatus("正在识别图片…");
        try {
            const text = await window.SBQR.file(file);
            if (scanId === id && dialog.open) scanned(text);
        } catch (e) {
            if (scanId === id && dialog.open) {
                importFailure(e.constructor === Error ? e.message : "图片识别失败，请选择清晰的二维码图片。");
            }
        }
    };
    function resetCertificate() {
        el("import-cert").value = "";
        el("import-cert-row").hidden = true;
        importError.hidden = true;
        importError.textContent = "";
    }
    el("source").oninput = () => {
        // Pasting or typing takes precedence over a pending image decode.
        cancelScan();
        resetCertificate();
        const text = val("source");
        if (/^(vless|hy2|hysteria2):\/\//i.test(text) && /[?&](pcs|pinsha256)=/i.test(text) &&
            !/[?&](bt10spki|cert)=/.test(text)) el("import-cert-row").hidden = false;
    };
    dialog.onclose = () => {
        if (dialog.open) return; // A queued close may follow a rapid reopen.
        clearImport();
        importer = null;
        if (importingNew) {
            importingNew = false;
            if (saved) leaveEditor();
        }
    };
    el("import-form").onsubmit = async event => {
        event.preventDefault();
        cancelScan();
        const id = scanId, text = val("source"), file = el("import-cert").files[0];
        const stale = () => !dialog.open || id !== scanId || text !== val("source") || file !== el("import-cert").files[0];
        try {
            let node;
            try {
                node = importNode(text);
            } catch (e) {
                if (!(e instanceof NeedCertificate)) throw e;
                el("import-cert-row").hidden = !!e.pem;
                requireValue(e.pem || file, e.message);
                requireValue(e.pem || file.size <= 2048, "公开证书最大 2 KiB。");
                const certificate = (e.pem || await file.text()).replace(/\r\n/g, "\n").trim() + "\n";
                if (stale()) return;
                requireValue(certificate.length <= 2048 && publicPEM(certificate), "请只提供一个 PEM 公开证书，不能包含私钥。");
                const proof = await request({action:"cert_pin", certificate});
                if (stale()) return;
                node = importNode(text, proof);
            }
            if (node.relay) {
                exit.fill(node.outbound, false);
                setRelay(true);
                relay.fill(node.relay, false);
            } else {
                if (importer === relay) relaySource.value = "";
                importer.fill(node, false);
            }
            importingNew = false;
            dialog.close();
            change();
            notice(node.relay ? "已填入出口和中转节点。请核对两跳配置。" : "已填入节点。请核对服务器和端口，再检查或保存配置。");
        } catch (e) {
            if (!stale()) importFailure(e.constructor === Error ? e.message : "无法解析，请检查分享链接或出站 JSON。");
        }
    };

    const share = el("share-dialog"), link = el("link"), code = el("code");
    let draft, shareTimer;

    function shareStatus(text, error = false) {
        el("share-status").hidden = !text;
        el("share-status").dataset.alert = error ? "error" : "info";
        el("share-status").textContent = text;
    }

    function clearShare() {
        clearTimeout(shareTimer);
        draft = null;
        el("share-options").hidden = el("share-hop-row").hidden = true;
        el("share-hop").replaceChildren();
        el("share-format").replaceChildren();
        el("download-cert").hidden = el("download-hy2").hidden = el("hy2-help").hidden = true;
        link.value = "";
        srv("fingerprint").value = srv("json").value = "";
        srv("export").hidden = srv("permission").hidden = srv("json").hidden = true;
        code.width = code.height = 1;
        el("share-name").textContent = "";
        el("share-detail").textContent = el("chain-note").textContent = "";
        el("chain-choice").hidden = true;
        el("include-relay").checked = el("include-relay").disabled = false;
        el("share-content").hidden = el("copy").hidden = el("download").hidden = true;
        el("reveal").hidden = el("reveal").disabled = false;
        shareStatus("");
    }

    function closeShare() {
        clearShare();
        if (share.open) share.close();
    }

    function describeChain() {
        el("chain-note").textContent = el("include-relay").checked ?
            "双跳链接和二维码包含出口与中转的两套凭据。请仅在可信设备上导入。" :
            "只分享出口节点。接收方不会获得中转地址和凭据。";
    }
    el("include-relay").onchange = describeChain;

    function shareDialog(editor, stored) {
        const fields = el(editor === exit ? "fields" : "relay-fields");
        if (!stored) for (const control of fields.querySelectorAll("input, select, textarea")) {
            if (!control.reportValidity()) return;
        }
        try {
            clearShare();
            const node = stored ? stored.outbound : editor.node();
            const name = label(node, "");
            draft = {target:stored ? "outbound" : editor.target, node, id:stored ? stored.id : editing,
                revision:saved.revision, stored, source:!stored && pickedRelay()};
            if (editor === exit && (stored ? stored.relay : chained())) {
                el("chain-choice").hidden = false;
                el("include-relay").checked = true;
                describeChain();
            }
            el("share-title").textContent = editor === exit ? "分享出口节点" : "分享中转节点";
            el("share-name").textContent = name + " · " + node.type.toUpperCase();
            share.showModal();
        } catch (e) {
            notice(e.message, true);
        }
    }

    el("share").onclick = () => shareDialog(exit);
    el("relay-share").onclick = () => shareDialog(relay, pickedRelay());
    el("dismiss").onclick = closeShare;
    share.onclose = () => { if (!share.open) clearShare(); };
    async function revealedNode(current, target, original) {
        if (!hasMaskedSecret(original)) return original;
        const response = await request({action:"share", target, id:current.id, revision:current.revision});
        const clear = response.node;
        requireValue(current.id === response.id && clear && !hasMaskedSecret(clear),
            "节点信息已变化，请关闭后重新读取。");
        // Compare with the masked form before using any of the returned secrets.
        const masked = JSON.parse(JSON.stringify(clear));
        if (masked.obfs) masked.obfs.password = mask;
        for (const name of Object.keys(headerValues(masked))) {
            if (name.toLowerCase() !== "host") masked.transport.headers[name] = mask;
        }
        requireValue(sameEndpoint(original, masked), "节点信息已变化，请关闭后重新读取。");
        const node = {...original};
        for (const key of ["uuid", "password"]) if (node[key] === mask) node[key] = clear[key];
        if (node.obfs) node.obfs = clear.obfs;
        if (node.transport) node.transport = clear.transport;
        return node;
    }

    // A QR encodes exactly the copied URI. Refuse to publish it if the
    // importer would silently drop any field, including either TLS pin.
    function completeLink(node) {
        const text = exportLink(node);
        const parsed = validateNode(shareLink(text));
        if (!node.tag && !parsed.tag) delete parsed.tag;
        // URL normalizes IPv6 literals, including embedded dotted IPv4 tails.
        if (node.server.includes(":") && canonicalHost(node.server) === canonicalHost(parsed.server))
            parsed.server = node.server;
        requireValue(sameValue(node, parsed), "分享链接无法完整保留连接信息，请检查节点配置。");
        return text;
    }

    // The default URI preserves every supported option. Other clients can require a
    // specific query dialect, or a different encoding of the userinfo.
    function clientLink(node, format, certificate) {
        const full = completeLink(node);
        if (format === "full") return full;
        if (format === "socks") {
            const address = node.server.includes(":") ? "[" + node.server + "]" : node.server;
            const auth = encode64((node.username || "") + ":" + (node.password || ""), true);
            const text = "socks://" + auth + "@" + address + ":" + node.server_port +
                (node.tag ? "#" + encodeURIComponent(node.tag) : "");
            const parsed = shareLink(text);
            requireValue(parsed.username === node.username && parsed.password === node.password,
                "此账号不适合 Base64 SOCKS 格式。");
            return text;
        }
        const uri = new URL(full);
        const q = uri.searchParams;
        // Never omit the only pin. Client-specific variants require the
        // full leaf fingerprint before dropping the custom SPKI field.
        if (q.has("bt10spki")) {
            requireValue(q.has("pcs") && q.has("pinSHA256"), "缺少证书指纹，请使用完整链接。");
            q.delete("bt10spki");
        }
        if (node.type === "vless") {
            q.delete("headerType");
            q.delete("pinSHA256");
            if (format === "nekobox") q.set("cert", certificate);
        } else if (format === "hy2") {
            uri.protocol = "hy2:";
            q.delete("security");
            // Some parsers enable insecure mode when only pinSHA256 is present.
        }
        return uri.href.replace(/\+/g, "%20");
    }

    function usesExtension(node) {
        return editableType(node.type) && Object.keys(linkExtras(node)).length > 0;
    }

    function supportsStandard(node) {
        if (usesExtension(node)) return false;
        return !(node.tls && node.tls.certificate_public_key_sha256) || !!node.bt10_cert_sha256;
    }

    function formatOptions(node, certificate) {
        const choices = [["full", "通用链接 · 完整参数"]];
        if (supportsStandard(node)) {
            if (node.type === "vless" && (node.bt10_cert_sha256 || node.tls && node.tls.reality)) {
                choices.push(["standard", "VLESS · v2rayN / Mihomo"]);
                if (certificate && node.transport) choices.push(["nekobox", "NekoBox · 内嵌公开证书"]);
            }
            if (node.type === "hysteria2") {
                if (node.bt10_cert_sha256) choices.push(["standard", "Hysteria 2 · v2rayN / Mihomo"]);
                choices.push(["hy2", "Hysteria 2 · hy2:// 短前缀"]);
            }
        }
        if (node.type === "socks" && (!node.username && !node.password ||
                node.username && !node.username.includes(":") && node.password))
            choices.push(["socks", "SOCKS · v2rayN / v2rayNG"]);
        return choices;
    }

    function setChoices(select, choices) {
        select.replaceChildren(...choices.map(([value, label]) => new Option(label, value)));
        select.value = choices[0][0];
    }

    function updateShareFormat() {
        if (!draft || !draft.outbound) return;
        const hop = val("share-hop"), format = val("share-format");
        const node = draft[hop];
        code.width = code.height = 1;
        code.hidden = el("download").hidden = el("copy").hidden = true;
        link.value = "";
        shareStatus("");
        try {
            let text, message;
            if (hop === "pair") {
                const exitURI = completeLink(draft.outbound), relayURI = completeLink(draft.relay);
                if (format === "full") {
                    text = "bt10://chain?" + new URLSearchParams({v:"1", outbound:exitURI, relay:relayURI});
                    message = "包含两套凭据。其他客户端可切换到单独的出口或中转。";
                } else if (format === "hiddify") {
                    text = exitURI + " -> " + relayURI;
                    message = "请粘贴整行到 Hiddify，核对两跳均已识别，连接顺序为中转 → 出口。";
                } else {
                    text = exitURI + "\n" + relayURI;
                    message = "可批量粘贴为两个独立节点。请在客户端指定第二个节点为中转。";
                }
            } else {
                text = clientLink(node, format, draft.certificate);
                message = {
                    full: usesExtension(node) ? "包含扩展参数。建议在此页面导入，其他客户端可能忽略高级设置。" :
                        node.bt10_cert_sha256 ? "包含证书指纹和公钥校验值，可在此页面重新导入。" :
                        "链接与二维码包含同一份完整连接信息。",
                    standard: "使用客户端原生参数。要在此页面重新导入，请选通用链接。",
                    nekobox: "链接包含公开证书。仅适用于支持 cert 参数的客户端。",
                    hy2: "短前缀链接，适合要求 hy2:// 的客户端。",
                    socks: "账号和密码按 SOCKS 分享格式编码，请妥善保管。"
                }[format];
                if (draft.relay) message = (hop === "relay" ? "仅含中转。" : "仅含出口。") + message;
            }
            requireValue(text && text.length <= 131072, "链接过长，请分开分享节点。");
            el("share-detail").textContent = message;
            link.value = text;
            el("copy").hidden = false;
            try {
                window.SBQR.draw(code, text);
                code.hidden = el("download").hidden = false;
            } catch (_) {
                shareStatus("二维码生成失败或内容过长，请复制完整链接。", true);
            }
        } catch (e) {
            el("share-detail").textContent = "";
            shareStatus(e.constructor === Error ? e.message : "无法转换此链接格式。", true);
        }
    }

    function updateShareHop() {
        if (!draft || !draft.outbound) return;
        const hop = val("share-hop");
        let choices;
        if (hop === "pair") {
            choices = [["full", "完整双跳"], ["lines", "批量导入 · 每行一个节点"]];
            if ([draft.outbound, draft.relay].some(usesExtension)) choices.pop();
            else if ([draft.outbound, draft.relay].every(n => !n.tls || (!n.tls.certificate_public_key_sha256 &&
                !(n.type === "http" && (n.tls.alpn || n.tls.utls)))))
                choices.push(["hiddify", "Hiddify · 双跳文本"]);
        } else choices = formatOptions(draft[hop], draft.certificate);
        setChoices(el("share-format"), choices);
        el("share-format-row").hidden = choices.length === 1;
        el("share-options").hidden = choices.length === 1 && !draft.relay;
        updateShareFormat();
    }
    el("share-hop").onchange = updateShareHop;
    el("share-format").onchange = updateShareFormat;

    function publicPEM(text) {
        return /^-----BEGIN CERTIFICATE-----\n[A-Za-z0-9+/=\n]+-----END CERTIFICATE-----\n$/.test(text);
    }

    el("reveal").onclick = async () => {
        const current = draft;
        if (!current) return;
        el("reveal").disabled = true;
        const pair = !current.server && current.target === "outbound" && el("include-relay").checked;
        el("include-relay").disabled = true;
        try {
            let node, fingerprint, via;
            if (current.server) {
                const response = await request({action:"srv_share", id:current.id, srv_revision:current.revision});
                if (draft !== current || !share.open) return;
                node = validateNode(response.node);
                const item = current.server;
                fingerprint = response.fingerprint;
                if (fingerprint && publicPEM(response.public_certificate))
                    current.certificate = response.public_certificate;
                requireValue(response.id === item.id && node.server === item.host && node.server_port === item.port &&
                    node.type === (item.type === "hysteria2" ? "hysteria2" : "vless") && node.tls &&
                    (item.type === "reality" ? node.tls.reality && node.tls.server_name === item.sni &&
                        node.flow === "xtls-rprx-vision" && node.tls.utls && node.tls.utls.fingerprint === "chrome" &&
                        /^[A-Za-z0-9_-]{43}$/.test(node.tls.reality.public_key) &&
                        /^[0-9a-f]{16}$/.test(node.tls.reality.short_id) :
                        node.tls.certificate_public_key_sha256 && node.tls.server_name === item.host &&
                        validFingerprint(fingerprint) && sameValue(node.tls.alpn, [item.type === "ws" ? "http/1.1" : "h3"]) &&
                        (item.type !== "ws" || node.transport && node.transport.path === item.path &&
                            node.transport.headers && node.transport.headers.Host === item.host)),
                    "服务端配置或证书信息已变化，请关闭后重新读取。");
            } else {
                const source = pair && current.source;
                const relayDraft = pair && (current.stored ? current.stored.relay : source ? source.outbound : relay.node());
                if (pair) {
                    checkHops(current.node, relayDraft);
                    requireValue(current.stored || (!source && sameEndpoint(relayDraft, selectedNode() && selectedNode().relay)) ||
                        !hasMaskedSecret(current.node),
                        "中转已变化，请重新输入出口凭据后再分享双跳。");
                }
                node = await revealedNode(current, current.target, current.node);
                if (draft !== current || !share.open) return;
                if (source) via = await revealedNode({id:source.id, revision:current.revision}, "outbound", relayDraft);
                else if (pair) via = await revealedNode(current, "relay", relayDraft);
                if (draft !== current || !share.open) return;
            }
            const outbound = fingerprint ? {...node, bt10_cert_sha256:fingerprint} : node;
            completeLink(outbound);
            if (pair) {
                checkHops(node, via);
                completeLink(via);
            }
            current.outbound = outbound;
            current.relay = via;
            if (current.server) {
                srv("export").hidden = false;
                srv("json").value = JSON.stringify(node, null, 2);
                srv("cert").hidden = srv("copy-pin").hidden = !fingerprint;
                srv("fingerprint").value = fingerprint || "";
                el("download-cert").hidden = !current.certificate;
                el("download-hy2").hidden = el("hy2-help").hidden = !current.certificate || node.type !== "hysteria2";
            }
            el("chain-choice").hidden = el("reveal").hidden = true;
            el("share-hop-row").hidden = !pair;
            setChoices(el("share-hop"), pair ?
                [["pair", "出口和中转"], ["outbound", "仅出口"], ["relay", "仅中转"]] : [["outbound", "此节点"]]);
            el("share-content").hidden = false;
            updateShareHop();
            shareTimer = setTimeout(closeShare, 60000);
        } catch (e) {
            if (draft !== current) return;
            el("include-relay").disabled = false;
            el("reveal").disabled = false;
            shareStatus(e.constructor === Error ? e.message : "无法生成分享链接，请检查节点信息。", true);
        }
    };
    el("download").onclick = () => {
        const a = document.createElement("a");
        a.download = "sing-box-node.png";
        a.href = code.toDataURL("image/png");
        a.click();
    };
    function downloadFile(name, data, mime = "application/json") {
        const a = document.createElement("a");
        a.download = name;
        a.href = URL.createObjectURL(new Blob([data], {type:mime}));
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    }
    srv("download-json").onclick = () => {
        if (srv("json").value) downloadFile("sing-box-outbound.json", srv("json").value);
    };
    function certName() {
        return "sing-box-" + draft.outbound.bt10_cert_sha256.replace(/:/g, "").slice(0, 16) + ".crt";
    }
    el("download-cert").onclick = () => {
        if (draft && draft.outbound && draft.certificate)
            downloadFile(certName(), draft.certificate, "application/x-pem-file");
    };
    el("download-hy2").onclick = () => {
        if (!draft || !draft.certificate || !draft.outbound || draft.outbound.type !== "hysteria2") return;
        downloadFile("sing-box-hysteria2.json", JSON.stringify({
            server:completeLink(draft.outbound), tls:{ca:certName(), insecure:false},
            socks5:{listen:"127.0.0.1:1080"}
        }, null, 2));
    };
    async function copyField(input, label) {
        const current = draft;
        try {
            await navigator.clipboard.writeText(input.value);
            if (current === draft) shareStatus(label + "已复制。");
        } catch (_) {
            if (current !== draft) return;
            input.hidden = false;
            input.focus();
            input.select();
            let copied = false;
            try { copied = document.execCommand("copy"); } catch (_) {}
            if (copied && input === srv("json")) input.hidden = true;
            shareStatus(copied ? label + "已复制。" : label + "已选中，请手动复制。", !copied);
        }
    }
    el("copy").onclick = () => copyField(link, "分享链接");
    srv("copy-json").onclick = () => copyField(srv("json"), "出站 JSON ");
    srv("copy-pin").onclick = () => copyField(srv("fingerprint"), "证书指纹");
    window.addEventListener("pagehide", () => {
        cancelScan();
        closeShare();
        if (dialog.open) dialog.close();
        if (decision.open) decision.close("cancel");
        if (corePanel.open) corePanel.close();
    });

    el("form").addEventListener("input", change);
    el("form").addEventListener("submit", e => {e.preventDefault(); send("save");});
    el("test").onclick = () => send("test");
    el("check").onclick = () => send("check");
    el("restart").onclick = () => send("restart");
    el("toggle").onclick = () => send(saved.enabled || active ? "stop" : "start");
    el("retry").onclick = read;
    el("reset").onclick = () => {
        cancelProbe();
        restore();
        notice("");
    };

    document.addEventListener("visibilitychange", () => {
        if (document.hidden) {
            clearTimeout(timer);
            closeShare();
        }
        else read();
    });
    window.addEventListener("load", function () {
        read();
        show_menu();
    });
})();
