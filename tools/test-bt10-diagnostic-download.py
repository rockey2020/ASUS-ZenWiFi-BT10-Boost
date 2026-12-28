"""Offline Chromium check of the wireless diagnostics tab and bundled jQuery. Optional argument: staged www."""
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

from playwright.sync_api import expect, sync_playwright


WWW = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "asuswrt/release/src/router/www"
PAGE = "/Main_WirelessDiag_Content.asp"
OTHER = "02:11:22:33:44:BB"
ORIGIN = "https://bt10.invalid:8443"
ORIGIN_HTTP = "http://bt10.invalid"
NODE = "02:11:22:33:44:AA"
JOB = "0123456789abcdef" * 2
REPORT = f"诊断记录\nMAC={NODE} AID=42\n<em>plain text</em>\n"
DIAG_START_RE = re.compile(re.escape(urlencode(dict(node=NODE))) + r"&req=([0-9a-f]{32})$")


def assert_diag_start_body(post_data):
    match = DIAG_START_RE.fullmatch(post_data or "")
    assert match, f"Expected node=...&req=<32hex>, got: {post_data!r}"
    return match.group(1)


def fulfill_static(req, origin, endpoint, lang):
    r = req.request
    path = urlsplit(r.url).path
    assert r.url.startswith(origin + "/")
    if r.url == endpoint:
        req.fulfill(content_type="text/html", body=(WWW / PAGE[1:]).read_text())
        return True
    if path in ("/js/jquery.js", "/js/bt10-wireless-diag.js"):
        req.fulfill(content_type="text/javascript", body=(WWW / path[1:]).read_bytes())
        return True
    if path in ("/index_style.css", "/form_style.css"):
        req.fulfill(content_type="text/css", body=(WWW / path[1:]).read_bytes())
        return True
    if path == "/state.js":
        req.fulfill(content_type="text/javascript", body=f"""
            var based_modelid="BT10", ui_lang="{lang}", re_mode="0";
            function isSwMode(m){{return m==="RT";}}
            function show_menu(){{ $("#tabMenu").parent().children().wrapAll("<div></div>"); }}
            function unload_body(){{}}
        """)
        return True
    if path in ("/popup.js", "/validator.js", "/general.js", "/help.js", "/js/httpApi.js"):
        req.fulfill(content_type="text/javascript", body="")
        return True
    if path.startswith(("/images/", "/fonts/")):
        req.fulfill(status=204)
        return True
    return False


def scenario(browser, lang, quick):
    context = browser.new_context(accept_downloads=True, viewport=dict(width=360 if quick else 1280, height=800))
    endpoint = ORIGIN + PAGE + ("?noWrapper" if quick else "")
    initial = endpoint + ("#node=" + quote(NODE) if quick else "")
    page = context.new_page()
    errors, calls, probes, req_tokens = [], [], [], []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def route(req):
        if fulfill_static(req, ORIGIN, endpoint, lang):
            return
        r = req.request
        if r.url.startswith(ORIGIN + "/appGet.cgi?hook=get_cfg_clientlist()"):
            rows = [dict(mac=NODE.lower(), online="1", ui_model_name="BT10"),
                    dict(mac=OTHER, online=1, model_name="<img>")]
            return req.fulfill(json=dict(get_cfg_clientlist=[
                dict(mac="02:11:22:33:44:00", online="1"),
                dict(mac="02:11:22:33:44:01", online="0"),
                *(rows[::-1] if quick else rows)]))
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
        assert r.headers["origin"] == ORIGIN and r.headers["referer"] == endpoint
        assert r.headers["content-type"].startswith("application/x-www-form-urlencoded")
        if status:
            assert r.post_data == urlencode(dict(node=NODE, job=JOB))
        else:
            req_tokens.append(assert_diag_start_body(r.post_data))
        calls.append(status)
        if not status:
            assert not probes if quick else probes[:3] == ["start", "running", "done"]
            return req.fulfill(json=dict(ok=True, job=JOB))
        if len(calls) == 2:
            return req.fulfill(json=dict(ok=False, error="unavailable"))
        result = dict(ok=True, job=JOB, node=NODE, state="running", rounds=1)
        if len(calls) > 3:
            result.update(state="partial" if quick else "done", rounds=2 if quick else 3, report=REPORT,
                          peer_state="unavailable" if quick else "done")
        return req.fulfill(json=result)

    context.route("**/*", route)
    page.goto(initial)
    picker = page.locator("#wd-node")
    expect(picker).to_have_value(NODE)
    expect(picker.locator("option")).to_have_count(2)
    assert not page.locator("#wd img").count()
    assert page.url == endpoint
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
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
        with page.expect_download(timeout=20000) as result:
            trigger.click(timeout=6000)
        download = result.value
        suffix = "-partial" if quick else ""
        assert re.fullmatch(r"BT10-diagnostics-\d+" + suffix + r"\.txt", download.suggested_filename)
        assert download.path().read_bytes() == REPORT.encode()
    assert calls == [False, True, True, True] and len(req_tokens) == 1 and not errors, (calls, req_tokens, errors)
    if not quick:
        expect(page.locator("body")).to_contain_text(
            "本次接入与回程短测已完成" if cn else "New access and backhaul test complete")
    expect(page.locator("#wd-status")).to_contain_text("No node data" if quick else "主路由和节点均已完成采集")
    expect(page.locator("body")).not_to_contain_text("AID=42")
    url = again.get_attribute("href")
    assert url.startswith("blob:")
    picker.select_option(value=OTHER)
    expect(again).to_have_count(0)
    assert not page.evaluate("url => fetch(url).then(() => true, () => false)", url)
    context.close()


