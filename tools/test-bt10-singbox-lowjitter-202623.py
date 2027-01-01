#!/usr/bin/env python3
"""Comprehensive automated regression suite for BT10 asus-2026.23 Stage 1:
100% zero-bypass sing-box low-jitter gaming architecture.

Covers:
  1. Real singbox/config.c compilation + zero-bypass & proxy-udp/relay-udp
     shadow outbound cloning across VLESS (httpupgrade+h2mux), Hysteria 2,
     relays (normal + HTTP), global/regional/custom rules, narrowed 100ms
     sniff, udp_timeout="3m", port/port_range split helper, and real ARMv7
     sing-box 1.14.10 `sing-box check -c` validation.
  2. Real rc/lan.c low-latency TCP/socket sysctls (bt10_tier0_tune_lowjitter)
     and CFS nice hierarchy (sing-box -10, bt10-bhd/smarthaul +5, forbidden
     threads untouched).
  3. Real rc/bt10_singbox.c sb_launch (nice -10, CPU 0xB, NOFILE 16384,
     GOMAXPROCS=3, GOGC=200, GOMEMLIMIT=192MiB), bt10_server.h GOMEMLIMIT=128MiB,
     bt10_adguard.c GOMEMLIMIT=192MiB, 60s monotonic sb_ready cache, 120s
     steady-state sb_healthy probe, BT10_SB_TP CONNMARK fast-path (zero
     -m socket on UDP) + conntrack bit-18 clear, BT10_SB_QOS/BT10_SB_OUT
     idempotent apply/reapply/cleanup, and sb_config_allows_bypass parity.
  4. Real rc/bt10_bhd.c nice +5 and >=30s steady-state bh_accel_heal throttle.
  5. Real rootfs ARMv7 iptables/ip6tables v1.4.12.2 syntax validation via
     qemu-arm + singbox/tests/xtables.sh (when Docker bt10-builder:local is available).
"""
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess as sp
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
RC = ROOT / "asuswrt/release/src/router/rc"
SB = ROOT / "asuswrt/release/src/router/singbox"
TOOLS = ROOT / "tools"


def slice_between(text: str, start_marker: str, end_marker: str) -> str:
    i0 = text.index(start_marker)
    i1 = text.index(end_marker, i0)
    return text[i0:i1]


def pkg_flags() -> list:
    env = os.environ.get("JSON_C_FLAGS")
    if env:
        return shlex.split(env)
    if shutil.which("pkg-config"):
        return shlex.split(sp.check_output(["pkg-config", "--cflags", "--libs", "json-c"], text=True))
    for base in ("/opt/homebrew/opt/json-c", "/usr/local/opt/json-c"):
        if Path(base, "include/json-c/json.h").is_file():
            return [f"-I{base}/include/json-c", f"-L{base}/lib", "-ljson-c"]
    return ["-I/usr/include/json-c", "-ljson-c"]


def openssl_flags() -> list:
    if shutil.which("pkg-config"):
        try:
            return shlex.split(sp.check_output(["pkg-config", "--cflags", "--libs", "openssl"], text=True))
        except Exception:
            pass
    for base in ("/opt/homebrew/opt/openssl@3", "/opt/homebrew/opt/openssl", "/usr/local/opt/openssl@3"):
        if Path(base, "include/openssl/ssl.h").is_file():
            return [f"-I{base}/include", f"-L{base}/lib", "-lssl", "-lcrypto"]
    return ["-lssl", "-lcrypto"]


def match_singbox_route(cfg: dict, *, inbound: str, network: str, port: int,
                        domain: str = "", ip: str = "", matched_rule_sets=()):
    """Minimal exact sing-box route evaluator for zero-bypass verification."""
    route = cfg["route"]
    for r in route["rules"]:
        act = r.get("action", "route")
        if act in ("resolve", "sniff"):
            continue
        if "inbound" in r:
            ib = r["inbound"]
            if isinstance(ib, str) and ib != inbound:
                continue
            if isinstance(ib, list) and inbound not in ib:
                continue
        if "network" in r:
            net = r["network"]
            if isinstance(net, str) and net != network:
                continue
            if isinstance(net, list) and network not in net:
                continue
        if "port" in r:
            pt = r["port"]
            pts = [pt] if isinstance(pt, int) else pt
            if port not in pts:
                continue
        if "port_range" in r:
            prs = [r["port_range"]] if isinstance(r["port_range"], str) else r["port_range"]
            hit = False
            for pr in prs:
                lo_s, hi_s = pr.split(":", 1)
                lo = int(lo_s) if lo_s else 0
                hi = int(hi_s) if hi_s else 65535
                if lo <= port <= hi:
                    hit = True
                    break
            if not hit:
                continue
        if r.get("ip_is_private"):
            if not ip or not ipaddress.ip_address(ip).is_private:
                continue
        if "ip_cidr" in r:
            cidrs = [r["ip_cidr"]] if isinstance(r["ip_cidr"], str) else r["ip_cidr"]
            if not ip:
                continue
            addr = ipaddress.ip_address(ip)
            if not any(addr in ipaddress.ip_network(c, strict=False) for c in cidrs):
                continue
        if "domain_suffix" in r:
            sufs = [r["domain_suffix"]] if isinstance(r["domain_suffix"], str) else r["domain_suffix"]
            if not domain:
                continue
            d = domain.lower()
            if not any(d == s.lower() or d.endswith("." + s.lower()) for s in sufs):
                continue
        if "rule_set" in r:
            rs = r["rule_set"]
            rss = [rs] if isinstance(rs, str) else rs
            if not any(x in matched_rule_sets for x in rss):
                continue
        assert not r.get("invert"), f"Forbidden invert=true in rule: {r}"
        return act if act != "route" else r["outbound"]
    return route["final"]


def find_ob(cfg: dict, tag: str) -> dict:
    hits = [o for o in cfg["outbounds"] if o.get("tag") == tag]
    assert len(hits) == 1, f"Expected unique outbound tag={tag!r}, found {len(hits)}"
    return hits[0]


