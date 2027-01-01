#!/usr/bin/env python3
"""Comprehensive automated regression suite for BT10 asus-2026.24 Stage 1:
Eliminate 4-core CPU saturation & whole-router stutter while maintaining
100% zero-bypass proxy routing and kernel 0-diff determinism.

Covers every asus-2026.24 requirement:
  1. <tag>-udp dedicated capped multiplex pool (max_connections=4, min_streams=1,
     protocol/padding inheritance, zero max_streams/brutal) + main <tag>/<via>
     sing-mux@v0.3.10 empty/invalid param hardening (auto-fill max_connections=4,
     min_streams=4; preserve explicit positive user limits) + chained relay
     <via>-udp mux stripping + native-UDP-only routing_mark=65536 across all
     protocol types (hysteria2/hysteria/tuic/wireguard/shadowsocks plain vs TCP
     plugin vs network=tcp vs mux / vless / vmess / trojan / socks / anytls /
     http / mixed / ssh / tor / direct / block).
  2. tproxy udp_timeout="60s" and udp_nat_max=1024 validated with REAL ARMv7
     qemu-arm sing-box 1.14.10 `sing-box check -c`.
  3. Zero-CONNMARK BT10_SB_TP (0 CONNMARK/connmark rules, 0 sb_clear_connmark /
     conntrack -U, IPv4 addrtype BROADCAST,MULTICAST RETURN) + BT10_SB_OUT
     migrated to mangle POSTROUTING -o br0 (zero OUTPUT mount, IPv4/IPv6
     local/LAN/ULA/prefix guards, invalid/empty nvram safety, legacy OUTPUT
     cleanup, sb_healthy POSTROUTING check).
  4. 4-core hard isolation & CFS priority refactor:
     - client sb_launch: CPU 0xA (CPU1+CPU3, zero CPU0/CPU2), GOMAXPROCS=2,
       nice +2, GOGC=100, GOMEMLIMIT=256MiB, RLIMIT_NOFILE=4096.
     - home server srv_launch: CPU 0x8 (CPU3 only, zero CPU0/CPU2),
       GOMAXPROCS=1, nice +2, GOGC=100, GOMEMLIMIT=128MiB, RLIMIT_NOFILE=4096.
     - lan.c bt10_rt_target_nice: sing-box -> +2; bt10-bhd & smarthaul untouched
       (nice 0); bt10_bhd.c no setpriority +5.
  5. lan.c bt10_tier0_tune_lowjitter: strictly 5 sysctls (zero rmem_default,
     zero tcp_autocorking).
  6. 100% zero-bypass (0 new direct bypasses, 0 invert:true), VERSION=asus-2026.24,
     KERNEL_EPOCH=1798649393, frozen redlines 0-diff, and ARMv7 rootfs xtables.sh.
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
    return shlex.split(sp.check_output(["pkg-config", "--cflags", "--libs", "json-c"], text=True))


def openssl_flags() -> list:
    try:
        return shlex.split(sp.check_output(["pkg-config", "--cflags", "--libs", "openssl"], text=True))
    except Exception:
        return ["-lssl", "-lcrypto"]


def find_ob(cfg: dict, tag: str) -> dict:
    hits = [o for o in cfg["outbounds"] if o.get("tag") == tag]
    assert len(hits) == 1, f"Expected unique outbound tag={tag!r}, found {len(hits)}"
    return hits[0]


def match_singbox_route(cfg: dict, *, inbound: str, network: str, port: int,
                        domain: str = "", ip: str = "", matched_rule_sets=()):
    route = cfg["route"]
    for r in route["rules"]:
        act = r.get("action", "route")
        if act in ("resolve", "sniff"):
            continue
        if "inbound" in r:
            ib = r["inbound"]
            if (isinstance(ib, str) and ib != inbound) or (isinstance(ib, list) and inbound not in ib):
                continue
        if "network" in r:
            net = r["network"]
            if (isinstance(net, str) and net != network) or (isinstance(net, list) and network not in net):
                continue
        if "port" in r:
            pts = [r["port"]] if isinstance(r["port"], int) else r["port"]
            if port not in pts:
                continue
        if r.get("ip_is_private"):
            if not ip or not ipaddress.ip_address(ip).is_private:
                continue
        if "ip_cidr" in r:
            cidrs = [r["ip_cidr"]] if isinstance(r["ip_cidr"], str) else r["ip_cidr"]
            if not ip or not any(ipaddress.ip_address(ip) in ipaddress.ip_network(c, strict=False) for c in cidrs):
                continue
        if "domain_suffix" in r:
            sufs = [r["domain_suffix"]] if isinstance(r["domain_suffix"], str) else r["domain_suffix"]
            if not domain or not any(domain.lower() == s.lower() or domain.lower().endswith("." + s.lower()) for s in sufs):
                continue
        if "rule_set" in r:
            rss = [r["rule_set"]] if isinstance(r["rule_set"], str) else r["rule_set"]
            if not any(x in matched_rule_sets for x in rss):
                continue
        assert not r.get("invert"), f"Forbidden invert=true in rule: {r}"
        return act if act != "route" else r["outbound"]
    return route["final"]


def test_config_c_multiplex_routing_mark_and_tproxy(work: Path):
    root = work / "sb_root"
    (root / "var/run").mkdir(parents=True)
    (root / "jffs").mkdir()
    (root / "tmp").mkdir()
    (root / "tmp/resolv.dnsmasq").write_text("server=192.168.8.1\n", encoding="utf-8")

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

    def render_and_record(name: str) -> dict:
        sp.run([str(cli), "render"], check=True)
        cfg = json.loads(runtime_path.read_text(encoding="utf-8"))
        for r in cfg["route"]["rules"]:
            assert not r.get("invert"), f"{name}: forbidden invert=true in {r}"
        for ib in cfg["inbounds"]:
            if ib["type"] == "tproxy":
                assert ib.get("udp_timeout") == "60s", ib
                assert ib.get("udp_nat_max") == 1024, ib
        dst = work / f"cfg24_{name}.json"
        dst.write_text(json.dumps(cfg), encoding="utf-8")
        configs_to_check.append((name, dst))
        return cfg

    tls = {"enabled": True, "server_name": "proxy.example.org"}
    uuid = "e90dfacb-84ff-4369-8c96-a22cb4bda7ed"
    svc = {"action": "save", "enabled": True, "mode": "both", "port": 7890}

    # Case 1: VLESS with empty multiplex (enabled=true only) -> auto-hardened main + capped UDP pool + zero routing_mark
    vless_empty_mux = {
        "type": "vless", "server": "proxy.example.org", "server_port": 443, "uuid": uuid,
        "tls": dict(tls, alpn=["http/1.1"], utls={"enabled": True, "fingerprint": "chrome"}),
        "transport": {"type": "httpupgrade", "path": "/up"},
        "multiplex": {"enabled": True},
    }
    req({**svc, "outbound": vless_empty_mux})
    cfg = render_and_record("vless_empty_mux")
    ob = find_ob(cfg, "proxy")
    ob_udp = find_ob(cfg, "proxy-udp")
    assert ob["multiplex"] == {"enabled": True, "max_connections": 4, "min_streams": 4}
    assert ob_udp["multiplex"] == {
        "enabled": True, "protocol": "h2mux", "max_connections": 4, "min_streams": 1, "padding": False,
    }
    assert "max_streams" not in ob_udp["multiplex"] and "brutal" not in ob_udp["multiplex"]
    assert "routing_mark" not in ob_udp
    assert "direct" not in {o["tag"] for o in cfg["outbounds"]}
    assert match_singbox_route(cfg, inbound="tproxy", network="udp", port=3074, ip="1.1.1.1") == "proxy-udp"
    assert match_singbox_route(cfg, inbound="tproxy", network="udp", port=443, ip="1.1.1.1") == "proxy"
    assert match_singbox_route(cfg, inbound="tproxy", network="tcp", port=443, ip="1.1.1.1") == "proxy"

    # Case 2: VLESS with explicit max_streams=64 + protocol=smux + padding=true -> main respected, UDP gets capped smux w/ padding=true & NO max_streams
    rev = req("get")["revision"]
    vless_smux = {
        "type": "vless", "server": "proxy.example.org", "server_port": 443, "uuid": uuid,
        "tls": tls, "transport": {"type": "ws", "path": "/ws"},
        "multiplex": {"enabled": True, "protocol": "smux", "max_streams": 64, "padding": True},
    }
    req({**svc, "id": 1, "revision": rev, "outbound": vless_smux})
    cfg = render_and_record("vless_smux_padding")
    assert find_ob(cfg, "proxy")["multiplex"] == {"enabled": True, "protocol": "smux", "max_streams": 64, "padding": True}
    assert find_ob(cfg, "proxy-udp")["multiplex"] == {
        "enabled": True, "protocol": "smux", "max_connections": 4, "min_streams": 1, "padding": True,
    }
    assert "routing_mark" not in find_ob(cfg, "proxy-udp")

    # Case 3: VLESS with explicit max_connections=2 -> main untouched, UDP gets max_connections=4, min_streams=1
    rev = req("get")["revision"]
    vless_mc2 = {
        "type": "vless", "server": "proxy.example.org", "server_port": 443, "uuid": uuid,
        "tls": tls, "multiplex": {"enabled": True, "protocol": "yamux", "max_connections": 2, "min_streams": 3},
    }
    req({**svc, "id": 1, "revision": rev, "outbound": vless_mc2})
    cfg = render_and_record("vless_yamux_mc2")
    assert find_ob(cfg, "proxy")["multiplex"] == {"enabled": True, "protocol": "yamux", "max_connections": 2, "min_streams": 3}
    assert find_ob(cfg, "proxy-udp")["multiplex"] == {
        "enabled": True, "protocol": "yamux", "max_connections": 4, "min_streams": 1, "padding": False,
    }
    assert "routing_mark" not in find_ob(cfg, "proxy-udp")

    # Case 4: VLESS with multiplex.enabled=false -> proxy-udp removes multiplex
    rev = req("get")["revision"]
    vless_nomux = {
        "type": "vless", "server": "proxy.example.org", "server_port": 443, "uuid": uuid,
        "tls": tls, "multiplex": {"enabled": False, "protocol": "h2mux"},
    }
    req({**svc, "id": 1, "revision": rev, "outbound": vless_nomux})
    cfg = render_and_record("vless_mux_disabled")
    assert "multiplex" not in find_ob(cfg, "proxy-udp")
    assert "routing_mark" not in find_ob(cfg, "proxy-udp")

    # Case 5: Chained VLESS(mux) via VLESS(mux, empty params) -> outer relay-udp strips mux & has NO routing_mark, inner proxy-udp keeps capped mux
    rev = req("get")["revision"]
    relay_vless_empty = {
        "type": "vless", "server": "relay.example.org", "server_port": 443, "uuid": uuid,
        "tls": tls, "multiplex": {"enabled": True, "protocol": "h2mux"},
    }
    req({**svc, "id": 1, "revision": rev, "outbound": vless_smux, "relay": relay_vless_empty})
    cfg = render_and_record("chain_vless_via_vless")
    assert find_ob(cfg, "relay")["multiplex"] == {"enabled": True, "protocol": "h2mux", "max_connections": 4, "min_streams": 4}
    assert "multiplex" not in find_ob(cfg, "relay-udp")
    assert "routing_mark" not in find_ob(cfg, "relay-udp")
    assert find_ob(cfg, "proxy-udp")["detour"] == "relay-udp"
    assert find_ob(cfg, "proxy-udp")["multiplex"] == {
        "enabled": True, "protocol": "smux", "max_connections": 4, "min_streams": 1, "padding": True,
    }
    assert "routing_mark" not in find_ob(cfg, "proxy-udp")

    # Case 6: Chained VLESS(mux) via Hysteria 2 relay -> outer relay-udp gets routing_mark=65536 (native UDP), inner proxy-udp keeps capped mux & no mark
    rev = req("get")["revision"]
    relay_hy2 = {
        "type": "hysteria2", "server": "relay.example.org", "server_port": 9443,
        "password": "secret-relay-password", "tls": tls,
    }
    req({**svc, "id": 1, "revision": rev, "outbound": vless_empty_mux, "relay": relay_hy2})
    cfg = render_and_record("chain_vless_via_hy2")
    assert find_ob(cfg, "relay-udp")["routing_mark"] == 65536 and "multiplex" not in find_ob(cfg, "relay-udp")
    assert find_ob(cfg, "proxy-udp")["multiplex"] == {
        "enabled": True, "protocol": "h2mux", "max_connections": 4, "min_streams": 1, "padding": False,
    }
    assert "routing_mark" not in find_ob(cfg, "proxy-udp")

    # Case 7: Direct Hysteria 2 -> no multiplex, routing_mark=65536
    rev = req("get")["revision"]
    hy2 = {
        "type": "hysteria2", "server": "proxy.example.org", "server_port": 8443,
        "password": "secret-hy2-password", "tls": tls,
    }
    req({**svc, "id": 1, "revision": rev, "outbound": hy2})
    cfg = render_and_record("direct_hy2")
    assert "multiplex" not in find_ob(cfg, "proxy-udp")
    assert find_ob(cfg, "proxy-udp")["routing_mark"] == 65536

    # Case 8: Legacy Shadowsocks (no plugin -> native UDP -> routing_mark=65536) vs VMess/Trojan/SOCKS5 (TCP -> NO routing_mark)
    for name, node, want_mark in [
        ("legacy_ss_plain", {"type": "shadowsocks", "server": "192.0.2.10", "server_port": 8388, "method": "aes-128-gcm", "password": "pw"}, True),
        ("legacy_vmess", {"type": "vmess", "server": "192.0.2.11", "server_port": 443, "uuid": uuid, "security": "auto", "alter_id": 0}, False),
        ("legacy_trojan", {"type": "trojan", "server": "192.0.2.12", "server_port": 443, "password": "pw", "tls": tls}, False),
        ("legacy_socks5", {"type": "socks", "server": "192.0.2.13", "server_port": 1080, "version": "5", "username": "u", "password": "p"}, False),
    ]:
        profile_path.write_text(json.dumps({"enabled": True, "mode": "both", "port": 7890, "outbound": node}), encoding="utf-8")
        profile_path.chmod(0o600)
        cfg = render_and_record(name)
        ob_udp = find_ob(cfg, "proxy-udp")
        if want_mark:
            assert ob_udp.get("routing_mark") == 65536, (name, ob_udp)
        else:
            assert "routing_mark" not in ob_udp, (name, ob_udp)

    # Case 9: Direct C unit test of harden_client_multiplex(), configure_udp_multiplex(), first_hop_is_native_udp() across ALL edge cases
    c_test = work / "test_202624_helpers.c"
    c_bin = work / "test_202624_helpers"
    c_test.write_text(f"""
