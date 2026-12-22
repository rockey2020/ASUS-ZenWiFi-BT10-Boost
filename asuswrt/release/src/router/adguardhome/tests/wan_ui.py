#!/usr/bin/env python3
"""Exercise the BT10 WAN controls in Chromium, with an isolated, mocked router API.

Pass a staged www directory to test the ASUS-processed page and script.
"""
import json
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

SOURCE = Path(__file__).resolve().parents[2] / "www"
WWW = Path(sys.argv[1]) if len(sys.argv) > 1 else SOURCE
ASP = "/Advanced_WAN_Content.asp"
CGI = "/adguardhome.cgi"


def fixture(language, enabled):
    # Keep the actual ASUS forms and BT10 initialization block. Substitute only the
    # server-side tags and the unrelated device initialization and online services.
    html = (WWW / ASP[1:]).read_text()
    init = re.search(r'if\(bt10AdGuardHome\)\{.*?\n\s*\}\s*else\s*updatDNSListOnline\(\);', html, re.S)[0]
    html = re.sub(r'<%.*?%>|<#.*?#>', '0', html, flags=re.S)
    html = re.sub(r'<script\b[^>]*>.*?</script>|\s(?:onload|onunload)="[^"]*"',
                  '', html, flags=re.S | re.I)
    return html.replace("</body>", f"""<script src="/js/jquery.js"></script>
        <script>var ui_lang = "{language}", bt10AdGuardHome = {json.dumps(enabled)};
        function updatDNSListOnline() {{window.stockDNS = true;}}
        {init}
        </script></body>""")


def scenario(browser, host, language, enabled=True, recovery=False):
    origin = f"https://{host}:8443"
    panel = f"http://{host}:17300/"
    context = browser.new_context()
    requests, errors = [], []
    state = dict(ok=True, username="admin", default_password=True)
    reads = ["GET"] * (3 if recovery else 1)
    password = " 测试密码 +&%=! "

    def route(handler):
        request = handler.request
        url = request.url
        if url == origin + ASP:
            return handler.fulfill(content_type="text/html", body=fixture(language, enabled))
        if url == panel:
            assert "referer" not in request.headers
            return handler.fulfill(content_type="text/html", body="<title>AGH login</title>")
        path = urlsplit(url).path
        if url == origin + CGI:
            headers = request.headers
            assert headers["x-bt10-adguard"] == "1"
            assert headers["referer"] == origin + ASP
            requests.append(request.method)
            if request.method == "POST":
                assert headers["content-type"] == "application/json"
                payload = json.loads(request.post_data)
                assert payload == dict(username="dns.admin-01", password=password)
                assert requests == reads + ["POST"]
                state.update(username=payload["username"], default_password=False)
            else:
                assert request.method == "GET" and not request.post_data
                if recovery and len(requests) <= 3:
                    if len(requests) == 1:
                        return handler.abort()
                    return handler.fulfill(status=403 if len(requests) == 2 else 200,
                                           json=dict(ok=False, error="Cannot read credentials from JFFS"))
            return handler.fulfill(json=state)
        if path in ("/js/jquery.js", "/js/bt10-adguard.js", "/index_style.css", "/form_style.css"):
            asset = WWW / path[1:]
            return handler.fulfill(path=asset if asset.is_file() else SOURCE / path[1:])
        if request.method != "GET":
            errors.append("Unexpected form submission")
        handler.abort()

    context.route("**/*", route)
    page = context.new_page()
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.set_default_timeout(5000)
    page.goto(origin + ASP)
    if not enabled:
        expect(page.locator("#agh-panel")).to_be_hidden()
        assert page.evaluate("window.stockDNS") and not requests and not errors
        context.close()
        return

    expect(page.locator("#DNSsetting")).to_be_hidden()
    if recovery:
        for _ in range(2):
            expect(page.locator("#agh-edit")).to_have_text("Retry")
            expect(page.locator("#agh-editor")).to_be_hidden()
            expect(page.locator("#agh-status")).not_to_contain_text("JFFS")
            page.click("#agh-edit")
        expect(page.locator("#agh-edit")).to_have_text("Reset login")
        expect(page.locator("#agh-status")).to_contain_text("JFFS")
    else:
        expect(page.locator("#agh-risk")).to_contain_text("admin")
        expect(page.locator("#agh-edit")).to_have_text("修改账号和密码" if language == "CN" else "Change login")
    assert requests == reads
    with context.expect_page() as opened:
        page.click("#agh-open")
    tab = opened.value
    tab.wait_for_load_state()
    assert tab.url == panel and tab.evaluate("window.opener === null")
    tab.close()
    page.click("#agh-edit")
    expect(page.locator("#agh-name")).to_have_value("" if recovery else "admin")
    expect(page.locator("#agh-pass")).to_have_value("")
    page.fill("#agh-pass", "discard")
    page.click("#agh-cancel")
    expect(page.locator("#agh-pass")).to_have_value("")
    page.click("#agh-edit")
    page.fill("#agh-name", "bad user")
    page.fill("#agh-pass", "a")
    page.fill("#agh-repeat", "a")
    page.click("#agh-save")
    expect(page.locator("#agh-name")).to_be_focused()
    page.fill("#agh-name", "dns.admin-01")
    for invalid in ("   ", "　 ", "字" * 25):
        page.fill("#agh-pass", invalid)
        page.fill("#agh-repeat", invalid)
        page.click("#agh-save")
        expect(page.locator("#agh-pass")).to_be_focused()
    page.fill("#agh-pass", password)
    page.click("#agh-save")
    expect(page.locator("#agh-repeat")).to_be_focused()
    page.fill("#agh-repeat", password)
    assert requests == reads
    assert page.evaluate("""() => {
        const fields = new FormData(document.form);
        return fields.has('wan_proto') && !fields.has('wan_dns1_x') &&
            Array.from(document.querySelectorAll('#agh-editor input')).every(input =>
                input.form.id === 'agh-account' && !Array.from(fields.values()).includes(input.value));
    }""")
    page.press("#agh-repeat", "Enter")
    expect(page.locator("#agh-status")).to_contain_text("已保存" if language == "CN" else "Saved")
    expect(page.locator("#agh-pass")).to_have_value("")
    expect(page.locator("#agh-repeat")).to_have_value("")
    expect(page.locator("#agh-risk")).not_to_contain_text("admin")
    page.reload()
    page.click("#agh-edit")
    expect(page.locator("#agh-name")).to_have_value("dns.admin-01")
    expect(page.locator("#agh-pass")).to_have_value("")
    assert requests == reads + ["POST", "GET"] and not errors, errors
    context.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        scenario(browser, "192.168.123.1", "CN")
        scenario(browser, "[2001:db8::1]", "EN")
        scenario(browser, "router.example", "EN", recovery=True)
        scenario(browser, "router.example", "CN", enabled=False)
        browser.close()
    print("PASS BT10 WAN AdGuard link, login editing and recovery, form isolation, IPv4/IPv6, CN/EN and OEM control")