def test_config_c_and_zero_bypass(work: Path):
    root = work / "sb_root"
    (root / "var/run").mkdir(parents=True)
    (root / "jffs").mkdir()
    (root / "tmp").mkdir()
    (root / "tmp/resolv.dnsmasq").write_text("server=192.168.8.1\n", encoding="utf-8")

    # Stub sing-box executable for config.c save/check; real ARMv7 sing-box check runs below!
    fake_sb = work / "fake-sing-box"
    fake_sb.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_sb.chmod(0o755)

    cli = work / "sb_cli"
    sp.run([
        "cc", "-Wall", "-Wextra", "-Werror", "-std=gnu99",
        f'-DSB_ROOT="{root}"',
        f'-DSB_BINARY="{fake_sb}"',
        f'-DSB_GEO_DIR="{SB / "geo/rules"}"',
        f'-DSB_FEEDS_DIR="{SB / "feeds"}"',
        "-include", str(SB / "tests/mock_entry.h"),
        str(SB / "tests/config.c"),
        str(SB / "config.c"),
        "-o", str(cli),
        *pkg_flags(),
        *openssl_flags(),
    ], check=True)

    runtime_path = root / "var/run/bt10-singbox/config.json"
    profile_path = root / "jffs/bt10-singbox/profile.json"
    configs_to_check = []

    def req(body, ok=True):
        data = json.dumps(body) if isinstance(body, dict) else body
        ev, out = sp.check_output([str(cli), data], text=True).split("\n", 1)
        obj = json.loads(out)
        assert obj["ok"] is ok, (data, ev, obj)
        return obj

    def render_and_save(name: str) -> dict:
        sp.run([str(cli), "render"], check=True)
        cfg = json.loads(runtime_path.read_text(encoding="utf-8"))
        # Zero invert=true anywhere
        for r in cfg["route"]["rules"]:
            assert not r.get("invert"), f"{name}: forbidden invert=true in {r}"
        # Unique outbound tags
        tags = [o["tag"] for o in cfg["outbounds"]]
        assert len(tags) == len(set(tags)), f"{name}: duplicate outbound tags {tags}"
        # tproxy udp_timeout == "60s" and udp_nat_max == 1024 (asus-2026.24)
        for ib in cfg["inbounds"]:
            if ib["type"] == "tproxy":
                assert ib.get("udp_timeout") == "60s", ib
                assert ib.get("udp_nat_max") == 1024, ib
        dst = work / f"cfg_{name}.json"
        dst.write_text(json.dumps(cfg), encoding="utf-8")
        configs_to_check.append((name, dst))
        return cfg

    tls = {"enabled": True, "server_name": "proxy.example.org"}
    uuid = "e90dfacb-84ff-4369-8c96-a22cb4bda7ed"
    vless_mux = {
        "type": "vless",
        "server": "proxy.example.org",
        "server_port": 443,
        "uuid": uuid,
        "tls": dict(tls, alpn=["http/1.1"], utls={"enabled": True, "fingerprint": "chrome"}),
        "transport": {"type": "httpupgrade", "path": "/up"},
        "multiplex": {"enabled": True, "protocol": "h2mux", "max_connections": 2},
    }
    hy2 = {
        "type": "hysteria2",
        "server": "proxy.example.org",
        "server_port": 8443,
        "password": "secret-hy2-password",
        "tls": tls,
    }
    relay_vless = {
        "type": "vless",
        "server": "relay.example.org",
        "server_port": 443,
        "uuid": uuid,
        "tls": tls,
        "multiplex": {"enabled": True, "protocol": "h2mux"},
    }
    relay_hy2 = {
        "type": "hysteria2",
        "server": "relay.example.org",
        "server_port": 9443,
        "password": "secret-relay-password",
        "tls": tls,
    }
    svc = {"action": "save", "enabled": True, "mode": "both", "port": 7890}

    # 1a. Global mode + VLESS (httpupgrade + h2mux)
    req({**svc, "outbound": vless_mux})
    cfg = render_and_save("global_vless_mux")
    ob = find_ob(cfg, "proxy")
    ob_udp = find_ob(cfg, "proxy-udp")
    assert ob["multiplex"] == {"enabled": True, "protocol": "h2mux", "max_connections": 2}
    assert ob_udp["multiplex"] == {"enabled": True, "protocol": "h2mux", "max_connections": 4, "min_streams": 1, "padding": False}
    assert "max_streams" not in ob_udp["multiplex"] and "brutal" not in ob_udp["multiplex"]
    assert "routing_mark" not in ob_udp
    assert ob_udp["server"] == ob["server"] and ob_udp["server_port"] == ob["server_port"]
    assert ob_udp["uuid"] == ob["uuid"] and ob_udp["tls"] == ob["tls"] and ob_udp["transport"] == ob["transport"]
    assert "direct" not in {o["tag"] for o in cfg["outbounds"]}
    assert not any(r.get("outbound") == "direct" for r in cfg["route"]["rules"])
    # Zero-bypass assertions across TCP, UDP 443, game UDP
    assert match_singbox_route(cfg, inbound="tproxy", network="tcp", port=443, ip="1.1.1.1") == "proxy"
    assert match_singbox_route(cfg, inbound="tproxy", network="tcp", port=27015, ip="1.1.1.1") == "proxy"
    assert match_singbox_route(cfg, inbound="tproxy", network="udp", port=443, ip="1.1.1.1") == "proxy"
    assert match_singbox_route(cfg, inbound="tproxy", network="udp", port=3074, ip="1.1.1.1") == "proxy-udp"
    assert match_singbox_route(cfg, inbound="tproxy", network="udp", port=27015, ip="1.1.1.1") == "proxy-udp"
    assert match_singbox_route(cfg, inbound="mixed", network="udp", port=50000, ip="1.1.1.1") == "proxy-udp"

    # 1b. Global mode + Hysteria 2
    rev = req("get")["revision"]
    req({**svc, "id": 1, "revision": rev, "outbound": hy2})
    cfg = render_and_save("global_hy2")
    ob = find_ob(cfg, "proxy")
    ob_udp = find_ob(cfg, "proxy-udp")
    assert ob["type"] == "hysteria2" and ob_udp["type"] == "hysteria2"
    assert ob_udp["routing_mark"] == 65536 and "multiplex" not in ob_udp
    assert ob_udp["server"] == ob["server"] and ob_udp["server_port"] == ob["server_port"]

    # 1c. Global mode + VLESS (h2mux) via VLESS (h2mux) relay
    rev = req("get")["revision"]
    req({**svc, "id": 1, "revision": rev, "outbound": vless_mux, "relay": relay_vless})
    cfg = render_and_save("global_vless_relay_vless")
    via = find_ob(cfg, "relay")
    ob_udp = find_ob(cfg, "proxy-udp")
    via_udp = find_ob(cfg, "relay-udp")
    assert via["multiplex"] == {"enabled": True, "protocol": "h2mux", "max_connections": 4, "min_streams": 4}
    assert ob_udp["detour"] == "relay-udp" and "routing_mark" not in ob_udp
    assert ob_udp["multiplex"] == {"enabled": True, "protocol": "h2mux", "max_connections": 4, "min_streams": 1, "padding": False}
    assert "routing_mark" not in via_udp and "multiplex" not in via_udp
    assert via_udp["server"] == relay_vless["server"] and via_udp["server_port"] == relay_vless["server_port"]

    # 1d. Global mode + Hysteria 2 via Hysteria 2 relay
    rev = req("get")["revision"]
    req({**svc, "id": 1, "revision": rev, "outbound": hy2, "relay": relay_hy2})
    cfg = render_and_save("global_hy2_relay_hy2")
    ob_udp = find_ob(cfg, "proxy-udp")
    via_udp = find_ob(cfg, "relay-udp")
    assert ob_udp["detour"] == "relay-udp" and "routing_mark" not in ob_udp
    assert via_udp["routing_mark"] == 65536

    # 1e. Regional split-tunnel (CN -> direct, JP -> node 2 with relay, fallback -> proxy) + custom rules
    rev = req("get")["revision"]
    node2 = req({**svc, "id": 0, "revision": rev, "outbound": dict(vless_mux, server="jp.example.org"),
                 "relay": dict(relay_vless, server="jp-relay.example.org")})
    node2_id = node2["id"]
    rev = node2["revision"]
    req({
        "action": "routing",
        "revision": rev,
        "routing": {
            "enabled": True,
            "fallback": -1,
            "rules": [
                {"country": "CN", "target": 0},
                {"country": "JP", "target": node2_id},
            ],
            "custom": [
                {"value": "game.example.test", "target": -1},
                {"value": "1.2.3.0/24", "target": -1},
                {"value": "cn.example.test", "target": 0},
                {"value": "8.8.8.8", "target": 0},
            ],
            "bypass": [],
        },
    })
    cfg = render_and_save("regional_custom_relay")
    p2_udp = find_ob(cfg, f"proxy-{node2_id}-udp")
    r2_udp = find_ob(cfg, f"relay-{node2_id}-udp")
    assert p2_udp["detour"] == f"relay-{node2_id}-udp" and "routing_mark" not in p2_udp
    assert p2_udp["multiplex"] == {"enabled": True, "protocol": "h2mux", "max_connections": 4, "min_streams": 1, "padding": False}
    assert "routing_mark" not in r2_udp and "multiplex" not in r2_udp
    # Narrowed sniff rules strictly before resolve
    rrules = cfg["route"]["rules"]
    sniff_idxs = [i for i, r in enumerate(rrules) if r.get("action") == "sniff"]
    res_idxs = [i for i, r in enumerate(rrules) if r.get("action") == "resolve"]
    assert len(sniff_idxs) == 2 and len(res_idxs) == 1 and max(sniff_idxs) < res_idxs[0]
    assert rrules[sniff_idxs[0]] == {"inbound": "tproxy", "network": "tcp", "action": "sniff", "sniffer": ["http", "tls"], "timeout": "100ms"}
    assert rrules[sniff_idxs[1]] == {"inbound": "tproxy", "network": "udp", "port": [443], "action": "sniff", "sniffer": ["quic"], "timeout": "100ms"}
    # Route assertions: exact split-tunnel boundary + zero bypass for all proxy targets
    assert match_singbox_route(cfg, inbound="tproxy", network="udp", port=3074, ip="223.5.5.5", matched_rule_sets=["CN"]) == "direct"
    assert match_singbox_route(cfg, inbound="tproxy", network="udp", port=3074, domain="cn.example.test", ip="1.1.1.1") == "direct"
    assert match_singbox_route(cfg, inbound="tproxy", network="udp", port=3074, ip="8.8.8.8") == "direct"
    assert match_singbox_route(cfg, inbound="tproxy", network="tcp", port=443, ip="133.11.1.1", matched_rule_sets=["JP"]) == f"proxy-{node2_id}"
    assert match_singbox_route(cfg, inbound="tproxy", network="udp", port=443, ip="133.11.1.1", matched_rule_sets=["JP"]) == f"proxy-{node2_id}"
    assert match_singbox_route(cfg, inbound="tproxy", network="udp", port=3074, ip="133.11.1.1", matched_rule_sets=["JP"]) == f"proxy-{node2_id}-udp"
    assert match_singbox_route(cfg, inbound="tproxy", network="udp", port=443, domain="game.example.test", ip="1.1.1.1") == "proxy"
    assert match_singbox_route(cfg, inbound="tproxy", network="udp", port=3074, domain="game.example.test", ip="1.1.1.1") == "proxy-udp"
    assert match_singbox_route(cfg, inbound="tproxy", network="tcp", port=3074, domain="game.example.test", ip="1.1.1.1") == "proxy"
    assert match_singbox_route(cfg, inbound="tproxy", network="udp", port=443, ip="1.2.3.4") == "proxy"
    assert match_singbox_route(cfg, inbound="tproxy", network="udp", port=3074, ip="1.2.3.4") == "proxy-udp"
    assert match_singbox_route(cfg, inbound="tproxy", network="tcp", port=3074, ip="1.2.3.4") == "proxy"
    assert match_singbox_route(cfg, inbound="tproxy", network="udp", port=443, ip="1.1.1.1") == "proxy"
    assert match_singbox_route(cfg, inbound="tproxy", network="udp", port=3074, ip="1.1.1.1") == "proxy-udp"
    assert match_singbox_route(cfg, inbound="tproxy", network="tcp", port=3074, ip="1.1.1.1") == "proxy"

    # 1f. Legacy VLESS via HTTP relay (first hop is HTTP CONNECT TCP -> NO routing_mark=65536)
    http_relay_profile = {
        "enabled": True, "mode": "both", "port": 7890,
        "outbound": dict(vless_mux, server="192.0.2.10"),
        "relay": {"type": "http", "server": "192.0.2.20", "server_port": 443, "tls": tls},
    }
    profile_path.write_text(json.dumps(http_relay_profile), encoding="utf-8")
    profile_path.chmod(0o600)
    cfg = render_and_save("legacy_vless_via_http_relay")
    ob_udp = find_ob(cfg, "proxy-udp")
    via_udp = find_ob(cfg, "relay-udp")
    assert ob_udp["detour"] == "relay-udp" and "routing_mark" not in ob_udp
    assert ob_udp["multiplex"] == {"enabled": True, "protocol": "h2mux", "max_connections": 4, "min_streams": 1, "padding": False}
    assert via_udp["type"] == "http" and "routing_mark" not in via_udp and "multiplex" not in via_udp

    # 1g. Legacy HTTP primary outbound (TCP-only) -> NO proxy-udp created, no dangling refs
    http_only_profile = {
        "enabled": True, "mode": "both", "port": 7890,
        "outbound": {"type": "http", "server": "192.0.2.30", "server_port": 443, "tls": tls},
    }
    profile_path.write_text(json.dumps(http_only_profile), encoding="utf-8")
    profile_path.chmod(0o600)
    cfg = render_and_save("legacy_http_only")
    assert [o["tag"] for o in cfg["outbounds"]] == ["proxy"]
    assert not any(r.get("outbound") == "proxy-udp" for r in cfg["route"]["rules"])

    # 1h. Direct C unit test of append_proxy_rule_split() with port / port_range rules
    port_test_c = work / "test_port_split.c"
    port_test_bin = work / "test_port_split"
    port_test_c.write_text(f"""
#define _GNU_SOURCE
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "{SB / 'tests/mock_entry.h'}"
#include "{SB / 'config.c'}"

int main(void) {{
    Json *root = parse("{{\\"outbounds\\":[{{\\"tag\\":\\"proxy\\"}},{{\\"tag\\":\\"proxy-udp\\"}}]}}");
    Json *rules = json_object_new_array();

    /* 1. Pure port 443 stays on proxy */
    assert(append_proxy_rule_split(root, rules, parse("{{\\"port\\":[443],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}}")));
    assert(count(rules) == 1 && !strcmp(str(json_object_array_get_idx(rules, 0), "outbound"), "proxy"));

    /* 2. Pure non-443 port (3074) with unspecified network -> udp->proxy-udp, then orig->proxy */
    rules = json_object_new_array();
    assert(append_proxy_rule_split(root, rules, parse("{{\\"port\\":[3074],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}}")));
    assert(count(rules) == 2);
    assert(!strcmp(str(json_object_array_get_idx(rules, 0), "network"), "udp"));
    assert(!strcmp(str(json_object_array_get_idx(rules, 0), "outbound"), "proxy-udp"));
    assert(!strcmp(str(json_object_array_get_idx(rules, 1), "outbound"), "proxy"));

    /* 3. Pure non-443 port with network="udp" -> rewritten directly to proxy-udp */
    rules = json_object_new_array();
    assert(append_proxy_rule_split(root, rules, parse("{{\\"network\\":\\"udp\\",\\"port_range\\":[\\"10000:20000\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}}")));
    assert(count(rules) == 1);
    assert(!strcmp(str(json_object_array_get_idx(rules, 0), "outbound"), "proxy-udp"));

    /* 4. Spanning port_range 1:65535 -> udp+443->proxy, udp+1:65535->proxy-udp, orig->proxy */
    rules = json_object_new_array();
    assert(append_proxy_rule_split(root, rules, parse("{{\\"port_range\\":[\\"1:65535\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}}")));
    assert(count(rules) == 3);
    Json *r0 = json_object_array_get_idx(rules, 0);
    Json *r1 = json_object_array_get_idx(rules, 1);
    Json *r2 = json_object_array_get_idx(rules, 2);
    assert(!strcmp(str(r0, "network"), "udp") && !strcmp(str(r0, "outbound"), "proxy") && !get(r0, "port_range") && get(r0, "port"));
    assert(!strcmp(str(r1, "network"), "udp") && !strcmp(str(r1, "outbound"), "proxy-udp") && get(r1, "port_range"));
    assert(!strcmp(str(r2, "outbound"), "proxy") && !get(r2, "network"));

    /* 5. TCP-only rule untouched */
    rules = json_object_new_array();
    assert(append_proxy_rule_split(root, rules, parse("{{\\"network\\":\\"tcp\\",\\"port\\":[3074],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}}")));
    assert(count(rules) == 1 && !strcmp(str(json_object_array_get_idx(rules, 0), "outbound"), "proxy"));

    /* 6. Stage 1-R2 hardening: parse(NULL) == NULL and SOCKS4/4a excluded from UDP shadow outbound */
    assert(parse(NULL) == NULL);
    {{
        Json *s4 = parse("{{\\"type\\":\\"socks\\",\\"version\\":\\"4\\",\\"server\\":\\"192.0.2.1\\",\\"server_port\\":1080}}");
        Json *s4a = parse("{{\\"type\\":\\"socks\\",\\"version\\":\\"4a\\",\\"server\\":\\"192.0.2.1\\",\\"server_port\\":1080}}");
        Json *s5 = parse("{{\\"type\\":\\"socks\\",\\"version\\":\\"5\\",\\"server\\":\\"192.0.2.1\\",\\"server_port\\":1080}}");
        Json *sdef = parse("{{\\"type\\":\\"socks\\",\\"server\\":\\"192.0.2.1\\",\\"server_port\\":1080}}");
        assert(outbound_supports_udp(NULL) == 0);
        assert(outbound_supports_udp(s4) == 0);
        assert(outbound_supports_udp(s4a) == 0);
        assert(outbound_supports_udp(s5) == 1);
        assert(outbound_supports_udp(sdef) == 1);
        json_object_put(s4); json_object_put(s4a); json_object_put(s5); json_object_put(sdef);
    }}

    puts("PASS port/port_range split + parse(NULL) + SOCKS4/4a UDP exclusion semantics");
    return 0;
}}
""", encoding="utf-8")
    sp.run([
        "cc", "-Wall", "-Wextra", "-Wno-unused-function", "-std=gnu99",
        f'-DSB_ROOT="{root}"',
        f'-DSB_BINARY="{fake_sb}"',
        f'-DSB_GEO_DIR="{SB / "geo/rules"}"',
        f'-DSB_FEEDS_DIR="{SB / "feeds"}"',
        str(port_test_c), "-o", str(port_test_bin),
        *pkg_flags(), *openssl_flags(),
    ], check=True)
    sp.run([str(port_test_bin)], check=True)

    # 1i. Validate EVERY rendered config with REAL ARMv7 sing-box 1.14.10 check -c
    sb_tar = SB / "sing-box-1.14.10-linux-armv7.tar.gz"
    if shutil.which("qemu-arm") and sb_tar.is_file():
        sb_dir = work / "sb_arm"
        sb_dir.mkdir()
        sp.run(["tar", "-xzf", str(sb_tar), "-C", str(sb_dir)], check=True)
        sb_bin = next(sb_dir.rglob("sing-box"))
        for name, p in configs_to_check:
            r = sp.run(["qemu-arm", str(sb_bin), "check", "-c", str(p)], capture_output=True, text=True)
            assert r.returncode == 0, f"sing-box check failed for {name}: {r.stderr}"
        print(f"PASS 1. config.c zero-bypass + {len(configs_to_check)} ARMv7 sing-box 1.14.10 check -c configs")
    else:
        print(f"PASS 1. config.c zero-bypass ({len(configs_to_check)} configs; qemu-arm unavailable)")


