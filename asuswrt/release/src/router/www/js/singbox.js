(function () {
    "use strict";
    const el = name => document.getElementById("sb-" + name);
    const val = name => el(name).value.trim();
    const mode = () => el("form").elements.mode.value;
    const mask = "********";
    let saved = null, active = false, pending = false, generation = 0, timer, keepSecret = false, edits = false;
    const uuidType = t => t === "vmess" || t === "vless";
    const optionalAuth = t => t === "socks" || t === "http";
    const supportsWS = t => uuidType(t) || t === "trojan";
    const tlsOnly = t => t === "hysteria2" || t === "trojan";

    function requireValue(test, message) {
        if (!test) throw new Error(message);
    }

    function notice(text, error, retry) {
        const node = el("message");
        node.querySelector("span").textContent = text;
        node.hidden = !text;
        node.dataset.alert = error ? "error" : "info";
        el("retry").hidden = !retry;
        if (text) node.scrollIntoView({block: "nearest"});
    }

    function controls() {
        el("edit").disabled = !saved || pending;
        const stop = saved && (saved.enabled || active);
        el("toggle").disabled = el("edit").disabled || (!stop && (!saved.outbound || edits));
        el("restart").disabled = el("edit").disabled || !saved.outbound || !stop || edits;
        el("toggle").textContent = stop ? "停用代理" : "启用代理";
        el("retry").disabled = pending;
        el("reset").hidden = !edits;
        el("save").textContent = edits && el("enable").checked ? "保存并应用" : "保存配置";
    }

    function showStatus(data) {
        active = !!data.running;
        const state = el("state");
        el("version").textContent = data.version ? "v" + data.version : "";
        el("failed").hidden = !data.failed;
        state.dataset.state = data.failed ? "error" : active ? "running" : "stopped";
        state.textContent = data.failed ? "启动失败" : active ? "运行中" : data.enabled ? "等待启动" : "已停用";
        const node = data.outbound;
        el("active").textContent = node ?
            (node.tag || node.server) + " · " + node.type.toUpperCase() : active ? "没有可读取的节点配置" : "请先配置节点";
        el("lan").value = data.lan_ip || "";
    }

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
        el("auto").hidden = mode() === "mixed";
        el("manual").hidden = mode() === "transparent";
        el("port").disabled = el("manual").hidden;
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
        controls();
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
            key: reality.public_key, sid: reality.short_id
        };
        for (const k of Object.keys(values)) el(k).value = values[k] || "";
        adjust();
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
        if (!keepSecret) return false;
        const o = outbound(), old = saved.outbound;
        return old && ["type", "server", "server_port", "username", "tls", "transport"].every(
            key => JSON.stringify(o[key]) === JSON.stringify(old[key]));
    }

    function profile(action) {
        const o = outbound(), secret = el("secret").value;
        requireValue(o.server, "请填写服务器地址。");
        requireValue(secret !== mask, "请填写真实凭据。沿用已保存的凭据时请留空。");
        requireValue(!keepSecret || secret || mayReuse(), "连接信息已更改，请重新输入凭据。");
        if (secret || mayReuse()) o[uuidType(o.type) ? "uuid" : "password"] = secret || mask;
        const port = mode() === "transparent" ? saved.port || 7890 : Number(val("port"));
        requireValue(port !== 17300 && port !== 17890, "此端口已被路由器保留，请换一个端口。");
        return {action:action, enabled:el("enable").checked, mode:mode(), port:port, outbound:o};
    }

    async function request(body) {
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 20000);
        const opts = {headers:{"X-BT10-SingBox":"1"}, cache:"no-store",
            credentials:"same-origin", redirect:"error", signal:controller.signal};
        if (body) {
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
            "Invalid node, mode, port or unsupported option":"请检查节点、代理模式和端口，或移除不支持的选项。",
            "Re-enter credentials after changing the node or TLS settings":"节点或 TLS 设置已更改，请重新输入凭据。",
            "Service busy or runtime directory unavailable":"服务正忙或运行目录不可用，请稍后重试。",
            "Save a node first":"请先保存节点。",
            "Port is used by router management":"此端口已用于路由器管理，请换一个端口。",
            "sing-box check failed. Verify node and TLS settings":"配置检查失败，请核对节点信息和 TLS 设置。",
            "Could not save profile to JFFS":"配置无法写入 JFFS，请检查剩余空间。"
        };
        requireValue(result && result.ok, result && (messages[result.error] || result.error) || "请求失败，请检查配置。");
        return result;
    }

    function restore() {
        edits = false;
        el("form").elements.mode.value = saved.mode || "mixed";
        el("enable").checked = !!saved.enabled;
        el("port").value = saved.port || 7890;
        fill(saved.outbound || {}, true);
    }

    function schedule(delay) {
        clearTimeout(timer);
        if (!document.hidden) timer = setTimeout(read, delay);
    }

    async function read() {
        if (pending || document.hidden) return;
        clearTimeout(timer);
        const id = ++generation;
        try {
            const data = await request();
            if (id !== generation) return;
            showStatus(data);
            saved = data;
            if (!edits) restore();
            if (data.error) notice(data.error, true);
            else if (!el("retry").hidden) notice("");
        } catch (e) {
            if (id !== generation) return;
            el("state").textContent = "读取失败";
            el("state").dataset.state = "error";
            notice(e.message, true, true);
        } finally {
            if (id === generation) {
                controls();
                if (saved) schedule(10000);
            }
        }
    }

    async function send(action) {
        if (pending || !saved) return;
        const settings = action === "save" || action === "check";
        if (settings && !el("form").reportValidity()) return;
        ++generation;
        clearTimeout(timer);
        let delay = 10000;
        try {
            const payload = settings ? profile(action) : {action:action};
            pending = true;
            controls();
            notice("正在处理…");
            await request(payload);
            if (action === "check") {
                notice("配置检查通过。尚未测试节点连接。");
            } else {
                pending = false;
                saved = null;
                if (action === "stop" && edits) {
                    el("enable").checked = false;
                } else {
                    edits = false;
                    el("secret").value = "";
                }
                notice(action === "save" ? "配置已保存。" : "已发送服务请求。");
                await read();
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
        edits = true;
        if (event.target === el("type")) {
            fill({type:val("type"), tag:val("tag"), server:val("server"), server_port:val("server-port")}, false);
        }
        notice("");
        adjust();
    }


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

    function linkedNode(o, q) {
        const security = q.security || (tlsOnly(o.type) ? "tls" : "none");
        requireValue(["tls", "none", "reality"].includes(security), "不支持此连接安全选项。");
        if (security !== "none") {
            const tls = o.tls = {enabled:true};
            if (q.sni) tls.server_name = q.sni;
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

    function shareLink(text) {
        if (text.startsWith("vmess://")) return vmessLink(text);
        if (text.startsWith("ss://") && !text.split("#")[0].includes("@")) {
            const [encoded, tag] = text.slice(5).split("#");
            const data = base64(encoded);
            const split = data.lastIndexOf("@");
            requireValue(split > 0, "无法解析 Shadowsocks 链接。");
            text = "ss://" + encodeURIComponent(data.slice(0, split)) + data.slice(split) + "#" + (tag || "");
        }
        const url = new URL(text);
        const proto = url.protocol.slice(0, -1);
        const type = proto === "ss" ? "shadowsocks" : proto === "hy2" ? "hysteria2" : proto;
        requireValue(["vless", "trojan", "hysteria2", "shadowsocks"].includes(type),
            "请使用支持的分享链接，或粘贴单个 sing-box 出站 JSON。");
        const o = {type:type, server:url.hostname.replace(/^\[|\]$/g, ""),
            server_port:Number(url.port), tag:decodeURIComponent(url.hash.slice(1))};
        const user = decodeURIComponent(url.username);
        const q = Object.create(null);
        for (const [k, v] of url.searchParams) {
            requireValue(q[k] === undefined, "分享链接中有重复参数。");
            q[k] = v;
        }
        fields(q, "type security encryption flow sni fp pbk sid alpn host path insecure allowInsecure headerType");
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
        } else {
            requireValue(!url.password, "凭据中的特殊字符需要 URL 编码。");
            o[type === "vless" ? "uuid" : "password"] = user;
        }
        return linkedNode(o, q);
    }

    function validOption(id, value) {
        return Array.from(el(id).options).some(option => option.value === value);
    }

    function importNode(text) {
        const o = text.startsWith("{") ? JSON.parse(text) : shareLink(text);
        const t = o.type, tls = o.tls, ws = o.transport;
        const strings = {
            socks:"username password version", http:"username password", shadowsocks:"method password",
            hysteria2:"password", trojan:"password", vless:"uuid flow", vmess:"uuid security"
        };
        requireValue(validOption("type", t), "请提供单个支持的出站节点。");
        fields(o, "type tag server server_port tls transport " + strings[t] + (t === "vmess" ? " alter_id" : ""));
        for (const key of ("tag server " + strings[t]).split(" ")) {
            requireValue(!(key in o) || typeof o[key] === "string", "节点字段应为字符串。");
        }
        requireValue(o.server && Number.isInteger(o.server_port) && o.server_port >= 1 && o.server_port <= 65535,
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
            fields(tls, "enabled server_name utls reality alpn");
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

    const dialog = el("dialog"), importError = el("import-error");
    el("import").onclick = () => dialog.showModal();
    el("cancel").onclick = () => dialog.close();
    dialog.onclose = () => {
        el("source").value = "";
        importError.hidden = true;
    };
    el("import-form").onsubmit = event => {
        event.preventDefault();
        try {
            const node = importNode(val("source"));
            edits = true;
            fill(node, false);
            dialog.close();
            notice("已填入节点。请核对服务器和端口，再检查或保存配置。");
        } catch (e) {
            importError.hidden = false;
            importError.textContent = e.constructor === Error ? e.message : "无法解析，请检查分享链接或出站 JSON。";
        }
    };

    el("form").addEventListener("input", change);
    el("form").addEventListener("submit", e => {e.preventDefault(); send("save");});
    el("check").onclick = () => send("check");
    el("restart").onclick = () => send("restart");
    el("toggle").onclick = () => send(saved.enabled || active ? "stop" : "start");
    el("retry").onclick = read;
    el("reset").onclick = () => {
        restore();
        notice("");
    };

    document.addEventListener("visibilitychange", () => {
        if (document.hidden) clearTimeout(timer);
        else read();
    });
    window.addEventListener("load", function () {
        read();
        show_menu();
    });
})();
