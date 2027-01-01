"""Offline Chromium verification of the redesigned BT10 AiMesh backhaul summary card and detail modal.

Optional argument: path to staged/extracted www directory (defaults to repo www).
Loads real ASUSWRT stylesheets (index_style.css, form_style.css, aimesh/aimesh_topology.css)
and verifies:
- Static security checks (0 innerHTML/insertAdjacentHTML/.html(/eval/inline onclick=).
- Pure ASCII inside BT10_BACKHAUL_BEGIN..END + www/Makefile:315 \\u%04x pre-escaping (0 non-ASCII).
- Complete removal of duplicate 120 s probe bar inside the modal (0 #bt10-bh-probe / probe DOM / copy)
  and strictly 0 requests to /bt10_probe.cgi across every interaction and 4 s poll cycle.
- Multi-viewport layout matrix: 1440x900, 1366x768, 1280x720, 1280x768, and 390x844 in CN and EN.
- Default collapsed desktop zero-scrollbar hard gate: scrollHeight <= clientHeight across all
  desktop viewports (1440x900, 1366x768, 1280x720, 1280x768) for both 2-link idle healthy and
  3-link tri-band MLO, plus positive non-overlapping vertical gap between link cards and bottom drawer.
- Zero horizontal overflow on all viewports including 390x844 mobile.
- Flex anti-collapse guard (.bt10-body > * { flex: 0 0 auto }): Hero & Link cards never shrink
  when expanding the engineering drawer or scrolling on mobile.
- All 5 redesigned states: idle healthy (0 false-alarm copy), active shaping, degraded single-link,
  read-only global mode, tri-band MLO, plus offline & missing link.verified neutral muted pills.
- 4-Tab engineering drawer switching + 4 s live polling preserving drawer open, active tab,
  and exact scrollTop without flicker.
- Smart Haul segmented capsule toggle (including disabled opacity/cursor check), MAC copy
  feedback, ESC / backdrop / X / close() scroll lock restoration, and Diagnostics jump from both
  modal top-right header button and AiMesh sidebar dual buttons.
- consoleErrors == 0, pageErrors == 0, and probeRequests == 0 across all browser contexts.
"""
import json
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
NODE = "02:11:22:33:55:00"
MLD = "02:11:22:33:55:09"
OTHER = "02:11:22:33:44:CC"
NODE_KEY = NODE.lower().replace(":", "")
MLD_KEY = MLD.lower().replace(":", "")
BAD_STRINGS = ("undefined", "NaN", "[object Object]", "\\u", "&#", "\ufffd")
FORBIDDEN_PROBE_TEXT = (
    "120 秒回程与接入短测",
    "开始 120 秒短测",
    "120 s Backhaul & Access Test",
    "Run 120 s Test",
    "probe tests",
    "短测功能",
)


def extract_block(html: str) -> str:
    start = html.index("// BT10_BACKHAUL_BEGIN")
    end = html.index("// BT10_BACKHAUL_END", start)
    return html[start:end + len("// BT10_BACKHAUL_END")]


def assert_no_bad_strings(text: str, label: str):
    for bad in BAD_STRINGS:
        assert bad not in text, f"{label}: found forbidden string {bad!r} in {text[:240]!r}"


def verify_static_and_preescape(src_html: Path, tmp_dir: Path) -> Path:
    raw_bytes = src_html.read_bytes()
    assert not raw_bytes.startswith(b"\xef\xbb\xbf"), "aimesh_topology.html has UTF-8 BOM"
    assert b"\r\n" not in raw_bytes, "aimesh_topology.html has CRLF"
    raw = raw_bytes.decode("utf-8")
    block = extract_block(raw)
    forbidden = [
        (r"innerHTML", "innerHTML"),
        (r"insertAdjacentHTML", "insertAdjacentHTML"),
        (r"\.html\s*\(", ".html("),
        (r"document\.write", "document.write"),
        (r"\beval\s*\(", "eval("),
        (r"<[^>]*\bonclick\s*=", "inline onclick="),
        (r"bt10_probe\.cgi", "bt10_probe.cgi"),
        (r"bt10-bh-probe|data-bt10-probe-|bt10-probe-card|bt10-sparkline|probe_result", "legacy probe UI"),
    ]
    for pattern, name in forbidden:
        assert not re.search(pattern, block, re.IGNORECASE), f"forbidden pattern in BT10_BACKHAUL block: {name}"

    block_non_ascii = sum(1 for b in block.encode("utf-8") if b >= 0x80)
    assert block_non_ascii == 0, f"BT10_BACKHAUL block must have 0 non-ASCII bytes, found {block_non_ascii}"

    for lineno, line in enumerate(block.splitlines(), 1):
        if line.lstrip().startswith("//"):
            assert all(ord(ch) <= 127 for ch in line), f"non-ASCII in JS comment at block line {lineno}: {line}"

    escaped_copy = tmp_dir / "aimesh_topology.escaped.html"
    escaped_copy.write_bytes(raw_bytes)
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

    remaining = sum(1 for b in escaped_copy.read_bytes() if b >= 0x80)
    assert remaining == 0, f"expected 0 non-ASCII after Makefile pre-escape, found {remaining}"
    return escaped_copy