def crime_scene_replay(browser):
    """Exact crime_scene_backhaul.json replay: +43s late done snapshot + POST /bt10_diag.cgi retry with identical &req=."""
    context = browser.new_context(accept_downloads=True, viewport=dict(width=1280, height=800))
    endpoint = ORIGIN + PAGE
    page = context.new_page()
    errors, probe_stage, start_bodies, status_calls = [], [], [], []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def route(req):
        if fulfill_static(req, ORIGIN, endpoint, "CN"):
            return
        r = req.request
        if r.url.startswith(ORIGIN + "/appGet.cgi?hook=get_cfg_clientlist()"):
            return req.fulfill(json=dict(get_cfg_clientlist=[
                dict(mac="02:11:22:33:44:00", online="1"),
                dict(mac=NODE, online="1", ui_model_name="BT10"),
            ]))
        if r.url.startswith(ORIGIN + "/bt10_backhaul.cgi?"):
            if not probe_stage:
                return req.fulfill(json=dict(
                    uptime=12188, configured=True,
                    probe=dict(mac=NODE, running=0, start_uptime=11000, uptime=11120,
                               sent=120, received=120, history=[2.0]*120)))
            if len(probe_stage) == 1:
                probe_stage.append("running")
                return req.fulfill(json=dict(
                    uptime=12192, configured=True,
                    probe=dict(mac=NODE, running=1, start_uptime=12188, uptime=12192,
                               sent=4, received=4, history=[1.5]*4)))
            probe_stage.append("done_43s_late")
            return req.fulfill(json=dict(
                uptime=12355, configured=True,
                probe=dict(
                    mac=NODE, running=0, start_uptime=12188, uptime=12312,
                    sent=120, received=120, history=[1.8]*120,
                    access=dict(reason="done", sent=120, tx_sent=62, skipped=58, received=60,
                                history=[2.4]*60 + [None]*60))))
        if r.url == ORIGIN + "/bt10_probe.cgi":
            assert r.method == "POST" and r.post_data == urlencode(dict(node=NODE))
            probe_stage.append("start")
            return req.fulfill(json=dict(ok=True))
        if r.url == ORIGIN + "/bt10_diag.cgi":
            assert_diag_start_body(r.post_data)
            start_bodies.append(r.post_data)
            if len(start_bodies) == 1:
                return req.abort("timedout")
            assert start_bodies[0] == start_bodies[1], f"Idempotent req changed: {start_bodies}"
            return req.fulfill(json=dict(ok=True, job=JOB))
        if r.url == ORIGIN + "/bt10_diag_status.cgi":
            assert r.post_data == urlencode(dict(node=NODE, job=JOB))
            status_calls.append(1)
            return req.fulfill(json=dict(ok=True, job=JOB, node=NODE, state="done", rounds=3,
                                         peer_state="done", report=REPORT))
        errors.append(r.url)
        return req.abort()

    context.route("**/*", route)
    page.goto(endpoint)
    start = page.get_by_role("button", name="一键采集并导出诊断")
    with page.expect_download(timeout=20000) as result:
        start.click(timeout=6000)
    download = result.value
    assert re.fullmatch(r"BT10-diagnostics-\d+\.txt", download.suggested_filename), download.suggested_filename
    assert download.path().read_bytes() == REPORT.encode()
    assert len(start_bodies) == 2 and start_bodies[0] == start_bodies[1], start_bodies
    assert probe_stage == ["start", "running", "done_43s_late"], probe_stage
    assert len(status_calls) == 1 and not errors, (status_calls, errors)
    expect(page.locator("#wd-probe")).to_contain_text("本次接入与回程短测已完成")
    expect(page.locator("#wd-status")).to_contain_text("主路由和节点均已完成采集")
    context.close()


