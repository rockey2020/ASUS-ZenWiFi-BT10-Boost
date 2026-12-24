#!/usr/bin/env python3
"""Send real Router Solicitations and DHCPv6 Information Requests to isolated dnsmasq."""
from contextlib import ExitStack
from ipaddress import IPv6Address
import json
import os
from pathlib import Path
import socket
import struct
import subprocess as sp
import sys
import tempfile
import time

sys.dont_write_bytecode = True
from test import build
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from network import peer, run


def client(expected):
    scope = socket.if_nametoindex("client")
    with socket.socket(socket.AF_INET6, socket.SOCK_RAW, socket.IPPROTO_ICMPV6) as sock:
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_HOPS, 255)
        sock.settimeout(5)
        sock.sendto(struct.pack("!B7x", 133), ("ff02::2", 0, 0, scope))
        while True:
            packet = sock.recv(2048)
            if packet[0] == 134:
                break
        opts = packet[16:]
        servers = []
        while len(opts) >= 2 and opts[1]:
            size = 8 * opts[1]
            if opts[0] == 25:
                assert int.from_bytes(opts[4:8], "big") > 0
                servers.extend(str(IPv6Address(opts[i:i+16])) for i in range(8, size, 16))
            opts = opts[size:]
        assert servers == [expected], ("RA RDNSS", servers, expected)

    with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as sock:
        sock.settimeout(5)
        sock.bind(("::", 546))
        # DHCPv6 Information Request, DUID-LL and ORO requesting only option 23.
        packet = bytes.fromhex("0b012345 0001000a 00030001021122334455 000600020017")
        sock.sendto(packet, ("ff02::1:2", 547, 0, scope))
        reply = sock.recv(2048)
        assert reply[:4] == bytes.fromhex("07012345"), reply
        opts = reply[4:]
        servers = []
        while len(opts) >= 4:
            kind, size = struct.unpack("!HH", opts[:4])
            if kind == 23:
                servers.extend(str(IPv6Address(opts[i:i+16])) for i in range(4, 4+size, 16))
            opts = opts[4+size:]
        assert servers == [expected], ("DHCPv6 DNS", servers, expected)


def check(binary, tmp, idx, mode):
    dev = f"br{idx}"
    subnet = 20 if idx else 10
    with ExitStack() as stack:
        ns = peer(stack, dev, subnet)
        if mode == "global":
            run("ip", "-6", "addr", "del", f"fd00:{subnet}::1/64", "dev", dev)
        if mode != "ULA":
            run("ip", "-6", "addr", "add", f"2001:db8:{subnet}::1/64", "dev", dev, "nodad")
        for _ in range(80):
            if all("tentative" not in sp.check_output([*cmd, "ip", "-6", "addr"], text=True)
                   for cmd in ([], ns)):
                break
            time.sleep(0.05)
        addresses = json.loads(sp.check_output(["ip", "-j", "-6", "addr", "show", "dev", dev]))
        expected = next(ip["local"] for ip in addresses[0]["addr_info"] if ip["scope"] == "link")
        src = tmp / ("dnsmasq-1.conf" if idx else "dnsmasq.conf")
        # Omit device-only paths, hooks and uid. Keep the actual DHCP/RA options.
        skip = ("pid-file=", "user=", "dhcp-script=", "dhcp-leasefile=", "script-arp")
        conf = tmp / "test.conf"
        conf.write_text("".join(s for s in src.read_text().splitlines(True) if not s.startswith(skip))
                        + f"dhcp-leasefile={tmp}/leases-{idx}-{mode}\n")
        daemon = stack.enter_context(sp.Popen([binary, "-d", "-C", conf]))
        stack.callback(daemon.terminate)
        time.sleep(0.5)
        assert daemon.poll() is None
        run(*ns, sys.executable, "-B", __file__, "client", expected)
        print(f"PASS {dev} {mode} RA and DHCPv6 DNS {expected}", flush=True)


def main(binary):
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        run(build(tmp, "bt10", "-DBT10"), "router", cwd=tmp, stdout=sp.DEVNULL)
        run("ip", "link", "set", "lo", "up")
        run("sysctl", "-qw", "net.ipv6.conf.all.forwarding=1")
        for mode in ("global", "ULA", "both"):
            for idx in (0, 1):
                check(binary, tmp, idx, mode)


if __name__ == "__main__":
    if len(sys.argv) == 2:
        run("unshare", "-Urn", sys.executable, "-B", __file__, str(os.stat("/proc/self/ns/net").st_ino),
            Path(sys.argv[1]).resolve(strict=True))
    elif len(sys.argv) == 3 and sys.argv[1] == "client":
        client(sys.argv[2])
    elif len(sys.argv) == 3 and int(sys.argv[1]) != os.stat("/proc/self/ns/net").st_ino:
        main(sys.argv[2])
    else:
        sys.exit(f"Usage: {sys.argv[0]} PATH_TO_DNSMASQ")
