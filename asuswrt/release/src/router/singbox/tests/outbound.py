#!/usr/bin/env python3
"""Exercise R21 drafts against the compiled CGI and pinned native sing-box.
Usage: python3 -B tests/outbound.py /path/to/sing-box. No external servers."""
from pathlib import Path
import fcntl
import json
import subprocess as sp
import sys
import tempfile

from regions_network import SOURCE, build


def test(root, binary):
    cli = build(root, binary, SOURCE/'geo/rules', SOURCE/'feeds')
    profile = root/'jffs/bt10-singbox/profile.json'
    runtime = root/'var/run/bt10-singbox/config.json'
    service = dict(enabled=True, port=7890, mode="both")
    mask = "********"

    def request(action=None, ok=True, event=0, **args):
        body = json.dumps(dict(action=action, **args)) if action else "get"
        notify, raw = sp.check_output([cli, body], text=True).split("\n", 1)
        result = json.loads(raw)
        assert result["ok"] == ok and int(notify) == event, (body, notify, raw)
        return result

    def check(out, ok=True, **extra):
        return request("check", ok, outbound=out, **extra, **service)

    def harden_mux(node):
        copy = json.loads(json.dumps(node))
        mux = copy.get("multiplex")
        if isinstance(mux, dict) and mux.get("enabled") is True:
            mc = mux.get("max_connections")
            ms = mux.get("max_streams")
            if not (isinstance(mc, int) and not isinstance(mc, bool) and mc > 0) and not (
                isinstance(ms, int) and not isinstance(ms, bool) and ms > 0
            ):
                mux.pop("max_streams", None)
                mux["max_connections"] = 4
                mins = mux.get("min_streams")
                if not (isinstance(mins, int) and not isinstance(mins, bool) and mins > 0):
                    mux["min_streams"] = 4
        return copy

    def is_native_udp_hop(node):
        typ = node.get("type")
        if typ in ("hysteria2", "hysteria", "tuic", "wireguard"):
            return True
        if typ == "shadowsocks":
            mux = node.get("multiplex")
            if isinstance(mux, dict) and mux.get("enabled") is True:
                return False
            if node.get("plugin") or node.get("transport"):
                return False
            net = node.get("network")
            return net is None or net == "udp" or (isinstance(net, list) and "udp" in net)
        if typ in ("vless", "vmess", "trojan"):
            tr = node.get("transport")
            return isinstance(tr, dict) and tr.get("type") == "quic"
        return False

    def render(out, via=None):
        pair = dict(outbound=out)
        if via:
            pair["relay"] = via
        request("save", event=1, **service, **pair)
        assert json.loads(profile.read_bytes())["nodes"] == [dict(id=1, **pair)]
        sp.run([cli, "render"], check=True)
        sp.run([binary, "check", "-c", runtime], check=True)
        config = json.loads(runtime.read_bytes())
        expected = [dict(harden_mux(out), tag="proxy", domain_resolver="entry")]
        if via:
            expected[0]["detour"] = "relay"
            expected.append(dict(harden_mux(via), tag="relay", domain_resolver="entry"))
        net = out.get("network")
        supports_udp = out.get("type") != "http" and (
            net is None or net == "udp" or (isinstance(net, list) and "udp" in net)
        )
        if supports_udp:
            udp_out = {k: v for k, v in json.loads(json.dumps(out)).items() if k != "multiplex"}
            src_mux = out.get("multiplex")
            if isinstance(src_mux, dict) and src_mux.get("enabled") is True:
                udp_out["multiplex"] = {
                    "enabled": True,
                    "protocol": src_mux.get("protocol") or "h2mux",
                    "max_connections": 4,
                    "min_streams": 1,
                    "padding": bool(src_mux.get("padding")) if isinstance(src_mux.get("padding"), bool) else False,
                }
            udp_out["tag"] = "proxy-udp"
            udp_out["domain_resolver"] = "entry"
            if via:
                udp_out["detour"] = "relay-udp"
                udp_via = {k: v for k, v in json.loads(json.dumps(via)).items() if k != "multiplex"}
                udp_via["tag"] = "relay-udp"
                udp_via["domain_resolver"] = "entry"
                if is_native_udp_hop(udp_via):
                    udp_via["routing_mark"] = 65536
                expected.extend([udp_out, udp_via])
            else:
                if is_native_udp_hop(udp_out):
                    udp_out["routing_mark"] = 65536
                expected.append(udp_out)
        out_mux = isinstance(out.get("multiplex"), dict) and out["multiplex"].get("enabled") is True
        via_mux = bool(via and isinstance(via.get("multiplex"), dict) and via["multiplex"].get("enabled") is True)
        if out_mux or via_mux:
            dns_out = {k: v for k, v in json.loads(json.dumps(out)).items() if k != "multiplex"}
            dns_out["tag"] = "proxy-dns"
            dns_out["domain_resolver"] = "entry"
            if via:
                if via_mux:
                    dns_out["detour"] = "relay-dns"
                    dns_via = {k: v for k, v in json.loads(json.dumps(via)).items() if k not in ("multiplex", "routing_mark")}
                    dns_via["tag"] = "relay-dns"
                    dns_via["domain_resolver"] = "entry"
                    expected.extend([dns_out, dns_via])
                else:
                    dns_out["detour"] = "relay"
                    expected.append(dns_out)
            else:
                expected.append(dns_out)
        assert config["outbounds"] == expected, (config["outbounds"], expected)
        assert config["dns"]["final"] == "adguard" and len(config["dns"]["servers"]) == 2
        assert request("share", target="outbound")["node"] == out
        if via:
            assert request("share", target="relay")["node"] == via
        return request()

    tls = dict(enabled=True, server_name="edge.example.net")
    v = dict(type="vless", server="exit.example.org", server_port=443,
             uuid="932423bc-7e97-4803-95b4-17ef4629695b")
    hy = dict(type="hysteria2", server="relay.example.org", server_port=443,
              password="secret-main", tls=dict(tls, alpn=["h3"]))
    headers = {"Authorization": "Bearer secret-header", "X-Token": ["secret-1", "secret-2"]}
    ws = dict(type="ws", path="/ws?q=1", max_early_data=4096, early_data_header_name="Sec-WebSocket-Protocol",
              headers=dict(headers, Host="cdn.example.org"))
    http = dict(type="http", host=["foo.example.org", "bar.example.org"], path="/h2", method="POST",
                headers=headers, idle_timeout="25s", ping_timeout="5s")
    grpc = dict(type="grpc", service_name="bt10", permit_without_stream=True, idle_timeout="1m", ping_timeout="8s")
    upgrade = dict(type="httpupgrade", host="edge.example.org", path="/upgrade", headers=headers)
    quic = dict(type="quic")
    fast = dict(v, tcp_fast_open=True, transport=dict(type="httpupgrade", path="/http-upgrade"),
                tls=dict(enabled=True, alpn=["http/1.1"], utls=dict(enabled=True, fingerprint="chrome")),
                multiplex=dict(enabled=True, protocol="h2mux"))
    render(fast)
    render(dict(v, tcp_fast_open=False), dict(fast, server="relay.example.net"))
    hops = dict(hy, server_ports=["443:443", "9980:9999"], hop_interval="15s", hop_interval_max="1m",
                up_mbps=20, down_mbps=100, network="tcp", bbr_profile="aggressive", brutal_debug=False,
                disable_chrome_parrot=True, initial_packet_size=1250, disable_path_mtu_discovery=True,
                idle_timeout="1m", keep_alive_period="5s", stream_receive_window="4 MB",
                connection_receive_window=16777216, max_concurrent_streams=128,
                obfs=dict(type="gecko", password="secret-obfs", min_packet_size=512, max_packet_size=1200))
    for t in [ws, http, grpc, upgrade, quic]:
        peer = dict(v, tls=tls, transport=t, packet_encoding="xudp", network=["tcp", "udp"])
        status = render(peer)
        assert not any(s in json.dumps(status) for s in [v["uuid"], "secret-"])
        check(status["outbound"])
        check(hy, relay=peer)
    render(hops)
    render(dict(hops, obfs=dict(type="salamander", password="secret-salamander")))
    check(dict(v, packet_encoding=""))
    check(dict(v, packet_encoding="packetaddr"))
    for protocol in ["h2mux", "yamux", "smux"]:
        check(dict(v, multiplex=dict(enabled=True, protocol=protocol, max_streams=128, padding=True)))
    print("PASS six VLESS transports, packet encodings, mux types, QUIC, hopping, bandwidth, Salamander and Gecko")

    identity = dict(tls, server_name="edge.example.net", min_version="1.2", max_version="1.3",
                    disable_sni=True, handshake_timeout="2500ms", curve_preferences=["X25519", "P256"],
                    cipher_suites=["TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256"],
                    alpn=["h3", "h2", "http/1.1", "custom/1", *[str(i) + "X"*253 for i in range(28)]])
    render(dict(v, tls=identity), dict(hy, tls=identity))
    reality = dict(tls, utls=dict(enabled=True, fingerprint="chrome"),
                   reality=dict(enabled=True, public_key="A"*43, short_id="abcdef"))
    check(dict(v, tls=reality, flow="xtls-rprx-vision"))
    check(dict(hy, tls=dict(tls, certificate_public_key_sha256=["A"*43+"="])))
    print("PASS ordered maximum-length ALPN on both hops, TLS bounds, curves, suites, SNI, uTLS, REALITY, Vision and SPKI")

    pair = dict(v, tls=tls, transport=ws)
    state = render(pair, hops)
    masked = state["outbound"]
    via = state["relay"]
    assert masked["uuid"] == via["password"] == via["obfs"]["password"] == mask
    assert masked["transport"]["headers"] == {"Host": "cdn.example.org", "Authorization": mask, "X-Token": mask}
    assert "secret-" not in json.dumps(state) and v["uuid"] not in json.dumps(state)
    request("save", event=1, outbound=dict(masked, tag="renamed"), relay=via, **service)
    assert request("share", target="outbound")["node"] == dict(pair, tag="renamed")
    assert request("share", target="relay")["node"] == hops
    before = profile.read_bytes()
    check(dict(masked, uuid=v["uuid"], server="other.example.net"), False, relay=via)
    check(dict(masked, transport=dict(ws, path="/other")), False, relay=via)
    check(pair, False, relay=dict(via, password="different", server_port=8443))
    check(pair, False, relay=dict(via, server_ports=["8443:8449"]))
    check(pair, False, relay=dict(via, obfs=dict(type="salamander", password=mask)))
    check(masked, False, relay=dict(hops, server="changed.example.net"))
    check(masked, False, id=0)
    print("PASS credential redaction and reuse only on the original node, relay, TLS, headers and port set")

    invalid = [dict(v, tls=dict(tls, alpn=a)) for a in [
        [], [""], ["h2", "h2"], ["x"*256], [str(i) for i in range(33)], ["h 2"],
        ["\x00h2"], ["h2,h3"], ["á"], [False], "h2"]]
    invalid += [dict(v, tls=dict(tls, **bad)) for bad in [
        dict(insecure=True), dict(certificate_path="/tmp/cert"), dict(handshake_timeout="0s"),
        dict(max_version="1.1", min_version="1.2"), dict(utls=dict(enabled=True, fingerprint="unknown"))]]
    invalid += [dict(v, transport=t) for t in [
        quic, dict(type="tcp"), dict(type="xhttp"), dict(ws, early_data_header_name="Bad name"),
        dict(grpc, path="/not-grpc"), dict(http, host=[False]), dict(http, method="POST\r\n"),
        dict(ws, headers={"Bad\n": "x"}), dict(http, headers={"key": [False]}),
        dict(upgrade, headers={"Foo": "one", "foo": "two"}), dict(ws, headers={"A":"foo\nbar"}),
        dict(http, headers={"Host":"x"}), dict(upgrade, headers={"hOSt":"x"}),
        dict(type="http", headers={"Host":"x"}), dict(type="httpupgrade", headers={"host":"x"}),
        dict(ws, headers={"__proto__":"key"}), dict(ws, max_early_data=-1)]]
    invalid += [dict(v, **bad) for bad in [
        dict(network=["tcp","tcp"]), dict(network="ip"), dict(packet_encoding="bad"),
        dict(tcp_fast_open="1"), dict(tcp_fast_open=1), dict(tcp_fast_open=True, transport=quic, tls=tls),
        dict(flow="xtls-rprx-vision"), dict(transport=quic, tls=reality),
        dict(flow="xtls-rprx-vision", tls=tls, transport=ws),
        dict(multiplex=dict(enabled=True, protocol="smux", min_streams=2, max_streams=3)),
        dict(domain_resolver="other"), dict(detour="direct"), dict(password="foo")]]
    invalid += [dict(hops, server_ports=a) for a in [
        ["52:53"], ["852:860"], ["17890:17900"], ["65536:65536"], ["0:1"], ["10:1"], ["443"],
        ["+1:2"], ["1:2", "2:3"], ["443:443\x00"], ["1:2:3"], [], [443], [None]]]
    invalid += [dict(hops, **bad) for bad in [
        dict(hop_interval="999ms"), dict(hop_interval_max="5s"), dict(up_mbps=-1),
        dict(up_mbps=20000), dict(down_mbps=10001),
        dict(bbr_profile="bad"), dict(initial_packet_size=1199), dict(idle_timeout="1000000000m"),
        dict(transport=ws), dict(tls=reality), dict(tls=dict(tls,max_version="1.2")),
        dict(obfs=dict(type="gecko",password="secret",min_packet_size=1500)),
        dict(obfs=dict(type="salamander",password="secret",min_packet_size=500)),
        dict(keep_alive_period=False), dict(stream_receive_window="-1MB"), dict(realm={})]]
    for bad in invalid:
        request("save", False, outbound=bad, **service)
        check(v, False, relay=bad)
    check(dict(hy,server_ports=["8044:8050"]),False,relay=dict(hy,server_port=444,server_ports=["8050:8051"]))
    check(dict(hy,server_ports=["8044:8050"]),relay=dict(hy,server_ports=["8077:8080"]))
    check(dict(hy,server_ports=["8044:8050"]),False,relay=dict(hy,server_port=8046))
    check(hy, False, relay=dict(v, network="tcp"))
    check(v, False, relay=dict(hy, network="udp"))
    assert profile.read_bytes() == before
    print("PASS", len(invalid), "invalid settings on both hops, unchanged profile and incompatible relay rejection")

    # Use the stable ID, not the display position. A draft may copy the
    # locked source once and may never borrow its identity for the exit.
    source = dict(hops, server="via.example.org")
    saved = request("save", id=0, outbound=source, **service)
    sid, rev = saved["id"], saved["revision"]
    draft = dict(id=1, relay_id=sid, revision=rev, outbound=pair, **service)
    before = profile.read_bytes()
    bad = [dict(draft, relay_id=key) for key in [None, False, -1, 0, 1, 99999, str(sid), float(sid)]]
    bad += [dict(draft, relay=value) for value in [None, {}, hops]]
    bad += [dict(draft, revision=rev-1), dict(draft, outbound=masked),
            dict(draft, id=sid, relay_id=1),  # #1 already has a relay
            dict(draft, outbound=dict(v, server="VIA.EXAMPLE.ORG.", server_port=9999)),
            dict(draft, outbound=dict(source, server_ports=["9999:10000"]))]
    bad += [{k:v for k,v in draft.items() if k!=field} for field in ["revision", "id"]]
    for action in ["test", "check", "save"]:
        for invalid in bad:
            error = request(action, False, **invalid)
            assert "secret-" not in json.dumps(error)
    for first, second in [("2001:db8::1", "2001:0db8:0:0:0::1"), ("192.0.2.1", "::ffff:c000:201")]:
        check(dict(v, server=first), False, relay=dict(v, server=second))
    check(dict(v, server=source["server"], server_port=10000), id=0, revision=rev, relay_id=sid)
    request("check", **draft)
    # Reach the probe dispatcher without letting a test job leave the host.
    with (runtime.parent / "test.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert request("test", False, **draft)["error"] == "Test already running"
    assert profile.read_bytes() == before
    rev = request("save", event=1, **draft)["revision"]
    assert "relay_id" not in profile.read_text()
    assert "secret-" not in json.dumps(request())
    assert request("save", False, **dict(draft, id=sid, relay_id=1, revision=rev,
                   outbound=source))["error"] == "Invalid relay selection"
    assert request("save", False, **dict(draft, revision=rev, outbound=request()["outbound"]))[
        "error"] == "Re-enter outbound credentials after changing the relay"
    rev = request("save", id=sid, outbound=dict(source, password="changed"), revision=rev, **service)["revision"]
    request("delete", id=sid, revision=rev)
    assert request("share", target="relay")["node"] == source
    sp.run([cli, "render"], check=True)
    sp.run([binary, "check", "-c", runtime], check=True)
    exit_node, via_node, exit_udp, via_udp = json.loads(runtime.read_bytes())["outbounds"]
    assert exit_node == dict(pair, tag="proxy", detour="relay", domain_resolver="entry")
    assert via_node == dict(source, tag="relay", domain_resolver="entry")
    assert exit_udp == dict(pair, tag="proxy-udp", detour="relay-udp", domain_resolver="entry")
    assert via_udp == dict(source, tag="relay-udp", domain_resolver="entry", routing_mark=65536)
    print("PASS saved relay snapshot, stale, self, nested, overlap and credential guards across check/test/save")

    udp = dict(v,network="udp")
    request("save", False, outbound=udp, **service)
    standby = request("save", outbound=udp, id=0, **service)
    request("select", False, id=standby["id"], revision=standby["revision"])
    assert request()["active"] == 1
    print("PASS UDP-only standby allowed, activation blocked to preserve AdGuard Home DoH")

    long_tls = dict(tls, alpn=[str(i).zfill(2) + "x"*253 for i in range(32)])
    full = dict(v, tls=long_tls)
    version = standby["revision"]
    for n in range(30):
        result = request("save", id=0, revision=version, outbound=full,
                         relay=dict(full, server="second.example.net"), **service)
        version = result["revision"]
    assert len(request()["nodes"]) == 32
    assert request("save", False, id=0, revision=version, outbound=full, **service)["error"] == "Node limit reached"
    print("PASS full 32-node catalog including 30 pairs with maximum-length ALPN")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        test(Path(temp), Path(sys.argv[1]).resolve(strict=True))
