#!/usr/bin/env python3
"""Linux DNS smoke test. Run with the path to a native AdGuard Home v1.0.3."""
from contextlib import contextmanager
import http.client
import re
import os
from pathlib import Path
import socket
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest

PACKAGE = Path(__file__).resolve().parents[1]
LOCAL = "127.0.0.1"
ANSWER = "192.0.2.42"
NAME = "allowed.example.org"


# Each mock download blocks a different name so a missing list fails the test.
FILTER_DOMAINS = {n: f"ad-{n}.example.org" for n in (21, 48, 1, 5, 33)}


@contextmanager
def installed_filters():
    # Check the installation before entering the offline namespace.
    with tempfile.TemporaryDirectory() as tmp:
        if os.environ.get("BT10_AGH_SHARE"):
            share = Path(os.environ["BT10_AGH_SHARE"]).resolve(strict=True)
        else:
            subprocess.run(["sh", PACKAGE / "install.sh", tmp], check=True)
            share = Path(tmp) / "usr/share/adguardhome"
        assert (share / "AdGuardHome.yaml").read_bytes() == (PACKAGE / "AdGuardHome.yaml").read_bytes()
        assert not list(share.glob("[0-9]*.txt")), "packaged filter snapshots"
        assert not list(share.glob("filter_*.txt")), "packaged filter snapshots"
        yield share


def mock_downloads(work, template):
    """Model the RAM cache after all five subscriptions have downloaded."""
    ids = re.findall(r"^  - enabled: true\n    id: (\d+)\n    name: .*\n    url: (\S+)$", template, re.M)
    assert [int(ident) for ident, _ in ids] == list(FILTER_DOMAINS)
    assert "filters_update_interval: 24" in template
    target = work / "data/filters"
    target.mkdir(parents=True)
    for ident, url in ids:
        assert url == f"https://adguardteam.github.io/HostlistsRegistry/assets/filter_{ident}.txt"
        template = template.replace(url, f"http://127.0.0.1:1/filter_{ident}.txt")
        name = FILTER_DOMAINS[int(ident)]
        rule = f"0.0.0.0 {name}" if ident == "33" else f"||{name}^"
        (target / f"{ident}.txt").write_text(f"{rule}\n||doubleclick.net^\n")
    return template.replace("filters_update_interval: 24", "filters_update_interval: 0")


def question(name):
    labels = b"".join(bytes([len(label)]) + label.encode() for label in name.split("."))
    return labels + b"\x00\x00\x01\x00\x01"  # A, IN


class Upstream(socketserver.BaseRequestHandler):
    def handle(self):
        packet, sock = self.request
        query = question(NAME)
        self.server.queries.append(packet[12:12 + len(query)])
        response = packet[:2] + struct.pack("!5H", 0x8180, 1, 1, 0, 0) + query
        response += struct.pack("!HHHIH", 0xC00C, 1, 1, 60, 4) + socket.inet_aton(ANSWER)
        sock.sendto(response, self.client_address)


def resolve(host, port, tcp, name):
    request = struct.pack("!6H", 123, 0x0100, 1, 0, 0, 0) + question(name)
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM if tcp else socket.SOCK_DGRAM) as sock:
        sock.settimeout(2)
        sock.connect((host, port))
        if tcp:
            sock.sendall(struct.pack("!H", len(request)) + request)
            with sock.makefile("rb") as stream:
                size, = struct.unpack("!H", stream.read(2))
                reply = stream.read(size)
        else:
            sock.sendall(request)
            reply = sock.recv(4096)
    ident, flags, questions, answers = struct.unpack("!4H", reply[:8])
    if (ident, flags & 0x800F, questions, answers) != (123, 0x8000, 1, 1):
        raise AssertionError(f"Unexpected DNS response for {name}: {reply.hex()}")
    return socket.inet_ntoa(reply[-4:])


