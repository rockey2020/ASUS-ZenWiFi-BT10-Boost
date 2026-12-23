#!/usr/bin/env python3
"""Chromium + native config handler. Run ui.py /path/to/sing-box [staged-www]."""
import base64
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess as sp
import sys
import tempfile
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

HERE = Path(__file__).resolve().parent
WWW = HERE.parents[1] / "www"
ROOT = Path(sys.argv[2]).resolve(strict=True) if len(sys.argv) > 2 else WWW
EXE = Path(sys.argv[1]).resolve(strict=True)
SOURCE = "http://router.asus.com/Advanced_SingBox.asp"
SHELL = """
function unload_body() {}
const isSupport = name => name === 'adguard_dns', isSwMode = mode => mode === 'RT', odmpid = '', usb_index = -1;
const vpn_fusion_support = true, Guest_Network_naming = '', WebDav_support = false;
let based_modelid = 'BT10', re_mode = '0', factory;
function define(menu) { factory = menu; }
function show_menu() {
    const vpn = factory().list.find(item => item.index === 'menu_VPN');
    document.querySelector('#tabMenu').textContent = vpn.tab.find(t => t.url === 'Advanced_SingBox.asp').tabName;
}
"""
UUID = "e90dfacb-84ff-4369-8c96-a22cb4bda7ed"
MASK = "********"


def encoded(value):
    return base64.urlsafe_b64encode(value.encode()).decode().rstrip("=")


def json_flags(root):
    if os.environ.get("JSON_C_FLAGS"):
        return shlex.split(os.environ["JSON_C_FLAGS"])
    # Some host releases of json-c reject UTF-8 node names in strict mode.
    # Match the firmware parser without modifying the SDK's build tree.
    src = shutil.copytree(WWW.parent / "json-c", root / "json-c")
    sp.run(["sh", "configure", "--disable-shared", "--enable-static"],
           cwd=src, stdout=sp.DEVNULL, check=True)
    modules = "arraylist debug json_c_version json_object json_object_iterator json_tokener"
    modules += " json_util linkhash printbuf random_seed"
    return ["-I", src, *(src / (m + ".c") for m in modules.split())]


def test_dns_providers(page, profile, post, calls):
    """Only edit provider groups. No live node or network access is needed."""
    sb = lambda name: page.locator("#sb-" + name)
    cn = sb("doh-cn").locator(".sb-doh-row")
    abroad = sb("doh-global").locator(".sb-doh-row")

    def open_panel():
        for panel in ("smart", "doh-panel"):
            if not sb(panel).evaluate("d => d.open"):
                sb(panel).locator("summary").first.click()

    def reload():
        page.reload()
        expect(sb("empty")).to_be_visible()
        sb("route-tab").click()
        open_panel()
        expect(sb("route-actions")).to_be_hidden()

    def names(rows):
        return rows.locator("select").evaluate_all("items => items.map(s => s.value)")

    def save():
        submitted = post("route-save", "routing")["routing"]
        expect(sb("route-actions")).to_be_hidden()
        assert json.loads(profile.read_bytes())["routing"].get("doh", {}) == submitted["doh"]
        return submitted["doh"]

    open_panel()
    domestic = ["dns.alidns.com", "doh.pub"]
    international = ["dns.cloudflare.com", "dns.google", "doh.opendns.com"]
    assert names(cn) == domestic and names(abroad) == international
    expect(sb("route-actions")).to_be_hidden()
    before, count = profile.read_bytes(), len(calls)
    cn.last.locator("select").select_option(domestic[0])
    sb("route-save").click()
    expect(cn.locator("[role=alert]:visible").first).to_be_visible()
    sb("route-reset").click()
    assert names(cn) == domestic
    expect(sb("route-actions")).to_be_hidden()

    page.set_viewport_size({"width": 320, "height": 760})
    sb("doh-cn-add").click()
    expect(cn).to_have_count(3)
    expect(sb("doh-cn-add")).to_be_disabled()
    provider = dict(host="resolver.example.org", ip="2606:4700:4700::1111", path="/custom/dns-query")
    fields = {k: cn.last.locator(f'input[data-field="{k}"]') for k in provider}
    for key, value in provider.items():
        fields[key].fill(value)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    for key, invalid in (("host", "https://bad.test"), ("ip", "127.0.0.1"), ("path", "/a/../b")):
        fields[key].fill(invalid)
        sb("route-save").click()
        expect(cn.last.locator("[role=alert]:visible")).to_be_visible()
        fields[key].fill(provider[key])
    assert profile.read_bytes() == before and len(calls) == count
    cn.last.locator("[data-action=up]").click()
    assert names(cn) == [domestic[0], "custom", domestic[1]]
    abroad.first.locator("[data-action=delete]").click()
    abroad.first.locator("[data-action=delete]").click()
    expect(abroad).to_have_count(1)
    expect(abroad.first.locator("[data-action=delete]")).to_be_disabled()
    abroad.first.locator("select").select_option("dns.google")
    saved = save()
    assert saved["cn"][1] == provider
    assert [x["host"] for x in saved["global"]] == ["dns.google"]
    assert saved["global"][0]["ip"] == "8.8.8.8"
    reload()
    assert names(cn) == [domestic[0], "custom", domestic[1]] and names(abroad) == ["dns.google"]
    for key, value in provider.items():
        expect(cn.nth(1).locator(f'input[data-field="{key}"]')).to_have_value(value)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.set_viewport_size({"width": 1100, "height": 960})
    for mode in ("proxy", "direct", "auto"):
        sb("smart-dns").select_option(mode)
        assert save() == saved
    sb("doh-cn-reset").click()
    assert save() == {"global": saved["global"]}
    reload()
    assert names(cn) == domestic and names(abroad) == ["dns.google"]
    sb("doh-global-reset").click()
    assert save() == {}
    reload()
    assert names(cn) == domestic and names(abroad) == international
    print("PASS DoH groups, invalid fields, priority, 320px, reload, mode changes and independent defaults")

    # An API client may explicitly pin the stock servers in this order.
    # Keep that routing choice distinct from the load-balanced default.
    explicit = {"global": [dict(host=h, ip=ip) for h,ip in zip(international,
                                      ["1.1.1.1", "8.8.8.8", "208.67.222.222"])]}
    catalog = json.loads(profile.read_bytes())
    catalog["routing"]["doh"] = explicit
    profile.write_text(json.dumps(catalog))
    reload()
    expect(sb("doh-state")).to_have_text("国际已自定义")
    expect(sb("doh-global-reset")).to_be_enabled()
    sb("smart-dns").select_option("proxy")
    assert save() == explicit
    reload()
    sb("smart-dns").select_option("auto")
    sb("doh-global-reset").click()
    assert save() == {}
    assert "doh" not in json.loads(profile.read_bytes())["routing"]
    reload()
    expect(sb("doh-state")).to_have_text("默认")
    print("PASS explicit stock DoH order survives edits and can be reset for downgrade")


