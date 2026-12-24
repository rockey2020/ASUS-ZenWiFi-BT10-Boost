(function () {
    "use strict";
    const el = id => document.getElementById("agh-" + id);
    const zh = ui_lang === "CN" || ui_lang === "TW";
    const label = (cn, en) => zh ? cn : en;
    const risk = label("请从主局域网访问管理端口 17300，HTTP 不加密。", "Use the main LAN to access port 17300. HTTP is unencrypted.");
    const edit = label("修改账号和密码", "Change login");
    const validName = /^[A-Za-z0-9._-]{1,32}$/;
    // null means an authenticated read is still needed. An empty string allows manual recovery.
    let savedName = null, pending = false;

    el("open").title = label("在新窗口打开 AdGuard Home", "Open AdGuard Home in a new window");
    el("risk").textContent = risk;
    el("name-label").textContent = label("账号", "Username");
    el("pass-label").textContent = label("新密码", "New password");
    el("repeat-label").textContent = label("确认密码", "Confirm password");
    el("save").textContent = label("保存", "Save");
    el("cancel").textContent = label("取消", "Cancel");

    function status(text, error) {
        el("status").textContent = text;
        el("status").classList.toggle("error", !!error);
    }
    function controls() {
        el("edit").disabled = pending || !el("editor").hidden;
        el("edit").setAttribute("aria-expanded", String(!el("editor").hidden));
        for (const id of ["name", "pass", "repeat", "save", "cancel"])
            el(id).disabled = pending || el("editor").hidden;
    }
    function clearPassword() {
        el("pass").value = el("repeat").value = "";
    }
    function editor(open) {
        clearPassword();
        el("name").value = savedName;
        el("editor").hidden = !open;
        if (savedName === "")
            status(label("无法读取 JFFS 中的账号。输入新的账号和密码并保存，可重设登录信息。",
                         "Could not read the JFFS account. Enter and save a new username and password to reset it."), true);
        else status("");
        controls();
        el(open ? "name" : "edit").focus();
    }

    async function account(body) {
        if (pending) return;
        pending = true;
        controls();
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 20000);
        const options = {
            headers: {"X-BT10-AdGuard": "1"}, mode: "same-origin", credentials: "same-origin",
            referrerPolicy: "same-origin", redirect: "error", cache: "no-store", signal: controller.signal
        };
        if (body) {
            options.method = "POST";
            options.headers["Content-Type"] = "application/json";
            options.body = JSON.stringify(body);
            status(label("正在保存…", "Saving…"));
        } else {
            el("edit").textContent = label("读取中…", "Loading…");
            status("");
        }
        try {
            const response = await fetch("/adguardhome.cgi", options);
            const data = await response.json();
            if (!body && response.ok && data.ok === false && data.error === "Cannot read credentials from JFFS") {
                savedName = "";
                el("edit").textContent = label("重设账号和密码", "Reset login");
                editor(false);
                return;
            }
            if (!response.ok || data.ok !== true || typeof data.username !== "string" ||
                !validName.test(data.username) || typeof data.default_password !== "boolean")
                throw new Error();
            savedName = data.username;
            el("risk").textContent = risk + (data.default_password ?
                label(" 当前密码为 admin，请立即修改。", " The password is admin. Change it immediately.") : "");
            el("edit").textContent = edit;
            if (body) {
                editor(false);
                status(label("已保存。请稍等几秒，再用新账号和密码登录 AdGuard Home。",
                    "Saved. Wait a few seconds, then sign in to AdGuard Home with your new credentials."));
            }
        } catch (_) {
            if (!body) el("edit").textContent = label("重新读取", "Retry");
            status(body ? label("未能确认保存结果，请刷新页面核对账号或重新登录路由器。",
                                "Could not confirm the change. Refresh to check the account or sign in to the router again.")
                        : label("无法读取账号，请重试或重新登录路由器。",
                                "Could not load the account. Retry or sign in to the router again."), true);
        } finally {
            clearTimeout(timer);
            pending = false;
            controls();
            if (body) el(el("editor").hidden ? "edit" : "pass").focus();
        }
    }

    el("edit").onclick = () => savedName === null ? account() : editor(true);
    el("cancel").onclick = () => editor(false);
    el("account").onsubmit = event => {
        event.preventDefault();
        if (pending || savedName === null || el("editor").hidden) return;
        const username = el("name").value, password = el("pass").value;
        if (!validName.test(username)) {
            status(label("账号限 1 至 32 个英文字母、数字、点、下划线或短横线。",
                         "Use 1–32 letters (A–Z), digits, dots, underscores or hyphens."), true);
            el("name").focus();
        } else if (!password.trim() || /[\x00-\x1f\x7f-\x9f]/.test(password) || new TextEncoder().encode(password).length > 72) {
            status(label("密码限 1 至 72 个 UTF-8 字节，不能全为空白或包含控制字符。",
                         "Use 1–72 UTF-8 bytes with a non-space character and no control characters."), true);
            el("pass").focus();
        } else if (password !== el("repeat").value) {
            status(label("两次输入的密码不一致。", "Passwords do not match."), true);
            el("repeat").focus();
        } else {
            clearPassword();
            account({username, password});
        }
    };
    window.addEventListener("pagehide", clearPassword);
    account();
})();
