/* Keep these controls independent of the stock QoS form and its reboot path. */
function initBt10Latency() {
    if (based_modelid !== "BT10" || !isSwMode("RT") || re_mode === "1") return;

    function el(id) { return document.getElementById(id); }
    var cn = el("preferred_lang").value === "CN";
    function t(zh, en) { return cn ? zh : en; }
    var queue = el("bt10_sqm"), mlo = el("bt10_mlo_latency"), snapshot, busy = false;
    var fields = [queue, el("bt10_sqm_up"), el("bt10_sqm_down"), mlo];
    var pending = t("等待新样本，请稍后刷新。", "Waiting for a fresh sample. Refresh shortly.");
    var conflict = t("请先关闭正在运行的原厂 QoS、路由器加速器或设备加速器并应用设置。", "Disable any active ASUS QoS, Router Boost or Gear Accelerator and apply those settings first.");
    var invalidMode = t("当前模式无效，请重新选择并应用。", "Invalid saved mode. Choose a mode and apply it.");
    var states = {
        off: t("已关闭", "Off"),
        active: t("队列已挂载", "Queue installed"),
        invalid: t("请检查上下行速率", "Check the rates"),
        qos: conflict,
        wan: t("请检查主 WAN 和双 WAN 模式", "Check the primary WAN and Dual WAN mode"),
        conflict: t("已有队列或接口占用，未接管", "Existing traffic control or interface in use"),
        cpu: t("单核持续繁忙，已回退。降低速率后重新应用。", "Rolled back due to sustained CPU load. Reduce rates and reapply."),
        bypass: t("队列覆盖率过低，已回退。请检查硬件加速与 WAN 接口。", "Rolled back due to low coverage. Check acceleration and WAN selection."),
        cleanup: t("队列清理未完成", "Queue cleanup incomplete"),
        error: t("安装或监测失败，请检查系统日志", "Setup or monitoring failed. Check the system log.")
    };
    el("bt10Queue").style.display = el("bt10Backhaul").style.display = "";
    el("bt10QueueTitle").textContent = t("WAN 低延迟队列", "WAN queue management");
    queue.options[0].text = t("关闭", "Off");
    el("bt10Up").textContent = t("上传", "Upload");
    el("bt10Down").textContent = t("下载", "Download");
    el("bt10RateHelp").textContent = t("建议先填实测上行的 95%，下载填 0。每方向可填 64–10000000，0 表示不限速。软件整形可能降低吞吐。", "Start with 95% of measured upload and 0 for download. Use 64–10000000 per direction or 0 to skip it. Shaping can reduce throughput.");
    el("bt10SaveQueue").textContent = t("应用队列", "Apply SQM");
    el("bt10Refresh").textContent = t("刷新状态", "Refresh");
    el("bt10MloTitle").textContent = t("AiMesh 多链路回程", "AiMesh MLO backhaul");
    mlo.options[0].text = t("原厂", "Default");
    mlo.options[1].text = t("仅观察", "Observe");
    mlo.options[2].text = t("辅助", "Assist");
    el("bt10SaveMlo").textContent = t("应用回程", "Apply MLO");
    el("bt10MloHelp").textContent = t("观察模式只采样。辅助模式仅在 SmartHaul 运行且样本稳定时暂缓移除优质链路。", "Observe only collects samples. Assist can defer removal of a consistently better link when SmartHaul is running.");

    function controls(lock) {
        busy = lock;
        var disabled = busy || !snapshot;
        fields.forEach(function (field) { field.disabled = disabled; });
        el("bt10Refresh").disabled = busy;
        el("bt10Rates").style.display = queue.value === "0" ? "none" : "";
        var blocked = queue.value !== "0" && snapshot && snapshot.qos;
        el("bt10Conflict").textContent = blocked ? conflict : "";
        el("bt10SaveQueue").disabled = disabled || !queue.value || !!blocked;
        el("bt10SaveMlo").disabled = disabled || !mlo.value;
    }
    queue.onchange = mlo.onchange = function () { controls(busy); };

    function percent(v) { return v < 0 ? "—" : v + "%"; }
    function show(s) {
        var q = s.sqm, m = s.mlo;
        var label = !s.bt10_sqm ? states.off : pending;
        if (q && q.mode === s.bt10_sqm && q.up === s.bt10_sqm_up && q.down === s.bt10_sqm_down) {
            label = states[q.state] || pending;
            if (q.state === "active") {
                label += " · " + q.wan + t(" · 最忙核 ", " · Peak core ") + percent(q.cpu) +
                    t(" · 上 / 下行覆盖 ", " · Up / down coverage ") + percent(q.tx) + " / " + percent(q.rx);
                if ((q.up && q.tx < 0) || (q.down && q.rx < 0))
                    label += t("（流量不足）", " (insufficient traffic)");
            }
        }
        if (s.bt10_sqm && s.qos) label = conflict;
        if (s.bt10_sqm < 0 || s.bt10_sqm > 2) label = invalidMode;
        if (q && q.state === "cleanup") label = states.cleanup;
        el("bt10QueueStatus").textContent = label;
        label = s.bt10_mlo_latency ? pending : "";
        if (s.bt10_mlo_latency && m && m.mode === s.bt10_mlo_latency) {
            label = t("有效节点 ", "Sampled nodes ") + m.valid + "/" + m.nodes +
                t(" · 稳定 ", " · Stable ") + m.ready + t(" · 暂缓移除 ", " · Deferred ") + m.assisted;
            if (!m.oem) label += t(" · SmartHaul 未开启", " · SmartHaul off");
        }
        if (s.bt10_mlo_latency < 0 || s.bt10_mlo_latency > 2) label = invalidMode;
        el("bt10MloStatus").textContent = label;
    }

    function failed() {
        el("bt10Message").textContent = t("无法确认当前设置，请刷新后重试。", "Could not verify settings. Refresh and retry.");
        el("bt10QueueStatus").textContent = el("bt10MloStatus").textContent = "";
        snapshot = null;
        controls(false);
    }
    function read(changes) {
        controls(true);
        $.ajax({
            url: "/bt10_latency.cgi", dataType: "json", timeout: 5000, error: failed,
            success: function (data) {
                if (!data || (data.qos !== 0 && data.qos !== 1) || !fields.every(function (f) {
                    return Number.isInteger(data[f.id]) &&
                        (!changes || changes[f.id] === undefined || changes[f.id] === String(data[f.id]));
                })) return failed();
                // Keep edits in the other section, but reflect changes made in
                // another session for any field still showing its old value.
                fields.forEach(function (f) {
                    var section = f === mlo ? mlo : queue;
                    if (!snapshot || !changes || changes[section.id] !== undefined ||
                        f.value === String(snapshot[f.id]) || (f === section && !f.value))
                        f.value = data[f.id];
                });
                snapshot = data;
                show(data);
                el("bt10Message").textContent = changes ? t("设置已保存。", "Settings saved.") : "";
                controls(false);
            }
        });
    }
    function save(changes) {
        if (busy || !snapshot) return;
        controls(true);
        changes.action_mode = "apply";
        el("bt10Message").textContent = t("正在保存…", "Saving…");
        $.ajax({
            type: "POST", url: "/applyapp.cgi", dataType: "json", timeout: 10000,
            data: encodeURIComponent(JSON.stringify(changes)), error: failed,
            success: function (reply) {
                if (!reply || reply.error || (reply.modify !== "0" && reply.modify !== "1")) return failed();
                read(changes);
            }
        });
    }
    el("bt10SaveQueue").onclick = function () {
        if (busy || !snapshot || !queue.value || (queue.value !== "0" && snapshot.qos)) return;
        var changes = {bt10_sqm: queue.value, rc_service: "restart_bt10sqm"};
        if (queue.value !== "0") {
            var total = 0;
            for (var i = 1; i <= 2; i++) {
                var raw = fields[i].value.trim(), n = Number(raw);
                if (!/^[0-9]{1,8}$/.test(raw) || (n !== 0 && n < 64) || n > 10000000) {
                    el("bt10Message").textContent = t("请输入 0 或 64–10000000 的整数。", "Enter 0 or an integer from 64 to 10000000.");
                    fields[i].focus();
                    return;
                }
                changes[fields[i].id] = String(n);
                total += n;
            }
            if (!total) {
                el("bt10Message").textContent = t("至少设置一个方向的速率。", "Set a rate for at least one direction.");
                return;
            }
        }
        save(changes);
    };
    el("bt10SaveMlo").onclick = function () {
        if (mlo.value) save({bt10_mlo_latency: mlo.value});
    };
    el("bt10Refresh").onclick = function () { if (!busy) read(); };
    read();
}