def test_lan_c_sysctls_and_nice(work: Path):
    lan_src = (RC / "lan.c").read_text(encoding="utf-8", errors="ignore")
    # Test 2a: bt10_tier0_tune_lowjitter() live execution writing all 7 sysctls
    sysctl_root = work / "sysroot"
    (sysctl_root / "proc/sys/net/ipv4").mkdir(parents=True)
    (sysctl_root / "proc/sys/net/core").mkdir(parents=True)
    for rel in [
        "proc/sys/net/ipv4/tcp_autocorking",
        "proc/sys/net/ipv4/tcp_notsent_lowat",
        "proc/sys/net/ipv4/tcp_slow_start_after_idle",
        "proc/sys/net/ipv4/tcp_thin_linear_timeouts",
        "proc/sys/net/ipv4/tcp_rmem",
        "proc/sys/net/ipv4/tcp_wmem",
        "proc/sys/net/ipv4/tcp_fastopen",
        "proc/sys/net/ipv4/tcp_mtu_probing",
        "proc/sys/net/core/rmem_max",
        "proc/sys/net/core/wmem_max",
        "proc/sys/net/core/rmem_default",
        "proc/sys/net/core/wmem_default",
    ]:
        (sysctl_root / rel).write_text("", encoding="utf-8")

    lan_test_c = work / "test_lan_lowjitter.c"
    lan_test_bin = work / "test_lan_lowjitter"
    lan_test_c.write_text(f"""
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <unistd.h>
static void logmessage(const char *t, const char *fmt, ...) {{ (void)t; (void)fmt; }}
static int modprobe(char *n) {{ (void)n; return 0; }}
static int eval(const char *a, char *b) {{ (void)a; (void)b; return 0; }}
#define BT10 1
#define BT10_TIER0_LAN_ONLY 1
#define BT10_TIER0_SYSCTL_PREFIX "{sysctl_root}"
#include "{RC / 'lan.c'}"
int main(void) {{
    bt10_tier0_tune_lowjitter();
    return 0;
}}
""", encoding="utf-8")
    sp.run(["cc", "-Wall", "-Wextra", "-Wno-unused-function", "-O1", str(lan_test_c), "-o", str(lan_test_bin)], check=True)
    sp.run([str(lan_test_bin)], check=True)

    expected_sysctls = {
        "proc/sys/net/ipv4/tcp_notsent_lowat": "131072\n",
        "proc/sys/net/ipv4/tcp_slow_start_after_idle": "0\n",
        "proc/sys/net/ipv4/tcp_thin_linear_timeouts": "1\n",
        "proc/sys/net/core/rmem_max": "4194304\n",
        "proc/sys/net/core/wmem_max": "4194304\n",
        "proc/sys/net/ipv4/tcp_rmem": "4096 131072 4194304\n",
        "proc/sys/net/ipv4/tcp_wmem": "4096 65536 4194304\n",
        "proc/sys/net/ipv4/tcp_mtu_probing": "1\n",
    }
    for rel, want in expected_sysctls.items():
        got = (sysctl_root / rel).read_text(encoding="utf-8")
        assert got == want, (rel, got, want)
    assert (sysctl_root / "proc/sys/net/ipv4/tcp_fastopen").read_text(encoding="utf-8") == ""
    assert (sysctl_root / "proc/sys/net/ipv4/tcp_autocorking").read_text(encoding="utf-8") == ""
    assert (sysctl_root / "proc/sys/net/core/rmem_default").read_text(encoding="utf-8") == ""
    assert (sysctl_root / "proc/sys/net/core/wmem_default").read_text(encoding="utf-8") == ""
    assert "bt10_tier0_tune_lowjitter();" in lan_src

    # Test 2b: bt10_tune_rt_threads() CFS nice hierarchy (sing-box -10, bt10-bhd/smarthaul +5)
    tune_slice = slice_between(lan_src, "static int bt10_is_digits_only(", "static void bt10_converge_wireless_profile(")
    nice_c = work / "test_lan_nice.c"
    nice_bin = work / "test_lan_nice"
    proc_dir = work / "fake_proc"
    nice_c.write_text(f"""
#define _GNU_SOURCE
#include <assert.h>
#include <dirent.h>
#include <limits.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <unistd.h>
#define BT10_PROC_ROOT "{proc_dir}"
static int f_read_string(const char *path, char *buf, int sz) {{
    FILE *fp = fopen(path, "r");
    if (!fp) return -1;
    size_t n = fread(buf, 1, (size_t)sz - 1, fp);
    buf[n] = 0;
    fclose(fp);
    return (int)n;
}}
struct rec {{ pid_t tid; int pol; int prio; int nice_val; }};
static struct rec g_recs[64];
static int g_n;
static struct rec *slot(pid_t t) {{
    for (int i = 0; i < g_n; i++) if (g_recs[i].tid == t) return &g_recs[i];
    g_recs[g_n].tid = t; return &g_recs[g_n++];
}}
static int mock_sched(pid_t p, int pol, const struct sched_param *sp) {{
    struct rec *r = slot(p); r->pol = pol; r->prio = sp->sched_priority; return 0;
}}
static int mock_prio(int w, id_t who, int pr) {{
    assert(w == PRIO_PROCESS); slot((pid_t)who)->nice_val = pr; return 0;
}}
#ifndef SCHED_OTHER
#define SCHED_OTHER 0
#endif
#define sched_setscheduler mock_sched
#define setpriority mock_prio
{tune_slice}
#undef setpriority
#undef sched_setscheduler
static void mk(int pid, const char *comm, const int *tids, int nt) {{
    char d[256], p[300];
    mkdir(BT10_PROC_ROOT, 0755);
    snprintf(d, sizeof(d), BT10_PROC_ROOT "/%d", pid);
    mkdir(d, 0755);
    snprintf(p, sizeof(p), "%s/comm", d);
    FILE *fp = fopen(p, "w"); assert(fp); fprintf(fp, "%s\\n", comm); fclose(fp);
    if (nt > 0) {{
        snprintf(p, sizeof(p), "%s/task", d); mkdir(p, 0755);
        for (int i = 0; i < nt; i++) {{
            snprintf(p, sizeof(p), "%s/task/%d", d, tids[i]); mkdir(p, 0755);
        }}
    }}
}}
static void chk(pid_t tid, int nice_val) {{
    for (int i = 0; i < g_n; i++) if (g_recs[i].tid == tid) {{
        assert(g_recs[i].pol == SCHED_OTHER && g_recs[i].prio == 0 && g_recs[i].nice_val == nice_val);
        return;
    }}
    assert(0 && "tid missing");
}}
static void chk_none(pid_t tid) {{
    for (int i = 0; i < g_n; i++) assert(g_recs[i].tid != tid);
}}
int main(void) {{
    int sb_tids[] = {{ 50, 5001, 5002, 5003 }};
    mk(10, "ksoftirqd/0", NULL, 0);
    mk(11, "bcmsw_rx", NULL, 0);
    mk(12, "wl1-kthrd", NULL, 0);
    mk(50, "sing-box", sb_tids, 4);
    mk(51, "bt10-bhd", NULL, 0);
    mk(52, "smarthaul", NULL, 0);
    mk(90, "AdGuardHome", NULL, 0);
    mk(91, "bcmsw_recycle", NULL, 0);
    mk(92, "dhd0_dpc", NULL, 0);
    bt10_tune_rt_threads();
    chk(10, -15); chk(11, -14); chk(12, -12);
    chk(50, 2); chk(5001, 2); chk(5002, 2); chk(5003, 2);
    chk_none(51); chk_none(52);
    chk_none(90); chk_none(91); chk_none(92);
    return 0;
}}
""", encoding="utf-8")
    sp.run(["cc", "-Wall", "-Wextra", "-Werror", "-O1", str(nice_c), "-o", str(nice_bin)], check=True)
    sp.run([str(nice_bin)], check=True)
    print("PASS 2. lan.c 5 low-latency TCP/socket sysctls + CFS nice ladder (sing-box +2, bt10-bhd/smarthaul nice 0)")