def make_idle_payload(tick: int = 0, rssi6: int = -53, rtt_us: int = 9911, configured: bool | None = True, with_legacy_probe: bool = False) -> dict:
    uptime = 48204 + tick * 4
    probe = None
    if with_legacy_probe:
        probe = {
            "mac": NODE, "uptime": uptime - 20, "start_uptime": uptime - 140, "running": 0,
            "sent": 120, "received": 119, "accel": 1, "p95": 11.42, "p99": 18.65, "jitter": 1.48,
            "cpu": 14.2, "softdrops": 0, "squeeze": 4, "squeeze_cpu": [1, 2, 1, 0],
            "history": [None if i == 74 else 8.2 for i in range(120)],
        }
    return {
        "uptime": uptime,
        "configured": configured,
        "channels": ["6g37/320", "48/160", "0"],
        "smart": {
            "uptime": uptime - 4,
            "enabled": 1 if configured else 0,
            "nodes": [{
                "mac": NODE, "mld": MLD, "control": 1, "pending": 0,
                "scb": "ok", "scb_tries": 2, "scb_exact": 2, "scb_zero": 0, "scb_alias": 0,
                "scb_foreign": 0, "scb_local": 0, "scb_io": 0, "scb_bad": 0,
                "expected": 3, "expected_count": 2, "maps": "full",
                "reported_assoc": 3, "reported_assoc_count": 2,
                "effective_assoc": 3, "effective_assoc_count": 2,
                "effective_active": 3, "effective_active_count": 2,
                "assoc": 3, "active": 3,
                "rtt_us": rtt_us, "rtt_tail_us": 8756, "rtt_n": 12,
                "reason": "low_traffic" if configured else "disabled", "hits": 0, "wait": 0,
                "links": [
                    {
                        "id": 0, "unit": 0, "band": 6, "bss": 0,
                        "bssid": "02:11:22:33:44:10", "sta": "02:11:22:33:55:10",
                        "channel": 37, "bw": 320, "rssi": rssi6, "rssi_src": "sta",
                        "txop": 95, "obss": 0, "assoc": 3, "active": 3,
                        "msi": "primary", "verified": 1, "reason": "low_traffic",
                        "tx_phy": 6125000, "tx_mcs": 10, "tx_nss": 3, "tx_gi": 1600,
                        "rx_phy": 3266660, "rx_mcs": 8, "rx_nss": 4, "rx_gi": 1600,
                        "ms": 4000, "stats_src": "sta", "tx_bytes": 302, "rx_bytes": 229,
                        "tx_pkts": 4, "rx_pkts": 3, "successes": 4, "retries": 0, "drops": 0,
                        "sample_ms": 24023, "sample_frames": 9, "sample_successes": 9,
                        "sample_drops": 0, "sample_retries": 0, "windows": 1, "tid_dl": 255, "tid_ul": 255,
                    },
                    {
                        "id": 1, "unit": 1, "band": 5, "bss": 0,
                        "bssid": "02:11:22:33:44:14", "sta": "02:11:22:33:55:14",
                        "channel": 48, "bw": 160, "rssi": -38, "rssi_src": "sta",
                        "txop": 53, "obss": 10, "assoc": 3, "active": 3,
                        "msi": "secondary", "verified": 1, "lookup": "assoc", "reason": "low_traffic",
                        "tx_phy": 3402770, "tx_mcs": 11, "tx_nss": 3, "tx_gi": 1600,
                        "ms": 4000, "stats_src": "sta", "rx_bytes": 0, "tx_pkts": 0, "rx_pkts": 0,
                        "successes": 0, "retries": 0, "drops": 0,
                        "sample_ms": 24023, "sample_frames": 8, "sample_successes": 8,
                        "sample_drops": 0, "sample_retries": 0, "windows": 0, "tid_dl": 255, "tid_ul": 255,
                    },
                ],
            }],
        },
        "queues": [{
            "group": f"d{NODE_KEY}-{MLD_KEY}-3", "dev": "wds0.0.1", "state": "observing", "reason": "idle",
            "rtt_us": rtt_us, "rtt_p95_us": 8756, "rtt_n": 12, "qos": 0, "coexist": 1,
            "rate_kbit": 0, "tx_kbit": 1, "q_kbit": 0, "active_mask": 3, "dt_ms": 2000,
            "tx_bytes": 302, "q_bytes": 0, "backlog": 0, "drops": 0, "air_us": 140,
            "local_busy": 0, "air_busy": 0, "share_pct": 100,
        }],
        "probe": probe,
    }


def make_active_shaping_payload() -> dict:
    p = make_idle_payload(0)
    p["uptime"] = 51902
    p["smart"]["uptime"] = 51900
    n = p["smart"]["nodes"][0]
    n["rtt_us"] = 12420
    n["rtt_tail_us"] = 16840
    n["rtt_n"] = 15
    n["reason"] = "ready"
    n["links"][0].update({
        "rssi": -52, "rssi_src": "scb", "txop": 64, "obss": 2, "reason": "ready",
        "tx_phy": 7205880, "tx_mcs": 12, "tx_nss": 3, "tx_gi": 800,
        "rx_phy": 4323520, "rx_mcs": 10, "rx_nss": 4, "rx_gi": 800,
        "tx_bytes": 545000000, "rx_bytes": 62000000, "retry": 2, "exhausted": 0, "stability": 96, "windows": 3,
    })
    n["links"][1].update({
        "rssi": -39, "rssi_src": "scb", "txop": 46, "obss": 12, "reason": "ready",
        "tx_phy": 3602940, "tx_mcs": 11, "tx_nss": 3, "tx_gi": 800,
        "rx_phy": 2401960, "rx_mcs": 9, "rx_nss": 3, "rx_gi": 1600,
        "tx_bytes": 194000000, "rx_bytes": 28500000, "retry": 4, "exhausted": 0, "stability": 91, "windows": 3,
    })
    p["queues"] = [{
        "group": f"d{NODE_KEY}-{MLD_KEY}-3", "dev": "wds0.0.1", "state": "regulating", "reason": "hold",
        "rtt_us": 12420, "rtt_p95_us": 16840, "rtt_n": 15, "qos": 1, "coexist": 2,
        "rate_kbit": 1380000, "tx_kbit": 1324000, "q_kbit": 1309000,
        "coverage_pct": 99, "cov30": 98, "cov_n": 14, "direct": 0, "active_mask": 3,
        "dt_ms": 2000, "tx_bytes": 331000000, "q_bytes": 327250000,
        "backlog": 42800, "drops": 3, "air_us": 11840, "local_busy": 1, "air_busy": 0, "share_pct": 100,
    }]
    return p


