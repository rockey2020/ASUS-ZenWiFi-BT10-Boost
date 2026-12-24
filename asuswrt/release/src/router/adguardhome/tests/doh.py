#!/usr/bin/env python3
"""Offline DoH and retention test for AGH v1.0.3. Requires Linux, iproute2 and OpenSSL."""
from base64 import urlsafe_b64decode
from contextlib import ExitStack
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import socketserver
import ssl
import struct
import subprocess as sp
import sys
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlsplit

sys.dont_write_bytecode = True
from smoke import ANSWER, LOCAL, PACKAGE, resolve, udp_ports

HOSTS = ["dns.cloudflare.com", "dns.google", "doh.opendns.com"]
BOOTSTRAPS = ["1.1.1.1", "2606:4700:4700::1111", "8.8.8.8", "2001:4860:4860::8888",
              "208.67.222.222", "2620:119:35::35"]
NAME = "allowed.doh.example.org"
DOH_IP = "127.0.0.2"


def decode(packet):
    # Single uncompressed DNS question, followed by an optional OPT record.
    offset, labels = 12, []
    while packet[offset]:
        length = packet[offset]
        offset += 1
        labels.append(packet[offset:offset+length].decode("ascii"))
        offset += length
    return ".".join(labels).lower(), offset + 5


def response(packet, end, address):
    is_a = packet[end-4:end-2] == b"\x00\x01"
    answer = b""
    if address and is_a:
        answer = struct.pack("!HHHIH", 0xc00c, 1, 1, 60, 4) + socket.inet_aton(address)
    header = packet[:2] + struct.pack("!5H", 0x8180, 1, bool(answer), 0, 0)
    return header + packet[12:end] + answer


class Bootstrap(socketserver.BaseRequestHandler):
    def handle(self):
        packet, sock = self.request
        name, end = decode(packet)
        self.server.queries.append((self.server.server_address[0], name))
        reply = response(packet, end, DOH_IP if name in HOSTS else None)
        sock.sendto(reply, self.client_address)


class UDP6(socketserver.UDPServer):
    address_family = socket.AF_INET6


class DoH(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        assert url.path == "/dns-query" and self.headers["Accept"] == "application/dns-message"
        host = self.headers["Host"].split(":")[0]
        assert host in HOSTS and self.connection.sni == host
        wire = urlsafe_b64decode(parse_qs(url.query)["dns"][0] + "===")
        name, end = decode(wire)
        opt = wire[end:]
        # OPT has a root owner name and type 41. Bit 15 of its flags is DO.
        dnssec = len(opt) >= 11 and opt[:3] == b"\x00\x00\x29" and bool(opt[7] & 0x80)
        self.server.queries.append((host, name, dnssec))
        # AGH's upstream health check expects an empty answer for test.
        reply = response(wire, end, ANSWER if name == NAME else None)
        self.send_response(200)
        self.send_header("Content-Type", "application/dns-message")
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)

    def log_message(self, *args):
        pass


def serve(stack, server, queries):
    stack.enter_context(server)
    server.queries = queries
    threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
    stack.callback(server.shutdown)


def control(path, data=None):
    conn = http.client.HTTPConnection(LOCAL, 17300, timeout=12)
    try:
        if data is None:
            conn.request("GET", "/control/" + path)
        else:
            conn.request("POST", "/control/" + path, json.dumps(data), {"Content-Type": "application/json"})
        result = conn.getresponse()
        body = result.read()
        assert result.status == 200, (path, result.status, body)
        return json.loads(body)
    finally:
        conn.close()


