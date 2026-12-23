#!/usr/bin/env python3
"""Real BT10 node editor, CGI, sing-box check, QR and JFFS round trips.

Run python3 outbound_ui.py /path/to/sing-box [staged-www]. Uses ui.py's
local-only browser fixture and the same SDK json-c build as the firmware.
"""
import base64
import json
from urllib.parse import parse_qs, unquote, urlsplit

from playwright.sync_api import expect

from ui import MASK, UUID, run

PROTOCOLS = ["vless", "hysteria2"]
TRANSPORTS = {"tcp", "ws", "http", "grpc", "httpupgrade", "quic"}
PRESETS = {"", "h2", "http/1.1", "h3", "h2,http/1.1", "http/1.1,h2", "h3,h2", "h3,h2,http/1.1", "custom"}


def outbound_editor(page, profile, post, load, share, edit, calls):
    def field(name):
        return page.locator("#sb-" + name)

    def options(name):
        return field(name).locator("option").evaluate_all("items => items.map(i => i.value)")

    def populate(**values):
        for name, value in values.items():
            item = field(name.replace("_", "-"))
            # Expand the appropriate optional section via its actual toggle.
            for summary in item.locator("xpath=ancestor::details[not(@open)]/summary").all():
                summary.click()
            expect(item).to_be_visible()
            if isinstance(value, bool):
                item.set_checked(value)
            elif item.evaluate("el => el.tagName") == "SELECT":
                item.select_option(value)
            else:
                item.fill(str(value))

    def responsive():
        for width in (320, 390, 720, 1100):
            page.set_viewport_size({"width": width, "height": 680})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
            assert field("form").locator(".sb-check input:visible").evaluate_all("""items =>
                items.every(el => el.offsetWidth <= 24 && el.offsetHeight <= 24)""")
            clipped = field("form").evaluate("""form => [...form.querySelectorAll(
                'input:not([type=checkbox]), select, textarea, button')].filter(el => {
                const r = el.getBoundingClientRect();
                return r.width && (r.left < -1 || r.right > innerWidth + 1);
            }).map(el => el.id)""")
            assert not clipped, (width, clipped)

    def reimport():
        draft = post("check")
        link = share()  # also decodes the generated PNG in Chromium
        load(link)
        checked = post("check")
        assert checked == draft, (draft, checked)
        return draft, urlsplit(link)

    def persist(draft, url):
        assert draft["id"] == 0
        saved = post("save")
        assert saved == dict(draft, action="save")
        node = json.loads(profile.read_bytes())["nodes"][-1]
        assert node == {"id": node["id"], **{k: draft[k] for k in ("outbound", "relay") if k in draft}}
        page.reload()
        edit(node["id"])
        expect(field("secret")).to_have_value("")
        checked = post("check")
        assert checked["outbound"].get("uuid", checked["outbound"].get("password")) == MASK
        # Rebuild the original QR from a fresh masked GET, including HTTP
        # header arrays, the secondary obfuscation secret and both hops.
        assert share() == url.geturl()
        return node, checked

    def rename(node):
        populate(tag="重新编辑")
        post("save")
        node["outbound"]["tag"] = "重新编辑"
        assert json.loads(profile.read_bytes())["nodes"][-1] == node

    assert options("type") == PROTOCOLS
    expect(field("type")).to_have_value("vless")
    assert set(options("transport")) == TRANSPORTS
    field("add-relay").click()
    assert options("relay-type") == PROTOCOLS
    assert set(options("relay-transport")) == TRANSPORTS
    field("remove-relay").click()
    populate(server="exit.example.net", server_port=443, secret=UUID, tls="tls", sni="edge.example.net")
    populate(transport="grpc", service_name="test", max_version="1.2")
    field("tls-extra").locator("summary").click()
    populate(transport="quic")
    expect(field("max-version")).to_have_value("1.3")
    switched = post("check")["outbound"]
    assert switched["transport"] == {"type":"quic"} and switched["tls"]["max_version"] == "1.3"
    populate(transport="tcp", max_version="")
    print("PASS switching gRPC to QUIC clears stale transport fields and upgrades TLS 1.2")
    assert PRESETS <= set(options("alpn-preset"))
    for preset in sorted(PRESETS - {"custom"}):
        populate(alpn_preset=preset)
        expect(field("alpn")).to_be_hidden()
        tls = post("check")["outbound"]["tls"]
        assert tls.get("alpn", []) == (preset.split(",") if preset else [])
    before = len(calls)
    for params in ("type=quic&security=none", "security=tls&type=ws&flow=xtls-rprx-vision",
                   "security=tls&alpn=h2,h2", "type=grpc&security=tls&path=/bad",
                   "type=quic&security=tls&fp=chrome", "security=tls&type=httpupgrade&ed=2048"):
        load(f"vless://{UUID}@exit.example.net:443?" + params, valid=False)
    for params in ("mport=5000-5100,5050", "mport=800-900", "mport=9000-8500", "obfs=salamander",
                   "mport=3000-4000&hop-interval=100ms", "mport=17890-17900"):
        load("hy2://example@relay.example.net:443/?" + params, valid=False)
    assert len(calls) == before
    expect(field("secret")).to_have_value(UUID)
    populate(alpn_preset="custom")
    # A user-defined protocol identifier may be 255 octets, longer than
    # the old 64-character limit. Invalid input must never be dropped.
    for invalid in ("h2,h2", "h2,,h3", "h2,with space", "x" * 256, ",".join(f"p{i}" for i in range(33))):
        populate(alpn=invalid)
        before = len(calls)
        field("check").click()
        assert len(calls) == before and not profile.exists(), invalid
    protocols = ["h3-29", "h2", "http/1.1", *[f"test/{i}" for i in range(7)], "x" * 255]
    populate(alpn=", ".join(protocols), min_version="1.2", max_version="1.3", handshake_timeout="8s",
             cipher_suites="TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256", curve_preferences="X25519, P256",
             network="tcp", packet_encoding="xudp", mux="h2mux", max_connections=4, min_streams=2, padding=True)
    responsive()
    draft, url = reimport()
    out = draft["outbound"]
    assert not out.get("transport") and out["network"] == "tcp" and out["packet_encoding"] == "xudp"
    assert out["multiplex"] == dict(enabled=True, protocol="h2mux", max_connections=4, min_streams=2, padding=True)
    assert out["tls"] == dict(enabled=True, server_name="edge.example.net", alpn=protocols,
                              min_version="1.2", max_version="1.3", handshake_timeout="8s",
                              curve_preferences=["X25519", "P256"], cipher_suites=["TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256"])
    assert url.scheme == "vless" and url.username == UUID
    query = parse_qs(url.query)
    assert query["type"] == ["tcp"] and query["alpn"] == [",".join(protocols)]
    node, checked = persist(draft, url)
    expect(field("alpn-preset")).to_have_value("custom")
    assert [part.strip() for part in field("alpn").input_value().split(",")] == protocols
    assert checked["outbound"] == dict(out, uuid=MASK)
    rename(node)
    print("PASS two protocols, ordered preset/custom ALPN, TCP, TLS, multiplex, JFFS, credential reuse")

    field("new").click()
    packed = base64.urlsafe_b64encode(f":{UUID}@edge.example.net:443".encode()).decode().rstrip("=")
    link = (f"vless://{packed}?path=/http-upgrade&remarks=%E6%96%B0%E5%8A%A0%E5%9D%A1"
            "&obfs=httpupgrade&tls=1&tfo=1&h2=1&udp=1&mux=1&fingerprint=Chrome140")
    before = len(calls)
    load(link + "&tfo=0", valid=False)
    load(link)
    assert len(calls) == before
    expect(field("import-note")).to_be_visible()
    expect(field("import-note")).to_contain_text("Chrome140")
    expect(field("import-note")).to_contain_text("HTTP/1.1")
    expect(field("tag")).to_have_value("新加坡")
    expect(field("tcp-fast-open")).to_be_checked()
    expect(field("network")).to_have_value("")
    responsive()
    draft, url = reimport()
    expect(field("import-note")).to_be_hidden()
    assert draft["outbound"] == dict(type="vless", tag="新加坡", server="edge.example.net", server_port=443,
        uuid=UUID, transport=dict(type="httpupgrade", path="/http-upgrade"), tcp_fast_open=True,
        tls=dict(enabled=True, alpn=["http/1.1"], utls=dict(enabled=True, fingerprint="chrome")),
        multiplex=dict(enabled=True, protocol="h2mux"))
    assert parse_qs(url.query)["tfo"] == ["1"]
    node, checked = persist(draft, url)
    assert checked["outbound"] == dict(draft["outbound"], uuid=MASK)
    expect(field("tcp-fast-open")).to_be_checked()
    rename(node)
    print("PASS Shadowrocket Base64 VLESS, TLS, HTTPUpgrade, TFO, h2mux, QR and masked reload")

    for kind, alpn, attrs, expected, uri_fields in [
        ("ws", "http/1.1",
         dict(host="cdn.example.net", path="/ws?a=1&b=2", headers="X-Test: one\nX-Test: two",
              max_early_data=2048, early_data_header_name="Sec-WebSocket-Protocol"),
         dict(path="/ws?a=1&b=2", headers={"Host": "cdn.example.net", "X-Test": ["one", "two"]},
              max_early_data=2048, early_data_header_name="Sec-WebSocket-Protocol"),
         dict(host="cdn.example.net", path="/ws?a=1&b=2", ed="2048", eh="Sec-WebSocket-Protocol")),
        ("http", "h2", dict(host="one.example.net, two.example.net", http_method="POST",
                            path="/http", headers="X-Test: two", idle_timeout="30s", ping_timeout="10s"),
         dict(host=["one.example.net", "two.example.net"], method="POST", path="/http",
              headers={"X-Test": "two"}, idle_timeout="30s", ping_timeout="10s"),
         dict(host="one.example.net,two.example.net", method="POST", path="/http")),
        ("grpc", "h2", dict(service_name="bt10", idle_timeout="35s", ping_timeout="7s", permit_without_stream=True),
         dict(service_name="bt10", idle_timeout="35s", ping_timeout="7s", permit_without_stream=True),
         dict(serviceName="bt10")),
        ("httpupgrade", "http/1.1", dict(host="up.example.net", path="/up", headers="X-Test: three"),
         dict(host="up.example.net", path="/up", headers={"X-Test": "three"}),
         dict(host="up.example.net", path="/up")),
        ("quic", "h3", {}, {}, {}),
    ]:
        field("new").click()
        populate(server="exit.example.net", server_port=443, secret=UUID, tls="tls", transport=kind,
                 alpn_preset=alpn, **attrs)
        responsive()
        draft, url = reimport()
        out = draft["outbound"]
        assert out["transport"] == dict(type=kind, **expected), out
        assert out["tls"]["alpn"] == [alpn]
        query = parse_qs(url.query)
        for key, value in dict(type=kind, alpn=alpn, **uri_fields).items():
            assert query[key] == [value], (kind, key, query)
        node, checked = persist(draft, url)
        expect(field("transport")).to_have_value(kind)
        redacted = json.loads(json.dumps(out))
        if "headers" in redacted["transport"]:
            redacted["transport"]["headers"]["X-Test"] = MASK
        assert checked["outbound"] == dict(redacted, uuid=MASK)
        rename(node)
        print("PASS", kind, "typed fields, standard URI parameters, QR import, native check, save/reload/edit")

    for algorithm in ("salamander", "gecko"):
        field("new").click()
        populate(type="hysteria2", server="hy.example.net", server_port=443, secret="a+b@%测试",
                 alpn_preset="h3", server_ports="443, 8100-8110", hop_interval="30s", hop_interval_max="60s",
                 obfs=algorithm, obfs_password="s/@+&=", bbr_profile="conservative")
        if algorithm == "gecko":
            populate(server_port="")
            assert not field("server-port").evaluate("x => x.required")
        expect(field("transport")).to_be_hidden()
        expect(field("flow")).to_be_hidden()
        expected = dict(type=algorithm, password="s/@+&=")
        if algorithm == "gecko":
            populate(min_packet_size=256, max_packet_size=1000, initial_packet_size=1250,
                     max_concurrent_streams=128, quic_idle_timeout="30s", keep_alive_period="10s",
                     stream_receive_window="4 MB", connection_receive_window="8 MB",
                     disable_path_mtu_discovery=True, disable_chrome_parrot=True)
            expected.update(min_packet_size=256, max_packet_size=1000)
        else:
            populate(up_mbps=20, down_mbps=100, brutal_debug=True)
            expect(field("min-packet-size")).to_be_hidden()
        responsive()
        draft, url = reimport()
        out = draft["outbound"]
        assert out["server_port"] == 443 and out["server_ports"] == ["443:443", "8100:8110"]
        assert out["hop_interval"] == "30s" and out["hop_interval_max"] == "60s"
        assert out["tls"]["alpn"] == ["h3"] and out["obfs"] == expected
        assert out["bbr_profile"] == "conservative"
        assert url.scheme == "hysteria2" and unquote(url.username) == out["password"]
        query = parse_qs(url.query)
        assert query["obfs-password"] == [expected["password"]] and query["obfs"] == [algorithm]
        assert query["mport"] == ["443-443,8100-8110"]
        if algorithm == "salamander":
            assert (out["up_mbps"], out["down_mbps"], out["brutal_debug"]) == (20, 100, True)
        else:
            for name, value in dict(initial_packet_size=1250, max_concurrent_streams=128, idle_timeout="30s",
                                    keep_alive_period="10s", stream_receive_window="4 MB",
                                    connection_receive_window="8 MB", disable_path_mtu_discovery=True,
                                    disable_chrome_parrot=True).items():
                assert out[name] == value
        node, checked = persist(draft, url)
        expect(field("obfs-password")).to_have_value("")
        masked = dict(out, password=MASK, obfs=dict(expected, password=MASK))
        assert checked["outbound"] == masked
        rename(node)
        print("PASS Hysteria 2", algorithm, "port hopping, bandwidth, obfuscation, QR, masked edit")

    field("new").click()
    populate(type="vless", server="proxy.example.net", server_port=443, secret=UUID, tls="tls", transport="grpc",
             service_name="exit", alpn_preset="h2")
    field("add-relay").click()
    populate(relay_type="hysteria2", relay_server="relay.example.net", relay_server_port=8443,
             relay_secret="relay-pass", relay_alpn_preset="h3", relay_server_ports="8443-8449",
             relay_obfs="salamander", relay_obfs_password="obfs-pass", relay_hop_interval="8s")
    responsive()
    draft, url = reimport()
    assert url.scheme == "bt10" and url.hostname == "chain"
    pair = parse_qs(url.query)
    assert urlsplit(pair["outbound"][0]).scheme == "vless" and urlsplit(pair["relay"][0]).scheme == "hysteria2"
    assert draft["relay"]["server_ports"] == ["8443:8449"]
    assert draft["relay"]["obfs"] == dict(type="salamander", password="obfs-pass")
    node, checked = persist(draft, url)
    assert checked["relay"]["obfs"]["password"] == checked["relay"]["password"] == MASK
    expect(field("relay-obfs-password")).to_have_value("")
    expect(field("relay-obfs")).to_have_value("salamander")
    # A new destination cannot silently use any masked credentials.
    previous = profile.read_bytes()
    populate(relay_server_ports="9443-9449")
    before = len(calls)
    field("check").click()
    assert len(calls) == before and profile.read_bytes() == previous
    field("reset").click()
    rename(node)
    print("PASS independent relay controls, complete chain QR, masked credentials, rename and narrow layouts")

    # A relay selection is a revision-bound ID, never a client-side copy of
    # another node's secrets. The server turns it into a private two-hop pair.
    catalogue = json.loads(profile.read_bytes())["nodes"]
    second, source, pair = catalogue[1], catalogue[-2], catalogue[-1]
    source_id = source["id"]

    def choice(node):
        return field("relay-source").locator(f'option[value="{node["id"]}"]')

    edit(second["id"])
    field("add-relay").click()
    expect(choice(second)).to_have_js_property("disabled", True)
    expect(choice(pair)).to_have_js_property("disabled", True)
    before = len(calls)
    populate(relay_source=str(source_id))
    expect(field("relay-fields")).to_be_hidden()
    expect(field("reenter")).to_be_visible()
    field("check").click()
    assert len(calls) == before
    field("reset").click()
    expect(field("relay-picker")).to_be_hidden()
    field("back").click()

    field("new").click()
    populate(server="another.example.net", server_port=8103, secret=UUID, tls="tls")
    field("add-relay").click()
    populate(relay_source=str(source_id))
    expect(field("via")).to_have_text(source["outbound"]["tag"])
    expect(field("relay-note")).to_contain_text("复制")
    responsive()
    populate(server="HY.example.net.")
    expect(choice(source)).to_have_js_property("disabled", True)
    expect(field("relay-note")).to_contain_text("重叠")
    field("save").click()
    assert len(calls) == before
    populate(server="another.example.net")
    expect(choice(source)).to_have_js_property("disabled", False)
    expect(field("relay-source")).to_have_value(str(source_id))
    checked = post("check")
    assert checked["relay_id"] == source_id and "relay" not in checked
    assert source["outbound"]["password"] not in json.dumps(checked, ensure_ascii=False)
    # Intercept the test action to verify its payload without connecting to a peer.
    def probe(route):
        if route.request.method == "POST" and route.request.post_data_json["action"] == "test":
            route.fulfill(json=dict(ok=True, latency_ms=9))
        else:
            route.fallback()

    page.route("**/singbox.cgi", probe)
    with page.expect_request(lambda r: r.method == "POST") as request:
        field("test").click()
    assert request.value.post_data_json == dict(checked, action="test")
    expect(field("test-result")).to_contain_text("9 ms")
    page.unroute("**/singbox.cgi", probe)
    relay_uri = share(relay=True)
    assert calls[-1] == dict(action="share", target="outbound", id=source_id, revision=checked["revision"])
    chain_uri = share()
    assert parse_qs(urlsplit(chain_uri).query)["relay"] == [relay_uri]
    load(chain_uri)
    expect(field("relay-source")).to_have_value("")
    assert "relay" in post("check")
    populate(relay_source=str(source_id))
    load(relay_uri, relay=True)
    expect(field("relay-source")).to_have_value("")
    expect(field("relay-fields")).to_be_visible()
    populate(relay_source=str(source_id))
    assert post("save") == dict(checked, action="save")
    snapshot = json.loads(profile.read_bytes())["nodes"][-1]
    assert snapshot["relay"] == source["outbound"] and "relay_id" not in snapshot
    page.reload()
    edit(source_id)
    field("add-relay").click()
    expect(choice(snapshot)).to_have_js_property("disabled", True)
    field("remove-relay").click()
    populate(tag="新名字")
    post("save")
    edit(snapshot["id"])
    expect(field("relay-source")).to_have_value("")
    expect(field("relay-secret")).to_have_value("")
    assert share() == chain_uri
    assert json.loads(profile.read_bytes())["nodes"][-1] == snapshot
    print("PASS existing relay, secret isolation, cycle guards, test/save, QR, import/reset and independent snapshot")


if __name__ == "__main__":
    run(outbound_editor)