def make_degraded_payload() -> dict:
    p = make_idle_payload(0)
    p["uptime"] = 54128
    p["smart"]["uptime"] = 54125
    n = p["smart"]["nodes"][0]
    n.update({
        "maps": "partial", "effective_active": 2, "effective_active_count": 1, "active": 2,
        "rtt_us": 28640, "rtt_tail_us": 46200, "rtt_n": 14, "reason": "partial_active", "hits": 2, "wait": 3,
    })
    n["links"][0].update({
        "rssi": -83, "rssi_src": "last", "txop": 88, "obss": 0, "active": 2,
        "verified": 0, "reason": "unstable", "tx_phy": 0, "rx_phy": 0,
        "tx_mcs": None, "tx_nss": None, "rx_mcs": None, "rx_nss": None,
        "tx_bytes": 0, "rx_bytes": 0, "retry": 26, "exhausted": 4, "stability": 48, "windows": 2,
    })
    n["links"][1].update({
        "rssi": -73, "rssi_src": "scb", "txop": 34, "obss": 36, "active": 2,
        "verified": 1, "reason": "ready", "tx_phy": 1441170, "tx_mcs": 7, "tx_nss": 2, "tx_gi": 1600,
        "rx_phy": 1080880, "rx_mcs": 6, "rx_nss": 2, "rx_gi": 1600,
        "tx_bytes": 92000000, "rx_bytes": 14800000, "retry": 11, "exhausted": 1, "stability": 74, "windows": 3,
    })
    p["queues"] = [{
        "group": f"d{NODE_KEY}-{MLD_KEY}-2", "dev": "wds1.0.1", "state": "probing", "reason": "trial",
        "rtt_us": 28640, "rtt_p95_us": 46200, "rtt_n": 14, "qos": 0, "coexist": 3,
        "rate_kbit": 420000, "tx_kbit": 398000, "q_kbit": 392000,
        "coverage_pct": 98, "cov30": 96, "cov_n": 3, "direct": 0, "active_mask": 2,
        "dt_ms": 2000, "tx_bytes": 99500000, "q_bytes": 98000000,
        "backlog": 118400, "drops": 12, "air_us": 34200, "local_busy": 1, "air_busy": 1, "share_pct": 100,
    }]
    return p


def make_triband_payload(tick: int = 0, rssi6: int = -51, rtt_us: int = 8340, with_legacy_probe: bool = False) -> dict:
    p = make_idle_payload(tick, rssi6=rssi6, rtt_us=rtt_us, with_legacy_probe=with_legacy_probe)
    p["channels"] = ["6g37/320", "48/160", "6/40"]
    n = p["smart"]["nodes"][0]
    n.update({
        "scb": "scb_zero", "scb_tries": 3, "scb_exact": 0, "scb_zero": 3,
        "expected": 7, "expected_count": 3, "reported_assoc": 7, "reported_assoc_count": 3,
        "effective_assoc": 7, "effective_assoc_count": 3, "effective_active": 7, "effective_active_count": 3,
        "assoc": 7, "active": 7, "reason": "ready", "rtt_tail_us": 9120, "rtt_n": 15,
    })
    n["links"][0].update({"assoc": 7, "active": 7, "reason": "ready", "tx_bytes": 120000000, "rx_bytes": 18500000, "retry": 1, "exhausted": 0, "stability": 97, "windows": 3})
    n["links"][1].update({"assoc": 7, "active": 7, "reason": "ready", "rssi": -41, "txop": 61, "obss": 9, "rx_phy": 2161760, "rx_mcs": 9, "rx_nss": 3, "rx_gi": 1600, "tx_bytes": 42000000, "rx_bytes": 6200000, "retry": 2, "exhausted": 0, "stability": 93, "windows": 3})
    n["links"].append({
        "id": 2, "unit": 2, "band": 2, "bss": 0,
        "bssid": "02:11:22:33:44:18", "sta": "02:11:22:33:55:18",
        "channel": 6, "bw": 40, "rssi": -34, "rssi_src": "sta",
        "txop": 48, "obss": 24, "assoc": 7, "active": 7,
        "msi": "secondary", "verified": 1, "lookup": "assoc", "reason": "ready",
        "tx_phy": 573500, "tx_mcs": 11, "tx_nss": 2, "tx_gi": 800,
        "rx_phy": 458800, "rx_mcs": 9, "rx_nss": 2, "rx_gi": 800,
        "ms": 4000, "stats_src": "sta", "tx_bytes": 2800000, "rx_bytes": 940000,
        "tx_pkts": 2100, "rx_pkts": 780, "retry": 5, "exhausted": 0, "stability": 88, "windows": 3, "tid_dl": 255, "tid_ul": 255,
    })
    p["queues"][0].update({"group": f"d{NODE_KEY}-{MLD_KEY}-7", "active_mask": 7, "rtt_p95_us": 9120, "rtt_n": 15, "tx_kbit": 329600, "reason": "latency"})
    return p