def test(browser, root, editor_test=None, cli_source=None):
    (root / "var/run").mkdir(parents=True)
    (root / "jffs").mkdir()
    cli = root / "cli"
    sp.run(["cc", "-std=gnu99", f'-DSB_ROOT="{root}"', f'-DSB_BINARY="{EXE}"',
            f'-DSB_GEO_DIR="{HERE.parent / "geo/rules"}"',
            f'-DSB_FEEDS_DIR="{HERE.parent / "feeds"}"',
            "-include", HERE / "mock_entry.h", "-I", HERE.parent,
            cli_source or HERE / "config.c", HERE.parent / "config.c",
            "-o", cli, *json_flags(root), "-lssl", "-lcrypto"], check=True)
    profile = root / "jffs/bt10-singbox/profile.json"

    def stored_node(node_id=None):
        catalog = json.loads(profile.read_bytes())
        return next(item for item in catalog["nodes"] if item["id"] == (node_id or catalog["active"]))

    # The BT10 www Makefile replaces the stock module with the default menu tree.
    menu_dir = "menuTrees" if ROOT == WWW else "modules"
    menu = (ROOT / "require" / menu_dir / "menuTree.js").read_text()
    page = browser.new_page(viewport={"width": 1100, "height": 960})
    page.set_default_timeout(4500)
    calls, errors, reads, status, probes = [], [], [], {}, []
    geo_replies, feed_replies, core_replies = [], [], []
    page.on("pageerror", lambda e: errors.append(str(e)))

    def serve(route):
        req = route.request
        url = urlsplit(req.url)
        assert url.hostname == "router.asus.com"
        path = url.path.lstrip("/")
        if path == "singbox.cgi":
            assert req.headers["x-bt10-singbox"] == "1"
            if req.method == "POST":
                assert req.headers["content-type"] == "application/json"
                calls.append(req.post_data_json)
                body = calls[-1]
                if body["action"].startswith("core_"):
                    expected, reply = core_replies.pop(0)
                    assert body == expected, body
                    # Background polls can run while the user is deciding.
                    # Publish the new worker phase only once the POST arrives.
                    if reply["ok"]:
                        status["core"].update(reply["core"])
                    route.fulfill(json=reply)
                    return
                if body["action"].startswith("srv_"):
                    assert "revision" not in body and type(body["srv_revision"]) is int
                    if body["action"].endswith("_many"):
                        assert "id" not in body and all(type(v) is int for v in body["ids"])
                    else:
                        assert ("id" in body) == (body["action"] not in ("srv_stop", "srv_notify"))
                    assert "outbound" not in body and "relay" not in body
                elif body["action"] != "result":
                    assert type(body["revision"]) is int
                    if body["action"] in ("check", "test", "save", "share", "select", "delete"):
                        assert type(body["id"]) is int
                    else:
                        assert "id" not in body
                # Never issue an outbound network request from a browser UI test.
                if body["action"] in ("geo_update", "feeds_update"):
                    assert body == dict(action=body["action"], revision=reads[-1]["revision"])
                    replies = geo_replies if body["action"] == "geo_update" else feed_replies
                    route.fulfill(json=replies.pop(0))
                    return
                if calls[-1]["action"] in ("test", "result"):
                    reply = probes.pop(0)
                    if callable(reply):
                        reply(route)
                    else:
                        route.fulfill(json=reply)
                    return
            event, output = sp.check_output([cli, req.post_data or "get"], text=True).split("\n", 1)
            response = json.loads(output)
            if req.method == "GET":
                reads.append(response)
                response.update(status)
                assert event == "0"
                for entry in response["servers"]["items"]:
                    assert not (entry.keys() - {"id", "name", "type", "enabled", "scope", "host", "port", "path", "sni"})
                for item in [response, *response["nodes"]]:
                    for hop in ("outbound", "relay"):
                        for key in ("password", "uuid"):
                            assert (item.get(hop) or {}).get(key, MASK) == MASK
                        node = item.get(hop) or {}
                        assert node.get("obfs", {}).get("password", MASK) == MASK
                        for name, value in node.get("transport", {}).get("headers", {}).items():
                            assert name.lower() == "host" or value == MASK
            route.fulfill(json=response)
        elif path == "Advanced_SingBox.asp":
            html = re.sub(r"<%.*?%>", "", (ROOT / path).read_text())
            route.fulfill(body=html, content_type="text/html; charset=utf-8")
        elif path == "js/sbqr/sbqr.js":
            path = ROOT / path if ROOT != WWW else HERE.parent / "qr/sbqr.js"
            route.fulfill(path=path, content_type="text/javascript")
        elif path == "state.js":
            route.fulfill(body=SHELL + menu, content_type="text/javascript")
        elif path.endswith(".js") and path != "js/singbox.js":
            route.fulfill(body="", content_type="text/javascript")
        elif (ROOT / path).is_file():
            route.fulfill(path=ROOT / path)
        elif (WWW / path).is_file():
            route.fulfill(path=WWW / path)
        else:
            route.abort()

    page.route("**/*", serve)
    page.goto(SOURCE)
    sb = lambda name: page.locator("#sb-" + name)
    click = lambda name: sb(name).click()
    expect(sb("state")).to_have_text("已停用")
    assert not errors, errors
    expect(page.locator("#tabMenu")).to_have_text("Sing Box")
    assert sb("access-form").locator('input[name="mode"]').evaluate_all(
        "items => items.map(s => s.value)") == ["both", "mixed", "transparent"]
    assert reads[-1]["mode"] == "both" and not reads[-1]["enabled"]
    expect(sb("mode-value")).to_have_text("同时启用")
    stock_vpn, stock_parental, bt10_parental = page.evaluate("""() => {
        const urls = (list, id) => list.find(item => item.index === id).tab.map(t => t.url);
        based_modelid = "other";
        const stock = factory().list;
        based_modelid = "BT10";
        return [urls(stock, "menu_VPN"), urls(stock, "menu_ParentalControl"),
                urls(factory().list, "menu_ParentalControl")];
    }""")
    assert "Advanced_SingBox.asp" not in stock_vpn
    assert "adGuard_DNS.asp" in stock_parental
    assert bt10_parental == [url for url in stock_parental if url != "adGuard_DNS.asp"]
    assert {"AiProtection_WebProtector.asp", "ParentalControl.asp"}.issubset(bt10_parental)
    expect(sb("toggle")).to_be_disabled()
    expect(sb("empty")).to_be_visible()
    expect(sb("dns-value")).to_contain_text("直连")
    expect(sb("route-value")).to_contain_text("全局")
    for panel in ("form", "route-form", "srv", "port"):
        expect(sb(panel)).to_be_hidden()
    print("PASS BT10 VPN and parental control tabs and initial state")

    def row(node_id):
        return sb("nodes").locator(f'[data-id="{node_id}"]')

    def action(node_id, verb):
        return row(node_id).locator(f'[data-action="{verb}"]')

    def edit(node_id):
        action(node_id, "edit").click()
        expect(sb("form")).to_be_visible()
        expect(sb("nodes")).to_be_hidden()
        expect(sb("tag")).to_have_value(stored_node(node_id)["outbound"].get("tag", ""))

    def back(discard=False):
        click("back")
        if discard:
            click("decision-accept")
        expect(sb("form")).to_be_hidden()
        expect(sb("new")).to_be_visible()

    # Visiting other views or cancelling import must not create a node.
    click("to-access")
    expect(sb("access-save")).to_be_disabled()
    click("route-tab")
    expect(sb("route-form")).to_be_visible()
    click("client-tab")
    click("import-new")
    expect(sb("dialog")).to_be_visible()
    click("cancel")
    expect(sb("empty")).to_be_visible()
    expect(sb("form")).to_be_hidden()
    click("new")
    expect(sb("enable")).to_be_visible()
    sb("tag").fill("放弃前先确认")
    click("back")
    click("decision-cancel")
    expect(sb("tag")).to_be_visible()
    expect(sb("tag")).to_have_value("放弃前先确认")
    back(discard=True)
    assert not profile.exists() and not calls
    click("new")
    expect(sb("tag")).to_have_value("")
    print("PASS isolated default view, access without a node, import cancel, discard confirmation")

    def load(source, valid=True, relay=False, certificate=None):
        click("relay-import" if relay else "import")
        sb("source").fill(source)
        if certificate:
            expect(sb("import-cert")).to_be_visible()
            sb("import-cert").set_input_files(dict(name="public.pem", mimeType="text/plain", buffer=certificate.encode()))
        page.locator("#sb-import-form [type=submit]").click()
        if not valid:
            expect(sb("import-error")).to_be_visible()
            click("cancel")
        expect(sb("dialog")).not_to_be_visible()
        expect(sb("source")).to_have_value("")

    def post(button, action=None, error=False, revision=None, confirm=False):
        if revision is None:
            revision = reads[-1]["revision"]
        with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/singbox.cgi")) as result:
            (sb(button) if isinstance(button, str) else button).click()
            if confirm:
                click("decision-accept")
        answer = result.value.json()
        assert answer["ok"] != error, (answer,calls[-1])
        expect(sb("access-save") if error and button == "access-save" else sb("save")).to_be_enabled()
        if button == "save" and not error:
            expect(sb("new")).to_be_visible()
            expect(sb("form")).to_be_hidden()
        assert calls[-1]["action"] == (action or button)
        assert calls[-1]["revision"] == revision
        return calls[-1]

    def share(relay=False, check_qr=True):
        count = len(calls)
        click("relay-share" if relay else "share")
        expect(sb("share-dialog")).to_be_visible()
        expect(sb("link")).to_have_value("")
        assert len(calls) == count
        click("reveal")
        expect(sb("link")).to_be_visible()
        text = sb("link").input_value()
        assert text and MASK not in text
        if check_qr:
            expect(sb("code")).to_be_visible()
            assert sb("code").evaluate("""async c => {
                const blob = await new Promise(resolve => c.toBlob(resolve));
                return SBQR.file(new File([blob], "node.png", {type:"image/png"}));
            }""") == text
        click("dismiss")
        expect(sb("link")).to_have_value("")
        assert sb("code").evaluate("c => c.width") == 1
        return text

    def poll():
        with page.expect_response("**/singbox.cgi"):
            page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        page.wait_for_function("document.querySelector('#sb-edit').disabled === false")

    if editor_test:
        editor_test(page, profile, post, load, share, edit, calls)
        assert not errors, errors
        page.close()
        return

    # The test executable is supplied locally. Simulate the firmware worker
    # without touching a release endpoint or leaking a node draft in a POST.
    def core_post(verb, reply, source=None):
        expected = dict(action="core_" + verb)
        if verb == "upgrade":
            expected["version"] = status["core"]["latest"]
        core_replies.append((expected, reply))
        before = len(calls)
        with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/singbox.cgi")):
            click(source or "core-" + verb)
            if verb == "upgrade":
                expect(sb("core-question")).to_contain_text(expected["version"])
                if source:
                    # Simulate duplicate activation before the request returns.
                    sb("core-confirm").evaluate("b => { b.click(); b.click(); }")
                else:
                    click("core-confirm")
        expect(sb("edit")).to_be_enabled()
        assert calls[before:] == [expected]

    page.set_viewport_size({"width":320, "height":640})
    sb("tag").fill("测试主程序更新")
    sb("secret").fill("private-draft")
    status["core"] = core = dict(version="",latest="",state="missing",error="",cached=False,progress=0)
    poll()
    expect(sb("version")).to_have_text("未安装")
    expect(sb("core")).to_be_hidden()
    sb("core-open").scroll_into_view_if_needed()
    def tab_position():
        return sb("client-tab").evaluate("b => b.offsetTop")
    tab_top = tab_position()
    click("core-open")
    expect(sb("core")).to_be_visible()
    assert sb("core").evaluate("d => d.matches(':modal')") and tab_position() == tab_top
    expect(sb("core-note")).to_contain_text("首次联网")
    core_post("install",dict(ok=True,core=dict(core,state="downloading",progress=43)))
    expect(sb("core-progress")).to_have_js_property("value",43)
    expect(sb("core-install")).to_be_hidden()
    core.update(state="failed",error="verify")
    poll()
    expect(sb("core-error")).to_contain_text("校验失败")
    core.update(version="1.14.10",latest="1.14.11",cached=False,error="cache")
    poll()
    expect(sb("core-install")).to_have_text("重试缓存")
    expect(sb("core-check")).to_be_visible()
    expect(sb("core-upgrade")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    core.update(state="ready",cached=True,error="",latest="")
    core_post("install",dict(ok=True,core=core))
    expect(sb("core-check")).to_be_enabled()
    core_post("check",dict(ok=False,error="Core update busy"))
    poll()
    expect(sb("core-error")).to_contain_text("稍后重试")
    core_post("check",dict(ok=True,core=dict(core,state="checking")))
    expect(sb("core-check")).to_be_disabled()
    core.update(state="ready",latest="1.14.9")
    poll()
    expect(sb("core-upgrade")).to_be_hidden()
    expect(sb("core-prompt")).to_be_hidden()
    click("core-close")
    before = len(calls)
    assert tab_position() == tab_top
    core.update(latest="1.14.11")
    poll()
    expect(sb("core-prompt")).to_be_visible()
    expect(sb("core-prompt")).to_have_text("升级")
    expect(sb("latest")).to_have_text("新版本 v1.14.11")
    expect(sb("latest")).to_be_visible()
    expect(sb("core-prompt")).to_have_attribute("title", re.compile("1.14.11"))
    assert tab_position() == tab_top and len(calls) == before
    expect(sb("core")).to_be_hidden()
    # Embedded previews can suppress JS dialogs. Both entry points must
    # show an in-page prompt before sending a version-bound request.
    click("core-prompt")
    expect(sb("core-cancel")).to_be_focused()
    expect(sb("core-title")).to_have_text("确认升级主程序？")
    expect(sb("core-from")).to_have_text("v1.14.10")
    expect(sb("core-to")).to_have_text("v1.14.11")
    assert sb("core").evaluate("d => d.matches(':modal') && d.scrollWidth <= d.clientWidth")
    click("core-cancel")
    expect(sb("core")).to_be_hidden()
    click("core-prompt")
    page.keyboard.press("Escape")
    expect(sb("core")).to_be_hidden()
    click("core-prompt")
    core.update(latest="1.14.12")
    poll()
    expect(sb("core-confirm")).to_be_hidden()
    expect(sb("core-error")).to_contain_text("版本信息已变化")
    expect(sb("latest")).to_have_text("新版本 v1.14.12")
    click("core-close")
    core.update(latest="1.14.11")
    poll()
    assert len(calls) == before
    click("core-open")
    expect(sb("core-status")).to_contain_text("1.14.11")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    count = len(calls)
    click("core-upgrade")
    expect(sb("core-question")).to_contain_text("1.14.11")
    click("core-cancel")
    expect(sb("core-upgrade")).to_be_focused()
    assert len(calls) == count
    core_post("upgrade",dict(ok=False,error="Core update busy"))
    expect(sb("core-error")).to_contain_text("稍后重试")
    expect(sb("core-upgrade")).to_be_enabled()
    click("core-close")
    core_post("upgrade",dict(ok=True,core=dict(core,state="applying")),"core-prompt")
    expect(sb("core")).to_be_visible()
    expect(sb("core-status")).to_contain_text("应用")
    core.update(state="failed",error="rollback")
    poll()
    expect(sb("core-error")).to_contain_text("恢复原版本")
    core.update(state="ready",version="1.14.11",error="")
    poll()
    expect(sb("version")).to_have_text("v1.14.11")
    expect(sb("core-status")).to_contain_text("已是最新")
    expect(sb("core-prompt")).to_be_hidden()
    expect(sb("core-upgrade")).to_be_hidden()
    click("core-close")
    expect(sb("core-open")).to_be_focused()
    click("core-open")
    page.keyboard.press("Escape")
    assert tab_position() == tab_top
    poll()
    expect(sb("core")).to_be_hidden()
    expect(sb("tag")).to_have_value("测试主程序更新")
    expect(sb("secret")).to_have_value("private-draft")
    assert not profile.exists() and not core_replies and not errors, errors
    status.pop("core")
    poll()
    page.set_viewport_size({"width":1100,"height":960})
    print("PASS independent core install, version confirmation, no downgrade, progress, rollback, cache retry, 320px and draft isolation")

    def server_action(server_id, action):
        return sb("srv-list").locator(f'[data-id="{server_id}"] [data-action="{action}"]')

    def server_post(button, action, error=False, confirm=False):
        with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/singbox.cgi")) as request:
            (sb(button) if isinstance(button, str) else button).click()
            if confirm:
                click("decision-accept")
        result = request.value.json()
        assert result["ok"] != error, result.get("error")
        assert calls[-1]["action"] == "srv_" + action
        if action != "share":
            expect(sb("srv-save") if error else sb("srv-new")).to_be_enabled()
            if not error:
                assert reads[-1]["servers"]["revision"] == result["srv_revision"]
        return result

    def variant(fmt):
        if sb("share-format").input_value() != fmt:
            sb("share-format").select_option(fmt)
        value = sb("link").input_value()
        assert value and sb("code").evaluate("""async c => {
            const blob = await new Promise(resolve => c.toBlob(resolve));
            return SBQR.file(new File([blob], "node.png", {type:"image/png"}));
        }""") == value
        # The HTTP management page uses execCommand and a selected textarea.
        page.evaluate("""() => {
            window.copied = null;
            document.addEventListener("copy", () => {
                const input = document.activeElement;
                window.copied = input.value.slice(input.selectionStart, input.selectionEnd);
            }, {once:true});
        }""")
        click("copy")
        assert page.evaluate("window.copied") == value
        return value

    formats = {}

    def server_share(server_id, kind):
        count = len(calls)
        server_action(server_id, "share").click()
        expect(sb("srv-permission")).to_contain_text("路由器管理地址")
        expect(sb("link")).to_have_value("")
        expect(sb("srv-json")).to_have_value("")
        assert len(calls) == count
        answer = server_post("reveal", "share")
        expect(sb("code")).to_be_visible()
        text = sb("link").input_value()
        assert sb("code").evaluate("""async c => {
            const blob = await new Promise(resolve => c.toBlob(resolve));
            return SBQR.file(new File([blob], "node.png", {type:"image/png"}));
        }""") == text
        node = answer["node"]
        assert json.loads(sb("srv-json").input_value()) == node
        assert not (node["tls"].keys() & {"private_key", "key", "insecure", "certificate"})
        params = parse_qs(urlsplit(text).query)
        if kind == "reality":
            assert params["security"] == ["reality"] and params["flow"] == ["xtls-rprx-vision"]
            assert params["pbk"] == [node["tls"]["reality"]["public_key"]]
            assert "private_key" not in node["tls"]["reality"]
            expect(sb("srv-copy-pin")).not_to_be_visible()
        else:
            assert params["bt10spki"] == node["tls"]["certificate_public_key_sha256"]
            assert params["pinSHA256"] == [answer["fingerprint"]]
            expect(sb("srv-fingerprint")).to_have_value(answer["fingerprint"])
            click("srv-copy-pin")
            expect(sb("share-status")).to_contain_text("证书指纹已复制")
        standard = variant("standard")
        q = parse_qs(urlsplit(standard).query)
        assert "bt10spki" not in q and "headerType" not in q
        if kind == "reality":
            assert q["pbk"] == params["pbk"] and q["sid"] == params["sid"]
            expect(sb("download-cert")).not_to_be_visible()
        else:
            assert q["pcs"] == [answer["fingerprint"].replace(":", "").lower()]
            with page.expect_download() as cert:
                click("download-cert")
            pem = cert.value.path().read_text()
            assert pem == answer["public_certificate"] and "PRIVATE KEY" not in pem
            assert re.fullmatch(r"sing-box-[0-9A-F]{16}\.crt", cert.value.suggested_filename)
            if kind == "hysteria2":
                with page.expect_download() as client:
                    click("download-hy2")
                assert client.value.suggested_filename == "sing-box-hysteria2.json"
                assert json.loads(client.value.path().read_bytes())["tls"]["ca"] == cert.value.suggested_filename
            alt = variant("nekobox" if kind == "ws" else "hy2")
            alt_params = parse_qs(urlsplit(alt).query)
            if kind == "ws":
                assert alt_params["cert"] == [pem] and "pinSHA256" not in q
            else:
                assert alt.startswith("hy2://") and alt_params["pinSHA256"] == params["pinSHA256"]
                assert alt_params["pcs"] == q["pcs"] and alt_params["insecure"] == ["0"]
            formats[kind] = (standard, alt, pem)
        assert variant("full") == text
        click("srv-copy-json")
        expect(sb("share-status")).to_contain_text("出站 JSON 已复制")
        with page.expect_download() as download:
            click("srv-download-json")
        assert json.loads(download.value.path().read_bytes()) == node
        click("dismiss")
        for name in ["link", "srv-fingerprint", "srv-json"]:
            expect(sb(name)).to_have_value("")
        assert sb("code").evaluate("c => c.width") == 1
        return text, node

    expect(sb("srv")).not_to_be_visible()
    sb("tag").fill("客户端草稿")
    sb("secret").fill("draft-password")
    click("srv-tab")
    expect(sb("srv-active")).to_have_text("公网入口已关闭")
    expect(sb("srv-empty")).to_be_visible()
    click("srv-new")
    expect(sb("srv-list")).to_be_hidden()
    expect(sb("form")).to_be_hidden()
    expect(sb("srv-enable")).not_to_be_checked()
    expect(sb("srv-scope")).to_have_value("lan")
    expect(sb("srv-host")).to_be_hidden()
    expect(sb("srv-host")).to_be_disabled()
    expect(sb("srv-lan")).to_have_text("192.168.50.1")
    expect(sb("lan")).to_have_text("192.168.50.1")
    assert not page.locator("input#sb-lan, input#sb-srv-lan").count()
    sb("srv-scope").select_option("wan")
    sb("srv-host").fill("home.example.net")
    sb("srv-scope").select_option("lan")
    status["lan_ip"] = "192.168.12.1"
    poll()
    expect(sb("srv-lan")).to_have_text("192.168.12.1")
    expect(sb("srv-host")).to_be_hidden()
    sb("srv-scope").select_option("wan")
    expect(sb("srv-host")).to_have_value("home.example.net")
    status.pop("lan_ip")
    poll()
    expect(sb("srv-host")).to_have_value("home.example.net")
    sb("srv-scope").select_option("lan")
    expect(sb("srv-lan")).to_have_text("192.168.50.1")
    print("PASS automatic LAN detection during edits, independent WAN address preserved")
    sb("srv-name").fill("主局域网")
    click("client-tab")
    expect(sb("tag")).to_be_visible()
    expect(sb("tag")).to_have_value("客户端草稿")
    click("srv-tab")
    expect(sb("srv-name")).to_be_visible()
    expect(sb("srv-name")).to_have_value("主局域网")
    sb("srv-port").fill("8443")
    server_post("srv-save", "save", error=True)
    expect(sb("srv-error")).to_be_visible()
    sb("srv-port").fill("9443")
    ws_id = server_post("srv-save", "save")["id"]
    assert "confirm_wan" not in calls[-1] and not calls[-1]["server"]["enabled"]
    assert "draft-password" not in json.dumps(calls[-1])
    assert "host" not in calls[-1]["server"]
    server_post(server_action(ws_id, "toggle"), "toggle")
    assert calls[-1]["enabled"] and "confirm_wan" not in calls[-1]
    server_action(ws_id, "edit").click()
    sb("srv-path").fill("/home")
    server_post("srv-save", "save")
    assert reads[-1]["servers"]["items"][0]["path"] == "/home"
    click("client-tab")
    expect(sb("secret")).to_have_value("draft-password")
    click("reset")
    back()
    click("srv-tab")
    print("PASS default-off LAN server, management port rejection, edit, toggle and separate client/server drafts")

    def cancel_wan(button):
        count = len(calls)
        button.click()
        expect(sb("decision-cancel")).to_be_focused()
        expect(sb("decision-text")).to_contain_text("主 WAN")
        expect(sb("decision-text")).to_contain_text("路由器管理地址")
        click("decision-cancel")
        assert len(calls) == count

    click("srv-new")
    sb("srv-type").select_option("reality")
    sb("srv-scope").select_option("wan")
    expect(sb("srv-host")).to_have_value("")
    sb("srv-name").fill("旅行设备")
    sb("srv-host").fill("home.example.net")
    sb("srv-sni").fill("www.example.org")
    sb("srv-enable").check()
    cancel_wan(sb("srv-save"))
    real_id = server_post("srv-save", "save", confirm=True)["id"]
    assert calls[-1]["confirm_wan"] is True and "path" not in calls[-1]["server"]
    expect(sb("srv-active")).to_contain_text("待连接")
    click("srv-new")
    sb("srv-name").fill("随身手机")
    sb("srv-type").select_option("hysteria2")
    expect(sb("srv-network")).to_have_text("UDP")
    sb("srv-scope").select_option("wan")
    sb("srv-host").fill("home.example.net")
    hy_id = server_post("srv-save", "save")["id"]
    assert "confirm_wan" not in calls[-1] and "sni" not in calls[-1]["server"]
    cancel_wan(server_action(hy_id, "toggle"))
    server_post(server_action(hy_id, "toggle"), "toggle", confirm=True)
    assert calls[-1]["confirm_wan"] is True
    page.set_viewport_size({"width": 320, "height": 640})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    # The native CLI only stores settings. Model PID 1 applying them with WAN down and back up.
    live = status["servers"] = dict(reads[-1]["servers"], running=True, applied=True, wan_ready=False)
    poll()
    expect(sb("srv-state")).to_have_text("部分运行")
    expect(sb("srv-list").locator(f'[data-id="{ws_id}"]')).to_contain_text("运行中")
    expect(sb("srv-list").locator(f'[data-id="{real_id}"]')).to_contain_text("等待 WAN")
    live.update(wan_ready=True)
    poll()
    expect(sb("srv-state")).to_have_text("运行中")
    expect(sb("srv-active")).to_have_text("公网入口已开放")
    del status["servers"]
    server_post("srv-stop", "stop", confirm=True)
    assert not any(i["enabled"] for i in reads[-1]["servers"]["items"])
    print("PASS WAN creation and toggle confirmations, Reality TCP, Hysteria 2 UDP, stop all and 320px layout")

    sb("srv-batch-all").check()
    count = len(calls)
    click("srv-batch-enable")
    for detail in ("公网", "TCP", "UDP"):
        expect(sb("decision-text")).to_contain_text(detail)
    click("decision-cancel")
    assert count == len(calls)
    server_post("srv-batch-enable", "toggle_many", confirm=True)
    assert calls[-1]["confirm_wan"] and set(calls[-1]["ids"]) == {ws_id, real_id, hy_id}
    assert all(item["enabled"] for item in reads[-1]["servers"]["items"])
    expect(sb("srv-batch-disable")).to_be_disabled()
    sb("srv-batch-all").check()
    server_post("srv-batch-disable", "toggle_many", confirm=True)
    assert "confirm_wan" not in calls[-1] and not any(i["enabled"] for i in reads[-1]["servers"]["items"])
    print("PASS server batch WAN consent, cancel and enable/disable")


    for server_id, kind in [(ws_id, "ws"), (real_id, "reality"), (hy_id, "hysteria2")]:
        text, node = server_share(server_id, kind)
        page.set_viewport_size({"width": 1100, "height": 960})
        click("client-tab")
        click("new")
        if kind != "reality":
            load(re.sub(r"&bt10spki=[^&#]*", "", text), False)
            standard, alt, pem = formats[kind]
            load(standard, certificate=pem)
            import_pin = post("check")["outbound"]
            assert import_pin["tls"] == node["tls"] and share() == text
            load(alt, certificate=None if kind == "ws" else pem)
            assert post("check")["outbound"] == import_pin
            if kind == "hysteria2":
                load(standard, False, certificate=formats["ws"][2])
                load(standard, False, certificate=pem + pem)
                load(alt.replace("&pcs=", "&pcs=00"), False, certificate=pem)
        for source in (text, json.dumps(node)):
            load(source)
            expected = dict(node)
            if source == text and kind != "reality":
                expected["bt10_cert_sha256"] = parse_qs(urlsplit(text).query)["pinSHA256"][0]
            assert post("check")["outbound"] == expected
            if source == text:
                assert share() == text
        click("reset")
        back()
        click("srv-tab")
    server_post(server_action(hy_id, "reset"), "reset", confirm=True)
    renewed = server_share(hy_id, "hysteria2")[1]
    assert renewed["password"] != node["password"] and renewed["tls"] != node["tls"]
    # A concurrent admin rotating credentials must invalidate both the open draft and share confirmation.
    def remote(action, **params):
        body = dict(action="srv_" + action, srv_revision=reads[-1]["servers"]["revision"], **params)
        result = json.loads(sp.check_output([cli, json.dumps(body)]).split(b"\n", 1)[1])
        assert result["ok"], result["error"]
        poll()
        return result["id"]

    server_action(ws_id, "edit").click()
    sb("srv-path").fill("/stale")
    remote("reset", id=ws_id)
    server_post("srv-save", "save", error=True)
    expect(sb("srv-error")).to_contain_text("其他页面")
    expect(sb("srv-path")).to_have_value("/stale")
    click("srv-cancel")
    server_action(ws_id, "share").click()
    remote("reset", id=ws_id)
    server_post("reveal", "share", error=True)
    expect(sb("share-status")).to_contain_text("其他页面")
    expect(sb("srv-json")).to_have_value("")
    click("dismiss")
    more = [remote("save", id=0, server=dict(type="ws", scope="lan", enabled=False, port=port,
                   name="入口" + str(port), host="192.168.50.1", path="/test")) for port in range(12000, 12005)]
    expect(sb("srv-count")).to_have_text("8 / 8")
    expect(sb("srv-new")).to_be_disabled()
    for server_id in more:
        sb("srv-list").locator(f'[data-id="{server_id}"] .sb-select-check').check()
    server_post("srv-batch-delete", "delete_many", confirm=True)
    assert calls[-1]["ids"] == more
    expect(sb("srv-list").locator(".sb-node")).to_have_count(3)
    for server_id in [ws_id, real_id, hy_id]:
        server_post(server_action(server_id, "delete"), "delete", confirm=True)
    expect(sb("srv-empty")).to_be_visible()
    click("client-tab")
    assert not errors, errors
    print("PASS third-party QR, clipboard, embedded and separate PEM, wrong or multiple certificate rejection")
    print("PASS three confirmed shares, QR decode, pinned URI and outbound JSON round-trips, key rotation and deletion")
    print("PASS stale server edit/share rejection and eight-server limit")

    click("new")
    vm = dict(add="example.net", port=443, id=UUID, aid=0, tls="tls", net="ws", path="/ws", host="example.net")
    retired = [
        json.dumps(dict(type="socks", server="example.net", server_port=1080, username="test", password="p@ss?# +")),
        json.dumps(dict(type="http", server="example.net", server_port=443, tls=dict(enabled=True))),
        "vmess://" + encoded(json.dumps(vm)),
        "ss://" + encoded("aes-256-gcm:example") + "@example.net:443#东京%2001",
        "trojan://example@[2001:db8::1]:443?sni=example.net",
        "socks://" + encoded("u:p:a") + "@example.net:1080",
        "socks5://example.net:1080",
        "https://example.net:8443",
    ]
    for bad in (*retired, '{"dns":{}}', '{"type":"vless","server":"example.net","server_port":443,"dns":{}}',
                "hy2://pass@a.example:443?allowInsecure=1", "ss://invalid",
                f"vless://{UUID}@a.example:8443?type=xhttp", "https://example.net/subscription"):
        load(bad, False)
    click("add-relay")
    for bad in retired:
        load(bad, False, relay=True)
    click("remove-relay")
    samples = {
        "hysteria2": "hy2://example@example.net:443?sni=example.net",
        "vless": f"vless://{UUID}@example.net:443?type=ws&security=tls&sni=example.net&path=%2Fvpn&host=example.net"
    }
    standby = json.dumps(dict(type="hysteria2", server="2001:db8::2", server_port=443, password="密碼+@",
                              tls=dict(enabled=True, server_name="proxy.example.net", alpn=["h3"])))
    public_key = base64.urlsafe_b64encode(bytes(range(1, 33))).decode().rstrip("=")
    load("hy2://user:p%3Ass@example.net/?peer=example.net")
    hy = post("check")["outbound"]
    assert hy["server_port"] == 443 and hy["password"] == "user:p:ss" and hy["tls"]["server_name"] == "example.net"
    for bad in ("sni=a&peer=b", "security=none&publicKey=abc", "shortId=abcd", "type=raw&host=a&path=/",
                "security=none&serverName=a", "security=reality&pbk=a&publicKey=b"):
        load(f"vless://{UUID}@example.net:443?" + bad, False)
    load(f"vless://{UUID}@example.net:443?type=tcp&security=reality&sni=example.net"
         f"&flow=xtls-rprx-vision&fp=chrome&pbk={public_key}&sid=01234567")
    reality = post("check")["outbound"]
    assert reality["flow"] == "xtls-rprx-vision"
    assert reality["tls"]["reality"] == dict(enabled=True, public_key=public_key, short_id="01234567")
    load(f"vless://{UUID}@example.net:443?type=raw&serverName=example.net"
         f"&flow=xtls-rprx-vision&fingerprint=chrome&publicKey={public_key}&shortId=01234567")
    assert post("check")["outbound"] == reality
    print("PASS retired protocols blocked for exit and relay imports, Hysteria userinfo, Reality aliases and conflict rejection")
    load(share())
    assert post("check")["outbound"] == reality
    for address, canonical in [("2001:0db8:0:0:0:0:0:1", "2001:db8::1"),
                               ("2001:DB8::1", "2001:db8::1"), ("::ffff:192.0.2.1", "::ffff:c000:201")]:
        load(json.dumps(dict(reality, server=address)))
        load(share())
        assert post("check")["outbound"] == dict(reality, server=canonical)
    print("PASS full, uppercase and IPv4-mapped IPv6 addresses in shared links and QR")
    for protocol, source in samples.items():
        load(source)
        expect(sb("type")).to_have_value(protocol)
        expected = post("check")["outbound"]
        assert expected["type"] == protocol
        count = len(calls)
        text = share()
        assert len(calls) == count
        load(text)
        assert post("check")["outbound"] == expected
        expect(sb("message")).to_contain_text("配置检查通过")
        assert not profile.exists()
    print("PASS VLESS and Hysteria 2 round-trips by link and QR, native sing-box check and rejected unsafe inputs")
    click("import")
    expect(sb("upload")).to_be_visible()
    expect(page.locator("#sb-camera, #sb video, #sb input[capture]")).to_have_count(0)
    assert "bt10" not in page.locator("#sb").text_content().lower()
    sb("image").set_input_files({"name":"invalid.png","mimeType":"image/png","buffer":b"bad"})
    expect(sb("import-error")).to_be_visible()
    click("cancel")
    sb("enable").check()
    assert post("save")["mode"] == "both"
    first = reads[-1]["active"]
    expect(sb("secret")).to_have_value("")
    assert stored_node()["outbound"]["uuid"] == UUID
    edit(first)
    expect(sb("enable")).to_be_checked()
    for name in ["sni", "host", "path", "server", "server-port"]:
        sb(name).fill("6553" if name == "server-port" else "other.net")
        expect(sb("reenter")).to_be_visible()
        count = len(calls)
        click("check")
        assert len(calls) == count
        click("reset")
        expect(sb("reenter")).not_to_be_visible()
        expect(sb("form")).to_be_visible()
    sb("sni").fill("other.net")
    sb("secret").fill(UUID)
    assert post("save")["outbound"]["tls"]["server_name"] == "other.net"

    # Global access settings only update the selected active profile. Neither
    # a failed save nor a background poll can discard the current port draft.
    click("access-tab")
    expect(sb("form")).to_be_hidden()
    expect(sb("route-form")).to_be_hidden()
    expect(sb("port")).to_have_value("7890")
    before = profile.read_bytes()
    expect(sb("lan")).to_be_visible()
    assert sb("lan").evaluate("e => e.tagName") == "OUTPUT"
    expect(row(first).locator(".sb-selected")).to_have_text("主节点")
    assert row(first).evaluate("""el => getComputedStyle(el).boxShadow === "none" &&
        getComputedStyle(el).backgroundColor === "rgba(0, 0, 0, 0)" """)
    sb("port").fill("7090")
    status["lan_ip"] = "192.168.77.1"
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(sb("lan")).to_have_text("192.168.77.1")
    expect(sb("port")).to_have_value("7090")
    status["lan_ip"] = "0.0.0.0"
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(sb("lan")).to_contain_text("等待")
    status.pop("lan_ip")
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(sb("lan")).to_have_text("192.168.50.1")
    assert before == profile.read_bytes()
    print("PASS address update during access port draft and no current-row border treatment")
    sb("port").fill("17300")
    count = len(calls)
    click("access-save")
    expect(sb("message")).to_contain_text("保留")
    assert len(calls) == count
    sb("port").fill("8443")
    post("access-save", "save", error=True)
    expect(sb("message")).to_contain_text("管理")
    click("client-tab")
    expect(sb("new")).to_be_disabled()
    expect(action(first, "edit")).to_be_disabled()
    expect(sb("draft")).to_contain_text("接入")
    click("resume")
    expect(sb("port")).to_have_value("8443")
    click("access-reset")
    expect(sb("port")).to_have_value("7890")
    expect(sb("access-save")).to_be_disabled()
    assert before == profile.read_bytes()
    sb("port").fill("7891")
    changed = post("access-save", "save")
    assert changed["id"] == first and changed["port"] == reads[-1]["port"] == 7891
    assert changed["outbound"]["uuid"] == MASK and changed["enabled"]
    for mode in ["mixed", "transparent", "both"]:
        page.locator(f'input[value="{mode}"] + span').click()
        body = post("access-save", "save")
        assert body["mode"] == mode and body["outbound"]["uuid"] == MASK
        assert stored_node()["outbound"]["uuid"] == UUID
        assert sb("port").is_visible() == (mode != "transparent")
    click("client-tab")
    post("toggle", "stop")
    expect(sb("state")).to_have_text("已停用")
    expect(sb("dns-value")).to_contain_text("直连")
    post("toggle", "start")
    expect(sb("mode-value")).to_contain_text("同时")
    status["running"] = True
    poll()
    expect(sb("dns-value")).to_contain_text("主节点")
    status.clear()
    print("PASS mode selection, port conflicts, saved UUID reuse, TLS/WS/endpoint re-entry, service control")
    edit(first)
    load(f"vless://{UUID}@example.net:443?security=tls&type=tcp&sni=example.net")
    sb("tag").fill('<img src=x onerror="window.xss=1">')
    post("save")
    expect(sb("active")).to_contain_text("<img")
    assert not page.evaluate("window.xss")
    edit(first)
    sb("tag").fill("东京 01")
    assert post("save")["outbound"]["uuid"] == MASK
    assert stored_node()["outbound"]["uuid"] == UUID
    edit(first)
    text = share()
    assert text.startswith("vless://") and calls[-1] == dict(action="share", target="outbound", id=first, revision=reads[-1]["revision"])
    click("add-relay")
    load("hy2://p%40ss%3F%23%20%2B@relay.example.net:443?sni=relay.example.net", relay=True)
    expect(sb("reenter")).to_contain_text("更换中转")
    count = len(calls)
    click("check")
    assert count == len(calls)
    load(text)
    assert post("save")["relay"]["password"] == "p@ss?# +"
    expect(sb("relay-secret")).to_have_value("")
    edit(first)
    relay_link = share(True)
    assert relay_link.startswith("hysteria2://") and calls[-1] == dict(action="share", target="relay", id=first, revision=reads[-1]["revision"])
    assert post("check")["relay"]["password"] == MASK
    # A standalone exit must not request or expose the relay's credentials.
    count = len(calls)
    click("share")
    expect(sb("include-relay")).to_be_checked()
    expect(sb("chain-note")).to_contain_text("两套凭据")
    sb("include-relay").uncheck()
    assert len(calls) == count
    click("reveal")
    expect(sb("link")).to_have_value(text)
    assert calls[count:] == [dict(action="share", target="outbound", id=first, revision=reads[-1]["revision"])]
    click("dismiss")

    # Do not show a partial URI if another admin saved a new version or a hop is missing.
    original = profile.read_bytes()
    for stale in (True, False):
        click("share")
        expect(sb("include-relay")).to_be_checked()
        changed = json.loads(original)
        if stale:
            changed["revision"] += 1
        else:
            del changed["nodes"][0]["relay"]
        profile.write_text(json.dumps(changed))
        try:
            click("reveal")
            expect(sb("share-status")).to_have_attribute("data-alert", "error")
            expect(sb("link")).to_have_value("")
            for name in ("code", "copy", "download"):
                expect(sb(name)).not_to_be_visible()
        finally:
            profile.write_bytes(original)
        click("dismiss")

    # An independent URI parser must recover both original links, including special characters.
    back()
    count = len(calls)
    action(first, "share").click()
    expect(sb("include-relay")).to_be_checked()
    assert len(calls) == count
    click("reveal")
    expect(sb("code")).to_be_visible()
    chain = sb("link").input_value()
    parts = urlsplit(chain)
    assert (parts.scheme, parts.netloc, parts.path, parts.fragment) == ("bt10", "chain", "", "")
    assert parse_qs(parts.query, keep_blank_values=True, strict_parsing=True) == {
        "v": ["1"], "outbound": [text], "relay": [relay_link]}
    lines = variant("lines")
    hiddify = variant("hiddify")
    assert lines == text + "\n" + relay_link and hiddify == text + " -> " + relay_link
    for target, value in (("relay", relay_link), ("outbound", text), ("pair", chain)):
        sb("share-hop").select_option(target)
        assert variant("full") == value
    with page.expect_download() as download:
        click("download")
    qr = download.value
    assert qr.suggested_filename.endswith(".png")
    click("dismiss")
    expect(sb("link")).to_have_value("")
    expect(sb("form")).to_be_hidden()
    edit(first)
    load(chain, valid=False, relay=True)
    load(lines, valid=False)
    load(chain + "%0A" + relay_link, valid=False)
    load(hiddify, valid=False, relay=True)
    same_hop = re.sub(r"relay=[^&]*", "relay=" + re.search(r"outbound=([^&]+)", chain)[1], chain)
    for bad in (same_hop, chain + "&v=1", chain.replace("v=1", "v=2"), re.sub(r"relay=[^&]*", "relay=", chain),
                re.sub(r"outbound=[^&]*", "outbound=", chain), chain + "&dns=8.8.8.8"):
        load(bad, valid=False)
    for name in ("secret", "relay-secret"):
        expect(sb(name)).to_have_value("")
    click("remove-relay")
    click("import")
    sb("image").set_input_files({"name":"node.png","mimeType":"image/png","buffer":qr.path().read_bytes()})
    expect(sb("scan-status")).to_contain_text("已识别")
    expect(sb("source")).to_have_value(chain)
    page.locator("#sb-import-form [type=submit]").click()
    expect(sb("relay-fields")).to_be_visible()
    expect(sb("secret")).to_have_value(UUID)
    expect(sb("relay-secret")).to_have_value("p@ss?# +")
    expect(sb("source")).to_have_value("")
    pair = post("check")
    assert all(pair[k] == stored_node(first)[k] for k in ("outbound", "relay"))
    load(hiddify)
    assert post("check") == pair
    print("PASS Hiddify hop order, per-hop QR, multiline batch export and rejection in single-node inputs")
    assert profile.read_bytes() == original
    print("PASS complete two-hop QR and URI, single-hop opt-out, missing hop and stale revision")
    previous = profile.read_bytes()
    count = len(calls)
    probes.extend([dict(ok=True,pending=True,id=51), dict(ok=True,pending=True,id=51),
                   dict(ok=True,latency_ms=84)])
    click("test")
    expect(sb("test-result")).to_contain_text("84 ms")
    assert calls[count]["action"] == "test" and "relay" in calls[count]
    assert calls[count + 1:] == [dict(action="result",id=51)] * 2
    probes.extend([dict(ok=True,pending=True,id=52),dict(ok=False,error="Connection test failed")])
    click("test")
    expect(sb("test-result")).to_contain_text("连接失败")
    assert profile.read_bytes() == previous
    click("remove-relay")
    assert "relay" not in post("check")
    click("reset")
    expect(sb("relay-fields")).to_be_visible()
    print("PASS masked sharing with confirmation, QR download/upload, relay add/remove and async test feedback")

    back()
    expect(sb("nodes").locator(".sb-node")).to_have_count(1)
    expect(row(first)).to_have_attribute("aria-current", "true")
    expect(row(first)).to_contain_text("relay.example.net")
    expect(page.locator('[name="strategy"][value="global"]')).to_be_checked()
    expect(sb("regional")).to_be_hidden()
    count = len(calls)
    click("import-new")
    sb("source").fill(standby)
    page.locator("#sb-import-form [type=submit]").click()
    expect(sb("form")).to_be_visible()
    expect(sb("type")).to_have_value("hysteria2")
    expect(sb("enable")).to_be_hidden()
    expect(sb("secret")).to_have_value("密碼+@")
    back(discard=True)
    expect(sb("secret")).to_have_value("")
    assert len(calls) == count and profile.read_bytes() == previous
    click("new")
    expect(sb("enable")).to_be_hidden()
    expect(sb("server")).to_have_value("")
    expect(sb("relay-fields")).to_be_hidden()
    expect(sb("secret")).to_have_attribute("placeholder", "")
    expect(page.locator('[name="strategy"][value="global"]')).to_be_disabled()
    expect(action(first, "edit")).to_be_disabled()
    load(standby)
    sb("tag").fill("香港 02")
    assert post("save")["id"] == 0
    second = reads[-1]["nodes"][1]["id"]
    assert first != second and reads[-1]["active"] == first
    assert stored_node(first)["relay"]["password"] == "p@ss?# +"
    assert "relay" not in stored_node(second)
    expect(sb("secret")).to_have_value("")
    expect(row(second)).to_contain_text("香港 02")
    expect(row(second)).to_contain_text("[2001:db8::2]:443")
    count = len(calls)
    # Search filters the rows without changing the active node or exposing credentials.
    for query, hit, miss in (("RELAY.example", first, second), ("香港", second, first),
                             ("2001:db8", second, first), ("vless", first, second)):
        sb("search").fill(query)
        expect(row(hit)).to_be_visible()
        expect(row(miss)).to_be_hidden()
    sb("search").fill("密碼+@")
    expect(sb("no-match")).to_be_visible()
    click("clear-search")
    expect(sb("search")).to_be_focused()
    expect(row(first)).to_be_visible()
    expect(row(second)).to_be_visible()
    expect(row(first)).to_have_attribute("aria-current", "true")
    assert len(calls) == count
    print("PASS local search by name, protocol, IPv6 address and relay, no secrets or state changes")
    # A late response for a discarded draft must never become the active
    # node's result when the editor restores that node on return.
    edit(second)
    sb("tag").fill("未保存的测速草稿")
    delayed = []
    probes.append(delayed.append)
    with page.expect_request(lambda r: r.method == "POST" and r.post_data_json.get("action") == "test"):
        click("test")
    expect(sb("test-result")).to_contain_text("正在测试")
    back(discard=True)
    expect(action(first, "test")).to_be_enabled()
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/singbox.cgi")):
        delayed[0].fulfill(json=dict(ok=True, latency_ms=314))
    count = len(calls)
    action(second, "share").click()
    expect(sb("share-name")).to_contain_text("香港 02")
    assert len(calls) == count
    click("reveal")
    expect(sb("code")).to_be_visible()
    assert sb("link").input_value().startswith("hysteria2://")
    assert calls[-1] == dict(action="share", target="outbound", id=second, revision=reads[-1]["revision"])
    click("dismiss")
    expect(sb("form")).to_be_hidden()
    expect(sb("nodes")).not_to_contain_text("314 ms")
    expect(sb("test-result")).not_to_contain_text("314 ms")
    print("PASS discarded draft probe cannot label the active node or the next editor")
    def height(node):
        return row(node).evaluate("r => r.getBoundingClientRect().height")

    before_height = height(second)
    probes.append(dict(ok=True,latency_ms=49))
    action(second, "test").click()
    expect(row(second)).to_contain_text("49 ms")
    assert height(second) == before_height
    assert calls[-1]["id"] == second and calls[-1]["revision"] == reads[-1]["revision"]
    assert calls[-1]["outbound"]["password"] == MASK and "relay" not in calls[-1]
    expect(sb("form")).to_be_hidden()
    edit(first)
    expect(sb("relay-fields")).to_be_visible()
    back()
    edit(second)
    expect(sb("enable")).to_be_hidden()
    expect(sb("relay-fields")).to_be_hidden()
    sb("tag").fill("香港 03")
    assert post("save")["id"] == second
    assert stored_node(second)["outbound"]["password"] == "密碼+@"
    assert stored_node(first)["outbound"]["uuid"] == UUID
    assert reads[-1]["active"] == first and reads[-1]["enabled"]
    # Access changes must target the active node, never the last edited one.
    nodes = json.loads(profile.read_bytes())["nodes"]
    click("access-tab")
    sb("port").fill("7890")
    request = post("access-save", "save")
    assert request["id"] == first and request["enabled"]
    assert request["outbound"]["uuid"] == request["relay"]["password"] == MASK
    assert json.loads(profile.read_bytes())["nodes"] == nodes
    click("client-tab")
    print("PASS independent access settings, active relay preserved after editing a standby node")
    def node_layout():
        return page.locator("#sb-nodes .sb-node").evaluate_all(
            "rows => rows.map(n => [n.offsetTop, n.offsetHeight])")
    initial_rows = node_layout()
    assert post(action(second, "select"), "select")["id"] == second
    expect(row(second)).to_have_attribute("aria-current", "true")
    expect(sb("active")).to_contain_text("香港 03")
    expect(sb("message")).to_have_css("position", "fixed")
    expect(sb("message")).to_have_css("pointer-events", "none")
    assert node_layout() == initial_rows
    sb("message").evaluate("m => m.hidden=true")
    assert node_layout() == initial_rows
    action(second, "delete").click()
    expect(sb("message")).to_contain_text("先切换")
    action(first, "select").focus()
    action(first, "select").press("Enter")
    expect(row(first).locator(".sb-selected")).to_be_focused()
    page.keyboard.press("Tab")
    expect(action(first, "test")).to_be_focused()
    print("PASS distinct saved nodes, relay/secret isolation, list share/test/edit/switch and active delete guard")

    # Model the asynchronous updater without running a network job. Its state
    # changes independently of the profile revision, even during unsaved edits.
    click("to-route")
    expect(sb("nodes")).to_be_hidden()
    expect(sb("form")).to_be_hidden()
    expect(sb("port")).to_be_hidden()
    before = profile.read_bytes()
    def check_all(busy=None):
        before_count = len(calls)
        for db, queue in (("geo", geo_replies), ("feeds", feed_replies)):
            queue.append(dict(ok=db != busy, error="Update in progress" if db == busy else ""))
        with page.expect_response(lambda r: r.request.method == "POST" and
                                  r.request.post_data_json["action"] == "feeds_update"):
            click("update-all")
        assert [p["action"] for p in calls[before_count:]] == ["geo_update", "feeds_update"]
        expect(sb("update-all")).to_be_disabled()

    geo = dict(version="2027-01", source="builtin", state="idle", checked=0, error="")
    status["geo"] = geo
    poll()
    expect(sb("geo-version")).to_contain_text("2027-01 · 固件内置")
    expect(sb("geo-time")).to_be_hidden()
    expect(sb("geo").locator("a")).to_have_attribute("href", "https://db-ip.com")
    expect(sb("regional")).to_be_hidden()
    # A scheduled job can start without a click while the page is open.
    count = len(calls)
    geo.update(state="updating")
    poll()
    expect(sb("update-all")).to_be_disabled()
    expect(sb("geo-status")).to_contain_text("正在检查")
    geo.update(state="current", checked=1801440000)
    poll()
    expect(sb("update-all")).to_be_enabled()
    assert len(calls) == count
    click("client-tab")
    edit(first)
    sb("tag").fill("测试更新时保留节点草稿")
    click("route-tab")
    expect(page.locator('[name="strategy"][value="regional"]')).to_be_disabled()
    geo.update(state="updating")
    check_all()
    expect(sb("update-all")).to_be_disabled()
    expect(sb("geo-status")).to_contain_text("正在检查")
    geo.update(state="updated", source="jffs", version="2027-02", checked=1801440000)
    expect(sb("geo-version")).to_contain_text("2027-02 · 本地更新")
    expect(sb("geo-time")).to_contain_text("上次检查")
    expect(sb("geo-status")).to_have_text("已更新")
    expect(sb("update-all")).to_be_enabled()
    expect(sb("tag")).to_have_value("测试更新时保留节点草稿")
    check_all(busy="geo")
    expect(sb("update-all")).to_be_disabled()
    geo.update(state="waiting", error="clock")
    poll()
    expect(sb("geo-status")).to_contain_text("校时")
    expect(sb("draft")).to_contain_text("节点")
    click("resume")
    expect(sb("tag")).to_have_value("测试更新时保留节点草稿")
    click("reset")
    back()
    click("route-tab")
    assert profile.read_bytes() == before
    regional = page.locator('[name="strategy"][value="regional"] + span')
    global_proxy = page.locator('[name="strategy"][value="global"] + span')
    countries = sb("rules").locator(".sb-country")
    targets = sb("rules").locator(".sb-target")
    regional.click()
    click("client-tab")
    expect(sb("new")).to_be_disabled()
    expect(sb("save")).to_be_disabled()
    click("access-tab")
    expect(sb("access-save")).to_be_disabled()
    expect(sb("draft")).to_contain_text("流量策略")
    click("resume")
    expect(sb("regional")).to_be_visible()
    click("proxy-cn")
    page.set_viewport_size({"width":320, "height":840})
    check_all()
    expect(sb("update-all")).to_be_disabled()
    geo.update(state="failed", error="verify")
    expect(sb("geo-status")).to_contain_text("校验失败")
    expect(sb("geo-status")).to_contain_text("继续使用原库")
    expect(sb("geo-version")).to_contain_text("2027-02")
    expect(sb("update-all")).to_be_enabled()
    expect(sb("route-save")).to_be_enabled()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert profile.read_bytes() == before
    geo.update(state="current", error="")
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(sb("geo-status")).to_have_text("已是最新版本")
    page.set_viewport_size({"width":1100, "height":960})
    print("PASS manual and scheduled IP updates, waiting/busy/failure status, 320px and preserving both drafts")
    sb("smart").locator("summary").first.click()
    expect(sb("smart-dns")).to_have_value("auto")
    expect(sb("smart-guard")).to_have_value("1")
    expect(sb("smart-fast")).to_have_value("1")
    sb("backup-panel").locator("summary").click()
    page.set_viewport_size({"width":320, "height":760})
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    backup=sb("backups").locator("select").first
    assert not backup.locator(f'option[value="{first}"]').count()
    backup.select_option("0")
    sb("smart-guard").select_option("2")
    expect(sb("smart-note")).to_contain_text("严格")
    sb("smart-dns").select_option("direct")
    expect(sb("smart-note")).to_contain_text("家长控制仍经主节点")
    sb("smart-dns").select_option("proxy")
    sb("smart-fast").select_option("0")
    expect(sb("route-save")).to_be_enabled()
    backup.select_option("-1")
    sb("smart-guard").select_option("1")
    sb("smart-dns").select_option("auto")
    sb("smart-fast").select_option("1")
    sb("smart").locator("summary").first.click()
    page.set_viewport_size({"width":1100, "height":960})
    print("PASS automatic scheduling defaults, mobile controls, no self fallback, restoring the policy")
    expect(sb("fallback")).to_have_value("0")
    expect(countries.first).to_have_value("CN")
    expect(targets.first).to_have_value("-1")
    click("bypass-cn")
    expect(sb("fallback")).to_have_value("-1")
    expect(targets.first).to_have_value("0")
    assert set(countries.first.evaluate("s => [...s.options].map(o => o.value)")) == set(reads[-1]["regions"])
    expect(countries.first.locator("option:checked")).to_contain_text("中国大陆")
    click("add-rule")
    expect(countries.nth(1).locator('option[value="CN"]')).to_be_disabled()
    countries.nth(1).select_option("JP")
    targets.nth(1).select_option(str(second))
    click("add-rule")
    countries.nth(2).select_option("US")
    targets.nth(2).select_option("-1")
    sb("fallback").select_option(str(first))
    expect(targets.nth(1).locator("option:checked")).to_contain_text(f"固定 · #{second} ")
    expect(targets.nth(2).locator("option:checked")).to_contain_text("跟随主节点 · ")
    expect(sb("nodes").locator(".sb-fixed")).to_have_count(0)
    expected = dict(enabled=True, fallback=first, rules=[dict(country="CN", target=0),
                    dict(country="JP", target=second), dict(country="US", target=-1)])
    assert post("route-save", "routing")["routing"] == expected
    assert reads[-1]["routing"] == expected
    click("client-tab")
    expect(sb("route-value")).to_contain_text("地区")
    expect(sb("active")).to_contain_text("地区分流 · 主节点")
    expect(sb("node-roles")).to_be_visible()
    expect(row(second).locator(".sb-fixed")).to_have_text("固定 · 日本")
    expect(row(first).locator(".sb-fixed")).to_contain_text("其他地区")
    expect(action(second, "select")).to_have_text("设为主节点")
    sb("search").fill("日本")
    expect(row(first)).to_be_hidden()
    expect(row(second)).to_be_visible()
    sb("search").fill("")
    pinned_rows = node_layout()
    action(second, "delete").click()
    expect(sb("message")).to_contain_text("流量策略")
    expect(sb("message")).to_have_css("position", "fixed")
    assert node_layout() == pinned_rows
    expect(row(second)).to_be_visible()
    # A node can be both primary and fixed. Only the follow option changes with the primary.
    assert post(action(second, "select"), "select")["id"] == second
    expect(row(second).locator(".sb-selected")).to_have_text("主节点")
    expect(row(second).locator(".sb-fixed")).to_have_text("固定 · 日本")
    assert node_layout() == pinned_rows
    click("route-tab")
    expect(targets.nth(2).locator("option:checked")).to_have_text("跟随主节点 · 香港 03")
    assert reads[-1]["routing"] == expected
    click("client-tab")
    assert post(action(first, "select"), "select")["id"] == first
    assert reads[-1]["routing"] == expected
    print("PASS primary and fixed roles, search by region, switching keeps saved fixed exits")
    click("route-tab")
    global_proxy.click()
    assert not post("route-save", "routing")["routing"]["enabled"]
    expect(sb("regional")).to_be_hidden()
    assert reads[-1]["routing"]["rules"] == expected["rules"]
    expect(sb("node-roles")).to_have_attribute("hidden", "")
    expect(sb("nodes").locator(".sb-fixed")).to_have_count(0)
    regional.click()
    expect(sb("nodes").locator(".sb-fixed")).to_have_count(0)
    expect(targets.nth(1)).to_have_value(str(second))
    status.update(running=True, paths=[dict(id=first,backup=second,using=1,udp=1,spare_udp=0)])
    with page.expect_response("**/singbox.cgi"):
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    hint=sb("backups").locator(f'select[data-id="{first}"]').locator("..").locator("span")
    expect(hint).to_contain_text(f"已切换至 #{second} · UDP 暂无响应")
    click("route-reset")
    assert hint.text_content() == f"已切换至 #{second} · UDP 暂无响应"
    status.pop("running")
    status.pop("paths")
    print("PASS active backup UDP status persists when the policy form is rebuilt")
    expect(sb("regional")).to_be_hidden()
    regional.click()
    post("route-save", "routing")
    print("PASS GeoIP options from CLI, both presets, fixed/dynamic routes, duplicate and reference guards, global mode")
    # Every data source follows one policy and one check command.
    assert page.locator("#sb-boost, #sb-boost-preset, #sb-dw-cn, #sb-dw-proxy, #sb-dw-cnip, #sb-ls-cn").count() == 0
    assert set(reads[-1]["routing"]) == {"rules", "fallback", "enabled"}
    expect(sb("feeds")).to_be_visible()
    expect(sb("feeds").locator("a").first).to_have_attribute("href", "https://github.com/DustinWin/ruleset_geodata")
    expect(sb("feeds").locator("a").last).to_have_attribute("href", "https://github.com/Loyalsoldier/geoip")
    assert re.fullmatch("[0-9a-f]{12}", reads[-1]["feeds"]["version"])
    expect(sb("feeds-version")).to_contain_text(reads[-1]["feeds"]["version"])
    assert sb("updates").locator("button").count() == 1
    sb("rules").locator("button").nth(1).click()
    global_proxy.click()
    hidden = dict(enabled=False, fallback=first, rules=[expected["rules"][0], expected["rules"][2]])
    assert post("route-save", "routing")["routing"] == hidden
    expect(sb("regional")).to_be_hidden()
    regional.click()
    expect(targets.first).to_have_value("0")
    targets.first.select_option(str(second))
    click("route-reset")
    regional.click()
    expect(targets.first).to_have_value("0")
    print("PASS one policy for all IP and domain sources, reset, no supplementary selectors")
    before = profile.read_bytes()
    targets.first.select_option(str(first))
    feeds = dict(version="a2e210d0c89b", source="builtin", state="updating", checked=0, error="")
    status["feeds"] = feeds
    page.set_viewport_size({"width":320, "height":840})
    check_all()
    expect(sb("feeds-status")).to_contain_text("正在检查")
    feeds.update(state="failed", error="verify")
    expect(sb("feeds-status")).to_contain_text("校验失败")
    expect(sb("geo-status")).to_have_text("已是最新版本")
    expect(sb("update-all")).to_be_enabled()
    expect(targets.first).to_have_value(str(first))
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    feeds.update(state="updating", error="")
    check_all(busy="feeds")
    feeds.update(state="updated", version="c000d0e432c8", source="jffs", checked=1801440000)
    expect(sb("feeds-version")).to_contain_text("c000d0e432c8 · 本地更新")
    expect(sb("feeds-status")).to_have_text("已更新")
    expect(sb("feeds-time")).to_contain_text("上次检查")
    expect(sb("update-all")).to_be_enabled()
    expect(targets.first).to_have_value(str(first))
    assert before == profile.read_bytes()
    targets.first.select_option("0")
    click("add-rule")
    countries.nth(2).select_option("JP")
    targets.nth(2).select_option(str(second))
    plain = post("route-save","routing")["routing"]
    assert "boost" not in plain and "boost" not in reads[-1]["routing"]
    status.pop("feeds")
    print("PASS one-click DB-IP and domain/IP updates, busy, partial failure, draft retention")
    # Emulate state.js browser_compatibility() without its desktop banner.
    page.evaluate("""() => {
        const td = document.querySelector('#tabMenu').parentElement;
        const wrap = document.createElement('div');
        wrap.style.marginTop = '-140px';
        wrap.append(...td.childNodes);
        td.append(wrap);
    }""")

    def assert_widths(view, control):
        for width in (320, 390, 581, 720, 721, 998, 1100):
            page.set_viewport_size({"width": width, "height": 840})
            expect(sb(control)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (view, width)
            if view == "route":
                # The fallback follows the destination track even when the list scrolls.
                for limit in ("80px", ""):
                    sb("rules").evaluate("(box, limit) => box.style.maxHeight = limit", limit)
                    target, fallback = targets.first.bounding_box(), sb("fallback").bounding_box()
                    assert all(abs(target[k] - fallback[k]) < 1 for k in ("x", "width")), (width, target, fallback)
            if view == "client":
                assert sb("overview").evaluate("""panel => {
                    const [access, route] = panel.querySelectorAll("button");
                    const gap = route.getBoundingClientRect().left - access.getBoundingClientRect().right;
                    const divider = parseFloat(getComputedStyle(route, "::before").left);
                    return gap >= 8 && Math.abs(divider + gap / 2) < 1;
                }"""), width
            if view == "new":
                for prefix in ("", "relay-"):
                    tls, network = (sb(prefix + name).bounding_box() for name in ("tls", "advanced"))
                    assert network["y"] - tls["y"] - tls["height"] >= 16, (width, prefix)
            if view == "custom":
                assert sb("device-policy").evaluate("""panel => {
                    const rect = selector => panel.querySelector(selector).getBoundingClientRect();
                    const caption = document.createRange();
                    caption.selectNodeContents(panel.querySelector(".sb-batch label").lastChild);
                    return rect(".sb-batch input").left === rect(".sb-device-row input").left &&
                        Math.abs(caption.getBoundingClientRect().left - rect(".sb-device-info").left) < 1 &&
                        rect(".sb-batch-tools button:last-child").right === rect('[role="switch"]').right;
                }"""), width
            if width < 998:
                page.evaluate('scrollTo(0, 0)')
                assert page.locator(".sb-mobile").bounding_box()["y"] >= 0
                expect(sb("srv-state" if view == "srv" else "state")).to_be_in_viewport()

    sb("active").evaluate("(el) => {el.textContent = '台北'.repeat(10) + ' · HYSTERIA2'}")
    assert_widths("route", "route-form")
    for view, control in (("access", "port"), ("srv", "srv-new"), ("client", "new")):
        click(view + "-tab")
        assert_widths(view, control)
    edit(first)
    assert_widths("editor", "save")
    back()
    click("new")
    click("add-relay")
    expect(sb("tls")).to_have_value("off")
    expect(sb("relay-tls")).to_have_value("off")
    assert_widths("new", "relay-advanced")
    back(discard=True)
    click("route-tab")
    page.evaluate("document.querySelector('#tabMenu').parentElement.style.marginTop = ''")
    assert not errors, errors
    print("PASS literal tag rendering, password masking and responsive widths")

    # Every selector in the editors and dialogs needs the same inset focus
    # indicator and chevron gutter, including dynamically created rows.
    page.keyboard.press("Tab")
    for control in (countries.first, countries.last, sb("fallback")):
        control.focus()
        assert control.evaluate("""el => {
            const css = getComputedStyle(el);
            return css.outlineStyle !== "none" && parseFloat(css.outlineOffset) <= -parseFloat(css.outlineWidth);
        }""")
    assert page.locator("#sb select").evaluate_all("""items => items.every(el => {
        const css = getComputedStyle(el);
        return css.appearance === 'none' && css.backgroundImage !== 'none' && parseFloat(css.paddingRight) >= 34;
    })""")
    print("PASS shared select gutters and unclipped focus at both ends of the region list")

    # Batch actions only edit the draft, and must not affect filtered-out rows.
    before = profile.read_bytes()
    expect(countries).to_have_count(3)
    sb("rule-batch-all").check()
    sb("rules").locator(".sb-select-check").nth(1).uncheck()
    expect(sb("route-actions")).to_be_hidden()
    sb("rule-batch").locator("select").select_option(str(first))
    click("rule-batch-apply")
    expect(targets.first).to_have_value(str(first))
    expect(targets.nth(1)).to_have_value("-1")
    expect(targets.last).to_have_value(str(first))
    sb("rule-batch-all").check()
    click("rule-batch-delete")
    click("decision-cancel")
    expect(countries).to_have_count(3)
    click("rule-batch-delete")
    click("decision-accept")
    expect(countries).to_have_count(0)
    click("route-reset")
    expect(countries).to_have_count(3)
    expect(sb("rule-batch-apply")).to_be_disabled()

    page.evaluate("""() => {
        const rows = {maclist:[]};
        for (let n = 0; n < 65; ++n) {
            const mac = "02:AB:CD:00:00:" + n.toString(16).padStart(2, "0");
            rows.maclist.push(mac);
            rows[mac] = {mac, isOnline:1, name:n < 2 ? "phones" : "tablets"};
        }
        window.httpApi = {hookGetAsync:q => q.success(rows)};
    }""")
    sb("device-policy").locator("summary").click()
    switches = sb("devices").get_by_role("switch", include_hidden=True)
    expect(switches).to_have_count(65)
    sb("device-batch-all").check()
    click("device-batch-disable")
    expect(sb("message")).to_contain_text("64")
    expect(sb("route-actions")).to_be_hidden()
    sb("device-search").fill("phones")
    click("device-batch-disable")
    sb("device-search").fill("")
    expect(sb("devices").locator('[role=switch]:not(:checked)')).to_have_count(2)
    sb("device-batch-all").check()
    click("device-batch-enable")
    expect(sb("devices").locator('[role=switch]:not(:checked)')).to_have_count(0)
    expect(sb("route-actions")).to_be_hidden()
    sb("device-policy").locator("summary").click()

    sb("custom-policy").locator("summary").click()
    click("add-custom")
    values = sb("custom").locator(".sb-field")
    def paste_rules(text):
        values.first.evaluate("""(field, data) => {
            const clipboardData = new DataTransfer();
            clipboardData.setData("text/plain", data);
            field.dispatchEvent(new ClipboardEvent("paste", {clipboardData, cancelable:true}));
        }""", text)
    paste_rules("one.test\nONE.test.")
    expect(values).to_have_count(1)
    expect(values.first).to_have_value("")
    expect(sb("custom")).to_contain_text("已存在")
    paste_rules("one.test\n192.0.2.0/24\n2001:db8::/32")
    expect(values).to_have_count(3)
    sb("custom-batch-all").check()
    sb("custom").locator(".sb-select-check").first.uncheck()
    sb("custom").locator("[data-action=up]").nth(1).click()
    click("custom-batch-proxy")
    assert sb("custom").locator("select").evaluate_all("items => items.map(s => s.value)") == ["-1","0","-1"]
    sb("custom-batch-all").check()
    click("custom-batch-delete")
    click("decision-accept")
    expect(values).to_have_count(0)
    expect(sb("route-actions")).to_be_hidden()
    sb("custom-policy").locator("summary").click()
    assert profile.read_bytes() == before
    print("PASS batch drafts, selection after filtering and sorting, 64-device cap, multiline paste and clean rollback")

    # Simulate the ASUS network map, including names supplied by LAN devices.
    page.evaluate("""() => {
        const mac = "02:00:00:00:12:34";
        window.httpApi = {hookGetAsync(q) {
            if (q.data !== "get_clientlist") throw new Error("wrong hook");
            q.success({maclist:[mac, "guest", "gateway"],
                [mac]:{mac:mac.toLowerCase(), isOnline:"1", ip:"192.168.123.36", nickName:"<img> TV"},
                guest:{mac:"02:00:00:00:12:35", isOnline:1, sdn_idx:2},
                gateway:{mac:"02:00:00:00:12:36", isOnline:1, isGateway:1}});
        }};
    }""")
    previous = reads[-1]["routing"]
    expect(sb("device-count")).to_have_text("全部设备已启用")
    sb("device-policy").locator("summary").click()
    switches = sb("devices").get_by_role("switch")
    expect(switches).to_have_count(1)
    expect(switches.first).to_be_checked()
    expect(sb("devices")).to_contain_text("<img> TV")
    expect(sb("devices").locator("img")).to_have_count(0)
    switches.first.uncheck()
    sb("device-search").fill("ff:ff:ff:ff:ff:ff")
    expect(sb("device-add")).to_be_hidden()
    sb("device-search").fill("02-aa-bb-cc-dd-ee")
    click("device-add")
    sb("device-search").fill("")
    expect(switches).to_have_count(2)
    page.evaluate("() => { httpApi.hookGetAsync = q => q.error(); }")
    click("device-refresh")
    expect(sb("device-status")).to_contain_text("无法刷新")
    expect(switches.first).not_to_be_checked()
    expect(switches.last).not_to_be_checked()
    sb("custom-policy").locator("summary").click()
    values = sb("custom").locator("input.sb-field")
    for value in ("EXAMPLE.com.", "192.0.2.0/24", "2001:db8::/32"):
        click("add-custom")
        values.last.fill(value)
    sb("custom").locator("select").first.select_option("-1")
    sb("custom").locator("[data-action=up]").last.click()
    expect(values.last).to_have_value("192.0.2.0/24")
    click("bypass-cn")
    click("decision-accept")
    global_proxy.click()
    with page.expect_response("**/singbox.cgi"):
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    assert_widths("custom", "custom")
    before = profile.read_bytes()
    for bad in ("example.COM", "192.0.2.1/24", "::ffff:192.0.2.5", "https://example.com"):
        values.last.fill(bad)
        click("route-save")
        expect(values.last).to_be_focused()
        expect(values.last).to_have_attribute("aria-invalid","true")
        assert before == profile.read_bytes()
    values.last.fill("192.0.2.0/24")
    applied = post("route-save", "routing")["routing"]
    assert applied["bypass"] == ["02:00:00:00:12:34","02:AA:BB:CC:DD:EE"]
    assert applied["custom"] == [dict(value="example.com",target=-1), dict(value="2001:db8::/32",target=0),
                                 dict(value="192.0.2.0/24",target=0)]
    assert not applied["enabled"] and applied == reads[-1]["routing"]
    switches.first.check()
    values.first.fill("change.example")
    click("route-reset")
    expect(values.first).to_have_value("example.com")
    expect(switches.first).not_to_be_checked()
    for toggle in switches.all():
        toggle.check()
    for _ in applied["custom"]:
        sb("custom").locator("[data-action=delete]").first.click()
    cleared = post("route-save", "routing")["routing"]
    assert cleared["bypass"] == cleared["custom"] == []
    assert not any(reads[-1]["routing"].get(k) for k in ("bypass","custom"))
    # Restore the earlier regional policy via an independent administrator.
    restore = dict(action="routing", routing=previous, revision=reads[-1]["revision"])
    assert '"ok":true' in sp.check_output([cli, json.dumps(restore)], text=True)
    poll()
    sb("custom-policy").locator("summary").click()
    sb("device-policy").locator("summary").click()
    print("PASS per-device defaults, offline MAC, custom policy order, validation, presets, atomic save and clear")
    sb("rules").locator("button").nth(2).click()
    sb("fallback").select_option("-1")
    post("route-save", "routing")
    click("client-tab")
    action(second, "delete").click()
    click("decision-cancel")
    expect(row(second)).to_be_visible()
    # A second administrator can change the list while the prompt is open.
    # The older confirmation must never apply to the refreshed revision.
    action(second, "delete").click()
    expect(sb("decision-cancel")).to_be_focused()
    before = len(calls)
    concurrent = json.loads(profile.read_bytes())
    concurrent["revision"] += 1
    next(n for n in concurrent["nodes"] if n["id"] == second)["outbound"]["tag"] = "改名后需重新确认"
    profile.write_text(json.dumps(concurrent))
    poll()
    expect(row(second)).to_contain_text("改名后需重新确认")
    click("decision-accept")
    expect(sb("message")).to_contain_text("配置已变化")
    assert len(calls) == before and json.loads(profile.read_bytes()) == concurrent
    print("PASS stale deletion confirmation cannot apply to refreshed node list")
    post(action(second, "delete"), "delete", confirm=True)
    expect(row(second)).not_to_be_attached()
    assert reads[-1]["active"] == first and len(reads[-1]["nodes"]) == 1
    action(first, "delete").click()
    expect(sb("message")).to_contain_text("先停用")
    # Competing edit in another admin session. A status poll cannot unlock the old draft.
    edit(first)
    version = reads[-1]["revision"]
    sb("tag").fill("独立编辑")
    external = dict(action="select", id=first, revision=version)
    _, response = sp.check_output([cli, json.dumps(external)], text=True).split("\n", 1)
    assert json.loads(response)["ok"]
    poll()
    assert reads[-1]["revision"] != version
    expect(sb("tag")).to_have_value("独立编辑")
    post("save", error=True, revision=version)
    expect(sb("message")).to_contain_text("刷新页面")
    assert stored_node()["outbound"]["tag"] == "东京 01"
    click("reset")
    poll()
    sb("tag").fill("停用时保留")
    post("toggle", "stop")
    expect(sb("state")).to_have_text("已停用")
    expect(sb("tag")).to_have_value("停用时保留")
    assert post("check")["outbound"]["tag"] == "停用时保留"
    click("reset")
    post("toggle", "start")
    print("PASS removal, cancellation, stale draft rejection and draft preservation during stop")

    # The host CLI has no router service manager. Simulate its status changes.
    status.update(failed=True, running=False)
    page.reload()
    expect(sb("state")).to_have_text("启动失败")
    expect(sb("failed")).to_contain_text("系统日志")
    status.clear()
    post("restart")
    expect(sb("failed")).not_to_be_visible()
    status.update(enabled=False, running=True, outbound=None)
    page.reload()
    expect(sb("state")).to_have_text("运行中")
    expect(sb("restart")).to_be_disabled()
    status.clear()
    post("toggle", "stop")
    expect(sb("state")).to_have_text("已停用")
    # Image-only import works on both secure and insecure origins. Decoding
    # an image must never replace a later paste or a new import dialog.
    page.goto(SOURCE.replace("http://", "https://"))
    expect(sb("state")).to_have_text("已停用")
    edit(first)
    click("relay-import")
    expect(page.locator("#sb-camera, #sb video, #sb input[capture]")).to_have_count(0)
    png = page.evaluate("""text => {
        const canvas = document.createElement("canvas");
        SBQR.draw(canvas, text);
        return canvas.toDataURL().split(",")[1];
    }""", relay_link)
    image = {"name":"relay.png", "mimeType":"image/png", "buffer":base64.b64decode(png)}
    sb("image").set_input_files(image)
    expect(sb("scan-status")).to_contain_text("已识别节点")
    expect(sb("source")).to_have_value(relay_link)
    click("cancel")
    page.evaluate("""() => {
        window.originalQR = SBQR;
        window.SBQR = {...SBQR, file: () => new Promise(resolve => {window.finishDecode = resolve;})};
    }""")
    for reopen in (False, True):
        click("import")
        sb("image").set_input_files(image)
        expect(sb("scan-status")).to_contain_text("正在识别")
        if reopen:
            click("cancel")
            click("import")
        else:
            sb("source").fill("manual input")
        page.evaluate("text => finishDecode(text)", relay_link)
        expect(sb("source")).to_have_value("" if reopen else "manual input")
        expect(sb("scan-status")).to_be_hidden()
        click("cancel")
    page.evaluate("window.SBQR = originalQR")
    page.set_viewport_size({"width":320,"height":480})
    click("share")
    click("reveal")
    expect(sb("link")).to_be_visible()
    assert sb("link").bounding_box()["height"] >= 80
    assert sb("share-dialog").evaluate("d => d.scrollWidth <= d.clientWidth && d.clientHeight <= 480")
    sb("copy").scroll_into_view_if_needed()
    expect(sb("copy")).to_be_in_viewport()
    click("dismiss")
    page.set_viewport_size({"width":1100,"height":960})
    print("PASS image-only QR import, stale result cancellation and 320px sharing dialog")
    # The last node is removable only after stopping, and routing may be set without a node.
    back()
    post(action(first, "delete"), "delete", confirm=True)
    assert reads[-1]["active"] == 0 and reads[-1]["nodes"] == []
    expect(sb("empty")).to_be_visible()
    expect(sb("toggle")).to_be_disabled()
    click("route-tab")
    global_proxy.click()
    post("route-save", "routing")
    assert not reads[-1]["routing"]["enabled"]
    test_dns_providers(page, profile, post, calls)

    # A damaged profile must still expose the recovery action in the list
    # view, with the correct upstream status and without rewriting JFFS.
    original = profile.read_bytes()
    profile.write_bytes(b"bad data")
    status["core"] = dict(version="", latest="", state="waiting", error="", cached=False, progress=0)
    page.reload()
    expect(sb("core-open")).to_be_visible()
    click("core-open")
    expect(sb("core-note")).to_contain_text("无需停用代理")
    status["core"].update(state="failed",error="dns")
    poll()
    expect(sb("core-note")).to_contain_text("DNS 临时直连")
    click("core-close")
    expect(sb("message")).to_contain_text("DNS 已暂停")
    expect(sb("dns-value")).to_contain_text("暂停")
    expect(sb("toggle")).to_have_text("停用代理")
    assert int(sp.check_output([cli, "dns_mode"])) == -1
    post("toggle", "stop")
    expect(sb("message")).to_contain_text("已暂时恢复 DNS 直连")
    expect(sb("dns-value")).to_contain_text("直连")
    expect(sb("toggle")).to_be_disabled()
    assert int(sp.check_output([cli, "dns_mode"])) == 0 and profile.read_bytes() == b"bad data"
    status.pop("core")
    profile.write_bytes(original)
    print("PASS DNS overview, damaged profile recovery and temporary direct upstream without overwriting JFFS")

    # Exercise UI limits using a valid populated profile read through the native handler.
    catalog = json.loads(profile.read_bytes())
    codes = reads[-1]["regions"][:64]
    catalog.update(revision=catalog["revision"] + 32, active=1,
                   nodes=[dict(id=i, outbound=dict(type="socks", version="5", tag="x" * 64,
                          server=f"node{i}.example.net", server_port=443)) for i in range(1, 33)],
                   routing=dict(enabled=True, fallback=32,
                                rules=[dict(country=code, target=0) for code in codes]))
    profile.write_text(json.dumps(catalog))
    page.add_init_script("delete Intl.DisplayNames")
    page.set_viewport_size({"width": 320, "height": 640})
    page.reload()
    click("client-tab")
    expect(sb("nodes").locator(".sb-node")).to_have_count(32)
    # Work from the rendered subset. The firmware only runs one probe at a time.
    heights = [height(i) for i in (1, 2)]
    sb("node-batch-all").check()
    sb("search").fill("node2.")
    assert sb("nodes").locator("input:checked").count() == 1
    sb("search").fill("")
    row(1).locator(".sb-select-check").check()
    delayed = []
    count = len(calls)
    probes.extend([delayed.append, dict(ok=False, error="Connection test failed")])
    with page.expect_request(lambda r: r.method == "POST" and r.post_data_json["action"] == "test"):
        click("node-batch-test")
    expect(sb("node-batch-test")).to_have_text("停止测试")
    expect(sb("search")).to_be_disabled()
    assert len(calls) == count + 1 and [height(i) for i in (1,2)] == heights
    delayed[0].fulfill(json=dict(ok=True, latency_ms=12345))
    expect(sb("node-batch-test")).to_have_text("批量测试")
    expect(sb("search")).to_be_enabled()
    assert [call["id"] for call in calls[count:]] == [2,1]
    expect(row(1)).to_contain_text("失败")
    expect(row(2)).to_contain_text("12345 ms")
    assert [height(i) for i in (1,2)] == heights
    delayed.clear()
    probes.append(delayed.append)
    with page.expect_request(lambda r: r.method == "POST" and r.post_data_json["action"] == "test"):
        click("node-batch-test")
    click("node-batch-test")
    delayed[0].fulfill(json=dict(ok=True, latency_ms=31))
    expect(sb("node-batch-test")).to_have_text("批量测试")
    expect(sb("search")).to_be_enabled()
    assert len(calls) == count + 3
    click("node-batch-delete")
    expect(sb("message")).to_contain_text("切换")
    assert profile.read_bytes() and json.loads(profile.read_bytes()) == catalog
    sb("node-batch-all").check()
    sb("node-batch-all").uncheck()
    print("PASS filtered batch tests, sequential probes, cancellation and stable mobile row heights")

    # Retired protocols survive upgrades and can still be exported, but
    # cannot be selected when editing or importing another node.
    expect(action(1, "edit")).to_be_disabled()
    action(1, "share").click()
    click("reveal")
    expect(sb("code")).to_be_visible()
    assert sb("link").input_value().startswith("socks5://node1.example.net:443")
    click("dismiss")
    assert json.loads(profile.read_bytes()) == catalog
    expect(sb("new")).to_be_disabled()
    expect(sb("import-new")).to_be_disabled()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    click("route-tab")
    expect(countries).to_have_count(64)
    expect(sb("add-rule")).to_be_disabled()
    expect(countries.first.locator('option[value="CN"]')).to_contain_text("中国大陆")
    expect(sb("fallback")).to_have_value("32")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    sb("rules").locator("button").last.click()
    expect(sb("add-rule")).to_be_enabled()
    click("add-rule")
    expect(countries).to_have_count(64)
    expect(sb("add-rule")).to_be_disabled()
    assert not errors, errors
    print("PASS last-node deletion, empty-profile routing, 32 nodes and 64 rules at 320px without Intl.DisplayNames")

    click("route-reset")
    click("client-tab")
    for i in (2, 3, 32):
        row(i).locator(".sb-select-check").check()
    click("node-batch-delete")
    expect(sb("message")).to_contain_text("流量策略")
    row(32).locator(".sb-select-check").uncheck()
    click("node-batch-delete")
    click("decision-cancel")
    assert json.loads(profile.read_bytes()) == catalog
    assert post("node-batch-delete", "delete_many", confirm=True)["ids"] == [2, 3]
    expect(sb("nodes").locator(".sb-node")).to_have_count(30)
    expect(sb("node-batch-delete")).to_be_disabled()
    assert not errors, errors
    print("PASS atomic node removal, fixed target protection and cancel")


    page.clock.install()
    page.evaluate("""() => {
        Object.defineProperty(document, 'hidden', {value:true, configurable:true});
        document.dispatchEvent(new Event('visibilitychange'));
    }""")
    count = len(reads)
    page.clock.fast_forward(15000)
    assert len(reads) == count
    with page.expect_response("**/singbox.cgi"):
        page.evaluate("""() => {
            delete document.hidden;
            document.dispatchEvent(new Event('visibilitychange'));
        }""")
    assert len(reads) == count + 1
    assert not errors, errors
    print("PASS failure recovery, stop without profile, hidden-tab polling pause")
    page.close()


def run(editor_test=None, cli_source=None):
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as runner:
        chromium = runner.chromium.launch(executable_path=shutil.which("chromium"))
        test(chromium, Path(tmp), editor_test, cli_source)
        chromium.close()


if __name__ == "__main__":
    run()