def background_tab_and_tail_slip(browser):
    """Background tab freeze (> TEST_RUN_MS & > COLLECT_MS) + missed running=1 + tail slip 138s + visibilitychange finalCheck rescue."""
    context = browser.new_context(accept_downloads=True, viewport=dict(width=1280, height=800))
    endpoint = ORIGIN + PAGE
    page = context.new_page()
    page.add_init_script("""
        (() => {
            let offset = 0;
            let hidden = false;
            const origNow = Date.now.bind(Date);
            Date.now = () => origNow() + offset;
            Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
            window.__bt10Sim = {
                hide() {
                    hidden = true;
                    document.dispatchEvent(new Event("visibilitychange"));
                },
                jumpAndShow(ms) {
                    offset += ms;
                    hidden = false;
                    document.dispatchEvent(new Event("visibilitychange"));
                }
            };
        })();
    """)
    errors, backhaul_calls, status_calls = [], [], []
    probe_started = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def route(req):
        if fulfill_static(req, ORIGIN, endpoint, "CN"):
            return
        r = req.request
        if r.url.startswith(ORIGIN + "/appGet.cgi?hook=get_cfg_clientlist()"):
            return req.fulfill(json=dict(get_cfg_clientlist=[
                dict(mac="02:11:22:33:44:00", online="1"),
                dict(mac=NODE, online="1", ui_model_name="BT10"),
            ]))
        if r.url.startswith(ORIGIN + "/bt10_backhaul.cgi?"):
            backhaul_calls.append(len(backhaul_calls) + 1)
            # Call 1 (pre-check) & Call 2 (immediate poll before background freeze): old completed snapshot
            if len(backhaul_calls) <= 2:
                return req.fulfill(json=dict(
                    uptime=1000, configured=True,
                    probe=dict(mac=NODE, running=0, start_uptime=800, uptime=920,
                               sent=120, received=120, history=[2.0]*120)))
            # Call 3 (after background freeze + visibilitychange finalCheck):
            # completely missed running=1, tail slip 138s (1138 - 1000), 62s after completion!
            return req.fulfill(json=dict(
                uptime=1200, configured=True,
                probe=dict(mac=NODE, running=0, start_uptime=1000, uptime=1138,
                           sent=120, received=120, history=[1.9]*120,
                           access=dict(reason="done", sent=120, received=120, history=[2.1]*120))))
        if r.url == ORIGIN + "/bt10_probe.cgi":
            assert r.method == "POST" and r.post_data == urlencode(dict(node=NODE))
            probe_started.append(1)
            return req.fulfill(json=dict(ok=True))
        if r.url == ORIGIN + "/bt10_diag.cgi":
            assert_diag_start_body(r.post_data)
            return req.fulfill(json=dict(ok=True, job=JOB))
        if r.url == ORIGIN + "/bt10_diag_status.cgi":
            assert r.post_data == urlencode(dict(node=NODE, job=JOB))
            status_calls.append(len(status_calls) + 1)
            if len(status_calls) == 1:
                return req.fulfill(json=dict(ok=True, job=JOB, node=NODE, state="running", rounds=2))
            return req.fulfill(json=dict(ok=True, job=JOB, node=NODE, state="done", rounds=3,
                                         peer_state="done", report=REPORT))
        errors.append(r.url)
        return req.abort()

    context.route("**/*", route)
    page.goto(endpoint)
    start = page.get_by_role("button", name="一键采集并导出诊断")
    # Wait until initial pre-check + POST /bt10_probe.cgi + 1st poll have all completed and timer is waiting
    with page.expect_response(lambda res: "/bt10_backhaul.cgi" in res.url and len(backhaul_calls) == 2, timeout=6000):
        start.click(timeout=6000)
    expect(page.locator("#wd-status")).to_contain_text("等待新短测开始")
    # Simulate background tab freeze for 160s (> TEST_START_MS & > TEST_RUN_MS), then wake via visibilitychange
    page.evaluate("window.__bt10Sim.hide()")
    page.evaluate("window.__bt10Sim.jumpAndShow(160000)")

    # Should immediately rescue the completed 138s test and reach collect() round 2 / 3
    expect(page.locator("#wd-probe")).to_contain_text("本次接入与回程短测已完成", timeout=10000)
    expect(page.locator("#wd-status")).to_contain_text("2 / 3", timeout=10000)

    # Now simulate background tab freeze for 85s (> COLLECT_MS=75s), then wake via visibilitychange -> finalCheck download!
    page.evaluate("window.__bt10Sim.hide()")
    with page.expect_download(timeout=10000) as result:
        page.evaluate("window.__bt10Sim.jumpAndShow(85000)")
    download = result.value
    assert re.fullmatch(r"BT10-diagnostics-\d+\.txt", download.suggested_filename), download.suggested_filename
    assert download.path().read_bytes() == REPORT.encode()
    assert len(probe_started) == 1 and len(backhaul_calls) == 3 and len(status_calls) == 2 and not errors
    expect(page.locator("#wd-status")).to_contain_text("主路由和节点均已完成采集")
    expect(page.locator("body")).not_to_contain_text("短测超时")
    expect(page.locator("body")).not_to_contain_text("采集超时")
    context.close()