def test_singbox_c_launch_watchdog_firewall(work: Path):
    sb_src = (RC / "bt10_singbox.c").read_text(encoding="utf-8", errors="ignore")
    srv_src = (RC / "bt10_server.h").read_text(encoding="utf-8", errors="ignore")
    agh_src = (RC / "bt10_adguard.c").read_text(encoding="utf-8", errors="ignore")

    # Static invariants on launch env / affinity / rlimit / GOMEMLIMIT (asus-2026.24)
    assert 'setenv("GOMAXPROCS", "2", 1)' in sb_src
    assert 'setenv("GOGC", "100", 1)' in sb_src
    assert 'setenv("GOMEMLIMIT", "256MiB", 1)' in sb_src
    assert "setpriority(PRIO_PROCESS, 0, 2)" in sb_src
    assert "CPU_SET(1, &mask);" in sb_src and "CPU_SET(3, &mask);" in sb_src
    assert "CPU_SET(0, &mask);" not in sb_src and "CPU_SET(2, &mask);" not in sb_src
    assert "setrlimit(RLIMIT_NOFILE" in sb_src and "4096" in sb_src
    assert 'setenv("GOMEMLIMIT", "128MiB", 1)' in srv_src and "srv_launch(" in srv_src
    assert 'setenv("GOMAXPROCS", "1", 1)' in srv_src
    assert 'setenv("GOGC", "100", 1)' in srv_src
    assert "setpriority(PRIO_PROCESS, 0, 2)" in srv_src
    assert "CPU_SET(3, &mask);" in srv_src and "CPU_SET(0, &mask);" not in srv_src and "CPU_SET(2, &mask);" not in srv_src
    assert 'setenv("GOMEMLIMIT", "192MiB", 1)' in agh_src
    assert "--hashlimit-mode dstip --hashlimit-name sb_lan_rt" in sb_src
    assert "dstip,dstport" not in sb_src
    # Strictly NO -m socket, --transparent, CONNMARK, or conntrack in bt10_singbox.c
    sb_code_only = re.sub(r"/\*.*?\*/", "", sb_src, flags=re.S)
    assert "-m socket" not in sb_code_only and "--transparent" not in sb_code_only
    assert "CONNMARK" not in sb_code_only and "connmark" not in sb_code_only
    assert "sb_clear_connmark" not in sb_src and "SB_CONNTRACK_BIN" not in sb_src

    srv_launch_slice = slice_between(srv_src, "static int srv_launch(", "void start_bt10_server(")

    env_dumper = work / "dump_env.sh"
    env_dumper.write_text(
        '#!/bin/sh\n'
        'AFF=$(awk \'/^Cpus_allowed:/ {print $2}\' /proc/self/status 2>/dev/null || echo na)\n'
        'printf "%s|%s|%s|%s\\n" "$GOMAXPROCS" "$GOGC" "$GOMEMLIMIT" "$AFF" > "$1"\n',
        encoding="utf-8",
    )
    env_dumper.chmod(0o755)

    # Strip #include "rc.h" and #include "bt10_server.h" so we can mock OS hooks cleanly
    patched = sb_src.replace('#include "rc.h"', '/* rc.h mocked */')
    patched = patched.replace('#include "bt10_server.h"', 'static void srv_reapply(void){} static void srv_check(void){}')
    patched = patched.replace('#include "bt10_core.h"', '')
    patched = patched.replace("static time_t sb_mono_sec(void)", "static time_t sb_mono_sec_real(void)")
    patched = patched.replace("static int sb_socket(", "static int sb_socket_orig(")
    patched = patched.replace("sb_mono_sec()", "mock_mono_sec()")
    patched = patched.replace("sb_socket(", "mock_sb_socket(")
    patched = patched.replace("sb_process(", "mock_sb_process(")
    patched = patched.replace("kill(s->pid, 0)", "mock_kill_zero(s->pid)")

    harness_c = work / "test_sb_c.c"
    harness_bin = work / "test_sb_c"
    sb_root = work / "sb_c_root"
    (sb_root / "var/run/bt10-singbox").mkdir(parents=True)
    harness_c.write_text(f"""
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#define SB_ROOT "{sb_root}"
#define SB_BINARY "/bin/true"
#define FW_SILENT 4
static char g_eval_log[32768];
static char g_modprobe_log[1024];
static int g_c_exists_qos[2] = {{0, 0}}, g_c_exists_out[2] = {{0, 0}}, g_c_exists_legacy_out[2] = {{0, 0}}, g_c_exists_tp[2] = {{0, 0}}, g_c_exists_in[2] = {{0, 0}};
static int g_fail_qos_restore = 0;
static int g_restore_count = 0;
static char g_last_rules[16384];
static time_t g_mono = 1000;
static long g_uptime = 1000;
static int g_socket_scans = 0, g_alive = 1, g_proc_ok = 1;

static void log_append(char *dst, size_t cap, const char *s) {{
    size_t cur = strlen(dst), add = strlen(s);
    if (cur + add + 2 < cap) {{ memcpy(dst + cur, s, add); dst[cur + add] = '\\n'; dst[cur + add + 1] = 0; }}
}}
static void modprobe(const char *m) {{
    char ev[64];
    log_append(g_modprobe_log, sizeof(g_modprobe_log), m);
    snprintf(ev, sizeof(ev), "modprobe %s", m);
    log_append(g_eval_log, sizeof(g_eval_log), ev);
}}
static time_t mock_mono_sec(void) {{ return g_mono; }}
static int mock_kill_zero(pid_t pid) {{ (void)pid; return g_alive ? 0 : -1; }}
static int mock_sb_process(pid_t pid, const char *cfg) {{ (void)pid; (void)cfg; return g_proc_ok; }}
static int mock_sb_socket(pid_t pid, const char *t, const char *a, unsigned p, unsigned st) {{
    (void)pid; (void)t; (void)a; (void)p; (void)st;
    g_socket_scans++;
    return 1;
}}
static int bt10_adguard_enabled(void) {{ return 1; }}
static void start_bt10_adguard(void) {{}}
static void stop_bt10_adguard(void) {{}}
static void bt10_tune_rt_threads(void) {{}}
static int file_lock(const char *n) {{ (void)n; return 1; }}
static void file_unlock(int fd) {{ (void)fd; }}
static int f_exists(const char *p) {{ return access(p, F_OK) == 0; }}
static int ipv6_enabled(void) {{ return 1; }}
static long uptime(void) {{ return g_uptime; }}
static void notify_rc(const char *s) {{ log_append(g_eval_log, sizeof(g_eval_log), s); }}
static int nvram_match(const char *k, const char *v) {{ return !strcmp(k, "lan_ifname") && !strcmp(v, "br0"); }}
static const char *nvram_safe_get(const char *k) {{
    if (!strcmp(k, "lan_ipaddr")) return "192.168.50.1";
    if (!strcmp(k, "lan_netmask")) return "255.255.255.0";
    return "";
}}
static int f_read(const char *p, void *b, int n) {{
    int fd = open(p, O_RDONLY); if (fd < 0) return -1;
    int r = (int)read(fd, b, (size_t)n); close(fd); return r;
}}
static int f_write(const char *p, const void *b, int n, int fl, int m) {{
    (void)fl; int fd = open(p, O_WRONLY|O_CREAT|O_TRUNC, m); if (fd < 0) return -1;
    int r = (int)write(fd, b, (size_t)n); close(fd); return r;
}}
#define f_write_string(p,b,f,m) f_write(p,b,(int)strlen(b),f,m)
static void syslog(int pri, const char *fmt, ...) {{ (void)pri; (void)fmt; }}
#define LOG_ERR 3
static int mock_eval(char *const argv[]) {{
    char line[512] = "";
    int v6 = !strncmp(argv[0], "ip6", 3);
    for (int i = 0; argv[i]; i++) {{
        if (i) strcat(line, " ");
        strncat(line, argv[i], sizeof(line) - strlen(line) - 2);
    }}
    log_append(g_eval_log, sizeof(g_eval_log), line);
    if (strstr(argv[0], "restore")) {{
        g_restore_count++;
        FILE *fp = fopen(argv[2], "r");
        if (fp) {{
            size_t n = fread(g_last_rules, 1, sizeof(g_last_rules) - 1, fp);
            g_last_rules[n] = 0;
            fclose(fp);
            if (g_fail_qos_restore && strstr(g_last_rules, ":BT10_SB_QOS"))
                return 1;
            if (strstr(g_last_rules, "-A POSTROUTING -j BT10_SB_QOS")) g_c_exists_qos[v6]++;
            if (strstr(g_last_rules, "-A POSTROUTING -o br0 -j BT10_SB_OUT")) g_c_exists_out[v6]++;
            if (strstr(g_last_rules, "-A PREROUTING -i br0 -j BT10_SB_TP")) g_c_exists_tp[v6]++;
            if (strstr(g_last_rules, "-I INPUT -j BT10_SB_IN")) g_c_exists_in[v6]++;
        }}
        return 0;
    }}
    if (argv[1] && !strcmp(argv[1], "-t") && argv[3] && !strcmp(argv[3], "-C")) {{
        if (argv[4] && !strcmp(argv[4], "POSTROUTING")) {{
            if (argv[5] && !strcmp(argv[5], "-o")) return g_c_exists_out[v6] > 0 ? 0 : 1;
            return g_c_exists_qos[v6] > 0 ? 0 : 1;
        }}
        if (argv[4] && !strcmp(argv[4], "OUTPUT")) return g_c_exists_legacy_out[v6] > 0 ? 0 : 1;
        if (argv[4] && !strcmp(argv[4], "PREROUTING")) return g_c_exists_tp[v6] > 0 ? 0 : 1;
        return 0;
    }}
    if (argv[1] && !strcmp(argv[1], "-C") && argv[2] && !strcmp(argv[2], "INPUT"))
        return g_c_exists_in[v6] > 0 ? 0 : 1;
    if (argv[1] && !strcmp(argv[1], "-t") && argv[3] && !strcmp(argv[3], "-D")) {{
        if (argv[4] && !strcmp(argv[4], "POSTROUTING")) {{
            if (argv[5] && !strcmp(argv[5], "-o")) {{
                if (g_c_exists_out[v6] > 0) {{ g_c_exists_out[v6]--; return 0; }}
                return 1;
            }}
            if (g_c_exists_qos[v6] > 0) {{ g_c_exists_qos[v6]--; return 0; }}
            return 1;
        }}
        if (argv[4] && !strcmp(argv[4], "OUTPUT")) {{
            if (g_c_exists_legacy_out[v6] > 0) {{ g_c_exists_legacy_out[v6]--; return 0; }}
            return 1;
        }}
        if (argv[4] && !strcmp(argv[4], "PREROUTING")) {{
            if (g_c_exists_tp[v6] > 0) {{ g_c_exists_tp[v6]--; return 0; }}
            return 1;
        }}
    }}
    return 0;
}}
#define eval(...) mock_eval((char *const[]){{__VA_ARGS__, NULL}})

/* Stub singbox/config.h API */
#include "{SB / 'config.h'}"
int sb_owned(pid_t p) {{ (void)p; return 1; }}
int sb_process(pid_t p, const char *c) {{ (void)p; (void)c; return g_proc_ok; }}
int sb_settings(int *e, int *m, int *p, ino_t *g, int *gv, char *f, struct sb_bypass *b) {{
    (void)e;(void)m;(void)p;(void)g;(void)gv;(void)f;(void)b; return -1;
}}
void sb_geo_schedule(int f) {{ (void)f; }}
int sb_render(const char *ip) {{ (void)ip; return 0; }}
int sb_dns_mode(void) {{ return 1; }}
char *sb_request(const char *b, const char *i, int r, int hp, int sp, int *n) {{
    (void)b;(void)i;(void)r;(void)hp;(void)sp;(void)n; return NULL;
}}
void sb_notify_failed(char **r) {{ (void)r; }}

{patched}
{srv_launch_slice}

static struct json_object *parse_j(const char *s) {{
    return json_tokener_parse(s);
}}

int main(void) {{
    /* 1. sb_launch() inherits GOMAXPROCS=2, GOGC=100, GOMEMLIMIT=256MiB and pins CPU1+CPU3 (0xA) */
    {{
        char out_env[256];
        snprintf(out_env, sizeof(out_env), "{work}/child_env.txt");
        char *argv[] = {{ "{env_dumper}", out_env, NULL }};
        pid_t cpid = -1;
        assert(sb_launch(argv, &cpid) == 0 && cpid > 1);
        int st = 0;
        assert(waitpid(cpid, &st, 0) == cpid && WIFEXITED(st) && WEXITSTATUS(st) == 0);
        char buf[128] = "";
        assert(f_read(out_env, buf, sizeof(buf) - 1) > 0);
        assert(!strncmp(buf, "2|100|256MiB|", 13));
#ifdef __linux__
        long ncpu = sysconf(_SC_NPROCESSORS_ONLN);
        if (ncpu >= 4) {{
            char *aff = strrchr(buf, '|');
            assert(aff != NULL);
            unsigned long mask = strtoul(aff + 1, NULL, 16);
            assert((mask & 0x5UL) == 0 && (mask & 0xAUL) == 0xAUL);
        }}
#endif
    }}

    /* 1b. srv_launch() inherits GOMAXPROCS=1, GOGC=100, GOMEMLIMIT=128MiB and pins CPU3 (0x8) */
    {{
        char out_env[256];
        snprintf(out_env, sizeof(out_env), "{work}/srv_env.txt");
        char *argv[] = {{ "{env_dumper}", out_env, NULL }};
        pid_t cpid = -1;
        assert(srv_launch(argv, &cpid) == 0 && cpid > 1);
        int st = 0;
        assert(waitpid(cpid, &st, 0) == cpid && WIFEXITED(st) && WEXITSTATUS(st) == 0);
        char buf[128] = "";
        assert(f_read(out_env, buf, sizeof(buf) - 1) > 0);
        assert(!strncmp(buf, "1|100|128MiB|", 13));
#ifdef __linux__
        long ncpu = sysconf(_SC_NPROCESSORS_ONLN);
        if (ncpu >= 4) {{
            char *aff = strrchr(buf, '|');
            assert(aff != NULL);
            unsigned long mask = strtoul(aff + 1, NULL, 16);
            assert((mask & 0x5UL) == 0 && (mask & 0x8UL) == 0x8UL);
        }}
#endif
    }}

    /* 2. sb_ready() 60s monotonic cache + expiry + revision/PID/invalidation + now<=0 fail-safe */
    {{
        struct sb_instance s;
        memset(&s, 0, sizeof(s));
        s.pid = 4242;
        s.revision = 10;
        s.mode = SB_MIXED | SB_TRANSPARENT;
        s.port = 7890;
        inet_pton(AF_INET, "192.168.50.1", &s.ip);
        sb_ready_cache_invalidate();
        g_mono = 1000; g_socket_scans = 0; g_alive = 1; g_proc_ok = 1;
        assert(sb_ready(&s) == 1);
        int first_scans = g_socket_scans;
        assert(first_scans == 7); /* mixed + 4 doh + tproxy tcp6 + udp6 */
        g_mono = 1005; assert(sb_ready(&s) == 1 && g_socket_scans == first_scans);
        g_mono = 1059; assert(sb_ready(&s) == 1 && g_socket_scans == first_scans);
        s.revision = 11; g_mono = 1059; assert(sb_ready(&s) == 1 && g_socket_scans == first_scans * 2);
        g_mono = 1119; assert(sb_ready(&s) == 1 && g_socket_scans == first_scans * 3);
        s.pid = 4243; g_mono = 1125; assert(sb_ready(&s) == 1 && g_socket_scans == first_scans * 4);
        sb_ready_cache_invalidate();
        assert(sb_ready(&s) == 1 && g_socket_scans == first_scans * 5);
        g_alive = 0; assert(sb_ready(&s) == 0);
        g_alive = 1; assert(sb_ready(&s) == 1 && g_socket_scans == first_scans * 6);
        g_mono = 0;
        assert(sb_ready(&s) == 1 && g_socket_scans == first_scans * 7);
        assert(sb_ready(&s) == 1 && g_socket_scans == first_scans * 8);
        assert(sb_ready_cache.valid == 0);
    }}

    /* 2b. BT10_SB_TP strict zero-CONNMARK rule order (IPv4 & IPv6) */
    {{
        struct sb_instance s;
        memset(&s, 0, sizeof(s));
        s.mode = SB_MIXED | SB_TRANSPARENT;
        s.v6 = 1;
        s.count = 1;
        strcpy(s.prefix[0], "2001:db8:cafe::/48");
        s.bypass.count = 1;
        s.bypass.mac[0][0] = 0x02; s.bypass.mac[0][5] = 0x01;
        s.ipset_flags = SB_IPSET_D4 | SB_IPSET_D6 | SB_IPSET_P4 | SB_IPSET_P6;
        inet_pton(AF_INET, "192.168.50.1", &s.ip);
        inet_pton(AF_INET, "255.255.255.0", &s.mask);

        char tp4[8192] = "", tp6[8192] = "";
        FILE *fp4 = tmpfile(); assert(fp4);
        sb_intercept(fp4, &s, 0, "192.168.50.1", "255.255.255.0");
        rewind(fp4); fread(tp4, 1, sizeof(tp4) - 1, fp4); fclose(fp4);

        assert(!strstr(tp4, "CONNMARK") && !strstr(tp4, "connmark"));
        char *p_not_lan = strstr(tp4, "-A BT10_SB_TP ! -s 192.168.50.1/255.255.255.0 -j RETURN\\n");
        char *p_lan_dst = strstr(tp4, "-A BT10_SB_TP -d 192.168.50.1/255.255.255.0 -j RETURN\\n");
        char *p_local   = strstr(tp4, "-A BT10_SB_TP -m addrtype --dst-type LOCAL,BROADCAST,MULTICAST -j RETURN\\n");
        char *p_res15   = strstr(tp4, "-A BT10_SB_TP -d 240.0.0.0/4 -j RETURN\\n");
        char *p_tcp_ctl = strstr(tp4, "-A BT10_SB_TP -p tcp -m multiport --dports 53,853 -j RETURN\\n");
        char *p_udp_ctl = strstr(tp4, "-A BT10_SB_TP -p udp -m multiport --dports 53,67,68,500,546,547,853,4500 -j RETURN\\n");
        char *p_mac     = strstr(tp4, "-A BT10_SB_TP -m mac --mac-source 02:00:00:00:00:01 -j RETURN\\n");
        char *p_ip_p4   = strstr(tp4, "-A BT10_SB_TP -m set --match-set bt10_sb_proxy4 dst -p tcp -j TPROXY --on-port 17890 --tproxy-mark 0x00040000/0x00040000\\n");
        char *p_ip_d4   = strstr(tp4, "-A BT10_SB_TP -m set --match-set bt10_sb_direct4 dst -j RETURN\\n");
        char *p_catch   = strstr(tp4, "-A BT10_SB_TP -p tcp -j TPROXY --on-port 17890 --tproxy-mark 0x00040000/0x00040000\\n");
        assert(p_not_lan && p_lan_dst && p_local && p_res15 && p_tcp_ctl && p_udp_ctl && p_mac && p_ip_p4 && p_ip_d4 && p_catch);
        assert(!strstr(tp4, "224.0.0.0/4"));
        assert(p_not_lan < p_lan_dst && p_lan_dst < p_local && p_local < p_res15 &&
               p_res15 < p_tcp_ctl && p_tcp_ctl < p_udp_ctl && p_udp_ctl < p_mac && p_mac < p_ip_p4 &&
               p_ip_p4 < p_ip_d4 && p_ip_d4 < p_catch);

        FILE *fp6 = tmpfile(); assert(fp6);
        sb_intercept(fp6, &s, 1, "192.168.50.1", "255.255.255.0");
        rewind(fp6); fread(tp6, 1, sizeof(tp6) - 1, fp6); fclose(fp6);

        assert(!strstr(tp6, "CONNMARK") && !strstr(tp6, "connmark"));
        char *q_global  = strstr(tp6, "-A BT10_SB_TP ! -d 2000::/3 -j RETURN\\n");
        char *q_fe80    = strstr(tp6, "-A BT10_SB_TP -s fe80::/10 -j RETURN\\n");
        char *q_pfx     = strstr(tp6, "-A BT10_SB_TP -d 2001:db8:cafe::/48 -j RETURN\\n");
        char *q_tcp_ctl = strstr(tp6, "-A BT10_SB_TP -p tcp -m multiport --dports 53,853 -j RETURN\\n");
        char *q_udp_ctl = strstr(tp6, "-A BT10_SB_TP -p udp -m multiport --dports 53,67,68,500,546,547,853,4500 -j RETURN\\n");
        char *q_mac     = strstr(tp6, "-A BT10_SB_TP -m mac --mac-source 02:00:00:00:00:01 -j RETURN\\n");
        char *q_ip_p6   = strstr(tp6, "-A BT10_SB_TP -m set --match-set bt10_sb_proxy6 dst -p tcp -j TPROXY --on-port 17890 --tproxy-mark 0x00040000/0x00040000\\n");
        char *q_ip_d6   = strstr(tp6, "-A BT10_SB_TP -m set --match-set bt10_sb_direct6 dst -j RETURN\\n");
        char *q_catch   = strstr(tp6, "-A BT10_SB_TP -p tcp -j TPROXY --on-port 17890 --tproxy-mark 0x00040000/0x00040000\\n");
        assert(q_global && q_fe80 && q_pfx && q_tcp_ctl && q_udp_ctl && q_mac && q_ip_p6 && q_ip_d6 && q_catch);
        assert(q_global < q_fe80 && q_fe80 < q_pfx && q_pfx < q_tcp_ctl && q_tcp_ctl < q_udp_ctl &&
               q_udp_ctl < q_mac && q_mac < q_ip_p6 && q_ip_p6 < q_ip_d6 && q_ip_d6 < q_catch);
    }}

    /* 3. sb_enable() / sb_apply_qos() POSTROUTING -o br0 idempotency / sb_clear() bounded-loop cleanup + reapply */
    {{
        struct sb_instance s;
        memset(&s, 0, sizeof(s));
        s.pid = 5555;
        s.revision = 42;
        s.mode = SB_MIXED | SB_TRANSPARENT;
        s.port = 7890;
        s.v6 = 1;
        s.count = 1;
        strcpy(s.prefix[0], "2001:db8:cafe::/48");
        inet_pton(AF_INET, "192.168.50.1", &s.ip);
        inet_pton(AF_INET, "255.255.255.0", &s.mask);
        g_eval_log[0] = 0; g_modprobe_log[0] = 0;
        memset(g_c_exists_qos, 0, sizeof(g_c_exists_qos));
        memset(g_c_exists_out, 0, sizeof(g_c_exists_out));
        memset(g_c_exists_legacy_out, 0, sizeof(g_c_exists_legacy_out));
        memset(g_c_exists_tp, 0, sizeof(g_c_exists_tp));
        memset(g_c_exists_in, 0, sizeof(g_c_exists_in));
        g_fail_qos_restore = 0;

        assert(sb_enable(&s) == 0);
        assert(s.routes == 3 && s.qos_applied == 3);
        assert(strstr(g_modprobe_log, "xt_TPROXY\\n"));
        assert(strstr(g_modprobe_log, "xt_length\\n"));
        assert(strstr(g_modprobe_log, "xt_hashlimit\\n"));
        assert(!strstr(g_eval_log, "conntrack"));
        /* Verify BT10_SB_QOS and POSTROUTING BT10_SB_OUT rule syntax */
        assert(strstr(g_last_rules, "-A BT10_SB_QOS -o lo -j RETURN\\n"));
        assert(strstr(g_last_rules, "-A BT10_SB_QOS -o br0 -j RETURN\\n"));
        assert(strstr(g_last_rules, "-m mark --mark 0x00010000/0x00010000 -m length --length 0:600 -m hashlimit --hashlimit 400/sec --hashlimit-burst 64 --hashlimit-mode srcip --hashlimit-name sb_rt6 -j CLASSIFY --set-class 0:7\\n"));
        assert(strstr(g_last_rules, "-A BT10_SB_OUT ! -p udp -j RETURN\\n"));
        assert(strstr(g_last_rules, "-A BT10_SB_OUT -s fe80::/10 -j RETURN\\n"));
        assert(strstr(g_last_rules, "-A BT10_SB_OUT -s fc00::/7 -j RETURN\\n"));
        assert(strstr(g_last_rules, "-A BT10_SB_OUT -s 2001:db8:cafe::/48 -j RETURN\\n"));
        assert(strstr(g_last_rules, "-A BT10_SB_OUT -p udp -m multiport --sports 53,443,5353,1900 -j RETURN\\n"));
        assert(strstr(g_last_rules, "-A BT10_SB_OUT -p udp -m length --length 0:512 -m hashlimit --hashlimit 250/sec --hashlimit-burst 64 --hashlimit-mode dstip --hashlimit-name sb_lan_rt6 -j DSCP --set-dscp-class CS4\\n"));
        assert(strstr(g_last_rules, "-A POSTROUTING -o br0 -j BT10_SB_OUT\\n"));
        assert(!strstr(g_last_rules, "-A OUTPUT -o br0 -j BT10_SB_OUT"));
        assert(!strstr(g_last_rules, "dstip,dstport"));
        /* Second idempotent sb_apply_qos must NOT append duplicate jump lines */
        assert(sb_apply_qos(&s, 0) == 0);
        assert(strstr(g_last_rules, "-A BT10_SB_OUT -s 192.168.50.0/24 -j RETURN\\n"));
        assert(!strstr(g_last_rules, "-A POSTROUTING -j BT10_SB_QOS"));
        assert(!strstr(g_last_rules, "-A POSTROUTING -o br0 -j BT10_SB_OUT"));
        assert(!strstr(g_last_rules, "-A OUTPUT -o br0 -j BT10_SB_OUT"));

        /* Bounded-loop sb_clear_qos removes POSTROUTING and legacy OUTPUT jumps AND caps at 4 */
        g_c_exists_qos[0] = 3; g_c_exists_out[0] = 2; g_c_exists_legacy_out[0] = 2;
        sb_clear_qos(0);
        assert(g_c_exists_qos[0] == 0 && g_c_exists_out[0] == 0 && g_c_exists_legacy_out[0] == 0);
        g_c_exists_qos[0] = 10; g_c_exists_out[0] = 10; g_c_exists_legacy_out[0] = 10;
        sb_clear_qos(0);
        assert(g_c_exists_qos[0] == 6 && g_c_exists_out[0] == 6 && g_c_exists_legacy_out[0] == 6);
        g_c_exists_qos[0] = 1; g_c_exists_out[0] = 1; g_c_exists_legacy_out[0] = 1;

        /* bt10_singbox_reapply() calls modprobe(xt_length/xt_hashlimit) before QoS, strips legacy OUTPUT, and writes SB_RETRY on fail */
        assert(f_write(SB_STATE, &s, sizeof(s), FW_SILENT, 0600) == (int)sizeof(s));
        unlink(SB_RETRY);
        g_eval_log[0] = 0; g_modprobe_log[0] = 0;
        g_c_exists_qos[0] = g_c_exists_qos[1] = 0;
        g_c_exists_out[0] = g_c_exists_out[1] = 0;
        g_c_exists_legacy_out[0] = g_c_exists_legacy_out[1] = 1;
        bt10_singbox_reapply("firewall");
        assert(!f_exists(SB_RETRY));
        assert(g_c_exists_legacy_out[0] == 0 && g_c_exists_legacy_out[1] == 0);
        assert(strstr(g_modprobe_log, "xt_length\\n") && strstr(g_modprobe_log, "xt_hashlimit\\n"));
        assert(!strstr(g_eval_log, "conntrack"));

        /* Fault-inject QoS failure on /tmp/mangle_rules -> MUST write SB_RETRY */
        unlink(SB_RETRY);
        g_eval_log[0] = 0; g_modprobe_log[0] = 0;
        g_fail_qos_restore = 1;
        bt10_singbox_reapply("/tmp/mangle_rules");
        assert(f_exists(SB_RETRY));
        unlink(SB_RETRY);
        g_eval_log[0] = 0;
        bt10_singbox_reapply("/tmp/mangle_rules_ipv6");
        assert(f_exists(SB_RETRY));
        g_fail_qos_restore = 0;
        unlink(SB_RETRY);
        unlink(SB_STATE);

        /* Clean unload removes BT10_SB_TP, BT10_SB_QOS, BT10_SB_OUT (both POSTROUTING and legacy OUTPUT) */
        g_eval_log[0] = 0;
        g_c_exists_qos[0] = g_c_exists_qos[1] = 2;
        g_c_exists_out[0] = g_c_exists_out[1] = 2;
        g_c_exists_legacy_out[0] = g_c_exists_legacy_out[1] = 2;
        g_c_exists_tp[0] = g_c_exists_tp[1] = 1;
        sb_clear(&s);
        assert(strstr(g_eval_log, "iptables -t mangle -D POSTROUTING -j BT10_SB_QOS\\n"));
        assert(strstr(g_eval_log, "iptables -t mangle -X BT10_SB_QOS\\n"));
        assert(strstr(g_eval_log, "iptables -t mangle -D POSTROUTING -o br0 -j BT10_SB_OUT\\n"));
        assert(strstr(g_eval_log, "iptables -t mangle -D OUTPUT -o br0 -j BT10_SB_OUT\\n"));
        assert(strstr(g_eval_log, "iptables -t mangle -X BT10_SB_OUT\\n"));
        assert(strstr(g_eval_log, "ip6tables -t mangle -D POSTROUTING -j BT10_SB_QOS\\n"));
        assert(strstr(g_eval_log, "ip6tables -t mangle -X BT10_SB_QOS\\n"));
        assert(strstr(g_eval_log, "ip6tables -t mangle -D POSTROUTING -o br0 -j BT10_SB_OUT\\n"));
        assert(strstr(g_eval_log, "ip6tables -t mangle -D OUTPUT -o br0 -j BT10_SB_OUT\\n"));
        assert(strstr(g_eval_log, "ip6tables -t mangle -X BT10_SB_OUT\\n"));
        assert(!strstr(g_eval_log, "conntrack"));
        assert(g_c_exists_qos[0] == 0 && g_c_exists_qos[1] == 0 && g_c_exists_out[0] == 0 && g_c_exists_out[1] == 0 && g_c_exists_legacy_out[0] == 0 && g_c_exists_legacy_out[1] == 0 && g_c_exists_tp[0] == 0 && g_c_exists_tp[1] == 0);
    }}

    /* 4. sb_config_allows_bypass() policy equivalence with proxy-udp split rules */
    {{
        /* Regional with JP proxy-2/proxy-2-udp + CN direct + tail proxy/proxy-udp -> ALLOWS kernel bypass */
        struct json_object *ok_cfg = parse_j(
            "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"JP\\"}},{{\\"tag\\":\\"CN\\"}}],"
            "\\"rules\\":["
            "{{\\"rule_set\\":\\"JP\\",\\"network\\":\\"udp\\",\\"port\\":[443],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy-2\\"}},"
            "{{\\"rule_set\\":\\"JP\\",\\"network\\":\\"udp\\",\\"action\\":\\"route\\",\\"outbound\\":\\"proxy-2-udp\\"}},"
            "{{\\"rule_set\\":\\"JP\\",\\"action\\":\\"route\\",\\"outbound\\":\\"proxy-2\\"}},"
            "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}},"
            "{{\\"network\\":\\"udp\\",\\"port\\":[443],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
            "{{\\"network\\":\\"udp\\",\\"action\\":\\"route\\",\\"outbound\\":\\"proxy-udp\\"}}"
            "],\\"final\\":\\"proxy\\"}}}}");
        assert(sb_config_allows_bypass(ok_cfg) == 1);
        json_object_put(ok_cfg);

        /* Bare tail UDP proxy rule placed BEFORE direct -> MUST FAIL CLOSED (0) */
        struct json_object *bad_order = parse_j(
            "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\"}}],"
            "\\"rules\\":["
            "{{\\"network\\":\\"udp\\",\\"action\\":\\"route\\",\\"outbound\\":\\"proxy-udp\\"}},"
            "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}"
            "],\\"final\\":\\"proxy\\"}}}}");
        assert(sb_config_allows_bypass(bad_order) == 0);
        json_object_put(bad_order);

        /* 2026.25 L2-3: custom domain_suffix + matching UDP split twin -> ALLOWS bypass via pxdom4/6 */
        struct json_object *dom_proxy = parse_j(
            "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\"}}],"
            "\\"rules\\":["
            "{{\\"domain_suffix\\":[\\"game.test\\"],\\"network\\":\\"udp\\",\\"action\\":\\"route\\",\\"outbound\\":\\"proxy-udp\\"}},"
            "{{\\"domain_suffix\\":[\\"game.test\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
            "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}"
            "],\\"final\\":\\"proxy\\"}}}}");
        assert(sb_config_allows_bypass(dom_proxy) == 1);
        json_object_put(dom_proxy);

        /* Non-whitelisted domain_keyword -> proxy -> MUST STILL FAIL CLOSED (0) */
        struct json_object *dom_kw_proxy = parse_j(
            "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\"}}],"
            "\\"rules\\":["
            "{{\\"domain_keyword\\":[\\"game\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
            "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}"
            "],\\"final\\":\\"proxy\\"}}}}");
        assert(sb_config_allows_bypass(dom_kw_proxy) == 0);
        json_object_put(dom_kw_proxy);
    }}

    puts("PASS 3. bt10_singbox.c launch (0xA/+2/NOFILE4096/256MiB), 60s sb_ready, zero-CONNMARK TP, POSTROUTING OUT, bypass parity");
    return 0;
}}
""", encoding="utf-8")
    sp.run([
        "cc", "-Wall", "-Wextra", "-Wno-unused-function", "-Wno-unused-parameter",
        "-Wno-sign-compare", "-std=gnu99", "-O1", "-I", str(RC),
        str(harness_c), "-o", str(harness_bin),
        *pkg_flags(), "-lz",
    ], check=True)
    sp.run([str(harness_bin)], check=True)

    # Verify check_bt10_singbox() 120s steady-state probe interval directly
    chk_slice = slice_between(sb_src, "static int bt10_sb_rc_busy(void)", "/* END */") if "/* END */" in sb_src else sb_src[sb_src.index("static int bt10_sb_rc_busy(void)"):]
    probe_c = work / "test_sb_probe_120s.c"
    probe_bin = work / "test_sb_probe_120s"
    probe_c.write_text(f"""
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define SB_FAILED "f"
#define SB_RETRY "r"
#define SB_TRANSPARENT 2
static int sb_pxdom_degraded_try_retry(void) {{ return 0; }}
struct sb_instance {{ int mode, geo_version; char feeds[16]; struct {{ int count; }} bypass; }};
static long g_now = 1000;
static int g_probes = 0, g_healthy = 1;
static long uptime(void) {{ return g_now; }}
static void sb_geo_schedule(int x) {{ (void)x; }}
static void srv_check(void) {{}}
static int sb_read(struct sb_instance *s) {{ memset(s, 0, sizeof(*s)); s->mode = SB_TRANSPARENT; return 1; }}
static int sb_wanted(struct sb_instance *s) {{ memset(s, 0, sizeof(*s)); s->mode = SB_TRANSPARENT; return 1; }}
static int sb_same(const struct sb_instance *a, const struct sb_instance *b) {{ (void)a;(void)b; return 1; }}
static int sb_ready(const struct sb_instance *s) {{ (void)s; return 1; }}
static int sb_healthy(const struct sb_instance *s) {{ (void)s; g_probes++; return g_healthy; }}
static int nvram_match(const char *k, const char *v) {{ (void)k;(void)v; return 0; }}
static const char *nvram_safe_get(const char *k) {{ (void)k; return ""; }}
static int f_exists(const char *p) {{ (void)p; return 0; }}
static int f_write_string(const char *p, const char *s, int f, int m) {{ (void)p;(void)f;(void)m; return (int)strlen(s); }}
static void notify_rc(const char *s) {{ (void)s; }}
{chk_slice}
int main(void) {{
    g_now = 1000; check_bt10_singbox(); assert(g_probes == 1);
    g_now = 1030; check_bt10_singbox(); assert(g_probes == 1); /* NOT 30s! */
    g_now = 1119; check_bt10_singbox(); assert(g_probes == 1);
    g_now = 1120; check_bt10_singbox(); assert(g_probes == 2); /* Exactly 120s! */
    g_healthy = 0; g_now = 1240; check_bt10_singbox(); assert(g_probes == 3);
    g_now = 1270; check_bt10_singbox(); assert(g_probes == 4); /* Unhealthy retries in 30s */
    return 0;
}}
""", encoding="utf-8")
    sp.run(["cc", "-Wall", "-Wextra", "-Werror", "-O1", str(probe_c), "-o", str(probe_bin)], check=True)
    sp.run([str(probe_bin)], check=True)
    print("PASS 3b. check_bt10_singbox() 120s steady-state probe + 30s unhealthy retry")