def make_missing_verified_payload() -> dict:
    return {
        "uptime": 3000, "configured": False, "channels": [0, "", None],
        "smart": {
            "uptime": 2999, "enabled": 0,
            "nodes": [{
                "mac": NODE, "mld": "00:00:00:00:00:00",
                "control": None, "pending": None, "reason": "disabled",
                "expected": 7, "maps": "unknown", "scb": "no_scb",
                "links": [
                    {"id": 0, "unit": 0, "band": 6, "bss": 0, "verified": None},
                    {"id": 1, "unit": 1, "band": 5, "bss": 0},
                    {"id": 2, "unit": 2, "band": 2, "bss": 0, "verified": 0},
                ],
            }],
        },
        "queues": [], "probe": None,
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
window.__copiedText = "";
if (navigator.clipboard) {{
  try {{ Object.defineProperty(navigator, "clipboard", {{ value: {{ writeText: function(s) {{ window.__copiedText = s; return Promise.resolve(); }} }}, configurable: true }}); }} catch(_) {{}}
}}
</script>
<script>{block}</script>
<script>window.bt10Backhaul.select("network");</script>
</body></html>"""


def make_context(browser, lang: str, viewport: dict, html_source: Path, payload_fn, counters: dict,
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
                txt = body_bytes.decode("utf-8-sig")
                body_bytes = "".join(f"\\u{ord(ch):04x}" if ord(ch) > 127 else ch for ch in txt).encode("ascii")
            return req.fulfill(content_type="text/javascript; charset=utf-8", body=body_bytes)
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
            return req.fulfill(content_type="application/json", body=json.dumps(payload_fn(polls["n"])))
        if "bt10_probe" in path:
            counters["probeRequests"] += 1
            errors.append(f"forbidden_probe_request:{r.method}:{path}")
            return req.abort()
        if path == "/bt10_diag.cgi":
            return req.fulfill(content_type="application/json", body=json.dumps({"ok": True, "state": "idle"}))
        errors.append("unexpected:" + r.url)
        return req.abort()

    page.route("**/*", route)
    page.goto(ORIGIN + "/aimesh_shell.html")
    return context, page, errors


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
            };
        });
        return {
            width: cr.width, height: cr.height,
            scrollWidth: card.scrollWidth, clientWidth: card.clientWidth,
            docScrollWidth: document.documentElement.scrollWidth, innerWidth: window.innerWidth,
            styleCount: document.querySelectorAll('style[data-bt10-style="1"]').length,
            buttons: btns, bandRows, text: card.innerText
        };
    }""")


def assert_sidebar_metrics(m: dict, label: str, max_height: float, mobile: bool = False, expect_bands: int = 2):
    assert_no_bad_strings(m["text"], label)
    assert m["styleCount"] == 1, f"{label}: expected 1 style tag, got {m['styleCount']}"
    assert m["height"] <= max_height, f"{label}: sidebar height {m['height']:.1f}px > {max_height}px"
    assert m["scrollWidth"] <= m["clientWidth"], f"{label}: card overflow {m['scrollWidth']} > {m['clientWidth']}"
    assert m["docScrollWidth"] <= m["innerWidth"], f"{label}: doc overflow {m['docScrollWidth']} > {m['innerWidth']}"
    btns = m["buttons"]
    assert len(btns) == 2, f"{label}: expected 2 buttons, got {btns}"
    assert abs(btns[0]["top"] - btns[1]["top"]) <= 1.0, f"{label}: buttons not aligned: {btns}"
    assert abs(btns[0]["width"] - btns[1]["width"]) <= 2.0, f"{label}: button widths unequal: {btns}"
    for b in btns:
        assert b["scrollWidth"] <= b["clientWidth"] + 1, f"{label}: button clipped: {b}"
        if mobile:
            assert b["height"] >= 40.0, f"{label}: mobile button < 40px: {b}"
    assert len(m["bandRows"]) == expect_bands, f"{label}: expected {expect_bands} band rows, got {len(m['bandRows'])}"


def measure_modal_layout(page) -> dict:
    return page.evaluate("""() => {
        const overlay = document.querySelector('[data-bt10-modal="1"]');
        const dlg = overlay.querySelector('[role="dialog"]');
        const body = dlg.querySelector('[data-bt10-modal-body="1"]');
        const hero = dlg.querySelector('[data-bt10-hero="1"]');
        const linksSlot = dlg.querySelector('[data-bt10-links-slot="1"]');
        const drawer = dlg.querySelector('details[data-bt10-section="driver"]');
        const links = Array.from(dlg.querySelectorAll('[data-bt10-link-card="1"]'));
        const dr = dlg.getBoundingClientRect();
        const hr = hero.getBoundingClientRect();
        const lr = linksSlot.getBoundingClientRect();
        const dwr = drawer.getBoundingClientRect();
        const probeNodes = dlg.querySelectorAll('#bt10-bh-probe,[data-bt10-probe-card],[data-bt10-probe-run],[data-bt10-probe-toggle],.bt10-probe-card,.bt10-probe-bar,.bt10-sparkline-box,.bt10-layer3').length;
        const diagLink = dlg.querySelector('[data-bt10-diag-link="1"]');
        return {
            bodyOverflow: document.body.style.overflow,
            overscroll: getComputedStyle(body).overscrollBehaviorY || getComputedStyle(body).overscrollBehavior,
            dialogW: Math.round(dr.width),
            dialogH: Math.round(dr.height),
            scrollHeight: body.scrollHeight,
            clientHeight: body.clientHeight,
            bodyScrollW: body.scrollWidth,
            bodyClientW: body.clientWidth,
            docScrollW: document.documentElement.scrollWidth,
            innerW: window.innerWidth,
            heroH: Math.round(hr.height),
            linksH: links.map(x => Math.round(x.getBoundingClientRect().height)),
            heroToLinksGap: Math.round(lr.top - hr.bottom),
            linksToDrawerGap: Math.round(dwr.top - lr.bottom),
            drawerDirectChild: drawer.parentElement === body,
            probeNodes,
            hasDiagLink: !!diagLink,
            diagHref: diagLink ? diagLink.getAttribute('href') : '',
            text: dlg.innerText,
        };
    }""")


