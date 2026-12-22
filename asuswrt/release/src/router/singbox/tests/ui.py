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
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

HERE = Path(__file__).resolve().parent
WWW = HERE.parents[1] / "www"
ROOT = Path(sys.argv[2]).resolve(strict=True) if len(sys.argv) > 2 else WWW
EXE = Path(sys.argv[1]).resolve(strict=True)
SOURCE = "http://router.asus.com/Advanced_SingBox.asp"
SHELL = """
function unload_body() {}
const isSupport = () => false, isSwMode = mode => mode === 'RT', odmpid = '', usb_index = -1;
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


def test(browser, root):
    (root / "var/run").mkdir(parents=True)
    (root / "jffs").mkdir()
    cli = root / "cli"
    sp.run(["cc", "-std=gnu99", f'-DSB_ROOT="{root}"', f'-DSB_BINARY="{EXE}"',
            HERE / "config.c", HERE.parent / "config.c", "-o", cli, *json_flags(root)], check=True)
    profile = root / "jffs/bt10-singbox/profile.json"
    menu = (ROOT / "require/modules/menuTree.js").read_text()
    page = browser.new_page(viewport={"width": 1100, "height": 960})
    page.set_default_timeout(4500)
    calls, errors, reads, status = [], [], [], {}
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
            event, output = sp.check_output([cli, req.post_data or "get"], text=True).split("\n", 1)
            response = json.loads(output)
            if req.method == "GET":
                reads.append(response)
                response.update(status)
                assert event == "0"
                for key in ("password", "uuid"):
                    assert (response["outbound"] or {}).get(key, MASK) == MASK
            route.fulfill(json=response)
        elif path == "Advanced_SingBox.asp":
            html = re.sub(r"<%.*?%>", "", (ROOT / path).read_text())
            route.fulfill(body=html, content_type="text/html; charset=utf-8")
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
    expect(page.locator("#tabMenu")).to_have_text("sing-box")
    assert not page.evaluate("""() => {
        based_modelid = "other";
        const tabs = factory().list.find(item => item.index === "menu_VPN").tab;
        based_modelid = "BT10";
        return tabs.some(t => t.url === "Advanced_SingBox.asp");
    }""")
    expect(sb("toggle")).to_be_disabled()
    print("PASS BT10-only VPN tab and initial state")

    def load(source, valid=True):
        click("import")
        sb("source").fill(source)
        page.locator("#sb-import-form [type=submit]").click()
        if not valid:
            expect(sb("import-error")).to_be_visible()
            click("cancel")
        expect(sb("dialog")).not_to_be_visible()
        expect(sb("source")).to_have_value("")

    def post(button, action=None, error=False):
        with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/singbox.cgi")) as result:
            click(button)
        answer = result.value.json()
        assert answer["ok"] != error, (answer,calls[-1])
        expect(sb("edit")).to_be_enabled()
        assert calls[-1]["action"] == (action or button)
        return calls[-1]

    for bad in ('{"dns":{}}', '{"type":"http","server":"example.net","server_port":443,"dns":{}}',
                "trojan://pass@a.example:443?allowInsecure=1", "ss://invalid",
                f"vless://{UUID}@a.example:8443?type=grpc", "https://example.net/subscription"):
        load(bad, False)
    vm = dict(add="example.net", port=443, id=UUID, aid=0, tls="tls", net="ws", path="/ws", host="example.net")
    samples = {
        "socks": json.dumps(dict(type="socks", server="example.net", server_port=1080)),
        "http": json.dumps(dict(type="http", server="example.net", server_port=443, tls=dict(enabled=True))),
        "vmess": "vmess://" + encoded(json.dumps(vm)),
        "shadowsocks": "ss://" + encoded("aes-256-gcm:example") + "@example.net:443#东京%2001",
        "hysteria2": "hy2://example@example.net:443?sni=example.net",
        "trojan": "trojan://example@[2001:db8::1]:443?sni=example.net",
        "vless": f"vless://{UUID}@example.net:443?type=ws&security=tls&sni=example.net&path=%2Fvpn&host=example.net"
    }
    public_key = base64.urlsafe_b64encode(bytes(range(1, 33))).decode().rstrip("=")
    load(f"vless://{UUID}@example.net:443?type=tcp&security=reality&sni=example.net"
         f"&flow=xtls-rprx-vision&fp=chrome&pbk={public_key}&sid=01234567")
    reality = post("check")["outbound"]
    assert reality["flow"] == "xtls-rprx-vision"
    assert reality["tls"]["reality"] == dict(enabled=True, public_key=public_key, short_id="01234567")
    for protocol, source in samples.items():
        load(source)
        expect(sb("type")).to_have_value(protocol)
        assert post("check")["outbound"]["type"] == protocol
        expect(sb("message")).to_contain_text("配置检查通过")
        assert not profile.exists()
    print("PASS seven protocol imports, native sing-box check, rejected unsafe/unsupported inputs")
    sb("enable").check()
    sb("port").fill("17300")
    count = len(calls)
    click("check")
    expect(sb("message")).to_contain_text("保留")
    assert len(calls) == count
    sb("port").fill("8443")
    post("check", error=True)
    expect(sb("message")).to_contain_text("管理")
    sb("port").fill("7890")
    assert post("save")["mode"] == "mixed"
    expect(sb("secret")).to_have_value("")
    assert json.loads(profile.read_bytes())["outbound"]["uuid"] == UUID
    for name in ["sni", "host", "path", "server", "server-port"]:
        sb(name).fill("6553" if name == "server-port" else "other.net")
        expect(sb("reenter")).to_be_visible()
        count = len(calls)
        click("check")
        assert len(calls) == count
        click("reset")
        expect(sb("reenter")).not_to_be_visible()
    sb("sni").fill("other.net")
    sb("secret").fill(UUID)
    assert post("save")["outbound"]["tls"]["server_name"] == "other.net"
    for mode in ["transparent", "both"]:
        page.locator(f'input[value="{mode}"] + span').click()
        body = post("save")
        assert body["mode"] == mode and body["outbound"]["uuid"] == MASK
        assert json.loads(profile.read_bytes())["outbound"]["uuid"] == UUID
        assert sb("port").is_visible() == (mode == "both")
    assert post("toggle", "stop") == {"action":"stop"}
    expect(sb("state")).to_have_text("已停用")
    assert post("toggle", "start") == {"action":"start"}
    print("PASS mode selection, port conflicts, saved UUID reuse, TLS/WS/endpoint re-entry, service control")
    load(samples["shadowsocks"])
    sb("tag").fill('<img src=x onerror="window.xss=1">')
    post("save")
    expect(sb("active")).to_contain_text("<img")
    assert not page.evaluate("window.xss")
    sb("tag").fill("东京 01")
    assert post("save")["outbound"]["password"] == MASK
    assert json.loads(profile.read_bytes())["outbound"]["password"] == "example"
    # Emulate state.js browser_compatibility() without its desktop banner.
    page.evaluate("""() => {
        const td = document.querySelector('#tabMenu').parentElement;
        const wrap = document.createElement('div');
        wrap.style.marginTop = '-140px';
        wrap.append(...td.childNodes);
        td.append(wrap);
    }""")
    for width in (320, 390, 720, 998, 1100):
        page.set_viewport_size({"width": width, "height": 840})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        expect(sb("save")).to_be_visible()
        if width < 998:
            page.evaluate('scrollTo(0, 0)')
            assert page.locator(".sb-mobile").bounding_box()["y"] >= 0
            expect(sb("state")).to_be_in_viewport()
    page.evaluate("document.querySelector('#tabMenu').parentElement.style.marginTop = ''")
    assert not errors, errors
    print("PASS literal tag rendering, password masking and responsive widths")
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


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as runner:
        chromium = runner.chromium.launch(executable_path=shutil.which("chromium"))
        test(chromium, Path(tmp))
        chromium.close()