def udp_ports(pid):
    # Only look at the test process, even on hosts running a real DHCP client.
    proc = Path("/proc") / str(pid)
    sockets = {os.readlink(fd) for fd in (proc / "fd").glob("*") if fd.is_socket()}
    for table in ("udp", "udp6"):
        for line in (proc / "net" / table).read_text().splitlines()[1:]:
            columns = line.split()
            if f"socket:[{columns[9]}]" in sockets:
                yield int(columns[1].split(":")[1], 16)


class SmokeTest(unittest.TestCase):
    def test_dns_only(self):
        version = subprocess.check_output([BINARY, "--version"], stderr=subprocess.STDOUT, text=True)
        self.assertEqual(version.strip(), "AdGuard Home, version v1.0.3")
        with tempfile.TemporaryDirectory() as tmp, socketserver.UDPServer((LOCAL, 0), Upstream) as upstream:
            upstream.queries = []
            threading.Thread(target=upstream.serve_forever, daemon=True).start()
            try:
                self.run_dns(Path(tmp), upstream.server_address[1])
                self.assertEqual(set(upstream.queries), {question(NAME)})
            finally:
                upstream.shutdown()

    def run_dns(self, work, upstream):
        with socket.socket() as dns, socket.socket() as web:
            dns.bind((LOCAL, 0))
            web.bind((LOCAL, 0))
            port = dns.getsockname()[1]
            http = web.getsockname()[1]
        config = work / "AdGuardHome.yaml"
        with installed_filters() as share:
            template = (share / "AdGuardHome.yaml").read_text()
        self.assertIn("dhcp:\n  enabled: false\n", template)
        # Refuse to run if the loopback overrides stop matching the template.
        for old, new in [
            ('[127.0.0.1]', '[127.0.0.1, "::1"]'),
            ("  port: 53\n", f"  port: {port}\n"),
            ("0.0.0.0:17300", f"{LOCAL}:{http}"),
        ]:
            self.assertIn(old, template)
            template = template.replace(old, new)
        for key in ("upstream_dns", "bootstrap_dns"):
            template, count = re.subn(rf"^  {key}: .+$", f'  {key}: ["{LOCAL}:{upstream}"]',
                                      template, flags=re.M)
            self.assertEqual(count, 1)
        config.write_text(mock_downloads(work, template))
        command = [BINARY, "-w", work, "-c", config, "--no-check-update"]
        subprocess.run(command + ["--check-config"], check=True, timeout=10)
        with (work / "run.log").open("w+") as log, subprocess.Popen(command, stdout=log, stderr=log) as proc:
            try:
                self.check_running(proc, port, http)
            except Exception:
                log.seek(0)
                print(log.read(), file=sys.stderr)
                raise
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()

    def check_running(self, proc, port, web_port):
        for _ in range(400):
            self.assertIsNone(proc.poll(), "AdGuard Home exited")
            if port in set(udp_ports(proc.pid)):
                break
            time.sleep(0.1)
        else:
            self.fail("Timed out waiting for DNS")
        self.assertFalse({67, 68, 546, 547} & set(udp_ports(proc.pid)))
        conn = http.client.HTTPConnection(LOCAL, web_port, timeout=2)
        try:
            conn.request("GET", "/control/status")
            self.assertEqual(conn.getresponse().status, 401)
        finally:
            conn.close()
        for ident, name in FILTER_DOMAINS.items():
            with self.subTest(filter_id=ident):
                self.assertEqual(resolve(LOCAL, port, False, name), "0.0.0.0")
        for host in (LOCAL, "::1"):
            for tcp in (False, True):
                with self.subTest(host=host, tcp=tcp):
                    self.assertEqual(resolve(host, port, tcp, "doubleclick.net"), "0.0.0.0")
                    self.assertEqual(resolve(host, port, tcp, "localhost"), LOCAL)
                    self.assertEqual(resolve(host, port, tcp, NAME), ANSWER)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(f"Usage: {sys.argv[0]} /path/to/AdGuardHome")
    BINARY = Path(sys.argv.pop()).resolve(strict=True)
    unittest.main()
