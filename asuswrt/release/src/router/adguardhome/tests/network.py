#!/usr/bin/env python3
"""Linux-only DNS integration test. All network changes run in disposable namespaces."""
from contextlib import ExitStack
from pathlib import Path
import os
import re
import socket
import subprocess as sp
import sys
import tempfile
import time

sys.dont_write_bytecode = True
from smoke import resolve

HERE = Path(__file__).resolve().parent
RC = HERE.parents[1] / "rc"


def run(*args, **kwargs):
    return sp.run(args, check=True, text=True, **kwargs)


def compile_fixture(work):
    # Use the production listener and firewall functions with a minimal rc API.
    service = (RC / "bt10_adguard.c").read_text()
    fw = (RC / "firewall.c").read_text()
    code = """
#define _GNU_SOURCE
#include <stdio.h>
#include <string.h>
#include <net/if.h>
#include <unistd.h>
#include <syslog.h>
#include <sys/wait.h>
#define RTCONFIG_IPV6
#define BT10
#define MTLAN_MAXINUM 4
typedef struct { int enable; struct { char ifname[IFNAMSIZ]; } nw_t; } MTLAN_T;
static MTLAN_T nets[] = {{1, {"br0"}}, {1, {"br52"}}, {0, {"br101"}}, {1, {"br+"}}};
#define INIT_MTLAN(s) nets
#define FREE_MTLAN(p) ((void)0)
#define get_mtlan(p, n) (*(n) = 4)
#define nvram_safe_get(k) "br0"
#define bt10_adguard_enabled() 1
#define eval(bin, ...) apply((char *[]){"ip6tables-nft", __VA_ARGS__, NULL})
static int apply(char **cmd) {
    int status;
    pid_t pid = fork();
    if (!pid) { execvp(cmd[0], cmd); _exit(1); }
    return pid < 0 || waitpid(pid, &status, 0) < 0 || status;
}
"""
    code += service[service.index("#include <arpa"):service.index("static int current_listeners")]
    code += fw[fw.index("#ifdef BT10\n/* Install last with -I"):fw.index("#ifdef RTCONFIG_REDIRECT_DNAME\nvoid redirect_nat_setting(")]
    code += """
int main(void) {
    char hosts[4096];
    if (listeners(hosts, sizeof(hosts))) return 1;
    puts(hosts);
    bt10_dns_nat(stdout);
    puts("FILTER");
    bt10_dns_filter(stdout);
    bt10_dns_nat6();
}
"""
    run("cc", "-x", "c", "-", "-o", work / "rules", input=code)


def peer(stack, interface, subnet):
    child = stack.enter_context(sp.Popen(["unshare", "-n", "sleep", "180"]))
    stack.callback(child.terminate)
    ns = ["nsenter", "-t", str(child.pid), "-n"]
    for _ in range(100):
        if os.stat(f"/proc/{child.pid}/ns/net").st_ino != os.stat("/proc/self/ns/net").st_ino:
            break
        time.sleep(0.01)
    else:
        raise RuntimeError("client namespace not ready")
    run("ip", "link", "add", interface, "type", "veth", "peer", "name", "client", "netns", str(child.pid))
    for cmd, dev, host in [([], interface, 1), (ns, "client", 2)]:
        run(*cmd, "ip", "link", "set", dev, "up")
        run(*cmd, "ip", "addr", "add", f"192.168.{subnet}.{host}/24", "dev", dev)
        run(*cmd, "ip", "-6", "addr", "add", f"fd00:{subnet}::{host}/64", "dev", dev, "nodad")
    run(*ns, "ip", "route", "add", "default", "via", f"192.168.{subnet}.1")
    run(*ns, "ip", "-6", "route", "add", "default", "via", f"fd00:{subnet}::1")
    return ns


def forward_probe():
    # The WAN peer is connected and routable. Port 10053 is the positive
    # control, so disabling forwarding cannot accidentally pass this test.
    for family, addr in [(socket.AF_INET, "192.168.30.2"), (socket.AF_INET6, "fd00:30::2")]:
        for port in (10053, 53, 853):
            with socket.socket(family, socket.SOCK_DGRAM) as sock:
                sock.sendto(b"test", (addr, port))
            with socket.socket(family, socket.SOCK_STREAM) as sock:
                sock.setblocking(False)
                sock.connect_ex((addr, port))


