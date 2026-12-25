"""Offline Chromium check of the AiMesh panel and bundled jQuery. Optional argument: staged www."""
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import urlencode

from playwright.sync_api import expect, sync_playwright


WWW = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "asuswrt/release/src/router/www"
SOURCE = (WWW / "aimesh/aimesh_topology.html").read_text()
PANEL = SOURCE.split("// BT10_BACKHAUL_BEGIN", 1)[1].split("// BT10_BACKHAUL_END", 1)[0]
ORIGIN = "https://bt10.invalid:8443"
NODE = "02:11:22:33:44:AA"
JOB = "0123456789abcdef" * 2
REPORT = f"诊断记录\nMAC={NODE} AID=42\n<em>plain text</em>\n"


def scenario(browser, lang, quick):
    context = browser.new_context(accept_downloads=True)
    page = context.new_page()
    errors, calls, probes = [], [], []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def route(req):
        r = req.request
        if r.url == ORIGIN + "/":
            return req.fulfill(content_type="text/html", body=(
                '<meta charset="utf-8"><div id="network_block"><div class="backhaul_info"></div></div>'))
        if r.url.startswith(ORIGIN + "/bt10_backhaul.cgi?"):
            sample = dict(uptime=1000, configured=True, probe=None)
            if probes:
                active = len(probes) == 1
                # Simulate router uptime without waiting two real minutes.
                sample["uptime"] = 1001 if active else 1121
                sample["probe"] = dict(mac=NODE, running=int(active), start_uptime=1000,
                                       uptime=sample["uptime"], received=0 if active else 120,
                                       sent=0 if active else 120, history=[] if active else [3]*120,
                                       access=dict(reason="running" if active else "done",
                                                   sent=120, received=120, history=[4]*120))
                probes.append("running" if active else "done")
            return req.fulfill(json=sample)
        if r.url == ORIGIN + "/bt10_probe.cgi":
            assert r.method == "POST" and r.post_data == urlencode(dict(node=NODE))
            assert not quick and not probes
            probes.append("start")
            return req.fulfill(json=dict(ok=True))
        if r.url not in (ORIGIN + "/bt10_diag.cgi", ORIGIN + "/bt10_diag_status.cgi"):
            errors.append(r.url)
            return req.abort()
        status = r.url.endswith("_status.cgi")
        assert r.method == "POST"
        assert r.headers["origin"] == ORIGIN and r.headers["referer"] == ORIGIN + "/"
        assert r.headers["content-type"].startswith("application/x-www-form-urlencoded")
        assert r.post_data == urlencode(dict(node=NODE, job=JOB) if status else dict(node=NODE))
        calls.append(status)
        if not status:
            assert not probes if quick else probes[:3] == ["start", "running", "done"]
            return req.fulfill(json=dict(ok=True, job=JOB))
        if len(calls) == 2:
            return req.fulfill(json=dict(ok=False, error="unavailable"))
        result = dict(ok=True, job=JOB, node=NODE, state="running", rounds=1)
        if len(calls) > 3:
            result.update(state="partial" if quick else "done", rounds=2 if quick else 3, report=REPORT)
        return req.fulfill(json=result)

    context.route("**/*", route)
    page.goto(ORIGIN + "/")
    page.add_script_tag(path=str(WWW / "js/jquery.js"))
    page.add_script_tag(content=f"""
        var based_modelid="BT10", ui_lang="{lang}", current_click_tab="network",
            cap_mac="02:11:22:33:44:00", current_click_mac="{NODE}";
        var aimesh_data={{cfg_clientlist:[{{mac:current_click_mac,online:1,re_path:512}}]}};
        function handle_re_path(v){{ return v; }}
        {PANEL}
        bt10Backhaul.select("network");
    """)
    cn = lang == "CN"
    start = page.get_by_role("button", name="一键采集并导出诊断" if cn else "Collect and export diagnostics")
    again = page.get_by_role("link", name="重新下载报告" if cn else "Download again")
    fresh = page.get_by_role("checkbox", name=re.compile("120"))
    expect(fresh).to_be_checked()
    expect(page.locator("body")).to_contain_text("约 2 分 10 秒" if cn else "about 2 min 10 s")
    if quick:
        fresh.uncheck()
    expect(page.locator("body")).to_contain_text("原始 MAC 和 AID" if cn else "raw MAC addresses and AIDs")
    for trigger in (start, again):
        with page.expect_download(timeout=12000) as result:
            trigger.click(timeout=3000)
        download = result.value
        suffix = "-partial" if quick else ""
        assert re.fullmatch(r"BT10-diagnostics-\d+" + suffix + r"\.txt", download.suggested_filename)
        assert download.path().read_bytes() == REPORT.encode()
    assert calls == [False, True, True, True] and not errors, (calls, errors)
    if not quick:
        expect(page.locator("body")).to_contain_text(
            "本次接入与回程短测已完成" if cn else "New access and backhaul test complete")
    expect(page.locator("body")).not_to_contain_text("AID=42")
    url = again.get_attribute("href")
    assert url.startswith("blob:")
    page.evaluate("bt10Backhaul.close()")
    expect(again).to_have_count(0)
    assert not page.evaluate("url => fetch(url).then(() => true, () => false)", url)
    context.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        scenario(browser, "CN", False)
        scenario(browser, "EN", True)
        browser.close()
    print("PASS Chromium default test, quick mode, exact POST forms, status retry, UTF-8 downloads and revocation:", WWW)
