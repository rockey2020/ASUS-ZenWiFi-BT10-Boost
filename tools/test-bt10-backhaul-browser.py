"""Offline Chromium verification of the AiMesh backhaul summary card and detail modal.

Optional argument: path to staged/extracted www directory (defaults to repo www).
Covers CN + EN, desktop (1280x800) + mobile (390x844), compact sidebar height &
zero overflow, centered modal open/Esc/backdrop/close-button, polling in-place
refresh without flicker or scroll/details reset, and navigation to
Main_WirelessDiag_Content.asp with preselected node MAC.
"""
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


WWW = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "asuswrt/release/src/router/www"
ORIGIN = "https://bt10.invalid:8443"
CAP = "00:01:02:03:04:05"
NODE = "02:11:22:33:44:AA"
MLD = "02:11:22:33:44:BB"
OTHER = "02:11:22:33:44:CC"


def extract_block(html: str) -> str:
    start = html.index("// BT10_BACKHAUL_BEGIN")
    end = html.index("// BT10_BACKHAUL_END", start)
    return html[start:end + len("// BT10_BACKHAUL_END")]


def make_payload(tick: int, rssi6: int = -53, rtt_us: int = 2345) -> dict:
    uptime = 1000 + tick * 4
    return {
        "uptime": uptime,
        "configured": True,
        "channels": ["37/320", "48/160", "11"],
        "smart": {
            "uptime": uptime - 2,
            "enabled": 1,
            "nodes": [{
                "mac": NODE,
                "mld": MLD,
                "control": 1,
                "pending": 0,
                "reason": "ready",
                "hits": 0,
                "wait": 0,
                "expected": 7,
                "maps": "full",
                "scb": "scb_zero",
                "scb_tries": 1,
                "scb_exact": 0,
                "scb_zero": 1,
                "scb_alias": 0,
                "scb_foreign": 0,
                "scb_local": 0,
                "scb_io": 0,
                "scb_bad": 0,
                "reported_assoc": 7,
                "effective_assoc": 7,
                "effective_active": 7,
                "assoc": 7,
                "rtt_us": rtt_us,
                "rtt_tail_us": rtt_us + 2100,
                "rtt_n": 10,
                "links": [
                    {
                        "id": 0, "unit": 0, "band": 6, "bss": 0, "channel": 37, "bw": 320,
                        "bssid": "00:11:22:33:44:00", "sta": MLD, "active": 7, "assoc": 7,
                        "tid": 255, "tid_dl": 255, "tid_ul": 255, "requested": 255,
                        "reason": "ready", "rssi": rssi6, "rssi_src": "sta", "txop": 88, "obss": 3,
                        "retry": 1, "exhausted": 0, "windows": 3, "stability": 96,
                        "tx_phy": 5764700, "rx_phy": 4323500,
                        "tx_mcs": 11, "tx_nss": 3, "tx_gi": 800,
                        "rx_mcs": 10, "rx_nss": 3, "rx_gi": 800,
                        "ms": 3000, "stats_src": "sta", "tx_bytes": 1250000, "rx_bytes": 625000,
                        "tx_pkts": 900, "rx_pkts": 450, "successes": 890, "retries": 9, "drops": 1,
                        "msi": "primary", "verified": 1,
                    },
                    {
                        "id": 1, "unit": 1, "band": 5, "bss": 0, "channel": 48, "bw": 160,
                        "bssid": "00:11:22:33:44:01", "sta": "02:11:22:33:44:B1", "active": 7, "assoc": 7,
                        "tid": 255, "tid_dl": 255, "tid_ul": 255, "requested": 255,
                        "reason": "ready", "rssi": -61, "rssi_src": "sta", "txop": 79, "obss": 8,
                        "retry": 2, "exhausted": 0, "windows": 3, "stability": 92,
                        "tx_phy": 2882300, "rx_phy": 2401900,
                        "tx_mcs": 11, "tx_nss": 2, "tx_gi": 800,
                        "rx_mcs": 10, "rx_nss": 2, "rx_gi": 800,
                        "ms": 3000, "stats_src": "sta", "tx_bytes": 420000, "rx_bytes": 210000,
                        "tx_pkts": 310, "rx_pkts": 155, "successes": 304, "retries": 6, "drops": 0,
                        "msi": "secondary", "verified": 1,
                    },
                    {
                        "id": 2, "unit": 2, "band": 2, "bss": 0, "channel": 11, "bw": 40,
                        "bssid": "00:11:22:33:44:02", "sta": "02:11:22:33:44:B2", "active": 7, "assoc": 7,
                        "tid": 255, "tid_dl": 255, "tid_ul": 255, "requested": 255,
                        "reason": "ready", "rssi": -68, "rssi_src": "sta", "txop": 64, "obss": 18,
                        "retry": 4, "exhausted": 0, "windows": 3, "stability": 85,
                        "tx_phy": 573500, "rx_phy": 458800,
                        "tx_mcs": 9, "tx_nss": 2, "tx_gi": 800,
                        "rx_mcs": 8, "rx_nss": 2, "rx_gi": 800,
                        "ms": 3000, "stats_src": "sta", "tx_bytes": 90000, "rx_bytes": 45000,
                        "tx_pkts": 70, "rx_pkts": 35, "successes": 67, "retries": 3, "drops": 0,
                        "msi": "secondary", "verified": 1,
                    },
                ],
            }],
        },
        "queues": [{
            "dev": "wds0.1",
            "group": f"d{NODE.lower().replace(':', '')}-{MLD.lower().replace(':', '')}-7",
            "state": "regulating",
            "reason": "hold",
            "qos": 0,
            "coexist": 2,
            "cov30": 98,
            "cov_n": 6,
            "share_pct": 100,
            "dt_ms": 2000,
            "tx_bytes": 250000,
            "q_bytes": 248000,
            "coverage_pct": 99,
            "tx_kbit": 1000,
            "q_kbit": 992,
            "rate_kbit": 420000,
            "active_mask": 7,
            "rtt_us": rtt_us,
            "rtt_p95_us": rtt_us + 2100,
            "rtt_n": 10,
            "air_us": 4200,
            "local_busy": 0,
            "air_busy": 0,
            "backlog": 1024,
            "drops": 0,
        }],
        "probe": {
            "mac": NODE,
            "uptime": uptime - 5,
            "running": 0,
            "sent": 120,
            "received": 120,
            "p95": 3.4,
            "p99": 4.8,
            "jitter": 0.4,
            "history": [2.1, 2.3, 2.5, 3.1, 2.2] * 24,
            "cpu": 18,
            "softdrops": 0,
            "squeeze": 2,
            "squeeze_cpu": [0, 0, 1, 1],
            "accel": 1,
        },
    }


