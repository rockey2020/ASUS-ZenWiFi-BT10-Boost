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
    const modes = {both:"\u540c\u65f6\u542f\u7528", mixed:"\u624b\u52a8\u4ee3\u7406", transparent:"\u900f\u660e\u4ee3\u7406"};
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
            (nodeDraft() ? "\u8282\u70b9" : routeEdits ? "\u6d41\u91cf\u7b56\u7565" : "\u63a5\u5165\u8bbe\u7f6e") + "\u6709\u672a\u4fdd\u5b58\u7684\u4fee\u6539\u3002\u8bf7\u5148\u4fdd\u5b58\u6216\u8fd4\u56de\u53d6\u6d88\u3002";
        el("resume").onclick = () => panel(owner);
        for (const key of ["client","route","access"]) el(key+"-tab").classList.toggle("sb-dirty", key === owner);
        const stop = saved && (saved.enabled || active);
        el("toggle").disabled = busy || (!stop && (!saved.outbound || dirty));
        el("restart").disabled = busy || !saved.outbound || !stop || dirty;
        el("toggle").textContent = stop ? "\u505c\u7528\u4ee3\u7406" : "\u542f\u7528\u4ee3\u7406";
        el("retry").disabled = pending;
        for (const button of el("core-actions").children) button.disabled = pending || coreBusy();
        const prompt = el("core-prompt");
        prompt.disabled = prompt.dataset.alert === "update" && (pending || coreBusy());
        el("update-all").disabled = busy || updating.size > 0;
        el("update-all").querySelector("span").textContent = updating.size ? "\u68c0\u67e5\u4e2d\u2026" : "\u68c0\u67e5\u66f4\u65b0";
        el("reset").hidden = !edits;
        const secondary = !!saved && !!saved.active && editing !== saved.active;
        el("enable").parentElement.hidden = secondary;
        el("save").textContent = !secondary && el("enable").checked ? "\u4fdd\u5b58\u5e76\u5e94\u7528" : "\u4fdd\u5b58\u8282\u70b9";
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
        el("decision-accept").textContent = "\u786e\u8ba4" + label;
        decision.returnValue = "";
        const answer = new Promise(resolve => {
            decision.addEventListener("close", () => resolve(decision.returnValue), {once:true});
        });
        decision.showModal();
        if (await answer !== "accept") return false;
        if (revision !== (saved && saved.revision) || servers !== (serverData && serverData.revision)) {
            const warn = view === "srv" ? serverNotice : notice;
            warn("\u914d\u7f6e\u5df2\u53d8\u5316\uff0c\u8bf7\u6838\u5bf9\u540e\u91cd\u8bd5\u3002", true);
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
    function formatCoreVersion(version, build) {
        if (!version) return "";
        const rev = Number(build) || 0;
        return rev > 0 ? "v" + version + "-bt10." + rev : "v" + version;
    }
    function coreView(target) {
        approval = target;
        el("core-title").textContent = target ? "\u786e\u8ba4\u5347\u7ea7\u4e3b\u7a0b\u5e8f\uff1f" : "\u4e3b\u7a0b\u5e8f\u7248\u672c";
        el("core-details").hidden = !!target;
        el("core-approval").hidden = !target;
        if (target) {
            el("core-from").textContent = formatCoreVersion(target.from, target.fromBuild);
            el("core-to").textContent = formatCoreVersion(target.to, target.toBuild);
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
        if (!core || !saved || pending || coreBusy() ||
            !newerCore(core.version, core.latest, core.build, core.latest_build)) return;
        const fromDetails = corePanel.open;
        if (!fromDetails) openCore();
        coreView({
            from:core.version,
            fromBuild:Number(core.build) || 0,
            to:core.latest,
            toBuild:Number(core.latest_build) || 0,
            fromDetails
        });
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
        if (core && target.from === core.version && target.to === core.latest &&
            target.fromBuild === (Number(core.build) || 0) &&
            target.toBuild === (Number(core.latest_build) || 0))
            coreAction("core_upgrade", target.to, target.toBuild);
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

    function newerCore(installed, latest, installedBuild = 0, latestBuild = 0) {
        if (![installed, latest].every(v => typeof v === "string" && /^\d+\.\d+\.\d+$/.test(v))) return false;
        const current = installed.split(".").map(Number), next = latest.split(".").map(Number);
        const i = next.findIndex((n,j) => n !== current[j]);
        if (i >= 0) return next[i] > current[i];
        return (Number(latestBuild) || 0) > (Number(installedBuild) || 0);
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
        const curBuild = Number(core.build) || 0, nextBuild = Number(core.latest_build) || 0;
        const busy = coreBusy(), missing = !version, failed = state === "failed" || !!error;
        const upgrade = newerCore(version, latest, curBuild, nextBuild);
        const curLabel = formatCoreVersion(version, curBuild);
        const nextLabel = formatCoreVersion(latest, nextBuild);
        const percent = Math.round(Math.max(0, Math.min(100, Number(core.progress) || 0)));
        const errors = {
            network:"\u65e0\u6cd5\u8fde\u63a5 jsDelivr\uff0c\u8bf7\u68c0\u67e5\u7f51\u7edc\u540e\u91cd\u8bd5\u3002",
            verify:"\u6587\u4ef6\u6821\u9a8c\u5931\u8d25\uff0c\u8bf7\u91cd\u65b0\u4e0b\u8f7d\u3002",
            storage:"\u65e0\u6cd5\u5199\u5165\u7f13\u5b58\uff0c\u8bf7\u68c0\u67e5 JFFS \u5269\u4f59\u7a7a\u95f4\u53ca\u5199\u5165\u6743\u9650\u3002",
            memory:"\u53ef\u7528\u5185\u5b58\u4e0d\u8db3\uff0c\u8bf7\u91ca\u653e\u5185\u5b58\u540e\u91cd\u8bd5\u3002",
            check:"\u4e3b\u7a0b\u5e8f\u672a\u901a\u8fc7\u517c\u5bb9\u6027\u68c0\u67e5\uff0c\u8bf7\u67e5\u770b\u7cfb\u7edf\u65e5\u5fd7\u3002",
            busy:"\u4e3b\u7a0b\u5e8f\u6b63\u5728\u5904\u7406\u5176\u4ed6\u4efb\u52a1\uff0c\u8bf7\u7a0d\u540e\u91cd\u8bd5\u3002",
            dns:"\u901a\u8fc7\u9884\u8bbe IP \u4e0b\u8f7d\u5931\u8d25\uff0c\u8bf7\u68c0\u67e5\u7f51\u7edc\u540e\u91cd\u8bd5\u3002",
            interrupted:"\u4e0a\u6b21\u64cd\u4f5c\u5df2\u4e2d\u65ad\uff0c\u8bf7\u91cd\u8bd5\u3002",
            rollback:"\u65b0\u7248\u672c\u672a\u80fd\u542f\u52a8\uff0c\u5df2\u5c1d\u8bd5\u6062\u590d\u539f\u7248\u672c\u3002\u8bf7\u6838\u5bf9\u7248\u672c\u548c\u8fd0\u884c\u72b6\u6001\u3002",
            cache:"\u4e3b\u7a0b\u5e8f\u53ef\u7528\uff0c\u4f46\u672a\u4fdd\u5b58\u79bb\u7ebf\u7f13\u5b58\u3002\u91cd\u542f\u524d\u8bf7\u91cd\u8bd5\u7f13\u5b58\u3002",
            clock:"\u8def\u7531\u5668\u5c1a\u672a\u5b8c\u6210\u6821\u65f6\uff0c\u8bf7\u7a0d\u540e\u91cd\u8bd5\u3002"
        };
        el("version").textContent = version ? curLabel : "\u672a\u5b89\u88c5";
        const installing = state === "downloading" || state === "applying" || (state === "checking" && percent === 100);
        const offer = upgrade && !busy;
        versionButton.toggleAttribute("data-new", offer);
        el("latest").hidden = !offer;
        const announcement = offer ? "\u65b0\u7248\u672c " + nextLabel : "";
        if (el("latest").textContent !== announcement) el("latest").textContent = announcement;
        const hint = failed ? "\u68c0\u67e5\u6216\u5b89\u88c5\u5931\u8d25\uff0c\u70b9\u51fb\u67e5\u770b\u8be6\u60c5" : missing ? "\u67e5\u770b\u5b89\u88c5\u72b6\u6001" :
            (offer ? announcement + "\uff0c" : "\u6bcf\u5929\u81ea\u52a8\u68c0\u67e5\u65b0\u7248\u672c\uff0c") + "\u70b9\u51fb\u67e5\u770b\u7248\u672c\u8be6\u60c5";
        versionButton.dataset.alert = failed ? "error" : "";
        versionButton.title = hint;
        versionButton.setAttribute("aria-label", el("version").textContent + "\uff0c" + hint);
        // A routine background check is silent. Offer an explicit action only
        // for a newer release, recovery or an installation already in progress.
        prompt.hidden = !(upgrade || installing || missing || failed);
        prompt.dataset.alert = busy ? "progress" : upgrade ? "update" : "detail";
        const label = busy ? "\u8fdb\u5ea6" : upgrade ? "\u5347\u7ea7" : missing ? "\u5b89\u88c5" : "\u8be6\u60c5";
        prompt.textContent = label;
        prompt.title = busy ? "\u67e5\u770b\u4e3b\u7a0b\u5e8f\u8fdb\u5ea6" : offer ? "\u5347\u7ea7\u81f3 " + nextLabel : hint;
        prompt.setAttribute("aria-label", prompt.title);
        const activity = {
            checking:missing || percent === 100 ? "\u6b63\u5728\u6821\u9a8c\u4e3b\u7a0b\u5e8f\u2026" : "\u6b63\u5728\u68c0\u67e5\u66f4\u65b0\u2026",
            downloading:"\u6b63\u5728\u4e0b\u8f7d\u4e3b\u7a0b\u5e8f \u00b7 " + percent + "%",
            applying:"\u6b63\u5728\u6821\u9a8c\u5e76\u5e94\u7528\u4e3b\u7a0b\u5e8f\u2026", waiting:"\u7b49\u5f85\u8def\u7531\u5668\u8054\u7f51\u548c\u6821\u65f6"
        };
        const installed = missing ? "\u5c1a\u672a\u5b89\u88c5" : "\u5f53\u524d\u7248\u672c " + curLabel;
        const sameLatest = version && version === latest && curBuild === nextBuild;
        const available = upgrade ? " \u00b7 \u53ef\u5347\u7ea7\u81f3 " + nextLabel :
            sameLatest && !failed ? " \u00b7 \u5df2\u662f\u6700\u65b0\u7248\u672c" : "";
        const summary = activity[state] || installed + available;
        if (el("core-status").textContent !== summary) el("core-status").textContent = summary;
        el("core-progress").hidden = state !== "downloading";
        el("core-progress").value = percent;
        el("core-note").textContent = missing && enabled ?
            failed && (error === "dns" || error === "network") ?
                "\u53ef\u5148\u91cd\u65b0\u4e0b\u8f7d\u3002\u82e5\u4ecd\u5931\u8d25\uff0c\u53ef\u505c\u7528\u4ee3\u7406\u8ba9 DNS \u4e34\u65f6\u76f4\u8fde\uff0c\u91cd\u65b0\u4e0b\u8f7d\u540e\u518d\u542f\u7528\u4ee3\u7406\u3002" :
                "DNS \u6b63\u5728\u7b49\u5f85\u4e3b\u7a0b\u5e8f\u3002\u8def\u7531\u5668\u4f1a\u81ea\u52a8\u5c1d\u8bd5\u901a\u8fc7\u9884\u8bbe IP \u4e0b\u8f7d\uff0c\u65e0\u9700\u505c\u7528\u4ee3\u7406\u3002" :
            missing ? "\u9996\u6b21\u8054\u7f51\u540e\u901a\u8fc7 jsDelivr \u81ea\u52a8\u4e0b\u8f7d\u4e3b\u7a0b\u5e8f\u3002\u5730\u533a\u5e93\u548c\u8865\u5f3a\u89c4\u5219\u5df2\u5185\u7f6e\u3002" :
            !cached ? "\u5f53\u524d\u7248\u672c\u4ec5\u4fdd\u5b58\u5728\u5185\u5b58\u4e2d\uff0c\u91cd\u542f\u540e\u53ef\u80fd\u6062\u590d\u65e7\u7248\u672c\u6216\u9700\u8981\u91cd\u65b0\u4e0b\u8f7d\u3002" :
            "\u6bcf\u5929\u81ea\u52a8\u68c0\u67e5\u65b0\u7248\u672c\uff0c\u786e\u8ba4\u540e\u624d\u4f1a\u5347\u7ea7\u3002\u5df2\u4fdd\u5b58\u79bb\u7ebf\u7f13\u5b58\uff0c\u5347\u7ea7\u4fdd\u7559\u8282\u70b9\u3001\u670d\u52a1\u7aef\u548c\u5206\u6d41\u8bbe\u7f6e\u3002";
        if (!previous || previous.state !== state || previous.error !== error ||
            previous.version !== version || (Number(previous.build) || 0) !== curBuild)
            coreError(failed ? errors[error] || "\u64cd\u4f5c\u5931\u8d25\uff0c\u8bf7\u67e5\u770b\u7cfb\u7edf\u65e5\u5fd7\u540e\u91cd\u8bd5\u3002" : "");
        el("core-install").hidden = busy || !!(version && cached);
        el("core-check").textContent = state === "checking" ? "\u68c0\u67e5\u4e2d\u2026" : "\u68c0\u67e5\u7248\u672c";
        el("core-install").textContent = !missing ? "\u91cd\u8bd5\u7f13\u5b58" : failed ? "\u91cd\u65b0\u4e0b\u8f7d" : "\u7acb\u5373\u4e0b\u8f7d";
        el("core-install").classList.toggle("sb-primary", missing);
        el("core-check").hidden = missing;
        if (el("core-upload")) el("core-upload").hidden = busy;
        el("core-upgrade").hidden = !upgrade || busy;
        // Never substitute a different release while the user is deciding.
        if (approval && (approval.from !== version || approval.fromBuild !== curBuild ||
            approval.to !== latest || approval.toBuild !== nextBuild || busy)) {
            coreView(null);
            if (corePanel.open) el("core-close").focus({preventScroll:true});
            if (!busy && !failed) coreError("\u7248\u672c\u4fe1\u606f\u5df2\u53d8\u5316\uff0c\u8bf7\u6838\u5bf9\u540e\u518d\u64cd\u4f5c\u3002");
        }
    }

    el("core-prompt").onclick = () => {
        if (el("core-prompt").dataset.alert === "update") askUpgrade();
        else openCore();
    };

    async function coreAction(action, target, targetBuild = 0) {
        if (!core || !saved || pending || coreBusy()) return;
        const payload = {action};
        if (action === "core_upgrade") {
            const wantBuild = Number(targetBuild) || 0;
            if (!newerCore(core.version, target, core.build, wantBuild) ||
                target !== core.latest || wantBuild !== (Number(core.latest_build) || 0)) return;
            payload.version = target;
            if (wantBuild > 0) payload.build = wantBuild;
            el("core-status").textContent = "\u6b63\u5728\u63d0\u4ea4\u5347\u7ea7\u8bf7\u6c42\u2026";
            el("core-upgrade").hidden = true;
        }
        ++generation;
        clearTimeout(timer);
        pending = true;
        controls();
        coreError("");
        if (action === "core_check") el("core-check").textContent = "\u68c0\u67e5\u4e2d\u2026";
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

    async function uploadCoreFile(file) {
        if (!file || !core || !saved || pending || coreBusy()) return;
        if (!file.size || file.size > 20 * 1024 * 1024) {
            coreError("\u6838\u5fc3\u6587\u4ef6\u5927\u5c0f\u65e0\u6548\uff08\u9700\u5c0f\u4e8e\u7b49\u4e8e 20 MiB\uff09\u3002");
            return;
        }
        ++generation;
        clearTimeout(timer);
        pending = true;
        controls();
        coreError("");
        el("core-status").textContent = "\u6b63\u5728\u4e0a\u4f20\u5e76\u6821\u9a8c\u79bb\u7ebf\u4e3b\u7a0b\u5e8f\u2026";
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 120000);
        try {
            const res = await fetch("/singbox.cgi?action=core_upload", {
                method:"POST",
                headers:{"X-BT10-SingBox":"1", "Content-Type":"application/octet-stream"},
                body:file,
                cache:"no-store",
                credentials:"same-origin",
                redirect:"error",
                signal:controller.signal
            });
            const data = await res.json().catch(() => null);
            if (!res.ok || !data || !data.ok)
                throw new Error(data && data.error || "\u79bb\u7ebf\u5b89\u88c5\u4e0a\u4f20\u5931\u8d25\u3002");
            if (data.core) showCore(data.core, saved.enabled);
        } catch (error) {
            if (core) showCore(core, saved.enabled);
            coreError(error.message);
        } finally {
            clearTimeout(timeout);
            pending = false;
            controls();
            schedule(500);
        }
    }

    el("core-upgrade").onclick = askUpgrade;
    if (el("core-upload") && el("core-file")) {
        el("core-upload").onclick = () => {
            if (pending || coreBusy()) return;
            el("core-file").value = "";
            el("core-file").click();
        };
        el("core-file").onchange = () => {
            const f = el("core-file").files && el("core-file").files[0];
            if (f) uploadCoreFile(f);
        };
    }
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
            idle:"", updating:"\u6b63\u5728\u68c0\u67e5\u66f4\u65b0\u2026", waiting:"\u7b49\u5f85\u8def\u7531\u5668\u6821\u65f6",
            current:"\u5df2\u662f\u6700\u65b0\u7248\u672c", updated:"\u5df2\u66f4\u65b0"
        };
        const errors = {
            clock:"\u8def\u7531\u5668\u5c1a\u672a\u6821\u65f6", download:"\u4e0b\u8f7d\u5931\u8d25\uff0c\u8bf7\u68c0\u67e5\u7f51\u7edc", verify:"\u6570\u636e\u6821\u9a8c\u5931\u8d25",
            convert:"\u5730\u533a\u89c4\u5219\u8f6c\u6362\u5931\u8d25", storage:"\u8bf7\u68c0\u67e5 JFFS \u7a7a\u95f4\u548c\u5199\u5165\u6743\u9650",
            install:"\u5b89\u88c5\u5931\u8d25", check:"\u89c4\u5219\u68c0\u67e5\u5931\u8d25", interrupted:"\u66f4\u65b0\u4e2d\u65ad"
        };
        if (info.state === "updating") updating.add(db);
        else updating.delete(db);
        el(db + "-version").textContent = info.version + (info.source === "jffs" ? " \u00b7 \u672c\u5730\u66f4\u65b0" : " \u00b7 \u56fa\u4ef6\u5185\u7f6e");
        el(db + "-time").hidden = !info.checked;
        el(db + "-time").textContent = info.checked > 0 ? "\u4e0a\u6b21\u68c0\u67e5 " +
            new Date(info.checked * 1000).toLocaleString("zh-CN", {hour12:false}) : "";
        if (info.state === "failed") databaseStatus(db, (errors[info.error] || "\u66f4\u65b0\u5931\u8d25") + "\uff0c\u7ee7\u7eed\u4f7f\u7528\u539f\u5e93\u3002", "error");
        else databaseStatus(db, states[info.state] || "", info.state === "current" || info.state === "updated" ? "success" : "info");
    }

    // Never bind a LAN address to a profile or freeze it with an open draft.
    function syncLan(ip) {
        const address = ip && ip !== "0.0.0.0" ? ip : "";
        if (address !== lanAddress && draft && draft.server && draft.server.scope === "lan") {
            closeShare();
            serverNotice("\u5c40\u57df\u7f51\u5730\u5740\u5df2\u53d8\u5316\uff0c\u8bf7\u91cd\u65b0\u5206\u4eab\u3002");
        }
        lanAddress = address;
        for (const output of [el("lan"), srv("lan")]) {
            const text = address || "\u7b49\u5f85\u5c40\u57df\u7f51\u8fde\u63a5";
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
        state.textContent = data.failed ? "\u542f\u52a8\u5931\u8d25" : active ? "\u8fd0\u884c\u4e2d" : data.enabled ? "\u7b49\u5f85\u542f\u52a8" : "\u5df2\u505c\u7528";
        const node = data.outbound;
        const strategy = data.routing && data.routing.enabled ? "\u5730\u533a\u5206\u6d41" : "\u5168\u5c40\u4ee3\u7406";
        el("active").textContent = node ?
            strategy + " \u00b7 \u4e3b\u8282\u70b9 " + label(node) : active ? "\u6ca1\u6709\u53ef\u8bfb\u53d6\u7684\u8282\u70b9\u914d\u7f6e" : "\u8bf7\u5148\u914d\u7f6e\u8282\u70b9";
        el("active").title = el("active").textContent;
        syncLan(data.lan_ip);
        el("mode-value").textContent = modes[data.mode] || modes.both;
        el("route-value").textContent = strategy;
        el("dns-value").textContent = data.unreadable && data.enabled ? "\u6682\u505c\u89e3\u6790" :
            data.enabled ? (active ? "\u7ecf\u4e3b\u8282\u70b9" : "\u7b49\u5f85\u4ee3\u7406") : active ? "\u5207\u6362\u4e2d" : "\u76f4\u8fde DoH";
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

    const listFields = s => s.split(/[,\uff0c]/).map(v => v.trim());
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
            el("host").placeholder = http ? "\u591a\u4e2a\u4e3b\u673a\u7528\u9017\u53f7\u5206\u9694" : "\u9ed8\u8ba4\u4f7f\u7528\u670d\u52a1\u5668\u5730\u5740";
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
            el("server-port").placeholder = hops ? "\u9ed8\u8ba4\u53d6\u9996\u4e2a\u8df3\u8dc3\u7aef\u53e3" : "1 \u2013 65535";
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
            el("alpn-preset").options[0].textContent = auto ? "\u81ea\u52a8 \u00b7 " + auto : "\u81ea\u52a8\u534f\u5546";
            el("alpn-note").hidden = !tls || !auto || !val("alpn-preset");
            el("alpn-note").textContent = "\u6b64\u4f20\u8f93\u901a\u5e38\u4f7f\u7528 " + auto + "\u3002\u81ea\u5b9a\u4e49\u534f\u5546\u987a\u5e8f\u9700\u4e0e\u670d\u52a1\u7aef\u4e00\u81f4\u3002";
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
            el("network-label").textContent = hy ? "QUIC \u4e0e\u62e5\u585e\u63a7\u5236" : vision ? "UDP \u5c01\u88c5" : "UDP \u5c01\u88c5\u4e0e\u591a\u8def\u590d\u7528";
            el("network-note").hidden = val("network") !== "udp";
            el("secret-title").textContent = hy ? "\u5bc6\u7801" : "UUID";
            el("secret-hint").textContent = hy ? "\u4e5f\u652f\u6301 \u7528\u6237\u540d:\u5bc6\u7801" : "";
            const same = mayReuse();
            el("secret").required = !same;
            el("secret").placeholder = same ? "\u7559\u7a7a\u6cbf\u7528\u5df2\u4fdd\u5b58\u7684\u51ed\u636e" : "";
            const reusableObfs = same && keepObfs;
            el("obfs-password").required = !el("obfs-password").disabled && !reusableObfs;
            el("obfs-password").placeholder = reusableObfs ? "\u7559\u7a7a\u6cbf\u7528\u6df7\u6dc6\u5bc6\u7801" : "";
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
                    requireValue(split > 0 && name && !/^(?:__proto__|prototype|constructor)$/i.test(name), "\u6bcf\u884c\u8bf7\u6c42\u5934\u8bf7\u586b\u5199\u201c\u540d\u79f0: \u503c\u201d\u3002");
                    requireValue(!host || name.toLowerCase() !== "host", "\u8bf7\u52ff\u91cd\u590d\u586b\u5199 Host \u548c\u540c\u540d\u8bf7\u6c42\u5934\u3002");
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
            requireValue(!val("pin") || (o.tls && !o.tls.reality), "\u6b64\u8282\u70b9\u5df2\u56fa\u5b9a\u8bc1\u4e66\u516c\u94a5\uff0c\u8bf7\u4fdd\u7559 TLS \u6216\u91cd\u65b0\u5bfc\u5165\u8282\u70b9\u3002");
            requireValue(o.server && editableType(o.type), "\u8bf7\u586b\u5199\u670d\u52a1\u5668\u5730\u5740\u5e76\u68c0\u67e5\u534f\u8bae\u3002");
            requireValue(secret !== mask && (!o.obfs || el("obfs-password").value !== mask), "\u8bf7\u586b\u5199\u771f\u5b9e\u51ed\u636e\u3002\u6cbf\u7528\u5df2\u4fdd\u5b58\u7684\u5bc6\u7801\u65f6\u8bf7\u7559\u7a7a\u3002");
            o[o.type === "vless" ? "uuid" : "password"] = secret || mask;
            requireValue(!hasMaskedSecret(o) || mayReuse(), "\u8fde\u63a5\u4fe1\u606f\u5df2\u66f4\u6539\uff0c\u8bf7\u91cd\u65b0\u8f93\u5165\u8282\u70b9\u51ed\u636e\u3001\u6df7\u6dc6\u5bc6\u7801\u53ca\u5df2\u9690\u85cf\u7684\u8bf7\u6c42\u5934\u3002");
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
            option.dataset.name = "#" + id + " \u00b7 " + (outbound.tag ? outbound.tag + " \u00b7 " : "") +
                outbound.server + ":" + outbound.server_port;
            if (id === editing) option.dataset.block = "\u5f53\u524d\u51fa\u53e3";
            else if (relay) option.dataset.block = "\u5df2\u4f7f\u7528\u4e2d\u8f6c";
            else if (!editableType(outbound.type)) option.dataset.block = "\u4e0d\u652f\u6301\u6b64\u534f\u8bae";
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
                catch (e) { reason = e instanceof TypeError ? "\u8bf7\u68c0\u67e5\u51fa\u53e3\u5730\u5740" : e.message; }
            }
            option.disabled = !!reason;
            const text = option.dataset.name + (reason ? "\uff08" + reason + "\uff09" : "");
            if (option.text !== text) option.text = text;
            if (option.selected && reason) error = reason;
        }
        relaySource.setCustomValidity(error);
        const note = el("relay-note");
        note.dataset.alert = error ? "error" : "";
        const text = error || (!chained() ? "\u53ef\u9009\u62e9\u5df2\u6709\u8282\u70b9\uff0c\u6216\u5355\u72ec\u586b\u5199\u4e2d\u8f6c\u914d\u7f6e\u3002" :
            selected ? "\u4fdd\u5b58\u65f6\u590d\u5236\u8be5\u8282\u70b9\u7684\u914d\u7f6e\u3002\u4e4b\u540e\u4fee\u6539\u6216\u5220\u9664\u539f\u8282\u70b9\uff0c\u4e0d\u4f1a\u5f71\u54cd\u8fd9\u6761\u4e2d\u8f6c\u3002" :
            "\u8def\u7531\u5668\u5148\u8fde\u63a5\u4e2d\u8f6c\u8282\u70b9\uff0c\u518d\u8fde\u63a5\u51fa\u53e3\u8282\u70b9\u3002\u4f7f\u7528 UDP \u65f6\u8bf7\u786e\u8ba4\u4e24\u7aef\u5747\u652f\u6301\u3002");
        if (note.textContent !== text) note.textContent = text;
        return selected ? selected.outbound : relay.outbound();
    }

    function adjust() {
        exit.adjust();
        relay.adjust();
        const outbound = exit.outbound(), via = adjustRelay(outbound);
        el("via").hidden = !chained();
        el("via").textContent = label(via, "\u4e2d\u8f6c\u8282\u70b9");
        el("exit").textContent = label(outbound, "\u51fa\u53e3\u8282\u70b9");
        const changedRelay = chained() && (relaySource.value || !sameEndpoint(via, selectedNode() && selectedNode().relay));
        const prompt = changedRelay && exit.mayReuse() && !el("secret").value;
        el("reenter").textContent = prompt ?
            "\u6dfb\u52a0\u6216\u66f4\u6362\u4e2d\u8f6c\u540e\uff0c\u8bf7\u91cd\u65b0\u8f93\u5165\u51fa\u53e3\u51ed\u636e\u6216\u91cd\u65b0\u5bfc\u5165\u5b8c\u6574\u7684\u51fa\u53e3\u8282\u70b9\u3002" :
            "\u8fde\u63a5\u4fe1\u606f\u5df2\u66f4\u6539\uff0c\u8bf7\u91cd\u65b0\u8f93\u5165\u51ed\u636e\u3002";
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
                "\u8bf7\u91cd\u65b0\u8f93\u5165\u51fa\u53e3\u51ed\u636e\uff0c\u6216\u91cd\u65b0\u5bfc\u5165\u5b8c\u6574\u7684\u51fa\u53e3\u8282\u70b9\u3002");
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
            requireValue(new TextEncoder().encode(opts.body).length <= 32768, "\u914d\u7f6e\u8d85\u8fc7 32 KiB\uff0c\u8bf7\u7cbe\u7b80\u8282\u70b9\u53c2\u6570\u6216\u89c4\u5219\u3002");
        }
        let result;
        try {
            const response = await fetch("/singbox.cgi", opts);
            result = await response.json();
            if (!response.ok && !result.error) throw new Error();
        } catch (_) {
            throw new Error("\u65e0\u6cd5\u8fde\u63a5\u8def\u7531\u5668\uff0c\u8bf7\u68c0\u67e5\u7f51\u7edc\u6216\u91cd\u65b0\u767b\u5f55\u7ba1\u7406\u9875\u9762\u3002");
        } finally {
            clearTimeout(timeout);
        }
        const messages = {
            "Core update busy":"\u4e3b\u7a0b\u5e8f\u6b63\u5728\u66f4\u65b0\uff0c\u8bf7\u7a0d\u540e\u91cd\u8bd5\u3002",
            "Invalid core update":"\u4e3b\u7a0b\u5e8f\u66f4\u65b0\u8bf7\u6c42\u65e0\u6548\uff0c\u8bf7\u91cd\u65b0\u68c0\u67e5\u66f4\u65b0\u3002",
            "Core update unavailable":"\u6682\u65f6\u65e0\u6cd5\u66f4\u65b0\u4e3b\u7a0b\u5e8f\uff0c\u8bf7\u7a0d\u540e\u91cd\u8bd5\u3002",
            "Check for a new version first":"\u7248\u672c\u4fe1\u606f\u5df2\u53d8\u5316\uff0c\u8bf7\u91cd\u65b0\u68c0\u67e5\u66f4\u65b0\u3002",
            "Install sing-box first":"\u8bf7\u5148\u5728\u9875\u9762\u9876\u90e8\u5b89\u88c5 sing-box \u4e3b\u7a0b\u5e8f\u3002",
            "Invalid public certificate":"\u65e0\u6cd5\u89e3\u6790\u516c\u5f00\u8bc1\u4e66\uff0c\u8bf7\u9009\u62e9\u5355\u4e2a PEM \u8bc1\u4e66\u3002",
            "Cannot bootstrap proxy endpoint":"\u65e0\u6cd5\u901a\u8fc7\u672c\u673a AdGuard \u89e3\u6790\u8282\u70b9\u6216\u4e2d\u8f6c\u5730\u5740\uff0c\u672a\u66f4\u6539\u539f\u8bbe\u7f6e\u3002\u8bf7\u68c0\u67e5\u57df\u540d\u6216\u586b\u5199\u53ef\u7528\u7684 IP\u3002",
            "First hop uses a reserved DNS port":"\u9996\u8df3\u4e0d\u80fd\u4f7f\u7528\u8def\u7531\u5668\u4fdd\u7559\u7684 DNS \u7aef\u53e3 53 \u6216 853\uff0c\u8bf7\u66f4\u6362\u8282\u70b9\u6216\u4e2d\u8f6c\u7aef\u53e3\u3002",
            "Active outbound must support TCP for AdGuard Home":"\u4e3b\u8282\u70b9\u5fc5\u987b\u652f\u6301 TCP\uff0c\u624d\u80fd\u8fde\u63a5 AdGuard Home \u4e0a\u6e38 DoH\u3002",
            "Only VLESS and Hysteria 2 are supported for new or edited nodes":"\u8bf7\u68c0\u67e5 VLESS \u6216 Hysteria 2 \u7684\u534f\u8bae\u53c2\u6570\u3002",
            "Only SOCKS5 is supported":"SOCKS \u8282\u70b9\u548c\u4e2d\u8f6c\u4ec5\u652f\u6301 SOCKS5\uff0c\u4ee5\u514d\u4e0a\u6e38\u57df\u540d\u89e3\u6790\u5faa\u73af\u3002",
            "LAN address unavailable":"\u8def\u7531\u5668\u5c1a\u672a\u83b7\u53d6\u5c40\u57df\u7f51\u5730\u5740\uff0c\u8bf7\u7a0d\u540e\u91cd\u8bd5\u3002",
            "Invalid server settings":"\u8bf7\u68c0\u67e5\u540d\u79f0\u3001\u5730\u5740\u3001\u7aef\u53e3\u3001\u63e1\u624b\u57df\u540d\u6216 WebSocket \u8def\u5f84\u3002",
            "Invalid server request":"\u670d\u52a1\u7aef\u8bf7\u6c42\u65e0\u6548\uff0c\u8bf7\u91cd\u65b0\u8bfb\u53d6\u3002",
            "Server limit reached":"\u6700\u591a\u53ef\u4fdd\u5b58 8 \u4e2a\u670d\u52a1\u7aef\u3002",
            "Server not found":"\u627e\u4e0d\u5230\u8be5\u670d\u52a1\u7aef\uff0c\u8bf7\u91cd\u65b0\u8bfb\u53d6\u3002",
            "Server port already in use":"\u76d1\u542c\u7aef\u53e3\u5df2\u88ab\u4f7f\u7528\uff0c\u8bf7\u6362\u4e00\u4e2a\u7aef\u53e3\u3002",
            "Confirm WAN access":"\u8bf7\u91cd\u65b0\u786e\u8ba4\u662f\u5426\u5f00\u653e\u516c\u7f51\u5165\u53e3\u3002",
            "Server key generation failed":"\u51ed\u636e\u751f\u6210\u5931\u8d25\uff0c\u8bf7\u68c0\u67e5\u8def\u7531\u5668\u65f6\u95f4\u548c\u5b58\u50a8\u7a7a\u95f4\u3002",
            "Server configuration check failed":"\u914d\u7f6e\u68c0\u67e5\u5931\u8d25\uff0c\u8bf7\u68c0\u67e5\u534f\u8bae\u3001\u7aef\u53e3\u548c\u5730\u5740\u3002",
            "Server profile unreadable":"\u65e0\u6cd5\u8bfb\u53d6\u670d\u52a1\u7aef\u914d\u7f6e\uff0c\u8bf7\u68c0\u67e5 JFFS\u3002",
            "Could not save server settings":"\u65e0\u6cd5\u4fdd\u5b58\u670d\u52a1\u7aef\u914d\u7f6e\uff0c\u8bf7\u68c0\u67e5 JFFS \u5269\u4f59\u7a7a\u95f4\u3002",
            "Server changed, reload first":"\u670d\u52a1\u7aef\u5df2\u5728\u5176\u4ed6\u9875\u9762\u4fee\u6539\uff0c\u8bf7\u53d6\u6d88\u7f16\u8f91\u540e\u91cd\u8bd5\u3002",
            "Server command failed":"\u64cd\u4f5c\u5931\u8d25\uff0c\u8bf7\u68c0\u67e5\u670d\u52a1\u7aef\u72b6\u6001\u548c\u7cfb\u7edf\u65e5\u5fd7\u3002",
            "Service notification failed":"\u670d\u52a1\u901a\u77e5\u5931\u8d25\uff0c\u8bf7\u68c0\u67e5\u8fd0\u884c\u72b6\u6001\u540e\u91cd\u8bd5\u3002",
            "Configuration changed, reload first":"\u914d\u7f6e\u5df2\u5728\u5176\u4ed6\u9875\u9762\u66f4\u65b0\u3002\u8bf7\u4fdd\u7559\u9700\u8981\u7684\u4fee\u6539\uff0c\u5237\u65b0\u9875\u9762\u540e\u91cd\u8bd5\u3002",
            "Node not found":"\u627e\u4e0d\u5230\u8be5\u8282\u70b9\uff0c\u8bf7\u5237\u65b0\u9875\u9762\u3002",
            "Node limit reached":"\u6700\u591a\u53ef\u4fdd\u5b58 32 \u4e2a\u8282\u70b9\u3002",
            "Node is used by routing":"\u5df2\u4fdd\u5b58\u7684\u6d41\u91cf\u7b56\u7565\u4ecd\u5f15\u7528\u8be5\u8282\u70b9\uff0c\u8bf7\u5148\u4fee\u6539\u7b56\u7565\u3002",
            "Switch to another node first":"\u8bf7\u5148\u5207\u6362\u4e3b\u8282\u70b9\u3002",
            "Stop the proxy first":"\u8bf7\u5148\u505c\u7528\u4ee3\u7406\u3002",
            "Invalid region or target":"\u5730\u533a\u6216\u51fa\u53e3\u65e0\u6548\uff0c\u8bf7\u68c0\u67e5\u5206\u6d41\u89c4\u5219\u3002",
            "Invalid device list":"\u8bf7\u68c0\u67e5\u8bbe\u5907 MAC \u5730\u5740\uff0c\u6700\u591a\u53ef\u5173\u95ed 64 \u53f0\u8bbe\u5907\u3002",
            "Invalid custom rule":"\u8bf7\u68c0\u67e5\u81ea\u5b9a\u4e49\u57df\u540d\u548c IP \u6bb5\uff0c\u6700\u591a\u53ef\u8bbe\u7f6e 64 \u6761\u89c4\u5219\u3002",
            "Invalid node or action":"\u8282\u70b9\u6216\u64cd\u4f5c\u65e0\u6548\uff0c\u8bf7\u68c0\u67e5\u914d\u7f6e\u3002",
            "Profile is unreadable":"\u65e0\u6cd5\u8bfb\u53d6\u5df2\u4fdd\u5b58\u7684\u914d\u7f6e\uff0c\u8bf7\u68c0\u67e5 JFFS\u3002",
            "No saved node to share":"\u6ca1\u6709\u53ef\u5206\u4eab\u7684\u5df2\u4fdd\u5b58\u8282\u70b9\uff0c\u8bf7\u91cd\u65b0\u8bfb\u53d6\u3002",
            "Test result expired":"\u6d4b\u8bd5\u7ed3\u679c\u5df2\u8fc7\u671f\uff0c\u8bf7\u91cd\u65b0\u6d4b\u8bd5\u3002",
            "Test already running":"\u6b63\u5728\u6d4b\u8bd5\u8fde\u63a5\uff0c\u8bf7\u7a0d\u540e\u91cd\u8bd5\u3002",
            "Connection test failed":"\u8fde\u63a5\u5931\u8d25\uff0c\u8bf7\u68c0\u67e5\u51fa\u53e3\u3001\u4e2d\u8f6c\u3001DNS \u548c\u7f51\u7edc\u72b6\u6001\u3002",
            "Connection test timed out":"\u8fde\u63a5\u8d85\u65f6\uff0c\u8bf7\u68c0\u67e5\u8282\u70b9\u548c\u7f51\u7edc\u72b6\u6001\u3002",
            "Re-enter outbound credentials after changing the relay":"\u4e2d\u8f6c\u8282\u70b9\u5df2\u66f4\u6539\uff0c\u8bf7\u91cd\u65b0\u8f93\u5165\u51fa\u53e3\u8282\u70b9\u7684\u51ed\u636e\u3002",
            "Invalid relay selection":"\u8bf7\u9009\u62e9\u5176\u4ed6\u672a\u4f7f\u7528\u4e2d\u8f6c\u7684\u72ec\u7acb\u8282\u70b9\u3002",
            "Relay and outbound must differ":"\u4e2d\u8f6c\u8282\u70b9\u548c\u51fa\u53e3\u8282\u70b9\u4e0d\u80fd\u76f8\u540c\u3002",
            "QUIC requires a UDP-capable relay":"Hysteria 2 \u548c VLESS QUIC \u9700\u8981\u652f\u6301 UDP \u7684\u4e2d\u8f6c\u3002",
            "Relay must support TCP":"\u8bf7\u4f7f\u7528\u652f\u6301 TCP \u7684\u4e2d\u8f6c\u8282\u70b9\u3002",
            "Invalid node, mode, port or unsupported option":"\u8bf7\u68c0\u67e5\u8282\u70b9\u3001\u4ee3\u7406\u6a21\u5f0f\u548c\u7aef\u53e3\uff0c\u6216\u79fb\u9664\u4e0d\u652f\u6301\u7684\u9009\u9879\u3002",
            "Re-enter credentials after changing the node or TLS settings":"\u8282\u70b9\u6216 TLS \u8bbe\u7f6e\u5df2\u66f4\u6539\uff0c\u8bf7\u91cd\u65b0\u8f93\u5165\u51ed\u636e\u3002",
            "Service busy or runtime directory unavailable":"\u670d\u52a1\u6b63\u5fd9\u6216\u8fd0\u884c\u76ee\u5f55\u4e0d\u53ef\u7528\uff0c\u8bf7\u7a0d\u540e\u91cd\u8bd5\u3002",
            "Save a node first":"\u8bf7\u5148\u4fdd\u5b58\u8282\u70b9\u3002",
            "Port is used by router management":"\u6b64\u7aef\u53e3\u5df2\u7528\u4e8e\u8def\u7531\u5668\u7ba1\u7406\uff0c\u8bf7\u6362\u4e00\u4e2a\u7aef\u53e3\u3002",
            "sing-box check failed. Verify node and TLS settings":"\u914d\u7f6e\u68c0\u67e5\u5931\u8d25\uff0c\u8bf7\u6838\u5bf9\u8282\u70b9\u4fe1\u606f\u548c TLS \u8bbe\u7f6e\u3002",
            "Could not save profile to JFFS":"\u914d\u7f6e\u65e0\u6cd5\u5199\u5165 JFFS\uff0c\u8bf7\u68c0\u67e5\u5269\u4f59\u7a7a\u95f4\u3002"
        };
        // Older firmware only returned the error string. The write succeeded
        // in either case, so finish the edit and read back the committed state.
        if (body && result && result.error === "Saved, service notification failed")
            return {...result, notifyFailed:true};
        // Another administrator or the daily timer may have started the same job.
        if (body && (body.action === "geo_update" || body.action === "feeds_update") && result && result.error === "Update in progress") return;
        requireValue(result && result.ok, result && (messages[result.error] || result.error) || "\u8bf7\u6c42\u5931\u8d25\uff0c\u8bf7\u68c0\u67e5\u914d\u7f6e\u3002");
        return result;
    }

    function notificationWarning(result, server) {
        const text = "\u914d\u7f6e\u5df2\u4fdd\u5b58\uff0c\u4f46\u670d\u52a1\u901a\u77e5\u5931\u8d25\uff0c\u65b0\u914d\u7f6e\u53ef\u80fd\u5c1a\u672a\u751f\u6548\u3002";
        if (server) serverNotice(text, true);
        else notice(text, true, !saved);
        // Pin the notification to this commit, even if a later poll sees a
        // different revision. Never re-send the node, credentials or edit.
        const revision = server ? result.srv_revision : result.revision;
        if (!Number.isInteger(revision)) return;
        const retry = element("button", "", "\u91cd\u8bd5\u5e94\u7528");
        retry.type = "button";
        retry.id = server ? "sb-srv-notify" : "sb-notify";
        retry.onclick = () => server ?
            serverSend("notify", {srv_revision:revision}, "\u5df2\u91cd\u65b0\u53d1\u9001\u670d\u52a1\u8bf7\u6c42\u3002") :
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
        const all = checkbox("\u5168\u9009\u5f53\u524d\u5217\u8868");
        all.id = "sb-" + id + "-all";
        label.append(all, "\u5168\u9009");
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
            const box = checkbox("\u9009\u62e9 \u00b7 " + name);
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
            const summary = running ? running.progress : "\u5df2\u9009 " + selected.size;
            if (summary !== count.textContent) count.textContent = summary;
            if (extra) extra.disabled = locked || !selected.size;
            for (const [key, text] of actions) {
                const button = buttons.get(key);
                const cancel = running && running.key === key;
                button.disabled = cancel ? running.stopping : locked || !selected.size;
                button.textContent = cancel ? running.stopping ? "\u505c\u6b62\u4e2d\u2026" : "\u505c\u6b62\u6d4b\u8bd5" : text;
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
        list:"nodes", actions:[["test","\u6279\u91cf\u6d4b\u8bd5"],["delete","\u6279\u91cf\u5220\u9664"]],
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
        requireValue(item, "\u8282\u70b9\u5df2\u53d8\u5316\uff0c\u8bf7\u91cd\u65b0\u8bfb\u53d6\u3002");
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
        el("count").textContent = query ? hits + " \u4e2a\u5339\u914d" : (saved ? saved.nodes.length : 0) + " / 32";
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
        b.setAttribute("aria-label", caption + " \u00b7 " + name);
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
        if (!enabled) return [];
        const places = rules.filter(rule => rule.target === id).map(rule => regionName(rule.country));
        if (fallback === id) places.push("\u5176\u4ed6\u5730\u533a\u53ca\u672a\u77e5\u5730\u5740");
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
            const detail = outbound.type.toUpperCase() + " \u00b7 " + server + ":" + outbound.server_port +
                (relay ? " \u00b7 \u7ecf " + label(relay) + " \u4e2d\u8f6c" : "");
            const info = element("div", "sb-node-info");
            info.title = name + "\n" + detail;
            const places = fixedDestinations(id);
            if (places.length) {
                const summary = places.length === 1 ? places[0] : places[0] + "\u7b49 " + places.length + " \u9879";
                const badge = element("span", "sb-fixed", "\u56fa\u5b9a \u00b7 " + summary);
                badge.title = "\u56fa\u5b9a\u51fa\u53e3 \u00b7 " + places.join("\u3001");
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
            for (const [action, caption] of [["select", "\u8bbe\u4e3a\u4e3b\u8282\u70b9"], ["test", "\u6d4b\u8bd5"], ["edit", "\u7f16\u8f91"],
                ["share", "\u5206\u4eab"], ["delete", "\u5220\u9664"]]) {
                const button = rowAction(action, caption, name);
                if (current && action === "select") {
                    const mark = element("span", "sb-selected", "\u4e3b\u8282\u70b9");
                    mark.tabIndex = -1;
                    actions.append(mark);
                    continue;
                }
                if (action === "edit" && !editablePair({outbound,relay})) {
                    button.disabled = true;
                    button.title = "\u65e7\u534f\u8bae\u4ec5\u4fdd\u7559\u4f7f\u7528\u548c\u5206\u4eab\u3002\u8bf7\u65b0\u5efa VLESS \u6216 Hysteria 2 \u8282\u70b9\u3002";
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
        if (rules.some(rule => ids.includes(rule.target)) || ids.includes(fallback)) {
            showNotice("\u6d41\u91cf\u7b56\u7565\u5df2\u6307\u5b9a\u8be5\u8282\u70b9\u4e3a\u56fa\u5b9a\u51fa\u53e3\u3002\u8bf7\u5148\u4fee\u6539\u5bf9\u5e94\u7684\u5730\u533a\u89c4\u5219\u6216\u9ed8\u8ba4\u51fa\u53e3\u5e76\u4fdd\u5b58\u3002", "warning");
        } else if (ids.includes(saved.active) && ids.length !== saved.nodes.length) {
            showNotice("\u8bf7\u5148\u5207\u6362\u4e3b\u8282\u70b9\uff0c\u518d\u5220\u9664\u539f\u4e3b\u8282\u70b9\u3002", "warning");
        } else if (ids.includes(saved.active) && (saved.enabled || active)) {
            showNotice("\u8bf7\u5148\u505c\u7528\u4ee3\u7406\uff0c\u518d\u5220\u9664\u6700\u540e\u4e00\u4e2a\u8282\u70b9\u3002", "warning");
        } else {
            return true;
        }
        return false;
    }

    async function deleteNodes(ids) {
        if (!canDeleteNodes(ids)) return;
        if (await confirmAction("\u5220\u9664\u8282\u70b9", "\u786e\u5b9a\u5220\u9664\u6240\u9009\u7684 " + ids.length + " \u4e2a\u8282\u70b9\u53ca\u5176\u4fdd\u5b58\u7684\u4e2d\u8f6c\u914d\u7f6e\uff1f\u6b64\u64cd\u4f5c\u65e0\u6cd5\u64a4\u9500\u3002"))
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
            const detail = element("button", "", text.includes("\u8d85\u65f6") ? "\u8d85\u65f6" : "\u5931\u8d25");
            detail.type = "button";
            detail.setAttribute("aria-label", "\u67e5\u770b\u6d4b\u8bd5\u8be6\u60c5 \u00b7 " + text);
            detail.onclick = () => window.alert(text);
            result.append(detail);
        } else {
            result.textContent = text.replace(/^\u8fde\u63a5\u6210\u529f \u00b7 /, "").replace("\u6b63\u5728\u6d4b\u8bd5\u8fde\u63a5\u2026", "\u6d4b\u8bd5\u4e2d\u2026");
        }
    }

    async function nodeAction(action, id, name) {
        if (!saved || pending || dirtyClient()) return;
        if (action === "delete") {
            if (!canDeleteNodes([id])) return;
            if (await confirmAction("\u5220\u9664\u8282\u70b9", "\u786e\u5b9a\u5220\u9664\u8282\u70b9\u201c" + name + "\u201d\u53ca\u5176\u4fdd\u5b58\u7684\u4e2d\u8f6c\u914d\u7f6e\uff1f")) {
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
        if (edits && !await confirmAction("\u653e\u5f03\u4fee\u6539", "\u653e\u5f03\u5c1a\u672a\u4fdd\u5b58\u7684\u8282\u70b9\u4fee\u6539\uff0c\u8fd4\u56de\u5217\u8868\uff1f")) return;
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

    const common = {CN:"\u4e2d\u56fd\u5927\u9646", HK:"\u4e2d\u56fd\u9999\u6e2f", TW:"\u4e2d\u56fd\u53f0\u6e7e", MO:"\u4e2d\u56fd\u6fb3\u95e8", JP:"\u65e5\u672c", SG:"\u65b0\u52a0\u5761",
        US:"\u7f8e\u56fd", KR:"\u97e9\u56fd", GB:"\u82f1\u56fd", DE:"\u5fb7\u56fd", FR:"\u6cd5\u56fd", CA:"\u52a0\u62ff\u5927", AU:"\u6fb3\u5927\u5229\u4e9a", IN:"\u5370\u5ea6",
        NL:"\u8377\u5170", RU:"\u4fc4\u7f57\u65af", BR:"\u5df4\u897f", VN:"\u8d8a\u5357", MY:"\u9a6c\u6765\u897f\u4e9a", TH:"\u6cf0\u56fd"};
    let names;
    if (window.Intl && Intl.DisplayNames) names = new Intl.DisplayNames(["zh-CN"], {type:"region"});

    function regionName(code) {
        return common[code] || (names && names.of(code)) || code;
    }

    function targets(select, target) {
        select.options.length = 0;
        const main = saved.nodes.find(item => item.id === saved.active);
        select.add(new Option(main ? "\u8ddf\u968f\u4e3b\u8282\u70b9 \u00b7 " + label(main.outbound) : "\u8ddf\u968f\u4e3b\u8282\u70b9", "-1"));
        select.add(new Option("\u76f4\u8fde", "0"));
        for (const item of saved.nodes) {
            select.add(new Option("\u56fa\u5b9a \u00b7 #" + item.id + " " + label(item.outbound), item.id));
        }
        select.value = String(target);
    }

    // Only MAC exceptions are persistent. Names and DHCP leases come from ASUS.
    let bypass = new Set(), clients = new Map(), clientStatus = "";
    const deviceBatch = batchBar("device-batch", {
        list:"devices", actions:[["enable","\u542f\u7528\u4ee3\u7406"], ["disable","\u5173\u95ed\u4ee3\u7406"]],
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
            notice("\u6700\u591a\u53ef\u5173\u95ed 64 \u53f0\u8bbe\u5907\uff0c\u8bf7\u51cf\u5c11\u6240\u9009\u8bbe\u5907\u6216\u5148\u542f\u7528\u90e8\u5206\u8bbe\u5907\u3002", true);
            return false;
        }
        bypass = next;
        for (const row of el("devices").children) {
            const toggle = row.querySelector('[role="switch"]');
            toggle.checked = !bypass.has(row.dataset.mac);
            toggle.previousElementSibling.textContent = toggle.checked ? "\u542f\u7528" : "\u5173\u95ed";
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
        let status = clientStatus || (!hits ? "\u6682\u65e0\u5728\u7ebf\u8bbe\u5907\u3002" : "");
        if (!hits && query) {
            status = "\u672a\u627e\u5230\u8bbe\u5907\uff0c\u8bf7\u68c0\u67e5\u540d\u79f0\u3001IP \u6216 MAC \u5730\u5740\u3002";
            if (mac) status = add.disabled ? "\u5df2\u5173\u95ed 64 \u53f0\u8bbe\u5907\uff0c\u8bf7\u5148\u542f\u7528\u4e00\u53f0\u3002" : "\u53ef\u6309\u6b64 MAC \u5730\u5740\u6dfb\u52a0\u79bb\u7ebf\u8bbe\u5907\u3002";
        }
        el("device-status").textContent = status;
    }

    function showDevices() {
        const list = el("devices"), rows = new Map(clients);
        for (const mac of [...(saved.routing.bypass || []), ...bypass]) {
            if (!rows.has(mac)) rows.set(mac, {name:"\u672a\u68c0\u6d4b\u5230\u7684\u8bbe\u5907"});
        }
        deviceBatch.clear();
        list.textContent = "";
        for (const [mac, {name,ip}] of rows) {
            const row = element("div","sb-device-row");
            const label = element("label", "sb-device"), info = element("span","sb-device-info");
            const toggle = element("input"), state = element("span");
            row.dataset.mac = mac;
            info.append(element("b", "", name), element("small", "", (ip ? ip + " \u00b7 " : "") + mac));
            toggle.type = "checkbox";
            toggle.setAttribute("role", "switch");
            toggle.setAttribute("aria-label", "\u4ee3\u7406 \u00b7 " + name + " \u00b7 " + mac);
            toggle.checked = !bypass.has(mac);
            state.textContent = toggle.checked ? "\u542f\u7528" : "\u5173\u95ed";
            toggle.onchange = event => {
                event.stopPropagation();
                if (!setDevices([mac], toggle.checked)) toggle.checked = true;
            };
            label.append(info, state, toggle);
            row.append(deviceBatch.check(mac, name + " \u00b7 " + mac), label);
            list.append(row);
        }
        filterDevices();
    }

    function refreshDevices() {
        const refresh = el("device-refresh");
        if (refresh.disabled || !saved) return;
        refresh.disabled = true;
        clientStatus = "\u6b63\u5728\u8bfb\u53d6\u8bbe\u5907\u2026";
        filterDevices();
        let timer = setTimeout(() => finish(), 9000);
        function finish(data) {
            if (!timer) return;
            clearTimeout(timer);
            timer = null;
            refresh.disabled = false;
            const records = data && Array.isArray(data.maclist) && data.maclist;
            clientStatus = records ? "" : "\u65e0\u6cd5\u5237\u65b0\u5217\u8868\u3002\u53ef\u624b\u52a8\u8f93\u5165 MAC \u5730\u5740\uff0c\u5df2\u4fdd\u5b58\u7684\u8bbe\u7f6e\u4f1a\u4fdd\u7559\u3002";
            if (records) {
                clients.clear();
                for (const key of records) {
                    const item = data[key];
                    if (!item || Number(item.isOnline) !== 1 || Number(item.isGateway) || Number(item.amesh_isRe) ||
                        (item.sdn_type !== "MAINFH" && (Number(item.isGN) > 0 || Number(item.sdn_idx) > 0))) continue;
                    const mac = deviceMAC(item.mac || key);
                    if (!mac) continue;
                    const name = String(item.nickName || "").trim() || String(item.name || "").trim() || "\u672a\u77e5\u8bbe\u5907";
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
        const bad = "\u8bf7\u8f93\u5165\u57df\u540d\u3001IPv4\u3001IPv6 \u6216 CIDR \u7f51\u6bb5\uff0c\u65e0\u9700\u534f\u8bae\u548c\u7aef\u53e3\u3002";
        requireValue(host && !extra.length, bad);
        let address = host, units, size;
        if (host.includes(":")) {
            requireValue(/^[a-f\d.:]+$/i.test(host), bad);
            try { address = canonicalHost(host).slice(1,-1); }
            catch (_) { throw new Error("\u8bf7\u68c0\u67e5 IPv6 \u5730\u5740\u3002"); }
            const [left,right] = address.split("::");
            const a = left ? left.split(":") : [], b = right ? right.split(":") : [];
            units = [...a, ...Array(8-a.length-b.length).fill("0"), ...b].map(part => parseInt(part,16));
            requireValue(!units.slice(0,5).every(n => !n) || units[5] !== 65535, "\u8bf7\u4f7f\u7528\u539f\u59cb IPv4 \u5730\u5740\u3002");
            size = 16;
        } else if (/^[\d.]+$/.test(host)) {
            const parts = host.split(".");
            requireValue(parts.length === 4 && parts.every(part => /^(0|[1-9]\d{0,2})$/.test(part) && Number(part)<256),
                "\u8bf7\u68c0\u67e5 IPv4 \u5730\u5740\u3002");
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
        requireValue(/^[1-9]\d{0,2}$/.test(prefix) && bits <= width, "\u7f51\u6bb5\u524d\u7f00\u957f\u5ea6\u5e94\u4e3a 1 \u81f3 " + width + "\u3002");
        requireValue(units.every((part,i) => !(part % (2 ** Math.min(size,Math.max(0,(i+1)*size-bits))))),
            "\u8bf7\u586b\u5199\u7f51\u6bb5\u7684\u8d77\u59cb\u5730\u5740\uff0c\u4f8b\u5982 192.0.2.0/24\u3002");
        return bits === width ? address : address + "/" + bits;
    }

    // A draft's values and order can change. A stable key keeps selection attached to its row.
    let draftKey = 0;
    const batchTarget = element("select");
    batchTarget.setAttribute("aria-label", "\u6240\u9009\u5730\u533a\u7684\u51fa\u53e3");
    const regionBatch = batchBar("rule-batch", {
        list:"rules", extra:batchTarget, actions:[["apply","\u5e94\u7528\u51fa\u53e3"], ["delete","\u79fb\u9664"]],
        run:(action, ids) => editRules(true, action, ids)
    });
    const customBatch = batchBar("custom-batch", {
        list:"custom", actions:[["direct","\u76f4\u8fde"], ["proxy","\u8ddf\u968f\u4e3b\u8282\u70b9"], ["delete","\u79fb\u9664"]],
        run:(action, ids) => editRules(false, action, ids)
    });

    async function editRules(regional, action, ids) {
        const selected = new Set(ids);
        const list = el(regional ? "rules" : "custom");
        const target = regional ? batchTarget.value : action === "proxy" ? "-1" : "0";
        if (action === "delete" && !await confirmAction("\u79fb\u9664\u89c4\u5219", "\u786e\u5b9a\u79fb\u9664\u6240\u9009\u7684 " + ids.length + " \u6761\u89c4\u5219\uff1f\u4fdd\u5b58\u7b56\u7565\u540e\u751f\u6548\u3002")) return;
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
            requireValue(!field.value.trim(), "\u8bf7\u5148\u6dfb\u52a0\u4e00\u6761\u7a7a\u767d\u89c4\u5219\uff0c\u518d\u7c98\u8d34\u591a\u4e2a\u76ee\u6807\u3002");
            requireValue(list.children.length + lines.length - 1 <= 64, "\u6700\u591a\u53ef\u4fdd\u5b58 64 \u6761\u81ea\u5b9a\u4e49\u89c4\u5219\uff0c\u672c\u6b21\u672a\u6dfb\u52a0\u3002");
            const seen = new Set();
            for (const rule of list.querySelectorAll(".sb-field")) {
                if (rule.value.trim()) {
                    try { seen.add(destination(rule.value)); } catch (_) { /* Validated on save. */ }
                }
            }
            const values = lines.map((line, i) => {
                try {
                    const value = destination(line);
                    requireValue(!seen.has(value), "\u6b64\u76ee\u6807\u5df2\u5b58\u5728\uff0c\u8bf7\u5408\u5e76\u91cd\u590d\u89c4\u5219\u3002");
                    seen.add(value);
                    return value;
                } catch (e) { throw new Error("\u7b2c " + (i + 1) + " \u4e2a\u76ee\u6807\u65e0\u6548\u3002" + e.message); }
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
        field.placeholder = "example.com \u6216 192.0.2.0/24";
        field.setAttribute("aria-label","\u57df\u540d\u3001IP \u6216 CIDR \u7f51\u6bb5");
        select.setAttribute("aria-label","\u81ea\u5b9a\u4e49\u51fa\u53e3");
        select.add(new Option("\u76f4\u8fde","0"));
        select.add(new Option("\u8ddf\u968f\u4e3b\u8282\u70b9","-1"));
        select.value = String(target);
        const actions = element("div","sb-order"), error = element("p");
        error.setAttribute("role","alert");
        error.hidden = true;
        const check = customBatch.check(row.dataset.key, value || "\u81ea\u5b9a\u4e49\u89c4\u5219");
        field.onpaste = event => pasteCustom(event, row);
        field.oninput = () => {
            error.textContent = "";
            error.hidden = true;
            field.removeAttribute("aria-invalid");
            check.setAttribute("aria-label", "\u9009\u62e9\u89c4\u5219 " + (field.value.trim() || "\uff08\u7a7a\u767d\uff09"));
            updateStrategy();
        };
        for (const [action,title] of [["up","\u4e0a\u79fb"],["down","\u4e0b\u79fb"],["delete","\u79fb\u9664"]]) {
            const button = rowAction(action, title, "\u81ea\u5b9a\u4e49\u89c4\u5219");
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
        el("device-count").textContent = bypass.size ? "\u5df2\u5173\u95ed " + bypass.size + " \u53f0" : "\u5168\u90e8\u8bbe\u5907\u5df2\u542f\u7528";
        const previous = saved.routing;
        const excluded = previous.bypass || [];
        routeEdits = draft.enabled !== previous.enabled || draft.fallback !== previous.fallback ||
            !sameValue(draft.rules, previous.rules) || !sameValue(draft.custom || [], previous.custom || []) ||
            bypass.size !== excluded.length || excluded.some(mac => !bypass.has(mac));
        el("strategy-state").textContent = routeEdits ? "\u5c1a\u672a\u4fdd\u5b58" : "";
        el("route-actions").hidden = !routeEdits;
        if (routeEdits) keepFocusVisible();
        controls();
    }

    function addRule({country, target}) {
        const row = element("div", "sb-rule");
        row.dataset.key = String(++draftKey);
        const location = element("select", "sb-country"), destination = element("select", "sb-target");
        location.setAttribute("aria-label", "\u76ee\u6807 IP \u5730\u533a");
        destination.setAttribute("aria-label", "\u5730\u533a\u51fa\u53e3");
        for (const code of saved.regions) {
            const name = regionName(code);
            location.add(new Option(name !== code ? name + " \u00b7 " + code : code, code));
        }
        location.value = country;
        targets(destination, target);
        const remove = element("button", "", "\u79fb\u9664");
        remove.type = "button";
        remove.onclick = () => {
            row.remove();
            updateRouting();
        };
        const check = regionBatch.check(row.dataset.key, location.selectedIndex < 0 ? country : location.selectedOptions[0].text);
        location.onchange = () => check.setAttribute("aria-label", "\u9009\u62e9\u5730\u533a " + location.selectedOptions[0].text);
        row.append(check, location, destination, remove);
        el("rules").append(row);
        return location;
    }

    function showRouting({enabled, rules, fallback, custom = [], bypass:excluded = []}) {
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
            !await confirmAction("\u66ff\u6362\u5730\u533a\u89c4\u5219", "\u5e94\u7528\u6b64\u9884\u8bbe\u4f1a\u66ff\u6362\u5168\u90e8\u5730\u533a\u89c4\u5219\u3002\u786e\u5b9a\u7ee7\u7eed\uff1f")) return;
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
                requireValue(!seen.has(rule.value), "\u6b64\u76ee\u6807\u5df2\u5b58\u5728\uff0c\u8bf7\u5408\u5e76\u91cd\u590d\u89c4\u5219\u3002");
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
        el("editing").textContent = item.id ? "\u7f16\u8f91 \u00b7 " + label(item.outbound) : "\u65b0\u589e\u8282\u70b9";
        const access = saved.mode === "both" ? "\u540c\u65f6\u542f\u7528\u624b\u52a8\u4ee3\u7406\u548c\u900f\u660e\u4ee3\u7406" : "\u4f7f\u7528" + modes[saved.mode];
        el("edit-note").textContent = !saved.active ? "\u9996\u4e2a\u8282\u70b9\u5c06\u6210\u4e3a\u4e3b\u8282\u70b9\u3002\u5f00\u542f\u670d\u52a1\u540e\u5c06" + access + "\uff0c\u53ef\u5728\u63a5\u5165\u8bbe\u7f6e\u4e2d\u66f4\u6539\u3002" :
            saved.active === editing ? "\u6b63\u5728\u7f16\u8f91\u4e3b\u8282\u70b9\u3002\u4ee3\u7406\u8fd0\u884c\u65f6\uff0c\u4fdd\u5b58\u4f1a\u91cd\u65b0\u8fde\u63a5\u3002" :
            editing && fixedDestinations(editing).length ? "\u6b64\u8282\u70b9\u5df2\u8bbe\u4e3a\u5730\u533a\u56fa\u5b9a\u51fa\u53e3\u3002\u4fdd\u5b58\u540e\u7ed1\u5b9a\u4fdd\u6301\u4e0d\u53d8\u3002" :
            "\u4fdd\u5b58\u540e\u53ef\u5728\u8282\u70b9\u5217\u8868\u8bbe\u4e3a\u4e3b\u8282\u70b9\uff0c\u6216\u5728\u6d41\u91cf\u7b56\u7565\u4e2d\u6307\u5b9a\u4e3a\u5730\u533a\u56fa\u5b9a\u51fa\u53e3\u3002";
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
                "\u65e0\u6cd5\u8bfb\u53d6\u8282\u70b9\u914d\u7f6e\uff0cDNS \u5df2\u6682\u505c\u3002\u53ef\u70b9\u201c\u505c\u7528\u4ee3\u7406\u201d\u6682\u65f6\u6062\u590d\u76f4\u8fde\uff0c\u8bf7\u68c0\u67e5 JFFS\u3002" :
                "\u65e0\u6cd5\u8bfb\u53d6\u8282\u70b9\u914d\u7f6e\uff0c\u5df2\u6682\u65f6\u6062\u590d DNS \u76f4\u8fde\u3002\u8bf7\u5728\u91cd\u542f\u524d\u68c0\u67e5 JFFS\u3002", true);
            else if (data.error) notice(data.error, true);
            else if (!el("retry").hidden) {
                // Reading status again does not retry an unacknowledged service request.
                if (el("notify")) el("retry").hidden = true;
                else notice("");
            }
        } catch (e) {
            if (id !== generation) return;
            el("state").textContent = "\u8bfb\u53d6\u5931\u8d25";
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
        el("test-label").textContent = "\u6d4b\u8bd5\u8fde\u63a5";
        controls();
    }

    async function testConnection(payload, rowId = 0) {
        if (probe || pending) return;
        const current = probe = {id:rowId || (!edits && editing) || 0, fromEditor:!rowId};
        controls();
        const deadline = Date.now() + 16000;
        testStatus("\u6b63\u5728\u6d4b\u8bd5\u8fde\u63a5\u2026", false, rowId);
        el("test-label").textContent = "\u6d4b\u8bd5\u4e2d\u2026";
        try {
            let result = await request(payload, 16000);
            const id = result.id;
            while (result.pending) {
                if (probe !== current) return;
                requireValue(Number.isInteger(id) && id > 0 && result.id === id, "\u6d4b\u8bd5\u7f16\u53f7\u65e0\u6548\uff0c\u8bf7\u91cd\u65b0\u6d4b\u8bd5\u3002");
                await new Promise(resolve => setTimeout(resolve, 500));
                if (probe !== current) return;
                const remaining = deadline - Date.now();
                requireValue(remaining > 0, "\u8fde\u63a5\u6d4b\u8bd5\u8d85\u65f6\u3002");
                result = await request({action:"result", id}, remaining);
            }
            requireValue(Number.isFinite(result.latency_ms) && result.latency_ms >= 0, "\u672a\u80fd\u53d6\u5f97\u6d4b\u8bd5\u8017\u65f6\u3002");
            if (probe === current) testStatus("\u8fde\u63a5\u6210\u529f \u00b7 " + result.latency_ms + " ms", false, rowId);
        } catch (e) {
            if (probe === current) testStatus(Date.now() >= deadline ? "\u8fde\u63a5\u6d4b\u8bd5\u8d85\u65f6\u3002" : e.message, true, rowId);
        } finally {
            if (probe === current) {
                probe = null;
                el("test-label").textContent = "\u6d4b\u8bd5\u8fde\u63a5";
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
                requireValue(port !== 17300 && port !== 17890, "\u6b64\u7aef\u53e3\u5df2\u88ab\u8def\u7531\u5668\u4fdd\u7559\uff0c\u8bf7\u6362\u4e00\u4e2a\u7aef\u53e3\u3002");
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
                    databaseStatus(db, "\u6b63\u5728\u68c0\u67e5\u66f4\u65b0\u2026");
                    try {
                        await request({action:db + "_update"});
                        updating.add(db);
                    } catch (error) {
                        errors.push((db === "geo" ? "DB-IP \u00b7 " : "DustinWin / Loyalsoldier \u00b7 ") + error.message);
                        databaseStatus(db, error.message, "error");
                    }
                }
                notice(errors.join("\u3000"), errors.length > 0);
                delay = 1000;
                return;
            }
            notice("\u6b63\u5728\u5904\u7406\u2026");
            const result = await request(payload);
            if (action === "check") {
                notice("\u914d\u7f6e\u68c0\u67e5\u901a\u8fc7\u3002\u5c1a\u672a\u6d4b\u8bd5\u8282\u70b9\u8fde\u63a5\u3002");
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
                const messages = {save:"\u8282\u70b9\u5df2\u4fdd\u5b58\u3002", access:"\u63a5\u5165\u8bbe\u7f6e\u5df2\u4fdd\u5b58\u3002", select:"\u5df2\u5207\u6362\u4e3b\u8282\u70b9\u3002", delete:"\u8282\u70b9\u5df2\u5220\u9664\u3002", delete_many:"\u5df2\u5220\u9664\u6240\u9009\u8282\u70b9\u3002", routing:"\u6d41\u91cf\u7b56\u7565\u5df2\u4fdd\u5b58\u3002"};
                if (!result.notifyFailed) notice(messages[action] || "\u5df2\u53d1\u9001\u670d\u52a1\u8bf7\u6c42\u3002");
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
        list:"srv-list", actions:[["enable","\u542f\u7528"], ["disable","\u505c\u7528"], ["delete","\u5220\u9664"]],
        async run(key, keys) {
            if (!serverData || serverBusy || serverDraft || serverData.unreadable) return;
            const items = serverData.items.filter(item => keys.includes(String(item.id)));
            if (items.length !== keys.length) return serverNotice("\u670d\u52a1\u7aef\u5217\u8868\u5df2\u53d8\u5316\uff0c\u8bf7\u91cd\u65b0\u9009\u62e9\u3002", true);
            const ids = items.map(item => item.id);
            if (key === "delete") {
                if (await confirmAction("\u5220\u9664\u670d\u52a1\u7aef", "\u786e\u5b9a\u5220\u9664\u6240\u9009\u7684 " + ids.length + " \u4e2a\u670d\u52a1\u7aef\u53ca\u5176\u51ed\u636e\uff1f\u539f\u6709\u8fde\u63a5\u5c06\u4e2d\u65ad\uff0c\u6b64\u64cd\u4f5c\u65e0\u6cd5\u64a4\u9500\u3002"))
                    serverSend("delete_many", {ids}, "\u5df2\u5220\u9664\u6240\u9009\u670d\u52a1\u7aef\u3002");
                return;
            }
            const enabled = key === "enable";
            const changed = items.filter(item => item.enabled !== enabled);
            if (!changed.length) return serverNotice(enabled ? "\u6240\u9009\u670d\u52a1\u7aef\u5747\u5df2\u542f\u7528\u3002" : "\u6240\u9009\u670d\u52a1\u7aef\u5747\u5df2\u505c\u7528\u3002");
            const payload = {ids:changed.map(item => item.id), enabled};
            const wan = changed.filter(item => item.scope === "wan");
            if (enabled && wan.length) {
                const ports = wan.map(item => item.name + " \u00b7 " + network(item) + " " + item.port).join("\n");
                if (!await confirmAction("\u5f00\u653e\u516c\u7f51\u5165\u53e3", "\u786e\u8ba4\u5728\u4e3b WAN IPv4 \u5f00\u653e\u4ee5\u4e0b\u516c\u7f51\u5165\u53e3\uff1f\n" + ports +
                    "\n\u6301\u6709\u51ed\u636e\u7684\u8bbe\u5907\u53ef\u8bbf\u95ee\u6574\u4e2a\u5bb6\u5ead\u5c40\u57df\u7f51\u3001NAS\u3001\u8def\u7531\u5668\u7ba1\u7406\u5730\u5740\u548c\u516c\u7f51\u3002")) return;
                payload.confirm_wan = true;
            } else if (!enabled && !await confirmAction("\u505c\u7528\u670d\u52a1\u7aef", "\u505c\u7528\u6240\u9009\u670d\u52a1\u7aef\u5c06\u4e2d\u65ad\u73b0\u6709\u8fde\u63a5\u3002\u786e\u5b9a\u7ee7\u7eed\uff1f")) return;
            serverSend("toggle_many", payload, enabled ? "\u5df2\u63d0\u4ea4\u542f\u7528\u8bf7\u6c42\u3002" : "\u5df2\u63d0\u4ea4\u505c\u7528\u8bf7\u6c42\u3002");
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
            serverAlert("\u65e0\u6cd5\u8bfb\u53d6\u670d\u52a1\u7aef\u72b6\u6001\uff0c\u8bf7\u68c0\u67e5\u56fa\u4ef6\u7248\u672c\u3002");
            return;
        }
        const changed = !serverData || ["revision", "running", "failed", "applied", "wan_ready", "unreadable"]
            .some(key => serverData[key] !== data[key]) ||
            data.items.some((entry, i) => entry.host !== (serverData.items[i] || {}).host);
        if (!serverData || data.revision !== serverData.revision) serverBatch.clear();
        serverData = data;
        serverControls();
        serverAlert(data.unreadable ? "\u65e0\u6cd5\u8bfb\u53d6\u670d\u52a1\u7aef\u914d\u7f6e\uff0c\u8bf7\u68c0\u67e5 JFFS\u3002" :
            data.failed ? "\u670d\u52a1\u7aef\u542f\u52a8\u5931\u8d25\uff0c\u8bf7\u68c0\u67e5\u7aef\u53e3\u3001\u63a5\u53e3\u548c\u7cfb\u7edf\u65e5\u5fd7\u3002" : "");
        if (!changed) return;
        const items = data.items, enabled = items.filter(item => item.enabled);
        const wan = enabled.filter(item => item.scope === "wan").length;
        const failed = data.failed || data.unreadable, running = data.running && data.applied;
        const state = srv("state");
        state.dataset.state = failed ? "error" : running ? "running" : "stopped";
        state.textContent = data.unreadable ? "\u8bfb\u53d6\u5931\u8d25" : data.failed ? "\u542f\u52a8\u5931\u8d25" :
            wan && !data.wan_ready ? (running ? "\u90e8\u5206\u8fd0\u884c" : "\u7b49\u5f85 WAN") : running ? "\u8fd0\u884c\u4e2d" : enabled.length ? "\u7b49\u5f85\u542f\u52a8" :
                data.running ? "\u6b63\u5728\u505c\u7528" : "\u5df2\u505c\u7528";
        srv("active").textContent = data.wan_ready ? "\u516c\u7f51\u5165\u53e3\u5df2\u5f00\u653e" : data.unreadable ? "\u8bf7\u68c0\u67e5\u670d\u52a1\u7aef\u72b6\u6001" :
            wan ? "\u516c\u7f51\u5165\u53e3\u5f85\u8fde\u63a5" : "\u516c\u7f51\u5165\u53e3\u5df2\u5173\u95ed";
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
            const status = !item.enabled ? "\u5df2\u505c\u7528" : failed ? "\u5f02\u5e38" : ready ? "\u8fd0\u884c\u4e2d" :
                isWAN && !data.wan_ready ? "\u7b49\u5f85 WAN" : "\u7b49\u5f85\u542f\u52a8";
            title.append(element("strong", "", item.name), element("span", isWAN ? "sb-node-id sb-wan" : "sb-node-id",
                isWAN ? "\u516c\u7f51" : "\u4e3b\u5c40\u57df\u7f51"), element("span", ready ? "sb-current" : "sb-node-id", status));
            const detail = (item.host ? item.host + ":" + item.port : "\u7b49\u5f85\u5c40\u57df\u7f51\u8fde\u63a5") + " \u00b7 " + network(item);
            info.append(title, element("p", "sb-server", serverTypes[item.type]), element("p", "sb-server", detail));
            info.title = item.name + "\n" + detail;
            const actions = element("div", "sb-line sb-node-actions");
            for (const [action, text] of [["toggle", item.enabled ? "\u505c\u7528" : "\u542f\u7528"], ["edit","\u7f16\u8f91"],
                ["share","\u5206\u4eab"], ["reset","\u91cd\u7f6e\u5bc6\u94a5"], ["delete","\u5220\u9664"]]) {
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
        srv("auth").textContent = reality ? "\u81ea\u52a8\u751f\u6210 UUID \u548c Reality \u5bc6\u94a5\uff0c\u4f7f\u7528 xtls-rprx-vision\u3002\u63e1\u624b\u57df\u540d\u5e94\u652f\u6301 TCP 443 \u4e0a\u7684 TLS 1.3\u3002" :
            "\u81ea\u52a8\u751f\u6210" + (type === "ws" ? " UUID " : "\u5f3a\u5bc6\u7801") + "\u548c\u81ea\u7b7e\u8bc1\u4e66\u3002\u5206\u4eab\u7684\u5ba2\u6237\u7aef\u914d\u7f6e\u4f1a\u56fa\u5b9a\u8bc1\u4e66\u516c\u94a5\u3002";
        const lan = srv("scope").value === "lan";
        srv("warning").hidden = srv("host-row").hidden = srv("host").disabled = lan;
        srv("lan-row").hidden = !lan;
        srv("save").textContent = srv("enable").checked ? "\u4fdd\u5b58\u5e76\u542f\u7528" : "\u4fdd\u5b58";
    }

    function editServer(item) {
        serverNotice("");
        serverDraft = {item, revision:serverData.revision};
        srv("host").value = item.scope === "wan" ? item.host : "";
        srv("title").textContent = item.id ? "\u7f16\u8f91\u670d\u52a1\u7aef" : "\u521b\u5efa\u670d\u52a1\u7aef";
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
        if (!await confirmAction("\u5f00\u653e\u516c\u7f51\u5165\u53e3", "\u786e\u8ba4\u5728\u4e3b WAN IPv4 \u5f00\u653e " + network(item) + " " + item.port + " \u7aef\u53e3\uff1f\n" +
            "\u6301\u6709\u51ed\u636e\u7684\u8bbe\u5907\u53ef\u8bbf\u95ee\u6574\u4e2a\u5bb6\u5ead\u5c40\u57df\u7f51\u3001NAS\u3001\u8def\u7531\u5668\u7ba1\u7406\u5730\u5740\u548c\u516c\u7f51\u3002")) return false;
        payload.confirm_wan = true;
        return true;
    }

    async function serverAction(action, item) {
        if (serverBusy || serverDraft) return;
        const payload = {id:item.id};
        if (action === "edit") editServer(item);
        if (action === "toggle") {
            payload.enabled = !item.enabled;
            if (!payload.enabled || await confirmWAN(item, payload)) serverSend(action, payload, "\u5df2\u63d0\u4ea4\u5165\u53e3\u72b6\u6001\u53d8\u66f4\u3002");
        }
        if (action === "delete" && await confirmAction("\u5220\u9664\u670d\u52a1\u7aef", "\u786e\u5b9a\u5220\u9664\u670d\u52a1\u7aef\u201c" + item.name + "\u201d\u53ca\u5176\u51ed\u636e\uff1f\u539f\u6709\u8fde\u63a5\u5c06\u4e2d\u65ad\u3002"))
            serverSend(action, payload, "\u670d\u52a1\u7aef\u5df2\u5220\u9664\u3002");
        if (action === "reset" && await confirmAction("\u91cd\u7f6e\u51ed\u636e", "\u786e\u5b9a\u91cd\u7f6e\u201c" + item.name + "\u201d\u7684\u5168\u90e8\u51ed\u636e\uff1f\u6240\u6709\u8bbe\u5907\u90fd\u9700\u8981\u91cd\u65b0\u5bfc\u5165\u914d\u7f6e\u3002"))
            serverSend(action, payload, "\u51ed\u636e\u5df2\u91cd\u7f6e\uff0c\u8bf7\u91cd\u65b0\u5206\u4eab\u914d\u7f6e\u3002");
        if (action === "share") {
            clearShare();
            draft = {server:item, id:item.id, revision:serverData.revision};
            el("share-title").textContent = "\u5206\u4eab\u670d\u52a1\u7aef";
            el("share-name").textContent = item.name + " \u00b7 " + serverTypes[item.type] + (item.enabled ? "" : " \u00b7 \u5df2\u505c\u7528");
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
        if (!await confirmAction("\u505c\u7528\u5168\u90e8\u5165\u53e3", "\u786e\u5b9a\u505c\u7528\u5168\u90e8\u670d\u52a1\u7aef\u5165\u53e3\uff1f\u6240\u6709\u670d\u52a1\u7aef\u8fde\u63a5\u5c06\u4e2d\u65ad\u3002" +
            (serverDraft ? "\u5f53\u524d\u670d\u52a1\u7aef\u8349\u7a3f\u4f1a\u88ab\u4e22\u5f03\u3002" : ""))) return;
        endServerEdit();
        serverSend("stop", {}, "\u5df2\u8bf7\u6c42\u505c\u7528\u5168\u90e8\u5165\u53e3\u3002");
    };
    srv("form").onchange = serverFields;
    srv("form").onsubmit = async event => {
        event.preventDefault();
        const item = serverDraft.item;
        const server = {enabled:srv("enable").checked, port:Number(srv("port").value)};
        for (const key of ["name","type","scope"]) server[key] = srv(key).value.trim();
        if (server.scope === "wan") server.host = srv("host").value.trim();
        else if (!lanAddress) return serverNotice("\u7b49\u5f85\u8def\u7531\u5668\u83b7\u53d6\u5c40\u57df\u7f51\u5730\u5740\u540e\u518d\u4fdd\u5b58\u3002", true);
        if (server.type === "ws") server.path = srv("path").value.trim();
        if (server.type === "reality") server.sni = srv("sni").value.trim();
        if (!server.name || new TextEncoder().encode(server.name).length > 64)
            return serverNotice("\u8bf7\u8f93\u5165\u540d\u79f0\uff0c\u6700\u591a 64 \u4e2a UTF-8 \u5b57\u8282\u3002", true);
        if (server.scope === "wan" && (!server.host || !/^[a-zA-Z0-9.-]+$/.test(server.host)))
            return serverNotice("\u8bf7\u586b\u5199\u5206\u4eab\u57df\u540d\u6216 IPv4 \u5730\u5740\uff0c\u65e0\u9700\u534f\u8bae\u6216\u7aef\u53e3\u3002", true);
        if (server.type === "ws" && !/^\/[A-Za-z0-9/_.~-]*$/.test(server.path))
            return serverNotice("\u8def\u5f84\u5fc5\u987b\u4ee5 / \u5f00\u5934\uff0c\u4ec5\u652f\u6301\u82f1\u6587\u5b57\u6bcd\u3001\u6570\u5b57\u548c / _ . ~ -\u3002", true);
        if (server.type === "reality" && !/^[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/.test(server.sni))
            return serverNotice("\u8bf7\u586b\u5199\u652f\u6301 TLS 1.3 \u7684\u516c\u7f51\u63e1\u624b\u57df\u540d\u3002", true);
        if (server.sni && server.host && server.sni.toLowerCase() === server.host.toLowerCase())
            return serverNotice("\u63e1\u624b\u57df\u540d\u5fc5\u987b\u4e0e\u5206\u4eab\u5730\u5740\u4e0d\u540c\u3002", true);
        const payload = {id:item.id, server};
        if (item.id && (server.type !== item.type || server.scope !== item.scope || (server.scope === "wan" && server.host !== item.host)) &&
            !await confirmAction("\u91cd\u7f6e\u51ed\u636e", "\u66f4\u6362\u534f\u8bae\u3001\u76d1\u542c\u8303\u56f4\u6216\u516c\u7f51\u5206\u4eab\u5730\u5740\u4f1a\u91cd\u7f6e\u51ed\u636e\uff0c\u6240\u6709\u8bbe\u5907\u90fd\u9700\u91cd\u65b0\u5bfc\u5165\u914d\u7f6e\u3002\u786e\u5b9a\u7ee7\u7eed\uff1f")) return;
        if (!server.enabled || await confirmWAN(server, payload)) serverSend("save", payload, "\u670d\u52a1\u7aef\u5df2\u4fdd\u5b58\u3002\u8bf7\u901a\u8fc7\u201c\u5206\u4eab\u201d\u83b7\u53d6\u5ba2\u6237\u7aef\u914d\u7f6e\u3002");
    };

    // Parse locally. Never send a subscription URL, full config, or raw link to the router.
    function base64(text) {
        const binary = atob(text.replace(/-/g, "+").replace(/_/g, "/"));
        return new TextDecoder("utf-8", {fatal:true}).decode(Uint8Array.from(binary, x => x.charCodeAt(0)));
    }

    function fields(obj, keys) {
        requireValue(obj && typeof obj === "object" && !Array.isArray(obj), "\u8282\u70b9\u683c\u5f0f\u9519\u8bef\u3002");
        const allowed = keys.split(" ");
        for (const k of Object.keys(obj)) {
            requireValue(k && allowed.includes(k) && obj[k] != null, "\u5305\u542b\u4e0d\u652f\u6301\u7684\u9009\u9879\uff0c\u8bf7\u68c0\u67e5\u914d\u7f6e\u3002");
            if (typeof obj[k] === "string") {
                requireValue(!/[\x00-\x1f\x7f]/.test(obj[k]), "\u8282\u70b9\u5b57\u6bb5\u4e2d\u5305\u542b\u63a7\u5236\u5b57\u7b26\u3002");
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
                requireValue(!names.has(key), "\u8282\u70b9 JSON \u4e2d\u6709\u91cd\u590d\u5b57\u6bb5\u3002");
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
        requireValue(/^[a-z0-9_-]+$/i.test(encoded), "\u5206\u4eab\u94fe\u63a5\u4e2d\u7684\u6269\u5c55\u53c2\u6570\u683c\u5f0f\u6709\u8bef\u3002");
        const extra = nodeJSON(base64(encoded));
        fields(extra, "tls network " + (o.type === "vless" ? "transport multiplex" : "obfs " + hyExtras));
        for (const [key, names] of [["tls", tlsExtras], ["transport", transportExtras], ["obfs", obfsExtras]]) {
            if (!(key in extra)) continue;
            fields(extra[key], names);
            requireValue(o[key] && Object.keys(extra[key]).length, "\u6269\u5c55\u53c2\u6570\u4e0e\u94fe\u63a5\u4e2d\u7684\u534f\u8bae\u6216\u4f20\u8f93\u65b9\u5f0f\u4e0d\u7b26\u3002");
            if (key === "transport" && extra[key].headers && o[key].headers) {
                requireValue(typeof extra[key].headers === "object" && !Array.isArray(extra[key].headers) &&
                    !Object.keys(extra[key].headers).some(k => k.toLowerCase() === "host"), "\u5206\u4eab\u94fe\u63a5\u4e2d\u6709\u91cd\u590d\u7684 Host\u3002");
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
        requireValue(Object.prototype.hasOwnProperty.call(options, type), "\u4e0d\u652f\u6301\u6b64\u4f20\u8f93\u65b9\u5f0f\u3002");
        for (const key of "path host ed eh method serviceName mode quicSecurity key".split(" ")) {
            requireValue(!(key in q) || options[type].split(" ").includes(key), "\u4f20\u8f93\u53c2\u6570\u4e0e\u4f20\u8f93\u65b9\u5f0f\u4e0d\u7b26\u3002");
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
        requireValue(!q.mode || q.mode === "gun", "\u4e0d\u652f\u6301\u6b64 gRPC \u6a21\u5f0f\u3002");
        requireValue((!q.quicSecurity || q.quicSecurity === "none") && !q.key, "QUIC \u4e0d\u652f\u6301\u989d\u5916\u52a0\u5bc6\u3002");
    }

    function linkNumber(value) {
        requireValue(/^\d+$/.test(value) && Number.isSafeInteger(Number(value)), "\u8bf7\u68c0\u67e5\u94fe\u63a5\u4e2d\u7684\u6570\u503c\u3002");
        return Number(value);
    }

    function readHysteria(o, q) {
        if ("obfs" in q || "obfs-password" in q) o.obfs = {type:q.obfs, password:q["obfs-password"]};
        if ("mport" in q) {
            o.server_ports = q.mport.split(",").map(part => {
                const match = /^(\d{1,5})(?:[:-](\d{1,5}))?$/.exec(part);
                requireValue(match, "\u8bf7\u68c0\u67e5 Hysteria 2 \u8df3\u8dc3\u7aef\u53e3\u3002");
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
        requireValue(!v.type || v.type === "none", "\u4e0d\u652f\u6301\u6b64 VMess \u4f2a\u88c5\u65b9\u5f0f\u3002");
        return linkedNode({
            type:"vmess", tag:v.ps || "", server:v.add, server_port:Number(v.port),
            uuid:v.id, alter_id:Number(v.aid || 0), security:v.scy || "auto"
        }, {type:v.net, path:v.path, host:v.host, security:v.tls, sni:v.sni, alpn:v.alpn, fp:v.fp});
    }

    class NeedCertificate extends Error {
        constructor(pem) {
            super("\u8bf7\u63d0\u4f9b\u94fe\u63a5\u5bf9\u5e94\u7684\u516c\u5f00\u8bc1\u4e66\uff0c\u6216\u6539\u7528\u901a\u7528\u94fe\u63a5\u3002");
            this.pem = pem;
        }
    }

    function linkedNode(o, q, proof, pem) {
        const security = q.security || (tlsOnly(o.type) ? "tls" : "none");
        requireValue(["tls", "none", "reality"].includes(security) && (!tlsOnly(o.type) || security === "tls"), "\u4e0d\u652f\u6301\u6b64\u8fde\u63a5\u5b89\u5168\u9009\u9879\u3002");
        requireValue(security === "reality" || !(q.pbk || q.sid), "Reality \u53c2\u6570\u4e0e\u5b89\u5168\u8bbe\u7f6e\u4e0d\u7b26\u3002");
        requireValue(security !== "none" || !(q.sni || q.alpn || q.fp), "\u8bf7\u660e\u786e\u6307\u5b9a TLS \u6216 Reality\u3002");
        if ("pinSHA256" in q || "pcs" in q || "bt10spki" in q || pem !== undefined) {
            requireValue(security === "tls" && ["vless","hysteria2"].includes(o.type) &&
                (!("bt10spki" in q) || q.bt10spki), "\u8bf7\u68c0\u67e5\u8bc1\u4e66\u6821\u9a8c\u53c2\u6570\u3002");
            for (const key of ["pinSHA256", "pcs"]) {
                if (!(key in q)) continue;
                const value = q[key];
                requireValue(validFingerprint(value) || /^[0-9a-f]{64}$/i.test(value), "\u8bf7\u68c0\u67e5\u8bc1\u4e66 SHA-256 \u6307\u7eb9\u3002");
                const hash = value.toUpperCase().replace(/:/g, "").match(/../g).join(":");
                requireValue(!o.bt10_cert_sha256 || o.bt10_cert_sha256 === hash, "\u94fe\u63a5\u4e2d\u7684\u8bc1\u4e66\u6307\u7eb9\u4e0d\u4e00\u81f4\u3002");
                o.bt10_cert_sha256 = hash;
            }
            if (!q.bt10spki || pem !== undefined) {
                requireValue(o.bt10_cert_sha256 && (pem === undefined || pem),
                    "\u7f3a\u5c11\u5b8c\u6574\u7684\u8bc1\u4e66\u6216\u8bc1\u4e66 SHA-256 \u6307\u7eb9\u3002");
                if (!proof) throw new NeedCertificate(pem);
                requireValue(proof.fingerprint === o.bt10_cert_sha256 && (!q.bt10spki || proof.pin === q.bt10spki),
                    "\u516c\u5f00\u8bc1\u4e66\u4e0e\u94fe\u63a5\u4e2d\u7684\u6307\u7eb9\u6216\u516c\u94a5\u4e0d\u5339\u914d\u3002");
                q.bt10spki = proof.pin;
            }
        }
        if (security !== "none") {
            const tls = o.tls = {enabled:true};
            if (q.sni) tls.server_name = q.sni;
            if (q.bt10spki) tls.certificate_public_key_sha256 = [q.bt10spki];
            if (q.alpn) {
                requireValue(!/[^\x20-\x7e]/.test(q.alpn), "ALPN \u4ec5\u652f\u6301\u53ef\u89c1 ASCII \u5b57\u7b26\u3002");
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
        const invalid = "\u5c0f\u706b\u7bad\u94fe\u63a5\u4e2d\u7684 UUID\u3001\u5730\u5740\u6216\u7aef\u53e3\u65e0\u6548\u3002";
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
        const duplicate = "\u5c0f\u706b\u7bad\u94fe\u63a5\u4e2d\u6709\u91cd\u590d\u6216\u51b2\u7a81\u7684\u53c2\u6570\u3002";
        requireValue(!("bt10" in q), duplicate);
        for (const flag of ["tls", "udp", "mux", "h2"])
            requireValue(!(flag in q) || /^[01]$/.test(q[flag]), "\u8bf7\u68c0\u67e5\u5c0f\u706b\u7bad\u94fe\u63a5\u7684\u5f00\u5173\u53c2\u6570\u3002");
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
                notes.push(q.fp + " \u4f7f\u7528\u5185\u6838\u81ea\u5e26\u7684 Chrome \u6307\u7eb9\uff0c\u7248\u672c\u53ef\u80fd\u4e0d\u540c\u3002");
                q.fp = "chrome";
            } else q.fp = q.fp.toLowerCase();
        }
        if (q.h2 === "1" && !("alpn" in q)) {
            requireValue(q.type !== "quic", "QUIC \u4e0d\u652f\u6301 HTTP/2\uff0c\u8bf7\u68c0\u67e5\u94fe\u63a5\u4e2d\u7684 h2 \u5f00\u5173\u3002");
            // HTTP Upgrade and WebSocket start with an HTTP/1.1 handshake.
            // Advertising h2 here can make a working node fail to connect.
            const upgrade = q.type === "httpupgrade" || q.type === "ws";
            if (upgrade) notes.push("\u5347\u7ea7\u63e1\u624b\u4f7f\u7528 HTTP/1.1\uff0c\u5df2\u5ffd\u7565 h2 \u5f00\u5173\u3002");
            if (q.security === "tls" || q.security === "reality")
                q.alpn = upgrade ? "http/1.1" : q.type === "grpc" ? "h2" : "h2,http/1.1";
        }
        if (q.udp === "0") o.network = "tcp"; // Default includes TCP and UDP.
        if (q.mux === "1") {
            o.multiplex = {enabled:true, protocol:"h2mux"};
            notes.push("\u591a\u8def\u590d\u7528\u91c7\u7528 h2mux\uff0c\u8bf7\u786e\u8ba4\u670d\u52a1\u7aef\u652f\u6301\u3002");
        }
        for (const key of ["remarks", "obfs", "tls", "udp", "mux", "h2"]) delete q[key];
        if (notes.length) importNotes.set(o, "\u5c0f\u706b\u7bad\u5bfc\u5165\u63d0\u793a \u00b7 " + notes.join(""));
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
        requireValue(!/[\x00-\x1f\x7f]| -> |:\/\/.*:\/\//.test(text), "\u8bf7\u4e00\u6b21\u5bfc\u5165\u4e00\u4e2a\u8282\u70b9\u3002");
        if (text.startsWith("vmess://")) return vmessLink(text);
        if (text.startsWith("ss://") && !text.split("#")[0].includes("@")) {
            const [encoded, tag] = text.slice(5).split("#");
            const data = base64(encoded);
            const split = data.lastIndexOf("@");
            requireValue(split > 0, "\u65e0\u6cd5\u89e3\u6790 Shadowsocks \u94fe\u63a5\u3002");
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
            "\u8bf7\u63d0\u4f9b\u5e26\u7aef\u53e3\u7684\u5355\u4e2a\u8282\u70b9\u94fe\u63a5\uff0c\u4e0d\u652f\u6301\u8ba2\u9605\u7f51\u5740\u3002");
        const o = {type:type, server:url.hostname.replace(/^\[|\]$/g, ""),
            server_port:Number(url.port || 443), tag:decodeURIComponent(url.hash.slice(1))};
        let user = decodeURIComponent(url.username);
        let password = decodeURIComponent(url.password);
        if (proto === "socks" && user && !url.password && !text.slice(8).split("@")[0].includes(":")) {
            // v2rayN and v2rayNG use base64url(user:password) under socks://.
            const auth = base64(user);
            const split = auth.indexOf(":");
            requireValue(split > 0 || auth === ":", "\u65e0\u6cd5\u89e3\u6790 SOCKS5 \u51ed\u636e\u3002");
            user = auth.slice(0, split);
            password = auth.slice(split + 1);
        }
        const q = Object.create(null);
        for (const [k, v] of url.searchParams) {
            requireValue(q[k] === undefined, "\u5206\u4eab\u94fe\u63a5\u4e2d\u6709\u91cd\u590d\u53c2\u6570\u3002");
            q[k] = v;
        }
        if (ranges) {
            requireValue(!("mport" in q), "\u5206\u4eab\u94fe\u63a5\u4e2d\u6709\u91cd\u590d\u7684\u8df3\u8dc3\u7aef\u53e3\u3002");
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
            requireValue(!(key in q), "\u5206\u4eab\u94fe\u63a5\u4e2d\u6709\u91cd\u590d\u53c2\u6570\u3002");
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
                requireValue(/^[01]$/.test(q.tfo), "\u8bf7\u68c0\u67e5 TCP \u5feb\u901f\u6253\u5f00\u53c2\u6570\u3002");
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
            "\u4e0d\u652f\u6301\u6b64\u52a0\u5bc6\u9009\u9879\u6216\u8df3\u8fc7\u8bc1\u4e66\u9a8c\u8bc1\u3002");
        if (type === "shadowsocks") {
            const credentials = url.password ? user + ":" + decodeURIComponent(url.password) :
                user.includes(":") ? user : base64(user);
            const i = credentials.indexOf(":");
            requireValue(i > 0, "\u65e0\u6cd5\u89e3\u6790 Shadowsocks \u51ed\u636e\u3002");
            o.method = credentials.slice(0, i);
            o.password = credentials.slice(i + 1);
        } else if (optionalAuth(type)) {
            if (type === "socks") o.version = "5";
            if (user) o.username = user;
            if (password) o.password = password;
            if (proto === "https") {
                requireValue(!q.security || q.security === "tls", "HTTPS \u4ee3\u7406\u5fc5\u987b\u542f\u7528 TLS\u3002");
                q.security = "tls";
            }
        } else if (type === "hysteria2") {
            // Preserve the separator even for a userpass with an empty password.
            const auth = text.slice(text.indexOf("://") + 3).split(/[/?#]/)[0];
            requireValue(auth.includes("@"), "\u7f3a\u5c11 Hysteria 2 \u5bc6\u7801\u3002");
            o.password = decodeURIComponent(auth.slice(0, auth.lastIndexOf("@")));
        } else {
            requireValue(!url.password && !(type === "vless" && /^vless:\/\/[^@]*:/i.test(text.split("@")[0])),
                "\u51ed\u636e\u4e2d\u7684\u7279\u6b8a\u5b57\u7b26\u9700\u8981 URL \u7f16\u7801\u3002");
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
                "\u51fa\u53e3\u548c\u4e2d\u8f6c\u5730\u5740\u76f8\u540c\uff0c\u7aef\u53e3\u6216\u8df3\u8dc3\u8303\u56f4\u91cd\u53e0\u3002");
        }
        const quic = outbound.type === "hysteria2" || (outbound.transport && outbound.transport.type === "quic");
        const network = quic ? "udp" : "tcp";
        requireValue(!(quic && via.type === "http") && (!via.network || [].concat(via.network).includes(network)),
            "\u6b64\u51fa\u53e3\u9700\u8981\u652f\u6301 " + network.toUpperCase() + " \u7684\u4e2d\u8f6c\u8282\u70b9\u3002");
    }

    function importNode(text, proof) {
        requireValue(text.length > 0 && text.length <= (text.startsWith("{") ? 24576 : 131072), "\u8bf7\u68c0\u67e5\u8282\u70b9\u957f\u5ea6\u3002");
        if (text.startsWith("{")) return importedNode(nodeJSON(text));
        requireValue(!/[\x00-\x1f\x7f]/.test(text), "\u8bf7\u9010\u6761\u5bfc\u5165\u8282\u70b9\uff0c\u53cc\u8df3\u8bf7\u4f7f\u7528\u5b8c\u6574\u53cc\u8df3\u94fe\u63a5\u3002");
        if (text.includes(" -> ")) {
            const parts = text.split(" -> ");
            requireValue(parts.length === 2 && parts.every(s => /^\S+:\/\/\S+$/.test(s)), "\u8bf7\u68c0\u67e5\u53cc\u8df3\u94fe\u63a5\u3002");
            text = "bt10://chain?" + new URLSearchParams({v:"1", outbound:parts[0], relay:parts[1]});
        }
        if (text.startsWith("bt10://")) {
            decodeURIComponent(text);
            const url = new URL(text);
            const params = url.searchParams;
            requireValue(importer === exit && text.startsWith("bt10://chain?") && !url.hash &&
                Array.from(params).length === 3 && params.get("v") === "1" &&
                params.get("outbound") && params.get("relay"), "\u8bf7\u4ece\u51fa\u53e3\u8282\u70b9\u5bfc\u5165\u5b8c\u6574\u7684\u53cc\u8df3\u94fe\u63a5\u3002");
            // Only two ordinary proxy URIs. No nested profiles, rules, or server-side fetches.
            function hop(name) {
                try {
                    return importedLink(params.get(name));
                } catch (e) {
                    if (e instanceof NeedCertificate) throw new Error("\u8bf7\u5206\u522b\u5bfc\u5165\u5e26\u8bc1\u4e66\u7684\u8282\u70b9\uff0c\u6216\u4f7f\u7528\u5b8c\u6574\u53cc\u8df3\u94fe\u63a5\u3002");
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
        requireValue(/^(?:vless|hy2|hysteria2):\/\//i.test(text), "\u4ec5\u652f\u6301\u5bfc\u5165 VLESS \u6216 Hysteria 2 \u8282\u70b9\u3002");
        return importedNode(shareLink(text, proof));
    }

    function importedNode(o) {
        requireValue(o && ["vless", "hysteria2"].includes(o.type), "\u4ec5\u652f\u6301\u5bfc\u5165 VLESS \u6216 Hysteria 2 \u8282\u70b9\u3002");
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
                "\u8bf7\u68c0\u67e5 " + k + "\uff0c\u8303\u56f4\u4e3a " + min + " \u81f3 " + max + "\u3002");
        }
    }

    function nodeFlags(o, names) {
        for (const k of names.split(" ")) requireValue(!(k in o) || typeof o[k] === "boolean", k + " \u5fc5\u987b\u4e3a\u5e03\u5c14\u503c\u3002");
    }

    function durationMS(value) {
        const parts = typeof value === "string" && /^([1-9][0-9]*)(ms|s|m|h)$/.exec(value);
        const ms = parts && Number(parts[1]) * ({ms:1, s:1000, m:60000, h:3600000})[parts[2]];
        requireValue(Number.isSafeInteger(ms) && Number(parts[1]) <= 2147483647 && ms <= 9223372036854, "\u65f6\u957f\u987b\u4e3a\u6b63\u6574\u6570\u548c\u5355\u4f4d ms\u3001s\u3001m \u6216 h\u3002");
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
        requireValue(typeof tr.type === "string" && Object.prototype.hasOwnProperty.call(names, tr.type), "\u4e0d\u652f\u6301\u6b64\u4f20\u8f93\u65b9\u5f0f\u3002");
        fields(tr, "type " + names[tr.type]);
        for (const key of ["path", "service_name"]) {
            if (key in tr) requireValue(nodeString(tr[key], 1024, true), "\u8bf7\u68c0\u67e5\u4f20\u8f93\u8def\u5f84\u6216\u670d\u52a1\u540d\u3002");
        }
        for (const key of ["method", "early_data_header_name"]) {
            if (key in tr) requireValue(token(tr[key]), "\u8bf7\u68c0\u67e5 HTTP \u65b9\u6cd5\u6216\u65e9\u671f\u6570\u636e\u5934\u540d\u79f0\u3002");
        }
        if ("host" in tr) {
            const hosts = tr.type === "http" ? tr.host : [tr.host];
            requireValue(validNodeList(hosts, s => nodeString(s, 256) && !/[\s,]/.test(s)), "\u8bf7\u68c0\u67e5\u4f20\u8f93 Host\u3002");
        }
        nodeNumbers(tr, "max_early_data", 0, 65535);
        nodeFlags(tr, "permit_without_stream");
        for (const key of ["idle_timeout", "ping_timeout"]) if (key in tr) durationMS(tr[key]);
        if ("headers" in tr) {
            const headers = tr.headers, seen = new Set();
            requireValue(typeof headers === "object" && !Array.isArray(headers) && Object.keys(headers).length <= 32,
                "\u4f20\u8f93\u8bf7\u6c42\u5934\u5fc5\u987b\u4e3a\u5bf9\u8c61\uff0c\u6700\u591a 32 \u7ec4\u3002");
            for (const [key, value] of Object.entries(headers)) {
                const name = key.toLowerCase(), list = Array.isArray(value) ? value : [value];
                requireValue(name !== "host" || tr.type === "ws", "\u8bf7\u5728\u4e13\u7528 Host \u680f\u586b\u5199\u4e3b\u673a\u540d\u3002");
                requireValue(token(key) && !seen.has(name) && !["__proto__", "constructor", "prototype"].includes(name) &&
                    validNodeList(list, s => nodeString(s, 2048, true) && (allowMask || s !== mask)),
                    "\u8bf7\u6c42\u5934\u540d\u79f0\u91cd\u590d\u3001\u683c\u5f0f\u9519\u8bef\u6216\u503c\u5df2\u9690\u85cf\u3002");
                seen.add(name);
            }
        }
    }

    function validateTLS(tls, type, quic) {
        fields(tls, "enabled server_name utls reality alpn certificate_public_key_sha256 " + tlsExtras);
        requireValue((type === "http" || supportsWS(type) || type === "hysteria2") && tls.enabled === true &&
            (!("server_name" in tls) || nodeHost(tls.server_name)), "\u8bf7\u68c0\u67e5 TLS \u548c\u670d\u52a1\u5668\u540d\u79f0\u3002");
        nodeFlags(tls, "disable_sni");
        if ("handshake_timeout" in tls) durationMS(tls.handshake_timeout);
        for (const key of ["min_version", "max_version"]) {
            requireValue(!(key in tls) || ["1.0","1.1","1.2","1.3"].includes(tls[key]), "\u8bf7\u68c0\u67e5 TLS \u7248\u672c\u3002");
        }
        requireValue(!(tls.min_version > tls.max_version), "TLS \u6700\u4f4e\u7248\u672c\u4e0d\u80fd\u8d85\u8fc7\u6700\u9ad8\u7248\u672c\u3002");
        requireValue(!quic || (!tls.utls && !tls.reality && (!tls.max_version || tls.max_version === "1.3")),
            "QUIC \u9700\u8981 TLS 1.3\uff0c\u4e0d\u652f\u6301 uTLS \u6216 Reality\u3002");
        for (const key of ["alpn", "curve_preferences", "cipher_suites"]) {
            if (!(key in tls)) continue;
            const list = tls[key];
            requireValue(validNodeList(list, s => typeof s === "string" && /^[\x21-\x2b\x2d-\x7e]{1,255}$/.test(s)) &&
                new Set(list).size === list.length, "\u8bf7\u68c0\u67e5 " + key + "\uff0c\u6700\u591a 32 \u9879\uff0c\u4e0d\u80fd\u91cd\u590d\u6216\u5305\u542b\u7a7a\u683c\u548c\u9017\u53f7\u3002");
            if (key === "curve_preferences") {
                const curves = list.map(s => s.toUpperCase());
                requireValue(curves.every(s => ["P256","P384","P521","X25519","X25519MLKEM768"].includes(s)) &&
                    new Set(curves).size === curves.length, "\u8bf7\u68c0\u67e5 TLS \u66f2\u7ebf\u3002");
            }
            if (key === "cipher_suites") requireValue(list.every(s => s.length <= 128), "\u8bf7\u68c0\u67e5 TLS \u5bc6\u7801\u5957\u4ef6\u3002");
        }
        if ("certificate_public_key_sha256" in tls) {
            const pins = tls.certificate_public_key_sha256;
            requireValue((type === "vless" || type === "hysteria2") && !tls.reality &&
                Array.isArray(pins) && pins.length === 1 && typeof pins[0] === "string" &&
                /^[A-Za-z0-9+/]{43}=$/.test(pins[0]) && btoa(atob(pins[0])) === pins[0],
                "\u8bf7\u63d0\u4f9b\u5355\u4e2a Base64 \u683c\u5f0f\u7684\u8bc1\u4e66\u516c\u94a5 SHA-256\u3002");
        }
        if ("utls" in tls) {
            fields(tls.utls, "enabled fingerprint");
            requireValue(tls.utls.enabled === true && tls.utls.fingerprint && validOption("fp", tls.utls.fingerprint),
                "\u4e0d\u652f\u6301\u6b64 uTLS \u6307\u7eb9\u3002");
        }
        if ("reality" in tls) {
            const r = tls.reality;
            fields(r, "enabled public_key short_id");
            requireValue(type === "vless" && r.enabled === true && tls.utls && tls.server_name && !tls.disable_sni &&
                typeof r.public_key === "string" && /^[a-z0-9_-]{43}$/i.test(r.public_key) &&
                (!("short_id" in r) || (typeof r.short_id === "string" && /^(?:[a-f0-9]{2}){0,8}$/i.test(r.short_id))),
                "\u8bf7\u68c0\u67e5 Reality \u7684\u670d\u52a1\u5668\u540d\u79f0\u3001\u6307\u7eb9\u3001\u516c\u94a5\u548c Short ID\u3002");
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
            }), "\u8bf7\u68c0\u67e5\u8df3\u8dc3\u7aef\u53e3\uff0c\u6700\u591a 32 \u6bb5\uff0c\u4e0d\u80fd\u91cd\u53e0\u6216\u5305\u542b DNS \u548c\u5185\u90e8\u670d\u52a1\u7aef\u53e3\u3002");
        }
        if ("hop_interval" in o || "hop_interval_max" in o) {
            const low = "hop_interval" in o ? durationMS(o.hop_interval) : 30000;
            requireValue(o.server_ports && low >= 1000 && (!("hop_interval_max" in o) || durationMS(o.hop_interval_max) >= low),
                "\u8bf7\u8bbe\u7f6e\u8df3\u8dc3\u7aef\u53e3\u5e76\u68c0\u67e5\u8df3\u8dc3\u95f4\u9694\uff0c\u6700\u5c0f\u95f4\u9694\u4e3a 1 \u79d2\u3002");
        }
        if ("obfs" in o) {
            const obfs = o.obfs;
            fields(obfs, "type password" + (obfs.type === "gecko" ? " " + obfsExtras : ""));
            requireValue(["salamander", "gecko"].includes(obfs.type) && nodeString(obfs.password, 1024) &&
                (allowMask || obfs.password !== mask), "\u8bf7\u68c0\u67e5\u6df7\u6dc6\u65b9\u5f0f\u548c\u6df7\u6dc6\u5bc6\u7801\u3002");
            nodeNumbers(obfs, obfsExtras, 1, 65535);
            requireValue((obfs.min_packet_size || 512) <= (obfs.max_packet_size || 1200), "Gecko \u5305\u5927\u5c0f\u8303\u56f4\u6709\u8bef\u3002");
        }
        requireValue(!("bbr_profile" in o) || ["standard", "conservative", "aggressive"].includes(o.bbr_profile),
            "\u8bf7\u68c0\u67e5 BBR \u914d\u7f6e\u3002");
        nodeNumbers(o, "up_mbps down_mbps", 0, 10000);
        nodeNumbers(o, "initial_packet_size", 1200, 65535);
        nodeNumbers(o, "max_concurrent_streams", 0, 65535);
        nodeFlags(o, "brutal_debug disable_chrome_parrot disable_path_mtu_discovery");
        for (const key of ["idle_timeout", "keep_alive_period"]) if (key in o) durationMS(o[key]);
        for (const key of ["stream_receive_window", "connection_receive_window"]) {
            const v = o[key];
            const size = typeof v === "string" && /^([1-9]\d*) ?([KMG]?B)$/.exec(v);
            const bytes = size ? Number(size[1]) * (1024 ** ["B","KB","MB","GB"].indexOf(size[2])) : v;
            requireValue(!(key in o) || (Number.isInteger(bytes) && bytes > 0 && bytes <= 2147483647), "\u8bf7\u68c0\u67e5 QUIC \u63a5\u6536\u7a97\u53e3\u3002");
        }
    }

    function validateNode(o, allowMask = false) {
        const t = o.type, tls = o.tls, tr = o.transport;
        const strings = {
            socks:"username password version", http:"username password", shadowsocks:"method password",
            hysteria2:"password", trojan:"password", vless:"uuid flow packet_encoding", vmess:"uuid security"
        };
        requireValue(typeof t === "string" && Object.prototype.hasOwnProperty.call(strings, t), "\u8bf7\u63d0\u4f9b\u5355\u4e2a\u652f\u6301\u7684\u51fa\u7ad9\u8282\u70b9\u3002");
        const extras = t === "vless" ? " network multiplex tcp_fast_open" : t === "vmess" ? " alter_id" :
            t === "hysteria2" ? " network server_ports hop_interval up_mbps down_mbps obfs " + hyExtras : "";
        fields(o, "type tag server server_port tls transport bt10_cert_sha256 " + strings[t] + extras);
        if ("bt10_cert_sha256" in o) {
            requireValue(tls && tls.certificate_public_key_sha256 && validFingerprint(o.bt10_cert_sha256),
                "\u8bc1\u4e66\u6307\u7eb9\u5fc5\u987b\u4e0e\u8bc1\u4e66\u516c\u94a5\u6821\u9a8c\u503c\u4e00\u8d77\u5bfc\u5165\u3002");
        }
        for (const key of ("tag server " + strings[t]).split(" ")) {
            requireValue(!(key in o) || nodeString(o[key], 1024, true), "\u8282\u70b9\u5b57\u6bb5\u5e94\u4e3a\u957f\u5ea6\u4e0d\u8d85\u8fc7 1024 \u5b57\u8282\u7684\u6587\u672c\u3002");
        }
        requireValue(nodeHost(o.server) && Number.isInteger(o.server_port) && o.server_port >= 1 && o.server_port <= 65535,
            "\u8bf7\u68c0\u67e5\u670d\u52a1\u5668\u5730\u5740\u548c\u7aef\u53e3\u3002");
        requireValue((optionalAuth(t) || o.uuid || o.password) && (allowMask || (o.uuid !== mask && o.password !== mask)),
            "\u65e0\u6cd5\u5bfc\u5165\u7f3a\u5931\u6216\u5df2\u9690\u85cf\u7684\u51ed\u636e\u3002");
        requireValue(!o.version || o.version === "5", "\u4ec5\u652f\u6301 SOCKS5\u3002");
        if (t === "shadowsocks") requireValue(o.method, "\u7f3a\u5c11\u52a0\u5bc6\u65b9\u5f0f\u3002");
        if ("alter_id" in o) nodeNumbers(o, "alter_id", 0, 65535);
        if ("network" in o) {
            const net = Array.isArray(o.network) ? o.network : [o.network];
            requireValue(net.length && net.every(v => v === "tcp" || v === "udp") && new Set(net).size === net.length,
                "\u7f51\u7edc\u7c7b\u578b\u5e94\u4e3a TCP\u3001UDP \u6216\u4e24\u8005\u3002");
        }
        if ("packet_encoding" in o) requireValue(["", "xudp", "packetaddr"].includes(o.packet_encoding), "\u4e0d\u652f\u6301\u6b64 UDP \u7f16\u7801\u3002");
        nodeFlags(o, "tcp_fast_open");
        requireValue(!("tcp_fast_open" in o) || !tr || tr.type !== "quic", "QUIC \u4e0d\u652f\u6301 TCP \u5feb\u901f\u6253\u5f00\u3002");
        if ("multiplex" in o) {
            const mux = o.multiplex;
            fields(mux, "enabled protocol max_connections min_streams max_streams padding");
            requireValue(mux.enabled === true && ["h2mux", "smux", "yamux"].includes(mux.protocol) &&
                !(mux.max_streams && (mux.max_connections || mux.min_streams)), "\u8bf7\u68c0\u67e5\u591a\u8def\u590d\u7528\u534f\u8bae\u548c\u5e76\u53d1\u4e0a\u9650\u3002");
            nodeNumbers(mux, "max_connections min_streams max_streams", 0, 65535);
            nodeFlags(mux, "padding");
        }
        if (o.flow) requireValue(o.flow === "xtls-rprx-vision" && !tr && tls && tls.enabled && !o.multiplex,
            "Vision \u4ec5\u652f\u6301 TCP \u4e0e TLS \u6216 Reality\uff0c\u4e0d\u80fd\u542f\u7528\u591a\u8def\u590d\u7528\u3002");
        if ("transport" in o) {
            requireValue(t === "vless" || (supportsWS(t) && tr.type === "ws"), "\u6b64\u534f\u8bae\u4e0d\u652f\u6301\u8be5\u4f20\u8f93\u65b9\u5f0f\u3002");
            validateTransport(tr, allowMask);
        }
        const quic = t === "hysteria2" || (tr && tr.type === "quic");
        if (tlsOnly(t) || quic) requireValue(tls && tls.enabled, "\u6b64\u534f\u8bae\u5fc5\u987b\u542f\u7528 TLS\u3002");
        if ("tls" in o) validateTLS(tls, t, quic);
        if (t === "hysteria2") validateHysteria(o, allowMask);
        return o;
    }

    const dialog = el("dialog"), importError = el("import-error");
    let importer, scanId = 0;

    function importDialog(editor) {
        clearImport();
        importer = editor;
        el("import-title").textContent = editor === exit ? "\u5bfc\u5165\u51fa\u53e3\u8282\u70b9" : "\u5bfc\u5165\u4e2d\u8f6c\u8282\u70b9";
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
            scanStatus(decoded.relay ? "\u5df2\u8bc6\u522b\u53cc\u8df3\u94fe\u63a5\u3002\u5c06\u540c\u65f6\u586b\u5165\u51fa\u53e3\u548c\u4e2d\u8f6c\u3002" : "\u5df2\u8bc6\u522b\u8282\u70b9\u3002\u8bf7\u6838\u5bf9\u5185\u5bb9\u540e\u586b\u5165\u8868\u5355\u3002");
        } catch (e) {
            if (e instanceof NeedCertificate) {
                el("source").value = text.trim();
                el("import-cert-row").hidden = !!e.pem;
                scanStatus(e.pem ? "\u5df2\u8bc6\u522b\u5185\u5d4c\u516c\u5f00\u8bc1\u4e66\uff0c\u586b\u5165\u65f6\u4f1a\u6838\u5bf9\u6307\u7eb9\u3002" : e.message);
                return;
            }
            importFailure(e.constructor === Error ? e.message : "\u4e8c\u7ef4\u7801\u4e2d\u6ca1\u6709\u53ef\u7528\u7684\u8282\u70b9\u6216\u53cc\u8df3\u94fe\u63a5\u3002");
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
        scanStatus("\u6b63\u5728\u8bc6\u522b\u56fe\u7247\u2026");
        try {
            const text = await window.SBQR.file(file);
            if (scanId === id && dialog.open) scanned(text);
        } catch (e) {
            if (scanId === id && dialog.open) {
                importFailure(e.constructor === Error ? e.message : "\u56fe\u7247\u8bc6\u522b\u5931\u8d25\uff0c\u8bf7\u9009\u62e9\u6e05\u6670\u7684\u4e8c\u7ef4\u7801\u56fe\u7247\u3002");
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
                requireValue(e.pem || file.size <= 2048, "\u516c\u5f00\u8bc1\u4e66\u6700\u5927 2 KiB\u3002");
                const certificate = (e.pem || await file.text()).replace(/\r\n/g, "\n").trim() + "\n";
                if (stale()) return;
                requireValue(certificate.length <= 2048 && publicPEM(certificate), "\u8bf7\u53ea\u63d0\u4f9b\u4e00\u4e2a PEM \u516c\u5f00\u8bc1\u4e66\uff0c\u4e0d\u80fd\u5305\u542b\u79c1\u94a5\u3002");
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
            notice(node.relay ? "\u5df2\u586b\u5165\u51fa\u53e3\u548c\u4e2d\u8f6c\u8282\u70b9\u3002\u8bf7\u6838\u5bf9\u4e24\u8df3\u914d\u7f6e\u3002" : "\u5df2\u586b\u5165\u8282\u70b9\u3002\u8bf7\u6838\u5bf9\u670d\u52a1\u5668\u548c\u7aef\u53e3\uff0c\u518d\u68c0\u67e5\u6216\u4fdd\u5b58\u914d\u7f6e\u3002");
        } catch (e) {
            if (!stale()) importFailure(e.constructor === Error ? e.message : "\u65e0\u6cd5\u89e3\u6790\uff0c\u8bf7\u68c0\u67e5\u5206\u4eab\u94fe\u63a5\u6216\u51fa\u7ad9 JSON\u3002");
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
            "\u53cc\u8df3\u94fe\u63a5\u548c\u4e8c\u7ef4\u7801\u5305\u542b\u51fa\u53e3\u4e0e\u4e2d\u8f6c\u7684\u4e24\u5957\u51ed\u636e\u3002\u8bf7\u4ec5\u5728\u53ef\u4fe1\u8bbe\u5907\u4e0a\u5bfc\u5165\u3002" :
            "\u53ea\u5206\u4eab\u51fa\u53e3\u8282\u70b9\u3002\u63a5\u6536\u65b9\u4e0d\u4f1a\u83b7\u5f97\u4e2d\u8f6c\u5730\u5740\u548c\u51ed\u636e\u3002";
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
            el("share-title").textContent = editor === exit ? "\u5206\u4eab\u51fa\u53e3\u8282\u70b9" : "\u5206\u4eab\u4e2d\u8f6c\u8282\u70b9";
            el("share-name").textContent = name + " \u00b7 " + node.type.toUpperCase();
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
            "\u8282\u70b9\u4fe1\u606f\u5df2\u53d8\u5316\uff0c\u8bf7\u5173\u95ed\u540e\u91cd\u65b0\u8bfb\u53d6\u3002");
        // Compare with the masked form before using any of the returned secrets.
        const masked = JSON.parse(JSON.stringify(clear));
        if (masked.obfs) masked.obfs.password = mask;
        for (const name of Object.keys(headerValues(masked))) {
            if (name.toLowerCase() !== "host") masked.transport.headers[name] = mask;
        }
        requireValue(sameEndpoint(original, masked), "\u8282\u70b9\u4fe1\u606f\u5df2\u53d8\u5316\uff0c\u8bf7\u5173\u95ed\u540e\u91cd\u65b0\u8bfb\u53d6\u3002");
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
        requireValue(sameValue(node, parsed), "\u5206\u4eab\u94fe\u63a5\u65e0\u6cd5\u5b8c\u6574\u4fdd\u7559\u8fde\u63a5\u4fe1\u606f\uff0c\u8bf7\u68c0\u67e5\u8282\u70b9\u914d\u7f6e\u3002");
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
                "\u6b64\u8d26\u53f7\u4e0d\u9002\u5408 Base64 SOCKS \u683c\u5f0f\u3002");
            return text;
        }
        const uri = new URL(full);
        const q = uri.searchParams;
        // Never omit the only pin. Client-specific variants require the
        // full leaf fingerprint before dropping the custom SPKI field.
        if (q.has("bt10spki")) {
            requireValue(q.has("pcs") && q.has("pinSHA256"), "\u7f3a\u5c11\u8bc1\u4e66\u6307\u7eb9\uff0c\u8bf7\u4f7f\u7528\u5b8c\u6574\u94fe\u63a5\u3002");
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
        const choices = [["full", "\u901a\u7528\u94fe\u63a5 \u00b7 \u5b8c\u6574\u53c2\u6570"]];
        if (supportsStandard(node)) {
            if (node.type === "vless" && (node.bt10_cert_sha256 || node.tls && node.tls.reality)) {
                choices.push(["standard", "VLESS \u00b7 v2rayN / Mihomo"]);
                if (certificate && node.transport) choices.push(["nekobox", "NekoBox \u00b7 \u5185\u5d4c\u516c\u5f00\u8bc1\u4e66"]);
            }
            if (node.type === "hysteria2") {
                if (node.bt10_cert_sha256) choices.push(["standard", "Hysteria 2 \u00b7 v2rayN / Mihomo"]);
                choices.push(["hy2", "Hysteria 2 \u00b7 hy2:// \u77ed\u524d\u7f00"]);
            }
        }
        if (node.type === "socks" && (!node.username && !node.password ||
                node.username && !node.username.includes(":") && node.password))
            choices.push(["socks", "SOCKS \u00b7 v2rayN / v2rayNG"]);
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
                    message = "\u5305\u542b\u4e24\u5957\u51ed\u636e\u3002\u5176\u4ed6\u5ba2\u6237\u7aef\u53ef\u5207\u6362\u5230\u5355\u72ec\u7684\u51fa\u53e3\u6216\u4e2d\u8f6c\u3002";
                } else if (format === "hiddify") {
                    text = exitURI + " -> " + relayURI;
                    message = "\u8bf7\u7c98\u8d34\u6574\u884c\u5230 Hiddify\uff0c\u6838\u5bf9\u4e24\u8df3\u5747\u5df2\u8bc6\u522b\uff0c\u8fde\u63a5\u987a\u5e8f\u4e3a\u4e2d\u8f6c \u2192 \u51fa\u53e3\u3002";
                } else {
                    text = exitURI + "\n" + relayURI;
                    message = "\u53ef\u6279\u91cf\u7c98\u8d34\u4e3a\u4e24\u4e2a\u72ec\u7acb\u8282\u70b9\u3002\u8bf7\u5728\u5ba2\u6237\u7aef\u6307\u5b9a\u7b2c\u4e8c\u4e2a\u8282\u70b9\u4e3a\u4e2d\u8f6c\u3002";
                }
            } else {
                text = clientLink(node, format, draft.certificate);
                message = {
                    full: usesExtension(node) ? "\u5305\u542b\u6269\u5c55\u53c2\u6570\u3002\u5efa\u8bae\u5728\u6b64\u9875\u9762\u5bfc\u5165\uff0c\u5176\u4ed6\u5ba2\u6237\u7aef\u53ef\u80fd\u5ffd\u7565\u9ad8\u7ea7\u8bbe\u7f6e\u3002" :
                        node.bt10_cert_sha256 ? "\u5305\u542b\u8bc1\u4e66\u6307\u7eb9\u548c\u516c\u94a5\u6821\u9a8c\u503c\uff0c\u53ef\u5728\u6b64\u9875\u9762\u91cd\u65b0\u5bfc\u5165\u3002" :
                        "\u94fe\u63a5\u4e0e\u4e8c\u7ef4\u7801\u5305\u542b\u540c\u4e00\u4efd\u5b8c\u6574\u8fde\u63a5\u4fe1\u606f\u3002",
                    standard: "\u4f7f\u7528\u5ba2\u6237\u7aef\u539f\u751f\u53c2\u6570\u3002\u8981\u5728\u6b64\u9875\u9762\u91cd\u65b0\u5bfc\u5165\uff0c\u8bf7\u9009\u901a\u7528\u94fe\u63a5\u3002",
                    nekobox: "\u94fe\u63a5\u5305\u542b\u516c\u5f00\u8bc1\u4e66\u3002\u4ec5\u9002\u7528\u4e8e\u652f\u6301 cert \u53c2\u6570\u7684\u5ba2\u6237\u7aef\u3002",
                    hy2: "\u77ed\u524d\u7f00\u94fe\u63a5\uff0c\u9002\u5408\u8981\u6c42 hy2:// \u7684\u5ba2\u6237\u7aef\u3002",
                    socks: "\u8d26\u53f7\u548c\u5bc6\u7801\u6309 SOCKS \u5206\u4eab\u683c\u5f0f\u7f16\u7801\uff0c\u8bf7\u59a5\u5584\u4fdd\u7ba1\u3002"
                }[format];
                if (draft.relay) message = (hop === "relay" ? "\u4ec5\u542b\u4e2d\u8f6c\u3002" : "\u4ec5\u542b\u51fa\u53e3\u3002") + message;
            }
            requireValue(text && text.length <= 131072, "\u94fe\u63a5\u8fc7\u957f\uff0c\u8bf7\u5206\u5f00\u5206\u4eab\u8282\u70b9\u3002");
            el("share-detail").textContent = message;
            link.value = text;
            el("copy").hidden = false;
            try {
                window.SBQR.draw(code, text);
                code.hidden = el("download").hidden = false;
            } catch (_) {
                shareStatus("\u4e8c\u7ef4\u7801\u751f\u6210\u5931\u8d25\u6216\u5185\u5bb9\u8fc7\u957f\uff0c\u8bf7\u590d\u5236\u5b8c\u6574\u94fe\u63a5\u3002", true);
            }
        } catch (e) {
            el("share-detail").textContent = "";
            shareStatus(e.constructor === Error ? e.message : "\u65e0\u6cd5\u8f6c\u6362\u6b64\u94fe\u63a5\u683c\u5f0f\u3002", true);
        }
    }

    function updateShareHop() {
        if (!draft || !draft.outbound) return;
        const hop = val("share-hop");
        let choices;
        if (hop === "pair") {
            choices = [["full", "\u5b8c\u6574\u53cc\u8df3"], ["lines", "\u6279\u91cf\u5bfc\u5165 \u00b7 \u6bcf\u884c\u4e00\u4e2a\u8282\u70b9"]];
            if ([draft.outbound, draft.relay].some(usesExtension)) choices.pop();
            else if ([draft.outbound, draft.relay].every(n => !n.tls || (!n.tls.certificate_public_key_sha256 &&
                !(n.type === "http" && (n.tls.alpn || n.tls.utls)))))
                choices.push(["hiddify", "Hiddify \u00b7 \u53cc\u8df3\u6587\u672c"]);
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
                    "\u670d\u52a1\u7aef\u914d\u7f6e\u6216\u8bc1\u4e66\u4fe1\u606f\u5df2\u53d8\u5316\uff0c\u8bf7\u5173\u95ed\u540e\u91cd\u65b0\u8bfb\u53d6\u3002");
            } else {
                const source = pair && current.source;
                const relayDraft = pair && (current.stored ? current.stored.relay : source ? source.outbound : relay.node());
                if (pair) {
                    checkHops(current.node, relayDraft);
                    requireValue(current.stored || (!source && sameEndpoint(relayDraft, selectedNode() && selectedNode().relay)) ||
                        !hasMaskedSecret(current.node),
                        "\u4e2d\u8f6c\u5df2\u53d8\u5316\uff0c\u8bf7\u91cd\u65b0\u8f93\u5165\u51fa\u53e3\u51ed\u636e\u540e\u518d\u5206\u4eab\u53cc\u8df3\u3002");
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
                [["pair", "\u51fa\u53e3\u548c\u4e2d\u8f6c"], ["outbound", "\u4ec5\u51fa\u53e3"], ["relay", "\u4ec5\u4e2d\u8f6c"]] : [["outbound", "\u6b64\u8282\u70b9"]]);
            el("share-content").hidden = false;
            updateShareHop();
            shareTimer = setTimeout(closeShare, 60000);
        } catch (e) {
            if (draft !== current) return;
            el("include-relay").disabled = false;
            el("reveal").disabled = false;
            shareStatus(e.constructor === Error ? e.message : "\u65e0\u6cd5\u751f\u6210\u5206\u4eab\u94fe\u63a5\uff0c\u8bf7\u68c0\u67e5\u8282\u70b9\u4fe1\u606f\u3002", true);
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
            if (current === draft) shareStatus(label + "\u5df2\u590d\u5236\u3002");
        } catch (_) {
            if (current !== draft) return;
            input.hidden = false;
            input.focus();
            input.select();
            let copied = false;
            try { copied = document.execCommand("copy"); } catch (_) {}
            if (copied && input === srv("json")) input.hidden = true;
            shareStatus(copied ? label + "\u5df2\u590d\u5236\u3002" : label + "\u5df2\u9009\u4e2d\uff0c\u8bf7\u624b\u52a8\u590d\u5236\u3002", !copied);
        }
    }
    el("copy").onclick = () => copyField(link, "\u5206\u4eab\u94fe\u63a5");
    srv("copy-json").onclick = () => copyField(srv("json"), "\u51fa\u7ad9 JSON ");
    srv("copy-pin").onclick = () => copyField(srv("fingerprint"), "\u8bc1\u4e66\u6307\u7eb9");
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