def assert_no_probe_and_clean_gaps(m: dict, label: str, expect_diag_link: bool = True):
    assert_no_bad_strings(m["text"], label)
    assert m["probeNodes"] == 0, f"{label}: found leftover probe/layer3 DOM nodes: {m['probeNodes']}"
    for bad in FORBIDDEN_PROBE_TEXT:
        assert bad not in m["text"], f"{label}: found forbidden probe copy {bad!r}"
    assert m["drawerDirectChild"], f"{label}: engineering drawer must sit directly inside modal body"
    assert 8 <= m["heroToLinksGap"] <= 24, f"{label}: unexpected hero->links gap {m['heroToLinksGap']}px"
    assert 8 <= m["linksToDrawerGap"] <= 24, f"{label}: unexpected links->drawer gap {m['linksToDrawerGap']}px"
    if expect_diag_link:
        assert m["hasDiagLink"], f"{label}: missing top-right Diagnostics link"
        assert "/Main_WirelessDiag_Content.asp?noWrapper#node=" in m["diagHref"], m["diagHref"]


def record_errors(errors: list, counters: dict):
    for err in errors:
        if err.startswith("console:"):
            counters["consoleErrors"] += 1
        elif err.startswith("pageerror:"):
            counters["pageErrors"] += 1
    assert not errors, f"Unexpected browser errors: {errors}"


def run_viewport_zero_scroll_and_anticollapse(browser, html_source: Path, metrics: dict, counters: dict):
    """Hard gate: 1440x900, 1366x768, 1280x720, 1280x768 zero vertical scrollbar (2-link + 3-link), 390x844 zero horizontal overflow, clean spacing, anti-collapse."""
    desktop_vps = [
        ("1440x900", {"width": 1440, "height": 900}),
        ("1366x768", {"width": 1366, "height": 768}),
        ("1280x720", {"width": 1280, "height": 720}),
        ("1280x768", {"width": 1280, "height": 768}),
    ]
    all_vps = desktop_vps + [("390x844", {"width": 390, "height": 844})]
    matrix = [
        ("idle_2link", lambda tick: make_idle_payload(tick, with_legacy_probe=True), False),
        ("triband_3link", lambda tick: make_triband_payload(tick, with_legacy_probe=True), True),
    ]
    for scene_name, factory, _is_tri in matrix:
        for vp_name, vp in all_vps:
            for lang in ("CN", "EN"):
                cn = lang == "CN"
                context, page, errors = make_context(
                    browser, lang, vp, html_source,
                    payload_fn=lambda n, f=factory: f(0),
                    counters=counters,
                    sidebar_width=None, online="1", escaped_diag=True,
                )
                sidebar = page.locator('[data-bt10-card="1"]')
                expect(sidebar).to_contain_text("无线回程监控" if cn else "Wireless backhaul")
                sidebar.get_by_role("button", name="查看回程详情" if cn else "Backhaul Details").click()
                dialog = page.get_by_role("dialog")
                expect(dialog).to_be_visible()
                page.wait_for_timeout(240)

                m0 = measure_modal_layout(page)
                assert_no_probe_and_clean_gaps(m0, f"{scene_name}_{vp_name}_{lang}")
                assert m0["bodyOverflow"] == "hidden"
                assert "contain" in m0["overscroll"]
                assert m0["bodyScrollW"] <= m0["bodyClientW"], f"{scene_name}_{vp_name}_{lang} body h-overflow: {m0}"
                assert m0["docScrollW"] <= m0["innerW"], f"{scene_name}_{vp_name}_{lang} doc h-overflow: {m0}"

                if scene_name == "idle_2link":
                    for bad in ("无法证实", "业务样本不足", "Unproven", "Too little traffic"):
                        assert bad not in m0["text"], f"{scene_name}_{vp_name}_{lang} false alarm text: {bad}"
                    expect(dialog).to_contain_text("9.9")
                    expect(dialog).to_contain_text("6,125")
                    expect(dialog).to_contain_text("3,403")
                    expect(dialog).to_contain_text("空闲旁路" if cn else "Fastpath")
                    expect(dialog).to_contain_text("就绪待命" if cn else "Ready")
                else:
                    expect(dialog).to_contain_text("三链并行" if cn else "Tri-Link")
                    assert len(m0["linksH"]) == 3

                if vp_name != "390x844":
                    assert m0["scrollHeight"] <= m0["clientHeight"], (
                        f"{scene_name}_{vp_name}_{lang}: desktop default modal must have ZERO vertical scrollbar! "
                        f"scrollHeight={m0['scrollHeight']} > clientHeight={m0['clientHeight']}"
                    )
                    metrics[f"{scene_name}_{vp_name}_{lang}_scrollH_clientH"] = f"{m0['scrollHeight']}/{m0['clientHeight']}"
                    metrics[f"{scene_name}_{vp_name}_{lang}_linksDrawerGapPx"] = m0["linksToDrawerGap"]
                else:
                    metrics[f"{scene_name}_{vp_name}_{lang}_hOverflow"] = False
                    mob = page.evaluate("""() => {
                        const dlg = document.querySelector('[role="dialog"]');
                        const closeBtn = dlg.querySelector('.bt10-close-btn').getBoundingClientRect();
                        const autoBtn = dlg.querySelector('[data-bt10-sh-mode="auto"]').getBoundingClientRect();
                        const diagLink = dlg.querySelector('[data-bt10-diag-link="1"]').getBoundingClientRect();
                        return {
                            closeW: Math.round(closeBtn.width), closeH: Math.round(closeBtn.height),
                            autoH: Math.round(autoBtn.height), diagH: Math.round(diagLink.height)
                        };
                    }""")
                    assert mob["closeW"] >= 36 and mob["closeH"] >= 36 and mob["autoH"] >= 36 and mob["diagH"] >= 36, mob

                # Anti-collapse check: expand engineering drawer & verify Hero and Link cards keep exact heights!
                drv = dialog.locator('details[data-bt10-section="driver"]')
                assert not drv.evaluate("el => el.open")
                drv.locator("summary").click()
                assert drv.evaluate("el => el.open")
                m1 = measure_modal_layout(page)
                assert m1["heroH"] == m0["heroH"], f"{scene_name}_{vp_name}_{lang}: hero collapsed {m0['heroH']} -> {m1['heroH']}"
                assert m1["linksH"] == m0["linksH"], f"{scene_name}_{vp_name}_{lang}: link cards collapsed {m0['linksH']} -> {m1['linksH']}"
                assert m1["bodyScrollW"] <= m1["bodyClientW"], f"{scene_name}_{vp_name}_{lang} expanded h-overflow"
                assert m1["docScrollW"] <= m1["innerW"], f"{scene_name}_{vp_name}_{lang} expanded doc h-overflow"

                record_errors(errors, counters)
                context.close()