def exercise(proc, plain, encrypted):
    for _ in range(400):
        assert proc.poll() is None, "AdGuard Home exited"
        if 53 in set(udp_ports(proc.pid)):
            break
        time.sleep(0.1)
    else:
        raise RuntimeError("Timed out waiting for DNS")
    dns = control("dns_info")
    urls = [f"https://{host}/dns-query" for host in HOSTS]
    assert dns["upstream_dns"] == urls and dns["bootstrap_dns"] == BOOTSTRAPS, dns
    assert not dns["fallback_dns"] and not dns["upstream_dns_file"], dns
    assert dns["ratelimit"] == 0 and dns["dnssec_enabled"] is True, dns
    for path in ("stats/config", "querylog/config"):
        value = control(path)
        assert value["enabled"] is True and value["interval"] == 7 * 86400 * 1000, value
    print("PASS runtime settings: unlimited DNS, DNSSEC on, 7-day query log and statistics")

    # Send a request without EDNS. AGH must set the DNSSEC OK bit on the DoH hop.
    answer = resolve(LOCAL, 53, False, NAME)
    assert answer == ANSWER, answer
    assert any(name == NAME and do for _, name, do in encrypted), encrypted
    assert plain and all(name in HOSTS for _, name in plain), plain
    records = control("querylog")["data"]
    stats = control("stats")
    assert any(row["question"]["name"] == NAME for row in records), records
    assert stats["num_dns_queries"] > 0, stats

    # Pin each configured bootstrap in turn, so a faster address cannot mask a failure.
    for addr in dns["bootstrap_dns"]:
        before, start = len(plain), len(encrypted)
        test = control("test_upstream_dns", {"upstream_dns": urls, "bootstrap_dns": [addr]})
        assert test == {f"https://{host}:443/dns-query": "OK" for host in HOSTS}, test
        assert {(addr, host) for host in HOSTS} <= set(plain[before:]), plain[before:]
        seen = {host for host, name, _ in encrypted[start:] if name == "test"}
        assert seen == set(HOSTS), seen
    assert all(name in HOSTS for _, name in plain), plain
    print("PASS all 6 bootstrap addresses and 3 TLS endpoints, DNSSEC OK bit, no plain client query")


def main(binary, original_netns):
    if not __debug__:
        raise RuntimeError("Run this test with Python assertions enabled")
    if (os.stat("/proc/self/ns/net").st_ino == int(original_netns)
            or socket.if_nameindex() != [(1, "lo")]):
        raise RuntimeError("Refusing to run outside a new private network namespace")
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        work = Path(tmp)
        plain, encrypted = [], []
        sp.run(["ip", "link", "set", "lo", "up"], check=True)
        for addr in BOOTSTRAPS:
            ipv6 = ":" in addr
            sp.run(["ip", "addr", "add", addr + ("/128" if ipv6 else "/32"), "dev", "lo"]
                   + (["nodad"] if ipv6 else []), check=True)
            serve(stack, (UDP6 if ipv6 else socketserver.UDPServer)((addr, 53), Bootstrap), plain)

        key, cert = work / "test.key", work / "test.pem"
        san = ",".join("DNS:" + host for host in HOSTS)
        sp.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                "-keyout", key, "-out", cert, "-subj", "/CN=BT10 offline test",
                "-addext", "subjectAltName=" + san], check=True, stderr=sp.DEVNULL)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(cert, key)
        tls.sni_callback = lambda sock, host, ctx: setattr(sock, "sni", host)
        server = ThreadingHTTPServer((DOH_IP, 443), DoH)
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        serve(stack, server, encrypted)

        # The test-only API is isolated. No password, filter downloads or global CA changes.
        template = (PACKAGE / "AdGuardHome.yaml").read_text()
        template = template.replace("0.0.0.0:17300", "127.0.0.1:17300")
        for section, following in [("users", "dns"), ("filters", "filtering")]:
            start = template.index("\n" + section + ":")
            end = template.index("\n" + following + ":", start)
            template = template[:start] + f"\n{section}: []" + template[end:]
        config = work / "AdGuardHome.yaml"
        config.write_text(template.replace("filters_update_interval: 24", "filters_update_interval: 0"))
        cmd = [binary, "-w", work, "-c", config, "--no-check-update"]
        env = dict(os.environ, SSL_CERT_FILE=str(cert), NO_PROXY="*", no_proxy="*")
        with (work / "run.log").open("w+") as log, sp.Popen(cmd, env=env, stdout=log, stderr=log) as proc:
            try:
                exercise(proc, plain, encrypted)
            except Exception:
                log.seek(0)
                print(log.read(), file=sys.stderr)
                raise
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except sp.TimeoutExpired:
                    proc.kill()
        assert proc.returncode == 0, proc.returncode
        assert NAME in (work / "data/querylog.json").read_text()
        assert (work / "data/stats.db").stat().st_size > 0
        print("PASS query log and statistics written to the work directory")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(f"Usage: {sys.argv[0]} /path/to/AdGuardHome")
    sp.run(["unshare", "-Urn", sys.executable, "-B", "-c",
            "from doh import main; import sys; main(*sys.argv[1:])",
            Path(sys.argv[1]).resolve(strict=True), str(os.stat("/proc/self/ns/net").st_ino)],
           check=True, cwd=Path(__file__).resolve().parent)