def test_forward_filter(lan, guest):
    # Simulate a missing NAT table. Exercise the actual FORWARD rules with
    # both kinds of DNS traffic and check kernel packet counters.
    for entry in ("ipv4/ip_forward", "ipv6/conf/all/forwarding"):
        (Path("/proc/sys/net") / entry).write_text("1\n")
    for tool in ("iptables-nft", "ip6tables-nft"):
        run(tool, "-t", "nat", "-F")
        for device in ("br0", "br52"):
            for proto in ("udp", "tcp"):
                run(tool, "-A", "FORWARD", "-i", device, "-p", proto, "--dport", "10053", "-j", "ACCEPT")
        run(tool, "-Z", "FORWARD")
    for ns in (lan, guest):
        run(*ns, sys.executable, "-B", __file__, "probe", "forward")
    for tool in ("iptables-nft-save", "ip6tables-nft-save"):
        rules = sp.check_output([tool, "-c", "-t", "filter"], text=True)
        for device in ("br0", "br52"):
            for proto in ("udp", "tcp"):
                for port, action in ((10053, "ACCEPT"), (53, "DROP"), (853, "DROP")):
                    expected = (rf"^\[[1-9]\d*:\d+\] -A FORWARD -i {device} -p {proto} "
                                rf".*--dport {port} -j {action}$")
                    assert re.search(expected, rules, re.M), (expected, rules)


def main(binary, original_netns):
    if os.stat("/proc/self/ns/net").st_ino == int(original_netns):
        raise RuntimeError("refusing to run outside an isolated network namespace")
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        work = Path(tmp)
        os.environ["XTABLES_LOCKFILE"] = str(work / "xtables.lock")
        compile_fixture(work)
        run("ip", "link", "set", "lo", "up")
        lan = peer(stack, "br0", 10)
        guest = peer(stack, "br52", 20)
        wan = peer(stack, "br101", 30)
        for _ in range(60):
            if "tentative" not in sp.check_output(["ip", "-6", "addr"], text=True):
                break
            time.sleep(0.1)

        output = sp.check_output([work / "rules"], text=True)
        hosts, text = output.split("\n", 1)
        nat, rules = text.split("FILTER\n")
        assert "192.168.30.1" not in hosts and "fd00:30::1" not in hosts, hosts
        print("DNS listeners", hosts, flush=True)
        assert "br101" not in output and "br+" not in output, output
        for cmd in ["iptables-nft-restore", "ip6tables-nft-restore"]:
            run(cmd, input="*filter\n" + rules + "COMMIT\n")
        run("iptables-nft-restore", input="*nat\n" + nat + "COMMIT\n")

        template = (HERE.parent / "AdGuardHome.yaml").read_text()
        config = work / "AdGuardHome.yaml"
        config.write_text(template.replace("bind_hosts: [127.0.0.1]", "bind_hosts: " + hosts)
                          .replace("filters_update_interval: 24", "filters_update_interval: 0"))
        filters = work / "data" / "filters"
        filters.mkdir(parents=True)
        (filters / "1.txt").write_bytes((HERE.parent / "filter_1.txt").read_bytes())
        agh = stack.enter_context(sp.Popen([binary, "-w", work, "-c", config, "--no-check-update"]))
        stack.callback(agh.terminate)
        for _ in range(600):
            assert agh.poll() is None, "AdGuard Home exited"
            try:
                if resolve("127.0.0.1", 53, True, "doubleclick.net") == "0.0.0.0":
                    break
            except ConnectionRefusedError:
                time.sleep(0.1)
        else:
            raise RuntimeError("DNS service failed to start")

        for ns, subnet in [(lan, 10), (guest, 20)]:
            run(*ns, sys.executable, "-B", __file__, "probe", str(subnet))
        run(*wan, sys.executable, "-B", __file__, "probe", "wan")
        agh.terminate()
        agh.wait(timeout=10)
        run(*lan, sys.executable, "-B", __file__, "probe", "offline")
        test_forward_filter(lan, guest)
        print("PASS: LAN and guest IPv4/IPv6, TCP/UDP, direct and custom DNS, WAN denied, "
              "fail closed, no forwarding of 53/853 without NAT")


def probe(group):
    if group == "forward":
        return forward_probe()
    for tcp in (False, True):
        if group in ("wan", "offline"):
            for addr in (["192.168.10.1", "fd00:10::1"] if group == "wan" else ["192.0.2.53", "2001:db8::53"]):
                try:
                    resolve(addr, 53, tcp, "doubleclick.net")
                except (TimeoutError, ConnectionRefusedError):
                    continue
                raise AssertionError(f"unexpected DNS response on {group} at {addr}")
        else:
            for addr in (f"192.168.{group}.1", f"fd00:{group}::1", "192.0.2.53", "2001:db8::53"):
                assert resolve(addr, 53, tcp, "doubleclick.net") == "0.0.0.0", (addr, tcp)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "probe":
        probe(sys.argv[2])
    elif len(sys.argv) == 2:
        # Never set up interfaces, routes, or netfilter in the caller's namespace.
        run("unshare", "-Urn", sys.executable, "-B", "-c",
            "from network import main; import sys; main(sys.argv[1], sys.argv[2])",
            Path(sys.argv[1]).resolve(strict=True), str(os.stat("/proc/self/ns/net").st_ino), cwd=HERE)
    else:
        sys.exit(f"Usage: {sys.argv[0]} /path/to/AdGuardHome")
