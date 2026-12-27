"""Offline Chromium verification of the AiMesh backhaul summary card and detail modal.

Optional argument: path to staged/extracted www directory (defaults to repo www).
Loads real ASUSWRT stylesheets (index_style.css, form_style.css,
aimesh/aimesh_topology.css) and verifies:
- Static security checks (zero innerHTML/insertAdjacentHTML/.html(/inline onclick=).
- www/Makefile:315 \\u%04x pre-escaping on a temporary copy (zero non-ASCII left)
  and full Chromium rendering of the pre-escaped copy.
- CN + EN desktop (1280x800, authentic 334px .info_right and narrow 300px .info_right)
  and mobile (390x844): sidebar height <= 360px, symmetric dual buttons on one row,
  zero horizontal overflow, consistent 2-row tri-band summary alignment.
- Desktop modal tri-band card headers: zero height delta and zero first-box offsetTop delta.
- Disabled button computed styles (opacity < 0.6 and cursor === 'not-allowed').
- Missing link.verified (null/undefined) neutral muted pill (never warn orange).
- Body scroll lock on open, clean restore on Esc/backdrop/X/close(), overscroll-behavior:contain.
- 4 s polling in-place refresh with zero flicker, preserved scrollTop and <details open>.
- Mobile touch targets (>= 40px action buttons and >= 40x40px close button).
- Navigation to Main_WirelessDiag_Content.asp with preselected node MAC.
"""
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


WWW = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "asuswrt/release/src/router/www"
ORIGIN = "https://bt10.invalid:8443"
CAP = "00:01:02:03:04:05"
NODE = "02:11:22:33:44:AA"
MLD = "02:11:22:33:44:BB"
OTHER = "02:11:22:33:44:CC"
BAD_STRINGS = ("undefined", "NaN", "[object Object]", "\\u", "&#", "\ufffd")


def extract_block(html: str) -> str:
    start = html.index("// BT10_BACKHAUL_BEGIN")
    end = html.index("// BT10_BACKHAUL_END", start)
    return html[start:end + len("// BT10_BACKHAUL_END")]


def verify_static_and_preescape(src_html: Path, tmp_dir: Path) -> Path:
    raw = src_html.read_text("utf-8")
    block = extract_block(raw)
    forbidden = [
        (r"innerHTML", "innerHTML"),
        (r"insertAdjacentHTML", "insertAdjacentHTML"),
        (r"\.html\s*\(", ".html("),
        (r"document\.write", "document.write"),
        (r"<[^>]*\bonclick\s*=", "inline onclick="),
    ]
    for pattern, name in forbidden:
        assert not re.search(pattern, block, re.IGNORECASE), f"forbidden pattern in BT10_BACKHAUL block: {name}"

    # Verify non-ASCII characters inside BT10_BACKHAUL_BEGIN..END never appear in JS line comments.
    for lineno, line in enumerate(block.splitlines(), 1):
        stripped = line.lstrip()
        if stripped.startswith("//"):
            assert all(ord(ch) <= 127 for ch in line), f"non-ASCII in JS comment at block line {lineno}: {line}"

    # Mirror www/Makefile:315 exact perl \u%04x pre-escaping on a temporary copy.
    escaped_copy = tmp_dir / "aimesh_topology.escaped.html"
    escaped_copy.write_bytes(src_html.read_bytes())
    perl_bin = shutil.which("perl")
    if perl_bin:
        subprocess.run(
            [perl_bin, "-CSD", "-pi", "-e", r's/^\x{feff}//; s/([^\x00-\x7f])/sprintf("\\u%04x",ord($1))/ge', str(escaped_copy)],
            check=True,
        )
    else:
        txt = raw.lstrip("\ufeff")
        txt = "".join(f"\\u{ord(ch):04x}" if ord(ch) > 127 else ch for ch in txt)
        escaped_copy.write_text(txt, "ascii")

    escaped_txt = escaped_copy.read_text("utf-8")
    remaining_non_ascii = sum(1 for ch in escaped_txt if ord(ch) > 127)
    assert remaining_non_ascii == 0, f"expected 0 non-ASCII after Makefile pre-escape, found {remaining_non_ascii}"
    return escaped_copy


def make_payload(tick: int, rssi6: int = -53, rtt_us: int = 2345, probe_running: int = 0) -> dict:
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
            "running": probe_running,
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


def make_two_link_payload(tick: int, rssi6: int = -53, rtt_us: int = 2345, include_counts: bool = True) -> dict:
    payload = make_payload(tick, rssi6=rssi6, rtt_us=rtt_us)
    node = payload["smart"]["nodes"][0]
    node["expected"] = 7
    node["reported_assoc"] = 3
    node["effective_assoc"] = 3
    node["effective_active"] = 3
    node["assoc"] = 3
    if include_counts:
        node["expected_count"] = 3
        node["reported_assoc_count"] = 2
        node["effective_assoc_count"] = 2
        node["effective_active_count"] = 2
    node["links"] = node["links"][:2]
    for link in node["links"]:
        link["active"] = 3
        link["assoc"] = 3
    q = payload["queues"][0]
    q["group"] = f"d{NODE.lower().replace(':', '')}-{MLD.lower().replace(':', '')}-3"
    q["active_mask"] = 3
    return payload


def make_zero_or_legacy_payload(legacy: bool = False) -> dict:
    payload = make_two_link_payload(0, include_counts=False)
    node = payload["smart"]["nodes"][0]
    if legacy:
        node.pop("effective_active", None)
        node["maps"] = "unknown"
    else:
        node["reported_assoc"] = 0
        node["effective_assoc"] = 0
        node["effective_active"] = 0
        node["assoc"] = 0
        node["maps"] = "unknown"
    payload["queues"] = []
    payload["probe"] = None
    return payload


def make_conflict_payload() -> dict:
    uptime = 2000
    return {
        "uptime": uptime,
        "configured": True,
        "channels": ["37/320", "48/160", "11"],
        "smart": {
            "uptime": uptime - 4,
            "enabled": 1,
            "nodes": [{
                "mac": NODE,
                "mld": MLD,
                "control": 0,
                "pending": 0,
                "reason": "msi_conflict",
                "hits": 0,
                "wait": 0,
                "expected": 7,
                "maps": "unknown",
                "scb": "scb_zero",
                "reported_assoc": 7,
                "links": [
                    {
                        "id": 0, "unit": 0, "band": 6, "bss": 0, "channel": 37, "bw": 320,
                        "rssi": -54, "rssi_src": "sta", "tx_phy": 6485290, "rx_phy": 5764700,
                        "msi": "primary", "verified": 1, "reason": "scb_zero",
                    },
                    {
                        "id": 1, "unit": 1, "band": 5, "bss": 0, "channel": 48, "bw": 160,
                        "rssi": -74, "rssi_src": "last", "tx_phy": 0, "rx_phy": 0,
                        "msi": "missing", "verified": 0, "reason": "sta_unverified",
                    },
                    {
                        "id": 2, "unit": 2, "band": 2, "bss": 0, "channel": 11, "bw": 40,
                        "msi": "missing", "verified": 0, "reason": "no_rssi",
                    },
                ],
            }],
        },
        "queues": [],
        "probe": None,
    }