def run_case(browser, lang: str, viewport: dict, escaped_js: bool = False):
    cn = lang == "CN"
    raw_html = (WWW / "aimesh/aimesh_topology.html").read_text("utf-8")
    block = extract_block(raw_html)
    if escaped_js:
        # Mirror www/Makefile non-ASCII pre-escaping to ensure zero garbled text.
        block = "".join(f"\\u{ord(ch):04x}" if ord(ch) > 127 else ch for ch in block)

    shell = f"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
  body {{ margin:0; padding:12px; background:#141b20; color:#e6eef2; font-family:system-ui,sans-serif; }}
  #AiMesh_Topology {{ max-width:340px; width:100%; margin:0 auto; }}
  .card_block_bg {{ background:#222e35; border:1px solid #354752; }}
</style>
<script src="/js/jquery.js"></script>
</head><body>
<div id="AiMesh_Topology">
  <div id="network_block">
    <div class="backhaul_info">
      <div class="backhaul_content"></div>
    </div>
  </div>
</div>
<script>
var based_modelid = "BT10", ui_lang = "{lang}", cap_mac = "{CAP}";
var current_click_mac = "{NODE}", current_click_tab = "network";
var aimesh_data = {{ cfg_clientlist: [
  {{ mac: "{CAP}", online: "1" }},
  {{ mac: "{NODE}", online: "1", re_path: "512" }},
  {{ mac: "{OTHER}", online: "1", re_path: "512" }}
]}};
function handle_re_path(v) {{ return v; }}
var httpApi = {{
  nvramGet: function() {{ return {{ preferred_lang: "{lang}" }}; }},
  nvramSet: function(data, cb) {{ window.__nvramWrites.push(data); if (cb) cb(); }}
}};
window.__nvramWrites = [];
</script>
<script>{block}</script>
<script>window.bt10Backhaul.select("network");</script>
</body></html>"""

    context = browser.new_context(viewport=viewport)
    page = context.new_page()
    errors = []
    polls = {"n": 0}
    page.on("pageerror", lambda err: errors.append(str(err)))

    def route(req):
        r = req.request
        path = urlsplit(r.url).path
        assert r.url.startswith(ORIGIN + "/"), r.url
        if path == "/aimesh_shell.html":
            return req.fulfill(content_type="text/html; charset=utf-8", body=shell)
        if path == "/js/jquery.js":
            return req.fulfill(content_type="text/javascript", body=(WWW / "js/jquery.js").read_bytes())
        if path == "/js/bt10-wireless-diag.js":
            body_bytes = (WWW / "js/bt10-wireless-diag.js").read_bytes()
            if escaped_js:
                txt = body_bytes.decode("utf-8")
                txt = "".join(f"\\u{ord(ch):04x}" if ord(ch) > 127 else ch for ch in txt)
                body_bytes = txt.encode("ascii")
            return req.fulfill(content_type="text/javascript", body=body_bytes)
        if path == "/Main_WirelessDiag_Content.asp":
            return req.fulfill(content_type="text/html; charset=utf-8", body=(WWW / "Main_WirelessDiag_Content.asp").read_bytes())
        if path in ("/index_style.css", "/form_style.css"):
            return req.fulfill(content_type="text/css", body=(WWW / path[1:]).read_bytes())
        if path == "/state.js":
            return req.fulfill(content_type="text/javascript", body=f"""
                var based_modelid="BT10", ui_lang="{lang}", re_mode="0";
                function isSwMode(m){{return m==="RT";}}
                function show_menu(){{}}
                function unload_body(){{}}
            """)
        if path in ("/popup.js", "/validator.js", "/general.js", "/help.js", "/js/httpApi.js"):
            return req.fulfill(content_type="text/javascript", body="")
        if path.startswith(("/images/", "/fonts/")):
            return req.fulfill(status=204)
        if path == "/appGet.cgi":
            return req.fulfill(json={"get_cfg_clientlist": [
                {"mac": CAP, "online": "1"},
                {"mac": NODE, "online": "1", "ui_model_name": "BT10"},
                {"mac": OTHER, "online": "1", "ui_model_name": "BT10"},
            ]})
        if path == "/bt10_backhaul.cgi":
            polls["n"] += 1
            if polls["n"] == 1:
                return req.fulfill(json=make_payload(0, rssi6=-53, rtt_us=2345))
            return req.fulfill(json=make_payload(polls["n"], rssi6=-51, rtt_us=1987))
        errors.append("unexpected:" + r.url)
        return req.abort()

    context.route("**/*", route)
    page.goto(ORIGIN + "/aimesh_shell.html")

    # 1. Verify compact sidebar summary & zero horizontal overflow.
    sidebar = page.locator("#network_block .backhaul_info .card_block_bg")
    expect(sidebar).to_contain_text("无线回程监控" if cn else "Wireless backhaul")
    expect(sidebar).to_contain_text("三链 MLO" if cn else "Three links MLO")
    expect(sidebar).to_contain_text("420 Mbps")
    expect(sidebar).to_contain_text("2.345 ms / 4.445 ms")
    expect(sidebar).to_contain_text("-53 dBm")
    expect(sidebar).to_contain_text("-61 dBm")
    expect(sidebar).to_contain_text("-68 dBm")
    expect(sidebar).not_to_contain_text("SCB 查询" if cn else "SCB reads")
    expect(sidebar).not_to_contain_text("底层驱动核验与说明" if cn else "Driver verification")
    sidebar_box = sidebar.bounding_box()
    assert sidebar_box and sidebar_box["height"] < 380, f"sidebar too tall: {sidebar_box}"
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "horizontal overflow on sidebar"

    # 2. Open centered detail modal.
    open_btn = sidebar.get_by_role("button", name="查看回程详情" if cn else "Backhaul Details")
    open_btn.click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text("无线回程详情" if cn else "Wireless Backhaul Details")
    expect(dialog).to_contain_text(NODE)
    expect(dialog).to_contain_text(MLD)
    expect(dialog).to_contain_text("0x07 / 0x07")
    expect(dialog).to_contain_text("5764.7 / 4323.5")
    expect(dialog).to_contain_text("2882.3 / 2401.9")
    expect(dialog).to_contain_text("573.5 / 458.8")
    expect(dialog).to_contain_text("wds0.1")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "horizontal overflow with modal open"

    # Check modal fits viewport nicely.
    dbox = dialog.bounding_box()
    assert dbox and dbox["width"] <= viewport["width"] and dbox["height"] <= viewport["height"], (dbox, viewport)

    # 3. Verify driver verification <details> is collapsed by default, then expand it.
    driver_details = dialog.locator('details[data-bt10-section="driver"]')
    assert not driver_details.evaluate("el => el.open"), "driver details should start collapsed"
    driver_details.locator("summary").click()
    assert driver_details.evaluate("el => el.open"), "driver details should expand on click"
    expect(driver_details).to_contain_text(
        "SCB 地址未回填（已由逐站核验）" if cn else "SCB address absent (STA-verified)"
    )

    # 4. Scroll modal body and verify 4 s poll refreshes in-place with zero flicker/reset.
    page.evaluate("""() => {
        window.__overlayRef = document.querySelector('[data-bt10-modal="1"]');
        const body = window.__overlayRef.querySelector('[role="dialog"]').children[1];
        body.scrollTop = 180;
        window.__targetScroll = body.scrollTop;
    }""")
    expect(dialog).to_contain_text("-51 dBm", timeout=8000)
    expect(dialog).to_contain_text("1.987 ms", timeout=8000)
    same_overlay, preserved_scroll, target_scroll, still_open = page.evaluate("""() => {
        const cur = document.querySelector('[data-bt10-modal="1"]');
        const body = cur && cur.querySelector('[role="dialog"]').children[1];
        const drv = cur && cur.querySelector('details[data-bt10-section="driver"]');
        return [cur === window.__overlayRef, body ? body.scrollTop : -1, window.__targetScroll, !!(drv && drv.open)];
    }""")
    assert same_overlay, "modal overlay was recreated on poll (flicker)"
    assert preserved_scroll == target_scroll, (preserved_scroll, target_scroll)
    assert still_open, "driver details collapsed on poll"

    # 5. Test inside-click does NOT close, Esc closes, backdrop click closes, X closes.
    dialog.click(position={"x": 20, "y": 20})
    expect(dialog).to_be_visible()
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)

    open_btn.click()
    expect(dialog).to_be_visible()
    page.locator('[data-bt10-modal="1"]').click(position={"x": 2, "y": 2})
    expect(dialog).to_have_count(0)

    open_btn.click()
    expect(dialog).to_be_visible()
    dialog.get_by_role("button", name="关闭" if cn else "Close").click()
    expect(dialog).to_have_count(0)

    # 6. Click "无线诊断导出" / "Wireless Diagnostics" and confirm node preselection.
    diag_link = sidebar.get_by_role("link", name="无线诊断导出" if cn else "Wireless Diagnostics")
    diag_link.click()
    page.wait_for_url(re.compile(r"/Main_WirelessDiag_Content\.asp"))
    expect(page.locator("#wd-node")).to_have_value(NODE)
    assert not errors, errors
    context.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        run_case(browser, "CN", {"width": 1280, "height": 800}, escaped_js=False)
        run_case(browser, "EN", {"width": 1280, "height": 800}, escaped_js=False)
        run_case(browser, "CN", {"width": 390, "height": 844}, escaped_js=True)
        browser.close()
    print("PASS Chromium AiMesh backhaul summary + modal (CN/EN, desktop/mobile, escaped JS, zero-flicker poll, Esc/backdrop/X close, diag jump):", WWW)