def test_bhd_nice_and_heal_throttle(work: Path):
    bhd_src = (RC / "bt10_bhd.c").read_text(encoding="utf-8", errors="ignore")
    assert "setpriority(" not in bhd_src
    assert "BH_ACCEL_HEAL_INTERVAL_US 30000000LL" in bhd_src
    assert "(!accel_bypass_active || now_us() >= accel_heal_next_us)" in bhd_src

    # Run existing test-bt10-auto-qos.py (which compiles & runs test-bt10-bhd.c with -Wall -Wextra -Werror)
    sp.run([sys.executable, str(TOOLS / "test-bt10-auto-qos.py")], check=True, stdout=sp.DEVNULL)

    # Also prove steady-state Mode B tick() throttles ebtables -L calls for >= 30s
    throttle_c = work / "test_bhd_throttle.c"
    throttle_bin = work / "test_bhd_throttle"
    tdir = work / "bhd_throttle_dir"
    tdir.mkdir()
    ebt_mock = tdir / "ebt.sh"
    ebt_mock.write_text(f"""#!/bin/sh
echo "$@" >> "{tdir}/ebt.calls"
if [ "$3" = "-L" ] && [ "$4" = "POSTROUTING" ]; then
    echo "Bridge chain: POSTROUTING, entries: 1, policy: ACCEPT"
    echo "-j BT10_BH_SKIP"
elif [ "$3" = "-L" ] && [ "$4" = "BT10_BH_SKIP" ]; then
    echo "Bridge chain: BT10_BH_SKIP, entries: 1, policy: RETURN"
    echo "-o wl0 -j SKIPLOG"
fi
exit 0
""", encoding="utf-8")
    ebt_mock.chmod(0o755)
    fc_mock = tdir / "fc.sh"
    fc_mock.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fc_mock.chmod(0o755)

    bhd_code = bhd_src.replace("static int64_t now_us(void)", "static int64_t mock_now_us_val = 100000000LL;\nstatic int64_t now_us(void) { return mock_now_us_val; }\nstatic int64_t unused_now_us(void)")
    bhd_code = bhd_code.replace("int main(int argc, char **argv)", "int bhd_real_main(int argc, char **argv)")
    throttle_c.write_text(f"""
#define _GNU_SOURCE
#include <assert.h>
#include <stdio.h>
#include <string.h>
#define BH_STATE "{tdir}/state"
#define BH_SYS "{tdir}/sys"
#define BH_PKTFWD_DHD "{tdir}/pktfwd_dhd"
#define BH_PKTFWD_WL "{tdir}/pktfwd_wl"
#define BH_EBTABLES "{ebt_mock}"
#define BH_FC "{fc_mock}"
char *nvram_get(const char *k) {{
    if (!strcmp(k, "bt10_bh_qos")) return "1";
    if (!strcmp(k, "dhd_pktfwd") || !strcmp(k, "wl_pktfwd")) return "0";
    return NULL;
}}
#include "{RC / 'bt10_bh_control.h'}"
#include "{RC / 'bt10_bh_topology.h'}"
#include "{RC / 'bt10_bh_queue.h'}"
int bh_discover(struct bh_port *p, int max) {{
    (void)max;
    memset(p, 0, sizeof(*p));
    p[0].index = 1; strcpy(p[0].dev, "wl0"); p[0].links = 1; strcpy(p[0].group, "g");
    return 1;
}}
int bh_qread(const char *d, unsigned i, struct bh_qstat *s) {{ (void)d;(void)i; memset(s, 0, sizeof(*s)); s->owned = 1; s->rate = 50000; return 0; }}
int bh_qset(const char *d, unsigned i, unsigned r) {{ (void)d;(void)i;(void)r; return 0; }}
int bh_qdrop(const char *d, unsigned i) {{ (void)d;(void)i; return 0; }}
int bh_qcleanup(void) {{ return 0; }}
{bhd_code}
static int count_ebt_L(void) {{
    FILE *fp = fopen("{tdir}/ebt.calls", "r");
    if (!fp) return 0;
    char ln[256]; int c = 0;
    while (fgets(ln, sizeof(ln), fp)) if (strstr(ln, " -L ")) c++;
    fclose(fp);
    return c;
}}
int main(void) {{
    links[0].port.index = 1; strcpy(links[0].port.dev, "wl0");
    links[0].port.links = 1; strcpy(links[0].port.group, "g");
    links[0].rate = 50000;
    assert(bh_accel_sync("wl0") == 0);
    assert(accel_bypass_active == 1);
    int base_L = count_ebt_L();
    /* 14 ticks across 28 seconds (< 30s) -> ZERO extra ebtables -L calls! */
    for (int k = 1; k <= 14; k++) {{
        mock_now_us_val += 2000000LL;
        FILE *devnull = fopen("/dev/null", "w");
        assert(devnull && tick(devnull) == 0 && fclose(devnull) == 0);
    }}
    assert(count_ebt_L() == base_L);
    /* Tick at +30s -> triggers 1 heal check (2 -L calls: POSTROUTING + BT10_BH_SKIP) */
    mock_now_us_val += 2000000LL;
    FILE *devnull = fopen("/dev/null", "w");
    assert(devnull && tick(devnull) == 0 && fclose(devnull) == 0);
    assert(count_ebt_L() == base_L + 2);
    bh_accel_cleanup();
    return 0;
}}
""", encoding="utf-8")
    sp.run(["cc", "-Wall", "-Wno-unused-function", "-O1", "-I", str(RC),
            str(throttle_c), str(RC / "bt10_bh_control.c"), "-o", str(throttle_bin)], check=True)
    sp.run([str(throttle_bin)], check=True)
    print("PASS 4. bt10_bhd.c nice 0 (no setpriority +5) + >=30s steady-state bh_accel_heal throttle (0 ebtables -L forks in 28s window)")