def make_missing_verified_payload() -> dict:
    return {
        "uptime": 3000,
        "configured": False,
        "channels": [0, "", None],
        "smart": {
            "uptime": 2999,
            "enabled": 0,
            "nodes": [{
                "mac": NODE,
                "mld": "00:00:00:00:00:00",
                "control": None,
                "pending": None,
                "reason": "disabled",
                "expected": 7,
                "maps": "unknown",
                "scb": "no_scb",
                "links": [
                    {"id": 0, "unit": 0, "band": 6, "bss": 0, "verified": None},
                    {"id": 1, "unit": 1, "band": 5, "bss": 0},
                    {"id": 2, "unit": 2, "band": 2, "bss": 0, "verified": 0},
                ],
            }],
        },
        "queues": [],
        "probe": None,
    }


def build_shell(lang: str, block: str, sidebar_width: int | None = None, online: str = "1") -> str:
    if sidebar_width is not None:
        layout_css = f"""
        body {{ margin:0; padding:12px; background:#141b20; overflow:auto; }}
        .aimesh_shell {{ width:{sidebar_width}px; max-width:100%; margin:0 auto; }}
        .info_left {{ display:none; }}
        .info_right {{ float:none !important; width:100% !important; box-sizing:border-box; padding:12px 8px !important; }}
        """
    else:
        layout_css = """
        body { margin:0; padding:16px 0; background:#0b1014; overflow:auto; }
        .aimesh_shell { width:760px; max-width:100%; margin:0 auto; background:#4D595D; border:1px solid #4D595D; border-radius:4px; padding:8px; box-sizing:border-box; overflow:hidden; }
        @media (max-width: 600px) {
            body { padding:0; }
            .aimesh_shell { width:100%; padding:6px; border:0; border-radius:0; }
            .info_left { display:none !important; }
            .info_right { float:none !important; width:100% !important; box-sizing:border-box; padding:8px !important; }
        }
        """
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<link rel="stylesheet" href="/index_style.css">
<link rel="stylesheet" href="/form_style.css">
<link rel="stylesheet" href="/aimesh/aimesh_topology.css">
<style>{layout_css}</style>
<script src="/js/jquery.js"></script>
</head><body class="bg" style="overflow:auto">
<div class="aimesh_shell FormTitle" id="FormTitle">
  <div id="AiMesh_Topology" class="aimesh_tab_content idx1" style="display:block;overflow:hidden;">
    <div class="aimesh_bg info_left"><div>Topology</div></div>
    <div class="aimesh_bg info_right">
      <div id="network_block" class="category_block" style="display:block;">
        <div class="backhaul_info">
          <div class="backhaul_content"></div>
        </div>
      </div>
    </div>
  </div>
