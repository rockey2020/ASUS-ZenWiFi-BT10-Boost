#!/usr/bin/env python3
"""Offline Linux smoke test. Run with the path to a native AdGuard Home v1.0.3."""
import http.client
import os
from pathlib import Path
import shutil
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
        template = (PACKAGE / "AdGuardHome.yaml").read_text()
        self.assertIn("dhcp:\n  enabled: false\n", template)
        # Refuse to run if the loopback overrides stop matching the template.
        for old, new in [
            ('[127.0.0.1]', '[127.0.0.1, "::1"]'),
            ("  port: 53\n", f"  port: {port}\n"),
            ("127.0.0.1:17300", f"{LOCAL}:{http}"),
            ('[94.140.14.14, 94.140.15.15, "2a10:50c0::ad1:ff", "2a10:50c0::ad2:ff"]', f'["{LOCAL}:{upstream}"]'),
            ("filters_update_interval: 24", "filters_update_interval: 0"),
            ("https://adguardteam.github.io/HostlistsRegistry/assets/filter_1.txt",
             "http://127.0.0.1:1/filter_1.txt"),
        ]:
            self.assertIn(old, template)
            template = template.replace(old, new)
        config.write_text(template)
        seed = work / "data" / "filters" / "1.txt"
        seed.parent.mkdir(parents=True)
        shutil.copyfile(PACKAGE / "filter_1.txt", seed)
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
