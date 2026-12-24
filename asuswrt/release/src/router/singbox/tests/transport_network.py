#!/usr/bin/env python3
"""Round-trip HTTP over native VLESS and Hysteria 2 peers in private namespaces.

Run python3 -B transport_network.py /path/to/native/sing-box [/path/to/armv7/sing-box].
An optional ARM binary runs the router side via qemu-arm. Requires the same
Linux tools as server_network.py. Neither namespace has an Internet route.
"""
from base64 import b64encode
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

from proxy import LAN, PORT, PUBLIC, SOURCE, network
from regions_network import build, request
from server_network import start

PEER = "192.168.50.2"
HOST = "peer.example.net"
UUID = "e90dfacb-84ff-4369-8c96-a22cb4bda7ed"


def peers(root):
    cert, key = root / "certificate.pem", root / "key.pem"
    sp.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
            "-subj", f"/CN={HOST}", "-addext", f"subjectAltName=DNS:{HOST}", "-keyout", key,
            "-out", cert, "-days", "1"], check=True, stderr=sp.PIPE)
    public = sp.check_output(["openssl", "x509", "-in", cert, "-noout", "-pubkey"])
    spki = sp.check_output(["openssl", "pkey", "-pubin", "-outform", "DER"], input=public)
    pin = b64encode(hashlib.sha256(spki).digest()).decode("ascii")
    nodes, inbounds = {}, []
    for port, (kind, alpn, extra) in enumerate([
        ("tcp", "h2", {}),
        ("ws", "http/1.1", dict(path="/ws", headers={"Host": HOST, "X-Tag": "test"},
                                max_early_data=2048, early_data_header_name="Sec-WebSocket-Protocol")),
        ("http", "h2", dict(host=[HOST], path="/http", method="POST", idle_timeout="30s", ping_timeout="8s")),
        ("grpc", "h2", dict(service_name="proxy", idle_timeout="30s", ping_timeout="8s")),
        ("httpupgrade", "http/1.1", dict(host=HOST, path="/upgrade")),
        ("quic", "h3", {}),
        ("salamander", "h3", {}),
        ("gecko", "h3", dict(min_packet_size=256, max_packet_size=1000)),
    ], 41000):
        hy = kind in ("salamander", "gecko")
        auth = dict(password="example@123") if hy else dict(uuid=UUID)
        common = dict(type="hysteria2" if hy else "vless")
        if hy:
            common["obfs"] = dict(type=kind, password="p/a:ss+?", **extra)
        elif kind != "tcp":
            common["transport"] = dict(type=kind, **extra)
        server_tls = dict(enabled=True, certificate_path=str(cert), key_path=str(key), alpn=[alpn])
        client_tls = dict(enabled=True, certificate_public_key_sha256=[pin], server_name=HOST, alpn=[alpn])
        inbounds.append(dict(tag=kind, listen=PEER, listen_port=port, users=[auth], tls=server_tls, **common))
        if kind == "httpupgrade":
            inbounds[-1]["multiplex"] = dict(enabled=True)
        node = nodes[kind] = dict(server=PEER, server_port=port, tls=client_tls, **auth, **common)
        if hy:
            # Only server_ports leads to the peer. A dropped range must fail.
            node.update(server_port=port + 100, server_ports=[f"{port}:{port}"], hop_interval="10s",
                        hop_interval_max="30s", bbr_profile="conservative")
    config = root / "server.json"
    config.write_text(json.dumps(dict(inbounds=inbounds, outbounds=[dict(type="direct")])))
    return config, nodes


def test(original, native, arm=None):
    with ExitStack() as stack:
        ns = network(stack, original)
        sp.run([*ns, "ip", "link", "set", "lo", "up"], check=True)
        sp.run([*ns, "ip", "addr", "add", PUBLIC + "/32", "dev", "lo"], check=True)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        cli = build(root, native, SOURCE / "geo/rules", SOURCE / "feeds")
        (root / "site").mkdir()
        (root / "site/ok").write_text("BT10-proxy-test")
        web = stack.enter_context(sp.Popen([*ns, sys.executable, "-B", "-m", "http.server", "8181", "--bind", PUBLIC],
                                           cwd=root / "site", stderr=sp.DEVNULL))
        stack.callback(web.terminate)
        config, nodes = peers(root)
        server = start(stack, native, config, 41000, ns)
        client_config = root / "var/run/bt10-singbox/config.json"

        def visit(kind, outbound, relay=None, success=True):
            options = dict(id=0, enabled=True, mode="mixed", port=PORT, outbound=outbound)
            if relay:
                options["relay_id" if isinstance(relay, int) else "relay"] = relay
            reply = request(cli, "save", **options)
            if request(cli)["active"] != reply["id"]:
                request(cli, "select", id=reply["id"])
            sp.run([cli, "render"], check=True)
            with ExitStack() as client:
                router = start(client, arm or native, client_config, PORT, ["qemu-arm"] if arm else [])
                result = sp.run([*ns, "curl", "-q", "-fsS", "--max-time", "6", "--noproxy", "",
                                 "--proxy", f"socks5h://{LAN}:{PORT}", f"http://{PUBLIC}:8181/ok"],
                                capture_output=True, timeout=9)
                assert server.poll() is None and router.poll() is None and web.poll() is None
                if success:
                    assert result.returncode == 0 and result.stdout == b"BT10-proxy-test", (kind, result.stderr)
                else:
                    assert result.returncode not in (0, 28) and not result.stdout, (kind, result.stderr)
                print("PASS", kind, "through ARMv7" if arm else "through native sing-box")

            return reply["id"]

        ids = {name:visit(name, node) for name,node in nodes.items()}
        upgrade = nodes["httpupgrade"]
        visit("HTTPUpgrade with Chrome, TFO and h2mux", dict(upgrade, tcp_fast_open=True,
              tls=dict(upgrade["tls"], utls=dict(enabled=True, fingerprint="chrome")),
              multiplex=dict(enabled=True, protocol="h2mux")))
        visit("gRPC via Hysteria 2", nodes["grpc"], nodes["salamander"])
        visit("gRPC via saved Hysteria 2", nodes["grpc"], ids["salamander"])
        # A wrong password on just the intermediate hop must break the same request.
        visit("rejected invalid relay credentials", nodes["grpc"],
              dict(nodes["salamander"], password="wrong"), success=False)


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        sys.exit("Usage: python3 transport_network.py /path/to/native/sing-box [/path/to/armv7/sing-box]")
    sp.run(["unshare", "-Urn", sys.executable, "-B", "-c",
            "from transport_network import test; import sys; test(*sys.argv[1:])",
            str(os.stat("/proc/self/ns/net").st_ino), *(Path(x).resolve(strict=True) for x in sys.argv[1:])],
           check=True, cwd=Path(__file__).resolve().parent)