def status_resilience_and_http_nonce(browser):
    """Plain HTTP fallback nonce (without crypto.getRandomValues), 5 status failures + 6th done, and immediate stop on busy."""
    context = browser.new_context(accept_downloads=True, viewport=dict(width=1280, height=800))
    endpoint = ORIGIN_HTTP + PAGE
    page = context.new_page()
    page.add_init_script("""
        Object.defineProperty(window, "crypto", { configurable: true, value: {} });
    """)
    errors, start_tokens, status_calls = [], [], []
    run_count = [0]
    page.on("pageerror", lambda error: errors.append(str(error)))

    def route(req):
        if fulfill_static(req, ORIGIN_HTTP, endpoint, "EN"):
            return
        r = req.request
        if r.url.startswith(ORIGIN_HTTP + "/appGet.cgi?hook=get_cfg_clientlist()"):
            return req.fulfill(json=dict(get_cfg_clientlist=[
                dict(mac="02:11:22:33:44:00", online="1"),
                dict(mac=NODE, online="1", ui_model_name="BT10"),
            ]))
        if r.url == ORIGIN_HTTP + "/bt10_diag.cgi":
            tok = assert_diag_start_body(r.post_data)
            start_tokens.append(tok)
            run_count[0] += 1
            if run_count[0] == 1:
                return req.fulfill(json=dict(ok=True, job=JOB))
            return req.fulfill(json=dict(ok=False, error="busy"))
        if r.url == ORIGIN_HTTP + "/bt10_diag_status.cgi":
            assert r.post_data == urlencode(dict(node=NODE, job=JOB))
            status_calls.append(len(status_calls) + 1)
            n = len(status_calls)
            if n in (1, 3, 5):
                return req.fulfill(json=dict(ok=False, error="unavailable"))
            if n in (2, 4):
                return req.abort("failed")
            return req.fulfill(json=dict(ok=True, job=JOB, node=NODE, state="done", rounds=3,
                                         peer_state="done", report=REPORT))
        errors.append(r.url)
        return req.abort()

    context.route("**/*", route)
    page.goto(endpoint)
    fresh = page.get_by_role("checkbox", name=re.compile("120"))
    fresh.uncheck()
    start = page.get_by_role("button", name="Collect and export diagnostics")
    with page.expect_download(timeout=20000) as result:
        start.click(timeout=6000)
    download = result.value
    assert re.fullmatch(r"BT10-diagnostics-\d+\.txt", download.suggested_filename), download.suggested_filename
    assert download.path().read_bytes() == REPORT.encode()
    assert len(status_calls) == 6 and len(start_tokens) == 1 and not errors, (status_calls, start_tokens, errors)
    expect(page.locator("#wd-status")).to_contain_text("Main router and node collection complete.")

    # Second run returns busy -> stops immediately with no retry
    start.click(timeout=6000)
    expect(page.locator("#wd-status")).to_contain_text("Another collection is running")
    expect(start).to_be_enabled()
    assert len(start_tokens) == 2 and start_tokens[0] != start_tokens[1] and not errors
    context.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        scenario(browser, "CN", False)
        scenario(browser, "EN", True)
        crime_scene_replay(browser)
        background_tab_and_tail_slip(browser)
        status_resilience_and_http_nonce(browser)
        browser.close()
    print("PASS Chromium desktop default, mobile preselection, quick mode, crime scene replay, background tab finalCheck rescue, 138s tail slip, HTTP fallback nonce, 5-failure status recovery, busy fast-stop, exact POST forms, UTF-8 downloads and revocation:", WWW)