def run_commercial_states_and_interactions(browser, html_source: Path, metrics: dict, counters: dict):
    """Verify active shaping, degraded single-link, read-only mode, 4-tab switch + 4s poll preservation, Smart Haul switch, MAC copy, Esc/backdrop/X/close, and Diagnostics jumps."""
    # 1. Active Shaping, Degraded Single-Link, Read-Only in CN & EN on 1440x900 and 1280x720
    for vp_name, vp in [("1440x900", {"width": 1440, "height": 900}), ("1280x720", {"width": 1280, "height": 720})]:
        for lang in ("CN", "EN"):
            cn = lang == "CN"
            for st_name, pl_fn, must_have in [
                ("active_shaping", make_active_shaping_payload,
                 ["1,380", "主动整形中" if cn else "Shaping active", "98%", "高负载" if cn else "High Load", "7,206"]),
                ("degraded_single", make_degraded_payload,
                 ["单链降级" if cn else "Single-Link Degraded", "冷却 3 周期" if cn else "Cooldown 3", "420", "暂停调度" if cn else "Paused", "-83 dBm", "等待链路恢复" if cn else "Awaiting recovery"]),
                ("readonly", lambda: make_idle_payload(0, configured=False),
                 ["只读监测" if cn else "Read-only", "6,125"]),
            ]:
                ctx, page, errors = make_context(
                    browser, lang, vp, html_source,
                    payload_fn=lambda n, f=pl_fn: f(), counters=counters, sidebar_width=None, online="1", escaped_diag=True,
                )
                page.locator('[data-bt10-card="1"] button').first.click()
                dlg = page.get_by_role("dialog")
                expect(dlg).to_be_visible()
                page.wait_for_timeout(240)
                m = measure_modal_layout(page)
                assert_no_probe_and_clean_gaps(m, f"{st_name}_{vp_name}_{lang}")
                assert m["scrollHeight"] <= m["clientHeight"], f"{st_name}_{vp_name}_{lang}: v-scroll {m['scrollHeight']}/{m['clientHeight']}"
                assert m["bodyScrollW"] <= m["bodyClientW"] and m["docScrollW"] <= m["innerW"]
                for s in must_have:
                    assert s in m["text"], f"{st_name}_{vp_name}_{lang} missing {s!r}"
                if st_name == "readonly":
                    assert dlg.locator('[data-bt10-sh-mode="readonly"]').get_attribute("aria-pressed") == "true"
                    assert dlg.locator('[data-bt10-sh-mode="auto"]').get_attribute("aria-pressed") == "false"
                record_errors(errors, counters)
                ctx.close()

    # 2. Full interactive flow in CN & EN: 4 Tabs + 4s Poll preservation + Smart Haul capsule + MAC copy + Close paths + Modal & Sidebar Diag jumps
    for lang in ("CN", "EN"):
        cn = lang == "CN"
        mode_state = {"configured": True}
        def dynamic_payload(n):
            pl = make_triband_payload(
                tick=n,
                rssi6=-53 if n == 1 else -51,
                rtt_us=8340 if n == 1 else 7120,
                with_legacy_probe=True,
            )
            pl["configured"] = mode_state["configured"]
            pl["smart"]["enabled"] = 1 if mode_state["configured"] else 0
            if not mode_state["configured"]:
                pl["smart"]["nodes"][0]["reason"] = "disabled"
            return pl

        ctx, page, errors = make_context(
            browser, lang, {"width": 1440, "height": 900}, html_source,
            payload_fn=dynamic_payload, counters=counters, sidebar_width=None, online="1", escaped_diag=True,
        )
        sidebar = page.locator('[data-bt10-card="1"]')
        expect(sidebar).to_contain_text("-53 dBm")
        sm = measure_sidebar(page)
        assert_sidebar_metrics(sm, f"desktop_334px_{lang}", max_height=360.0, mobile=False, expect_bands=3)

        assert page.evaluate("document.body.style.overflow") == "auto"
        open_btn = sidebar.get_by_role("button", name="查看回程详情" if cn else "Backhaul Details")
        open_btn.click()
        dlg = page.get_by_role("dialog")
        expect(dlg).to_be_visible()

        # MAC copy feedback + restore
        mac_btn = dlg.locator('[data-bt10-mac-copy="1"]')
        mac_btn.click()
        expect(mac_btn).to_contain_text("已复制" if cn else "Copied")
        assert page.evaluate("window.__copiedText") == NODE

        # Expand drawer, verify all 4 tabs, leave on 'links', set scrollTop, wait for 4s poll!
        drv = dlg.locator('details[data-bt10-section="driver"]')
        drv.locator("summary").click()
        assert drv.evaluate("el => el.open")
        expect(drv).to_contain_text("SCB 地址未回填（已由逐站核验）" if cn else "SCB address absent (STA-verified)")
        mask3 = "0x07 (3链: 6G+5G+2.4G)" if cn else "0x07 (3 links: 6G+5G+2.4G)"
        for k in ("expected", "reported_assoc", "effective_assoc", "effective_active"):
            row = drv.locator(f'[data-bt10-mask-row="{k}"] [data-bt10-kv-val="1"]')
            expect(row).to_have_text(mask3)

        for tab_k, expect_sub in [
            ("queues", "wds0.0.1"),
            ("notes", "Fastpath" if not cn else "空闲旁路"),
            ("links", "02:11:22:33:44:10"),
        ]:
            drv.locator(f'[data-bt10-tab="{tab_k}"]').click()
            assert drv.locator(f'[data-bt10-tab="{tab_k}"]').get_attribute("aria-selected") == "true"
            expect(drv).to_contain_text(expect_sub)

        page.evaluate("""() => {
            window.__overlayRef = document.querySelector('[data-bt10-modal="1"]');
            const body = window.__overlayRef.querySelector('[data-bt10-modal-body="1"]');
            body.scrollTop = 210;
            window.__targetScroll = body.scrollTop;
        }""")
        expect(dlg).to_contain_text("-51 dBm", timeout=8000)
        expect(dlg).to_contain_text("7.1", timeout=8000)
        preserved = page.evaluate("""() => {
            const cur = document.querySelector('[data-bt10-modal="1"]');
            const body = cur && cur.querySelector('[data-bt10-modal-body="1"]');
            const drv = cur && cur.querySelector('details[data-bt10-section="driver"]');
            const tab = cur && cur.querySelector('[data-bt10-tab="links"]');
            return {
                sameOverlay: cur === window.__overlayRef,
                scrollTop: body ? body.scrollTop : -1,
                targetScroll: window.__targetScroll,
                drawerOpen: !!(drv && drv.open),
                tabSelected: tab ? tab.getAttribute('aria-selected') : '',
            };
        }""")
        assert preserved["sameOverlay"] and preserved["drawerOpen"] and preserved["tabSelected"] == "true", preserved
        assert preserved["scrollTop"] == preserved["targetScroll"] and preserved["scrollTop"] > 0, preserved
        metrics[f"poll_preserved_{lang}"] = True
        expect(mac_btn).to_have_text(NODE)

        # Smart Haul segmented capsule toggle: Auto Steer -> Read-Only
        mode_state["configured"] = False
        dlg.locator('[data-bt10-sh-mode="readonly"]').click()
        expect(dlg.locator('[data-bt10-sh-mode="readonly"]')).to_have_attribute("aria-pressed", "true", timeout=6000)
        nvram_writes = page.evaluate("window.__nvramWrites")
        assert nvram_writes and nvram_writes[-1] == {"action_mode": "apply", "smarthaul_enable": "0"}, nvram_writes

        # Verify modal top-right Diagnostics link attribute
        modal_diag = dlg.locator('[data-bt10-diag-link="1"]')
        expect(modal_diag).to_have_attribute("href", re.compile(r"/Main_WirelessDiag_Content\.asp\?noWrapper#node="))
        expect(modal_diag).to_contain_text("无线诊断导出" if cn else "Diagnostics")

        # ESC / Backdrop / X / bt10Backhaul.close() all restore body overflow
        dlg.click(position={"x": 20, "y": 20})
        expect(dlg).to_be_visible()
        page.keyboard.press("Escape")
        expect(dlg).to_have_count(0)
        assert page.evaluate("document.body.style.overflow") == "auto"

        open_btn.click()
        expect(dlg).to_be_visible()
        page.locator('[data-bt10-modal="1"]').click(position={"x": 2, "y": 2})
        expect(dlg).to_have_count(0)
        assert page.evaluate("document.body.style.overflow") == "auto"

        open_btn.click()
        expect(dlg).to_be_visible()
        dlg.get_by_role("button", name="关闭" if cn else "Close").click()
        expect(dlg).to_have_count(0)
        assert page.evaluate("document.body.style.overflow") == "auto"

        open_btn.click()
        expect(dlg).to_be_visible()
        page.evaluate("window.bt10Backhaul.close()")
        expect(dlg).to_have_count(0)
        assert page.evaluate("document.body.style.overflow") == "auto"

        # Re-select and jump via modal top-right Diagnostics button
        page.evaluate('window.bt10Backhaul.select("network")')
        expect(sidebar).to_contain_text("-51 dBm")
        open_btn.click()
        expect(dlg).to_be_visible()
        dlg.locator('[data-bt10-diag-link="1"]').click()
        page.wait_for_url(re.compile(r"/Main_WirelessDiag_Content\.asp"))
        expect(page.locator("#wd-node")).to_have_value(NODE)

        # Navigate back and jump via AiMesh sidebar Diagnostics link
        page.goto(ORIGIN + "/aimesh_shell.html")
        expect(sidebar).to_contain_text("-51 dBm")
        sidebar.get_by_role("link", name="无线诊断导出" if cn else "Diagnostics").click()
        page.wait_for_url(re.compile(r"/Main_WirelessDiag_Content\.asp"))
        expect(page.locator("#wd-node")).to_have_value(NODE)

        record_errors(errors, counters)
        ctx.close()


