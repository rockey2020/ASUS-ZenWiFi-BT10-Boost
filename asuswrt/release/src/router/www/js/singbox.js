(function () {
    "use strict";
    const el = name => document.getElementById("sb-" + name);
    const val = name => el(name).value.trim();
    const mode = () => el("access-form").elements.mode.value;
    const mask = "********";
    let saved = null, active = false, pending = false, generation = 0, timer, edits = false;
    let editing = 0, routeEdits = false;
    let view = "client", editorOpen = false, accessEdits = false, importingNew = false;
    let baseline = "", probe = null, noticeTimer;
    const modes = {mixed:"手动代理", transparent:"透明代理", both:"同时启用"};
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
        const node = el("message");
        node.querySelector("span").textContent = text;
        node.hidden = !text;
        node.dataset.alert = error ? "error" : "info";
        el("retry").hidden = !retry;
        clearTimeout(noticeTimer);
        if (text && !error) noticeTimer = setTimeout(() => { node.hidden = true; }, 4500);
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
        el("update-all").disabled = busy || updating.size > 0;
        el("update-all").querySelector("span").textContent = updating.size ? "检查中…" : "检查更新";
        el("reset").hidden = !edits;
        const standby = !!saved && !!saved.active && editing !== saved.active;
        el("enable").parentElement.hidden = standby;
        el("save").textContent = standby ? "保存备用节点" : el("enable").checked ? "保存并应用" : "保存节点";
        el("test").disabled = !!probe;
        for (const button of el("nodes").querySelectorAll('[data-action="test"]')) button.disabled = !!probe;
    }

    // The executable is shared by the client and server. It has its own
    // lifecycle, independent of either profile's revision and edit buffers.
    let core = null;
    const coreBusy = () => core && ["checking", "downloading", "applying"].includes(core.state);
    function expandCore(open) {
        el("core-open").setAttribute("aria-expanded", String(open));
        el("core").hidden = !open;
    }
    el("core-open").onclick = () => expandCore(el("core").hidden);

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
        el("core-open").hidden = !info;
        if (!info) {
            core = null;
            expandCore(false);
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
        el("core-open").querySelector("span").textContent = busy ? "进度" :
            failed ? "查看详情" : missing ? "安装" : upgrade ? "可升级" : "主程序";
        el("core-open").dataset.alert = failed ? "error" : "";
        if ((missing && (!previous || previous.version)) || (busy && !previous) ||
            (failed && (!previous || previous.state !== state || previous.error !== error))) expandCore(true);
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
            "已保存离线缓存。升级仅更换主程序，保留节点、服务端和分流设置。";
        if (!previous || previous.state !== state || previous.error !== error || previous.version !== version)
            coreError(failed ? errors[error] || "操作失败，请查看系统日志后重试。" : "");
        el("core-install").hidden = busy || !!(version && cached);
        el("core-install").textContent = !missing ? "重试缓存" : failed ? "重新下载" : "立即下载";
        el("core-install").classList.toggle("sb-primary", missing);
        el("core-check").hidden = missing;
        el("core-upgrade").hidden = !upgrade || busy;
    }

    async function coreAction(action) {
        if (!core || !saved || pending || coreBusy()) return;
        const payload = {action};
        if (action === "core_upgrade") {
            if (!newerCore(core.version, core.latest) ||
                !window.confirm("将 sing-box 主程序从 v" + core.version + " 升级至 v" + core.latest +
                    "？\n已启用的代理和服务端会自动重启，连接可能短暂中断。保留所有设置。")) return;
            payload.version = core.latest;
        }
        ++generation;
        clearTimeout(timer);
        pending = true;
        controls();
        coreError("");
        try {
            const result = await request(payload);
            if (result.core) showCore(result.core, saved.enabled);
        } catch (error) {
            coreError(error.message);
        } finally {
            pending = false;
            controls();
            schedule(500);
        }
    }

    for (const key of ["install", "check", "upgrade"])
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
        el("active").textContent = node ?
            (node.tag || node.server) + " · " + node.type.toUpperCase() : active ? "没有可读取的节点配置" : "请先配置节点";
        syncLan(data.lan_ip);
        el("mode-value").textContent = modes[data.mode] || modes.mixed;
        el("route-value").textContent = data.routing && data.routing.enabled ? "地区分流" : "全局代理";
        el("dns-value").textContent = data.unreadable && data.enabled ? "暂停解析" :
            data.enabled ? (active ? "经当前节点" : "等待代理") : active ? "切换中" : "直连 DoH";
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

    function sameEndpoint(a, b) {
        return !!a && !!b && ["type", "server", "server_port", "username", "tls", "transport", "bt10_cert_sha256"]
            .every(key => sameValue(a[key], b[key]));
    }

    function editor(prefix, target) {
        const el = name => document.getElementById("sb-" + prefix + name);
        const val = name => el(name).value.trim();
        let keepSecret = false;

        function row(name, visible, required) {
            el(name + "-row").hidden = !visible;
            el(name).disabled = !visible;
            el(name).required = visible && !!required;
        }

        function adjust() {
            const t = val("type"), sock = optionalAuth(t);
            const ws = supportsWS(t) && val("transport") === "ws";
            const hasTLS = tlsOnly(t) || uuidType(t) || t === "http";
            if (tlsOnly(t)) el("tls").value = "tls";
            if (t !== "vless" && val("tls") === "reality") el("tls").value = "tls";
            el("tls").querySelector('[value="reality"]').disabled = t !== "vless";
            const tls = hasTLS && val("tls") !== "off", reality = tls && val("tls") === "reality";
            row("user", sock);
            row("method", t === "shadowsocks");
            row("security", t === "vmess");
            row("aid", t === "vmess");
            row("transport", supportsWS(t));
            row("path", ws);
            row("host", ws);
            row("flow", t === "vless" && !ws && tls);
            row("tls", hasTLS && !tlsOnly(t));
            row("sni", tls, reality);
            row("alpn", tls);
            row("pin", !!val("pin"));
            row("cert-hash", !!val("cert-hash"));
            row("fp", tls && t !== "hysteria2", reality);
            row("key", reality, true);
            row("sid", reality);
            if (reality && !val("fp")) el("fp").value = "chrome";
            el("secret-title").textContent = uuidType(t) ? "UUID" : "密码";
            const same = mayReuse();
            el("secret").required = !same && (!sock || !!el("user").value);
            el("secret").placeholder = same ? "留空沿用已保存的凭据" : "";
            el("secret-hint").textContent = sock && !same && !el("user").value ? "可选" : "";
            el("reenter").hidden = !keepSecret || same || !!el("secret").value;
        }

        function fill(o, fromRouter) {
            const tls = o.tls || {}, ws = o.transport || {}, reality = tls.reality || {};
            const secret = o.password || o.uuid || "";
            keepSecret = fromRouter && secret === mask;
            const values = {
                type: o.type || "socks", tag: o.tag, server: o.server, "server-port": o.server_port,
                user: o.username, secret: keepSecret ? "" : secret, method: o.method || "aes-128-gcm",
                security: o.security || "auto", aid: o.alter_id || "0", transport: ws.type || "tcp",
                path: ws.path, host: ws.headers && ws.headers.Host, flow: o.flow,
                tls: !tls.enabled ? "off" : reality.enabled ? "reality" : "tls",
                sni: tls.server_name, alpn: (tls.alpn || []).join(", "),
                fp: tls.utls && tls.utls.enabled && tls.utls.fingerprint,
                key: reality.public_key, sid: reality.short_id,
                pin: tls.certificate_public_key_sha256 && tls.certificate_public_key_sha256[0],
                "cert-hash": o.bt10_cert_sha256
            };
            for (const k of Object.keys(values)) el(k).value = values[k] || "";
        }

        function outbound() {
            const t = val("type"), o = {type:t, server:val("server"), server_port:Number(val("server-port"))};
            if (val("tag")) o.tag = val("tag");
            if (optionalAuth(t) && el("user").value) o.username = el("user").value;
            if (t === "socks") o.version = "5";
            if (t === "shadowsocks") o.method = val("method");
            if (t === "vmess") {
                o.security = val("security");
                o.alter_id = Number(val("aid"));
            }
            if (!el("flow").disabled && val("flow")) o.flow = val("flow");
            if (!el("sni").disabled) {
                const tls = o.tls = {enabled:true};
                if (val("sni")) tls.server_name = val("sni");
                if (val("pin")) tls.certificate_public_key_sha256 = [val("pin")];
                if (val("cert-hash")) o.bt10_cert_sha256 = val("cert-hash");
                if (val("alpn")) tls.alpn = val("alpn").split(",").map(x => x.trim()).filter(Boolean);
                if (!el("fp").disabled && val("fp")) tls.utls = {enabled:true, fingerprint:val("fp")};
                if (val("tls") === "reality") {
                    tls.reality = {enabled:true, public_key:val("key"), short_id:val("sid")};
                }
            }
            if (!el("path").disabled) {
                o.transport = {type:"ws", path:val("path") || "/"};
                if (val("host")) o.transport.headers = {Host:val("host")};
            }
            return o;
        }

        function mayReuse() {
            return keepSecret && sameEndpoint(outbound(), selectedNode() && selectedNode()[target]);
        }

        function node() {
            const o = outbound(), secret = el("secret").value;
            requireValue(!val("pin") || (o.tls && !o.tls.reality), "此节点已固定证书公钥，请保留 TLS 或重新导入节点。");
            requireValue(o.server, "请填写服务器地址。");
            requireValue(secret !== mask, "请填写真实凭据。沿用已保存的凭据时请留空。");
            requireValue(!keepSecret || secret || mayReuse(), "连接信息已更改，请重新输入该节点的凭据。");
            if (secret || mayReuse()) o[uuidType(o.type) ? "uuid" : "password"] = secret || mask;
            return o;
        }

        function changeType(input) {
            if (input === el("type")) {
                fill({type:val("type"), tag:val("tag"), server:val("server"), server_port:val("server-port")}, false);
            }
        }
        return {fill, adjust, node, outbound, changeType, mayReuse, target};
    }

    const exit = editor("", "outbound"), relay = editor("relay-", "relay");
    const chained = () => !el("relay-fields").disabled;
    const label = (node, fallback) => node.tag || node.server || fallback;

    function setRelay(enabled) {
        el("relay-tools").hidden = el("relay-fields").hidden = el("relay-fields").disabled = !enabled;
        el("add-relay").hidden = enabled;
        el("relay-note").textContent = enabled ?
            "中转节点先接收流量，再连接出口节点。使用 UDP 时请确认两端均支持。" :
            "添加后，路由器会先连接中转节点，再通过它连接出口节点。";
    }

    function adjust() {
        exit.adjust();
        relay.adjust();
        const via = relay.outbound();
        el("via").hidden = !chained();
        el("via").textContent = label(via, "中转节点");
        el("exit").textContent = label(exit.outbound(), "出口节点");
        const changedRelay = chained() && !sameEndpoint(via, selectedNode() && selectedNode().relay);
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
            payload.relay = relay.node();
            requireValue(sameEndpoint(payload.relay, selectedNode() && selectedNode().relay) || (o.password !== mask && o.uuid !== mask),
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
            "Cannot bootstrap proxy endpoint":"无法通过本机 AdGuard 解析当前节点或中转地址，未更改原设置。请检查域名或填写可用的 IP。",
            "First hop uses a reserved DNS port":"首跳不能使用路由器保留的 DNS 端口 53 或 853，请更换节点或中转端口。",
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
            "Configuration changed, reload first":"配置已在其他页面更新。请保留需要的修改，刷新页面后重试。",
            "Node not found":"找不到该节点，请刷新页面。",
            "Node limit reached":"最多可保存 32 个节点。",
            "Node is used by routing":"流量策略仍在使用该节点，请先修改策略。",
            "Switch to another node first":"请先切换到其他节点。",
            "Stop the proxy first":"请先停用代理。",
            "Invalid region or target":"地区或出口无效，请检查分流规则。",
            "Invalid device list":"请检查设备 MAC 地址，最多可关闭 64 台设备。",
            "Invalid custom rule":"请检查自定义域名和 IP 段，最多可设置 64 条规则。",
            "Invalid node or action":"节点或操作无效，请检查配置。",
            "Profile is unreadable":"无法读取已保存的配置，请检查 JFFS。",
            "No saved node to share":"没有可分享的已保存节点，请重新读取。",
            "Test result expired":"测试结果已过期，请重新测试。",
            "Test already running":"正在测试连接，请稍后重试。",
            "Connection test failed":"连接失败，请检查出口、中转、DNS 和网络状态。",
            "Connection test timed out":"连接超时，请检查节点和网络状态。",
            "Re-enter outbound credentials after changing the relay":"中转节点已更改，请重新输入出口节点的凭据。",
            "Relay and outbound must differ":"中转节点和出口节点不能相同。",
            "Hysteria2 requires a UDP-capable relay":"Hysteria 2 需要支持 UDP 的中转，无法使用 HTTP 中转。",
            "Invalid node, mode, port or unsupported option":"请检查节点、代理模式和端口，或移除不支持的选项。",
            "Re-enter credentials after changing the node or TLS settings":"节点或 TLS 设置已更改，请重新输入凭据。",
            "Service busy or runtime directory unavailable":"服务正忙或运行目录不可用，请稍后重试。",
            "Save a node first":"请先保存节点。",
            "Port is used by router management":"此端口已用于路由器管理，请换一个端口。",
            "sing-box check failed. Verify node and TLS settings":"配置检查失败，请核对节点信息和 TLS 设置。",
            "Could not save profile to JFFS":"配置无法写入 JFFS，请检查剩余空间。"
        };
        // Another administrator or the daily timer may have started the same job.
        if (body && (body.action === "geo_update" || body.action === "feeds_update") && result && result.error === "Update in progress") return;
        requireValue(result && result.ok, result && (messages[result.error] || result.error) || "请求失败，请检查配置。");
        return result;
    }

    // Keep the editor's node independent from the node currently carrying traffic.
    function selectedNode() {
        return saved && saved.nodes.find(item => item.id === editing);
    }

    function element(tag, className, text) {
        const item = document.createElement(tag);
        if (className) item.className = className;
        if (text) item.textContent = text;
        return item;
    }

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
            row.hidden = !!query && !info.textContent.toLowerCase().includes(query);
            if (!row.hidden) hits++;
        }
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

    function nodeList() {
        const list = el("nodes"), scroll = list.scrollTop;
        list.textContent = "";
        el("empty").hidden = !!saved.nodes.length;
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
            const latency = element("p", "sb-latency");
            latency.setAttribute("role", "status");
            const test = tests.get(id);
            if (test) {
                latency.dataset.alert = test.error ? "error" : "info";
                latency.textContent = test.text;
            }
            info.append(title, element("p", "sb-server", detail), latency);
            const actions = element("div", "sb-line sb-node-actions");
            for (const [action, caption] of [["select", "切换"], ["test", "测试"], ["edit", "编辑"],
                ["share", "分享"], ["delete", "删除"]]) {
                const button = rowAction(action, caption, name);
                if (current && action === "select") {
                    const mark = element("span", "sb-selected", "当前节点");
                    actions.append(mark);
                    continue;
                }
                button.onclick = () => nodeAction(action, id, name);
                actions.append(button);
            }
            const badge = element("span", "sb-protocol", ({shadowsocks:"SS",socks:"S5",vmess:"VM",
                vless:"VL",hysteria2:"H2",trojan:"TR",http:"HT"})[outbound.type]);
            badge.dataset.type = outbound.type;
            badge.setAttribute("aria-hidden","true");
            row.append(badge, info, actions);
            list.append(row);
        }
        filterNodes();
        list.scrollTop = scroll;
    }

    function nodeAction(action, id, name) {
        if (!saved || pending || dirtyClient()) return;
        if (action === "delete") {
            const {rules, fallback} = saved.routing;
            if (rules.some(rule => rule.target === id) || fallback === id) {
                notice("流量策略仍在使用该节点。请先修改对应地区或默认出口并保存。", true);
            } else if (saved.active === id && saved.nodes.length > 1) {
                notice("请先切换到其他节点，再删除当前节点。", true);
            } else if (saved.active === id && (saved.enabled || active)) {
                notice("请先停用代理，再删除最后一个节点。", true);
            } else if (window.confirm("确定删除节点“" + name + "”及其保存的中转配置？")) {
                send(action, {id});
            }
            return;
        }
        if (action === "select") {
            send(action, {id});
            return;
        }
        notice("");
        if (action === "share") shareDialog(exit, saved.nodes.find(item => item.id === id));
        else if (action === "test") testConnection(storedPayload(id,"test"), id);
        else {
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

    function leaveEditor() {
        if (edits && !window.confirm("放弃尚未保存的节点修改，返回列表？")) return;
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

    function targets(select, target) {
        select.options.length = 0;
        select.add(new Option("代理 · 当前节点", "-1"));
        select.add(new Option("直连", "0"));
        for (const item of saved.nodes) {
            select.add(new Option("代理 · #" + item.id + " " + label(item.outbound), item.id));
        }
        select.value = String(target);
    }

    // Only MAC exceptions are persistent. Names and DHCP leases come from ASUS.
    let bypass = new Set(), clients = new Map(), clientStatus = "";
    function deviceMAC(text) {
        const value = String(text).trim().toUpperCase().replace(/-/g, ":");
        const mac = /^[A-F\d]{12}$/.test(value) ? value.match(/../g).join(":") : value;
        return /^[A-F\d][02468ACE](:[A-F\d]{2}){5}$/.test(mac) && mac !== "00:00:00:00:00:00" ? mac : "";
    }

    function filterDevices() {
        const query = val("device-search").toLowerCase(), mac = deviceMAC(query);
        let hits = 0;
        for (const row of el("devices").children) {
            row.hidden = !!query && row.dataset.mac !== mac && !row.firstElementChild.textContent.toLowerCase().includes(query);
            if (!row.hidden) hits++;
        }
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
        list.textContent = "";
        for (const [mac, {name,ip}] of rows) {
            const row = element("label", "sb-device"), info = element("span","sb-device-info");
            const toggle = element("input"), state = element("span");
            row.dataset.mac = mac;
            info.append(element("b", "", name), element("small", "", (ip ? ip + " · " : "") + mac));
            toggle.type = "checkbox";
            toggle.setAttribute("role", "switch");
            toggle.setAttribute("aria-label", "代理 · " + name + " · " + mac);
            toggle.checked = !bypass.has(mac);
            const status = () => { state.textContent = toggle.checked ? "启用" : "关闭"; };
            status();
            toggle.onchange = event => {
                event.stopPropagation();
                if (toggle.checked) bypass.delete(mac);
                else if (bypass.size < 64) bypass.add(mac);
                else {
                    toggle.checked = true;
                    notice("最多可关闭 64 台设备，请先启用一台。", true);
                    return;
                }
                status();
                updateStrategy();
            };
            row.append(info, state, toggle);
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

    function addCustom({value = "", target = 0} = {}) {
        const list = el("custom"), row = element("div","sb-custom-rule");
        const field = element("input","sb-field"), select = element("select");
        field.value = value;
        field.spellcheck = false;
        field.placeholder = "example.com 或 192.0.2.0/24";
        field.setAttribute("aria-label","域名、IP 或 CIDR 网段");
        select.setAttribute("aria-label","自定义出口");
        select.add(new Option("直连","0"));
        select.add(new Option("代理 · 当前节点","-1"));
        select.value = String(target);
        const actions = element("div","sb-order"), error = element("p");
        error.setAttribute("role","alert");
        error.hidden = true;
        field.oninput = () => {
            error.textContent = "";
            error.hidden = true;
            field.removeAttribute("aria-invalid");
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
                if (action === "delete") (next || prev ? (next || prev).firstElementChild : el("add-custom")).focus();
                else (button.disabled ? field : button).focus();
            };
            actions.append(button);
        }
        row.append(field,select,actions,error);
        list.append(row);
        return field;
    }

    function updateCustom() {
        const rows = el("custom").children;
        for (const [index,row] of Array.from(rows).entries()) {
            row.querySelector('[data-action=up]').disabled = index === 0;
            row.querySelector('[data-action=down]').disabled = index === rows.length-1;
            row.lastElementChild.id = "sb-rule-error-" + index;
            row.firstElementChild.setAttribute("aria-describedby",row.lastElementChild.id);
        }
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

    function routing() {
        const rules = Array.from(el("rules").children, row => ({
            country:row.children[0].value, target:Number(row.children[1].value)
        }));
        const custom = Array.from(el("custom").children, row => ({
            value:row.children[0].value.trim(), target:Number(row.children[1].value)
        }));
        const draft = {enabled:el("route-form").elements.strategy.value === "regional",
            fallback:Number(el("fallback").value), rules};
        // Omitted fields preserve old clients' settings. Explicit [] clears them.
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
        el("add-rule").disabled = countries.size >= Math.min(saved.regions.length, 64);
        el("presets").hidden = !saved.regions.includes("CN");
        updateStrategy(draft);
    }

    function updateStrategy(draft = routing()) {
        el("device-count").textContent = bypass.size ? "已关闭 " + bypass.size + " 台" : "全部设备已启用";
        const previous = saved.routing;
        const excluded = previous.bypass || [];
        routeEdits = draft.enabled !== previous.enabled || draft.fallback !== previous.fallback ||
            !sameValue(draft.rules, previous.rules) || !sameValue(draft.custom || [], previous.custom || []) ||
            bypass.size !== excluded.length || excluded.some(mac => !bypass.has(mac));
        el("strategy-state").textContent = routeEdits ? "尚未保存" : "";
        el("route-actions").hidden = !routeEdits;
        if (routeEdits) keepFocusVisible();
        controls();
    }

    function addRule({country, target}) {
        const row = element("div", "sb-rule");
        const location = element("select", "sb-country"), destination = element("select", "sb-target");
        location.setAttribute("aria-label", "目标 IP 地区");
        destination.setAttribute("aria-label", "地区出口");
        for (const code of saved.regions) {
            const name = common[code] || (names && names.of(code));
            location.add(new Option(name && name !== code ? name + " · " + code : code, code));
        }
        location.value = country;
        targets(destination, target);
        const remove = element("button", "", "移除");
        remove.type = "button";
        remove.onclick = () => {
            row.remove();
            updateRouting();
        };
        row.append(location, destination, remove);
        el("rules").append(row);
        return location;
    }

    function showRouting({enabled, rules, fallback, custom = [], bypass:excluded = []}) {
        bypass = new Set(excluded);
        showDevices();
        el("custom").textContent = "";
        for (const rule of custom) addCustom(rule);
        updateCustom();
        showRegions(enabled, rules, fallback);
    }

    function showRegions(enabled, rules, fallback) {
        el("route-form").elements.strategy.value = enabled ? "regional" : "global";
        targets(el("fallback"), fallback);
        el("rules").textContent = "";
        for (const rule of rules) addRule(rule);
        updateRouting();
    }

    function preset(target) {
        const {rules} = routing();
        if (rules.length && (rules.length !== 1 || rules[0].country !== "CN") &&
            !window.confirm("应用此预设会替换全部地区规则。确定继续？")) return;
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
        if (event.target.name === "strategy" || event.target.classList.contains("sb-country")) updateRouting();
        else updateStrategy();
    };
    el("route-form").onsubmit = event => {
        event.preventDefault();
        if (!routeEdits || pending || el("route-edit").disabled) return;
        const policy = routing(), seen = new Set();
        for (const [i,rule] of (policy.custom || []).entries()) {
            const row = el("custom").children[i], field = row.firstElementChild, error = row.lastElementChild;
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
        send("routing", {routing:policy});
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
        el("access-form").elements.mode.value = saved.mode || "mixed";
        el("port").value = saved.port || 7890;
        accessChanged();
    }

    function snapshot() {
        // Never store a plaintext draft or a copy of a password.
        return JSON.stringify([exit.outbound(), chained() && relay.outbound(), el("enable").checked,
            !!el("secret").value, chained() && !!el("relay-secret").value,
            exit.mayReuse(), chained() && relay.mayReuse()]);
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
        el("edit-note").textContent = !saved.active ? "首个节点将成为当前出口。默认使用手动代理，可在接入设置中更改。" :
            saved.active !== editing ? "保存后保留当前出口。如需使用此节点，请在列表中切换。" :
            "正在编辑当前出口。代理运行时，保存会重新连接。";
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
        saved = data;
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
            else if (!el("retry").hidden) notice("");
        } catch (e) {
            if (id !== generation) return;
            el("state").textContent = "读取失败";
            el("state").dataset.state = "error";
            if (srvEpoch === serverEpoch && !serverBusy) serverAlert(e.message);
            notice(e.message, true, true);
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
            el("test-result").hidden = !text;
        }
        const id = rowId || (text && !edits && editing);
        if (id) {
            const result = el("nodes").querySelector('[data-id="' + id + '"] .sb-latency');
            if (text) tests.set(id, {text,error});
            else tests.delete(id);
            if (result) {
                result.dataset.alert = error ? "error" : "info";
                result.textContent = text;
            }
        }
    }

    function cancelProbe() {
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
        if (pending || !saved) return;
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
                    initial[2] = false;
                    baseline = JSON.stringify(initial);
                    edits = snapshot() !== baseline;
                    if (Number.isInteger(result.revision)) saved.revision = result.revision;
                } else {
                    if (action === "select") editing = options.id;
                    if (action === "save") {
                        editorOpen = false;
                        tests.delete(result.id);
                        el("search").value = "";
                        editing = saved.active;
                    }
                    if (action === "delete") tests.delete(options.id);
                    saved = null;
                    edits = routeEdits = accessEdits = false;
                    el("secret").value = el("relay-secret").value = "";
                    testStatus("");
                }
                const messages = {save:"节点已保存。", access:"接入设置已保存。", select:"已切换当前节点。", delete:"节点已删除。", routing:"流量策略已保存。"};
                notice(messages[action] || "已发送服务请求。");
                await read();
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
        el("relay-type").focus();
    };
    el("remove-relay").onclick = () => {
        setRelay(false);
        relay.fill({}, false);
        change();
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
        if (!el("retry").hidden || (saved && saved.unreadable)) return;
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
    }

    function showServers(data) {
        if (!data) {
            serverAlert("无法读取服务端状态，请检查固件版本。");
            return;
        }
        const changed = !serverData || ["revision", "running", "failed", "applied", "wan_ready", "unreadable"]
            .some(key => serverData[key] !== data[key]) ||
            data.items.some((entry, i) => entry.host !== (serverData.items[i] || {}).host);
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
            row.append(info, actions);
            list.append(row);
        }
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
            "BT10 自动生成" + (type === "ws" ? " UUID " : "强密码") + "和自签证书。分享的客户端配置会固定证书公钥。";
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
        const revision = serverDraft ? serverDraft.revision : serverData.revision;
        ++serverEpoch;
        serverBusy = true;
        serverControls();
        serverNotice("");
        let accepted = false;
        try {
            await request({action:"srv_" + action, srv_revision:revision, ...options});
            accepted = true;
            if (serverDraft) endServerEdit();
            serverNotice(message);
        } catch (error) {
            serverNotice(error.message, true);
        }
        try {
            const data = await request();
            syncLan(data.lan_ip);
            showServers(data.servers);
        } catch (error) {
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

    function confirmWAN(item, payload) {
        if (item.scope !== "wan") return true;
        if (!window.confirm("确认在主 WAN IPv4 开放 " + network(item) + " " + item.port + " 端口？\n" +
            "持有凭据的设备可访问整个家庭局域网、NAS、路由器管理地址和公网。")) return false;
        payload.confirm_wan = true;
        return true;
    }

    function serverAction(action, item) {
        if (serverBusy || serverDraft) return;
        const payload = {id:item.id};
        if (action === "edit") editServer(item);
        if (action === "toggle") {
            payload.enabled = !item.enabled;
            if (!payload.enabled || confirmWAN(item, payload)) serverSend(action, payload, "已提交入口状态变更。");
        }
        if (action === "delete" && window.confirm("确定删除服务端“" + item.name + "”及其凭据？原有连接将中断。"))
            serverSend(action, payload, "服务端已删除。");
        if (action === "reset" && window.confirm("确定重置“" + item.name + "”的全部凭据？所有设备都需要重新导入配置。"))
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
    srv("stop").onclick = () => {
        if (!window.confirm("确定停用全部服务端入口？所有服务端连接将中断。" +
            (serverDraft ? "当前服务端草稿会被丢弃。" : ""))) return;
        endServerEdit();
        serverSend("stop", {}, "已请求停用全部入口。");
    };
    srv("form").onchange = serverFields;
    srv("form").onsubmit = event => {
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
            !window.confirm("更换协议、监听范围或公网分享地址会重置凭据，所有设备都需重新导入配置。确定继续？")) return;
        if (!server.enabled || confirmWAN(server, payload)) serverSend("save", payload, "服务端已保存。请通过“分享”获取客户端配置。");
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
            requireValue(allowed.includes(k) && obj[k] != null, "包含不支持的选项，请检查配置。");
            if (typeof obj[k] === "string") {
                requireValue(!/[\x00-\x1f\x7f]/.test(obj[k]), "节点字段中包含控制字符。");
            }
        }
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
            super("请提供链接对应的公开证书，或改用 BT10 通用链接。");
            this.pem = pem;
        }
    }

    function linkedNode(o, q, proof, pem) {
        const security = q.security || (tlsOnly(o.type) ? "tls" : "none");
        requireValue(["tls", "none", "reality"].includes(security), "不支持此连接安全选项。");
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
            if (q.alpn) tls.alpn = q.alpn.split(",");
            if (q.fp || security === "reality") tls.utls = {enabled:true, fingerprint:q.fp || "chrome"};
            if (security === "reality") {
                tls.reality = {enabled:true, public_key:q.pbk, short_id:q.sid || ""};
            }
        }
        requireValue(!q.type || ["tcp", "ws"].includes(q.type), "仅支持 TCP 和 WebSocket 传输。");
        if (q.type === "ws") {
            o.transport = {type:"ws", path:q.path || "/"};
            if (q.host) o.transport.headers = {Host:q.host};
        }
        if (q.flow) o.flow = q.flow;
        return o;
    }

    function encode64(text, urlSafe) {
        const encoded = btoa(String.fromCharCode(...new TextEncoder().encode(text)));
        return urlSafe ? encoded.replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "") : encoded;
    }

    function validFingerprint(text) {
        return typeof text === "string" && /^(?:[0-9a-f]{2}:){31}[0-9a-f]{2}$/i.test(text);
    }

    function exportLink(o) {
        validateNode(o);
        const tls = o.tls || {}, reality = tls.reality, ws = o.transport;
        const host = ws && ws.headers && ws.headers.Host;
        const fp = tls.utls && tls.utls.fingerprint;
        const alpn = tls.alpn && tls.alpn.join(",");
        if (o.type === "vmess") {
            const vm = {
                v:"2", ps:o.tag || "", add:o.server, port:String(o.server_port), id:o.uuid,
                aid:String(o.alter_id || 0), scy:o.security || "auto", net:ws ? "ws" : "tcp",
                type:"none", host, path:ws && ws.path, tls:tls.enabled ? "tls" : "",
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
            q.set("type", ws ? "ws" : "tcp");
            if (reality) q.set("headerType", "none");
        }
        if (o.type === "hysteria2") {
            q.set("security", "tls");
            q.set("insecure", "0");
        }
        if (o.flow) q.set("flow", o.flow);
        if (ws) q.set("path", ws.path || "/");
        if (host) q.set("host", host);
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
            if (reality.short_id) q.set("sid", reality.short_id);
        }
        const server = o.server.includes(":") ? "[" + o.server + "]" : o.server;
        return proto + "://" + (user ? user + "@" : "") + server + ":" + o.server_port +
            (o.type === "hysteria2" ? "/" : "") +
            (q.toString() ? "?" + q.toString().replace(/\+/g, "%20") : "") +
            (o.tag ? "#" + encodeURIComponent(o.tag) : "");
    }

    function shareLink(text, proof) {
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
        // Normalize equivalent names, never let an alias override an explicit value.
        for (const [alias, key] of [["peer","sni"], ["serverName","sni"], ["publicKey","pbk"],
                ["shortId","sid"], ["fingerprint","fp"], ["pinsha256","pinSHA256"]]) {
            if (!(alias in q)) continue;
            requireValue(!(key in q), "分享链接中有重复参数。");
            q[key] = q[alias];
            delete q[alias];
        }
        if (q.type === "raw") q.type = "tcp";
        requireValue(q.type === "ws" || !(q.host || q.path), "Host 和路径需要 WebSocket 传输。");
        if (q.pbk && !("security" in q)) q.security = "reality";
        const pem = q.cert;
        delete q.cert;
        fields(q, "type security encryption flow sni fp pbk sid alpn host path insecure allowInsecure headerType pinSHA256 pcs bt10spki");
        requireValue((!q.encryption || q.encryption === "none") && (!q.headerType || q.headerType === "none")
            && [q.insecure, q.allowInsecure].every(x => !x || x === "0" || x === "false"),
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
        } else if (type === "hysteria2" && url.password) {
            o.password = user + ":" + password;
        } else {
            requireValue(!url.password, "凭据中的特殊字符需要 URL 编码。");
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
        requireValue(outbound.type !== via.type || canonicalHost(outbound.server) !== canonicalHost(via.server) ||
            outbound.server_port !== via.server_port, "出口和中转不能是同一个节点。");
        requireValue(outbound.type !== "hysteria2" || via.type !== "http", "Hysteria 2 需要支持 UDP 的中转节点。");
    }

    function importNode(text, proof) {
        requireValue(text.length > 0 && text.length <= 24576, "请检查节点长度。");
        if (text.startsWith("{")) return validateNode(JSON.parse(text));
        requireValue(!/[\x00-\x1f\x7f]/.test(text), "请逐条导入节点，双跳请使用完整双跳链接。");
        if (text.includes(" -> ")) {
            const parts = text.split(" -> ");
            requireValue(parts.length === 2 && parts.every(s => /^\S+:\/\/\S+$/.test(s)), "请检查双跳链接。");
            text = "bt10://chain?" + new URLSearchParams({v:"1", outbound:parts[0], relay:parts[1]});
        }
        if (text.startsWith("bt10://")) {
            const url = new URL(text);
            const params = url.searchParams;
            requireValue(importer === exit && text.startsWith("bt10://chain?") && !url.hash &&
                Array.from(params).length === 3 && params.get("v") === "1" &&
                params.get("outbound") && params.get("relay"), "请从出口节点导入完整的 BT10 双跳链接。");
            // Only two ordinary proxy URIs. No nested profiles, rules, or server-side fetches.
            function hop(name) {
                try {
                    return validateNode(shareLink(params.get(name)));
                } catch (e) {
                    if (e instanceof NeedCertificate) throw new Error("请分别导入带证书的节点，或使用 BT10 完整双跳链接。");
                    throw e;
                }
            }
            const outbound = hop("outbound");
            const via = hop("relay");
            checkHops(outbound, via);
            return {outbound, relay:via};
        }
        return validateNode(shareLink(text, proof));
    }

    function validateNode(o) {
        const t = o.type, tls = o.tls, ws = o.transport;
        const strings = {
            socks:"username password version", http:"username password", shadowsocks:"method password",
            hysteria2:"password", trojan:"password", vless:"uuid flow", vmess:"uuid security"
        };
        requireValue(validOption("type", t), "请提供单个支持的出站节点。");
        fields(o, "type tag server server_port tls transport bt10_cert_sha256 " + strings[t] + (t === "vmess" ? " alter_id" : ""));
        if ("bt10_cert_sha256" in o) {
            requireValue(tls && tls.certificate_public_key_sha256 && validFingerprint(o.bt10_cert_sha256),
                "证书指纹必须与证书公钥校验值一起导入。");
        }
        for (const key of ("tag server " + strings[t]).split(" ")) {
            requireValue(!(key in o) || typeof o[key] === "string", "节点字段应为字符串。");
        }
        requireValue(o.server && o.server.length <= 253 &&
            (/^[A-Za-z0-9.-]+$/.test(o.server) || (/^[0-9a-f:.]+$/i.test(o.server) && o.server.includes(":"))) &&
            Number.isInteger(o.server_port) && o.server_port >= 1 && o.server_port <= 65535,
            "请检查服务器地址和端口。");
        requireValue((optionalAuth(t) || o.uuid || o.password) && o.uuid !== mask && o.password !== mask,
            "无法导入缺失或已隐藏的凭据。");
        requireValue(!o.version || o.version === "5", "仅支持 SOCKS5。");
        if (t === "shadowsocks") requireValue(validOption("method", o.method), "不支持此加密方式。");
        if (o.security) requireValue(validOption("security", o.security), "不支持此加密方式。");
        if ("alter_id" in o) requireValue(Number.isInteger(o.alter_id), "Alter ID 必须为整数。");
        if (o.flow) requireValue(validOption("flow", o.flow) && !ws && tls && tls.enabled, "流控配置无效。");
        if (tlsOnly(t)) requireValue(tls && tls.enabled, "此协议必须启用 TLS。");
        if (tls) {
            fields(tls, "enabled server_name utls reality alpn certificate_public_key_sha256");
            if ("certificate_public_key_sha256" in tls) {
                const pins = tls.certificate_public_key_sha256;
                requireValue((t === "vless" || t === "hysteria2") && !tls.reality &&
                    Array.isArray(pins) && pins.length === 1 && typeof pins[0] === "string" &&
                    /^[A-Za-z0-9+/]{43}=$/.test(pins[0]) && btoa(atob(pins[0])) === pins[0],
                    "请提供单个 Base64 格式的证书公钥 SHA-256。");
            }
            requireValue((t === "http" || supportsWS(t) || t === "hysteria2") && tls.enabled === true &&
                (!tls.server_name || typeof tls.server_name === "string"), "请检查 TLS 配置。");
            if (tls.alpn) requireValue(Array.isArray(tls.alpn) &&
                tls.alpn.every(a => typeof a === "string" && !/[\s,]/.test(a)), "请检查 ALPN。");
            if (tls.utls) {
                fields(tls.utls, "enabled fingerprint");
                requireValue(t !== "hysteria2" && tls.utls.enabled === true &&
                    validOption("fp", tls.utls.fingerprint), "不支持此 uTLS 指纹。");
            }
            if (tls.reality) {
                fields(tls.reality, "enabled public_key short_id");
                requireValue(t === "vless" && tls.reality.enabled === true &&
                    typeof tls.reality.public_key === "string" && tls.reality.public_key &&
                    (!tls.reality.short_id || typeof tls.reality.short_id === "string"), "请检查 Reality 配置。");
            }
        }
        if (ws) {
            fields(ws, "type path headers");
            requireValue(supportsWS(t) && ws.type === "ws" && (!ws.path || typeof ws.path === "string"),
                "请检查 WebSocket 配置。");
            if (ws.headers) {
                fields(ws.headers, "Host");
                requireValue(typeof ws.headers.Host === "string", "请检查 WebSocket Host。");
            }
        }
        return o;
    }

    const dialog = el("dialog"), video = el("video"), importError = el("import-error");
    let importer, scanId = 0, stream, scanTimer;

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

    function stopCamera() {
        scanId++;
        clearTimeout(scanTimer);
        if (stream) stream.getTracks().forEach(track => track.stop());
        stream = null;
        if (video.srcObject) video.srcObject = null;
        video.hidden = true;
        el("camera-label").textContent = "相机扫码";
        el("camera").disabled = false;
        scanStatus("");
    }

    // A new scan replaces the previous candidate, even if decoding fails.
    function clearImport() {
        stopCamera();
        el("source").value = "";
        el("image").value = "";
        resetCertificate();
    }

    function importFailure(message) {
        stopCamera();
        importError.hidden = false;
        importError.textContent = message;
    }

    function scanned(text) {
        stopCamera();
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
        stopCamera();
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
    el("camera").onclick = async () => {
        if (stream) {
            stopCamera();
            return;
        }
        clearImport();
        const id = scanId;
        if (!window.isSecureContext || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
            importFailure("相机需要在支持扫码的浏览器中通过 HTTPS 打开。也可以使用图片识别。");
            return;
        }
        el("camera").disabled = true;
        scanStatus("请允许使用相机。");
        try {
            const media = await navigator.mediaDevices.getUserMedia({
                audio:false, video:{facingMode:{ideal:"environment"}}
            });
            if (id !== scanId || !dialog.open || document.hidden) {
                media.getTracks().forEach(track => track.stop());
                return;
            }
            stream = media;
            video.srcObject = media;
            video.hidden = false;
            await video.play();
            if (id !== scanId) return;
            el("camera-label").textContent = "停止扫码";
            el("camera").disabled = false;
            scanStatus("请将二维码对准镜头。");
            const frame = () => {
                if (id !== scanId || !dialog.open) return;
                try {
                    const text = window.SBQR.frame(video);
                    if (text) scanned(text);
                    else scanTimer = setTimeout(frame, 200);
                } catch (_) {
                    importFailure("相机识别失败，请使用图片识别。");
                }
            };
            frame();
        } catch (_) {
            if (id === scanId) importFailure("无法使用相机，请检查权限或改用图片识别。");
        }
    };
    function resetCertificate() {
        el("import-cert").value = "";
        el("import-cert-row").hidden = true;
        importError.hidden = true;
        importError.textContent = "";
    }
    el("source").oninput = () => {
        // Pasting or typing takes precedence over pending file and camera results.
        stopCamera();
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
        stopCamera();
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
            } else importer.fill(node, false);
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
            "BT10 双跳链接和二维码包含出口与中转的两套凭据。仅在可信的 BT10 上导入。" :
            "只分享出口节点。接收方不会获得中转地址和凭据。";
    }
    el("include-relay").onchange = describeChain;

    function shareDialog(editor, stored) {
        const fields = el(editor === exit ? "fields" : "relay-fields");
        if (!stored) for (const control of fields.querySelectorAll("input, select")) {
            if (!control.reportValidity()) return;
        }
        try {
            clearShare();
            const node = stored ? stored.outbound : editor.node();
            const name = label(node, "");
            draft = {target:editor.target, node, id:stored ? stored.id : editing, revision:saved.revision, stored};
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
    el("relay-share").onclick = () => shareDialog(relay);
    el("dismiss").onclick = closeShare;
    share.onclose = () => { if (!share.open) clearShare(); };
    async function revealedNode(current, target, original) {
        const node = {...original};
        const key = uuidType(node.type) ? "uuid" : "password";
        if (node[key] === mask) {
            const response = await request({action:"share", target, id:current.id, revision:current.revision});
            requireValue(current.id === response.id && sameEndpoint(node, response.node) &&
                response.node[key] && response.node[key] !== mask,
                "节点信息已变化，请关闭后重新读取。");
            node[key] = response.node[key];
        }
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

    // The default URI is lossless on BT10. Other clients can require a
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
        // full leaf fingerprint before dropping the BT10-specific SPKI.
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

    function supportsStandard(node) {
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
                    full: node.bt10_cert_sha256 ? "兼容 BT10 回导，包含证书指纹和公钥校验值。" :
                        "链接与二维码包含同一份完整连接信息。",
                    standard: "使用客户端原生参数。重导回 BT10 请选通用链接。",
                    nekobox: "链接包含公开证书。仅适用于支持 cert 参数的客户端。",
                    hy2: "短前缀链接，适合要求 hy2:// 的客户端。",
                    socks: "账号和密码按 SOCKS 分享格式编码，请妥善保管。"
                }[format];
                if (draft.relay) message = (hop === "relay" ? "仅含中转。" : "仅含出口。") + message;
            }
            requireValue(text && text.length <= 24576, "链接过长，请分开分享节点。");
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
            choices = [["full", "BT10 · 完整双跳"], ["lines", "批量导入 · 每行一个节点"]];
            if ([draft.outbound, draft.relay].every(n => !n.tls || (!n.tls.certificate_public_key_sha256 &&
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
                const relayDraft = pair && (current.stored ? current.stored.relay : relay.node());
                if (pair) {
                    requireValue(current.stored || sameEndpoint(relayDraft, selectedNode() && selectedNode().relay) ||
                        (current.node.password !== mask && current.node.uuid !== mask),
                        "中转已变化，请重新输入出口凭据后再分享双跳。");
                }
                node = await revealedNode(current, current.target, current.node);
                if (draft !== current || !share.open) return;
                if (pair) via = await revealedNode(current, "relay", relayDraft);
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
                [["pair", "出口和中转"], ["outbound", "仅出口"], ["relay", "仅中转"]] : [["outbound", "当前节点"]]);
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
        return "bt10-" + draft.outbound.bt10_cert_sha256.replace(/:/g, "").slice(0, 16) + ".crt";
    }
    el("download-cert").onclick = () => {
        if (draft && draft.outbound && draft.certificate)
            downloadFile(certName(), draft.certificate, "application/x-pem-file");
    };
    el("download-hy2").onclick = () => {
        if (!draft || !draft.certificate || !draft.outbound || draft.outbound.type !== "hysteria2") return;
        downloadFile("bt10-hysteria2.json", JSON.stringify({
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
        stopCamera();
        closeShare();
        if (dialog.open) dialog.close();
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
            stopCamera();
            closeShare();
        }
        else read();
    });
    window.addEventListener("load", function () {
        read();
        show_menu();
    });
})();