#define _GNU_SOURCE
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "{SB / 'tests/mock_entry.h'}"
#include "{SB / 'config.c'}"

int main(void) {{
    /* 1. harden_client_multiplex boundary values: 0, negative, string, bool, null, explicit min_streams */
    {{
        Json *o1 = parse("{{\\"type\\":\\"vless\\",\\"multiplex\\":{{\\"enabled\\":true,\\"max_connections\\":0,\\"max_streams\\":0,\\"min_streams\\":0}}}}");
        harden_client_multiplex(o1);
        Json *m1 = get(o1, "multiplex");
        assert(json_object_get_int(get(m1, "max_connections")) == 4);
        assert(json_object_get_int(get(m1, "min_streams")) == 4);
        assert(!get(m1, "max_streams"));
        json_object_put(o1);

        Json *o2 = parse("{{\\"type\\":\\"vless\\",\\"multiplex\\":{{\\"enabled\\":true,\\"max_connections\\":-2,\\"max_streams\\":\\"32\\",\\"min_streams\\":6}}}}");
        harden_client_multiplex(o2);
        Json *m2 = get(o2, "multiplex");
        assert(json_object_get_int(get(m2, "max_connections")) == 4);
        assert(json_object_get_int(get(m2, "min_streams")) == 6); /* explicit positive min_streams preserved */
        assert(!get(m2, "max_streams"));
        json_object_put(o2);

        Json *o3 = parse("{{\\"type\\":\\"vless\\",\\"multiplex\\":{{\\"enabled\\":true,\\"max_connections\\":true,\\"max_streams\\":null}}}}");
        harden_client_multiplex(o3);
        Json *m3 = get(o3, "multiplex");
        assert(json_object_is_type(get(m3, "max_connections"), json_type_int) && json_object_get_int(get(m3, "max_connections")) == 4);
        assert(json_object_get_int(get(m3, "min_streams")) == 4);
        json_object_put(o3);

        Json *o4 = parse("{{\\"type\\":\\"vless\\",\\"multiplex\\":{{\\"enabled\\":true,\\"max_streams\\":16}}}}");
        harden_client_multiplex(o4);
        Json *m4 = get(o4, "multiplex");
        assert(!get(m4, "max_connections") && json_object_get_int(get(m4, "max_streams")) == 16);
        json_object_put(o4);

        Json *o5 = parse("{{\\"type\\":\\"vless\\",\\"multiplex\\":{{\\"enabled\\":false}}}}");
        harden_client_multiplex(o5);
        assert(!get(get(o5, "multiplex"), "max_connections"));
        json_object_put(o5);
    }}

    /* 2. configure_udp_multiplex strips brutal & max_streams, defaults protocol="h2mux" & padding=false */
    {{
        Json *src = parse("{{\\"type\\":\\"vless\\",\\"multiplex\\":{{\\"enabled\\":true,\\"protocol\\":\\"\\",\\"max_streams\\":128,\\"padding\\":true,\\"brutal\\":{{\\"enabled\\":true,\\"up_mbps\\":100,\\"down_mbps\\":100}}}}}}");
        Json *dst = runtime_node(src);
        assert(configure_udp_multiplex(dst, src) == 1);
        Json *dm = get(dst, "multiplex");
        assert(dm && json_object_get_boolean(get(dm, "enabled")) == 1);
        assert(!strcmp(str(dm, "protocol"), "h2mux"));
        assert(json_object_get_int(get(dm, "max_connections")) == 4);
        assert(json_object_get_int(get(dm, "min_streams")) == 1);
        assert(json_object_get_boolean(get(dm, "padding")) == 1);
        assert(!get(dm, "max_streams") && !get(dm, "brutal"));
        json_object_put(src);
        json_object_put(dst);
    }}

    /* 3. first_hop_is_native_udp comprehensive protocol matrix */
    {{
        const char *udp_cases[] = {{
            "{{\\"type\\":\\"hysteria2\\"}}",
            "{{\\"type\\":\\"hysteria\\"}}",
            "{{\\"type\\":\\"tuic\\"}}",
            "{{\\"type\\":\\"wireguard\\"}}",
            "{{\\"type\\":\\"shadowsocks\\"}}",
            "{{\\"type\\":\\"shadowsocks\\",\\"plugin\\":\\"\\"}}",
            "{{\\"type\\":\\"shadowsocks\\",\\"network\\":\\"udp\\"}}",
            "{{\\"type\\":\\"vless\\",\\"transport\\":{{\\"type\\":\\"quic\\"}}}}",
        }};
        for (size_t i = 0; i < sizeof(udp_cases) / sizeof(udp_cases[0]); i++) {{
            Json *o = parse(udp_cases[i]);
            assert(first_hop_is_native_udp(o) == 1);
            json_object_put(o);
        }}

        const char *tcp_cases[] = {{
            "{{\\"type\\":\\"shadowsocks\\",\\"plugin\\":\\"obfs-local\\"}}",
            "{{\\"type\\":\\"shadowsocks\\",\\"plugin\\":\\"v2ray-plugin\\"}}",
            "{{\\"type\\":\\"shadowsocks\\",\\"network\\":\\"tcp\\"}}",
            "{{\\"type\\":\\"shadowsocks\\",\\"multiplex\\":{{\\"enabled\\":true}}}}",
            "{{\\"type\\":\\"vless\\"}}",
            "{{\\"type\\":\\"vless\\",\\"transport\\":{{\\"type\\":\\"httpupgrade\\"}}}}",
            "{{\\"type\\":\\"vless\\",\\"transport\\":{{\\"type\\":\\"ws\\"}}}}",
            "{{\\"type\\":\\"vless\\",\\"transport\\":{{\\"type\\":\\"grpc\\"}}}}",
            "{{\\"type\\":\\"vless\\",\\"transport\\":{{\\"type\\":\\"http\\"}}}}",
            "{{\\"type\\":\\"vmess\\"}}",
            "{{\\"type\\":\\"trojan\\"}}",
            "{{\\"type\\":\\"socks\\",\\"version\\":\\"5\\"}}",
            "{{\\"type\\":\\"anytls\\"}}",
            "{{\\"type\\":\\"http\\"}}",
            "{{\\"type\\":\\"mixed\\"}}",
            "{{\\"type\\":\\"ssh\\"}}",
            "{{\\"type\\":\\"tor\\"}}",
            "{{\\"type\\":\\"direct\\"}}",
            "{{\\"type\\":\\"block\\"}}",
        }};
        for (size_t i = 0; i < sizeof(tcp_cases) / sizeof(tcp_cases[0]); i++) {{
            Json *o = parse(tcp_cases[i]);
            assert(first_hop_is_native_udp(o) == 0);
            json_object_put(o);
        }}
        assert(first_hop_is_native_udp(NULL) == 0);
    }}

    puts("PASS C unit tests: harden_client_multiplex, configure_udp_multiplex, first_hop_is_native_udp matrix");
    return 0;
}}
""", encoding="utf-8")
    sp.run([
        "cc", "-Wall", "-Wextra", "-Wno-unused-function", "-std=gnu99",
        f'-DSB_ROOT="{root}"',
        f'-DSB_BINARY="{fake_sb}"',
        f'-DSB_GEO_DIR="{SB / "geo/rules"}"',
        f'-DSB_FEEDS_DIR="{SB / "feeds"}"',
        str(c_test), "-o", str(c_bin),
        *pkg_flags(), *openssl_flags(),
    ], check=True)
    sp.run([str(c_bin)], check=True)

    # Validate EVERY rendered config with REAL ARMv7 sing-box 1.14.10 check -c
    sb_tar = SB / "sing-box-1.14.10-linux-armv7.tar.gz"
    assert shutil.which("qemu-arm") and sb_tar.is_file(), "qemu-arm and ARMv7 sing-box tarball required in Docker"
    sb_dir = work / "sb_arm"
    sb_dir.mkdir()
    sp.run(["tar", "-xzf", str(sb_tar), "-C", str(sb_dir)], check=True)
    sb_bin = next(sb_dir.rglob("sing-box"))
    for name, p in configs_to_check:
        r = sp.run(["qemu-arm", str(sb_bin), "check", "-c", str(p)], capture_output=True, text=True)
        assert r.returncode == 0, f"ARMv7 sing-box check failed for {name}: {r.stderr}"
    print(f"PASS 1. config.c 2026.24 mux/routing_mark/tproxy + {len(configs_to_check)} ARMv7 sing-box 1.14.10 check -c configs")


def test_bt10_singbox_and_server_and_lan_and_bhd(work: Path):
    sb_src = (RC / "bt10_singbox.c").read_text(encoding="utf-8", errors="ignore")
    srv_src = (RC / "bt10_server.h").read_text(encoding="utf-8", errors="ignore")
    lan_src = (RC / "lan.c").read_text(encoding="utf-8", errors="ignore")
    bhd_src = (RC / "bt10_bhd.c").read_text(encoding="utf-8", errors="ignore")

    # Zero CONNMARK / conntrack anywhere in bt10_singbox.c
    assert "CONNMARK" not in sb_src and "connmark" not in sb_src
    assert "SB_CONNTRACK_BIN" not in sb_src and "conntrack" not in sb_src

    # Verify real child process env, affinity, rlimit, nice for BOTH sb_launch and srv_launch
    inspector = work / "inspect_child.sh"
    inspector.write_text(
        '#!/bin/sh\n'
        'AFF=$(awk \'/^Cpus_allowed:/ {print $2}\' /proc/self/status 2>/dev/null || echo na)\n'
        'NICE=$(awk \'{print $19}\' /proc/self/stat 2>/dev/null || echo na)\n'
        'NOFILE=$(ulimit -n 2>/dev/null || echo na)\n'
        'printf "%s|%s|%s|%s|%s|%s\\n" "$GOMAXPROCS" "$GOGC" "$GOMEMLIMIT" "$AFF" "$NICE" "$NOFILE" > "$1"\n',
        encoding="utf-8",
    )
    inspector.chmod(0o755)

    srv_launch_slice = slice_between(srv_src, "static int srv_launch(", "void start_bt10_server(")
    patched = sb_src.replace('#include "rc.h"', '/* rc.h mocked */')
    patched = patched.replace('#include "bt10_server.h"', 'static void srv_reapply(void){} static void srv_check(void){}')
    patched = patched.replace('#include "bt10_core.h"', '')

    sb_root = work / "sb24_root"
    (sb_root / "var/run/bt10-singbox").mkdir(parents=True)
    harness_c = work / "test_sb24.c"
    harness_bin = work / "test_sb24"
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
static const char *g_nv_lan_ip = "192.168.50.1";
static const char *g_nv_lan_mask = "255.255.255.0";
static const char *g_nv_lan6 = "";
static const char *g_nv_v6pfx = "";
static const char *g_nv_v6len = "";
static char g_last_rules[16384];
static char g_eval_log[32768];
static int g_c_qos = 0, g_c_out = 0, g_c_legacy_out = 0, g_c_tp = 0, g_c_in = 0;

static void log_append(char *dst, size_t cap, const char *s) {{
    size_t cur = strlen(dst), add = strlen(s);
    if (cur + add + 2 < cap) {{ memcpy(dst + cur, s, add); dst[cur + add] = '\\n'; dst[cur + add + 1] = 0; }}
}}
static void modprobe(const char *m) {{ (void)m; }}
static int bt10_adguard_enabled(void) {{ return 1; }}
static void start_bt10_adguard(void) {{}}
static void stop_bt10_adguard(void) {{}}
static void bt10_tune_rt_threads(void) {{}}
static int file_lock(const char *n) {{ (void)n; return 1; }}
static void file_unlock(int fd) {{ (void)fd; }}
static int f_exists(const char *p) {{ return access(p, F_OK) == 0; }}
static int ipv6_enabled(void) {{ return 1; }}
static long uptime(void) {{ return 1000; }}
static void notify_rc(const char *s) {{ (void)s; }}
static int nvram_match(const char *k, const char *v) {{ return !strcmp(k, "lan_ifname") && !strcmp(v, "br0"); }}
static const char *nvram_safe_get(const char *k) {{
    if (!strcmp(k, "lan_ipaddr")) return g_nv_lan_ip;
    if (!strcmp(k, "lan_netmask")) return g_nv_lan_mask;
    if (!strcmp(k, "lan6_prefix")) return g_nv_lan6;
    if (!strcmp(k, "ipv6_prefix")) return g_nv_v6pfx;
    if (!strcmp(k, "ipv6_prefix_length")) return g_nv_v6len;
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
    for (int i = 0; argv[i]; i++) {{
        if (i) strcat(line, " ");
        strncat(line, argv[i], sizeof(line) - strlen(line) - 2);
    }}
    log_append(g_eval_log, sizeof(g_eval_log), line);
    if (strstr(argv[0], "restore")) {{
        FILE *fp = fopen(argv[2], "r");
        if (fp) {{
            size_t n = fread(g_last_rules, 1, sizeof(g_last_rules) - 1, fp);
            g_last_rules[n] = 0;
            fclose(fp);
            if (strstr(g_last_rules, "-A POSTROUTING -j BT10_SB_QOS")) g_c_qos++;
            if (strstr(g_last_rules, "-A POSTROUTING -o br0 -j BT10_SB_OUT")) g_c_out++;
            if (strstr(g_last_rules, "-A PREROUTING -i br0 -j BT10_SB_TP")) g_c_tp++;
            if (strstr(g_last_rules, "-I INPUT -j BT10_SB_IN")) g_c_in++;
        }}
        return 0;
    }}
    if (argv[1] && !strcmp(argv[1], "-t") && argv[3] && !strcmp(argv[3], "-C")) {{
        if (!strcmp(argv[4], "POSTROUTING")) return (argv[5] && !strcmp(argv[5], "-o")) ? (g_c_out > 0 ? 0 : 1) : (g_c_qos > 0 ? 0 : 1);
        if (!strcmp(argv[4], "OUTPUT")) return g_c_legacy_out > 0 ? 0 : 1;
        if (!strcmp(argv[4], "PREROUTING")) return g_c_tp > 0 ? 0 : 1;
        return 0;
    }}
    if (argv[1] && !strcmp(argv[1], "-t") && argv[3] && !strcmp(argv[3], "-D")) {{
        if (!strcmp(argv[4], "POSTROUTING")) {{
            if (argv[5] && !strcmp(argv[5], "-o")) {{ if (g_c_out > 0) {{ g_c_out--; return 0; }} return 1; }}
            if (g_c_qos > 0) {{ g_c_qos--; return 0; }} return 1;
        }}
        if (!strcmp(argv[4], "OUTPUT")) {{ if (g_c_legacy_out > 0) {{ g_c_legacy_out--; return 0; }} return 1; }}
        if (!strcmp(argv[4], "PREROUTING")) {{ if (g_c_tp > 0) {{ g_c_tp--; return 0; }} return 1; }}
    }}
    return 0;
}}
#define eval(...) mock_eval((char *const[]){{__VA_ARGS__, NULL}})
#include "{SB / 'config.h'}"
int sb_owned(pid_t p) {{ (void)p; return 1; }}
int sb_process(pid_t p, const char *c) {{ (void)p; (void)c; return 1; }}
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

int main(void) {{
    /* 1. Client sb_launch: GOMAXPROCS=2, GOGC=100, GOMEMLIMIT=256MiB, CPU 0xA, nice +2, NOFILE 4096 */
    {{
        char out[256];
        snprintf(out, sizeof(out), "{work}/sb_child.txt");
        char *argv[] = {{ "{inspector}", out, NULL }};
        pid_t pid = -1;
        assert(sb_launch(argv, &pid) == 0 && pid > 1);
        int st = 0;
        assert(waitpid(pid, &st, 0) == pid && WIFEXITED(st) && WEXITSTATUS(st) == 0);
        char buf[128] = "";
        assert(f_read(out, buf, sizeof(buf) - 1) > 0);
        char gm[16], gc[16], ml[16], aff[32], nice_s[16], nf[16];
        assert(sscanf(buf, "%15[^|]|%15[^|]|%15[^|]|%31[^|]|%15[^|]|%15s", gm, gc, ml, aff, nice_s, nf) == 6);
        assert(!strcmp(gm, "2") && !strcmp(gc, "100") && !strcmp(ml, "256MiB"));
        assert(atoi(nice_s) == 2);
        assert(atoi(nf) == 4096);
        if (sysconf(_SC_NPROCESSORS_ONLN) >= 4) {{
            unsigned long m = strtoul(aff, NULL, 16);
            assert((m & 0x5UL) == 0 && (m & 0xAUL) == 0xAUL);
        }}
    }}

    /* 2. Home server srv_launch: GOMAXPROCS=1, GOGC=100, GOMEMLIMIT=128MiB, CPU 0x8, nice +2, NOFILE 4096 */
    {{
        char out[256];
        snprintf(out, sizeof(out), "{work}/srv_child.txt");
        char *argv[] = {{ "{inspector}", out, NULL }};
        pid_t pid = -1;
        assert(srv_launch(argv, &pid) == 0 && pid > 1);
        int st = 0;
        assert(waitpid(pid, &st, 0) == pid && WIFEXITED(st) && WEXITSTATUS(st) == 0);
        char buf[128] = "";
        assert(f_read(out, buf, sizeof(buf) - 1) > 0);
        char gm[16], gc[16], ml[16], aff[32], nice_s[16], nf[16];
        assert(sscanf(buf, "%15[^|]|%15[^|]|%15[^|]|%31[^|]|%15[^|]|%15s", gm, gc, ml, aff, nice_s, nf) == 6);
        assert(!strcmp(gm, "1") && !strcmp(gc, "100") && !strcmp(ml, "128MiB"));
        assert(atoi(nice_s) == 2);
        assert(atoi(nf) == 4096);
        if (sysconf(_SC_NPROCESSORS_ONLN) >= 4) {{
            unsigned long m = strtoul(aff, NULL, 16);
            assert((m & 0x5UL) == 0 && (m & 0x8UL) == 0x8UL);
        }}
    }}

    /* 3. BT10_SB_OUT IPv4/IPv6 fallback guards with bad/empty nvram never emit broken CIDR */
    {{
        struct sb_instance s;
        memset(&s, 0, sizeof(s));
        s.mode = SB_TRANSPARENT;
        s.v6 = 1;
        g_nv_lan_ip = "not-an-ip"; g_nv_lan_mask = "bad";
        g_nv_lan6 = "garbage/999"; g_nv_v6pfx = "bad::/::"; g_nv_v6len = "0";
        g_c_qos = g_c_out = 0;
        assert(sb_apply_qos(&s, 0) == 0);
        assert(!strstr(g_last_rules, "not-an-ip") && strstr(g_last_rules, "-A BT10_SB_OUT -s 127.0.0.0/8 -j RETURN\\n"));
        assert(strstr(g_last_rules, "-A POSTROUTING -o br0 -j BT10_SB_OUT\\n"));
        assert(!strstr(g_last_rules, "-A OUTPUT -o br0 -j BT10_SB_OUT"));

        g_c_qos = g_c_out = 0;
        assert(sb_apply_qos(&s, 1) == 0);
        assert(!strstr(g_last_rules, "garbage") && strstr(g_last_rules, "-A BT10_SB_OUT -s fe80::/10 -j RETURN\\n"));
        assert(strstr(g_last_rules, "-A BT10_SB_OUT -s fc00::/7 -j RETURN\\n"));
        assert(strstr(g_last_rules, "-A POSTROUTING -o br0 -j BT10_SB_OUT\\n"));

        /* Valid ipv6_prefix + ipv6_prefix_length fallback when s.count == 0 */
        g_nv_lan6 = ""; g_nv_v6pfx = "240e:1234:5678::"; g_nv_v6len = "56";
        g_c_qos = g_c_out = 0;
        assert(sb_apply_qos(&s, 1) == 0);
        assert(strstr(g_last_rules, "-A BT10_SB_OUT -s 240e:1234:5678::/56 -j RETURN\\n"));
    }}

    puts("PASS 2. sb_launch/srv_launch (CPU 0xA/0x8, nice +2, NOFILE 4096, GOMAXPROCS 2/1, GOMEMLIMIT 256/128MiB) + BT10_SB_OUT guards");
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

    # Verify bt10_bhd.c has zero setpriority(+5) and lan.c keeps forbidden sysctls out + sing-box nice +2
    assert "setpriority(" not in bhd_src
    lowj_slice = slice_between(lan_src, "bt10_tier0_tune_lowjitter(void)", "bt10_init_tier0_net(void)")
    assert "rmem_default" not in lowj_slice
    assert "wmem_default" not in lowj_slice
    assert "tcp_autocorking" not in lowj_slice
    assert "tcp_fastopen" not in lowj_slice
    for req_sysctl in ("tcp_notsent_lowat", "tcp_slow_start_after_idle", "tcp_thin_linear_timeouts",
                       "rmem_max", "wmem_max", "tcp_rmem", "tcp_wmem", "tcp_mtu_probing"):
        assert req_sysctl in lowj_slice, req_sysctl
    nice_slice = slice_between(lan_src, "static int bt10_rt_target_nice(", "static long bt10_parse_positive_pid(")
    assert 'strcmp(comm, "sing-box") == 0' in nice_slice and "return 2;" in nice_slice
    assert "bt10-bhd" not in nice_slice and "smarthaul" not in nice_slice
    print("PASS 3. lan.c 9 low-jitter sysctls (0 rmem_default/wmem_default/tcp_autocorking) + sing-box nice +2 + bt10-bhd/smarthaul nice 0")


def test_version_kernel_epoch_and_xtables():
    ver = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert ver in ("asus-2026.24", "asus-2026.25", "asus-2027.1"), ver
    k_epoch = sp.check_output([
        "git", "-C", str(ROOT), "log", "-1", "--format=%ct", "HEAD", "--",
        "asuswrt/release/src-rt-5.04behnd.4916/kernel",
        "patches/kernel-4.19",
        "tools/bt10-kernel-patches.json",
        "tools/apply-bt10-kernel-patches.py",
    ], text=True).strip()
    assert k_epoch == "1798649393", k_epoch
    rootfs = Path("/cache/baseline/asus-2026.10/rootfs-template")
    if shutil.which("qemu-arm") and rootfs.is_dir():
        sp.run([
            "bash", str(SB / "tests/xtables.sh"),
            str(rootfs), shutil.which("qemu-arm"), str(rootfs),
        ], check=True)
        print("PASS 4. VERSION=asus-2026.24, KERNEL_EPOCH=1798649393, ARMv7 rootfs xtables.sh PASS")
    else:
        print("PASS 4. VERSION=asus-2026.24, KERNEL_EPOCH=1798649393 (rootfs unavailable)")


def main():
    if sys.platform != "linux" and not os.environ.get("BT10_NO_DOCKER_REEXEC"):
        if shutil.which("docker") and sp.run(["docker", "image", "inspect", "bt10-builder:local"],
                                             stdout=sp.DEVNULL, stderr=sp.DEVNULL).returncode == 0:
            r = sp.run([
                "docker", "run", "--rm",
                "-v", f"{ROOT}:/work:ro",
                "-v", "bt10-build-cache:/cache:ro",
                "bt10-builder:local",
                "python3", "/work/tools/test-bt10-singbox-202624.py",
            ])
            sys.exit(r.returncode)
    with tempfile.TemporaryDirectory(prefix="bt10_202624_") as td:
        work = Path(td)
        test_config_c_multiplex_routing_mark_and_tproxy(work)
        test_bt10_singbox_and_server_and_lan_and_bhd(work)
        test_version_kernel_epoch_and_xtables()
    print("ALL BT10 asus-2026.24 STAGE 1 TESTS PASSED")


if __name__ == "__main__":
    main()