def run_edge_sidebar_offline_and_missing(browser, html_source: Path, metrics: dict, counters: dict):
    # Narrow 300px sidebar CN/EN
    for lang in ("CN", "EN"):
        ctx, page, errors = make_context(
            browser, lang, {"width": 1280, "height": 800}, html_source,
            payload_fn=lambda n: make_triband_payload(0), counters=counters, sidebar_width=300, online="1",
        )
        expect(page.locator('[data-bt10-card="1"]')).to_contain_text("6 GHz")
        sm = measure_sidebar(page)
        assert_sidebar_metrics(sm, f"narrow300_{lang}", max_height=360.0, mobile=False, expect_bands=3)
        record_errors(errors, counters)
        ctx.close()

    # Offline node + disabled Smart Haul button styles when configured is null (opacity < 0.6, cursor not-allowed)
    ctx, page, errors = make_context(
        browser, "EN", {"width": 1440, "height": 900}, html_source,
        payload_fn=lambda n: make_idle_payload(0, configured=None), counters=counters, sidebar_width=None, online="0",
    )
    sidebar = page.locator('[data-bt10-card="1"]')
    expect(sidebar).to_contain_text("Node offline")
    sidebar.get_by_role("button", name="Backhaul Details").click()
    dlg = page.get_by_role("dialog")
    expect(dlg).to_be_visible()
    expect(dlg).to_contain_text("This AiMesh node is currently offline")
    m_off = measure_modal_layout(page)
    assert_no_probe_and_clean_gaps(m_off, "offline_EN", expect_diag_link=False)
    dis = page.evaluate("""() => {
        const btn = document.querySelector('[data-bt10-sh-mode="auto"]');
        const cs = getComputedStyle(btn);
        return {disabled: btn.disabled, opacity: parseFloat(cs.opacity), cursor: cs.cursor};
    }""")
    assert dis["disabled"] and dis["opacity"] < 0.6 and dis["cursor"] == "not-allowed", dis
    metrics["disabled_opacity"] = dis["opacity"]
    metrics["disabled_cursor"] = dis["cursor"]
    record_errors(errors, counters)
    ctx.close()

    # Missing link.verified -> neutral muted pill (never warn orange)
    ctx, page, errors = make_context(
        browser, "EN", {"width": 1440, "height": 900}, html_source,
        payload_fn=lambda n: make_missing_verified_payload(), counters=counters, sidebar_width=None, online="1",
    )
    page.locator('[data-bt10-card="1"] button').first.click()
    expect(page.get_by_role("dialog")).to_be_visible()
    tones = page.evaluate("""() => Array.from(document.querySelectorAll('[data-bt10-verified-pill="1"]')).map(el => el.getAttribute('data-bt10-tone'))""")
    assert tones == ["muted", "muted", "warn"], tones
    metrics["missing_verified_tones"] = tones
    record_errors(errors, counters)
    ctx.close()