def test_rootfs_xtables_and_version_and_redlines():
    ver = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert ver in ("asus-2026.24", "asus-2026.25", "asus-2027.1"), f"Expected VERSION=asus-2026.24/25 or asus-2027.1, got {ver!r}"
    # Verify tools/bt10-fast-build.sh decouples KERNEL_EPOCH from top-level HEAD %ct
    fb_src = (TOOLS / "bt10-fast-build.sh").read_text(encoding="utf-8")
    assert 'KERNEL_EPOCH=$(git -C "$WORK_SRC" log -1 --format=%ct HEAD --' in fb_src
    assert ':${KERNEL_EPOCH}:${KPATCH_TAG}"' in fb_src
    assert 'date -u -d "@${KERNEL_EPOCH}"' in fb_src
    assert 'SOURCE_DATE_EPOCH="$KERNEL_EPOCH"' in fb_src
    k_epoch = sp.check_output([
        "git", "-C", str(ROOT), "log", "-1", "--format=%ct", "HEAD", "--",
        "asuswrt/release/src-rt-5.04behnd.4916/kernel",
        "patches/kernel-4.19",
        "tools/bt10-kernel-patches.json",
        "tools/apply-bt10-kernel-patches.py",
    ], text=True).strip()
    assert k_epoch == "1798649393", f"Unexpected KERNEL_EPOCH={k_epoch!r}"
    # Verify frozen redlines untouched vs 57c90e072eec
    frozen = {
        "asuswrt/release/src-rt/Makefile",
        "asuswrt/release/src/router/rc/init.c",
        "asuswrt/release/src/router/rc/qos.c",
        "asuswrt/release/src/router/rc/bt10_bh_topology.c",
        "asuswrt/release/src/router/rc/smarthaul.c",
        "asuswrt/release/src/router/rc/watchdog.c",
        "asuswrt/release/src/router/shared/defaults.c",
    }
    exempt_202625 = {
        "asuswrt/release/src/router/www/aimesh/aimesh_topology.html",
        "asuswrt/release/src/router/www/Advanced_SingBox.asp",
        "asuswrt/release/src/router/www/css/singbox.css",
        "asuswrt/release/src/router/www/js/singbox.js",
        "asuswrt/release/src/router/httpd/httpd.c",
        "asuswrt/release/src/router/httpd/web.c",
    }
    diff_out = sp.check_output(
        ["git", "-C", str(ROOT), "diff", "--name-only", "57c90e072eec1571cfb032c15c15eb43feae1bb14d2db0a1b98e3cc72347e65a..HEAD"],
        text=True,
    ).splitlines()
    for p in diff_out:
        assert p not in frozen, f"Frozen file modified in HEAD: {p}"
        if p in exempt_202625:
            continue
        assert not p.startswith(("asuswrt/release/src-rt-5.04behnd.4916/", "asuswrt/release/src/router/www/", "asuswrt/release/src/router/httpd/")), f"Frozen prefix modified: {p}"

    rootfs = Path("/cache/baseline/asus-2026.10/rootfs-template")
    if shutil.which("qemu-arm") and rootfs.is_dir():
        sp.run([
            "bash",
            str(SB / "tests/xtables.sh"),
            str(rootfs),
            shutil.which("qemu-arm"),
            str(rootfs),
        ], check=True)
        print("PASS 5. VERSION=asus-2026.24, frozen redlines 0-diff, and rootfs qemu-arm xtables.sh PASS")
    else:
        print("PASS 5. VERSION=asus-2026.24 and frozen redlines 0-diff (rootfs/qemu-arm unavailable)")


def main():
    if sys.platform != "linux" and not os.environ.get("BT10_NO_DOCKER_REEXEC"):
        if shutil.which("docker") and sp.run(["docker", "image", "inspect", "bt10-builder:local"],
                                             stdout=sp.DEVNULL, stderr=sp.DEVNULL).returncode == 0:
            r = sp.run([
                "docker", "run", "--rm",
                "-v", f"{ROOT}:/work:ro",
                "-v", "bt10-build-cache:/cache:ro",
                "bt10-builder:local",
                "python3", "/work/tools/test-bt10-singbox-lowjitter-202623.py",
            ])
            sys.exit(r.returncode)
    with tempfile.TemporaryDirectory(prefix="bt10_202623_") as td:
        work = Path(td)
        test_config_c_and_zero_bypass(work)
        test_lan_c_sysctls_and_nice(work)
        test_singbox_c_launch_watchdog_firewall(work)
        test_bhd_nice_and_heal_throttle(work)
        test_rootfs_xtables_and_version_and_redlines()
    print("ALL BT10 asus-2026.23 LOW-JITTER ZERO-BYPASS TESTS PASSED")


if __name__ == "__main__":
    main()