</div>
<script>
var based_modelid = "BT10", ui_lang = "{lang}", cap_mac = "{CAP}";
var current_click_mac = "{NODE}", current_click_tab = "network";
var aimesh_data = {{ cfg_clientlist: [
  {{ mac: "{CAP}", online: "1" }},
  {{ mac: "{NODE}", online: "{online}", re_path: "512" }},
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


def make_context(browser, lang: str, viewport: dict, html_source: Path, payload_fn,
                 sidebar_width: int | None = None, online: str = "1", escaped_diag: bool = False):
    raw_html = html_source.read_text("utf-8")
    block = extract_block(raw_html)
    shell = build_shell(lang, block, sidebar_width=sidebar_width, online=online)

    context = browser.new_context(viewport=viewport)
    page = context.new_page()
    errors = []
    polls = {"n": 0}
    page.on("pageerror", lambda err: errors.append(f"pageerror:{err}"))
    page.on(
        "console",
        lambda msg: errors.append(f"console:{msg.text}")
        if msg.type == "error"
        and not ("Permissions policy violation: unload" in msg.text and "Main_WirelessDiag_Content.asp" in page.url)
        else None,
    )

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
            if escaped_diag:
                txt = body_bytes.decode("utf-8")
                txt = "".join(f"\\u{ord(ch):04x}" if ord(ch) > 127 else ch for ch in txt)
                body_bytes = txt.encode("ascii")
            return req.fulfill(content_type="text/javascript", body=body_bytes)
        if path == "/Main_WirelessDiag_Content.asp":
            return req.fulfill(content_type="text/html; charset=utf-8", body=(WWW / "Main_WirelessDiag_Content.asp").read_bytes())
        if path in ("/index_style.css", "/form_style.css", "/aimesh/aimesh_topology.css"):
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
        if path.startswith(("/images/", "/fonts/", "/aimesh/images/")) or path.endswith((".png", ".jpg", ".gif", ".svg", ".woff", ".ttf")):
            return req.fulfill(status=204)
        if path == "/appGet.cgi":
            return req.fulfill(json={"get_cfg_clientlist": [
                {"mac": CAP, "online": "1"},
                {"mac": NODE, "online": "1", "ui_model_name": "BT10"},
                {"mac": OTHER, "online": "1", "ui_model_name": "BT10"},
            ]})
        if path == "/bt10_backhaul.cgi":
            polls["n"] += 1
            return req.fulfill(json=payload_fn(polls["n"]))
        errors.append("unexpected:" + r.url)
        return req.abort()

    context.route("**/*", route)
    page.goto(ORIGIN + "/aimesh_shell.html")
    return context, page, errors


def assert_no_bad_strings(text: str, label: str):
    for bad in BAD_STRINGS:
        assert bad not in text, f"unexpected {bad!r} in {label}: {text[:200]}"


def assert_driver_mask_rows(page, expected_rows: dict, label: str) -> dict:
    info = page.evaluate("""() => {
        const overlay = document.querySelector('[data-bt10-modal="1"]');
        const dlg = overlay.querySelector('[role="dialog"]');
        const body = dlg.children[1];
        const drv = dlg.querySelector('details[data-bt10-section="driver"]');
        const rows = {};
        for (const row of drv.querySelectorAll('[data-bt10-mask-row]')) {
            const key = row.getAttribute('data-bt10-mask-row');
            const lbl = row.children[0];
            const val = row.querySelector('[data-bt10-kv-val="1"]');
            const rr = row.getBoundingClientRect();
            const lr = lbl.getBoundingClientRect();
            const vr = val.getBoundingClientRect();
            rows[key] = {
                text: val.textContent,
                rowScrollW: row.scrollWidth, rowClientW: row.clientWidth,
                valScrollW: val.scrollWidth, valClientW: val.clientWidth,
                rowW: rr.width,
                lblTop: lr.top, lblBottom: lr.bottom, lblLeft: lr.left, lblRight: lr.right,
                valTop: vr.top, valBottom: vr.bottom, valLeft: vr.left, valRight: vr.right,
                valHeight: vr.height,
            };
        }
        return {
            open: !!(drv && drv.open),
            drvScrollW: drv.scrollWidth, drvClientW: drv.clientWidth,
            bodyScrollW: body.scrollWidth, bodyClientW: body.clientWidth,
            docScrollW: document.documentElement.scrollWidth, innerW: window.innerWidth,
            text: drv.innerText,
            rows,
        };
    }""")
    assert info["open"], f"{label}: driver details must be expanded"
    assert_no_bad_strings(info["text"], f"{label}_driver_details")
    assert info["drvScrollW"] <= info["drvClientW"], f"{label}: driver details overflow {info}"
    assert info["bodyScrollW"] <= info["bodyClientW"], f"{label}: modal body overflow {info}"
    assert info["docScrollW"] <= info["innerW"], f"{label}: document overflow {info}"
    for key, expected_text in expected_rows.items():
        assert key in info["rows"], f"{label}: missing mask row {key}, got {list(info['rows'].keys())}"
        r = info["rows"][key]
        assert r["text"] == expected_text, f"{label} [{key}]: expected {expected_text!r}, got {r['text']!r}"
        assert r["rowScrollW"] <= r["rowClientW"] + 1, f"{label} [{key}]: row overflow {r}"
        assert r["valScrollW"] <= r["valClientW"] + 1, f"{label} [{key}]: val overflow {r}"
        assert r["valHeight"] <= 26.0, f"{label} [{key}]: mask value wrapped awkwardly (height={r['valHeight']}): {r}"
        same_line = abs(r["lblTop"] - r["valTop"]) <= 6.0 and r["lblRight"] <= r["valLeft"] + 1.0
        clean_stack = r["lblBottom"] <= r["valTop"] + 1.0
        assert same_line or clean_stack, f"{label} [{key}]: label/value overlap or misaligned: {r}"
    return info


def measure_sidebar(page) -> dict:
    return page.evaluate("""() => {
        const card = document.querySelector('[data-bt10-card="1"]');
        const cr = card.getBoundingClientRect();
        const btns = Array.from(card.querySelectorAll('.bt10-btn')).map(el => {
            const r = el.getBoundingClientRect();
            const cs = getComputedStyle(el);
            return {
                tag: el.tagName, text: el.textContent,
                top: r.top, left: r.left, width: r.width, height: r.height,
                scrollWidth: el.scrollWidth, clientWidth: el.clientWidth,
                opacity: parseFloat(cs.opacity), cursor: cs.cursor
            };
        });
        const bandRows = Array.from(card.querySelectorAll('[data-bt10-band-row="1"]')).map(row => {
            const rr = row.getBoundingClientRect();
            const top = row.querySelector('[data-bt10-band-top="1"]');
            const bot = row.querySelector('[data-bt10-band-bot="1"]');
            const topKids = Array.from(top.children).map(c => c.getBoundingClientRect());
            const botKids = Array.from(bot.children).map(c => c.getBoundingClientRect());
            return {
                height: rr.height,
                topLineDelta: Math.abs(topKids[0].top - topKids[1].top),
                botLineDelta: Math.abs(botKids[0].top - botKids[1].top),
                topRightX: topKids[1].right,
                botRightX: botKids[1].right,
            };
        });
        return {
            width: cr.width, height: cr.height,
            scrollWidth: card.scrollWidth, clientWidth: card.clientWidth,
            docScrollWidth: document.documentElement.scrollWidth, innerWidth: window.innerWidth,
            styleCount: document.querySelectorAll('style[data-bt10-style="1"]').length,
            buttons: btns,
            bandRows,
            text: card.innerText
        };
    }""")


def assert_sidebar_metrics(m: dict, label: str, max_height: float, mobile: bool = False, expect_bands: int = 3):
    assert_no_bad_strings(m["text"], label)
    assert m["styleCount"] == 1, f"{label}: expected 1 style tag, got {m['styleCount']}"
    assert m["height"] <= max_height, f"{label}: sidebar height {m['height']:.1f}px > {max_height}px"
    assert m["scrollWidth"] <= m["clientWidth"], f"{label}: card overflow {m['scrollWidth']} > {m['clientWidth']}"
    assert m["docScrollWidth"] <= m["innerWidth"], f"{label}: doc overflow {m['docScrollWidth']} > {m['innerWidth']}"

    btns = m["buttons"]
    assert len(btns) == 2, f"{label}: expected 2 buttons, got {btns}"
    top_diff = abs(btns[0]["top"] - btns[1]["top"])
    width_diff = abs(btns[0]["width"] - btns[1]["width"])
    assert top_diff <= 1.0, f"{label}: buttons not on same row (top diff {top_diff:.2f}px): {btns}"
    assert width_diff <= 2.0, f"{label}: buttons not equal width (width diff {width_diff:.2f}px): {btns}"
    for b in btns:
        assert b["scrollWidth"] <= b["clientWidth"] + 1, f"{label}: button text clipped: {b}"
        if mobile:
            assert b["height"] >= 40.0, f"{label}: mobile button too short ({b['height']}px): {b}"

    rows = m["bandRows"]
    assert len(rows) == expect_bands, f"{label}: expected {expect_bands} band rows, got {len(rows)}"
    heights = [r["height"] for r in rows]
    assert max(heights) - min(heights) <= 4.0, f"{label}: inconsistent band row heights {heights}"
    for r in rows:
        assert r["topLineDelta"] <= 4.0, f"{label}: band top row wrapped: {r}"
        assert r["botLineDelta"] <= 4.0, f"{label}: band bottom row wrapped: {r}"


def run_desktop_full_case(browser, lang: str, html_source: Path, metrics: dict, escaped_diag: bool = False, tag: str = ""):
    cn = lang == "CN"
    key_prefix = f"desktop_{lang}{tag}_334px"
    context, page, errors = make_context(
        browser, lang, {"width": 1280, "height": 800}, html_source,
        payload_fn=lambda n: make_payload(0, rssi6=-53, rtt_us=2345) if n == 1 else make_payload(n, rssi6=-51, rtt_us=1987),
        sidebar_width=None, online="1", escaped_diag=escaped_diag,
    )
    sidebar = page.locator('[data-bt10-card="1"]')
    expect(sidebar).to_contain_text("无线回程监控" if cn else "Wireless backhaul")
    expect(sidebar).to_contain_text("三链 MLO" if cn else "Three links MLO")
    expect(sidebar).to_contain_text("420 Mbps")
    expect(sidebar).to_contain_text("2.345 ms / 4.445 ms")
    expect(sidebar).to_contain_text("-53 dBm")
    expect(sidebar).to_contain_text("-61 dBm")
    expect(sidebar).to_contain_text("-68 dBm")
    expect(sidebar).not_to_contain_text("SCB 查询" if cn else "SCB reads")
    expect(sidebar).not_to_contain_text("底层驱动核验与说明" if cn else "Driver verification")

    sm = measure_sidebar(page)
    assert_sidebar_metrics(sm, key_prefix, max_height=360.0, mobile=False)
    metrics[f"{key_prefix}_card_h"] = round(sm["height"], 1)
    metrics[f"{key_prefix}_card_w"] = round(sm["width"], 1)
    metrics[f"{key_prefix}_btn_top_diff"] = round(abs(sm["buttons"][0]["top"] - sm["buttons"][1]["top"]), 2)
    metrics[f"{key_prefix}_btn_w_diff"] = round(abs(sm["buttons"][0]["width"] - sm["buttons"][1]["width"]), 2)

    # Open modal and check body overflow lock + tri-band card alignment + kv styles + overscroll.
    assert page.evaluate("document.body.style.overflow") == "auto"
    open_btn = sidebar.get_by_role("button", name="查看回程详情" if cn else "Backhaul Details")
    open_btn.click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text("无线回程详情" if cn else "Wireless Backhaul Details")
    expect(dialog).to_contain_text("无线回程链路详情" if cn else "Wireless backhaul links")
    expect(dialog).not_to_contain_text("三频无线链路详情")
    expect(dialog).to_contain_text(NODE)
    expect(dialog).to_contain_text(MLD)
    expect(dialog).to_contain_text("0x07 / 0x07")
    expect(dialog).to_contain_text("5764.7 / 4323.5")
    expect(dialog).to_contain_text("2882.3 / 2401.9")
    expect(dialog).to_contain_text("573.5 / 458.8")
    expect(dialog).to_contain_text("wds0.1")

    mm = page.evaluate("""() => {
        const overlay = document.querySelector('[data-bt10-modal="1"]');
        const dlg = overlay.querySelector('[role="dialog"]');
        const body = dlg.children[1];
        const heads = Array.from(dlg.querySelectorAll('[data-bt10-link-head="1"]')).map(el => el.getBoundingClientRect().height);
        const firstBoxes = Array.from(dlg.querySelectorAll('[data-bt10-link-box="1"]')).map(el => el.offsetTop);
        const kvVals = Array.from(dlg.querySelectorAll('[data-bt10-kv-val="1"]')).slice(0, 8).map(el => {
            const cs = getComputedStyle(el);
            return { textAlign: cs.textAlign, overflowWrap: cs.overflowWrap };
        });
        return {
            bodyOverflow: document.body.style.overflow,
            overscroll: getComputedStyle(body).overscrollBehaviorY || getComputedStyle(body).overscrollBehavior,
            dialogW: dlg.getBoundingClientRect().width,
            dialogH: dlg.getBoundingClientRect().height,
            bodyScrollW: body.scrollWidth,
            bodyClientW: body.clientWidth,
            docScrollW: document.documentElement.scrollWidth,
            innerW: window.innerWidth,
            heads,
            firstBoxes,
            kvVals,
            text: dlg.innerText
        };
    }""")
    assert_no_bad_strings(mm["text"], f"desktop_{lang}_modal")
    assert mm["bodyOverflow"] == "hidden", mm
    assert "contain" in mm["overscroll"], f"missing overscroll-behavior:contain: {mm['overscroll']}"
    assert mm["bodyScrollW"] <= mm["bodyClientW"], mm
    assert mm["docScrollW"] <= mm["innerW"], mm
    assert len(mm["heads"]) == 3 and len(mm["firstBoxes"]) == 3, mm
    head_delta = max(mm["heads"]) - min(mm["heads"])
    offset_delta = max(mm["firstBoxes"]) - min(mm["firstBoxes"])
    assert head_delta == 0, f"{lang} tri-band card head height mismatch: {mm['heads']}"
    assert offset_delta == 0, f"{lang} tri-band card firstBox offsetTop mismatch: {mm['firstBoxes']}"
    assert all(kv["textAlign"] == "right" and kv["overflowWrap"] == "anywhere" for kv in mm["kvVals"]), mm["kvVals"]
    metrics[f"desktop_{lang}{tag}_head_h_delta"] = head_delta
    metrics[f"desktop_{lang}{tag}_first_box_offset_delta"] = offset_delta

    # Driver details collapsed by default, expand & verify 4 s poll preserves overlay, scrollTop, and open state.
    driver_details = dialog.locator('details[data-bt10-section="driver"]')
    assert not driver_details.evaluate("el => el.open")
    driver_details.locator("summary").click()
    assert driver_details.evaluate("el => el.open")
    expect(driver_details).to_contain_text(
        "SCB 地址未回填（已由逐站核验）" if cn else "SCB address absent (STA-verified)"
    )
    mask3 = "0x07 (3链: 6G+5G+2.4G)" if cn else "0x07 (3 links: 6G+5G+2.4G)"
    assert_driver_mask_rows(page, {
        "expected": mask3,
        "reported_assoc": mask3,
        "effective_assoc": mask3,
        "effective_active": mask3,
    }, f"desktop_3link_{lang}{tag}")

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
    assert same_overlay and preserved_scroll == target_scroll and still_open, (same_overlay, preserved_scroll, target_scroll, still_open)
    metrics[f"desktop_{lang}{tag}_poll_preserved"] = True

    # Inside click stays open; Esc, backdrop, X, and bt10Backhaul.close() all restore body.style.overflow.
    dialog.click(position={"x": 20, "y": 20})
    expect(dialog).to_be_visible()
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    assert page.evaluate("document.body.style.overflow") == "auto"

    open_btn.click()
    expect(dialog).to_be_visible()
    assert page.evaluate("document.body.style.overflow") == "hidden"
    page.locator('[data-bt10-modal="1"]').click(position={"x": 2, "y": 2})
    expect(dialog).to_have_count(0)
    assert page.evaluate("document.body.style.overflow") == "auto"

    open_btn.click()
    expect(dialog).to_be_visible()
    dialog.get_by_role("button", name="关闭" if cn else "Close").click()
    expect(dialog).to_have_count(0)
    assert page.evaluate("document.body.style.overflow") == "auto"

    # Test close() destroy path restores overflow too, then re-select for diag link navigation.
    open_btn.click()
    expect(dialog).to_be_visible()
    assert page.evaluate("document.body.style.overflow") == "hidden"
    page.evaluate("window.bt10Backhaul.close()")
    expect(dialog).to_have_count(0)
    assert page.evaluate("document.body.style.overflow") == "auto"
    page.evaluate('window.bt10Backhaul.select("network")')
    expect(sidebar).to_contain_text("-51 dBm")

    # Click sidebar diagnostics shortcut and confirm node preselection.
    diag_link = sidebar.get_by_role("link", name="无线诊断导出" if cn else "Diagnostics")
    diag_link.click()
    page.wait_for_url(re.compile(r"/Main_WirelessDiag_Content\.asp"))
    expect(page.locator("#wd-node")).to_have_value(NODE)
    assert not errors, errors
    context.close()


def run_narrow_300_cases(browser, html_source: Path, metrics: dict):
    for lang, mode, payload_fn in [
        ("CN", "normal", lambda n: make_payload(0)),
        ("EN", "normal", lambda n: make_payload(0)),
        ("CN", "conflict", lambda n: make_conflict_payload()),
        ("EN", "conflict", lambda n: make_conflict_payload()),
    ]:
        context, page, errors = make_context(
            browser, lang, {"width": 1280, "height": 800}, html_source,
            payload_fn=payload_fn, sidebar_width=300, online="1",
        )
        sidebar = page.locator('[data-bt10-card="1"]')
        expect(sidebar).to_contain_text("6 GHz")
        sm = measure_sidebar(page)
        assert_sidebar_metrics(sm, f"narrow300_{lang}_{mode}", max_height=360.0, mobile=False)
        metrics[f"narrow300_{lang}_{mode}_h"] = round(sm["height"], 1)
        metrics[f"narrow300_{lang}_{mode}_btn_top_diff"] = round(abs(sm["buttons"][0]["top"] - sm["buttons"][1]["top"]), 2)
        metrics[f"narrow300_{lang}_{mode}_btn_w_diff"] = round(abs(sm["buttons"][0]["width"] - sm["buttons"][1]["width"]), 2)
        assert not errors, errors
        context.close()


def run_edge_disabled_and_missing_cases(browser, html_source: Path, metrics: dict):
    # 1. Offline node: single full-width sidebar button + disabled Run button in modal (opacity < 0.6, cursor not-allowed).
    context, page, errors = make_context(
        browser, "EN", {"width": 1280, "height": 800}, html_source,
        payload_fn=lambda n: make_payload(0), sidebar_width=None, online="0",
    )
    sidebar = page.locator('[data-bt10-card="1"]')
    expect(sidebar).to_contain_text("Node offline")
    single = page.evaluate("""() => {
        const card = document.querySelector('[data-bt10-card="1"]');
        const btns = Array.from(card.querySelectorAll('.bt10-btn'));
        const cs = getComputedStyle(card);
        const padX = parseFloat(cs.paddingLeft) + parseFloat(cs.paddingRight);
        return { count: btns.length, btnW: btns[0].getBoundingClientRect().width, innerW: card.clientWidth - padX };
    }""")
    assert single["count"] == 1 and abs(single["btnW"] - single["innerW"]) <= 2.0, f"offline single button should span full width: {single}"

    sidebar.get_by_role("button", name="Backhaul Details").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    dis = page.evaluate("""() => {
        const run = Array.from(document.querySelectorAll('[data-bt10-modal="1"] button'))
            .find(b => /120 s|Test running/.test(b.textContent));
        const cs = getComputedStyle(run);
        return { disabled: run.disabled, opacity: parseFloat(cs.opacity), cursor: cs.cursor };
    }""")
    assert dis["disabled"] is True, dis
    assert dis["opacity"] < 0.6, f"disabled button opacity too high: {dis}"
    assert dis["cursor"] == "not-allowed", f"disabled button cursor wrong: {dis}"
    metrics["disabled_opacity"] = dis["opacity"]
    metrics["disabled_cursor"] = dis["cursor"]
    assert not errors, errors
    context.close()

    # 2. Missing verified (null/undefined) pills must be neutral muted, not warn orange; verified=0 stays warn.
    context, page, errors = make_context(
        browser, "CN", {"width": 1280, "height": 800}, html_source,
        payload_fn=lambda n: make_missing_verified_payload(), sidebar_width=None, online="1",
    )
    sidebar = page.locator('[data-bt10-card="1"]')
    expect(sidebar).to_contain_text("无线回程监控")
    sidebar.get_by_role("button", name="查看回程详情").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text("无线回程链路详情")
    expect(dialog).not_to_contain_text("三频无线链路详情")
    pills = page.evaluate("""() => Array.from(document.querySelectorAll('[data-bt10-verified-pill="1"]')).map(el => {
        const cs = getComputedStyle(el);
        return { text: el.textContent, tone: el.getAttribute('data-bt10-tone'), color: cs.color, bg: cs.backgroundColor };
    })""")
    assert len(pills) == 3, pills
    for p in pills[:2]:
        assert p["text"] == "—" and p["tone"] == "muted", p
        assert "227, 147, 57" not in p["bg"] and "246, 189, 107" not in p["color"], f"missing verified pill used warn orange: {p}"
    assert pills[2]["tone"] == "warn", pills[2]
    metrics["missing_verified_tones"] = [p["tone"] for p in pills]
    assert not errors, errors
    context.close()

    # 3. 0x00 mask boundary and legacy JSON missing effective_active (CN & EN).
    for lang in ("CN", "EN"):
        cn = lang == "CN"
        mask3 = "0x07 (3链: 6G+5G+2.4G)" if cn else "0x07 (3 links: 6G+5G+2.4G)"
        mask2 = "0x03 (2链: 6G+5G)" if cn else "0x03 (2 links: 6G+5G)"
        mask0 = "0x00 (0链)" if cn else "0x00 (0 links)"
        for legacy in (False, True):
            context, page, errors = make_context(
                browser, lang, {"width": 390, "height": 844}, html_source,
                payload_fn=lambda n, leg=legacy: make_zero_or_legacy_payload(legacy=leg),
                sidebar_width=None, online="1",
            )
            sidebar = page.locator('[data-bt10-card="1"]')
            expect(sidebar).to_contain_text("无线回程监控" if cn else "Wireless backhaul")
            sidebar.get_by_role("button", name="查看回程详情" if cn else "Backhaul Details").click()
            dialog = page.get_by_role("dialog")
            expect(dialog).to_be_visible()
            expect(dialog).to_contain_text("无线回程链路详情" if cn else "Wireless backhaul links")
            expect(dialog).not_to_contain_text("三频无线链路详情")
            drv = dialog.locator('details[data-bt10-section="driver"]')
            drv.locator("summary").click()
            expected_rows = (
                {"expected": mask3, "reported_assoc": mask2, "effective_assoc": mask2, "effective_active": "—"}
                if legacy else
                {"expected": mask3, "reported_assoc": mask0, "effective_assoc": mask0, "effective_active": mask0}
            )
            assert_driver_mask_rows(page, expected_rows, f"edge_{'legacy' if legacy else 'zero'}_{lang}")
            assert not errors, errors
            context.close()


def run_two_link_mlo_cases(browser, html_source: Path, escaped_html: Path, metrics: dict):
    for mode, lang, viewport, src, mobile in [
        ("desktop_2link_CN", "CN", {"width": 1280, "height": 800}, html_source, False),
        ("desktop_2link_EN", "EN", {"width": 1280, "height": 800}, html_source, False),
        ("desktop_2link_CN_escaped", "CN", {"width": 1280, "height": 800}, escaped_html, False),
        ("mobile_2link_CN_escaped", "CN", {"width": 390, "height": 844}, escaped_html, True),
        ("mobile_2link_EN_escaped", "EN", {"width": 390, "height": 844}, escaped_html, True),
    ]:
        cn = lang == "CN"
        context, page, errors = make_context(
            browser, lang, viewport, src,
            payload_fn=lambda n: make_two_link_payload(0, rssi6=-53, rtt_us=2345, include_counts=True),
            sidebar_width=None, online="1", escaped_diag=(src == escaped_html),
        )
        sidebar = page.locator('[data-bt10-card="1"]')
        expect(sidebar).to_contain_text("无线回程监控" if cn else "Wireless backhaul")
        expect(sidebar).to_contain_text("双链 MLO" if cn else "Two links MLO")
        sm = measure_sidebar(page)
        assert_sidebar_metrics(sm, mode, max_height=370.0 if mobile else 360.0, mobile=mobile, expect_bands=2)

        sidebar.get_by_role("button", name="查看回程详情" if cn else "Backhaul Details").click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_be_visible()
        expect(dialog).to_contain_text("无线回程链路详情" if cn else "Wireless backhaul links")
        expect(dialog).not_to_contain_text("三频无线链路详情")
        expect(dialog).to_contain_text("0x03 / 0x03")

        if not mobile:
            align = page.evaluate("""() => {
                const dlg = document.querySelector('[data-bt10-modal="1"] [role="dialog"]');
                const heads = Array.from(dlg.querySelectorAll('[data-bt10-link-head="1"]')).map(el => el.getBoundingClientRect().height);
                const firstBoxes = Array.from(dlg.querySelectorAll('[data-bt10-link-box="1"]')).map(el => el.offsetTop);
                return { heads, firstBoxes };
            }""")
            assert len(align["heads"]) == 2 and len(align["firstBoxes"]) == 2, align
            assert max(align["heads"]) - min(align["heads"]) == 0, f"{mode}: dual-band head delta != 0: {align}"
            assert max(align["firstBoxes"]) - min(align["firstBoxes"]) == 0, f"{mode}: dual-band firstBox delta != 0: {align}"
            metrics[f"{mode}_head_h_delta"] = 0
            metrics[f"{mode}_first_box_offset_delta"] = 0

        drv = dialog.locator('details[data-bt10-section="driver"]')
        assert not drv.evaluate("el => el.open")
        drv.locator("summary").click()
        mask3 = "0x07 (3链: 6G+5G+2.4G)" if cn else "0x07 (3 links: 6G+5G+2.4G)"
        mask2 = "0x03 (2链: 6G+5G)" if cn else "0x03 (2 links: 6G+5G)"
        assert_driver_mask_rows(page, {
            "expected": mask3,
            "reported_assoc": mask2,
            "effective_assoc": mask2,
            "effective_active": mask2,
        }, mode)
        metrics[f"{mode}_mask_rows_ok"] = True

        dialog.get_by_role("button", name="关闭" if cn else "Close").click()
        expect(dialog).to_have_count(0)
        assert page.evaluate("document.body.style.overflow") == "auto"
        assert not errors, errors
        context.close()


def run_mobile_escaped_case(browser, lang: str, escaped_html: Path, metrics: dict):
    cn = lang == "CN"
    context, page, errors = make_context(
        browser, lang, {"width": 390, "height": 844}, escaped_html,
        payload_fn=lambda n: make_payload(0, rssi6=-53, rtt_us=2345) if n == 1 else make_payload(n, rssi6=-51, rtt_us=1987),
        sidebar_width=None, online="1", escaped_diag=True,
    )
    sidebar = page.locator('[data-bt10-card="1"]')
    expect(sidebar).to_contain_text("无线回程监控" if cn else "Wireless backhaul")
    sm = measure_sidebar(page)
    assert_sidebar_metrics(sm, f"mobile_escaped_{lang}", max_height=370.0, mobile=True)

    open_btn = sidebar.get_by_role("button", name="查看回程详情" if cn else "Backhaul Details")
    open_btn.click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text("无线回程链路详情" if cn else "Wireless backhaul links")
    expect(dialog).not_to_contain_text("三频无线链路详情")

    mob = page.evaluate("""() => {
        const overlay = document.querySelector('[data-bt10-modal="1"]');
        const dlg = overlay.querySelector('[role="dialog"]');
        const body = dlg.children[1];
        const closeRect = dlg.querySelector('.bt10-close-btn').getBoundingClientRect();
        const btns = Array.from(dlg.querySelectorAll('.bt10-btn')).map(b => ({
            text: b.textContent, h: b.getBoundingClientRect().height
        }));
        return {
            bodyOverflow: document.body.style.overflow,
            closeW: closeRect.width, closeH: closeRect.height,
            btns,
            bodyScrollW: body.scrollWidth, bodyClientW: body.clientWidth,
            docScrollW: document.documentElement.scrollWidth, innerW: window.innerWidth,
            text: dlg.innerText
        };
    }""")
    assert_no_bad_strings(mob["text"], f"mobile_escaped_{lang}_modal")
    assert mob["bodyOverflow"] == "hidden", mob
    assert mob["closeW"] >= 40.0 and mob["closeH"] >= 40.0, f"mobile close button too small: {mob}"
    assert all(b["h"] >= 40.0 for b in mob["btns"]), f"mobile modal buttons too short: {mob['btns']}"
    assert mob["bodyScrollW"] <= mob["bodyClientW"], mob
    assert mob["docScrollW"] <= mob["innerW"], mob
    metrics[f"mobile_{lang}_close_px"] = f"{mob['closeW']:.0f}x{mob['closeH']:.0f}"
    metrics[f"mobile_{lang}_min_btn_h"] = round(min([b["height"] for b in sm["buttons"]] + [b["h"] for b in mob["btns"]]), 1)

    # Verify 4 s polling also works on the Makefile-escaped copy.
    driver_details = dialog.locator('details[data-bt10-section="driver"]')
    driver_details.locator("summary").click()
    mask3 = "0x07 (3链: 6G+5G+2.4G)" if cn else "0x07 (3 links: 6G+5G+2.4G)"
    assert_driver_mask_rows(page, {
        "expected": mask3,
        "reported_assoc": mask3,
        "effective_assoc": mask3,
        "effective_active": mask3,
    }, f"mobile_3link_escaped_{lang}")
    page.evaluate("""() => {
        window.__overlayRef = document.querySelector('[data-bt10-modal="1"]');
        const body = window.__overlayRef.querySelector('[role="dialog"]').children[1];
        body.scrollTop = 160;
        window.__targetScroll = body.scrollTop;
    }""")
    expect(dialog).to_contain_text("-51 dBm", timeout=8000)
    same_overlay, preserved_scroll, target_scroll, still_open = page.evaluate("""() => {
        const cur = document.querySelector('[data-bt10-modal="1"]');
        const body = cur && cur.querySelector('[role="dialog"]').children[1];
        const drv = cur && cur.querySelector('details[data-bt10-section="driver"]');
        return [cur === window.__overlayRef, body ? body.scrollTop : -1, window.__targetScroll, !!(drv && drv.open)];
    }""")
    assert same_overlay and preserved_scroll == target_scroll and still_open

    dialog.get_by_role("button", name="关闭" if cn else "Close").click()
    expect(dialog).to_have_count(0)
    assert page.evaluate("document.body.style.overflow") == "auto"
    assert not errors, errors
    context.close()


def _build_ps_bundle(hist: list, extra_unknown: set[int] | None = None) -> dict:
    extra_unknown = extra_unknown or set()
    ps_hist = [None if (v is None or i in extra_unknown) else (i % 2) for i, v in enumerate(hist)]

    def agg(flag: int) -> dict:
        sub = [hist[i] for i, ps in enumerate(ps_hist) if ps == flag]
        rec = [v for v in sub if v is not None]
        return {
            "sent": len(sub),
            "received": len(rec),
            "over50": sum(1 for v in rec if v > 50),
            "p95_us": 1500 if len(rec) >= 20 else None,
        }

    return {"ps_history": ps_hist, "ps_off": agg(0), "ps_on": agg(1)}


def make_r1_fe_payload(case: str) -> dict:
    payload = make_payload(0)
    probe = payload["probe"]
    probe["start_uptime"] = probe["uptime"] - 120
    base_access = {
        "reason": "done",
        "unit": 0,
        "bss": 1,
        "ap_apsd": 1,
        "ap_wmm": 1,
        "bi_tu": 100,
        "dtim": 1,
        "ps": 1,
        "samples": 120,
        "ps_samples": 40,
        "apsd": 3,
        "rssi_dbm": -48,
        "sent": 120,
        "p95_us": 8320,
    }
    if case == "pure_skip":
        probe["received"] = 120
        probe["history"] = [2.2] * 120
        skipped = [15, 20, 21]
        hist = [None if i in skipped else 2.5 for i in range(120)]
        probe["access"] = {
            **base_access,
            "tx_sent": 117,
            "skipped": 3,
            "skipped_seq": skipped,
            "received": 117,
            "ps_max_us": 650000,
            "roam_count": 2,
            "history": hist,
            **_build_ps_bundle(hist),
        }
    elif case == "mixed_skip_loss":
        node_lost = {15, 40}
        probe["received"] = 118
        probe["history"] = [None if i in node_lost else 2.2 for i in range(120)]
        skipped = [15, 20, 21]
        real_lost = {40, 41}
        hist = [None if (i in skipped or i in real_lost) else 2.5 for i in range(120)]
        probe["access"] = {
            **base_access,
            "tx_sent": 117,
            "skipped": 3,
            "skipped_seq": skipped,
            "received": 115,
            "ps_max_us": 650000,
            "roam_count": 2,
            "history": hist,
            **_build_ps_bundle(hist, extra_unknown={71}),
        }
    elif case == "all_skip_done":
        probe["received"] = 120
        probe["history"] = [2.2] * 120
        probe["access"] = {
            **base_access,
            "reason": "done",
            "tx_sent": 0,
            "skipped": 120,
            "skipped_seq": list(range(120)),
            "received": 0,
            "p95_us": None,
            "ps_max_us": None,
            "roam_count": 0,
            "history": [None] * 120,
            "ps_history": [None] * 120,
        }
    else:
        raise ValueError(case)
    return payload


def run_r1_fe_access_cases(browser, escaped_html: Path, metrics: dict):
    console_errors = 0
    page_errors = 0
    layout_overflows = 0
    cases_passed = 0

    for vp_name, viewport in [("desktop_1440x900", {"width": 1440, "height": 900}), ("mobile_390x844", {"width": 390, "height": 844})]:
        for lang in ("CN", "EN"):
            cn = lang == "CN"
            labels = {
                "recv_sent": "接入应答 / 发送 / P95" if cn else "Access received / sent / P95",
                "skips": "本机抗尖峰跳拍" if cn else "Local spike-guard skips",
                "miss_seq": "缺失序号（从 0 起）" if cn else "Missing seq (zero-based)",
                "loss_runs": "缺失段数 / 最长连续缺失" if cn else "Loss runs / longest",
                "compare": "两路均缺失 / 仅节点 / 仅终端" if cn else "Missing on both / node only / client only",
                "ps_gap": "状态取样至发送最长间隔" if cn else "Max sample-to-send gap",
                "unknown_ps": "发包前状态未知的次数" if cn else "Unknown pre-send status",
                "roams": "期间漫游次数" if cn else "Roams during test",
                "no_tx": "本机未发出接入探测包，无法比较" if cn else "No client probes transmitted; cannot compare",
                "ignore_icmp": "不响应 ICMP" if cn else "ignore ICMP",
            }
            for case in ("pure_skip", "mixed_skip_loss", "all_skip_done"):
                tag = f"r1fe_{case}_{vp_name}_{lang}"
                context, page, errors = make_context(
                    browser, lang, viewport, escaped_html,
                    payload_fn=lambda n, c=case: make_r1_fe_payload(c),
                    sidebar_width=None, online="1", escaped_diag=True,
                )
                sidebar = page.locator('[data-bt10-card="1"]')
                expect(sidebar).to_contain_text("无线回程监控" if cn else "Wireless backhaul")
                sidebar.get_by_role("button", name="查看回程详情" if cn else "Backhaul Details").click()
                dialog = page.get_by_role("dialog")
                expect(dialog).to_be_visible()

                snap = page.evaluate("""() => {
                    const overlay = document.querySelector('[data-bt10-modal="1"]');
                    const dlg = overlay.querySelector('[role="dialog"]');
                    const body = dlg.children[1];
                    const kv = Array.from(dlg.querySelectorAll('.bt10-kv')).map(el => ({
                        k: el.children[0] ? el.children[0].textContent : '',
                        v: el.children[1] ? el.children[1].textContent : '',
                        rowOverflow: el.scrollWidth > el.clientWidth + 1,
                    }));
                    return {
                        kv,
                        text: dlg.innerText,
                        bodyOverflow: body.scrollWidth > body.clientWidth,
                        docOverflow: document.documentElement.scrollWidth > window.innerWidth,
                        rowOverflowCount: kv.filter(r => r.rowOverflow).length,
                    };
                }""")
                assert_no_bad_strings(snap["text"], tag)
                if snap["bodyOverflow"] or snap["docOverflow"] or snap["rowOverflowCount"] > 0:
                    layout_overflows += 1
                    raise AssertionError(f"{tag}: layout overflow detected: {snap}")

                kv_map: dict[str, list[str]] = {}
                for item in snap["kv"]:
                    kv_map.setdefault(item["k"], []).append(item["v"])

                if case == "pure_skip":
                    assert kv_map.get(labels["recv_sent"]) == ["117 / 117 / 8.32 ms"], (tag, kv_map)
                    assert kv_map.get(labels["skips"]) == ["3 (15, 20–21)"], (tag, kv_map)
                    assert kv_map.get(labels["ps_gap"]) == ["650 ms"], (tag, kv_map)
                    assert kv_map.get(labels["unknown_ps"]) == ["0"], (tag, kv_map)
                    assert kv_map.get(labels["roams"]) == ["2"], (tag, kv_map)
                    assert labels["miss_seq"] not in kv_map, (tag, kv_map)
                    assert labels["loss_runs"] not in kv_map, (tag, kv_map)
                    assert labels["compare"] not in kv_map, (tag, kv_map)
                elif case == "mixed_skip_loss":
                    assert kv_map.get(labels["recv_sent"]) == ["115 / 117 / 8.32 ms"], (tag, kv_map)
                    assert kv_map.get(labels["skips"]) == ["3 (15, 20–21)"], (tag, kv_map)
                    assert kv_map.get(labels["ps_gap"]) == ["650 ms"], (tag, kv_map)
                    assert kv_map.get(labels["unknown_ps"]) == ["3"], (tag, kv_map)
                    assert kv_map.get(labels["roams"]) == ["2"], (tag, kv_map)
                    assert kv_map.get(labels["miss_seq"]) == ["15, 40", "40–41"], (tag, kv_map)
                    assert kv_map.get(labels["loss_runs"]) == ["2 / 1", "1 / 2"], (tag, kv_map)
                    assert kv_map.get(labels["compare"]) == ["1 / 1 / 1"], (tag, kv_map)
                elif case == "all_skip_done":
                    assert kv_map.get(labels["recv_sent"]) == ["0 / 0 / —"], (tag, kv_map)
                    assert kv_map.get(labels["skips"]) == ["120 (0–119)"], (tag, kv_map)
                    assert labels["no_tx"] in snap["text"], (tag, snap["text"])
                    assert labels["ignore_icmp"] not in snap["text"], (tag, snap["text"])
                    assert labels["miss_seq"] not in kv_map, (tag, kv_map)
                    assert labels["loss_runs"] not in kv_map, (tag, kv_map)
                    assert labels["compare"] not in kv_map, (tag, kv_map)

                for err in errors:
                    if err.startswith("console:"):
                        console_errors += 1
                    elif err.startswith("pageerror:"):
                        page_errors += 1
                assert not errors, (tag, errors)
                cases_passed += 1
                context.close()

    metrics["consoleErrors"] = console_errors
    metrics["pageErrors"] = page_errors
    metrics["r1_fe_layout_overflows"] = layout_overflows
    metrics["r1_fe_cases_passed"] = cases_passed


if __name__ == "__main__":
    src_html = WWW / "aimesh/aimesh_topology.html"
    metrics = {}
    with tempfile.TemporaryDirectory(prefix="bt10-bh-browser-") as td:
        escaped_html = verify_static_and_preescape(src_html, Path(td))
        metrics["escaped_non_ascii_remaining"] = 0
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
            run_desktop_full_case(browser, "CN", src_html, metrics, escaped_diag=False)
            run_desktop_full_case(browser, "EN", src_html, metrics, escaped_diag=False)
            run_desktop_full_case(browser, "CN", escaped_html, metrics, escaped_diag=True, tag="_escaped")
            run_narrow_300_cases(browser, src_html, metrics)
            run_edge_disabled_and_missing_cases(browser, src_html, metrics)
            run_two_link_mlo_cases(browser, src_html, escaped_html, metrics)
            run_mobile_escaped_case(browser, "CN", escaped_html, metrics)
            run_mobile_escaped_case(browser, "EN", escaped_html, metrics)
            run_r1_fe_access_cases(browser, escaped_html, metrics)
            browser.close()
    print("METRICS:", metrics)
    print("PASS Chromium AiMesh backhaul summary + modal (real ASUSWRT CSS, 334px/300px/1440x900/mobile, CN/EN, Makefile \\uXXXX escaped copy, aligned tri-band headers, disabled styles, muted missing pills, body scroll lock, zero-flicker poll, Stage R1-FE access telemetry, diag jump):", WWW)