if __name__ == "__main__":
    src_html = WWW / "aimesh/aimesh_topology.html"
    metrics = {}
    counters = {"consoleErrors": 0, "pageErrors": 0, "probeRequests": 0}
    with tempfile.TemporaryDirectory(prefix="bt10-bh-browser-") as td:
        escaped_html = verify_static_and_preescape(src_html, Path(td))
        metrics["escaped_non_ascii_remaining"] = 0
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
            run_viewport_zero_scroll_and_anticollapse(browser, escaped_html, metrics, counters)
            run_commercial_states_and_interactions(browser, escaped_html, metrics, counters)
            run_edge_sidebar_offline_and_missing(browser, escaped_html, metrics, counters)
            browser.close()
    metrics["consoleErrors"] = counters["consoleErrors"]
    metrics["pageErrors"] = counters["pageErrors"]
    metrics["probeRequests"] = counters["probeRequests"]
    assert metrics["consoleErrors"] == 0 and metrics["pageErrors"] == 0 and metrics["probeRequests"] == 0, metrics
    print("METRICS:", json.dumps(metrics, indent=2, sort_keys=True))
    print("PASS Chromium redesigned AiMesh backhaul modal + sidebar (1440x900/1366x768/1280x720/1280x768 zero-scroll, 390x844 zero-overflow, 0 duplicate 120s probe UI, 0 /bt10_probe.cgi requests, anti-collapse, 5 commercial states, 4-tab L3 + 4s poll preservation, Smart Haul capsule, MAC copy, Diagnostics jumps, CN/EN, consoleErrors=0, pageErrors=0):", WWW)
